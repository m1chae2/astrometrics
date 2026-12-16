"""Differential photometry and ensemble normalization for variability.

Used for detecting variable stars in image sequences.

Every light curve carries its measurement uncertainties next to its values:

* ``flux_errors`` (ADU per second) go with ``fluxes``. They come from the
  CCD equation in `frame_photometry.aperture_flux_error_adu`.
* ``fluxes_normalized_errors`` go with ``fluxes_normalized``. Normalizing
  divides a star's flux ``F`` by the frame's comparison-ensemble level ``N``.
  The level is the inverse-variance weighted mean of the fixed comparison
  set's fluxes, each divided by its own session mean (see
  `comparison_ensemble`). The error of the ratio adds the star's own error
  ``sigma_F`` and the ensemble's error ``sigma_N`` in quadrature:
  ``sigma = sqrt((sigma_F / N)**2 + (F * sigma_N / N**2)**2)``. The ensemble
  error is ``1 / sqrt(sum of weights)`` with weights ``1 / sigma_i**2``. A
  comparison star is divided by the ensemble of the other members, so its own
  noise is not in its divisor.
* ``fluxes_detrended_errors`` go with ``fluxes_detrended``. Detrending leaves
  the normalized values and errors as they are, unless the option for an
  ensemble-derived airmass correction is on. The target's own flux is never
  fitted against airmass.

Each frame's time is recorded twice: ``timestamps`` keeps the exposure start
in UTC, and ``time_bjd_tdb`` holds the mid-exposure BJD_TDB in days (see
`observation_times`). The period searches use ``time_bjd_tdb`` when a star
has it.
"""

import logging
import math
import os
import statistics
import warnings
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

import numpy as np
from astropy.stats import mad_std, sigma_clip
from astropy.time import Time
from scipy.spatial import cKDTree
from scipy.stats import median_abs_deviation, theilslopes

from astrometricslib._internal.drivers.camera_profile_store import resolve_camera_profile
from astrometricslib._internal.drivers.fits_access import (
    FITS_READ_ERRORS,
    collapse_to_2d,
    read_header,
    read_header_and_data,
)
from astrometricslib._internal.drivers.interfaces.plate_solve_driver import FrameSolve
from astrometricslib._internal.drivers.library_tables import LightCurveFrame, attach_light_curve_frames
from astrometricslib.foundation.config import get_configuration
from astrometricslib.foundation.observatory_site import ObservatorySite, load_observatory_site
from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.run_bases import RunBasis, factor_for
from astrometricslib.models.quality.photometry_quality import InputQualityAssessment
from astrometricslib.models.quality.quality_summary import (
    ExcludedFrame,
    FrameEnsembleComposition,
    SessionScintillationRecord,
)
from astrometricslib.models.stellar_source import (
    MINIMUM_POINTS_FOR_PERIOD_SEARCH,
    MINIMUM_POINTS_FOR_TRANSIT_SEARCH,
    PeriodogramResult,
    PhotometryResult,
    StellarObject,
    TransitCandidate,
)
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.astrometry.pre_processing.source_detection import SourceDetector
from astrometricslib.pipelines.photometry.post_processing.assess_output_quality import (
    assess_output_quality,
)
from astrometricslib.pipelines.photometry.pre_processing.assess_input_quality import (
    assess_input_quality,
)
from astrometricslib.pipelines.photometry.pre_processing.detector_noise import (
    DetectorNoise,
    resolve_detector_noise,
)
from astrometricslib.pipelines.photometry.pre_processing.frame_mapping import (
    FrameMapping,
    FrameMappingError,
    wcs_from_solved_header,
)
from astrometricslib.pipelines.photometry.pre_processing.frame_photometry import (
    MAX_CENTROID_SHIFT_PX,
    CentroidShiftSummary,
    ObservationTimeError,
    detect_neighbor_field,
    read_observation_time,
    summarize_centroid_shifts,
)
from astrometricslib.pipelines.photometry.pre_processing.observation_times import (
    barycentric_julian_dates,
    time_basis_for,
)
from astrometricslib.pipelines.photometry.pre_processing.run_frame_measurement import (
    MINIMUM_SIGNAL_TO_NOISE_TO_REFINE_CENTROID,
    FrameJob,
    FrameMeasurement,
    SessionMeasurementSetup,
    configured_worker_count,
    gpu_will_measure,
    measure_frame,
    measure_frames,
)
from astrometricslib.pipelines.photometry.pre_processing.stack_star_list import SeedProperMotion
from astrometricslib.pipelines.photometry.processing.catalog_zero_point import (
    SessionZeroPoints,
    session_zero_points,
)
from astrometricslib.pipelines.photometry.processing.comparison_ensemble import (
    DEFAULT_MAXIMUM_COMPARISON_STARS,
    MINIMUM_COMPARISON_STARS,
    ComparisonSetResult,
    build_ensemble_signal,
    build_flux_table,
    describe_comparison_pool,
    describe_missing_comparison_stars,
    fractional_to_magnitudes,
    levels_for_frames_outside_the_fit,
    select_comparison_set,
    set_result,
)
from astrometricslib.pipelines.photometry.processing.instrumental_artifacts import (
    coverage_reason,
    edge_reason,
    field_step_summary_of_matrices,
    registration_step_threshold_px,
    step_artifact_reason,
    step_artifact_reasons_of_matrix,
)
from astrometricslib.pipelines.photometry.processing.periodicity_search import (
    FALSE_ALARM_FOR_POSSIBLE,
    VERDICT_INSUFFICIENT_DATA,
    clean_light_curve,
)
from astrometricslib.pipelines.photometry.processing.scintillation_term import (
    add_scintillation_in_quadrature,
    build_scintillation_term,
)
from astrometricslib.pipelines.photometry.processing.variability_indices import (
    MINIMUM_POINTS_FOR_INDICES,
    FieldAssessment,
    NoiseModel,
    VariabilityThresholds,
    assess_variability,
)
from astrometricslib.pipelines.photometry.run_warnings import SESSION_NOTICE_LOG_EXTRA
from astrometricslib.pipelines.shared.neighbor_masking import NeighborField
from astrometricslib.pipelines.shared.quality.clipped_frames import frame_is_clipped_at_zero
from astrometricslib.utilities.exceptions import DATA_ERRORS

logger = logging.getLogger(__name__)

# --- Finding Stars in the Reference Frame ----------------------------------
#
# The reference frame is searched with a ladder of star-finder settings, tried
# in order until one finds more than 10 stars: a standard setting, a sharper
# and fainter one, a softer and larger one, a very out-of-focus one and a
# desperate one. The kernel widths follow the star width of the setup (the
# reference setup's 2.33 px gives back 4, 3, 5, 6 and 3 px). The thresholds
# are in noise standard deviations and do not depend on the equipment. The
# rungs were chosen by hand, one rung per kind of bad frame, and are not tied
# to a data set (a design estimate).
REFERENCE_DETECTION_KERNEL_WIDTHS_PX = TunedParameter(
    name="photometry.reference_detection_kernel_widths_px",
    default=factor_for((4.0, 3.0, 5.0, 6.0, 3.0), RunBasis.STAR_WIDTH_PX),
    reference_value=(4.0, 3.0, 5.0, 6.0, 3.0),
    unit="px (× star width)",
    description="Kernel widths of the star-finder ladder tried on the reference frame, in order.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.DETERMINED_EACH_RUN,
    basis=RunBasis.STAR_WIDTH_PX,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="PHO-D03",
)

REFERENCE_DETECTION_THRESHOLDS_SIGMA = TunedParameter(
    name="photometry.reference_detection_thresholds_sigma",
    default=(3.0, 2.0, 3.0, 4.0, 1.5),
    unit="sigma",
    description="Detection thresholds of the star-finder ladder tried on the reference frame, in order.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="PHO-D03",
)

# --- Choosing Reference Stars for Comparison --------------------------------
#
# The comparison stars are chosen once per session, from stars that are
# measured, unsaturated and positive in every usable frame, that no catalog
# lists as variable, and that pass a constancy check. See
# `comparison_ensemble` for the rules, their limits and the constants
# (`MINIMUM_COMPARISON_STARS`, `DEFAULT_MAXIMUM_COMPARISON_STARS`).

# The fewest frames a session needs before we'll try to reject a bad one
# (a cloud, a tracking loss) as a statistical outlier. Median/MAD need a
# real population to call anything an "outlier" against; below this we'd
# risk rejecting a frame just because a short run has little spread to
# begin with. This used to be a flat >10, which let two real 10-frame
# sessions (a night's worth of Algol and M 1 data, both hit by tracking
# loss partway through) through with zero rejection at all -- their own
# per-frame registration data showed centroid drift of 30-140+ px and the
# detected star count collapsing to near zero, exactly what this check
# exists to catch.
MINIMUM_FRAMES_FOR_OUTLIER_REJECTION = TunedParameter(
    name="photometry.minimum_frames_for_outlier_rejection",
    default=5,
    unit="frames",
    description="Fewest frames a session needs before a bad frame is rejected as a statistical outlier.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="PHO-D08",
)

# A run of this many consecutive points on the same side of the median, each
# beyond the clipping limit, is treated as a real change and kept. A single
# point is treated as a glitch (a cosmic ray, a bad centroid) and clipped.
MINIMUM_RUN_LENGTH_KEPT_AS_REAL_CHANGE = TunedParameter(
    name="photometry.minimum_run_length_kept_as_real_change",
    default=2,
    unit="points",
    description="Consecutive points beyond the clipping limit that are treated as a real change and kept.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="PHO-D08",
)


# How many neighboring frames, in time order, make the local trend a frame is
# compared with before it is rejected as a global outlier. A drift out of
# focus lowers every star's light inside a fixed circle a little more each
# frame: on M 31 (2026-11-05, 120 frames of 60 s) the ensemble level fell by
# about 5 percent over 50 frames, and the clip against the whole night's
# median rejected 47 frames for it. A cloud takes the level down within a
# few frames. A frame is therefore rejected only when it is an outlier
# against the whole night and also against the trend of its 31 neighbors,
# so a change that builds over more than about 15 frames is a trend and a
# faster one is still rejected. A night of 31 frames or fewer has no
# separate trend, and the rule is the whole-night clip alone.
OUTLIER_TREND_WINDOW_FRAMES = TunedParameter(
    name="photometry.outlier_trend_window_frames",
    default=31,
    unit="frames",
    description="Neighboring frames whose local trend a frame is also compared with.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-26",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 31", "M 13", "NGC 2403"),
)


def clipped_against_local_trend(levels: np.ndarray, window_frames: int) -> np.ndarray:
    """Find the frames whose level is an outlier against their neighbors.

    Each level is divided by the value of a straight line at that frame. The
    line is fitted to the levels of the `window_frames` frames centered on
    it (shorter at the ends of the night) with the Theil-Sen method, the
    median of the slopes between all pairs of points, which a few dips do not
    move. The ratios are clipped at 3 sigma about their median with the
    median absolute deviation, as the whole-night clip does. A slow drift is
    then part of the line and is not an outlier, while a sudden change is. A
    line, not a median, keeps the first and last frames of a drift from
    standing out.

    Parameters
    ----------
    levels : `numpy.ndarray`
        The ensemble level of each frame, in time order.
    window_frames : `int`
        The width of the window, in frames.

    Returns
    -------
    clipped : `numpy.ndarray`
        A boolean array, True for a frame that is an outlier against its
        neighbors.
    """
    half = window_frames // 2
    ratios = np.empty(len(levels))
    for index, level in enumerate(levels):
        first, last = max(0, index - half), min(len(levels), index + half + 1)
        slope, intercept, _, _ = theilslopes(levels[first:last], np.arange(first, last))
        ratios[index] = level / (intercept + slope * index)
    if mad_std(ratios) == 0:
        return np.zeros(len(levels), dtype=bool)
    return np.asarray(
        sigma_clip(ratios, sigma=3.0, maxiters=3, cenfunc="median", stdfunc="mad_std").mask, dtype=bool
    )


def flux_mean_and_coefficient_of_variation(photometry: Any) -> tuple[float, float] | None:
    """Measure the mean brightness and the scatter of a star's light curve.

    The values are the detrended flux when there is one, else the normalized
    flux, keeping every finite value. A faint star measured at or below zero
    in a noisy frame keeps that point, because leaving it out would raise the
    mean. The coefficient of variation (CV) is the standard deviation over
    the mean.

    Parameters
    ----------
    photometry : `PhotometryResult`
        The star's light curve.

    Returns
    -------
    statistics : `tuple` [`float`, `float`] or `None`
        The mean and the CV, or `None` when fewer than 3 finite values
        remain or the mean is not positive (the CV is a fraction of the
        mean).
    """
    raw_fluxes = photometry.fluxes_detrended if photometry.fluxes_detrended else photometry.fluxes_normalized
    fluxes = np.array(raw_fluxes, dtype=float)
    fluxes = fluxes[np.isfinite(fluxes)]
    if len(fluxes) < 3:
        return None
    mean_flux, std_flux = np.mean(fluxes), np.std(fluxes)
    if mean_flux <= 0:
        return None
    return float(mean_flux), float(std_flux / mean_flux)


def flux_means_and_coefficients_of_variation(photometries: list[Any]) -> list[tuple[float, float] | None]:
    """Measure the mean brightness and scatter of many light curves at once.

    The answers are the same, bit for bit, as
    `flux_mean_and_coefficient_of_variation` gives for each light curve alone.
    The light curves with the same number of values are measured together as
    one matrix, because a row sum is taken along the same contiguous values
    as one light curve's sum. A light curve with a value that is not finite
    goes through the one-curve function.

    Parameters
    ----------
    photometries : `list` [`PhotometryResult`]
        The light curves.

    Returns
    -------
    statistics : `list` [`tuple` [`float`, `float`] or `None`]
        One entry per light curve: the mean and the CV, or `None` (see
        `flux_mean_and_coefficient_of_variation`).
    """
    statistics_of_curve: list[tuple[float, float] | None] = [None] * len(photometries)
    curves_by_length: dict[int, list[int]] = {}
    for index, photometry in enumerate(photometries):
        raw_fluxes = (
            photometry.fluxes_detrended if photometry.fluxes_detrended else photometry.fluxes_normalized
        )
        curves_by_length.setdefault(len(raw_fluxes), []).append(index)
    for length, indices in curves_by_length.items():
        if length < 3:
            continue  # fewer than 3 values never give statistics
        flux_matrix = np.array(
            [
                photometries[index].fluxes_detrended or photometries[index].fluxes_normalized
                for index in indices
            ],
            dtype=float,
        )
        all_finite = np.isfinite(flux_matrix).all(axis=1)
        finite_matrix = flux_matrix[all_finite]
        means = np.zeros(len(indices))
        coefficients = np.zeros(len(indices))
        means[all_finite] = finite_matrix.mean(axis=1)
        coefficients[all_finite] = finite_matrix.std(axis=1) / np.where(
            means[all_finite] > 0, means[all_finite], 1.0
        )
        for row, index in enumerate(indices):
            if not all_finite[row]:
                statistics_of_curve[index] = flux_mean_and_coefficient_of_variation(photometries[index])
            elif means[row] > 0:
                statistics_of_curve[index] = (float(means[row]), float(coefficients[row]))
    return statistics_of_curve


def _compute_star_coefficients_of_variation(stellar_objects: list[StellarObject]) -> list[float]:
    """Calculate how much each star's brightness jumps around.

    We use the "Coefficient of Variation" (CV), which is the standard
    deviation divided by the mean. A higher CV means the star is more variable.

    Returns
    -------
    cv_list : `list` [`float`]
        The calculated scatter for each star.
    """
    cv_list = []
    all_statistics = flux_means_and_coefficients_of_variation([star.photometry for star in stellar_objects])
    for star, star_statistics in zip(stellar_objects, all_statistics, strict=True):
        if star_statistics is not None:
            star.photometry.mean_flux, star.photometry.coefficient_of_variation = star_statistics
            cv_list.append(star_statistics[1])

    # `star.magnitude` is deliberately left alone. The "mag" the star finder
    # keeps in `star_data` is an instrument magnitude (-2.5 log10 of the
    # counts), not a catalog one. An earlier version copied it over
    # `star.magnitude`, which turned catalog values into numbers such as -14.5
    # (BD+33 3249, catalog V of about 9) and replaced them with `None` for
    # stars that had no "mag" at all.
    return cv_list


# The multiplier in the CV cutoff, median + 7.4 x MAD of the field's
# scatter. The cutoff now picks candidates only in a field too small for a
# noise model (see `variability_indices`); it still sets each star's
# `output_quality` and the `detectable_amplitude` gate's fallback. It was
# chosen to flag "roughly the top 3%" of stars, and
# set slightly low on purpose so a new supernova is not missed. Measured on
# the library on 2026-10-09 (`scripts/measure_variability_cutoff.py`): it
# flags 5.2% of stars, 3.8% of the stars the catalogs list as variable and
# 5.2% of the stars they do not list, and the scatter separates the two no
# better than chance (AUC 0.46 between stars of similar brightness). The
# multiplier is therefore not what limits the search: the photometry's own
# scatter (median 0.29 mag across targets) hides most variables. See the
# `variability_discrimination` and `detectable_amplitude` gates.
DEFAULT_VARIABILITY_SIGMA_THRESHOLD = TunedParameter(
    name="photometry.default_variability_sigma_threshold",
    default=7.4,
    unit="MAD",
    description=(
        "Multiplier of the field's median absolute deviation (MAD) in the coefficient-of-variation cutoff."
    ),
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="PHO-10",
)


def median_light_curve_scatter_mag(stellar_objects: list[StellarObject]) -> float | None:
    """Calculate the overall "noise level" of the entire image.

    This takes the scatter (how much the light jumps around) for every single
    star,
    and finds the median (middle) value. We use the median so that a few
    highly variable stars don't skew the average for the whole group.

    This number tells us what's possible to detect. For example, if the
    overall image noise causes a star's brightness to bounce around by 0.3,
    we will never be able to confidently detect a real variability of 0.05.

    Parameters
    ----------
    stellar_objects : `list` [`StellarObject`]
        Stars carrying light curves, normalized where available.

    Returns
    -------
    scatter_mag : `float` or `None`
        Median scatter in magnitudes, or `None` when no star has enough
        points to measure.
    """
    scatters: list[float] = []
    # The light curves with the same number of values are measured together
    # as one matrix (a loop over 45,000 stars with `statistics.stdev` took
    # 4 s). The result is rounded to four decimals, far coarser than the
    # last-bit differences between the matrix and the exact sums of
    # `statistics`. A light curve with a value that is not finite is measured
    # alone, as before.
    curves_by_length: dict[int, list[list[float]]] = {}
    for star in stellar_objects:
        light_curve = getattr(star, "photometry", None)
        if light_curve is None:
            continue
        fluxes = light_curve.fluxes_detrended or light_curve.fluxes_normalized or light_curve.fluxes or []
        if len(fluxes) >= 3:
            curves_by_length.setdefault(len(fluxes), []).append(fluxes)
    for curves in curves_by_length.values():
        matrix = np.array(curves, dtype=float)
        all_finite = np.isfinite(matrix).all(axis=1)
        finite_matrix = matrix[all_finite]
        means = finite_matrix.mean(axis=1)
        deviations = finite_matrix.std(axis=1, ddof=1)
        for mean_flux, deviation in zip(means.tolist(), deviations.tolist(), strict=True):
            if mean_flux > 0:
                # -2.5log10 of a ratio; for the small ratios this is usually
                # applied to it is near-linear, but the exact form keeps a
                # noisy field from reporting a misleadingly modest magnitude.
                scatters.append(2.5 * math.log10(1.0 + deviation / mean_flux))
        for row in np.flatnonzero(~all_finite):
            usable = [float(flux) for flux in matrix[row] if math.isfinite(flux)]
            if len(usable) < 3:
                continue
            mean_flux = statistics.fmean(usable)
            if mean_flux <= 0:
                continue
            scatters.append(2.5 * math.log10(1.0 + statistics.stdev(usable) / mean_flux))

    return round(statistics.median(scatters), 4) if scatters else None


