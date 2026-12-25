"""Purpose: Serve the methods that read and change the plan of a night.

Description: The plan of a night is a package of observations, stored by the
planning library. ``Wayfinder.planner.packages`` reads and changes the package,
and ``Wayfinder.planner.observations`` the observations in it and the ones
that wait for a night. This service is the adapter between the RPC route and
those groups: it turns the ids and JSON the app sends into the library's
objects (the revision the app last read goes onto the object), and after each
write that succeeds it tells every connected app window, so any open screen
can read again.

Two events are sent:

* ``plan:changed`` after a change to a package. Its payload is
  ``{packageId, revision, changed}``; ``changed`` lists what the write did:
  ``observations_changed`` or ``checklist_ticked``.
* ``observations:changed`` after a change to an observation. Its payload is
  ``{observationId, targetId, kind, revision}``; ``kind`` is ``created``,
  ``edited``, ``deleted``, ``dismissed``, ``suggested`` or ``planned``. The
  suggestion refresh sends ``refreshed`` instead (see
  `suggestion_refresh_worker`).

Reads send no event. A write that names an out-of-date revision stores nothing
and sends no event: the library raises a conflict error, and this service lets
it pass up, so the caller gets the ``conflict`` error code with the current
revision in its details. Tonight comes from the library's `observing_night_id`,
never from the app.
"""

import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from astrometricslib import Target
from astrometricslib.arguments import observing_night_id
from astrometricslib.exceptions import InvalidArgumentError, NotFoundError
from backend.services.observatory.plan_views import label_observation, label_package
from backend.services.subject_resolver import SubjectResolver
from wayfindinglib import DitherConfig, ExposureRequest, Framing, Observation, ObservationPackage

PLANNED_STATUSES = ("planned", "running", "complete", "incomplete")
"""The statuses of a package the user made. The library also suggests one."""


def _model_list(model: type, items: list[Any] | None, message: str) -> list[Any]:
    """Build input models from the JSON the app sent.

    Parameters
    ----------
    model : `type`
        The pydantic model class.
    items : `list` or `None`
        The JSON objects (or models).
    message : `str`
        The error message for a value that does not fit.

    Returns
    -------
    models : `list`
        One model per item; empty for `None`.

    Raises
    ------
    InvalidArgumentError
        If an item does not fit the model.
    """
    try:
        return [model.model_validate(item) for item in items or []]
    except ValidationError as error:
        raise InvalidArgumentError(message, details={"error": str(error)}) from error


