"""Purpose: Unit tests for the colour-disagreement flag reaching a comparison.

Description: A spectrum's synthetic colour, when it disagrees with the
star's catalog B-V, should show up in the catalog comparison, never in the
classification itself. This exercises the full wiring across
pre-processing (instrument response), processing (`analyze_spectrum`) and
post-processing (`compare_to_catalog`) together, which is why it stays at
the top level of `test/` rather than in any one stage's folder. The
colour measurement itself (`synthetic_b_minus_v`) and the note-only checks
(`colour_disagreement_note`) are tested in isolation in
`test/processing/test_synthetic_colour.py` and
`test/post_processing/test_compare_to_catalog.py`.
"""

import copy

import numpy as np
from scipy.ndimage import gaussian_filter1d

from astrometricslib.pipelines.spectroscopy.post_processing.compare_to_catalog import (
    compare_analysis_to_catalog,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.instrument_response import (
    apply_instrument_response,
    load_instrument_response,
)
from astrometricslib.pipelines.spectroscopy.processing.spectral_classifier import _get_reference_templates
from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import (
    SpectrumAnalysis,
    analyze_spectrum,
)


def _recorded_k2v() -> tuple[np.ndarray, np.ndarray]:
    """Give a K2V reference as the instrument would record it.

    Returns
    -------
    wavelength_angstrom, recorded : `tuple` [`numpy.ndarray`, `numpy.ndarray`]
        The wavelengths and the brightness with the instrument's tilt on it.
    """
    wavelength, flux = _get_reference_templates()["K2V"]
    blurred = gaussian_filter1d(flux, 45.0 / 2.355 / 5.0)
    return wavelength, blurred * load_instrument_response("ZWO ASI 533MM Pro").value_at(wavelength)


def _analysis_of_k2v() -> tuple[np.ndarray, SpectrumAnalysis]:
    """Analyze the recorded K2V spectrum, with no catalog value.

    Returns
    -------
    wavelength_angstrom, analysis : `tuple`
        The wavelengths and the analysis.
    """
    wavelength, recorded = _recorded_k2v()
    response = load_instrument_response("ZWO ASI 533MM Pro")
    analysis = analyze_spectrum(
        wavelength, recorded, apply_instrument_response(wavelength, recorded, response)
    )
    return wavelength, analysis


def test_the_comparison_flags_a_colour_far_from_the_catalog_and_leaves_the_analysis_alone() -> None:
    """A K2V spectrum on a catalog-blue star gets a colour note."""
    wavelength, analysis = _analysis_of_k2v()
    before = copy.deepcopy(analysis.classification)

    comparison = compare_analysis_to_catalog(analysis, wavelength, "K2", -0.13)

    assert comparison is not None
    assert "mag redder than the catalog colour" in comparison.colour_note
    assert analysis.classification["spectral_type"] == "K2"
    assert analysis.classification == before
    assert analysis.classification["reason"] is None


def test_the_comparison_stays_quiet_when_the_colour_agrees() -> None:
    """The same spectrum with its real colour gets no colour note."""
    wavelength, analysis = _analysis_of_k2v()

    comparison = compare_analysis_to_catalog(analysis, wavelength, "K2", 0.91)

    assert comparison is not None
    assert comparison.colour_note == ""
    assert analysis.classification["reason"] is None


def test_the_comparison_without_a_catalog_colour_has_no_colour_difference() -> None:
    """A star with no catalog colour has no colour difference to record."""
    wavelength, analysis = _analysis_of_k2v()

    comparison = compare_analysis_to_catalog(analysis, wavelength, "K2", None)

    assert comparison is not None
    assert comparison.b_minus_v_difference_mag is None
    assert analysis.classification["reason"] is None


def test_the_comparison_names_a_catalog_giant_and_its_closest_giant_reference() -> None:
    """A catalog giant gets the luminosity note and a closest giant."""
    wavelength, analysis = _analysis_of_k2v()

    comparison = compare_analysis_to_catalog(analysis, wavelength, "K3III", None)

    assert comparison is not None
    assert comparison.is_luminosity_class_uncertain is True
    assert comparison.closest_giant_type is not None
    assert comparison.closest_giant_rms is not None


def test_there_is_nothing_to_compare_when_nothing_was_classified() -> None:
    """An unclassified spectrum has no comparison."""
    wavelength, recorded = _recorded_k2v()
    analysis = analyze_spectrum(wavelength, recorded, None)

    assert compare_analysis_to_catalog(analysis, wavelength, "K2", 0.91) is None
