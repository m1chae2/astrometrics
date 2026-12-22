"""Purpose: Run one analysis pipeline for one target, as one recorded job.

Description: These functions are the owners of the analysis pipelines'
public ``run`` methods: `processing.astrometry.run`,
`processing.photometry.run`, `processing.spectroscopy.run` and
`processing.asteroids.run`.
Each one runs its stage through `tasks.run_target_stages`, so the stage
order, the prerequisite rule and the skip reasons are the same as for any
other caller:

* Astrometry is the core layer. Photometry and spectroscopy only read its
  plate solution and never run astrometry. When the solution they need is
  missing or out of date, the stage is skipped, with the reason
  ``needs astrometry on the current stack: <why>; run
  processing.astrometry.run(target, stack) first`` (photometry, which reads
  the stack's identification; ``needs a stack with current astrometry: ...``
  when there is no stack) or ``needs astrometry: ...`` (spectroscopy), one job
  warning and one INFO log line.

`run_as_job` is the outer run all six pipelines share, stacking and
enhancement too: record or join the job, hold the slot, run the steps, save
and build the `RunResult`.

Each analysis run records one ``analysis`` job and holds one of the shared
job slots while it works (stacking and analysis share the pool). A run inside
a job that is already current (a backend job, a batch) joins it.

A run works on one stack, and the caller always names it. ``stack`` is a
stack of ``target.stacks`` (a `StackConfigurationResult`) or the path of its
stacked file; there is no default. The frames come from the camera and optic
of the stack analyzed, unless the caller passes ``frames``; a frame list from
more than one camera or optic is refused with the groups and their counts.
Photometry keeps one summary on the target, which lists the stack it used.
"""

import logging
import os
import sqlite3
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from astrometricslib.foundation.config import AppConfiguration, get_configuration
from astrometricslib.foundation.errors import InvalidArgumentError
from astrometricslib.foundation.jobs.runner import JobHandle, registered_job
from astrometricslib.foundation.storage.process_locks import acquire_resource_slot
from astrometricslib.models.job_queries import JobSummary
from astrometricslib.models.processing_results import RunResult
from astrometricslib.models.target import StackConfigurationResult, Target
from astrometricslib.pipelines.shared.camera_passes import ProcessingFrameSelection, resolve_processing_frames
from astrometricslib.pipelines.shared.frame_choice import FrameChoice, check_frame_list, frames_from_choice
from astrometricslib.pipelines.shared.job_history import get_job
from astrometricslib.pipelines.shared.stack_entries import imaging_stacks_of, stack_entry_for_path
from astrometricslib.pipelines.unchanged_input import (
    AsteroidCheck,
    PhotometryCheck,
    SpectroscopyCheck,
    StageCheck,
)

__all__ = [
    "RunSteps",
    "StackChoice",
    "run_as_job",
    "run_asteroid_search",
    "run_astrometry",
    "run_photometry",
    "run_spectroscopy",
    "stack_choice_path",
]

logger = logging.getLogger(__name__)

StackChoice = StackConfigurationResult | str | os.PathLike[str]
"""The stack a run works on: an entry of ``target.stacks``, or the path of a
stack or image."""


@dataclass(frozen=True)
class RunSteps:
    """What the steps of one run did.

    Parameters
    ----------
    stack_path : `str` or `None`
        The stack the steps made or worked on.
    skip_reason : `str`, optional
        Why the steps did nothing. Empty when they ran.
    notes : `tuple` [`str`, ...], optional
        Short remarks for the user.
    """

    stack_path: str | None
    skip_reason: str = ""
    notes: tuple[str, ...] = ()


def _job_summary(job: JobHandle, job_type: str, target_id: str) -> JobSummary:
    """Read the record of the job a run was made in.

    Parameters
    ----------
    job : `JobHandle`
        The run's job.
    job_type : `str`
        The kind of job the run records.
    target_id : `str`
        The target.

    Returns
    -------
    summary : `JobSummary`
        The stored job. When the job could not be recorded (see
        `registered_job`), a summary made from the handle, with no record
        behind it.
    """
    if job.job_id:
        try:
            stored = get_job(get_configuration(), job.job_id)
        except sqlite3.Error, OSError:
            stored = None
        if stored is not None:
            return stored
    return JobSummary(
        id=job.job_id or "",
        job_type=job.job_type or job_type,
        target_id=target_id,
        status=job.terminal_status or "completed",
    )


