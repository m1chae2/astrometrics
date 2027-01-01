"""Purpose: Read and judge the calibration frames that wait after a night.

Description: With darks, flats or biases in the plan, the closing tasks of Ekos
wait after the last target (`drivers.ekos.dark_files`). The flats come first,
with a light on the telescope, then the darks and biases with the telescope
covered. Everything said here is read from the telescope computer, so it is
right after a restart of the app: the script's ``holding`` file says that it
waits, the analyze log lists the frames saved, from which follows the part
that is next, the capture tool says whether frames are being taken, and the
log gives the level of each.

The camera cannot see whether the telescope is covered, so the first dark or
bias of each start is compared with the level the library's darks or biases of
the same setting have. A flat's level Ekos checks itself. KStars 3.8.3 tries
exposures for ever when the light does not let a flat reach its level, so a
start that saves no flat for a while is stopped, and the level that Ekos last
wrote in its log tells whether the light is too bright or too dim.
"""

from __future__ import annotations

import json
import logging
import math
import re
import time
from collections.abc import Container, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

import numpy as np
from astropy.io import fits

from astrometricslib.arguments import observing_night_id
from astrometricslib.exceptions import AstrometricsError, ExternalServiceError, HardwareError
from astrometricslib.parameters import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
    resolve_parameter,
)
from wayfindinglib.drivers.ekos import dark_files, plan_files
from wayfindinglib.drivers.ekos.dbus_client import USUAL_CLOSING, Call, DBusTransport
from wayfindinglib.models.planning.observation import ExposureRequest, FrameType
from wayfindinglib.models.policy.delegation import ObservatoryCapability
from wayfindinglib.models.session.night_session import NightSessionExposure, NightSessionState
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
from wayfindinglib.observatory.control import hardware_operations
from wayfindinglib.shared.calibration_matching import flat_start_exposure

if TYPE_CHECKING:
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = [
    "CALIBRATION",
    "NOT_COVERED",
    "PUT_LIGHT",
    "RELEASED_MARK",
    "SKIPPED_MARK",
    "STUCK",
    "TAKEN_MARK",
    "TOO_BRIGHT",
    "TOO_DIM",
    "HeldDarks",
    "after_darks",
    "are_saved",
    "calibration_rows",
    "close_marker",
    "darks_are_running",
    "darks_folder",
    "darks_of",
    "describe_darks",
    "end_unattended",
    "expected_level",
    "held_darks",
    "is_waiting",
    "missing_flats",
    "newest_covered",
    "outcome",
    "own_tasks",
    "waits_for",
    "was_waiting",
]

logger = logging.getLogger(__name__)

CALIBRATION = "Calibration"
"""The name the session gives the calibration frames in place of a target."""

PUT_LIGHT = "Put the light on the telescope, then press Resume."
TOO_BRIGHT = "Too bright. Dim the light, then press Resume."
TOO_DIM = "Too dim. Brighten the light, then press Resume."
COVER = "Cover the telescope, then press Resume."
NOT_COVERED = "The telescope is not covered. Cover it, then press Resume."
UNCOVER = "Uncover the telescope, then press Resume."

STUCK = (
    "The telescope takes no picture. Its software may be waiting for an answer on its own screen. Look there."
)

FLAT_TARGET_FRACTION = TunedParameter(
    name="wayfinding.flat_target_fraction",
    default=0.5,
    unit="fraction of full scale",
    description="The mean level an automatic flat aims at, as a share of the camera's full scale.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
)
"""Half of full scale: far above the read noise, and below where the camera
stops responding in proportion."""

_FULL_SCALE_ADU = 65535
"""The full scale without a camera profile: 16 bits."""

_FLAT_PATIENCE_SECONDS = 180.0
"""The longest a start of the flats goes without saving one. It holds the 60 s
after which KStars answers its own question about the light, and the test
pictures. KStars 3.8.3 would go on for ever."""

_LEVEL = re.compile(r"(?:Current ADU is|ADU stays near) (\d+)")
"""The level of a flat test picture, as the capture tool writes it
(``cameraprocess.cpp``, KStars 3.8.3 and 3.8.6)."""

_TOO_BRIGHT_LINES = ("image is saturated", "still too bright")
_TOO_DIM_LINE = "still too dark"
_FITTING_LINE = "within target ADU tolerance"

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
    """The calibration frames that the closing tasks wait for."""

    send_id: str
    rows: list[dark_files.CalibrationRow]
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


