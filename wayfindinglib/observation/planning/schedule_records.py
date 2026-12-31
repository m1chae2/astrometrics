"""Purpose: Read and change the stored night schedules.

Description: The owner functions behind ``wayfinder.planner.schedules``. A
schedule is one night's group of observations, in the order they are to be
taken. A night has at most one. A target may be in it more than once, each
time as an observation of its own.

* `get_schedule` and `query_schedules` read.
* `create_schedule` makes the schedule of a night, `update_schedule` changes
  its observations, calibration rows, checklist or night, and
  `delete_schedule` removes a plan that has not run.
* `move_unfinished_darks` takes the darks and biases that a past night did
  not finish on to tonight: they belong to the camera's settings, not to a
  night. Flats stay with their night.

A suggestion that is put into a schedule becomes planned. An observation that
is taken out stays planned, with no night, with one exception: a suggestion
that the app chose (Auto schedule, or a suggested schedule), that you have not
changed and that never ran, is a suggestion again. One you added yourself
stays planned. A schedule the library suggested does not hold its night:
making one for that night replaces it, and changing it makes it the user's
own, with its observations planned. Either way, an observation keeps what the
library suggested it for. Every change checks
the revision the caller last read, and is one database transaction. Exposures
are checked against what the camera can do.
"""

import logging
import uuid
from collections.abc import Iterable, Sequence
from datetime import UTC, date
from functools import partial
from typing import Any

from pydantic import ValidationError

from astrometricslib import ObservatoryConfiguration
from astrometricslib.arguments import Page, TimeInput, check_limit
from astrometricslib.exceptions import (
    AstrometricsError,
    ConfigurationError,
    ConflictError,
    InvalidArgumentError,
    NotFoundError,
)
from wayfindinglib.data_access import plan_store
from wayfindinglib.data_access.telescope_options import available_filters
from wayfindinglib.drivers.butler import PlanRecords
from wayfindinglib.models.planning.delete_result import DeleteResult
from wayfindinglib.models.planning.observation import ExposureRequest, FrameType, Observation
from wayfindinglib.models.planning.observation_schedule import ChecklistItem, ObservationSchedule
from wayfindinglib.models.planning.stored_plan import CarriedCalibration, StoredObservation, StoredSchedule
from wayfindinglib.observation.planning import planning_context
from wayfindinglib.observation.planning.observation_records import (
    accept_suggestion,
    check_revision,
    wanted_dates,
    wanted_statuses,
)
from wayfindinglib.observation.planning.planning_context import (
    PlanningContext,
    fold_target_id,
    night_text,
    observation_reader,
    refuse_change_of_tonight,
    session_goes_on,
)
from wayfindinglib.observation.planning.schedule_reading import with_night_times
from wayfindinglib.shared.calibration_matching import same_calibration
from wayfindinglib.shared.data_versions import one_reading
from wayfindinglib.shared.frame_sharing import TargetFrameReader
from wayfindinglib.shared.observation_reading import camera_history, current_night

__all__ = [
    "add_checklist_items",
    "add_to_tonight",
    "create_schedule",
    "delete_schedule",
    "get_schedule",
    "move_unfinished_darks",
    "query_schedules",
    "update_schedule",
]

logger = logging.getLogger(__name__)

UPDATE_FIELDS = ("observations", "checklist", "night", "calibration")
"""Everything that `update_schedule` changes."""


def get_schedule(context: PlanningContext, night: str | date) -> ObservationSchedule:
    """Read the schedule of a night, with its times.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    night : `str` or `datetime.date`
        The observing night.

    Returns
    -------
    schedule : `ObservationSchedule`
        The night's schedule. With nothing planned, an empty one that is not
        stored and has an empty id. A suggested schedule does not count.
    """
    wanted = night_text(night)

    def read() -> ObservationSchedule:
        """Read the stored schedule, or make the empty one.

        Returns
        -------
        schedule : `ObservationSchedule`
            The schedule without its times.
        """
        reader = observation_reader(context)
        stored = reader.records.schedule_for_night(wanted)
        if stored is None:
            return ObservationSchedule(id="", night=wanted, configuration_id="", status="planned")
        return reader.read_schedule(stored)

    version = partial(planning_context.plan_version, context)
    kept = context.read_cache.get_or_build(("schedule", wanted), version, read)
    return with_night_times(context, kept)