def run_as_job(
    target: Target,
    steps: Callable[[JobHandle], RunSteps],
    *,
    job_type: str,
    save: Callable[[], None],
    slot: AbstractContextManager | None,
    working_message: str = "Starting",
    log_file: str | None = None,
    completed_message: str | None = None,
    failed_message: str | None = None,
) -> RunResult:
    """Do one pipeline run: the part all six pipelines share.

    The caller checks its input first. This records the job (or joins the
    current one), holds the slot, runs the steps, saves the target and builds
    the result.

    Parameters
    ----------
    target : `Target`
        The target.
    steps : `Callable` [[`JobHandle`], `RunSteps`]
        The pipeline's own work.
    job_type : `str`
        The kind of job to record.
    save : `Callable`
        Saves the target record.
    slot : `AbstractContextManager` or `None`
        The job slot to hold. `None` when the steps do no heavy work.
    working_message : `str`, optional
        The job's message once the slot is won.
    log_file : `str`, optional
        Write the job's log here.
    completed_message : `str`, optional
        Line for the job log when the run finishes.
    failed_message : `str`, optional
        Line for the job log when the run fails.

    Returns
    -------
    result : `RunResult`
        The job, the outcome and the stack.
    """
    # The job is recorded first, so a run waiting for a slot shows in the job
    # list and has its job id. The stages it runs join this job.
    with registered_job(
        job_type=job_type,
        target_id=target.id,
        log_file=log_file,
        completed_message=completed_message,
        failed_message=failed_message,
    ) as job:
        holding = nullcontext() if slot is None else job.holding_slot(slot, working_message=working_message)
        with holding:
            done = steps(job)
            save()
    return RunResult(
        job=_job_summary(job, job_type, target.id),
        outcome="skipped" if done.skip_reason else "ran",
        stack=stack_entry_for_path(target, done.stack_path) if done.stack_path else None,
        reason=done.skip_reason,
        notes=list(done.notes),
    )


def stack_choice_path(stack: StackChoice | None) -> str | None:
    """Give the file path of a ``stack=`` argument.

    Parameters
    ----------
    stack : `StackConfigurationResult`, `str`, `os.PathLike` or `None`
        The stack record or path.

    Returns
    -------
    path : `str` or `None`
        The path, or `None` when no stack was given.
    """
    if stack is None:
        return None
    if isinstance(stack, StackConfigurationResult):
        return stack.stacked_image or None
    return os.fspath(stack)


def _named_stack_path(stack: StackChoice) -> str:
    """Give the file path of the stack a run must name.

    Parameters
    ----------
    stack : `StackConfigurationResult`, `str` or `os.PathLike`
        The stack record or the path of its file.

    Returns
    -------
    path : `str`
        The path.

    Raises
    ------
    InvalidArgumentError
        If no stack was given, or the stack record has no stacked file.
    """
    path = stack_choice_path(stack)
    if not path:
        raise InvalidArgumentError(
            "A run needs a stack: pass an entry of target.stacks or the path of its stacked file."
        )
    return path


def _recorded_imaging_stack(target: Target, stack_path: str) -> str | None:
    """Give the stack path when it is one of the target's image stacks.

    Parameters
    ----------
    target : `Target`
        The target.
    stack_path : `str`
        The stack the caller named.

    Returns
    -------
    path : `str` or `None`
        The path when it names an image stack of the target (by file), else
        `None` (an image that is no recorded stack).
    """
    entry = stack_entry_for_path(target, stack_path)
    if entry is None or entry not in imaging_stacks_of(target):
        return None
    return stack_path


