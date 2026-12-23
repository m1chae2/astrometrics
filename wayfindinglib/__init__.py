"""Plan and run observing sessions and control the observatory.

`wayfindinglib` helps you set up each night's session and suggests what to
image, based on the quality metrics in `astrometricslib`'s databases. It
records alignment and guiding metrics to help you judge how well the
observatory itself is performing. Its judgments are suggestions of what to
image or do next, not verdicts on data.

To use the library, build the entry point with no arguments. It loads the
settings by itself::

    from wayfindinglib import Wayfinder

    wayfinder = Wayfinder()

`Wayfinder` has one attribute for each sub-API:

- `observatory`: the telescope and everything around it. `get_status` says
  what is happening now, and six groups named by topic do the rest: `mount`,
  `imaging`, `guiding`, `safety`, `equipment` and `remote`.
- `planning` (`ObservationPlanning`): decide what to observe, through four
  objects: `sessions` (the night plans), `packages` (the imaging requests),
  `sky` (visibility, tonight's ranking, mosaic panels) and `catalogs`.
- `execution` (`ObservationExecution`): run and recover an observing
  session, and record its telemetry.
- `review` (`ObservationReview`): how past and current nights went, and
  the limits the equipment has shown.

What to import from where
-------------------------
The package root holds `Wayfinder`, three sub-API classes
(`ObservationPlanning`, `ObservationExecution` and `ObservationReview`), the
two records a script builds or reads most (`ObservationSession` and
`ObservationPackage`), and the models the public methods take as input:
`ExposureRequest`, `DitherConfig`, `Framing`, `ChecklistItem`, `QueueRequest`,
`MosaicPanel` and `HorizonZone`. Four public modules hold the rest:

- `wayfindinglib.exceptions`: the errors that belong to this library. The
  shared categories (`NotFoundError`, `InvalidArgumentError` and the rest)
  come from `astrometricslib.exceptions`.
- `wayfindinglib.reports`: the states and levels that results report
  (`RunState`, `PackageStatus`, `DepthGoalState` and `DepthLevel`).
- `wayfindinglib.logs`: readers for the Ekos analyze log (`read_ekos_captures`,
  `ekos_utc_offset_hours` and the `SavedCapture` record they return), and
  `FrameEndDetector`, which says when a camera frame has ended from the
  camera status text.
- `wayfindinglib.drivers`: the PHD2 client.

Everything else is private. The result models that the calls return are
private too: use their fields, as listed on the API reference page, and do
not import the classes. This library uses only the public names of
`astrometricslib`.

Every name below except `Wayfinder` is loaded on first use (module
`__getattr__`, PEP 562) from one lookup table. Importing a submodule
such as `wayfindinglib.api.planning` runs this file first, so an eager
import of the INDI drivers here would make every import of the library
load hardware code. The `TYPE_CHECKING` imports never run; they only let
type checkers see each name in `__all__`.
"""

import functools
import importlib
import logging
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _distribution_version
from typing import TYPE_CHECKING

from astrometricslib.parameters import register_tuner_package

# A library only writes log messages. A program decides where they go, by
# calling `configure_logging`. The null handler stops Python from printing a
# "no handlers" warning when no program has done so.
logging.getLogger(__name__).addHandler(logging.NullHandler())

# One `astrometricslib.parameters.tune` call runs this library's tuners too.
register_tuner_package("wayfindinglib")

if TYPE_CHECKING:
    from astrometricslib import AppConfiguration, Astrometrics
    from wayfindinglib.api.execution import ObservationExecution
    from wayfindinglib.api.observatory.internal_calls import InternalCalls
    from wayfindinglib.api.planning import ObservationPlanning
    from wayfindinglib.api.review import ObservationReview
    from wayfindinglib.models.planning.framing import Framing
    from wayfindinglib.models.planning.mosaic import MosaicPanel
    from wayfindinglib.models.planning.observation_package import (
        DitherConfig,
        ExposureRequest,
        ObservationPackage,
    )
    from wayfindinglib.models.planning.visibility import HorizonZone
    from wayfindinglib.models.session.observation_session import (
        ChecklistItem,
        ObservationSession,
        QueueRequest,
    )

try:
    # Single source of truth is pyproject.toml; both libraries ship from the
    # same `astrometrics` distribution, so neither carries its own literal.
    __version__ = _distribution_version("astrometrics")
except PackageNotFoundError:  # running from a source tree without an install
    __version__ = "0.0.0+unknown"

_LAZY_EXPORTS = {
    "ObservationPlanning": "wayfindinglib.api.planning",
    "ObservationExecution": "wayfindinglib.api.execution",
    "ObservationReview": "wayfindinglib.api.review",
    "ObservationPackage": "wayfindinglib.models.planning.observation_package",
    "ObservationSession": "wayfindinglib.models.session.observation_session",
    # The input models of the planning methods.
    "ChecklistItem": "wayfindinglib.models.session.observation_session",
    "DitherConfig": "wayfindinglib.models.planning.observation_package",
    "ExposureRequest": "wayfindinglib.models.planning.observation_package",
    "Framing": "wayfindinglib.models.planning.framing",
    "HorizonZone": "wayfindinglib.models.planning.visibility",
    "MosaicPanel": "wayfindinglib.models.planning.mosaic",
    "QueueRequest": "wayfindinglib.models.session.observation_session",
}
"""Export name -> the module that defines it."""

