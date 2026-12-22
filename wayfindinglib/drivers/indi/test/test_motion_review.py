"""Purpose: Tests for the holes a review found in the mount safety.

Description: Each test puts the made-up mount in the situation the review of
2026-12-22 described (issue #185) and fails when the hole opens again. The
numbers in the names are those of the review.
"""

from pathlib import Path

import pytest

from astrometricslib import AppConfiguration
from wayfindinglib.drivers.indi import motion_gate
from wayfindinglib.drivers.indi.mount_writes import PendingWrite
from wayfindinglib.drivers.indi.pyindi_compatibility import PyIndi
from wayfindinglib.drivers.indi.test import motion_gate_support as support
from wayfindinglib.drivers.indi.test.test_motion_gate import report_steps
from wayfindinglib.drivers.indi.test.test_motion_watch import Rig
from wayfindinglib.drivers.unsafe_motion import UnsafeMotionError


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Rig:
    """Build a mount that tracks high in the east, and its watch.

    Returns
    -------
    rig : `Rig`
        The mount and the watch.
    """
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: tmp_path / "config.toml")
    monkeypatch.setattr(motion_gate, "computer_clock_is_synchronized", lambda: True)
    config = AppConfiguration()
    config.update_config(support.SITE_SETTINGS)
    return Rig(config)


def reason(rig: Rig, write: PendingWrite) -> str:
    """Expect a refusal and return its reason.

    Returns
    -------
    reason : `str`
        ``details["reason"]``.
    """
    with pytest.raises(UnsafeMotionError) as caught:
        rig.mount.gate.check(write)
    return caught.value.details["reason"]


def sync_reason(rig: Rig, hour_angle: float, dec_deg: float) -> str | None:
    """Try a sync and return why it was refused.

    Returns
    -------
    reason : `str` or `None`
        `None` when it was allowed.
    """
    values = support.slew(hour_angle, dec_deg).values
    try:
        rig.mount.gate.check_sync(support.MOUNT, values["RA"], values["DEC"])
    except UnsafeMotionError as refusal:
        return refusal.details["reason"]
    return None


@pytest.mark.parametrize(
    ("start", "end", "allowed"),
    [
        ((-6.0, 90.0), (4.0, 89.4), False),
        ((-3.0, 80.0), (-2.4, 80.0), True),
        ((-3.0, 80.0), (-2.2, 80.0), False),
        ((-3.0, 40.0), (-3.0, 49.0), True),
        ((-3.0, 40.0), (-3.0, 51.0), False),
        ((-3.0, 40.0), (-2.5, 41.0), True),
    ],
)
def test_1_a_sync_is_limited_on_each_axis(
    rig: Rig, start: tuple[float, float], end: tuple[float, float], allowed: bool
) -> None:
    """Near the pole a small step on the sky is a large turn of the axis."""
    rig.mount.point(*start)
    assert sync_reason(rig, *end) == (None if allowed else "sync_too_far")


def test_1_the_message_near_the_pole_says_to_slew_away_first(rig: Rig) -> None:
    """A mount at home cannot be synced; the way out is in the message."""
    rig.mount.point(-6.0, 90.0)
    values = support.slew(4.0, 89.4).values
    with pytest.raises(UnsafeMotionError, match=r"Slew to a target at a lower declination"):
        rig.mount.gate.check_sync(support.MOUNT, values["RA"], values["DEC"])


def test_3_a_park_the_mount_refuses_leaves_the_watch_on(rig: Rig) -> None:
    """EQMod says "alert" to a park during a slew, and tracks afterwards."""
    rig.send(support.TRACKING_ON)
    rig.send(support.PARK)
    rig.mount.report("TELESCOPE_PARK", {"PARK": False, "UNPARK": True}, state=PyIndi.IPS_ALERT)
    rig.settle()
    rig.mount.point(-6.2, 0.0)
    rig.watch.look()
    assert rig.stopper.stops == ["all"]


def test_3_a_park_under_way_is_not_cut_off_but_an_aborted_one_is_watched(rig: Rig) -> None:
    """The floor rule waits only while the mount parks."""
    rig.send(support.TRACKING_ON)
    rig.send(support.PARK)
    rig.mount.track(False)
    rig.mount.report("TELESCOPE_PARK", {"PARK": True, "UNPARK": False}, state=PyIndi.IPS_BUSY)
    rig.settle()
    rig.mount.point(-6.1, 0.0, slewing=True)
    rig.watch.look()
    assert rig.stopper.stops == []
    rig.mount.report("TELESCOPE_PARK", {"PARK": False, "UNPARK": True}, state=PyIndi.IPS_ALERT)
    rig.mount.track(True)
    rig.mount.point(-6.2, 0.0)
    rig.watch.look()
    assert rig.stopper.stops == ["all"]


def test_5_old_reports_do_not_end_the_watch(rig: Rig) -> None:
    """The mount said "not tracking" before it got the command."""
    rig.mount.track(False)
    rig.mount.point(-3.0, 40.0)
    rig.send(support.TRACKING_ON)
    # Eight seconds pass in which the mount says nothing.
    rig.settle()
    rig.watch.look()
    rig.mount.track(True)
    rig.mount.point(-6.2, 0.0)
    rig.watch.look()
    assert rig.stopper.stops == ["all"]


@pytest.mark.parametrize("write", [support.JOG_NORTH, support.JOG_SOUTH])
@pytest.mark.parametrize("side", ["WEST", "EAST"])
def test_6_low_north_and_south_moves_are_never_taken_for_rising(
    rig: Rig, write: PendingWrite, side: str
) -> None:
    """On the east side EQMod's north lowers the declination."""
    rig.mount.pier(side)
    rig.mount.point(-5.9 if side == "WEST" else 5.9, 5.0)
    assert reason(rig, write) == "below_altitude_limit"


