"""Purpose: List the nebulae and galaxies in a stack's field.

Description: The masked stretch (see `masked_stretch`) protects one small
bright smooth object in the preview. By default it looks for the target
itself, and only when the target is a nebula or a galaxy. A field can hold
another object worth protecting: M 52 is an open cluster, and the Bubble
Nebula is in the same picture. This module lists such objects so the user can
choose one.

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

6. Once the chosen stack is plate-solved and astrometry has measured which
   catalog objects it shows (its labels file records the search),
   `list_target_bright_objects` keeps only the objects the stack shows, matched
   by SIMBAD id. Before that, the list is as above.

SIMBAD being unreachable is a status, not an error: stored answers are used
when there are any; otherwise the answer has no objects and a message that
says so.
"""

import logging
import math
import os
from typing import Any

from astrometricslib._internal.drivers.catalog_cache import catalog_use_scope
from astrometricslib._internal.drivers.fits_access import read_header
from astrometricslib._internal.drivers.interfaces.simbad_driver import SimbadDriver
from astrometricslib.foundation.errors import ExternalServiceError, InvalidArgumentError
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
from astrometricslib.pipelines.shared.stack_entries import newest_stack_of, newest_stack_path
from astrometricslib.pipelines.stacking.post_processing.stack_image import pixel_scale_arcsec
from astrometricslib.utilities.stack_labels import read_field_objects, read_labels_record

logger = logging.getLogger(__name__)

MESSAGE_NO_STACK = "The target has no stack yet."
MESSAGE_NO_SOLUTION = "Run Astrometry first to list objects in the frame"
MESSAGE_SIMBAD_UNREACHABLE = "SIMBAD could not be reached, so the objects in the frame are not listed."
MESSAGE_NONE_FOUND = "SIMBAD lists no nebula or galaxy in this frame."
MESSAGE_NONE_SEEN = "Astrometry sees none of the listed nebulae or galaxies in this frame."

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
# remnants; a short menu of the objects that matter is easier to choose from.
# Design choice (the user asked for the top 5).
MAXIMUM_LISTED_OBJECTS = 5


# The menu's row model is the shared one.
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
    "fill_preview_bright_object",
    "footprint_circle",
    "list_bright_object_choices",
    "list_target_bright_objects",
]


def clean_candidates(
    candidates: list[_Candidate],
    common_names: dict[int, str],
    frame_short_side_arcmin: float | None = None,
) -> list[BrightObjectChoice]:
    """Make the menu: the shared cleaning, the size limits and the top objects.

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


def _seen_simbad_ids(stack: Any) -> set[str] | None:
    """Read the SIMBAD ids of the objects a stack shows.

    Parameters
    ----------
    stack : `StackConfigurationResult` or `None`
        The stack the menu is for.

    Returns
    -------
    simbad_ids : `set` [`str`] or `None`
        The ids in the stack's labels file, or `None` when astrometry has not
        measured the stack's objects (no file, an older file, a search that
        did not finish), so the menu keeps every object.
    """
    if stack is None or not stack.stacked_image:
        return None
    record = read_labels_record(str(stack.stacked_image))
    if record is None or (record.get("object_search") or {}).get("status") != "measured":
        return None
    return {entry.simbad_id for entry in read_field_objects(str(stack.stacked_image))}


def list_target_bright_objects(
    target: Any, simbad: SimbadDriver, *, force: bool = False
) -> BrightObjectChoices:
    """List the nebulae and galaxies in a target's imaging stack.

    This is the owner of `processing.enhancement.get_bright_objects`. The
    answer carries the choice saved on the target (``current``). When the
    stack's astrometry has measured the objects it shows, only those are
    listed (`_seen_simbad_ids`).

    Parameters
    ----------
    target : `Target`
        The target whose imaging stack to list.
    simbad : `SimbadDriver`
        The SIMBAD driver.
    force : `bool`, optional
        Ask SIMBAD again even when an answer is stored.

    Returns
    -------
    choices : `BrightObjectChoices`
        The objects, or no objects and the reason, with ``current``.
    """
    choices = list_bright_object_choices(
        target.id, newest_stack_path(target, spectral=False), simbad, use_cache=not force
    )
    seen = _seen_simbad_ids(newest_stack_of(target, spectral=False))
    if seen is not None and choices.objects:
        kept = [entry for entry in choices.objects if entry.simbad_id in seen]
        choices = choices.model_copy(update={"objects": kept, "message": None if kept else MESSAGE_NONE_SEEN})
    return choices.model_copy(update={"current": target.preview_bright_object})


def fill_preview_bright_object(target: Any, choice: Any, simbad: SimbadDriver) -> Any:
    """Complete a chosen object that names only its SIMBAD id.

    The position and size come from the objects the target's stacks show
    (``field_objects``, matched by SIMBAD id), then from the list
    `list_target_bright_objects` makes. A choice that is not ``"object"``
    mode, names no id or already has its position and size is returned as it
    is.

    Parameters
    ----------
    target : `Target`
        The target the choice is for.
    choice : `PreviewBrightObject`
        The choice as given.
    simbad : `SimbadDriver`
        The SIMBAD driver, asked only when no stack shows the object.

    Returns
    -------
    choice : `PreviewBrightObject`
        The choice with ``ra_deg``, ``dec_deg`` and ``major_axis_arcmin``
        filled in, where they were missing and the id is known.

    Raises
    ------
    InvalidArgumentError
        If the position is missing and neither the stacks nor the list know
        the id.
    """
    if choice.mode != "object" or not choice.simbad_id:
        return choice
    if choice.ra_deg is not None and choice.dec_deg is not None and choice.major_axis_arcmin is not None:
        return choice
    found: tuple[float, float, float | None] | None = None
    for stack in getattr(target, "stacks", []):
        for seen in stack.field_objects:
            if seen.simbad_id == choice.simbad_id:
                found = (seen.ra_deg, seen.dec_deg, seen.major_axis_arcmin)
                break
        if found:
            break
    if found is None:
        listed = list_target_bright_objects(target, simbad).objects
        match = next((entry for entry in listed if entry.simbad_id == choice.simbad_id), None)
        if match is not None:
            found = (match.ra_deg, match.dec_deg, match.major_axis_arcmin)
    if found is None:
        if choice.ra_deg is not None and choice.dec_deg is not None:
            return choice
        raise InvalidArgumentError(
            f"{choice.simbad_id!r} is not an object the stacks of {target.id!r} show or SIMBAD lists in "
            "its frame. Give its position, or run Astrometry first.",
            details={"target": target.id, "simbad_id": choice.simbad_id},
        )
    ra_deg, dec_deg, major_axis_arcmin = found
    return choice.model_copy(
        update={
            "ra_deg": choice.ra_deg if choice.ra_deg is not None else ra_deg,
            "dec_deg": choice.dec_deg if choice.dec_deg is not None else dec_deg,
            "major_axis_arcmin": (
                choice.major_axis_arcmin if choice.major_axis_arcmin is not None else major_axis_arcmin
            ),
        }
    )
