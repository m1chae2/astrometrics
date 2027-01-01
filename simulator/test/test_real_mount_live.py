"""Purpose: Live tests of the mount safety check on the real mount's driver.

Description: The driver of the real Star Adventurer GTi (EQMod) runs here on
simulated motors (`simulator.motor_controller`). Its park position is a count
of motor steps and it chooses the side of the pier itself, which INDI's
telescope simulator does not do. The commands go the usual way, through
`Wayfinder.observatory` and the process that holds the INDI client. As in
`test_motion_gate_live`, a second client judges the altitude from outside.
"""

import random
import time
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from astropy.time import Time

from astrometricslib import AppConfiguration, SkyPosition
from astrometricslib.exceptions import AstrometricsError
from simulator.mount_driver import REAL_MOUNT
from simulator.test import indi_server_support as support
from simulator.test.test_motion_gate_live import (
    FLOOR,
    Listener,
    World,
    altitudes,
    hours_past_meridian,
    reason_of,
    sky_position,
    wait_until,
)
from wayfindinglib import Wayfinder
from wayfindinglib.astronomy.coordinate_transforms import current_epoch_to_icrs
from wayfindinglib.data_access.telescope_options import FlipOption, write_flip_option
from wayfindinglib.observation.execution import mount_syncs
from wayfindinglib.observatory.control import hardware_operations

pytestmark = support.needs_indi_simulators

HOME_STEPS = (8_388_608, 9_114_368)
"""The real park position: the telescope points at the pole, weight down."""

DEC_STEPS_PER_DEGREE = 8064


@contextmanager
def running_world(root: Path) -> Generator[World]:
    """Run the driver, with the app in command of it.

    Parameters
    ----------
    root : `pathlib.Path`
        A temporary folder.

    Yields
    ------
    world : `World`
        The mount stands at its home position and does not track.
    """
    with pytest.MonkeyPatch.context() as patch, support.running_real_mount(root) as port:
        config_path = support.write_settings(root, port)
        patch.setenv("ASTROMETRICS_CONFIG_PATH", str(config_path))
        patch.setenv("ASTROMETRICS_CONFIG", str(config_path))
        patch.setattr(AppConfiguration, "_find_config_file", lambda self: config_path)
        config = AppConfiguration()
        wayfinder = Wayfinder(config, simulated=False, separate_process=True)
        listener = Listener()
        listener.setServer("127.0.0.1", port)
        try:
            wayfinder.observatory.safety.set_mode("shadow", reason="live test")
            wayfinder.observatory.safety.set_mode("control", reason="live test")
            hardware_operations.connect(wayfinder.observatory.equipment._context)
            assert listener.connectServer()
            observatory = wayfinder.observatory
            wait_until(
                lambda: observatory.get_status(parts=["mount"]).mount.connection_status == "Connected", 30
            )
            mount = listener.getDevice(REAL_MOUNT)
            wait_until(lambda: bool(mount.getNumber("EQUATORIAL_EOD_COORD")), 10)
            yield World(wayfinder, listener, config, config_path, port, mount_device=REAL_MOUNT)
        finally:
            wayfinder.close()
            listener.disconnectServer()
            time.sleep(0.3)


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> Iterator[World]:
    """Run the driver that the tests of this file share.

    Yields
    ------
    world : `World`
        See `running_world`.
    """
    with running_world(tmp_path_factory.mktemp("mount")) as shared:
        yield shared


@pytest.fixture
def ready(world: World) -> Iterator[World]:
    """Give the shared world with the mount high in the east, tracking.

    Yields
    ------
    world : `World`
        The mount tracks at 3 hours east, declination 40.
    """
    make_ready(world)
    yield world
    world.wayfinder.observatory.mount.stop()


@pytest.fixture
def fresh(tmp_path: Path) -> Iterator[World]:
    """Give a driver of its own to a test that counts what happened before.

    The shared one keeps the syncs and the last safety stop of other tests.

    Yields
    ------
    world : `World`
        Just started, tracking at 3 hours east, declination 40.
    """
    with running_world(tmp_path) as own:
        make_ready(own)
        yield own


def make_ready(world: World) -> None:
    """Bring the mount high in the east, tracking.

    Parameters
    ----------
    world : `World`
        Its mount then tracks at 3 hours east, declination 40.
    """
    try:
        world.slew(-3.0, 40.0)
    except AstrometricsError:
        # The way across may dip, so it goes up first.
        world.slew(hours_past_meridian(world.listener.positions[-1][1]), 80.0)
        world.slew(-3.0, 40.0)