# Converts a fractional flux error to magnitudes: 2.5 / ln(10) = 1.0857.
MAGNITUDES_PER_FRACTIONAL_FLUX_ERROR = 2.5 / math.log(10.0)


def median_flux_error_mag(stellar_objects: list[StellarObject]) -> float | None:
    """Find the typical per-point measurement error of a run, in magnitudes.

    For every point of every light curve that has normalized errors, the
    error in magnitudes is ``1.0857 * sigma / flux`` (a small fractional error
    changes the magnitude by 2.5 / ln(10) times that fraction). The result
    is the median of all those points. It is the noise the measurement
    process says each point has, not the scatter actually seen in the light
    curve (see `median_light_curve_scatter_mag`).

    Parameters
    ----------
    stellar_objects : `list` [`StellarObject`]
        Stars carrying light curves.

    Returns
    -------
    error_mag : `float` or `None`
        The median error in magnitudes, or `None` when no star has
        normalized errors.
    """
    errors_mag: list[float] = []
    for star in stellar_objects:
        light_curve = getattr(star, "photometry", None)
        if light_curve is None:
            continue
        fluxes, errors = light_curve.fluxes_normalized, light_curve.fluxes_normalized_errors
        if not errors or len(errors) != len(fluxes):
            continue
        errors_mag.extend(
            MAGNITUDES_PER_FRACTIONAL_FLUX_ERROR * error / flux
            for flux, error in zip(fluxes, errors, strict=True)
            if flux > 0  # a point at or below zero has no magnitude
        )
    return float(np.median(errors_mag)) if errors_mag else None


@dataclass(frozen=True)
class AdaptiveCVCutoff:
    """The adaptive variability cutoff and the statistics it was built from.

    Carrying `median_cv`/`mad_cv` alongside the cutoff lets a caller
    (like `assess_output_quality`) reuse the exact same statistics the
    cutoff was built from, instead of recomputing them from `cv_list` a
    second time and risking the two falling out of sync.
    """

    cutoff: float
    median_cv: float
    mad_cv: float


def _adaptive_cv_cutoff(cv_list: list[float], sigma_threshold: float) -> AdaptiveCVCutoff:
    """Calculate the noise limit for this specific group of stars.

    We find the average noise for the whole group, and add our safety
    margin (sigma). Any star bouncing around more than this limit is
    flagged as variable.

    Parameters
    ----------
    cv_list : `list` of `float`
        The noise levels for all the stars.
    sigma_threshold : `float`
        How strict we want to be (higher = fewer false alarms).

    Returns
    -------
    cutoff : `AdaptiveCVCutoff`
        The final noise limit, and the statistics it was built from.
    """
    # Compute robust statistics (Median and Median Absolute Deviation) to avoid
    # outliers artificially inflating the noise floor
    median_cv = float(np.median(cv_list))
    mad_cv = float(median_abs_deviation(cv_list, scale=1.0))

    # Floor the cutoff at 2% (0.02) to prevent micro-variability
    # flagging in exceptionally clean data
    cutoff = max(0.02, median_cv + sigma_threshold * max(1e-4, mad_cv))
    return AdaptiveCVCutoff(cutoff=cutoff, median_cv=median_cv, mad_cv=mad_cv)


# The public name of `_adaptive_cv_cutoff`, for code outside this module that
# needs the same cutoff the pipeline uses (for example the script that checks
# it against the catalogs).
adaptive_cv_cutoff = _adaptive_cv_cutoff


def flag_variable_stars(
    stellar_objects: list[StellarObject], sigma_threshold: float
) -> tuple[list[StellarObject], FieldAssessment]:
    """Find the stars that change brightness more than their noise explains.

    The steps are:

    1. Compute each star's CV, and the field's CV cutoff (median plus
       ``sigma_threshold`` MADs, with a floor of 0.02). Each star's
       `output_quality` is built from its CV against that cutoff.
    2. Fit the field's noise model and compute the three variability
       indices of each star (see `variability_indices`). A star is a
       candidate when its reduced chi-square, Stetson J and excess scatter
       all pass their thresholds.
    3. When the field has too few stars for a noise model, flag the stars
       whose CV exceeds the cutoff instead.

    Parameters
    ----------
    stellar_objects : `list` of `StellarObject`
        The stars to check.
    sigma_threshold : `float`
        The multiplier of the MAD in the CV cutoff. Used for the CV cutoff
        only; the thresholds of the indices are calibrated in
        `variability_indices.calibrate_thresholds`.

    Returns
    -------
    result : `tuple` [`list` [`StellarObject`], `FieldAssessment`]
        The candidate stars, and the noise model and thresholds that picked
        them (both `None` when the CV cutoff was used).
    """
    minimum_points_for_indices = resolve(MINIMUM_POINTS_FOR_INDICES).value
    cv_list = _compute_star_coefficients_of_variation(stellar_objects)

    if not cv_list:
        return [], FieldAssessment(None, None, [])

    cutoff_stats = _adaptive_cv_cutoff(cv_list, sigma_threshold)

    for star in stellar_objects:
        cv = getattr(star.photometry, "coefficient_of_variation", None)
        if cv is None:
            continue
        # The margin stays a statement about the CV against its cutoff. It is
        # not the margin of the candidate rule below.
        star.photometry.output_quality = assess_output_quality(
            coefficient_of_variation=cv,
            adaptive_cutoff=cutoff_stats.cutoff,
            mad_cv=cutoff_stats.mad_cv,
        )

    assessment = assess_variability(stellar_objects)
    if assessment.noise_model is not None:
        return assessment.candidates, assessment

    # Too few stars for a noise model: flag by the CV cutoff. (The cutoff
    # already has its own 0.02 floor, so no separate flat threshold is
    # applied here; a flat 0.10 would cap the cutoff at 10% and defeat the
    # point of raising it in noisy fields.)
    # A light curve with fewer points than the indices need says nothing
    # about variability. On M 13 (2026-10-11) a 4-frame session flagged five
    # stars this way.
    variable_candidates = [
        star
        for star in stellar_objects
        if star.photometry.coefficient_of_variation is not None
        and star.photometry.coefficient_of_variation > cutoff_stats.cutoff
        and len(star.photometry.fluxes_detrended or star.photometry.fluxes_normalized)
        >= minimum_points_for_indices
        and not star.photometry.not_judged_reason
    ]
    return variable_candidates, assessment


def _flag_variable_stars_by_adaptive_cutoff(
    stellar_objects: list[StellarObject], sigma_threshold: float
) -> list[StellarObject]:
    """Find the stars that change brightness more than their noise explains.

    Parameters
    ----------
    stellar_objects : `list` of `StellarObject`
        The stars to check.
    sigma_threshold : `float`
        The multiplier of the MAD in the CV cutoff (see
        `flag_variable_stars`).

    Returns
    -------
    variable_candidates : `list` [`StellarObject`]
        The stars that passed the test and look like real variable stars.
    """
    return flag_variable_stars(stellar_objects, sigma_threshold)[0]


# --- Long-term (between-session) change --------------------------------------
#
# The long-term search compares the star's median normalized flux in each
# observing session. A median needs a few points to mean anything, and a
# change needs two sessions to be measured at all.
MINIMUM_SESSIONS_FOR_LONG_TERM_SEARCH = TunedParameter(
    name="photometry.minimum_sessions_for_long_term_search",
    default=2,
    unit="sessions",
    description="Fewest usable observing sessions a star needs for the long-term change search.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="PHO-D18",
)
# A night's median level is only as good as the points behind it. Subsampling
# the saved stars of M 27 (2026-12-06, 1,260 to 1,320 stars, three nights of
# 9, 20 and 20 points, the run's floor of 0.026 mag) to N points a night, the
# share of constant stars flagged fell from 14.7% at 3 points to 10.3% at 4
# and 9.7% at 5, and then stayed between 8% and 9% to 8 points; recovery of a
# planted 0.05 mag change rose from 74% to 82% and 84%. Held out, M 13's night
# of 4 points gave 18% of constant stars flagged and 61% recovery at 0.05 mag
# (its other night has 37 points); at 5 points that night is not used and the
# star is not judged. 5 is the smallest count past which the false-alarm share
# stops falling (a design estimate from two targets).
MINIMUM_POINTS_PER_SESSION_FOR_LONG_TERM_SEARCH = TunedParameter(
    name="photometry.minimum_points_per_session_for_long_term_search",
    default=5,
    unit="points",
    description="Fewest points a session needs to give a median for the long-term change search.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="PHO-D18",
)

# How many times its expected error the difference between the brightest and
# faintest session medians must be before the star is flagged.
DEFAULT_LONG_TERM_SIGNIFICANCE_THRESHOLD = TunedParameter(
    name="photometry.default_long_term_significance_threshold",
    default=3.0,
    unit="sigma",
    description=(
        "How many times its expected error the difference between the brightest and faintest "
        "session medians must be to flag the star."
    ),
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="PHO-D18",
)

# The smallest between-session change, in magnitudes, that is flagged however
# well it is measured. A bright star's median is so well determined that a
# 0.5% difference between nights can be many times its error, yet the
# comparison ensembles of two nights differ by about this much (see
# `SessionPhotometrySummary`). 0.02 mag matches the 2% floor of the
# within-session CV cutoff.
MINIMUM_LONG_TERM_AMPLITUDE_MAG = TunedParameter(
    name="photometry.minimum_long_term_amplitude_mag",
    default=0.02,
    unit="mag",
    description="Smallest between-session change flagged however well it is measured.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="PHO-D18",
)

# The error that each night adds to a star's level and that no scatter within
# the night shows, as a fraction of the level. The within-night error is right:
# on M 27 half-split medians of the same night differ by 0.96 to 0.99 times
# what the white-noise error predicts. Between nights the stars of constant
# brightness differ by more: the robust spread of the level difference of
# isolated, re-centered stars is 0.0090 to 0.0093 mag, where the within-night
# errors give 0.0045 to 0.0065 mag. The extra, 0.0063 to 0.0081 mag for a pair
# of nights, is the error of one night times sqrt(2), so one night adds 0.0045
# to 0.0057 mag, 0.41% to 0.52% of the level. It comes from what differs
# between nights and is not in the frames' scatter: the sky map's placement,
# the flat-field error at the star's chip position (the field sits at a
# different place on the chip each night) and the seeing (star width 1.6, 2.4
# and 2.0 px on the three nights). 0.5% is the middle of that range, rounded.
# Added to each night's error in quadrature it takes the flags of constant,
# non-variable M 27 stars from 6.5% to 4.3% alone and to 1.4% with the
# not-re-centered stars left out. Measured on M 27 and checked on a held-out
# target; not varied with exposure time or seeing.
BETWEEN_SESSION_SYSTEMATIC_FRACTION = TunedParameter(
    name="photometry.between_session_systematic_fraction",
    default=0.005,
    unit="fraction of the level",
    description="Error each session adds to a star's median level beyond its scatter within the session.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="PHO-D18",
)

# The standard error of a sample median of normally distributed values is
# sqrt(pi / 2) = 1.2533 times the standard error of their mean.
_MEDIAN_STANDARD_ERROR_FACTOR = 1.2533

# A noiseless light curve has a zero error and so an infinite significance.
# The value is capped so it can be stored and sent as JSON.
_MAXIMUM_REPORTED_SIGNIFICANCE = 1.0e6


def _between_session_change(star: StellarObject) -> tuple[float, float] | None:
    """Measure how much a star's level changed from one session to another.

    Uses the per-session summaries recorded when the sessions were merged.
    Sessions that were not tied to the field (`tie_status` "untied") are
    left out, because their level is on a different scale. Takes the session
    with the highest median normalized flux and the one with the lowest.
    Their difference, divided by the combined expected error of the two
    medians, is the significance. The expected error of one session's median
    is 1.2533 x scatter / sqrt(points), where scatter is the robust
    within-session standard deviation of the normalized flux, added in
    quadrature to the uncertainty of the session's tie factor and to
    `BETWEEN_SESSION_SYSTEMATIC_FRACTION` of the level (the error a night
    adds that its scatter does not show).

    Parameters
    ----------
    star : `StellarObject`
        A star with a merged light curve.

    Returns
    -------
    change : `tuple` [`float`, `float`] or `None`
        The amplitude in magnitudes (2.5 log10 of the highest median over
        the lowest) and the significance (difference over combined error,
        unitless). `None` when fewer than two sessions have enough usable
        points.
    """
    minimum_points_per_session_for_long_term_search = resolve(
        MINIMUM_POINTS_PER_SESSION_FOR_LONG_TERM_SEARCH
    ).value
    minimum_sessions_for_long_term_search = resolve(MINIMUM_SESSIONS_FOR_LONG_TERM_SEARCH).value
    systematic_fraction = float(resolve(BETWEEN_SESSION_SYSTEMATIC_FRACTION).value)
    if star.photometry is None:
        return None
    # A session that could not be tied to the field has its own level scale,
    # so its median cannot be compared with another session's.
    usable = [
        summary
        for summary in star.photometry.session_summaries
        if summary.tie_status != "untied"
        and summary.median_normalized_flux is not None
        and summary.median_normalized_flux > 0
        and summary.normalized_flux_scatter is not None
        and summary.point_count >= minimum_points_per_session_for_long_term_search
    ]
    if len(usable) < minimum_sessions_for_long_term_search:
        return None

    brightest = max(usable, key=lambda summary: summary.median_normalized_flux)
    faintest = min(usable, key=lambda summary: summary.median_normalized_flux)
    amplitude_mag = 2.5 * math.log10(brightest.median_normalized_flux / faintest.median_normalized_flux)

    def _median_error(summary: Any) -> float:
        """Estimate the error of one session's median normalized flux.

        Returns
        -------
        error : `float`
            Unitless, on the scale of the normalized flux.
        """
        scatter = summary.normalized_flux_scatter
        median_error = _MEDIAN_STANDARD_ERROR_FACTOR * scatter / math.sqrt(summary.point_count)
        # The tie factor has its own uncertainty, a fraction of the level,
        # shared by every point of the session. It adds in quadrature to the
        # median's.
        tie_error = (summary.tie_uncertainty or 0.0) * summary.median_normalized_flux
        # The night's own error that its scatter does not show (see
        # `BETWEEN_SESSION_SYSTEMATIC_FRACTION`).
        systematic_error = systematic_fraction * summary.median_normalized_flux
        return math.sqrt(median_error**2 + tie_error**2 + systematic_error**2)

    combined_error = math.hypot(_median_error(brightest), _median_error(faintest))
    difference = brightest.median_normalized_flux - faintest.median_normalized_flux
    if combined_error > 0:
        significance = min(difference / combined_error, _MAXIMUM_REPORTED_SIGNIFICANCE)
    else:
        significance = _MAXIMUM_REPORTED_SIGNIFICANCE if difference > 0 else 0.0
    return amplitude_mag, significance


def long_term_amplitude_floor_mag(tie_spreads: Sequence[float | None]) -> float:
    """Give the smallest between-session change a run flags, in magnitudes.

    After the tie, the stars of two sessions still differ from each other by
    their own scatter, the tie's spread (the robust standard deviation of the
    tie stars' level ratios, as a fraction of the level). A change smaller
    than a few times that is the scatter of constant stars. The floor is the
    larger of the fixed `MINIMUM_LONG_TERM_AMPLITUDE_MAG` and the widest
    session's spread times the significance threshold of the rule
    (`DEFAULT_LONG_TERM_SIGNIFICANCE_THRESHOLD`, 3), turned into magnitudes.
    On M 27 the spread is 0.7 to 0.8% (0.022 to 0.026 mag at 3 spreads), so
    the fixed 0.02 mag stood inside the scatter of constant stars.

    Parameters
    ----------
    tie_spreads : `Sequence` [`float` or `None`]
        The spread of each tied session, as a fraction of the level. `None`
        for a session that was not tied.

    Returns
    -------
    floor_mag : `float`
        The smallest amplitude to flag, in magnitudes.
    """
    fixed_floor = float(resolve(MINIMUM_LONG_TERM_AMPLITUDE_MAG).value)
    spreads = [spread for spread in tie_spreads if spread is not None]
    if not spreads:
        return fixed_floor
    multiple = float(resolve(DEFAULT_LONG_TERM_SIGNIFICANCE_THRESHOLD).value)
    return max(fixed_floor, 2.5 / math.log(10.0) * multiple * max(spreads))


