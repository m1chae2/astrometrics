"""Purpose: Say how good the newest picture is, for the Image Quality panel.

Description: It describes the same file as Last Image shows, from the numbers
stored when the frame was measured and from the camera's profile. Only a
picture of a spectrum is looked at here, because its stars are streaks and the
stored numbers do not fit it. A picture with no record, such as a dark, a test
picture or one not measured yet, has no values; the picture before never stands
in for it. A picture that is no light frame, such as a dark, has no stars to
measure at all, and says so.

The word and the drift come from the library's check of each new picture. The
star width is off when the word is "out_of_focus", the drift when it is
"drifting".
"""

import logging
import math
import os
from typing import Any

from pydantic import BaseModel, Field

from astrometricslib import Camera
from astrometricslib.exceptions import AstrometricsError

logger = logging.getLogger(__name__)

CAMERA_NOISE_OFF_PERCENT = 5.0
"""Above this, the camera's read noise adds too much: a longer exposure would
give a clearly cleaner picture. Below it, a longer exposure gains under a
twentieth and mostly loses more to each spoiled frame."""


SATURATED_STARS_OFF_PERCENT = 10.0
"""Above this, more than one of the brightest stars in ten is lost, so a
shorter exposure would keep more. Three frames each of 25 pairs of target and
exposure in L (2026-12-25) gave: 30 and 60 s, at most 5 percent; 120 s, 4 to
11 percent; 300 s, 2 to 20 percent; 600 s, 7 to 40 percent."""


SPECTRUM_TOO_BRIGHT_PERCENT = 70.0
"""Above this, the brightest part of a spectrum comes too near the camera's
limit: a little better focus or steadier air would spoil it."""


class ImageQuality(BaseModel):
    """The newest picture's quality, each value with whether it is off."""

    path: str = Field(description="The picture's file, as Last Image reads it.")
    is_measurable: bool = Field(
        default=True,
        description=(
            "Whether values can come. `False` for a picture that is no light frame, such as a dark, a bias "
            "or a test picture."
        ),
    )
    star_width_arcsec: float | None = Field(default=None, description="The width of the stars.")
    star_width_is_off: bool = False
    drift_px: float | None = Field(
        default=None, description="How far the stars moved since the session's first picture."
    )
    drift_is_off: bool = False
    saturated_stars_percent: float | None = Field(
        default=None, description="The share of the brightest stars listed that have saturated pixels."
    )
    saturated_stars_is_off: bool = False
    camera_noise_percent: float | None = Field(
        default=None,
        description=(
            "How much the camera's read noise adds to the noise. `None` when that noise was not measured "
            "at the frame's setting."
        ),
    )
    camera_noise_is_off: bool = False
    is_spectral: bool = Field(default=False, description="Whether the picture shows spectra.")
    spectrum_brightness_percent: float | None = Field(
        default=None, description="The brightest part of the main spectrum, in percent of the camera's limit."
    )
    spectrum_brightness_is_off: bool = False
    spectrum_width_px: float | None = Field(
        default=None, description="How wide the main spectrum is across its length."
    )
    verdict: str | None = Field(
        default=None,
        description=(
            '"good", "clouded", "trailed", "out_of_focus" or "drifting". `None` when the picture was not '
            "judged."
        ),
    )


