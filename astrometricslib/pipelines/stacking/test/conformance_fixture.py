"""A fixed stacking run for the metric conformance test.

The conformance test (`pipelines/test/test_metric_conformance.py`) needs every
pipeline that records measurements to show that its record step emits each
metric the pipeline declares. This file builds one finished stack summary whose
every number is filled, with two exposure groups, all sixteen gates, a noise
measurement and two member frames, and runs the stacking record step on it.
It adds the two rows of one leave-one-night-out stack and the seventeen rows of
the odd–even difference noise, which the subset jobs store
(`subset_noise_run.py`).
The set-aside check metrics are frame metrics that the frame measurement run
(`frame_measurement_run.py`) stores, so the fixture adds the rows it would add.
The stack star-shape rows come from `stack_star_shape_measurements`, as in the
stage, and the background rows from `background_gradient_measurements` on a
made-up outcome.
"""

import math
from datetime import UTC, datetime
from types import SimpleNamespace

from astrometricslib.models.quality.gate_result import passed_gate
from astrometricslib.models.quality.measurement import QualityMeasurement
from astrometricslib.models.quality.quality_summary import (
    ExposureGroupSummary,
    StackingPipelineQualityMetrics,
    StackQualitySummary,
)
from astrometricslib.models.quality.subset_stacks import SubsetStackResult
from astrometricslib.models.target import FrameRecord
from astrometricslib.pipelines.shared.quality.pipeline_measurements import PipelineRunContext
from astrometricslib.pipelines.stacking.frame_measurement_run import set_aside_measurements_for_frame
from astrometricslib.pipelines.stacking.metrics import GATE_METRIC_BY_NAME
from astrometricslib.pipelines.stacking.odd_even_difference_run import (
    OddEvenResult,
    odd_even_difference_measurements,
)
from astrometricslib.pipelines.stacking.post_processing.aperture_size_noise import (
    ApertureSizeNoise,
    ApertureSizeNoiseOutcome,
)
from astrometricslib.pipelines.stacking.post_processing.background_gradient import (
    BackgroundGradient,
    BackgroundGradientOutcome,
    background_gradient_measurements,
)
from astrometricslib.pipelines.stacking.post_processing.expected_noise import (
    ExpectedNoise,
    ExpectedNoiseOutcome,
)
from astrometricslib.pipelines.stacking.post_processing.flat_match import (
    FlatMatchOutcome,
    flat_match_measurements,
)
from astrometricslib.pipelines.stacking.post_processing.flat_noise_contribution import (
    FlatNoiseContribution,
    FlatNoiseOutcome,
)
from astrometricslib.pipelines.stacking.post_processing.half_pattern import (
    HalfPatternOutcome,
    HalfPatternResult,
)
from astrometricslib.pipelines.stacking.post_processing.normalization_scale import (
    NormalizationScale,
    NormalizationScaleOutcome,
)
from astrometricslib.pipelines.stacking.post_processing.preview_notices import (
    preview_step_skipped_measurements,
)
from astrometricslib.pipelines.stacking.post_processing.preview_steps import SkippedPreviewStep
from astrometricslib.pipelines.stacking.post_processing.record_quality import (
    abandoned_stack_measurements,
    frame_geometry_measurements,
    stacking_measurements,
)
from astrometricslib.pipelines.stacking.post_processing.record_science import StackScience
from astrometricslib.pipelines.stacking.post_processing.stack_membership import (
    StackMember,
    StackMembership,
)
from astrometricslib.pipelines.stacking.post_processing.stack_noise import (
    StackNoiseOutcome,
    StackNoiseResult,
)
from astrometricslib.pipelines.stacking.post_processing.stack_star_shape import (
    stack_star_shape_measurements,
)
from astrometricslib.pipelines.stacking.subset_noise_run import (
    expected_ratio_measurement,
    night_measurements,
)

FIXTURE_TIME = datetime(2026, 10, 22, tzinfo=UTC)


