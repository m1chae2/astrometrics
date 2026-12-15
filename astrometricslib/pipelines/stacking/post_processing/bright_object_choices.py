"""Purpose: List the nebulae and galaxies in a stack's field.

Description: A field can hold a nebula or galaxy that is not the target: M 52
is an open cluster, and the Bubble Nebula is in the same picture. This module
lists such objects from SIMBAD. The cluster-nebula preview step
(`cluster_nebula`) uses the list to find a nebula around a cluster. (The
masked stretch picks the object it protects from the stack's labels file;
see `masked_stretch`.)

1. The stack's plate solution (its sky coordinate header) gives the sky area
   the stack covers. A stack without one cannot be listed.
2. SIMBAD is asked for the objects inside a circle around that area whose main
   type is a nebula or a galaxy (see `target_object_category`).
3. The objects that fall inside the stack's pixels are kept.
4. The list is cleaned (`clean_candidates`). The query, the common-name
   rules and the cleaning that has no size limit live in
   `pipelines/shared/field_object_catalog.py`; this module adds the size
   limits and the cap. SIMBAD lists the HII regions,
   clusters and knots inside a large galaxy as objects of their own, and
   they would bury the galaxy. An object is dropped when it lies inside the
   radius (half the major axis) of a larger listed object (one that fits in
   the frame), unless its own
   major axis is at least `KEEP_INSIDE_OTHER_ARCMIN`. An object with no
   common name (M, NGC, IC, Sh2, LBN, vdB, Abell, UGC or PGC, read from its
   SIMBAD identifiers) is dropped when it has no size or is smaller than
   `MINIMUM_UNNAMED_ARCMIN`. Each kept object is shown by its best common
   name, for example "NGC 7635" rather than a survey component label.
   Candidates ("?" types) and objects under `MINIMUM_LISTED_ARCMIN` are
   dropped. So are objects of a type that is not seen as an optical nebula
   (only the types in `OPTICAL_TYPES` stay: emission, reflection, planetary
   and supernova-remnant nebulae and single galaxies; dark nebulae, clouds,
   shells, X-ray and radio sources and groups of galaxies go), unnamed
   objects from infrared or X-ray surveys (`INFRARED_NAME_PATTERN`) and
   objects whose major axis is more than `MAXIMUM_FRAME_FRACTION` of the
   frame's short side. The rest are ranked by
   how much they could matter in the picture: objects with a common name
   first, then objects with a SIMBAD magnitude, brightest first (V, else B,
   else G), then by common-name catalog, then by size. Only the top
   `MAXIMUM_LISTED_OBJECTS` are listed.
5. SIMBAD's answers are kept in the library's stored catalog answers (see
   ``drivers/catalog_cache.py``), not beside the stack. The question is asked
   about a rounded circle (`footprint_circle`), so a new stack of the same
   field reuses the stored answer. The next call reads it without asking
   SIMBAD until it is older than the SIMBAD lifetime.

SIMBAD being unreachable is a status, not an error: stored answers are used
when there are any; otherwise the answer has no objects and a message that
says so.
"""

import logging
import math
import os

from astrometricslib._internal.drivers.catalog_cache import catalog_use_scope
from astrometricslib._internal.drivers.fits_access import read_header
from astrometricslib._internal.drivers.interfaces.simbad_driver import SimbadDriver
from astrometricslib.foundation.errors import ExternalServiceError
from astrometricslib.models.processing_results import BrightObjectChoice, BrightObjectChoices
from astrometricslib.pipelines.shared.field_object_catalog import (
    KEEP_INSIDE_OTHER_ARCMIN,
    MENU_COMMON_NAME_PATTERNS,
    MINIMUM_UNNAMED_ARCMIN,
    OPTICAL_TYPES,
    FieldObjectCandidate,
    best_common_names,
    build_footprint_query,
    candidates_from_table,
    clean_field_objects,
    common_name_rank,
    footprint_circle,
)
from astrometricslib.pipelines.shared.header_wcs import celestial_wcs
from astrometricslib.pipelines.stacking.post_processing.stack_image import pixel_scale_arcsec

