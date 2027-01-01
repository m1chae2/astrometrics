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

from bisect import bisect_left, bisect_right
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from functools import partial
from operator import attrgetter

from wayfindinglib.models.session.night_session import EKOS_TIMED_FIRST_S

DARK_SUN_ALTITUDE_DEG = -18.0
"""The Sun is this far below the horizon when it is dark enough to take
pictures, the same as the planner uses."""

WAIT_WORTH_SAYING = timedelta(minutes=5)
"""A shorter wait is not named."""

LATE_BY = timedelta(minutes=2)
"""How far past its finish time a target may run before it is named late."""


NAUTICAL_SUN_ALTITUDE_DEG = -12.0
"""The dark enough altitude where the sky never gets fully dark."""


EARLIER_BY = timedelta(minutes=10)
"""A later target is taken first only when it can start this much sooner, as
the telescope's own scheduler does."""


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
    awaits_first: bool = False
    """Whether the one being taken has no picture yet."""
    reserve_s: float = 0.0
    """For one with a set start, how much earlier than its setup needs the move
    begins, so that a slow setup does not make the first picture late."""
    is_current: bool = False
    """Whether Ekos is on this job, though it has not begun: it goes first."""
    was_cut: bool = False
    """Whether the job under way, with a set start, broke this one off."""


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
    """The target that it interrupts, or that interrupts it, for
    ``"overlaps"``."""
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
    parts: tuple[tuple[datetime, datetime, datetime], ...] = ()
    """For one that is broken off, each of its stretches: when its setup
    begins, when its pictures do and when it ends. Empty when it runs without
    a break."""
    own_s: float | None = None
    """The time of its own pictures, when another target is taken between
    them. `None` when they run without a break."""


def is_due(job: Job, free_at: datetime) -> bool:
    """Say whether Ekos takes a job with a set time before the others.

    Parameters
    ----------
    job : `Job`
        The observation.
    free_at : `datetime`
        When the telescope is free.

    Returns
    -------
    is_due : `bool`
        `True` when the time its setup is to begin is at most
        `EKOS_TIMED_FIRST_S` off, or passed by less than twice that.
    """
    if job.timing != "START_AT" or job.timing_at is None or job.began is not None:
        return False
    left_s = (job.timing_at - free_at).total_seconds() - job.setup_s - job.reserve_s
    return -2 * EKOS_TIMED_FIRST_S < left_s <= EKOS_TIMED_FIRST_S


