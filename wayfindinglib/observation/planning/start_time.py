"""Purpose: Work out when an observation is to start.

Description: A plan says as soon as possible, not before a time, or done by a
time. `planned_start` turns that into the earliest start, for the run of a
night, whether the app takes the pictures or the telescope does. The start is
when the move, alignment and calibration begin, so that the first picture
comes at the time meant: as soon as possible means the first picture when it
is fully dark, and a set start is the time of the first picture, also in
twilight. To be done by a time never takes pictures before dark; with too
little dark time they begin at dark and end later. The time to be done by is
counted back over what is still to do: the pictures with their
downloads and dithers, and the move, alignment and calibration. It is worked
out each time, so it follows a change of the exposures.

The time of a move, alignment and calibration is what was measured while
nights ran (`shared.run_progress`). Before anything was measured, the usual
times of the practice nights count.
"""

from datetime import datetime, timedelta

from wayfindinglib.models.planning.observation import (
    ObservationPlan,
    ObservationTiming,
    RemainingTime,
)
from wayfindinglib.shared.run_progress import measured_setup_s

__all__ = ["SET_START_RESERVE_S", "measured_setup_s", "planned_start"]

SET_START_RESERVE_S = 60.0
"""Added to the setup expected before a set start, so that one that takes a
little longer does not make the first picture late."""


def planned_start(
    plan: ObservationPlan, remaining: RemainingTime | None, setup_s: float, dusk: datetime | None
) -> datetime | None:
    """Give the moment to begin on an observation, as its plan asks.

    Parameters
    ----------
    plan : `ObservationPlan`
        The plan.
    remaining : `RemainingTime` or `None`
        What is left to take. Only needed to be done by a time.
    setup_s : `float`
        The move, alignment and calibration before the first picture, in
        seconds.
    dusk : `datetime` or `None`
        When the night that is going on, or the next one, is fully dark.
        `None` when the site is not known.

    Returns
    -------
    start : `datetime` or `None`
        When to begin, which is `setup_s` before the first picture. `None`
        for as soon as possible. A moment that has passed means the same.
    """
    setup = timedelta(seconds=setup_s)
    earliest = None if dusk is None else dusk - setup
    if plan.timing == ObservationTiming.SOONEST or plan.timing_at is None:
        return earliest
    if plan.timing == ObservationTiming.START_AT:
        return plan.timing_at - setup
    pictures_s = 0.0 if remaining is None else remaining.time_s
    latest = plan.timing_at - timedelta(seconds=pictures_s + setup_s)
    return latest if earliest is None else max(latest, earliest)
