"""Purpose: Where a target and the Moon stand in the sky at a time.

Description: `sky_geometry` finds the altitude and airmass of a target, and
the altitude, distance and lit fraction of the Moon. The sky model and the
focus drift use them. The functions are pure: the caller passes the times,
positions and site in.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np
from astropy import units as u
from astropy.coordinates import AltAz, SkyCoord, get_body, get_sun
from astropy.time import Time
from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from wayfindinglib.astronomy.coordinate_transforms import (
    earth_location,
)

_MODEL_CONFIG = ConfigDict(populate_by_name=True, alias_generator=to_camel)

KASTEN_YOUNG_OFFSET_DEG = 6.07995
KASTEN_YOUNG_SCALE = 0.50572
KASTEN_YOUNG_POWER = -1.6364
"""Constants of the Kasten and Young (1989, Applied Optics 28, 4735) airmass
formula ``X = 1 / (sin(h) + 0.50572 (h + 6.07995)^-1.6364)`` with the altitude
h in degrees. It stays accurate to the horizon, unlike the plain ``1 /
sin(h)``. Published values."""


class SkyGeometry(BaseModel):
    """Where a target and the Moon are at the time of a frame.

    Parameters
    ----------
    epoch_seconds : `float`
        The time, in seconds since the Unix epoch.
    altitude_deg : `float`
        The target's altitude, in degrees.
    airmass : `float` or `None`
        The airmass (Kasten and Young). ``None`` when the target is below
        the horizon.
    moon_altitude_deg : `float`
        The Moon's altitude, in degrees (it can be negative).
    moon_separation_deg : `float`
        The angle between the target and the Moon, in degrees.
    moon_illumination_fraction : `float`
        The lit fraction of the Moon's disc, from 0 to 1. Found from the
        Moon-Sun angle as seen from Earth, ``(1 - cos(elongation)) / 2``,
        which differs from the exact value by under 1 percent.
    """

    model_config = _MODEL_CONFIG

    epoch_seconds: float
    altitude_deg: float
    airmass: float | None = None
    moon_altitude_deg: float
    moon_separation_deg: float
    moon_illumination_fraction: float = Field(ge=0.0, le=1.0)


def airmass_from_altitude(altitude_deg: float) -> float | None:
    """Give the airmass at an altitude (Kasten and Young, 1989).

    Parameters
    ----------
    altitude_deg : `float`
        The altitude above the horizon, in degrees.

    Returns
    -------
    airmass : `float` or `None`
        The airmass, 1 at the zenith. ``None`` at or below the horizon.
    """
    if altitude_deg <= 0.0:
        return None
    sine = math.sin(math.radians(altitude_deg))
    airmass = 1.0 / (
        sine + KASTEN_YOUNG_SCALE * (altitude_deg + KASTEN_YOUNG_OFFSET_DEG) ** KASTEN_YOUNG_POWER
    )
    # The fitted formula gives 0.9997 at the zenith, where the airmass is
    # 1 by definition.
    return max(1.0, airmass)


def sky_geometry(
    epoch_seconds: Sequence[float],
    ra_deg: Sequence[float],
    dec_deg: Sequence[float],
    latitude_deg: float,
    longitude_deg: float,
    elevation_m: float,
) -> list[SkyGeometry]:
    """Find the target's and the Moon's place in the sky at several times.

    Parameters
    ----------
    epoch_seconds : `Sequence` [`float`]
        The times, in seconds since the Unix epoch (UTC).
    ra_deg, dec_deg : `Sequence` [`float`]
        The target's ICRS position at each time, in degrees. The same length
        as `epoch_seconds`.
    latitude_deg, longitude_deg, elevation_m : `float`
        The observing site (take them from `SiteProfile`).

    Returns
    -------
    geometry : `list` [`SkyGeometry`]
        One per time, in order. The Moon is the topocentric Moon from
        astropy's built-in ephemeris, which needs no download.

    Raises
    ------
    ValueError
        If the three sequences differ in length.
    """
    if not (len(epoch_seconds) == len(ra_deg) == len(dec_deg)):
        raise ValueError("epoch_seconds, ra_deg and dec_deg must have the same length.")
    if len(epoch_seconds) == 0:
        return []
    location = earth_location(latitude_deg, longitude_deg, elevation_m)
    times = Time(np.asarray(epoch_seconds, dtype=float), format="unix", scale="utc")
    target = SkyCoord(ra=np.asarray(ra_deg) * u.deg, dec=np.asarray(dec_deg) * u.deg, frame="icrs")
    frame = AltAz(obstime=times, location=location)
    target_altaz = target.transform_to(frame)
    target_altitude = target_altaz.alt.deg
    moon_altaz = get_body("moon", times, location).transform_to(frame)
    moon_altitude = moon_altaz.alt.deg
    # Both in one horizontal frame, so the angle is the topocentric one.
    separation = target_altaz.separation(moon_altaz).deg
    moon_geocentric = get_body("moon", times)
    sun = get_sun(times)
    elongation = moon_geocentric.separation(sun).rad
    illumination = (1.0 - np.cos(elongation)) / 2.0
    return [
        SkyGeometry(
            epoch_seconds=float(epoch_seconds[index]),
            altitude_deg=float(target_altitude[index]),
            airmass=airmass_from_altitude(float(target_altitude[index])),
            moon_altitude_deg=float(moon_altitude[index]),
            moon_separation_deg=float(separation[index]),
            moon_illumination_fraction=float(min(1.0, max(0.0, illumination[index]))),
        )
        for index in range(len(epoch_seconds))
    ]
