"""Purpose: Unit tests for advance_session and dispose_action.

Description: Verifies an entry advances through its full status
progression recording actual times/frames, an unsafe verdict suspends
the session issuing no command and a subsequent safe verdict resumes
it, a required device in FAULT blocks advancement, an unrecovered
meridian flip fails the entry without disposing actions, a SHADOWED
capability records divergence and issues zero calls, an AUTHORITATIVE
capability issues and records nothing, a DELEGATED capability does
neither, AUTHORITATIVE issues exactly what a SHADOWED run would have
recorded for the same input, and an entry with too few frames fails.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from wayfindinglib.drivers.unsafe_motion import UnsafeMotionError
from wayfindinglib.models.planning.observation import ExposureRequest
from wayfindinglib.models.policy.delegation import (
    CapabilityDelegation,
    DelegationPolicy,
    DelegationState,
    ObservatoryCapability,
)
from wayfindinglib.models.policy.device_state import DeviceRole, DeviceState, DeviceSummaryState
from wayfindinglib.models.policy.safety import SafetyAssessment, SafetyVerdict
from wayfindinglib.models.session.observation_session import (
    ObservationSession,
    QueuedObservation,
    QueueEntryStatus,
    SessionStatus,
)
from wayfindinglib.tasks.execution_tasks.session_runner import (
    ActionDisposition,
    SessionRunnerDependencies,
    advance_session,
    dispose_action,
)

_NOW = datetime(2026, 8, 5, 4, 0, 0, tzinfo=UTC)


def _safe_assessment() -> SafetyAssessment:
    return SafetyAssessment(verdict=SafetyVerdict.SAFE)


def _unsafe_assessment() -> SafetyAssessment:
    return SafetyAssessment(verdict=SafetyVerdict.UNSAFE)


def _entry(
    entry_id: str = "entry-1",
    status: QueueEntryStatus = QueueEntryStatus.PENDING,
    computed_start_time: datetime = _NOW,
) -> QueuedObservation:
    return QueuedObservation(
        id=entry_id,
        target_id="M 81",
        computed_start_time=computed_start_time,
        status=status,
    )


def _session(entries: list[QueuedObservation] | None = None) -> ObservationSession:
    return ObservationSession(
        id="session-1",
        status=SessionStatus.RUNNING,
        queue=entries if entries is not None else [_entry()],
    )


def _policy(**capability_states: DelegationState) -> DelegationPolicy:
    return DelegationPolicy(
        id="policy-1",
        capability_delegations=[
            CapabilityDelegation(capability=capability, state=state)
            for capability, state in capability_states.items()
        ],
    )


def _deps(**overrides: Any) -> SessionRunnerDependencies:
    defaults = {
        "delegation_policy": _policy(),
        "get_safety_assessment": _safe_assessment,
        "required_device_states": lambda entry: [],
        "check_meridian_crossing": lambda entry, now: False,
        "perform_meridian_flip": lambda entry: None,
        "compute_actions": lambda entry: [],
        "capture_outcome": lambda entry: (10, ""),
        "checkpoint": lambda session: None,
        "now": lambda: _NOW,
        "record_id_factory": lambda: "div-1",
    }
    defaults.update(overrides)
    return SessionRunnerDependencies(**defaults)


def test_full_entry_progression_records_actual_times_and_frames() -> None:
    """Verify a due entry advances RUNNING -> COMPLETED, recording actuals."""
    session = _session()
    checkpoints = []
    result = advance_session(session, _deps(checkpoint=checkpoints.append))

    entry = result.queue[0]
    assert entry.status == QueueEntryStatus.COMPLETED
    assert entry.actual_start_time == _NOW
    assert entry.actual_end_time == _NOW
    assert entry.frames_captured == 10
    assert result.status == SessionStatus.COMPLETED
    assert result.closed_at == _NOW
    assert len(checkpoints) == 1


def test_no_due_entry_leaves_queue_unchanged_but_checkpoints() -> None:
    """Verify a session with no due entry is checkpointed, not advanced."""
    future_entry = _entry(computed_start_time=_NOW + timedelta(hours=1))
    session = _session(entries=[future_entry])
    checkpoints = []

    result = advance_session(session, _deps(checkpoint=checkpoints.append))

    assert result.queue[0].status == QueueEntryStatus.PENDING
    assert len(checkpoints) == 1


def test_unsafe_verdict_suspends_session_and_advances_nothing() -> None:
    """Verify an unsafe verdict suspends the session and issues no command."""
    session = _session()
    issue_calls = []
    deps = _deps(
        get_safety_assessment=_unsafe_assessment,
        compute_actions=lambda entry: [
            ActionDisposition(ObservatoryCapability.MOUNT_CONTROL, issue=lambda: issue_calls.append(True))
        ],
    )

    result = advance_session(session, deps)

    assert result.status == SessionStatus.SUSPENDED
    assert result.queue[0].status == QueueEntryStatus.PENDING
    assert issue_calls == []


def test_safe_verdict_resumes_a_suspended_session() -> None:
    """Verify a subsequent safe verdict resumes a suspended session."""
    session = _session()
    session.status = SessionStatus.SUSPENDED

    result = advance_session(session, _deps())

    assert result.status == SessionStatus.COMPLETED  # resumed, then completed its only entry
    assert result.queue[0].status == QueueEntryStatus.COMPLETED


def test_device_fault_blocks_entry_advancement() -> None:
    """Verify a required device in FAULT blocks the entry from advancing."""
    session = _session()
    faulted = DeviceState(
        device_id="mount-1", device_role=DeviceRole.MOUNT, summary_state=DeviceSummaryState.FAULT
    )
    deps = _deps(required_device_states=lambda entry: [faulted])

    result = advance_session(session, deps)

    assert result.queue[0].status == QueueEntryStatus.PENDING
    assert "FAULT" in result.queue[0].status_detail


def test_meridian_flip_failure_fails_entry_without_disposing_actions() -> None:
    """Verify an unrecovered flip fails the entry and skips disposition."""
    from wayfindinglib.models.session.meridian_flip import MeridianFlipOutcome

    session = _session()
    issue_calls = []
    failed_flip = MeridianFlipOutcome(
        id="flip-1",
        queued_observation_package_id="entry-1",
        hour_angle_at_trigger_deg=1.0,
        resumed=False,
        failure_detail="flip did not resume",
    )
    deps = _deps(
        check_meridian_crossing=lambda entry, now: True,
        perform_meridian_flip=lambda entry: failed_flip,
        compute_actions=lambda entry: [
            ActionDisposition(ObservatoryCapability.MOUNT_CONTROL, issue=lambda: issue_calls.append(True))
        ],
    )

    result = advance_session(session, deps)

    assert result.queue[0].status == QueueEntryStatus.FAILED
    assert result.queue[0].status_detail == "flip did not resume"
    assert len(result.meridian_flips) == 1
    assert issue_calls == []


def test_shadowed_capability_records_divergence_and_issues_nothing() -> None:
    """Verify SHADOWED produces a divergence record and issues zero calls."""
    session = _session()
    issue_calls = []
    disposition = ActionDisposition(
        ObservatoryCapability.PLATE_SOLVE_ALIGNMENT,
        issue=lambda: issue_calls.append(True),
        compute_intent=lambda: 10.0,
        observe=lambda: 9.7,
        comparison_input_id="frame-1",
        tolerance=1.0,
        divergence_unit="arcsec",
    )
    deps = _deps(
        delegation_policy=_policy(PLATE_SOLVE_ALIGNMENT=DelegationState.SHADOWED),
        compute_actions=lambda entry: [disposition],
    )

    result = advance_session(session, deps)

    assert issue_calls == []
    assert len(result.divergence_records) == 1
    record = result.divergence_records[0]
    assert record.intended_value == pytest.approx(10.0)
    assert record.observed_value == pytest.approx(9.7)
    assert record.within_tolerance is True


def test_authoritative_capability_issues_and_records_nothing() -> None:
    """Verify AUTHORITATIVE issues the action and records no divergence."""
    session = _session()
    issue_calls = []
    disposition = ActionDisposition(
        ObservatoryCapability.PLATE_SOLVE_ALIGNMENT,
        issue=lambda: issue_calls.append(True),
        compute_intent=lambda: 10.0,
        observe=lambda: 9.7,
        comparison_input_id="frame-1",
        tolerance=1.0,
        divergence_unit="arcsec",
    )
    deps = _deps(
        delegation_policy=_policy(PLATE_SOLVE_ALIGNMENT=DelegationState.AUTHORITATIVE),
        compute_actions=lambda entry: [disposition],
    )

    result = advance_session(session, deps)

    assert issue_calls == [True]
    assert result.divergence_records == []


def test_delegated_capability_neither_issues_nor_records() -> None:
    """Verify a DELEGATED capability issues nothing and records nothing."""
    session = _session()
    issue_calls = []
    disposition = ActionDisposition(
        ObservatoryCapability.PLATE_SOLVE_ALIGNMENT,
        issue=lambda: issue_calls.append(True),
        compute_intent=lambda: 10.0,
        observe=lambda: 9.7,
        comparison_input_id="frame-1",
        tolerance=1.0,
        divergence_unit="arcsec",
    )
    deps = _deps(compute_actions=lambda entry: [disposition])  # default policy: DELEGATED

    result = advance_session(session, deps)

    assert issue_calls == []
    assert result.divergence_records == []


def test_authoritative_issues_exactly_what_shadowed_would_have_recorded() -> None:
    """Verify AUTHORITATIVE issues the same intent a SHADOWED run recorded."""
    shadowed_intent_seen = []
    authoritative_intent_seen = []

    def make_disposition(sink: list[float]) -> ActionDisposition:
        return ActionDisposition(
            ObservatoryCapability.AUTOFOCUS,
            issue=lambda: None,
            compute_intent=lambda: 5000.0,
            observe=lambda: sink.append(5000.0) or 5000.0,
            comparison_input_id="sweep-1",
            tolerance=50.0,
            divergence_unit="steps",
        )

    shadowed_policy = _policy(AUTOFOCUS=DelegationState.SHADOWED)
    shadowed_record = dispose_action(
        make_disposition(shadowed_intent_seen), shadowed_policy, "session-1", "entry-1", "div-1"
    )

    authoritative_policy = _policy(AUTOFOCUS=DelegationState.AUTHORITATIVE)
    issued = []
    authoritative_disposition = ActionDisposition(
        ObservatoryCapability.AUTOFOCUS,
        issue=lambda: authoritative_intent_seen.append(5000.0) or issued.append(5000.0),
        compute_intent=lambda: 5000.0,
    )
    dispose_action(authoritative_disposition, authoritative_policy, "session-1", "entry-1", "div-2")

    assert shadowed_record.intended_value == pytest.approx(5000.0)
    assert issued == [5000.0]
    assert shadowed_record.intended_value == pytest.approx(issued[0])


def test_a_refused_slew_fails_the_entry_and_takes_no_frames() -> None:
    """The reason stays on the entry, and the camera is not started."""

    def refuse() -> None:
        """Refuse as the motion gate does.

        Raises
        ------
        UnsafeMotionError
            Always.
        """
        raise UnsafeMotionError("The target is below the horizon.")

    captured, saved = [], []
    session = _session([_entry()])
    deps = _deps(
        delegation_policy=_policy(MOUNT_CONTROL=DelegationState.AUTHORITATIVE),
        compute_actions=lambda entry: [ActionDisposition(ObservatoryCapability.MOUNT_CONTROL, issue=refuse)],
        capture_outcome=lambda entry: captured.append(entry) or (1, ""),
        checkpoint=saved.append,
    )

    advance_session(session, deps)

    assert session.queue[0].status == QueueEntryStatus.FAILED
    assert session.queue[0].status_detail == "The target is below the horizon."
    assert captured == []
    assert saved == [session]


def test_a_capture_that_gave_too_few_frames_fails_the_entry() -> None:
    """An entry is completed only when every frame it asked for came."""
    entry = _entry()
    entry.exposure_requests = [ExposureRequest(frame_type="LIGHT", exposure_s=60.0, count=10)]
    session = _session([entry])
    advance_session(session, _deps(capture_outcome=lambda entry: (4, "Camera offline.")))
    assert (entry.status, entry.status_detail) == (QueueEntryStatus.FAILED, "Camera offline.")