def identify_long_term_variable_candidates(
    stellar_objects: list[StellarObject],
    significance_threshold: float | None = None,
    minimum_amplitude_mag: float | None = None,
    not_compared_star_ids: Collection[str] = (),
) -> list[StellarObject]:
    """Find stars whose brightness differs between observing sessions.

    The search needs light curves merged across sessions, with the
    per-session summaries that the merge records. For each star it:

    1. Takes each session's median normalized flux. The sessions were tied
       to the field before the merge (`session_tie`), so these medians are
       on one scale and keep the between-night level. A session left
       untied is skipped.
    2. Finds the highest and the lowest of those medians and converts the
       ratio to an amplitude in magnitudes: ``2.5 log10(highest / lowest)``.
    3. Divides the difference of the two medians by their combined
       expected error. The error of one median is
       ``1.2533 x scatter / sqrt(points)``, where ``scatter`` is the
       session's within-session scatter (1.4826 x the median absolute
       deviation of its normalized flux). The result is the significance,
       in units of that error.
    4. Flags the star when the significance exceeds `significance_threshold`
       and the amplitude is at least 0.02 mag.

    A star needs at least two sessions with at least three usable points
    each. Other stars are never flagged, and their between-session fields
    are cleared.

    The star's `coefficient_of_variation` is not changed. It stays the
    within-session scatter measured per session, so this search compares
    two separate quantities and does not mix them.

    The ensembles are chosen per session, so a shift shared by every star
    in the field would point to the ensemble, not the star. The tie to the
    field removes that shared shift before the merge. What is left is the
    star's own change relative to the other stars, plus the tie's
    uncertainty, which the significance includes. Compare the star's
    amplitude with the other stars' amplitudes before treating a flag as a
    real variable.

    Parameters
    ----------
    stellar_objects : `list` of `StellarObject`
        The stars to check, with light curves merged across sessions.
    significance_threshold : `float`, optional
        How many times its expected error the difference between the
        brightest and faintest session medians must be. Unitless.
    minimum_amplitude_mag : `float`, optional
        The smallest amplitude to flag, in magnitudes. By default the fixed
        `MINIMUM_LONG_TERM_AMPLITUDE_MAG`; a run passes
        `long_term_amplitude_floor_mag` of its sessions' tie spreads.
    not_compared_star_ids : `Collection` [`str`], optional
        The ids of stars to leave out: the run could not re-center them, so
        their level follows each night's seeing. Their amplitude and
        significance stay empty and they are never candidates.

    Returns
    -------
    variable_candidates : `list` [`StellarObject`]
        The stars that look like long-term variables. Each one carries
        `between_session_amplitude_mag` (magnitudes) and
        `between_session_significance` (unitless) on its photometry.
    """
    minimum_long_term_amplitude_mag = (
        resolve(MINIMUM_LONG_TERM_AMPLITUDE_MAG).value
        if minimum_amplitude_mag is None
        else minimum_amplitude_mag
    )
    if significance_threshold is None:
        significance_threshold = resolve(DEFAULT_LONG_TERM_SIGNIFICANCE_THRESHOLD).value
    variable_candidates = []
    for star in stellar_objects:
        if star.photometry is None:
            continue
        if star.id in not_compared_star_ids:
            star.photometry.between_session_amplitude_mag = None
            star.photometry.between_session_significance = None
            continue
        change = _between_session_change(star)
        if change is None:
            star.photometry.between_session_amplitude_mag = None
            star.photometry.between_session_significance = None
            continue
        amplitude_mag, significance = change
        star.photometry.between_session_amplitude_mag = round(amplitude_mag, 4)
        star.photometry.between_session_significance = round(significance, 2)
        if significance > significance_threshold and amplitude_mag >= minimum_long_term_amplitude_mag:
            variable_candidates.append(star)
    return variable_candidates


def _isolated_flagged_points(flagged: np.ndarray, above: np.ndarray) -> np.ndarray:
    """Pick the flagged points that are not part of a run on one side.

    Parameters
    ----------
    flagged : `numpy.ndarray`
        One `bool` per point: the point is beyond the clipping limit.
    above : `numpy.ndarray`
        One `bool` per point: the point is above the median (`False` means
        below).

    Returns
    -------
    isolated : `numpy.ndarray`
        One `bool` per point. `True` for a flagged point that has fewer than
        `MINIMUM_RUN_LENGTH_KEPT_AS_REAL_CHANGE` flagged neighbours in a row
        on the same side of the median, including itself.
    """
    minimum_run_length_kept_as_real_change = resolve(MINIMUM_RUN_LENGTH_KEPT_AS_REAL_CHANGE).value
    isolated = np.zeros(flagged.size, dtype=bool)
    start = 0
    while start < flagged.size:
        if not flagged[start]:
            start += 1
            continue
        end = start
        while end + 1 < flagged.size and flagged[end + 1] and above[end + 1] == above[start]:
            end += 1
        if end - start + 1 < minimum_run_length_kept_as_real_change:
            isolated[start : end + 1] = True
        start = end + 1
    return isolated


def _isolated_outlier_points_of_curve(flux_values: np.ndarray) -> np.ndarray:
    """Find the isolated outlying points of one light curve.

    A point is a candidate when it is more than 5 robust standard deviations
    (`astropy.stats.mad_std`) from the curve's median, in one pass. Only
    isolated candidates are returned (see `_isolated_flagged_points`). A
    curve whose robust spread is not above zero (or is not a number) has no
    outliers.

    This is the rule for one light curve, with astropy's own `sigma_clip`.
    `_isolated_outlier_points` applies it to many curves at once and gives
    the same answer for a curve whose values are all finite. The curves that
    have a value that is not finite are handed to this function, because
    `sigma_clip` leaves out such values when it finds its limits and a
    matrix operation would not.

    Parameters
    ----------
    flux_values : `numpy.ndarray`
        The curve's normalized fluxes.

    Returns
    -------
    outliers : `numpy.ndarray`
        One `bool` per point: the point is an isolated outlier.
    """
    if not mad_std(flux_values) > 0:
        return np.zeros(flux_values.size, dtype=bool)
    clipped_fluxes = sigma_clip(flux_values, sigma=5.0, maxiters=1, cenfunc="median", stdfunc="mad_std")
    above_median = flux_values > np.median(flux_values)
    return _isolated_flagged_points(clipped_fluxes.mask, above_median)


def _isolated_outlier_points(flux_matrix: np.ndarray) -> np.ndarray:
    """Find the isolated outlying points of many light curves of equal length.

    The same rule as `_isolated_outlier_points_of_curve`, with the same
    numbers, for every row of a matrix in a few array operations. The limits
    are ``median -/+ 5 * mad_std`` of each row. A flagged point is isolated
    when the run of flagged points on its side of the median that contains
    it is shorter than `MINIMUM_RUN_LENGTH_KEPT_AS_REAL_CHANGE`. The runs are
    found with one forward and one backward pass over the columns.

    Parameters
    ----------
    flux_matrix : `numpy.ndarray`
        One row per star, one column per frame. Every value must be finite
        (rows with a value that is not finite go through
        `_isolated_outlier_points_of_curve`).

    Returns
    -------
    outliers : `numpy.ndarray`
        A `bool` matrix of the same shape: the point is an isolated outlier.
    """
    minimum_run_length = resolve(MINIMUM_RUN_LENGTH_KEPT_AS_REAL_CHANGE).value
    star_count, frame_count = flux_matrix.shape
    median = np.median(flux_matrix, axis=1, keepdims=True)
    spread = mad_std(flux_matrix, axis=1)[:, np.newaxis]
    flagged = ((flux_matrix < median - spread * 5.0) | (flux_matrix > median + spread * 5.0)) & (spread > 0)
    # 0 is not flagged, 1 is flagged below the median, 2 is flagged above it.
    side = np.where(flagged, np.where(flux_matrix > median, 2, 1), 0)
    run_before = np.zeros((star_count, frame_count), dtype=np.int64)
    length = np.zeros(star_count, dtype=np.int64)
    for column in range(frame_count):
        continues = (side[:, column] > 0) & (side[:, column - 1] == side[:, column]) if column else False
        length = np.where(side[:, column] > 0, np.where(continues, length + 1, 1), 0)
        run_before[:, column] = length
    run_total = np.zeros((star_count, frame_count), dtype=np.int64)
    length_after = np.zeros(star_count, dtype=np.int64)
    for column in range(frame_count - 1, -1, -1):
        has_next = column < frame_count - 1
        continues = (side[:, column] > 0) & (side[:, column + 1] == side[:, column]) if has_next else False
        length_after = np.where(side[:, column] > 0, np.where(continues, length_after + 1, 1), 0)
        run_total[:, column] = run_before[:, column] + length_after - 1
    return (side > 0) & (run_total < minimum_run_length)


def _normalized_flux_error(flux: float, flux_error: float, level: float, level_error: float) -> float:
    """Find the uncertainty of a flux divided by the ensemble level.

    For the ratio ``flux / level`` with independent errors, the variances
    add: ``(flux_error / level)**2 + (flux * level_error / level**2)**2``.

    Parameters
    ----------
    flux, flux_error : `float`
        The star's flux and its 1-sigma uncertainty, in ADU per second.
    level, level_error : `float`
        The ensemble level and its 1-sigma uncertainty, in ADU per second.
        The level must be above zero.

    Returns
    -------
    error : `float`
        The 1-sigma uncertainty of the normalized flux. It has no unit.
    """
    return math.hypot(flux_error / level, flux * level_error / level**2)


def _keep_where(values: list[Any], keep: Any) -> list[Any]:
    """Keep the entries of a per-frame list that a mask marks as valid.

    Parameters
    ----------
    values : `list`
        One value per frame, or empty.
    keep : `numpy.ndarray`
        A boolean mask with one entry per frame.

    Returns
    -------
    kept : `list`
        The values where the mask is `True`. A list that is empty, or not
        as long as the mask, is returned unchanged, because pairing its
        entries with the mask by position would be a guess.
    """
    if not values or len(values) != len(keep):
        return values
    return [value for value, valid in zip(values, keep, strict=True) if valid]


def _drop_points_without_time(star: StellarObject) -> int:
    """Cut the points of a star's light curve that have no finite BJD_TDB time.

    Every per-point list is cut with one mask. When the BJD_TDB list is empty
    or not one value per point, no point has a usable time, so none stays.

    Parameters
    ----------
    star : `StellarObject`
        The star whose light curve is cut in place.

    Returns
    -------
    removed : `int`
        How many points were taken out.
    """
    photometry = star.photometry
    count = len(photometry.timestamps)
    times = photometry.time_bjd_tdb
    if len(times) == count:
        keep = np.array([math.isfinite(value) for value in times], dtype=bool)
    else:
        keep = np.zeros(count, dtype=bool)
    removed = int(count - keep.sum())
    if removed == 0:
        return 0
    for name in _PER_POINT_LISTS:
        setattr(photometry, name, _keep_where(getattr(photometry, name), keep))
    if not photometry.timestamps:
        photometry.time_bjd_tdb = []
        photometry.time_basis = None
        photometry.light_curve_withheld_reason = (
            photometry.light_curve_withheld_reason or "no point has a BJD_TDB time"
        )
    return removed


_PER_POINT_LISTS = (
    "timestamps",
    "fluxes",
    "fluxes_normalized",
    "fluxes_detrended",
    "airmasses",
    "magnitudes",
    "is_saturated",
    "flux_errors",
    "fluxes_normalized_errors",
    "fluxes_detrended_errors",
    "time_bjd_tdb",
)
"""The lists of a light curve that hold one value per point."""


def _too_few_usable_note(usable: int, needed: int, dropped: int) -> str:
    """Say why a star's light curve has too few measurements to search.

    Parameters
    ----------
    usable : `int`
        How many measurements have a finite time and brightness.
    needed : `int`
        The fewest measurements the search accepts.
    dropped : `int`
        How many measurements were left out for not being finite.

    Returns
    -------
    note : `str`
        A sentence for the result's ``note``.
    """
    plural = "s" if usable != 1 else ""
    left_out = f" ({dropped} left out for having no finite time or brightness)" if dropped else ""
    return f"Not searched: only {usable} usable measurement{plural}{left_out}; {needed} are needed."


# The faintest light curve a run saves, as a signal-to-noise: the median over
# the frames of one exposure group of a star's flux over its flux error,
# times the square root of the number of frames that gave a usable point. A
# run measures every star of the stack's list (35,000 on M 27) so that the
# sessions are tied through the stars they share, but a light curve below
# this floor cannot show a variable star, and saving 35,000 of them filled the
# star catalog and swamped the variable-star search. A star is saved when it
# reaches the floor in at least one exposure group of one session. The user
# approved 250 on 2026-12-05. Planted into the real light curves of M 27
# (three exposure groups) and M 13, sinusoids 0.1 mag from peak to peak were
# recovered by the Lomb-Scargle search, at its own false-alarm limit, half of
# the time at a signal-to-noise of 251 on M 27 (95 percent range 235 to 267)
# and 259 on the held-out M 13 (233 to 289). At 0.05 mag the half-way point
# was 611 and 600. The floor keeps 1,693 of the 57,776 stars of the M 27 list
# and 384 of the 6,130 of M 13 (partly measured: two
# targets, one camera). A group of 9 frames or fewer cannot be judged by the
# period search (`MINIMUM_POINTS_FOR_PERIOD_SEARCH`), so a star that reaches
# the floor only in such a group is saved but gets no search.
MINIMUM_LIGHT_CURVE_SIGNAL_TO_NOISE = TunedParameter(
    name="photometry.minimum_light_curve_signal_to_noise",
    default=250.0,
    unit="signal-to-noise",
    description="Smallest light-curve signal-to-noise, in one exposure group, that is saved.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-27",
    status=EvidenceStatus.MEASURED,
    measured_on=("M 27", "M 13"),
)

# A session's sky map is judged on its reference frame: of the brightest stars
# the frame itself detects, the share that have a star of the run's list within
# `MAX_CENTROID_SHIFT_PX` of the place the map puts it. With a right map nearly
# every bright detection is a listed star, and the map puts that star on it.
# With a map that is off by more than the limit (a field turned, or a map from
# another night), the listed stars fall on blank sky and a detection has a
# listed star near it only by chance. Half sits between the two cases. It is a
# design estimate and was not measured on a wrong map.
MINIMUM_BRIGHT_DETECTIONS_WITH_A_LISTED_STAR = TunedParameter(
    name="photometry.minimum_bright_detections_with_a_listed_star",
    default=0.5,
    unit="fraction",
    description="Smallest share of the brightest reference-frame detections that a listed star sits on.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-D40",
)

# How many of the frame's brightest detections the check looks at, and the
# fewest it needs to judge the map. Of 100 detections the share is known to
# within 5 percentage points; a frame with under 20 has too few to judge.
BRIGHT_DETECTIONS_JUDGED = TunedParameter(
    name="photometry.bright_detections_judged",
    default=100,
    unit="stars",
    description="How many of the reference frame's brightest detections judge its sky map.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-D40",
)
MINIMUM_DETECTIONS_TO_JUDGE_REFERENCE_MAP = TunedParameter(
    name="photometry.minimum_detections_to_judge_reference_map",
    default=20,
    unit="stars",
    description="Fewest detections the reference frame needs for its sky map to be judged.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-D40",
)


class RunCentroidDecisions:
    """Whether each star of a run is re-centered, decided once for the run.

    A star is re-centered on its own centroid, or measured at its mapped
    position, in every frame of every session alike. The first session whose
    reference frame measures the star decides: if the reference frame accepts
    the star's centroid, the star is re-centered and the centroid's offset
    from the catalog position is kept; if it refuses, the star is not
    re-centered. Later sessions carry the decision and the offset. Decided
    per session, a star at the limit of the refinement was re-centered one
    night and not the next, and its level then differed between nights.

    Attributes
    ----------
    state : `numpy.ndarray`
        For each star of the list: 0 not decided yet, 1 re-centered, -1 not
        re-centered.
    offset_ra_deg, offset_dec_deg : `numpy.ndarray`
        For a re-centered star, how far its centroid lies from the catalog
        position, in degrees. Zero elsewhere.
    """

    def __init__(self, star_count: int) -> None:
        """Start with no star decided.

        Parameters
        ----------
        star_count : `int`
            The number of stars in the run's list.
        """
        self.state = np.zeros(star_count, dtype=np.int8)
        self.offset_ra_deg = np.zeros(star_count)
        self.offset_dec_deg = np.zeros(star_count)


@dataclass(eq=False)
class SessionMeasurementPlan:
    """What a session's measuring needs, and the tables the frames fill.

    `VariabilityAnalyzer.prepare_measurement` makes the plan. `jobs` lists the
    frames to measure (slot 0 is the reference frame, already taken in).
    `VariabilityAnalyzer.take_outcome` fills one row of the tables for each
    frame that is measured, and `finish_measurement` turns the tables into
    light curves and frees them.

    Attributes
    ----------
    session_index : `int`
        The session's place in the run.
    setup : `SessionMeasurementSetup`
        What every frame of the session shares.
    jobs : `list` [`FrameJob`]
        The frames with a sky map, the reference frame first.
    slot_count : `int`
        How many frames the session has, with or without a map.
    frame_shape : `tuple` [`int`, `int`]
        The reference frame's ``(height, width)``.
    star_count : `int`
        How many stars are tracked.
    reference_crowding : `FrameMeasurement` or `None`
        The reference frame's measurement, which gives each star's crowding.
    """

    session_index: int
    setup: SessionMeasurementSetup
    jobs: list[FrameJob]
    slot_count: int
    frame_shape: tuple[int, int]
    star_count: int
    reference_crowding: FrameMeasurement | None = None
    centroid_attempts: int = 0

    def allocate(self) -> None:
        """Make the empty tables: one row per frame, one column per star."""
        shape = (self.slot_count, self.star_count)
        self.flux = np.zeros(shape)
        self.flux_error = np.zeros(shape)
        self.peak = np.full(shape, np.nan)
        self.saturated = np.zeros(shape, dtype=bool)
        self.present = np.zeros(self.slot_count, dtype=bool)
        self.timestamps: list[datetime | None] = [None] * self.slot_count
        self.airmass = np.zeros(self.slot_count)
        self.exposure_s_by_slot = np.zeros(self.slot_count)
        self.paths: list[str | None] = [None] * self.slot_count
        self.mappings: list[FrameMapping | None] = [None] * self.slot_count
        self.offsets: list[np.ndarray | None] = [None] * self.slot_count
        self.fallback_counts = np.zeros(self.star_count, dtype=np.int32)

    def store(self, job: FrameJob, measurement: FrameMeasurement) -> None:
        """Put one measured frame into its row of the tables.

        Parameters
        ----------
        job : `FrameJob`
            The frame.
        measurement : `FrameMeasurement`
            Its measurements, in the order of the tracked stars.
        """
        slot = job.slot
        self.flux[slot] = measurement.flux_per_s
        self.flux_error[slot] = measurement.flux_error_per_s
        self.peak[slot] = measurement.peak_adu
        self.saturated[slot] = measurement.is_saturated
        self.present[slot] = True
        self.timestamps[slot] = measurement.timestamp
        self.airmass[slot] = measurement.airmass
        self.exposure_s_by_slot[slot] = measurement.exposure_s
        self.paths[slot] = job.path
        self.mappings[slot] = job.mapping
        if slot == 0:
            self.reference_crowding = measurement
            return
        attempted = measurement.centroid_attempted
        self.centroid_attempts += int(attempted.sum())
        self.fallback_counts += (attempted & ~measurement.centroid_refined).astype(np.int32)
        self.offsets[slot] = measurement.centroid_offset_px[measurement.centroid_refined]

    def measured_slots(self) -> list[int]:
        """List the measured frames, in the order of their exposure start.

        Returns
        -------
        slots : `list` [`int`]
            The slots of the measured frames, earliest first.
        """
        slots = [slot for slot in range(self.slot_count) if self.present[slot]]
        return sorted(slots, key=lambda slot: self.timestamps[slot])

    def release(self) -> None:
        """Free the tables once the light curves are built."""
        for name in ("flux", "flux_error", "peak", "saturated"):
            setattr(self, name, np.zeros((0, 0)))
        self.reference_crowding = None


