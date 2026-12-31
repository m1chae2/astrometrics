"""Purpose: The work behind `observatory.remote`: list, check and copy.

Description: These functions are the owners of the `observatory.remote`
methods. They choose what to list or copy and hand the work to
`remote_transfer_tasks` and `ekos_log_ingestion`.
Progress goes to the job the call runs in: a copy run outside any job
records a ``remote_sync`` job of its own, and a caller that wants the
progress in its own job row runs the call inside
``astrometricslib.jobs.running_as_job``. Copying adds files and records and
never deletes one. After a copy, each night of new frames gets an observation
(`wayfindinglib.shared.observation_reading`).
"""

from __future__ import annotations

import logging
import sqlite3
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from astrometricslib.arguments import Page
from astrometricslib.exceptions import (
    AstrometricsError,
    ConfigurationError,
    ExternalServiceError,
    InvalidArgumentError,
    NotFoundError,
)
from astrometricslib.jobs import get_current_job, registered_job
from wayfindinglib.data_access import plan_store
from wayfindinglib.models.control_status import RemoteStatus
from wayfindinglib.models.session.control_results import (
    FrameDownloadResult,
    LogDownloadResult,
    RemoteFile,
)
from wayfindinglib.observatory.control import remote_transfer_tasks as tasks
from wayfindinglib.shared.observation_reading import record_captured_observations

if TYPE_CHECKING:
    from collections.abc import Iterable

    from astrometricslib import Target
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = [
    "FOLDER_KINDS",
    "download_frames",
    "download_logs",
    "query_files",
    "query_folders",
    "read_remote_status",
]

logger = logging.getLogger(__name__)

UNREACHABLE = "The observatory computer is not reachable."
"""The message of the status an unreachable observatory computer gives."""

FOLDER_KINDS = ("imaging", "calibration", "unassociated", "all")
"""The kinds of folder `query_folders` lists: target folders, Bias, Dark and
Flat folders, folders that match no library target, and every folder."""


def read_remote_status(context: ControlContext) -> RemoteStatus:
    """Say whether the observatory computer can be reached.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the remote transfer driver.

    Returns
    -------
    status : `RemoteStatus`
        A computer that is switched off is a status, so nothing is raised.
    """
    reachable = bool(tasks.check_remote_connection(context))
    return RemoteStatus(
        reachable=reachable,
        reason="" if reachable else UNREACHABLE,
        clock_difference_s=_clock_difference_s(context) if reachable else None,
    )


def _clock_difference_s(context: ControlContext) -> float | None:
    """Say how far the telescope computer's clock is from this computer's.

    Returns
    -------
    difference_s : `float` or `None`
        Its time minus this one's, 0 within the time the reading took, or
        `None` when it does not say.
    """
    before = time.time()
    try:
        answer = context.remote_transfer_driver.run_remote_command("date +%s")
    except (ExternalServiceError, ConfigurationError, OSError) as error:
        logger.debug("The telescope computer did not say its time: %s", error)
        return None
    after = time.time()
    if not isinstance(answer, str) or not answer.strip().isdigit():
        return None
    there = float(answer.strip())
    return min(there - before, 0.0) + max(there - after, 0.0)


def query_folders(context: ControlContext, kind: str = "imaging", text: str | None = None) -> Page[str]:
    """List folders on the observatory computer.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the remote listing and the target catalog.
    kind : `str`, optional
        One of `FOLDER_KINDS`.
    text : `str`, optional
        Keep only the folder this name refers to, matched the way a copy
        matches it (ignoring case and spaces, so ``"M 42"`` finds
        ``"M_42"``).

    Returns
    -------
    folders : `Page` [`str`]
        The folder names. Empty when the computer cannot be reached.

    Raises
    ------
    InvalidArgumentError
        If `kind` is not one of `FOLDER_KINDS`.
    """
    listings = {
        "imaging": tasks.list_remote_target_folders,
        "calibration": tasks.list_remote_calibration_folders,
        "unassociated": tasks.discover_unassociated_remote_targets,
        "all": tasks.list_remote_targets,
    }
    if kind not in listings:
        raise InvalidArgumentError(f"kind must be one of: {', '.join(FOLDER_KINDS)}.")
    folders = listings[kind](context)
    if text is not None:
        match = tasks.matching_remote_folder(context, text, folders)
        folders = [match] if match is not None else []
    return Page.of(folders)


