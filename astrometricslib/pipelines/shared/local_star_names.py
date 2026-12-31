"""Purpose: Name a star and give its comparison values from the local catalogs.

Description: Four downloaded catalogs answer "which star is this?" with no
network call: the IAU list of star names, the Hipparcos main catalog (I/239),
the Bright Star Catalogue (V/50) and Skiff's catalog of MK spectral types.
`look_up_local_star` finds the stars of those files near a position, joins the
entries that are one star and gives the one the position names as a
`LocalStarAnswer`. Two entries are one star when they share a Henry Draper
(HD) number, or, when either has none, when they lie within `SAME_STAR_ARCSEC`
of each other after the Hipparcos and Bright Star positions are moved to J2000
by proper motion. A caller that matches against a picture gives its date
(`epoch`): each star is then placed where it was on that date, moved by the
proper motion the Hipparcos or Bright Star entry gives, so a fast star such as
Altair or Arcturus is found where the picture shows it. The catalog's J2000
position stays in the answer for the star's record. The answer holds every
name the star has
(written the way SIMBAD writes them, so the library's one ranking of names
applies, see `catalog_star_identity.most_familiar_name`), its HD number, its V
magnitude and its comparison spectral type (Skiff's, else the Bright Star
Catalogue's, else Hipparcos's). The display name
follows that ranking: an IAU proper name such as ``Vega`` first, then a Bayer
name such as ``gam Cas``, then the HD number, then any other name. The names
and numbers are catalog values; the joining only decides which entries share a
star.
`local_stars_in_circle` gives every such star of a circle of sky, for naming a
whole stack.

The answer is a catalog value: it feeds the comparisons under quality and the
Astronomy Manager's brightness order. It never decides a star's own spectral
type, dust or lines. A missing file is a status: a missing catalog answers
nothing and the run asks the online services instead.
"""

import math
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import astropy.units as u
from astropy.coordinates import Angle, SkyCoord, search_around_sky
from astropy.time import Time

from astrometricslib._internal.drivers.local_catalogs.bright_star_names import (
    BrightStar,
    get_bright_star_catalog,
)
from astrometricslib._internal.drivers.local_catalogs.hipparcos_stars import (
    HipparcosStar,
    get_hipparcos_catalog,
    propagate_position,
    separation_arcsec,
)
from astrometricslib._internal.drivers.local_catalogs.iau_star_names import IauStarName, get_iau_star_names
from astrometricslib._internal.drivers.local_catalogs.skiff_types import SkiffStar, get_skiff_catalog
from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.run_bases import factor_for
from astrometricslib.models.catalog_values import _SIMBAD_EPOCH, CatalogMatch, CatalogValues, _catalog_sky
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    RunBasis,
    TunedParameter,
)
from astrometricslib.pipelines.shared.catalog_star_identity import name_simbad_star
from astrometricslib.pipelines.shared.optional_catalogs import open_optional_catalog
from astrometricslib.utilities.gaia_record_ids import GAIA_DR3_PREFIX

__all__ = [
    "BRIGHT_STAR_SOURCE_NAME",
    "HIPPARCOS_SOURCE_NAME",
    "IAU_SOURCE_NAME",
    "SKIFF_SOURCE_NAME",
    "UNRESOLVED_COMPANION_RADIUS_ARCSEC",
    "LocalStarAnswer",
    "apply_local_answer",
    "epoch_of",
    "local_catalogs_are_present",
    "local_stars_in_circle",
    "look_up_local_star",
    "without_unresolved_companions",
]

SKIFF_SOURCE_NAME = "Skiff B/mk"
"""How a catalog value says it came from the Skiff catalog of MK types."""

IAU_SOURCE_NAME = "IAU WGSN"
"""How a catalog value says it came from the IAU star names list."""

HIPPARCOS_SOURCE_NAME = "Hipparcos I/239"
"""How a catalog value says it came from the Hipparcos main catalog."""

BRIGHT_STAR_SOURCE_NAME = "Bright Star Catalogue V/50"
"""How a catalog value says it came from the Bright Star Catalogue."""

# The epoch of the positions asked for and of the Skiff and IAU positions
# (J2000). Hipparcos (epoch 1991.25) is moved to it by proper motion.
_QUERY_EPOCH = 2000.0

