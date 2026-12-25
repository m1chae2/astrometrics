"""Purpose: Plan the order of a night, or build its package.

Description: ``planner.packages.schedule``. With a package, its observations
are put in the order with the least air mass (`analytics.night_schedule`);
nothing is added, removed or changed, and those that do not fit the night go to
the end. Without one, a package is built from the user's planned observations
and then the suggestions, taking what fits wholly in the dark.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING

from astrometricslib.exceptions import AstrometricsError, ConflictError
from wayfindinglib.analytics.frame_sharing import run_is_live
from wayfindinglib.analytics.night_schedule import Candidate, Night, best_order
from wayfindinglib.analytics.night_window import resolve_night_window
from wayfindinglib.analytics.run_times import Job, SkySample
from wayfindinglib.analytics.start_time import measured_setup_s
from wayfindinglib.data_access.site_profile_reader import resolve_site_location
from wayfindinglib.models.equipment_and_site.site_profile import SiteProfile
from wayfindinglib.models.planning.observation import FrameType, Observation
from wayfindinglib.tasks.planning_tasks import planning_context, sky_answers
from wayfindinglib.tasks.planning_tasks.observation_records import query_observations
from wayfindinglib.tasks.planning_tasks.package_records import create_package, update_package
from wayfindinglib.tasks.planning_tasks.planning_context import (
    current_night,
    library_target,
    night_text,
    observation_reader,
)

if TYPE_CHECKING:
    from wayfindinglib.models.planning.observation_package import ObservationPackage
    from wayfindinglib.tasks.planning_tasks.planning_context import PlanningContext

__all__ = ["schedule"]

logger = logging.getLogger(__name__)

_STEP_MINUTES = 10.0
"""The spacing of the altitudes a day is looked at with, as on the cards."""

_MOST_CANDIDATES = 16
"""The most observations a package is built from: the user's own, then the
suggestions that lower the noise most."""


def _refuse_during_a_session(context: PlanningContext) -> None:
    """Refuse to change the order of a night that is being taken.

    Raises
    ------
    ConflictError
        While the telescope or the app takes a night.
    """
    night = context.telescope_night()
    is_on_telescope = night is not None and bool(night.current_target_id or night.frames)
    is_in_app = any(
        run_is_live(run)
        for item in context.butler.read_plan().observations.values()
        for run in item.runs
        if run.is_open
    )
    if is_on_telescope or is_in_app:
        raise ConflictError("A session is running, so the order cannot be changed now.")


def _night_of(context: PlanningContext, night: str) -> Night:
    """Work out the dark hours of a night, as the cards have them.

    Returns
    -------
    night : `Night`
        From now, or from the noon before it when that is still ahead.
    """
    now = planning_context.utc_now()
    # The noon of the Sun at the telescope, 12 hours before the middle of the
    # night. The clock of this computer may be in another time zone.
    location = resolve_site_location(context.config)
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
    """List what a new package is built from.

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


def schedule(
    context: PlanningContext, package: ObservationPackage | None = None, night: str | date | None = None
) -> ObservationPackage:
    """Sort a night's package for the least air mass, or build one.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    package : `ObservationPackage`, optional
        The package to sort. The night's own one when omitted.
    night : `str` or `datetime.date`, optional
        The observing night, when no package is given. Tonight when omitted.

    Returns
    -------
    package : `ObservationPackage`
        The stored package.

    Notes
    -----
    Raises `ConflictError` while a session runs.
    """
    _refuse_during_a_session(context)
    if package is None:
        wanted = current_night(planning_context.utc_now()) if night is None else night_text(night)
        reader = observation_reader(context)
        stored = reader.records.package_for_night(wanted)
        package = None if stored is None else reader.read_package(stored)
    else:
        wanted = package.night
    dark = _night_of(context, wanted)
    if package is not None and package.observations:
        members = list(package.observations)
        done = [item for item in members if _lights_s(item) <= 0]
        left = [item for item in members if _lights_s(item) > 0]
        placed, others = _ordered(context, left, dark, keep_all=True)
        order = [*done, *placed, *others]
        if [item.id for item in order] == [item.id for item in members]:
            return package
        return update_package(context, package, {"observations": order})
    placed, _others = _ordered(context, _to_build_from(context), dark)
    if package is None:
        return create_package(context, wanted, placed)
    if not placed:
        return package
    return update_package(context, package, {"observations": placed})
