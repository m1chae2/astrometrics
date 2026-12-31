"""Purpose: Plan the order of a night, or build its schedule.

Description: ``planner.schedules.arrange``. With a schedule, its observations
are put in the order with the least air mass (`analytics.night_schedule`);
nothing is added, removed or changed, and those that do not fit the night go to
the end. Without one, a schedule is built from the user's planned observations
and then the suggestions, taking what fits wholly in the dark. A suggestion put
in this way is the app's choice: taken out unchanged, before it ran, it is a
suggestion again (`schedule_records`).
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING

from astrometricslib.exceptions import AstrometricsError, ConflictError
from wayfindinglib.astronomy.solar_system import is_lost_body
from wayfindinglib.data_access.site_profile_reader import require_observer_location
from wayfindinglib.models.equipment_and_site.site_profile import SiteProfile
from wayfindinglib.models.planning.observation import FrameType, Observation
from wayfindinglib.models.planning.observation_schedule import ObservationSchedule
from wayfindinglib.observation.planning import planning_context, sky_answers
from wayfindinglib.observation.planning.night_schedule import Candidate, Night, best_order
from wayfindinglib.observation.planning.night_window import resolve_night_window
from wayfindinglib.observation.planning.observation_records import query_observations
from wayfindinglib.observation.planning.planning_context import (
    current_night,
    library_target,
    night_text,
    observation_reader,
)
from wayfindinglib.observation.planning.run_times import Job, SkySample
from wayfindinglib.observation.planning.schedule_reading import with_night_times
from wayfindinglib.observation.planning.schedule_records import create_schedule, update_schedule
from wayfindinglib.observation.planning.start_time import measured_setup_s

if TYPE_CHECKING:
    from wayfindinglib.observation.planning.planning_context import PlanningContext

__all__ = ["arrange"]

logger = logging.getLogger(__name__)

_STEP_MINUTES = 10.0
"""The spacing of the altitudes a day is looked at with, as on the cards."""

_MOST_CANDIDATES = 16
"""The most observations a schedule is built from: the user's own, then the
suggestions that lower the noise most."""


def _refuse_during_a_session(context: PlanningContext) -> None:
    """Refuse to change the order of a night that is being taken.

    Raises
    ------
    ConflictError
        While the telescope or the app takes a night.
    """
    if planning_context.session_goes_on(context, context.butler.read_plan()):
        raise ConflictError("A session is running, so the order cannot be changed now.")


def _night_of(context: PlanningContext, night: str) -> Night:
    """Work out the dark hours of a night, as the cards have them.

    Returns
    -------
    night : `Night`
        From now, or from the noon before it when that is still ahead.
    """
    now = planning_context.utc_now()
    if night == current_night(now):
        # Tonight's hours are the ones the cards show.
        cards = with_night_times(
            context, ObservationSchedule(id="", night=night, configuration_id="", status="planned")
        )
        if cards.dark_end_at is not None and cards.dark_end_at > now:
            return Night(max(now, cards.sunset_at or now), cards.dark_start_at, cards.dark_end_at)
    # The noon of the Sun at the telescope, 12 hours before the middle of the
    # night. The clock of this computer may be in another time zone.
    location = require_observer_location(context.config)
    site = SiteProfile(
        id="here",
        name="here",
        latitude_deg=location["latitude"],
        longitude_deg=location["longitude"],
        elevation_m=location["elevation"],
    )
    dusk, dawn = resolve_night_window(site, date.fromisoformat(night))
    noon = (dusk + (dawn - dusk) / 2 - timedelta(hours=12)).replace(tzinfo=UTC)
    dark = _dark_after(context, noon)
    # After that night's darkness has ended, the cards show the next one.
    if "up" in dark and dark["up"] <= now:
        noon += timedelta(days=1)
        dark = _dark_after(context, noon)
    return Night(max(now, noon.astimezone(UTC)), dark.get("down"), dark.get("up"))


def _dark_after(context: PlanningContext, noon: datetime) -> dict[str, datetime]:
    """Read when it gets fully dark and light again after a noon.

    Returns
    -------
    times : `dict` [`str`, `datetime`]
        ``"down"`` when the dark starts and ``"up"`` when it ends.
    """
    report = sky_answers.get_visibility(
        context,
        [{"id": "point", "ra_deg": 0.0, "dec_deg": 0.0}],
        time=noon,
        until=noon + timedelta(hours=24),
        step_min=_STEP_MINUTES,
    )
    events = report.night.sun_events if report.night is not None else []
    return {
        event.going: datetime.fromisoformat(event.time) for event in events if event.event.split()[2] == "-18"
    }


def _lights_s(observation: Observation) -> float:
    """Give the time the light frames still take.

    Returns
    -------
    seconds : `float`
        0 when nothing is left.
    """
    if observation.remaining is None:
        return 0.0
    rows = zip(observation.plan.exposures, observation.remaining.exposures, strict=False)
    return sum(left.time_s for row, left in rows if row.frame_type == FrameType.LIGHT)


def _is_calibration_only(observation: Observation) -> bool:
    """Say whether an observation plans calibration frames and nothing else.

    Returns
    -------
    is_calibration_only : `bool`
        `False` for a plan with no rows.
    """
    rows = observation.plan.exposures
    return bool(rows) and all(row.frame_type != FrameType.LIGHT for row in rows)


def _candidates(
    context: PlanningContext, observations: Sequence[Observation], night: Night
) -> list[Candidate]:
    """Gather what the search needs of each observation that may run.

    Returns
    -------
    candidates : `list` [`Candidate`]
        Those with light frames left and a position.
    """
    usable = []
    targets = {}
    for observation in observations:
        if _lights_s(observation) <= 0 or observation.status not in ("planned", "suggested", "incomplete"):
            continue
        # A moving body with no position we can work out: an old stored one
        # would be wrong.
        if is_lost_body(observation.target_id):
            continue
        try:
            target = library_target(context.astrometrics, observation.target_id)
        except AstrometricsError as error:
            logger.info("%s has no position to schedule: %s", observation.target_id, error.message)
            continue
        if target.sky is not None:
            usable.append(observation)
            targets[observation.target_id] = target
    if not usable:
        return []
    report = sky_answers.get_visibility(
        context,
        list(targets.values()),
        time=night.starts,
        until=night.starts + timedelta(hours=24),
        step_min=_STEP_MINUTES,
        include=["samples"],
    )
    sky = {
        entry.id: [
            SkySample(datetime.fromisoformat(row.time), row.sun_altitude_deg, row.altitude_deg)
            for row in (entry.span.samples if entry.span is not None else None) or []
        ]
        for entry in report.objects
    }
    equipment = context.astrometrics.equipment.get_default()
    telescope = None if equipment is None else equipment.telescope
    limited = telescope is not None and getattr(telescope, "altitude_limits_enabled", False)
    lowest = telescope.min_altitude_deg if limited else None
    logs = getattr(context.config, "get_logs_db_path", None)
    first_s = 0.0 if logs is None else measured_setup_s(logs(), is_first=True)
    later_s = 0.0 if logs is None else measured_setup_s(logs(), is_first=False)
    found = []
    for observation in usable:
        floors = [value for value in (observation.plan.minimum_altitude_deg, lowest) if value is not None]
        job = Job(
            observation_id=observation.id,
            exposures_s=_lights_s(observation),
            floor_deg=max(floors, default=0.0),
            sky=sky.get(targets[observation.target_id].id, []),
            target_id=observation.target_id,
            timing=observation.plan.timing.value,
            timing_at=observation.plan.timing_at,
        )
        found.append(
            Candidate(
                job,
                is_own=observation.status != "suggested",
                first_setup_s=first_s,
                later_setup_s=later_s,
                ceiling_deg=telescope.max_altitude_deg if limited else 90.0,
            )
        )
    return found


def _ordered(
    context: PlanningContext, observations: Sequence[Observation], night: Night, *, keep_all: bool = False
) -> tuple[list[Observation], list[Observation]]:
    """Put observations in the best order.

    Returns
    -------
    placed : `list` [`Observation`]
        Those that fit, in running order.
    others : `list` [`Observation`]
        The rest, in the order they were given.
    """
    candidates = _candidates(context, observations, night)
    by_id = {observation.id: observation for observation in observations}
    order = best_order(candidates, night, keep_all=keep_all)
    placed = [by_id[candidates[index].job.observation_id] for index in order]
    taken = {observation.id for observation in placed}
    return placed, [observation for observation in observations if observation.id not in taken]


def _to_build_from(context: PlanningContext) -> list[Observation]:
    """List what a new schedule is built from.

    Returns
    -------
    observations : `list` [`Observation`]
        The user's planned observations that have no night, then suggestions
        for other targets.
    """
    own = [
        observation
        for observation in query_observations(context, status="planned")
        if observation.night is None and observation.plan.exposures
    ]
    wanted = {observation.target_id for observation in own}
    suggested = [
        observation
        for observation in query_observations(context, status="suggested", order_by="gain")
        if observation.target_id not in wanted and observation.plan.exposures
    ]
    return [*own, *suggested][:_MOST_CANDIDATES]


def arrange(
    context: PlanningContext, schedule: ObservationSchedule | None = None, night: str | date | None = None
) -> ObservationSchedule:
    """Sort a night's schedule for the least air mass, or build one.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    schedule : `ObservationSchedule`, optional
        The schedule to sort. The night's own one when omitted.
    night : `str` or `datetime.date`, optional
        The observing night, when no schedule is given. Tonight when omitted.

    Returns
    -------
    schedule : `ObservationSchedule`
        The stored schedule.

    Notes
    -----
    Raises `ConflictError` while a session runs.
    """
    _refuse_during_a_session(context)
    if schedule is None:
        wanted = current_night(planning_context.utc_now()) if night is None else night_text(night)
        reader = observation_reader(context)
        stored = reader.records.schedule_for_night(wanted)
        schedule = None if stored is None else reader.read_schedule(stored)
    else:
        wanted = schedule.night
    dark = _night_of(context, wanted)
    # A night that holds only darks is filled like an empty one.
    if schedule is not None and not all(map(_is_calibration_only, schedule.observations)):
        members = list(schedule.observations)
        done = [item for item in members if _lights_s(item) <= 0]
        left = [item for item in members if _lights_s(item) > 0]
        placed, others = _ordered(context, left, dark, keep_all=True)
        order = [*done, *placed, *others]
        if [item.id for item in order] == [item.id for item in members]:
            return with_night_times(context, schedule)
        return update_schedule(context, schedule, {"observations": order})
    placed, _others = _ordered(context, _to_build_from(context), dark)
    if schedule is None:
        return create_schedule(context, wanted, placed, is_picked_by_app=True)
    if not placed:
        return with_night_times(context, schedule)
    return update_schedule(
        context, schedule, {"observations": [*schedule.observations, *placed]}, is_picked_by_app=True
    )
