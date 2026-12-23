"""Works out how much of a bright neighbor's light reaches a faint star's box.

Two stars close together on the sky give two streaks side by side in a
slitless image. Each streak is a narrow bright core with faint wings (the
blur of the telescope and grating). The wings of the bright streak reach
across the gap and land inside the faint star's reading box, so the faint
star's spectrum picks up some of the bright star's light. The extra light
grows toward the wavelengths where the bright star is brightest compared with
the faint one. On Albireo (a K giant 17 pixels from a B star) the K giant's
light was 1% of the B star's box at 4100 A, 11% at 6000 A, 24% at 7000 A and
36% at 7500 A (2026-09-26, the pipeline's own extraction of the aligned 4 s
frames of 2026-09-25).

The shape of the blur across the streak was measured on an isolated bright
star, in bands along the streak (`EmpiricalBlur`). It is measured and not
assumed, because the blur is lopsided and changes with wavelength, and a
neighbor's wing is 1000 times fainter than its core, so a formula for the shape
gave the wrong wing (a fitted Gaussian core plus Moffat wing was off by 40-80%
on a real test on 2026-09-26). From that shape `sky_aware_neighbor_wing_flux`
finds the part of a neighbor's light that lands in another star's box, less the
part the sky strips beside the box already took off.

What this module does NOT do:

* It changes no spectrum. The result feeds the rough share of
  `neighbor_light_share`.
* It does not fit the blur to the image. The width of a streak at 5000 A grew
  by about 0.7 px for each degree the focuser cooled (measured 2026-09-25 on
  five stars), so a blur measured at one temperature is only a guide at
  another.
* The neighbor's own box flux is used as its brightness. That box holds a
  little of the faint star's light too (under 0.5% on Albireo), which is
  ignored.
"""

from dataclasses import dataclass

import numpy as np
from scipy.interpolate import CubicSpline

from astrometricslib.foundation.parameters import resolve
from astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor import (
    MEDIAN_STANDARD_ERROR_FACTOR,
    SKY_BAND_GAP_PX,
    SKY_BAND_WIDTH_PX,
    SKY_CONTAMINATION_SIGMA,
)

# How finely the blur is sampled when the light inside a stretch is worked
# out, in samples per pixel. Twelve is far finer than the blur, so the sums
# are accurate to well under 0.1% of a star's light.
_FINE_SAMPLES_PER_PIXEL = 12

# How many places along the streak `sky_aware_neighbor_wing_flux` works out
# the sky strips at. The light in the strips changes slowly along the streak,
# and the values between these places are read off a straight line, so 20
# places keep the cost small. Chosen with the estimate tested there; it was not
# varied.
_SKY_AWARE_PLACE_COUNT = 20


@dataclass(frozen=True)
class EmpiricalBlur:
    """The blur of the equipment across the streak, from an isolated star.

    Attributes
    ----------
    offsets_px : `numpy.ndarray`
        Offsets across the streak from the star's centre, in pixels, one per
        profile point. Symmetric about 0.
    profiles : `numpy.ndarray`
        The measured shape in each band, shape (bands, offsets). Each row
        adds up to 1: it is the fraction of the star's light in each pixel.
    band_positions_px : `numpy.ndarray`
        How far along the streak each band is, in pixels from the zero-order
        star. Increases from one band to the next.
    """

    offsets_px: np.ndarray
    profiles: np.ndarray
    band_positions_px: np.ndarray


def _profile_at(blur: EmpiricalBlur, position_px: float) -> np.ndarray:
    """Give the measured shape at one place along the streak.

    Between two measured bands the shape is a straight-line blend of the
    two; beyond the first or last band it is that band's shape.

    Parameters
    ----------
    blur : `EmpiricalBlur`
        The measured blur.
    position_px : `float`
        Distance along the streak from the zero-order star, in pixels.

    Returns
    -------
    profile : `numpy.ndarray`
        The shape, adding up to 1.
    """
    positions = blur.band_positions_px
    if position_px <= positions[0]:
        return blur.profiles[0]
    if position_px >= positions[-1]:
        return blur.profiles[-1]
    upper = int(np.searchsorted(positions, position_px))
    lower = upper - 1
    weight = (position_px - positions[lower]) / (positions[upper] - positions[lower])
    return (1.0 - weight) * blur.profiles[lower] + weight * blur.profiles[upper]


