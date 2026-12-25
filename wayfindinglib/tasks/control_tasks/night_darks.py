"""Purpose: Read and judge the darks that wait at the end of a night.

Description: With darks in the plan, the closing tasks of Ekos wait after the
last target (`drivers.ekos.dark_files`). Everything said here is read from
the telescope computer, so it is right after a restart of the app: the
script's ``holding`` file says that it waits, the capture tool says whether
darks are being taken, and the analyze log gives the level of each.

The camera cannot see whether the telescope is covered, so the first dark of
each start is compared with the level the library's darks or biases of the
same setting have.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

import numpy as np
from astropy.io import fits

from astrometricslib.arguments import observing_night_id
from astrometricslib.exceptions import AstrometricsError
from wayfindinglib.drivers.ekos import dark_files
from wayfindinglib.drivers.ekos.dbus_client import Call, DBusTransport

if TYPE_CHECKING:
    from wayfindinglib.api.observatory.context import ControlContext

__all__ = [
    "DARKS",
    "NOT_COVERED",
    "NOT_TAKEN",
    "SKIPPED_MARK",
    "TAKEN",
    "TAKEN_MARK",
    "HeldDarks",
    "close_marker",
    "darks_folder",
    "expected_level",
    "held_darks",
    "newest_dark",
    "outcome",
    "own_tasks",
    "waits_for",
    "was_waiting",
]

logger = logging.getLogger(__name__)

DARKS = "Darks"
"""The name the session gives the darks in place of a target."""

COVER = "Cover the telescope, then press Resume."
NOT_COVERED = "The telescope is not covered. Cover it, then press Resume."
TAKEN = "The darks are taken."
NOT_TAKEN = "The darks were not taken."

TAKEN_MARK = "taken"
"""Put before the send id in the waiting file once the app saw the darks
taken."""

SKIPPED_MARK = "skipped"
"""The same for darks you gave up with Stop or Next target."""

_CONNECTED = 2
"""Ekos's number for devices that are connected."""

_MARGIN_SIGMAS = 5.0
"""Frame to frame scatters of the stored darks' medians that a dark may lie
above their level. It is never less than one pixel noise of a stored dark:
the medians of one setting mostly agree to the digit, so their scatter alone
would be zero. On the library of 2026-12: ASI533 (offset 10) median 396 ADU,
pixel noise 5.9, so a dark above 402 is refused; D5300 (ISO 800) median 600,
noise 8.9, scatter under 1, so above 609."""

_STORED_DARKS = 8
"""Stored darks of a setting that are opened to judge by."""

_PLANS_FOLDER = ".astrometrics-plans"


@dataclass(frozen=True)
class HeldDarks:
    """The darks that the closing tasks wait for."""

    send_id: str
    rows: list[dark_files.DarkRow]
    here: bool = False
    """Whether no closing of Ekos waits, so the app ends the night itself."""


def darks_folder(context: ControlContext) -> str:
    """Give the fixed folder of the dark files on the telescope computer.

    Returns
    -------
    folder : `str`
        The folder.
    """
    pictures = context.config.get_remote_pictures_path().rstrip("/")
    return str(PurePosixPath(pictures) / _PLANS_FOLDER / "darks")


def _read(transport: DBusTransport, path: str) -> str:
    """Read a file that may not be there.

    Returns
    -------
    text : `str`
        Its text without the last new line, or an empty string.
    """
    try:
        return transport.read_file(path).strip()
    except AstrometricsError, OSError, KeyError:
        return ""


def close_marker(transport: DBusTransport, folder: str, mark: str) -> None:
    """Note how the wait of a send ended: the waiting script then ends.

    Parameters
    ----------
    transport : `DBusTransport`
        Reaches the telescope computer.
    folder : `str`
        The folder of the dark files.
    mark : `str`
        `TAKEN_MARK` or `SKIPPED_MARK`.
    """
    marker = str(PurePosixPath(folder) / dark_files.WAITING_NAME)
    send_id = _read(transport, marker).rpartition(":")[2]
    transport.write_files({marker: f"{mark}:{send_id}"})


