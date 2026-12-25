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

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from astrometricslib import Target
from astrometricslib.arguments import observing_night_id
from astrometricslib.exceptions import AstrometricsError, InvalidArgumentError, NotFoundError
from backend.services.observatory.kept_reads import KeptReads
from backend.services.observatory.outlook import Outlook, outlook
from backend.services.observatory.plan_views import NightEvent, NightMoon, label_observation, label_package
from backend.services.observatory.run_times import Job, PastRun, SkySample, night_events, run_times
from backend.services.observatory.setup_clock import running_first
from backend.services.observatory.target_facts import TargetFacts
from backend.services.subject_resolver import SubjectResolver
from wayfindinglib import DitherConfig, ExposureRequest, Framing, Observation, ObservationPackage

logger = logging.getLogger(__name__)

OUTLOOKS_KEPT = 64
"""How many answers about what exposures would add are kept."""

SKY_STEP_MINUTES = 10.0
"""The spacing of the altitudes a day is looked at with."""

_LEFT_OUT_STARTS = ("Skipped by you", "Left out tonight")
"""How the library's reason starts for a target the night will not come back
to."""


CLOSE_MOON_DEG = 30.0
"""The Moon is close within this angle. In the usual model of a moonlit sky
(Krisciunas and Schaefer, 1991), the sky 30 degrees from the Moon is about 2.5
times as bright as 90 degrees away, and it brightens fast closer in."""

CLOSE_MOON_LIT = 0.5
"""A close Moon counts only when more of it than this is lit. A thinner Moon
gives under a tenth of the light of a full one."""


