"""Purpose: Delete a target with its results, for `TargetCatalog.delete`.

Description: `delete_target` removes a target's record, its stacks and
pictures, and what the analysis stored for it: its stars, light curves and
spectra. It never removes a frame. The list of files is made from what the
stacking pipeline is known to write (`_result_files`), and then every file on
it is checked (`confirmed_delete.refuse_frames`); one frame on the list stops
the whole delete.

The files go first and the records last. So a delete that stops half way
still has its target, and the same call again removes the rest.
"""

import logging
import os
from collections.abc import Iterable
from typing import Any

from astrometricslib._internal.drivers.library_tables import TargetStarResults, resolve_spectrum_path
from astrometricslib.foundation.errors import ConflictError, NotFoundError
from astrometricslib.foundation.jobs.runner import current_job_id, registered_job
from astrometricslib.foundation.paths import existing_stack_path
from astrometricslib.foundation.storage import library_files
from astrometricslib.foundation.storage.mount import require_mounted_storage
from astrometricslib.models.delete_result import DeleteItem, DeleteResult
from astrometricslib.models.target import Target
from astrometricslib.pipelines.shared import target_records
from astrometricslib.pipelines.shared.confirmed_delete import (
    ask_or_continue,
    delete_files,
    refuse_frames,
)
from astrometricslib.pipelines.shared.previous_stack_path import PREVIOUS_STACK_FOLDER_NAME

logger = logging.getLogger(__name__)

__all__ = ["delete_target"]

_RESULT_FOLDERS = ("groups", "spectra", "_subsets")
"""The folders beside a stack that hold only what a pipeline made. A folder
whose name starts with `PREVIOUS_STACK_FOLDER_NAME` (the stack before the
current one, and its picture) is one too."""

_APERTURE_FILE_NAME = "quality_apertures.json"
"""The noise apertures the stacking pipeline keeps for a target."""

_PICTURE_ENDINGS = (".jpg", ".jpeg", ".png", "_processed.fits", "_color_preview.fits")
"""How the name of a stack's picture ends."""


def _stem(path: str) -> str:
    """Give a file's path without its extension.

    Returns
    -------
    stem : `str`
        The path. Every file a pipeline keeps with a stack starts with the
        stack's stem.
    """
    return os.path.splitext(os.path.normpath(path))[0]


def _is_result_folder(name: str) -> bool:
    """Say whether a folder beside a stack holds only pipeline results.

    Returns
    -------
    is_result_folder : `bool`
        `True` for the folders named in `_RESULT_FOLDERS` and the previous
        stack's folders.
    """
    return name in _RESULT_FOLDERS or name.startswith(PREVIOUS_STACK_FOLDER_NAME)


def _files_below(folder: str) -> list[str]:
    """List every file below a folder.

    Returns
    -------
    files : `list` [`str`]
        The paths. Empty when there is no such folder.
    """
    return [os.path.join(root, name) for root, _, names in os.walk(folder) for name in names]


def _result_files(
    target: Target, others: Iterable[Target], stacks_path: str, stars: TargetStarResults
) -> list[str]:
    """List the files the pipelines made for a target.

    Parameters
    ----------
    target : `Target`
        The target.
    others : `Iterable` [`Target`]
        The other targets. A renamed target keeps its files in the folder of
        its old name, so their files are left out.
    stacks_path : `str`
        The stacks folder.
    stars : `TargetStarResults`
        The spectrum files of this target and of the others.

    Returns
    -------
    files : `list` [`str`]
        The files that exist, sorted. A file with a name no pipeline gives is
        not listed, so it stays.
    """
    recorded = [existing_stack_path(stack.stacked_image, stacks_path) for stack in target.stacks]
    stacks = [os.path.normpath(path) for path in recorded if path]
    foreign_stacks = [
        existing_stack_path(stack.stacked_image, stacks_path) or stack.stacked_image
        for other in others
        for stack in other.stacks
    ]
    foreign_stems = [os.path.split(_stem(path)) for path in foreign_stacks]
    foreign_folders = {os.path.dirname(os.path.normpath(path)) for path in foreign_stacks}
    foreign_spectra = {
        os.path.normpath(resolve_spectrum_path(path, stacks_path)) for path in stars.other_spectrum_files
    }

    lights = os.path.join(os.path.normpath(stacks_path), "lights")
    stack_folders = {os.path.dirname(stack) for stack in stacks}
    own_folders = {os.path.join(lights, target.id)}
    own_folders |= {folder for folder in stack_folders if os.path.dirname(folder) == lights}
    found: set[str] = set(stacks)
    for own_folder in own_folders - foreign_folders:
        for entry in os.scandir(own_folder) if os.path.isdir(own_folder) else ():
            if entry.is_dir(follow_symlinks=False):
                if _is_result_folder(entry.name):
                    found.update(_files_below(entry.path))
            elif "_stacked" in entry.name.lower() or entry.name == _APERTURE_FILE_NAME:
                found.add(entry.path)
    for stack in stacks:
        stem = os.path.basename(_stem(stack))
        folder = os.path.dirname(stack)
        beside = [folder, *(e.path for e in os.scandir(folder) if e.is_dir() and _is_result_folder(e.name))]
        for place in beside:
            found.update(e.path for e in os.scandir(place) if e.is_file() and e.name.startswith(stem))
    found.update(resolve_spectrum_path(path, stacks_path) for _, path in stars.spectra if path)

    def is_foreign(path: str) -> bool:
        """Say whether a file belongs to another target.

        Returns
        -------
        is_foreign : `bool`
            `True` for a file kept with another target's stack or spectrum.
        """
        folder, name = os.path.split(path)
        return path in foreign_spectra or any(
            name.startswith(stem) and f"{folder}{os.sep}".startswith(f"{stack_folder}{os.sep}")
            for stack_folder, stem in foreign_stems
        )

    listed = {os.path.normpath(path) for path in found}
    return sorted(path for path in listed if os.path.isfile(path) and not is_foreign(path))


