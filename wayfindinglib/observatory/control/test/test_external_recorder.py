"""Purpose: Check that another program's alignments are stored as they arrive.

Description: The session leaves a note when Ekos syncs the mount, and a
thread of its own stores the record. The tests let a real INDI property
update into the in-process simulator session, and check that the record is
stored without anybody asking, that a database that hangs holds up neither
the listening thread nor a stop, that the worker process passes its note on
while a stop still gets through, and that closing ends the thread.
"""

import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from astrometricslib import AppConfiguration
from wayfindinglib import Wayfinder
from wayfindinglib.drivers.indi_worker import IndiWorkerClient, IndiWorkerProxy, serve_requests
from wayfindinglib.observatory.control import external_alignment
from wayfindinglib.observatory.control.external_alignment import ExternalRecorder


def _wait_until(is_true: Callable[[], object], seconds: float = 5.0) -> None:
    """Wait for something another thread does.

    Parameters
    ----------
    is_true : `~collections.abc.Callable`
        Says whether it happened.
    seconds : `float`, optional
        Longest wait.
    """
    deadline = time.monotonic() + seconds
    while not is_true():
        assert time.monotonic() < deadline, "it did not happen in time"
        time.sleep(0.01)


def _coordinates(ra_hours: float, dec_deg: float) -> Any:
    """Build the mount's position as an INDI number property.

    Returns
    -------
    vector : `list`
        A list of elements that also answers ``getName``.
    """

    class Vector(list):
        """The elements of one INDI property."""

        def getName(self) -> str:  # ruff: ignore[non-lowercase-function-name] (PyIndi's name)
            """Give the property's name.

            Returns
            -------
            name : `str`
                The mount's position.
            """
            return "EQUATORIAL_EOD_COORD"

        def getDeviceName(self) -> str:  # ruff: ignore[non-lowercase-function-name] (PyIndi's name)
            """Give the device's name.

            Returns
            -------
            name : `str`
                The mount.
            """
            return "Mount"

    return Vector([
        SimpleNamespace(getName=lambda: "RA", getValue=lambda: ra_hours),
        SimpleNamespace(getName=lambda: "DEC", getValue=lambda: dec_deg),
    ])


def _sync_by_ekos(session: Any) -> None:
    """Let the session see what Ekos's plate-solve sync looks like."""
    session.newNumber(_coordinates(10.0, 20.0))
    session._sync_mode_active = True
    session._sync_mode_start_time = time.time()
    session.newNumber(_coordinates(10.0, 20.01))


@pytest.fixture
def wayfinder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Wayfinder]:
    """Build a `Wayfinder` over the in-process simulator session.

    Yields
    ------
    wayfinder : `Wayfinder`
        In control mode, with a recorder that does not wait to gather.
    """
    config_path = tmp_path / "astrometrics.config.toml"
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: config_path)
    config = AppConfiguration()
    config.update_config({"Wayfinding Library": {"path": str(tmp_path / "wayfinding")}})
    wayfinder = Wayfinder(config, simulated=True)
    wayfinder.observatory._context.external_recorder._gather_seconds = 0.0
    wayfinder.observatory.safety.set_mode("control", capabilities=["MOUNT_CONTROL"])
    yield wayfinder
    wayfinder.close()


def test_a_sync_by_ekos_is_stored_when_the_mount_reports_it(wayfinder: Wayfinder) -> None:
    """Nobody asks for it: the record appears by itself."""
    context = wayfinder.observatory._context
    _sync_by_ekos(context.driver)

    _wait_until(lambda: context.records.get_alignment_attempts(limit=5))

    (attempt,) = context.records.get_alignment_attempts(limit=5)
    assert attempt["pointing_error_arcsec"] == pytest.approx(36.0, abs=0.1)
    assert not context.has_guiding_driver, "storing an alignment must not connect to a guider"
    assert wayfinder.observatory.get_status(parts=["mount"]).mount.last_alignment_at is not None


