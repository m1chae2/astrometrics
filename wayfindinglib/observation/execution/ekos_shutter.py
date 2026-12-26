"""Purpose: Keep KStars from asking about a cover before the darks.

Description: For a camera without a shutter KStars stops before its first dark
and asks, on the telescope computer's own screen, whether the telescope is
covered. For a camera it does not know it first asks whether that has a
shutter. Nobody sits at that screen, and the person has said in this app
already that the telescope is covered.

KStars asks nothing about a camera in its list ``shutterfulCCDs``, also when
the camera is in ``shutterlessCCDs`` as well (3.8.3 and 3.8.6,
``CaptureDeviceAdaptor::queryHasShutter``; tried on 3.8.6). So the camera is
put in that list for the time of the darks. The owner's list is kept in a
file on the telescope computer meanwhile, and put back after the night.

KStars remembers the answer until Ekos is closed. So the list is set when a
night with darks starts, before anything can ask.
"""

from __future__ import annotations

import json
import logging
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from astrometricslib.exceptions import AstrometricsError, ExternalServiceError
from wayfindinglib.drivers.ekos.dbus_client import Call, DBusTransport
from wayfindinglib.models.policy.delegation import ObservatoryCapability

if TYPE_CHECKING:
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = ["put_back", "say_covered"]

logger = logging.getLogger(__name__)

_KSTARS = ("org.kde.kstars", "/KStars", "org.kde.kstars")
_OPTION = "shutterfulCCDs"
_CAMERA = (
    "org.kde.kstars",
    "/KStars/Ekos/Capture",
    "org.freedesktop.DBus.Properties",
    "Get",
    "ss",
    ("org.kde.kstars.Ekos.Capture", "camera"),
)
_FILE_NAME = "shutter.json"


def _path(context: ControlContext) -> str:
    """Give the file that keeps the owner's list.

    Returns
    -------
    path : `str`
        On the telescope computer.
    """
    pictures = context.config.get_remote_pictures_path().rstrip("/")
    return str(PurePosixPath(pictures) / ".astrometrics-plans" / _FILE_NAME)


def _read(transport: DBusTransport) -> list[str] | None:
    """Read the list.

    Returns
    -------
    cameras : `list` [`str`] or `None`
        `None` when KStars does not say.
    """
    reply = transport.run([Call(*_KSTARS, "getOption", "s", (_OPTION,))])[0]
    return [str(name) for name in reply.value] if reply.ok and isinstance(reply.value, list) else None


def _write(transport: DBusTransport, cameras: list[str]) -> None:
    """Change the list. KStars sends no answer back."""
    values = (_OPTION, "as", str(len(cameras)), *cameras)
    transport.run([Call(*_KSTARS, "setOption", "sv", values, no_reply=True)])


def _kept(transport: DBusTransport, path: str) -> dict:
    """Read what is kept.

    Returns
    -------
    kept : `dict`
        ``yours`` and ``set``, or nothing.

    Raises
    ------
    ExternalServiceError
        If the computer does not answer.
    """
    try:
        kept = json.loads(transport.read_file(path))
    except ExternalServiceError:
        raise
    except AstrometricsError, OSError, ValueError, KeyError:
        return {}
    return kept if isinstance(kept, dict) and "yours" in kept and "set" in kept else {}


def say_covered(context: ControlContext, transport: DBusTransport) -> None:
    """Have KStars take darks without a question.

    A failure is logged. The darks then may wait for a click on the telescope
    computer's screen, which the state says.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the pictures folder.
    transport : `DBusTransport`
        Reaches the telescope computer. Ekos must have its camera.
    """
    context.night_session.shutter_checked = False
    try:
        camera = transport.run([Call(*_CAMERA)])[0].value
        current = _read(transport)
        if not isinstance(camera, str) or not camera or current is None:
            logger.warning("KStars did not name its camera, so it may ask about the cover.")
            return
        if camera in current:
            return
        path = _path(context)
        wanted = [*current, camera]
        # Written first, so that a lost connection cannot lose the list.
        transport.write_files({path: json.dumps({"yours": current, "set": wanted})})
        _write(transport, wanted)
        if _read(transport) != wanted:
            logger.warning("KStars did not take the camera's shutter setting, so it may ask about the cover.")
    except (AstrometricsError, OSError) as error:
        logger.warning("KStars could not be told that the telescope is covered: %s", error)


def put_back(context: ControlContext, transport: DBusTransport) -> None:
    """Give the owner's list back, if ours still stands.

    Call it while no night runs and no darks wait. It does nothing in monitor
    mode, or once nothing is left. A failure is tried again at the next call.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the policy and the pictures folder.
    transport : `DBusTransport`
        Reaches the telescope computer.
    """
    memory = context.night_session
    if memory.shutter_checked or memory.darks_starting or memory.dither_sending or memory.ending:
        return
    if not context.delegation_policy().is_authoritative(ObservatoryCapability.CAPTURE_ORCHESTRATION):
        return
    try:
        path = _path(context)
        kept = _kept(transport, path)
        if kept:
            current = _read(transport)
            if current is None:
                return
            # A list that you changed meanwhile stays.
            if current == kept["set"]:
                _write(transport, kept["yours"])
                if _read(transport) != kept["yours"]:
                    return
            transport.write_files({path: "{}"})
    except (AstrometricsError, OSError) as error:
        logger.debug("The camera's shutter setting could not be given back yet: %s", error)
        return
    memory.shutter_checked = True
