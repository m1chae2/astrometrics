"""Tests that the target's crowding is read from the run's star states.

`record_target_amplitude.target_crowding` finds the target's star by its
catalog name among the run's `StarRunState` objects and copies the crowding
the reference frame measured. The frame times and the amplitude inputs on
states are tested in `test_record_science_outcomes.py`.
"""

import pytest

from astrometricslib.models.target import Target
from astrometricslib.pipelines.photometry.post_processing.record_target_amplitude import target_crowding
from astrometricslib.pipelines.photometry.test.state_helpers import make_state


def test_the_target_star_crowding_is_copied_from_its_state() -> None:
    """The star carrying the target's name gives its measured crowding."""
    neighbor = make_state("HD 19356B")
    named = make_state("Algol")
    named.crowded = True
    named.nearest_neighbor_distance_px = 3.5
    named.nearest_neighbor_flux_ratio = 0.4

    crowding = target_crowding([neighbor, named], Target(id="Algol"))

    assert crowding is not None
    assert crowding.star_id == "Algol"
    assert crowding.crowded is True
    assert crowding.nearest_neighbor_distance_px == pytest.approx(3.5)
    assert crowding.nearest_neighbor_flux_ratio == pytest.approx(0.4)


def test_no_crowding_is_reported_for_a_target_that_is_not_a_star_or_has_no_star() -> None:
    """A cluster, or a star the run did not identify by name, gives nothing."""
    assert target_crowding([make_state("M 13")], Target(id="M 13")) is None
    assert target_crowding([make_state("Other")], Target(id="Algol")) is None
    assert target_crowding([], Target(id="Algol")) is None
