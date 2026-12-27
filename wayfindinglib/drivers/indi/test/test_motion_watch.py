"""Purpose: Tests of the watch that stops the mount at the lowest altitude.

Description: The mount is made up and its reports are written by the test, so
each case can put it exactly where it matters. The last test runs the watch's
own thread. ``simulator/test/test_motion_gate_live.py`` does the same against
the INDI mount simulator.
"""

import math
import time
from datetime import timedelta
from pathlib import Path

import pytest

from astrometricslib import AppConfiguration
from wayfindinglib.drivers.indi import motion_gate
from wayfindinglib.drivers.indi.motion_watch import MotionWatch
from wayfindinglib.drivers.indi.mount_writes import PendingWrite
from wayfindinglib.drivers.indi.pyindi_compatibility import PyIndi
from wayfindinglib.drivers.indi.test import motion_gate_support as support


def hour_angle_east_at(altitude_deg: float, dec_deg: float) -> float:
    """Find where in the eastern sky a declination has an altitude.

    Parameters
    ----------
    altitude_deg : `float`
        The altitude wanted.
    dec_deg : `float`
        The declination.

    Returns
    -------
    hour_angle : `float`
        Hours, negative because the direction is east of the meridian.
    """
    latitude, declination = math.radians(support.LATITUDE), math.radians(dec_deg)
    cosine = (math.sin(math.radians(altitude_deg)) - math.sin(latitude) * math.sin(declination)) / (
        math.cos(latitude) * math.cos(declination)
    )
    return -math.degrees(math.acos(cosine)) / 15.0


class RecordingStopper:
    """Notes each stop the watch asks for."""

    def __init__(self) -> None:
        """Start with none."""
        self.stops: list[str] = []
        self.is_connected = True
        self.reconnects = 0

    def stop_hand_move(self, device_name: str) -> None:
        """Note the end of a hand move."""
        self.stops.append("hand move")

    def stop_all_motion(self, device_name: str) -> None:
        """Note a full stop."""
        self.stops.append("all")

    def turn_tracking_on(self, device_name: str, asked: int) -> None:
        """Note that the mount is to track again."""
        self.stops.append("track")

    def reconnect_for_watch(self) -> bool:
        """Note that the watch asked for the connection.

        Returns
        -------
        is_connected : `bool`
            What the test chose.
        """
        self.reconnects += not self.is_connected
        return self.is_connected


class Rig:
    """A made-up mount with a watch whose thread does not run."""

    def __init__(self, config: AppConfiguration) -> None:
        """Build the mount and the watch.

        Parameters
        ----------
        config : `AppConfiguration`
            Settings with a site.
        """
        self.mount = support.MadeUpMount(config)
        self.stopper = RecordingStopper()
        self.watch = MotionWatch(self.mount.gate, self.stopper)
        # A closed watch starts no thread, so the test calls `look` itself.
        self.watch.close()

    def send(self, write: PendingWrite) -> None:
        """Pass a write through the gate and the watch, as the client does.

        Parameters
        ----------
        write : `PendingWrite`
            The write.
        """
        kind = self.mount.gate.check(write)
        self.watch.before_send(write, kind)
        self.mount.gate.note_sent(write, kind)
        self.watch.after_send(write, kind)

    def settle(self) -> None:
        """Let ten seconds pass in which the mount says nothing."""
        for state in self.watch._followed.values():
            state.moving_since -= 10.0
            for name in state.jog_started:
                state.jog_started[name] -= 10.0
            if state.park_sent_at is not None:
                state.park_sent_at -= 10.0
        self.mount.pass_time(10.0)

    def jogs(self) -> dict[str, float]:
        """Return when each axis of the hand move started.

        Returns
        -------
        started : `dict` [`str`, `float`]
            The watch's own record.
        """
        return self.watch._followed[support.MOUNT].jog_started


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


def test_nothing_is_watched_until_this_client_moves_the_mount(rig: Rig) -> None:
    """A mount that Ekos moves is left alone."""
    rig.mount.point(5.9, 0.0)
    assert rig.watch.look() is None
    assert rig.stopper.stops == []