def place(
    job: Job,
    cursor: datetime,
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
    due = is_due(job, cursor)
    if job.began is not None:
        # Before its first picture the camera is held until the set start, or
        # until full darkness.
        held = job.timing_at if job.timing == "START_AT" else dark_starts
        held = held if job.awaits_first and held is not None and held > cursor else None
        setup_ends = cursor + timedelta(seconds=job.setup_s)
        pictures_start = setup_ends if held is None else max(setup_ends, held)
        end = pictures_start + timedelta(seconds=job.exposures_s)
        kind, at = _problem(job, cursor, end)
        gone = at
        if dark_ends is not None and end > dark_ends:
            kind, at = "after_dawn", dark_ends
        if job.setup_s:
            pictures_from = cursor + timedelta(seconds=job.setup_s)
        else:
            pictures_from = min(job.began + timedelta(seconds=job.setup_done_s), cursor)
        time = RunTime(job.began, end, kind, at, pictures_from=pictures_from)
        if held is not None:
            why = "start_time" if job.timing == "START_AT" else "darkness"
            time = replace(time, wait_kind=why, wait_until=held, pictures_from=held)
        return time, gone or end
    fixed = None
    # The move and alignment come first: a set start and the
    # dark are the times of the first picture.
    setup = timedelta(seconds=job.setup_s)
    if job.timing == "START_AT" and job.timing_at is not None:
        fixed = job.timing_at - setup - timedelta(seconds=job.reserve_s)
    elif job.timing == "FINISH_BY" and job.timing_at is not None:
        fixed = job.timing_at - duration
    earliest = max(cursor, fixed) if fixed else cursor
    # Only a start you set yourself comes before full darkness.
    if dark_starts is not None and job.timing != "START_AT":
        earliest = max(earliest, dark_starts - setup)
    # The exact dark times decide; a sample is up to ten minutes off.
    has_dark = dark_starts is not None and dark_ends is not None
    is_dark_then = has_dark and dark_starts - setup <= earliest < dark_ends
    if due:
        earliest = cursor
    start = _ready(job, earliest, is_running=is_running or job.timing == "START_AT", is_dark=is_dark_then)
    if start is None:
        return None, cursor
    pictures_from = start + setup
    if job.timing == "START_AT" and job.timing_at is not None:
        # Taken early; the pictures still wait for the time that was set.
        pictures_from = max(pictures_from, job.timing_at)
    end = pictures_from + timedelta(seconds=job.exposures_s)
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
        if there is not None and there.target_deg < job.floor_deg:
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
    if dark_starts is not None and pictures_from < dark_starts:
        kind, at, other = "before_dark", dark_starts, None
    elif dark_ends is not None and end > dark_ends:
        kind, at, other = "after_dawn", dark_ends, None
    # A session that runs waits from now; before it, the night starts at dark.
    at_dark = is_first and not is_running and dark_starts is not None
    since = max(cursor, dark_starts - setup) if at_dark else cursor
    gap = start - since
    gap_min = round(gap.total_seconds() / 60.0) if gap >= WAIT_WORTH_SAYING else None
    wait_until = start if wait_kind else None
    if due and pictures_from - (start + setup) >= WAIT_WORTH_SAYING:
        wait_kind, wait_until = "start_time", pictures_from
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
    waiting = list(jobs)
    # By observation id, what a set start breaks off or is broken off by.
    cuts: dict[str, tuple[datetime, str]] = {}
    # By observation id, what a target that was broken off has had so far.
    begun: dict[str, tuple[RunTime, float, list]] = {}
    cursor, previous, is_first = now, "", True
    while waiting:
        when = partial(
            place,
            cursor=cursor,
            is_first=is_first,
            is_running=is_running,
            dark_starts=dark_starts,
            dark_ends=dark_ends,
        )
        index = _next(waiting, previous, when, partial(is_due, free_at=cursor), is_first=is_first)
        if index is None:
            break
        job = waiting[index]
        if is_first and index and job.began is None:
            # The longer first setup goes to the one that is taken first.
            waiting[0], waiting[index] = (
                replace(waiting[0], setup_s=job.setup_s),
                replace(job, setup_s=waiting[0].setup_s),
            )
            job = waiting[index]
        time, after = when(job)
        # What may break it off: one earlier in the plan, and one with a set
        # time wherever it stands.
        others = [*waiting[:index], *(item for item in waiting[index + 1 :] if item.timing == "START_AT")]
        higher = [(other, found) for other in others if (found := when(other)[0]) is not None]
        breaks_at = partial(_breaks_at, free_at=cursor)
        ready = min(higher, key=lambda pair: breaks_at(*pair), default=None)
        is_broken_off = (
            time is not None and ready is not None and max(time.start, cursor) < breaks_at(*ready) < after
        )
        if is_broken_off:
            at = breaks_at(*ready)
            pictures_from = time.pictures_from or time.start
            taken_s = max((at - max(pictures_from, cursor)).total_seconds(), 0.0)
            first, had_s, parts = begun.get(job.observation_id, (time, 0.0, []))
            if job.began is not None:
                had_s += max((cursor - pictures_from).total_seconds(), 0.0)
            if taken_s or job.began is not None:
                begun[job.observation_id] = (
                    first,
                    had_s + taken_s,
                    [*parts, (time.start, pictures_from, at)],
                )
            if ready[0].timing == "START_AT":
                # Both say so: the one cut, and the one that cuts it.
                _mark(cuts, job, ready[0], at)
            waiting[index] = replace(
                job,
                exposures_s=max(job.exposures_s - taken_s, 0.0),
                setup_s=job.setup_s if job.began is None and job.setup_s else ready[0].setup_s,
                reserve_s=0.0,
                began=None,
                timing="SOONEST" if job.timing == "START_AT" else job.timing,
            )
            after = at
        else:
            del waiting[index]
            if time is not None:
                times[job.observation_id] = _joined(begun.pop(job.observation_id, None), time)
        cursor = after
        if time is not None or job.began is not None:
            previous = job.target_id
        is_first = False
    under_way = next((job for job in jobs if job.began is not None and job.timing == "START_AT"), None)
    for job in jobs:
        if job.was_cut and under_way is not None:
            _mark(cuts, job, under_way, under_way.began)
    # One that was broken off and cannot go on ends where it was broken off.
    for key, (first, had_s, parts) in begun.items():
        times[key] = replace(first, end=parts[-1][2], own_s=had_s, parts=tuple(parts))
    for key, (at, other) in cuts.items():
        if key in times:
            times[key] = replace(times[key], problem_kind="overlaps", problem_at=at, problem_target=other)
    return times


def _mark(cuts: dict[str, tuple[datetime, str]], broken: Job, by: Job, at: datetime) -> None:
    """Note that a set start falls into another target's run, on both.

    Parameters
    ----------
    cuts : `dict`
        By observation id, when, and the target of the other one. The first
        cut of an observation stays.
    broken : `Job`
        The one broken off.
    by : `Job`
        The one with the set start.
    at : `datetime`
        When it is broken off.
    """
    if broken.target_id != by.target_id:
        cuts.setdefault(broken.observation_id, (at, by.target_id))
        cuts.setdefault(by.observation_id, (at, broken.target_id))


def _breaks_at(job: Job, found: RunTime, *, free_at: datetime) -> datetime:
    """Say when another job takes over from the one under way.

    Parameters
    ----------
    job : `Job`
        The other job.
    found : `RunTime`
        When it would run if it were next.
    free_at : `datetime`
        When the telescope was free for the one under way.

    Returns
    -------
    at : `datetime`
        For a set start, the moment its setup is to begin: Ekos breaks a job
        off then, also when it would have taken this one early with the
        telescope free. Else when it can start.
    """
    if job.timing != "START_AT" or job.timing_at is None or job.began is not None:
        return found.start
    return max(free_at, job.timing_at - timedelta(seconds=job.setup_s + job.reserve_s))


def _next(
    waiting: Sequence[Job],
    previous: str,
    when: Callable[[Job], tuple[RunTime | None, datetime]],
    due: Callable[[Job], bool],
    *,
    is_first: bool,
) -> int | None:
    """Say which job the telescope takes next.

    Parameters
    ----------
    waiting : `~collections.abc.Sequence` [`Job`]
        The jobs not finished, in the plan's order.
    previous : `str`
        The target taken last.
    when : callable
        Gives when a job would run if it were next.
    due : callable
        Says whether a job's set time is near enough to go first (`is_due`).
    is_first : `bool`
        Whether nothing comes before it.

    Returns
    -------
    index : `int` or `None`
        The one under way; else the next observation of the job just taken;
        else, at first, the one Ekos is on; else the one with the earliest set
        time that is due; else the first in the plan's order, unless a later
        one can start `EARLIER_BY` sooner.
        `None` when none can start.
    """
    for index, job in enumerate(waiting):
        if job.began is not None:
            return index
    for index, job in enumerate(waiting):
        if previous and job.target_id == previous and not job.setup_s:
            return index
    # The one Ekos is on goes first, also when a set start is near.
    for index, job in enumerate(waiting):
        if is_first and job.is_current and when(job)[0]:
            return index
    timed = [(job.timing_at, index) for index, job in enumerate(waiting) if due(job) and when(job)[0]]
    if timed:
        return min(timed)[1]
    best: tuple[int, datetime] | None = None
    for index, job in enumerate(waiting):
        time = when(job)[0]
        if time is None:
            continue
        if best is None or time.start < best[1] - EARLIER_BY:
            best = (index, time.start)
    return None if best is None else best[0]


def _joined(begun: tuple[RunTime, float, list] | None, last: RunTime) -> RunTime:
    """Join what a broken-off target had with its last stretch.

    Returns
    -------
    time : `RunTime`
        `last`, when it ran without a break. Else from its first start to its
        last end.
    """
    if begun is None:
        return last
    first, had_s, parts = begun
    own_s = had_s + (last.end - (last.pictures_from or last.start)).total_seconds()
    return replace(
        first,
        end=last.end,
        problem_kind=last.problem_kind,
        problem_at=last.problem_at,
        problem_target=last.problem_target,
        own_s=own_s,
        parts=(*parts, (last.start, last.pictures_from or last.start, last.end)),
    )


@dataclass(frozen=True)
class Event:
    """One thing the night holds, in running order."""

    kind: str
    """``"setup"``, ``"target"``, ``"gap"``, ``"dark"`` (full darkness with
    nothing planned) or ``"darks"`` (calibration frames)."""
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
    ahead = len(events)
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
        is_setting_up = (
            is_current and not is_waiting and step not in ("imaging", "dithering") and pictures > now
        )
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
        own_s = (time.end - pictures).total_seconds() if time.own_s is None else time.own_s
        if time.parts:
            events.extend(_part_events(key, time.parts, state))
        else:
            events.append(Event("target", state, pictures, time.end, own_s, key))
        last_end = time.end if last_end is None else max(last_end, time.end)
    if any(time.parts for time in times.values()):
        # The stretches of a broken-off target lie around the one that breaks
        # it off. An event with no time stays at the end.
        events[ahead:] = sorted(events[ahead:], key=lambda event: (event.start is None, event.start or now))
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


def _part_events(
    key: str, parts: Sequence[tuple[datetime, datetime, datetime]], first_state: str
) -> list[Event]:
    """Lay out the stretches of an observation that another one breaks off.

    Parameters
    ----------
    key : `str`
        The observation.
    parts : `~collections.abc.Sequence` [`tuple`]
        As `RunTime.parts`.
    first_state : `str`
        The state of the first stretch.

    Returns
    -------
    events : `list` [`Event`]
        A target for each stretch, and a setup before each later one. The
        setup of the first is laid out with the other observations'.
    """
    events: list[Event] = []
    for index, (setup_from, pictures_from, end) in enumerate(parts):
        if index and pictures_from > setup_from:
            length_s = (pictures_from - setup_from).total_seconds()
            events.append(Event("setup", "next", setup_from, pictures_from, length_s, key))
        state = first_state if not index else "next"
        length_s = max((end - pictures_from).total_seconds(), 0.0)
        events.append(Event("target", state, pictures_from, end, length_s, key))
    return events


def _sample(sky: Sequence[SkySample], at: datetime) -> SkySample | None:
    """Give the last sample at or before a moment.

    Returns
    -------
    sample : `SkySample` or `None`
        The sample, or `None` before the first one.
    """
    index = bisect_right(sky, at, key=attrgetter("at"))
    return sky[index - 1] if index else None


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
    # The Sun moves smoothly: every tenth sample finds its lowest.
    lowest = min(sample.sun_deg for sample in job.sky[::10])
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
    for index in range(bisect_left(job.sky, earliest, key=attrgetter("at")), len(job.sky)):
        sample = job.sky[index]
        if not can(sample):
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
