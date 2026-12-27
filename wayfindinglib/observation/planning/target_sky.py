"""What the night's sky holds for each target: its altitudes and the Moon."""

import functools
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import numpy as np
from astropy import units
from astropy.coordinates import AltAz, SkyCoord, get_body, get_sun
from astropy.coordinates.erfa_astrom import ErfaAstromInterpolator, erfa_astrom
from astropy.time import Time

from wayfindinglib.astronomy.coordinate_transforms import earth_location
from wayfindinglib.observation.planning.run_times import SkySample

#: One step for the altitudes a day is looked at with, so that the times of the
#: cards, the runner and the plan sent to the telescope agree.
_STEP = timedelta(minutes=1)

CLOSE_MOON_DEG = 30.0
"""The Moon is close within this angle. In the usual model of a moonlit sky
(Krisciunas and Schaefer, 1991), the sky 30 degrees from the Moon is about 2.5
times as bright as 90 degrees away, and it brightens fast closer in."""

CLOSE_MOON_LIT = 0.5
"""A close Moon counts only when more of it than this is lit. A thinner Moon
gives under a tenth of the light of a full one."""


@dataclass
class TargetSky:
    """What the night's sky holds for one target, apart from its altitudes."""

    moon: list[tuple[datetime, float, float, float]] = field(default_factory=list)
    """Each step's time, Sun and target altitude, and distance to the Moon."""

    crossings: list[tuple[datetime, datetime]] = field(default_factory=list)
    """When it crosses the meridian, and when the mount then changes sides."""

    def flip_between(self, start: datetime, end: datetime) -> datetime | None:
        """Say when the mount changes sides while pictures are taken.

        Returns
        -------
        flip : `datetime` or `None`
            `None` when the pictures start after the meridian or end before
            the change.
        """
        return next((due for crossing, due in self.crossings if start < crossing and due < end), None)

    def moon_distance(self, start: datetime | None, end: datetime | None, floor_deg: float) -> float | None:
        """Give the distance to the Moon at the middle of the target's time.

        Parameters
        ----------
        start, end : `datetime` or `None`
            The expected time, when the target has one.
        floor_deg : `float`
            The lowest altitude it is taken at.

        Returns
        -------
        degrees : `float` or `None`
            `None` when it has no expected time and is never high enough in
            full darkness.
        """
        if start is not None and end is not None:
            middle = start + (end - start) / 2
            nearest = min(self.moon, key=lambda row: abs(row[0] - middle), default=None)
            return None if nearest is None else round(nearest[3])
        high = self._usable(floor_deg)
        return round(high[len(high) // 2][3]) if high else None

    def _usable(self, floor_deg: float) -> list[tuple[datetime, float, float, float]]:
        """Give the steps with the target high enough in full darkness.

        Returns
        -------
        rows : `list` [`tuple`]
            As in `moon`.
        """
        return [row for row in self.moon if row[1] <= -18.0 and row[2] >= floor_deg]

    def is_moon_close(
        self,
        start: datetime | None,
        end: datetime | None,
        floor_deg: float,
        lit_fraction: float,
        moon_up: list[tuple[datetime, datetime]],
    ) -> bool:
        """Say whether moonlight is likely to spoil the target's pictures.

        Parameters
        ----------
        start, end : `datetime` or `None`
            The expected time, when the target has one.
        floor_deg : `float`
            The lowest altitude it is taken at.
        lit_fraction : `float`
            The lit part of the Moon, from 0 to 1.
        moon_up : `list` [`tuple` [`datetime`, `datetime`]]
            When the Moon is above the horizon.

        Returns
        -------
        is_close : `bool`
            `True` within `CLOSE_MOON_DEG` of a Moon more than
            `CLOSE_MOON_LIT` lit that is up during the expected time or,
            without one, at some usable step.
        """
        distance = self.moon_distance(start, end, floor_deg)
        if distance is None or distance > CLOSE_MOON_DEG or lit_fraction <= CLOSE_MOON_LIT:
            return False
        if start is not None and end is not None:
            return any(rises < end and start < sets for rises, sets in moon_up)
        return any(rises <= row[0] <= sets for row in self._usable(floor_deg) for rises, sets in moon_up)


@functools.lru_cache(maxsize=2)
def _night_bodies(latitude: float, longitude: float, elevation: float, noon: datetime) -> tuple:
    """Work out the Sun and the Moon over a day, which all targets share.

    Returns
    -------
    bodies : `tuple`
        The minutes of the day, their moments, the times, the site, the Sun's
        altitude at each, and the Moon and Sun every tenth minute.
    """
    minutes = np.arange(timedelta(days=1) // _STEP + 1)
    moments = tuple(noon + _STEP * int(minute) for minute in minutes)
    times = Time(noon) + minutes * _STEP.total_seconds() * units.s
    location = earth_location(latitude, longitude, elevation)
    with erfa_astrom.set(ErfaAstromInterpolator(3600.0 * units.s)):
        # The Sun and the Moon move smoothly: every tenth minute is enough.
        frame = AltAz(obstime=times[::10], location=location)
        sun_tenth = get_sun(times[::10]).transform_to(frame).alt.deg
        moon = get_body("moon", times[::10], location).transform_to(frame)
    sun = np.interp(minutes, minutes[::10], sun_tenth)
    return minutes, moments, times, location, sun, sun_tenth, moon


def night_sky(
    positions: Sequence[tuple[float, float]], site: dict[str, float], noon: datetime
) -> tuple[list[list[SkySample]], list[list[tuple[datetime, float, float, float]]]]:
    """Work out where each position stands over a day.

    Parameters
    ----------
    positions : `~collections.abc.Sequence` [`tuple` [`float`, `float`]]
        Right ascension and declination of each, in degrees.
    site : `dict` [`str`, `float`]
        ``latitude``, ``longitude`` and ``elevation``.
    noon : `datetime`
        The start of the day.

    Returns
    -------
    samples : `list` [`list` [`SkySample`]]
        For each position, the altitudes of the Sun and of it, a minute apart.
    moons : `list` [`list` [`tuple`]]
        For each position, every tenth minute: the time, the Sun's and its
        altitude, and its distance to the Moon, as `TargetSky.moon` holds.
    """
    if not positions:
        return [], []
    _minutes, moments, times, location, sun, sun_tenth, moon = _night_bodies(
        site["latitude"], site["longitude"], site.get("elevation", 0.0), noon
    )
    ra, dec = np.asarray(positions, dtype=float).T
    with erfa_astrom.set(ErfaAstromInterpolator(3600.0 * units.s)):
        coordinates = SkyCoord(ra[:, None] * units.deg, dec[:, None] * units.deg)
        altaz = coordinates.transform_to(AltAz(obstime=times, location=location))
    altitudes = np.atleast_2d(altaz.alt.deg)
    separations = np.atleast_2d(altaz[:, ::10].separation(moon).deg)
    samples = [
        [
            SkySample(moment, float(sun_deg), float(target_deg))
            for moment, sun_deg, target_deg in zip(moments, sun, row, strict=True)
        ]
        for row in altitudes
    ]
    moons = [
        [
            (moment, float(np.round(sun_deg)), float(np.round(target_deg, 1)), float(np.round(separation)))
            for moment, sun_deg, target_deg, separation in zip(
                moments[::10], sun_tenth, row[::10], apart, strict=True
            )
        ]
        for row, apart in zip(altitudes, separations, strict=True)
    ]
    return samples, moons
