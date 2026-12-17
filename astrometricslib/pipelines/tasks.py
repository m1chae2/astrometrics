"""Everything involved in running analyses across pipelines.

Three layers, smallest first:

- `stack_frames_with_timeout` runs Siril stacking as a tracked job (so
  it shows up in the UI's job tracker), abandoning it if it takes too
  long, since the underlying process can occasionally hang.
- `analyze_target` picks which single analysis pipeline runs, by name
  ("astrometry", "spectroscopy", "photometry", or "asteroid_detection"),
  via `PIPELINE_RUNNERS` -- adding a fifth mode means adding a module
  under `pipelines/` and one entry to that dict; nothing else here
  needs to change.
- `run_full_pipeline` runs every stage for one target, start to finish:
  stacks its raw frames, plate-solves the result, tracks star
  brightness (photometry), and pulls out light spectra (spectroscopy)
  when there are any. Photometry and spectroscopy only read
  astrometry's plate solution; without one they are skipped with the
  reason ``needs astrometry: ...``. It saves the target's record after
  each stage, not just once at the end, so a later stage crashing (a
  bad frame, a timed-out solve, an OOM kill) does not throw away an
  earlier stage's results along with it -- the same per-stage save
  discipline
  `backend/services/analysis/analysis_orchestrator.py` already uses
  for UI-triggered single-stage runs. Its only caller is
  `target_batch.py`, which runs many targets through this same sequence
  in parallel worker processes; this module doesn't know or care about
  that, it just runs one target's full sequence.

Every runner `analyze_target` can dispatch to takes the same five
arguments (``target``, ``frames``, ``filter_type``, ``catalog_access``,
``path``, plus ``**kwargs``) even though most of them ignore some of it
-- astrometry and spectroscopy never look at ``frames``/``filter_type``,
and asteroid recovery does not even use ``catalog_access``. One shared
signature is what lets `PIPELINE_RUNNERS` dispatch on name alone,
instead of every call site needing to know which pipeline wants which
subset of arguments.
"""

import logging
import os
import threading
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from astrometricslib._internal.drivers.driver_set import Drivers
from astrometricslib.foundation.config import get_configuration
from astrometricslib.foundation.errors import (
    AstrometricsError,
    ConflictError,
    InvalidArgumentError,
    ProcessingError,
)
from astrometricslib.foundation.jobs.runner import current_job_id, registered_job, report_started_jobs
from astrometricslib.foundation.parameter_context import (
    equipment_parameter_context,
    frames_parameter_context,
    record_basis,
)
from astrometricslib.foundation.run_abandonment import (
    RunAbandonedError,
    RunAbandonment,
    bind_abandonment,
    raise_if_abandoned,
)
from astrometricslib.foundation.run_tally import RunTally
from astrometricslib.foundation.storage.process_locks import acquire_resource_slot
from astrometricslib.models.processing_results import ProcessTargetResult
from astrometricslib.models.quality.quality_summary import (
    PHOTOMETRY_PIPELINE_VERSION,
    SPECTROSCOPY_PIPELINE_VERSION,
)
from astrometricslib.models.target import FrameRecord, Target
from astrometricslib.models.tuned_parameter import RunBasis
from astrometricslib.pipelines.analysis_stage_names import ANALYSIS_STAGES
from astrometricslib.pipelines.asteroid_detection.runner import run_asteroid_detection_analysis
from astrometricslib.pipelines.astrometry.runner import run_astrometry_analysis
from astrometricslib.pipelines.photometry.runner import run_photometry_analysis
from astrometricslib.pipelines.shared.analysis_configuration import (
    analysis_frames_and_configuration,
    context_filter_name,
    report_left_out,
)
from astrometricslib.pipelines.shared.camera_passes import ProcessingFrameSelection
from astrometricslib.pipelines.shared.filter_selection import split_frames_by_filter
from astrometricslib.pipelines.shared.frame_grouping import (
    frame_is_spectral,
    select_frames_for_processing,
    split_standard_and_spectral_frames,
)
from astrometricslib.pipelines.shared.provenance_recording import stacked_image_entity_id
from astrometricslib.pipelines.shared.quality.notices import needs_astrometry_measurement
from astrometricslib.pipelines.shared.quality.pipeline_measurements import (
    PipelineRunContext,
    build_and_record_measurements,
    make_run_id,
)
from astrometricslib.pipelines.shared.stack_entries import (
    imaging_stacks_of,
    newest_stack_of,
    newest_stack_path,
    photometry_stack_of,
    spectral_stacks_of,
    stack_entry_for_path,
    stack_made_at,
)
from astrometricslib.pipelines.shared.target_center_hint import resolve_spectral_stack_solution
from astrometricslib.pipelines.spectroscopy.runner import run_spectroscopy_analysis
from astrometricslib.utilities.exceptions import DATA_ERRORS

if TYPE_CHECKING:
    from collections.abc import Callable

    from astrometricslib.pipelines.stacking.frame_measurement_run import FrameQualityRecording

logger = logging.getLogger(__name__)

# -- Stacking, as a tracked job with a hard timeout --------------------

# Maximum allowed time for an external stacking task to run.
# The timeout grows with the number of frames (N) because adding more
# frames increases the amount of work the stacking process has to do.
#
# The base time (300s) and per-frame time (30s) act as a safety net
# to detect if the process is stuck, not as an expected run time. They
# make sure that slow color processing can finish without being cut off
# early, while giving plenty of extra time for fast black-and-white processing.
STACKING_TIMEOUT_BASE_SECONDS = 300
STACKING_TIMEOUT_PER_FRAME_SECONDS = 30

# Retained for callers that still pass an explicit budget; equivalent to
# the previous flat value and used only as a floor.
STACKING_TIMEOUT_SECONDS = 600

# Poll interval while waiting on a stacking thread. Small relative to
# the minimum 600s budget, so a genuine timeout overshoots by at most
# this much, while still letting the deadline pick up lock waits that
# accrue after the wait began.
_STACKING_TIMEOUT_POLL_SECONDS = 2.0

# How long to wait, after giving up on a stack and stopping its Siril, for the
# stack's thread to end and give its slot back. Stopping Siril takes about a
# quarter of a second (see `run_abandonment.STOP_GRACE_SECONDS`) and the
# thread's clean-up removes a scratch folder, so ten seconds is generous. A
# chosen bound, not a measured one: if it passes, the thread is simply left to
# finish on its own.
_ABANDONED_THREAD_JOIN_SECONDS = 10.0


def compute_stacking_timeout_seconds(frame_count: int) -> int:
    """Calculate how long the stacking process is allowed to run.

    Stacking takes longer when there are more images (frames). This
    function adds a base time allowance to a per-image allowance to
    set a deadline. If it takes longer than this, something is probably stuck.

    Parameters
    ----------
    frame_count : `int`
        The number of images being stacked.

    Returns
    -------
    timeout_seconds : `int`
        The maximum allowed time in seconds.
    """
    scaled_timeout = STACKING_TIMEOUT_BASE_SECONDS + STACKING_TIMEOUT_PER_FRAME_SECONDS * max(0, frame_count)
    return int(max(STACKING_TIMEOUT_SECONDS, scaled_timeout))


def _stack_with_job_tracking(
    target: Target,
    frames_to_stack: list[FrameRecord],
    measured_at: datetime | None = None,
    quality_recording: FrameQualityRecording | None = None,
) -> str | None:
    """Run Siril stacking, registered as a job the UI can track.

    Parameters
    ----------
    target : Target
        The target being stacked.
    frames_to_stack : list
        The frames to combine.
    measured_at : `datetime`, optional
        When the run started, with a time zone, for the quality rows the
        stacking stage stores. The caller supplies it because pipeline code
        does not read the clock. `None` (for tests only) stores no rows.
    quality_recording : `FrameQualityRecording`, optional
        The configuration and shared calibration library for those rows.
        `None` stores no rows.

    Returns
    -------
    stacked_path : str or None
        The path to the final combined image file, or None if it failed.
    """
    with registered_job(
        job_type="stacking",
        target_id=target.id,
        completed_message=f"[{target.id}] Stacking completed",
        failed_message=f"[{target.id}] Stacking failed",
    ) as job:
        job.info(f"[{target.id}] Stacking job started (Job: {job.job_id}).")

        from astrometricslib.pipelines.stacking import stage as stacking_tasks

        stacked_path = stacking_tasks.stack_frames(
            target,
            frames_to_stack=frames_to_stack,
            job_id=job.job_id,
            measured_at=measured_at,
            quality_recording=quality_recording,
        )
        # Stacking can finish without raising and still produce no
        # image, so the outcome is decided here rather than left to the
        # context manager's "no exception means success" default.
        job.mark(
            "completed" if stacked_path else "failed",
            100,
            message="Stacking completed" if stacked_path else "Stacking failed",
        )
        return stacked_path


