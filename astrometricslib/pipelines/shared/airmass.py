"""One way to work out airmass, for every pipeline that needs it.

Airmass is how much air the light of a star crosses, compared with a star
straight overhead (1.0). Frames used to get it four different ways: a copy of
the header's ``AIRMASS`` card, ``sec(altitude)`` with a silent 1.0 when
nothing was known, and two more. This module is the one rule.

The airmass of a frame comes from the sky position, the middle of the
exposure and the observatory site. Astropy turns them into an altitude (the
angle above the horizon), and one named formula turns the altitude into an
airmass. When one of the three is missing, the header's own numbers are the
fallback, and the result says which was used. When nothing is known the
answer is `None`. It is never 1.0, because 1.0 is a real value (the zenith)
and would pass as a measurement.

A stack's airmass is the weighted mean over its frames' airmasses.
"""

import logging
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from astropy import units as astropy_units
from astropy.coordinates import AltAz, EarthLocation, SkyCoord
from astropy.time import Time, TimeDelta

from astrometricslib.foundation.observatory_site import ObservatorySite

logger = logging.getLogger(__name__)

SOURCE_COMPUTED = "computed"
"""The airmass was worked out from the frame's position, time and site."""

SOURCE_HEADER_ALTITUDE = "header altitude"
"""The airmass was worked out from an altitude card in the header."""

SOURCE_HEADER_AIRMASS = "header airmass"
"""The airmass is the value of an airmass card in the header."""

# Header cards that hold an airmass, tried in this order. These are the names
# the capture programs in use write.
_HEADER_AIRMASS_KEYS = ("AIRMASS", "CENTAIRM", "AIRM")

# Header cards that hold an altitude in degrees, tried in this order.
_HEADER_ALTITUDE_KEYS = ("CENTALT", "ALTITUDE", "ALT", "OBJCTALT")

# The airmass range a header card is believed in. Below 1 is impossible (the
# zenith is 1.0). Above 10 the object is within 6 degrees of the horizon,
# where the card's value is no better than a guess. The same limits bound the
# spectroscopy pipeline's airmass.
_MINIMUM_HEADER_AIRMASS = 1.0
_MAXIMUM_HEADER_AIRMASS = 10.0


@dataclass(frozen=True)
class FrameAirmass:
    """The airmass of one frame and how it was found.

    Attributes
    ----------
    airmass : `float`
        The airmass at the middle of the exposure.
    source : `str`
        `SOURCE_COMPUTED`, `SOURCE_HEADER_ALTITUDE` or `SOURCE_HEADER_AIRMASS`.
    """

    airmass: float
    source: str


def airmass_from_altitude(altitude_deg: float) -> float | None:
    """Give the airmass for an altitude, with Pickering's 2002 formula.

    The formula is ``1 / sin(h + 244 / (165 + 47 * h**1.1))`` for the
    apparent altitude ``h`` in degrees. It was chosen over ``sec(z)`` and
    over Astropy's ``AltAz.secz`` because both treat the air as flat layers,
    which is about 1.5% too large at 15 degrees (3.864 against Pickering's
    3.808) and about twice too large near the horizon. Pickering's formula
    follows the curved, refracting atmosphere down to the horizon (about 38
    there), and gives 1.0 at the zenith to within 0.00001.
    Kasten and Young (1989) is as good; Pickering is the one kept because
    it is a single line with no tabulated terms.

    Parameters
    ----------
    altitude_deg : `float`
        The altitude, in degrees above the horizon.

    Returns
    -------
    airmass : `float` or `None`
        The airmass, or `None` when the altitude is not a number or is at or
        below the horizon, where no star is seen and the formula is not
        meant to be used.
    """
    if altitude_deg is None or not math.isfinite(altitude_deg) or altitude_deg <= 0.0 or altitude_deg > 90.0:
        return None
    refraction_term_deg = 244.0 / (165.0 + 47.0 * altitude_deg**1.1)
    return 1.0 / math.sin(math.radians(altitude_deg + refraction_term_deg))


