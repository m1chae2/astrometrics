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

The time of a move, alignment and calibration is what the backend measured
while sessions ran and keeps beside the logs. Before anything was measured,
the usual times of the practice nights count.
"""

import json
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median

from astrometricslib.parameters import HardcodedKind, ParameterRole, ParameterSource, TunedParameter
from wayfindinglib.models.planning.observation import (
    ObservationPlan,
    ObservationTiming,
    RemainingTime,
)

__all__ = ["measured_setup_s", "planned_start"]

_SETUP_FILE = "session_setup_times.json"
"""The file of measured setup times, in the folder of the logs database."""

FIRST_SETUP_S = TunedParameter(
    name="wayfinding.first_target_setup_time",
    default=540.0,
    unit="s",
    description="Time to slew, align, calibrate and guide on the night's first target before one was timed.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
)
"""About 9 minutes in the simulated practice nights of December 2026. The
first measured session replaces it."""

LATER_SETUP_S = TunedParameter(
    name="wayfinding.later_target_setup_time",
    default=300.0,
    unit="s",
    description="Time to slew, align and guide on a later target before one was timed.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
)
"""It took 3 to 5 minutes in the simulated practice nights of December 2026.
The longest is used, so that a plan leaves room. The first measured session
replaces it."""


def measured_setup_s(logs_db_path: str, *, is_first: bool) -> float:
    """Give the usual time from a target's first move to its first picture.

    Parameters
    ----------
    logs_db_path : `str`
        The logs database, whose folder holds the measurements.
    is_first : `bool`
        Whether it is the night's first target, which also calibrates the
        guider.

    Returns
    -------
    setup_s : `float`
        The median of the measurements, in seconds, or the usual time without
        any.
    """
    usual_s = float((FIRST_SETUP_S if is_first else LATER_SETUP_S).default)
    try:
        stored = json.loads((Path(logs_db_path).parent / _SETUP_FILE).read_text(encoding="utf-8"))
        first = [float(value) for value in stored["first"]]
        later = [float(value) for value in stored["later"]]
    except OSError, ValueError, KeyError, TypeError:
        return usual_s
    samples = (first or later) if is_first else (later or first)
    return float(median(samples)) if samples else usual_s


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
