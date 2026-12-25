"""Purpose: Test ``planner.packages.schedule`` on a stored plan.

Description: A stored plan and a stand-in library, at an example site. The
order itself is tested with ``analytics.night_schedule``.
"""

import time
from datetime import timedelta

import pytest
from astropy.coordinates import SkyCoord

from astrometricslib import Target
from astrometricslib.exceptions import ConflictError
from wayfindinglib.analytics.remaining_time import TelescopeNight
from wayfindinglib.api.test.test_planner_observations import NIGHT, Night, night, row
from wayfindinglib.tasks.planning_tasks import night_scheduling

__all__ = ["night"]


@pytest.fixture
def placed(night: Night, monkeypatch: pytest.MonkeyPatch) -> Night:
    """Give each target a place in the sky that is up in the night.

    Returns
    -------
    night : `Night`
        The planner.
    """
    positions = {"M 106": (10.0, 80.0), "M 57": (350.0, 40.0)}

    def library_target(_astrometrics: object, target_id: str) -> Target:
        """Give the target with its position.

        Returns
        -------
        target : `Target`
            The target.
        """
        ra_deg, dec_deg = positions[target_id]
        return Target(id=target_id, sky=SkyCoord(ra_deg, dec_deg, unit="deg"))

    monkeypatch.setattr(night_scheduling, "library_target", library_target)
    return night


def test_a_package_is_built_then_sorting_it_changes_nothing(placed: Night) -> None:
    """The user's planned observations are taken, each once."""
    made = [placed.plan("M 57", count=5), placed.plan("M 106", count=5)]

    package = placed.planner.packages.schedule(night=NIGHT)

    assert sorted(item.id for item in package.observations) == sorted(item.id for item in made)
    assert all(item.plan.exposures[0].count == 5 for item in package.observations)
    again = placed.planner.packages.schedule(package)
    assert (again.revision, [item.id for item in again.observations]) == (
        package.revision,
        [item.id for item in package.observations],
    )


def test_sorting_keeps_what_does_not_fit_at_the_end(placed: Night) -> None:
    """Nothing is removed."""
    too_long = placed.plan("M 106", count=1000)
    short = placed.plan("M 57", count=5)
    package = placed.planner.packages.create(NIGHT, [too_long, short])

    package = placed.planner.packages.schedule(package)

    assert [item.id for item in package.observations] == [short.id, too_long.id]
    assert package.revision == 1


def test_with_nothing_to_take_the_package_is_empty(placed: Night) -> None:
    """No observation is made up."""
    assert placed.planner.packages.schedule(night=NIGHT).observations == []


def test_a_running_session_is_not_reordered(placed: Night) -> None:
    """The telescope was given its order."""
    placed.planner._context.telescope_night = lambda: TelescopeNight(NIGHT, {"M 57": (5, 1)}, "M 57")

    with pytest.raises(ConflictError):
        placed.planner.packages.schedule(night=NIGHT)


def test_a_plan_without_exposures_is_never_taken(placed: Night) -> None:
    """There is nothing to take."""
    placed.planner.observations.create(placed.target(), [])
    placed.planner.observations.create(placed.target("M 57"), [row(5)])

    package = placed.planner.packages.schedule(night=NIGHT)

    assert [item.target_id for item in package.observations] == ["M 57"]


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="The time zone cannot be changed on Windows.")
@pytest.mark.parametrize("zone", ["UTC", "Asia/Tokyo", "America/Denver"])
def test_the_night_is_that_of_the_telescope_in_any_time_zone(
    placed: Night, monkeypatch: pytest.MonkeyPatch, zone: str
) -> None:
    """The clock of this computer does not move the night."""
    monkeypatch.setenv("TZ", zone)
    time.tzset()
    try:
        dark = night_scheduling._night_of(placed.planner._context, NIGHT)
    finally:
        monkeypatch.undo()
        time.tzset()

    # The example site is in America: the night of the date ends the next day.
    assert dark.dark_starts is not None and dark.dark_ends is not None
    assert dark.dark_ends - dark.dark_starts > timedelta(hours=8)
    assert dark.starts < dark.dark_starts
    assert f"{dark.dark_ends:%m-%d}" == "10-25"
