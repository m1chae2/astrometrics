"""Purpose: Read the galaxies, nebulae and groups OpenNGC and SIMBAD list.

Description: Two readers need the same catalog facts about a field: the
preview's list of nebulae and galaxies (the "menu",
`bright_object_choices.py`, stacking) and the object labels of the
Astrometry overlay. This module is their shared owner of

1. the SIMBAD question for the objects inside a circle
   (`build_footprint_query`, with `footprint_circle` to round the circle so
   one field asks one question),
2. the rows it returns, read into `FieldObjectCandidate` (position, major
   axis, magnitude and, from SIMBAD's ``galdim_*`` columns, minor axis,
   position angle, size band and size quality),
3. the common-name rules (`common_name_rank`, `best_common_names`), and
4. the cleaning (`clean_field_objects`): it keeps the optical types and, for
   labels, the named groups of galaxies; drops candidates ("?" types),
   unnamed survey objects and the parts of a larger object; and sets no cap
   and no size limit. The menu adds its own cap and limits on top of it.
   For labels, a part is a non-galaxy object (an HII region, a knot) inside a
   larger galaxy; a galaxy inside a galaxy is kept, and the seen test decides
   whether it is drawn. For the menu, any small object inside a larger one is
   a part.

It also reads the members of galaxy groups from SIMBAD's hierarchy table
(`query_group_members`).

`find_field_candidates` asks both catalogs for a field. The OpenNGC files on
the disk answer first (no network call). SIMBAD is asked next, and only its
rows that match no OpenNGC row are kept: a SIMBAD row matches when its name,
tidied, is an OpenNGC name, or when it lies within `DUPLICATE_RADIUS_ARCSEC`
or `DUPLICATE_AXIS_FRACTION` of the OpenNGC major axis (whichever is larger)
of an OpenNGC row of the same kind. Sub-components that only SIMBAD lists
stay. A group is the one exception: SIMBAD's row is kept in place of
OpenNGC's, because only SIMBAD gives a group's members. Each candidate records
its ``source``. SIMBAD being unreachable then still leaves OpenNGC's objects.

SIMBAD's answers are kept in the library's stored catalog answers (see
``drivers/catalog_cache.py``). SIMBAD being unreachable is a status, not an
error: a failed question gives no names and no members.
"""

import logging
import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from astrometricslib._internal.drivers.interfaces.simbad_driver import SimbadDriver
from astrometricslib._internal.drivers.local_catalogs.openngc_objects import (
    OpenNgcObject,
    get_openngc_catalog,
)
from astrometricslib.foundation.errors import AstrometricsError, ExternalServiceError
from astrometricslib.models.processing_results import BrightObjectChoice
from astrometricslib.pipelines.shared.optional_catalogs import open_optional_catalog
from astrometricslib.pipelines.shared.simbad_object_types import quote_adql, without_name_prefix
from astrometricslib.utilities.table_cells import optional_float
from astrometricslib.utilities.target_object_category import (
    GALAXY_CODES,
    NEBULA_CODES,
    target_object_category,
)

logger = logging.getLogger(__name__)

SOURCE_OPENNGC = "OpenNGC"
"""The ``source`` of an object that came from the OpenNGC files on the disk."""

SOURCE_SIMBAD = "SIMBAD"
"""The ``source`` of an object from SIMBAD (also an old labels file's)."""

# A SIMBAD row is the same object as an OpenNGC row when the two positions are
# closer than the larger of these two. Design choice: the catalogs round
# positions to a few arcseconds (OpenNGC to 0.1 arcsecond, SIMBAD's older
# entries to about 10 arcseconds), so 15 arcseconds covers a point-like core;
# a quarter of the major axis covers a large galaxy whose two catalogs put
# the center at different bright spots. Not measured yet.
DUPLICATE_RADIUS_ARCSEC = 15.0
DUPLICATE_AXIS_FRACTION = 0.25

MESSAGE_GROUP_MEMBERS_UNREACHABLE = (
    "SIMBAD could not be reached, so the members of the groups are not listed."
)

# An object inside a larger listed object stays in the list only when its own
# major axis is at least this many arcminutes (a real neighbor seen in front
# of the big one, not an HII region of it). Design choice: HII regions and
# knots inside a galaxy are well under this; a separate nebula is far larger.
KEEP_INSIDE_OTHER_ARCMIN = 3.0

# An object with no common name stays in the list only when its major axis is
# at least this many arcminutes. Design choice: a smaller unnamed object is a
# survey component too small to protect in a preview.
MINIMUM_UNNAMED_ARCMIN = 1.0

# The only SIMBAD types the preview's menu lists: nebulae seen as bright
# optical objects (HII regions, reflection, emission-line, planetary and
# general bright nebulae, supernova remnants) and single galaxies. Dark
# nebulae, molecular clouds, cores, globules, shells, bubbles, neutral
# hydrogen, X-ray and radio sources and groups or clusters of galaxies are left
# out. Design choice from the SIMBAD type definitions.
OPTICAL_TYPES = frozenset({"HII", "RNe", "PN", "SNR", "EmO", "GNe", "BNe"}) | (
    GALAXY_CODES - {"GrG", "CGG", "ClG", "SCG", "SCl", "Gr?", "ClG?"}
)

