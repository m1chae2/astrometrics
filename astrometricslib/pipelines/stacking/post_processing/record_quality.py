"""Builds and records the quality measurements of one stack.

The stacking stage keeps its checks where they are measured (the frame
the set-aside check, the background check, the flat assessment and so on), and
collects their results in the stack's quality summary. This file does not judge
anything. It only turns that finished summary into quality measurements and
stores them next to the summary, which stays as it is.

Five kinds of measurement are made:

- The summary's numbers, such as the rejected pixel fraction, the flat noise
  and the star widths, each under a name that says how it was measured.
- The summary's self-checks (gates), each stored with its outcome and limit.
- The noise of the stack in empty sky, on a flux scale that is the same for
  every stack of the target (see `stack_noise.py`), and the effective frame
  count and time (see `stack_membership.py`).
- The noise the stack's frames predict, the noise the master flat adds, the
  stack's sky level and the brightest star's peak of each exposure group (see
  `record_science.py`), each stored as parts.
- One weight for each frame that went into the stack.

Nothing here reads the clock: the caller supplies the time. A failure while
measuring or storing is logged and never fails the stack.
"""

import logging
import math
import os
import time
from collections.abc import Callable, Sequence
from typing import Any, NamedTuple

import numpy as np

from astrometricslib._internal.drivers.calibration_library import BIAS_FRAME_PATHS_KEY, FLAT_FRAME_PATHS_KEY
from astrometricslib._internal.drivers.driver_set import Drivers
from astrometricslib.models.quality.gate_result import GateResult
from astrometricslib.models.quality.limit import LimitTier, QualityLimit
from astrometricslib.models.quality.measurement import (
    MeasurementStatus,
    QualityMeasurement,
    QualitySubject,
)
from astrometricslib.models.quality.metric_spec import MetricSpec
from astrometricslib.models.quality.quality_summary import ExposureGroupSummary, StackQualitySummary
from astrometricslib.pipelines.shared.quality.frame_measurement import frame_subject
from astrometricslib.pipelines.shared.quality.notices import (
    NOTICE_REGISTER_ENTRY,
    camera_without_profile_measurement,
    notice_measurement,
)
from astrometricslib.pipelines.shared.quality.pipeline_measurements import (
    GateLimitSource,
    PipelineRunContext,
    build_measurement,
    gate_measurement,
    record_run_measurements,
)
from astrometricslib.pipelines.shared.registration_record import build_registration_record
from astrometricslib.pipelines.stacking.metrics import (
    GATE_METRIC_BY_NAME,
    STACKING_ABANDONED_AFTER_S,
    STACKING_APERTURE_SET_NUMBER,
    STACKING_BIAS_UNIQUE_FRAME_COUNT,
    STACKING_DARK_UNIQUE_FRAME_COUNT,
    STACKING_DURATION_S,
    STACKING_EFFECTIVE_FRAME_COUNT,
    STACKING_EFFECTIVE_TIME_READ_NOISE_S,
    STACKING_EFFECTIVE_TIME_S,
    STACKING_EMPTY_APERTURE_NOISE_NORMALIZED,
    STACKING_EMPTY_APERTURE_NOISE_SIZE_EXPONENT,
    STACKING_EMPTY_APERTURE_NOISE_STACK_UNIT,
    STACKING_EXPECTED_STACK_FWHM_PX,
    STACKING_FLAT_FRAME_COUNT,
    STACKING_FLAT_NOISE_FRACTION,
    STACKING_FLAT_SMOOTHING_SIGMA_PX,
    STACKING_FRAME_WEIGHT,
    STACKING_FRAMES_ACCEPTED,
    STACKING_FRAMES_EXCLUDED_FOR_BACKGROUND,
    STACKING_FRAMES_EXCLUDED_FOR_GAIN,
    STACKING_FRAMES_SET_ASIDE,
    STACKING_FRAMES_STACKED,
    STACKING_FRAMES_SUBMITTED,
    STACKING_GROUP_ALIGNMENT_SHIFT_PX,
    STACKING_GROUP_EXPOSURE_S,
    STACKING_GROUP_FRAMES_STACKED,
    STACKING_GROUP_FRAMES_SUBMITTED,
    STACKING_GROUP_GAIN_APPLIED,
    STACKING_GROUP_GAIN_BRIGHT_END_RATIO,
    STACKING_GROUP_GAIN_DISAGREEMENT,
    STACKING_GROUP_GAIN_MID_RANGE,
    STACKING_MEDIAN_INPUT_FWHM_PX,
    STACKING_METRICS,
    STACKING_NEGATIVE_PIXEL_MAX_FRACTION,
    STACKING_NOISE_REFERENCE_FLUX_STACK_UNIT,
    STACKING_NOTICE_EXPOSURE_GROUP_FLUX_DRIFT,
    STACKING_NOTICE_EXPOSURE_GROUP_LEFT_OUT,
    STACKING_NOTICE_EXPOSURE_GROUP_NOT_JUDGED,
    STACKING_NOTICE_EXPOSURE_GROUP_ZERO_ORDER,
    STACKING_NOTICE_FLAT_CALIBRATION_NOTE,
    STACKING_NOTICE_FRAMES_MOVED_TO_EXCLUDED,
    STACKING_NOTICE_SINGLE_FRAME_STACK,
    STACKING_NOTICE_STACK_CROPPED,
    STACKING_NOTICE_STACK_TURNED,
    STACKING_POINT_SOURCE_DEPTH_5SIGMA_MAG,
    STACKING_REGISTRATION_REFERENCE_STAR_COUNT,
    STACKING_REJECTED_PIXEL_FRACTION,
    STACKING_SATURATED_PIXEL_FRACTION,
    STACKING_STACKED_FWHM_PX,
    STACKING_SURFACE_BRIGHTNESS_LIMIT_3SIGMA_10ARCSEC_MAG_PER_ARCSEC2,
    STACKING_ZERO_PIXEL_FRACTION,
)
from astrometricslib.pipelines.stacking.notice_reasons import (
    exposure_group_flux_warning_reason,
    exposure_group_left_out_reason,
    exposure_group_not_judged_reason,
    exposure_group_zero_order_reason,
    flat_calibration_issue_reason,
    frames_moved_to_excluded_reason,
    single_frame_stack_reason,
    stack_cropped_reason,
    stack_turned_reason,
    uncovered_flat_calibration_issues,
)
from astrometricslib.pipelines.stacking.post_processing.aperture_size_noise import ApertureSizeNoiseOutcome
from astrometricslib.pipelines.stacking.post_processing.aperture_storage import APERTURE_FILE_NAME
from astrometricslib.pipelines.stacking.post_processing.calibration_record import (
    record_calibration_identities,
)
from astrometricslib.pipelines.stacking.post_processing.depth_limits import (
    DepthLimit,
    GaiaLookup,
    cached_gaia_lookup,
    measure_depth_limits,
)
from astrometricslib.pipelines.stacking.post_processing.difference_noise import (
    discard_noise_sums,
    save_noise_sums,
)
from astrometricslib.pipelines.stacking.post_processing.empty_apertures import (
    StackDepth,
    aperture_identity_to_number,
)
from astrometricslib.pipelines.stacking.post_processing.field_rotation import (
    MULTI_GROUP_REASON,
    UNMATCHED_REASON,
    field_rotation_measurements,
)
from astrometricslib.pipelines.stacking.post_processing.flat_match import flat_match_rows
from astrometricslib.pipelines.stacking.post_processing.record_science import (
    StackScience,
    compute_stack_science,
    science_measurements,
)
from astrometricslib.pipelines.stacking.post_processing.registration_shifts import pointing_measurements
from astrometricslib.pipelines.stacking.post_processing.stack_membership import (
    StackMembership,
    determine_stack_members,
    effective_exposure_seconds,
    effective_frame_count,
    effective_read_noise_time_seconds,
    normalized_weights,
    reference_group_frame_paths,
    registration_reference_from_diagnostics,
)
from astrometricslib.pipelines.stacking.post_processing.stack_noise import (
    NO_WCS_REASON,
    StackNoiseOutcome,
    measure_stack_noise,
)

