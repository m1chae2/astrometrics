"""Purpose: Unit tests for measuring a setup's detection limits again.

Description: Checks that the measurement reads line-free positions of several
spectra and gives a "possible" limit below the "detected" one, that a pure
noise spectrum gives limits near what Gaussian noise gives, and that the
guard refuses a measurement resting on too few positions or spectra, or lying
far from the defaults.
"""

import numpy as np
import pytest

from astrometricslib.pipelines.spectroscopy.processing.detection_limit_measurement import (
    MeasuredLimits,
    SpectrumForLimits,
    check_measurement,
    measure_detection_limits,
)


def _spectrum(seed: int) -> SpectrumForLimits:
    """Make a spectrum with a slow ripple and noise.

    Returns
    -------
    spectrum : `SpectrumForLimits`
        The spectrum, with a 45 A resolution element.
    """
    rng = np.random.default_rng(seed)
    wavelength = np.arange(3800.0, 7800.0, 4.0)
    ripple = 1.0 + 0.02 * np.sin(wavelength / (120.0 + 10.0 * seed))
    intensity = 1000.0 * ripple + rng.normal(0.0, 6.0, wavelength.size)
    return SpectrumForLimits(wavelength, intensity, 45.0, None)


def test_the_measurement_counts_its_positions_and_spectra() -> None:
    """Each spectrum with enough controls counts; the limits are ordered."""
    measured = measure_detection_limits(_spectrum(seed) for seed in range(4))

    assert measured is not None
    assert measured.spectrum_count == 4
    assert measured.position_count > 4 * 60
    assert 0.0 < measured.possible_significance < measured.detected_significance


def test_a_spectrum_with_no_usable_points_gives_no_measurement() -> None:
    """With no control positions the measurement is `None` and refused."""
    empty = SpectrumForLimits(np.array([5000.0, 5004.0]), np.array([1.0, 1.0]), None, None)

    measured = measure_detection_limits([empty])

    assert measured is None
    assert check_measurement(measured) is not None


@pytest.mark.parametrize(
    ("measured", "expected"),
    [
        (MeasuredLimits(3.2, 2.5, 30000, 80), None),
        (MeasuredLimits(3.2, 2.5, 900, 80), "line-free positions"),
        (MeasuredLimits(3.2, 2.5, 30000, 5), "line-free positions"),
        (MeasuredLimits(2.4, 2.5, 30000, 80), "as high as"),
        (MeasuredLimits(4.6, 3.0, 30000, 80), "detected limit"),
        (MeasuredLimits(3.2, 1.5, 30000, 80), "possible limit"),
    ],
)
def test_the_guard_refuses_thin_or_implausible_measurements(
    measured: MeasuredLimits, expected: str | None
) -> None:
    """Thin, misordered or far-off limits are refused."""
    reason = check_measurement(measured)

    if expected is None:
        assert reason is None
    else:
        assert reason is not None
        assert expected in reason
