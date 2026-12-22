"""Purpose: Tests for the noise forecast.

Description: Checks the rule against cases with a known answer, what it says
when the noise floor is not known, and that each setup is judged by the frames
of its own newest stack.
"""

import math
from datetime import UTC, datetime

import pytest

from astrometricslib import Target
from astrometricslib._internal.quality import MeasurementOrigin, QualitySubject, get_metric_registry
from astrometricslib.models.target import Stack
from astrometricslib.models.test.frame_support import make_frame
from astrometricslib.reports import MeasurementStatus, QualityMeasurement, SubjectLevel
from wayfindinglib.analytics.result_quality.efficiency import SKY_RATE_METRIC
from wayfindinglib.analytics.result_quality.noise_forecast import (
    FRAME_WEIGHT_METRIC,
    FRAMES_STACKED_METRIC,
    NOISE_RATIO_METRIC,
    PINNED_STACK_METRICS,
    StackDepth,
    exposure_to_reach,
    noise_ratio_after,
    read_stack_depths,
)

LIGHTS = "/library/lights/M 1"
STACKS = "/library/stacks/lights/M 1"


def _stack(**values: float | None) -> StackDepth:
    """Build a stack of one hour.

    Returns
    -------
    stack : `StackDepth`
        The stack, with `values` in place of the usual ones.
    """
    usual = {"exposure_s": 3600.0, "usual_exposure_s": 60.0, "measured_over_predicted": 1.0}
    return StackDepth.model_validate({"stack_subject_id": "M 1/a.fits", **usual, **values})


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


def test_four_times_the_exposure_halves_the_noise() -> None:
    """With no floor and the same sky, noise follows the square root."""
    assert noise_ratio_after(100.0, 300.0, measured_over_predicted=1.0) == pytest.approx(0.5)
    assert noise_ratio_after(100.0, 300.0) == pytest.approx(0.5)


def test_noise_below_the_prediction_is_not_a_negative_floor() -> None:
    """A stack quieter than predicted counts as having no floor."""
    assert noise_ratio_after(100.0, 300.0, measured_over_predicted=0.8) == pytest.approx(0.5)


def test_the_floor_stays_however_much_is_added() -> None:
    """Endless exposure removes only the random part."""
    ratio = noise_ratio_after(100.0, 1e12, measured_over_predicted=2.0)

    assert ratio == pytest.approx(math.sqrt(3.0 / 4.0))


def test_a_brighter_sky_makes_new_exposure_worth_less() -> None:
    """Twice the sky halves the value of the added exposure."""
    ratio = noise_ratio_after(100.0, 200.0, usual_over_planned_sky=0.5)

    assert ratio == pytest.approx(noise_ratio_after(100.0, 100.0))


@pytest.mark.parametrize(("now", "added", "sky"), [(0.0, 1.0, 1.0), (1.0, -1.0, 1.0), (1.0, 1.0, 0.0)])
def test_impossible_inputs_are_refused(now: float, added: float, sky: float) -> None:
    """An exposure or a sky that cannot be is an error, not a number."""
    with pytest.raises(ValueError, match="above 0"):
        noise_ratio_after(now, added, usual_over_planned_sky=sky)


def test_taking_frames_out_raises_the_noise() -> None:
    """Half the exposure has the square root of two times the noise."""
    assert noise_ratio_after(100.0, -50.0) == pytest.approx(math.sqrt(2.0))


@pytest.mark.parametrize(("ratio", "helps"), [(1.0, True), (1.6, True), (1.65, False), (None, None)])
def test_more_time_helps_until_the_floor_is_most_of_the_noise(
    ratio: float | None, helps: bool | None
) -> None:
    """The verdict turns near 1.62 and is unknown without the ratio."""
    assert _stack(measured_over_predicted=ratio).more_time_helps is helps


@pytest.mark.parametrize("ratio", [None, 1.0, 1.2])
def test_the_exposure_to_reach_a_noise_ratio_reaches_it(ratio: float | None) -> None:
    """Adding the exposure that was asked for gives the ratio wanted."""
    stack = _stack(measured_over_predicted=ratio)

    added = exposure_to_reach(stack, 0.7)

    assert added is not None
    assert noise_ratio_after(3600.0, added, measured_over_predicted=ratio) == pytest.approx(0.7)


def test_a_ratio_below_the_floor_cannot_be_reached() -> None:
    """No exposure lowers the noise below the floor."""
    assert exposure_to_reach(_stack(measured_over_predicted=1.4), 0.5) is None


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

    first, second = read_stack_depths(Target(id="M 1", frames=frames, stacks=stacks), rows)

    assert (first.configuration_id, first.exposure_s, first.usual_exposure_s) == ("A", 360.0, 300.0)
    assert first.usual_sky_e_per_s_per_px == pytest.approx(5.0)
    assert first.frame_ids == ("M 1/ScopeA/a1.fits", "M 1/ScopeA/a2.fits")
    assert first.measured_over_predicted is None
    assert (second.configuration_id, second.exposure_s, second.measured_over_predicted) == ("B", 30.0, 1.2)


def test_the_pinned_versions_are_the_registered_ones() -> None:
    """A metric that changes meaning must be checked here before it is read."""
    registry = get_metric_registry()

    assert {name: registry.get(name).definition_version for name in PINNED_STACK_METRICS} == (
        PINNED_STACK_METRICS
    )
