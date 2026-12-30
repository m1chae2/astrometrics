"""The matching steps both star identification paths share.

An astrometry run (`star_identifier`) and a stack's own star names
(`stack_identification`) both place each detected star on the sky through
the plate solution and take the nearest catalog star (SIMBAD or Gaia)
within `CATALOG_MATCH_RADIUS_ARCSEC`. Both do it with the two functions
here, so the two paths cannot drift apart. The naming of a matched star is
shared too: `catalog_star_identity.name_simbad_star` for a SIMBAD star and
`gaia_record_ids.gaia_record_id` for a Gaia star.

A very bright star needs one more step. Its core is clipped flat at the
stack's ceiling, so the star finder has no peak to center on and can put the
detection near the edge of the flat top, too far from the catalog position to
match. `bright_stars_in_cores` finds the bright local catalog star that lies
inside such a core, and gives the middle of the core as the star's measured
position. The size of the core, not a wider match radius, decides which
detection it is.
"""

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.wcs.utils import proj_plane_pixel_scales
from scipy import ndimage

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.shared.local_star_names import (
    UNRESOLVED_COMPANION_RADIUS_ARCSEC,
    LocalStarAnswer,
    local_stars_in_circle,
)
from astrometricslib.pipelines.shared.quality.saturation import (
    SATURATED_BLOB_MINIMUM_PIXELS,
    SATURATION_MASK_FRACTION_OF_CEILING,
    find_saturation_plateau_ceiling,
)

__all__ = [
    "CoreStar",
    "bright_stars_in_cores",
    "label_saturated_cores",
    "nearest_catalog_entries",
    "pixels_to_sky",
]

# Two catalog stars inside one clipped core are comparable, and the core is
# then given to neither, when their magnitudes differ by less than this. A
# difference of 2.5 magnitudes is a factor of ten in light. A chosen limit
# that no data has tested: on the nine bright-star stacks checked on
# 2026-12-30, no core held two catalog stars.
SATURATED_CORE_COMPARABLE_MAGNITUDE_GAP = TunedParameter(
    name="astrometry.saturated_core_comparable_magnitude_gap",
    default=2.5,
    unit="mag",
    description="Catalog stars in one clipped core are comparable when their magnitudes differ by less.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    status=EvidenceStatus.DESIGN_ESTIMATE,
    measured_on=(),
)


@dataclass(frozen=True)
class CoreStar:
    """The bright catalog star inside one clipped star core.

    Attributes
    ----------
    members : `tuple` [`int`]
        The detections that lie on the core, as positions in the list given,
        in that list's order (brightest first).
    x, y : `float`
        The middle of the core, 0-based. It is the star's measured position.
    answer : `LocalStarAnswer`
        What the local catalogs say about the star. Its
        ``separation_arcsec`` is the distance from the core's middle.
    """

    members: tuple[int, ...]
    x: float
    y: float
    answer: LocalStarAnswer


def pixels_to_sky(wcs: Any, x: Any, y: Any) -> tuple[np.ndarray, np.ndarray]:
    """Place pixel positions on the sky through a plate solution.

    The full solution is used, including any distortion terms (the SIP
    polynomial a plate solver adds for a wide field), so stars near the
    corners land where the catalog has them.

    Parameters
    ----------
    wcs : `astropy.wcs.WCS`
        The plate solution.
    x, y : `float` or array-like
        Columns and rows, 0-based (the center of the first pixel is 0, 0).

    Returns
    -------
    ra, dec : `numpy.ndarray`
        Right ascension and declination in degrees, one per position.
    """
    ra, dec = wcs.all_pix2world(np.asarray(x, dtype=float), np.asarray(y, dtype=float), 0)
    return np.atleast_1d(np.asarray(ra, dtype=float)), np.atleast_1d(np.asarray(dec, dtype=float))


def nearest_catalog_entries(coords: SkyCoord, catalog: SkyCoord | None) -> tuple[np.ndarray, np.ndarray]:
    """Find each position's nearest catalog star and its distance.

    Parameters
    ----------
    coords : `SkyCoord`
        The positions (one or more).
    catalog : `SkyCoord` or `None`
        The catalog stars.

    Returns
    -------
    index : `numpy.ndarray` [`int`]
        The catalog index of each position's nearest star (0 when the
        catalog is empty).
    separation_arcsec : `numpy.ndarray` [`float`]
        The distance to it in arcseconds; infinite when the catalog is empty
        or missing, so no match radius accepts it.
    """
    count = 1 if coords.isscalar else len(coords)
    if catalog is None or catalog.isscalar or len(catalog) == 0 or count == 0:
        return np.zeros(count, dtype=int), np.full(count, np.inf)
    index, separation, _ = coords.match_to_catalog_sky(catalog)
    return np.atleast_1d(np.asarray(index, dtype=int)), np.atleast_1d(
        np.asarray(separation.arcsec, dtype=float)
    )


