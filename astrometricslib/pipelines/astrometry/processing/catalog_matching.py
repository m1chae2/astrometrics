"""The matching steps both star identification paths share.

An astrometry run (`star_identifier`) and a stack's own star names
(`stack_identification`) both place each detected star on the sky through
the plate solution and take the nearest catalog star (SIMBAD or Gaia)
within `CATALOG_MATCH_RADIUS_ARCSEC`. Both do it with the two functions
here, so the two paths cannot drift apart. The naming of a matched star is
shared too: `catalog_star_identity.name_simbad_star` for a SIMBAD star and
`gaia_record_ids.gaia_record_id` for a Gaia star.

A very bright star needs one more step. Its core is clipped flat at the
stack's ceiling, so the star finder has no peak to center on. It can put the
detection near the edge of the flat top, too far from the catalog position to
match, or report no detection on the core at all. `bright_stars_in_cores`
finds the bright local catalog star that lies inside such a core, and gives the
middle of the core as the star's measured position. The size of the core, not a
wider match radius, decides which detection it is. A core with a bright star
and no detection is that star all the same: both paths then add one entry for
it at the middle, with no flux and no width, since neither can be measured.

A bright star can also be lost before any of this. The point-source test (see
`point_source_test`) runs before the field is solved and drops a detection
whose shape is not a star's, and the image of a very bright star often is not
(a bloomed or blended core). Once the field is solved,
`keep_bright_star_detections` puts such a detection back: a star a real one
cannot be missed, so the light there is the star's, whatever its shape. The
test's scores stay on the detection as a note.
"""

import logging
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
from astrometricslib.pipelines.astrometry.processing.point_source_test import (
    STATUS_KEPT_BRIGHT_STAR,
    PointSourceReport,
)
from astrometricslib.pipelines.shared.catalog_star_identity import CATALOG_MATCH_RADIUS_ARCSEC
from astrometricslib.pipelines.shared.local_star_names import (
    BRIGHT_STAR_SOURCE_NAME,
    HIPPARCOS_SOURCE_NAME,
    IAU_SOURCE_NAME,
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
    "ADDED_CORE_STAR",
    "CoreStar",
    "bright_stars_in_cores",
    "keep_bright_star_detections",
    "label_saturated_cores",
    "nearest_catalog_entries",
    "pixels_to_sky",
]

logger = logging.getLogger(__name__)

ADDED_CORE_STAR = "added_at_clipped_core"
"""Marks the row of a star added at a clipped core that holds no detection.
Such a row is no measurement of the finder's: it has a position only."""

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
        in that list's order (brightest first). Empty when the star finder
        reported none there.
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


# The faintest V magnitude at which a catalog star keeps a detection the
# point-source test dropped. 6.5 is the limit of the Bright Star Catalogue and
# of the naked eye. Why a real star that bright must be seen: it sends over ten
# magnitudes (10,000 times) more light than the faintest stars our stacks
# show. Why no galaxy core or nebula knot can pass for it: the brightest core
# measured, M 31's, is as bright in the star finder's small box as a star of
# about magnitude 10 (2026-12-30), some 30 times fainter.
BRIGHT_STAR_KEEP_MAGNITUDE = TunedParameter(
    name="astrometry.bright_star_keep_magnitude",
    default=6.5,
    unit="mag",
    description="A catalog star this bright or brighter keeps the detection it sits on.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 31", "M 27", "M 57"),
)

# How bright in the picture such a detection must be: among this share of the
# brightest detections. On 9 stacks checked on 2026-12-30 the detections on
# real bright stars ranked in the top 0.5 percent (1st to 48th of 2,600 to
# 36,000), so 1 percent leaves a factor of two.
BRIGHT_STAR_KEEP_BRIGHTEST_SHARE = TunedParameter(
    name="astrometry.bright_star_keep_brightest_share",
    default=0.01,
    unit="share of detections",
    description="A bright star's dropped detection is kept only among this share of the brightest.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("Albireo", "M 27", "M 57", "NGC 2024", "NGC 6888"),
)

