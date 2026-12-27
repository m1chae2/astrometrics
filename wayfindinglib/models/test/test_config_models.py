"""Purpose: Unit tests for planning and correction configuration models.

Description: Verifies PlanningConfig and CorrectionConfig construct with
the documented default values.
"""

import pytest

from wayfindinglib.models.planning.planning_config import PlanningConfig
from wayfindinglib.models.session.correction_config import CorrectionConfig


def test_planning_config_defaults_match_documented_values() -> None:
    """Verify PlanningConfig's defaults match the documented values."""
    config = PlanningConfig()
    assert config.night_window_time_step_min == pytest.approx(5.0)
    assert config.twilight_sun_altitude_deg == pytest.approx(-18.0)
    assert config.dither_every_n_frames_default == 3
    assert config.dither_pixels_default == pytest.approx(3.0)
    assert config.mosaic_panel_overlap_pct == pytest.approx(10.0)


def test_correction_config_defaults_match_documented_values() -> None:
    """Verify CorrectionConfig's defaults match the documented values."""
    config = CorrectionConfig()
    assert config.alignment_iteration_limit == 3
