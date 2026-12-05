"""Purpose: Check that spectroscopy takes its camera from the stack it reads.

Description: The default observatory configuration only fills in missing
information. It never decides how a named stack is processed. These tests
clear the default and run the spectroscopy adapter and the frame-by-frame
extraction on images whose header names a camera, and check that the
camera's own spectroscopy settings (pixel size, grating distance) are the
ones loaded.
"""

from pathlib import Path
from typing import Any

import numpy as np
import pytest
from astropy.io import fits

from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.models.target import StackConfigurationResult, Target
from astrometricslib.pipelines.pipeline_base import PipelineRequest, Result
from astrometricslib.pipelines.spectroscopy import pipeline as spectroscopy_pipeline
from astrometricslib.pipelines.spectroscopy import runner
from astrometricslib.pipelines.spectroscopy.pre_processing import zero_order_placement

CAMERA = "ZWO CCD ASI533MM Pro"
"""The camera as a capture program spells it, an alias of the settings name."""


def _write_spectral_stack(path: Path) -> str:
    """Write a small spectral stack whose header names the test camera.

    Parameters
    ----------
    path : `Path`
        Where to write it.

    Returns
    -------
    path : `str`
        The file written.
    """
    header = fits.Header()
    header["INSTRUME"] = CAMERA
    header["FOCALLEN"] = 405.0
    fits.PrimaryHDU(np.zeros((100, 100), dtype=np.float32), header=header).writeto(path)
    return str(path)


@pytest.fixture
def built_pipelines(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Clear the default configuration and record each pipeline built.

    The real pipeline is built, so its settings come from the real
    configuration loader. Its extraction is replaced by one that finds
    nothing, and so are the zero-order search and the star placement.

    Returns
    -------
    built : `list`
        Every pipeline built, in order.
    """
    monkeypatch.setattr(AppConfiguration, "get_primary_camera_name", lambda self: None)
    built: list[Any] = []
    real_pipeline = spectroscopy_pipeline.SpectroscopyPipeline

    class _RecordingPipeline(real_pipeline):
        """The real pipeline, recorded when built, that extracts nothing."""

        def __init__(self, *arguments: Any, **keywords: Any) -> None:
            """Build the real pipeline and record it."""
            super().__init__(*arguments, **keywords)
            built.append(self)

        def process(self, context: Any, limit: Any = None, target_star_ids: Any = ()) -> list:
            """Extract nothing.

            Returns
            -------
            stars : `list`
                Empty.
            """
            return []

    monkeypatch.setattr(spectroscopy_pipeline, "SpectroscopyPipeline", _RecordingPipeline)
    monkeypatch.setattr(zero_order_placement, "find_zero_order_seeds", lambda *_args: [])
    monkeypatch.setattr(zero_order_placement, "place_zero_orders", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(runner, "_registration_reference_candidates", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(runner, "_recover_extended_source_hint", lambda *_args: None)
    monkeypatch.setattr(
        runner, "record_and_flag_spectroscopy_stars", lambda *_args, **_kwargs: ([], None, [])
    )
    return built


def _assert_camera_settings_loaded(pipeline: Any) -> None:
    """Check that a pipeline holds the test camera's own settings.

    Parameters
    ----------
    pipeline : `SpectroscopyPipeline`
        The pipeline built for the run.
    """
    camera = pipeline.config.camera
    # The header's alias is spelled as the camera's settings section is.
    assert camera.name == "ZWO ASI533MM Pro"
    # The ASI533MM Pro section gives these. With no camera the placeholder
    # sensor is used and the grating distance is 0, so no spectrum can be
    # extracted.
    assert camera.sensor_width_px == 3008
    assert camera.grating_distance_mm > 0.0


def test_the_spectral_stack_names_the_camera_with_no_default(tmp_path: Path, built_pipelines: list) -> None:
    """Verify the adapter loads the stack's camera when no default is set."""
    spectral = _write_spectral_stack(tmp_path / "spectral.fits")
    target = Target(
        id="Vega",
        stacks=[
            StackConfigurationResult(
                configuration_key="main", filter="Star Analyzer 200", stacked_image=spectral
            )
        ],
    )

    request = PipelineRequest(target=target, catalog_access=None, path=spectral, options={})
    runner.SpectroscopyPipelineAdapter().run(request, Result())

    assert len(built_pipelines) == 1
    _assert_camera_settings_loaded(built_pipelines[0])


def test_the_stack_entry_names_the_camera_when_the_header_does_not(
    tmp_path: Path, built_pipelines: list
) -> None:
    """Verify the stack entry's camera is used when the header has none."""
    path = tmp_path / "spectral.fits"
    fits.PrimaryHDU(np.zeros((100, 100), dtype=np.float32)).writeto(path)
    target = Target(
        id="Vega",
        stacks=[
            StackConfigurationResult(
                configuration_key="main", camera=CAMERA, filter="Star Analyzer 200", stacked_image=str(path)
            )
        ],
    )

    request = PipelineRequest(target=target, catalog_access=None, path=str(path), options={})
    runner.SpectroscopyPipelineAdapter().run(request, Result())

    _assert_camera_settings_loaded(built_pipelines[0])


def test_each_frame_of_a_session_uses_the_runs_camera(
    tmp_path: Path, built_pipelines: list, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify the frame-by-frame extraction loads the camera it is given."""
    from astrometricslib.pipelines.spectroscopy import batch

    frame = _write_spectral_stack(tmp_path / "frame.fits")
    monkeypatch.setattr(batch, "_project_session_stars_to_frame_pixels", lambda *_args: [object()])
    monkeypatch.setattr(
        spectroscopy_pipeline.SpectroscopyPipeline, "process_image", lambda *_args, **_kwargs: []
    )
    header = {
        "CTYPE1": "RA---TAN",
        "CTYPE2": "DEC--TAN",
        "CRPIX1": 50.0,
        "CRPIX2": 50.0,
        "CRVAL1": 279.0,
        "CRVAL2": 38.0,
        "CD1_1": -5e-4,
        "CD1_2": 0.0,
        "CD2_1": 0.0,
        "CD2_2": 5e-4,
    }

    result = batch._extract_frame_spectra(frame, "Vega", [object()], header, True, CAMERA)

    assert result["status"] == "success", result["error"]
    _assert_camera_settings_loaded(built_pipelines[0])
