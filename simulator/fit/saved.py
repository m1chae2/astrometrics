"""Purpose: Keep the fit's measurements until the recorded data change.

Description: Reading the recorded nights takes most of a simulator start, and
gives the same answer until something is recorded, the settings change or the
code changes. So the fit saves its measurements in the simulator's folder
(``fit_measurements.json``) with a short text, the source key, that changes
with any of those. The next start with the same key uses them again.

The launcher works the key out from the real databases before it copies them.
If a database changes during the copy, the key is already the old one, and
the next start measures again. The fit process gets the key and never opens
the real folders.

A step that failed is not saved, so the next start tries it again. The
predicted sky rate depends on the time, but it changes by only a few percent
in a night. So it is used again during the same observing night and worked out
anew in the next one.
"""

import hashlib
import json
import os
import sys
import time
import tomllib
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING

from astrometricslib.arguments import observing_night_id
from simulator.fit.measurements import SKY_RATE_STEP, Candidate, Measurements

if TYPE_CHECKING:
    from simulator.real_folders import RealFolders

__all__ = ["SAVED_FILE_NAME", "equipment_key", "read_saved", "source_key", "write_saved"]

#: The file name, inside the simulator's folder.
SAVED_FILE_NAME = "fit_measurements.json"
#: The databases the fit's calls read, in the library folder. The job log is
#: left out: every job changes it and no measurement reads it.
LIBRARY_DATABASE = "astrometrics.db"
WAYFINDING_DATABASE = "wayfinding.db"
#: The code the measurements come from.
REPOSITORY = Path(__file__).resolve().parents[2]
CODE_FOLDERS = ("astrometricslib", "wayfindinglib", "simulator")
LOCK_FILE = "uv.lock"


def _file_sign(path: Path) -> tuple[str, int, int] | None:
    """Describe a file by its size and modification time.

    Returns
    -------
    sign : `tuple` or `None`
        Path, size in bytes and time in nanoseconds. `None` when the file is
        missing or empty (an empty ``-wal`` file holds no data).
    """
    try:
        status = path.stat()
    except OSError:
        return None
    return (str(path), status.st_size, status.st_mtime_ns) if status.st_size else None


def source_key(real: RealFolders, now: float | None = None, repository: Path = REPOSITORY) -> str:
    """Give a short text that changes when the measurements could.

    Parameters
    ----------
    real : `~simulator.real_folders.RealFolders`
        The user's real folders. Files are looked at, and only the settings
        file and the package lock file are read.
    now : `float`, optional
        The time, in seconds since 1970. Default: now.
    repository : `pathlib.Path`, optional
        The folder of the code. Default: this one.

    Returns
    -------
    key : `str`
        A digest of the databases' and the code's file sizes and times, the
        settings, the package versions, and the night in progress.

    Notes
    -----
    The library treats the night in progress apart from finished nights. The
    night matters only while a database was changed during it: when the last
    change was on an earlier night, nothing of tonight is recorded.
    """
    databases = [
        sign
        for database in (real.library / LIBRARY_DATABASE, real.wayfinding / WAYFINDING_DATABASE)
        for name in (database, database.with_name(f"{database.name}-wal"))
        if (sign := _file_sign(name)) is not None
    ]
    code = sorted(
        sign
        for folder in CODE_FOLDERS
        for path in (repository / folder).rglob("*.py")
        if "test" not in path.relative_to(repository).parts and (sign := _file_sign(path)) is not None
    )
    tonight = observing_night_id(time.time() if now is None else now)
    changed_at = max((sign[2] for sign in databases), default=0) / 1e9
    night = tonight if observing_night_id(changed_at) == tonight else "finished"
    digest = hashlib.sha256(json.dumps([databases, code, night, sys.version]).encode())
    for path in (real.config_file, repository / LOCK_FILE):
        digest.update(path.read_bytes() if path.is_file() else b"missing")
    return digest.hexdigest()


def equipment_key(real: RealFolders) -> str:
    """Give a short text that changes when the equipment settings do.

    Parameters
    ----------
    real : `~simulator.real_folders.RealFolders`
        The user's real folders; only the settings file is read.

    Returns
    -------
    key : `str`
        A digest of the settings file's ``Observatory`` sections. Of the
        whole file when it cannot be read as settings.
    """
    text = real.config_file.read_bytes() if real.config_file.is_file() else b""
    try:
        sections = tomllib.loads(text.decode("utf-8"))
        chosen = {name: value for name, value in sections.items() if name.startswith("Observatory")}
        text = json.dumps(chosen, sort_keys=True, default=str).encode()
    except UnicodeDecodeError, tomllib.TOMLDecodeError:
        pass
    return hashlib.sha256(text).hexdigest()


def write_saved(root: Path, key: str, saved: dict[str, Measurements], now: float | None = None) -> None:
    """Save the measurements of a fit.

    Parameters
    ----------
    root : `pathlib.Path`
        The simulator's folder.
    key : `str`
        From `source_key`.
    saved : `dict` [`str`, `Measurements`]
        What each collection step found, by the step's name.
    now : `float`, optional
        The time, in seconds since 1970. Default: now.
    """
    night = observing_night_id(time.time() if now is None else now)
    document = {"key": key, "night": night, "steps": {label: asdict(found) for label, found in saved.items()}}
    temporary = root / f".{SAVED_FILE_NAME}.writing"
    temporary.write_text(json.dumps(document), encoding="utf-8")
    os.replace(temporary, root / SAVED_FILE_NAME)


def read_saved(root: Path, key: str, now: float | None = None) -> dict[str, Measurements]:
    """Read the saved measurements, if they are still valid.

    Parameters
    ----------
    root : `pathlib.Path`
        The simulator's folder.
    key : `str`
        From `source_key`.
    now : `float`, optional
        The time, in seconds since 1970. Default: now.

    Returns
    -------
    saved : `dict` [`str`, `Measurements`]
        What each collection step found, by the step's name. Empty when there
        is no file, it cannot be read, or its key is another one. The sky rate
        is left out when it was saved in another observing night.
    """
    try:
        document = json.loads((root / SAVED_FILE_NAME).read_text(encoding="utf-8"))
        if document["key"] != key:
            return {}
        is_same_night = document["night"] == observing_night_id(time.time() if now is None else now)
        return {
            label: Measurements(
                candidates={
                    row: [Candidate(**entry) for entry in entries]
                    for row, entries in found["candidates"].items()
                },
                notes=list(found["notes"]),
            )
            for label, found in document["steps"].items()
            if is_same_night or label != SKY_RATE_STEP
        }
    except OSError, ValueError, KeyError, TypeError, AttributeError:
        return {}
