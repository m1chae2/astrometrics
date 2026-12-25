"""Purpose: Say when each target of tonight will run.

Description: Each observation gets an expected start and end, in running order:
after the one before it, not before the sky is dark, before the target is high
enough or before a fixed time, and as long as the move and the pictures take. A
wait is named when the telescope would stand still for it. A problem is named
only when there is one: a fixed time the plan cannot keep, or the target going
below its lowest altitude, or a run outside full darkness, before the pictures
are done. The sums are pure; the caller gives the altitudes of the Sun and of
each target over the next day.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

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
        The observations with pictures left, in running order. The one being
        taken comes first.
    now : `datetime`
        The present moment, with a time zone.
    is_running : `bool`
        Whether a session runs, so the first job is under way and nothing
        waits for darkness.
    dark_starts, dark_ends : `datetime`, optional
        When tonight is fully dark. A job outside it is named ``"before_dark"``
        or ``"after_dawn"``, in place of any other problem. `None` when the
        night has no such time.

    Returns
    -------
    times : `dict` [`str`, `RunTime`]
        By observation id. A target that is never high enough has none.
    """
    times: dict[str, RunTime] = {}
    cursor = now
    previous = ""
    for position, job in enumerate(jobs):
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
            times[job.observation_id] = RunTime(job.began, end, kind, at, pictures_from=pictures_from)
        else:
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
            # A time you set yourself is kept, also in twilight.
            # The exact dark times decide; a sample is up to ten minutes off.
            is_dark_then = (
                dark_starts is not None
                and dark_ends is not None
                and dark_starts - setup <= earliest < dark_ends
            )
            start = _ready(
                job,
                earliest,
                is_running=is_running or job.timing == "START_AT",
                is_dark=is_dark_then,
            )
            if start is None:
                continue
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
            if kind is None and job.timing == "FINISH_BY" and job.timing_at is not None:
                if end > job.timing_at + LATE_BY:
                    kind, at = "late", end
            # Judged by when the pictures are taken: a set start that has
            # passed says nothing about that.
            if dark_starts is not None and start + setup < dark_starts:
                kind, at, other = "before_dark", dark_starts, None
            elif dark_ends is not None and end > dark_ends:
                kind, at, other = "after_dawn", dark_ends, None
            # A session that runs waits from now; before it, the night starts
            # at dark.
            at_dark = not position and not is_running and dark_starts is not None
            since = max(cursor, dark_starts - setup) if at_dark else cursor
            gap = start - since
            gap_min = round(gap.total_seconds() / 60.0) if gap >= WAIT_WORTH_SAYING else None
            times[job.observation_id] = RunTime(
                start,
                end,
                kind,
                at,
                other,
                wait_kind,
                start if wait_kind else None,
                gap_min,
                start + timedelta(seconds=job.setup_s),
            )
        # The telescope gives up a target that sets, and goes on.
        cursor = gone or end
        previous = job.target_id
    return times


@dataclass(frozen=True)
class Event:
    """One thing the night holds, in running order."""

    kind: str
    """``"setup"``, ``"target"``, ``"gap"``, ``"dark"`` (full darkness with
    nothing planned) or ``"darks"`` (dark frames)."""
    state: str
    """``"done"``, ``"running"`` or ``"next"``."""
    start: datetime | None = None
    end: datetime | None = None
    duration_s: float = 0.0
    observation_id: str | None = None
    step: str | None = None


@dataclass(frozen=True)
class PastRun:
    """What is known of an observation that is not to be taken any more."""

    observation_id: str
    start: datetime | None = None
    """When its first picture was taken."""
    end: datetime | None = None
    duration_s: float = 0.0
    """The time of its pictures."""
    setup_s: float | None = None
    """What getting ready for it took, when that was measured."""


def night_events(
    order: Sequence[str],
    times: dict[str, RunTime],
    *,
    past: Sequence[PastRun] = (),
    left_s: dict[str, float] | None = None,
    running_id: str | None = None,
    step: str | None = None,
    darks_s: float | None = None,
    darks_left: bool = False,
    is_running: bool = False,
    now: datetime | None = None,
    dark_starts: datetime | None = None,
    dark_ends: datetime | None = None,
) -> list[Event]:
    """Lay the night out as events in order of time, from the run times.

    Parameters
    ----------
    order : `~collections.abc.Sequence` [`str`]
        The observations with pictures left, in running order.
    times : `dict` [`str`, `RunTime`]
        The result of `run_times`.
    past : `~collections.abc.Sequence` [`PastRun`], optional
        The finished and left out observations, which come first.
    left_s : `dict` [`str`, `float`], optional
        The time of the pictures left, for one that has no run time.
    running_id : `str`, optional
        The one the telescope is on.
    step : `str`, optional
        What the telescope does, in the words the apps show.
    darks_s : `float`, optional
        The time of the dark frames after the targets, or `None` for none.
    darks_left : `bool`, optional
        Whether some of them are still to take.
    is_running : `bool`, optional
        Whether a session runs.
    now : `datetime`, optional
        The present moment.
    dark_starts, dark_ends : `datetime`, optional
        When tonight is fully dark. What is left of it after the last target
        is an event of its own.

    Returns
    -------
    events : `list` [`Event`]
        A gap and a setup stand before their target; the dark left over and
        then the dark frames come last.
    """
    now = now or datetime.now(UTC)
    events: list[Event] = []
    for run in sorted(past, key=lambda run: (run.start is None, run.start or now)):
        if run.setup_s and run.start:
            began = run.start - timedelta(seconds=run.setup_s)
            events.append(Event("setup", "done", began, run.start, run.setup_s, run.observation_id))
        events.append(Event("target", "done", run.start, run.end, run.duration_s, run.observation_id))
    last_end: datetime | None = None
    for key in order:
        time = times.get(key)
        if time is None:
            left = (left_s or {}).get(key, 0.0)
            events.append(Event("target", "next", duration_s=left, observation_id=key))
            continue
        pictures = time.pictures_from or time.start
        is_current = is_running and key == running_id
        # Until its setup may begin, the target only waits.
        is_waiting = is_current and time.start > now
        if time.gap_min is not None:
            gap = timedelta(minutes=time.gap_min)
            began = time.start - gap
            # The gap's length is in whole minutes, so its start may be off.
            is_under_way = is_waiting or (is_running and began <= now < time.start)
            state = "running" if is_under_way else "next"
            events.append(Event("gap", state, began, time.start, gap.total_seconds()))
        is_setting_up = is_current and not is_waiting and step != "Taking pictures" and pictures > now
        if pictures > time.start:
            state = "running" if is_setting_up else ("done" if is_current and not is_waiting else "next")
            events.append(
                Event(
                    "setup",
                    state,
                    time.start,
                    pictures,
                    (pictures - time.start).total_seconds(),
                    key,
                    step if is_setting_up else None,
                )
            )
        state = "running" if is_current and not is_setting_up and not is_waiting else "next"
        events.append(Event("target", state, pictures, time.end, (time.end - pictures).total_seconds(), key))
        last_end = time.end
    if dark_starts is not None and dark_ends is not None:
        since = max(last_end or now, dark_starts)
        left = dark_ends - since
        if left >= WAIT_WORTH_SAYING:
            is_now = is_running and not order and since <= now
            events.append(
                Event("dark", "running" if is_now else "next", since, dark_ends, left.total_seconds())
            )
    if darks_s is not None:
        state = "done" if not darks_left else ("running" if is_running and not order else "next")
        start = last_end if darks_left else None
        end = start + timedelta(seconds=darks_s) if start else None
        events.append(Event("darks", state, start, end, darks_s))
    return events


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
