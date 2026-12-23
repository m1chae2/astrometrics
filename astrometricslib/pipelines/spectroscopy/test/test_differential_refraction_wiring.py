"""Purpose: Tests for the refraction correction of a pipeline-built spectrum.

Description: Checks the refraction record on a result that the real pipeline
builds from a synthetic spectral frame with a WCS, a time and an observatory
site. The pipeline tests check that the
wavelengths move the right way, that the result stores the record, that a
missing site or a low target leaves the wavelengths alone, that a sky map
given to the run stands in for a frame with none (the frame's own comes
first), and that the
record survives a round trip through its camelCase form.
"""

import numpy as np
import pytest

from astrometricslib.foundation.observatory_site import ObservatorySite
from astrometricslib.models.spectrum_records import DifferentialRefractionRecord
from astrometricslib.models.stellar_spectrum import SpectrumCalibration
from astrometricslib.pipelines.spectroscopy.pre_processing.atmospheric_refraction import (
    MINIMUM_ALTITUDE_DEGREES,
    AtmosphericConditions,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.differential_refraction import (
    REASON_NO_SITE,
    local_dispersion_angstrom_per_px,
    parallactic_angle_deg,
)
from astrometricslib.pipelines.spectroscopy.test.pre_processing.test_differential_refraction import (
    CONDITIONS,
    EXPOSURE_SECONDS,
    EXPOSURE_START,
    MID_EXPOSURE,
    PIXEL_SCALE_ARCSEC,
    SITE,
    _target,
    _wcs_with_x_axis_at,
)
from astrometricslib.pipelines.spectroscopy.test.spectrum_helpers import AppliedSpectrum, apply_result
from astrometricslib.pipelines.spectroscopy.test.test_result_diagnostics import (
    FRAME_SHAPE,
    TARGET_AIRMASS,
    ZERO_ORDER_XY,
    _ArrayImage,
    _build_pipeline,
)
from astrometricslib.test.synthetic import make_spectral_frame

# Cold air at sea level bends light about a third more than the conditions
# of the test site, enough to shift a low target by more than 20 Angstroms.
COLD_DENSE_AIR = AtmosphericConditions(1040.0, -20.0, 0.0, "test")


def _build_pipeline_result(
    hour_angle_hours: float = 3.0,
    angle_from_zenith_degrees: float = 0.0,
    site: ObservatorySite | None = SITE,
    conditions: AtmosphericConditions | None = CONDITIONS,
    with_wcs: bool = True,
    given_sky_map_angle_degrees: float | None = None,
) -> tuple[AppliedSpectrum, np.ndarray]:
    """Extract a synthetic star with a WCS and time, and build its result.

    Parameters
    ----------
    hour_angle_hours : `float`, optional
        The target's hour angle at mid-exposure.
    angle_from_zenith_degrees : `float`, optional
        The dispersion's position angle minus the parallactic angle.
    site : `ObservatorySite` or `None`, optional
        The observatory given to the pipeline.
    conditions : `AtmosphericConditions` or `None`, optional
        The air's conditions given to the pipeline.
    with_wcs : `bool`, optional
        Whether the image carries a WCS.
    given_sky_map_angle_degrees : `float`, optional
        When set, the pipeline is also given a sky map of its own (as the
        runner gives the plate solution), with the dispersion this many
        degrees from the parallactic angle.

    Returns
    -------
    result : `AppliedSpectrum`
        The spectrum record the pipeline built, and the run record.
    raw_wavelengths_angstrom : `numpy.ndarray`
        The wavelength scale before the refraction correction.
    """
    frame = make_spectral_frame(
        zero_order_xy=ZERO_ORDER_XY, angle_deg=2.0, lines=(), shape=FRAME_SHAPE, add_noise=False
    )
    image = _ArrayImage(
        frame.image,
        header={"AIRMASS": TARGET_AIRMASS, "DATE-OBS": EXPOSURE_START, "EXPTIME": EXPOSURE_SECONDS},
    )
    target = _target(hour_angle_hours, 10.0)
    if with_wcs:
        _, zenith_angle = parallactic_angle_deg(target, MID_EXPOSURE, SITE)
        image._wcs = _wcs_with_x_axis_at(target, zenith_angle + angle_from_zenith_degrees)
    pipeline = _build_pipeline()
    pipeline.observatory_site = site
    pipeline.atmospheric_conditions = conditions
    if given_sky_map_angle_degrees is not None:
        _, zenith_angle = parallactic_angle_deg(target, MID_EXPOSURE, SITE)
        pipeline._sky_map = _wcs_with_x_axis_at(target, zenith_angle + given_sky_map_angle_degrees)
    extraction = pipeline._process_single_star(image, ZERO_ORDER_XY, auto_detect_angle=False)
    return apply_result(pipeline, extraction, image), np.array(extraction["wavelengths"]) * 10.0


def test_a_pipeline_built_result_stores_the_size_of_the_refraction() -> None:
    """The record holds the spread along and across the trail."""
    result, _ = _build_pipeline_result()
    record = result.calibration.differential_refraction

    assert record is not None
    # The fixture's grating has 100 lines/mm, about 22 Angstroms per pixel,
    # so the 0.8 pixel spread at this altitude is about 17 Angstroms.
    assert record.along_dispersion_span_angstrom == pytest.approx(16.7, abs=2.0)
    assert record.across_dispersion_span_px == pytest.approx(0.0, abs=0.02)
    assert record.altitude_deg == pytest.approx(40.3, abs=0.1)
    assert record.parallactic_to_dispersion_angle_deg == pytest.approx(0.0, abs=0.01)


def test_the_stored_record_holds_the_geometry_the_conditions_and_the_displacements() -> None:
    """The record names the angles, the air and the shifts at both ends."""
    result, _ = _build_pipeline_result()
    record = result.calibration.differential_refraction

    assert record is not None
    assert record.is_computed is True
    assert record.is_applied is True
    assert record.reason is None
    assert record.mid_exposure_utc is not None
    assert record.mid_exposure_utc.startswith("2025-06-01T04:00:00")
    assert record.altitude_deg == pytest.approx(40.3, abs=0.1)
    assert record.parallactic_angle_deg == pytest.approx(44.9, abs=1.0)
    assert record.pixel_scale_arcsec == pytest.approx(PIXEL_SCALE_ARCSEC, rel=1e-3)
    assert record.effective_wavelength_angstrom is not None
    assert 5000.0 < record.effective_wavelength_angstrom < 7500.0
    assert record.pressure_hpa == pytest.approx(CONDITIONS.pressure_hpa)
    assert record.temperature_c == pytest.approx(CONDITIONS.temperature_c)
    assert record.relative_humidity_pct == pytest.approx(CONDITIONS.relative_humidity_pct)
    assert record.atmosphere_source == CONDITIONS.source
    assert record.along_dispersion_arcsec_at_4200 is not None
    assert record.along_dispersion_arcsec_at_8000 is not None
    assert record.along_dispersion_arcsec_at_4200 > 0.5
    assert record.along_dispersion_arcsec_at_8000 < 0.0
    assert record.across_dispersion_arcsec_at_4200 == pytest.approx(0.0, abs=0.01)
    assert record.across_dispersion_arcsec_at_8000 == pytest.approx(0.0, abs=0.01)
    assert record.along_dispersion_angstrom_at_4200 is not None
    assert record.along_dispersion_angstrom_at_8000 is not None
    expected_blue_angstrom = (
        record.along_dispersion_arcsec_at_4200
        / PIXEL_SCALE_ARCSEC
        * float(local_dispersion_angstrom_per_px(np.array([4200.0]), 16.5, 100.0, 3.76)[0])
    )
    assert record.along_dispersion_angstrom_at_4200 == pytest.approx(expected_blue_angstrom, rel=0.02)


def test_the_pipeline_moves_the_blue_end_down_and_the_red_end_up() -> None:
    """Blue light lands too far toward the red, so its wavelength drops."""
    result, raw = _build_pipeline_result()
    corrected = np.array(result.wavelengths_angstrom)

    change = corrected - raw

    assert corrected.shape == raw.shape
    assert change[0] < -2.0
    assert change[-1] > 0.0
    assert np.abs(change).max() < 15.0
    assert np.all(np.diff(corrected) > 0.0)


def test_dispersion_across_the_vertical_changes_no_wavelength_but_widens_the_trail() -> None:
    """At 90 degrees the correction is zero along and the trail widens."""
    result, raw = _build_pipeline_result(angle_from_zenith_degrees=90.0)
    record = result.calibration.differential_refraction

    assert record is not None
    np.testing.assert_allclose(np.array(result.wavelengths_angstrom), raw, atol=0.05)
    assert record.along_dispersion_span_angstrom == pytest.approx(0.0, abs=0.05)
    assert record.across_dispersion_span_px == pytest.approx(0.8, abs=0.15)
    assert abs(record.parallactic_to_dispersion_angle_deg) == pytest.approx(90.0, abs=0.05)


def test_a_low_cold_target_has_a_large_shift_that_is_corrected() -> None:
    """At 23 degrees in cold dense air the spread is over 20 Angstroms."""
    result, raw = _build_pipeline_result(hour_angle_hours=4.6, conditions=COLD_DENSE_AIR)

    assert result.calibration.differential_refraction is not None
    assert result.calibration.differential_refraction.along_dispersion_span_angstrom > 20.0
    assert result.calibration.differential_refraction.is_applied is True
    assert np.abs(np.array(result.wavelengths_angstrom) - raw).max() > 5.0


def test_a_target_below_twenty_degrees_is_refused() -> None:
    """At 14 degrees the wavelengths stay as they were read."""
    result, raw = _build_pipeline_result(hour_angle_hours=5.5)

    np.testing.assert_array_equal(np.array(result.wavelengths_angstrom), raw)
    assert result.calibration.differential_refraction is not None
    assert result.calibration.differential_refraction.altitude_deg < MINIMUM_ALTITUDE_DEGREES.default
    assert result.calibration.differential_refraction.is_computed is False
    assert result.calibration.differential_refraction.is_applied is False


def test_without_a_site_the_pipeline_skips_the_correction() -> None:
    """With no site there are no refraction numbers and no shift."""
    result, raw = _build_pipeline_result(site=None)

    np.testing.assert_array_equal(np.array(result.wavelengths_angstrom), raw)
    assert result.calibration.differential_refraction is not None
    assert result.calibration.differential_refraction.along_dispersion_span_angstrom is None
    assert result.calibration.differential_refraction.is_computed is False
    assert result.calibration.differential_refraction.reason == REASON_NO_SITE
    assert result.calibration.differential_refraction.is_applied is False


def test_without_a_wcs_the_pipeline_skips_the_correction() -> None:
    """No WCS means no sky direction, so nothing is computed."""
    result, raw = _build_pipeline_result(with_wcs=False)

    np.testing.assert_array_equal(np.array(result.wavelengths_angstrom), raw)
    assert result.calibration.differential_refraction is not None
    assert result.calibration.differential_refraction.is_computed is False


def test_a_given_sky_map_stands_in_when_the_frame_has_none() -> None:
    """The plate solution given to the run stands in for a missing WCS."""
    with_header_wcs, raw = _build_pipeline_result()
    with_given_map, _ = _build_pipeline_result(with_wcs=False, given_sky_map_angle_degrees=0.0)

    record = with_given_map.calibration.differential_refraction
    assert record is not None
    assert record.is_computed is True
    assert record.is_applied is True
    np.testing.assert_allclose(
        np.array(with_given_map.wavelengths_angstrom), np.array(with_header_wcs.wavelengths_angstrom)
    )
    assert not np.allclose(np.array(with_given_map.wavelengths_angstrom), raw)


def test_the_frames_own_sky_map_comes_before_a_given_one() -> None:
    """A frame with its own WCS ignores the sky map given to the run."""
    header_only, _ = _build_pipeline_result()
    both, _ = _build_pipeline_result(given_sky_map_angle_degrees=90.0)

    assert both.calibration.differential_refraction is not None
    assert both.calibration.differential_refraction.parallactic_to_dispersion_angle_deg == pytest.approx(
        header_only.calibration.differential_refraction.parallactic_to_dispersion_angle_deg
    )


def test_without_given_conditions_the_pipeline_uses_the_standard_atmosphere() -> None:
    """The record says the conditions came from the standard atmosphere."""
    result, _ = _build_pipeline_result(conditions=None)

    assert result.calibration.differential_refraction is not None
    assert (
        result.calibration.differential_refraction.atmosphere_source
        == "standard atmosphere scaled to the site elevation"
    )


def test_the_pipeline_defaults_to_no_site_when_given_a_config() -> None:
    """With an explicit config the pipeline has no site until given one."""
    pipeline = _build_pipeline()

    assert pipeline.observatory_site is None
    assert pipeline.atmospheric_conditions is None


def test_the_calibration_record_round_trips_through_its_dumped_form() -> None:
    """The calibration group dumps to plain values and loads back unchanged."""
    result, _ = _build_pipeline_result()

    dumped = result.calibration.model_dump(mode="json")
    loaded = SpectrumCalibration.model_validate(dumped)

    assert "along_dispersion_arcsec_at_4200" in dumped["differential_refraction"]
    assert loaded.differential_refraction == result.calibration.differential_refraction
    assert isinstance(loaded.differential_refraction, DifferentialRefractionRecord)
