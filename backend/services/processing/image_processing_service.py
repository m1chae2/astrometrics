"""Background image stacking service: runs the full stacking stage as jobs.

When a target has both Luminance and spectral frames to process, two jobs run
in order: the Luminance stack first, then a job that solves it, stacks the
spectra and measures them (see `luminance_first`).
"""

import logging
import os
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from astrometricslib import FrameRecord
from astrometricslib.arguments import check_frame_choice
from astrometricslib.exceptions import AstrometricsError, InvalidArgumentError, NotFoundError
from astrometricslib.jobs import RunAbandonedError, RunAbandonment, bind_abandonment
from backend.rpc_answers import CancelProcessingResult, IsProcessing, StackingStart
from backend.services.data.stack_kinds import known_configurations
from backend.services.error_logging import log_failure
from backend.services.infrastructure.base_service import BaseBackgroundService
from backend.services.processing.equipment_choice import frames_for_selection
from backend.services.processing.luminance_first import (
    AFTER_THE_LUMINANCE,
    BEFORE_THE_SPECTRA,
    frames_equipment,
    imaging_stacks,
    is_solved,
    spectra_outcome,
    split_by_kind,
)
from backend.services.processing.stack_review_service import abandon_preview_job, is_preview_job_running

logger = logging.getLogger(__name__)

# Define stable log directory relative to this file
LOG_DIR = None  # Will be initialized from config

# The running stacking jobs of this process, by job id, so a cancel can stop
# the job's slot wait and its next stage. A job is listed from the moment its
# task starts until the task ends.
_stack_abandonments: dict[str, RunAbandonment] = {}
_stack_abandonments_lock = threading.Lock()

# How often a job of spectra looks whether the job before it has ended.
_WAIT_POLL_SECONDS = 0.5

# Why a job is not started when the job it waited for was cancelled.
_CANCELLED_BEFORE_IT = "Not started: the stack it waited for was cancelled."


