"""Purpose: Tests for the script that fits the type-probability temperature.

Description: The fit works on plain scores, so these tests build spectra whose
scores are known (the best reference at the true type, scores rising away from
it) and check the well-graded-type filter, the nearest-reference rule, the
Wilson interval, that a wider T never narrows the coverage, that the fit
lands where the coverage is nearest 68%, the target hold-out and the
calibration bins.
"""

import math

import numpy as np
import pytest

from astrometricslib.pipelines.spectroscopy.processing.spectral_classifier import REFERENCE_SPECTRAL_TYPES
from astrometricslib.scripts import calibrate_type_probability_temperature as script


def synthetic_spectrum(
    target_id: str, catalog_type: str, best_label: str, slope: float, offset: int = 0
) -> script.ScoredSpectrum:
    """Build a spectrum whose scores rise away from a chosen best reference.

    Parameters
    ----------
    target_id : `str`
        The target the spectrum belongs to.
    catalog_type : `str`
        The star's catalog type.
    best_label : `str`
        The reference with the lowest score.
    slope : `float`
        How much the relative RMS rises per rung away from the best.
    offset : `int`, optional
        Not used by the scores; kept so a caller can make distinct spectra.

    Returns
    -------
    spectrum : `ScoredSpectrum`
        The spectrum.
    """
    best = REFERENCE_SPECTRAL_TYPES.index(best_label)
    ranked_types = [
        {"spectral_type": label, "rms": 0.05 * (1.0 + slope * abs(index - best))}
        for index, label in enumerate(REFERENCE_SPECTRAL_TYPES)
    ]
    return script.ScoredSpectrum(target_id, f"{target_id}-{offset}", catalog_type, ranked_types)


@pytest.mark.parametrize(
    ("spectral_type", "expected"),
    [
        ("A0V", True),
        ("K3II", True),
        ("B0.5IVe", True),
        ("F7", True),
        ("A0Va", True),
        ("A", False),
        ("B:", False),
        ("B8II:", False),
        ("K2I/II", False),
        ("A5III-IV", False),
        ("B1V-B2V", False),
        ("M0+IIIvar", False),
        ("AmF5", False),
        ("kA2hA6mF0", False),
        ("C5", False),
        ("", False),
        (None, False),
    ],
)
def test_well_graded_type_filter(spectral_type: str | None, expected: bool) -> None:
    """Verify only a class, subtype and optional luminosity class pass."""
    assert script.is_well_graded_type(spectral_type) is expected


def test_nearest_reference_follows_the_ladder() -> None:
    """Verify a type maps to the reference nearest on the O-to-M ladder."""
    assert REFERENCE_SPECTRAL_TYPES[script.nearest_reference_index("A1V")] == "A0V"
    assert REFERENCE_SPECTRAL_TYPES[script.nearest_reference_index("K1III")] in {"K0V", "K2V"}
    assert script.nearest_reference_index("C5") is None


def test_wilson_interval_matches_a_known_value() -> None:
    """Verify the interval of 7 successes in 10 and the empty case."""
    low, high = script.wilson_interval(7, 10)
    assert low == pytest.approx(0.397, abs=0.002)
    assert high == pytest.approx(0.892, abs=0.002)
    assert all(math.isnan(value) for value in script.wilson_interval(0, 0))


def test_coverage_never_falls_as_t_grows() -> None:
    """Verify a larger T gives a range at least as wide, so coverage rises."""
    spectra = [
        synthetic_spectrum("A", "A0V", "A2V", 0.4, 0),
        synthetic_spectrum("A", "F0V", "A7V", 0.4, 1),
        synthetic_spectrum("B", "G2V", "F6V", 0.4, 2),
        synthetic_spectrum("B", "K0V", "G5V", 0.4, 3),
    ]
    shares = [script.coverage(spectra, value).share for value in (0.02, 0.1, 0.5, 2.0, 10.0)]
    assert shares == sorted(shares)
    assert shares[-1] == pytest.approx(1.0)


def test_fit_lands_where_coverage_is_nearest_the_target() -> None:
    """Verify the fitted T gives the coverage nearest 68% of the grid."""
    generator = np.random.default_rng(3)
    spectra = []
    for number in range(60):
        best = int(generator.integers(5, 25))
        true = int(np.clip(best + generator.integers(-3, 4), 0, len(REFERENCE_SPECTRAL_TYPES) - 1))
        spectra.append(
            synthetic_spectrum(
                f"T{number % 3}", REFERENCE_SPECTRAL_TYPES[true], REFERENCE_SPECTRAL_TYPES[best], 0.3, number
            )
        )
    grid = tuple(round(0.05 * step, 2) for step in range(1, 40))
    fitted = script.fit_temperature(spectra, grid)
    gaps = {value: abs(script.coverage(spectra, value).share - script.TARGET_COVERAGE) for value in grid}
    assert gaps[fitted] == pytest.approx(min(gaps.values()))


def test_held_out_fit_uses_a_temperature_without_the_target() -> None:
    """Verify each target is held out of the T that makes its range."""
    spectra = [
        synthetic_spectrum("A", "A0V", "A2V", 0.4, 0),
        synthetic_spectrum("A", "A2V", "A2V", 0.4, 1),
        synthetic_spectrum("B", "F0V", "F2V", 0.4, 2),
        synthetic_spectrum("C", "K0V", "K0V", 0.4, 3),
    ]
    seen: list[set[str]] = []

    def fitter(training: list[script.ScoredSpectrum]) -> float:
        """Record which targets a fit saw and give a fixed T.

        Returns
        -------
        temperature : `float`
            Always 0.5.
        """
        seen.append({spectrum.target_id for spectrum in training})
        return 0.5

    temperature_by_target, result = script.held_out_fit(spectra, fitter)
    assert temperature_by_target == {"A": 0.5, "B": 0.5, "C": 0.5}
    assert seen == [{"B", "C"}, {"A", "C"}, {"A", "B"}]
    assert result.count == 4
    assert result.held == script.coverage(spectra, 0.5).held


def test_calibration_bins_and_brier_score() -> None:
    """Verify the bins hold equal groups and the Brier scores are right."""
    spectra = [
        synthetic_spectrum("A", "A0V", "A0V", slope, number)
        for number, slope in enumerate([0.05, 0.2, 0.5, 1.0] * 3)
    ]
    result = script.calibration(spectra, 0.54, bin_count=4)
    assert [group["count"] for group in result["bins"]] == [3, 3, 3, 3]
    assert result["rate"] == pytest.approx(1.0)
    assert result["brier_constant"] == pytest.approx(0.0)
    predicted = [group["predicted"] for group in result["bins"]]
    assert predicted == sorted(predicted)
    assert script.calibration([], 0.54)["bins"] == []