logger = logging.getLogger(__name__)

__all__ = [
    "GATE_LIMIT_SOURCES",
    "FrameGeometryRows",
    "aperture_set_measurement",
    "depth_limit_measurements",
    "exposure_group_subject",
    "frame_geometry_measurements",
    "frame_weight_measurements",
    "gate_for_measurement",
    "group_summary_measurements",
    "measure_noise_safely",
    "membership_count_measurements",
    "noise_measurements",
    "record_stacking_quality",
    "size_exponent_measurements",
    "stack_depth_of",
    "stack_turned_measurement",
    "stacking_measurements",
    "stacking_notice_measurements",
]

_SPEC_BY_NAME: dict[str, MetricSpec] = {spec.name: spec for spec in STACKING_METRICS}

# How each gate's limit was obtained; `GATE_LIMIT_SOURCES` below joins it with
# the metric that stores each gate. A limit that was measured on a validated
# data set is a validated-dataset limit. A limit derived from physics is a
# physical budget. A limit that is a designed value nobody has measured yet,
# even when some evidence exists so far, is a design estimate. A rule that
# follows from how the data are used (a mismatch count, a dropped group) is
# geometry. The saturation level that the saturated-pixel check counts comes
# from the camera profile, but the share of saturated pixels that flags a stack
# does not, so that gate is a design estimate too.
_GATE_TIERS: dict[str, tuple[LimitTier, str | None]] = {
    # No limit at all: setting a minority gain aside corrects the stack.
    "gain_homogeneity": (LimitTier.GEOMETRY, None),
    # The 25% warning threshold (13% is the largest normal share).
    "frame_set_aside": (LimitTier.DESIGN_ESTIMATE, "STK-03"),
    # The gap ratio of 4 rests on unit tests with made-up sky levels.
    "background_homogeneity": (LimitTier.DESIGN_ESTIMATE, "STK-04"),
    # The 10% and 90% of full scale are common practice, "design estimates"
    # in the code, with no validation on this observatory's data.
    "flat_level": (LimitTier.DESIGN_ESTIMATE, None),
    # 0.5% adds under 3% to the stack's noise variance (arithmetic on
    # measured noise levels), so it is a budget derived from physics.
    "flat_noise": (LimitTier.PHYSICAL_BUDGET, "STK-05"),
    "calibration_metadata": (LimitTier.GEOMETRY, None),
    "calibration_frame_count": (LimitTier.GEOMETRY, None),
    # The dark and bias limits are partly measured
    # on one library and not tested on held-out data, so they are design
    # estimates.
    "dark_level": (LimitTier.DESIGN_ESTIMATE, "STK-51"),
    "dark_noise": (LimitTier.DESIGN_ESTIMATE, "STK-49"),
    "dark_light_leak": (LimitTier.DESIGN_ESTIMATE, "STK-50"),
    "bias_level": (LimitTier.DESIGN_ESTIMATE, "STK-48"),
    "bias_noise": (LimitTier.DESIGN_ESTIMATE, "STK-49"),
    # No calibration frame in the library has a zero share between 0
    # and 72%, so any limit in that gap separates the two groups; the 0.1%
    # figure follows the 2026-10-02 offset test.
    "dark_zero_pixel_fraction": (LimitTier.VALIDATED_DATASET, "STK-47"),
    "bias_zero_pixel_fraction": (LimitTier.VALIDATED_DATASET, "STK-47"),
    # A rule of how the library selects darks: a light needs a dark within
    # 0.1 s.
    "dark_missing": (LimitTier.GEOMETRY, None),
    "light_temperature_spread": (LimitTier.DESIGN_ESTIMATE, "STK-55"),
    # The 5% value is a design choice inside a measured range.
    "exposure_group_linearity": (LimitTier.DESIGN_ESTIMATE, "STK-20"),
    "exposure_groups_combined": (LimitTier.GEOMETRY, None),
    # The 20% zero share was placed between two groups of one session.
    "raw_frame_clipping": (LimitTier.DESIGN_ESTIMATE, "STK-22"),
    # The normal range is measured, the detection side is not.
    "rejected_pixel_fraction": (LimitTier.DESIGN_ESTIMATE, "STK-24"),
    # The false-positive side is measured, the detection side is not.
    "stack_sharpness": (LimitTier.DESIGN_ESTIMATE, "STK-25"),
    "spectral_registration": (LimitTier.GEOMETRY, None),
    # The 0.1% share is "a guess so far" in the code.
    "saturated_pixel_fraction": (LimitTier.DESIGN_ESTIMATE, None),
    "zero_pixel_fraction": (LimitTier.VALIDATED_DATASET, "STK-26"),
    "negative_pixels": (LimitTier.VALIDATED_DATASET, "STK-26"),
}

GATE_LIMIT_SOURCES: dict[str, GateLimitSource] = {
    gate_name: GateLimitSource(GATE_METRIC_BY_NAME[gate_name], tier, register_entry)
    for gate_name, (tier, register_entry) in _GATE_TIERS.items()
}

# Summary fields on `StackingPipelineQualityMetrics`: the metric each fills and
# the reason given when the field is empty.
_METRICS_FIELDS: dict[str, tuple[str, str]] = {
    "frames_submitted": (STACKING_FRAMES_SUBMITTED, "the stage reported no frame count"),
    "frames_stacked": (STACKING_FRAMES_STACKED, "the stage reported no frame count"),
    "rejected_pixel_fraction": (
        STACKING_REJECTED_PIXEL_FRACTION,
        "the stacker did not report how many pixels it rejected (a single-frame stack rejects none)",
    ),
    "flat_frame_count": (STACKING_FLAT_FRAME_COUNT, "the stack used no flat frames"),
    "flat_noise_fraction": (
        STACKING_FLAT_NOISE_FRACTION,
        "the stack used no flat frames, or their noise could not be estimated",
    ),
    "flat_smoothing_sigma_px": (STACKING_FLAT_SMOOTHING_SIGMA_PX, "the stack used no flat frames"),
    "saturated_pixel_fraction": (
        STACKING_SATURATED_PIXEL_FRACTION,
        "the stack's saturated pixels could not be measured",
    ),
    "zero_pixel_fraction": (
        STACKING_ZERO_PIXEL_FRACTION,
        "the stack file could not be read to count zero pixels",
    ),
    "negative_pixel_max_pct": (
        STACKING_NEGATIVE_PIXEL_MAX_FRACTION,
        "Siril printed no negative-pixel warning",
    ),
    "stacked_fwhm_px": (
        STACKING_STACKED_FWHM_PX,
        "the star width does not apply to this stack or could not be measured",
    ),
    "median_input_fwhm_px": (
        STACKING_MEDIAN_INPUT_FWHM_PX,
        "the star width does not apply to this stack or the input frames could not be measured",
    ),
    "expected_stack_fwhm_px": (
        STACKING_EXPECTED_STACK_FWHM_PX,
        "the star width does not apply to this stack or the input frames could not be measured",
    ),
    "stacking_duration_s": (STACKING_DURATION_S, "the stacking program reported no duration"),
    "registration_reference_star_count": (
        STACKING_REGISTRATION_REFERENCE_STAR_COUNT,
        "no single registration reference frame could be identified",
    ),
    "frames_accepted": (STACKING_FRAMES_ACCEPTED, "the input checks did not run"),
    "frames_excluded_for_gain": (STACKING_FRAMES_EXCLUDED_FOR_GAIN, "the input checks did not run"),
    "frames_excluded_for_background": (
        STACKING_FRAMES_EXCLUDED_FOR_BACKGROUND,
        "the input checks did not run",
    ),
    "frames_set_aside": (STACKING_FRAMES_SET_ASIDE, "the input checks did not run"),
    "dark_unique_frame_count": (
        STACKING_DARK_UNIQUE_FRAME_COUNT,
        "the stack used no dark, or the dark frames' numbers were not measured",
    ),
    "bias_unique_frame_count": (
        STACKING_BIAS_UNIQUE_FRAME_COUNT,
        "the stack used no bias, or the bias frames' numbers were not measured",
    ),
}

