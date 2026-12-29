"""Purpose: Unit tests for the backend's thin AlignmentService.

Description: The centering loop itself is `observatory.mount.slew(center=True)`
in the wayfinding library, tested in
`wayfindinglib/observation/execution/test/test_ekos_align.py`. Here the
backend only starts and stops that call on a thread, lists the recorded
attempts in their camelCase form, and parses the coordinate
strings of the ``telescope:alignment_start`` call.
"""

import threading
import time
from datetime import UTC, datetime
from typing import Any
from unittest.mock import MagicMock, create_autospec

import pytest

from astrometricslib.arguments import Page
from astrometricslib.exceptions import ConflictError, InvalidArgumentError, PermissionDeniedError
from backend.services.observatory import alignment_service
from backend.services.observatory.alignment_service import CENTERING_MAX_ITERATIONS, AlignmentService
from wayfindinglib.api.observatory import Observatory
from wayfindinglib.api.observatory.mount import MountControl
from wayfindinglib.api.observatory.performance import EquipmentPerformance
from wayfindinglib.drivers.unsafe_motion import UnsafeMotionError
from wayfindinglib.models.session.equipment_performance import NightPerformance
from wayfindinglib.models.session.telemetry import Alignment, AlignmentAttempt


@pytest.fixture(autouse=True)
def _short_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    """Do not wait for a mount that never moves."""
    monkeypatch.setattr(alignment_service, "START_WAIT_SECONDS", 0.3)


def _night(*attempts: AlignmentAttempt) -> NightPerformance:
    """Make a night with one target and its plate solves.

    Returns
    -------
    night : `NightPerformance`
        The night.
    """
    return NightPerformance(
        night="2026-09-25",
        alignments=[
            Alignment(
                id="a",
                target_name="M 81",
                frame_count=len(attempts),
                rms_ra_arcsec=0.0,
                rms_dec_arcsec=0.0,
                rms_total_arcsec=0.0,
                drift_ra_arcsec_per_min=0.0,
                drift_dec_arcsec_per_min=0.0,
                elapsed_s=0.0,
                attempts=list(attempts),
            )
        ],
    )


def _read(service: AlignmentService) -> list[dict[str, Any]]:
    """Ask for the attempts, and again once the background read is done.

    Returns
    -------
    attempts : `list` [`dict`]
        The attempts.
    """
    service.get_attempts()
    if service._reading_thread is not None:
        service._reading_thread.join(timeout=5.0)
    return service.get_attempts()["alignment_attempts"]


def _autospec_control() -> MagicMock:
    """Build an autospec'd `Observatory` with autospec'd children.

    Returns
    -------
    observatory : `unittest.mock.MagicMock`
        A double that raises `AttributeError` for any method the real
        classes do not have.
    """
    observatory = create_autospec(Observatory, instance=True)
    observatory.mount = create_autospec(MountControl, instance=True)
    observatory.performance = create_autospec(EquipmentPerformance, instance=True)
    observatory.performance.query.return_value = Page(items=(), total=0)
    return observatory


def test_get_attempts_lists_the_newest_night_that_has_any() -> None:
    """Attempts come back camelCase, oldest first, and name no night."""
    observatory = _autospec_control()
    later = AlignmentAttempt(status="aligned", delta_ra_arcsec=3.0, timestamp=200.0, session_id="2026-09-25")
    earlier = AlignmentAttempt(status="warning", delta_ra_arcsec=1.5, delta_dec_arcsec=-2.5, timestamp=100.0)
    pages = [Page(items=(_night(),), total=2, next_offset=1), Page(items=(_night(later, earlier),), total=2)]
    observatory.performance.query.side_effect = lambda limit, offset: pages[offset]
    service = AlignmentService(observatory_api=observatory)

    attempts = _read(service)

    assert [attempt["timestamp"] for attempt in attempts] == [100.0, 200.0]
    assert attempts[0]["delta_ra_arcsec"] == pytest.approx(1.5)
    assert attempts[0]["delta_dec_arcsec"] == pytest.approx(-2.5)
    assert attempts[1]["status"] == "aligned"
    assert attempts[1]["session_id"] is None


def test_the_first_read_does_not_hold_up_the_telescope_status() -> None:
    """While the library works, the last answer is given."""
    observatory = _autospec_control()
    released = threading.Event()
    observatory.performance.query.side_effect = lambda **_: (
        released.wait(timeout=5.0) and Page(items=(), total=0)
    )
    service = AlignmentService(observatory_api=observatory)

    assert service.get_attempts() == {"alignment_attempts": []}

    released.set()
    service._reading_thread.join(timeout=5.0)
    assert not service._is_stale(service._kept_attempts, active=False)


def test_start_then_cancel_alignment_runs_and_stops_the_centering() -> None:
    """The centering call runs on a thread, and cancel stops the mount."""
    observatory = _autospec_control()
    released = threading.Event()
    observatory.mount.slew.side_effect = lambda *args, center=False, **kwargs: (
        released.wait(timeout=5.0) if center else None
    )
    observatory.mount.stop.side_effect = lambda: released.set()
    service = AlignmentService(observatory_api=observatory)

    assert service.start_alignment(target_ra="0h 40m 00s", target_dec="+20d 00m 00s") is True
    assert service.is_active() is True
    assert service.start_alignment(target_ra="1h 00m 00s", target_dec="+20d 00m 00s") is False
    assert service.get_attempts()["alignment_attempts"][-1]["status"] == "solving"

    assert service.cancel_alignment() is True
    assert service.is_active() is False
    (position,), options = observatory.mount.slew.call_args
    assert position.ra.deg == pytest.approx(10.0)
    assert position.dec.deg == pytest.approx(20.0)
    assert options == {"center": True, "max_iterations": CENTERING_MAX_ITERATIONS}


