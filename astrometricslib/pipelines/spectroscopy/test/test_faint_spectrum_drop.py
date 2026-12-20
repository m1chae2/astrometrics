"""Purpose: Unit tests for dropping spectra below the feature-analysis limit.

Description: A spectrum below `MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE` is
dropped after extraction, before any analysis, classification or catalog
download, and it is counted. The stack's target star is kept even when it is
faint. These tests pin the drop, the count, the exemptions and the one Gaia
reddening download, using made-up spectra.
"""

from typing import Any

import numpy as np
import pytest

from astrometricslib.pipelines.spectroscopy import pipeline as pipeline_module
from astrometricslib.pipelines.spectroscopy.pipeline import SpectroscopyPipeline, _CorrectedSpectrum
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_placement import SpectralPlacement
from astrometricslib.pipelines.spectroscopy.processing.spectrum_signal import (
    MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE,
    estimate_spectrum_signal_to_noise,
)
from astrometricslib.pipelines.spectroscopy.test.test_star_selection import IMAGE, _build_pipeline, _star

WAVELENGTHS = np.arange(4000.0, 9000.0, 11.0)
# The same trail width for every star, so the resolution element is the same.
TRAIL_WIDTH_PX = [10.0] * len(WAVELENGTHS)


def _brightness(noise_fraction: float) -> np.ndarray:
    """Make a flat spectrum with noise of a given share of its level.

    Parameters
    ----------
    noise_fraction : `float`
        The noise of each sample as a fraction of the level. Near 3 the
        signal-to-noise is far below the limit; near 0.02 it is far above.

    Returns
    -------
    brightness : `numpy.ndarray`
        A level of 1000 plus noise.
    """
    return 1000.0 + np.random.default_rng(3).normal(0.0, 1000.0 * noise_fraction, WAVELENGTHS.size)


def _result(noise_fraction: float) -> dict[str, Any]:
    """Build the extraction result of a star with a given spectrum.

    Returns
    -------
    result : `dict`
        The keys `_is_below_feature_limit` and the drop loop read.
    """
    return {
        "intensities": _brightness(noise_fraction).tolist(),
        "trail_width_px": TRAIL_WIDTH_PX,
        "zero_order_saturated_pixel_fraction": 0.0,
    }


