"""Purpose: `Planner`, the entry point for deciding what to observe.

Description: `Wayfinder.planner` is a `Planner`. It holds four groups, each in
a module of its own:

* ``packages`` (`PlannerPackages`, ``packages.py``): the observations of each
  night, in order.
* ``observations`` (`PlannerObservations`, ``observations.py``): one target,
  planned and captured.
* ``sky`` (`PlannerSky`, ``sky.py``): where objects are, and mosaic panel
  centers.
* ``catalogs`` (`PlannerCatalogs`, ``catalogs.py``): the online catalog
  drivers, the sources around a point and the deep-star catalog.

`Planner.suggest` writes what the library suggests to observe.

The planner never talks to hardware. Each method is a thin wrapper of one owner
function under `wayfindinglib.tasks.planning_tasks`, which its docstring names.
"""

from collections.abc import Sequence
from datetime import date

from astrometricslib import AppConfiguration, Astrometrics, Target
from astrometricslib.jobs import background_job
from wayfindinglib.analytics.observation_reading import PerformanceMeasure
from wayfindinglib.api.planner.catalogs import PlannerCatalogs
from wayfindinglib.api.planner.observations import PlannerObservations
from wayfindinglib.api.planner.packages import PlannerPackages
from wayfindinglib.api.planner.sky import PlannerSky
from wayfindinglib.drivers.butler import DiskButler
from wayfindinglib.models.session.observation_run_result import ObservationRunResult
from wayfindinglib.tasks.planning_tasks.planning_context import PlanningContext

__all__ = ["Planner"]


class Planner:
    """Decide what to observe: packages, observations, the sky and catalogs.

    Parameters
    ----------
    config : `AppConfiguration`, optional
        The application configuration. Taken from ``butler``, or loaded,
        when omitted.
    butler : `DiskButler`, optional
        Stores packages and observations. Built over ``config`` when omitted.
    astrometrics : `Astrometrics`, optional
        The science library handle shared with the rest of the `Wayfinder`.
        Built over ``config`` on first use when omitted.
    measure_performance : `~collections.abc.Callable`, optional
        Says how the equipment did during an observation's exposures
        (`PerformanceMeasure`). `Wayfinder` passes the observatory's. Without
        it, `Observation.performance` stays `None`.

    Attributes
    ----------
    packages : `PlannerPackages`
        The packages of observations, one for each night.
    observations : `PlannerObservations`
        The planned, suggested and captured observations.
    sky : `PlannerSky`
        Where things are in the sky.
    catalogs : `PlannerCatalogs`
        The sky catalogs.
    """

    packages: PlannerPackages
    observations: PlannerObservations
    sky: PlannerSky
    catalogs: PlannerCatalogs

    def __init__(
        self,
        config: AppConfiguration | None = None,
        butler: DiskButler | None = None,
        *,
        astrometrics: Astrometrics | None = None,
        measure_performance: PerformanceMeasure | None = None,
    ) -> None:
        if config is None:
            if butler is not None:
                config = butler.config
            else:
                from astrometricslib import get_configuration

                config = get_configuration()
        self._context = PlanningContext(
            config, butler or DiskButler(app_config=config), astrometrics, measure_performance
        )
        self.packages = PlannerPackages(self._context)
        self.observations = PlannerObservations(self._context)
        self.sky = PlannerSky(self._context)
        self.catalogs = PlannerCatalogs(self._context)

    @background_job("planning", grace_period_seconds=20.0)
    def suggest(
        self, night: str | date | None = None, *, targets: Sequence[Target] | None = None
    ) -> ObservationRunResult:
        """Suggest what to observe, and for a night also a package.

        Each target gets at most one suggested observation: the exposures to
        take, the reason, and how much of the noise one more hour removes.
        Read them with ``observations.query(status="suggested",
        order_by="gain")``. Only the stacks made with the default equipment
        count. Stars, bodies of the solar system and stacks that more time
        barely helps are left out. So is a target that is planned already.

        With a night, only targets that are clear for an hour in its dark
        time are suggested, and the ones that fit after each other become a
        suggested package, unless you planned the night already. Accept it
        with ``packages.create(night, package.observations)``.

        Missing data never removes a suggestion, and a dismissed one stays
        hidden until its stack changes. New frames are looked at too: a night
        that Ekos ran gets its observations. The run is a job, and its log
        says what changed and why.

        Owner:
            wayfindinglib.tasks.planning_tasks.suggestion_refresh.suggest

        Parameters
        ----------
        night : `str` or `datetime.date`, optional
            The observing night, such as ``"2026-12-22"``. When omitted, the
            suggestions do not depend on a night.
        targets : `~collections.abc.Sequence` [`Target`], optional
            Only these targets, for example after new frames of them. Every
            library target when omitted.

        Returns
        -------
        result : `ObservationRunResult`
            The ``job``, the night's ``package``, the ``observations`` that
            were added or changed, and ``notes`` on targets that lack data.

        Notes
        -----
        Raises `InvalidArgumentError` if the night is over.
        """
        from wayfindinglib.tasks.planning_tasks.suggestion_refresh import suggest

        return suggest(self._context, night, targets)
