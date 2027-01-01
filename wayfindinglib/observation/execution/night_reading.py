"""Purpose: Read the night that the telescope runs by itself.

Description: Ekos, the scheduler of KStars on the telescope's computer, can
take a whole night alone. This module reads it over D-Bus and says what it
does now. Everything comes from Ekos, so a restart of this app loses nothing.
The commands are in `observation.execution.ekos_session`.

A read commands one thing only: it resumes a pause that this app made for a
refocus and could not undo, because it was closed or lost the telescope. A
file beside the night's plan marks such a pause.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

from astrometricslib import FrameRecord
from astrometricslib.arguments import observing_night_id
from astrometricslib.exceptions import AstrometricsError, ExternalServiceError
from wayfindinglib.drivers.ekos import plan_files
from wayfindinglib.drivers.ekos.analyze_log_parser import read_focus_lines
from wayfindinglib.drivers.ekos.dbus_client import Call, DBusTransport, Reply, SshTransport
from wayfindinglib.drivers.stellarmate_interface import StellarMateInterface
from wayfindinglib.models.session.night_session import NightSessionExposure, NightSessionState

if TYPE_CHECKING:
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = [
    "ALIGN",
    "CAPTURE",
    "CAPTURE_CAPTURING",
    "CAPTURE_DITHERING",
    "CAPTURE_PAUSED",
    "CAPTURE_PAUSE_PLANNED",
    "CAPTURE_PROGRESS",
    "CAPTURE_SUSPENDED",
    "CONNECTED",
    "EKOS",
    "FOCUS",
    "FOCUS_BUSY",
    "FOCUS_COMPLETE",
    "FOCUS_TRAIN",
    "GUIDE",
    "JOB_ENDED",
    "JOB_FAILED",
    "KSTARS",
    "MOUNT",
    "MOUNT_MOVING",
    "SCHEDULER",
    "SCHEDULER_PAUSED",
    "SCHEDULER_SHUTDOWN",
    "STAGE_CAPTURING",
    "STAGE_FOCUSING",
    "UNREACHABLE",
    "NightReading",
    "ask",
    "close_watch",
    "current_index",
    "exposure_of",
    "focus_status_call",
    "focus_status_of",
    "focused_tonight",
    "guider_is_stuck",
    "is_open",
    "last_focus",
    "look",
    "open_guider",
    "planned_exposure",
    "reach_guider",
    "read_property",
    "sequence_of",
    "state_of",
    "temperature_change_since_focus",
    "tonight_id",
    "transport_for",
]

logger = logging.getLogger(__name__)


UNREACHABLE = "The telescope cannot be reached."
"""Said when there is no Ekos to ask."""


KSTARS = "org.kde.kstars"


SCHEDULER = ("/KStars/Ekos/Scheduler", "org.kde.kstars.Ekos.Scheduler")


CAPTURE = ("/KStars/Ekos/Capture", "org.kde.kstars.Ekos.Capture")


GUIDE = ("/KStars/Ekos/Guide", "org.kde.kstars.Ekos.Guide")


ALIGN = ("/KStars/Ekos/Align", "org.kde.kstars.Ekos.Align")


MOUNT = ("/KStars/Ekos/Mount", "org.kde.kstars.Ekos.Mount")


EKOS = ("/KStars/Ekos", "org.kde.kstars.Ekos")


FOCUS = ("/KStars/Ekos/Focus", "org.kde.kstars.Ekos.Focus")


FOCUS_TRAIN = "Primary"
"""The name of the main camera's equipment train in Ekos."""

_NOT_THERE = (
    "No such object",
    "Unknown object",
    "UnknownObject",
    "No such interface",
    "was not found in object",
)
"""What D-Bus says for a tool that KStars has not made yet."""

_GUIDER_PATIENCE_SECONDS = 60.0
"""How long the guider may make no progress before you are told. A
calibration step or a correction comes every few seconds."""

_GUIDER_PROGRESS = frozenset({"Calibrating", "StartCalibration", "CalibrationComplete", "GuideStep"})
"""PHD2 events that show the guider getting on."""