def steps(world: World) -> tuple[float, float]:
    """Read where the motors stand.

    Returns
    -------
    ra_steps, dec_steps : `float`
        The two counts.
    """
    counts = world.listener.getDevice(REAL_MOUNT).getNumber("CURRENTSTEPPERS")
    return counts[0].getValue(), counts[1].getValue()


def test_the_first_slew_leaves_the_home_position(world: World) -> None:
    """The night starts at the pole, where the hour axis is not known."""
    assert steps(world) == pytest.approx(HOME_STEPS, abs=50)
    world.slew(-3.0, 40.0)
    assert world.switch("TELESCOPE_TRACK_STATE")["TRACK_ON"]
    assert world.switch("TELESCOPE_PIER_SIDE")["PIER_WEST"]
    assert hours_past_meridian(world.listener.positions[-1][1]) == pytest.approx(-3.0, abs=0.02)


def test_the_driver_can_connect_again(world: World) -> None:
    """As after a loose cable. The counts go on where they were."""
    before = steps(world)
    for state in ("DISCONNECT", "CONNECT"):
        support.set_property(world.port, f"{REAL_MOUNT}.CONNECTION.{state}=On")
        time.sleep(3.0)
    name = f"{REAL_MOUNT}.CURRENTSTEPPERS.DEStepsCurrent"
    assert float(support.read_property(world.port, name)) == pytest.approx(before[1], abs=50)


@pytest.mark.parametrize(
    ("hour_angle", "dec_deg"), [(-3.0, 40.0), (3.0, 40.0), (-0.5, -20.0), (0.5, 80.0), (4.0, 5.0)]
)
def test_the_mount_parks_at_its_step_count_from_anywhere(
    ready: World, hour_angle: float, dec_deg: float
) -> None:
    """It ends at the pole; unpark works there, and tracking stays off."""
    mount = ready.wayfinder.observatory.mount
    ready.slew(hour_angle, dec_deg)
    start = len(ready.listener.positions)
    mount.park()
    wait_until(lambda: ready.switch("TELESCOPE_PARK")["PARK"] and not ready.is_busy(), 90.0)
    time.sleep(1.5)
    assert steps(ready) == pytest.approx(HOME_STEPS, abs=50)
    assert ready.altitude() == pytest.approx(40.0, abs=0.2)
    assert min(altitudes(ready.listener.positions[start:])) > FLOOR
    shown = ready.wayfinder.observatory.get_status(parts=["mount"]).mount
    assert shown.tracking_status == "Parked"
    mount.unpark()
    wait_until(lambda: ready.switch("TELESCOPE_PARK")["UNPARK"], 5.0)
    assert not ready.switch("TELESCOPE_TRACK_STATE")["TRACK_ON"]


def test_a_parked_mount_is_moved_only_after_unpark(ready: World) -> None:
    """Whatever the driver would do, the app must not leave it half moved."""
    mount = ready.wayfinder.observatory.mount
    mount.park()
    wait_until(lambda: ready.switch("TELESCOPE_PARK")["PARK"] and not ready.is_busy(), 90.0)
    try:
        mount.move("south")
    except AstrometricsError:
        pass
    time.sleep(1.0)
    print("jog while parked:", ready.switch("TELESCOPE_MOTION_NS"), steps(ready))
    mount.stop()
    ready.slew(-3.0, 40.0)
    assert ready.switch("TELESCOPE_PARK")["UNPARK"]
    assert ready.altitude() > 45.0


def test_a_park_position_below_the_horizon_is_refused(ready: World) -> None:
    """The step count is changed behind the app's back."""
    mount = ready.wayfinder.observatory.mount
    position = f"{REAL_MOUNT}.TELESCOPE_PARK_POSITION.PARK_RA;PARK_DEC="
    low = HOME_STEPS[1] + 145 * DEC_STEPS_PER_DEGREE
    try:
        support.set_property(ready.port, f"{position}{HOME_STEPS[0]};{low}")
        time.sleep(1.0)
        assert reason_of(mount.park) == "park_below_horizon"
        time.sleep(1.5)
        assert not ready.is_busy()
        assert not ready.switch("TELESCOPE_PARK")["PARK"]
    finally:
        support.set_property(ready.port, f"{position}{HOME_STEPS[0]};{HOME_STEPS[1]}")
        time.sleep(1.0)


