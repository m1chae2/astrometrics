"""Purpose: Three calls that only the library's own scripts and tests use.

Description: `ProcessingPipelines` does not offer `stack_with_options`,
`detect_point_sources` or `tune_spectroscopy_calibration`. Only scripts inside
`astrometricslib` and tests call them, so they are plain functions here. Each
takes the `ProcessingPipelines` to work with as its first argument and does
what the method did. A script or test reaches them through
`astrometricslib._internal.processing_scripts`.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast

import numpy as np

from astrometricslib.models.quality.image_measurements import FoundStars
from astrometricslib.models.spectroscopy_calibration import (
    CalibrationLineFit,
    SpectroscopyCalibrationResult,
)
from astrometricslib.models.target import Target

if TYPE_CHECKING:
    from astrometricslib.api.processing import ProcessingPipelines
    from astrometricslib.models.processing_results import RunResult
    from astrometricslib.pipelines.shared.frame_choice import FrameChoice
    from astrometricslib.pipelines.stacking.stack_request import SirilOptions

__all__ = [
    "detect_point_sources",
    "stack_with_options",
    "tune_spectroscopy_calibration",
]


def stack_with_options(
    pipelines: ProcessingPipelines, target: Target, frames: FrameChoice, options: SirilOptions
) -> RunResult:
    """Stack frames with Siril settings that replace the configured ones.

    This is `processing.stacking.run` with its Siril settings chosen by the
    caller, for the scripts that compare one Siril setting with another.

    Parameters
    ----------
    pipelines : `ProcessingPipelines`
        The processing pipelines to work with.
    target : `Target`
        The target to stack.
    frames : `FrameChoice`
        The frames, in any form `processing.stacking.run` takes.
    options : `SirilOptions`
        The Siril settings for this stack only.

    Returns
    -------
    result : `RunResult`
        The job, the outcome and the stack.
    """
    from astrometricslib.pipelines.stacking.stack_request import stack_target

    return stack_target(
        target,
        frames,
        siril=options,
        catalog=pipelines._targets,
        calibration_library=pipelines._calibration._calibration_library,
        drivers=pipelines._drivers,
        measured_at=datetime.now(UTC),
    )


def detect_point_sources(
    pipelines: ProcessingPipelines,
    image_data: Any,
    threshold_sigma: float | None = None,
    fwhm: float | None = None,
) -> FoundStars:
    """Find stars (point sources) in an image's pixel data.

    This is `quality.blocks.measure_stars` with the astrometry run's finder,
    the library's one star search; this function only keeps the script call.

    Parameters
    ----------
    pipelines : `ProcessingPipelines`
        The processing pipelines to work with. Its settings give the camera
        profiles.
    image_data : `numpy.ndarray`
        2D pixel array to search.
    threshold_sigma : `float`, optional
        Detection threshold, in noise standard deviations above the
        background. Defaults to the star finder's registered threshold (5).
    fwhm : `float`, optional
        Expected star width (FWHM), in pixels. Defaults to the star width
        measured in the image, as the astrometry run sizes its finder.

    Returns
    -------
    detection : `FoundStars`
        The stars found, brightest first, with ``x`` and ``y`` in 1-based
        pixels (as in FITS and DS9) and the finder's ``flux``.
    """
    from astrometricslib.pipelines.stacking.building_blocks import find_image_stars

    found = find_image_stars(
        np.asarray(image_data), finder="astrometry", fwhm_px=fwhm, threshold_sigma=threshold_sigma
    )
    # Only the "daofind" finder can come back empty-handed (no measurable
    # sky); the astrometry finder always answers.
    return cast(FoundStars, found)


def tune_spectroscopy_calibration(
    pipelines: ProcessingPipelines,
    image_path: str,
    camera_id: str | None = None,
    star_x: float | None = None,
    star_y: float | None = None,
) -> SpectroscopyCalibrationResult:
    """Fit the spectroscope's physical model to one spectrum image.

    Parameters
    ----------
    pipelines : `ProcessingPipelines`
        The processing pipelines to work with.
    image_path : `str`
        Path to the spectroscopy FITS image to calibrate against.
    camera_id : `str`, optional
        The camera, used to look up its quantum-efficiency curve.
    star_x : `float`, optional
        Zero-order star's x pixel position, if already known.
    star_y : `float`, optional
        Zero-order star's y pixel position, if already known.

    Returns
    -------
    calibration_result : `SpectroscopyCalibrationResult`
        The fitted calibration values and how well they fit.
    """
    from astrometricslib.pipelines.spectroscopy.utilities.calibration_tuner import (
        SpectroscopyCalibrationTuner,
    )

    tuner = SpectroscopyCalibrationTuner(config=pipelines._config, drivers=pipelines._drivers)
    star_position = (star_x, star_y) if (star_x is not None and star_y is not None) else None
    summary = tuner.tune_calibration(image_path, camera_name=camera_id, star_pos=star_position)
    maximum_length = summary["max_extraction_length_px"]
    return SpectroscopyCalibrationResult(
        status=str(summary["status"]),
        camera_name=str(summary["camera_name"]),
        fitted_grating_distance_mm=float(summary["fitted_grating_distance_mm"]),
        fitted_dispersion_start_px=float(summary["fitted_dispersion_start_px"]),
        rms_error_nm=float(summary["rms_error_nm"]),
        detected_angle_deg=float(summary["detected_angle_deg"]),
        detailed_calibration=[
            CalibrationLineFit(
                feature=str(line["feature"]),
                extracted_index=int(line["extracted_index"]),
                pixel_offset=float(line["pixel_offset"]),
                target_wavelength_nm=float(line["target_wavelength_nm"]),
                calibrated_wavelength_nm=float(line["calibrated_wavelength_nm"]),
                deviation_nm=float(line["deviation_nm"]),
            )
            for line in summary["detailed_calibration"]
        ],
        max_extraction_length_px=None if maximum_length is None else float(maximum_length),
    )
