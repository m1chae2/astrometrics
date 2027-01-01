"""Purpose: Tests for the INDI worker-process IPC plumbing.

Description: Exercises `IndiWorkerClient`/`IndiWorkerProxy`/`serve_requests`
against a trivial stand-in session (not real or simulated INDI hardware) run
in a real spawned child process, so these cover the actual process boundary
-- concurrent request/response correlation, a wedged call being detected and
the worker force-restarted, and a worker that died on its own being
transparently respawned on the next call. See
`wayfindinglib/drivers/indi_worker.py`'s module docstring for why
this process boundary exists: `pyindi-client` does not release the GIL
during its blocking calls, so any blocking call on it freezes the whole
backend unless PyIndi runs in a process of its own.
"""

import logging
import multiprocessing
import os
import sys
import threading
import time
from collections.abc import Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from astrometricslib.exceptions import HardwareError
from wayfindinglib.drivers import indi_worker
from wayfindinglib.drivers.indi_worker import (
    IndiWorkerClient,
    IndiWorkerProxy,
    RebuildingSession,
    _ForwardingHandler,
    is_stop_call,
    serve_requests,
)
from wayfindinglib.drivers.unsafe_motion import UnsafeMotionError
from wayfindinglib.observatory.control import hardware_operations


class _DummySession:
    """A trivial stand-in for `IndiInterface`, for exercising the IPC path."""

    def __init__(self) -> None:
        # Mirrors IndiInterface.status: a plain dict attribute some callers
        # read directly via getattr(driver, "status", {}), not a method.
        self.status = {"TEMPERATURE": "12.3"}
        self.calls: list[tuple[str, Any]] = []

    def set_property(self, device: str, name: str, element: str, value: object, asked: int) -> bool:
        """Note a write to one property.

        Returns
        -------
        success : `bool`
            Always `True`.
        """
        self.calls.append(("set_property", name))
        return True

    def abort_motion(self, asked: int, delay_seconds: float = 0.0) -> str:
        """Note a stop, after a while.

        Returns
        -------
        answer : `str`
            Something to compare.
        """
        time.sleep(delay_seconds)
        self.calls.append(("abort_motion", None))
        return "stopped"

    def slew(self, ra: float, dec: float, asked: int) -> bool:
        """Note a slew.

        Returns
        -------
        success : `bool`
            Always `True`.
        """
        self.calls.append(("slew", ra))
        return True

    def set_commands_allowed(self, mount: bool, any_device: bool) -> None:
        """Note the mode.

        Giving everything up takes a moment, as it does with a real mount.
        """
        if not any_device:
            time.sleep(0.5)
        self.calls.append(("allowed", (mount, any_device)))

    def resume_motion_watch(self, names: list[str]) -> None:
        """Note the mounts to go on with."""
        self.calls.append(("resume", list(names)))

    def get_calls(self) -> list[tuple[str, Any]]:
        """Return what was called so far.

        Returns
        -------
        calls : `list`
            In order.
        """
        return self.calls

    def isServerConnected(self) -> bool:  # ruff: ignore[non-lowercase-function-name] (PyIndi's own name)
        """Report a server that is down.

        Returns
        -------
        connected : `bool`
            Always `False`.
        """
        return False

    def connect_to_server_if_due(self) -> None:
        """Do nothing: there is no server to connect to."""

    def get_device_names(self) -> list[str]:
        """Report no devices.

        Returns
        -------
        names : `list` [`str`]
            An empty list.
        """
        return []

    def echo_after_delay(self, value: object, delay_seconds: float) -> Any:
        """Sleep `delay_seconds`, then return `value`.

        Returns
        -------
        value : `Any`
            Whatever was passed in as `value`.
        """
        time.sleep(delay_seconds)
        return value

    def sleep_forever(self) -> None:
        """Never return -- stands in for a wedged PyIndi call."""
        while True:
            time.sleep(1.0)

    def raise_an_error(self) -> None:
        """Raise a `ValueError`, to exercise the error round-trip.

        Raises
        ------
        ValueError
            Always.
        """
        raise ValueError("deliberate test failure")

    def warn(self) -> None:
        """Log what the motion watch would, and something less important."""
        log = logging.getLogger("wayfindinglib.drivers.indi.motion_watch")
        log.info("not worth sending")
        log.warning("Stopped the %s at %d%%.", "slew", 50)

    def refuse(self) -> None:
        """Refuse as the motion gate does.

        Raises
        ------
        UnsafeMotionError
            Always.
        """
        raise UnsafeMotionError(
            "The target is too low.", details={"reason": "below_altitude_limit", "limit": 2.0, "value": 1.5}
        )


