"""Purpose: Driver interfaces for outside programs and services.

Description: One abstract base class per outside program or service the
library uses: `StackingDriver` (a stacking program such as Siril),
`PlateSolveDriver` (a plate solver such as Siril's own),
`SimbadDriver` (the SIMBAD database) and `ReddeningDriver` (a catalog of
interstellar reddening values). The rest of the library depends on
these interfaces, and each concrete driver in `drivers/` implements one.
`PipelineSteps` carries the stacking pipeline's own steps into a
stacking driver, so the driver never imports pipeline code.
"""

from astrometricslib._internal.drivers.interfaces.plate_solve_driver import PlateSolveDriver, PlateSolveHeader
from astrometricslib._internal.drivers.interfaces.reddening_driver import ReddeningDriver, ReddeningEstimate
from astrometricslib._internal.drivers.interfaces.simbad_driver import SimbadDriver
from astrometricslib._internal.drivers.interfaces.stacking_driver import (
    PipelineSteps,
    StackingDriver,
    StackRunResult,
    StackSettings,
)

__all__ = [
    "PipelineSteps",
    "PlateSolveDriver",
    "PlateSolveHeader",
    "ReddeningDriver",
    "ReddeningEstimate",
    "SimbadDriver",
    "StackRunResult",
    "StackSettings",
    "StackingDriver",
]