def query_files(context: ControlContext, folder: str) -> Page[RemoteFile]:
    """List the FITS files in one folder on the observatory computer.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the remote listing.
    folder : `str`
        The folder, matched the way a copy matches it, so a made-up name
        never reaches the remote shell.

    Returns
    -------
    files : `Page` [`RemoteFile`]
        Each file's path inside the folder and its size in bytes.

    Raises
    ------
    NotFoundError
        If `folder` matches no folder on the observatory computer.
    ExternalServiceError
        If no folder matches because the computer cannot be reached.
    """
    match = tasks.matching_remote_folder(context, folder, tasks.list_remote_targets(context))
    if match is None:
        if not tasks.check_remote_connection(context):
            raise ExternalServiceError(UNREACHABLE, report="status", log_level="INFO")
        raise NotFoundError(f"No folder named {folder!r} on the observatory computer.")
    files = tasks.list_remote_files_with_sizes(context, match)
    return Page.of([RemoteFile(path=path, size_bytes=size) for path, size in files])


def _sync_folder(
    context: ControlContext, folder: str, files: list[str] | None, dry_run: bool, force: bool
) -> dict[str, Any]:
    """Copy or plan one target's or calibration folder's frames.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the drivers and the library.
    folder : `str`
        The target id, or ``Bias``, ``Dark`` or ``Flat``.
    files : `list` [`str`] or `None`
        Remote file paths to copy, or `None` for every new file.
    dry_run : `bool`
        Only report the plan.
    force : `bool`
        Copy every file, even those already held.

    Returns
    -------
    result : `dict` [`str`, `Any`]
        See `download_frames`.

    Raises
    ------
    InvalidArgumentError
        If a choice is given that the folder's kind of copy does not use.
    """
    if files is not None or force:
        if dry_run:
            raise InvalidArgumentError("dry_run plans a copy of new frames; it does not take files or force.")
        job = get_current_job()
        summaries: list[Any] = []
        success = tasks.download_remote_targets(
            context,
            folder,
            selected_files=files,
            log_callback=job.info if job is not None else None,
            incremental=not force,
            measurement_summaries=summaries,
        )
        return {
            "success": bool(success),
            "target": folder,
            "measurements": list(summaries),
        }
    if tasks.is_calibration_folder(folder):
        if dry_run:
            raise InvalidArgumentError("A calibration folder has no dry run.")
        return tasks.sync_calibration_folder(context, folder)
    return tasks.sync_target_frames(context, folder, dry_run)


def _calibration_folder(context: ControlContext, kind: str) -> str:
    """Find the remote folder that holds one kind of calibration frame.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the remote listing.
    kind : `str`
        ``"bias"``, ``"dark"`` or ``"flat"``.

    Returns
    -------
    folder : `str`
        The folder's name on the observatory computer, such as ``"Dark"``.

    Raises
    ------
    InvalidArgumentError
        If `kind` is not a calibration kind.
    NotFoundError
        If the observatory computer has no folder of that kind.
    ExternalServiceError
        If no folder matches because the computer cannot be reached.
    """
    if kind.strip().lower() not in tasks.CALIBRATION_FOLDER_KINDS:
        raise InvalidArgumentError('kind must be "bias", "dark" or "flat".')
    for folder in tasks.list_remote_calibration_folders(context):
        if folder.strip().lower() == kind.strip().lower():
            return folder
    if not tasks.check_remote_connection(context):
        raise ExternalServiceError(UNREACHABLE, report="status", log_level="INFO")
    raise NotFoundError(f"No {kind} folder on the observatory computer.")


def _settle_counts(context: ControlContext, target_names: Iterable[str]) -> None:
    """Let the library alone count, once a night's frames are all in it.

    The telescope's count stands in for frames that are not downloaded yet. A
    copy made after the night brings every frame there is, so one that never
    arrived, or turns out bad, can then be taken again.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the storage and the session.
    target_names : `~collections.abc.Iterable` [`str`]
        The targets that were copied.
    """
    memory = context.night_session
    reading = memory.reading
    # Only when the telescope is known to have ended its night.
    if reading is None or reading.frames or reading.current_target_id or memory.active:
        return
    if memory.connecting or memory.dither_sending or memory.ending:
        return
    plan_store.give_back_counts(context.butler, target_names)


