"""Purpose: Tests of the positions of the Sun, the Moon and the planets.

Description: The clock and the site are made up, so nothing depends on the
hour a test runs or on where.
"""

import pytest
from astropy.time import Time

from astrometricslib.exceptions import InvalidArgumentError
from wayfindinglib.astronomy.coordinate_transforms import earth_location, icrs_to_current_epoch
from wayfindinglib.astronomy.solar_position import solar_altitude_deg
from wayfindinglib.astronomy.solar_system import body_position, is_body, is_lost_body

SITE = earth_location(48.0, 11.0, 500.0)
JUNE_NOON = Time("2026-06-21T11:18:00")
"""The longest day, when the Sun stands due south at 11 degrees east."""


def test_the_sun_on_the_longest_day() -> None:
    """Its declination is 23.44 degrees, and 90 - 48 + 23.44 its height."""
    sun = body_position("Sun", SITE, JUNE_NOON)
    assert sun.current_dec_deg == pytest.approx(23.44, abs=0.01)
    assert sun.hour_angle_deg == pytest.approx(0.0, abs=0.2)
    assert sun.altitude_deg == pytest.approx(65.44, abs=0.02)
    assert sun.azimuth_deg == pytest.approx(180.0, abs=0.5)
    assert sun.altitude_deg == pytest.approx(solar_altitude_deg(SITE, JUNE_NOON), abs=0.01)


def test_the_catalog_position_leads_back_to_the_same_direction() -> None:
    """A slew takes the one and sends the other."""
    moon = body_position("moon", SITE, JUNE_NOON)
    ra_deg, dec_deg = icrs_to_current_epoch(moon.ra_deg, moon.dec_deg, JUNE_NOON)
    assert (ra_deg, dec_deg) == pytest.approx((moon.current_ra_deg, moon.current_dec_deg), abs=1e-4)


def test_the_moon_is_seen_from_the_site() -> None:
    """From the other end of the Earth it stands beside other stars."""
    here = body_position("Moon", SITE, JUNE_NOON)
    there = body_position("Moon", earth_location(-48.0, 11.0, 500.0), JUNE_NOON)
    assert abs(here.dec_deg - there.dec_deg) > 0.5


@pytest.mark.parametrize("name", ["mars", "VENUS", " Neptune "])
def test_planets_are_known_in_any_case(name: str) -> None:
    """The name is compared without capitals and spaces around it."""
    assert is_body(name)
    assert -30.0 < body_position(name, SITE, JUNE_NOON).dec_deg < 30.0


@pytest.mark.parametrize("name", ["Earth", "Pluto", "M 57", ""])
def test_other_names_are_refused(name: str) -> None:
    """The built-in ephemeris has no position for them."""
    assert not is_body(name)
    with pytest.raises(InvalidArgumentError):
        body_position(name, SITE, JUNE_NOON)


@pytest.mark.parametrize(
    ("name", "is_lost"),
    [("Pluto", True), ("ceres", True), ("C 2022 E3 ZTF", True), ("Mars", False), ("M 57", False)],
)
def test_moving_bodies_without_a_position_are_named(name: str, is_lost: bool) -> None:
    """A place stored for one is that of an old picture."""
    assert is_lost_body(name) is is_lost
