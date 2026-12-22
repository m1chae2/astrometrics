"""Purpose: Tests for what the spectroscopy pipeline takes from its stack.

Description: A run marks each spectrum with the stack it came from (the
library keeps one spectrum per star and stack), finds the stack's airmass
from its frames and their stacking weights, and carries the sky-band levels
beside each trail, trimmed like the spectrum, for the nebula-light test. The
tests use made-up frames and a stubbed extraction and never touch a library.
"""

from types import SimpleNamespace

import numpy as np
import pytest

from astrometricslib.pipelines.spectroscopy.pipeline import (
    SpectroscopyPipeline,
    SpectrumSource,
    _image_airmass,
)
from astrometricslib.pipelines.spectroscopy.test.spectrum_helpers import apply_result
from astrometricslib.pipelines.spectroscopy.test.test_extinction_correction import _build_pipeline

STACK = SpectrumSource(target_id="Vega", configuration_id="asi533-grating", filter="L", job_id="job-1")


def test_image_airmass_weights_the_frames_by_their_stacking_weights() -> None:
    """Frames at airmass 1.0 and 2.0 with weights 3 and 1 give 1.25."""
    headers = [{"AIRMASS": 1.0}, {"AIRMASS": 2.0}]

    airmass = _image_airmass(SimpleNamespace(header={}), None, headers, [3.0, 1.0])

    assert airmass == pytest.approx(1.25)


def test_image_airmass_counts_frames_equally_without_weights() -> None:
    """With no weights the mean of the frames' airmasses is used."""
    headers = [{"AIRMASS": 1.0}, {"AIRMASS": 2.0}]

    assert _image_airmass(SimpleNamespace(header={}), None, headers) == pytest.approx(1.5)


def test_image_airmass_reads_the_stack_header_when_no_frames_are_given() -> None:
    """The stack header gives the airmass; nothing known gives `None`."""
    assert _image_airmass(SimpleNamespace(header={"AIRMASS": 1.3}), None) == pytest.approx(1.3)
    assert _image_airmass(SimpleNamespace(header={}), None) is None
    assert _image_airmass(SimpleNamespace(), None) is None


def test_the_pipeline_marks_each_spectrum_with_its_stack() -> None:
    """A spectrum carries the stack and job the run was given."""
    pipeline = _build_pipeline()
    pipeline.spectrum_source = STACK
    wavelengths = np.linspace(400.0, 800.0, 200)
    result = {
        "detected_angle": 0.0,
        "wavelengths": wavelengths.tolist(),
        "intensities": np.full(200, 1000.0).tolist(),
        "target_pos": (100.0, 200.0),
        "trail_centerline_px": None,
        "trail_width_px": None,
    }

    spectrum = apply_result(pipeline, result, SimpleNamespace(header={})).spectrum

    assert (spectrum.target_id, spectrum.configuration_id, spectrum.filter, spectrum.job_id) == (
        "Vega",
        "asi533-grating",
        "L",
        "job-1",
    )


def test_the_pipeline_uses_the_stack_frames_for_the_airmass() -> None:
    """The run's frame headers and weights give the airmass."""
    pipeline = _build_pipeline()
    pipeline.stack_frame_headers = [{"AIRMASS": 1.0}, {"AIRMASS": 3.0}]
    pipeline.stack_frame_weights = [1.0, 1.0]
    image = SimpleNamespace(header={"AIRMASS": 1.1})

    assert pipeline._target_airmass(image) == pytest.approx(2.0)