def _record_abandoned_stack(
    target: Target,
    measured_at: datetime | None,
    quality_recording: FrameQualityRecording | None,
    *,
    working_seconds: float,
    budget_seconds: float,
    job_id: str | None = None,
) -> None:
    """Store the quality row that says a stack was abandoned.

    The row is a processing-decision measurement (`stacking.abandoned_after_s`)
    on the stacking run. Its check outcome is ``failed``, so it is a warning
    of the stacking job. It is stored even when the target has no stack
    summary yet. Nothing is stored when the caller gave no time or no
    recording information, as in tests. A failure to store never reaches the
    caller.

    Parameters
    ----------
    target : `Target`
        The target whose stack was abandoned.
    measured_at : `datetime` or `None`
        When the run started, with a time zone.
    quality_recording : `FrameQualityRecording` or `None`
        The configuration that locates the quality database.
    working_seconds : `float`
        How long the stack worked, not counting time waiting for the Siril
        lock.
    budget_seconds : `float`
        The time budget the stack ran past.
    job_id : `str`, optional
        The stacking job that was abandoned. The row carries it, so the job
        can list the timeout as one of its warnings.
    """
    if measured_at is None or quality_recording is None:
        return
    from astrometricslib.models.quality.quality_summary import STACKING_PIPELINE_VERSION
    from astrometricslib.pipelines.shared.quality.pipeline_measurements import (
        PipelineRunContext,
        record_run_measurements,
    )
    from astrometricslib.pipelines.stacking.post_processing.record_quality import (
        abandoned_stack_measurements,
    )

    context = PipelineRunContext.from_options(
        target.id, "stacking", STACKING_PIPELINE_VERSION, {"job_id": job_id, "measured_at": measured_at}
    )
    if context is None:
        return
    record_run_measurements(
        abandoned_stack_measurements(context, working_seconds, budget_seconds),
        config=quality_recording.configuration,
    )


def _record_target_size(target: Target) -> None:
    """Record the target's catalog size as the run's target-size basis.

    The values sized to the target (issue #175) follow it. A target with no
    stored size (a point source, or one SIMBAD gives no size for) records
    nothing, and those values keep their reference-setup sizes.

    Parameters
    ----------
    target : `Target`
        The target being stacked or analyzed.
    """
    major_axis_arcmin = getattr(target, "major_axis_arcmin", None)
    if major_axis_arcmin:
        record_basis(RunBasis.TARGET_SIZE_ARCSEC, float(major_axis_arcmin) * 60.0)


def stack_frames_with_timeout(
    target: Target,
    frames_to_stack: list[FrameRecord],
    timeout_seconds: int | None = None,
    measured_at: datetime | None = None,
    quality_recording: FrameQualityRecording | None = None,
) -> str | None:
    """Run the image stacker with a time limit so it doesn't freeze forever.

    The Siril stacking program can sometimes get stuck. This function
    runs it in the background. If it takes too long, this function stops
    that stack's own Siril processes (no others), so the background thread
    ends and gives back its place in the job queue, and returns.
    The time limit only counts time spent actually working, not time
    spent waiting in line for the CPU.

    Parameters
    ----------
    target : Target
        The target name being stacked.
    frames_to_stack : list
        The image frames we want to combine.
    timeout_seconds : int, optional
        The maximum time allowed in seconds. If blank, it calculates
        a budget based on the number of frames.
    measured_at : `datetime`, optional
        When the run started, with a time zone, for the quality rows the
        stacking stage stores. The caller supplies it because pipeline code
        does not read the clock. `None` (for tests only) stores no rows.
    quality_recording : `FrameQualityRecording`, optional
        The configuration and shared calibration library for those rows.
        `None` stores no rows.

    Returns
    -------
    stacked_path : str or None
        The path to the combined image file, or None if it timed out.

    Raises
    ------
    Exception
        Any error that happened during stacking is passed up to here.
    """  # ruff: ignore[docstring-extraneous-exception] -- `raise
    # outcome["error"]` re-raises a captured exception object,
    # which pydoclint cannot resolve to a declared type statically.
    from astrometricslib._internal.drivers.siril.core import lock as siril_lock

    if timeout_seconds is None:
        timeout_seconds = compute_stacking_timeout_seconds(len(frames_to_stack))

    outcome: dict[str, Any] = {}
    # This stack's own total of Siril-lock waiting. The stacking thread binds
    # it, so the waits of other stacks in the process are not mixed in.
    lock_wait = RunTally()
    # This stack's own Siril processes. Giving up on the stack stops them (and
    # only them), so the thread ends and gives its slot back.
    abandonment = RunAbandonment()
    # Filled by the stacking thread with the id of its job (see below).
    stacking_job_ids: list[str | None] = []

    def _run_stacking() -> None:
        try:
            # The thread does not inherit the caller's parameter context, so
            # it sets the one of the frames' setup and filter itself.
            with (
                siril_lock.bind_lock_wait(lock_wait),
                bind_abandonment(abandonment),
                report_started_jobs(lambda handle: stacking_job_ids.append(handle.job_id)),
                frames_parameter_context(frames_to_stack),
            ):
                _record_target_size(target)
                outcome["path"] = _stack_with_job_tracking(
                    target, frames_to_stack, measured_at, quality_recording
                )
        except RunAbandonedError:
            # The caller gave up and already returned; there is nobody to
            # report to, and nothing may be recorded as a result.
            logger.info("[%s] The abandoned stacking thread has stopped.", target.id)
        except Exception as stacking_error:
            # This runs in its own thread, so any error is kept here and
            # raised again in the calling thread below. The traceback is
            # logged at debug level in case that never happens (a timeout).
            logger.debug("[%s] Stacking thread raised an error.", target.id, exc_info=True)
            outcome["error"] = stacking_error

    stacking_thread = threading.Thread(target=_run_stacking, daemon=True)
    started_at = time.monotonic()
    stacking_thread.start()

    # Polled rather than a single join so the deadline can absorb lock
    # waits that only become known while this stack is queued. The
    # interval is short enough that the overshoot past a real timeout is
    # negligible against a budget measured in minutes.
    while True:
        stacking_thread.join(_STACKING_TIMEOUT_POLL_SECONDS)
        if not stacking_thread.is_alive():
            break
        elapsed_s = time.monotonic() - started_at
        if elapsed_s >= timeout_seconds + lock_wait.total:
            break

    if stacking_thread.is_alive():
        lock_wait_seconds = lock_wait.total
        logger.warning(
            "[%s] Stacking timed out after %s seconds of working time (%.0fs of Siril-lock wait "
            "excluded). Abandoning this stack.",
            target.id,
            timeout_seconds,
            lock_wait_seconds,
        )
        # Stop this stack's Siril, so its thread ends and gives up its slot.
        abandonment.abandon()
        # Let the thread unwind, so the slot is free when this returns.
        stacking_thread.join(_ABANDONED_THREAD_JOIN_SECONDS)
        # A timeout is a quality event, not just a log line. It is recorded
        # as a row on this run (`stacking.abandoned_after_s`), never on the
        # target's earlier stack summary, which describes a different run.
        _record_abandoned_stack(
            target,
            measured_at,
            quality_recording,
            working_seconds=max(0.0, time.monotonic() - started_at - lock_wait_seconds),
            budget_seconds=timeout_seconds,
            job_id=next((job_id for job_id in stacking_job_ids if job_id), None),
        )
        return None

    if "error" in outcome:
        raise outcome["error"]

    return outcome.get("path")


# -- Picking which single analysis pipeline runs, by name --------------

PIPELINE_RUNNERS = {
    "astrometry": run_astrometry_analysis,
    "spectroscopy": run_spectroscopy_analysis,
    "photometry": run_photometry_analysis,
    "asteroid_detection": run_asteroid_detection_analysis,
}