# The SIMBAD codes of groups and clusters of galaxies. Only the labels list
# them (a group is drawn as one object with its members inside).
GROUP_TYPES = frozenset({"GrG", "CGG", "ClG", "SCG", "SCl", "Gr?", "ClG?"})

# The "?" types that are still certainly galaxies: SIMBAD's "AG?" is a galaxy
# that may have an active nucleus, so its "?" doubts the nucleus, not the
# galaxy (NGC 7320C by Stephan's Quintet). Every other "?" type is a
# candidate whose kind itself is in doubt ("G?", "Gr?", "PN?").
CERTAIN_GALAXY_QUESTION_TYPES = frozenset({"AG?"})

# The types a group's member may have: single galaxies (no candidates, no
# groups). Its children in SIMBAD also hold HII regions and candidates.
MEMBER_TYPES = (
    GALAXY_CODES
    - GROUP_TYPES
    - {code for code in GALAXY_CODES if code.endswith("?") and code not in CERTAIN_GALAXY_QUESTION_TYPES}
)

# The types the labels list: the menu's types and the groups of galaxies.
FIELD_OBJECT_TYPES = OPTICAL_TYPES | GROUP_TYPES

# The single galaxies: in the labels, only these hide the parts inside them,
# and a galaxy inside one of them is not a part.
SINGLE_GALAXY_TYPES = GALAXY_CODES - GROUP_TYPES

# An unnamed object whose SIMBAD main name comes from an infrared survey
# (WISE and its HII-region catalog [ABB2014]) is dropped: it is not a separate
# visible object, and the visible nebula has its own common-name entry.
INFRARED_NAME_PATTERN = re.compile(r"WISE|\[ABB2014\]|^RX J|^MCXC|^1RXS|^XMMU|^GAL ")

# The most candidates whose identifiers are asked for (nearest the center
# first), to keep the second SIMBAD question short. Design choice.
MAXIMUM_IDENTIFIER_LOOKUPS = 300

# Catalog names that count as common in the preview's menu, best first.
# Pattern: the name with its spaces tidied, as the identifier table writes it
# (for example "NGC  7635").
MENU_COMMON_NAME_PATTERNS = (
    re.compile(r"^M \d+$"),
    re.compile(r"^NGC \d+[A-Z]?$"),
    re.compile(r"^IC \d+[A-Z]?$"),
    re.compile(r"^Sh 2-\d+$"),
    re.compile(r"^LBN \d+$"),
    re.compile(r"^vdB \d+$"),
    re.compile(r"^Abell \d+$"),
    re.compile(r"^UGC \d+$"),
    re.compile(r"^PGC \d+$"),
    re.compile(r"^Ced \d+[A-Z]?$"),
    re.compile(r"^RCW \d+$"),
)

# The names the labels count as common: the menu's, then Hickson compact groups
# (a group and its members, for example "HCG 92B") and Arp's peculiar
# galaxies. The menu does not take these two, so its list stays as it was.
FIELD_COMMON_NAME_PATTERNS = (
    *MENU_COMMON_NAME_PATTERNS,
    re.compile(r"^HCG \d+[A-Z]?$"),
    re.compile(r"^Arp \d+$"),
)

# The catalog names that make a group of galaxies worth a label: a Hickson
# compact group or an Arp number. Any other group needs a proper name (a
# SIMBAD "NAME ..." main identifier, such as "NAME Stephan's Quintet").
# Survey groups such as "[CHM2007] HDC 1198" (44 arcminutes on NGC 7331,
# nearly the whole frame) are lists made by a program, not objects a viewer
# can see, and are left out.
NAMED_GROUP_PATTERNS = (
    re.compile(r"^HCG \d+$"),
    re.compile(r"^Arp \d+$"),
)


@dataclass
class FieldObjectCandidate:
    """One object SIMBAD listed inside a stack's pixels, before cleaning.

    Private to the library: the row model both readers of this module share.
    """

    # Distance from the frame's center, in pixels.
    distance: float
    # SIMBAD's object number, or None when the answer had none.
    object_id: int | None
    # The object as listed, named by SIMBAD's main identifier.
    choice: BrightObjectChoice
    # SIMBAD's V magnitude, else B, else G; None when it lists none.
    magnitude: float | None = None
    # SIMBAD's minor axis in arcminutes, or None when it lists none.
    minor_axis_arcmin: float | None = None
    # SIMBAD's position angle of the major axis in degrees, east of north, or
    # None when it lists none.
    position_angle_deg: float | None = None
    # The wavelength band SIMBAD measured the size in (``galdim_wavelength``,
    # for example "I" or "V"), or None.
    size_band: str | None = None
    # SIMBAD's quality letter of the size (``galdim_qual``), or None.
    size_quality: str | None = None
    # True when the minor axis or the angle is missing, so a reader that draws
    # the shape has to assume one.
    shape_assumed: bool = True
    # The best common name, set by `clean_field_objects`; None when none.
    common_name: str | None = None
    # The name to show: the common name, else SIMBAD's main identifier with
    # repeated spaces collapsed and a leading "NAME " removed. Set by
    # `clean_field_objects`.
    display_name: str | None = None
    # SIMBAD's main identifier, kept when `choice` is renamed by the name.
    main_identifier: str | None = field(default=None)
    # The catalog that listed the object: SOURCE_SIMBAD or SOURCE_OPENNGC.
    source: str = SOURCE_SIMBAD


