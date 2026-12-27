"""Purpose: Index, add and delete the frame files of targets.

Description: The parts of ``Astrometrics.targets.frames`` that need no
pipeline:

- `add_frame_files` brings new files into the library under a target: a file
  from outside the library is moved into the target's folder, a file already
  inside is only indexed. Every frame is then matched to its observatory
  configuration and the target is saved.
- `reindex_frame_records` reads one target's folder, or every target folder,
  again. `index_target` does it for one target inside another change.
- `delete_frames` deletes frame files, drops their records and clears their
  stored quality measurements. It is the only call that removes a frame file.

`frame_records` and `frames_by_target` read the frames a call was given, for
`stacking/frame_changes.py` too, and `night_text` writes a night as text.

The functions take the target catalog's state object (``catalog``), which
holds the settings (``_config``), the storage (``_catalog_access``) and the
targets held in memory, the way `target_records` does.
"""

import contextlib
import logging
import os
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from astrometricslib._internal.drivers.frame_check_store import file_key
from astrometricslib.foundation.errors import InvalidArgumentError, NotFoundError
from astrometricslib.foundation.jobs.runner import registered_job
from astrometricslib.foundation.storage.mount import require_mounted_storage
from astrometricslib.models.delete_result import DeleteItem, DeleteResult
from astrometricslib.models.observatory_configuration import ObservatoryConfiguration
from astrometricslib.models.page import Page
from astrometricslib.models.reindex_report import ReindexReport
from astrometricslib.models.target import FrameRecord, Target
from astrometricslib.pipelines.shared import target_records
from astrometricslib.pipelines.shared.confirmed_delete import ask_or_continue, delete_files, items_removed
from astrometricslib.pipelines.shared.frame_choice import frames_from_choice
from astrometricslib.pipelines.shared.job_history import summarize_handle
from astrometricslib.pipelines.shared.quality.kept_frame_checks import frame_check_store
from astrometricslib.pipelines.shared.set_aside_path import is_set_aside_path
from astrometricslib.utilities.frame_identity import frame_subject_id

logger = logging.getLogger(__name__)

__all__ = [
    "FRAME_JOB_TYPE",
    "add_frame_files",
    "delete_frames",
    "frame_records",
    "frames_by_target",
    "index_target",
    "night_text",
    "reindex_frame_records",
]

FRAME_JOB_TYPE = "frames"
"""The kind of job that adds, excludes, restores or deletes frames."""

FITS_SUFFIXES = (".fits", ".fit", ".fts")
"""File endings of a FITS frame."""


# The folders Ekos files frames under by their type. No telescope has such a
# name, so a frame below one has not been filed under a telescope yet.
_FRAME_TYPE_FOLDER_NAMES = frozenset({"light", "lights", "dark", "darks", "flat", "flats", "bias", "biases"})


def night_text(night: str | date | None) -> str | None:
    """Write an observing night as ``YYYY-MM-DD``.

    Parameters
    ----------
    night : `str`, `date` or `None`
        The night.

    Returns
    -------
    night : `str` or `None`
        The night as text, or `None`.
    """
    if night is None:
        return None
    return night.isoformat() if isinstance(night, date) else str(night).strip()


def _default_telescope_name(config: Any, configuration: ObservatoryConfiguration | None) -> str:
    """Choose the telescope folder new light frames are moved into.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings.
    configuration : `ObservatoryConfiguration` or `None`
        The equipment the caller named.

    Returns
    -------
    name : `str`
        The configuration's telescope, else the settings' telescope with the
        primary focal length, else the first telescope the settings list,
        else ``"Unknown"``.
    """
    if configuration is not None:
        return configuration.telescope.name
    telescopes = list(config.get_telescopes())
    primary = config.get_primary_focal_length_mm()
    if primary:
        for telescope in telescopes:
            if round(telescope.focal_length_mm) == round(primary):
                return telescope.name
    return telescopes[0].name if telescopes else "Unknown"


def _is_inside(path: str, folder: str) -> bool:
    """Say whether a path lies inside a folder.

    Parameters
    ----------
    path : `str`
        The path.
    folder : `str`
        The folder.

    Returns
    -------
    inside : `bool`
        `True` when ``path`` is the folder or below it.
    """
    real_path, real_folder = os.path.realpath(path), os.path.realpath(folder)
    return os.path.commonpath([real_path, real_folder]) == real_folder


