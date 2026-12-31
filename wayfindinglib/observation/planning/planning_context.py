"""Purpose: What the planning owners share: settings, storage, sky engine.

Description: `PlanningContext` holds what every planning owner function needs:
the application settings, the `DiskButler` that stores observations and
schedules, the shared `Astrometrics` handle and the sky engine (built once, on
first use). The four groups of `Wayfinder.planner` (`schedules`,
`observations`, `sky` and `catalogs`) share one
context and pass it to the owners in this
package.

The small helpers here read a night and make the reader of observations and
schedules. `utc_now` is the one clock
of the planning owners; tests replace it to control the time.
"""

import threading
from collections.abc import Callable, Collection, Hashable, Sequence
from datetime import UTC, date, datetime
from functools import partial
from typing import Any

from pydantic import BaseModel

from astrometricslib import AppConfiguration, Astrometrics, Target
from astrometricslib.arguments import Page
from astrometricslib.drivers import VersionedCache, read_data_versions
from astrometricslib.exceptions import AstrometricsError, ConflictError, InvalidArgumentError, NotFoundError
from wayfindinglib.drivers.butler import DiskButler, PlanRecords
from wayfindinglib.shared.data_versions import (
    config_signs,
    equipment_signs,
    library_counter,
    read_once,
    target_record_versions,
)
from wayfindinglib.shared.frame_sharing import SetAsideFrames, TargetFrameReader
from wayfindinglib.shared.kept_observations import KeptObservations
from wayfindinglib.shared.observation_reading import (
    ObservationReader,
    PerformanceMeasure,
    current_night,
    fold_target_id,
    run_is_live,
)
from wayfindinglib.shared.remaining_time import OverheadLookup, TelescopeNight
from wayfindinglib.shared.run_progress import RunProgress

__all__ = [
    "PlanningContext",
    "fold_target_id",
    "library_target",
    "night_text",
    "observation_reader",
    "utc_now",
]

_SOURCE_TABLES = (
    "wayfinding_observation_sessions",
    "ekos_session_contexts",
    "guiding_runs",
    "guiding_samples_bulk",
    "guider_calibrations",
    "focus_models",
    "site_profiles",
)
"""The counters of ``wayfinding.db`` that what an observation shows is read
from."""

_KEPT_OBSERVATIONS = 12000
"""How many read observations and their parts are kept: years of nights, three
entries for each."""

_PLAN_TABLES = (
    "observations",
    "night_schedules",
    "observation_schedules",
    "wayfinding_observation_sessions",
    "ekos_session_contexts",
    "guiding_runs",
    "guiding_samples_bulk",
    "guider_calibrations",
    "focus_models",
    "site_profiles",
    "target_depth_goals",
)
"""The counters of ``wayfinding.db`` that a plan read watches."""

_LIVE_DATA_SECONDS = 600
"""How long a plan read may lag behind live guide samples."""


def utc_now() -> datetime:
    """Give the current time. Tests replace this to control the clock.

    Returns
    -------
    now : `datetime`
        The current time, with a UTC offset.
    """
    return datetime.now(UTC)


def night_text(night: str | date) -> str:
    """Read an observing night as its name.

    Parameters
    ----------
    night : `str` or `datetime.date`
        The local date on which the night began, such as ``"2026-09-24"``.

    Returns
    -------
    night : `str`
        That date, ``YYYY-MM-DD``.

    Raises
    ------
    InvalidArgumentError
        If the text is not a ``YYYY-MM-DD`` date.
    """
    if isinstance(night, date):
        return night.strftime("%Y-%m-%d")
    try:
        return date.fromisoformat(night).isoformat()
    except (TypeError, ValueError) as error:
        raise InvalidArgumentError(
            f"night must be a date such as 2026-09-24, not {night!r}.", details={"night": night}
        ) from error


