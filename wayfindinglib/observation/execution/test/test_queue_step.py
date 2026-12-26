"""Purpose: Unit tests for advance_run and dispose_action.

Description: Verifies an entry advances through its full status
progression recording actual times/frames, an unsafe verdict suspends
the run issuing no command and a subsequent safe verdict resumes it,
only an AUTHORITATIVE capability issues its action, and an entry with a
refused slew or too few frames fails.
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
from wayfindinglib.models.policy.safety import SafetyAssessment, SafetyVerdict
from wayfindinglib.models.session.schedule_run_state import (
    QueuedObservation,
    QueueEntryStatus,
    RunStatus,
    ScheduleRunState,
)
from wayfindinglib.observation.execution.queue_step import (
    ActionDisposition,
    RunDependencies,
    advance_run,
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


def _state(entries: list[QueuedObservation] | None = None) -> ScheduleRunState:
    return ScheduleRunState(
        id="run-1",
        status=RunStatus.RUNNING,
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


def _deps(**overrides: Any) -> RunDependencies:
    defaults = {
        "delegation_policy": _policy(),
        "get_safety_assessment": _safe_assessment,
        "compute_actions": lambda entry: [],
        "capture_outcome": lambda entry: (10, ""),
        "checkpoint": lambda state: None,
        "now": lambda: _NOW,
    }
    defaults.update(overrides)
    return RunDependencies(**defaults)


def test_full_entry_progression_records_actual_times_and_frames() -> None:
    """Verify a due entry advances RUNNING -> COMPLETED, recording actuals."""
    state = _state()
    checkpoints = []
    result = advance_run(state, _deps(checkpoint=checkpoints.append))

    entry = result.queue[0]
    assert entry.status == QueueEntryStatus.COMPLETED
    assert entry.actual_start_time == _NOW
    assert entry.actual_end_time == _NOW
    assert entry.frames_captured == 10
    assert result.status == RunStatus.COMPLETED
    assert result.closed_at == _NOW
    assert len(checkpoints) == 1


def test_no_due_entry_leaves_queue_unchanged_but_checkpoints() -> None:
    """Verify a run with no due entry is checkpointed, not advanced."""
    future_entry = _entry(computed_start_time=_NOW + timedelta(hours=1))
    state = _state(entries=[future_entry])
    checkpoints = []

    result = advance_run(state, _deps(checkpoint=checkpoints.append))

    assert result.queue[0].status == QueueEntryStatus.PENDING
    assert len(checkpoints) == 1


def test_unsafe_verdict_suspends_the_run_and_advances_nothing() -> None:
    """Verify an unsafe verdict suspends the run and issues no command."""
    state = _state()
    issue_calls = []
    deps = _deps(
        get_safety_assessment=_unsafe_assessment,
        compute_actions=lambda entry: [
            ActionDisposition(ObservatoryCapability.MOUNT_CONTROL, issue=lambda: issue_calls.append(True))
        ],
    )

    result = advance_run(state, deps)

    assert result.status == RunStatus.SUSPENDED
    assert result.queue[0].status == QueueEntryStatus.PENDING
    assert issue_calls == []


def test_safe_verdict_resumes_a_suspended_run() -> None:
    """Verify a subsequent safe verdict resumes a suspended run."""
    state = _state()
    state.status = RunStatus.SUSPENDED

    result = advance_run(state, _deps())

    assert result.status == RunStatus.COMPLETED  # resumed, then completed its only entry
    assert result.queue[0].status == QueueEntryStatus.COMPLETED


@pytest.mark.parametrize(
    ("delegation", "expected_calls"),
    [
        (DelegationState.AUTHORITATIVE, [True]),
        (DelegationState.SHADOWED, []),
        (DelegationState.DELEGATED, []),
    ],
)
def test_only_an_authoritative_capability_issues_its_action(
    delegation: DelegationState, expected_calls: list[bool]
) -> None:
    """Verify the delegation policy decides whether the action is sent."""
    issue_calls: list[bool] = []
    deps = _deps(
        delegation_policy=_policy(MOUNT_CONTROL=delegation),
        compute_actions=lambda entry: [
            ActionDisposition(ObservatoryCapability.MOUNT_CONTROL, issue=lambda: issue_calls.append(True))
        ],
    )

    advance_run(_state(), deps)

    assert issue_calls == expected_calls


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
    state = _state([_entry()])
    deps = _deps(
        delegation_policy=_policy(MOUNT_CONTROL=DelegationState.AUTHORITATIVE),
        compute_actions=lambda entry: [ActionDisposition(ObservatoryCapability.MOUNT_CONTROL, issue=refuse)],
        capture_outcome=lambda entry: captured.append(entry) or (1, ""),
        checkpoint=saved.append,
    )

    advance_run(state, deps)

    assert state.queue[0].status == QueueEntryStatus.FAILED
    assert state.queue[0].status_detail == "The target is below the horizon."
    assert captured == []
    assert saved == [state]


def test_a_capture_that_gave_too_few_frames_fails_the_entry() -> None:
    """An entry is completed only when every frame it asked for came."""
    entry = _entry()
    entry.exposure_requests = [ExposureRequest(frame_type="LIGHT", exposure_s=60.0, count=10)]
    state = _state([entry])
    advance_run(state, _deps(capture_outcome=lambda entry: (4, "Camera offline.")))
    assert (entry.status, entry.status_detail) == (QueueEntryStatus.FAILED, "Camera offline.")
