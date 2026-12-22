"""Purpose: Measure the noise of a stack's empty sky the way a star is read.

Description: The camera model (`PixelNoiseModel`) knows the photon noise and
the read noise of a stack of `N` frames that all count the same. A real stack
is noisier, for two reasons the model cannot know from the header:

1. The stacker gives sharper frames more weight, so the noise falls as if
   there were fewer than `N` frames. With weights `w` the effective count is
   ``sum(w)**2 / sum(w**2)``, which for the spectral stacks of this library is
   0.4 to 0.8 of `N`.
2. The empty sky is not empty. The trails of stars too faint to see cross it
   and add their own unevenness, which does not average away with more frames.

Two exposure groups of one target, lined up on the stars, share the second
part. On the Navi and M 27 stacks about a quarter to a third of the scatter
was shared, at the offset of the stars and not at the offset of the sensor
(measured 2026-12-21), so it is on the sky and not a fixed pattern of the
camera.

Both parts are in the empty sky of the same stack. So this module reads
strips of empty sky with the extractor itself, sky bands included, and
compares their scatter from row to row with the variance the camera model
predicts. (The text says "row" for one line across the trail.) What is missing
becomes `PixelNoiseModel.excess_variance`, a variance for each pixel that is
added to the photon and read noise.

The same strips show how much of the noise neighboring rows share. Lining up
the frames blends neighboring pixels, so a row and the next one are not
independent. The correlations go into `PixelNoiseModel.row_correlation`.

The excess is never below zero. Lining up the frames also smooths the pixels,
which lowers their noise, so a stack of equal frames can be a little quieter
than the camera model says. The error bars then keep the camera's noise, which
is a little too large (at most 8% on 15 spectral stacks).

Known limits (measured 2026-12-21 on 15 spectral stacks):

* A star much brighter than the sky. A weighted frame's photon noise is raised
  like its read noise, but the excess is measured at the brightness of the sky
  and does not grow with the star's light. The error can be up to about 1.5
  times too small: the square root of `N` over the effective count.
* A mean of many samples. The correlation stops at a few rows, but unseen
  trails also change slowly along a strip. A mean of 3 samples is right within
  about 25%. A mean of 28 still scatters up to 2.6 times its error on the
  crowded stacks (Albireo, M 27), and 0.7 to 1.9 times on most others.
* A crowded place. The strips are the emptiest places of the image, and a star
  elsewhere has more unseen trails under it (M 57: errors 1.2 times too small).
* The width of a resolution element is an open question: the trail's width
  gives about 29 Angstroms, the stored line spread 44 to 148. A
  signal-to-noise per element depends on which one is used.
"""

import logging
from dataclasses import replace

import numpy as np
from scipy.ndimage import uniform_filter

from astrometricslib.pipelines.spectroscopy.pre_processing.intensity_variance import PixelNoiseModel
from astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor import SpectrumExtractor
from astrometricslib.utilities.robust_statistics import robust_sigma

logger = logging.getLogger(__name__)

# The shape of a strip. The half-width is the median reading box of the faint
# stars on 15 spectral stacks (2.3 to 2.8 pixels; 3.5 on one). The length is
# about half a trail, enough rows for a scatter good to about 8%.
_STRIP_HALF_WIDTH_PX = 2.5
_STRIP_LENGTH_PX = 200
# How far a strip's sky bands reach from its middle: the box, the gap and the
# band, rounded up.
_STRIP_REACH_PX = 18

# How many strips are read, out of how many random places, and the fewest
# that give a trustworthy median. Forty strips give the scatter to about 2%.
_STRIP_COUNT = 40
_CANDIDATE_COUNT = 20_000
_MINIMUM_STRIP_COUNT = 15

# A place is lit when the image, averaged over this many pixels a side, stands
# this many times its own scatter from the median. A strip may hold at most
# this share of lit pixels.
_SMOOTHING_PX = 9
_LIT_SIGMA = 4.0
_MAXIMUM_LIT_FRACTION = 0.08

# Rows this far apart are taken to share no noise, and the correlation is
# measured up to one row less. On 15 stacks the scatter stops growing at 3 to 5
# rows (measured 2026-12-21).
_INDEPENDENT_ROWS = 5


def _empty_strips(lines: np.ndarray) -> list[tuple[int, int]]:
    """Find the emptiest places of an image for the strips.

    Parameters
    ----------
    lines : `numpy.ndarray`
        The image, turned so that each row is one line across the trails.

    Returns
    -------
    strips : `list` [`tuple` [`int`, `int`]]
        The first row and the middle column of each strip, or an empty list
        when the image has too few empty places. The same image always gives
        the same strips.
    """
    height, width = lines.shape
    if height <= _STRIP_LENGTH_PX or width <= 2 * _STRIP_REACH_PX:
        return []
    smooth = uniform_filter(np.nan_to_num(lines), _SMOOTHING_PX)
    level = float(np.median(smooth))
    is_lit = np.abs(smooth - level) > _LIT_SIGMA * robust_sigma(smooth.ravel())
    lit_total = np.pad(is_lit.astype(float), ((1, 0), (1, 0))).cumsum(axis=0).cumsum(axis=1)
    random = np.random.default_rng(0)
    first_row = random.integers(0, height - _STRIP_LENGTH_PX, _CANDIDATE_COUNT)
    column = random.integers(_STRIP_REACH_PX, width - _STRIP_REACH_PX, _CANDIDATE_COUNT)
    last_row, low, high = first_row + _STRIP_LENGTH_PX, column - _STRIP_REACH_PX, column + _STRIP_REACH_PX
    lit_fraction = (
        lit_total[last_row, high]
        - lit_total[first_row, high]
        - lit_total[last_row, low]
        + lit_total[first_row, low]
    ) / (_STRIP_LENGTH_PX * 2 * _STRIP_REACH_PX)
    # A stable sort keeps places that are equally empty in random order.
    chosen = np.argsort(lit_fraction, kind="stable")[:_STRIP_COUNT]
    chosen = chosen[lit_fraction[chosen] <= _MAXIMUM_LIT_FRACTION]
    return [(int(first_row[index]), int(column[index])) for index in chosen]