# Fields on `ExposureGroupSummary` that are plain numbers, with the reason
# given when the group has none.
_GROUP_FIELDS: dict[str, tuple[str, str]] = {
    "exposure_s": (STACKING_GROUP_EXPOSURE_S, "the group reported no exposure"),
    "frames_submitted": (STACKING_GROUP_FRAMES_SUBMITTED, "the group reported no frame count"),
    "frames_stacked": (STACKING_GROUP_FRAMES_STACKED, "the group reported no frame count"),
    "gain_mid_range": (
        STACKING_GROUP_GAIN_MID_RANGE,
        "this is the reference group, or its brightness ratio could not be measured",
    ),
    "gain_bright_end_ratio": (
        STACKING_GROUP_GAIN_BRIGHT_END_RATIO,
        "this is the reference group, or its brightness ratio could not be measured",
    ),
    "gain_disagreement": (
        STACKING_GROUP_GAIN_DISAGREEMENT,
        "this is the reference group, or its brightness ratios could not be compared",
    ),
    "gain_applied": (
        STACKING_GROUP_GAIN_APPLIED,
        "the stack is of one exposure group, or the group was left out of the combination, or the "
        "combination could not measure its gain and applied none",
    ),
}


def exposure_group_subject(
    context: PipelineRunContext, stack_file_name: str, group: ExposureGroupSummary, group_index: int
) -> QualitySubject:
    """Name the subject of one exposure group's values.

    A group is stacked on its own and its stack is kept in the ``groups``
    folder beside the combined stack, so the group's own stack file names the
    subject. A stack of one exposure length has one group whose file is the
    stack itself, so its group values sit on the stack's own subject. A group
    that could not be stacked has no file; it is named after the combined
    stack, its place in the list and its exposure.

    Parameters
    ----------
    context : `PipelineRunContext`
        The run's shared facts.
    stack_file_name : `str`
        The combined stack's file name.
    group : `ExposureGroupSummary`
        The group.
    group_index : `int`
        The group's place in the summary's list.

    Returns
    -------
    subject : `QualitySubject`
        Level ``stack``.
    """
    if group.stack_path:
        folder = os.path.basename(os.path.dirname(group.stack_path))
        name = os.path.basename(group.stack_path)
        return context.stack_subject(f"groups/{name}" if folder == "groups" else name)
    return context.stack_subject(f"{stack_file_name}#group-{group_index}-{group.exposure_s:g}s")


def _value_measurement(
    metric_name: str,
    value: float | int | None,
    reason: str,
    context: PipelineRunContext,
    subject: QualitySubject,
) -> QualityMeasurement:
    """Build the measurement of one summary number.

    Parameters
    ----------
    metric_name : `str`
        The metric's name.
    value : `float` or `int` or `None`
        The number, or `None` when the summary has none.
    reason : `str`
        Why there may be no number.
    context : `PipelineRunContext`
        The run's shared facts.
    subject : `QualitySubject`
        What the number is about.

    Returns
    -------
    measurement : `QualityMeasurement`
        A measured record, or a not-measured one with the reason.
    """
    return build_measurement(
        _SPEC_BY_NAME[metric_name],
        None if value is None else float(value),
        context,
        subject,
        reason=reason,
    )


def abandoned_stack_measurements(
    context: PipelineRunContext, working_seconds: float, budget_seconds: float
) -> list[QualityMeasurement]:
    """Build the processing-decision row for a stack that was abandoned.

    Parameters
    ----------
    context : `PipelineRunContext`
        The run's shared facts.
    working_seconds : `float`
        How long the stack worked before it was abandoned, not counting time
        spent waiting for the Siril lock.
    budget_seconds : `float`
        The time budget the stack ran past.

    Returns
    -------
    measurements : `list` of `QualityMeasurement`
        One row on the run's subject, with the check outcome ``failed`` and
        the time budget as its limit, so the stacking job lists it as a
        warning. Its `action_taken` says the stack was abandoned and states
        the budget.
    """
    return [
        notice_measurement(
            _SPEC_BY_NAME[STACKING_ABANDONED_AFTER_S],
            float(working_seconds),
            context,
            context.run_subject(),
            f"stacking timed out after {budget_seconds:g}s",
            action_taken=f"stack abandoned after its {budget_seconds:g} s time budget",
            limit=QualityLimit(
                value=float(budget_seconds),
                unit="s",
                tier=LimitTier.DESIGN_ESTIMATE,
                derivation=(
                    "The time budget of the stack: 300 s plus 30 s for each frame, and never under 600 s. "
                    "A safety net to find a stuck run, not an expected run time (validation register "
                    "STK-D37)."
                ),
                registerEntry=NOTICE_REGISTER_ENTRY,
            ),
        )
    ]


def stack_turned_measurement(
    context: PipelineRunContext, stack_file_name: str, degrees: int, turn_reason: str
) -> QualityMeasurement:
    """Build the row that says a stack was saved turned by a quarter turn.

    The row is stored apart from the stack's other rows, because the turn is
    made after them (see `quarter_turn.apply_quarter_turn`), and it is also
    made for an up-to-date stack that is turned later.

    Parameters
    ----------
    context : `PipelineRunContext`
        The run's shared facts.
    stack_file_name : `str`
        The stack's file name.
    degrees : `int`
        The turn applied: 90, 180 or 270.
    turn_reason : `str`
        The turn's own sentence.

    Returns
    -------
    measurement : `QualityMeasurement`
        A notice row whose value is the degrees turned.
    """
    return notice_measurement(
        _SPEC_BY_NAME[STACKING_NOTICE_STACK_TURNED],
        float(degrees),
        context,
        context.stack_subject(stack_file_name),
        stack_turned_reason(turn_reason),
        action_taken=f"stack turned {degrees} degrees so north is near the top",
    )