def _chosen_frames(frames: FrameChoice | None, target: Target) -> list[Any] | None:
    """Turn a ``frames=`` argument into frame records, checked as one set.

    Parameters
    ----------
    frames : `FrameChoice` or `None`
        The frames the caller chose.
    target : `Target`
        The target they belong to.

    Returns
    -------
    records : `list` [`FrameRecord`] or `None`
        The frames, or `None` when the caller chose none.
    """
    if frames is None:
        return None
    records = frames_from_choice(frames, target)
    check_frame_list(records, target_id=target.id)
    return records


def _astrometry_notes(values: dict[str, Any]) -> list[str]:
    """Give the remarks on the naming of a stack's stars.

    Parameters
    ----------
    values : `dict`
        The astrometry stage's result.

    Returns
    -------
    notes : `list` [`str`]
        The naming's own remarks, and why the stars were not named.
    """
    naming = values.get("identification")
    if not naming:
        # The stage was skipped, so no naming was tried.
        return []
    notes = [str(note) for note in naming.get("notes") or []]
    if naming.get("status") != "named":
        notes.append(f"The stars were not named: {naming.get('reason') or 'no reason was given'}")
    return notes


def _run_stage(
    stage: str,
    target: Target,
    stage_options: dict[str, dict[str, Any]],
    *,
    stack_path: str,
    storage: Any,
    config: AppConfiguration,
    save: Callable[[], None],
    drivers: Any = None,
    frame_selection: ProcessingFrameSelection | None = None,
    measured_at: datetime | None = None,
    check: StageCheck | None = None,
    force: bool = False,
) -> RunResult:
    """Run one analysis stage as one job with a slot.

    Parameters
    ----------
    stage : `str`
        The stage, from `ANALYSIS_STAGES`.
    target : `Target`
        The target. The stage records its results on it.
    stage_options : `dict` [`str`, `dict`]
        Each stage's options (see `tasks.STAGE_OPTIONS`).
    stack_path : `str`
        The stack the run works on.
    storage : `AbstractCatalogAccess`
        The star catalog the stages read and write.
    config : `AppConfiguration`
        The settings, for the job slot count.
    save : `Callable`
        Saves the target record.
    drivers : `Drivers`, optional
        The plate solver and SIMBAD driver.
    frame_selection : `ProcessingFrameSelection`, optional
        The frames of the camera and optic analyzed.
    measured_at : `datetime`, optional
        The time stamped on the quality rows the stage stores.
    check : `StageCheck`, optional
        The stage's up-to-date rule. Without ``force``, a run it finds
        nothing new in is skipped and saves nothing.
    force : `bool`, optional
        Run even when the saved result is up to date.

    Returns
    -------
    result : `RunResult`
        The job, the outcome and the stack.
    """
    from astrometricslib.pipelines.tasks import run_target_stages

    up_to_date: list[str] = []

    def steps(job: JobHandle) -> RunSteps:
        """Run the stage and say what it did.

        Returns
        -------
        done : `RunSteps`
            The stack, the reason if the stage was skipped, and the notes.
        """
        if check is not None:
            # Also reads what the result depends on, before the stage runs.
            unchanged = check.skip_reason()
            if unchanged is not None and not force:
                up_to_date.append(unchanged)
                logger.info("[%s] Skipping %s: %s", target.id, stage, unchanged)
                return RunSteps(stack_path, unchanged)
        outcome = run_target_stages(
            target,
            (stage,),
            stage_options,
            storage,
            drivers=drivers,
            frame_selection=frame_selection,
            measured_at=measured_at,
        )
        values = outcome.results.get(stage) or {}
        reason = outcome.stages_skipped.get(stage, "")
        if not reason and values.get("status") == "skipped":
            reason = str(values.get("reason") or "")
        notes = _astrometry_notes(values) if stage == "astrometry" else []
        if check is not None and not reason:
            check.record(job.job_id)
        return RunSteps(stack_path, reason, tuple(notes))

    return run_as_job(
        target,
        steps,
        job_type="analysis",
        # A run that is already up to date saves nothing.
        save=lambda: None if up_to_date else save(),
        slot=acquire_resource_slot(
            config, "job", config.get_max_concurrent_jobs(), work_name=f"{stage} {target.id}"
        ),
        working_message=f"Running {stage.replace('_', ' ')}",
    )


