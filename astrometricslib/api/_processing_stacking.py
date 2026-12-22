"""Purpose: `StackingPipeline`, the processing sub-API's stacking pipeline.

Description: `StackingPipeline` is ``Astrometrics.processing.stacking``. It
stacks a target's frames (`run`), says what a stack would do without
stacking (`check_frames`) and measures and saves a camera's noise
(`record_sensor_noise`). Each method is a thin wrapper of one owner function,
which it names. A stacking run makes only the stack; the enhancement
pipeline (`processing.enhancement.run`) makes its picture.

The module also keeps `_library_stack_path` and `_subset_context`, which the
script call `stack_subset` uses through `ProcessingPipelines`.
"""

import logging
import os
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from astrometricslib.api._target_frames import _check_target
from astrometricslib.foundation.errors import InvalidArgumentError
from astrometricslib.foundation.jobs.runner import current_job_id
from astrometricslib.models.observatory_configuration import ObservatoryConfiguration
from astrometricslib.models.processing_results import FrameCheck, RunResult
from astrometricslib.models.quality.quality_summary import STACKING_PIPELINE_VERSION
from astrometricslib.models.sensor_noise_measurement import SensorNoiseMeasurement
from astrometricslib.models.target import Target
from astrometricslib.pipelines.shared.api_arguments import StackKind
from astrometricslib.pipelines.shared.frame_choice import FrameChoice
from astrometricslib.pipelines.shared.quality.pipeline_measurements import PipelineRunContext
from astrometricslib.pipelines.shared.stack_entries import newest_stack_path

if TYPE_CHECKING:
    from astrometricslib.api.processing import ProcessingPipelines

__all__ = ["StackingPipeline"]

logger = logging.getLogger(__name__)


class StackingPipeline:
    """Stack a target's frames, and check them before stacking.

    Parameters
    ----------
    pipelines : `ProcessingPipelines`
        The processing sub-API this pipeline belongs to.
    """

    def __init__(self, pipelines: ProcessingPipelines) -> None:
        self._pipelines = pipelines

    def run(
        self,
        target: Target,
        frames: FrameChoice | None = None,
        *,
        force: bool = False,
    ) -> RunResult:
        """Stack a target's light frames, as the app's Stack button does.

        The stacking stage sets aside bad frames, stacks, trims the noisy
        edges, records the quality summary and saves the target. It makes no
        preview picture: run `processing.enhancement.run` afterwards, as the
        app's Stack button does. An unchanged stack is kept unless ``force``
        is set. Imaging and spectroscopy frames are never mixed, and frames
        from two observatory configurations (two cameras, or two optics) are
        never stacked together.

        Owner: astrometricslib.pipelines.stacking.stack_request.stack_target

        Parameters
        ----------
        target : `Target`
            The target to stack.
        frames : `FrameChoice`, optional
            The frames to stack: the `Page` that ``targets.frames.query``
            returns, a list of frame records or a list of the target's frame
            paths. A page cut short is refused. To stack spectroscopy frames,
            choose them with ``filter="SPEC"``. Left out, every imaging
            light frame of the target.
        force : `bool`, optional
            Rebuild even if nothing changed since the stack on disk.

        Returns
        -------
        result : `RunResult`
            The job, the outcome and the stack. ``result.stack`` holds the
            stack file and its quality summary. A stack that was kept
            because nothing changed is ``"skipped"``.

        Notes
        -----
        Raises `InvalidArgumentError` if the frames come from more than one
        camera or optic, or mix imaging and spectral frames; the message
        names each group and its frame count. Raises `NotFoundError` if the
        target has no frame to stack, and `ProcessingError` if the stage
        finishes without making a stack.
        """
        from astrometricslib.pipelines.stacking.stack_request import stack_target

        pipelines = self._pipelines
        return stack_target(
            _check_target(target),
            frames,
            force=force,
            catalog=pipelines._targets,
            calibration_library=pipelines._calibration._calibration_library,
            drivers=pipelines._drivers,
            measured_at=datetime.now(UTC),
        )

    def check_frames(self, target: Target, frames: FrameChoice | None = None) -> FrameCheck:
        """Say what a stack would do with its frames, without stacking.

        The frames are chosen as in `run`. Then the frame checks the stack
        runs decide which frames it would set aside: clouds, trailed stars,
        a frame off the field, a minority gain setting, a different sky
        background, and frames an earlier run already set aside. A frame
        with an uneven sky but normal stars is kept and listed as flagged.
        For each exposure group of the frames that remain, the calibration
        choice the stack makes names its dark, bias and flat frames. Nothing
        is stacked, moved, stored or saved. The checks read every frame, so
        a large target takes a while. To check only the frame choice, use
        `astrometricslib.arguments.check_frame_choice`.

        Owner:
            astrometricslib.pipelines.stacking.stack_prediction.predict_target_stack

        Parameters
        ----------
        target : `Target`
            The target to check.
        frames : `FrameChoice`, optional
            The frames, in any form `run` takes. Left out, every imaging
            light frame of the target.

        Returns
        -------
        check : `FrameCheck`
            The counts, the first and last chosen file, the frames set aside
            and flagged with their reasons, each group's calibration choice,
            and the checks' warnings.

        Notes
        -----
        The errors are those of `run`.
        """
        from astrometricslib.pipelines.stacking.stack_prediction import predict_target_stack

        return predict_target_stack(
            _check_target(target), frames, calibration=self._pipelines._calibration._calibration_library
        )

    def record_sensor_noise(
        self,
        configuration: ObservatoryConfiguration,
        *,
        gain: int | None = None,
        offset: int | None = None,
        binning: int | None = None,
    ) -> SensorNoiseMeasurement:
        """Measure a camera's gain and read noise, and save them.

        The gain (electrons per ADU, where ADU is one step of the stored
        pixel value) comes from pairs of flat frames, and the read noise from
        pairs of bias frames, all taken at exactly this setting. A measured
        result is written into the camera's profile in the settings file, with
        a backup of the file first. Nothing is written when it could not be
        measured. The gain belongs to the sensor, so flats taken through any
        telescope serve; the set with the most frames is used, and the notes
        name it.

        Owner:
            astrometricslib.pipelines.stacking.sensor_noise_run.measure_camera_sensor_noise

        Parameters
        ----------
        configuration : `ObservatoryConfiguration`
            The equipment whose camera to measure.
        gain, offset, binning : `int`, optional
            The camera setting. One left out is filled when the library holds
            exactly one setting of the camera that fits. A left-out binning
            is otherwise 1; a left-out gain or offset otherwise raises
            `InvalidArgumentError`, which lists the settings the library
            holds.

        Returns
        -------
        measurement : `SensorNoiseMeasurement`
            The gain, read noise and their spreads, or the reason nothing was
            measured. ``saved`` says whether it was written.

        Raises
        ------
        InvalidArgumentError
            If ``configuration`` is not a configuration.

        Notes
        -----
        Raises `ConfigurationError` when the camera has no profile, or its
        profile still holds a gain in the old form.
        """
        from astrometricslib.models.quality.capture_setting import CaptureSetting
        from astrometricslib.pipelines.stacking.sensor_noise_run import measure_camera_sensor_noise

        if not isinstance(configuration, ObservatoryConfiguration):
            raise InvalidArgumentError(
                "Pass the ObservatoryConfiguration itself; turn an id into one with equipment.get(id)."
            )
        camera = configuration.camera
        return measure_camera_sensor_noise(
            self._pipelines._calibration._calibration_library,
            self._pipelines._config,
            camera,
            CaptureSetting(camera=camera.name, gain=gain, offset=offset, binning=binning),
            save=True,
        )