# Ekos's own numbers (KStars 3.8.6).
_SCHEDULER_IDLE = (0, 5, 6)  # idle, aborted, loading


SCHEDULER_PAUSED = 3


SCHEDULER_SHUTDOWN = 4


CONNECTED = 2  # the devices


CAPTURE_PROGRESS = 1


CAPTURE_CAPTURING = 2


CAPTURE_PAUSE_PLANNED = 3


CAPTURE_PAUSED = 4


CAPTURE_SUSPENDED = 5  # waits for the guider, and goes on by itself


CAPTURE_DITHERING = 9


JOB_FAILED = (4, 5, 6)  # error, aborted, invalid


JOB_ENDED = (*JOB_FAILED, 7)  # and complete


MOUNT_MOVING = (1, 2)


FOCUS_COMPLETE = 1


FOCUS_BUSY = (4, 5, 6, 7)  # waiting, working, showing frames, changing filter


STAGE_CAPTURING = 13


STAGE_FOCUSING = 9


_FOCUS_REASONS = {1: "by hand", 4: "temperature", 9: "scheduler"}


_FOCUS_LOG_SECONDS = 30.0
"""How long the focus lines of the log are kept before they are read again."""


@dataclass(frozen=True)
class NightReading:
    """One reading of Ekos."""

    status: int
    jobs: list[dict[str, Any]]
    current: dict[str, Any] | None
    capture_status: int
    ready: bool = True
    """Whether KStars has its scheduler, made with the Ekos window."""
    focus_status: int = 0
    """What Ekos's focus tool does, in its own numbers."""

    @property
    def is_active(self) -> bool:
        """Whether the scheduler runs, or is paused."""
        return self.status not in _SCHEDULER_IDLE


def ask(path_interface: tuple[str, str], method: str, signature: str = "", *arguments: str) -> Call:
    """Build a call to one Ekos tool.

    Returns
    -------
    call : `Call`
        The call.
    """
    return Call(KSTARS, *path_interface, method, signature, arguments)


def read_property(path_interface: tuple[str, str], name: str) -> Call:
    """Build a read of one property.

    Returns
    -------
    call : `Call`
        A call of ``Properties.Get``, so that it too starts no program.
    """
    path, interface = path_interface
    return Call(KSTARS, path, "org.freedesktop.DBus.Properties", "Get", "ss", (interface, name))


def transport_for(context: ControlContext) -> DBusTransport | None:
    """Choose how to reach the computer that KStars runs on.

    Returns
    -------
    transport : `DBusTransport` or `None`
        `None` with the built-in test telescope, or with no way to reach it.
    """
    if context.night_session.transport is not None:
        return context.night_session.transport
    if context.is_simulated:
        return None
    driver = context.remote_transfer_driver
    return SshTransport(driver) if isinstance(driver, StellarMateInterface) else None


def is_open(transport: DBusTransport) -> bool:
    """Say whether KStars is open.

    Returns
    -------
    is_open : `bool`
        `False` when the computer answered that it is closed, or has no
        ``busctl``, so that KStars cannot be reached on it at all.

    Raises
    ------
    ExternalServiceError
        When it cannot be told, such as with a computer that does not answer.
    """
    reply = transport.run([
        Call(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "NameHasOwner",
            "s",
            (KSTARS,),
        )
    ])[0]
    if not (reply.ok or reply.missing_program):
        raise ExternalServiceError("The telescope computer did not say what runs on it.", report="status")
    return reply.value is True


def _is_missing(reply: Reply) -> bool:
    """Say whether a read failed because KStars has not made the thing yet.

    Returns
    -------
    is_missing : `bool`
        Whether D-Bus said that it is not there.
    """
    return not reply.ok and any(text in reply.error for text in _NOT_THERE)


