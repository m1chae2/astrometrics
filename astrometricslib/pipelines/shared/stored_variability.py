"""Fills in what the catalogs say about each star from the stored answers.

A star the catalogs list as variable must not serve as a comparison star in
photometry. SIMBAD, the AAVSO Variable Star Index (VSX) and Gaia DR3's
variability classes each say so in their own way (see
`models/known_variability.py`). A saved star may lack one of the three
answers, for example because SIMBAD could not be reached the day the star was
identified. This module fills the blank answers on the in-memory stars from
the library's stored catalog answers (see ``drivers/catalog_cache.py``):

- VSX answers come from the downloaded VSX file first (no request; type,
  brightness range and period). Only when that file is missing are they asked
  through the stored sky tiles the backfill script uses
  (`variable_star_catalogs`), live only for a tile that was never stored or is
  past its lifetime.
- Gaia answers come from the downloaded Gaia catalog's variability flag
  (no request). A star that catalog does not hold is asked through those
  stored sky tiles in the same way.
- SIMBAD types come from the stored SIMBAD tiles of the field, matched by
  position. They are read from the store only, because the astrometry step
  that names the stars is what asks SIMBAD.

A catalog that cannot be reached and has nothing stored leaves the star's
answer blank, which stays "unverified" and never counts as "not listed". An
unreachable catalog is a status, not an error: the fill logs a warning, lists
the catalog in the report and returns, so the run goes on. The
answers go in the star's catalog values (``catalog.variability`` and
``catalog.object_types``), so a star that no catalog named (``catalog`` is
`None`) has nowhere to hold one and is skipped. The stars are changed in
memory only; saving is the job of the backfill script and the astrometry step.

An astrometry run opens `vizier_time_budget` around the fill, so all of its
VizieR questions (VSX and Gaia variability) share one time limit,
`VIZIER_TIME_BUDGET_SECONDS`. Past it nothing more is sent to VizieR, the
blank answers stay blank and the run goes on, with a warning.
"""

import contextlib
import logging
from collections import Counter
from collections.abc import Generator, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

import astropy.units as u
import numpy as np
from astropy.coordinates import SkyCoord
from astropy.table import vstack

from astrometricslib._internal.drivers import outside_services
from astrometricslib._internal.drivers.local_catalogs import gaia_catalog
from astrometricslib._internal.drivers.local_catalogs.vsx_variables import get_vsx_catalog
from astrometricslib.foundation.errors import ExternalServiceError
from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.service_run import service_run
from astrometricslib.models.catalog_values import CatalogVariability, VsxEntry
from astrometricslib.models.known_variability import (
    GAIA_VARIABLE_FLAG,
    NO_GAIA_MATCH,
    NOT_IN_VSX,
    KnownVariability,
    catalogs_consulted,
    classify_gaia_variable_flag,
    classify_simbad_object_types,
    classify_vsx_type,
    combine_known_variability,
)
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.tuned_parameter import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.shared.optional_catalogs import open_optional_catalog
from astrometricslib.pipelines.shared.simbad_object_types import (
    STAR_REGION_VOTABLE_FIELDS,
    read_simbad_object_types,
)
from astrometricslib.pipelines.shared.star_kinds import stored_position_degrees
from astrometricslib.pipelines.shared.variable_star_catalogs import (
    MATCH_RADIUS_ARCSEC,
    build_position_table,
    gaia_flags_from_classes,
    group_into_fields,
    look_up_gaia_classes,
    look_up_local_vsx,
    look_up_vsx,
    vsx_entries_from_matches,
    vsx_types_from_matches,
)
from astrometricslib.utilities.exceptions import ONLINE_QUERY_ERRORS

logger = logging.getLogger(__name__)


# The longest one astrometry run may wait on VizieR for the variability fill
# in all: every request and its tiles count. On Navi
# (2026-12-16) the fill spent 96 s on two failed VizieR questions: VSX got a
# server error after 60 s, then Gaia variability failed after 36 s. A chosen
# limit, not a measured one: about one slow field question. Past it the blank
# answers stay blank ("unverified"), with a warning. The Gaia tile downloads
# of the plate-fit check are not counted: they have their own time limits.
VIZIER_TIME_BUDGET_SECONDS = TunedParameter(
    name="astrometry.vizier_time_budget_seconds",
    default=60.0,
    unit="s",
    description="The total time one astrometry run may spend waiting on VizieR for variability answers.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    status=EvidenceStatus.DESIGN_ESTIMATE,
)


@contextlib.contextmanager
def vizier_time_budget() -> Generator[None]:
    """Limit the total VizieR time of the work inside a ``with`` block.

    Every VizieR request inside the block shares `VIZIER_TIME_BUDGET_SECONDS`.
    A block inside another one shares the outer block's time.

    Yields
    ------
    None
    """
    seconds = float(resolve(VIZIER_TIME_BUDGET_SECONDS).value)
    with outside_services.service_time_budget(outside_services.VIZIER, seconds):
        yield


