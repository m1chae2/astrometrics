"""A fixed photometry run for the metric conformance test.

The conformance test (`pipelines/test/test_metric_conformance.py`) needs every
pipeline that records measurements to show that its record step emits each
metric the pipeline declares. This file runs the photometry record step on one
healthy run whose every value is filled, so no metric is left out for being
missing.
"""

from datetime import UTC, datetime, timedelta

import numpy as np

from astrometricslib.models.quality.gate_result import GateResult
from astrometricslib.models.quality.measurement import QualityMeasurement
from astrometricslib.models.quality.quality_summary import (
    PhotometryPipelineQualityMetrics,
    SessionScintillationRecord,
    SessionTieRecord,
)
from astrometricslib.pipelines.photometry.post_processing.record_noise_budget import noise_budget_measurements
from astrometricslib.pipelines.photometry.post_processing.record_period_sensitivity import (
    window_alias_measurements,
)
from astrometricslib.pipelines.photometry.post_processing.record_quality import (
    PhotometryRunInputs,
    TargetCrowding,
    photometry_run_gates,
    photometry_run_measurements,
)
from astrometricslib.pipelines.photometry.post_processing.record_target_amplitude import (
    TargetAmplitudeInputs,
    target_amplitude_measurements,
)
from astrometricslib.pipelines.photometry.post_processing.record_zero_point import zero_point_measurements
from astrometricslib.pipelines.photometry.pre_processing.frame_photometry import CentroidShiftSummary
from astrometricslib.pipelines.photometry.processing.catalog_zero_point import (
    CatalogBand,
    FrameZeroPoint,
    FrameZeroPointEstimate,
    SessionZeroPoints,
)
from astrometricslib.pipelines.photometry.processing.comparison_ensemble import ComparisonSetResult
from astrometricslib.pipelines.photometry.processing.noise_budget import NoiseBudgetInputs, SessionNoiseInputs
from astrometricslib.pipelines.photometry.processing.target_amplitude import FoldedAmplitude
from astrometricslib.pipelines.shared.quality.pipeline_measurements import PipelineRunContext

FIXTURE_COMPARISON_SETS = (
    ComparisonSetResult(
        star_ids=tuple(f"Star_{index}" for index in range(12)),
        scatter_mag=0.0012,
        expected_error_mag=0.0011,
        candidate_count=13,
        uses_errors=True,
        frame_sizes=(12,) * 40,
    ),
)

FIXTURE_CENTROID_SUMMARIES = (
    CentroidShiftSummary(
        frame_count=40,
        measurement_count=400,
        fallback_count=2,
        median_offset_px=0.05,
        p95_offset_px=0.2,
        worst_frame=None,
        worst_frame_p95_offset_px=None,
        corner_displacement_p95_px=0.1,
        mapped_frame_count=39,
    ),
)


def _fixture_session_zero_points(band: CatalogBand, session_id: str) -> SessionZeroPoints:
    """Build one session of twelve frames with zero points.

    Parameters
    ----------
    band : `CatalogBand`
        The catalog band of the session.
    session_id : `str`
        The session's id.

    Returns
    -------
    session : `SessionZeroPoints`
        Twelve frames whose zero points wander a little around 21.5 mag,
        with a distinct path and exposure start each.
    """
    start = datetime(2026, 10, 3, 4, 0, 0)
    frames = tuple(
        FrameZeroPoint(
            frame_path=f"/library/lights/M 99/Apertura 75Q/M99_{session_id}_{index:03d}.fits",
            timestamp=start + timedelta(minutes=index),
            estimate=FrameZeroPointEstimate(
                zero_point_mag=21.5 + 0.01 * ((index % 5) - 2),
                error_mag=0.004,
                star_count=60,
                reason="",
                color_slope=0.08 if band is CatalogBand.SIMBAD_V else None,
                color_reason="" if band is CatalogBand.SIMBAD_V else "color term not fitted: no color",
                star_sample_error_mag=0.02,
            ),
        )
        for index in range(12)
    )
    return SessionZeroPoints(session_id, band, "", frames, star_set_size=80)


def photometry_fixture_metrics() -> PhotometryPipelineQualityMetrics:
    """Build the summary metrics of a healthy two-session run.

    Returns
    -------
    metrics : `PhotometryPipelineQualityMetrics`
        Metrics with every number filled.
    """
    return PhotometryPipelineQualityMetrics(
        # Every star of the stack's list is measured (found); only those that
        # reach the light-curve signal-to-noise floor are saved (processed).
        stars_processed=120,
        stars_found=2400,
        frames_processed=78,
        variable_candidate_count=3,
        cross_session_match_count=90,
        long_term_variable_candidate_count=1,
        astrometry_identified_star_count=100,
        catalog_matched_star_count=100,
        position_only_star_count=15,
        unresolved_star_count=5,
        light_curve_scatter_rms_mag=0.012,
    )


