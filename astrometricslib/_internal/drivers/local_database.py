"""The local SQLite database holding the target and stellar catalogs.

Short entry points to the library database (astrometrics.db): load and save
targets (the tables themselves are owned by
`astrometricslib._internal.drivers.library_tables`), and copy the database
safely before a script writes to it. Two more helpers back up the database
and the files a change of storage layout would leave behind.
"""

import logging
import os
import shutil
import sqlite3
import time
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from astrometricslib.foundation.errors import StorageError
from astrometricslib.foundation.storage.process_locks import claim_library

__all__ = [
    "backup_catalog_database",
    "backup_database_into_folder",
    "copy_files_into_backup",
    "load_targets",
    "save_target",
    "snapshot_sqlite_database",
]

if TYPE_CHECKING:
    from astrometricslib.foundation.config import AppConfiguration
    from astrometricslib.models.target import Target

logger = logging.getLogger(__name__)


def _database_path(app_config: AppConfiguration | None) -> str:
    """Give the library database file of the settings.

    Parameters
    ----------
    app_config : `AppConfiguration` or `None`
        The settings; the process-wide settings when `None`.

    Returns
    -------
    path : `str`
        ``astrometrics.db`` in the library folder.
    """
    if app_config is None:
        from astrometricslib.foundation.config import get_configuration

        app_config = get_configuration()
    return os.path.join(str(app_config.get_library_path()), "astrometrics.db")


def load_targets(app_config: AppConfiguration | None = None) -> list[Any]:
    """Load every target, with its frames and stacks, from the library.

    Parameters
    ----------
    app_config : `AppConfiguration`, optional
        Application configuration object. If `None` (default), the
        process-wide singleton from `get_configuration` is used.

    Returns
    -------
    targets : `list` of `Target`
        The stored targets (see `TargetStore.load`).
    """
    from astrometricslib._internal.drivers.library_tables import TargetStore

    return TargetStore(_database_path(app_config)).load()


def save_target(app_config: AppConfiguration | None = None, target: Target | None = None) -> str:
    """Save one target, with its frames and stacks, to the library.

    A target read from the library writes only what changed since it was
    read; a target made in memory replaces the stored one with its id.

    Parameters
    ----------
    app_config : `AppConfiguration`, optional
        Application configuration object. If `None` (default), the
        process-wide singleton from `get_configuration` is used.
    target : `Target`, optional
        Target instance to save.

    Returns
    -------
    db_path : `str`
        Database path saved to.
    """
    from astrometricslib._internal.drivers.library_tables import TargetStore

    db_path = _database_path(app_config)
    if target is not None:
        TargetStore(db_path).save([target])
    return db_path


def snapshot_sqlite_database(source_path: str, destination_path: str) -> bool:
    """Copy a SQLite database safely, even while another program writes to it.

    The copy uses SQLite's online backup, which reads a consistent view of the
    database (including changes still waiting in the write-ahead log). A plain
    file copy could catch the file half-written. After copying, the new file
    is checked with ``PRAGMA integrity_check``. A copy that fails the check is
    deleted.

    Parameters
    ----------
    source_path : `str`
        The database to copy.
    destination_path : `str`
        Where to write the copy. Any file already there is replaced.

    Returns
    -------
    ok : `bool`
        `True` if the copy was made and passed the integrity check. `False`
        if anything failed (the error is logged and no copy is left behind).
    """
    if os.path.exists(destination_path):
        os.remove(destination_path)
    source_connection = None
    destination_connection = None
    try:
        source_connection = sqlite3.connect(source_path)
        destination_connection = sqlite3.connect(destination_path)
        source_connection.backup(destination_connection)
        integrity_rows = destination_connection.execute("PRAGMA integrity_check").fetchall()
    except sqlite3.Error:
        logger.exception("Could not snapshot %s", source_path)
        integrity_rows = None
    finally:
        if destination_connection is not None:
            destination_connection.close()
        if source_connection is not None:
            source_connection.close()

    if integrity_rows is not None and [row[0] for row in integrity_rows] == ["ok"]:
        return True
    if integrity_rows is not None:
        logger.error("Snapshot of %s failed its integrity check: %s", source_path, integrity_rows[:5])
    for leftover_path in (destination_path, destination_path + "-wal", destination_path + "-shm"):
        if os.path.exists(leftover_path):
            os.remove(leftover_path)
    return False


