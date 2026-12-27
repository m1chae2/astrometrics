"""Purpose: Say which targets of a night come too close to the Sun.

Description: The plan's forecast and a start both ask this, so it sits where
planning and execution may use it. Where a target is, and how near the Sun is
too near, come from `wayfindinglib.astronomy`. A Sun, Moon or planet has no
stored position: it is where it stands at the moment asked about.
"""

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any, NamedTuple

from astropy.time import Time

from astrometricslib.exceptions import InvalidArgumentError
from wayfindinglib.astronomy.coordinate_transforms import earth_location
from wayfindinglib.astronomy.solar_system import body_position, is_lost_body
from wayfindinglib.astronomy.sun_zone import too_near_sun

__all__ = ["Visit", "body_direction", "targets_near_sun"]


class Visit(NamedTuple):
    """One stay on a target, in the order of the night."""

    target_id: str
    duration_s: float
    """How long its pictures take."""
    start_at: datetime | None = None
    """The set start, if it has one."""


def body_direction(site: Mapping[str, float], target_id: str, moment: datetime) -> tuple[float, float] | None:
    """Give where the Sun, the Moon or a planet stands.

    Parameters
    ----------
    site : `~collections.abc.Mapping`
        ``latitude``, ``longitude`` and ``elevation``.
    target_id : `str`
        The target's name.
    moment : `datetime`
        An aware time.

    Returns
    -------
    position : `tuple` [`float`, `float`] or `None`
        Right ascension and declination in ICRS degrees; `None` for a name
        that is no body of the solar system.
    """
    location = earth_location(site["latitude"], site["longitude"], site.get("elevation", 0.0))
    try:
        body = body_position(target_id, location, Time(moment))
    except InvalidArgumentError:
        return None
    return body.ra_deg, body.dec_deg


def targets_near_sun(
    astrometrics: Any,
    site: Mapping[str, float] | None,
    visits: Sequence[Visit],
    now: datetime,
    mount_at: tuple[float, float] | None = None,
) -> list[str]:
    """List the targets that are near the Sun, or whose way there is.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library, for a target's stored position.
    site : `~collections.abc.Mapping` or `None`
        The telescope's place. Without it nothing is listed.
    visits : `~collections.abc.Sequence` [`Visit`]
        The night's visits, in order, taken one after another from now.
    now : `datetime`
        An aware time.
    mount_at : `tuple` [`float`, `float`], optional
        Where the mount points, in ICRS degrees, for the first way.

    Returns
    -------
    target_ids : `list` [`str`]
        The targets, each once, in order.
    """
    if site is None:
        return []
    near: list[str] = []
    free_at, place = now, mount_at
    for visit in visits:
        start = max(free_at, visit.start_at or free_at)
        end = start + timedelta(seconds=visit.duration_s)
        position = body_direction(site, visit.target_id, start)
        if position is None and is_lost_body(visit.target_id):
            # It is left out of the night: its stored position is an old one.
            continue
        if position is None:
            target = astrometrics.targets.get(visit.target_id)
            sky = getattr(target, "sky", None)
            if sky is None:
                continue
            position = (float(sky.ra.deg), float(sky.dec.deg))
        from_ra, from_dec = place or (None, None)
        is_near = too_near_sun(*position, site, start, from_ra, from_dec) or too_near_sun(
            *position, site, end
        )
        if is_near and visit.target_id not in near:
            near.append(visit.target_id)
        free_at, place = end, position
    return near
