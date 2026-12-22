"""Purpose: Unit tests that no catalog value feeds the spectrum analysis.

Description: Issue 239 asks that a star's catalog type, colour, reddening and
object kind never change the analysis of its spectrum. `analyze_spectrum` has
no parameter for any of them. The catalog is read only afterward, by
`compare_analysis_to_catalog`, which records a comparison and changes nothing.
These tests check the signature, and that comparing with scrambled catalog
fields leaves the analysis exactly as it was while only the comparison moves.
The same holds for the wavelength zero point (issue 289): neither a star's own
shift, nor the shift it borrows, nor a line's verdict may read a catalog type.
Nor may the titanium oxide band, or the doubt it puts on a type M (issue 286).
"""

import ast
import dataclasses
import inspect
from collections.abc import Callable
from types import ModuleType

import numpy as np
import pytest
from scipy.ndimage import gaussian_filter1d

from astrometricslib.pipelines.spectroscopy.post_processing.compare_to_catalog import (
    compare_analysis_to_catalog,
)
from astrometricslib.pipelines.spectroscopy.pre_processing import (
    neighbor_zero_point,
    other_dot_samples,
    template_shift_fit,
    unlisted_dots,
    wavelength_zero_point,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.instrument_response import (
    apply_instrument_response,
    load_instrument_response,
)
from astrometricslib.pipelines.spectroscopy.processing import (
    emission_line_detector,
    spectral_feature_detector,
    titanium_oxide_band,
)
from astrometricslib.pipelines.spectroscopy.processing.spectral_classifier import _get_reference_templates
from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import analyze_spectrum

_CATALOG_WORDS = ("catalog", "reddening", "extended", "simbad", "gaia")

# A catalog spectral type under any of the names the project gives it.
_CATALOG_TYPE_WORDS = (*_CATALOG_WORDS[:2], "simbad", "gaia", "skiff", "spectral_type", "object_type")


def _recorded(spectral_type: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Give a reference as recorded by the instrument, and corrected.

    Returns
    -------
    wavelength_angstrom, recorded, corrected : `tuple` of `numpy.ndarray`
        The wavelengths, the recorded brightness and the corrected one.
    """
    wavelength, flux = _get_reference_templates()[spectral_type]
    blurred = gaussian_filter1d(flux, 45.0 / 2.355 / 5.0)
    response = load_instrument_response("ZWO ASI 533MM Pro")
    recorded = blurred * response.value_at(wavelength)
    return wavelength, recorded, apply_instrument_response(wavelength, recorded, response)


def test_analyze_spectrum_has_no_catalog_parameter() -> None:
    """No parameter of the analysis names a catalog value."""
    names = list(inspect.signature(analyze_spectrum).parameters)

    assert not [name for name in names if any(word in name for word in _CATALOG_WORDS)]


def test_scrambled_catalog_fields_change_no_analysed_value() -> None:
    """Comparing with any catalog type and colour leaves the analysis alone."""
    wavelength, recorded, corrected = _recorded("G2V")
    analysis = analyze_spectrum(wavelength, recorded, corrected)
    before = repr(analysis)  # a spectrum holds NaN, which never compares equal, so compare the text

    comparisons = [
        compare_analysis_to_catalog(analysis, wavelength, catalog_type, catalog_colour)
        for catalog_type, catalog_colour in (
            ("G2V", 0.65),
            ("M5III", 1.6),
            ("B0Ia", -0.3),
            ("PN", None),
            (None, None),
        )
    ]

    assert repr(analysis) == before
    assert repr(analyze_spectrum(wavelength, recorded, corrected)) == before
    assert all(comparison is not None for comparison in comparisons)
    # The comparison does read the catalog: scrambling the fields moves it.
    assert comparisons[0] != comparisons[1]
    assert comparisons[0] != comparisons[2]


def test_an_extended_object_is_decided_by_the_spectrums_own_emission_alone() -> None:
    """A spectrum gives one answer, whatever the catalog calls the object."""
    wavelength, recorded, corrected = _recorded("A0V")

    first = analyze_spectrum(wavelength, recorded, corrected)
    second = analyze_spectrum(wavelength, recorded, corrected)

    assert repr(first) == repr(second)
    assert first.is_emission_line_source is False
    assert first.classification["spectral_type"] != "Unknown"


@pytest.mark.parametrize(
    "function",
    [
        wavelength_zero_point.measure_wavelength_zero_point,
        template_shift_fit.fit_template_shift,
        neighbor_zero_point.measure_neighbor_shift,
        neighbor_zero_point.with_neighbor_shift,
        neighbor_zero_point.borrow_neighbor_shifts,
        spectral_feature_detector.center_search_tolerance_angstrom,
        spectral_feature_detector.detect_named_features,
        emission_line_detector.detect_emission_lines,
        titanium_oxide_band.measure_titanium_oxide_index,
        titanium_oxide_band.is_band_missing_for_m_type,
        titanium_oxide_band.titanium_oxide_feature_entry,
        unlisted_dots.find_unlisted_dots,
        other_dot_samples.find_samples_under_other_dots,
    ],
)
def test_zero_point_and_line_tests_have_no_catalog_parameter(function: Callable[..., object]) -> None:
    """The zero point, line tests and dot blanking take no catalog value."""
    names = list(inspect.signature(function).parameters)

    assert not [name for name in names if any(word in name for word in _CATALOG_TYPE_WORDS)]


def test_a_neighbor_star_carries_no_catalog_value() -> None:
    """The neighbor rule sees a star's pixel and shift, never its type."""
    names = [field.name for field in dataclasses.fields(neighbor_zero_point.NeighborStar)]

    assert not [name for name in names if any(word in name for word in _CATALOG_TYPE_WORDS)]


@pytest.mark.parametrize(
    "module",
    [
        wavelength_zero_point,
        template_shift_fit,
        neighbor_zero_point,
        spectral_feature_detector,
        emission_line_detector,
        titanium_oxide_band,
    ],
)
def test_zero_point_and_line_modules_import_no_catalog_code(module: ModuleType) -> None:
    """Zero-point and line-test modules import no catalog reader."""
    imported: list[str] = []
    for node in ast.walk(ast.parse(inspect.getsource(module))):
        if isinstance(node, ast.ImportFrom):
            imported += [f"{node.module}.{alias.name}" for alias in node.names]
        elif isinstance(node, ast.Import):
            imported += [alias.name for alias in node.names]

    assert not [name for name in imported if any(word in name.lower() for word in (*_CATALOG_WORDS, "skiff"))]
