"""Purpose: Test that a reddened star is classified as it is observed.

Description: Dust makes a star look cooler than it is. The pipeline reports
the type of the spectrum as observed. These tests redden a reference spectrum
and check that the analysis takes no reddening value and removes none.
"""

import inspect

import numpy as np
import pytest

from astrometricslib.models.stellar_source import ladder_steps_between
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import (
    FALLBACK_RESOLUTION_ELEMENT_ANGSTROM,
    ResolutionProfile,
    blur_to_resolution_profile,
    load_line_spread_profile,
)
from astrometricslib.pipelines.spectroscopy.processing.interstellar_extinction import (
    redden_spectrum,
)
from astrometricslib.pipelines.spectroscopy.processing.spectral_classifier import (
    _get_reference_templates,
    classify_spectral_type,
)
from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import analyze_spectrum

CAMERA_NAME = "ZWO ASI 533MM Pro"

# The range the instrument response is valid over (see
# `instrument_response.DEFAULT_RESPONSE_WAVELENGTH_RANGE_ANGSTROM`).
RESPONSE_RANGE_ANGSTROM = (4200.0, 8000.0)

# The colour excess the task's reference case uses.
EBV = 0.3


@pytest.fixture(scope="module")
def line_spread() -> ResolutionProfile:
    """Load the stored line-spread profile of the test camera.

    Returns
    -------
    profile : `ResolutionProfile`
        The instrument's blur along the spectrum.
    """
    profile = load_line_spread_profile(CAMERA_NAME)
    assert profile is not None
    return profile


def blurred_template(spectral_type: str, profile: ResolutionProfile) -> tuple[np.ndarray, np.ndarray]:
    """Give a bundled template blurred to the instrument.

    Parameters
    ----------
    spectral_type : `str`
        The template's label, such as ``"G0V"``.
    profile : `ResolutionProfile`
        The instrument's blur along the spectrum.

    Returns
    -------
    wavelength_angstrom, flux : `tuple` [`np.ndarray`, `np.ndarray`]
        The template inside `RESPONSE_RANGE_ANGSTROM`.
    """
    wavelength, flux = _get_reference_templates()[spectral_type]
    blurred = blur_to_resolution_profile(wavelength, flux, profile)
    inside = (wavelength >= RESPONSE_RANGE_ANGSTROM[0]) & (wavelength <= RESPONSE_RANGE_ANGSTROM[1])
    return wavelength[inside], blurred[inside]


def test_a_reddened_g0v_is_classified_several_subtypes_too_late(
    line_spread: ResolutionProfile,
) -> None:
    """Verify E(B-V) = 0.3 makes a G0V template read as a much cooler type.

    Measured on the bundled templates: K2V, 12 subtypes too late.
    """
    wavelength, flux = blurred_template("G0V", line_spread)
    reddened = redden_spectrum(wavelength, flux, EBV)

    observed = classify_spectral_type(
        wavelength, reddened, FALLBACK_RESOLUTION_ELEMENT_ANGSTROM.default, resolution_profile=line_spread
    )

    steps_too_late = ladder_steps_between("G0V", str(observed["spectral_type"]))
    assert steps_too_late is not None
    assert steps_too_late >= 3


def test_analyze_spectrum_classifies_the_observed_spectrum_and_takes_no_reddening(
    line_spread: ResolutionProfile,
) -> None:
    """Verify the analysis reads the spectrum as observed.

    The reported type is the observed best type, and the analysis has no
    reddening input or record: Gaia's colour excess is only recorded
    afterward (see `record_gaia_reddening`).
    """
    wavelength, flux = blurred_template("G0V", line_spread)
    reddened = redden_spectrum(wavelength, flux, EBV)

    analysis = analyze_spectrum(wavelength, reddened, reddened, resolution_profile=line_spread)

    assert "reddening" not in inspect.signature(analyze_spectrum).parameters
    assert not hasattr(analysis, "reddening")
    assert analysis.classification["spectral_type"] != "G0"
    assert "dereddened" not in str(analysis.classification["reason"] or "")
    observed = classify_spectral_type(
        wavelength, reddened, FALLBACK_RESOLUTION_ELEMENT_ANGSTROM.default, resolution_profile=line_spread
    )
    assert (
        analysis.classification["ranked_types"][0]["spectral_type"]
        == observed["ranked_types"][0]["spectral_type"]
    )


def test_the_observed_classification_carries_a_chi_square_from_the_errors(
    line_spread: ResolutionProfile,
) -> None:
    """Verify the reported type keeps its reduced chi-square.

    With 1% errors on a noiseless spectrum the fit gives a finite chi-square.
    Without errors it would have none.
    """
    wavelength, flux = blurred_template("G0V", line_spread)
    errors = 0.01 * np.abs(flux)

    analysis = analyze_spectrum(
        wavelength,
        flux,
        flux,
        resolution_profile=line_spread,
        intensity_errors=errors,
        response_corrected_intensity_errors=errors,
    )

    chi_square = analysis.classification.get("reduced_chi_square")
    assert isinstance(chi_square, float)
    assert np.isfinite(chi_square)