@dataclass
class _JobOrder:
    """The jobs one request to stack starts.

    Parameters
    ----------
    first : `list` [`FrameRecord`]
        The frames of a plain stack job. Empty when only spectra are asked
        for and the Luminance is already running.
    spectra : `list` [`FrameRecord`]
        Spectral frames to stack and measure after the Luminance. Empty when
        the request is one plain stack.
    after : `list` [`str`]
        Running jobs that the spectra wait for.
    luminance_running : `bool`
        Whether a running job of ``after`` makes the Luminance.
    """

    first: list[FrameRecord]
    spectra: list[FrameRecord]
    after: list[str]
    luminance_running: bool = False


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
        config_service: Any = None,
        notification_service: Any = None,
        job_service: Any = None,
        on_jobs_changed: Callable[[], None] | None = None,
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
        config_service : `Any`, optional
            Provides filesystem paths and application settings.
        notification_service : `Any`, optional
            Pushes toast notifications to the frontend.
        job_service : `Any`, optional
            Manages persistent state for long-running stacking jobs.
        on_jobs_changed : callable, optional
            Called when a job starts or ends.
        """
        super().__init__(job_service=job_service, on_jobs_changed=on_jobs_changed)
        self._processing_api = processing_api
        self._job_repository = job_repository
        # The frames of each stack job this process started, by job id, so a
        # later request can be put in order with a job that still runs.
        self._job_frames: dict[str, list[FrameRecord]] = {}

        self._target_service = target_service
        self._config_service = config_service
        global LOG_DIR
        LOG_DIR = str(self._config_service.get_logs_path())
        self._notification_service = notification_service

    def get_processing_status(self, target_id: str) -> IsProcessing:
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

    def cancel_processing_jobs(self, target_id: str) -> CancelProcessingResult:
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

    def _listed_frames(self, target_id: str, image_files: list[str] | None) -> list[FrameRecord]:
        """Find the frame records of a list, and refuse a list that is wrong.

        The library checks an exact frame list when it chooses the frames
        (one camera, one optic, and not a mix of imaging and spectral
        frames). The app may send both kinds, which are then stacked as two
        jobs, so each kind is checked on its own. The library's frame check
        alone
        (`astrometricslib.arguments.check_frame_choice`) reads no frame and
        writes nothing, so a bad list is refused here as an error to the
        caller, not as a job that fails.

        Parameters
        ----------
        target_id : `str`
            The target.
        image_files : `list` [`str`] or `None`
            The paths of the listed frames.

        Returns
        -------
        frames : `list` [`FrameRecord`]
            The target's records of the listed frames, in the target's order.
            Empty when the target is not in the library or has none of them.

        Raises
        ------
        InvalidArgumentError
            If the image frames and the spectral frames come from different
            cameras or optics. The library raises the same when one kind
            alone comes from more than one.
        """
        if not image_files or not self._target_service:
            return []
        target = self._target_service.get_targets(target_id)
        if target is None:
            return []
        wanted = set(image_files)
        frames = [frame for frame in target.frames if frame.path in wanted]
        if frames and self._processing_api:
            imaging, spectral = split_by_kind(frames)
            for group in (imaging, spectral):
                if group:
                    check_frame_choice(group, target)
            if imaging and spectral and not frames_equipment(imaging).fits(frames_equipment(spectral)):
                raise InvalidArgumentError(
                    "The image frames and the spectral frames come from different cameras or optics. "
                    "Choose the frames of one camera and optic."
                )
        return frames

    def _order_jobs(
        self,
        target_id: str,
        frames: list[FrameRecord],
        live: Sequence[Any],
    ) -> _JobOrder | None:
        """Decide which jobs a request starts, and what waits for what.

        Parameters
        ----------
        target_id : `str`
            The target.
        frames : `list` [`FrameRecord`]
            The frames asked for.
        live : `Sequence` [`ProcessingJob`]
            The target's stack jobs that still run, newest first.

        Returns
        -------
        order : `_JobOrder` or `None`
            `None` when a running job already covers the request.
        """
        imaging, spectral = split_by_kind(frames)
        if live:
            # A request of the other kind than the running jobs is put in
            # order with them. Anything else is already running.
            running = [self._job_frames.get(job.id) for job in live]
            if not frames or (imaging and spectral) or not all(running):
                return None
            others = [frame for other in running for frame in other]
            if any(frame.is_spectral == bool(spectral) for frame in others):
                return None
            if not frames_equipment(frames).fits(frames_equipment(others)):
                return None
            after = [job.id for job in live]
            if spectral:
                return _JobOrder([], spectral, after, luminance_running=True)
            # The spectra were asked for first: they are measured again once
            # this Luminance is there.
            return _JobOrder(imaging, running[0], after)
        if imaging and spectral:
            return _JobOrder(imaging, spectral, [])
        return _JobOrder(frames, [], [])

    def stack_target(
        self,
        target_id: str,
        image_files: list[str] | None = None,
        kind: Literal["imaging", "spectral"] | None = None,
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
    ) -> StackingStart:
        """Start a background stacking job for a target.

        The app's Stack button sends the frames it shows as checked in
        ``image_files``. A caller without a frame list (the AI's
        ``processing_stacking_run`` tool) leaves it out and chooses the
        frames with ``kind``, a filter, a file range, a time range, a camera
        and a focal length, which this service turns into the library's
        frame query. Both start the same ``stacking`` job, so it shows in
        the job list with its progress and log, and the app's Cancel button
        reaches it. The job stacks, then makes the picture.

        Spectroscopy takes the star positions from a solved Luminance stack,
        so Luminance comes first. A list of both kinds of frames starts two
        jobs: the Luminance stack, then a job that solves it, stacks the
        spectra and measures them. A request for one kind while a job of the
        other kind runs for the same camera and optic is put in that order
        too, not refused.

        Parameters
        ----------
        target_id : `str`
            The target to stack.
        image_files : `list` [`str`], optional
            The paths of the frames to stack. Cannot be combined with the
            frame choices below.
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
            `"already_running"`), `"job_id"`, `"expected_output"`, and
            `"log_file"`. When two jobs were started, `"job_id"` is the
            first and `"spectra_job_id"` the job of the spectra.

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
            frames = frames_for_selection(
                self._target_service.astrometrics, target, kind=kind or "imaging", **selection
            )
        elif selection or kind is not None:
            raise InvalidArgumentError(
                "Pass image_files, or choose the frames with kind, filter_name, first_file, last_file, "
                "since, until, camera_id and focal_length_mm, not both."
            )
        else:
            frames = self._listed_frames(target_id, image_files)

        # Create a unique log path for each job
        safe_target_id = target_id.replace(" ", "_")
        stamp = int(time.time())
        log_file = os.path.join(LOG_DIR, f"process_{safe_target_id}_{stamp}.log")
        spectra_log_file = os.path.join(LOG_DIR, f"process_{safe_target_id}_{stamp}_spectra.log")

        live: list[Any] = []
        if self._job_service:
            # Rows left by a program that ended do not count as running.
            live = sorted(
                self.get_live_jobs_for_target(target_id, "stacking"),
                key=lambda job: str(job.created_at),
                reverse=True,
            )
        order = self._order_jobs(target_id, frames, live)
        if order is None:
            return {
                "status": "already_running",
                "job_id": live[0].id,
                "expected_output": f"processed_{target_id}.png",
                "log_file": live[0].log_file_path or log_file,
            }

        common = {
            "target_service": self._target_service,
            "job_repository": self._job_repository,
            "notification_service": self._notification_service,
            "stack_options": stack_options,
        }
        first_job_id = None
        if order.first or not order.spectra:
            # Persistent job history
            metrics = _order_metrics(order.first, BEFORE_THE_SPECTRA if order.spectra else None)
            first_job_id = self._submit_job(
                target_id,
                "stacking",
                start_siril_processing_task,
                order.first,
                log_file_path=log_file,
                input_metrics=metrics,
                **common,
            )
            self._job_frames[first_job_id] = order.first

        spectra_job_id = None
        if order.spectra:
            made_first = [first_job_id] if first_job_id else []
            spectra_job_id = self._submit_job(
                target_id,
                "stacking",
                start_spectra_task,
                order.spectra,
                log_file_path=spectra_log_file,
                input_metrics=_order_metrics(order.spectra, AFTER_THE_LUMINANCE),
                after_job_ids=order.after + made_first,
                luminance_job_ids=order.after if order.luminance_running else made_first,
                job_service=self._job_service,
                **common,
            )
            self._job_frames[spectra_job_id] = order.spectra

        result: StackingStart = {
            "status": "started",
            "job_id": first_job_id or spectra_job_id,
            "expected_output": f"processed_{target_id}.png",
            "log_file": log_file if first_job_id else spectra_log_file,
        }
        if first_job_id and spectra_job_id:
            result["spectra_job_id"] = spectra_job_id
        return result


