"""Purpose: Read and change the stored observations.

Description: The owner functions behind ``wayfinder.planner.observations``. An
observation is one target, planned and captured.

* `get_observation` and `query_observations` read. The frames, the counts and
  the status are worked out on each read.
* `create_observation` plans a target. `update_observation` changes the plan
  or the status, and `delete_observation` removes one.

A plan is fixed once it has pictures: a changed plan would move frames between
two observations of the same target. To take more, the target is planned
again. Every change checks the revision the caller last read.
"""

import logging
import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from functools import partial
from typing import Any

from astropy.time import Time
from pydantic import ValidationError

from astrometricslib import ObservatoryConfiguration, Target
from astrometricslib.arguments import Page, TimeInput, check_choice, check_limit, to_epoch_seconds
from astrometricslib.exceptions import (
    AstrometricsError,
    ConflictError,
    InvalidArgumentError,
    NotFoundError,
)
from wayfindinglib.astronomy.coordinate_transforms import earth_location
from wayfindinglib.astronomy.solar_position import solar_altitude_deg
from wayfindinglib.data_access import plan_store
from wayfindinglib.data_access.site_profile_reader import require_observer_location
from wayfindinglib.data_access.telescope_options import available_filters
from wayfindinglib.drivers.butler import PlanRecords
from wayfindinglib.models.planning.delete_result import DeleteResult
from wayfindinglib.models.planning.framing import Framing
from wayfindinglib.models.planning.observation import (
    DitherConfig,
    ExposureRequest,
    Observation,
    ObservationPlan,
    ObservationTiming,
)
from wayfindinglib.models.planning.stored_plan import StoredObservation
from wayfindinglib.observation.planning import planning_context
from wayfindinglib.observation.planning.planning_context import (
    PlanningContext,
    fold_target_id,
    night_text,
    observation_reader,
    refuse_change_of_tonight,
)
from wayfindinglib.shared.data_versions import one_reading
from wayfindinglib.shared.observation_reading import ObservationReader

__all__ = [
    "OBSERVATION_ORDERS",
    "STATUSES",
    "accept_suggestion",
    "check_revision",
    "create_observation",
    "delete_observation",
    "get_observation",
    "query_observations",
    "update_observation",
    "wanted_dates",
    "wanted_statuses",
]

STATUSES = ("suggested", "dismissed", "planned", "running", "complete", "incomplete")
"""Every status of an observation or a schedule."""

OBSERVATION_ORDERS = ("newest", "time", "gain")
"""What `query_observations` can order by."""

logger = logging.getLogger(__name__)

PLAN_FIELDS = ("exposures", "dither", "minimum_altitude_deg", "timing", "timing_at", "framing")
"""The parts of the plan that `update_observation` changes."""

UPDATE_FIELDS = (*PLAN_FIELDS, "configuration", "notes", "status")
"""Everything that `update_observation` changes."""


def wanted_statuses(status: str | Sequence[str] | None) -> set[str] | None:
    """Read a status filter.

    Parameters
    ----------
    status : `str`, `~collections.abc.Sequence` [`str`] or `None`
        One status, several, or `None` for all.

    Returns
    -------
    statuses : `set` [`str`] or `None`
        The statuses to keep, or `None` for all.

    Notes
    -----
    Raises `InvalidArgumentError` for a word that is not a status.
    """
    if status is None:
        return None
    statuses = [status] if isinstance(status, str) else list(status)
    for word in statuses:
        check_choice("status", word, STATUSES)
    return set(statuses)


def wanted_dates(since: TimeInput | None, until: TimeInput | None) -> tuple[str | None, str | None]:
    """Read a time range as the nights it covers.

    Parameters
    ----------
    since, until : `TimeInput` or `None`
        The range. A time with no zone means UTC.

    Returns
    -------
    first, last : `str` or `None`
        The first and last night to keep, as UTC dates.
    """
    first, last = (
        None if seconds is None else datetime.fromtimestamp(seconds, UTC).strftime("%Y-%m-%d")
        for seconds in (to_epoch_seconds(since, "since"), to_epoch_seconds(until, "until"))
    )
    return first, last


def check_revision(kind: str, stored: int, given: int) -> None:
    """Refuse a change that was made from an older copy.

    Parameters
    ----------
    kind : `str`
        ``"observation"`` or ``"schedule"``, for the message.
    stored : `int`
        The stored revision.
    given : `int`
        The revision the caller last read.

    Raises
    ------
    ConflictError
        If they differ. ``details["current_revision"]`` is the stored one.
    """
    if stored != given:
        raise ConflictError(
            f"This {kind} changed since you read it. Read it again and redo the change.",
            details={"current_revision": stored, "expected_revision": given},
        )


