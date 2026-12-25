"""Purpose: Read the night that the telescope runs by itself.

Description: Ekos, the scheduler of KStars on the telescope's computer, can
take a whole night alone. This module reads it over D-Bus and says what it
does now. It commands nothing. Everything comes from Ekos, so a restart of
this app loses nothing. The commands are in
`tasks.execution_tasks.ekos_session`.
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

from astrometricslib import FrameRecord
from astrometricslib.arguments import observing_night_id
from astrometricslib.drivers import is_loopback_host
from astrometricslib.exceptions import AstrometricsError, ExternalServiceError
from wayfindinglib.analytics.remaining_time import TelescopeNight
from wayfindinglib.drivers.ekos import plan_files
from wayfindinglib.drivers.ekos.dbus_client import Call, DBusTransport, LocalTransport, Reply, SshTransport
from wayfindinglib.drivers.stellarmate_interface import StellarMateInterface
from wayfindinglib.models.session.night_session import NightSessionExposure, NightSessionState

if TYPE_CHECKING:
    from wayfindinglib.api.observatory.context import ControlContext

__all__ = [
    "ALIGN",
    "CAPTURE",
    "CAPTURE_PAUSED",
    "CAPTURE_PAUSE_PLANNED",
    "GUIDE",
    "JOB_ENDED",
    "MOUNT",
    "MOUNT_MOVING",
    "SCHEDULER",
    "SCHEDULER_PAUSED",
    "NightReading",
    "ask",
    "close_watch",
    "current_index",
    "forget_counts",
    "is_open",
    "look",
    "mark_left_out",
    "open_guider",
    "read_property",
    "read_state",
    "sequence_of",
    "transport_for",
]

logger = logging.getLogger(__name__)

KSTARS = "org.kde.kstars"
SCHEDULER = ("/KStars/Ekos/Scheduler", "org.kde.kstars.Ekos.Scheduler")
CAPTURE = ("/KStars/Ekos/Capture", "org.kde.kstars.Ekos.Capture")
GUIDE = ("/KStars/Ekos/Guide", "org.kde.kstars.Ekos.Guide")
ALIGN = ("/KStars/Ekos/Align", "org.kde.kstars.Ekos.Align")
MOUNT = ("/KStars/Ekos/Mount", "org.kde.kstars.Ekos.Mount")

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
CAPTURE_PAUSE_PLANNED = 3
CAPTURE_PAUSED = 4
_JOB_FAILED = (4, 5, 6)  # error, aborted, invalid
JOB_ENDED = (*_JOB_FAILED, 7)  # and complete
MOUNT_MOVING = (1, 2)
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
    if is_loopback_host(context.config.get_telescope_hostname()):
        address = os.environ.get("DBUS_SESSION_BUS_ADDRESS")
        return LocalTransport(address) if address else None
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
    status, jobs, current, capture = transport.run([
        read_property(SCHEDULER, "status"),
        read_property(SCHEDULER, "jsonJobs"),
        read_property(SCHEDULER, "currentJobJson"),
        read_property(CAPTURE, "status"),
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
    )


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
        if stage in _WHY_LEFT_OUT or stage == 13:
            memory.stages[sequence_of(night.current)] = stage
    ours = [job for job in night.jobs if plan_files.target_id_of(sequence_of(job))]
    send_id = plan_files.send_of(sequence_of(ours[0])) if ours else memory.send_id
    date = _night_of_send(send_id)
    if date is None:
        return
    old = memory.reading if send_id == memory.send_id else None
    memory.send_id = send_id
    frames = dict(old.frames) if old else {}
    left_out = dict(old.left_out) if old else {}
    for job in ours:
        target_id = str(plan_files.target_id_of(sequence_of(job)))
        asked, taken = frames.get(target_id, (0, 0))
        asked = max(asked, int(job.get("sequenceCount", 0)))
        frames[target_id] = (asked, max(taken, int(job.get("completedCount", 0))))
        if job.get("state") in _JOB_FAILED:
            why = _WHY_LEFT_OUT.get(memory.stages.get(sequence_of(job), 0), "could not be photographed")
            left_out.setdefault(target_id, why)
        else:
            # Ekos took it up again, as after a start by hand.
            left_out.pop(target_id, None)
    left_out.update(memory.dropped)
    current = None
    if night.current is not None:
        current = plan_files.target_id_of(sequence_of(night.current))
    if not night.is_active:
        frames, current = {}, None
    wrong = frozenset(memory.filter_problems)
    memory.reading = TelescopeNight(date, frames, current, left_out, wrong)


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


def _was_parked(transport: DBusTransport) -> bool:
    """Say whether the scheduler's log shows the park at the end of a night.

    The mount's devices are disconnected by then, so only the log knows.

    Returns
    -------
    was_parked : `bool`
        `True` when the latest shutdown sent the park.
    """
    lines = transport.run([read_property(SCHEDULER, "logText")])[0].value or []
    for index, line in enumerate(lines):
        if "Shutdown complete" in line:
            # The newest line comes first, so the shutdown's steps follow.
            return any(
                "TELESCOPE_PARK.PARK set command" in step or "TELESCOPE_PARK.PARK already" in step
                for step in lines[index : index + 20]
            )
        if "capture is in progress" in line or "is slewing" in line:
            break
    return False


def _finished_message(transport: DBusTransport) -> str:
    """Say that the night is over and whether it parked.

    What was left out is told on each observation.

    Returns
    -------
    message : `str`
        One sentence.
    """
    parked = " and the telescope is parked" if _was_parked(transport) else ""
    return f"The night is finished{parked}."


def _remembered_done(context: ControlContext) -> NightSessionState | None:
    """Give the finished night seen earlier, until the next night.

    Returns
    -------
    state : `NightSessionState` or `None`
        The ``done`` state, or `None`.
    """
    done = context.night_session.done
    if done is None or done[0] != _tonight():
        return None
    return _state(context, "done", message=done[1])


def _state(context: ControlContext, state: str, **values: Any) -> NightSessionState:
    """Build the state, and keep the time it began.

    Returns
    -------
    result : `NightSessionState`
        The state.
    """
    memory = context.night_session
    if state != memory.state:
        memory.state = state
        memory.since = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return NightSessionState(state=state, since=memory.since, **values)


def read_state(context: ControlContext) -> NightSessionState:
    """Say what the night that the telescope runs does now.

    It commands nothing and never raises for a computer that is offline.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the configuration and the transport.

    Returns
    -------
    state : `NightSessionState`
        ``idle`` also with no program open to run a night.
    """
    transport = transport_for(context)
    if transport is None:
        return _state(context, "idle")
    answered = False
    try:
        if not is_open(transport):
            forget_counts(context)
            closed = "The telescope's software closed during the night. Check the telescope."
            if context.night_session.active:
                return _state(context, "idle", message=closed)
            return _remembered_done(context) or _state(context, "idle")
        answered = True
        night = look(transport)
        context.night_session.active = night.is_active
        _remember(context, night)
        if not night.is_active:
            close_watch(context)
        if not night.ready:
            message = "Open the observing window in the telescope's software to start a night."
            return _remembered_done(context) or _state(context, "idle", message=message)
        return _describe(context, transport, night)
    except (AstrometricsError, OSError, ValueError, TypeError, KeyError) as error:
        logger.debug("The night could not be read: %s", error)
        what = "software does not answer" if answered else "computer cannot be reached"
        message = f"The telescope {what}. A night that is running goes on by itself."
        return _state(context, "offline", message=message)


def _describe(context: ControlContext, transport: DBusTransport, night: NightReading) -> NightSessionState:
    """Turn a reading of Ekos into the state.

    Returns
    -------
    state : `NightSessionState`
        The state.
    """
    ended = bool(night.jobs) and all(job.get("state") in JOB_ENDED for job in night.jobs)
    if not night.is_active:
        sent = _night_of_send(plan_files.send_of(sequence_of(night.jobs[0]))) if night.jobs else None
        # Ekos keeps the jobs, so this is known after a restart of the app.
        if ended and (sent or _tonight()) == _tonight():
            done = context.night_session.done
            if done is None or done[0] != _tonight() or context.night_session.state != "done":
                context.night_session.done = (_tonight(), _finished_message(transport))
            return _remembered_done(context) or _state(context, "done")
        context.night_session.done = None
        return _state(context, "idle")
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
    if night.current is None and ended:
        values["step"] = "parking"
    if values["step"] == "imaging":
        values["exposure"], values["remaining_s"] = _exposure(transport)
    if night.current is not None and values.get("exposure") is None:
        values["exposure"], values["remaining_s"] = _planned_exposure(context, transport, night.current)
    if state == "stopping":
        values["step"] = "parking" if ended else None
    elif _guider_is_stuck(context):
        values["message"] = "The guide star is lost. Check the guider."
    return _state(context, state, **values)