def _slow_worker(*arguments: Any) -> None:
    """Take three seconds to start."""
    time.sleep(3.0)
    _dummy_worker_main(*arguments)


def _deaf_worker(*_arguments: object) -> None:
    """Start and never take a request."""
    time.sleep(60.0)


def _dummy_worker_main(
    testing: bool,
    command_queue: multiprocessing.Queue,
    result_queue: multiprocessing.Queue,
    parent_pid: int,
    lifeline: Any = None,
    stop_queue: Any = None,
    commands_allowed: tuple[bool, bool] = (True, True),
) -> None:
    """Worker entry point used only by these tests.

    Builds a `_DummySession` instead of a real
    `IndiInterface`/`SimulatorIndiInterface`. Module-level (not a closure)
    because `multiprocessing`'s "spawn" context re-imports the target by
    name in the child process.
    """
    logging.getLogger().addHandler(_ForwardingHandler(result_queue))
    serve_requests(
        _DummySession(), command_queue, result_queue, parent_pid, lifeline, stop_queue, commands_allowed
    )


@pytest.fixture
def worker_client() -> Iterator[IndiWorkerClient]:
    """Build a real `IndiWorkerClient` backed by `_dummy_worker_main`.

    Yields
    ------
    client : `IndiWorkerClient`
        A running client, stopped automatically after the test.
    """
    client = IndiWorkerClient(worker_target=_dummy_worker_main)
    yield client
    client.stop()


def test_the_worker_process_does_not_start_until_the_first_call() -> None:
    """Constructing the client must not itself spawn the worker process.

    The worker starts on the first call, so a backend that never uses INDI
    never starts it. The spawned child re-imports the main module, which
    builds nothing (see `test_startup_lifecycle.py`).
    """
    client = IndiWorkerClient(worker_target=_dummy_worker_main)
    try:
        assert client._process is None
    finally:
        client.stop()


def test_concurrent_calls_correlate_to_the_right_response(worker_client: IndiWorkerClient) -> None:
    """Several in-flight calls each get back their own result, not another's.

    Dispatches calls whose delays finish in a different order than they were
    sent, so a naive FIFO (rather than request-id-keyed) implementation
    would hand back the wrong value to at least one caller.
    """
    import concurrent.futures

    calls = [("a", 0.3), ("b", 0.05), ("c", 0.15)]
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        futures = {
            pool.submit(worker_client.call_sync, "echo_after_delay", value, delay): value
            for value, delay in calls
        }
        # The first call also waits for the worker to start.
        for future, expected in futures.items():
            assert future.result(timeout=60) == expected


def test_a_raised_exception_round_trips_as_a_hardware_error(worker_client: IndiWorkerClient) -> None:
    """An exception the worker raises surfaces here as a HardwareError."""
    with pytest.raises(HardwareError, match="deliberate test failure"):
        worker_client.call_sync("raise_an_error")


def test_a_wedged_call_times_out_and_the_worker_is_restarted(worker_client: IndiWorkerClient) -> None:
    """A call that never returns is treated as wedged, not waited on forever.

    The call itself still raises, but a subsequent call must succeed
    quickly -- proving the worker was force-killed and respawned rather than
    left stuck, which would otherwise queue every future call behind it.
    """
    with pytest.raises(HardwareError, match="timed out"):
        worker_client.call_sync("sleep_forever", timeout=1.0)

    assert worker_client.call_sync("echo_after_delay", "still alive", 0.0, timeout=10.0) == "still alive"


