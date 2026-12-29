"""Purpose: Test the alert for pictures taken through the wrong filter.

Description: `WrongFilterWatch` is fed with frame records, as they arrive in
the library, and with what the session is taking.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

from backend.services.infrastructure.astrometrics_service import AstrometricsService
from backend.services.observatory.telescope_service import TelescopeService
from backend.services.observatory.wrong_filter_watch import LOOK_SECONDS, WrongFilterWatch

START = datetime(2026, 12, 25, 3, 0, tzinfo=UTC)
TAKING = ("Aldebaran", ("SPEC",), (5.0,))


def _frame(name: str, seconds: float, exposure_s: float = 5.0) -> SimpleNamespace:
    """Make a frame record.

    Returns
    -------
    frame : `SimpleNamespace`
        The parts that the watch reads.
    """
    capture = SimpleNamespace(
        filter=SimpleNamespace(name=name),
        started_at=START + timedelta(seconds=seconds),
        exposure_s=exposure_s,
    )
    return SimpleNamespace(capture=capture)


class Night:
    """A watch over a list of frames that grows."""

    def __init__(self) -> None:
        """Start before the first picture."""
        self.frames: list = []
        self.seconds = 0.0
        self.watch = WrongFilterWatch(
            lambda target: self.frames, clock=lambda: self.seconds, now=lambda: START
        )

    def look(self, taking: tuple | None = TAKING) -> list:
        """Let time pass and ask for the alerts.

        Returns
        -------
        alerts : `list` of `dict`
            The alerts.
        """
        self.seconds += LOOK_SECONDS
        return self.watch.alerts(taking)


def test_the_alert_stands_until_a_right_picture_arrives() -> None:
    """One id for each occurrence, from its first wrong picture."""
    night = Night()
    assert night.look() == []

    night.frames.append(_frame("L", 10))
    first = night.look()
    night.frames.append(_frame("L", 20))

    assert night.look() == first
    assert first[0]["kind"] == "wrong_filter"
    assert first[0]["message"] == "Aldebaran is being taken through L, not SPEC."
    assert first[0]["id"] == f"wrong_filter:Aldebaran:{int((START + timedelta(seconds=10)).timestamp())}"
    night.frames.append(_frame("SPEC", 30))
    assert night.look() == []
    night.frames.append(_frame("L", 40))
    assert night.look()[0]["id"] != first[0]["id"]


def test_the_next_target_and_the_end_take_it_down() -> None:
    """It is true of one target of one session."""
    night = Night()
    night.look()
    night.frames.append(_frame("L", 10))
    assert night.look()

    assert night.look(("M 81", ("L",), (30.0,))) == []
    assert night.look(None) == []


def test_pictures_from_before_the_target_began_do_not_count() -> None:
    """An earlier run of the night is not this one."""
    night = Night()
    night.frames.append(_frame("L", -3600))

    assert night.look() == []


def test_both_alerts_are_published_together() -> None:
    """The poll sends lost guiding and the wrong filter in one list."""
    state = AstrometricsService(socket_manager=None)
    service = TelescopeService(wayfinder=MagicMock(), astrometrics_service=state)
    service.get_status = MagicMock(return_value={"connection_status": "Connected"})
    service._guiding_watch = MagicMock()
    service._guiding_watch.alerts.return_value = [{"id": "g", "kind": "guiding_lost"}]
    night = Night()
    night.look()
    night.frames.append(_frame("L", 10))
    service.set_filter_alerts(night.look)

    service.poll()

    assert [alert["kind"] for alert in state.get_state()["alerts"]] == ["guiding_lost", "wrong_filter"]


def test_a_picture_for_aligning_is_not_judged() -> None:
    """2026-12-24: a 3 s picture through L raised it before the spectra."""
    night = Night()
    night.frames.append(_frame("L", 10, exposure_s=3.0))
    assert night.look() == []
    night.frames.append(_frame("L", 200))
    assert len(night.look()) == 1
