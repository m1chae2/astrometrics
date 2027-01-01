"""INDI implementation of the `CameraDriver` protocol ABC.

Wraps the same shared `IndiInterface` session as `IndiMountDriver`,
instantiated once per role (main/guide), per
`Wayfinding_Library_Architecture.md` Section 6.2.
"""

import asyncio
import logging
from typing import Any

from wayfindinglib.drivers.interfaces.camera_driver import (
    CameraCooling,
    CameraDriver,
    CameraRole,
)

logger = logging.getLogger(__name__)


def _value(properties: dict[str, Any], name: str, element: str | None = None) -> Any:
    """Read one value from a device's properties.

    Parameters
    ----------
    properties : `dict`
        From `IndiInterface.get_device_properties`.
    name : `str`
        The property.
    element : `str`, optional
        Its element. The first one when left out.

    Returns
    -------
    value : `Any`
        `None` when the device does not have it.
    """
    elements = (properties.get(name) or {}).get("elements") or {}
    return next(iter(elements.values()), None) if element is None else elements.get(element)


def _number(properties: dict[str, Any], name: str, element: str | None = None) -> float | None:
    """Read one number from a device's properties.

    Returns
    -------
    number : `float` or `None`
        `None` when the device does not have it.
    """
    value = _value(properties, name, element)
    return float(value) if isinstance(value, int | float) else None


def _cooled_camera(devices: dict[str, dict[str, Any]]) -> str | None:
    """Pick the cooled camera with the most pixels.

    That is how the main camera is told from a cooled guide camera, and it is
    the camera whose cooling the app shows.

    Parameters
    ----------
    devices : `dict`
        Each device's properties, by name.

    Returns
    -------
    device : `str` or `None`
        `None` when no connected camera has a cooler.
    """
    cooled = [
        name
        for name, properties in devices.items()
        if "CCD_COOLER" in properties
        and "CCD_TEMPERATURE" in properties
        and _value(properties, "CONNECTION", "CONNECT") == "On"
    ]

    def pixels(name: str) -> float:
        """Count a camera's pixels.

        Returns
        -------
        pixels : `float`
            0 when the camera does not say.
        """
        width = _number(devices[name], "CCD_INFO", "CCD_MAX_X") or 0.0
        return width * (_number(devices[name], "CCD_INFO", "CCD_MAX_Y") or 0.0)

    return max(cooled, key=pixels, default=None)


