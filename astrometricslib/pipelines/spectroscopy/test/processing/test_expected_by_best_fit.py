"""Purpose: Verify the note on whether the best fit expects a feature.

Description: After a spectrum is classified, each named feature and emission
line is checked against the best-fit reference spectrum (blurred as the
classifier blurred it): does that reference show the feature, in the feature's
own direction, deeper than the minimum reported depth? The answer is only an
interpretation. These tests check it on bundled reference spectra, and check
that it changes no verdict and no type.
"""

import numpy as np
import pytest

from astrometricslib.pipelines.spectroscopy.processing import spectrum_analysis
from astrometricslib.pipelines.spectroscopy.processing.spectral_classifier import (
    _get_reference_templates,
    blurred_reference_spectrum,
)
from astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector import (
    measure_template_feature_depth,
)
from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import analyze_spectrum
from astrometricslib.pipelines.spectroscopy.processing.titanium_oxide_band import TITANIUM_OXIDE_BAND_NAME

H_BETA = "Hydrogen Balmer series (H-beta)"


def _template_on_instrument_grid(spectral_type: str) -> tuple[np.ndarray, np.ndarray]:
    """Sample a bundled reference spectrum on a coarse grid.

    Returns
    -------
    wavelength_angstrom, flux : `tuple` [`np.ndarray`, `np.ndarray`]
        The reference spectrum, 3800 to 8000 Angstroms in 11 Angstrom steps.
    """
    wavelength, flux = _get_reference_templates()[spectral_type]
    grid = np.arange(3800.0, 8000.0, 11.0)
    return grid, np.interp(grid, wavelength, flux)


def _expected_by_name(rows: list[dict[str, object]], key: str) -> dict[str, object]:
    """Map each row's name to its ``expected_by_best_fit`` value.

    Returns
    -------
    expected : `dict`
        The value for each row, by feature or line name.
    """
    return {str(row[key]): row["expected_by_best_fit"] for row in rows}


def test_an_a_star_is_expected_to_show_balmer_lines_and_not_tio() -> None:
    """The best-fit A reference shows H-beta and has no TiO band."""
    wavelength, flux = _template_on_instrument_grid("A0V")

    analysis = analyze_spectrum(wavelength, flux, flux)

    expected = _expected_by_name(analysis.features, "feature")
    assert expected[H_BETA] is True
    assert expected[TITANIUM_OXIDE_BAND_NAME] is False
    assert all(isinstance(value, bool) or value is None for value in expected.values())


def test_emission_lines_are_not_expected_where_the_reference_has_no_bump() -> None:
    """An A reference has no bump at H-alpha or H-beta."""
    wavelength, flux = _template_on_instrument_grid("A0V")

    analysis = analyze_spectrum(wavelength, flux, flux)

    expected = _expected_by_name(analysis.emission_lines, "line")
    assert expected["H-alpha + [N II]"] is False
    assert expected["H-beta"] is False
    assert all(value is None or isinstance(value, bool) for value in expected.values())


def test_a_spectrum_with_no_type_has_no_expectation() -> None:
    """With no instrument response there is no type: every value is `None`."""
    wavelength, flux = _template_on_instrument_grid("A0V")

    analysis = analyze_spectrum(wavelength, flux, None)

    assert analysis.classification["spectral_type"] == "Unknown"
    assert all(row["expected_by_best_fit"] is None for row in analysis.features)
    assert all(line["expected_by_best_fit"] is None for line in analysis.emission_lines)


def test_the_note_changes_no_verdict_and_no_type(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verdicts, significances and the type are the same without the step."""
    wavelength, flux = _template_on_instrument_grid("G0V")
    with_note = analyze_spectrum(wavelength, flux, flux)
    monkeypatch.setattr(spectrum_analysis, "mark_features_expected_by_best_fit", lambda *args: None)

    without_note = analyze_spectrum(wavelength, flux, flux)

    def strip(rows: list[dict[str, object]]) -> list[dict[str, object]]:
        """Drop the note from each row.

        Returns
        -------
        rows : `list` [`dict`]
            The rows without the note.
        """
        return [{key: value for key, value in row.items() if key != "expected_by_best_fit"} for row in rows]

    assert strip(with_note.features) == strip(without_note.features)
    assert strip(with_note.emission_lines) == strip(without_note.emission_lines)
    assert with_note.classification == without_note.classification


def test_a_bump_is_not_measured_on_a_reference_that_only_dips() -> None:
    """Measured as emission, an A reference gives no bump at H-beta."""
    wavelength, flux = blurred_reference_spectrum("A0V", 50.0)

    dip = measure_template_feature_depth(wavelength, flux, 4861.0, 25.0, 50.0, 5.0)
    bump = measure_template_feature_depth(wavelength, flux, 4861.0, 25.0, 50.0, 5.0, is_emission=True)

    assert dip is not None
    assert dip > 0.1
    assert bump is not None
    assert bump < 0.01