@dataclass
class TargetSky:
    """What the night's sky holds for one target, apart from its altitudes."""

    moon: list[tuple[datetime, float, float, float]] = field(default_factory=list)
    """Each step's time, Sun and target altitude, and distance to the Moon."""

    crossings: list[tuple[datetime, datetime]] = field(default_factory=list)
    """When it crosses the meridian, and when the mount then changes sides."""

    def flip_between(self, start: datetime, end: datetime) -> datetime | None:
        """Say when the mount changes sides while pictures are taken.

        Returns
        -------
        flip : `datetime` or `None`
            `None` when the pictures start after the meridian or end before
            the change.
        """
        return next((due for crossing, due in self.crossings if start < crossing and due < end), None)

    def moon_distance(self, start: datetime | None, end: datetime | None, floor_deg: float) -> float | None:
        """Give the distance to the Moon at the middle of the target's time.

        Parameters
        ----------
        start, end : `datetime` or `None`
            The expected time, when the target has one.
        floor_deg : `float`
            The lowest altitude it is taken at.

        Returns
        -------
        degrees : `float` or `None`
            `None` when it has no expected time and is never high enough in
            full darkness.
        """
        if start is not None and end is not None:
            middle = start + (end - start) / 2
            nearest = min(self.moon, key=lambda row: abs(row[0] - middle), default=None)
            return None if nearest is None else round(nearest[3])
        high = self._usable(floor_deg)
        return round(high[len(high) // 2][3]) if high else None

    def _usable(self, floor_deg: float) -> list[tuple[datetime, float, float, float]]:
        """Give the steps with the target high enough in full darkness.

        Returns
        -------
        rows : `list` [`tuple`]
            As in `moon`.
        """
        return [row for row in self.moon if row[1] <= -18.0 and row[2] >= floor_deg]

    def is_moon_close(
        self,
        start: datetime | None,
        end: datetime | None,
        floor_deg: float,
        lit_fraction: float,
        moon_up: list[tuple[datetime, datetime]],
    ) -> bool:
        """Say whether moonlight is likely to spoil the target's pictures.

        Parameters
        ----------
        start, end : `datetime` or `None`
            The expected time, when the target has one.
        floor_deg : `float`
            The lowest altitude it is taken at.
        lit_fraction : `float`
            The lit part of the Moon, from 0 to 1.
        moon_up : `list` [`tuple` [`datetime`, `datetime`]]
            When the Moon is above the horizon.

        Returns
        -------
        is_close : `bool`
            `True` within `CLOSE_MOON_DEG` of a Moon more than
            `CLOSE_MOON_LIT` lit that is up during the expected time or,
            without one, at some usable step.
        """
        distance = self.moon_distance(start, end, floor_deg)
        if distance is None or distance > CLOSE_MOON_DEG or lit_fraction <= CLOSE_MOON_LIT:
            return False
        if start is not None and end is not None:
            return any(rises < end and start < sets for rises, sets in moon_up)
        return any(rises <= row[0] <= sets for row in self._usable(floor_deg) for rises, sets in moon_up)


def _moon_up(moon: Any) -> list[tuple[datetime, datetime]]:
    """Give when the Moon is above the horizon.

    Parameters
    ----------
    moon : `object`
        The library's account of the Moon over a span.

    Returns
    -------
    spans : `list` [`tuple` [`datetime`, `datetime`]]
        The start and end of each.
    """
    return [
        (datetime.fromisoformat(span.start), datetime.fromisoformat(span.end)) for span in moon.above_horizon
    ]


class RunProgress:
    """What the session says about the run, for the expected times."""

    def __init__(
        self,
        target_id: str | None = None,
        setup_s: Callable[[list[str]], list[float]] | None = None,
        began: datetime | None = None,
        is_running: bool = False,
        step_label: str | None = None,
        setup_done_s: float | None = None,
        setup_taken_s: dict[str, float] | None = None,
    ) -> None:
        """Keep the parts.

        Parameters
        ----------
        target_id : `str`, optional
            The target being taken.
        setup_s : callable, optional
            Gives the setup time still to come before each observation.
        began : `datetime`, optional
            When the target being taken was started on.
        is_running : `bool`, optional
            Whether a session runs.
        """
        self.target_id = target_id
        self.setup_s = setup_s
        self.began = began
        self.is_running = is_running
        self.step_label = step_label
        self.setup_done_s = setup_done_s
        self.setup_taken_s = setup_taken_s or {}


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


def _before(observations: list[Any], item: Any) -> Any:
    """Give the observation before one in the plan.

    Returns
    -------
    observation : `object` or `None`
        `None` for the first one.
    """
    place = next((index for index, other in enumerate(observations) if other.id == item.id), 0)
    return observations[place - 1] if place else None


def _past_run(item: Any, setup_taken_s: dict[str, float]) -> PastRun:
    """Give what is known of an observation that is not to be taken any more.

    Returns
    -------
    run : `PastRun`
        With the times of its pictures, when it has any.
    """
    captured = getattr(item, "captured", None)
    if captured is None:
        return PastRun(item.id)
    return PastRun(
        item.id,
        getattr(captured, "started_at", None),
        getattr(captured, "ended_at", None),
        getattr(captured, "exposure_s", 0.0) or 0.0,
        setup_taken_s.get(item.target_id),
    )


def lights_left_s(observation: Observation) -> float:
    """Give the time the pictures of the sky still take.

    Darks are taken after all targets, so they count for no target's times.

    Returns
    -------
    seconds : `float`
        The time of the light rows left.
    """
    rows = getattr(observation.remaining, "exposures", None)
    if not rows:
        return observation.remaining.time_s
    planned = observation.plan.exposures
    return sum(
        left.time_s for row, left in zip(planned, rows, strict=False) if str(row.frame_type) == "LIGHT"
    )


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
            Gives the filters of the equipment in use. Without it, or with
            none set, filters are not checked.
        """
        self._outlooks: dict[tuple, Outlook] = {}
        self._target_facts = TargetFacts(getattr(wayfinder, "astrometrics", None))
        self.wayfinder = wayfinder
        self._available_filters = available_filters
        self._socket_manager = socket_manager
        self._refresh_worker = refresh_worker
        self.run_progress: Callable[[], RunProgress] = RunProgress
        """Set by the session, which knows how far the run is."""
        self._nights: dict[datetime, dict[str, datetime]] = {}
        # The Moon of each night in `_nights`, and each target's sky tonight.
        self._moons: dict[datetime, Any] = {}
        self._target_skies: dict[str, TargetSky] = {}
        # When the noon was worked out, the noon, and until when it holds.
        self._noon: tuple[datetime, datetime, datetime] | None = None
        self._sky: tuple[tuple[str, ...], datetime, dict[str, list[SkySample]]] | None = None
        logs = getattr(getattr(wayfinder, "config", None), "get_logs_db_path", lambda: None)()
        self._kept = KeptReads(
            Path(logs).parent / "kept_plan_reads.json" if isinstance(logs, str) else None,
            self._announce_read_again,
        )

    def read_current_package(self) -> ObservationPackage | None:
        """Read tonight's package for the apps, at once after a start.

        Returns
        -------
        package : `ObservationPackage` or `None`
            As `current_package`. Right after a start it may be the one kept
            by the last run, without expected times.
        """

        def dump(package: ObservationPackage | None) -> Any:
            """Turn the package into plain data, without its times of day.

            Returns
            -------
            data : `object`
                The package, under the night it is for.
            """
            if package is None:
                return {"night": None}
            data = package.model_dump(mode="json")
            for item in data["observations"]:
                for name in _EXPECTED_TIMES:
                    item[name] = None
            return {"night": package.night, "package": data}

        def load(data: Any) -> ObservationPackage | None:
            """Turn kept data back into the package of tonight.

            Returns
            -------
            package : `ObservationPackage`
                The kept one.

            Raises
            ------
            ValueError
                If it is of another night.
            """
            if data.get("night") != observing_night_id(time.time()):
                raise ValueError("The kept package is not tonight's.")
            return ObservationPackage.model_validate(data["package"])

        return self._kept.read("package", self.current_package, dump, load)

    def read_observations(
        self,
        status: str | list[str] | None = None,
        target: str | None = None,
        night: str | None = None,
        order_by: str | None = None,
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

    def _announce_read_again(self) -> None:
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
        return None if package is None else self._as_the_apps_read(package)

    def _as_the_apps_read(self, package: ObservationPackage) -> ObservationPackage:
        """Give a package of tonight its labels and expected times.

        Parameters
        ----------
        package : `ObservationPackage`
            The library's record.

        Returns
        -------
        package : `ObservationPackage`
            The same values, with what only the apps need.
        """
        labeled = label_package(package)
        self._target_facts.mark(labeled.observations)
        night = self._night_times(datetime.now(UTC))
        for name, moment in night.items():
            setattr(labeled, name, moment)
        self._add_run_times(labeled, night)
        labeled.moon = self._night_moon(night)
        return labeled

    def _night_moon(self, night: dict[str, datetime]) -> NightMoon | None:
        """Give the Moon between sunset and sunrise, from the night's report.

        Returns
        -------
        moon : `NightMoon` or `None`
            `None` when the night is not known.
        """
        moon = self._moons.get(self._night_noon(datetime.now(UTC)))
        sunset, sunrise = night.get("sunset_utc"), night.get("sunrise_utc")
        if moon is None or sunset is None or sunrise is None:
            return None
        up = _moon_up(moon)
        return NightMoon(
            illumination_percent=round(moon.illumination_fraction * 100.0),
            up_at_sunset=any(rises <= sunset < sets for rises, sets in up),
            rise_utc=next((rises for rises, _sets in up if sunset < rises < sunrise), None),
            set_utc=next((sets for _rises, sets in up if sunset < sets < sunrise), None),
        )

    def _add_run_times(self, package: ObservationPackage, night: dict[str, datetime] | None = None) -> None:
        """Set the expected start, end and problem of each observation.

        Parameters
        ----------
        package : `ObservationPackage`
            Tonight's labeled package; its observations are changed.
        night : `dict` [`str`, `datetime`], optional
            The night's times, from `_night_times`.
        """
        unfinished = [
            item
            for item in package.observations
            if item.status in ("planned", "running")
            and not str(item.reason).startswith(_LEFT_OUT_STARTS)
            and item.remaining is not None
            and lights_left_s(item) > 0
        ]
        progress = self.run_progress()
        order = running_first([item.target_id for item in unfinished], progress.target_id)
        unfinished = [unfinished[place] for place in order]
        ids = [item.target_id for item in unfinished]
        setups = progress.setup_s(ids) if progress.setup_s else [0.0] * len(ids)
        began, done_s = progress.began, progress.setup_done_s or 0.0
        # Later observations of the job under way were set up with its first:
        # their pictures follow on the ones already taken.
        earlier = _before(package.observations, unfinished[0]) if unfinished else None
        if earlier is not None and earlier.target_id == progress.target_id and began is not None:
            ended = getattr(getattr(earlier, "captured", None), "ended_at", None)
            if ended is not None and earlier not in unfinished:
                began, done_s = ended, 0.0
        sky = self._sky_samples([item.target_id for item in package.observations])
        lowest = self._lowest_altitude_deg()
        jobs = []
        for index, item in enumerate(unfinished):
            own = item.plan.minimum_altitude_deg
            timing = getattr(item.plan, "timing", "SOONEST")
            floors = [value for value in (own, lowest) if value is not None]
            jobs.append(
                Job(
                    observation_id=item.id,
                    exposures_s=lights_left_s(item),
                    setup_s=setups[index],
                    floor_deg=max(floors, default=0.0),
                    sky=sky.get(item.target_id, []),
                    began=began if index == 0 and item.target_id == progress.target_id else None,
                    target_id=item.target_id,
                    timing=str(getattr(timing, "value", timing)),
                    timing_at=getattr(item.plan, "timing_at", None),
                    setup_done_s=done_s,
                )
            )
        night = night or {}
        times = run_times(
            jobs,
            datetime.now(UTC),
            is_running=progress.is_running,
            dark_starts=night.get("dark_starts_utc"),
            dark_ends=night.get("dark_ends_utc"),
        )
        for item in unfinished:
            expected = times.get(item.id)
            if expected is not None:
                item.expected_start_utc = expected.pictures_from or expected.start
                item.expected_end_utc = expected.end
                item.problem_kind = expected.problem_kind
                item.problem_at_utc = expected.problem_at
                item.problem_target = expected.problem_target
                item.wait_kind = expected.wait_kind
                item.wait_until_utc = expected.wait_until
                item.gap_before_min = expected.gap_min
        moon = self._moons.get(self._night_noon(datetime.now(UTC)))
        for item in package.observations:
            seen = self._target_skies.get(item.target_id)
            if seen is None:
                continue
            floors = [value for value in (item.plan.minimum_altitude_deg, lowest) if value is not None]
            when = (item.expected_start_utc, item.expected_end_utc, max(floors, default=0.0))
            item.moon_distance_deg = seen.moon_distance(*when)
            if moon is not None:
                item.moon_is_close = seen.is_moon_close(*when, moon.illumination_fraction, _moon_up(moon))
        darks = getattr(package, "night_darks", [])
        darks_left_s = sum(row.exposure_s * max(row.count - row.frames_taken, 0) for row in darks)
        total_s = sum(row.exposure_s * row.count for row in darks)
        events = night_events(
            [item.id for item in unfinished],
            times,
            past=[
                # One setup for the observations of a target in a row.
                _past_run(
                    item,
                    {}
                    if getattr(_before(package.observations, item), "target_id", None) == item.target_id
                    else progress.setup_taken_s,
                )
                for item in package.observations
                if item not in unfinished
            ],
            left_s={item.id: lights_left_s(item) for item in unfinished},
            running_id=next((item.id for item in unfinished if item.target_id == progress.target_id), None),
            step=progress.step_label,
            darks_s=(darks_left_s or total_s) if darks else None,
            darks_left=darks_left_s > 0,
            is_running=progress.is_running,
            dark_starts=night.get("dark_starts_utc"),
            dark_ends=night.get("dark_ends_utc"),
        )
        flips = {
            item.id: self._target_skies[item.target_id].flip_between(
                item.expected_start_utc, item.expected_end_utc
            )
            for item in unfinished
            if item.target_id in self._target_skies and item.expected_start_utc is not None
        }
        package.night_events = [
            NightEvent(
                kind=event.kind,
                state=event.state,
                start_utc=event.start,
                end_utc=event.end,
                duration_s=event.duration_s,
                observation_id=event.observation_id,
                step=event.step,
                meridian_flip_utc=flips.get(event.observation_id) if event.kind == "target" else None,
            )
            for event in events
        ]

    def night_times(self) -> dict[str, datetime]:
        """Give the Sun's times of the night that the plan shows.

        Returns
        -------
        times : `dict` [`str`, `datetime`]
            As `_night_times`.
        """
        return self._night_times(datetime.now(UTC))

    def _night_times(self, now: datetime) -> dict[str, datetime]:
        """Give the sunset, full darkness and sunrise of the night to come.

        Parameters
        ----------
        now : `datetime`
            The present moment. During a night, that night's times are given;
            after its sunrise, the next night's.

        Returns
        -------
        times : `dict` [`str`, `datetime`]
            ``sunset_utc``, ``dark_starts_utc``, ``dark_ends_utc`` and
            ``sunrise_utc``; one the night does not have is left out.
        """
        return self._times_after(self._night_noon(now))

    def _night_noon(self, now: datetime) -> datetime:
        """Give the noon before the night that the plan shows.

        It is the noon of the Sun at the telescope, 12 hours before the middle
        of the night. The clock of this computer may be in another time zone.

        Returns
        -------
        noon : `datetime`
            That of the night in progress; after its sunrise, the next one's.
        """
        kept = self._noon
        if kept is not None and kept[0] <= now < kept[2]:
            return kept[1]
        # Half an hour, because the library gives at most 150 steps.
        events, _moon = self._sun_events(now - timedelta(hours=24), now + timedelta(hours=48), 30)
        sunrise = min((time for name, time in events if name == "sunrise_utc" and time > now), default=None)
        sunsets = [time for name, time in events if name == "sunset_utc"]
        sunset = None if sunrise is None else max((time for time in sunsets if time < sunrise), default=None)
        if sunrise is None or sunset is None:
            # The site is not known, or the Sun does not set: a day from now.
            return now.replace(minute=0, second=0, microsecond=0)
        middle = sunset + (sunrise - sunset) / 2
        noon = (middle - timedelta(hours=12)).replace(second=0, microsecond=0)
        self._noon = (now, noon, sunrise)
        return noon

    def _times_after(self, noon: datetime) -> dict[str, datetime]:
        """Read the Sun's times of the day that follows a noon, once.

        Returns
        -------
        times : `dict` [`str`, `datetime`]
            As `_night_times`.
        """
        if noon in self._nights:
            return self._nights[noon]
        events, moon = self._sun_events(noon, noon + timedelta(hours=24), SKY_STEP_MINUTES)
        times = dict(events)
        if times:
            self._nights = {noon: times, **dict(list(self._nights.items())[:1])}
            self._moons = {noon: moon, **{kept: self._moons.get(kept) for kept in list(self._nights)[1:]}}
        return times

    def _sun_events(
        self, start: datetime, end: datetime, step_min: float
    ) -> tuple[list[tuple[str, datetime]], Any]:
        """List when the Sun sets, rises and passes full dark, and the Moon.

        Parameters
        ----------
        start, end : `datetime`
            The time to look at.
        step_min : `float`
            Minutes between the steps.

        Returns
        -------
        events : `list` [`tuple` [`str`, `datetime`]]
            The name of each, as in `_night_times`, with its time, in order.
            Empty when the site is not known.
        moon : `object` or `None`
            The library's account of the Moon over the span.
        """
        sky = getattr(self.wayfinder.planner, "sky", None)
        if sky is None:
            return [], None
        try:
            report = sky.get_visibility(
                [{"id": "point", "ra_deg": 0.0, "dec_deg": 0.0}],
                time=start,
                until=end,
                step_min=step_min,
            )
        except (AstrometricsError, OSError, RuntimeError, ValueError) as error:
            logger.debug("The night's times could not be worked out: %s", error)
            return [], None
        names = {
            ("-0.833", "down"): "sunset_utc",
            ("-18", "down"): "dark_starts_utc",
            ("-18", "up"): "dark_ends_utc",
            ("-0.833", "up"): "sunrise_utc",
        }
        events: list[tuple[str, datetime]] = []
        for event in report.night.sun_events if report.night is not None else []:
            name = names.get((event.event.split()[2], event.going))
            if name is not None:
                events.append((name, datetime.fromisoformat(event.time)))
        return events, getattr(report.night, "moon", None)

    def _lowest_altitude_deg(self) -> float | None:
        """Read the telescope's lowest altitude, when its limits are on.

        It comes from the equipment the plan is made for, in the settings, so
        that reading the plan asks no device.

        Returns
        -------
        altitude_deg : `float` or `None`
            The limit, or `None` when off or not known.
        """
        try:
            setup = self.wayfinder.astrometrics.equipment.get_default()
        except (AttributeError, AstrometricsError, OSError, RuntimeError) as error:
            logger.debug("The altitude limits are not known: %s", error)
            return None
        telescope = None if setup is None else setup.telescope
        if telescope is None or not getattr(telescope, "altitude_limits_enabled", False):
            return None
        return float(telescope.min_altitude_deg)

    def warm_sky(self) -> None:
        """Work out tonight's altitudes of what may be added to the plan.

        So that the first Add of a target does not wait for them.
        """
        waiting = self.wayfinder.planner.observations.query(status=["planned", "suggested"])
        self._sky_samples([item.target_id for item in waiting])

    def _sky_samples(self, target_ids: list[str]) -> dict[str, list[SkySample]]:
        """Give the altitudes of the Sun and the targets for the night.

        They run from the noon before the night to the noon after it, and are
        kept for that night: they do not change with the plan or the clock.

        Parameters
        ----------
        target_ids : `list` [`str`]
            The targets.

        Returns
        -------
        samples : `dict` [`str`, `list` [`SkySample`]]
            By target id. A target with no position, or any target when the
            site is not known, is left out.
        """
        key = tuple(sorted(set(target_ids)))
        noon = self._night_noon(datetime.now(UTC))
        kept = self._sky[2] if self._sky is not None and self._sky[1] == noon else {}
        if not kept:
            self._target_skies = {}
        missing = [name for name in key if name not in kept]
        if not missing:
            return kept
        sky = getattr(self.wayfinder.planner, "sky", None)
        if sky is None:
            return {}
        found = {name: self.wayfinder.astrometrics.targets.get(name) for name in missing}
        targets = [target for target in found.values() if target is not None and target.sky is not None]
        # A target with no position is kept with none, so it is not read again.
        samples: dict[str, list[SkySample]] = {**kept, **{name: [] for name in missing}}
        if targets:
            try:
                report = sky.get_visibility(
                    targets,
                    time=noon,
                    until=noon + timedelta(hours=24),
                    step_min=SKY_STEP_MINUTES,
                    include=["samples"],
                )
            except (AstrometricsError, OSError, RuntimeError, ValueError) as error:
                logger.debug("The sky over tonight could not be worked out: %s", error)
                return {}
            for entry in report.objects:
                rows = entry.span.samples if entry.span is not None else None
                self._target_skies[entry.id] = TargetSky(
                    [
                        (
                            datetime.fromisoformat(row.time),
                            row.sun_altitude_deg,
                            row.altitude_deg,
                            row.moon_separation_deg,
                        )
                        for row in rows or []
                    ],
                    [
                        (datetime.fromisoformat(pair.crossing), datetime.fromisoformat(pair.flip_due))
                        for pair in (entry.span.meridian_crossings if entry.span is not None else [])
                    ],
                )
                samples[entry.id] = [
                    SkySample(datetime.fromisoformat(row.time), row.sun_altitude_deg, row.altitude_deg)
                    for row in rows or []
                ]
        self._sky = (key, noon, samples)
        return samples

    def last_package(self) -> ObservationPackage | None:
        """Read the newest package up to tonight.

        A session that waits for its darks may be resumed the next day, when
        tonight has no package of its own.

        Returns
        -------
        package : `ObservationPackage` or `None`
            The package, or `None` if none was ever made.
        """
        tonight = observing_night_id(time.time())
        packages = [
            package
            for package in self.wayfinder.planner.packages.query(status=PLANNED_STATUSES)
            if package.night <= tonight
        ]
        return label_package(max(packages, key=lambda item: item.night)) if packages else None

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

    def _refuse_time_outside_the_night(self, target_id: str, timing_at: str) -> None:
        """Refuse a fixed time that has passed or is not in the dark.

        Parameters
        ----------
        target_id : `str`
            The observation's target, whose night is looked at.
        timing_at : `str`
            The time, as ISO 8601 text.

        Raises
        ------
        InvalidArgumentError
            If the time has passed, or the sky is not dark then. A time the
            sky cannot be worked out for is taken as it is.
        """
        try:
            moment = datetime.fromisoformat(timing_at)
        except ValueError:
            return  # The library refuses text that is no time.
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        if moment <= datetime.now(UTC):
            raise InvalidArgumentError("That time has passed.")
        samples = self._sky_samples([target_id]).get(target_id, [])
        # The minutes of one sample either side still count as dark.
        near = [s for s in samples if abs((s.at - moment).total_seconds()) <= SKY_STEP_MINUTES * 60.0]
        # A time in twilight is yours to choose; only daylight is refused.
        if near and all(sample.sun_deg > 0.0 for sample in near):
            raise InvalidArgumentError("That time is not in tonight's dark hours.")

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
        timing: str | None,
        timing_at: str | None,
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
        timing : `str` or `None`
            ``"SOONEST"``, ``"START_AT"`` or ``"FINISH_BY"``.
        timing_at : `str` or `None`
            The time of ``START_AT`` or ``FINISH_BY``, as ISO 8601.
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
        if timing is not None:
            values["timing"] = timing
        if timing_at is not None:
            values["timing_at"] = timing_at
        if framing is not None:
            values["framing"] = _model_list(Framing, [framing], message)[0]
        return values

    def create_observation(
        self,
        target: str,
        exposures: list[dict[str, Any]] | None = None,
        dither: dict[str, Any] | None = None,
        minimum_altitude_deg: float | None = None,
        timing: str | None = None,
        timing_at: str | None = None,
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
        timing : `str`, optional
            ``"SOONEST"``, ``"START_AT"`` or ``"FINISH_BY"``.
        timing_at : `str`, optional
            The time to start at or to finish by, as ISO 8601.
        framing : `dict`, optional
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
        timing: str | None = None,
        timing_at: str | None = None,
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
        timing : `str`, optional
            The new ``"SOONEST"``, ``"START_AT"`` or ``"FINISH_BY"``.
        timing_at : `str`, optional
            The new time to start at or to finish by, as ISO 8601.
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
        changes = self._plan_values(exposures, dither, minimum_altitude_deg, timing, timing_at, framing)
        if notes is not None:
            changes["notes"] = notes
        if status is not None:
            changes["status"] = status
        if delete and changes:
            raise InvalidArgumentError("delete cannot be combined with a change.")
        observation = self._observation(observation_id, expected_revision)
        if "timing_at" in changes:
            self._refuse_time_outside_the_night(observation.target_id, changes["timing_at"])
        if delete:
            observations.delete(observation)
            self._announce_observation(observation, "deleted")
            return label_observation(observation)
        observation = observations.update(observation, **changes)
        self._announce_observation(observation, status or "edited")
        return label_observation(observation)

    def get_outlook(self, observation_id: str, exposures: list[dict] | None = None) -> Outlook:
        """Say what an observation's picture rows would add to its target.

        It is worked out only for the observation the app has opened, so that
        reading the plan stays quick.

        Parameters
        ----------
        observation_id : `str`
            The observation.
        exposures : `list` [`dict`], optional
            The rows as the app shows them now. Left out, the stored ones.

        Returns
        -------
        outlook : `Outlook`
            One line for each filter.
        """
        observation = self._observation(observation_id)
        requests = (
            [ExposureRequest.model_validate(row) for row in exposures]
            if exposures is not None
            else observation.plan.exposures
        )
        rows = tuple(
            (str(getattr(row.filter, "value", row.filter) or ""), float(row.exposure_s), int(row.count))
            for row in requests
            if str(getattr(row.frame_type, "value", row.frame_type)).upper() == "LIGHT"
        )
        astrometrics = self.wayfinder.astrometrics
        target = astrometrics.targets.get(observation.target_id)
        stacks = tuple(
            (stack.configuration_id, str(stack.filter), stack.created_at)
            for stack in getattr(target, "stacks", None) or []
        )
        key = (observation.target_id, observation.configuration_id, rows, stacks)
        if key not in self._outlooks:
            if len(self._outlooks) >= OUTLOOKS_KEPT:
                self._outlooks.pop(next(iter(self._outlooks)))
            self._outlooks[key] = outlook(astrometrics, target, observation.configuration_id, rows)
        return self._outlooks[key]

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
        return self._as_the_apps_read(package)

    def schedule(self) -> ObservationPackage:
        """Sort tonight's package for the least air mass, or build it.

        Returns
        -------
        package : `ObservationPackage`
            Tonight's package as stored.
        """
        package = self.wayfinder.planner.packages.schedule(night=observing_night_id(time.time()))
        self._announce_package(package, "observations_changed")
        return self._as_the_apps_read(package)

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
        return self._as_the_apps_read(changed)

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
        self._kept.changed()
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
        self._kept.changed()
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
