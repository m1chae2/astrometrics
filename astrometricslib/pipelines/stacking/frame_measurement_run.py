"""Measures the light frames of a target once and stores the numbers.

`measure_frame` (in `pipelines/shared/quality/frame_measurement.py`) measures
one raw frame and writes nothing. This module is the glue around it, beside
`sensor_noise_run.py` and `calibration_changes.py`, the other code that reads
the calibration library.

What one run does, in order:

1. Take the run's turn (see "One run at a time" below).
2. List the target's light frames, newest first.
3. Skip a frame whose file has the size and last-change time it had when it
   was last measured (`FrameRecord._quality_measured_file_size` and
   `quality_measured_file_modified_ns`). Asking the file system for that
   stamp does not read the pixels, so a second run over an unchanged library
   costs almost nothing. Two kinds of
   frame are not skipped: one measured with an older set of frame metrics, and
   one whose stored sky rate says the camera profile had no gain and read
   noise entry while the profile now has one
   (`frames_whose_camera_profile_gap_closed`: one store query, no file read).
4. Find the camera profile, the capture setting row and the bias level for
   each remaining frame. The bias level is the sigma-clipped mean over a few
   bias frames taken at exactly the frame's gain setting, offset and binning.
   A nearby setting's bias is never used: a frame with no bias at its own
   setting gets its sky metrics ``not_measured`` with that reason.
5. Measure the star widths and shapes of about 20 frames in one Siril run
   (`measure_star_shapes`), then the rest of those frames in a few worker
   processes. Each worker reads and measures one frame at a time. Then the
   next 20.
6. Store each frame's rows in one transaction through `record_measurements`,
   then stamp the frame. A frame whose rows could not be stored is not
   stamped, so the next run tries it again. So is a frame whose stars were not
   measured because Siril could not run (`frame_was_cut_short`): the other
   rows are stored, and the next run measures the frame again. A frame
   with a lasting reason for a missing metric (no gain, no bias) is stamped.
   The stamps are saved to the stored target every
   `STAMP_SAVE_INTERVAL_FRAMES` frames and at the end, so an interrupted run
   keeps most of its progress.

The run never moves, changes or deletes a frame file. Any failure on one
frame (a read error, a storage error, or an unexpected error from the image
libraries) is logged and counted and does not stop the other frames.

One run at a time. Every caller (the RPC, the frame sync, the backend's
ingestion and the stacking stage) goes through
`record_frame_measurements_for_target`, which holds two guards:

- one run per target: a second caller for a target that is already being
  measured returns at once with a summary that says so
  (`FrameMeasurementSummary.already_running`);
- one run reading frames at a time in the process: a run for another target
  waits for its turn. The stacking stage waits too, so every frame it
  stacks is measured once. The wait cannot deadlock: the run that holds the
  turn takes no other guard and waits for nothing but its own worker threads
  and short database writes, and a waiting stage holds only the guard of its
  own target, which a second request for that target does not wait for (it
  is refused at once). A cancel of the waiting job ends the wait.

A frame of the main camera takes about 4 s: 0.7 s for Siril's star list and
3 s for the other numbers (20 frames, 2026-12-22).

The same module records the set-aside step's own numbers for every frame it
checked (`set_aside_measurements_for_frame`), so the stacking stage can keep
what it measured about the frames it did not move. That stacking hook runs
only for imaging stacks with the set-aside step turned on (spectral stacks
and stacks with `set_aside_bad_frames_enabled` off store none of these
rows); the explicit run and the sync do not depend on it.
"""

import contextvars
import logging
import math
import multiprocessing
import os
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable, Generator, Mapping, Sequence
from concurrent.futures import Executor, Future, ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

import numpy as np

from astrometricslib._internal.drivers.camera_profile_store import resolve_camera_profile
from astrometricslib._internal.drivers.fits_access import FITS_READ_ERRORS, collapse_to_2d, open_primary_hdu
from astrometricslib._internal.drivers.observatory_configuration_store import TelescopeNames
from astrometricslib._internal.drivers.quality_store import QualityStore
from astrometricslib.foundation.errors import AstrometricsError
from astrometricslib.foundation.jobs.runner import JobHandle, get_current_job
from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.run_abandonment import (
    CANCEL_POLL_SECONDS,
    RunAbandonedError,
    completed_unless_abandoned,
    raise_if_abandoned,
    stopping_on_abandonment,
)
from astrometricslib.models.camera_profile import UNMIGRATED_NOISE_REASON, CameraProfile
from astrometricslib.models.quality.capture_setting import CaptureSetting
from astrometricslib.models.quality.frame_measurement_summary import FrameMeasurementSummary
from astrometricslib.models.quality.measurement import (
    MeasurementOrigin,
    MeasurementStatus,
    QualityMeasurement,
    SubjectLevel,
)
from astrometricslib.models.target import STAR_WIDTH_METHOD, FrameRecord, Target
from astrometricslib.pipelines.shared.frame_grouping import frame_is_spectral
from astrometricslib.pipelines.shared.frame_scanning import file_state_matches
from astrometricslib.pipelines.shared.quality.clipped_frames import CLIPPED_FRAME_ZERO_FRACTION
from astrometricslib.pipelines.shared.quality.frame_measurement import (
    UNREADABLE_FRAME_REASON_PREFIX,
    frame_metric_set_fingerprint,
    frame_subject,
    frame_subject_id,
    measure_clipped_mean_adu,
    measure_frame,
    star_shape_measurements,
)
from astrometricslib.pipelines.shared.quality.metrics import (
    FRAME_BACKGROUND_LEVEL,
    FRAME_SATURATED_STAR_FRACTION,
    FRAME_SKY_RATE_E_PER_S_PER_PX,
)
from astrometricslib.pipelines.shared.quality.record_measurements import record_measurements
from astrometricslib.pipelines.shared.quality.star_shapes import (
    IMAGES_PER_SIRIL_RUN,
    STAR_LIST_FAILED_REASON_PREFIX,
    StarShapes,
    measure_star_shapes,
)
from astrometricslib.pipelines.stacking.exact_bias_frames import exact_setting_bias_frames
from astrometricslib.pipelines.stacking.metrics import (
    FRAME_SET_ASIDE_SKY_MEDIAN,
    FRAME_SKY_UNEVENNESS,
)
from astrometricslib.pipelines.stacking.stage_progress import LoopProgress
from astrometricslib.utilities.camera_setting_text import (
    canonical_binning_setting,
    canonical_gain_setting,
    canonical_offset_setting,
)
from astrometricslib.utilities.exceptions import DATA_ERRORS
from astrometricslib.utilities.observing_night import observing_night_id
from astrometricslib.utilities.robust_statistics import median_or_none

if TYPE_CHECKING:
    from astrometricslib._internal.drivers.calibration_library import CalibrationLibrary
    from astrometricslib.foundation.config import AppConfiguration

logger = logging.getLogger(__name__)