@dataclass
class VariabilityFillReport:
    """What `fill_known_variability` did.

    Attributes
    ----------
    filled : `collections.Counter` [`str`]
        For each catalog (``"SIMBAD"``, ``"VSX"``, ``"Gaia DR3"``), how many
        stars got an answer they lacked.
    unreached : `list` [`str`]
        Plain sentences for each catalog that could not be read at all, for the
        run's warning list.
    """

    filled: Counter = field(default_factory=Counter)
    unreached: list[str] = field(default_factory=list)


def catalog_variability_from_answers(
    object_types: Sequence[str],
    gaia_flag: str | None,
    vsx: VsxEntry | None,
    *,
    vsx_asked: bool = False,
) -> CatalogVariability | None:
    """Join what the catalogs said about a star into one record.

    Parameters
    ----------
    object_types : `~collections.abc.Sequence` [`str`]
        The SIMBAD object type codes of the star. Empty when SIMBAD gave none
        (so it was not asked, or has no record).
    gaia_flag : `str` or `None`
        Gaia DR3's ``phot_variable_flag`` (or ``NO_GAIA_MATCH``). `None` when
        Gaia was never asked.
    vsx : `VsxEntry` or `None`
        The star's VSX entry. `None` when VSX was never asked or lists no
        such star (see ``vsx_asked``).
    vsx_asked : `bool`, optional
        `True` when VSX was asked and `vsx` is `None` because it lists no
        such star. Ignored when ``vsx`` is given.

    Returns
    -------
    variability : `CatalogVariability` or `None`
        The combined verdict, the catalogs that were asked and their own
        answers. `None` when no catalog was asked, so there is nothing to say.
    """
    simbad_text = "|".join(object_types)
    gaia_text = gaia_flag or ""
    vsx_text = vsx.type if vsx is not None else (NOT_IN_VSX if vsx_asked else "")
    verdict = combine_known_variability(simbad_text, gaia_text, vsx_text)
    if verdict is KnownVariability.UNKNOWN:
        return None
    return CatalogVariability(
        verdict=verdict,
        catalogs=catalogs_consulted(simbad_text, gaia_text, vsx_text),
        gaia_flag=gaia_flag or None,
        vsx=vsx,
    )


def _answers_of(star: StellarObject) -> tuple[list[str], str | None, VsxEntry | None, bool]:
    """Read the catalog answers a star already holds.

    Parameters
    ----------
    star : `StellarObject`
        A star with catalog values.

    Returns
    -------
    object_types : `list` [`str`]
        The SIMBAD object types.
    gaia_flag : `str` or `None`
        Gaia's flag, `None` when Gaia was never asked.
    vsx : `VsxEntry` or `None`
        The VSX entry, if there is one.
    vsx_asked : `bool`
        Whether VSX was asked (it may list no such star).
    """
    catalog = star.catalog
    variability = catalog.variability
    if variability is None:
        return list(catalog.object_types), None, None, False
    return (
        list(catalog.object_types),
        variability.gaia_flag,
        variability.vsx,
        "VSX" in variability.catalogs,
    )


def _store_answers(
    star: StellarObject,
    *,
    object_types: Sequence[str] | None = None,
    gaia_flag: str | None = None,
    vsx: VsxEntry | None = None,
    vsx_asked: bool | None = None,
) -> None:
    """Put new catalog answers on a star, keeping the ones it has.

    Parameters
    ----------
    star : `StellarObject`
        A star with catalog values. Changed in place.
    object_types : `~collections.abc.Sequence` [`str`], optional
        New SIMBAD object types, when SIMBAD's answer was found.
    gaia_flag : `str`, optional
        New Gaia flag, when Gaia's answer was found.
    vsx : `VsxEntry`, optional
        New VSX entry, when VSX lists the star.
    vsx_asked : `bool`, optional
        Set to `True` when VSX was asked (with or without an entry).
    """
    old_types, old_flag, old_vsx, old_asked = _answers_of(star)
    types = list(object_types) if object_types is not None else old_types
    flag = gaia_flag if gaia_flag is not None else old_flag
    entry = vsx if vsx is not None else old_vsx
    asked = old_asked if vsx_asked is None else (vsx_asked or old_asked)
    star.catalog = star.catalog.model_copy(
        update={
            "object_types": types,
            "variability": catalog_variability_from_answers(types, flag, entry, vsx_asked=asked),
        }
    )


