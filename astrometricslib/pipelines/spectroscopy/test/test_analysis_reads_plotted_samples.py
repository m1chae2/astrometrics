"""Purpose: Tests that the named-feature test reads the samples the plot shows.

Description: The stored (plotted) spectrum is response corrected and is NaN
outside the instrument response's valid range, but the brightness given to
`analyze_spectrum` is finite from 3800 A. A line below the valid range used
to be "detected" from the rising blue edge of that brightness. These tests
pin the rule that the brightness is blanked wherever the corrected spectrum
is NaN, so such a line is "not covered".
"""

import numpy as np

from astrometricslib.pipelines.spectroscopy.pre_processing.instrument_response import (
    apply_instrument_response,
    load_instrument_response,
)
from astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector import VERDICT_NOT_COVERED
from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import analyze_spectrum

WAVELENGTHS = np.arange(3800.0, 8000.0, 11.0)
RESPONSE = load_instrument_response("ZWO ASI 533MM Pro")
CALCIUM = "Calcium II H & K"
H_DELTA = "Hydrogen Balmer series (H-delta)"
H_BETA = "Hydrogen Balmer series (H-beta)"


def _spectrum_with_dips(centres: tuple[float, ...]) -> np.ndarray:
    """Build a smooth, bright spectrum with a deep Gaussian dip at each centre.

    Returns
    -------
    intensity : `numpy.ndarray`
        The brightness, with dips of 40% depth and 8 A width.
    """
    continuum = 1e-3 * (1.0 + 0.4 * np.sin((WAVELENGTHS - 3800.0) / 4200.0 * np.pi))
    noise = np.random.default_rng(3).normal(0.0, 1e-3 / 80.0, WAVELENGTHS.size)
    intensity = continuum + noise
    for centre in centres:
        intensity = intensity - 0.4 * continuum * np.exp(-0.5 * ((WAVELENGTHS - centre) / 8.0) ** 2)
    return intensity


def _verdict(analysis: object, name: str) -> str | None:
    """Return the verdict of one named feature, or `None` when it has no row.

    Returns
    -------
    verdict : `str` or `None`
        The feature's verdict.
    """
    for entry in analysis.features:  # type: ignore[attr-defined]
        if entry["feature"] == name:
            return str(entry["verdict"])
    return None


def test_lines_below_the_response_range_are_not_covered() -> None:
    """A fake dip in the brightness below the valid range is not reported."""
    intensity = _spectrum_with_dips((3950.0, 4102.0))
    corrected = apply_instrument_response(WAVELENGTHS, intensity, RESPONSE)
    assert np.isnan(corrected[WAVELENGTHS < 4150.0]).all()

    analysis = analyze_spectrum(WAVELENGTHS, intensity, corrected)

    for name in (CALCIUM, H_DELTA):
        assert _verdict(analysis, name) in (None, VERDICT_NOT_COVERED)
    stored_names = {
        str(entry["feature"]) for entry in analysis.features if entry["verdict"] in ("detected", "possible")
    }
    assert CALCIUM not in stored_names
    assert H_DELTA not in stored_names


def test_the_same_brightness_without_a_response_is_unchanged() -> None:
    """With no corrected spectrum, the dips below 4200 A are still tested."""
    intensity = _spectrum_with_dips((3950.0, 4102.0))

    analysis = analyze_spectrum(WAVELENGTHS, intensity, None)

    assert _verdict(analysis, CALCIUM) not in (None, VERDICT_NOT_COVERED)


def test_a_line_inside_the_response_range_is_unchanged() -> None:
    """A dip at H-beta gives the same verdict with and without the rule."""
    intensity = _spectrum_with_dips((4861.0,))
    corrected = apply_instrument_response(WAVELENGTHS, intensity, RESPONSE)
    # The same corrected array with the blue end restored means "no blanking".
    unblanked = np.where(np.isfinite(corrected), corrected, 1.0)

    with_rule = analyze_spectrum(WAVELENGTHS, intensity, corrected)
    without_rule = analyze_spectrum(WAVELENGTHS, intensity, unblanked)

    assert _verdict(with_rule, H_BETA) == _verdict(without_rule, H_BETA)
    assert _verdict(with_rule, H_BETA) not in (None, VERDICT_NOT_COVERED)
