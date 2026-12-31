"""Names every star a stack's own star finder detected, from Gaia and SIMBAD.

The astrometry run on a stack does this as its last step (see
`pipelines/astrometry/runner.py`), and the viewers draw the names. It works
on the stack only, never on a raw frame. It creates no star record; its one
write
is to add missing SIMBAD names as aliases to records the library already
has (step 6). The steps are:

1. **The plate solution.** A stack whose header carries a real plate solution
   (``PLTSOLVD``) keeps it. Otherwise the stack is solved and the solution is
   written into the stack and its viewer copy (see
   `stage.ensure_stack_plate_solution`).
2. **The detections.** The stack's saved detection list is used (see
   `detections.measure_detections_in_file`), so the stars named are the
   stars the Detections overlay shows.
3. **The Gaia tiles.** Every Gaia cache tile under the stack is filled to the
   depth the stack's equipment predicts (see `gaia_field_stars`), and only
   complete tiles are read. Gaia positions are moved to the stack's date.
4. **Matching.** Each detection takes the nearest Gaia star within the
   catalog match radius. When SIMBAD can be asked, its stars in the field are
   matched the same way. The matching and naming are the ones an astrometry
   run uses (`catalog_matching`, `catalog_star_identity.name_simbad_star`),
   so a detection takes the same most familiar name, and the same library id
   (``library_id``), that the library gives the star. The local catalogs
   (Skiff and the IAU list) name their stars too, and SIMBAD is left out when
   the run's own naming left it out (see `simbad_matching`). Offline, names
   are Gaia's and the local catalogs', and a note says why SIMBAD is missing.
   A detection with no catalog star is
   ``Unnamed star`` and has no library id. A catalog star names only its
   closest detection: when two detections pick the same Gaia star (or the
   same SIMBAD record), the closer keeps the name and the other is
   ``Unnamed star`` too. Its Gaia star is then not listed as catalog-only
   either, since a detection lies within the match radius of it.
   A bright star whose core is clipped flat is matched by the core instead:
   when the star lies inside the clipped area under a detection, that
   detection takes its name and moves to the middle of the area (see
   `catalog_matching.bright_stars_in_cores`). Spectrum stacks skip this.
5. **Catalog stars with no detection.** Gaia stars inside the stack that are
   one magnitude brighter than the predicted detection limit (where nearly
   every isolated star is found), but have no detection within the match
   radius, are listed so the viewer can show what was missed.
6. **Aliases.** A detection matched by Gaia number to a SIMBAD star whose
   record (``Gaia DR3 <id>``) is already in the library gains the star's
   other SIMBAD names as aliases, so the star card shows the name the image
   shows. Only missing aliases are added.

The result is saved next to the stack (``<stack>_identification.json``) with
the stack's size and modification time, and `read_stack_identification`
returns it while the stack is unchanged. A small file beside it
(``<stack>_labels.json``, see `utilities/stack_labels.py`) keeps only the
matched stars, one name, position and library id each, and whether the run
was complete (SIMBAD answered and no Gaia tile was missing). The run uses
that file to skip a stack nothing has changed (`labels_are_current`), and
a stack entry's `field_stars` reads the stars from it. Star positions are
1-based pixels (the center of the first pixel is 1, 1), as in FITS and DS9.
The same file lists the objects the
stack shows (``objects``, version 2 of the file): only the objects that passed
the seen test (see `field_objects`), with a header (``object_search``) that
holds the method's parameters and flags. A version 1 file has no objects, so
`labels_are_current` is false for it and the next run names the stars again
and adds them. A file saved
before stars carried a library id gets one when read, from the star's Gaia
number or its SIMBAD name. A file of the previous layout, which kept 0-based
positions, is moved to 1-based pixels when read. The labels writer
(`_save_labels`) keeps one detection per star, the closest, so the labels
never name a star twice.
"""

import json
import logging
import math
import os
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.wcs import WCS

from astrometricslib._internal.drivers.fits_access import collapse_to_2d, read_header
from astrometricslib._internal.drivers.image import AstrometricsImage
from astrometricslib._internal.drivers.live_simbad import LIVE_SIMBAD_OFF_SENTENCE, live_simbad_is_off
from astrometricslib.foundation.errors import AstrometricsError, InvalidArgumentError
from astrometricslib.foundation.offline import network_is_offline
from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.run_abandonment import RunAbandonedError
from astrometricslib.models.quality.detections import StarDetection
from astrometricslib.models.quality.quality_summary import ASTROMETRY_PIPELINE_VERSION
from astrometricslib.models.stack_identification import NamedDetection, StackIdentification
from astrometricslib.pipelines.astrometry.processing.catalog_matching import (
    bright_stars_in_cores,
    label_saturated_cores,
    nearest_catalog_entries,
    pixels_to_sky,
)
from astrometricslib.pipelines.astrometry.processing.detections import (
    measure_detections_in_file,
    read_saved_dropped_detections,
)
from astrometricslib.pipelines.astrometry.processing.field_objects import (
    FieldObjectSearch,
    find_field_objects,
)
from astrometricslib.pipelines.astrometry.processing.gaia_field_matching import (
    propagate_gaia_positions,
    read_observation_time,
)
from astrometricslib.pipelines.astrometry.processing.gaia_field_stars import (
    TileFetcher,
    field_catalog_density,
    load_field_gaia_stars,
    tiles_under_image,
)
from astrometricslib.pipelines.astrometry.processing.gaia_tile_queries import (
    make_gaia_tile_fetcher,
)
from astrometricslib.pipelines.astrometry.processing.simbad_matching import (
    LOCAL_GAIA_MAGNITUDE_TOLERANCE,
    naming_circle,
    simbad_time_budget,
)
from astrometricslib.pipelines.astrometry.processing.star_identifier import StarIdentifier
from astrometricslib.pipelines.shared.catalog_star_identity import (
    CATALOG_MATCH_RADIUS_ARCSEC,
    SimbadStarNames,
    aliases_of,
    familiarity_key,
    name_simbad_star,
    set_aliases,
)
from astrometricslib.pipelines.shared.header_wcs import celestial_wcs
from astrometricslib.pipelines.shared.local_star_names import (
    epoch_of,
    local_stars_in_circle,
    without_unresolved_companions,
)
from astrometricslib.pipelines.shared.session_identification import (
    SOLUTION_CHECK_RADIUS_FACTOR,
    chance_concentration,
)
from astrometricslib.pipelines.shared.simbad_object_types import simbad_row_identifiers, without_name_prefix
from astrometricslib.pipelines.shared.stack_sidecar import (
    read_stamped_record,
    sidecar_path,
    write_stamped_record,
)
from astrometricslib.utilities.frame_identity import filter_is_spectral
from astrometricslib.utilities.gaia_record_ids import GAIA_DR3_PREFIX, gaia_record_id
from astrometricslib.utilities.stack_labels import (
    LABELS_FILE_VERSION,
    LABELS_STAMP_KEY,
    labels_path_for,
    read_labels_record,
    read_stack_wcs,
)

__all__ = [
    "IDENTIFICATION_SIDECAR_SUFFIX",
    "UNNAMED_STAR",
    "identify_stack",
    "identify_stack_stars",
    "labels_are_current",
    "read_stack_identification",
]

logger = logging.getLogger(__name__)

# What follows the stack's name (without .fits) in the saved result's name.
IDENTIFICATION_SIDECAR_SUFFIX = "_identification.json"

# Raise this when the layout of the saved file changes. Version 4 keeps the
# star positions in 1-based pixels; version 3 kept them 0-based.
IDENTIFICATION_FILE_VERSION = 4
_ZERO_BASED_FILE_VERSION = 3

# The Gaia data release the tiles come from. It goes into the saved record so
# a reader knows which catalog the names rest on.
GAIA_RELEASE = "DR3"

# The key that holds the stack's stamp (size and modification time) in the
# saved file.
_STAMP_KEY = "stack_stamp"

