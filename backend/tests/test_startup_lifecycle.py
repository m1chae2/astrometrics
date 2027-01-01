"""Purpose: Tests for when the backend's services start and stop.

Description: Importing `backend.main_backend` must build nothing. The
services start in the app's lifespan, when the server starts, and stop when
it ends. The lifespan test replaces the real work with mocks.
"""

import asyncio
import os
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
import time
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from backend import main_backend, startup


def test_importing_the_backend_module_builds_nothing() -> None:
    """A fresh interpreter that imports the module has an unbuilt container.

    This runs in a subprocess because the test session has already built the
    shared container. It also covers the INDI worker, which re-imports the
    main module when it starts.
    """
    code = (
        "import backend.main_backend\n"
        "from backend.container import container\n"
        "print(container.initialized, container.maintenance_service)"
    )
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env={**os.environ, "ASTROMETRICS_TESTING": "1"},
        check=True,
    )

    assert result.stdout.strip().splitlines()[-1] == "False None"


def test_the_lifespan_starts_the_services_and_stops_them(monkeypatch: pytest.MonkeyPatch) -> None:
    """Entering the app starts everything in order; leaving stops it."""
    calls: list[str] = []
    fake_container = MagicMock()
    fake_container.init_resources.side_effect = lambda: calls.append("init")
    fake_container.shutdown_resources.side_effect = lambda: calls.append("shutdown")

    async def idle_loop(**_unused: object) -> None:
        """Stand in for the telemetry loop."""

    monkeypatch.setattr(main_backend, "container", fake_container)
    monkeypatch.setattr(main_backend, "attach_log_handlers", lambda: calls.append("attach"))
    monkeypatch.setattr(main_backend, "attach_database_log_handler", lambda: None)
    monkeypatch.setattr(main_backend, "detach_log_handlers", lambda: calls.append("detach"))
    monkeypatch.setattr(startup, "periodic_telemetry_loop", idle_loop)
    monkeypatch.setattr(startup, "warm_start_up_caches", lambda: calls.append("warm"))
    monkeypatch.setattr(startup, "warm_night_performance", lambda: calls.append("warm_nights"))
    # The lifespan also touches the shared settings, the job database and the
    # storage mount. Those depend on what earlier tests left behind (settings
    # paths, locked or removed folders), so they are stood in for here.
    monkeypatch.setattr(main_backend, "close_interrupted_jobs", lambda configuration: calls.append("jobs"))
    monkeypatch.setattr(main_backend, "require_mounted_storage", lambda *arguments: calls.append("storage"))
    monkeypatch.setattr(main_backend.app_configuration, "watch_for_changes", lambda: calls.append("watch"))

    with TestClient(main_backend.app):
        assert calls[:2] == ["init", "attach"]
        assert "shutdown" not in calls
        fake_container.equipment_service.allow_commands.assert_called_once_with()

    # The warm-up steps run on worker threads and may finish after shutdown.
    warm_calls = [call for call in calls if call.startswith("warm")]
    order = ["warm", "warm_nights"]
    # Leaving the app cancels the warm-up, so it may have run only part way.
    assert warm_calls in [order[:count] for count in range(len(order) + 1)]
    stopping = [call for call in calls if call in ("detach", "shutdown")]
    assert stopping == ["detach", "shutdown"]


def test_start_up_warm_up_builds_the_target_list(monkeypatch: pytest.MonkeyPatch) -> None:
    """The first target list is built early; a failure is not a warning."""
    fake_container = MagicMock()
    fake_container.target_service.send_targets.side_effect = RuntimeError("no library")
    monkeypatch.setattr(startup, "container", fake_container)

    startup.warm_start_up_caches()

    fake_container.target_service.send_targets.assert_called_once_with(detail="summary")
    assert startup.sky_catalog_warmup_finished.is_set()


