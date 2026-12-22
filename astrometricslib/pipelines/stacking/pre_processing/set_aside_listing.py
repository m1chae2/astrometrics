"""Lists the frames in a target's `_excluded` folders, with their reasons.

The set-aside step (`frame_set_aside.py`) moves frames with clouds or
trailed stars into an `_excluded` folder and writes two records of the move:

- the folder's `excluded_frames.json` file, and
- the frame's `frame.set_aside_*` quality rows, which carry the action taken.

Frames moved before the rows carried the action have only the file, and so do
frames a person excluded. Frames put into the folder in a file manager have
neither. This module reads the folders and the
stored rows and gives a `FrameRecord` for each frame, with what its header
says and an ``exclusion`` that says why it was set aside, when that is known.

It is read-only: nothing is moved, written or created. It is the library's
answer to "which frames were set aside, and why?" for callers who must not
walk the folders themselves.
"""

import logging
import os
import threading
from collections import OrderedDict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from astrometricslib.models.quality.measurement import QualityMeasurement
from astrometricslib.models.target import FrameExclusion, FrameRecord
from astrometricslib.pipelines.shared.quality.frame_measurement import frame_subject_id
from astrometricslib.pipelines.shared.set_aside_path import SET_ASIDE_FOLDER_NAME
from astrometricslib.pipelines.stacking.pre_processing.frame_set_aside import (
    BY_HAND_KIND,
    MANIFEST_FILE_NAME,
    parse_set_aside_action,
    read_set_aside_manifest,
)

logger = logging.getLogger(__name__)

__all__ = ["build_set_aside_records", "clear_set_aside_cache", "find_excluded_folders"]

_FRAME_EXTENSIONS = (".fits", ".fit")
"""File name endings that mark a frame (the library's frame scan uses them)."""


def find_excluded_folders(frames_path: str, target_names: Iterable[str]) -> list[str]:
    """Find every `_excluded` folder under a target's lights folders.

    Unlike `frame_set_aside.find_set_aside_folders`, a folder is listed
    even when it has no `excluded_frames.json` file.

    Parameters
    ----------
    frames_path : `str`
        The library's frames folder.
    target_names : `Iterable` [`str`]
        The folder names the target's lights may lie under.

    Returns
    -------
    folders : `list` [`str`]
        The folders found, in walk order. An empty list if there are none.
    """
    folders: list[str] = []
    for name in target_names:
        root = os.path.join(frames_path, "lights", name)
        if not os.path.isdir(root):
            continue
        folders.extend(
            directory
            for directory, _, _ in os.walk(root)
            if os.path.basename(directory) == SET_ASIDE_FOLDER_NAME
        )
    return folders


@dataclass(frozen=True)
class _FolderSnapshot:
    """The parts of one `_excluded` folder that come from its files.

    Attributes
    ----------
    state : `tuple`
        The sorted ``(name, size, modification time in ns)`` of every file in
        the folder when it was read. A different state means the folder must
        be read again.
    manifest : `dict` [`str`, `dict`]
        The folder's `excluded_frames.json` entries by file name.
    frames : `dict` [`str`, `FrameRecord`]
        What each frame file's header says, by file name.
    """

    state: tuple[tuple[str, int, int], ...]
    manifest: dict[str, dict[str, Any]]
    frames: dict[str, FrameRecord]


_SNAPSHOT_CACHE_SIZE = 64
"""The most `_excluded` folders whose snapshots are kept in memory.

A target has one or a few such folders, and each snapshot holds a few short
strings per frame, so 64 covers every target opened in a session for well
under a megabyte.
"""

_snapshot_cache: OrderedDict[str, _FolderSnapshot] = OrderedDict()
_snapshot_cache_lock = threading.Lock()


def clear_set_aside_cache() -> None:
    """Forget every kept folder snapshot, so the next listing reads files."""
    with _snapshot_cache_lock:
        _snapshot_cache.clear()


def _folder_state(folder: str) -> tuple[tuple[str, int, int], ...]:
    """Describe a folder's files cheaply, without opening any of them.

    Parameters
    ----------
    folder : `str`
        The folder.

    Returns
    -------
    state : `tuple`
        The sorted ``(name, size, modification time in ns)`` of each file.
        Adding, removing, rewriting or touching a file changes it.
    """
    state: list[tuple[str, int, int]] = []
    with os.scandir(folder) as entries:
        for entry in entries:
            if entry.is_file():
                status = entry.stat()
                state.append((entry.name, status.st_size, status.st_mtime_ns))
    return tuple(sorted(state))