def _is_sorted_light(path: str, frames_folder: str) -> bool:
    """Tell whether a light frame already lies in a telescope folder.

    A sorted frame is at ``lights/<target>/<telescope>/.../<file>``. A frame
    just copied from the telescope computer lies in its own layout, which
    has no telescope folder: the file directly in the target's folder, or
    under a folder named after the frame type, such as ``Light``.

    Parameters
    ----------
    path : `str`
        A FITS file.
    frames_folder : `str`
        The library's frames folder.

    Returns
    -------
    sorted_light : `bool`
        `True` when the file is in a telescope folder of a target.
    """
    lights = os.path.join(frames_folder, "lights")
    if not _is_inside(path, lights):
        return False
    parts = os.path.relpath(os.path.realpath(path), os.path.realpath(lights)).split(os.sep)
    return len(parts) >= 3 and parts[1].lower() not in _FRAME_TYPE_FOLDER_NAMES


def _fits_files(path: str) -> list[str]:
    """List the FITS files a path names: the file itself, or a folder's files.

    Parameters
    ----------
    path : `str`
        A FITS file or a folder.

    Returns
    -------
    files : `list` [`str`]
        The FITS files, sorted. Files in `_excluded` folders are left out.
    """
    if os.path.isfile(path):
        return [path] if path.lower().endswith(FITS_SUFFIXES) else []
    found = []
    for root, directories, files in os.walk(path):
        directories[:] = [name for name in directories if not name.startswith("_excluded")]
        found.extend(os.path.join(root, name) for name in files if name.lower().endswith(FITS_SUFFIXES))
    return sorted(found)


def add_frame_files(
    catalog: Any,
    target: Target,
    paths: Sequence[str | Path],
    *,
    configuration: ObservatoryConfiguration | None = None,
) -> Page[FrameRecord]:
    """Bring files into the library as frames of a target, and save it.

    A file (or folder) that is not yet where the library keeps light frames
    (``lights/<target>/<telescope>/<camera>``) is sorted into place: a light
    frame goes under the target, a dark, bias or flat frame to the
    calibration folders, and frames the stacker set aside are skipped. A
    file already in place is not moved. Every light frame
    that ends up under the target is indexed with what its header says, and
    each frame is matched to its observatory configuration.

    Parameters
    ----------
    catalog : `TargetCatalog`
        The target catalog's state.
    target : `Target`
        The target the light frames belong to.
    paths : `Sequence` [`str` or `Path`]
        FITS files, or folders to search.
    configuration : `ObservatoryConfiguration`, optional
        The equipment the frames were taken with. Its telescope names the
        library folder that light frames are moved into. Left out, the
        settings' main telescope.

    Returns
    -------
    frames : `Page` [`FrameRecord`]
        The frame records of the files added or updated, in the order found.

    Raises
    ------
    InvalidArgumentError
        If ``paths`` is a single string, or names a picture (``.jpg``,
        ``.png``, ``.tiff``) rather than a FITS frame.
    NotFoundError
        If a path does not exist.
    """
    from astrometricslib.pipelines.shared.frame_grouping import add_frame
    from astrometricslib.pipelines.shared.frame_scanning import classify_and_sort_fits_files

    if isinstance(paths, str | bytes):
        raise InvalidArgumentError("paths must be a list of paths, not one string.")
    config = catalog._config
    frames_folder = str(config.get_frames_path())
    to_index: list[str] = []
    to_move: list[str] = []
    for path in map(os.fspath, paths):
        if target_records.is_finished_picture(path):
            raise InvalidArgumentError(
                f"{path} is a picture, not a frame. A target shows the pictures made from its stacks.",
                details={"path": path},
            )
        if not os.path.exists(path):
            raise NotFoundError(f"File not found: {path}", details={"path": path})
        lights = os.path.join(frames_folder, "lights")
        if not _is_inside(path, lights):
            to_move.append(path)
            continue
        # A target's folder can hold both: frames filed long ago under a
        # telescope, which must never move again, and newly copied ones.
        for found in _fits_files(path):
            (to_index if _is_sorted_light(found, frames_folder) else to_move).append(found)
    if to_move:
        moved: list[str] = []
        classify_and_sort_fits_files(
            to_move, target.id, config, _default_telescope_name(config, configuration), moved
        )
        lights = os.path.join(frames_folder, "lights")
        to_index.extend(path for path in moved if _is_inside(path, lights))
    with target_records.editing(catalog, target.id):
        records = [add_frame(target, path) for path in dict.fromkeys(to_index)]
        target_records.assign_configurations(catalog, target)
        target_records.mark_touched(catalog, target.id)
        target_records.save_targets(catalog)
    by_path = {frame.path: frame for frame in target.frames}
    return Page.of([by_path.get(record.path, record) for record in records])