def analyze_target(
    target: Target,
    frames: list[FrameRecord] | None = None,
    pipeline_type: str = "astrometry",
    filter_type: str | None = None,
    catalog_access=None,  # ruff: ignore[missing-type-function-argument]
    path: str | None = None,
    measured_at: datetime | None = None,
    analyzed_stack: str | None = None,
    **kwargs,  # ruff: ignore[missing-type-kwargs]
) -> dict[str, Any]:
    """Run a specific analysis pipeline on the given target.

    You can ask it to run "astrometry" (finding star positions),
    "spectroscopy" (light spectrum), "photometry" (brightness changes),
    or "asteroid_detection" (finding moving rocks).

    Parameters
    ----------
    measured_at : datetime, optional
        The time stamped on the quality measurements the pipeline stores,
        with a time zone. Pipeline code never reads the clock, so the caller
        supplies it. With `None` (for tests only) the pipeline stores no
        quality measurements and logs a warning.
    analyzed_stack : str, optional
        For a frame-based stage (photometry), the imaging stack whose
        camera and optic the frames must match, when it is not the target's
        recorded stack. `None` uses the recorded stack.

    Returns
    -------
    result : dict
        A dictionary with the final results and status info.

    Raises
    ------
    ConflictError
        If you ask for an unknown pipeline type, or if we don't have
        the right images needed to run it.
    """
    if catalog_access is None:
        from astrometricslib._internal.drivers.catalog_access import CatalogAccess

        catalog_access = CatalogAccess()

    # Record this run in the job list so work started from a script,
    # notebook, or the command line shows up in the user interface the
    # same way a run started from the interface does. A run inside a job
    # that is already current (a caller's batch or backend job) joins it.
    with registered_job(
        job_type="analysis",
        target_id=target.id,
        completed_message=f"[{target.id}] Analysis completed successfully.",
        failed_message=f"[{target.id}] Analysis failed.",
    ) as job:
        job.info(
            f"[{target.id}] Analysis job started for {target.id} (type: {pipeline_type}, Job: {job.job_id})"
        )

        # Resolve image path for astrometry/spectroscopy modes
        # if not explicitly provided
        if not path and pipeline_type in ("astrometry", "spectroscopy"):
            if frames:
                path = frames[0].path
            elif pipeline_type == "spectroscopy" and newest_stack_path(target, spectral=True):
                path = newest_stack_path(target, spectral=True)
            elif pipeline_type == "astrometry" and newest_stack_path(target, spectral=False):
                path = newest_stack_path(target, spectral=False)
            elif target.frames:
                path = target.frames[0].path
            else:
                raise ConflictError(
                    f"No frames or stacked image available for {pipeline_type} analysis"
                    f" on target {target.id}."
                )

        # The rows this run stores carry the id of the job that made them,
        # so `Jobs.query(detail="warnings")` can list them. A run that joined
        # a caller's job uses that job's id; with no job the rows have none.
        kwargs["job_id"] = job.job_id or kwargs.get("job_id") or current_job_id()
        kwargs["measured_at"] = measured_at
        if pipeline_type == "photometry" and analyzed_stack:
            kwargs["analyzed_stack"] = analyzed_stack
        # Parameters are read for the camera and optic of the image analyzed:
        # the stack's own header for a stack-based stage, the stack's camera
        # and optic for a frame-based one. Frames of another camera or optic
        # are never mixed in: a frame-based stage keeps only the frames of
        # the analyzed configuration and reports the rest.
        analysis_camera, kept_frames, left_out = analysis_frames_and_configuration(
            target, pipeline_type, frames, path, get_configuration(), stack_path=analyzed_stack
        )
        if kept_frames is not None:
            frames = kept_frames
        if left_out and analysis_camera is not None:
            report_left_out(target.id, left_out, analysis_camera, job)
            kwargs["frames_left_out"] = left_out
        if analysis_camera is not None:
            context_manager = equipment_parameter_context(
                analysis_camera.camera,
                analysis_camera.focal_length_mm,
                context_filter_name(pipeline_type, frames or target.frames or [], analysis_camera),
            )
        else:
            context_manager = frames_parameter_context(frames or target.frames or [])
        with context_manager:
            _record_target_size(target)
            return _run_analysis_pipeline_match(
                target, frames, pipeline_type, filter_type, catalog_access, path, **kwargs
            )


def _run_analysis_pipeline_match(
    target,  # ruff: ignore[missing-type-function-argument]
    frames,  # ruff: ignore[missing-type-function-argument]
    pipeline_type,  # ruff: ignore[missing-type-function-argument]
    filter_type,  # ruff: ignore[missing-type-function-argument]
    catalog_access,  # ruff: ignore[missing-type-function-argument]
    path,  # ruff: ignore[missing-type-function-argument]
    **kwargs,  # ruff: ignore[missing-type-kwargs]
) -> dict[str, Any]:
    runner = PIPELINE_RUNNERS.get(pipeline_type)
    if runner is None:
        raise InvalidArgumentError(f"Unknown analysis type: {pipeline_type}")
    return runner(target, frames, filter_type, catalog_access, path, **kwargs)


# -- Running chosen analysis stages for one target ----------------------

STAGE_OPTIONS = {
    "astrometry": frozenset({"path", "skip_if_unchanged"}),
    "photometry": frozenset({"frames", "filter_name", "max_workers"}),
    "spectroscopy": frozenset({"path", "limit"}),
    "asteroids": frozenset({"path", "moving_object_config"}),
}
"""The options each stage accepts in its options dictionary."""

_PIPELINE_TYPES = {
    "astrometry": "astrometry",
    "photometry": "photometry",
    "spectroscopy": "spectroscopy",
    "asteroids": "asteroid_detection",
}

STAGE_PREREQUISITES: dict[str, tuple[str, ...]] = {
    # Astrometry needs only a stack to solve.
    "astrometry": (),
    # Photometry and spectroscopy read astrometry's plate solution but never
    # run astrometry: astrometry is the core layer (issue 182). Without a
    # usable solution they are skipped (see `STAGES_THAT_READ_ASTROMETRY`
    # and `missing_astrometry_reason`), so they have no stage to add here.
    "photometry": (),
    "spectroscopy": (),
    # The asteroid search works on a stack and needs no solution.
    "asteroids": (),
}
"""The stages each stage needs first, by stage name.

A prerequisite runs before the stage that needs it only when its result is
missing or out of date (see `stage_staleness_reason`). Astrometry is never
added: the stages that need it only read its result. Each stage appears as a
key, so a missing key is a coding error.
"""

STAGES_THAT_READ_ASTROMETRY = frozenset({"photometry", "spectroscopy"})
"""The stages that read astrometry's plate solution and never run astrometry.

Photometry takes its star list from the stack's ``detections`` table and every
frame's sky map from the stack's registration (`photometry/batch.py`,
`measure_sessions`). It needs a stack with current detections; it does
not work from a lone solved image.
Spectroscopy names its zero-order stars with the solution of the solved
imaging stack of the same camera and optic, or with the spectral stack's own
solution (`shared/target_center_hint.resolve_spectral_stack_solution`), and
with the detections of that same stack (its ``detections`` table). When the
solution or the detections are missing or out of
date the stage is skipped, with the reason from `missing_astrometry_reason`,
one job warning and one INFO log line (see `report_needs_astrometry`).
"""

_PIPELINE_VERSIONS = {
    "photometry": PHOTOMETRY_PIPELINE_VERSION,
    "spectroscopy": SPECTROSCOPY_PIPELINE_VERSION,
}
"""The pipeline version stamped on each stage's "needs astrometry" notice."""


def imaging_stack_path(target: Target) -> str | None:
    """Find the newest imaging stack, the one a run that names none solves.

    Parameters
    ----------
    target : `Target`
        The target to read.

    Returns
    -------
    stack_path : `str` or `None`
        The path of the target's newest imaging stack (see
        `newest_stack_of`), or `None` when the target has none or the file
        is gone.
    """
    stack = newest_stack_of(target, spectral=False)
    if stack is not None and os.path.exists(stack.stacked_image):
        return str(stack.stacked_image)
    return None


def _as_utc(moment: datetime) -> datetime:
    """Give a time a time zone, taking a bare time to be UTC.

    Parameters
    ----------
    moment : `datetime`
        A time with or without a time zone.

    Returns
    -------
    moment_utc : `datetime`
        The same time with a time zone.
    """
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _stack_to_check(
    target: Target, stack_path: str | None, *, spectral: bool
) -> tuple[Any | None, str | None]:
    """Find the stack entry a staleness check is about.

    Parameters
    ----------
    target : `Target`
        The target.
    stack_path : `str` or `None`
        The stack the caller names. Left out, the newest stack of the kind.
    spectral : `bool`
        `True` for a spectral stack, `False` for an image stack.

    Returns
    -------
    entry : `StackConfigurationResult` or `None`
        The stack entry, or `None` when there is none to check.
    reason : `str` or `None`
        Why there is none (an image that is no stack of the target, or no
        stack at all), or `None` when the entry was found.
    """
    kind = "spectral" if spectral else "imaging"
    if stack_path:
        entry = stack_entry_for_path(target, stack_path)
        if entry is None:
            return None, "an image was named, so the saved result may not match it"
        return entry, None
    entry = newest_stack_of(target, spectral=spectral)
    if entry is None:
        return None, f"the target has no {kind} stack to compare it with"
    return entry, None


def _stack_time(entry: Any) -> datetime:
    """Give the time a stack was made, for comparing with a result.

    Parameters
    ----------
    entry : `StackConfigurationResult`
        The stack entry, whose file exists.

    Returns
    -------
    made_at : `datetime`
        The ``created_at`` of the stack's stacking summary, or the file's
        modification time when the stack has no stacking summary.
    """
    made_at = stack_made_at(entry)
    if made_at is not None:
        return made_at
    return datetime.fromtimestamp(os.path.getmtime(entry.stacked_image), UTC)


def stage_result_is_current(target: Target, stage: str, stack_path: str | None = None) -> bool:
    """Say whether a stage's saved result on a stack matches that stack.

    Each stack keeps its own result (``stack.quality.astrometry`` and
    ``stack.quality.spectroscopy``), so a run on one stack never makes
    another stack look out of date. The rule, for astrometry (whose result
    photometry and spectroscopy read, see `missing_astrometry_reason`):

    - The result is current when the stack has an astrometry summary and its
      file is on disk.
    - The summary must not be older than the stack. The stack's time is the
      ``created_at`` of its own stacking summary, or the file's modification
      time only when the stack has no stacking summary.
    - The summary's ``upstream_entity_id`` must be `None` (the run recorded
      no stack, as when a job is not registered) or name the stack. That id
      comes from the stack's path, so it changes only when the path changes.
      A restack at the same path is caught by the time check.
    - When the caller names an image that is no stack of the target, the
      result is never current. A run records the stack it solved, not the
      file it was given, so nothing saved says which file the result came
      from. Rerunning is the safe answer.

    Parameters
    ----------
    target : `Target`
        The target to check.
    stage : `str`
        The stage, ``"astrometry"`` or ``"spectroscopy"``.
    stack_path : `str`, optional
        The stack to check. Left out, the target's newest stack of the
        stage's kind.

    Returns
    -------
    is_current : `bool`
        `True` when the stage's result on the stack can be used as it is.
        `False` when it is missing or out of date, or when there is no stack.
    """
    return stage_staleness_reason(target, stage, stack_path) is None