def _use_uncorrected_spectra(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the correction step hand back the spectrum as extracted."""

    def fake_correction(self: SpectroscopyPipeline, result: dict, image: Any) -> _CorrectedSpectrum:
        """Give the extracted brightness with the unshifted wavelengths.

        Returns
        -------
        corrected : `_CorrectedSpectrum`
            The spectrum with no correction applied.
        """
        return _CorrectedSpectrum(None, 0.0, None, None, WAVELENGTHS, None)

    monkeypatch.setattr(SpectroscopyPipeline, "_correct_wavelengths_and_efficiency", fake_correction)


def test_a_spectrum_below_the_limit_is_dropped_and_one_above_it_is_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The cut is the existing feature limit, 7."""
    _use_uncorrected_spectra(monkeypatch)
    pipeline = _build_pipeline()
    limit = MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE.default
    faint = np.asarray(_result(3.0)["intensities"])
    strong = np.asarray(_result(0.02)["intensities"])
    assert estimate_spectrum_signal_to_noise(WAVELENGTHS, faint, 80.0) < limit
    assert estimate_spectrum_signal_to_noise(WAVELENGTHS, strong, 80.0) > limit
    assert pipeline._is_below_feature_limit(_star("GAIA_A", 1, 1), _result(3.0), IMAGE) is True
    assert pipeline._is_below_feature_limit(_star("GAIA_B", 1, 1), _result(0.02), IMAGE) is False


def test_a_spectrum_good_over_4200_to_8000_but_noisy_beyond_8000_is_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The cut reads 4200 to 8000 A, so a noisy red end does not sink it."""
    # A long red end (the real one is 8000 to 10000 A, where every star reads
    # about 1) makes the whole-range number read low enough to be dropped.
    wavelengths = np.arange(4200.0, 11100.0, 11.0)
    noise = np.random.default_rng(5).normal(0.0, 1.0, wavelengths.size)
    brightness = np.where(wavelengths > 8000.0, 3000.0 * noise, 1000.0 + 200.0 * noise)

    def fake_correction(self: SpectroscopyPipeline, result: dict, image: Any) -> _CorrectedSpectrum:
        """Give the extracted brightness with the unshifted wavelengths.

        Returns
        -------
        corrected : `_CorrectedSpectrum`
            The spectrum with no correction applied.
        """
        return _CorrectedSpectrum(None, 0.0, None, None, wavelengths, None)

    monkeypatch.setattr(SpectroscopyPipeline, "_correct_wavelengths_and_efficiency", fake_correction)
    pipeline = _build_pipeline()
    result = {
        "intensities": brightness.tolist(),
        "trail_width_px": [10.0] * wavelengths.size,
        "zero_order_saturated_pixel_fraction": 0.0,
    }
    in_range = wavelengths <= 8000.0
    limit = MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE.default
    assert estimate_spectrum_signal_to_noise(wavelengths, brightness, 80.0) < limit
    assert estimate_spectrum_signal_to_noise(wavelengths[in_range], brightness[in_range], 80.0) > limit
    assert pipeline._is_below_feature_limit(_star("GAIA_A", 1, 1), result, IMAGE) is False


@pytest.mark.parametrize("exemption", ["target", "central", "extended", "follow"])
def test_the_target_star_and_other_exempt_stars_are_never_dropped(
    monkeypatch: pytest.MonkeyPatch, exemption: str
) -> None:
    """A faint target, central star, extended target or followed star stays."""
    _use_uncorrected_spectra(monkeypatch)
    pipeline = _build_pipeline()
    star = _star("GAIA_A", 1, 1)
    if exemption == "target":
        pipeline.target_star_ids = frozenset({"GAIA_A"})
    elif exemption == "central":
        star.position_source = "central"
    elif exemption == "extended":
        pipeline._extended_radii = {"GAIA_A": 30}
    else:
        pipeline.drops_faint_spectra = False

    assert pipeline._is_below_feature_limit(star, _result(3.0), IMAGE) is False


def test_dropped_spectra_are_counted_not_stored_and_not_analyzed(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Only the strong star and the faint target are analyzed and returned."""
    _use_uncorrected_spectra(monkeypatch)
    pipeline = _build_pipeline()
    pipeline.config.subtract_neighbor_wings = False
    pipeline.target_star_ids = frozenset({"TARGET"})
    results_by_position = {
        (100.0, 100.0): _result(0.02),
        (200.0, 100.0): _result(3.0),
        (300.0, 100.0): _result(3.0),
        (400.0, 100.0): _result(3.0),
    }
    applied: list[str] = []
    reddening_requests: list[list[str]] = []

    def fake_single_star(self: SpectroscopyPipeline, image: Any, pos: Any, **keywords: Any) -> dict:
        """Give each star the made-up spectrum for its position.

        Returns
        -------
        result : `dict`
            The extraction result.
        """
        return {**results_by_position[float(pos[0]), float(pos[1])], "target_pos": pos}

    def fake_apply(self: SpectroscopyPipeline, placement: Any, result: Any, image: Any) -> None:
        """Record which stars were analyzed."""
        applied.append(placement.star_id)

    def fake_prefetch(stars: Any, driver: Any) -> None:
        """Record which stars the one Gaia reddening query covers."""
        reddening_requests.append([star.id for star in stars])

    monkeypatch.setattr(SpectroscopyPipeline, "_process_single_star", fake_single_star)
    monkeypatch.setattr(SpectroscopyPipeline, "_build_spectrum_record", fake_apply)
    monkeypatch.setattr(pipeline_module, "prefetch_star_reddening", fake_prefetch)
    stars = [
        _star("STRONG", 100, 100),
        _star("FAINT_ONE", 200, 100),
        _star("FAINT_TWO", 300, 100),
        _star("TARGET", 400, 100),
    ]

    with caplog.at_level("INFO"):
        results = pipeline.process_image(IMAGE, target_stars=stars, auto_detect_angle=False)

    assert [result["star_source"].star_id for result in results] == ["STRONG", "TARGET"]
    assert applied == ["STRONG", "TARGET"]
    assert pipeline.last_run_below_feature_limit_count == 2
    assert reddening_requests == [["STRONG", "TARGET"]]
    assert all(isinstance(result["star_source"], SpectralPlacement) for result in results)
    lines = [record.getMessage() for record in caplog.records if "were not kept" in record.getMessage()]
    assert len(lines) == 1
    assert lines[0].startswith(
        "Extracted 4 spectra; 2 were not kept because their signal-to-noise per resolution "
    )
    assert "over 4,200\u20138,000 \u00c5 is below 7: " in lines[0]
    assert "FAINT_ONE (" in lines[0] and "FAINT_TWO (" in lines[0]
    assert "STRONG" not in lines[0] and "TARGET" not in lines[0]


def test_no_line_is_logged_when_no_spectrum_is_dropped(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A run that drops nothing leaves no line about dropped spectra."""
    _use_uncorrected_spectra(monkeypatch)
    pipeline = _build_pipeline()
    pipeline.config.subtract_neighbor_wings = False
    monkeypatch.setattr(
        SpectroscopyPipeline,
        "_process_single_star",
        lambda self, image, pos, **keywords: {**_result(0.02), "target_pos": pos},
    )
    monkeypatch.setattr(
        SpectroscopyPipeline, "_build_spectrum_record", lambda self, placement, result, image: None
    )
    monkeypatch.setattr(pipeline_module, "prefetch_star_reddening", lambda stars, driver: None)
    with caplog.at_level("INFO"):
        pipeline.process_image(IMAGE, target_stars=[_star("STRONG", 100, 100)], auto_detect_angle=False)
    assert not [record for record in caplog.records if "were not kept" in record.getMessage()]
