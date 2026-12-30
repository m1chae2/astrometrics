"""Purpose: The work behind `observatory.guiding.measure_brightness`.

Description: Takes one picture with the guide camera and turns it into a few
numbers: the median of each of 6 by 8 blocks, how much of it is saturated and
the noise of a pixel. The picture stays in memory only; nothing is written to
disk, here or on the telescope computer.

It is a command to the guide camera, so the app must have `AUTOGUIDING`. It
is refused while anything else may use that camera: a capture run of this
app, a night, or PHD2 when it loops, calibrates or guides.
"""

from __future__ import annotations

import io
import math
import threading
import zlib
from typing import TYPE_CHECKING

import numpy as np
from astropy.io import fits

from astrometricslib.exceptions import (
    AstrometricsError,
    ConflictError,
    HardwareError,
    InvalidArgumentError,
)
from wayfindinglib.models.policy.delegation import ObservatoryCapability
from wayfindinglib.models.session.guide_frame_brightness import GuideFrameBrightness
from wayfindinglib.observatory.control import hardware_operations

if TYPE_CHECKING:
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = ["measure_brightness", "summarize_picture"]

BLOCK_ROWS = 6
BLOCK_COLUMNS = 8
"""The picture is cut into this many blocks."""

SATURATED_AT = 0.98
"""A pixel at or above this part of full scale counts as saturated."""

LONGEST_EXPOSURE_S = 10.0
"""The longest exposure this measurement takes, in seconds."""

PICTURE_WAIT_S = 15.0
"""How long, after the exposure, the picture may take to arrive."""

PHD2_ANSWER_S = 3.0
"""The longest wait for PHD2 to say what it does, in seconds."""

_PHD2_IDLE = frozenset({"Stopped", "Selected"})
"""PHD2's states in which it takes no pictures."""

_NIGHT_GOING = frozenset({"running", "pausing", "paused", "stopping"})
"""The session states in which a night holds the telescope."""

_ONE_AT_A_TIME = threading.Lock()
"""Held while a picture is taken: two would switch each other's pictures
off."""


def measure_brightness(
    context: ControlContext, exposure_s: float, gain: float | None = None
) -> GuideFrameBrightness:
    """Take one guide camera picture and describe it in numbers.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the policy, the guide camera and the guider.
    exposure_s : `float`
        Exposure length in seconds, above 0 and at most
        `LONGEST_EXPOSURE_S`.
    gain : `float`, optional
        Gain for this picture only. `None` keeps the camera's own.

    Returns
    -------
    brightness : `GuideFrameBrightness`
        The numbers.

    Raises
    ------
    InvalidArgumentError
        If `exposure_s` or `gain` is out of range.
    ConflictError
        If something else may be using the guide camera.

    Notes
    -----
    Raises `PermissionDeniedError` unless `AUTOGUIDING` is `AUTHORITATIVE`,
    and `HardwareError` if there is no usable guide camera or no picture
    arrives.
    """
    if not (math.isfinite(exposure_s) and 0.0 < exposure_s <= LONGEST_EXPOSURE_S):
        raise InvalidArgumentError(f"exposure_s must be above 0 and at most {LONGEST_EXPOSURE_S:g} seconds.")
    if gain is not None and not (math.isfinite(gain) and gain >= 0.0):
        raise InvalidArgumentError("gain must be 0 or more.")
    hardware_operations.require_authoritative(context, ObservatoryCapability.AUTOGUIDING)
    if not _ONE_AT_A_TIME.acquire(blocking=False):
        raise ConflictError("A guide camera picture is being measured already.")
    try:
        _require_no_capture_or_night(context)
        _require_guider_idle(context)
        picture = hardware_operations.capture_guide_picture(
            context, exposure_s, gain, exposure_s + PICTURE_WAIT_S
        )
    finally:
        _ONE_AT_A_TIME.release()
    return summarize_picture(picture.data, exposure_s, picture.gain)


def _require_no_capture_or_night(context: ControlContext) -> None:
    """Refuse while this app takes pictures or a night runs.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the capture runs and the night.

    Raises
    ------
    ConflictError
        With what holds the telescope.
    """
    if context.capture_runs.is_running():
        raise ConflictError("The telescope is taking pictures. Stop them first.")
    if context.read_session is None:
        return
    try:
        state = context.read_session().state
    except (AstrometricsError, OSError) as error:
        raise ConflictError(f"The app cannot tell whether a night runs: {error}") from error
    if state in _NIGHT_GOING:
        raise ConflictError("The telescope is running a night. Stop it first.")


