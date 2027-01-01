"""How every pipeline decides which stars are worth keeping, and saves them.

Astrometry, spectroscopy, and photometry each find their own stars, but
once a star is found, saving it works the same way for all three:

1. Throw away any star we could never name at all (`drop_unresolved_stars`).
2. Check whether it is actually a star we already know about: a star
   with no catalog name that sits where a named star is saved
   (`_adopt_saved_named_ids`), a star with a position that shifted
   slightly since last time (`_reconcile_position_only_star_ids`), or a
   star under a different catalog's name (`_reconcile_identified_star_ids`).
3. Merge it into the catalog rather than overwriting it, since a star can
   carry data from more than one target and more than one pipeline
   (`merge_astrometry_stellar_object` and its two siblings).

`record_pipeline_stars` does all three in order. A measurement
is not required: every detected star is a star record. Photometry
and spectroscopy pass `measured_only=True` to save just the stars they
measured (see `catalog_access.holds_measurements`).

Astrometry is the one
exception: it needs the drop step's counts *before* it can finish
building its quality summary, and that summary-building work sits between
the drop and the save, so it calls the drop step itself, earlier, and
passes `already_dropped=True` here to skip repeating it.
"""

import logging
import math
import re
import sqlite3
from collections.abc import Callable, Collection
from typing import Any, NamedTuple

from astrometricslib._internal.drivers.catalog_access import POSITION_ONLY_STAR_ID_PREFIX, holds_measurements
from astrometricslib.foundation.errors import AstrometricsError
from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.known_variability import KnownVariability
from astrometricslib.models.stellar_source import has_catalog_magnitude
from astrometricslib.pipelines.shared.catalog_star_identity import (
    CATALOG_MATCH_RADIUS_ARCSEC,
    POSITION_ONLY_SAME_STAR_RADIUS_ARCSEC,
    SAME_STAR_POSITION_TOLERANCE_ARCSEC,
    SAME_STAR_TOLERANCE_WITHOUT_GAIA_NUMBER_ARCSEC,
    aliases_of,
    catalog_family,
    display_name_rank,
    gaia_dr3_source_id_from_names,
    identity_rank,
    merge_cluster,
    merge_duplicate_into_survivor,
    merge_light_curves,
    order_names_by_familiarity,
    set_aliases,
)
from astrometricslib.pipelines.shared.local_star_names import (
    IAU_SOURCE_NAME,
    SKIFF_SOURCE_NAME,
    apply_local_answer,
    epoch_of,
    join_sources,
    look_up_local_star,
)

logger = logging.getLogger(__name__)

# Matches the synthetic placeholder id assigned by
# `StarIdentifier._build_stellar_objects_from_sources` and
# `VariabilityAnalyzer.process`'s blind-detection path (optionally
# prefixed, e.g. "sess_20260101:Star_3") to a star that was never
# resolved to a real catalog id (SIMBAD/Gaia) or a position-derived
# one (FIELD_J...). A real catalog or position-derived id never
# matches this pattern.
_UNRESOLVED_STAR_ID_PATTERN = re.compile(r"^(?:.*:)?Star_\d+$")

# Prefix minted by star_identifier.identify_stars_with_wcs's Step 3 for a
# star with a solved sky position but no SIMBAD/Gaia match. Taken from
# the data access layer, which is where the catalog's own definition of
# a position-only star now lives, rather than from star_identifier --
# that would be a dependency in the wrong direction.
_POSITION_ONLY_STAR_ID_PREFIX = POSITION_ONLY_STAR_ID_PREFIX


class StarIdentificationBreakdown(NamedTuple):
    """How a batch of stars resolved; see `drop_unresolved_stars`."""

    catalog_matched: int
    position_only: int
    unresolved: int


def _position_degrees(stellar_object: Any) -> tuple[float, float] | None:
    """Give the position of a star: where we measured it (``sky``).

    Parameters
    ----------
    stellar_object : `StellarObject`
        The star.

    Returns
    -------
    position : `tuple` [`float`, `float`] or `None`
        ``(right ascension, declination)`` in ICRS degrees, `None` when the
        star has no position.
    """
    if stellar_object.sky is None:
        return None
    icrs = stellar_object.sky.icrs
    return float(icrs.ra.deg), float(icrs.dec.deg)


def _is_catalog_matched(stellar_object: Any) -> bool:
    """Say whether a catalog named the star.

    Parameters
    ----------
    stellar_object : `StellarObject`
        The star.

    Returns
    -------
    is_matched : `bool`
        `True` when the star has catalog values.
    """
    return stellar_object.catalog is not None


def is_unresolved_star(stellar_object: Any) -> bool:
    """Tell whether a star has no identity that could be saved.

    A star is unresolved when it still carries the placeholder id given to a
    detection that was never matched to a catalog star or given a
    position-derived name. `record_pipeline_stars` drops such a star right
    before saving, so a pipeline can use this to skip work on a star whose
    result would be thrown away.

    Parameters
    ----------
    stellar_object : `Any`
        A star with an ``id`` text.

    Returns
    -------
    is_unresolved : `bool`
        `True` when the id is a placeholder, so the star would be dropped at
        save.
    """
    return _UNRESOLVED_STAR_ID_PATTERN.match(stellar_object.id) is not None


def drop_unresolved_stars(
    stellar_objects: list, *, target_id: str, pipeline_name: str
) -> tuple[list, StarIdentificationBreakdown]:
    """Filter out stars that were never resolved to a real identity.

    A star that can't be matched to SIMBAD/Gaia and can't even be
    given a stable position-derived id (its sky position couldn't be
    determined) is worthless as a persistent catalog entry -- its
    placeholder id is arbitrary and not reproducible across runs, so
    saving it would only pollute `stellar_catalog` with rows that can
    never be merged back into the real star they came from. Dropping
    it here, right before recording, keeps this rule in one place
    regardless of which pipeline (astrometry, spectroscopy,
    photometry) produced the star.

    Also logs and returns a breakdown of every star's outcome
    (catalog-matched / position-only / unresolved-and-dropped), so a
    caller worried about spurious detections has a concrete per-run
    number to look at instead of only transient DEBUG-level logging
    from the identification step itself.

    Parameters
    ----------
    stellar_objects : `list`
        Candidate stars to filter.
    target_id : `str`
        The target this batch of stars belongs to, for the log line.
    pipeline_name : `str`
        Which pipeline produced `stellar_objects` ("astrometry",
        "spectroscopy", or "photometry"), for the log line.

    Returns
    -------
    resolved : `list`
        The subset of `stellar_objects` with a real or position-derived
        identity.
    breakdown : `StarIdentificationBreakdown`
        Counts of every star's outcome, computed before filtering.
    """
    resolved = []
    catalog_matched = 0
    position_only = 0
    unresolved = 0
    for stellar_object in stellar_objects:
        if is_unresolved_star(stellar_object):
            unresolved += 1
            continue
        if _is_catalog_matched(stellar_object):
            catalog_matched += 1
        else:
            position_only += 1
        resolved.append(stellar_object)

    logger.info(
        "[%s] %s star identification: %s catalog-matched, %s position-only (no catalog match), %s "
        "dropped (no sky position at all)",
        target_id,
        pipeline_name,
        catalog_matched,
        position_only,
        unresolved,
    )
    return resolved, StarIdentificationBreakdown(catalog_matched, position_only, unresolved)


def _local_answer_near(stellar_object: Any, folder: str | None) -> tuple[Any, float] | None:
    """Look a star up in the local catalogs by its measured position.

    Parameters
    ----------
    stellar_object : `StellarObject`
        The star.
    folder : `str` or `None`
        The catalogs folder; `None` is the app's folder.

    Returns
    -------
    found : `tuple` or `None`
        The `LocalStarAnswer` and the star's distance from it in arcseconds,
        or `None` when the star has no position or the catalogs know nothing
        near it.
    """
    position = _position_degrees(stellar_object)
    if position is None:
        return None
    answer = look_up_local_star(
        position[0],
        position[1],
        float(resolve(CATALOG_MATCH_RADIUS_ARCSEC).value),
        folder,
        epoch_of(getattr(stellar_object.sky, "obstime", None)),
    )
    return None if answer is None else (answer, answer.separation_arcsec)