# The most catalog stars with no detection listed, brightest first, so a
# dense field does not send tens of thousands of markers to the viewer. A
# display limit only; it changes no name.
CATALOG_ONLY_LIMIT = 3000

# Catalog stars with no detection are listed only when they are this much
# brighter than the predicted limit, where the finder should find nearly
# every isolated star: on the NGC 7331 L stack (2026-11-20) isolated
# Gaia stars were found 92 to 100 percent of the time between G 17.1 and
# 18.4, one magnitude brighter than the 50 percent point of G 19.1. A display
# choice; it changes no name.
CATALOG_ONLY_MARGIN_MAG = 1.0

# The name of a detection no catalog star is close to. The library's one copy
# of this text; the viewer keeps its own display string.
UNNAMED_STAR = "Unnamed star"

# The statuses of an object search that could not reach any source.
# The note when no SIMBAD answer is used because live lookups are off.
LIVE_SIMBAD_OFF_NOTE = LIVE_SIMBAD_OFF_SENTENCE

_UNREACHABLE_STATUSES = frozenset({"offline", "unreachable", "members_unreachable"})

# The share of the work each step stands for, for the progress report.
_PROGRESS_SOLVED = 0.25
_PROGRESS_DETECTED = 0.35
_PROGRESS_TILES_DONE = 0.8
_PROGRESS_SIMBAD_DONE = 0.9
_PROGRESS_MATCHED = 0.95

ProgressReport = Callable[[float, str], None]
StopCheck = Callable[[], bool]


def read_stack_identification(stack_path: str) -> StackIdentification | None:
    """Read the saved identification of a stack, if the stack is unchanged.

    Parameters
    ----------
    stack_path : `str`
        The stack.

    Returns
    -------
    identification : `StackIdentification` or `None`
        The saved result, or `None` when there is none, it cannot be read,
        or the stack changed since.
    """
    saved = sidecar_path(stack_path, IDENTIFICATION_SIDECAR_SUFFIX)
    record = read_stamped_record(saved, stack_path, IDENTIFICATION_FILE_VERSION, _STAMP_KEY)
    shift = 0.0
    if record is None:
        # A file of the previous layout holds 0-based positions.
        record = read_stamped_record(saved, stack_path, _ZERO_BASED_FILE_VERSION, _STAMP_KEY)
        shift = 1.0
    if record is None:
        return None
    try:
        identification = StackIdentification.model_validate(record["identification"])
    except (ValueError, KeyError, TypeError) as error:
        logger.debug("Could not read the saved identification %s: %s", saved, error)
        return None
    for star in identification.stars:
        star.x += shift
        star.y += shift
    for star in identification.stars:
        if star.library_id is None and star.kind != "unmatched":
            # A file saved before stars carried a library id.
            star.library_id = _library_id(
                star.gaia_source_id, star.name if star.name_source in ("simbad", "local") else None
            )
    return identification


def _library_id(gaia_source_id: str | None, simbad_record_id: str | None) -> str | None:
    """Give the id the library saves (or will save) a named star under.

    It follows the save rule of an astrometry run: a star SIMBAD names takes
    SIMBAD's record id (see `catalog_star_identity.name_simbad_star`), and
    any other star with a Gaia number is saved as ``Gaia DR3 <number>``.

    Parameters
    ----------
    gaia_source_id : `str` or `None`
        The Gaia DR3 number of the star's Gaia match, if any.
    simbad_record_id : `str` or `None`
        The record id of the star's SIMBAD match, if any.

    Returns
    -------
    library_id : `str` or `None`
        The id, or `None` for a star no catalog names.
    """
    if simbad_record_id:
        return simbad_record_id
    return gaia_record_id(gaia_source_id) if gaia_source_id else None


def _save(
    stack_path: str, identification: StackIdentification, field_objects: FieldObjectSearch | None = None
) -> None:
    """Save the result and the small labels file next to the stack.

    Both carry the stack's stamp. A failure is logged and ignored: the files
    are only a shortcut.

    Parameters
    ----------
    stack_path : `str`
        The stack.
    identification : `StackIdentification`
        The result.
    field_objects : `FieldObjectSearch`, optional
        The objects the stack shows, when the run looked for them.
    """
    write_stamped_record(
        sidecar_path(stack_path, IDENTIFICATION_SIDECAR_SUFFIX),
        stack_path,
        IDENTIFICATION_FILE_VERSION,
        _STAMP_KEY,
        {"identification": identification.model_dump()},
    )
    _save_labels(stack_path, identification, field_objects)


def _read_previous_stars(stack_path: str) -> list[NamedDetection]:
    """Read the stars of the saved identification, even if the stack changed.

    Unlike `read_stack_identification`, this ignores the stamp, so a rerun can
    keep earlier names. The caller may use the names and the sky positions;
    the pixel positions belong to the earlier stack and are not reliable.

    Parameters
    ----------
    stack_path : `str`
        The stack.

    Returns
    -------
    stars : `list` [`NamedDetection`]
        The saved stars, or an empty list when there is no readable file.
    """
    saved = sidecar_path(stack_path, IDENTIFICATION_SIDECAR_SUFFIX)
    try:
        with open(saved, encoding="utf-8") as handle:
            record = json.load(handle)
        if record.get("version") not in (IDENTIFICATION_FILE_VERSION, _ZERO_BASED_FILE_VERSION):
            return []
        return [NamedDetection.model_validate(star) for star in record["identification"]["stars"]]
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        logger.debug("Could not read the earlier identification %s: %s", saved, error)
        return []


def _carry_over_stored_names(
    stars: list[NamedDetection], previous: list[NamedDetection], radius: float
) -> int:
    """Keep the names an earlier run took from SIMBAD or the local catalogs.

    Used when SIMBAD gave no names this run, so a rerun does not replace a
    familiar name with a Gaia number. A new star takes the name, aliases and
    library id of the earlier star with the same Gaia number or, failing
    that, the nearest earlier star on the sky within the match radius. The
    name source stays ``simbad`` or ``local`` (the viewers know no other
    value); the run's notes say that the names are kept. A star keeps a name
    only when the earlier one ranks as more familiar than the new one.

    Parameters
    ----------
    stars : `list` [`NamedDetection`]
        The new detections, changed in place.
    previous : `list` [`NamedDetection`]
        The earlier run's stars.
    radius : `float`
        The match radius, in arcseconds.

    Returns
    -------
    kept : `int`
        How many stars took an earlier name.
    """
    named = [
        star for star in previous if star.name_source in ("simbad", "local") and star.kind != "unmatched"
    ]
    if not named or not stars:
        return 0
    by_gaia = {star.gaia_source_id: star for star in named if star.gaia_source_id}
    named_coords = SkyCoord(ra=[s.ra_deg for s in named] * u.deg, dec=[s.dec_deg for s in named] * u.deg)
    used: set[int] = set()
    kept = 0
    for star in stars:
        if star.name_source not in ("gaia", "none"):
            continue
        earlier = by_gaia.get(star.gaia_source_id) if star.gaia_source_id else None
        if earlier is None:
            index, separation = nearest_catalog_entries(
                SkyCoord(ra=[star.ra_deg] * u.deg, dec=[star.dec_deg] * u.deg), named_coords
            )
            if separation[0] < radius:
                earlier = named[int(index[0])]
        if earlier is None or id(earlier) in used:
            continue
        if star.name_source == "gaia" and familiarity_key(earlier.name) >= familiarity_key(star.name):
            continue
        used.add(id(earlier))
        star.name, star.name_source, star.kind = earlier.name, earlier.name_source, "matched"
        star.aliases, star.library_id = list(earlier.aliases), earlier.library_id
        kept += 1
    return kept


def _read_previous_objects(stack_path: str) -> list[dict[str, Any]]:
    """Read the objects of the saved labels file, even if the stack changed.

    Parameters
    ----------
    stack_path : `str`
        The stack.

    Returns
    -------
    objects : `list` [`dict`]
        The saved objects, or an empty list when there is no readable file.
    """
    try:
        with open(labels_path_for(stack_path), encoding="utf-8") as handle:
            objects = json.load(handle)["objects"]
        return objects if isinstance(objects, list) else []
    except OSError, ValueError, KeyError, TypeError:
        return []


