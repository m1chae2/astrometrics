"""Turn Siril's star list of an image into its star width and roundness.

This is the one measurement of how wide and how round the stars of a raw frame
or a finished stack are. Siril finds the stars and measures each one
(`siril.stacking.star_lists`). This module takes the middle star:

- The width is the median, over the 400 brightest unsaturated stars, of each
  star's width (the geometric mean of its long and short axis).
- The elongation is the median, over the same stars, of the long axis divided
  by the short one. The stars that Siril calls exactly round are left out: on
  some trailed frames Siril gives up on the shape and writes two equal widths.
- The direction of the stretch, how well the stars agree on it, and the widths
  at the center and in the corners come from the same stars.

A middle star is used, and not the average Siril stores when it lines frames
up, because a few big blobs of a nebula pull the average far off (M 42: 20.6
pixels on average, about 6 for the middle star).
"""

import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from astrometricslib._internal.drivers.siril.stacking.star_lists import (
    IMAGES_PER_SIRIL_RUN,
    ListedStar,
    StarList,
    measure_star_lists,
)
from astrometricslib.foundation.config import get_configuration
from astrometricslib.foundation.errors import ProcessingError
from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.shared.quality.frame_statistics import (
    BOOTSTRAP_RESAMPLE_COUNT,
    BOOTSTRAP_SEED,
    bootstrap_median_error,
)
from astrometricslib.pipelines.shared.quality.metrics import (
    REGION_CENTER,
    REGION_XHIGH_YHIGH,
    REGION_XHIGH_YLOW,
    REGION_XLOW_YHIGH,
    REGION_XLOW_YLOW,
)

logger = logging.getLogger(__name__)

__all__ = [
    "FIELD_REGION_NAMES",
    "IMAGES_PER_SIRIL_RUN",
    "STAR_LIST_FAILED_REASON_PREFIX",
    "RegionWidth",
    "StarShapes",
    "measure_field_region_widths",
    "measure_star_shapes",
    "summarize_star_list",
]

STAR_LIST_FAILED_REASON_PREFIX = "Siril did not run"
"""What the reason starts with when Siril itself failed, not the image. The
frame measurement tests for it, so such a frame is measured again next time."""

STAR_SHAPE_STAR_COUNT = TunedParameter(
    name="shared.star_shape_star_count",
    default=400,
    unit="stars",
    description="How many of the brightest unsaturated stars give an image's star width and roundness.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="AST-17",
    status=EvidenceStatus.MEASURED,
    measured_on=("519 frames of the library", "50 stacks"),
)
"""How many stars the medians are taken over.

Compared with 100, 200 and 1,000 stars on 519 library frames. Faint stars read
wide on a noisy frame, and the brightest hundred of a nebula hold many blobs.
"""

# The fewest stars that give a median and a bootstrap uncertainty worth
# storing. With fewer, a resample has too few distinct medians to say anything.
STAR_SHAPE_MINIMUM_STAR_COUNT = TunedParameter(
    name="shared.star_shape_minimum_star_count",
    default=5,
    unit="stars",
    description="Fewest stars of Siril's list that give a median width and a bootstrap uncertainty.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="AST-17",
)

# The star-width regions of the field. The field is cut into 14 x 14 cells. The
# center region is the middle 4 x 4 cells and each corner region is the 4 x 4
# cells at that corner, so the five regions have the same area (16 of 196
# cells, 8 percent of the frame each) and hold about the same number of stars:
# about 30 of the 400 in an even field. In every name below, x is the column
# and y is the array row, with row 0 first (see `metrics.REGION_XLOW_YLOW`).
FIELD_GRID_CELLS_PER_SIDE = TunedParameter(
    name="shared.field_grid_cells_per_side",
    default=14,
    unit="cells",
    description="Number of cells per side in the grid used to map star width across the field.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="AST-18",
)

FIELD_REGION_CELLS_PER_SIDE = TunedParameter(
    name="shared.field_region_cells_per_side",
    default=4,
    unit="cells",
    description="Number of cells per side in each region of the field grid.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.PUBLISHED_CONSTANT,
    register_entry="AST-18",
)

# The names of the five regions, in the order the metrics are emitted. A corner
# is named by whether it lies at the low or the high end of the x axis (the
# columns) and of the y axis (the rows), counted from the first pixel, so the
# name does not depend on how a viewer flips the image.
FIELD_REGION_NAMES = (
    REGION_CENTER,
    REGION_XLOW_YLOW,
    REGION_XHIGH_YLOW,
    REGION_XLOW_YHIGH,
    REGION_XHIGH_YHIGH,
)