@dataclass(frozen=True)
class GroupMembers:
    """The members of galaxy groups, from SIMBAD's hierarchy table.

    Attributes
    ----------
    members : `dict` [`str`, `list` [`str`]]
        The members' SIMBAD main identifiers (repeated spaces collapsed, no
        leading "NAME "), without repeats and in the answer's order, by the
        group's SIMBAD main identifier. Only galaxies are kept: not HII
        regions, candidates or groups. A group with no listed member is absent.
    message : `str` or `None`
        Why there are no members when SIMBAD could not be reached; `None`
        otherwise.
    """

    members: dict[str, list[str]]
    message: str | None = None


def _positive(value: object) -> float | None:
    """Read one table cell as a positive number.

    Parameters
    ----------
    value : `object`
        A table cell, possibly masked.

    Returns
    -------
    number : `float` or `None`
        The value, or `None` when it is masked, not a number or not positive
        (see `table_cells.optional_float`).
    """
    number = optional_float(value)
    return number if number is not None and number > 0.0 else None


def _text(value: object) -> str:
    """Read one table cell as text.

    Parameters
    ----------
    value : `object`
        A table cell, possibly bytes.

    Returns
    -------
    text : `str`
        The text with the outer spaces removed; empty when masked.
    """
    if getattr(value, "mask", False):
        return ""
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="replace")
    return str(value).strip()


def _magnitude(row: object, column_names: list[str]) -> float | None:
    """Read an object's brightness from a table row.

    Parameters
    ----------
    row : `astropy.table.Row`
        One row of SIMBAD's answer.
    column_names : `list` [`str`]
        The table's column names.

    Returns
    -------
    magnitude : `float` or `None`
        The V magnitude, else B, else G; `None` when the row has none.
    """
    for name in ("mag_v", "mag_b", "mag_g"):
        if name in column_names:
            magnitude = optional_float(row[name])  # type: ignore[index]
            if magnitude is not None:
                return magnitude
    return None


def _integer(value: object) -> int | None:
    """Read one table cell as a whole number.

    Parameters
    ----------
    value : `object`
        A table cell, possibly masked.

    Returns
    -------
    number : `int` or `None`
        The value, or `None` when it is masked or not a whole number.
    """
    if getattr(value, "mask", False):
        return None
    try:
        return int(value)  # type: ignore[call-overload]
    except TypeError, ValueError:
        return None


def common_name_rank(
    identifier: str, name_patterns: Sequence[re.Pattern[str]] = MENU_COMMON_NAME_PATTERNS
) -> int | None:
    """Rank an identifier as a common catalog name.

    Parameters
    ----------
    identifier : `str`
        One of an object's SIMBAD identifiers, for example ``"NGC  7635"``.
    name_patterns : `Sequence` [`re.Pattern`], optional
        The catalog patterns that count as common, best first. The default is
        the menu's.

    Returns
    -------
    rank : `int` or `None`
        0 for a Messier name, then NGC, IC, Sh2, LBN, vdB, Abell, UGC and PGC
        (and, with `FIELD_COMMON_NAME_PATTERNS`, HCG and Arp); `None` when the
        identifier is none of these.
    """
    tidy = without_name_prefix(identifier)
    for rank, pattern in enumerate(name_patterns):
        if pattern.match(tidy):
            return rank
    return None


def best_common_names(
    simbad: SimbadDriver,
    candidates: Sequence[FieldObjectCandidate],
    name_patterns: Sequence[re.Pattern[str]] = FIELD_COMMON_NAME_PATTERNS,
) -> dict[int, str]:
    """Pick a common name for each of the nearest candidates.

    A failed question is logged and gives no names: the list is then shown by
    SIMBAD's main names.

    Parameters
    ----------
    simbad : `SimbadDriver`
        The SIMBAD driver to ask.
    candidates : `Sequence` [`FieldObjectCandidate`]
        The candidates, nearest the center first.
    name_patterns : `Sequence` [`re.Pattern`], optional
        The catalog patterns that count as common, best first.

    Returns
    -------
    names : `dict` [`int`, `str`]
        The best common name of each object, by SIMBAD's object number. An
        object with no common name is absent.
    """
    numbers = [c.object_id for c in candidates[:MAXIMUM_IDENTIFIER_LOOKUPS] if c.object_id is not None]
    if not numbers:
        return {}
    query = f"SELECT oidref, id FROM ident WHERE oidref IN ({', '.join(str(n) for n in numbers)})"  # ruff: ignore[hardcoded-sql-expression] -- ADQL, integers only
    try:
        table = simbad.query_tap(query)
    except ExternalServiceError as error:
        logger.info("Common names of the objects in the frame not read: %s", error)
        return {}
    best: dict[int, tuple[int, str]] = {}
    for row in table if table is not None else []:
        number, identifier = _integer(row["oidref"]), _text(row["id"])
        rank = common_name_rank(identifier, name_patterns) if number is not None else None
        if number is None or rank is None:
            continue
        if number not in best or rank < best[number][0]:
            best[number] = (rank, without_name_prefix(identifier))
    return {number: name for number, (_, name) in best.items()}