def _offline_objects_available() -> bool:
    """Say whether the local catalogs can name the objects of a field.

    Returns
    -------
    available : `bool`
        True when the offline object catalog is installed.
    """
    from astrometricslib.pipelines.shared.field_object_catalog import offline_field_objects_available

    return offline_field_objects_available()


def _one_detection_per_star(stack_path: str, stars: list[NamedDetection]) -> list[NamedDetection]:
    """Pick the matched stars that have a library id, one detection per id.

    When two detections hold the same library id (or Gaia number), only the
    one closest to the catalog star is kept. The distance is measured on the
    sky through the stack's plate solution. When the stack has none, the
    earlier star in the list wins.

    Parameters
    ----------
    stack_path : `str`
        The stack.
    stars : `list` [`NamedDetection`]
        The identification's stars.

    Returns
    -------
    kept : `list` [`NamedDetection`]
        The matched stars with a library id, in their order, with no id twice.
    """
    matched = [star for star in stars if star.kind == "matched" and star.library_id is not None]
    separations = [math.inf] * len(matched)
    wcs = read_stack_wcs(stack_path) if len(matched) > 1 else None
    if wcs is not None:
        try:
            ra, dec = pixels_to_sky(
                wcs, [star.x - 1.0 for star in matched], [star.y - 1.0 for star in matched]
            )
            detected = SkyCoord(ra=ra * u.deg, dec=dec * u.deg)
            catalog = SkyCoord(
                ra=[star.ra_deg for star in matched] * u.deg, dec=[star.dec_deg for star in matched] * u.deg
            )
            separations = [float(value) for value in detected.separation(catalog).arcsec]
        except (ValueError, TypeError) as error:
            logger.debug("Could not measure the match separations of %s: %s", stack_path, error)
    claims = [
        tuple(key for key in (star.library_id, star.gaia_source_id) if key is not None) for star in matched
    ]
    keep = _keep_closest(claims, separations)
    return [star for star, kept in zip(matched, keep, strict=True) if kept]


def _save_labels(
    stack_path: str, identification: StackIdentification, field_objects: FieldObjectSearch | None = None
) -> None:
    """Save the small labels file: the matched stars and the objects seen.

    The file is complete (so a later run may skip the stack) only when SIMBAD
    answered, no Gaia tile was missing and, when the objects were looked for,
    that search finished. When the run found no objects only because every
    source was out of reach, the earlier file's list is kept. No two stars
    share an id: when two detections hold one star, only the closest is
    written. ``objects`` lists only the objects
    that passed the seen test.

    Parameters
    ----------
    stack_path : `str`
        The stack.
    identification : `StackIdentification`
        The result.
    field_objects : `FieldObjectSearch`, optional
        The objects the stack shows. Left out when the run was incomplete (the
        file is then not complete either) and no search was made.
    """
    stars = [
        {"name": star.name, "x": star.x, "y": star.y, "star_id": star.library_id}
        for star in _one_detection_per_star(stack_path, identification.stars)
    ]
    objects = field_objects.to_record() if field_objects is not None else {"objects": []}
    if not objects["objects"] and (field_objects is None or field_objects.status in _UNREACHABLE_STATUSES):
        # Every source was out of reach: do not empty a good earlier list.
        objects["objects"] = _read_previous_objects(stack_path)
    write_stamped_record(
        labels_path_for(stack_path),
        stack_path,
        LABELS_FILE_VERSION,
        LABELS_STAMP_KEY,
        {
            "stack_path": stack_path,
            "pipeline_version": ASTROMETRY_PIPELINE_VERSION,
            "identification_version": IDENTIFICATION_FILE_VERSION,
            # SIMBAD left off by the user's choice does not make the names
            # incomplete: asking it again would change nothing.
            "complete": bool(
                (identification.simbad_used or live_simbad_is_off())
                and identification.gaia_tiles_missing == 0
                and (field_objects is None or field_objects.finished)
            ),
            "job_id": identification.job_id,
            "stars": stars,
            **objects,
            # An added key that older readers ignore: the objects were searched
            # for, but SIMBAD did not name the stars.
            **(
                {"stars_named_without_simbad": True}
                if field_objects and not identification.simbad_used
                else {}
            ),
        },
    )


def labels_are_current(stack_path: str) -> bool:
    """Say whether the stack's names are done and nothing would change them.

    True when the labels file matches the stack's stamp, was complete (SIMBAD
    answered, no Gaia tile was missing and the objects were looked for), and
    was written by the current astrometry pipeline version, identification
    file version and labels file version (a version 1 file has no objects).

    Parameters
    ----------
    stack_path : `str`
        The stack.

    Returns
    -------
    is_current : `bool`
        `True` when a new run would only repeat the saved names.
    """
    record = read_labels_record(stack_path)
    return (
        record is not None
        and os.path.realpath(str(record.get("stack_path"))) == os.path.realpath(stack_path)
        and record.get("version") == LABELS_FILE_VERSION
        and bool(record.get("complete"))
        and record.get("pipeline_version") == ASTROMETRY_PIPELINE_VERSION
        and record.get("identification_version") == IDENTIFICATION_FILE_VERSION
    )


def _check(should_stop: StopCheck | None) -> None:
    """Stop the work when the person asked for it.

    Parameters
    ----------
    should_stop : `Callable` or `None`
        Returns True when the work should stop.

    Raises
    ------
    RunAbandonedError
        When `should_stop` says so: the person stopped the identification
        before it finished.
    """
    if should_stop is not None and should_stop():
        raise RunAbandonedError("The star identification was stopped.")


def _report(progress: ProgressReport | None, fraction: float, message: str) -> None:
    """Pass one progress step to the caller, if it asked for them.

    Parameters
    ----------
    progress : `Callable` or `None`
        Takes the share done (0 to 1) and a sentence.
    fraction : `float`
        The share done.
    message : `str`
        What is being done.
    """
    if progress is not None:
        progress(fraction, message)


def _counting_fetcher(
    fetch: TileFetcher, missing: int, progress: ProgressReport | None, should_stop: StopCheck | None
) -> TileFetcher:
    """Wrap a tile fetcher so it reports progress and can be stopped.

    Parameters
    ----------
    fetch : `TileFetcher`
        The fetcher to wrap.
    missing : `int`
        How many tiles are to be fetched.
    progress : `Callable` or `None`
        The progress report.
    should_stop : `Callable` or `None`
        The stop check.

    Returns
    -------
    wrapped : `TileFetcher`
        The same fetcher, which checks for a stop before each tile.
    """
    done = {"count": 0}

    def wrapped(level: int, tile: int, have: float, want: float) -> Any:
        """Fetch one tile after a stop check, then report.

        Parameters
        ----------
        level, tile : `int`
            The tile.
        have, want : `float`
            The depths.

        Returns
        -------
        answer : `TileFetch`
            The tile's answer.
        """
        _check(should_stop)
        answer = fetch(level, tile, have, want)
        done["count"] += 1
        share = _PROGRESS_DETECTED + (_PROGRESS_TILES_DONE - _PROGRESS_DETECTED) * min(
            1.0, done["count"] / max(1, missing)
        )
        _report(progress, share, f"Downloading Gaia sky tiles ({done['count']} of about {missing})")
        return answer

    return wrapped


@dataclass(frozen=True)
class _LocalStarNames(SimbadStarNames):
    """The names of a star the local catalogs (Skiff, IAU list) give.

    It is read like a SIMBAD star, but a Gaia match decides the star's library
    id (see `_library_id`), as it does in an astrometry run.
    """


