"""Purpose: Live tests of the mount safety check on the INDI simulators.

Description: The whole path runs for real: the public API
(`Wayfinder.observatory`), the worker process that holds the INDI client, an
``indiserver`` these tests start on a free port, and the INDI telescope and
dome simulators. Each command is tried where it is allowed and where it must
be refused. A second INDI client only listens; it works out the altitude of
every position the mount reports, so "never below the horizon" is judged from
outside the code under test.

Nothing real is touched (see `indi_server_support`).
"""

import math
import random
import threading
import time
from collections.abc import Callable, Generator, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import astropy.units as u
import pytest
from astropy.coordinates import TETE, AltAz, EarthLocation, SkyCoord
from astropy.time import Time

from astrometricslib import AppConfiguration, SkyPosition
from astrometricslib.exceptions import AstrometricsError, PermissionDeniedError
from simulator.errors import GuardError
from simulator.observatory_guard import FORBIDDEN_PORTS
from simulator.test import indi_server_support as support
from simulator.test import sun_support
from wayfindinglib import Wayfinder
from wayfindinglib.astronomy.coordinate_transforms import current_epoch_to_icrs
from wayfindinglib.astronomy.pointing_limits import angle_between_deg
from wayfindinglib.drivers.indi.pyindi_compatibility import PyIndi
from wayfindinglib.drivers.unsafe_motion import UnsafeMotionError
from wayfindinglib.observatory.control import hardware_operations

pytestmark = support.needs_indi_simulators

LOCATION = EarthLocation(lat=40.0 * u.deg, lon=-105.0 * u.deg, height=1500 * u.m)
"""The site in the simulator's settings."""

FLOOR = 2.0
"""The lowest altitude the app may point at, in degrees."""


class Listener(PyIndi.BaseClient):
    """Keeps every position the mount reports. It sends nothing."""

    def __init__(self) -> None:
        """Start with no reports."""
        super().__init__()
        self.positions: list[tuple[float, float, float]] = []

    def updateProperty(self, changed: PyIndi.Property) -> None:
        """Keep a position.

        Parameters
        ----------
        changed : `PyIndi.Property`
            What the server sent.
        """
        if changed.getName() == "EQUATORIAL_EOD_COORD":
            numbers = PyIndi.PropertyNumber(changed)
            self.positions.append((time.time(), numbers[0].getValue(), numbers[1].getValue()))


@dataclass
class World:
    """The running simulators and the two views of them.

    Attributes
    ----------
    wayfinder : `Wayfinder`
        The app's entry point.
    listener : `Listener`
        The outside view.
    config : `AppConfiguration`
        The settings in use.
    config_path : `pathlib.Path`
        Their file.
    port : `int`
        The INDI server's port.
    lock : `threading.Lock`
        Held while the listener's reports are read.
    mount_device : `str`
        The INDI name of the mount.
    """

    wayfinder: Wayfinder
    listener: Listener
    config: AppConfiguration
    config_path: Path
    port: int
    lock: threading.Lock = field(default_factory=threading.Lock)
    mount_device: str = support.MOUNT_DEVICE

    def switch(self, property_name: str) -> dict[str, bool]:
        """Read a switch as the listener sees it.

        Parameters
        ----------
        property_name : `str`
            The property of the mount.

        Returns
        -------
        states : `dict` [`str`, `bool`]
            Element name to on or off.
        """
        switch = self.listener.getDevice(self.mount_device).getSwitch(property_name)
        return {element.getName(): element.getState() == PyIndi.ISS_ON for element in switch}

    def is_busy(self) -> bool:
        """Say whether the mount reports that it slews or parks.

        Returns
        -------
        is_busy : `bool`
            `True` while it moves.
        """
        mount = self.listener.getDevice(self.mount_device)
        return PyIndi.IPS_BUSY in (
            mount.getNumber("EQUATORIAL_EOD_COORD").getState(),
            mount.getSwitch("TELESCOPE_PARK").getState(),
        )

    def altitude(self) -> float:
        """Return the mount's altitude now, worked out by Astropy.

        Returns
        -------
        altitude_deg : `float`
            Degrees above the horizon.
        """
        coordinates = self.listener.getDevice(self.mount_device).getNumber("EQUATORIAL_EOD_COORD")
        return altitudes([(time.time(), coordinates[0].getValue(), coordinates[1].getValue())])[0]

    def raw(self, property_name: str, element: str, value: object = "On") -> None:
        """Write one element with the public raw command.

        Parameters
        ----------
        property_name, element : `str`
            What to write, on the mount.
        value : `object`, optional
            The value.
        """
        self.wayfinder.observatory.equipment.set_device_property(
            self.mount_device, property_name, value, element=element
        )

    def slew(self, hour_angle: float, dec_deg: float, wait: bool = True) -> None:
        """Slew to an hour angle and declination, through the public API.

        Parameters
        ----------
        hour_angle : `float`
            Hours west of the meridian.
        dec_deg : `float`
            Declination of the date.
        wait : `bool`, optional
            Whether to wait until the mount arrives.
        """
        self.wayfinder.observatory.mount.slew(sky_position(hour_angle, dec_deg))
        if wait:
            time.sleep(0.6)
            wait_until(lambda: not self.is_busy(), 90.0)
            time.sleep(1.2)


