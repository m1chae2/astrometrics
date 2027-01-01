"""Purpose: Test the alert for a mount axis that stopped while it should track.

Description: The guide readings are made here: a star that slides at the speed
of the sky for a standing RA axis, and DEC corrections that do nothing for a
standing DEC axis. How a real guider behaves while an axis stands needs the
full simulator.
"""

import math
from typing import Any

import pytest

from backend.services.observatory.axis_stop_watch import SIDEREAL_ARCSEC_PER_SECOND, AxisStopWatch
from backend.tests.test_device_loss_watch import _GuidedNight

_STEP = 3.0
"""Seconds between two readings."""

_RA_WORDS = "RA has stopped tracking"
_DEC_WORDS = "DEC has stopped tracking"


class _Night:
    """A tracking mount with a guider, on one fake clock."""

    def __init__(self, dec: str = "+00 00 00", tracking: str = "Tracking") -> None:
        """Start with a minute of good guiding."""
        self.now = 1_800_000_000.0
        self.status: dict[str, Any] = {"tracking_status": tracking, "dec": dec}
        self.history: list[dict[str, float]] = []
        self.watch = AxisStopWatch(clock=lambda: self.now)
        self.ra = self.dec = 0.0
        self.guide(20)

    def reading(self, ra: float, dec: float, dec_pulse_ms: float = 0.0) -> list[str]:
        """Add one reading and poll.

        Returns
        -------
        messages : `list` [`str`]
            The words of the alerts raised now.
        """
        self.now += _STEP
        self.ra, self.dec = ra, dec
        measured = {"time": self.now, "dra": ra, "ddec": dec, "pulse_dec": dec_pulse_ms, "snr": 20.0}
        self.history = [*self.history[-60:], measured]
        return self.look()

    def look(self) -> list[str]:
        """Poll once.

        Returns
        -------
        messages : `list` [`str`]
            The words of the alerts raised now.
        """
        self.watch.observe({**self.status, "guiding_history": list(self.history)})
        return [alert["message"] for alert in self.watch.instead_of([])]

    def guide(self, count: int) -> list[str]:
        """Guide well for some readings.

        Returns
        -------
        messages : `list` [`str`]
            The words of the alerts raised now.
        """
        for place in range(count):
            said = self.reading(0.6 * (-1) ** place, -0.4 * (-1) ** place, 80.0 * (-1) ** place)
        return said

    def slide(self, count: int, share: float = 1.0, declination: float = 0.0, way: float = 1.0) -> list[str]:
        """Let the star slide away at a share of the speed of the sky.

        Returns
        -------
        messages : `list` [`str`]
            The words of the alerts raised now.
        """
        speed = share * SIDEREAL_ARCSEC_PER_SECOND * math.cos(math.radians(declination))
        for _ in range(count):
            said = self.reading(self.ra + way * speed * _STEP, 0.3)
        return said

    def push_dec(
        self, count: int, error: float = 20.0, pulse_ms: float = 2000.0, gain: float = 0.0
    ) -> list[str]:
        """Correct DEC one way, each correction taking `gain` off the error.

        Returns
        -------
        messages : `list` [`str`]
            The words of the alerts raised now.
        """
        for place in range(count):
            said = self.reading(0.5 * (-1) ** place, max(error - gain * place, 0.2), pulse_ms)
        return said


@pytest.mark.parametrize("way", [1.0, -1.0], ids=["one way", "the other"])
@pytest.mark.parametrize("share", [1.0, 0.65], ids=["at sky speed", "slowed by corrections"])
def test_a_star_that_slides_at_the_speed_of_the_sky_is_a_standing_ra_axis(way: float, share: float) -> None:
    """Two readings in a row tell it, whichever way the sign runs."""
    night = _Night()
    assert night.slide(1, share=share, way=way) == []

    assert night.slide(1, share=share, way=way) == [_RA_WORDS]


def test_the_slide_is_slower_far_from_the_equator() -> None:
    """At 60 degrees the sky turns half as fast."""
    night = _Night(dec="+60 00 00")

    assert night.slide(4, declination=60.0) == [_RA_WORDS]


@pytest.mark.parametrize(
    ("dec", "tracking", "share"),
    [
        ("+00 00 00", "Tracking", 0.2),
        ("+00 00 00", "Tracking", 3.0),
        ("+80 00 00", "Tracking", 1.0),
        ("+00 00 00", "Slewing", 1.0),
        ("+00 00 00", "Idle", 1.0),
    ],
    ids=["a slow drift", "a jump", "near the pole", "while slewing", "not tracking"],
)
def test_other_movements_are_not_a_standing_axis(dec: str, tracking: str, share: float) -> None:
    """Only the speed of the sky counts, on a mount that says it tracks."""
    night = _Night(dec=dec, tracking=tracking)

    assert night.slide(6, share=share, declination=float(dec.split()[0])) == []


def test_a_dither_is_not_a_standing_axis() -> None:
    """One jump, then the error shrinks."""
    night = _Night()

    for error in (40.0, 20.0, 9.0, 3.0, 0.8):
        assert night.reading(error, 0.3) == []


