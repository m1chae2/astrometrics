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
- the one action per entry is a slew to its target (`MOUNT_CONTROL`);
  a target without coordinates yet is captured where the mount points;
- the outcome is a capture of each exposure request
  (`imaging_capture.capture_frames`), with the observation's dithering;
- the start of an entry, the frames of each exposure request and the end
  of each cycle are handed to a `RunRecorder`, which stores them.

Device fault states and meridian flips are not tracked for this queue
yet: no device counts as faulted and no flip is triggered.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol

from astrometricslib.exceptions import AstrometricsError, ConflictError, InvalidArgumentError, NotFoundError
from wayfindinglib.models.planning.observation import FrameType
from wayfindinglib.models.policy.delegation import ObservatoryCapability
from wayfindinglib.tasks.control_tasks import hardware_operations
from wayfindinglib.tasks.control_tasks.centering import slew_to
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

    def frames_taken(self, entry: QueuedObservation, request_index: int, count: int) -> None:
        """Store the frames that one exposure request gave."""

    def checkpoint(self, session: ObservationSession) -> None:
        """Store the state at the end of a cycle."""


def capture_entry(
    context: ControlContext,
    entry: QueuedObservation,
    on_frames: Callable[[int, int], None] = lambda index, count: None,
) -> tuple[int, str]:
    """Capture every exposure request of one queue entry.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the camera, the filter wheel and the policy.
    entry : `QueuedObservation`
        The entry, with its exposure requests and dithering.
    on_frames : `~collections.abc.Callable`, optional
        Told the place of each exposure request and the frames it gave.

    Returns
    -------
    frames_captured, detail : `int`, `str`
        How many frames were taken, and what happened. A capture that
        fails stops the entry; the frames taken so far are kept.
    """
    frames = 0
    stopped = False
    for index, request in enumerate(entry.exposure_requests):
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
            )
        except AstrometricsError as error:
            logger.warning("Capture for %s stopped: %s", entry.target_id, error.message)
            return frames, f"Capture stopped after {frames} frame(s): {error.message}"
        frames += result.frames_captured
        stopped = stopped or result.stopped
        on_frames(index, result.frames_captured)
    if stopped:
        return frames, "The camera was stopped."
    return frames, f"Captured {frames} frame(s)."


def _slew_to(context: ControlContext, target_id: str) -> None:
    """Slew to a queue entry's target, if it has coordinates yet.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the mount and the target catalog.
    target_id : `str`
        The library target.
    """
    try:
        slew_to(context, target_id)
    except (InvalidArgumentError, NotFoundError) as error:
        logger.warning("Not slewing to %s: %s", target_id, error.message)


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
                ObservatoryCapability.MOUNT_CONTROL, issue=lambda: _slew_to(context, entry.target_id)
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
            context, entry, lambda index, count: recorder.frames_taken(entry, index, count)
        ),
        checkpoint=recorder.checkpoint,
        now=lambda: datetime.now(UTC),
        record_id_factory=lambda: str(uuid.uuid4()),
    )
