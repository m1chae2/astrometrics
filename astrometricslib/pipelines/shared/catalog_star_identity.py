"""Rules for telling whether two catalog names are one star.

The same star has a different name in every catalog: ``HD 151086`` in the
Henry Draper catalog, ``Gaia DR3 1328045433153485824`` in Gaia,
``2MASS J16...`` in 2MASS. A run that looks a star up in one catalog and a
later run that looks it up in another would save it twice, so both the
save step (`star_recording`) and any later merge of duplicate rows need
the same three answers:

* how close two positions must be to count as one star,
* whether two names come from the same catalog (then they are different
  stars, however close), and
* which name to keep.

They live here so the callers can never disagree. The module also holds the
rule for merging one row's data into another, which the merges
share, and `CATALOG_MATCH_RADIUS_ARCSEC`, the wider radius within which a
detected star is matched to a catalog entry. The astrometry pipeline's star
identifier and the save step both use that radius.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from astropy.table import Table, vstack
from astropy.timeseries import TimeSeries

from astrometricslib.foundation.run_bases import factor_for
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    RunBasis,
    TunedParameter,
)
from astrometricslib.pipelines.shared.simbad_object_types import SIMBAD_NAME_PREFIX, without_name_prefix
from astrometricslib.utilities.gaia_record_ids import GAIA_DR3_PREFIX, gaia_record_id

# Two catalog rows closer than this on the sky are the same star. On the
# real catalog, pairs of non-position-only rows within 1 arcsecond number
# 678, within 2 arcseconds 754, and within 5 arcseconds 793: the count
# nearly stops growing after 2 arcseconds, so pairs inside it are one star
# under two names, and the few beyond are ordinary neighbors. 2 arcseconds
# is also well below the separation of real neighbors in these fields.
SAME_STAR_POSITION_TOLERANCE_ARCSEC = TunedParameter(
    name="shared.same_star_position_tolerance_arcsec",
    default=2.0,
    unit="arcsec",
    description="Largest position difference at which two records are the same star.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.PUBLISHED_CONSTANT,
    register_entry="AST-11",
    status=EvidenceStatus.MEASURED,
    measured_on=("library star catalog",),
)

# Two rows from different catalogs, one of them without a Gaia DR3 number,
# are the same star this close. A name-keyed row (for example "* bet01
# Cyg") holds a SIMBAD position, which for a bright star can differ from
# the Gaia DR3 position by a few arcseconds. On the real catalog (backup of
# 2026-11-24), pairs of one Gaia-keyed and one name-keyed row number 645
# within 2 arcseconds, 709 within 2.5, 750 within 3 and 772 within 3.5;
# past 3.5 arcseconds the count grows only by the 10 to 15 pairs per half
# arcsecond that real neighbors give. Albireo's pair sits 2.9 arcseconds
# apart.
SAME_STAR_TOLERANCE_WITHOUT_GAIA_NUMBER_ARCSEC = TunedParameter(
    name="shared.same_star_tolerance_without_gaia_number_arcsec",
    default=3.0,
    unit="arcsec",
    description="Largest distance at which two records are one star when one has no Gaia number.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.PUBLISHED_CONSTANT,
    register_entry="AST-11",
    status=EvidenceStatus.MEASURED,
    measured_on=("library star catalog",),
)

# The maximum allowed distance between a detected star and a catalog entry
# for the two to count as the same physical star. This 10-arcsecond limit is
# used when matching detected stars to the SIMBAD and Gaia catalogs, and when
# reusing an existing position-only star's id (see `star_recording`).
# Stands for the sky distance within which two catalog positions are the
# same star. It follows the plate scale: the value is a factor times the
# plate scale the run measured (10.0 on the reference setup).
CATALOG_MATCH_RADIUS_ARCSEC = TunedParameter(
    name="shared.catalog_match_radius_arcsec",
    default=factor_for(10.0, RunBasis.PLATE_SCALE_ARCSEC_PER_PX),
    unit="× plate scale",
    description="Radius within which a detected star is matched to a catalog star.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.DETERMINED_EACH_RUN,
    basis=RunBasis.PLATE_SCALE_ARCSEC_PER_PX,
    reference_value=10.0,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="AST-D07",
)

# A star seen only by position, with no catalog identity, counts as the same
# star as a catalog star (or as another such star) this close to it. Each
# solve of a field puts a star a fraction of an arcsecond to a few arcseconds
# from where the last one did.
#
# Measured on 2026-12-16 (issue #239, step 8): 3,278 placed zero-order dots
# on 15 Star Analyzer targets, each turned into a sky position through the
# run's own sky map and compared with the star's Gaia DR3 position moved to
# the stack's date. The offsets were 1.49 arcsec at the median, 2.05 at the
# 68th percentile, 3.41 at the 90th and 4.19 at the 95th. The tail is cut
# short, because the 3 pixel centering limit drops stars that moved further,
# so the true 99th percentile is larger. The old 3 arcsec radius held only
# about 86% of the dots; 4 arcsec holds about 94%. The cost is the chance of
# joining two different stars: about 1.1% of the Gaia stars with G of 15 or
# brighter have another such star within 4 arcsec (1.5% within 5).
POSITION_ONLY_SAME_STAR_RADIUS_ARCSEC = TunedParameter(
    name="shared.position_only_same_star_radius_arcsec",
    default=4.0,
    unit="arcsec",
    description="Largest distance at which a star known only by position is the same as another star.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.PUBLISHED_CONSTANT,
    register_entry="AST-22",
    status=EvidenceStatus.MEASURED,
    measured_on=(
        "3,278 placed dots on 15 targets against Gaia DR3, measured 2026-12-16: offsets p50 1.49, "
        "p68 2.05, p90 3.41, p95 4.19 arcsec (tail cut by the 3 px centering limit); about 1.1% of "
        "G<=15 Gaia stars have a distinct neighbor within 4 arcsec",
        "Albireo",
        "Alcor",
        "Aldebaran",
        "Alhena",
        "Alnath",
        "Deneb",
        "M 13",
        "M 27",
        "M 57",
        "Mars",
        "Mirach",
        "Mirfak",
        "Navi",
        "Schedar",
        "Vega",
    ),
)

# Names that beat every other catalog, best first. A name matching the
# first pattern is preferred to one matching the second, and both to any
# other name.
_PREFERRED_NAME_PATTERNS = (r"^(HD|BD|CD|CPD)[\s+\-\d]", rf"^{re.escape(GAIA_DR3_PREFIX)}")


def catalog_family(star_id: str) -> str:
    """Name the catalog a star's id comes from.

    Parameters
    ----------
    star_id : `str`
        A catalog id such as ``"HD 151086"``, ``"Gaia DR3 132..."`` or
        ``"2MASS J0535..."``.

    Returns
    -------
    family : `str`
        The letters that start the id (``"HD"``, ``"Gaia DR"``,
        ``"2MASS J"``), enough to tell two catalogs apart.
    """
    match = re.match(r"^\s*(\d*[A-Za-z\[\]*.]+(?:\s+[A-Za-z]+)?)", star_id)
    return match.group(1).strip() if match else star_id


def name_preference_rank(star_id: str) -> int:
    """Rank how much a star's name is preferred; lower is better.

    Parameters
    ----------
    star_id : `str`
        A catalog id.

    Returns
    -------
    rank : `int`
        ``0`` for an HD/BD/CD/CPD name, ``1`` for a Gaia DR3 name, and
        ``2`` (after both) for any other catalog.
    """
    for rank, pattern in enumerate(_PREFERRED_NAME_PATTERNS):
        if re.match(pattern, star_id):
            return rank
    return len(_PREFERRED_NAME_PATTERNS)


def identity_rank(star_id: str) -> int:
    """Rank how good an id is as a star's saved identity; lower is better.

    A star that Gaia DR3 lists is saved under its Gaia number: every star
    in a field has one, it never changes, and the local Gaia cache can be
    checked against it. Names people know the star by are kept as its
    display name and aliases instead.

    Parameters
    ----------
    star_id : `str`
        A catalog id.

    Returns
    -------
    rank : `int`
        ``0`` for ``Gaia DR3 <digits>``, ``1`` for an HD/BD/CD/CPD name,
        ``2`` for any other catalog name and ``3`` for a position-only
        (``FIELD_J``) id.
    """
    if _GAIA_DR3_NAME_PATTERN.match(star_id):
        return 0
    if star_id.startswith("FIELD_J"):
        return 3
    return 1 if re.match(_PREFERRED_NAME_PATTERNS[0], star_id) else 2


def choose_survivor_id(ids: list[str]) -> str:
    """Pick which id of one star to keep.

    Parameters
    ----------
    ids : `list` [`str`]
        The ids of the rows for one star.

    Returns
    -------
    survivor_id : `str`
        A Gaia DR3 number if any, else an HD/BD/CD/CPD name, else the
        first other id alphabetically (see `identity_rank`).
    """
    return min(sorted(ids), key=identity_rank)


# Gaia names of every data release (``Gaia DR3 123``); see `display_name_rank`.
_GAIA_NAME_PATTERN = re.compile(r"^Gaia DR\d\b")

# A short all-capital code and one capital letter with no digits, such as
# ``GMR F`` or ``ALS B``: a catalog entry, not a proper name like ``Vega``.
_LETTER_CODE_PATTERN = re.compile(r"^[A-Z]{2,5}\s+[A-Z]$")

# Survey catalogs whose names are long numbers few people know a star by.
# ``TIC`` is the TESS Input Catalog; only ``TIC`` and digits match. ``AP J``
# starts a position name from the APASS photometric survey, such as
# ``AP J16391052+3538299``. The space and the ``J`` are required, so other
# names that start with the letters AP, such as ``APM 08279+5255``, are not
# taken for survey names. Among survey names, ``AP J`` names come last
# (see `_ORDER_WITHIN_RANK`).
_SURVEY_NAME_PATTERN = re.compile(
    r"^(2MASS|TYC|TIC(?= \d+$)|UCAC\d?|GSC|SDSS|ZTF|ATO|GPM|LAMOST|WISE|AllWISE"
    r"|PS1|USNO|AP(?= J)|\[)"
)

# Bright-star catalogs a reader is likely to know: Henry Draper, the Bright
# Star (HR), Hipparcos, the Durchmusterungen and the SAO catalog.
_BRIGHT_STAR_NAME_PATTERN = re.compile(r"^(HD|HR|HIP|BD|CD|CPD|SAO)[\s+\-\d]")


def display_name_rank(name: str) -> int:
    """Rank how familiar a star's name is to a reader; lower is better.

    Parameters
    ----------
    name : `str`
        A name of the star.

    Returns
    -------
    rank : `int`
        ``0`` for a proper name (no digits, and not a letter code such as
        ``GMR F``), a Bayer or Flamsteed name
        (``* alf Lyr``) or a variable-star name (``V* RR Lyr``); ``1`` for
        a bright-star catalog name (HD, HR, HIP, BD, CD, CPD, SAO); ``2``
        for any other catalog name; ``3`` for a survey catalog name (2MASS,
        Tycho and the like); ``4`` for a Gaia name of any data release; ``5``
        for a position-only id.
    """
    text = name.strip()
    if text.startswith("FIELD_J"):
        return 5
    if text.startswith(GAIA_DR3_PREFIX) or _GAIA_NAME_PATTERN.match(text):
        return 4
    if _SURVEY_NAME_PATTERN.match(text):
        return 3
    if _BRIGHT_STAR_NAME_PATTERN.match(text):
        return 1
    if text.startswith(("* ", "V* ")):
        return 0
    if not re.search(r"\d", text) and not _LETTER_CODE_PATTERN.match(text):
        return 0
    return 2


# Inside the two most familiar groups of `display_name_rank` and inside the
# survey group, the order people know names in. Group 0: a proper name
# (``Vega``, or SIMBAD's ``NAME Vega``), then a Bayer name (a Greek letter
# and the constellation, ``* alf Lyr``), then a Flamsteed number
# (``* 3 Lyr``), then any other starred name such as a variable-star name
# (``V* RR Lyr``). Group 1: the Henry Draper (HD) number, then the Hipparcos
# (HIP) number, then the other bright-star catalogs. Group 3: any survey
# name, then an ``AP J`` name. Group 4: Gaia DR3, then older releases. A
# name that matches none of its group's patterns comes last in the group.
_ORDER_WITHIN_RANK: dict[int, tuple[re.Pattern[str], ...]] = {
    0: (
        re.compile(r"^(?!\*\s|V\*\s)"),
        re.compile(r"^\*\s+(?:[a-z]{2,3}|[A-Za-z])\d{0,2}\s+[A-Z][a-z]{2}\b"),
        re.compile(r"^\*\s+\d+\s+[A-Z][a-z]{2}\b"),
    ),
    1: (re.compile(r"^HD[\s\d]"), re.compile(r"^HIP[\s\d]")),
    # Survey names: every survey but APASS (``AP J``) first, so TYC, 2MASS
    # and TIC win over an ``AP J`` name; ``AP J`` still ranks before Gaia.
    3: (re.compile(r"^(?!AP J)"),),
    # Gaia names: the newest release (DR3) first.
    4: (re.compile(r"^Gaia DR3\b"),),
}


def familiarity_key(name: str) -> tuple[int, int]:
    """Give the sort key that orders a star's names by familiarity.

    This is the library's one ranking of star names: `display_name_rank`
    gives the group, and inside the two most familiar groups the order
    people know names in breaks ties (see `_ORDER_WITHIN_RANK`).

    Parameters
    ----------
    name : `str`
        A name of the star, as SIMBAD or the library writes it.

    Returns
    -------
    key : `tuple` [`int`, `int`]
        The `display_name_rank` group, then the place inside the group;
        lower is more familiar.
    """
    text = name.strip()
    rank = display_name_rank(text)
    patterns = _ORDER_WITHIN_RANK.get(rank, ())
    for position, pattern in enumerate(patterns):
        if pattern.match(text):
            return rank, position
    return rank, len(patterns)


def order_names_by_familiarity(names: Iterable[str]) -> list[str]:
    """List a star's names, most familiar first, each once.

    Parameters
    ----------
    names : `Iterable` [`str`]
        Names of one star, in the order they were found. Empty names are
        left out.

    Returns
    -------
    ordered : `list` [`str`]
        The names, sorted by `familiarity_key`; names with equal keys keep
        their order.
    """
    unique: list[str] = []
    for name in names:
        text = str(name or "").strip()
        if text and text not in unique:
            unique.append(text)
    return sorted(unique, key=familiarity_key)


def most_familiar_name(identifiers: Iterable[str]) -> str | None:
    """Pick the name a person knows a star by best.

    Parameters
    ----------
    identifiers : `Iterable` [`str`]
        The star's names or SIMBAD identifiers, in any order.

    Returns
    -------
    name : `str` or `None`
        The most familiar one (see `familiarity_key`), with single spaces
        and without SIMBAD's ``NAME`` mark, or `None` for an empty list.
        Among names with equal keys the first in alphabetical order wins, so
        the answer does not depend on the order the names were listed in.
    """
    cleaned = [" ".join(str(item).split()) for item in identifiers if item and str(item).strip()]
    if not cleaned:
        return None
    return without_name_prefix(min(cleaned, key=lambda text: (familiarity_key(text), text)))


# The SIMBAD names kept as a star's aliases: proper, Bayer, Flamsteed and
# variable-star names, and the bright-star catalogs (groups 0 and 1 of
# `display_name_rank`). At most this many are kept, so the record stays
# small. Not tuning: a choice of what to show, not a measurement.
_ALIAS_NAME_RANK_LIMIT = 1
_MAXIMUM_ALIASES = 6


@dataclass(frozen=True)
class SimbadStarNames:
    """The id, name and aliases the library gives a star SIMBAD lists.

    Attributes
    ----------
    record_id : `str`
        The id the library saves the star under: ``Gaia DR3 <number>`` when
        SIMBAD lists a Gaia DR3 number, else SIMBAD's main identifier.
    name : `str`
        The most familiar name (see `most_familiar_name`).
    gaia_source_id : `int` or `None`
        The Gaia DR3 source number SIMBAD lists, if any.
    aliases : `list` [`str`]
        The other familiar names, most familiar first, without the id and
        the name, at most `_MAXIMUM_ALIASES`.
    """

    record_id: str
    name: str
    gaia_source_id: int | None
    aliases: list[str]


def name_simbad_star(main_id: str, identifiers: Iterable[str]) -> SimbadStarNames:
    """Name a star from SIMBAD's main identifier and list of identifiers.

    Both star identification paths (an astrometry run and a stack's own
    star names) name a SIMBAD star here, so the image and the library show
    the same name. A star Gaia DR3 lists is saved under its Gaia number,
    which every star in a field has and which never changes; a star Gaia
    does not list (the brightest ones) keeps its SIMBAD main identifier.

    Parameters
    ----------
    main_id : `str`
        SIMBAD's main identifier, or ``""`` when unknown.
    identifiers : `Iterable` [`str`]
        Every identifier SIMBAD lists for the star.

    Returns
    -------
    names : `SimbadStarNames`
        The id, name, Gaia number and aliases.
    """
    listed = [" ".join(str(item).split()) for item in identifiers if item and str(item).strip()]
    main = " ".join(str(main_id or "").split())
    gaia_source_id = gaia_dr3_source_id_from_names(listed)
    name = most_familiar_name([*listed, main]) or main or "Unknown"
    record_id = gaia_record_id(gaia_source_id) if gaia_source_id is not None else (main or name)
    # Only the names a reader may know the star by are kept as aliases, not
    # every survey number SIMBAD lists.
    familiar = [
        item
        for item in listed
        if not item.startswith(SIMBAD_NAME_PREFIX) and display_name_rank(item) <= _ALIAS_NAME_RANK_LIMIT
    ]
    aliases = [
        item for item in order_names_by_familiarity([main, *familiar]) if item not in (record_id, name)
    ][:_MAXIMUM_ALIASES]
    return SimbadStarNames(record_id=record_id, name=name, gaia_source_id=gaia_source_id, aliases=aliases)


# A Gaia DR3 name with a source number, such as "Gaia DR3 1328045433153485824".
# A made-up name for a Gaia star with no number ("Gaia DR3 J1234.5+12.3")
# does not match, because it is not digits only.
_GAIA_DR3_NAME_PATTERN = re.compile(rf"^\s*{re.escape(GAIA_DR3_PREFIX.strip())}\s+(\d+)\s*$")


def gaia_dr3_source_id_from_names(names: Iterable[str]) -> int | None:
    """Find a star's Gaia DR3 source number among its names.

    Parameters
    ----------
    names : `Iterable` [`str`]
        Names of one star, for example the ``|``-separated parts of SIMBAD's
        list of identifiers, or the star's own id and name.

    Returns
    -------
    source_id : `int` or `None`
        The number of the first name of the form ``Gaia DR3 <digits>``, or
        `None` when no name has that form.
    """
    for name in names:
        match = _GAIA_DR3_NAME_PATTERN.match(name)
        if match:
            return int(match.group(1))
    return None


def gaia_dr3_source_id_of(star: StellarObject) -> int | None:
    """Find a star's Gaia DR3 source number from everything it carries.

    This is the one place that answers "which Gaia DR3 source is this star?"
    for the reddening lookup of spectroscopy.

    Parameters
    ----------
    star : `StellarObject`
        The star. Its ``catalog.gaia_source_id`` (set from SIMBAD's list of
        names, or from a Gaia match) is used first. Otherwise its ``id``,
        ``name`` and ``target_ids`` are searched, in that order, for a name of
        the form ``Gaia DR3 <digits>``.

    Returns
    -------
    source_id : `int` or `None`
        The source number, or `None` when none is known. The brightest stars
        have none because Gaia DR3 does not list them.
    """
    if star.catalog is not None and star.catalog.gaia_source_id:
        return int(star.catalog.gaia_source_id)
    return gaia_dr3_source_id_from_names(str(text or "") for text in (star.id, star.name, *star.target_ids))


def aliases_of(star: StellarObject) -> list[str]:
    """Give the other names of a star, from its catalog values.

    Parameters
    ----------
    star : `StellarObject`
        The star.

    Returns
    -------
    aliases : `list` [`str`]
        ``catalog.aliases``, empty when the star has no catalog values.
    """
    return list(star.catalog.aliases) if star.catalog is not None else []


def set_aliases(star: StellarObject, aliases: list[str]) -> None:
    """Replace the other names of a star, which its catalog values hold.

    A star with no catalog values has nowhere to keep an alias, so the names
    are dropped.

    Parameters
    ----------
    star : `StellarObject`
        The star. Changed in place.
    aliases : `list` [`str`]
        The new aliases.
    """
    if star.catalog is not None:
        star.catalog = star.catalog.model_copy(update={"aliases": list(aliases)})


def settle_names(survivor: StellarObject, others: Iterable[StellarObject]) -> None:
    """Give a merged star its most familiar name and keep the rest as aliases.

    Every id, name and alias of the survivor and of the rows merged into it
    is a name of the one star. The most familiar (see `display_name_rank`)
    becomes the survivor's name, unless it is a position-only id, and the
    others, except the survivor's id and position-only ids, become its
    aliases.

    Parameters
    ----------
    survivor : `StellarObject`
        The row that is kept, with its final id already set. Changed in
        place.
    others : `Iterable` [`StellarObject`]
        The rows merged into it.
    """
    names = [survivor.name, *aliases_of(survivor)]
    for other in others:
        names.extend([other.name, other.id, *aliases_of(other)])
    ordered = [name for name in order_names_by_familiarity(names) if not name.startswith("FIELD_J")]
    best = ordered[0] if ordered else survivor.id
    if display_name_rank(best) >= display_name_rank(survivor.id):
        # No name is more familiar than the id itself (a Gaia number).
        best = survivor.id
    survivor.name = best
    set_aliases(survivor, [name for name in ordered if name not in (survivor.id, survivor.name)])


# Fields that identify the row itself or are recomputed fresh by every
# pipeline run regardless of what is already on disk -- never gap-filled
# from a duplicate, either because overwriting them from an arbitrary
# cluster member would be wrong (id/name/target_ids). The aliases live in the
# catalog values and are merged by `set_aliases`.
MERGE_EXCLUDED_FIELDS = frozenset({"id", "name", "target_ids"})


def is_empty_value(value: Any) -> bool:
    """Report whether a StellarObject field value counts as "not yet set".

    Parameters
    ----------
    value : `Any`
        A field value read off a `StellarObject`.

    Returns
    -------
    is_empty : `bool`
        `True` if this value carries no real information yet, so a
        duplicate's own value for the same field is worth copying in.
    """
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() == ""
    if isinstance(value, list | dict):
        return len(value) == 0
    if isinstance(value, Table):  # a light curve or a line table
        return len(value) == 0
    return False


def merge_duplicate_into_survivor(survivor: StellarObject, duplicate: StellarObject) -> None:
    """Copy a duplicate's non-empty fields onto the survivor, in place.

    Every declared `StellarObject` field is covered generically rather
    than hand-listed, so a field added to the model later is merged
    correctly without this function needing to be updated to match --
    the alternative (an explicit per-field list) is exactly the kind
    of thing that quietly drifts out of sync with the model it mirrors.
    Only fills a gap; a survivor's own non-empty value is never
    overwritten, so merging can only add data, never lose it. The light curves
    are joined frame by frame, with the variability records and session
    entries of the points the survivor gains (see `_join_photometry`).

    Parameters
    ----------
    survivor : `StellarObject`
        The row that will be kept, mutated in place.
    duplicate : `StellarObject`
        The row about to be deleted; nothing it uniquely holds is lost.
    """
    for field_name in duplicate.target_ids:
        if field_name not in survivor.target_ids:
            survivor.target_ids.append(field_name)
    # The duplicate's names stay known as the survivor's aliases. A
    # position-only id is no name, and the survivor's own id and name are
    # not repeated.
    names = order_names_by_familiarity([
        *aliases_of(survivor),
        duplicate.name,
        duplicate.id,
        *aliases_of(duplicate),
    ])
    aliases = [
        name for name in names if name not in (survivor.id, survivor.name) and not name.startswith("FIELD_J")
    ]

    _join_photometry(survivor, duplicate)

    for field_name in type(survivor).model_fields:
        if field_name in MERGE_EXCLUDED_FIELDS:
            continue
        if is_empty_value(getattr(survivor, field_name)):
            duplicate_value = getattr(duplicate, field_name)
            if not is_empty_value(duplicate_value):
                setattr(survivor, field_name, duplicate_value)
    set_aliases(survivor, aliases)


def _join_photometry(survivor: StellarObject, duplicate: StellarObject) -> None:
    """Give the survivor the duplicate's points of frames it lacks.

    On a frame both have, the survivor's point wins. The duplicate's
    variability record of a setup and filter the survivor has none of comes
    with its points, and so does the session entry of each gained session.

    Parameters
    ----------
    survivor : `StellarObject`
        The row that will be kept, mutated in place.
    duplicate : `StellarObject`
        The row about to be deleted.
    """
    other = duplicate.light_curve
    if other is None or len(other) == 0:
        return
    kept = survivor.light_curve
    taken = set() if kept is None else set(_frame_keys(kept))
    gained = [index for index, key in enumerate(_frame_keys(other)) if key not in taken]
    if not gained:
        return
    survivor.light_curve = merge_light_curves(kept, other)

    setups = {
        (str(other["configuration_id"][index] or ""), str(other["filter"][index] or "")) for index in gained
    }
    held = {(record.configuration_id, record.filter) for record in survivor.variability}
    survivor.variability = list(survivor.variability) + [
        record
        for record in duplicate.variability
        if (record.configuration_id, record.filter) not in held
        and (str(record.configuration_id or ""), str(record.filter or "")) in setups
    ]
    if survivor.photometry is not None and duplicate.photometry is not None:
        sessions = {str(other["session_id"][index]) for index in gained}
        sessions -= {entry.session_id for entry in survivor.photometry.sessions}
        frame_counts = {
            **duplicate.photometry._session_frame_counts,
            **survivor.photometry._session_frame_counts,
        }
        added = [entry for entry in duplicate.photometry.sessions if entry.session_id in sessions]
        if added:
            survivor.photometry = survivor.photometry.model_copy(
                update={"sessions": list(survivor.photometry.sessions) + added}
            )
        survivor.photometry._session_frame_counts = frame_counts


def _frame_keys(light_curve: TimeSeries) -> list[tuple[str, str]]:
    """Name the frame of each row of a light curve.

    Parameters
    ----------
    light_curve : `astropy.timeseries.TimeSeries`
        A light curve.

    Returns
    -------
    keys : `list` [`tuple` [`str`, `str`]]
        ``(target_id, frame_path)`` of each row.
    """
    return list(zip(map(str, light_curve["target_id"]), map(str, light_curve["frame_path"]), strict=True))


def merge_light_curves(first: TimeSeries | None, second: TimeSeries | None) -> TimeSeries | None:
    """Join two light curves of the same star, one row per frame.

    A frame is named by its target and path. Where both light curves have a
    row for a frame, the first is kept. The rows come out in time order, and
    the table metadata is the first's.

    Parameters
    ----------
    first : `astropy.timeseries.TimeSeries` or `None`
        The light curve that wins a tie (the survivor's, or the newer run's).
    second : `astropy.timeseries.TimeSeries` or `None`
        The other light curve.

    Returns
    -------
    merged : `astropy.timeseries.TimeSeries` or `None`
        The joined light curve; `None` when neither has a row.
    """
    if second is None or len(second) == 0:
        return first if first is not None and len(first) else None
    if first is None or len(first) == 0:
        return second
    taken = set(_frame_keys(first))
    extra = [index for index, key in enumerate(_frame_keys(second)) if key not in taken]
    if not extra:
        return first
    merged = vstack([first, second[extra]], metadata_conflicts="silent")
    merged.sort("time")
    return merged


def merge_cluster(stars: dict[str, StellarObject], survivor_id: str) -> tuple[StellarObject, list[str]] | str:
    """Fold every other row of a cluster into the survivor.

    Parameters
    ----------
    stars : `dict` [`str`, `StellarObject`]
        The cluster's rows, by id.
    survivor_id : `str`
        The id of the row to keep.

    Returns
    -------
    result : `tuple` or `str`
        ``(survivor, removed_ids)`` when the merge is safe, otherwise a
        sentence saying why the cluster was left alone.
    """
    survivor = stars[survivor_id]
    others = [star for star_id, star in stars.items() if star_id != survivor_id]

    # A catalog gives every object its own id, so two ids from the same
    # catalog are two different objects, however close together (a close
    # binary, or neighboring sources in a cluster).
    # A position-only id carries no catalog identity, so it is left out.
    families = [catalog_family(star_id) for star_id in stars if not star_id.startswith("FIELD_J")]
    if len(set(families)) < len(families):
        return "two rows come from the same catalog, so they are different objects"

    # Spectra are kept for every stack. Where two rows both have a spectrum
    # of the same stack, the one with more measured samples wins, and the
    # survivor's wins a tie (it is listed first).
    spectra_by_stack = {}
    for star in [survivor, *others]:
        for spectrum in star.spectra:
            stack = (spectrum.target_id, spectrum.configuration_id, spectrum.filter)
            held = spectra_by_stack.get(stack)
            if held is None or len(spectrum.data.flux) > len(held.data.flux):
                spectra_by_stack[stack] = spectrum
    if spectra_by_stack:
        survivor.spectra = list(spectra_by_stack.values())

    for other in others:
        merge_duplicate_into_survivor(survivor, other)
    settle_names(survivor, others)
    return survivor, [star.id for star in others]