@dataclass(frozen=True)
class StarShapes:
    """How wide, how round and how stretched the stars of one image are.

    Attributes
    ----------
    width_px : `float` or `None`
        The middle star's full width at half maximum, in pixels. `None` when
        it could not be measured.
    width_px_uncertainty : `float` or `None`
        The bootstrap standard error of `width_px`.
    elongation : `float` or `None`
        The middle star's long axis divided by its short axis (1 is round).
    elongation_uncertainty : `float` or `None`
        The bootstrap standard error of `elongation`.
    angle_deg : `float` or `None`
        The direction of the stretch, from the x axis toward the y axis of the
        array, from 0 up to but not including 180.
    angle_uncertainty_deg : `float` or `None`
        The bootstrap standard deviation of `angle_deg`.
    angle_coherence : `float` or `None`
        How well the stars agree on the direction, from 0 to 1.
    star_count : `int`
        The stars behind the width.
    stretched_star_count : `int`
        The stars behind the elongation and the direction: those of
        `star_count` that Siril did not call exactly round.
    listed_star_count : `int`
        All the stars of Siril's list, the saturated ones included.
    saturated_star_count : `int`
        Those of `listed_star_count` that are clipped.
    reason : `str`
        Why values are missing, or an empty string.
    stars : `tuple` [`ListedStar`, ...]
        The stars behind the width.
    shape_px : `tuple` [`int`, `int`] or `None`
        The image's rows and columns.
    """

    width_px: float | None = None
    width_px_uncertainty: float | None = None
    elongation: float | None = None
    elongation_uncertainty: float | None = None
    angle_deg: float | None = None
    angle_uncertainty_deg: float | None = None
    angle_coherence: float | None = None
    star_count: int = 0
    stretched_star_count: int = 0
    listed_star_count: int = 0
    saturated_star_count: int = 0
    reason: str = ""
    stars: tuple[ListedStar, ...] = ()
    shape_px: tuple[int, int] | None = None

    @property
    def siril_failed(self) -> bool:
        """Whether Siril could not be run at all, so a later try may work."""
        return self.reason.startswith(STAR_LIST_FAILED_REASON_PREFIX)

    def describe(self) -> str:
        """Say how many stars the values rest on.

        Returns
        -------
        text : `str`
            For example ``"400 stars of the 1000 Siril listed"``.
        """
        return f"{self.star_count} stars of the {self.listed_star_count} Siril listed"


def measure_star_shapes(paths: Sequence[str], *, wait_for_slot: bool = True) -> dict[str, StarShapes]:
    """Measure the stars of images with Siril, many in each Siril run.

    Parameters
    ----------
    paths : `Sequence` [`str`]
        The FITS files: raw frames or stacks. They are only read.
    wait_for_slot : `bool`, optional
        Whether to wait while another Siril runs. `False` is for one image that
        a person waits for.

    Returns
    -------
    shapes : `dict` [`str`, `StarShapes`]
        One entry for each path. An image that could not be measured has no
        values and a reason. When Siril itself fails, every image not yet
        measured says so (`StarShapes.siril_failed`).
    """
    unique_paths = list(dict.fromkeys(paths))
    shapes: dict[str, StarShapes] = {}
    if not unique_paths:
        return shapes
    try:
        lists = measure_star_lists(
            unique_paths, get_configuration().get_siril_executable(), wait_for_slot=wait_for_slot
        )
        for path, star_list in zip(unique_paths, lists, strict=True):
            shapes[path] = summarize_star_list(star_list)
    except ProcessingError as error:
        logger.warning("The stars of %d image(s) were not measured: %s", len(unique_paths), error)
        failed = StarShapes(reason=f"{STAR_LIST_FAILED_REASON_PREFIX}: {error}")
        for path in unique_paths:
            shapes.setdefault(path, failed)
    return shapes