def name_position_only_stars_locally(
    stellar_objects: list, *, folder: str | None = None, keep_ids: bool = False
) -> int:
    """Name this run's position-only stars from the local catalogs.

    A star a pipeline could not name (Gaia does not list a bright star, and
    SIMBAD was not asked or is down) has a ``FIELD_J...`` id. The Skiff and
    IAU files on the disk can name it, with no network call, so this runs
    before the stars are saved: each such star takes the name, id
    (``HD <number>``), catalog magnitude and comparison type of the catalog
    star nearest it (`apply_local_answer`). A catalog star names only its
    closest star of the run. The save then renames a saved row of the same
    star in place (`_absorb_position_only_rows`).

    Parameters
    ----------
    stellar_objects : `list`
        The run's stars; changed in place.
    folder : `str`, optional
        The catalogs folder; the app's folder when omitted.

    Returns
    -------
    named_count : `int`
        How many stars were named.
    """
    best: dict[tuple[float, float], tuple[float, Any, Any]] = {}
    for stellar_object in stellar_objects:
        if not stellar_object.id.startswith(_POSITION_ONLY_STAR_ID_PREFIX):
            continue
        found = _local_answer_near(stellar_object, folder)
        if found is None:
            continue
        answer, separation = found
        key = (round(answer.ra_deg, 6), round(answer.dec_deg, 6))
        if key not in best or separation < best[key][0]:
            best[key] = (separation, stellar_object, answer)
    for _, stellar_object, answer in best.values():
        position_id = stellar_object.id
        apply_local_answer(stellar_object, answer)
        if keep_ids:
            stellar_object.id = position_id
    if best:
        logger.info("Named %s position-only star(s) from the local catalogs.", len(best))
    return len(best)


def _is_brighter_local_replacement(row: Any, answer: Any) -> bool:
    """Say whether a locally named saved row is a brighter star's.

    An earlier run may have named a close double after its fainter star (the
    nearest one). The row is renamed only when both names come from the
    local catalogs: every source of the row is Skiff or the IAU list, the
    local answer has another HD number, and its magnitude is brighter than
    the row's.

    Parameters
    ----------
    row : `StellarObject`
        A saved row whose id is not a position-only id.
    answer : `LocalStarAnswer`
        The local catalogs' answer for the row's position.

    Returns
    -------
    is_replacement : `bool`
        `True` when the row should take the answer's name in place.
    """
    catalog = row.catalog
    if catalog is None or not catalog.source or not answer.hd_id or answer.hd_id == row.id:
        return False
    local_names = {SKIFF_SOURCE_NAME, IAU_SOURCE_NAME}
    if not set(catalog.source.split(" + ")) <= local_names:
        return False
    if answer.magnitude is None:
        return False
    return catalog.mag is None or answer.magnitude < catalog.mag


def name_saved_position_only_stars(catalog_access: Any, target_id: str, *, folder: str | None = None) -> int:
    """Name a target's saved position-only rows from the local catalogs.

    A forced astrometry run does not detect every saved star again (it names
    only the brightest detections), so a row an earlier run saved as
    ``FIELD_J...`` (a spectrum's star, say) would keep its position id. This
    looks each of the target's saved position-only rows up in the local
    catalogs, with no network call. A row a catalog star answers is renamed
    in place (same key, so spectra, light curve and detections stay) and
    takes the catalog's name, magnitude and comparison type. A row a local
    catalog named (an ``HD`` id, sources Skiff or IAU only) is renamed the same
    way when the nearby catalog stars include a brighter one the detection
    cannot be told from (Albireo A, first named after its companion). A row
    whose new id already has a row is left for the save step to fold.

    Parameters
    ----------
    catalog_access : `Any`
        Provides `list_star_summaries`, `get_by_ids`, `rename_star` and
        `merge_and_record`; `None` (a run with no catalog) names nothing.
    target_id : `str`
        The target.
    folder : `str`, optional
        The catalogs folder; the app's folder when omitted.

    Returns
    -------
    named_count : `int`
        How many saved rows were named.
    """
    if catalog_access is None:
        return 0
    try:
        candidate_ids = [
            summary.id
            for summary in catalog_access.list_star_summaries(target_id=target_id)
            if summary.id.startswith((_POSITION_ONLY_STAR_ID_PREFIX, "HD "))
        ]
        if not candidate_ids:
            return 0
        rows = catalog_access.get_by_ids("stellar_catalog", candidate_ids)
    except (AstrometricsError, sqlite3.Error) as lookup_error:
        logger.debug("[%s] Could not read saved position-only rows: %s", target_id, lookup_error)
        return 0
    best: dict[tuple[float, float], tuple[float, Any, Any]] = {}
    for row in rows:
        found = _local_answer_near(row, folder)
        if found is None:
            continue
        answer, separation = found
        if not row.id.startswith(_POSITION_ONLY_STAR_ID_PREFIX) and not _is_brighter_local_replacement(
            row, answer
        ):
            continue
        key = (round(answer.ra_deg, 6), round(answer.dec_deg, 6))
        if key not in best or separation < best[key][0]:
            best[key] = (separation, row, answer)
    named_count = 0
    for _, row, answer in best.values():
        old_id = row.id
        try:
            if not old_id.startswith(_POSITION_ONLY_STAR_ID_PREFIX):
                # A row named after the fainter companion: forget its names so
                # they cannot outrank the brighter star's.
                row.name = ""
                row.catalog = row.catalog.model_copy(update={"aliases": []})
            apply_local_answer(row, answer)
            if row.id != old_id and not catalog_access.rename_star(old_id, row.id, row.name):
                continue
            catalog_access.merge_and_record(
                "stellar_catalog", [row], lambda _existing_row, updated_row: updated_row
            )
        except (AstrometricsError, sqlite3.Error, ValueError) as storage_error:
            logger.warning("[%s] Could not name saved row %s locally: %s", target_id, old_id, storage_error)
            continue
        named_count += 1
    if named_count:
        logger.info(
            "[%s] Named %s saved position-only row(s) from the local catalogs, in place.",
            target_id,
            named_count,
        )
    return named_count


def _reconcile_position_only_star_ids(
    stellar_objects: list,
    *,
    catalog_access: Any,
    target_id: str,
) -> list:
    """Reconcile and merge catalog IDs based on star positions.

    Standard naming based on position assumes we can measure star locations
    perfectly every time. In reality, tests show star positions can shift
    by 1-6 arcseconds between different runs of the same field. If we don't
    merge them, this shift causes the same physical star to be saved multiple
    times under slightly different names.

    This function checks new stars before saving them, comparing them to
    existing stars in the catalog. If they are close enough (within
    `CATALOG_MATCH_RADIUS_ARCSEC`), it merges them. This ensures we update
    the existing star instead of creating a duplicate.

    Note: This handles the stars of the current run only.

    Parameters
    ----------
    stellar_objects : `list`
        Candidate stars about to be recorded, mutated in place (each
        reassigned star's `id`/`name` are overwritten with the id of
        the existing catalog row it matched).
    catalog_access : `Any`
        Provides `list_position_only_stars` for reading the target's
        existing position-only stars.
    target_id : `str`
        The target these stars belong to. Scoped to one target both to
        keep the candidate set small and because that is where this
        catalog's own measured duplication was concentrated; a
        position-only star shared between two overlapping targets'
        fields is not reconciled by this pass.

    Returns
    -------
    stellar_objects : `list`
        The same list, for chaining alongside `drop_unresolved_stars`.
    """
    from astropy import units as u
    from astropy.coordinates import SkyCoord

    # Every real `FIELD_J...` star has both set to real floats at the
    # same place its id is minted (star_identifier.py's Step 3); this
    # only excludes a malformed star that should never reach recording
    # in the first place.
    position_only_stars = [
        stellar_object
        for stellar_object in stellar_objects
        if stellar_object.id.startswith(_POSITION_ONLY_STAR_ID_PREFIX)
        and _position_degrees(stellar_object) is not None
    ]
    if not position_only_stars:
        return stellar_objects

    try:
        existing_position_only = catalog_access.list_position_only_stars(target_id=target_id)
    except (AstrometricsError, sqlite3.Error) as lookup_error:
        # Reconciliation is an optimization over an already-correct (if
        # duplicative) storage path; a lookup failure must not block
        # a run's own stars from being saved.
        logger.debug(
            "[%s] Could not read existing catalog for id reconciliation: %s", target_id, lookup_error
        )
        return stellar_objects

    if not existing_position_only:
        return stellar_objects

    existing_coords = SkyCoord(
        ra=[star.right_ascension for star in existing_position_only] * u.deg,
        dec=[star.declination for star in existing_position_only] * u.deg,
    )

    reused_ids: set[str] = set()
    reused_count = 0
    match_radius_arcsec = resolve(CATALOG_MATCH_RADIUS_ARCSEC).value
    for stellar_object in position_only_stars:
        own_ra, own_dec = _position_degrees(stellar_object) or (0.0, 0.0)
        star_coord = SkyCoord(ra=own_ra * u.deg, dec=own_dec * u.deg)
        idx, d2d, _ = star_coord.match_to_catalog_sky(existing_coords)
        if d2d >= match_radius_arcsec * u.arcsec:
            continue

        existing_id = existing_position_only[idx].id
        if existing_id in reused_ids:
            # Already claimed by another star from this same run -- two
            # distinct stars should never collapse onto one row. Leave
            # this one with its own freshly minted id rather than
            # colliding; if it's a genuine duplicate of the star that
            # already claimed the match, that will still be caught the
            # next time this reconciliation runs.
            continue
        if existing_id == stellar_object.id:
            continue

        stellar_object.id = existing_id
        stellar_object.name = existing_id
        reused_ids.add(existing_id)
        reused_count += 1

    if reused_count:
        logger.info(
            "[%s] Reconciled %s position-only star id(s) onto existing catalog rows within %g "
            "arcsec, instead of minting new ones.",
            target_id,
            reused_count,
            resolve(CATALOG_MATCH_RADIUS_ARCSEC).value,
        )
    return stellar_objects