__all__ = [
    "BIAS_FRAMES_FOR_LEVEL",
    "MEASUREMENT_WORKER_COUNT",
    "MEASUREMENT_WORKER_NICENESS",
    "STAMP_SAVE_INTERVAL_FRAMES",
    "BiasLevelFinder",
    "FrameMeasurementSession",
    "FrameMeasurementTask",
    "FrameQualityRecording",
    "build_capture_setting",
    "frame_needs_measuring",
    "frame_was_cut_short",
    "frames_whose_camera_profile_gap_closed",
    "measurements_to_store",
    "record_frame_measurements_for_target",
    "record_stage_frame_quality",
    "record_target_frame_measurements",
    "run_measurement_task",
    "set_aside_measurements_for_frame",
]

# How many frames are measured at the same time, each in a worker process of
# its own (Python's global lock lets the threads of one process run mostly one
# at a time). Four leaves most of the cores to the app and the backend, so the
# interface stays responsive during a sync. It is a courtesy limit, not a tuned
# optimum. Each worker holds one frame and a few copies, so memory stays below
# about 1 GB for the pool.
MEASUREMENT_WORKER_COUNT = 4

# The niceness added to a measurement worker process so that the app and the
# backend keep the cores they need. A small positive number: the workers still
# get most of the idle time. It is a courtesy, not a tuned value.
MEASUREMENT_WORKER_NICENESS = 5

# How many bias frames are read to find the bias level of one setting. The
# level of one frame is the clipped mean of about nine million pixels, so its
# random error is the read noise divided by the square root of that count, far
# below 0.01 ADU. A median over up to five frames guards against one odd frame
# (a cosmic-ray hit or a half-written file) rather than against noise. Five
# reads cost a few seconds and are made once per setting per run.
BIAS_FRAMES_FOR_LEVEL = 5

# How many newly measured frames are collected before the frames' stamps are
# saved to the stored target. A run of 60 frames takes about 11 minutes, so
# saving every 20 frames (about every 3 to 4 minutes) means an interrupted run
# loses at most 20 stamps, which cost only a repeat of those frames' work. Each
# save writes one target record, a small cost next to 20 frames of pixel work.
# It is a design choice, not a tuned value.
STAMP_SAVE_INTERVAL_FRAMES = 20

# How many failed frames a run describes by name in its notes. The count is
# always complete; the names are only a pointer for the reader of the log.
FAILURE_NOTES_LIMIT = 5

# The library-wide turn: at most one measurement run reads frames at a time in
# this process. Each run already measures `MEASUREMENT_WORKER_COUNT` frames at
# once, so a second run at the same time would only make both slower and slow
# the app. The sync, the backend's ingestion, the RPC and the stacking stage
# all reach the run through `record_frame_measurements_for_target`, so this
# lock serves them all.
_RUN_TURN = threading.Lock()

# The targets with a run under way or waiting for its turn, and the lock that
# guards the set.
_ACTIVE_TARGET_IDS: set[str] = set()
_ACTIVE_TARGETS_LOCK = threading.Lock()


def _acquire_run_turn(target_id: str, *, wait_for_turn: bool) -> bool:
    """Take the library-wide turn, waiting for it if asked.

    The wait is cut into short steps so a cancel of the bound job is seen
    while another run holds the turn.

    Parameters
    ----------
    target_id : `str`
        The target the run measures, for the log line.
    wait_for_turn : `bool`
        `True` waits for the turn. `False` gives up at once.

    Returns
    -------
    taken : `bool`
        `True` when the caller now holds the turn and must release it.

    Notes
    -----
    `RunAbandonedError` is raised (by `raise_if_abandoned`) if the bound job
    was cancelled while waiting.
    """
    if _RUN_TURN.acquire(blocking=False):
        return True
    if not wait_for_turn:
        return False
    logger.info("Another measurement run is reading frames; the run for %s waits for its turn.", target_id)
    while not _RUN_TURN.acquire(timeout=CANCEL_POLL_SECONDS):
        raise_if_abandoned()
    return True


@contextmanager
def _measurement_turn(target_id: str, *, wait_for_turn: bool) -> Generator[str | None]:
    """Take the per-target guard and the library-wide turn for one run.

    Parameters
    ----------
    target_id : `str`
        The target the run measures.
    wait_for_turn : `bool`
        `True` waits for the library-wide turn when another target is being
        measured. `False` skips the run at once instead.

    Yields
    ------
    refusal : `str` or `None`
        `None` when the run may go ahead (the guards are held until the block
        ends). Otherwise a sentence saying why the run must be skipped.
    """
    with _ACTIVE_TARGETS_LOCK:
        if target_id in _ACTIVE_TARGET_IDS:
            refusal = f"a measurement run for {target_id} is already going"
        else:
            refusal = None
            _ACTIVE_TARGET_IDS.add(target_id)
    if refusal is not None:
        yield refusal
        return
    try:
        if not _acquire_run_turn(target_id, wait_for_turn=wait_for_turn):
            yield "another measurement run is reading frames, so this one was skipped"
            return
        try:
            yield None
        finally:
            _RUN_TURN.release()
    finally:
        with _ACTIVE_TARGETS_LOCK:
            _ACTIVE_TARGET_IDS.discard(target_id)


@dataclass(frozen=True)
class FrameQualityRecording:
    """What the stacking stage needs to store frame quality.

    The stage does not read the global configuration or build a calibration
    library for this: the caller that already holds them passes them in, so
    every stack shares the one library and tests can pass their own.

    Attributes
    ----------
    configuration : `AppConfiguration`
        The configuration that locates the quality database.
    calibration_library : `CalibrationLibrary`
        The shared calibration library, for the bias levels.
    save_target : `Callable` or `None`
        Saves the frames' measurement stamps while the measurement runs, so a
        long stack keeps them even if the target object is refreshed. `None`
        leaves saving to the stage's own save of the whole target.
    """

    configuration: AppConfiguration
    calibration_library: CalibrationLibrary
    save_target: Callable[[], None] | None = None


def _stat_or_none(path: str) -> os.stat_result | None:
    """Read a file's size and times.

    Parameters
    ----------
    path : `str`
        The file's path.

    Returns
    -------
    file_state : `os.stat_result` or `None`
        The `os.stat` result, or `None` if the file cannot be read.
    """
    try:
        return os.stat(path)
    except OSError:
        return None


def frame_needs_measuring(frame: FrameRecord, file_state: os.stat_result | None) -> bool:
    """Tell whether a frame's file changed since its quality was recorded.

    Parameters
    ----------
    frame : `FrameRecord`
        The frame record, carrying the file stamp from its last measurement.
    file_state : `os.stat_result` or `None`
        The file's `os.stat` result now, or `None` if it cannot be read.

    Returns
    -------
    needs_measuring : `bool`
        `True` unless the frame has a stamp, the file still matches it (by the
        same rule the header scan uses, `file_state_matches`) and the frame
        was measured with the current set of frame metrics
        (`frame_metric_set_fingerprint`). A frame never measured has no stamp,
        so it needs measuring. A frame measured before a metric was added or
        redefined, or before the set was recorded, is measured again.
    """
    if frame._quality_measured_metric_set != frame_metric_set_fingerprint():
        return True
    return not file_state_matches(
        file_state, frame._quality_measured_file_size, frame._quality_measured_file_modified_ns
    )


