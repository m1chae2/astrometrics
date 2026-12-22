"""Purpose: Tests of what the gated INDI client really hands to the library.

Description: Several threads send to a mount: the caller, a stop, and the
motion watch. The client library keeps one copy of each property for all of
them, and the mount's reports overwrite it. These tests use real PyIndi
property objects and record what reaches the library's send methods. No server
is involved.
"""

import time
from pathlib import Path
from typing import Any

import pytest

from astrometricslib import AppConfiguration
from astrometricslib.exceptions import HardwareError
from wayfindinglib.drivers.indi import motion_gate
from wayfindinglib.drivers.indi.mount_writes import WriteKind
from wayfindinglib.drivers.indi.property_readings import read_elements
from wayfindinglib.drivers.indi.pyindi_compatibility import PyIndi, PyIndiStub
from wayfindinglib.drivers.indi.test import motion_gate_support as support
from wayfindinglib.drivers.indi_interface import IndiInterface
from wayfindinglib.drivers.unsafe_motion import UnsafeMotionError

pytestmark = pytest.mark.skipif(isinstance(PyIndi, PyIndiStub), reason="PyIndi is not installed.")


class SharedDevice:
    """A device with the one copy of each property that all threads get."""

    def __init__(self) -> None:
        """Build the properties a mount has."""
        self.coordinates = PyIndi.PropertyNumber(2)
        self.abort = PyIndi.PropertySwitch(1)
        for vector, name, elements in (
            (self.coordinates, "EQUATORIAL_EOD_COORD", ("RA", "DEC")),
            (self.abort, "TELESCOPE_ABORT_MOTION", ("ABORT",)),
        ):
            vector.setDeviceName(support.MOUNT)
            vector.setName(name)
            for index, element in enumerate(elements):
                vector[index].setName(element)

    def getProperty(self, name: str) -> Any:  # ruff: ignore[invalid-function-name] (PyIndi's own name)
        """Return a property by its name.

        Returns
        -------
        vector : `Any`
            The shared copy.
        """
        return next((vector for vector in (self.coordinates, self.abort) if vector.getName() == name), None)


class Client(IndiInterface):
    """The real client with a device of its own and no server."""

    device: SharedDevice

    def getDevice(self, name: str) -> SharedDevice:  # ruff: ignore[invalid-function-name] (PyIndi's own name)
        """Return the only device.

        Returns
        -------
        device : `SharedDevice`
            The device.
        """
        return self.device


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Client:
    """Build a client whose library notes what it is given.

    Returns
    -------
    client : `Client`
        ``client.sent`` lists the values that would go to the mount.
    """
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: tmp_path / "config.toml")
    monkeypatch.setattr(motion_gate, "computer_clock_is_synchronized", lambda: True)
    config = AppConfiguration()
    config.update_config(support.SITE_SETTINGS)
    client = Client(config)
    client.device = SharedDevice()
    client.sent = []
    client.motion_gate.readings = support.MadeUpMount(config).readings
    for method in ("sendNewNumber", "sendNewSwitch"):
        monkeypatch.setattr(
            PyIndi.BaseClient, method, lambda self, vector: client.sent.append(read_elements(vector))
        )
    client.motion_watch.close()
    return client


def coordinates(hour_angle: float = -2.0, dec_deg: float = 40.0) -> dict[str, float]:
    """Return coordinates that are at an hour angle now.

    Returns
    -------
    values : `dict` [`str`, `float`]
        The values to send.
    """
    return dict(support.slew(hour_angle, dec_deg).values)


def test_a_report_during_the_check_does_not_change_what_is_sent(
    client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The mount says where it is while the slew is being checked."""
    check = client.motion_gate.check

    def report_then_check(write: Any) -> Any:
        """Overwrite the shared copy, as the library's own thread does.

        Returns
        -------
        kind : `WriteKind`
            The gate's answer.
        """
        client.device.coordinates[0].setValue(1.0)
        client.device.coordinates[1].setValue(-80.0)
        return check(write)

    monkeypatch.setattr(client.motion_gate, "check", report_then_check)
    wanted = coordinates()
    client.send_values(support.MOUNT, "EQUATORIAL_EOD_COORD", wanted)
    assert client.sent == [wanted]


def test_the_values_reach_a_device_that_is_no_mount(client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    """A dome or a focuser gets the new values too, not the old ones."""
    monkeypatch.setattr(client.motion_gate, "check", lambda write: WriteKind.HARMLESS)
    client.device.coordinates.setDeviceName("Focuser")
    client.device.coordinates.setName("ABS_FOCUS_POSITION")
    client.send_values("Focuser", "ABS_FOCUS_POSITION", {"RA": 3.0})
    assert client.sent == [{"RA": 3.0, "DEC": 0.0}]


def test_a_refused_command_leaves_the_shared_copy_alone(client: Client) -> None:
    """Another thread may be about to send it."""
    before = read_elements(client.device.coordinates)
    with pytest.raises(UnsafeMotionError):
        client.send_values(support.MOUNT, "EQUATORIAL_EOD_COORD", coordinates(-9.0, -10.0))
    assert client.sent == []
    assert read_elements(client.device.coordinates) == before


def test_a_slew_that_was_being_prepared_does_not_follow_a_stop(client: Client) -> None:
    """The user stopped the mount while it unparked."""
    asked = time.monotonic_ns()
    client.send_values(support.MOUNT, "TELESCOPE_ABORT_MOTION", {"ABORT": True})
    with pytest.raises(HardwareError, match="stopped before"):
        client.send_values(support.MOUNT, "EQUATORIAL_EOD_COORD", coordinates(), asked)
    assert client.sent == [{"ABORT": True}]
    client.send_values(support.MOUNT, "EQUATORIAL_EOD_COORD", coordinates())
    assert len(client.sent) == 2


def test_a_stop_finds_the_mount_without_testing_the_connection(
    client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The test of the server can take seconds."""

    def too_slow() -> None:
        """Fail when the slow path is taken.

        Raises
        ------
        AssertionError
            Always.
        """
        raise AssertionError("a stop waited for the connection test")

    monkeypatch.setattr(client, "isServerConnected", lambda: True)
    monkeypatch.setattr(client, "connect_to_telescope", too_slow)
    monkeypatch.setattr(client, "_find_telescope_device", lambda: "the mount")
    for stop in (
        lambda: client._telescope_to_stop(),
        lambda: (
            monkeypatch.setattr(client.mount_controller, "abort", lambda telescope, *_: telescope)
            or client.abort_motion()
        ),
        lambda: (
            monkeypatch.setattr(client.mount_controller, "set_tracking", lambda telescope, on, **_: telescope)
            or client.set_tracking(False)
        ),
        lambda: (
            monkeypatch.setattr(client.mount_controller, "move", lambda telescope, *_: telescope)
            or client.move("N", start=False)
        ),
    ):
        assert stop() == "the mount"
