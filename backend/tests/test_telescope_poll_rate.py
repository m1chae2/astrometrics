"""Purpose: Check how often the telescope is polled while it is offline.

Description: The background loop polls the telescope every 2 s while it
answers and every 10 s while it does not, and the ``telescope:status`` call
reuses the loop's last poll while it is fresh.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from astrometricslib.exceptions import ExternalServiceError
from backend import startup
from backend.services.observatory import telescope_service as telescope_module
from backend.services.observatory.telescope_service import (
    OFFLINE_POLL_SECONDS,
    ONLINE_POLL_SECONDS,
    TelescopeService,
)


def _service(offline: bool) -> TelescopeService:
    """Build a telescope service over a fake Wayfinder.

    Parameters
    ----------
    offline : `bool`
        Whether the fake mount raises the way an unreachable one does.

    Returns
    -------
    service : `TelescopeService`
        The service under test.
    """
    wayfinder = MagicMock()
    if offline:
        wayfinder.observatory.get_status.side_effect = ExternalServiceError("offline", report="status")
    else:
        wayfinder.observatory.get_status.return_value.mount = SimpleNamespace(
            ra_deg=None,
            dec_deg=None,
            altitude_deg=None,
            azimuth_deg=None,
            last_alignment_at=None,
            model_dump=lambda **_: {"connection_status": "Connected"},
        )
        wayfinder.observatory.get_status.return_value.imaging.camera_status = "Idle"
    return TelescopeService(wayfinder=wayfinder)


def test_the_poll_interval_follows_the_last_poll() -> None:
    """Offline polls slow down; the first online poll speeds them up again."""
    service = _service(offline=True)
    assert service.poll_interval_seconds == ONLINE_POLL_SECONDS
    service.get_status()
    assert service.poll_interval_seconds == OFFLINE_POLL_SECONDS

    service.wayfinder.observatory.get_status.side_effect = None
    service.wayfinder.observatory.get_status.return_value.mount = SimpleNamespace(
        ra_deg=None,
        dec_deg=None,
        altitude_deg=None,
        azimuth_deg=None,
        last_alignment_at=None,
        model_dump=lambda **_: {"connection_status": "Connected"},
    )
    service.get_status()
    assert service.poll_interval_seconds == ONLINE_POLL_SECONDS


def test_a_disconnected_mount_answer_counts_as_offline() -> None:
    """A mount that answers ``Disconnected`` is offline, too."""
    service = _service(offline=False)
    service.wayfinder.observatory.get_status.return_value.mount.model_dump = lambda **_: {
        "connection_status": "Disconnected"
    }
    service.get_status()
    assert service.poll_interval_seconds == OFFLINE_POLL_SECONDS


def test_the_status_call_reuses_a_fresh_poll(monkeypatch: pytest.MonkeyPatch) -> None:
    """The status is read again once the last poll is too old."""
    now = [100.0]
    monkeypatch.setattr(telescope_module, "time", SimpleNamespace(monotonic=lambda: now[0]))
    service = _service(offline=False)
    polled = service.get_status()
    mount_status = service.wayfinder.observatory.get_status

    now[0] += ONLINE_POLL_SECONDS - 0.1
    assert service.get_recent_status() == polled
    assert mount_status.call_count == 1

    now[0] += 0.2
    service.get_recent_status()
    assert mount_status.call_count == 2


def test_the_status_call_polls_when_nothing_was_polled_yet() -> None:
    """With no earlier poll, the call polls."""
    service = _service(offline=False)
    service.get_recent_status()
    assert service.wayfinder.observatory.get_status.call_count == 1


def _run_loop(
    monkeypatch: pytest.MonkeyPatch,
    telescope_service: MagicMock,
    iterations: int,
    executor: MagicMock | None = None,
) -> None:
    """Run the telemetry loop for a number of wake-ups on a fake clock.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Replaces the clock, the sleep and the container.
    telescope_service : `MagicMock`
        The service the loop polls.
    iterations : `int`
        Wake-ups to run before the loop is cancelled.
    executor : `MagicMock`, optional
        Reads the observing session.
    """
    now = [0.0]
    sleeps = []
    real_sleep = asyncio.sleep

    async def fake_sleep(seconds: float) -> None:
        """Move the fake clock; stop the loop after enough wake-ups.

        Parameters
        ----------
        seconds : `float`
            The wait the loop asked for.

        Raises
        ------
        asyncio.CancelledError
            After the last wake-up.
        """
        await real_sleep(0)
        sleeps.append(seconds)
        now[0] += seconds
        if len(sleeps) >= iterations:
            raise asyncio.CancelledError

    monkeypatch.setattr(startup, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(startup.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(startup, "publish_running_jobs", MagicMock())
    monkeypatch.setattr(
        startup,
        "container",
        SimpleNamespace(
            initialized=True, telescope_service=telescope_service, target_imaging_executor=executor
        ),
    )
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(startup.periodic_telemetry_loop())
    assert all(seconds == startup.JOBS_POLL_SECONDS for seconds in sleeps)


def test_the_loop_polls_every_wake_up_while_online(monkeypatch: pytest.MonkeyPatch) -> None:
    """Online, the telescope and the jobs are both read every 2 s."""
    telescope_service = MagicMock(poll_interval_seconds=ONLINE_POLL_SECONDS)
    _run_loop(monkeypatch, telescope_service, iterations=6)
    assert telescope_service.poll.call_count == 6
    assert startup.publish_running_jobs.call_count == 6


def test_the_loop_polls_the_telescope_less_often_while_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """Offline, the jobs are read every 2 s and the telescope every 10 s."""
    telescope_service = MagicMock(poll_interval_seconds=OFFLINE_POLL_SECONDS)
    _run_loop(monkeypatch, telescope_service, iterations=11)
    assert startup.publish_running_jobs.call_count == 11
    assert telescope_service.poll.call_count == 3


def test_the_night_is_followed_while_the_telescope_cannot_be_read(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A failing telescope poll does not stop the reads of the session.

    On 2026-12-26 a parked mount reported a declination past the pole. Every
    poll failed, so the end of the night's darks was never seen.
    """
    telescope_service = MagicMock(poll_interval_seconds=ONLINE_POLL_SECONDS)
    telescope_service.poll.side_effect = ValueError("Latitude angle must be within -90 and 90")
    executor = MagicMock()
    _run_loop(monkeypatch, telescope_service, iterations=6, executor=executor)
    assert telescope_service.poll.call_count == 6
    assert executor.get_status.call_count >= 3
    assert caplog.text.count("The telescope could not be read") == 1