def _local_names(
    identifier: StarIdentifier, center_ra: float, center_dec: float, radius_deg: float
) -> tuple[SkyCoord | None, list[SimbadStarNames]]:
    """Name the stars of the field from the local catalogs.

    Parameters
    ----------
    identifier : `StarIdentifier`
        Holds the catalogs folder.
    center_ra, center_dec, radius_deg : `float`
        The naming circle, in degrees.

    Returns
    -------
    coords : `SkyCoord` or `None`
        The catalog positions, or `None` when the catalogs know no star here
        or are not on the disk.
    names : `list` [`SimbadStarNames`]
        The id, name and aliases of each (`_LocalStarNames`), in the order of
        `coords`.
    """
    answers = without_unresolved_companions(
        local_stars_in_circle(
            center_ra,
            center_dec,
            radius_deg,
            identifier.local_catalog_folder,
            epoch_of(identifier.stack_mid_time or identifier.observation_time),
        )
    )
    if not answers:
        return None, []
    answers.sort(key=lambda answer: (answer.ra_deg, answer.dec_deg))
    names = []
    for answer in answers:
        named = name_simbad_star(answer.hd_id, answer.identifiers)
        names.append(_LocalStarNames(named.record_id, named.name, None, named.aliases))
    coords = SkyCoord(
        ra=[answer.ra_deg for answer in answers] * u.deg, dec=[answer.dec_deg for answer in answers] * u.deg
    )
    return coords, names


def _simbad_names(
    identifier: StarIdentifier, wcs: WCS, width: int, height: int
) -> tuple[SkyCoord | None, list[SimbadStarNames], str]:
    """Name the stars of the field from the local catalogs, then SIMBAD.

    The local catalogs' stars come first. SIMBAD is asked only when the run's
    own naming did not leave it out because the local catalogs answered
    (`simbad_skipped_for_local_answers`), and its stars add to the local ones:
    a SIMBAD star within `CATALOG_MATCH_RADIUS_ARCSEC` of a local star is the
    same star, and the local names win.

    Parameters
    ----------
    identifier : `StarIdentifier`
        Holds the SIMBAD driver, the last SIMBAD answer and the catalogs
        folder.
    wcs : `astropy.wcs.WCS`
        The stack's plate solution.
    width, height : `int`
        The stack's size.

    Returns
    -------
    coords : `SkyCoord` or `None`
        The star positions, or `None` when there are none.
    names : `list` [`SimbadStarNames`]
        The record id, most familiar name, Gaia number and aliases of each.
    note : `str`
        Why SIMBAD gave no names; empty when it answered or was not needed.
    """
    center_ra, center_dec, radius = naming_circle(wcs, width, height)
    local_coords, local_names = _local_names(identifier, center_ra, center_dec, radius)
    if identifier.simbad_skipped_for_local_answers:
        return local_coords, local_names, ""
    coords, names, note = _asked_simbad_names(identifier, wcs, width, height)
    if local_coords is None:
        return coords, names, note
    if coords is None:
        return local_coords, local_names, note
    # A star with a large proper motion stands elsewhere in SIMBAD (J2000) than
    # in the local answer (the date of the stack), so its id decides too.
    local_ids = {local.record_id for local in local_names}
    keep = [
        index
        for index, separation in enumerate(coords.separation(local_coords[:, None]).arcsec.min(axis=0))
        if separation >= float(resolve(CATALOG_MATCH_RADIUS_ARCSEC).value)
        and names[index].record_id not in local_ids
    ]
    merged_coords = SkyCoord(
        ra=[*local_coords.ra.deg, *(coords.ra.deg[keep])] * u.deg,
        dec=[*local_coords.dec.deg, *(coords.dec.deg[keep])] * u.deg,
    )
    return merged_coords, [*local_names, *(names[index] for index in keep)], note


def _asked_simbad_names(
    identifier: StarIdentifier, wcs: WCS, width: int, height: int
) -> tuple[SkyCoord | None, list[SimbadStarNames], str]:
    """Ask SIMBAD for the stars of the field and name each one.

    The run's own answer is used when its circle holds the circle needed
    here (`StarIdentifier._simbad_region_for`). When the run's own question
    failed, or its SIMBAD time ran out, SIMBAD is not asked again; otherwise
    it is asked once.

    SIMBAD can return more than one row for one star. Rows with the same
    Gaia DR3 number are joined into one star that holds every identifier of
    them, and the stars are put in a fixed order (by position), so the name
    chosen for a star does not depend on the order of SIMBAD's rows. Each
    star is named by the step an astrometry run uses
    (`catalog_star_identity.name_simbad_star`).

    Parameters
    ----------
    identifier : `StarIdentifier`
        Holds the SIMBAD driver and the last SIMBAD answer.
    wcs : `astropy.wcs.WCS`
        The stack's plate solution.
    width, height : `int`
        The stack's size.

    Returns
    -------
    coords : `SkyCoord` or `None`
        SIMBAD's star positions, or `None` when there are none.
    names : `list` [`SimbadStarNames`]
        The record id, most familiar name, Gaia number and aliases of each.
    note : `str`
        Why there are no SIMBAD names; empty when there are.
    """
    if network_is_offline():
        return None, [], "Offline: the names come from Gaia only, because SIMBAD cannot be asked."
    center_ra, center_dec, radius = naming_circle(wcs, width, height)
    try:
        table, coords = identifier._simbad_region_for(center_ra, center_dec, radius, wcs, width, height)
    except AstrometricsError as error:
        logger.info("SIMBAD could not be asked for the stack's names: %s", error)
        table, coords = None, None
    if table is None or coords is None or len(table) == 0:
        if live_simbad_is_off():
            return None, [], LIVE_SIMBAD_OFF_NOTE
        return None, [], "SIMBAD did not answer, so the names come from Gaia only."
    # One entry per star: [main ids, identifiers, position], keyed by the
    # Gaia number or (for a star with none) by the row number.
    stars: dict[str, list[Any]] = {}
    for row_number, row in enumerate(table):
        main_id, identifiers = simbad_row_identifiers(row)
        gaia = next((part for part in identifiers if part.startswith(GAIA_DR3_PREFIX)), None)
        key = f"gaia {gaia.split()[-1]}" if gaia else f"row {row_number}"
        position = (float(coords[row_number].ra.deg), float(coords[row_number].dec.deg))
        if key in stars:
            stars[key][0].append(main_id)
            stars[key][1].extend(identifiers)
            stars[key][2] = min(stars[key][2], position)
        else:
            stars[key] = [[main_id], list(identifiers), position]
    ordered = sorted(
        (
            (sorted(set(identifiers)), position, min(main_ids))
            for main_ids, identifiers, position in stars.values()
        ),
        key=lambda star: (star[1], star[0]),
    )
    names = [name_simbad_star(main_id, identifiers) for identifiers, _, main_id in ordered]
    sorted_coords = SkyCoord(
        ra=[position[0] for _, position, _ in ordered] * u.deg,
        dec=[position[1] for _, position, _ in ordered] * u.deg,
    )
    return sorted_coords, names, ""


def _stack_cores(stack_path: str, header: Any) -> np.ndarray | None:
    """Label the clipped star cores of an imaging stack.

    Parameters
    ----------
    stack_path : `str`
        The stack.
    header : `astropy.io.fits.Header`
        The stack's header.

    Returns
    -------
    cores : `numpy.ndarray` [`int`] or `None`
        The numbered cores (see `catalog_matching.label_saturated_cores`).
        `None` for a spectrum stack, whose clipped areas are streaks.
    """
    if filter_is_spectral(str(header.get("FILTER", ""))):
        return None
    data = np.asarray(AstrometricsImage(stack_path).data)
    return label_saturated_cores(np.asarray(collapse_to_2d(data) if data.ndim == 3 else data, dtype=float))


