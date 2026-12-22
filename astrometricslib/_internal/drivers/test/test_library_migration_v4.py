"""Purpose: Test the one-time move of the library database to layout version 4.

Description: Version 4 drops every star record and measurement and keeps
targets, frames, stacks and calibration data. The move reads a version 2 or a
version 3 database. The tests build small synthetic databases of both layouts
(`library_migration_fixture`), then check that a dry run changes nothing,
that an apply backs up and drops the star tables and moves the spectrum
files, that the kept rows arrive in the new file, that stored quality rows of
a renamed metric take the new name, that a failed check leaves the library as
it was, and that a database in version 4 is refused.
"""

import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from astrometricslib._internal.drivers import library_migration_v4
from astrometricslib._internal.drivers.library_migration_v4 import migrate_library_to_v4
from astrometricslib._internal.drivers.library_tables import (
    LibrarySchemaError,
    StarStore,
    forget_checked_databases,
    library_schema_version,
    table_row_counts,
)
from astrometricslib._internal.drivers.test.library_migration_fixture import SPECTRUM_FILE, build_old_library
from astrometricslib.foundation.errors import StorageError
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.scripts.migrate_library_v4 import run_migration

_STAR_TABLES = ("stellar_objects", "photometry_measurements", "spectra", "stack_detections")
"""The tables the move drops."""

# The move keeps the old database open while it puts the new file in its place,
# so that no other program can write to it in between. Windows refuses to
# replace an open file. The move is a one-time step for libraries of layout
# version 2 or 3, which exist on Linux only.
REPLACES_AN_OPEN_FILE = pytest.mark.linux_only(
    reason="the move to version 4 replaces a file it holds open, which Windows refuses"
)


@pytest.fixture(params=[2, 3], ids=["version2", "version3"])
def library(request: pytest.FixtureRequest, tmp_path: Path) -> tuple[str, str, int]:
    """Build a small library in layout version 2 or 3.

    Parameters
    ----------
    request : `pytest.FixtureRequest`
        Gives the layout version of this run.
    tmp_path : `pathlib.Path`
        The test's temporary folder.

    Returns
    -------
    paths : `tuple` [`str`, `str`, `int`]
        The database file, the stacks folder and the layout version.
    """
    forget_checked_databases()
    database, stacks = build_old_library(tmp_path, request.param)
    return database, stacks, request.param


def _counts(database: str) -> dict[str, int]:
    """Count the rows of every table.

    Parameters
    ----------
    database : `str`
        The database file.

    Returns
    -------
    counts : `dict` [`str`, `int`]
        The row count of each table.
    """
    with closing(sqlite3.connect(database)) as connection:
        return table_row_counts(connection)


def test_a_dry_run_lists_what_is_kept_and_dropped_and_changes_nothing(
    library: tuple[str, str, int], tmp_path: Path
) -> None:
    """The plan counts what goes and what stays; the library is unchanged."""
    database, stacks, version = library
    before = _counts(database)
    report = migrate_library_to_v4(database, stacks, backup_root=str(tmp_path / "backup"))
    plan = report.plan
    assert not report.applied
    assert plan.source_version == version
    assert plan.dropped_counts == {
        "stack_detections": 1 if version == 3 else 0,
        "spectra": 1,
        "photometry_measurements": 1,
        "stellar_objects": 1,
    }
    assert (plan.star_count, plan.measurement_rows, plan.spectrum_rows) == (1, 1, 1)
    assert plan.spectrum_files == [SPECTRUM_FILE]
    assert plan.kept_counts["targets"] == 1 and plan.kept_counts["frames"] == 3
    assert plan.kept_counts["stacks"] == 2 and plan.kept_counts["calibration_notes"] == 1
    assert _counts(database) == before
    assert not (tmp_path / "backup").exists()
    assert os.path.exists(os.path.join(stacks, SPECTRUM_FILE))


@REPLACES_AN_OPEN_FILE
def test_apply_backs_up_drops_the_star_tables_and_keeps_the_rest(
    library: tuple[str, str, int], tmp_path: Path
) -> None:
    """After an apply the library is version 4, empty of stars, and usable."""
    database, stacks, _version = library
    before = _counts(database)
    report = migrate_library_to_v4(database, stacks, apply=True, backup_root=str(tmp_path / "backup"))
    assert report.applied
    assert os.path.exists(os.path.join(report.backup_folder, "astrometrics.db"))
    assert os.path.exists(os.path.join(report.backup_folder, "files", *SPECTRUM_FILE.split("/")))
    assert not os.path.exists(os.path.join(stacks, SPECTRUM_FILE))
    assert report.deleted_files == [SPECTRUM_FILE]
    after = _counts(database)
    for table in _STAR_TABLES:
        assert after[table] == 0
    for table in ("targets", "frames", "stacks", "calibration_notes"):
        assert after[table] == before[table]
    with closing(sqlite3.connect(database)) as connection:
        assert library_schema_version(connection) == 4
        columns = [row[1] for row in connection.execute("PRAGMA table_info(stack_detections)")]
        assert connection.execute("SELECT path FROM frames ORDER BY position").fetchall() == [
            (f"/f/{index}.fits",) for index in range(3)
        ]
        assert connection.execute("SELECT text FROM calibration_notes").fetchall() == [("bias ok",)]
        assert dict(connection.execute("SELECT kind, version FROM data_versions")) == {
            "stars": 6,
            "targets": 1,
        }
    assert "star_data_json" not in columns
    assert not os.path.exists(database + ".v4-new")
    forget_checked_databases()
    StarStore(database, stacks).save([StellarObject(id="New", name="New")])
    assert [star.id for star in StarStore(database, stacks).get_by_ids(["New"])] == ["New"]


