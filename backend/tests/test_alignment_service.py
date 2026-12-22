"""Purpose: Unit tests for the backend's thin AlignmentService.

Description: The centering loop itself is `control.mount.slew(center=True)`
in the wayfinding library, tested in
`wayfindinglib/tasks/control_tasks/test/test_centering.py`. Here the
backend only starts and stops that call on a thread, lists the recorded
attempts in their camelCase form, lists the nights through
`review.alignment.query_nights`, and parses the coordinate
strings of the ``telescope:alignment_start`` call.
"""

import threading
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, create_autospec

import pytest

from astrometricslib.arguments import Page
from astrometricslib.exceptions import InvalidArgumentError, PermissionDeniedError
from backend.services.observatory.alignment_service import CENTERING_MAX_ITERATIONS, AlignmentService
from wayfindinglib import ObservatoryControl
from wayfindinglib.api.control.mount import MountControl
from wayfindinglib.api.review import ObservationReview, ReviewAlignment
from wayfindinglib.drivers.unsafe_motion import UnsafeMotionError
from wayfindinglib.models.session.telemetry import AlignmentSessionSummary


class _Logs:
    """A stand-in log database holding two recorded attempts."""

    def get_alignment_attempts(self, limit: int = 100) -> list[dict[str, Any]]:
        """Return the attempts, newest first.

        Returns
        -------
        logs : `list` [`dict` [`str`, `Any`]]
            Two rows.
        """
        return [
            {"status": "aligned", "delta_ra_arcsec": 3.0, "mount_ra": 11.0, "timestamp": 200.0},
            {"status": "warning", "delta_ra_arcsec": 1.5, "delta_dec_arcsec": -2.5, "timestamp": 100.0},
        ]

    def get_polar_alignments(self, session_id: str | None = None, limit: int = 10) -> list[dict[str, Any]]:
        """Return no polar alignment runs.

        Returns
        -------
        runs : `list`
            Always empty.
        """
        return []


def _real_review(records: Any = None) -> ObservationReview:
    """Build a real `ObservationReview`, which groups attempts in plain code.

    Parameters
    ----------
    records : `Any`, optional
        A stand-in for the stored records the review reads.

    Returns
    -------
    review : `ObservationReview`
        Built over a control with a stand-in configuration.
    """
    review = ObservationReview(ObservatoryControl(config=MagicMock()))
    if records is not None:
        review._context._records = records
    return review


def _autospec_control() -> MagicMock:
    """Build an autospec'd `ObservatoryControl` with autospec'd children.

    Returns
    -------
    observatory : `unittest.mock.MagicMock`
        A double that raises `AttributeError` for any method the real
        classes do not have.
    """
    observatory = create_autospec(ObservatoryControl, instance=True)
    observatory.mount = create_autospec(MountControl, instance=True)
    return observatory


def test_get_attempts_lists_recorded_attempts_oldest_first() -> None:
    """Attempts come back camelCase, oldest first; no position, no target."""
    service = AlignmentService(observatory_api=_autospec_control(), review=_real_review(_Logs()))

    live = service.get_attempts()
    attempts = live["alignmentAttempts"]
    assert live["alignmentTargets"] == []

    assert [attempt["timestamp"] for attempt in attempts] == [100.0, 200.0]
    assert attempts[0]["deltaRaArcsec"] == pytest.approx(1.5)
    assert attempts[0]["deltaDecArcsec"] == pytest.approx(-2.5)
    assert attempts[1]["status"] == "aligned"


def test_list_sessions_reads_the_alignment_history() -> None:
    """The nights come from `review.alignment.query_nights`, in camelCase."""
    review = SimpleNamespace(alignment=create_autospec(ReviewAlignment, instance=True))
    night = AlignmentSessionSummary(session_id="2026-09-25", session_date="2026-09-25")
    review.alignment.query_nights.return_value = Page(items=(night,), total=1)
    service = AlignmentService(observatory_api=_autospec_control(), review=review)

    (listed,) = service.list_sessions()
    assert listed["sessionId"] == "2026-09-25"
    review.alignment.query_nights.assert_called_once_with(limit=50)


def test_start_then_cancel_alignment_runs_and_stops_the_centering() -> None:
    """The centering call runs on a thread, and cancel stops the mount."""
    observatory = _autospec_control()
    released = threading.Event()
    observatory.mount.slew.side_effect = lambda *args, center=False, **kwargs: (
        released.wait(timeout=5.0) if center else None
    )
    observatory.mount.stop.side_effect = lambda: released.set()
    service = AlignmentService(observatory_api=observatory, review=_real_review(_Logs()))

    assert service.start_alignment(target_ra="0h 40m 00s", target_dec="+20d 00m 00s") is True
    assert service.is_active() is True
    assert service.start_alignment(target_ra="1h 00m 00s", target_dec="+20d 00m 00s") is False
    assert service.get_attempts()["alignmentAttempts"][-1]["status"] == "solving"

    assert service.cancel_alignment() is True
    assert service.is_active() is False
    (position,), options = observatory.mount.slew.call_args
    assert position.ra_deg == pytest.approx(10.0)
    assert position.dec_deg == pytest.approx(20.0)
    assert options == {"center": True, "max_iterations": CENTERING_MAX_ITERATIONS}


