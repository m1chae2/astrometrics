"""Purpose: Test starting, pausing and stopping tonight's package.

Description: The service runs the library's execution on a thread. The tests
use a stand-in execution that waits for the stop signal, and check that Start
runs tonight's package once, that Pause and Stop end the run, and that a night
with nothing planned starts nothing.
"""

import threading
from types import SimpleNamespace
from typing import Any

import pytest

from backend.services.observatory.target_imaging_executor import TargetImagingExecutor


class _Execution:
    """Runs until it is told to stop, and records what it was asked."""

    def __init__(self) -> None:
        """Start with no run."""
        self.runs: list[Any] = []
        self.aborted: list[tuple[Any, str]] = []
        self.started = threading.Event()

    def run(self, package: Any, stop: threading.Event) -> Any:
        """Wait for the stop signal.

        Returns
        -------
        package : `Any`
            The package.
        """
        self.runs.append(package)
        self.started.set()
        stop.wait(timeout=5.0)
        return package

    def abort(self, package: Any, reason: str) -> None:
        """Record the stop."""
        self.aborted.append((package, reason))


@pytest.fixture
def executor() -> TargetImagingExecutor:
    """Build the service over a package with one observation.

    Returns
    -------
    executor : `TargetImagingExecutor`
        The service.
    """
    package = SimpleNamespace(id="tonight", observations=[object()], status="planned", reason="")
    plan_service = SimpleNamespace(current_package=lambda: package)
    return TargetImagingExecutor(SimpleNamespace(execution=_Execution()), plan_service)


def _start(executor: TargetImagingExecutor) -> _Execution:
    """Start the run and wait until its thread works.

    Returns
    -------
    execution : `_Execution`
        The stand-in execution.
    """
    execution = executor._wayfinder.execution
    executor.begin_imaging()
    assert execution.started.wait(timeout=5.0)
    return execution


def test_start_runs_tonights_package_once(executor: TargetImagingExecutor) -> None:
    """A second start while it runs does nothing."""
    assert not executor.is_running()
    execution = _start(executor)
    assert executor.is_running()
    executor.begin_imaging()
    executor.pause_imaging()
    executor._thread.join(timeout=5.0)
    assert [package.id for package in execution.runs] == ["tonight"]
    assert execution.aborted == []
    assert not executor.is_running()


def test_stop_ends_the_run_and_says_who_stopped_it(executor: TargetImagingExecutor) -> None:
    """The reason goes on the package. A second stop adds nothing."""
    execution = _start(executor)
    executor.abort_imaging()
    executor.abort_imaging()
    executor._thread.join(timeout=5.0)
    assert [(package.id, reason) for package, reason in execution.aborted] == [("tonight", "Stopped by you.")]


@pytest.mark.parametrize("package", [None, SimpleNamespace(observations=[])])
def test_a_night_with_nothing_planned_starts_nothing(executor: TargetImagingExecutor, package: Any) -> None:
    """No package or an empty one starts no thread."""
    executor._plan_service = SimpleNamespace(current_package=lambda: package)
    executor.begin_imaging()
    assert executor._thread is None


def test_a_run_that_fails_is_logged(
    executor: TargetImagingExecutor, caplog: pytest.LogCaptureFixture
) -> None:
    """An error ends the thread and never leaves it."""

    def fail(package: Any, stop: threading.Event) -> None:
        """Fail.

        Raises
        ------
        RuntimeError
            Always.
        """
        raise RuntimeError("bug")

    executor._wayfinder.execution.run = fail
    executor.begin_imaging()
    executor._thread.join(timeout=5.0)
    assert "Imaging loop crashed" in caplog.text