def calibration_rows(
    context: ControlContext, requests: Sequence[ExposureRequest]
) -> list[dark_files.CalibrationRow]:
    """Turn the rows of a plan into what the telescope computer is sent.

    A flat gets the wheel's name of its filter. One with no exposure gets the
    level to reach, and the exposure to try first: that of the library's past
    flats. A bias gets the camera's shortest exposure.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the filter wheel, the camera and the library. The devices
        must be connected for the wheel to be read.
    requests : `~collections.abc.Sequence` [`ExposureRequest`]
        Dark, flat and bias rows, equal ones merged.

    Returns
    -------
    rows : `list` [`CalibrationRow`]
        One for each, in order.

    Raises
    ------
    HardwareError
        If the filter wheel does not have a flat's filter, or cannot be read.
    """
    rows, names, flats = [], None, 0
    for request in requests:
        values = {
            "count": request.count,
            "gain": request.gain,
            "offset": request.offset,
            "binning": request.binning or 1,
            "frame_type": str(request.frame_type.value),
        }
        if request.frame_type != FrameType.FLAT:
            is_bias = request.frame_type == FrameType.BIAS
            exposure_s = dark_files.BIAS_EXPOSURE_S if is_bias else request.exposure_s
            rows.append(dark_files.CalibrationRow(exposure_s=exposure_s, **values))
            continue
        flats += 1
        wheel_name = None
        if request.filter.name != "NONE":
            names = hardware_operations.read_filter_names(context) if names is None else names
            wheel_name = hardware_operations.wheel_slot(context, request.filter, names or [])
            if wheel_name is None:
                raise HardwareError(
                    f"The flats need the {request.filter.name} filter, which the filter wheel does not "
                    "have or cannot be read."
                )
        is_automatic = request.exposure_s is None
        rows.append(
            dark_files.CalibrationRow(
                exposure_s=_first_try(context, request) if is_automatic else request.exposure_s,
                filter_name=wheel_name,
                target_adu=_flat_target_adu(context) if is_automatic else None,
                place=flats,
                **values,
            )
        )
    return rows


def _first_try(context: ControlContext, request: ExposureRequest) -> float:
    """Give the exposure an automatic flat is tried with first.

    Returns
    -------
    exposure_s : `float`
        That of the library's past flats through the filter.
    """
    try:
        flats = list(context.astrometrics.calibration.frames.query(kind="flat", filter=request.filter))
    except (AttributeError, AstrometricsError, OSError) as error:
        logger.debug("The stored flats could not be listed: %s", error)
        flats = []
    return flat_start_exposure(flats, request)


def _flat_target_adu(context: ControlContext) -> int:
    """Give the level an automatic flat is to reach.

    Returns
    -------
    level : `int`
        The share of the camera's full scale, in ADU.
    """
    camera = context.active_camera()
    try:
        full_scale = float(camera.profile.clip_ceiling_adu.value)
    except (AttributeError, TypeError, ValueError, AstrometricsError) as error:
        logger.debug("The camera's full scale is not known: %s", error)
        full_scale = _FULL_SCALE_ADU
    return round(full_scale * float(resolve_parameter(FLAT_TARGET_FRACTION).value))


def _saved_lines(transport: DBusTransport, send_id: str, rejected: Container[str] = ()) -> list[str]:
    """List the lines of the calibration frames of a send that are saved.

    Returns
    -------
    lines : `list` [`str`]
        One for each frame in the ``Flat``, ``Dark`` or ``Bias`` folder of
        the send, without those set aside.
    """
    wanted = [f"/{folder}/{send_id}/" for folder in dark_files.FOLDERS.values()]
    lines = transport.read_captures(f"/{send_id}/").split("\n")
    return [
        line
        for line in lines
        if any(part in line for part in wanted) and not any(field in rejected for field in line.split(","))
    ]


def missing_flats(transport: DBusTransport, held: HeldDarks) -> list[dark_files.CalibrationRow]:
    """Give the flat rows of a send that lack pictures, with the count left.

    Parameters
    ----------
    transport : `DBusTransport`
        Reaches the telescope computer.
    held : `HeldDarks`
        What waits.

    Returns
    -------
    rows : `list` [`CalibrationRow`]
        Empty once every flat is saved, or with none planned.
    """
    flats = [row for row in held.rows if row.frame_type == "FLAT"]
    if not flats:
        return []
    lines = _saved_lines(transport, held.send_id)
    left = []
    for row in flats:
        prefix = f"/Flat/{held.send_id}/Flat{row.place}_"
        taken = sum(prefix in line for line in lines)
        if taken < row.count:
            left.append(replace(row, count=row.count - taken))
    return left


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
    if rows and are_saved(transport, HeldDarks(send_id, rows)):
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


def are_saved(transport: DBusTransport, held: HeldDarks, rejected: Container[str] = ()) -> bool:
    """Say whether every calibration frame of a send is saved.

    Returns
    -------
    are_saved : `bool`
        From the lines of saved pictures in the log. Every flat row must have
        its own.
    """
    saved = len(_saved_lines(transport, held.send_id, rejected))
    return (
        bool(held.rows)
        and saved >= sum(row.count for row in held.rows)
        and not missing_flats(transport, held)
    )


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


