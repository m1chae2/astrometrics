"""Purpose: Private `processing_scripts` names of `astrometricslib`.

Description: `tune_spectroscopy_calibration` is a function that takes the
`ProcessingPipelines` as its first argument. Only `astrometricslib` itself,
and the tests of either library, may import this module. The name is imported
from the module where its code lives today, so moving the code later changes
this file only.
"""

from astrometricslib.api.script_calls import tune_spectroscopy_calibration

__all__ = ["tune_spectroscopy_calibration"]