def look(transport: DBusTransport) -> NightReading:
    """Read the scheduler and the capture tool.

    Returns
    -------
    night : `NightReading`
        What Ekos says. Before Ekos was ever opened, an idle night.

    Raises
    ------
    ExternalServiceError
        If Ekos is there but does not answer.
    """
    status, jobs, current, capture, focus = transport.run([
        read_property(SCHEDULER, "status"),
        read_property(SCHEDULER, "jsonJobs"),
        read_property(SCHEDULER, "currentJobJson"),
        read_property(CAPTURE, "status"),
        focus_status_call(),
    ])
    if any(map(_is_missing, (status, jobs, current))):
        return NightReading(0, [], None, 0, ready=False)
    # A read that fails for another reason must not look like an idle night.
    # The capture tool is made only when Ekos starts, which the scheduler does.
    if not (status.ok and jobs.ok and current.ok and (capture.ok or _is_missing(capture))):
        raise ExternalServiceError("The telescope's software did not answer.", report="status")
    return NightReading(
        status=int(status.value),
        jobs=json.loads(jobs.value or "[]"),
        current=json.loads(current.value) if current.value else None,
        capture_status=int(capture.value or 0),
        # Only shown, so a failed read is no reason to lose the night.
        focus_status=focus_status_of(focus),
    )


def focus_status_call() -> Call:
    """Build the read of what the focus tool does.

    Returns
    -------
    call : `Call`
        ``status`` of the main camera's train: a method, not a property.
    """
    return ask(FOCUS, "status", "s", FOCUS_TRAIN)


def focus_status_of(reply: Reply) -> int:
    """Read the number in the focus tool's answer.

    Returns
    -------
    status : `int`
        Ekos's focus state; 0 without an answer. D-Bus wraps it in a
        structure of one.
    """
    value = reply.value
    while isinstance(value, list) and value:
        value = value[0]
    return int(value) if isinstance(value, int | float) else 0


def sequence_of(job: dict[str, Any]) -> str:
    """Give the sequence file of a job.

    Returns
    -------
    path : `str`
        The path Ekos reports, or an empty string.
    """
    return str(job.get("sequence", ""))


def current_index(night: NightReading) -> int | None:
    """Find the job that Ekos works on in its list.

    Returns
    -------
    index : `int` or `None`
        The place, or `None` while it works on none.
    """
    if night.current is None:
        return None
    wanted = sequence_of(night.current)
    found = [
        index
        for index, job in enumerate(night.jobs)
        if sequence_of(job) == wanted and job.get("name") == night.current.get("name")
    ]
    # Of a job and its copy, the one that has not ended.
    going = [index for index in found if night.jobs[index].get("state") not in JOB_ENDED]
    return next(iter(going or found), None)


def _short_filter(name: str) -> str:
    """Give the one short name of a filter, whatever the wheel calls it.

    Returns
    -------
    name : `str`
        Such as ``"L"`` or ``"SPEC"``; `name` itself for a filter the library
        does not know.
    """
    try:
        return str(FrameRecord(path="", capture={"filter": name}).capture.filter.name)
    except ValueError:
        return name


def exposure_of(transport: DBusTransport) -> tuple[NightSessionExposure | None, float | None]:
    """Read the row of exposures being taken and the time left for the target.

    Returns
    -------
    exposure : `NightSessionExposure` or `None`
        The row.
    remaining_s : `float` or `None`
        Time left of the target's sequence.
    """
    active, left = transport.run([
        ask(CAPTURE, "getActiveJobID"),
        ask(CAPTURE, "getOverallRemainingTime"),
    ])
    remaining = None if left.value is None or left.value < 0 else float(left.value)
    if active.value is None or active.value < 0:
        return None, remaining
    index = str(active.value)
    name, taken, planned, length = transport.run([
        ask(CAPTURE, "getJobFilterName", "i", index),
        ask(CAPTURE, "getJobImageProgress", "i", index),
        ask(CAPTURE, "getJobImageCount", "i", index),
        ask(CAPTURE, "getJobExposureDuration", "i", index),
    ])
    if not (taken.ok and planned.ok and length.ok):
        return None, remaining
    return (
        NightSessionExposure(
            filter=_short_filter(str(name.value or "")),
            exposure_s=float(length.value),
            frames_taken=int(taken.value),
            frames_planned=int(planned.value),
        ),
        remaining,
    )


