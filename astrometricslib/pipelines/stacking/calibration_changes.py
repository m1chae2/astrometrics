"""Purpose: The calls that change the library of calibration frames.

Description: The owners of the `CalibrationFrames` calls that write:

- `add_calibration_frames` moves new dark, bias and flat files into the
  calibration folders, indexes and measures them.
- `reindex_calibration_frames` reads the folders again and measures what is
  new or changed.
- `delete_calibration_frames` deletes chosen files, after it has listed them.
  It is the only call that removes a calibration frame.
- `restore_calibration_frames` uses a dark again that the defect check left
  out. The file never moved, so only the index changes.

A dark or bias is measured by itself, and flats set by set. The numbers are
stored, so a query of the sets opens no file.
"""

import logging
import os
from collections.abc import Collection, Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from astrometricslib._internal.drivers.calibration_library import CalibrationLibrary
from astrometricslib.foundation.arguments import check_choice
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.foundation.errors import InvalidArgumentError, NotFoundError
from astrometricslib.foundation.jobs.runner import JobHandle, current_job_id, registered_job
from astrometricslib.foundation.run_abandonment import RunAbandonedError, raise_if_abandoned
from astrometricslib.foundation.storage.mount import require_mounted_storage
from astrometricslib.models.calibration_inventory import CalibrationFrame, FlatSetAssessment
from astrometricslib.models.delete_result import DeleteItem, DeleteResult
from astrometricslib.models.observatory_configuration import ObservatoryConfiguration
from astrometricslib.models.page import Page
from astrometricslib.models.reindex_report import ReindexReport
from astrometricslib.pipelines.shared.confirmed_delete import ask_or_continue, delete_files, items_removed
from astrometricslib.pipelines.shared.equipment import active_telescope_name
from astrometricslib.pipelines.shared.frame_scanning import file_state_matches
from astrometricslib.pipelines.shared.job_history import summarize_handle
from astrometricslib.pipelines.shared.quality.calibration_frame_measurement import calibration_subject_id
from astrometricslib.pipelines.shared.target_frames import FRAME_JOB_TYPE
from astrometricslib.pipelines.stacking.calibration_catalog import (
    CALIBRATION_KINDS,
    calibration_frames,
    stored_flat_assessment,
)
from astrometricslib.pipelines.stacking.calibration_measurement_run import measure_calibration_frames
from astrometricslib.pipelines.stacking.dark_defect_run import (
    DEFECT_STAMP_PREFIX,
    measure_dark_defects_in_library,
)
from astrometricslib.pipelines.stacking.pre_processing.flat_calibration import assess_flats, assessment_basis

logger = logging.getLogger(__name__)

__all__ = [
    "add_calibration_frames",
    "delete_calibration_frames",
    "measure_flat_sets",
    "reindex_calibration_frames",
    "restore_calibration_frames",
]

JOB_TARGET = "calibration"
"""What the jobs of these calls say they worked on."""


def _paths_of(library: CalibrationLibrary, kind: str) -> set[str]:
    """List the files the index holds of one kind.

    Parameters
    ----------
    library : `CalibrationLibrary`
        The library of calibration frames.
    kind : {"dark", "bias", "flat"}
        The kind.

    Returns
    -------
    paths : `set` [`str`]
        The files.
    """
    return {frame.path for frame in calibration_frames(library, None, kind)}


def _read_folders(
    library: CalibrationLibrary, kinds: Sequence[str], prune_missing: bool
) -> tuple[dict[str, set[str]], set[str]]:
    """Read the calibration folders again, index what changed and save it.

    Parameters
    ----------
    library : `CalibrationLibrary`
        The library of calibration frames.
    kinds : `Sequence` [`str`]
        The kinds to read.
    prune_missing : `bool`
        Drop the entries whose files no longer exist.

    Returns
    -------
    added : `dict` [`str`, `set` [`str`]]
        The new files of each kind.
    removed : `set` [`str`]
        The files that are no longer listed.
    """
    added: dict[str, set[str]] = {}
    removed: set[str] = set()
    with library._folder_lock:
        for kind in kinds:
            before = _paths_of(library, kind)
            getattr(library, f"refresh_{kind}_frames")(prune_missing=prune_missing)
            after = _paths_of(library, kind)
            added[kind] = after - before
            removed |= before - after
        library.save_library()
    return added, removed


