"""Purpose: Say when each observation of a night will run, in a given order.

Description: Each observation gets an expected start and end, in running order:
after the one before it, not before the sky is dark, before the target is high
enough or before a fixed time, and as long as the move and the pictures take.
The sums are pure; the caller gives the altitudes of the Sun and of each target
over the next day. `place` adds one observation to what runs before it, so
that the scheduler can try orders, and `run_times` places a whole list.

The backend works out the times on its cards by the same rules
(``backend/services/observatory/run_times.py``); a test there compares the two.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

DARK_SUN_ALTITUDE_DEG = -18.0
"""The Sun is this far below the horizon when it is dark enough to take
pictures, the same as the planner uses."""

WAIT_WORTH_SAYING = timedelta(minutes=5)
"""A shorter wait is not named."""

LATE_BY = timedelta(minutes=2)
"""How far past its finish time a target may run before it is named late."""


NAUTICAL_SUN_ALTITUDE_DEG = -12.0
"""The dark enough altitude where the sky never gets fully dark."""


@dataclass(frozen=True)
class SkySample:
    """Where the Sun and one target are at one moment."""

    at: datetime
    sun_deg: float
    target_deg: float


@dataclass(frozen=True)
class Job:
    """One observation that still has pictures to take."""

    observation_id: str
    exposures_s: float
    """The time its pictures still take, downloads and pauses included."""
    setup_s: float = 0.0
    """The move, alignment and calibration still to come."""
    floor_deg: float = 0.0
    sky: Sequence[SkySample] = ()
    """The samples from now on, oldest first. Empty when the position is not
    known; then neither darkness nor altitude is waited for."""
    began: datetime | None = None
    """When the telescope started on it, for the one being taken."""
    target_id: str = ""
    timing: str = "SOONEST"
    """``"SOONEST"``, ``"START_AT"`` or ``"FINISH_BY"``."""
    timing_at: datetime | None = None
    """The moment `timing` speaks of."""
    setup_done_s: float = 0.0
    """What the move and calibration of the one being taken took, once done."""


@dataclass(frozen=True)
class RunTime:
    """When one observation is expected to run."""

    start: datetime
    end: datetime
    problem_kind: str | None = None
    """``"before_dark"``, ``"after_dawn"``, ``"overlaps"``, ``"not_up"``,
    ``"sets"`` or ``"late"``."""
    problem_at: datetime | None = None
    problem_target: str | None = None
    """The target still being taken at a fixed start, for ``"overlaps"``."""
    wait_kind: str | None = None
    """``"start_time"``, ``"altitude"`` or ``"darkness"``, when the telescope
    stands still before it."""
    wait_until: datetime | None = None
    gap_min: int | None = None
    """Minutes of standing still before it, from the card before, or from full
    darkness for the first one. `None` below `WAIT_WORTH_SAYING`."""
    pictures_from: datetime | None = None
    """When the pictures begin, after the move and calibration that begin at
    `start`."""


def place(
    job: Job,
    cursor: datetime,
    previous: str,
    *,
    is_first: bool,
    is_running: bool,
    dark_starts: datetime | None = None,
    dark_ends: datetime | None = None,
) -> tuple[RunTime | None, datetime]:
    """Work out when one observation runs after what is before it.

    Parameters
    ----------
    job : `Job`
        The observation.
    cursor : `datetime`
        When the telescope is free.
    previous : `str`
        The target it was on, or an empty string.
    is_first : `bool`
        Whether nothing comes before it in the list.
    is_running : `bool`
        Whether a session runs, so nothing waits for darkness.
    dark_starts, dark_ends : `datetime`, optional
        When tonight is fully dark.

    Returns
    -------
    time : `RunTime` or `None`
        `None` for a target that is never high enough.
    cursor : `datetime`
        When the telescope is free after it.
    """
    duration = timedelta(seconds=job.setup_s + job.exposures_s)
    if job.began is not None:
        end = cursor + duration
        kind, at = _problem(job, cursor, end)
        gone = at
        if dark_ends is not None and end > dark_ends:
            kind, at = "after_dawn", dark_ends
        if job.setup_s:
            pictures_from = cursor + timedelta(seconds=job.setup_s)
        else:
            pictures_from = min(job.began + timedelta(seconds=job.setup_done_s), cursor)
        return RunTime(job.began, end, kind, at, pictures_from=pictures_from), gone or end
    fixed = None
    # The move and alignment come first: a set start and the
    # dark are the times of the first picture.
    setup = timedelta(seconds=job.setup_s)
    if job.timing == "START_AT" and job.timing_at is not None:
        fixed = job.timing_at - setup
    elif job.timing == "FINISH_BY" and job.timing_at is not None:
        fixed = job.timing_at - duration
    earliest = max(cursor, fixed) if fixed else cursor
    # Only a start you set yourself comes before full darkness.
    if dark_starts is not None and job.timing != "START_AT":
        earliest = max(earliest, dark_starts - setup)
    # The exact dark times decide; a sample is up to ten minutes off.
    has_dark = dark_starts is not None and dark_ends is not None
    is_dark_then = has_dark and dark_starts - setup <= earliest < dark_ends
    start = _ready(job, earliest, is_running=is_running or job.timing == "START_AT", is_dark=is_dark_then)
    if start is None:
        return None, cursor
    end = start + duration
    wait_kind = None
    if start - cursor >= WAIT_WORTH_SAYING:
        if fixed is not None and start == fixed:
            wait_kind = "start_time"
        else:
            before = _sample(job.sky, earliest)
            is_low = before is not None and before.target_deg < job.floor_deg
            wait_kind = "altitude" if is_low else "darkness"
    kind, at = _problem(job, start, end)
    gone = at
    other = None
    if job.timing == "START_AT" and fixed is not None:
        there = _sample(job.sky, fixed)
        if fixed < cursor and previous:
            kind, at, other = "overlaps", fixed, previous
        elif there is not None and there.target_deg < job.floor_deg:
            kind, at = "not_up", fixed
    if (
        kind is None
        and job.timing == "FINISH_BY"
        and job.timing_at is not None
        and end > job.timing_at + LATE_BY
    ):
        kind, at = "late", end
    # Judged by when the pictures are taken: a set start that has
    # passed says nothing about that.
    if dark_starts is not None and start + setup < dark_starts:
        kind, at, other = "before_dark", dark_starts, None
    elif dark_ends is not None and end > dark_ends:
        kind, at, other = "after_dawn", dark_ends, None
    # A session that runs waits from now; before it, the night starts at dark.
    at_dark = is_first and not is_running and dark_starts is not None
    since = max(cursor, dark_starts - setup) if at_dark else cursor
    gap = start - since
    gap_min = round(gap.total_seconds() / 60.0) if gap >= WAIT_WORTH_SAYING else None
    wait_until = start if wait_kind else None
    pictures_from = start + timedelta(seconds=job.setup_s)
    time = RunTime(start, end, kind, at, other, wait_kind, wait_until, gap_min, pictures_from)
    # The telescope gives up a target that sets, and goes on.
    return time, gone or end


def run_times(
    jobs: Sequence[Job],
    now: datetime,
    *,
    is_running: bool,
    dark_starts: datetime | None = None,
    dark_ends: datetime | None = None,
) -> dict[str, RunTime]:
    """Work out when each observation runs.

    Parameters
    ----------
    jobs : `~collections.abc.Sequence` [`Job`]
        The observations with pictures left, in running order.
    now : `datetime`
        The present moment, with a time zone.
    is_running : `bool`
        Whether a session runs.
    dark_starts, dark_ends : `datetime`, optional
        When tonight is fully dark.

    Returns
    -------
    times : `dict` [`str`, `RunTime`]
        By observation id. A target that is never high enough has none.
    """
    times: dict[str, RunTime] = {}
    cursor = now
    previous = ""
    for position, job in enumerate(jobs):
        time, cursor = place(
            job,
            cursor,
            previous,
            is_first=position == 0,
            is_running=is_running,
            dark_starts=dark_starts,
            dark_ends=dark_ends,
        )
        if time is not None:
            times[job.observation_id] = time
        if time is not None or job.began is not None:
            previous = job.target_id
    return times


def _sample(sky: Sequence[SkySample], at: datetime) -> SkySample | None:
    """Give the last sample at or before a moment.

    Returns
    -------
    sample : `SkySample` or `None`
        The sample, or `None` before the first one.
    """
    return next((sample for sample in reversed(sky) if sample.at <= at), None)


def _ready(job: Job, earliest: datetime, *, is_running: bool, is_dark: bool) -> datetime | None:
    """Find when a job can start: high enough, and dark unless a run goes on.

    Returns
    -------
    start : `datetime` or `None`
        `earliest` itself when it can start then, else when it first can, or
        `None` when never.
    """
    if not job.sky:
        return earliest
    # Where it never gets fully dark, the darkest hours serve.
    lowest = min(sample.sun_deg for sample in job.sky)
    dark_deg = DARK_SUN_ALTITUDE_DEG
    if lowest > dark_deg:
        dark_deg = NAUTICAL_SUN_ALTITUDE_DEG if lowest < NAUTICAL_SUN_ALTITUDE_DEG else lowest + 1.0

    def can(sample: SkySample) -> bool:
        """Say whether the job can start at a sample.

        Returns
        -------
        can : `bool`
            Whether the target is up and it is dark enough.
        """
        is_dark = is_running or sample.sun_deg <= dark_deg
        return sample.target_deg >= job.floor_deg and is_dark

    # Between two samples the one before counts, so a start that is possible
    # now is not put off to the next sample.
    before = _sample(job.sky, earliest)
    if before is not None and (can(before) or (is_dark and before.target_deg >= job.floor_deg)):
        return earliest
    for index, sample in enumerate(job.sky):
        if sample.at < earliest or not can(sample):
            continue
        low = job.sky[index - 1] if index else None
        if low is None or low.target_deg >= job.floor_deg:
            return sample.at
        # It came high enough between the two samples.
        part = (job.floor_deg - low.target_deg) / (sample.target_deg - low.target_deg)
        return max(earliest, low.at + (sample.at - low.at) * part)
    return None


def _problem(job: Job, start: datetime, end: datetime) -> tuple[str | None, datetime | None]:
    """Find whether the target gets too low before a job is done.

    Returns
    -------
    kind : `str` or `None`
        ``"sets"`` or `None`.
    at : `datetime` or `None`
        When.
    """
    for sample in job.sky:
        if sample.at > end:
            break
        if sample.at >= start and sample.target_deg < job.floor_deg:
            return "sets", sample.at
    return None, None