# Two catalog entries are one star when they carry the same HD number, or
# else (when either has none) when they sit this close together, with the
# Hipparcos and Bright Star positions moved to J2000. All give J2000
# positions of one star, which agree to well under an arcsecond; the
# separation of Aldebaran's two entries in the real files is 0.01 arcsec.
# Three arcseconds leaves room for a rounded position and is smaller than
# the gap between two bright stars of one field. A judgement call.
SAME_STAR_ARCSEC = TunedParameter(
    name="catalogs.iau_skiff_same_star_arcsec",
    default=3.0,
    unit="arcsec",
    description="Largest separation at which an IAU star-name entry and a Skiff entry are the same star.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    status=EvidenceStatus.DESIGN_ESTIMATE,
)

# Catalog entries closer together than this cannot be told apart in one of our
# frames, so the light comes from all of them and the brightest dominates. The
# scale is 1.9 arcseconds per pixel and a star's blur spans a few pixels; 3
# arcseconds is about one and a half pixels. Albireo's two stars (beta1 Cyg A,
# a K3II star, and its B9.5V companion, 0.4 arcseconds apart) were the case
# that showed the problem: the spectrum was K-type, but the star was named
# after the companion because it happened to be nearer by a fraction of a
# pixel. A judgement call, checked on that one pair.
# Stands for the sky distance within which a catalog neighbor blends with a
# star. It follows the star width: the value is a factor times the star
# width the run measured (3.0 on the reference setup).
UNRESOLVED_COMPANION_RADIUS_ARCSEC = TunedParameter(
    name="astrometry.unresolved_companion_radius_arcsec",
    default=factor_for(3.0, RunBasis.STAR_WIDTH_PX),
    unit="× star width",
    description="Catalog entries closer together than this cannot be told apart in a frame.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.DETERMINED_EACH_RUN,
    basis=RunBasis.STAR_WIDTH_PX,
    reference_value=3.0,
    equipment=frozenset({EquipmentKind.TELESCOPE}),
    register_entry="AST-10",
)


_HD_NAME_PATTERN = re.compile(r"^HD\s+(\d+)$")

# A Bayer name is a Greek-letter abbreviation (with an optional number) and
# a constellation abbreviation, such as "gam Cas" or "alf Lyr". SIMBAD writes
# it with a leading star mark ("* gam Cas"), which the library's ranking of
# names expects.
_BAYER_NAME_PATTERN = re.compile(r"^[a-z]{2,3}\d{0,2}\s+[A-Z][a-z]{2}$")

# A Flamsteed name is a number and a constellation, such as "3 Lyr".
_FLAMSTEED_NAME_PATTERN = re.compile(r"^\d{1,3}\s+[A-Z][a-z]{2}$")

# A variable-star name is one or two capital letters (or V and a number) and
# a constellation, such as "RR Lyr" or "V1500 Cyg". SIMBAD writes "V* RR Lyr".
_VARIABLE_NAME_PATTERN = re.compile(r"^(?:[A-Z]{1,2}|V\d{3,4})\s+[A-Z][a-z]{2}$")


@dataclass(frozen=True)
class LocalStarAnswer:
    """What the local catalogs say about one star.

    Attributes
    ----------
    identifiers : `tuple` [`str`]
        Every name of the star, in SIMBAD's style (``* gam Cas``,
        ``HD 5394``, ``Vega``), so the library's name ranking applies.
    hd_id : `str`
        ``HD <number>`` when the star has an HD number, else ``""``.
    ra_deg, dec_deg : `float`
        The star's position in degrees: on the date asked for, or the catalog
        position (J2000) when no date was given.
    magnitude : `float` or `None`
        The catalog magnitude (the IAU list's when it has one, else Skiff's).
    magnitude_band : `str`
        The band of that magnitude, such as ``V`` (empty when none).
    spectral_type : `str`
        The comparison spectral type from Skiff, empty when it has none.
    sources : `tuple` [`str`]
        The catalogs that answered, such as ``("IAU WGSN", "Skiff B/mk")``.
    separation_arcsec : `float`
        How far the catalog star is from the position asked, in arcseconds
        (0 when listing a circle).
    j2000_ra_deg, j2000_dec_deg : `float` or `None`
        The catalog position (J2000), in degrees; `None` means `ra_deg` and
        `dec_deg` are it.
    """

    identifiers: tuple[str, ...]
    hd_id: str
    ra_deg: float
    dec_deg: float
    magnitude: float | None
    magnitude_band: str
    spectral_type: str
    sources: tuple[str, ...]
    separation_arcsec: float = 0.0
    j2000_ra_deg: float | None = None
    j2000_dec_deg: float | None = None