@dataclass(frozen=True)
class FocusRecord:
    """The last autofocus that worked, in the present run of KStars."""

    finished_at: datetime
    position: int | None
    temperature_c: float | None
    reason: str
    """``"by hand"``, ``"temperature"``, ``"scheduler"`` or ``""``."""


def _focus_lines(
    context: ControlContext, transport: DBusTransport | None
) -> tuple[FocusRecord | None, float | None]:
    """Read the last autofocus and the focuser temperature now.

    Returns
    -------
    record : `FocusRecord` or `None`
        The autofocus.
    temperature_c : `float` or `None`
        The temperature. Both are `None` when they cannot be read.
    """
    transport = transport or transport_for(context)
    if transport is None:
        return None, None
    memory = context.night_session
    now = time.monotonic()
    if memory.focus_log is None or now - memory.focus_log[0] >= _FOCUS_LOG_SECONDS:
        try:
            # A closed KStars leaves a log of a run that is over.
            text = transport.read_focus_log() if is_open(transport) else ""
        except (AstrometricsError, OSError) as error:
            logger.debug("The focus record could not be read: %s", error)
            text = ""
        memory.focus_log = (now, text)
    run, code, temperature = read_focus_lines(memory.focus_log[1])
    if run is None:
        return None, temperature
    record = FocusRecord(
        finished_at=datetime.fromtimestamp(run.timestamp, UTC),
        position=run.final_position,
        temperature_c=run.temperature_c,
        reason=_FOCUS_REASONS.get(code or 0, ""),
    )
    return record, temperature


def last_focus(context: ControlContext, transport: DBusTransport | None = None) -> FocusRecord | None:
    """Give the last autofocus that worked since KStars was started.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the transport.
    transport : `DBusTransport`, optional
        One already chosen.

    Returns
    -------
    record : `FocusRecord` or `None`
        `None` when there is none, or it cannot be read.
    """
    return _focus_lines(context, transport)[0]


def temperature_change_since_focus(context: ControlContext) -> float | None:
    """Say how far the focuser temperature moved since the last autofocus.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the transport.

    Returns
    -------
    change_c : `float` or `None`
        The temperature now minus the one then, in degrees Celsius. `None`
        when either is unknown.
    """
    record, temperature = _focus_lines(context, None)
    if record is None or record.temperature_c is None or temperature is None:
        return None
    return round(temperature - record.temperature_c, 2)


def focused_tonight(context: ControlContext, transport: DBusTransport) -> bool:
    """Say whether an autofocus has worked in this observing night.

    Parameters
    ----------
    context : `ControlContext`
        Holds what was read.
    transport : `DBusTransport`
        Reaches the telescope computer.

    Returns
    -------
    focused : `bool`
        `False` also when it cannot be read.
    """
    context.night_session.focus_log = None
    record = last_focus(context, transport)
    return record is not None and observing_night_id(record.finished_at.timestamp()) == tonight_id()


def open_guider(context: ControlContext) -> Any:
    """Open a connection to the PHD2 that guides.

    Returns
    -------
    session : `PHD2Session` or `None`
        `None` with the built-in test telescope, with another guider, or with
        no PHD2 to reach.
    """
    try:
        return reach_guider(context)
    except (AstrometricsError, OSError) as error:
        logger.debug("The guider could not be reached: %s", error)
        return None


def reach_guider(context: ControlContext) -> Any:
    """Open a connection to the PHD2 that guides, and say when it fails.

    Returns
    -------
    session : `PHD2Session` or `None`
        `None` with the built-in test telescope or with another guider.

    Notes
    -----
    Raises `OSError` if PHD2 does not take the connection, and
    `AstrometricsError` if the guider cannot be set up.
    """
    if context.night_session.open_guider is not None:
        return context.night_session.open_guider()
    if context.is_simulated:
        return None
    client = context.phd2_client()
    return None if client is None else client.open_session(timeout_seconds=3.0)