def add_calibration_frames(
    library: CalibrationLibrary,
    config: AppConfiguration,
    paths: Sequence[str | os.PathLike[str]],
    *,
    configuration: ObservatoryConfiguration | None = None,
) -> Page[CalibrationFrame]:
    """Move new dark, bias and flat files into the library and measure them.

    Each path is a folder to search or a single FITS file. A file is sorted
    by its header into the calibration folders. A light frame is left where
    it is: `targets.frames.add` moves those. Files are moved, not copied. A
    file that cannot be read stays where it is, and so does one whose name is
    taken by another frame. Then every kind is read again and the sets that
    gained frames are measured.

    Parameters
    ----------
    library : `CalibrationLibrary`
        The library of calibration frames.
    config : `AppConfiguration`
        The settings.
    paths : `Sequence` [`str` or `Path`]
        Folders to search, or FITS files.
    configuration : `ObservatoryConfiguration`, optional
        The equipment the frames were taken with. Its telescope names the
        library folder of a flat. `None` uses the active telescope of the
        settings.

    Returns
    -------
    frames : `Page` [`CalibrationFrame`]
        The frames the library gained.

    Raises
    ------
    InvalidArgumentError
        If ``paths`` is one string.
    NotFoundError
        If a path does not exist.
    RunAbandonedError
        If the job was cancelled. The frames added so far stay.
    """
    from astrometricslib.pipelines.shared.frame_scanning import classify_and_sort_fits_files

    if isinstance(paths, str | bytes):
        raise InvalidArgumentError("paths must be a list of paths, not one string.")
    sources = [os.fspath(path) for path in paths]
    for source in sources:
        if not os.path.exists(source):
            raise NotFoundError(f"File not found: {source}", details={"path": source})
    if configuration is not None:
        telescope = configuration.telescope.name
    else:
        telescope = active_telescope_name(config) or "Unknown"
    with registered_job(job_type=FRAME_JOB_TYPE, target_id=JOB_TARGET) as job:
        classify_and_sort_fits_files(sources, "", config, telescope)
        added, _ = _read_folders(library, CALIBRATION_KINDS, prune_missing=False)
        kinds = [kind for kind in CALIBRATION_KINDS if added[kind]]
        paths_added = set().union(*added.values())
        if kinds:
            job.info(f"Added {len(paths_added)} calibration frame(s) to the library. Measuring them.")
            try:
                _measure(library, config, kinds, job, sets_with=paths_added)
            except RunAbandonedError:
                raise
            except Exception:  # the frames are in the library, so a failed measurement must not fail the add
                logger.exception("The new calibration frames are in the library but could not be measured.")
    return Page.of([frame for frame in calibration_frames(library, config) if frame.path in paths_added])


def reindex_calibration_frames(
    library: CalibrationLibrary,
    config: AppConfiguration,
    kind: str | None = None,
    *,
    prune_missing: bool = False,
) -> ReindexReport:
    """Read the calibration folders again and measure what is new or changed.

    Parameters
    ----------
    library : `CalibrationLibrary`
        The library of calibration frames.
    config : `AppConfiguration`
        The settings.
    kind : {"dark", "bias", "flat"}, optional
        Only this kind. `None` reads all three.
    prune_missing : `bool`, optional
        Also drop the entries of files that no longer exist. Refused while the
        drive with the frames is not attached. No file is ever removed.

    Returns
    -------
    report : `ReindexReport`
        The files added, measured (when they were already listed) and dropped.

    Notes
    -----
    Raises `InvalidArgumentError` if the kind is unknown.
    """
    if kind is not None:
        check_choice("kind", kind, CALIBRATION_KINDS)
    if prune_missing:
        require_mounted_storage(config.get_frames_path(), config)
    kinds = CALIBRATION_KINDS if kind is None else (kind,)
    with registered_job(job_type="reindex", target_id=JOB_TARGET) as job:
        added, removed = _read_folders(library, kinds, prune_missing)
        paths_added = set().union(*added.values())
        measured = _measure(library, config, kinds, job)
        job.info(
            f"Calibration frames: {len(paths_added)} new, {len(measured)} measured, "
            f"{len(removed)} no longer there."
        )
    return ReindexReport(
        added=sorted(paths_added),
        updated=sorted(measured - paths_added),
        removed=sorted(removed),
        job=summarize_handle(config, job, "reindex", JOB_TARGET),
    )


