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
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

from astrometricslib import FrameRecord
from astrometricslib.arguments import observing_night_id
from astrometricslib.exceptions import AstrometricsError, ExternalServiceError
from wayfindinglib.data_access import plan_store
from wayfindinglib.drivers.ekos import dark_files, plan_files
from wayfindinglib.drivers.ekos.analyze_log_parser import read_focus_lines
from wayfindinglib.drivers.ekos.dbus_client import Call, DBusTransport, Reply, SshTransport
from wayfindinglib.drivers.stellarmate_interface import StellarMateInterface
from wayfindinglib.models.policy.delegation import ObservatoryCapability
from wayfindinglib.models.session.night_session import NightSessionExposure, NightSessionState
from wayfindinglib.observation.execution import (
    ekos_dither,
    ekos_flip,
    ekos_shutter,
    night_closing,
    night_darks,
)
from wayfindinglib.shared.remaining_time import TelescopeNight

if TYPE_CHECKING:
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = [
    "ALIGN",
    "CAPTURE",
    "CAPTURE_DITHERING",
    "CAPTURE_PAUSED",
    "CAPTURE_PAUSE_PLANNED",
    "EKOS",
    "FOCUS",
    "FOCUS_BUSY",
    "FOCUS_COMPLETE",
    "FOCUS_TRAIN",
    "GUIDE",
    "JOB_ENDED",
    "MOUNT",
    "MOUNT_MOVING",
    "SCHEDULER",
    "SCHEDULER_PAUSED",
    "STAGE_CAPTURING",
    "FocusRecord",
    "NightReading",
    "ask",
    "close_watch",
    "current_index",
    "darks_are_running",
    "darks_of",
    "finish_darks_here",
    "focus_status_call",
    "focus_status_of",
    "focused_tonight",
    "forget_counts",
    "is_open",
    "keep_counts",
    "last_focus",
    "look",
    "mark_focus_pause",
    "mark_left_out",
    "open_guider",
    "read_property",
    "read_state",
    "sequence_of",
    "temperature_change_since_focus",
    "transport_for",
]

logger = logging.getLogger(__name__)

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
_SCHEDULER_SHUTDOWN = 4
_CONNECTED = 2  # the devices
_DARK_PATIENCE_SECONDS = 90.0
"""Time for the first dark on top of its exposure: to cool, and to save."""
CAPTURE_PAUSE_PLANNED = 3
CAPTURE_PAUSED = 4
CAPTURE_DITHERING = 9
_JOB_FAILED = (4, 5, 6)  # error, aborted, invalid
JOB_ENDED = (*_JOB_FAILED, 7)  # and complete
MOUNT_MOVING = (1, 2)
FOCUS_COMPLETE = 1
FOCUS_BUSY = (4, 5, 6, 7)  # waiting, working, showing frames, changing filter
STAGE_CAPTURING = 13
_STAGE_FOCUSING = 9
_FOCUS_REASONS = {1: "by hand", 4: "temperature", 9: "scheduler"}
_FOCUS_PAUSE_FILE = "refocus-pause"
"""The file in a send's folder that marks a pause made for a refocus."""
_FOCUS_PAUSED = "paused"
_FOCUS_LOG_SECONDS = 30.0
"""How long the focus lines of the log are kept before they are read again."""
_STEPS = {
    0: "waiting",
    **dict.fromkeys((1, 2, 7, 8), "moving"),
    **dict.fromkeys((3, 4, 9, 10), "focusing"),
    **dict.fromkeys((5, 6), "aligning"),
    **dict.fromkeys((11, 12), "guiding"),
    13: "imaging",
    14: "waiting",
}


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
    for index, job in enumerate(night.jobs):
        if sequence_of(job) == wanted and job.get("name") == night.current.get("name"):
            return index
    return None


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


def _exposure(transport: DBusTransport) -> tuple[NightSessionExposure | None, float | None]:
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
    return record is not None and observing_night_id(record.finished_at.timestamp()) == _tonight()


