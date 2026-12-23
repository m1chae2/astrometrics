"""Purpose: The observing values of a frame, found from the frame's own data.

Description: Observing values describe the conditions a frame was taken in:
airmass and altitude, the Moon's altitude, separation and illumination, the
guide error during the exposure, the pointing error and the dew risk. They are
conditions, not judgments. No rule turns one into advice unless its metric is
registered as non-exploratory (issue #95).

All functions here are pure: the caller reads the data and passes it in.
A value that cannot be found is ``None`` with a reason, never a default.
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

from astrometricslib.parameters import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
    resolve_parameter,
)
from wayfindinglib.astronomy.coordinate_transforms import (
    angular_separation_arcsec,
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

DEW_SPREAD_LIMIT_C = TunedParameter(
    name="wayfinding.dew_spread_limit_c",
    default=3.0,
    unit="deg C",
    description=(
        "The dew risk is raised when the ambient temperature is within this many degrees Celsius of the "
        "dew point."
    ),
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.PUBLISHED_CONSTANT,
    register_entry="WAY-D27",
)
"""The dew risk is raised when the ambient temperature is within this many
degrees Celsius of the dew point. Optics cool below the air by a few degrees
on a clear night, so dew can form before the air reaches its dew point. A
common rule of thumb for dew heaters; design estimate.
Hardcoded: no session records a dew point or when dew formed, so it cannot
be tuned."""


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
    return 1.0 / (sine + KASTEN_YOUNG_SCALE * (altitude_deg + KASTEN_YOUNG_OFFSET_DEG) ** KASTEN_YOUNG_POWER)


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


class DewRisk(BaseModel):
    """The dew risk from the ambient temperature and the dew point.

    Parameters
    ----------
    spread_c : `float` or `None`
        Ambient temperature minus dew point, in degrees Celsius. ``None``
        when either is not recorded.
    at_risk : `bool` or `None`
        Whether the spread is at or below `DEW_SPREAD_LIMIT_C`. ``None`` with
        no spread.
    reason : `str` or `None`
        Why the risk could not be found (an insufficient-data reason).
    """

    model_config = _MODEL_CONFIG

    spread_c: float | None = None
    at_risk: bool | None = None
    reason: str | None = None


def dew_risk(ambient_c: float | None, dew_point_c: float | None) -> DewRisk:
    """Find the dew risk, or say that the data to find it is missing.

    Parameters
    ----------
    ambient_c : `float` or `None`
        The ambient (air) temperature, in degrees Celsius.
    dew_point_c : `float` or `None`
        The dew point, in degrees Celsius.

    Returns
    -------
    risk : `DewRisk`
        The spread and whether it is at risk, or a reason when either
        temperature is missing.
    """
    if ambient_c is None or dew_point_c is None:
        missing = "ambient temperature" if ambient_c is None else "dew point"
        return DewRisk(reason=f"The {missing} was not recorded, so the dew risk cannot be found.")
    spread = ambient_c - dew_point_c
    return DewRisk(spread_c=spread, at_risk=spread <= resolve_parameter(DEW_SPREAD_LIMIT_C).value)


def pointing_error_arcsec(
    requested_ra_deg: float, requested_dec_deg: float, solved_ra_deg: float, solved_dec_deg: float
) -> float:
    """Give how far a frame's solved center is from where the mount was sent.

    Parameters
    ----------
    requested_ra_deg, requested_dec_deg : `float`
        The position the mount was asked to point at, in degrees.
    solved_ra_deg, solved_dec_deg : `float`
        The plate-solved center of the frame, in degrees. Both in the same
        frame (ICRS).

    Returns
    -------
    error_arcsec : `float`
        The angle between them, in arcseconds.
    """
    return angular_separation_arcsec(requested_ra_deg, requested_dec_deg, solved_ra_deg, solved_dec_deg)


class FrameObservingValues(BaseModel):
    """The observing values of one frame.

    Parameters
    ----------
    frame_id : `str`
        The frame.
    geometry : `SkyGeometry` or `None`
        Airmass, altitude and Moon values. ``None`` when the frame's time or
        position is missing.
    guide_rms_arcsec : `float` or `None`
        The total RMS guide error during the exposure.
    pointing_error_arcsec : `float` or `None`
        The distance between the requested and solved centers.
    dew : `DewRisk`
        The dew risk.
    insufficient : `dict` [`str`, `str`]
        The reason for each value that is ``None``.
    """

    model_config = _MODEL_CONFIG

    frame_id: str
    geometry: SkyGeometry | None = None
    guide_rms_arcsec: float | None = None
    pointing_error_arcsec: float | None = None
    dew: DewRisk
    insufficient: dict[str, str] = Field(default_factory=dict)


class FrameObservingInputs(BaseModel):
    """What the caller knows about one frame, for `observing_values`.

    Parameters
    ----------
    frame_id : `str`
        The frame.
    start_epoch_seconds : `float` or `None`
        When the exposure began, in seconds since the Unix epoch.
    exposure_s : `float` or `None`
        The exposure length, in seconds.
    solved_ra_deg, solved_dec_deg : `float` or `None`
        The plate-solved center, in degrees (ICRS).
    requested_ra_deg, requested_dec_deg : `float` or `None`
        Where the mount was sent, in degrees (ICRS).
    guide_rms_total_arcsec : `float` or `None`
        The ``rms_total_arcsec`` that `guiding_join.join_frames_to_guiding`
        gave for the frame.
    ambient_c, dew_point_c : `float` or `None`
        The ambient temperature and the dew point, in degrees Celsius.
    """

    model_config = _MODEL_CONFIG

    frame_id: str
    start_epoch_seconds: float | None = None
    exposure_s: float | None = None
    solved_ra_deg: float | None = None
    solved_dec_deg: float | None = None
    requested_ra_deg: float | None = None
    requested_dec_deg: float | None = None
    guide_rms_total_arcsec: float | None = None
    ambient_c: float | None = None
    dew_point_c: float | None = None


def observing_values(
    frames: Sequence[FrameObservingInputs], latitude_deg: float, longitude_deg: float, elevation_m: float
) -> list[FrameObservingValues]:
    """Find the observing values of several frames.

    The sky geometry is found at the middle of each exposure.

    Parameters
    ----------
    frames : `Sequence` [`FrameObservingInputs`]
        What is known about each frame.
    latitude_deg, longitude_deg, elevation_m : `float`
        The observing site.

    Returns
    -------
    values : `list` [`FrameObservingValues`]
        One per frame, in order. Each missing value has a reason in
        ``insufficient``.
    """
    with_position = [
        index
        for index, frame in enumerate(frames)
        if frame.start_epoch_seconds is not None
        and (frame.solved_ra_deg is not None or frame.requested_ra_deg is not None)
    ]
    geometry_by_index: dict[int, SkyGeometry] = {}
    if with_position:
        centers = []
        for index in with_position:
            frame = frames[index]
            ra = frame.solved_ra_deg if frame.solved_ra_deg is not None else frame.requested_ra_deg
            dec = frame.solved_dec_deg if frame.solved_ra_deg is not None else frame.requested_dec_deg
            middle = (frame.start_epoch_seconds or 0.0) + (frame.exposure_s or 0.0) / 2.0
            centers.append((middle, ra, dec))
        found = sky_geometry(
            [item[0] for item in centers],
            [float(item[1]) for item in centers],
            [float(item[2]) for item in centers],
            latitude_deg,
            longitude_deg,
            elevation_m,
        )
        geometry_by_index = dict(zip(with_position, found, strict=True))
    results: list[FrameObservingValues] = []
    for index, frame in enumerate(frames):
        insufficient: dict[str, str] = {}
        geometry = geometry_by_index.get(index)
        if geometry is None:
            insufficient["geometry"] = "The frame's start time or position is missing."
        pointing = None
        if None in (
            frame.requested_ra_deg,
            frame.requested_dec_deg,
            frame.solved_ra_deg,
            frame.solved_dec_deg,
        ):
            insufficient["pointing_error"] = "The requested or the solved position is missing."
        else:
            pointing = pointing_error_arcsec(
                float(frame.requested_ra_deg or 0.0),
                float(frame.requested_dec_deg or 0.0),
                float(frame.solved_ra_deg or 0.0),
                float(frame.solved_dec_deg or 0.0),
            )
        if frame.guide_rms_total_arcsec is None:
            insufficient["guide_rms"] = "No guiding samples fall inside the frame's exposure."
        dew = dew_risk(frame.ambient_c, frame.dew_point_c)
        if dew.reason:
            insufficient["dew_risk"] = dew.reason
        results.append(
            FrameObservingValues(
                frame_id=frame.frame_id,
                geometry=geometry,
                guide_rms_arcsec=frame.guide_rms_total_arcsec,
                pointing_error_arcsec=pointing,
                dew=dew,
                insufficient=insufficient,
            )
        )
    return results


# -----------------------------------------------------------------------------
# Polar alignment from field rotation
# -----------------------------------------------------------------------------
