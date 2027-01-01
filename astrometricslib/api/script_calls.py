"""Purpose: The grating calibration call that only tests and private code use.

Description: `ProcessingPipelines` does not offer
`tune_spectroscopy_calibration`, so it is a plain function here. It takes the
`ProcessingPipelines` to work with as its first argument. It is reached through
`astrometricslib._internal.processing_scripts`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from astrometricslib.models.spectroscopy_calibration import (
    CalibrationLineFit,
    SpectroscopyCalibrationResult,
)

if TYPE_CHECKING:
    from astrometricslib.api.processing import ProcessingPipelines

__all__ = [
    "tune_spectroscopy_calibration",
]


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