def outcome(context: ControlContext, transport: DBusTransport) -> str | None:
    """Say how the darks of the last send ended.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the folder of the dark files.
    transport : `DBusTransport`
        Reaches the telescope computer.

    Returns
    -------
    outcome : `str` or `None`
        ``"taken"``, ``"missed"`` or `None` when there is nothing to say:
        no darks, another night's, or a wait that has not ended.
    """
    folder = PurePosixPath(darks_folder(context))
    marker = _read(transport, str(folder / dark_files.WAITING_NAME))
    mark, _, send_id = marker.rpartition(":")
    if not send_id or send_id == "released":
        return None
    try:
        sent = datetime.strptime(send_id.split("_")[0], "%Y%m%dT%H%M%S").replace(tzinfo=UTC)
    except ValueError:
        return None
    recent = observing_night_id(sent.timestamp()) == observing_night_id(datetime.now(UTC).timestamp())
    if not (recent or send_id == context.night_session.darks_send):
        return None
    if mark:
        return "taken" if mark == TAKEN_MARK else "missed"
    rows = dark_files.read_rows(_read(transport, str(folder / dark_files.ROWS_NAME)))
    lines = transport.read_captures(f"/Dark/{send_id}/").split("\n")
    if rows and sum(bool(line) for line in lines) >= sum(row.count for row in rows):
        return "taken"
    # While Ekos holds its devices, its closing may still come to the wait.
    ekos = ("org.kde.kstars", "/KStars/Ekos", "org.freedesktop.DBus.Properties", "Get", "ss")
    status = transport.run([Call(*ekos, ("org.kde.kstars.Ekos", "indiStatus"))])[0]
    return "missed" if status.ok and status.value != _CONNECTED else None


def was_waiting(transport: DBusTransport, folder: str) -> bool:
    """Say whether an earlier night left darks marked as waiting.

    Returns
    -------
    was_waiting : `bool`
        Whether the marker names a send.
    """
    return _read(transport, str(PurePosixPath(folder) / dark_files.WAITING_NAME)) not in ("", "released")


def waits_for(transport: DBusTransport, folder: str, send_id: str) -> bool:
    """Say whether a send has darks still to take.

    Returns
    -------
    waits_for : `bool`
        Whether the marker names it.
    """
    return _read(transport, str(PurePosixPath(folder) / dark_files.WAITING_NAME)) == send_id


def held_darks(context: ControlContext, transport: DBusTransport) -> HeldDarks | None:
    """Say whether darks wait to be taken.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the pictures folder.
    transport : `DBusTransport`
        Reaches the telescope computer.

    Returns
    -------
    held : `HeldDarks` or `None`
        `None` when nothing waits, or was released.
    """
    folder = PurePosixPath(darks_folder(context))
    send_id = _read(transport, str(folder / dark_files.HOLDING_NAME))
    if not send_id or _read(transport, str(folder / dark_files.WAITING_NAME)) != send_id:
        return None
    rows = dark_files.read_rows(_read(transport, str(folder / dark_files.ROWS_NAME)))
    return HeldDarks(send_id, rows, _read(transport, str(folder / dark_files.HERE_NAME)) == send_id)


def newest_dark(
    context: ControlContext, transport: DBusTransport, send_id: str
) -> tuple[str, float, float] | None:
    """Give the newest dark of a send with its level, from the analyze log.

    Returns
    -------
    dark : `tuple` or `None`
        The file, its exposure in seconds and its median in ADU. `None`
        without one that was not set aside.
    """
    pictures = context.config.get_remote_pictures_path().rstrip("/")
    wanted = dark_files.dark_folder(pictures, send_id) + "/"
    try:
        lines = transport.read_captures(wanted).split("\n")
    except (AstrometricsError, OSError) as error:
        logger.debug("The levels of the darks could not be read: %s", error)
        return None
    for line in reversed(lines):
        fields = line.split(",")
        try:
            path, exposure, level = fields[5], float(fields[2]), float(fields[7])
        except IndexError, ValueError:
            continue
        if level >= 0 and path not in context.night_session.darks_rejected:
            return path, exposure, level
    return None


