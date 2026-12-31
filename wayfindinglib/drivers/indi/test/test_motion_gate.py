"""Purpose: Tests of the check every INDI command passes.

Description: Each motion is tried against each thing that can be unknown,
and against altitudes just below, at and just above the lowest one. Stops are
tried with nothing known at all. The mount is made up; the same rules are run
against the INDI simulators in ``simulator/test/test_motion_gate_live.py``.
"""

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

import wayfindinglib
from astrometricslib import AppConfiguration
from astrometricslib.exceptions import ConflictError
from wayfindinglib.astronomy.pointing_limits import altitude_at, direction_from_steps, lowest_altitude_on_slew
from wayfindinglib.data_access.telescope_options import FlipOption, write_flip_option
from wayfindinglib.drivers.butler import wayfinding_library_path
from wayfindinglib.drivers.indi import motion_gate
from wayfindinglib.drivers.indi.motion_gate import MotionGate
from wayfindinglib.drivers.indi.mount_writes import PendingWrite, WriteKind
from wayfindinglib.drivers.indi.property_readings import PropertyReadings
from wayfindinglib.drivers.indi.pyindi_compatibility import INDI_ERRORS, PyIndi
from wayfindinglib.drivers.indi.test import motion_gate_support as support
from wayfindinglib.drivers.unsafe_motion import UnsafeMotionError, UnsafeMotionReason

FLOOR = 2.0
"""The lowest altitude with the settings of these tests, in degrees."""


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AppConfiguration:
    """Build settings with a site, in a temporary folder.

    Returns
    -------
    config : `AppConfiguration`
        The settings.
    """
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: tmp_path / "config.toml")
    monkeypatch.setattr(motion_gate, "computer_clock_is_synchronized", lambda: True)
    configuration = AppConfiguration()
    configuration.update_config(support.SITE_SETTINGS)
    return configuration


@pytest.fixture
def mount(config: AppConfiguration) -> support.MadeUpMount:
    """Build a mount that tracks high in the east.

    Returns
    -------
    mount : `MadeUpMount`
        The mount and its gate.
    """
    return support.MadeUpMount(config)


def refusal_of(mount: support.MadeUpMount, write: PendingWrite) -> dict:
    """Expect a refusal and return its facts.

    Returns
    -------
    details : `dict`
        The error's details.
    """
    with pytest.raises(UnsafeMotionError) as caught:
        mount.gate.check(write)
    assert caught.value.message.endswith(".")
    return caught.value.details


def declination_at(altitude_deg: float) -> float:
    """Find the declination on the meridian that has an altitude.

    Returns
    -------
    dec_deg : `float`
        The declination south of overhead.
    """
    return altitude_deg - 90.0 + support.LATITUDE


@pytest.mark.parametrize("name", support.MOTIONS)
def test_a_motion_goes_out_when_everything_is_known(mount: support.MadeUpMount, name: str) -> None:
    """With a good mount, site and clock each motion is allowed."""
    mount.gate.check(support.MOTIONS[name]())