def count_listed_by_source(stars: Iterable[StellarObject]) -> dict[str, int]:
    """Count the stars each catalog lists as variable or suspected variable.

    Parameters
    ----------
    stars : `Iterable` [`StellarObject`]
        The stars to count. A star with no catalog values is listed by none.

    Returns
    -------
    counts : `dict` [`str`, `int`]
        For ``"SIMBAD"``, ``"VSX"``, ``"Gaia DR3"`` and ``"any"``, the number
        of stars listed. A star listed by two catalogs counts once under
        ``"any"``.
    """
    listed = (KnownVariability.KNOWN_VARIABLE, KnownVariability.SUSPECTED_VARIABLE)
    counts = {"SIMBAD": 0, "VSX": 0, "Gaia DR3": 0, "any": 0}
    for star in stars:
        if star.catalog is None:
            continue
        object_types, gaia_flag, vsx, _ = _answers_of(star)
        by_source = {
            "SIMBAD": classify_simbad_object_types("|".join(object_types)) in listed,
            "VSX": classify_vsx_type(vsx.type if vsx is not None else "") in listed,
            "Gaia DR3": classify_gaia_variable_flag(gaia_flag) in listed,
        }
        for name, is_listed in by_source.items():
            counts[name] += int(is_listed)
        counts["any"] += int(any(by_source.values()))
    return counts


def _vsx_entry(vsx_type: str, listed: Any | None) -> VsxEntry:
    """Build a star's VSX record: its type and, if listed, its range.

    Parameters
    ----------
    vsx_type : `str`
        The type `vsx_types_from_matches` chose.
    listed : `Any` or `None`
        The entry `vsx_entries_from_matches` read (maximum, minimum, band,
        period), or `None` when no typed variable matched.

    Returns
    -------
    entry : `VsxEntry`
        The record, with ``range_checked`` set because the range was looked up.
    """
    if listed is None:
        return VsxEntry(type=vsx_type)
    return VsxEntry(
        type=vsx_type,
        bright_mag=listed.bright_magnitude,
        faint_mag=listed.faint_magnitude,
        amplitude_mag=listed.amplitude_mag,
        period_days=listed.period_days,
        band=listed.band,
        range_checked=True,
    )


def _fill_gaia_from_downloaded_catalog(
    stars: Sequence[StellarObject], report: VariabilityFillReport
) -> list[StellarObject]:
    """Fill Gaia's answer from the downloaded catalog's variability flag.

    Parameters
    ----------
    stars : `Sequence` [`StellarObject`]
        Stars with a Gaia source number and no Gaia answer; changed in place.
    report : `VariabilityFillReport`
        Receives the count.

    Returns
    -------
    unanswered : `list` [`StellarObject`]
        The stars the downloaded catalog does not hold.
    """
    numbers = [int(star.catalog.gaia_source_id) for star in stars]  # type: ignore[union-attr,arg-type]
    flagged = {found.source_id: found.variable for found in gaia_catalog.stars_by_source_id(numbers)}
    unanswered = []
    for star, number in zip(stars, numbers, strict=True):
        if number not in flagged:
            unanswered.append(star)
            continue
        _store_answers(star, gaia_flag=GAIA_VARIABLE_FLAG if flagged[number] else NO_GAIA_MATCH)
    report.filled["Gaia DR3"] += len(stars) - len(unanswered)
    return unanswered


def _fill_vsx_and_gaia(stars: Sequence[StellarObject], report: VariabilityFillReport) -> None:
    """Fill the blank VSX and Gaia answers from the stored catalogs.

    Parameters
    ----------
    stars : `Sequence` [`StellarObject`]
        The stars; changed in place. A star with no catalog values is
        skipped.
    report : `VariabilityFillReport`
        Receives the counts and any catalog that could not be read.
    """
    named = [s for s in stars if s.catalog is not None and stored_position_degrees(s) is not None]
    need_vsx = [s for s in named if not _answers_of(s)[3]]
    need_gaia = [s for s in named if _answers_of(s)[1] is None and s.catalog.gaia_source_id]
    if need_gaia:
        need_gaia = _fill_gaia_from_downloaded_catalog(need_gaia, report)
    # The downloaded VSX file answers first; VizieR is asked only when the file
    # is not on the disk.
    local_vsx = open_optional_catalog("VSX", lambda folder: get_vsx_catalog(), None) if need_vsx else None
    for name, needing in (("VSX", need_vsx), ("Gaia DR3", need_gaia)):
        if not needing:
            continue
        table = build_position_table((s.id, *stored_position_degrees(s)) for s in needing)  # type: ignore[misc]
        matched = []
        classes: dict[int, str] = {}
        try:
            for group in group_into_fields(table):
                if name == "VSX":
                    matches = (
                        look_up_local_vsx(table[group], local_vsx)
                        if local_vsx is not None
                        else look_up_vsx(table[group])
                    )
                    if matches is not None:
                        matched.append(matches)
                else:
                    classes.update(look_up_gaia_classes(table[group]))
        except (ExternalServiceError, *ONLINE_QUERY_ERRORS) as unreached:
            logger.warning("%s", unreached)
            report.unreached.append(f"{name} listings could not be read: {unreached}")
            continue
        if name == "VSX":
            all_matches = vstack(matched, metadata_conflicts="silent") if matched else None
            ids = [s.id for s in needing]
            types = vsx_types_from_matches(ids, all_matches)
            ranges = vsx_entries_from_matches(ids, all_matches)
            for star in needing:
                vsx_type = types[star.id]
                entry = None if vsx_type in ("", NOT_IN_VSX) else _vsx_entry(vsx_type, ranges.get(star.id))
                _store_answers(star, vsx=entry, vsx_asked=bool(vsx_type))
        else:
            flags = gaia_flags_from_classes({s.id: s.catalog.gaia_source_id for s in needing}, classes)
            for star in needing:
                if flags.get(star.id):
                    _store_answers(star, gaia_flag=flags[star.id])
        report.filled[name] += len(needing)


