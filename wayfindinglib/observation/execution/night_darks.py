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
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

import numpy as np
from astropy.io import fits

from astrometricslib.arguments import observing_night_id
from astrometricslib.exceptions import AstrometricsError, ExternalServiceError, HardwareError
from wayfindinglib.drivers.ekos import dark_files, plan_files
from wayfindinglib.drivers.ekos.dbus_client import USUAL_CLOSING, Call, DBusTransport
from wayfindinglib.models.policy.delegation import ObservatoryCapability
from wayfindinglib.models.session.night_session import NightSessionState
from wayfindinglib.observation.execution.night_reading import (
    CAPTURE,
    CAPTURE_PAUSE_PLANNED,
    CAPTURE_PAUSED,
    CONNECTED,
    EKOS,
    JOB_ENDED,
    NightReading,
    ask,
    exposure_of,
    read_property,
    sequence_of,
    state_of,
)

if TYPE_CHECKING:
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = [
    "DARKS",
    "NOT_COVERED",
    "RELEASED_MARK",
    "SKIPPED_MARK",
    "STUCK",
    "TAKEN_MARK",
    "HeldDarks",
    "after_darks",
    "are_saved",
    "close_marker",
    "darks_are_running",
    "darks_folder",
    "darks_of",
    "describe_darks",
    "end_unattended",
    "expected_level",
    "held_darks",
    "is_waiting",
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
UNCOVER = "Uncover the telescope, then press Resume."

STUCK = (
    "The telescope takes no dark. Its software may be waiting for an answer on its own screen. Look there."
)

TAKEN_MARK = dark_files.TAKEN_MARK
"""Put before the send id in the waiting file once the app saw the darks
taken."""

SKIPPED_MARK = "skipped"
"""The same for darks you gave up with Stop or Next target."""

RELEASED_MARK = "released"
"""In place of a send id: no darks are to be taken any more."""

_CLOSING_SECONDS = 60.0
"""How long Ekos may stand still between its last target and the wait."""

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

    Raises
    ------
    ExternalServiceError
        If the telescope computer does not answer.
    """
    try:
        return transport.read_file(path).strip()
    except ExternalServiceError:
        # A computer that does not answer says nothing about the file. Read as
        # empty, the darks that wait for you would look as if none did.
        raise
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


def outcome(context: ControlContext, transport: DBusTransport, *, ekos_is_gone: bool = False) -> str | None:
    """Say how the darks of the last send ended. Ask only with no night on.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the folder of the dark files.
    transport : `DBusTransport`
        Reaches the telescope computer.
    ekos_is_gone : `bool`, optional
        Whether KStars is closed, or was started again since, so that nothing
        waits for the darks any more.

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
    if ekos_is_gone:
        return "missed"
    # While Ekos holds its devices, its closing may still come to the wait.
    # It does so within seconds. Ekos keeps them after a closing as well
    # (`standing_options`), so time decides then.
    ekos = ("org.kde.kstars", "/KStars/Ekos", "org.freedesktop.DBus.Properties", "Get", "ss")
    status = transport.run([Call(*ekos, ("org.kde.kstars.Ekos", "indiStatus"))])[0]
    if status.ok and status.value != _CONNECTED:
        return "missed"
    memory, now = context.night_session, time.monotonic()
    memory.unattended_since = memory.unattended_since or now
    return "missed" if now - memory.unattended_since > _CLOSING_SECONDS else None


def are_saved(transport: DBusTransport, held: HeldDarks) -> bool:
    """Say whether every dark of a send is saved.

    Returns
    -------
    are_saved : `bool`
        From the lines of saved pictures in the log.
    """
    lines = transport.read_captures(f"/Dark/{held.send_id}/").split("\n")
    return bool(held.rows) and sum(bool(line) for line in lines) >= sum(row.count for row in held.rows)


def is_waiting(transport: DBusTransport, folder: str) -> bool:
    """Say whether darks of a send are still to be taken or given up.

    Returns
    -------
    is_waiting : `bool`
        Whether the marker names a send without saying how it ended.
    """
    marker = _read(transport, str(PurePosixPath(folder) / dark_files.WAITING_NAME))
    return marker not in ("", RELEASED_MARK) and ":" not in marker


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


def own_tasks(transport: DBusTransport, queue: str, enabled: bool) -> list[dict]:
    """Read the tasks that close the telescope after a night without darks.

    These are the tasks of the shutdown queue you had set, or the usual ones
    of the KStars on the telescope computer. They are read from there, because
    each version of KStars knows other tasks. A task that this KStars does not
    know is left out: it would refuse the whole queue.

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
    tasks : `list` [`dict`]
        The tasks, in their order.

    Raises
    ------
    HardwareError
        If this KStars cannot park the mount and wait for the darks, or does
        not say what it can do.
    """
    files = transport.read_task_files()
    known = _known_tasks(files)
    if not {"mount_park", "script_execute"} <= known:
        raise HardwareError(
            "The telescope's software did not say how it closes a night, so the darks cannot wait for you."
        )
    usual = _tasks_of(files.get(USUAL_CLOSING, ""))
    name = PurePosixPath(queue).name
    if not enabled:
        tasks = []
    elif not queue or name in (PurePosixPath(USUAL_CLOSING).name, dark_files.QUEUE_NAME):
        # The app's own queue is never yours: the note of yours was lost.
        tasks = usual
    elif not name.endswith(".json"):
        tasks = [{"template_id": "script_execute", "device": "", "parameters": {"script_path": queue}}]
    else:
        try:
            tasks = _tasks_of(transport.read_file(queue))
        except (AstrometricsError, OSError) as error:
            logger.warning("Your shutdown queue could not be read, so the usual one is used: %s", error)
            tasks = usual
    unknown = sorted({str(task.get("template_id")) for task in tasks} - known)
    if unknown:
        logger.info("The telescope's software does not know these closing tasks: %s", ", ".join(unknown))
    return [task for task in tasks if task.get("template_id") in known]


def _known_tasks(files: Mapping[str, str]) -> set[str]:
    """List the tasks that a KStars knows, from its templates.

    Returns
    -------
    names : `set` [`str`]
        Their names.
    """
    names: set[str] = set()
    for path, text in files.items():
        if path.startswith("templates/"):
            try:
                names |= {str(template["id"]) for template in json.loads(text)["templates"]}
            except ValueError, KeyError, TypeError:
                logger.debug("The task templates in %s could not be read", path)
    return names


def _tasks_of(text: str) -> list[dict]:
    """Read the tasks of a queue.

    Returns
    -------
    tasks : `list` [`dict`]
        Its tasks; none when the text is no queue.
    """
    try:
        return [task for task in json.loads(text)["tasks"] if isinstance(task, dict)]
    except ValueError, KeyError, TypeError:
        return []


_DARK_PATIENCE_SECONDS = 90.0
"""Time for the first dark on top of its exposure: to cool, and to save."""


def darks_of(context: ControlContext, transport: DBusTransport, night: NightReading) -> HeldDarks | None:
    """Say whether the darks of this night wait to be taken, or are taken.

    A closing that is not the night's end, such as Ekos waiting hours for a
    later target, is let go on. What is found is kept in the session's memory
    (``holds_darks``).

    Parameters
    ----------
    context : `ControlContext`
        Supplies the pictures folder.
    transport : `DBusTransport`
        Reaches the telescope computer.
    night : `NightReading`
        What Ekos says.

    Returns
    -------
    held : `HeldDarks` or `None`
        The darks, when the closing tasks wait for them.
    """
    held = _darks_held_for(context, transport, night)
    context.night_session.holds_darks = held is not None
    return held


def _darks_held_for(
    context: ControlContext, transport: DBusTransport, night: NightReading
) -> HeldDarks | None:
    """Read from the telescope computer the darks that this night waits for.

    Returns
    -------
    held : `HeldDarks` or `None`
        As `darks_of`.
    """
    ended = bool(night.jobs) and all(job.get("state") in JOB_ENDED for job in night.jobs)
    if not (ended or night.current is None):
        return None
    held = held_darks(context, transport)
    if held is None:
        return None
    if held.here:
        status = transport.run([read_property(EKOS, "indiStatus")])[0]
        is_attended = not status.ok or status.value == CONNECTED
    else:
        # The script's mark is left over when KStars was closed during it.
        is_attended = night.is_active
    if not is_attended:
        return None
    jobs_send = plan_files.send_of(sequence_of(night.jobs[0])) if night.jobs else ""
    # Darks the night itself holds wait behind no closing, also beside jobs
    # that were not finished, as after the end at dawn.
    if jobs_send == held.send_id and not ended and not held.here:
        folder = PurePosixPath(darks_folder(context))
        transport.write_files({str(folder / dark_files.GO_ON_NAME): held.send_id})
        return None
    context.night_session.darks_send = held.send_id
    context.night_session.active = True
    return held


def end_unattended(context: ControlContext, transport: DBusTransport, *, ekos_is_gone: bool = False) -> bool:
    """End the wait for darks that nobody waits for any more.

    The script that waits can fail, and Ekos or KStars can close during it.
    The mark on the telescope computer then tells this and every later app.

    Returns
    -------
    is_missed : `bool`
        Whether darks of this night were not taken.
    """
    if outcome(context, transport, ekos_is_gone=ekos_is_gone) != "missed":
        return False
    folder = darks_folder(context)
    may_write = context.delegation_policy().is_authoritative(ObservatoryCapability.CAPTURE_ORCHESTRATION)
    if may_write and is_waiting(transport, folder):
        logger.info("Nobody waits for the darks any more, so they count as not taken.")
        close_marker(transport, folder, SKIPPED_MARK)
    return True


def darks_are_running(transport: DBusTransport) -> bool:
    """Say whether the capture tool is working through its queue.

    Returns
    -------
    is_running : `bool`
        Whether it says ``Running``.
    """
    return transport.run([ask(CAPTURE, "getSequenceQueueStatus")])[0].value == "Running"


def after_darks(context: ControlContext) -> NightSessionState:
    """Say how the session stands once every dark is saved.

    With a target added while the darks waited, the session stays paused: the
    telescope is still covered, and nothing is taken until you resume.

    Returns
    -------
    state : `NightSessionState`
        ``paused`` while such a target can still be taken, else ``done``.
    """
    until = context.night_session.darks_more_until
    if until is None or time.time() >= until:
        return state_of(context, "done")
    # A mount that did not park is told here too, as after any night.
    failure = context.park_watch.failure(context) or context.night_session.closing_failure
    return state_of(context, "paused", step="waiting", message=failure or UNCOVER)


def describe_darks(
    context: ControlContext, transport: DBusTransport, night: NightReading, held: HeldDarks
) -> NightSessionState:
    """Say how the darks stand, and stop them if the telescope is open.

    Returns
    -------
    state : `NightSessionState`
        ``paused`` while they wait for you, else ``running``.
    """
    memory = context.night_session
    status = transport.run([ask(CAPTURE, "getSequenceQueueStatus")])[0].value
    # The camera's queue can still say "Complete" about the pictures it took
    # before the darks, so only the saved darks show that they are taken.
    is_taken = status == "Complete" and are_saved(transport, held)
    if held.here and is_taken:
        # No closing of Ekos follows, so only the wait ends. The devices stay
        # connected and Ekos stays open, as after every session.
        close_marker(transport, darks_folder(context), TAKEN_MARK)
        context.night_session.active = False
        context.night_session.holds_darks = False
        return after_darks(context)
    if is_taken:
        # The script ends by itself, and the other closing tasks follow.
        return state_of(context, "stopping", step="parking")
    running = night.capture_status != CAPTURE_PAUSED and status == "Running"
    if running and not memory.darks_judged and not _set_aside_bright_dark(context, transport, held):
        running = False
    if not running:
        message = memory.darks_message or COVER
        return state_of(context, "paused", step="waiting", target_name=DARKS, message=message)
    exposure, remaining = exposure_of(transport)
    message = None
    if exposure is not None:
        exposure = exposure.model_copy(update={"filter": "Dark"})
        if exposure.frames_taken == 0 and memory.darks_started_at is not None:
            waited = time.monotonic() - memory.darks_started_at
            if waited > (exposure.exposure_s or 0.0) + _DARK_PATIENCE_SECONDS:
                message = STUCK
    return state_of(
        context,
        "pausing" if night.capture_status == CAPTURE_PAUSE_PLANNED else "running",
        step="imaging",
        target_name=DARKS,
        exposure=exposure,
        remaining_s=remaining,
        message=message,
    )


def _set_aside_bright_dark(context: ControlContext, transport: DBusTransport, held: HeldDarks) -> bool:
    """Judge the first dark of a start. A bright one stops the darks.

    The bright picture is moved out of the ``Dark`` folder, so that no
    download files it as a dark. Nothing is deleted.

    Returns
    -------
    may_go_on : `bool`
        `False` when the darks were stopped.
    """
    dark = newest_dark(context, transport, held.send_id)
    if dark is None:
        return True
    path, exposure_s, level = dark
    memory = context.night_session
    row = next((item for item in held.rows if abs(item.exposure_s - exposure_s) < 0.5), None)
    expected = None if row is None else expected_level(context, row)
    memory.darks_judged = True
    if not is_too_bright(level, expected):
        return True
    if not context.delegation_policy().is_authoritative(ObservatoryCapability.CAPTURE_ORCHESTRATION):
        return True
    logger.warning(
        "The dark %s has a level of %.0f ADU; a dark has at most %.0f.", path, level, sum(expected or ())
    )
    transport.run([ask(CAPTURE, "abort", "s", "")])
    memory.darks_rejected.add(path)
    memory.darks_message = NOT_COVERED
    rejected = PurePosixPath(darks_folder(context)) / "not-dark" / PurePosixPath(path).name
    transport.move_file(path, str(rejected))
    return False
