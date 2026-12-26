"""Purpose: Unit tests for PHD2GuidingService.

Description: Verifies the guiding_service contract (poll_external_telemetry/
get_status) and drain_guiding_samples against a fake PHD2Client, so no real
PHD2 connection is needed.
"""

import json
import socket
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from wayfindinglib.drivers.phd2.phd2_client import PHD2Client
from wayfindinglib.drivers.phd2.phd2_guiding_service import PHD2GuidingService


class FakeClient:
    """A fake PHD2Client yielding a fixed list of events once, then idling."""

    def __init__(self, events: list[dict[str, Any]]) -> None:
        self._events = events

    def events(self, stop_event: threading.Event | None = None) -> Iterator[dict[str, Any]]:
        """Yield the fixed event list once, then idle until stopped.

        Yields
        ------
        event : `dict`
            Each fixed event from ``self._events``, in order.
        """
        for event in self._events:
            if stop_event is not None and stop_event.is_set():
                return
            yield event
        while stop_event is not None and not stop_event.is_set():
            time.sleep(0.01)


def _wait_until(condition: Callable[[], object], timeout_seconds: float = 2.0) -> bool:
    """Poll condition() until it's truthy or timeout_seconds elapses.

    Returns
    -------
    succeeded : `bool`
        `True` if ``condition()`` became truthy before the timeout.
    """
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return False


def test_poll_external_telemetry_starts_background_thread_and_accumulates_samples() -> None:
    """Verify poll_external_telemetry starts the thread and updates get_status.

    Confirms the background polling thread accumulates a guiding
    sample from the fake client and that get_status subsequently
    reflects it.
    """
    events = [
        {
            "Event": "GuideStep",
            "Timestamp": 1000.0,
            "RADistanceRaw": 0.3,
            "DECDistanceRaw": 0.1,
            "RADuration": 80,
            "RADirection": "East",
            "DECDuration": 40,
            "DECDirection": "North",
            "SNR": 25.0,
        },
        {"Event": "Settling"},
    ]
    service = PHD2GuidingService(FakeClient(events), pixel_scale=lambda: 6.39)
    service.poll_external_telemetry()

    assert _wait_until(lambda: len(service.get_status()["history"]) == 1)
    status = service.get_status()
    assert status["history"][0]["raPulse"] == pytest.approx(80.0)
    assert status["history"][0]["raDrift"] == pytest.approx(0.3 * 6.39)
    service.stop()


def test_without_a_known_scale_nothing_is_shown() -> None:
    """Pixels are not arcseconds, so an unknown scale gives no samples."""
    step = {"Event": "GuideStep", "Timestamp": 1.0, "RADistanceRaw": 1.0, "DECDistanceRaw": 0.0}
    service = PHD2GuidingService(FakeClient([{"Event": "Version"}, step]), pixel_scale=lambda: None)
    service.poll_external_telemetry()
    assert not _wait_until(lambda: service.get_status()["history"], timeout_seconds=0.3)
    service.stop()


def test_drain_guiding_samples_returns_and_clears_accumulated_samples() -> None:
    """Verify drain_guiding_samples returns and clears samples.

    Confirms the returned list holds real GuidingSample objects
    matching the accumulated telemetry, and that the service's
    internal history is emptied afterward.
    """
    events = [
        {
            "Event": "GuideStep",
            "Timestamp": 1000.0,
            "RADistanceRaw": 0.0,
            "DECDistanceRaw": 0.0,
            "RADuration": 10,
            "RADirection": "East",
        },
    ]
    service = PHD2GuidingService(FakeClient(events), pixel_scale=lambda: 6.39)
    service.poll_external_telemetry()

    assert _wait_until(lambda: len(service.get_status()["history"]) == 1)
    drained = service.drain_guiding_samples()
    assert len(drained) == 1
    assert drained[0].time == pytest.approx(1000.0)
    assert service.get_status() == {"history": []}
    service.stop()


