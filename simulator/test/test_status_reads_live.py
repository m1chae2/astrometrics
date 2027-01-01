"""Purpose: Live test that reading a status leaves the devices alone.

Description: The user may run the telescope with Ekos while this app is open.
So reading a status may not switch a device on. This runs the whole path for
real: the public API, the backend's telescope and guiding services, the worker
process that holds the INDI client, and an ``indiserver`` with mount, dome and
camera simulators that these tests start on a free port. The devices start
switched off. A second INDI client only listens and says what is on.

Nothing real is touched (see `indi_server_support`).
"""

import os
import sqlite3
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import dataclass

import pytest

from astrometricslib import AppConfiguration
from astrometricslib.exceptions import PermissionDeniedError
from backend.services.observatory.alignment_service import AlignmentService
from backend.services.observatory.guiding_service import GuidingService
from backend.services.observatory.telescope_service import TelescopeService
from simulator.observatory import REFUSING_SSH_SCRIPT
from simulator.test import indi_server_support as support
from wayfindinglib import Wayfinder
from wayfindinglib.drivers.indi.pyindi_compatibility import PyIndi
from wayfindinglib.observatory.control import hardware_operations
from wayfindinglib.observatory.control.control_status import STATUS_PARTS

pytestmark = support.needs_indi_simulators

DEVICES = (support.MOUNT_DEVICE, support.DOME_DEVICE, "CCD Simulator")


class Listener(PyIndi.BaseClient):
    """Keeps each change the server reports to a switch that turns a device on.

    It sends nothing.
    """

    def __init__(self) -> None:
        """Start with no changes."""
        super().__init__()
        self.changes: list[str] = []

    def updateProperty(self, changed: PyIndi.Property) -> None:
        """Keep the name of a device whose connection switch was answered.

        Parameters
        ----------
        changed : `PyIndi.Property`
            What the server sent.
        """
        if changed.getName() == "CONNECTION":
            self.changes.append(changed.getDeviceName())


@dataclass
class World:
    """The running simulators, the app over them and an outside view.

    Attributes
    ----------
    wayfinder : `Wayfinder`
        The app's entry point.
    telescope : `TelescopeService`
        What the app's status poll and ``telescope:status`` read.
    listener : `Listener`
        The outside view.
    port : `int`
        The INDI server's port.
    """

    wayfinder: Wayfinder
    telescope: TelescopeService
    listener: Listener
    port: int

    def switched_on(self) -> set[str]:
        """Return the devices that are on, as the listener sees them.

        Returns
        -------
        names : `set` [`str`]
            Their names.
        """
        return {
            name
            for name in DEVICES
            if self.listener.getDevice(name).getSwitch("CONNECTION")[0].getState() == PyIndi.ISS_ON
        }

    def read_everything(self) -> None:
        """Read every status there is, as the app, a script or an AI does."""
        self.wayfinder.observatory.get_status(parts=[part for part in STATUS_PARTS if part != "remote"])
        self.telescope.get_status()
        self.telescope.get_recent_status()

    def database(self) -> list[str]:
        """Return everything in the wayfinding database as text.

        Returns
        -------
        lines : `list` [`str`]
            The database written out as SQL.
        """
        path = self.wayfinder.observatory._context.butler.library_path / "wayfinding.db"
        with closing(sqlite3.connect(path)) as connection:
            return list(connection.iterdump())


def wait_until(condition: Callable[[], bool], timeout_s: float = 20.0) -> None:
    """Wait for a condition, and fail when it does not come.

    Parameters
    ----------
    condition : `Callable`
        What to wait for.
    timeout_s : `float`, optional
        The longest wait.
    """
    deadline = time.monotonic() + timeout_s
    while not condition():
        assert time.monotonic() < deadline, "the simulators did not get there in time"
        time.sleep(0.1)


@pytest.fixture
def world(tmp_path_factory: pytest.TempPathFactory) -> Iterator[World]:
    """Run the simulators, switched off, with the app over them.

    Yields
    ------
    world : `World`
        The app has not connected yet.
    """
    root = tmp_path_factory.mktemp("reads")
    with pytest.MonkeyPatch.context() as patch:
        # There is no telescope computer here, so ssh refuses. A computer with
        # an SSH server of its own would answer otherwise.
        # Windows does not run the script, and has no such server by default.
        if sys.platform != "win32":
            programs = root / "bin"
            programs.mkdir()
            (programs / "ssh").symlink_to(REFUSING_SSH_SCRIPT)
            patch.setenv("PATH", str(programs), prepend=os.pathsep)
        drivers = (support.MOUNT_DRIVER, support.DOME_DRIVER, support.CAMERA_DRIVER)
        with support.running_simulators(root, *drivers) as port:
            config_path = support.write_settings(root, port)
            # The worker process reads its settings from this variable.
            patch.setenv("ASTROMETRICS_CONFIG_PATH", str(config_path))
            patch.setenv("ASTROMETRICS_CONFIG", str(config_path))
            patch.setattr(AppConfiguration, "_find_config_file", lambda self: config_path)
            wayfinder = Wayfinder(AppConfiguration(), simulated=False, separate_process=True)
            telescope = TelescopeService(
                guiding_service=GuidingService(wayfinder.observatory),
                wayfinder=wayfinder,
                alignment_service=AlignmentService(observatory_api=wayfinder.observatory),
            )
            listener = Listener()
            listener.setServer("127.0.0.1", port)
            try:
                assert listener.connectServer()
                wait_until(
                    lambda: all(
                        (device := listener.getDevice(name)) and device.getSwitch("CONNECTION")
                        for name in DEVICES
                    )
                )
                yield World(wayfinder, telescope, listener, port)
            finally:
                wayfinder.close()
                listener.disconnectServer()
                time.sleep(0.3)


