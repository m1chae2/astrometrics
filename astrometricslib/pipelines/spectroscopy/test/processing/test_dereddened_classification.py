"""Purpose: Test that dereddening fixes a classification that dust broke.

Description: Interstellar dust tilts a spectrum toward the red, and the
template classifier reads the tilt as a cooler star. These tests start from a
bundled Pickles template of known type, blur it to the instrument's stored
line spread, redden it with the Cardelli, Clayton and Mathis law, and classify
it with and without the reddening removed. The truth is the template's own
type, so no catalog value is involved.

They also check that `analyze_spectrum` classifies the observed spectrum only
(it takes no reddening), and the record of Gaia's E(B-V) that
`record_gaia_reddening` makes beside the measured type, for comparison.
"""

import inspect

import numpy as np
import pytest

from astrometricslib._internal.drivers.interfaces.reddening_driver import ReddeningEstimate
from astrometricslib.models.stellar_source import ladder_position, ladder_steps_between
from astrometricslib.pipelines.spectroscopy.post_processing.compare_to_catalog import record_gaia_reddening
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import (
    FALLBACK_RESOLUTION_ELEMENT_ANGSTROM,
    ResolutionProfile,
    blur_to_resolution_profile,
    load_line_spread_profile,
)
from astrometricslib.pipelines.spectroscopy.processing.interstellar_extinction import (
    deredden_spectrum,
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


def best_type(wavelength: np.ndarray, spectrum: np.ndarray, profile: ResolutionProfile) -> str:
    """Classify a spectrum with the stored line spread.

    Parameters
    ----------
    wavelength : `np.ndarray`
        Wavelengths in Angstroms.
    spectrum : `np.ndarray`
        The response-corrected spectrum.
    profile : `ResolutionProfile`
        The instrument's blur along the spectrum.

    Returns
    -------
    spectral_type : `str`
        The best template type.
    """
    result = classify_spectral_type(
        wavelength, spectrum, FALLBACK_RESOLUTION_ELEMENT_ANGSTROM.default, resolution_profile=profile
    )
    return str(result["spectral_type"])


def test_a_reddened_g0v_is_classified_several_subtypes_too_late_without_dereddening(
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


def test_dereddening_with_the_known_colour_excess_recovers_g0v(line_spread: ResolutionProfile) -> None:
    """Verify the type is within one subtype of G0V once E(B-V) is removed."""
    wavelength, flux = blurred_template("G0V", line_spread)
    reddened = redden_spectrum(wavelength, flux, EBV)

    dereddened = classify_spectral_type(
        wavelength,
        deredden_spectrum(wavelength, reddened, EBV),
        FALLBACK_RESOLUTION_ELEMENT_ANGSTROM.default,
        resolution_profile=line_spread,
    )

    steps = ladder_steps_between("G0V", str(dereddened["spectral_type"]))
    assert steps is not None
    assert abs(steps) <= 1


@pytest.mark.parametrize("true_type", ["B8V", "A0V", "F5V", "K0V", "M0V"])
def test_dereddening_never_makes_a_reddened_template_worse(
    true_type: str, line_spread: ResolutionProfile
) -> None:
    """Verify the dereddened type is no further off than the observed one."""
    wavelength, flux = blurred_template(true_type, line_spread)
    reddened = redden_spectrum(wavelength, flux, EBV)
    truth = ladder_position(true_type)
    assert truth is not None

    def distance(spectrum: np.ndarray) -> float:
        """Give how far a spectrum's best type is from the truth.

        Returns
        -------
        steps : `float`
            The distance in subtypes.
        """
        position = ladder_position(best_type(wavelength, spectrum, line_spread))
        assert position is not None
        return abs(position - truth)

    assert distance(deredden_spectrum(wavelength, reddened, EBV)) <= distance(reddened)


def test_a_modest_error_in_the_colour_excess_still_helps(line_spread: ResolutionProfile) -> None:
    """Verify using E(B-V) = 0.25 for a star with 0.30 still beats using none.

    Catalog values are estimates, so the correction has to help when it is a
    little wrong.
    """
    wavelength, flux = blurred_template("G0V", line_spread)
    reddened = redden_spectrum(wavelength, flux, EBV)
    partly_removed = deredden_spectrum(wavelength, reddened, 0.25)

    uncorrected = abs(ladder_steps_between("G0V", best_type(wavelength, reddened, line_spread)) or 0.0)
    partly_corrected = abs(
        ladder_steps_between("G0V", best_type(wavelength, partly_removed, line_spread)) or 0.0
    )
    assert partly_corrected < uncorrected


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


def test_gaia_reddening_is_recorded_beside_the_measured_type_and_removes_nothing() -> None:
    """Verify the record holds Gaia's E(B-V) and the measured type."""
    estimate = ReddeningEstimate(ebv=EBV, source="Gaia DR3 GSP-Phot E(BP-RP) / 1.339", gaia_source_id=42)

    record = record_gaia_reddening(estimate, "K")

    assert record is not None
    assert record.ebv == pytest.approx(EBV)
    assert record.ebv_source == "Gaia DR3 GSP-Phot E(BP-RP) / 1.339"
    assert record.gaia_source_id == "42"
    assert record.observed_best_type == "K"
    assert record.dereddened_best_type == ""
    assert record.type_shift_steps is None
    assert record_gaia_reddening(estimate, "Unknown").observed_best_type == ""  # type: ignore[union-attr]
    assert record_gaia_reddening(None, "K") is None