def altitudes(positions: list[tuple[float, float, float]]) -> list[float]:
    """Work out altitudes with Astropy, not with the code under test.

    Parameters
    ----------
    positions : `list` [`tuple` [`float`, `float`, `float`]]
        Time, right ascension in hours and declination, of the date.

    Returns
    -------
    altitudes_deg : `list` [`float`]
        One altitude for each.
    """
    if not positions:
        return []
    # Moved by hand over the pole, the simulator reports declinations past 90.
    positions = [
        (when, ra_hours + 12.0, math.copysign(180.0, dec_deg) - dec_deg)
        if abs(dec_deg) > 90.0
        else (when, ra_hours, dec_deg)
        for when, ra_hours, dec_deg in positions
    ]
    times = Time([entry[0] for entry in positions], format="unix")
    frame = TETE(obstime=times)
    points = SkyCoord(
        ra=[entry[1] * 15.0 for entry in positions] * u.deg,
        dec=[entry[2] for entry in positions] * u.deg,
        frame=frame,
    )
    return list(points.transform_to(AltAz(obstime=times, location=LOCATION)).alt.deg)


def sky_position(hour_angle: float, dec_deg: float) -> SkyPosition:
    """Return the catalog position that is at an hour angle now.

    Parameters
    ----------
    hour_angle : `float`
        Hours west of the meridian.
    dec_deg : `float`
        Declination of the date.

    Returns
    -------
    position : `SkyPosition`
        The position in ICRS.
    """
    now = Time.now()
    sidereal = now.sidereal_time("apparent", longitude=LOCATION.lon).hour
    ra_deg, icrs_dec_deg = current_epoch_to_icrs(((sidereal - hour_angle) * 15.0) % 360.0, dec_deg, now)
    return SkyPosition(ra_deg=ra_deg, dec_deg=icrs_dec_deg)


def wait_until(condition: Callable[[], bool], timeout_s: float) -> None:
    """Wait for a condition, and fail when it does not come.

    Parameters
    ----------
    condition : `Callable`
        What to wait for.
    timeout_s : `float`
        The longest wait.
    """
    deadline = time.monotonic() + timeout_s
    while not condition():
        assert time.monotonic() < deadline, "the simulator did not get there in time"
        time.sleep(0.1)


def reason_of(action: Callable[[], object]) -> str:
    """Expect a refusal and return its reason.

    Parameters
    ----------
    action : `Callable`
        The command.

    Returns
    -------
    reason : `str`
        ``details["reason"]`` of the error.
    """
    with pytest.raises(UnsafeMotionError) as caught:
        action()
    return caught.value.details["reason"]


@contextmanager
def running_world(root: Path) -> Generator[World]:
    """Run the simulators, with the app in command of them.

    Parameters
    ----------
    root : `pathlib.Path`
        A temporary folder.

    Yields
    ------
    world : `World`
        The mount is connected, and still has the site it starts with.
    """
    with pytest.MonkeyPatch.context() as patch:
        with support.running_simulators(root, support.MOUNT_DRIVER, support.DOME_DRIVER) as port:
            config_path = support.write_settings(root, port)
            # The worker process reads its settings from this variable.
            patch.setenv("ASTROMETRICS_CONFIG_PATH", str(config_path))
            patch.setenv("ASTROMETRICS_CONFIG", str(config_path))
            patch.setenv(sun_support.SUN_FILE_VARIABLE, str(root / "sun.txt"))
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
                wait_until(
                    lambda: (
                        wayfinder.observatory.get_status(parts=["mount"]).mount.connection_status
                        == "Connected"
                    ),
                    30,
                )
                mount = listener.getDevice(support.MOUNT_DEVICE)
                wait_until(lambda: bool(mount.getNumber("EQUATORIAL_EOD_COORD")), 10)
                yield World(wayfinder, listener, config, config_path, port)
            finally:
                wayfinder.close()
                listener.disconnectServer()
                time.sleep(0.3)


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> Iterator[World]:
    """Run the simulators that the tests of this file share.

    Yields
    ------
    world : `World`
        See `running_world`.
    """
    with running_world(tmp_path_factory.mktemp("gate")) as shared:
        yield shared


