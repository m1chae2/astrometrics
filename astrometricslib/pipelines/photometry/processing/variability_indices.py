"""Variability indices, a noise model of the field, and the candidate rule.

The photometry pipeline asks whether a star's light curve changes by more
than its measurement noise explains. The coefficient of variation (CV, the
standard deviation over the mean) cannot answer that: it grows for faint
stars simply because their measurements are noisier, so faint stars fill
the flagged set. This module adds three things.

1. A noise model of the field (`NoiseModel`). It gives the scatter that a
   constant star of a given brightness shows in this field, found from the
   field's own stars, in bins of equal width in magnitude, so that a
   field of tens of thousands of mostly faint stars still gives the right
   scatter for its bright stars.
2. Three indices per star, each in a fixed unit:

   * ``excess_scatter``: measured scatter over the scatter the noise model
     expects at the star's brightness. No unit. A constant star is near 1.
   * ``reduced_chi_square``: the sum of squared deviations from the star's
     weighted mean, in units of each point's error, divided by the number
     of points minus one. No unit. A constant star with correct errors is
     near 1.
   * ``stetson_j``: the Stetson (1996) J index, which multiplies the
     deviations of neighbouring points. Noise averages out of those
     products and a smooth change adds up. No unit. A constant star is
     near 0.

3. The candidate rule (`assess_variability`): a star is a candidate when its
   reduced chi-square, its Stetson J and its excess scatter all exceed a
   threshold and its false discovery q-value (`benjamini_hochberg`, from the
   chi-square false alarm probability, `false_alarm_probability`) is below
   `FALSE_DISCOVERY_LEVEL`. A star with a `not_judged_reason` (see
   `instrumental_artifacts`) keeps its indices but is never a candidate.
   The thresholds on chi-square and J are
   calibrated from the field. The one on excess scatter is fixed. The
   chi-square and J use the propagated error of each point, raised to the
   noise-model level when the propagated errors are smaller than the scatter
   the field's constant stars show (see `scaled_errors`).

Limits: the noise model assumes that most stars in each brightness bin are
constant. Judge the whole measured field at once, not only the stars to keep:
the model and the thresholds then rest on the many stars of each brightness.
A field with fewer than `MINIMUM_STARS_FOR_NOISE_MODEL` stars with usable
light curves has no model, and the caller falls back to the CV cutoff.

Reference: Stetson, P. B. 1996, PASP, 108, 851, "On the Automatic
Determination of Light-Curve Parameters for Cepheid Variables".
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from scipy.stats import chi2, false_discovery_control

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.tuned_parameter import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.utilities.robust_statistics import robust_sigma

# Converts a fractional flux change to magnitudes: 2.5 / ln(10) = 1.0857.
MAGNITUDES_PER_FRACTION = 2.5 / math.log(10.0)

# The fewest usable points a light curve needs for the indices. Stetson J
# multiplies neighbouring points and the chi-square has n - 1 degrees of
# freedom, so a handful of points say little.
MINIMUM_POINTS_FOR_INDICES = TunedParameter(
    name="photometry.minimum_points_for_indices",
    default=5,
    unit="points",
    description="Fewest usable points a light curve needs for the variability indices.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="PHO-D10",
)

# The fewest stars the noise model needs. Each bin of the model holds at
# least `MINIMUM_STARS_PER_NOISE_BIN` stars, and the model has at least two
# bins so that it can follow a trend with brightness.
MINIMUM_STARS_PER_NOISE_BIN = TunedParameter(
    name="photometry.minimum_stars_per_noise_bin",
    default=10,
    unit="stars",
    description="Fewest stars in each brightness bin of the noise model.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="PHO-06",
)
MINIMUM_STARS_FOR_NOISE_MODEL = 2 * resolve(MINIMUM_STARS_PER_NOISE_BIN).value

# The width of a brightness bin of the noise model. The typical scatter of
# a constant star rises by a factor of 1.26 (the bright, photon-noise
# regime, where it follows the flux to the power -1/2) to 1.6 (the faint
# regime) for every 0.5 mag. The model interpolates the logarithm of the
# scatter between bin centres, so a bin this wide follows the curve to a few
# percent, and the median of one bin is not blurred by the trend. The bins
# have equal width in magnitude, not equal star count, because a field of
# tens of thousands of stars is mostly faint: bins of equal count would
# put the bright stars in the same bin as thousands of faint ones.
NOISE_BIN_WIDTH_MAG = TunedParameter(
    name="photometry.noise_bin_width_mag",
    default=0.5,
    unit="mag",
    description="Width of a brightness bin of the noise model.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="PHO-06",
)

# A star is a candidate only when it scatters at least this many times the
# scatter expected at its brightness. A design value: 1.5 is a 50 percent
# excess, large enough that the ordinary spread of the measured scatter of a
# constant star (about 1 / sqrt(2 (n - 1)), 10 to 20 percent for 25 to 50
# points) rarely reaches it.
EXCESS_SCATTER_THRESHOLD = TunedParameter(
    name="photometry.excess_scatter_threshold",
    default=1.5,
    unit="ratio",
    description=("How many times the scatter expected at its brightness a star must show to be a candidate."),
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="PHO-06",
)

# The number of robust standard deviations above the field's median at
# which the chi-square and J thresholds sit. 2.326 is the one-sided 99th
# percentile of a normal distribution.
CALIBRATION_SIGMAS = TunedParameter(
    name="photometry.calibration_sigmas",
    default=2.326,
    unit="sigma",
    description=(
        "Robust standard deviations above the field's median at which the chi-square and J thresholds sit."
    ),
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="PHO-06",
)

# A candidate must also have a false discovery q-value (see
# `benjamini_hochberg`) below this level: about 1 in 100 of the stars the
# rule accepts may be false when the errors are right and the noise is
# independent. A design value; it is the level journals usually ask for and
# has been measured only on the synthetic fields (see the README).
FALSE_DISCOVERY_LEVEL = TunedParameter(
    name="photometry.false_discovery_level",
    default=0.01,
    unit="probability",
    description="Largest false discovery q-value a candidate may have.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="PHO-07",
)


@dataclass(frozen=True)
class NoiseModel:
    """The scatter a constant star shows in this field, by brightness.

    The model is a curve through the median scatter of the field's stars in
    bins of equal width in magnitude (`fit_noise_model`). Between bin
    centres it interpolates the logarithm of the scatter linearly in
    magnitude. Brighter than the
    brightest bin it stays flat. Fainter than the faintest bin it continues
    with the slope of the last two bins, and never falls.

    Attributes
    ----------
    magnitudes : `tuple` [`float`]
        The median instrumental magnitude of each bin, brightest first.
    rms_mag : `tuple` [`float`]
        The median scatter of each bin, in magnitudes, never below the
        fit that rises (or stays level) with magnitude.
    star_counts : `tuple` [`int`]
        The number of stars in each bin.
    """

    magnitudes: tuple[float, ...]
    rms_mag: tuple[float, ...]
    star_counts: tuple[int, ...]

    def expected_rms_mag(self, magnitude: float) -> float:
        """Give the scatter a constant star of this brightness shows.

        Parameters
        ----------
        magnitude : `float`
            The star's mean instrumental magnitude.

        Returns
        -------
        rms_mag : `float`
            The expected scatter, in magnitudes.
        """
        mags, rms = self.magnitudes, self.rms_mag
        if len(mags) == 1 or magnitude <= mags[0]:
            return rms[0]
        if magnitude >= mags[-1]:
            slope = max(0.0, (math.log(rms[-1]) - math.log(rms[-2])) / max(mags[-1] - mags[-2], 1e-6))
            return float(rms[-1] * math.exp(slope * (magnitude - mags[-1])))
        return float(math.exp(np.interp(magnitude, mags, np.log(rms))))


def split_by_brightness(magnitudes: np.ndarray, width: float, minimum_stars: int) -> list[np.ndarray]:
    """Cut stars, sorted by magnitude, into bins of equal width in magnitude.

    A bin that would hold fewer than `minimum_stars` stars is joined to the
    next fainter bin, so a sparse bright end gives one wide bin. A short
    last bin is joined to the one before it. When that leaves a single bin,
    the stars are cut into two bins of equal count instead.

    Parameters
    ----------
    magnitudes : `numpy.ndarray`
        The magnitudes, sorted from bright to faint, at least
        ``2 * minimum_stars`` of them.
    width : `float`
        The bin width, in magnitudes.
    minimum_stars : `int`
        The fewest stars in a bin.

    Returns
    -------
    groups : `list` [`numpy.ndarray`]
        The index range of each bin, brightest first.
    """
    bin_numbers = np.floor(magnitudes / width).astype(np.int64)
    ends = np.append(np.flatnonzero(np.diff(bin_numbers)) + 1, magnitudes.size)
    bounds: list[int] = []
    start = 0
    for end in ends.tolist():
        if end - start >= minimum_stars:
            bounds.append(end)
            start = end
    if start < magnitudes.size:
        if bounds:
            bounds[-1] = magnitudes.size
        else:
            bounds = [magnitudes.size]
    if len(bounds) < 2:
        bounds = [magnitudes.size // 2, magnitudes.size]
    starts = [0, *bounds[:-1]]
    return [np.arange(first, last) for first, last in zip(starts, bounds, strict=True)]


def rise_with_magnitude(values: np.ndarray, weights: np.ndarray) -> np.ndarray:
    """Make a curve rise or stay level, with the least change to it.

    This is the pool-adjacent-violators fit: whenever a value is lower than
    the one before it, the two are replaced by their weighted mean, and the
    pooling continues backward until the curve rises. It works on the
    logarithm of the scatter, so a pooled value is a weighted geometric
    mean. A bin of few stars, whose median is noisy, moves more than a bin
    of many stars. A running maximum would instead let one noisy bright bin
    lift every fainter bin.

    Parameters
    ----------
    values : `numpy.ndarray`
        The value of each bin, brightest first.
    weights : `numpy.ndarray`
        The weight of each bin, above zero (here the star count).

    Returns
    -------
    fitted : `numpy.ndarray`
        The values made non-decreasing.
    """
    pooled_values: list[float] = []
    pooled_weights: list[float] = []
    pooled_sizes: list[int] = []
    for value, weight in zip(values.tolist(), weights.tolist(), strict=True):
        pooled_values.append(value)
        pooled_weights.append(weight)
        pooled_sizes.append(1)
        while len(pooled_values) > 1 and pooled_values[-2] > pooled_values[-1]:
            total = pooled_weights[-2] + pooled_weights[-1]
            pooled_values[-2] = (
                pooled_values[-2] * pooled_weights[-2] + pooled_values[-1] * pooled_weights[-1]
            ) / total
            pooled_weights[-2] = total
            pooled_sizes[-2] += pooled_sizes[-1]
            del pooled_values[-1], pooled_weights[-1], pooled_sizes[-1]
    return np.repeat(np.asarray(pooled_values), pooled_sizes)


def fit_noise_model(instrumental_magnitudes: Sequence[float], rms_mag: Sequence[float]) -> NoiseModel | None:
    """Fit the field's scatter-against-brightness curve.

    The stars are sorted by magnitude and cut into bins of equal width,
    `NOISE_BIN_WIDTH_MAG`, with at least `MINIMUM_STARS_PER_NOISE_BIN` stars
    each (`split_by_brightness`). The median scatter of each bin is robust
    against the few variable stars the field holds. A fit that rises or stays
    level with magnitude (`rise_with_magnitude`) lifts a bin whose median
    fell below it, which is noise in a bin of few stars. A bin whose median
    is above the fit keeps its own level: the stars there scatter more than
    fainter ones, as the brightest, saturated stars do, and they are judged
    against each other, not against the fainter stars.

    A field of tens of thousands of stars holds mostly faint ones. Bins of
    equal star count would then put each bright star in a bin with
    thousands of faint ones, and the curve would sit far above the scatter
    of the bright stars, which no bright variable could exceed. Bins of
    equal width follow the curve at every brightness.

    Parameters
    ----------
    instrumental_magnitudes : `Sequence` [`float`]
        Each star's mean instrumental magnitude, ``-2.5 log10`` of its
        mean flux in ADU per second.
    rms_mag : `Sequence` [`float`]
        Each star's measured scatter, in magnitudes.

    Returns
    -------
    model : `NoiseModel` or `None`
        The fitted curve, or `None` when fewer than
        `MINIMUM_STARS_FOR_NOISE_MODEL` stars have a finite positive scatter.
    """
    bin_width = resolve(NOISE_BIN_WIDTH_MAG).value
    minimum_stars_per_noise_bin = resolve(MINIMUM_STARS_PER_NOISE_BIN).value
    mags = np.asarray(instrumental_magnitudes, dtype=float)
    rms = np.asarray(rms_mag, dtype=float)
    keep = np.isfinite(mags) & np.isfinite(rms) & (rms > 0.0)
    mags, rms = mags[keep], rms[keep]
    if mags.size < MINIMUM_STARS_FOR_NOISE_MODEL:
        return None
    order = np.argsort(mags)
    mags, rms = mags[order], rms[order]
    groups = split_by_brightness(mags, bin_width, minimum_stars_per_noise_bin)
    centres = tuple(float(np.median(mags[group])) for group in groups)
    counts = np.array([group.size for group in groups], dtype=float)
    log_medians = np.log([float(np.median(rms[group])) for group in groups])
    medians = np.exp(np.maximum(log_medians, rise_with_magnitude(log_medians, counts)))
    return NoiseModel(
        centres, tuple(float(value) for value in medians), tuple(int(count) for count in counts)
    )


def reduced_chi_square(values: Sequence[float], errors: Sequence[float]) -> float:
    """Measure how far a light curve is from constant, in units of its errors.

    The constant is the error-weighted mean of the values. The result is
    ``sum(((x_i - mean) / sigma_i)**2) / (n - 1)``. For a constant star
    with correct errors it averages 1. Larger means more change than the
    errors explain.

    Parameters
    ----------
    values : `Sequence` [`float`]
        The brightness values.
    errors : `Sequence` [`float`]
        The 1-sigma error of each value, same unit, all above zero.

    Returns
    -------
    chi_square : `float`
        The reduced chi-square, with ``n - 1`` degrees of freedom.
    """
    x = np.asarray(values, dtype=float)
    sigma = np.asarray(errors, dtype=float)
    weights = 1.0 / sigma**2
    mean = float(np.sum(weights * x) / np.sum(weights))
    return float(np.sum(((x - mean) / sigma) ** 2) / (x.size - 1))


def stetson_j(values: Sequence[float], errors: Sequence[float]) -> float:
    """Measure how much neighbouring points change together (Stetson 1996).

    Each point gets a normalized residual
    ``delta_i = sqrt(n / (n - 1)) * (x_i - mean) / sigma_i``, with the
    error-weighted mean. For each pair of consecutive points the product
    ``P = delta_i * delta_(i+1)`` is taken, and the index is the average of
    ``sign(P) * sqrt(|P|)`` over the ``n - 1`` pairs (every pair has weight
    1; Stetson's weights for unevenly spaced times are not used). Noise
    gives products of random sign, so the index stays near 0. A smooth
    change gives products that are mostly positive, so the index is
    positive. A single bad point gives two products of opposite sign and
    adds little. The square root keeps one very large product from
    dominating.

    Parameters
    ----------
    values : `Sequence` [`float`]
        The brightness values in time order.
    errors : `Sequence` [`float`]
        The 1-sigma error of each value, same unit, all above zero.

    Returns
    -------
    index : `float`
        The J index. About 0 for a constant star, positive for a
        correlated change, and negative for a series that alternates.

    References
    ----------
    Stetson, P. B. 1996, PASP, 108, 851.
    """
    x = np.asarray(values, dtype=float)
    sigma = np.asarray(errors, dtype=float)
    count = x.size
    weights = 1.0 / sigma**2
    mean = float(np.sum(weights * x) / np.sum(weights))
    delta = math.sqrt(count / (count - 1)) * (x - mean) / sigma
    products = delta[:-1] * delta[1:]
    return float(np.mean(np.sign(products) * np.sqrt(np.abs(products))))


@dataclass(frozen=True)
class VariabilityThresholds:
    """The three thresholds of the candidate rule, for one field.

    Attributes
    ----------
    reduced_chi_square : `float`
        A candidate's reduced chi-square must exceed this.
    stetson_j : `float`
        A candidate's Stetson J must exceed this.
    excess_scatter : `float`
        A candidate's excess scatter must exceed this.
    """

    reduced_chi_square: float
    stetson_j: float
    excess_scatter: float


def calibrate_thresholds(
    chi_squares: Sequence[float],
    stetson_js: Sequence[float],
    sigmas: float | None = None,
) -> VariabilityThresholds:
    """Set the chi-square and J thresholds from the field's own stars.

    Both thresholds are the field's median plus `sigmas` robust standard
    deviations (1.4826 times the median absolute deviation, which a few
    variable stars barely move). The chi-square is measured as its
    logarithm, because its spread is proportional to its level. This
    absorbs a field whose errors are mis-scaled (for example, an assumed
    gain): all its chi-squares are high together, and the threshold rises
    with them. The excess-scatter threshold is the fixed
    `EXCESS_SCATTER_THRESHOLD`.

    Parameters
    ----------
    chi_squares : `Sequence` [`float`]
        The reduced chi-square of every star in the field.
    stetson_js : `Sequence` [`float`]
        The Stetson J of every star in the field.
    sigmas : `float`, optional
        How many robust standard deviations above the median.

    Returns
    -------
    thresholds : `VariabilityThresholds`
        The thresholds.
    """
    excess_scatter_threshold = resolve(EXCESS_SCATTER_THRESHOLD).value
    if sigmas is None:
        sigmas = resolve(CALIBRATION_SIGMAS).value
    log_chi = np.log10(np.maximum(np.asarray(chi_squares, dtype=float), 1e-6))
    j_values = np.asarray(stetson_js, dtype=float)
    chi_threshold = 10.0 ** (float(np.median(log_chi)) + sigmas * robust_sigma(log_chi))
    j_threshold = float(np.median(j_values)) + sigmas * robust_sigma(j_values)
    return VariabilityThresholds(chi_threshold, j_threshold, excess_scatter_threshold)


def variability_score(
    chi_square: float, j_index: float, excess_scatter: float, thresholds: VariabilityThresholds
) -> float:
    """Combine the three indices into one score for ranking.

    The score is the smaller of the chi-square and the excess scatter, each
    divided by its threshold. Stetson J acts as a veto: when it does not
    exceed its threshold, the score is capped at 1. The score is above 1
    exactly when the star passes all three thresholds, so ranking by the
    score and selecting by the rule agree. Stetson J does not enter the
    ranking itself, because dividing it into the minimum lowers the AUC on
    the synthetic fields (see the README), while its veto still keeps
    isolated bad points from making a candidate.

    Parameters
    ----------
    chi_square : `float`
        The star's reduced chi-square.
    j_index : `float`
        The star's Stetson J.
    excess_scatter : `float`
        The star's excess scatter.
    thresholds : `VariabilityThresholds`
        The field's thresholds.

    Returns
    -------
    score : `float`
        The score. Above 1 for a candidate.
    """
    score = min(chi_square / thresholds.reduced_chi_square, excess_scatter / thresholds.excess_scatter)
    return score if j_index > thresholds.stetson_j else min(score, 1.0)


# The smallest false alarm probability reported: the smallest positive normal
# double. A real tail smaller than this is reported as this.
MINIMUM_PROBABILITY = float(np.finfo(float).tiny)


def field_error_scale(chi_squares: Sequence[float]) -> float:
    """Find how much the field's error bars must be stretched to be honest.

    Most stars in a field are constant, so their reduced chi-squares sit at
    the level of the errors' scale: 1 when the errors are right, above 1 when
    the errors are too small (an assumed gain, say). The median of the field
    is therefore a robust estimate of that scale. It is never taken below 1,
    so a field with errors that are too large is not made more significant
    than its own errors say.

    Parameters
    ----------
    chi_squares : `Sequence` [`float`]
        The reduced chi-square of every star in the field.

    Returns
    -------
    scale : `float`
        The median reduced chi-square of the field, at least 1.
    """
    return max(1.0, float(np.median(np.asarray(chi_squares, dtype=float))))


def false_alarm_probabilities(
    reduced_chi_squares: Sequence[float], points: Sequence[int], scale: float
) -> np.ndarray:
    """Find the false alarm probability of many stars in one call.

    The chi-square of a constant star with independent Gaussian errors follows
    the chi-square distribution with ``points - 1`` degrees of freedom. The
    answer is its upper tail beyond the star's own chi-square, which is the
    reduced value times the degrees of freedom, divided by the field's error
    scale (`field_error_scale`). One vectorized call is much faster than one
    call per star on a field of tens of thousands of stars.

    Parameters
    ----------
    reduced_chi_squares : `Sequence` [`float`]
        The reduced chi-square of each star.
    points : `Sequence` [`int`]
        How many points each star's light curve has.
    scale : `float`
        The field's error scale (1.0 for none).

    Returns
    -------
    probabilities : `numpy.ndarray`
        The false alarm probability of each star, from `MINIMUM_PROBABILITY`
        to 1. 1.0 for a light curve with fewer than two points.
    """
    chi_squares = np.asarray(reduced_chi_squares, dtype=float)
    degrees_of_freedom = np.asarray(points, dtype=float) - 1.0
    usable = degrees_of_freedom >= 1.0
    tails = np.ones(chi_squares.shape)
    tails[usable] = chi2.sf(
        chi_squares[usable] * degrees_of_freedom[usable] / scale, degrees_of_freedom[usable]
    )
    # Below `MINIMUM_PROBABILITY` the tail underflows to exactly 0, which would
    # read as "cannot happen". On M 13 (2026-10-11), 4 of 16 accepted stars
    # did. The probability is reported as no smaller than this instead.
    return np.where(usable, np.maximum(tails, MINIMUM_PROBABILITY), 1.0)


def false_alarm_probability(reduced_chi_square_value: float, points: int, scale: float = 1.0) -> float:
    """Find the chance that a constant star scatters this much by noise alone.

    This is `false_alarm_probabilities` for one star.

    Parameters
    ----------
    reduced_chi_square_value : `float`
        The star's reduced chi-square.
    points : `int`
        How many points the light curve has.
    scale : `float`, optional
        The field's error scale.

    Returns
    -------
    probability : `float`
        The false alarm probability, from `MINIMUM_PROBABILITY` to 1. 1.0 for
        a light curve with fewer than two points.
    """
    return float(false_alarm_probabilities([reduced_chi_square_value], [points], scale)[0])


def benjamini_hochberg(probabilities: Sequence[float]) -> np.ndarray:
    """Turn a field's false alarm probabilities into false discovery q-values.

    Testing many stars at once makes some look significant by chance: at a
    probability of 0.01, one star in a hundred constant ones would pass. The
    Benjamini and Hochberg (1995) step-up rule fixes this. The q-value of a
    star is the smallest false discovery rate at which it is still accepted.
    The q-values are the sorted probabilities times the number of stars
    divided by their rank, made non-decreasing from the largest down
    (`scipy.stats.false_discovery_control`, method ``"bh"``). If any
    probability is NaN, every q-value is NaN.

    Parameters
    ----------
    probabilities : `Sequence` [`float`]
        The false alarm probability of every star in the field.

    Returns
    -------
    q_values : `numpy.ndarray`
        The q-value of each star, in the order given, at most 1.
    """
    values = np.asarray(probabilities, dtype=float)
    if values.size == 0:
        return values
    if np.isnan(values).any():
        # One missing probability makes every q-value undefined, as the
        # running minimum of the rule always did; scipy would raise instead.
        return np.full_like(values, np.nan)
    return np.asarray(false_discovery_control(values, method="bh"), dtype=float)


@dataclass(frozen=True)
class LightCurveSeries:
    """The values and errors of one star that the indices are computed from.

    Attributes
    ----------
    values : `numpy.ndarray`
        The detrended (else normalized) brightness, finite. A faint star in
        a noisy frame can measure at or below zero; that value stays.
    errors : `numpy.ndarray` or `None`
        The 1-sigma error of each value, or `None` when the star has none.
    instrumental_magnitude : `float` or `None`
        ``-2.5 log10`` of the star's mean raw flux in ADU per second, or
        `None` when that mean is not above zero (no magnitude exists).
    rms_mag : `float`
        The scatter of the values, ``1.0857 * std / mean`` (the sample
        standard deviation), in magnitudes.
    error_mag : `float` or `None`
        The median propagated error, ``1.0857 * sigma / x``, in magnitudes,
        over the points above zero (a point at or below zero has no
        magnitude), or `None` without errors or without such points.
    """

    values: np.ndarray
    errors: np.ndarray | None
    instrumental_magnitude: float | None
    rms_mag: float
    error_mag: float | None


def extract_series(star: StellarObject) -> LightCurveSeries | None:
    """Read the series the indices use from a star's light curve.

    The values are ``fluxes_detrended`` when present and
    ``fluxes_normalized`` otherwise, the same series the CV uses. Points
    that are not finite are dropped, together with their errors. A point at
    or below zero is kept: dropping it would bias a faint star's mean
    upward. Errors are used only when there is one per value and every
    kept one is finite and above zero. The series is `None` when its mean is
    not above zero, because the scatter is a fraction of the mean.

    Parameters
    ----------
    star : `StellarObject`
        A star with a light curve.

    Returns
    -------
    series : `LightCurveSeries` or `None`
        The series, or `None` when fewer than `MINIMUM_POINTS_FOR_INDICES`
        finite points remain or their mean is not above zero.
    """
    minimum_points_for_indices = resolve(MINIMUM_POINTS_FOR_INDICES).value
    photometry = star.photometry
    if photometry is None:
        return None
    if photometry.fluxes_detrended:
        raw_values, raw_errors = photometry.fluxes_detrended, photometry.fluxes_detrended_errors
    else:
        raw_values, raw_errors = photometry.fluxes_normalized, photometry.fluxes_normalized_errors
    values = np.asarray(raw_values, dtype=float)
    keep = np.isfinite(values)
    if int(keep.sum()) < minimum_points_for_indices or float(values[keep].mean()) <= 0.0:
        return None
    errors: np.ndarray | None = None
    if len(raw_errors) == values.size:
        candidate = np.asarray(raw_errors, dtype=float)[keep]
        if np.all(np.isfinite(candidate)) and np.all(candidate > 0.0):
            errors = candidate
    values = values[keep]
    mean = float(values.mean())
    rms_mag = MAGNITUDES_PER_FRACTION * float(values.std(ddof=1)) / mean
    error_mag = None
    positive = values > 0.0
    if errors is not None and positive.any():
        error_mag = float(np.median(MAGNITUDES_PER_FRACTION * errors[positive] / values[positive]))
    raw_fluxes = np.asarray(photometry.fluxes, dtype=float)
    raw_fluxes = raw_fluxes[np.isfinite(raw_fluxes)]
    mean_raw_flux = float(raw_fluxes.mean()) if raw_fluxes.size else 0.0
    magnitude = float(-2.5 * math.log10(mean_raw_flux)) if mean_raw_flux > 0.0 else None
    return LightCurveSeries(values, errors, magnitude, rms_mag, error_mag)


def extract_series_of_stars(stars: Sequence[StellarObject]) -> list[LightCurveSeries | None]:
    """Read the series of many stars, the stars of equal length together.

    The answer for each star is the one `extract_series` gives. Stars whose
    series have the same length, with every point finite, are read as one
    matrix, which is far faster than one star at a time (122,565 stars took
    14.7 s one by one in the 2026-12-06 profile of M 27). A star that has a
    point that is not finite, a mean at or below zero, or a series too short
    goes through `extract_series` itself.

    Parameters
    ----------
    stars : `Sequence` [`StellarObject`]
        The stars to read.

    Returns
    -------
    series : `list` [`LightCurveSeries` or `None`]
        One entry per star, in order, `None` where `extract_series` gives
        `None`.
    """
    minimum_points_for_indices = resolve(MINIMUM_POINTS_FOR_INDICES).value
    results: list[LightCurveSeries | None] = [None] * len(stars)
    # A group is the stars with the same number of values, of errors, and of
    # raw fluxes, so that each group's lists make a clean matrix.
    groups: dict[tuple[int, int, int], list[int]] = {}
    for index, star in enumerate(stars):
        photometry = star.photometry
        if photometry is None:
            continue
        if photometry.fluxes_detrended:
            raw_values, raw_errors = photometry.fluxes_detrended, photometry.fluxes_detrended_errors
        else:
            raw_values, raw_errors = photometry.fluxes_normalized, photometry.fluxes_normalized_errors
        count = len(raw_values)
        if count < minimum_points_for_indices:
            continue
        groups.setdefault((count, len(raw_errors), len(photometry.fluxes)), []).append(index)
    for (count, error_count, flux_count), members in groups.items():
        value_lists = []
        error_lists = []
        flux_lists = []
        for index in members:
            photometry = stars[index].photometry
            if photometry.fluxes_detrended:
                value_lists.append(photometry.fluxes_detrended)
                error_lists.append(photometry.fluxes_detrended_errors)
            else:
                value_lists.append(photometry.fluxes_normalized)
                error_lists.append(photometry.fluxes_normalized_errors)
            flux_lists.append(photometry.fluxes)
        values = np.array(value_lists, dtype=float)
        has_errors = error_count == count
        errors = np.array(error_lists, dtype=float) if has_errors else None
        fluxes = np.array(flux_lists, dtype=float).reshape(len(members), flux_count)
        # The matrix route handles the stars whose every value and flux is
        # finite; the rest take the single-star route, whatever else they hold.
        finite_values = np.isfinite(values).all(axis=1)
        clean = finite_values & np.isfinite(fluxes).all(axis=1) & (flux_count > 0)
        means = values.mean(axis=1)
        # A star whose finite values have a mean at or below zero has no
        # series: the scatter is a fraction of the mean.
        no_series = finite_values & ~(means > 0.0)
        clean &= ~no_series
        if errors is not None:
            error_ok = np.isfinite(errors).all(axis=1) & (errors > 0.0).all(axis=1)
        else:
            error_ok = np.zeros(len(members), dtype=bool)
        rms_mag = MAGNITUDES_PER_FRACTION * values.std(axis=1, ddof=1) / means
        error_mag = np.full(len(members), np.nan)
        if errors is not None and (clean & error_ok).any():
            rows = np.flatnonzero(clean & error_ok)
            # The median runs over the points above zero only. The others
            # are sent to the end of the sorted row, and the middle of the
            # first `positive_counts` entries is taken, as `numpy.median`
            # does (the mean of the two middle entries for an even count).
            row_values = values[rows]
            relative_errors = (
                MAGNITUDES_PER_FRACTION * errors[rows] / np.where(row_values > 0.0, row_values, 1.0)
            )
            ordered = np.sort(np.where(row_values > 0.0, relative_errors, np.inf), axis=1)
            positive_counts = (row_values > 0.0).sum(axis=1)
            upper = ordered[np.arange(rows.size), np.maximum(positive_counts // 2, 0).clip(max=count - 1)]
            lower = ordered[np.arange(rows.size), np.maximum((positive_counts - 1) // 2, 0)]
            medians = np.where(positive_counts % 2 == 1, upper, np.mean(np.stack([lower, upper]), axis=0))
            medians = np.where(positive_counts > 0, medians, np.nan)
            error_mag[rows] = medians
        mean_raw_flux = fluxes.mean(axis=1) if flux_count else np.zeros(len(members))
        for row, index in enumerate(members):
            if no_series[row]:
                continue
            if not clean[row]:
                results[index] = extract_series(stars[index])
                continue
            flux_mean = float(mean_raw_flux[row])
            magnitude = float(-2.5 * math.log10(flux_mean)) if flux_mean > 0.0 else None
            has_error_mag = error_ok[row] and math.isfinite(error_mag[row])
            results[index] = LightCurveSeries(
                values[row],
                errors[row] if error_ok[row] else None,
                magnitude,
                float(rms_mag[row]),
                float(error_mag[row]) if has_error_mag else None,
            )
    return results


def expected_rms_mag(model: NoiseModel, series: LightCurveSeries) -> float:
    """Give the scatter a constant star like this one would show.

    The expected scatter is the noise-model curve at the star's brightness,
    but never below the star's own propagated error: a star cannot scatter
    less than its measurement errors say.

    Parameters
    ----------
    model : `NoiseModel`
        The field's noise model.
    series : `LightCurveSeries`
        The star's series. A star with no raw flux uses the model at its
        brightest bin.

    Returns
    -------
    rms_mag : `float`
        The expected scatter, in magnitudes.
    """
    magnitude = series.instrumental_magnitude
    curve = model.expected_rms_mag(model.magnitudes[0] if magnitude is None else magnitude)
    return max(curve, series.error_mag or 0.0)


def scaled_errors(model: NoiseModel, series: LightCurveSeries) -> np.ndarray:
    """Give the errors the chi-square and Stetson J are measured against.

    A star's propagated errors can be smaller than the scatter its constant
    neighbours show: the errors leave out centroid jitter, flat-field errors
    and an assumed gain. When the noise model sits above the star's median
    propagated error, every error of the star is multiplied by the ratio of
    the two, so that a constant star of this brightness has a chi-square
    near 1. Errors that are already larger than the model are left as they
    are. A star with no errors gets a constant error equal to the model's
    scatter.

    Parameters
    ----------
    model : `NoiseModel`
        The field's noise model.
    series : `LightCurveSeries`
        The star's series.

    Returns
    -------
    errors : `numpy.ndarray`
        One error per value, in the unit of the values.
    """
    expected = expected_rms_mag(model, series)
    if series.errors is None or not series.error_mag:
        return np.full(series.values.size, expected / MAGNITUDES_PER_FRACTION * float(np.mean(series.values)))
    return series.errors * max(1.0, expected / series.error_mag)


def star_indices(model: NoiseModel, series: LightCurveSeries) -> tuple[float, float, float]:
    """Compute the three indices of one star.

    Parameters
    ----------
    model : `NoiseModel`
        The field's noise model.
    series : `LightCurveSeries`
        The star's series.

    Returns
    -------
    indices : `tuple` [`float`, `float`, `float`]
        The excess scatter, the reduced chi-square and the Stetson J, in
        that order.
    """
    errors = scaled_errors(model, series)
    return (
        series.rms_mag / expected_rms_mag(model, series),
        reduced_chi_square(series.values, errors),
        stetson_j(series.values, errors),
    )


def star_indices_of_series(
    model: NoiseModel, series_list: Sequence[LightCurveSeries]
) -> list[tuple[float, float, float]]:
    """Compute the three indices of many stars, equal-length series together.

    The answer for each star is the one `star_indices` gives. Stars that
    have errors and the same number of points are computed as one matrix (the
    one-star route took 8.9 s for 120,057 stars in the 2026-12-06 profile of
    M 27). A star with no usable errors goes through `star_indices`.

    Parameters
    ----------
    model : `NoiseModel`
        The field's noise model.
    series_list : `Sequence` [`LightCurveSeries`]
        The stars' series.

    Returns
    -------
    indices : `list` [`tuple` [`float`, `float`, `float`]]
        The excess scatter, reduced chi-square and Stetson J of each star, in
        the order given.
    """
    results: list[tuple[float, float, float] | None] = [None] * len(series_list)
    groups: dict[int, list[int]] = {}
    for position, series in enumerate(series_list):
        if series.errors is None or not series.error_mag or series.values.size < 2:
            results[position] = star_indices(model, series)
        else:
            groups.setdefault(series.values.size, []).append(position)
    for count, members in groups.items():
        values = np.stack([series_list[position].values for position in members])
        expected = [expected_rms_mag(model, series_list[position]) for position in members]
        scales = np.array([
            max(1.0, expected_rms / series_list[position].error_mag)
            for position, expected_rms in zip(members, expected, strict=True)
        ])
        sigma = np.stack([series_list[position].errors for position in members]) * scales[:, np.newaxis]
        weights = 1.0 / sigma**2
        mean = np.sum(weights * values, axis=1) / np.sum(weights, axis=1)
        chi_squares = np.sum(((values - mean[:, np.newaxis]) / sigma) ** 2, axis=1) / (count - 1)
        delta = math.sqrt(count / (count - 1)) * (values - mean[:, np.newaxis]) / sigma
        products = delta[:, :-1] * delta[:, 1:]
        stetson = np.mean(np.sign(products) * np.sqrt(np.abs(products)), axis=1)
        for row, position in enumerate(members):
            results[position] = (
                series_list[position].rms_mag / expected[row],
                float(chi_squares[row]),
                float(stetson[row]),
            )
    return results  # type: ignore[return-value]


@dataclass
class FieldAssessment:
    """What the candidate rule found in one field.

    Attributes
    ----------
    noise_model : `NoiseModel` or `None`
        The fitted noise model, `None` when the field is too small.
    thresholds : `VariabilityThresholds` or `None`
        The calibrated thresholds, `None` without a noise model.
    candidates : `list` [`StellarObject`]
        The stars that pass all three thresholds, in field order.
    """

    noise_model: NoiseModel | None
    thresholds: VariabilityThresholds | None
    candidates: list[StellarObject]


def assess_variability(stars: Sequence[StellarObject]) -> FieldAssessment:
    """Fit the noise model, compute the indices, and pick the candidates.

    The steps are:

    1. Read each star's series (`extract_series`).
    2. Fit the noise model on every star's instrumental magnitude and scatter.
    3. For each star, find its expected scatter and the excess scatter.
    4. Compute the reduced chi-square and Stetson J of each star against its
       scaled errors (`scaled_errors`).
    5. Calibrate the chi-square and J thresholds from the field.
    6. Set each star's score and mark the candidates. A star whose
       ``not_judged_reason`` is set gets its score but is not marked.

    Each star's ``instrumental_mag``, ``rms_mag``, ``excess_scatter``,
    ``reduced_chi_square``, ``stetson_j`` and ``variability_score`` are
    written onto its light curve. With no noise model they are left as they
    were.

    The noise model and the thresholds are fitted on every star given, so
    the caller should pass the whole measured field, however faint, not only
    the stars it means to keep. A star's index is then judged against the
    scatter of the stars of its own brightness.

    Parameters
    ----------
    stars : `Sequence` [`StellarObject`]
        The field's stars.

    Returns
    -------
    assessment : `FieldAssessment`
        The model, the thresholds and the candidate stars.
    """
    series_by_index: dict[int, LightCurveSeries] = {}
    for index, series in enumerate(extract_series_of_stars(stars)):
        if series is not None and series.instrumental_magnitude is not None:
            series_by_index[index] = series
    return assess_series(stars, series_by_index)


def assess_series(
    stars: Sequence[StellarObject], series_by_index: dict[int, LightCurveSeries]
) -> FieldAssessment:
    """Run steps 2 to 6 of `assess_variability` on series already read.

    Parameters
    ----------
    stars : `Sequence` [`StellarObject`]
        The field's stars. The results are written onto their light curves.
    series_by_index : `dict` [`int`, `LightCurveSeries`]
        The series of each star that has one with a magnitude, by the star's
        position in `stars`.

    Returns
    -------
    assessment : `FieldAssessment`
        The model, the thresholds and the candidate stars.
    """
    false_discovery_level = resolve(FALSE_DISCOVERY_LEVEL).value
    model = fit_noise_model(
        [
            series.instrumental_magnitude
            for series in series_by_index.values()
            if series.instrumental_magnitude is not None
        ],
        [series.rms_mag for series in series_by_index.values()],
    )
    if model is None:
        return FieldAssessment(None, None, [])

    star_indexes = list(series_by_index)
    indices = star_indices_of_series(model, [series_by_index[index] for index in star_indexes])
    chi_squares = [value[1] for value in indices]
    thresholds = calibrate_thresholds(chi_squares, [value[2] for value in indices])
    error_scale = field_error_scale(chi_squares)
    probabilities = false_alarm_probabilities(
        chi_squares, [series_by_index[index].values.size for index in star_indexes], error_scale
    )
    q_values = benjamini_hochberg(probabilities)
    candidates: list[StellarObject] = []
    for position, index in enumerate(star_indexes):
        excess, chi_square, j_index = indices[position]
        photometry = stars[index].photometry
        series = series_by_index[index]
        score = variability_score(chi_square, j_index, excess, thresholds)
        photometry.false_alarm_probability = float(probabilities[position])
        photometry.false_discovery_q_value = float(q_values[position])
        photometry.instrumental_mag = series.instrumental_magnitude
        photometry.rms_mag = series.rms_mag
        photometry.excess_scatter = excess
        photometry.reduced_chi_square = chi_square
        photometry.stetson_j = j_index
        photometry.variability_score = score
        if score > 1.0 and q_values[position] < false_discovery_level and not photometry.not_judged_reason:
            candidates.append(stars[index])
    return FieldAssessment(model, thresholds, candidates)