# The start of the reason text that `CameraProfile.sensor_noise_gap_reason`
# gives when the profile holds no gain and read noise entry for a frame's
# setting. A stored ``not_measured`` sky rate with this start is a profile gap.
_PROFILE_GAP_REASON_PREFIX = "camera profile has no gain and read noise entry"

# Text in a profile gap reason that marks a gap which a profile edit cannot
# close: the frame itself is cut off at zero, so no entry of another offset may
# stand in for it.
_FRAME_CLIPPED_REASON_TEXT = "is clipped at zero"


def frames_whose_camera_profile_gap_closed(
    store: QualityStore,
    target_id: str,
    frames: Sequence[FrameRecord],
    find_camera_profile: Callable[[FrameRecord], CameraProfile],
) -> set[str]:
    """Find frames whose sky lacked only a camera profile entry.

    A frame's file and metric set can be unchanged while its camera profile
    changes (a gain and read noise entry is added, or the offset fallback is
    allowed). The frame's stored sky rate then still says "no entry", and the
    stamp would keep the frame from being measured again. This finds those
    frames with one query of the quality store, and reads no frame file.

    Parameters
    ----------
    store : `QualityStore`
        The quality store holding the frames' rows.
    target_id : `str`
        The target the frames belong to.
    frames : `Sequence` [`FrameRecord`]
        The frames to check.
    find_camera_profile : `Callable`
        Gives the camera profile now in force for a frame.

    Returns
    -------
    paths : `set` [`str`]
        The paths of the frames whose latest sky rate row is ``not_measured``
        for a missing profile entry, and whose gain setting, offset and
        binning the current profile now resolves. The offset fallback is
        assumed allowed, because the pixels are not read here. A frame that
        was found clipped at zero is left out, so it is not measured again
        on every run. Empty when no frame qualifies.
    """
    if not frames:
        return set()
    rows = store.query(
        metric=FRAME_SKY_RATE_E_PER_S_PER_PX,
        level=SubjectLevel.FRAME,
        target_id=target_id,
        latest_only=True,
    )
    gap_subjects = {
        row.subject.subject_id
        for row in rows
        if row.status == MeasurementStatus.NOT_MEASURED
        and (row.reason.startswith(_PROFILE_GAP_REASON_PREFIX) or row.reason == UNMIGRATED_NOISE_REASON)
        and _FRAME_CLIPPED_REASON_TEXT not in row.reason
    }
    closed: set[str] = set()
    for frame in frames:
        if frame_subject_id(frame.path, target_id) not in gap_subjects:
            continue
        profile = find_camera_profile(frame)
        if (
            profile.sensor_noise_for(
                frame.capture.gain, frame.capture.offset, frame.capture.binning, clipped_at_zero=False
            )
            is not None
        ):
            closed.add(frame.path)
    return closed


def _stamp_frame_as_measured(frame: FrameRecord, file_state: os.stat_result) -> None:
    """Record the file state a frame was measured at.

    Parameters
    ----------
    frame : `FrameRecord`
        The frame to stamp.
    file_state : `os.stat_result`
        The file's state taken before it was read, so a file that changed
        during the measurement still reads as changed next time.
    """
    frame._quality_measured_file_size = file_state.st_size
    frame._quality_measured_file_modified_ns = file_state.st_mtime_ns
    frame._quality_measured_metric_set = frame_metric_set_fingerprint()


def _whole_number(text: object) -> int | None:
    """Read a camera setting as a whole number.

    Parameters
    ----------
    text : `object`
        A setting such as ``"100"``, ``"100.0"`` or ``10``.

    Returns
    -------
    number : `int` or `None`
        The value, or `None` when it is missing or not a whole number.
    """
    try:
        number = float(str(text).strip())
    except ValueError:
        return None
    return int(number) if math.isfinite(number) and number == int(number) else None


def build_capture_setting(frame: FrameRecord, telescope_name: str | None) -> CaptureSetting:
    """Describe the equipment and exposure settings of a frame.

    Parameters
    ----------
    frame : `FrameRecord`
        The frame record.
    telescope_name : `str` or `None`
        The telescope of the frame's observatory configuration, when known.

    Returns
    -------
    setting : `CaptureSetting`
        The camera, telescope, focal length, pixel scale, filter, exposure,
        gain setting, offset and binning. A value the frame does not state is
        `None`, except the offset: one that is not known counts as 0.
    """
    exposure_s = frame.capture.exposure_s
    if exposure_s is not None and not math.isfinite(exposure_s):
        exposure_s = None
    filter_name = str(frame.capture.filter)
    return CaptureSetting(
        camera=frame.capture.camera or "Unknown",
        telescope=telescope_name,
        focal_length_mm=frame.capture.focal_length_mm,
        pixel_scale_arcsec=frame.capture.pixel_scale_arcsec,
        filter_name=None if filter_name in ("", "None") else filter_name,
        exposure_s=exposure_s,
        gain=_whole_number(canonical_gain_setting(frame.capture.gain)),
        offset=_whole_number(canonical_offset_setting(frame.capture.offset)),
        binning=_whole_number(canonical_binning_setting(frame.capture.binning).split("x")[0]),
    )


def frame_was_unreadable(measurements: Sequence[QualityMeasurement]) -> bool:
    """Tell whether a measurement failed because the file could not be read.

    Parameters
    ----------
    measurements : `Sequence` [`QualityMeasurement`]
        The result of `measure_frame`.

    Returns
    -------
    unreadable : `bool`
        `True` when the background level is ``not_measured`` for the reason
        that the frame could not be read.
    """
    return any(
        row.metric == FRAME_BACKGROUND_LEVEL
        and row.status == MeasurementStatus.NOT_MEASURED
        and row.reason.startswith(UNREADABLE_FRAME_REASON_PREFIX)
        for row in measurements
    )


def _star_shape_must_be_tried_again(row: QualityMeasurement) -> bool:
    """Tell whether a row is missing only because Siril could not run.

    Returns
    -------
    try_again : `bool`
        `True` for a ``not_measured`` row with that reason.
    """
    return row.status == MeasurementStatus.NOT_MEASURED and row.reason.startswith(
        STAR_LIST_FAILED_REASON_PREFIX
    )


def frame_was_cut_short(measurements: Sequence[QualityMeasurement]) -> bool:
    """Tell whether a frame's stars were not measured because Siril failed.

    Parameters
    ----------
    measurements : `Sequence` [`QualityMeasurement`]
        The result of `measure_frame`.

    Returns
    -------
    cut_short : `bool`
        `True` when Siril could not be started or was stopped. Another try may
        succeed, so the frame is not stamped as measured. Other
        ``not_measured`` reasons (no gain entry, no bias frames, no pixel
        scale, no star found) are permanent: a retry gives the same answer, so
        the frame is stamped.
    """
    return any(_star_shape_must_be_tried_again(row) for row in measurements)


