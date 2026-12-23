"""Purpose: The steps an imaging queue entry takes, built on the control work.

Description: `advance_session` runs one cycle of an observing session's
queue, but every step that touches hardware is handed to it as
`SessionRunnerDependencies`. `imaging_dependencies` builds those steps
for an imaging queue from the shared `ControlContext` and the functions
behind `observatory` (library code does not call the public objects):

- the safety gate reads a fresh safety assessment
  (`hardware_operations.refresh_safety_assessment`); "unknown" counts as
  unsafe;
- the delegation policy decides, per capability, whether a step is sent
  to the hardware, only recorded, or left to another program;
- the one action per entry is a slew to its target (`MOUNT_CONTROL`), and
  the wait until the mount is there. An entry whose target has no position,
  or that the mount refuses, is not photographed;
- the outcome is a capture of each exposure request
  (`imaging_capture.capture_frames`), with the observation's dithering;
- the start of an entry, each frame and the end of each cycle are handed to
  a `RunRecorder`, which stores them;
- a stop, or a command that somebody else gives the mount or the camera, ends
  the run (`ObservingRun.end_reason`).

Device fault states and meridian flips are not tracked for this queue
yet: no device counts as faulted and no flip is triggered.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING, Any, Protocol

from astrometricslib.exceptions import AstrometricsError, ConflictError, HardwareError
from wayfindinglib.drivers.request_time import keeps_request_time
from wayfindinglib.models.planning.observation import FrameType
from wayfindinglib.models.policy.delegation import ObservatoryCapability
from wayfindinglib.tasks.control_tasks import hardware_operations
from wayfindinglib.tasks.control_tasks.centering import SETTLE_SECONDS, slew_to
from wayfindinglib.tasks.control_tasks.imaging_capture import capture_frames
from wayfindinglib.tasks.execution_tasks.session_runner import ActionDisposition, SessionRunnerDependencies

if TYPE_CHECKING:
    from collections.abc import Callable

    from astrometricslib import FilterType
    from wayfindinglib.api.observatory.context import ControlContext
    from wayfindinglib.models.session.meridian_flip import MeridianFlipOutcome
    from wayfindinglib.models.session.observation_session import ObservationSession, QueuedObservation

__all__ = ["RunRecorder", "capture_entry", "filter_name", "imaging_dependencies"]

logger = logging.getLogger(__name__)


def filter_name(filter_type: FilterType) -> str | None:
    """Return the name to turn the filter wheel to, or `None` for no filter.

    Parameters
    ----------
    filter_type : `FilterType`
        The requested filter.

    Returns
    -------
    name : `str` or `None`
        The filter's name, which the wheel matches to a slot.
    """
    return None if filter_type.name == "NONE" else filter_type.value


class RunRecorder(Protocol):
    """Stores what a run does, as it does it."""

    def entry_started(self, entry: QueuedObservation) -> None:
        """Store that an entry begins."""

    def frame_taken(self, entry: QueuedObservation, request_index: int) -> None:
        """Store that an exposure request gave one more frame."""

    def checkpoint(self, session: ObservationSession) -> None:
        """Store the state at the end of a cycle."""


def capture_entry(
    context: ControlContext,
    entry: QueuedObservation,
    on_frame: Callable[[int], None] = lambda index: None,
) -> tuple[int, str]:
    """Capture every exposure request of one queue entry.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the camera, the filter wheel and the policy.
    entry : `QueuedObservation`
        The entry, with its exposure requests and dithering.
    on_frame : `~collections.abc.Callable`, optional
        Called after each frame with the place of its exposure request.

    Returns
    -------
    frames_captured, detail : `int`, `str`
        How many frames were taken, and what happened. A capture that
        fails stops the entry; the frames taken so far are kept.
    """
    frames = 0

    def count_frame(index: int) -> None:
        """Count a frame, and end the run if the mount was stopped by hand."""
        nonlocal frames
        frames += 1
        on_frame(index)
        context.observing_run.note_mount_stop(context)

    for index, request in enumerate(entry.exposure_requests):
        if reason := context.observing_run.end_reason(context):
            return frames, reason
        if request.frame_type != FrameType.LIGHT:
            logger.info("Capturing %s frames: the camera sets the frame type itself.", request.frame_type)
        try:
            result = capture_frames(
                context,
                request.exposure_s,
                count=request.count,
                filter_name=filter_name(request.filter),
                dither=entry.dither_config or False,
                delay_s=request.delay_s,
                on_frame=partial(count_frame, index),
            )
        except AstrometricsError as error:
            logger.warning("Capture for %s stopped: %s", entry.target_id, error.message)
            return frames, f"Capture stopped after {frames} frame(s): {error.message}"
        if result.stopped:
            return frames, "The camera was stopped."
    return frames, f"Captured {frames} frame(s)."


@keeps_request_time
def _go_to(context: ControlContext, target_id: str) -> None:
    """Slew to a queue entry's target and wait until the mount is there.

    The order of the first steps matters for a stop that comes at the same
    moment (see `tasks.control_tasks.observing_run`).

    Parameters
    ----------
    context : `ControlContext`
        Supplies the mount and the target catalog.
    target_id : `str`
        The library target.

    Raises
    ------
    ConflictError
        If the run was stopped.
    HardwareError
        If the mount does not arrive.

    Notes
    -----
    The slew itself raises `InvalidArgumentError` for a target with no
    position and `UnsafeMotionError` for one that is not safe to point at.
    """
    run = context.observing_run
    run.is_slewing = True
    try:
        if reason := run.end_reason(context):
            raise ConflictError(reason)
        slew_to(context, target_id)
        has_arrived = run.wait_for_arrival(context)
    finally:
        run.is_slewing = False
    if not has_arrived:
        raise HardwareError(f"The mount did not reach {target_id}.")
    run.wait(SETTLE_SECONDS, until_pause=False)


def _no_flip(entry: QueuedObservation) -> MeridianFlipOutcome:
    """Refuse a meridian flip; the imaging queue never asks for one.

    Parameters
    ----------
    entry : `QueuedObservation`
        The entry.

    Raises
    ------
    ConflictError
        Always.
    """
    raise ConflictError(f"Meridian flips are not run for the imaging queue (entry {entry.id}).")


def imaging_dependencies(context: ControlContext, recorder: RunRecorder) -> SessionRunnerDependencies:
    """Build the queue-cycle steps for an imaging queue.

    Parameters
    ----------
    context : `ControlContext`
        Supplies safety, the policy, the mount and the camera.
    recorder : `RunRecorder`
        Stores what the run does.

    Returns
    -------
    dependencies : `SessionRunnerDependencies`
        The steps `advance_session` needs.
    """

    def actions(entry: QueuedObservation) -> list[ActionDisposition]:
        """Return the one action of an entry: slew to its target.

        Returns
        -------
        actions : `list` [`ActionDisposition`]
            The slew.
        """
        recorder.entry_started(entry)
        return [
            ActionDisposition(
                ObservatoryCapability.MOUNT_CONTROL, issue=lambda: _go_to(context, entry.target_id)
            )
        ]

    def assessment() -> Any:
        """Read a fresh safety assessment.

        Returns
        -------
        assessment : `SafetyAssessment`
            The verdict.
        """
        return hardware_operations.refresh_safety_assessment(context)

    return SessionRunnerDependencies(
        delegation_policy=context.delegation_policy(),
        get_safety_assessment=assessment,
        required_device_states=lambda entry: [],
        check_meridian_crossing=lambda entry, now: False,
        perform_meridian_flip=_no_flip,
        compute_actions=actions,
        capture_outcome=lambda entry: capture_entry(
            context, entry, lambda index: recorder.frame_taken(entry, index)
        ),
        checkpoint=recorder.checkpoint,
        now=lambda: datetime.now(UTC),
        record_id_factory=lambda: str(uuid.uuid4()),
        end_reason=lambda: context.observing_run.end_reason(context),
    )
