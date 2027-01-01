"""Purpose: Change a night that the telescope runs, between two targets.

Description: `ekos_session.send_change` works out the new list of targets.
This module keeps what is compared to see that something changed, puts the
files of a change on the telescope computer, and follows how it ended. It also
holds the one lock that decides who may stop or start Ekos's scheduler
(`drivers.ekos.scheduler_lock`): a change, the end at dawn, and this app's
Stop, Next target and Start.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

from astrometricslib.exceptions import AstrometricsError, HardwareError
from wayfindinglib.drivers.ekos import change_files, dawn_files, plan_files, scheduler_lock
from wayfindinglib.observation.execution import night_darks
from wayfindinglib.observation.execution.night_reading import NightReading, sequence_of

if TYPE_CHECKING:
    from wayfindinglib.drivers.ekos.dbus_client import DBusTransport
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = [
    "SIGNATURES_NAME",
    "arm",
    "change_failed",
    "holding_scheduler",
    "is_swapping",
    "plan_folder",
    "read_json",
    "signature_of",
    "waiting_change",
    "withdraw",
]

logger = logging.getLogger(__name__)

SIGNATURES_NAME = "signatures.json"
"""The file in a send's folder that says what each job was sent for."""

_APP = "app"
"""This app's name as the holder of the scheduler lock."""

_SWAP = "swap"
"""The name of the script that puts a change in."""

_held = threading.local()
"""Whether this thread holds the lock already."""


def plan_folder(night: NightReading) -> str:
    """Give the folder of the plan files of the night's send.

    Returns
    -------
    folder : `str`
        Empty for a night that this app did not send.
    """
    for job in night.jobs:
        path = unquote(sequence_of(job).removeprefix("file://"))
        if plan_files.target_id_of(path) is not None:
            return str(PurePosixPath(path).parent)
    return ""


def read_json(transport: DBusTransport, path: str) -> dict[str, Any]:
    """Read a note kept with a send.

    Returns
    -------
    note : `dict`
        Empty when it cannot be read.
    """
    try:
        value = json.loads(transport.read_file(path))
    except AstrometricsError, OSError, ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def signature_of(target: plan_files.PlanTarget, plans: Mapping[str, Any]) -> dict[str, Any]:
    """Say what a job is sent for, so that a later change of it shows.

    How many frames are still missing is left out, since it falls as frames
    arrive; so is the time worked out for its start, which moves with the
    clock.

    Parameters
    ----------
    target : `~wayfindinglib.drivers.ekos.plan_files.PlanTarget`
        The job.
    plans : `~collections.abc.Mapping`
        The stored observations by id, for the times asked for.

    Returns
    -------
    signature : `dict`
        Plain values, as they are read back from a file.
    """
    exposures = [asdict(row) for row in target.exposures]
    for row in exposures:
        del row["count"]
    observations = []
    for key, rows in target.observations:
        plan = getattr(plans.get(key), "plan", None)
        observations.append([
            key,
            [[place, total] for place, total, _missing in rows],
            str(getattr(plan, "timing", "")),
            str(getattr(plan, "timing_at", "")),
        ])
    signature = {
        "target": target.target_id,
        "observations": observations,
        "exposures": exposures,
        "minimum_altitude_deg": target.minimum_altitude_deg,
    }
    return json.loads(json.dumps(signature))


def _folder(context: ControlContext) -> str:
    """Give the fixed folder of the scripts' marks.

    Returns
    -------
    folder : `str`
        The folder of the dark files.
    """
    return night_darks.darks_folder(context)


def _lock_path(context: ControlContext) -> str:
    """Give the scheduler lock's folder.

    Returns
    -------
    path : `str`
        On the telescope computer.
    """
    return str(PurePosixPath(_folder(context)) / scheduler_lock.LOCK_NAME)


@contextmanager
def holding_scheduler(
    context: ControlContext, transport: DBusTransport, *, wait_s: int = 60, force: bool = False
) -> Generator[None]:
    """Hold the one right to stop or start Ekos's scheduler.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the folder.
    transport : `DBusTransport`
        Reaches the telescope computer.
    wait_s : `int`, optional
        How long to wait for another holder.
    force : `bool`, optional
        Go on without it after `wait_s`, as a Stop must.

    Raises
    ------
    HardwareError
        If another holds it and `force` is not set.
    AstrometricsError
        If the computer cannot be asked and `force` is not set.
    OSError
        The same, for a connection that broke.

    Notes
    -----
    A thread that holds it already goes straight on.
    """
    if getattr(_held, "is_held", False):
        yield
        return
    path = _lock_path(context)
    is_taken = False
    try:
        for _ in range(wait_s):
            if transport.take_lock(path, _APP):
                is_taken = True
                break
            time.sleep(1.0)
    except (AstrometricsError, OSError) as error:
        if not force:
            raise
        logger.warning("The scheduler lock could not be taken: %s", error)
    if not is_taken and not force:
        raise HardwareError("The telescope did not end the night.")
    _held.is_held = True
    try:
        yield
    finally:
        _held.is_held = False
        if is_taken:
            try:
                transport.free_lock(path, _APP)
            except (AstrometricsError, OSError) as error:
                logger.warning("The scheduler lock could not be given back: %s", error)


