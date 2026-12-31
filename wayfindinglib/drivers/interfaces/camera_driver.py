"""Abstract base class for camera hardware-control protocol drivers.

Instantiated twice per rig by `Observatory` -- once with
``role="main"`` for the imaging camera, once with ``role="guide"`` for
the guide camera -- mirroring how
`wayfindinglib/drivers/indi/camera_controller.py` already distinguishes
the two internally. The cooling calls (`read_cooling` and the three setters)
are for the warm-up of the main camera
(`wayfindinglib.observatory.control.camera_warm_up`).
"""

import abc
from dataclasses import dataclass
from typing import Any, Literal

from astrometricslib.exceptions import HardwareError
from wayfindinglib.drivers.interfaces.base_protocol_driver import ProtocolDriver

CameraRole = Literal["main", "guide"]


@dataclass(frozen=True)
class CameraPicture:
    """One picture that a camera sent to this computer.

    Attributes
    ----------
    data : `bytes`
        The picture file, usually FITS, held in memory only.
    gain : `float` or `None`
        The gain it was taken with, or `None` if the camera reports none.
    """

    data: bytes
    gain: float | None


@dataclass(frozen=True)
class CameraCooling:
    """How the cooling of one camera stands.

    Attributes
    ----------
    device : `str`
        The camera's name in the driver.
    is_connected : `bool`
        Whether the camera is connected.
    temperature_c : `float` or `None`
        The sensor temperature, in degrees Celsius.
    state : `str`
        What the driver says of the set temperature: ``"Busy"`` while it works
        toward it, ``"Ok"`` or ``"Idle"`` when it does not, ``"Alert"`` after
        a failure and ``"Unknown"`` otherwise.
    is_cooler_on : `bool` or `None`
        Whether the cooler is on. `None` for a camera with no cooler switch.
    cooler_power_percent : `float` or `None`
        How hard the cooler works, or `None` if the camera does not say.
    ramp_slope_c_per_min : `float` or `None`
        How fast the driver may change the temperature, in degrees Celsius per
        minute; 0 is as fast as possible. `None` if the driver has no ramp.
    surroundings_c : `float` or `None`
        The temperature around the telescope, from the focuser's sensor, or
        `None` without one.
    """

    device: str
    is_connected: bool
    temperature_c: float | None
    state: str
    is_cooler_on: bool | None
    cooler_power_percent: float | None
    ramp_slope_c_per_min: float | None
    surroundings_c: float | None


class CameraDriver(ProtocolDriver):
    """Abstract base for camera hardware-control protocol drivers."""

    @property
    @abc.abstractmethod
    def role(self) -> CameraRole:
        """Which camera on the rig this driver instance controls."""

    @abc.abstractmethod
    async def expose(self, exposure_s: float, gain: float | None = None) -> Any:
        """Start an exposure on this camera.

        Returns
        -------
        result : `Any`
            The driver's raw exposure result.
        """

    @abc.abstractmethod
    async def abort_exposure(self) -> bool:
        """Cancel the exposure this camera is taking, if any.

        Returns
        -------
        success : `bool`
            `True` if the abort command was sent. Sending it to an idle
            camera is harmless.
        """

    @abc.abstractmethod
    async def get_last_image(self) -> Any:
        """Retrieve the last image blob captured by this camera.

        Returns
        -------
        image : `Any`
            The driver's raw last-image blob.
        """

    async def capture_picture(self, exposure_s: float, gain: float | None, timeout_s: float) -> CameraPicture:
        """Take one picture and wait until it has arrived here.

        No file is written, and the camera's settings are put back.

        Parameters
        ----------
        exposure_s : `float`
            Exposure length in seconds.
        gain : `float` or `None`
            Gain for this picture only. `None` keeps the camera's own.
        timeout_s : `float`
            The longest wait for the picture.

        Raises
        ------
        HardwareError
            If this driver cannot send pictures to the app.

        Notes
        -----
        A driver that can returns the `CameraPicture`.
        """
        raise HardwareError("This camera driver cannot send pictures to the app.")

    @abc.abstractmethod
    async def get_sensor_temperature_c(self) -> float | None:
        """Return the camera sensor temperature in degrees Celsius.

        Returns
        -------
        temperature_c : `float` | `None`
            Sensor temperature, or `None` if unavailable.
        """

    async def read_cooling(self, device: str | None = None) -> CameraCooling | None:
        """Read the cooling of the cooled camera. Sends nothing.

        Parameters
        ----------
        device : `str`, optional
            The camera to read. `None` picks the cooled camera with the most
            pixels, which is the main camera.

        Returns
        -------
        cooling : `CameraCooling` or `None`
            `None` when there is no such camera, or the driver cannot say.
        """
        return None

    async def set_temperature(self, device: str, temperature_c: float) -> bool:
        """Set the temperature a camera's cooler holds.

        Parameters
        ----------
        device : `str`
            The camera, as `read_cooling` named it.
        temperature_c : `float`
            The temperature, in degrees Celsius.

        Returns
        -------
        success : `bool`
            `False` when the camera does not take it.
        """
        return False

    async def set_ramp_slope(self, device: str, slope_c_per_min: float) -> bool:
        """Set how fast the driver may change a camera's temperature.

        Parameters
        ----------
        device : `str`
            The camera, as `read_cooling` named it.
        slope_c_per_min : `float`
            Degrees Celsius per minute. 0 is as fast as possible.

        Returns
        -------
        success : `bool`
            `False` when the driver has no ramp or does not take it.
        """
        return False

    async def set_cooler(self, device: str, on: bool) -> bool:
        """Switch a camera's cooler on or off.

        Parameters
        ----------
        device : `str`
            The camera, as `read_cooling` named it.
        on : `bool`
            `True` to switch it on.

        Returns
        -------
        success : `bool`
            `False` when the camera does not take it.
        """
        return False
