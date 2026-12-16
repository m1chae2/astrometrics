"""Purpose: Tests for re-analysing stored spectra with the airmass correction.

Description: `recompute_spectral_analysis.recompute_star` redoes a stored
spectrum's classification. The live pipeline scales the response-corrected
flux for the difference between the target's airmass and the airmass of the
standard star the response was fitted to. These tests check that the
recompute path applies the same correction, with the same factor, so a
recomputed spectrum matches what the pipeline would give. They use the stored
response for the ZWO ASI 533MM Pro camera and a made-up star spectrum, and
never touch a catalog database.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from astrometricslib.api.test.star_library_support import make_catalog, measured_star, save_stars
from astrometricslib.models.spectrum_records import ExtinctionCorrectionRecord
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.stellar_spectrum import (
    EXTRA_ARRAYS_KEY,
    SpectrumCalibration,
    build_stellar_spectrum,
)
from astrometricslib.models.wavelength_scale import WavelengthZeroPointRecord
from astrometricslib.pipelines.shared.airmass import frame_airmass
from astrometricslib.pipelines.spectroscopy.pre_processing.atmospheric_extinction import (
    EXTINCTION_CURVE_NAME,
    REASON_NO_TARGET_AIRMASS,
    apply_extinction_correction,
    extinction_correction_factor,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.instrument_response import (
    apply_instrument_response,
    load_instrument_response,
)
from astrometricslib.pipelines.spectroscopy.test.pre_processing.test_template_shift_fit import make_spectrum
from astrometricslib.scripts.recompute_spectral_analysis import recompute_star

CAMERA_NAME = "ZWO ASI 533MM Pro"
# The camera's wavelength limits, in Angstroms, as the script passes them.
MINIMUM_WAVELENGTH_ANGSTROM = 3000.0
MAXIMUM_WAVELENGTH_ANGSTROM = 10000.0
TARGET_AIRMASS = 1.6


class _FakeImage:
    """A stand-in for a frame that has only a header.

    Attributes
    ----------
    header : `dict`
        The header cards, here only ``AIRMASS``.
    """

    def __init__(self, airmass: float) -> None:
        """Store the airmass as the frame's header.

        Parameters
        ----------
        airmass : `float`
            The value of the ``AIRMASS`` card.
        """
        self.header = {"AIRMASS": airmass}


def _stored_star(target_airmass: float | None) -> StellarObject:
    """Build a star with a stored spectrum, as the pipeline saves it.

    The spectrum is a 9500 K blackbody shape from 3800 A to 9000 A, which
    covers the response's range of 4200 A to 8000 A. The pipeline's
    extinction record carries the airmass of the frame, and the spectrum
    keeps its brightness before any response as the private ``QE_FLUX`` array.

    Parameters
    ----------
    target_airmass : `float` or `None`
        The airmass in the stored extinction record. `None` stores no
        record at all.

    Returns
    -------
    star : `StellarObject`
        A star with a spectrum that `recompute_star` can analyze.
    """
    wavelengths = np.linspace(3800.0, 9000.0, 520)
    wavelength_cm = wavelengths * 1e-8
    # Planck's law shape at 9500 K; only the relative shape matters.
    intensity = 1.0 / (wavelength_cm**5 * np.expm1(1.4388 / (wavelength_cm * 9500.0)))
    intensity = 1000.0 * intensity / intensity.max()
    record = (
        ExtinctionCorrectionRecord(
            is_applied=True,
            target_airmass=target_airmass,
            reference_airmass=1.15,
            curve_name=EXTINCTION_CURVE_NAME,
        )
        if target_airmass is not None
        else None
    )
    spectrum = build_stellar_spectrum(
        wavelengths,
        intensity,
        None,
        target_id="M 27",
        configuration_id="setup-1",
        filter="Star Analyzer 200",
        job_id="job-1",
        calibration=SpectrumCalibration(extinction_correction=record),
        is_response_corrected=False,
        extra_arrays={"RAW_FLUX": intensity, "QE_FLUX": intensity},
    )
    return StellarObject(id="airmass-test-star", name="Airmass test star", spectra=[spectrum])


def _flux_of(star: StellarObject) -> np.ndarray:
    """Give the stored brightness of a star's first spectrum.

    Returns
    -------
    flux : `numpy.ndarray`
        The brightness values.
    """
    return np.asarray(star.spectra[0].data.flux.value, dtype=float)


def _wavelengths_of(star: StellarObject) -> np.ndarray:
    """Give the stored wavelengths of a star's first spectrum.

    Returns
    -------
    wavelengths : `numpy.ndarray`
        The wavelengths, in Angstroms.
    """
    return np.asarray(star.spectra[0].data.spectral_axis.value, dtype=float)


def test_recompute_applies_the_same_extinction_factor_as_the_pipeline() -> None:
    """The recomputed flux equals the pipeline's, checked at one value too.

    The pipeline reads ``AIRMASS`` from the frame header and calls
    `apply_extinction_correction` with the response's reference airmass.
    This test makes the same call for a header with the stored airmass and
    compares the whole recomputed spectrum with it. It then compares one
    value (the sample nearest H-beta) with the response-corrected value
    times `extinction_correction_factor`.
    """
    response = load_instrument_response(CAMERA_NAME)
    assert response is not None
    assert response.reference_airmass == pytest.approx(1.15)
    star = _stored_star(TARGET_AIRMASS)
    wavelengths = _wavelengths_of(star)
    stored_intensity = np.asarray(star.spectra[0].data.meta[EXTRA_ARRAYS_KEY]["QE_FLUX"], dtype=float)

    assert recompute_star(star, response, MINIMUM_WAVELENGTH_ANGSTROM, MAXIMUM_WAVELENGTH_ANGSTROM)

    uncorrected = apply_instrument_response(wavelengths, stored_intensity, response)
    pipeline_flux, _ = apply_extinction_correction(
        wavelengths,
        uncorrected,
        frame_airmass(_FakeImage(TARGET_AIRMASS).header).airmass,
        response.reference_airmass,
    )
    recomputed = _flux_of(star)
    np.testing.assert_allclose(recomputed, pipeline_flux, rtol=1e-12, equal_nan=True)

    index = int(np.argmin(np.abs(wavelengths - 4861.0)))
    factor = extinction_correction_factor(wavelengths[index], TARGET_AIRMASS, 1.15)
    assert factor > 1.05
    assert recomputed[index] == pytest.approx(uncorrected[index] * factor, rel=1e-12)


def test_recompute_records_the_extinction_correction() -> None:
    """The extinction record says it was applied, with both airmasses."""
    response = load_instrument_response(CAMERA_NAME)
    star = _stored_star(TARGET_AIRMASS)

    recompute_star(star, response, MINIMUM_WAVELENGTH_ANGSTROM, MAXIMUM_WAVELENGTH_ANGSTROM)

    record = star.spectra[0].calibration.extinction_correction
    assert record is not None
    assert record.is_applied
    assert record.target_airmass == pytest.approx(TARGET_AIRMASS)
    assert record.reference_airmass == pytest.approx(1.15)
    assert record.curve_name == EXTINCTION_CURVE_NAME
    assert record.reason is None
    assert star.spectra[0].calibration.instrument_response.is_applied


def test_recompute_is_repeatable() -> None:
    """Recomputing twice gives the same flux, not a doubled correction."""
    response = load_instrument_response(CAMERA_NAME)
    star = _stored_star(TARGET_AIRMASS)

    recompute_star(star, response, MINIMUM_WAVELENGTH_ANGSTROM, MAXIMUM_WAVELENGTH_ANGSTROM)
    first = _flux_of(star)
    recompute_star(star, response, MINIMUM_WAVELENGTH_ANGSTROM, MAXIMUM_WAVELENGTH_ANGSTROM)
    second = _flux_of(star)

    np.testing.assert_allclose(second, first, rtol=1e-12, equal_nan=True)


def test_recompute_skips_the_correction_without_a_recorded_airmass() -> None:
    """A spectrum with no stored airmass is left uncorrected and says so."""
    response = load_instrument_response(CAMERA_NAME)
    star = _stored_star(None)
    wavelengths = _wavelengths_of(star)
    stored_intensity = np.asarray(star.spectra[0].data.meta[EXTRA_ARRAYS_KEY]["QE_FLUX"], dtype=float)

    recompute_star(star, response, MINIMUM_WAVELENGTH_ANGSTROM, MAXIMUM_WAVELENGTH_ANGSTROM)

    np.testing.assert_allclose(
        _flux_of(star),
        apply_instrument_response(wavelengths, stored_intensity, response),
        rtol=1e-12,
        equal_nan=True,
    )
    record = star.spectra[0].calibration.extinction_correction
    assert record is not None
    assert not record.is_applied
    assert record.reason == REASON_NO_TARGET_AIRMASS
    assert record.reference_airmass == pytest.approx(1.15)


def test_recompute_without_a_response_records_no_extinction_correction() -> None:
    """With no stored response there is nothing to correct and no record."""
    star = _stored_star(TARGET_AIRMASS)

    recompute_star(star, None, MINIMUM_WAVELENGTH_ANGSTROM, MAXIMUM_WAVELENGTH_ANGSTROM)

    assert star.spectra[0].calibration.extinction_correction is None
    assert not star.spectra[0].calibration.instrument_response.is_applied


def _star_with_zero_point_record(
    shift_angstrom: float, stored_offset_angstrom: float, has_record: bool = True
) -> tuple[StellarObject, np.ndarray]:
    """Build a stored A-star spectrum with a known wavelength error.

    Every wavelength truly reads ``shift_angstrom`` too high. The pipeline
    removed ``stored_offset_angstrom`` before saving, so the stored
    wavelengths are the read wavelengths minus that.

    Parameters
    ----------
    shift_angstrom : `float`
        How much too high the wavelengths truly read, in Angstroms.
    stored_offset_angstrom : `float`
        The offset the stored zero-point record says was removed.
    has_record : `bool`, optional
        `False` stores no zero-point record.

    Returns
    -------
    star : `StellarObject`
        The star with its stored spectrum.
    read_wavelengths : `numpy.ndarray`
        The wavelengths with the full error still in them.
    """
    read_wavelengths, brightness, errors = make_spectrum("A2V", shift_angstrom, 0.003, seed=4)
    record = (
        WavelengthZeroPointRecord(offset_angstrom=stored_offset_angstrom, is_applied=True)
        if has_record
        else None
    )
    spectrum = build_stellar_spectrum(
        read_wavelengths - stored_offset_angstrom,
        brightness,
        errors,
        target_id="M 27",
        configuration_id="setup-1",
        filter="Star Analyzer 200",
        job_id="job-1",
        calibration=SpectrumCalibration(wavelength_zero_point=record),
        is_response_corrected=False,
        extra_arrays={"RAW_FLUX": brightness},
    )
    return StellarObject(id="zero-point-star", name="Zero point star", spectra=[spectrum]), read_wavelengths


def test_recompute_measures_the_zero_point_again_from_the_whole_spectrum() -> None:
    """The stored offset is added back and the template fit replaces it."""
    star, read_wavelengths = _star_with_zero_point_record(14.0, 6.0)

    assert recompute_star(star, None, MINIMUM_WAVELENGTH_ANGSTROM, MAXIMUM_WAVELENGTH_ANGSTROM)

    record = star.spectra[0].calibration.wavelength_zero_point
    assert record is not None
    assert record.method == "template_shift"
    assert record.is_applied is True
    assert record.offset_angstrom == pytest.approx(14.0, abs=3.0)
    np.testing.assert_allclose(_wavelengths_of(star), read_wavelengths - record.offset_angstrom, atol=1e-9)


def test_recompute_of_the_zero_point_is_repeatable() -> None:
    """A second run gives the same wavelengths, not a doubled correction."""
    star, _ = _star_with_zero_point_record(14.0, 6.0)

    recompute_star(star, None, MINIMUM_WAVELENGTH_ANGSTROM, MAXIMUM_WAVELENGTH_ANGSTROM)
    first = _wavelengths_of(star)
    recompute_star(star, None, MINIMUM_WAVELENGTH_ANGSTROM, MAXIMUM_WAVELENGTH_ANGSTROM)
    second = _wavelengths_of(star)

    np.testing.assert_allclose(second, first, atol=1e-6)


def test_recompute_leaves_a_spectrum_with_no_zero_point_record_alone() -> None:
    """With no record, it is not known if the wavelengths were corrected."""
    star, read_wavelengths = _star_with_zero_point_record(14.0, 0.0, has_record=False)

    recompute_star(star, None, MINIMUM_WAVELENGTH_ANGSTROM, MAXIMUM_WAVELENGTH_ANGSTROM)

    assert star.spectra[0].calibration.wavelength_zero_point is None
    np.testing.assert_allclose(_wavelengths_of(star), read_wavelengths)


def test_recompute_saves_back_to_the_same_stack_row(
    tmp_path: Path, make_light_curve: Callable[..., Any]
) -> None:
    """A recomputed star saves to the stack row its spectrum came from."""
    catalog = make_catalog(tmp_path, ["M 27"])
    spectrum = _stored_star(TARGET_AIRMASS).spectra[0]
    star = measured_star(
        make_light_curve, "S1", 299.9, 22.7, target_ids=("M 27",), points=0, spectra=[spectrum]
    )
    save_stars(catalog, [star])
    access = catalog._catalog_access
    stored = access.get_by_ids("stellar_catalog", ["S1"])[0]

    recompute_star(
        stored,
        load_instrument_response(CAMERA_NAME),
        MINIMUM_WAVELENGTH_ANGSTROM,
        MAXIMUM_WAVELENGTH_ANGSTROM,
    )
    access.merge_and_record("stellar_catalog", [stored], lambda _existing, updated: updated)

    reread = access.get_by_ids("stellar_catalog", ["S1"])[0]
    assert len(reread.spectra) == 1
    assert (reread.spectra[0].target_id, reread.spectra[0].filter) == ("M 27", "Star Analyzer 200")
    assert reread.spectra[0].calibration.instrument_response.is_applied