def measurements_to_store(measurements: Sequence[QualityMeasurement]) -> list[QualityMeasurement]:
    """Choose the rows of one frame to write.

    Parameters
    ----------
    measurements : `Sequence` [`QualityMeasurement`]
        The result of `measure_frame`.

    Returns
    -------
    rows : `list` [`QualityMeasurement`]
        All the rows but the star rows that are missing only because Siril
        failed: that is not a finding about the frame, and the next run
        measures the frame again and writes a real row. The latest row wins in
        every read, so the second row of the other metrics does no harm.
    """
    return [row for row in measurements if not _star_shape_must_be_tried_again(row)]


@dataclass(frozen=True)
class FrameMeasurementTask:
    """Everything a worker needs to measure one frame, in plain data.

    The task holds no open file, lock or store, so it can be sent to a worker
    process. The worker reads the pixels itself.

    Attributes
    ----------
    frame : `FrameRecord`
        The frame (its path names the file).
    target_id : `str`
        The target the frame belongs to.
    camera_profile : `CameraProfile`
        The camera's profile, resolved by the caller.
    run_id : `str`
        The run the rows belong to.
    job_id : `str` or `None`
        The job, if any.
    measured_at : `datetime`
        When the run measures, with a time zone.
    capture_setting_id : `int`
        The frame's capture setting row.
    bias_level_adu : `float` or `None`
        The bias level at the frame's setting, or `None` when unknown.
    bias_level_reason : `str`
        Why the bias level is `None`, or an empty string.
    star_shapes : `StarShapes`
        What Siril measured on the frame's stars.
    """

    frame: FrameRecord
    target_id: str
    camera_profile: CameraProfile
    run_id: str
    job_id: str | None
    measured_at: datetime
    capture_setting_id: int
    bias_level_adu: float | None
    bias_level_reason: str
    star_shapes: StarShapes


def run_measurement_task(task: FrameMeasurementTask) -> list[QualityMeasurement]:
    """Read one frame's pixels and measure it. Nothing is written.

    This is a plain function at the top of the module so that a worker
    process can import and run it.

    Parameters
    ----------
    task : `FrameMeasurementTask`
        The frame and everything its measurement needs.

    Returns
    -------
    measurements : `list` [`QualityMeasurement`]
        One per frame metric (see `measure_frame`).
    """
    return measure_frame(
        task.frame.path,
        task.frame,
        task.target_id,
        task.camera_profile,
        run_id=task.run_id,
        job_id=task.job_id,
        measured_at=task.measured_at,
        capture_setting_id=task.capture_setting_id,
        bias_level_adu=task.bias_level_adu,
        bias_level_reason=task.bias_level_reason,
        star_shapes=task.star_shapes,
        clipped_zero_fraction_limit=resolve(CLIPPED_FRAME_ZERO_FRACTION).value,
    )


def _initialize_measurement_worker() -> None:
    """Lower a worker process's priority so the app keeps its cores."""
    try:
        os.nice(MEASUREMENT_WORKER_NICENESS)
    except AttributeError, OSError:
        # No os.nice on Windows, or not allowed: the priority stays as it is.
        pass


class BiasLevelFinder:
    """Finds the bias level of a camera setting, once per setting.

    The bias level is the constant the camera adds to every pixel of a raw
    frame, in ADU (analog-to-digital units, one step of the stored pixel
    value). A raw frame holds it inside its pixels and does not state it, so
    it is read from the bias frames taken at the same gain setting, offset and
    binning. Answers are kept, so a run reads each setting's bias frames once.

    Parameters
    ----------
    library : `CalibrationLibrary`
        The calibration library that lists the bias frames.
    """

    def __init__(self, library: CalibrationLibrary) -> None:
        self._library = library
        self._answers: dict[tuple[str, str, str, str], tuple[float | None, str]] = {}
        self._lock = threading.Lock()

    def find(self, frame: FrameRecord) -> tuple[float | None, str]:
        """Give the bias level for the setting a frame was taken at.

        Parameters
        ----------
        frame : `FrameRecord`
            The frame, which names the camera, gain setting, offset and
            binning.

        Returns
        -------
        bias_level_adu : `float` or `None`
            The median, over up to `BIAS_FRAMES_FOR_LEVEL` bias frames at
            exactly this setting, of each frame's sigma-clipped mean (the same
            estimator as the sky background of the electron metrics, see
            `measure_clipped_mean_adu`). `None` when the library holds no bias
            frames at exactly this setting or none can be read.
        reason : `str`
            Why the level is missing, or an empty string.
        """
        gain = canonical_gain_setting(frame.capture.gain)
        offset = canonical_offset_setting(frame.capture.offset)
        binning = canonical_binning_setting(frame.capture.binning)
        key = (frame.capture.camera, gain, offset, binning)
        with self._lock:
            if key not in self._answers:
                self._answers[key] = self._read_level(frame.capture.camera, gain, offset, binning)
            return self._answers[key]

    def _read_level(self, camera: str, gain: str, offset: str, binning: str) -> tuple[float | None, str]:
        """Read the bias level of one setting from the library's bias frames.

        Returns
        -------
        bias_level_adu : `float` or `None`
            The level, or `None`.
        reason : `str`
            Why it is missing, or an empty string.
        """
        setting_text = f"gain {gain}, offset {offset}, binning {binning}"
        try:
            # A bias frame of a nearby setting would give a wrong level, so
            # only an exact match counts (see `exact_setting_bias_frames`).
            bias_frames = exact_setting_bias_frames(self._library, camera, gain, offset, binning)
        except (AstrometricsError, *DATA_ERRORS) as error:
            return None, f"the calibration library could not list bias frames for {camera}: {error}"
        if not bias_frames.paths:
            return None, bias_frames.reason
        levels = []
        for path in sorted(bias_frames.paths)[:BIAS_FRAMES_FOR_LEVEL]:
            try:
                with open_primary_hdu(path) as hdu:
                    # The clipped mean, not the plain mean: hot pixels pull a
                    # plain mean high (the bias level is the same estimator
                    # as the sky it is subtracted from).
                    levels.append(
                        measure_clipped_mean_adu(collapse_to_2d(np.asarray(hdu.data, dtype=np.float64)))
                    )
            except (*FITS_READ_ERRORS, *DATA_ERRORS) as error:
                logger.warning("Could not read the bias frame %s: %s", path, error)
        if not levels:
            return None, f"none of the bias frames for {camera} at {setting_text} could be read"
        return float(np.median(levels)), ""