def test_the_alert_lasts_until_the_star_follows_again() -> None:
    """A new lock on the star while the axis stands does not end it."""
    night = _Night()
    night.slide(4)

    # The guider takes the star again where it now is, and it slides on.
    assert night.reading(0.0, 0.3) == [_RA_WORDS]
    assert night.slide(5) == [_RA_WORDS]
    for place in range(5):
        said = night.reading(0.5 * (-1) ** place, 0.3)
    assert said == [_RA_WORDS]
    assert night.guide(1) == []


def test_dec_corrections_with_no_effect_are_a_standing_axis() -> None:
    """One way, for longer than the play in the gears takes."""
    night = _Night()
    assert night.push_dec(7) == []

    assert night.push_dec(1) == [_DEC_WORDS]
    assert night.guide(6) == []


@pytest.mark.parametrize(
    "pushes",
    [
        {"gain": 2.0},
        {"pulse_ms": 500.0},
        {"error": 3.0},
    ],
    ids=["the error comes back", "not yet past the play", "a small error"],
)
def test_dec_corrections_that_may_still_work_are_not_told(pushes: dict[str, float]) -> None:
    """Play in the gears is crossed first, and working corrections shrink."""
    night = _Night()

    assert night.push_dec(12, **pushes) == []


def test_corrections_both_ways_are_not_a_standing_axis() -> None:
    """A wobble turns round."""
    night = _Night()

    for place in range(14):
        assert night.reading(0.4, 8.0, 2000.0 * (-1) ** place) == []


def test_readings_worked_out_from_pulses_show_nothing() -> None:
    """With PHD2 out of reach, the mount's own pulses are no measurement."""
    night = _Night()

    for _ in range(12):
        night.now += _STEP
        estimate = {"time": night.now, "dra": 0.0, "ddec": 20.0, "pulse_dec": 2000.0, "snr": None}
        night.history = [*night.history, estimate]
        assert night.look() == []


@pytest.mark.parametrize("why", ["parked", "silence"])
def test_a_parked_mount_and_a_long_silence_end_the_alert(why: str) -> None:
    """Old readings do not raise it again."""
    night = _Night()
    night.slide(4)
    if why == "parked":
        night.status["tracking_status"] = "Parked"
    else:
        night.now += 600.0

    assert night.look() == []
    night.status["tracking_status"] = "Tracking"
    assert night.look() == []


def test_old_readings_raise_nothing() -> None:
    """A guider that stopped long ago says nothing about now."""
    night = _Night(tracking="Slewing")
    night.slide(4)
    night.now += 120.0
    night.status["tracking_status"] = "Tracking"

    assert night.look() == []


@pytest.mark.parametrize("tracking", ["Idle", "Slewing"])
def test_a_slide_while_the_mount_said_it_did_not_track_is_not_told_later(tracking: str) -> None:
    """Tracking off explains it; it is no axis that stands."""
    night = _Night()
    night.status["tracking_status"] = tracking
    assert night.slide(6) == []

    night.status["tracking_status"] = "Tracking"

    assert night.look() == []
    assert night.reading(night.ra, night.dec) == []


def test_it_takes_the_place_of_guiding_lost_and_of_the_guiders_warning() -> None:
    """One trouble, told once; other alerts of guiding come back later."""
    night = _Night()
    night.slide(4)
    lost = {"id": "guiding_lost:1", "kind": "guiding_lost", "message": "Guiding lost.", "since": ""}

    assert [alert["message"] for alert in night.watch.instead_of([lost])] == [_RA_WORDS]
    assert night.watch.is_told({"code": "ra_correction", "since": night.now})
    assert not night.watch.is_told({"code": "dec_correction", "since": night.now})

    warned_at = night.now
    night.guide(8)
    assert night.watch.instead_of([lost]) == []
    assert night.watch.is_told({"code": "ra_correction", "since": warned_at})
    night.now += 200.0
    assert not night.watch.is_told({"code": "ra_correction", "since": night.now})
    later = {**lost, "id": "guiding_lost:2"}
    assert night.watch.instead_of([later]) == [later]


def test_the_poll_raises_it_with_the_kind_of_guiding_lost(monkeypatch: pytest.MonkeyPatch) -> None:
    """The desktop app and the phone treat it as they treat lost guiding."""
    night = _GuidedNight(monkeypatch)
    night.run(30)
    readings = iter(range(1, 8))

    def sliding() -> dict[str, Any]:
        """Give one more reading of a star that slides.

        Returns
        -------
        guiding : `dict`
            As the guiding service gives it.
        """
        slid = {"time": night.now, "dra": 25.0 * next(readings), "ddec": 0.1, "snr": 20.0}
        night.history = [*night.history, slid]
        return {"history": list(night.history), "state": "guiding", "warnings": []}

    night.guiding = False
    night.service._guiding_service.get_status = sliding
    night.service._axis_watch = AxisStopWatch(clock=lambda: night.now)

    raised = night.run(12)

    assert [(kind, message) for _id, kind, message in raised] == [("guiding_lost", _RA_WORDS)]


def test_dec_is_not_judged_while_the_ra_axis_stands() -> None:
    """A star that slides away spoils the DEC corrections too: one trouble."""
    night = _Night()
    night.slide(3)

    error, ra = 20.0, night.ra
    for _ in range(12):
        ra += SIDEREAL_ARCSEC_PER_SECOND * _STEP
        said = night.reading(ra, error, 2000.0)

    assert said == [_RA_WORDS]
