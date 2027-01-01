"""Purpose: Say what the telescope is doing with the night.

Description: `read_state` looks at Ekos and gives the state the screens show:
whether a night runs, on which target, at which step, and what you are told.
The look itself is `night_reading`, the counts `night_counts` and the darks
that wait `night_darks`.
"""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

from astrometricslib.exceptions import AstrometricsError
from wayfindinglib.drivers.ekos import plan_files
from wayfindinglib.drivers.ekos.dbus_client import DBusTransport
from wayfindinglib.models.policy.delegation import ObservatoryCapability
from wayfindinglib.models.session.night_session import NightSessionState
from wayfindinglib.observation.execution import (
    ekos_dither,
    ekos_flip,
    ekos_shutter,
    night_change,
    night_closing,
    night_darks,
)
from wayfindinglib.observation.execution.night_counts import (
    forget_counts,
    night_of_send,
    remember,
)
from wayfindinglib.observation.execution.night_darks import (
    darks_of,
    describe_darks,
    end_unattended,
)
from wayfindinglib.observation.execution.night_reading import (
    CAPTURE,
    CAPTURE_CAPTURING,
    CAPTURE_DITHERING,
    CAPTURE_PAUSE_PLANNED,
    CAPTURE_PAUSED,
    CAPTURE_PROGRESS,
    CAPTURE_SUSPENDED,
    FOCUS_BUSY,
    FOCUS_COMPLETE,
    JOB_ENDED,
    SCHEDULER_PAUSED,
    SCHEDULER_SHUTDOWN,
    NightReading,
    ask,
    close_watch,
    current_index,
    exposure_of,
    guider_is_stuck,
    is_open,
    look,
    planned_exposure,
    sequence_of,
    state_of,
    tonight_id,
    transport_for,
)

if TYPE_CHECKING:
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = [
    "mark_focus_pause",
    "read_state",
]

logger = logging.getLogger(__name__)


_CHANGE_NOT_APPLIED = "Change not applied. The old plan goes on."
"""What you read when a change of the plan did not reach the telescope."""

_TAKING_PICTURES = (CAPTURE_PROGRESS, CAPTURE_CAPTURING, CAPTURE_SUSPENDED)
"""What the capture tool reports while it works on a picture."""

_FOCUS_PAUSE_FILE = "refocus-pause"
"""The file in a send's folder that marks a pause made for a refocus."""

_FOCUS_PAUSED = "paused"


_STEPS = {
    0: "waiting",
    **dict.fromkeys((1, 2, 7, 8), "moving"),
    **dict.fromkeys((3, 4, 9, 10), "focusing"),
    **dict.fromkeys((5, 6), "aligning"),
    **dict.fromkeys((11, 12), "guiding"),
    13: "imaging",
    14: "waiting",
}


def _remembered_done(context: ControlContext) -> NightSessionState | None:
    """Give the finished night seen earlier, until the next night.

    Returns
    -------
    state : `NightSessionState` or `None`
        The ``done`` state, or `None`.
    """
    if context.night_session.done != tonight_id():
        return None
    return state_of(context, "done")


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


def _hold_pause(context: ControlContext, transport: DBusTransport, night: NightReading) -> None:
    """Ask again for a pause of yours that Ekos gave up.

    After the guider fails, Ekos starts the pictures again by itself, also
    when you had paused it.
    """
    if (
        not context.night_session.paused_by_you
        or not night.is_active
        or night.capture_status not in _TAKING_PICTURES
        or context.night_session.focus_lock.locked()
        or not context.delegation_policy().is_authoritative(ObservatoryCapability.CAPTURE_ORCHESTRATION)
        or darks_of(context, transport, night) is not None
    ):
        return
    logger.info("The pictures started again during your pause, so it is asked for again.")
    transport.run([ask(CAPTURE, "pause")])


