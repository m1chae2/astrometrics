"""Background image stacking service: runs the full stacking stage as jobs."""

import logging
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable
from typing import Any

from astrometricslib import CaptureSetting
from astrometricslib.arguments import check_frames
from astrometricslib.exceptions import AstrometricsError, InvalidArgumentError, NotFoundError
from astrometricslib.jobs import RunAbandonedError, RunAbandonment, bind_abandonment, run_as_background_job
from backend.services.data.stack_kinds import newest_stack_path
from backend.services.error_logging import log_failure
from backend.services.infrastructure.base_service import BaseBackgroundService
from backend.services.processing.equipment_choice import frames_for_selection
from backend.services.processing.stack_review_service import abandon_preview_job, is_preview_job_running

logger = logging.getLogger(__name__)

# Define stable log directory relative to this file
LOG_DIR = None  # Will be initialized from config

# How long a request to start the calibration measuring job waits for it to
# finish, in seconds. A library that is already measured finishes at once, so
# the answer carries the counts. A first pass takes tens of minutes, so the
# request then returns the job's id and the work goes on in the background.
CALIBRATION_MEASUREMENT_GRACE_SECONDS = 3.0

# The kinds of calibration frame that are measured after they arrive. Flats
# are measured when the library rescans them, so they are not listed.
MEASURED_CALIBRATION_KINDS = ("dark", "bias")


# The running stacking jobs of this process, by job id, so a cancel can stop
# the job's slot wait and its next stage. A job is listed from the moment its
# task starts until the task ends.
_stack_abandonments: dict[str, RunAbandonment] = {}
_stack_abandonments_lock = threading.Lock()


def abandon_stacking_job(job_id: str) -> bool:
    """Give up on a running stacking job of this process.

    The job stops waiting for a heavy-work slot, starts no further stage and
    stops the programs it started.

    Parameters
    ----------
    job_id : `str`
        The stacking job to give up on.

    Returns
    -------
    abandoned : `bool`
        `True` if the job's task is running in this process.
    """
    with _stack_abandonments_lock:
        abandonment = _stack_abandonments.get(job_id)
    if abandonment is None:
        return False
    abandonment.abandon()
    return True