def test_tracking_is_stopped_when_the_target_reaches_the_floor(rig: Rig) -> None:
    """The watch sleeps until shortly before, then stops, and repeats it."""
    rig.mount.pier("EAST")
    rig.mount.point(3.0, 20.0)
    rig.send(support.TRACKING_ON)
    rig.settle()
    rig.mount.track(True)
    assert rig.watch.look() == pytest.approx(30.0)
    rig.mount.point(5.9, 0.0)
    assert rig.watch.look() == pytest.approx(1.0)
    assert rig.watch.look() == pytest.approx(1.0)
    assert rig.stopper.stops == ["all", "all"]
    assert rig.watch.last_stop.motion == "tracking or slew"
    rig.mount.track(False)
    assert rig.watch.look() is None


def test_tracking_after_a_sync_is_watched_like_after_a_slew(rig: Rig) -> None:
    """Some mounts start to track once they are told where they point."""
    rig.mount.track(False)
    rig.send(support.SYNC_MODE)
    rig.send(support.slew(-3.0, 40.0))
    rig.mount.track(True)
    rig.settle()
    rig.mount.point(-6.2, 0.0)
    rig.watch.look()
    assert rig.stopper.stops == ["all"]


def test_the_watch_needs_no_new_report_to_see_a_target_set(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """A tracking mount that falls silent is followed by the clock."""
    rig.mount.pier("EAST")
    rig.mount.point(3.0, 20.0)
    rig.send(support.TRACKING_ON)
    rig.settle()
    seconds = rig.mount.gate.seconds_until_target_sets(support.MOUNT)
    real_datetime = motion_gate.datetime

    class LaterClock(real_datetime):
        """The computer's clock, just after the target has set."""

        @classmethod
        def now(cls, tz: object = None) -> object:
            """Return the later time.

            Returns
            -------
            now : `datetime`
                The time.
            """
            return real_datetime.now(tz) + timedelta(seconds=seconds + 5.0)

    monkeypatch.setattr(motion_gate, "datetime", LaterClock)
    rig.watch.look()
    assert rig.stopper.stops == ["all"]


@pytest.mark.parametrize(
    ("axes", "silent_seconds", "ends"),
    [(1, 1.0, False), (1, 6.0, True), (2, 3.0, False), (2, 4.5, True)],
)
def test_a_hand_move_ends_when_the_floor_could_have_been_reached(
    rig: Rig, axes: int, silent_seconds: float, ends: bool
) -> None:
    """At 6 degrees a second, from 38 degrees up, with no news since."""
    dec_deg = 10.0
    hour_angle = hour_angle_east_at(37.6, dec_deg)
    rig.mount.point(hour_angle, dec_deg)
    assert rig.mount.gate.last_known_position(support.MOUNT).altitude_deg == pytest.approx(37.6, abs=0.2)
    rig.send(support.JOG_SOUTH)
    if axes == 2:
        rig.send(support.JOG_EAST)
    for name in rig.jogs():
        rig.jogs()[name] -= silent_seconds
    rig.mount.point(hour_angle, dec_deg, age_seconds=silent_seconds)
    rig.watch.look()
    assert rig.stopper.stops == (["hand move"] if ends else [])


def test_a_hand_move_goes_on_while_reports_show_that_it_is_high(rig: Rig) -> None:
    """New reports push the end back, however long the button is held."""
    rig.send(support.JOG_SOUTH)
    rig.jogs()["TELESCOPE_MOTION_NS"] -= 60.0
    rig.mount.point(-3.0, 30.0)
    assert rig.watch.look() == pytest.approx(0.1)
    assert rig.stopper.stops == []


def test_a_rising_hand_move_from_below_ends_if_it_sinks_or_falls_silent(rig: Rig) -> None:
    """The mount has to show that it really rises."""
    rig.mount.point(-6.5, 5.0)
    rig.send(support.JOG_WEST)
    rig.mount.point(-6.4, 5.0)
    rig.watch.look()
    assert rig.stopper.stops == []
    rig.mount.point(-6.7, 5.0)
    rig.watch.look()
    assert rig.stopper.stops == ["hand move"]
    rig.mount.point(-6.4, 5.0, age_seconds=3.0)
    rig.jogs()["TELESCOPE_MOTION_WE"] -= 3.0
    rig.watch.look()
    assert rig.stopper.stops == ["hand move", "hand move"]


def test_a_stop_ends_the_watch_of_a_hand_move(rig: Rig) -> None:
    """After both axes are stopped only tracking is followed."""
    rig.send(support.JOG_SOUTH)
    rig.send(support.JOG_EAST)
    rig.send(support.JOG_STOP_NS)
    assert list(rig.jogs()) == ["TELESCOPE_MOTION_WE"]
    rig.send(support.ABORT)
    assert rig.jogs() == {}


def test_a_slew_that_sinks_below_the_floor_is_stopped(rig: Rig) -> None:
    """The path was checked before, but the mount may take another one."""
    rig.send(support.slew(-2.0, 10.0))
    rig.mount.point(-3.0, 20.0, slewing=True)
    assert rig.watch.look() == pytest.approx(0.25)
    rig.mount.point(-6.2, 0.0, slewing=True)
    rig.watch.look()
    assert rig.stopper.stops == ["all"]


def test_a_slew_that_leaves_its_path_is_stopped_well_above_the_floor(rig: Rig) -> None:
    """Between high targets the mount has no business at 8 degrees.

    A slew whose path runs low may go down to the floor.
    """
    rig.send(support.slew(-2.0, 40.0))
    low_in_the_east = hour_angle_east_at(8.0, 0.0)
    rig.mount.point(low_in_the_east, 0.0, slewing=True)
    altitude = rig.mount.gate.last_known_position(support.MOUNT).altitude_deg
    assert altitude == pytest.approx(8.0, abs=0.2)
    rig.watch.look()
    assert rig.stopper.stops == ["all"]
    rig.stopper.stops.clear()
    rig.mount.point(-4.0, 10.0)
    rig.send(support.slew(-5.7, 0.0))
    rig.mount.point(low_in_the_east, 0.0, slewing=True)
    rig.watch.look()
    assert rig.stopper.stops == []


def test_a_slew_of_ekos_after_the_apps_own_is_watched_too(rig: Rig) -> None:
    """The mount is followed while it tracks, whoever moves it next."""
    rig.send(support.slew(-3.0, 40.0))
    rig.settle()
    rig.mount.point(-3.0, 40.0)
    rig.watch.look()
    assert rig.stopper.stops == []
    rig.mount.point(-6.2, 0.0, slewing=True)
    rig.watch.look()
    assert rig.stopper.stops == ["all"]


class SlewOfEkos:
    """A slew that another program sent, on a clock that the test moves."""

    def __init__(self, rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
        """Set out, with a mount that tracks after a slew."""
        self.rig = rig
        self.seconds = 0.0
        self.place = [-3.0, 40.0]
        real = time.monotonic
        monkeypatch.setattr(time, "monotonic", lambda: real() + self.seconds)
        rig.mount.report("ON_COORD_SET", {"TRACK": True, "SLEW": False, "SYNC": False})

    def report(self, hour_angle: float, dec_deg: float, *, slewing: bool = True) -> None:
        """Let the mount say where it is, and the watch look."""
        turned = self.seconds / 3590.17
        self.rig.mount.report(
            "EQUATORIAL_EOD_COORD",
            {"RA": (support.right_ascension(hour_angle) + turned) % 24.0, "DEC": dec_deg},
            state=PyIndi.IPS_BUSY if slewing else PyIndi.IPS_OK,
        )
        self.rig.watch.notice_position(support.MOUNT)
        self.rig.watch.look()

    def go_on(self, turn: float, seconds: int = 70, dec_per_second: float = 0.0) -> None:
        """Let time pass, with a report every second.

        Parameters
        ----------
        turn : `float`
            How much of the turn of the sky the mount follows: 1 when it
            tracks, 0 when it stands still.
        seconds : `int`, optional
            How long.
        dec_per_second : `float`, optional
            How fast the declination changes, in degrees.
        """
        for _ in range(seconds):
            self.seconds += 1.0
            self.place[0] += turn / 3590.17
            self.place[1] += dec_per_second
            self.report(*self.place)


@pytest.mark.parametrize("turn", [1.0, 0.0], ids=["tracking", "standing"])
def test_a_slew_that_never_ends_is_ended(rig: Rig, monkeypatch: pytest.MonkeyPatch, turn: float) -> None:
    """The mount tracks again after it has stopped, and only then."""
    ekos = SlewOfEkos(rig, monkeypatch)
    ekos.go_on(turn, seconds=55)
    assert rig.stopper.stops == []
    ekos.go_on(turn, seconds=10)
    assert rig.stopper.stops == ["all"]

    ekos.report(*ekos.place, slewing=False)

    assert rig.stopper.stops == ["all", "track"]
    assert rig.watch.last_stop is None


def test_a_slew_that_only_goes_to_a_place_does_not_track_after(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As it would have done by itself."""
    ekos = SlewOfEkos(rig, monkeypatch)
    rig.mount.report("ON_COORD_SET", {"TRACK": False, "SLEW": True, "SYNC": False})
    ekos.go_on(0.0)
    ekos.report(-3.0, 40.0, slewing=False)
    assert rig.stopper.stops == ["all"]


@pytest.mark.parametrize("case", ["slow", "park", "hand", "monitor", "silent"])
def test_what_is_no_stuck_slew_goes_on(rig: Rig, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    """A slow move, the end of a park, a hand move and monitor mode."""
    ekos = SlewOfEkos(rig, monkeypatch)
    if case == "park":
        rig.mount.track(False)
        rig.mount.report("TELESCOPE_PARK", {"PARK": True, "UNPARK": False}, state=PyIndi.IPS_BUSY)
    if case == "hand":
        rig.mount.report("TELESCOPE_MOTION_WE", {"MOTION_WEST": True, "MOTION_EAST": False})
    if case == "monitor":
        rig.watch.set_commands_allowed(False)
    if case == "silent":
        ekos.report(-3.0, 40.0)
        for _ in range(200):
            ekos.seconds += 1.0
            rig.watch.look()
    else:
        ekos.go_on(1.0, seconds=200, dec_per_second=0.001 if case == "slow" else 0.0)
    assert rig.stopper.stops == []


def test_a_slew_that_starts_below_the_floor_may_rise(rig: Rig) -> None:
    """From a level park the slew is let through until it is clear."""
    rig.mount.point(-6.0, 0.0)
    rig.send(support.slew(-3.0, 40.0))
    rig.mount.point(-5.9, 0.5, slewing=True)
    rig.watch.look()
    rig.mount.point(-5.0, 10.0, slewing=True)
    rig.watch.look()
    assert rig.stopper.stops == []
    rig.mount.point(-6.1, 0.0, slewing=True)
    rig.watch.look()
    assert rig.stopper.stops == ["all"]


@pytest.mark.parametrize("above_floor", [0.01, 0.1, 0.4])
def test_a_slew_may_leave_from_just_above_the_floor(rig: Rig, above_floor: float) -> None:
    """The first look, and a dip of some hundredths, do not end the slew."""
    dec_deg = 2.0 + above_floor - 90.0 + support.LATITUDE
    rig.mount.point(-0.1, dec_deg)
    rig.send(support.slew(-3.0, 40.0))
    rig.mount.point(-0.1, dec_deg - 0.05, slewing=True)
    rig.watch.look()
    assert rig.stopper.stops == []


def test_a_park_is_not_cut_off_and_ends_the_watch(rig: Rig) -> None:
    """Parking may end level with the horizon."""
    rig.send(support.TRACKING_ON)
    rig.send(support.PARK)
    rig.mount.point(-6.0, 0.0, slewing=True)
    assert rig.watch.look() == pytest.approx(0.25)
    rig.mount.track(False)
    rig.mount.report("TELESCOPE_PARK", {"PARK": True, "UNPARK": False}, state=PyIndi.IPS_BUSY)
    rig.settle()
    rig.mount.point(-6.0, 0.0, slewing=True)
    assert rig.watch.look() == pytest.approx(0.25)
    rig.mount.report("TELESCOPE_PARK", {"PARK": True, "UNPARK": False})
    assert rig.watch.look() is None
    assert rig.watch.followed() == ()
    assert rig.stopper.stops == []


def test_monitor_mode_makes_the_watch_let_go(rig: Rig, caplog: pytest.LogCaptureFixture) -> None:
    """It logs once near the horizon and sends nothing, now or later."""
    rig.send(support.TRACKING_ON)
    rig.watch.set_commands_allowed(False)
    assert rig.watch.followed() == ()
    rig.mount.point(-6.2, 0.0)
    assert rig.watch.look() is None
    rig.watch.look()
    assert rig.stopper.stops == []
    assert len([record for record in caplog.records if "monitor mode" in record.getMessage()]) == 1


def test_controller_mode_takes_no_mount_back_but_follows_new_motion(rig: Rig) -> None:
    """Switching back sends nothing by itself."""
    rig.send(support.TRACKING_ON)
    rig.watch.set_commands_allowed(False)
    rig.watch.set_commands_allowed(True)
    rig.mount.point(-6.2, 0.0)
    rig.watch.look()
    assert rig.stopper.stops == []
    rig.mount.point(-3.0, 40.0)
    rig.send(support.TRACKING_ON)
    rig.mount.point(-6.2, 0.0)
    rig.settle()
    rig.watch.look()
    assert rig.stopper.stops == ["all"]


def test_a_stop_already_sent_is_not_repeated_in_monitor_mode(rig: Rig) -> None:
    """The mount has not stopped yet when the mode changes."""
    rig.send(support.TRACKING_ON)
    rig.mount.point(-6.2, 0.0)
    rig.watch.look()
    rig.watch.set_commands_allowed(False)
    for _ in range(3):
        rig.watch.look()
    assert rig.stopper.stops == ["all"]


def test_no_mount_is_taken_over_in_monitor_mode(rig: Rig) -> None:
    """A new worker process starts with the mode, then with the mounts."""
    rig.watch.set_commands_allowed(False)
    rig.watch.resume([support.MOUNT])
    assert rig.watch.followed() == ()
    rig.watch.set_commands_allowed(True)
    rig.watch.resume([support.MOUNT])
    assert rig.watch.followed() == (support.MOUNT,)


def test_a_mount_taken_over_is_dropped_when_it_stands_still(rig: Rig) -> None:
    """And stopped when it tracks below the floor."""
    rig.watch.resume([support.MOUNT])
    rig.settle()
    rig.mount.track(False)
    assert rig.watch.look() is None
    rig.watch.resume([support.MOUNT])
    rig.mount.track(True)
    rig.mount.point(-6.2, 0.0)
    rig.settle()
    rig.watch.look()
    assert rig.stopper.stops == ["all"]


def test_a_hand_move_found_after_a_restart_is_ended_in_time(rig: Rig) -> None:
    """Nobody may be left who would end it."""
    rig.mount.report("TELESCOPE_MOTION_NS", {"MOTION_NORTH": False, "MOTION_SOUTH": True})
    rig.watch.resume([support.MOUNT])
    rig.settle()
    rig.watch.look()
    assert rig.stopper.stops == ["hand move"]


def test_the_watch_asks_for_a_lost_connection_only_while_it_follows(rig: Rig) -> None:
    """In a script nothing else would connect again."""
    rig.stopper.is_connected = False
    assert rig.watch.look() is None
    assert rig.stopper.reconnects == 0
    rig.send(support.TRACKING_ON)
    assert rig.watch.look() == pytest.approx(1.0)
    assert rig.stopper.reconnects == 1
    rig.watch.set_commands_allowed(False)
    rig.watch.look()
    assert rig.stopper.reconnects == 1


def test_the_owner_hears_which_mounts_are_followed(rig: Rig) -> None:
    """The process that owns the worker needs it for a restart."""
    heard: list[tuple[str, ...]] = []
    rig.watch.on_followed_change = heard.append
    rig.send(support.TRACKING_ON)
    rig.send(support.TRACKING_ON)
    rig.watch.set_commands_allowed(False)
    assert heard == [(support.MOUNT,), ()]


def test_a_new_client_goes_on_with_the_watch(rig: Rig) -> None:
    """After the client is replaced the same mount is still followed."""
    rig.send(support.TRACKING_ON)
    successor = MotionWatch(rig.mount.gate, rig.stopper)
    successor.close()
    successor.adopt(rig.watch)
    rig.mount.point(-6.2, 0.0)
    successor._followed[support.MOUNT].moving_since -= 10.0
    successor.look()
    assert rig.stopper.stops == ["all"]


def test_a_new_position_wakes_the_watch(rig: Rig) -> None:
    """A mount that moves without saying so is still seen in time."""
    watch = MotionWatch(rig.mount.gate, rig.stopper)
    try:
        rig.mount.point(-3.0, 40.0)
        watch.before_send(support.TRACKING_ON, rig.mount.gate.check(support.TRACKING_ON))
        watch._followed[support.MOUNT].moving_since -= 10.0
        time.sleep(0.6)
        assert rig.stopper.stops == []
        rig.mount.point(-6.2, 0.0)
        watch.notice_position(support.MOUNT)
        time.sleep(0.3)
        assert "all" in rig.stopper.stops
    finally:
        watch.close()


def test_the_watch_runs_by_itself(rig: Rig) -> None:
    """With its thread running, nobody has to ask for the stop."""
    watch = MotionWatch(rig.mount.gate, rig.stopper)
    try:
        watch.before_send(support.TRACKING_ON, rig.mount.gate.check(support.TRACKING_ON))
        rig.mount.point(-6.2, 0.0)
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and not rig.stopper.stops:
            time.sleep(0.05)
        assert "all" in rig.stopper.stops
    finally:
        watch.close()
