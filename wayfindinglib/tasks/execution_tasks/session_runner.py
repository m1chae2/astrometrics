"""Purpose: Queue Advancement — The Eight-Step Execution Cycle.

Description: `advance_session` runs one queue-advancement cycle against
an `ObservationSession`, per `Wayfinding_Library_Architecture.md`
Section 5.3 and Table 4: safety gate, entry selection, readiness check,
meridian check, disposition, outcome capture, status transition,
checkpoint. The readiness check comes after entry selection because a
device's *relevance* is scoped to the entry that needs it, so the check
covers exactly the devices that entry requires.

**Disposition, not mode**: for each computed action,
`dispose_action` asks the `DelegationPolicy` for that action's
capability state. `AUTHORITATIVE` issues; `SHADOWED` hands the same
computed intent to `divergence_recording` and issues nothing;
`DELEGATED` computes and issues nothing for that capability. The same
computed intent feeds all three paths, so what a shadowed capability
records is exactly the action an authoritative one would issue.

Every hardware-facing and domain-specific operation -- reading safety
state, checking device readiness, detecting a meridian crossing,
running a flip, computing/issuing/observing an action, capturing
outcomes, checkpointing -- is injected via `SessionRunnerDependencies`,
so this module carries no hardware import and no capture-orchestration
logic of its own; it is the state machine that Table 4 of
`Wayfinding_Library_Architecture.md` specifies, not the astronomy or
hardware behind each step.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from astrometricslib.exceptions import AstrometricsError
from wayfindinglib.models.policy.delegation import DelegationPolicy, DelegationState, ObservatoryCapability
from wayfindinglib.models.policy.device_state import DeviceState, DeviceSummaryState
from wayfindinglib.models.policy.safety import SafetyAssessment, SafetyVerdict
from wayfindinglib.models.session.divergence import DivergenceRecord
from wayfindinglib.models.session.meridian_flip import MeridianFlipOutcome
from wayfindinglib.models.session.observation_session import (
    ObservationSession,
    QueuedObservation,
    QueueEntryStatus,
    SessionStatus,
)
from wayfindinglib.tasks.execution_tasks.divergence_recording import (
    UNCOMPARABLE_CAPABILITIES,
    record_divergence,
)

logger = logging.getLogger(__name__)

_TERMINAL_ENTRY_STATUSES = (QueueEntryStatus.COMPLETED, QueueEntryStatus.FAILED, QueueEntryStatus.SKIPPED)


@dataclass
class ActionDisposition:
    """One computed action awaiting disposition by the delegation policy.

    `compute_intent`/`observe` are only exercised when the capability
    is both `SHADOWED` and comparable (has an independently computed
    counterpart, per `divergence_recording`'s `UNCOMPARABLE_CAPABILITIES`);
    `issue` is only called when `AUTHORITATIVE`.
    """

    capability: ObservatoryCapability
    issue: Callable[[], None]
    compute_intent: Callable[[], float] | None = None
    observe: Callable[[], float] | None = None
    comparison_input_id: str = ""
    tolerance: float = 0.0
    divergence_unit: str = ""


def dispose_action(
    disposition: ActionDisposition,
    delegation_policy: DelegationPolicy,
    observation_session_id: str,
    queued_observation_package_id: str,
    record_id: str,
) -> DivergenceRecord | None:
    """Dispose one computed action per its capability's delegation state.

    Returns
    -------
    record : `DivergenceRecord` or `None`
        A divergence record when the capability is `SHADOWED` and
        comparable; `None` for `AUTHORITATIVE` (issued, not recorded),
        `DELEGATED` (neither issued nor recorded), and `SHADOWED`
        capabilities with no comparable counterpart.
    """
    state = delegation_policy.state_for(disposition.capability)

    if state == DelegationState.AUTHORITATIVE:
        disposition.issue()
        return None

    if state == DelegationState.SHADOWED:
        is_comparable = disposition.capability not in UNCOMPARABLE_CAPABILITIES
        if not is_comparable or disposition.compute_intent is None or disposition.observe is None:
            return None
        intended_value = disposition.compute_intent()
        observed_value = disposition.observe()
        return record_divergence(
            record_id,
            observation_session_id,
            queued_observation_package_id,
            disposition.capability,
            disposition.comparison_input_id,
            intended_value,
            observed_value,
            disposition.tolerance,
            disposition.divergence_unit,
        )

    return None  # DELEGATED: compute and issue nothing for this capability.


@dataclass
class SessionRunnerDependencies:
    """Every hardware-facing and domain-specific operation this cycle needs.

    Injected so the state machine itself stays free of hardware and
    capture-orchestration logic.
    """

    delegation_policy: DelegationPolicy
    get_safety_assessment: Callable[[], SafetyAssessment]
    required_device_states: Callable[[QueuedObservation], list[DeviceState]]
    check_meridian_crossing: Callable[[QueuedObservation, datetime], bool]
    perform_meridian_flip: Callable[[QueuedObservation], MeridianFlipOutcome]
    compute_actions: Callable[[QueuedObservation], list[ActionDisposition]]
    capture_outcome: Callable[[QueuedObservation], tuple[int, str]]
    checkpoint: Callable[[ObservationSession], None]
    now: Callable[[], datetime]
    record_id_factory: Callable[[], str] = lambda: ""
    end_reason: Callable[[], str] = lambda: ""
    """Says why the run must take nothing more. Empty while it may go on."""


def _end_run(
    session: ObservationSession,
    deps: SessionRunnerDependencies,
    reason: str,
    entry: QueuedObservation | None = None,
) -> ObservationSession:
    """Mark a session as stopped, with the entry it was working on.

    Parameters
    ----------
    session : `ObservationSession`
        The session. Changed in place.
    deps : `SessionRunnerDependencies`
        Supplies the clock and the checkpoint.
    reason : `str`
        Why, as a sentence.
    entry : `QueuedObservation`, optional
        The entry that was cut short.

    Returns
    -------
    session : `ObservationSession`
        The same session.
    """
    if entry is not None:
        entry.status = QueueEntryStatus.FAILED
        entry.status_detail = reason
        entry.actual_end_time = deps.now()
    session.status = SessionStatus.ABORTED
    session.status_detail = reason
    deps.checkpoint(session)
    return session


def advance_session(session: ObservationSession, deps: SessionRunnerDependencies) -> ObservationSession:
    """Run one queue-advancement cycle on `session`, in place.

    The cycle follows Table 4 of `Wayfinding_Library_Architecture.md`.

    Parameters
    ----------
    session : `ObservationSession`
        The session to advance. Mutated and returned.
    deps : `SessionRunnerDependencies`
        Every injected operation the cycle needs.

    Returns
    -------
    session : `ObservationSession`
        The same session, advanced by at most one entry and always
        checkpointed before returning.
    """
    if reason := deps.end_reason():
        return _end_run(session, deps, reason)

    safety = deps.get_safety_assessment()
    if not safety.permits_observing():
        if session.status in (SessionStatus.RUNNING, SessionStatus.PLANNED):
            session.status = SessionStatus.SUSPENDED
            session.status_detail = (
                "The app cannot tell whether the weather is safe, so it takes no pictures."
                if safety.verdict == SafetyVerdict.UNKNOWN
                else "The weather is not safe for observing."
            )
        deps.checkpoint(session)
        return session

    if session.status in (SessionStatus.PLANNED, SessionStatus.SUSPENDED):
        session.status = SessionStatus.RUNNING
        session.status_detail = ""

    now = deps.now()
    entry = next(
        (
            candidate
            for candidate in session.queue
            if candidate.status == QueueEntryStatus.PENDING
            and candidate.computed_start_time is not None
            and candidate.computed_start_time <= now
        ),
        None,
    )
    if entry is None:
        deps.checkpoint(session)
        return session

    required_states = deps.required_device_states(entry)
    if any(state.summary_state == DeviceSummaryState.FAULT for state in required_states):
        entry.status_detail = "A device required by this entry is in the FAULT state"
        deps.checkpoint(session)
        return session

    entry.status = QueueEntryStatus.RUNNING
    entry.actual_start_time = now

    if deps.check_meridian_crossing(entry, now):
        flip_outcome = deps.perform_meridian_flip(entry)
        session.meridian_flips.append(flip_outcome)
        if not flip_outcome.resumed:
            entry.status = QueueEntryStatus.FAILED
            entry.status_detail = flip_outcome.failure_detail or "Meridian flip did not resume"
            entry.actual_end_time = deps.now()
            deps.checkpoint(session)
            return session

    for disposition in deps.compute_actions(entry):
        try:
            record = dispose_action(
                disposition, deps.delegation_policy, session.id, entry.id, deps.record_id_factory()
            )
        except AstrometricsError as refusal:
            if reason := deps.end_reason():
                return _end_run(session, deps, reason, entry)
            # The telescope does not point at the target, so there is nothing
            # to photograph. The reason stays on the entry, and the queue goes
            # on with the next.
            logger.warning("Entry %s (%s) not started: %s", entry.id, entry.target_id, refusal.message)
            entry.status = QueueEntryStatus.FAILED
            entry.status_detail = refusal.message
            entry.actual_end_time = deps.now()
            deps.checkpoint(session)
            return session
        if record is not None:
            session.divergence_records.append(record)

    frames_captured, status_detail = deps.capture_outcome(entry)
    entry.frames_captured = frames_captured
    entry.status_detail = status_detail
    entry.actual_end_time = deps.now()
    asked = sum(request.count for request in entry.exposure_requests)
    # A capture that broke off is not a completed entry.
    entry.status = QueueEntryStatus.COMPLETED if frames_captured >= asked else QueueEntryStatus.FAILED
    if entry.status == QueueEntryStatus.FAILED and (reason := deps.end_reason()):
        return _end_run(session, deps, reason, entry)

    if session.queue and all(candidate.status in _TERMINAL_ENTRY_STATUSES for candidate in session.queue):
        session.status = SessionStatus.COMPLETED
        session.closed_at = deps.now()

    deps.checkpoint(session)
    return session
