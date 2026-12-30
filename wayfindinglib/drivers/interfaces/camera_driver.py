"""Abstract base class for camera hardware-control protocol drivers.

Instantiated twice per rig by `Observatory` -- once with
``role="main"`` for the imaging camera, once with ``role="guide"`` for
the guide camera -- mirroring how
`wayfindinglib/drivers/indi/camera_controller.py` already distinguishes
the two internally. No cooling-setpoint command:
nothing here commands `CCD_TEMPERATURE` yet.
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