class FrameMeasurementSession:
    """Measures frames and stores the rows, with the lookups shared by a run.

    A session holds the quality store, the calibration library's bias finder
    and the camera profiles it has resolved, so a run looks each one up once.
    One session serves one run: every row it writes carries the same run id
    and time.

    Parameters
    ----------
    store : `QualityStore`
        Where the rows are written.
    library : `CalibrationLibrary`
        The calibration library, for the bias levels.
    run_id : `str` or `None`, optional
        The id that groups this run's rows. When omitted it is the id of
        `progress_job` if the run has its own job, otherwise a new unique id.
        It is never the id of a parent job that merely contains the run.
    job_id : `str` or `None`, optional
        The job's id, kept on each row as a soft link to the job record. The
        id of `progress_job` when omitted, else the id of the job the run is
        nested in (if any).
    progress_job : `JobHandle` or `None`, optional
        The job that this run registered for itself. Only this job gets the
        run's progress. A run nested in a parent job (stacking, ingestion)
        passes `None`, so it never takes over the parent's progress.
    measured_at : `datetime`
        When the run measures, with a time zone. The caller supplies it:
        code in a pipeline never reads the clock.
    use_worker_processes : `bool`, optional
        `True` (default) measures frames in worker processes (see
        `MEASUREMENT_WORKER_COUNT` for why). `False` measures in worker
        threads of this process, which tests use to replace `measure`.
    star_shapes : `Mapping` [`str`, `StarShapes`], optional
        Star shapes already measured in this run, by frame path. The other
        frames are measured with Siril.
    """

    def __init__(
        self,
        store: QualityStore,
        library: CalibrationLibrary,
        *,
        run_id: str | None = None,
        job_id: str | None = None,
        progress_job: JobHandle | None = None,
        measured_at: datetime,
        use_worker_processes: bool = True,
        star_shapes: Mapping[str, StarShapes] | None = None,
    ) -> None:
        own_job_id = progress_job.job_id if progress_job is not None else None
        enclosing_job = get_current_job()
        self.store = store
        self.bias_levels = BiasLevelFinder(library)
        self.progress_job = progress_job if own_job_id is not None else None
        self.job_id = job_id or own_job_id or (enclosing_job.job_id if enclosing_job is not None else None)
        self.run_id = run_id or own_job_id or f"frame-measurement-{uuid.uuid4().hex}"
        self.measured_at = measured_at
        self.use_worker_processes = use_worker_processes
        self.star_shapes = dict(star_shapes or {})
        self._profiles: dict[str, CameraProfile] = {}
        self._telescope_names = TelescopeNames()
        self._capture_setting_ids: dict[CaptureSetting, int] = {}

    def capture_setting_id(self, frame: FrameRecord) -> int:
        """Find or add the capture setting row for a frame.

        Parameters
        ----------
        frame : `FrameRecord`
            The frame.

        Returns
        -------
        capture_setting_id : `int`
            The row id, the same for every frame with the same settings.

        Notes
        -----
        A database failure raises `StorageError`. Call this from one thread:
        it writes.
        """
        setting = build_capture_setting(frame, self._telescope_names.of(frame))
        if setting not in self._capture_setting_ids:
            self._capture_setting_ids[setting] = self.store.get_or_create_capture_setting(setting)
        return self._capture_setting_ids[setting]

    def camera_profile(self, frame: FrameRecord) -> CameraProfile:
        """Find the camera profile for a frame's camera.

        Parameters
        ----------
        frame : `FrameRecord`
            The frame.

        Returns
        -------
        profile : `CameraProfile`
            The matching profile, or the generic fallback profile.
        """
        if frame.capture.camera not in self._profiles:
            self._profiles[frame.capture.camera] = resolve_camera_profile(frame.capture.camera)
        return self._profiles[frame.capture.camera]

    def measure(
        self, frame: FrameRecord, target_id: str, capture_setting_id: int, star_shapes: StarShapes
    ) -> list[QualityMeasurement]:
        """Read one frame's pixels and measure it. Nothing is written.

        Parameters
        ----------
        frame : `FrameRecord`
            The frame.
        target_id : `str`
            The target the frame belongs to.
        capture_setting_id : `int`
            The frame's capture setting row, from `capture_setting_id`.
        star_shapes : `StarShapes`
            What Siril measured on the frame's stars.

        Returns
        -------
        measurements : `list` [`QualityMeasurement`]
            One per frame metric (see `measure_frame`).
        """
        return run_measurement_task(self.prepare_task(frame, target_id, capture_setting_id, star_shapes))

    def prepare_task(
        self, frame: FrameRecord, target_id: str, capture_setting_id: int, star_shapes: StarShapes
    ) -> FrameMeasurementTask:
        """Gather what a worker needs to measure one frame.

        Parameters
        ----------
        frame : `FrameRecord`
            The frame.
        target_id : `str`
            The target the frame belongs to.
        capture_setting_id : `int`
            The frame's capture setting row, from `capture_setting_id`.
        star_shapes : `StarShapes`
            What Siril measured on the frame's stars.

        Returns
        -------
        task : `FrameMeasurementTask`
            The frame with its camera profile and bias level. Looking up a
            setting's bias level reads a few bias frames the first time, so
            call this from the run's own thread, not from a worker.
        """
        bias_level_adu, bias_reason = self.bias_levels.find(frame)
        return FrameMeasurementTask(
            frame=frame,
            target_id=target_id,
            camera_profile=self.camera_profile(frame),
            run_id=self.run_id,
            job_id=self.job_id,
            measured_at=self.measured_at,
            capture_setting_id=capture_setting_id,
            bias_level_adu=bias_level_adu,
            bias_level_reason=bias_reason,
            star_shapes=star_shapes,
        )

    def record(self, measurements: Sequence[QualityMeasurement]) -> int:
        """Store one frame's rows in one transaction.

        Parameters
        ----------
        measurements : `Sequence` [`QualityMeasurement`]
            The rows of one frame.

        Returns
        -------
        new_count : `int`
            How many rows were new.
        """
        return record_measurements(self.store, measurements)


def set_aside_measurements_for_frame(
    measurement: dict[str, Any],
    frame: FrameRecord,
    target_id: str,
    *,
    run_id: str,
    job_id: str | None,
    measured_at: datetime,
    capture_setting_id: int | None,
    action_taken: str | None = None,
) -> list[QualityMeasurement]:
    """Turn one frame's set-aside check measurement into quality rows.

    Parameters
    ----------
    measurement : `dict`
        One frame's entry from `SetAsideReport.measurements`:
        ``sky_median_adu`` and ``sky_unevenness`` (each `None` when the
        check could not be made). When the step measured the frame's stars
        itself, the entry also holds ``_star_shapes`` (a `StarShapes`), and
        the star rows are stored too.
    frame : `FrameRecord`
        The frame the entry measures.
    target_id : `str`
        The target the frame belongs to.
    run_id : `str`
        The run the rows belong to.
    job_id : `str` or `None`
        The job, if any.
    measured_at : `datetime`
        When the set-aside step measured (with a time zone).
    capture_setting_id : `int` or `None`
        The frame's capture setting row.
    action_taken : `str` or `None`, optional
        What the step did with the frame, such as the text of
        `set_aside_action_text` when it moved the frame. A processing
        decision is stored as its measurement plus the action taken, so both
        rows carry it. `None` for a frame that was kept.

    Returns
    -------
    measurements : `list` [`QualityMeasurement`]
        One sky median row and one sky unevenness row. A row is
        ``not_measured`` with a reason when the check could not be made for
        the frame. Both rows carry the action taken.
        When the step measured the stars, the star width and elongation rows
        follow, the same rows a full frame
        measurement stores (`star_shape_measurements`), so the next stack
        reads the stored values and does not run Siril on the frame again.
    """
    subject = frame_subject(
        frame.path, target_id, frame.capture._started_unix, capture_setting_id=capture_setting_id
    )
    common = {
        "definition_version": 1,
        "subject": subject,
        "origin": MeasurementOrigin.MEASURED,
        "run_id": run_id,
        "job_id": job_id,
        "measured_at": measured_at,
        "action_taken": action_taken,
    }
    rows = []
    for metric, value, missing_reason in (
        (FRAME_SET_ASIDE_SKY_MEDIAN, measurement.get("sky_median_adu"), "the median could not be computed"),
        (
            FRAME_SKY_UNEVENNESS,
            measurement.get("sky_unevenness"),
            "the night had too few frames with a sky grid to compare against",
        ),
    ):
        if value is None or not math.isfinite(float(value)):
            rows.append(
                QualityMeasurement(
                    metric=metric, status=MeasurementStatus.NOT_MEASURED, reason=missing_reason, **common
                )
            )
        else:
            rows.append(
                QualityMeasurement(
                    metric=metric, status=MeasurementStatus.MEASURED, value=float(value), **common
                )
            )
    star_shapes = measurement.get("_star_shapes")
    if star_shapes is not None:
        rows.extend(
            star_shape_measurements(
                star_shapes,
                frame,
                target_id,
                run_id=run_id,
                job_id=job_id,
                measured_at=measured_at,
                capture_setting_id=capture_setting_id,
            )
        )
    return measurements_to_store(rows)


