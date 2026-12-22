"""Purpose: Test the camera gain that the planning code looks up.

Description: `camera_gain_for_setting` reads it from the camera's profile. An
unknown gain has to stay `None`, because every number made from it would be
made up.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from astrometricslib import CaptureSetting
from wayfindinglib.analytics import camera_profiles


@pytest.mark.parametrize(
    ("is_generic", "stored_gain", "expected"),
    [(False, 0.25, 0.25), (True, 0.25, None), (False, None, None), (False, 0.0, None)],
)
def test_the_gain_comes_from_the_cameras_own_profile(
    monkeypatch: pytest.MonkeyPatch, is_generic: bool, stored_gain: float | None, expected: float | None
) -> None:
    """A generic profile, a missing value and a zero give no gain."""
    gain = None if stored_gain is None else SimpleNamespace(value=stored_gain)
    profile = MagicMock(is_generic_fallback=is_generic)
    profile.sensor_noise_for.return_value = SimpleNamespace(gain_e_per_adu=gain)
    monkeypatch.setattr(camera_profiles, "profile_for_name", lambda library, name: profile)

    setting = CaptureSetting(camera="ZWO ASI 533MM Pro", gain=100, offset=50)
    assert camera_profiles.camera_gain_for_setting(object(), setting) == expected
    if not is_generic:
        profile.sensor_noise_for.assert_called_once_with(100, 50, 1, clipped_at_zero=False)


def test_a_setting_the_profile_does_not_list_has_no_gain(monkeypatch: pytest.MonkeyPatch) -> None:
    """No entry for the gain setting is an unknown gain, not a guess."""
    profile = MagicMock(is_generic_fallback=False)
    profile.sensor_noise_for.return_value = None
    monkeypatch.setattr(camera_profiles, "profile_for_name", lambda library, name: profile)

    assert camera_profiles.camera_gain_for_setting(object(), CaptureSetting(camera="Unknown")) is None
