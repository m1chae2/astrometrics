"""Purpose: Count the writes made to the science library, in its database.

Description: A cache that keeps a slow answer needs a cheap way to ask "has
anything this answer was built from changed?". This module keeps one small
counter for each kind of library data in a table named ``data_versions`` in
the same database file as the data. Every code path that writes the data adds
one to its counter inside the same database transaction as the write, so the
counter and the data change together or not at all. Reading the counters
takes one tiny query.

Because the counters live in the file and not in memory, they also change
when another program (a maintenance script, a second copy of the app) writes
to the library, and they survive a restart.

The kinds are `TARGETS_KIND` (the targets with their frame records and
stack records), `QUALITY_KIND` (the quality measurements,
including the rows that record set-aside frames) and `STARS_KIND` (the star
catalog).

A write made by raw SQL that does not call `bump_data_version` is not seen.
So is a database file swapped for an older copy. Restore a backup only while
the app is stopped.
"""

import logging
import os
import sqlite3
from typing import TYPE_CHECKING
from urllib.parse import quote

if TYPE_CHECKING:
    from astrometricslib.foundation.config import AppConfiguration

logger = logging.getLogger(__name__)

TARGETS_KIND = "targets"
"""Counter for the targets, their frames and their stacks."""

QUALITY_KIND = "quality"
"""Counter for the quality measurements, including set-aside frame rows."""

STARS_KIND = "stars"
"""Counter for the star catalog."""

_QUALITY_TOTALS: dict[str, tuple[int, dict]] = {}
"""The totals of `get_quality_totals` by database, with the quality counter
they were read at."""

_CREATE_TABLE_STATEMENT = (
    "CREATE TABLE IF NOT EXISTS data_versions (kind TEXT PRIMARY KEY, version INTEGER NOT NULL)"
)

_BUMP_STATEMENT = (
    "INSERT INTO data_versions (kind, version) VALUES (?, 1) "
    "ON CONFLICT(kind) DO UPDATE SET version = version + 1"
)


def bump_data_version(connection: sqlite3.Connection, kind: str) -> None:
    """Add one to the counter of a kind of data.

    Call this on the connection that makes the write, before the commit, so
    the counter and the data are saved together.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        The connection whose open transaction holds the write.
    kind : `str`
        The kind of data written, such as `TARGETS_KIND`.
    """
    connection.execute(_CREATE_TABLE_STATEMENT)
    connection.execute(_BUMP_STATEMENT, (kind,))


def read_data_versions(database_path: str) -> dict[str, int] | None:
    """Read the counters from a database file without writing to it.

    Parameters
    ----------
    database_path : `str`
        The path of the database file (normally ``astrometrics.db``).

    Returns
    -------
    versions : `dict` [`str`, `int`] or `None`
        The counter of each kind that has been written. A kind that was
        never written is not in the dict, and counts as 0. The dict is empty
        when the file or the table does not exist yet. `None` when the file
        could not be read (for example, it is locked for longer than the
        wait), which means the version is unknown.
    """
    if not os.path.isfile(database_path):
        return {}
    connection = None
    try:
        connection = sqlite3.connect(f"file:{quote(database_path)}?mode=ro", uri=True, timeout=5.0)
        rows = connection.execute("SELECT kind, version FROM data_versions").fetchall()
        return {str(kind): int(version) for kind, version in rows}
    except sqlite3.OperationalError as error:
        if "no such table" in str(error):
            return {}
        logger.warning("Could not read the data versions from %s.", database_path, exc_info=True)
        return None
    except sqlite3.Error, OSError:
        logger.warning("Could not read the data versions from %s.", database_path, exc_info=True)
        return None
    finally:
        if connection is not None:
            connection.close()


def get_target_document_signs(config: AppConfiguration) -> dict[str, tuple[int, str]] | None:
    """Give a value for each target that changes whenever the target does.

    A result built from every target's frame records can keep the part about
    a target as long as the target's revision is the same. Every save of a
    target, its frames or its stacks adds one to its revision. One small
    query reads them all.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings. They give the library folder.

    Returns
    -------
    signs : `dict` [`str`, `tuple` [`int`, `str`]] or `None`
        For each target id, ``(revision, str(revision))``, in the order a
        full read gives the targets. Empty when there is no database or no
        targets table. `None` when the database could not be read; the
        caller must not keep an answer then.
    """
    path = _library_database_path(config)
    if path is None:
        return None
    if not os.path.isfile(path):
        return {}
    connection = None
    try:
        connection = sqlite3.connect(f"file:{quote(path)}?mode=ro", uri=True, timeout=5.0)
        try:
            rows = connection.execute("SELECT id, revision FROM targets ORDER BY target_key").fetchall()
        except sqlite3.OperationalError as error:
            if "no such table" not in str(error):
                logger.warning("Could not read the target revisions from %s.", path, exc_info=True)
                return None
            rows = []
        return {str(target_id): (int(revision), str(revision)) for target_id, revision in rows}
    except sqlite3.Error, OSError:
        logger.warning("Could not read the target revisions from %s.", path, exc_info=True)
        return None
    finally:
        if connection is not None:
            connection.close()


def get_quality_totals(config: AppConfiguration) -> dict[str | None, tuple[int, int, int]] | None:
    """Give what tells whether each target's quality measurements changed.

    Measurements are only added and removed, so their number, the sum of their
    row ids and the highest one change with every change. The totals are kept
    until the quality counter moves.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings, which give the library folder.

    Returns
    -------
    totals : `dict` [`str` or `None`, `tuple` [`int`, `int`, `int`]] or `None`
        By target id, `None` for measurements of no target. Empty when no
        measurement is stored, and `None` when the library cannot be read.
    """
    path = _library_database_path(config)
    if path is None:
        return None
    versions = read_data_versions(path)
    if versions is None:
        return None
    counter = versions.get(QUALITY_KIND)
    kept = _QUALITY_TOTALS.get(path)
    if counter is not None and kept is not None and kept[0] == counter:
        return kept[1]
    if not os.path.isfile(path):
        return {}
    connection = None
    try:
        connection = sqlite3.connect(f"file:{quote(path)}?mode=ro", uri=True, timeout=5.0)
        rows = connection.execute(
            "SELECT target_id, COUNT(*), SUM(row_id), MAX(row_id) FROM quality_measurements "
            "GROUP BY target_id"
        ).fetchall()
    except sqlite3.OperationalError as error:
        if "no such table" not in str(error):
            logger.warning("Could not read the quality totals from %s.", path, exc_info=True)
            return None
        rows = []
    except sqlite3.Error, OSError:
        logger.warning("Could not read the quality totals from %s.", path, exc_info=True)
        return None
    finally:
        if connection is not None:
            connection.close()
    totals = {
        None if target_id is None else str(target_id): (int(count), int(total), int(highest))
        for target_id, count, total, highest in rows
    }
    # Without a counter nothing says when the totals are old.
    if counter is not None:
        _QUALITY_TOTALS[path] = (counter, totals)
    return totals


def _library_database_path(config: AppConfiguration) -> str | None:
    """Find the library database file.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings.

    Returns
    -------
    path : `str` or `None`
        The file's path, or `None` when the configuration names no library.
    """
    try:
        return os.path.join(str(config.get_library_path()), "astrometrics.db")
    except Exception:
        # No library folder means no version, and so no answer is kept.
        logger.warning("Could not find the library folder for a data version.", exc_info=True)
        return None