def run_astrometry(
    target: Target,
    stack: StackChoice,
    force: bool = False,
    *,
    storage: Any,
    config: AppConfiguration,
    save: Callable[[], None],
    drivers: Any = None,
    measured_at: datetime | None = None,
) -> RunResult:
    """Plate solve a target's stack and name its stars.

    The run's last step names the stack's stars from the stack's own plate
    solution (see `runner._name_stack_stars`). The run's summary is kept on
    the stack it was made on (``stack.quality.astrometry``), so a run on one
    stack leaves every other stack's result as it was. Without ``force``, a
    stack whose names are current is skipped: the result holds
    ``{"status": "skipped", "reason": ...}`` and nothing is written.

    Parameters
    ----------
    target : `Target`
        The target. The summary of the stack solved is replaced.
    stack : `StackChoice`
        The stack or image to solve.
    force : `bool`, optional
        Run even when the stack's names are current. `False` by default.
    storage : `AbstractCatalogAccess`
        The star catalog.
    config : `AppConfiguration`
        The settings.
    save : `Callable`
        Saves the target record.
    drivers : `Drivers`, optional
        The plate solver and SIMBAD driver.
    measured_at : `datetime`, optional
        The time stamped on the quality rows.

    Returns
    -------
    result : `RunResult`
        The run. ``result.stack`` holds the solution and the named stars.
    """
    path = _named_stack_path(stack)
    options = {"astrometry": {"skip_if_unchanged": not force, "path": path}}
    return _run_stage(
        "astrometry",
        target,
        options,
        stack_path=path,
        save=save,
        storage=storage,
        config=config,
        drivers=drivers,
        measured_at=measured_at,
    )


def run_photometry(
    target: Target,
    frames: FrameChoice | None = None,
    *,
    stack: StackChoice,
    force: bool = False,
    storage: Any,
    config: AppConfiguration,
    save: Callable[[], None],
    drivers: Any = None,
    measured_at: datetime | None = None,
) -> RunResult:
    """Measure the brightness of a target's stars across its frames.

    Photometry reads astrometry's result (the stack's star identification and
    registration) and never runs astrometry. Without a current astrometry
    result on the stack ``stack`` names (``stack.quality.astrometry``), the
    stage is skipped with the reason ``needs astrometry on the current stack:
    ...``. A path that is not one of the target's stacks (a lone solved image)
    is skipped with ``needs a stack with current astrometry: ...``. The
    frames of the stack's camera and optic that the stack did not set aside
    are measured. The photometry summary is kept on the stack
    (``stack.quality.photometry``).

    Parameters
    ----------
    target : `Target`
        The target. The stack's photometry summary is replaced.
    frames : `FrameChoice`, optional
        The frames to measure. Left out, the frames of the analyzed stack's
        camera and optic.
    stack : `StackChoice`
        The solved stack whose solution names the stars.
    force : `bool`, optional
        Run even when the stack's photometry is already up to date (see
        `unchanged_input.PhotometryCheck`). `False` by default.
    storage : `AbstractCatalogAccess`
        The star catalog.
    config : `AppConfiguration`
        The settings.
    save : `Callable`
        Saves the target record.
    drivers : `Drivers`, optional
        The plate solver and SIMBAD driver.
    measured_at : `datetime`, optional
        The time stamped on the quality rows.

    Returns
    -------
    result : `RunResult`
        The run. ``result.stack.quality.photometry`` holds its summary.
    """
    path = _named_stack_path(stack)
    recorded_stack = _recorded_imaging_stack(target, path)
    # Not a stage to run: the stack whose solution photometry reads (see
    # `tasks.missing_astrometry_reason`).
    options: dict[str, dict[str, Any]] = {"astrometry": {"path": path}}
    chosen = _chosen_frames(frames, target)
    if chosen is not None:
        options["photometry"] = {"frames": chosen}
    selection = resolve_processing_frames(target, config, stack_path=recorded_stack)
    check = None
    if recorded_stack is not None:
        check = PhotometryCheck(
            target,
            recorded_stack,
            selection.frames if chosen is None else chosen,
            config=config,
            storage=storage,
        )
    return _run_stage(
        "photometry",
        target,
        options,
        stack_path=path,
        save=save,
        storage=storage,
        config=config,
        drivers=drivers,
        frame_selection=selection,
        measured_at=measured_at,
        check=check,
        force=force,
    )


