"""Purpose: Keep the telescope away from the Sun.

Description: Without a solar filter, sunlight through a telescope destroys
the camera and blinds an eye at once. So there is a zone around the Sun that
the telescope enters only with a filter. The zone counts while the Sun is
above the horizon.

The check that guards the mount (`drivers.indi.motion_gate`) and the code that
leaves targets out of a plan for Ekos both use this module, so they give the
same answers. Ekos's own slews do not pass the check of the mount, and
`too_near_sun` is what stands in for it.
"""

from datetime import datetime

from astropy.time import Time

from astrometricslib.parameters import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
    WhenMissing,
    resolve_parameter,
)
from wayfindinglib.astronomy.coordinate_transforms import (
    earth_location,
    hour_angle_deg,
    icrs_to_current_epoch,
)
from wayfindinglib.astronomy.pointing_limits import angle_between_deg, closest_approach_on_slew
from wayfindinglib.astronomy.solar_system import body_position

__all__ = ["SUN_ZONE_DEG", "sun_direction", "too_near_sun"]

SUN_ZONE_DEG = TunedParameter(
    name="wayfinding.sun_zone_deg",
    default=10.0,
    unit="degrees",
    description="How close to the Sun the telescope may point without a confirmed solar filter.",
    role=ParameterRole.HARDWARE_LIMIT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    when_missing=WhenMissing.REFUSE,
)
"""How close to the Sun the telescope may point without a solar filter.

Design estimate, an error budget. On 3 October 2026 the telescope pointed 5.3
degrees away from where the mount said, because it was not at its home mark
when it was switched on. The guide telescope has a field of its own, about 2
degrees to each corner, and is not aimed exactly along the main one. The rest
is for the way the mount goes on while it stops. No setting lowers it."""

SUN_IS_DOWN_DEG = -0.9
"""The Sun's altitude below which no part of it can be seen. The air lifts it
by 0.57 degrees at the horizon, and its radius is 0.27."""

_KEPT_SIDE_HOURS = 2.0 / 3.0
"""Just past the meridian a mount may still be on the side it came from."""


def sun_direction(site: dict[str, float], moment: datetime | Time) -> tuple[float, float] | None:
    """Give the direction of the Sun while it is above the horizon.

    Parameters
    ----------
    site : `dict` [`str`, `float`]
        ``latitude``, ``longitude`` and ``elevation``.
    moment : `~datetime.datetime` or `Time`
        The time.

    Returns
    -------
    direction : `tuple` [`float`, `float`] or `None`
        Hour angle in hours and declination in degrees, both in the frame of
        the date. `None` while the Sun is down.
    """
    location = earth_location(site["latitude"], site["longitude"], site["elevation"])
    sun = body_position("sun", location, Time(moment))
    if sun.altitude_deg < SUN_IS_DOWN_DEG:
        return None
    return sun.hour_angle_deg / 15.0, sun.current_dec_deg


def too_near_sun(
    ra_deg: float,
    dec_deg: float,
    site: dict[str, float],
    moment: datetime | Time,
    from_ra_deg: float | None = None,
    from_dec_deg: float | None = None,
) -> bool:
    """Say whether a target, or the way to it, comes too close to the Sun.

    The mount chooses its side of the pier and the speed of its axes, so the
    way is worked out as for a German mount with its counterweight down, at
    several speeds. Just past the meridian it may still start from the other
    side, and both are checked.

    Parameters
    ----------
    ra_deg, dec_deg : `float`
        The target (ICRS), in degrees.
    site : `dict` [`str`, `float`]
        ``latitude``, ``longitude`` and ``elevation``.
    moment : `~datetime.datetime` or `Time`
        When the telescope is there, or slews. A target that is followed for
        hours keeps its distance from the Sun to a small part of a degree, but
        the Sun may rise meanwhile: ask for the end as well.
    from_ra_deg, from_dec_deg : `float`, optional
        Where the slew starts (ICRS), in degrees. Without them only the target
        is checked.

    Returns
    -------
    is_too_near : `bool`
        `False` while the Sun is down.
    """
    sun = sun_direction(site, moment)
    if sun is None:
        return False
    zone = float(resolve_parameter(SUN_ZONE_DEG).value)
    when = Time(moment)
    location = earth_location(site["latitude"], site["longitude"], site["elevation"])

    def direction(ra: float, dec: float) -> tuple[float, float]:
        """Turn a catalog position into a direction at this moment.

        Returns
        -------
        direction : `tuple` [`float`, `float`]
            Hour angle in hours and declination in degrees.
        """
        current_ra, current_dec = icrs_to_current_epoch(ra, dec, when)
        return hour_angle_deg(current_ra, location, when) / 15.0, current_dec

    target = direction(ra_deg, dec_deg)
    if angle_between_deg(target, sun) < zone:
        return True
    if from_ra_deg is None or from_dec_deg is None:
        return False
    start = direction(from_ra_deg, from_dec_deg)
    start_sides = {"WEST" if start[0] < 0.0 else "EAST"}
    if 0.0 <= start[0] <= _KEPT_SIDE_HOURS:
        start_sides.add("WEST")
    end = (*target, "WEST" if target[0] < 0.0 else "EAST")
    return any(
        closest_approach_on_slew((*start, side), end, sun, leaving_within_deg=zone) < zone
        for side in start_sides
    )