def _keep_star_shape(frame: FrameRecord, star_shapes: StarShapes) -> None:
    """Put the measured star width and roundness on the frame's record.

    Parameters
    ----------
    frame : `FrameRecord`
        The frame. A spectral frame is left without a star width: its streaks
        are spectra.
    star_shapes : `StarShapes`
        What Siril measured on it.
    """
    if frame_is_spectral(frame):
        return
    elongation = star_shapes.elongation
    frame.quality.star_width_px = star_shapes.width_px
    frame.quality.star_roundness = None if elongation is None else 1.0 / elongation
    frame.quality._star_width_method = STAR_WIDTH_METHOD


def _keep_sky_glow(frame: FrameRecord, measurements: Sequence[QualityMeasurement]) -> None:
    """Put the measured brightness of the sky on the frame's record.

    Parameters
    ----------
    frame : `FrameRecord`
        The frame.
    measurements : `Sequence` [`QualityMeasurement`]
        The frame's rows. A color camera has one sky row for each color, and
        their median is kept.
    """
    frame.quality.sky_glow = median_or_none(
        row.value
        for row in measurements
        if row.metric == FRAME_SKY_RATE_E_PER_S_PER_PX and row.value is not None
    )


def _keep_saturated_stars(frame: FrameRecord, measurements: Sequence[QualityMeasurement]) -> None:
    """Put the share of saturated stars on the frame's record.

    Parameters
    ----------
    frame : `FrameRecord`
        The frame. A spectral frame is left without it: Siril's list holds no
        stars there.
    measurements : `Sequence` [`QualityMeasurement`]
        The frame's rows.
    """
    if frame_is_spectral(frame):
        return
    frame.quality.saturated_star_fraction = next(
        (row.value for row in measurements if row.metric == FRAME_SATURATED_STAR_FRACTION), None
    )


def _save_stamps(save_target: Callable[[], None] | None, notes: list[str]) -> None:
    """Save the frames' stamps, never letting a failure end the run.

    Parameters
    ----------
    save_target : `Callable` or `None`
        The caller's save function, or `None` when it keeps no stamps.
    notes : `list` [`str`]
        The run's notes. A failure adds one sentence the first time.
    """
    if save_target is None:
        return
    try:
        save_target()
    except (AstrometricsError, sqlite3.Error, OSError) as error:
        logger.warning("Could not save the measurement stamps of the frames: %s", error)
        note = f"the measurement stamps could not be saved ({error}); the frames may be measured again"
        if note not in notes:
            notes.append(note)


def record_frame_measurements_for_target(
    target: Target,
    session: FrameMeasurementSession,
    *,
    frames: Sequence[FrameRecord] | None = None,
    limit: int | None = None,
    save_target: Callable[[], None] | None = None,
    wait_for_turn: bool = True,
) -> FrameMeasurementSummary:
    """Measure the light frames that need it and store the rows.

    Every caller reaches the measurement through this function, so the guards
    are here: only one run per target, and only one run in the process reading
    frames at a time (see the module docstring).

    Parameters
    ----------
    target : `Target`
        The target. Its frames are stamped in memory as they are measured.
    session : `FrameMeasurementSession`
        The store, bias finder and run identity for this run.
    frames : `Sequence` [`FrameRecord`], optional
        Only these frames (light frames among them are used). Every light
        frame of the target when omitted. The sync and the ingestion pass the
        frames they added, so an old, never-measured frame is not swept in.
    limit : `int`, optional
        Measure at most this many frames, newest first. The rest wait for the
        next run. No limit when omitted; the stacking stage passes none.
    save_target : `Callable`, optional
        Called every `STAMP_SAVE_INTERVAL_FRAMES` newly stamped frames and
        once at the end, when any frame was stamped, to save the target's
        stamps. It is called even if the run was interrupted by an error. It
        should save only the stamps (see
        `target_records.save_quality_stamps`), so that it never overwrites
        other changes to the stored target. A failure of the save is logged
        and noted, not raised.
    wait_for_turn : `bool`, optional
        `True` (default) waits when another target's run is reading frames
        (a cancel of the bound job ends the wait). `False` returns at once
        instead.

    Returns
    -------
    summary : `FrameMeasurementSummary`
        The counts and notes of the run. When the run was skipped because the
        target is already being measured (or, with ``wait_for_turn=False``,
        because another run has the turn), ``already_running`` is `True`, the
        counts are zero, and a note says why.
    """
    with _measurement_turn(target.id, wait_for_turn=wait_for_turn) as refusal:
        if refusal is not None:
            return FrameMeasurementSummary(target_id=target.id, already_running=True, notes=[refusal])
        return _measure_target_frames(target, session, frames, limit, save_target)


def _star_shapes_of(
    batch: Sequence[tuple[FrameRecord, os.stat_result, int]], session: FrameMeasurementSession
) -> dict[str, StarShapes]:
    """Give the star shapes of some frames, measuring the ones not yet known.

    Parameters
    ----------
    batch : `Sequence` [`tuple`]
        Frames that wait to be measured.
    session : `FrameMeasurementSession`
        The run, with the shapes an earlier step measured.

    Returns
    -------
    shapes : `dict` [`str`, `StarShapes`]
        One entry for each frame, by path.
    """
    paths = [frame.path for frame, _file_state, _capture_setting_id in batch]
    measured = measure_star_shapes([path for path in paths if path not in session.star_shapes])
    return {path: measured[path] if path in measured else session.star_shapes[path] for path in paths}