def _adopt_saved_named_ids(
    stellar_objects: list,
    *,
    catalog_access: Any,
    target_id: str,
) -> list:
    """Give a position-only star the id of the named star saved at its spot.

    A run that finds a star but cannot name it gives it a ``FIELD_J...``
    id. When an earlier run already saved that star under a catalog name
    (for example ``Gaia DR3 ...``), saving the new id would store the star
    twice. Each position-only star of this run that has a saved named row
    within `POSITION_ONLY_SAME_STAR_RADIUS_ARCSEC` takes that row's id and
    name instead, so the save merges into the named row. The pairing is the
    one `_absorb_position_only_rows` uses for the opposite case: closest
    pairs first, each star takes one row and each row goes to one star. A
    named row that a star of this same run already carries is skipped,
    because the run saw two separate stars there.

    Parameters
    ----------
    stellar_objects : `list`
        Candidate stars about to be recorded, changed in place (a matched
        star's ``id`` and ``name`` become those of the saved named row).
    catalog_access : `Any`
        Provides `list_stars_in_region`.
    target_id : `str`
        The target, for the log line only. Like the named-star step, this
        is not limited to the target's own rows: a star imaged for two
        targets is one star.

    Returns
    -------
    stellar_objects : `list`
        The same list, for chaining with the other reconcile steps.
    """
    from astropy import units as u
    from astropy.coordinates import SkyCoord, search_around_sky

    position_only_stars = [
        stellar_object
        for stellar_object in stellar_objects
        if stellar_object.id.startswith(_POSITION_ONLY_STAR_ID_PREFIX)
        and _position_degrees(stellar_object) is not None
    ]
    if not position_only_stars:
        return stellar_objects
    run_ids = {stellar_object.id for stellar_object in stellar_objects}
    radius_arcsec = resolve(POSITION_ONLY_SAME_STAR_RADIUS_ARCSEC).value
    star_positions = [_position_degrees(star) or (0.0, 0.0) for star in position_only_stars]
    star_coordinates = SkyCoord(
        ra=[position[0] for position in star_positions] * u.deg,
        dec=[position[1] for position in star_positions] * u.deg,
    )
    center_right_ascension, center_declination, search_radius_degrees = _search_circle(
        star_coordinates, radius_arcsec
    )
    try:
        named_rows = [
            row
            for row in catalog_access.list_stars_in_region(
                center_right_ascension, center_declination, search_radius_degrees
            )
            if not row.id.startswith(_POSITION_ONLY_STAR_ID_PREFIX)
            and not _UNRESOLVED_STAR_ID_PATTERN.match(row.id)
            and row.id not in run_ids
        ]
    except (AstrometricsError, sqlite3.Error) as lookup_error:
        # Same reasoning as the other steps: a failed lookup must not stop
        # a run's own stars being saved.
        logger.debug("[%s] Could not read named rows for position-only stars: %s", target_id, lookup_error)
        return stellar_objects
    if not named_rows:
        return stellar_objects

    row_coordinates = SkyCoord(
        ra=[row.right_ascension for row in named_rows] * u.deg,
        dec=[row.declination for row in named_rows] * u.deg,
    )
    star_indices, row_indices, separations, _ = search_around_sky(
        star_coordinates, row_coordinates, radius_arcsec * u.arcsec
    )
    # Closest pairs first, so each star takes the row nearest it.
    pairs = sorted(
        zip(separations.arcsec, star_indices, row_indices, strict=True), key=lambda pair: float(pair[0])
    )
    matched_stars: set[int] = set()
    claimed_row_ids: set[str] = set()
    for _, star_index, row_index in pairs:
        row = named_rows[int(row_index)]
        if int(star_index) in matched_stars or row.id in claimed_row_ids:
            continue
        stellar_object = position_only_stars[int(star_index)]
        stellar_object.id = row.id
        stellar_object.name = row.name or row.id
        matched_stars.add(int(star_index))
        claimed_row_ids.add(row.id)

    if matched_stars:
        logger.info(
            "[%s] Saved %s position-only star(s) under the named star saved within %g arcsec of each, "
            "instead of adding a second row.",
            target_id,
            len(matched_stars),
            radius_arcsec,
        )
    return stellar_objects


def _move_catalog_row_to_new_id(
    catalog_access: Any,
    *,
    old_id: str,
    new_id: str,
    new_name: str,
) -> bool:
    """Rename a saved star's row in place, keeping everything stored on it.

    The row keeps its key, so its spectra, light curve and stack detections
    stay attached (see `CatalogAccess.rename_star`).

    Parameters
    ----------
    catalog_access : `Any`
        Provides `rename_star`.
    old_id : `str`
        The id the row is saved under now.
    new_id : `str`
        The id to save it under.
    new_name : `str`
        The name to save it with.

    Returns
    -------
    moved : `bool`
        `True` when the row now exists under `new_id`. `False` when it
        could not be moved (no row under `old_id`, a row already under
        `new_id`, or a storage error); nothing is changed then.
    """
    try:
        return bool(catalog_access.rename_star(old_id, new_id, new_name or new_id))
    except (AstrometricsError, sqlite3.Error, ValueError) as storage_error:
        logger.warning("Could not rename catalog row %s to %s: %s", old_id, new_id, storage_error)
        return False


