"""Purpose: Stand-ins for the science library's cameras and their profiles.

Description: Code in this library finds a camera's profile from a camera
name (`wayfindinglib.analytics.camera_profiles.profile_for_name`), which
reads the cameras the settings list (``astrometrics.config.get_cameras()``)
and then ``camera.profile``. A camera reads its profile from the settings of
the process, which a test chooses with `use_settings`. `use_camera_profile`
gives every camera one made-up profile instead.
"""

from types import SimpleNamespace
from typing import Any

import pytest

from astrometricslib import Camera

__all__ = ["NO_CAMERAS", "use_camera_profile", "use_settings"]

NO_CAMERAS = SimpleNamespace(get_cameras=list, get_library_path=lambda: "/nonexistent")
"""A ``config`` stand-in whose settings list no camera, and whose library
folder holds no database, so nothing is kept between two reads."""


def use_settings(monkeypatch: pytest.MonkeyPatch, config: Any) -> None:
    """Make a configuration the settings of the process, for one test.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Puts the earlier settings back when the test ends.
    config : `AppConfiguration`
        The configuration that holds the camera profiles.
    """
    monkeypatch.setattr("astrometricslib.foundation.config._instance", config)


def use_camera_profile(monkeypatch: pytest.MonkeyPatch, profile: Any) -> None:
    """Give every camera one profile, for one test.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Puts the real profiles back when the test ends.
    profile : `Any`
        What ``camera.profile`` answers.
    """
    monkeypatch.setattr(Camera, "profile", property(lambda camera: profile))
