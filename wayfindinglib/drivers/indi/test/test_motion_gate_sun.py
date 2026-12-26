"""Purpose: Tests of what the motion gate and the watch do near the Sun.

Description: The mount, the site and the clock are made up: it is a June
morning at 48 degrees north and 11 degrees east, whatever the hour of the
test. The Sun stands about two hours before the meridian.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from astropy.time import Time

from astrometricslib import AppConfiguration
from wayfindinglib.astronomy.sun_zone import sun_direction
from wayfindinglib.drivers.indi import motion_gate
from wayfindinglib.drivers.indi.motion_watch import MotionWatch
from wayfindinglib.drivers.indi.mount_writes import PendingWrite
from wayfindinglib.drivers.indi.pyindi_compatibility import PyIndi
from wayfindinglib.drivers.indi.test import motion_gate_support as support
from wayfindinglib.drivers.unsafe_motion import UnsafeMotionError, UnsafeMotionReason

MORNING = datetime(2026, 6, 21, 9, 18, tzinfo=UTC)
NIGHT = datetime(2026, 6, 21, 23, 18, tzinfo=UTC)
SITE = {"latitude": 48.0, "longitude": 11.0, "elevation": 500.0}
SUN = sun_direction(SITE, MORNING)
assert SUN is not None
SUN_HA, SUN_DEC = SUN


class Clock:
    """Stands in for the clocks, and says the same time each time."""

    now_utc = MORNING

    @classmethod
    def now(cls, _zone: object = None) -> datetime:
        """Give the made-up time.

        Returns
        -------
        now : `datetime`
            In UTC.
        """
        return cls.now_utc


class AstropyClock:
    """The same for the code that asks Astropy."""

    @staticmethod
    def now() -> Time:
        """Give the made-up time.

        Returns
        -------
        now : `Time`
            In UTC.
        """
        return Time(Clock.now_utc)


class Stopper:
    """Notes each stop the watch asks for."""

    def __init__(self) -> None:
        """Start with none."""
        self.stops: list[str] = []

    def stop_hand_move(self, _name: str) -> None:
        """Note the end of a hand move."""
        self.stops.append("hand move")

    def stop_all_motion(self, _name: str) -> None:
        """Note a full stop."""
        self.stops.append("all")

    def reconnect_for_watch(self) -> bool:
        """Say that the server is there.

        Returns
        -------
        is_connected : `bool`
            Always `True`.
        """
        return True


class Rig:
    """A made-up mount with its gate and watch."""

    def __init__(self, config: AppConfiguration, monkeypatch: pytest.MonkeyPatch) -> None:
        """Build the mount, far from the Sun.

        Parameters
        ----------
        config : `AppConfiguration`
            Settings with the site.
        monkeypatch : `pytest.MonkeyPatch`
            Holds the watch's thread back, so each test looks by itself.
        """
        self.mount = support.MadeUpMount(config)
        self.gate = self.mount.gate
        self.stopper = Stopper()
        self.watch = MotionWatch(self.gate, self.stopper)
        monkeypatch.setattr(self.watch, "_start", lambda: None)

    def send(self, write: PendingWrite) -> None:
        """Send a write the way the client does."""
        kind = self.gate.check(write)
        self.watch.before_send(write, kind)
        self.gate.note_sent(write, kind)
        self.watch.after_send(write, kind)

    def point(self, east_deg: float, north_deg: float, *, slewing: bool = False) -> None:
        """Report a position beside the Sun, and let the gate see it."""
        self.mount.point(SUN_HA - east_deg / 15.0, SUN_DEC + north_deg, slewing=slewing)
        self.gate.notice_position(support.MOUNT)

    def confirmed(self) -> bool:
        """Say whether a solar filter counts as confirmed.

        Returns
        -------
        is_confirmed : `bool`
            As the gate says.
        """
        return self.gate.solar_filter_is_confirmed(support.MOUNT)


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Rig:
    """Build a rig on a made-up June morning.

    Returns
    -------
    rig : `Rig`
        The mount tracks, 60 degrees north of the Sun.
    """
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: tmp_path / "config.toml")
    monkeypatch.setattr(motion_gate, "computer_clock_is_synchronized", lambda: True)
    monkeypatch.setattr(motion_gate, "sun_direction", sun_direction)
    monkeypatch.setattr(motion_gate, "_utc_now", lambda: Clock.now_utc)
    monkeypatch.setattr(Clock, "now_utc", MORNING)
    monkeypatch.setattr(support, "datetime", Clock)
    monkeypatch.setattr(support, "Time", AstropyClock)
    monkeypatch.setattr(support, "LATITUDE", SITE["latitude"])
    monkeypatch.setattr(support, "LONGITUDE", SITE["longitude"])
    config = AppConfiguration()
    config.update_config({"Observatory.Location": {name: str(value) for name, value in SITE.items()}})
    rig = Rig(config, monkeypatch)
    rig.point(0.0, 60.0)
    return rig


def slew_beside_sun(east_deg: float, north_deg: float) -> PendingWrite:
    """Return a slew to a place beside the Sun.

    Returns
    -------
    write : `PendingWrite`
        The coordinates.
    """
    return support.slew(SUN_HA - east_deg / 15.0, SUN_DEC + north_deg)


def refusal(rig: Rig, write: PendingWrite) -> dict[str, object]:
    """Send a write that must be refused near the Sun.

    Returns
    -------
    details : `dict`
        The details of the refusal.
    """
    with pytest.raises(UnsafeMotionError, match="Sun") as refused:
        rig.send(write)
    assert refused.value.details["confirm"] == "solar_filter"
    return refused.value.details


@pytest.mark.parametrize("north_deg", [0.0, 9.0, -9.0])
def test_a_slew_to_the_sun_is_refused(rig: Rig, north_deg: float) -> None:
    """The details carry the limit and the distance."""
    details = refusal(rig, slew_beside_sun(0.0, north_deg))
    assert details["reason"] == UnsafeMotionReason.CANNOT_BE_CHECKED
    assert details["limit"] == pytest.approx(10.0)
    assert details["value"] == pytest.approx(abs(north_deg), abs=0.1)


def test_a_slew_past_the_sun_is_refused(rig: Rig) -> None:
    """Both ends are 25 degrees away, and the Sun is between them."""
    rig.point(25.0, 0.0)
    details = refusal(rig, slew_beside_sun(-25.0, 0.0))
    assert details["value"] < 1.0


def test_a_slew_elsewhere_is_free(rig: Rig) -> None:
    """Venus by day can be reached, for example."""
    rig.send(slew_beside_sun(0.0, 12.0))
    rig.point(25.0, 40.0)
    rig.send(slew_beside_sun(-15.0, 40.0))


def test_at_night_the_sun_does_not_count(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """The place where it would be matters only while it is up."""
    monkeypatch.setattr(Clock, "now_utc", NIGHT)
    rig.mount.point(-3.0, 40.0)
    rig.send(support.slew(-2.0, 40.0))
    assert rig.gate.degrees_from_sun_zone(support.MOUNT) == pytest.approx(180.0)


def test_a_confirmed_filter_opens_the_way_and_holds_there(rig: Rig) -> None:
    """The slew, tracking and hand moves near the Sun need no second yes."""
    rig.gate.confirm_solar_filter(support.MOUNT)
    rig.send(slew_beside_sun(0.0, 0.0))
    rig.point(0.0, 30.0, slewing=True)
    rig.mount.pass_time(5.0)
    rig.gate._sent[support.MOUNT].slew_sent_at -= 5.0
    rig.point(0.0, 1.0)
    assert rig.confirmed()
    rig.send(support.TRACKING_ON)
    rig.send(support.JOG_SOUTH)
    rig.watch.look()
    assert rig.stopper.stops == []


def test_the_confirmation_ends_when_the_mount_leaves(rig: Rig) -> None:
    """The next visit to the Sun asks again."""
    rig.gate.confirm_solar_filter(support.MOUNT)
    rig.point(0.0, 1.0)
    rig.point(0.0, 11.0)
    assert not rig.confirmed()
    refusal(rig, slew_beside_sun(0.0, 0.0))


def test_a_park_and_a_lost_connection_end_the_confirmation(rig: Rig) -> None:
    """After either, nobody knows what is on the telescope."""
    rig.point(0.0, 1.0)
    rig.gate.confirm_solar_filter(support.MOUNT)
    rig.send(support.PARK)
    assert not rig.confirmed()
    rig.gate.confirm_solar_filter(support.MOUNT)
    rig.gate.forget_connection()
    assert not rig.confirmed()


def test_a_mount_that_is_gone_ends_the_confirmation(rig: Rig) -> None:
    """The driver can lose the mount while the server stays."""
    rig.point(0.0, 1.0)
    rig.gate.confirm_solar_filter(support.MOUNT)
    rig.mount.readings.forget(support.MOUNT)
    assert not rig.confirmed()


def test_a_confirmation_that_is_not_used_ends(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """A slew that was stopped on its way leaves nothing open."""
    rig.gate.confirm_solar_filter(support.MOUNT)
    assert rig.confirmed()
    monkeypatch.setattr(motion_gate, "_FILTER_WAIT_SECONDS", -1.0)
    rig.point(0.0, 60.0, slewing=True)
    assert rig.confirmed()
    rig.point(0.0, 60.0)
    assert not rig.confirmed()


def test_tracking_does_not_begin_near_the_sun(rig: Rig) -> None:
    """Tracking would hold the Sun in the picture."""
    rig.point(0.0, 5.0)
    refusal(rig, support.TRACKING_ON)


def test_a_slew_may_leave_the_sun_without_a_filter(rig: Rig) -> None:
    """The way out must stay open."""
    rig.point(0.0, 2.0)
    rig.send(slew_beside_sun(0.0, 40.0))


@pytest.mark.parametrize("write", [support.JOG_NORTH, support.JOG_SOUTH, support.JOG_EAST])
def test_a_hand_move_in_the_zone_is_refused(rig: Rig, write: PendingWrite) -> None:
    """The Sun is south-east. North depends on the pier side, so it waits."""
    rig.point(-3.0, 3.0)
    refusal(rig, write)


def test_a_hand_move_that_leads_away_is_free(rig: Rig) -> None:
    """The telescope is west of the Sun and moves west."""
    rig.point(-5.0, 0.0)
    rig.send(support.JOG_WEST)
    rig.watch.look()
    assert rig.stopper.stops == []


def test_a_hand_move_stops_at_the_edge(rig: Rig) -> None:
    """It begins far away, and ends before it can be in the zone."""
    rig.point(0.0, 40.0)
    rig.send(support.JOG_SOUTH)
    rig.watch.look()
    assert rig.stopper.stops == []
    rig.point(0.0, 11.0)
    rig.watch.look()
    assert rig.stopper.stops == ["hand move"]


def test_a_slew_that_leaves_its_path_is_stopped(rig: Rig) -> None:
    """The check before the slew cannot see this."""
    rig.send(slew_beside_sun(30.0, 60.0))
    rig.point(0.0, 30.0, slewing=True)
    rig.watch.look()
    assert rig.stopper.stops == []
    rig.point(0.0, 8.0, slewing=True)
    rig.watch.look()
    assert rig.stopper.stops == ["all"]


@pytest.mark.parametrize("write", [*support.STOPS, support.PARK])
def test_stops_and_a_park_are_never_refused(rig: Rig, write: PendingWrite) -> None:
    """Even in front of the Sun."""
    rig.point(0.0, 0.0)
    rig.send(write)


def test_a_mount_without_a_position_may_not_move_anyway(rig: Rig) -> None:
    """The Sun is not the reason then, so no filter lifts the refusal."""
    rig.mount.readings.forget(support.MOUNT, "EQUATORIAL_EOD_COORD")
    rig.gate.confirm_solar_filter(support.MOUNT)
    with pytest.raises(UnsafeMotionError) as refused:
        rig.send(slew_beside_sun(0.0, 0.0))
    assert "confirm" not in refused.value.details


@pytest.mark.parametrize("filter_is_on", [False, True])
def test_the_stand_in_without_a_mount_asks_too(rig: Rig, filter_is_on: bool) -> None:
    """The in-memory telescope has no position, only targets."""
    ra_hours = support.right_ascension(SUN_HA)
    check: Callable[..., None] = rig.gate.check_target_altitude
    if filter_is_on:
        check(ra_hours, SUN_DEC, solar_filter=True)
        return
    with pytest.raises(UnsafeMotionError, match="Sun"):
        check(ra_hours, SUN_DEC)


def test_the_support_points_where_it_says(rig: Rig) -> None:
    """Guards this file: the mount's report and the Sun share one clock."""
    rig.mount.report(
        "EQUATORIAL_EOD_COORD",
        {"RA": support.right_ascension(SUN_HA), "DEC": SUN_DEC},
        state=PyIndi.IPS_OK,
    )
    distance = rig.gate.degrees_from_sun_zone(support.MOUNT)
    assert distance == pytest.approx(-10.0, abs=0.05)