def _order_metrics(frames: Sequence[FrameRecord], order_note: str | None) -> dict[str, Any]:
    """Give what a stack job is saved with, so the job list can name it.

    Parameters
    ----------
    frames : `Sequence` [`FrameRecord`]
        The frames of the job.
    order_note : `str` or `None`
        The job's place in an order of two, in the job list's words.

    Returns
    -------
    metrics : `dict` [`str`, `Any`]
        ``stack_kinds`` and, when given, ``order_note``. Empty for no frames.
    """
    if not frames:
        return {}
    kind = "spectral" if all(frame.is_spectral for frame in frames) else "imaging"
    metrics: dict[str, Any] = {"stack_kinds": [kind]}
    if order_note:
        metrics["order_note"] = order_note
    return metrics


def _wait_for_jobs(job_service: Any, job_ids: Sequence[str], abandonment: RunAbandonment) -> dict[str, str]:
    """Wait until other jobs have ended.

    Parameters
    ----------
    job_service : `JobService` or `None`
        The job list. Without one there is nothing to wait for.
    job_ids : `Sequence` [`str`]
        The jobs.
    abandonment : `RunAbandonment`
        The waiting job's cancel switch.

    Returns
    -------
    ended : `dict` [`str`, `str`]
        The status each job ended with, or ``"unknown"`` for a job that is
        no longer listed.

    Raises
    ------
    RunAbandonedError
        If the waiting job was cancelled.
    """
    ended: dict[str, str] = {}
    for job_id in job_ids:
        job = job_service.get_job(job_id) if job_service else None
        while job is not None and job.status in ("started", "running"):
            if abandonment.abandoned:
                raise RunAbandonedError("The job was cancelled while it waited.")
            time.sleep(_WAIT_POLL_SECONDS)
            job = job_service.get_job(job_id)
        ended[job_id] = "unknown" if job is None else job.status
    if abandonment.abandoned:
        raise RunAbandonedError("The job was cancelled while it waited.")
    return ended


def _needs_astrometry(run: Any) -> bool:
    """Say whether spectroscopy was skipped for lack of star positions.

    Parameters
    ----------
    run : `RunResult`
        The spectroscopy run.

    Returns
    -------
    needs : `bool`
        `True` when it was.
    """
    return run.outcome == "skipped" and run.reason.startswith("needs astrometry")


