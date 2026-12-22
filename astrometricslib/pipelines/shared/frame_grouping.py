"""Sorting a target's image frames by camera and optic.

Every pipeline needs to answer some version of "which of this target's
frames actually belong together?" -- stacking can only combine frames
shot with the same camera and the same focal length, and a frame with
no recorded focal length can't be sorted at all. These functions are
the one place that logic lives, so every pipeline answers the question
the same way.
"""

import logging
import math
import os
from typing import Any

from astrometricslib.models.observatory_configuration import configuration_key_for
from astrometricslib.models.target import FrameRecord
from astrometricslib.utilities.frame_identity import frame_is_spectral

logger = logging.getLogger(__name__)


def is_put_back(frame: Any) -> bool:
    """Say whether a person put this frame back after it was set aside.

    Such a frame is used in every stack: no quality check leaves it out (see
    `TargetFrames.restore`).

    Parameters
    ----------
    frame : `Any`
        The frame record.

    Returns
    -------
    put_back : `bool`
        `True` when the record carries the mark.
    """
    return getattr(frame, "_kept_by_hand", False) is True


def select_frames_for_camera(target: Any, camera_name: str) -> list:
    """Find all images taken with a specific camera.

    You can provide either the full camera name or just a part of it
    (like 'ZWO' or 'Canon'). It ignores capitalization.

    Parameters
    ----------
    target : `Any`
        The target object containing the images.
    camera_name : `str`
        The name (or part of the name) of the camera to look for.

    Returns
    -------
    camera_frames : `list`
        A list of images taken by that camera.
    """
    return [frame for frame in target.frames if camera_name.lower() in (frame.capture.camera or "").lower()]


def frame_configuration_key(frame: Any) -> str | None:
    """Create a label identifying the camera and telescope combination.

    We can only combine (stack) images taken with the exact same
    camera and telescope (focal length). Mixing different ones creates
    a bad image that can't be measured properly. This function creates
    a label like 'Canon@300mm' to help group matching images together.

    Parameters
    ----------
    frame : `Any`
        The image record to look at.

    Returns
    -------
    configuration_key : `str` or `None`
        The label (like "<camera>@<focal_length>mm"), or None if the
        focal length is missing.
    """
    focal_length = frame.capture.focal_length_mm
    if not focal_length or focal_length <= 0:
        return None
    camera = frame.capture.camera or "Unknown"
    return configuration_key_for(camera, focal_length)


def group_frames_by_configuration(target: Any, camera_name: str | None = None) -> dict[str, list]:
    """Sort a target's images into groups that can be stacked together.

    Parameters
    ----------
    target : `Any`
        The target containing the images.
    camera_name : `str`, optional
        Only include images from this camera (ignores capitalization).

    Returns
    -------
    frames_by_configuration : `dict` [`str`, `list`]
        A dictionary where the keys are the camera/telescope combo labels
        and the values are lists of images. The largest group is first.
        Images missing focal length data are skipped.
    """
    grouped: dict[str, list] = {}
    for frame in target.frames or []:
        if camera_name and camera_name.lower() not in (frame.capture.camera or "").lower():
            continue
        key = frame_configuration_key(frame)
        if key is None:
            continue
        grouped.setdefault(key, []).append(frame)
    return dict(sorted(grouped.items(), key=lambda item: -len(item[1])))


def frames_missing_focal_length(target: Any, camera_name: str | None = None) -> list:
    """Find images that are missing focal length information.

    Images without a focal length can't be safely stacked because we don't
    know how zoomed in they are. This function finds them so we can warn
    the user, instead of just silently ignoring them.

    Parameters
    ----------
    target : `Any`
        The target to check.
    camera_name : `str`, optional
        Only check images from this specific camera.

    Returns
    -------
    unassignable_frames : `list`
        A list of images that are missing focal length data.
    """
    return [
        frame
        for frame in target.frames or []
        if (not camera_name or camera_name.lower() in (frame.capture.camera or "").lower())
        and frame_configuration_key(frame) is None
    ]