def _scatter_against_prediction(flux: np.ndarray, variance: np.ndarray) -> np.ndarray:
    """Compare a strip's scatter with its predicted variance.

    For rows `k` apart the difference ``2 * f[i] - f[i - k] - f[i + k]`` does
    not see a slope along the strip. Its variance, divided by the sum its three
    predicted variances give for independent rows, is
    ``R * (1 - 4/3 * rho_k + 1/3 * rho_2k)`` with `R` the true over the
    predicted variance and `rho` the correlation of rows.

    Parameters
    ----------
    flux, variance : `numpy.ndarray`
        The reading of each row of the strip and its predicted variance.

    Returns
    -------
    ratios : `numpy.ndarray`
        That ratio for `k` from 1 to `_INDEPENDENT_ROWS`.
    """
    ratios = []
    for lag in range(1, _INDEPENDENT_ROWS + 1):
        difference = 2.0 * flux[lag:-lag] - flux[: -2 * lag] - flux[2 * lag :]
        predicted = 4.0 * variance[lag:-lag] + variance[: -2 * lag] + variance[2 * lag :]
        ratios.append(robust_sigma(difference / np.sqrt(predicted)) ** 2)
    return np.array(ratios)


def _row_correlation(ratios: np.ndarray) -> tuple[float, ...]:
    """Solve the scatter ratios for the correlation of rows.

    Parameters
    ----------
    ratios : `numpy.ndarray`
        The ratios of `_scatter_against_prediction`. The last one is `R`.

    Returns
    -------
    correlation : `tuple` [`float`]
        The correlation of rows 1, 2, ... apart, each from 0 to 1.
    """
    correlation = np.zeros(2 * _INDEPENDENT_ROWS)
    for lag in range(_INDEPENDENT_ROWS - 1, 0, -1):
        value = 0.75 * (1.0 - ratios[lag - 1] / ratios[-1] + correlation[2 * lag] / 3.0)
        correlation[lag] = min(max(value, 0.0), 1.0)
    return tuple(float(value) for value in correlation[1:_INDEPENDENT_ROWS])


def add_empty_sky_noise(model: PixelNoiseModel, data: np.ndarray, is_horizontal: bool) -> PixelNoiseModel:
    """Add the noise the camera model misses, measured on the empty sky.

    Parameters
    ----------
    model : `PixelNoiseModel`
        The camera model of the image.
    data : `numpy.ndarray`
        The image.
    is_horizontal : `bool`
        `True` when the spectra run left to right.

    Returns
    -------
    model : `PixelNoiseModel`
        The model with `excess_variance` and `row_correlation` set, or the
        model as it was when the image is too small or too crowded to measure
        its sky. The excess is never below zero.
    """
    lines = np.asarray(data, dtype=float)
    if lines.ndim != 2:
        return model
    if is_horizontal:
        lines = lines.T
    strips = _empty_strips(lines)
    if len(strips) >= _MINIMUM_STRIP_COUNT:
        turned_model = model
        if is_horizontal and model.variance_scale is not None:
            turned_model = replace(model, variance_scale=model.variance_scale.T)
        extractor = SpectrumExtractor(radius=round(_STRIP_HALF_WIDTH_PX), noise_model=turned_model)
        ratios, pixel_variances = [], []
        for first_row, column in strips:
            rows = range(first_row, first_row + _STRIP_LENGTH_PX)
            readings = np.array([
                extractor._measure_aperture(lines, row, float(column), _STRIP_HALF_WIDTH_PX, False)
                for row in rows
            ])
            flux, variance = readings[:, 0], readings[:, 1]
            if np.isfinite(readings).all() and (variance > 0).all():
                sky = max(float(np.median(lines[rows.start : rows.stop, column])), 0.0)
                ratios.append(_scatter_against_prediction(flux, variance))
                pixel_variances.append(model.poisson_coefficient * sky + model.read_variance)
        if len(ratios) >= _MINIMUM_STRIP_COUNT:
            typical = np.median(np.array(ratios), axis=0)
            pixel_variance = float(np.median(pixel_variances))
            if typical[-1] > 0:
                excess = max(float(typical[-1]) - 1.0, 0.0) * pixel_variance
                correlation = _row_correlation(typical)
                logger.info(
                    "Empty sky of the image: the noise of a reading is %.2f times the camera model's; "
                    "neighboring rows share noise with correlations %s.",
                    float(np.sqrt(typical[-1])),
                    [round(value, 2) for value in correlation],
                )
                return replace(model, excess_variance=excess, row_correlation=correlation)
    logger.info(
        "The noise of the empty sky could not be measured on this image (too small or too crowded); "
        "the error bars of its spectra hold the camera's noise only."
    )
    return model