def summarize_star_list(star_list: StarList | None) -> StarShapes:
    """Take the middle star of Siril's list.

    Parameters
    ----------
    star_list : `StarList` or `None`
        The list, or `None` for an image Siril could not open.

    Returns
    -------
    shapes : `StarShapes`
        The medians with their bootstrap errors, or a reason.
    """
    if star_list is None:
        return StarShapes(reason="Siril could not open the image")
    minimum_star_count = resolve(STAR_SHAPE_MINIMUM_STAR_COUNT).value
    unsaturated = sorted(
        (star for star in star_list.stars if not star.is_saturated), key=lambda star: star.peak, reverse=True
    )
    saturated_count = len(star_list.stars) - len(unsaturated)
    stars = tuple(unsaturated[: resolve(STAR_SHAPE_STAR_COUNT).value])
    if len(stars) < minimum_star_count:
        return StarShapes(
            star_count=len(stars),
            listed_star_count=len(star_list.stars),
            saturated_star_count=saturated_count,
            reason=(
                f"Siril found {len(star_list.stars)} stars, {len(stars)} of them not saturated; at least "
                f"{minimum_star_count} are needed"
            ),
            shape_px=star_list.shape_px,
        )
    generator = np.random.default_rng(BOOTSTRAP_SEED)
    widths = np.array([_star_width_px(star) for star in stars])
    # Two equal widths mean Siril gave up on the shape, not a round star.
    stretched = [star for star in stars if star.width_major_px > star.width_minor_px]
    elongation = elongation_error = angle = angle_error = coherence = None
    reason = ""
    if len(stretched) < minimum_star_count:
        reason = (
            f"Siril calls all but {len(stretched)} of the {len(stars)} stars exactly round, so their shape "
            "is not known"
        )
    else:
        elongations = np.array([star.width_major_px / star.width_minor_px for star in stretched])
        elongation = float(np.median(elongations))
        elongation_error = bootstrap_median_error(elongations, generator)
        first, second = _stretch_components(stretched)
        angle, coherence = _mean_ellipticity_angle(first, second)
        angle_error = _bootstrap_angle_error_deg(first, second, generator)
    return StarShapes(
        width_px=float(np.median(widths)),
        width_px_uncertainty=bootstrap_median_error(widths, generator),
        elongation=elongation,
        elongation_uncertainty=elongation_error,
        angle_deg=angle,
        angle_uncertainty_deg=angle_error,
        angle_coherence=coherence,
        star_count=len(stars),
        stretched_star_count=len(stretched),
        listed_star_count=len(star_list.stars),
        saturated_star_count=saturated_count,
        reason=reason,
        stars=stars,
        shape_px=star_list.shape_px,
    )


def _star_width_px(star: ListedStar) -> float:
    """Give one star's width: the geometric mean of its two axes.

    Returns
    -------
    width_px : `float`
        The full width at half maximum of a round star that covers as much sky.
    """
    return math.sqrt(star.width_major_px * star.width_minor_px)


def _stretch_components(stars: Sequence[ListedStar]) -> tuple[np.ndarray, np.ndarray]:
    """Write each star's stretch as a vector that can be averaged.

    An angle and the same angle plus 180 degrees are one direction, so angles
    themselves cannot be averaged. The vector has the length
    ``(a**2 - b**2) / (a**2 + b**2)`` for long and short axes ``a`` and ``b``
    and points along twice the angle.

    Parameters
    ----------
    stars : `Sequence` [`ListedStar`]
        The stars.

    Returns
    -------
    first, second : `numpy.ndarray`
        The vectors' two components.
    """
    major = np.array([star.width_major_px for star in stars])
    minor = np.array([star.width_minor_px for star in stars])
    doubled_angle = 2.0 * np.radians([star.angle_deg for star in stars])
    length = (major**2 - minor**2) / (major**2 + minor**2)
    return length * np.cos(doubled_angle), length * np.sin(doubled_angle)


def _mean_ellipticity_angle(
    first_components: np.ndarray, second_components: np.ndarray
) -> tuple[float, float]:
    """Find the direction the stars are stretched in, from their ellipticities.

    Averaging the ellipticity components (not the stars' angles) lets a
    stretched star count for more than a round one. A round star's angle is
    set by noise, so averaging angles with equal weight would let the round
    stars of a mostly round field wash out, or bias, the direction of the few
    stretched ones.

    Parameters
    ----------
    first_components : `numpy.ndarray`
        The part along the x axis of each star's stretch (see
        `_stretch_components`).
    second_components : `numpy.ndarray`
        The part along the diagonal of each star's stretch.

    Returns
    -------
    angle_deg : `float`
        The direction of the long axis, from 0 up to but not including 180
        degrees, measured from the x axis toward the y axis.
    coherence : `float`
        The length of the mean ellipticity vector divided by the mean length
        of the stars' own ellipticity vectors, from 0 to 1. It is 0 when the
        stars' stretches cancel and 1 when they all point the same way. A
        field of stars that are all exactly round gives 0.
    """
    mean_first = float(np.mean(first_components))
    mean_second = float(np.mean(second_components))
    angle_deg = (math.degrees(math.atan2(mean_second, mean_first)) / 2.0) % 180.0
    mean_length = float(np.mean(np.hypot(first_components, second_components)))
    coherence = math.hypot(mean_first, mean_second) / mean_length if mean_length > 0.0 else 0.0
    return angle_deg, coherence