def photometry_fixture_inputs() -> PhotometryRunInputs:
    """Build the run facts of the healthy run.

    Returns
    -------
    inputs : `PhotometryRunInputs`
        Inputs with every value present and a known gain.
    """
    return PhotometryRunInputs(
        comparison_sets=FIXTURE_COMPARISON_SETS,
        registration_drifts_px=[3.0, 5.0, None],
        centroid_shift_summaries=FIXTURE_CENTROID_SUMMARIES,
        stars_with_scatter=80,
        noise_model_star_count=60,
        saturated_points_removed=12,
        stars_with_saturated_points=3,
        session_ties=(
            SessionTieRecord(
                session_id="night-1", reference_session_id="night-1", status="reference", tie_star_count=60
            ),
            SessionTieRecord(
                session_id="night-2",
                reference_session_id="night-1",
                status="tied",
                factor=1.96,
                uncertainty=0.004,
                spread=0.03,
                tie_star_count=45,
            ),
        ),
        session_scintillation=(
            SessionScintillationRecord(
                session_id="night-1",
                source="measured",
                coefficient=1.4,
                measured_coefficient=1.4,
                predicted_young_mmag=2.6,
                used_mmag=3.6,
                member_count=20,
                frame_count=50,
            ),
            SessionScintillationRecord(
                session_id="night-2",
                source="fallback",
                coefficient=1.5,
                predicted_young_mmag=3.2,
                used_mmag=4.8,
                member_count=3,
                frame_count=50,
                reason="3 comparison star(s) are usable and 5 are needed",
            ),
        ),
        median_flux_error_mag=0.02,
        errors_assume_unit_gain=False,
        session_zero_points=(
            _fixture_session_zero_points(CatalogBand.GAIA_G, "night-1"),
            _fixture_session_zero_points(CatalogBand.SIMBAD_V, "night-2"),
        ),
    )


def photometry_fixture_gates() -> list[GateResult]:
    """Build the twelve gates of the healthy run.

    Returns
    -------
    gates : `list` [`GateResult`]
        The gates from `photometry_run_gates` on inputs that pass them all.
    """
    return photometry_run_gates(
        frames_contributed=80,
        rejected_frame_count=2,
        frames_without_timestamp=0,
        session_count=2,
        session_empty_reasons=[],
        sessions_missing_wcs=[],
        no_work_reason=None,
        comparison_sets=FIXTURE_COMPARISON_SETS,
        registration_drifts_px=[3.0, 5.0, None],
        centroid_shift_summaries=FIXTURE_CENTROID_SUMMARIES,
        stars_with_scatter=80,
        known_variable_scores=[3.0 + 0.01 * index for index in range(20)],
        unlisted_scores=[0.05 + 0.001 * index for index in range(60)],
        cutoff_cv=0.04,
        noise_model_stars=60,
        noise_floor_mag=0.01,
        median_flux_error_mag=0.02,
        target_crowding=TargetCrowding("Star_1", False, 40.0, 0.01),
    )


def photometry_fixture_noise_inputs() -> NoiseBudgetInputs:
    """Build the noise-model inputs of the healthy run.

    Returns
    -------
    inputs : `NoiseBudgetInputs`
        A session with a known gain and read noise, a zero point, an
        aperture, a header airmass and a known site height, so every noise
        source is found and nothing is assumed.
    """
    return NoiseBudgetInputs(
        session=SessionNoiseInputs(
            session_id="night-1",
            exposure_s=10.0,
            gain_e_per_adu=0.783,
            gain_is_assumed=False,
            read_noise_e=3.8,
            read_noise_is_assumed=False,
            background_variance_e2=4.0e5,
            point_count=5000,
        ),
        zero_point_mag=21.5,
        zero_point_frame_count=12,
        band_name="Gaia G",
        aperture_diameter_mm=75.0,
        airmass=1.3,
        airmass_frame_count=40,
        site_elevation_m=1400.0,
    )


def photometry_fixture_frame_times_days() -> np.ndarray:
    """Build the frame times of three nights, for the alias peaks.

    Returns
    -------
    time_days : `numpy.ndarray`
        Forty frames a night, three minutes apart, on three nights one day
        and then four days apart.
    """
    nights = np.array([0.0, 1.0, 5.0])
    within_night = np.arange(40) * (3.0 / 1440.0)
    return (nights[:, None] + within_night[None, :]).ravel()


def photometry_emitted_measurements() -> list[QualityMeasurement]:
    """Run the photometry record step on a fixed, fully measured run.

    Returns
    -------
    measurements : `list` of `QualityMeasurement`
        What the record step emits for a healthy two-session run, the run's
        rows, the zero point rows, the noise-model rows, the alias-peak rows
        and the amplitude rows.
    """
    context = PipelineRunContext(
        "M 99", "photometry", "1.3.0", "job-1", "job-1", datetime(2026, 10, 22, tzinfo=UTC)
    )
    inputs = photometry_fixture_inputs()
    return [
        *photometry_run_measurements(
            photometry_fixture_metrics(), photometry_fixture_gates(), inputs, context
        ),
        *zero_point_measurements(inputs.session_zero_points, context),
        *noise_budget_measurements(photometry_fixture_noise_inputs(), context),
        *window_alias_measurements(photometry_fixture_frame_times_days(), context),
        *target_amplitude_measurements(
            TargetAmplitudeInputs(
                star_id="Star_1",
                light_curve=FoldedAmplitude(0.4, 0.01, 1.0, 300, ""),
                period_days=2.87,
                period_source="the target's own periodogram (detected)",
                catalog_amplitude_mag=1.21,
                catalog_band="V",
            ),
            context,
        ),
    ]
