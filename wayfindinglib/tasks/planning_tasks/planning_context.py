"""Purpose: What the planning owners share: settings, storage, sky engine.

Description: `PlanningContext` holds what every planning owner function needs:
the application settings, the `DiskButler` that stores observations and
packages, the shared `Astrometrics` handle and the sky engine (built once, on
first use). The four groups of `Wayfinder.planner` (`packages`, `observations`,
`sky` and `catalogs`) share one context and pass it to the owners in this
package.

The small helpers here read a night and make the reader of observations and
packages. `utc_now` is the one clock
of the planning owners; tests replace it to control the time.
"""

import threading
from collections.abc import Callable, Hashable
from datetime import UTC, date, datetime
from functools import partial
from typing import Any

from pydantic import BaseModel

from astrometricslib import AppConfiguration, Astrometrics, Target
from astrometricslib.arguments import Page
from astrometricslib.drivers import VersionedCache, read_data_versions
from astrometricslib.exceptions import AstrometricsError, InvalidArgumentError, NotFoundError
from wayfindinglib.analytics.data_versions import config_signs, equipment_signs, library_counter
from wayfindinglib.analytics.frame_sharing import SetAsideFrames, TargetFrameReader
from wayfindinglib.analytics.kept_observations import KeptObservations
from wayfindinglib.analytics.observation_reading import (
    ObservationReader,
    PerformanceMeasure,
    current_night,
    fold_target_id,
)
from wayfindinglib.analytics.remaining_time import OverheadLookup, TelescopeNight
from wayfindinglib.drivers.butler import DiskButler, PlanRecords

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

_KEPT_OBSERVATIONS = 4000
"""How many read observations are kept: years of nights."""

_PLAN_TABLES = (
    "observations",
    "night_packages",
    "observation_packages",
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
        Stores observations and packages.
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
        self.telescope_night: Callable[[], TelescopeNight | None] = lambda: None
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
                    from wayfindinglib.tasks.planning_tasks.sky_engine import SkyEngine

                    self._sky_engine = SkyEngine(config=self.config, astrometrics=self.astrometrics)
        return self._sky_engine


def observation_reader(context: PlanningContext, records: PlanRecords | None = None) -> ObservationReader:
    """Make a reader of observations and packages, with fresh frames.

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
        KeptObservations(context.observation_cache, partial(_observation_sources, context)),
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
        library = library_counter(context.astrometrics, "targets")
        quality = library_counter(context.astrometrics, "quality")
        signs = (equipment_signs(context.config), config_signs(context.config))
        calibration = context.config.get_library_file_path("calibration_frames.json")
        changed = calibration.stat().st_mtime_ns if calibration.is_file() else 0
    except AttributeError, AstrometricsError, OSError, TypeError:
        return None
    if counters is None or library is None or quality is None:
        return None
    return (tuple(sorted(counters.items())), library, quality, signs, changed)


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