__all__ = sorted([*_LAZY_EXPORTS, "Wayfinder"])


def __getattr__(name: str) -> object:
    """Load an export on first use, so no hardware code loads early.

    Parameters
    ----------
    name : `str`
        The attribute asked for.

    Returns
    -------
    resolved : `object`
        The exported class or function.

    Raises
    ------
    AttributeError
        If `name` is not an export of this package.
    """
    if name not in _LAZY_EXPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(importlib.import_module(_LAZY_EXPORTS[name]), name)


class Wayfinder:
    """The entry point to the wayfinding library.

    Builds and holds the four sub-APIs, `observatory`, `planning`,
    `execution` and `review`, over one configuration, one `DiskButler` and
    one `Astrometrics` handle, so all four see the same records. `close`
    stops the background work they started.

    The watchdog (`wayfindinglib/watchdog/`) is not built here on
    purpose: it must not be importable by the code it watches.
    """

    def __init__(
        self,
        config: AppConfiguration | None = None,
        astrometrics: Astrometrics | None = None,
        *,
        simulated: bool | None = None,
        separate_process: bool = False,
        open_port_forwards: bool = False,
    ) -> None:
        """Build the four sub-APIs over a shared configuration and storage.

        Parameters
        ----------
        config : `AppConfiguration`, optional
            The application configuration. Loaded when omitted.
        astrometrics : `Astrometrics`, optional
            The science library handle every part of the Wayfinder uses, so
            all of them see the same target catalog. A new one is built over
            the configuration when omitted.
        simulated : `bool`, optional
            Use the simulated INDI session instead of the real hardware.
            When omitted, the simulator is used if ``ASTROMETRICS_TESTING``
            is set in the environment.
        separate_process : `bool`, optional
            An option for programs, such as the backend, rather than for a
            script. Run the INDI session in a process of its own. The library
            starts it on the first call that needs INDI, and
            ``close()`` stops it. A program with a busy event loop,
            such as the backend, should ask for it: the INDI client
            library holds Python's global lock during its blocking calls
            and would freeze everything else. `False` by default.
        open_port_forwards : `bool`, optional
            An option for programs, like `separate_process`. Allow live SSH
            port forwards, such as the one to PHD2 on the
            observatory computer. `False` by default: each process would
            otherwise open its own SSH connection, and the backend is the
            one process that should hold live links.

        Attributes
        ----------
        observatory : `Observatory`
            The status of the telescope and everything around it, and the
            commands to the mount, camera, guider and the rest.
        planning : `ObservationPlanning`
            The night plans, observation packages, sky answers and sky
            catalogs.
        execution : `ObservationExecution`
            Session queue advancement, meridian flip automation, and fault
            recovery.
        review : `ObservationReview`
            Past and current observing nights, alignment sessions and the
            equipment's performance limits.
        """
        from astrometricslib import Astrometrics, get_configuration
        from wayfindinglib.api.execution import ObservationExecution
        from wayfindinglib.api.observatory import Observatory
        from wayfindinglib.api.planning import ObservationPlanning
        from wayfindinglib.api.review import ObservationReview
        from wayfindinglib.drivers.butler import DiskButler

        self.config = config or get_configuration()

        # When no handle is given, `Astrometrics()` sets up console logging
        # for a script that has none; a handle passed in did so already.
        self.astrometrics = astrometrics or Astrometrics(self.config)

        butler = DiskButler(app_config=self.config)
        self.observatory = Observatory(
            config=self.config,
            butler=butler,
            astrometrics=self.astrometrics,
            simulated=simulated,
            separate_process=separate_process,
            open_port_forwards=open_port_forwards,
        )
        self.planning = ObservationPlanning(self.config, butler, astrometrics=self.astrometrics)
        self.review = ObservationReview(self.observatory)
        self.execution = ObservationExecution(
            self.config, butler, astrometrics=self.astrometrics, observatory=self.observatory
        )

    @functools.cached_property
    def _internal(self) -> InternalCalls:
        """The calls only the simulator uses, built when it first asks."""
        from wayfindinglib.api.observatory.internal_calls import InternalCalls

        return InternalCalls(self.observatory._context)

    def close(self) -> None:
        """Stop the background work this object started, for good.

        Call it once when the program ends. It stops the guide loop, the
        reader of the guiding program and the process that talks to the
        devices, if they run. It starts nothing, sends no command to the
        mount, and is safe to call more than once.

        Owner:
            wayfindinglib.api.observatory.context.ControlContext.close
        """
        self.observatory._context.close()