def query_schedules(
    context: PlanningContext,
    night: str | date | None = None,
    status: str | Sequence[str] | None = None,
    since: TimeInput | None = None,
    until: TimeInput | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> Page[ObservationSchedule]:
    """List schedules, newest night first.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    night : `str` or `datetime.date`, optional
        Only this night's.
    status : `str` or `~collections.abc.Sequence` [`str`], optional
        Only these statuses.
    since, until : `TimeInput`, optional
        Only nights in this range.
    limit : `int`, optional
        The most to return. `None` returns every match.
    offset : `int`, optional
        How many matches to skip.

    Returns
    -------
    schedules : `Page` [`ObservationSchedule`]
        The matching schedules.
    """
    statuses = wanted_statuses(status)
    check_limit(limit, 0, None)
    check_limit(offset, 0, None, name="offset", allow_none=False)
    first, last = wanted_dates(since, until)
    wanted_night = None if night is None else night_text(night)
    statuses_key = None if statuses is None else tuple(sorted(statuses))
    return context.read_cache.get_or_build(
        ("schedules", wanted_night, statuses_key, first, last, limit, offset),
        partial(planning_context.plan_version, context),
        partial(_read_matching, context, wanted_night, statuses, first, last, limit, offset),
    )


def _read_matching(
    context: PlanningContext,
    wanted_night: str | None,
    statuses: set[str] | None,
    first: str | None,
    last: str | None,
    limit: int | None,
    offset: int,
) -> Page[ObservationSchedule]:
    """Read the schedules that `query_schedules` asks for.

    Returns
    -------
    schedules : `Page` [`ObservationSchedule`]
        The matching schedules.
    """
    with one_reading():
        reader = observation_reader(context)
        found = [
            schedule
            for schedule in reader.records.schedules.values()
            if (wanted_night is None or schedule.night == wanted_night)
            and (first is None or schedule.night >= first)
            and (last is None or schedule.night <= last)
        ]
        # A night's own schedule comes before a suggested one.
        found.sort(key=lambda schedule: (schedule.night, schedule.state == "planned"), reverse=True)
        if statuses is None:
            page = Page.of(found, offset=offset, limit=limit)
            return Page(
                items=[reader.read_schedule(schedule) for schedule in page.items],
                total=page.total,
                next_offset=page.next_offset,
            )
        schedules = [schedule for schedule in map(reader.read_schedule, found) if schedule.status in statuses]
        return Page.of(schedules, offset=offset, limit=limit)


def _check_exposures(
    context: PlanningContext, configuration: ObservatoryConfiguration, observations: Iterable[Observation]
) -> None:
    """Refuse the exposures of observations that the camera cannot take.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    configuration : `ObservatoryConfiguration`
        The night's equipment.
    observations : `~collections.abc.Iterable` [`Observation`]
        The observations to check, as `_check_rows` does.
    """
    _check_rows(context, configuration, [row for item in observations for row in item.plan.exposures])


def _check_rows(
    context: PlanningContext, configuration: ObservatoryConfiguration, rows: Sequence[ExposureRequest]
) -> None:
    """Refuse exposure rows that the camera cannot take.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    configuration : `ObservatoryConfiguration`
        The night's equipment.
    rows : `~collections.abc.Sequence` [`ExposureRequest`]
        The rows to check.

    Raises
    ------
    InvalidArgumentError
        If the camera has no such gain, offset, binning or filter.
    """
    if not rows:
        return
    from wayfindinglib.observatory.performance.capture.allowed_capture_values import (
        allowed_capture_values_for_camera,
    )
    from wayfindinglib.shared.library_inputs import LibraryInputs

    allowed = allowed_capture_values_for_camera(
        context.astrometrics,
        configuration.camera.id,
        LibraryInputs(context.astrometrics, context.butler, context.config).capture_settings,
    )
    reasons = list(
        dict.fromkeys(
            reason
            for row in rows
            for reason in allowed.check(row.gain, row.offset, row.binning, row.filter).reasons
        )
    )
    if reasons:
        raise InvalidArgumentError(" ".join(reasons), details={"reasons": reasons})


def _configuration(context: PlanningContext, configuration_id: str) -> ObservatoryConfiguration:
    """Read the equipment of a stored schedule.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    configuration_id : `str`
        Its id.

    Returns
    -------
    configuration : `ObservatoryConfiguration`
        The equipment.

    Raises
    ------
    NotFoundError
        If the library no longer has it.
    """
    configuration = context.astrometrics.equipment.get(configuration_id)
    if configuration is None:
        raise NotFoundError(
            "The equipment of this schedule is no longer in the library.",
            details={"configuration_id": configuration_id},
        )
    return configuration


def _calibration_rows(
    context: PlanningContext, configuration_id: str, calibration: Iterable[Any]
) -> list[ExposureRequest]:
    """Check a night's own calibration rows and fill in what they leave out.

    A gain or offset left out is the camera's usual one, that of its newest
    light frame, so that the frames fit the pictures. A binning left out is 1.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    configuration_id : `str`
        The id of the night's equipment.
    calibration : `~collections.abc.Iterable`
        The rows, as `ExposureRequest` or plain values.

    Returns
    -------
    rows : `list` [`ExposureRequest`]
        The rows to store.

    Raises
    ------
    InvalidArgumentError
        If a row is not a dark, flat or bias row with a count above 0, a dark
        has no exposure, a flat names no filter although there is a filter
        wheel, or the camera cannot take it.
    """
    try:
        rows = [
            ExposureRequest.model_validate(item.model_dump() if isinstance(item, ExposureRequest) else item)
            for item in calibration
        ]
    except (ValidationError, TypeError) as error:
        raise InvalidArgumentError(
            "A calibration row is not valid.", details={"error": str(error)}
        ) from error
    if any(row.frame_type == FrameType.LIGHT for row in rows):
        raise InvalidArgumentError("Only dark, flat and bias frames can be planned this way.")
    if not rows:
        return []
    is_filterless = any(row.frame_type == FrameType.FLAT and row.filter.name == "NONE" for row in rows)
    if is_filterless and available_filters(context.butler.library_path, context.config):
        raise InvalidArgumentError("Name the filter of each flat: the telescope has a filter wheel.")
    configuration = _configuration(context, configuration_id)
    gain, offset = None, None
    if any(row.gain is None or row.offset is None for row in rows):
        camera = configuration.camera
        names = (camera.name, *getattr(camera, "aliases", ()))
        gain, offset, _temperature = camera_history(context.astrometrics, names)
    filled = [
        row.model_copy(
            update={
                "gain": gain if row.gain is None else row.gain,
                "offset": offset if row.offset is None else row.offset,
                "binning": row.binning or 1,
            }
        )
        for row in rows
    ]
    _check_rows(context, configuration, filled)
    return filled


def _never_ran(observation: StoredObservation) -> bool:
    """Say whether nothing of an observation was begun.

    Parameters
    ----------
    observation : `StoredObservation`
        An observation in a schedule.

    Returns
    -------
    never_ran : `bool`
        `False` once the app ran it, it was skipped, or the telescope counted
        a picture of it. Sending it to the telescope alone does not count.
    """
    return (
        not observation.runs
        and observation.skipped_at is None
        and observation.finished_at is None
        and not any((observation.telescope_rows or {}).values())
    )


def _take_out(records: PlanRecords, left_out: Iterable[StoredObservation]) -> None:
    """Take observations out of their schedule.

    One that the app chose, that is unchanged (`placed_by_app`) and never ran
    is a suggestion again. Any other stays planned. All lose their night.

    Parameters
    ----------
    records : `PlanRecords`
        The stored records, changed in place.
    left_out : `~collections.abc.Iterable` [`StoredObservation`]
        The observations to take out.
    """
    returned: dict[str, str] = {}
    for observation in left_out:
        if observation.placed_by_app and _never_ran(observation):
            observation.state = "suggested"
            returned[observation.id] = fold_target_id(observation.target_id)
        observation.placed_by_app = False
        observation.schedule_id, observation.night, observation.runs = None, None, []
        observation.skipped_at, observation.telescope_rows, observation.telescope_send = None, None, None
        observation.finished_at = None
        observation.revision += 1
    # A target has one suggestion. The one that comes back takes the place of
    # any made while it was planned.
    for key, other in list(records.observations.items()):
        is_extra = other.state == "suggested" and not other.notes and key not in returned
        if is_extra and fold_target_id(other.target_id) in returned.values():
            del records.observations[key]


def _set_members(
    records: PlanRecords,
    schedule: StoredSchedule,
    observation_ids: list[str],
    locked: set[str],
    picked_by_app: set[str],
) -> None:
    """Put exactly these observations into a schedule, in this order.

    Parameters
    ----------
    records : `PlanRecords`
        The stored records, changed in place.
    schedule : `StoredSchedule`
        The schedule, changed in place.
    observation_ids : `list` [`str`]
        The observations.
    locked : `set` [`str`]
        The observations whose plan is fixed, because they have pictures.
    picked_by_app : `set` [`str`]
        Those the app chose for this schedule, not you.

    Raises
    ------
    InvalidArgumentError
        If an observation is given twice.
    NotFoundError
        If an observation is not stored.
    ConflictError
        If an observation is in another schedule or was taken on another
        night, or one that has pictures is left out.
    """
    if len(set(observation_ids)) != len(observation_ids):
        raise InvalidArgumentError(
            "The same observation is there twice. To take a target again, create another observation of it."
        )
    left_out = []
    for key in schedule.observation_ids:
        if key in observation_ids or key not in records.observations:
            continue
        if records.observations[key].schedule_id != schedule.id:
            # A suggested schedule only lists its observations.
            continue
        if key in locked:
            raise ConflictError(
                f"{records.observations[key].target_id} has pictures of this night, so it stays in the "
                "schedule.",
                details={"observation_id": key},
            )
        left_out.append(records.observations[key])
    for key in observation_ids:
        stored = records.observations.get(key)
        if stored is None:
            raise NotFoundError(f"No observation {key!r}.", details={"observation_id": key})
        if stored.schedule_id not in (None, schedule.id):
            raise ConflictError(
                f"{stored.target_id} is in the schedule of another night.", details={"observation_id": key}
            )
        if key in locked:
            if stored.night != schedule.night or stored.configuration_id != schedule.configuration_id:
                raise ConflictError(
                    f"{stored.target_id} was taken on another night or with other equipment. To take more, "
                    "plan the target again.",
                    details={"observation_id": key},
                )
        elif stored.schedule_id is None or stored.night != schedule.night:
            stored.configuration_id = schedule.configuration_id
            stored.night = schedule.night
            stored.runs = []
            stored.skipped_at, stored.telescope_rows, stored.telescope_send = None, None, None
        if stored.schedule_id is None:
            stored.schedule_id = schedule.id
            stored.revision += 1
            if stored.state != "planned":
                accept_suggestion(stored)
                # A note on it is a change of yours.
                stored.placed_by_app = key in picked_by_app and not stored.notes
    _take_out(records, left_out)
    schedule.observation_ids = observation_ids


def _locked_ids(context: PlanningContext, observation_ids: Iterable[str]) -> set[str]:
    """Find which observations have pictures. This reads the frames.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    observation_ids : `~collections.abc.Iterable` [`str`]
        The observations to look at.

    Returns
    -------
    locked : `set` [`str`]
        The ones whose plan is fixed.
    """
    reader = observation_reader(context)
    found = (reader.records.observations.get(key) for key in set(observation_ids))
    return {stored.id for stored in found if stored is not None and reader.is_locked(stored)}


def _refuse_taken_night(records: PlanRecords, night: str, schedule_id: str | None) -> None:
    """Refuse a second schedule for a night.

    Parameters
    ----------
    records : `PlanRecords`
        The stored records.
    night : `str`
        The night.
    schedule_id : `str` or `None`
        The schedule that wants it, or `None` for a new one.

    Raises
    ------
    ConflictError
        If another schedule has the night.
    """
    holder = records.schedule_for_night(night)
    if holder is not None and holder.id != schedule_id:
        raise ConflictError(f"The night {night} already has a schedule.", details={"schedule_id": holder.id})


def _drop_suggested(records: PlanRecords, night: str) -> None:
    """Remove the suggested schedule of a night that now has its own.

    Parameters
    ----------
    records : `PlanRecords`
        The stored records, changed in place.
    night : `str`
        The night.
    """
    for schedule in list(records.schedules.values()):
        if schedule.night == night and schedule.state == "suggested":
            del records.schedules[schedule.id]


def create_schedule(
    context: PlanningContext,
    night: str | date,
    observations: Sequence[Observation] = (),
    configuration: ObservatoryConfiguration | None = None,
    *,
    is_picked_by_app: bool = False,
) -> ObservationSchedule:
    """Make the schedule of one night.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    night : `str` or `datetime.date`
        The observing night.
    observations : `~collections.abc.Sequence` [`Observation`], optional
        The observations, in the order to take them.
    configuration : `ObservatoryConfiguration`, optional
        The equipment. The default one when omitted.
    is_picked_by_app : `bool`, optional
        Whether the app chose the observations, not you.

    Returns
    -------
    schedule : `ObservationSchedule`
        The stored schedule.

    Raises
    ------
    ConfigurationError
        If no equipment is given and there is no default.
    """
    equipment = configuration or context.astrometrics.equipment.get_default()
    if equipment is None:
        raise ConfigurationError("A schedule needs a telescope and a camera. Choose them in Settings first.")
    _check_exposures(context, equipment, observations)
    stored = StoredSchedule(
        id=str(uuid.uuid4()),
        night=night_text(night),
        configuration_id=equipment.id,
        created_at=planning_context.utc_now(),
    )
    wanted = [observation.id for observation in observations]
    locked = _locked_ids(context, wanted)

    def add(records: PlanRecords) -> None:
        """Add the schedule and claim its observations."""
        _refuse_taken_night(records, stored.night, None)
        records.schedules[stored.id] = stored
        _set_members(records, stored, wanted, locked, set(wanted) if is_picked_by_app else set())
        _drop_suggested(records, stored.night)

    plan_store.change(context.butler, add)
    return with_night_times(context, observation_reader(context).read_schedule(stored))


def add_to_tonight(
    context: PlanningContext, observation: Observation, *, is_going: bool
) -> ObservationSchedule:
    """Put an observation at the end of tonight's schedule, to be started.

    The schedule is made when there is none, and a suggestion is accepted by
    going on it. One that is on it already is not added again.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    observation : `Observation`
        The observation.
    is_going : `bool`
        Whether a session runs or is paused.

    Returns
    -------
    schedule : `ObservationSchedule`
        Tonight's schedule with it.

    Raises
    ------
    NotFoundError
        If it is not stored.
    ConflictError
        If a session goes on and it is not on the schedule yet.
    InvalidArgumentError
        If it is dismissed, planned for another night, already complete, or
        has no exposures.
    """
    reader = observation_reader(context)
    stored = reader.records.observations.get(observation.id)
    if stored is None:
        raise NotFoundError(f"No observation {observation.id!r}.", details={"observation_id": observation.id})
    tonight = current_night(planning_context.utc_now())
    schedule = reader.records.schedule_for_night(tonight)
    if schedule is not None and stored.id in schedule.observation_ids:
        return reader.read_schedule(schedule)
    if is_going and planning_context.app_run_is_live(reader.records):
        raise ConflictError("A session is running, so nothing can be added to tonight's schedule.")
    details = {"observation_id": stored.id}
    if stored.state == "dismissed":
        raise InvalidArgumentError("This suggestion was dismissed. Bring it back first.", details=details)
    if stored.night is not None and stored.night != tonight:
        raise InvalidArgumentError(
            f"This observation is for the night of {stored.night}, and tonight is {tonight}. "
            "Plan the target again.",
            details=details,
        )
    if not stored.plan.exposures:
        raise InvalidArgumentError("This observation has no exposures to take.", details=details)
    if not reader.missing(stored):
        raise InvalidArgumentError("This observation is already complete.", details=details)
    member = reader.read(stored)
    if schedule is None:
        return create_schedule(context, tonight, [member])
    current = reader.read_schedule(schedule)
    return update_schedule(context, current, {"observations": [*current.observations, member]})


def add_checklist_items(schedule: StoredSchedule, items: Iterable[ChecklistItem]) -> list[str]:
    """Add checklist items, leaving out the ones already on the list.

    Parameters
    ----------
    schedule : `StoredSchedule`
        The schedule, changed in place.
    items : `~collections.abc.Iterable` [`ChecklistItem`]
        The items. One with the rule and capture setting of an item on the
        list is left out.

    Returns
    -------
    item_ids : `list` [`str`]
        The items added.
    """
    added = []
    for item in items:
        if any(
            old.rule == item.rule and old.capture_setting == item.capture_setting
            for old in schedule.checklist
        ):
            continue
        schedule.checklist.append(item.model_copy(deep=True))
        added.append(item.item_id)
    return added


def _set_checklist(schedule: StoredSchedule, checklist: Sequence[ChecklistItem]) -> None:
    """Make a schedule's checklist match the one the caller gave.

    An item left out is removed. One whose ``ticked_at`` changed is ticked:
    the time joins its ``tick_history``.

    Parameters
    ----------
    schedule : `StoredSchedule`
        The schedule, changed in place.
    checklist : `~collections.abc.Sequence` [`ChecklistItem`]
        The whole new checklist.
    """
    wanted = {item.item_id: item for item in checklist}
    schedule.checklist = [old for old in schedule.checklist if old.item_id in wanted]
    known = set()
    for old in schedule.checklist:
        known.add(old.item_id)
        item = wanted[old.item_id]
        old.note = item.note
        if item.ticked_at is not None and item.ticked_at != old.ticked_at:
            moment = item.ticked_at
            old.ticked_at = moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
            old.tick_history.append(old.ticked_at)
    add_checklist_items(schedule, [item for item in checklist if item.item_id not in known])


def update_schedule(
    context: PlanningContext,
    schedule: ObservationSchedule,
    changes: dict[str, Any],
    *,
    is_picked_by_app: bool = False,
) -> ObservationSchedule:
    """Change a schedule's observations, darks, checklist or night.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    schedule : `ObservationSchedule`
        The schedule as last read.
    changes : `dict` [`str`, `Any`]
        New values, by name (see `UPDATE_FIELDS`). ``observations``,
        ``calibration`` and ``checklist`` are the whole new lists.
    is_picked_by_app : `bool`, optional
        Whether the app chose the new observations, not you.

    Returns
    -------
    schedule : `ObservationSchedule`
        The stored schedule.

    Raises
    ------
    InvalidArgumentError
        If nothing or an unknown name is given, or a checklist item or a
        calibration row is not valid.
    """
    unknown = sorted(set(changes) - set(UPDATE_FIELDS))
    if unknown or not changes:
        raise InvalidArgumentError(
            f"Give one or more of: {', '.join(UPDATE_FIELDS)}.", details={"unknown": unknown}
        )
    try:
        checklist = [ChecklistItem.model_validate(item) for item in changes.get("checklist") or ()]
    except ValidationError as error:
        raise InvalidArgumentError("A checklist item is not valid.", details={"error": str(error)}) from error
    members = [observation.id for observation in schedule.observations]
    wanted = members
    if "observations" in changes:
        wanted = [observation.id for observation in changes["observations"] or ()]
        new = [item for item in changes["observations"] or () if item.id not in members]
        if new:
            _check_exposures(context, _configuration(context, schedule.configuration_id), new)
    calibration = []
    if "calibration" in changes:
        calibration = _calibration_rows(context, schedule.configuration_id, changes["calibration"] or ())
    # Any change of a suggested schedule accepts it, with its observations.
    changes_members = "observations" in changes or "night" in changes or schedule.status == "suggested"
    locked = _locked_ids(context, [*members, *wanted]) if changes_members else set()
    if "observations" in changes or "night" in changes or "calibration" in changes:
        records = context.butler.read_plan()
        tonight = records.schedule_for_night(current_night(planning_context.utc_now()))
        if tonight is not None and tonight.id == schedule.id:
            if "night" in changes or "calibration" in changes:
                refuse_change_of_tonight(context)
            else:
                planning_context.refuse_out_of_order(context, wanted)

    def edit(records: PlanRecords) -> StoredSchedule:
        """Apply the changes to the stored schedule.

        Returns
        -------
        stored : `StoredSchedule`
            The changed schedule.
        """
        stored = _stored(records, schedule)
        if "night" in changes:
            stored.night = night_text(changes["night"])
        _refuse_taken_night(records, stored.night, stored.id)
        # What a suggested schedule offered is the app's choice too.
        offered = set(stored.observation_ids) if stored.state == "suggested" else set()
        stored.state = "planned"
        if changes_members:
            _set_members(records, stored, wanted, locked, set(wanted) if is_picked_by_app else offered)
            _drop_suggested(records, stored.night)
        if "checklist" in changes:
            _set_checklist(stored, checklist)
        if "calibration" in changes:
            stored.calibration = calibration
            # A row taken out takes what it carried with it, and changed
            # rows are counted afresh.
            stored.carried_calibration = [
                item
                for item in stored.carried_calibration
                if any(same_calibration(item.row, row) for row in calibration)
            ]
            stored.calibration_moved_on = None
        stored.revision += 1
        return stored

    stored = plan_store.change(context.butler, edit)
    return with_night_times(context, observation_reader(context).read_schedule(stored))


def _stored(records: PlanRecords, schedule: ObservationSchedule) -> StoredSchedule:
    """Find the stored copy of a schedule and check its revision.

    Parameters
    ----------
    records : `PlanRecords`
        The stored records.
    schedule : `ObservationSchedule`
        The schedule as the caller last read it.

    Returns
    -------
    stored : `StoredSchedule`
        The stored copy.

    Raises
    ------
    NotFoundError
        If it is no longer stored.
    """
    stored = records.schedules.get(schedule.id)
    if stored is None:
        raise NotFoundError(f"No observation schedule {schedule.id!r}.", details={"schedule_id": schedule.id})
    check_revision("schedule", stored.revision, schedule.revision)
    return stored


def delete_schedule(context: PlanningContext, schedule: ObservationSchedule) -> DeleteResult:
    """Remove a schedule. Its observations are taken out of it.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    schedule : `ObservationSchedule`
        The schedule as last read.

    Returns
    -------
    result : `DeleteResult`
        The id removed.

    Raises
    ------
    ConflictError
        If one of its observations has pictures.
    """
    locked = _locked_ids(context, [observation.id for observation in schedule.observations])
    if locked:
        raise ConflictError(
            "This schedule has run, so it cannot be deleted.", details={"observation_ids": sorted(locked)}
        )

    def remove(records: PlanRecords) -> None:
        """Take every observation out, then remove the schedule."""
        stored = _stored(records, schedule)
        if stored.state == "planned":
            _set_members(records, stored, [], locked, set())
        del records.schedules[stored.id]

    plan_store.change(context.butler, remove)
    return DeleteResult(items=[schedule.id])


def _receive_calibration(
    records: PlanRecords, night: str, configuration_id: str, carried: Iterable[CarriedCalibration]
) -> None:
    """Give a night the darks and biases that earlier nights did not finish.

    A setting it holds already stays one row, with the larger count.

    Parameters
    ----------
    records : `PlanRecords`
        The stored records, changed in place.
    night : `str`
        The night that takes them.
    configuration_id : `str`
        The equipment of a schedule that has to be made for them.
    carried : `~collections.abc.Iterable` [`CarriedCalibration`]
        The rows, each with the frames still missing as its count.
    """
    schedule = records.schedule_for_night(night)
    if schedule is None:
        schedule = StoredSchedule(
            id=str(uuid.uuid4()),
            night=night,
            configuration_id=configuration_id,
            created_at=planning_context.utc_now(),
        )
        records.schedules[schedule.id] = schedule
        _drop_suggested(records, night)
    else:
        schedule.revision += 1
    for item in carried:
        place = next(
            (index for index, row in enumerate(schedule.calibration) if same_calibration(row, item.row)), None
        )
        if place is None:
            schedule.calibration.append(item.row)
        else:
            row = schedule.calibration[place]
            schedule.calibration[place] = row.model_copy(update={"count": max(row.count, item.row.count)})
        known = next(
            (other for other in schedule.carried_calibration if same_calibration(other.row, item.row)), None
        )
        if known is None:
            schedule.carried_calibration.append(item)
        else:
            # Both count from the earlier night, and a frame that either kept
            # is not counted again.
            known.since_night = min(known.since_night, item.since_night)
            known.credited = max(known.credited, item.credited)


def move_unfinished_darks(context: PlanningContext) -> None:
    """Move the darks and biases that past nights did not finish on to tonight.

    They belong to the camera's settings, not to a night. A past night keeps
    what it took, and a row with nothing taken leaves it; the frames still
    missing join tonight's rows, one for each setting with the larger count.
    Flats stay with their night, as they were: the camera may be turned, or
    dust may move, before the next one. Tonight's schedule is made when it has
    none. Each night is dealt with once, in one transaction for all of them.

    Nothing moves while a session runs or calibration waits, before the
    telescope's night was looked at, or when the dark or bias frames cannot be
    listed. Only `suggest` calls it: reading a schedule writes nothing.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    """
    tonight = current_night(planning_context.utc_now())

    def is_due(schedule: StoredSchedule) -> bool:
        """Say whether a schedule's calibration is to be dealt with.

        Returns
        -------
        is_due : `bool`
            `True` for a past night of yours with calibration rows, not dealt
            with yet.
        """
        is_past = schedule.state == "planned" and schedule.night < tonight
        return is_past and bool(schedule.calibration) and schedule.calibration_moved_on is None

    records = context.butler.read_plan()
    due = sorted(filter(is_due, records.schedules.values()), key=lambda schedule: schedule.night)
    # A session still works for the night it began on, and only a look at the
    # telescope can tell that there is none.
    if not due or not context.session_seen() or session_goes_on(context, records):
        return
    frames = TargetFrameReader(context.astrometrics)
    moving = (FrameType.DARK, FrameType.BIAS)
    try:
        for kind in {row.frame_type for schedule in due for row in schedule.calibration}:
            if kind in moving:
                frames.list_calibration(kind.value.lower())
    except (AttributeError, AstrometricsError, OSError) as error:
        logger.warning("The calibration frames could not be listed, so none moved on to tonight: %s", error)
        return
    # Counted outside the transaction, which reads no picture.
    counted = {
        schedule.id: (
            schedule.revision,
            [
                frames.own_calibration_taken(schedule, row) if row.frame_type in moving else 0
                for row in schedule.calibration
            ],
        )
        for schedule in due
    }

    def move(changing: PlanRecords) -> None:
        """Close each past night and hand its missing frames to tonight."""
        for seen in due:
            stored = changing.schedules.get(seen.id)
            revision, taken = counted[seen.id]
            # One changed or dealt with meanwhile is left to the next run.
            if stored is None or not is_due(stored) or stored.revision != revision:
                continue
            carried, left = [], []
            for row, kept in zip(stored.calibration, taken, strict=True):
                if row.frame_type not in moving:
                    left.append(row)
                    continue
                if kept:
                    left.append(row.model_copy(update={"count": kept}))
                if kept >= row.count:
                    continue
                note = next(
                    (item for item in stored.carried_calibration if same_calibration(item.row, row)), None
                )
                carried.append(
                    CarriedCalibration(
                        row=row.model_copy(update={"count": row.count - kept}),
                        since_night=stored.night if note is None else note.since_night,
                        credited=kept if note is None else note.credited + kept,
                    )
                )
            stored.calibration = left
            stored.carried_calibration = []
            stored.calibration_moved_on = sum(item.row.count for item in carried)
            stored.revision += 1
            if carried:
                _receive_calibration(changing, tonight, stored.configuration_id, carried)
                logger.info(
                    "%d calibration frames not taken on %s moved on to %s.",
                    stored.calibration_moved_on,
                    stored.night,
                    tonight,
                )

    plan_store.change(context.butler, move)