class PlanService:
    """Read and change the plan of a night, and announce each change."""

    def __init__(
        self,
        wayfinder: Any,
        socket_manager: Any = None,
        refresh_worker: Any = None,
        available_filters: Callable[[], list[Any]] | None = None,
    ) -> None:
        """Keep the Wayfinder that does the work and the event sender.

        Parameters
        ----------
        wayfinder : `wayfindinglib.Wayfinder`
            The shared Wayfinder.
        socket_manager : `SocketManager`, optional
            Sends events to the app windows. With none, nothing is announced.
        refresh_worker : `SuggestionRefreshWorker`, optional
            Runs the suggestion refresh. With none, `refresh_suggestions`
            starts nothing.
        available_filters : callable, optional
            Gives the filters of the equipment in use. Without it, or with
            none set, filters are not checked.
        """
        self.wayfinder = wayfinder
        self._available_filters = available_filters
        self._socket_manager = socket_manager
        self._refresh_worker = refresh_worker

    def _target(self, target: str, *, from_catalog: bool = False) -> Target:
        """Turn the target name the app sent into the library target.

        Parameters
        ----------
        target : `str`
            The target's id.
        from_catalog : `bool`, optional
            Add a target the library does not hold yet from the catalog, with
            its position.

        Returns
        -------
        target : `Target`
            The library target.

        Raises
        ------
        NotFoundError
            If the target is neither in the library nor (with
            ``from_catalog``) known to the catalog.
        """
        astrometrics = self.wayfinder.astrometrics
        found = astrometrics.targets.get(target)
        if found is not None:
            return found
        if not from_catalog:
            return SubjectResolver(astrometrics).target(target)
        created = astrometrics.targets.create(target)
        if created.sky is None:
            # A name nobody knows cannot be planned and must not stay behind.
            astrometrics.targets.delete(created)
            raise NotFoundError(f"No target '{target}' in the library or the catalog.")
        return created

    def _filter_target(self, target: str | None) -> Target | None:
        """Turn a target filter into a target, known to the library or not.

        Parameters
        ----------
        target : `str` or `None`
            The target id the app filters by.

        Returns
        -------
        target : `Target` or `None`
            The library target, or a bare one with that id (an observation
            may name a target the library no longer holds).
        """
        if target is None:
            return None
        return self.wayfinder.astrometrics.targets.get(target) or Target(id=target)

    def _observation(self, observation_id: str, expected_revision: int | None = None) -> Observation:
        """Find an observation by id, with the revision the app last read.

        Parameters
        ----------
        observation_id : `str`
            The observation's id.
        expected_revision : `int`, optional
            The revision the app last read. The library refuses the write
            when it is not the stored one. Left out, the stored revision.

        Returns
        -------
        observation : `Observation`
            The observation.

        Raises
        ------
        NotFoundError
            If no observation has that id.
        """
        observation = self.wayfinder.planner.observations.get(observation_id)
        if observation is None:
            raise NotFoundError(
                f"No observation {observation_id!r}.", details={"observation_id": observation_id}
            )
        if expected_revision is not None:
            observation = observation.model_copy(update={"revision": expected_revision})
        return observation

    def _package(self, package_id: str, expected_revision: int | None = None) -> ObservationPackage:
        """Find a package by id, with the revision the app last read.

        Parameters
        ----------
        package_id : `str`
            The package's id.
        expected_revision : `int`, optional
            The revision the app last read. Left out, the stored revision.

        Returns
        -------
        package : `ObservationPackage`
            The package.

        Raises
        ------
        NotFoundError
            If no package has that id.
        """
        package = self.wayfinder.planner.packages.get(package_id)
        if package is None:
            raise NotFoundError(f"No observation package {package_id!r}.", details={"package_id": package_id})
        if expected_revision is not None:
            package = package.model_copy(update={"revision": expected_revision})
        return package

    def current_package(self) -> ObservationPackage | None:
        """Read tonight's package.

        Returns
        -------
        package : `ObservationPackage` or `None`
            Tonight's package with its observations, or `None` if none was
            made yet. A package the library suggests does not count.
            Reading never makes one.
        """
        package = self._tonight()
        return None if package is None else label_package(package)

    def _tonight(self) -> ObservationPackage | None:
        """Read tonight's package as the library gives it.

        Returns
        -------
        package : `ObservationPackage` or `None`
            The package, or `None` if none was made yet.
        """
        page = self.wayfinder.planner.packages.query(
            night=observing_night_id(time.time()), status=PLANNED_STATUSES
        )
        return page[0] if len(page) else None

    def list_observations(
        self,
        status: str | list[str] | None = None,
        target: str | None = None,
        night: str | None = None,
        order_by: str | None = None,
        limit: int | None = None,
    ) -> list[Observation]:
        """List observations.

        Parameters
        ----------
        status : `str` or `list` [`str`], optional
            Keep only these statuses.
        target : `str`, optional
            Keep only this target's.
        night : `str`, optional
            Keep only those of this observing night, such as
            ``"2026-12-22"``.
        order_by : `str`, optional
            ``"newest"`` (the default), ``"time"`` or ``"gain"``.
        limit : `int`, optional
            The most to return.

        Returns
        -------
        observations : `list` [`Observation`]
            The matching observations.
        """
        return [
            label_observation(item)
            for item in self.wayfinder.planner.observations.query(
                status=status,
                target=self._filter_target(target),
                night=night,
                order_by=order_by,
                limit=limit,
            )
        ]

    def refresh_suggestions(self, target_ids: list[str] | None = None) -> dict[str, Any]:
        """Start a refresh of the suggested observations and the checklist.

        The refresh runs in the background, one run at a time. Its result
        arrives as an ``observations:changed`` event (kind ``refreshed``)
        and, if the checklist grew, a ``plan:changed`` event.

        Parameters
        ----------
        target_ids : `list` [`str`], optional
            The targets whose data changed. Left out, every target.

        Returns
        -------
        result : `dict`
            ``{"started": True}`` when a worker took the request.
        """
        if self._refresh_worker is None:
            return {"started": False}
        self._refresh_worker.request(target_ids)
        return {"started": True}

    def _refuse_missing_filters(self, exposures: list[ExposureRequest]) -> None:
        """Refuse exposures through a filter the telescope does not have.

        The app offers only the filters there are. This holds for a phone and
        for scripts as well.

        Parameters
        ----------
        exposures : `list` [`ExposureRequest`]
            The exposure rows.

        Raises
        ------
        InvalidArgumentError
            If a row names another filter, or a light frame names none.
        """
        there = self._available_filters() if self._available_filters is not None else []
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

    def _plan_values(
        self,
        exposures: list[dict[str, Any]] | None,
        dither: dict[str, Any] | None,
        minimum_altitude_deg: float | None,
        start_at: str | None,
        framing: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """Turn the parts of a plan the app sent into the library's models.

        Parameters
        ----------
        exposures : `list` [`dict`] or `None`
            The exposure rows.
        dither : `dict` or `None`
            How to dither.
        minimum_altitude_deg : `float` or `None`
            The lowest altitude.
        start_at : `str` or `None`
            A fixed start, as an ISO 8601 time.
        framing : `dict` or `None`
            The field center, camera rotation and mosaic panels.

        Returns
        -------
        values : `dict` [`str`, `Any`]
            The parts that were given, by name.
        """
        message = "A value of the plan is not valid."
        values: dict[str, Any] = {}
        if exposures is not None:
            values["exposures"] = _model_list(ExposureRequest, exposures, message)
            self._refuse_missing_filters(values["exposures"])
        if dither is not None:
            values["dither"] = _model_list(DitherConfig, [dither], message)[0]
        if minimum_altitude_deg is not None:
            values["minimum_altitude_deg"] = minimum_altitude_deg
        if start_at is not None:
            values["start_at"] = start_at
        if framing is not None:
            values["framing"] = _model_list(Framing, [framing], message)[0]
        return values

    def create_observation(
        self,
        target: str,
        exposures: list[dict[str, Any]] | None = None,
        dither: dict[str, Any] | None = None,
        minimum_altitude_deg: float | None = None,
        start_at: str | None = None,
        framing: dict[str, Any] | None = None,
        notes: str | None = None,
    ) -> Observation:
        """Plan a target and announce it.

        A target the library does not hold yet is added from the catalog,
        with its position, first.

        Parameters
        ----------
        target : `str`
            The target's name.
        exposures : `list` [`dict`], optional
            The exposure rows. Left out, the plan has none yet.
        dither : `dict`, optional
            How to dither.
        minimum_altitude_deg : `float`, optional
            The lowest altitude to photograph the target at.
        start_at : `str`, optional
            A fixed start, as an ISO 8601 time.
        framing : `dict`, optional
            The field center, camera rotation and mosaic panels.
        notes : `str`, optional
            Free text.

        Returns
        -------
        observation : `Observation`
            The stored observation.
        """
        values = self._plan_values(exposures, dither, minimum_altitude_deg, start_at, framing)
        observation = self.wayfinder.planner.observations.create(
            self._target(target, from_catalog=True), notes=notes or "", **values
        )
        self._announce_observation(observation, "created")
        return label_observation(observation)

    def plan_again(self, observation_id: str) -> Observation:
        """Plan a target again, with the plan of an earlier observation.

        Parameters
        ----------
        observation_id : `str`
            The earlier observation.

        Returns
        -------
        observation : `Observation`
            The new observation. It has no night yet.
        """
        earlier = self._observation(observation_id)
        plan = earlier.plan
        observation = self.wayfinder.planner.observations.create(
            self._target(earlier.target_id),
            plan.exposures,
            dither=plan.dither,
            minimum_altitude_deg=plan.minimum_altitude_deg,
            framing=plan.framing,
        )
        self._announce_observation(observation, "created")
        return label_observation(observation)

    def edit_observation(
        self,
        observation_id: str,
        exposures: list[dict[str, Any]] | None = None,
        dither: dict[str, Any] | None = None,
        minimum_altitude_deg: float | None = None,
        start_at: str | None = None,
        framing: dict[str, Any] | None = None,
        notes: str | None = None,
        status: str | None = None,
        delete: bool = False,
        expected_revision: int | None = None,
    ) -> Observation:
        """Change or delete an observation and announce it.

        Parameters
        ----------
        observation_id : `str`
            The observation to change.
        exposures : `list` [`dict`], optional
            The new full list of exposure rows.
        dither : `dict`, optional
            The new dithering.
        minimum_altitude_deg : `float`, optional
            The new lowest altitude.
        start_at : `str`, optional
            The new fixed start, as an ISO 8601 time.
        framing : `dict`, optional
            The new field center, camera rotation and mosaic panels.
        notes : `str`, optional
            The new free text.
        status : `str`, optional
            ``"planned"`` accepts a suggestion, ``"dismissed"`` hides it
            until its evidence changes, and ``"suggested"`` brings it back.
        delete : `bool`, optional
            Remove the observation. It stands alone.
        expected_revision : `int`, optional
            The revision the caller last read.

        Returns
        -------
        observation : `Observation`
            The stored observation (as it was when removed, for a delete).

        Raises
        ------
        InvalidArgumentError
            If a delete comes with a change.
        """
        observations = self.wayfinder.planner.observations
        changes = self._plan_values(exposures, dither, minimum_altitude_deg, start_at, framing)
        if notes is not None:
            changes["notes"] = notes
        if status is not None:
            changes["status"] = status
        if delete and changes:
            raise InvalidArgumentError("delete cannot be combined with a change.")
        observation = self._observation(observation_id, expected_revision)
        if delete:
            observations.delete(observation)
            self._announce_observation(observation, "deleted")
            return label_observation(observation)
        observation = observations.update(observation, **changes)
        self._announce_observation(observation, status or "edited")
        return label_observation(observation)

    def add_to_tonight(self, observation_id: str) -> ObservationPackage:
        """Put an observation at the end of tonight's package.

        The package is made if there is none. An observation that has a
        night already is not moved: its target is planned again with the same
        plan, and that new observation is added.

        Parameters
        ----------
        observation_id : `str`
            The observation.

        Returns
        -------
        package : `ObservationPackage`
            Tonight's package.
        """
        observation = self._observation(observation_id)
        if observation.night is not None:
            observation = self.plan_again(observation_id)
        packages = self.wayfinder.planner.packages
        current = self._tonight()
        if current is None:
            package = packages.create(observing_night_id(time.time()), [observation])
        else:
            package = packages.update(current, observations=[*current.observations, observation])
        self._announce_package(package, "observations_changed")
        self._announce_observation(package.observations[-1], "planned")
        return label_package(package)

    def edit_package(
        self, package_id: str, observation_ids: list[str], expected_revision: int | None = None
    ) -> ObservationPackage:
        """Reorder a package, or take observations out, and announce it.

        Parameters
        ----------
        package_id : `str`
            The package to change.
        observation_ids : `list` [`str`]
            The observations to keep, in the new order. One left out stays
            planned, with no night.
        expected_revision : `int`, optional
            The revision the caller last read.

        Returns
        -------
        package : `ObservationPackage`
            The stored package.

        Raises
        ------
        NotFoundError
            If an id is not in the package.
        """
        package = self._package(package_id, expected_revision)
        members = {observation.id: observation for observation in package.observations}
        missing = [key for key in observation_ids if key not in members]
        if missing:
            raise NotFoundError(
                "Those observations are not in the package.", details={"observation_ids": missing}
            )
        changed = self.wayfinder.planner.packages.update(
            package, observations=[members[key] for key in observation_ids]
        )
        self._announce_package(changed, "observations_changed")
        for key in members.keys() - set(observation_ids):
            self._announce_observation(members[key], "edited")
        return label_package(changed)

    def tick_checklist_item(
        self,
        package_id: str,
        item_id: str,
        expected_revision: int | None = None,
        note: str | None = None,
        ticked_at: str | None = None,
    ) -> ObservationPackage:
        """Record that the user did one checklist item, and announce it.

        The library ticks an item when its ``ticked_at`` changes in the
        checklist the package is updated with.

        Parameters
        ----------
        package_id : `str`
            The package whose checklist holds the item.
        item_id : `str`
            The item to tick.
        expected_revision : `int`, optional
            The revision the caller last read.
        note : `str`, optional
            A note to keep with the item.
        ticked_at : `str`, optional
            When the user did it, as an ISO 8601 time. Now when left out.

        Returns
        -------
        package : `ObservationPackage`
            The stored package.

        Raises
        ------
        InvalidArgumentError
            If `ticked_at` is not an ISO 8601 time.
        NotFoundError
            If the package has no such item.
        """
        try:
            moment = datetime.fromisoformat(ticked_at) if ticked_at else datetime.now(UTC)
        except ValueError as error:
            raise InvalidArgumentError(
                f"ticked_at must be an ISO 8601 time, such as 2026-10-24T22:30:00+00:00; got {ticked_at!r}.",
                details={"ticked_at": ticked_at},
            ) from error
        package = self._package(package_id, expected_revision)
        if not any(item.item_id == item_id for item in package.checklist):
            raise NotFoundError(
                f"No checklist item {item_id!r} in package {package_id!r}.",
                details={"item_id": item_id, "package_id": package_id},
            )
        update = {"ticked_at": moment, **({} if note is None else {"note": note})}
        checklist = [
            item.model_copy(update=update) if item.item_id == item_id else item for item in package.checklist
        ]
        changed = self.wayfinder.planner.packages.update(package, checklist=checklist)
        self._announce_package(changed, "checklist_ticked")
        return label_package(changed)

    def _announce_package(self, package: ObservationPackage, change: str) -> None:
        """Announce one successful write of a package.

        Parameters
        ----------
        package : `ObservationPackage`
            The package the library returned.
        change : `str`
            What the write did.
        """
        if self._socket_manager is None:
            return
        self._socket_manager.broadcast_ui_event_sync(
            "plan:changed", {"packageId": package.id, "revision": package.revision, "changed": [change]}
        )

    def _announce_observation(self, observation: Observation, kind: str) -> None:
        """Announce one successful write of an observation.

        Parameters
        ----------
        observation : `Observation`
            The observation the library returned.
        kind : `str`
            What the write did.
        """
        if self._socket_manager is None:
            return
        self._socket_manager.broadcast_ui_event_sync(
            "observations:changed",
            {
                "observationId": observation.id,
                "targetId": observation.target_id,
                "kind": kind,
                "revision": observation.revision,
            },
        )