def _fill_simbad(stars: Sequence[StellarObject], simbad: Any, report: VariabilityFillReport) -> None:
    """Fill the blank SIMBAD object types from the stored SIMBAD tiles.

    Parameters
    ----------
    stars : `Sequence` [`StellarObject`]
        The stars; changed in place. A star with no catalog values is
        skipped.
    simbad : `Any`
        A SIMBAD driver. Only one with a ``stored_region`` method (the cached
        driver) can be read without a network call; any other is skipped.
    report : `VariabilityFillReport`
        Receives the counts and a note when the field is not stored.
    """
    reader = getattr(simbad, "stored_region", None)
    needing = [
        s
        for s in stars
        if s.catalog is not None and not s.catalog.object_types and stored_position_degrees(s) is not None
    ]
    if reader is None or not needing:
        return
    positions = np.array([stored_position_degrees(s) for s in needing], dtype=float)
    sky = SkyCoord(positions[:, 0] * u.deg, positions[:, 1] * u.deg)
    center = SkyCoord(float(np.mean(positions[:, 0])) * u.deg, float(np.mean(positions[:, 1])) * u.deg)
    radius = float(center.separation(sky).deg.max()) + 0.05
    try:
        table = reader(center, f"{radius:.4f}d", votable_fields=STAR_REGION_VOTABLE_FIELDS, row_limit=5000)
    except (ExternalServiceError, *ONLINE_QUERY_ERRORS) as unreached:
        logger.warning("%s", unreached)
        report.unreached.append(f"SIMBAD types could not be read: {unreached}")
        return
    if table is None or len(table) == 0:
        return
    ra_column = next((c for c in ("ra", "RA_d", "RA") if c in table.colnames), None)
    dec_column = next((c for c in ("dec", "DEC_d", "DEC") if c in table.colnames), None)
    if ra_column is None or dec_column is None:
        return
    entries = SkyCoord(
        np.ma.filled(np.ma.asarray(table[ra_column], dtype=float), np.nan) * u.deg,
        np.ma.filled(np.ma.asarray(table[dec_column], dtype=float), np.nan) * u.deg,
    )
    index, separation, _ = sky.match_to_catalog_sky(entries)
    # The same radius as the VSX and Gaia matches; it follows the run's plate
    # scale (see `variable_star_catalogs.MATCH_RADIUS_ARCSEC`).
    match_radius_arcsec = float(resolve(MATCH_RADIUS_ARCSEC).value)
    for star, entry_index, distance in zip(needing, index, separation.arcsec, strict=True):
        if distance <= match_radius_arcsec:
            types = [code for code in read_simbad_object_types(table[int(entry_index)]).split("|") if code]
            if types:
                _store_answers(star, object_types=types)
                report.filled["SIMBAD"] += 1


@service_run()
def fill_known_variability(stars: Sequence[StellarObject], simbad: Any = None) -> VariabilityFillReport:
    """Fill each star's blank catalog answers from the stored catalog answers.

    The answers go in each star's ``catalog.variability`` (and the SIMBAD
    object types in ``catalog.object_types``). A star with no catalog values
    cannot hold them and is skipped.

    Parameters
    ----------
    stars : `Sequence` [`StellarObject`]
        The stars to fill, in place. An answer a star already has is kept.
    simbad : `SimbadDriver`, optional
        The SIMBAD driver whose stored tiles are read (see `_fill_simbad`).

    Returns
    -------
    report : `VariabilityFillReport`
        How many answers each catalog added, and which catalogs could not be
        read (each is also logged at warning level).
    """
    report = VariabilityFillReport()
    stars = list(stars)
    _fill_simbad(stars, simbad, report)
    _fill_vsx_and_gaia(stars, report)
    return report