class PlanningContext:
    """The settings, storage and sky engine the planning owners share.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings.
    butler : `DiskButler`
        Stores observations and schedules.
    astrometrics : `Astrometrics`, optional
        The science library handle. Built over ``config`` on first use when
        omitted.
    measure_performance : `~collections.abc.Callable`, optional
        Says how the equipment did during an observation's exposures
        (`PerformanceMeasure`).
    """

    def __init__(
        self,
        config: AppConfiguration,
        butler: DiskButler,
        astrometrics: Astrometrics | None = None,
        measure_performance: PerformanceMeasure | None = None,
    ) -> None:
        self.config = config
        self.measure_performance = measure_performance
        # What `measure_performance` reads for a night, so its answer can be
        # kept. `None` says it is not known, and it is measured every time.
        self.performance_version: Callable[[str], Hashable | None] = lambda night: None
        self.telescope_night: Callable[[], TelescopeNight | None] = lambda: None
        self.run_progress: Callable[[], RunProgress] = RunProgress
        # Whether the telescope waits for darks or takes them. `Wayfinder` puts
        # the observatory's answer in, which reads memory.
        self.holds_darks: Callable[[], bool] = lambda: False
        # Whether the telescope's night was looked at, so that "no session" is
        # known and not only assumed. `Wayfinder` puts the observatory's in.
        self.session_seen: Callable[[], bool] = lambda: True
        self._schedule_memory: Any = None
        """Gives the last reading of the night that the telescope runs by
        itself. `Wayfinder` puts the observatory's in, and it reads memory."""
        self.butler = butler
        self._astrometrics = astrometrics
        self.read_cache = VersionedCache()
        """Plan reads kept until what they are read from changes."""
        self.observation_cache = VersionedCache(maximum_entries=_KEPT_OBSERVATIONS)
        """Each observation read, kept until what it shows changes."""
        self._set_aside: SetAsideFrames | None = None
        self._overheads: tuple[int, OverheadLookup] | None = None
        self._sky_engine: Any = None
        # A web backend calls planning from many threads at once; without the
        # lock the first requests after startup would each build an engine,
        # and each engine loads its own copy of the star catalog.
        self._engine_construction_lock = threading.Lock()

    @property
    def astrometrics(self) -> Astrometrics:
        """The shared `Astrometrics` handle, built on first use if not given.

        Returns
        -------
        astrometrics : `Astrometrics`
            The science library handle.
        """
        if self._astrometrics is None:
            self._astrometrics = Astrometrics(self.config)
        return self._astrometrics

    @property
    def schedule_memory(self) -> Any:
        """What the schedule of a night keeps between readings.

        Returns
        -------
        memory : `ScheduleMemory`
            Made on first use.
        """
        if self._schedule_memory is None:
            from wayfindinglib.observation.planning.schedule_reading import ScheduleMemory

            with self._engine_construction_lock:
                self._schedule_memory = self._schedule_memory or ScheduleMemory()
        return self._schedule_memory

    @property
    def set_aside(self) -> SetAsideFrames:
        """The set-aside frames, kept from one read to the next.

        Returns
        -------
        set_aside : `SetAsideFrames`
            The lists.
        """
        if self._set_aside is None:
            self._set_aside = SetAsideFrames(self.astrometrics)
        return self._set_aside

    @property
    def overheads(self) -> OverheadLookup:
        """The time lost between exposures, kept from one read to the next.

        The session records are read only when a reader first needs them, and
        again after they are written.

        Returns
        -------
        overheads : `OverheadLookup`
            The lookup.
        """
        versions = read_data_versions(str(self.butler.library_path / "wayfinding.db"))
        version = None if versions is None else versions.get("ekos_session_contexts", 0)
        kept = self._overheads
        if kept is not None and kept[0] == version:
            return kept[1]
        lookup = OverheadLookup(partial(self.butler.get_all, "ekos_session_context"))
        # Without a counter nothing says when the lookup is old.
        if version is not None:
            self._overheads = (version, lookup)
        return lookup

    @property
    def sky_engine(self) -> Any:
        """The sky engine: site, coordinate sums, name lookups and catalogs.

        Built once, on first use, even when several threads ask at the same
        time. It holds no hardware code.

        Returns
        -------
        sky : `SkyEngine`
            The engine.
        """
        if self._sky_engine is None:
            with self._engine_construction_lock:
                if self._sky_engine is None:
                    from wayfindinglib.observation.planning.sky_engine import SkyEngine

                    self._sky_engine = SkyEngine(config=self.config, astrometrics=self.astrometrics)
        return self._sky_engine