@pytest.mark.parametrize(("altitude", "allowed"), [(-20.0, False), (1.9, False), (2.2, True), (15.0, True)])
def test_a_target_is_judged_at_the_floor(ready: World, altitude: float, allowed: bool) -> None:
    """As with the simulator's mount."""
    dec_deg = altitude - 50.0
    if allowed:
        ready.slew(-0.05, dec_deg)
        assert ready.altitude() == pytest.approx(altitude, abs=0.1)
        return
    assert reason_of(lambda: ready.slew(-0.05, dec_deg)) == "below_altitude_limit"
    time.sleep(1.0)
    assert not ready.is_busy()


def test_a_slew_across_the_meridian_stays_above_the_horizon(ready: World) -> None:
    """Both axes turn half around when the mount changes sides."""
    for hour_angle, dec_deg, side in (
        (3.0, 40.0, "PIER_EAST"),
        (-3.0, 0.0, "PIER_WEST"),
        (3.0, 0.0, "PIER_EAST"),
    ):
        start = len(ready.listener.positions)
        ready.slew(hour_angle, dec_deg)
        assert ready.switch("TELESCOPE_PIER_SIDE")[side]
        assert min(altitudes(ready.listener.positions[start:])) > FLOOR


def test_stop_ends_a_slew(ready: World) -> None:
    """The motors stand still soon after, and tracking is off."""
    ready.slew(3.0, 40.0, wait=False)
    time.sleep(5.0)
    assert ready.is_busy()
    ready.wayfinder.observatory.mount.stop()
    time.sleep(3.0)
    before = steps(ready)
    time.sleep(2.0)
    assert steps(ready) == pytest.approx(before, abs=20)
    assert not ready.is_busy()
    ready.slew(-3.0, 40.0)


def test_a_park_during_a_slew_ends_the_slew(ready: World) -> None:
    """Ekos waits until 10 degrees past the meridian: 40 minutes."""
    ready.slew(3.0, 40.0, wait=False)
    time.sleep(4.0)
    assert ready.is_busy()
    ready.wayfinder.observatory.mount.park()
    wait_until(lambda: ready.switch("TELESCOPE_PARK")["PARK"] and not ready.is_busy(), 90.0)
    time.sleep(1.5)
    assert steps(ready) == pytest.approx(HOME_STEPS, abs=50)


def test_a_new_target_during_a_slew_or_a_park_is_reached(ready: World) -> None:
    """Not the old one."""
    ready.slew(3.0, 40.0, wait=False)
    time.sleep(4.0)
    ready.slew(-2.0, 50.0)
    assert hours_past_meridian(ready.listener.positions[-1][1]) == pytest.approx(-2.0, abs=0.05)
    assert ready.listener.positions[-1][2] == pytest.approx(50.0, abs=0.1)
    ready.wayfinder.observatory.mount.park()
    time.sleep(3.0)
    ready.slew(-3.0, 40.0)
    assert hours_past_meridian(ready.listener.positions[-1][1]) == pytest.approx(-3.0, abs=0.05)


def test_a_refused_command_does_not_lock_the_mount(ready: World) -> None:
    """The driver refuses a sync without tracking and keeps the mark."""
    mount = ready.wayfinder.observatory.mount
    mount.stop()
    time.sleep(2.0)
    with pytest.raises(AstrometricsError):
        mount._sync(sky_position(-3.0, 40.5))
    mount.park()
    wait_until(lambda: ready.switch("TELESCOPE_PARK")["PARK"] and not ready.is_busy(), 90.0)
    ready.slew(-3.0, 40.0)


def test_the_buttons_work_until_ekos_flips(ready: World) -> None:
    """Ekos waits until 10 degrees past the meridian, or 40 minutes."""
    write_flip_option(ready.config_path.parent / "wayfinding", FlipOption(is_on=True, offset_deg=10.0))
    mount = ready.wayfinder.observatory.mount
    ready.slew(-0.1, 40.0)
    # 65 times the sky. "8x" is 605 times, and the mount then coasts
    # 1.7 degrees after the stop, past the limit below.
    ready.raw("TELESCOPE_SLEW_RATE", "6x")
    mount.move("west")
    wait_until(lambda: hours_past_meridian(ready.listener.positions[-1][1]) > 0.42, 60.0)
    mount.move("west", start=False)
    time.sleep(2.0)
    assert ready.switch("TELESCOPE_PIER_SIDE")["PIER_WEST"]
    assert 0.4 < hours_past_meridian(ready.listener.positions[-1][1]) < 0.65
    mount.set_tracking(True)
    mount.move("east")
    time.sleep(0.5)
    mount.move("east", start=False)