# -- The subset-stack noise measurements, bound by `ProcessingPipelines` --


def _library_stack_path(self: Any, target: Target, kind: StackKind, *, must_exist: bool = True) -> str:
    """Find the path of a target's library stack for the subset jobs.

    Parameters
    ----------
    target : `Target`
        The target.
    kind : {"imaging", "spectral"}
        Which stack.
    must_exist : `bool`, optional
        Raise when the target has no stack. When `False`, a target
        without a stack gets the path its stack would have, so a
        subset can still be stacked beside it.

    Returns
    -------
    path : `str`
        The library stack's path.
    """
    from astrometricslib.pipelines.stacking.post_processing.stack_quality_report import stack_path_of

    if must_exist:
        return stack_path_of(target, kind)
    newest = newest_stack_path(target, spectral=kind == "spectral")
    if newest:
        return newest
    folder = os.path.join(str(self._config.get_stacks_path()), "lights", target.id)
    tag = "_SPEC" if kind == "spectral" else ""
    return os.path.join(folder, f"{target.id.replace(' ', '_')}{tag}_Stacked.fits")


def _subset_context(target: Target, job_id: str | None) -> PipelineRunContext | None:
    """Make the shared facts of one subset-stack run.

    Parameters
    ----------
    target : `Target`
        The target.
    job_id : `str` or `None`
        The run's job id, if it recorded a job.

    Returns
    -------
    context : `PipelineRunContext`
        The context, stamped with the time now (the API layer reads the
        clock, the pipelines do not).
    """
    return PipelineRunContext.from_options(
        target.id,
        "stacking",
        STACKING_PIPELINE_VERSION,
        {"job_id": job_id or current_job_id(), "measured_at": datetime.now(UTC)},
    )