def _reconcile_identified_star_ids(
    stellar_objects: list,
    *,
    catalog_access: Any,
    target_id: str,
) -> list:
    """Save a star under one name even when two catalogs name it differently.

    A star identified against the Henry Draper catalog is ``HD 151086``;
    identified against Gaia it is ``Gaia DR3 1328...``. Rows are keyed by
    name, so if one run finds the first and a later run finds the second,
    the same star would be saved twice, splitting its spectra and light
    curve between two rows.

    This checks each new star's position against the catalog before
    saving. When exactly one saved row sits within the same-star distance
    and that row's name comes from a different catalog, the two are one
    star and are saved as one row. The distance is
    `SAME_STAR_POSITION_TOLERANCE_ARCSEC` when both carry a Gaia DR3
    number, and `SAME_STAR_TOLERANCE_WITHOUT_GAIA_NUMBER_ARCSEC` when one
    does not (a name-keyed row holds a SIMBAD position, which can sit a few
    arcseconds from Gaia's). Two different Gaia numbers are never one star,
    and the same number is one star within either distance.

    * If the saved row's id is at least as good an identity (a Gaia DR3
      number, then HD/BD/CD/CPD, then anything else; see `identity_rank`),
      the new star takes the saved row's id.
    * If the new star's id is better, the saved row is renamed to it, so
      the row that survives carries the better id and everything already
      stored on it.

    Either way the row keeps the more familiar of the two names as its
    display name (see `display_name_rank`) and the other as an alias.

    When the star's own row is already saved and one row of another catalog
    sits within that distance, an earlier run saved the star twice. The two
    rows are merged into the one with the better id (see `merge_cluster`),
    so a later run repairs the pair.

    Two names from the same catalog are different stars however close
    they are (a close double star has two Gaia ids), and a star with
    more than one saved row nearby is ambiguous, so neither is touched.

    Position-only ids are handled by `_reconcile_position_only_star_ids`
    and are not looked at here.

    Parameters
    ----------
    stellar_objects : `list`
        Candidate stars about to be recorded, mutated in place (a matched
        star's `id`/`name` are overwritten with those of the saved row).
    catalog_access : `Any`
        Provides `list_stars_in_region` to find saved rows near the
        stars, and the read, write and delete calls used to rename a row.
    target_id : `str`
        The target these stars belong to, for the log line only. Unlike
        the position-only step this is not limited to the target's own
        stars: a star imaged for two targets is one star.

    Returns
    -------
    stellar_objects : `list`
        The same list, for chaining alongside the other reconcile step.
    """
    from astropy import units as u
    from astropy.coordinates import SkyCoord, search_around_sky

    named_stars = [stellar_object for stellar_object in stellar_objects if _is_named_star(stellar_object)]
    if not named_stars:
        return stellar_objects

    star_positions = [_position_degrees(star) or (0.0, 0.0) for star in named_stars]
    star_coordinates = SkyCoord(
        ra=[position[0] for position in star_positions] * u.deg,
        dec=[position[1] for position in star_positions] * u.deg,
    )
    gaia_tolerance_arcsec = resolve(SAME_STAR_POSITION_TOLERANCE_ARCSEC).value
    widest_tolerance_arcsec = max(
        gaia_tolerance_arcsec, resolve(SAME_STAR_TOLERANCE_WITHOUT_GAIA_NUMBER_ARCSEC).value
    )
    center_right_ascension, center_declination, search_radius_degrees = _search_circle(
        star_coordinates, widest_tolerance_arcsec
    )

    try:
        nearby_rows = catalog_access.list_stars_in_region(
            center_right_ascension, center_declination, search_radius_degrees
        )
        nearby_rows = [row for row in nearby_rows if not row.id.startswith(_POSITION_ONLY_STAR_ID_PREFIX)]
    except (AstrometricsError, sqlite3.Error) as lookup_error:
        # Same reasoning as the position-only step: a failed lookup must
        # not stop a run's own stars being saved.
        logger.debug(
            "[%s] Could not read existing catalog for name reconciliation: %s", target_id, lookup_error
        )
        return stellar_objects
    if not nearby_rows:
        return stellar_objects

    row_coordinates = SkyCoord(
        ra=[row.right_ascension for row in nearby_rows] * u.deg,
        dec=[row.declination for row in nearby_rows] * u.deg,
    )
    star_indices, row_indices, separations, _ = search_around_sky(
        star_coordinates, row_coordinates, widest_tolerance_arcsec * u.arcsec
    )
    row_gaia_numbers = _saved_gaia_numbers(catalog_access, [nearby_rows[int(index)] for index in row_indices])
    rows_near_star: dict[int, list] = {}
    for star_index, row_index, separation in zip(star_indices, row_indices, separations.arcsec, strict=True):
        stellar_object = named_stars[int(star_index)]
        row = nearby_rows[int(row_index)]
        if row.id == stellar_object.id or _could_be_one_star(
            _gaia_number(stellar_object),
            row_gaia_numbers.get(row.id),
            float(separation),
            gaia_tolerance_arcsec,
        ):
            rows_near_star.setdefault(int(star_index), []).append(row)

    claimed_row_ids: set[str] = set()
    reused_count = renamed_count = repaired_count = 0
    for star_index, stellar_object in enumerate(named_stars):
        rows_here = rows_near_star.get(star_index, [])
        if not rows_here:
            continue
        if any(row.id == stellar_object.id for row in rows_here):
            # The star's own row is saved already. Another catalog's row at
            # the same spot is the same star saved twice: merge the pair.
            other_rows = [
                row
                for row in rows_here
                if row.id != stellar_object.id and catalog_family(row.id) != catalog_family(stellar_object.id)
            ]
            if len(other_rows) == 1 and other_rows[0].id not in claimed_row_ids:
                if _merge_saved_pair(catalog_access, stellar_object, other_rows[0].id, target_id=target_id):
                    claimed_row_ids.add(other_rows[0].id)
                    repaired_count += 1
            continue
        if len(rows_here) > 1:
            logger.debug(
                "[%s] %s has %d saved rows within %g arcsec; leaving it for a later run.",
                target_id,
                stellar_object.id,
                len(rows_here),
                widest_tolerance_arcsec,
            )
            continue
        saved_row = rows_here[0]
        if catalog_family(saved_row.id) == catalog_family(stellar_object.id):
            continue
        if saved_row.id in claimed_row_ids:
            # Two new stars must never collapse onto one row.
            continue

        saved_name = saved_row.name or saved_row.id
        names = order_names_by_familiarity([
            stellar_object.name,
            saved_name,
            stellar_object.id,
            saved_row.id,
            *aliases_of(stellar_object),
        ])
        if identity_rank(stellar_object.id) < identity_rank(saved_row.id):
            kept_id = stellar_object.id
            if not _move_catalog_row_to_new_id(
                catalog_access,
                old_id=saved_row.id,
                new_id=kept_id,
                new_name=names[0],
            ):
                continue
            renamed_count += 1
        else:
            kept_id = saved_row.id
            stellar_object.id = kept_id
            reused_count += 1
        stellar_object.name = names[0]
        set_aliases(stellar_object, [name for name in names if name not in (kept_id, names[0])])
        claimed_row_ids.add(saved_row.id)

    if reused_count or renamed_count or repaired_count:
        logger.info(
            "[%s] Matched %s star(s) to a saved row under another catalog's name within %g arcsec "
            "(%s reused the saved name, %s renamed the saved row), instead of saving a second row; "
            "merged %s pair(s) of rows an earlier run saved for one star.",
            target_id,
            reused_count + renamed_count,
            widest_tolerance_arcsec,
            reused_count,
            renamed_count,
            repaired_count,
        )
    return stellar_objects


def _gaia_number(record: Any) -> int | None:
    """Find the Gaia DR3 number a star or saved row carries, if any.

    Parameters
    ----------
    record : `StellarObject` or `StarSummary`
        The star or row. A row summary has only its id and name.

    Returns
    -------
    number : `int` or `None`
        The Gaia DR3 source number, or `None` when none is known.
    """
    catalog = getattr(record, "catalog", None)
    stored = catalog.gaia_source_id if catalog is not None else None
    if stored:
        return int(stored)
    return gaia_dr3_source_id_from_names(str(text or "") for text in (record.id, record.name))


def _saved_gaia_numbers(catalog_access: Any, rows: list) -> dict[str, int | None]:
    """Find the Gaia DR3 number of each saved row near a run's stars.

    A row keyed by a Gaia number carries it in its id. A row keyed by a
    name may hold it in its record (from SIMBAD's list of names), so those
    few rows are read in full.

    Parameters
    ----------
    catalog_access : `Any`
        Provides `get_by_ids`.
    rows : `list` [`StarSummary`]
        The nearby rows.

    Returns
    -------
    numbers : `dict` [`str`, `int` or `None`]
        Each row's Gaia number, or `None` when none is known.
    """
    numbers = {row.id: _gaia_number(row) for row in rows}
    unknown = sorted(row_id for row_id, number in numbers.items() if number is None)
    if unknown:
        try:
            for record in catalog_access.get_by_ids("stellar_catalog", unknown):
                numbers[record.id] = _gaia_number(record)
        except AstrometricsError, sqlite3.Error, AttributeError:
            # Without the full rows the numbers stay unknown, which only
            # widens the distance to the no-number one.
            pass
    return numbers