def separation_arcmin(first: BrightObjectChoice, second: BrightObjectChoice) -> float:
    """Give the angle between two objects.

    Parameters
    ----------
    first, second : `BrightObjectChoice`
        The two objects.

    Returns
    -------
    separation : `float`
        The angle between them in arcminutes (flat-sky approximation, which
        is exact enough for objects a few arcminutes apart).
    """
    mean_dec = math.radians(0.5 * (first.dec_deg + second.dec_deg))
    delta_ra = ((first.ra_deg - second.ra_deg + 180.0) % 360.0 - 180.0) * math.cos(mean_dec)
    return 60.0 * math.hypot(delta_ra, first.dec_deg - second.dec_deg)


def clean_field_objects(
    candidates: Iterable[FieldObjectCandidate],
    common_names: dict[int, str],
    *,
    object_types: frozenset[str] = FIELD_OBJECT_TYPES,
    name_patterns: Sequence[re.Pattern[str]] = FIELD_COMMON_NAME_PATTERNS,
    container_limit_arcmin: float | None = None,
    for_labels: bool = True,
) -> list[FieldObjectCandidate]:
    """Keep the objects of a field that are worth a name, with no cap.

    An object is dropped when its type is not in ``object_types``, when it is
    a candidate ("?" type, except `CERTAIN_GALAXY_QUESTION_TYPES`), when it
    has no common name and no size, is under `MINIMUM_UNNAMED_ARCMIN` or
    comes from an infrared or X-ray survey, or when
    it is a part of a larger object: it lies inside it (its separation from
    that object's position is at most half that object's major axis) and its
    own major axis is under `KEEP_INSIDE_OTHER_ARCMIN`. A group of galaxies is
    never the larger object, so it never hides its members. There is no cap
    on the number kept and no size limit: the preview's menu adds its own.

    For labels (``for_labels``), only a non-galaxy object (an HII region, a
    knot, a small nebula, any other non-galaxy type) inside a larger single
    galaxy or nebula is a part; a galaxy is never a part, so a galaxy inside
    a galaxy is kept (NGC 7335 in NGC 7331's outline, M 32 and M 110 by
    M 31). A large nebula's catalogued sub-regions are bright and would pass
    the seen test, so they are dropped like a galaxy's HII regions. A group
    is kept only when it is named (`_is_named_group`). The menu
    (``for_labels=False``) keeps the rule that any small object inside any
    larger one is a part.

    Parameters
    ----------
    candidates : `Iterable` [`FieldObjectCandidate`]
        The candidates, nearest the center first.
    common_names : `dict` [`int`, `str`]
        The best common name by SIMBAD's object number (`best_common_names`).
    object_types : `frozenset` [`str`], optional
        The SIMBAD type codes kept. The default is the labels' (the optical
        types and the groups of galaxies).
    name_patterns : `Sequence` [`re.Pattern`], optional
        The catalog patterns that count as a common name.
    container_limit_arcmin : `float`, optional
        An object with a larger major axis is not a container of a named
        object (it still is of an unnamed one). `None` limits nothing.
    for_labels : `bool`, optional
        True (the default) for the label rules: only galaxies contain parts,
        only non-galaxies are parts, and only named groups are kept. False for
        the menu's rules.

    Returns
    -------
    objects : `list` [`FieldObjectCandidate`]
        The kept objects in the order given. Each has its ``common_name`` set
        and its ``choice`` shown by it, with SIMBAD's main identifier in
        ``main_identifier``.
    """
    typed = [c for c in candidates if c.choice.object_type in object_types]
    # A group is evaluated like any object but is never a container. For
    # labels a single galaxy or a nebula is a container (galaxies are never
    # parts; see ``can_be_part`` below).
    container_types = (
        SINGLE_GALAXY_TYPES | (frozenset(object_types) & NEBULA_CODES)
        if for_labels
        else frozenset(object_types) - GROUP_TYPES
    )
    unlimited_containers = [c for c in typed if c.choice.object_type in container_types]
    containers = [
        c
        for c in unlimited_containers
        if container_limit_arcmin is None
        or c.choice.major_axis_arcmin is None
        or c.choice.major_axis_arcmin <= container_limit_arcmin
    ]
    kept: list[FieldObjectCandidate] = []
    for candidate in typed:
        choice = candidate.choice
        axis = choice.major_axis_arcmin
        common_name = common_names.get(candidate.object_id) if candidate.object_id is not None else None
        if common_name is None and common_name_rank(choice.simbad_id, name_patterns) is not None:
            common_name = re.sub(r"\s+", " ", choice.simbad_id).strip()
        if choice.object_type.endswith("?") and choice.object_type not in CERTAIN_GALAXY_QUESTION_TYPES:
            continue
        if for_labels and choice.object_type in GROUP_TYPES:
            if not _is_named_group(choice.simbad_id, common_name):
                continue
            kept.append(_replace_name(candidate, common_name))
            continue
        if common_name is None and (
            axis is None or axis < MINIMUM_UNNAMED_ARCMIN or INFRARED_NAME_PATTERN.search(choice.simbad_id)
        ):
            continue
        # For labels a galaxy is never a part: a galaxy inside a galaxy is a
        # separate object (in front, behind or merging), not a piece of it.
        can_be_part = not (for_labels and choice.object_type in SINGLE_GALAXY_TYPES)
        if (
            can_be_part
            and (axis is None or axis < KEEP_INSIDE_OTHER_ARCMIN)
            and _inside_larger(candidate, containers)
        ):
            continue
        # An object over the limit still contains an unnamed object: an
        # unnamed region inside a huge galaxy is part of it, not separate.
        if can_be_part and common_name is None and _inside_larger(candidate, unlimited_containers):
            continue
        kept.append(_replace_name(candidate, common_name))
    return kept