def expected_level(context: ControlContext, row: dark_files.DarkRow) -> tuple[float, float] | None:
    """Give the level a dark of this setting has, from the stored frames.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the library and the camera.
    row : `DarkRow`
        The setting.

    Returns
    -------
    level, margin : `tuple` [`float`, `float`] or `None`
        The median level in ADU of the stored darks of this exposure, else of
        the biases, and how far above it a dark may lie. `None` when the
        library has neither, or they are cut off at zero.
    """
    camera = context.active_camera()
    for kind in ("dark", "bias"):
        try:
            frames = list(context.astrometrics.calibration.frames.query(kind=kind))
        except (AttributeError, AstrometricsError, OSError) as error:
            logger.debug("The stored darks could not be listed: %s", error)
            return None
        # Stored frames of another offset have another level, so each offset
        # is judged by itself.
        levels: dict[int | None, list[float]] = {}
        noises: dict[int | None, list[float]] = {}
        for frame in frames:
            capture = frame.capture
            if camera is not None and (capture.camera or "").casefold() != camera.name.casefold():
                continue
            if kind == "dark" and abs((capture.exposure_s or 0.0) - row.exposure_s) >= 0.5:
                continue
            wanted = ((row.gain, capture.gain), (row.offset, capture.offset))
            if any(want is not None and found is not None and found != want for want, found in wanted):
                continue
            if len(levels.get(capture.offset, [])) == _STORED_DARKS:
                continue
            try:
                pixels = fits.getdata(frame.path, memmap=False)[..., ::7, ::7].astype(np.float32)
            except (OSError, TypeError) as error:
                logger.debug("A stored dark could not be read: %s", error)
                continue
            level = float(np.median(pixels))
            noise = 1.4826 * float(np.median(np.abs(pixels - level)))
            # A frame cut off at zero shows no level.
            if noise <= 0:
                continue
            levels.setdefault(capture.offset, []).append(level)
            noises.setdefault(capture.offset, []).append(noise)
        judged = [
            (
                float(np.median(found)),
                max(_MARGIN_SIGMAS * float(np.std(found)), float(np.median(noises[offset]))),
            )
            for offset, found in levels.items()
        ]
        # With the offset unknown, the brightest setting is the fair limit.
        if judged:
            return max(judged, key=sum)
    return None


def is_too_bright(level: float, expected: tuple[float, float] | None) -> bool:
    """Say whether a picture is too bright to be a dark.

    Parameters
    ----------
    level : `float`
        Its median, in ADU.
    expected : `tuple` [`float`, `float`] or `None`
        The level of the stored darks and the margin above it.

    Returns
    -------
    is_too_bright : `bool`
        `False` also when there is nothing to compare with.
    """
    return expected is not None and level > expected[0] + expected[1]


def own_tasks(transport: DBusTransport, queue: str, enabled: bool) -> list[dict] | None:
    """Read the tasks of the shutdown queue you had set.

    Parameters
    ----------
    transport : `DBusTransport`
        Reaches the telescope computer.
    queue : `str`
        The setting: the path of a queue or a script, or empty.
    enabled : `bool`
        Whether you had shutdown tasks switched on.

    Returns
    -------
    tasks : `list` [`dict`] or `None`
        `None` for the usual tasks of KStars, also when your queue cannot be
        read.
    """
    if not enabled:
        return []
    name = PurePosixPath(queue).name
    if not queue or name == "observatory_shutdown.json":
        return None
    if not name.endswith(".json"):
        return [{"template_id": "script_execute", "device": "", "parameters": {"script_path": queue}}]
    try:
        tasks = json.loads(transport.read_file(queue))["tasks"]
    except (AstrometricsError, OSError, ValueError, KeyError, TypeError) as error:
        logger.warning("Your shutdown queue could not be read, so the usual one is used: %s", error)
        return None
    return [task for task in tasks if isinstance(task, dict)]
