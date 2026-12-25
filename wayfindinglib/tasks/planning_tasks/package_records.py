"""Purpose: Read and change the stored night packages.

Description: The owner functions behind ``wayfinder.planner.packages``. A
package is one night's group of observations, in the order they are to be
taken. A night has at most one. A target may be in it more than once, each
time as an observation of its own.

* `get_package` and `query_packages` read.
* `create_package` makes the package of a night, `update_package` changes its
  observations, checklist or night, and `delete_package` removes a plan that
  has not run.

A suggestion that is put into a package becomes planned. An observation that
is taken out stays planned, with no night. A package the library suggested
does not hold its night: making one for that night replaces it, and changing
it makes it the user's own, with its observations planned. Every change checks
the revision the caller last read, and is one database transaction. Exposures
are checked against what the camera can do.
"""

import uuid
from collections.abc import Iterable, Sequence
from datetime import UTC, date
from functools import partial
from typing import Any

from pydantic import ValidationError

from astrometricslib import ObservatoryConfiguration
from astrometricslib.arguments import Page, TimeInput, check_limit
from astrometricslib.exceptions import ConfigurationError, ConflictError, InvalidArgumentError, NotFoundError
from wayfindinglib.analytics.data_versions import one_reading
from wayfindinglib.drivers.butler import PlanRecords
from wayfindinglib.models.planning.delete_result import DeleteResult
from wayfindinglib.models.planning.observation import Observation
from wayfindinglib.models.planning.observation_package import ChecklistItem, ObservationPackage
from wayfindinglib.models.planning.stored_plan import StoredPackage
from wayfindinglib.tasks.planning_tasks import planning_context
from wayfindinglib.tasks.planning_tasks.observation_records import (
    accept_suggestion,
    check_revision,
    wanted_dates,
    wanted_statuses,
)
from wayfindinglib.tasks.planning_tasks.planning_context import (
    PlanningContext,
    night_text,
    observation_reader,
)

__all__ = [
    "add_checklist_items",
    "create_package",
    "delete_package",
    "get_package",
    "query_packages",
    "update_package",
]

UPDATE_FIELDS = ("observations", "checklist", "night")
"""Everything that `update_package` changes."""


def get_package(context: PlanningContext, package_id: str) -> ObservationPackage | None:
    """Read one package.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    package_id : `str`
        Its id.

    Returns
    -------
    package : `ObservationPackage` or `None`
        The package, or `None` when none has that id.
    """

    def read() -> ObservationPackage | None:
        """Read the package as it is stored now.

        Returns
        -------
        package : `ObservationPackage` or `None`
            The package.
        """
        reader = observation_reader(context)
        stored = reader.records.packages.get(package_id)
        return None if stored is None else reader.read_package(stored)

    version = partial(planning_context.plan_version, context)
    return context.read_cache.get_or_build(("package", package_id), version, read)