def close_watch(context: ControlContext) -> None:
    """Stop watching the guider."""
    watch, context.night_session.watch = context.night_session.watch, None
    if watch is not None:
        watch.close()


def guider_is_stuck(context: ControlContext) -> bool:
    """Say whether the guider has made no progress for some time.

    PHD2 sends no event when it loses the star during a calibration: it stays
    in the ``Calibrating`` state and the calibration steps stop. So the state
    is asked, and the steps are counted on one connection kept open for the
    night.

    Returns
    -------
    is_stuck : `bool`
        Whether it calibrates, or has lost its star, with no progress.
    """
    memory = context.night_session
    now = time.monotonic()
    if memory.watch is None or not memory.watch.is_open:
        memory.watch = open_guider(context)
        memory.watch_seen, memory.guider_progress_at = 0, now
    if memory.watch is None:
        return False
    try:
        app_state = str(memory.watch.call("get_app_state", timeout_seconds=3.0))
        events = memory.watch.events_since(memory.watch_seen)
        memory.watch_seen = memory.watch.event_count
    except (AstrometricsError, OSError) as error:
        logger.debug("The guider did not answer: %s", error)
        close_watch(context)
        return False
    moved = any(event.get("Event") in _GUIDER_PROGRESS for event in events)
    if moved or app_state not in ("Calibrating", "LostLock"):
        memory.guider_progress_at = now
    return now - memory.guider_progress_at >= _GUIDER_PATIENCE_SECONDS


def planned_exposure(
    context: ControlContext, transport: DBusTransport, job: dict[str, Any]
) -> tuple[NightSessionExposure | None, float | None]:
    """Work out the target's frames from its plan and Ekos's count of them.

    Used while Ekos is not taking pictures, when its capture tool does not
    hold this target.

    Returns
    -------
    exposure : `NightSessionExposure` or `None`
        The first row with frames missing, or the last row.
    remaining_s : `float` or `None`
        The exposures and waits still to take, without downloads.
    """
    path = unquote(sequence_of(job).removeprefix("file://"))
    if plan_files.target_id_of(path) is None:
        return None, None
    rows = context.night_session.sequences.get(path)
    if rows is None:
        try:
            rows = plan_files.read_sequence(transport.read_file(path))
        except (AstrometricsError, OSError, ValueError, KeyError) as error:
            logger.debug("The exposures of the night could not be read: %s", error)
            return None, None
        context.night_session.sequences[path] = rows
    left_over = int(job.get("completedCount", 0))
    shown = None
    remaining = 0.0
    for row in rows:
        taken = min(left_over, row.count)
        left_over -= taken
        remaining += (row.count - taken) * (row.exposure_s + row.delay_s)
        if shown is None and (taken < row.count or row is rows[-1]):
            shown = NightSessionExposure(
                filter=_short_filter(row.filter_name or ""),
                exposure_s=row.exposure_s,
                frames_taken=taken,
                frames_planned=row.count,
            )
    return shown, remaining


def tonight_id() -> str:
    """Give the observing night it is now.

    Returns
    -------
    night : `str`
        The night, ``YYYY-MM-DD``.
    """
    return observing_night_id(datetime.now(UTC).timestamp())


def state_of(context: ControlContext, state: str, **values: Any) -> NightSessionState:
    """Build the state, and keep the time it began.

    Returns
    -------
    result : `NightSessionState`
        The state.
    """
    memory = context.night_session
    # A mount that did not park matters more than anything else said here.
    closing = memory.closing_failure if state in ("idle", "done") else None
    # A night that runs has the mount again: an earlier park does not count.
    failure = context.park_watch.failure(context) if state in ("idle", "done") else None
    values["message"] = failure or values.get("message") or closing
    if state != memory.state:
        memory.state = state
        memory.since = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    memory.progress.observe(state, values.get("target_id"), values.get("step"), time.monotonic())
    return NightSessionState(state=state, since=memory.since, **values)
