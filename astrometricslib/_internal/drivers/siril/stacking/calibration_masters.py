"""Purpose: Build, or reuse, the Siril master frames of one batch of lights.

Description: Photometry takes the same master dark, bias and flat out of its
frames as stacking does. `build_calibration_masters` stages the chosen frames
the way a stack does (`SirilStaging.stage_calibration_frames`), copies in the
masters the cache already holds, runs Siril only for the missing ones and
keeps those in the cache. No light frame is read.
"""

import logging
import os
import subprocess
from collections.abc import Callable
from typing import Any

from astrometricslib._internal.drivers.batch_calibration import BatchCalibration
from astrometricslib._internal.drivers.calibration_library import CalibrationLibrary
from astrometricslib._internal.drivers.siril.core.script_run import run_siril_script
from astrometricslib._internal.drivers.siril.stacking.image_processing import ImageProcessing
from astrometricslib._internal.drivers.siril.stacking.script_builders import (
    SIRIL_SCRIPT_PREAMBLE,
    StagedFrameCounts,
    build_master_calibration_commands,
)
from astrometricslib.foundation.config import AppConfiguration

__all__ = ["build_calibration_masters"]

# The longest a script that only builds master frames may run, once Siril has
# started. A hundred 24 megapixel bias frames take a few minutes; this leaves
# a wide margin without letting a stuck Siril hold its slot forever.
_MASTER_SCRIPT_TIMEOUT_SECONDS = 1800

# Siril runs none of a script's commands without a ``requires`` line. 1.2 is
# the first with ``set32bits``, which the preamble uses.
_SIRIL_REQUIREMENT = "requires 1.2.0"

# The staging folders and the file Siril writes each master to.
_MASTERS = {
    "bias": ("biases", "bias_stacked.fits"),
    "flat_bias": ("flat_biases", "flat_bias_stacked.fits"),
    "dark": ("darks", "dark_stacked.fits"),
    "flat": ("flats", "flat_stacked.fits"),
}


def build_calibration_masters(
    batch_calibration: BatchCalibration,
    folder: str,
    *,
    uses_color_filter_array: bool,
    assess_flats: Callable[[list[str], str | None], Any],
    library: CalibrationLibrary,
    config: AppConfiguration,
    job_logger: logging.Logger | logging.LoggerAdapter,
) -> dict[str, str]:
    """Give the master files for the frames chosen for one batch of lights.

    Parameters
    ----------
    batch_calibration : `BatchCalibration`
        The frames the calibration library chose.
    folder : `str`
        An empty folder of the caller's on the local disk. The masters stay in
        it; the caller removes it when done.
    uses_color_filter_array : `bool`
        Whether the lights come from a color sensor.
    assess_flats : `Callable`
        The stacking pipeline's flat measurement, which also says whether the
        master flat is blurred.
    library : `CalibrationLibrary`
        The library of calibration frames.
    config : `AppConfiguration`
        The settings, for the Siril program.
    job_logger : `logging.Logger` or `logging.LoggerAdapter`
        Logger for what happened.

    Returns
    -------
    masters : `dict` [`str`, `str`]
        The master file of each kind that could be had (``"dark"``,
        ``"bias"``, ``"flat"``). A kind with no frames, or one that Siril
        could not build, is left out.
    """
    session = ImageProcessing(config=config, calibration_library=library)
    for name in (*(staged for staged, _ in _MASTERS.values()), "process"):
        os.makedirs(os.path.join(folder, name), exist_ok=True)
    session.stage_calibration_frames(folder, batch_calibration, job_logger.info, job_logger.warning)
    staged = {kind: len(os.listdir(os.path.join(folder, name))) for kind, (name, _) in _MASTERS.items()}
    counts = StagedFrameCounts(
        biases=staged["bias"],
        darks=staged["dark"],
        flats=staged["flat"],
        lights=0,
        flat_biases=staged["flat_bias"],
    )
    restored, smoothing_sigma, counts = session.assess_and_restore_masters(
        folder,
        counts,
        uses_color_filter_array,
        batch_calibration.camera,
        assess_flats,
        job_logger,
    )
    commands = build_master_calibration_commands(
        folder, counts, restored, uses_color_filter_array, smoothing_sigma
    )
    built = False
    if commands:
        try:
            built = run_siril_script(
                folder,
                [_SIRIL_REQUIREMENT, *SIRIL_SCRIPT_PREAMBLE, *commands],
                session.siril_executable,
                timeout_seconds=_MASTER_SCRIPT_TIMEOUT_SECONDS,
                offline=True,
                script_name="calibration_masters",
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            job_logger.info("Siril could not build the master frames: %s", error)
        if built:
            session.store_calibration_masters_in_cache(folder, job_logger=job_logger)

    process_folder = os.path.join(folder, "process")
    master_names = {file_name for _, file_name in _MASTERS.values()}
    # The converted sequences are large and no longer needed.
    for entry in os.scandir(process_folder):
        if entry.name not in master_names and entry.is_file():
            os.remove(entry.path)
    masters = {}
    for kind, (_, file_name) in _MASTERS.items():
        path = os.path.join(process_folder, file_name)
        if kind != "flat_bias" and (built or kind in restored) and os.path.exists(path):
            masters[kind] = path
    return masters