def query_packages(
    context: PlanningContext,
    night: str | date | None = None,
    status: str | Sequence[str] | None = None,
    since: TimeInput | None = None,
    until: TimeInput | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> Page[ObservationPackage]:
    """List packages, newest night first.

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
    packages : `Page` [`ObservationPackage`]
        The matching packages.
    """
    statuses = wanted_statuses(status)
    check_limit(limit, 0, None)
    check_limit(offset, 0, None, name="offset", allow_none=False)
    first, last = wanted_dates(since, until)
    wanted_night = None if night is None else night_text(night)
    statuses_key = None if statuses is None else tuple(sorted(statuses))
    return context.read_cache.get_or_build(
        ("packages", wanted_night, statuses_key, first, last, limit, offset),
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
) -> Page[ObservationPackage]:
    """Read the packages that `query_packages` asks for.

    Returns
    -------
    packages : `Page` [`ObservationPackage`]
        The matching packages.
    """
    with one_reading():
        reader = observation_reader(context)
        found = [
            package
            for package in reader.records.packages.values()
            if (wanted_night is None or package.night == wanted_night)
            and (first is None or package.night >= first)
            and (last is None or package.night <= last)
        ]
        # A night's own package comes before a suggested one.
        found.sort(key=lambda package: (package.night, package.state == "planned"), reverse=True)
        if statuses is None:
            page = Page.of(found, offset=offset, limit=limit)
            return Page(
                items=[reader.read_package(package) for package in page.items],
                total=page.total,
                next_offset=page.next_offset,
            )
        packages = [package for package in map(reader.read_package, found) if package.status in statuses]
        return Page.of(packages, offset=offset, limit=limit)


def _check_exposures(
    context: PlanningContext, configuration: ObservatoryConfiguration, observations: Iterable[Observation]
) -> None:
    """Refuse exposures that the camera cannot take.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    configuration : `ObservatoryConfiguration`
        The night's equipment.
    observations : `~collections.abc.Iterable` [`Observation`]
        The observations to check.

    Raises
    ------
    InvalidArgumentError
        If the camera has no such gain, offset, binning or filter.
    """
    rows = [row for observation in observations for row in observation.plan.exposures]
    if not rows:
        return
    from wayfindinglib.analytics.result_quality.allowed_capture_values import (
        allowed_capture_values_for_camera,
    )
    from wayfindinglib.analytics.result_quality.library_inputs import LibraryInputs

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
    """Read the equipment of a stored package.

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
            "The equipment of this package is no longer in the library.",
            details={"configuration_id": configuration_id},
        )
    return configuration


def _set_members(
    records: PlanRecords, package: StoredPackage, observation_ids: list[str], locked: set[str]
) -> None:
    """Put exactly these observations into a package, in this order.

    Parameters
    ----------
    records : `PlanRecords`
        The stored records, changed in place.
    package : `StoredPackage`
        The package, changed in place.
    observation_ids : `list` [`str`]
        The observations.
    locked : `set` [`str`]
        The observations whose plan is fixed, because they have pictures.

    Raises
    ------
    InvalidArgumentError
        If an observation is given twice.
    NotFoundError
        If an observation is not stored.
    ConflictError
        If an observation is in another package or was taken on another
        night, or one that has pictures is left out.
    """
    if len(set(observation_ids)) != len(observation_ids):
        raise InvalidArgumentError(
            "The same observation is there twice. To take a target again, create another observation of it."
        )
    for key in package.observation_ids:
        if key in observation_ids or key not in records.observations:
            continue
        if records.observations[key].package_id != package.id:
            # A suggested package only lists its observations.
            continue
        if key in locked:
            raise ConflictError(
                f"{records.observations[key].target_id} has pictures of this night, so it stays in the "
                "package.",
                details={"observation_id": key},
            )
        left_out = records.observations[key]
        left_out.package_id, left_out.night, left_out.runs = None, None, []
        left_out.skipped_at, left_out.telescope_rows, left_out.telescope_send = None, None, None
        left_out.revision += 1
    for key in observation_ids:
        stored = records.observations.get(key)
        if stored is None:
            raise NotFoundError(f"No observation {key!r}.", details={"observation_id": key})
        if stored.package_id not in (None, package.id):
            raise ConflictError(
                f"{stored.target_id} is in the package of another night.", details={"observation_id": key}
            )
        if key in locked:
            if stored.night != package.night or stored.configuration_id != package.configuration_id:
                raise ConflictError(
                    f"{stored.target_id} was taken on another night or with other equipment. To take more, "
                    "plan the target again.",
                    details={"observation_id": key},
                )
        elif stored.package_id is None or stored.night != package.night:
            stored.configuration_id = package.configuration_id
            stored.night = package.night
            stored.runs = []
            stored.skipped_at, stored.telescope_rows, stored.telescope_send = None, None, None
        if stored.package_id is None:
            stored.package_id = package.id
            stored.revision += 1
            if stored.state != "planned":
                accept_suggestion(stored)
    package.observation_ids = observation_ids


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


def _refuse_taken_night(records: PlanRecords, night: str, package_id: str | None) -> None:
    """Refuse a second package for a night.

    Parameters
    ----------
    records : `PlanRecords`
        The stored records.
    night : `str`
        The night.
    package_id : `str` or `None`
        The package that wants it, or `None` for a new one.

    Raises
    ------
    ConflictError
        If another package has the night.
    """
    holder = records.package_for_night(night)
    if holder is not None and holder.id != package_id:
        raise ConflictError(f"The night {night} already has a package.", details={"package_id": holder.id})


def _drop_suggested(records: PlanRecords, night: str) -> None:
    """Remove the suggested package of a night that now has its own.

    Parameters
    ----------
    records : `PlanRecords`
        The stored records, changed in place.
    night : `str`
        The night.
    """
    for package in list(records.packages.values()):
        if package.night == night and package.state == "suggested":
            del records.packages[package.id]


def create_package(
    context: PlanningContext,
    night: str | date,
    observations: Sequence[Observation] = (),
    configuration: ObservatoryConfiguration | None = None,
) -> ObservationPackage:
    """Make the package of one night.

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

    Returns
    -------
    package : `ObservationPackage`
        The stored package.

    Raises
    ------
    ConfigurationError
        If no equipment is given and there is no default.
    """
    equipment = configuration or context.astrometrics.equipment.get_default()
    if equipment is None:
        raise ConfigurationError("A package needs a telescope and a camera. Choose them in Settings first.")
    _check_exposures(context, equipment, observations)
    stored = StoredPackage(
        id=str(uuid.uuid4()),
        night=night_text(night),
        configuration_id=equipment.id,
        created_at=planning_context.utc_now(),
    )
    wanted = [observation.id for observation in observations]
    locked = _locked_ids(context, wanted)

    def add(records: PlanRecords) -> None:
        """Add the package and claim its observations."""
        _refuse_taken_night(records, stored.night, None)
        records.packages[stored.id] = stored
        _set_members(records, stored, wanted, locked)
        _drop_suggested(records, stored.night)

    context.butler.change_plan(add)
    return observation_reader(context).read_package(stored)


def add_checklist_items(package: StoredPackage, items: Iterable[ChecklistItem]) -> list[str]:
    """Add checklist items, leaving out the ones already on the list.

    Parameters
    ----------
    package : `StoredPackage`
        The package, changed in place.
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
            old.rule == item.rule and old.capture_setting == item.capture_setting for old in package.checklist
        ):
            continue
        package.checklist.append(item.model_copy(deep=True))
        added.append(item.item_id)
    return added


