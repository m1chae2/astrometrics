"""Purpose: Unit tests for visibility policy.

Description: Verifies effective_altitude_floor's stricter-of-two
resolution.
"""

from typing import Any

import pytest

from astrometricslib import Telescope
from wayfindinglib.models.equipment_and_site.site_profile import SiteProfile
from wayfindinglib.observation.planning import visibility_tasks


def _telescope(**overrides: Any) -> Telescope:
    defaults = {
        "id": "t1",
        "name": "Test Scope",
        "focal_length_mm": 450.0,
        "min_altitude_deg": 0.0,
        "max_altitude_deg": 90.0,
    }
    defaults.update(overrides)
    return Telescope(**defaults)


def _site(**overrides: Any) -> SiteProfile:
    defaults = {"id": "s1", "name": "Test Site", "latitude_deg": 39.7392, "longitude_deg": -104.9903}
    defaults.update(overrides)
    return SiteProfile(**defaults)


def test_effective_altitude_fixed_pattern_noise_uses_stricter_of_telescope_and_schedule() -> None:
    """Verify the effective floor is the stricter (higher) of the two."""
    telescope = _telescope(min_altitude_deg=10.0)
    assert visibility_tasks.effective_altitude_floor(telescope, 30.0) == pytest.approx(30.0)
    assert visibility_tasks.effective_altitude_floor(telescope, 5.0) == pytest.approx(10.0)
    assert visibility_tasks.effective_altitude_floor(telescope, None) == pytest.approx(10.0)


def test_effective_altitude_fixed_pattern_noise_ignores_telescope_limit_when_disabled() -> None:
    """Verify a disabled telescope limit no longer constrains the floor."""
    telescope = _telescope(altitude_limits_enabled=False, min_altitude_deg=30.0)
    assert visibility_tasks.effective_altitude_floor(telescope, None) == pytest.approx(-90.0)