class IndiCameraDriver(CameraDriver):
    """Adapts a shared `IndiInterface` session to the `CameraDriver` ABC."""

    def __init__(self, session: Any, role: CameraRole = "main") -> None:
        """Wrap an existing `IndiInterface`/`SimulatorIndiInterface`.

        Parameters
        ----------
        session : `IndiInterface`
            The shared INDI session other `Indi*Driver` adapters for
            this rig also wrap.
        role : `CameraRole`, optional
            Which camera on the rig this instance controls.
        """
        self._session = session
        self._role = role

    @property
    def protocol_name(self) -> str:
        """Registry key for this driver."""
        return "indi"

    @property
    def display_name(self) -> str:
        """Human-readable label for this driver."""
        return "INDI"

    @property
    def role(self) -> CameraRole:
        """Which camera on the rig this driver instance controls."""
        return self._role

    async def connect(self) -> bool:
        """INDI cameras connect as part of the shared session's discovery.

        Returns
        -------
        success : `bool`
            Whether the underlying INDI server connection is live.
        """
        return await asyncio.to_thread(self._session.isServerConnected)

    async def disconnect(self) -> bool:
        """INDI has no per-device disconnect; the shared session owns this.

        Returns
        -------
        success : `bool`
            Always `True`.
        """
        return True

    async def is_connected(self) -> bool:
        """Report whether the shared INDI session's server is connected.

        Returns
        -------
        connected : `bool`
            Whether the underlying INDI server connection is live.
        """
        return await asyncio.to_thread(self._session.isServerConnected)

    async def expose(self, exposure_s: float, gain: float | None = None) -> Any:
        """Start an exposure on this camera.

        For ``role="main"`` this triggers capture
        (`IndiInterface.capture_image`); `get_last_image` reads the frame
        once it has arrived.

        Returns
        -------
        result : `Any`
            The driver's raw exposure result.
        """
        if self._role == "guide":
            return await asyncio.to_thread(self._session.guide_expose, exposure_s, gain)
        return await asyncio.to_thread(self._session.capture_image, exposure_s)

    async def abort_exposure(self) -> bool:
        """Cancel the exposure this camera is taking.

        Sets the camera's ``CCD_ABORT_EXPOSURE`` switch
        (`IndiInterface.abort_main_exposure` or `abort_guide_exposure`).

        Returns
        -------
        success : `bool`
            `True` if the abort command was sent.
        """
        if self._role == "guide":
            return await asyncio.to_thread(self._session.abort_guide_exposure)
        return await asyncio.to_thread(self._session.abort_main_exposure)

    async def get_last_image(self) -> Any:
        """Retrieve the last image this camera sent.

        Returns
        -------
        image : `bytes` or `None`
            The frame's raw data (usually a FITS file in memory), or
            `None` if the camera has sent no frame yet.
        """
        if self._role == "guide":
            return await asyncio.to_thread(self._session.get_guide_image)
        return await asyncio.to_thread(self._session.get_main_image)

    async def get_sensor_temperature_c(self) -> float | None:
        """Return this camera's sensor temperature.

        Bug fixed from an earlier version of this method: only the
        main camera's sensor temperature is tracked by `IndiInterface`
        today (`TelescopeStatus.camera_temperature`, read from
        `CCD_TEMPERATURE` on the main camera device, formatted like
        ``"21.3°C"``). `TelescopeStatus.temperature` is the *ambient*
        powerbox/weather reading, not a camera's own sensor -- using it
        here would have been wrong. No guide-camera temperature is
        tracked anywhere in `IndiInterface`, so ``role="guide"`` is
        honestly `None` rather than fabricated.

        Returns
        -------
        temperature_c : `float` | `None`
            Sensor temperature, or `None` if unavailable.
        """
        if self._role == "guide":
            return None
        status = await asyncio.to_thread(self._session.get_status)
        try:
            return float(status.camera_temperature.rstrip("°C"))
        except AttributeError, TypeError, ValueError:
            return None

    async def read_cooling(self, device: str | None = None) -> CameraCooling | None:
        """Read the cooling of the cooled camera. Sends nothing.

        It opens the connection to the INDI server when there is none. No
        device is switched on.

        Parameters
        ----------
        device : `str`, optional
            The camera to read. `None` picks the connected camera with a
            cooler and the most pixels.

        Returns
        -------
        cooling : `CameraCooling` or `None`
            `None` when there is no INDI server or no such camera. A named
            camera that is gone is given back as not connected.
        """
        return await asyncio.to_thread(self._read_cooling, device)

    def _read_cooling(self, device: str | None) -> CameraCooling | None:
        """Do the reading of `read_cooling`.

        Returns
        -------
        cooling : `CameraCooling` or `None`
            As `read_cooling`.
        """
        session = self._session
        if not session.isServerConnected():
            session.connect_to_server_if_due()
        if not session.isServerConnected():
            return None
        if device is None:
            devices = {name: session.get_device_properties(name) for name in session.get_device_names()}
            device = _cooled_camera(devices)
            if device is None:
                return None
        else:
            names = session.get_device_names()
            devices = {device: session.get_device_properties(device) if device in names else {}}
        camera = devices[device]
        cooler = _value(camera, "CCD_COOLER", "COOLER_ON")
        surroundings = None
        for name in session.get_device_names():
            properties = devices[name] if name in devices else session.get_device_properties(name)
            surroundings = _number(properties, "FOCUS_TEMPERATURE", "TEMPERATURE")
            if surroundings is not None:
                break
        return CameraCooling(
            device=device,
            is_connected=_value(camera, "CONNECTION", "CONNECT") == "On",
            temperature_c=_number(camera, "CCD_TEMPERATURE", "CCD_TEMPERATURE_VALUE"),
            state=str((camera.get("CCD_TEMPERATURE") or {}).get("state", "Unknown")),
            is_cooler_on=None if cooler is None else cooler == "On",
            cooler_power_percent=_number(camera, "CCD_COOLER_POWER"),
            ramp_slope_c_per_min=_number(camera, "CCD_TEMP_RAMP", "RAMP_SLOPE"),
            surroundings_c=surroundings,
        )

    async def set_temperature(self, device: str, temperature_c: float) -> bool:
        """Set the temperature a camera's cooler holds (``CCD_TEMPERATURE``).

        Returns
        -------
        success : `bool`
            `True` if the command was sent.
        """
        return await asyncio.to_thread(
            self._session.set_property, device, "CCD_TEMPERATURE", "CCD_TEMPERATURE_VALUE", temperature_c
        )

    async def set_ramp_slope(self, device: str, slope_c_per_min: float) -> bool:
        """Set the driver's temperature ramp (``CCD_TEMP_RAMP``).

        The driver saves the value in its own settings on the telescope
        computer.

        Returns
        -------
        success : `bool`
            `True` if the command was sent.
        """
        return await asyncio.to_thread(
            self._session.set_property, device, "CCD_TEMP_RAMP", "RAMP_SLOPE", slope_c_per_min
        )

    async def set_cooler(self, device: str, on: bool) -> bool:
        """Switch a camera's cooler on or off (``CCD_COOLER``).

        Returns
        -------
        success : `bool`
            `True` if the command was sent.
        """
        element = "COOLER_ON" if on else "COOLER_OFF"
        return await asyncio.to_thread(self._session.set_property, device, "CCD_COOLER", element, "On")