def _could_be_one_star(
    star_number: int | None, row_number: int | None, separation_arcsec: float, gaia_tolerance: float
) -> bool:
    """Tell whether a new star and a saved row this far apart may be one star.

    Parameters
    ----------
    star_number, row_number : `int` or `None`
        The Gaia DR3 numbers of the new star and the saved row, if known.
    separation_arcsec : `float`
        Their distance on the sky, in arcseconds.
    gaia_tolerance : `float`
        The same-star distance when both carry the same Gaia DR3 number
        (the wider of it and the no-number distance is used).

    Returns
    -------
    could_be_one : `bool`
        When both carry a Gaia number, `True` only for the same number.
        Otherwise `True` within
        `SAME_STAR_TOLERANCE_WITHOUT_GAIA_NUMBER_ARCSEC`.
    """
    no_number_tolerance = resolve(SAME_STAR_TOLERANCE_WITHOUT_GAIA_NUMBER_ARCSEC).value
    if star_number is not None and row_number is not None:
        return star_number == row_number and separation_arcsec <= max(gaia_tolerance, no_number_tolerance)
    return separation_arcsec <= no_number_tolerance


def _merge_saved_pair(catalog_access: Any, stellar_object: Any, other_id: str, *, target_id: str) -> bool:
    """Merge two saved rows of one star into the row with the better id.

    The star's own row and ``other_id`` hold one star under two catalogs'
    names. The row with the better id (see `identity_rank`) survives with
    both rows' data (`merge_cluster`); the other is deleted. The new star
    takes the surviving id and names.

    Parameters
    ----------
    catalog_access : `Any`
        Provides `get_by_ids`, `merge_and_record` and `delete_by_ids`.
    stellar_object : `StellarObject`
        The new star, whose own row is saved; changed in place.
    other_id : `str`
        The id of the other saved row.
    target_id : `str`
        The target, for the log line only.

    Returns
    -------
    merged : `bool`
        `True` when the rows were merged.
    """
    own_id = stellar_object.id
    survivor_id = own_id if identity_rank(own_id) <= identity_rank(other_id) else other_id
    try:
        rows = {row.id: row for row in catalog_access.get_by_ids("stellar_catalog", [own_id, other_id])}
        if len(rows) != 2:
            return False
        result = merge_cluster(rows, survivor_id)
        if isinstance(result, str):
            logger.info("[%s] Left %s and %s apart: %s.", target_id, own_id, other_id, result)
            return False
        survivor, removed_ids = result
        catalog_access.merge_and_record("stellar_catalog", [survivor], lambda _existing, updated: updated)
        catalog_access.delete_by_ids("stellar_catalog", removed_ids)
    except (AstrometricsError, sqlite3.Error, ValueError) as storage_error:
        logger.warning("[%s] Could not merge rows %s and %s: %s", target_id, own_id, other_id, storage_error)
        return False
    stellar_object.id = survivor.id
    _combine_names(survivor, stellar_object)
    stellar_object.name = survivor.name
    set_aliases(stellar_object, aliases_of(survivor))
    return True


def _search_circle(star_coordinates: Any, margin_arcsec: float) -> tuple[float, float, float]:
    """Find one sky circle that holds every star of a run, plus a margin.

    One search covering every new star costs one lookup rather than one per
    star. The circle is centered on the average direction of the stars
    (averaging unit vectors, not right ascensions, so a field across 0/360
    degrees is centered correctly).

    Parameters
    ----------
    star_coordinates : `astropy.coordinates.SkyCoord`
        The stars' positions.
    margin_arcsec : `float`
        How far past the outermost star the circle reaches, in arcseconds.

    Returns
    -------
    center_right_ascension, center_declination, radius : `float`
        The circle's center and radius, in degrees.
    """
    from astropy import units as u
    from astropy.coordinates import SkyCoord

    average_x, average_y, average_z = star_coordinates.cartesian.xyz.value.mean(axis=1)
    center_right_ascension = math.degrees(math.atan2(average_y, average_x)) % 360.0
    center_declination = math.degrees(math.atan2(average_z, math.hypot(average_x, average_y)))
    center = SkyCoord(ra=center_right_ascension * u.deg, dec=center_declination * u.deg)
    radius_degrees = float(star_coordinates.separation(center).deg.max()) + margin_arcsec / 3600.0
    return center_right_ascension, center_declination, radius_degrees


def _is_named_star(stellar_object: Any) -> bool:
    """Tell whether a star has a catalog name and a sky position.

    Returns
    -------
    is_named : `bool`
        `True` for a star that is neither position-only nor an unresolved
        detection and that has both coordinates.
    """
    return bool(
        stellar_object.id
        and not stellar_object.id.startswith(_POSITION_ONLY_STAR_ID_PREFIX)
        and not _UNRESOLVED_STAR_ID_PATTERN.match(stellar_object.id)
        and _position_degrees(stellar_object) is not None
    )


def _absorb_position_only_rows(
    stellar_objects: list,
    *,
    catalog_access: Any,
    target_id: str,
) -> list[str]:
    """Fold saved position-only rows into the named stars that replace them.

    A star that an earlier run could not name (its Gaia query failed, or
    the field was too large to ask for) was saved as ``FIELD_J...``. When a
    later run names the star, the old row would stay beside the named one,
    holding part of the star's light curve. Each named star of this run
    that has a saved position-only row within
    `POSITION_ONLY_SAME_STAR_RADIUS_ARCSEC` takes that row's data: the
    nearest such row, and each row goes to one star only. Data is only
    added (see `merge_duplicate_into_survivor`): into the named star's
    saved row when it has one. When the named star has no saved row, the
    position-only row is renamed in place (`_move_catalog_row_to_new_id`):
    it keeps its key, so its spectra, light curve and detections stay
    attached, and this run's save merges the new values into it. The caller
    deletes the folded position-only rows once the run's stars are saved.

    Parameters
    ----------
    stellar_objects : `list`
        The run's stars, with their final ids. A named star with no saved
        row is changed in place.
    catalog_access : `Any`
        Provides `list_stars_in_region`, `get_by_ids` and
        `merge_and_record`.
    target_id : `str`
        The target, for the log line only.

    Returns
    -------
    absorbed_ids : `list` [`str`]
        The position-only rows whose data was taken; the caller deletes
        them after saving.
    """
    from astropy import units as u
    from astropy.coordinates import SkyCoord, search_around_sky

    named_stars = [stellar_object for stellar_object in stellar_objects if _is_named_star(stellar_object)]
    if not named_stars:
        return []
    radius_arcsec = resolve(POSITION_ONLY_SAME_STAR_RADIUS_ARCSEC).value
    star_positions = [_position_degrees(star) or (0.0, 0.0) for star in named_stars]
    star_coordinates = SkyCoord(
        ra=[position[0] for position in star_positions] * u.deg,
        dec=[position[1] for position in star_positions] * u.deg,
    )
    center_right_ascension, center_declination, search_radius_degrees = _search_circle(
        star_coordinates, radius_arcsec
    )
    try:
        position_only_rows = [
            row
            for row in catalog_access.list_stars_in_region(
                center_right_ascension, center_declination, search_radius_degrees
            )
            if row.id.startswith(_POSITION_ONLY_STAR_ID_PREFIX)
        ]
    except (AstrometricsError, sqlite3.Error) as lookup_error:
        logger.debug("[%s] Could not read position-only rows to fold in: %s", target_id, lookup_error)
        return []
    if not position_only_rows:
        return []

    row_coordinates = SkyCoord(
        ra=[row.right_ascension for row in position_only_rows] * u.deg,
        dec=[row.declination for row in position_only_rows] * u.deg,
    )
    star_indices, row_indices, separations, _ = search_around_sky(
        star_coordinates, row_coordinates, radius_arcsec * u.arcsec
    )
    # Closest pairs first, so each row goes to the star nearest it and each
    # star takes its nearest row.
    pairs = sorted(
        zip(separations.arcsec, star_indices, row_indices, strict=True), key=lambda pair: float(pair[0])
    )
    chosen: dict[int, str] = {}
    claimed_rows: set[str] = set()
    for _, star_index, row_index in pairs:
        row_id = position_only_rows[int(row_index)].id
        if int(star_index) in chosen or row_id in claimed_rows:
            continue
        chosen[int(star_index)] = row_id
        claimed_rows.add(row_id)
    if not chosen:
        return []

    try:
        position_only_records = {
            record.id: record for record in catalog_access.get_by_ids("stellar_catalog", sorted(claimed_rows))
        }
        named_ids = [named_stars[star_index].id for star_index in chosen]
        saved_named = {
            record.id: record for record in catalog_access.get_by_ids("stellar_catalog", named_ids)
        }
        absorbed_ids: list[str] = []
        updated_saved_rows = []
        renamed_count = 0
        for star_index, row_id in chosen.items():
            position_only_record = position_only_records.get(row_id)
            if position_only_record is None:
                continue
            star = named_stars[star_index]
            saved_row = saved_named.get(star.id)
            if saved_row is None and _move_catalog_row_to_new_id(
                catalog_access, old_id=row_id, new_id=star.id, new_name=star.name or star.id
            ):
                # The position-only row is now the star's own row, with its
                # key, spectra and light curve; this run's save merges the
                # star's new values into it. Nothing is left to delete.
                renamed_count += 1
                continue
            merge_duplicate_into_survivor(saved_row if saved_row is not None else star, position_only_record)
            if saved_row is not None:
                updated_saved_rows.append(saved_row)
            absorbed_ids.append(row_id)
        if updated_saved_rows:
            catalog_access.merge_and_record(
                "stellar_catalog", updated_saved_rows, lambda _existing_row, updated_row: updated_row
            )
    except (AstrometricsError, sqlite3.Error, ValueError) as storage_error:
        # Folding in is a tidy-up on top of an already correct save.
        logger.warning(
            "[%s] Could not fold position-only rows into named stars: %s", target_id, storage_error
        )
        return []

    if absorbed_ids or renamed_count:
        logger.info(
            "[%s] Folded %s saved position-only row(s) into the named star(s) and renamed %s in place, "
            "within %g arcsec of them.",
            target_id,
            len(absorbed_ids),
            renamed_count,
            radius_arcsec,
        )
    return absorbed_ids