def stage_staleness_reason(target: Target, stage: str, stack_path: str | None = None) -> str | None:
    """Say why a stack's saved stage result cannot be used, or `None`.

    Applies the rule in `stage_result_is_current`, which gives the details.

    Parameters
    ----------
    target : `Target`
        The target to check.
    stage : `str`
        The stage, ``"astrometry"`` or ``"spectroscopy"``.
    stack_path : `str`, optional
        The stack to check. Left out, the target's newest stack of the
        stage's kind.

    Returns
    -------
    reason : `str` or `None`
        A short phrase such as "its result is missing", or `None` when the
        saved result is current.

    Raises
    ------
    InvalidArgumentError
        If the stage is neither ``"astrometry"`` nor ``"spectroscopy"``, the
        two stages whose results other stages read.
    """
    if stage == "spectroscopy":
        return _spectroscopy_staleness_reason(target, stack_path)
    if stage != "astrometry":
        raise InvalidArgumentError(f"No staleness rule exists for the {stage!r} stage.")
    entry, problem = _stack_to_check(target, stack_path, spectral=False)
    if entry is None:
        return problem
    summary = entry.quality.astrometry
    if summary is None:
        return "its result is missing"
    if not os.path.exists(entry.stacked_image):
        return "the target has no imaging stack to compare it with"
    if _as_utc(summary.created_at) < _stack_time(entry):
        return "its result is older than the stack"
    upstream_entity_id = summary.upstream_entity_id
    if upstream_entity_id is not None and upstream_entity_id != stacked_image_entity_id(
        target.id, entry.stacked_image
    ):
        return "its result was made for a different stack"
    return None


def _target_has_saved_stars(target: Target, catalog_access: Any = None) -> bool:
    """Say whether the star catalog holds at least one star of the target.

    A run's detections and star names are saved in the catalog. A library
    change can drop them while the stack's labels file stays current, so the
    labels alone do not show that the stars are still there.

    Parameters
    ----------
    target : `Target`
        The target.
    catalog_access : `AbstractCatalogAccess`, optional
        The star catalog. Left out, the library's own.

    Returns
    -------
    has_stars : `bool`
        `True` when the catalog lists a star of the target.
    """
    if catalog_access is None:
        from astrometricslib._internal.drivers.catalog_access import CatalogAccess

        catalog_access = CatalogAccess()
    return bool(catalog_access.list_star_summaries(target_id=target.id, limit=1))


def astrometry_unchanged_reason(
    target: Target, path: str | None = None, catalog_access: Any = None
) -> str | None:
    """Say why an astrometry run on a stack would repeat itself, or `None`.

    A run would repeat itself when the stack's labels file is current (its
    stamp matches the stack, SIMBAD answered and no Gaia tile was missing,
    and the astrometry pipeline version and the identification file version
    are the current ones). For a stack of the target, the stack must also
    hold its astrometry summary, since a run on it is what makes one. The
    target must also have stars saved in the star catalog; with none (for
    example after a library change dropped them) the run goes on.

    Parameters
    ----------
    target : `Target`
        The target.
    path : `str`, optional
        The stack the run is for. Left out, the target's newest imaging stack.
    catalog_access : `AbstractCatalogAccess`, optional
        The star catalog to look for the target's stars in. Left out, the
        library's own.

    Returns
    -------
    reason : `str` or `None`
        A sentence for the skip entry, or `None` when the run should go on.
    """
    from astrometricslib.pipelines.astrometry.processing.stack_identification import labels_are_current

    stack_path = path or imaging_stack_path(target)
    if not stack_path or not os.path.exists(stack_path) or not labels_are_current(stack_path):
        return None
    entry = stack_entry_for_path(target, stack_path)
    if entry is not None and entry.quality.astrometry is None:
        return None
    if not _target_has_saved_stars(target, catalog_access):
        return None
    return (
        "nothing changed since the last run (the stack's star names are current); use force=True to run again"
    )


def _spectroscopy_staleness_reason(target: Target, stack_path: str | None) -> str | None:
    """Say why a stack's saved spectroscopy result cannot be used, or `None`.

    The result is current when the spectral stack has a spectroscopy summary
    made from the stack, and the summary is no older than that stack (its
    stacking summary's time, or the file's modification time only when it has
    none). A summary built from raw frames (an older run that followed the
    frames only) is not a stack result, so it is out of date. So is a summary
    older than the detections its stars were placed with (see
    `_detections_time`): a new astrometry run changes the star positions. An
    image that is no spectral stack of the target is never current.

    Parameters
    ----------
    target : `Target`
        The target to check.
    stack_path : `str` or `None`
        The spectral stack to check. Left out, the newest one.

    Returns
    -------
    reason : `str` or `None`
        A short phrase, or `None` when the saved result is current.
    """
    entry, problem = _stack_to_check(target, stack_path, spectral=True)
    if entry is None:
        return problem
    summary = entry.quality.spectroscopy
    if summary is None:
        return "its result is missing"
    if summary.upstream_quality_summary_reference == "raw_frames":
        return "its result came from raw frames, not from the spectral stack"
    if not os.path.exists(entry.stacked_image):
        return "the target has no spectral stack to compare it with"
    if _as_utc(summary.created_at) < _stack_time(entry):
        return "its result is older than the spectral stack"
    if _as_utc(summary.created_at) < _detections_time(target, entry):
        return "its result is older than the stack's detected stars it was read with"
    return None


def _detections_time(target: Target, entry: Any) -> datetime:
    """Give the time of the detections a spectral stack is read with.

    The stack that gives the plate solution gives the detections
    (`resolve_spectral_stack_solution`): an imaging stack of the same camera
    and optic, else the spectral stack itself. Astrometry writes the stack's
    detections together with its astrometry summary, so the time is the
    summary's creation time.

    Parameters
    ----------
    target : `Target`
        The target.
    entry : `StackConfigurationResult`
        The spectral stack, whose file exists.

    Returns
    -------
    made_at : `datetime`
        When the astrometry summary of the stack that gives the solution was
        made, or the earliest possible time when the stack has no solution or
        no astrometry summary, so that nothing newer is found.
    """
    earliest = datetime.min.replace(tzinfo=UTC)
    solution = resolve_spectral_stack_solution(target, str(entry.stacked_image))
    if solution is None:
        return earliest
    solving_entry = stack_entry_for_path(target, solution.stack_path)
    summary = None if solving_entry is None else solving_entry.quality.astrometry
    if summary is None:
        return earliest
    return _as_utc(summary.created_at)


def _prerequisite_blocker(target: Target, stage: str, options: dict[str, Any]) -> str | None:
    """Say why a prerequisite stage cannot run, or `None` when it can.

    Spectroscopy, the only stage ever added as a prerequisite, runs on the
    image the caller names (``path`` in its options) or on the spectral
    stack.

    Parameters
    ----------
    target : `Target`
        The target the stage would run on.
    stage : `str`
        The prerequisite stage.
    options : `dict`
        The stage's options.

    Returns
    -------
    reason : `str` or `None`
        Why the stage cannot run, or `None`.
    """
    if stage != "spectroscopy":
        return None
    if options.get("path") or newest_stack_path(target, spectral=True):
        return None
    return "the target has no spectral stack to extract from and no image was given"


def _file_is_plate_solved(path: str) -> bool:
    """Say whether an image's header holds a plate solution.

    Parameters
    ----------
    path : `str`
        The image.

    Returns
    -------
    solved : `bool`
        `True` when the header carries a solution written by a plate solve
        (see `header_is_plate_solved`). `False` when it has none or cannot be
        read.
    """
    from astrometricslib._internal.drivers.fits_access import header_is_plate_solved, read_header

    try:
        return header_is_plate_solved(read_header(path))
    except (OSError, *DATA_ERRORS):
        return False


_RUN_ASTROMETRY_ON_A_STACK = "run processing.astrometry.run(target, stack) on a stack first"
"""The end of the sentence of a photometry run that has no stack to read."""


def _imaging_stack_solution_problem(target: Target, stack_path: str | None = None) -> str | None:
    """Say why an imaging stack's astrometry result cannot be read, or `None`.

    Parameters
    ----------
    target : `Target`
        The target.
    stack_path : `str`, optional
        The stack whose result photometry or spectroscopy reads. Left out,
        the newest imaging stack.

    Returns
    -------
    problem : `str` or `None`
        A short phrase, such as "its result is older than the stack" or "the
        stack could not be plate solved", or `None` when the result is
        current and holds a plate solution.
    """
    staleness = stage_staleness_reason(target, "astrometry", stack_path)
    if staleness is not None:
        return staleness
    entry = (
        stack_entry_for_path(target, stack_path) if stack_path else newest_stack_of(target, spectral=False)
    )
    metrics = getattr(entry.quality.astrometry, "astrometry_metrics", None)
    if metrics is None or not getattr(metrics, "plate_solve_succeeded", False):
        return "the stack could not be plate solved"
    # Photometry and spectroscopy place their stars from the stack's
    # detections, which astrometry writes once per stack.
    detections = entry.detections
    if detections is None or len(detections) == 0:
        return "the stack's detected stars are missing"
    return None