def _number(value: Any) -> float | None:
    """Read a header value as a finite number.

    Parameters
    ----------
    value : `Any`
        What the header holds.

    Returns
    -------
    number : `float` or `None`
        The number, or `None` when the value is missing or not a finite number.
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except TypeError, ValueError:
        return None
    return number if math.isfinite(number) else None


def _header_sky_position(header: Mapping[str, Any]) -> SkyCoord | None:
    """Read the sky position a frame points at from its header.

    The plate-solved center (``CRVAL1`` and ``CRVAL2``, degrees) is used
    first, then the capture program's ``OBJCTRA`` and ``OBJCTDEC`` (hours and
    degrees as sexagesimal text), then ``RA`` and ``DEC`` (degrees when
    numbers, hours and degrees when text).

    Parameters
    ----------
    header : `Mapping`
        The frame's header.

    Returns
    -------
    position : `astropy.coordinates.SkyCoord` or `None`
        The position, or `None` when the header gives none that can be read.
    """
    right_ascension_deg = _number(header.get("CRVAL1"))
    declination_deg = _number(header.get("CRVAL2"))
    if right_ascension_deg is not None and declination_deg is not None:
        return SkyCoord(right_ascension_deg * astropy_units.deg, declination_deg * astropy_units.deg)
    for right_ascension_key, declination_key in (("OBJCTRA", "OBJCTDEC"), ("RA", "DEC")):
        right_ascension = header.get(right_ascension_key)
        declination = header.get(declination_key)
        if right_ascension is None or declination is None:
            continue
        try:
            right_ascension_number = _number(right_ascension)
            declination_number = _number(declination)
            if right_ascension_number is not None and declination_number is not None:
                return SkyCoord(
                    right_ascension_number * astropy_units.deg, declination_number * astropy_units.deg
                )
            return SkyCoord(
                str(right_ascension), str(declination), unit=(astropy_units.hourangle, astropy_units.deg)
            )
        except ValueError:
            continue
    return None


def _header_site(header: Mapping[str, Any], site: ObservatorySite | None) -> ObservatorySite | None:
    """Pick the observatory site for a frame.

    The frame's own ``SITELAT`` and ``SITELONG`` cards (degrees, east
    positive) win, because they say where the frame was taken. The
    configured site is used when the header has none.

    Parameters
    ----------
    header : `Mapping`
        The frame's header.
    site : `ObservatorySite` or `None`
        The configured site.

    Returns
    -------
    site : `ObservatorySite` or `None`
        The site, or `None` when neither source gives one.
    """
    latitude_deg = _number(header.get("SITELAT"))
    longitude_deg = _number(header.get("SITELONG"))
    if latitude_deg is not None and longitude_deg is not None and abs(latitude_deg) <= 90.0:
        elevation_m = _number(header.get("SITEELEV"))
        return ObservatorySite(
            latitude_deg=latitude_deg,
            longitude_deg=longitude_deg,
            elevation_m=0.0 if elevation_m is None else elevation_m,
        )
    return site


def _mid_exposure_time(header: Mapping[str, Any]) -> Time | None:
    """Find the middle of a frame's exposure.

    Parameters
    ----------
    header : `Mapping`
        The frame's header.

    Returns
    -------
    time : `astropy.time.Time` or `None`
        ``DATE-OBS`` plus half of ``EXPTIME`` (UTC), or `None` when either is
        missing or unreadable.
    """
    date_observed = header.get("DATE-OBS")
    exposure_s = _number(header.get("EXPTIME"))
    if date_observed is None or exposure_s is None or exposure_s < 0.0:
        return None
    try:
        start = Time(str(date_observed), scale="utc")
    except ValueError:
        return None
    return start + TimeDelta(exposure_s / 2.0, format="sec")


def computed_airmass(header: Mapping[str, Any], site: ObservatorySite | None = None) -> float | None:
    """Work out a frame's airmass from its position, time and site.

    The altitude at mid-exposure comes from Astropy's ``AltAz`` frame. The
    header carries no pressure that can be trusted on every frame, so
    refraction is left off (pressure 0) and the geometric altitude is used,
    unless the header has a ``PRESSURE`` card in hPa. Refraction raises a
    star by about 5 arcminutes at 10 degrees of altitude, which changes the
    airmass there by under 1%; at 30 degrees the change is under 0.1%.

    Parameters
    ----------
    header : `Mapping`
        The frame's header.
    site : `ObservatorySite`, optional
        The configured site, used when the header gives none.

    Returns
    -------
    airmass : `float` or `None`
        The airmass, or `None` when the position, the time or the site is
        missing, or the position is below the horizon.
    """
    position = _header_sky_position(header)
    middle = _mid_exposure_time(header)
    frame_site = _header_site(header, site)
    if position is None or middle is None or frame_site is None:
        return None
    pressure_hpa = _number(header.get("PRESSURE"))
    try:
        location = EarthLocation.from_geodetic(
            lon=frame_site.longitude_deg * astropy_units.deg,
            lat=frame_site.latitude_deg * astropy_units.deg,
            height=frame_site.elevation_m * astropy_units.m,
        )
        altitude_azimuth = AltAz(
            obstime=middle,
            location=location,
            pressure=(0.0 if pressure_hpa is None or pressure_hpa < 0.0 else pressure_hpa)
            * astropy_units.hPa,
        )
        altitude_deg = float(position.transform_to(altitude_azimuth).alt.deg)
    except ValueError as error:
        logger.debug("Airmass could not be computed: %s", error)
        return None
    return airmass_from_altitude(altitude_deg)


def frame_airmass(header: Mapping[str, Any], site: ObservatorySite | None = None) -> FrameAirmass | None:
    """Give a frame's airmass and say how it was found.

    The order is: computed from position, time and site (`computed_airmass`);
    else the header's airmass card, when it lies within 1 to 10; else an
    altitude card in the header, turned into an airmass by the same formula.

    Parameters
    ----------
    header : `Mapping`
        The frame's header.
    site : `ObservatorySite`, optional
        The configured site, used when the header gives none.

    Returns
    -------
    result : `FrameAirmass` or `None`
        The airmass and its source, or `None` when nothing in the header
        gives one.
    """
    computed = computed_airmass(header, site)
    if computed is not None:
        return FrameAirmass(computed, SOURCE_COMPUTED)
    for key in _HEADER_AIRMASS_KEYS:
        value = _number(header.get(key))
        if value is not None and _MINIMUM_HEADER_AIRMASS <= value <= _MAXIMUM_HEADER_AIRMASS:
            return FrameAirmass(value, SOURCE_HEADER_AIRMASS)
    for key in _HEADER_ALTITUDE_KEYS:
        altitude_deg = _number(header.get(key))
        if altitude_deg is None:
            continue
        from_altitude = airmass_from_altitude(altitude_deg)
        if from_altitude is not None:
            return FrameAirmass(from_altitude, SOURCE_HEADER_ALTITUDE)
    return None


def stack_airmass(airmasses: Sequence[float | None], weights: Sequence[float]) -> float | None:
    """Give a stack's airmass as the weighted mean of its frames' airmasses.

    A frame with no airmass is left out and the other weights are used as
    they are (the mean is divided by the weights that were used).

    Parameters
    ----------
    airmasses : `Sequence` [`float` or `None`]
        The airmass of each frame, `None` where unknown.
    weights : `Sequence` [`float`]
        The weight each frame has in the stack (its stacking weight).

    Returns
    -------
    airmass : `float` or `None`
        The weighted mean, or `None` when no frame has both an airmass and a
        positive weight.

    Raises
    ------
    ValueError
        If the two sequences differ in length.
    """
    if len(airmasses) != len(weights):
        raise ValueError(f"{len(airmasses)} airmasses but {len(weights)} weights")
    values = np.array([np.nan if value is None else value for value in airmasses], dtype=float)
    weight_array = np.asarray(weights, dtype=float)
    usable = np.isfinite(values) & np.isfinite(weight_array) & (weight_array > 0.0)
    if not usable.any():
        return None
    return float(np.average(values[usable], weights=weight_array[usable]))
