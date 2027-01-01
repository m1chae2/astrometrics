"""Purpose: Live tests of ending a session on the INDI simulators.

Description: ``observatory.stop`` ends whatever goes on and parks the mount
when asked. It runs for real here: the public API, the worker process that
holds the INDI client, an ``indiserver`` these tests start on a free port, the
INDI telescope simulator, and the login to the telescope computer. KStars is
closed, so no night runs. A second INDI client only listens, so what the mount
did is judged from outside the code under test.

Nothing real is touched (see `indi_server_support`).
"""

import time
from collections.abc import Iterator

import pytest

from astrometricslib import AppConfiguration
from simulator.test import indi_server_support as support
from simulator.test.telescope_support import private_bus, running_telescope
from simulator.test.test_motion_gate_live import Listener, World, wait_until
from wayfindinglib import Wayfinder
from wayfindinglib.drivers.unsafe_motion import UnsafeMotionError
from wayfindinglib.observatory.control import hardware_operations

pytestmark = support.needs_indi_simulators


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> Iterator[World]:
    """Run the mount and the telescope computer, with the app in command.

    Yields
    ------
    world : `World`
        The mount is connected and has the site of the settings.
    """
    root = tmp_path_factory.mktemp("run")
    with (
        pytest.MonkeyPatch.context() as patch,
        private_bus() as bus_address,
        running_telescope(root, root, bus_address),
        support.running_simulators(root, support.MOUNT_DRIVER) as port,
    ):
        config_path = support.write_settings(root, port)
        # The worker process reads its settings from this variable.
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
            wait_until(
                lambda: (
                    wayfinder.observatory.get_status(parts=["mount"]).mount.connection_status == "Connected"
                ),
                30,
            )
            mount = listener.getDevice(support.MOUNT_DEVICE)
            wait_until(lambda: bool(mount.getNumber("EQUATORIAL_EOD_COORD")), 10)
            support.set_property(
                port, f"{support.MOUNT_DEVICE}.GEOGRAPHIC_COORD.LAT;LONG;ELEV=40.0;255.0;1500"
            )
            time.sleep(1.0)
            yield World(wayfinder, listener, config, config_path, port)
        finally:
            wayfinder.close()
            listener.disconnectServer()
            time.sleep(0.3)


@pytest.fixture
def ready(world: World) -> World:
    """Give the mount, which tracks in the east.

    Returns
    -------
    world : `World`
        It points at 3 hours east, declination 40.
    """
    world.slew(-3.0, support.NEAR_POLE_DEC)
    world.slew(-3.0, 40.0)
    return world


def test_a_stop_ends_a_slew_far_from_its_target(ready: World) -> None:
    """The mount stands still, and does not go on by itself."""
    ready.slew(-1.0, 5.0, wait=False)
    wait_until(ready.is_busy, 20)
    begin = time.monotonic()
    ready.wayfinder.observatory.mount.stop()
    assert time.monotonic() - begin < 1.0
    wait_until(lambda: not ready.is_busy(), 2.0)

    assert ready.listener.positions[-1][2] > 10.0
    time.sleep(1.0)
    assert not ready.is_busy()


def test_stop_and_park_that_is_not_safe_stops_the_mount(ready: World) -> None:
    """The park position is changed behind the app's back."""
    position = f"{support.MOUNT_DEVICE}.TELESCOPE_PARK_POSITION.PARK_HA;PARK_DEC="
    try:
        support.set_property(ready.port, position + "-7;0")
        time.sleep(1.0)
        with pytest.raises(UnsafeMotionError) as refusal:
            ready.wayfinder.observatory.stop(park=True)
    finally:
        support.set_property(ready.port, position + "-6;0")

    assert refusal.value.details["reason"] == "park_below_horizon"
    wait_until(lambda: ready.switch("TELESCOPE_TRACK_STATE")["TRACK_OFF"], 3.0)
    assert not ready.switch("TELESCOPE_PARK")["PARK"]


def test_stop_and_park_works_in_a_slew(ready: World) -> None:
    """The mount arrives at its park position and stays there."""
    ready.slew(-1.0, 5.0, wait=False)
    wait_until(ready.is_busy, 20)
    ready.wayfinder.observatory.stop(park=True)
    wait_until(lambda: ready.switch("TELESCOPE_PARK")["PARK"] and not ready.is_busy(), 90)

    time.sleep(1.0)
    assert ready.switch("TELESCOPE_PARK")["PARK"]
