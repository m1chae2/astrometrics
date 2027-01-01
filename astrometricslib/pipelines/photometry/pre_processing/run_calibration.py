"""Purpose: Choose and build the calibration of a photometry run's frames.

Description: The frames of one night that share filter, exposure and camera
setting are one batch, as a set of stacked frames is. For each batch the
stacker's chooser (`batch_calibration.choose_batch_calibration`) picks the
dark, bias and flat frames, and the stacker's master step builds or reuses
the Siril masters (`calibration_masters.build_calibration_masters`). A flat
of another telescope is not used. What a batch could not get is said once in
the job's warnings.
"""

import dataclasses
import logging
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from astrometricslib._internal.drivers.batch_calibration import BatchCalibration, choose_batch_calibration
from astrometricslib._internal.drivers.calibration_library import CalibrationLibrary, CalibrationSelection
from astrometricslib._internal.drivers.camera_profile_store import resolve_camera_profile
from astrometricslib._internal.drivers.fits_access import FITS_READ_ERRORS, read_header
from astrometricslib._internal.drivers.observatory_configuration_store import frame_telescope_name
from astrometricslib._internal.drivers.siril.stacking.calibration_masters import build_calibration_masters
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.models.target import FrameRecord
from astrometricslib.pipelines.photometry.pre_processing.pixel_calibration import FrameCalibration
from astrometricslib.pipelines.photometry.run_warnings import SESSION_NOTICE_LOG_EXTRA
from astrometricslib.pipelines.shared.stack_sidecar import file_stamp
from astrometricslib.pipelines.stacking.pre_processing.flat_calibration import assess_flats

__all__ = [
    "CalibrationBatch",
    "choose_calibration_batches",
    "describe_calibration_choice",
    "prepare_run_calibration",
]

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CalibrationBatch:
    """The frames of one night that are calibrated alike.

    Attributes
    ----------
    session_id : `str`
        The night's session.
    shape : `tuple` [`int`, `int`]
        The frames' rows and columns.
    bayer_pattern : `str` or `None`
        The color pattern of the sensor, `None` for a monochrome camera.
    frames : `tuple` [`FrameRecord`, ...]
        The frames.
    choice : `BatchCalibration`
        The dark, bias and flat frames the calibration library picked.
    """

    session_id: str
    shape: tuple[int, int]
    bayer_pattern: str | None
    frames: tuple[FrameRecord, ...]
    choice: BatchCalibration


def _frame_layout(path: str) -> tuple[tuple[int, int], str | None] | None:
    """Read a frame's size and color pattern from its header.

    Returns
    -------
    layout : `tuple` or `None`
        ``((rows, columns), pattern)``, or `None` when the file cannot be read.
    """
    try:
        header = read_header(path)
    except FITS_READ_ERRORS:
        return None
    pattern = str(header.get("BAYERPAT") or "").strip().upper()
    return (int(header.get("NAXIS2", 0)), int(header.get("NAXIS1", 0))), pattern or None


def choose_calibration_batches(
    sessions: Sequence[Any], frames_by_path: Mapping[str, FrameRecord], library: CalibrationLibrary
) -> list[CalibrationBatch]:
    """Group each night's frames and choose each group's calibration frames.

    Nothing is staged or written.

    Parameters
    ----------
    sessions : `Sequence` [`TargetSession`]
        The nights of the run.
    frames_by_path : `Mapping` [`str`, `FrameRecord`]
        The frame record of each path.
    library : `CalibrationLibrary`
        The library of calibration frames.

    Returns
    -------
    batches : `list` [`CalibrationBatch`]
        The batches, night by night. A frame with no record or whose header
        cannot be read is in none.
    """
    batches = []
    for session in sessions:
        groups: dict[tuple[Any, ...], list[FrameRecord]] = {}
        for path in session.frame_paths:
            frame = frames_by_path.get(path)
            layout = None if frame is None else _frame_layout(path)
            if frame is None or layout is None:
                continue
            capture = frame.capture
            focal_length = None if capture.focal_length_mm is None else round(capture.focal_length_mm)
            key = (
                capture.filter,
                capture.exposure_s,
                capture.gain,
                capture.offset,
                capture.binning,
                capture.camera,
                focal_length,
                frame.configuration_id,
                *layout,
            )
            groups.setdefault(key, []).append(frame)
        for key, frames in groups.items():
            shape, pattern = key[-2:]
            choice = choose_batch_calibration(
                library, frames, sorted(frame.path for frame in frames), flag_log_level=logging.DEBUG
            )
            telescope = frame_telescope_name(frames[0], library.app_config)
            # The chooser falls back to the first telescope's flats when this
            # one has none. A flat shows its own telescope's vignetting.
            if telescope and library.flat_frames and not library.flat_frames.get(telescope):
                choice = dataclasses.replace(choice, flat=CalibrationSelection([]))
            batches.append(CalibrationBatch(session.id, shape, pattern, tuple(frames), choice))
    return batches


