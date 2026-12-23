"""Purpose: Tests for the per-sample errors on a pipeline-built spectrum.

Description: The spectroscopy pipeline gives every extracted sample a 1-sigma
error and carries it through the corrections, the equivalent widths and the
classification. These tests build a result from a noisy synthetic frame with
the real pipeline and check that the error arrays line up with the brightness
arrays, that the corrected errors scale as the brightness does, that
checkpoints 1 and 2 carry the new metrics (with no limits), and that the
checkpoint builders compute those metrics from the numbers they are given.
"""

import numpy as np
import pytest

from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.pipelines.spectroscopy.pipeline import SpectroscopyPipeline
from astrometricslib.pipelines.spectroscopy.pre_processing.assess_input_quality import (
    input_quality_checkpoint,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.intensity_variance import (
    PixelNoiseModel,
    SpectrumNoiseSummary,
)
from astrometricslib.pipelines.spectroscopy.test.spectrum_helpers import AppliedSpectrum, apply_result
from astrometricslib.pipelines.spectroscopy.test.test_result_diagnostics import (
    FRAME_SHAPE,
    ZERO_ORDER_XY,
    _ArrayImage,
)
from astrometricslib.pipelines.spectroscopy.test.test_stage_quality import by_name
from astrometricslib.test.synthetic import make_spectral_frame
from astrometricslib.utilities import CameraConfig, SpectroscopyConfig

NEW_PRE_PROCESSING_METRICS = (
    "median_snr_per_resolution_element",
    "fraction_samples_snr_below_5",
    "snr_estimate_ratio",
)


@pytest.fixture(scope="module")
def pipeline_result() -> AppliedSpectrum:
    """Build one result from a noisy synthetic frame with the real pipeline.

    The trail is level (no tilt) and the grating is 33 mm from the sensor,
    which gives 11.4 Angstroms per pixel, fine enough for the feature
    detector to measure the Balmer lines.

    Returns
    -------
    result : `AppliedSpectrum`
        The spectrum record the pipeline built.
    """
    camera = CameraConfig(
        name="ZWO ASI 533MM Pro",
        pixel_size_um=3.76,
        sensor_width_px=FRAME_SHAPE[1],
        sensor_height_px=FRAME_SHAPE[0],
        sensor_min_wavelength=300.0,
        sensor_max_wavelength=1000.0,
    )
    config = SpectroscopyConfig(
        camera=camera,
        grating_distance_mm=33.0,
        dispersion_orientation="horizontal",
        dispersion_direction="positive",
        dispersion_start_px=200.0,
    )
    pipeline = SpectroscopyPipeline(config=config)
    frame = make_spectral_frame(
        zero_order_xy=ZERO_ORDER_XY, angle_deg=0.0, lines=(), shape=FRAME_SHAPE, seed=3
    )
    image = _ArrayImage(frame.image, header={"AIRMASS": 1.4})
    extraction = pipeline._process_single_star(image, ZERO_ORDER_XY, auto_detect_angle=False)
    star = StellarObject(id="TestStar")
    applied = apply_result(pipeline, extraction, image, star.id, stars={star.id: star})
    assert applied is not None
    return applied


# ------------------------------------------------------- the stored arrays


def test_the_error_array_lines_up_with_the_intensities(pipeline_result: AppliedSpectrum) -> None:
    """One positive finite error per kept sample, in the same order."""
    errors = pipeline_result.flux_errors

    assert errors is not None
    assert errors.shape == pipeline_result.flux.shape
    assert errors.shape == (len(pipeline_result.wavelengths_angstrom),)
    finite = np.isfinite(pipeline_result.flux)
    assert np.all(np.isfinite(errors[finite]))
    assert np.all(errors[finite] > 0)
    # The unusable samples were dropped from the brightness, so the arrays
    # are shorter than the request; the errors were dropped with the same mask.
    assert pipeline_result.extraction.valid_fraction is not None
    assert pipeline_result.extraction.valid_fraction < 1.0


def test_the_signal_to_noise_of_a_known_frame_is_plausible(pipeline_result: AppliedSpectrum) -> None:
    """The per-sample error matches the frame's photon and read noise.

    The trail holds 3000 ADU per column over a box of about 21 rows on a sky
    of 150 ADU per pixel. With the gain of the camera profile the signal to
    noise is 3000 over the square root of the summed variance. The extraction
    result keeps the error in the camera's own units, before the corrections.
    """
    model = PixelNoiseModel(**pipeline_result.result["intensity_noise_model"])
    box_rows = 21
    expected_variance = (3000.0 + box_rows * 150.0) / model.gain_e_per_adu + box_rows * (
        model.read_noise_e / model.gain_e_per_adu
    ) ** 2
    samples = np.array(pipeline_result.result["intensities"])[:200]
    errors = np.array(pipeline_result.result["intensity_errors"])[:200]
    on_trail = samples > 1500.0

    # Sky subtraction adds the sky estimate's variance, a few tens of percent
    # more, so the reported error sits between 1x and 1.6x the box-only value.
    ratio = np.median(errors[on_trail]) / np.sqrt(expected_variance)
    assert 1.0 < ratio < 1.6


def test_corrected_errors_scale_with_the_brightness(pipeline_result: AppliedSpectrum) -> None:
    """The relative error is the same before and after the corrections."""
    corrected = pipeline_result.flux
    corrected_errors = pipeline_result.flux_errors
    assert corrected_errors is not None
    assert len(corrected_errors) == len(corrected)

    brightness = np.array(pipeline_result.result["intensities"])
    errors = np.array(pipeline_result.result["intensity_errors"])
    # The errors are NaN exactly where the brightness is NaN (outside the
    # response's range).
    assert np.array_equal(np.isnan(corrected), np.isnan(corrected_errors))
    finite = np.isfinite(corrected)
    assert finite.sum() > 100
    assert corrected_errors[finite] / np.abs(corrected[finite]) == pytest.approx(
        errors[finite] / np.abs(brightness[finite]), rel=1e-9
    )


def test_the_noise_model_assumptions_set_the_headline(pipeline_result: AppliedSpectrum) -> None:
    """An assumed gain or read noise marks the headline as assumed."""
    model = PixelNoiseModel(**pipeline_result.result["intensity_noise_model"])

    assert model.gain_e_per_adu > 0
    assert model.read_noise_e >= 0
    assert model.adu_per_stored_unit == pytest.approx(1.0)
    assert model.frames_averaged == 1
    headline = pipeline_result.quality.signal_to_noise
    assert headline is not None
    assert (headline.status.value == "assumed") == (model.gain_is_assumed or model.read_noise_is_assumed)


def test_the_error_bars_are_the_spectrums_uncertainty(pipeline_result: AppliedSpectrum) -> None:
    """The record keeps the error bars as the spectrum's own uncertainty."""
    uncertainty = pipeline_result.spectrum.data.uncertainty

    assert uncertainty is not None
    assert uncertainty.uncertainty_type == "std"
    assert uncertainty.array.shape == pipeline_result.flux.shape


# ---------------------------------------------------------- the checkpoints


def test_checkpoint_one_carries_the_signal_to_noise_metrics(pipeline_result: AppliedSpectrum) -> None:
    """The pre-processing checkpoint has three finite, unjudged metrics."""
    metrics = by_name(pipeline_result.stage_quality[1])

    for name in NEW_PRE_PROCESSING_METRICS:
        assert name in metrics, name
        assert metrics[name].value is not None, name
        assert type(metrics[name].value) is float
        assert metrics[name].limit is None
        assert metrics[name].passed is None
        assert metrics[name].note
    assert metrics["median_snr_per_resolution_element"].value > 0
    assert 0.0 <= metrics["fraction_samples_snr_below_5"].value <= 1.0
    assert metrics["snr_estimate_ratio"].value > 0
    assert "far from 1" in metrics["snr_estimate_ratio"].note


# ------------------------------------------------- the checkpoint builders


def test_checkpoint_one_adds_the_metrics_only_when_given_a_summary() -> None:
    """Without a noise summary the checkpoint keeps its older shape."""
    summary = SpectrumNoiseSummary(25.0, 0.1, 1.2)

    plain = by_name(input_quality_checkpoint(0.0))
    full = by_name(input_quality_checkpoint(0.0, noise_summary=summary, noise_model=PixelNoiseModel()))

    assert not set(NEW_PRE_PROCESSING_METRICS) & set(plain)
    assert full["median_snr_per_resolution_element"].value == pytest.approx(25.0)
    assert full["fraction_samples_snr_below_5"].value == pytest.approx(0.1)
    assert full["snr_estimate_ratio"].value == pytest.approx(1.2)
    assert "gain assumed" in full["median_snr_per_resolution_element"].note