def test_a_refused_first_slew_reaches_the_user_and_starts_nothing() -> None:
    """The refusal is raised to the caller, not only logged on the thread."""
    observatory = _autospec_control()
    observatory.mount.slew.side_effect = UnsafeMotionError(
        "The target is 5.0 degrees below the horizon now.", details={"reason": "below_altitude_limit"}
    )
    service = AlignmentService(observatory_api=observatory)

    with pytest.raises(UnsafeMotionError, match="below the horizon"):
        service.start_alignment(target_ra="0h 40m 00s", target_dec="-80d 00m 00s")

    assert service.is_active() is False
    observatory.mount.slew.assert_called_once()


def test_a_cancel_during_the_first_slew_prevents_the_centering() -> None:
    """The run has no thread yet, but it is already active."""
    observatory = _autospec_control()
    service = AlignmentService(observatory_api=observatory)
    observatory.mount.slew.side_effect = lambda *args, **kwargs: service.cancel_alignment()

    service.start_alignment("12h 00m 00s", "+45d 00m 00s")
    service._alignment_thread.join(timeout=5.0)

    observatory.mount.slew.assert_called_once()
    observatory.mount.stop.assert_called()
    assert not service.is_active()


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
    """Build a service over a review whose reads and polls can be counted.

    Returns
    -------
    built : `tuple` [`AlignmentService`, `MagicMock`]
        The service and the alignment part of its review.
    """
    alignment = MagicMock()
    alignment.query.return_value = SimpleNamespace(attempts=[], targets=[])
    alignment.record_external.return_value = SimpleNamespace(sync_count=0, polar_alignment_recorded=False)
    service = AlignmentService(
        observatory_api=_autospec_control(), review=SimpleNamespace(alignment=alignment)
    )
    return service, alignment


def test_the_attempts_are_read_once_while_nothing_new_is_stored() -> None:
    """Polling with nothing stored reuses the last read."""
    service, alignment = _kept_read_service()

    for _ in range(4):
        service.poll_external_syncs()
        service.get_attempts()

    assert alignment.query.call_count == 1


def test_the_attempts_are_read_again_after_a_stored_sync() -> None:
    """A sync or polar alignment stored by another program forces a re-read."""
    service, alignment = _kept_read_service()
    service.get_attempts()
    alignment.record_external.return_value = SimpleNamespace(sync_count=1, polar_alignment_recorded=False)
    service.poll_external_syncs()
    service.get_attempts()
    service.get_attempts()

    assert alignment.query.call_count == 2


def test_the_attempts_are_read_again_when_a_run_starts_and_ends_and_solving_is_live() -> None:
    """A run re-reads at start, while it runs and at its end."""
    service, alignment = _kept_read_service()
    observatory = service._observatory
    released = threading.Event()
    observatory.mount.slew.side_effect = lambda *args, center=False, **kwargs: (
        released.wait(timeout=5.0) if center else None
    )
    service.get_attempts()

    service.start_alignment(target_ra="0h 40m 00s", target_dec="+20d 00m 00s")
    assert service.get_attempts()["alignmentAttempts"][-1]["status"] == "solving"
    assert service.get_attempts()["alignmentAttempts"][-1]["status"] == "solving"
    reads_while_running = alignment.query.call_count
    assert reads_while_running == 3

    released.set()
    service._alignment_thread.join(timeout=5.0)
    assert service.get_attempts()["alignmentAttempts"] == []
    assert alignment.query.call_count == reads_while_running + 1
    service.get_attempts()
    assert alignment.query.call_count == reads_while_running + 1


def test_the_polar_alignment_is_read_once_until_something_is_stored() -> None:
    """The polar alignment shares the attempts' re-read rules."""
    service, alignment = _kept_read_service()
    alignment.get_polar_alignment.return_value = SimpleNamespace(model_dump=lambda **_: {"status": "idle"})

    for _ in range(4):
        service.poll_external_syncs()
        service.get_attempts()
        assert service.get_polar_alignment() == {"status": "idle"}
    assert alignment.get_polar_alignment.call_count == 1

    alignment.record_external.return_value = SimpleNamespace(sync_count=0, polar_alignment_recorded=True)
    service.poll_external_syncs()
    service.get_polar_alignment()
    service.get_polar_alignment()
    assert alignment.get_polar_alignment.call_count == 2
