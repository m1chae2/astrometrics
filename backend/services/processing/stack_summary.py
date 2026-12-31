"""Purpose: Describe one saved stack in a short summary for the screens.

Description: The Stack Summary panel of the Image Processing Display shows how
one stack was made: when, from how many frames, how many frames were set aside
or left out, and what happened to each exposure group. The date, the frame
count and the set-aside count come from the stack. The frames left out and the
exposure groups come from the job that made it. Nothing is measured again.
"""

import os
from typing import Any

from pydantic import Field

from astrometricslib import Stack
from astrometricslib.exceptions import NotFoundError
from astrometricslib.reports import StackSummary
from backend.services.processing.stack_groups import StackGroupRow

MAXIMUM_REASONS = 10
"""How many frames left out are named, with the reason. The panel says how
many more there are."""


class StackSummaryAnswer(StackSummary):
    """What the app reads about one stack: the summary, groups and warnings."""

    warnings: list[str] = Field(
        default_factory=list,
        description="A short name for each thing that is wrong with the stack.",
    )
    group_rows: list[StackGroupRow] = Field(
        default_factory=list, description="The exposure groups, with their calibration."
    )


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