def _is_named_group(main_identifier: str, common_name: str | None) -> bool:
    """Say whether a group of galaxies has a name worth a label.

    Parameters
    ----------
    main_identifier : `str`
        SIMBAD's main identifier of the group.
    common_name : `str` or `None`
        Its best common name (`best_common_names`), or `None`.

    Returns
    -------
    named : `bool`
        True when the main identifier is a proper name (SIMBAD writes it as
        "NAME ...", for example "NAME Stephan's Quintet") or the group has an
        HCG or Arp name (`NAMED_GROUP_PATTERNS`). A survey group such as
        "[CHM2007] HDC 1198" gives False.
    """
    tidy_main = " ".join(main_identifier.split())
    if tidy_main.startswith("NAME "):
        return True
    names = [without_name_prefix(tidy_main)] + ([without_name_prefix(common_name)] if common_name else [])
    return any(pattern.match(name) for name in names for pattern in NAMED_GROUP_PATTERNS)


def _inside_larger(candidate: FieldObjectCandidate, containers: list[FieldObjectCandidate]) -> bool:
    """Say whether a candidate lies inside a larger object of a list.

    Parameters
    ----------
    candidate : `FieldObjectCandidate`
        The object to test.
    containers : `list` [`FieldObjectCandidate`]
        The objects that may contain it.

    Returns
    -------
    inside : `bool`
        True when another, larger object with a known major axis has the
        candidate within half that major axis of its position.
    """
    axis = candidate.choice.major_axis_arcmin
    return any(
        other is not candidate
        and other.choice.major_axis_arcmin is not None
        and (axis is None or other.choice.major_axis_arcmin > axis)
        and separation_arcmin(candidate.choice, other.choice) <= 0.5 * other.choice.major_axis_arcmin
        for other in containers
    )


def _replace_name(candidate: FieldObjectCandidate, common_name: str | None) -> FieldObjectCandidate:
    """Give a candidate its common name, shown as the object's id.

    Parameters
    ----------
    candidate : `FieldObjectCandidate`
        The candidate.
    common_name : `str` or `None`
        Its best common name.

    Returns
    -------
    named : `FieldObjectCandidate`
        A copy with ``common_name`` set, ``choice`` renamed by it and
        ``main_identifier`` holding SIMBAD's main identifier;
        ``display_name`` is the name to show.
    """
    choice = (
        candidate.choice.model_copy(update={"simbad_id": common_name}) if common_name else candidate.choice
    )
    return FieldObjectCandidate(
        distance=candidate.distance,
        object_id=candidate.object_id,
        choice=choice,
        magnitude=candidate.magnitude,
        minor_axis_arcmin=candidate.minor_axis_arcmin,
        position_angle_deg=candidate.position_angle_deg,
        size_band=candidate.size_band,
        size_quality=candidate.size_quality,
        shape_assumed=candidate.shape_assumed,
        common_name=common_name,
        display_name=common_name or without_name_prefix(candidate.choice.simbad_id),
        main_identifier=candidate.choice.simbad_id,
        source=candidate.source,
    )


