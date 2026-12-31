"""Purpose: `StackingPipeline`, the processing sub-API's stacking pipeline.

Description: `StackingPipeline` is ``Astrometrics.processing.stacking``. It
stacks a target's frames (`run`), says what a stack would do without stacking
and what more exposure would do (`check_frames`), predicts how clear faint
stars are at other total exposures (`predict_signal_to_noise`), measures how
much each doubling of the frames helped (`measure_noise_curve`), compares a
stack with
the one before (`compare`), and measures and saves a camera's noise
(`record_sensor_noise`). Each method is a thin wrapper of one owner function,
which it names. A stacking run makes only the stack; the enhancement pipeline
(`processing.enhancement.run`) makes its picture.
"""

import copy
import logging
import math
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from astrometricslib.api._target_frames import _check_target
from astrometricslib.foundation.enums import FilterType
from astrometricslib.foundation.errors import InvalidArgumentError
from astrometricslib.foundation.jobs.runner import background_job
from astrometricslib.models.observatory_configuration import ObservatoryConfiguration
from astrometricslib.models.processing_results import FrameCheck, NoiseCurve, PlannedExposures, RunResult
from astrometricslib.models.quality.quality_reports import StackQualityReport
from astrometricslib.models.sensor_noise_measurement import SensorNoiseMeasurement
from astrometricslib.models.target import Target
from astrometricslib.pipelines.shared.frame_choice import FrameChoice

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
        save: bool = True,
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
        save : `bool`, optional
            `False` makes the stack without saving it: the library, its
            files and ``target`` stay as they were. It also works while the
            app or another program is using the library. The stack is always
            built, as with ``force``. See the notes.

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

        With ``save=False`` the run works on a temporary copy of the
        library, which needs free disk space for its database. A bad frame is
        left out of the stack and its file is not moved.
        ``result.stack.stacked_image`` names the new file, and the files made
        with it are beside it. They are removed when the program that made
        them ends, so copy what you want to keep. ``result.notes`` lists the
        checks that failed. The stack can be given to the other pipelines
        with ``save=False``; with ``save=True`` they refuse it.
        """
        from astrometricslib.pipelines.stacking.stack_request import stack_target

        pipelines = self._pipelines
        if not save:
            # A run fills in measurements on the records it works on.
            target, frames = copy.deepcopy((_check_target(target), frames))
            for stack in target.stacks:
                # The save gives each stack a reader of the copied library.
                stack._detection_reader = None
            return pipelines._run_unsaved(
                None,
                lambda copied, _stack: copied.stacking.run(target, frames, force=True),
                target_id=target.id,
            )
        return stack_target(
            _check_target(target),
            frames,
            force=force,
            catalog=pipelines._targets,
            calibration_library=pipelines._calibration._calibration_library,
            drivers=pipelines._drivers,
            measured_at=datetime.now(UTC),
        )

    def check_frames(
        self,
        target: Target,
        frames: FrameChoice | None = None,
        *,
        planned: PlannedExposures | None = None,
    ) -> FrameCheck:
        """Say what a stack would do with its frames, or with more exposure.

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

        With ``planned``, the result also says how much less noise the stack
        would have after those exposures. That comes from the finished stack
        and stored measurements. With ``planned`` and no ``frames``, the
        forecast is all that is made and no frame file is opened.

        Owner:
            astrometricslib.pipelines.stacking.stack_prediction.predict_target_stack

        Parameters
        ----------
        target : `Target`
            The target to check.
        frames : `FrameChoice`, optional
            The frames, in any form `run` takes. Left out, every imaging
            light frame of the target, or none when ``planned`` is given.
        planned : `PlannedExposures`, optional
            Exposures not taken yet: how many, how long, and if you know
            them the sky, the setup and the filter.

        Returns
        -------
        check : `FrameCheck`
            The counts, the first and last chosen file, the frames set aside
            and flagged with their reasons, each group's calibration choice,
            and the checks' warnings. ``forecast`` holds the noise, the
            faintest star and the total exposure after the planned
            exposures, and whether one more hour after them still helps. It
            is `None` without ``planned``, or with no stack to add to.

        Notes
        -----
        The errors are those of `run`.
        """
        from astrometricslib.pipelines.stacking.stack_prediction import predict_target_stack

        pipelines = self._pipelines
        return predict_target_stack(
            _check_target(target),
            frames,
            calibration=lambda: pipelines._calibration._calibration_library,
            config=pipelines._config,
            planned=planned,
        )

    def predict_signal_to_noise(
        self,
        target: Target,
        exposures_s: Sequence[float],
        *,
        configuration_id: str | None = None,
        filter: FilterType | None = None,
    ) -> list[float] | None:
        """Predict how clear faint stars are with more or less exposure.

        This is the curve behind `check_frames` with ``planned``: from the
        finished stack and stored measurements, at once, with no frame read and
        nothing saved. It uses the sky of the stack's own frames for every
        exposure. `measure_noise_curve` measures such a curve from the frames.

        Owner:
            astrometricslib.pipelines.stacking.noise_forecast.predict_signal_to_noise

        Parameters
        ----------
        target : `Target`
            The target.
        exposures_s : `~collections.abc.Sequence` [`float`]
            Total exposures, in seconds, each above 0. They may be shorter or
            longer than the stack's exposure.
        configuration_id : `str` or `None`, optional
            The equipment setup of the stack. Left out, the setup of the stack
            with the most exposure.
        filter : `FilterType` or `None`, optional
            The filter of the stack. Left out, the filter of that stack.

        Returns
        -------
        ratios : `list` [`float`] or `None`
            For each exposure, the signal-to-noise ratio of a faint star over
            its ratio in today's stack: 1 at the stack's own exposure, 2 means
            twice as clear. When the part of the noise that stays is not known
            (``stack.quality.noise_over_predicted`` is `None`), these are the
            best case. `None` when the target has no stack of that setup and
            filter, or the exposure of the stack is not known.

        Raises
        ------
        InvalidArgumentError
            If an exposure is not above 0.
        """
        from astrometricslib.pipelines.stacking.noise_forecast import predict_signal_to_noise

        if any(not (math.isfinite(exposure_s) and exposure_s > 0) for exposure_s in exposures_s):
            raise InvalidArgumentError("Each exposure must be above 0 seconds.")
        return predict_signal_to_noise(
            _check_target(target),
            exposures_s,
            self._pipelines._config,
            configuration_id=configuration_id,
            filter=filter,
        )

    @background_job("diagnostics", grace_period_seconds=20.0)
    def measure_noise_curve(self, target: Target, frames: FrameChoice | None = None) -> NoiseCurve:
        """Measure how much clearer faint stars get as frames are added.

        Shows whether more frames still help a target. The frames are lined
        up once, and then all of them, half, a quarter and so on are stacked
        and measured, in mixed order so that a change of the sky during the
        night does not look like a gain. The stacks are made in a temporary
        folder and removed: the target, its stack and its files stay as they
        are. It took about a minute and a half for 94 frames of 9 million
        pixels, and needs about 0.2 GB of free disk space for each such
        frame. `check_frames` with ``planned`` gives a forecast at once, from
        stored numbers.

        Owner:
            astrometricslib.pipelines.stacking.noise_curve.measure_target_noise_curve

        Parameters
        ----------
        target : `Target`
            The target.
        frames : `FrameChoice`, optional
            The frames, in any form `run` takes. Left out, every imaging
            light frame of the target. Frames of several cameras, optics or
            filters are refused. Of several exposures, gains, offsets or
            binnings, only the largest group is used, and ``notes`` says so.

        Returns
        -------
        curve : `NoiseCurve`
            ``points`` lists the stacks, fewest frames first, each with its
            ``frame_count``, ``exposure_s`` and ``relative_signal_to_noise``.
            That last value is relative: it is 1 for the first point, and 2
            means faint stars are twice as clear as there. Its error,
            ``relative_signal_to_noise_err``, is `None` for the first point.
            It covers which stars and patches of sky were measured, not
            which frames happen to be in the smallest stacks.
            ``last_doubling_gain`` is what the last doubling of the frames
            gave (0.31 is 31% clearer; 0.41 is the most when all noise is
            random), and ``last_doubling_gain_err`` its error. ``notes`` says
            what was left out or fits only roughly.

        Notes
        -----
        Raises `InvalidArgumentError` for spectra, a color camera or fewer
        than four frames, and `ProcessingError` if Siril fails or does not
        answer in time, or the field has too few stars or too little empty
        sky. The other errors are those of `run`.
        """
        from astrometricslib.pipelines.stacking.noise_curve import measure_target_noise_curve

        pipelines = self._pipelines
        return measure_target_noise_curve(
            _check_target(target),
            frames,
            calibration=lambda: pipelines._calibration._calibration_library,
            config=pipelines._config,
        )

    @background_job("diagnostics", grace_period_seconds=20.0)
    def compare(self, target: Target, *, stack: str | None = None) -> StackQualityReport:
        """Compare a target's stack with the one it replaced.

        Owner:
            astrometricslib.pipelines.stacking.post_processing.stack_measurement.measure_stack

        A restack keeps the stack it replaced in the ``_previous`` folder.
        Both stacks are measured the same way: the sky level, the noise in
        empty sky, how flat the sky is across the frame, and the star width.
        The noise is measured in the same patches of empty sky. A number that
        cannot be measured is reported as not measured, with the reason. The
        result does not pick a winner, because that depends on what the
        change was for: new flats should lower the flatness number and leave
        the noise alone, and more frames should do the opposite. A stack with
        no sky coordinates is plate solved first, which can take about ten
        minutes when it fails.

        Parameters
        ----------
        target : `Target`
            The target.
        stack : `str`, optional
            The path of one of its stacks, such as its spectral stack (whose
            noise is then not measured). The newest image stack when left out.

        Returns
        -------
        report : `StackQualityReport`
            ``comparison`` holds the numbers of both stacks (``before`` is
            the previous one), the change in each, and one plain sentence for
            each. It is `None` when no previous stack is kept, and ``notes``
            says so.

        Notes
        -----
        Raises `NotFoundError` if the stack file does not exist or the target
        has no stack.
        """
        from astrometricslib.pipelines.stacking.post_processing.stack_measurement import measure_stack

        return measure_stack(
            _check_target(target), stack=stack, compare_to="previous", drivers=self._pipelines._drivers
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