def epoch_of(time: Time | None) -> float | None:
    """Give the date of a picture as the catalogs are asked for it.

    Parameters
    ----------
    time : `astropy.time.Time` or `None`
        When the picture was taken.

    Returns
    -------
    epoch : `float` or `None`
        The Julian year, or `None` when the date is not known.
    """
    return None if time is None else float(time.jyear)


def local_catalogs_are_present(folder: str | Path | None = None) -> bool:
    """Say whether at least one of the naming catalogs is on the disk.

    Parameters
    ----------
    folder : `str` or `pathlib.Path`, optional
        The catalogs folder. Default: the app's catalogs folder.

    Returns
    -------
    is_present : `bool`
        `True` when the Skiff file, the IAU list, the Hipparcos file or the
        Bright Star Catalogue can be read.
    """
    return (
        open_optional_catalog("Skiff", get_skiff_catalog, folder) is not None
        or open_optional_catalog("IAU", get_iau_star_names, folder) is not None
        or open_optional_catalog("Hipparcos", get_hipparcos_catalog, folder) is not None
        or open_optional_catalog("Bright Star", get_bright_star_catalog, folder) is not None
    )


def _in_simbad_style(name: str) -> str:
    """Write a catalog name the way SIMBAD writes it.

    Parameters
    ----------
    name : `str`
        A name from the Skiff file, such as ``gam Cas`` or ``HD 5394``.

    Returns
    -------
    styled : `str`
        ``* gam Cas`` for a Bayer or Flamsteed name, ``V* RR Lyr`` for a
        variable-star name, otherwise the name with single spaces.
    """
    text = " ".join(name.split())
    if _BAYER_NAME_PATTERN.match(text) or _FLAMSTEED_NAME_PATTERN.match(text):
        return f"* {text}"
    if _VARIABLE_NAME_PATTERN.match(text):
        return f"V* {text}"
    return text


def _hd_number(names: tuple[str, ...]) -> int | None:
    """Find an HD number among some names.

    Parameters
    ----------
    names : `tuple` [`str`]
        Names of one star.

    Returns
    -------
    number : `int` or `None`
        The Henry Draper number, or `None` when no name is an HD name.
    """
    for name in names:
        found = _HD_NAME_PATTERN.match(" ".join(name.split()))
        if found:
            return int(found.group(1))
    return None


def _iau_identifiers(entry: IauStarName) -> list[str]:
    """List the names one IAU entry gives a star.

    Parameters
    ----------
    entry : `IauStarName`
        The IAU entry.

    Returns
    -------
    identifiers : `list` [`str`]
        The proper name, the Bayer name (``* alf Lyr``), the catalog
        designation and the HD number, each when the entry has it.
    """
    identifiers = [entry.proper_name]
    if entry.bayer and entry.constellation:
        identifiers.append(f"* {entry.bayer} {entry.constellation}")
    if entry.designation:
        identifiers.append(entry.designation)
    if entry.hd is not None:
        identifiers.append(f"HD {entry.hd}")
    return [name for name in identifiers if name]


@dataclass(frozen=True)
class _Entry:
    """What one catalog says about one star.

    Attributes
    ----------
    source : `str`
        The catalog's source name.
    identifiers : `tuple` [`str`]
        The names the entry gives the star, in SIMBAD's style.
    hd : `int` or `None`
        The HD number.
    ra_deg, dec_deg : `float`
        The position at `_QUERY_EPOCH`, in degrees.
    magnitude : `float` or `None`
        The magnitude.
    band : `str`
        The band of that magnitude.
    spectral_type : `str`
        The spectral type, empty when none.
    separation_arcsec : `float`
        Distance from the position asked, in arcseconds.
    motion : `tuple` [`float`, `float`] or `None`
        Proper motion in right ascension (with the cosine of the declination)
        and in declination, in milliarcseconds per year. `None` for a catalog
        that gives none.
    """

    source: str
    identifiers: tuple[str, ...]
    hd: int | None
    ra_deg: float
    dec_deg: float
    magnitude: float | None
    band: str
    spectral_type: str
    separation_arcsec: float
    motion: tuple[float, float] | None = None


