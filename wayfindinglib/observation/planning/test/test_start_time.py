"""Purpose: Test when a plan says an observation is to start."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from wayfindinglib import ExposureRequest, ObservationTiming
from wayfindinglib.models.planning.observation import ObservationPlan, RemainingExposure, RemainingTime
from wayfindinglib.observation.planning.start_time import measured_setup_s, planned_start

DONE_BY = datetime(2026, 10, 25, 4, 0, tzinfo=UTC)
"""A time to be done by."""


def _plan(timing: ObservationTiming, at: datetime | None) -> ObservationPlan:
    """Make a plan of one row of lights and one of darks.

    Returns
    -------
    plan : `ObservationPlan`
        The plan.
    """
    rows = [ExposureRequest(frame_type=kind, exposure_s=60.0, count=10) for kind in ("LIGHT", "DARK")]
    return ObservationPlan(exposures=rows, timing=timing, timing_at=at)


def _left(seconds: float) -> RemainingTime:
    """Say that each of the two rows still takes a time.

    Returns
    -------
    remaining : `RemainingTime`
        What is left.
    """
    row = RemainingExposure(
        filter="Luminance", exposure_s=60.0, frames_taken=0, frames_planned=10, time_s=seconds
    )
    return RemainingTime(time_s=2 * seconds, exposures=[row, row])


def test_the_soonest_and_a_fixed_start() -> None:
    """Nothing, or the move and alignment before the first picture."""
    assert planned_start(_plan(ObservationTiming.SOONEST, None), None, 100.0, None) is None
    start_at = _plan(ObservationTiming.START_AT, DONE_BY)
    assert planned_start(start_at, None, 100.0, None) == DONE_BY - timedelta(seconds=100)


def test_darkness_bounds_the_first_picture() -> None:
    """The move comes before it; a set time may be in twilight."""
    dusk = DONE_BY - timedelta(seconds=600)
    setup = timedelta(seconds=300)

    assert planned_start(_plan(ObservationTiming.SOONEST, None), None, 300.0, dusk) == dusk - setup
    early = dusk - timedelta(hours=1)
    assert planned_start(_plan(ObservationTiming.START_AT, early), None, 300.0, dusk) == early - setup
    finish = _plan(ObservationTiming.FINISH_BY, DONE_BY)
    assert planned_start(finish, _left(700.0), 300.0, dusk) == dusk - setup


def test_to_finish_by_counts_back_over_lights_and_setup() -> None:
    """As the time left is counted, so more exposures start earlier."""
    plan = _plan(ObservationTiming.FINISH_BY, DONE_BY)

    assert planned_start(plan, _left(700.0), 300.0, None) == DONE_BY - timedelta(seconds=1700)
    assert planned_start(plan, _left(1400.0), 300.0, None) == DONE_BY - timedelta(seconds=3100)


@pytest.mark.parametrize(("is_first", "usual", "expected"), [(True, 540.0, 900.0), (False, 300.0, 200.0)])
def test_the_measured_setup_time(tmp_path: Path, is_first: bool, usual: float, expected: float) -> None:
    """The first target of a night takes longer, also before one was timed."""
    logs = str(tmp_path / "logs.db")
    assert measured_setup_s(logs, is_first=is_first) == pytest.approx(usual)
    (tmp_path / "session_setup_times.json").write_text(
        json.dumps({"first": [900.0], "later": [100.0, 200.0, 300.0]})
    )

    assert measured_setup_s(logs, is_first=is_first) == pytest.approx(expected)


def test_a_first_setup_is_never_taken_for_a_later_one(tmp_path: Path) -> None:
    """The first also calibrates the guider, so each keeps its own."""
    logs = str(tmp_path / "logs.db")
    file = tmp_path / "session_setup_times.json"
    file.write_text(json.dumps({"first": [436.0], "later": []}))
    assert measured_setup_s(logs, is_first=False) == pytest.approx(300.0)

    file.write_text(json.dumps({"first": [], "later": [120.0]}))
    assert measured_setup_s(logs, is_first=True) == pytest.approx(540.0)
