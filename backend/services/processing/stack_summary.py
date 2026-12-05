"""Purpose: Describe one saved stack in a short summary for the screens.

Description: The Stack Summary panel of the Image Processing Display shows how
one stack was made: how many frames went in, how many were set aside, the
share of pixels rejected, the star width against what the input frames
predict, and what happened to each exposure group. Every number was saved
with the stack by the stacking stage (``stack.quality.stacking``), so nothing
is measured again. `summarize_stack` reads that saved record and builds the
library's `StackSummary` from it.
"""

from typing import Any

from astrometricslib.exceptions import NotFoundError
from astrometricslib.reports import StackSummary


def summarize_stack(target_id: str, stack: Any, *, spectral: bool) -> StackSummary:
    """Describe one stack from the stacking summary saved with it.

    Parameters
    ----------
    target_id : `str`
        The target the stack belongs to.
    stack : `StackConfigurationResult`
        The stack's entry in ``target.stacks``.
    spectral : `bool`
        `True` when the stack is a spectrum.

    Returns
    -------
    summary : `StackSummary`
        Frames stacked and set aside, the rejected share, the star width
        against what the inputs predict, the flags and each exposure group.

    Raises
    ------
    NotFoundError
        If the stack has no saved stacking summary.
    """
    quality = stack.quality.stacking
    metrics = getattr(quality, "stacking_metrics", None)
    if quality is None or metrics is None:
        raise NotFoundError(
            f"Target '{target_id}' has no saved stacking summary for the stack {stack.stacked_image}.",
            details={"target": target_id, "stack_path": stack.stacked_image},
        )
    kind = "spectral" if spectral else "imaging"
    excluded = metrics.excluded_frames
    return StackSummary(
        target_id=target_id,
        kind=kind,
        stack_path=stack.stacked_image,
        job_id=quality.provenance_activity_id,
        made_at=quality.created_at.isoformat(),
        frames_submitted=metrics.frames_submitted,
        frames_stacked=metrics.frames_stacked,
        frames_skipped=len(excluded),
        skipped_reasons=[
            {"file": frame.path.rsplit("/", 1)[-1], "reason": frame.reason} for frame in excluded[:10]
        ],
        frames_set_aside_before_stacking=metrics.frames_set_aside,
        sessions=[
            {
                "session": session.session_id,
                "frames": session.frames_contributed,
                "clipped": session.frames_clipped,
            }
            for session in quality.target_session_breakdown
        ],
        rejected_pixel_fraction=metrics.rejected_pixel_fraction,
        star_width_px={
            "stack": metrics.stacked_fwhm_px,
            "expected_from_inputs": metrics.expected_stack_fwhm_px,
            "median_of_inputs": metrics.median_input_fwhm_px,
        },
        saturated_pixel_fraction=metrics.saturated_pixel_fraction,
        zero_pixel_fraction=metrics.zero_pixel_fraction,
        exposure_groups=[
            {
                "exposure_s": group.exposure_s,
                "frames_submitted": group.frames_submitted,
                "frames_stacked": group.frames_stacked,
                "saturated": group.saturated,
                "clipped_at_zero": group.clipped_at_zero,
                "alignment_shift_pixels": group.alignment_shift_pixels,
                "gain_mid_range": group.gain_mid_range,
                "gain_bright_end_ratio": group.gain_bright_end_ratio,
                "gain_disagreement": group.gain_disagreement,
                "gain_applied": group.gain_applied,
                "gain_nonlinear": group.gain_nonlinear,
                "gain_not_judged_reason": group.gain_not_judged_reason,
                "alignment_zero_order_reason": group.alignment_zero_order_reason,
                "left_out_reason": group.left_out_reason,
            }
            for group in metrics.exposure_groups
        ],
        calibration_mismatches=len(metrics.calibration_mismatch_flags),
    )