def stacking_notice_measurements(
    summary: StackQualitySummary, context: PipelineRunContext, stack_file_name: str
) -> list[QualityMeasurement]:
    """Build the notice rows of one stack: the warnings that are not gates.

    A notice is stored only when it happened. The rows carry the same
    sentences a reader sees in the job's warnings (see
    `astrometricslib.pipelines.shared.quality.notices`). The stack's
    timeout is stored apart, by the run that gave up on the stack.

    Parameters
    ----------
    summary : `StackQualitySummary`
        The finished summary.
    context : `PipelineRunContext`
        The run's shared facts.
    stack_file_name : `str`
        The stack's file name.

    Returns
    -------
    measurements : `list` of `QualityMeasurement`
        A row for frames moved to the excluded folder, one for a stack of
        one frame, one for a stack whose edges were cropped, one for each
        exposure group left out for a reason other than nonlinearity (a
        nonlinear group is reported by the ``exposure_group_linearity``
        gate), one for the flat issues that no flat gate reports (its reason
        joins their sentences), and one for a camera with no profile.
    """
    stack_subject = context.stack_subject(stack_file_name)
    rows: list[QualityMeasurement] = []
    moved = summary.stacking_metrics.frames_set_aside
    if moved:
        rows.append(
            notice_measurement(
                _SPEC_BY_NAME[STACKING_NOTICE_FRAMES_MOVED_TO_EXCLUDED],
                float(moved),
                context,
                stack_subject,
                frames_moved_to_excluded_reason(moved),
                action_taken="frames moved to the _excluded folder",
            )
        )
    if not summary.quality_processing_applied:
        rows.append(
            notice_measurement(
                _SPEC_BY_NAME[STACKING_NOTICE_SINGLE_FRAME_STACK],
                float(summary.stacking_metrics.frames_stacked or 1),
                context,
                stack_subject,
                single_frame_stack_reason(),
            )
        )
    crop_reason = summary.stacking_metrics.stack_crop_reason
    if crop_reason:
        rows.append(
            notice_measurement(
                _SPEC_BY_NAME[STACKING_NOTICE_STACK_CROPPED],
                float(summary.stacking_metrics.stack_crop_area_fraction or 0.0),
                context,
                stack_subject,
                stack_cropped_reason(crop_reason),
                action_taken="stack cropped to the area most frames cover",
            )
        )
    for index, group in enumerate(summary.stacking_metrics.exposure_groups):
        if group.left_out_reason and not group.gain_nonlinear:
            rows.append(
                notice_measurement(
                    _SPEC_BY_NAME[STACKING_NOTICE_EXPOSURE_GROUP_LEFT_OUT],
                    float(group.frames_submitted),
                    context,
                    exposure_group_subject(context, stack_file_name, group, index),
                    exposure_group_left_out_reason(group.exposure_s, group.left_out_reason),
                    action_taken="exposure group left out of the combined stack",
                )
            )
    for index, group in enumerate(summary.stacking_metrics.exposure_groups):
        if group.gain_not_judged_reason:
            rows.append(
                notice_measurement(
                    _SPEC_BY_NAME[STACKING_NOTICE_EXPOSURE_GROUP_NOT_JUDGED],
                    float(group.frames_submitted),
                    context,
                    exposure_group_subject(context, stack_file_name, group, index),
                    exposure_group_not_judged_reason(group.exposure_s, group.gain_not_judged_reason),
                    action_taken="exposure group kept without a brightness check",
                )
            )
    for index, group in enumerate(summary.stacking_metrics.exposure_groups):
        if group.alignment_zero_order_reason and not group.left_out_reason:
            rows.append(
                notice_measurement(
                    _SPEC_BY_NAME[STACKING_NOTICE_EXPOSURE_GROUP_ZERO_ORDER],
                    float(group.frames_submitted),
                    context,
                    exposure_group_subject(context, stack_file_name, group, index),
                    exposure_group_zero_order_reason(group.exposure_s, group.alignment_zero_order_reason),
                    action_taken="exposure group lined up by its zero-order star",
                )
            )
    for index, group in enumerate(summary.stacking_metrics.exposure_groups):
        if group.stack_flux_warning and not group.left_out_reason:
            rows.append(
                notice_measurement(
                    _SPEC_BY_NAME[STACKING_NOTICE_EXPOSURE_GROUP_FLUX_DRIFT],
                    float(group.frames_submitted),
                    context,
                    exposure_group_subject(context, stack_file_name, group, index),
                    exposure_group_flux_warning_reason(group.exposure_s, group.stack_flux_warning),
                    action_taken="exposure group kept although its stack's flux drifted",
                )
            )
    flat_issues = uncovered_flat_calibration_issues(summary.stacking_metrics.flat_calibration_issues)
    if flat_issues:
        rows.append(
            notice_measurement(
                _SPEC_BY_NAME[STACKING_NOTICE_FLAT_CALIBRATION_NOTE],
                float(len(flat_issues)),
                context,
                stack_subject,
                "; ".join(flat_calibration_issue_reason(issue) for issue in flat_issues),
            )
        )
    profile = summary.camera_profile
    if profile is not None and profile.is_generic_fallback and profile.camera_name:
        rows.append(camera_without_profile_measurement(profile.camera_name, context, stack_subject))
    return rows


def gate_for_measurement(gate: GateResult) -> GateResult:
    """Put a gate's number in the unit its metric declares.

    The negative-pixel check quotes whole percent; its metric is a fraction,
    like every other share. The gate itself is not changed.

    Parameters
    ----------
    gate : `GateResult`
        The gate as recorded on the summary.

    Returns
    -------
    gate : `GateResult`
        A copy for the measurement.
    """
    if gate.name != "negative_pixels":
        return gate
    return gate.model_copy(
        update={
            "measured_value": None if gate.measured_value is None else gate.measured_value / 100.0,
            "limit": None if gate.limit is None else gate.limit / 100.0,
        }
    )


def aperture_set_measurement(
    metric_name: str,
    identity: str | None,
    context: PipelineRunContext,
    subject: QualitySubject,
    reason: str = "",
) -> QualityMeasurement:
    """Build the row that names the aperture set of a noise measurement.

    Why a row of its own: a row's value is a number, and the set's identity
    (for example ``"v3-156104df543d"``) is text. The identity is stored as one
    exact whole number (see `aperture_identity_to_number`), in a separate row
    per noise family, beside the noise rows. No existing text field fits: the
    reason is free text that readers must not parse, and the subject's variant
    names a subset, not a set of apertures. A new column would need a store
    migration. A reader takes the newest row of this metric for a subject, as
    for any other metric, and turns the value back into text with
    `aperture_identity_from_number`.

    Parameters
    ----------
    metric_name : `str`
        ``stacking.aperture_set_number`` or
        ``stacking.odd_even_difference_aperture_set_number``.
    identity : `str` or `None`
        The set's identity (`ApertureSet.identity`), or `None` when nothing
        was measured.
    context : `PipelineRunContext`
        The run's shared facts.
    subject : `QualitySubject`
        The stack the noise rows are about.
    reason : `str`, optional
        Why there is no identity, when `identity` is `None`.

    Returns
    -------
    measurement : `QualityMeasurement`
        A measured row, or a not-measured one with the reason.
    """
    if not identity:
        return build_measurement(
            _SPEC_BY_NAME[metric_name],
            None,
            context,
            subject,
            reason=reason or "the noise was not measured, so no aperture set was used",
        )
    return build_measurement(
        _SPEC_BY_NAME[metric_name], aperture_identity_to_number(identity), context, subject
    )