def _spectroscopy_image_path(target: Target, options: dict[str, Any]) -> str | None:
    """Give the image the spectroscopy stage would read.

    It is chosen as `analyze_target` chooses it: the image named in the
    options, else the newest spectral stack, else the target's first frame.

    Parameters
    ----------
    target : `Target`
        The target.
    options : `dict`
        The spectroscopy stage's options.

    Returns
    -------
    path : `str` or `None`
        The image, or `None` when there is none.
    """
    path = options.get("path") or newest_stack_path(target, spectral=True)
    if path:
        return str(path)
    return target.frames[0].path if target.frames else None


def missing_astrometry_reason(
    target: Target, stage: str, stage_options: dict[str, dict[str, Any]]
) -> str | None:
    """Say why a stage cannot read the plate solution it needs, or `None`.

    Astrometry is the core layer. Photometry and spectroscopy only read its
    plate solution, and never run astrometry themselves.

    - Photometry reads the detections and the registration of the
      imaging stack it names in ``stage_options["astrometry"]["path"]`` (the
      newest imaging stack when none is named). That stack's own astrometry
      result must be current (see `stage_staleness_reason`), say the stack was
      solved and have saved detections. Photometry has no way to
      work from a lone solved image: with no stack, or an image that is no
      stack of the target, the stage is skipped.
    - Spectroscopy reads the solution of the solved imaging stack of the
      same camera and optic, else the spectral stack's own solution (see
      `resolve_spectral_stack_solution`), and the detections of that same
      stack. The check is as strict as photometry's: that stack's own
      astrometry result must be current, say the stack was solved and have
      saved detections. A stack plate-solved without an astrometry
      run is skipped. The spectral image must itself be a stack of the
      target, because each spectrum is saved with its stack: any other
      image is skipped before any work.

    Parameters
    ----------
    target : `Target`
        The target.
    stage : `str`
        The stage, from `STAGES_THAT_READ_ASTROMETRY`.
    stage_options : `dict` [`str`, `dict`]
        Each stage's options, by stage name.

    Returns
    -------
    reason : `str` or `None`
        The skip sentence, or `None` when the solution can be read. For
        photometry it is ``needs astrometry on the current stack: <why>; run
        processing.astrometry.run(target, stack) first`` when the stack's
        astrometry is missing or old, and ``needs a stack with current
        astrometry: <why>; run processing.astrometry.run(target, stack) on a
        stack first`` when there is no stack to read. For spectroscopy it is
        ``needs astrometry: <why>; run processing.astrometry.run(target,
        stack) first`` when there is no solution, and ``needs astrometry on
        the current stack: <why>; run processing.astrometry.run(target,
        stack) first`` when the stack the solution is read from has no
        current astrometry result or detections. When the solution must
        come from a named image the sentence names it in the call. For a
        spectral image that is no stack of the target it is ``needs a stack
        of the target: ...``, which says to stack the frames first.

    Raises
    ------
    InvalidArgumentError
        If the stage does not read astrometry's result.
    """
    if stage == "photometry":
        named_path = (stage_options.get("astrometry") or {}).get("path")
        entry = (
            stack_entry_for_path(target, named_path)
            if named_path
            else newest_stack_of(target, spectral=False)
        )
        if entry is None or not entry.stacked_image:
            problem = (
                f"{named_path} is not a stack of the target"
                if named_path
                else "the target has no imaging stack"
            )
            return f"needs a stack with current astrometry: {problem}; {_RUN_ASTROMETRY_ON_A_STACK}"
        problem = _imaging_stack_solution_problem(target, str(entry.stacked_image))
        if problem is None:
            return None
        return (
            f"needs astrometry on the current stack: {problem}; "
            "run processing.astrometry.run(target, stack) first"
        )
    if stage == "spectroscopy":
        image_path = _spectroscopy_image_path(target, dict(stage_options.get("spectroscopy") or {}))
        if image_path and stack_entry_for_path(target, image_path) is None:
            # Each spectrum is saved with the stack it came from, so an image
            # that is no stack of the target is refused before any work.
            return (
                "needs a stack of the target: the spectrum image must be a stack of the target, "
                f"and {image_path!r} is not one; stack the target's spectroscopy frames with "
                "processing.stacking.run(target, frames) first, then run spectroscopy on that stack"
            )
        solution = resolve_spectral_stack_solution(target, image_path) if image_path else None
        if solution is not None:
            # One stack gives the solution, the up-to-date check and the
            # detections the stage reads (`SpectroscopyPipelineAdapter`).
            identification_problem = _imaging_stack_solution_problem(target, solution.stack_path)
            if identification_problem is None:
                return None
            named_stack = "stack" if solution.borrowed else repr(solution.stack_path)
            return (
                f"needs astrometry on the current stack: {identification_problem}; "
                f"run processing.astrometry.run(target, {named_stack}) first"
            )
        problem = (
            "no imaging stack of the same camera and optic has a plate solution, "
            "and the spectral image has none of its own"
        )
        if imaging_stack_path(target) is not None or not image_path:
            return f"needs astrometry: {problem}; run processing.astrometry.run(target, stack) first"
        return f"needs astrometry: {problem}; run processing.astrometry.run(target, {image_path!r}) first"
    raise InvalidArgumentError(f"The {stage!r} stage does not read astrometry's result.")


def report_needs_astrometry(target: Target, stage: str, reason: str, measured_at: datetime | None) -> None:
    """Record that a stage was skipped because it needs astrometry.

    The skip gives one INFO log line and one job warning: a notice row
    (``<stage>.notice_needs_astrometry``) carrying the job id, so
    `Jobs.query(detail="warnings")` lists it. Storing never fails the run.

    Parameters
    ----------
    target : `Target`
        The target.
    stage : `str`
        The skipped stage, from `STAGES_THAT_READ_ASTROMETRY`.
    reason : `str`
        The skip sentence from `missing_astrometry_reason`.
    measured_at : `datetime` or `None`
        The time stamped on the row. `None` (for tests only) stores no row.
    """
    logger.info("[%s] Skipping %s: %s", target.id, stage, reason)
    if measured_at is None:
        return
    job_id = current_job_id()
    context = PipelineRunContext(
        target_id=target.id,
        pipeline_name=stage,
        pipeline_version=_PIPELINE_VERSIONS[stage],
        run_id=make_run_id(job_id),
        job_id=job_id,
        measured_at=measured_at,
    )
    build_and_record_measurements(
        lambda: [needs_astrometry_measurement(reason, context, context.run_subject())],
        f"needs-astrometry notice for {stage} on {target.id}",
    )


def _has_spectral_input(
    target: Target, options: dict[str, Any], frame_selection: ProcessingFrameSelection | None
) -> bool:
    """Say whether the spectroscopy stage has anything to work on.

    Parameters
    ----------
    target : `Target`
        The target.
    options : `dict`
        The spectroscopy stage's options.
    frame_selection : `ProcessingFrameSelection` or `None`
        The chosen frames, or `None` to use every frame of the target.

    Returns
    -------
    has_input : `bool`
        `True` when a path was named, the target has a spectral stack, or the
        frames hold a spectral frame.
    """
    spectral_candidates = (
        frame_selection.spectral_frames if frame_selection is not None else target.frames or []
    )
    return (
        bool(options.get("path"))
        or bool(newest_stack_path(target, spectral=True))
        or any(frame_is_spectral(frame) for frame in spectral_candidates)
    )


def _stages_to_add(
    target: Target,
    requested: tuple[str, ...],
    skipped_for_no_input: set[str],
    stage_options: dict[str, dict[str, Any]],
) -> tuple[str, ...]:
    """List the prerequisite stages to add to a run.

    Parameters
    ----------
    target : `Target`
        The target.
    requested : `tuple` [`str`, ...]
        The stages the caller asked for.
    skipped_for_no_input : `set` [`str`]
        Requested stages that will be skipped for lack of input. They need
        no prerequisites.
    stage_options : `dict` [`str`, `dict`]
        Each stage's options. An astrometry ``path`` is the image to solve.

    Returns
    -------
    added : `tuple` [`str`, ...]
        The prerequisites that are not requested and whose result is
        missing or out of date, in `ANALYSIS_STAGES` order.
    """
    wanted: set[str] = set()
    pending = [stage for stage in requested if stage not in skipped_for_no_input]
    while pending:
        stage = pending.pop()
        for prerequisite in STAGE_PREREQUISITES[stage]:
            image_path = (stage_options.get(prerequisite) or {}).get("path")
            if prerequisite in requested or prerequisite in wanted:
                continue
            reason = stage_staleness_reason(target, prerequisite, image_path)
            if reason is not None:
                logger.info(
                    "[%s] Running %s first: %s needs it and %s", target.id, prerequisite, stage, reason
                )
                wanted.add(prerequisite)
                # The added stage has prerequisites of its own.
                pending.append(prerequisite)
    return tuple(stage for stage in ANALYSIS_STAGES if stage in wanted)


_STACK_OPTION_STAGES = {
    "astrometry": "astrometry",
    "photometry": "astrometry",
    "spectroscopy": "spectroscopy",
    "asteroids": "asteroids",
}
"""The stages that work on one stack, and the options entry that names it."""


def _named_stack_path(stage: str, stage_options: dict[str, dict[str, Any]]) -> str | None:
    """Give the stack a stage's options name, if they name one.

    Parameters
    ----------
    stage : `str`
        A stage from `_STACK_OPTION_STAGES`.
    stage_options : `dict` [`str`, `dict`]
        Each stage's options.

    Returns
    -------
    path : `str` or `None`
        The ``path`` in the stage's stack options, or `None`.
    """
    return (stage_options.get(_STACK_OPTION_STAGES[stage]) or {}).get("path") or None