def _stored(records: PlanRecords, observation: Observation) -> StoredObservation:
    """Find the stored copy of an observation and check its revision.

    Parameters
    ----------
    records : `PlanRecords`
        The stored records.
    observation : `Observation`
        The observation as the caller last read it.

    Returns
    -------
    stored : `StoredObservation`
        The stored copy.

    Raises
    ------
    NotFoundError
        If it is no longer stored.
    """
    stored = records.observations.get(observation.id)
    if stored is None:
        raise NotFoundError(f"No observation {observation.id!r}.", details={"observation_id": observation.id})
    check_revision("observation", stored.revision, observation.revision)
    return stored


def get_observation(context: PlanningContext, observation_id: str) -> Observation | None:
    """Read one observation.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    observation_id : `str`
        Its id.

    Returns
    -------
    observation : `Observation` or `None`
        The observation, or `None` when none has that id.
    """
    reader = observation_reader(context)
    stored = reader.records.observations.get(observation_id)
    return None if stored is None else reader.read(stored)


def _night_order(observation: StoredObservation) -> tuple[str, datetime]:
    """Give the key that puts stored observations in order of time.

    Parameters
    ----------
    observation : `StoredObservation`
        The observation.

    Returns
    -------
    key : `tuple`
        Its night, or the day it was made when it has none, then the moment
        it was made.
    """
    return observation.night or observation.created_at.strftime("%Y-%m-%d"), observation.created_at


