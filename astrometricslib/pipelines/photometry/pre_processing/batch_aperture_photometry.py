"""Measure every star of one frame at once, on the CPU.

`frame_photometry.measure_aperture_photometry` and `refine_star_centroid`
measure one star at a time. A run measures tens of thousands of stars in each
frame, and a Python loop over them takes minutes per frame.
`measure_frame_batch` gives the same numbers for all the stars of a frame in
a few seconds, by working on whole arrays of stars, one chunk of stars at a
time.

The result is the same as the loop's, not an approximation of it. Each step
follows the loop's rule exactly:

* The centroid is refined in a small box, three times over, as in
  `refine_star_centroid`.
* The aperture sum weighs each pixel by the area of it that lies inside the
  circle (the "exact" method of `photutils`). `sep.sum_circle` makes the same
  weights, but its sums differ from the loop's by about 2e-9 of the sum, up
  to 1e-8 (measured on a noise frame), which is more than the 1e-10 this file
  keeps. This file computes the weights in 64-bit arithmetic with the closed
  form for the overlap of a square and a circle, and it agrees with the loop
  to better than 1e-12.
* The peak and the saturation count use the pixels whose centers lie inside
  the circle, and the sky ring is the pixels whose centers lie in the ring.
* The sky level is the clipped median of the ring after the pixels that a
  bright neighbor lights are left out, and it is checked against
  `clipped_median_and_sigma`, with the same minimum pixel count.
  `photutils.aperture.ApertureStats` is not used for it: it cannot leave out
  a different set of ring pixels for each star (the neighbor mask), and it
  clips with astropy's routine, not the library's one clipping loop, so its
  sky would differ from the loop's and from the quality measurements'.
* The crowding comes from the same detected-star list as in the loop.

A star the loop does not measure (too close to the frame edge) gets the same
empty answer here: zero flux, zero error and a `was_measured` flag of
`False`.

The GPU version of this step is in `gpu_aperture_photometry.py`. It follows
this file's rules and is checked against it.
"""

import math
from dataclasses import dataclass, replace

import numpy as np
from scipy.spatial import cKDTree

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.photometry.pre_processing.detector_noise import DetectorNoise
from astrometricslib.pipelines.photometry.pre_processing.frame_photometry import (
    _SKY_CLIP_MAXIMUM_PASSES,
    _SKY_CLIP_SIGMA,
    _SKY_MINIMUM_PIXELS,
    APERTURE_RADIUS_PX,
    CENTROID_BOX_HALF_WIDTH_PX,
    CENTROID_REFINEMENT_PASSES,
    CENTROID_SKY_CUTOUT_HALF_WIDTH_PX,
    CROWDING_MARGIN_PX,
    CROWDING_NEIGHBOR_PEAK_FRACTION,
    MAX_CENTROID_SHIFT_PX,
    NEIGHBOR_PROFILE_WIDTH_PX,
    SKY_ANNULUS_INNER_RADIUS_PX,
    SKY_ANNULUS_OUTER_RADIUS_PX,
    aperture_flux_error_adu,
)
from astrometricslib.pipelines.shared.neighbor_masking import NeighborField
from astrometricslib.pipelines.shared.quality.saturation import DEFAULT_SATURATION_FLAG_THRESHOLD
from astrometricslib.pipelines.shared.quality.star_profile_fitting import MOFFAT_BETA_START
from astrometricslib.pipelines.shared.quality.star_ring import (
    STAR_RING_NEIGHBOR_MASK_NOISE_MULTIPLE,
    STAR_RING_NEIGHBOR_MINIMUM_SIGNAL_TO_NOISE,
    STAR_RING_NEIGHBOR_SEARCH_MARGIN_PX,
    STAR_RING_TARGET_MATCH_RADIUS_PX,
)
from astrometricslib.utilities.robust_statistics import MAD_TO_SIGMA

__all__ = [
    "BATCH_WORKING_MEMORY_BYTES",
    "FrameBatchMeasurement",
    "ResolvedGeometry",
    "chunk_star_count",
    "measure_frame_batch",
    "resolve_geometry",
]

# How much memory one call of `measure_frame_batch` may use for its working
# arrays, in bytes, apart from the frame itself. The stars of a frame are
# measured in chunks sized to fit it. A chunk's size follows from the budget
# and the bytes one star needs (`chunk_star_count`), so a wide aperture gets
# fewer stars per chunk and a frame of any size stays inside the budget.
# 64 MiB: with the reference setup (a 27 by 27 pixel window, about 116 kB per
# star) it gives chunks of about 580 stars. That is large enough that the
# per-call cost of NumPy is below 1 percent of a chunk's time, and small
# enough that nine worker processes, each measuring one chunk at a time, hold
# about 0.6 GB together. It is a method choice, not a measured optimum:
# chunks of 100 to 2000 stars run within 10 percent of each other.
BATCH_WORKING_MEMORY_BYTES = TunedParameter(
    name="photometry.batch_working_memory_bytes",
    default=64 * 1024**2,
    unit="bytes",
    description="Memory that one batch measurement may use for its working arrays.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-D41",
)

# The number of arrays of the size of one star's window that are alive at the
# same time in the chunk step, counted by reading `_measure_chunk`: the pixel
# values, the two offsets from the star's center, the squared distance, the
# sorted ring values, the deviations and their sort, the neighbor mask and
# the temporary copies NumPy makes. Booleans count as a whole array each, to
# stay on the safe side. Measured peak use on a synthetic 35,000-star
# frame is 27 MiB, about 42 percent of the 64 MiB budget, with this count.
_LIVE_ARRAYS_PER_WINDOW_PIXEL = 16

# The number of arrays of the size of one star's centroid cutout that are
# alive at once: the cutout, its sorted copy and the temporary NumPy makes.
_LIVE_ARRAYS_PER_CUTOUT_PIXEL = 3

# How far apart the stars of one pass may be handled at once: the pairs of a
# neighbor mask are drawn in sub-batches of this many pixels' worth of
# working memory, so a very crowded field cannot blow the budget.
_BYTES_PER_PIXEL = 8


