"""Purpose: Tests of the zone around the Sun.

Description: The clock and the site are made up, so nothing depends on the
hour a test runs or on where.
"""

import pytest
from astropy.time import Time

from wayfindinglib.astronomy.coordinate_transforms import earth_location
from wayfindinglib.astronomy.pointing_limits import angle_between_deg, closest_approach_on_slew
from wayfindinglib.astronomy.solar_system import body_position
from wayfindinglib.astronomy.sun_zone import sun_direction, too_near_sun

SITE = {"latitude": 48.0, "longitude": 11.0, "elevation": 500.0}
NOON = Time("2026-06-21T11:18:00")
MIDNIGHT = Time("2026-06-21T23:18:00")


def sun_at_noon() -> tuple[float, float]:
    """Give the Sun's catalog position at noon.

    Returns
    -------
    ra_deg, dec_deg : `tuple` [`float`, `float`]
        In degrees.
    """
    sun = body_position("sun", earth_location(48.0, 11.0, 500.0), NOON)
    return sun.ra_deg, sun.dec_deg


def test_angles_between_directions() -> None:
    """Known angles, one of them across the pole."""
    assert angle_between_deg((0.0, 0.0), (6.0, 0.0)) == pytest.approx(90.0)
    assert angle_between_deg((3.0, 80.0), (-9.0, 80.0)) == pytest.approx(20.0)
    assert angle_between_deg((3.0, 80.0), (3.0, 100.0)) == pytest.approx(20.0)
    assert angle_between_deg((1.0, 20.0), (1.0, 20.0)) == pytest.approx(0.0, abs=1e-6)


def test_a_slew_passes_a_place_between_its_ends() -> None:
    """Straight along the equator, over a place in the middle."""
    start, end = (-4.0, 0.0, "WEST"), (-1.0, 0.0, "WEST")
    assert closest_approach_on_slew(start, end, (-2.5, 0.0)) == pytest.approx(0.0, abs=0.3)
    assert closest_approach_on_slew(start, end, (-2.5, 20.0)) == pytest.approx(20.0, abs=0.1)


def test_a_slew_may_leave_a_place_but_not_cross_it() -> None:
    """It starts 5 degrees away. One way leads off, the other across."""
    start, place = (-3.0, 0.0, "WEST"), (-3.0 + 5.0 / 15.0, 0.0)
    away, across = (-5.0, 0.0, "WEST"), (-1.0, 0.0, "WEST")
    assert closest_approach_on_slew(start, away, place, leaving_within_deg=10.0) >= 10.0
    assert closest_approach_on_slew(start, across, place, leaving_within_deg=10.0) < 1.0


def test_there_is_no_direction_while_the_sun_is_down() -> None:
    """At midnight nothing has to be avoided."""
    noon = sun_direction(SITE, NOON)
    assert noon is not None
    assert noon == pytest.approx((0.0, 23.44), abs=0.02)
    assert sun_direction(SITE, MIDNIGHT) is None


@pytest.mark.parametrize(("away_deg", "is_near"), [(0.0, True), (9.5, True), (10.5, False)])
def test_a_target_near_the_sun(away_deg: float, is_near: bool) -> None:
    """The limit is 10 degrees, by day only."""
    ra_deg, dec_deg = sun_at_noon()
    assert too_near_sun(ra_deg, dec_deg + away_deg, SITE, NOON) is is_near
    assert too_near_sun(ra_deg, dec_deg + away_deg, SITE, MIDNIGHT) is False


def test_the_way_to_a_target_counts() -> None:
    """Both ends are far away, but the Sun is between them."""
    ra_deg, dec_deg = sun_at_noon()
    # Five hours and one hour before the meridian, the Sun three hours.
    morning = Time("2026-06-21T08:18:00")
    start, end = (ra_deg + 30.0, dec_deg), (ra_deg - 30.0, dec_deg)
    assert too_near_sun(*end, SITE, morning) is False
    assert too_near_sun(*end, SITE, morning, *start) is True
    assert too_near_sun(end[0], 80.0, SITE, morning, start[0], 80.0) is False


def test_leaving_the_sun_is_allowed() -> None:
    """After a look at the Sun the telescope has to get away."""
    ra_deg, dec_deg = sun_at_noon()
    morning = Time("2026-06-21T08:18:00")
    assert too_near_sun(ra_deg - 40.0, dec_deg + 20.0, SITE, morning, ra_deg, dec_deg) is False