def noise_measurements(
    outcome: StackNoiseOutcome, context: PipelineRunContext, subject: QualitySubject
) -> list[QualityMeasurement]:
    """Build the noise measurements of a stack and the aperture set they used.

    Parameters
    ----------
    outcome : `StackNoiseOutcome`
        The noise measurement or the reason there is none.
    context : `PipelineRunContext`
        The run's shared facts.
    subject : `QualitySubject`
        The stack.

    Returns
    -------
    measurements : `list` of `QualityMeasurement`
        The noise, the reference flux, their ratio and the number that names
        the aperture set; all not measured, with the reason, when there is no
        result.
    """
    result = outcome.result
    reason = outcome.reason or "the noise was not measured"
    if result is None:
        return [
            build_measurement(_SPEC_BY_NAME[name], None, context, subject, reason=reason)
            for name in (
                STACKING_EMPTY_APERTURE_NOISE_STACK_UNIT,
                STACKING_NOISE_REFERENCE_FLUX_STACK_UNIT,
                STACKING_EMPTY_APERTURE_NOISE_NORMALIZED,
            )
        ] + [aperture_set_measurement(STACKING_APERTURE_SET_NUMBER, None, context, subject, reason)]
    rows = [
        build_measurement(
            _SPEC_BY_NAME[STACKING_EMPTY_APERTURE_NOISE_STACK_UNIT],
            result.noise_adu,
            context,
            subject,
            uncertainty=result.noise_uncertainty_adu,
            sample_count=result.aperture_count,
        ),
        build_measurement(
            _SPEC_BY_NAME[STACKING_NOISE_REFERENCE_FLUX_STACK_UNIT],
            result.reference_flux_adu,
            context,
            subject,
            uncertainty=result.reference_uncertainty_adu,
            sample_count=result.reference_star_count,
        ),
        build_measurement(
            _SPEC_BY_NAME[STACKING_EMPTY_APERTURE_NOISE_NORMALIZED],
            result.normalized_noise,
            context,
            subject,
            uncertainty=result.normalized_uncertainty,
            sample_count=result.aperture_count,
        ),
    ]
    # A measured row keeps a note about how it was made: where the stack's
    # sky positions were moved to, and how well the stars agreed afterwards.
    notes = [result.position_note]
    if result.saturated_reference_stars:
        notes.append(
            f"{result.saturated_reference_stars} stored reference star(s) were left out because they "
            f"reach the camera's saturation level ({result.saturation_source})."
        )
    # Every row says which apertures it was measured in and how deep the stack
    # that chose them was, so rows of different sets are never compared.
    notes.append(result.aperture_definition_note)
    # Where the sky coordinates came from: the stack header, the registration
    # reference frame, or a member frame of the reference exposure group.
    if result.wcs_source:
        notes.append(f"Sky coordinates from the {result.wcs_source}.")
    note = " ".join(part for part in notes if part)
    if note:
        rows = [row.model_copy(update={"reason": note}) for row in rows]
    # The identity goes in its own row (no reason text), so a reader can tell
    # whether two stacks' noise came from the same apertures.
    size_rows = size_exponent_measurements(result.size_noise, context, subject)
    return [
        *rows,
        aperture_set_measurement(STACKING_APERTURE_SET_NUMBER, result.aperture_identity, context, subject),
        *size_rows,
    ]


def size_exponent_measurements(
    size_noise: ApertureSizeNoiseOutcome | None, context: PipelineRunContext, subject: QualitySubject
) -> list[QualityMeasurement]:
    """Build the row of the noise-against-aperture-size exponent.

    Parameters
    ----------
    size_noise : `ApertureSizeNoiseOutcome` or `None`
        What the size measurement gave, or `None` when it was not tried (a
        stack that may not choose apertures). Then no row is made.
    context : `PipelineRunContext`
        The run's shared facts.
    subject : `QualitySubject`
        The stack.

    Returns
    -------
    rows : `list` of `QualityMeasurement`
        Nothing when the measurement was not tried; otherwise one row: the
        exponent with its uncertainty and the noise at each radius in the
        reason, or not measured with the reason.
    """
    if size_noise is None:
        return []
    spec = _SPEC_BY_NAME[STACKING_EMPTY_APERTURE_NOISE_SIZE_EXPONENT]
    result = size_noise.result
    if result is None:
        return [
            build_measurement(
                spec,
                None,
                context,
                subject,
                reason=size_noise.reason or "the noise against aperture size was not measured",
            )
        ]
    error = result.exponent_error if math.isfinite(result.exponent_error) else None
    return [
        build_measurement(
            spec,
            result.exponent,
            context,
            subject,
            uncertainty=error,
            sample_count=result.aperture_count,
            provenance=result.describe(),
        )
    ]


def depth_limit_measurements(
    noise: StackNoiseOutcome,
    stacked_fwhm_px: float | None,
    gaia_lookup: GaiaLookup | None,
    context: PipelineRunContext,
    subject: QualitySubject,
) -> list[QualityMeasurement]:
    """Build the point-source depth and surface-brightness limit of a stack.

    Parameters
    ----------
    noise : `StackNoiseOutcome`
        The stack's noise measurement or the reason there is none.
    stacked_fwhm_px : `float` or `None`
        The stack's star width, which sets the point-source aperture.
    gaia_lookup : `GaiaLookup` or `None`
        Gives Gaia G magnitudes near a position from the local cache.
    context : `PipelineRunContext`
        The run's shared facts.
    subject : `QualitySubject`
        The stack.

    Returns
    -------
    rows : `list` of `QualityMeasurement`
        The 5 sigma point-source depth and the 3 sigma surface-brightness
        limit, each measured (assumed when the noise exponent was replaced
        by 0.5) or not measured with the reason. A failure while working them
        out gives not-measured rows, never an exception.
    """
    try:
        limits = measure_depth_limits(noise.result, stacked_fwhm_px, gaia_lookup, noise.reason)
        pairs = (
            (STACKING_POINT_SOURCE_DEPTH_5SIGMA_MAG, limits.point_source),
            (STACKING_SURFACE_BRIGHTNESS_LIMIT_3SIGMA_10ARCSEC_MAG_PER_ARCSEC2, limits.surface_brightness),
        )
    except Exception as error:  # a by-product: no failure here may fail the stack
        logger.exception("The depth limits of a stack could not be worked out")
        failed = DepthLimit(
            None, None, None, False, f"the depth could not be worked out: {type(error).__name__}"
        )
        pairs = (
            (STACKING_POINT_SOURCE_DEPTH_5SIGMA_MAG, failed),
            (STACKING_SURFACE_BRIGHTNESS_LIMIT_3SIGMA_10ARCSEC_MAG_PER_ARCSEC2, failed),
        )
    rows = []
    for name, limit in pairs:
        if limit.value_mag is None:
            rows.append(build_measurement(_SPEC_BY_NAME[name], None, context, subject, reason=limit.note))
        else:
            rows.append(
                build_measurement(
                    _SPEC_BY_NAME[name],
                    limit.value_mag,
                    context,
                    subject,
                    uncertainty=limit.uncertainty_mag,
                    sample_count=limit.sample_count,
                    status=MeasurementStatus.ASSUMED if limit.assumed else MeasurementStatus.MEASURED,
                    reason=limit.note if limit.assumed else "",
                    provenance="" if limit.assumed else limit.note,
                )
            )
    return rows


