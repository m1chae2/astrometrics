"""Purpose: Check that reading over INDI sends nothing and connecting does.

Description: The user may run the telescope with Ekos while this app only
watches. So a read may open the connection and listen, but it may not switch
a device on. These tests use the real client over real PyIndi property
objects, with a mount that is off and a camera that is on, and record what
reaches the client library's send methods. No server is involved.
"""

import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from astrometricslib import AppConfiguration
from astrometricslib.exceptions import PermissionDeniedError
from wayfindinglib.drivers.indi.property_readings import read_elements
from wayfindinglib.drivers.indi.pyindi_compatibility import PyIndi, PyIndiStub
from wayfindinglib.drivers.indi_interface import IndiInterface

pytestmark = pytest.mark.skipif(isinstance(PyIndi, PyIndiStub), reason="PyIndi is not installed.")

MOUNT = "Telescope Mount"
CAMERA = "Camera"


class Device:
    """A device that has only the switch that turns it on."""

    def __init__(self, name: str, is_on: bool) -> None:
        """Build the switch."""
        self.name = name
        self.connection = PyIndi.PropertySwitch(2)
        self.connection.setDeviceName(name)
        self.connection.setName("CONNECTION")
        for index, (element, state) in enumerate((("CONNECT", is_on), ("DISCONNECT", not is_on))):
            self.connection[index].setName(element)
            self.connection[index].setState(PyIndi.ISS_ON if state else PyIndi.ISS_OFF)

    def getDeviceName(self) -> str:  # ruff: ignore[invalid-function-name] (PyIndi's own name)
        """Return the name.

        Returns
        -------
        name : `str`
            The device's name.
        """
        return self.name

    def getSwitch(self, name: str) -> Any:  # ruff: ignore[invalid-function-name] (PyIndi's own name)
        """Return the switch that turns the device on.

        Returns
        -------
        switch : `Any`
            `None` for any other name.
        """
        return self.connection if name == "CONNECTION" else None

    getProperty = getSwitch  # ruff: ignore[mixed-case-variable-in-class-scope] (PyIndi's own name)

    def getProperties(self) -> list[Any]:  # ruff: ignore[invalid-function-name] (PyIndi's own name)
        """List the properties.

        Returns
        -------
        properties : `list`
            The one switch.
        """
        return [self.connection]

    def getNumber(self, name: str) -> None:  # ruff: ignore[invalid-function-name] (PyIndi's own name)
        """Return no number: a device that is off reports none."""

    getText = getLight = getBLOB = getNumber  # ruff: ignore[mixed-case-variable-in-class-scope]


def number_property(name: str, element: str) -> Any:
    """Build a number property of the camera.

    Returns
    -------
    vector : `Any`
        One element, at zero.
    """
    vector = PyIndi.PropertyNumber(1)
    vector.setDeviceName(CAMERA)
    vector.setName(name)
    vector[0].setName(element)
    return vector


def abort_switch() -> Any:
    """Build the switch that ends every motion of the mount.

    Returns
    -------
    vector : `Any`
        The switch, turned on.
    """
    vector = PyIndi.PropertySwitch(1)
    vector.setDeviceName(MOUNT)
    vector.setName("TELESCOPE_ABORT_MOTION")
    vector[0].setName("ABORT")
    vector[0].setState(PyIndi.ISS_ON)
    return vector


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> IndiInterface:
    """Build a connected client with a mount that is off and a camera.

    Returns
    -------
    client : `IndiInterface`
        ``client.sent`` lists every write as property and values.
    """
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: tmp_path / "config.toml")
    client = IndiInterface(AppConfiguration())
    devices = {MOUNT: Device(MOUNT, is_on=False), CAMERA: Device(CAMERA, is_on=True)}
    sent: list[tuple[str, str, dict[str, Any]]] = []
    client.sent = sent
    client.deviceMap = dict(devices)
    monkeypatch.setattr(client, "isServerConnected", lambda: True)
    monkeypatch.setattr(client, "getDevices", lambda: list(devices.values()))
    monkeypatch.setattr(client, "getDevice", devices.get)
    monkeypatch.setattr(client.connection_manager, "is_server_responsive", lambda: True)
    for method in ("sendNewNumber", "sendNewSwitch", "sendNewText", "sendNewProperty"):
        monkeypatch.setattr(
            PyIndi.BaseClient,
            method,
            lambda self, vector: sent.append((
                vector.getDeviceName(),
                vector.getName(),
                read_elements(vector),
            )),
        )
    return client