def test_a_dead_worker_is_respawned_transparently_on_the_next_call(worker_client: IndiWorkerClient) -> None:
    """If the worker process has already died, the next call just works.

    Simulates the worker crashing on its own (distinct from the
    call-times-out case above) by killing it directly, bypassing
    `call_sync`'s own timeout-driven restart path entirely.
    """
    worker_client.call_sync("echo_after_delay", "start it", 0.0, timeout=10.0)
    worker_client._process.kill()
    worker_client._process.join(timeout=5.0)
    assert not worker_client._process.is_alive()

    assert worker_client.call_sync("echo_after_delay", 42, 0.0, timeout=10.0) == 42


def test_indi_worker_proxy_forwards_any_method_name_by_attribute_access(
    worker_client: IndiWorkerClient,
) -> None:
    """IndiWorkerProxy stands in for a real session via plain attribute access.

    This is what `Indi*Driver` adapters call -- see
    `backend/container.py`, which hands this proxy to them in place of a
    real `IndiInterface` instance.
    """
    proxy = IndiWorkerProxy(worker_client)

    assert proxy.echo_after_delay("via proxy", 0.0) == "via proxy"


def test_a_plain_data_attribute_comes_back_as_its_value_not_a_callable(
    worker_client: IndiWorkerClient,
) -> None:
    """`getattr(driver, "status", {})`-style reads get the real value back.

    `hardware_operations.py` and `alignment_service.py` both read
    `IndiInterface.status` (a plain dict, not a method) directly via
    `getattr(driver, "status", {})`, bypassing the `Indi*Driver` layer --
    note no `()`, the caller never invokes what `getattr` hands back, so
    the straightforward "`__getattr__` always returns a forwarding
    callable" design (correct for an actual method call) silently handed
    back a `function` object here instead of the dict, which every caller
    of `getattr(driver, "status", {})` then tried to use as one. Reproduced
    live against the real backend before this was fixed: every telemetry
    poll failed with `'function' object has no attribute 'get'`, since
    `getattr(...)` doesn't call the thing it returns -- a unit test calling
    `call_sync("status")` directly (as this one originally did) could not
    have caught this, since that's not what the real caller does.
    """
    proxy = IndiWorkerProxy(worker_client)

    assert getattr(proxy, "status", {}) == {"TEMPERATURE": "12.3"}


def test_the_device_listing_works_through_the_worker_proxy(worker_client: IndiWorkerClient) -> None:
    """`IndiDiagnostics` uses only methods the proxy can forward.

    The proxy returns a forwarding function for any attribute name, so code
    that reads a plain attribute off the session (such as the connection
    manager) breaks with "'function' object has no attribute ...". This is
    the regression test for exactly that error.
    """
    from wayfindinglib.drivers.indi.diagnostics import IndiDiagnostics

    assert IndiDiagnostics(IndiWorkerProxy(worker_client)).get_devices() == []


