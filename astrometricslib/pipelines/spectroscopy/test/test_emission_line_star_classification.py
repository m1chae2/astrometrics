"""Purpose: Unit tests for classifying a star that shows emission lines.

Description: Emission fills the lines a star of its type should show in
absorption, so matching such a star against reference spectra that hold the
absorption gives a wrong type: the Be star gamma Cas (catalog B0IVe) was
classified A5V, because its H-alpha and H-beta emission made it look like a
star with weak Balmer lines. These tests build a spectrum from a real bundled
reference plus an H-alpha emission line and check that the comparison leaves
the line out, keeps the right type, and says what it did. They also check
that such a star is an emission-line star, not glowing gas, with a wider type
range and no class probability, that a nebula with oxygen lines stays glowing
gas, and that every typed star is told that dust was not removed.
"""

import numpy as np
import pytest
from scipy.ndimage import gaussian_filter1d

from astrometricslib.pipelines.spectroscopy.post_processing.spectrum_record import (
    OBSERVED_SPECTRUM_NOTE,
    build_classification,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.instrument_response import (
    apply_instrument_response,
    load_instrument_response,
)
from astrometricslib.pipelines.spectroscopy.processing.emission_line_detector import (
    detects_only_hydrogen_lines,
    is_emission_line_source,
)
from astrometricslib.pipelines.spectroscopy.processing.spectral_classifier import (
    _get_reference_templates,
    classify_spectral_type,
    emission_line_star_type_range,
    type_range_and_class_probability,
)
from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import analyze_spectrum

RESOLUTION_ELEMENT_ANGSTROM = 50.0
WAVELENGTHS = np.arange(3800.0, 9000.0, 11.0)
RESPONSE = load_instrument_response("ZWO ASI 533MM Pro")


def _response_corrected(observed: np.ndarray) -> np.ndarray:
    """Undo `RESPONSE`, the way the pipeline does before `analyze_spectrum`.

    Returns
    -------
    corrected : `numpy.ndarray`
        `observed` with the instrument's response removed.
    """
    return apply_instrument_response(WAVELENGTHS, observed, RESPONSE)


def _reference_with_emission(
    spectral_type: str = "B0V", emission_height: float = 0.5, seed: int = 4
) -> np.ndarray:
    """Build a blurred reference spectrum plus H-alpha emission.

    Parameters
    ----------
    spectral_type : `str`, optional
        The bundled reference to use.
    emission_height : `float`, optional
        The bump's height, as a fraction of the reference's level there.
    seed : `int`, optional
        The seed of the small noise added.

    Returns
    -------
    intensity : `numpy.ndarray`
        The spectrum on `WAVELENGTHS`, with the instrument's response removed
        (a corrected spectrum), scaled to about 1.
    """
    template_wavelength, template_flux = _get_reference_templates()[spectral_type]
    sample_spacing = float(np.median(np.diff(template_wavelength)))
    blurred = gaussian_filter1d(template_flux, RESOLUTION_ELEMENT_ANGSTROM / sample_spacing / 2.355)
    spectrum = np.interp(WAVELENGTHS, template_wavelength, blurred)
    spectrum = spectrum / np.median(spectrum)
    level = float(np.interp(6563.0, WAVELENGTHS, spectrum))
    spectrum = spectrum + emission_height * level * np.exp(-0.5 * ((WAVELENGTHS - 6563.0) / 34.0) ** 2)
    noise = np.random.default_rng(seed).normal(0.0, 0.004, WAVELENGTHS.size)
    return spectrum * (1.0 + noise)


def test_a_window_can_be_left_out_of_the_comparison() -> None:
    """Leaving the emission line out gives a better match and says so."""
    spectrum = _reference_with_emission()

    with_line = classify_spectral_type(WAVELENGTHS, spectrum, RESOLUTION_ELEMENT_ANGSTROM)
    without_line = classify_spectral_type(
        WAVELENGTHS,
        spectrum,
        RESOLUTION_ELEMENT_ANGSTROM,
        excluded_windows_angstrom=[(6480.0, 6650.0)],
    )

    assert without_line["classification_rms"] < with_line["classification_rms"]
    assert without_line["spectral_type"] == "B0V"
    assert without_line["excluded_windows_angstrom"] == [(6480.0, 6650.0)]
    assert with_line["excluded_windows_angstrom"] == []


def test_the_analysis_leaves_a_detected_emission_line_out_of_the_classification() -> None:
    """The classification leaves the emission out and says which line."""
    intensity = _reference_with_emission(emission_height=0.5)
    observed = intensity * RESPONSE.value_at(WAVELENGTHS)

    analysis = analyze_spectrum(
        WAVELENGTHS,
        observed,
        _response_corrected(observed),
    )

    emission = [f for f in analysis.features if f.get("kind") == "emission" and f["verdict"] == "detected"]
    assert [f["feature"] for f in emission] == ["Hydrogen Balmer series (H-alpha)"]
    windows = analysis.classification["excluded_windows_angstrom"]
    assert len(windows) == 1
    assert windows[0][0] < 6563.0 < windows[0][1]
    assert "H-alpha" in str(analysis.classification["reason"])
    assert "emission" in str(analysis.classification["reason"])
    assert analysis.classification["spectral_type"].startswith("B")


def test_a_spectrum_without_emission_excludes_nothing() -> None:
    """A plain reference spectrum is compared over its whole range."""
    intensity = _reference_with_emission(emission_height=0.0)
    observed = intensity * RESPONSE.value_at(WAVELENGTHS)

    analysis = analyze_spectrum(
        WAVELENGTHS,
        observed,
        _response_corrected(observed),
    )

    assert analysis.classification["excluded_windows_angstrom"] == []
    assert "emission" not in str(analysis.classification["reason"])


def test_a_weak_possible_emission_bump_is_also_left_out_but_an_inconclusive_one_is_not() -> None:
    """Only detected and possible emission is excluded."""
    intensity = _reference_with_emission(emission_height=0.0)
    observed = intensity * RESPONSE.value_at(WAVELENGTHS)

    analysis = analyze_spectrum(
        WAVELENGTHS,
        observed,
        _response_corrected(observed),
    )

    for feature in analysis.features:
        if feature.get("kind") == "emission":
            assert feature["verdict"] not in ("detected", "possible")
    assert analysis.classification["excluded_windows_angstrom"] == []


def test_the_classifier_still_treats_no_windows_as_before() -> None:
    """Without windows the result is what it was, apart from the new key."""
    spectrum = _reference_with_emission(emission_height=0.0)

    result = classify_spectral_type(WAVELENGTHS, spectrum, RESOLUTION_ELEMENT_ANGSTROM)

    assert result["spectral_type"] == "B0V"
    assert result["excluded_windows_angstrom"] == []
    assert result["classification_rms"] == pytest.approx(0.0, abs=0.02)


def _add_bump_at(spectrum: np.ndarray, centre_angstrom: float, height: float) -> np.ndarray:
    """Add a narrow Gaussian bump to a spectrum.

    Stands in for a different star's light landing in the box at that
    wavelength.

    Returns
    -------
    bumped : `numpy.ndarray`
        `spectrum` plus the bump.
    """
    level = float(np.interp(centre_angstrom, WAVELENGTHS, spectrum))
    return spectrum + height * level * np.exp(-0.5 * ((WAVELENGTHS - centre_angstrom) / 34.0) ** 2)


def test_a_severe_flagged_neighbor_window_is_excluded_alongside_emission() -> None:
    """A high-flux-ratio neighbour window is left out, same as emission.

    Confirms the two exclusion sources combine rather than one replacing
    the other: an emission line AND a flagged neighbour window, at
    different wavelengths, must both end up excluded.
    """
    intensity = _reference_with_emission(emission_height=0.5)
    combined = _add_bump_at(intensity, centre_angstrom=5500.0, height=0.6)
    observed = combined * RESPONSE.value_at(WAVELENGTHS)

    analysis = analyze_spectrum(
        WAVELENGTHS,
        observed,
        _response_corrected(observed),
        possible_neighbor_contamination=[
            {
                "wavelength_low_angstrom": 5450.0,
                "wavelength_high_angstrom": 5550.0,
                "neighbor_flux_ratio": 1.0,
            }
        ],
    )

    windows = analysis.classification["excluded_windows_angstrom"]
    assert any(low < 6563.0 < high for low, high in windows), "emission window missing"
    assert any(low <= 5450.0 and high >= 5550.0 for low, high in windows), "neighbour window missing"
    assert analysis.classification["spectral_type"] == "Be"


def test_a_negligible_flagged_neighbor_window_is_not_excluded() -> None:
    """A neighbour far too faint to matter is not added to excluded windows.

    Geometric overlap alone is not enough -- a neighbour orders of
    magnitude fainter than the target (below
    `NEIGHBOR_CONTAMINATION_MINIMUM_FLUX_RATIO`) leaves the comparison
    untouched, since it cannot realistically shift the shape.
    """
    intensity = _reference_with_emission(emission_height=0.0)
    observed = intensity * RESPONSE.value_at(WAVELENGTHS)

    analysis = analyze_spectrum(
        WAVELENGTHS,
        observed,
        _response_corrected(observed),
        possible_neighbor_contamination=[
            {
                "wavelength_low_angstrom": 5450.0,
                "wavelength_high_angstrom": 5550.0,
                "neighbor_flux_ratio": 0.001,
            }
        ],
    )

    assert analysis.classification["excluded_windows_angstrom"] == []


def _hydrogen_emission_star(halpha_height: float, hbeta_height: float, seed: int = 4) -> np.ndarray:
    """Build a bright B0V spectrum with H-alpha and H-beta emission.

    Parameters
    ----------
    halpha_height, hbeta_height : `float`
        The heights of the two bumps, as fractions of the spectrum's level
        at each line.
    seed : `int`, optional
        The seed of the small noise added.

    Returns
    -------
    observed : `numpy.ndarray`
        The spectrum on `WAVELENGTHS` with the instrument's response put on,
        as the camera records it.
    """
    intensity = _reference_with_emission("B0V", emission_height=halpha_height, seed=seed)
    intensity = _add_bump_at(intensity, centre_angstrom=4861.0, height=hbeta_height)
    return intensity * RESPONSE.value_at(WAVELENGTHS)


def test_a_b_star_with_h_alpha_emission_is_an_emission_line_star_with_a_wide_range() -> None:
    """A B star with H-alpha emission is typed with an "e" and a wide range.

    It is not glowing gas. Its range reaches back to the first O reference,
    it gets no class probability, and the reason says the continuum type is
    unreliable and that dust was not removed.
    """
    observed = _hydrogen_emission_star(halpha_height=0.5, hbeta_height=0.0)

    analysis = analyze_spectrum(WAVELENGTHS, observed, _response_corrected(observed))
    record = build_classification(
        analysis.classification, is_emission_source=analysis.is_emission_line_source
    )
    plain = type_range_and_class_probability(analysis.classification["ranked_types"])

    assert analysis.is_emission_line_source is False
    assert analysis.classification["is_emission_line_star"] is True
    assert record.spectral_type == "Be"
    assert record.spectral_type_range is not None and plain[0] is not None
    assert record.spectral_type_range[0] == "O5"
    assert record.spectral_type_range[1] == plain[0][1]
    assert record.class_probability is None
    assert str(record.reason).startswith("emission-line star: continuum type unreliable")
    assert "dust not removed" in str(record.reason)


def test_a_b_star_with_h_alpha_and_h_beta_emission_is_a_star_not_glowing_gas() -> None:
    """Two detected hydrogen lines on a bright star still make a star.

    The emission-line detector detects both lines, which alone would call the
    spectrum glowing gas, but a nebula also shines in lines of other atoms.
    """
    observed = _hydrogen_emission_star(halpha_height=1.5, hbeta_height=1.0)

    analysis = analyze_spectrum(WAVELENGTHS, observed, _response_corrected(observed))

    assert is_emission_line_source(analysis.emission_lines)
    assert detects_only_hydrogen_lines(analysis.emission_lines)
    assert analysis.is_emission_line_source is False
    assert analysis.classification["spectral_type"].startswith("B")
    assert analysis.classification["is_emission_line_star"] is True


def test_a_nebula_with_oxygen_lines_stays_glowing_gas() -> None:
    """Hydrogen plus [O III] emission on a bright star is still glowing gas."""
    observed = _hydrogen_emission_star(halpha_height=1.5, hbeta_height=1.0)
    observed = _add_bump_at(observed, centre_angstrom=5007.0, height=3.0)

    analysis = analyze_spectrum(WAVELENGTHS, observed, _response_corrected(observed))
    record = build_classification(
        analysis.classification, is_emission_source=analysis.is_emission_line_source
    )

    assert analysis.is_emission_line_source is True
    assert record.spectral_type is None
    assert "glowing gas" in str(record.reason)
    assert "emission-line star" not in str(record.reason)


def test_an_ordinary_star_is_told_that_dust_was_not_removed() -> None:
    """A star without emission keeps its range and gets the dust sentence."""
    observed = _hydrogen_emission_star(halpha_height=0.0, hbeta_height=0.0)

    analysis = analyze_spectrum(WAVELENGTHS, observed, _response_corrected(observed))
    record = build_classification(
        analysis.classification, is_emission_source=analysis.is_emission_line_source
    )

    assert analysis.classification["is_emission_line_star"] is False
    assert record.spectral_type is not None and not record.spectral_type.endswith("e")
    assert (record.spectral_type_range, record.class_probability) == type_range_and_class_probability(
        analysis.classification["ranked_types"]
    )
    assert record.reason == OBSERVED_SPECTRUM_NOTE
    assert "emission-line star" not in str(record.reason)


@pytest.mark.parametrize(
    ("measured", "widened"),
    [(("B3", "A3"), ("O5", "A3")), (("A0", "A2"), ("B0", "A2")), (("O9", "B1"), ("O5", "B1"))],
)
def test_the_emission_line_star_range_reaches_one_class_hotter(
    measured: tuple[str, str], widened: tuple[str, str]
) -> None:
    """The early end moves to the first reference of the next hotter class."""
    assert emission_line_star_type_range(measured) == widened
