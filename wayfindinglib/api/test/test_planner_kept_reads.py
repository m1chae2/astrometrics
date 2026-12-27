"""Purpose: Test that a change of the plan does not read the past again.

Description: A stored plan and a stand-in library. What is counted is which
observations are read from their frames.
"""

import pytest

from wayfindinglib.api.test.test_planner_observations import NIGHT, Night, night, row
from wayfindinglib.models.planning.stored_plan import StoredObservation
from wayfindinglib.observation.planning import planning_context
from wayfindinglib.shared.observation_reading import ObservationReader

__all__ = ["night"]


@pytest.fixture
def built(night: Night, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Count the observations that are read from their frames.

    Returns
    -------
    built : `list` [`str`]
        Their ids, filled while the test runs.
    """
    # The stand-in library counts no writes, so say that nothing was written.
    monkeypatch.setattr(planning_context, "library_counter", lambda *_: "1")
    built: list[str] = []
    build = ObservationReader._build

    def counted(reader: ObservationReader, observation: StoredObservation) -> object:
        """Note the observation and read it.

        Returns
        -------
        observation : `Observation`
            The record.
        """
        built.append(observation.id)
        return build(reader, observation)

    monkeypatch.setattr(ObservationReader, "_build", counted)
    return built


def test_adding_to_a_night_reads_no_other_observation_again(night: Night, built: list[str]) -> None:
    """A past observation depends on nothing in tonight's plan."""
    old = night.plan("M 57", count=2)
    night.planner.schedules.create("2026-10-20", [old])
    added = night.plan("M 106", count=5)
    night.planner.observations.query()
    built.clear()

    schedule = night.planner.schedules.create(NIGHT, [added])
    night.planner.observations.query()

    past = {item.id for item in night.planner.observations.query(night="2026-10-20")}
    assert past
    assert not past & set(built)
    assert {item.id for item in schedule.observations} >= set(built)


def test_nothing_changed_reads_nothing(night: Night, built: list[str]) -> None:
    """Each observation comes from memory, and a change to it is seen."""
    observation = night.plan("M 106", count=5)
    night.planner.observations.query()
    built.clear()
    night.planner.observations.get(observation.id)
    night.planner.observations.query()
    assert built == []

    observation = night.planner.observations.update(observation, exposures=[row(7)])

    assert observation.plan.exposures[0].count == 7
    assert built == [observation.id]