def is_swapping(context: ControlContext, transport: DBusTransport, night: NightReading) -> bool:
    """Say whether a change is being put into this night right now.

    The scheduler is then stopped for a moment, and the night goes on.

    Returns
    -------
    is_swapping : `bool`
        `False` when it cannot be told.
    """
    folder = plan_folder(night)
    if not folder:
        return False
    try:
        if transport.lock_owner(_lock_path(context)) != _SWAP:
            return False
        opened = transport.read_file(str(PurePosixPath(_folder(context)) / dawn_files.OPEN_NAME))
    except AstrometricsError, OSError:
        return False
    return opened.strip() == PurePosixPath(folder).name


def waiting_change(context: ControlContext, transport: DBusTransport) -> str:
    """Give the change that waits to be put in.

    Returns
    -------
    change_id : `str`
        Empty when none waits, or it has ended.
    """
    folder = PurePosixPath(_folder(context))
    try:
        change_id = transport.read_file(str(folder / change_files.CHANGE_NAME)).strip()
    except AstrometricsError, OSError:
        return ""
    if change_id in ("", "released"):
        return ""
    try:
        result = transport.read_file(str(folder / change_files.RESULT_NAME))
    except AstrometricsError, OSError:
        return change_id
    return "" if result.split()[:1] == [change_id] else change_id


def jobs_after_change(
    context: ControlContext, transport: DBusTransport, night: NightReading
) -> list[tuple[str, str]] | None:
    """List the jobs as they will be once the waiting change is in.

    Returns
    -------
    jobs : `list` [`tuple`] or `None`
        The name and sequence file name of each; `None` when nothing waits.
    """
    folder = plan_folder(night)
    if not context.night_session.change_id or not folder:
        return None
    try:
        schedule = transport.read_file(f"{folder}/{change_files.NEXT_SCHEDULE}")
    except AstrometricsError, OSError:
        return None
    return plan_files.names_of(schedule)


def withdraw(context: ControlContext, transport: DBusTransport) -> None:
    """Call off a change that waits. A failure is only logged."""
    context.night_session.change_id = ""
    try:
        transport.write_files(change_files.withdraw_files(_folder(context)))
    except (AstrometricsError, OSError) as error:
        logger.warning("A waiting change could not be called off: %s", error)


def change_failed(context: ControlContext, transport: DBusTransport) -> bool:
    """Say whether the last change did not reach the telescope.

    Returns
    -------
    failed : `bool`
        `True` until another change is sent or the night ends.
    """
    memory = context.night_session
    if memory.change_id:
        path = str(PurePosixPath(_folder(context)) / change_files.RESULT_NAME)
        try:
            words = transport.read_file(path).split()
        except AstrometricsError, OSError:
            words = []
        if words[:1] == [memory.change_id]:
            memory.change_id = ""
            memory.change_failed = words[1:] == ["failed"]
            if memory.change_failed:
                # The next send tries again.
                memory.sent_plan = ""
    return memory.change_failed


def arm(
    context: ControlContext,
    transport: DBusTransport,
    *,
    send_id: str,
    folder: str,
    files: Mapping[str, str],
    darks: Mapping[str, str],
    notes: Mapping[str, Mapping[str, Any]],
    ends_night: bool,
) -> None:
    """Put a change on the telescope computer and start the script that waits.

    Parameters
    ----------
    context : `ControlContext`
        Keeps the change that waits.
    transport : `DBusTransport`
        Reaches the telescope computer.
    send_id : `str`
        The send that runs.
    folder : `str`
        The folder of the send's plan files.
    files : `~collections.abc.Mapping` [`str`, `str`]
        The new sequence and wait files and the new schedule, by path.
    darks : `~collections.abc.Mapping` [`str`, `str`]
        The files of the darks as the new plan needs them.
    notes : `~collections.abc.Mapping`
        By file name in `folder`, what is kept with the send.
    ends_night : `bool`
        Nothing is left after the running target.
    """
    change_id = f"{send_id}-{datetime.now(UTC):%H%M%S%f}"
    fixed = _folder(context)
    transport.write_files({
        **darks,
        **files,
        **{f"{folder}/{name}": json.dumps(note) for name, note in notes.items()},
        **change_files.write_between_script(fixed),
    })
    apply = change_files.write_apply_script(
        fixed, change_id=change_id, send_id=send_id, plan_folder=folder, ends_night=ends_night
    )
    transport.write_files(apply)
    transport.run_detached(list(apply)[-1])
    context.night_session.change_id = change_id
    context.night_session.change_failed = False