def build_footprint_query(ra_deg: float, dec_deg: float, radius_deg: float) -> str:
    """Build the ADQL query for the nebulae and galaxies in a circle.

    Parameters
    ----------
    ra_deg : `float`
        Right ascension of the circle's center, in degrees.
    dec_deg : `float`
        Declination of the center, in degrees.
    radius_deg : `float`
        The circle's radius, in degrees.

    Returns
    -------
    query : `str`
        A query that returns ``main_id``, ``ra``, ``dec``, ``otype``,
        ``major_axis`` (``galdim_majaxis``, arcminutes), ``minor_axis``
        (``galdim_minaxis``, arcminutes), ``angle`` (``galdim_angle``, degrees
        east of north), ``size_band`` (``galdim_wavelength``), ``size_quality``
        (``galdim_qual``), ``oid`` and the magnitudes ``mag_v``, ``mag_b`` and
        ``mag_g``.
    """
    codes = ", ".join(quote_adql(code) for code in sorted(GALAXY_CODES | NEBULA_CODES))
    # ADQL for a web service, not SQL for a database of ours; the numbers are
    # formatted here and the codes are quoted by `quote_adql`.
    return (
        "SELECT basic.main_id AS main_id, basic.ra AS ra, basic.dec AS dec, "  # ruff: ignore[hardcoded-sql-expression] -- ADQL, quoted
        "basic.otype AS otype, basic.galdim_majaxis AS major_axis, "
        "basic.galdim_minaxis AS minor_axis, basic.galdim_angle AS angle, "
        "basic.galdim_wavelength AS size_band, basic.galdim_qual AS size_quality, basic.oid AS oid, "
        'allfluxes."V" AS mag_v, allfluxes."B" AS mag_b, allfluxes."G" AS mag_g FROM basic '
        "LEFT JOIN allfluxes ON allfluxes.oidref = basic.oid "
        f"WHERE CONTAINS(POINT('ICRS', basic.ra, basic.dec), CIRCLE('ICRS', {ra_deg:.6f}, {dec_deg:.6f}, "
        f"{radius_deg:.6f})) = 1 AND basic.otype IN ({codes})"
    )


def footprint_circle(ra_deg: float, dec_deg: float, radius_deg: float) -> tuple[float, float, float]:
    """Round a field's circle so one field asks one question.

    The center goes to the nearest 0.05 degree (3 arcminutes) and the
    radius up to the next 0.05 degree, so the rounded circle still holds
    the whole field. The objects inside the stack's own pixels are picked
    afterwards. Design choice, not a measured value.

    Parameters
    ----------
    ra_deg, dec_deg, radius_deg : `float`
        The circle that holds the stack.

    Returns
    -------
    circle : `tuple` [`float`, `float`, `float`]
        The rounded center and radius, in degrees.
    """
    step = 0.05
    rounded_ra = round(ra_deg / step) * step
    rounded_dec = round(dec_deg / step) * step
    shift = math.hypot((ra_deg - rounded_ra) * math.cos(math.radians(dec_deg)), dec_deg - rounded_dec)
    return rounded_ra % 360.0, rounded_dec, math.ceil((radius_deg + shift) / step) * step


def candidates_from_table(table: object, wcs: object, columns: int, rows: int) -> list[FieldObjectCandidate]:
    """Read the SIMBAD objects that lie in a stack's pixels.

    Parameters
    ----------
    table : `astropy.table.Table` or `None`
        SIMBAD's answer for the footprint circle (`build_footprint_query`).
        Columns the answer lacks (a stored answer of an older question) read
        as missing.
    wcs : `astropy.wcs.WCS`
        The stack's sky solution.
    columns, rows : `int`
        The stack's size in pixels.

    Returns
    -------
    candidates : `list` [`FieldObjectCandidate`]
        The objects, nearest the center first, not cleaned.
    """
    candidates: list[FieldObjectCandidate] = []
    for row in table if table is not None else []:
        ra_deg, dec_deg = optional_float(row["ra"]), optional_float(row["dec"])
        code, name = _text(row["otype"]), _text(row["main_id"])
        category = target_object_category(code)
        if ra_deg is None or dec_deg is None or not name or category not in ("nebula", "galaxy"):
            continue
        column, line = (float(value) for value in wcs.world_to_pixel_values(ra_deg, dec_deg))  # type: ignore[attr-defined]
        if not (np.isfinite(column) and np.isfinite(line) and 0 <= column < columns and 0 <= line < rows):
            continue
        names = table.colnames  # type: ignore[attr-defined]
        minor_axis = _positive(row["minor_axis"]) if "minor_axis" in names else None
        angle = optional_float(row["angle"]) if "angle" in names else None
        candidates.append(
            FieldObjectCandidate(
                distance=math.hypot(column - (columns - 1) / 2, line - (rows - 1) / 2),
                object_id=_integer(row["oid"]) if "oid" in names else None,
                magnitude=_magnitude(row, names),
                choice=BrightObjectChoice(
                    simbad_id=name,
                    object_type=code,
                    category=category,
                    ra_deg=ra_deg,
                    dec_deg=dec_deg,
                    major_axis_arcmin=_positive(row["major_axis"]),
                ),
                minor_axis_arcmin=minor_axis,
                position_angle_deg=angle,
                size_band=(_text(row["size_band"]) or None) if "size_band" in names else None,
                size_quality=(_text(row["size_quality"]) or None) if "size_quality" in names else None,
                shape_assumed=minor_axis is None or angle is None,
            )
        )
    candidates.sort(key=lambda candidate: (candidate.distance, candidate.choice.simbad_id))
    return candidates