@dataclass(frozen=True, eq=False)
class ResolvedGeometry:
    """The circle, the ring and the windows around a star, for one run.

    Attributes
    ----------
    radius_px : `float`
        The aperture radius, in pixels.
    annulus_inner_px, annulus_outer_px : `float`
        The sky ring's inner and outer radius, in pixels.
    window_half_width : `int`
        Half the width of the square window around a star that holds the
        circle and the ring. The star must be at least this far from the
        frame edge to be measured (one pixel more than the ring's outer
        radius, rounded up, as in `measure_aperture_photometry`).
    aperture_half_width : `int`
        Half the width of the part of the window that the circle can touch.
    box_half_width : `int`
        Half the width of the centroid box, in pixels.
    sky_cutout_half_width : `int`
        Half the width of the cutout whose median is the local sky.
    max_shift_px : `float`
        The largest move a re-centering may make.
    refinement_passes : `int`
        How many times the centroid box is re-centered.
    """

    radius_px: float
    annulus_inner_px: float
    annulus_outer_px: float
    window_half_width: int
    aperture_half_width: int
    box_half_width: int
    sky_cutout_half_width: int
    max_shift_px: float
    refinement_passes: int


@dataclass(frozen=True, eq=False)
class FrameBatchMeasurement:
    """The measurements of every star of one frame, in the order given.

    Every field is an array with one entry per star. A star too close to the
    frame edge to measure has zero flux and error, `was_measured` of `False`,
    and NaN for the rest, as `measure_aperture_photometry` returns.

    Attributes
    ----------
    x, y : `numpy.ndarray`
        The aperture center of each star, in pixels: its own centroid when
        `centroid_refined`, otherwise the position given.
    centroid_refined : `numpy.ndarray`
        `True` where the star's own centroid was used.
    was_measured : `numpy.ndarray`
        `True` where the star was far enough from the frame edge.
    flux_adu : `numpy.ndarray`
        The sky-subtracted aperture sum, in ADU.
    flux_error_adu : `numpy.ndarray`
        Its 1-sigma uncertainty, in ADU.
    sky_adu_per_pixel : `numpy.ndarray`
        The sky level of the ring, in ADU per pixel.
    sky_sigma_adu : `numpy.ndarray`
        The noise of one ring pixel after clipping, in ADU. NaN when the ring
        gave no clipped statistics.
    peak_adu : `numpy.ndarray`
        The largest raw pixel inside the circle, in ADU.
    is_saturated : `numpy.ndarray`
        `True` where the circle holds a significant share of saturated pixels.
    nearest_neighbor_distance_px, nearest_neighbor_flux_ratio : `numpy.ndarray`
        The nearest other detected star's distance, and its peak over the
        star's peak. NaN with no neighbor in range or no neighbor list.
    masked_sky_fraction : `numpy.ndarray`
        The share of the ring left out because a bright neighbor lights it.
    crowded : `numpy.ndarray`
        `True` where a bright neighbor lies close to the circle.
    """

    x: np.ndarray
    y: np.ndarray
    centroid_refined: np.ndarray
    was_measured: np.ndarray
    flux_adu: np.ndarray
    flux_error_adu: np.ndarray
    sky_adu_per_pixel: np.ndarray
    sky_sigma_adu: np.ndarray
    peak_adu: np.ndarray
    is_saturated: np.ndarray
    nearest_neighbor_distance_px: np.ndarray
    nearest_neighbor_flux_ratio: np.ndarray
    masked_sky_fraction: np.ndarray
    crowded: np.ndarray


def resolve_geometry(
    radius: float | None = None,
    annulus_inner: float | None = None,
    annulus_outer: float | None = None,
) -> ResolvedGeometry:
    """Give the radii and window sizes a run measures with.

    The radii come from the same declared parameters as
    `measure_aperture_photometry`, which they follow with the run's star
    width.

    Parameters
    ----------
    radius, annulus_inner, annulus_outer : `float`, optional
        The circle's radius and the ring's inner and outer radius, in
        pixels. By default the declared values.

    Returns
    -------
    geometry : `ResolvedGeometry`
        The radii and the window sizes that follow from them.
    """
    if radius is None:
        radius = resolve(APERTURE_RADIUS_PX).value
    if annulus_inner is None:
        annulus_inner = resolve(SKY_ANNULUS_INNER_RADIUS_PX).value
    if annulus_outer is None:
        annulus_outer = resolve(SKY_ANNULUS_OUTER_RADIUS_PX).value
    return ResolvedGeometry(
        radius_px=float(radius),
        annulus_inner_px=float(annulus_inner),
        annulus_outer_px=float(annulus_outer),
        window_half_width=math.ceil(annulus_outer) + 1,
        aperture_half_width=math.ceil(radius) + 1,
        box_half_width=int(resolve(CENTROID_BOX_HALF_WIDTH_PX).value),
        sky_cutout_half_width=int(resolve(CENTROID_SKY_CUTOUT_HALF_WIDTH_PX).value),
        max_shift_px=float(resolve(MAX_CENTROID_SHIFT_PX).value),
        refinement_passes=int(resolve(CENTROID_REFINEMENT_PASSES).value),
    )


