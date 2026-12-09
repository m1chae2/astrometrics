"""Purpose: Verify the cross-section fit needs its compiled module.

Description: `fit_cross_section_gaussian` has no pure-Python fallback. When
the compiled `_extractor_c` module is missing it must raise a clear error
that says how to build it, instead of quietly using a slower fit.
"""

import numpy as np
import pytest

from astrometricslib.exceptions import ConfigurationError
from astrometricslib.pipelines.spectroscopy.pre_processing import spectrum_extractor as se


def test_fit_cross_section_gaussian_raises_when_the_compiled_module_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify a missing module raises an error that names the build script."""
    monkeypatch.setattr(se, "_fit_cross_section_c", None)

    with pytest.raises(ConfigurationError, match=r"_extractor_c.*setup_venv\.sh"):
        se.fit_cross_section_gaussian(np.zeros((21, 21)), (10.0, 10.0), (1.0, 0.0), 5.0)
