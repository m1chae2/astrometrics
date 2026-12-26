"""Purpose: Queue Advancement — The Execution Cycle.

Description: `advance_run` runs one queue-advancement cycle against
an `ScheduleRunState`: safety gate, entry selection, disposition,
outcome capture, status transition, checkpoint.

**Disposition, not mode**: for each action, `dispose_action` asks the
`DelegationPolicy` for that action's capability state. Only
`AUTHORITATIVE` issues it; `SHADOWED` and `DELEGATED` issue nothing.

Every hardware-facing and domain-specific operation -- reading safety
state, issuing an action, capturing outcomes, checkpointing -- is
injected via `RunDependencies`, so this module carries no hardware
import and no capture-orchestration logic of its own.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from astrometricslib.exceptions import AstrometricsError
from wayfindinglib.models.policy.delegation import DelegationPolicy, DelegationState, ObservatoryCapability
from wayfindinglib.models.policy.safety import SafetyAssessment
from wayfindinglib.models.session.schedule_run_state import (
    QueuedObservation,
    QueueEntryStatus,
    RunStatus,
    ScheduleRunState,
)

logger = logging.getLogger(__name__)

_TERMINAL_ENTRY_STATUSES = (QueueEntryStatus.COMPLETED, QueueEntryStatus.FAILED, QueueEntryStatus.SKIPPED)


@dataclass
class ActionDisposition:
    """One action awaiting disposition by the delegation policy."""

    capability: ObservatoryCapability
    issue: Callable[[], None]


def dispose_action(disposition: ActionDisposition, delegation_policy: DelegationPolicy) -> None:
    """Issue one action if the app is in charge of its capability.

    Parameters
    ----------
    disposition : `ActionDisposition`
        The action and the capability it belongs to.
    delegation_policy : `DelegationPolicy`
        Says who may command each capability. Only `AUTHORITATIVE` issues.
    """
    if delegation_policy.state_for(disposition.capability) == DelegationState.AUTHORITATIVE:
        disposition.issue()


@dataclass
class RunDependencies:
    """Every hardware-facing and domain-specific operation this cycle needs.

    Injected so the state machine itself stays free of hardware and
    capture-orchestration logic.
    """

    delegation_policy: DelegationPolicy
    get_safety_assessment: Callable[[], SafetyAssessment]
    compute_actions: Callable[[QueuedObservation], list[ActionDisposition]]
    capture_outcome: Callable[[QueuedObservation], tuple[int, str]]
    checkpoint: Callable[[ScheduleRunState], None]
    now: Callable[[], datetime]
    end_reason: Callable[[], str] = lambda: ""
    """Says why the run must take nothing more. Empty while it may go on."""


def _end_run(
    state: ScheduleRunState,
    deps: RunDependencies,
    reason: str,
    entry: QueuedObservation | None = None,
) -> ScheduleRunState:
    """Mark a run as stopped, with the entry it was working on.

    Parameters
    ----------
    state : `ScheduleRunState`
        The run. Changed in place.
    deps : `RunDependencies`
        Supplies the clock and the checkpoint.
    reason : `str`
        Why, as a sentence.
    entry : `QueuedObservation`, optional
        The entry that was cut short.

    Returns
    -------
    state : `ScheduleRunState`
        The same run.
    """
    if entry is not None:
        entry.status = QueueEntryStatus.FAILED
        entry.status_detail = reason
        entry.actual_end_time = deps.now()
    state.status = RunStatus.ABORTED
    state.status_detail = reason
    deps.checkpoint(state)
    return state


def advance_run(state: ScheduleRunState, deps: RunDependencies) -> ScheduleRunState:
    """Run one queue-advancement cycle on `state`, in place.

    Parameters
    ----------
    state : `ScheduleRunState`
        The run to advance. Mutated and returned.
    deps : `RunDependencies`
        Every injected operation the cycle needs.

    Returns
    -------
    state : `ScheduleRunState`
        The same run, advanced by at most one entry and always
        checkpointed before returning.
    """
    if reason := deps.end_reason():
        return _end_run(state, deps, reason)

    safety = deps.get_safety_assessment()
    if not safety.permits_observing():
        if state.status in (RunStatus.RUNNING, RunStatus.PLANNED):
            state.status = RunStatus.SUSPENDED
            state.status_detail = "The weather is not safe for observing."
        deps.checkpoint(state)
        return state

    if state.status in (RunStatus.PLANNED, RunStatus.SUSPENDED):
        state.status = RunStatus.RUNNING
        state.status_detail = ""

    now = deps.now()
    entry = next(
        (
            candidate
            for candidate in state.queue
            if candidate.status == QueueEntryStatus.PENDING
            and candidate.computed_start_time is not None
            and candidate.computed_start_time <= now
        ),
        None,
    )
    if entry is None:
        deps.checkpoint(state)
        return state

    entry.status = QueueEntryStatus.RUNNING
    entry.actual_start_time = now

    for disposition in deps.compute_actions(entry):
        try:
            dispose_action(disposition, deps.delegation_policy)
        except AstrometricsError as refusal:
            if reason := deps.end_reason():
                return _end_run(state, deps, reason, entry)
            # The telescope does not point at the target, so there is nothing
            # to photograph. The reason stays on the entry, and the queue goes
            # on with the next.
            logger.warning("Entry %s (%s) not started: %s", entry.id, entry.target_id, refusal.message)
            entry.status = QueueEntryStatus.FAILED
            entry.status_detail = refusal.message
            entry.actual_end_time = deps.now()
            deps.checkpoint(state)
            return state

    frames_captured, status_detail = deps.capture_outcome(entry)
    entry.frames_captured = frames_captured
    entry.status_detail = status_detail
    entry.actual_end_time = deps.now()
    asked = sum(request.count for request in entry.exposure_requests)
    # A capture that broke off is not a completed entry.
    entry.status = QueueEntryStatus.COMPLETED if frames_captured >= asked else QueueEntryStatus.FAILED
    if entry.status == QueueEntryStatus.FAILED and (reason := deps.end_reason()):
        return _end_run(state, deps, reason, entry)

    if state.queue and all(candidate.status in _TERMINAL_ENTRY_STATUSES for candidate in state.queue):
        state.status = RunStatus.COMPLETED
        state.closed_at = deps.now()

    deps.checkpoint(state)
    return state