class ImageProcessingService(BaseBackgroundService):
    """Service for managing background image processing tasks."""

    def __init__(
        self,
        processing_api: Any = None,
        job_repository: Any = None,
        target_service: Any = None,
        calibration: Any = None,
        config_service: Any = None,
        notification_service: Any = None,
        job_service: Any = None,
        astrometrics_service: Any = None,
        socket_manager: Any = None,
        review_trigger: Callable[[list[str]], None] | None = None,
    ) -> None:
        """Initialize the image processing orchestration service.

        Parameters
        ----------
        processing_api : `Any`, optional
            The library's processing API (`astrometrics.processing`). It
            opens a stack in the Siril window.
        job_repository : `Any`, optional
            The database that keeps the job log lines.
        target_service : `Any`, optional
            Service for fetching target metadata and frame sets.
        calibration : `Any`, optional
            The library's calibration catalog.
        config_service : `Any`, optional
            Provides filesystem paths and application settings.
        notification_service : `Any`, optional
            Pushes toast notifications to the frontend.
        job_service : `Any`, optional
            Manages persistent state for long-running stacking jobs.
        astrometrics_service : `Any`, optional
            Maintains the global event bus.
        socket_manager : `Any`, optional
            Sends the ``calibration:measured`` event when the automatic
            measurement of new dark and bias frames ends. None sends nothing.
        review_trigger : `Callable` [[`list` [`str`]], `None`], optional
            Called with the target id when a stacking job ends, so the
            target's Image Processing reviews (frame states, star shapes) are
            read again in the background (`TargetReviewRewarmer.request`). It
            must not raise; a failure is logged at debug level here too.
        """
        super().__init__(job_service=job_service, astrometrics_service=astrometrics_service)
        self._socket_manager = socket_manager
        self._review_trigger = review_trigger
        self._calibration_measurement_lock = threading.Lock()
        self._calibration_measurement_running = False
        self._calibration_kinds_waiting: set[str] = set()
        self._processing_api = processing_api
        self._job_repository = job_repository

        self._target_service = target_service
        self._calibration = calibration
        self._config_service = config_service
        global LOG_DIR
        LOG_DIR = str(self._config_service.get_logs_path())
        self._notification_service = notification_service

    def start_calibration_measurement(
        self, kind: str | None = None, camera_id: str | None = None, force: bool = False
    ) -> dict[str, Any]:
        """Start the job that measures the dark and bias frames.

        Parameters
        ----------
        kind : `str`, optional
            ``"dark"`` or ``"bias"``. Leave it out for both.
        camera_id : `str`, optional
            Only this camera's frames.
        force : `bool`, optional
            Measure every frame again, even if its file has not changed.

        Returns
        -------
        outcome : `dict` [`str`, `Any`]
            ``{"jobId", "result"}`` when the job finished at once, else
            ``{"status": "running", "jobId", ...}``. The job goes on in the
            background and records its progress in the job list.
        """
        return run_as_background_job(
            lambda: self._calibration.frames.record(
                kind=kind,
                setting=None if camera_id is None else CaptureSetting(camera=camera_id),
                force=force,
            ),
            grace_period_seconds=CALIBRATION_MEASUREMENT_GRACE_SECONDS,
        )

    def measure_new_calibration_frames(self, kinds: Iterable[str]) -> bool:
        """Measure newly added dark and bias frames in the background.

        The library's rescan does not measure darks and biases, so without
        this a new set would stay "Not checked" in the Calibration Library.
        The ingest and the frame sync call this after they add frames. Only
        one measurement runs at a time. If one is already running, this
        remembers the kinds and the running job starts one more pass when it
        ends, so frames that arrived late are not missed. A pass reads only
        the new or changed files, so it is quick when nothing is new. The job
        records its own log lines in the job list. When it ends, the
        ``calibration:measured`` event tells the app to read the health
        again. A failure is logged and never reaches the caller.

        Parameters
        ----------
        kinds : `Iterable` [`str`]
            The kinds of frame that were added (``"dark"``, ``"bias"`` or
            ``"flat"``). Flats are ignored.

        Returns
        -------
        started : `bool`
            `True` when a job was started now, `False` when there was nothing
            to measure or a job was already running.
        """
        wanted = {kind for kind in kinds if kind in MEASURED_CALIBRATION_KINDS}
        if not wanted:
            return False
        with self._calibration_measurement_lock:
            if self._calibration_measurement_running:
                self._calibration_kinds_waiting |= wanted
                return False
            self._calibration_measurement_running = True
        self._start_calibration_pass(wanted)
        return True

    def _start_calibration_pass(self, kinds: set[str]) -> None:
        """Start one measuring job for `kinds`.

        Parameters
        ----------
        kinds : `set` [`str`]
            The kinds to measure, each ``"dark"`` or ``"bias"``.
        """

        def measure() -> Any:
            """Measure the kinds, then announce and run any waiting pass.

            Returns
            -------
            report : `Any`
                The measuring report.
            """
            try:
                only_kind = next(iter(kinds)) if len(kinds) == 1 else None
                return self._calibration.frames.record(kind=only_kind, force=False)
            finally:
                self._finish_calibration_pass()

        try:
            run_as_background_job(measure, grace_period_seconds=0.0)
        except Exception:  # the trigger must never fail an ingest or a sync: log it
            # A failed job already cleared the running flag in its `finally`.
            logger.exception("The measuring of the new calibration frames failed")

    def _finish_calibration_pass(self) -> None:
        """Announce the end of a pass, then run the pass that was waiting."""
        self._announce_calibration_measured()
        with self._calibration_measurement_lock:
            waiting = set(self._calibration_kinds_waiting)
            self._calibration_kinds_waiting.clear()
            if not waiting:
                self._calibration_measurement_running = False
                return
        self._start_calibration_pass(waiting)

    def _announce_calibration_measured(self) -> None:
        """Send the ``calibration:measured`` event."""
        if self._socket_manager is None:
            return
        try:
            self._socket_manager.broadcast_ui_event_sync("calibration:measured", {})
        except Exception:  # an announcement must never fail the job: log it
            logger.exception("Could not announce the calibration measurement")

    def get_processing_status(self, target_id: str) -> dict:
        """Verify if a target has any running stacking jobs.

        Returns
        -------
        status : `dict`
            Dict with a `"processing"` bool indicating whether any
            stacking job is currently active for the target.
        """
        if not self._job_service:
            return {"processing": False}
        active = self._job_service.get_jobs_for_target(target_id, job_type="stacking", status="started")
        if not active:
            active = self._job_service.get_jobs_for_target(target_id, job_type="stacking", status="running")
        return {"processing": len(active) > 0}

    def cancel_processing_jobs(self, target_id: str) -> dict:
        """Cancel active stacking jobs and picture remakes for a target.

        A job that runs in another process is left alone and reported, since
        this process cannot stop it.

        Returns
        -------
        result : `dict`
            Dict with a `"status"` key: `"cancelled"` if at least one job
            was cancelled, `"other_process"` if a job could not be stopped
            here, otherwise `"none"`. `"message"` gives the reason for
            anything but `"cancelled"`.
        """
        if not self._job_service:
            return {"status": "none", "message": "No jobs are tracked."}
        active = []
        for job_type in ("stacking", "preview"):
            for status in ("started", "running"):
                active.extend(
                    self._job_service.get_jobs_for_target(target_id, job_type=job_type, status=status)
                )

        cancelled = False
        reasons: list[str] = []
        for job in active:
            if job.job_type == "preview":
                # A picture remake of this process: the cancel is final in the
                # job list first, so the late end of the work cannot change it,
                # then the work gives up and puts the old pictures back.
                if is_preview_job_running(job.id):
                    self._job_service.update_job(
                        job.id, status="cancelled", progress=0, status_message="Cancelled by user"
                    )
                    abandon_preview_job(job.id)
                    logger.info("Cancelled the picture remake of %s.", target_id)
                    cancelled = True
                    continue
            outcome = self.cancel_processing(job.id)
            if outcome["cancelled"] or outcome["own_process"]:
                # A job of this process is marked cancelled even if its
                # thread cannot be interrupted, so the list stops showing it.
                # Giving up on the run stops its wait for a slot and its next
                # stage; the store keeps the cancelled status final.
                abandon_stacking_job(job.id)
                self._job_service.update_job(
                    job.id, status="cancelled", progress=0, status_message="Cancelled by user"
                )
                cancelled = True
            else:
                reasons.append(outcome["reason"])

        if cancelled:
            return {"status": "cancelled", "message": None}
        if reasons:
            return {"status": "other_process", "message": reasons[0]}
        return {
            "status": "none",
            "message": "There is no active stacking job or picture remake for this target.",
        }

    def open_siril(self, target_id: str) -> bool:
        """Open the Siril GUI for the specified target's stacked image.

        Returns
        -------
        launched : `bool`
            `True` if the Siril GUI was launched successfully,
            `False` otherwise.
        """
        if not self._processing_api or not self._target_service:
            return False

        target = self._target_service.get_targets(target_id)
        if not target:
            return False

        # Prioritize the stacked image if it exists
        path = newest_stack_path(target, spectral=False) or newest_stack_path(target, spectral=True)

        if not path or not os.path.exists(path):
            # Fallback: if no stacked image, try to find the first
            # frame to at least open Siril in the right spot
            if target.frames and len(target.frames) > 0:
                # Check if frames is a list of dicts or objects
                first_frame = target.frames[0]
                path = first_frame.path if hasattr(first_frame, "path") else first_frame.get("path")
            else:
                # Just open the executable without a specific file
                path = ""

        from astrometricslib.drivers import get_stacking_driver

        try:
            get_stacking_driver().open_in_viewer(path)
            return True
        except (AstrometricsError, OSError, ValueError) as error:
            log_failure(logger, error, "Failed to launch Siril for %s", target_id)
            return False

    def _refuse_unusable_frame_list(self, target_id: str, image_files: list | None) -> None:
        """Refuse a frame list the library will not stack, before a job starts.

        The library checks an exact frame list when it chooses the frames
        (one camera, one optic, and not a mix of imaging and spectral
        frames). Its frame check alone
        (`astrometricslib.arguments.check_frames`) reads no frame and writes
        nothing, so a bad list is refused here as an error to the caller,
        not as a job that fails.

        Parameters
        ----------
        target_id : `str`
            The target.
        image_files : `list` or `None`
            The listed frames, as paths or frame dictionaries with a
            ``path`` key.

        Notes
        -----
        The library's `InvalidArgumentError` passes through when the frames
        mix imaging and spectral frames, or come from more than one camera
        or optic.
        """
        if not image_files or not self._processing_api or not self._target_service:
            return
        target = self._target_service.get_targets(target_id)
        if target is None:
            return
        wanted = {item if isinstance(item, str) else item.get("path") for item in image_files}
        frames = [frame for frame in target.frames if frame.path in wanted]
        if frames:
            check_frames(frames, target)

    def stack_target(
        self,
        target_id: str,
        image_files: list | None = None,
        kind: str | None = None,
        filter_name: str | None = None,
        first_file: str | None = None,
        last_file: str | None = None,
        since: str | None = None,
        until: str | None = None,
        camera_id: str | None = None,
        focal_length_mm: float | None = None,
        force: bool = False,
        denoise: bool | None = None,
        denoise_strength: float | None = None,
        star_toning: bool | None = None,
    ) -> dict:
        """Start a background stacking job for a target.

        The app's Stack button sends the frames it shows as checked in
        ``image_files``. A caller without a frame list (the AI's
        ``processing_stacking_run`` tool) leaves it out and chooses the
        frames with ``kind``, a filter, a file range, a time range, a camera
        and a focal length, which this service turns into the library's
        frame query. Both start the same ``stacking`` job, so it shows in
        the job list with its progress and log, and the app's Cancel button
        reaches it. The job stacks, then makes the picture.

        Parameters
        ----------
        target_id : `str`
            The target to stack.
        image_files : `list`, optional
            The frames to stack, as paths or frame dictionaries. Cannot be
            combined with the frame choices below.
        kind : `str`, optional
            ``"imaging"`` (default) or ``"spectral"`` frames, when the frames
            are chosen here.
        filter_name : `str`, optional
            Only frames of this filter.
        first_file : `str`, optional
            Only frames from this file onward (``"013"`` means frame 013).
        last_file : `str`, optional
            Only frames up to this file or number.
        since : `str`, optional
            Only frames taken at or after this ISO time.
        until : `str`, optional
            Only frames taken at or before this ISO time.
        camera_id : `str`, optional
            Only frames from this camera.
        focal_length_mm : `float`, optional
            Only frames taken at this focal length.
        force : `bool`, optional
            Stack again even if nothing changed since the stack on disk.
        denoise : `bool`, optional
            Run or skip Cosmic Clarity for this run's preview.
        denoise_strength : `float`, optional
            Cosmic Clarity's strength for this run, from 0 to 1.
        star_toning : `bool`, optional
            Turn the preview's star toning on or off for this run.

        Returns
        -------
        result : `dict`
            Dict describing the job: `"status"` (`"started"` or
            `"already_running"`), `"jobId"`, `"expectedOutput"`, and
            `"logFile"`.

        Raises
        ------
        InvalidArgumentError
            If ``image_files`` is combined with a frame choice, or the frames
            come from more than one camera or optic.
        NotFoundError
            If the target is not in the library, or the choice matches no
            frame.
        """
        selection = {
            name: value
            for name, value in (
                ("filter_name", filter_name),
                ("first_file", first_file),
                ("last_file", last_file),
                ("since", since),
                ("until", until),
                ("camera_id", camera_id),
                ("focal_length_mm", focal_length_mm),
            )
            if value is not None
        }
        stack_options = {
            name: value
            for name, value in (
                ("denoise", denoise),
                ("denoise_strength", denoise_strength),
                ("star_toning", star_toning),
            )
            if value is not None
        }
        if force:
            stack_options["force"] = True
        choose_here = image_files is None
        if choose_here:
            # The frames are chosen here, through the library's frame query.
            # The choice is quick and writes nothing, so a choice that matches
            # no frame, or frames from two cameras, is refused here instead of
            # as a failed job. The job is then given the chosen frames.
            target = self._target_service.get_targets(target_id) if self._target_service else None
            if target is None:
                raise NotFoundError(f"Cannot stack '{target_id}': the target is not in the library.")
            chosen = frames_for_selection(
                self._target_service.astrometrics, target, kind=kind or "imaging", **selection
            )
            image_files = [frame.path for frame in chosen]
        elif selection or kind is not None:
            raise InvalidArgumentError(
                "Pass image_files, or choose the frames with kind, filter_name, first_file, last_file, "
                "since, until, camera_id and focal_length_mm, not both."
            )
        else:
            self._refuse_unusable_frame_list(target_id, image_files)

        # Rehydrate metadata if image_files is a flat list
        if image_files and isinstance(image_files, list) and self._target_service:
            try:
                target = self._target_service.get_targets(target_id)
                if target and target.frames:
                    # Check if first item is a path string
                    first = image_files[0] if image_files else None
                    if isinstance(first, str):
                        logger.info(
                            "Rehydrating metadata for %s paths using Target %s frames list",
                            len(image_files),
                            target_id,
                        )
                        path_map = {f.path: f.model_dump(by_alias=True) for f in target.frames}
                        rehydrated = [path_map[p] for p in image_files if p in path_map]
                        if rehydrated:
                            image_files = rehydrated
                    elif hasattr(first, "model_dump"):
                        # Already models, convert to dicts for processors
                        image_files = [f.model_dump(by_alias=True) for f in image_files]
            except (AstrometricsError, sqlite3.Error) as e:
                logger.warning("Failed to rehydrate metadata for target %s: %s", target_id, e)

        # Create a unique log path for this job
        safe_target_id = target_id.replace(" ", "_")
        log_file = os.path.join(LOG_DIR, f"process_{safe_target_id}_{int(time.time())}.log")

        if self._job_service:
            # Rows left by a program that ended do not count as running.
            for job in self.get_live_jobs_for_target(target_id, "stacking"):
                return {
                    "status": "already_running",
                    "jobId": job.id,
                    "expectedOutput": f"processed_{target_id}.png",
                    "logFile": job.log_file_path or log_file,
                }

        # Persistent job history
        job_id = self._submit_job(
            target_id,
            "stacking",
            start_siril_processing_task,
            image_files,
            log_file_path=log_file,
            target_service=self._target_service,
            job_repository=self._job_repository,
            notification_service=self._notification_service,
            stack_options=stack_options,
        )
        self._rewarm_reviews_when_done(job_id, target_id)

        return {
            "status": "started",
            "jobId": job_id,
            "expectedOutput": f"processed_{target_id}.png",
            "logFile": log_file,
        }

    def _rewarm_reviews_when_done(self, job_id: str, target_id: str) -> None:
        """Ask for the target's reviews to be read again after its stack job.

        A stack sets frames aside and writes a new stack file, so the frame
        states and star-shape rows change. The ask is made however the job
        ends; a failure is logged at debug level.

        Parameters
        ----------
        job_id : `str`
            The stacking job.
        target_id : `str`
            The target being stacked.
        """
        if self._review_trigger is None:
            return
        with self._lock:
            future = self._jobs.get(job_id, {}).get("future")
        if future is None:
            return
        review_trigger = self._review_trigger

        def on_done(_future: Any) -> None:
            """Send the ask; runs on the job's thread when the job ends."""
            try:
                review_trigger([target_id])
            except Exception:  # background re-read only: a failure means a slower visit
                logger.debug("Could not ask for a review re-read after stacking %s", target_id, exc_info=True)

        future.add_done_callback(on_done)


