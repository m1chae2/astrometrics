"""Purpose: Test an observation that plans only dark frames.

Description: Dark frames never join the target, so the calibration library's
darks of the night say when such an observation is complete. The tests use a
stored plan in a temporary folder and a stand-in library.
"""

from types import SimpleNamespace

import pytest

from wayfindinglib import ExposureRequest
from wayfindinglib.api.test.test_planner_observations import Night, night
from wayfindinglib.shared.test.frame_library_helpers import NIGHT_START, make_frame

__all__ = ["night"]


def _take_darks(night: Night, count: int) -> None:
    """Let so many 600 s darks of tonight be in the calibration library."""
    frames = [make_frame(minute, exposure_s=600.0, gain=120, taken=NIGHT_START) for minute in range(count)]
    night.library.calibration = SimpleNamespace(frames=SimpleNamespace(query=lambda kind: frames))


def test_it_is_complete_once_its_darks_are_in_the_library(night: Night) -> None:
    """Until then it waits; then every row is full and nothing is left."""
    darks = ExposureRequest(frame_type="DARK", exposure_s=600.0, count=20)
    observation = night.planner.observations.create(night.target(), [darks])
    night.planner.schedules.create("2026-10-24", [observation])

    _take_darks(night, 3)
    waiting = night.planner.observations.get(observation.id)
    _take_darks(night, 20)
    night.now = NIGHT_START
    done = night.planner.observations.get(observation.id)

    assert waiting.status == "planned"
    assert (done.status, done.reason) == ("complete", "Every dark frame was taken.")
    assert [(row.frames_taken, row.frames_planned) for row in done.remaining.exposures] == [(20, 20)]
    assert done.remaining.time_s == pytest.approx(0.0)