def query_observations(
    context: PlanningContext,
    target: Target | None = None,
    night: str | date | None = None,
    status: str | Sequence[str] | None = None,
    since: TimeInput | None = None,
    until: TimeInput | None = None,
    order_by: str | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> Page[Observation]:
    """List observations.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    target : `Target`, optional
        Only this target's.
    night : `str` or `datetime.date`, optional
        Only those of this night.
    status : `str` or `~collections.abc.Sequence` [`str`], optional
        Only these statuses.
    since, until : `TimeInput`, optional
        Only nights in this range. One with no night counts by the day it was
        made.
    order_by : `str`, optional
        ``"newest"`` (the default), ``"time"`` (as they were taken) or
        ``"gain"`` (what an hour gains most first).
    limit : `int`, optional
        The most to return. `None` returns every match.
    offset : `int`, optional
        How many matches to skip.

    Returns
    -------
    observations : `Page` [`Observation`]
        The matching observations.
    """
    statuses = wanted_statuses(status)
    order = "newest" if order_by is None else order_by
    check_choice("order_by", order, OBSERVATION_ORDERS)
    check_limit(limit, 0, None)
    check_limit(offset, 0, None, name="offset", allow_none=False)
    first, last = wanted_dates(since, until)
    wanted_night = None if night is None else night_text(night)
    wanted_target = None if target is None else fold_target_id(target.id)
    statuses_key = None if statuses is None else tuple(sorted(statuses))
    key = ("observations", wanted_target, wanted_night, statuses_key, first, last, order, limit, offset)
    page = context.read_cache.get_or_build(
        key,
        partial(planning_context.plan_version, context),
        partial(
            _read_matching, context, wanted_target, wanted_night, statuses, first, last, order, limit, offset
        ),
        copy_result=False,
    )
    return planning_context.own_page(page)


def _read_matching(
    context: PlanningContext,
    wanted_target: str | None,
    wanted_night: str | None,
    statuses: set[str] | None,
    first: str | None,
    last: str | None,
    order: str,
    limit: int | None,
    offset: int,
) -> Page[Observation]:
    """Read the observations that `query_observations` asks for.

    Returns
    -------
    observations : `Page` [`Observation`]
        The matching observations.
    """
    with one_reading():
        return _select(
            observation_reader(context),
            wanted_target,
            wanted_night,
            statuses,
            first,
            last,
            order,
            limit,
            offset,
        )


def _select(
    reader: ObservationReader,
    wanted_target: str | None,
    wanted_night: str | None,
    statuses: set[str] | None,
    first: str | None,
    last: str | None,
    order: str,
    limit: int | None,
    offset: int,
) -> Page[Observation]:
    """Choose and read the observations that match.

    Returns
    -------
    observations : `Page` [`Observation`]
        The matching observations.
    """
    found = [
        item
        for item in reader.records.observations.values()
        if (wanted_target is None or fold_target_id(item.target_id) == wanted_target)
        and (wanted_night is None or item.night == wanted_night)
        and (first is None or _night_order(item)[0] >= first)
        and (last is None or _night_order(item)[0] <= last)
        and (statuses is None or reader.possible_statuses(item) & statuses)
    ]
    # Reading the frames is the slow part. Only the ones whose status is not
    # certain are read to filter, and only the page asked for is read whole.
    if statuses is not None:
        found = [
            item
            for item in found
            if reader.possible_statuses(item) <= statuses or reader.read(item).status in statuses
        ]
    found.sort(key=_night_order, reverse=order == "newest")
    if order == "newest":
        page = Page.of(found, offset=offset, limit=limit)
        return Page(
            items=[reader.read(item) for item in page.items], total=page.total, next_offset=page.next_offset
        )
    observations = [reader.read(item) for item in found]
    if order == "time":
        observations.sort(
            key=lambda item: item.captured.started_at if item.captured is not None else item.created_at
        )
    else:
        observations.sort(
            key=lambda item: (
                -1.0
                if item.suggestion is None or item.suggestion.noise_reduction_per_hour is None
                else item.suggestion.noise_reduction_per_hour
            ),
            reverse=True,
        )
    return Page.of(observations, offset=offset, limit=limit)


def _plan(values: dict[str, Any]) -> ObservationPlan:
    """Build a plan, turning a bad value into the library's own error.

    Parameters
    ----------
    values : `dict` [`str`, `Any`]
        The plan's fields.

    Returns
    -------
    plan : `ObservationPlan`
        The plan. A time with no zone is taken as UTC.

    Raises
    ------
    InvalidArgumentError
        If a value is not valid.
    """
    try:
        timing = ObservationTiming(values.get("timing") or ObservationTiming.SOONEST)
    except ValueError as error:
        choices = ", ".join(item.value for item in ObservationTiming)
        raise InvalidArgumentError(f"timing takes one of: {choices}.") from error
    at = values.get("timing_at")
    if at is not None:
        at = datetime.fromtimestamp(to_epoch_seconds(at, "timing_at") or 0, UTC)
    if timing == ObservationTiming.SOONEST and at is not None:
        raise InvalidArgumentError("A time cannot be given with the soonest start.")
    if timing != ObservationTiming.SOONEST and at is None:
        raise InvalidArgumentError("Give the time to start at or to finish by.")
    values = {**values, "timing": timing, "timing_at": at}
    try:
        plan = ObservationPlan.model_validate(values)
    except ValidationError as error:
        raise InvalidArgumentError(
            "A value of the plan is not valid.", details={"error": str(error)}
        ) from error
    if any(row.exposure_s is None for row in plan.exposures):
        raise InvalidArgumentError(
            "Give every row of an observation an exposure. A flat or bias row without one belongs to the "
            "night's own calibration (planner.schedules.update)."
        )
    return plan


#: Ten minutes either side of a time still counts as dark enough to choose it.
_NEAR = timedelta(minutes=10)


def _refuse_time_outside_the_night(context: PlanningContext, moment: datetime) -> None:
    """Refuse a fixed time that has passed or is not in the night.

    Raises
    ------
    InvalidArgumentError
        If the time has passed, or the Sun is up then. A time the sky cannot
        be worked out for is taken as it is.
    """
    if moment <= planning_context.utc_now():
        raise InvalidArgumentError("That time has passed.")
    try:
        site = require_observer_location(context.config)
        location = earth_location(site["latitude"], site["longitude"], site["elevation"])
        # A time in twilight is yours to choose; only daylight is refused.
        is_day = all(
            solar_altitude_deg(location, Time(moment + offset)) > 0.0
            for offset in (-_NEAR, timedelta(0), _NEAR)
        )
    except (AstrometricsError, OSError, ValueError, KeyError) as error:
        logger.debug("The sky at %s could not be worked out: %s", moment, error)
        return
    if is_day:
        raise InvalidArgumentError("That time is not in tonight's dark hours.")


def _refuse_missing_filters(context: PlanningContext, exposures: Sequence[ExposureRequest]) -> None:
    """Refuse exposures through a filter the telescope does not have.

    Raises
    ------
    InvalidArgumentError
        If a row names another filter, or a light frame names none. Nothing
        is refused where no filters are set up.
    """
    there = available_filters(context.butler.library_path, context.config)
    if not there:
        return
    for row in exposures:
        is_unfiltered = row.filter.name == "NONE"
        if row.filter in there or (is_unfiltered and str(row.frame_type) != "LIGHT"):
            continue
        wanted = "Exposures without a filter" if is_unfiltered else f"The {row.filter.name} filter"
        names = ", ".join(item.name for item in there)
        raise InvalidArgumentError(
            f"{wanted} cannot be used: the telescope has {names}.",
            details={"filter": row.filter.value, "available": [item.value for item in there]},
        )


def create_observation(
    context: PlanningContext,
    target: Target,
    exposures: Sequence[ExposureRequest] = (),
    dither: DitherConfig | None = None,
    minimum_altitude_deg: float | None = None,
    timing: ObservationTiming = ObservationTiming.SOONEST,
    timing_at: TimeInput | None = None,
    framing: Framing | None = None,
    configuration: ObservatoryConfiguration | None = None,
    notes: str = "",
) -> Observation:
    """Plan one target. It has no night until it is put in a schedule.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    target : `Target`
        The library target.
    exposures : `~collections.abc.Sequence` [`ExposureRequest`], optional
        The exposures to take, in order.
    dither : `DitherConfig`, optional
        How to dither.
    minimum_altitude_deg : `float`, optional
        The lowest altitude to photograph the target at.
    timing : `ObservationTiming`, optional
        When it is to run.
    timing_at : `TimeInput`, optional
        The time to start at or to finish by. Only with such a `timing`.
    framing : `Framing`, optional
        Where the camera points.
    configuration : `ObservatoryConfiguration`, optional
        The equipment. The default one when omitted.
    notes : `str`, optional
        Free text.

    Returns
    -------
    observation : `Observation`
        The stored observation.

    Raises
    ------
    InvalidArgumentError
        If ``target`` is not a `Target` or a value is not valid.
    """
    if not isinstance(target, Target):
        raise InvalidArgumentError(
            "create takes a Target; look a name up with astrometrics.targets.get first."
        )
    equipment = configuration or context.astrometrics.equipment.get_default()
    plan = _plan({
        "exposures": list(exposures),
        "dither": dither,
        "minimum_altitude_deg": minimum_altitude_deg,
        "timing": timing,
        "timing_at": timing_at,
        "framing": framing,
    })
    if plan.timing_at is not None:
        _refuse_time_outside_the_night(context, plan.timing_at)
    _refuse_missing_filters(context, plan.exposures)
    stored = StoredObservation(
        id=str(uuid.uuid4()),
        target_id=target.id,
        configuration_id=None if equipment is None else equipment.id,
        plan=plan,
        notes=notes,
        created_at=planning_context.utc_now(),
    )

    def add(records: PlanRecords) -> None:
        """Add the observation to the stored ones."""
        records.observations[stored.id] = stored

    plan_store.change(context.butler, add)
    return observation_reader(context).read(stored)


def accept_suggestion(stored: StoredObservation) -> None:
    """Make a suggestion the user's own plan.

    Parameters
    ----------
    stored : `StoredObservation`
        The suggestion, changed in place. Only frames taken from now on fill
        it: the ones there already are why it was suggested.
    """
    stored.state = "planned"
    stored.created_at = planning_context.utc_now()


def _set_state(stored: StoredObservation, status: str) -> None:
    """Change what the user decided about an observation.

    Parameters
    ----------
    stored : `StoredObservation`
        The observation, changed in place.
    status : `str`
        ``"planned"``, ``"dismissed"``, ``"suggested"`` or ``"complete"``.

    Raises
    ------
    InvalidArgumentError
        If the status is one the library works out.
    ConflictError
        If a plan that was never a waiting suggestion is dismissed or
        brought back, or one on no night's schedule is marked complete.
    """
    if status == "complete":
        if stored.state != "planned" or stored.night is None:
            raise ConflictError(
                "Only an observation on a night's schedule can be finished.",
                details={"observation_id": stored.id},
            )
        stored.finished_at = stored.finished_at or datetime.now(UTC)
        return
    if status not in ("planned", "dismissed", "suggested"):
        raise InvalidArgumentError(
            'status takes "planned", "dismissed", "suggested" or "complete". The others follow from the '
            "frames.",
            details={"status": status},
        )
    if status == stored.state:
        return
    if status == "planned":
        accept_suggestion(stored)
        return
    if stored.state == "planned":
        raise ConflictError(
            "Only a suggestion can be dismissed or brought back.", details={"observation_id": stored.id}
        )
    stored.state = "dismissed" if status == "dismissed" else "suggested"


def update_observation(
    context: PlanningContext, observation: Observation, changes: dict[str, Any]
) -> Observation:
    """Change an observation's plan, notes or status.

    Changing the plan of a suggestion accepts it. Any change makes it your own
    plan: taken out of a schedule, it is not a suggestion again.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    observation : `Observation`
        The observation as last read.
    changes : `dict` [`str`, `Any`]
        New values, by name (see `UPDATE_FIELDS`). `None` clears a value.

    Returns
    -------
    observation : `Observation`
        The stored observation.

    Raises
    ------
    InvalidArgumentError
        If nothing or an unknown name is given, or a value is not valid.
    ConflictError
        If the plan is fixed, because it has pictures, or a session runs and
        the observation is in tonight's schedule.
    """
    unknown = sorted(set(changes) - set(UPDATE_FIELDS))
    if unknown or not changes:
        raise InvalidArgumentError(
            f"Give one or more of: {', '.join(UPDATE_FIELDS)}.", details={"unknown": unknown}
        )
    changes_plan = bool(set(changes) - {"notes", "status"})
    reader = observation_reader(context)
    current = reader.records.observations.get(observation.id)
    if changes_plan and current is not None and reader.is_locked(current):
        raise ConflictError(
            "This observation has pictures, so its plan is fixed. To take more, plan the target again.",
            details={"observation_id": observation.id},
        )

    # Marking one finished changes nothing the telescope was sent.
    if changes != {"status": "complete"}:
        refuse_change_of_tonight(context, [observation.id])
    if current is not None and ("exposures" in changes or "timing_at" in changes):
        wanted = {name: changes[name] for name in ("exposures", "timing", "timing_at") if name in changes}
        if wanted.get("exposures", ()) is None:
            wanted["exposures"] = []
        merged = {**current.plan.model_dump(), **wanted}
        if "timing" in wanted and wanted["timing"] in (None, ObservationTiming.SOONEST):
            merged["timing_at"] = wanted.get("timing_at")
        plan = _plan(merged)
        # Only what you change now is checked: an old time or filter may stay.
        if plan.timing_at is not None and plan.timing_at != current.plan.timing_at:
            _refuse_time_outside_the_night(context, plan.timing_at)
        if plan.exposures != current.plan.exposures:
            _refuse_missing_filters(context, plan.exposures)

    def edit(records: PlanRecords) -> StoredObservation:
        """Apply the changes to the stored observation.

        Returns
        -------
        stored : `StoredObservation`
            The changed observation.
        """
        stored = _stored(records, observation)
        before = (stored.plan, stored.configuration_id, stored.notes)
        if "status" in changes:
            _set_state(stored, str(changes["status"]))
        plan_changes = {name: changes[name] for name in PLAN_FIELDS if name in changes}
        if plan_changes:
            if plan_changes.get("exposures", ()) is None:
                plan_changes["exposures"] = []
            merged = {**stored.plan.model_dump(), **plan_changes}
            # Back to the soonest start, the time goes too.
            if "timing" in plan_changes and plan_changes["timing"] in (None, ObservationTiming.SOONEST):
                merged["timing_at"] = plan_changes.get("timing_at")
            exposures = stored.plan.exposures
            stored.plan = _plan(merged)
            if stored.plan.exposures != exposures:
                # The telescope's counts were for the rows as they were.
                stored.telescope_rows, stored.telescope_send = None, None
        if "configuration" in changes:
            configuration = changes["configuration"]
            stored.configuration_id = None if configuration is None else configuration.id
        if changes_plan and stored.state != "planned":
            accept_suggestion(stored)
        if "notes" in changes:
            stored.notes = changes["notes"] or ""
        # What you change, or ask to keep, is your own plan: taking it out of a
        # schedule leaves it planned.
        is_changed = before != (stored.plan, stored.configuration_id, stored.notes)
        if is_changed or changes.get("status") == "planned":
            stored.placed_by_app = False
        stored.revision += 1
        return stored

    stored = plan_store.change(context.butler, edit)
    return observation_reader(context).read(stored)


def delete_observation(context: PlanningContext, observation: Observation) -> DeleteResult:
    """Remove a planned or suggested observation. No frame is touched.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    observation : `Observation`
        The observation as last read.

    Returns
    -------
    result : `DeleteResult`
        The id removed.

    Raises
    ------
    ConflictError
        If it has pictures. The next download would bring it back.
    """
    refuse_change_of_tonight(context, [observation.id])
    reader = observation_reader(context)
    current = reader.records.observations.get(observation.id)
    if current is not None and reader.is_locked(current):
        raise ConflictError(
            "This observation has pictures, so it cannot be deleted.",
            details={"observation_id": observation.id},
        )

    def remove(records: PlanRecords) -> None:
        """Take the observation out of its schedule and out of the records."""
        stored = _stored(records, observation)
        schedule = records.schedules.get(stored.schedule_id or "")
        if schedule is not None:
            schedule.observation_ids = [key for key in schedule.observation_ids if key != stored.id]
            schedule.revision += 1
        del records.observations[stored.id]

    plan_store.change(context.butler, remove)
    return DeleteResult(items=[observation.id])
