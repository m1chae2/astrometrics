"""Purpose: `Planner`, the entry point for deciding what to observe.

Description: `Wayfinder.planner` is a `Planner`. It holds four groups, each in
a module of its own:

* ``packages`` (`PlannerPackages`, ``packages.py``): the observations of each
  night, in order.
* ``observations`` (`PlannerObservations`, ``observations.py``): one target,
  planned and captured.
* ``sky`` (`PlannerSky`, ``sky.py``): where objects are, tonight's ranking and
  mosaic panel centers.
* ``catalogs`` (`PlannerCatalogs`, ``catalogs.py``): the online catalog
  drivers, the sources around a point and the deep-star catalog.

The planner never talks to hardware. Each method is a thin wrapper of one owner
function under `wayfindinglib.tasks.planning_tasks`, which its docstring names.
"""

from astrometricslib import AppConfiguration, Astrometrics
from wayfindinglib.analytics.observation_reading import PerformanceMeasure
from wayfindinglib.api.planner.catalogs import PlannerCatalogs
from wayfindinglib.api.planner.observations import PlannerObservations
from wayfindinglib.api.planner.packages import PlannerPackages
from wayfindinglib.api.planner.sky import PlannerSky
from wayfindinglib.drivers.butler import DiskButler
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
