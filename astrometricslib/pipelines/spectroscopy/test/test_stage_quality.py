"""Purpose: Tests for the four spectroscopy quality checkpoints.

Description: A spectrum passes four checkpoints: the raw frame, the calibrated
spectrum, the processing result and the final result. These tests check that
the `metric` helper sets ``passed`` from the limit and the direction, that
each stage's builder reports the numbers it should, that a result built by the
real pipeline from a synthetic frame carries all four in stage order.
"""

import math
from typing import Any

import numpy as np
import pytest

from astrometricslib.models.quality.spectroscopy_quality import (
    StageQualityCheckpoint,
    StageQualityMetric,
    metric,
)
from astrometricslib.models.stellar_source import AMBIGUOUS_RMS_GAP, poor_fit_limit
from astrometricslib.pipelines.shared.quality.saturation import DEFAULT_SATURATION_FLAG_THRESHOLD
from astrometricslib.pipelines.spectroscopy.post_processing.assess_output_quality import (
    output_quality_checkpoint,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.assess_input_quality import (
    input_quality_checkpoint,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.assess_raw_frame_quality import (
    assess_raw_frame_quality,
)
from astrometricslib.pipelines.spectroscopy.processing.assess_processing_quality import (
    assess_processing_quality,
)
from astrometricslib.pipelines.spectroscopy.test.spectrum_helpers import AppliedSpectrum
from astrometricslib.pipelines.spectroscopy.test.test_result_diagnostics import _build_result


def by_name(checkpoint: StageQualityCheckpoint) -> dict[str, StageQualityMetric]:
    """Index a checkpoint's metrics by name.

    Parameters
    ----------
    checkpoint : `StageQualityCheckpoint`
        The checkpoint to index.

    Returns
    -------
    metrics : `dict` [`str`, `StageQualityMetric`]
        The metrics keyed by name.
    """
    return {entry.name: entry for entry in checkpoint.metrics}


def good_classification(**overrides: object) -> dict[str, object]:
    """Build a classification result with a clear, close match.

    Parameters
    ----------
    **overrides : `object`
        Entries to replace.

    Returns
    -------
    classification : `dict`
        A result shaped like `classify_spectral_type`'s.
    """
    result: dict[str, object] = {
        "spectral_type": "G2V",
        "classification_rms": 0.05,
        "rms_gap_to_second_best": 0.05,
        "rms_gap_to_next_class": 0.08,
        "noise_rms": 0.01,
        "ranked_types": [{"spectral_type": "G2V", "rms": 0.05}, {"spectral_type": "G5V", "rms": 0.10}],
    }
    result.update(overrides)
    return result


def processing_checkpoint(**overrides: Any) -> StageQualityCheckpoint:
    """Build a processing checkpoint, with good defaults for every input.

    Parameters
    ----------
    **overrides : `Any`
        Inputs of `assess_processing_quality` to replace.

    Returns
    -------
    checkpoint : `StageQualityCheckpoint`
        The processing checkpoint.
    """
    inputs: dict[str, Any] = {
        "classification": good_classification(),
        "synthetic_b_minus_v": 0.6,
    }
    inputs.update(overrides)
    return assess_processing_quality(**inputs)


# ---------------------------------------------------- the metric helper


@pytest.mark.parametrize(
    ("value", "limit", "higher_is_better", "expected"),
    [
        (2.0, 1.5, True, True),
        (1.0, 1.5, True, False),
        (1.5, 1.5, True, True),
        (1.0, 1.5, False, True),
        (2.0, 1.5, False, False),
        (1.5, 1.5, False, True),
    ],
)
def test_metric_passed_follows_the_limit_and_the_direction(
    value: float, limit: float, higher_is_better: bool, expected: bool
) -> None:
    """A value on the good side of the limit passes, as does one at it."""
    result = metric("m", value, "unit", limit=limit, higher_is_better=higher_is_better)

    assert result.passed is expected


def test_metric_has_no_verdict_without_a_limit_or_a_value() -> None:
    """No limit or no value leaves ``passed`` as `None`."""
    assert metric("m", 1.0, "unit").passed is None
    assert metric("m", None, "unit", limit=1.0).passed is None


def test_metric_equal_to_the_limit_can_be_made_to_fail() -> None:
    """``limit_is_a_pass=False`` makes a value at the limit fail."""
    assert metric("m", 1.0, "unit", limit=1.0, higher_is_better=False).passed is True
    assert metric("m", 1.0, "unit", limit=1.0, higher_is_better=False, limit_is_a_pass=False).passed is False


def test_metric_casts_numpy_values_and_drops_non_finite_ones() -> None:
    """NumPy numbers become plain `float`; NaN and infinity become `None`."""
    result = metric("m", np.float32(0.5), "unit", limit=np.float64(1.0), higher_is_better=False)
    assert type(result.value) is float
    assert type(result.limit) is float
    assert result.passed is True
    assert metric("m", math.nan, "unit", limit=1.0).value is None
    assert metric("m", math.inf, "unit", limit=1.0).passed is None


def test_a_checkpoint_reports_a_failed_metric_only_for_a_false_verdict() -> None:
    """``has_failed_metric`` ignores metrics with no verdict."""
    quiet = StageQualityCheckpoint(
        stage="processing", metrics=[metric("a", 1.0, "u"), metric("b", None, "u", 1.0)]
    )
    loud = StageQualityCheckpoint(
        stage="processing", metrics=[metric("a", 5.0, "u", 1.0, higher_is_better=False)]
    )

    assert quiet.has_failed_metric is False
    assert loud.has_failed_metric is True


# ------------------------------------------------ checkpoint 0: raw frame


def test_raw_frame_checkpoint_reuses_the_extraction_numbers() -> None:
    """The metrics hold the extraction's values and saturation is judged."""
    checkpoint = assess_raw_frame_quality(
        zero_order_saturated_pixel_fraction=0.0,
        extraction_diagnostics={"contaminated_sky_fraction": 0.25, "dominant_sky_mode": "both_bands"},
    )
    metrics = by_name(checkpoint)

    assert checkpoint.stage == "raw_frame"
    assert metrics["zero_order_saturated_fraction"].value == pytest.approx(0.0)
    assert metrics["zero_order_saturated_fraction"].passed is True
    assert metrics["contaminated_sky_fraction"].value == pytest.approx(0.25)
    assert "both_bands" in metrics["contaminated_sky_fraction"].note
    assert checkpoint.flags == []


def test_raw_frame_saturation_fails_at_the_gate_limit() -> None:
    """A saturated fraction at the run gate's limit fails, as the gate does."""
    checkpoint = assess_raw_frame_quality(
        zero_order_saturated_pixel_fraction=DEFAULT_SATURATION_FLAG_THRESHOLD.default,
        extraction_diagnostics=None,
    )

    assert by_name(checkpoint)["zero_order_saturated_fraction"].passed is False
    assert checkpoint.flags == ["zero_order_saturated"]


# ---------------------------------------- checkpoint 1: calibrated spectrum


def test_input_quality_checkpoint_judges_the_saturation() -> None:
    """The saturated fraction passes below the limit and fails at it."""
    clean = input_quality_checkpoint(0.0)
    saturated = input_quality_checkpoint(DEFAULT_SATURATION_FLAG_THRESHOLD.default)

    assert clean.stage == "pre_processing"
    assert clean.has_failed_metric is False
    assert by_name(saturated)["zero_order_saturated_fraction"].passed is False


# ---------------------------------------------- checkpoint 2: processing


def test_processing_checkpoint_passes_a_clean_classification() -> None:
    """A close, clear match with a colour passes every limit."""
    checkpoint = processing_checkpoint()
    metrics = by_name(checkpoint)

    assert checkpoint.stage == "processing"
    assert checkpoint.has_failed_metric is False
    assert metrics["classification_rms"].limit == poor_fit_limit(0.01)
    assert metrics["rms_gap_to_next_class"].limit == AMBIGUOUS_RMS_GAP.default
    assert metrics["synthetic_colour_measured"].value == pytest.approx(1.0)


@pytest.mark.parametrize(
    ("change", "failed_metric"),
    [
        ({"classification_rms": (poor_fit_limit(0.01) or 0.0) + 0.01}, "classification_rms"),
        ({"rms_gap_to_next_class": 0.0}, "rms_gap_to_next_class"),
    ],
)
def test_processing_checkpoint_fails_each_classification_limit(
    change: dict[str, float], failed_metric: str
) -> None:
    """Each classification metric fails on the bad side of its own limit."""
    checkpoint = processing_checkpoint(classification=good_classification(**change))

    failed = [entry.name for entry in checkpoint.metrics if entry.passed is False]
    assert failed == [failed_metric]


def test_a_noisy_spectrum_passes_at_a_fit_that_fails_a_clean_one() -> None:
    """A fit of 0.20 passes with noise 0.18; 0.13 fails with noise 0.01."""
    noisy = processing_checkpoint(classification=good_classification(classification_rms=0.20, noise_rms=0.18))
    clean = processing_checkpoint(classification=good_classification(classification_rms=0.13, noise_rms=0.01))

    assert by_name(noisy)["classification_rms"].passed is True
    assert by_name(clean)["classification_rms"].passed is False


def test_a_spectrum_without_flux_errors_has_no_classification_limit_or_outcome() -> None:
    """With no noise there is no limit, so the check gives no outcome."""
    checkpoint = processing_checkpoint(
        classification=good_classification(classification_rms=0.9, noise_rms=None)
    )
    entry = by_name(checkpoint)["classification_rms"]

    assert entry.value == pytest.approx(0.9)
    assert entry.limit is None
    assert entry.passed is None


def test_processing_checkpoint_sits_on_the_limits_without_failing() -> None:
    """A value exactly at a classification limit passes."""
    checkpoint = processing_checkpoint(
        classification=good_classification(
            classification_rms=poor_fit_limit(0.01), rms_gap_to_next_class=AMBIGUOUS_RMS_GAP.default
        )
    )

    assert checkpoint.has_failed_metric is False


def test_processing_checkpoint_fails_when_no_colour_was_measured() -> None:
    """A classified spectrum with no synthetic colour fails that metric."""
    checkpoint = processing_checkpoint(synthetic_b_minus_v=None)
    metrics = by_name(checkpoint)

    assert metrics["synthetic_colour_measured"].value == pytest.approx(0.0)
    assert metrics["synthetic_colour_measured"].passed is False


def test_processing_checkpoint_for_an_unclassified_spectrum_judges_nothing() -> None:
    """An unclassified spectrum has no verdicts."""
    checkpoint = processing_checkpoint(
        classification={"spectral_type": "Unknown", "classification_rms": None}, synthetic_b_minus_v=None
    )
    metrics = by_name(checkpoint)

    assert metrics["classification_rms"].value is None
    assert metrics["synthetic_colour_measured"].passed is None
    assert checkpoint.has_failed_metric is False


# ------------------------------------------------ checkpoint 3: final result


def test_final_checkpoint_judges_the_gap_to_the_second_best_reference() -> None:
    """A clear gap passes, a tie fails, and no type gives no value."""
    clear = output_quality_checkpoint(good_classification(), own_spectral_type="G")
    tie = output_quality_checkpoint(good_classification(rms_gap_to_second_best=0.0), own_spectral_type="G")
    unclassified = output_quality_checkpoint({"spectral_type": "Unknown"}, own_spectral_type="Unknown")

    assert clear.stage == "post_processing"
    assert by_name(clear)["rms_gap_to_second_best"].passed is True
    assert by_name(tie)["rms_gap_to_second_best"].passed is False
    assert by_name(unclassified)["rms_gap_to_second_best"].value is None
    assert unclassified.has_failed_metric is False


# ------------------------------------------ a result from the pipeline


@pytest.fixture(scope="module")
def pipeline_result() -> AppliedSpectrum:
    """Build one result from a synthetic frame with the real pipeline.

    Returns
    -------
    result : `AppliedSpectrum`
        The spectrum record the pipeline built.
    """
    return _build_result()


def test_a_pipeline_built_result_has_the_four_checkpoints_in_stage_order(
    pipeline_result: AppliedSpectrum,
) -> None:
    """The saved result lists the four stages in order."""
    assert [checkpoint.stage for checkpoint in pipeline_result.stage_quality] == [
        "raw_frame",
        "pre_processing",
        "processing",
        "post_processing",
    ]


def test_every_metric_of_a_pipeline_built_result_follows_its_limit(
    pipeline_result: AppliedSpectrum,
) -> None:
    """Each metric is unique, and ``passed`` agrees with limit and value."""
    for checkpoint in pipeline_result.stage_quality:
        names = [entry.name for entry in checkpoint.metrics]
        assert len(names) == len(set(names)), checkpoint.stage
        assert names, checkpoint.stage
        for entry in checkpoint.metrics:
            if entry.limit is None or entry.value is None:
                assert entry.passed is None, (checkpoint.stage, entry.name)
            else:
                assert entry.passed is not None, (checkpoint.stage, entry.name)
            for number in (entry.value, entry.limit):
                assert number is None or type(number) is float


def test_the_quality_of_a_pipeline_built_result_repeats_the_checkpoints(
    pipeline_result: AppliedSpectrum,
) -> None:
    """Each stored quality entry is the number its checkpoint holds."""
    raw, pre, processing, post = (by_name(checkpoint) for checkpoint in pipeline_result.stage_quality)
    quality = pipeline_result.quality

    assert raw["zero_order_saturated_fraction"].value == pre["zero_order_saturated_fraction"].value
    assert quality.zero_order_saturated_fraction.value == pre["zero_order_saturated_fraction"].value
    assert quality.sky_contamination_fraction.value == raw["contaminated_sky_fraction"].value
    assert quality.classification_rms.value == processing["classification_rms"].value
    assert quality.rms_gap_to_next_class.value == processing["rms_gap_to_next_class"].value
    assert quality.rms_gap_to_second_best.value == post["rms_gap_to_second_best"].value


def test_the_stage_quality_round_trips_through_its_dumped_form(pipeline_result: AppliedSpectrum) -> None:
    """The checkpoints keep their stages and metrics through a reload."""
    dumped = [checkpoint.model_dump() for checkpoint in pipeline_result.stage_quality]

    assert [checkpoint["stage"] for checkpoint in dumped] == [
        "raw_frame",
        "pre_processing",
        "processing",
        "post_processing",
    ]
    assert "metrics" in dumped[0]
    assert [StageQualityCheckpoint.model_validate(checkpoint) for checkpoint in dumped] == (
        pipeline_result.stage_quality
    )


# ------------------------------------- the older assessment is unchanged