@pytest.mark.parametrize(
    "refusal",
    [
        UnsafeMotionError("The target is too low.", details={"reason": "below_altitude_limit"}),
        ConflictError("The telescope is running a night."),
    ],
)
def test_a_refusal_reaches_the_user(refusal: Exception) -> None:
    """It is raised to the caller, not only logged on the thread."""
    observatory = _autospec_control()
    observatory.mount.slew.side_effect = refusal
    service = AlignmentService(observatory_api=observatory)

    with pytest.raises(type(refusal), match=str(refusal)):
        service.start_alignment(target_ra="0h 40m 00s", target_dec="-80d 00m 00s")

    assert service.is_active() is False
    observatory.mount.slew.assert_called_once()


def test_a_start_returns_when_the_mount_moves(monkeypatch: pytest.MonkeyPatch) -> None:
    """The button does not wait for the centering."""
    monkeypatch.setattr(alignment_service, "START_WAIT_SECONDS", 60.0)
    observatory = _autospec_control()
    observatory.get_status.return_value.mount.tracking_status = "Slewing"
    released = threading.Event()
    observatory.mount.slew.side_effect = lambda *args, **kwargs: released.wait(timeout=30.0)
    service = AlignmentService(observatory_api=observatory)
    began_at = time.monotonic()

    assert service.start_alignment("12h 00m 00s", "+45d 00m 00s") is True

    assert time.monotonic() - began_at < 5.0
    assert service.is_active() is True
    released.set()


def test_a_cancel_during_a_plate_solve_sends_one_stop() -> None:
    """A second one would end the motion the user starts next."""
    observatory = _autospec_control()
    solved = threading.Event()
    observatory.mount.slew.side_effect = lambda *args, center=False, **kwargs: (
        solved.wait(timeout=10.0) if center else None
    )
    service = AlignmentService(observatory_api=observatory)
    service.start_alignment("12h 00m 00s", "+45d 00m 00s")
    threading.Timer(1.5, solved.set).start()

    assert service.cancel_alignment() is True

    observatory.mount.stop.assert_called_once_with()
    assert not service.is_active()


def test_cancel_without_a_run_reports_false() -> None:
    """Cancelling when nothing runs gives `False`; the stop still goes out."""
    observatory = _autospec_control()
    service = AlignmentService(observatory_api=observatory)

    assert service.cancel_alignment() is False
    observatory.mount.stop.assert_called_once_with()


def test_start_alignment_raises_on_unparseable_coordinates() -> None:
    """A coordinate that cannot be read is reported, and nothing starts."""
    observatory = _autospec_control()
    service = AlignmentService(observatory_api=observatory)

    with pytest.raises(InvalidArgumentError):
        service.start_alignment(target_ra="", target_dec="+45d 00m 00s")

    assert service.is_active() is False
    observatory.mount.slew.assert_not_called()


def test_cancel_passes_on_the_librarys_refusal_in_monitor_mode() -> None:
    """Decision U4 lives in the library; the service lets its error through."""
    observatory = _autospec_control()
    observatory.mount.stop.side_effect = PermissionDeniedError("monitor mode")
    service = AlignmentService(observatory_api=observatory)

    with pytest.raises(PermissionDeniedError):
        service.cancel_alignment()


def _kept_read_service() -> tuple[AlignmentService, MagicMock]:
    """Build a service over an observatory whose reads can be counted.

    Returns
    -------
    built : `tuple` [`AlignmentService`, `MagicMock`]
        The service and the performance part of its observatory.
    """
    observatory = _autospec_control()
    return AlignmentService(observatory_api=observatory), observatory.performance


def test_the_attempts_are_read_once_while_nothing_new_is_stored() -> None:
    """Polling with nothing stored reuses the last read."""
    service, performance = _kept_read_service()

    for _ in range(4):
        service.note_last_alignment(datetime(2026, 10, 3, tzinfo=UTC))
        _read(service)

    assert performance.query.call_count == 1


def test_the_attempts_are_read_again_after_a_stored_sync() -> None:
    """A sync or polar alignment stored by another program forces a re-read."""
    service, performance = _kept_read_service()
    _read(service)
    service.note_last_alignment(datetime(2026, 10, 3, tzinfo=UTC))
    _read(service)
    _read(service)

    assert performance.query.call_count == 2


def test_the_attempts_are_read_again_when_a_run_starts_and_ends_and_solving_is_live() -> None:
    """A run re-reads at start, while it runs and at its end."""
    service, performance = _kept_read_service()
    observatory = service._observatory
    released = threading.Event()
    observatory.mount.slew.side_effect = lambda *args, center=False, **kwargs: (
        released.wait(timeout=5.0) if center else None
    )
    _read(service)

    service.start_alignment(target_ra="0h 40m 00s", target_dec="+20d 00m 00s")
    assert service.get_attempts()["alignment_attempts"][-1]["status"] == "solving"
    assert service.get_attempts()["alignment_attempts"][-1]["status"] == "solving"
    reads_while_running = performance.query.call_count
    assert reads_while_running == 3

    released.set()
    service._alignment_thread.join(timeout=5.0)
    assert service.get_attempts()["alignment_attempts"] == []
    assert performance.query.call_count == reads_while_running + 1
    service.get_attempts()
    assert performance.query.call_count == reads_while_running + 1