def _measure_target_frames(
    target: Target,
    session: FrameMeasurementSession,
    frames: Sequence[FrameRecord] | None,
    limit: int | None,
    save_target: Callable[[], None] | None,
) -> FrameMeasurementSummary:
    """Measure the frames that need it, with the run's turn already held.

    Parameters
    ----------
    target : `Target`
        The target.
    session : `FrameMeasurementSession`
        The store, bias finder and run identity.
    frames : `Sequence` [`FrameRecord`] or `None`
        Only these frames, or every light frame when `None`.
    limit : `int` or `None`
        The most frames to measure.
    save_target : `Callable` or `None`
        Saves the stamps (see `record_frame_measurements_for_target`).

    Returns
    -------
    summary : `FrameMeasurementSummary`
        The counts and notes of the run.

    Raises
    ------
    RunAbandonedError
        If the job was cancelled. The frames not yet started are not
        measured, and the stamps of the frames done are saved.
    """
    started = time.monotonic()
    chosen = list(target.frames if frames is None else frames)
    lights = list(chosen)
    lights.sort(
        key=lambda frame: (
            frame.capture._started_unix if frame.capture._started_unix is not None else -math.inf
        ),
        reverse=True,
    )
    summary = FrameMeasurementSummary(target_id=target.id, frames_considered=len(lights))

    # One store query finds frames a profile edit made measurable.
    profile_gap_closed = frames_whose_camera_profile_gap_closed(
        session.store, target.id, lights, session.camera_profile
    )
    pending: list[tuple[FrameRecord, os.stat_result, int]] = []
    failure_notes: list[str] = []
    cut_short_notes: list[str] = []
    deferred_count = 0
    for frame in lights:
        file_state = _stat_or_none(frame.path)
        if file_state is None:
            summary.frames_failed += 1
            failure_notes.append(f"{os.path.basename(frame.path)}: the file cannot be read")
            continue
        if not frame_needs_measuring(frame, file_state) and frame.path not in profile_gap_closed:
            summary.frames_skipped_unchanged += 1
            continue
        if limit is not None and len(pending) >= limit:
            deferred_count += 1
            continue
        try:
            pending.append((frame, file_state, session.capture_setting_id(frame)))
        except AstrometricsError as error:
            summary.frames_failed += 1
            failure_notes.append(f"{os.path.basename(frame.path)}: {error}")

    # Progress goes only to a job this run registered for itself. A run nested
    # in a parent job (stacking, ingestion) leaves the parent's progress alone.
    progress_job = session.progress_job
    caller_context = contextvars.copy_context()
    unsaved_stamp_count = 0
    night_ids: set[str] = set()

    def measure_in_job_context(
        item: tuple[FrameRecord, os.stat_result, int], star_shapes: StarShapes
    ) -> list[QualityMeasurement]:
        """Measure one frame inside a copy of the caller's job context.

        Returns
        -------
        measurements : `list` [`QualityMeasurement`]
            The frame's rows.
        """
        frame, _file_state, capture_setting_id = item
        return caller_context.copy().run(session.measure, frame, target.id, capture_setting_id, star_shapes)

    pool: Executor
    submit: Callable[[tuple[FrameRecord, os.stat_result, int], StarShapes], Future[list[QualityMeasurement]]]
    if session.use_worker_processes and len(pending) > 1:
        # "spawn", never "fork": a forked child of the backend would inherit
        # the state of its network and database libraries (the same reason as
        # in `utilities/parallel_batch.py`).
        pool = ProcessPoolExecutor(
            max_workers=min(MEASUREMENT_WORKER_COUNT, len(pending)),
            mp_context=multiprocessing.get_context("spawn"),
            initializer=_initialize_measurement_worker,
        )

        def submit(
            item: tuple[FrameRecord, os.stat_result, int], star_shapes: StarShapes
        ) -> Future[list[QualityMeasurement]]:
            """Send one frame to a worker process.

            Returns
            -------
            future : `Future`
                The frame's rows, when the worker finishes.
            """
            frame, _file_state, capture_setting_id = item
            return pool.submit(
                run_measurement_task, session.prepare_task(frame, target.id, capture_setting_id, star_shapes)
            )

    else:
        pool = ThreadPoolExecutor(max_workers=MEASUREMENT_WORKER_COUNT)

        def submit(
            item: tuple[FrameRecord, os.stat_result, int], star_shapes: StarShapes
        ) -> Future[list[QualityMeasurement]]:
            """Send one frame to a worker thread.

            Returns
            -------
            future : `Future`
                The frame's rows, when the worker finishes.
            """
            return pool.submit(measure_in_job_context, item, star_shapes)

    # A run with its own job reports through the job. A run nested in a
    # parent job writes progress lines for the parent's stage instead.
    nested_progress = LoopProgress("Measured", len(pending)) if progress_job is None else None
    try:
        # A cancel is seen while waiting, cancels the frames not yet started
        # and does not wait for the ones in progress.
        with stopping_on_abandonment(pool):
            done_count = 0
            for start in range(0, len(pending), IMAGES_PER_SIRIL_RUN):
                batch = pending[start : start + IMAGES_PER_SIRIL_RUN]
                shapes = _star_shapes_of(batch, session)
                futures = {submit(item, shapes[item[0].path]): item for item in batch}
                for future in completed_unless_abandoned(futures):
                    done_count += 1
                    frame, file_state, _capture_setting_id = futures[future]
                    failure: str | None = None
                    cut_short = False
                    try:
                        measurements = future.result()
                        if frame_was_unreadable(measurements):
                            failure = "the file could not be read"
                        else:
                            summary.rows_written += session.record(measurements_to_store(measurements))
                            cut_short = frame_was_cut_short(measurements)
                    except RunAbandonedError:
                        # A cancel is not one frame's failure.
                        raise
                    except Exception as error:  # one frame's failure must not end the run
                        # The image libraries (photutils, SciPy) can raise
                        # errors outside the named read and data errors, such
                        # as a MemoryError. They cost this frame only.
                        logger.exception("Measuring %s failed", frame.path)
                        failure = f"{type(error).__name__}: {error}"
                    if failure is None and cut_short:
                        # Not stamped: the next run measures the frame again.
                        summary.frames_cut_short += 1
                        cut_short_notes.append(os.path.basename(frame.path))
                    elif failure is None:
                        _stamp_frame_as_measured(frame, file_state)
                        _keep_star_shape(frame, shapes[frame.path])
                        _keep_sky_glow(frame, measurements)
                        _keep_saturated_stars(frame, measurements)
                        if frame.capture._started_unix is not None:
                            night_ids.add(observing_night_id(frame.capture._started_unix))
                        unsaved_stamp_count += 1
                        summary.frames_measured += 1
                        if unsaved_stamp_count >= STAMP_SAVE_INTERVAL_FRAMES:
                            _save_stamps(save_target, failure_notes)
                            unsaved_stamp_count = 0
                    else:
                        summary.frames_failed += 1
                        failure_notes.append(f"{os.path.basename(frame.path)}: {failure}")
                        logger.warning("Could not measure %s: %s", frame.path, failure)
                    if progress_job is not None:
                        progress_job.report_count(
                            done_count, len(pending), f"Measured {done_count} of {len(pending)} frames"
                        )
                    if nested_progress is not None:
                        nested_progress.tick()
    finally:
        if unsaved_stamp_count:
            _save_stamps(save_target, failure_notes)

    summary.observing_night_ids = sorted(night_ids)
    summary.notes = failure_notes[:FAILURE_NOTES_LIMIT]
    if cut_short_notes:
        summary.notes.append(
            f"The stars of {len(cut_short_notes)} frame(s) were not measured because Siril could not run. "
            f"They are measured again on the next run (first: {cut_short_notes[0]})."
        )
    if deferred_count:
        summary.notes.append(f"{deferred_count} frame(s) over the limit wait for the next run.")
    if len(failure_notes) > FAILURE_NOTES_LIMIT:
        summary.notes.append(f"{len(failure_notes) - FAILURE_NOTES_LIMIT} more frame(s) failed.")
    summary.seconds = time.monotonic() - started
    return summary