def fixture_noise_outcome() -> StackNoiseOutcome:
    """Give a noise measurement that has every number filled.

    Returns
    -------
    outcome : `StackNoiseOutcome`
        A result with 100 apertures and 10 reference stars.
    """
    return StackNoiseOutcome(
        StackNoiseResult(
            noise_adu=0.002,
            noise_uncertainty_adu=0.00014,
            aperture_count=100,
            reference_flux_adu=0.4,
            reference_uncertainty_adu=0.01,
            reference_star_count=10,
            normalized_noise=0.005,
            normalized_uncertainty=0.0004,
            wcs_source="stack header",
            apertures_created=False,
            aperture_identity="v3-156104df543d",
            size_noise=ApertureSizeNoiseOutcome(
                ApertureSizeNoise(
                    radii_px=(2.0, 4.0, 6.0, 8.0),
                    pixel_counts=(12.6, 50.3, 113.1, 201.1),
                    noises=(0.0008, 0.002, 0.0034, 0.0049),
                    exponent=0.65,
                    exponent_error=0.08,
                    aperture_count=100,
                )
            ),
        )
    )


def fixture_science() -> StackScience:
    """Give the expected noise, flat noise and sky level, all filled.

    Returns
    -------
    science : `StackScience`
        An expected noise with its parts, a flat contribution and a sky level.
        The star peaks are not here: they sit on the exposure groups of
        `fixture_summary` (the second has a clipped star whose peak is
        estimated).
    """
    return StackScience(
        expected_noise=ExpectedNoiseOutcome(
            ExpectedNoise(
                sky_noise=0.0001,
                read_noise=0.00005,
                total_noise=0.000112,
                aperture_area_px=59.4,
                stack_units_per_adu=1.0 / 65535.0,
                frame_count=2,
                predicted_sky_level=0.006,
            )
        ),
        flat_noise=FlatNoiseOutcome(FlatNoiseContribution(0.004, 0.00003, 0.006)),
        stack_sky_level=0.006,
        normalization_scale=NormalizationScaleOutcome(
            NormalizationScale(1.35, 0.01, 9, "Siril's normalization scale, measured on 9 reference stars.")
        ),
    )


def fixture_summary() -> StackQualitySummary:
    """Build a finished stack summary with every number and gate filled.

    Returns
    -------
    summary : `StackQualitySummary`
        A stack of two exposure groups.
    """
    groups = [
        ExposureGroupSummary(
            exposureS=60.0,
            framesSubmitted=10,
            framesStacked=10,
            darkApplied=True,
            stackPath="/stacks/lights/M 99/M99_Stacked.fits",
            brightestStarPeakFraction=0.4,
            brightestStarPeakAboveSkyAdu=24000.0,
            peakSkyAdu=500.0,
            peakClipCeilingAdu=65532.0,
            peakLinearityLimitAdu=60000.0,
            peakFramesWithPeak=3,
            peakFramesClipped=0,
            peakFramesSampled=3,
            peakFramesOnProfileCeiling=3,
            peakCheckedRangeRoomMultiples=80.0,
            peakClipCeilingProvenance="measured",
            peakLinearityLimitProvenance="measured",
        ),
        ExposureGroupSummary(
            exposureS=120.0,
            framesSubmitted=8,
            framesStacked=8,
            darkApplied=True,
            stackPath="/stacks/lights/M 99/groups/M99_Stacked_exp120s.fits",
            alignmentShiftPixels=[3.0, 4.0],
            alignmentZeroOrderReason="Siril found 2 star(s) in the stack and could not match them",
            gainMidRange=2.0,
            gainBrightEndRatio=2.02,
            gainDisagreement=0.01,
            brightestStarPeakFraction=1.3,
            brightestStarPeakAboveSkyAdu=84000.0,
            peakSkyAdu=900.0,
            peakClipCeilingAdu=65532.0,
            peakLinearityLimitAdu=60000.0,
            peakFramesWithPeak=3,
            peakFramesEstimated=3,
            peakFramesClipped=3,
            peakFramesSampled=3,
            peakLargestEstimateToRoomRatio=1.4,
            peakCheckedRangeRoomMultiples=80.0,
            peakClipCeilingProvenance="measured",
            peakLinearityLimitProvenance="measured",
        ),
    ]
    metrics = StackingPipelineQualityMetrics(
        isSpectral=False,
        framesSubmitted=20,
        framesStacked=18,
        rejectedPixelFraction=0.02,
        flatFrameCount=30,
        flatNoiseFraction=0.004,
        flatSmoothingSigmaPx=0.0,
        saturatedPixelFraction=0.0001,
        exposureGroups=groups,
        zeroPixelFraction=0.0,
        negativePixelMaxPct=12,
        stackedFwhmPx=3.1,
        medianInputFwhmPx=3.0,
        expectedStackFwhmPx=3.05,
        stackingDurationS=95.0,
        registrationReferenceStarCount=150,
        framesAccepted=18,
        framesExcludedForGain=1,
        framesExcludedForBackground=0,
        framesSetAside=1,
    )
    summary = StackQualitySummary(
        targetId="M 99",
        stackingMetrics=metrics,
    )
    for gate_name in GATE_METRIC_BY_NAME:
        summary.record_gate(passed_gate(gate_name, 0.01, 0.1, "fixture limit"))
    return summary


