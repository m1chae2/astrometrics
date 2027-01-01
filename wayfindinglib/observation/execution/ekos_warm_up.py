"""Purpose: Warm the camera only while nothing takes pictures.

Description: A night and a capture need a cold camera, so a warm-up is refused
while one goes on. Ekos is asked, and so is the app's own list of captures.
The warming itself is the observatory's
(`observatory.control.camera_warm_up`), which commands the camera's driver and
not Ekos.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from astrometricslib.exceptions import AstrometricsError, ConflictError
from wayfindinglib.observation.execution.night_darks import darks_of
from wayfindinglib.observation.execution.night_reading import (
    CAPTURE,
    ask,
    is_open,
    look,
    transport_for,
)
from wayfindinglib.observatory.control import hardware_operations

if TYPE_CHECKING:
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = ["finish_left_over", "warm_camera"]

logger = logging.getLogger(__name__)

_SESSION = "A session is running or paused. Stop it before you warm up the camera."
_CAPTURE = "The camera is taking pictures. Stop them before you warm it up."


def _imaging(context: ControlContext) -> str | None:
    """Say why the camera has to stay cold.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the list of captures and the telescope.

    Returns
    -------
    why : `str` or `None`
        What to tell the user, or `None` when nothing takes pictures.

    Notes
    -----
    Raises `ExternalServiceError` when the telescope computer does not say
    what runs on it.
    """
    if context.capture_runs.is_running():
        return _CAPTURE
    transport = transport_for(context)
    if transport is None:
        return _SESSION if context.night_session.active else None
    if not is_open(transport):
        return None
    night = look(transport)
    if night.is_active or darks_of(context, transport, night) is not None:
        return _SESSION
    if transport.run([ask(CAPTURE, "getSequenceQueueStatus")])[0].value == "Running":
        return _CAPTURE
    return None


def _imaging_if_known(context: ControlContext) -> str | None:
    """Ask `_imaging` again at the end of a warm-up.

    A telescope computer that does not answer then does not keep the cooler
    on: nothing showed pictures being taken when the warm-up began, and a set
    temperature from a night would have ended it.

    Returns
    -------
    why : `str` or `None`
        As `_imaging`, and `None` when it cannot be told.
    """
    try:
        return _imaging(context)
    except (AstrometricsError, OSError) as error:
        logger.debug("The telescope did not say whether it takes pictures: %s", error)
        return None


def warm_camera(context: ControlContext) -> None:
    """Start to warm the main camera, and return at once.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the telescope, the camera driver and the policy.

    Raises
    ------
    ConflictError
        If a session or a capture runs, or no cooled camera is connected.

    Notes
    -----
    Raises `PermissionDeniedError` in monitor mode, `ExternalServiceError`
    when the telescope computer does not say what runs on it and
    `HardwareError` if the camera does not take a command.
    """
    hardware_operations.check_camera_cooling_command(context)
    why = _imaging(context)
    if why is not None:
        raise ConflictError(why)
    context.camera_warm_up.begin(context, lambda: _imaging_if_known(context))


def finish_left_over(context: ControlContext) -> None:
    """Put back what a warm-up left set when the app closed during it.

    Call it as often as you like. It does nothing when no warm-up was left
    over, or while the camera is not connected.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the camera driver, the policy and the telescope.
    """
    context.camera_warm_up.finish_left_over(context, lambda: _imaging_if_known(context))