def _photometry_is_out_of_date(stack: Any) -> bool:
    """Say whether a stack's photometry summary is missing or out of date.

    The summary is the stack's own ``quality.photometry``. It is out of date
    when it is older than the stack or the stack's astrometry.

    Parameters
    ----------
    stack : `StackConfigurationResult`
        The image stack.

    Returns
    -------
    out_of_date : `bool`
        `True` when photometry should be run on the stack.
    """
    summary = stack.quality.photometry
    if summary is None:
        return True
    made_at = _as_utc(summary.created_at)
    if made_at < _stack_time(stack):
        return True
    astrometry = stack.quality.astrometry
    return astrometry is not None and made_at < _as_utc(astrometry.created_at)


def _stack_is_due(target: Target, stage: str, stack: Any, stage_options: dict[str, dict[str, Any]]) -> bool:
    """Say whether a stack needs the astrometry or spectroscopy stage run.

    Parameters
    ----------
    target : `Target`
        The target.
    stage : `str`
        ``"astrometry"`` or ``"spectroscopy"``.
    stack : `StackConfigurationResult`
        The stack.
    stage_options : `dict` [`str`, `dict`]
        Each stage's options. Astrometry with ``skip_if_unchanged`` turned off
        is forced: it runs on every stack.

    Returns
    -------
    due : `bool`
        `True` when the stack's own result is missing or out of date. For
        astrometry, also when a run would not repeat itself (see
        `astrometry_unchanged_reason`).
    """
    if stage == "astrometry":
        options = stage_options.get("astrometry") or {}
        if "skip_if_unchanged" in options and not options["skip_if_unchanged"]:
            return True
        if astrometry_unchanged_reason(target, stack.stacked_image) is None:
            return True
    return stage_staleness_reason(target, stage, stack.stacked_image) is not None


def _per_stack_runs(
    target: Target, requested: tuple[str, ...], stage_options: dict[str, dict[str, Any]]
) -> list[tuple[str, dict[str, dict[str, Any]], str | None]] | None:
    """Plan one run per stack for the stages that name none.

    Parameters
    ----------
    target : `Target`
        The target.
    requested : `tuple` [`str`, ...]
        The stages asked for, in running order.
    stage_options : `dict` [`str`, `dict`]
        Each stage's options.

    Returns
    -------
    runs : `list` [`tuple`] or `None`
        `None` when every stage names its stack or needs none (the stages run
        once as given). Otherwise one ``(stage, options, skip_reason)`` per
        run, in running order: the options name the stack, and a stage whose
        stacks are all current has one entry with its skip reason.
    """
    runs: list[tuple[str, dict[str, dict[str, Any]], str | None]] = []
    expanded = False
    for stage in requested:
        if stage not in _STACK_OPTION_STAGES or _named_stack_path(stage, stage_options):
            runs.append((stage, stage_options, None))
            continue
        expanded = True
        key = _STACK_OPTION_STAGES[stage]
        if stage in ("astrometry", "spectroscopy"):
            spectral = stage == "spectroscopy"
            stacks = [
                stack
                for stack in (spectral_stacks_of(target) if spectral else imaging_stacks_of(target))
                if stack.stacked_image and os.path.exists(stack.stacked_image)
            ]
            if stacks:
                due = [stack for stack in stacks if _stack_is_due(target, stage, stack, stage_options)]
                kind = "spectral" if spectral else "image"
                paths: list[str | None] = [stack.stacked_image for stack in due]
                if not due:
                    runs.append((stage, stage_options, f"every {kind} stack's {stage} result is current"))
                    continue
            else:
                paths = [None]
        else:
            newest = newest_stack_of(target, spectral=False)
            if newest is None or not os.path.exists(newest.stacked_image):
                paths = [None]
            elif stage == "photometry" and not _photometry_is_out_of_date(newest):
                runs.append((stage, stage_options, "the photometry result covers the newest image stack"))
                continue
            else:
                paths = [newest.stacked_image]
        for path in paths:
            options = dict(stage_options)
            if path is not None:
                options[key] = {**(stage_options.get(key) or {}), "path": path}
            runs.append((stage, options, None))
    return runs if expanded else None


def run_target_stages(
    target: Target,
    stages: tuple[str, ...],
    stage_options: dict[str, dict[str, Any]],
    catalog_access: Any,
    drivers: Drivers | None = None,
    frame_selection: ProcessingFrameSelection | None = None,
    measured_at: datetime | None = None,
    run_prerequisites: bool = True,
    on_stages_planned: Callable[[tuple[str, ...], tuple[str, ...]], None] | None = None,
) -> ProcessTargetResult:
    """Run the chosen analysis stages for one target, always in the same order.

    The order is astrometry, photometry, spectroscopy, asteroids, whatever
    order ``stages`` lists them in. Spectroscopy is skipped, with a
    ``{"status": "skipped", ...}`` entry, when the target has no spectral
    data.

    A stage names its stack in its options (``path``; photometry reads it
    from the ``astrometry`` options). A stage that names none is run on each
    stack of its kind whose result is out of date, one stack after another:
    astrometry on the image stacks, spectroscopy on the spectral stacks
    (`stack_is_spectrum`). Photometry runs once on the newest image stack
    when that stack's photometry summary is missing or out of date (see
    `_photometry_is_out_of_date`), and the
    asteroid search runs once on the newest image stack. A target with no
    stack of the kind has the stage run unnamed, as before. When every stack
    is current the stage is skipped with the reason. For a stage run on
    several stacks, ``results`` holds the last stack's result.

    Astrometry is the core layer. Photometry and spectroscopy read its plate
    solution and never run astrometry (`STAGES_THAT_READ_ASTROMETRY`). When
    the solution they need is missing or out of date, the stage is skipped,
    with the reason ``needs astrometry: <why>; run
    processing.astrometry.run(target, stack) first`` (see
    `missing_astrometry_reason`), one job warning and one INFO log line (see
    `report_needs_astrometry`). Asked for together, astrometry runs first,
    since the order is fixed, and the later stages read its new result.

    With ``run_prerequisites``, a stage's prerequisites (see
    `STAGE_PREREQUISITES`) are added before it when their result is missing
    or out of date (see `stage_staleness_reason`). An added stage that cannot
    run, is skipped for want of astrometry, or fails, blocks the stage that
    needs it: that stage is skipped with the reason ``needs <stage>: <why>``,
    and is not run on a guess. No stage has a prerequisite at present.

    Parameters
    ----------
    target : `Target`
        The target to process. Each stage records its results on it.
    stages : `tuple` [`str`, ...]
        The stages to run, from `ANALYSIS_STAGES`.
    stage_options : `dict` [`str`, `dict`]
        Each stage's own options (see `STAGE_OPTIONS`), keyed by stage.
    catalog_access : `AbstractCatalogAccess`
        The star catalog the stages read and write.
    drivers : `Drivers`, optional
        The plate solver and SIMBAD driver for the stages that identify
        stars (astrometry and spectroscopy). Any left out is the built-in
        one.
    frame_selection : `ProcessingFrameSelection`, optional
        The camera's and optic's frames to work on (see
        `resolve_processing_frames`). Photometry measures these frames,
        unless its options name ``frames``. Spectroscopy runs only when
        the selection holds spectral frames or the target already has a
        spectral stack. Without it, every frame of the target is used.
    measured_at : `datetime`, optional
        The time stamped on the quality measurements each stage stores,
        with a time zone. The caller supplies it because pipeline code does
        not read the clock. `None` (for tests only) stores no measurements.
    run_prerequisites : `bool`, optional
        Whether to add the prerequisite stages that are missing or out of
        date. Pass `False` only when a stage is meant to run alone. It never
        adds astrometry.
    on_stages_planned : `Callable`, optional
        Called once before the first stage runs, as ``(requested, added)``:
        the stages asked for and the prerequisites that will be added, both
        in running order. A caller uses it to show the plan while the run is
        under way.

    Returns
    -------
    result : `ProcessTargetResult`
        One result per stage that ran, keyed by stage name, the prerequisites
        added (``prerequisites_run``), the stages skipped because astrometry's
        solution was missing or a prerequisite could not run
        (``stages_skipped``), and the target's quality summaries afterwards.

    """
    requested = tuple(stage for stage in ANALYSIS_STAGES if stage in stages)
    runs = _per_stack_runs(target, requested, stage_options)
    if runs is None:
        return _run_stages(
            target,
            stages,
            stage_options,
            catalog_access,
            drivers,
            frame_selection,
            measured_at,
            run_prerequisites,
            on_stages_planned,
        )
    if on_stages_planned is not None:
        added = _stages_to_add(target, requested, set(), stage_options) if run_prerequisites else ()
        on_stages_planned(requested, added)
    merged = ProcessTargetResult(target_id=target.id)
    for stage, options, reason in runs:
        if reason is not None:
            merged.results[stage] = {"status": "skipped", "reason": reason}
            merged.stages_skipped[stage] = reason
            logger.info("[%s] Skipping %s: %s", target.id, stage, reason)
            continue
        raise_if_abandoned()
        one = _run_stages(
            target,
            (stage,),
            options,
            catalog_access,
            drivers,
            frame_selection,
            measured_at,
            run_prerequisites,
            None,
        )
        merged.results.update(one.results)
        merged.stages_skipped.update(one.stages_skipped)
        merged.stages_run.extend(name for name in one.stages_run if name not in merged.stages_run)
        merged.prerequisites_run.extend(
            name for name in one.prerequisites_run if name not in merged.prerequisites_run
        )
        if one.quality is not None:
            merged.quality = one.quality
    return merged


