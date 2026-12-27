"""Purpose: What the sky model and the suggestions need to know of a frame.

Description: `target_observations` turns the frame records of a target into
one `FrameObservation` for each frame: the capture setting it was taken with,
where and when it was taken, and how bright its sky was. `equipment_key` names
the equipment of a setting, whatever its exposure.

Everything here is pure: the caller reads the target and passes it in.
"""

import math
from collections.abc import Mapping
from dataclasses import dataclass

from astrometricslib import CaptureSetting, FilterType, FrameRecord, Target
from astrometricslib.arguments import observing_night_id

__all__ = [
    "FrameObservation",
    "capture_setting_of",
    "equipment_key",
    "frame_exposure_s",
    "target_direction",
    "target_observations",
]


@dataclass(frozen=True)
class FrameObservation:
    """What is known about one frame.

    Parameters
    ----------
    frame_id : `str`
        The frame's id: its target and its place in the library.
    capture_setting : `CaptureSetting`
        The equipment and exposure settings of the frame.
    night_id : `str` or `None`, optional
        The observing night the frame belongs to.
    epoch_seconds : `float` or `None`, optional
        The middle of the exposure, in seconds since the Unix epoch.
    ra_deg, dec_deg : `float` or `None`, optional
        Where the frame points (ICRS), in degrees.
    sky_rate_e_per_s_per_px : `float` or `None`, optional
        The sky background, in electrons per second per pixel.
    focuser_temperature_c : `float` or `None`, optional
        The temperature of the focuser.
    sensitivity_mag : `float` or `None`, optional
        The magnitude of a star that gives one electron per second.
    is_measured : `bool`, optional
        Whether the stars or the sky of the frame were measured. Spectral
        frames usually are not.
    """

    frame_id: str
    capture_setting: CaptureSetting
    night_id: str | None = None
    epoch_seconds: float | None = None
    ra_deg: float | None = None
    dec_deg: float | None = None
    sky_rate_e_per_s_per_px: float | None = None
    focuser_temperature_c: float | None = None
    sensitivity_mag: float | None = None
    is_measured: bool = False


def equipment_key(setting: CaptureSetting) -> str:
    """Name the equipment of a capture setting.

    The key holds the camera, telescope, filter, gain setting, offset and
    binning. It does not hold the exposure time, because the sky rate per
    second does not depend on it.

    Parameters
    ----------
    setting : `CaptureSetting`
        A capture setting.

    Returns
    -------
    key : `str`
        For example ``"ASI533MM|RC8|L|gain100|offset10|bin1"``. A missing
        part is written as ``"?"``.
    """
    parts = (
        ("", setting.telescope),
        ("", setting.filter_name),
        ("gain", setting.gain),
        ("offset", setting.offset),
        ("bin", setting.binning),
    )
    return "|".join([
        setting.camera,
        *("?" if value is None else f"{prefix}{value}" for prefix, value in parts),
    ])


def frame_exposure_s(exposure_text: str | float | None) -> float | None:
    """Read a frame record's exposure as seconds.

    Parameters
    ----------
    exposure_text : `str` or `float` or `None`
        The frame record's ``exposure_s`` field.

    Returns
    -------
    seconds : `float` or `None`
        The exposure, or ``None`` when it is not a positive number.
    """
    if exposure_text is None:
        return None
    try:
        seconds = float(exposure_text)
    except TypeError, ValueError:
        return None
    return seconds if seconds > 0.0 and math.isfinite(seconds) else None


def target_direction(target: Target) -> tuple[float, float] | None:
    """Read a target's position in degrees.

    Parameters
    ----------
    target : `Target`
        The library target.

    Returns
    -------
    direction : `tuple` [`float`, `float`] or `None`
        Right ascension and declination, or ``None`` when the target's
        position is not known or is unverified.
    """
    if target.sky is None or target.sky_unverified:
        return None
    return float(target.sky.ra.deg), float(target.sky.dec.deg)


def capture_setting_of(frame: FrameRecord, telescopes: Mapping[str, str]) -> CaptureSetting | None:
    """Give the equipment and exposure settings a frame was taken with.

    Parameters
    ----------
    frame : `FrameRecord`
        The frame.
    telescopes : `~collections.abc.Mapping` [`str`, `str`]
        The telescope's name, by the id of its configuration.

    Returns
    -------
    setting : `CaptureSetting` or `None`
        The setting. ``None`` when the camera is not known.
    """
    capture = frame.capture
    if not capture.camera:
        return None
    return CaptureSetting(
        camera=capture.camera,
        telescope=telescopes.get(frame.configuration_id or ""),
        focal_length_mm=capture.focal_length_mm,
        pixel_scale_arcsec=capture.pixel_scale_arcsec,
        filter_name=None if capture.filter == FilterType.NONE else capture.filter.value,
        exposure_s=capture.exposure_s,
        gain=capture.gain,
        offset=capture.offset,
        binning=capture.binning,
    )


def target_observations(target: Target, telescopes: Mapping[str, str]) -> list[FrameObservation]:
    """Give one observation for each frame of a target.

    Parameters
    ----------
    target : `Target`
        The target. Its frame records give the settings, the times and the
        sky, and its position gives the direction.
    telescopes : `~collections.abc.Mapping` [`str`, `str`]
        The telescope's name, by the id of its configuration.

    Returns
    -------
    observations : `list` [`FrameObservation`]
        The frames whose camera is known, in frame-id order. The time is the
        middle of the exposure.
    """
    ra_deg, dec_deg = target_direction(target) or (None, None)
    observations = []
    for frame in target.frames:
        setting = capture_setting_of(frame, telescopes)
        if setting is None:
            continue
        started = None if frame.capture.started_at is None else frame.capture.started_at.timestamp()
        observations.append(
            FrameObservation(
                frame_id=target._frame_subject_id(frame),
                capture_setting=setting,
                night_id=None if started is None else observing_night_id(started),
                epoch_seconds=(
                    None if started is None else started + (frame_exposure_s(setting.exposure_s) or 0.0) / 2.0
                ),
                ra_deg=ra_deg,
                dec_deg=dec_deg,
                sky_rate_e_per_s_per_px=frame.quality.sky_glow,
                focuser_temperature_c=frame.capture.focuser_temperature_c,
                sensitivity_mag=frame.quality.sensitivity_mag,
                is_measured=frame.quality.star_width_px is not None or frame.quality.sky_glow is not None,
            )
        )
    return sorted(observations, key=lambda observation: observation.frame_id)