def test_sky_band_levels_are_trimmed_with_the_spectrum(monkeypatch: pytest.MonkeyPatch) -> None:
    """Band levels keep only the samples the spectrum keeps."""
    pipeline = _build_pipeline()
    # Wavelengths in nm. The camera sees 300 to 1000 nm, so the two outer
    # samples are dropped.
    wavelengths = np.array([200.0, 400.0, 500.0, 600.0, 1200.0])
    intensities = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
    band_readings = [(10.0 * i, 0.5, 100.0 + i, 0.5) for i in range(5)]

    def stub_extraction(*_arguments: object) -> tuple:
        """Return the made-up trail and set the extractor's band readings.

        Returns
        -------
        trail : `tuple`
            Wavelengths, intensities, position and trail arrays, as the
            real methods return them.
        """
        pipeline.extractor.last_diagnostics._sky_band_readings = band_readings
        return wavelengths, intensities, (50.0, 60.0), None, None, np.arange(5.0)

    monkeypatch.setattr(pipeline, "_extract_via_dispersion_line", stub_extraction)
    monkeypatch.setattr(pipeline, "_measure_zero_order_saturation", lambda *_arguments: 0.0)
    monkeypatch.setattr(
        pipeline, "_noise_model_for", lambda _image: SimpleNamespace(as_record=dict, sample_correlation=())
    )

    result = pipeline._process_single_star(SimpleNamespace(), (50.0, 60.0), auto_detect_angle=False)

    assert result["wavelengths"] == [400.0, 500.0, 600.0]
    assert result["sky_band_levels"] == {"lower": [10.0, 20.0, 30.0], "upper": [101.0, 102.0, 103.0]}


def test_the_pipeline_class_offers_the_stack_attributes() -> None:
    """A new pipeline starts with no stack named and no frames listed."""
    pipeline: SpectroscopyPipeline = _build_pipeline()

    assert pipeline.spectrum_source is None
    assert len(pipeline.stack_frame_headers) == 0


def test_a_stack_path_names_its_stack_and_a_stranger_names_none() -> None:
    """The source holds the target, configuration, filter and job."""
    from astrometricslib.models.target import StackConfigurationResult, Target
    from astrometricslib.pipelines.spectroscopy.runner import spectrum_source_for_path

    target = Target(
        id="Vega",
        stacks=[
            StackConfigurationResult(
                configuration_key="asi533-grating", filter="L", stacked_image="/library/vega_spec.fits"
            )
        ],
    )

    assert spectrum_source_for_path(target, "/library/vega_spec.fits", "job-1") == STACK
    assert spectrum_source_for_path(target, "/library/other.fits", "job-1") is None
    assert spectrum_source_for_path(target, None, "job-1") is None


def test_analysis_hands_the_bands_to_the_refusal_and_keeps_feature_test_lines(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The analysis hands the bands and the star's width to the refusal."""
    from astrometricslib.pipelines.spectroscopy.processing import spectrum_analysis
    from astrometricslib.pipelines.spectroscopy.processing.emission_line_detector import (
        VERDICT_NEBULA_LIGHT,
    )

    wavelengths = np.arange(4200.0, 9500.0, 11.0)
    generator = np.random.default_rng(5)
    star = 1000.0 + generator.normal(0.0, 2.0, wavelengths.size)
    calls: list[tuple] = []

    def spy(
        lines: list,
        wavelength: np.ndarray,
        lower: np.ndarray,
        upper: np.ndarray,
        half_width: float,
        **keywords: float,
    ) -> list:
        """Mark every line as nebula light and note what the call was given.

        Returns
        -------
        lines : `list`
            Copies of the lines with the nebula-light verdict.
        """
        calls.append((lower, upper, half_width, keywords))
        return [{**line, "verdict": VERDICT_NEBULA_LIGHT} for line in lines]

    monkeypatch.setattr(spectrum_analysis, "refuse_nebula_light_lines", spy)
    lower = np.full(wavelengths.size, 5.0)
    upper = np.full(wavelengths.size, 6.0)

    without_bands = spectrum_analysis.analyze_spectrum(wavelengths, star, None)
    with_bands = spectrum_analysis.analyze_spectrum(
        wavelengths, star, None, lower_band_level=lower, upper_band_level=upper
    )

    assert len(calls) == 1
    assert calls[0][0] is lower
    assert calls[0][1] is upper
    assert calls[0][3]["resolution_element_angstrom"] == with_bands.resolution_element_angstrom
    # A star's lines are the feature test's measurements: flat noise has no
    # bump to refuse, so no line becomes nebula light and the two agree.
    assert {line["source"] for line in with_bands.emission_lines} == {"feature_test"}
    assert VERDICT_NEBULA_LIGHT not in {line["verdict"] for line in with_bands.emission_lines}
    assert with_bands.is_emission_line_source is False
    assert without_bands.emission_lines == with_bands.emission_lines