@dataclass(frozen=True)
class _Group:
    """The entries of the catalogs that are one star.

    Attributes
    ----------
    entries : `tuple` [`_Entry`]
        The entries, in the order IAU, Hipparcos, Bright Star, Skiff.
    separation_arcsec : `float`
        The smallest separation of any entry from the position asked.
    magnitude : `float` or `None`
        The first magnitude among the entries, in that order.
    position : `tuple` [`float`, `float`] or `None`
        Where the star was on the date asked for, in degrees; `None` when no
        date was given.
    """

    entries: tuple[_Entry, ...]
    separation_arcsec: float
    magnitude: float | None
    position: tuple[float, float] | None = None


def _iau_entry(entry: IauStarName) -> _Entry:
    """Describe an IAU entry.

    Parameters
    ----------
    entry : `IauStarName`
        The IAU entry.

    Returns
    -------
    entry : `_Entry`
        Its names, HD number, position and magnitude.
    """
    return _Entry(
        source=IAU_SOURCE_NAME,
        identifiers=tuple(_iau_identifiers(entry)),
        hd=entry.hd,
        ra_deg=entry.ra_deg,
        dec_deg=entry.dec_deg,
        magnitude=entry.magnitude,
        band=entry.magnitude_band,
        spectral_type="",
        separation_arcsec=entry.separation_arcsec,
    )


def _hipparcos_entry(star: HipparcosStar) -> _Entry:
    """Describe a Hipparcos star.

    Parameters
    ----------
    star : `HipparcosStar`
        The star, with its position at `_QUERY_EPOCH`.

    Returns
    -------
    entry : `_Entry`
        Its names (``HIP``, ``HD``, then the Durchmusterung names), position,
        magnitude and spectral type.
    """
    identifiers = [f"HIP {star.hip}"]
    if star.hd is not None:
        identifiers.append(f"HD {star.hd}")
    identifiers.extend(star.durchmusterung_names)
    return _Entry(
        source=HIPPARCOS_SOURCE_NAME,
        identifiers=tuple(identifiers),
        hd=star.hd,
        ra_deg=star.ra_deg,
        dec_deg=star.dec_deg,
        magnitude=star.magnitude,
        band="V" if star.magnitude is not None else "",
        spectral_type=star.spectral_type,
        separation_arcsec=star.separation_arcsec,
        motion=(star.pm_ra_mas_per_year, star.pm_dec_mas_per_year),
    )


def _bright_star_entry(star: BrightStar) -> _Entry:
    """Describe a Bright Star Catalogue star.

    Parameters
    ----------
    star : `BrightStar`
        The star, with its position at `_QUERY_EPOCH`.

    Returns
    -------
    entry : `_Entry`
        Its names (Bayer and Flamsteed, then ``HR`` and ``HD``), position,
        magnitude and spectral type.
    """
    identifiers = [*star.names, f"HR {star.hr}"]
    if star.hd is not None:
        identifiers.append(f"HD {star.hd}")
    return _Entry(
        source=BRIGHT_STAR_SOURCE_NAME,
        identifiers=tuple(identifiers),
        hd=star.hd,
        ra_deg=star.ra_deg,
        dec_deg=star.dec_deg,
        magnitude=star.magnitude,
        band="V" if star.magnitude is not None else "",
        spectral_type=star.spectral_type,
        separation_arcsec=star.separation_arcsec,
        motion=(star.pm_ra_mas_per_year, star.pm_dec_mas_per_year),
    )


def _skiff_entry(star: SkiffStar) -> _Entry:
    """Describe a Skiff star.

    Parameters
    ----------
    star : `SkiffStar`
        The Skiff star.

    Returns
    -------
    entry : `_Entry`
        Its names, HD number, position, magnitude and MK spectral type.
    """
    return _Entry(
        source=SKIFF_SOURCE_NAME,
        identifiers=tuple(_in_simbad_style(name) for name in star.names),
        hd=_hd_number(star.names),
        ra_deg=star.ra_deg,
        dec_deg=star.dec_deg,
        magnitude=star.magnitude,
        band=star.magnitude_band,
        spectral_type=star.spectral_type,
        separation_arcsec=star.separation_arcsec,
    )