def test_a_hanging_database_holds_up_neither_the_devices_nor_a_stop(
    wayfinder: Wayfinder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The write runs apart, so the next update and STOP go through at once."""
    context = wayfinder.observatory._context
    session = context.driver
    writing, let_go = threading.Event(), threading.Event()

    def hang(attempt: dict[str, Any]) -> None:
        """Stand in for a database that does not answer."""
        writing.set()
        let_go.wait(20.0)

    monkeypatch.setattr(context.records, "record_alignment_attempt", hang)
    stops: list[str] = []
    monkeypatch.setattr(session, "abort_motion", lambda *args, **kwargs: stops.append("stop") or True)
    try:
        _sync_by_ekos(session)
        assert writing.wait(5.0)

        started = time.monotonic()
        session.newNumber(_coordinates(10.0, 20.02))
        wayfinder.observatory.mount.stop()
        elapsed = time.monotonic() - started

        assert not let_go.is_set()
        assert stops == ["stop"]
        assert elapsed < 2.0
    finally:
        let_go.set()


class _WorkerSession:
    """A worker's session whose mount reports a sync, then answers a stop."""

    def __init__(self) -> None:
        """Start with no way to leave a note."""
        self.on_external_record: Callable[[], None] = lambda: None

    def report_sync(self) -> bool:
        """Leave the note a sync leaves.

        Returns
        -------
        reported : `bool`
            Always `True`.
        """
        self.on_external_record()
        return True

    def abort_motion(self, asked: int | None = None) -> bool:
        """Accept a stop.

        Returns
        -------
        stopped : `bool`
            Always `True`.
        """
        return True


def _serve_worker_session(
    testing: bool,
    command_queue: Any,
    result_queue: Any,
    parent_pid: int,
    lifeline: Any = None,
    stop_queue: Any = None,
    commands_allowed: tuple[bool, bool] = (True, True),
) -> None:
    """Run a worker process around `_WorkerSession`."""
    session = _WorkerSession()
    session.on_external_record = lambda: result_queue.put(("external record", None, None))
    serve_requests(session, command_queue, result_queue, parent_pid, lifeline, stop_queue, commands_allowed)


def test_a_note_from_the_worker_process_is_passed_on_and_stops_still_answer() -> None:
    """With the recorder's store hanging, a stop through the worker returns."""
    storing, let_go = threading.Event(), threading.Event()
    recorder = ExternalRecorder(lambda: storing.set() or let_go.wait(20.0), gather_seconds=0.0)
    client = IndiWorkerClient(worker_target=_serve_worker_session, on_external_record=recorder.note)
    try:
        session = IndiWorkerProxy(client)
        assert session.report_sync() is True
        assert storing.wait(5.0)

        started = time.monotonic()
        assert session.abort_motion() is True
        assert time.monotonic() - started < 2.0
        assert not let_go.is_set()
    finally:
        let_go.set()
        recorder.close()
        client.stop()


def test_notes_that_come_together_are_stored_together_and_a_failure_is_survived() -> None:
    """One store for a burst; the next note is still served after an error."""
    stores: list[int] = []

    def store() -> None:
        """Fail the first time.

        Raises
        ------
        OSError
            On the first call.
        """
        stores.append(1)
        if len(stores) == 1:
            raise OSError("disk full")

    recorder = ExternalRecorder(store, gather_seconds=0.05)
    for _ in range(20):
        recorder.note()
    _wait_until(lambda: stores)
    time.sleep(0.2)
    assert len(stores) == 1

    recorder.note()
    _wait_until(lambda: len(stores) == 2)
    recorder.close()
    recorder.close()
    recorder.note()
    assert recorder._thread is not None and not recorder._thread.is_alive()


def test_the_store_leaves_an_unbuilt_guider_alone(wayfinder: Wayfinder) -> None:
    """Fetching the alignments does not build the guiding driver."""
    context = wayfinder.observatory._context
    external_alignment.store_external_records(context)
    assert not context.has_guiding_driver


@pytest.mark.parametrize(("at", "is_stored"), [(90.0, True), (150.0, False), (215.0, False), (230.0, True)])
def test_the_syncs_of_the_apps_own_centering_are_not_stored_again(at: float, is_stored: bool) -> None:
    """It ran from 100 to 200, and stores its tries itself."""
    stored: list[dict[str, Any]] = []
    context = SimpleNamespace(
        has_guiding_driver=False,
        own_alignment=(100.0, 200.0),
        driver=SimpleNamespace(drain_external_syncs=lambda: [{"time": at}], status={}),
        records=SimpleNamespace(record_alignment_attempt=stored.append),
    )

    external_alignment.store_external_records(context)

    assert len(stored) == is_stored