def test_status_reads_leave_the_devices_and_the_database_alone(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    """Reads switch nothing on; only the connect command does.

    Parameters
    ----------
    world : `World`
        The simulators and the app.
    caplog : `pytest.LogCaptureFixture`
        Keeps the log.
    """
    observatory = world.wayfinder.observatory
    equipment = observatory.equipment
    assert world.switched_on() == set()

    def connected() -> set[str]:
        """Return the devices the app knows of.

        Returns
        -------
        names : `set` [`str`]
            Their names.
        """
        return set(observatory.get_status(parts=["equipment"]).equipment.indi_devices)

    for mode in ("monitor", "control"):
        if mode == "control":
            observatory.safety.set_mode("shadow", reason="live test")
        observatory.safety.set_mode(mode, reason="live test")
        world.read_everything()
        wait_until(lambda: connected() == set(DEVICES))
        # The app reads the alignments in a thread of its own. The first time,
        # that makes the empty tables a new database does not have yet.
        wait_until(lambda: all(thread.name != "alignment-attempts" for thread in threading.enumerate()))
        before = world.database()
        caplog.clear()
        for _ in range(3):
            world.read_everything()
        time.sleep(1.0)
        assert world.switched_on() == set()
        assert world.listener.changes == []
        assert world.database() == before
        assert observatory.get_status(parts=["mount"]).mount.connection_status == "Disconnected"
        # The app says once that PHD2 is not running. Windows takes seconds to
        # refuse a closed port, so that line can come this late.
        problems = [record.message for record in caplog.records if record.levelname in {"WARNING", "ERROR"}]
        assert [line for line in problems if not line.startswith("PHD2 connection to ")] == []

        if mode == "monitor":
            # Connecting only listens.
            hardware_operations.connect(equipment._context)
            time.sleep(1.0)
            assert world.listener.changes == []

    hardware_operations.connect(equipment._context)
    wait_until(lambda: world.switched_on() == set(DEVICES))
    wait_until(lambda: observatory.get_status(parts=["mount"]).mount.connection_status == "Connected")
    # The connection exists already, and the command still answers.
    hardware_operations.connect(equipment._context)

    # Another program switches a device off; the reads leave it off.
    support.set_property(world.port, f"{support.MOUNT_DEVICE}.CONNECTION.DISCONNECT=On")
    wait_until(lambda: support.MOUNT_DEVICE not in world.switched_on())
    changes = len(world.listener.changes)
    for _ in range(3):
        world.read_everything()
    time.sleep(1.0)
    assert support.MOUNT_DEVICE not in world.switched_on()
    assert len(world.listener.changes) == changes


def test_the_first_connect_switches_the_devices_on(world: World) -> None:
    """One connect is enough, also when nothing was read before it.

    Parameters
    ----------
    world : `World`
        The simulators and the app.
    """
    world.wayfinder.observatory.safety.set_mode("shadow", reason="live test")
    world.wayfinder.observatory.safety.set_mode("control", reason="live test")
    hardware_operations.connect(world.wayfinder.observatory.equipment._context)
    wait_until(lambda: world.switched_on() == set(DEVICES))


def test_in_monitor_mode_no_setting_reaches_a_device(world: World) -> None:
    """The devices are on, as when Ekos runs them, and nothing is sent.

    The raw setting is tried through the public API and, past its check, on
    the session itself, which is where every write goes out.

    Parameters
    ----------
    world : `World`
        The simulators and the app.
    """
    observatory = world.wayfinder.observatory
    observatory.safety.set_mode("shadow", reason="live test")
    observatory.safety.set_mode("control", reason="live test")
    hardware_operations.connect(observatory.equipment._context)
    wait_until(lambda: world.switched_on() == set(DEVICES))
    mount = world.listener.getDevice(support.MOUNT_DEVICE)
    wait_until(lambda: bool(mount.getSwitch("TELESCOPE_SLEW_RATE")))

    def rate() -> str:
        """Return the slew rate that is on, as the listener sees it.

        Returns
        -------
        name : `str`
            The name of the element.
        """
        rates = mount.getSwitch("TELESCOPE_SLEW_RATE")
        return next(element.getName() for element in rates if element.getState() == PyIndi.ISS_ON)

    names = [element.getName() for element in mount.getSwitch("TELESCOPE_SLEW_RATE")]
    allowed, refused = [name for name in names if name != rate()][:2]
    setting = (support.MOUNT_DEVICE, "TELESCOPE_SLEW_RATE", "On")
    # The same write arrives while the app is in command.
    observatory.equipment.set_device_property(*setting, element=allowed)
    wait_until(lambda: rate() == allowed)

    observatory.safety.set_mode("monitor", reason="live test")
    session = observatory._context.driver
    changes = len(world.listener.changes)
    for write in (
        lambda: observatory.equipment.set_device_property(*setting, element=refused),
        lambda: observatory.equipment.set_device_property(
            support.MOUNT_DEVICE, "CONNECTION", element="DISCONNECT"
        ),
        lambda: session.set_property(support.MOUNT_DEVICE, "TELESCOPE_SLEW_RATE", refused, "On"),
        lambda: session.set_property(support.MOUNT_DEVICE, "CONNECTION", "DISCONNECT", "On"),
        lambda: session.abort_motion(),
        lambda: session.capture_image(1.0),
    ):
        with pytest.raises(PermissionDeniedError, match="Ekos"):
            write()
    time.sleep(1.0)
    assert rate() == allowed
    assert world.switched_on() == set(DEVICES)
    assert len(world.listener.changes) == changes