def session_goes_on(context: PlanningContext, records: PlanRecords) -> bool:
    """Say whether the telescope or the app takes a night.

    Returns
    -------
    goes_on : `bool`
        `True` while the telescope reports a night with targets, darks wait or
        are being taken, or a run of the app is under way.
    """
    night = context.telescope_night()
    if night is not None and bool(night.current_target_id or night.frames):
        return True
    # Darks alone have no target and no count, and still follow the plan.
    if context.holds_darks():
        return True
    return app_run_is_live(records)


def app_run_is_live(records: PlanRecords) -> bool:
    """Say whether this app takes pictures of a planned observation itself.

    Returns
    -------
    is_live : `bool`
        `True` while such a run is under way. It does not take up a change.
    """
    return any(run_is_live(run) for item in records.observations.values() for run in item.runs if run.is_open)


def _fixed_tonight(context: PlanningContext, records: PlanRecords) -> tuple[set[str], set[str]]:
    """Find what of tonight's schedule the running night holds on to.

    Returns
    -------
    current : `set` [`str`]
        The observations being taken now.
    begun : `set` [`str`]
        The observations with pictures.
    """
    schedule = records.schedule_for_night(current_night(utc_now()))
    members = [] if schedule is None else schedule.observation_ids
    night = context.telescope_night()
    current = set(night.current_ids or ()) if night is not None else set()
    if night is not None and not current and night.current_target_id:
        current = {
            key
            for key in members
            if (item := records.observations.get(key)) and item.target_id == night.current_target_id
        }
    reader = observation_reader(context, records)
    begun = set()
    for key in members:
        stored = records.observations.get(key)
        if stored is None:
            continue
        counted = (night.counts or {}).get(key, {}) if night is not None else {}
        if reader.is_locked(stored) or any((stored.telescope_rows or {}).values()) or any(counted.values()):
            begun.add(key)
    return current, begun


_SESSION_REFUSAL = "A session is running, so tonight's plan cannot be changed now."
"""Why a change that a running night cannot take is refused."""


def refuse_change_of_tonight(context: PlanningContext, observation_ids: Collection[str] = ()) -> None:
    """Refuse to change what a running night holds on to.

    A change of a target that the telescope has not begun is sent to it
    (`~wayfindinglib.Observatory.start`). The one being taken and those with
    pictures stay as they were sent.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    observation_ids : `~collections.abc.Collection` [`str`], optional
        The observations to be changed. Nothing is refused when none of them
        is in tonight's schedule. Tonight's schedule itself when omitted.

    Raises
    ------
    ConflictError
        While a session goes on, for what it holds on to.
    """
    records = context.butler.read_plan()
    schedule = records.schedule_for_night(current_night(utc_now()))
    if schedule is None or (observation_ids and not set(observation_ids) & set(schedule.observation_ids)):
        return
    if not session_goes_on(context, records):
        return
    if observation_ids and not app_run_is_live(records):
        current, begun = _fixed_tonight(context, records)
        if not set(observation_ids) & (current | begun):
            return
    raise ConflictError(_SESSION_REFUSAL)


def refuse_out_of_order(context: PlanningContext, wanted: Sequence[str]) -> None:
    """Refuse a new order of tonight that a running night cannot take.

    A target may be added, moved or taken out after the one being taken. Those
    with pictures keep their order, and nothing comes ahead of the one being
    taken.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    wanted : `~collections.abc.Sequence` [`str`]
        The observations of tonight's schedule as they are to be.

    Raises
    ------
    ConflictError
        While a session goes on that cannot take the change.
    """
    records = context.butler.read_plan()
    schedule = records.schedule_for_night(current_night(utc_now()))
    if schedule is None or not session_goes_on(context, records):
        return
    if app_run_is_live(records):
        raise ConflictError(_SESSION_REFUSAL)
    current, begun = _fixed_tonight(context, records)
    fixed = current | begun
    old, new = schedule.observation_ids, list(wanted)
    if [key for key in new if key in fixed] != [key for key in old if key in fixed]:
        raise ConflictError(_SESSION_REFUSAL)
    # With nothing being taken, the last one with pictures marks the place.
    holding = [key for key in old if key in (current or fixed)]
    if not holding:
        return
    ahead = set(old[: old.index(holding[-1]) + 1])
    if any(key not in ahead for key in new[: new.index(holding[-1])]):
        raise ConflictError(_SESSION_REFUSAL)


