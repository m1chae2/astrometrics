"""Turns a stack's identification into reference stars to name stars by.

Astrometry names every star of a stack and saves the result next to the stack
(`StackIdentification`, see `read_stack_identification`). A pipeline that
needs the stars of that stack as `StellarObject` records (spectroscopy names
the zero orders of a spectral stack with them) builds them here, so there is
one reader of the identification and one rule for what a reference star is.
A change to that rule is made once, in this file.

A reference star is a star of the identification that has a library id, a
detection ("matched") or not ("catalog_only"). The catalog-only stars matter:
the brightest stars of a field saturate the stack, so the star finder does not
detect them, and they are listed only as catalog stars. Each reference star
takes the id the library saves its record under (``library_id``), so a result
attaches to the record that photometry measures. Its position is the one of the
identification, which is moved to the date of the stack. Its pixel position is
kept in 0-based pixels, as `star_data` keeps them, from the identification's
1-based pixels.

The functions:

* `reference_stars_from_identification` builds the stars. A caller may give a
  faint limit (a Gaia G magnitude), and a position whose star is always kept,
  such as the target's own star.
* `remove_repeated_stars` removes a star that is listed twice, whatever the
  second listing's id: the first star in the list wins.
"""

import math
from collections.abc import Sequence

import numpy as np
from astropy import units as astropy_units
from astropy.coordinates import SkyCoord, search_around_sky

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.stack_identification import NamedDetection, StackIdentification
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.pipelines.shared.catalog_star_identity import (
    SAME_STAR_TOLERANCE_WITHOUT_GAIA_NUMBER_ARCSEC,
    gaia_dr3_source_id_of,
)

__all__ = ["reference_stars_from_identification", "remove_repeated_stars"]

# The kinds of identification stars that can be reference stars. An
# "unmatched" detection has no catalog star and so no name.
_REFERENCE_KINDS = ("matched", "catalog_only")

_ARCSEC_PER_DEGREE = 3600.0


def reference_stars_from_identification(
    identification: StackIdentification,
    *,
    faint_limit_g: float | None = None,
    always_keep_near: tuple[float, float, float] | None = None,
) -> list[StellarObject]:
    """Make the reference stars of a stack from its identification.

    Parameters
    ----------
    identification : `StackIdentification`
        The stack's saved identification (see `read_stack_identification`).
        Its detected ("matched") stars and its catalog-only stars are used.
    faint_limit_g : `float`, optional
        Stars fainter than this Gaia G magnitude are left out. A star with no
        Gaia magnitude is kept: the brightest stars are missing from Gaia, and
        they are the ones a reference list must not lose. Left out, no star is
        left out for its brightness.
    always_keep_near : `tuple` [`float`, `float`, `float`], optional
        ``(ra_deg, dec_deg, radius_arcsec)``. The one star nearest this
        position, within the radius, is kept even when it is fainter than
        `faint_limit_g`. This is the target's own star.

    Returns
    -------
    stars : `list` [`StellarObject`]
        The reference stars, brightest first (a star with no Gaia magnitude
        comes last, as the placement step reads it), each library id once and
        each Gaia source once. Each has the library id as its `id`, the
        identification's name and aliases, its sky position, its Gaia G
        magnitude as `magnitude`, its Gaia number, `is_catalog_identified`
        set, and its 0-based pixel position in `star_data` (`xcentroid` and
        `ycentroid`).
    """
    candidates = [star for star in identification.stars if star.kind in _REFERENCE_KINDS and star.library_id]
    kept = [
        star
        for star in candidates
        if faint_limit_g is None or star.g_mag is None or float(star.g_mag) <= faint_limit_g
    ]
    nearest = _nearest_star(candidates, always_keep_near)
    if nearest is not None and not any(star is nearest for star in kept):
        kept.append(nearest)
    kept.sort(key=lambda star: math.inf if star.g_mag is None else float(star.g_mag))
    stars = [_stellar_object(star) for star in kept]
    stars, _removed = remove_repeated_stars(stars)
    return stars