@pytest.fixture
def ready(world: World) -> Iterator[World]:
    """Give the shared world, made ready (see `make_ready`).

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
    """Give a world of its own to a test that a sync before it would change.

    A mount that was synced parks where the sync says level is, which can be
    a degree below the real horizon.

    Yields
    ------
    world : `World`
        Just started, and made ready (see `make_ready`).
    """
    with running_world(tmp_path) as own:
        make_ready(own)
        yield own


def make_ready(world: World) -> None:
    """Open the dome and bring the mount high in the east.

    Parameters
    ----------
    world : `World`
        Its mount then tracks at 3 hours east, declination 40.
    """
    equipment = world.wayfinder.observatory.equipment
    site = world.listener.getDevice(support.MOUNT_DEVICE).getNumber("GEOGRAPHIC_COORD")
    if abs(site[0].getValue() - 40.0) > 0.01:
        world.raw("GEOGRAPHIC_COORD", "LAT", 40.0)
        time.sleep(0.5)
        world.raw("GEOGRAPHIC_COORD", "LONG", 255.0)
        time.sleep(0.5)
    shutter = world.listener.getDevice(support.DOME_DEVICE).getSwitch("DOME_SHUTTER")
    if shutter[0].getState() != PyIndi.ISS_ON or shutter.getState() == PyIndi.IPS_BUSY:
        equipment.set_device_property(support.DOME_DEVICE, "SPEEDS", 10.0, element="SHUTTER")
        equipment.set_device_property(support.DOME_DEVICE, "DOME_SHUTTER", element="SHUTTER_OPEN")
        wait_until(lambda: shutter.getState() != PyIndi.IPS_BUSY and shutter[0].getState() == 1, 60)
        time.sleep(0.5)
    coordinates = world.listener.getDevice(support.MOUNT_DEVICE).getNumber("EQUATORIAL_EOD_COORD")
    is_low = world.altitude() < 20.0
    # The simulator starts at the pole. From there, and from low in the sky,
    # the way to the start position can dip, so it goes by way of the pole.
    if is_low:
        # Up along the same hour angle first, which only raises the telescope.
        world.slew(hours_past_meridian(coordinates[0].getValue()), support.NEAR_POLE_DEC)
    if is_low or coordinates[1].getValue() > support.NEAR_POLE_DEC + 0.5:
        world.slew(-3.0, support.NEAR_POLE_DEC)
    world.slew(-3.0, 40.0)


def test_only_simulators_on_a_free_port_are_used(tmp_path: Path) -> None:
    """A real driver or a real service's port is refused before connecting."""
    for port in FORBIDDEN_PORTS:
        with pytest.raises(GuardError):
            support.driver_programs(port)
        with pytest.raises(GuardError):
            support.write_settings(tmp_path, port)
    with pytest.raises(GuardError), support.running_simulators(tmp_path, "indi_eq500x_telescope"):
        pass


def test_a_mount_with_no_site_and_a_closed_dome_is_not_moved(world: World) -> None:
    """As the simulators start: site 0, 0 and the dome closed."""
    mount = world.wayfinder.observatory.mount
    assert reason_of(lambda: mount.slew(sky_position(-3.0, 40.0))) == "site_mismatch"
    world.raw("GEOGRAPHIC_COORD", "LAT", 40.0)
    time.sleep(0.5)
    assert reason_of(lambda: world.raw("GEOGRAPHIC_COORD", "LONG", 241.0)) == "site_mismatch"
    world.raw("GEOGRAPHIC_COORD", "LONG", 255.0)
    time.sleep(0.5)
    # Next to the pole, so that nothing but the dome stands in the way.
    near_pole = sky_position(-3.0, support.NEAR_POLE_DEC)
    assert reason_of(lambda: mount.slew(near_pole)) == "enclosure_closed"
    mount.stop()


def test_an_allowed_slew_arrives(ready: World) -> None:
    """A target high in the east is reached, and the mount tracks it."""
    ready.slew(-2.0, 30.0)
    assert ready.altitude() == pytest.approx(63.6, abs=0.3)
    assert ready.switch("TELESCOPE_TRACK_STATE")["TRACK_ON"]