def _name_saturated_cores(
    detections: list[Any],
    match: Callable[[list[Any]], list[NamedDetection]],
    cores: np.ndarray | None,
    wcs: WCS,
    folder: str | None,
    epoch: float | None = None,
) -> list[NamedDetection]:
    """Match the detections, giving each clipped star core its bright star.

    When no detection on a core took its bright star by distance (see
    `catalog_matching.bright_stars_in_cores`), the brightest detection of the
    core moves to the middle of the core, the detections are matched again,
    and that detection takes the star's name. When the core holds no
    detection, the one that had the name moves in; with none at all, a
    detection is added at the middle of the core. So it takes the Gaia star at
    the middle of the core, as an astrometry run does, unless that star is
    much fainter than the catalog star (`LOCAL_GAIA_MAGNITUDE_TOLERANCE`). A
    detection off the core that had taken the star's name loses it.

    Parameters
    ----------
    detections : `list`
        The stack's detected stars (1-based ``x`` and ``y``), brightest first.
    match : `Callable`
        Matches a list of detections to the catalogs (see `_match`).
    cores : `numpy.ndarray` [`int`] or `None`
        The stack's numbered cores.
    wcs : `astropy.wcs.WCS`
        The stack's plate solution.
    folder : `str` or `None`
        The catalogs folder; `None` is the app's folder.
    epoch : `float`, optional
        The date of the stack, as a Julian year.

    Returns
    -------
    stars : `list` [`NamedDetection`]
        One per detection, in the detections' order, then one for each core
        that had none.
    """
    stars = match(detections)
    positions = ([star.x - 1.0 for star in stars], [star.y - 1.0 for star in stars])
    missed = []
    for core in bright_stars_in_cores(cores, *positions, wcs, folder, epoch):
        names = name_simbad_star(core.answer.hd_id, core.answer.identifiers)
        if not any(stars[index].name == names.name for index in core.members):
            missed.append((core, names))
    if not missed:
        return stars

    moved = list(detections)
    places = []
    for core, names in missed:
        movable = [*core.members, *(n for n, star in enumerate(stars) if star.name == names.name)]
        middle = {"x": core.x + 1.0, "y": core.y + 1.0}
        if movable:
            moved[movable[0]] = moved[movable[0]].model_copy(update=middle)
            places.append(movable[0])
        else:
            # A clipped star's flux cannot be measured, and nothing was found.
            places.append(len(moved))
            moved.append(StarDetection(flux=math.nan, **middle))
    stars = match(moved)
    tolerance = float(resolve(LOCAL_GAIA_MAGNITUDE_TOLERANCE).value)
    for (core, names), place in zip(missed, places, strict=True):
        star = stars[place]
        for other in stars:
            if other is star or other.name != names.name:
                continue
            gaia = other.gaia_source_id
            other.name = gaia_record_id(gaia) if gaia else UNNAMED_STAR
            other.name_source, other.kind = ("gaia", "matched") if gaia else ("none", "unmatched")
            other.aliases, other.library_id = [], _library_id(gaia, None)
        keeps_gaia = star.g_mag is not None and star.g_mag - core.answer.magnitude <= tolerance
        if not keeps_gaia:
            star.gaia_source_id, star.g_mag = None, None
            star.ra_deg, star.dec_deg = core.answer.ra_deg, core.answer.dec_deg
        star.name, star.name_source, star.kind = names.name, "local", "matched"
        star.aliases = list(names.aliases)
        star.library_id = _library_id(star.gaia_source_id, None if keeps_gaia else names.record_id)
    return stars


def _record_simbad_aliases(
    config: Any, stars: list[NamedDetection], simbad_names: list[SimbadStarNames]
) -> int:
    """Add the SIMBAD names of the named stars to their saved star records.

    Only a star whose Gaia number SIMBAD lists, and that the library already
    has a record for (saved as ``Gaia DR3 <number>``) with catalog values, is
    touched. Only names the record does not already have are added, to the
    aliases of its catalog values. No record is created, and no id, name or
    other field is changed.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings, which say where the star catalog is.
    stars : `list` [`NamedDetection`]
        The identified stars, with their SIMBAD names and aliases.
    simbad_names : `list` [`SimbadStarNames`]
        SIMBAD's stars of the field. A star matched only by position, whose
        Gaia number SIMBAD does not list, is not trusted to be the same star.

    Returns
    -------
    updated : `int`
        How many records gained at least one alias; 0 when the catalog
        cannot be read or written.
    """
    from astrometricslib._internal.drivers.catalog_access import CatalogAccess

    listed = {str(names.gaia_source_id) for names in simbad_names if names.gaia_source_id is not None}
    wanted: dict[str, list[str]] = {}
    for star in stars:
        if star.gaia_source_id in listed and star.name_source == "simbad" and star.aliases:
            wanted[gaia_record_id(star.gaia_source_id)] = [star.name, *star.aliases]
    if not wanted:
        return 0
    try:
        catalog_access = CatalogAccess(config)
        records = [
            record
            for record in catalog_access.get_by_ids("stellar_catalog", sorted(wanted))
            if record.catalog is not None
        ]
        gained: dict[str, list[str]] = {}
        for record in records:
            known = {
                without_name_prefix(name) for name in (record.id, record.name, *aliases_of(record)) if name
            }
            missing = [name for name in wanted[record.id] if name not in known]
            if missing:
                gained[record.id] = list(dict.fromkeys(missing))
        if not gained:
            return 0

        def add_aliases(existing: Any | None, updated: Any) -> Any:
            """Add the new names to the saved record, changing nothing else.

            Parameters
            ----------
            existing : `StellarObject` or `None`
                The record as saved now.
            updated : `StellarObject`
                The record read a moment ago.

            Returns
            -------
            record : `StellarObject`
                The saved record with the new aliases.
            """
            target = existing if existing is not None else updated
            have = {
                without_name_prefix(name) for name in (target.id, target.name, *aliases_of(target)) if name
            }
            set_aliases(
                target,
                [*aliases_of(target), *(name for name in gained[updated.id] if name not in have)],
            )
            return target

        catalog_access.merge_and_record(
            "stellar_catalog", [record for record in records if record.id in gained], add_aliases
        )
    except (AstrometricsError, sqlite3.Error, OSError) as error:
        logger.warning("The SIMBAD names could not be added to the star records: %s", error)
        return 0
    return len(gained)


def _viewer_copy_place(stack_path: str, width: int, height: int) -> tuple[int, int, int, int]:
    """Find where the viewer's copy of the stack sits on the stack.

    Parameters
    ----------
    stack_path : `str`
        The stack.
    width, height : `int`
        The stack's size.

    Returns
    -------
    place : `tuple` [`int`, `int`, `int`, `int`]
        ``(x0, y0, width, height)`` of the copy on the stack: the whole stack
        when there is no copy, it has the same size, or its crop is unknown.
    """
    from astrometricslib.pipelines.stacking.post_processing.stack_crop import (
        CROP_HEIGHT_KEYWORD,
        CROP_WIDTH_KEYWORD,
        CROP_X0_KEYWORD,
        CROP_Y0_KEYWORD,
    )
    from astrometricslib.utilities.stack_preview_path import processed_fits_path_for

    copy_path = processed_fits_path_for(stack_path)
    if not os.path.isfile(copy_path):
        return 0, 0, width, height
    try:
        copy_header = read_header(copy_path)
    except OSError:
        return 0, 0, width, height
    size = (copy_header.get("NAXIS1"), copy_header.get("NAXIS2"))
    if size == (width, height):
        return 0, 0, width, height
    crop = [
        copy_header.get(key)
        for key in (CROP_X0_KEYWORD, CROP_Y0_KEYWORD, CROP_WIDTH_KEYWORD, CROP_HEIGHT_KEYWORD)
    ]
    if None in crop or (crop[2], crop[3]) != size:
        return 0, 0, width, height
    return int(crop[0]), int(crop[1]), int(crop[2]), int(crop[3])


