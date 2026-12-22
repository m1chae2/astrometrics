"""Purpose: Unit tests for the titanium oxide band of cool stars.

Description: The band is measured with the published Lick index TiO2: the mean
brightness in one window against a line between two side windows. These tests
check the windows and the depth on spectra whose answer is known, the error
against repeated noisy copies (with independent and with correlated noise),
each reason for having no index, the band on bundled hot and cool reference
stars, and the doubt it puts on a type M. They also check that the doubt never
changes the type.
"""

import numpy as np
import pytest
from scipy.ndimage import gaussian_filter1d

from astrometricslib.pipelines.spectroscopy.post_processing.spectrum_record import (
    MISSING_TITANIUM_OXIDE_NOTE,
    OBSERVED_SPECTRUM_NOTE,
    build_classification,
    build_features_table,
)
from astrometricslib.pipelines.spectroscopy.processing import titanium_oxide_band
from astrometricslib.pipelines.spectroscopy.processing.assess_processing_quality import _feature_metrics
from astrometricslib.pipelines.spectroscopy.processing.spectral_classifier import (
    _get_reference_templates,
    blurred_reference_spectrum,
)
from astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector import (
    FLAG_CONTINUUM_NOT_MEASURABLE,
    FLAG_SAMPLES_BLANKED,
    VERDICT_DETECTED,
    VERDICT_NOT_COVERED,
    VERDICT_NOT_DETECTED,
    VERDICT_NOT_MEASURABLE,
)
from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import (
    SpectrumAnalysis,
    analyze_spectrum,
)
from astrometricslib.pipelines.spectroscopy.processing.titanium_oxide_band import (
    FLAG_NO_RESPONSE_CORRECTION,
    FLAG_NO_SAMPLE_ERRORS,
    TITANIUM_OXIDE_BAND_NAME,
    is_band_missing_for_m_type,
    measure_titanium_oxide_index,
)

WAVELENGTH = np.arange(4200.0, 8000.0, 9.0)


def _sloped_spectrum(depth: float) -> np.ndarray:
    """Build a straight sloping spectrum with a box band of known depth.

    Returns
    -------
    intensity : `numpy.ndarray`
        The brightness on `WAVELENGTH`.
    """
    slope = 1000.0 + 0.2 * (WAVELENGTH - 6000.0)
    in_band = (WAVELENGTH > 6170.0) & (WAVELENGTH < 6300.0)
    return np.where(in_band, slope * (1.0 - depth), slope)


def test_the_windows_are_the_published_ones() -> None:
    """The windows of Trager et al. 1998, Table 2, index 21."""
    assert titanium_oxide_band.TITANIUM_OXIDE_BAND_WINDOW_ANGSTROM == (6189.625, 6272.125)
    assert titanium_oxide_band.TITANIUM_OXIDE_BLUE_SIDE_WINDOW_ANGSTROM == (6066.625, 6141.625)
    assert titanium_oxide_band.TITANIUM_OXIDE_RED_SIDE_WINDOW_ANGSTROM == (6372.625, 6415.125)


@pytest.mark.parametrize("depth", [0.0, 0.1, 0.4])
def test_a_band_on_a_sloping_continuum_gives_its_depth(depth: float) -> None:
    """The slope of the spectrum does not enter the depth."""
    index = measure_titanium_oxide_index(WAVELENGTH, _sloped_spectrum(depth), np.full(WAVELENGTH.size, 1.0))

    assert index.depth == pytest.approx(depth, abs=0.001)
    assert index.verdict == (VERDICT_DETECTED if depth > 0 else VERDICT_NOT_DETECTED)


@pytest.mark.parametrize("correlation", [(), (0.5,)])
def test_the_error_matches_the_scatter_of_noisy_copies(correlation: tuple[float, ...]) -> None:
    """The stated error is the scatter, also when neighbors share noise."""
    rng = np.random.default_rng(3)
    white = rng.normal(0.0, 20.0, (4000, WAVELENGTH.size + 1))
    # The mean of two neighbors gives a correlation of 0.5 one sample apart.
    noise = white[:, 1:] if not correlation else (white[:, 1:] + white[:, :-1]) / np.sqrt(2.0)
    errors = np.full(WAVELENGTH.size, 20.0)
    clean = _sloped_spectrum(0.2)

    copies = [measure_titanium_oxide_index(WAVELENGTH, clean + row, errors, correlation) for row in noise]

    scatter = np.std([copy.depth for copy in copies])
    stated = measure_titanium_oxide_index(WAVELENGTH, clean, errors, correlation).depth_uncertainty
    assert stated == pytest.approx(scatter, rel=0.05)


def test_a_spectrum_that_gives_no_index_says_why() -> None:
    """Each missing input or window has its own answer."""
    intensity, errors = _sloped_spectrum(0.3), np.full(WAVELENGTH.size, 5.0)
    in_side = (WAVELENGTH > 6066.0) & (WAVELENGTH < 6120.0)

    no_response = measure_titanium_oxide_index(WAVELENGTH, None, errors)
    no_errors = measure_titanium_oxide_index(WAVELENGTH, intensity, None)
    blanked = measure_titanium_oxide_index(WAVELENGTH, np.where(in_side, np.nan, intensity), errors)
    faint = measure_titanium_oxide_index(WAVELENGTH, intensity - 2000.0, errors)
    short = measure_titanium_oxide_index(WAVELENGTH, np.where(WAVELENGTH < 6300.0, intensity, np.nan), errors)

    assert (no_response.verdict, no_response.flags) == (
        VERDICT_NOT_MEASURABLE,
        (FLAG_NO_RESPONSE_CORRECTION,),
    )
    assert (no_errors.verdict, no_errors.flags) == (VERDICT_NOT_MEASURABLE, (FLAG_NO_SAMPLE_ERRORS,))
    assert (blanked.verdict, blanked.flags) == (VERDICT_NOT_MEASURABLE, (FLAG_SAMPLES_BLANKED,))
    assert (faint.verdict, faint.flags) == (VERDICT_NOT_MEASURABLE, (FLAG_CONTINUUM_NOT_MEASURABLE,))
    assert short.verdict == VERDICT_NOT_COVERED
    assert not any(map(is_band_missing_for_m_type, (no_response, no_errors, blanked, faint, short)))