def fixture_membership() -> StackMembership:
    """Give a stack of two member frames with known weights.

    Returns
    -------
    membership : `StackMembership`
        Two frames of 60 s and 120 s, the second weighted twice as much.
    """
    frames = [
        SimpleNamespace(
            path="/frames/lights/M 99/Scope/Cam/a.fits", exposure_s=60.0, timestamp=1_792_000_000.0
        ),
        SimpleNamespace(
            path="/frames/lights/M 99/Scope/Cam/b.fits", exposure_s=120.0, timestamp=1_792_000_100.0
        ),
    ]
    return StackMembership((StackMember(frames[0], 1.0), StackMember(frames[1], 2.0)))


def fixture_frame_geometry_rows(context: PipelineRunContext) -> list[QualityMeasurement]:
    """Run the rotation and pointing steps on eight small frame records.

    Parameters
    ----------
    context : `PipelineRunContext`
        The run's shared facts.

    Returns
    -------
    measurements : `list` of `QualityMeasurement`
        The rotation row of each of eight frames and the eight pointing rows.
        Siril's transform for the first frame is the identity and the others
        are turned by 0.004 degrees and move by 0.4 px along the columns and
        0.2 px along the rows from one frame to the next, with a 0.1 px jitter,
        in exposures 120 s apart.
    """
    names = [f"{letter}.fits" for letter in "abcdefgh"]
    frames = [
        SimpleNamespace(
            path=f"/frames/lights/M 99/Scope/Cam/{name}",
            camera="Cam",
            exposure_s=60.0,
            timestamp=1_792_000_000.0 + 120.0 * index,
        )
        for index, name in enumerate(names)
    ]
    turn = math.radians(0.004)
    identity = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]
    homographies = [identity]
    for index in range(1, len(frames)):
        jitter = 0.1 if index % 2 else -0.1
        homographies.append([
            math.cos(turn),
            -math.sin(turn),
            0.4 * index + jitter,
            math.sin(turn),
            math.cos(turn),
            0.2 * index - jitter,
            0.0,
            0.0,
            1.0,
        ])
    diagnostics = {
        "symlinked_light_paths": [frame.path for frame in frames],
        "registration_included": [True] * len(frames),
        "registration_frames": [
            {"dx": homography[2], "dy": homography[5], "star_count": 120, "homography": homography}
            for homography in homographies
        ],
    }
    geometry = frame_geometry_measurements(
        fixture_summary(), context, frames, diagnostics, "M99_Stacked.fits"
    )
    return [*geometry.rotation, *geometry.pointing]


def fixture_pattern_outcome() -> HalfPatternOutcome:
    """Give the pattern measurement of the two half stacks of a fixed fixture.

    Returns
    -------
    outcome : `HalfPatternOutcome`
        A measured result with every part present.
    """
    return HalfPatternOutcome(
        HalfPatternResult(
            pixel_count=250_000,
            tile_count=120,
            shared_variance=2.0e-9,
            shared_variance_error=3.0e-10,
            covariance=2.5e-9,
            covariance_error=3.0e-10,
            difference_variance=4.0e-9,
            difference_variance_error=2.0e-10,
            reference_correction=5.0e-10,
            reference_correction_error=3.0e-11,
            random_variance_full_stack=1.0e-9,
            variance_ratio=2.0,
            variance_ratio_error=0.3,
            rms=4.5e-5,
            rms_error=3.0e-6,
            along_correlation=0.011,
            across_correlation=0.002,
            excess=0.009,
            along_error=0.002,
            across_error=0.002,
            excess_error=0.0015,
        )
    )


