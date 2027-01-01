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
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from astrometricslib import Astrometrics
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
from astrometricslib.pipelines.spectroscopy.pre_processing.equipment_correction import (
    EquipmentSetup,
    ShapeFit,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.equipment_correction_store import (
    ACCEPTED,
    store_for_catalog_access,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.equipment_rebuild import (
    setup_fingerprint,
    setup_key_for,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.instrument_response import (
    apply_instrument_response,
    load_instrument_response,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import (
    load_line_spread_profile,
    resolve_resolution_element_angstrom,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.wavelength_zero_point import (
    measure_wavelength_zero_point,
)
from astrometricslib.pipelines.spectroscopy.test.pre_processing.test_template_shift_fit import make_spectrum
from astrometricslib.pipelines.spectroscopy.test.processing.test_spectrum_analysis_redshift import _nebula
from astrometricslib.scripts import recompute_spectral_analysis as recompute_module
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


def _response_corrected_star(
    wavelengths: np.ndarray, brightness: np.ndarray, errors: np.ndarray | None
) -> StellarObject:
    """Build a star stored with its flux response-corrected.

    The stored flux is twice the brightness before the response, as if a
    response of 0.5 had been divided out; the stored errors belong to that
    flux. ``QE_FLUX`` keeps the brightness before the response.

    Parameters
    ----------
    wavelengths, brightness : `numpy.ndarray`
        The spectrum before the response.
    errors : `numpy.ndarray` or `None`
        The 1-sigma errors of `brightness`, or `None` to store none.

    Returns
    -------
    star : `StellarObject`
        The star with its stored spectrum.
    """
    spectrum = build_stellar_spectrum(
        wavelengths,
        2.0 * brightness,
        None if errors is None else 2.0 * errors,
        target_id="M 27",
        configuration_id="setup-1",
        filter="Star Analyzer 200",
        job_id="job-1",
        is_response_corrected=True,
        extra_arrays={"RAW_FLUX": brightness, "QE_FLUX": brightness},
    )
    return StellarObject(id="response-star", name="Response star", spectra=[spectrum])


def test_recompute_gives_a_response_corrected_emission_source_a_redshift() -> None:
    """The stored errors are turned back onto the flux before the response.

    A response-corrected emission-line source then has error bars for the
    redshift step, so it gets a redshift and its error.
    """
    wavelengths, brightness, errors = _nebula(0.0)
    star = _response_corrected_star(wavelengths, brightness, errors)

    recompute_star(star, None, MINIMUM_WAVELENGTH_ANGSTROM, MAXIMUM_WAVELENGTH_ANGSTROM)

    classification = star.spectra[0].classification
    assert classification.is_emission_source
    assert classification.redshift is not None, classification.reason
    assert classification.redshift_err is not None and classification.redshift_err > 0.0
    assert "no uncertainty" not in str(classification.reason)


def test_recompute_errors_change_only_the_equivalent_widths_of_an_absorption_star() -> None:
    """For an absorption star the errors add equivalent widths, nothing else.

    The same stored star with and without errors gets the same type, the
    same quality entries, verdicts, depths, significances and p-values; only
    the equivalent width and its error are filled in.
    """
    wavelengths, brightness, errors = make_spectrum("A2V", 0.0, 0.003, seed=4)
    with_errors = _response_corrected_star(wavelengths, brightness, errors)
    without_errors = _response_corrected_star(wavelengths, brightness, None)

    for star in (with_errors, without_errors):
        recompute_star(star, None, MINIMUM_WAVELENGTH_ANGSTROM, MAXIMUM_WAVELENGTH_ANGSTROM)

    measured, bare = with_errors.spectra[0], without_errors.spectra[0]
    assert not measured.classification.is_emission_source
    assert measured.classification.redshift is None
    assert measured.classification == bare.classification
    assert measured.quality == bare.quality
    for column in measured.features.colnames:
        if column.startswith("equivalent_width"):
            continue
        np.testing.assert_array_equal(
            np.asarray(measured.features[column]), np.asarray(bare.features[column]), err_msg=column
        )
    assert np.isfinite(np.asarray(measured.features["equivalent_width"], dtype=float)).any()
    assert not np.isfinite(np.asarray(bare.features["equivalent_width"], dtype=float)).any()


def test_recompute_weights_the_zero_point_fit_like_the_pipeline(monkeypatch: pytest.MonkeyPatch) -> None:
    """The zero-point fit gets the extracted brightness and its own errors.

    The pipeline fits the zero point on the extracted brightness, weighted
    by the extraction errors. A response-corrected stored spectrum keeps
    only the errors of its corrected flux, so the script carries them back.
    The weights it passes must equal the extraction errors, and the offset
    must equal the one the pipeline's call gives for the same spectrum.
    """
    read_wavelengths, brightness, extraction_errors = make_spectrum("A2V", 12.0, 0.003, seed=4)
    # A correction factor that changes along the spectrum, as a response does.
    factor = 1.5 + read_wavelengths / 10000.0
    spectrum = build_stellar_spectrum(
        read_wavelengths,
        brightness * factor,
        extraction_errors * factor,
        target_id="M 27",
        configuration_id="setup-1",
        filter="Star Analyzer 200",
        job_id="job-1",
        calibration=SpectrumCalibration(
            wavelength_zero_point=WavelengthZeroPointRecord(offset_angstrom=0.0, is_applied=True)
        ),
        is_response_corrected=True,
        extra_arrays={"RAW_FLUX": brightness, "QE_FLUX": brightness},
    )
    star = StellarObject(id="weighted-star", name="Weighted star", spectra=[spectrum])
    passed_errors: list[np.ndarray | None] = []

    def capture(*arguments: Any, **options: Any) -> WavelengthZeroPointRecord:
        """Record the errors passed to the zero-point fit, then run it.

        Parameters
        ----------
        *arguments, **options : `Any`
            The arguments of `measure_wavelength_zero_point`.

        Returns
        -------
        record : `WavelengthZeroPointRecord`
            The fit's result.
        """
        passed_errors.append(options.get("intensity_error"))
        return measure_wavelength_zero_point(*arguments, **options)

    monkeypatch.setattr(recompute_module, "measure_wavelength_zero_point", capture)

    recompute_star(star, None, MINIMUM_WAVELENGTH_ANGSTROM, MAXIMUM_WAVELENGTH_ANGSTROM)

    assert passed_errors[0] is not None
    np.testing.assert_allclose(passed_errors[0], extraction_errors, rtol=1e-9)
    blur_angstrom, _ = resolve_resolution_element_angstrom(read_wavelengths, None)
    pipeline_record = measure_wavelength_zero_point(
        read_wavelengths, brightness, blur_angstrom, None, None, intensity_error=extraction_errors
    )
    record = star.spectra[0].calibration.wavelength_zero_point
    assert record is not None and pipeline_record.offset_angstrom is not None
    assert record.offset_angstrom == pytest.approx(pipeline_record.offset_angstrom, abs=1e-9)


# The range of a made-up instrument response, in Angstroms. Outside it the
# corrected flux and its errors are NaN, as `apply_instrument_response` gives.
RESPONSE_RANGE_ANGSTROM = (4200.0, 8000.0)


def _star_outside_the_response(with_extraction_errors: bool) -> tuple[StellarObject, np.ndarray, np.ndarray]:
    """Build a corrected spectrum whose flux is NaN outside the response.

    Parameters
    ----------
    with_extraction_errors : `bool`
        Whether to store the private ``RAW_FLUX_ERR`` array, as the pipeline
        now does.

    Returns
    -------
    star : `StellarObject`
        The star with its stored spectrum.
    brightness, extraction_errors : `numpy.ndarray`
        The extracted brightness and its errors.
    """
    read_wavelengths, brightness, extraction_errors = make_spectrum("A2V", 12.0, 0.003, seed=4)
    inside = (read_wavelengths >= RESPONSE_RANGE_ANGSTROM[0]) & (
        read_wavelengths <= RESPONSE_RANGE_ANGSTROM[1]
    )
    factor = np.where(inside, 1.5 + read_wavelengths / 10000.0, np.nan)
    extras = {"RAW_FLUX": brightness, "QE_FLUX": brightness}
    if with_extraction_errors:
        extras["RAW_FLUX_ERR"] = extraction_errors
    spectrum = build_stellar_spectrum(
        read_wavelengths,
        brightness * factor,
        extraction_errors * factor,
        target_id="M 27",
        configuration_id="setup-1",
        filter="Star Analyzer 200",
        job_id="job-1",
        calibration=SpectrumCalibration(
            wavelength_zero_point=WavelengthZeroPointRecord(offset_angstrom=0.0, is_applied=True)
        ),
        is_response_corrected=True,
        extra_arrays=extras,
    )
    return (
        StellarObject(id="range-star", name="Range star", spectra=[spectrum]),
        brightness,
        extraction_errors,
    )


def _captured_zero_point_errors(monkeypatch: pytest.MonkeyPatch, star: StellarObject) -> np.ndarray | None:
    """Recompute a star and give the errors passed to its zero-point fit.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Used to wrap `measure_wavelength_zero_point`.
    star : `StellarObject`
        The star to recompute.

    Returns
    -------
    errors : `numpy.ndarray` or `None`
        The ``intensity_error`` of the fit.
    """
    passed: list[np.ndarray | None] = []

    def capture(*arguments: Any, **options: Any) -> WavelengthZeroPointRecord:
        """Record the errors passed to the zero-point fit, then run it.

        Parameters
        ----------
        *arguments, **options : `Any`
            The arguments of `measure_wavelength_zero_point`.

        Returns
        -------
        record : `WavelengthZeroPointRecord`
            The fit's result.
        """
        passed.append(options.get("intensity_error"))
        return measure_wavelength_zero_point(*arguments, **options)

    monkeypatch.setattr(recompute_module, "measure_wavelength_zero_point", capture)
    recompute_star(star, None, MINIMUM_WAVELENGTH_ANGSTROM, MAXIMUM_WAVELENGTH_ANGSTROM)
    return passed[0]


def test_recompute_uses_the_stored_extraction_errors_over_the_whole_spectrum(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With ``RAW_FLUX_ERR`` the zero-point fit matches the pipeline fully.

    Outside the response's range the stored errors are NaN, but the stored
    extraction errors are not, so the weights and the offset are exactly the
    pipeline's over the whole spectrum.
    """
    star, brightness, extraction_errors = _star_outside_the_response(with_extraction_errors=True)
    read_wavelengths = _wavelengths_of(star)

    passed = _captured_zero_point_errors(monkeypatch, star)

    assert passed is not None
    np.testing.assert_allclose(passed, extraction_errors, rtol=1e-12)
    blur_angstrom, _ = resolve_resolution_element_angstrom(read_wavelengths, None)
    pipeline_record = measure_wavelength_zero_point(
        read_wavelengths, brightness, blur_angstrom, None, None, intensity_error=extraction_errors
    )
    record = star.spectra[0].calibration.wavelength_zero_point
    assert record is not None and pipeline_record.offset_angstrom is not None
    assert record.offset_angstrom == pytest.approx(pipeline_record.offset_angstrom, abs=1e-9)
    # The private array is kept, so a second recompute is exact too.
    stored = star.spectra[0].data.meta[EXTRA_ARRAYS_KEY]["RAW_FLUX_ERR"]
    np.testing.assert_allclose(stored, extraction_errors)


def test_recompute_without_stored_extraction_errors_leaves_out_the_samples_outside_the_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An older spectrum's errors come back only inside the response."""
    star, _, extraction_errors = _star_outside_the_response(with_extraction_errors=False)
    read_wavelengths = _wavelengths_of(star)
    inside = (read_wavelengths >= RESPONSE_RANGE_ANGSTROM[0]) & (
        read_wavelengths <= RESPONSE_RANGE_ANGSTROM[1]
    )

    passed = _captured_zero_point_errors(monkeypatch, star)

    assert passed is not None
    np.testing.assert_allclose(passed[inside], extraction_errors[inside], rtol=1e-9)
    assert np.isnan(passed[~inside]).all()


def test_the_extraction_errors_are_written_and_read_back(
    tmp_path: Path, make_light_curve: Callable[..., Any]
) -> None:
    """``RAW_FLUX_ERR`` goes into the spectrum's FITS file and comes back."""
    catalog = make_catalog(tmp_path, ["M 27"])
    star_with_errors, _, extraction_errors = _star_outside_the_response(with_extraction_errors=True)
    star = measured_star(
        make_light_curve,
        "S2",
        299.9,
        22.7,
        target_ids=("M 27",),
        points=0,
        spectra=[star_with_errors.spectra[0]],
    )
    save_stars(catalog, [star])

    reread = catalog._catalog_access.get_by_ids("stellar_catalog", ["S2"])[0]

    stored = reread.spectra[0].data.meta[EXTRA_ARRAYS_KEY]["RAW_FLUX_ERR"]
    np.testing.assert_allclose(stored, extraction_errors)


def test_recompute_uses_the_librarys_correction_and_line_limits(
    tmp_path: Path, make_light_curve: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A recomputed spectrum gets the response and limits a run would use."""
    catalog = make_catalog(tmp_path, ["M 27"])
    spectrum = _stored_star(TARGET_AIRMASS).spectra[0]
    star = measured_star(
        make_light_curve, "S1", 299.9, 22.7, target_ids=("M 27",), points=0, spectra=[spectrum]
    )
    save_stars(catalog, [star])
    access = catalog._catalog_access
    # The library's own target records, with the stack the spectrum came from.
    library = SimpleNamespace(
        config=access.config, _catalog_access=access, targets=Astrometrics(access.config).targets
    )
    monkeypatch.setattr(recompute_module, "Astrometrics", lambda: library)
    camera = CAMERA_NAME
    monkeypatch.setattr(access.config, "get_primary_camera_name", lambda: camera)
    # The library's own correction and line limits for the setup.
    store = store_for_catalog_access(access)
    setup = EquipmentSetup(camera, "Star Analyzer 200", None)
    setup_key = setup_key_for(setup)
    grid = np.arange(4200.0, 8004.0, 4.0)
    version = store.save_attempt(
        setup_key,
        status=ACCEPTED,
        fingerprint=setup_fingerprint(
            setup, load_instrument_response(camera), load_line_spread_profile(camera)
        ),
        typed_spectrum_count=60,
        shape=ShapeFit(grid, np.zeros(grid.size), tuple(f"s{n}" for n in range(30)), 2),
        code_version="test",
        detail={},
    )
    limits_version = store.save_detection_limits(
        setup_key, ACCEPTED, {"detected_significance": 2.0, "possible_significance": 1.5}
    )

    assert recompute_module.run_recompute(["--apply"]) == 0

    record = access.get_by_ids("stellar_catalog", ["S1"])[0].spectra[0].calibration.instrument_response
    assert (record.version, record.detection_limits_version) == (version, limits_version)