def query_group_members(simbad: SimbadDriver, groups: Iterable[FieldObjectCandidate]) -> GroupMembers:
    """Ask SIMBAD's hierarchy table for the members of galaxy groups.

    One question covers every group of the field. It goes through the same
    stored-answer path as the other SIMBAD questions of this module.

    Parameters
    ----------
    simbad : `SimbadDriver`
        The SIMBAD driver to ask.
    groups : `Iterable` [`FieldObjectCandidate`]
        The group objects of the field. A candidate with no SIMBAD object
        number is skipped.

    Returns
    -------
    members : `GroupMembers`
        The members by group. SIMBAD not being reached gives no members and a
        message that says so; it never raises.
    """
    numbers = sorted({g.object_id for g in groups if g.object_id is not None})
    if not numbers:
        return GroupMembers(members={})
    query = (
        "SELECT parent_basic.main_id AS group_id, child_basic.main_id AS member_id, "  # ruff: ignore[hardcoded-sql-expression] -- ADQL, integers only
        "child_basic.otype AS member_type FROM h_link "
        "JOIN basic AS parent_basic ON parent_basic.oid = h_link.parent "
        "JOIN basic AS child_basic ON child_basic.oid = h_link.child "
        f"WHERE h_link.parent IN ({', '.join(str(n) for n in numbers)})"
    )
    try:
        table = simbad.query_tap(query)
    except ExternalServiceError as error:
        logger.info("Members of the groups in the frame not read: %s", error)
        return GroupMembers(members={}, message=MESSAGE_GROUP_MEMBERS_UNREACHABLE)
    members: dict[str, list[str]] = {}
    for row in table if table is not None else []:
        group, member = _text(row["group_id"]), without_name_prefix(_text(row["member_id"]))
        if not group or not member or _text(row["member_type"]) not in MEMBER_TYPES:
            continue
        if member not in members.setdefault(group, []):
            members[group].append(member)
    members = {group: names for group, names in members.items() if names}
    return GroupMembers(members=members)


@dataclass
class FieldCandidates:
    """What the two catalogs listed in a field, merged.

    Attributes
    ----------
    candidates : `list` [`FieldObjectCandidate`]
        The objects inside the stack's pixels, nearest the center first, not
        cleaned.
    common_names : `dict` [`int`, `str`]
        The best common name of each SIMBAD object, by its object number.
    simbad_reached : `bool`
        True when SIMBAD answered.
    openngc_reached : `bool`
        True when the OpenNGC files were on the disk and read.
    """

    candidates: list[FieldObjectCandidate]
    common_names: dict[int, str]
    simbad_reached: bool
    openngc_reached: bool

    @property
    def answered(self) -> bool:
        """Say whether at least one catalog answered.

        Returns
        -------
        answered : `bool`
            False only when neither catalog could be asked.
        """
        return self.simbad_reached or self.openngc_reached


def offline_field_objects_available(catalogs_folder: str | Path | None = None) -> bool:
    """Say whether the OpenNGC files can answer a field with no network call.

    Parameters
    ----------
    catalogs_folder : `str` or `pathlib.Path`, optional
        The catalogs folder. Default: the app's catalogs folder.

    Returns
    -------
    available : `bool`
        True when the OpenNGC files are on the disk and can be read.
    """
    return open_optional_catalog("OpenNGC", get_openngc_catalog, catalogs_folder) is not None


def candidates_from_openngc(
    objects: Iterable[OpenNgcObject], wcs: object, columns: int, rows: int
) -> list[FieldObjectCandidate]:
    """Read the OpenNGC objects that lie in a stack's pixels.

    Parameters
    ----------
    objects : `Iterable` [`OpenNgcObject`]
        The objects of the field's circle.
    wcs : `astropy.wcs.WCS`
        The stack's sky solution.
    columns, rows : `int`
        The stack's size in pixels.

    Returns
    -------
    candidates : `list` [`FieldObjectCandidate`]
        The objects, nearest the center first, not cleaned. The type is kept
        only when it is a nebula or a galaxy (`target_object_category`).
    """
    candidates: list[FieldObjectCandidate] = []
    for item in objects:
        category = target_object_category(item.object_type)
        if category not in ("nebula", "galaxy"):
            continue
        column, line = (float(value) for value in wcs.world_to_pixel_values(item.ra_deg, item.dec_deg))  # type: ignore[attr-defined]
        if not (np.isfinite(column) and np.isfinite(line) and 0 <= column < columns and 0 <= line < rows):
            continue
        candidates.append(
            FieldObjectCandidate(
                distance=math.hypot(column - (columns - 1) / 2, line - (rows - 1) / 2),
                object_id=None,
                magnitude=item.magnitude,
                choice=_as_choice(item),
                minor_axis_arcmin=item.minor_axis_arcmin,
                position_angle_deg=item.position_angle_deg,
                size_band=item.size_band,
                shape_assumed=item.minor_axis_arcmin is None or item.position_angle_deg is None,
                source=SOURCE_OPENNGC,
            )
        )
    candidates.sort(key=lambda candidate: (candidate.distance, candidate.choice.simbad_id))
    return candidates