def _read_solution(stack_path: str, drivers: Any) -> tuple[WCS, bool, Any]:
    """Give the stack's plate solution, solving and saving it if needed.

    Parameters
    ----------
    stack_path : `str`
        The stack.
    drivers : `Drivers` or `None`
        The plate solver to use when a solve is needed.

    Returns
    -------
    wcs : `astropy.wcs.WCS`
        The solution.
    reused : `bool`
        True when the stack already carried it.
    header : `astropy.io.fits.Header`
        The stack's header after any write.

    Raises
    ------
    InvalidArgumentError
        When the stack cannot be solved.
    """
    from astrometricslib._internal.drivers.fits_access import header_is_plate_solved
    from astrometricslib.pipelines.stacking.stage import ensure_stack_plate_solution

    header = read_header(stack_path)
    reused = header_is_plate_solved(header)
    wcs, reason, _ = ensure_stack_plate_solution(stack_path, drivers)
    if wcs is None:
        raise InvalidArgumentError(f"The stack could not be plate-solved: {reason}.")
    if not reused:
        header = read_header(stack_path)
    saved_wcs = celestial_wcs(header)
    return (saved_wcs if saved_wcs is not None else wcs), reused, header


def _search_field_objects(
    stack_path: str,
    header: Any,
    wcs: WCS,
    width: int,
    height: int,
    stars: list[NamedDetection],
    identifier: StarIdentifier,
) -> FieldObjectSearch:
    """Look for the catalog objects the stack shows.

    The extended detections are the point-source test's dropped ones (the
    saved detection list; ``None`` when there is no valid file) and the kept
    detections that match no catalog star. The matched stars are masked in
    the brightness test.

    Parameters
    ----------
    stack_path : `str`
        The stack.
    header : `astropy.io.fits.Header`
        The stack's header.
    wcs : `astropy.wcs.WCS`
        The stack's plate solution.
    width, height : `int`
        The stack's size.
    stars : `list` [`NamedDetection`]
        The detections, matched and unmatched (no catalog-only stars).
    identifier : `StarIdentifier`
        Holds the SIMBAD driver.

    Returns
    -------
    search : `FieldObjectSearch`
        The objects tested, or a status that says why there are none.
    """

    def load_image() -> np.ndarray:
        """Read the stack's pixels as loaded, one plane for a color stack.

        Returns
        -------
        data : `numpy.ndarray`
            The 2-D image.
        """
        data = np.asarray(AstrometricsImage(stack_path).data)
        return np.asarray(collapse_to_2d(data) if data.ndim == 3 else data, dtype=float)

    return find_field_objects(
        identifier.simbad,
        wcs,
        width,
        height,
        dropped_detections=read_saved_dropped_detections(stack_path),
        unmatched_detections=[(star.x, star.y) for star in stars if star.kind == "unmatched"],
        matched_stars=[(star.x, star.y) for star in stars if star.kind == "matched"],
        kept_detection_count=len(stars),
        load_image=load_image,
        is_spectrum=filter_is_spectral(str(header.get("FILTER", ""))),
    )


def identify_stack_stars(
    stack_path: str,
    *,
    config: Any = None,
    drivers: Any = None,
    progress: ProgressReport | None = None,
    should_stop: StopCheck | None = None,
    wcs: WCS | None = None,
    wcs_solved_this_run: bool = False,
    job_id: str | None = None,
    queried_at: datetime | None = None,
    identifier: StarIdentifier | None = None,
) -> StackIdentification:
    """Name every detected star of an imaging stack (see the module text).

    Parameters
    ----------
    stack_path : `str`
        The imaging stack. A raw frame is refused.
    config : `AppConfiguration`, optional
        The settings.
    drivers : `Drivers`, optional
        The plate solver and SIMBAD driver.
    progress : `Callable`, optional
        Called with the share done (0 to 1) and a sentence.
    should_stop : `Callable`, optional
        Returns True to stop; the work stops before its next step or tile.
    wcs : `astropy.wcs.WCS`, optional
        The stack's plate solution, when the caller has just solved it (an
        astrometry run). It is used as it is: the stack's header is not read
        for a solution and nothing is solved. The stack's viewer copy gets it
        when it has none. Left out, the stack's saved solution is used, or
        the stack is solved (`_read_solution`).
    wcs_solved_this_run : `bool`, optional
        With ``wcs``, whether the caller solved it in this run (`True`) or
        took it from the stack's header (`False`). Recorded in the result.
    job_id : `str`, optional
        The id of the job doing the work, saved in the record.
    queried_at : `datetime`, optional
        The time to record as the day SIMBAD was asked (pipeline code does not
        read the clock; the caller gives it). Without it the record has none.
    identifier : `StarIdentifier`, optional
        The identifier of an astrometry run on this stack. Its Gaia field
        and its SIMBAD answer are reused, so the catalogs are not asked
        again. Its image header must already be set (the run does that).
        Left out, a new identifier reads the Gaia tiles and asks SIMBAD.

    Returns
    -------
    identification : `StackIdentification`
        The named stars. It is also saved next to the stack.

    Raises
    ------
    InvalidArgumentError
        When the file is not a stack, or it cannot be plate-solved.

    Notes
    -----
    A `RunAbandonedError` passes through when `should_stop`
    asked to stop.
    """
    if config is None:
        from astrometricslib.foundation.config import get_configuration

        config = get_configuration()
    header = read_header(stack_path)
    if int(header.get("STACKCNT", 0) or 0) <= 1:
        raise InvalidArgumentError("Star names are made for stacks only, not for single frames.")

    _report(progress, 0.05, "Checking the stack's plate solution")
    if wcs is None:
        wcs, reused, header = _read_solution(stack_path, drivers)
    else:
        from astrometricslib.pipelines.stacking.stage import save_solution_in_viewer_copy

        reused = not wcs_solved_this_run
        # A solution made this run replaces the copy's older one.
        save_solution_in_viewer_copy(stack_path, wcs, replace=wcs_solved_this_run)
    _check(should_stop)
    width, height = int(header["NAXIS1"]), int(header["NAXIS2"])
    _report(progress, _PROGRESS_SOLVED, "Reading the stack's detected stars")
    detections = measure_detections_in_file(stack_path).stars
    _check(should_stop)

    if identifier is None:
        identifier = StarIdentifier(config, drivers=drivers)
        identifier.use_image_header(header)
        reuse_run_catalogs = False
    else:
        reuse_run_catalogs = True
    prediction = identifier.gaia_depth_prediction
    depth = identifier._gaia_query_depth()
    tiles = tiles_under_image(wcs, width, height)
    _report(progress, _PROGRESS_DETECTED, "Filling the Gaia sky tiles under the stack")
    if reuse_run_catalogs:
        # The run's own field when its tiles and depth match; else one load.
        field = identifier._prepare_field_gaia_stars(wcs, width, height)
    else:
        fetch, reason = make_gaia_tile_fetcher()
        from astrometricslib._internal.drivers import catalog_store

        missing_before = len(catalog_store.missing_tiles(config, tiles, depth))
        if fetch is not None:
            fetch = _counting_fetcher(fetch, missing_before, progress, should_stop)
        field = load_field_gaia_stars(config, tiles, depth, fetch, skipped_reason=reason)
    _check(should_stop)

    notes: list[str] = []
    why = field.skipped_reason or "their download failed"
    if field.shallow_tiles:
        notes.append(
            f"{len(field.shallow_tiles)} of {len(field.tiles)} Gaia sky tiles have no stars fainter than the "
            f"downloaded catalog's limit ({why}); only fainter stars there are not named from Gaia."
        )
    empty_count = len(field.missing_tiles) - len(field.shallow_tiles)
    if empty_count:
        notes.append(
            f"{empty_count} of {len(field.tiles)} Gaia sky tiles are not in the cache ({why}); "
            "stars there are not named from Gaia."
        )

    # Gaia positions at the stack's date.
    gaia_coords = None
    gaia_table = field.table
    if gaia_table is not None:
        observation_time = read_observation_time(header)
        ra = np.asarray(gaia_table["ra"], dtype=float)
        dec = np.asarray(gaia_table["dec"], dtype=float)
        if observation_time is not None:
            ra, dec = propagate_gaia_positions(
                ra,
                dec,
                np.asarray(gaia_table["pmra"], dtype=float),
                np.asarray(gaia_table["pmdec"], dtype=float),
                observation_time,
            )
        gaia_coords = SkyCoord(ra=ra * u.deg, dec=dec * u.deg)

    # Name each request for what it asks: when the local catalogs answered,
    # SIMBAD is not asked for star names at all.
    naming_stage = (
        "Naming the stars from the local catalogs"
        if identifier.simbad_skipped_for_local_answers
        else "Asking SIMBAD for the stars' familiar names"
    )
    _report(progress, _PROGRESS_TILES_DONE, naming_stage)
    simbad_coords, simbad_names, simbad_note = _simbad_names(identifier, wcs, width, height)
    if simbad_note:
        notes.append(simbad_note)
    _check(should_stop)
    _report(progress, _PROGRESS_SIMBAD_DONE, "Matching the detections to the catalogs")

    stars = _name_saturated_cores(
        detections,
        lambda found: _match(found, wcs, gaia_table, gaia_coords, simbad_coords, simbad_names),
        identifier.saturated_cores if reuse_run_catalogs else _stack_cores(stack_path, header),
        wcs,
        identifier.local_catalog_folder,
        epoch_of(identifier.stack_mid_time or identifier.observation_time),
    )
    match_radius = float(resolve(CATALOG_MATCH_RADIUS_ARCSEC).value)
    if simbad_note:
        kept_names = _carry_over_stored_names(stars, _read_previous_stars(stack_path), match_radius)
        if kept_names:
            reason = "live SIMBAD is off" if simbad_note == LIVE_SIMBAD_OFF_NOTE else "SIMBAD was not reached"
            notes.append(f"{kept_names} names kept from the earlier run because {reason}.")
    alias_records_updated = _record_simbad_aliases(config, stars, simbad_names)
    predicted_limit = (
        float(prediction.limiting_magnitude)
        if prediction is not None and prediction.limiting_magnitude is not None
        else depth - 1.0
    )
    limit = predicted_limit - CATALOG_ONLY_MARGIN_MAG
    catalog_only = _catalog_only(stars, wcs, width, height, gaia_table, gaia_coords, limit)
    matched = sum(1 for star in stars if star.kind == "matched")
    chance_share = chance_concentration(
        match_radius,
        float(resolve(SOLUTION_CHECK_RADIUS_FACTOR).value) * match_radius,
        field_catalog_density(field, wcs, width, height),
    )
    offset_x, offset_y, viewer_width, viewer_height = _viewer_copy_place(stack_path, width, height)
    identification = StackIdentification(
        path=stack_path,
        width=width,
        height=height,
        solution_reused=reused,
        stars=[*stars, *catalog_only],
        matched_count=matched,
        unmatched_count=len(stars) - matched,
        catalog_only_count=len(catalog_only),
        gaia_depth=float(depth),
        catalog_only_limit=limit,
        gaia_tiles_missing=len(field.missing_tiles),
        simbad_used=simbad_coords is not None and not simbad_note,
        notes=notes,
        viewer_offset_x=offset_x,
        viewer_offset_y=offset_y,
        viewer_width=viewer_width,
        viewer_height=viewer_height,
        alias_records_updated=alias_records_updated,
        match_radius_arcsec=match_radius,
        wcs_source="reused from the stack's header" if reused else "solved in this run",
        gaia_release=GAIA_RELEASE,
        simbad_queried_at=(
            queried_at.astimezone(UTC).isoformat(timespec="seconds")
            if simbad_coords is not None and queried_at is not None
            else None
        ),
        job_id=job_id,
        chance_match_share=chance_share,
    )
    # The objects are looked for only when the run is complete: with missing
    # catalogs, real stars would count as unmatched detections.
    field_objects = None
    if identification.gaia_tiles_missing == 0 and (
        identification.simbad_used or _offline_objects_available()
    ):
        _report(progress, _PROGRESS_MATCHED, "Looking for the objects in the field")
        field_objects = _search_field_objects(stack_path, header, wcs, width, height, stars, identifier)
    _save(stack_path, identification, field_objects)
    _report(progress, 1.0, "Done")
    return identification


