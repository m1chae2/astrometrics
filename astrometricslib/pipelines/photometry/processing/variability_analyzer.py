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
import multiprocessing
import os
import statistics
from collections.abc import Mapping
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

import numpy as np
from astropy.stats import mad_std, sigma_clip
from scipy.stats import median_abs_deviation, theilslopes

from astrometricslib._internal.drivers.camera_profile_store import resolve_camera_profile
from astrometricslib._internal.drivers.fits_access import collapse_to_2d, read_header_and_data
from astrometricslib._internal.drivers.interfaces.plate_solve_driver import FrameSolve
from astrometricslib.foundation.observatory_site import ObservatorySite
from astrometricslib.foundation.parameter_context import bind_equipment_key, current_equipment_key
from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.run_abandonment import raise_if_abandoned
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
    CentroidShiftSummary,
    FrameRejection,
    ObservationTimeError,
    _process_single_frame_worker,
    _read_exposure_seconds,
    centroid_offsets_px,
    compute_frame_airmass,
    crowding_fields,
    detect_neighbor_field,
    measure_aperture_photometry,
    read_observation_time,
    summarize_centroid_shifts,
)
from astrometricslib.pipelines.photometry.pre_processing.observation_times import (
    barycentric_julian_dates,
    time_basis_for,
)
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
    field_step_summary,
    registration_step_threshold_px,
    step_artifact_reason,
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
# to a data set (PHO-D03, a design estimate).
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
    for star in stellar_objects:
        statistics = flux_mean_and_coefficient_of_variation(star.photometry)
        if statistics is not None:
            star.photometry.mean_flux, star.photometry.coefficient_of_variation = statistics
            cv_list.append(statistics[1])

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
    for star in stellar_objects:
        light_curve = getattr(star, "photometry", None)
        if light_curve is None:
            continue
        fluxes = light_curve.fluxes_detrended or light_curve.fluxes_normalized or light_curve.fluxes or []
        usable = [float(flux) for flux in fluxes if flux is not None and math.isfinite(flux)]
        if len(usable) < 3:
            continue
        mean_flux = statistics.fmean(usable)
        if mean_flux <= 0:
            continue
        fractional_scatter = statistics.stdev(usable) / mean_flux
        # -2.5log10 of a ratio; for the small ratios this is usually
        # applied to it is near-linear, but the exact form keeps a noisy
        # field from reporting a misleadingly modest magnitude.
        scatters.append(2.5 * math.log10(1.0 + fractional_scatter))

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
MINIMUM_POINTS_PER_SESSION_FOR_LONG_TERM_SEARCH = TunedParameter(
    name="photometry.minimum_points_per_session_for_long_term_search",
    default=3,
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
    quadrature to the uncertainty of the session's tie factor.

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
        return math.hypot(median_error, tie_error)

    combined_error = math.hypot(_median_error(brightest), _median_error(faintest))
    difference = brightest.median_normalized_flux - faintest.median_normalized_flux
    if combined_error > 0:
        significance = min(difference / combined_error, _MAXIMUM_REPORTED_SIGNIFICANCE)
    else:
        significance = _MAXIMUM_REPORTED_SIGNIFICANCE if difference > 0 else 0.0
    return amplitude_mag, significance


def identify_long_term_variable_candidates(
    stellar_objects: list[StellarObject],
    significance_threshold: float | None = None,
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

    Returns
    -------
    variable_candidates : `list` [`StellarObject`]
        The stars that look like long-term variables. Each one carries
        `between_session_amplitude_mag` (magnitudes) and
        `between_session_significance` (unitless) on its photometry.
    """
    minimum_long_term_amplitude_mag = resolve(MINIMUM_LONG_TERM_AMPLITUDE_MAG).value
    if significance_threshold is None:
        significance_threshold = resolve(DEFAULT_LONG_TERM_SIGNIFICANCE_THRESHOLD).value
    variable_candidates = []
    for star in stellar_objects:
        if star.photometry is None:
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
            Kept on the analyzer as ``self.config``. Nothing in this class
            reads it.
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
        # pixels (see `centroid_offsets_px`). A frame in which every star
        # fell back has an empty list. Filled during `process()`;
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
    ) -> None:
        """Measure the brightness of all stars across a sequence of images.

        Parameters
        ----------
        image_paths : `list` [`str`]
            The pictures to process. The first picture is used as the map.
        frame_solves : `Mapping` [`str`, `FrameSolve`]
            Each picture's plate solution, or the reason it has none, keyed by
            path (see `PlateSolveDriver.solve_frames`). Every star's circle
            is placed where its picture's own solution puts it. A picture
            with no solution is left out and listed in
            `frames_without_solution`; no other way places the circles. When
            the first picture has none, nothing is measured.
        max_workers : `int`, optional
            How many CPU cores to use.
        id_prefix : `str`, optional
            A label to add to star names, like "Night1_Star_5".
        seed_stars : `list` [`StellarObject`], optional
            A list of specific stars to track instead of finding them
            ourselves.
        target_position_deg : `tuple` [`float`, `float`], optional
            The right ascension and declination of the field, in degrees
            (ICRS). With it, every light curve also gets mid-exposure
            BJD_TDB times (``time_bjd_tdb``). Without it, only the UTC
            exposure starts are recorded.
        observer_site : `ObservatorySite`, optional
            The observatory, for the BJD_TDB conversion. Without it, the
            observer is taken at Earth's center and the light curves say so
            in ``time_basis``.
        """
        if not image_paths:
            return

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
            return
        reference_exposure_seconds = _read_exposure_seconds(reference_header)
        self.frame_exposure_s[reference_timestamp] = reference_exposure_seconds
        # Seeded below alongside the reference frame's flux. Leaving
        # it out started every light curve with one fewer airmass
        # than flux, and since the per-frame worker appends to both
        # thereafter, airmasses[i] described the frame at fluxes[i+1]
        # for the whole run -- so airmass detrending read the wrong
        # airmass for every point.
        reference_airmass = compute_frame_airmass(reference_header)
        # The reference frame is what every later frame is mapped
        # against, so it has no computed offset of its own -- its
        # drift is zero by definition.
        self.frame_registration_drift[reference_timestamp] = (0.0, 0.0)
        reference_wcs = self._frame_wcs(reference_path, frame_solves)
        if reference_wcs is None:
            # Every star is placed through the reference frame's solution,
            # so without it no frame can be measured. Never guess a place.
            return
        self.frame_paths_in_order.append(reference_path)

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
            return

        # SourceDetector already returns a list sorted by flux
        max_stars = 2000

        # The stars of the reference frame, found with a finder that also
        # lists close pairs (the run's own detections keep stars about 10 px
        # apart), so each star's sky ring can leave out its bright neighbors
        # and each star can be checked for crowding. The same list, moved by
        # each frame's plate solution, serves every frame.
        reference_neighbors = detect_neighbor_field(reference_data)

        reference_stars_minimal = []
        if seed_stars is not None:
            # identify_session_stars defers to the now-uncapped
            # Processing.Astrometry.maximum_identified_stars, so
            # seed_stars can run into the thousands -- and every one
            # accepted here re-enters the per-frame parallel worker's
            # per-star cutout loop for every frame in the session. A
            # seed star with no detectable signal above local background
            # on the reference frame (net flux of zero or below) will
            # never contribute a usable measurement in any frame either, so
            # tracking it is pure cost with no photometric benefit. Excluding
            # it here only decides whether this call gives it a light curve
            # -- it stays fully present in the catalog, since astrometry
            # identification and recording are separate and untouched.
            #
            # On 2026-08-25, NGC 6888 seeded 2,439 stars this way across
            # a 166-frame session; two photometry workers reached ~6GB
            # RSS each, exhausted an 8GB swap, and got Siril OOM-killed.
            seed_stars_without_signal = 0
            for seed_star in seed_stars:
                star_data = seed_star.star_data
                x_ref = star_data.get("xcentroid", star_data.get("x_centroid"))
                y_ref = star_data.get("ycentroid", star_data.get("y_centroid"))
                if x_ref is None or y_ref is None:
                    continue
                # Measure initial flux using the same aperture
                # photometry for consistency; the seed star already
                # carries its real id/name/ra/dec/spectral_type from
                # astrometry identification, so those are left as-is.
                # Divided by exposure time (ADU/second, not raw ADU
                # counts) for the same reason as the per-frame worker
                # below -- see _read_exposure_seconds.
                reference_measurement = measure_aperture_photometry(
                    reference_data,
                    x_ref,
                    y_ref,
                    saturation_threshold_adu=saturation_threshold_adu,
                    noise=self.detector_noise,
                    neighbors=reference_neighbors,
                )
                flux = reference_measurement.net_flux_adu / reference_exposure_seconds
                if flux <= 0:
                    seed_stars_without_signal += 1
                    continue
                seed_star.flux = flux
                seed_star.photometry = PhotometryResult(
                    timestamps=[reference_timestamp],
                    fluxes=[flux],
                    flux_errors=[reference_measurement.flux_error_adu / reference_exposure_seconds],
                    errors_assume_unit_gain=self.detector_noise.gain_is_assumed,
                    errors_assume_zero_read_noise=self.detector_noise.read_noise_is_assumed,
                    is_saturated=[reference_measurement.is_saturated],
                    airmasses=[reference_airmass],
                    **crowding_fields(reference_measurement),
                )
                self.stellar_objects.append(seed_star)
                self.star_peak_adu[seed_star.id] = [reference_measurement.peak_adu]
                reference_stars_minimal.append((seed_star.id, x_ref, y_ref))
            if seed_stars_without_signal:
                logger.info(
                    "  %s of %s seed stars had no detectable signal above background on the "
                    "reference frame; excluded from per-frame tracking.",
                    seed_stars_without_signal,
                    len(seed_stars),
                )
        else:
            for i, star_data in enumerate(reference_stars_detected[:max_stars]):
                new_star = StellarObject(id=f"{id_prefix}Star_{i + 1}")
                new_star.star_data = star_data
                # Handle column name variations in dict
                x_ref = star_data.get("xcentroid", star_data.get("x_centroid"))
                y_ref = star_data.get("ycentroid", star_data.get("y_centroid"))
                # Measure initial flux using the same aperture photometry
                # for consistency. Divided by exposure time (ADU/second)
                # for the same reason as the per-frame worker -- see
                # _read_exposure_seconds.
                reference_measurement = measure_aperture_photometry(
                    reference_data,
                    x_ref,
                    y_ref,
                    saturation_threshold_adu=saturation_threshold_adu,
                    noise=self.detector_noise,
                    neighbors=reference_neighbors,
                )
                flux = reference_measurement.net_flux_adu / reference_exposure_seconds
                new_star.flux = flux
                new_star.photometry = PhotometryResult(
                    timestamps=[reference_timestamp],
                    fluxes=[flux],
                    flux_errors=[reference_measurement.flux_error_adu / reference_exposure_seconds],
                    errors_assume_unit_gain=self.detector_noise.gain_is_assumed,
                    errors_assume_zero_read_noise=self.detector_noise.read_noise_is_assumed,
                    is_saturated=[reference_measurement.is_saturated],
                    airmasses=[reference_airmass],
                    **crowding_fields(reference_measurement),
                )
                self.stellar_objects.append(new_star)
                self.star_peak_adu[new_star.id] = [reference_measurement.peak_adu]
                reference_stars_minimal.append((new_star.id, x_ref, y_ref))

        logger.info("  Initialized %s reference stars.", len(self.stellar_objects))

        # Each later frame is placed through its own plate solution. A frame
        # whose solution is missing or does not map the frame is left out.
        frame_mappings: dict[str, FrameMapping] = {}
        for path in image_paths[1:]:
            frame_wcs = self._frame_wcs(path, frame_solves)
            if frame_wcs is None:
                continue
            try:
                frame_mappings[path] = FrameMapping.from_solutions(
                    reference_wcs, frame_wcs, self.reference_frame_shape
                )
            except FrameMappingError as mapping_error:
                self._leave_out_unsolved_frame(path, str(mapping_error))
        if self.frames_without_solution:
            logger.info(
                "  %s of %s frames have no plate solution and are left out.",
                len(self.frames_without_solution),
                len(image_paths),
            )

        if frame_mappings:
            # Default to a limit of 75% CPU cores unless the caller
            # specifies otherwise
            max_workers = max_workers if max_workers is not None else max(1, int(os.cpu_count() * 0.75))
            logger.info(
                "Starting parallel processing for %s frames using %s workers...",
                len(frame_mappings),
                max_workers,
            )
            worker_arguments = [
                (
                    path,
                    reference_stars_minimal,
                    frame_mappings[path],
                    saturation_threshold_adu,
                    self.detector_noise,
                    reference_neighbors,
                )
                for path in image_paths[1:]
                if path in frame_mappings
            ]

            # "spawn", never "fork": the backend runs many threads, and
            # Python's documentation warns that forking a program with
            # threads is unsafe (the child can inherit a lock that another
            # thread held). The worker function is at module level and its
            # arguments (paths, star lists, numbers and a `DetectorNoise`)
            # can be sent to a fresh process. A script that reaches this
            # pool needs an ``if __name__ == "__main__":`` guard, because
            # "spawn" imports the script again in each worker.
            # A spawned worker starts with no parameter context, so the
            # equipment values of this run (for example the aperture sizes)
            # are bound again in each worker.
            with ProcessPoolExecutor(
                max_workers=max_workers,
                mp_context=multiprocessing.get_context("spawn"),
                initializer=bind_equipment_key,
                initargs=(current_equipment_key(),),
            ) as executor:
                frame_futures = [
                    executor.submit(_process_single_frame_worker, arguments) for arguments in worker_arguments
                ]
                results = []
                try:
                    for frame_future in frame_futures:
                        # A cancelled job schedules no more frames.
                        raise_if_abandoned()
                        results.append(frame_future.result())
                except BaseException:
                    for frame_future in frame_futures:
                        frame_future.cancel()
                    raise

            # 3. Aggregate Results back into the StellarObjects
            stellar_object_map = {star.id: star for star in self.stellar_objects}
            reference_positions = {star_id: (x, y) for star_id, x, y in reference_stars_minimal}

            for result in results:
                if result is None:
                    continue
                path, data = result
                if data is None:
                    continue
                if isinstance(data, FrameRejection):
                    self.frames_without_usable_date_obs.append(ExcludedFrame(path=path, reason=data.reason))
                    continue

                (
                    timestamp,
                    fluxes_dict,
                    delta_x,
                    delta_y,
                    _bg,
                    airmass,
                    star_positions,
                    exposure_s,
                    frame_mapping,
                    *extra_items,
                ) = data
                peaks_by_star = extra_items[0] if extra_items else {}
                for star_id, star_position in star_positions.items():
                    if not star_position.is_refined:
                        previous_count = self.centroid_fallback_counts.get(star_id, 0)
                        self.centroid_fallback_counts[star_id] = previous_count + 1
                offsets, _ = centroid_offsets_px(star_positions, reference_positions, frame_mapping)
                self.centroid_offsets_by_frame[timestamp] = offsets
                self.mapping_by_frame[timestamp] = frame_mapping
                self.centroid_measurement_count += sum(
                    1 for star_id in star_positions if star_id in reference_positions
                )
                self.timestamp_to_path[timestamp] = path
                self.frame_paths_in_order.append(path)
                self.frame_registration_drift[timestamp] = (float(delta_x), float(delta_y))
                self.frame_exposure_s[timestamp] = float(exposure_s)

                # Update each StellarObject's light curve with the new
                # data point
                for star_id, (flux, is_saturated, flux_error) in fluxes_dict.items():
                    if star_id in stellar_object_map:
                        star = stellar_object_map[star_id]
                        star.photometry.timestamps.append(timestamp)
                        star.photometry.fluxes.append(float(flux))
                        star.photometry.flux_errors.append(float(flux_error))
                        star.photometry.is_saturated.append(is_saturated)
                        star.photometry.airmasses.append(float(airmass))
                        self.star_peak_adu[star_id].append(float(peaks_by_star.get(star_id, math.nan)))

            logger.info("Parallel processing complete.")

        self._record_catalog_zero_points((reference_data.shape[0], reference_data.shape[1]))
        self._record_barycentric_times(target_position_deg, observer_site)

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

        for star in self.stellar_objects:
            star.photometry.fluxes_normalized = []
            new_timestamps = []
            new_fluxes = []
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
            new_is_saturated = []
            new_airmasses = []
            saturation_flags = star.photometry.is_saturated or []
            airmasses = star.photometry.airmasses or []
            saturation_flags_aligned = len(saturation_flags) == len(star.photometry.timestamps)
            airmasses_aligned = len(airmasses) == len(star.photometry.timestamps)
            # The error and BJD_TDB arrays follow the same rule, with one
            # difference: an empty array stays empty without counting as
            # misaligned, because light curves without them are normal.
            new_flux_errors = []
            new_normalized_errors = []
            new_bjd_times = []
            flux_errors = star.photometry.flux_errors or []
            bjd_times = star.photometry.time_bjd_tdb or []
            flux_errors_aligned = bool(flux_errors) and len(flux_errors) == len(star.photometry.timestamps)
            bjd_times_aligned = bool(bjd_times) and len(bjd_times) == len(star.photometry.timestamps)
            normalized_errors_complete = flux_errors_aligned

            for index, (timestamp, flux) in enumerate(
                zip(star.photometry.timestamps, star.photometry.fluxes, strict=False)
            ):
                reference = self._reference_for(star.id, timestamp)
                if reference is not None:
                    norm_factor, ensemble_error = reference
                    if norm_factor > 0:
                        star.photometry.fluxes_normalized.append(flux / norm_factor)
                        new_timestamps.append(timestamp)
                        new_fluxes.append(flux)
                        if saturation_flags_aligned:
                            new_is_saturated.append(saturation_flags[index])
                        if airmasses_aligned:
                            new_airmasses.append(airmasses[index])
                        if flux_errors_aligned:
                            new_flux_errors.append(flux_errors[index])
                            if ensemble_error is None:
                                normalized_errors_complete = False
                            else:
                                new_normalized_errors.append(
                                    _normalized_flux_error(
                                        flux, flux_errors[index], norm_factor, ensemble_error
                                    )
                                )
                        if bjd_times_aligned:
                            new_bjd_times.append(bjd_times[index])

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
            self._reject_outlier_measurements_for_star(star)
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

    def _reject_outlier_measurements_for_star(self, star: StellarObject) -> None:
        """Clip one star's isolated outlying measurements.

        Run right after that star's frame-level normalization above,
        this catches the star's own measurement outliers (a cosmic ray,
        a bad centroid) that global frame-level clipping wouldn't catch,
        since they're specific to one star rather than one frame.

        A point is a candidate for clipping when it is more than 5 robust
        standard deviations from the light curve's median. Only isolated
        candidates are clipped. Two or more neighbouring candidates on the
        same side of the median are a real change that lasts several frames
        (a transit, an eclipse, a pulsation), and they are kept. Clipping
        every candidate removed all the points of a 1 percent dip as soon as
        the measurements were precise enough for the dip to stand five
        standard deviations above the scatter.
        """
        if len(star.photometry.fluxes_normalized) > 10:
            flux_values = np.array(star.photometry.fluxes_normalized)

            # Same astropy sigma_clip/mad_std equivalence as the
            # frame-level pass above, at the historical
            # more-permissive per-star threshold |z| < 5.0, single
            # pass (maxiters=1). The mad_std > 0 guard preserves
            # the historical skip when MAD collapses to zero.
            if mad_std(flux_values) > 0:
                clipped_fluxes = sigma_clip(
                    flux_values, sigma=5.0, maxiters=1, cenfunc="median", stdfunc="mad_std"
                )
                above_median = flux_values > np.median(flux_values)
                valid_mask = ~_isolated_flagged_points(clipped_fluxes.mask, above_median)

                if not np.all(valid_mask):
                    star.photometry.timestamps = [
                        t for i, t in enumerate(star.photometry.timestamps) if valid_mask[i]
                    ]
                    star.photometry.fluxes = [
                        f for i, f in enumerate(star.photometry.fluxes) if valid_mask[i]
                    ]
                    star.photometry.fluxes_normalized = [
                        fn for i, fn in enumerate(star.photometry.fluxes_normalized) if valid_mask[i]
                    ]
                    # Same reason as the rejected-frame filter above:
                    # every per-frame array shares one index space.
                    star.photometry.is_saturated = [
                        s
                        for i, s in enumerate(star.photometry.is_saturated)
                        if i < len(valid_mask) and valid_mask[i]
                    ]
                    star.photometry.airmasses = [
                        a
                        for i, a in enumerate(star.photometry.airmasses)
                        if i < len(valid_mask) and valid_mask[i]
                    ]
                    # The error and BJD_TDB arrays are cut only when they
                    # line up with the flux array. A misaligned or empty
                    # array is left as it is rather than mispaired.
                    star.photometry.flux_errors = _keep_where(star.photometry.flux_errors, valid_mask)
                    star.photometry.fluxes_normalized_errors = _keep_where(
                        star.photometry.fluxes_normalized_errors, valid_mask
                    )
                    star.photometry.time_bjd_tdb = _keep_where(star.photometry.time_bjd_tdb, valid_mask)
                    if not star.photometry.time_bjd_tdb:
                        star.photometry.time_basis = None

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
        # The field's own jump at each step, so that a star is judged against
        # the field and not against zero (see `field_step_summary`).
        ordered_curves = []
        for star in self.stellar_objects:
            photometry = star.photometry
            if photometry is None:
                continue
            values = photometry.fluxes_detrended or photometry.fluxes_normalized
            if (
                values
                and len(values) == len(photometry.timestamps)
                and all(timestamp in shifts_by_time for timestamp in photometry.timestamps)
            ):
                order = sorted(range(len(values)), key=lambda index: photometry.timestamps[index])
                ordered_curves.append((
                    [values[index] for index in order],
                    [photometry.timestamps[index] for index in order],
                    [shifts_by_time[photometry.timestamps[index]] for index in order],
                ))
        field_steps = field_step_summary(ordered_curves, step_threshold_px)
        field_effects = [
            (timestamp, median)
            for timestamp, (median, spread) in field_steps.items()
            if abs(median) >= spread
        ]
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
            values = photometry.fluxes_detrended or photometry.fluxes_normalized
            if len(values) == len(photometry.timestamps) and all(
                timestamp in shifts_by_time for timestamp in photometry.timestamps
            ):
                order = sorted(range(len(values)), key=lambda index: photometry.timestamps[index])
                reason = step_artifact_reason(
                    [values[index] for index in order],
                    [shifts_by_time[photometry.timestamps[index]] for index in order],
                    step_threshold_px,
                    timestamps=[photometry.timestamps[index] for index in order],
                    field_steps=field_steps,
                )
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
            if fluxes.size < 5 or airmasses.size != fluxes.size or np.std(airmasses) <= 1e-4:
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
            ``slope`` the median of the other comparison stars' slopes.
            `None` when the correction is off, there are fewer than three
            other comparison stars with a slope, the star's airmasses do not
            line up with its points, or the factor is not positive.
        """
        others = [slope for star_id, slope in member_slopes.items() if star_id != star.id]
        airmasses = np.array(star.photometry.airmasses, dtype=float)
        if len(others) < 3 or airmasses.size != point_count:
            return None
        slope = float(np.median(others))
        factor = 1.0 + slope * (airmasses - np.mean(airmasses))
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