logger = logging.getLogger(__name__)

MESSAGE_NO_STACK = "The target has no stack yet."
MESSAGE_NO_SOLUTION = "Run Astrometry first to list objects in the frame"
MESSAGE_SIMBAD_UNREACHABLE = "SIMBAD could not be reached, so the objects in the frame are not listed."
MESSAGE_NONE_FOUND = "SIMBAD lists no nebula or galaxy in this frame."

# An object whose major axis is more than this fraction of the frame's short
# side is dropped, and is not used as a container for other objects. Such an
# object fills the frame, so there is no sky left around it to protect it
# from, and it is not a small bright object to enhance. Design choice: 1.0
# keeps a target that just fills the frame (a galaxy such as M 31) while
# dropping structures several frames wide.
MAXIMUM_FRAME_FRACTION = 1.0

# An object with a known major axis under this many arcminutes is dropped: it
# is too small to protect in a preview. Design choice.
MINIMUM_LISTED_ARCMIN = 1.0

# The most objects the list holds. A big galaxy lists dozens of nebulae and
# remnants; a short list keeps the objects that matter.
# Design choice (the user asked for the top 5).
MAXIMUM_LISTED_OBJECTS = 5


# The list's row model is the shared one.
_Candidate = FieldObjectCandidate

__all__ = [
    "KEEP_INSIDE_OTHER_ARCMIN",
    "MAXIMUM_FRAME_FRACTION",
    "MAXIMUM_LISTED_OBJECTS",
    "MINIMUM_LISTED_ARCMIN",
    "MINIMUM_UNNAMED_ARCMIN",
    "build_footprint_query",
    "clean_candidates",
    "common_name_rank",
    "footprint_circle",
    "list_bright_object_choices",
]


def clean_candidates(
    candidates: list[_Candidate],
    common_names: dict[int, str],
    frame_short_side_arcmin: float | None = None,
) -> list[BrightObjectChoice]:
    """Make the list: the shared cleaning, the size limits and the top objects.

    The shared step (`clean_field_objects`) keeps the objects of a type in
    `OPTICAL_TYPES` and drops candidates ("?" types), unnamed small or
    infrared-survey objects and the parts of a larger object. Here, objects
    under `MINIMUM_LISTED_ARCMIN` and objects larger than
    `MAXIMUM_FRAME_FRACTION` of the frame (which are also not containers of
    named objects) are dropped too. The rest are ranked (magnitude first,
    brightest first; then major axis, largest first; then common-name
    catalog) and the top `MAXIMUM_LISTED_OBJECTS` are returned.

    Parameters
    ----------
    candidates : `list` [`_Candidate`]
        The candidates, nearest the center first.
    common_names : `dict` [`int`, `str`]
        The best common name by SIMBAD's object number.
    frame_short_side_arcmin : `float`, optional
        The frame's short side in arcminutes; `None` applies no size limit.

    Returns
    -------
    objects : `list` [`BrightObjectChoice`]
        The kept objects, best first, shown by common name.
    """
    limit = None if frame_short_side_arcmin is None else MAXIMUM_FRAME_FRACTION * frame_short_side_arcmin
    cleaned = clean_field_objects(
        candidates,
        common_names,
        object_types=OPTICAL_TYPES,
        name_patterns=MENU_COMMON_NAME_PATTERNS,
        container_limit_arcmin=limit,
        for_labels=False,
    )
    kept: list[tuple[tuple[bool, bool, float, int, float], BrightObjectChoice]] = []
    for candidate in cleaned:
        axis = candidate.choice.major_axis_arcmin
        if axis is not None and (axis < MINIMUM_LISTED_ARCMIN or (limit is not None and axis > limit)):
            continue
        name_rank = common_name_rank(candidate.common_name) if candidate.common_name else None
        rank = (
            candidate.common_name is None,
            candidate.magnitude is None,
            candidate.magnitude if candidate.magnitude is not None else 0.0,
            len(MENU_COMMON_NAME_PATTERNS) if name_rank is None else name_rank,
            -(axis or 0.0),
        )
        kept.append((rank, candidate.choice))
    kept.sort(key=lambda entry: entry[0])
    return [choice for _, choice in kept[:MAXIMUM_LISTED_OBJECTS]]