def open_guider(context: ControlContext) -> Any:
    """Open a connection to the PHD2 that guides.

    Returns
    -------
    session : `PHD2Session` or `None`
        `None` with the built-in test telescope, with another guider, or with
        no PHD2 to reach.
    """
    try:
        if context.night_session.open_guider is not None:
            return context.night_session.open_guider()
        if context.is_simulated:
            return None
        client = context.phd2_client()
        return None if client is None else client.open_session(timeout_seconds=3.0)
    except (AstrometricsError, OSError) as error:
        logger.debug("The guider could not be reached: %s", error)
        return None


def close_watch(context: ControlContext) -> None:
    """Stop watching the guider."""
    watch, context.night_session.watch = context.night_session.watch, None
    if watch is not None:
        watch.close()


def _guider_is_stuck(context: ControlContext) -> bool:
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


def _planned_exposure(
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


_WHY_LEFT_OUT = {
    **dict.fromkeys((3, 4, 9, 10), "could not be focused"),
    **dict.fromkeys((5, 6, 7, 8), "could not be aligned"),
    **dict.fromkeys((11, 12), "could not be guided"),
}
"""What went wrong, by the last stage of a job that Ekos gave up. The other
stages say nothing about the cause."""


def _night_of_send(send_id: str) -> str | None:
    """Give the observing night a send was made in.

    Returns
    -------
    night : `str` or `None`
        The night, ``YYYY-MM-DD``.
    """
    try:
        sent = datetime.strptime(send_id.split("_")[0], "%Y%m%dT%H%M%S").replace(tzinfo=UTC)
    except ValueError:
        return None
    return observing_night_id(sent.timestamp())


def _remember(context: ControlContext, night: NightReading) -> None:
    """Keep what the telescope reports of each target, for the plan's counts.

    A job that a skip took out keeps what was last seen of it. Ekos sets the
    stage of a job back to idle when it gives it up, so the stage is noted
    while the job works.
    """
    memory = context.night_session
    if memory.ending:
        return
    if night.current is not None:
        stage = night.current.get("stage", 0)
        # A focus during the pictures leaves the job's stage at capturing.
        if stage == STAGE_CAPTURING and night.focus_status in FOCUS_BUSY:
            stage = _STAGE_FOCUSING
        if stage in _WHY_LEFT_OUT or stage == STAGE_CAPTURING:
            memory.stages[sequence_of(night.current)] = stage
    ours = [job for job in night.jobs if plan_files.target_id_of(sequence_of(job))]
    send_id = plan_files.send_of(sequence_of(ours[0])) if ours else memory.send_id
    date = _night_of_send(send_id)
    if date is None:
        return
    old = memory.reading if send_id == memory.send_id else None
    if send_id != memory.send_id:
        memory.job_counts = {}
    memory.send_id = send_id
    left_out = dict(old.left_out) if old else {}
    failed: dict[str, str] = {}
    going: set[str] = set()
    sent = _sent(context, sequence_of(ours[0]) if ours else "")
    for job in ours:
        target_id = str(plan_files.target_id_of(sequence_of(job)))
        # A target can have several jobs, one for each run of its rows.
        _, asked, taken = memory.job_counts.get(sequence_of(job), (target_id, 0, 0))
        done = int(job.get("completedCount", 0))
        if night.current is not None and sequence_of(night.current) == sequence_of(job):
            # The job being taken may be a frame ahead of the list.
            done = max(done, int(night.current.get("completedCount", 0)))
        memory.job_counts[sequence_of(job)] = (
            target_id,
            max(asked, int(job.get("sequenceCount", 0))),
            max(taken, done),
        )
        if job.get("state") in _JOB_FAILED:
            if _is_broken_off(context, night, sent, sequence_of(job)):
                continue
            why = _WHY_LEFT_OUT.get(memory.stages.get(sequence_of(job), 0), "could not be photographed")
            failed.setdefault(target_id, why)
        else:
            going.add(target_id)
    for target_id in going:
        # Ekos took it up again, as after a start by hand.
        left_out.pop(target_id, None)
    for target_id, why in failed.items():
        left_out.setdefault(target_id, why)
    left_out.update(memory.dropped)
    frames: dict[str, tuple[int, int]] = {}
    for target_id, asked, taken in memory.job_counts.values():
        total_asked, total_taken = frames.get(target_id, (0, 0))
        frames[target_id] = (total_asked + asked, total_taken + taken)
    current, current_ids = None, None
    if night.current is not None:
        current = plan_files.target_id_of(sequence_of(night.current))
    wrong = frozenset(memory.filter_problems)
    counts, sent_ids = None, None
    if sent:
        shares = _observation_counts(memory.job_counts, sent, wrong)
        counts = {key: {place: have for place, (_, have) in rows.items()} for key, rows in shares.items()}
        sent_ids = frozenset(item[0] for holds in sent.values() for item in holds)
        if night.current is not None:
            name = PurePosixPath(sequence_of(night.current)).name
            current_ids = frozenset(item[0] for item in sent.get(name, []))
        _store_counts(context, date, send_id, shares)
    if not night.is_active:
        frames, current, counts, current_ids = {}, None, {} if sent else None, None
    memory.reading = TelescopeNight(
        date,
        frames,
        current,
        left_out,
        wrong,
        counts=counts,
        send_id=send_id,
        sent_ids=sent_ids,
        sent_targets=frozenset(target_id for target_id, _, _ in memory.job_counts.values()),
        current_ids=current_ids,
    )


def _is_broken_off(
    context: ControlContext, night: NightReading, sent: dict[str, list], sequence: str
) -> bool:
    """Say whether an aborted job only made way for one with a set start.

    The telescope reports such a job as aborted, the same as one that failed.
    It was taking pictures, so nothing was wrong with it, and the job that
    took over is one that was told when to start.

    Parameters
    ----------
    context : `ControlContext`
        The shared observatory state.
    night : `NightReading`
        What the telescope reports.
    sent : `dict`
        Which observations each job of the send holds.
    sequence : `str`
        The aborted job's sequence.

    Returns
    -------
    broken_off : `bool`
        `True` also on later looks, once it has been seen.
    """
    memory = context.night_session
    if sequence in memory.broken_off:
        return True
    if night.current is None or sequence_of(night.current) == sequence:
        return False
    if memory.stages.get(sequence) != STAGE_CAPTURING:
        return False
    held = sent.get(PurePosixPath(sequence_of(night.current)).name, [])
    if not held:
        return False
    stored = context.butler.read_plan().observations
    if not any(item[0] in stored and stored[item[0]].plan.timing == "START_AT" for item in held):
        return False
    memory.broken_off.add(sequence)
    return True


def _sent(context: ControlContext, sequence: str) -> dict[str, list]:
    """Read which observations each job of a send holds.

    Parameters
    ----------
    context : `ControlContext`
        Keeps what was read.
    sequence : `str`
        A sequence file of the send, as Ekos reports it.

    Returns
    -------
    sent : `dict` [`str`, `list`]
        By sequence file name; empty when it cannot be read.
    """
    if not sequence:
        return {}
    send_id = plan_files.send_of(sequence)
    memory = context.night_session
    transport = memory.transport or transport_for(context)
    if send_id not in memory.sent and transport is not None:
        folder = PurePosixPath(unquote(sequence.removeprefix("file://"))).parent
        try:
            memory.sent[send_id] = json.loads(transport.read_file(str(folder / plan_files.SENT_NAME)))
        except (AstrometricsError, OSError, ValueError, KeyError) as error:
            logger.debug("The list of observations sent could not be read: %s", error)
    return memory.sent.get(send_id, {})


def _observation_counts(
    jobs: dict[str, tuple[str, int, int]], sent: dict[str, list], wrong: frozenset[str]
) -> dict[str, dict[int, tuple[int, int]]]:
    """Share what each job has taken among the rows of its observations.

    Parameters
    ----------
    jobs : `dict`
        By sequence file, the target, frames asked and frames taken.
    sent : `dict` [`str`, `list`]
        By sequence file name, the observations: id and rows (place, frames in
        all, frames the job takes).
    wrong : `frozenset` [`str`]
        Targets whose pictures came in the wrong filter.

    Returns
    -------
    counts : `dict` [`str`, `dict`]
        By observation id and row, the frames the row asks for and those it
        has: the ones from before the send and those taken since. Ekos takes
        the rows in the order they were sent, so the count fills them in turn.
    """
    counts: dict[str, dict[int, tuple[int, int]]] = {}
    for sequence, (target_id, _asked, taken) in jobs.items():
        if target_id in wrong:
            continue
        left = taken
        for key, rows in sent.get(PurePosixPath(sequence).name, []):
            for place, total, asked in rows:
                since = min(left, asked)
                left -= since
                counts.setdefault(key, {})[place] = (total, total - asked + since)
    return counts


def _store_counts(
    context: ControlContext, night: str, send_id: str, counts: dict[str, dict[int, tuple[int, int]]]
) -> None:
    """Keep what the telescope has taken with the observations of its send.

    A picture then counts from the moment it exists: before its download,
    after a stop and after a restart of the app. A count goes down only when
    the download is complete and the library counts alone
    (`remote_sync`). An observation that was not in the send is not touched.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the storage.
    night : `str`
        The night of the send.
    send_id : `str`
        The send.
    counts : `dict`
        By observation id and row, the frames asked for and had.
    """
    plan_store.keep_counts(context.butler, night, send_id, counts)


def keep_counts(context: ControlContext, night: NightReading) -> None:
    """Keep what the telescope reports, before its jobs are removed.

    Parameters
    ----------
    context : `ControlContext`
        Holds the reading.
    night : `NightReading`
        What Ekos says now.
    """
    _remember(context, night)


def mark_left_out(context: ControlContext, target_id: str, why: str) -> None:
    """Note that this app left a target out of the telescope's night.

    Parameters
    ----------
    context : `ControlContext`
        Holds the last reading.
    target_id : `str`
        The target.
    why : `str`
        The end of a sentence, such as ``"was skipped"``.
    """
    memory = context.night_session
    memory.dropped[target_id] = why
    reading = memory.reading
    if reading is None:
        reading = TelescopeNight(observing_night_id(datetime.now(UTC).timestamp()))
    memory.reading = replace(reading, left_out={**reading.left_out, target_id: why})


def forget_counts(context: ControlContext) -> None:
    """Go back to the library's counts, keeping what was left out."""
    reading = context.night_session.reading
    if reading is not None:
        context.night_session.reading = TelescopeNight(reading.night, left_out=reading.left_out)


def _tonight() -> str:
    """Give the observing night it is now.

    Returns
    -------
    night : `str`
        The night, ``YYYY-MM-DD``.
    """
    return observing_night_id(datetime.now(UTC).timestamp())


def _remembered_done(context: ControlContext) -> NightSessionState | None:
    """Give the finished night seen earlier, until the next night.

    Returns
    -------
    state : `NightSessionState` or `None`
        The ``done`` state, or `None`.
    """
    if context.night_session.done != _tonight():
        return None
    return _state(context, "done")


def _state(context: ControlContext, state: str, **values: Any) -> NightSessionState:
    """Build the state, and keep the time it began.

    Returns
    -------
    result : `NightSessionState`
        The state.
    """
    memory = context.night_session
    # A mount that did not park matters more than anything else said here.
    closing = memory.closing_failure if state in ("idle", "done") else None
    values["message"] = context.park_watch.failure(context) or values.get("message") or closing
    if state != memory.state:
        memory.state = state
        memory.since = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    memory.progress.observe(state, values.get("target_id"), values.get("step"), time.monotonic())
    return NightSessionState(state=state, since=memory.since, **values)


def _is_held(context: ControlContext, transport: DBusTransport, job: dict[str, Any], exposure: Any) -> bool:
    """Say whether a job's first picture is held on the telescope computer.

    Its script keeps a file with the time while it waits
    (`~wayfindinglib.drivers.ekos.plan_files`). The file is read only before
    the first picture. Pictures taken before the time mean that the script
    did not run, which is written to the log once.

    Returns
    -------
    held : `bool`
        Whether the script waits now.
    """
    sequence = sequence_of(job)
    if plan_files.target_id_of(sequence) is None:
        return False
    path = PurePosixPath(unquote(sequence.removeprefix("file://")))
    order = path.name.split("-", 1)[0]
    if exposure is not None and exposure.frames_taken:
        if sequence not in context.night_session.wait_checked:
            context.night_session.wait_checked.add(sequence)
            _warn_when_early(transport, str(path.parent / f"{order}-wait.sh"), str(job.get("name")))
        return False
    try:
        until = int(transport.read_file(str(path.parent / f"{order}{plan_files.WAITING_SUFFIX}")))
    except AstrometricsError, OSError, ValueError:
        return False
    if until <= time.time():
        return False
    return datetime.fromtimestamp(until, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _warn_when_early(transport: DBusTransport, script: str, name: str) -> None:
    """Note in the log that pictures began before the time asked for.

    Parameters
    ----------
    transport : `DBusTransport`
        Reaches the telescope computer.
    script : `str`
        The job's wait script; a job without one has no time to keep.
    name : `str`
        The job's target.
    """
    try:
        asked = transport.read_file(script).partition("until ")[2].partition(".\n")[0]
        until = datetime.fromisoformat(asked)
    except AstrometricsError, OSError, ValueError:
        return
    if datetime.now(UTC) < until:
        logger.warning(
            "The pictures of %s began before %s: the telescope computer did not run the wait script.",
            name,
            asked,
        )


def _focus_pause_path(night: NightReading) -> str | None:
    """Give the file that marks a refocus pause of the running send.

    Returns
    -------
    path : `str` or `None`
        `None` for a night that this app did not send.
    """
    job = night.current or (night.jobs[0] if night.jobs else {})
    path = unquote(sequence_of(job).removeprefix("file://"))
    if plan_files.target_id_of(path) is None:
        return None
    return str(PurePosixPath(path).parent / _FOCUS_PAUSE_FILE)


def mark_focus_pause(transport: DBusTransport, night: NightReading, *, paused: bool) -> None:
    """Note on the telescope computer whether a pause is for a refocus.

    Parameters
    ----------
    transport : `DBusTransport`
        Reaches the telescope computer.
    night : `NightReading`
        The running night. One that this app did not send is not marked.
    paused : `bool`
        `False` once the pause is over, or is yours.
    """
    path = _focus_pause_path(night)
    if path is None:
        return
    try:
        transport.write_files({path: _FOCUS_PAUSED if paused else "done"})
    except (AstrometricsError, OSError) as error:
        logger.debug("The refocus pause could not be noted: %s", error)


def _resume_focus_pause(
    context: ControlContext, transport: DBusTransport, night: NightReading
) -> NightReading:
    """Go on after a refocus pause that was left behind.

    Returns
    -------
    night : `NightReading`
        A new reading when the night was resumed, else the given one.
    """
    path = _focus_pause_path(night)
    if (
        path is None
        or night.capture_status != CAPTURE_PAUSED
        or night.focus_status in FOCUS_BUSY
        or context.night_session.focus_lock.locked()
        or not context.delegation_policy().is_authoritative(ObservatoryCapability.CAPTURE_ORCHESTRATION)
    ):
        return night
    try:
        if transport.read_file(path).strip() != _FOCUS_PAUSED:
            return night
    except AstrometricsError, OSError:
        return night
    if not transport.run([ask(CAPTURE, "toggleSequence")])[0].ok:
        return night
    logger.info("The night was resumed after a refocus that was cut off.")
    mark_focus_pause(transport, night, paused=False)
    return look(transport)


def read_state(context: ControlContext) -> NightSessionState:
    """Say what the night that the telescope runs does now.

    It never raises for a computer that is offline. It commands nothing, but
    to resume a refocus pause that was left behind.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the configuration and the transport.

    Returns
    -------
    state : `NightSessionState`
        ``idle`` also with no program open to run a night.
    """
    if context.night_session.connecting:
        # A status, not offline: the devices are being connected.
        return _state(context, "running", step="waiting")
    if context.night_session.darks_starting:
        # Ekos is being connected and the mount parked: a status, not offline.
        return _state(context, "running", step="waiting", target_name=night_darks.DARKS)
    transport = transport_for(context)
    if transport is None:
        return _state(context, "idle")
    try:
        if not is_open(transport):
            forget_counts(context)
            missed = _end_unattended(context, transport, ekos_is_gone=True)
            closed = "The telescope's software closed during the night. Check the telescope."
            if context.night_session.active or missed:
                name = night_darks.DARKS if missed else None
                message = closed if context.night_session.active else None
                return _state(context, "idle", target_name=name, message=message)
            return _remembered_done(context) or _state(context, "idle")
        ekos_flip.note_flip_option(context, transport)
        night = look(transport)
        context.night_session.active = night.is_active
        _remember(context, night)
        if night.is_active:
            context.night_session.unattended_since = None
        else:
            close_watch(context)
            ekos_dither.restore_left(context, transport)
        if not night.ready:
            if _end_unattended(context, transport, ekos_is_gone=True):
                return _state(context, "idle", target_name=night_darks.DARKS)
            return _remembered_done(context) or _state(context, "idle")
        return _describe(context, transport, _resume_focus_pause(context, transport, night))
    except (AstrometricsError, OSError, ValueError, TypeError, KeyError) as error:
        logger.debug("The night could not be read: %s", error)
        return _state(context, "offline")


def darks_of(
    context: ControlContext, transport: DBusTransport, night: NightReading
) -> night_darks.HeldDarks | None:
    """Say whether the darks of this night wait to be taken, or are taken.

    A closing that is not the night's end, such as Ekos waiting hours for a
    later target, is let go on.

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
    ended = bool(night.jobs) and all(job.get("state") in JOB_ENDED for job in night.jobs)
    if not (ended or night.current is None):
        return None
    held = night_darks.held_darks(context, transport)
    if held is None:
        return None
    if held.here:
        status = transport.run([read_property(EKOS, "indiStatus")])[0]
        is_attended = not status.ok or status.value == _CONNECTED
    else:
        # The script's mark is left over when KStars was closed during it.
        is_attended = night.is_active
    if not is_attended:
        return None
    jobs_send = plan_files.send_of(sequence_of(night.jobs[0])) if night.jobs else ""
    if jobs_send == held.send_id and not ended:
        folder = PurePosixPath(night_darks.darks_folder(context))
        transport.write_files({str(folder / dark_files.GO_ON_NAME): held.send_id})
        return None
    context.night_session.darks_send = held.send_id
    context.night_session.active = True
    return held


def finish_darks_here(
    context: ControlContext, transport: DBusTransport, mark: str = night_darks.TAKEN_MARK
) -> None:
    """End a night that the app held for darks itself: disconnect the devices.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the folder of the dark files.
    transport : `DBusTransport`
        Reaches the telescope computer.
    mark : `str`, optional
        How the wait ended: taken, or given up.
    """
    night_darks.close_marker(transport, night_darks.darks_folder(context), mark)
    transport.run([ask(EKOS, "stop")])
    context.night_session.active = False


def _end_unattended(context: ControlContext, transport: DBusTransport, *, ekos_is_gone: bool = False) -> bool:
    """End the wait for darks that nobody waits for any more.

    The script that waits can fail, and Ekos or KStars can close during it.
    The mark on the telescope computer then tells this and every later app.

    Returns
    -------
    is_missed : `bool`
        Whether darks of this night were not taken.
    """
    if night_darks.outcome(context, transport, ekos_is_gone=ekos_is_gone) != "missed":
        return False
    folder = night_darks.darks_folder(context)
    may_write = context.delegation_policy().is_authoritative(ObservatoryCapability.CAPTURE_ORCHESTRATION)
    if may_write and night_darks.is_waiting(transport, folder):
        logger.info("Nobody waits for the darks any more, so they count as not taken.")
        night_darks.close_marker(transport, folder, night_darks.SKIPPED_MARK)
    return True


def darks_are_running(transport: DBusTransport) -> bool:
    """Say whether the capture tool is working through its queue.

    Returns
    -------
    is_running : `bool`
        Whether it says ``Running``.
    """
    return transport.run([ask(CAPTURE, "getSequenceQueueStatus")])[0].value == "Running"


def _describe_darks(
    context: ControlContext, transport: DBusTransport, night: NightReading, held: night_darks.HeldDarks
) -> NightSessionState:
    """Say how the darks stand, and stop them if the telescope is open.

    Returns
    -------
    state : `NightSessionState`
        ``paused`` while they wait for you, else ``running``.
    """
    memory = context.night_session
    status = transport.run([ask(CAPTURE, "getSequenceQueueStatus")])[0].value
    if held.here and status == "Complete":
        finish_darks_here(context, transport)
        return _state(context, "done")
    if status == "Complete" and night_darks.are_saved(transport, held):
        # The script ends by itself, and the other closing tasks follow.
        return _state(context, "stopping", step="parking")
    running = night.capture_status != CAPTURE_PAUSED and status == "Running"
    if running and not memory.darks_judged and not _set_aside_bright_dark(context, transport, held):
        running = False
    if not running:
        message = memory.darks_message or night_darks.COVER
        return _state(context, "paused", step="waiting", target_name=night_darks.DARKS, message=message)
    exposure, remaining = _exposure(transport)
    message = None
    if exposure is not None:
        exposure = exposure.model_copy(update={"filter": "Dark"})
        if exposure.frames_taken == 0 and memory.darks_started_at is not None:
            waited = time.monotonic() - memory.darks_started_at
            if waited > (exposure.exposure_s or 0.0) + _DARK_PATIENCE_SECONDS:
                message = night_darks.STUCK
    return _state(
        context,
        "pausing" if night.capture_status == CAPTURE_PAUSE_PLANNED else "running",
        step="imaging",
        target_name=night_darks.DARKS,
        exposure=exposure,
        remaining_s=remaining,
        message=message,
    )


def _set_aside_bright_dark(
    context: ControlContext, transport: DBusTransport, held: night_darks.HeldDarks
) -> bool:
    """Judge the first dark of a start. A bright one stops the darks.

    The bright picture is moved out of the ``Dark`` folder, so that no
    download files it as a dark. Nothing is deleted.

    Returns
    -------
    may_go_on : `bool`
        `False` when the darks were stopped.
    """
    dark = night_darks.newest_dark(context, transport, held.send_id)
    if dark is None:
        return True
    path, exposure_s, level = dark
    memory = context.night_session
    row = next((item for item in held.rows if abs(item.exposure_s - exposure_s) < 0.5), None)
    expected = None if row is None else night_darks.expected_level(context, row)
    memory.darks_judged = True
    if not night_darks.is_too_bright(level, expected):
        return True
    if not context.delegation_policy().is_authoritative(ObservatoryCapability.CAPTURE_ORCHESTRATION):
        return True
    logger.warning(
        "The dark %s has a level of %.0f ADU; a dark has at most %.0f.", path, level, sum(expected or ())
    )
    transport.run([ask(CAPTURE, "abort", "s", "")])
    memory.darks_rejected.add(path)
    memory.darks_message = night_darks.NOT_COVERED
    rejected = PurePosixPath(night_darks.darks_folder(context)) / "not-dark" / PurePosixPath(path).name
    transport.move_file(path, str(rejected))
    return False


def _describe(context: ControlContext, transport: DBusTransport, night: NightReading) -> NightSessionState:
    """Turn a reading of Ekos into the state.

    Returns
    -------
    state : `NightSessionState`
        The state.
    """
    held = darks_of(context, transport, night)
    if held is not None:
        return _describe_darks(context, transport, night, held)
    if not night.is_active:
        is_missed = _end_unattended(context, transport)
        # The schedule that gives it back takes the place of the jobs, so
        # those of anybody else are left alone.
        if all(plan_files.target_id_of(sequence_of(job)) for job in night.jobs):
            night_closing.give_back_shutdown(context, transport)
        ekos_shutter.put_back(context, transport)
        memory = context.night_session
        send_id = plan_files.send_of(sequence_of(night.jobs[0])) if night.jobs else ""
        if send_id and memory.closing_checked != send_id:
            memory.closing_checked = send_id
            memory.closing_failure = night_closing.why_closing_failed(transport)
        if night_darks.outcome(context, transport) == "taken":
            return _state(context, "done")
        if is_missed:
            # The darks, with nothing going on, were not taken.
            return _state(context, "idle", target_name=night_darks.DARKS)
    ended = bool(night.jobs) and all(job.get("state") in JOB_ENDED for job in night.jobs)
    if not night.is_active:
        sent = _night_of_send(plan_files.send_of(sequence_of(night.jobs[0]))) if night.jobs else None
        # Ekos keeps the jobs, so this is known after a restart of the app.
        # A night whose darks you took the next day is still that night.
        held_it = bool(night.jobs) and plan_files.send_of(sequence_of(night.jobs[0])) == (
            context.night_session.darks_send
        )
        if ended and ((sent or _tonight()) == _tonight() or held_it):
            context.night_session.done = _tonight()
            return _remembered_done(context) or _state(context, "done")
        context.night_session.done = None
        return _state(context, "idle", message=context.night_session.focus_message)
    if night.status == _SCHEDULER_SHUTDOWN:
        state = "stopping"
    elif night.capture_status == CAPTURE_PAUSE_PLANNED:
        state = "pausing"
    elif night.capture_status == CAPTURE_PAUSED or night.status == SCHEDULER_PAUSED:
        state = "paused"
    else:
        state = "running"
    values: dict[str, Any] = {"step": "waiting"}
    index = current_index(night)
    if night.current is not None:
        values["target_name"] = night.current.get("name")
        values["target_id"] = plan_files.target_id_of(sequence_of(night.current))
        values["step"] = _STEPS.get(night.current.get("stage", 0), "waiting")
    # Later targets first; then an earlier one that had to wait.
    others = night.jobs if index is None else night.jobs[index + 1 :] + night.jobs[:index]
    values["next_target_name"] = next(
        (job.get("name") for job in others if job.get("state") not in JOB_ENDED), None
    )
    memory = context.night_session
    if night.focus_status in FOCUS_BUSY:
        values["step"] = "focusing"
        memory.focus_retried = True
    elif night.focus_status == FOCUS_COMPLETE and memory.focus_retried:
        # A later focus worked, so the sentence about a failed one is over.
        memory.focus_message, memory.focus_retried = None, False
    if memory.focus_holds_pause and state in ("pausing", "paused"):
        # This pause is only for the focus, so to you the night goes on.
        if state == "paused":
            values["step"] = "focusing"
        state = "running"
    values["message"] = memory.focus_message
    if night.current is None and ended:
        values["step"] = "parking"
    if values["step"] == "imaging":
        values["exposure"], values["remaining_s"] = _exposure(transport)
    if night.current is not None and values.get("exposure") is None:
        values["exposure"], values["remaining_s"] = _planned_exposure(context, transport, night.current)
    if values["step"] == "imaging" and night.current is not None:
        if _is_held(context, transport, night.current, values.get("exposure")):
            values["step"] = "waiting"
    # The move between two pictures, with its settling.
    if values["step"] == "imaging" and night.capture_status == CAPTURE_DITHERING:
        values["step"] = "dithering"
    if state == "stopping":
        values["step"] = "parking" if ended else None
    elif _guider_is_stuck(context):
        values["message"] = "The guide star is lost. Check the guider."
    return _state(context, state, **values)