def describe_calibration_choice(batches: Sequence[CalibrationBatch]) -> list[Any]:
    """Describe the chosen calibration files, to see when they change.

    Parameters
    ----------
    batches : `Sequence` [`CalibrationBatch`]
        The batches.

    Returns
    -------
    description : `list`
        For each batch, its night and the size and change time of each dark,
        bias and flat file.
    """
    return [
        [
            batch.session_id,
            *(
                sorted([path, file_stamp(path)] for path in selection.frames)
                for selection in (batch.choice.dark, batch.choice.bias, batch.choice.flat)
            ),
        ]
        for batch in batches
    ]


def _bias_level_adu(batch: CalibrationBatch, config: AppConfiguration) -> float | None:
    """Give the camera profile's bias level for a batch's setting.

    Returns
    -------
    level : `float` or `None`
        The level in ADU, or `None` when the profile has none.
    """
    capture = batch.frames[0].capture
    stored = resolve_camera_profile(capture.camera, config).bias_level_for(
        capture.gain, capture.offset or 0, capture.binning
    )
    return None if stored is None else float(stored.bias_level_adu.value)


def _fitting_masters(masters: Mapping[str, str], shape: tuple[int, int]) -> dict[str, str]:
    """Keep the masters that have the frames' size.

    Returns
    -------
    masters : `dict` [`str`, `str`]
        The masters whose rows and columns match.
    """
    fitting = {}
    for kind, path in masters.items():
        layout = _frame_layout(path)
        if layout is not None and layout[0] == shape:
            fitting[kind] = path
    return fitting


def prepare_run_calibration(
    batches: Sequence[CalibrationBatch],
    *,
    library: CalibrationLibrary,
    config: AppConfiguration,
    folder: str,
) -> dict[str, FrameCalibration]:
    """Build the masters of a run's batches and say what is missing.

    Parameters
    ----------
    batches : `Sequence` [`CalibrationBatch`]
        The batches of `choose_calibration_batches`.
    library : `CalibrationLibrary`
        The library of calibration frames.
    config : `AppConfiguration`
        The settings.
    folder : `str`
        An empty folder on the local disk for the masters. It must stay until
        the frames are measured.

    Returns
    -------
    calibrations : `dict` [`str`, `FrameCalibration`]
        The calibration of each frame path of the batches.
    """
    # The stacker's own messages about the flat frames stay in the job log;
    # the job's warnings are the sentences below.
    job_logger = logging.LoggerAdapter(logger, SESSION_NOTICE_LOG_EXTRA)
    built: dict[tuple[Any, ...], dict[str, str]] = {}
    frames: dict[str, FrameCalibration] = {}
    # Ordered, and each sentence once.
    missing: dict[str, None] = {}
    other_settings: dict[str, None] = {}
    for batch in batches:
        choice = batch.choice
        selections = (choice.dark, choice.bias, choice.flat)
        key = (
            *(tuple(selection.frames) for selection in selections),
            choice.camera,
            batch.bayer_pattern,
            batch.shape,
        )
        if key not in built:
            masters: dict[str, str] = {}
            if any(selection.frames for selection in selections):
                masters = build_calibration_masters(
                    choice,
                    os.path.join(folder, str(len(built))),
                    uses_color_filter_array=batch.bayer_pattern is not None,
                    assess_flats=assess_flats,
                    library=library,
                    config=config,
                    job_logger=job_logger,
                )
            built[key] = _fitting_masters(masters, batch.shape)
        masters = built[key]
        calibration = FrameCalibration(
            dark_path=masters.get("dark"),
            bias_path=masters.get("bias"),
            flat_path=masters.get("flat"),
            bias_level_adu=_bias_level_adu(batch, config),
            bayer_pattern=batch.bayer_pattern,
        )
        frames.update((frame.path, calibration) for frame in batch.frames)

        other_settings.update(
            dict.fromkeys(flag for selection in selections for flag in selection.setting_flags)
        )
        if calibration.flat_path is None:
            missing[f"No matching flats for {batch.frames[0].capture.filter.value}"] = None
        if calibration.dark_path is None:
            if calibration.bias_path is None:
                missing["No matching dark or bias"] = None
            else:
                missing[f"No matching dark at {choice.exposure_s:g} s, bias used"] = None
    for sentence in (*missing, *other_settings):
        logger.warning(sentence)
    return frames