READS: dict[str, Callable[[IndiInterface], object]] = {
    "status": lambda client: client.get_status(),
    "coordinates": lambda client: client.get_coordinates(),
    "slewing": lambda client: client.is_mount_slewing(),
    "site": lambda client: client.get_observer_location(),
    "devices": lambda client: client.get_device_names(),
    "properties": lambda client: client.get_device_properties(MOUNT),
    "focuser": lambda client: client.get_focuser_position(),
    "filters": lambda client: client.get_filter_names(),
    "filter name": lambda client: client.resolve_filter_name("L"),
    "enclosure": lambda client: client.get_enclosure_state(),
    "power": lambda client: client.get_switch_states(),
    "dew heaters": lambda client: client.get_switch_variable_values(),
    "weather": lambda client: client.get_weather_readings(),
    "main image": lambda client: client.get_main_image(),
    "guide image": lambda client: client.get_guide_image(),
    "pulses": lambda client: client.drain_external_pulses(),
    "syncs": lambda client: client.drain_external_syncs(),
    "polar alignment": lambda client: client.get_polar_alignment_status(),
}
"""Every read of the session."""


@pytest.mark.parametrize("commands_allowed", [False, True], ids=["monitor", "controller"])
@pytest.mark.parametrize("read", READS.values(), ids=READS.keys())
def test_a_read_sends_nothing(
    client: IndiInterface, read: Callable[[IndiInterface], object], commands_allowed: bool
) -> None:
    """No read sends a property in either mode, also with the mount off."""
    client.set_commands_allowed(commands_allowed, commands_allowed)
    read(client)
    assert client.sent == []


def test_a_mount_that_is_off_is_a_status(client: IndiInterface, caplog: pytest.LogCaptureFixture) -> None:
    """It reads as disconnected, with no warning and no error."""
    with caplog.at_level(logging.WARNING):
        assert client.get_status().connection_status == "Disconnected"
    assert caplog.records == []


def test_connect_switches_on_what_is_off(client: IndiInterface) -> None:
    """Connecting is a command: it turns on the mount and leaves the camera."""
    client.connect_to_telescope()
    assert client.sent == [(MOUNT, "CONNECTION", {"CONNECT": True, "DISCONNECT": False})]


def test_connect_does_not_ask_a_device_twice(client: IndiInterface) -> None:
    """A device that is on its way is not asked again."""
    client.deviceMap[MOUNT].connection.setState(PyIndi.IPS_BUSY)
    client.connect_to_telescope()
    assert client.sent == []


def test_connect_waits_for_devices_announced_late(
    client: IndiInterface, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Right after a new connection, a late device is included."""
    late = client.deviceMap.pop(MOUNT)
    camera = client.deviceMap[CAMERA]
    looks = iter([[camera], [camera]])
    monkeypatch.setattr(client, "getDevices", lambda: next(looks, [camera, late]))
    monkeypatch.setattr(client, "_server_connected_at", time.monotonic())
    client.connect_to_telescope()
    assert [name for name, _, _ in client.sent] == [MOUNT]


def test_monitor_mode_sends_nothing_at_all(client: IndiInterface) -> None:
    """Connect is quiet; every way to write is refused, also a stop."""
    client.set_commands_allowed(False, False)
    client.connect_to_telescope()
    switch = client.deviceMap[CAMERA].connection
    writes: list[Callable[[], object]] = [
        lambda: client.set_property(CAMERA, "CONNECTION", "CONNECT", "On"),
        lambda: client.set_property(CAMERA, "CONNECTION", "DISCONNECT", "On"),
        lambda: client.sendNewSwitch(switch),
        lambda: client.sendNewProperty(switch),
        lambda: client.sendNewNumber(number_property("POLLING_PERIOD", "PERIOD_MS")),
        lambda: client.sendNewSwitch(abort_switch()),
    ]
    for write in writes:
        with pytest.raises(PermissionDeniedError, match="Ekos"):
            write()
    assert client.sent == []


def test_with_the_camera_alone_the_app_still_sets_devices(client: IndiInterface) -> None:
    """Settings go out, but connect leaves the devices of others off."""
    client.set_commands_allowed(False, True)
    client.connect_to_telescope()
    assert client.sent == []
    client.sendNewNumber(number_property("POLLING_PERIOD", "PERIOD_MS"))
    assert client.set_property(MOUNT, "CONNECTION", "CONNECT", "On")
    assert [name for _, name, _ in client.sent] == ["POLLING_PERIOD", "CONNECTION"]


def test_a_command_being_prepared_is_not_sent_after_the_switch(
    client: IndiInterface, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Monitor mode is switched on while the safety check still runs."""
    check = client.motion_gate.check

    def slow_check(write: Any) -> Any:
        """Switch the mode on, then answer.

        Returns
        -------
        kind : `Any`
            The real answer.
        """
        client.set_commands_allowed(False, False)
        return check(write)

    monkeypatch.setattr(client.motion_gate, "check", slow_check)
    with pytest.raises(PermissionDeniedError):
        client.sendNewNumber(number_property("POLLING_PERIOD", "PERIOD_MS"))
    assert client.sent == []


def test_a_filter_that_cannot_be_read_is_unknown(
    client: IndiInterface, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no wheel, or a silent one, no filter is claimed."""
    client.status["CONNECTION_STATUS"] = "Connected"
    client.status["FILTER"] = "Luminance"
    monkeypatch.setattr(client, "_find_filterwheel_device", lambda: None)

    client._refresh_filter_status()

    assert client.status["FILTER"] == "Unknown"