@pytest.mark.parametrize("name", support.MOTIONS)
@pytest.mark.parametrize("latitude", [None, "north", "91.0"], ids=["missing", "not a number", "out of range"])
def test_a_motion_is_refused_when_the_configured_site_is_no_good(
    mount: support.MadeUpMount,
    config: AppConfiguration,
    name: str,
    latitude: str | None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A missing, non-numeric or out-of-range value refuses every move."""
    read = config.get_value
    monkeypatch.setattr(
        config,
        "get_value",
        lambda section, key, fallback=None: (
            latitude
            if (section, key) == ("Observatory.Location", "latitude")
            else read(section, key, fallback)
        ),
    )
    assert refusal_of(mount, support.MOTIONS[name]())["reason"] == "site_unknown"


@pytest.mark.parametrize("name", support.MOTIONS)
def test_a_motion_is_refused_when_the_site_is_missing(
    mount: support.MadeUpMount, config: AppConfiguration, name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No stand-in site is used: not Denver, and not the mount's own."""
    monkeypatch.setattr(motion_gate, "configured_observer_location", lambda _config: None)
    assert refusal_of(mount, support.MOTIONS[name]())["reason"] == "site_unknown"


@pytest.mark.parametrize("name", support.MOTIONS)
def test_a_motion_is_refused_when_the_mount_has_another_site(mount: support.MadeUpMount, name: str) -> None:
    """A mount that believes it is elsewhere points elsewhere."""
    mount.report("GEOGRAPHIC_COORD", {"LAT": support.LATITUDE + 0.2, "LONG": 255.0, "ELEV": 0.0})
    details = refusal_of(mount, support.MOTIONS[name]())
    assert details["reason"] == "site_mismatch"
    assert details["value"] == pytest.approx(0.2, abs=0.01)


@pytest.mark.parametrize("state", [False, None])
def test_an_unsure_clock_is_logged_once_for_a_connection_and_moves_go_on(
    mount: support.MadeUpMount,
    state: bool | None,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Not synchronized and "cannot say" warn, and hold nothing back."""
    monkeypatch.setattr(motion_gate, "computer_clock_is_synchronized", lambda: state)
    for make_write in support.MOTIONS.values():
        mount.gate.check(make_write())
    warnings = [record for record in caplog.records if "clock" in record.getMessage()]
    assert [record.levelname for record in warnings] == ["WARNING"]
    mount.gate.forget_connection()
    assert mount.readings.device_names() == []
    reconnected = support.MadeUpMount(mount.gate._config)
    reconnected.gate.check(support.TRACKING_ON)
    assert len([record for record in caplog.records if "clock" in record.getMessage()]) == 2


def test_a_synchronized_clock_logs_nothing(
    mount: support.MadeUpMount, caplog: pytest.LogCaptureFixture
) -> None:
    """The usual case is quiet."""
    mount.gate.check(support.TRACKING_ON)
    assert [record for record in caplog.records if "clock" in record.getMessage()] == []


@pytest.mark.parametrize("name", support.MOTIONS)
@pytest.mark.parametrize(("ahead_seconds", "allowed"), [(0.0, True), (40.0, True), (-300.0, False)])
def test_a_mount_whose_sidereal_time_disagrees_is_not_moved(
    mount: support.MadeUpMount, name: str, ahead_seconds: float, allowed: bool
) -> None:
    """Its position would be read wrong by the same amount."""
    sidereal = (support.right_ascension(0.0) + ahead_seconds / 3600.0) % 24.0
    mount.report("TIME_LST", {"LST": sidereal})
    if allowed:
        mount.gate.check(support.MOTIONS[name]())
        return
    details = refusal_of(mount, support.MOTIONS[name]())
    assert details["reason"] == "time_unknown"
    assert details["value"] == pytest.approx(300.0, abs=5.0)


def test_a_mounts_utc_is_compared_only_after_it_changed(mount: support.MadeUpMount) -> None:
    """The first report may repeat what the driver was told hours ago."""
    now = datetime.now(UTC)
    mount.report("TIME_UTC", {"UTC": (now - timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M:%S")})
    mount.gate.check(support.TRACKING_ON)
    mount.report("TIME_UTC", {"UTC": now.strftime("%Y-%m-%dT%H:%M:%S")})
    mount.gate.check(support.TRACKING_ON)
    mount.report("TIME_UTC", {"UTC": (now + timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%S")})
    assert refusal_of(mount, support.TRACKING_ON)["reason"] == "time_unknown"
    for write in support.STOPS:
        mount.gate.check(write)


@pytest.mark.parametrize("name", support.MOTIONS)
def test_a_motion_is_refused_when_the_position_is_unknown_or_old(
    mount: support.MadeUpMount, name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No position, an alarm on it, and a silent mount are all refused."""
    write = support.MOTIONS[name]()
    monkeypatch.setattr(mount.readings, "seconds_since_message", lambda _device: 11.0)
    details = refusal_of(mount, write)
    assert (details["reason"], details["value"]) == ("position_unknown", 11.0)
    monkeypatch.undo()
    monkeypatch.setattr(motion_gate, "computer_clock_is_synchronized", lambda: True)
    monkeypatch.setattr(
        motion_gate,
        "configured_observer_location",
        lambda _config: {"latitude": support.LATITUDE, "longitude": support.LONGITUDE, "elevation": 0.0},
    )
    mount.report("EQUATORIAL_EOD_COORD", {"RA": 1.0, "DEC": 1.0}, state=PyIndi.IPS_ALERT)
    assert refusal_of(mount, write)["reason"] == "position_unknown"
    mount.readings.forget(support.MOUNT, "EQUATORIAL_EOD_COORD")
    assert refusal_of(mount, write)["reason"] == "position_unknown"


@pytest.mark.parametrize("name", ["slew", "tracking on", "unpark", "hand move"])
def test_a_motion_is_refused_when_the_pier_side_is_unknown(mount: support.MadeUpMount, name: str) -> None:
    """The meridian limit is on by default and needs the side."""
    mount.pier("neither")
    assert refusal_of(mount, support.MOTIONS[name]())["reason"] == "pier_side_unknown"
    mount.readings.forget(support.MOUNT, "TELESCOPE_PIER_SIDE")
    assert refusal_of(mount, support.MOTIONS[name]())["reason"] == "pier_side_unknown"


@pytest.mark.parametrize("name", ["slew", "tracking on", "unpark", "hand move"])
@pytest.mark.parametrize("shutter", ["closed", "opening", "fault", "silent"])
def test_a_motion_is_refused_under_a_roof_that_is_not_open(
    mount: support.MadeUpMount, name: str, shutter: str
) -> None:
    """Only a shutter that reports open and at rest lets the mount move."""
    is_open = shutter in ("opening", "fault")
    state = {"opening": PyIndi.IPS_BUSY, "fault": PyIndi.IPS_ALERT}.get(shutter, PyIndi.IPS_OK)
    values = {"SHUTTER_OPEN": is_open, "SHUTTER_CLOSE": shutter == "closed"}
    mount.report("DOME_SHUTTER", values, state=state, device=support.DOME)
    assert refusal_of(mount, support.MOTIONS[name]())["reason"] == "enclosure_closed"
    mount.report("DOME_SHUTTER", {"SHUTTER_OPEN": True, "SHUTTER_CLOSE": False}, device=support.DOME)
    mount.gate.check(support.MOTIONS[name]())


@pytest.mark.parametrize("write", support.STOPS, ids=lambda write: write.property_name)
def test_a_stop_always_goes_out(
    config: AppConfiguration, write: PendingWrite, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing known, no site and no clock: a stop is still allowed."""
    monkeypatch.setattr(motion_gate, "configured_observer_location", lambda _config: None)
    monkeypatch.setattr(motion_gate, "computer_clock_is_synchronized", lambda: None)
    kind = MotionGate(config, PropertyReadings()).check(write)
    assert kind is WriteKind.STOP


# ----------------------------------------------------------------------
# The lowest altitude
# ----------------------------------------------------------------------

ALTITUDES = [(-30.0, False), (0.0, False), (FLOOR - 0.05, False), (FLOOR + 0.05, True), (30.0, True)]
"""Altitudes on the meridian and whether the telescope may point there."""


@pytest.mark.parametrize(("altitude", "allowed"), ALTITUDES)
@pytest.mark.parametrize("name", ["slew", "sync", "tracking on", "unpark"])
def test_no_command_points_the_telescope_below_the_floor(
    mount: support.MadeUpMount, name: str, altitude: float, allowed: bool
) -> None:
    """Each command is tried just below and just above the floor."""
    dec_deg = declination_at(altitude)
    if name in ("tracking on", "unpark"):
        mount.point(-0.01, dec_deg)
    else:
        # Start straight above the target, so the path is not in question. A
        # sync may only make a small correction.
        mount.point(-0.01, dec_deg + 5.0 if name == "sync" else 20.0)
    if name == "sync":
        mount.gate.note_sent(support.SYNC_MODE, mount.gate.check(support.SYNC_MODE))
    write = {
        "slew": lambda: support.slew(-0.01, dec_deg),
        "sync": lambda: support.slew(-0.01, dec_deg),
        "tracking on": lambda: support.TRACKING_ON,
        "unpark": lambda: support.UNPARK,
    }[name]()
    if allowed:
        mount.gate.check(write)
        return
    details = refusal_of(mount, write)
    assert details["reason"] == "below_altitude_limit"
    assert details["limit"] == FLOOR
    assert details["value"] == pytest.approx(altitude, abs=0.02)


def test_a_sync_far_from_the_reported_position_is_refused(mount: support.MadeUpMount) -> None:
    """A wrong position would mislead every later check."""
    mount.gate.note_sent(support.SYNC_MODE, WriteKind.COORDINATE_MODE)
    mount.gate.check(support.slew(-3.0, 48.0))
    details = refusal_of(mount, support.slew(-3.0, 52.0))
    assert (details["reason"], details["limit"]) == ("sync_too_far", pytest.approx(10.0))
    assert details["value"] == pytest.approx(12.0, abs=0.05)


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("stored_minimum", [-90.0, -10.0, 0.0])
def test_no_setting_lowers_the_floor(
    mount: support.MadeUpMount, config: AppConfiguration, enabled: bool, stored_minimum: float
) -> None:
    """A negative limit, or limits switched off, leave the floor in place."""
    config.update_config({
        "Observatory.Telescope": {"models": "Rig A", "active_telescope": "Rig A"},
        "Observatory.Telescope.Rig A": {
            "focal_length_mm": "450.0",
            "focal_ratio": "6.0",
            "min_altitude_deg": str(stored_minimum),
            "max_altitude_deg": "90.0",
            "altitude_limits_enabled": str(enabled).lower(),
        },
    })
    assert mount.gate.limits().floor_deg == FLOOR
    assert refusal_of(mount, support.slew(-0.01, declination_at(1.0)))["reason"] == "below_altitude_limit"


@pytest.mark.parametrize(("enabled", "allowed"), [(True, False), (False, True)])
def test_the_users_own_limit_can_only_raise_the_floor(
    mount: support.MadeUpMount, config: AppConfiguration, enabled: bool, allowed: bool
) -> None:
    """The switch turns off the user's higher limit, and only that."""
    config.update_config({
        "Observatory.Telescope": {"models": "Rig A", "active_telescope": "Rig A"},
        "Observatory.Telescope.Rig A": {
            "focal_length_mm": "450.0",
            "focal_ratio": "6.0",
            "min_altitude_deg": "25.0",
            "max_altitude_deg": "60.0",
            "altitude_limits_enabled": str(enabled).lower(),
        },
    })
    mount.point(-0.01, 5.0)
    low, high = support.slew(-0.01, declination_at(20.0)), support.slew(-0.01, declination_at(70.0))
    if allowed:
        mount.gate.check(low)
        mount.gate.check(high)
    else:
        assert refusal_of(mount, low)["limit"] == pytest.approx(25.0)
        assert refusal_of(mount, high)["reason"] == "above_altitude_limit"


def test_a_slew_that_would_dip_below_the_horizon_is_refused(mount: support.MadeUpMount) -> None:
    """Both ends are up, but the way there is not."""
    mount.point(-5.5, 5.0)
    assert refusal_of(mount, support.slew(-0.1, -40.0))["reason"] == "path_below_horizon"


@pytest.mark.parametrize(
    ("write", "rises"),
    [
        (support.JOG_NORTH, False),
        (support.JOG_WEST, True),
        (support.JOG_SOUTH, False),
        (support.JOG_EAST, False),
    ],
    ids=["north", "west", "south", "east"],
)
@pytest.mark.parametrize(("hour_angle", "is_low"), [(-6.2, True), (-5.7, True), (-3.0, False)])
def test_a_hand_move_near_the_floor_may_only_go_up(
    mount: support.MadeUpMount, write: PendingWrite, rises: bool, hour_angle: float, is_low: bool
) -> None:
    """Close to the floor only a move that surely rises starts.

    North does not count: its effect depends on the driver and the pier side.
    """
    mount.point(hour_angle, 5.0)
    if rises or not is_low:
        mount.gate.check(write)
    else:
        assert refusal_of(mount, write)["reason"] == "below_altitude_limit"


def test_a_hand_move_does_not_start_during_a_slew(mount: support.MadeUpMount) -> None:
    """The path of the slew was checked without it."""
    mount.point(-3.0, 40.0, slewing=True)
    assert refusal_of(mount, support.JOG_NORTH)["reason"] == "cannot_be_checked"
    mount.gate.check(support.JOG_STOP_NS)
    target = support.slew(-3.0, 40.0).values
    with pytest.raises(UnsafeMotionError, match="on its way"):
        mount.gate.check_sync(support.MOUNT, target["RA"], target["DEC"])
    mount.point(-3.0, 40.0)
    mount.gate.note_sent(support.slew(-2.0, 40.0), WriteKind.COORDINATES)
    assert refusal_of(mount, support.JOG_NORTH)["reason"] == "cannot_be_checked"


def test_tracking_is_not_started_just_above_the_floor(mount: support.MadeUpMount) -> None:
    """A target with seconds left is refused; a rising one is not."""
    mount.pier("EAST")
    mount.point(5.82, 0.0)
    height = mount.gate.last_known_position(support.MOUNT).altitude_deg
    assert FLOOR - 1.0 < height < FLOOR + 1.0
    mount.point(5.82 - (FLOOR + 0.05 - height) / 0.699 / 15.0, 0.0)
    assert refusal_of(mount, support.TRACKING_ON)["reason"] == "below_altitude_limit"
    mount.pier("WEST")
    mount.point(-5.75, 0.0)
    mount.gate.check(support.TRACKING_ON)


def test_a_reversed_hand_control_is_taken_into_account(mount: support.MadeUpMount) -> None:
    """With the axis reversed, west goes down in the eastern sky."""
    mount.point(-5.7, 5.0)
    mount.report("TELESCOPE_REVERSE_MOTION", {"REVERSE_NS": False, "REVERSE_WE": True})
    assert refusal_of(mount, support.JOG_WEST)["reason"] == "below_altitude_limit"
    mount.gate.check(support.JOG_EAST)


def test_a_mount_below_the_horizon_can_only_be_brought_up(mount: support.MadeUpMount) -> None:
    """From below, a stop, a rising move and a checked slew still work."""
    mount.point(-6.5, 5.0)
    for write in support.STOPS:
        mount.gate.check(write)
    mount.gate.check(support.JOG_WEST)
    mount.gate.check(support.slew(-3.0, 40.0))
    assert refusal_of(mount, support.TRACKING_ON)["reason"] == "below_altitude_limit"


def test_a_level_parked_mount_is_unparked_only_by_a_checked_slew(mount: support.MadeUpMount) -> None:
    """Unpark alone is refused at 0 degrees; the one inside a slew is not."""
    mount.track(False)
    mount.report("TELESCOPE_PARK", {"PARK": True, "UNPARK": False})
    mount.point(-6.0, 0.0)
    assert refusal_of(mount, support.UNPARK)["reason"] == "below_altitude_limit"
    target = support.slew(-3.0, 40.0).values
    mount.gate.check_slew(support.MOUNT, target["RA"], target["DEC"])
    mount.gate.note_sent(support.UNPARK, mount.gate.check(support.UNPARK))
    # The approval was for that one unpark.
    assert refusal_of(mount, support.UNPARK)["reason"] == "below_altitude_limit"
    mount.gate.check_slew(support.MOUNT, target["RA"], target["DEC"])
    mount.gate.note_sent(support.PARK, WriteKind.PARK)
    assert refusal_of(mount, support.UNPARK)["reason"] == "below_altitude_limit"


def test_a_mount_that_stands_still_is_placed_by_the_time_of_its_report(mount: support.MadeUpMount) -> None:
    """A parked mount's right ascension goes out of date; its place does not.

    The report here is six hours old. Read as a position in the sky it would
    have moved by a quarter turn.
    """
    now = datetime.now(UTC)
    mount.readings.forget(support.MOUNT, "TELESCOPE_TRACK_STATE")
    values = {"TRACK_ON": False, "TRACK_OFF": True}
    mount.report("TELESCOPE_TRACK_STATE", values, age_seconds=7 * 3600.0)
    mount.report("TELESCOPE_TRACK_STATE", values)
    mount.report("TELESCOPE_PARK", {"PARK": True, "UNPARK": False})
    mount.point(-3.0, 40.0)
    reading = mount.readings.get(support.MOUNT, "EQUATORIAL_EOD_COORD")
    old = type(reading)(
        {"RA": support.right_ascension(-3.0) - 6.0 * 1.0027379, "DEC": 40.0},
        reading.state,
        reading.monotonic,
        now - timedelta(hours=6),
    )
    mount.readings.store(support.MOUNT, "EQUATORIAL_EOD_COORD", old)
    position = mount.gate.last_known_position(support.MOUNT)
    assert position.hour_angle_hours == pytest.approx(-3.0, abs=0.01)
    assert position.altitude_deg == pytest.approx(altitude_at(-3.0, 40.0, support.LATITUDE), abs=0.1)


def test_a_mount_that_stopped_tracking_is_placed_by_the_time_it_stopped(mount: support.MadeUpMount) -> None:
    """The last position came long before the stop; the target sank since."""
    mount.pier("EAST")
    mount.point(5.0, 0.0, age_seconds=0.0)
    reading = mount.readings.get(support.MOUNT, "EQUATORIAL_EOD_COORD")
    old = type(reading)(
        reading.values, reading.state, reading.monotonic, datetime.now(UTC) - timedelta(hours=3)
    )
    mount.readings.store(support.MOUNT, "EQUATORIAL_EOD_COORD", old)
    mount.track(False)
    position = mount.gate.last_known_position(support.MOUNT)
    assert position.hour_angle_hours == pytest.approx(5.0, abs=0.01)


ALT_AZ_LIMITS = {"PARK_AZ": 360.0, "PARK_ALT": 90.0}


@pytest.mark.parametrize(
    ("position", "maximums", "reason"),
    [
        ({"PARK_HA": -6.0, "PARK_DEC": 0.0}, support.HA_DEC_LIMITS, None),
        ({"PARK_HA": -7.0, "PARK_DEC": 0.0}, support.HA_DEC_LIMITS, "park_below_horizon"),
        ({"PARK_AZ": 0.0, "PARK_ALT": 0.0}, ALT_AZ_LIMITS, None),
        ({"PARK_AZ": 0.0, "PARK_ALT": -5.0}, ALT_AZ_LIMITS, "park_below_horizon"),
        # Steps of an altitude-azimuth mount; 0 steps is not 0 degrees.
        (
            {"PARK_AZ": 0.0, "PARK_ALT": 0.0},
            {"PARK_AZ": 16777215.0, "PARK_ALT": 16777215.0},
            "cannot_be_checked",
        ),
        # A right ascension has no fixed height.
        ({"PARK_RA": 5.0, "PARK_DEC": 80.0}, {"PARK_RA": 24.0, "PARK_DEC": 90.0}, "cannot_be_checked"),
        # Steps, but the mount does not say how many make a turn.
        ({"PARK_RA": 8388608.0, "PARK_DEC": 8388608.0}, support.STEP_LIMITS, "cannot_be_checked"),
        # No declared range: it is not known what the number means.
        ({"PARK_AZ": 0.0, "PARK_ALT": 45.0}, {}, "cannot_be_checked"),
        (None, {}, "cannot_be_checked"),
    ],
)
def test_a_park_needs_an_end_that_is_known_to_be_above(
    mount: support.MadeUpMount,
    position: dict[str, float] | None,
    maximums: dict[str, float],
    reason: str | None,
) -> None:
    """Level is allowed; below, and not known, are not."""
    mount.readings.forget(support.MOUNT, "TELESCOPE_PARK_POSITION")
    if position is not None:
        mount.report("TELESCOPE_PARK_POSITION", position, maximums=maximums)
    if reason is None:
        mount.gate.check(support.PARK)
    else:
        assert refusal_of(mount, support.PARK)["reason"] == reason


def test_a_park_needs_the_site_unless_the_mount_gives_an_altitude(
    mount: support.MadeUpMount, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The message says that the site is what is missing."""
    monkeypatch.setattr(motion_gate, "configured_observer_location", lambda _config: None)
    with pytest.raises(UnsafeMotionError, match="location is not set") as caught:
        mount.gate.check(support.PARK)
    assert caught.value.details["reason"] == "cannot_be_checked"
    mount.readings.forget(support.MOUNT, "TELESCOPE_PARK_POSITION")
    mount.report("TELESCOPE_PARK_POSITION", {"PARK_AZ": 0.0, "PARK_ALT": 40.0}, maximums=ALT_AZ_LIMITS)
    mount.gate.check(support.PARK)


HOUR_TURN, DEC_TURN = 3_628_800.0, 2_903_040.0
"""Motor steps in a full turn of each axis of the made-up EQMod mount."""


def report_steps(
    mount: support.MadeUpMount,
    hour_axis_deg: float,
    dec_axis_deg: float,
    park_hour_axis_deg: float = -90.0,
    park_dec_axis_deg: float = 90.0,
    north: bool = True,
    **report: object,
) -> None:
    """Report what the EQMod drivers do, with step counts from axis angles.

    The counting follows ``eqmodbase.cpp``: the hour axis is at its zero 6
    hours east of the meridian, and home is a quarter turn of the
    declination axis above its zero. The gate must not need to know either.

    Parameters
    ----------
    mount : `MadeUpMount`
        The mount.
    hour_axis_deg, dec_axis_deg : `float`
        The axes now. The declination axis is past 90 on the east side.
    park_hour_axis_deg, park_dec_axis_deg : `float`, optional
        The axes when parked. The home position when omitted.
    north : `bool`, optional
        The hemisphere the driver reports.
    **report
        More arguments for the report of the steps now.
    """
    zero = 8_388_608.0

    def steps(angle_deg: float, zero_deg: float, turn: float) -> float:
        """Turn an axis angle into a step count.

        Returns
        -------
        count : `float`
            The steps.
        """
        return float(round(zero + (angle_deg - zero_deg) / 360.0 * turn))

    park = {
        "PARK_RA": steps(park_hour_axis_deg, -90.0, HOUR_TURN),
        "PARK_DEC": steps(park_dec_axis_deg, 0.0, DEC_TURN),
    }
    now = {
        "RAStepsCurrent": steps(hour_axis_deg, -90.0, HOUR_TURN),
        "DEStepsCurrent": steps(dec_axis_deg, 0.0, DEC_TURN),
    }
    mount.readings.forget(support.MOUNT, "TELESCOPE_PARK_POSITION")
    mount.report("TELESCOPE_PARK_POSITION", park, maximums=support.STEP_LIMITS)
    mount.report("STEPPERS", {"RASteps360": HOUR_TURN, "DESteps360": DEC_TURN})
    mount.report("CURRENTSTEPPERS", now, **report)
    mount.report("HEMISPHERE", {"NORTH": north, "SOUTH": not north})


@pytest.mark.parametrize(
    ("side", "hour_angle", "dec_deg", "axes"),
    [
        ("WEST", -3.0, 40.0, (-45.0, 40.0)),
        ("EAST", 3.0, 40.0, (-135.0, 140.0)),
        ("WEST", -6.0, 90.0, (-90.0, 90.0)),
        ("EAST", 5.0, -10.0, (-105.0, 190.0)),
    ],
)
@pytest.mark.parametrize(
    ("park_axes", "altitude"),
    [
        ((-90.0, 90.0), support.LATITUDE),
        ((-90.0, 0.0), 0.0),
        ((-45.0, 45.0), altitude_at(-3.0, 45.0, support.LATITUDE)),
        ((-135.0, 135.0), altitude_at(3.0, 45.0, support.LATITUDE)),
        ((-90.0, -20.0), altitude_at(-6.0, -20.0, support.LATITUDE)),
    ],
)
def test_the_park_position_of_an_eqmod_mount_is_worked_out_from_steps(
    mount: support.MadeUpMount,
    side: str,
    hour_angle: float,
    dec_deg: float,
    axes: tuple[float, float],
    park_axes: tuple[float, float],
    altitude: float,
) -> None:
    """The same end comes out from wherever the mount points now."""
    mount.pier(side)
    mount.point(hour_angle, dec_deg)
    report_steps(mount, *axes, *park_axes)
    lowest, highest = mount.gate._park_altitude_range(support.MOUNT)
    assert lowest <= altitude + 0.05
    assert highest >= altitude - 0.05
    if abs(dec_deg) < 80.0:
        assert (lowest, highest) == (pytest.approx(altitude, abs=0.05), pytest.approx(altitude, abs=0.05))
    if altitude >= 0.0:
        mount.gate.check(support.PARK)
    elif abs(dec_deg) < 80.0:
        assert refusal_of(mount, support.PARK)["reason"] == "park_below_horizon"
    else:
        assert refusal_of(mount, support.PARK)["reason"] in ("park_below_horizon", "cannot_be_checked")


def eqmod_position(hour_steps: float, dec_steps: float, north: bool) -> tuple[float, float, str]:
    """Turn step counts into a position the way the EQMod driver does.

    A copy of ``EncodersToRADec`` and its helpers in ``eqmodbase.cpp``, with
    the local sidereal time left out: the driver's right ascension minus that
    time is the hour angle with its sign turned.

    Parameters
    ----------
    hour_steps, dec_steps : `float`
        The step counts.
    north : `bool`
        The hemisphere.

    Returns
    -------
    hour_angle, dec_deg, pier_side : `tuple` [`float`, `float`, `str`]
        What the mount would report.
    """
    zero = 8_388_608.0
    hours = -(hour_steps - zero) / HOUR_TURN * 24.0 % 24.0
    from_meridian = (hours + 6.0) % 24.0 if north else (24.0 - hours + 6.0) % 24.0
    dec_axis = (dec_steps - zero) / DEC_TURN * 360.0 % 360.0
    if not north:
        dec_axis = (360.0 - dec_axis) % 360.0
    over_the_pole = 90.0 < dec_axis <= 270.0
    if north:
        pier_side = "EAST" if over_the_pole else "WEST"
        from_meridian -= 12.0 if over_the_pole else 0.0
    else:
        pier_side = "WEST" if over_the_pole else "EAST"
        from_meridian += 0.0 if over_the_pole else 12.0
    if over_the_pole:
        dec_axis = 180.0 - dec_axis
    elif dec_axis > 270.0:
        dec_axis -= 360.0
    return -from_meridian, dec_axis, pier_side


@pytest.mark.parametrize("north", [True, False])
def test_the_step_conversion_agrees_with_the_drivers_own(
    mount: support.MadeUpMount, monkeypatch: pytest.MonkeyPatch, north: bool
) -> None:
    """From 200 random places to 200 random park positions."""
    latitude = support.LATITUDE if north else -support.LATITUDE
    site = {"latitude": latitude, "longitude": support.LONGITUDE, "elevation": 1500.0}
    monkeypatch.setattr(motion_gate, "configured_observer_location", lambda _config: site)
    mount.report("GEOGRAPHIC_COORD", {"LAT": latitude, "LONG": support.LONGITUDE % 360.0, "ELEV": 0.0})
    chance = np.random.default_rng(185)
    for _ in range(200):
        counts = [
            float(round(8_388_608.0 + chance.uniform(-0.45, 0.45) * turn))
            for turn in (HOUR_TURN, DEC_TURN, HOUR_TURN, DEC_TURN)
        ]
        hour_angle, dec_deg, pier_side = eqmod_position(counts[0], counts[1], north)
        park_hour_angle, park_dec_deg, _ = eqmod_position(counts[2], counts[3], north)
        mount.pier(pier_side)
        mount.point(hour_angle, dec_deg)
        report_steps(mount, 0.0, 0.0, north=north)
        mount.report("CURRENTSTEPPERS", {"RAStepsCurrent": counts[0], "DEStepsCurrent": counts[1]})
        mount.report(
            "TELESCOPE_PARK_POSITION",
            {"PARK_RA": counts[2], "PARK_DEC": counts[3]},
            maximums=support.STEP_LIMITS,
        )
        lowest, highest = mount.gate._park_altitude_range(support.MOUNT)
        expected = altitude_at(park_hour_angle, park_dec_deg, latitude)
        by_itself = direction_from_steps(counts[2], counts[3], HOUR_TURN, DEC_TURN, is_north=north)
        assert altitude_at(*by_itself, latitude) == pytest.approx(expected, abs=0.01)
        assert lowest - 0.05 <= expected <= highest + 0.05
        if abs(dec_deg) < 80.0:
            assert highest - lowest < 1e-6


def test_steps_are_not_converted_when_something_does_not_fit(mount: support.MadeUpMount) -> None:
    """A missing or contradicting report means no answer, not a guess."""
    for missing in ("STEPPERS", "HEMISPHERE"):
        mount.point(-3.0, 40.0)
        report_steps(mount, -45.0, 40.0)
        mount.gate.check(support.PARK)
        mount.readings.forget(support.MOUNT, missing)
        assert refusal_of(mount, support.PARK)["reason"] == "cannot_be_checked"
    mount.point(-3.0, 40.0)
    report_steps(mount, -45.0, 40.0, north=False)
    assert refusal_of(mount, support.PARK)["reason"] == "cannot_be_checked"


@pytest.mark.parametrize("missing", ["EQUATORIAL_EOD_COORD", "CURRENTSTEPPERS", "alert"])
def test_a_park_needs_no_present_position(mount: support.MadeUpMount, missing: str) -> None:
    """The counts from the home position say where it ends."""
    for park_dec, allowed in ((90.0, True), (235.0, False)):
        mount.point(-3.0, 40.0)
        report_steps(mount, -45.0, 40.0, park_dec_axis_deg=park_dec)
        if missing == "alert":
            mount.report("EQUATORIAL_EOD_COORD", {"RA": 1.0, "DEC": 1.0}, state=PyIndi.IPS_ALERT)
        else:
            mount.readings.forget(support.MOUNT, missing)
        if allowed:
            mount.gate.check(support.PARK)
        else:
            assert refusal_of(mount, support.PARK)["reason"] == "park_below_horizon"


def test_a_park_is_over_when_the_motors_stand_at_its_position(mount: support.MadeUpMount) -> None:
    """The switch says "park" from the first moment."""
    parked = {"PARK": True, "UNPARK": False}
    mount.track(False)
    report_steps(mount, -45.0, 40.0)
    mount.report("TELESCOPE_PARK", parked, state=PyIndi.IPS_BUSY)
    assert mount.gate.park_state(support.MOUNT) == "parking"
    mount.report("TELESCOPE_PARK", parked)
    assert mount.gate.park_state(support.MOUNT) == "elsewhere"
    report_steps(mount, -90.3, 90.2)
    assert mount.gate.park_state(support.MOUNT) == "parked"
    mount.report("TELESCOPE_PARK", {"PARK": False, "UNPARK": True})
    assert mount.gate.park_state(support.MOUNT) == "elsewhere"
    mount.track(True)
    assert mount.gate.park_state(support.MOUNT) == "moved_away"


def test_counts_the_driver_has_not_read_yet_prove_nothing(mount: support.MadeUpMount) -> None:
    """Just after it connects, an EQMod driver shows 0 or 1 for its counts."""
    mount.track(False)
    report_steps(mount, -45.0, 40.0)
    mount.report("TELESCOPE_PARK", {"PARK": True, "UNPARK": False})
    assert mount.gate.stands_at_park(support.MOUNT) is False
    mount.report("CURRENTSTEPPERS", {"RAStepsCurrent": 0.0, "DEStepsCurrent": 1.0})

    assert mount.gate.stands_at_park(support.MOUNT) is None
    assert mount.gate.park_state(support.MOUNT) == "parked"


def test_a_position_reported_after_a_refused_command_counts(mount: support.MadeUpMount) -> None:
    """The driver keeps the mark "alert" while it goes on reporting."""
    ra_hours = support.right_ascension(-3.0)
    alert = {"state": PyIndi.IPS_ALERT}
    mount.report("EQUATORIAL_EOD_COORD", {"RA": ra_hours, "DEC": 40.0}, **alert)
    # The same numbers again: perhaps the driver cannot read the mount.
    mount.report("EQUATORIAL_EOD_COORD", {"RA": ra_hours, "DEC": 40.0}, **alert)
    assert refusal_of(mount, support.TRACKING_ON)["reason"] == "position_unknown"

    mount.report("EQUATORIAL_EOD_COORD", {"RA": ra_hours + 1e-6, "DEC": 40.0}, **alert)

    for motion in support.MOTIONS.values():
        mount.gate.check(motion())


@pytest.mark.parametrize("name", support.MOTIONS)
def test_nothing_moves_before_the_motors_were_read(mount: support.MadeUpMount, name: str) -> None:
    """Just after it connects, an EQMod driver shows counts of its own."""
    report_steps(mount, -45.0, 40.0)
    mount.report("CURRENTSTEPPERS", {"RAStepsCurrent": 1.0, "DEStepsCurrent": 0.0})
    assert refusal_of(mount, support.MOTIONS[name]())["reason"] == "position_unknown"
    report_steps(mount, -45.0, 40.0)
    mount.gate.check(support.MOTIONS[name]())


def test_steps_and_position_from_two_moments_of_a_slew_leave_a_doubt(mount: support.MadeUpMount) -> None:
    """A level park is then not sure; a high one is."""
    mount.point(-3.0, 40.0, slewing=True)
    report_steps(mount, -45.0, 40.0, age_seconds=1.0)
    mount.gate.check(support.PARK)
    report_steps(mount, -45.0, 40.0, -90.0, 2.0, age_seconds=1.0)
    assert refusal_of(mount, support.PARK)["reason"] == "cannot_be_checked"
    mount.point(-3.0, 40.0)
    mount.gate.check(support.PARK)


# ----------------------------------------------------------------------
# The meridian
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("side", "hour_angle"),
    [
        ("WEST", -3.0),
        ("WEST", 0.3),
        ("WEST", 0.4),
        ("WEST", 0.9),
        ("WEST", 3.0),
        ("EAST", -0.4),
        ("EAST", -0.3),
        ("EAST", 3.0),
    ],
)
def test_a_slew_across_the_meridian_is_allowed(
    mount: support.MadeUpMount, side: str, hour_angle: float
) -> None:
    """The mount decides about the side; the user allowed it on 2026-12-22."""
    mount.pier(side)
    mount.point(-3.0 if side == "WEST" else 3.0, 40.0)
    mount.gate.check(support.slew(hour_angle, 40.0))


@pytest.mark.parametrize("hour_angle", [0.5, 1.0])
def test_a_slew_past_the_meridian_is_checked_for_both_sides(
    mount: support.MadeUpMount, hour_angle: float
) -> None:
    """With a change of side the path is clear; without one it is not."""
    mount.point(-5.5, 5.0)
    start = (-5.5, 5.0, "WEST")
    assert lowest_altitude_on_slew(start, (hour_angle, -44.0, "EAST"), support.LATITUDE) > FLOOR
    assert lowest_altitude_on_slew(start, (hour_angle, -44.0, "WEST"), support.LATITUDE) < 0.0
    assert refusal_of(mount, support.slew(hour_angle, -44.0))["reason"] == "path_below_horizon"


@pytest.mark.parametrize(("side", "warns"), [("WEST", True), ("EAST", False)])
def test_a_slew_that_kept_its_side_is_logged_once(
    mount: support.MadeUpMount, caplog: pytest.LogCaptureFixture, side: str, warns: bool
) -> None:
    """Only when the telescope is past the limit on the side it is on."""
    write = support.slew(0.6, 40.0)
    mount.gate.note_sent(write, mount.gate.check(write))
    mount.point(0.6, 40.0)
    mount.pier(side)
    for _ in range(2):
        mount.gate.warn_if_side_was_kept(support.MOUNT)
    warnings = [record for record in caplog.records if "pier side" in record.getMessage()]
    assert len(warnings) == (1 if warns else 0)


@pytest.mark.parametrize("name", ["tracking on", "unpark", "hand move"])
def test_a_mount_past_the_meridian_limit_may_not_go_on(mount: support.MadeUpMount, name: str) -> None:
    """Without a change of side, half an hour past is too far."""
    mount.point(0.5, 40.0)
    details = refusal_of(mount, support.MOTIONS[name]())
    assert (details["reason"], details["pier_side"]) == ("past_meridian_limit", "WEST")


@pytest.mark.parametrize(
    ("ekos", "minutes", "allowed"),
    [
        (FlipOption(is_on=True, offset_deg=10.0), 39.0, True),
        (FlipOption(is_on=True, offset_deg=10.0), 41.0, False),
        (FlipOption(is_on=True, offset_deg=8.0), 35.0, True),
        (FlipOption(is_on=True, offset_deg=30.0), 41.0, False),
        (FlipOption(is_on=True, offset_deg=1.0), 19.0, True),
        (FlipOption(is_on=False, offset_deg=10.0), 21.0, False),
    ],
)
def test_the_commands_work_until_ekos_flips(
    mount: support.MadeUpMount, config: AppConfiguration, ekos: FlipOption, minutes: float, allowed: bool
) -> None:
    """Whatever Ekos is set to, 10 degrees past the meridian is the end."""
    write_flip_option(wayfinding_library_path(config), ekos)
    mount.point(minutes / 60.0, 40.0)
    for name in ("tracking on", "hand move"):
        if allowed:
            mount.gate.check(support.MOTIONS[name]())
        else:
            assert refusal_of(mount, support.MOTIONS[name]())["reason"] == "past_meridian_limit"


@pytest.mark.parametrize("side", ["WEST", "neither"])
def test_centering_goes_on_past_the_meridian_on_the_old_side(mount: support.MadeUpMount, side: str) -> None:
    """Slew, sync and slew again, 40 minutes past; a sync needs no side."""
    target = support.slew(2.0 / 3.0, 40.0)
    mount.gate.check(target)
    mount.point(2.0 / 3.0, 40.0)
    mount.pier(side)
    mount.gate.note_sent(support.SYNC_MODE, mount.gate.check(support.SYNC_MODE))
    solved = support.slew(0.7, 40.5)
    mount.gate.check_sync(support.MOUNT, solved.values["RA"], solved.values["DEC"])
    mount.gate.note_sent(solved, mount.gate.check(solved))
    if side == "WEST":
        mount.point(0.7, 40.5)
        mount.gate.check_slew(support.MOUNT, target.values["RA"], target.values["DEC"])


def test_the_limit_on_both_sides_is_off_until_the_user_sets_it(
    mount: support.MadeUpMount, config: AppConfiguration
) -> None:
    """The hour-angle limit of the settings still holds for a slew."""
    mount.gate.check(support.slew(-4.0, 40.0))
    config.update_config({
        "Observatory.Telescope": {"models": "Rig A", "active_telescope": "Rig A"},
        "Observatory.Telescope.Rig A": {
            "focal_length_mm": "450.0",
            "focal_ratio": "6.0",
            "hour_angle_limits_enabled": "true",
            "max_hour_angle_hours": "3.5",
        },
    })
    mount.gate._limits = None
    assert refusal_of(mount, support.slew(-4.0, 40.0))["reason"] == "hour_angle_limit"


# ----------------------------------------------------------------------
# Site, time, roof, and what cannot be checked
# ----------------------------------------------------------------------


def test_a_site_is_written_only_when_it_is_the_configured_one(mount: support.MadeUpMount) -> None:
    """A wrong site can be corrected one number at a time, not made wrong."""
    mount.report("GEOGRAPHIC_COORD", {"LAT": 0.0, "LONG": 0.0, "ELEV": 0.0})
    good = PendingWrite(
        support.MOUNT, "GEOGRAPHIC_COORD", {"LAT": support.LATITUDE, "LONG": 0.0, "ELEV": 0.0}
    )
    mount.gate.check(good)
    bad = PendingWrite(support.MOUNT, "GEOGRAPHIC_COORD", {"LAT": 39.74, "LONG": 0.0, "ELEV": 0.0})
    assert refusal_of(mount, bad)["reason"] == "site_mismatch"


@pytest.mark.parametrize(("offset_seconds", "allowed"), [(0.0, True), (20.0, True), (60.0, False)])
def test_a_time_is_written_only_when_it_is_the_computers(
    mount: support.MadeUpMount, offset_seconds: float, allowed: bool
) -> None:
    """The mount's clock may not be moved away from the computer's."""
    text = (datetime.now(UTC) + timedelta(seconds=offset_seconds)).strftime("%Y-%m-%dT%H:%M:%S")
    write = PendingWrite(support.MOUNT, "TIME_UTC", {"UTC": text, "OFFSET": "-7.00"})
    if allowed:
        mount.gate.check(write)
    else:
        assert refusal_of(mount, write)["reason"] == "time_unknown"
    unreadable = PendingWrite(support.MOUNT, "TIME_UTC", {"UTC": "tonight", "OFFSET": "0"})
    assert refusal_of(mount, unreadable)["reason"] == "time_unknown"


@pytest.mark.parametrize(
    "write",
    [
        support.switch("DOME_SHUTTER", "SHUTTER_CLOSE", "SHUTTER_OPEN", device=support.DOME),
        support.switch("DOME_PARK", "PARK", "UNPARK", device=support.DOME),
        support.switch("DOME_MOTION", "DOME_CCW", "DOME_CW", device=support.DOME),
    ],
    ids=lambda write: write.property_name,
)
def test_the_roof_closes_only_on_a_parked_mount(mount: support.MadeUpMount, write: PendingWrite) -> None:
    """A mount still on its way to park is not parked yet."""
    assert refusal_of(mount, write)["reason"] == "mount_not_parked"
    # INDI turns tracking off when a mount sets out to park.
    mount.track(False)
    mount.report("TELESCOPE_PARK", {"PARK": True, "UNPARK": False}, state=PyIndi.IPS_BUSY)
    assert refusal_of(mount, write)["reason"] == "mount_not_parked"
    mount.report("TELESCOPE_PARK", {"PARK": True, "UNPARK": False})
    mount.gate.check(write)


def test_the_roof_stays_open_over_a_mount_parked_at_the_wrong_place(mount: support.MadeUpMount) -> None:
    """The driver says parked, and the motors stand somewhere else."""
    close = support.switch("DOME_SHUTTER", "SHUTTER_CLOSE", "SHUTTER_OPEN", device=support.DOME)
    mount.track(False)
    report_steps(mount, -45.0, 40.0)
    mount.report("TELESCOPE_PARK", {"PARK": True, "UNPARK": False})

    assert refusal_of(mount, close)["reason"] == "mount_not_parked"
    report_steps(mount, -90.3, 90.2)
    mount.gate.check(close)


@pytest.mark.parametrize(
    "write",
    [
        PendingWrite(support.MOUNT, "HORIZONTAL_COORD", {"ALT": 45.0, "AZ": 90.0}),
        PendingWrite(support.MOUNT, "EQUATORIAL_COORD", {"RA": 5.0, "DEC": 45.0}),
        PendingWrite(support.MOUNT, "TARGET_EOD_COORD", {"RA": 5.0, "DEC": 45.0}),
        PendingWrite(support.MOUNT, "TELESCOPE_TRACK_RATE", {"TRACK_RATE_RA": 9000.0, "TRACK_RATE_DE": 0.0}),
        PendingWrite(support.MOUNT, "TELESCOPE_PARK_POSITION", {"PARK_HA": -9.0, "PARK_DEC": 0.0}),
        support.switch("TELESCOPE_HOME", "GO", "FIND", "SET"),
        support.switch("TELESCOPE_PARK_OPTION", "PARK_CURRENT"),
        support.switch("SAT_TRACKING_STAT", "SAT_TRACK", "SAT_HALT"),
        support.switch("ON_COORD_SET", "FLIP", "TRACK", "SLEW", "SYNC"),
        support.switch("TELESCOPE_TRACK_MODE", "TRACK_CUSTOM", "TRACK_SIDEREAL"),
        support.switch("A_DRIVERS_OWN_GOTO", "Preset 1"),
        support.switch("ALIGNLIST", "ALIGNLOADFILE", "ALIGNLISTCLEAR"),
        support.switch("ALIGNLIST", "ALIGNLISTADD", "ALIGNLISTCLEAR"),
    ],
    ids=lambda write: write.property_name,
)
def test_what_the_app_cannot_check_is_refused(mount: support.MadeUpMount, write: PendingWrite) -> None:
    """Every other way a mount driver offers to move is refused by name."""
    assert refusal_of(mount, write)["reason"] == "cannot_be_checked"


@pytest.mark.parametrize(
    "write",
    [
        support.switch("CONNECTION", "CONNECT", "DISCONNECT"),
        support.switch("TELESCOPE_SLEW_RATE", "4x", "1x"),
        support.switch("TELESCOPE_TRACK_MODE", "TRACK_LUNAR", "TRACK_SIDEREAL"),
        support.switch("ALIGNSYNCMODE", "ALIGNSTANDARDSYNC", "ALIGNAPPENDSYNC"),
        support.switch("ALIGNLIST", "ALIGNLISTCLEAR", "ALIGNLISTADD", "ALIGNLOADFILE"),
    ],
    ids=lambda write: write.property_name,
)
def test_settings_that_move_nothing_need_no_check(config: AppConfiguration, write: PendingWrite) -> None:
    """They go out with nothing known, so the app can connect."""
    assert MotionGate(config, PropertyReadings()).check(write) is WriteKind.HARMLESS


def test_other_devices_are_not_held_back(mount: support.MadeUpMount) -> None:
    """A camera's own settings are not the mount's business."""
    mount.report("CCD_EXPOSURE", {"CCD_EXPOSURE_VALUE": 0.0}, device="Camera")
    exposure = PendingWrite("Camera", "CCD_EXPOSURE", {"CCD_EXPOSURE_VALUE": 30.0})
    assert mount.gate.check(exposure) is WriteKind.HARMLESS


def test_a_fault_inside_the_check_is_a_refusal(
    mount: support.MadeUpMount, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An error in the check never lets the command through."""

    def broken(*_arguments: object) -> None:
        """Fail as a bug would.

        Raises
        ------
        ValueError
            Always.
        """
        raise ValueError("a bug")

    monkeypatch.setattr(motion_gate, "altitude_at", broken)
    assert refusal_of(mount, support.slew(-3.0, 40.0))["reason"] == "cannot_be_checked"


def test_the_refusal_is_not_an_error_the_drivers_swallow() -> None:
    """``except INDI_ERRORS`` does not catch it; ``ConflictError`` does."""
    assert not issubclass(UnsafeMotionError, INDI_ERRORS)
    assert issubclass(UnsafeMotionError, ConflictError)
    assert len({reason.value for reason in UnsafeMotionReason}) == len(UnsafeMotionReason)


# ----------------------------------------------------------------------
# No way around the gate
# ----------------------------------------------------------------------

SEND_METHODS = frozenset({
    "sendNewNumber",
    "sendNewSwitch",
    "sendNewText",
    "sendNewProperty",
    "sendOneBlob",
    "sendOneBlobFromBuffer",
    "startBlob",
    "connectDevice",
    "disconnectDevice",
})
"""Every method of the client library that sends something to a device."""


def test_every_send_goes_through_the_gated_client() -> None:
    """No module calls a send method except on the gated client.

    ``self.client`` in a controller is the gated client. Inside the client,
    ``super()`` reaches the library's own method and is allowed only in the
    four overrides, which hand it to ``_send_checked``.
    """
    root = Path(wayfindinglib.__file__).parent
    offenders = []
    for path in sorted(root.rglob("*.py")):
        if "test" in path.parts:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Attribute) or node.attr not in SEND_METHODS:
                continue
            owner = ast.unparse(node.value)
            relative = path.relative_to(root).as_posix()
            gated = owner == "self.client" and relative.startswith("drivers/indi/")
            in_client = relative == "drivers/indi_interface.py" and owner in ("self", "super()")
            if not (gated or in_client):
                offenders.append(f"{relative}:{node.lineno} {owner}.{node.attr}")
    assert offenders == []


def test_each_client_override_only_hands_on_to_the_check() -> None:
    """``super().sendNew...`` appears only as an argument of the check."""
    source = Path(wayfindinglib.__file__).parent / "drivers" / "indi_interface.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    handed_on = {
        id(call.args[0])
        for call in ast.walk(tree)
        if isinstance(call, ast.Call) and ast.unparse(call.func) == "self._send_checked"
    }
    direct = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and node.attr in SEND_METHODS
        and ast.unparse(node.value) == "super()"
    ]
    assert len({node.attr for node in direct}) == 4
    assert all(id(node) in handed_on for node in direct)


def test_the_client_library_has_no_other_send_method() -> None:
    """A new PyIndi with another way to send fails here first."""
    found = {name for name in dir(PyIndi.BaseClient) if name.startswith(("sendNew", "sendOne", "startBlob"))}
    assert found <= SEND_METHODS