def _entries_near(
    ra_deg: float, dec_deg: float, radius_arcsec: float, folder: str | Path | None
) -> list[_Entry]:
    """Collect the entries of every catalog on the disk inside a circle.

    Parameters
    ----------
    ra_deg, dec_deg : `float`
        The center, in degrees.
    radius_arcsec : `float`
        The radius, in arcseconds.
    folder : `str` or `pathlib.Path` or `None`
        The catalogs folder.

    Returns
    -------
    entries : `list` [`_Entry`]
        The entries in the order IAU, Hipparcos, Bright Star, Skiff, each
        catalog nearest first. A catalog that is not on the disk, or that
        cannot be read, adds none (a warning is logged once).
    """
    entries: list[_Entry] = []
    iau = open_optional_catalog("IAU", get_iau_star_names, folder)
    if iau is not None:
        entries.extend(_iau_entry(entry) for entry in iau.cone(ra_deg, dec_deg, radius_arcsec))
    hipparcos = open_optional_catalog("Hipparcos", get_hipparcos_catalog, folder)
    if hipparcos is not None:
        entries.extend(
            _hipparcos_entry(star) for star in hipparcos.cone(ra_deg, dec_deg, radius_arcsec, _QUERY_EPOCH)
        )
    bright = open_optional_catalog("Bright Star", get_bright_star_catalog, folder)
    if bright is not None:
        entries.extend(
            _bright_star_entry(star) for star in bright.cone(ra_deg, dec_deg, radius_arcsec, _QUERY_EPOCH)
        )
    skiff = open_optional_catalog("Skiff", get_skiff_catalog, folder)
    if skiff is not None:
        entries.extend(_skiff_entry(star) for star in skiff.cone(ra_deg, dec_deg, radius_arcsec))
    return entries


def _same_star(first: _Entry, second: _Entry) -> bool:
    """Say whether two entries are one star.

    Parameters
    ----------
    first, second : `_Entry`
        Entries of two catalogs.

    Returns
    -------
    is_same : `bool`
        With an HD number on both, whether the numbers are equal; otherwise
        whether the positions are within `SAME_STAR_ARCSEC`.
    """
    if first.hd is not None and second.hd is not None:
        return first.hd == second.hd
    delta_ra = (first.ra_deg - second.ra_deg) * math.cos(math.radians(first.dec_deg))
    delta_dec = first.dec_deg - second.dec_deg
    return (delta_ra**2 + delta_dec**2) ** 0.5 * 3600.0 <= resolve(SAME_STAR_ARCSEC).value


def _group_stars(entries: list[_Entry]) -> list[_Group]:
    """Join the entries that are one star.

    An entry joins the first group that has an entry it is the same star as,
    unless a member of the group has another HD number than the entry (two
    stars of a close double stay apart).

    Parameters
    ----------
    entries : `list` [`_Entry`]
        The entries, in priority order.

    Returns
    -------
    groups : `list` [`_Group`]
        One group per star, nearest first.
    """
    members: list[list[_Entry]] = []
    for entry in entries:
        for group in members:
            has_other_hd = any(
                entry.hd is not None and member.hd is not None and member.hd != entry.hd for member in group
            )
            if not has_other_hd and any(_same_star(entry, member) for member in group):
                group.append(entry)
                break
        else:
            members.append([entry])
    groups = [
        _Group(
            entries=tuple(group),
            separation_arcsec=min(entry.separation_arcsec for entry in group),
            magnitude=next((entry.magnitude for entry in group if entry.magnitude is not None), None),
        )
        for group in members
    ]
    return sorted(groups, key=lambda group: group.separation_arcsec)