def backup_catalog_database(app_config: AppConfiguration) -> str | None:
    """Copy the catalog database aside before a script writes to it.

    Uses `snapshot_sqlite_database`, so the copy is consistent and has
    passed an integrity check.

    Parameters
    ----------
    app_config : `AppConfiguration`
        Provides the library path the database lives under.

    Returns
    -------
    backup_path : `str` or `None`
        Where the copy was written, or `None` if the source database
        doesn't exist yet (nothing to back up), the copy failed, or the copy
        did not pass the integrity check.

    Notes
    -----
    Raises `LibraryInUseError` if another program holds the library.
    """
    db_path = os.path.join(str(app_config.get_library_path()), "astrometrics.db")
    if not os.path.exists(db_path):
        return None
    # The copy goes into the library folder, so it needs the library claim.
    claim_library()
    backup_path = f"{db_path}.{time.strftime('%Y%m%d_%H%M%S')}.bak"
    try:
        copied_ok = snapshot_sqlite_database(db_path, backup_path)
    except OSError:
        logger.exception("Could not back up %s before writing", db_path)
        return None
    if not copied_ok:
        logger.error("Backup of %s was not usable and was deleted", db_path)
        return None
    return backup_path


def backup_database_into_folder(database_path: str, backup_root: str | None, label: str) -> str:
    """Copy a database into a new time-stamped folder of the backups.

    The copy is made with `snapshot_sqlite_database`, so it is consistent
    and has passed an integrity check. It stays on this computer: nothing
    uploads the local backup folder.

    Parameters
    ----------
    database_path : `str`
        The database to copy.
    backup_root : `str` or `None`
        The folder that holds the backups. The local backup folder
        (``~/.cache/astrometrics/backup`` on Linux) when `None`.
    label : `str`
        The start of the new folder's name, such as ``"library-v3"``.

    Returns
    -------
    folder : `str`
        The new folder. It holds the copy under the database's own file name.

    Raises
    ------
    StorageError
        If the copy could not be made or failed its integrity check.
    """
    if backup_root is None:
        from astrometricslib.foundation.paths import backup_directory

        backup_root = backup_directory()
    folder = os.path.join(backup_root, f"{label}_{time.strftime('%Y%m%d_%H%M%S')}")
    os.makedirs(folder, exist_ok=True)
    destination = os.path.join(folder, os.path.basename(database_path))
    if not snapshot_sqlite_database(database_path, destination):
        raise StorageError(
            f"Could not make a usable backup of {database_path} in {folder}.",
            details={"database": database_path, "folder": folder},
        )
    return folder


def copy_files_into_backup(files: Iterable[tuple[str, str]], backup_folder: str) -> list[str]:
    """Copy files into a backup, keeping their relative names.

    The files go to the ``files`` folder of the backup. A file that is not
    on disk is skipped (it was already missing).

    Parameters
    ----------
    files : `Iterable` [`tuple` [`str`, `str`]]
        (full path, relative name) of each file. The relative name is the
        path inside the backup, such as ``lights/M 27/spectra/star.fits``.
    backup_folder : `str`
        A folder made by `backup_database_into_folder`.

    Returns
    -------
    copied : `list` [`str`]
        The relative names of the files that were copied.
    """
    copied: list[str] = []
    for full_path, relative_name in files:
        if not os.path.isfile(full_path):
            continue
        destination = os.path.join(backup_folder, "files", *relative_name.split("/"))
        os.makedirs(os.path.dirname(destination), exist_ok=True)
        shutil.copy2(full_path, destination)
        copied.append(relative_name)
    return copied