def reindex_frame_records(
    catalog: Any, target: Target | None = None, *, prune_missing: bool = False
) -> ReindexReport:
    """Read the frames folder again and index what changed, then save.

    With a target, the folders named after it are read: new frames are added,
    and the header of each listed frame whose file changed is read again.
    Without one, every target folder under the frames folder's ``lights``
    folder is read, and a target is created for each folder that has none. The
    job's progress then counts the target folders. No frame is measured.

    Parameters
    ----------
    catalog : `TargetCatalog`
        The target catalog's state.
    target : `Target`, optional
        The target. Left out, every target folder.
    prune_missing : `bool`, optional
        Also drop the records of files that no longer exist. Refused while the
        drive with the frames is not attached.

    Returns
    -------
    report : `ReindexReport`
        The frames added, read again and dropped, by path.
    """
    config = catalog._config
    if prune_missing:
        require_mounted_storage(config.get_frames_path(), config)
    job_target = target.id if target is not None else "global"
    changes = _FrameChanges()
    with registered_job(job_type="reindex", target_id=job_target) as job:
        if target is not None:
            changes.include(index_target(catalog, target, prune_missing))
        else:
            _index_every_folder(catalog, prune_missing, job, changes)
    return ReindexReport(
        added=sorted(changes.added),
        updated=sorted(changes.updated),
        removed=sorted(changes.removed),
        job=summarize_handle(config, job, "reindex", job_target),
    )


@dataclass
class _FrameChanges:
    """The frame paths a reindex added, read again and dropped.

    Attributes
    ----------
    added, updated, removed : `list` [`str`]
        The paths.
    """

    added: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)

    def include(self, other: _FrameChanges) -> None:
        """Take in the changes of one target.

        Parameters
        ----------
        other : `_FrameChanges`
            The changes.
        """
        self.added += other.added
        self.updated += other.updated
        self.removed += other.removed


def _index_every_folder(catalog: Any, prune_missing: bool, job: Any, changes: _FrameChanges) -> None:
    """Read every target folder again.

    Parameters
    ----------
    catalog : `TargetCatalog`
        The target catalog's state.
    prune_missing : `bool`
        Also drop the records of files that no longer exist.
    job : `JobHandle`
        The job, whose progress counts the folders.
    changes : `_FrameChanges`
        Receives what changed.
    """
    lights_path = os.path.join(str(catalog._config.get_frames_path()), "lights")
    folders = (
        sorted(
            name
            for name in os.listdir(lights_path)
            if os.path.isdir(os.path.join(lights_path, name)) and name != "test_write"
        )
        if os.path.isdir(lights_path)
        else []
    )
    for index, folder in enumerate(folders):
        job.report_count(index, len(folders), f"Indexing target {index + 1}/{len(folders)}: {folder}")
        existing = target_records.get_target(catalog, folder)
        resolved = existing or target_records.create_target(catalog, folder)
        if existing is None:
            changes.added += [frame.path for frame in resolved.frames]
        # Saved one target at a time, so an interrupted run keeps the
        # targets it already finished.
        changes.include(index_target(catalog, resolved, prune_missing))


def index_target(catalog: Any, target: Target, prune_missing: bool = False) -> _FrameChanges:
    """Read one target's folders again, match the configurations and save.

    Parameters
    ----------
    catalog : `TargetCatalog`
        The target catalog's state.
    target : `Target`
        The target.
    prune_missing : `bool`, optional
        Also drop the records of files that no longer exist.

    Returns
    -------
    changes : `_FrameChanges`
        What changed.
    """
    with target_records.editing(catalog, target.id):
        before = {frame.path for frame in target.frames}
        updated = target_records.reindex_frames(
            target, prune_missing=prune_missing, catalog_access=catalog._catalog_access, refresh_headers=True
        )
        target_records.assign_configurations(catalog, target)
        target_records.mark_touched(catalog, target.id)
        target_records.save_targets(catalog)
    after = {frame.path for frame in target.frames}
    return _FrameChanges(added=list(after - before), updated=updated, removed=list(before - after))


def frame_records(frames: Any) -> list[FrameRecord]:
    """Read the frames of a call that changes frames.

    Parameters
    ----------
    frames : `Page` or `Sequence` [`FrameRecord`]
        The frame records. A page that was cut short is refused.

    Returns
    -------
    records : `list` [`FrameRecord`]
        The records, each path once.

    Raises
    ------
    InvalidArgumentError
        If something else is given, such as a path.
    """
    records = frames_from_choice(frames) if isinstance(frames, Page) else frames
    if isinstance(records, str | bytes) or not isinstance(records, Sequence):
        raise InvalidArgumentError("frames must be a list of frame records.")
    if not all(isinstance(record, FrameRecord) for record in records):
        raise InvalidArgumentError(
            "Pass the frame records themselves, as targets.frames.query gives them, not their paths."
        )
    return list({record.path: record for record in records}.values())