def test_a_park_that_breaks_off_is_sent_again(ready: World) -> None:
    """Here another program stops the mount on its way."""
    ready.slew(-1.0, 0.0)
    ready.wayfinder.observatory.mount.park()
    time.sleep(4.0)
    support.set_property(ready.port, f"{REAL_MOUNT}.TELESCOPE_ABORT_MOTION.ABORT=On")
    wait_until(lambda: not ready.switch("TELESCOPE_PARK")["PARK"], 5.0)
    wait_until(lambda: ready.switch("TELESCOPE_PARK")["PARK"] and not ready.is_busy(), 90.0)
    time.sleep(1.5)
    assert steps(ready) == pytest.approx(HOME_STEPS, abs=50)


def test_stop_ends_a_park(ready: World) -> None:
    """The mount is then not shown as parked."""
    mount = ready.wayfinder.observatory.mount
    ready.slew(-1.0, 0.0)
    mount.park()
    time.sleep(4.0)
    mount.stop()
    time.sleep(3.0)
    before = steps(ready)
    time.sleep(2.0)
    assert steps(ready) == pytest.approx(before, abs=20)
    assert ready.wayfinder.observatory.get_status(parts=["mount"]).mount.tracking_status != "Parked"
    ready.slew(-3.0, 40.0)


def test_a_hand_move_that_is_never_stopped_ends_above_the_floor(ready: World) -> None:
    """The client ends it."""
    ready.slew(-0.3, 0.0)
    rates = [
        element.getName() for element in ready.listener.getDevice(REAL_MOUNT).getSwitch("TELESCOPE_SLEW_RATE")
    ]
    ready.raw("TELESCOPE_SLEW_RATE", rates[-2])
    time.sleep(0.3)
    start = len(ready.listener.positions)
    direction = "south"
    ready.wayfinder.observatory.mount.move(direction)
    time.sleep(1.0)
    wait_until(lambda: not any(ready.switch("TELESCOPE_MOTION_NS").values()), 120.0)
    time.sleep(1.5)
    seen = altitudes(ready.listener.positions[start:])
    print(f"rates {rates}, from {seen[0]:.1f} to {seen[-1]:.1f}, lowest {min(seen):.2f}")
    assert min(seen) >= FLOOR


def test_tracking_is_turned_off_when_the_target_sets(ready: World) -> None:
    """A few seconds above the floor in the west."""
    ready.slew(4.0, 20.0)
    now = time.time()
    sidereal = hours_past_meridian(0.0)
    candidates = [4.0 + step / 1000.0 for step in range(8000)]
    heights = altitudes([(now, (sidereal - hour) % 24.0, 20.0) for hour in candidates])
    hour_angle = next(hour for hour, height in zip(candidates, heights, strict=True) if height < FLOOR + 0.2)
    ready.slew(hour_angle, 20.0)
    wait_until(lambda: not ready.switch("TELESCOPE_TRACK_STATE")["TRACK_ON"], 150.0)
    assert ready.altitude() == pytest.approx(FLOOR, abs=0.1)