def membership_count_measurements(
    membership: StackMembership | None,
    unavailable_reason: str,
    context: PipelineRunContext,
    stack_subject: QualitySubject,
) -> list[QualityMeasurement]:
    """Build the effective frame count and effective time of one stack.

    Parameters
    ----------
    membership : `StackMembership` or `None`
        The stack's members, or `None` when they could not be worked out.
    unavailable_reason : `str`
        Why there is no membership.
    context : `PipelineRunContext`
        The run's shared facts.
    stack_subject : `QualitySubject`
        The stack. A subset stack's subject works as well as a library
        stack's.

    Returns
    -------
    measurements : `list` of `QualityMeasurement`
        The effective frame count, the effective time, then the effective
        time for read noise. A stack with no members, or with weights that
        are unknown, gets not-measured records
        with the reason. A member list that may include frames Siril's
        filters dropped makes the records ``assumed``.
    """
    effective_count_spec = _SPEC_BY_NAME[STACKING_EFFECTIVE_FRAME_COUNT]
    effective_time_spec = _SPEC_BY_NAME[STACKING_EFFECTIVE_TIME_S]
    read_noise_time_spec = _SPEC_BY_NAME[STACKING_EFFECTIVE_TIME_READ_NOISE_S]
    if membership is None or not membership.members:
        reason = unavailable_reason or "the stack has no member frames"
        return [
            build_measurement(spec, None, context, stack_subject, reason=reason)
            for spec in (effective_count_spec, effective_time_spec, read_noise_time_spec)
        ]
    weights = normalized_weights(membership)
    exposures = [
        float(member.frame.exposure_s) if member.frame.exposure_s else None for member in membership.members
    ]
    count = effective_frame_count(weights)
    seconds = effective_exposure_seconds(weights, exposures)
    read_noise_seconds = effective_read_noise_time_seconds(weights, exposures)
    unknown_reason = membership.weights_reason or "the frames' weights are unknown"
    status = MeasurementStatus.ASSUMED if membership.membership_reason else MeasurementStatus.MEASURED
    return [
        build_measurement(
            spec,
            value,
            context,
            stack_subject,
            reason=unknown_reason if value is None else membership.membership_reason,
            sample_count=len(membership.members),
            status=status,
        )
        for spec, value in (
            (effective_count_spec, count),
            (effective_time_spec, seconds),
            (read_noise_time_spec, read_noise_seconds),
        )
    ]


def frame_weight_measurements(
    membership: StackMembership | None,
    unavailable_reason: str,
    context: PipelineRunContext,
    subject_for_frame: Callable[[Any], QualitySubject] | None = None,
) -> list[QualityMeasurement]:
    """Build one weight row for each member frame of a stack.

    Parameters
    ----------
    membership : `StackMembership` or `None`
        The stack's members, or `None` when they could not be worked out.
    unavailable_reason : `str`
        Why there is no membership (not used when there are members; the
        count rows say it when there are none).
    context : `PipelineRunContext`
        The run's shared facts.
    subject_for_frame : `Callable`, optional
        Names the subject of a member's weight row from the member's frame
        record. Left out, it is the frame's own subject (`frame_subject`),
        which a library stack uses so that its weights join the frame's other
        rows. A subset stack passes its own naming, so that its weights never
        replace the library stack's as the newest row of the same frame.

    Returns
    -------
    measurements : `list` of `QualityMeasurement`
        A weight for each member frame, in member order; empty when there are
        no members. A weight that is unknown is a not-measured record that
        still records the membership; a member list that may include frames
        Siril's filters dropped makes every row ``assumed``.
    """
    if membership is None or not membership.members:
        return []
    weights = normalized_weights(membership)
    unknown_reason = membership.weights_reason or "the frames' weights are unknown"
    uncertain = bool(membership.membership_reason)
    status = MeasurementStatus.ASSUMED if uncertain else MeasurementStatus.MEASURED
    rows = []
    weight_spec = _SPEC_BY_NAME[STACKING_FRAME_WEIGHT]
    for member, weight in zip(membership.members, weights, strict=True):
        frame = member.frame
        if subject_for_frame is None:
            subject = frame_subject(frame.path, context.target_id, frame.timestamp)
        else:
            subject = subject_for_frame(frame)
        if weight is None:
            reason = unknown_reason
            if uncertain:
                reason += "; " + membership.membership_reason
            rows.append(build_measurement(weight_spec, None, context, subject, reason=reason))
        else:
            rows.append(
                build_measurement(
                    weight_spec,
                    weight,
                    context,
                    subject,
                    reason=membership.membership_reason,
                    status=status,
                )
            )
    return rows


def _membership_measurements(
    membership: StackMembership | None,
    unavailable_reason: str,
    context: PipelineRunContext,
    stack_subject: QualitySubject,
) -> list[QualityMeasurement]:
    """Build the effective counts and one weight row per member frame.

    Parameters
    ----------
    membership : `StackMembership` or `None`
        The stack's members, or `None` when they could not be worked out.
    unavailable_reason : `str`
        Why there is no membership.
    context : `PipelineRunContext`
        The run's shared facts.
    stack_subject : `QualitySubject`
        The stack.

    Returns
    -------
    measurements : `list` of `QualityMeasurement`
        The effective frame count and time on the stack, and a weight for each
        member frame (see `frame_weight_measurements`).
    """
    count_rows = membership_count_measurements(membership, unavailable_reason, context, stack_subject)
    return [*count_rows, *frame_weight_measurements(membership, unavailable_reason, context)]


def group_summary_measurements(
    group: ExposureGroupSummary, context: PipelineRunContext, group_subject: QualitySubject
) -> list[QualityMeasurement]:
    """Build the summary rows of one exposure group.

    Parameters
    ----------
    group : `ExposureGroupSummary`
        The group, from the stack's summary.
    context : `PipelineRunContext`
        The run's shared facts.
    group_subject : `QualitySubject`
        The group's stack (see `exposure_group_subject`).

    Returns
    -------
    measurements : `list` of `QualityMeasurement`
        The group's exposure and frame counts, its brightness gain and the
        gain applied, and how far it was moved to line up. A number the
        group does not have is not measured, with a reason.
    """
    rows = [
        _value_measurement(metric_name, getattr(group, field_name), reason, context, group_subject)
        for field_name, (metric_name, reason) in _GROUP_FIELDS.items()
    ]
    shift = group.alignment_shift_pixels
    rows.append(
        _value_measurement(
            STACKING_GROUP_ALIGNMENT_SHIFT_PX,
            None if not shift else math.hypot(*shift),
            "this is the reference group, or the group could not be lined up",
            context,
            group_subject,
        )
    )
    return rows


