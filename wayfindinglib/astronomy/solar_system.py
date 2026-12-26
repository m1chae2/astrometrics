"""Purpose: Where the Sun, the Moon and the planets stand.

Description: These bodies move against the stars, so no catalog holds their
positions. `body_position` works one out for a moment and a site with
Astropy's built-in ephemeris (a table of orbits), which needs no download. It
is accurate to well under an arcminute, except that the Moon can be off by
a few arcminutes.

The position is the one seen from the site itself. From two places on the
Earth the Moon can appear a degree apart.
"""

from dataclasses import dataclass

import astropy.units as u
from astropy.coordinates import TETE, AltAz, EarthLocation, get_body, solar_system_ephemeris
from astropy.time import Time

from astrometricslib import Target
from astrometricslib.exceptions import InvalidArgumentError
from wayfindinglib.astronomy.coordinate_transforms import current_epoch_to_icrs, hour_angle_deg

__all__ = ["BodyPosition", "body_position", "is_body", "is_lost_body"]

_EPHEMERIS = "builtin"
_NOT_A_TARGET = frozenset({"earth", "earth-moon-barycenter"})


@dataclass(frozen=True)
class BodyPosition:
    """A body of the solar system in the sky at one moment.

    Attributes
    ----------
    ra_deg, dec_deg : `float`
        The direction as a star at that place would have it in a catalog
        (ICRS), in degrees. This is what a slew to a target takes.
    current_ra_deg, current_dec_deg : `float`
        The same direction in the frame of the date, which a mount reports.
    hour_angle_deg : `float`
        Degrees past the meridian, west positive, from -180 to 180.
    altitude_deg, azimuth_deg : `float`
        The direction above the horizon and from north by east, in degrees.
        The bending of light by the air is left out.
    """

    ra_deg: float
    dec_deg: float
    current_ra_deg: float
    current_dec_deg: float
    hour_angle_deg: float
    altitude_deg: float
    azimuth_deg: float


def is_body(name: str) -> bool:
    """Say whether `body_position` knows a name.

    Parameters
    ----------
    name : `str`
        Any name, in capitals or not.

    Returns
    -------
    is_known : `bool`
        `True` for the Sun, the Moon and the planets up to Neptune.
    """
    wanted = name.strip().lower()
    with solar_system_ephemeris.set(_EPHEMERIS):
        return wanted in solar_system_ephemeris.bodies and wanted not in _NOT_A_TARGET


def is_lost_body(name: str) -> bool:
    """Say whether a name is a moving body whose place cannot be worked out.

    Pluto, Ceres, comets and asteroids move, and the built-in ephemeris does
    not have them. A position that a library target has stored for one is that
    of an old picture, so nothing may be sent there.

    Parameters
    ----------
    name : `str`
        A target's id.

    Returns
    -------
    is_lost : `bool`
        `False` for the bodies of `body_position` and for everything that
        stays among the stars.
    """
    return Target(id=name)._designation.value in ("solar_system", "comet") and not is_body(name)


def body_position(name: str, location: EarthLocation, obstime: Time) -> BodyPosition:
    """Work out where a body of the solar system stands.

    Parameters
    ----------
    name : `str`
        ``"Sun"``, ``"Moon"`` or a planet, in capitals or not.
    location : `EarthLocation`
        The site.
    obstime : `Time`
        One moment.

    Returns
    -------
    position : `BodyPosition`
        The direction of its center.

    Raises
    ------
    InvalidArgumentError
        If the built-in ephemeris does not have the body. It has the planets
        up to Neptune.
    """
    if not is_body(name):
        raise InvalidArgumentError(f"No position can be worked out for {name!r}.")
    with solar_system_ephemeris.set(_EPHEMERIS):
        body = get_body(name.strip().lower(), obstime, location)
    current = body.transform_to(TETE(obstime=obstime, location=location))
    horizontal = body.transform_to(AltAz(obstime=obstime, location=location))
    current_ra_deg = float(current.ra.wrap_at(360 * u.deg).deg)
    current_dec_deg = float(current.dec.deg)
    ra_deg, dec_deg = current_epoch_to_icrs(current_ra_deg, current_dec_deg, obstime)
    return BodyPosition(
        ra_deg=ra_deg,
        dec_deg=dec_deg,
        current_ra_deg=current_ra_deg,
        current_dec_deg=current_dec_deg,
        hour_angle_deg=float(hour_angle_deg(current_ra_deg, location, obstime)),
        altitude_deg=float(horizontal.alt.deg),
        azimuth_deg=float(horizontal.az.deg),
    )
