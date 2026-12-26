"""The one doorway to the stored observations and schedules.

Every write of the plan goes through here, each in one transaction. The writes
that only follow what happened (a send, a run, a count, a skip) are spelled
out here. A change whose rules belong to the planner is given as an edit of the
records to `change`.
"""

import os
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime
from typing import Any

from wayfindinglib.drivers.butler import DiskButler, PlanRecords
from wayfindinglib.models.planning.observation import DitherConfig, ExposureRequest
from wayfindinglib.models.planning.stored_plan import ObservationRun

__all__ = [
    "change",
    "end_run",
    "finish_entries",
    "give_back_counts",
    "keep_counts",
    "mark_capture_started",
    "mark_run_started",
    "mark_sent",
    "mark_skipped",
    "note_frame",
    "read",
]


def read(butler: DiskButler) -> PlanRecords:
    """Read the stored observations and schedules.

    Returns
    -------
    records : `PlanRecords`
        The records. Changing them stores nothing.
    """
    return butler.read_plan()


def change[Result](butler: DiskButler, edit: Callable[[PlanRecords], Result]) -> Result:
    """Change the records in one transaction.

    Parameters
    ----------
    butler : `DiskButler`
        The storage.
    edit : `~collections.abc.Callable`
        Gets the records as stored now and edits them in place. An error it
        raises stores nothing.

    Returns
    -------
    result : `Result`
        What `edit` returned.
    """
    return butler.change_plan(edit)


def keep_counts(
    butler: DiskButler, night: str, send_id: str, counts: Mapping[str, Mapping[int, tuple[int, int]]]
) -> None:
    """Keep what the telescope counts of the pictures of a send.

    A count only grows, and counts only for a row that still asks for as many
    pictures as were sent. Nothing is written when there is nothing new.

    Parameters
    ----------
    butler : `DiskButler`
        The storage.
    night : `str`
        The night of the send.
    send_id : `str`
        The send.
    counts : `~collections.abc.Mapping`
        By observation id, by a row's place in its plan: the pictures asked
        for when sent, and those taken.
    """

    def grown(item: Any) -> dict[int, int] | None:
        """Give an observation's counts with what is new.

        Returns
        -------
        rows : `dict` [`int`, `int`] or `None`
            `None` when nothing is new, or it is not of this send.
        """
        if item.night != night or (item.telescope_send == send_id and item.telescope_settled):
            return None
        kept = item.telescope_rows or {}
        rows = dict(kept)
        for place, (total, have) in counts.get(item.id, {}).items():
            # A row changed since the send keeps to the library's count.
            if place < len(item.plan.exposures) and item.plan.exposures[place].count == total:
                rows[place] = max(rows.get(place, 0), have)
        return rows if rows != kept or item.telescope_send != send_id else None

    def news(records: PlanRecords) -> list[str]:
        """List the observations with something new.

        Returns
        -------
        ids : `list` [`str`]
            Their ids.
        """
        return [
            key
            for key in counts
            if (item := records.observations.get(key)) is not None and grown(item) is not None
        ]

    def mark(records: PlanRecords) -> None:
        """Store the new counts."""
        for key in news(records):
            item = records.observations[key]
            rows = grown(item)
            item.telescope_rows, item.telescope_send, item.telescope_settled = rows, send_id, False
            item.revision += 1

    if news(butler.read_plan()):
        butler.change_plan(mark)


def give_back_counts(butler: DiskButler, target_ids: Iterable[str]) -> None:
    """Let the library's own count stand again, after a download.

    Parameters
    ----------
    butler : `DiskButler`
        The storage.
    target_ids : `~collections.abc.Iterable` [`str`]
        The targets whose pictures are in the library now.
    """
    wanted = set(target_ids)

    def mark(records: PlanRecords) -> None:
        """Drop the telescope's counts."""
        for item in records.observations.values():
            if item.target_id in wanted and item.telescope_rows is not None:
                item.telescope_rows, item.telescope_settled = None, True
                item.revision += 1

    butler.change_plan(mark)


def mark_sent(butler: DiskButler, send_id: str, observation_ids: Iterable[str]) -> None:
    """Note that observations were sent to the telescope.

    Parameters
    ----------
    butler : `DiskButler`
        The storage.
    send_id : `str`
        The send.
    observation_ids : `~collections.abc.Iterable` [`str`]
        What it holds.
    """

    def mark(records: PlanRecords) -> None:
        """Set the send on each."""
        for key in observation_ids:
            item = records.observations.get(key)
            if item is not None:
                item.telescope_send, item.telescope_settled = send_id, False
                item.revision += 1

    butler.change_plan(mark)


def mark_skipped(butler: DiskButler, night: str, target_id: str, holds: set[str]) -> None:
    """End a target for good tonight.

    Parameters
    ----------
    butler : `DiskButler`
        The storage.
    night : `str`
        Tonight.
    target_id : `str`
        The target skipped.
    holds : `set` [`str`]
        The observations that were being taken. All of the target on the
        night's schedule when empty.
    """

    def mark(records: PlanRecords) -> None:
        """Set when each was skipped."""
        schedule = records.schedule_for_night(night)
        for key in [] if schedule is None else schedule.observation_ids:
            item = records.observations.get(key)
            wanted = item is not None and item.target_id == target_id and (not holds or key in holds)
            if wanted and item.skipped_at is None:
                item.skipped_at = datetime.now(UTC)
                item.revision += 1

    butler.change_plan(mark)