def stacking_measurements(
    summary: StackQualitySummary,
    context: PipelineRunContext,
    stack_file_name: str,
    noise: StackNoiseOutcome,
    membership: StackMembership | None,
    membership_reason: str = "",
    science: StackScience | None = None,
    gaia_lookup: GaiaLookup | None = None,
) -> list[QualityMeasurement]:
    """Build every measurement the stacking stage declares for one stack.

    Parameters
    ----------
    summary : `StackQualitySummary`
        The finished summary, with its metrics, input quality and gates.
    context : `PipelineRunContext`
        The run's shared facts.
    stack_file_name : `str`
        The stack's file name (not a mount path).
    noise : `StackNoiseOutcome`
        The empty-aperture noise or the reason there is none.
    membership : `StackMembership` or `None`
        The stack's members and weights, or `None` when they could not be
        worked out.
    membership_reason : `str`, optional
        Why there is no membership.
    science : `StackScience`, optional
        The expected noise, the master flat's noise, the stack's sky level and
        the exposure groups' star peaks (see `record_science.py`). Left out,
        those values are stored as not measured.
    gaia_lookup : `GaiaLookup`, optional
        Gives the Gaia G magnitudes of stars near a position from the local
        cache, for the stack's zero point. Left out, the two depth rows are
        not measured.

    Returns
    -------
    measurements : `list` of `QualityMeasurement`
        One record for each stack-level metric, each exposure group's values,
        one record for each gate the summary holds, the expected noise, the
        flat's noise, the star peaks and the weights. A number the summary
        does not have is ``not_measured`` with a reason.
    """
    stack_subject = context.stack_subject(stack_file_name)
    metrics = summary.stacking_metrics
    measurements: list[QualityMeasurement] = []
    for field_name, (metric_name, reason) in _METRICS_FIELDS.items():
        value = getattr(metrics, field_name)
        if field_name == "negative_pixel_max_pct" and value is not None:
            value = value / 100.0
        measurements.append(_value_measurement(metric_name, value, reason, context, stack_subject))

    for index, group in enumerate(metrics.exposure_groups):
        group_subject = exposure_group_subject(context, stack_file_name, group, index)
        measurements.extend(group_summary_measurements(group, context, group_subject))

    for gate in summary.gates:
        metric_name = GATE_METRIC_BY_NAME.get(gate.name)
        if metric_name is None:
            logger.warning("The stacking gate %r has no declared metric, so it was not stored.", gate.name)
            continue
        limit_source = GATE_LIMIT_SOURCES[gate.name]
        measurements.append(
            gate_measurement(
                gate_for_measurement(gate),
                _SPEC_BY_NAME[metric_name],
                context,
                stack_subject,
                limit_tier=limit_source.tier,
                register_entry=limit_source.register_entry,
            )
        )

    measurements.extend(stacking_notice_measurements(summary, context, stack_file_name))
    measurements.extend(noise_measurements(noise, context, stack_subject))
    measurements.extend(
        depth_limit_measurements(noise, metrics.stacked_fwhm_px, gaia_lookup, context, stack_subject)
    )
    group_subjects = [
        exposure_group_subject(context, stack_file_name, group, index)
        for index, group in enumerate(metrics.exposure_groups)
    ]
    measurements.extend(
        science_measurements(science, context, stack_subject, metrics.exposure_groups, group_subjects)
    )
    measurements.extend(_membership_measurements(membership, membership_reason, context, stack_subject))
    return measurements


class FrameGeometryRows(NamedTuple):
    """The geometry rows of a stack, in the two groups that are stored apart.

    Attributes
    ----------
    rotation : `list` of `QualityMeasurement`
        The rotation of each frame about the registration reference.
    pointing : `list` of `QualityMeasurement`
        The eight step and drift rows of the stack.
    """

    rotation: list[QualityMeasurement]
    pointing: list[QualityMeasurement]


def frame_geometry_measurements(
    summary: StackQualitySummary,
    context: PipelineRunContext,
    target_frames: Sequence[Any],
    diagnostics: dict[str, Any],
    stack_path: str,
) -> FrameGeometryRows:
    """Build the geometry rows of a stack (rotation and pointing).

    Siril's registration is read once into a `RegistrationRecord`, and both
    groups of rows are built from it. A failure while building one group is
    logged and leaves that group empty, so it cannot take the other with it.

    Parameters
    ----------
    summary : `StackQualitySummary`
        The finished summary (it says whether the stack is spectral).
    context : `PipelineRunContext`
        The run's shared facts.
    target_frames : `Sequence`
        The frames given to the stacking program.
    diagnostics : `dict`
        What the stacking run reported (Siril's registration results).
    stack_path : `str`
        The finished stack, whose header gives the image parity.

    Returns
    -------
    rows : `FrameGeometryRows`
        The rotation of each frame about the registration reference, and the
        eight step and drift rows of the stack. A stack that joins several
        exposure groups has no one registration, and its rows say so.
    """
    group_count = len(diagnostics.get("exposure_groups") or [])
    missing_reason = MULTI_GROUP_REASON if group_count > 1 else UNMATCHED_REASON
    record = None
    if group_count <= 1:
        reference = registration_reference_from_diagnostics(diagnostics)
        record = build_registration_record(
            diagnostics,
            (0, 0),
            None if reference is None else reference[0],
            is_spectral=summary.stacking_metrics.is_spectral,
        )
    rotation: list[QualityMeasurement] = []
    pointing: list[QualityMeasurement] = []
    try:
        rotation = field_rotation_measurements(
            target_frames,
            record,
            context,
            is_spectral=summary.stacking_metrics.is_spectral,
            stack_path=stack_path,
            missing_reason=missing_reason,
        )
    except Exception:  # a by-product of the stack: the pointing rows still go in
        logger.exception("The frame rotation rows of the stack %s could not be built", stack_path)
    try:
        pointing = pointing_measurements(
            target_frames, record, context, os.path.basename(stack_path), missing_reason=missing_reason
        )
    except Exception:  # a by-product of the stack: the rotation rows still go in
        logger.exception("The pointing rows of the stack %s could not be built", stack_path)
    return FrameGeometryRows(rotation, pointing)


def measure_noise_safely(
    stack_path: str,
    reference_frame_path: str | None,
    is_spectral: bool,
    crop_offset: tuple[int, int] = (0, 0),
    apertures_path: str | None = None,
    *,
    may_choose_apertures: bool = True,
    depth: StackDepth | None = None,
    covered_mask: np.ndarray | None = None,
    member_frame_paths: Sequence[str] = (),
    drivers: Drivers | None = None,
) -> StackNoiseOutcome:
    """Measure the stack's empty-aperture noise, never raising.

    Parameters
    ----------
    stack_path : `str`
        The finished stack.
    reference_frame_path : `str` or `None`
        The registration reference frame, for a stack with no solution.
    is_spectral : `bool`
        Whether the stack is spectral. A spectral stack has no point sources to
        set a flux scale from, so its noise is not measured.
    crop_offset : `tuple` [`int`, `int`], optional
        The (columns, rows) trimmed from the stack's left and top edges.
    apertures_path : `str`, optional
        The target's stored apertures. Left out, they are the file beside the
        stack. A subset stack is kept in a folder of its own, so its caller
        passes the file beside the target's library stack, which makes the
        subset's noise comparable with the library stack's.
    may_choose_apertures : `bool`, optional
        False for a subset stack, which never chooses or replaces apertures
        (see `stack_noise.measure_stack_noise`).
    depth : `StackDepth`, optional
        The stack's frame counts, for the rule that keeps the apertures
        matched to the stack's depth.
    covered_mask : `numpy.ndarray`, optional
        For a group stack, `True` where every exposure group has data (see
        `stack_noise.measure_stack_noise`).
    member_frame_paths : `Sequence` of `str`, optional
        For a group stack with no named reference frame, frames of the group it
        was lined up with, which give the coordinate solution instead (see
        `stack_noise.measure_stack_noise`).
    drivers : `Drivers`, optional
        The outside services the caller chose, for any plate solve of the
        stack. Any left out is the built-in one.

    Returns
    -------
    outcome : `StackNoiseOutcome`
        The measurement, or the reason there is none. Any failure while
        reading or measuring is logged and returned as a reason.
    """
    if is_spectral:
        return StackNoiseOutcome(None, "a spectral stack has no point sources to set a flux scale from")
    if apertures_path is None:
        apertures_path = os.path.join(os.path.dirname(stack_path), APERTURE_FILE_NAME)
    started = time.monotonic()
    try:
        outcome = measure_stack_noise(
            stack_path,
            reference_frame_path,
            apertures_path,
            crop_offset,
            may_choose_apertures=may_choose_apertures,
            depth=depth,
            covered_mask=covered_mask,
            member_frame_paths=member_frame_paths,
            drivers=drivers,
        )
    except Exception as error:  # the noise is a by-product: no failure here may fail the stack
        logger.exception("The noise of the stack %s could not be measured", stack_path)
        return StackNoiseOutcome(None, f"the noise measurement failed: {type(error).__name__}")
    logger.info(
        "Measured the noise of %s in %.1f s%s.",
        os.path.basename(stack_path),
        time.monotonic() - started,
        "" if outcome.result is not None else f" (no result: {outcome.reason or NO_WCS_REASON})",
    )
    return outcome