def _measure(
    library: CalibrationLibrary,
    config: AppConfiguration,
    kinds: Sequence[str],
    job: JobHandle,
    *,
    sets_with: Collection[str] | None = None,
) -> set[str]:
    """Measure the new or changed frames of some kinds, and store the numbers.

    A dark or bias is read once and its level, noise and so on go to the
    quality store. The defects of each dark are then measured against its own
    set. A flat set is measured as a whole. A frame whose file has not changed
    since it was measured is skipped. No frame is changed, moved or deleted.

    Parameters
    ----------
    library : `CalibrationLibrary`
        The library of calibration frames.
    config : `AppConfiguration`
        The settings.
    kinds : `Sequence` [`str`]
        The kinds to measure.
    job : `JobHandle`
        The job, which receives the progress and what went wrong.
    sets_with : `Collection` [`str`], optional
        Only the sets that hold one of these files. `None` looks at every set.

    Returns
    -------
    measured : `set` [`str`]
        The frames measured.
    """
    from astrometricslib._internal.drivers.quality_store import QualityStore, quality_database_path

    def report_progress(done: int, total: int) -> None:
        """Tell the job how far the run is."""
        job.stage(int(100 * done / max(total, 1)), f"Measured {done} of {total} calibration frames")

    def report_defects(done: int, total: int) -> None:
        """Tell the job how far the comparison of the darks is."""
        job.stage(int(100 * done / max(total, 1)), f"Compared {done} of {total} darks with their set")

    measured: set[str] = set()
    run_id = job.job_id or f"calibration-measure-{uuid4().hex}"
    facts = {
        "run_id": run_id,
        "job_id": job.job_id or current_job_id(),
        "measured_at": datetime.now(UTC),
    }
    with library._measuring_lock:
        single_kinds = tuple(kind for kind in kinds if kind != "flat")
        if single_kinds:
            summary = measure_calibration_frames(
                library,
                QualityStore(quality_database_path(config)),
                config,
                kinds=single_kinds,
                sets_with=sets_with,
                progress=report_progress,
                **facts,
            )
            measured.update(summary.measured_paths)
            for note in summary.notes:
                logger.warning("A calibration frame was not measured: %s", note)
        if "dark" in kinds:
            # The defects of a dark show against the frames of its own set,
            # so they are measured after the frame numbers.
            defects = measure_dark_defects_in_library(
                library,
                QualityStore(quality_database_path(config)),
                config,
                sets_with=sets_with,
                progress=report_defects,
                **facts,
            )
            if defects.measured_count or defects.warned_count or defects.omitted_count:
                job.info(
                    f"Dark defects: {defects.measured_count} dark frame(s) measured against their set, "
                    f"{defects.warned_count} kept with a warning and {defects.omitted_count} left out "
                    "of the master."
                )
            for note in defects.notes:
                logger.info("Dark defects: %s", note)
        if "flat" in kinds:
            measured |= measure_flat_sets(library, job, sets_with=sets_with)
    return measured