def record_stage_frame_quality(
    target: Target,
    kept_frames: Sequence[FrameRecord],
    set_aside_measurements: Sequence[dict[str, Any]],
    all_checked_frames: Sequence[FrameRecord],
    recording: FrameQualityRecording,
    measured_at: datetime,
    save_target: Callable[[], None] | None = None,
    actions_by_path: Mapping[str, str] | None = None,
) -> FrameMeasurementSummary:
    """Store what the stacking stage measured about a target's frames.

    The stacking stage calls this after the set-aside step, which runs only
    for imaging stacks with the set-aside check turned on. It records two
    things:

    1. The set-aside step's own numbers (median pixel value, sky
       unevenness and pointing offset) for every frame it measured, kept
       or moved. Today only the moved frames' numbers reach a file.
       When the step measured a frame's stars itself, the star width,
       elongation and angle rows are stored with them
       (`set_aside_measurements_for_frame`).
    2. The full frame measurement for every kept frame whose file has not been
       measured yet, through `record_frame_measurements_for_target` (the same
       path as every other caller). There is no limit on the number of
       frames, and the stage waits for the library's turn when another
       target's run is reading frames, so each frame is measured once and
       the stored numbers grow to cover the whole target. A cancel is seen
       while it waits. When a run for this same target is already going,
       this step is skipped, because that run measures the frames, and a note
       in the summary says so.

    The set-aside step reads each file into its own arrays and returns only
    numbers, so there are no loaded pixels to reuse. The full measurement
    therefore reads the frame again. Sharing the pixels would mean changing
    both readers, for a read that the file system cache usually still holds.

    Parameters
    ----------
    target : `Target`
        The target being stacked. Its kept frames are stamped in memory.
    kept_frames : `Sequence` [`FrameRecord`]
        The frames that stay in the stack.
    set_aside_measurements : `Sequence` [`dict`]
        `SetAsideReport.measurements`.
    all_checked_frames : `Sequence` [`FrameRecord`]
        Every frame the set-aside step looked at, moved ones included, to
        match the numbers to a frame by path.
    recording : `FrameQualityRecording`
        The configuration and the shared calibration library, given by the
        caller of the stage.
    measured_at : `datetime`
        When the stack started, with a time zone, supplied by the caller.
    save_target : `Callable`, optional
        Saves the frames' stamps (see `record_frame_measurements_for_target`).
        When it is not given, `recording.save_target` is used. The stage saves
        the whole target itself later when neither is given.
    actions_by_path : `Mapping` [`str`, `str`], optional
        For each frame the set-aside step moved (by its original path), the
        ``action_taken`` text stored with its set-aside rows
        (`SetAsideReport.actions_by_path`). Frames not listed get none.

    Returns
    -------
    summary : `FrameMeasurementSummary`
        The counts of the full frame measurements. ``rows_written`` also
        counts the set-aside rows.
    """
    frames_by_path = {frame.path: frame for frame in all_checked_frames}
    needing = []
    kept_lights = list(kept_frames)
    profile_gap_closed = frames_whose_camera_profile_gap_closed(
        QualityStore.from_configuration(recording.configuration),
        target.id,
        kept_lights,
        lambda frame: resolve_camera_profile(frame.capture.camera),
    )
    for frame in kept_lights:
        file_state = _stat_or_none(frame.path)
        # A frame whose file is missing is left to the stage's own errors.
        if file_state is not None and (
            frame_needs_measuring(frame, file_state) or frame.path in profile_gap_closed
        ):
            needing.append(frame)
    summary = FrameMeasurementSummary(target_id=target.id)
    if not set_aside_measurements and not needing:
        return summary
    session = FrameMeasurementSession(
        QualityStore.from_configuration(recording.configuration),
        recording.calibration_library,
        measured_at=measured_at,
        star_shapes={
            measurement["path"]: measurement["_star_shapes"]
            for measurement in set_aside_measurements
            if measurement.get("_star_shapes") is not None
        },
    )
    for measurement in set_aside_measurements:
        frame = frames_by_path.get(measurement.get("path"))
        if frame is None:
            continue
        try:
            rows = set_aside_measurements_for_frame(
                measurement,
                frame,
                target.id,
                run_id=session.run_id,
                job_id=session.job_id,
                measured_at=session.measured_at,
                capture_setting_id=session.capture_setting_id(frame),
                action_taken=(actions_by_path or {}).get(frame.path),
            )
            summary.rows_written += session.record(rows)
        except AstrometricsError as error:
            logger.warning("Could not store the set-aside check measurements of %s: %s", frame.path, error)
    if needing:
        full_summary = record_frame_measurements_for_target(
            target,
            session,
            frames=needing,
            save_target=save_target if save_target is not None else recording.save_target,
        )
        full_summary.rows_written += summary.rows_written
        return full_summary
    return summary


def record_target_frame_measurements(
    target: Target,
    configuration: AppConfiguration,
    calibration_library: Any,
    measured_at: datetime,
    *,
    frames: Sequence[FrameRecord] | None = None,
    save_target: Callable[[], None] | None = None,
) -> FrameMeasurementSummary:
    """Measure a target's light frames once and store the numbers, as a job.

    Adding frames to the library ends with this. It records a
    ``quality`` job (or joins the job already running), builds the run's
    session and calls `record_frame_measurements_for_target`.

    Parameters
    ----------
    target : `Target`
        The target. Its frames are stamped in memory as they are measured.
    configuration : `AppConfiguration`
        The settings, which give the quality store.
    calibration_library : `CalibrationLibrary`
        The calibration library, for the bias level of each setting.
    measured_at : `datetime`
        When the measurement is made, with a time zone. The caller reads
        the clock; a pipeline never does.
    frames : `Sequence` [`FrameRecord`], optional
        Only these frames. Every light frame of the target when omitted.
    save_target : `Callable`, optional
        Saves the target's stamps (see `record_frame_measurements_for_target`).

    Returns
    -------
    summary : `FrameMeasurementSummary`
        How many frames were measured, skipped or failed, and how many rows
        were written.
    """
    from astrometricslib.foundation.jobs.runner import registered_job

    with registered_job(job_type="quality", target_id=target.id) as job:
        # The run gets its own run id and reports progress only when it
        # registered (or joined) a job of its own, or the one that added the
        # frames. Called from inside
        # another job (stacking, ingestion), it leaves that job's progress
        # and id alone.
        session = FrameMeasurementSession(
            QualityStore.from_configuration(configuration),
            calibration_library,
            progress_job=job if job.job_id is not None and job.job_type in ("quality", "frames") else None,
            measured_at=measured_at,
        )
        return record_frame_measurements_for_target(target, session, frames=frames, save_target=save_target)