def stacking_emitted_measurements() -> list[QualityMeasurement]:
    """Run the stacking record step on a fixed, fully measured stack.

    Returns
    -------
    measurements : `list` of `QualityMeasurement`
        What the record step emits, plus the two set-aside rows of one frame
        and the row of an abandoned stack.
    """
    context = PipelineRunContext("M 99", "stacking", "1.3.0", "job-1", "job-1", FIXTURE_TIME)
    measurements = stacking_measurements(
        fixture_summary(),
        context,
        "M99_Stacked.fits",
        fixture_noise_outcome(),
        fixture_membership(),
        science=fixture_science(),
    )
    frame = FrameRecord(path="/frames/lights/M 99/Scope/Cam/a.fits", camera="Cam", exposure_s=60)
    measurements.extend(fixture_frame_geometry_rows(context))
    measurements.extend(abandoned_stack_measurements(context, 3600.5, 3600))
    measurements.extend(
        preview_step_skipped_measurements(
            [SkippedPreviewStep("GraXpert", "GraXpert did not finish")], context, "M99_Stacked.fits"
        )
    )
    measurements.extend(
        background_gradient_measurements(
            BackgroundGradientOutcome(
                BackgroundGradient(
                    level=0.0147,
                    spread_fraction=0.0082,
                    range_fraction=0.0125,
                    tilt_fraction=0.0053,
                    tilt_angle_deg=35.0,
                    tilt_position_angle_deg=120.0,
                    position_angle_reason="",
                    radial_fraction=-0.0068,
                    plane_fit_rms_fraction=0.0018,
                    radial_fit_rms_fraction=0.0015,
                    bin_count=4096,
                )
            ),
            context,
            context.stack_subject("M99_Stacked.fits"),
        )
    )
    measurements.extend(
        flat_match_measurements(
            FlatMatchOutcome(
                flat_frame_count=16,
                light_frame_count=24,
                flat_shadow_count=9,
                correlation_at_zero=0.31,
                correlation_outside_shadows=0.12,
                search_excess_sigmas=9.0,
                best_correlation=0.35,
                shift_x_px=-2.1,
                shift_y_px=2.1,
                rotation_deg=-0.17,
                shift_x_uncertainty_px=0.2,
                shift_y_uncertainty_px=0.1,
                rotation_uncertainty_deg=0.01,
                displaced_correlation_std=0.046,
                split_half_correlation=0.81,
            ),
            context,
            context.stack_subject("M99_Stacked.fits"),
        )
    )
    measurements.extend(
        night_measurements(
            context,
            "M99_L_Stacked.without-2026-10-01",
            "2026-10-01",
            0.4,
            "",
            SubsetStackResult(targetId="M 99", label="M99_L_Stacked.without-2026-10-01"),
            fixture_noise_outcome(),
        )
    )
    measurements.append(
        expected_ratio_measurement(
            context,
            context.stack_subject(
                "_subsets/M99_L_Stacked.without-2026-10-01/M99_L_Stacked.without-2026-10-01.fits"
            ),
            None,
            SubsetStackResult(
                targetId="M 99", label="M99_L_Stacked.without-2026-10-01", effectiveFrameCount=9.0
            ),
            "",
        )
    )
    measurements.extend(
        odd_even_difference_measurements(
            context,
            context.stack_subject("M99_L_Stacked.fits"),
            OddEvenResult(
                noise=fixture_noise_outcome(),
                counts=(9.0, 9.5),
                variance_factor=0.2,
                shared_fractions=(0.1, 0.12),
                model_ratio=1.5,
                pattern=fixture_pattern_outcome(),
            ),
        )
    )
    measurements.extend(
        set_aside_measurements_for_frame(
            {"sky_median_adu": 500.0, "sky_unevenness": 0.02, "pointing_offset_fraction": 0.01},
            frame,
            "M 99",
            run_id="job-1",
            job_id="job-1",
            measured_at=FIXTURE_TIME,
            capture_setting_id=None,
        )
    )
    measurements.extend(
        # A stack file that is not there gives the not-measured row of every
        # star-shape metric, which is what the stage records when the stars
        # cannot be measured.
        stack_star_shape_measurements(context, "/nonexistent/M99_Stacked.fits", is_spectral=False)
    )
    return measurements