def frames_by_target(catalog: Any, frames: Sequence[FrameRecord]) -> list[tuple[Target, list[FrameRecord]]]:
    """Group frames by the target they belong to.

    Parameters
    ----------
    catalog : `TargetCatalog`
        The target catalog's state.
    frames : `Sequence` [`FrameRecord`]
        The frames.

    Returns
    -------
    groups : `list` [`tuple` [`Target`, `list` [`FrameRecord`]]]
        Each target the library holds, with its frames.

    Raises
    ------
    NotFoundError
        If a frame names no target of the library.
    """
    groups: dict[str, list[FrameRecord]] = {}
    for frame in frames:
        groups.setdefault(frame.target_id, []).append(frame)
    found = []
    for target_id, records in groups.items():
        owner = target_records.find_target(catalog, target_id) if target_id else None
        if owner is None:
            raise NotFoundError(
                f"{records[0].path} belongs to no target of the library.", details={"target": target_id}
            )
        found.append((owner, records))
    return found


def _check_belongs(catalog: Any, target: Target, frames: Sequence[FrameRecord]) -> None:
    """Refuse to delete a file that is not a frame of its target.

    Raises
    ------
    InvalidArgumentError
        If a file exists that the target neither uses nor has set aside.
    """
    used = {frame.path for frame in target.frames}
    lights = os.path.join(str(catalog._config.get_frames_path()), "lights")
    for frame in frames:
        if frame.path in used or not os.path.exists(frame.path):
            continue
        if not (is_set_aside_path(frame.path) and _is_inside(frame.path, lights)):
            raise InvalidArgumentError(
                f"{frame.path} is not a frame of {target.id!r}.", details={"path": frame.path}
            )


def delete_frames(catalog: Any, frames: Any, *, token: str | None = None) -> DeleteResult:
    """Delete frame files, drop their records and clear their measurements.

    Parameters
    ----------
    catalog : `TargetCatalog`
        The target catalog's state.
    frames : `Page` or `Sequence` [`FrameRecord`]
        The frames, used or excluded.
    token : `str`, optional
        The token of the list this function gave before.

    Returns
    -------
    result : `DeleteResult`
        The list with its token, or, with the token, what was deleted. A file
        that is already gone counts as deleted.

    Notes
    -----
    `ConflictError` is raised, and nothing is deleted, when ``token`` is not
    the one of the current list. The errors of `frame_records`,
    `frames_by_target` and `_check_belongs` pass through.
    """
    from astrometricslib._internal.drivers.quality_store import QualityStore, quality_database_path

    config = catalog._config
    records = frame_records(frames)
    if not records:
        return DeleteResult(outcome="deleted")
    owners = frames_by_target(catalog, records)
    # Files on a drive that is not attached must not count as gone.
    require_mounted_storage(config.get_frames_path(), config)
    for owner, chosen in owners:
        _check_belongs(catalog, owner, chosen)
    paths = [record.path for record in records]
    items = [DeleteItem(kind="frame", name=path) for path in paths]
    answer = ask_or_continue(items, paths, token, ask=True)
    if answer is not None:
        return answer
    job_target = owners[0][0].id if len(owners) == 1 else "global"
    with registered_job(job_type=FRAME_JOB_TYPE, target_id=job_target) as job:
        # Named while the files still exist: what was measured from them goes
        # with them.
        keys = {}
        for path in paths:
            with contextlib.suppress(OSError):
                keys[path] = file_key(path)
        deleted, failed = delete_files(paths)
        frame_check_store(config).forget([keys[path] for path in deleted if path in keys])
        gone = set(deleted)
        subject_ids = []
        with target_records.editing(catalog, *(owner.id for owner, _chosen in owners)):
            for owner, chosen in owners:
                owner.frames = [frame for frame in owner.frames if frame.path not in gone]
                target_records.mark_touched(catalog, owner.id)
                for frame in chosen:
                    if frame.path in gone:
                        first_path = frame.exclusion.original_path if frame.exclusion else None
                        subject_ids.append(frame_subject_id(first_path or frame.path, owner.id))
            target_records.save_targets(catalog)
        QualityStore(quality_database_path(config)).delete_frame_measurements(subject_ids)
        job.info(f"Deleted {len(deleted)} frame file(s).")
    return DeleteResult(
        outcome="deleted",
        items=items_removed(items, failed),
        failed=failed,
        job=summarize_handle(config, job, FRAME_JOB_TYPE, job_target),
    )