def _run_stages(
    target: Target,
    stages: tuple[str, ...],
    stage_options: dict[str, dict[str, Any]],
    catalog_access: Any,
    drivers: Drivers | None,
    frame_selection: ProcessingFrameSelection | None,
    measured_at: datetime | None,
    run_prerequisites: bool,
    on_stages_planned: Callable[[tuple[str, ...], tuple[str, ...]], None] | None,
) -> ProcessTargetResult:
    """Run the chosen stages once, each on the stack its options name.

    This is the body of `run_target_stages` for stages whose stack is named
    (or that need none): the same arguments, the same result.

    Parameters
    ----------
    target : `Target`
        The target to process.
    stages : `tuple` [`str`, ...]
        The stages to run.
    stage_options : `dict` [`str`, `dict`]
        Each stage's options.
    catalog_access : `AbstractCatalogAccess`
        The star catalog the stages read and write.
    drivers : `Drivers` or `None`
        The plate solver and SIMBAD driver.
    frame_selection : `ProcessingFrameSelection` or `None`
        The frames to work on.
    measured_at : `datetime` or `None`
        The time stamped on the quality measurements.
    run_prerequisites : `bool`
        Whether to add the prerequisite stages.
    on_stages_planned : `Callable` or `None`
        Called once with the stages asked for and those added.

    Returns
    -------
    result : `ProcessTargetResult`
        The result for the stages, as `run_target_stages` gives it.

    Raises
    ------
    RunAbandonedError
        If the run was given up on while a prerequisite was running.
    """
    result = ProcessTargetResult(target_id=target.id)
    requested = tuple(stage for stage in ANALYSIS_STAGES if stage in stages)
    skipped_for_no_input: set[str] = set()
    if "spectroscopy" in requested and not _has_spectral_input(
        target, dict(stage_options.get("spectroscopy") or {}), frame_selection
    ):
        skipped_for_no_input.add("spectroscopy")
    added = (
        _stages_to_add(target, requested, skipped_for_no_input, stage_options) if run_prerequisites else ()
    )
    if on_stages_planned is not None:
        on_stages_planned(requested, added)
    # The reason each prerequisite that cannot run gives, by stage.
    blocked: dict[str, str] = {}
    # The stack photometry analyzes, which keeps its summary.
    photometry_stack_path: str | None = None
    for stage in ANALYSIS_STAGES:
        if stage not in requested and stage not in added:
            continue
        # A cancelled job stops before the next stage starts.
        raise_if_abandoned()
        prerequisite_failures = [
            f"needs {prerequisite}: {blocked[prerequisite]}"
            for prerequisite in STAGE_PREREQUISITES[stage]
            if prerequisite in blocked
        ]
        if prerequisite_failures and stage in added:
            # An added stage whose own prerequisite failed is blocked too.
            blocked[stage] = "; ".join(prerequisite_failures)
            continue
        if prerequisite_failures and stage in requested:
            reason = "; ".join(prerequisite_failures)
            result.results[stage] = {"status": "skipped", "reason": reason}
            result.stages_skipped[stage] = reason
            logger.info("[%s] Skipping %s: %s", target.id, stage, reason)
            continue
        options = dict(stage_options.get(stage) or {})
        skip_if_unchanged = bool(options.pop("skip_if_unchanged", False))
        if stage == "astrometry" and skip_if_unchanged:
            unchanged = astrometry_unchanged_reason(target, options.get("path"), catalog_access)
            if unchanged is not None:
                result.results[stage] = {"status": "skipped", "reason": unchanged}
                result.stages_skipped[stage] = unchanged
                logger.info("[%s] Skipping %s: %s", target.id, stage, unchanged)
                continue
        if "filter_name" in options:
            # The stage runner still names this argument ``filter_type``.
            options["filter_type"] = options.pop("filter_name")
        if drivers is not None and stage in ("astrometry", "photometry", "spectroscopy"):
            options["drivers"] = drivers
        if stage == "photometry" and frame_selection is not None:
            options.setdefault("frames", frame_selection.frames)
        if stage == "photometry":
            # The stack photometry reads. Its camera and optic give the
            # frames, and the summary is kept on it.
            analyzed = (frame_selection.stack_path if frame_selection is not None else None) or (
                (stage_options.get("astrometry") or {}).get("path")
            )
            if analyzed:
                options.setdefault("analyzed_stack", analyzed)
            photometry_stack_path = options.get("analyzed_stack")
        if stage == "spectroscopy" and stage in skipped_for_no_input:
            result.results[stage] = {"status": "skipped", "reason": "target has no spectral data"}
            result.stages_run.append(stage)
            continue
        if stage in added:
            blocker = _prerequisite_blocker(target, stage, options)
            if blocker is not None:
                blocked[stage] = blocker
                logger.info("[%s] Could not run %s first: %s", target.id, stage, blocker)
                continue
        # Photometry and spectroscopy only read astrometry's solution; they
        # never run astrometry. Without one the stage is skipped.
        missing_astrometry = (
            missing_astrometry_reason(target, stage, stage_options)
            if stage in STAGES_THAT_READ_ASTROMETRY
            else None
        )
        if missing_astrometry is not None:
            report_needs_astrometry(target, stage, missing_astrometry, measured_at)
            if stage in added:
                blocked[stage] = missing_astrometry
            else:
                result.results[stage] = {"status": "skipped", "reason": missing_astrometry}
                result.stages_skipped[stage] = missing_astrometry
            continue
        if stage in added:
            try:
                stage_result = analyze_target(
                    target,
                    pipeline_type=_PIPELINE_TYPES[stage],
                    catalog_access=catalog_access,
                    measured_at=measured_at,
                    **options,
                )
            except RunAbandonedError:
                raise
            except (AstrometricsError, OSError, *DATA_ERRORS) as error:
                logger.warning(
                    "[%s] The %s stage added as a prerequisite failed: %s", target.id, stage, error
                )
                blocked[stage] = f"it failed ({error})"
                continue
            result.results[stage] = stage_result
            result.stages_run.append(stage)
            result.prerequisites_run.append(stage)
            continue
        result.results[stage] = analyze_target(
            target,
            pipeline_type=_PIPELINE_TYPES[stage],
            catalog_access=catalog_access,
            measured_at=measured_at,
            **options,
        )
        result.stages_run.append(stage)
    if "photometry" in result.stages_run:
        stack = photometry_stack_of(target, photometry_stack_path)
        result.quality = stack.quality.model_copy() if stack is not None else None
    return result


# -- Running every stage for one target, start to finish ---------------


def run_full_pipeline(
    target: Target,
    catalog_access: Any,
    config: Any,
    max_workers: int | None = None,
    *,
    camera_name: str,
    focal_length_mm: float | None = None,
    measured_at: datetime | None = None,
    quality_recording: FrameQualityRecording | None = None,
) -> dict[str, str]:
    """Run the complete start-to-finish processing pipeline for a target.

    This runs stacking, position solving (astrometry), brightness
    tracking (photometry), and light spectrum (spectroscopy) in order,
    then saves the target's data to the database.

    Parameters
    ----------
    target : Target
        The target we want to process.
    catalog_access : Any
        The connection to the stored catalog. Each stage reads from it, and
        the target is saved to it after each stage.
    config : `AppConfiguration`
        The settings, for how many analysis jobs may run at once.
    max_workers : int, optional
        How many parallel processes to use during the brightness tracking step.
    camera_name : str
        The name of the camera to process images for. Any images taken
        by a different camera will be ignored.
    measured_at : `datetime`, optional
        When the run started, with a time zone, for the quality rows the
        stacking stage stores. The caller supplies it because pipeline code
        does not read the clock. `None` (for tests only) stores no rows.
    quality_recording : `FrameQualityRecording`, optional
        The configuration and shared calibration library for those rows. The
        caller builds it once for the target. `None` stores no rows.

    Returns
    -------
    stack_outputs : dict
        A dictionary mapping the stack type ("standard" or "spectral")
        to the final saved image file path.
    """
    logger.info("==========================================")
    logger.info("STARTING BATCH PROCESSING FOR TARGET: %s", target.id)
    logger.info("==========================================")

    camera_frames = select_frames_for_processing(target, camera_name, focal_length_mm)
    if camera_frames is None:
        return {}

    standard_frames, spectral_frames = split_standard_and_spectral_frames(target, camera_frames)
    stack_outputs = _stack_camera_frames(
        target, camera_name, standard_frames, spectral_frames, measured_at, quality_recording
    )
    # The stacking stage moves frames with clouds or trailed stars out of the
    # target (see `stacking/pre_processing/frame_set_aside.py`) and no longer
    # lists them in `target.frames`. The frame lists above were made before
    # that, so drop the moved frames here: the later stages would otherwise
    # try to open files that are no longer where the list says.
    still_listed = {frame.path for frame in target.frames}
    camera_frames = [frame for frame in camera_frames if frame.path in still_listed]
    spectral_frames = [frame for frame in spectral_frames if frame.path in still_listed]
    _save_target(target, catalog_access)
    max_concurrent_jobs = config.get_max_concurrent_jobs()

    # 2. Astrometry Analysis and 3. Photometry Analysis both work from the
    # standard stack -- skip them (rather than fail the whole target) when
    # it didn't stack, so a spectral-only success is still saved below.
    if "standard" in stack_outputs:
        _run_astrometry_stage(target, catalog_access, stack_outputs["standard"], measured_at)
        _save_target(target, catalog_access)
        _run_photometry_stage(
            target,
            catalog_access,
            config,
            camera_frames,
            max_workers,
            max_concurrent_jobs,
            stack_outputs["standard"],
            measured_at,
        )
        _save_target(target, catalog_access)
    elif standard_frames:
        logger.warning("[%s] Standard stacking failed; skipping astrometry and photometry.", target.id)

    # 4. Spectroscopy Analysis (only when this target actually has a
    # SPEC stack)
    if "spectral" in stack_outputs:
        _run_spectroscopy_stage(
            target,
            catalog_access,
            config,
            spectral_frames,
            max_concurrent_jobs,
            stack_outputs["spectral"],
            measured_at,
        )
        _save_target(target, catalog_access)
    elif spectral_frames:
        logger.warning("[%s] Spectral stacking failed; skipping spectroscopy.", target.id)

    logger.info("[%s] Processing completed and metadata saved successfully.", target.id)

    return stack_outputs