def _set_checklist(package: StoredPackage, checklist: Sequence[ChecklistItem]) -> None:
    """Make a package's checklist match the one the caller gave.

    An item left out is removed. One whose ``ticked_at`` changed is ticked:
    the time joins its ``tick_history``.

    Parameters
    ----------
    package : `StoredPackage`
        The package, changed in place.
    checklist : `~collections.abc.Sequence` [`ChecklistItem`]
        The whole new checklist.
    """
    wanted = {item.item_id: item for item in checklist}
    package.checklist = [old for old in package.checklist if old.item_id in wanted]
    known = set()
    for old in package.checklist:
        known.add(old.item_id)
        item = wanted[old.item_id]
        old.note = item.note
        if item.ticked_at is not None and item.ticked_at != old.ticked_at:
            moment = item.ticked_at
            old.ticked_at = moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
            old.tick_history.append(old.ticked_at)
    add_checklist_items(package, [item for item in checklist if item.item_id not in known])


def update_package(
    context: PlanningContext, package: ObservationPackage, changes: dict[str, Any]
) -> ObservationPackage:
    """Change a package's observations, checklist or night.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    package : `ObservationPackage`
        The package as last read.
    changes : `dict` [`str`, `Any`]
        New values, by name (see `UPDATE_FIELDS`). ``observations`` and
        ``checklist`` are the whole new lists.

    Returns
    -------
    package : `ObservationPackage`
        The stored package.

    Raises
    ------
    InvalidArgumentError
        If nothing or an unknown name is given, or a checklist item is not
        valid.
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
    members = [observation.id for observation in package.observations]
    wanted = members
    if "observations" in changes:
        wanted = [observation.id for observation in changes["observations"] or ()]
        new = [item for item in changes["observations"] or () if item.id not in members]
        if new:
            _check_exposures(context, _configuration(context, package.configuration_id), new)
    # Any change of a suggested package accepts it, with its observations.
    changes_members = "observations" in changes or "night" in changes or package.status == "suggested"
    locked = _locked_ids(context, [*members, *wanted]) if changes_members else set()

    def edit(records: PlanRecords) -> StoredPackage:
        """Apply the changes to the stored package.

        Returns
        -------
        stored : `StoredPackage`
            The changed package.
        """
        stored = _stored(records, package)
        if "night" in changes:
            stored.night = night_text(changes["night"])
        _refuse_taken_night(records, stored.night, stored.id)
        stored.state = "planned"
        if changes_members:
            _set_members(records, stored, wanted, locked)
            _drop_suggested(records, stored.night)
        if "checklist" in changes:
            _set_checklist(stored, checklist)
        stored.revision += 1
        return stored

    stored = context.butler.change_plan(edit)
    return observation_reader(context).read_package(stored)


def _stored(records: PlanRecords, package: ObservationPackage) -> StoredPackage:
    """Find the stored copy of a package and check its revision.

    Parameters
    ----------
    records : `PlanRecords`
        The stored records.
    package : `ObservationPackage`
        The package as the caller last read it.

    Returns
    -------
    stored : `StoredPackage`
        The stored copy.

    Raises
    ------
    NotFoundError
        If it is no longer stored.
    """
    stored = records.packages.get(package.id)
    if stored is None:
        raise NotFoundError(f"No observation package {package.id!r}.", details={"package_id": package.id})
    check_revision("package", stored.revision, package.revision)
    return stored


def delete_package(context: PlanningContext, package: ObservationPackage) -> DeleteResult:
    """Remove a package. Its observations stay planned, with no night.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    package : `ObservationPackage`
        The package as last read.

    Returns
    -------
    result : `DeleteResult`
        The id removed.

    Raises
    ------
    ConflictError
        If one of its observations has pictures.
    """
    locked = _locked_ids(context, [observation.id for observation in package.observations])
    if locked:
        raise ConflictError(
            "This package has run, so it cannot be deleted.", details={"observation_ids": sorted(locked)}
        )

    def remove(records: PlanRecords) -> None:
        """Take every observation out, then remove the package."""
        stored = _stored(records, package)
        if stored.state == "planned":
            _set_members(records, stored, [], locked)
        del records.packages[stored.id]

    context.butler.change_plan(remove)
    return DeleteResult(items=[package.id])
