"""Purpose: Serve the methods that read and change the plan of a night.

Description: The plan of a night is a schedule of observations, stored by the
planning library. ``Wayfinder.planner.schedules``
reads and changes the schedule,
and ``Wayfinder.planner.observations`` the observations in it and the ones
that wait for a night. This service is the adapter between the RPC route and
those groups: it turns the ids and JSON the app sends into the library's
objects (the revision the app last read goes onto the object), and after each
write that succeeds it tells every connected app window, so any open screen
can read again.

Two events are sent:

* ``plan:changed`` after a change to a schedule. Its payload is
  ``{schedule_id, revision, changed}``; ``changed`` lists what the write did:
  ``observations_changed`` or ``checklist_ticked``, or ``times`` when an
  expected start moved while nothing runs.
* ``observations:changed`` after a change to an observation. Its payload is
  ``{observation_id, target_id, kind, revision}``; ``kind`` is ``created``,
  ``edited``, ``deleted``, ``dismissed``, ``suggested`` or ``planned``. The
  suggestion refresh sends ``refreshed`` instead (see
  `suggestion_refresh_worker`).

Reads send no event. A write that names an out-of-date revision stores nothing
and sends no event: the library raises a conflict error, and this service lets
it pass up, so the caller gets the ``conflict`` error code with the current
revision in its details. Tonight comes from the library's `observing_night_id`,
never from the app.
"""

import logging
import time
from collections import Counter
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from astrometricslib import Target
from astrometricslib.arguments import observing_night_id
from astrometricslib.exceptions import AstrometricsError, InvalidArgumentError, NotFoundError
from backend.services.observatory.kept_reads import KeptReads
from backend.services.observatory.plan_views import (
    PROBLEM_CODES,
    NightEvent,
    NightMoon,
    Observation,
    ObservationSchedule,
    add_chips,
    end_by,
    label_observation,
    label_schedule,
    line_key,
    night_start,
)
from backend.services.observatory.target_facts import TargetFacts
from backend.services.subject_resolver import SubjectResolver
from wayfindinglib import (
    DitherConfig,
    ExposureRequest,
    Framing,
    ObservationTiming,
)
from wayfindinglib import Observation as LibraryObservation
from wayfindinglib import ObservationSchedule as LibrarySchedule

logger = logging.getLogger(__name__)


def _night_moon(schedule: Any) -> NightMoon | None:
    """Give the schedule's Moon in the words the apps read.

    Returns
    -------
    moon : `NightMoon` or `None`
        `None` when the night is not known.
    """
    moon = schedule.moon
    if moon is None:
        return None
    return NightMoon(
        illumination_percent=moon.illumination_percent,
        up_at_sunset=moon.is_up_at_sunset,
        rise_utc=moon.rise_at,
        set_utc=moon.set_at,
    )


_SAVING_S = 60.0
"""How much longer than one exposure the times may be off while a picture is
saved and counted."""

TOLD_AGAIN_S = 60.0
"""A start that moved by this much is announced, at most this often."""

PLANNED_STATUSES = ("planned", "running", "complete", "incomplete")
"""The statuses of a schedule the user made. The library also suggests one."""


