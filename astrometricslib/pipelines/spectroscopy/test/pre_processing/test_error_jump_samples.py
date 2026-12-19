"""Purpose: Tests for blanking the samples whose error bar jumps.

Description: A sample whose error is far above the median error of the
samples around it was spoiled (for example a sky strip with another star's dot
in it). These tests check the finder on made-up error bars (a lone spike, a
strong real emission line whose error rises with its light, a smooth run), and
the pipeline step that blanks the samples, records the reason and leaves the
analysis to read the cleaned spectrum.
"""

import numpy as np
import pytest

from astrometricslib.foundation.parameters import resolve
from astrometricslib.pipelines.spectroscopy.pipeline import SpectroscopyPipeline
from astrometricslib.pipelines.spectroscopy.pre_processing.error_jump_samples import (
    ERROR_JUMP_FACTOR,
    find_error_jumps,
    window_length_samples,
)
from astrometricslib.pipelines.spectroscopy.test.pre_processing.test_other_dot_samples import _read_trail
from astrometricslib.pipelines.spectroscopy.test.spectrum_helpers import apply_result


def _clean_run(sample_count: int = 120) -> tuple[np.ndarray, np.ndarray]:
    """Make a smooth spectrum whose error follows the square root of its light.

    Parameters
    ----------
    sample_count : `int`
        The number of samples.

    Returns
    -------
    intensities, errors : `tuple` [`numpy.ndarray`, `numpy.ndarray`]
        A gently curved brightness and its photon-noise error.
    """
    intensities = 1000.0 + 300.0 * np.sin(np.linspace(0.0, 3.0, sample_count))
    return intensities, np.sqrt(intensities)


def test_a_lone_error_spike_is_a_jump_and_nothing_else_is() -> None:
    """One sample at 20 times its neighbors' error is flagged, only it."""
    intensities, errors = _clean_run()
    errors[60] *= 20.0
    intensities[60] = -500.0

    found = find_error_jumps(intensities, errors, 11)

    assert found.nonzero()[0].tolist() == [60]


def test_a_clean_bright_run_has_no_jump() -> None:
    """A smooth spectrum whose error follows its light is left alone."""
    intensities, errors = _clean_run()

    assert not find_error_jumps(intensities, errors, 11).any()


def test_a_strong_emission_line_is_not_a_jump() -> None:
    """A line 16 times the light has about 4 times the error, as it should."""
    intensities, errors = _clean_run()
    intensities[60] *= 16.0
    errors[60] = np.sqrt(intensities[60])

    assert not find_error_jumps(intensities, errors, 11).any()


def test_a_spike_on_an_emission_line_is_still_a_jump() -> None:
    """An error far above what the light explains is flagged on a line."""
    intensities, errors = _clean_run()
    intensities[60] *= 4.0
    errors[60] = 30.0 * np.sqrt(intensities[60])

    assert find_error_jumps(intensities, errors, 11)[60]


def test_blank_samples_are_not_flagged_and_do_not_break_the_median() -> None:
    """NaN samples give no flag and break nothing next to them."""
    intensities, errors = _clean_run()
    intensities[40:50] = np.nan
    errors[40:50] = np.nan

    found = find_error_jumps(intensities, errors, 11)

    assert not found.any()


def test_the_window_covers_a_few_resolution_elements() -> None:
    """Five elements of 30 A at 11.5 A a sample make 15 samples (odd)."""
    assert window_length_samples(11.5, 30.0) == 15
    assert window_length_samples(11.5, 1.0) == 5
    assert window_length_samples(0.0, 30.0) == 5


def _result_with_a_spike(sample: int) -> tuple[SpectroscopyPipeline, object, dict]:
    """Read a synthetic trail and spoil one sample's error and brightness.

    Parameters
    ----------
    sample : `int`
        Which sample to spoil.

    Returns
    -------
    pipeline, image, result : `tuple`
        The pipeline, the picture and the extraction result.
    """
    pipeline, image, result, _ = _read_trail()
    errors = np.asarray(result["intensity_errors"], dtype=float)
    intensities = np.asarray(result["intensities"], dtype=float)
    errors[sample] *= 40.0
    intensities[sample] = -50.0 * intensities[sample]
    result["intensity_errors"] = errors.tolist()
    result["intensities"] = intensities.tolist()
    return pipeline, image, result


def test_the_pipeline_blanks_the_jump_and_records_why() -> None:
    """The sample is NaN in brightness and error, and the record names it."""
    _, _, result = _result_with_a_spike(100)
    before = np.asarray(result["intensities"], dtype=float)

    SpectroscopyPipeline._mask_error_jumps([(object(), True, result)])

    after = np.asarray(result["intensities"], dtype=float)
    assert np.isnan(after[100])
    assert np.isnan(np.asarray(result["intensity_errors"], dtype=float)[100])
    assert np.array_equal(np.delete(after, 100), np.delete(before, 100))
    record = result["masked_samples"][0]
    assert record["reason"] == "error_jump"
    assert record["sample_count"] == 1
    assert record["error_jump_factor"] == pytest.approx(resolve(ERROR_JUMP_FACTOR).value)
    assert len(record["wavelengths_angstrom"]) == 1


def test_a_clean_result_is_not_changed_by_the_jump_check() -> None:
    """With no jump nothing is blanked and nothing is recorded."""
    _, _, result, _ = _read_trail()
    before = list(result["intensities"])

    SpectroscopyPipeline._mask_error_jumps([(object(), True, result)])

    assert result["intensities"] == before
    assert "masked_samples" not in result


def test_the_stored_spectrum_and_its_analysis_read_the_cleaned_samples() -> None:
    """The blanked sample is masked, and the analysis never sees the spike."""
    pipeline, image, spoiled = _result_with_a_spike(100)
    SpectroscopyPipeline._mask_error_jumps([(object(), True, spoiled)])
    _, _, control, _ = _read_trail()
    control_intensities = np.asarray(control["intensities"], dtype=float)
    control_intensities[100] = np.nan
    control["intensities"] = control_intensities.tolist()
    control_errors = np.asarray(control["intensity_errors"], dtype=float)
    control_errors[100] = np.nan
    control["intensity_errors"] = control_errors.tolist()

    spoiled_spectrum = apply_result(pipeline, spoiled, image).spectrum
    control_spectrum = apply_result(pipeline, control, image).spectrum

    mask = np.asarray(spoiled_spectrum.data.mask, dtype=bool)
    assert mask.sum() >= 1
    assert np.isnan(np.asarray(spoiled_spectrum.data.flux.value)[mask]).all()
    assert any(entry["reason"] == "error_jump" for entry in spoiled_spectrum.extraction.masked_samples or [])
    assert np.array_equal(
        np.asarray(spoiled_spectrum.data.flux.value),
        np.asarray(control_spectrum.data.flux.value),
        equal_nan=True,
    )
    assert spoiled_spectrum.features is not None
    assert len(spoiled_spectrum.features) == len(control_spectrum.features)
