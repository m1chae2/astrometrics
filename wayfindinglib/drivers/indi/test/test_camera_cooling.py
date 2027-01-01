"""Purpose: Unit tests for reading and setting a camera's cooling over INDI.

Description: A stand-in session holds the devices' properties, in the form
`IndiInterface.get_device_properties` gives them, and lists what is set.
"""

import asyncio
from typing import Any

from wayfindinglib.drivers.indi.camera_driver import IndiCameraDriver


def _camera(width: int, *, cooled: bool = True, connected: bool = True) -> dict[str, Any]:
    """Build the properties of one camera.

    Returns
    -------
    properties : `dict`
        By property name.
    """
    properties: dict[str, Any] = {
        "CONNECTION": {"elements": {"CONNECT": "On" if connected else "Off"}},
        "CCD_INFO": {"elements": {"CCD_MAX_X": float(width), "CCD_MAX_Y": float(width)}},
        "CCD_TEMPERATURE": {"elements": {"CCD_TEMPERATURE_VALUE": -10.0}, "state": "Busy"},
        "CCD_TEMP_RAMP": {"elements": {"RAMP_SLOPE": 0.0, "RAMP_THRESHOLD": 0.2}},
        "CCD_COOLER_POWER": {"elements": {"CCD_COOLER_VALUE": 42.0}},
    }
    if cooled:
        properties["CCD_COOLER"] = {"elements": {"COOLER_ON": "On", "COOLER_OFF": "Off"}}
    return properties


class _Session:
    """A stand-in for the INDI session."""

    def __init__(self, devices: dict[str, dict[str, Any]], *, is_up: bool = True) -> None:
        """Hold the devices."""
        self.devices = devices
        self.is_up = is_up
        self.sent: list[tuple[str, str, str, object]] = []

    def isServerConnected(self) -> bool:
        """Say whether the server answers.

        Returns
        -------
        is_up : `bool`
            As built.
        """
        return self.is_up

    def connect_to_server_if_due(self) -> None:
        """Try nothing."""

    def get_device_names(self) -> list[str]:
        """List the devices.

        Returns
        -------
        names : `list` [`str`]
            Their names.
        """
        return list(self.devices)

    def get_device_properties(self, device: str) -> dict[str, Any]:
        """Give one device's properties.

        Returns
        -------
        properties : `dict`
            Empty for an unknown device.
        """
        return self.devices.get(device, {})

    def set_property(self, device: str, name: str, element: str, value: object) -> bool:
        """Note a setting.

        Returns
        -------
        success : `bool`
            Always `True`.
        """
        self.sent.append((device, name, element, value))
        return True


def test_the_cooled_camera_with_the_most_pixels_is_read() -> None:
    """A cooled guide camera and an uncooled camera are not the main one."""
    session = _Session({
        "Guide": _camera(1280),
        "Main": _camera(3008),
        "Other": _camera(6000, cooled=False),
        "Focuser": {"FOCUS_TEMPERATURE": {"elements": {"TEMPERATURE": 4.5}}},
    })
    cooling = asyncio.run(IndiCameraDriver(session).read_cooling())

    assert cooling is not None
    assert (cooling.device, cooling.is_connected, cooling.is_cooler_on) == ("Main", True, True)
    assert (cooling.temperature_c, cooling.state, cooling.cooler_power_percent) == (-10.0, "Busy", 42.0)
    assert (cooling.ramp_slope_c_per_min, cooling.surroundings_c) == (0.0, 4.5)


def test_no_connected_cooled_camera_reads_as_none() -> None:
    """Also with no server."""
    for session in (
        _Session({"Main": _camera(3008, connected=False), "Other": _camera(3008, cooled=False)}),
        _Session({"Main": _camera(3008)}, is_up=False),
    ):
        assert asyncio.run(IndiCameraDriver(session).read_cooling()) is None


def test_a_named_camera_that_is_gone_is_not_connected() -> None:
    """The warm-up asks for its own camera by name."""
    cooling = asyncio.run(IndiCameraDriver(_Session({})).read_cooling("Main"))

    assert cooling is not None
    assert (cooling.is_connected, cooling.temperature_c, cooling.ramp_slope_c_per_min) == (False, None, None)


def test_a_driver_with_no_ramp_and_no_sensor_around_says_so() -> None:
    """Both read as not known."""
    camera = _camera(3008)
    del camera["CCD_TEMP_RAMP"]
    cooling = asyncio.run(IndiCameraDriver(_Session({"Main": camera})).read_cooling())

    assert cooling is not None
    assert (cooling.ramp_slope_c_per_min, cooling.surroundings_c) == (None, None)


def test_the_settings_go_to_the_indi_properties() -> None:
    """Each setter writes one element."""
    session = _Session({})
    driver = IndiCameraDriver(session)

    asyncio.run(driver.set_temperature("Main", 15.0))
    asyncio.run(driver.set_ramp_slope("Main", 3.0))
    asyncio.run(driver.set_cooler("Main", False))
    asyncio.run(driver.set_cooler("Main", True))

    assert session.sent == [
        ("Main", "CCD_TEMPERATURE", "CCD_TEMPERATURE_VALUE", 15.0),
        ("Main", "CCD_TEMP_RAMP", "RAMP_SLOPE", 3.0),
        ("Main", "CCD_COOLER", "COOLER_OFF", "On"),
        ("Main", "CCD_COOLER", "COOLER_ON", "On"),
    ]
