"""Purpose: Name a star and give its comparison values from the local catalogs.

Description: The downloaded Skiff catalog of MK spectral types and the IAU list
of star names answer "which star is this?" with no network call.
`look_up_local_star` finds the nearest star of those two files near a
position and joins them into one `LocalStarAnswer`: every name the star has
(written the way SIMBAD writes them, so the library's one ranking of names
applies, see `catalog_star_identity.most_familiar_name`), its Henry Draper (HD)
number, its V magnitude and its comparison spectral type. The display name
follows that ranking: an IAU proper name such as ``Vega`` first, then a Bayer
name such as ``gam Cas``, then the HD number, then any other name.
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
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import astropy.units as u
from astropy.coordinates import Angle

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
from astrometricslib.utilities.gaia_record_ids import GAIA_DR3_PREFIX

__all__ = [
    "IAU_SOURCE_NAME",
    "SKIFF_SOURCE_NAME",
    "UNRESOLVED_COMPANION_RADIUS_ARCSEC",
    "LocalStarAnswer",
    "apply_local_answer",
    "local_catalogs_are_present",
    "local_stars_in_circle",
    "look_up_local_star",
]

SKIFF_SOURCE_NAME = "Skiff B/mk"
"""How a catalog value says it came from the Skiff catalog of MK types."""

IAU_SOURCE_NAME = "IAU WGSN"
"""How a catalog value says it came from the IAU star names list."""

# An IAU entry and a Skiff entry are one star when they carry the same HD
# number, or else when they sit this close together. Both give J2000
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
        The catalog position (J2000), in degrees.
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


def local_catalogs_are_present(folder: str | Path | None = None) -> bool:
    """Say whether at least one of the naming catalogs is on the disk.

    Parameters
    ----------
    folder : `str` or `pathlib.Path`, optional
        The catalogs folder. Default: the app's catalogs folder.

    Returns
    -------
    is_present : `bool`
        `True` when the Skiff file or the IAU list can be read.
    """
    return get_skiff_catalog(folder) is not None or get_iau_star_names(folder) is not None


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


def _join(
    skiff_star: SkiffStar | None, iau_entry: IauStarName | None, separation_arcsec: float
) -> LocalStarAnswer:
    """Join one Skiff star and one IAU entry of the same star.

    Parameters
    ----------
    skiff_star : `SkiffStar` or `None`
        The Skiff star, if any.
    iau_entry : `IauStarName` or `None`
        The IAU entry, if any. At least one of the two must be given.
    separation_arcsec : `float`
        The distance from the position asked, in arcseconds.

    Returns
    -------
    answer : `LocalStarAnswer`
        The joined answer.
    """
    identifiers: list[str] = []
    sources: list[str] = []
    if iau_entry is not None:
        identifiers.extend(_iau_identifiers(iau_entry))
        sources.append(IAU_SOURCE_NAME)
    if skiff_star is not None:
        identifiers.extend(_in_simbad_style(name) for name in skiff_star.names)
        sources.append(SKIFF_SOURCE_NAME)
    identifiers = list(dict.fromkeys(identifiers))
    hd_number = iau_entry.hd if iau_entry is not None and iau_entry.hd is not None else None
    if hd_number is None and skiff_star is not None:
        hd_number = _hd_number(skiff_star.names)
    magnitude: float | None = None
    band = ""
    if iau_entry is not None and iau_entry.magnitude is not None:
        magnitude, band = iau_entry.magnitude, iau_entry.magnitude_band
    elif skiff_star is not None and skiff_star.magnitude is not None:
        magnitude, band = skiff_star.magnitude, skiff_star.magnitude_band
    primary = skiff_star if skiff_star is not None else iau_entry
    return LocalStarAnswer(
        identifiers=tuple(identifiers),
        hd_id=f"HD {hd_number}" if hd_number is not None else "",
        ra_deg=float(primary.ra_deg),
        dec_deg=float(primary.dec_deg),
        magnitude=magnitude,
        magnitude_band=band,
        spectral_type=skiff_star.spectral_type if skiff_star is not None else "",
        sources=tuple(sources),
        separation_arcsec=separation_arcsec,
    )


def _same_star(skiff_star: SkiffStar, iau_entry: IauStarName) -> bool:
    """Say whether a Skiff star and an IAU entry are one star.

    Parameters
    ----------
    skiff_star : `SkiffStar`
        The Skiff star.
    iau_entry : `IauStarName`
        The IAU entry.

    Returns
    -------
    is_same : `bool`
        `True` when they share an HD number, or sit within `SAME_STAR_ARCSEC`.
    """
    skiff_hd = _hd_number(skiff_star.names)
    if skiff_hd is not None and iau_entry.hd is not None:
        return skiff_hd == iau_entry.hd
    delta_ra = (skiff_star.ra_deg - iau_entry.ra_deg) * math.cos(math.radians(skiff_star.dec_deg))
    delta_dec = skiff_star.dec_deg - iau_entry.dec_deg
    return (delta_ra**2 + delta_dec**2) ** 0.5 * 3600.0 <= resolve(SAME_STAR_ARCSEC).value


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


def look_up_local_star(
    ra_deg: float, dec_deg: float, radius_arcsec: float, folder: str | Path | None = None
) -> LocalStarAnswer | None:
    """Find the star of the local catalogs that a position names.

    The nearest star names it, unless several stars lie within
    `UNRESOLVED_COMPANION_RADIUS_ARCSEC`: then the brightest of them does.

    Parameters
    ----------
    ra_deg, dec_deg : `float`
        The position, in degrees.
    radius_arcsec : `float`
        The search radius, in arcseconds.
    folder : `str` or `pathlib.Path`, optional
        The catalogs folder. Default: the app's catalogs folder.

    Returns
    -------
    answer : `LocalStarAnswer` or `None`
        The Skiff star joined with its IAU entry, or the nearest IAU
        entry when Skiff has no star there. `None` when neither file has a star
        in the circle or no file is on the disk.
    """
    skiff = get_skiff_catalog(folder)
    iau = get_iau_star_names(folder)
    skiff_stars = skiff.cone(ra_deg, dec_deg, radius_arcsec) if skiff is not None else []
    iau_entries = iau.cone(ra_deg, dec_deg, radius_arcsec) if iau is not None else []
    if skiff_stars:
        skiff_star = _brightest_unresolved(skiff_stars, lambda star: star.magnitude)
        partner = next((entry for entry in iau_entries if _same_star(skiff_star, entry)), None)
        return _join(skiff_star, partner, skiff_star.separation_arcsec)
    if iau_entries:
        iau_entry = _brightest_unresolved(iau_entries, lambda entry: entry.magnitude)
        return _join(None, iau_entry, iau_entry.separation_arcsec)
    return None


def local_stars_in_circle(
    ra_deg: float, dec_deg: float, radius_deg: float, folder: str | Path | None = None
) -> list[LocalStarAnswer]:
    """List the stars of the local catalogs inside a circle of sky.

    Parameters
    ----------
    ra_deg, dec_deg : `float`
        The center of the circle, in degrees.
    radius_deg : `float`
        The radius, in degrees.
    folder : `str` or `pathlib.Path`, optional
        The catalogs folder. Default: the app's catalogs folder.

    Returns
    -------
    answers : `list` [`LocalStarAnswer`]
        One answer per star, each Skiff star joined with its IAU entry, and
        every IAU entry no Skiff star matches. Empty when no file is on the
        disk.
    """
    radius_arcsec = radius_deg * 3600.0
    skiff = get_skiff_catalog(folder)
    iau = get_iau_star_names(folder)
    skiff_stars = skiff.cone(ra_deg, dec_deg, radius_arcsec) if skiff is not None else []
    iau_entries = iau.cone(ra_deg, dec_deg, radius_arcsec) if iau is not None else []
    answers: list[LocalStarAnswer] = []
    used: set[int] = set()
    for skiff_star in skiff_stars:
        partner = next(
            (
                (index, entry)
                for index, entry in enumerate(iau_entries)
                if index not in used and _same_star(skiff_star, entry)
            ),
            None,
        )
        if partner is not None:
            used.add(partner[0])
        answers.append(_join(skiff_star, partner[1] if partner else None, 0.0))
    answers.extend(_join(None, entry, 0.0) for index, entry in enumerate(iau_entries) if index not in used)
    return answers


def _join_sources(existing: str, added: tuple[str, ...]) -> str:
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
            sky=_catalog_sky(answer.ra_deg, answer.dec_deg, _SIMBAD_EPOCH),
            quality=CatalogMatch(separation=Angle(answer.separation_arcsec, u.arcsec), matched_via="local"),
        )
    update: dict[str, Any] = {
        "source": _join_sources(catalog.source, answer.sources),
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