def select_frames_for_processing(
    target: Any, camera_name: str, focal_length_mm: float | None
) -> list[FrameRecord] | None:
    """Narrow a target's frames down to one camera and (optionally) one optic.

    Frames of different focal length image at different scales -- this
    library's 300mm and 405mm optics differ by 1.35x -- so a stack
    blending them has no single pixel scale, cannot be plate solved
    accurately, and produces fluxes that are not comparable between
    frames. Seven targets were being stacked that way, NGC 7023 worst
    at 424 frames of one optic mixed with 111 of the other.

    Returns
    -------
    camera_frames : `list` [`FrameRecord`] or `None`
        The matching frames, or `None` if there are none to process
        (already logged, so the caller should stop with no work done).
    """
    # Restrict all processing to frames captured with the requested
    # camera; every other camera's frames on this target are excluded.
    camera_frames = select_frames_for_camera(target, camera_name)

    if focal_length_mm is not None:
        requested_key_suffix = f"@{round(float(focal_length_mm))}mm"
        selected_frames = [
            frame
            for frame in camera_frames
            if (frame_configuration_key(frame) or "").endswith(requested_key_suffix)
        ]
        if not selected_frames:
            logger.warning(
                "[%s] No frames at %gmm for camera '%s'. Skipping all processing steps.",
                target.id,
                focal_length_mm,
                camera_name,
            )
            return None
        unassignable = frames_missing_focal_length(target, camera_name)
        if unassignable:
            # Never dropped silently: a frame with no FOCALLEN cannot be
            # grouped, and on this library that is 602 frames. See
            # scripts/backfill_focal_length.
            logger.warning(
                "[%s] %s frame(s) excluded: no FOCALLEN recorded, so their optic is unknown.",
                target.id,
                len(unassignable),
            )
        camera_frames = selected_frames

    if not camera_frames:
        logger.warning(
            "[%s] No frames matching camera '%s' found for this target. Skipping all processing steps.",
            target.id,
            camera_name,
        )
        return None

    return camera_frames


def split_standard_and_spectral_frames(
    target: Any, camera_frames: list[FrameRecord]
) -> tuple[list[FrameRecord], list[FrameRecord]]:
    """Split a target's camera frames into standard and spectral groups.

    Excludes derived frames (already-stacked images, starless/starmask
    products) before classifying what's left by filter.

    Returns
    -------
    standard_frames, spectral_frames : `list` [`FrameRecord`]
        The non-SPEC and SPEC frames, respectively.
    """
    logger.info("[%s] Sorting frames into luminance and spectral groups...", target.id)
    target_frames = [
        frame
        for frame in camera_frames
        if not any(k in frame.path.lower() for k in ("_stacked", "starless", "starmask"))
    ]

    # Check if there is a mixed set of spectral and standard frames.
    # If so, run standard stacking on standard frames, and spectral
    # stacking on spectral frames.
    standard_frames = []
    spectral_frames = []
    for frame in target_frames:
        if frame_is_spectral(frame):
            spectral_frames.append(frame)
        else:
            standard_frames.append(frame)

    return standard_frames, spectral_frames


def add_frame(
    target: Any,
    path: str,
    camera: str | None = None,
) -> FrameRecord:
    """Add an image to a target, or give the record it already has.

    Parameters
    ----------
    target : `Target`
        The target.
    path : `str`
        The image file.
    camera : `str`, optional
        The camera's name, when the caller knows better than the header.

    Returns
    -------
    frame_record : `FrameRecord`
        The new or the existing image record.
    """
    from astrometricslib.pipelines.shared.frame_scanning import create_frame_record_from_fits

    # Compare resolved paths, not raw strings -- the same physical frame
    # reachable via two different spellings (a relative vs. absolute
    # path, a redundant "./", or a symlink) would otherwise be recorded
    # twice.
    real_path = os.path.realpath(path)
    for f in target.frames:
        if os.path.realpath(f.path) == real_path:
            return f

    record = create_frame_record_from_fits(path, camera)
    record.target_id = target.id
    target.frames.append(record)
    return record


def frame_exposure_s(frame: Any) -> float | None:
    """Read a frame's exposure length in seconds.

    This is the one reader of a frame record's exposure. Stacking, the frame
    measurements and the stack membership all use it, so they agree on which
    exposures are usable.

    Parameters
    ----------
    frame : `FrameRecord`
        The frame record.

    Returns
    -------
    exposure_s : `float` or `None`
        The exposure length, or `None` when it is missing, not finite, or not
        positive.
    """
    value = frame.capture.exposure_s
    return float(value) if value is not None and math.isfinite(value) and value > 0 else None


def frame_gain_value(frame: Any) -> float | None:
    """Read a frame's ISO (or gain setting) as a number.

    Frames that differ in ISO cannot be compared in counts per second, so
    stacking splits exposure groups by this value (see
    `astrometricslib.pipelines.stacking.processing.exposure_groups`).

    Parameters
    ----------
    frame : `FrameRecord`
        The frame record.

    Returns
    -------
    iso : `float` or `None`
        The ISO, or `None` when it is missing or not positive.
    """
    value = frame.capture.gain
    return float(value) if value is not None and value > 0 else None