def _record_observations(context: ControlContext, target_names: Iterable[str]) -> None:
    """Give the nights of the new frames an observation, where they have none.

    The frames are in the library by now, so a failure here is logged and
    never fails the download. The next download or refresh tries again.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the storage and the library.
    target_names : `~collections.abc.Iterable` [`str`]
        The folders that were copied. One that is no target is passed over.
    """
    try:
        targets = [context.astrometrics.targets.get(name) for name in target_names]
        record_captured_observations(
            context.butler,
            context.astrometrics,
            [target.id for target in targets if target is not None],
            datetime.now(UTC),
        )
    except (AstrometricsError, OSError, sqlite3.Error) as error:
        logger.warning("The observations of the new frames were not recorded: %s", error)


def download_frames(
    context: ControlContext,
    target: Target | None = None,
    kind: str | None = None,
    files: list[str] | None = None,
    dry_run: bool = False,
    force: bool = False,
) -> FrameDownloadResult:
    """Bring new frames from the observatory computer into the library.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the drivers and the library.
    target : `Target`, optional
        The target to copy.
    kind : `str`, optional
        ``"bias"``, ``"dark"`` or ``"flat"``: copy that calibration folder
        into the calibration library instead of a target. With neither
        `target` nor `kind`, every folder is copied.
    files : `list` [`str`], optional
        Only these remote file paths (one target or calibration folder).
    dry_run : `bool`, optional
        Only report what would be copied (one target, no `files`).
    force : `bool`, optional
        Copy every file, even those already held.

    Returns
    -------
    result : `FrameDownloadResult`
        See `observatory.remote.download_frames`.

    Raises
    ------
    InvalidArgumentError
        If both `target` and `kind` are given, `files`, `dry_run` or
        `force` is given for every folder, or a choice is given that the
        folder's kind of copy does not use.
    """
    if target is not None and kind is not None:
        raise InvalidArgumentError("Give a target or a calibration kind, not both.")
    if target is None and kind is None:
        if files is not None or dry_run or force:
            raise InvalidArgumentError("Copying every folder does not use files, dry_run or force.")
        job = get_current_job()
        result = FrameDownloadResult.model_validate(
            tasks.sync_all_remote_folders(context, job.info if job is not None else None)
        )
        _record_observations(context, result.succeeded or [])
        _settle_counts(context, result.succeeded or [])
        return result
    folder = target.id if target is not None else _calibration_folder(context, kind or "")
    if dry_run:
        return FrameDownloadResult.model_validate(_sync_folder(context, folder, files, dry_run, force))
    with registered_job(job_type="remote_sync", target_id=folder):
        result = FrameDownloadResult.model_validate(_sync_folder(context, folder, files, dry_run, force))
        if target is not None:
            _record_observations(context, [target.id])
            if result.success:
                _settle_counts(context, [target.id])
        return result


def _store_night_results(context: ControlContext) -> None:
    """Store what the new logs say about the finished nights.

    The logs are in the library already, so a failure here is only logged: the
    results are then worked out when they are first read.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the recorded data.
    """
    from wayfindinglib.observatory.performance.nights.performance_records import store_finished_nights

    try:
        store_finished_nights(context)
    except (AstrometricsError, sqlite3.Error, OSError) as error:
        logger.warning("The results of the finished nights were not stored: %s", error)


def _collect_computer_health(context: ControlContext) -> None:
    """Store how the telescope computer did, from the newest data on it.

    The logs are in the library already, so a failure here is only logged.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the remote driver and the records.
    """
    from wayfindinglib.observatory.performance.nights.computer_health import collect_health

    try:
        collect_health(context, context.ekos_log_directory())
    except (AstrometricsError, sqlite3.Error, OSError, ValueError) as error:
        logger.warning("The telescope computer's health was not stored: %s", error)


def download_logs(context: ControlContext, dry_run: bool = False) -> LogDownloadResult:
    """Bring the guide and Ekos logs into the library's database.

    A real copy also stores how the telescope computer and its power did each
    night.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the drivers and the log ingestion.
    dry_run : `bool`, optional
        Only report which logs on the observatory computer are new.

    Returns
    -------
    result : `LogDownloadResult`
        The plan and, for a real run, ``ingested``.

    Notes
    -----
    Raises `ExternalServiceError` (a status) when the observatory computer
    cannot be reached.
    """
    if dry_run:
        return LogDownloadResult.model_validate(tasks.sync_remote_logs(context, True))
    with registered_job(job_type="remote_sync", target_id="logs"):
        result = LogDownloadResult.model_validate(tasks.sync_remote_logs(context, False))
        _collect_computer_health(context)
        _store_night_results(context)
        return result
