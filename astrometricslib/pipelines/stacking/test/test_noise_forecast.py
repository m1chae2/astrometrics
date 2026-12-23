"""Tests for the forecast that `processing.stacking.check_frames` gives.

The rule is checked on numbers that can be worked out by hand. The forecast
itself reads a small store of measurements in a temporary folder. The frame
files it names do not exist, so a test would fail if one were opened.
"""

import math
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from astrometricslib import PlannedExposures
from astrometricslib._internal.drivers.quality_store import QualityStore
from astrometricslib.models.quality.measurement import (
    MeasurementOrigin,
    MeasurementStatus,
    QualityMeasurement,
    QualitySubject,
    SubjectLevel,
)
from astrometricslib.models.target import Stack, StackNoise, Target
from astrometricslib.models.test.frame_support import make_frame
from astrometricslib.pipelines.stacking.noise_forecast import noise_ratio_after
from astrometricslib.pipelines.stacking.stack_prediction import predict_target_stack

LIGHTS = "/library/lights/M 1"
STACKS = "/library/stacks/lights/M 1"


def test_four_times_the_exposure_halves_the_noise() -> None:
    """With no floor the noise falls with the square root of the exposure."""
    assert noise_ratio_after(100.0, 300.0, noise_over_predicted=1.0) == pytest.approx(0.5)
    assert noise_ratio_after(100.0, 300.0, noise_over_predicted=0.8) == pytest.approx(0.5)
    assert noise_ratio_after(100.0, 300.0) == pytest.approx(0.5)


def test_the_floor_stays_however_long_the_exposure() -> None:
    """Twice the predicted noise: three quarters of the variance stays."""
    assert noise_ratio_after(100.0, 1e12, noise_over_predicted=2.0) == pytest.approx(math.sqrt(0.75))


def test_a_sky_twice_as_bright_counts_half_the_exposure() -> None:
    """New frames under a brighter sky are worth less."""
    assert noise_ratio_after(100.0, 200.0, usual_over_planned_sky=0.5) == pytest.approx(
        noise_ratio_after(100.0, 100.0)
    )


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


@pytest.fixture
def config(tmp_path: Path) -> Any:
    """Store the rows of two stacks: 600 s with setup A and 60 s with B.

    Returns
    -------
    config : `types.SimpleNamespace`
        Settings that point at the temporary library.
    """
    stack, frame = SubjectLevel.STACK, SubjectLevel.FRAME
    QualityStore(str(tmp_path / "astrometrics.db")).write_measurements([
        _row("stacking.frames_stacked_count", 2, "a.fits", "new", stack),
        _row("stacking.frames_stacked_count", 1, "b.fits", "new", stack),
        _row("stacking.frame_weight", 1.0, "A/a1.fits", "new", frame),
        _row("stacking.frame_weight", 1.0, "A/a2.fits", "new", frame),
        _row("stacking.frame_weight", 1.0, "A/dropped.fits", "old", frame),
        _row("stacking.frame_weight", 1.0, "B/b1.fits", "new", frame),
        _row("frame.sky_rate_e_per_s_per_px", 4.0, "A/a1.fits", "frames", frame),
        _row("frame.sky_rate_e_per_s_per_px", 6.0, "A/a2.fits", "frames", frame),
    ])
    return SimpleNamespace(get_library_path=lambda: tmp_path)


@pytest.fixture
def target() -> Target:
    """Build the target with its two stacks. No file of it exists.

    Returns
    -------
    target : `Target`
        The target.
    """
    made = Target(
        id="M 1",
        frames=[
            make_frame(f"{LIGHTS}/A/a1.fits", exposure_s=300.0, configuration_id="A"),
            make_frame(f"{LIGHTS}/A/a2.fits", exposure_s=300.0, configuration_id="A"),
            make_frame(f"{LIGHTS}/A/dropped.fits", exposure_s=300.0, configuration_id="A"),
            make_frame(f"{LIGHTS}/B/b1.fits", exposure_s=60.0, configuration_id="B"),
        ],
        stacks=[
            Stack(configuration_id="B", filter="Ha", stacked_image=f"{STACKS}/b.fits"),
            Stack(configuration_id="A", filter="Luminance", stacked_image=f"{STACKS}/a.fits"),
        ],
    )
    made.stacks[1]._runs.noise = StackNoise(
        limiting_magnitude=18.0, noise_fraction=0.001, noise_over_predicted=1.0
    )
    return made