def _folder_snapshot(folder: str) -> _FolderSnapshot:
    """Give a folder's manifest and frame records, reading only if needed.

    The answer is kept in memory with the folder's state. While no file in
    the folder is added, removed or changed, the kept answer is given and
    no file is opened. The state is taken before the files are read, so a
    file that changes during the read makes the next call read again.

    Parameters
    ----------
    folder : `str`
        An `_excluded` folder.

    Returns
    -------
    snapshot : `_FolderSnapshot`
        The folder's manifest entries and the records of its frames.
    """
    key = os.path.abspath(folder)
    state = _folder_state(folder)
    with _snapshot_cache_lock:
        kept = _snapshot_cache.get(key)
        if kept is not None and kept.state == state:
            _snapshot_cache.move_to_end(key)
            return kept
    from astrometricslib.pipelines.shared.frame_scanning import create_frame_record_from_fits

    manifest = {
        entry["file"]: entry for entry in read_set_aside_manifest(os.path.join(folder, MANIFEST_FILE_NAME))
    }
    frames = {
        name: create_frame_record_from_fits(os.path.join(folder, name))
        for name, _, _ in state
        if name.lower().endswith(_FRAME_EXTENSIONS)
    }
    snapshot = _FolderSnapshot(state=state, manifest=manifest, frames=frames)
    with _snapshot_cache_lock:
        _snapshot_cache[key] = snapshot
        _snapshot_cache.move_to_end(key)
        while len(_snapshot_cache) > _SNAPSHOT_CACHE_SIZE:
            _snapshot_cache.popitem(last=False)
    return snapshot


def build_set_aside_records(
    target_id: str,
    folders: Sequence[str],
    stored_rows: Sequence[QualityMeasurement],
    capture_exposure_seconds: dict[int, float | None],
) -> list[FrameRecord]:
    """Describe each frame in the `_excluded` folders.

    Parameters
    ----------
    target_id : `str`
        The target's id.
    folders : `Sequence` [`str`]
        The `_excluded` folders (see `find_excluded_folders`).
    stored_rows : `Sequence` [`QualityMeasurement`]
        The target's stored ``frame.set_aside_*`` rows, newest per subject
        and metric. Only rows with a set-aside action count.
    capture_exposure_seconds : `dict` [`int`, `float` or `None`]
        The exposure of each capture setting id that the rows point at. It is
        used for a frame whose header gives no exposure.

    Returns
    -------
    records : `list` [`FrameRecord`]
        One record per frame file found, in folder order, each with an
        ``exclusion``. A frame a person excluded takes its reason from the
        manifest: a stored row then tells of an earlier stack. Any other
        frame with a stored row takes its kind and reason from the row; else
        from the manifest; else the reason stays empty.
    """
    rows_by_subject: dict[str, QualityMeasurement] = {}
    for row in stored_rows:
        if parse_set_aside_action(row.action_taken) is None:
            continue
        existing = rows_by_subject.get(row.subject.subject_id)
        if existing is None or row.measured_at > existing.measured_at:
            rows_by_subject[row.subject.subject_id] = row

    from astrometricslib.foundation.config import get_configuration
    from astrometricslib.pipelines.shared.frame_scanning import frame_camera_name

    config = get_configuration()
    records: list[FrameRecord] = []
    for folder in folders:
        snapshot = _folder_snapshot(folder)
        for file_name, read in snapshot.frames.items():
            record = read.model_copy(deep=True)
            record.path = os.path.join(folder, file_name)
            record.target_id = target_id
            if record._header_fields_version is not None:
                # The camera's spelling depends on the settings, which can
                # change while the file does not. A file that could not be
                # read keeps an unknown camera.
                record.capture.camera = frame_camera_name(record.capture.camera or "Unknown", config)
            entry = snapshot.manifest.get(file_name)
            exclusion = FrameExclusion()
            if entry:
                exclusion.kind, exclusion.reason = entry["kind"], entry["reason"]
                exclusion.original_path = entry["original_path"]
            original_path = exclusion.original_path
            by_stacker = original_path and exclusion.kind != BY_HAND_KIND
            row = rows_by_subject.get(frame_subject_id(original_path, target_id)) if by_stacker else None
            if row is not None:
                exclusion.kind, reason = parse_set_aside_action(row.action_taken) or (None, "")
                exclusion.reason = reason or row.action_taken or ""
                setting_id = row.subject.capture_setting_id
                if record.capture.exposure_s is None and setting_id is not None:
                    record.capture.exposure_s = capture_exposure_seconds.get(setting_id)
            record.exclusion = exclusion
            records.append(record)
    return records