def run_spectroscopy(
    target: Target,
    stack: StackChoice,
    *,
    max_stars: int | None = None,
    force: bool = False,
    storage: Any,
    config: AppConfiguration,
    save: Callable[[], None],
    drivers: Any = None,
    measured_at: datetime | None = None,
) -> RunResult:
    """Extract and classify the spectra of a target's spectral stack.

    Spectroscopy reads a plate solution and never runs astrometry: the
    solved imaging stack's of the same camera and optic, else the spectral
    stack's own when astrometry has solved it. Without either the stage is
    skipped with the reason ``needs astrometry: ...``. A target with no
    spectral data is skipped, with a ``{"status": "skipped", ...}`` entry,
    not an error.

    Parameters
    ----------
    target : `Target`
        The target. Its spectroscopy summary is replaced.
    stack : `StackChoice`
        The spectral stack or image.
    max_stars : `int`, optional
        The most stars to process, brightest first. Left out, every usable
        identified star.
    force : `bool`, optional
        Run even when the stack's spectra are already up to date (see
        `unchanged_input.SpectroscopyCheck`). `False` by default.
    storage : `AbstractCatalogAccess`
        The star catalog.
    config : `AppConfiguration`
        The settings.
    save : `Callable`
        Saves the target record.
    drivers : `Drivers`, optional
        The plate solver and SIMBAD driver.
    measured_at : `datetime`, optional
        The time stamped on the quality rows.

    Returns
    -------
    result : `RunResult`
        The run. ``result.stack.quality.spectroscopy`` holds its summary.
    """
    from astrometricslib.foundation.arguments import check_limit

    check_limit(max_stars, 1, None, name="max_stars")
    path = _named_stack_path(stack)
    spectroscopy: dict[str, Any] = {"path": path}
    if max_stars is not None:
        spectroscopy["limit"] = max_stars
    selection = resolve_processing_frames(
        target, config, stack_path=path if stack_entry_for_path(target, path) is not None else None
    )
    check = None
    if stack_entry_for_path(target, path) is not None:
        check = SpectroscopyCheck(target, path, max_stars, config=config, storage=storage)
    return _run_stage(
        "spectroscopy",
        target,
        {"spectroscopy": spectroscopy},
        stack_path=path,
        save=save,
        storage=storage,
        config=config,
        drivers=drivers,
        frame_selection=selection,
        measured_at=measured_at,
        check=check,
        force=force,
    )


def run_asteroid_search(
    target: Target,
    stack: StackChoice,
    *,
    force: bool = False,
    storage: Any,
    config: AppConfiguration,
    save: Callable[[], None],
    measured_at: datetime | None = None,
) -> RunResult:
    """Search a target's stack and frames for moving objects.

    The search is experimental: its false-positive rate is not measured on
    real data, so a person should check what it finds.

    Parameters
    ----------
    target : `Target`
        The target.
    stack : `StackChoice`
        The stack to search.
    force : `bool`, optional
        Run even when the search of this stack is already up to date (see
        `unchanged_input.AsteroidCheck`). `False` by default.
    storage : `AbstractCatalogAccess`
        The star catalog.
    config : `AppConfiguration`
        The settings.
    save : `Callable`
        Saves the target record.
    measured_at : `datetime`, optional
        The time stamped on the quality rows.

    Returns
    -------
    result : `RunResult`
        The run. ``target.asteroid_detection`` holds what was found.
    """
    path = _named_stack_path(stack)
    return _run_stage(
        "asteroids",
        target,
        {"asteroids": {"path": path}},
        stack_path=path,
        save=save,
        storage=storage,
        config=config,
        measured_at=measured_at,
        check=AsteroidCheck(target, path, config=config, storage=storage),
        force=force,
    )
