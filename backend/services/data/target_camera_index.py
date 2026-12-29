"""Summarize which configured camera took each target's light frames, and when.

The target list in the user interface can be filtered by camera and sorted by
the most recent image. Sending every frame of every target to the browser
would be slow, so this module boils the frames down to a small table: for each
target, how many light frames each camera took and the time of the newest one.

Cameras write their name into FITS headers in their own spelling (for example
``Nikon DSLR DSC D5300``), while the config lists the same camera under a
shorter name (``Nikon D5300``). The two are matched with ``camera_identity``,
which knows each camera profile's other spellings.
"""

import functools
import re
from collections.abc import Callable, Iterable
from typing import Any

from astrometricslib import Camera


def camera_identity(name: str) -> str:
    """Reduce a camera name to text that is the same for every spelling of it.

    Parameters
    ----------
    name : `str`
        A camera name, from a frame or from the settings.

    Returns
    -------
    identity : `str`
        The name of the camera's profile, or ``name`` itself when it has no
        profile, in lowercase letters and digits.
    """
    # The profile is found by the name alone, so no sensor size is made up.
    profile = Camera.model_construct(id=name, name=name, aliases=()).profile
    known_name = name if profile.is_generic_fallback else profile.camera_name
    return re.sub(r"[^a-z0-9]", "", known_name.lower())


def build_target_camera_index(
    targets: Iterable[Any],
    camera_names: list[str],
    camera_identity: Callable[[str], str],
) -> dict[str, Any]:
    """Count light frames and find the newest frame per target and camera.

    Parameters
    ----------
    targets : `Iterable`
        Target objects, each with an ``id`` and a ``frames`` list.
    camera_names : `list` [`str`]
        The configured camera names to report on, in the order to list them.
    camera_identity : `Callable` [[`str`], `str`]
        Reduces a camera name to text that is the same for every spelling of
        that camera.

    Returns
    -------
    index : `dict`
        ``cameras`` lists each configured camera as
        ``{"name", "target_count"}``.
        ``targets`` maps a target id to ``{"last_frame_time", "cameras"}``.
        ``last_frame_time`` is the newest light-frame time (seconds since 1970,
        or `None` when no frame has a time) and ``cameras`` maps a camera name
        to ``{"frame_count", "last_frame_time"}``. Frames from a camera that is
        not configured count toward ``last_frame_time`` but not ``cameras``.
    """
    # The frames share a few camera names, so each is looked up once.
    camera_identity = functools.cache(camera_identity)
    configured_name_by_identity = {camera_identity(name): name for name in camera_names}
    target_count_by_camera = dict.fromkeys(camera_names, 0)
    targets_summary: dict[str, Any] = {}

    for target in targets:
        newest_time: float | None = None
        per_camera: dict[str, dict[str, Any]] = {}
        for frame in target.frames:
            started_at = frame.capture.started_at
            frame_time = None if started_at is None else started_at.timestamp()
            if frame_time is not None and (newest_time is None or frame_time > newest_time):
                newest_time = frame_time
            if not frame.capture.camera or frame.capture.camera == "Unknown":
                continue
            configured_name = configured_name_by_identity.get(camera_identity(frame.capture.camera))
            if configured_name is None:
                continue
            camera_entry = per_camera.setdefault(configured_name, {"frame_count": 0, "last_frame_time": None})
            camera_entry["frame_count"] += 1
            previous_time = camera_entry["last_frame_time"]
            if frame_time is not None and (previous_time is None or frame_time > previous_time):
                camera_entry["last_frame_time"] = frame_time
        for configured_name in per_camera:
            target_count_by_camera[configured_name] += 1
        targets_summary[str(target.id)] = {"last_frame_time": newest_time, "cameras": per_camera}

    return {
        "cameras": [{"name": name, "target_count": target_count_by_camera[name]} for name in camera_names],
        "targets": targets_summary,
    }