def label_saturated_cores(image: np.ndarray) -> np.ndarray | None:
    """Label each connected group of clipped pixels of a stack.

    Clipped means the level the point-source test also calls saturated:
    `SATURATION_MASK_FRACTION_OF_CEILING` of the stack's plateau ceiling.

    Parameters
    ----------
    image : `numpy.ndarray`
        A stacked image, two-dimensional.

    Returns
    -------
    cores : `numpy.ndarray` [`int`] or `None`
        The core number of each pixel (0 for a pixel that is not clipped), or
        `None` when the stack has no saturation plateau.
    """
    ceiling = find_saturation_plateau_ceiling(image)
    if ceiling is None:
        return None
    level = ceiling * float(resolve(SATURATION_MASK_FRACTION_OF_CEILING).value)
    cores, _count = ndimage.label(np.asarray(image) >= level)
    return cores


def _core_at(cores: np.ndarray, x: Any, y: Any) -> int:
    """Give the number of the core under a pixel position.

    Parameters
    ----------
    cores : `numpy.ndarray` [`int`]
        The numbered cores.
    x, y : `float`
        The 0-based column and row.

    Returns
    -------
    number : `int`
        The core number, or 0 for a position off every core or off the image.
    """
    if not (np.isfinite(x) and np.isfinite(y)):
        return 0
    column, row = round(float(x)), round(float(y))
    if not (0 <= row < cores.shape[0] and 0 <= column < cores.shape[1]):
        return 0
    return int(cores[row, column])


def bright_stars_in_cores(
    cores: np.ndarray | None,
    x: Any,
    y: Any,
    wcs: Any,
    folder: str | Path | None = None,
) -> list[CoreStar]:
    """Find the bright catalog star inside each clipped core with a detection.

    A star belongs to a core when the pixel it should fall on is one of the
    core's pixels. The brightest local catalog star of the core is the core's
    star. A second star of comparable brightness
    (`SATURATED_CORE_COMPARABLE_MAGNITUDE_GAP`) that can be told apart from it
    (`UNRESOLVED_COMPANION_RADIUS_ARCSEC`) leaves the core to the ordinary
    nearest-star match. A much fainter star is ignored.

    Parameters
    ----------
    cores : `numpy.ndarray` [`int`] or `None`
        The stack's numbered cores (see `label_saturated_cores`).
    x, y : array-like
        The 0-based positions of the detections, brightest first.
    wcs : `astropy.wcs.WCS`
        The stack's plate solution.
    folder : `str` or `pathlib.Path`, optional
        The catalogs folder. Default: the app's catalogs folder.

    Returns
    -------
    core_stars : `list` [`CoreStar`]
        One entry for each core that holds a detection and a bright star.
    """
    if cores is None:
        return []
    members: dict[int, list[int]] = {}
    for index, (column, row) in enumerate(zip(x, y, strict=True)):
        number = _core_at(cores, column, row)
        if number:
            members.setdefault(number, []).append(index)
    if not members:
        return []
    boxes = ndimage.find_objects(cores)
    degrees_per_pixel = float(np.mean(proj_plane_pixel_scales(wcs)))
    gap = float(resolve(SATURATED_CORE_COMPARABLE_MAGNITUDE_GAP).value)
    found: list[CoreStar] = []
    for number, inside_core in members.items():
        box = boxes[number - 1]
        rows, columns = np.nonzero(cores[box] == number)
        if rows.size < resolve(SATURATED_BLOB_MINIMUM_PIXELS).value:
            continue
        rows, columns = rows + box[0].start, columns + box[1].start
        center_x, center_y = float(columns.mean()), float(rows.mean())
        reach_px = float(np.hypot(columns - center_x, rows - center_y).max()) + 1.0
        ra, dec = pixels_to_sky(wcs, center_x, center_y)
        stars = [
            answer
            for answer in local_stars_in_circle(
                float(ra[0]), float(dec[0]), reach_px * degrees_per_pixel, folder
            )
            if answer.magnitude is not None
            and _core_at(cores, *wcs.all_world2pix(answer.ra_deg, answer.dec_deg, 0, quiet=True)) == number
        ]
        if not stars:
            continue
        brightest = min(stars, key=lambda answer: answer.magnitude)
        position = SkyCoord(brightest.ra_deg * u.deg, brightest.dec_deg * u.deg)
        close = float(resolve(UNRESOLVED_COMPANION_RADIUS_ARCSEC).value)
        if any(
            other is not brightest
            and other.magnitude - brightest.magnitude < gap
            and position.separation(SkyCoord(other.ra_deg * u.deg, other.dec_deg * u.deg)).arcsec > close
            for other in stars
        ):
            continue
        separation = float(position.separation(SkyCoord(ra[0] * u.deg, dec[0] * u.deg)).arcsec)
        found.append(
            CoreStar(
                members=tuple(inside_core),
                x=center_x,
                y=center_y,
                answer=replace(brightest, separation_arcsec=separation),
            )
        )
    return found