def _combine_names(existing_stellar_object: Any, updated_stellar_object: Any) -> None:
    """Keep the more familiar of two names of one star; the rest are aliases.

    The aliases live in the star's ``catalog`` values, so a star with none
    keeps no aliases.

    Parameters
    ----------
    existing_stellar_object : `StellarObject`
        The saved record, changed in place.
    updated_stellar_object : `StellarObject`
        The new record of the same star.
    """
    names = order_names_by_familiarity([
        existing_stellar_object.name,
        updated_stellar_object.name,
        *aliases_of(existing_stellar_object),
        *aliases_of(updated_stellar_object),
    ])
    names = [name for name in names if not name.startswith(_POSITION_ONLY_STAR_ID_PREFIX)]
    if names and display_name_rank(names[0]) < display_name_rank(
        existing_stellar_object.name or existing_stellar_object.id
    ):
        existing_stellar_object.name = names[0]
    set_aliases(
        existing_stellar_object,
        [name for name in names if name not in (existing_stellar_object.id, existing_stellar_object.name)],
    )


def record_pipeline_stars(
    stellar_objects: list,
    *,
    catalog_access: Any,
    target_id: str,
    merge_function: Callable[..., Any],
    pipeline_name: str | None = None,
    already_dropped: bool = False,
    measured_only: bool = False,
    local_catalog_folder: str | None = None,
) -> tuple[list, StarIdentificationBreakdown | None]:
    """Tag, reconcile, and save a pipeline's stars into the shared catalog.

    This is the block astrometry, spectroscopy, and photometry all run
    right before returning: every star gets tagged with this target's id,
    a position-only star is first looked up in the local catalogs
    (`name_position_only_stars_locally`), then checked against the catalog in
    case it is really one we already have under a catalog name
    (`_adopt_saved_named_ids`) or a position-only id
    (`_reconcile_position_only_star_ids`), a
    named star in case we already have it under another catalog's name
    (`_reconcile_identified_star_ids`), and the result is merged into
    `stellar_catalog` rather than overwritten, since one star can carry
    data from more than one target.

    Astrometry calls `drop_unresolved_stars` itself, earlier, because it
    needs the star-identification breakdown to build its quality summary
    before this function runs. Pass `already_dropped=True` in that case so
    the drop step does not run twice; `breakdown` in the return value is
    then `None`, since the caller already has its own copy.

    Parameters
    ----------
    stellar_objects : `list`
        The stars this pipeline found.
    catalog_access : `Any`
        Provides catalog reads and the merge/record call.
    target_id : `str`
        The target these stars belong to.
    merge_function : callable
        One of `merge_astrometry_stellar_object`,
        `merge_spectroscopy_stellar_object`, or
        `merge_photometry_stellar_object` -- decides how a newly found
        star's fields combine with an existing catalog row for the same
        star.
    pipeline_name : `str`, optional
        Which pipeline this is, for the drop step's log line. Required
        unless `already_dropped` is `True`.
    already_dropped : `bool`, optional
        Set by astrometry, which has already called
        `drop_unresolved_stars` itself. Defaults to `False`.
    measured_only : `bool`, optional
        Save only the stars that hold a measurement of this run (see
        `holds_measurements`), so a star this run did not measure leaves its
        saved row unchanged. Set by photometry and spectroscopy. Defaults to
        `False`, where every star goes to the merge rule.
    local_catalog_folder : `str`, optional
        The folder of the local catalogs (tests); the app's folder when
        omitted.

    Returns
    -------
    stellar_objects : `list`
        Every star of the run, tagged and reconciled, saved or not.
    breakdown : `StarIdentificationBreakdown` or `None`
        The drop step's counts, or `None` when `already_dropped` was
        `True`.
    """
    breakdown = None
    if not already_dropped:
        stellar_objects, breakdown = drop_unresolved_stars(
            stellar_objects, target_id=target_id, pipeline_name=pipeline_name
        )

    for stellar_object in stellar_objects:
        if target_id not in stellar_object.target_ids:
            stellar_object.target_ids.append(target_id)

    name_position_only_stars_locally(stellar_objects, folder=local_catalog_folder)
    stellar_objects = _adopt_saved_named_ids(
        stellar_objects, catalog_access=catalog_access, target_id=target_id
    )
    stellar_objects = _reconcile_position_only_star_ids(
        stellar_objects, catalog_access=catalog_access, target_id=target_id
    )
    stellar_objects = _reconcile_identified_star_ids(
        stellar_objects, catalog_access=catalog_access, target_id=target_id
    )
    absorbed_ids = _absorb_position_only_rows(
        stellar_objects, catalog_access=catalog_access, target_id=target_id
    )
    stars_to_save = (
        [stellar_object for stellar_object in stellar_objects if holds_measurements(stellar_object)]
        if measured_only
        else stellar_objects
    )
    catalog_access.merge_and_record("stellar_catalog", stars_to_save, merge_function)
    if absorbed_ids:
        try:
            catalog_access.delete_by_ids("stellar_catalog", absorbed_ids)
        except (AstrometricsError, sqlite3.Error) as storage_error:
            # The data is saved on the named rows already; a row left behind
            # is only a duplicate a later run merges.
            logger.warning("[%s] Could not delete folded position-only rows: %s", target_id, storage_error)

    return stellar_objects, breakdown


def clear_stale_light_curves(
    catalog_access: Any,
    target_id: str,
    kept_ids: Collection[str],
    run_frame_paths: Collection[str],
) -> int:
    """Remove a run's frames from the light curves it did not save again.

    A photometry run replaces what it measured: the points of its own frames.
    The stars it saves get their new points from the merge rule. This clears
    the rest: a star the run did not measure again, a star that fell below the
    signal-to-noise floor, and a star that an earlier run named wrongly. Such
    a star loses its points of the run's frames. Points of other frames
    (another camera, optic or filter) stay, with the variability records and
    session entries of those points. The other values of its photometry
    summary stay those of the last run that saved it. Only database rows
    change; no image file is touched.

    A star that belongs to another target as well is left as it is. A star
    with no point left loses its light curve: it keeps its row when it holds a
    spectrum, and is deleted otherwise, as the catalog keeps only measured
    stars.

    Parameters
    ----------
    catalog_access : `Any`
        Reads the target's stars and saves the changes.
    target_id : `str`
        The target.
    kept_ids : `Collection` [`str`]
        The ids of the stars the run saved.
    run_frame_paths : `Collection` [`str`]
        The paths of the frames of the run.

    Returns
    -------
    cleared_count : `int`
        How many stars lost points.
    """
    kept = set(kept_ids)
    stale_ids = [
        summary.id
        for summary in catalog_access.list_star_summaries(target_id=target_id)
        if summary.has_photometry and summary.id not in kept and set(summary.target_ids) <= {target_id}
    ]
    if not stale_ids:
        return 0
    run_frames = {(target_id, str(path)) for path in run_frame_paths}
    emptied, partly = [], []
    for star in catalog_access.get_by_ids("stellar_catalog", stale_ids):
        curve = star.light_curve
        in_run = [] if curve is None else [frame in run_frames for frame in _frames_of(curve)]
        if all(in_run):
            emptied.append(star)
        elif any(in_run):
            partly.append(star.id)

    for star_id in partly:
        catalog_access.delete_light_curve_rows(star_id, target_id, [path for _, path in run_frames])
    if partly:
        remaining = catalog_access.get_by_ids("stellar_catalog", partly)
        for star in remaining:
            _keep_records_of_points(star)
        catalog_access.merge_and_record("stellar_catalog", remaining, lambda _existing, updated: updated)

    with_spectra = [star for star in emptied if star._holds_part("spectra")]
    for star in with_spectra:
        star.light_curve = None
        star.photometry = None
        star.variability = []
    if with_spectra:
        catalog_access.merge_and_record("stellar_catalog", with_spectra, lambda _existing, updated: updated)
    without_spectra = [star.id for star in emptied if not star._holds_part("spectra")]
    if without_spectra:
        catalog_access.delete_by_ids("stellar_catalog", without_spectra)
    cleared_count = len(emptied) + len(partly)
    logger.info(
        "[%s] Cleared the earlier light-curve points of %s stars not saved again.", target_id, cleared_count
    )
    return cleared_count


