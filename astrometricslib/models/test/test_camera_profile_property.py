"""Purpose: Test `Camera.profile`.

Description: A camera reads what is known about its sensor from the settings.
These tests check that it is found by the camera's name, then by its aliases,
that a camera with no profile gets the generic fallback, that a change of the
settings is seen at once, and that the profile is not part of the stored
record.
"""

import pytest

from astrometricslib import Camera
from astrometricslib._internal.drivers import camera_profile_store
from astrometricslib.models.camera_profile import CameraProfile


def _camera(name: str, *aliases: str) -> Camera:
    """Make a camera with the given name and other spellings.

    Returns
    -------
    camera : `Camera`
        A small camera.
    """
    return Camera(
        id=name, name=name, pixel_size_um=3.76, sensor_width_px=3008, sensor_height_px=3008, aliases=aliases
    )


def test_the_profile_is_found_by_the_name_and_then_by_an_alias() -> None:
    """A camera whose name has no profile is found by its other spelling."""
    named = _camera("ZWO ASI 533MM Pro").profile

    assert isinstance(named, CameraProfile) and named.is_generic_fallback is False
    assert _camera("My Mono Camera", "ZWO ASI 533MM Pro").profile == named


def test_an_unknown_camera_gets_the_generic_fallback() -> None:
    """A camera with no profile, or with no name, gets the generic one."""
    assert _camera("No Such Camera 9000").profile.is_generic_fallback is True
    assert _camera("").profile.is_generic_fallback is True


def test_the_profile_is_read_on_every_use_and_never_stored(monkeypatch: pytest.MonkeyPatch) -> None:
    """A changed profile is seen, and the record holds no copy of it."""
    camera = _camera("ZWO ASI 533MM Pro")
    before = camera.profile
    changed = before.model_copy(update={"camera_name": "changed"})
    monkeypatch.setattr(camera_profile_store, "resolve_camera_profile", lambda name: changed)

    assert camera.profile is changed
    assert "profile" not in camera.model_dump()
    assert camera == _camera("ZWO ASI 533MM Pro")