def mark_run_started(
    butler: DiskButler, observation_id: str, schedule_id: str, night: str, job_id: str | None
) -> None:
    """Note that this program begins to take an observation.

    Parameters
    ----------
    butler : `DiskButler`
        The storage.
    observation_id : `str`
        The observation.
    schedule_id : `str`
        The schedule it is taken from; empty for one taken alone.
    night : `str`
        Tonight, given to one that has no night.
    job_id : `str` or `None`
        The job of the run.
    """

    def start(records: PlanRecords) -> None:
        """Open a run."""
        observation = records.observations.get(observation_id)
        if observation is None:
            return
        for run in observation.runs:
            run.is_open = False
        now = datetime.now(UTC)
        observation.runs.append(
            ObservationRun(
                started_at=now,
                ended_at=now,
                process_id=os.getpid(),
                frames_taken=[0] * len(observation.plan.exposures),
            )
        )
        observation.job_id = job_id
        if observation.night is None:
            observation.night = night
        schedule = records.schedules.get(schedule_id)
        if schedule is not None:
            schedule.reason = ""
            schedule.job_id = observation.job_id

    butler.change_plan(start)


def mark_capture_started(butler: DiskButler, observation_id: str) -> None:
    """Note that the camera begins on the open run of an observation."""

    def mark(records: PlanRecords) -> None:
        """Set when the capture began."""
        observation = records.observations.get(observation_id)
        if observation is not None and observation.runs:
            observation.runs[-1].capture_started_at = datetime.now(UTC)

    butler.change_plan(mark)


def note_frame(
    butler: DiskButler,
    observation_id: str,
    row: int,
    request: ExposureRequest,
    dither: DitherConfig | None,
) -> None:
    """Count one picture taken, and the pause before it.

    Parameters
    ----------
    butler : `DiskButler`
        The storage.
    observation_id : `str`
        The observation.
    row : `int`
        The row's place in its plan.
    request : `ExposureRequest`
        What was asked of the camera.
    dither : `DitherConfig` or `None`
        How the run dithers.
    """

    def add(records: PlanRecords) -> None:
        """Add the picture to the open run."""
        observation = records.observations.get(observation_id)
        if observation is None or not observation.runs:
            return
        run = observation.runs[-1]
        now = datetime.now(UTC)
        before = run.frames_taken[row]
        # The first frame of a row follows the slew or a filter change, which
        # are not pauses between frames.
        if before:
            pause = (now - run.ended_at).total_seconds() - request.exposure_s - request.delay_s
            dithered = dither is not None and dither.enabled and before % dither.every_n_frames == 0
            (run.dither_pauses_s if dithered else run.pauses_s).append(max(pause, 0.0))
        run.frames_taken[row] = before + 1
        run.ended_at = now

    butler.change_plan(add)


def finish_entries(
    butler: DiskButler, ended: Iterable[tuple[str, datetime | None, bool, str]], was_stopped: bool
) -> None:
    """Close the open run of each observation that ended.

    Parameters
    ----------
    butler : `DiskButler`
        The storage.
    ended : `~collections.abc.Iterable` [`tuple`]
        For each: the observation id, when it ended, whether all was taken,
        and else why not.
    was_stopped : `bool`
        Whether the run was stopped.
    """

    def store(records: PlanRecords) -> None:
        """Close the runs."""
        for observation_id, ended_at, is_whole, why in ended:
            observation = records.observations.get(observation_id)
            if observation is None or not observation.runs or not observation.runs[-1].is_open:
                continue
            run = observation.runs[-1]
            run.is_open = False
            run.ended_at = ended_at or datetime.now(UTC)
            # One that was stopped before its first frame stays planned.
            is_untouched = was_stopped and not any(any(item.frames_taken) for item in observation.runs)
            run.stop_reason = "" if is_whole or is_untouched else why

    butler.change_plan(store)


def end_run(butler: DiskButler, started: Iterable[str], schedule_id: str, reason: str) -> None:
    """Close what a run of this program left open, and say why it ended.

    Parameters
    ----------
    butler : `DiskButler`
        The storage.
    started : `~collections.abc.Iterable` [`str`]
        The observations the run began.
    schedule_id : `str`
        Its schedule; empty for one observation alone.
    reason : `str`
        Why it ended early. Empty when it did not.
    """

    def close_open(records: PlanRecords) -> None:
        """Close the runs."""
        for key in started:
            observation = records.observations.get(key)
            for run in observation.runs if observation is not None else []:
                if run.is_open and run.process_id == os.getpid():
                    run.is_open = False
                    run.stop_reason = "The run broke off."
        schedule = records.schedules.get(schedule_id)
        if schedule is not None and reason:
            schedule.reason = reason

    butler.change_plan(close_open)