def _cached_gaia_lookup_for(config: object) -> GaiaLookup | None:
    """Make the local-cache Gaia lookup for the depth rows, never raising.

    Parameters
    ----------
    config : `AppConfiguration` or `None`
        The application settings; the process-wide ones when `None`.

    Returns
    -------
    lookup : `GaiaLookup` or `None`
        The lookup, or `None` when the settings cannot be read (the depth rows
        are then not measured).
    """
    try:
        if config is None:
            from astrometricslib.foundation.config import get_configuration

            config = get_configuration()
        return cached_gaia_lookup(config)
    except Exception:  # a by-product: no failure here may fail the stack
        logger.exception("The Gaia cache for the depth rows could not be set up")
        return None


def stack_depth_of(membership: StackMembership | None) -> StackDepth | None:
    """Give a stack's frame counts from its members.

    Parameters
    ----------
    membership : `StackMembership` or `None`
        The stack's members, or `None` when they could not be worked out.

    Returns
    -------
    depth : `StackDepth` or `None`
        The number of member frames and the effective frame count; `None`
        when the members or their weights are unknown.
    """
    if membership is None or not membership.members:
        return None
    try:
        count = effective_frame_count(normalized_weights(membership))
    except Exception:  # a by-product: unknown depth only stops a set from being replaced
        logger.exception("The effective frame count of a stack could not be worked out")
        return None
    if count is None:
        return None
    return StackDepth(frame_count=len(membership.members), effective_frame_count=float(count))


def record_stacking_quality(
    summary: StackQualitySummary,
    context: PipelineRunContext,
    stack_path: str,
    target_frames: Sequence[Any],
    diagnostics: dict[str, Any],
    stack_weight: str | None,
    crop_offset: tuple[int, int] = (0, 0),
    *,
    config: object = None,
    drivers: Drivers | None = None,
) -> int:
    """Measure the stack's noise and members, then store every measurement.

    A failure at any point is logged and never fails the stack.

    Parameters
    ----------
    summary : `StackQualitySummary`
        The finished summary.
    context : `PipelineRunContext`
        The run's shared facts.
    stack_path : `str`
        The finished stack's path. Only its file name goes into a subject.
    target_frames : `Sequence`
        The frames given to the stacking program.
    diagnostics : `dict`
        What the stacking run reported.
    stack_weight : `str` or `None`
        The Siril weighting mode the stack used.
    crop_offset : `tuple` [`int`, `int`], optional
        The (columns, rows) trimmed from the stack's left and top edges.
    config : `AppConfiguration`, optional
        Where the quality store lives. The process-wide one if omitted.
    drivers : `Drivers`, optional
        The outside services the caller chose, for any plate solve of the
        stack. Any left out is the built-in one.

    Returns
    -------
    new_count : `int`
        How many rows were new; 0 when anything failed.
    """
    try:
        membership = None
        membership_reason = ""
        try:
            membership = determine_stack_members(target_frames, diagnostics, stack_weight)
        except Exception as error:  # a by-product again
            logger.exception("The member frames of the stack %s could not be worked out", stack_path)
            membership_reason = f"the member frames could not be worked out: {type(error).__name__}"
        # The members are worked out first: their effective frame count says
        # how deep this stack is, which decides whether the stored apertures
        # are kept or replaced (see
        # `empty_apertures.REPLACEMENT_DEPTH_FACTOR`).
        noise = measure_noise_safely(
            stack_path,
            summary.stacking_metrics.registration_reference_frame,
            summary.stacking_metrics.is_spectral,
            crop_offset,
            depth=stack_depth_of(membership),
            covered_mask=diagnostics.get("covered_in_every_group"),
            member_frame_paths=reference_group_frame_paths(diagnostics),
            drivers=drivers,
        )
        if noise.result is not None:
            # The library stack's sums, kept for the leave-one-night-out
            # comparison (see `paired_noise_difference`).
            save_noise_sums(stack_path, noise.result)
        else:
            # A failed measurement must not leave the sums of an older stack
            # of this name for a later comparison to read.
            discard_noise_sums(stack_path)
        science = compute_stack_science(
            stack_path,
            summary.stacking_metrics.flat_noise_fraction,
            summary.stacking_metrics.flat_smoothing_sigma_px,
            membership,
            membership_reason,
            context.target_id,
            diagnostics,
            config,
            noise=noise,
            is_spectral=summary.stacking_metrics.is_spectral,
        )
        measurements = stacking_measurements(
            summary,
            context,
            os.path.basename(stack_path),
            noise,
            membership,
            membership_reason,
            science,
            gaia_lookup=_cached_gaia_lookup_for(config),
        )
        new_count = record_run_measurements(measurements, config=config)
    except Exception:  # quality rows must never stop a stack
        logger.exception("The quality measurements of the stack %s were not stored", stack_path)
        return 0
    # The frames' rotation rows and the stack's pointing rows each go in their
    # own call, after the stack rows, so a failure while building or storing
    # one group cannot undo the rows above or the other group.
    try:
        geometry = frame_geometry_measurements(summary, context, target_frames, diagnostics, stack_path)
    except Exception:  # a by-product of the stack: no failure here may fail it
        logger.exception("The frame geometry rows of the stack %s were not built", stack_path)
        geometry = None
    if geometry is not None:
        for name, rows in (("rotation", geometry.rotation), ("pointing", geometry.pointing)):
            try:
                new_count += record_run_measurements(rows, config=config)
            except Exception:  # a by-product of the stack: no failure here may fail it
                logger.exception("The frame %s rows of the stack %s were not stored", name, stack_path)
    # The calibration files the run applied, for the forecast's check that two
    # stacks were calibrated alike. Its own call, so a failure keeps the rows.
    record_calibration_identities(context, stack_path, target_frames, diagnostics, config=config)
    # The flat-to-light match reads raw frames, so it too goes in its own call.
    # It samples only the frames that went into the stack.
    try:
        match_rows = flat_match_rows(
            os.path.basename(stack_path),
            context,
            diagnostics.get(FLAT_FRAME_PATHS_KEY),
            target_frames,
            is_spectral=summary.stacking_metrics.is_spectral,
            bias_paths=diagnostics.get(BIAS_FRAME_PATHS_KEY),
            member_paths=None
            if membership is None
            else [str(member.frame.path) for member in membership.members],
            corrupt_paths=diagnostics.get("corrupt_frames_skipped", []),
            configuration=config,
        )
        new_count += record_run_measurements(match_rows, config=config)
    except Exception:  # a by-product of the stack: no failure here may fail it
        logger.exception("The flat-to-light match rows of the stack %s were not stored", stack_path)
    return new_count