def _keep_closest(claims: list[tuple[str, ...]], separations: list[float]) -> list[bool]:
    """Let each catalog star name only its closest detection.

    Detections are taken from the closest to the farthest. A detection is
    kept when none of the catalog stars it claims is already taken by a
    closer one; a kept detection takes all its stars. A detection that is
    not kept takes none, so it cannot block a farther one. Equal separations
    are settled by the lower position in the list.

    Parameters
    ----------
    claims : `list` [`tuple` [`str`, ...]]
        For each detection, keys naming the catalog stars it picked (for
        example the Gaia number and the SIMBAD record). May be empty.
    separations : `list` [`float`]
        For each detection, its distance to its catalog star (any common
        unit). A detection with no claim is always kept.

    Returns
    -------
    keep : `list` [`bool`]
        True where the detection keeps its catalog star.
    """
    keep = [True] * len(claims)
    taken: set[str] = set()
    for number in sorted(range(len(claims)), key=lambda index: (separations[index], index)):
        if any(key in taken for key in claims[number]):
            keep[number] = False
        else:
            taken.update(claims[number])
    return keep


def _is_other_gaia_star(simbad_star: SimbadStarNames, gaia_source_id: str | None) -> bool:
    """Tell whether a SIMBAD star by position is a neighbor of the Gaia match.

    SIMBAD's star nearest a detection can be a close neighbor of the Gaia
    star the detection matched. SIMBAD lists a Gaia DR3 number for it, and
    the number differs from the matched one, so its name belongs to another
    star. No new question is asked: the number is already in the answer.

    Parameters
    ----------
    simbad_star : `SimbadStarNames`
        The SIMBAD star nearest the detection.
    gaia_source_id : `str` or `None`
        The Gaia DR3 number the detection matched, if any.

    Returns
    -------
    other : `bool`
        True when both numbers are known and differ.
    """
    if gaia_source_id is None or simbad_star.gaia_source_id is None:
        return False
    return str(simbad_star.gaia_source_id) != str(gaia_source_id)


