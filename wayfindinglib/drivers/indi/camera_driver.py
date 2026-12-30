"""INDI implementation of the `CameraDriver` protocol ABC.

Wraps the same shared `IndiInterface` session as `IndiMountDriver`,
instantiated once per role (main/guide), per
`Wayfinding_Library_Architecture.md` Section 6.2.
"""

import asyncio
import logging
import time
from typing import Any

from astrometricslib.exceptions import AstrometricsError, ConflictError, HardwareError
from wayfindinglib.drivers.indi.pyindi_compatibility import INDI_ERRORS
from wayfindinglib.drivers.interfaces.camera_driver import CameraDriver, CameraPicture, CameraRole

logger = logging.getLogger(__name__)

_PICTURE_POLL_SECONDS = 0.1
"""Seconds between two looks for a picture that is on its way."""


def _require_usable(setup: dict[str, Any] | None, gain: float | None) -> dict[str, Any]:
    """Refuse a guide camera that a picture must not be taken with.

    Nothing about the camera is changed to make it usable.

    Parameters
    ----------
    setup : `dict` or `None`
        From `IndiInterface.read_guide_camera_setup`.
    gain : `float` or `None`
        The gain that was asked for.

    Returns
    -------
    setup : `dict`
        The same record.

    Raises
    ------
    HardwareError
        If there is no guide camera of its own, it would not send the picture
        only to this computer, or its gain cannot be put back.
    ConflictError
        If the camera is in use.
    """
    if setup is None:
        raise HardwareError("No guide camera is connected.", details={"reason": "no_guide_camera"})
    if setup["is_main_camera"]:
        raise HardwareError(
            "The app cannot tell the guide camera from the main camera, so it takes no picture.",
            details={"reason": "guide_camera_unknown"},
        )
    if not setup["upload_to_client"]:
        raise HardwareError(
            "The guide camera's upload mode is not Client, so it would write a file on the telescope "
            "computer. Set the upload mode to Client, then try again.",
            details={"reason": "upload_mode"},
        )
    if setup["is_busy"] or setup["is_streaming"] or setup["repeats_exposures"]:
        raise ConflictError("The guide camera is in use. Stop what uses it, then try again.")
    if gain is not None and setup["gain"] is None:
        raise HardwareError(
            "The guide camera does not report its gain, so it could not be put back. Leave the gain empty.",
            details={"reason": "gain_unknown"},
        )
    return setup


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

    async def capture_picture(self, exposure_s: float, gain: float | None, timeout_s: float) -> CameraPicture:
        """Take one picture with the guide camera and wait for it.

        The camera sends its pictures to this computer only while this runs
        (INDI's ``enableBLOB``), and only for the guide camera. Afterwards the
        gain is put back and the pictures are switched off again, also when
        something failed. An exposure that did not arrive is aborted.

        Parameters
        ----------
        exposure_s : `float`
            Exposure length in seconds.
        gain : `float` or `None`
            Gain for this picture only. `None` keeps the camera's own.
        timeout_s : `float`
            The longest wait for the picture.

        Returns
        -------
        picture : `CameraPicture`
            The picture file, in memory.

        Raises
        ------
        HardwareError
            If this is not the guide camera, the camera cannot be used (see
            `_require_usable`), it does not start, or no picture arrives in
            time (``details["reason"]`` is ``"picture_timeout"``).
        """
        if self._role != "guide":
            raise HardwareError("Pictures are taken this way with the guide camera only.")
        session = self._session
        setup = _require_usable(await asyncio.to_thread(session.read_guide_camera_setup), gain)
        seen = await asyncio.to_thread(session.count_guide_pictures)
        # An update of the picture property does not promise new data, so
        # what is held now is kept to tell the new picture from it.
        held = await asyncio.to_thread(session.get_guide_image)
        is_exposing = False
        data = None
        try:
            if not await asyncio.to_thread(session.set_guide_pictures, True):
                raise HardwareError("The guide camera could not be asked to send its picture.")
            if not await asyncio.to_thread(session.guide_expose, exposure_s, gain):
                raise HardwareError("The guide camera did not start the exposure.")
            is_exposing = True
            data = await self._wait_for_picture(seen, held, timeout_s)
        finally:
            await self._restore(
                abort=is_exposing and data is None,
                gain=setup["gain"] if gain is not None else None,
            )
        return CameraPicture(data=data, gain=gain if gain is not None else setup["gain"])

    async def _wait_for_picture(self, seen: int, held: bytes | None, timeout_s: float) -> bytes:
        """Wait for a picture newer than the ones counted before.

        Parameters
        ----------
        seen : `int`
            How many pictures had arrived before the exposure.
        held : `bytes` or `None`
            The picture held before the exposure, which does not count.
        timeout_s : `float`
            The longest wait.

        Returns
        -------
        data : `bytes`
            The picture file.

        Raises
        ------
        HardwareError
            If none arrives in time.
        """
        deadline = time.monotonic() + timeout_s
        while True:
            if await asyncio.to_thread(self._session.count_guide_pictures) > seen:
                data = await asyncio.to_thread(self._session.get_guide_image)
                if data and data != held:
                    return data
            if time.monotonic() >= deadline:
                raise HardwareError(
                    f"The guide camera sent no picture within {timeout_s:.0f} seconds.",
                    details={"reason": "picture_timeout"},
                )
            await asyncio.sleep(_PICTURE_POLL_SECONDS)

    async def _restore(self, *, abort: bool, gain: float | None) -> None:
        """Put the camera back. Each step runs even when another one fails.

        Parameters
        ----------
        abort : `bool`
            Whether an exposure that did not arrive is to be aborted.
        gain : `float` or `None`
            The gain to set back, or `None` if it was not changed.
        """
        session = self._session
        steps: list[tuple[str, tuple[Any, ...]]] = []
        if abort:
            steps.append(("abort_guide_exposure", ()))
        if gain is not None:
            steps.append(("set_guide_gain", (gain,)))
        steps.append(("set_guide_pictures", (False,)))
        for name, arguments in steps:
            try:
                await asyncio.to_thread(getattr(session, name), *arguments)
            except (AstrometricsError, OSError, *INDI_ERRORS) as error:
                logger.warning("The guide camera could not be put back (%s): %s", name, error)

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