def test_6_low_moves_toward_the_meridian_still_start(rig: Rig) -> None:
    """East and west are certain, and a slew always is."""
    rig.mount.point(-5.9, 5.0)
    rig.mount.gate.check(support.JOG_WEST)
    rig.mount.gate.check(support.slew(-3.0, 40.0))


def test_8_coordinates_in_a_mode_another_program_left_pass_both_checks(rig: Rig) -> None:
    """Ekos left the mount in sync mode; what looks like a slew is a sync."""
    far = support.slew(-1.0, 60.0)
    rig.mount.gate.check(far)
    rig.mount.report("ON_COORD_SET", {"TRACK": False, "SLEW": False, "SYNC": True})
    assert reason(rig, far) == "sync_too_far"
    near_but_low = support.slew(-3.0, 45.0)
    rig.mount.gate.check(near_but_low)
    track_mode = support.switch("ON_COORD_SET", "TRACK", "SLEW", "SYNC")
    rig.mount.gate.note_sent(track_mode, rig.mount.gate.check(track_mode))
    rig.mount.gate.check(far)


@pytest.mark.parametrize("wrong", ["clock", "longitude"])
def test_9_a_park_from_steps_needs_an_agreed_time_unless_it_is_at_the_pole(rig: Rig, wrong: str) -> None:
    """A level park depends on the hour angle; the home position does not."""
    report_steps(rig.mount, -45.0, 40.0, -90.0, 2.0)
    rig.mount.gate.check(support.PARK)
    if wrong == "clock":
        rig.mount.report("TIME_LST", {"LST": (support.right_ascension(0.0) + 5.0) % 24.0})
    else:
        rig.mount.report("GEOGRAPHIC_COORD", {"LAT": support.LATITUDE, "LONG": 100.0, "ELEV": 0.0})
    assert reason(rig, support.PARK) == "cannot_be_checked"
    report_steps(rig.mount, -45.0, 40.0)
    rig.mount.gate.check(support.PARK)


def test_12_two_mounts_are_watched_at_the_same_time(rig: Rig) -> None:
    """The second one does not take the place of the first."""
    second = "Second Mount"
    rig.send(support.TRACKING_ON)
    for name in ("GEOGRAPHIC_COORD", "TELESCOPE_TRACK_STATE", "TELESCOPE_PIER_SIDE", "TELESCOPE_PARK"):
        rig.mount.report(name, dict(rig.mount.readings.get(support.MOUNT, name).values), device=second)
    high = {"RA": support.right_ascension(-3.0), "DEC": 40.0}
    rig.mount.report("EQUATORIAL_EOD_COORD", high, device=second)
    rig.send(PendingWrite(second, "TELESCOPE_TRACK_STATE", {"TRACK_ON": True, "TRACK_OFF": False}))
    rig.settle()
    rig.mount.point(-6.2, 0.0)
    rig.watch.look()
    assert rig.stopper.stops == ["all"]


def test_1_centering_works_from_the_home_position_at_the_pole(rig: Rig) -> None:
    """The first slew goes out before the first sync, away from the pole."""
    rig.mount.point(-6.0, 90.0)
    rig.mount.gate.check(support.slew(-3.0, 40.0))
    rig.mount.point(-3.0, 40.0)
    assert sync_reason(rig, -2.7, 43.0) is None
    rig.mount.gate.check(support.slew(-3.0, 40.0))


def test_a_sync_close_on_the_sky_sends_nobody_home(rig: Rig) -> None:
    """At 65 degrees the hour axis turns farther than the distance shows."""
    rig.mount.point(-3.0, 65.0)
    values = support.slew(-3.0 + 14.0 / 15.0, 65.0).values
    with pytest.raises(UnsafeMotionError, match="lower declination") as caught:
        rig.mount.gate.check_sync(support.MOUNT, values["RA"], values["DEC"])
    assert "home" not in str(caught.value)
    far = support.slew(-1.0, 40.0).values
    rig.mount.point(-3.0, 40.0)
    with pytest.raises(UnsafeMotionError, match="home position"):
        rig.mount.gate.check_sync(support.MOUNT, far["RA"], far["DEC"])


@pytest.mark.parametrize(
    ("state", "tracking", "parked", "parking"),
    [
        (PyIndi.IPS_OK, False, True, False),
        (PyIndi.IPS_BUSY, False, False, True),
        (PyIndi.IPS_ALERT, False, False, False),
        (PyIndi.IPS_OK, True, False, False),
        (PyIndi.IPS_BUSY, True, False, False),
    ],
)
def test_a_park_that_failed_or_a_mount_that_tracks_is_not_parked(
    rig: Rig, state: int, tracking: bool, parked: bool, parking: bool
) -> None:
    """Otherwise the floor rule would wait for a mount that tracks."""
    rig.mount.track(tracking)
    rig.mount.report("TELESCOPE_PARK", {"PARK": True, "UNPARK": False}, state=state)
    assert rig.mount.gate.is_parked(support.MOUNT) is parked
    assert rig.mount.gate.is_parking(support.MOUNT) is parking


def test_a_mount_that_tracks_with_its_park_switch_on_is_stopped(rig: Rig) -> None:
    """The watch does not take the switch's word for it."""
    rig.send(support.TRACKING_ON)
    rig.mount.report("TELESCOPE_PARK", {"PARK": True, "UNPARK": False}, state=PyIndi.IPS_ALERT)
    rig.settle()
    rig.mount.track(True)
    rig.mount.point(-6.2, 0.0)
    rig.watch.look()
    assert rig.stopper.stops == ["all"]