def measure_flat_sets(
    library: CalibrationLibrary, job: JobHandle | None = None, *, sets_with: Collection[str] | None = None
) -> set[str]:
    """Measure the flat sets that are new or changed, and store the numbers.

    The measurement is the check the stacker runs (`assess_flats`). The
    numbers go to the calibration index, with the size and time of each file,
    and are kept until a file, a limit or the camera profile changes.

    Parameters
    ----------
    library : `CalibrationLibrary`
        The library of calibration frames.
    job : `JobHandle`, optional
        The job, which receives the progress.
    sets_with : `Collection` [`str`], optional
        Only the sets that hold one of these files. `None` looks at every set.

    Returns
    -------
    measured : `set` [`str`]
        The files of the sets that were measured.
    """
    groups = library.list_flat_groups(validate_paths=False)
    measured: set[str] = set()
    pending = [
        group
        for group in groups
        if (sets_with is None or any(path in sets_with for path in group.paths))
        and not _flat_set_is_current(library, group)
    ]
    for index, group in enumerate(pending):
        raise_if_abandoned()
        if job is not None:
            job.report_count(index, len(pending), f"Measuring flat set {index + 1} of {len(pending)}")
        # The file states are taken before the pixels are read, so a file
        # that changes during the measurement still reads as changed.
        states = {path: _file_state(path) for path in group.paths}
        found = assess_flats(group.paths, camera=group.camera)
        assessment = FlatSetAssessment(
            telescope=group.telescope,
            camera=group.camera,
            filter=group.filter,
            gain=group.gain,
            offset=group.offset,
            binning=group.binning,
            frame_count=found.frame_count,
            level_fraction=found.level_fraction,
            noise_fraction=found.noise_fraction,
            smoothing_sigma_pixels=found.smoothing_sigma_pixels,
            passes=not found.issues,
            issues=list(found.issues),
        )
        library.flat_measurements[group.key] = {
            "assessment": assessment.model_dump(mode="json"),
            "basis": assessment_basis(group.camera),
            "frames": states,
        }
        measured.update(group.paths)
        library.save_library()
    listed = {group.key for group in groups}
    for key in [key for key in library.flat_measurements if key not in listed]:
        del library.flat_measurements[key]
    return measured


def _file_state(path: str) -> list[int] | None:
    """Read a file's size and last-change time.

    Parameters
    ----------
    path : `str`
        The file.

    Returns
    -------
    state : `list` [`int`] or `None`
        The size in bytes and the time in nanoseconds, or `None` when the file
        cannot be read.
    """
    try:
        status = os.stat(path)
    except OSError:
        return None
    return [status.st_size, status.st_mtime_ns]


def _flat_set_is_current(library: CalibrationLibrary, group: Any) -> bool:
    """Say whether the stored numbers of a flat set still hold.

    Parameters
    ----------
    library : `CalibrationLibrary`
        The library of calibration frames.
    group : `FlatGroup`
        The set.

    Returns
    -------
    current : `bool`
        `True` when the set, its files, the limits and the camera profile are
        the same as when it was measured.
    """
    if stored_flat_assessment(library, group)[0] is None:
        return False
    states = library.flat_measurements[group.key]["frames"]
    for path in group.paths:
        try:
            status = os.stat(path)
        except OSError:
            return False
        if not file_state_matches(status, *(states[path] or (None, None))):
            return False
    return True


def _frame_records(frames: Any) -> list[CalibrationFrame]:
    """Read the frames of a call that changes calibration frames.

    Parameters
    ----------
    frames : `Page` or `Sequence` [`CalibrationFrame`]
        The records. A page that was cut short is refused.

    Returns
    -------
    records : `list` [`CalibrationFrame`]
        The records, each path once.

    Raises
    ------
    InvalidArgumentError
        If something else is given, such as a path or a light frame.
    """
    if isinstance(frames, Page):
        if frames.next_offset is not None:
            raise InvalidArgumentError(
                f"This page holds {len(frames)} of {frames.total} frames. Ask for every frame, with no limit."
            )
        frames = list(frames)
    if isinstance(frames, str | bytes) or not isinstance(frames, Sequence):
        raise InvalidArgumentError("frames must be a list of calibration frame records.")
    if not all(isinstance(record, CalibrationFrame) for record in frames):
        raise InvalidArgumentError(
            "Pass the frame records themselves, as calibration.frames.query gives them, not their paths."
        )
    return list({record.path: record for record in frames}.values())