def _save_target(target: Target, catalog_access: Any) -> None:
    """Persist a target's current in-memory state as its own database row.

    Called after each pipeline stage in `run_full_pipeline`, rather than
    once at the very end, so a later stage raising (a bad frame, a
    timed-out solve, an OOM kill) does not discard an earlier stage's
    already-computed results along with it. A save failure is logged
    rather than raised, so it cannot itself turn a successful stage into
    a failed target -- matching how
    `backend/services/analysis/analysis_orchestrator.py` already treats
    save failures for UI-triggered single-stage runs.
    """
    try:
        # Target-scoped write (safe under concurrent callers), unlike a
        # full-catalog resync.
        catalog_access.put(target, "target_record", {})
    except Exception:
        logger.exception("[%s] Failed to save target after pipeline stage", target.id)


def _stack_camera_frames(
    target: Target,
    camera_name: str,
    standard_frames: list[FrameRecord],
    spectral_frames: list[FrameRecord],
    measured_at: datetime | None = None,
    quality_recording: FrameQualityRecording | None = None,
) -> dict[str, str]:
    """Stack a target's standard and/or spectral frames.

    The two kinds are stacked independently, and one kind failing does
    not stop the other from being attempted: a "mixed" target with a
    full night of spectral frames alongside a couple of incidental
    standard-imaging frames should not lose the spectral analysis just
    because those two throwaway frames could not be stacked together.

    Returns
    -------
    stack_outputs : `dict`
        Maps the stack type ("standard" or "spectral") to the final
        saved image file path, for whichever kind(s) stacked
        successfully. A kind present in the input but absent from the
        result failed to stack; the reason is logged at the point of
        failure.
    """
    stack_outputs: dict[str, str] = {}

    # We do not lock the Siril process here because the Siril driver
    # already does it during the actual Siril launch. If we lock it here too,
    # two workers could grab the outer locks and then wait forever for each
    # other to release the inner locks, causing a deadlock.
    #
    # The driver is the right place for the lock because it protects
    # every Siril launch, not just the ones started by this batch script.
    if standard_frames and spectral_frames:
        logger.info(
            "[%s] Target contains mixed frames. Stacking standard and spectral frames separately.", target.id
        )

    for kind, kind_frames in (("standard", standard_frames), ("spectral", spectral_frames)):
        # Each filter gets its own stack. The filter with the most frames is
        # stacked last, so its stack is the one the later stages work on.
        groups = sorted(split_frames_by_filter(kind_frames).values(), key=len)
        for frames in groups:
            try:
                # Caught broadly and deliberately: this stack's failure,
                # whatever its cause, must not take down the other stacks.
                stacked_path = stack_frames_with_timeout(
                    target, frames, measured_at=measured_at, quality_recording=quality_recording
                )
            except Exception:
                logger.exception("[%s] %s stacking raised an error", target.id, kind.capitalize())
                continue
            if not stacked_path or not os.path.exists(stacked_path):
                logger.warning(
                    "[%s] %s stacking pipeline returned no valid output path.", target.id, kind.capitalize()
                )
                continue
            logger.info("[%s] %s stacking succeeded: %s", target.id, kind.capitalize(), stacked_path)
            stack_outputs[kind] = stacked_path

    if not standard_frames and not spectral_frames:
        logger.warning(
            "[%s] No valid frames matching camera '%s' found for stacking. Skipping stacking step.",
            target.id,
            camera_name,
        )

    return stack_outputs


def _run_astrometry_stage(
    target: Target, catalog_access: Any, stack_path: str, measured_at: datetime | None = None
) -> dict[str, Any]:
    """Run astrometry analysis on the stack this run made.

    Parameters
    ----------
    target : `Target`
        The target.
    catalog_access : `Any`
        The star catalog.
    stack_path : `str`
        The imaging stack the run just made.
    measured_at : `datetime`, optional
        The time stamped on the quality rows.

    Returns
    -------
    astrometry_results : `dict`
        The astrometry pipeline's result dict.

    Raises
    ------
    ProcessingError
        If astrometry analysis failed to produce a result.
    """
    logger.info("[%s] Running Astrometry Analysis...", target.id)
    astrometry_results = analyze_target(
        target,
        pipeline_type="astrometry",
        catalog_access=catalog_access,
        path=stack_path,
        measured_at=measured_at,
    )
    if astrometry_results is None:
        raise ProcessingError("Astrometry analysis failed.")
    logger.info(
        "[%s] Astrometry Analysis complete. Resolved WCS: %s",
        target.id,
        astrometry_results.get("wcs") is not None,
    )
    return astrometry_results


def _run_photometry_stage(
    target: Target,
    catalog_access: Any,
    config: Any,
    camera_frames: list[FrameRecord],
    max_workers: int | None,
    max_concurrent_jobs: int,
    stack_path: str,
    measured_at: datetime | None = None,
) -> dict[str, Any]:
    """Run photometry/variability analysis on the target's camera frames.

    The stage reads the plate solution of ``stack_path``, the imaging stack
    the run just made, and the summary lists it as the stack used.

    Photometry reads astrometry's plate solution of the stack and never runs
    astrometry. When the solution is missing or out of date (the astrometry
    stage just before could not solve the stack), the stage is skipped with
    the reason, one job warning and one INFO log line.

    Returns
    -------
    photometry_results : `dict`
        The photometry pipeline's result dict, or ``{"status": "skipped",
        "reason": ...}`` when astrometry's solution is missing.
    """
    missing_astrometry = missing_astrometry_reason(target, "photometry", {"astrometry": {"path": stack_path}})
    if missing_astrometry is not None:
        report_needs_astrometry(target, "photometry", missing_astrometry, measured_at)
        return {"status": "skipped", "reason": missing_astrometry}
    logger.info("[%s] Running Photometry/Variability Analysis...", target.id)
    with acquire_resource_slot(config, "job", max_concurrent_jobs, work_name=f"photometry {target.id}"):
        photometry_results = analyze_target(
            target,
            pipeline_type="photometry",
            frames=camera_frames,
            catalog_access=catalog_access,
            max_workers=max_workers,
            analyzed_stack=stack_path,
            measured_at=measured_at,
        )
    logger.info(
        "[%s] Photometry Analysis complete. Stars found: %s",
        target.id,
        photometry_results.get("starsFound", 0),
    )
    return photometry_results


def _run_spectroscopy_stage(
    target: Target,
    catalog_access: Any,
    config: Any,
    spectral_frames: list[FrameRecord],
    max_concurrent_jobs: int,
    stack_path: str,
    measured_at: datetime | None = None,
) -> None:
    """Run spectroscopy analysis on the spectral stack this run made.

    Spectroscopy reads astrometry's plate solution (the solved imaging
    stack's, else the spectral stack's own) and never runs astrometry.
    Without one the stage is skipped with the reason, one job warning and
    one INFO log line.

    Raises
    ------
    ProcessingError
        If spectroscopy analysis failed to produce a result.
    """
    if not spectral_frames:
        logger.info("[%s] No SPEC frames found for this target. Skipping spectroscopy analysis.", target.id)
        return
    missing_astrometry = missing_astrometry_reason(
        target, "spectroscopy", {"spectroscopy": {"path": stack_path}}
    )
    if missing_astrometry is not None:
        report_needs_astrometry(target, "spectroscopy", missing_astrometry, measured_at)
        return

    logger.info("[%s] Running Spectroscopy Analysis...", target.id)
    with acquire_resource_slot(config, "job", max_concurrent_jobs, work_name=f"spectroscopy {target.id}"):
        spectroscopy_results = analyze_target(
            target,
            pipeline_type="spectroscopy",
            limit=10,
            path=stack_path,
            catalog_access=catalog_access,
            measured_at=measured_at,
        )
    if spectroscopy_results is None:
        raise ProcessingError("Spectroscopy analysis failed.")
    logger.info("[%s] Spectroscopy Analysis complete.", target.id)