def _measure_spectra(processing: Any, stack: Any) -> bool:
    """Measure the spectra of a stack just made.

    Spectroscopy reads the solved Luminance stack when there is one, else the
    spectral stack's own star positions. When neither is there yet, the
    spectral stack is solved on its own first.

    Parameters
    ----------
    processing : `ProcessingPipelines`
        The library's processing sub-API.
    stack : `Stack`
        The spectral stack.

    Returns
    -------
    measured : `bool`
        `False` when the spectra could not be measured. The job log says why.

    Raises
    ------
    RunAbandonedError
        If the job was cancelled.
    """
    try:
        run = processing.spectroscopy.run(stack)
        if _needs_astrometry(run):
            processing.astrometry.run(stack)
            run = processing.spectroscopy.run(stack)
    except RunAbandonedError:
        raise
    except AstrometricsError as error:
        log_failure(logger, error, "The spectra of %s were not measured", stack.target_id)
        return False
    if _needs_astrometry(run):
        logger.warning("%s", run.reason)
        return False
    return True


def _stack_and_measure(
    target_service: Any,
    target_id: str,
    frames: Sequence[FrameRecord],
    stack_options: dict[str, Any],
    luminance_failed: bool,
) -> tuple[str | None, str | None]:
    """Solve the Luminance stack, then stack and measure the spectra.

    A Luminance that cannot be solved does not stop the spectra.

    Parameters
    ----------
    target_service : `TargetService`
        Reads the target and gives the library.
    target_id : `str`
        The target.
    frames : `Sequence` [`FrameRecord`]
        The spectral frames.
    stack_options : `dict`
        ``force`` for the stack and the picture choices.
    luminance_failed : `bool`
        Whether the job that was to make the Luminance stack failed.

    Returns
    -------
    stack_path : `str` or `None`
        The spectral stack, or `None` when none was made.
    warning : `str` or `None`
        What the user must know about the spectra.

    Raises
    ------
    NotFoundError
        If the target is not in the library.
    RunAbandonedError
        If the job was cancelled.
    """
    from astrometricslib import EnhancementSettings

    astrometrics = target_service.astrometrics
    processing = astrometrics.processing
    target = target_service.get_targets(target_id)
    if target is None:
        raise NotFoundError(f"Cannot stack '{target_id}': the target is not in the library.")
    requested = {frame.path for frame in frames}
    frames_to_stack = [frame for frame in target.frames if frame.path in requested]

    luminance = imaging_stacks(target, frames_equipment(frames_to_stack), known_configurations(astrometrics))
    solved = False
    if luminance:
        logger.info("Solving the Luminance stack of %s before its spectra.", target_id)
        stack = luminance[0]
        try:
            stack = processing.astrometry.run(stack).stack or stack
        except RunAbandonedError:
            raise
        except AstrometricsError as error:
            log_failure(logger, error, "The Luminance stack of %s was not solved", target_id)
        solved = is_solved(stack)

    options = dict(stack_options)
    force = bool(options.pop("force", False))
    settings = EnhancementSettings(**options) if options else None
    spectral = processing.stacking.run(target, frames_to_stack, force=force).stack
    if spectral is None:
        return None, None
    _make_stack_picture(processing, target, settings, spectral)
    measured = _measure_spectra(processing, spectral)

    made = bool(luminance) and not luminance_failed
    # The stack just tried is not an "earlier" one when it is the new one.
    earlier = luminance[1:] if made else luminance
    warning = spectra_outcome(
        luminance_made=made,
        luminance_solved=solved,
        earlier_solved=not (made and solved) and any(is_solved(stack) for stack in earlier),
        measured=measured,
    )
    return spectral.stacked_image, warning