def _profile_spline(blur: EmpiricalBlur, position_px: float) -> CubicSpline:
    """Build the cubic curve through the measured shape at one place.

    The curve depends only on the measured blur and the place along the
    streak, not on the stretch or the star's position. The fit therefore
    builds it once per band and reuses it for every trial.

    Parameters
    ----------
    blur : `EmpiricalBlur`
        The measured blur.
    position_px : `float`
        Distance along the streak from the zero-order star, in pixels.

    Returns
    -------
    spline : `scipy.interpolate.CubicSpline`
        The curve, `None` outside the measured window (it does not
        extrapolate).
    """
    return CubicSpline(blur.offsets_px, _profile_at(blur, position_px), extrapolate=False)


def _evaluate_profile(
    blur: EmpiricalBlur,
    position_px: float,
    offsets_px: np.ndarray,
    spline: CubicSpline | None = None,
) -> np.ndarray:
    """Read the measured shape at any offsets, between the measured pixels.

    A straight line between neighbouring pixels flattens a narrow core (a core
    a pixel or two wide loses several percent of its peak that way), and the
    fit then widens the blur to make up for it. A cubic curve through the
    measured points keeps the core.

    Parameters
    ----------
    blur : `EmpiricalBlur`
        The measured blur.
    position_px : `float`
        Distance along the streak from the zero-order star, in pixels.
    offsets_px : `numpy.ndarray`
        The offsets, in pixels, to read the shape at.
    spline : `scipy.interpolate.CubicSpline`, optional
        The curve from `_profile_spline` for this blur and position, when
        the caller has already built it. Built here when omitted.

    Returns
    -------
    values : `numpy.ndarray`
        The measured shape at those offsets; 0 outside the measured window.
    """
    if spline is None:
        spline = _profile_spline(blur, position_px)
    return np.nan_to_num(spline(offsets_px), nan=0.0)


def _cumulative_light(
    blur: EmpiricalBlur, position_px: float, dilation: float
) -> tuple[np.ndarray, np.ndarray]:
    """Give the fraction of a star's light to the left of each point.

    Parameters
    ----------
    blur : `EmpiricalBlur`
        The measured blur.
    position_px : `float`
        Distance along the streak from the zero-order star, in pixels.
    dilation : `float`
        How much to stretch the measured shape.

    Returns
    -------
    grid_px : `numpy.ndarray`
        Offsets from the star's centre, in pixels, on a fine grid.
    cumulative : `numpy.ndarray`
        For each grid point, the fraction of the light at or to the left of
        it. Runs from 0 up to 1.
    """
    offsets = blur.offsets_px
    grid_px = np.linspace(offsets[0], offsets[-1], (len(offsets) - 1) * _FINE_SAMPLES_PER_PIXEL + 1)
    density = _evaluate_profile(blur, position_px, grid_px / dilation)
    cumulative = np.cumsum(density)
    return grid_px, cumulative / cumulative[-1]


def _fraction_between(
    grid_px: np.ndarray,
    cumulative: np.ndarray,
    source_offset_px: float,
    interval_low_px: float,
    interval_high_px: float,
) -> float:
    """Read the light between two ends off a star's cumulative curve.

    Parameters
    ----------
    grid_px, cumulative : `numpy.ndarray`
        The curve from `_cumulative_light`.
    source_offset_px : `float`
        Where the star's streak is, across the streak, in pixels.
    interval_low_px, interval_high_px : `float`
        The two ends of the stretch, in the same coordinates.

    Returns
    -------
    fraction : `float`
        The fraction of the star's light between the two ends.
    """
    at_low = np.interp(interval_low_px - source_offset_px, grid_px, cumulative, left=0.0, right=1.0)
    at_high = np.interp(interval_high_px - source_offset_px, grid_px, cumulative, left=0.0, right=1.0)
    return float(at_high - at_low)


def pixel_profile(
    blur: EmpiricalBlur,
    position_px: float,
    dilation: float,
    source_offset_px: float,
    pixel_centres_px: np.ndarray,
    spline: CubicSpline | None = None,
) -> np.ndarray:
    """Give the light one star puts into each pixel across the streak.

    Parameters
    ----------
    blur : `EmpiricalBlur`
        The measured blur.
    position_px : `float`
        Distance along the streak from the zero-order star, in pixels.
    dilation : `float`
        How much to stretch the measured shape.
    source_offset_px : `float`
        Where the star's streak is, in pixels.
    pixel_centres_px : `numpy.ndarray`
        The centre of each pixel, in the same coordinates.
    spline : `scipy.interpolate.CubicSpline`, optional
        The curve from `_profile_spline` for this blur and position, when
        the caller has already built it.

    Returns
    -------
    profile : `numpy.ndarray`
        The fraction of the star's light in each pixel, read from the
        measured shape at the pixel centres.
    """
    # The measured profile is already the light that fell in each whole pixel,
    # so it is read at the pixel centres, not integrated over the pixel again
    # (integrating twice widened the core: with it, a true stretch of 1.10 was
    # fitted as 1.03 in the tests).
    return (
        _evaluate_profile(
            blur,
            position_px,
            (np.asarray(pixel_centres_px, dtype=float) - source_offset_px) / dilation,
            spline,
        )
        / dilation
    )