def _log_what_the_saved_record_names(
    target_service: Any, target_id: str, final_path: str, logger: logging.Logger
) -> None:
    """Read the target back and log whether it names the new stack.

    A save can report success and still leave the stored record unchanged,
    for example if another program wrote the target in between. Reading the
    record back shows that in the job log instead of leaving the viewer to
    show an older stack with no explanation.

    Parameters
    ----------
    target_service : `Any`
        The service that saved the target.
    target_id : `str`
        The target that was stacked.
    final_path : `str`
        The stack the job made.
    logger : `logging.Logger`
        The job's logger.
    """
    saved = target_service.read_saved_target(target_id)
    if saved is None:
        logger.error("The saved record for %s could not be read back after the save.", target_id)
        return
    recorded_stacks = {result.stacked_image for result in saved.stacks}
    if final_path not in recorded_stacks:
        logger.error(
            "The stack was made at %s, but the saved record for %s does not name it (it names %s). "
            "The viewer will not show this stack until the record is repaired.",
            final_path,
            target_id,
            ", ".join(sorted(path for path in recorded_stacks if path)) or "no stack",
        )
        return
    logger.info("The saved record for %s names the stack.", target_id)


def _record_stack_kind(job_repository: Any, job_id: str, kind: str) -> None:
    """Save the kind of stack a job makes, so the job list can name it.

    Parameters
    ----------
    job_repository : `Any`
        The database that keeps the jobs. Without one nothing is saved.
    job_id : `str`
        The stacking job.
    kind : `str`
        ``"imaging"`` or ``"spectral"``.
    """
    if job_repository is None:
        return
    job = job_repository.get_job(job_id)
    if job is None:
        return
    job.input_metrics = {**(job.input_metrics or {}), "stackKinds": [kind]}
    job_repository.upsert_job(job)


