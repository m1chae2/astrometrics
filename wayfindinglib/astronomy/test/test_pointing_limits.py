"""Purpose: Tests of the pointing-limit geometry.

Description: Checks the altitude formula against Astropy, the time a target
takes to reach a limit against the altitude formula itself, and the slew path
against a separate calculation of the two axes turning.
"""

import astropy.units as u
import pytest
from astropy.coordinates import TETE, AltAz, EarthLocation, SkyCoord
from astropy.time import Time

from wayfindinglib.astronomy.coordinate_transforms import hour_angle_deg
from wayfindinglib.astronomy.pointing_limits import (
    SIDEREAL_RATE_DEG_PER_HOUR,
    altitude_at,
    altitude_rate_sign,
    hours_until_below_altitude,
    lowest_altitude_on_slew,
    normalize_hour_angle,
    past_meridian_hours,
)

LATITUDE = 40.0
"""The simulator's site, in degrees north."""


@pytest.mark.parametrize(("ra_deg", "dec_deg"), [(10.0, 20.0), (150.0, -30.0), (280.0, 75.0), (330.0, 0.0)])
def test_altitude_agrees_with_astropy(ra_deg: float, dec_deg: float) -> None:
    """The plain formula gives Astropy's altitude to a hundredth of a degree.

    Astropy's position is seen from the Earth's surface, which adds a
    fraction of an arcsecond, so the two cannot agree exactly.
    """
    location = EarthLocation(lat=LATITUDE * u.deg, lon=-105.0 * u.deg, height=1500 * u.m)
    when = Time("2026-12-21T06:00:00")
    position = SkyCoord(ra=ra_deg * u.deg, dec=dec_deg * u.deg, frame=TETE(obstime=when))
    expected = position.transform_to(AltAz(obstime=when, location=location)).alt.deg
    hour_angle = hour_angle_deg(ra_deg, location, when) / 15.0
    assert altitude_at(hour_angle, dec_deg, LATITUDE) == pytest.approx(expected, abs=0.01)


@pytest.mark.parametrize(
    ("hour_angle", "side", "expected"),
    [
        (-3.0, "WEST", 0.0),
        (0.5, "WEST", 0.5),
        (3.0, "WEST", 3.0),
        (11.5, "WEST", 0.5),
        (3.0, "EAST", 0.0),
        (-0.5, "EAST", 0.5),
        (23.5, "EAST", 0.5),
        (-11.75, "EAST", 0.25),
    ],
)
def test_past_meridian_counts_from_the_side_of_the_pier(
    hour_angle: float, side: str, expected: float
) -> None:
    """Only the half of the sky with the counterweight up counts."""
    assert past_meridian_hours(hour_angle, side) == pytest.approx(expected)


def test_past_meridian_refuses_an_unknown_side() -> None:
    """An unknown side is an error, never "not past"."""
    with pytest.raises(ValueError, match="pier_side"):
        past_meridian_hours(1.0, "")


@pytest.mark.parametrize(
    ("hour_angle", "dec_deg", "floor"), [(-5.0, 10.0, 2.0), (0.0, -40.0, 2.0), (3.0, 20.0, 20.0)]
)
def test_the_time_to_the_floor_ends_at_the_floor(hour_angle: float, dec_deg: float, floor: float) -> None:
    """After the given time the target is at the floor, on its way down."""
    hours = hours_until_below_altitude(hour_angle, dec_deg, LATITUDE, floor)
    assert hours is not None
    there = hour_angle + hours * SIDEREAL_RATE_DEG_PER_HOUR / 15.0
    assert altitude_at(there, dec_deg, LATITUDE) == pytest.approx(floor, abs=1e-6)
    assert there > 0.0


def test_a_star_near_the_pole_never_reaches_the_floor() -> None:
    """A star that never sets has no end time; one below has 0 hours."""
    assert hours_until_below_altitude(3.0, 80.0, LATITUDE, 2.0) is None
    assert hours_until_below_altitude(-9.0, 0.0, LATITUDE, 2.0) <= 0.0


@pytest.mark.parametrize(
    ("hour_angle", "dec_deg", "direction", "rises"),
    [
        (-3.0, 20.0, "W", True),
        (-3.0, 20.0, "E", False),
        (3.0, 20.0, "W", False),
        (3.0, 20.0, "N", True),
        (3.0, 20.0, "S", False),
        (-3.0, 20.0, "NW", True),
        (-3.0, 20.0, "SW", False),
    ],
)
def test_a_hand_move_rises_only_when_every_axis_does(
    hour_angle: float, dec_deg: float, direction: str, rises: bool
) -> None:
    """One sinking axis makes the whole move count as sinking."""
    assert (altitude_rate_sign(hour_angle, dec_deg, LATITUDE, direction) > 0.0) is rises


@pytest.mark.parametrize(
    ("start", "end", "lowest"),
    [
        ((-5.0, 5.0, "WEST"), (1.0, -38.0, "EAST"), 7.37),
        ((0.5, -40.0, "EAST"), (-11.0, 70.0, "WEST"), 9.71),
        ((2.0, 30.0, "EAST"), (0.1, 30.0, "EAST"), 63.63),
    ],
)
def test_the_slew_path_finds_the_lowest_point_of_both_axes_turning(
    start: tuple[float, float, str], end: tuple[float, float, str], lowest: float
) -> None:
    """The worst case of the axis speeds, worked out apart from this code.

    Each axis turns until it arrives, the declination axis at 0.8, 1 and 1.25
    times the speed of the hour axis.
    """
    assert lowest_altitude_on_slew(start, end, LATITUDE) == pytest.approx(lowest, abs=0.3)


def test_a_slew_between_two_visible_targets_can_dip_below_the_horizon() -> None:
    """Both ends are up, but the path dips below the horizon."""
    start, end = (-5.5, 5.0, "WEST"), (-0.1, -45.0, "WEST")
    assert altitude_at(-5.5, 5.0, LATITUDE) > 8.0
    assert altitude_at(-0.1, -45.0, LATITUDE) > 4.0
    assert lowest_altitude_on_slew(start, end, LATITUDE) < -1.2


def test_a_slew_that_leaves_the_horizon_is_judged_from_where_it_is_clear() -> None:
    """The low start is left out while the telescope rises, not otherwise."""
    parked = (-6.0, 0.0, "WEST")
    assert lowest_altitude_on_slew(parked, (-2.0, 40.0, "WEST"), LATITUDE) == pytest.approx(0.0, abs=0.01)
    rising = lowest_altitude_on_slew(parked, (-2.0, 40.0, "WEST"), LATITUDE, leaving_below_deg=2.0)
    assert rising >= 2.0
    sinking = lowest_altitude_on_slew(parked, (-0.1, -40.0, "WEST"), LATITUDE, leaving_below_deg=2.0)
    assert sinking < 0.0


@pytest.mark.parametrize("hour_angle", [7.664, 7.705, 7.707, 7.724])
def test_a_target_that_has_just_set_can_be_left_for_the_east(hour_angle: float) -> None:
    """The first hundredths of a degree down do not trap the telescope."""
    low_in_the_west = (hour_angle, 30.0, "EAST")
    lowest = lowest_altitude_on_slew(low_in_the_west, (-3.0, 40.0, "WEST"), LATITUDE, leaving_below_deg=2.0)
    assert lowest >= 2.0


def test_hour_angles_wrap_into_one_day() -> None:
    """25 hours is the same direction as 1 hour."""
    assert normalize_hour_angle(25.0) == pytest.approx(1.0)
    assert normalize_hour_angle(-13.0) == pytest.approx(11.0)