def newest_covered(
    context: ControlContext, transport: DBusTransport, send_id: str
) -> tuple[str, str, float, float] | None:
    """Give the newest dark or bias of a send with its level, from the log.

    Returns
    -------
    frame : `tuple` or `None`
        The file, its frame type (``"DARK"`` or ``"BIAS"``), its exposure in
        seconds and its median in ADU. `None` without one that was not set
        aside.
    """
    pictures = context.config.get_remote_pictures_path().rstrip("/")
    wanted = {kind: dark_files.frame_folder(pictures, send_id, kind) + "/" for kind in ("DARK", "BIAS")}
    try:
        lines = transport.read_captures(f"/{send_id}/").split("\n")
    except (AstrometricsError, OSError) as error:
        logger.debug("The levels of the frames could not be read: %s", error)
        return None
    for line in reversed(lines):
        fields = line.split(",")
        try:
            path, exposure, level = fields[5], float(fields[2]), float(fields[7])
        except IndexError, ValueError:
            continue
        kind = next((kind for kind, folder in wanted.items() if path.startswith(folder)), None)
        if kind and level >= 0 and path not in context.night_session.darks_rejected:
            return path, kind, exposure, level
    return None


def expected_level(context: ControlContext, row: dark_files.CalibrationRow) -> tuple[float, float] | None:
    """Give the level a dark or bias of a setting has, from the stored frames.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the library and the camera.
    row : `CalibrationRow`
        The setting.

    Returns
    -------
    level, margin : `tuple` [`float`, `float`] or `None`
        The median level in ADU of the stored darks of this exposure, else of
        the biases (for a bias, of the biases alone), and how far above it a
        dark may lie. `None` when the
        library has neither, or they are cut off at zero.
    """
    camera = context.active_camera()
    for kind in ("bias",) if row.frame_type == "BIAS" else ("dark", "bias"):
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
            "The telescope's software did not say how it closes a night, so the calibration frames "
            "cannot wait for you."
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
    """Say how the calibration stands, and stop it when its frames are no use.

    The flats come first. Once every one is saved, the darks and biases
    follow, after a pause to cover the telescope.

    Returns
    -------
    state : `NightSessionState`
        ``paused`` while they wait for you, else ``running``.
    """
    memory = context.night_session
    status = transport.run([ask(CAPTURE, "getSequenceQueueStatus")])[0].value
    flats = missing_flats(transport, held)
    # The camera's queue can still say "Complete" about the pictures it took
    # before these, so only the saved frames show that they are taken.
    is_taken = status == "Complete" and are_saved(transport, held, memory.darks_rejected)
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
    if flats:
        return _describe_flats(context, transport, night, held, flats, status)
    # The list of the flats may still be ending when the last one is saved.
    running = (
        night.capture_status != CAPTURE_PAUSED and status == "Running" and memory.calibration_part != "flats"
    )
    if running and not memory.darks_judged and not _set_aside_bright_dark(context, transport, held):
        running = False
    if not running:
        message = memory.darks_message or COVER
        return state_of(context, "paused", step="waiting", target_name=CALIBRATION, message=message)
    exposure, remaining = exposure_of(transport)
    message = None
    if exposure is not None:
        is_dark = any(
            row.frame_type == "DARK"
            and math.isclose(row.exposure_s, exposure.exposure_s or 0.0, rel_tol=1e-3)
            for row in held.rows
        )
        exposure = exposure.model_copy(update={"filter": "Dark" if is_dark else "Bias"})
        if exposure.frames_taken == 0 and memory.darks_started_at is not None:
            waited = time.monotonic() - memory.darks_started_at
            if waited > (exposure.exposure_s or 0.0) + _DARK_PATIENCE_SECONDS:
                message = STUCK
    return _taking(context, night, exposure, remaining, message)


def _taking(
    context: ControlContext,
    night: NightReading,
    exposure: NightSessionExposure | None,
    remaining_s: float | None,
    message: str | None,
) -> NightSessionState:
    """Give the state while calibration frames are taken.

    Returns
    -------
    state : `NightSessionState`
        ``pausing`` once a pause is asked for, else ``running``.
    """
    return state_of(
        context,
        "pausing" if night.capture_status == CAPTURE_PAUSE_PLANNED else "running",
        step="imaging",
        target_name=CALIBRATION,
        exposure=exposure,
        remaining_s=remaining_s,
        message=message,
    )


