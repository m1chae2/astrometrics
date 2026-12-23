"""Purpose: `QualityFrames` and `QualityStacks`, the live quality checks.

Description: `QualityFrames` is ``astrometrics.quality.frames``. It measures
raw frames (in the library or not) and records a target's frame measurements.
`QualityStacks` is ``astrometrics.quality.stacks``. It gives a text that
changes when the library's stack data do. Each method is a thin wrapper of one
owner function, which its docstring names.
"""

import os
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

from astrometricslib._internal.drivers.driver_set import Drivers
from astrometricslib.foundation.arguments import check_include
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.foundation.errors import InvalidArgumentError
from astrometricslib.foundation.jobs.runner import background_job
from astrometricslib.models.quality.frame_measurement_summary import FrameMeasurementSummary
from astrometricslib.models.quality.quality_reports import FrameQualityReport
from astrometricslib.models.target import Target
from astrometricslib.pipelines.shared.api_arguments import TargetLookup
from astrometricslib.pipelines.shared.frame_choice import FrameChoice

__all__ = ["QualityFrames", "QualityStacks"]


def _check_target(target: Target) -> Target:
    """Refuse a subject that is not a `Target`.

    Parameters
    ----------
    target : `Target`
        The subject a method was given.

    Returns
    -------
    target : `Target`
        The same target.

    Raises
    ------
    InvalidArgumentError
        If ``target`` is not a `Target` (an id goes through
        ``targets.get`` first).
    """
    if not isinstance(target, Target):
        raise InvalidArgumentError("Pass the Target itself; turn an id into one with targets.get(id).")
    return target