def list_bright_object_choices(
    target_id: str,
    stacked_path: str | None,
    simbad: SimbadDriver,
    *,
    use_cache: bool = True,
) -> BrightObjectChoices:
    """List the nebulae and galaxies SIMBAD places inside a stack.

    Parameters
    ----------
    target_id : `str`
        The target the stack belongs to.
    stacked_path : `str` or `None`
        The target's imaging stack, or `None` when it has none.
    simbad : `SimbadDriver`
        The SIMBAD driver to ask.
    use_cache : `bool`, optional
        Use SIMBAD's stored answers while they are fresh. `False` asks SIMBAD
        again (the stored answer still stands in if SIMBAD cannot be
        reached).

    Returns
    -------
    choices : `BrightObjectChoices`
        The objects, nearest the center first, or no objects and a message
        that says why (no stack, no plate solution, SIMBAD not reached,
        nothing in the frame).
    """
    if not stacked_path or not os.path.isfile(stacked_path):
        return BrightObjectChoices(target_id=target_id, message=MESSAGE_NO_STACK)
    try:
        header = read_header(stacked_path)
        columns, rows = int(header["NAXIS1"]), int(header["NAXIS2"])
    except OSError, KeyError, ValueError, TypeError:
        return BrightObjectChoices(target_id=target_id, message=MESSAGE_NO_SOLUTION)
    wcs = celestial_wcs(header)
    if wcs is None:
        return BrightObjectChoices(target_id=target_id, message=MESSAGE_NO_SOLUTION)
    center_ra, center_dec = (
        float(value) for value in wcs.pixel_to_world_values((columns - 1) / 2, (rows - 1) / 2)
    )
    # The circle reaches the farthest corner, with a 10 percent margin.
    radius_deg = 1.1 * 0.5 * math.hypot(columns, rows) * pixel_scale_arcsec(wcs) / 3600.0
    center_ra, center_dec, radius_deg = footprint_circle(center_ra, center_dec, radius_deg)
    with catalog_use_scope(refresh=not use_cache) as use_log:
        try:
            table = simbad.query_tap(build_footprint_query(center_ra, center_dec, radius_deg))
        except ExternalServiceError as error:
            logger.warning("Objects in the frame of '%s' not listed: %s", stacked_path, error)
            return BrightObjectChoices(target_id=target_id, message=MESSAGE_SIMBAD_UNREACHABLE)
        objects = _choices_from_table(table, wcs, columns, rows, simbad)
    return BrightObjectChoices(
        target_id=target_id,
        objects=objects,
        message=None if objects else MESSAGE_NONE_FOUND,
        from_cache=bool(use_log.uses) and use_log.live_calls == 0,
    )


def _choices_from_table(
    table: object, wcs: object, columns: int, rows: int, simbad: SimbadDriver
) -> list[BrightObjectChoice]:
    """Pick, clean and name the SIMBAD objects that lie in the stack.

    Parameters
    ----------
    table : `astropy.table.Table` or `None`
        SIMBAD's answer for the footprint circle.
    wcs : `astropy.wcs.WCS`
        The stack's sky solution.
    columns, rows : `int`
        The stack's size in pixels.
    simbad : `SimbadDriver`
        The SIMBAD driver, asked for common names.

    Returns
    -------
    objects : `list` [`BrightObjectChoice`]
        The kept objects, nearest the center first.
    """
    candidates = candidates_from_table(table, wcs, columns, rows)
    short_side_arcmin = min(columns, rows) * pixel_scale_arcsec(wcs) / 60.0
    return clean_candidates(
        candidates, best_common_names(simbad, candidates, MENU_COMMON_NAME_PATTERNS), short_side_arcmin
    )
