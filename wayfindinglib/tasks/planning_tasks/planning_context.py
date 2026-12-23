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
from datetime import UTC, date, datetime
from typing import Any

from astrometricslib import AppConfiguration, Astrometrics, Target
from astrometricslib.exceptions import InvalidArgumentError, NotFoundError
from wayfindinglib.analytics.frame_sharing import SetAsideFrames, TargetFrameReader
from wayfindinglib.analytics.observation_reading import ObservationReader, PerformanceMeasure, fold_target_id
from wayfindinglib.drivers.butler import DiskButler, PlanRecords

__all__ = [
    "PlanningContext",
    "fold_target_id",
    "library_target",
    "night_text",
    "observation_reader",
    "utc_now",
]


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
        self.butler = butler
        self._astrometrics = astrometrics
        self._set_aside: SetAsideFrames | None = None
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
    )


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