def read_state(context: ControlContext) -> NightSessionState:
    """Say what the night that the telescope runs does now.

    It never raises for a computer that is offline. It commands nothing, but
    to resume a refocus pause that was left behind, and to ask again for a
    pause of yours that Ekos gave up.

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
        return state_of(context, "running", step="waiting")
    if context.night_session.darks_starting:
        # Ekos is being connected and the mount parked: a status, not offline.
        return state_of(context, "running", step="waiting", target_name=night_darks.CALIBRATION)
    transport = transport_for(context)
    if transport is None:
        return state_of(context, "idle")
    try:
        if not is_open(transport):
            context.night_session.holds_darks = False
            forget_counts(context)
            missed = end_unattended(context, transport, ekos_is_gone=True)
            closed = "The telescope's software closed during the night. Check the telescope."
            if context.night_session.active or missed:
                name = night_darks.CALIBRATION if missed else None
                message = closed if context.night_session.active else None
                return state_of(context, "idle", target_name=name, message=message)
            return _remembered_done(context) or state_of(context, "idle")
        ekos_flip.note_flip_option(context, transport)
        night = look(transport)
        if not night.is_active and night_change.is_swapping(context, transport, night):
            # Stopped for a moment to take a change of the plan.
            context.night_session.active = True
            return state_of(context, "running", step="waiting")
        context.night_session.active = night.is_active
        remember(context, night)
        if night.is_active:
            context.night_session.unattended_since = None
        else:
            close_watch(context)
            ekos_dither.restore_left(context, transport)
        if not night.ready:
            context.night_session.holds_darks = False
            if end_unattended(context, transport, ekos_is_gone=True):
                return state_of(context, "idle", target_name=night_darks.CALIBRATION)
            return _remembered_done(context) or state_of(context, "idle")
        _hold_pause(context, transport, night)
        return _describe(context, transport, _resume_focus_pause(context, transport, night))
    except (AstrometricsError, OSError, ValueError, TypeError, KeyError) as error:
        logger.debug("The night could not be read: %s", error)
        return state_of(context, "offline")


def _next_of_change(night: NightReading, later: list[tuple[str, str]]) -> str | None:
    """Name the target after the one being taken, in a list that waits.

    Returns
    -------
    name : `str` or `None`
        `None` when none follows.
    """
    current = None if night.current is None else PurePosixPath(sequence_of(night.current)).name
    ended = {PurePosixPath(sequence_of(job)).name for job in night.jobs if job.get("state") in JOB_ENDED}
    sequences = [sequence for _, sequence in later]
    start = sequences.index(current) + 1 if current in sequences else 0
    return next(
        (name for name, sequence in later[start:] if sequence != current and sequence not in ended), None
    )


def _describe(context: ControlContext, transport: DBusTransport, night: NightReading) -> NightSessionState:
    """Turn a reading of Ekos into the state.

    Returns
    -------
    state : `NightSessionState`
        The state.
    """
    held = darks_of(context, transport, night)
    if held is not None:
        return describe_darks(context, transport, night, held)
    if not night.is_active:
        is_missed = end_unattended(context, transport)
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
            return night_darks.after_darks(context)
        if is_missed:
            # The darks, with nothing going on, were not taken.
            return state_of(context, "idle", target_name=night_darks.CALIBRATION)
    ended = bool(night.jobs) and all(job.get("state") in JOB_ENDED for job in night.jobs)
    if not night.is_active:
        sent = night_of_send(plan_files.send_of(sequence_of(night.jobs[0]))) if night.jobs else None
        # Ekos keeps the jobs, so this is known after a restart of the app.
        # A night whose darks you took the next day is still that night.
        held_it = bool(night.jobs) and plan_files.send_of(sequence_of(night.jobs[0])) == (
            context.night_session.darks_send
        )
        if ended and ((sent or tonight_id()) == tonight_id() or held_it):
            context.night_session.done = tonight_id()
            return _remembered_done(context) or state_of(context, "done")
        context.night_session.done = None
        return state_of(context, "idle", message=context.night_session.focus_message)
    if night.status == SCHEDULER_SHUTDOWN:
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
        (
            job.get("name")
            for job in others
            if job.get("state") not in JOB_ENDED
            and (night.current is None or sequence_of(job) != sequence_of(night.current))
        ),
        None,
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
    if night_change.change_failed(context, transport):
        values["message"] = _CHANGE_NOT_APPLIED
    later = night_change.jobs_after_change(context, transport, night)
    if later is not None:
        values["next_target_name"] = _next_of_change(night, later)
    if night.current is None and ended:
        values["step"] = "parking"
    if values["step"] == "imaging":
        values["exposure"], values["remaining_s"] = exposure_of(transport)
    if night.current is not None and values.get("exposure") is None:
        values["exposure"], values["remaining_s"] = planned_exposure(context, transport, night.current)
    if values["step"] == "imaging" and night.current is not None:
        if _is_held(context, transport, night.current, values.get("exposure")):
            values["step"] = "waiting"
    # The move between two pictures, with its settling.
    if values["step"] == "imaging" and night.capture_status == CAPTURE_DITHERING:
        values["step"] = "dithering"
    if state == "stopping":
        values["step"] = "parking" if ended else None
    elif guider_is_stuck(context):
        values["message"] = "The guide star is lost. Check the guider."
    return state_of(context, state, **values)
