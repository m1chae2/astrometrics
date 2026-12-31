"""Purpose: Describe one saved stack in a short summary for the screens.

Description: The Stack Summary panel of the Image Processing Display shows how
one stack was made: when, from how many frames, how many frames were set aside
or left out, and what happened to each exposure group. The date, the frame
count and the set-aside count come from the stack. The frames left out and the
exposure groups come from the job that made it. The exposure of each frame
comes from the frames themselves, because a group that took frames of another
length in records their mean. Nothing is measured again.
"""

import os
from collections import Counter
from collections.abc import Iterable
from typing import Any

from pydantic import BaseModel, Field

from astrometricslib import Stack
from astrometricslib.exceptions import NotFoundError
from astrometricslib.reports import StackSummary
from backend.services.processing.stack_groups import StackGroupRow

MAXIMUM_REASONS = 10
"""How many frames left out are named, with the reason. The panel says how
many more there are."""


class FrameExposure(BaseModel):
    """How many frames of a stack have one exposure length."""

    exposure_s: float = Field(description="The exposure of one frame, in seconds.")
    frames: int = Field(description="How many of the stack's frames have it.")


class StackSummaryAnswer(StackSummary):
    """What the app reads about one stack: the summary, groups and warnings."""

    warnings: list[str] = Field(
        default_factory=list,
        description="A short name for each thing that is wrong with the stack.",
    )
    group_rows: list[StackGroupRow] = Field(
        default_factory=list, description="The exposure groups, with their calibration."
    )
    frame_exposures: list[FrameExposure] = Field(
        default_factory=list,
        description="The stack's frames by exposure, the longest first. Empty when they are not known.",
    )


def _by_exposure(lengths: Iterable[tuple[float, int]]) -> list[FrameExposure]:
    """Add up frames of one exposure length.

    Parameters
    ----------
    lengths : `Iterable` [`tuple` [`float`, `int`]]
        Each exposure in seconds with a number of frames.

    Returns
    -------
    rows : `list` [`FrameExposure`]
        One for each exposure, the longest first. Six figures tell exposures
        apart, so a rounding error makes no second row.
    """
    counts: Counter[float] = Counter()
    for seconds, frames in lengths:
        counts[float(f"{seconds:.6g}")] += frames
    return [FrameExposure(exposure_s=seconds, frames=counts[seconds]) for seconds in sorted(counts)[::-1]]


def frame_exposures(
    pictures: list[Any],
    target_frames: list[Any],
    exposure_groups: list[dict[str, Any]],
    frames_stacked: int,
) -> list[FrameExposure]:
    """Count a stack's frames by the exposure of one frame.

    The stack's pictures give it. When they are not known, the groups the
    stacking job kept serve, but only if each exposure is one a frame of the
    target has: a group that took frames of another length in records their
    mean, which is no frame's exposure.

    Parameters
    ----------
    pictures : `list` [`FrameRecord`]
        The stack's pictures, or an empty list when they are not known.
    target_frames : `list` [`FrameRecord`]
        Every picture of the target.
    exposure_groups : `list` [`dict`]
        The groups the stacking job kept.
    frames_stacked : `int`
        The frames in the stack.

    Returns
    -------
    rows : `list` [`FrameExposure`]
        One for each exposure, the longest first. Empty when the rows would
        not add up to the frames in the stack.
    """
    rows = _by_exposure((frame.capture.exposure_s, 1) for frame in pictures if frame.capture.exposure_s)
    if sum(row.frames for row in rows) == frames_stacked:
        return rows
    rows = _by_exposure(
        (group["exposure_s"], group["frames_stacked"])
        for group in exposure_groups
        if not group.get("left_out_reason")
    )
    real = _by_exposure((frame.capture.exposure_s, 1) for frame in target_frames if frame.capture.exposure_s)
    all_real = {row.exposure_s for row in rows} <= {row.exposure_s for row in real}
    return rows if all_real and sum(row.frames for row in rows) == frames_stacked else []


def summarize_stack(target_id: str, stack: Stack, job: Any | None, *, spectral: bool) -> StackSummary:
    """Describe one stack from its own values and its job.

    Parameters
    ----------
    target_id : `str`
        The target the stack belongs to.
    stack : `Stack`
        The stack's entry in ``target.stacks``.
    job : `JobSummary` or `None`
        The job that made the stack, or `None` when it is no longer kept.
    spectral : `bool`
        `True` when the stack is a spectrum.

    Returns
    -------
    summary : `StackSummary`
        The frames stacked, set aside and left out, and each exposure group.
        A job made before it kept the list of its frames gives none of the
        last two.

    Raises
    ------
    NotFoundError
        If nothing is known about how the stack was made.
    """
    if stack.created_at is None or stack.frames_stacked is None:
        raise NotFoundError(
            f"Target '{target_id}' has no saved stacking summary for the stack {stack.stacked_image}.",
            details={"target": target_id, "stack_path": stack.stacked_image},
        )
    kept = (job.output_metrics or {}) if job is not None else {}
    left_out = kept.get("frames_left_out") or []
    return StackSummary(
        target_id=target_id,
        kind="spectral" if spectral else "imaging",
        stack_path=stack.stacked_image,
        job_id=stack.job_id,
        made_at=stack.created_at.isoformat(),
        frames_submitted=kept.get("frames_submitted"),
        frames_stacked=stack.frames_stacked,
        frames_skipped=len(left_out),
        skipped_reasons=[
            {"file": os.path.basename(frame["path"]), "reason": frame["reason"]}
            for frame in left_out[:MAXIMUM_REASONS]
        ],
        frames_set_aside_before_stacking=stack.quality.frames_set_aside,
        exposure_groups=kept.get("exposure_groups") or [],
    )
