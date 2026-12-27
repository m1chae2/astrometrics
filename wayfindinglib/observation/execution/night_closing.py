"""Purpose: Give the owner's shutdown setting back after a night with darks.

Description: A night with darks puts this app's own queue of closing tasks in
place of the one the owner chose in Ekos (`drivers.ekos.dark_files`). The
owner's setting is kept in a file on the telescope computer meanwhile. Ekos
takes such a setting only from a schedule, so a schedule with no jobs puts it
back.

This happens as soon as no night runs and no darks wait, however the night
ended: with its darks, without them, with Ekos or the app closed in between,
or with the link lost. The file remembers that it is still to do.

It also reads whether Ekos's closing failed, for example because the mount
did not park. Ekos commands that park, so this app only tells.
"""

from __future__ import annotations

import json
import logging
import re
import time
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from astrometricslib.exceptions import AstrometricsError, ExternalServiceError
from wayfindinglib.drivers.ekos import dark_files, plan_files
from wayfindinglib.drivers.ekos.dbus_client import Call, DBusTransport
from wayfindinglib.models.policy.delegation import ObservatoryCapability
from wayfindinglib.observation.execution import night_darks

if TYPE_CHECKING:
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = ["give_back_shutdown", "kept_shutdown", "why_closing_failed"]

logger = logging.getLogger(__name__)

_FILE_NAME = "give-back.esl"
"""The schedule without jobs, beside the files of the darks."""

_TRY_AGAIN_SECONDS = 30.0
"""Time until the next try after Ekos did not take it."""


def kept_shutdown(transport: DBusTransport, folder: str) -> dict | None:
    """Read the owner's setting, kept while this app's queue stands in.

    Parameters
    ----------
    transport : `DBusTransport`
        Reaches the telescope computer.
    folder : `str`
        The folder of the dark files.

    Returns
    -------
    kept : `dict` or `None`
        ``queue`` and ``enabled`` as the owner had them; `None` when the
        setting in Ekos is the owner's.

    Raises
    ------
    ExternalServiceError
        If the computer does not answer, so that it cannot be told.
    """
    try:
        kept = json.loads(transport.read_file(f"{folder}/{dark_files.OWN_QUEUE_NAME}"))
    except ExternalServiceError:
        raise
    except AstrometricsError, OSError, ValueError, KeyError:
        return None
    return kept if isinstance(kept, dict) and kept.get("replaced") else None


def give_back_shutdown(context: ControlContext, transport: DBusTransport) -> None:
    """Put the owner's shutdown setting back into Ekos, if ours is there.

    Call it only while no night runs and Ekos holds no jobs of anybody else,
    because the schedule takes the place of the jobs. It does nothing in
    monitor mode, while darks wait, or once nothing is left to give back. A
    failure is tried again later.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the policy and the folder of the dark files.
    transport : `DBusTransport`
        Reaches the telescope computer.
    """
    memory = context.night_session
    now = time.monotonic()
    if memory.shutdown_checked or memory.ending or memory.dither_sending or now < memory.shutdown_try_at:
        return
    if not context.delegation_policy().is_authoritative(ObservatoryCapability.CAPTURE_ORCHESTRATION):
        return
    folder = night_darks.darks_folder(context)
    try:
        kept = kept_shutdown(transport, folder)
        if kept is None:
            memory.shutdown_checked = True
            return
        if night_darks.is_waiting(transport, folder):
            return
        memory.shutdown_try_at = now + _TRY_AGAIN_SECONDS
        path = str(PurePosixPath(folder) / _FILE_NAME)
        transport.write_files({path: plan_files.write_shutdown(str(kept["queue"]), bool(kept["enabled"]))})
        loaded = transport.run([
            Call(
                "org.kde.kstars",
                "/KStars/Ekos/Scheduler",
                "org.kde.kstars.Ekos.Scheduler",
                "loadScheduler",
                "s",
                (path,),
            )
        ])[0]
        if loaded.value is not True:
            logger.info("Ekos did not take the shutdown setting back: %s", loaded.error or "no")
            return
        own = f"{folder}/{dark_files.OWN_QUEUE_NAME}"
        transport.write_files({own: json.dumps({**kept, "replaced": False})})
    except (AstrometricsError, OSError) as error:
        logger.debug("The shutdown setting could not be given back yet: %s", error)
        return
    memory.shutdown_checked = True
    logger.info("Your shutdown setting is back in Ekos.")


def why_closing_failed(transport: DBusTransport) -> str | None:
    """Say why Ekos could not close the telescope after its last night.

    Parameters
    ----------
    transport : `DBusTransport`
        Reaches the telescope computer.

    Returns
    -------
    why : `str` or `None`
        A sentence for the person; `None` when the closing went well, or its
        log cannot be read.
    """
    call = Call(
        "org.kde.kstars",
        "/KStars/Ekos/Scheduler",
        "org.freedesktop.DBus.Properties",
        "Get",
        "ss",
        ("org.kde.kstars.Ekos.Scheduler", "logText"),
    )
    lines = transport.run([call])[0].value
    for line in lines if isinstance(lines, list) else []:
        # Newest first, so what came before the last closing is not looked at.
        if "Executing pre-shutdown tasks" in str(line):
            return None
        found = re.search(r"Pre-shutdown queue failed: (.*)", str(line))
        if found is not None:
            return (
                f"The telescope could not close by itself ({found.group(1).strip()}). "
                "Check that the mount is parked."
            )
    return None