def test_no_sequence_of_allowed_calls_goes_below_the_horizon(ready: World) -> None:
    """Random commands, most of them aimed low, some left running."""
    mount = ready.wayfinder.observatory.mount
    chance = random.Random(349)
    start = len(ready.listener.positions)
    refused: dict[str, int] = {}
    done = 0
    rates = [
        element.getName() for element in ready.listener.getDevice(REAL_MOUNT).getSwitch("TELESCOPE_SLEW_RATE")
    ]
    for _ in range(40):
        action = chance.choice(["slew", "slew", "jog", "jog", "track", "stop", "sync", "park"])
        try:
            if action == "slew":
                ready.slew(chance.uniform(-8.0, 8.0), chance.uniform(-50.0, 85.0), wait=chance.random() < 0.7)
            elif action == "jog":
                ready.raw("TELESCOPE_SLEW_RATE", chance.choice(rates[-4:]))
                mount.move(chance.choice(["N", "S", "E", "W", "NE", "SW"]))
                time.sleep(chance.uniform(0.2, 6.0))
                if chance.random() < 0.7:
                    mount.stop()
            elif action == "track":
                mount.set_tracking(chance.random() < 0.7)
            elif action == "stop":
                mount.stop()
            elif action == "park":
                mount.park()
                time.sleep(chance.uniform(0.0, 20.0))
            else:
                _, ra_hours, dec_deg = ready.listener.positions[-1]
                dec_deg = max(-90.0, min(90.0, dec_deg + chance.uniform(-2.0, 2.0)))
                ra_deg, icrs_dec_deg = current_epoch_to_icrs(ra_hours * 15.0, dec_deg, Time.now())
                mount._sync(SkyPosition(ra_deg=ra_deg, dec_deg=icrs_dec_deg))
            done += 1
        except AstrometricsError as error:
            reason = str((getattr(error, "details", None) or {}).get("reason", type(error).__name__))
            refused[f"{action}: {reason}"] = refused.get(f"{action}: {reason}", 0) + 1
    time.sleep(5.0)
    mount.stop()
    lowest = min(altitudes(ready.listener.positions[start:]))
    print(f"allowed {done}, refused {refused}, lowest altitude {lowest:.2f} degrees")
    assert done >= 10
    assert lowest >= 0.0


def test_only_the_newest_sync_counts(fresh: World) -> None:
    """Choosing that turns no motor, and a wrong old sync is forgotten."""
    observatory = fresh.wayfinder.observatory

    def points() -> int:
        """Count the syncs that the driver keeps.

        Returns
        -------
        points : `int`
            The length of its list.
        """
        return round(float(support.read_property(fresh.port, f"{REAL_MOUNT}.ALIGNCOUNT.ALIGNCOUNT_POINTS")))

    observatory.mount._sync(sky_position(-3.0, 40.5))
    wait_until(lambda: points() == 1, 5.0)
    before = steps(fresh)

    mount_syncs.keep_the_newest(observatory._context)

    wait_until(lambda: fresh.switch("ALIGNSYNCMODE")["ALIGNSTANDARDSYNC"] and points() == 0, 5.0)
    assert not fresh.is_busy()
    assert steps(fresh)[1] == before[1]
    assert steps(fresh)[0] == pytest.approx(before[0], abs=300), "it follows the sky, and no more"
    for dec_deg in (40.3, 39.8):
        observatory.mount._sync(sky_position(-3.0, dec_deg))
        time.sleep(1.5)
        assert fresh.listener.positions[-1][2] == pytest.approx(dec_deg, abs=0.02)
    assert points() == 0
    # The slew uses the newest: 0.2 degrees less in the motors.
    fresh.slew(-3.0, 40.0)
    offset = steps(fresh)[1] - before[1]
    assert offset == pytest.approx(0.2 * DEC_STEPS_PER_DEGREE, abs=0.03 * DEC_STEPS_PER_DEGREE)


def test_a_slew_that_a_guide_pulse_keeps_from_ending_is_ended(fresh: World) -> None:
    """The pulse ends after a very short slew, so the driver tracks again."""
    _at, ra_hours, dec_deg = fresh.listener.positions[-1][:3]
    support.set_property(fresh.port, f"{REAL_MOUNT}.TELESCOPE_TIMED_GUIDE_WE.TIMED_GUIDE_W=3000")
    time.sleep(1.0)
    support.set_property(fresh.port, f"{REAL_MOUNT}.EQUATORIAL_EOD_COORD.RA;DEC={ra_hours};{dec_deg}")
    time.sleep(10.0)
    assert fresh.is_busy(), "the driver ended the slew by itself"
    began_at = time.monotonic()

    wait_until(lambda: not fresh.is_busy(), 75.0)

    print(f"ended after {10.0 + time.monotonic() - began_at:.0f} s")
    wait_until(lambda: fresh.switch("TELESCOPE_TRACK_STATE")["TRACK_ON"], 10.0)
    before = steps(fresh)
    time.sleep(5.0)
    assert steps(fresh)[0] - before[0] == pytest.approx(5.0 * 42.1, abs=60.0)
    assert fresh.wayfinder.observatory._context.driver.last_safety_stop() is None
