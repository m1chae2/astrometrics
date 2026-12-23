"""Purpose: Tests for reading the frames of each stack.

Description: Checks that each setup is judged by the frames of its own newest
stack, and the exposure and noise worked out from the library's forecast.
"""

import math
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from astrometricslib import Target
from astrometricslib._internal.quality import MeasurementOrigin, QualitySubject, get_metric_registry
from astrometricslib._internal.stacking import noise_ratio_after
from astrometricslib.models.target import Stack
from astrometricslib.models.test.frame_support import make_frame
from astrometricslib.reports import MeasurementStatus, QualityMeasurement, SubjectLevel
from wayfindinglib.analytics.result_quality.efficiency import SKY_RATE_METRIC
from wayfindinglib.analytics.result_quality.stack_frames import (
    FRAME_WEIGHT_METRIC,
    FRAMES_STACKED_METRIC,
    NOISE_RATIO_METRIC,
    PINNED_STACK_METRICS,
    read_stack_frames,
)
from wayfindinglib.analytics.test.stack_forecast_helpers import forecasts_from, made_up_stack

LIGHTS = "/library/lights/M 1"
STACKS = "/library/stacks/lights/M 1"


def _row(metric: str, value: float, name: str, run: str, level: SubjectLevel) -> QualityMeasurement:
    """Build one stored row of the target.

    Returns
    -------
    row : `QualityMeasurement`
        The row.
    """
    return QualityMeasurement(
        metric=metric,
        definition_version=1,
        subject=QualitySubject(level=level, subject_id=f"M 1/{name}", target_id="M 1"),
        status=MeasurementStatus.MEASURED,
        value=value,
        origin=MeasurementOrigin.MEASURED,
        run_id=run,
        measured_at=datetime(2026, 12, 1, tzinfo=UTC),
    )


@pytest.mark.parametrize("ratio", [None, 1.0, 1.2])
def test_the_exposure_to_reach_a_noise_ratio_reaches_it(ratio: float | None) -> None:
    """Adding the exposure that was asked for gives the ratio wanted."""
    added = made_up_stack(ratio).exposure_to_reach(0.7)

    assert added is not None
    assert noise_ratio_after(3600.0, added, noise_over_predicted=ratio) == pytest.approx(0.7)


def test_a_ratio_below_the_floor_cannot_be_reached() -> None:
    """No exposure lowers the noise below the part that stays."""
    assert made_up_stack(1.4).exposure_to_reach(0.5) is None


def test_taking_half_the_frames_out_raises_only_the_random_part() -> None:
    """The variance of the random part doubles and the rest stays."""
    assert made_up_stack(1.0).noise_ratio_without(1800.0) == pytest.approx(math.sqrt(2.0))
    # Twice the predicted noise: a quarter of the variance is random.
    assert made_up_stack(2.0).noise_ratio_without(1800.0) == pytest.approx(math.sqrt(1.25))


def test_each_setup_is_judged_by_its_own_newest_stack() -> None:
    """Two setups stacked in one run keep apart, and an old run is ignored."""
    frames = [
        make_frame(f"{LIGHTS}/ScopeA/a1.fits", exposure_s=300.0, configuration_id="A"),
        make_frame(f"{LIGHTS}/ScopeA/a2.fits", exposure_s=60.0, configuration_id="A"),
        make_frame(f"{LIGHTS}/ScopeA/dropped.fits", exposure_s=300.0, configuration_id="A"),
        make_frame(f"{LIGHTS}/ScopeB/b1.fits", exposure_s=30.0, configuration_id="B"),
    ]
    stacks = [
        Stack(configuration_id="A", stacked_image=f"{STACKS}/a.fits"),
        Stack(configuration_id="B", stacked_image=f"{STACKS}/b.fits"),
        Stack(configuration_id="C", stacked_image=f"{STACKS}/never_measured.fits"),
    ]
    stack, frame = SubjectLevel.STACK, SubjectLevel.FRAME
    rows = [
        _row(FRAMES_STACKED_METRIC, 2, "a.fits", "new", stack),
        _row(NOISE_RATIO_METRIC, 1.9, "a.fits", "old", stack),
        _row(FRAMES_STACKED_METRIC, 1, "b.fits", "new", stack),
        _row(NOISE_RATIO_METRIC, 1.2, "b.fits", "new", stack),
        _row(FRAME_WEIGHT_METRIC, 1.0, "ScopeA/a1.fits", "new", frame),
        _row(FRAME_WEIGHT_METRIC, 1.0, "ScopeA/a2.fits", "new", frame),
        _row(FRAME_WEIGHT_METRIC, 1.0, "ScopeA/dropped.fits", "old", frame),
        _row(FRAME_WEIGHT_METRIC, 1.0, "ScopeB/b1.fits", "new", frame),
        _row(SKY_RATE_METRIC, 4.0, "ScopeA/a1.fits", "frames", frame),
        _row(SKY_RATE_METRIC, 6.0, "ScopeA/a2.fits", "frames", frame),
    ]

    library = SimpleNamespace(processing=forecasts_from(lambda: rows))
    first, second = read_stack_frames(library, Target(id="M 1", frames=frames, stacks=stacks), rows)

    assert (first.configuration_id, first.exposure_s, first.usual_exposure_s) == ("A", 360.0, 300.0)
    assert first.usual_sky_e_per_s_per_px == pytest.approx(5.0)
    assert first.frame_ids == ("M 1/ScopeA/a1.fits", "M 1/ScopeA/a2.fits")
    assert first.measured_over_predicted is None
    assert (second.configuration_id, second.exposure_s, second.measured_over_predicted) == ("B", 30.0, 1.2)
    assert second.more_time_helps is True


def test_the_pinned_versions_are_the_registered_ones() -> None:
    """A metric that changes meaning must be checked here before it is read."""
    registry = get_metric_registry()

    assert {name: registry.get(name).definition_version for name in PINNED_STACK_METRICS} == (
        PINNED_STACK_METRICS
    )