@pytest.mark.parametrize(
    ("altitude", "allowed"), [(-20.0, False), (-0.1, False), (1.9, False), (2.1, True), (15.0, True)]
)
def test_a_target_is_judged_at_the_floor(ready: World, altitude: float, allowed: bool) -> None:
    """Just below the floor is refused and the mount stays; above it goes."""
    dec_deg = altitude - 90.0 + 40.0
    before = ready.altitude()
    if allowed:
        ready.slew(-0.05, dec_deg)
        assert ready.altitude() == pytest.approx(altitude, abs=0.1)
        return
    assert reason_of(lambda: ready.slew(-0.05, dec_deg)) == "below_altitude_limit"
    time.sleep(1.0)
    assert not ready.is_busy()
    assert ready.altitude() == pytest.approx(before, abs=0.1)


def test_a_slew_just_past_the_meridian_is_allowed_and_tracks(ready: World) -> None:
    """The simulator changes sides, and nothing stops its tracking there."""
    assert ready.switch("TELESCOPE_PIER_SIDE")["PIER_WEST"]
    ready.slew(0.67, 40.0)
    assert ready.switch("TELESCOPE_PIER_SIDE")["PIER_EAST"]
    time.sleep(5.0)
    assert ready.switch("TELESCOPE_TRACK_STATE")["TRACK_ON"]
    assert ready.altitude() == pytest.approx(82.3, abs=2.0)


def test_a_mount_on_the_old_side_past_the_meridian_can_be_synced_and_slewed(ready: World) -> None:
    """Moved there by hand, because a slew makes the simulator change sides."""
    mount = ready.wayfinder.observatory.mount
    ready.slew(-0.1, 40.0)
    ready.raw("TELESCOPE_SLEW_RATE", "3x")
    time.sleep(0.3)
    mount.move("west")
    wait_until(lambda: hours_past_meridian(ready.listener.positions[-1][1]) > 0.65, 15.0)
    mount.move("west", start=False)
    time.sleep(1.0)
    assert ready.switch("TELESCOPE_PIER_SIDE")["PIER_WEST"]
    assert reason_of(lambda: mount.set_tracking(True)) == "past_meridian_limit"
    assert reason_of(lambda: mount.move("east")) == "past_meridian_limit"
    mount._sync(sky_position(0.7, 40.5))
    time.sleep(0.6)
    assert ready.listener.positions[-1][2] == pytest.approx(40.5, abs=0.05)
    ready.slew(0.7, 40.0)
    assert ready.switch("TELESCOPE_TRACK_STATE")["TRACK_ON"]
    # Put the simulator's own offset back to nearly nothing.
    mount._sync(sky_position(0.7, 40.0))


def test_a_mount_whose_clock_is_wrong_is_not_moved(ready: World) -> None:
    """The mount is told a time ten minutes off, as another program could."""
    mount = ready.wayfinder.observatory.mount
    form = "%Y-%m-%dT%H:%M:%S"
    wrong = (datetime.now(UTC) + timedelta(minutes=10)).strftime(form)
    support.set_property(ready.port, f"{support.MOUNT_DEVICE}.TIME_UTC.UTC;OFFSET={wrong};-7")
    time.sleep(1.0)
    assert reason_of(lambda: ready.slew(-2.0, 40.0)) == "time_unknown"
    assert reason_of(lambda: ready.raw("TIME_UTC", "UTC", wrong)) == "time_unknown"
    mount.set_tracking(False)
    ready.raw("TIME_UTC", "UTC", datetime.now(UTC).strftime(form))
    time.sleep(1.0)
    ready.slew(-2.0, 40.0)


def test_a_slew_that_would_dip_is_refused(ready: World) -> None:
    """The slew that took the bare simulator below the horizon."""
    ready.slew(-5.5, 5.0)
    assert reason_of(lambda: ready.slew(-0.1, -40.0)) == "path_below_horizon"


def test_a_missing_site_stops_every_motion_but_no_stop(ready: World) -> None:
    """The setting is read again at once, and Denver is not used instead."""
    mount = ready.wayfinder.observatory.mount
    text = ready.config_path.read_text(encoding="utf-8")
    try:
        ready.config_path.write_text(
            text.replace('latitude = "40.0"', "").replace('longitude = "-105.0"', ""), encoding="utf-8"
        )
        time.sleep(2.5)
        assert reason_of(lambda: mount.slew(sky_position(-2.0, 40.0))) == "site_unknown"
        assert reason_of(lambda: mount.set_tracking(True)) == "site_unknown"
        assert reason_of(lambda: mount.move("north")) == "site_unknown"
        mount.move("north", start=False)
        mount.set_tracking(False)
        mount.stop()
    finally:
        ready.config_path.write_text(text, encoding="utf-8")
        time.sleep(2.5)
    mount.set_tracking(True)


