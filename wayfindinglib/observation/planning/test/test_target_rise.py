"""Tests for the lowest altitude and the moment a target first stands there.

The rise times are compared with a search of their own, second by second,
with Astropy at a made-up site.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pytest
from astropy import units
from astropy.coordinates import AltAz, EarthLocation, SkyCoord
from astropy.time import Time

from wayfindinglib.observation.planning.target_rise import first_time_within, lowest_altitude_deg

SITE = {"latitude": 40.0, "longitude": -105.0, "elevation": 0.0}
NOW = datetime(2026, 12, 26, 1, 0, tzinfo=UTC)


def _expected(ra_deg: float, dec_deg: float, floor_deg: float) -> datetime | None:
    """Search the next day second by second.

    Returns
    -------
    moment : `datetime` or `None`
        The first second at or above the altitude.
    """
    seconds = np.arange(0, 86401)
    frame = AltAz(
        obstime=Time(NOW) + seconds * units.s,
        location=EarthLocation(lat=40.0 * units.deg, lon=-105.0 * units.deg),
    )
    altitude = SkyCoord(ra_deg * units.deg, dec_deg * units.deg).transform_to(frame).alt.deg
    above = np.flatnonzero(altitude >= floor_deg)
    return None if above.size == 0 else NOW + timedelta(seconds=int(above[0]))


@pytest.mark.parametrize("floor_deg", [10.0, 20.0, 30.0])
@pytest.mark.parametrize(
    ("ra_deg", "dec_deg"),
    [
        (150.0, 20.0),  # rising in the east
        (114.0, -16.7),  # a southern one that rises late
        (30.0, 75.0),  # near the pole, up all day or nearly
        (330.0, 0.0),  # setting in the west
    ],
    ids=["rising", "south", "polar", "setting"],
)
def test_the_moment_is_right_to_a_minute(ra_deg: float, dec_deg: float, floor_deg: float) -> None:
    """Above it now is now; else when it gets there."""
    found = first_time_within(ra_deg, dec_deg, SITE, floor_deg, NOW)
    expected = _expected(ra_deg, dec_deg, floor_deg)

    assert found is not None
    assert expected is not None
    assert abs((found - expected).total_seconds()) < 60.0


def test_one_that_never_gets_there_has_no_moment() -> None:
    """A far southern target stays below the horizon."""
    assert first_time_within(100.0, -70.0, SITE, 10.0, NOW) is None


def test_the_moment_does_not_move_as_the_clock_runs() -> None:
    """An hour later it is still the same time of day."""
    first = first_time_within(150.0, 20.0, SITE, 30.0, NOW)
    for minutes in range(5, 61, 5):
        later = first_time_within(150.0, 20.0, SITE, 30.0, NOW + timedelta(minutes=minutes))
        assert abs((later - first).total_seconds()) < 2.0


@pytest.mark.parametrize(
    ("own", "telescope_min", "is_on", "expected"),
    [
        ((None,), 20.0, True, 20.0),
        ((35.0, None, 25.0), 20.0, True, 35.0),
        ((15.0,), 20.0, True, 20.0),
        ((15.0,), 20.0, False, 15.0),
        ((None,), 20.0, False, 0.0),
    ],
)
def test_the_higher_limit_set_counts(
    own: tuple[float | None, ...], telescope_min: float, is_on: bool, expected: float
) -> None:
    """With neither set it is the horizon."""
    telescope = SimpleNamespace(altitude_limits_enabled=is_on, min_altitude_deg=telescope_min)
    assert lowest_altitude_deg(own, telescope) == pytest.approx(expected)
    if not is_on:
        assert lowest_altitude_deg(own, None) == pytest.approx(expected)
