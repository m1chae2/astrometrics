"""Tests for `altitude_windows`: when objects come within and leave the limits.

Every crossing is checked against an independent astropy calculation, which
samples each object's altitude every 10 seconds with no interpolation.
"""

from collections.abc import Callable
from datetime import datetime

import numpy as np
import pytest
from astropy import units as u
from astropy.coordinates import AltAz, EarthLocation, SkyCoord
from astropy.time import Time

from wayfindinglib.tasks.planning_tasks.visibility_tasks import altitude_windows

SITE = EarthLocation(lat=40.0 * u.deg, lon=-105.0 * u.deg, height=1500 * u.m)
START = Time("2026-12-24T02:00:00", scale="utc")
TOLERANCE_SECONDS = 60.0

Floor = Callable[[np.ndarray], np.ndarray]


def _position(hours_to_transit: float, dec_deg: float, start: Time = START) -> SkyCoord:
    """Make a position that crosses the meridian the given hours after start.

    Returns
    -------
    position : `astropy.coordinates.SkyCoord`
        A one-element array of positions.
    """
    sidereal = start.sidereal_time("apparent", longitude=SITE.lon).deg
    return SkyCoord([(sidereal + 15.0 * hours_to_transit) % 360] * u.deg, [dec_deg] * u.deg)


def _reference(
    position: SkyCoord, start: Time, floor: Floor, ceiling_deg: float
) -> tuple[float | None, float | None]:
    """Work out the window the slow and independent way.

    Returns
    -------
    window : `tuple`
        The Unix times of coming in and of leaving, `None` as in the code.
    """
    seconds = np.arange(0.0, 86400.0 + 1.0, 10.0)
    altaz = position[0].transform_to(AltAz(obstime=start + seconds * u.s, location=SITE))
    within = (altaz.alt.deg >= floor(altaz.az.deg)) & (altaz.alt.deg <= ceiling_deg)
    steps = np.flatnonzero(within[1:] != within[:-1]) + 1
    times = [start.unix + seconds[step] for step in steps]
    if within[0]:
        return None, times[0] if times else None
    return (times[0] if times else None), (times[1] if len(times) > 1 else None)


def _flat(minimum_deg: float) -> Floor:
    """Make a floor that is the same at every azimuth.

    Returns
    -------
    floor : `~collections.abc.Callable`
        The floor.
    """
    return lambda azimuth: np.full(np.shape(azimuth), minimum_deg)


def _zone(azimuth: np.ndarray) -> np.ndarray:
    """Give a floor of 10 degrees with a 45 degree wall from 90 to 200.

    Returns
    -------
    floor : `numpy.ndarray`
        The floor at each azimuth.
    """
    return np.where((azimuth >= 90) & (azimuth <= 200), 45.0, 10.0)


def _assert_matches(window: tuple[datetime | None, datetime | None], reference: tuple) -> None:
    """Check both moments, to the tolerance, in UTC."""
    for moment, expected in zip(window, reference, strict=True):
        if expected is None:
            assert moment is None
        else:
            assert moment.utcoffset().total_seconds() == 0
            assert moment.timestamp() == pytest.approx(expected, abs=TOLERANCE_SECONDS)


@pytest.mark.parametrize(
    ("hours", "dec_deg", "floor", "ceiling"),
    [
        (0.0, 20.0, _flat(30.0), 90.0),  # within now, leaves west
        (5.0, 20.0, _flat(30.0), 90.0),  # comes later, then leaves
        (-6.0, 0.0, _flat(30.0), 90.0),  # set, comes back tomorrow
        (2.0, 45.0, _flat(30.0), 80.0),  # through a maximum near the zenith
        (0.0, 40.0, _flat(30.0), 85.0),  # above the maximum now
        (3.0, 40.0, _flat(0.0), 89.0),  # a short pass above the maximum
        (6.0, 75.0, _flat(40.0), 90.0),  # circumpolar, dipping below the minimum
        (4.0, 10.0, _zone, 90.0),  # a horizon zone on the rising side
        (-2.0, 10.0, _zone, 90.0),
        (4.0, 30.0, _flat(0.0), 90.0),  # limits off
    ],
)
def test_crossings_match_an_independent_calculation(
    hours: float, dec_deg: float, floor: Floor, ceiling: float
) -> None:
    """Each kind of target and limit agrees with the 10 second calculation."""
    position = _position(hours, dec_deg)
    [window] = altitude_windows(position, SITE, START, floor, ceiling)
    _assert_matches(window, _reference(position, START, floor, ceiling))


def test_many_objects_agree_and_keep_their_order() -> None:
    """Objects worked out together match one by one."""
    positions = SkyCoord([10.0, 90.0, 170.0, 250.0, 330.0] * u.deg, [-10.0, 5.0, 40.0, 60.0, 85.0] * u.deg)
    windows = altitude_windows(positions, SITE, START, _flat(30.0), 85.0)
    for index, window in enumerate(windows):
        _assert_matches(window, _reference(positions[[index]], START, _flat(30.0), 85.0))


@pytest.mark.parametrize(
    ("dec_deg", "minimum_deg"),
    [
        (80.0, 30.0),  # circumpolar, always above the minimum
        (80.0, 60.0),  # circumpolar, always below the minimum
        (-60.0, 0.0),  # never rises
    ],
)
def test_no_change_in_24_hours_gives_no_times(dec_deg: float, minimum_deg: float) -> None:
    """Always within and never within both leave the two times empty."""
    [window] = altitude_windows(_position(3.0, dec_deg), SITE, START, _flat(minimum_deg), 90.0)
    assert window == (None, None)


def test_a_crossing_after_midnight_is_on_the_next_day() -> None:
    """A search begun before midnight UTC gives tomorrow's date."""
    start = Time("2026-12-23T23:30:00", scale="utc")
    position = _position(2.0, 0.0, start)
    [(coming, leaving)] = altitude_windows(position, SITE, start, _flat(30.0), 90.0)
    _assert_matches((coming, leaving), _reference(position, start, _flat(30.0), 90.0))
    assert leaving.date().isoformat() == "2026-12-24"