# A picture with few detections: the share above would leave room for one or
# two stars only, and a field like M 45 holds about ten bright ones.
BRIGHT_STAR_KEEP_BRIGHTEST_COUNT = TunedParameter(
    name="astrometry.bright_star_keep_brightest_count",
    default=10,
    unit="detections",
    description="At least this many of the brightest detections count as bright enough.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    status=EvidenceStatus.DESIGN_ESTIMATE,
)

# The local catalogs that list stars only. Skiff's list of spectral types also
# holds galaxies and nebulae (NGC 224, the Andromeda Galaxy, at magnitude
# 3.4), so a name from it alone keeps nothing.
_STAR_CATALOGS = frozenset({IAU_SOURCE_NAME, HIPPARCOS_SOURCE_NAME, BRIGHT_STAR_SOURCE_NAME})


def keep_bright_star_detections(
    kept: list[dict],
    report: PointSourceReport | None,
    wcs: Any,
    width: int,
    height: int,
    folder: str | Path | None = None,
    epoch: float | None = None,
) -> tuple[list[dict], list[dict]]:
    """Put back the dropped detections that a bright catalog star sits on.

    A dropped detection comes back when a star of a star catalog
    (`_STAR_CATALOGS`) of magnitude `BRIGHT_STAR_KEEP_MAGNITUDE` or brighter
    lies within `CATALOG_MATCH_RADIUS_ARCSEC` of it, and it is one of the
    picture's brightest detections (`BRIGHT_STAR_KEEP_BRIGHTEST_SHARE`, at
    least `BRIGHT_STAR_KEEP_BRIGHTEST_COUNT`). Of the detections that bright
    within the radius, the nearest to the star is the star's own: it comes
    back when it was dropped, and nothing does when it was kept. So a kept
    companion a little farther off does not stand in for the star.

    Parameters
    ----------
    kept : `list` [`dict`]
        The detections the test kept, brightest first, with 0-based
        ``x_centroid``/``xcentroid``, ``y_centroid``/``ycentroid`` and
        ``flux``.
    report : `PointSourceReport` or `None`
        The test's report. A detection that comes back leaves its ``dropped``
        list. `None` (the test did not run) changes nothing.
    wcs : `astropy.wcs.WCS`
        The picture's plate solution.
    width, height : `int`
        The picture's size, in pixels.
    folder : `str` or `pathlib.Path`, optional
        The catalogs folder. Default: the app's catalogs folder.
    epoch : `float`, optional
        The date of the picture, as a Julian year, so that a star with a large
        proper motion is looked for where the picture shows it.

    Returns
    -------
    kept : `list` [`dict`]
        All the detections that stay, brightest first.
    returned : `list` [`dict`]
        Those that came back. Each keeps its ``point_source`` scores, with the
        status `STATUS_KEPT_BRIGHT_STAR`.
    """
    if report is None or not report.dropped:
        return kept, []
    everything = [*kept, *report.dropped]
    flux = np.nan_to_num(np.array([source.get("flux", 0.0) for source in everything], dtype=float))
    allowed = max(
        int(resolve(BRIGHT_STAR_KEEP_BRIGHTEST_COUNT).value),
        int(len(everything) * float(resolve(BRIGHT_STAR_KEEP_BRIGHTEST_SHARE).value)),
    )
    bright = flux >= np.sort(flux)[::-1][min(allowed, len(flux)) - 1]

    middle_ra, middle_dec = pixels_to_sky(wcs, [width / 2.0, 0.0], [height / 2.0, 0.0])
    middle = SkyCoord(middle_ra[0] * u.deg, middle_dec[0] * u.deg)
    reach = float(middle.separation(SkyCoord(middle_ra[1] * u.deg, middle_dec[1] * u.deg)).deg)
    limit = float(resolve(BRIGHT_STAR_KEEP_MAGNITUDE).value)
    stars = [
        answer
        for answer in local_stars_in_circle(float(middle_ra[0]), float(middle_dec[0]), reach, folder, epoch)
        if answer.magnitude is not None
        and answer.magnitude <= limit
        and _STAR_CATALOGS.intersection(answer.sources)
    ]
    candidates = np.flatnonzero(bright)
    if not stars or candidates.size == 0:
        return kept, []
    ra, dec = pixels_to_sky(
        wcs,
        [everything[n].get("x_centroid", everything[n].get("xcentroid")) for n in candidates],
        [everything[n].get("y_centroid", everything[n].get("ycentroid")) for n in candidates],
    )
    positions = SkyCoord(ra=ra * u.deg, dec=dec * u.deg)
    radius = float(resolve(CATALOG_MATCH_RADIUS_ARCSEC).value)
    back: set[int] = set()
    for star in sorted(stars, key=lambda answer: answer.magnitude):
        separation = positions.separation(SkyCoord(star.ra_deg * u.deg, star.dec_deg * u.deg)).arcsec
        within = np.flatnonzero(separation <= radius)
        if within.size == 0:
            continue
        own = int(candidates[within[np.argmin(separation[within])]])
        if own >= len(kept):
            back.add(own - len(kept))
    if not back:
        return kept, []
    returned = []
    for number in sorted(back):
        source = dict(report.dropped[number])
        source.pop("drop_reason", None)
        source["point_source"] = {**source["point_source"], "status": STATUS_KEPT_BRIGHT_STAR}
        returned.append(source)
    report.dropped[:] = [source for number, source in enumerate(report.dropped) if number not in back]
    logger.info("Kept %s extended detection(s) that a bright catalog star sits on.", len(returned))
    everything = sorted([*kept, *returned], key=lambda source: source.get("flux", 0.0), reverse=True)
    return everything, returned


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
    epoch: float | None = None,
) -> list[CoreStar]:
    """Find the bright catalog star inside each clipped core.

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
    epoch : `float`, optional
        The date of the stack, as a Julian year, so that a star with a large
        proper motion is looked for where the stack shows it. Default: J2000.

    Returns
    -------
    core_stars : `list` [`CoreStar`]
        One entry for each core that holds a bright star, with or without a
        detection on it.
    """
    if cores is None:
        return []
    members: dict[int, list[int]] = {}
    for index, (column, row) in enumerate(zip(x, y, strict=True)):
        number = _core_at(cores, column, row)
        if number:
            members.setdefault(number, []).append(index)
    boxes = ndimage.find_objects(cores)
    sizes = np.bincount(cores.ravel())
    large_enough = np.flatnonzero(sizes >= resolve(SATURATED_BLOB_MINIMUM_PIXELS).value)
    degrees_per_pixel = float(np.mean(proj_plane_pixel_scales(wcs)))
    gap = float(resolve(SATURATED_CORE_COMPARABLE_MAGNITUDE_GAP).value)
    found: list[CoreStar] = []
    # Number 0 is every pixel that is not clipped.
    for number in (int(value) for value in large_enough if value):
        box = boxes[number - 1]
        rows, columns = np.nonzero(cores[box] == number)
        rows, columns = rows + box[0].start, columns + box[1].start
        center_x, center_y = float(columns.mean()), float(rows.mean())
        reach_px = float(np.hypot(columns - center_x, rows - center_y).max()) + 1.0
        ra, dec = pixels_to_sky(wcs, center_x, center_y)
        stars = [
            answer
            for answer in local_stars_in_circle(
                float(ra[0]), float(dec[0]), reach_px * degrees_per_pixel, folder, epoch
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
                members=tuple(members.get(number, ())),
                x=center_x,
                y=center_y,
                answer=replace(brightest, separation_arcsec=separation),
            )
        )
    return found