_EXPECTED_TIMES = (
    "expected_start_utc",
    "expected_end_utc",
    "problem_kind",
    "problem_at_utc",
    "problem_target",
    "wait_kind",
    "wait_until_utc",
)
"""The fields of an observation that follow the clock."""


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
            Gives the filters the telescope has. Without it, none is known.
        """
        self._target_facts = TargetFacts(getattr(wayfinder, "astrometrics", None))
        self._available_filters = available_filters
        self.wayfinder = wayfinder
        self._socket_manager = socket_manager
        # The start times the apps were last told of, and when.
        self._told_starts: dict[str, datetime] = {}
        self._told_at = float("-inf")
        # By observation and when it was begun: when its pictures were last
        # counted by the live check's words, and the count.
        self._verdicts: dict[tuple[str, datetime], tuple[float, dict[str, int]]] = {}
        self._refresh_worker = refresh_worker
        self.step_label: Callable[[], str | None] = lambda: None
        """Set by the session, which knows how far the run is."""
        self.darks_live: Callable[[], dict[tuple[str, str, float | None], int]] = dict
        """Set by the session: by line (`line_key`), the frames seen taken
        tonight, which are counted before they are downloaded."""
        self.night_end_live: Callable[[], tuple[datetime, float] | None] = lambda: None
        # Gives a running night what was changed, in its own time.
        self.tonight_changed: Callable[[], None] = lambda: None
        """Set by the session: when what is under way ends, worked out from the
        picture being taken, and that picture's length in seconds."""
        # The Moon of each night in `_nights`, and each target's sky tonight.
        logs = getattr(getattr(wayfinder, "config", None), "get_logs_db_path", lambda: None)()
        self._kept = KeptReads(
            Path(logs).parent / "kept_plan_reads.json" if isinstance(logs, str) else None,
            self.announce_read_again,
        )

    def read_current_schedule(self) -> ObservationSchedule | None:
        """Read tonight's schedule for the apps, at once after a start.

        Returns
        -------
        schedule : `ObservationSchedule` or `None`
            As `current_schedule`. Right after a start it may be the one kept
            by the last run, without expected times.
        """

        def dump(schedule: ObservationSchedule | None) -> Any:
            """Turn the schedule into plain data, without its times of day.

            Returns
            -------
            data : `object`
                The schedule, under the night it is for.
            """
            if schedule is None:
                return {"night": None}
            data = schedule.model_dump(mode="json")
            for item in data["observations"]:
                for name in _EXPECTED_TIMES:
                    item[name] = None
                if item["chip"] is not None and item["chip"]["code"] in PROBLEM_CODES:
                    item["chip"] = None
            return {"night": schedule.night, "schedule": data}

        def load(data: Any) -> ObservationSchedule | None:
            """Turn kept data back into the schedule of tonight.

            Returns
            -------
            schedule : `ObservationSchedule`
                The kept one.

            Raises
            ------
            ValueError
                If it is of another night.
            """
            if data.get("night") != observing_night_id(time.time()):
                raise ValueError("The kept schedule is not tonight's.")
            return ObservationSchedule.model_validate(data["schedule"])

        schedule = self._kept.read("schedule", self.current_schedule, dump, load)
        live = self.night_end_live()
        if schedule is None or live is None:
            return schedule
        # The cards end where the session's "done about" does.
        end, exposure_s = live
        return end_by(schedule, end, exposure_s + _SAVING_S)

    def read_observations(
        self,
        status: str | list[str] | None = None,
        target: str | None = None,
        night: str | None = None,
        order_by: Literal["newest", "time", "gain"] | None = None,
        limit: int | None = None,
    ) -> list[Observation]:
        """List observations for the apps, at once after a start.

        Parameters
        ----------
        status, target, night, order_by, limit : optional
            As `list_observations`.

        Returns
        -------
        observations : `list` [`Observation`]
            As `list_observations`. Right after a start they may be the ones
            kept by the last run.
        """
        arguments = (status, target, night, order_by, limit)
        return self._kept.read(
            f"observations {arguments}",
            lambda: self.list_observations(*arguments),
            lambda found: [item.model_dump(mode="json") for item in found],
            lambda data: [Observation.model_validate(item) for item in data],
        )

    def announce_read_again(self) -> None:
        """Tell the apps that the plan they were given may have been old."""
        if self._socket_manager is None:
            return
        self._socket_manager.broadcast_ui_event_sync("plan:changed", {"changed": ["read"]})
        self._socket_manager.broadcast_ui_event_sync("observations:changed", {"kind": "read"})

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

    def _observation(self, observation_id: str, expected_revision: int | None = None) -> LibraryObservation:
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

    def _schedule(self, night: str, expected_revision: int | None = None) -> LibrarySchedule:
        """Find the schedule of a night, with the revision the app last read.

        Parameters
        ----------
        night : `str`
            The observing night.
        expected_revision : `int`, optional
            The revision the app last read. Left out, the stored revision.

        Returns
        -------
        schedule : `ObservationSchedule`
            The schedule.

        Raises
        ------
        NotFoundError
            If nothing is planned for that night.
        """
        schedule = self.wayfinder.planner.schedules.get(night)
        if not schedule.id:
            raise NotFoundError(f"Nothing is planned for the night of {night}.", details={"night": night})
        if expected_revision is not None:
            schedule = schedule.model_copy(update={"revision": expected_revision})
        return schedule

    def current_schedule(self) -> ObservationSchedule | None:
        """Read tonight's schedule.

        Returns
        -------
        schedule : `ObservationSchedule` or `None`
            Tonight's schedule with its observations, or `None` if none was
            made yet. A schedule the library suggests does not count.
            Reading never makes one.
        """
        schedule = self._tonight()
        return None if schedule is None else self._as_the_apps_read(schedule)

    def _as_the_apps_read(self, schedule: LibrarySchedule) -> ObservationSchedule:
        """Give a schedule of tonight its labels and expected times.

        Parameters
        ----------
        schedule : `ObservationSchedule`
            The library's record.

        Returns
        -------
        schedule : `ObservationSchedule`
            The same values, with what only the apps need.
        """
        # A listed schedule comes without the times of its night.
        if schedule.events is None:
            schedule = self.wayfinder.planner.schedules.get(schedule.night)
        labeled = label_schedule(schedule)
        self._target_facts.mark(labeled.observations)
        self._count_verdicts(labeled.observations)
        self._add_schedule(labeled, schedule)
        # What is wrong with a place in the night is known only now.
        add_chips(labeled.observations)
        return labeled

    def _count_verdicts(self, observations: list[Any]) -> None:
        """Count the words on the pictures of the observation being taken."""
        for item in observations:
            since = getattr(getattr(item, "captured", None), "started_at", None)
            if since is None:
                continue
            # A target the night has left keeps its count. Its frames are read
            # again only now and then, for pictures measured after it left.
            key = (getattr(item, "id", item.target_id), since)
            kept = self._verdicts.get(key)
            if item.status != "running" and kept is not None and time.monotonic() - kept[0] < 60.0:
                item.frame_verdicts = dict(kept[1])
                continue
            try:
                target = self.wayfinder.astrometrics.targets.get(item.target_id)
            except (AttributeError, AstrometricsError, OSError) as error:
                logger.debug("Could not count the pictures of %s: %s", item.target_id, error)
                continue
            words = [
                frame.quality.verdict
                for frame in (target.frames if target is not None else [])
                if frame.capture.started_at is not None
                and frame.capture.started_at >= since
                and frame.quality.verdict is not None
            ]
            item.frame_verdicts = dict(Counter(words))
            self._verdicts[key] = (time.monotonic(), item.frame_verdicts)

    def _add_schedule(self, labeled: ObservationSchedule, schedule: Any) -> None:
        """Give the apps what the library says of the night, under their names.

        Parameters
        ----------
        labeled : `ObservationSchedule`
            Tonight's labeled schedule; it and its observations are changed.
        schedule : `wayfindinglib.ObservationSchedule`
            The library's schedule, with the times of its night.
        """
        labeled.night_starts_utc = night_start(schedule)
        labeled.sunset_utc = schedule.sunset_at
        labeled.dark_starts_utc = schedule.dark_start_at
        labeled.dark_ends_utc = schedule.dark_end_at
        labeled.sunrise_utc = schedule.sunrise_at
        labeled.moon = _night_moon(schedule)
        live = self.darks_live()
        for row in labeled.night_darks:
            row.frames_taken = max(row.frames_taken, min(live.get(line_key(row), 0), row.count))
        # A wait stands before the next observation that is set up or taken.
        gaps: dict[str, float] = {}
        waited: float | None = None
        for event in schedule.events or []:
            if event.kind == "gap" and event.state != "done":
                waited = event.duration_s
            elif waited is not None and event.observation_id is not None:
                gaps[event.observation_id], waited = waited, None
        flips: dict[str, datetime | None] = {}
        for item in labeled.observations:
            expected = item.expected
            if expected is None:
                continue
            item.expected_start_utc = expected.start_at
            item.expected_end_utc = expected.end_at
            item.problem_kind = expected.problem_kind
            item.problem_at_utc = expected.problem_at
            item.problem_target = expected.problem_target
            item.wait_kind = expected.wait_kind
            item.wait_until_utc = expected.wait_until
            item.gap_before_min = round(gaps[item.id] / 60.0) if item.id in gaps else None
            item.moon_distance_deg = expected.moon_distance_deg
            item.moon_is_close = expected.is_moon_close
            flips[item.id] = expected.meridian_flip_at
        labeled.night_events = [
            NightEvent(
                kind=event.kind,
                state=event.state,
                start_utc=event.start_at,
                end_utc=event.end_at,
                duration_s=event.duration_s,
                observation_id=event.observation_id,
                # The words the header shows for what the telescope does.
                step=None if event.step is None else self.step_label(),
                meridian_flip_utc=flips.get(event.observation_id) if event.kind == "target" else None,
            )
            for event in schedule.events or []
        ]

    def forget_kept_reads(self) -> None:
        """Drop the kept answers, such as after the observatory moved."""
        self._kept.changed()

    def night_moon(self) -> NightMoon | None:
        """Give the Moon of the night that the plan shows.

        Returns
        -------
        moon : `NightMoon` or `None`
            As the schedule's. `None` when the site is not known.
        """
        return _night_moon(self.wayfinder.planner.schedules.get(observing_night_id(time.time())))

    def tonight_start(self) -> datetime | None:
        """Give the telescope's noon with which the present night began.

        A picture taken from then on is from tonight, on every screen
        (`night_starts_utc` of the schedule).

        Returns
        -------
        noon : `datetime` or `None`
            `None` when the site is not known.
        """
        return night_start(self.wayfinder.planner.schedules.get(observing_night_id(time.time())))

    def night_times(self) -> dict[str, datetime]:
        """Give the Sun's times of the night that the plan shows.

        Returns
        -------
        times : `dict` [`str`, `datetime`]
            ``sunset_utc``, ``dark_starts_utc``, ``dark_ends_utc`` and
            ``sunrise_utc``; one the night does not have is left out.
        """
        schedule = self.wayfinder.planner.schedules.get(observing_night_id(time.time()))
        times = {
            "sunset_utc": schedule.sunset_at,
            "dark_starts_utc": schedule.dark_start_at,
            "dark_ends_utc": schedule.dark_end_at,
            "sunrise_utc": schedule.sunrise_at,
        }
        return {name: moment for name, moment in times.items() if moment is not None}

    def warm_sky(self) -> None:
        """Read tonight's schedule as the apps do.

        So that the first look at the plan does not wait for the altitudes and
        the frames behind it.
        """
        self.current_schedule()

    def last_schedule(self) -> ObservationSchedule | None:
        """Read the newest schedule up to tonight.

        A session that waits for its darks may be resumed the next day, when
        tonight has no schedule of its own.

        Returns
        -------
        schedule : `ObservationSchedule` or `None`
            The schedule, or `None` if none was ever made.
        """
        tonight = observing_night_id(time.time())
        schedules = [
            schedule
            for schedule in self.wayfinder.planner.schedules.query(status=PLANNED_STATUSES)
            if schedule.night <= tonight
        ]
        if not schedules:
            return None
        # A listed schedule comes without what is worked out, such as the
        # darks taken.
        night = max(schedules, key=lambda item: item.night).night
        return label_schedule(self.wayfinder.planner.schedules.get(night))

    def _tonight(self) -> LibrarySchedule | None:
        """Read tonight's schedule as the library gives it.

        Returns
        -------
        schedule : `ObservationSchedule` or `None`
            The schedule, or `None` if none was made yet.
        """
        page = self.wayfinder.planner.schedules.query(
            night=observing_night_id(time.time()), status=PLANNED_STATUSES
        )
        return page[0] if len(page) else None

    def list_observations(
        self,
        status: str | list[str] | None = None,
        target: str | None = None,
        night: str | None = None,
        order_by: Literal["newest", "time", "gain"] | None = None,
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
        found = [
            label_observation(item)
            for item in self.wayfinder.planner.observations.query(
                status=status,
                target=self._filter_target(target),
                night=night,
                order_by=order_by,
                limit=limit,
            )
        ]
        self._target_facts.mark(found)
        return found

    def _plan_values(
        self,
        exposures: list[ExposureRequest] | None,
        dither: DitherConfig | None,
        minimum_altitude_deg: float | None,
        timing: ObservationTiming | None,
        timing_at: str | None,
        framing: Framing | None,
    ) -> dict[str, Any]:
        """Collect the parts of a plan that were given.

        Parameters
        ----------
        exposures : `list` [`ExposureRequest`] or `None`
            The exposure rows.
        dither : `DitherConfig` or `None`
            How to dither.
        minimum_altitude_deg : `float` or `None`
            The lowest altitude.
        timing : `ObservationTiming` or `None`
            ``"SOONEST"``, ``"START_AT"`` or ``"FINISH_BY"``.
        timing_at : `str` or `None`
            The time of ``START_AT`` or ``FINISH_BY``, as ISO 8601.
        framing : `Framing` or `None`
            The field center, camera rotation and mosaic panels.

        Returns
        -------
        values : `dict` [`str`, `Any`]
            The parts that were given, by name.
        """
        given = {
            "exposures": exposures,
            "dither": dither,
            "minimum_altitude_deg": minimum_altitude_deg,
            "timing": timing,
            "timing_at": timing_at,
            "framing": framing,
        }
        values = {name: value for name, value in given.items() if value is not None}
        return values

    def create_observation(
        self,
        target: str,
        exposures: list[ExposureRequest] | None = None,
        dither: DitherConfig | None = None,
        minimum_altitude_deg: float | None = None,
        timing: ObservationTiming | None = None,
        timing_at: str | None = None,
        framing: Framing | None = None,
        notes: str | None = None,
    ) -> Observation:
        """Plan a target and announce it.

        A target the library does not hold yet is added from the catalog,
        with its position, first.

        Parameters
        ----------
        target : `str`
            The target's name.
        exposures : `list` [`ExposureRequest`], optional
            The exposure rows. Left out, the plan has none yet.
        dither : `DitherConfig`, optional
            How to dither.
        minimum_altitude_deg : `float`, optional
            The lowest altitude to photograph the target at.
        timing : `ObservationTiming`, optional
            ``"SOONEST"``, ``"START_AT"`` or ``"FINISH_BY"``.
        timing_at : `str`, optional
            The time to start at or to finish by, as ISO 8601.
        framing : `Framing`, optional
            The field center, camera rotation and mosaic panels.
        notes : `str`, optional
            Free text.

        Returns
        -------
        observation : `Observation`
            The stored observation.
        """
        values = self._plan_values(exposures, dither, minimum_altitude_deg, timing, timing_at, framing)
        observation = self.wayfinder.planner.observations.create(
            self._target(target, from_catalog=True), notes=notes or "", **values
        )
        self._announce_observation(observation, "created")
        return label_observation(observation)

    def plan_again(self, observation_id: str) -> Observation:
        """Plan a target again, with the plan and note of an earlier one.

        Parameters
        ----------
        observation_id : `str`
            The earlier observation.

        Returns
        -------
        observation : `Observation`
            The new observation. It has no night yet. It has no rows for
            filters the telescope does not have.
        """
        earlier = self._observation(observation_id)
        plan = earlier.plan
        # A past night may have used a filter that is not set up now. Those
        # rows are left out: the rest is planned, or nothing to fill in.
        there = self._available_filters() if self._available_filters is not None else []
        rows = [
            row
            for row in plan.exposures
            if not there
            or row.filter in there
            or (row.filter.name == "NONE" and str(row.frame_type) != "LIGHT")
        ]
        observation = self.wayfinder.planner.observations.create(
            self._target(earlier.target_id),
            rows,
            dither=plan.dither,
            minimum_altitude_deg=plan.minimum_altitude_deg,
            framing=plan.framing,
            notes=earlier.notes,
        )
        self._announce_observation(observation, "created")
        return label_observation(observation)

    def edit_observation(
        self,
        observation_id: str,
        exposures: list[ExposureRequest] | None = None,
        dither: DitherConfig | None = None,
        minimum_altitude_deg: float | None = None,
        timing: ObservationTiming | None = None,
        timing_at: str | None = None,
        framing: Framing | None = None,
        notes: str | None = None,
        status: Literal["planned", "dismissed", "suggested", "complete"] | None = None,
        delete: bool = False,
        expected_revision: int | None = None,
    ) -> Observation:
        """Change or delete an observation and announce it.

        Parameters
        ----------
        observation_id : `str`
            The observation to change.
        exposures : `list` [`ExposureRequest`], optional
            The new full list of exposure rows.
        dither : `DitherConfig`, optional
            The new dithering.
        minimum_altitude_deg : `float`, optional
            The new lowest altitude.
        timing : `ObservationTiming`, optional
            The new ``"SOONEST"``, ``"START_AT"`` or ``"FINISH_BY"``.
        timing_at : `str`, optional
            The new time to start at or to finish by, as ISO 8601.
        framing : `Framing`, optional
            The new field center, camera rotation and mosaic panels.
        notes : `str`, optional
            The new free text.
        status : `str`, optional
            ``"planned"`` accepts a suggestion, ``"dismissed"`` hides it
            until its evidence changes, ``"suggested"`` brings it back, and
            ``"complete"`` marks one of a night finished.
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
        changes = self._plan_values(exposures, dither, minimum_altitude_deg, timing, timing_at, framing)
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
            self.tonight_changed()
            return label_observation(observation)
        observation = observations.update(observation, **changes)
        self._announce_observation(observation, status or "edited")
        self.tonight_changed()
        return label_observation(observation)

    def add_to_tonight(self, observation_id: str) -> ObservationSchedule:
        """Put an observation at the end of tonight's schedule.

        The schedule is made if there is none. An observation that has a
        night already is not moved: its target is planned again with the same
        plan, and that new observation is added.

        Parameters
        ----------
        observation_id : `str`
            The observation.

        Returns
        -------
        schedule : `ObservationSchedule`
            Tonight's schedule.
        """
        observation = self._observation(observation_id)
        if observation.night is not None:
            observation = self.plan_again(observation_id)
        schedules = self.wayfinder.planner.schedules
        current = self._tonight()
        if current is None:
            schedule = schedules.create(observing_night_id(time.time()), [observation])
        else:
            schedule = schedules.update(current, observations=[*current.observations, observation])
        self._announce_schedule(schedule, "observations_changed")
        self._announce_observation(schedule.observations[-1], "planned")
        self.tonight_changed()
        return self._as_the_apps_read(schedule)

    def arrange_schedule(self) -> ObservationSchedule:
        """Sort tonight's schedule for the least air mass, or build it.

        Returns
        -------
        schedule : `ObservationSchedule`
            Tonight's schedule as stored.
        """
        schedule = self.wayfinder.planner.schedules.arrange(night=observing_night_id(time.time()))
        self._announce_schedule(schedule, "observations_changed")
        return self._as_the_apps_read(schedule)

    def edit_schedule(
        self,
        night: str | None = None,
        observation_ids: list[str] | None = None,
        expected_revision: int | None = None,
        calibration: list[ExposureRequest] | None = None,
    ) -> ObservationSchedule:
        """Reorder a schedule, take observations out or set its calibration.

        The change is announced.

        Parameters
        ----------
        night : `str`, optional
            The observing night of the schedule to change. Tonight when left
            out.
        observation_ids : `list` [`str`], optional
            The observations to keep, in the new order. One left out loses
            its night: it stays planned, or is a suggestion again when Auto
            schedule put it in and nobody changed it. Left out, they stay.
        expected_revision : `int`, optional
            The revision the caller last read.
        calibration : `list` [`ExposureRequest`], optional
            The whole new list of the night's own calibration frames, with
            no target: dark, flat and bias rows. Left out, they stay.
            Tonight's schedule is made for them when it has none.

        Returns
        -------
        schedule : `ObservationSchedule`
            The stored schedule.

        Raises
        ------
        NotFoundError
            If an id is not in the schedule.
        InvalidArgumentError
            If there is nothing to change.
        """
        if observation_ids is None and calibration is None:
            raise InvalidArgumentError("Give observation_ids or calibration to change.")
        tonight = observing_night_id(time.time())
        night = night or tonight
        schedules = self.wayfinder.planner.schedules
        if calibration and night == tonight and not schedules.get(night).id:
            schedules.create(night)
            expected_revision = None
        schedule = self._schedule(night, expected_revision)
        members = {observation.id: observation for observation in schedule.observations}
        kept = list(members) if observation_ids is None else observation_ids
        missing = [key for key in kept if key not in members]
        if missing:
            raise NotFoundError(
                "Those observations are not in the schedule.", details={"observation_ids": missing}
            )
        changes: dict[str, Any] = {}
        if observation_ids is not None:
            changes["observations"] = [members[key] for key in observation_ids]
        if calibration is not None:
            changes["calibration"] = calibration
        changed = schedules.update(schedule, **changes)
        self._announce_schedule(changed, "observations_changed")
        for key in members.keys() - set(kept):
            self._announce_observation(members[key], "edited")
        if night == tonight:
            self.tonight_changed()
        return self._as_the_apps_read(changed)

    def note_sent(self) -> None:
        """Have the screens read tonight again once the telescope got the plan.

        Sending marks what is new on the telescope, which changes its revision.
        """
        schedule = self._tonight()
        if schedule is not None and schedule.observations:
            self._announce_observation(schedule.observations[-1], "edited")

    def _announce_schedule(self, schedule: ObservationSchedule, change: str) -> None:
        """Announce one successful write of a schedule.

        Parameters
        ----------
        schedule : `ObservationSchedule`
            The schedule the library returned.
        change : `str`
            What the write did.
        """
        self._kept.changed()
        if self._socket_manager is None:
            return
        self._socket_manager.broadcast_ui_event_sync(
            "plan:changed", {"schedule_id": schedule.id, "revision": schedule.revision, "changed": [change]}
        )

    def announce_moved_times(self, schedule: Any) -> None:
        """Tell the apps to read the plan when an expected start has moved.

        While nothing runs, the times of tonight's schedule move on with the
        clock and nothing is written. An app that reads the plan only when
        told of a change would show old ones. Called while no session runs.

        Parameters
        ----------
        schedule : `ObservationSchedule` or `None`
            Tonight's schedule as just read.
        """
        starts = {
            item.id: item.expected_start_utc
            for item in getattr(schedule, "observations", None) or []
            if getattr(item, "light_left_s", 0.0) > 0 and item.expected_start_utc is not None
        }
        told, now = self._told_starts, time.monotonic()
        # The first times of an observation are the ones the apps read anyway.
        self._told_starts = {key: told.get(key, start) for key, start in starts.items()}
        moved = any(
            abs((start - self._told_starts[key]).total_seconds()) >= TOLD_AGAIN_S
            for key, start in starts.items()
        )
        if not moved or now - self._told_at < TOLD_AGAIN_S or self._socket_manager is None:
            return
        self._told_starts, self._told_at = starts, now
        self._socket_manager.broadcast_ui_event_sync(
            "plan:changed", {"schedule_id": schedule.id, "revision": schedule.revision, "changed": ["times"]}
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
        self._kept.changed()
        if self._socket_manager is None:
            return
        self._socket_manager.broadcast_ui_event_sync(
            "observations:changed",
            {
                "observation_id": observation.id,
                "target_id": observation.target_id,
                "kind": kind,
                "revision": observation.revision,
            },
        )
