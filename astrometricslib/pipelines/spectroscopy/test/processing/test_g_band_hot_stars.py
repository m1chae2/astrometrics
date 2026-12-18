"""Purpose: Verify the G band is not reported for O, B and A stars.

Description: The G band is the CH molecule's band near 4300 Angstroms, and CH
does not survive in the atmospheres of O, B and A stars.
`withhold_g_band_from_hot_stars` drops the G band row for those types only.
These tests check the helper on its own (hot, cooler and unknown types, and
the shared-dip label), and `analyze_spectrum` end to end on the bundled
reference spectra of an A star, a G star and an unclassified spectrum.
"""

import numpy as np
import pytest

from astrometricslib.pipelines.spectroscopy.processing.spectral_classifier import _get_reference_templates
from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import (
    analyze_spectrum,
    withhold_g_band_from_hot_stars,
)

G_BAND = "G band (CH)"
H_GAMMA = "Hydrogen Balmer series (H-gamma)"


def _features() -> list[dict[str, object]]:
    """Build a G band row and an H-gamma row that share one dip.

    Returns
    -------
    features : `list` [`dict`]
        The two rows, each naming the other in ``blended_with``.
    """
    return [
        {"feature": G_BAND, "verdict": "possible", "blended_with": H_GAMMA},
        {"feature": H_GAMMA, "verdict": "detected", "blended_with": G_BAND},
    ]


def _names(features: list[dict[str, object]]) -> list[object]:
    """List the feature names of rows.

    Returns
    -------
    names : `list`
        The ``feature`` value of each row.
    """
    return [row["feature"] for row in features]


@pytest.mark.parametrize("spectral_type", ["O", "B8", "A", "A0", "Be", "B0e"])
def test_hot_star_loses_the_g_band_row_and_the_shared_dip_label(spectral_type: str) -> None:
    """An O, B or A star has no G band row, and H-gamma no longer names it."""
    result = withhold_g_band_from_hot_stars(_features(), spectral_type)

    assert _names(result) == [H_GAMMA]
    assert result[0]["verdict"] == "detected"
    assert result[0]["blended_with"] is None


@pytest.mark.parametrize("spectral_type", ["F", "F5", "G", "G2", "K", "K0", "M", "Unknown"])
def test_cooler_and_unknown_types_keep_the_g_band_row(spectral_type: str) -> None:
    """F, G, K, M and unclassified spectra are left exactly as measured."""
    features = _features()

    result = withhold_g_band_from_hot_stars(features, spectral_type)

    assert result == _features()
    assert _names(result) == [G_BAND, H_GAMMA]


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


def test_analyzed_a_star_has_no_g_band_row() -> None:
    """An A0V spectrum is classified A and reports no G band."""
    wavelength, flux = _template_on_instrument_grid("A0V")

    analysis = analyze_spectrum(wavelength, flux, flux)

    assert str(analysis.classification["spectral_type"]).startswith("A")
    assert G_BAND not in _names(analysis.features)
    assert H_GAMMA in _names(analysis.features)


def test_analyzed_g_star_keeps_its_g_band_row() -> None:
    """A G0V spectrum is classified G and keeps the G band row."""
    wavelength, flux = _template_on_instrument_grid("G0V")

    analysis = analyze_spectrum(wavelength, flux, flux)

    assert str(analysis.classification["spectral_type"]).startswith(("F", "G", "K"))
    assert G_BAND in _names(analysis.features)


def test_analyzed_unclassified_spectrum_keeps_its_g_band_row() -> None:
    """With no instrument response there is no type, and the row stays."""
    wavelength, flux = _template_on_instrument_grid("A0V")

    analysis = analyze_spectrum(wavelength, flux, None)

    assert analysis.classification["spectral_type"] == "Unknown"
    assert G_BAND in _names(analysis.features)
