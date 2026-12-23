"""Tests for the noise ratio and the master dark's noise."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from astrometricslib.models.quality.measurement import MeasurementStatus
from astrometricslib.pipelines.shared.quality.pipeline_measurements import PipelineRunContext
from astrometricslib.pipelines.stacking.metrics import (
    STACKING_MEASURED_TO_PREDICTED_NOISE_RATIO,
)
from astrometricslib.pipelines.stacking.post_processing.expected_noise import (
    STACK_UNITS_PER_ADU,
    ExpectedNoise,
    ExpectedNoiseOutcome,
    FrameNoiseInput,
    expected_stack_noise,
)
from astrometricslib.pipelines.stacking.post_processing.record_science import (
    StackScience,
    noise_ratio_measurements,
    science_measurements,
)
from astrometricslib.pipelines.stacking.post_processing.stack_noise import StackNoiseOutcome, StackNoiseResult

CONTEXT = PipelineRunContext(
    "M 99", "stacking", "1.3.0", "run-1", "run-1", datetime(2026, 10, 26, tzinfo=UTC)
)
SUBJECT = CONTEXT.stack_subject("M99_Stacked.fits")


def _measured(noise: float, uncertainty: float = 0.0, count: int = 100) -> StackNoiseOutcome:
    """Build a measured noise outcome.

    Parameters
    ----------
    noise : `float`
        The empty-aperture noise.
    uncertainty : `float`, optional
        Its 1-sigma uncertainty.
    count : `int`, optional
        The number of apertures.

    Returns
    -------
    outcome : `StackNoiseOutcome`
        An outcome holding the result.
    """
    return StackNoiseOutcome(
        StackNoiseResult(
            noise_adu=noise,
            noise_uncertainty_adu=uncertainty,
            aperture_count=count,
            reference_flux_adu=1.0,
            reference_uncertainty_adu=0.0,
            reference_star_count=10,
            normalized_noise=noise,
            normalized_uncertainty=uncertainty,
            wcs_source="stack header",
            apertures_created=False,
        )
    )


def _expected(total: float, assumed: str = "") -> ExpectedNoiseOutcome:
    """Build an expected-noise outcome.

    Parameters
    ----------
    total : `float`
        The predicted noise.
    assumed : `str`, optional
        The reason the prediction is assumed.

    Returns
    -------
    outcome : `ExpectedNoiseOutcome`
        An outcome holding the result.
    """
    return ExpectedNoiseOutcome(
        ExpectedNoise(total, 0.0, total, 59.0, STACK_UNITS_PER_ADU, 10, 0.01, assumed_reason=assumed)
    )


def test_the_ratio_is_measured_over_predicted_with_the_measured_error() -> None:
    """The row is the quotient with the measured noise's relative error."""
    (row,) = noise_ratio_measurements(_measured(3.0e-3, 0.3e-3), _expected(2.0e-3), CONTEXT, SUBJECT)

    assert row.metric == STACKING_MEASURED_TO_PREDICTED_NOISE_RATIO
    assert row.status == MeasurementStatus.MEASURED
    assert row.value == pytest.approx(1.5)
    assert row.uncertainty == pytest.approx(0.15)
    assert row.sample_count == 100


def test_the_ratio_is_assumed_when_the_prediction_is() -> None:
    """An assumed input makes the ratio assumed, with the reason kept."""
    (row,) = noise_ratio_measurements(
        _measured(2.0e-3), _expected(1.0e-3, "the gain is a datasheet value"), CONTEXT, SUBJECT
    )

    assert row.status == MeasurementStatus.ASSUMED
    assert "datasheet" in row.reason


def test_a_missing_measurement_or_prediction_gives_not_measured_with_the_reason() -> None:
    """Either input missing is a stored reason, never a made-up ratio."""
    (no_noise,) = noise_ratio_measurements(
        StackNoiseOutcome(None, "no solution"), _expected(1.0e-3), CONTEXT, SUBJECT
    )
    (no_prediction,) = noise_ratio_measurements(
        _measured(1.0e-3), ExpectedNoiseOutcome(None, "no sky rates"), CONTEXT, SUBJECT
    )
    (no_outcome,) = noise_ratio_measurements(None, _expected(1.0e-3), CONTEXT, SUBJECT)
    (zero,) = noise_ratio_measurements(_measured(1.0e-3), _expected(0.0), CONTEXT, SUBJECT)

    assert all(
        row.status == MeasurementStatus.NOT_MEASURED for row in (no_noise, no_prediction, no_outcome, zero)
    )
    assert "no solution" in no_noise.reason
    assert "no sky rates" in no_prediction.reason
    assert "not above zero" in zero.reason


def _frames(
    count: int, read_noise: float = 2.0, gain: float = 0.5, scale: float = 1.0
) -> list[FrameNoiseInput]:
    """Build equal frames.

    Parameters
    ----------
    count : `int`
        How many frames.
    read_noise : `float`, optional
        The read noise in electrons.
    gain : `float`, optional
        The gain in electrons per ADU.
    scale : `float`, optional
        The exposure scale.

    Returns
    -------
    frames : `list` [`FrameNoiseInput`]
        The inputs.
    """
    return [FrameNoiseInput(1.0, 100.0, read_noise, gain, exposure_scale=scale) for _ in range(count)]


def test_the_science_rows_include_the_ratio() -> None:
    """The ratio is part of a stack's science rows."""
    expected = expected_stack_noise(_frames(10))
    science = StackScience(
        expected_noise=expected,
        flat_noise=SimpleNamespace(result=None, reason="none"),
        measured_noise=_measured(2.0 * expected.result.total_noise),
    )

    rows = science_measurements(science, CONTEXT, SUBJECT)
    by_metric = {row.metric: row for row in rows}

    assert by_metric[STACKING_MEASURED_TO_PREDICTED_NOISE_RATIO].value == pytest.approx(2.0)
