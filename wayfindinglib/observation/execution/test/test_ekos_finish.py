"""Purpose: Test marking a target of tonight as finished.

Description: ``planner.observations.update(observation, status="complete")``
keeps the pictures an observation has and asks for no more. Its darks are
still the night's to take. The rig of the session tests stands for the
telescope.
"""

from datetime import UTC, datetime

import pytest

from astrometricslib.exceptions import ConflictError
from wayfindinglib.observation.execution.test.test_ekos_session import (
    Rig,
    _with_darks,
    rig,
)
from wayfindinglib.shared.observation_reading import current_night

__all__ = ["rig"]


def _finish(rig: Rig, observation: object) -> object:
    """Mark an observation finished, as last read.

    Returns
    -------
    observation : `Observation`
        The stored observation.
    """
    fresh = rig.planner.observations.get(observation.id)
    return rig.planner.observations.update(fresh, status="complete")


def test_a_finished_observation_is_complete_and_not_taken_again(rig: Rig) -> None:
    """Also while the session runs; a later Start leaves it out."""
    tonight = rig.tonight()
    rig.observatory.start(tonight)
    first = tonight.observations[0]

    done = _finish(rig, first)

    assert (done.status, done.reason) == ("complete", "")
    assert done.remaining.time_s == pytest.approx(0.0)
    # The card keeps the true count: nothing was taken.
    assert [row.frames_taken for row in done.remaining.exposures] == [0]
    rig.observatory.stop()
    rig.ekos.files.clear()
    rig.observatory.start(rig.planner.schedules.get(current_night(datetime.now(UTC))))
    assert [job["name"] for job in rig.ekos.jobs] == ["M 57"]


def test_the_darks_of_a_finished_observation_are_still_taken(rig: Rig) -> None:
    """They calibrate the pictures it has."""
    tonight = _with_darks(rig, ("M 106",))

    done = _finish(rig, tonight.observations[0])

    assert done.status == "complete"
    rig.ekos.indi_status = 0
    rig.ekos.park_status = 1
    rig.observatory.start(rig.planner.schedules.get(current_night(datetime.now(UTC))))
    state = rig.state()
    assert (state.state, state.target_name) == ("paused", "Calibration")


def test_only_an_observation_of_a_night_can_be_finished(rig: Rig) -> None:
    """One in the list, on no schedule, has nothing to end."""
    loose = rig.planner.observations.create(rig.library.targets.get("M 57"), [])

    with pytest.raises(ConflictError, match="schedule"):
        rig.planner.observations.update(loose, status="complete")
