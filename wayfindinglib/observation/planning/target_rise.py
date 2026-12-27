"""Say how high a target must stand, and when it first does.

The runners of a night and the plan files sent to the telescope take their
limit and their time from here, so that they agree.
"""

from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from typing import Any

import numpy as np
from astropy import units
from astropy.coordinates import AltAz, SkyCoord
from astropy.time import Time

from wayfindinglib.astronomy.coordinate_transforms import earth_location

#: Time between the altitudes worked out. A crossing between two of them is
#: found by a straight line, which is well within a minute of the real curve.
_STEP = timedelta(minutes=1)


def lowest_altitude_deg(own_deg: Iterable[float | None], telescope: Any) -> float:
    """Give the altitude a target must be above to be photographed.

    Parameters
    ----------
    own_deg : `~collections.abc.Iterable` [`float` or `None`]
        The minimum altitudes set on the observations of the target.
    telescope : `Telescope` or `None`
        The telescope in use. Its minimum counts while its altitude limits
        are on.

    Returns
    -------
    altitude_deg : `float`
        The higher of the limits set, or the horizon when none is.
    """
    limits = [value for value in own_deg if value is not None]
    if telescope is not None and telescope.altitude_limits_enabled:
        limits.append(telescope.min_altitude_deg)
    return float(max(limits, default=0.0))


def first_time_within(
    ra_deg: float,
    dec_deg: float,
    site: Mapping[str, float],
    floor_deg: float,
    after: datetime,
    ceiling_deg: float = 90.0,
) -> datetime | None:
    """Find when a position is first within the altitude limits.

    Parameters
    ----------
    ra_deg, dec_deg : `float`
        The position.
    site : `~collections.abc.Mapping`
        ``latitude``, ``longitude`` and ``elevation``.
    floor_deg : `float`
        The lowest altitude allowed.
    after : `datetime`
        The moment from which it counts.
    ceiling_deg : `float`, optional
        The highest altitude allowed.

    Returns
    -------
    moment : `datetime` or `None`
        `after` itself when it is within them then, else when it first comes
        within them, or `None` when it does not in the next day.
    """
    steps = np.arange(timedelta(days=1) // _STEP + 1)
    times = Time(after) + steps * _STEP.total_seconds() * units.s
    location = earth_location(site["latitude"], site["longitude"], site.get("elevation", 0.0))
    position = SkyCoord(ra=ra_deg * units.deg, dec=dec_deg * units.deg)
    altitude = position.transform_to(AltAz(obstime=times, location=location)).alt.deg
    within = np.flatnonzero((altitude >= floor_deg) & (altitude <= ceiling_deg))
    if within.size == 0:
        return None
    index = int(within[0])
    if index == 0:
        return after
    low, high = altitude[index - 1], altitude[index]
    limit = floor_deg if low < floor_deg else ceiling_deg
    return after + _STEP * (index - 1 + float((limit - low) / (high - low)))