def start_spectra_task(
    job_id: str,
    target_id: str,
    frames: list[FrameRecord],
    after_job_ids: Sequence[str] = (),
    luminance_job_ids: Sequence[str] = (),
    log_file_path: str | None = None,
    target_service: Any = None,
    job_repository: Any = None,
    job_service: Any = None,
    notification_service: Any = None,
    stack_options: dict[str, Any] | None = None,
    **kwargs: Any,
) -> str | None:
    """Worker task that stacks and measures spectra after their Luminance.

    It waits for the jobs before it, solves the Luminance stack, stacks the
    spectral frames, makes their picture and measures them. A job before it
    that was cancelled cancels this one, so spectra are never measured from
    positions the user did not wait for. A Luminance that failed or cannot be
    solved does not: the job then says what the spectra used.

    Parameters
    ----------
    job_id : `str`
        This job.
    target_id : `str`
        The target.
    frames : `list` [`FrameRecord`]
        The spectral frames.
    after_job_ids : `Sequence` [`str`], optional
        The jobs to wait for.
    luminance_job_ids : `Sequence` [`str`], optional
        Those of them that make the Luminance stack.
    log_file_path : `str`, optional
        The job's log file.
    target_service : `TargetService`, optional
        Reads the target and gives the library.
    job_repository : `JobStore`, optional
        The database that keeps the job log lines.
    job_service : `JobService`, optional
        The job list.
    notification_service : `NotificationService`, optional
        Keeps a notice of how it ended.
    stack_options : `dict`, optional
        As for `start_siril_processing_task`.
    **kwargs : `Any`
        Ignored.

    Returns
    -------
    stack_path : `str` or `None`
        The spectral stack, or `None` when none was made or the job was
        cancelled.
    """
    from astrometricslib.exceptions import ProcessingError
    from astrometricslib.jobs import capture_job_logs, log_context, running_as_job

    if log_file_path:
        with open(log_file_path, "w", encoding="utf-8"):
            pass

    with capture_job_logs(job_id=job_id, log_file_path=log_file_path, job_store=job_repository):
        abandonment = RunAbandonment()
        with _stack_abandonments_lock:
            _stack_abandonments[job_id] = abandonment
        try:
            stored_job = job_repository.get_job(job_id) if job_repository is not None else None
            if stored_job is not None and stored_job.status == "cancelled":
                abandonment.abandon()
            logger.info("Waiting for the Luminance before the spectra of %s.", target_id)
            ended = _wait_for_jobs(job_service, after_job_ids, abandonment)
            if "cancelled" in ended.values():
                logger.info("%s", _CANCELLED_BEFORE_IT)
                job_service.update_job(
                    job_id, status="cancelled", progress=0, status_message=_CANCELLED_BEFORE_IT
                )
                job_service.record_input_metrics(job_id, {"outcome_note": _CANCELLED_BEFORE_IT})
                return None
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
                stack_path, warning = _stack_and_measure(
                    target_service,
                    target_id,
                    frames,
                    stack_options or {},
                    luminance_failed=any(ended.get(job) == "failed" for job in luminance_job_ids),
                )
        except RunAbandonedError:
            logger.info("Stacking the spectra of %s was cancelled.", target_id)
            return None
        except ProcessingError as error:
            log_failure(logger, error, "Stacking %s made no stack", target_id)
            stack_path, warning = None, None
        finally:
            with _stack_abandonments_lock:
                _stack_abandonments.pop(job_id, None)

        if job_service and stack_path:
            # Else the job ends on the words of its last step.
            job_service.update_job(job_id, status_message=warning or "The spectra are stacked and measured.")
        if warning:
            logger.warning("%s", warning)
            if job_service:
                job_service.record_input_metrics(job_id, {"outcome_note": warning})
                job = job_service.get_job(job_id)
                job_service.update_job(
                    job_id, output_metrics={**(job.output_metrics or {}), "user_warning": warning}
                )
        if notification_service:
            if not stack_path:
                message = f"Stacking failed for {target_id}. Check logs for details."
                status = "error"
            else:
                message = warning or f"The spectra of {target_id} are stacked and measured."
                status = "warning" if warning else "success"
            notification_service.notify(target_id, message, status=status)
        if stack_path:
            _log_what_the_saved_record_names(target_service, target_id, stack_path, logger)
        return stack_path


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
    job.input_metrics = {**(job.input_metrics or {}), "stack_kinds": [kind]}
    job_repository.upsert_job(job)


def _make_stack_picture(processing: Any, target: Any, settings: Any, stack: Any) -> None:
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
    stack : `Stack` or `None`
        The stack that was made. With none, no picture is made.

    Raises
    ------
    RunAbandonedError
        If the job was cancelled: a cancelled job still stops here.
    """
    if stack is None:
        return
    try:
        processing.enhancement.run(stack, settings)
    except RunAbandonedError:
        raise
    except AstrometricsError as error:
        log_failure(logger, error, "The picture of the stack of %s was not made", target.id)


def start_siril_processing_task(
    job_id: str,
    target_id: str,
    frames: list[FrameRecord],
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

        # The job may have waited, so the chosen frames are looked up again:
        # the stack uses the target and its frame records as they are now.
        target = target_service.get_targets(target_id) if target_service else None
        if target is None:
            raise NotFoundError(f"Cannot stack '{target_id}': the target is not in the library.")
        requested_paths = {frame.path for frame in frames}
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
                _make_stack_picture(processing, target, settings, stack_result.stack)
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
