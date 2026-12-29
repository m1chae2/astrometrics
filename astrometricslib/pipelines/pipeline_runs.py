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
  processing.astrometry.run(stack) first`` (photometry, which reads
  the stack's identification; ``needs a stack with current astrometry: ...``
  when there is no stack) or ``needs astrometry: ...`` (spectroscopy), one job
  warning and one INFO log line.

`run_as_job` is the outer run all six pipelines share, stacking and
enhancement too: record or join the job, hold the slot, run the steps, save
and build the `RunResult`.

Each analysis run records one ``analysis`` job and holds one of the shared
job slots while it works (stacking and analysis share the pool). A run inside
a job that is already current (a backend job, a batch) records its own job as
a child of it (`runner.registered_child_job`). After the steps, the job keeps
what the run used: the pipeline and library versions, the parameters, the
camera profile and the catalogs.

A run works on one stack, and the caller always names it. ``stack`` is a
stack of ``target.stacks`` (a `Stack`) or the path of its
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

from pydantic_core import to_jsonable_python

from astrometricslib.foundation.config import AppConfiguration, get_configuration
from astrometricslib.foundation.errors import AstrometricsError, InvalidArgumentError
from astrometricslib.foundation.jobs.runner import JobHandle, registered_child_job
from astrometricslib.foundation.jobs.store import write_job_inputs
from astrometricslib.foundation.saved_stars import noting_saved_stars
from astrometricslib.foundation.storage.process_locks import acquire_resource_slot
from astrometricslib.foundation.unsaved_run import in_unsaved_run
from astrometricslib.foundation.version import __version__ as library_version
from astrometricslib.models.processing_results import RunPlace, RunResult
from astrometricslib.models.target import Stack, Target
from astrometricslib.pipelines.pipeline_base import RERUN_REASON_KEY
from astrometricslib.pipelines.shared.camera_passes import ProcessingFrameSelection, resolve_processing_frames
from astrometricslib.pipelines.shared.catalog_status import get_status
from astrometricslib.pipelines.shared.frame_choice import FrameChoice, check_frame_list, frames_from_choice
from astrometricslib.pipelines.shared.job_history import summarize_handle
from astrometricslib.pipelines.shared.stack_entries import imaging_stacks_of, stack_entry_for_path
from astrometricslib.pipelines.unchanged_input import (
    INPUTS_KEY,
    OUTPUTS_KEY,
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

_CATALOGS_READ = {
    "stacking": ("gaia_tiles", "siril_gaia", "openngc", "openngc_addendum"),
    "enhancement": ("gaia_tiles", "siril_gaia", "openngc", "openngc_addendum"),
    "astrometry": (
        "gaia_tiles",
        "siril_gaia",
        "openngc",
        "openngc_addendum",
        "iau",
        "hipparcos",
        "bsc",
        "skiff",
        "vsx",
    ),
    "photometry": ("gaia_tiles", "vsx"),
    "spectroscopy": ("skiff",),
    "asteroids": (),
}
"""The offline catalogs each pipeline reads, by their `catalog_status` keys."""

_BOOKKEEPING_PARAMETERS = (INPUTS_KEY, OUTPUTS_KEY, RERUN_REASON_KEY)
"""Keys of a summary's ``resolved_parameters`` that are the library's own
records for skipping unchanged input, not settings of the run."""

_GAIA_RELEASE = "Gaia DR3"
"""The Gaia release the star tile cache holds."""

StackChoice = Stack | str | os.PathLike[str]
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


def _summaries(target: Target, pipeline: str) -> list[Any]:
    """Give the saved summaries one pipeline has left on a target.

    Parameters
    ----------
    target : `Target`
        The target.
    pipeline : `str`
        The pipeline.

    Returns
    -------
    summaries : `list`
        Each stack's summary of the pipeline. Empty for enhancement,
        which keeps none.
    """
    found = (getattr(stack._runs, pipeline, None) for stack in target.stacks)
    return [summary for summary in found if summary is not None]


def _catalogs_used(pipeline: str, config: AppConfiguration) -> dict[str, str | None]:
    """Say which catalogs a pipeline had to read, and how old they are.

    Parameters
    ----------
    pipeline : `str`
        The pipeline.
    config : `AppConfiguration`
        The settings.

    Returns
    -------
    catalogs : `dict` [`str`, `str` or `None`]
        The file date of each catalog on the disk, and the release for the
        Gaia star cache, keyed by catalog.
    """
    wanted = _CATALOGS_READ[pipeline]
    if not wanted:
        return {}
    return {
        status.key: _GAIA_RELEASE if status.key == "gaia_tiles" else status.file_date
        for status in get_status(config)
        if status.present and status.key in wanted
    }


def _frames_used(pipeline: str, summary: Any) -> dict[str, Any]:
    """Say which frames a stacking or photometry run used and left out.

    The run's job keeps it, so a reader of the job can tell why a frame is
    missing from the result.

    Parameters
    ----------
    pipeline : `str`
        The pipeline.
    summary : `PipelineQualitySummaryBase`
        The run's own record.

    Returns
    -------
    details : `dict` [`str`, `Any`]
        For stacking, ``frames_submitted``, ``frames_stacked``,
        ``frames_left_out`` (each with its ``path`` and ``reason``) and
        ``exposure_groups``. For photometry, ``frames_measured`` and
        ``frames_left_out``. Empty for the other pipelines.
    """
    if pipeline == "stacking":
        metrics = summary.stacking_metrics
        return {
            "frames_submitted": metrics.frames_submitted,
            "frames_stacked": metrics.frames_stacked,
            "frames_left_out": [
                {"path": frame.path, "reason": frame.reason} for frame in metrics.excluded_frames
            ],
            "exposure_groups": [
                group.model_dump(
                    include={
                        "exposure_s",
                        "frames_submitted",
                        "frames_stacked",
                        "saturated",
                        "clipped_at_zero",
                        "left_out_reason",
                    }
                )
                for group in metrics.exposure_groups
            ],
        }
    if pipeline == "photometry":
        metrics = summary.photometry_metrics
        return {
            "frames_measured": metrics.frames_processed,
            "frames_left_out": [
                {"path": frame.path, "reason": frame.reason} for frame in metrics.rejected_frames
            ],
        }
    return {}


def _record_inputs(job: JobHandle, target: Target, pipeline: str, done: RunSteps, earlier: list[Any]) -> None:
    """Keep on the job what the run used, and the frames it left out.

    A run that did nothing used nothing but the library. A failure to record
    is logged and does not fail the run.

    Parameters
    ----------
    job : `JobHandle`
        The run's job.
    target : `Target`
        The target.
    pipeline : `str`
        The pipeline.
    done : `RunSteps`
        What the steps did.
    earlier : `list`
        The pipeline's summaries from before the steps, so an older run's
        summary is never taken for this one's.
    """
    if not job.job_id:
        return
    try:
        config = get_configuration()
        used: dict[str, Any] = {"library_version": library_version}
        if not done.skip_reason:
            used["catalogs"] = _catalogs_used(pipeline, config)
            entry = stack_entry_for_path(target, done.stack_path) if done.stack_path else None
            summary = None if entry is None else getattr(entry._runs, pipeline, None)
            if summary is not None and all(summary is not old for old in earlier):
                profile = summary.camera_profile
                used["pipeline_version"] = summary.pipeline_version
                settings = {
                    name: value
                    for name, value in summary.resolved_parameters.items()
                    if name not in _BOOKKEEPING_PARAMETERS
                }
                used["parameters"] = to_jsonable_python(settings, fallback=str)
                used["camera_profile"] = None if profile is None else profile.model_dump(mode="json")
                job.keep_result(_frames_used(pipeline, summary))
        write_job_inputs(str(config.get_logs_db_path()), job.job_id, used)
    except (sqlite3.Error, OSError, AstrometricsError) as error:
        logger.warning("Could not record what job %s used: %s", job.job_id, error)


def run_as_job(
    target: Target,
    steps: Callable[[JobHandle], RunSteps],
    *,
    job_type: str,
    pipeline: str,
    save: Callable[[], None],
    slot: AbstractContextManager | None,
    working_message: str = "Starting",
    log_file: str | None = None,
    completed_message: str | None = None,
    failed_message: str | None = None,
) -> RunResult:
    """Do one pipeline run: the part all six pipelines share.

    The caller checks its input first. This records the job (a child of the
    current one, if there is one), holds the slot, runs the steps, saves the
    target, records what the run used and builds the result.

    Parameters
    ----------
    target : `Target`
        The target.
    steps : `Callable` [[`JobHandle`], `RunSteps`]
        The pipeline's own work.
    job_type : `str`
        The kind of job to record. A run made with ``save=False`` is
        recorded as ``"diagnostics"``, like other work that saves no result.
    pipeline : `str`
        The pipeline, such as ``"astrometry"``.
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
    if in_unsaved_run():
        # Nothing in the library came of it, so no program that looks for new
        # stacks and results may take its job for one of those.
        job_type = "diagnostics"
    # The job is recorded first, so a run waiting for a slot shows in the job
    # list and has its job id. The stages it runs join this job.
    earlier = _summaries(target, pipeline)
    with registered_child_job(
        job_type=job_type,
        target_id=target.id,
        log_file=log_file,
        completed_message=completed_message,
        failed_message=failed_message,
    ) as job:
        holding = nullcontext() if slot is None else job.holding_slot(slot, working_message=working_message)
        with holding, noting_saved_stars() as star_ids:
            done = steps(job)
            save()
            _record_inputs(job, target, pipeline, done, earlier)
    config = get_configuration()
    result = RunResult(
        job=summarize_handle(config, job, job_type, target.id),
        outcome="skipped" if done.skip_reason else "ran",
        stack=stack_entry_for_path(target, done.stack_path) if done.stack_path else None,
        reason=done.skip_reason,
        notes=list(done.notes),
    )
    result._place = RunPlace(
        star_ids=list(star_ids),
        library_folder=str(config.get_library_path()),
        stacks_folder=str(config.get_stacks_path()),
    )
    return result


def stack_choice_path(stack: StackChoice | None) -> str | None:
    """Give the file path of a ``stack=`` argument.

    Parameters
    ----------
    stack : `Stack`, `str`, `os.PathLike` or `None`
        The stack record or path.

    Returns
    -------
    path : `str` or `None`
        The path, or `None` when no stack was given.
    """
    if stack is None:
        return None
    if isinstance(stack, Stack):
        return stack.stacked_image or None
    return os.fspath(stack)


def _named_stack_path(stack: StackChoice) -> str:
    """Give the file path of the stack a run must name.

    Parameters
    ----------
    stack : `Stack`, `str` or `os.PathLike`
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
        pipeline=stage,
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
    the stack it was made on (``stack._runs.astrometry``), so a run on one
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
    result on the stack ``stack`` names (``stack._runs.astrometry``), the
    stage is skipped with the reason ``needs astrometry on the current stack:
    ...``. A path that is not one of the target's stacks (a lone solved image)
    is skipped with ``needs a stack with current astrometry: ...``. The
    frames of the stack's camera and optic that the stack did not set aside
    are measured. The photometry summary is kept on the stack
    (``stack._runs.photometry``).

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
        The run. ``result.stack._runs.photometry`` holds its summary.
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
        The run. ``result.stack._runs.spectroscopy`` holds its summary.
    """
    path = _named_stack_path(stack)
    selection = resolve_processing_frames(
        target, config, stack_path=path if stack_entry_for_path(target, path) is not None else None
    )
    check = None
    if stack_entry_for_path(target, path) is not None:
        check = SpectroscopyCheck(target, path, config=config, storage=storage)
    return _run_stage(
        "spectroscopy",
        target,
        {"spectroscopy": {"path": path}},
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
        The run. Its stack's ``asteroids`` holds what was found.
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