def _stars_near(
    ra_deg: float, dec_deg: float, radius_arcsec: float, folder: str | Path | None, epoch: float | None
) -> list[_Group]:
    """Group the catalog stars inside a circle, placed at a date.

    Only Hipparcos and the Bright Star Catalogue give a proper motion. The IAU
    and Skiff positions stay at J2000, so their entries of a star that moved
    into the circle are looked for where that star was in J2000, and move with
    it.

    Parameters
    ----------
    ra_deg, dec_deg : `float`
        The center, in degrees.
    radius_arcsec : `float`
        The radius, in arcseconds.
    folder : `str` or `pathlib.Path` or `None`
        The catalogs folder.
    epoch : `float` or `None`
        The date, as a Julian year; `None` keeps the J2000 positions.

    Returns
    -------
    groups : `list` [`_Group`]
        One group per star inside the circle at that date, nearest first.
    """
    entries = _entries_near(ra_deg, dec_deg, radius_arcsec, folder)
    if epoch is None:
        return _group_stars(entries)
    years = epoch - _QUERY_EPOCH
    # Where each star that is in the circle at the date stood in J2000.
    origins: list[tuple[float, float]] = []
    for opener, label in ((get_hipparcos_catalog, "Hipparcos"), (get_bright_star_catalog, "Bright Star")):
        catalog = open_optional_catalog(label, opener, folder)
        if catalog is None:
            continue
        for star in catalog.cone(ra_deg, dec_deg, radius_arcsec, epoch):
            was_ra, was_dec = propagate_position(
                star.ra_deg, star.dec_deg, star.pm_ra_mas_per_year, star.pm_dec_mas_per_year, -years
            )
            origins.append((float(was_ra), float(was_dec)))
    reach = float(resolve(SAME_STAR_ARCSEC).value)
    seen = {(entry.source, entry.identifiers) for entry in entries}
    for was_ra, was_dec in origins:
        if separation_arcsec(was_ra, was_dec, ra_deg, dec_deg) + reach <= radius_arcsec:
            continue
        for entry in _entries_near(was_ra, was_dec, reach, folder):
            if (entry.source, entry.identifiers) not in seen:
                seen.add((entry.source, entry.identifiers))
                entries.append(entry)
    # One catalog's entries first, as `_entries_near` gives them.
    order = (IAU_SOURCE_NAME, HIPPARCOS_SOURCE_NAME, BRIGHT_STAR_SOURCE_NAME, SKIFF_SOURCE_NAME)
    entries.sort(key=lambda entry: order.index(entry.source))
    placed = []
    for group in _group_stars(entries):
        first = group.entries[0]
        motion = next((entry.motion for entry in group.entries if entry.motion is not None), (0.0, 0.0))
        now_ra, now_dec = propagate_position(first.ra_deg, first.dec_deg, *motion, years)
        separation = float(separation_arcsec(now_ra, now_dec, ra_deg, dec_deg))
        if separation <= radius_arcsec:
            position = (float(now_ra), float(now_dec))
            placed.append(replace(group, separation_arcsec=separation, position=position))
    return sorted(placed, key=lambda group: group.separation_arcsec)


def _join(group: _Group, separation_arcsec: float) -> LocalStarAnswer:
    """Join the entries of one star into one answer.

    Names come from every entry, in the order IAU, Hipparcos, Bright Star,
    Skiff. The J2000 position is the first entry's, and the position is the
    group's at the date asked for. The magnitude is the first one
    any entry has. The spectral type is Skiff's, else the Bright Star
    Catalogue's, else Hipparcos's.

    Parameters
    ----------
    group : `_Group`
        The entries of one star; at least one.
    separation_arcsec : `float`
        The distance from the position asked, in arcseconds.

    Returns
    -------
    answer : `LocalStarAnswer`
        The joined answer.
    """
    entries = group.entries
    identifiers = list(dict.fromkeys(name for entry in entries for name in entry.identifiers))
    hd_number = next((entry.hd for entry in entries if entry.hd is not None), None)
    with_magnitude = next((entry for entry in entries if entry.magnitude is not None), None)
    spectral_type = ""
    for source in (SKIFF_SOURCE_NAME, BRIGHT_STAR_SOURCE_NAME, HIPPARCOS_SOURCE_NAME):
        spectral_type = next(
            (entry.spectral_type for entry in entries if entry.source == source and entry.spectral_type), ""
        )
        if spectral_type:
            break
    ra_deg, dec_deg = group.position or (entries[0].ra_deg, entries[0].dec_deg)
    return LocalStarAnswer(
        identifiers=tuple(identifiers),
        hd_id=f"HD {hd_number}" if hd_number is not None else "",
        ra_deg=float(ra_deg),
        dec_deg=float(dec_deg),
        j2000_ra_deg=float(entries[0].ra_deg),
        j2000_dec_deg=float(entries[0].dec_deg),
        magnitude=with_magnitude.magnitude if with_magnitude is not None else None,
        magnitude_band=with_magnitude.band if with_magnitude is not None else "",
        spectral_type=spectral_type,
        sources=tuple(dict.fromkeys(entry.source for entry in entries)),
        separation_arcsec=separation_arcsec,
    )


