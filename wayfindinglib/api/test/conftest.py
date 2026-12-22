"""Purpose: Shared fixtures for the facade tests.

Description: Builds an isolated `Observatory` with one complete rig
(a telescope, an imaging camera, a guide scope and a guide camera), backed by
a temporary configuration, Butler and log database.
"""

from pathlib import Path

import pytest

from astrometricslib import AppConfiguration
from wayfindinglib.analytics import capture_history, night_index
from wayfindinglib.api.observatory import Observatory
from wayfindinglib.api.test.capture_night_helpers import Library
from wayfindinglib.drivers.butler import DiskButler
from wayfindinglib.tasks.control_tasks import night_analysis


@pytest.fixture
def observatory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Observatory:
    """Build an isolated `Observatory` with one complete rig.

    Returns
    -------
    observatory : `Observatory`
        Backed by a temporary configuration, Butler and log database.
    """
    config_path = tmp_path / "astrometrics.config.toml"
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: config_path)
    config = AppConfiguration()
    (tmp_path / "science_library").mkdir()
    config.update_config({
        "Wayfinding Library": {"path": str(tmp_path / "wayfinding_library")},
        "Image Library": {"path": str(tmp_path / "science_library")},
        "Observatory.Telescope": {"models": "Short", "active_telescope": "Short"},
        "Observatory.Telescope.Short": {"focal_length_mm": "400.0", "focal_ratio": "5.0"},
        "Observatory.GuideScope": {"models": "Guide 120", "active_guide_scope": "Guide 120"},
        "Observatory.GuideScope.Guide 120": {"focal_length_mm": "120.0", "aperture_mm": "30"},
        "Observatory.Camera": {
            "models": "Main A, Guider",
            "default_primary_camera": "Main A",
            "default_guide_camera": "Guider",
        },
        "Observatory.Camera.Main A": {
            "pixel_size_μm": "3.76",
            "sensor_width_px": "3008",
            "sensor_height_px": "3008",
        },
        "Observatory.Camera.Guider": {
            "pixel_size_μm": "3.75",
            "sensor_width_px": "1280",
            "sensor_height_px": "960",
        },
    })
    return Observatory(config=config, butler=DiskButler(app_config=config))


@pytest.fixture
def library(observatory: Observatory, monkeypatch: pytest.MonkeyPatch) -> Library:
    """Replace the science library's frame records with a synthetic library.

    Returns
    -------
    library : `Library`
        Fill its `frames` before analysing a night.
    """
    synthetic = Library()
    monkeypatch.setattr(
        night_analysis,
        "capture_library",
        lambda context, telescope_name, camera_name, cache, targets=None: synthetic.frames,
    )
    # The list of nights reads the same frames through the night index.
    monkeypatch.setattr(
        night_index,
        "read_night_frames",
        lambda context: [
            night_index.NightFrame(
                capture_history.night_of(frame),
                frame.target_id,
                frame.path,
                frame.exposure_s,
                frame.is_spectral,
            )
            for frame in synthetic.frames
        ],
    )
    monkeypatch.setattr(
        night_index,
        "subjects_with_background",
        lambda context, target_ids: frozenset(
            frame.path for frame in synthetic.frames if frame.background_adu is not None
        ),
    )
    return synthetic