def _describe_flats(
    context: ControlContext,
    transport: DBusTransport,
    night: NightReading,
    held: HeldDarks,
    flats: Sequence[dark_files.CalibrationRow],
    status: str,
) -> NightSessionState:
    """Say how the flats stand, and stop them when none comes of the light.

    Ekos takes test pictures until one reaches the level asked for, and saves
    only those. So a start that saves no flat for a while, or one that Ekos
    gave up, has a light that does not fit.

    Returns
    -------
    state : `NightSessionState`
        ``paused`` while they wait for you, with a sentence that says what
        for, or after a pause of yours, with no sentence. Else ``running``.
    """
    memory = context.night_session
    is_paused = night.capture_status == CAPTURE_PAUSED
    running = not is_paused and status == "Running" and memory.darks_message is None
    saved = sum(row.count for row in held.rows if row.frame_type == "FLAT") - sum(row.count for row in flats)
    now = time.monotonic()
    if saved != memory.flats_saved or memory.flats_progress_at is None:
        memory.flats_saved, memory.flats_progress_at = saved, now
    message = None
    is_stalled = running and now - memory.flats_progress_at > _FLAT_PATIENCE_SECONDS
    gave_up = (
        not is_paused
        and status in ("Aborted", "Error")
        and memory.darks_started_at is not None
        and memory.darks_message is None
    )
    if is_stalled or gave_up:
        why = _why_no_flat(context, transport, held)
        if why is None:
            # Ekos wrote no level, so this says nothing about the light.
            message = STUCK if is_stalled else None
        elif context.delegation_policy().is_authoritative(ObservatoryCapability.CAPTURE_ORCHESTRATION):
            logger.warning("No flat could be taken: %s", why)
            if is_stalled:
                transport.run([ask(CAPTURE, "abort", "s", "")])
            memory.darks_message = why
            running = False
    if not running:
        # After a pause of yours the flats wait for nothing but Resume.
        is_yours = is_paused and memory.darks_message is None
        message = None if is_yours else memory.darks_message or PUT_LIGHT
        return state_of(context, "paused", step="waiting", target_name=CALIBRATION, message=message)
    exposure, remaining = exposure_of(transport)
    if exposure is not None:
        exposure = exposure.model_copy(update={"filter": f"Flat {exposure.filter}".strip()})
    return _taking(context, night, exposure, remaining, message)


def _why_no_flat(context: ControlContext, transport: DBusTransport, held: HeldDarks) -> str | None:
    """Say whether the light is too bright or too dim, from the capture log.

    The test pictures are not saved, so only Ekos's log holds their level.

    Returns
    -------
    message : `str` or `None`
        `TOO_BRIGHT` or `TOO_DIM`. `None` when nothing written since the
        flats were started says so.
    """
    lines = transport.run([read_property(CAPTURE, "logText")])[0].value
    target = next((row.target_adu for row in held.rows if row.target_adu is not None), None)
    for line in map(str, lines if isinstance(lines, list) else []):
        # Newest first. What was written before this start says nothing of it,
        # and a level that fitted is no fault of the light.
        if line == context.night_session.flats_log_mark or _FITTING_LINE in line:
            break
        if any(words in line for words in _TOO_BRIGHT_LINES):
            return TOO_BRIGHT
        if _TOO_DIM_LINE in line:
            return TOO_DIM
        found = _LEVEL.search(line)
        if found and target:
            return TOO_BRIGHT if int(found[1]) > target else TOO_DIM
    return None


def _set_aside_bright_dark(context: ControlContext, transport: DBusTransport, held: HeldDarks) -> bool:
    """Judge the first dark or bias of a start. A bright one stops them.

    The bright picture is moved out of its folder, so that no download files it
    as a dark or bias. Nothing is deleted.

    Returns
    -------
    may_go_on : `bool`
        `False` when the frames were stopped.
    """
    frame = newest_covered(context, transport, held.send_id)
    if frame is None:
        return True
    path, kind, exposure_s, level = frame
    memory = context.night_session
    row = next(
        (
            item
            for item in held.rows
            if item.frame_type == kind and (kind == "BIAS" or abs(item.exposure_s - exposure_s) < 0.5)
        ),
        None,
    )
    expected = None if row is None else expected_level(context, row)
    memory.darks_judged = True
    if not is_too_bright(level, expected):
        return True
    if not context.delegation_policy().is_authoritative(ObservatoryCapability.CAPTURE_ORCHESTRATION):
        return True
    logger.warning(
        "The frame %s has a level of %.0f ADU; one with the telescope covered has at most %.0f.",
        path,
        level,
        sum(expected or ()),
    )
    transport.run([ask(CAPTURE, "abort", "s", "")])
    memory.darks_rejected.add(path)
    memory.darks_message = NOT_COVERED
    rejected = PurePosixPath(darks_folder(context)) / "not-dark" / PurePosixPath(path).name
    transport.move_file(path, str(rejected))
    return False