def _brightest_unresolved(stars: list[Any], magnitude_of: Callable[[Any], float | None]) -> Any:
    """Pick the catalog star a detection is named after.

    Catalog stars within `UNRESOLVED_COMPANION_RADIUS_ARCSEC` of the position
    cannot be told apart in one of our frames (a close double such as
    Albireo), so the brightest of them, which dominates the light, names the
    detection. A star with no magnitude counts as the faintest. When none of
    them has a magnitude, or only one is that close, the nearest star wins.

    Parameters
    ----------
    stars : `list`
        Catalog stars, nearest first, each with `separation_arcsec`.
    magnitude_of : `callable`
        Gives a star's magnitude, or `None`.

    Returns
    -------
    star : `object`
        The chosen star.
    """
    radius = resolve(UNRESOLVED_COMPANION_RADIUS_ARCSEC).value
    close = [star for star in stars if star.separation_arcsec <= radius]
    with_magnitude = [star for star in close if magnitude_of(star) is not None]
    if len(close) < 2 or not with_magnitude:
        return stars[0]
    return min(with_magnitude, key=magnitude_of)


def without_unresolved_companions(answers: list[LocalStarAnswer]) -> list[LocalStarAnswer]:
    """Leave out each star that cannot be told apart from a brighter one.

    It is the rule of `look_up_local_star` for a caller that lists the stars
    of a whole field and matches them by distance itself: of two entries
    closer than `UNRESOLVED_COMPANION_RADIUS_ARCSEC`, only the brighter may
    name a detection. A star with no magnitude counts as the faintest.

    Parameters
    ----------
    answers : `list` [`LocalStarAnswer`]
        The stars of a field.

    Returns
    -------
    answers : `list` [`LocalStarAnswer`]
        Those that no brighter one covers, in the same order.
    """
    if len(answers) < 2:
        return answers
    positions = SkyCoord(
        ra=[answer.ra_deg for answer in answers] * u.deg, dec=[answer.dec_deg for answer in answers] * u.deg
    )
    radius = float(resolve(UNRESOLVED_COMPANION_RADIUS_ARCSEC).value)
    first, second, _, _ = search_around_sky(positions, positions, radius * u.arcsec)
    # Brightness first, then the place in the list, so equals keep one of two.
    rank = [(math.inf if a.magnitude is None else a.magnitude, number) for number, a in enumerate(answers)]
    covered: set[int] = set()
    for number, other in sorted(zip(first.tolist(), second.tolist(), strict=True), key=lambda p: rank[p[0]]):
        if number not in covered and rank[other] > rank[number]:
            covered.add(other)
    return [answer for number, answer in enumerate(answers) if number not in covered]


def look_up_local_star(
    ra_deg: float,
    dec_deg: float,
    radius_arcsec: float,
    folder: str | Path | None = None,
    epoch: float | None = None,
) -> LocalStarAnswer | None:
    """Find the star of the local catalogs that a position names.

    The nearest star names it, unless several stars lie within
    `UNRESOLVED_COMPANION_RADIUS_ARCSEC`: then the brightest of them does.

    Parameters
    ----------
    ra_deg, dec_deg : `float`
        The position, in degrees, as measured on the date `epoch`.
    radius_arcsec : `float`
        The search radius, in arcseconds.
    folder : `str` or `pathlib.Path`, optional
        The catalogs folder. Default: the app's catalogs folder.
    epoch : `float`, optional
        The date of the measurement, as a Julian year. Catalog stars are moved
        to it by their proper motion. Default: J2000.

    Returns
    -------
    answer : `LocalStarAnswer` or `None`
        The entries of the IAU, Hipparcos, Bright Star and Skiff catalogs that
        are the star, joined. `None` when no file has a star in the circle or
        no file is on the disk.
    """
    groups = _stars_near(ra_deg, dec_deg, radius_arcsec, folder, epoch)
    if not groups:
        return None
    group = _brightest_unresolved(groups, lambda candidate: candidate.magnitude)
    return _join(group, group.separation_arcsec)