@pytest.mark.linux_only("Windows ends a lock with its process, so none can be left behind")
def test_stop_releases_every_queue_semaphore(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stopping the client hands all six queue semaphores back to the tracker.

    The backend's process ends without Python's exit-time cleanup (uvicorn
    re-sends the stop signal to itself), so `stop()` has to release them
    itself. Otherwise the resource tracker reports them as leaked.
    """
    from multiprocessing import resource_tracker

    registered: list[str] = []
    unregistered: list[str] = []
    original_register = resource_tracker.register
    original_unregister = resource_tracker.unregister

    def record_register(name: str, rtype: str) -> None:
        """Note each semaphore the queues create."""
        if rtype == "semaphore":
            registered.append(name)
        original_register(name, rtype)

    def record_unregister(name: str, rtype: str) -> None:
        """Note each semaphore released again."""
        if rtype == "semaphore":
            unregistered.append(name)
        original_unregister(name, rtype)

    monkeypatch.setattr(resource_tracker, "register", record_register)
    monkeypatch.setattr(resource_tracker, "unregister", record_unregister)

    client = IndiWorkerClient(worker_target=_dummy_worker_main)
    assert client.call_sync("echo_after_delay", "hello", 0.0, timeout=10.0) == "hello"
    client.stop()

    assert len(registered) == 9
    assert sorted(unregistered) == sorted(registered)


def test_a_warning_in_the_worker_reaches_the_owners_log(
    worker_client: IndiWorkerClient, caplog: pytest.LogCaptureFixture
) -> None:
    """Without this a warning of the mount's watch would be lost."""
    worker_client.call_sync("warn", timeout=10.0)
    records = [record for record in caplog.records if record.name.endswith("motion_watch")]
    assert [(record.levelname, record.getMessage()) for record in records] == [
        ("WARNING", "Stopped the slew at 50%.")
    ]


def test_a_failed_call_is_logged_by_the_caller_only(
    worker_client: IndiWorkerClient, caplog: pytest.LogCaptureFixture
) -> None:
    """The error itself goes back to the caller."""
    with pytest.raises(HardwareError):
        worker_client.call_sync("raise_an_error", timeout=10.0)
    assert [record for record in caplog.records if "raise_an_error" in record.getMessage()] == []


def test_a_refusal_crosses_the_worker_unchanged(worker_client: IndiWorkerClient) -> None:
    """The caller gets the same error, not a `HardwareError` around it."""
    with pytest.raises(UnsafeMotionError) as caught:
        worker_client.call_sync("refuse", timeout=10.0)
    assert caught.value.message == "The target is too low."
    assert caught.value.details == {"reason": "below_altitude_limit", "limit": 2.0, "value": 1.5}
    assert caught.value.retryable is False
    assert worker_client.call_sync("echo_after_delay", "still there", 0.0, timeout=10.0) == "still there"


def test_a_stop_does_not_wait_for_a_long_call(worker_client: IndiWorkerClient) -> None:
    """It has a lane of its own, and ends the motion that waits behind."""
    worker_client.call_sync("echo_after_delay", "ready", 0.0, timeout=20.0)
    with ThreadPoolExecutor(3) as pool:
        long_call = pool.submit(worker_client.call_sync, "echo_after_delay", "frame", 3.0, timeout=20.0)
        time.sleep(0.5)
        slew = pool.submit(worker_client.call_sync, "slew", 1.0, 2.0, timeout=20.0)
        time.sleep(0.2)
        started = time.monotonic()
        assert worker_client.call_sync("abort_motion", timeout=5.0) == "stopped"
        assert time.monotonic() - started < 1.0
        assert not long_call.done()
        assert long_call.result() == "frame"
        with pytest.raises(HardwareError, match="stopped before"):
            slew.result()
    assert worker_client.call_sync("slew", 3.0, 4.0, timeout=5.0) is True
    calls = worker_client.call_sync("get_calls", timeout=5.0)
    assert [call for call in calls if call[0] == "slew"] == [("slew", 3.0)]


def test_a_new_worker_goes_on_watching_and_gets_the_open_stop_again(worker_client: IndiWorkerClient) -> None:
    """The old one was killed with a stop under way."""
    worker_client.call_sync("echo_after_delay", "ready", 0.0, timeout=20.0)
    worker_client._followed_mounts = ("Mount",)
    open_stop: Future = Future()
    worker_client._pending["stop"] = open_stop
    worker_client._pending_stops["stop"] = ("stop", "abort_motion", (), {}, 99)
    with pytest.raises(HardwareError, match="timed out"):
        worker_client.call_sync("sleep_forever", timeout=0.5)
    assert open_stop.result(timeout=20.0) == "stopped"
    calls = worker_client.call_sync("get_calls", timeout=20.0)
    assert sorted(calls, key=str) == sorted([("resume", ["Mount"]), ("abort_motion", None)], key=str)


def test_a_slew_waits_for_the_stop_that_is_sent_again(worker_client: IndiWorkerClient) -> None:
    """The stop is older, so it may not end the newer slew."""
    worker_client.call_sync("echo_after_delay", "ready", 0.0, timeout=20.0)
    open_stop: Future = Future()
    worker_client._pending["stop"] = open_stop
    worker_client._pending_stops["stop"] = ("stop", "abort_motion", (), {"delay_seconds": 1.0}, 0)
    with pytest.raises(HardwareError, match="timed out"):
        worker_client.call_sync("sleep_forever", timeout=0.5)
    assert worker_client.call_sync("slew", 3.0, 4.0, timeout=20.0) is True
    assert open_stop.done()
    assert worker_client.call_sync("get_calls", timeout=5.0) == [("abort_motion", None), ("slew", 3.0)]


def test_a_raw_abort_ends_the_raw_motion_that_waits(worker_client: IndiWorkerClient) -> None:
    """The panel for single properties uses the same two lanes."""
    worker_client.call_sync("echo_after_delay", "ready", 0.0, timeout=20.0)
    with ThreadPoolExecutor(2) as pool:
        pool.submit(worker_client.call_sync, "echo_after_delay", "frame", 1.5, timeout=20.0)
        time.sleep(0.3)
        jog = pool.submit(
            worker_client.call_sync, "set_property", "M", "TELESCOPE_MOTION_NS", "MOTION_NORTH", "On"
        )
        time.sleep(0.2)
        worker_client.call_sync("set_property", "M", "TELESCOPE_ABORT_MOTION", "ABORT", "On", timeout=1.0)
        with pytest.raises(HardwareError, match="stopped before"):
            jog.result()
    assert worker_client.call_sync("get_calls", timeout=5.0) == [("set_property", "TELESCOPE_ABORT_MOTION")]


def test_a_call_that_waits_behind_a_slow_one_does_not_kill_the_worker(
    worker_client: IndiWorkerClient,
) -> None:
    """Its time starts when the worker takes it."""
    worker_client.call_sync("echo_after_delay", "ready", 0.0, timeout=20.0)
    process = worker_client._process
    with ThreadPoolExecutor(1) as pool:
        slow = pool.submit(worker_client.call_sync, "echo_after_delay", "slewed", 2.0, timeout=5.0)
        time.sleep(0.3)
        assert worker_client.call_sync("get_calls", timeout=1.0) == []
        assert slow.result() == "slewed"
    assert worker_client._process is process


def test_a_worker_may_take_longer_to_start_than_a_call_may_take() -> None:
    """On a busy computer it would otherwise be killed again and again."""
    client = IndiWorkerClient(worker_target=_slow_worker)
    try:
        assert client.call_sync("get_calls", timeout=1.0) == []
    finally:
        client.stop()


def test_a_worker_that_takes_nothing_is_replaced(monkeypatch: pytest.MonkeyPatch) -> None:
    """It may hang before its first request."""
    monkeypatch.setattr(indi_worker, "_WORKER_START_SECONDS", 1.0)
    client = IndiWorkerClient(worker_target=_deaf_worker)
    try:
        with pytest.raises(HardwareError, match="timed out"):
            client.call_sync("get_calls", timeout=1.0)
        deaf = client._process
        client._worker_target = _dummy_worker_main
        with pytest.raises(HardwareError, match="timed out"):
            client.call_sync("get_calls", timeout=1.0)
        assert client._process is not deaf
        monkeypatch.setattr(indi_worker, "_WORKER_START_SECONDS", 45.0)
        assert client.call_sync("get_calls", timeout=20.0) == []
    finally:
        client.stop()


def test_in_monitor_mode_a_new_worker_is_told_so_and_gets_nothing_else(
    worker_client: IndiWorkerClient,
) -> None:
    """No mount to go on with, and no stop from before."""
    worker_client.call_sync("echo_after_delay", "ready", 0.0, timeout=20.0)
    worker_client._followed_mounts = ("Mount",)
    worker_client.set_commands_allowed(False, False)
    open_stop: Future = Future()
    worker_client._pending["stop"] = open_stop
    worker_client._pending_stops["stop"] = ("stop", "abort_motion", (), {}, 99)
    with pytest.raises(HardwareError, match="timed out"):
        worker_client.call_sync("sleep_forever", timeout=0.5)
    with pytest.raises(HardwareError, match="restarted"):
        open_stop.result(timeout=5.0)
    worker_client.call_sync("echo_after_delay", "ready", 0.5, timeout=20.0)
    assert worker_client.call_sync("get_calls", timeout=20.0) == [("allowed", (False, False))]


def test_control_taken_while_the_worker_starts_is_not_undone() -> None:
    """The starting mode cannot arrive after a change that came later."""
    client = IndiWorkerClient(worker_target=_slow_worker)
    client.set_commands_allowed(False, False)
    first_call = threading.Thread(target=client.call_sync, args=("get_calls",), kwargs={"timeout": 20.0})
    try:
        first_call.start()
        while client._process is None or not client._process.is_alive():
            time.sleep(0.01)
        client.set_commands_allowed(True, True)
        first_call.join(timeout=20.0)
        calls = client.call_sync("get_calls", timeout=20.0)
    finally:
        client.stop()
    assert calls == [("allowed", (False, False)), ("allowed", (True, True))]


def test_a_new_client_keeps_the_mode() -> None:
    """A client that is swapped in after an outage stays in monitor mode."""
    session = RebuildingSession(lambda: MagicMock(stale_client=False, in_monitor_mode=False, has_mount=True))
    first = session._client
    first.in_monitor_mode = first.stale_client = True
    first.has_mount = False
    session._replace_client_if_stale()
    assert session._client is not first
    assert session._client.in_monitor_mode is True
    assert session._client.has_mount is False


def test_a_dead_worker_cannot_end_a_hand_move_and_the_log_says_so(caplog: pytest.LogCaptureFixture) -> None:
    """The mode changes all the same, and no worker is started for it."""
    client = IndiWorkerClient()
    client._followed_mounts = ("Mount",)
    client.set_commands_allowed(False, False)
    assert client._commands_allowed == (False, False)
    assert client._process is None
    assert ["Mount" in record.getMessage() for record in caplog.records] == [True]


@pytest.mark.parametrize(
    ("method", "args", "kwargs", "is_stop"),
    [
        ("abort_motion", (), {}, True),
        ("set_tracking", (False,), {}, True),
        ("set_tracking", (True,), {}, False),
        ("move", ("N", False), {}, True),
        ("move", ("N",), {"start": False}, True),
        ("move", ("STOP",), {}, True),
        ("move", ("N", True), {}, False),
        ("abort_main_exposure", (), {}, True),
        ("park", (), {}, False),
        ("get_status", (), {}, False),
        ("set_property", ("M", "TELESCOPE_ABORT_MOTION", "ABORT", "On"), {}, True),
        ("set_property", ("M", "TELESCOPE_TRACK_STATE", "TRACK_OFF", True), {}, True),
        ("set_property", ("M", "TELESCOPE_TRACK_STATE", "TRACK_ON", "On"), {}, False),
        ("set_property", ("M", "TELESCOPE_MOTION_NS", "MOTION_NORTH", "Off"), {}, True),
        ("set_property", ("M", "EQUATORIAL_EOD_COORD", "RA", 3.0), {}, False),
    ],
)
def test_only_stops_take_the_fast_lane(method: str, args: tuple, kwargs: dict, is_stop: bool) -> None:
    """Each way the drivers call them."""
    assert is_stop_call(method, args, kwargs) is is_stop


def test_a_call_after_stop_fails_without_restarting_the_worker() -> None:
    """Once stopped, the client refuses calls and starts no new worker."""
    client = IndiWorkerClient(worker_target=_dummy_worker_main)
    client.call_sync("echo_after_delay", "start it", 0.0, timeout=10.0)
    client.stop()

    with pytest.raises(HardwareError, match="stopped"):
        client.call_sync("echo_after_delay", "again", 0.0, timeout=10.0)
    assert client._process is None


def test_a_wayfinder_runs_the_simulated_session_in_a_separate_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`Wayfinder(separate_process=True)` starts the worker; `close` stops it.

    The worker is a real spawned process holding `SimulatorIndiInterface`.
    The child reads its configuration from the path in the environment, so
    the test never touches the user's settings.
    """
    from astrometricslib import AppConfiguration
    from wayfindinglib import Wayfinder
    from wayfindinglib.drivers.indi_worker import IndiWorkerProxy

    monkeypatch.setenv("ASTROMETRICS_CONFIG_PATH", str(tmp_path / "astrometrics.config.toml"))
    wayfinder = Wayfinder(AppConfiguration(), simulated=True, separate_process=True)
    context = wayfinder.observatory._context
    assert context._worker_client is None  # nothing starts until INDI is needed
    try:
        assert hardware_operations.connect(wayfinder.observatory.equipment._context) is None
        assert isinstance(context.driver, IndiWorkerProxy)
        assert context._worker_client._process.is_alive()
        assert "RA" in wayfinder.observatory._driver.status
    finally:
        wayfinder.close()
    assert context._worker_client is None


def test_close_without_a_worker_does_nothing_and_can_repeat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`close` is safe when no worker was ever started."""
    from astrometricslib import AppConfiguration
    from wayfindinglib import Wayfinder

    monkeypatch.setenv("ASTROMETRICS_CONFIG_PATH", str(tmp_path / "astrometrics.config.toml"))
    wayfinder = Wayfinder(AppConfiguration(), simulated=True, separate_process=True)

    wayfinder.close()
    wayfinder.close()


def test_the_worker_exits_when_the_backend_closes_its_lifeline() -> None:
    """Cutting the lifeline ends a worker whose parent id has not changed."""
    client = IndiWorkerClient(worker_target=_dummy_worker_main)
    client.call_sync("echo_after_delay", "start it", 0.0, timeout=10.0)
    process = client._process
    client._lifeline_writer.close()
    process.join(timeout=10.0)
    assert not process.is_alive()
    client.stop()


def test_the_lifeline_is_not_inherited_by_a_program_this_process_runs() -> None:
    """The write end closes on exec, which is what ends a worker at restart."""
    client = IndiWorkerClient(worker_target=_dummy_worker_main)
    client.call_sync("echo_after_delay", "start it", 0.0, timeout=10.0)
    try:
        # A connection holds a file number on Linux and a handle on Windows.
        is_inherited = os.get_handle_inheritable if sys.platform == "win32" else os.get_inheritable
        assert not is_inherited(client._lifeline_writer.fileno())
    finally:
        client.stop()


def test_the_worker_closes_the_session_callbacks_when_it_stops() -> None:
    """The session ignores late updates from the moment the worker returns."""
    from wayfindinglib.drivers.indi_worker import _close_session_callbacks

    class _Session:
        """A session that records that its callbacks were closed."""

        closed = False

        def close_callbacks(self) -> None:
            """Record the call."""
            self.closed = True

    session = _Session()
    _close_session_callbacks(session)
    assert session.closed
    _close_session_callbacks(None)
    _close_session_callbacks(object())


@pytest.mark.parametrize(("followed", "swaps"), [(("Mount",), 1), ((), 0)])
def test_a_lost_connection_is_made_again_while_a_mount_is_followed(
    followed: tuple[str, ...], swaps: int
) -> None:
    """Without a request from the app; otherwise the app decides when."""
    clients: list[MagicMock] = []

    def build() -> MagicMock:
        """Build a client whose server is gone.

        Returns
        -------
        client : `unittest.mock.MagicMock`
            The client.
        """
        client = MagicMock(stale_client=False)
        client.isServerConnected.return_value = False
        client.motion_watch.followed.return_value = followed
        client.connection_manager.can_attempt_reconnect.return_value = True
        clients.append(client)
        return client

    session = RebuildingSession(build)
    session.keep_watch_connected()

    assert len(clients) == 1 + swaps
    assert sum(client.connect_to_server.call_count for client in clients) == swaps