def observation_reader(context: PlanningContext, records: PlanRecords | None = None) -> ObservationReader:
    """Make a reader of observations and schedules, with fresh frames.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    records : `PlanRecords`, optional
        The stored records. Read now when omitted.

    Returns
    -------
    reader : `ObservationReader`
        The reader.
    """
    return ObservationReader(
        records or context.butler.read_plan(),
        TargetFrameReader(context.astrometrics, context.set_aside),
        utc_now(),
        context.measure_performance,
        context.overheads,
        context.telescope_night(),
        KeptObservations(
            context.observation_cache,
            partial(_observation_sources, context),
            partial(read_once, "target versions", partial(target_record_versions, context.astrometrics)),
        ),
        context.performance_version,
    )


def _observation_sources(context: PlanningContext) -> Hashable | None:
    """Read the version of what every observation is read from.

    The stored plan is not part of it: each observation takes its own records.

    Returns
    -------
    version : `~collections.abc.Hashable` or `None`
        `None` when it cannot be told.
    """
    try:
        counters = context.butler.control_records.data_versions(_SOURCE_TABLES)
        signs = (equipment_signs(context.config), config_signs(context.config))
        calibration = context.config.get_library_file_path("calibration_frames.json")
        changed = calibration.stat().st_mtime_ns if calibration.is_file() else 0
    except AttributeError, AstrometricsError, OSError, TypeError:
        return None
    if counters is None:
        return None
    # What the library holds is versioned by target (`KeptObservations`).
    return (tuple(sorted(counters.items())), signs, changed)


def library_target(astrometrics: Any, target_id: str) -> Target:
    """Read a library target that must be there.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library handle.
    target_id : `str`
        The target id.

    Returns
    -------
    target : `Target`
        The library target.

    Raises
    ------
    NotFoundError
        If the library has no such target.
    """
    target = astrometrics.targets.get(target_id)
    if target is None:
        raise NotFoundError(f"No target with id {target_id!r} in the library.", details={"target": target_id})
    return target


def plan_version(context: PlanningContext) -> Hashable | None:
    """Read everything that a plan read depends on, without reading the plan.

    The write counters of both libraries say whether anything was written.
    Live guide samples are written every few seconds, so they are not counted:
    what they change is read again after `_LIVE_DATA_SECONDS`.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.

    Returns
    -------
    version : `~collections.abc.Hashable` or `None`
        Equal as long as a read would give the same answer. `None` when that
        cannot be told, or a run of the app is taking pictures.
    """
    try:
        counters = context.butler.control_records.data_versions(_PLAN_TABLES)
        library = tuple(library_counter(context.astrometrics, kind) for kind in ("targets", "stars"))
        quality = library_counter(context.astrometrics, "quality")
        records = context.butler.read_plan()
        signs = (equipment_signs(context.config), config_signs(context.config))
        calibration = context.config.get_library_file_path("calibration_frames.json")
        changed = calibration.stat().st_mtime_ns if calibration.is_file() else 0
    except AttributeError, AstrometricsError, OSError, TypeError:
        return None
    is_running = any(run.is_open for item in records.observations.values() for run in item.runs)
    if counters is None or None in library or quality is None or is_running:
        return None
    return (
        tuple(sorted(counters.items())),
        library,
        quality,
        signs,
        changed,
        current_night(utc_now()),
        int(utc_now().timestamp() // _LIVE_DATA_SECONDS),
        repr(context.telescope_night()),
    )


def own_page[Item: BaseModel](page: Page[Item]) -> Page[Item]:
    """Give a caller its own records of a page that is kept.

    Each record and its plan are copied, not every frame count and number
    below them: a deep copy of a long list takes longer than the reader should.

    Returns
    -------
    page : `Page`
        The same values in new records.
    """
    items = []
    for item in page.items:
        plan = getattr(item, "plan", None)
        items.append(item.model_copy(update={} if plan is None else {"plan": plan.model_copy(deep=True)}))
    return Page(items=items, total=page.total, next_offset=page.next_offset)