def test_a_hand_move_starts_and_stops(ready: World) -> None:
    """The words of the public API work, and both ends are sent."""
    mount = ready.wayfinder.observatory.mount
    before = ready.altitude()
    mount.move("south")
    time.sleep(1.0)
    assert ready.switch("TELESCOPE_MOTION_NS")["MOTION_SOUTH"]
    mount.move("south", start=False)
    wait_until(lambda: not ready.switch("TELESCOPE_MOTION_NS")["MOTION_SOUTH"], 3.0)
    assert ready.altitude() < before - 0.5


def test_quick_taps_on_an_arrow_leave_the_mount_standing_still(
    ready: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The release may overtake the press, and then nothing may start."""
    pressed = threading.Event()
    read_policy = hardware_operations.require_authoritative

    def note_and_read(*arguments: object) -> None:
        """Say that the press has reached the library, then go on."""
        pressed.set()
        read_policy(*arguments)

    monkeypatch.setattr(hardware_operations, "require_authoritative", note_and_read)
    mount = ready.wayfinder.observatory.mount
    ready.slew(-3.0, 40.0)
    ready.raw("TELESCOPE_SLEW_RATE", "3x")
    chance = random.Random(4)
    with ThreadPoolExecutor(1) as pool:
        for tap in range(30):
            direction = ("north", "west", "south", "east")[tap % 4]
            pressed.clear()
            press = pool.submit(mount.move, direction)
            assert pressed.wait(5.0)
            time.sleep(chance.choice([0.0, 0.002, 0.01, 0.05]))
            mount.move(direction, start=False)
            press.result()
            time.sleep(0.4)
            for name in ("TELESCOPE_MOTION_NS", "TELESCOPE_MOTION_WE"):
                assert not any(ready.switch(name).values()), f"tap {tap} left {name} on"
    before = ready.listener.positions[-1]
    time.sleep(2.0)
    after = ready.listener.positions[-1]
    assert after[1:] == pytest.approx(before[1:], abs=0.002)


def test_a_hand_move_that_is_never_stopped_ends_above_the_floor(ready: World) -> None:
    """The client ends it; nobody sends a stop. A slew still leads up."""
    mount = ready.wayfinder.observatory.mount
    ready.slew(-0.1, 0.0)
    ready.raw("TELESCOPE_SLEW_RATE", "4x")
    time.sleep(0.3)
    start = len(ready.listener.positions)
    mount.move("south")
    time.sleep(1.0)
    wait_until(lambda: not ready.switch("TELESCOPE_MOTION_NS")["MOTION_SOUTH"], 20.0)
    time.sleep(0.5)
    lowest = min(altitudes(ready.listener.positions[start:]))
    assert FLOOR <= lowest < 15.0
    ready.raw("TELESCOPE_SLEW_RATE", "3x")
    ready.slew(-0.1, FLOOR + 1.0 - 90.0 + 40.0)
    assert reason_of(lambda: mount.move("south")) == "below_altitude_limit"
    # Up and down with this axis differ between drivers, so neither starts.
    assert reason_of(lambda: mount.move("north")) == "below_altitude_limit"
    ready.slew(-0.1, 20.0)
    assert ready.altitude() > 50.0


def from_the_sun(world: World, sun: tuple[float, float], start: int) -> list[float]:
    """Return how far from the Sun the mount was, as the listener saw it.

    Parameters
    ----------
    world : `World`
        The simulators.
    sun : `tuple` [`float`, `float`]
        The Sun's right ascension in hours and declination, of the date.
    start : `int`
        The first of the listener's reports to use.

    Returns
    -------
    angles_deg : `list` [`float`]
        One for each report.
    """
    # The angle does not depend on where right ascension begins.
    return [angle_between_deg((ra, dec), sun) for _when, ra, dec in world.listener.positions[start:]]


def test_the_sun_is_kept_out_until_a_filter_is_confirmed(ready: World) -> None:
    """Refused without the word, slewed with it, and an arrow stops short.

    The Sun is made up: 30 degrees south of where the mount stands, at any
    hour of the day.
    """
    mount = ready.wayfinder.observatory.mount
    sun_file = ready.config_path.parent / "sun.txt"
    sun = (hours_to_right_ascension(-3.0), 10.0)
    target = sky_position(-3.0, 13.0)
    sun_support.place_sun(sun_file, *sun)
    try:
        # A mount that follows a star reports nothing new: keep the last one.
        start = len(ready.listener.positions) - 1
        with pytest.raises(UnsafeMotionError) as refused:
            mount.slew(target)
        assert refused.value.details["confirm"] == "solar_filter"
        assert refused.value.details["value"] == pytest.approx(3.0, abs=0.2)
        time.sleep(1.0)
        assert min(from_the_sun(ready, sun, start)) > 29.0

        # An arrow that nobody lets go ends before the zone of 10 degrees.
        ready.raw("TELESCOPE_SLEW_RATE", "4x")
        time.sleep(0.3)
        mount.move("south")
        time.sleep(1.0)
        wait_until(lambda: not ready.switch("TELESCOPE_MOTION_NS")["MOTION_SOUTH"], 20.0)
        time.sleep(1.0)
        ready.raw("TELESCOPE_SLEW_RATE", "3x")
        assert 10.0 <= min(from_the_sun(ready, sun, start)) < 25.0

        mount.slew(target, solar_filter_attached=True)
        time.sleep(0.6)
        wait_until(lambda: not ready.is_busy(), 90.0)
        time.sleep(1.2)
        assert from_the_sun(ready, sun, -1)[0] == pytest.approx(3.0, abs=0.3)

        # Inside, the arrows are free. The way out ends the confirmation.
        before = ready.listener.positions[-1][2]
        mount.move("south")
        time.sleep(1.0)
        mount.move("south", start=False)
        time.sleep(1.0)
        assert ready.listener.positions[-1][2] != pytest.approx(before, abs=0.2)
        ready.slew(-3.0, 40.0)
        with pytest.raises(UnsafeMotionError):
            mount.slew(target)
    finally:
        sun_file.unlink()


@pytest.mark.parametrize("worker_dies", [False, True])
def test_tracking_is_turned_off_when_the_target_sets(ready: World, worker_dies: bool) -> None:
    """A target a few seconds above the floor in the west is let go there.

    Also when the process that sends the commands is killed meanwhile: the
    next request starts a new one, which goes on watching.
    """
    mount = ready.wayfinder.observatory.mount
    ready.slew(4.0, 20.0)
    # Find the hour angle where this declination stands just above the floor.
    candidates = [4.0 + step / 1000.0 for step in range(8000)]
    now = time.time()
    heights = altitudes([(now, hours_to_right_ascension(0.0) - hour, 20.0) for hour in candidates])
    lead = 0.25 if worker_dies else 0.15
    hour_angle = next(hour for hour, height in zip(candidates, heights, strict=True) if height < FLOOR + lead)
    start = len(ready.listener.positions)
    ready.slew(hour_angle, 20.0)
    assert ready.switch("TELESCOPE_TRACK_STATE")["TRACK_ON"]
    if worker_dies:
        time.sleep(4.0)
        ready.wayfinder.observatory._context._worker_client._process.kill()
        time.sleep(0.5)
        ready.wayfinder.observatory.get_status(parts=["mount"])
    wait_until(lambda: ready.switch("TELESCOPE_TRACK_STATE")["TRACK_OFF"], 150.0)
    assert ready.altitude() == pytest.approx(FLOOR, abs=0.05)
    assert min(altitudes(ready.listener.positions[start:])) > FLOOR - 0.05
    time.sleep(1.0)
    assert reason_of(lambda: mount.set_tracking(True)) == "below_altitude_limit"


def hours_to_right_ascension(hour_angle: float) -> float:
    """Return the right ascension of the date at an hour angle now.

    Parameters
    ----------
    hour_angle : `float`
        Hours west of the meridian.

    Returns
    -------
    ra_hours : `float`
        Right ascension in hours.
    """
    return (Time.now().sidereal_time("apparent", longitude=LOCATION.lon).hour - hour_angle) % 24.0


def hours_past_meridian(ra_hours: float) -> float:
    """Return how far west of the meridian a right ascension is now.

    Right ascension starts again at 0 after 24 hours, so two of them cannot be
    compared with ``<``. This distance can.

    Parameters
    ----------
    ra_hours : `float`
        Right ascension of the date, in hours.

    Returns
    -------
    hour_angle : `float`
        Hours west of the meridian, from -12 to 12.
    """
    sidereal = Time.now().sidereal_time("apparent", longitude=LOCATION.lon).hour
    return (sidereal - ra_hours + 12.0) % 24.0 - 12.0


def test_tracking_goes_on_and_off(ready: World) -> None:
    """Both directions, high in the sky."""
    mount = ready.wayfinder.observatory.mount
    mount.set_tracking(False)
    wait_until(lambda: ready.switch("TELESCOPE_TRACK_STATE")["TRACK_OFF"], 3.0)
    mount.set_tracking(True)
    wait_until(lambda: ready.switch("TELESCOPE_TRACK_STATE")["TRACK_ON"], 3.0)


def test_a_sync_is_allowed_only_above_the_horizon(ready: World) -> None:
    """A small correction is taken; "you point at the ground" is not."""
    mount = ready.wayfinder.observatory.mount
    mount._sync(sky_position(-3.0, 40.5))
    time.sleep(0.6)
    assert ready.listener.positions[-1][2] == pytest.approx(40.5, abs=0.05)
    mount._sync(sky_position(-3.0, 40.0))
    assert reason_of(lambda: mount._sync(sky_position(-3.0, 55.0))) == "sync_too_far"
    ready.slew(-0.1, 5.0 - 90.0 + 40.0)
    assert reason_of(lambda: mount._sync(sky_position(-0.1, 1.0 - 90.0 + 40.0))) == "below_altitude_limit"
    time.sleep(0.6)
    assert ready.altitude() == pytest.approx(5.0, abs=0.1)


def test_a_sync_near_the_pole_is_refused_and_a_slew_away_from_it_is_not(ready: World) -> None:
    """A mount starts the night at the pole; there the hour axis is unknown."""
    mount = ready.wayfinder.observatory.mount
    ready.slew(-5.5, 89.0)
    assert reason_of(lambda: mount._sync(sky_position(4.0, 89.0))) == "sync_too_far"
    ready.slew(-3.0, 40.0)
    mount._sync(sky_position(-3.0, 40.2))
    mount._sync(sky_position(-3.0, 40.0))


def test_monitor_mode_ends_a_hand_move_and_then_sends_nothing(ready: World) -> None:
    """The mode is switched on while a hand move and tracking run.

    The hand move ends, because its release would be refused. Tracking goes
    on, and what happens to the mount afterwards is not the app's business.
    """
    observatory = ready.wayfinder.observatory
    ready.slew(-0.1, 0.0)
    ready.raw("TELESCOPE_TRACK_STATE", "TRACK_ON")
    ready.raw("TELESCOPE_SLEW_RATE", "3x")
    time.sleep(0.3)
    observatory.mount.move("south")
    wait_until(lambda: ready.switch("TELESCOPE_MOTION_NS")["MOTION_SOUTH"], 5.0)
    try:
        observatory.safety.set_mode("monitor")
        wait_until(lambda: not any(ready.switch("TELESCOPE_MOTION_NS").values()), 5.0)
        assert ready.switch("TELESCOPE_TRACK_STATE")["TRACK_ON"]
        for refused in (observatory.mount.stop, lambda: observatory.mount.move("south")):
            with pytest.raises(PermissionDeniedError):
                refused()
        # Another program moves the mount below the floor; the app lets it.
        support.set_property(ready.port, f"{support.MOUNT_DEVICE}.TELESCOPE_MOTION_NS.MOTION_SOUTH=On")
        wait_until(lambda: ready.altitude() < FLOOR - 0.5, 60.0)
        assert ready.switch("TELESCOPE_MOTION_NS")["MOTION_SOUTH"]
    finally:
        # The test ends the move, not the app.
        support.set_property(ready.port, f"{support.MOUNT_DEVICE}.TELESCOPE_ABORT_MOTION.ABORT=On")
        observatory.safety.set_mode("shadow")
        observatory.safety.set_mode("control")
    time.sleep(1.0)
    ready.slew(-3.0, 40.0)


def test_raw_writes_pass_the_same_check(ready: World) -> None:
    """The panel for single properties is no way around it."""
    ready.raw("TELESCOPE_TRACK_STATE", "TRACK_OFF")
    wait_until(lambda: ready.switch("TELESCOPE_TRACK_STATE")["TRACK_OFF"], 3.0)
    ready.raw("TELESCOPE_TRACK_STATE", "TRACK_ON")
    wait_until(lambda: ready.switch("TELESCOPE_TRACK_STATE")["TRACK_ON"], 3.0)
    assert reason_of(lambda: ready.raw("EQUATORIAL_EOD_COORD", "DEC", -80.0)) == "below_altitude_limit"
    assert reason_of(lambda: ready.raw("TELESCOPE_HOME", "GO")) == "cannot_be_checked"
    assert reason_of(lambda: ready.raw("TELESCOPE_PARK_POSITION", "PARK_HA", -9.0)) == "cannot_be_checked"
    assert (
        reason_of(lambda: ready.raw("TELESCOPE_TRACK_RATE", "TRACK_RATE_RA", 9000.0)) == "cannot_be_checked"
    )
    # What was refused is not shown as if it had been set.
    shown = ready.wayfinder.observatory.get_status(parts=["mount"]).mount
    assert shown.dec_deg == pytest.approx(40.0, abs=0.5)


def test_park_and_unpark(ready: World) -> None:
    """The simulator parks level, so only a slew takes it out again."""
    mount = ready.wayfinder.observatory.mount
    set_property = ready.wayfinder.observatory.equipment.set_device_property
    refusal = reason_of(lambda: set_property(support.DOME_DEVICE, "DOME_SHUTTER", element="SHUTTER_CLOSE"))
    assert refusal == "mount_not_parked"
    mount.park()
    time.sleep(1.0)
    wait_until(lambda: not ready.is_busy(), 90.0)
    assert reason_of(mount.unpark) == "below_altitude_limit"
    ready.slew(-3.0, 40.0)
    assert ready.switch("TELESCOPE_PARK")["UNPARK"]


def test_a_park_below_the_horizon_is_refused_and_stops_the_mount(ready: World) -> None:
    """The park position is changed behind the app's back."""
    mount = ready.wayfinder.observatory.mount
    position = f"{support.MOUNT_DEVICE}.TELESCOPE_PARK_POSITION.PARK_HA;PARK_DEC="
    try:
        support.set_property(ready.port, position + "-7;0")
        time.sleep(1.0)
        assert ready.switch("TELESCOPE_TRACK_STATE")["TRACK_ON"]
        assert reason_of(mount.park) == "park_below_horizon"
        wait_until(lambda: ready.switch("TELESCOPE_TRACK_STATE")["TRACK_OFF"], 3.0)
        assert not ready.is_busy()
        assert not ready.switch("TELESCOPE_PARK")["PARK"]
        assert ready.altitude() > 50.0
    finally:
        support.set_property(ready.port, position + "-6;0")


def test_no_sequence_of_allowed_calls_goes_below_the_horizon(fresh: World) -> None:
    """Sixty random commands, most of them aimed low, some left running.

    Commands that are refused are part of the test. The listener's lowest
    altitude over the whole run is what counts. Only a park may end level.
    """
    mount = fresh.wayfinder.observatory.mount
    chance = random.Random(185)
    start = len(fresh.listener.positions)
    refused = 0
    commands: list[tuple[float, str]] = []
    for _ in range(60):
        action = chance.choice(["slew", "slew", "jog", "jog", "track", "stop", "raw", "sync", "park"])
        sent_at = time.time()
        try:
            if action == "slew":
                fresh.slew(chance.uniform(-8.0, 8.0), chance.uniform(-50.0, 85.0), wait=chance.random() < 0.7)
            elif action == "jog":
                fresh.raw("TELESCOPE_SLEW_RATE", chance.choice(["2x", "3x", "4x"]))
                mount.move(chance.choice(["N", "S", "E", "W", "NE", "SE", "SW", "NW"]))
                time.sleep(chance.uniform(0.2, 6.0))
                if chance.random() < 0.7:
                    mount.stop()
            elif action == "track":
                mount.set_tracking(chance.random() < 0.7)
            elif action == "stop":
                mount.stop()
            elif action == "raw":
                fresh.raw("EQUATORIAL_EOD_COORD", "DEC", chance.uniform(-60.0, 60.0))
            elif action == "park":
                # Sometimes the next command comes while it still parks.
                mount.park()
                time.sleep(chance.uniform(0.0, 20.0))
            else:
                _, ra_hours, dec_deg = fresh.listener.positions[-1]
                # Up to a bit more than what is taken over.
                dec_deg = max(-90.0, min(90.0, dec_deg + chance.uniform(-11.0, 11.0)))
                ra_hours = (ra_hours + chance.uniform(-0.7, 0.7)) % 24.0
                ra_deg, icrs_dec_deg = current_epoch_to_icrs(ra_hours * 15.0, dec_deg, Time.now())
                mount._sync(SkyPosition(ra_deg=ra_deg, dec_deg=icrs_dec_deg))
            commands.append((sent_at, action))
        except AstrometricsError:
            refused += 1
    time.sleep(5.0)
    mount.stop()
    readings = fresh.listener.positions[start:]
    heights = altitudes(readings)
    lowest = min(heights)
    print(f"allowed {len(commands)}, refused {refused}, lowest altitude {lowest:.4f} degrees")
    assert len(commands) >= 10
    assert refused >= 5
    # A park ends level, at 0. The simulator's clock and the moment a reading
    # arrives differ from Astropy's by up to a second or two, and a second is
    # 0.003 degrees of altitude. No other command may come near the horizon.
    for (when, _, _), height in zip(readings, heights, strict=True):
        if height < 0.0:
            # A stop or a tracking command leaves a parked mount where it is.
            sent = [name for sent_at, name in commands if sent_at <= when and name not in ("stop", "track")]
            last = sent[-1] if sent else None
            assert last == "park", f"{height:.4f} degrees after {last}"
    assert lowest >= -0.01