def local_stars_in_circle(
    ra_deg: float,
    dec_deg: float,
    radius_deg: float,
    folder: str | Path | None = None,
    epoch: float | None = None,
) -> list[LocalStarAnswer]:
    """List the stars of the local catalogs inside a circle of sky.

    Parameters
    ----------
    ra_deg, dec_deg : `float`
        The center of the circle, in degrees, on the date `epoch`.
    radius_deg : `float`
        The radius, in degrees.
    folder : `str` or `pathlib.Path`, optional
        The catalogs folder. Default: the app's catalogs folder.
    epoch : `float`, optional
        The date of the picture, as a Julian year. Catalog stars are moved to
        it by their proper motion. Default: J2000.

    Returns
    -------
    answers : `list` [`LocalStarAnswer`]
        One answer per star, joining the entries of every catalog that lists
        it. Empty when no file is on the disk.
    """
    groups = _stars_near(ra_deg, dec_deg, radius_deg * 3600.0, folder, epoch)
    return [_join(group, 0.0) for group in groups]


def join_sources(existing: str, added: tuple[str, ...]) -> str:
    """Add catalog names to a catalog value's source text, each once.

    Parameters
    ----------
    existing : `str`
        The source text now, such as ``SIMBAD`` or ``Gaia DR3`` (or empty).
    added : `tuple` [`str`]
        The catalogs to add.

    Returns
    -------
    source : `str`
        The names joined with `` + ``, the old ones first.
    """
    parts = [part for part in existing.split(" + ") if part]
    parts.extend(name for name in added if name not in parts)
    return " + ".join(parts)


def apply_local_answer(stellar_object: Any, answer: LocalStarAnswer) -> None:
    """Put a local catalog answer on a named (or unnamed) star.

    The answer wins for the star's display name (the library's name ranking
    over every name the star has), its spectral type for comparisons, and its
    V magnitude. The id follows one rule: a star Gaia DR3 matched keeps its
    Gaia id; otherwise a star with an HD number takes ``HD <number>``;
    otherwise it keeps the id it has (a SIMBAD main identifier, or the
    position-only ``FIELD_J`` id). A star Gaia matched also keeps Gaia's
    magnitude and band (G), which the photometry comparison reads; the local
    V magnitude fills only a star with no magnitude, or replaces SIMBAD's.
    The catalog values' source gains the local catalog names. The values are
    catalog values, not measurements: they feed only comparisons under
    quality.

    Parameters
    ----------
    stellar_object : `StellarObject`
        The star. Changed in place.
    answer : `LocalStarAnswer`
        What the local catalogs say about it.
    """
    catalog = stellar_object.catalog
    old_id = str(stellar_object.id)
    has_gaia_id = old_id.startswith(GAIA_DR3_PREFIX)
    is_field_id = old_id.startswith("FIELD_J")
    listed = list(answer.identifiers)
    if catalog is not None:
        listed.extend(catalog.aliases)
    if stellar_object.name and not is_field_id:
        listed.append(str(stellar_object.name))
    if has_gaia_id:
        final_id = old_id
    elif answer.hd_id:
        final_id = answer.hd_id
    else:
        final_id = old_id
    names = name_simbad_star(answer.hd_id or (old_id if not is_field_id else ""), listed)
    display_name = names.name
    aliases = [
        alias
        for alias in dict.fromkeys([*names.aliases, names.record_id])
        if alias not in (final_id, display_name) and not alias.startswith("FIELD_J")
    ]
    from_gaia = catalog is not None and catalog.band == "G"
    if catalog is None:
        catalog = CatalogValues(
            source="",
            job_id="",
            sky=_catalog_sky(
                answer.ra_deg if answer.j2000_ra_deg is None else answer.j2000_ra_deg,
                answer.dec_deg if answer.j2000_dec_deg is None else answer.j2000_dec_deg,
                _SIMBAD_EPOCH,
            ),
            quality=CatalogMatch(separation=Angle(answer.separation_arcsec, u.arcsec), matched_via="local"),
        )
    update: dict[str, Any] = {
        "source": join_sources(catalog.source, answer.sources),
        "aliases": aliases,
    }
    if answer.spectral_type:
        update["spectral_type"] = answer.spectral_type
    if answer.magnitude is not None and not (from_gaia and catalog.mag is not None):
        update["mag"] = answer.magnitude
        update["band"] = answer.magnitude_band or "V"
    stellar_object.catalog = catalog.model_copy(update=update)
    stellar_object.id = final_id
    stellar_object.name = display_name