def test_a_few_blank_samples_do_not_stop_the_measurement() -> None:
    """One blank sample in a window leaves the depth as it was."""
    intensity = _sloped_spectrum(0.3)
    intensity[np.argmin(np.abs(WAVELENGTH - 6230.0))] = np.nan

    index = measure_titanium_oxide_index(WAVELENGTH, intensity, np.full(WAVELENGTH.size, 5.0))

    assert index.depth == pytest.approx(0.3, abs=0.002)


@pytest.mark.parametrize(
    ("spectral_type", "is_found"),
    [("A0V", False), ("F5V", False), ("G2V", False), ("M4V", True)],
)
def test_the_band_is_in_cool_reference_stars_only(spectral_type: str, is_found: bool) -> None:
    """Blurred references: no band in hot stars, a deep one in an M star."""
    wavelength, flux = blurred_reference_spectrum(spectral_type, 45.0)

    index = measure_titanium_oxide_index(wavelength, flux, 0.01 * flux)

    assert (index.verdict == VERDICT_DETECTED) is is_found


def _analyze(spectral_type: str, band_filled: bool = False) -> SpectrumAnalysis:
    """Analyze a blurred reference, with its titanium oxide band or without.

    Returns
    -------
    analysis : `SpectrumAnalysis`
        The analysis of the spectrum with 1% errors.
    """
    wavelength, flux = _get_reference_templates()[spectral_type]
    grid = np.arange(4200.0, 8000.0, 9.0)
    intensity = np.interp(grid, wavelength, gaussian_filter1d(flux, 45.0 / 2.355 / 5.0))
    if band_filled:
        inside = (grid > 6145.0) & (grid < 6370.0)
        intensity[inside] = np.interp(grid[inside], grid[~inside], intensity[~inside])
    errors = 0.01 * intensity
    return analyze_spectrum(
        grid, intensity, intensity, intensity_errors=errors, response_corrected_intensity_errors=errors
    )


def test_an_m_star_with_the_band_keeps_its_type_and_gets_one_row() -> None:
    """The band is one row of the table, and nothing is doubtful."""
    analysis = _analyze("M4V")

    rows = [entry for entry in analysis.features if "Titanium oxide" in str(entry["feature"])]
    assert [row["feature"] for row in rows] == [TITANIUM_OXIDE_BAND_NAME]
    assert rows[0]["verdict"] == VERDICT_DETECTED
    assert rows[0]["expected_by_best_fit"] is True
    record = build_classification(analysis.classification, is_emission_source=False)
    assert record.spectral_type is not None
    assert record.spectral_type.startswith("M")
    assert MISSING_TITANIUM_OXIDE_NOTE not in str(record.reason)
    table = build_features_table(analysis.features, analysis.emission_lines, None)
    row = table[table["name"] == TITANIUM_OXIDE_BAND_NAME][0]
    assert (row["line_type"], row["verdict"]) == ("band", "detected")
    assert np.isnan(row["p_value"])


def test_a_type_m_without_the_band_is_doubtful_and_stays_m() -> None:
    """The mark is a note and no class probability; the type is the same."""
    analysis = _analyze("M4V", band_filled=True)
    assert str(analysis.classification["spectral_type"]).startswith("M")
    # The noiseless test spectrum also reads as an emission-line star, which
    # has no class probability either, so that mark is taken off here.
    marked = {**analysis.classification, "is_emission_line_star": False, "reason": None}
    unmarked = {**marked, "is_titanium_oxide_band_missing": False}

    doubtful = build_classification(marked, is_emission_source=False)
    plain = build_classification(unmarked, is_emission_source=False)

    assert doubtful.spectral_type == plain.spectral_type
    assert doubtful.spectral_type_range == plain.spectral_type_range
    assert plain.class_probability is not None
    assert doubtful.class_probability is None
    assert doubtful.reason == f"{MISSING_TITANIUM_OXIDE_NOTE}; {OBSERVED_SPECTRUM_NOTE}"


@pytest.mark.parametrize("spectral_type", ["A0V", "G2V", "K0V"])
def test_no_other_type_is_ever_doubted_for_a_missing_band(spectral_type: str) -> None:
    """Hotter stars have no band to miss."""
    analysis = _analyze(spectral_type)

    assert analysis.classification["is_titanium_oxide_band_missing"] is False


def test_a_found_band_counts_as_a_found_feature_without_a_p_value() -> None:
    """The run's count of found features holds the band."""
    features = [
        {"feature": "Sodium D doublet", "verdict": "not_detected", "p_value": 0.4},
        {"feature": TITANIUM_OXIDE_BAND_NAME, "verdict": "detected"},
    ]

    by_name = {entry.name: entry.value for entry in _feature_metrics(features)}

    assert by_name["significant_feature_count"] == pytest.approx(1.0)
    assert by_name["best_feature_p_value"] == pytest.approx(0.4)