def delete_calibration_frames(
    library: CalibrationLibrary, config: AppConfiguration, frames: Any, *, token: str | None = None
) -> DeleteResult:
    """Delete calibration files, their index entries and their numbers.

    Parameters
    ----------
    library : `CalibrationLibrary`
        The library of calibration frames.
    config : `AppConfiguration`
        The settings.
    frames : `Page` or `Sequence` [`CalibrationFrame`]
        The frames, included or excluded.
    token : `str`, optional
        The token of the list this function gave before.

    Returns
    -------
    result : `DeleteResult`
        The list with its token, or, with the token, what was deleted. A file
        that is already gone counts as deleted.

    Raises
    ------
    InvalidArgumentError
        If a file exists that the calibration library does not list.

    Notes
    -----
    `ConflictError` is raised, and nothing is deleted, when ``token`` is not
    the one of the current list.
    """
    from astrometricslib._internal.drivers.quality_store import QualityStore, quality_database_path

    records = _frame_records(frames)
    if not records:
        return DeleteResult(outcome="deleted")
    # Files on a drive that is not attached must not count as gone.
    require_mounted_storage(config.get_frames_path(), config)
    listed = {frame.path: frame.kind for frame in calibration_frames(library, config)}
    for record in records:
        if listed.get(record.path) != record.kind and os.path.exists(record.path):
            raise InvalidArgumentError(
                f"{record.path} is not a {record.kind} frame of the calibration library.",
                details={"path": record.path},
            )
    paths = [record.path for record in records]
    items = [DeleteItem(kind="frame", name=path) for path in paths]
    answer = ask_or_continue(items, paths, token, ask=True)
    if answer is not None:
        return answer
    with registered_job(job_type=FRAME_JOB_TYPE, target_id=JOB_TARGET) as job:
        deleted, failed = delete_files(paths)
        gone = set(deleted)
        subject_ids = [
            calibration_subject_id(record.path, record.kind)
            for record in records
            if record.path in gone and record.kind != "flat"
        ]
        library.forget_frames(
            deleted, [*subject_ids, *(DEFECT_STAMP_PREFIX + subject_id for subject_id in subject_ids)]
        )
        library.save_library()
        QualityStore(quality_database_path(config)).delete_frame_measurements(subject_ids)
        job.info(f"Deleted {len(deleted)} calibration frame file(s).")
    return DeleteResult(
        outcome="deleted",
        items=items_removed(items, failed),
        failed=failed,
        job=summarize_handle(config, job, FRAME_JOB_TYPE, JOB_TARGET),
    )


def restore_calibration_frames(
    library: CalibrationLibrary, config: AppConfiguration, frames: Any
) -> Page[CalibrationFrame]:
    """Use darks again that the defect check left out, for good.

    Parameters
    ----------
    library : `CalibrationLibrary`
        The library of calibration frames.
    config : `AppConfiguration`
        The settings.
    frames : `Page` or `Sequence` [`CalibrationFrame`]
        Excluded frames, as ``frames.query(status="excluded")`` gives them.

    Returns
    -------
    restored : `Page` [`CalibrationFrame`]
        The records of the frames, now included.

    Raises
    ------
    NotFoundError
        If a frame is not an excluded frame of the library. Nothing changes
        then.
    """
    records = _frame_records(frames)
    if not records:
        return Page.of([])
    excluded = {frame.path for frame in calibration_frames(library, config) if frame.status == "excluded"}
    for record in records:
        if record.path not in excluded:
            raise NotFoundError(
                f"{record.path} is not an excluded calibration frame.", details={"path": record.path}
            )
    chosen = {record.path for record in records}
    with registered_job(job_type=FRAME_JOB_TYPE, target_id=JOB_TARGET) as job:
        library.keep_darks(chosen)
        library.save_library()
        job.info(f"Put back {len(chosen)} dark frame(s). Every later stack may use them.")
    return Page.of([frame for frame in calibration_frames(library, config) if frame.path in chosen])