def _as_choice(item: OpenNgcObject) -> BrightObjectChoice:
    """Write an OpenNGC object as the model that holds a position.

    Parameters
    ----------
    item : `OpenNgcObject`
        The object.

    Returns
    -------
    choice : `BrightObjectChoice`
        The object with its name, type, position and major axis.
    """
    return BrightObjectChoice(
        simbad_id=item.main_id,
        object_type=item.object_type,
        category=target_object_category(item.object_type) or "galaxy",
        ra_deg=item.ra_deg,
        dec_deg=item.dec_deg,
        major_axis_arcmin=item.major_axis_arcmin,
    )


def _same_name(first: str, second: str) -> bool:
    """Say whether two catalog names are the same once tidied.

    Parameters
    ----------
    first, second : `str`
        Names such as ``"M  31"`` and ``"M 31"``.

    Returns
    -------
    same : `bool`
        True when they match with repeated spaces collapsed, a leading
        ``NAME `` removed and capital letters ignored.
    """
    return without_name_prefix(first).casefold() == without_name_prefix(second).casefold()


def _matching_openngc(
    simbad_row: FieldObjectCandidate, openngc_rows: Sequence[OpenNgcObject]
) -> OpenNgcObject | None:
    """Find the OpenNGC object a SIMBAD row repeats.

    Parameters
    ----------
    simbad_row : `FieldObjectCandidate`
        A SIMBAD candidate.
    openngc_rows : `Sequence` [`OpenNgcObject`]
        The OpenNGC objects of the field's circle.

    Returns
    -------
    match : `OpenNgcObject` or `None`
        The OpenNGC object with the same tidied name or, when it is of the
        same kind (group or not, galaxy or nebula), within the larger of
        `DUPLICATE_RADIUS_ARCSEC` and `DUPLICATE_AXIS_FRACTION` of its major
        axis; `None` when SIMBAD's row is not in OpenNGC.
    """
    choice = simbad_row.choice
    is_group = choice.object_type in GROUP_TYPES
    for other in openngc_rows:
        if _same_name(choice.simbad_id, other.main_id):
            return other
        if (other.object_type in GROUP_TYPES) != is_group:
            continue
        if target_object_category(other.object_type) != choice.category:
            continue
        reach_arcsec = max(
            DUPLICATE_RADIUS_ARCSEC, DUPLICATE_AXIS_FRACTION * 60.0 * (other.major_axis_arcmin or 0.0)
        )
        if separation_arcmin(choice, _as_choice(other)) * 60.0 <= reach_arcsec:
            return other
    return None


def find_field_candidates(
    simbad: SimbadDriver,
    wcs: object,
    columns: int,
    rows: int,
    circle: tuple[float, float, float],
    *,
    name_patterns: Sequence[re.Pattern[str]] = FIELD_COMMON_NAME_PATTERNS,
    ask_simbad: bool = True,
    catalogs_folder: str | Path | None = None,
) -> FieldCandidates:
    """List the objects of a field from OpenNGC first, then SIMBAD.

    Neither catalog being reachable is a status, never an exception.

    Parameters
    ----------
    simbad : `SimbadDriver`
        The SIMBAD driver (its stored answers are used).
    wcs : `astropy.wcs.WCS`
        The stack's sky solution.
    columns, rows : `int`
        The stack's size in pixels.
    circle : `tuple` [`float`, `float`, `float`]
        The circle that holds the stack, from `footprint_circle`: right
        ascension, declination and radius, in degrees.
    name_patterns : `Sequence` [`re.Pattern`], optional
        The catalog patterns that count as a common name.
    ask_simbad : `bool`, optional
        False to leave SIMBAD out (the network is off).
    catalogs_folder : `str` or `pathlib.Path`, optional
        The catalogs folder. Default: the app's catalogs folder.

    Returns
    -------
    found : `FieldCandidates`
        The merged candidates and which catalogs answered.
    """
    center_ra, center_dec, radius_deg = circle
    openngc = open_optional_catalog("OpenNGC", get_openngc_catalog, catalogs_folder)
    openngc_rows = openngc.cone(center_ra, center_dec, radius_deg) if openngc is not None else []
    candidates = candidates_from_openngc(openngc_rows, wcs, columns, rows)
    simbad_reached = False
    common_names: dict[int, str] = {}
    if ask_simbad:
        try:
            table = simbad.query_tap(build_footprint_query(center_ra, center_dec, radius_deg))
        except AstrometricsError as error:
            logger.info("SIMBAD did not list the objects in the field: %s", error)
        else:
            simbad_reached = True
            kept = []
            for row in candidates_from_table(table, wcs, columns, rows):
                match = _matching_openngc(row, openngc_rows)
                if match is None:
                    kept.append(row)
                elif row.choice.object_type in GROUP_TYPES:
                    # Only SIMBAD gives a group's members, so its row stands
                    # in for OpenNGC's.
                    candidates = [
                        other
                        for other in candidates
                        if not (
                            other.source == SOURCE_OPENNGC
                            and _same_name(other.choice.simbad_id, match.main_id)
                        )
                    ]
                    kept.append(row)
            candidates = sorted(
                [*candidates, *kept], key=lambda candidate: (candidate.distance, candidate.choice.simbad_id)
            )
            common_names = best_common_names(simbad, kept, name_patterns)
    return FieldCandidates(candidates, common_names, simbad_reached, openngc is not None)
