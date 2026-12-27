"""Purpose: Count what a night on Ekos has taken and left out.

Description: From each look at Ekos' jobs: the pictures of each observation,
which targets were given up and why, when each job starts and stops, and what
is kept in the plan so that a restart of the app loses no count. The result is
the `TelescopeNight` that the planner reads.
"""

from __future__ import annotations

import json
import logging
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

from astrometricslib.arguments import observing_night_id
from astrometricslib.exceptions import AstrometricsError
from wayfindinglib.data_access import plan_store
from wayfindinglib.drivers.ekos import plan_files
from wayfindinglib.observation.execution.night_reading import (
    FOCUS_BUSY,
    JOB_ENDED,
    JOB_FAILED,
    STAGE_CAPTURING,
    STAGE_FOCUSING,
    NightReading,
    sequence_of,
    transport_for,
)
from wayfindinglib.shared.remaining_time import TelescopeNight

if TYPE_CHECKING:
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = [
    "forget_counts",
    "keep_counts",
    "mark_left_out",
    "night_of_send",
    "remember",
]

logger = logging.getLogger(__name__)


_WHY_LEFT_OUT = {
    **dict.fromkeys((3, 4, 9, 10), "could not be focused"),
    **dict.fromkeys((5, 6, 7, 8), "could not be aligned"),
    **dict.fromkeys((11, 12), "could not be guided"),
}
"""What went wrong, by the last stage of a job that Ekos gave up. The other
stages say nothing about the cause."""


def night_of_send(send_id: str) -> str | None:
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


def remember(context: ControlContext, night: NightReading) -> None:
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
            stage = STAGE_FOCUSING
        if stage in _WHY_LEFT_OUT or stage == STAGE_CAPTURING:
            memory.stages[sequence_of(night.current)] = stage
    ours = [job for job in night.jobs if plan_files.target_id_of(sequence_of(job))]
    send_id = plan_files.send_of(sequence_of(ours[0])) if ours else memory.send_id
    date = night_of_send(send_id)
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
    # A job broken off by one with a set start has a copy that goes on for it,
    # so a target has failed only when every job of its sequence has.
    working = {sequence_of(job) for job in ours if job.get("state") not in JOB_FAILED}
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
        if job.get("state") in JOB_FAILED:
            if sequence_of(job) in working:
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
        job_starts=_job_starts(ours) if night.is_active else {},
    )


def _job_starts(jobs: list[dict[str, Any]]) -> dict[str, datetime]:
    """Read when Ekos says each target starts.

    Its end is not read: it does not foresee a job with a set start breaking
    in, so the forecast works the ends out itself.

    Parameters
    ----------
    jobs : `list` [`dict`]
        The jobs of this app's night, as Ekos reports them.

    Returns
    -------
    starts : `dict`
        By target id, the start of its first job that has not ended. A start
        Ekos does not give (``--``), or gives without its zone, is left out.
    """
    starts: dict[str, datetime] = {}
    seen: set[str] = set()
    for job in jobs:
        if job.get("state") in JOB_ENDED:
            continue
        target_id = str(plan_files.target_id_of(sequence_of(job)))
        if target_id in seen:
            continue
        seen.add(target_id)
        try:
            start = datetime.fromisoformat(str(job.get("startupTime")))
        except ValueError:
            continue
        if start.tzinfo is not None:
            starts[target_id] = start
    return starts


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
    remember(context, night)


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