def test_get_status_returns_empty_history_before_any_events() -> None:
    """Verify get_status is safe before poll_external_telemetry runs.

    Confirms calling get_status on a freshly constructed service
    returns an empty history rather than raising.
    """
    service = PHD2GuidingService(FakeClient([]))
    assert service.get_status() == {"history": []}


def test_stop_waits_for_the_reader_thread_to_end() -> None:
    """stop() returns only once the reader thread has ended."""
    service = PHD2GuidingService(FakeClient([]))
    service.poll_external_telemetry()
    assert service.is_running()

    started_at = time.monotonic()
    assert service.stop() is True

    assert not service.is_running()
    assert time.monotonic() - started_at < 0.5


def test_a_poll_after_stop_starts_the_reader_again() -> None:
    """stop() is a pause: the driver's next read starts the reader again."""
    service = PHD2GuidingService(FakeClient([]))
    service.poll_external_telemetry()
    service.stop()

    service.poll_external_telemetry()

    assert service.is_running()
    service.close()


def test_close_stops_the_reader_for_good() -> None:
    """After close(), polls no longer start the reader thread."""
    service = PHD2GuidingService(FakeClient([]))
    service.poll_external_telemetry()

    assert service.close() is True
    service.poll_external_telemetry()

    assert not service.is_running()


def test_polls_at_the_same_moment_start_only_one_reader() -> None:
    """Several threads polling at once must not each start a reader."""
    started: list[threading.Thread] = []
    original_start = threading.Thread.start

    def record_start(thread: threading.Thread) -> None:
        """Note each PHD2 reader thread started."""
        if thread.name == "PHD2Events":
            started.append(thread)
        original_start(thread)

    service = PHD2GuidingService(FakeClient([]))
    barrier = threading.Barrier(8)

    def poll() -> None:
        """Wait for every poller, then poll together."""
        barrier.wait()
        service.poll_external_telemetry()

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(threading.Thread, "start", record_start)
        pollers = [threading.Thread(target=poll) for _ in range(8)]
        for poller in pollers:
            original_start(poller)
        for poller in pollers:
            poller.join(timeout=5)

    assert len(started) == 1
    service.close()


def test_reading_the_guiding_sends_nothing_to_phd2() -> None:
    """The reader only listens: PHD2 gets no command, not even a question."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        server.settimeout(5.0)
        client = PHD2Client(host="127.0.0.1", port=server.getsockname()[1])
        service = PHD2GuidingService(client, pixel_scale=lambda: 6.39)
        service.poll_external_telemetry()
        connection, _ = server.accept()
        with connection:
            connection.sendall(
                b'{"Event": "GuideStep", "Timestamp": 1.0, "RADistanceRaw": 0.1, "DECDistanceRaw": 0.1}\r\n'
            )
            assert _wait_until(lambda: len(service.drain_guiding_samples()) == 1)
            connection.settimeout(0.3)
            with pytest.raises(TimeoutError):
                connection.recv(1)
            service.close()


def test_stop_guiding_sends_stop_capture_to_phd2() -> None:
    """The real client is used, so a missing method cannot hide in a fake."""
    received: list[str] = []
    server = socket.create_server(("127.0.0.1", 0))

    def answer(connection: socket.socket) -> None:
        """Answer every request of one connection, the events' included."""
        with connection, connection.makefile("rw", encoding="utf-8") as stream:
            for line in stream:
                request = json.loads(line)
                received.append(request["method"])
                stream.write(json.dumps({"jsonrpc": "2.0", "result": 0, "id": request["id"]}) + "\r\n")
                stream.flush()

    def serve() -> None:
        """Accept connections until the server closes."""
        while True:
            try:
                connection, _address = server.accept()
            except OSError:
                return
            threading.Thread(target=answer, args=(connection,), daemon=True).start()

    threading.Thread(target=serve, daemon=True).start()
    service = PHD2GuidingService(PHD2Client("127.0.0.1", server.getsockname()[1]))
    try:
        service.poll_external_telemetry()
        assert _wait_until(service.is_reachable)
        assert service.stop_guiding() is True
    finally:
        service.close()
        server.close()
    assert received == ["stop_capture"]