def chunk_star_count(geometry: ResolvedGeometry, bytes_per_star_extra: int = 0) -> int:
    """Say how many stars one chunk may hold inside the memory budget.

    Parameters
    ----------
    geometry : `ResolvedGeometry`
        The window sizes of the run.
    bytes_per_star_extra : `int`, optional
        Further working bytes one star needs (the GPU path's neighbor lists).

    Returns
    -------
    count : `int`
        The stars per chunk, at least 1.
    """
    window_pixels = (2 * geometry.window_half_width + 1) ** 2
    cutout_pixels = (2 * geometry.sky_cutout_half_width + 1) ** 2
    bytes_per_star = (
        _BYTES_PER_PIXEL
        * (_LIVE_ARRAYS_PER_WINDOW_PIXEL * window_pixels + _LIVE_ARRAYS_PER_CUTOUT_PIXEL * cutout_pixels)
        + bytes_per_star_extra
    )
    return max(1, int(resolve(BATCH_WORKING_MEMORY_BYTES).value) // bytes_per_star)


def _row_median(sorted_rows: np.ndarray, counts: np.ndarray, start: np.ndarray | None = None) -> np.ndarray:
    """Take the median of the first `counts` values of each sorted row.

    Parameters
    ----------
    sorted_rows : `numpy.ndarray`
        Rows sorted ascending, shape ``(rows, width)``.
    counts : `numpy.ndarray`
        How many values of each row to use, at least 1.
    start : `numpy.ndarray`, optional
        The first value of each row to use. Zero by default.

    Returns
    -------
    medians : `numpy.ndarray`
        One median per row, the mean of the two middle values when the count
        is even, as `numpy.median` gives.
    """
    rows = np.arange(len(counts))
    first = np.zeros(len(counts), dtype=np.int64) if start is None else start
    lower = sorted_rows[rows, first + (counts - 1) // 2]
    upper = sorted_rows[rows, first + counts // 2]
    return 0.5 * (lower + upper)


def _compress_rows(values: np.ndarray, valid: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Pack the valid values of each row to the front, sorted.

    Parameters
    ----------
    values : `numpy.ndarray`
        The values, shape ``(rows, width)``.
    valid : `numpy.ndarray`
        Which of them to keep, same shape.

    Returns
    -------
    packed, counts : `numpy.ndarray`
        The kept values of each row in ascending order, then infinity, and
        how many values each row kept.
    """
    counts = valid.sum(axis=1)
    width = max(int(counts.max()), 1) if counts.size else 1
    rank = np.cumsum(valid, axis=1) - 1
    packed = np.full((values.shape[0], width), np.inf)
    row_of_value = np.nonzero(valid)[0]
    packed[row_of_value, rank[valid]] = values[valid]
    packed.sort(axis=1)
    return packed, counts


def _clipped_statistics(
    values: np.ndarray, valid: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Find each row's clipped median, noise and kept count, as the loop does.

    This is `clipped_median_and_sigma` for many rows at once, with the same
    rule: each pass drops the values more than `_SKY_CLIP_SIGMA` robust
    spreads from the median, and stops when nothing is dropped, the spread is
    zero, a pass would keep fewer than `_SKY_MINIMUM_PIXELS` values, or after
    `_SKY_CLIP_MAXIMUM_PASSES` passes. A row with fewer than
    `_SKY_MINIMUM_PIXELS` valid values gives no result.

    Because the values of a row are sorted, the values a pass keeps are one
    run of the sorted row. The row is therefore sorted once, and each pass
    only moves the two ends of the run.

    Parameters
    ----------
    values : `numpy.ndarray`
        Pixel values, shape ``(rows, width)``.
    valid : `numpy.ndarray`
        Which of them count (inside the ring, not masked, finite).

    Returns
    -------
    median, sigma, count, has_result : `numpy.ndarray`
        The median, the standard deviation (one degree of freedom removed) of
        the kept values, how many were kept, and whether the row had enough
        values. Where `has_result` is `False` the other three are NaN, NaN
        and 0.
    """
    packed, counts = _compress_rows(values, valid)
    rows = packed.shape[0]
    has_result = counts >= _SKY_MINIMUM_PIXELS
    low = np.zeros(rows, dtype=np.int64)
    high = counts.astype(np.int64)
    active = has_result.copy()
    columns = np.arange(packed.shape[1])
    for _ in range(_SKY_CLIP_MAXIMUM_PASSES):
        index = np.flatnonzero(active)
        if index.size == 0:
            break
        sub = packed[index]
        sub_low, sub_high = low[index], high[index]
        size = sub_high - sub_low
        median = _row_median(sub, size, sub_low)
        inside = (columns[None, :] >= sub_low[:, None]) & (columns[None, :] < sub_high[:, None])
        deviation = np.abs(sub - median[:, None])
        sorted_deviation = np.where(inside, deviation, np.inf)
        sorted_deviation.sort(axis=1)
        # Row-batched on sorted deviations for speed; a per-row `robust_sigma`
        # call would be slower.
        spread = MAD_TO_SIGMA * _row_median(sorted_deviation, size)
        keep = inside & (deviation <= _SKY_CLIP_SIGMA * spread[:, None])
        new_size = keep.sum(axis=1)
        stop = ~(spread > 0.0) | (new_size == size) | (new_size < _SKY_MINIMUM_PIXELS)
        move = ~stop
        moving = index[move]
        new_low = np.argmax(keep[move], axis=1)
        low[moving] = new_low
        high[moving] = new_low + new_size[move]
        active[index[stop]] = False

    size = np.maximum(high - low, 1)
    safe_packed = np.where(np.isfinite(packed), packed, 0.0)
    median = _row_median(packed, size, low)
    kept = (columns[None, :] >= low[:, None]) & (columns[None, :] < high[:, None])
    mean = (safe_packed * kept).sum(axis=1) / size
    squares = np.where(kept, (safe_packed - mean[:, None]) ** 2, 0.0).sum(axis=1)
    sigma = np.where(size > 1, np.sqrt(squares / np.maximum(size - 1, 1)), 0.0)
    count = np.where(has_result, size, 0)
    return (
        np.where(has_result, median, np.nan),
        np.where(has_result, sigma, np.nan),
        count,
        has_result,
    )


def _corner_area(x: np.ndarray, y: np.ndarray, radius: float) -> np.ndarray:
    """Give the area of the disk beyond a corner point.

    The area is that of the part of the disk where the first axis is at
    least `x` and the second at least `y`.

    The disk is centered on the origin. This is the building block of the
    exact overlap of a pixel with the circle: the overlap of a square is the
    four corner areas added and subtracted.

    Parameters
    ----------
    x, y : `numpy.ndarray`
        The corner, in pixels from the circle's center.
    radius : `float`
        The circle's radius, in pixels.

    Returns
    -------
    area : `numpy.ndarray`
        The area, in square pixels.
    """

    def antiderivative(position: np.ndarray) -> np.ndarray:
        """Integrate the disk's half-width, sqrt(r^2 - u^2), up to `position`.

        Parameters
        ----------
        position : `numpy.ndarray`
            The upper limit, in pixels.

        Returns
        -------
        integral : `numpy.ndarray`
            The integral, in square pixels.
        """
        clamped = np.clip(position, -radius, radius)
        root = np.sqrt(np.maximum(radius * radius - clamped * clamped, 0.0))
        return 0.5 * (clamped * root + radius * radius * np.arcsin(clamped / radius))

    clamped_x = np.clip(x, -radius, radius)
    half_chord = np.sqrt(np.maximum(radius * radius - y * y, 0.0))
    low = np.clip(clamped_x, -half_chord, half_chord)
    area = antiderivative(half_chord) - antiderivative(low) - y * (half_chord - low)
    below = y < 0
    area = area + np.where(
        below,
        2.0 * (antiderivative(-half_chord) - antiderivative(np.minimum(clamped_x, -half_chord))),
        0.0,
    )
    area = area + np.where(
        below,
        2.0 * (antiderivative(np.full_like(x, radius)) - antiderivative(np.maximum(clamped_x, half_chord))),
        0.0,
    )
    return area


def _exact_aperture_sums(
    window: np.ndarray, offset_x: np.ndarray, offset_y: np.ndarray, radius: float
) -> tuple[np.ndarray, np.ndarray]:
    """Add up each star's pixels, weighted by their overlap with the circle.

    This is the "exact" aperture sum of `photutils`, in 64-bit arithmetic.
    A pixel wholly inside the circle counts once and a pixel wholly outside
    counts zero, so the corner formula runs only for the pixels the circle's
    edge crosses.

    Parameters
    ----------
    window : `numpy.ndarray`
        The pixels around each star, shape ``(stars, size, size)``, covering
        every pixel the circle can touch.
    offset_x, offset_y : `numpy.ndarray`
        Each pixel's center minus the circle's center, shape
        ``(stars, size)``, for the columns and for the rows.
    radius : `float`
        The circle's radius, in pixels.

    Returns
    -------
    sums : `numpy.ndarray`
        One sum per star, in ADU.
    squared_weights : `numpy.ndarray`
        The sum of each star's squared pixel weights, for its noise.
    """
    x = offset_x[:, None, :]
    y = offset_y[:, :, None]
    far = np.hypot(np.abs(x) + 0.5, np.abs(y) + 0.5)
    near = np.hypot(np.maximum(np.abs(x) - 0.5, 0.0), np.maximum(np.abs(y) - 0.5, 0.0))
    weights = (far <= radius).astype(float)
    crossing = (far > radius) & (near < radius)
    star, row, column = np.nonzero(crossing)
    left = x[star, 0, column] - 0.5
    right = left + 1.0
    bottom = y[star, row, 0] - 0.5
    top = bottom + 1.0
    weights[star, row, column] = (
        _corner_area(left, bottom, radius)
        - _corner_area(right, bottom, radius)
        - _corner_area(left, top, radius)
        + _corner_area(right, top, radius)
    )
    return np.einsum("ijk,ijk->i", window, weights), np.einsum("ijk,ijk->i", weights, weights)


def _refine_centroids(
    data: np.ndarray,
    x: np.ndarray,
    y: np.ndarray,
    refine: np.ndarray,
    saturation_threshold_adu: float,
    geometry: ResolvedGeometry,
    raw: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Re-center many stars on their brightness-weighted centroids.

    This is `refine_star_centroid` for many stars at once, with the same
    steps and the same refusals. A star that is refused keeps the position
    it was given.

    Parameters
    ----------
    data : `numpy.ndarray`
        The frame, shape ``(ny, nx)``.
    x, y : `numpy.ndarray`
        The starting positions, in pixels.
    refine : `numpy.ndarray`
        `True` for the stars to re-center. The others keep their position.
    saturation_threshold_adu : `float`
        A raw pixel at or above this counts as saturated.
    geometry : `ResolvedGeometry`
        The box and cutout sizes.
    raw : `numpy.ndarray`
        The raw frame, which the saturation test reads.

    Returns
    -------
    centered_x, centered_y, refined : `numpy.ndarray`
        The positions to measure at, and `True` where the star's own centroid
        was kept.
    """
    height, width = data.shape
    box_half = geometry.box_half_width
    sky_half = geometry.sky_cutout_half_width
    centered_x, centered_y = x.copy(), y.copy()
    refined = np.zeros(len(x), dtype=bool)
    alive = np.flatnonzero(refine & np.isfinite(x) & np.isfinite(y))
    current_x, current_y = x[alive].copy(), y[alive].copy()
    box_offsets = np.arange(-box_half, box_half + 1)
    sky_offsets = np.arange(-sky_half, sky_half + 1)
    for _ in range(geometry.refinement_passes):
        if alive.size == 0:
            break
        column = np.rint(current_x).astype(np.int64)
        row = np.rint(current_y).astype(np.int64)
        inside = (
            (column - box_half >= 0)
            & (row - box_half >= 0)
            & (column + box_half + 1 <= width)
            & (row + box_half + 1 <= height)
        )
        survivor = inside.copy()
        box = np.zeros((len(alive), len(box_offsets), len(box_offsets)))
        box[inside] = data[
            row[inside, None, None] + box_offsets[None, :, None],
            column[inside, None, None] + box_offsets[None, None, :],
        ]
        raw_box = box
        if raw is not data:
            raw_box = np.zeros_like(box)
            raw_box[inside] = raw[
                row[inside, None, None] + box_offsets[None, :, None],
                column[inside, None, None] + box_offsets[None, None, :],
            ]
        survivor &= ~np.any(raw_box >= saturation_threshold_adu, axis=(1, 2))
        sky_level = np.zeros(len(alive))
        whole = (
            survivor
            & (column - sky_half >= 0)
            & (row - sky_half >= 0)
            & (column + sky_half + 1 <= width)
            & (row + sky_half + 1 <= height)
        )
        if whole.any():
            cutout = data[
                row[whole, None, None] + sky_offsets[None, :, None],
                column[whole, None, None] + sky_offsets[None, None, :],
            ]
            sky_level[whole] = np.median(cutout.reshape(cutout.shape[0], -1), axis=1)
        for position in np.flatnonzero(survivor & ~whole):
            # A cutout cut short by the frame edge has its own pixel count, so
            # it is taken one star at a time, as the loop takes it.
            sky_level[position] = np.median(
                data[
                    max(0, row[position] - sky_half) : min(height, row[position] + sky_half + 1),
                    max(0, column[position] - sky_half) : min(width, column[position] + sky_half + 1),
                ]
            )
        weights = np.clip(box - sky_level[:, None, None], 0.0, None)
        total = weights.sum(axis=(1, 2))
        survivor &= np.all(np.isfinite(weights), axis=(1, 2)) & (total > 0.0) & (np.abs(total) >= 1.0e-30)
        safe_total = np.where(survivor, total, 1.0)
        centroid_x = (
            np.sum(weights * box_offsets[None, None, :] + weights * box_half, axis=(1, 2)) / safe_total
        )
        centroid_y = (
            np.sum(weights * box_offsets[None, :, None] + weights * box_half, axis=(1, 2)) / safe_total
        )
        next_x = column - box_half + centroid_x
        next_y = row - box_half + centroid_y
        alive, current_x, current_y = alive[survivor], next_x[survivor], next_y[survivor]
    moved = np.hypot(current_x - x[alive], current_y - y[alive])
    good = moved <= geometry.max_shift_px
    centered_x[alive[good]] = current_x[good]
    centered_y[alive[good]] = current_y[good]
    refined[alive[good]] = True
    return centered_x, centered_y, refined


def _moffat_unit_profile(length: int) -> np.ndarray:
    """Give the neighbor mask's star profile, with a peak of 1.

    Parameters
    ----------
    length : `int`
        How many distances, starting at 0.

    Returns
    -------
    profile : `numpy.ndarray`
        The brightness at each distance, for a star of unit peak. Multiplying
        by a peak gives the envelope `moffat_profile` returns.
    """
    star_width = float(resolve(NEIGHBOR_PROFILE_WIDTH_PX).value)
    alpha = star_width / (2.0 * math.sqrt(2.0 ** (1.0 / MOFFAT_BETA_START) - 1.0))
    distance = np.arange(length, dtype=float)
    return (1.0 + (distance / alpha) ** 2) ** -MOFFAT_BETA_START


def find_star_pairs(
    centers_x: np.ndarray, centers_y: np.ndarray, detections: NeighborField, tree: cKDTree, radius: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """List every pair of a star and a detected star within a radius.

    Parameters
    ----------
    centers_x, centers_y : `numpy.ndarray`
        The stars' positions, in pixels.
    detections : `NeighborField`
        The frame's detected stars.
    tree : `scipy.spatial.cKDTree`
        A search tree over the detections' positions.
    radius : `float`
        How far to look, in pixels.

    Returns
    -------
    star, detection, distance : `numpy.ndarray`
        For each pair, the star's index, the detection's index and their
        distance, in order of the star. The distance is computed as
        `NeighborField.around` computes it.
    """
    centers = np.column_stack([centers_x, centers_y])
    pairs = cKDTree(centers).sparse_distance_matrix(tree, radius, output_type="ndarray")
    order = np.argsort(pairs["i"], kind="stable")
    star = pairs["i"][order].astype(np.int64)
    detection = pairs["j"][order].astype(np.int64)
    distance = np.hypot(
        detections.positions[detection, 0] - centers_x[star],
        detections.positions[detection, 1] - centers_y[star],
    )
    return star, detection, distance


def _first_per_group(group: np.ndarray, count: int, sort_key: np.ndarray) -> np.ndarray:
    """Find, for each group, the entry with the smallest sort key.

    Parameters
    ----------
    group : `numpy.ndarray`
        The group (star index) of each entry.
    count : `int`
        The number of groups.
    sort_key : `numpy.ndarray`
        The key to take the smallest of, within a group.

    Returns
    -------
    first : `numpy.ndarray`
        For each group, the index of its entry with the smallest key, or -1
        when the group has no entry.
    """
    first = np.full(count, -1, dtype=np.int64)
    if group.size == 0:
        return first
    order = np.lexsort((sort_key, group))
    ordered_group = group[order]
    starts = np.concatenate([[True], ordered_group[1:] != ordered_group[:-1]])
    first[ordered_group[starts]] = order[starts]
    return first


def _paint_neighbor_masks(
    mask: np.ndarray,
    star: np.ndarray,
    column: np.ndarray,
    row: np.ndarray,
    radius: np.ndarray,
    pixel_columns: np.ndarray,
    pixel_rows: np.ndarray,
) -> None:
    """Mark the window pixels inside each counted neighbor's mask radius.

    The pairs are handled in sub-batches sized to the memory budget, so a
    crowded field cannot use more memory than a sparse one.

    Parameters
    ----------
    mask : `numpy.ndarray`
        The masks, shape ``(stars, size, size)``. Marked in place.
    star : `numpy.ndarray`
        For each counted neighbor, the star it belongs to, grouped by star.
    column, row, radius : `numpy.ndarray`
        For each counted neighbor, its position and mask radius, in pixels.
    pixel_columns, pixel_rows : `numpy.ndarray`
        The image column of each window column, and the image row of each
        window row, per star, shape ``(stars, size)``.
    """
    if star.size == 0:
        return
    size = mask.shape[1]
    per_batch = max(1, int(resolve(BATCH_WORKING_MEMORY_BYTES).value) // (_BYTES_PER_PIXEL * 4 * size * size))
    for start in range(0, star.size, per_batch):
        part = slice(start, start + per_batch)
        part_star = star[part]
        lit = (
            (pixel_columns[part_star][:, None, :] - column[part, None, None]) ** 2
            + (pixel_rows[part_star][:, :, None] - row[part, None, None]) ** 2
        ) <= radius[part, None, None] ** 2
        first_of_star = np.concatenate([[True], part_star[1:] != part_star[:-1]])
        starts = np.flatnonzero(first_of_star)
        mask[part_star[starts]] |= np.logical_or.reduceat(lit, starts, axis=0)


def _neighbor_mask(
    shape: tuple[int, int, int],
    nearby: tuple[np.ndarray, np.ndarray, np.ndarray],
    detections: NeighborField,
    cx: np.ndarray,
    cy: np.ndarray,
    ix: np.ndarray,
    iy: np.ndarray,
    offsets: np.ndarray,
    measured_peak_above_sky: np.ndarray,
    own_peak: np.ndarray,
    sky_noise: np.ndarray,
    has_sky: np.ndarray,
    geometry: ResolvedGeometry,
) -> np.ndarray:
    """Mark, for each star, the window pixels that a bright neighbor lights.

    This is `neighbor_mask` for many stars at once, with the rule of
    `_unmasked_ring_values`: the star's own peak sizes the profile, a
    neighbor counts when it stands high enough above that profile's glow, and
    its mask radius is where the scaled profile falls below the mask level.

    Parameters
    ----------
    shape : `tuple` [`int`, `int`, `int`]
        The shape of the stars' windows.
    nearby : `tuple` [`numpy.ndarray`, ...]
        The pairs from `_gather_neighbor_pairs` (the detections that are not
        the star itself).
    detections : `NeighborField`
        The frame's detected stars.
    cx, cy : `numpy.ndarray`
        The stars' aperture centers.
    ix, iy : `numpy.ndarray`
        The stars' whole-pixel centers (the middle of the window).
    offsets : `numpy.ndarray`
        The whole-pixel offsets of the window's rows and columns.
    measured_peak_above_sky : `numpy.ndarray`
        The circle's largest pixel above the first sky level, used as the
        star's peak when no detection sits at the star.
    own_peak : `numpy.ndarray`
        The peak of the detection at each star, NaN when none.
    sky_noise : `numpy.ndarray`
        The first sky noise of each star, in ADU.
    has_sky : `numpy.ndarray`
        `True` where the first sky statistics exist. The others get no mask.
    geometry : `ResolvedGeometry`
        The ring's outer radius.

    Returns
    -------
    mask : `numpy.ndarray`
        `True` for each window pixel lit by a neighbor.
    """
    mask = np.zeros(shape, dtype=bool)
    star, detection, distance = nearby
    target_peak = np.where(np.isfinite(own_peak), own_peak, measured_peak_above_sky)
    applicable = has_sky & (target_peak > 0.0) & (sky_noise > 0.0)
    peaks = detections.peaks[detection]
    keep = (
        applicable[star] & np.isfinite(peaks) & (distance > resolve(STAR_RING_TARGET_MATCH_RADIUS_PX).value)
    )
    star, detection, distance, peaks = star[keep], detection[keep], distance[keep], peaks[keep]
    if star.size == 0:
        return mask

    # The loop draws the profile out to the window's size plus two, and the
    # window it uses is the ring's bounding box in the frame (photutils rounds
    # its edges as below).
    outer = geometry.annulus_outer_px
    box_width = np.ceil(cx + outer + 0.5) - np.floor(cx - outer + 0.5)
    box_height = np.ceil(cy + outer + 0.5) - np.floor(cy - outer + 0.5)
    length = (np.maximum(box_width, box_height) + 2).astype(np.int64)
    profile = _moffat_unit_profile(int(length.max()) + 1)

    pair_length = length[star]
    pair_peak = target_peak[star]
    clamped = np.minimum(distance, pair_length - 1.0)
    lower = np.floor(clamped).astype(np.int64)
    envelope_low = pair_peak * profile[lower]
    envelope_high = pair_peak * profile[np.minimum(lower + 1, len(profile) - 1)]
    glow = np.where(
        distance >= pair_length - 1.0,
        pair_peak * profile[pair_length - 1],
        (envelope_high - envelope_low) * (distance - lower) + envelope_low,
    )
    height = peaks - glow
    noise_pair = sky_noise[star]
    counted = height >= resolve(STAR_RING_NEIGHBOR_MINIMUM_SIGNAL_TO_NOISE).value * noise_pair
    pair_distance = distance
    star, detection, pair_length, pair_peak, height, noise_pair = (
        star[counted],
        detection[counted],
        pair_length[counted],
        pair_peak[counted],
        height[counted],
        noise_pair[counted],
    )
    if star.size == 0:
        return mask
    mask_level = resolve(STAR_RING_NEIGHBOR_MASK_NOISE_MULTIPLE).value * noise_pair
    threshold = mask_level * pair_peak / height
    steps = np.arange(len(profile))
    below = (pair_peak[:, None] * profile[None, :] < threshold[:, None]) & (
        steps[None, :] < pair_length[:, None]
    )
    radius = np.where(below.any(axis=1), np.argmax(below, axis=1), pair_length - 1).astype(float)
    pixel_columns = ix[:, None] + offsets[None, :].astype(float)
    pixel_rows = iy[:, None] + offsets[None, :].astype(float)
    # A neighbor whose mask cannot reach the window paints nothing: every
    # window pixel lies within this far of the star's center.
    reach = math.sqrt(2.0) * (geometry.window_half_width + 1)
    reaches = pair_distance[counted] <= radius + reach
    star, detection, radius = star[reaches], detection[reaches], radius[reaches]
    _paint_neighbor_masks(
        mask,
        star,
        detections.positions[detection, 0],
        detections.positions[detection, 1],
        radius,
        pixel_columns,
        pixel_rows,
    )
    return mask


def _gather_neighbor_pairs(
    cx: np.ndarray, cy: np.ndarray, detections: NeighborField, tree: cKDTree, geometry: ResolvedGeometry
) -> tuple[tuple[np.ndarray, np.ndarray, np.ndarray], np.ndarray]:
    """List each star's detected neighbors and its own detection's peak.

    The neighbors are the detections `NeighborField.around` returns in the
    loop: within the ring's outer radius plus the search margin and at least
    the target match radius away. A detection closer than that is the star
    itself, and its peak is the star's own peak.

    Parameters
    ----------
    cx, cy : `numpy.ndarray`
        The stars' aperture centers.
    detections : `NeighborField`
        The frame's detected stars.
    tree : `scipy.spatial.cKDTree`
        A search tree over the detections.
    geometry : `ResolvedGeometry`
        The ring's outer radius.

    Returns
    -------
    nearby, own_peak : `tuple` [`numpy.ndarray`, ...], `numpy.ndarray`
        The pairs (star, detection, distance) grouped by star, and the peak
        of the detection nearest to each star within the target match radius,
        NaN where there is none or its peak is not finite.
    """
    search = geometry.annulus_outer_px + resolve(STAR_RING_NEIGHBOR_SEARCH_MARGIN_PX).value
    match_radius = resolve(STAR_RING_TARGET_MATCH_RADIUS_PX).value
    star, detection, distance = find_star_pairs(cx, cy, detections, tree, search)
    own = distance <= match_radius
    nearest_own = _first_per_group(star[own], len(cx), distance[own])
    own_peak = np.full(len(cx), np.nan)
    found = nearest_own >= 0
    own_peak[found] = detections.peaks[detection[own][nearest_own[found]]]
    own_peak[~np.isfinite(own_peak)] = np.nan
    near = distance >= match_radius
    return (star[near], detection[near], distance[near]), own_peak


def _measure_chunk(
    data: np.ndarray,
    x: np.ndarray,
    y: np.ndarray,
    refine: np.ndarray,
    saturation_threshold_adu: float,
    noise: DetectorNoise,
    dark_current_e_per_pixel: float,
    detections: NeighborField | None,
    tree: cKDTree | None,
    geometry: ResolvedGeometry,
    raw: np.ndarray,
    flat: np.ndarray | None,
) -> dict[str, np.ndarray]:
    """Measure one chunk of stars.

    Parameters
    ----------
    data : `numpy.ndarray`
        The frame, shape ``(ny, nx)``.
    x, y, refine : `numpy.ndarray`
        The chunk's start positions and centroid flags.
    saturation_threshold_adu : `float`
        A pixel at or above this counts as saturated.
    noise : `DetectorNoise`
        The gain and read noise.
    dark_current_e_per_pixel : `float`
        Dark current per pixel over the exposure, in electrons.
    detections : `NeighborField` or `None`
        The frame's detected stars.
    tree : `scipy.spatial.cKDTree` or `None`
        A search tree over the detections' positions.
    geometry : `ResolvedGeometry`
        The radii and window sizes.
    raw : `numpy.ndarray`
        The raw frame, for the peak and the saturation tests.
    flat : `numpy.ndarray` or `None`
        The flat the frame was divided by, for each star's gain.

    Returns
    -------
    fields : `dict` [`str`, `numpy.ndarray`]
        One array per field of `FrameBatchMeasurement`.
    """
    count = len(x)
    height, width = data.shape
    center_x, center_y, refined = _refine_centroids(
        data, x, y, refine, saturation_threshold_adu, geometry, raw
    )
    fields = {
        "x": center_x,
        "y": center_y,
        "centroid_refined": refined,
        "was_measured": np.zeros(count, dtype=bool),
        "flux_adu": np.zeros(count),
        "flux_error_adu": np.zeros(count),
        "sky_adu_per_pixel": np.full(count, np.nan),
        "sky_sigma_adu": np.full(count, np.nan),
        "peak_adu": np.full(count, np.nan),
        "is_saturated": np.zeros(count, dtype=bool),
        "nearest_neighbor_distance_px": np.full(count, np.nan),
        "nearest_neighbor_flux_ratio": np.full(count, np.nan),
        "masked_sky_fraction": np.zeros(count),
        "crowded": np.zeros(count, dtype=bool),
    }
    half = geometry.window_half_width
    finite_position = np.isfinite(center_x) & np.isfinite(center_y)
    column_int = np.rint(np.where(finite_position, center_x, 0.0)).astype(np.int64)
    row_int = np.rint(np.where(finite_position, center_y, 0.0)).astype(np.int64)
    measurable = (
        finite_position
        & (column_int - half >= 0)
        & (column_int + half < width)
        & (row_int - half >= 0)
        & (row_int + half < height)
    )
    chosen = np.flatnonzero(measurable)
    if chosen.size == 0:
        return fields
    fields["was_measured"][chosen] = True
    cx, cy = center_x[chosen], center_y[chosen]
    ix, iy = column_int[chosen], row_int[chosen]
    stars = chosen.size

    offsets = np.arange(-half, half + 1)
    window = data[iy[:, None, None] + offsets[None, :, None], ix[:, None, None] + offsets[None, None, :]]
    raw_window = window
    if raw is not data:
        raw_window = raw[
            iy[:, None, None] + offsets[None, :, None], ix[:, None, None] + offsets[None, None, :]
        ]
    offset_x = (ix[:, None] + offsets[None, :]) - cx[:, None]
    offset_y = (iy[:, None] + offsets[None, :]) - cy[:, None]
    squared = offset_y[:, :, None] ** 2 + offset_x[:, None, :] ** 2

    radius = geometry.radius_px
    in_circle = squared < radius * radius
    in_ring = (squared >= geometry.annulus_inner_px**2) & (squared < geometry.annulus_outer_px**2)
    del squared

    aperture_half = geometry.aperture_half_width
    low, high = half - aperture_half, half + aperture_half + 1
    flux_sum, squared_weights = _exact_aperture_sums(
        window[:, low:high, low:high], offset_x[:, low:high], offset_y[:, low:high], radius
    )
    area = math.pi * radius**2

    # A flat-fielded ADU stands for more or fewer electrons where the flat
    # dims or passes more light. The star's factor is the flat's mean over
    # its own circle.
    gain_factor = None
    if flat is not None:
        flat_window = flat[
            iy[:, None, None] + offsets[None, low:high, None],
            ix[:, None, None] + offsets[None, None, low:high],
        ]
        flat_window = np.where(np.isfinite(flat_window), flat_window, 1.0)
        flat_sum, _ = _exact_aperture_sums(flat_window, offset_x[:, low:high], offset_y[:, low:high], radius)
        gain_factor = flat_sum / area

    peak = np.where(in_circle, window, -np.inf).max(axis=(1, 2))
    circle_pixels = in_circle.sum(axis=(1, 2))
    saturated_count = ((raw_window >= saturation_threshold_adu) & in_circle).sum(axis=(1, 2))
    raw_peak = peak if raw is data else np.where(in_circle, raw_window, -np.inf).max(axis=(1, 2))
    flag_threshold = resolve(DEFAULT_SATURATION_FLAG_THRESHOLD).value
    is_saturated = (circle_pixels > 0) & (saturated_count / np.maximum(circle_pixels, 1) >= flag_threshold)

    flat_window = window.reshape(stars, -1)
    flat_ring = in_ring.reshape(stars, -1)
    finite = np.isfinite(flat_window)
    ring_valid = flat_ring & finite
    sky_median, sky_sigma, sky_count, has_result = _clipped_statistics(flat_window, ring_valid)
    first_has_result = has_result.copy()
    masked_fraction = np.zeros(stars)

    own_peak = np.full(stars, np.nan)
    nearest_distance = np.full(stars, np.nan)
    nearest_peak = np.full(stars, np.nan)
    has_neighbors = detections is not None and tree is not None and len(detections.positions) > 0
    nearby: tuple[np.ndarray, np.ndarray, np.ndarray] = (
        np.zeros(0, dtype=np.int64),
        np.zeros(0, dtype=np.int64),
        np.zeros(0),
    )
    if has_neighbors:
        nearby, own_peak = _gather_neighbor_pairs(cx, cy, detections, tree, geometry)
        nearby_star, nearby_detection, nearby_distance = nearby
        nearest = _first_per_group(nearby_star, stars, nearby_distance)
        has_nearest = nearest >= 0
        nearest_distance[has_nearest] = nearby_distance[nearest[has_nearest]]
        nearest_peak[has_nearest] = detections.peaks[nearby_detection[nearest[has_nearest]]]

        masked_ring = _neighbor_mask(
            window.shape,
            nearby,
            detections,
            cx,
            cy,
            ix,
            iy,
            offsets,
            peak - sky_median,
            own_peak,
            sky_sigma,
            first_has_result,
            geometry,
        )
        ring_total = flat_ring.sum(axis=1)
        kept_ring = flat_ring & ~masked_ring.reshape(stars, -1)
        usable = first_has_result & (ring_total > 0)
        kept_total = kept_ring.sum(axis=1)
        masked_fraction = np.where(usable, 1.0 - kept_total / np.maximum(ring_total, 1), 0.0)
        use_mask = usable & (kept_total >= _SKY_MINIMUM_PIXELS)
        changed = use_mask & (kept_ring != flat_ring).any(axis=1)
        if changed.any():
            selection = kept_ring & finite
            rows = np.flatnonzero(changed)
            sky_median[rows], sky_sigma[rows], sky_count[rows], has_result[rows] = _clipped_statistics(
                flat_window[rows], selection[rows]
            )

    sky = sky_median.copy()
    pixel_count = sky_count.astype(float)
    for row in np.flatnonzero(~has_result):
        # Too few ring pixels were usable. The loop then takes the plain
        # median of the ring, which is NaN when any ring pixel is not finite,
        # and of the whole window when the ring is empty.
        ring_pixels = flat_window[row][flat_ring[row]]
        if ring_pixels.size > 0:
            sky[row] = float(np.median(ring_pixels))
            pixel_count[row] = float(ring_pixels.size)
        else:
            sky[row] = float(np.median(flat_window[row]))
            pixel_count[row] = 0.0

    net_flux = flux_sum - area * sky
    if gain_factor is None:
        star_noise = [noise] * stars
    else:
        star_noise = [
            replace(noise, gain_e_per_adu=noise.gain_e_per_adu * float(factor)) for factor in gain_factor
        ]
    flux_error = np.array([
        aperture_flux_error_adu(
            float(net_flux[i]),
            float(sky[i]),
            area,
            float(pixel_count[i]),
            star_noise[i],
            dark_current_e_per_pixel,
            float(squared_weights[i]),
        )
        for i in range(stars)
    ])

    ratio = np.full(stars, np.nan)
    crowded = np.zeros(stars, dtype=bool)
    if has_neighbors:
        nearby_star, nearby_detection, nearby_distance = nearby
        crowd_own = np.where(np.isfinite(own_peak), own_peak, peak - sky)
        positive = crowd_own > 0.0
        with np.errstate(divide="ignore", invalid="ignore"):
            ratio = np.where(positive, nearest_peak / np.where(positive, crowd_own, 1.0), np.inf)
        ratio = np.where(np.isnan(nearest_distance), np.nan, ratio)
        peaks = detections.peaks[nearby_detection]
        within = nearby_distance <= radius + resolve(CROWDING_MARGIN_PX).value
        bright = np.isfinite(peaks) & (
            peaks >= resolve(CROWDING_NEIGHBOR_PEAK_FRACTION).value * np.maximum(crowd_own[nearby_star], 0.0)
        )
        crowded = np.bincount(nearby_star[within & bright], minlength=stars) > 0

    fields["flux_adu"][chosen] = net_flux
    fields["flux_error_adu"][chosen] = flux_error
    fields["sky_adu_per_pixel"][chosen] = sky
    fields["sky_sigma_adu"][chosen] = np.where(has_result, sky_sigma, np.nan)
    fields["peak_adu"][chosen] = raw_peak
    fields["is_saturated"][chosen] = is_saturated
    fields["nearest_neighbor_distance_px"][chosen] = nearest_distance
    fields["nearest_neighbor_flux_ratio"][chosen] = ratio
    fields["masked_sky_fraction"][chosen] = masked_fraction
    fields["crowded"][chosen] = crowded
    return fields


def measure_frame_batch(
    data: np.ndarray,
    x: np.ndarray,
    y: np.ndarray,
    refine_centroid: np.ndarray,
    *,
    saturation_threshold_adu: float,
    noise: DetectorNoise | None = None,
    dark_current_e_per_pixel: float = 0.0,
    neighbors: NeighborField | None = None,
    radius: float | None = None,
    annulus_inner: float | None = None,
    annulus_outer: float | None = None,
    raw: np.ndarray | None = None,
    flat: np.ndarray | None = None,
) -> FrameBatchMeasurement:
    """Measure all the stars of one frame, on the CPU, in the order given.

    For each star this does what `refine_star_centroid` (when its flag is
    set) followed by `measure_aperture_photometry` does, and gives the same
    numbers. See the top of this file for how each step is kept the same.

    Stars the caller expects to be faint can be measured at their mapped
    position, with no centroid refinement, by setting their flag to `False`.
    A faint star's own centroid is mostly noise, and refining it only moves
    the circle off the star.

    Parameters
    ----------
    data : `numpy.ndarray`
        The frame, shape ``(ny, nx)``, in ADU, as 64-bit floats. A frame in
        another type is converted. A calibrated frame goes here, with its raw
        frame in `raw`.
    x, y : `numpy.ndarray`
        Each star's position in pixels (0-based column and row): where the
        frame's sky map puts it.
    refine_centroid : `numpy.ndarray`
        One flag per star: `True` to re-center it on its own centroid.
    saturation_threshold_adu : `float`
        A pixel at or above this counts as saturated. Take it from the
        camera's profile.
    noise : `DetectorNoise`, optional
        The gain and read noise. By default 1 electron per ADU and no read
        noise.
    dark_current_e_per_pixel : `float`, optional
        Dark current per pixel over the exposure, in electrons.
    neighbors : `NeighborField`, optional
        The frame's detected stars. With them the sky ring leaves out the
        pixels lit by bright neighbors and each star gets its crowding.
    radius, annulus_inner, annulus_outer : `float`, optional
        The circle's radius and the ring's radii, in pixels. By default the
        declared values (see `resolve_geometry`).
    raw : `numpy.ndarray`, optional
        The raw frame of a calibrated `data`. The peak and the saturation
        tests read it. By default `data` is the raw frame.
    flat : `numpy.ndarray`, optional
        The flat `data` was divided by, shape ``(ny, nx)``. Each star's flux
        error uses the gain times the flat's mean over its circle.

    Returns
    -------
    measurement : `FrameBatchMeasurement`
        One entry per star, in the order given.

    Raises
    ------
    ValueError
        If `x`, `y` and `refine_centroid` do not have one length.
    """
    frame = np.asarray(data, dtype=np.float64)
    raw_frame = frame if raw is None else np.asarray(raw)
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    refine = np.asarray(refine_centroid, dtype=bool)
    if not (x.shape == y.shape == refine.shape and x.ndim == 1):
        raise ValueError("x, y and refine_centroid must be one-dimensional arrays of the same length")
    geometry = resolve_geometry(radius, annulus_inner, annulus_outer)
    detector_noise = noise if noise is not None else DetectorNoise()
    tree = cKDTree(neighbors.positions) if neighbors is not None and len(neighbors.positions) else None

    stars_per_chunk = chunk_star_count(geometry)
    pieces = [
        _measure_chunk(
            frame,
            x[start : start + stars_per_chunk],
            y[start : start + stars_per_chunk],
            refine[start : start + stars_per_chunk],
            saturation_threshold_adu,
            detector_noise,
            dark_current_e_per_pixel,
            neighbors,
            tree,
            geometry,
            raw_frame,
            flat,
        )
        for start in range(0, len(x), stars_per_chunk)
    ]
    names = FrameBatchMeasurement.__dataclass_fields__.keys()
    if not pieces:
        return FrameBatchMeasurement(**{name: np.zeros(0) for name in names})
    return FrameBatchMeasurement(**{
        name: np.concatenate([piece[name] for piece in pieces]) for name in names
    })
