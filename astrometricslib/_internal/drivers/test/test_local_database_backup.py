"""Purpose: Tests for the safe SQLite snapshot.

Description: Checks that a snapshot holds the data (including changes still in
the write-ahead log), and that a broken source leaves no copy behind.
"""

import sqlite3
from pathlib import Path

from astrometricslib._internal.drivers.local_database import snapshot_sqlite_database


def _make_wal_database(database_path: Path) -> sqlite3.Connection:
    """Create a write-ahead-log database with one row and keep it open.

    Parameters
    ----------
    database_path : `pathlib.Path`
        Where to create the database.

    Returns
    -------
    connection : `sqlite3.Connection`
        Open connection; the caller closes it.
    """
    connection = sqlite3.connect(database_path)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("CREATE TABLE targets (id TEXT)")
    connection.execute("INSERT INTO targets VALUES ('M 13')")
    connection.commit()
    return connection


def test_snapshot_contains_rows_still_in_the_wal(tmp_path: Path) -> None:
    """A snapshot taken while the source is open includes committed rows."""
    source_path = tmp_path / "source.db"
    connection = _make_wal_database(source_path)
    destination_path = tmp_path / "copy.db"

    assert snapshot_sqlite_database(str(source_path), str(destination_path))
    connection.close()

    copy = sqlite3.connect(destination_path)
    assert copy.execute("SELECT id FROM targets").fetchall() == [("M 13",)]
    copy.close()


def test_snapshot_of_a_non_database_leaves_no_copy(tmp_path: Path) -> None:
    """A source that is not a database returns False and leaves nothing."""
    source_path = tmp_path / "garbage.db"
    source_path.write_bytes(b"this is not a sqlite file" * 100)
    destination_path = tmp_path / "copy.db"

    assert not snapshot_sqlite_database(str(source_path), str(destination_path))
    assert not destination_path.exists()