def _frames_of(light_curve: Any) -> list[tuple[str, str]]:
    """Name the frame of each point of a light curve.

    Parameters
    ----------
    light_curve : `astropy.timeseries.TimeSeries`
        The light curve.

    Returns
    -------
    frames : `list` [`tuple` [`str`, `str`]]
        ``(target_id, frame_path)`` of each point.
    """
    return [
        (str(target), str(path))
        for target, path in zip(light_curve["target_id"], light_curve["frame_path"], strict=True)
    ]


def _keep_records_of_points(star: Any) -> None:
    """Drop the records of a setup or session the star has no point of.

    Parameters
    ----------
    star : `StellarObject`
        A star that keeps some of its light-curve points. Changed in place.
    """
    curve = star.light_curve
    setups = {_setup_name(*setup) for setup in zip(curve["configuration_id"], curve["filter"], strict=True)}
    sessions = {str(session) for session in curve["session_id"]}
    star.variability = [
        record for record in star.variability if _setup_name(*_variability_key(record)) in setups
    ]
    if star.photometry is not None:
        star.photometry = star.photometry.model_copy(
            update={"sessions": [entry for entry in star.photometry.sessions if entry.session_id in sessions]}
        )


def _setup_name(configuration_id: Any, filter_name: Any) -> tuple[str, str]:
    """Write a setup and filter the same way for points and records.

    Parameters
    ----------
    configuration_id : `Any`
        The setup.
    filter_name : `Any`
        The filter.

    Returns
    -------
    name : `tuple` [`str`, `str`]
        Both as text, empty when unknown.
    """
    return str(configuration_id or ""), str(filter_name or "")


def _sessions_of_other_setups(existing_stellar_object: Any, updated_stellar_object: Any) -> list:
    """Find the saved session entries of setups an update did not measure.

    The measured setups are those of the update's own light-curve rows. The
    photometry runner saves the rows after the star, so its update carries
    none; the setups are then those of its variability records and of the
    saved points of its sessions.

    Parameters
    ----------
    existing_stellar_object : `StellarObject`
        The saved record, with its merged light curve.
    updated_stellar_object : `StellarObject`
        The star as this run measured it.

    Returns
    -------
    sessions : `list` [`SessionPhotometry`]
        The saved entries, with points, of no measured setup.
    """
    earlier = existing_stellar_object.photometry
    curve = existing_stellar_object.light_curve
    if earlier is None or curve is None:
        return []
    setups_of_session: dict[str, set[tuple[str, str]]] = {}
    for session, configuration_id, filter_name in zip(
        curve["session_id"], curve["configuration_id"], curve["filter"], strict=True
    ):
        setups_of_session.setdefault(str(session), set()).add(_setup_name(configuration_id, filter_name))
    new_sessions = {entry.session_id for entry in updated_stellar_object.photometry.sessions}

    update = updated_stellar_object.light_curve
    if update is not None:
        measured = {
            _setup_name(*setup) for setup in zip(update["configuration_id"], update["filter"], strict=True)
        }
    else:
        measured = {_setup_name(*_variability_key(record)) for record in updated_stellar_object.variability}
        measured = measured.union(*(setups_of_session.get(session, set()) for session in new_sessions))
    return [
        entry
        for entry in earlier.sessions
        if entry.session_id not in new_sessions
        and setups_of_session.get(entry.session_id)
        and not setups_of_session[entry.session_id] & measured
    ]


def _take_sky(existing_stellar_object: Any, updated_stellar_object: Any) -> None:
    """Copy the position we measured in the update onto the saved star.

    The position is always ours: the plate solution's sky position of the
    star and its error and job. An update with no position changes nothing.

    Parameters
    ----------
    existing_stellar_object : `StellarObject`
        The saved record. Changed in place.
    updated_stellar_object : `StellarObject`
        The star as this run found it.
    """
    if updated_stellar_object.sky is None:
        return
    existing_stellar_object.sky = updated_stellar_object.sky
    existing_stellar_object.sky_err = updated_stellar_object.sky_err
    existing_stellar_object.sky_job_id = updated_stellar_object.sky_job_id


def _add_target_ids(existing_stellar_object: Any, updated_stellar_object: Any) -> None:
    """Add the update's targets to the saved star's.

    Parameters
    ----------
    existing_stellar_object : `StellarObject`
        The saved record. Changed in place.
    updated_stellar_object : `StellarObject`
        The star as this run found it.
    """
    for target_id in updated_stellar_object.target_ids:
        if target_id not in existing_stellar_object.target_ids:
            existing_stellar_object.target_ids.append(target_id)


def merge_astrometry_stellar_object(existing_stellar_object: Any | None, updated_stellar_object: Any) -> Any:
    """Merge rule for astrometry updates to a star.

    Takes what astrometry measured: the star's position (``sky``,
    ``sky_err`` and ``sky_job_id``), its catalog values when this run matched
    the star to a catalog (an update with none leaves the saved ones; a
    saved value is kept for each value the new catalog values lack; see
    `_merge_catalog_values`), its target
    ids and its name. A new name that is more familiar replaces the
    saved one, and the other names become aliases of the catalog values.
    A detected star is a star record, so a star with no saved record is
    returned as it is. The pixel positions of the stack's detections are not
    part of the star; astrometry writes them once per stack.

    Parameters
    ----------
    existing_stellar_object : `StellarObject` or `None`
        The saved record, or `None` when the star has none.
    updated_stellar_object : `StellarObject`
        The star as this run identified it.

    Returns
    -------
    merged_object : `StellarObject`
        The combined star record, or the update when nothing is saved.
    """
    if existing_stellar_object is None:
        return updated_stellar_object
    _add_target_ids(existing_stellar_object, updated_stellar_object)
    _combine_names(existing_stellar_object, updated_stellar_object)
    _take_sky(existing_stellar_object, updated_stellar_object)
    if updated_stellar_object.catalog is not None:
        existing_stellar_object.catalog = _merge_catalog_values(
            existing_stellar_object.catalog, updated_stellar_object.catalog
        )
    return existing_stellar_object


