"""Purpose: Test the measurement of new frames and its event.

Description: The service has the library measure new frames on a thread and
sends the ``quality:measured`` event. The sync service hands it the summaries
of what a sync measured, and the event comes from those. The tests use
stand-ins for the science library and the socket manager.
"""

import threading
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from astrometricslib import FrameRecord, Target
from astrometricslib.exceptions import StorageError
from backend.services.infrastructure import thread_management
from backend.services.infrastructure.sync_service import SyncService
from backend.services.processing.quality_measurement_service import QualityMeasurementService


class _Sockets:
    """A stand-in socket manager that records the events it is given."""

    def __init__(self) -> None:
        """Start with no events."""
        self.events: list[tuple[str, dict]] = []
        self.sent = threading.Event()

    def broadcast_ui_event_sync(self, action: str, payload: dict | None = None) -> None:
        """Record one event and wake a waiting test."""
        self.events.append((action, payload or {}))
        self.sent.set()


def _service(add: Any, sockets: _Sockets) -> QualityMeasurementService:
    """Build the service over a stand-in library.

    Parameters
    ----------
    add : `~collections.abc.Callable`
        Stands in for ``targets.frames.add``.
    sockets : `_Sockets`
        The stand-in socket manager.

    Returns
    -------
    service : `QualityMeasurementService`
        The service.
    """
    targets = SimpleNamespace(
        get=lambda target_id, refresh=False: Target(id=target_id), frames=SimpleNamespace(add=add)
    )
    return QualityMeasurementService(SimpleNamespace(targets=targets), sockets)


def _wait_until_idle() -> None:
    """Wait for the service's background thread to finish."""
    for thread in threading.enumerate():
        if thread.name.startswith("quality-"):
            thread.join(timeout=5.0)


@pytest.mark.parametrize("measured", [0, 2])
def test_new_frames_are_measured_and_announced(measured: int) -> None:
    """The library adds them, which measures them. No frame, no event."""
    sockets = _Sockets()
    calls: list[tuple[str, list[str]]] = []

    def add(target: Target, paths: list[str]) -> list[FrameRecord]:
        """Record the call and give the measured frames.

        Returns
        -------
        frames : `list` [`FrameRecord`]
            Frames of one night.
        """
        calls.append((target.id, paths))
        started = datetime(2026, 10, 14, 4, tzinfo=UTC)
        return [FrameRecord(path=path, capture={"started_at": started}) for path in paths[:measured]]

    _service(add, sockets).start_measuring("M 13", ["/f/a.fits", "/f/b.fits"])
    _wait_until_idle()

    assert calls == [("M 13", ["/f/a.fits", "/f/b.fits"])]
    assert [event for event, _payload in sockets.events] == ["quality:measured"] * bool(measured)
    for _event, payload in sockets.events:
        assert (payload["target_id"], payload["frames_measured"]) == ("M 13", 2)
        assert len(payload["observing_night_ids"]) == 1


def test_a_failed_measurement_is_logged_and_sends_no_event() -> None:
    """A library error ends the thread quietly."""

    def fail(_target: Target, _paths: list[str]) -> None:
        """Raise a storage error.

        Raises
        ------
        StorageError
            Always.
        """
        raise StorageError("database is locked")

    sockets = _Sockets()
    _service(fail, sockets).start_measuring("M 13", ["/f/a.fits"])
    _wait_until_idle()

    assert sockets.events == []


def _summary(target_id: str = "M 13", frames_measured: int = 3) -> dict[str, Any]:
    """Build a measurement summary as the frame sync returns it.

    Returns
    -------
    summary : `dict` [`str`, `Any`]
        A summary of ``observatory.remote``.
    """
    return {
        "target_id": target_id,
        "frames_measured": frames_measured,
        "observing_night_ids": ["2026-10-12", "2026-10-13"],
    }


def test_announcing_summaries_sends_one_event_per_summary_that_measured_frames() -> None:
    """The event carries the run's own counts; an empty run sends nothing."""
    sockets = _Sockets()
    service = _service(None, sockets)

    service.announce_summaries([_summary(), _summary("M 57", frames_measured=0)])

    assert sockets.events == [
        (
            "quality:measured",
            {
                "target_id": "M 13",
                "frames_measured": 3,
                "observing_night_ids": ["2026-10-12", "2026-10-13"],
            },
        )
    ]


def test_announcing_nothing_sends_nothing() -> None:
    """A calibration folder sync returns no summaries and announces nothing."""
    sockets = _Sockets()
    _service(None, sockets).announce_summaries([])
    assert sockets.events == []


class _Remote:
    """A stand-in `observatory.remote` whose frame sync can fail."""

    def __init__(self, fail: bool = False, measurements: list | None = None) -> None:
        """Choose whether the sync raises, and what it returns."""
        self.fail = fail
        self.measurements = measurements if measurements is not None else []

    def download_frames(
        self, target: object = None, kind: str | None = None, dry_run: bool = False
    ) -> SimpleNamespace:
        """Finish, or fail.

        Returns
        -------
        result : `types.SimpleNamespace`
            A successful sync with the measurement summaries.

        Raises
        ------
        OSError
            When the stand-in was told to fail.
        """
        if self.fail:
            raise OSError("link down")
        return SimpleNamespace(success=True, measurements=self.measurements)


class _Announcer:
    """A stand-in announcer that records its calls and can fail."""

    def __init__(self, fail: bool = False) -> None:
        """Choose whether the announcement raises."""
        self.fail = fail
        self.calls: list[list[dict]] = []

    def announce_summaries(self, summaries: Iterable[Mapping[str, Any]]) -> None:
        """Record the call, or fail.

        Raises
        ------
        RuntimeError
            When the stand-in was told to fail.
        """
        self.calls.append(list(summaries))
        if self.fail:
            raise RuntimeError("socket gone")


def _run_sync(target_id: str, remote: _Remote, announcer: _Announcer) -> None:
    """Run a sync to its end through the service.

    Parameters
    ----------
    target_id : `str`
        The target to sync.
    remote : `_Remote`
        The stand-in remote.
    announcer : `_Announcer`
        The stand-in announcer.
    """
    service = SyncService(SimpleNamespace(remote=remote), measurement_announcer=announcer)
    service.start_sync(target_id)
    thread_management._syncing[target_id].join(timeout=5.0)


def test_a_finished_sync_announces_the_summaries_the_sync_returned() -> None:
    """The announcement comes from the sync's own measurement summaries."""
    announcer = _Announcer()
    summaries = [_summary()]

    _run_sync("M 13", _Remote(measurements=summaries), announcer)

    assert announcer.calls == [summaries]


def test_a_sync_that_measured_nothing_announces_nothing() -> None:
    """No summaries (a calibration folder, or no new frames) means no call."""
    announcer = _Announcer()

    _run_sync("Dark", _Remote(), announcer)

    assert announcer.calls == []


def test_a_failed_announcement_never_breaks_the_sync() -> None:
    """The announcement error is logged; the sync thread ends normally."""
    announcer = _Announcer(fail=True)

    _run_sync("M 14", _Remote(measurements=[_summary("M 14")]), announcer)

    assert len(announcer.calls) == 1


def test_a_failed_sync_announces_nothing() -> None:
    """If the copy failed there is no measurement to announce."""
    announcer = _Announcer()

    _run_sync("M 15", _Remote(fail=True), announcer)

    assert announcer.calls == []