def _bootstrap_angle_error_deg(
    first_components: np.ndarray, second_components: np.ndarray, generator: np.random.Generator
) -> float:
    """Estimate the error of the stretch direction by resampling the stars.

    Parameters
    ----------
    first_components : `numpy.ndarray`
        The part along the x axis of each star's stretch (see
        `_stretch_components`).
    second_components : `numpy.ndarray`
        The part along the diagonal of each star's stretch.
    generator : `numpy.random.Generator`
        The seeded random generator.

    Returns
    -------
    error_deg : `float`
        The spread of the resampled directions about their own circular mean,
        in degrees (each difference wrapped into -90 to +90 degrees).
    """
    draws = generator.integers(
        0, first_components.size, size=(BOOTSTRAP_RESAMPLE_COUNT, first_components.size)
    )
    resampled_first = first_components[draws].mean(axis=1)
    resampled_second = second_components[draws].mean(axis=1)
    angles_deg = np.degrees(np.arctan2(resampled_second, resampled_first)) / 2.0
    center = (
        np.degrees(
            np.arctan2(
                np.sin(np.radians(2.0 * angles_deg)).mean(), np.cos(np.radians(2.0 * angles_deg)).mean()
            )
        )
        / 2.0
    )
    wrapped = (angles_deg - center + 90.0) % 180.0 - 90.0
    return float(np.std(wrapped))


@dataclass(frozen=True)
class RegionWidth:
    """The median star width in one region of the field.

    Attributes
    ----------
    region : `str`
        One of `FIELD_REGION_NAMES`.
    star_count : `int`
        How many of the image's stars lie in the region.
    width_px : `float` or `None`
        Their median width in pixels, or `None` when the region holds fewer
        than `STAR_SHAPE_MINIMUM_STAR_COUNT` stars.
    width_px_uncertainty : `float` or `None`
        The bootstrap standard error of that median.
    """

    region: str
    star_count: int
    width_px: float | None = None
    width_px_uncertainty: float | None = None


def _field_region_of(column_cell: int, row_cell: int) -> str | None:
    """Name the region a grid cell belongs to.

    Parameters
    ----------
    column_cell, row_cell : `int`
        The cell's index along x and along y, from 0 to
        `FIELD_GRID_CELLS_PER_SIDE` - 1.

    Returns
    -------
    region : `str` or `None`
        One of `FIELD_REGION_NAMES`, or `None` for a cell outside all five
        regions.
    """
    side = resolve(FIELD_GRID_CELLS_PER_SIDE).value
    block = resolve(FIELD_REGION_CELLS_PER_SIDE).value
    middle_start = (side - block) // 2

    def band(cell: int) -> str | None:
        """Name the part of the grid axis that a cell index falls in.

        Returns
        -------
        band : `str` or `None`
            ``"low"``, ``"middle"``, ``"high"`` or `None`.
        """
        if cell < block:
            return "low"
        if cell >= side - block:
            return "high"
        if middle_start <= cell < middle_start + block:
            return "middle"
        return None

    column_band, row_band = band(column_cell), band(row_cell)
    if column_band == "middle" and row_band == "middle":
        return REGION_CENTER
    corner_by_bands = {
        ("low", "low"): REGION_XLOW_YLOW,
        ("high", "low"): REGION_XHIGH_YLOW,
        ("low", "high"): REGION_XLOW_YHIGH,
        ("high", "high"): REGION_XHIGH_YHIGH,
    }
    return corner_by_bands.get((column_band, row_band))


def measure_field_region_widths(shapes: StarShapes) -> list[RegionWidth]:
    """Give the median star width of the center and of each corner.

    The stars are those the image's width already rests on. Each is put in one
    of the five equal regions described at `FIELD_REGION_NAMES`; a star between
    the regions is left out.

    Parameters
    ----------
    shapes : `StarShapes`
        The image's stars.

    Returns
    -------
    regions : `list` of `RegionWidth`
        One entry for each region, in `FIELD_REGION_NAMES` order. The width and
        its error are `None` for a region with too few stars; the count is
        always given.
    """
    members: dict[str, list[float]] = {name: [] for name in FIELD_REGION_NAMES}
    side = resolve(FIELD_GRID_CELLS_PER_SIDE).value
    rows, columns = shapes.shape_px or (1, 1)
    for star in shapes.stars:
        column_cell = min(side - 1, max(0, int(star.x_px / columns * side)))
        row_cell = min(side - 1, max(0, int(star.y_px / rows * side)))
        region = _field_region_of(column_cell, row_cell)
        if region is not None:
            members[region].append(_star_width_px(star))
    regions = []
    minimum_star_count = resolve(STAR_SHAPE_MINIMUM_STAR_COUNT).value
    for name in FIELD_REGION_NAMES:
        widths = np.array(members[name])
        if len(widths) < minimum_star_count:
            regions.append(RegionWidth(name, len(widths)))
            continue
        generator = np.random.default_rng(BOOTSTRAP_SEED)
        regions.append(
            RegionWidth(
                name, len(widths), float(np.median(widths)), bootstrap_median_error(widths, generator)
            )
        )
    return regions