def _make_stack_picture(processing: Any, target: Any, settings: Any, stack_path: str | None) -> None:
    """Make the picture of a stack just made, as the Stack button's last step.

    A picture that fails is a warning in the job log, not a failed stack:
    the stack is made and saved, and Post Process Target can make the picture
    again. Settings the caller sent make the picture even when it is up to
    date.

    Parameters
    ----------
    processing : `ProcessingPipelines`
        The library's processing sub-API.
    target : `Target`
        The target that was stacked.
    settings : `EnhancementSettings` or `None`
        The picture choices the caller sent.
    stack_path : `str` or `None`
        The stack that was made. With none, no picture is made.

    Raises
    ------
    RunAbandonedError
        If the job was cancelled: a cancelled job still stops here.
    """
    if not stack_path:
        return
    try:
        processing.enhancement.run(target, stack_path, settings)
    except RunAbandonedError:
        raise
    except AstrometricsError as error:
        log_failure(logger, error, "The picture of the stack of %s was not made", target.id)


def start_siril_processing_task(
    job_id: str,
    target_id: str,
    image_files: list[Any],
    log_file_path: str | None = None,
    target_service: Any = None,
    job_repository: Any = None,
    notification_service: Any = None,
    stack_options: dict[str, Any] | None = None,
    **kwargs: Any,
) -> str | None:
    """Worker task that stacks a target's frames, then makes the picture.

    It runs the library's two pipelines the app's Stack button stands for:
    ``processing.stacking.run``, the same stacking stage the batch script
    runs, so a stack made from the viewer gets the same quality summary and
    provenance record, and then ``processing.enhancement.run``, which makes
    the picture the viewer shows (kept when it is already up to date). The
    ``job_repository`` is the database that keeps the job log lines.
    ``stack_options`` hold ``force`` for the stack and ``denoise``,
    ``denoise_strength`` and ``star_toning`` for the picture.

    Returns
    -------
    final_path : `str` or `None`
        Path to the completed stacked image, or `None` if
        processing did not produce an output.

    Raises
    ------
    NotFoundError
        If the target is not in the library.
    """
    from astrometricslib.jobs import capture_job_logs

    if log_file_path:
        # Clear old logs for this target at the start of a new job. The
        # capture below then appends to the file.
        with open(log_file_path, "w", encoding="utf-8"):
            pass

    # The stacking stage writes its decisions (which frames were set aside,
    # which preview steps ran) through its own module loggers.
    # `capture_job_logs` sends them, and the lines written here, to the job's
    # log file and its database rows, so the job log shows them.
    with capture_job_logs(job_id=job_id, log_file_path=log_file_path, job_store=job_repository):
        logger.info("Starting new processing task for %s (Job: %s)", target_id, job_id)

        # The stacking stage works on the target's own frame records, so
        # the frames the viewer sent (as paths or as dicts) are matched back
        # to them.
        target = target_service.get_targets(target_id) if target_service else None
        if target is None:
            raise NotFoundError(f"Cannot stack '{target_id}': the target is not in the library.")
        requested_paths = {frame if isinstance(frame, str) else frame.get("path") for frame in image_files}
        frames_to_stack = [frame for frame in target.frames if frame.path in requested_paths]

        # `processing.stacking.run` runs the whole stacking stage, the same
        # one the batch script runs: it holds a job slot (an OS-level lock
        # that bounds heavy work across processes), sets aside bad frames,
        # stacks (spectral frames of different exposure lengths one length at
        # a time), trims the noisy edges, records the quality summary and
        # provenance, and saves the target. `processing.enhancement.run` then
        # makes the picture the viewer shows. This job is already in the job
        # list, so each records a child job of it, which is not listed.
        from astrometricslib import EnhancementSettings
        from astrometricslib.exceptions import ProcessingError
        from astrometricslib.jobs import log_context, running_as_job

        kind = (
            "spectral"
            if frames_to_stack and all(frame.is_spectral for frame in frames_to_stack)
            else "imaging"
        )
        options = dict(stack_options or {})
        force = bool(options.pop("force", False))
        settings = EnhancementSettings(**options) if options else None
        _record_stack_kind(job_repository, job_id, kind)
        abandonment = RunAbandonment()
        with _stack_abandonments_lock:
            _stack_abandonments[job_id] = abandonment
        try:
            # A cancel that came before the run was registered has marked the
            # job but could not reach it, so check the record once here.
            stored_job = job_repository.get_job(job_id) if job_repository is not None else None
            if stored_job is not None and stored_job.status == "cancelled":
                abandonment.abandon()
            # `running_as_job` makes this job row the current job, so the
            # stack's stage progress ("Stage 2 of 7") moves the job's bar.
            # This service still marks the job finished.
            with (
                bind_abandonment(abandonment),
                log_context(job_id=job_id),
                running_as_job(
                    job_id,
                    job_repository,
                    job_type="stacking",
                    target_id=target_id,
                    log_file_path=log_file_path,
                ),
            ):
                processing = target_service.astrometrics.processing
                stack_result = processing.stacking.run(target, frames_to_stack, force=force)
                stack_path = stack_result.stack.stacked_image if stack_result.stack else None
                _make_stack_picture(processing, target, settings, stack_path)
            final_path = stack_path
        except RunAbandonedError:
            # The user cancelled the job. It never ran its stages if it was
            # still waiting for a slot, and its status stays "cancelled".
            logger.info("Stacking %s was cancelled.", target_id)
            return None
        except ProcessingError as error:
            log_failure(logger, error, "Stacking %s made no stack", target_id)
            final_path = None
        finally:
            with _stack_abandonments_lock:
                _stack_abandonments.pop(job_id, None)

        if notification_service:
            if final_path:
                message = f"Stacking complete for {target_id}. Output saved to {final_path}"
                status = "success"
            else:
                message = f"Stacking failed for {target_id}. Check logs for details."
                status = "error"

            notification_service.notify(target_id, message, status=status)

        # The stack call saved the target with its stack, quality summary
        # and processed picture; this checks what the saved record names.
        if final_path:
            logger.info("Saved target %s with stacked image: %s", target_id, final_path)
            _log_what_the_saved_record_names(target_service, target_id, final_path, logger)

        return final_path