def sky_aware_neighbor_wing_flux(
    blur: EmpiricalBlur,
    dilation: float,
    positions_px: np.ndarray,
    neighbor_box_flux: np.ndarray,
    neighbor_box_half_width_px: np.ndarray,
    neighbor_offset_px: np.ndarray,
    target_box_half_width_px: np.ndarray,
    sky_scatter_px: float,
) -> np.ndarray:
    """Work out a neighbour's light left in the target's box after the sky.

    The spectrum extractor measures the sky in two strips beside the box and
    takes it off every sample. A bright neighbour's wing also falls in those
    strips, so part of its light is taken off with the sky. This function
    finds the neighbour's light in the box from the measured blur alone, and
    then takes off the sky level the extractor
    would have used (`measure_sky` in `spectrum_extractor`: the mean of the two
    strips, or the lower one when they differ by more than
    `SKY_CONTAMINATION_SIGMA` times the noise of their difference).

    Parameters
    ----------
    blur : `EmpiricalBlur`
        The measured blur.
    dilation : `float`
        How much to stretch the measured shape.
    positions_px : `numpy.ndarray`
        Distance along the streak from the zero-order star at each sample.
    neighbor_box_flux : `numpy.ndarray`
        The neighbour's sky-subtracted box flux at each sample.
    neighbor_box_half_width_px : `numpy.ndarray`
        Half-width of the neighbour's box at each sample, in pixels.
    neighbor_offset_px : `numpy.ndarray`
        Where the neighbour's streak is across the streak at each sample,
        measured from the target's streak.
    target_box_half_width_px : `numpy.ndarray`
        Half-width of the target's box at each sample.
    sky_scatter_px : `float`
        The scatter of single pixels of sky near the target, in the units of
        the box flux. It sets how big a difference between the two strips
        counts as contamination.

    Returns
    -------
    wing_flux : `numpy.ndarray`
        The neighbour's light that stays in the target's box at each sample.
        It can be negative where the sky level taken off is larger than the
        light in the box.
    """
    sky_band_width_px = resolve(SKY_BAND_WIDTH_PX).value
    sky_band_gap_px = resolve(SKY_BAND_GAP_PX).value
    sample_count = positions_px.size
    places = np.linspace(0, sample_count - 1, _SKY_AWARE_PLACE_COUNT).astype(int)
    strip_noise_limit = (
        resolve(SKY_CONTAMINATION_SIGMA).value
        * MEDIAN_STANDARD_ERROR_FACTOR
        * np.sqrt(2.0 / sky_band_width_px)
        * sky_scatter_px
    )
    lower_strip, upper_strip, inside_target, inside_neighbor = [], [], [], []
    for place in places:
        position = float(positions_px[place])
        offset = float(neighbor_offset_px[place])
        nearest_edge = int(np.ceil(target_box_half_width_px[place])) + sky_band_gap_px
        lower_pixels = np.arange(-(nearest_edge + sky_band_width_px), -nearest_edge, dtype=float)
        upper_pixels = np.arange(nearest_edge + 1, nearest_edge + sky_band_width_px + 1, dtype=float)
        spline = _profile_spline(blur, position)
        lower_strip.append(np.median(pixel_profile(blur, position, dilation, offset, lower_pixels, spline)))
        upper_strip.append(np.median(pixel_profile(blur, position, dilation, offset, upper_pixels, spline)))
        grid_px, cumulative = _cumulative_light(blur, position, dilation)
        half_width = float(target_box_half_width_px[place])
        inside_target.append(_fraction_between(grid_px, cumulative, offset, -half_width, half_width))
        neighbor_half_width = float(neighbor_box_half_width_px[place])
        inside_neighbor.append(
            _fraction_between(
                grid_px, cumulative, offset, offset - neighbor_half_width, offset + neighbor_half_width
            )
        )
    samples = np.arange(sample_count)
    total_light = np.nan_to_num(neighbor_box_flux) / np.maximum(
        np.interp(samples, places, inside_neighbor), 1e-6
    )
    lower_level = total_light * np.interp(samples, places, lower_strip)
    upper_level = total_light * np.interp(samples, places, upper_strip)
    sky_level = np.where(
        np.abs(upper_level - lower_level) > strip_noise_limit,
        np.minimum(lower_level, upper_level),
        0.5 * (lower_level + upper_level),
    )
    return (
        total_light * np.interp(samples, places, inside_target) - 2.0 * target_box_half_width_px * sky_level
    )