class QualityFrames:
    """Measure and record raw frames.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings.
    targets : `TargetLookup`, optional
        The target catalog, which saves the measurement stamps `record`
        sets on a target's frames.
    calibration_library : `Callable`, optional
        Gives the calibration library, for the bias frames.
    drivers : `Drivers`, optional
        The outside services, for the spectrum check.
    """

    def __init__(
        self,
        config: AppConfiguration,
        targets: TargetLookup | None = None,
        calibration_library: Callable[[], Any] | None = None,
        drivers: Drivers | None = None,
    ) -> None:
        self._config = config
        self._targets = targets
        self._calibration_library_provider = calibration_library
        self._drivers = drivers

    def _calibration_library(self) -> Any:
        """Give the calibration library, which holds the bias frames.

        Returns
        -------
        library : `CalibrationLibrary`
            The library.

        Raises
        ------
        InvalidArgumentError
            If this object was built without one.
        """
        if self._calibration_library_provider is None:
            raise InvalidArgumentError("This quality object was built without a calibration library.")
        return self._calibration_library_provider()

    @background_job("diagnostics", grace_period_seconds=20.0)
    def measure(
        self,
        frames: FrameChoice,
        *,
        include: Sequence[str] | None = None,
        trend_frames: int | None = None,
        trend_threshold_pct: float | None = None,
        bias_level_adu: float | None = None,
        predict_exposure_s: float | None = None,
    ) -> FrameQualityReport:
        """Measure raw frames, in the library or not, storing nothing.

        Owner:
            astrometricslib.pipelines.stacking.frame_quality_report.measure_frame_quality

        Whether the frames are imaging or spectrum frames is worked out from
        their filters; a mix is refused. Imaging frames get the batch check:
        star count, width and roundness, trailing, sky level, saturation and
        the jump from the frame before, with the frames that stand out
        flagged and the slow drifts across the newest frames. With
        ``include=["metrics"]`` they also get the frame metric set that
        `record` stores (star width and shape, sky brightness and noise in
        electrons, background level, saturation, temperatures), so the
        numbers agree with the stored ones; this takes about 4 s a frame.
        Spectrum frames get the spectrum check: for each, the zero-order
        star, the streak's tilt and width, the sky level, the peaks and
        every saturated patch with its distance along the spectrum, grouped
        by exposure length and by pier side.

        The frames need not be in the library, so this is how to check
        tonight's staging folder, or frames drawn by a camera simulator,
        before they enter the library. Which frames a stack would set aside
        is said by ``processing.stacking.check_frames``.

        Parameters
        ----------
        frames : `FrameChoice`
            The page `targets.frames.query` returns, frame records, or file
            paths (read from their headers). A page cut short is refused.
        include : `Sequence` [`str`], optional
            ``"metrics"``: also the stored frame metric set (imaging only).
        trend_frames : `int`, optional
            How many of the newest frames to check for a slow drift. The
            tuned `TREND_WINDOW_FRAMES` (10) when left out.
        trend_threshold_pct : `float`, optional
            How far, as a percentage of its starting level, a number must
            move across those frames to count as a drift. The tuned
            `TREND_THRESHOLD_PERCENT` (15 until tuned) when left out.
        bias_level_adu : `float`, optional
            The bias level in ADU for the sky metrics of every frame. By
            default it comes from the calibration library's bias frames at
            each frame's camera setting; with none there, the sky metrics
            come back as not measured with the reason.
        predict_exposure_s : `float`, optional
            Spectrum frames only: an exposure to predict the peaks at. The
            report says whether the spectrum would clip there.

        Returns
        -------
        report : `FrameQualityReport`
            ``kind``, ``frames_measured`` and the sections: ``checks`` (the
            batch check of imaging frames; its widths are its own
            second-moment estimate, which has no ratio to the library's one
            star-width scale), ``metrics`` (with ``include=["metrics"]``;
            each star width names its estimator and is also given on the
            scale where it has a ratio) and ``spectral``.

        Notes
        -----
        Raises `InvalidArgumentError` if a section is unknown, the frames mix
        imaging and spectrum frames, an option does not apply to their kind,
        or ``frames`` is empty or a page cut short; `NotFoundError` if a path
        names no file.
        """
        from astrometricslib.foundation.jobs.runner import registered_job
        from astrometricslib.pipelines.stacking.frame_quality_report import (
            FRAME_QUALITY_SECTIONS,
            frame_records_of,
            measure_frame_quality,
        )

        sections = check_include(include, FRAME_QUALITY_SECTIONS)
        records = frame_records_of(frames, self._config)
        folders = sorted({os.path.dirname(frame.path) for frame in records})
        with registered_job(job_type="diagnostics", target_id=folders[0] if len(folders) == 1 else "frames"):
            return measure_frame_quality(
                records,
                self._config,
                datetime.now(UTC),
                include=sections,
                trend_frames=trend_frames,
                trend_threshold_pct=trend_threshold_pct,
                bias_level_adu=bias_level_adu,
                predict_exposure_s=predict_exposure_s,
                calibration_library=self._calibration_library_provider,
                drivers=self._drivers,
            )

    @background_job("quality", grace_period_seconds=20.0)
    def record(self, target: Target, frames: FrameChoice | None = None) -> FrameMeasurementSummary:
        """Measure a target's light frames once and store the numbers.

        Owner:
            astrometricslib.pipelines.stacking.frame_measurement_run.record_target_frame_measurements

        Each light frame is read once and measured: the width, elongation
        and direction of its stars, the sky brightness and noise in
        electrons, the camera's read noise, the temperatures, and the
        measurements the library already makes (background level, saturated
        fraction, Gaussian star width, count of bright regions). The numbers
        go into the quality database and can be read with
        ``quality.records.query``. A value that cannot be measured is stored
        as ``not_measured`` with the reason. The sky brightness needs the
        bias level of the frame's exact camera setting, taken from the
        calibration library's bias frames; with none at that setting those
        two metrics are ``not_measured``.

        The frame files are never moved or changed. Each measured frame gets
        a stamp (the file size and change time at the measurement), saved to
        the stored target every 20 frames and at the end. Only the stamps are
        written, so the save never overwrites other changes to the target. A
        frame whose file still matches its stamp is skipped, so a second call
        measures nothing again. A frame that fails, for any reason, is
        counted and tried again next time; one failure does not stop the
        others. Each frame takes about 4 s of one core, and four frames are
        measured at once in four worker processes: real data (61 frames of
        3008 by 3008 pixels) took about 345 s and about 2.7 GB of memory.

        The worker processes are started with "spawn", which imports the
        calling script again in each worker. A script that calls this method
        must therefore keep its top-level code under
        ``if __name__ == "__main__":``, or the workers stop and every frame
        fails. The backend, the bundled scripts and notebooks run as modules
        or cells and are not affected.

        Only one run measures a target at a time, and only one run in the
        process reads frames at a time. A second call for a target that is
        already being measured returns at once with ``already_running`` set
        and nothing measured. A call for another target waits for its turn.

        Parameters
        ----------
        target : `Target`
            The target whose light frames to measure.
        frames : `FrameChoice`, optional
            Only these frames (a frame query's page, frame records or the
            target's frame paths). All of the target's light frames when
            omitted.

        Returns
        -------
        summary : `FrameMeasurementSummary`
            How many frames were measured, skipped because they had not
            changed, or failed, and how many rows were written.
        """
        from astrometricslib.pipelines.shared.frame_choice import frames_from_choice
        from astrometricslib.pipelines.shared.target_records import save_quality_stamps
        from astrometricslib.pipelines.stacking.frame_measurement_run import record_target_frame_measurements

        target = _check_target(target)
        chosen = None if frames is None else frames_from_choice(frames, target)
        targets = self._targets
        return record_target_frame_measurements(
            target,
            self._config,
            self._calibration_library(),
            datetime.now(UTC),
            frames=chosen,
            save_target=None if targets is None else lambda: save_quality_stamps(targets, target),
        )


class QualityStacks:
    """Say when the library's stack data have changed.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings.
    """

    def __init__(self, config: AppConfiguration) -> None:
        self._config = config

    def get_data_version(self) -> str:
        """Give a short text that changes whenever the library's stack data do.

        Owner:
            astrometricslib.pipelines.shared.data_version_texts.get_stack_data_version

        The stack data are the stored stack-level measurements of every
        target, the calibration records of the stacks and the capture
        settings. A result pooled over every library stack (a noise model,
        the stack roundness baseline) can keep its answer while this text
        stays the same. A new frame leaves it as it is; a stack run changes
        it. The text is opaque: compare it with an earlier one.

        Returns
        -------
        version : `str`
            The text.
        """
        from astrometricslib.pipelines.shared.data_version_texts import get_stack_data_version

        return get_stack_data_version(self._config)