def _list_items(
    target: Target, files: list[str], stars: TargetStarResults, stacks_path: str
) -> list[DeleteItem]:
    """Describe everything that goes with a target.

    Parameters
    ----------
    target : `Target`
        The target.
    files : `list` [`str`]
        Its result files.
    stars : `TargetStarResults`
        What the stars lose.
    stacks_path : `str`
        The stacks folder.

    Returns
    -------
    items : `list` [`DeleteItem`]
        The target first, then its stacks, pictures, other stack files,
        stars, light curves and spectra.
    """
    stacks = {}
    for stack in target.stacks:
        path = existing_stack_path(stack.stacked_image, stacks_path)
        stacks[os.path.normpath(path) if path else stack.stacked_image] = None
    spectra = {
        os.path.normpath(resolve_spectrum_path(path, stacks_path)): star_id
        for star_id, path in stars.spectra
        if path
    }
    pictures, rest, loose_spectra = [], [], []
    for path in files:
        if path in stacks:
            continue
        if path in spectra or os.path.basename(os.path.dirname(path)) == "spectra":
            loose_spectra.append(path)
        elif path.lower().endswith(_PICTURE_ENDINGS):
            pictures.append(path)
        else:
            rest.append(path)
    return [
        DeleteItem(kind="target", name=target.id),
        *(DeleteItem(kind="stack", name=path) for path in stacks),
        *(DeleteItem(kind="picture", name=path) for path in pictures),
        *(DeleteItem(kind="stack file", name=path) for path in rest),
        *(DeleteItem(kind="star", name=star_id) for star_id in stars.star_ids),
        *(DeleteItem(kind="light curve", name=star_id) for star_id in stars.light_curve_star_ids),
        *(DeleteItem(kind="spectrum", name=path) for path in loose_spectra),
        *(DeleteItem(kind="spectrum", name=star_id) for star_id, path in stars.spectra if not path),
    ]


def _refuse_running_job(config: Any, target: Target) -> None:
    """Refuse to delete a target that a job is working on.

    Raises
    ------
    ConflictError
        If a job of the target is running, other than the one this call runs
        in.
    """
    from astrometricslib.pipelines.shared.job_history import query_jobs

    running = [
        job
        for job in query_jobs(config, target=target, active=True)
        if job.is_active and job.id != current_job_id()
    ]
    if running:
        raise ConflictError(
            f"A {running[0].job_type} job of {target.id!r} is running. Cancel it or wait for it to end.",
            details={"target": target.id, "job_id": running[0].id},
        )


def _remove_empty_folders(files: Iterable[str]) -> None:
    """Remove the folders that a delete left empty.

    Parameters
    ----------
    files : `Iterable` [`str`]
        The files that were deleted.
    """
    folders = {os.path.dirname(path) for path in files}
    folders |= {os.path.dirname(folder) for folder in folders if _is_result_folder(os.path.basename(folder))}
    for folder in sorted(folders, key=len, reverse=True):
        try:
            if os.path.isdir(folder) and not os.listdir(folder):
                library_files.delete_empty_folder(folder)
        except OSError:
            logger.debug("Left the folder %s.", folder, exc_info=True)


def delete_target(api: Any, target: Target, *, token: str | None = None) -> DeleteResult:
    """Delete a target with its stacks, pictures and analysis results.

    Parameters
    ----------
    api : `Any`
        The system that manages the targets.
    target : `Target`
        The target to delete.
    token : `str`, optional
        The token of the list this function gave before.

    Returns
    -------
    result : `DeleteResult`
        What was removed, or, for a target with results and no token, what
        would be. When a file could not be deleted, it is in ``failed`` and
        the target's records stay, so the same call can finish the work.

    Raises
    ------
    NotFoundError
        If the library does not hold the target.

    Notes
    -----
    `ConflictError` is raised, and nothing is deleted, when a file on the list
    is a frame, when a job of the target is running, and when ``token`` is not
    the one of the current list.
    """
    from astrometricslib.pipelines.shared.job_history import summarize_handle

    config, storage = api._config, api._catalog_access
    held = target_records.find_target(api, target.id)
    if held is None or held.id != target.id:
        raise NotFoundError(f"No target with id {target.id!r} in the library.", details={"target": target.id})
    _refuse_running_job(config, held)
    everyone = target_records.look_at_targets(api)
    stacks_path = str(config.get_stacks_path())
    # Files on a drive that is not attached must not count as gone.
    require_mounted_storage(stacks_path, config)
    stars = storage.list_target_star_results(held.id)
    files = _result_files(held, [other for other in everyone if other.id != held.id], stacks_path, stars)
    refuse_frames(files, {os.path.normpath(frame.path) for other in everyone for frame in other.frames})
    items = _list_items(held, files, stars, stacks_path)
    answer = ask_or_continue(items, files, token, ask=len(items) > 1)
    if answer is not None:
        return answer
    with registered_job(job_type="target", target_id=held.id) as job:
        deleted, failed = delete_files(files)
        _remove_empty_folders(deleted)
        if not failed:
            storage.delete_target_with_results(held.id)
            target_records.forget_target(api, held.id)
        job.info(
            f"Deleted {held.id}: {len(deleted)} files, {len(stars.star_ids)} stars. No frame was removed."
        )
    if failed:
        gone = set(deleted)
        items = [item for item in items if item.name in gone]
    return DeleteResult(
        outcome="deleted",
        items=items,
        failed=failed,
        job=summarize_handle(config, job, "target", held.id),
    )