class VariabilityAnalyzer:
    """Analyzes a sequence of images to detect variable stars."""

    def __init__(
        self,
        config: Any = None,
        *,
        maximum_comparison_stars: int | None = None,
        ensemble_airmass_correction: bool = False,
    ) -> None:
        """Start an analyzer with no stars and no frames measured yet.

        Parameters
        ----------
        config : `Any`, optional
            Kept on the analyzer as ``self.config``. Only the observatory
            site is read from it (see `prepare_measurement`).
        maximum_comparison_stars : `int`, optional
            The most stars the session's comparison set may have. Values
            below `MINIMUM_COMPARISON_STARS` are raised to it.
        ensemble_airmass_correction : `bool`, optional
            Whether `detrend_light_curves_airmass` applies the correction
            derived from the comparison stars. Off by default, in which case
            the detrended light curve equals the normalized one.
        """
        minimum_comparison_stars = resolve(MINIMUM_COMPARISON_STARS).value
        if maximum_comparison_stars is None:
            maximum_comparison_stars = resolve(DEFAULT_MAXIMUM_COMPARISON_STARS).value
        self.config = config
        self.maximum_comparison_stars = max(maximum_comparison_stars, minimum_comparison_stars)
        self.ensemble_airmass_correction = ensemble_airmass_correction
        self.light_curves: dict[str, PhotometryResult] = {}
        self.stellar_objects: list[StellarObject] = []
        self.frame_reference_flux = {}
        self.timestamp_to_path = {}
        self.rejected_files = []
        # Frames left out because `DATE-OBS` is missing or unreadable, each
        # with the reason. Filled during `process()`. The photometry runner
        # reads it to build the `capture_timestamps` gate.
        self.frames_without_usable_date_obs: list[ExcludedFrame] = []
        # Frames left out because no plate solution places the stars in them,
        # each with the reason. The reference frame is among them when it has
        # none, and then the session has no stars. Filled during `process()`.
        # The photometry runner lists them as excluded frames.
        self.frames_without_solution: list[ExcludedFrame] = []
        # How many frames each star's own centroid was refused in (it kept
        # the frame's plate solution position instead), keyed by star id. Only
        # stars with at least one such frame appear. Filled during
        # `process()`; see `refine_star_centroid`.
        self.centroid_fallback_counts: dict[str, int] = {}
        # For each frame, keyed by timestamp: how far every star with a
        # refined centroid sat from the frame's plate solution position, in
        # pixels (`FrameMeasurement.centroid_offset_px`). A frame in which
        # every star fell back has an empty list. Filled during `process()`;
        # `centroid_shift_summary()` summarizes it for the
        # `registration_corner_displacement` gate.
        self.centroid_offsets_by_frame: dict[datetime, list[float]] = {}
        # For each frame, keyed by timestamp: the map from the reference
        # frame's pixels to the frame's, made from the two plate solutions
        # (see `FrameMapping`). Filled during `process()`.
        self.mapping_by_frame: dict[datetime, FrameMapping] = {}
        # Star measurements made in the frames after the reference frame, one
        # per star per frame. The denominator of the fallback fraction.
        self.centroid_measurement_count = 0
        self.frame_ensemble_composition: list[FrameEnsembleComposition] = []
        # How far each frame's middle moved from the reference
        # frame, keyed by timestamp: `(delta_x_shift, delta_y_shift)` in
        # pixels. Populated during `process()`; used by
        # `_apply_frame_normalization` to build each star's
        # `input_quality`.
        self.frame_registration_drift: dict[datetime, tuple[float, float]] = {}
        # The reference frame's ``(height, width)`` in pixels, set during
        # `process()`. `None` before. `_judge_light_curves` reads it to find
        # the stars that lie near the frame edge.
        self.reference_frame_shape: tuple[int, int] | None = None
        # The reference frame's sky map, set during `prepare_measurement`.
        # The run uses it to give the session's stars their sky positions.
        self.reference_wcs: Any | None = None
        # Why the reference frame's sky map does not put the circles on the
        # stars, or `None` when it does (see
        # `MINIMUM_BRIGHT_DETECTIONS_WITH_A_LISTED_STAR`).
        self.reference_map_problem: str | None = None
        # Each star's light-curve signal-to-noise, the best over the exposure
        # groups of the session, keyed by star id. Filled by
        # `finish_measurement`; the run saves the stars that reach
        # `MINIMUM_LIGHT_CURVE_SIGNAL_TO_NOISE`.
        self.light_curve_signal_to_noise: dict[str, float] = {}
        # The number of frames in this session, set at the top of
        # `process()`. `input_quality.coverage_fraction`'s denominator.
        self.total_frames = 0
        # The gain and read noise the flux errors were computed with. Set
        # during `process()`.
        self.detector_noise = DetectorNoise()
        # The exposure time of each frame, in seconds, keyed by the frame's
        # UTC exposure start. Filled during `process()`.
        self.frame_exposure_s: dict[datetime, float] = {}
        # The uncertainty of each frame's comparison-ensemble level, keyed
        # by timestamp, in the same units as `frame_reference_flux` (ADU per
        # second). Filled by `normalize_light_curves()`. Empty when the
        # comparison stars carry no errors.
        self.frame_reference_flux_error: dict[datetime, float] = {}
        # What a comparison star is divided by: the ensemble of the other
        # members, as `(level, level_error)` per timestamp, keyed by star id.
        # `level_error` is `None` without errors. A star that is not a member
        # is divided by `frame_reference_flux` instead.
        self._member_references: dict[str, dict[datetime, tuple[float, float | None]]] = {}
        # The comparison set chosen for this session, or `None` before
        # `normalize_light_curves()` has run on stars with light curves.
        self.comparison_set: ComparisonSetResult | None = None
        # Why the session's light curves could not be divided by a
        # comparison ensemble, or `None` when they were (or when
        # `normalize_light_curves()` has not run). When it is set the light
        # curves hold raw flux, which must not be mixed with another
        # session's normalized flux.
        self.normalization_failure_reason: str | None = None
        # The airmass slope the optional correction removed, as a fractional
        # change of flux per unit of airmass. `None` when it was not applied.
        self.ensemble_airmass_slope: float | None = None
        # The catalog zero point of every frame measured by `process()`, taken
        # from the raw fluxes before any frame is dropped as an outlier. `None`
        # before `process()` runs or when it measured nothing. The session id
        # is left empty; the runner fills it in.
        self.session_zero_points: SessionZeroPoints | None = None
        # What the zero point needs beyond the light curves, filled during
        # `process()`: the path of each measured frame in the order the light
        # curves hold them (the reference frame first), the largest raw pixel
        # of each star's aperture in each frame (in the same order, NaN where
        # unknown), and the camera profile's photometric linearity limit.
        self.frame_paths_in_order: list[str] = []
        self.star_peak_adu: dict[str, list[float]] = {}
        # What names the frame of every light-curve point (see
        # `name_light_curve_frames`): the session's id, the exposure start of
        # each measured frame in the order the peaks are kept in, and the
        # path of the frame that started then.
        self.session_id: str | None = None
        self.measured_timestamps: list[datetime] = []
        self.frame_path_by_timestamp: dict[datetime, str] = {}
        self.photometric_linearity_limit_adu: float | None = None
        # The noise model and the thresholds of the last
        # `identify_variable_stars()`. `None` before it runs, and when the
        # field was too small for a noise model.
        self.noise_model: NoiseModel | None = None
        self.variability_thresholds: VariabilityThresholds | None = None
        # What the scintillation term needs, set by the caller before
        # `normalize_light_curves()`: the telescope's aperture (and why it is
        # missing) and the site's height. Without an aperture no term is
        # added and the record says so.
        self.aperture_diameter_mm: float | None = None
        self.aperture_reason: str | None = "the telescope's aperture was not given"
        self.site_elevation_m = 0.0
        # The ids of the stars the run could not re-center on their own
        # centroid, set by the caller after the sessions are prepared. The
        # between-night search leaves them out (see
        # `identify_long_term_variable_candidates`). Kept here and not on the
        # stars, so nothing about it is stored.
        self.not_recentered_star_ids: set[str] = set()
        # The scintillation term added to the flux errors by
        # `normalize_light_curves()`: the record (session id left empty) and
        # the term of each frame as a fraction of a star's flux. `None` and
        # empty before it runs.
        self.scintillation: SessionScintillationRecord | None = None
        self.scintillation_fraction_by_frame: dict[datetime, float] = {}

    def load_target_images(self, target_id: str) -> list[str]:
        """Not used anymore, kept only so older code doesn't break.

        Returns
        -------
        image_paths : `list` [`str`]
            Always empty.
        """
        return []

    def process(
        self,
        image_paths: list[str],
        frame_solves: Mapping[str, FrameSolve],
        max_workers: int | None = None,
        id_prefix: str = "",
        seed_stars: list[StellarObject] | None = None,
        target_position_deg: tuple[float, float] | None = None,
        observer_site: ObservatorySite | None = None,
        seed_proper_motion: SeedProperMotion | None = None,
    ) -> None:
        """Measure the brightness of all stars across a sequence of images.

        This prepares the session (`prepare_measurement`), measures its frames
        (`measure_frames`, which starts a pool of worker processes when there
        is more than one worker and no graphics card) and builds the light
        curves (`finish_measurement`). A run of several sessions does these
        steps itself so that one pool serves every session (see
        `batch.measure_sessions`).

        Parameters
        ----------
        image_paths : `list` [`str`]
            The pictures to process. The first picture is used as the map.
        frame_solves : `Mapping` [`str`, `FrameSolve`]
            Each picture's plate solution, or the reason it has none, keyed by
            path. Every star is placed where its picture's own solution puts
            its sky position. A picture with no solution is left out and
            listed in `frames_without_solution`; no other way places the
            circles. When the first picture has none, nothing is measured.
        max_workers : `int`, optional
            How many worker processes to use. Left out, the configured number
            of workers per job, checked against this computer's CPUs and
            memory (`resolve_worker_counts`).
        id_prefix : `str`, optional
            A label to add to star names, like "Night1_Star_5".
        seed_stars : `list` [`StellarObject`], optional
            A list of specific stars to track instead of finding them
            ourselves. Each is placed from its ``right_ascension`` and
            ``declination`` (degrees) through the first picture's solution. A
            star without them is skipped.
        target_position_deg : `tuple` [`float`, `float`], optional
            The right ascension and declination of the field, in degrees
            (ICRS). With it, every light curve also gets mid-exposure
            BJD_TDB times (``time_bjd_tdb``). Without it, only the UTC
            exposure starts are recorded.
        observer_site : `ObservatorySite`, optional
            The observatory, for the BJD_TDB conversion. Without it, the
            observer is taken at Earth's center and the light curves say so
            in ``time_basis``.
        seed_proper_motion : `SeedProperMotion`, optional
            How to move the seed stars that drift (the Gaia stars outside the
            stack's area) to the date of each frame.
        """
        plan = self.prepare_measurement(
            image_paths,
            frame_solves,
            session_index=0,
            id_prefix=id_prefix,
            seed_stars=seed_stars,
            seed_proper_motion=seed_proper_motion,
            observer_site=observer_site,
        )
        if plan is None:
            return
        if max_workers is None:
            max_workers = configured_worker_count()
        if len(plan.jobs) > 1:
            logger.info("Measuring %s frames using up to %s workers...", len(plan.jobs) - 1, max_workers)
        measure_frames(
            plan.jobs[1:],
            [plan.setup],
            max_workers=max_workers,
            on_outcome=lambda job, outcome: self.take_outcome(plan, job, outcome),
        )
        self.finish_measurement(plan, target_position_deg, observer_site)

    def prepare_measurement(
        self,
        image_paths: list[str],
        frame_solves: Mapping[str, FrameSolve],
        *,
        session_index: int,
        id_prefix: str = "",
        seed_stars: list[StellarObject] | None = None,
        seed_proper_motion: SeedProperMotion | None = None,
        centroid_decisions: RunCentroidDecisions | None = None,
        observer_site: ObservatorySite | None = None,
    ) -> SessionMeasurementPlan | None:
        """Measure the reference frame and list the frames still to measure.

        The reference frame is the first picture. It is read here: its stars
        are found (or the seed stars are placed on it), its detector noise
        and its neighbor list are made, and every star is measured on it. The
        other pictures become `FrameJob`s for `measure_frames`.

        The seed stars are placed from their sky position through the
        reference frame's solution. They are measured twice on the reference
        frame. The first pass, with no centroid refinement, gives each star's
        signal-to-noise: a star with no net signal is dropped (it can never
        give a usable point), and a star below
        `MINIMUM_SIGNAL_TO_NOISE_TO_REFINE_CENTROID` is measured in later
        frames at its mapped position, with no centroid refinement. The second
        pass is the reference frame's own measurement.

        Parameters
        ----------
        image_paths : `list` [`str`]
            The session's pictures. The first is the reference frame.
        frame_solves : `Mapping` [`str`, `FrameSolve`]
            Each picture's plate solution, or why it has none.
        session_index : `int`
            The session's place in the run, carried by every `FrameJob`.
        id_prefix : `str`, optional
            A label to add to the names of detected stars.
        seed_stars : `list` [`StellarObject`], optional
            Stars to track instead of finding them (see `process`).
        seed_proper_motion : `SeedProperMotion`, optional
            Moves the drifting seed stars to each frame's date.
        centroid_decisions : `RunCentroidDecisions`, optional
            The run's decisions on which stars are re-centered, filled by the
            first session that measures each star. By default this session
            decides alone.
        observer_site : `ObservatorySite`, optional
            The observatory, for the airmass of a frame whose header names no
            site. By default the site of the configuration file.

        Returns
        -------
        plan : `SessionMeasurementPlan` or `None`
            The session's setup and jobs, with the reference frame already
            taken in as slot 0. `None` when nothing can be measured: no
            picture, no usable capture time or solution on the first
            picture, or no star.
        """
        if not image_paths:
            return None

        self.total_frames = len(image_paths)

        # 1. Reference Frame: Deep Detection (Sequential)
        reference_path = image_paths[0]
        logger.info("[1/%s] Processing Reference %s...", len(image_paths), os.path.basename(reference_path))

        reference_header, reference_raw_data = read_header_and_data(reference_path, first_hdu_only=True)
        reference_data = collapse_to_2d(reference_raw_data.astype(float))
        self.reference_frame_shape = (int(reference_data.shape[0]), int(reference_data.shape[1]))
        # Every later frame is lined up with this one pixel for pixel,
        # so they are assumed to come from the same camera. That makes
        # the reference frame's camera decide the saturation threshold.
        camera_profile = resolve_camera_profile(
            reference_header.get("INSTRUME", reference_header.get("CAMERA"))
        )
        saturation_threshold_adu = camera_profile.pixel_saturation_level_adu.value
        self.photometric_linearity_limit_adu = (
            float(camera_profile.photometric_linearity_limit_adu.value)
            if camera_profile.photometric_linearity_limit_adu is not None
            else None
        )
        # The gain and read noise behind the flux errors, for the reference
        # frame's own gain, offset and binning. Every later frame is
        # assumed to come from the same camera at the same settings, like
        # the saturation threshold above.
        # A frame with almost no exact zeros is not cut off at zero, so the
        # profile's entry from another offset may stand in (the offset
        # changes neither gain nor read noise).
        self.detector_noise = resolve_detector_noise(
            camera_profile,
            reference_header,
            clipped_at_zero=frame_is_clipped_at_zero(reference_raw_data),
        )
        if self.detector_noise.offset_fallback_note:
            logger.info(
                "The reference frame's gain and read noise: %s.", self.detector_noise.offset_fallback_note
            )
        if self.detector_noise.profile_gap_reason:
            logger.warning(
                "The camera profile gave no gain or read noise for the reference frame: %s.",
                self.detector_noise.profile_gap_reason,
            )
        try:
            reference_timestamp = read_observation_time(reference_header)
        except ObservationTimeError as error:
            # Without a capture time the reference frame cannot anchor
            # the session. Record why and stop; never use the clock.
            logger.warning("Reference frame %s rejected: %s", reference_path, error)
            self.frames_without_usable_date_obs.append(ExcludedFrame(path=reference_path, reason=str(error)))
            return None
        # The reference frame is what every later frame is mapped
        # against, so it has no computed offset of its own -- its
        # drift is zero by definition.
        self.frame_registration_drift[reference_timestamp] = (0.0, 0.0)
        reference_wcs = self._frame_wcs(reference_path, frame_solves)
        if reference_wcs is None:
            # Every star is placed through the reference frame's solution,
            # so without it no frame can be measured. Never guess a place.
            return None
        self.reference_wcs = reference_wcs

        # Stars the reference frame must show. The sky position of each is
        # what every frame's own sky map turns into a pixel position.
        if seed_stars is not None:
            seeds = [
                star
                for star in seed_stars
                if star.right_ascension is not None
                and star.declination is not None
                and math.isfinite(float(star.right_ascension))
                and math.isfinite(float(star.declination))
            ]
            sky_ra = np.array([float(star.right_ascension) for star in seeds], dtype=float)
            sky_dec = np.array([float(star.declination) for star in seeds], dtype=float)
            seed_positions = {id(star): index for index, star in enumerate(seed_stars)}
            original_indices = np.array([seed_positions[id(star)] for star in seeds], dtype=int)
        else:
            # Retry with different parameters if detection fails
            detector = None
            kernel_widths_px = resolve(REFERENCE_DETECTION_KERNEL_WIDTHS_PX).value
            thresholds_sigma = resolve(REFERENCE_DETECTION_THRESHOLDS_SIGMA).value
            for kernel_width_px, threshold_sigma in zip(kernel_widths_px, thresholds_sigma, strict=True):
                logger.info(
                    "  Attempting detection with FWHM=%.2f, Sigma=%s...", kernel_width_px, threshold_sigma
                )
                detector = SourceDetector(threshold_sigma=threshold_sigma, fwhm=kernel_width_px)
                reference_stars_detected = detector.detect(reference_data)
                if reference_stars_detected and len(reference_stars_detected) > 10:
                    logger.info("  Success! Found %s stars.", len(reference_stars_detected))
                    break

            if not reference_stars_detected:
                logger.info("No stars in reference frame (after retries). Aborting.")
                return None
            # SourceDetector already returns a list sorted by flux
            max_stars = 2000
            detected = reference_stars_detected[:max_stars]
            detected_x = np.array(
                [row.get("xcentroid", row.get("x_centroid")) for row in detected], dtype=float
            )
            detected_y = np.array(
                [row.get("ycentroid", row.get("y_centroid")) for row in detected], dtype=float
            )
            sky_ra, sky_dec = (
                np.asarray(values, dtype=float)
                for values in reference_wcs.all_pix2world(detected_x, detected_y, 0)
            )
            original_indices = np.arange(len(detected))
            seeds = []

        # The stars of the reference frame, found with a finder that also
        # lists close pairs (the run's own detections keep stars about 10 px
        # apart), so each star's sky ring can leave out its bright neighbors
        # and each star can be checked for crowding. The same list, moved by
        # each frame's plate solution, serves every frame.
        reference_neighbors = detect_neighbor_field(reference_data)
        reference_mapping = FrameMapping.from_solutions(
            reference_wcs, reference_wcs, self.reference_frame_shape
        )
        reference_job = FrameJob(reference_path, session_index, 0, reference_mapping)
        use_gpu = gpu_will_measure()
        if seed_stars is not None:
            self.reference_map_problem = self._reference_map_problem(
                reference_wcs, sky_ra, sky_dec, reference_neighbors
            )

        def setup_for(
            right_ascension: np.ndarray, declination: np.ndarray, refine: np.ndarray
        ) -> SessionMeasurementSetup:
            """Bundle what every frame of the session shares.

            Parameters
            ----------
            right_ascension, declination : `numpy.ndarray`
                The stars' sky positions, in degrees.
            refine : `numpy.ndarray`
                Which stars are re-centered on their own centroid.

            Returns
            -------
            setup : `SessionMeasurementSetup`
                The setup with this session's noise, saturation limit and
                neighbor list.
            """
            return SessionMeasurementSetup(
                right_ascension_deg=right_ascension,
                declination_deg=declination,
                refine_centroid=refine,
                reference_neighbors=reference_neighbors,
                saturation_threshold_adu=float(saturation_threshold_adu),
                noise=self.detector_noise,
                observatory_site=airmass_site,
            )

        airmass_site = (
            observer_site
            if observer_site is not None
            else load_observatory_site(self.config if self.config is not None else get_configuration())
        )
        if seed_stars is not None:
            # First pass: every star at its mapped position, to find its
            # signal-to-noise. A star with no net flux can never give a
            # usable point in any frame, so tracking it is pure cost (on
            # 2026-08-25, NGC 6888 seeded 2,439 stars across a 166-frame
            # session; two photometry workers reached ~6GB RSS each,
            # exhausted an 8GB swap, and got Siril OOM-killed). Excluding it
            # here only decides whether this call gives it a light curve.
            first_pass = measure_frame(
                reference_job,
                setup_for(sky_ra, sky_dec, np.zeros(len(sky_ra), dtype=bool)),
                use_gpu=use_gpu,
            )
            if first_pass["status"] != "success":
                logger.warning(
                    "Reference frame %s could not be measured: %s", reference_path, first_pass.get("error")
                )
                return None
            first: FrameMeasurement = first_pass["measurement"]
            has_signal = first.flux_per_s > 0
            with np.errstate(divide="ignore", invalid="ignore"):
                signal_to_noise = np.where(
                    first.flux_error_per_s > 0, first.flux_per_s / first.flux_error_per_s, 0.0
                )
            minimum_signal_to_noise = float(resolve(MINIMUM_SIGNAL_TO_NOISE_TO_REFINE_CENTROID).value)
            kept = np.flatnonzero(has_signal)
            if len(sky_ra) - kept.size:
                logger.info(
                    "  %s of %s seed stars had no detectable signal above background on the "
                    "reference frame; excluded from per-frame tracking.",
                    len(sky_ra) - kept.size,
                    len(seed_stars),
                )
            seeds = [seeds[index] for index in kept]
            sky_ra, sky_dec = sky_ra[kept], sky_dec[kept]
            original_indices = original_indices[kept]
            refine = signal_to_noise[kept] >= minimum_signal_to_noise
            # A star an earlier session decided on carries that decision.
            if centroid_decisions is None:
                centroid_decisions = RunCentroidDecisions(len(seed_stars))
            earlier = centroid_decisions.state[original_indices]
            recentered = earlier == 1
            sky_ra = np.where(recentered, sky_ra + centroid_decisions.offset_ra_deg[original_indices], sky_ra)
            sky_dec = np.where(
                recentered, sky_dec + centroid_decisions.offset_dec_deg[original_indices], sky_dec
            )
            refine = np.where(earlier == 0, refine, recentered)
        else:
            refine = np.ones(len(sky_ra), dtype=bool)
        if len(sky_ra) == 0:
            return None

        setup = setup_for(sky_ra, sky_dec, refine)
        # The reference frame is measured once more, now with the centroid
        # refinement of the stars that earn it. Detected stars are already
        # at their centroids, so they are not refined on the reference frame.
        reference_setup = (
            setup if seed_stars is not None else setup_for(sky_ra, sky_dec, np.zeros(len(sky_ra), dtype=bool))
        )
        reference_outcome = measure_frame(reference_job, reference_setup, use_gpu=use_gpu)
        if reference_outcome["status"] != "success":
            logger.warning(
                "Reference frame %s could not be measured: %s", reference_path, reference_outcome.get("error")
            )
            return None
        reference_measurement: FrameMeasurement = reference_outcome["measurement"]
        centroid_offset_ra = centroid_offset_dec = None
        if seed_stars is not None:
            # Decide once per star for the whole run whether it is
            # re-centered. A star whose own centroid the reference frame
            # accepted keeps that centroid, as a sky position, for every
            # frame of every session: each frame then starts on the star's
            # own light, so the frame's own move stays near zero and never
            # lands at the limit by chance. A star the reference frame
            # refused (a move past the limit, a saturated pixel, no light)
            # is measured at its mapped position in every frame. Left to each
            # frame, a star whose centroid lies about at the limit from its
            # catalog position was re-centered in some frames and not in
            # others, and its flux jumped by 14 percent; left to each
            # session, it differed between nights. A star an earlier session
            # decided on is not decided again.
            undecided = refine & (centroid_decisions.state[original_indices] == 0)
            settled = reference_measurement.centroid_refined & undecided
            if settled.any():
                settled_ra, settled_dec = reference_wcs.all_pix2world(
                    reference_measurement.aperture_x_px[settled],
                    reference_measurement.aperture_y_px[settled],
                    0,
                )
                offset_ra = settled_ra - sky_ra[settled]
                offset_dec = settled_dec - sky_dec[settled]
                centroid_decisions.state[original_indices[settled]] = 1
                centroid_decisions.offset_ra_deg[original_indices[settled]] = offset_ra
                centroid_decisions.offset_dec_deg[original_indices[settled]] = offset_dec
                sky_ra, sky_dec = sky_ra.copy(), sky_dec.copy()
                sky_ra[settled] = settled_ra
                sky_dec[settled] = settled_dec
            centroid_decisions.state[original_indices[undecided & ~settled]] = -1
            refine = refine & (centroid_decisions.state[original_indices] == 1)
            recentered = centroid_decisions.state[original_indices] == 1
            # A drifting star is placed on each frame's date from its catalog
            # motion; it keeps the same offset from the catalog.
            centroid_offset_ra = np.where(recentered, centroid_decisions.offset_ra_deg[original_indices], 0.0)
            centroid_offset_dec = np.where(
                recentered, centroid_decisions.offset_dec_deg[original_indices], 0.0
            )
            setup = setup_for(sky_ra, sky_dec, refine)
        reference_x, reference_y = (
            np.asarray(values, dtype=float) for values in reference_wcs.all_world2pix(sky_ra, sky_dec, 0)
        )

        if seed_stars is not None:
            stars = seeds
        else:
            stars = []
            for index, star_data in enumerate(detected):
                new_star = StellarObject(id=f"{id_prefix}Star_{index + 1}")
                new_star.star_data = star_data
                new_star.right_ascension = float(sky_ra[index])
                new_star.declination = float(sky_dec[index])
                stars.append(new_star)
        for index, star in enumerate(stars):
            if seed_stars is not None:
                star.star_data = {
                    "xcentroid": float(reference_x[index]),
                    "ycentroid": float(reference_y[index]),
                }
        self.stellar_objects = stars
        logger.info("  Initialized %s reference stars.", len(stars))

        # Each later frame is placed through its own plate solution. A frame
        # whose solution is missing or does not map the frame is left out.
        moved_stars = None
        if seed_proper_motion is not None:
            moved_stars = np.flatnonzero(np.isin(original_indices, seed_proper_motion.indices))
        jobs = [reference_job]
        for slot, path in enumerate(image_paths[1:], start=1):
            frame_wcs = self._frame_wcs(path, frame_solves)
            if frame_wcs is None:
                continue
            try:
                mapping = FrameMapping.from_solutions(reference_wcs, frame_wcs, self.reference_frame_shape)
            except FrameMappingError as mapping_error:
                self._leave_out_unsolved_frame(path, str(mapping_error))
                continue
            jobs.append(
                FrameJob(
                    path,
                    session_index,
                    slot,
                    mapping,
                    self._with_centroid_offsets(
                        self._moved_sky(path, seed_proper_motion, original_indices, moved_stars),
                        centroid_offset_ra,
                        centroid_offset_dec,
                    ),
                )
            )
        if self.frames_without_solution:
            logger.info(
                "  %s of %s frames have no plate solution and are left out.",
                len(self.frames_without_solution),
                len(image_paths),
            )

        plan = SessionMeasurementPlan(
            session_index=session_index,
            setup=setup,
            jobs=jobs,
            slot_count=len(image_paths),
            frame_shape=(int(reference_data.shape[0]), int(reference_data.shape[1])),
            star_count=len(stars),
        )
        plan.allocate()
        self.take_outcome(plan, reference_job, reference_outcome)
        # Crowding is judged on the reference frame, as before.
        plan.reference_crowding = reference_measurement
        plan.reference_timestamp = reference_timestamp
        return plan

    @staticmethod
    def _reference_map_problem(
        reference_wcs: Any, sky_ra: np.ndarray, sky_dec: np.ndarray, detections: NeighborField | None
    ) -> str | None:
        """Say whether the reference frame's sky map fits its stars.

        Parameters
        ----------
        reference_wcs : `astropy.wcs.WCS`
            The reference frame's sky map.
        sky_ra, sky_dec : `numpy.ndarray`
            The sky positions of the listed stars, in degrees.
        detections : `NeighborField` or `None`
            The stars the reference frame itself detects, with their fluxes.

        Returns
        -------
        problem : `str` or `None`
            A sentence when fewer than
            `MINIMUM_BRIGHT_DETECTIONS_WITH_A_LISTED_STAR` of the frame's
            brightest detections have a listed star within
            `MAX_CENTROID_SHIFT_PX`. `None` when the map passes, or when the
            frame has too few detections to judge it.
        """
        if detections is None or len(detections.positions) < int(
            resolve(MINIMUM_DETECTIONS_TO_JUDGE_REFERENCE_MAP).value
        ):
            return None
        listed_x, listed_y = reference_wcs.all_world2pix(sky_ra, sky_dec, 0)
        listed = np.column_stack([listed_x, listed_y])
        listed = listed[np.all(np.isfinite(listed), axis=1)]
        if listed.size == 0:
            return None
        brightest = np.argsort(-detections.fluxes)[: int(resolve(BRIGHT_DETECTIONS_JUDGED).value)]
        reach = float(resolve(MAX_CENTROID_SHIFT_PX).value)
        distance, _ = cKDTree(listed).query(detections.positions[brightest], distance_upper_bound=reach)
        share = float(np.isfinite(distance).mean())
        limit = float(resolve(MINIMUM_BRIGHT_DETECTIONS_WITH_A_LISTED_STAR).value)
        if share >= limit:
            return None
        return (
            f"only {share:.0%} of the {brightest.size} brightest stars of the reference frame "
            "have a listed star "
            f"within {reach:.1f} px (at least {limit:.0%} are expected)"
        )

    @staticmethod
    def _moved_sky(
        path: str,
        seed_proper_motion: SeedProperMotion | None,
        original_indices: np.ndarray,
        moved_stars: np.ndarray | None,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
        """Give the sky positions of the drifting stars on a frame's date.

        Parameters
        ----------
        path : `str`
            The frame.
        seed_proper_motion : `SeedProperMotion` or `None`
            Moves the drifting stars.
        original_indices : `numpy.ndarray`
            For each tracked star, its place in the list the caller gave.
        moved_stars : `numpy.ndarray` or `None`
            The tracked stars that drift.

        Returns
        -------
        moved : `tuple` or `None`
            ``(tracked-star indices, ra_deg, dec_deg)`` of the drifting stars
            on the frame's date, or `None` when no star drifts or the frame
            has no usable date.
        """
        if seed_proper_motion is None or moved_stars is None or moved_stars.size == 0:
            return None
        try:
            observation_time = Time(
                read_observation_time(read_header(path, first_hdu_only=True)), scale="utc"
            )
        except (ObservationTimeError, *FITS_READ_ERRORS):
            return None
        moved_ra, moved_dec = seed_proper_motion.positions_at(observation_time)
        # Each tracked drifting star's place among the list's drifting stars,
        # found by sorting, not by a loop over tens of thousands of stars.
        drifting = seed_proper_motion.indices
        by_index = np.argsort(drifting)
        rows = by_index[np.searchsorted(drifting[by_index], original_indices[moved_stars])]
        return moved_stars, moved_ra[rows], moved_dec[rows]

    @staticmethod
    def _with_centroid_offsets(
        moved: tuple[np.ndarray, np.ndarray, np.ndarray] | None,
        offset_ra: np.ndarray | None,
        offset_dec: np.ndarray | None,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
        """Add each drifting star's centroid offset to its sky position.

        Parameters
        ----------
        moved : `tuple` or `None`
            The result of `_moved_sky`.
        offset_ra, offset_dec : `numpy.ndarray` or `None`
            For each tracked star, how far the reference frame's own centroid
            lies from the catalog position, in degrees (zero when the star was
            not re-centered). `None` when there are no such offsets.

        Returns
        -------
        moved : `tuple` or `None`
            The drifting stars' indices and their positions with the offsets.
        """
        if moved is None or offset_ra is None or offset_dec is None:
            return moved
        indices, moved_ra, moved_dec = moved
        return indices, moved_ra + offset_ra[indices], moved_dec + offset_dec[indices]

    def take_outcome(self, plan: SessionMeasurementPlan, job: FrameJob, outcome: dict[str, Any]) -> None:
        """Take one measured frame into the session's tables.

        Parameters
        ----------
        plan : `SessionMeasurementPlan`
            The session's plan.
        job : `FrameJob`
            The frame that was measured.
        outcome : `dict`
            What `measure_frame` returned for it. A frame with no usable
            capture time is listed in `frames_without_usable_date_obs`; a
            frame that could not be read or measured is logged and left out.
        """
        status = outcome.get("status")
        if status == "skipped":
            self.frames_without_usable_date_obs.append(
                ExcludedFrame(path=job.path, reason=str(outcome.get("error")))
            )
            return
        measurement = outcome.get("measurement")
        if status != "success" or measurement is None:
            logger.warning("Frame %s was not measured: %s", job.path, outcome.get("error"))
            return
        plan.store(job, measurement)

    def finish_measurement(
        self,
        plan: SessionMeasurementPlan,
        target_position_deg: tuple[float, float] | None,
        observer_site: ObservatorySite | None,
    ) -> None:
        """Build every star's light curve from the measured frames.

        The frames are taken in the order of their exposure start. Each star
        gets a `PhotometryResult` with one point per measured frame, the
        crowding of the reference frame, and (with a target position) its
        BJD_TDB times. The catalog zero point of every frame is found here
        too, from the raw fluxes.

        Parameters
        ----------
        plan : `SessionMeasurementPlan`
            The session's plan, with its frames taken in.
        target_position_deg : `tuple` [`float`, `float`] or `None`
            Right ascension and declination of the field, in degrees.
        observer_site : `ObservatorySite` or `None`
            The observatory, for the BJD_TDB conversion.
        """
        order = plan.measured_slots()
        if not order or plan.reference_crowding is None:
            return
        timestamps = [plan.timestamps[slot] for slot in order]
        airmasses = [float(plan.airmass[slot]) for slot in order]
        reference_row = order.index(0)
        self.frame_paths_in_order = [plan.paths[slot] for slot in order]
        self.measured_timestamps = list(timestamps)
        self.frame_path_by_timestamp = {
            plan.timestamps[slot]: plan.paths[slot] for slot in order if plan.paths[slot] is not None
        }
        for slot in order:
            self.frame_exposure_s[plan.timestamps[slot]] = float(plan.exposure_s_by_slot[slot])
        if len(order) > 1:
            self.centroid_measurement_count = plan.centroid_attempts
            for slot in order:
                if slot == 0:
                    continue
                timestamp = plan.timestamps[slot]
                self.centroid_offsets_by_frame[timestamp] = plan.offsets[slot]
                self.mapping_by_frame[timestamp] = plan.mappings[slot]
                self.timestamp_to_path[timestamp] = plan.paths[slot]
                self.frame_registration_drift[timestamp] = (
                    float(plan.mappings[slot].shift_x),
                    float(plan.mappings[slot].shift_y),
                )
        fallback_stars = np.flatnonzero(plan.fallback_counts)
        for index in fallback_stars:
            self.centroid_fallback_counts[self.stellar_objects[int(index)].id] = int(
                plan.fallback_counts[index]
            )

        reference = plan.reference_crowding
        flux_table = plan.flux[order].T
        error_table = plan.flux_error[order].T
        saturated_table = plan.saturated[order].T
        peak_table = plan.peak[order].T
        gain_assumed = self.detector_noise.gain_is_assumed
        read_noise_assumed = self.detector_noise.read_noise_is_assumed
        chunk = 2000
        for start in range(0, len(self.stellar_objects), chunk):
            stop = min(start + chunk, len(self.stellar_objects))
            fluxes = flux_table[start:stop].tolist()
            errors = error_table[start:stop].tolist()
            saturated = saturated_table[start:stop].tolist()
            peaks = peak_table[start:stop].tolist()
            for offset, star in enumerate(self.stellar_objects[start:stop]):
                index = start + offset
                distance = float(reference.nearest_neighbor_distance_px[index])
                ratio = float(reference.nearest_neighbor_flux_ratio[index])
                photometry = PhotometryResult(
                    errors_assume_unit_gain=gain_assumed,
                    errors_assume_zero_read_noise=read_noise_assumed,
                    nearest_neighbor_distance_px=None if math.isnan(distance) else distance,
                    nearest_neighbor_flux_ratio=ratio if math.isfinite(ratio) else None,
                    masked_sky_fraction=float(reference.masked_sky_fraction[index]),
                    crowded=bool(reference.crowded[index]),
                )
                photometry.timestamps.extend(timestamps)
                photometry.fluxes.extend(fluxes[offset])
                photometry.flux_errors.extend(errors[offset])
                photometry.is_saturated.extend(saturated[offset])
                photometry.airmasses.extend(airmasses)
                star.photometry = photometry
                star.flux = fluxes[offset][reference_row]
                self.star_peak_adu[star.id] = peaks[offset]
        self._record_light_curve_signal_to_noise(plan, order)
        self._record_catalog_zero_points(plan.frame_shape)
        self._record_barycentric_times(target_position_deg, observer_site)
        plan.release()
        logger.info("Measurement complete: %s frames of %s stars.", len(order), len(self.stellar_objects))

    def name_light_curve_frames(self) -> None:
        """Name each light-curve point's frame; drop points with no time.

        The store keeps one row per star and frame, and every stored point
        needs a BJD_TDB time. A point with no finite time (the field's
        position was unknown, or the conversion failed) is taken out of every
        list of its light curve, and one warning gives the totals. For the
        points that stay, each star is told the frame, the session and
        whether the aperture reached the camera's nonlinear range
        (`attach_light_curve_frames`). The measurement works on a single
        collapsed image, so no Bayer channel is recorded. Run this after the
        light curves are final (see `analyze_session`).
        """
        peak_position = {timestamp: index for index, timestamp in enumerate(self.measured_timestamps)}
        limit = self.photometric_linearity_limit_adu
        points_dropped = 0
        stars_emptied = 0
        for star in self.stellar_objects:
            photometry = star.photometry
            if photometry is None or not photometry.timestamps:
                continue
            removed = _drop_points_without_time(star)
            points_dropped += removed
            if not photometry.timestamps:
                stars_emptied += 1
                continue
            peaks = self.star_peak_adu.get(star.id) or []
            frames: list[LightCurveFrame] = []
            for timestamp in photometry.timestamps:
                position = peak_position.get(timestamp)
                peak = peaks[position] if position is not None and position < len(peaks) else math.nan
                nonlinear = bool(peak > limit) if limit is not None and math.isfinite(peak) else None
                frames.append(
                    LightCurveFrame(
                        frame_path=self.frame_path_by_timestamp.get(timestamp),
                        session_id=self.session_id,
                        nonlinear=nonlinear,
                    )
                )
            attach_light_curve_frames(star, frames)
        if points_dropped:
            logger.warning(
                "Session %s: %s light-curve point(s) have no BJD_TDB time (the field's sky position or the "
                "time conversion was unavailable) and are not stored; %s star(s) have no point left.",
                self.session_id or "(unnamed)",
                points_dropped,
                stars_emptied,
            )

    def _record_light_curve_signal_to_noise(self, plan: SessionMeasurementPlan, order: list[int]) -> None:
        """Find each star's light-curve signal-to-noise, best group.

        For each group of frames with one exposure time, a star's value is the
        median of its flux over its flux error across the group's frames,
        times the square root of the number of frames that gave a usable point
        (a measured flux with an error above zero). The star keeps its best
        group. It reads the raw measurements, before any frame or point is
        dropped by the normalization.

        Parameters
        ----------
        plan : `SessionMeasurementPlan`
            The session's plan, with its frames taken in.
        order : `list` [`int`]
            The measured frames' slots, in the order of their exposure start.
        """
        exposures = np.round(plan.exposure_s_by_slot[order], 3)
        best = np.zeros(len(self.stellar_objects))
        for exposure in np.unique(exposures):
            slots = [slot for slot, value in zip(order, exposures, strict=True) if value == exposure]
            flux = plan.flux[slots]
            error = plan.flux_error[slots]
            usable = (error > 0) & np.isfinite(flux)
            ratio = np.where(usable, flux / np.where(usable, error, 1.0), np.nan)
            counts = usable.sum(axis=0)
            with warnings.catch_warnings():
                # A star with no usable point has an all-NaN column.
                warnings.simplefilter("ignore", category=RuntimeWarning)
                median_ratio = np.nanmedian(ratio, axis=0)
            group_value = np.where(counts > 0, median_ratio * np.sqrt(counts), 0.0)
            best = np.maximum(best, np.nan_to_num(group_value, nan=0.0))
        self.light_curve_signal_to_noise = {
            star.id: float(value) for star, value in zip(self.stellar_objects, best, strict=True)
        }

    def _record_catalog_zero_points(self, frame_shape: tuple[int, int]) -> None:
        """Find the catalog zero point of every frame measured so far.

        This reads the raw fluxes, so it runs right after the measurement and
        before the normalization drops any frame. A failure here is logged
        and leaves `session_zero_points` empty; it never fails the run.

        Parameters
        ----------
        frame_shape : `tuple` [`int`, `int`]
            The shape of the reference frame's pixel array,
            ``(height, width)``.
        """
        try:
            self.session_zero_points = session_zero_points(
                "",
                self.stellar_objects,
                self.frame_paths_in_order,
                frame_shape,
                photometric_linearity_limit_adu=self.photometric_linearity_limit_adu,
                peak_adu_by_star_id=self.star_peak_adu,
                errors_assume_unit_gain=self.detector_noise.gain_is_assumed,
            )
        except (*DATA_ERRORS, np.linalg.LinAlgError) as zero_point_error:
            logger.warning("Catalog zero points could not be computed: %s", zero_point_error)
            self.session_zero_points = None

    def centroid_shift_summary(self) -> CentroidShiftSummary | None:
        """Summarize how far star centroids sat from their solution positions.

        The result feeds the ``registration_corner_displacement`` gate. It is
        built from the per-frame offsets that `process()` recorded.

        Returns
        -------
        summary : `CentroidShiftSummary` or `None`
            The median and 95th-percentile per-star offset, the fraction of
            star measurements that fell back, the worst frame, and the
            corner displacement of the frames. `None` when the session had no
            frame after the reference frame.
        """
        return summarize_centroid_shifts(
            self.centroid_offsets_by_frame,
            self.centroid_measurement_count,
            sum(self.centroid_fallback_counts.values()),
            mappings_by_frame=self.mapping_by_frame,
        )

    def _leave_out_unsolved_frame(self, path: str, reason: str) -> None:
        """Leave a frame out because no plate solution places its stars.

        The reason is logged as a warning, so the job lists it, and kept in
        `frames_without_solution`, so the run's excluded frames name it.

        Parameters
        ----------
        path : `str`
            The frame.
        reason : `str`
            A short sentence that says why it has no usable solution.
        """
        logger.warning("Frame %s is left out of photometry: %s.", os.path.basename(path), reason)
        self.frames_without_solution.append(ExcludedFrame(path=path, reason=f"no plate solution: {reason}"))

    def _frame_wcs(self, path: str, frame_solves: Mapping[str, FrameSolve]) -> Any | None:
        """Read a frame's sky map from its plate solution, or leave it out.

        Parameters
        ----------
        path : `str`
            The frame.
        frame_solves : `Mapping` [`str`, `FrameSolve`]
            The session's solutions, keyed by path.

        Returns
        -------
        wcs : `astropy.wcs.WCS` or `None`
            The frame's sky map, or `None` when it has no usable solution
            (the frame is then recorded in `frames_without_solution`).
        """
        solve = frame_solves.get(path)
        if solve is None or solve.header is None:
            self._leave_out_unsolved_frame(path, solve.reason if solve and solve.reason else "not solved")
            return None
        try:
            return wcs_from_solved_header(solve.header)
        except FrameMappingError as read_error:
            self._leave_out_unsolved_frame(path, str(read_error))
            return None

    def _record_barycentric_times(
        self, target_position_deg: tuple[float, float] | None, observer_site: ObservatorySite | None
    ) -> None:
        """Give every light curve its mid-exposure BJD_TDB times.

        The conversion runs once for all frames of the session, then each
        star takes the value for each of its timestamps. Nothing is
        recorded without a target position, because the barycentric
        correction depends on the direction of the target.

        Parameters
        ----------
        target_position_deg : `tuple` [`float`, `float`] or `None`
            Right ascension and declination of the field, in degrees.
        observer_site : `ObservatorySite` or `None`
            The observatory, or `None` to take the observer at Earth's
            center.
        """
        if target_position_deg is None:
            return
        frame_starts = sorted(self.frame_exposure_s)
        if not frame_starts:
            return
        try:
            bjd_values = barycentric_julian_dates(
                frame_starts,
                [self.frame_exposure_s[start] for start in frame_starts],
                target_position_deg[0],
                target_position_deg[1],
                observer_site,
            )
        except (ValueError, OverflowError) as time_error:
            # An out-of-range position or date. The UTC times stay usable.
            logger.warning("BJD_TDB times could not be computed: %s", time_error)
            return
        bjd_by_start = dict(zip(frame_starts, (float(value) for value in bjd_values), strict=True))
        basis = time_basis_for(observer_site)
        for star in self.stellar_objects:
            light_curve = star.photometry
            if light_curve is None or not all(stamp in bjd_by_start for stamp in light_curve.timestamps):
                continue
            light_curve.time_bjd_tdb = [bjd_by_start[stamp] for stamp in light_curve.timestamps]
            light_curve.time_basis = basis

    def _listed_variable_sources(self, table: Any, selection: Any) -> str:
        """Say which catalogs listed the stars left out as variable.

        Parameters
        ----------
        table : `FluxTable`
            The flux table the comparison set was chosen from.
        selection : `ComparisonSelection`
            The choice, with the rows left out as listed variable.

        Returns
        -------
        text : `str`
            ``" (SIMBAD 3, VSX 2, Gaia DR3 1)"``, or an empty string when
            none was left out. A star two catalogs list counts under each.
        """
        left_out = {table.star_ids[row] for row in selection.listed_variable_rows}
        if not left_out:
            return ""
        from astrometricslib.pipelines.shared.stored_variability import count_listed_by_source

        counts = count_listed_by_source(star for star in self.stellar_objects if star.id in left_out)
        return f" (SIMBAD {counts['SIMBAD']}, VSX {counts['VSX']}, Gaia DR3 {counts['Gaia DR3']})"

    def normalize_light_curves(self) -> None:
        """Perform differential photometry against a fixed comparison set.

        Chooses the session's comparison stars once (see
        `comparison_ensemble`), builds their weighted ensemble signal for
        every frame, rejects frames whose signal is an outlier (a cloud, a
        tracking loss), and divides every star's flux by the signal. A
        comparison star is divided by the ensemble of the other members. Each
        star's own outlying measurements are then sigma-clipped.

        Frames in which too few stars were measured, and frames rejected as
        outliers, are removed from every light curve. When no usable
        comparison set can be built, every light curve is left unnormalized
        and `comparison_set` records the stars that were found.
        """
        if not self.stellar_objects:
            return

        self._add_scintillation_term()
        self.comparison_set = None
        self.normalization_failure_reason = None
        self.frame_reference_flux = {}
        self.frame_reference_flux_error = {}
        self._member_references = {}
        self.frame_ensemble_composition = []

        table = build_flux_table(self.stellar_objects)
        if table is None:
            self.normalization_failure_reason = "no star has a positive flux in any frame"
            logger.warning(
                "  Normalization: %s.", self.normalization_failure_reason, extra=SESSION_NOTICE_LOG_EXTRA
            )
            self._apply_frame_normalization()
            return
        selection = select_comparison_set(table, self.maximum_comparison_stars)
        self.comparison_set = set_result(table, selection)
        logger.info("  Comparison pool: %s.", describe_comparison_pool(table, selection))
        member_count = len(selection.member_rows)
        logger.info(
            "  Comparison set: %s of %s candidates kept (%s dropped as not constant, %s left out as "
            "listed variable%s), %s frames, errors %s.",
            member_count,
            selection.candidate_count,
            len(selection.vetted_out_rows),
            len(selection.listed_variable_rows),
            self._listed_variable_sources(table, selection),
            len(table.timestamps),
            "from the CCD equation" if selection.uses_errors else "estimated from the light curves",
        )
        if member_count < 2:
            self.normalization_failure_reason = describe_missing_comparison_stars(table, selection)
            logger.warning(
                "  Normalization: %s usable comparison star(s) (%s); leaving raw light curves intact.",
                member_count,
                self.normalization_failure_reason,
                extra=SESSION_NOTICE_LOG_EXTRA,
            )
            self._apply_frame_normalization()
            return

        member_rows = list(selection.member_rows)
        member_fluxes = table.fluxes[member_rows]
        member_errors = table.errors[member_rows] if selection.uses_errors else None
        every_frame = np.ones(len(table.timestamps), dtype=bool)
        signal = build_ensemble_signal(member_fluxes, member_errors, every_frame)
        # A member can be missing from a frame (no error, as at the frame
        # edge). A frame in which fewer than two members were measured has no
        # trustworthy level, so it leaves the light curves like a rejected one.
        measured_members = np.isfinite(member_fluxes).sum(axis=0)
        self.frame_ensemble_composition = [
            FrameEnsembleComposition(
                frame_path=self.timestamp_to_path.get(timestamp, "Unknown"),
                ensemble_size=int(measured_members[column]),
                excluded_comparison_star_ids=[
                    table.star_ids[row]
                    for position, row in enumerate(member_rows)
                    if not np.isfinite(member_fluxes[position, column])
                ],
            )
            for column, timestamp in enumerate(table.timestamps)
        ]
        too_few = measured_members < 2
        if too_few.any():
            self._record_frames_with_too_few_members([
                stamp for stamp, thin in zip(table.timestamps, too_few.tolist(), strict=True) if thin
            ])
        kept = self._reject_outlier_frames({
            timestamp: level
            for timestamp, level, thin in zip(
                table.timestamps, signal.level.tolist(), too_few.tolist(), strict=True
            )
            if not thin
        })
        frame_mask = np.array([timestamp in kept for timestamp in table.timestamps])
        if not frame_mask.all() and frame_mask.sum() >= 2:
            signal = build_ensemble_signal(member_fluxes, member_errors, frame_mask)
        self._record_ensemble_signal(
            table.timestamps, frame_mask, signal, [table.star_ids[row] for row in member_rows]
        )
        self._record_levels_outside_the_fit(
            table, member_rows, selection.uses_errors, frame_mask, member_fluxes, member_errors
        )
        self._apply_frame_normalization()
        self._record_comparison_scatter()

    def _record_frames_with_too_few_members(self, timestamps: list[datetime]) -> None:
        """Name the frames that leave the light curves for lack of stars.

        Parameters
        ----------
        timestamps : `list` [`datetime.datetime`]
            The frames in which fewer than two comparison stars were measured.
        """
        for timestamp in timestamps:
            path = self.timestamp_to_path.get(timestamp, "Unknown")
            if path not in self.rejected_files:
                self.rejected_files.append(path)
        logger.warning(
            "  Comparison set: %s frame(s) measured fewer than 2 of the comparison stars and leave the "
            "light curves: %s.",
            len(timestamps),
            ", ".join(stamp.isoformat() for stamp in timestamps),
            extra=SESSION_NOTICE_LOG_EXTRA,
        )

    def _add_scintillation_term(self) -> None:
        """Add the scintillation term to every point's flux error, once.

        The CCD equation has no scintillation term, so a bright star scatters
        more than its error says. The term is Young's prediction for each
        frame times a coefficient measured from this session's comparison
        stars (see `scintillation_term`). The comparison selection and
        weights that follow therefore see the larger errors. A second call
        changes nothing, so the term is never added twice.
        """
        if self.scintillation is not None:
            return
        term = build_scintillation_term(
            self.stellar_objects,
            self.frame_exposure_s,
            self.aperture_diameter_mm,
            self.aperture_reason,
            self.site_elevation_m,
            self.maximum_comparison_stars,
        )
        self.scintillation = term.record
        self.scintillation_fraction_by_frame = term.fraction_by_timestamp
        add_scintillation_in_quadrature(self.stellar_objects, term.fraction_by_timestamp)
        if term.record.reason is not None:
            logger.info("  Scintillation term: %s.", term.record.reason)
        if term.record.coefficient is not None:
            logger.info(
                "  Scintillation term: coefficient %.2f (%s), %.1f mmag per point at the median.",
                term.record.coefficient,
                term.record.source,
                term.record.used_mmag or 0.0,
            )

    def _record_levels_outside_the_fit(
        self,
        table: Any,
        member_rows: list[int],
        uses_errors: bool,
        frame_mask: np.ndarray,
        member_fluxes: np.ndarray,
        member_errors: np.ndarray | None,
    ) -> None:
        """Give the frames that did not take part in the fit their own level.

        These frames measured few stars (a lost field, cloud, or a short
        exposure), so they were left out of choosing the comparison set. Their
        measurements stay in the light curves, normalized with the comparison
        stars that were measured in them. A frame with fewer than two such
        stars is not normalized and drops out of the light curves. One warning
        names every frame that was left out of the fit and says which of them
        could not be normalized.

        Parameters
        ----------
        table : `FluxTable`
            The session's fluxes.
        member_rows : `list` [`int`]
            The rows of the comparison stars.
        uses_errors : `bool`
            Whether the CCD-equation errors set the weights.
        frame_mask : `numpy.ndarray`
            One `bool` per fit frame, `True` for a frame that was kept.
        member_fluxes, member_errors : `numpy.ndarray`
            The members' fluxes and errors in the fit frames.
        """
        if not table.unusable_timestamps:
            return
        levels = levels_for_frames_outside_the_fit(
            member_fluxes,
            member_errors,
            frame_mask,
            table.unusable_fluxes[member_rows],
            table.unusable_errors[member_rows] if uses_errors else None,
        )
        member_ids = [table.star_ids[row] for row in member_rows]
        not_normalized: list[datetime] = []
        for column, timestamp in enumerate(table.unusable_timestamps):
            if not np.isfinite(levels.level[column]):
                not_normalized.append(timestamp)
                continue
            self.frame_reference_flux[timestamp] = float(levels.level[column])
            if levels.level_error is not None:
                self.frame_reference_flux_error[timestamp] = float(levels.level_error[column])
            for row, star_id in enumerate(member_ids):
                value = float(levels.member_levels[row, column])
                if np.isfinite(value):
                    error = (
                        float(levels.member_level_errors[row, column])
                        if levels.member_level_errors is not None
                        else None
                    )
                    self._member_references.setdefault(star_id, {})[timestamp] = (value, error)
            self.frame_ensemble_composition.append(
                FrameEnsembleComposition(
                    frame_path=self.timestamp_to_path.get(timestamp, "Unknown"),
                    ensemble_size=int(levels.member_counts[column]),
                    excluded_comparison_star_ids=[
                        star_id
                        for row, star_id in enumerate(member_ids)
                        if not np.isfinite(levels.member_levels[row, column])
                    ],
                )
            )
        logger.warning(
            "  Comparison set: %s frame(s) measured too few stars to help choose it and were left out of "
            "the fit; each is still normalized with the comparison stars measured in it%s: %s.",
            len(table.unusable_timestamps),
            (
                f" ({len(not_normalized)} had fewer than 2 and leave the light curves)"
                if not_normalized
                else ""
            ),
            ", ".join(stamp.isoformat() for stamp in table.unusable_timestamps),
        )

    def _record_ensemble_signal(
        self, timestamps: tuple[datetime, ...], frame_mask: np.ndarray, signal: Any, member_ids: list[str]
    ) -> None:
        """Store the ensemble signal of the frames that were kept.

        Parameters
        ----------
        timestamps : `tuple` [`datetime.datetime`]
            The usable frames, oldest first.
        frame_mask : `numpy.ndarray`
            One `bool` per frame, `True` for a frame that was kept.
        signal : `EnsembleSignal`
            The ensemble level of every usable frame.
        member_ids : `list` [`str`]
            The comparison stars, in the order of `signal.member_levels`.
        """
        levels = signal.level.tolist()
        errors = signal.level_error.tolist() if signal.level_error is not None else None
        member_levels = signal.member_levels.tolist()
        member_errors = (
            signal.member_level_errors.tolist() if signal.member_level_errors is not None else None
        )
        kept_columns = [column for column, keep in enumerate(frame_mask.tolist()) if keep]
        for column in kept_columns:
            self.frame_reference_flux[timestamps[column]] = levels[column]
            if errors is not None:
                self.frame_reference_flux_error[timestamps[column]] = errors[column]
        for row, star_id in enumerate(member_ids):
            self._member_references[star_id] = {
                timestamps[column]: (
                    member_levels[row][column],
                    member_errors[row][column] if member_errors is not None else None,
                )
                for column in kept_columns
            }

    def _record_comparison_scatter(self) -> None:
        """Measure how well the comparison stars agree after normalization.

        For each comparison star the scatter of its normalized light curve is
        ``2.5 log10(1 + CV)``, and the error its propagated uncertainties
        predict is ``2.5 log10(1 + median(sigma / flux))``. The set's values
        are the medians over its members. Also records how many comparison
        stars were used in each frame, which is the same number for every
        frame of a fixed set.
        """
        if self.comparison_set is None:
            return
        member_ids = set(self.comparison_set.star_ids)
        scatters: list[float] = []
        expected: list[float] = []
        for star in self.stellar_objects:
            if star.id not in member_ids or star.photometry is None:
                continue
            fluxes = np.array(star.photometry.fluxes_normalized, dtype=float)
            if fluxes.size < 3 or not np.all(np.isfinite(fluxes)) or np.mean(fluxes) <= 0:
                continue
            scatters.append(fractional_to_magnitudes(float(np.std(fluxes, ddof=1) / np.mean(fluxes))))
            errors = np.array(star.photometry.fluxes_normalized_errors, dtype=float)
            if errors.size == fluxes.size:
                expected.append(fractional_to_magnitudes(float(np.median(errors / fluxes))))
        self.comparison_set = replace(
            self.comparison_set,
            scatter_mag=float(np.median(scatters)) if scatters else None,
            expected_error_mag=float(np.median(expected)) if expected else None,
            frame_sizes=tuple(composition.ensemble_size for composition in self.frame_ensemble_composition),
        )

    def _reject_outlier_frames(self, levels: dict[datetime, float]) -> set[datetime]:
        """Reject the frames whose ensemble level is a statistical outlier.

        A frame whose ensemble level is an outlier against every other
        frame's is more likely a clouded-out or otherwise bad frame than a
        real brightness signal, so it is rejected outright (its path is
        added to `self.rejected_files`). The test is a 3-sigma clip about the
        median, using the median absolute deviation. A frame is kept when it
        is not an outlier against its neighbors either (see
        `clipped_against_local_trend`), so a slow drift of the level, such
        as a drift out of focus, does not reject frames. It needs at least
        `MINIMUM_FRAMES_FOR_OUTLIER_REJECTION` frames.

        Parameters
        ----------
        levels : `dict` [`datetime.datetime`, `float`]
            The ensemble level of each frame, in ADU per second.

        Returns
        -------
        kept : `set` [`datetime.datetime`]
            The frames that were not rejected.
        """
        minimum_frames_for_outlier_rejection = resolve(MINIMUM_FRAMES_FOR_OUTLIER_REJECTION).value
        factors_list = sorted(levels.items())
        if len(factors_list) < minimum_frames_for_outlier_rejection:
            return {timestamp for timestamp, _ in factors_list}

        times = [item[0] for item in factors_list]
        factors = np.array([item[1] for item in factors_list])

        # MAD-based robust clipping via astropy.stats.sigma_clip
        # (Hampel 1974 convention). The historical in-house loop
        # used z = 0.6745*(x - median)/MAD with |z| < 3.0; astropy's
        # mad_std multiplies MAD by 1.4826 = 1/0.6745, so sigma=3.0
        # with stdfunc="mad_std" applies the identical rejection
        # criterion. maxiters=3 matches the previous three-round
        # loop. The mad_std == 0 guard preserves the historical
        # behavior of skipping clipping entirely when more than
        # half the factors are identical (MAD collapses to zero).
        if mad_std(factors) == 0:
            mask = np.ones(len(factors), dtype=bool)
        else:
            clipped_factors = sigma_clip(factors, sigma=3.0, maxiters=3, cenfunc="median", stdfunc="mad_std")
            mask = ~clipped_factors.mask
            # A frame that is an outlier against the whole night but not
            # against its neighbors is part of a slow trend (a drift out of
            # focus, say), and stays.
            mask |= ~clipped_against_local_trend(factors, int(resolve(OUTLIER_TREND_WINDOW_FRAMES).value))

        kept: set[datetime] = set()
        for timestamp, valid in zip(times, mask.tolist(), strict=True):
            if valid:
                kept.add(timestamp)
                continue
            path = self.timestamp_to_path.get(timestamp, "Unknown")
            if path not in self.rejected_files:
                self.rejected_files.append(path)
                logger.info("  [REJECTED] Global Frame Outlier: %s", os.path.basename(path))
        return kept

    def _reference_for(self, star_id: str, timestamp: datetime) -> tuple[float, float | None] | None:
        """Find what a star's flux is divided by in one frame.

        Parameters
        ----------
        star_id : `str`
            The star being normalized.
        timestamp : `datetime.datetime`
            The frame's exposure start.

        Returns
        -------
        reference : `tuple` [`float`, `float` or `None`] or `None`
            The ensemble level and its error, both in ADU per second. A
            comparison star gets the level built from the other members. Any
            other star gets the full ensemble. The error is `None` when the
            comparison stars have no errors. `None` when the frame has no
            ensemble level (it was rejected, or too few stars were measured).
        """
        own = self._member_references.get(star_id)
        if own is not None:
            return own.get(timestamp)
        if timestamp not in self.frame_reference_flux:
            return None
        return self.frame_reference_flux[timestamp], self.frame_reference_flux_error.get(timestamp)

    def _remove_saturated_points(self) -> None:
        """Remove every star's saturated points from its light curve.

        A frame in which a star's aperture held saturated pixels gives a
        flux that no longer rises with the star's brightness (see
        `compute_saturated_pixel_fraction` and `is_saturation_significant`
        in `pipelines.shared.quality.saturation`). Such a point would look
        like a dip or a flat top, so it is taken out before the
        normalization, the variability indices, the scatter figures and the
        period and dip searches, and it is not stored as a normal point.

        Every per-frame array is cut with the same mask, so they stay
        aligned, and each star's count is kept in `saturated_points_removed`.
        A star with no point left gets `light_curve_withheld_reason`. The
        removal is logged as one warning that names the totals, so the run's
        warning list shows it. A star whose saturation flags do not line up
        with its points (an older, truncated record) is left as it is,
        because pairing them by position would be a guess.
        """
        stars_affected = 0
        points_removed = 0
        saturated_in_every_frame: list[str] = []
        for star in self.stellar_objects:
            photometry = star.photometry
            if photometry is None:
                continue
            flags = photometry.is_saturated or []
            if not any(flags) or len(flags) != len(photometry.timestamps):
                continue
            keep = np.array([not flag for flag in flags], dtype=bool)
            removed = int(len(keep) - keep.sum())
            photometry.timestamps = _keep_where(photometry.timestamps, keep)
            photometry.fluxes = _keep_where(photometry.fluxes, keep)
            photometry.is_saturated = _keep_where(photometry.is_saturated, keep)
            photometry.airmasses = _keep_where(photometry.airmasses, keep)
            photometry.flux_errors = _keep_where(photometry.flux_errors, keep)
            photometry.time_bjd_tdb = _keep_where(photometry.time_bjd_tdb, keep)
            if not photometry.time_bjd_tdb:
                photometry.time_basis = None
            photometry.saturated_points_removed += removed
            stars_affected += 1
            points_removed += removed
            if not photometry.timestamps:
                photometry.light_curve_withheld_reason = (
                    f"saturated in every frame it was measured in ({removed} frames)"
                )
                saturated_in_every_frame.append(star.id)
        if stars_affected:
            every_frame_ids = ", ".join(saturated_in_every_frame[:5])
            if len(saturated_in_every_frame) > 5:
                every_frame_ids += ", ..."
            logger.warning(
                "  Saturation: removed %s saturated point(s) from the light curves of %s star(s); "
                "%s star(s) were saturated in every frame and have no light curve%s.",
                points_removed,
                stars_affected,
                len(saturated_in_every_frame),
                f" ({every_frame_ids})" if saturated_in_every_frame else "",
            )

    def _apply_frame_normalization(self) -> bool:
        """Divide each star's flux by its frame's normalization factor.

        Frames with no usable normalization factor are dropped from
        that star's light curve entirely, since a flux with no
        normalization is not comparable across the run.

        Returns
        -------
        applied : `bool`
            Whether normalization was actually applied. `False` if no
            frame had a usable factor at all, in which case every
            star's raw (unnormalized) light curve is left untouched
            rather than destroying its measured photometry.
        """
        # A saturated point is not a brightness measurement, so it leaves
        # every star's light curve before any statistic or search reads it.
        # It runs here, after the comparison set was chosen from the full
        # frame table and before the table-free steps below.
        self._remove_saturated_points()

        # Safety net: if ensemble normalization couldn't establish a
        # usable per-frame factor for *any* frame (frame_reference_flux
        # empty), the loop below would previously wipe every star's raw
        # timestamps/fluxes down to nothing -- silently destroying
        # measured photometry data instead of just failing to normalize
        # it. Skip the destructive rebuild in that case and leave each
        # star's raw measurements intact, so a caller/UI can still show
        # (unnormalized) photometry rather than nothing at all.
        if not self.frame_reference_flux:
            if self.normalization_failure_reason is None:
                self.normalization_failure_reason = "no frame kept a comparison-ensemble level"
            logger.warning(
                "  Ensemble normalization produced no usable per-frame factors; "
                "leaving raw (unnormalized) light curves intact.",
                extra=SESSION_NOTICE_LOG_EXTRA,
            )
            for star in self.stellar_objects:
                star.photometry.fluxes_normalized = list(star.photometry.fluxes)
                star.photometry.fluxes_normalized_errors = list(star.photometry.flux_errors)
                star.photometry.input_quality = self._build_input_quality_for_star(star)
            return False

        # The frames' levels as one table, so that a star's points are placed
        # by list operations (the loop that worked on one point at a time
        # took 12 s of the 2026-12-06 profile of M 27).
        shared_references = {
            timestamp: (level, self.frame_reference_flux_error.get(timestamp))
            for timestamp, level in self.frame_reference_flux.items()
        }
        for star in self.stellar_objects:
            timestamps = star.photometry.timestamps
            fluxes = star.photometry.fluxes
            # is_saturated and airmasses are per-frame too, so they have
            # to be filtered with the same mask. Rewriting only
            # timestamps/fluxes left them at their original length and
            # positionally misaligned, which is how a recorded light
            # curve ended up with 52 fluxes against 61 saturation flags
            # -- every later zip of the two then paired a flux with some
            # other frame's saturation verdict.
            #
            # That reindexing is only valid when the source array
            # already lines up 1:1 with timestamps/fluxes -- a star
            # whose is_saturated/airmasses predates a fix that made
            # these three arrays grow together (or was otherwise
            # truncated) does not have that correspondence, and
            # reindexing it by position would just produce a different,
            # still-wrong pairing rather than fix anything. Left empty
            # in that case instead: every downstream reader already
            # tolerates a missing array (strict=False zips,
            # length-checked reindexing in merge_light_curve_segments)
            # but nothing tolerates a silently mispaired one.
            saturation_flags = star.photometry.is_saturated or []
            airmasses = star.photometry.airmasses or []
            saturation_flags_aligned = len(saturation_flags) == len(timestamps)
            airmasses_aligned = len(airmasses) == len(timestamps)
            # The error and BJD_TDB arrays follow the same rule, with one
            # difference: an empty array stays empty without counting as
            # misaligned, because light curves without them are normal.
            flux_errors = star.photometry.flux_errors or []
            bjd_times = star.photometry.time_bjd_tdb or []
            flux_errors_aligned = bool(flux_errors) and len(flux_errors) == len(timestamps)
            bjd_times_aligned = bool(bjd_times) and len(bjd_times) == len(timestamps)

            # A comparison star gets the level built from the other members
            # (see `_reference_for`); any other star gets the full ensemble.
            own_references = self._member_references.get(star.id)
            references = own_references if own_references is not None else shared_references
            count = min(len(timestamps), len(fluxes))
            kept: list[int] = []
            levels: list[tuple[float, float | None]] = []
            for index in range(count):
                reference = references.get(timestamps[index])
                if reference is not None and reference[0] > 0:
                    kept.append(index)
                    levels.append(reference)
            normalized = [fluxes[index] / level[0] for index, level in zip(kept, levels, strict=True)]
            normalized_errors_complete = flux_errors_aligned and all(level[1] is not None for level in levels)
            new_normalized_errors = (
                [
                    _normalized_flux_error(fluxes[index], flux_errors[index], level[0], level[1])
                    for index, level in zip(kept, levels, strict=True)
                ]
                if normalized_errors_complete
                else []
            )
            star.photometry.fluxes_normalized = normalized
            new_timestamps = [timestamps[index] for index in kept]
            new_fluxes = [fluxes[index] for index in kept]
            new_is_saturated = [saturation_flags[index] for index in kept] if saturation_flags_aligned else []
            new_airmasses = [airmasses[index] for index in kept] if airmasses_aligned else []
            new_flux_errors = [flux_errors[index] for index in kept] if flux_errors_aligned else []
            new_bjd_times = [bjd_times[index] for index in kept] if bjd_times_aligned else []

            # Update the original light curve data to exclude rejected frames
            star.photometry.timestamps = new_timestamps
            star.photometry.fluxes = new_fluxes
            star.photometry.is_saturated = new_is_saturated if saturation_flags_aligned else []
            star.photometry.airmasses = new_airmasses if airmasses_aligned else []
            star.photometry.flux_errors = new_flux_errors if flux_errors_aligned else []
            star.photometry.fluxes_normalized_errors = (
                new_normalized_errors if normalized_errors_complete else []
            )
            star.photometry.time_bjd_tdb = new_bjd_times if bjd_times_aligned else []
            if not bjd_times_aligned:
                star.photometry.time_basis = None

        # The per-star clip needs every star's final points, so it runs after
        # the loop, on all the stars at once.
        self._reject_outlier_measurements(self.stellar_objects)
        for star in self.stellar_objects:
            star.photometry.input_quality = self._build_input_quality_for_star(star)

        return True

    def _build_input_quality_for_star(self, star: StellarObject) -> InputQualityAssessment:
        """Build one star's input-quality assessment from its light curve.

        Called after a star's final (post-rejection) timestamps/fluxes/
        is_saturated have settled, so `frames_measured` and
        `saturated_fraction` reflect what actually survived normalization
        and outlier rejection, not the raw per-frame measurements.

        Returns
        -------
        assessment : `InputQualityAssessment`
            See that class for what each field means.
        """
        timestamps = star.photometry.timestamps
        # The saturated points were removed, so the fraction counts them
        # against the points the star was measured at: those removed and
        # those that remain.
        removed = star.photometry.saturated_points_removed
        saturation_flags = star.photometry.is_saturated or []
        measured_points = len(saturation_flags) + removed
        saturated_fraction = (sum(saturation_flags) + removed) / measured_points if measured_points else 0.0
        drifts = [
            math.hypot(*self.frame_registration_drift[timestamp])
            for timestamp in timestamps
            if timestamp in self.frame_registration_drift
        ]
        return assess_input_quality(
            frames_measured=len(timestamps),
            frames_available=self.total_frames,
            saturated_fraction=saturated_fraction,
            max_registration_drift_px=max(drifts) if drifts else None,
        )

    def _reject_outlier_measurements(self, stars: list[StellarObject]) -> None:
        """Clip the isolated outlying measurements of every star's light curve.

        Run right after the stars' frame-level normalization above, this
        catches each star's own measurement outliers (a cosmic ray, a bad
        centroid) that global frame-level clipping wouldn't catch, since
        they're specific to one star rather than one frame.

        A point is a candidate for clipping when it is more than 5 robust
        standard deviations from the light curve's median. Only isolated
        candidates are clipped. Two or more neighbouring candidates on the
        same side of the median are a real change that lasts several frames
        (a transit, an eclipse, a pulsation), and they are kept. Clipping
        every candidate removed all the points of a 1 percent dip as soon as
        the measurements were precise enough for the dip to stand five
        standard deviations above the scatter.

        The stars with the same number of points are clipped together as one
        matrix (see `_isolated_outlier_points`). The result is the same as
        clipping each star alone: 57,776 stars took 11.5 s one by one and
        0.13 s together. Only light curves with more than 10 points are
        clipped, and one whose robust spread is zero is left alone.

        Parameters
        ----------
        stars : `list` [`StellarObject`]
            The stars to clip. Their light curves are cut in place.
        """
        stars_by_length: dict[int, list[StellarObject]] = {}
        for star in stars:
            count = len(star.photometry.fluxes_normalized)
            if count > 10:
                stars_by_length.setdefault(count, []).append(star)
        for same_length_stars in stars_by_length.values():
            flux_matrix = np.array(
                [star.photometry.fluxes_normalized for star in same_length_stars], dtype=float
            )
            all_finite = np.isfinite(flux_matrix).all(axis=1)
            outliers = np.zeros(flux_matrix.shape, dtype=bool)
            if all_finite.any():
                outliers[all_finite] = _isolated_outlier_points(flux_matrix[all_finite])
            for row in np.flatnonzero(~all_finite):
                outliers[row] = _isolated_outlier_points_of_curve(flux_matrix[row])
            for star, star_outliers in zip(same_length_stars, outliers, strict=True):
                if star_outliers.any():
                    self._drop_points_of_light_curve(star, ~star_outliers)

    @staticmethod
    def _drop_points_of_light_curve(star: StellarObject, valid_mask: np.ndarray) -> None:
        """Cut the rejected points out of every per-frame array of a star.

        Parameters
        ----------
        star : `StellarObject`
            The star whose light curve is cut in place.
        valid_mask : `numpy.ndarray`
            One `bool` per point of `fluxes_normalized`: `True` keeps it.
        """
        photometry = star.photometry
        photometry.timestamps = [t for i, t in enumerate(photometry.timestamps) if valid_mask[i]]
        photometry.fluxes = [f for i, f in enumerate(photometry.fluxes) if valid_mask[i]]
        photometry.fluxes_normalized = [
            fn for i, fn in enumerate(photometry.fluxes_normalized) if valid_mask[i]
        ]
        # Same reason as the rejected-frame filter above:
        # every per-frame array shares one index space.
        photometry.is_saturated = [
            s for i, s in enumerate(photometry.is_saturated) if i < len(valid_mask) and valid_mask[i]
        ]
        photometry.airmasses = [
            a for i, a in enumerate(photometry.airmasses) if i < len(valid_mask) and valid_mask[i]
        ]
        # The error and BJD_TDB arrays are cut only when they
        # line up with the flux array. A misaligned or empty
        # array is left as it is rather than mispaired.
        photometry.flux_errors = _keep_where(photometry.flux_errors, valid_mask)
        photometry.fluxes_normalized_errors = _keep_where(photometry.fluxes_normalized_errors, valid_mask)
        photometry.time_bjd_tdb = _keep_where(photometry.time_bjd_tdb, valid_mask)
        if not photometry.time_bjd_tdb:
            photometry.time_basis = None

    def _judge_light_curves(self) -> None:
        """Mark the stars whose light curves cannot be judged for variability.

        Each star gets a `not_judged_reason` when one of three checks fails
        (see `instrumental_artifacts`): it was saturated in too many frames
        (`coverage_reason`), it lies too near the frame edge for its sky
        ring to fit in every frame (`edge_reason`), or its brightness
        changes with the steps of the field's registration instead of on its
        own (`step_artifact_reason`). The star keeps its light curve and its
        indices. It is only left out of the candidates, and the reason is
        stored on the light curve. The reasons are counted in one warning,
        so the run's warning list shows them.

        The step check needs the frame shifts, which only the analyzer
        holds, so it is skipped for a star whose points have no shift.
        """
        shifts_by_time = self.frame_registration_drift
        ordered_shifts = [shifts_by_time[timestamp] for timestamp in sorted(shifts_by_time)]
        step_threshold_px = registration_step_threshold_px(ordered_shifts)
        largest_shift_px = max((math.hypot(*shift) for shift in ordered_shifts), default=0.0)
        counts = {"saturation": 0, "edge": 0, "step": 0}
        # The stars that share their times are put in time order together and
        # measured as one matrix (see `step_artifact_reasons_of_matrix`).
        # Most stars of a session share all their times. A star with a value
        # that is not finite is measured on its own.
        stars_by_times: dict[tuple[datetime, ...], list[StellarObject]] = {}
        for star in self.stellar_objects:
            photometry = star.photometry
            if photometry is None:
                continue
            values = photometry.fluxes_detrended or photometry.fluxes_normalized
            if values and len(values) == len(photometry.timestamps):
                stars_by_times.setdefault(tuple(photometry.timestamps), []).append(star)
        single_curves: list[tuple[list[float], list[datetime], list[tuple[float, float]]]] = []
        single_stars: list[StellarObject] = []
        matrix_groups: list[
            tuple[np.ndarray, list[datetime], list[tuple[float, float]], list[StellarObject]]
        ] = []
        for times, group_stars in stars_by_times.items():
            if not all(timestamp in shifts_by_time for timestamp in times):
                continue
            order = sorted(range(len(times)), key=lambda index: times[index])
            ordered_times = [times[index] for index in order]
            ordered_group_shifts = [shifts_by_time[timestamp] for timestamp in ordered_times]
            raw_matrix = np.array(
                [
                    star.photometry.fluxes_detrended or star.photometry.fluxes_normalized
                    for star in group_stars
                ],
                dtype=float,
            )[:, order]
            finite_rows = np.isfinite(raw_matrix).all(axis=1)
            for row in np.flatnonzero(~finite_rows):
                single_curves.append((raw_matrix[row].tolist(), ordered_times, ordered_group_shifts))
                single_stars.append(group_stars[row])
            if finite_rows.any():
                matrix_groups.append((
                    np.ascontiguousarray(raw_matrix[finite_rows]),
                    ordered_times,
                    ordered_group_shifts,
                    [star for star, finite in zip(group_stars, finite_rows, strict=True) if finite],
                ))
        # The field's own jump at each step, so that a star is judged against
        # the field and not against zero (see `field_step_summary`).
        field_steps = field_step_summary_of_matrices(
            single_curves,
            [(matrix, times, shifts) for matrix, times, shifts, _ in matrix_groups],
            step_threshold_px,
        )
        field_effects = [
            (timestamp, median)
            for timestamp, (median, spread) in field_steps.items()
            if abs(median) >= spread
        ]
        step_reason_of_star: dict[int, str | None] = {}
        for matrix, times, group_shifts, group_stars in matrix_groups:
            matrix_reasons = step_artifact_reasons_of_matrix(
                matrix, group_shifts, step_threshold_px, times, field_steps
            )
            for star, matrix_reason in zip(group_stars, matrix_reasons, strict=True):
                step_reason_of_star[id(star)] = matrix_reason
        for star, (curve_values, times, group_shifts) in zip(single_stars, single_curves, strict=True):
            step_reason_of_star[id(star)] = step_artifact_reason(
                curve_values, group_shifts, step_threshold_px, timestamps=times, field_steps=field_steps
            )
        if field_effects:
            logger.warning(
                "  Variability: the whole field changes brightness at %s registration step(s), by up to "
                "%.1f%% (the median jump of all stars is larger than their spread). This is a field effect; "
                "each star is judged for steps against it, and the light curves are not corrected.",
                len(field_effects),
                100.0 * max(abs(median) for _, median in field_effects),
            )
        for star in self.stellar_objects:
            photometry = star.photometry
            if photometry is None:
                continue
            photometry.not_judged_reason = None
            if not (photometry.fluxes_detrended or photometry.fluxes_normalized):
                continue
            kept_points = len(photometry.is_saturated or [])
            measured_points = kept_points + photometry.saturated_points_removed
            saturated_points = sum(photometry.is_saturated or [])
            unsaturated_fraction = (
                (kept_points - saturated_points) / measured_points if measured_points else None
            )
            star_data = star.star_data if isinstance(star.star_data, dict) else {}
            reasons: list[tuple[str, str]] = []
            reason = coverage_reason(unsaturated_fraction)
            if reason:
                reasons.append(("saturation", reason))
            reason = edge_reason(
                star_data.get("x_centroid", star_data.get("xcentroid")),
                star_data.get("y_centroid", star_data.get("ycentroid")),
                self.reference_frame_shape,
                largest_shift_px,
            )
            if reason:
                reasons.append(("edge", reason))
            reason = step_reason_of_star.get(id(star))
            if reason:
                reasons.append(("step", reason))
            if reasons:
                photometry.not_judged_reason = "Not judged for variability: " + "; ".join(
                    text for _, text in reasons
                )
                for kind, _ in reasons:
                    counts[kind] += 1
        if any(counts.values()):
            logger.warning(
                "  Variability: %s star(s) were not judged because they were saturated in too many frames, "
                "%s because they lie near the frame edge and %s because their brightness changes with the "
                "field's registration steps. They keep their light curves; the reason is on each star.",
                counts["saturation"],
                counts["edge"],
                counts["step"],
            )

    def identify_variable_stars(self, sigma_threshold: float | None = None) -> list[StellarObject]:
        """Find the stars that vary more than their noise explains.

        Sets the variability indices on each star's light curve and keeps the
        field's noise model and thresholds in `noise_model` and
        `variability_thresholds` (see `flag_variable_stars`).

        Parameters
        ----------
        sigma_threshold : `float`, optional
            The multiplier of the MAD in the CV cutoff, used when the field
            has too few stars for a noise model.

        Returns
        -------
        variable_candidates : `list[StellarObject]`
            The stars that look like real variable stars.
        """
        if sigma_threshold is None:
            sigma_threshold = resolve(DEFAULT_VARIABILITY_SIGMA_THRESHOLD).value
        self._judge_light_curves()
        candidates, assessment = flag_variable_stars(self.stellar_objects, sigma_threshold)
        self.noise_model = assessment.noise_model
        self.variability_thresholds = assessment.thresholds
        return candidates

    def detrend_light_curves_airmass(self) -> None:
        """Fill the detrended light curves without fitting any star's own flux.

        By default the detrended light curve is the normalized one, copied
        with its errors. Dividing by the ensemble has already removed what
        every star shares, including the dimming of the whole field with
        airmass. An older version fitted a quadratic of each star's own
        normalized flux against airmass and divided it out. Airmass rises
        steadily over half a night, so such a fit also removed a transit or
        half a pulsation cycle. No star's own flux is fitted against airmass
        now, the target's least of all.

        With ``ensemble_airmass_correction`` on, a straight line of flux
        against airmass is fitted to each comparison star's normalized
        light curve. The median slope of the comparison stars (leaving out
        the star being corrected, if it is one) is removed from every star.
        This is the part of the airmass dependence that the comparison stars
        share beyond what their weighted mean absorbs, as when most of them
        have a colour that differs from the average. It cannot tell a
        star's own colour term from its variability, so it is off by default.
        """
        self.ensemble_airmass_slope = None
        member_slopes = self._comparison_star_airmass_slopes() if self.ensemble_airmass_correction else {}
        for star in self.stellar_objects:
            if not star.photometry or not star.photometry.fluxes_normalized:
                continue

            fluxes_norm = np.array(star.photometry.fluxes_normalized, dtype=float)
            normalized_errors = star.photometry.fluxes_normalized_errors
            normalized_errors = (
                np.array(normalized_errors, dtype=float)
                if len(normalized_errors) == len(fluxes_norm)
                else None
            )
            correction = self._airmass_correction_factor(star, member_slopes, fluxes_norm.size)
            if correction is None:
                correction = np.ones(fluxes_norm.size)
            star.photometry.fluxes_detrended = (fluxes_norm / correction).tolist()
            star.photometry.fluxes_detrended_errors = (
                (normalized_errors / correction).tolist() if normalized_errors is not None else []
            )

    def _comparison_star_airmass_slopes(self) -> dict[str, float]:
        """Fit flux against airmass for each comparison star.

        Returns
        -------
        slopes : `dict` [`str`, `float`]
            For each comparison star with at least five points and a
            changing airmass, the slope of its normalized flux (divided by
            its mean) against airmass. The unit is the fractional change of
            flux per unit of airmass.
        """
        if self.comparison_set is None:
            return {}
        members = set(self.comparison_set.star_ids)
        slopes: dict[str, float] = {}
        for star in self.stellar_objects:
            if star.id not in members or star.photometry is None:
                continue
            fluxes = np.array(star.photometry.fluxes_normalized, dtype=float)
            airmasses = np.array(star.photometry.airmasses, dtype=float)
            if airmasses.size != fluxes.size:
                continue
            # A frame with no airmass (NaN) is left out of the fit; it is
            # never counted as airmass 1.
            known = np.isfinite(airmasses) & np.isfinite(fluxes)
            airmasses = airmasses[known]
            fluxes = fluxes[known]
            if fluxes.size < 5 or np.std(airmasses) <= 1e-4:
                continue
            mean_flux = float(np.mean(fluxes))
            if mean_flux <= 0:
                continue
            try:
                slopes[star.id] = np.polyfit(airmasses - np.mean(airmasses), fluxes / mean_flux, 1)[0].item()
            except DATA_ERRORS:
                continue
        return slopes

    def _airmass_correction_factor(
        self, star: StellarObject, member_slopes: dict[str, float], point_count: int
    ) -> np.ndarray | None:
        """Build the divisor of the ensemble-derived airmass correction.

        Parameters
        ----------
        star : `StellarObject`
            The star being corrected.
        member_slopes : `dict` [`str`, `float`]
            The comparison stars' slopes, from
            `_comparison_star_airmass_slopes`. Empty when the correction is
            off.
        point_count : `int`
            The length of the star's normalized light curve.

        Returns
        -------
        factor : `numpy.ndarray` or `None`
            ``1 + slope * (airmass - mean airmass)`` for each point, with
            ``slope`` the median of the other comparison stars' slopes. A
            point with no airmass gets 1 (no correction).
            `None` when the correction is off, there are fewer than three
            other comparison stars with a slope, the star's airmasses do not
            line up with its points, or the factor is not positive.
        """
        others = [slope for star_id, slope in member_slopes.items() if star_id != star.id]
        airmasses = np.array(star.photometry.airmasses, dtype=float)
        if len(others) < 3 or airmasses.size != point_count:
            return None
        known = np.isfinite(airmasses)
        if not known.any():
            return None
        slope = float(np.median(others))
        # A point with no airmass (NaN) is left as it is (factor 1): the
        # correction is not applied to it, and it is not treated as airmass 1.
        factor = np.ones(point_count)
        factor[known] = 1.0 + slope * (airmasses[known] - np.mean(airmasses[known]))
        if np.any(factor <= 0):
            return None
        self.ensemble_airmass_slope = slope
        return factor

    def run_bls_transit_search(
        self,
        star: StellarObject,
        shuffle_count: int | None = None,
        stop_above: float | None = FALSE_ALARM_FOR_POSSIBLE,
    ) -> Any | None:
        """Look for a repeating, box-shaped dip in brightness.

        A planet passing in front of its star and one star of an
        eclipsing binary passing in front of the other both produce
        this same box-shaped dip -- this search doesn't try to tell
        the two apart. See `periodicity_search` for how the result is
        judged: the strongest dip always exists, so the returned candidate
        carries a verdict saying whether it stands out from noise.

        Measurements whose time or brightness is not a finite number are left
        out first. When fewer than the fewest points are left, the star gets
        an ``insufficient_data`` result whose note says how many were usable.

        Parameters
        ----------
        star : `StellarObject`
            The star whose light curve is searched.
        shuffle_count : `int`, optional
            How many noise-only versions to compare with; the search picks
            a default when omitted.
        stop_above : `float` or `None`, optional
            Stop searching noise-only versions once the false-alarm
            probability is certain to be above this value (see
            `periodicity_search.box_search`). `None` searches every version.

        Returns
        -------
        candidate : `TransitCandidate` or `None`
            The search result (check its ``verdict``), or `None` if the star
            had fewer than 8 measurements to begin with.
        """
        minimum_points_for_transit_search = resolve(MINIMUM_POINTS_FOR_TRANSIT_SEARCH).value
        if not star.can_run_transit_search:
            return None

        from astrometricslib.pipelines.photometry.processing.periodicity_search import box_search

        time_days, fluxes = self._light_curve_arrays(star)
        errors = self.light_curve_errors(star)
        time_days, fluxes, errors, dropped = clean_light_curve(time_days, fluxes, errors)
        if fluxes.size < minimum_points_for_transit_search:
            candidate = TransitCandidate(
                verdict=VERDICT_INSUFFICIENT_DATA,
                note=_too_few_usable_note(fluxes.size, minimum_points_for_transit_search, dropped),
            )
        elif np.mean(fluxes) <= 0:
            return None
        else:
            candidate = box_search(
                time_days, fluxes, shuffle_count=shuffle_count, flux_errors=errors, stop_above=stop_above
            )
        star.photometry.transit_candidate = candidate
        return candidate

    def run_lomb_scargle_periodogram(
        self,
        star: StellarObject,
        shuffle_count: int | None = None,
        stop_above: float | None = FALSE_ALARM_FOR_POSSIBLE,
    ) -> Any | None:
        """Look for regular repeating patterns in the star's brightness.

        See `periodicity_search` for how the result is judged: the
        strongest cycle always exists, so the returned result carries a
        verdict saying whether it stands out from noise.

        Measurements whose time or brightness is not a finite number are left
        out first. When fewer than the fewest points are left, the star gets
        an ``insufficient_data`` result whose note says how many were usable.

        Parameters
        ----------
        star : `StellarObject`
            The star whose light curve is searched.
        shuffle_count : `int`, optional
            How many noise-only versions to compare with; the search picks
            a default when omitted.
        stop_above : `float` or `None`, optional
            Stop searching noise-only versions once the false-alarm
            probability is certain to be above this value (see
            `periodicity_search.lomb_scargle_search`). `None` searches every
            version.

        Returns
        -------
        periodogram : `PeriodogramResult` or `None`
            The search result (check its ``verdict``), or `None` if the star
            had fewer than 5 measurements to begin with.
        """
        minimum_points_for_period_search = resolve(MINIMUM_POINTS_FOR_PERIOD_SEARCH).value
        if not star.can_run_period_search:
            return None

        from astrometricslib.pipelines.photometry.processing.periodicity_search import lomb_scargle_search

        time_days, fluxes = self._light_curve_arrays(star)
        errors = self.light_curve_errors(star)
        time_days, fluxes, errors, dropped = clean_light_curve(time_days, fluxes, errors)
        if fluxes.size < minimum_points_for_period_search:
            result = PeriodogramResult(
                verdict=VERDICT_INSUFFICIENT_DATA,
                note=_too_few_usable_note(fluxes.size, minimum_points_for_period_search, dropped),
            )
        else:
            result = lomb_scargle_search(
                time_days, fluxes, shuffle_count=shuffle_count, flux_errors=errors, stop_above=stop_above
            )
        star.photometry.periodogram = result
        return result

    @staticmethod
    def light_curve_arrays(star: StellarObject) -> tuple[np.ndarray, np.ndarray]:
        """Give a star's measurement times and brightness as arrays.

        The public name of `_light_curve_arrays`, for the checks that need the
        same arrays the searches used.

        Returns
        -------
        time_days, fluxes : `tuple` [`np.ndarray`, `np.ndarray`]
            Days since the first measurement, and the detrended brightness
            (or the normalized brightness when no detrended one exists).
            The days come from the mid-exposure BJD_TDB times when the star
            has them, and from the exposure start times otherwise.
        """
        return VariabilityAnalyzer._light_curve_arrays(star)

    @staticmethod
    def _light_curve_arrays(star: StellarObject) -> tuple[np.ndarray, np.ndarray]:
        """Give a star's measurement times and brightness as arrays.

        Returns
        -------
        time_days, fluxes : `tuple` [`np.ndarray`, `np.ndarray`]
            Days since the first measurement, and the detrended brightness
            (or the normalized brightness when no detrended one exists).
            The days come from ``time_bjd_tdb`` when it has one finite value
            for every timestamp, and from ``timestamps`` otherwise.
        """
        photometry = star.photometry
        raw_fluxes = (
            photometry.fluxes_detrended if photometry.fluxes_detrended else photometry.fluxes_normalized
        )
        fluxes = np.array(raw_fluxes, dtype=float)
        count = min(len(photometry.timestamps), fluxes.size)
        bjd_times = np.array(photometry.time_bjd_tdb, dtype=float)
        if (
            bjd_times.size == len(photometry.timestamps)
            and bjd_times.size > 0
            and np.all(np.isfinite(bjd_times))
        ):
            time_days = bjd_times[:count] - bjd_times[0]
        else:
            time_days = np.array([
                (stamp - photometry.timestamps[0]).total_seconds() / 86400.0
                for stamp in photometry.timestamps[:count]
            ])
        return time_days, fluxes[:count]

    @staticmethod
    def light_curve_errors(star: StellarObject) -> np.ndarray | None:
        """Give the uncertainties that go with `light_curve_arrays`.

        Parameters
        ----------
        star : `StellarObject`
            The star whose light curve is searched.

        Returns
        -------
        errors : `numpy.ndarray` or `None`
            The 1-sigma uncertainty of each brightness value (no unit; the
            detrended errors when the detrended brightness is used, the
            normalized errors otherwise), trimmed to the same length as the
            arrays from `light_curve_arrays`. `None` when the star has no
            errors, when they are not one per brightness value, or when
            any is not a finite number above zero. The searches then fall
            back to a single scatter estimated from the light curve.
        """
        photometry = star.photometry
        if photometry.fluxes_detrended:
            values, errors = photometry.fluxes_detrended, photometry.fluxes_detrended_errors
        else:
            values, errors = photometry.fluxes_normalized, photometry.fluxes_normalized_errors
        if not errors or len(errors) != len(values):
            return None
        error_array = np.array(errors, dtype=float)
        if not np.all(np.isfinite(error_array)) or np.any(error_array <= 0):
            return None
        count = min(len(photometry.timestamps), error_array.size)
        return error_array[:count]
