"""Purpose: Test starting, pausing and stopping tonight's schedule.

Description: The service calls the library's run on a thread. The tests use a
stand-in observatory that waits for a stop, and check that Start answers once
the run is a job, that a refusal reaches the app, that Pause and Stop go
straight to the library, and that a night with nothing planned starts nothing.
"""

import threading
from types import SimpleNamespace
from typing import Any

import pytest

from astrometricslib.exceptions import ConflictError, PermissionDeniedError
from astrometricslib.jobs import registered_job
from backend.services.observatory.target_imaging_executor import TargetImagingExecutor


class _Observatory:
    """Runs until it is told to stop, and records what it was asked."""

    def __init__(self) -> None:
        """Start with no run."""
        self.calls: list[Any] = []
        self.refusal: Exception | None = None
        self.failure: Exception | None = None
        self.ended = threading.Event()

    def get_status(self, *, parts: list[str]) -> Any:
        """Answer the safety part, or an idle night on the telescope.

        Returns
        -------
        status : `SimpleNamespace`
            The part.
        """
        if parts == ["safety"]:
            policy = SimpleNamespace(capability_delegations=[])
            return SimpleNamespace(safety=SimpleNamespace(delegation_policy=policy))
        session = SimpleNamespace(
            state="idle",
            target_id=None,
            target_name=None,
            step=None,
            exposure=None,
            remaining_s=None,
            next_target_name=None,
            message=None,
            since="",
        )
        return SimpleNamespace(session=session)

    def start(self, schedule: Any) -> Any:
        """Record a job and wait for the end.

        Returns
        -------
        result : `Any`
            The outcome.
        """
        if self.refusal is not None:
            raise self.refusal
        self.calls.append(schedule.id)
        with registered_job(job_type="observation_run", target_id="tonight"):
            self.ended.wait(timeout=5.0)
            if self.failure is not None:
                raise self.failure
        return SimpleNamespace(outcome="stopped", reason="")

    def pause(self) -> None:
        """Record the pause."""
        self.calls.append("pause")
        self.ended.set()

    def stop(self, *, park: bool) -> None:
        """Record the stop."""
        self.calls.append(("stop", park))
        self.ended.set()


@pytest.fixture
def observatory() -> _Observatory:
    """Build the stand-in.

    Returns
    -------
    observatory : `_Observatory`
        The stand-in.
    """
    return _Observatory()


@pytest.fixture
def executor(observatory: _Observatory) -> TargetImagingExecutor:
    """Build the service over a schedule with one observation.

    Returns
    -------
    executor : `TargetImagingExecutor`
        The service.
    """
    observation = SimpleNamespace(
        target_id="M 81", status="planned", plan=SimpleNamespace(exposures=[object()]), remaining=None
    )
    schedule = SimpleNamespace(id="tonight", observations=[observation])
    plan_service = SimpleNamespace(current_schedule=lambda: schedule)
    return TargetImagingExecutor(SimpleNamespace(observatory=observatory), plan_service)


def test_start_pause_and_stop_reach_the_library(
    executor: TargetImagingExecutor, observatory: _Observatory
) -> None:
    """Start answers while the run goes on; both ends are passed on."""
    assert not executor.is_running()
    executor.begin_imaging()
    assert executor.is_running()
    executor.pause_imaging()
    executor.stop_imaging()
    executor.stop_imaging(park=True)
    executor._library._thread.join(timeout=5.0)
    assert observatory.calls == ["tonight", "pause", ("stop", False), ("stop", False), ("stop", True)]
    assert not executor.is_running()


def test_a_refused_start_reaches_the_app(executor: TargetImagingExecutor, observatory: _Observatory) -> None:
    """The library's refusal is the reply, and nothing runs."""
    observatory.refusal = PermissionDeniedError("Ekos controls the equipment.")
    with pytest.raises(PermissionDeniedError):
        executor.begin_imaging()
    assert not executor.is_running()


@pytest.mark.parametrize("schedule", [None, SimpleNamespace(observations=[])])
def test_a_night_with_nothing_planned_starts_nothing(executor: TargetImagingExecutor, schedule: Any) -> None:
    """No schedule or an empty one is refused, and starts no thread."""
    executor._plan_service = SimpleNamespace(current_schedule=lambda: schedule)
    with pytest.raises(ConflictError, match="Nothing is planned"):
        executor.begin_imaging()
    assert executor._library._thread is None


def test_a_run_that_fails_is_logged(
    executor: TargetImagingExecutor, observatory: _Observatory, caplog: pytest.LogCaptureFixture
) -> None:
    """An error ends the thread and never leaves it."""
    observatory.failure = RuntimeError("bug")
    executor.begin_imaging()
    observatory.ended.set()
    executor._library._thread.join(timeout=5.0)
    assert "The imaging run broke off" in caplog.text
