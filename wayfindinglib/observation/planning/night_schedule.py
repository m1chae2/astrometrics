"""Purpose: Put the observations of a night in the best order.

Description: Looking through less air gives a better picture, so the order
with the least air mass wins: the air mass of each target over its own run,
weighted by its exposure. Time in which the telescope only waits inside the
dark counts as if it were taken at air mass `IDLE_AIRMASS`, so that it does
not wait an hour for a slightly higher target.

Which observations are taken and in which order are chosen together. Each
one that is taken costs its air mass for its exposure, and saves the time it
fills at `IDLE_AIRMASS`, so one that looks through more air than that is left
out. The user's own observations are worth `OWN_PREFERENCE` of air mass more,
which only decides between about equal nights. A time that the user set (start
at, finish by) is kept, and the others go around it. Only what runs wholly
inside full darkness and the altitude limits is placed.

As on the cards, each observation starts as soon as it can after the one
before it; the telescope never waits for a target to climb higher. The search
covers every set and order: from each moment of a grid of `_SLOT` steps and
each set already taken, the best that can still follow is worked out from the
end of the night backwards.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

import numpy as np

from astrometricslib.parameters import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
    resolve_parameter,
)
from wayfindinglib.observation.planning.run_times import Job, RunTime, place
from wayfindinglib.shared.sky_geometry import airmass_from_altitude

__all__ = ["IDLE_AIRMASS", "OWN_PREFERENCE", "Candidate", "Night", "best_order", "mean_airmass"]

IDLE_AIRMASS = TunedParameter(
    name="wayfinding.idle_time_air_mass",
    default=2.0,
    unit="air mass",
    description="A second of waiting in the dark counts as a second taken at this air mass.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
)
"""Air mass 2 is 30 degrees above the horizon. A chosen value."""

OWN_PREFERENCE = TunedParameter(
    name="wayfinding.own_observation_air_mass",
    default=0.05,
    unit="air mass",
    description="How much air mass one of the user's own observations is worth more than a suggestion.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
)
"""Small, so that it decides only between about equal nights. A chosen
value."""

_SLOT = timedelta(minutes=5)
"""The steps of the night that the search looks at."""

_KEEP = 1000.0
"""Per second of exposure: what taking one more observation is worth when
sorting, far above any difference of air mass."""

_HORIZON_AIRMASS = 40.0
"""Stands for a target at or below the horizon."""

_AIRMASS_STEP = timedelta(minutes=5)
"""How often the altitude of a run is looked at."""


@dataclass(frozen=True)
class Candidate:
    """One observation that may be placed."""

    job: Job
    """With no setup time: it depends on the place in the order."""
    is_own: bool = True
    first_setup_s: float = 0.0
    later_setup_s: float = 0.0
    ceiling_deg: float = 90.0


@dataclass(frozen=True)
class Night:
    """The night being filled."""

    starts: datetime
    """From when the telescope is free."""
    dark_starts: datetime | None
    dark_ends: datetime | None


@dataclass(frozen=True)
class _State:
    """An order and what it gives."""

    order: tuple[int, ...]
    cursor: datetime
    fixed: int = 0
    total_s: float = 0.0
    cost: float = 0.0
    airmass_s: float = 0.0


def _airmass_over(job: Job, start: datetime, end: datetime) -> float:
    """Give the mean air mass of a target between two times.

    Returns
    -------
    airmass : `float`
        From the altitudes, taken along a straight line between samples.
    """
    if not job.sky:
        return 1.0
    values = []
    moment = start
    index = 0
    while True:
        while index + 1 < len(job.sky) and job.sky[index + 1].at <= moment:
            index += 1
        low = job.sky[index]
        high = job.sky[min(index + 1, len(job.sky) - 1)]
        span = (high.at - low.at).total_seconds()
        part = 0.0 if span <= 0 else min(max((moment - low.at).total_seconds() / span, 0.0), 1.0)
        altitude = low.target_deg + (high.target_deg - low.target_deg) * part
        values.append(airmass_from_altitude(altitude) or _HORIZON_AIRMASS)
        if moment >= end:
            break
        moment = min(moment + _AIRMASS_STEP, end)
    return sum(values) / len(values)


def _take(
    candidate: Candidate, cursor: datetime, previous: str, setup_s: float, night: Night
) -> tuple[RunTime, datetime, float] | None:
    """Place one observation at a moment, by the rules of the cards.

    Returns
    -------
    taken : `tuple` or `None`
        Its times, when the telescope is free after it, and its air mass.
        `None` when it does not fit wholly there.
    """
    job = replace(candidate.job, setup_s=setup_s)
    time, after = place(
        job,
        cursor,
        is_first=not previous,
        is_running=False,
        dark_starts=night.dark_starts,
        dark_ends=night.dark_ends,
    )
    if time is None:
        return None
    # Behind another target, a set start has to be in time for its setup.
    if previous and job.timing == "START_AT" and job.timing_at is not None:
        if cursor > job.timing_at - timedelta(seconds=job.setup_s):
            return None
    # A start the user set may be in twilight; nothing else may go wrong.
    is_early_by_choice = time.problem_kind == "before_dark" and job.timing == "START_AT"
    if time.problem_kind is not None and not is_early_by_choice:
        return None
    if night.dark_ends is not None and time.end > night.dark_ends:
        return None
    if candidate.ceiling_deg < 90.0 and any(
        time.start <= sample.at <= time.end and sample.target_deg > candidate.ceiling_deg
        for sample in job.sky
    ):
        return None
    return time, after, _airmass_over(job, time.start + timedelta(seconds=setup_s), time.end)


def _cost(candidate: Candidate, setup_s: float, airmass: float) -> float:
    """Give what taking an observation costs; below zero it is worth taking.

    Returns
    -------
    cost : `float`
        Air mass seconds, less the time it fills at `IDLE_AIRMASS`.
    """
    exposure_s = candidate.job.exposures_s
    preference = resolve_parameter(OWN_PREFERENCE).value if candidate.is_own else 0.0
    idle = resolve_parameter(IDLE_AIRMASS).value
    return exposure_s * (airmass - preference) - idle * (exposure_s + setup_s)


def _add(
    state: _State, index: int, candidates: Sequence[Candidate], night: Night
) -> tuple[_State, RunTime] | None:
    """Place one more observation after an order.

    Returns
    -------
    added : `tuple` [`_State`, `RunTime`] or `None`
        `None` when it does not fit wholly there.
    """
    candidate = candidates[index]
    previous = candidates[state.order[-1]].job.target_id if state.order else ""
    setup_s = candidate.later_setup_s if state.order else candidate.first_setup_s
    # Observations of one target in a row are one job, set up once.
    if previous == candidate.job.target_id:
        setup_s = 0.0
    taken = _take(candidate, state.cursor, previous, setup_s, night)
    if taken is None:
        return None
    time, after, airmass = taken
    exposure_s = candidate.job.exposures_s
    added = _State(
        order=(*state.order, index),
        cursor=after,
        fixed=state.fixed + (candidate.job.timing != "SOONEST"),
        total_s=state.total_s + exposure_s,
        cost=state.cost + _cost(candidate, setup_s, airmass),
        airmass_s=state.airmass_s + exposure_s * airmass,
    )
    return added, time


def _follow(order: Sequence[int], candidates: Sequence[Candidate], night: Night) -> _State | None:
    """Work out a whole order.

    Returns
    -------
    state : `_State` or `None`
        `None` when one of them does not fit.
    """
    state = _State((), night.starts)
    for index in order:
        added = _add(state, index, candidates, night)
        if added is None:
            return None
        state = added[0]
    return state


def best_order(candidates: Sequence[Candidate], night: Night, *, keep_all: bool = False) -> list[int]:
    """Give the best observations of the night, in running order.

    Parameters
    ----------
    candidates : `~collections.abc.Sequence` [`Candidate`]
        What may be taken.
    night : `Night`
        The night.
    keep_all : `bool`, optional
        Take as much of them as fits, whatever the air mass: they are the
        user's schedule, which is only sorted.

    Returns
    -------
    order : `list` [`int`]
        The places in `candidates` of those taken.
    """
    if not candidates:
        return []
    fixed = [item.job.timing_at for item in candidates if item.job.timing != "SOONEST"]
    # The move to the first one may come before the dark.
    setup = timedelta(seconds=max(item.first_setup_s for item in candidates))
    origin = night.dark_starts or night.starts
    origin = max(night.starts, min([origin, *(moment for moment in fixed if moment is not None)]) - setup)
    end = night.dark_ends or origin + timedelta(hours=12)
    slots = max(int((end - origin) / _SLOT) + 1, 1)
    by_id = sorted(range(len(candidates)), key=lambda index: candidates[index].job.observation_id)

    def step(index: int, moment: datetime, previous: str, setup_s: float) -> tuple[float, int] | None:
        """Give what one observation costs from a moment, and the next slot.

        Returns
        -------
        step : `tuple` [`float`, `int`] or `None`
            `None` when it does not fit there.
        """
        candidate = candidates[index]
        taken = _take(candidate, moment, previous, setup_s, night)
        if taken is None:
            return None
        _time, after, airmass = taken
        cost = _cost(candidate, setup_s, airmass)
        if candidate.job.timing != "SOONEST":
            cost -= _KEEP * _KEEP
        if keep_all:
            cost -= _KEEP * candidate.job.exposures_s
        return cost, min(int(-(-(after - origin) // _SLOT)), slots)

    masks = np.arange(1 << len(candidates))
    best = np.zeros((slots + 1, masks.size))
    choice = np.full((slots + 1, masks.size), -1, dtype=np.int8)
    ahead: dict[tuple[int, int], int] = {}
    for slot in range(slots - 1, -1, -1):
        for index in by_id:
            found = step(index, origin + slot * _SLOT, "before", candidates[index].later_setup_s)
            if found is None:
                continue
            cost, following = found
            following = max(following, slot + 1)
            ahead[slot, index] = following
            free = masks[(masks >> index) & 1 == 0]
            value = cost + best[following][free | (1 << index)]
            better = value < best[slot][free]
            best[slot][free[better]] = value[better]
            choice[slot][free[better]] = index
    # The first one of the night has a longer setup.
    first_value, first, slot = 0.0, -1, 0
    for index in by_id:
        found = step(index, origin, "", candidates[index].first_setup_s)
        if found is not None and found[0] + best[found[1]][1 << index] < first_value:
            first_value, first, slot = found[0] + best[found[1]][1 << index], index, found[1]
    order: list[int] = []
    taken_mask = 0
    index = first
    while index >= 0:
        order.append(index)
        taken_mask |= 1 << index
        index = int(choice[slot][taken_mask])
        if index >= 0:
            slot = ahead[slot, index]
    # The grid rounds each end up; the exact times decide what stays, and what
    # that rounding left no room for is then tried.
    kept: list[int] = []
    for index in order:
        if _follow([*kept, index], candidates, night) is not None:
            kept.append(index)
    return _improved(kept, candidates, night, by_id, keep_all=keep_all)


def _improved(
    order: list[int], candidates: Sequence[Candidate], night: Night, by_id: Sequence[int], *, keep_all: bool
) -> list[int]:
    """Better an order by one change at a time, with exact times.

    One more is put in anywhere, two are swapped, one is moved or one is
    replaced, for as long as that lowers the cost.

    Returns
    -------
    order : `list` [`int`]
        The order that no single change betters.
    """

    def rank(state: _State) -> tuple[int, float, float]:
        """Give what orders are compared by; the smallest is best.

        Returns
        -------
        rank : `tuple`
            Set times kept, exposure when sorting, and cost.
        """
        return (-state.fixed, -state.total_s if keep_all else 0.0, state.cost)

    # Changed orders share their beginnings, which are worked out once.
    known: dict[tuple[int, ...], _State | None] = {(): _State((), night.starts)}

    def follow(wanted: tuple[int, ...]) -> _State | None:
        """Work out a whole order, from the longest beginning already known.

        Returns
        -------
        state : `_State` or `None`
            `None` when one of them does not fit.
        """
        if wanted not in known:
            before = follow(wanted[:-1])
            added = None if before is None else _add(before, wanted[-1], candidates, night)
            known[wanted] = None if added is None else added[0]
        return known[wanted]

    best = follow(tuple(order)) or _State((), night.starts)
    while True:
        held = best.order
        outside = [index for index in by_id if index not in held]
        changes = [(*held[:at], index, *held[at:]) for index in outside for at in range(len(held) + 1)]
        changes += [(*held[:at], index, *held[at + 1 :]) for index in outside for at in range(len(held))]
        changes += [
            tuple(held[second if at == first else first if at == second else at] for at in range(len(held)))
            for first in range(len(held))
            for second in range(first + 1, len(held))
        ]
        changes += [
            (*rest[:to], held[source], *rest[to:])
            for source in range(len(held))
            for rest in [held[:source] + held[source + 1 :]]
            for to in range(len(held))
            if to != source
        ]
        found = best
        for change in changes:
            state = follow(change)
            # A second of air mass is not worth a change.
            if state is not None and rank(state) < (*rank(found)[:2], found.cost - 1.0):
                found = state
        if found is best:
            return list(best.order)
        best = found


def mean_airmass(order: Sequence[int], candidates: Sequence[Candidate], night: Night) -> float | None:
    """Give the exposure-weighted mean air mass of an order.

    Parameters
    ----------
    order : `~collections.abc.Sequence` [`int`]
        Places in `candidates`.
    candidates : `~collections.abc.Sequence` [`Candidate`]
        The observations.
    night : `Night`
        The night.

    Returns
    -------
    airmass : `float` or `None`
        `None` when the order does not fit, or takes nothing.
    """
    state = _follow(order, candidates, night)
    if state is None or state.total_s <= 0:
        return None
    return state.airmass_s / state.total_s