def image_quality(astrometrics: Any, path: str) -> ImageQuality:
    """Read what is known of a picture.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library.
    path : `str`
        The picture's file.

    Returns
    -------
    quality : `ImageQuality`
        With no values when the file is not a measured light frame.
    """
    try:
        frame = _frame_record(astrometrics, path)
        if frame is None:
            return ImageQuality(path=path, is_measurable=_is_light(astrometrics, path))
        if frame.is_spectral:
            return _spectral_quality(astrometrics, frame)
        width_px, scale = frame.quality.star_width_px, frame.capture.pixel_scale_arcsec
        noise = camera_noise_percent(frame)
        share = frame.quality.saturated_star_fraction
        saturated = None if share is None else share * 100.0
        drift, verdict = frame.quality.drift_px, frame.quality.verdict
    except (AstrometricsError, OSError) as error:
        logger.debug("Could not read the quality of %s: %s", path, error)
        return ImageQuality(path=path)
    return ImageQuality(
        path=path,
        star_width_arcsec=None if width_px is None or not scale else round(float(width_px * scale), 1),
        star_width_is_off=verdict == "out_of_focus",
        drift_px=drift,
        drift_is_off=verdict == "drifting",
        verdict=verdict,
        saturated_stars_percent=None if saturated is None else round(saturated, 1),
        saturated_stars_is_off=saturated is not None and saturated > SATURATED_STARS_OFF_PERCENT,
        camera_noise_percent=None if noise is None else round(noise, 1),
        camera_noise_is_off=noise is not None and noise > CAMERA_NOISE_OFF_PERCENT,
    )


def _spectral_quality(astrometrics: Any, frame: Any) -> ImageQuality:
    """Look at the spectrum in a picture.

    Returns
    -------
    quality : `ImageQuality`
        Without the values of the stars, which are streaks here.
    """
    target = astrometrics.targets.get(frame.target_id)
    check = astrometrics.processing.spectroscopy.check_frame(target, frame.path)
    brightness = check.brightness_percent
    return ImageQuality(
        path=frame.path,
        is_spectral=True,
        spectrum_brightness_percent=None if brightness is None else round(brightness, 1),
        spectrum_brightness_is_off=brightness is not None and brightness > SPECTRUM_TOO_BRIGHT_PERCENT,
        spectrum_width_px=None if check.width_px is None else round(check.width_px, 1),
        drift_px=None if check.drift_px is None else round(check.drift_px, 1),
    )


def camera_noise_percent(frame: Any) -> float | None:
    """Work out how much the camera's read noise adds to a frame's noise.

    The sky and the dark current both add noise that grows with the exposure;
    the stored sky rate holds both, as no dark is taken off it. The read noise
    is added once for each frame, so the total is
    ``sqrt(1 + read_noise**2 / (sky_rate * exposure)) - 1`` above it.

    Parameters
    ----------
    frame : `FrameRecord`
        A measured frame.

    Returns
    -------
    percent : `float` or `None`
        `None` without a sky rate or an exposure, or when the read noise was
        not measured at the frame's setting.
    """
    capture = frame.capture
    sky_rate, exposure_s = frame.quality.sky_glow, capture.exposure_s
    if not capture.camera or not sky_rate or not exposure_s or sky_rate <= 0 or exposure_s <= 0:
        return None
    profile = Camera.model_construct(id=capture.camera, name=capture.camera, aliases=()).profile
    entry = profile.sensor_noise_for(
        capture.gain, capture.offset or 0, capture.binning or 1, clipped_at_zero=False
    )
    read_noise = None if entry is None else entry.read_noise_e
    if read_noise is None or str(read_noise.provenance.kind) != "measured":
        return None
    return (math.sqrt(1.0 + read_noise.value**2 / (sky_rate * exposure_s)) - 1.0) * 100.0


def _is_light(astrometrics: Any, path: str) -> bool:
    """Say whether a file lies among the light frames, ``lights/<target>/``.

    Returns
    -------
    is_light : `bool`
        `False` for a dark, a bias, a flat or a picture outside the library's
        light frames.
    """
    parts = os.path.relpath(path, astrometrics.config.get_frames_path()).split(os.sep)
    return len(parts) >= 3 and parts[0] == "lights"


def _frame_record(astrometrics: Any, path: str) -> Any:
    """Find the record of a light frame.

    Returns
    -------
    frame : `FrameRecord` or `None`
        `None` for a file outside the light frames, or not in the library yet.
    """
    if not _is_light(astrometrics, path):
        return None
    parts = os.path.relpath(path, astrometrics.config.get_frames_path()).split(os.sep)
    target = astrometrics.targets.get(parts[1])
    wanted = os.path.normpath(path)
    frames = [] if target is None else target.frames
    return next((frame for frame in frames if os.path.normpath(frame.path) == wanted), None)