def _match(
    detections: list[Any],
    wcs: WCS,
    gaia_table: Any,
    gaia_coords: SkyCoord | None,
    simbad_coords: SkyCoord | None,
    simbad_names: list[SimbadStarNames],
) -> list[NamedDetection]:
    """Give each detection its catalog star, name and library id.

    A detection whose Gaia star SIMBAD lists by Gaia number takes that
    SIMBAD star's name; otherwise it takes the nearest SIMBAD star within the
    match radius, unless that star lists a different Gaia number (it is a
    neighbor, `_is_other_gaia_star`), and otherwise the Gaia number. A
    catalog star names only its closest detection (`_keep_closest`); a
    farther detection that picked the same star is ``Unnamed star`` with no
    library id. The detections are placed on the sky through the full plate
    solution, distortion terms included (`catalog_matching.pixels_to_sky`).

    Parameters
    ----------
    detections : `list`
        The stack's detected stars (1-based ``x`` and ``y``).
    wcs : `astropy.wcs.WCS`
        The stack's plate solution.
    gaia_table : `astropy.table.Table` or `None`
        The Gaia stars of the filled tiles.
    gaia_coords : `SkyCoord` or `None`
        Their positions at the stack's date, in the table's order.
    simbad_coords : `SkyCoord` or `None`
        SIMBAD's star positions.
    simbad_names : `list` [`SimbadStarNames`]
        The names of SIMBAD's stars, in the order of `simbad_coords`.

    Returns
    -------
    stars : `list` [`NamedDetection`]
        One per detection, in the detections' order.
    """
    if not detections:
        return []
    radius = float(resolve(CATALOG_MATCH_RADIUS_ARCSEC).value)
    pixel_x = np.array([detection.x - 1.0 for detection in detections])
    pixel_y = np.array([detection.y - 1.0 for detection in detections])
    ra, dec = pixels_to_sky(wcs, pixel_x, pixel_y)
    coords = SkyCoord(ra=ra * u.deg, dec=dec * u.deg)
    gaia_index, gaia_separation = nearest_catalog_entries(coords, gaia_coords)
    simbad_index, simbad_separation = nearest_catalog_entries(coords, simbad_coords)
    simbad_by_gaia = {
        str(names.gaia_source_id): index
        for index, names in enumerate(simbad_names)
        if names.gaia_source_id is not None
    }
    # First pass: each detection's nearest catalog stars, as a nearest-neighbor
    # match gives them. Two detections may name the same star here.
    candidates: list[tuple[str | None, int | None, float]] = []
    for number in range(len(detections)):
        source_id = None
        simbad_choice: int | None = None
        separation = math.inf
        if gaia_separation[number] < radius and gaia_table is not None and gaia_coords is not None:
            source_id = str(gaia_table[int(gaia_index[number])]["source_id"])
            separation = float(gaia_separation[number])
        if source_id is not None and source_id in simbad_by_gaia:
            simbad_choice = simbad_by_gaia[source_id]
        elif simbad_separation[number] < radius and not _is_other_gaia_star(
            simbad_names[int(simbad_index[number])], source_id
        ):
            simbad_choice = int(simbad_index[number])
            separation = min(separation, float(simbad_separation[number]))
        candidates.append((source_id, simbad_choice, separation))
    # Second pass: a catalog star names only its closest detection. The others
    # that picked it become unnamed, as a detection with no catalog star is.
    keep = _keep_closest(
        [
            tuple(
                key
                for key in (
                    f"gaia:{source_id}" if source_id is not None else None,
                    f"simbad:{simbad_choice}" if simbad_choice is not None else None,
                )
                if key is not None
            )
            for source_id, simbad_choice, _ in candidates
        ],
        [separation for _, _, separation in candidates],
    )
    stars: list[NamedDetection] = []
    for number in range(len(detections)):
        source_id, simbad_choice, _ = candidates[number] if keep[number] else (None, None, math.inf)
        g_mag = None
        star_ra, star_dec = float(ra[number]), float(dec[number])
        if source_id is not None and gaia_table is not None and gaia_coords is not None:
            row = gaia_table[int(gaia_index[number])]
            magnitude = float(row["phot_g_mean_mag"])
            g_mag = magnitude if math.isfinite(magnitude) else None
            star_ra = float(gaia_coords[int(gaia_index[number])].ra.deg)
            star_dec = float(gaia_coords[int(gaia_index[number])].dec.deg)
        elif simbad_choice is not None and simbad_coords is not None:
            # No Gaia star (a saturated star often has none): SIMBAD's own
            # position, not the centroid, which is off by several arcseconds.
            star_ra = float(simbad_coords[simbad_choice].ra.deg)
            star_dec = float(simbad_coords[simbad_choice].dec.deg)
        chosen = simbad_names[simbad_choice] if simbad_choice is not None else None
        if chosen is not None:
            name, aliases = chosen.name, list(chosen.aliases)
            name_source = "local" if isinstance(chosen, _LocalStarNames) else "simbad"
        elif source_id is not None:
            name, name_source, aliases = gaia_record_id(source_id), "gaia", []
        else:
            name, name_source, aliases = UNNAMED_STAR, "none", []
        stars.append(
            NamedDetection(
                id=f"detection-{number}",
                name=name,
                kind="matched" if name_source != "none" else "unmatched",
                x=float(pixel_x[number]) + 1.0,
                y=float(pixel_y[number]) + 1.0,
                ra_deg=star_ra,
                dec_deg=star_dec,
                g_mag=g_mag,
                gaia_source_id=source_id,
                name_source=name_source,
                aliases=aliases,
                library_id=_library_id(
                    source_id,
                    None
                    if chosen is None or (source_id is not None and isinstance(chosen, _LocalStarNames))
                    else chosen.record_id,
                ),
            )
        )
    return stars


def _catalog_only(
    stars: list[NamedDetection],
    wcs: WCS,
    width: int,
    height: int,
    gaia_table: Any,
    gaia_coords: SkyCoord | None,
    limit: float,
) -> list[NamedDetection]:
    """List the Gaia stars that should show in the stack but have no detection.

    Returns
    -------
    stars : `list` [`NamedDetection`]
        Gaia stars brighter than `limit`, inside the stack, with no detection
        within the match radius, brightest first, at most
        `CATALOG_ONLY_LIMIT`.
    """
    if gaia_table is None or gaia_coords is None or len(gaia_table) == 0:
        return []
    magnitudes = np.asarray(gaia_table["phot_g_mean_mag"], dtype=float)
    bright = np.flatnonzero(np.isfinite(magnitudes) & (magnitudes < limit))
    if bright.size == 0:
        return []
    coords = gaia_coords[bright]
    pixel_x, pixel_y = wcs.world_to_pixel(coords)
    inside = (pixel_x >= 0) & (pixel_x <= width - 1) & (pixel_y >= 0) & (pixel_y <= height - 1)
    matched_ids = {star.gaia_source_id for star in stars if star.gaia_source_id}
    detected = (
        SkyCoord(ra=[star.ra_deg for star in stars] * u.deg, dec=[star.dec_deg for star in stars] * u.deg)
        if stars
        else None
    )
    _, detection_separation = nearest_catalog_entries(coords, detected)
    near_detection = detection_separation < float(resolve(CATALOG_MATCH_RADIUS_ARCSEC).value)
    order = np.argsort(magnitudes[bright])
    found: list[NamedDetection] = []
    for position in order:
        if len(found) >= CATALOG_ONLY_LIMIT:
            break
        if not inside[position] or near_detection[position]:
            continue
        row = gaia_table[int(bright[position])]
        source_id = str(row["source_id"])
        if source_id in matched_ids:
            continue
        found.append(
            NamedDetection(
                id=f"gaia-{source_id}",
                name=gaia_record_id(source_id),
                kind="catalog_only",
                x=float(pixel_x[position]) + 1.0,
                y=float(pixel_y[position]) + 1.0,
                ra_deg=float(coords[position].ra.deg),
                dec_deg=float(coords[position].dec.deg),
                g_mag=float(magnitudes[bright[position]]),
                gaia_source_id=source_id,
                name_source="gaia",
                library_id=gaia_record_id(source_id),
            )
        )
    return found


def identify_stack(stack_path: str, *, config: Any = None, drivers: Any = None) -> StackIdentification:
    """Name the detected stars of a stack, reporting to the current job.

    This is the standalone, job-reporting form of the naming (the astrometry
    run calls `identify_stack_stars` itself, with its own plate solution). It
    runs `identify_stack_stars` with the job context: the share done and a
    sentence go to the current job (see `get_current_job`), and a run given
    up on (see `bind_abandonment`) stops before the next step or Gaia tile.

    Parameters
    ----------
    stack_path : `str`
        The imaging stack. A raw frame is refused.
    config : `AppConfiguration`, optional
        The settings.
    drivers : `Drivers`, optional
        The plate solver and SIMBAD driver.

    Returns
    -------
    identification : `StackIdentification`
        The named stars. It is also saved next to the stack.
    """
    from astrometricslib.foundation.jobs.runner import current_job_id, get_current_job
    from astrometricslib.foundation.run_abandonment import raise_if_abandoned

    def report(share: float, message: str) -> None:
        """Pass one progress step to the current job, if there is one.

        Parameters
        ----------
        share : `float`
            The share done, 0 to 1.
        message : `str`
            What is being done.
        """
        job = get_current_job()
        if job is not None:
            job.mark("running", round(share * 100), message=message)

    def stopped() -> bool:
        """Raise when the run was given up on; otherwise say to go on.

        Returns
        -------
        stop : `bool`
            Always `False`: a run given up on raises `RunAbandonedError`.
        """
        raise_if_abandoned()
        return False

    # The run's SIMBAD questions share one time limit, as in an astrometry run.
    with simbad_time_budget():
        return identify_stack_stars(
            stack_path,
            config=config,
            drivers=drivers,
            progress=report,
            should_stop=stopped,
            job_id=current_job_id(),
        )
