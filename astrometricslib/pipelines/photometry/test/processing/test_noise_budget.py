"""Tests for the noise the air adds to a measurement (scintillation).

They check Young's formula against a hand calculation and the way a bad
input is reported.
"""

import math

import pytest

from astrometricslib.pipelines.photometry.processing.noise_budget import scintillation_relative_noise


def test_young_formula_matches_a_hand_calculation() -> None:
    """75 mm at airmass 1.3 for 10 s gives 0.83 percent at sea level."""
    value = scintillation_relative_noise(75.0, 1.3, 10.0)
    assert value == pytest.approx(0.09 * 7.5 ** (-2 / 3) * 1.3**1.75 / math.sqrt(20.0), rel=1e-9)
    assert value == pytest.approx(0.00831, rel=0.01)


def test_the_site_height_lowers_the_scintillation_by_the_scale_height() -> None:
    """At 1,400 m the value is exp(-1400 / 8000) times the sea-level value."""
    sea_level = scintillation_relative_noise(75.0, 1.3, 10.0)
    high = scintillation_relative_noise(75.0, 1.3, 10.0, site_elevation_m=1400.0)
    assert high / sea_level == pytest.approx(math.exp(-1400.0 / 8000.0))


def test_scintillation_falls_with_aperture_and_exposure_and_rises_with_airmass() -> None:
    """The three dependences have the signs Young's formula gives."""
    base = scintillation_relative_noise(75.0, 1.3, 10.0)
    assert scintillation_relative_noise(150.0, 1.3, 10.0) < base
    assert scintillation_relative_noise(75.0, 1.3, 40.0) == pytest.approx(base / 2.0)
    assert scintillation_relative_noise(75.0, 2.0, 10.0) > base


@pytest.mark.parametrize("arguments", [(0.0, 1.3, 10.0), (75.0, 0.0, 10.0), (75.0, 1.3, 0.0)])
def test_scintillation_refuses_a_non_positive_input(arguments: tuple[float, float, float]) -> None:
    """A diameter, airmass or exposure of zero is an error, not a number."""
    with pytest.raises(ValueError, match="above zero"):
        scintillation_relative_noise(*arguments)