def _merge_catalog_values(saved_catalog: Any | None, new_catalog: Any) -> Any:
    """Combine saved and new catalog values, value by value.

    The rule: a saved value is never replaced when there is nothing to
    replace it with. A new value wins only when it is present (not `None`,
    not empty). Otherwise the saved value stays.

    Why: on 2026-12-17 SIMBAD (an online catalog) could not be reached
    during an astrometry run. Its 60-second time budget ran out and its
    servers were paused. Each star then got catalog values from Gaia alone,
    with no spectral type and no object types, and those values replaced the
    saved SIMBAD ones. About 30 targets lost data. Now a run that cannot
    reach a catalog only adds what it did find.

    How each value is merged:

    - ``source``: the saved and new catalog names, joined with `` + ``,
      each once.
    - ``job_id``, ``spectral_type``, ``b_minus_v``, ``gaia_source_id``,
      ``reddening_ebv``, ``quality``: the new value when present, else the
      saved one. (Astrometry does not ask Gaia for the reddening, so this
      also keeps the value a spectroscopy run saved.)
    - ``mag`` and ``band``: taken together, from the new values when the new
      magnitude is a real catalog magnitude, else both from the saved ones.
    - ``object_types``: the new list when it is not empty, else the saved one.
    - ``variability``: the new answer unless it is missing or says
      "unknown" while a saved answer exists.
    - ``aliases``: the saved ones, which `_combine_names` has already
      merged with the new names, plus any new alias not in them.
    - ``sky``: always the new catalog position (every catalog value has one).

    Parameters
    ----------
    saved_catalog : `CatalogValues` or `None`
        The catalog values the saved star has.
    new_catalog : `CatalogValues`
        The catalog values of this run.

    Returns
    -------
    catalog : `CatalogValues`
        The combined catalog values. `new_catalog` itself when nothing is
        saved.
    """
    if saved_catalog is None:
        return new_catalog
    updates: dict[str, Any] = {
        "source": join_sources(saved_catalog.source, tuple(_source_parts(new_catalog.source)))
    }
    for field in ("job_id", "spectral_type", "b_minus_v", "gaia_source_id", "reddening_ebv", "quality"):
        if getattr(new_catalog, field) in (None, ""):
            updates[field] = getattr(saved_catalog, field)
    if not has_catalog_magnitude(new_catalog.mag):
        updates["mag"] = saved_catalog.mag
        updates["band"] = saved_catalog.band
    if not new_catalog.object_types:
        updates["object_types"] = list(saved_catalog.object_types)
    new_variability = new_catalog.variability
    if saved_catalog.variability is not None and (
        new_variability is None or new_variability.verdict == KnownVariability.UNKNOWN
    ):
        updates["variability"] = saved_catalog.variability
    updates["aliases"] = [
        *saved_catalog.aliases,
        *(alias for alias in new_catalog.aliases if alias not in saved_catalog.aliases),
    ]
    return new_catalog.model_copy(update=updates)


def _source_parts(source: str) -> list[str]:
    """Split a catalog value's source text into its catalog names.

    Parameters
    ----------
    source : `str`
        The source text, such as ``"Gaia DR3 + Skiff B/mk"`` (or empty).

    Returns
    -------
    parts : `list` [`str`]
        The names, in order, without empty ones.
    """
    return [part for part in source.split(" + ") if part]


def _take_new_reddening(saved_catalog: Any, new_catalog: Any | None) -> Any:
    """Put this run's Gaia reddening on the saved catalog values.

    Only ``reddening_ebv`` is taken: the other saved catalog values stay, and
    a run that found no reddening leaves the saved one.

    Parameters
    ----------
    saved_catalog : `CatalogValues`
        The catalog values the saved star has.
    new_catalog : `CatalogValues` or `None`
        The catalog values of this run.

    Returns
    -------
    catalog : `CatalogValues`
        `saved_catalog`, with this run's ``reddening_ebv`` when it has one.
    """
    new_reddening = getattr(new_catalog, "reddening_ebv", None)
    if new_reddening is None:
        return saved_catalog
    return saved_catalog.model_copy(update={"reddening_ebv": new_reddening})


def _spectrum_key(spectrum: Any) -> tuple[str, str, str]:
    """Name the stack a spectrum came from.

    Parameters
    ----------
    spectrum : `StellarSpectrum`
        The spectrum.

    Returns
    -------
    key : `tuple` [`str`, `str`, `str`]
        ``(target_id, configuration_id, filter)``.
    """
    return spectrum.target_id, spectrum.configuration_id, spectrum.filter


def merge_spectroscopy_stellar_object(
    existing_stellar_object: Any | None, updated_stellar_object: Any
) -> Any:
    """Merge rule for spectroscopy updates to a star.

    Adds the update's target ids and spectra. The library keeps one spectrum
    for each star and stack: a spectrum of the update replaces the saved one
    with the same ``(target_id, configuration_id, filter)`` and is appended
    when there is none, and the spectra of other stacks stay. The star's
    names are combined, and catalog values are taken from the update only
    when the saved star has none: a reference star read from a stack's
    identification carries a Gaia magnitude and no spectral type, and must
    not replace what an earlier run found. The one catalog value taken from
    the update onto saved values is Gaia's reddening (``reddening_ebv``),
    which only the spectroscopy run looks up; an update with none leaves the
    saved one. The position is not touched (astrometry owns it).

    Parameters
    ----------
    existing_stellar_object : `StellarObject` or `None`
        The saved record, or `None` when the star has none.
    updated_stellar_object : `StellarObject`
        The star as this run measured it.

    Returns
    -------
    merged_object : `StellarObject`
        The combined star record.
    """
    if existing_stellar_object is None:
        return updated_stellar_object
    _add_target_ids(existing_stellar_object, updated_stellar_object)
    _combine_names(existing_stellar_object, updated_stellar_object)
    if existing_stellar_object.catalog is None:
        existing_stellar_object.catalog = updated_stellar_object.catalog
    else:
        existing_stellar_object.catalog = _take_new_reddening(
            existing_stellar_object.catalog, updated_stellar_object.catalog
        )
    if existing_stellar_object.sky is None:
        _take_sky(existing_stellar_object, updated_stellar_object)
    spectra = list(existing_stellar_object.spectra)
    positions = {_spectrum_key(spectrum): index for index, spectrum in enumerate(spectra)}
    for spectrum in updated_stellar_object.spectra:
        key = _spectrum_key(spectrum)
        if key in positions:
            spectra[positions[key]] = spectrum
        else:
            positions[key] = len(spectra)
            spectra.append(spectrum)
    existing_stellar_object.spectra = spectra
    return existing_stellar_object


def _variability_key(record: Any) -> tuple[str | None, str | None]:
    """Name the setup and filter a variability record belongs to.

    Parameters
    ----------
    record : `Variability`
        The record.

    Returns
    -------
    key : `tuple` [`str` or `None`, `str` or `None`]
        ``(configuration_id, filter)``.
    """
    return record.configuration_id, record.filter


def merge_photometry_stellar_object(existing_stellar_object: Any | None, updated_stellar_object: Any) -> Any:
    """Merge rule for photometry updates to a star.

    Adds the update's target ids. The library keeps one light-curve row for
    each star and frame: the update's rows replace the saved rows of the
    frames this run measured, and the rows of other frames stay. The photometry
    summary is the update's (an update with none leaves the saved one), plus
    the saved session entries of setups this run did not measure: its crowding,
    mean flux, reason and notes hold one value, so they are those of the run
    made last. Its quality describes every stored point, so the library works
    it out again when the star is read. The variability list keeps the saved
    entries of setups and filters this run did not measure and takes the
    update's entries for those it did. The position is not touched (astrometry
    owns it).

    Parameters
    ----------
    existing_stellar_object : `StellarObject` or `None`
        The saved record, or `None` when the star has none.
    updated_stellar_object : `StellarObject`
        The star as this run measured it.

    Returns
    -------
    merged_object : StellarObject
        The combined star record.
    """
    if existing_stellar_object is None:
        return updated_stellar_object
    # The update comes first, so its row wins for a frame both have.
    existing_stellar_object.light_curve = merge_light_curves(
        updated_stellar_object.light_curve, existing_stellar_object.light_curve
    )
    if updated_stellar_object.photometry is not None:
        photometry = updated_stellar_object.photometry
        other_sessions = _sessions_of_other_setups(existing_stellar_object, updated_stellar_object)
        if other_sessions:
            photometry = photometry.model_copy(update={"sessions": other_sessions + photometry.sessions})
        if existing_stellar_object.photometry is not None:
            photometry._session_frame_counts = {
                **existing_stellar_object.photometry._session_frame_counts,
                **photometry._session_frame_counts,
            }
        existing_stellar_object.photometry = photometry
    measured = {_variability_key(record) for record in updated_stellar_object.variability}
    existing_stellar_object.variability = [
        record for record in existing_stellar_object.variability if _variability_key(record) not in measured
    ] + list(updated_stellar_object.variability)
    if existing_stellar_object.sky is None:
        _take_sky(existing_stellar_object, updated_stellar_object)
    _add_target_ids(existing_stellar_object, updated_stellar_object)
    return existing_stellar_object