def _require_guider_idle(context: ControlContext) -> None:
    """Refuse while PHD2 takes pictures.

    A PHD2 that is not running is fine. One that is connected but does not
    say what it does is not.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the PHD2 client.

    Raises
    ------
    ConflictError
        While PHD2 loops, calibrates, guides or is paused, or does not
        answer.
    """
    try:
        client = context.phd2_client()
        if client is None:
            return
        session = client.open_session(PHD2_ANSWER_S)
    except AstrometricsError, OSError:
        return
    try:
        state = session.get_app_state()
    except AstrometricsError as error:
        if session.is_open:
            raise ConflictError(f"PHD2 did not say what it is doing: {error}") from error
        # Closed at once: a forwarded port with no PHD2 behind it.
        return
    finally:
        session.close()
    if state not in _PHD2_IDLE:
        raise ConflictError(f"PHD2 is busy ({state}). Stop it in PHD2 first.")


def summarize_picture(data: bytes, exposure_s: float, gain: float | None) -> GuideFrameBrightness:
    """Turn a picture file into its numbers.

    Parameters
    ----------
    data : `bytes`
        A FITS file in memory, compressed or not.
    exposure_s : `float`
        The exposure it was taken with.
    gain : `float` or `None`
        The gain it was taken with.

    Returns
    -------
    brightness : `GuideFrameBrightness`
        The numbers.

    Raises
    ------
    HardwareError
        If the data is no FITS picture of whole numbers, or is smaller than
        the blocks.
    """
    image, full_scale = _read_fits(data)
    if image.shape[0] < BLOCK_ROWS or image.shape[1] < BLOCK_COLUMNS + 1:
        raise HardwareError("The guide camera's picture is too small to measure.")
    blocks = [
        [float(np.median(block)) for block in np.array_split(band, BLOCK_COLUMNS, axis=1)]
        for band in np.array_split(image, BLOCK_ROWS, axis=0)
    ]
    # Differences of neighbors leave the scene out and keep the pixel noise.
    steps = np.diff(image, axis=1)
    noise = 1.4826 * float(np.median(np.abs(steps - np.median(steps)))) / math.sqrt(2.0)
    return GuideFrameBrightness(
        block_levels=blocks,
        full_scale=full_scale,
        saturated_fraction=float(np.mean(image >= SATURATED_AT * full_scale)),
        noise=noise,
        exposure_s=float(exposure_s),
        gain=None if gain is None else float(gain),
    )


def _read_fits(data: bytes) -> tuple[np.ndarray, float]:
    """Read a FITS picture and the largest value its pixels can hold.

    Parameters
    ----------
    data : `bytes`
        The file, as the camera sent it; INDI may compress it.

    Returns
    -------
    image : `numpy.ndarray`
        Two-dimensional, in camera counts.
    full_scale : `float`
        From the header's number of bits (``BITPIX``).

    Raises
    ------
    HardwareError
        If the data is no FITS picture of whole numbers.
    """
    try:
        if not data.startswith(b"SIMPLE"):
            data = zlib.decompress(data)
        with fits.open(io.BytesIO(data), memmap=False) as hdus:
            unit = next((hdu for hdu in hdus if hdu.data is not None), None)
            if unit is None:
                raise HardwareError("The guide camera's picture holds no image.")
            bits = int(unit.header["BITPIX"])
            offset = float(unit.header.get("BZERO", 0.0))
            image = np.array(unit.data, dtype=float)
    except (OSError, ValueError, KeyError, TypeError, zlib.error) as error:
        raise HardwareError("The guide camera did not send a FITS picture.") from error
    if bits == 8:
        full_scale = 255.0
    elif bits in (16, 32):
        # With the usual offset the numbers are unsigned.
        is_unsigned = offset >= 2.0 ** (bits - 1)
        full_scale = 2.0**bits - 1.0 if is_unsigned else 2.0 ** (bits - 1) - 1.0
    else:
        raise HardwareError(f"The guide camera's picture has an unexpected pixel type (BITPIX {bits}).")
    while image.ndim > 2:
        image = image[0]
    if image.ndim != 2:
        raise HardwareError("The guide camera's picture is not two-dimensional.")
    return image, full_scale