def test_the_cache_warm_ups_log_a_failure_as_a_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A failed background warm-up is a warning, not an error."""
    fake_container = MagicMock()
    fake_container.wayfinder.planner.catalogs.query_sources.side_effect = RuntimeError("no catalog")
    fake_container.performance_service.query.side_effect = RuntimeError("no nights")
    monkeypatch.setattr(startup, "container", fake_container)
    fake_container.stellar_service.warm_catalog_summary_cache.side_effect = RuntimeError("cache")

    with caplog.at_level("DEBUG"):
        startup.warm_start_up_caches()
        startup.warm_night_performance()

    levels = {record.levelname for record in caplog.records if "warm-up failed" in record.getMessage()}
    assert levels == {"WARNING"}
    assert startup.sky_catalog_warmup_finished.is_set()


def test_the_lifespan_cancels_the_warm_up_task_and_runs_it_in_the_heavy_lane(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Warm-up steps go through `run_heavy`, and shutdown cancels the task."""
    lane_calls: list[str] = []

    async def fake_run_heavy(function: object, *args: object, **kwargs: object) -> object:
        """Note the step and, for the last one, wait until cancelled.

        Returns
        -------
        answer : `object`
            `None`.
        """
        lane_calls.append(" ".join([function.__name__, *map(str, args)]))
        if function.__name__ == "warm_night_performance":
            await asyncio.sleep(60)
        return None

    async def no_wait() -> bool:
        """Stand in for the wait for a quiet lane.

        Returns
        -------
        was_quiet : `bool`
            Always `True`.
        """
        await asyncio.sleep(0)
        return True

    monkeypatch.setattr(main_backend, "run_heavy", fake_run_heavy)
    monkeypatch.setattr(main_backend, "run_background", fake_run_heavy)
    monkeypatch.setattr(main_backend, "wait_for_quiet_heavy_lane", no_wait)
    fake_container = MagicMock()

    async def idle_loop(**_unused: object) -> None:
        """Stand in for the telemetry loop."""

    monkeypatch.setattr(main_backend, "container", fake_container)
    monkeypatch.setattr(main_backend, "attach_log_handlers", lambda: None)
    monkeypatch.setattr(main_backend, "attach_database_log_handler", lambda: None)
    monkeypatch.setattr(main_backend, "detach_log_handlers", lambda: None)
    monkeypatch.setattr(startup, "periodic_telemetry_loop", idle_loop)
    monkeypatch.setattr(main_backend, "close_interrupted_jobs", lambda configuration: None)
    monkeypatch.setattr(main_backend, "require_mounted_storage", lambda *arguments: None)
    monkeypatch.setattr(main_backend.app_configuration, "watch_for_changes", lambda: None)

    with TestClient(main_backend.app):
        time.sleep(0.2)
        task = main_backend.app.state.sky_warmup_task
        assert not task.done()

    assert task.cancelled()
    assert lane_calls == [
        "warm_start_up_caches",
        "warm_night_performance",
    ]


def test_binding_helper_programs_does_nothing_off_windows() -> None:
    """Off Windows the job-object step is skipped and reports `False`."""
    if sys.platform == "win32":
        pytest.skip("this is the non-Windows case")
    assert startup.bind_helper_programs_to_backend_lifetime() is False


@pytest.mark.skipif(sys.platform != "win32", reason="job objects exist on Windows only")
def test_binding_helper_programs_joins_a_job_on_windows() -> None:
    """On Windows the backend joins a kill-on-close job once."""
    # A launcher's job may forbid nesting; then this logs and returns False.
    first = startup.bind_helper_programs_to_backend_lifetime()
    assert startup.bind_helper_programs_to_backend_lifetime() is first


def test_each_warm_up_step_after_the_first_waits_for_a_quiet_lane(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The splash step runs at once; the later steps each wait first."""
    events: list[str] = []

    async def fake_run_heavy(function: object, *args: object, **kwargs: object) -> object:
        """Note the step.

        Returns
        -------
        answer : `object`
            `None`.
        """
        await asyncio.sleep(0)
        events.append(function.__name__)
        return None

    async def fake_wait() -> bool:
        """Note a wait for a quiet lane.

        Returns
        -------
        was_quiet : `bool`
            Always `True`.
        """
        await asyncio.sleep(0)
        events.append("wait")
        return True

    monkeypatch.setattr(main_backend, "run_heavy", fake_run_heavy)
    monkeypatch.setattr(main_backend, "run_background", fake_run_heavy)
    monkeypatch.setattr(main_backend, "wait_for_quiet_heavy_lane", fake_wait)
    monkeypatch.setattr(main_backend, "note_lane_ready", lambda: events.append("ready"))

    asyncio.run(main_backend._warm_up_in_order())

    assert events == [
        "warm_start_up_caches",
        "ready",
        "wait",
        "warm_night_performance",
    ]