def _add_quality_rows(database: str) -> None:
    """Add a small quality table, its view and two rows to the old library.

    One row carries the old name of a renamed metric and one carries a name
    that stays.

    Parameters
    ----------
    database : `str`
        The old database file.
    """
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(
            "CREATE TABLE quality_measurements (row_id INTEGER PRIMARY KEY, metric TEXT NOT NULL, "
            "run_id TEXT NOT NULL, value REAL)"
        )
        connection.execute("CREATE VIEW quality_measurements_latest AS SELECT * FROM quality_measurements")
        connection.executemany(
            "INSERT INTO quality_measurements (metric, run_id, value) VALUES (?, ?, ?)",
            [
                ("photometry.astrometry_identified_star_count", "run-1", 12.0),
                ("photometry.stars_found", "run-1", 40.0),
            ],
        )
        connection.commit()


@REPLACES_AN_OPEN_FILE
def test_quality_rows_of_a_renamed_metric_take_the_new_name(
    library: tuple[str, str, int], tmp_path: Path
) -> None:
    """A dry run counts the old-name rows; an apply gives them the new name."""
    database, stacks, _version = library
    _add_quality_rows(database)
    plan = migrate_library_to_v4(database, stacks, backup_root=str(tmp_path / "backup")).plan
    assert plan.renamed_metric_rows == {"photometry.astrometry_identified_star_count": 1}
    with closing(sqlite3.connect(database)) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM quality_measurements WHERE metric = ?",
            ("photometry.astrometry_identified_star_count",),
        ).fetchone() == (1,)
    migrate_library_to_v4(database, stacks, apply=True, backup_root=str(tmp_path / "backup"))
    with closing(sqlite3.connect(database)) as connection:
        rows = connection.execute(
            "SELECT metric, value FROM quality_measurements_latest ORDER BY metric"
        ).fetchall()
    assert rows == [("photometry.simbad_named_star_count", 12.0), ("photometry.stars_found", 40.0)]


@REPLACES_AN_OPEN_FILE
def test_a_repeat_run_refuses_on_version_4(library: tuple[str, str, int], tmp_path: Path) -> None:
    """A library already moved is refused, in a dry run and in an apply."""
    database, stacks, _version = library
    migrate_library_to_v4(database, stacks, apply=True, backup_root=str(tmp_path / "backup"))
    forget_checked_databases()
    with pytest.raises(LibrarySchemaError, match="needs version 2 or 3"):
        migrate_library_to_v4(database, stacks)
    with pytest.raises(LibrarySchemaError, match="needs version 2 or 3"):
        migrate_library_to_v4(database, stacks, apply=True, backup_root=str(tmp_path / "backup"))


def test_a_failed_check_leaves_the_library_as_it_was(
    library: tuple[str, str, int], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A check that fails removes the new file and keeps the old library."""
    database, stacks, version = library
    before = _counts(database)

    def refuse(*_arguments: object) -> None:
        """Fail the way a count check does.

        Raises
        ------
        StorageError
            Always.
        """
        raise StorageError("counts differ")

    monkeypatch.setattr(library_migration_v4, "_check_counts", refuse)
    with pytest.raises(StorageError, match="counts differ"):
        migrate_library_to_v4(database, stacks, apply=True, backup_root=str(tmp_path / "backup"))
    assert _counts(database) == before
    assert not os.path.exists(database + ".v4-new")
    assert os.path.exists(os.path.join(stacks, SPECTRUM_FILE))
    with closing(sqlite3.connect(database)) as connection:
        assert library_schema_version(connection) == version


@REPLACES_AN_OPEN_FILE
def test_the_script_reports_a_dry_run_then_applies_and_then_says_nothing_to_do(
    library: tuple[str, str, int], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The script is a dry run unless given --apply; a rerun does nothing."""
    database, stacks, _version = library
    arguments = ["--database", database, "--stacks", stacks, "--backup-root", str(tmp_path / "backup")]
    assert run_migration(arguments) == 0
    output = capsys.readouterr().out
    assert "Dry run" in output and "Would drop" in output and "Would keep" in output
    assert "stellar_objects: 1 rows" in output and "targets: 1 rows" in output
    assert run_migration([*arguments, "--apply"]) == 0
    assert "Backup:" in capsys.readouterr().out
    assert run_migration([*arguments, "--apply"]) == 0
    assert "already in storage layout version 4" in capsys.readouterr().out


def test_a_missing_database_is_refused(tmp_path: Path) -> None:
    """A path with no database gives a storage error, not a new file."""
    with pytest.raises(StorageError, match="no library database"):
        migrate_library_to_v4(str(tmp_path / "none.db"), None)