def _nearest_star(
    stars: Sequence[NamedDetection], position: tuple[float, float, float] | None
) -> NamedDetection | None:
    """Find the star nearest a position, within a radius.

    Parameters
    ----------
    stars : `Sequence` [`NamedDetection`]
        The stars to search.
    position : `tuple` [`float`, `float`, `float`] or `None`
        ``(ra_deg, dec_deg, radius_arcsec)``.

    Returns
    -------
    star : `NamedDetection` or `None`
        The nearest star within the radius, or `None` when there is none or
        no position was given.
    """
    if position is None or not stars:
        return None
    center = SkyCoord(ra=position[0] * astropy_units.deg, dec=position[1] * astropy_units.deg)
    coordinates = SkyCoord(
        ra=[star.ra_deg for star in stars] * astropy_units.deg,
        dec=[star.dec_deg for star in stars] * astropy_units.deg,
    )
    separations = center.separation(coordinates).arcsec
    index = int(np.argmin(separations))
    return stars[index] if float(separations[index]) <= position[2] else None


def _stellar_object(star: NamedDetection) -> StellarObject:
    """Make one reference star from an identification star.

    Parameters
    ----------
    star : `NamedDetection`
        A star with a library id.

    Returns
    -------
    reference : `StellarObject`
        The reference star (see `reference_stars_from_identification`).
    """
    fields: dict[str, object] = {
        "id": str(star.library_id),
        "name": star.name,
        "aliases": list(star.aliases),
        "right_ascension": float(star.ra_deg),
        "declination": float(star.dec_deg),
        "is_catalog_identified": True,
        "star_data": {"xcentroid": float(star.x) - 1.0, "ycentroid": float(star.y) - 1.0},
    }
    if star.gaia_source_id:
        fields["gaia_dr3_source_id"] = int(star.gaia_source_id)
    if star.g_mag is not None and math.isfinite(float(star.g_mag)):
        fields["magnitude"] = float(star.g_mag)
    return StellarObject(**fields)


def remove_repeated_stars(stars: Sequence[StellarObject]) -> tuple[list[StellarObject], int]:
    """Remove the stars that an earlier star of the list already stands for.

    A star is a repeat of an earlier one when it has the same id, the same
    Gaia DR3 number, or lies within
    `SAME_STAR_TOLERANCE_WITHOUT_GAIA_NUMBER_ARCSEC` of it with no Gaia
    number on at least one of the two. Two different Gaia numbers are never
    one star, however close (a close double star has two). This is the rule of
    `star_recording`'s reconcile step, applied to a reference list before it
    is used.

    Parameters
    ----------
    stars : `Sequence` [`StellarObject`]
        The stars, in the order of preference: the first of two repeats stays.

    Returns
    -------
    kept : `list` [`StellarObject`]
        The stars that are not a repeat, in their order.
    removed_count : `int`
        How many stars were removed.
    """
    numbers = [gaia_dr3_source_id_of(star) for star in stars]
    removed = np.zeros(len(stars), dtype=bool)
    first_by_id: dict[str, int] = {}
    first_by_number: dict[int, int] = {}
    for index, star in enumerate(stars):
        number = numbers[index]
        if star.id in first_by_id or (number is not None and number in first_by_number):
            removed[index] = True
            continue
        first_by_id[star.id] = index
        if number is not None:
            first_by_number[number] = index
    positioned = [
        index
        for index, star in enumerate(stars)
        if not removed[index] and star.right_ascension is not None and star.declination is not None
    ]
    if len(positioned) > 1:
        coordinates = SkyCoord(
            ra=[float(stars[index].right_ascension) for index in positioned] * astropy_units.deg,
            dec=[float(stars[index].declination) for index in positioned] * astropy_units.deg,
        )
        tolerance = float(resolve(SAME_STAR_TOLERANCE_WITHOUT_GAIA_NUMBER_ARCSEC).value)
        first, second, _separation, _ = search_around_sky(
            coordinates, coordinates, tolerance * astropy_units.arcsec
        )
        for earlier, later in sorted(zip(first.tolist(), second.tolist(), strict=True)):
            if earlier >= later or removed[positioned[earlier]]:
                continue
            number_earlier, number_later = numbers[positioned[earlier]], numbers[positioned[later]]
            if number_earlier is not None and number_later is not None:
                continue
            removed[positioned[later]] = True
    kept = [star for index, star in enumerate(stars) if not removed[index]]
    return kept, int(removed.sum())