def _check(target: Target, config: Any, **planned: Any) -> Any:
    """Ask for a forecast alone. Reading the calibration library would fail.

    Returns
    -------
    check : `FrameCheck`
        The answer.
    """
    return predict_target_stack(
        target,
        calibration=lambda: pytest.fail("the calibration library was read"),
        config=config,
        planned=PlannedExposures(**planned),
    )


def test_the_deepest_stack_is_forecast_when_no_setup_is_named(target: Target, config: Any) -> None:
    """1800 s more on 600 s halves the noise, which is 0.75 mag deeper."""
    check = _check(target, config, count=6, exposure_s=300.0)

    forecast = check.forecast
    assert forecast is not None
    assert (forecast.exposure_s, forecast.more_time_helps) == (2400.0, True)
    assert forecast.noise_ratio == pytest.approx(0.5)
    assert forecast.noise_fraction == pytest.approx(0.0005)
    assert forecast.limiting_magnitude == pytest.approx(18.0 + 2.5 * math.log10(2.0))
    assert len(forecast.notes) == 1 and "sky of the frames" in forecast.notes[0]
    assert not check.checks_run and check.frames_selected == 0


def test_the_planned_sky_is_compared_with_the_sky_of_the_stack(target: Target, config: Any) -> None:
    """The stack's frames have a middle sky of 5, so 10 is twice as bright."""
    forecast = _check(target, config, count=4, exposure_s=300.0, sky_rate_e_per_s_per_px=10.0).forecast

    assert forecast.noise_ratio == pytest.approx(math.sqrt(0.5))
    assert forecast.notes == []


def test_a_named_setup_has_its_own_stack_and_its_floor_may_not_be_known(target: Target, config: Any) -> None:
    """Setup B holds 60 s and no noise ratio, so its forecast is the best."""
    forecast = _check(target, config, count=3, exposure_s=60.0, configuration_id="B", filter="Ha").forecast

    assert forecast.exposure_s == pytest.approx(240.0)
    assert forecast.noise_ratio == pytest.approx(0.5)
    assert (forecast.more_time_helps, forecast.noise_fraction) == (None, None)
    assert any("best case" in note for note in forecast.notes)


@pytest.mark.parametrize(("ratio", "helps"), [(1.0, True), (1.6, True), (1.65, False)])
def test_more_time_helps_until_the_floor_is_most_of_the_noise(
    target: Target, config: Any, ratio: float, helps: bool
) -> None:
    """The verdict turns near 1.62, whatever is planned."""
    target.stacks[1]._runs.noise = StackNoise(noise_over_predicted=ratio)

    assert _check(target, config, count=1, exposure_s=1.0).forecast.more_time_helps is helps


def test_without_a_stack_to_add_to_there_is_no_forecast(target: Target, config: Any) -> None:
    """The check says so in place of a number."""
    check = _check(target, config, count=3, exposure_s=60.0, configuration_id="B", filter="Luminance")

    assert check.forecast is None
    assert "no stack of this setup" in check.warnings[0]


@pytest.mark.parametrize("wrong", [{"count": 0}, {"exposure_s": 0.0}, {"sky_rate_e_per_s_per_px": -1.0}])
def test_planned_exposures_must_be_real_ones(wrong: dict[str, float]) -> None:
    """No exposures, no length and a negative sky are refused."""
    with pytest.raises(ValidationError):
        PlannedExposures(**{"count": 1, "exposure_s": 60.0, **wrong})
