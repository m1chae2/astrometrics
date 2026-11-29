"""Purpose: Test the one-time rename of the stored background model names.

Description: Each test builds a small library database and a stacks folder in
a temporary folder, runs the migration and checks the stored names, the
backup and the renamed map files.
"""

import json
import sqlite3
from pathlib import Path

from astrometricslib.scripts import migrate_background_sky_names as migration

OLD_METRIC = "stacking.background_model_level_stack_unit"
NEW_METRIC = "stacking.background_sky_level_stack_unit"


def make_library(folder: Path) -> Path:
    """Build a library database that holds old names, and a stacks folder.

    Parameters
    ----------
    folder : `pathlib.Path`
        The library folder.

    Returns
    -------
    database : `pathlib.Path`
        The database file.
    """
    database = folder / "astrometrics.db"
    connection = sqlite3.connect(database)
    connection.execute("CREATE TABLE quality_measurements (row_id INTEGER PRIMARY KEY, metric TEXT)")
    connection.execute("CREATE TABLE targets (id TEXT PRIMARY KEY, data_json TEXT)")
    connection.executemany(
        "INSERT INTO quality_measurements (metric) VALUES (?)",
        [(OLD_METRIC,), (OLD_METRIC,), ("stacking.background_spread_fraction",)],
    )
    summary = {"companions": ["M_1_Stacked_background_model.fits"], "name": OLD_METRIC}
    connection.execute("INSERT INTO targets VALUES ('M 1', ?)", (json.dumps(summary),))
    connection.commit()
    connection.close()
    stacks = folder / "stacks"
    (stacks / "M 1").mkdir(parents=True)
    (stacks / "M 1" / "M_1_Stacked_background_model.fits").write_bytes(b"map")
    return database


def test_a_dry_run_changes_nothing(tmp_path: Path) -> None:
    """Without ``--apply`` the database and the map files are untouched."""
    database = make_library(tmp_path)
    before = database.read_bytes()
    status = migration.main(["--library-folder", str(tmp_path), "--stacks-folder", str(tmp_path / "stacks")])
    assert status == 0
    assert database.read_bytes() == before
    assert (tmp_path / "stacks" / "M 1" / "M_1_Stacked_background_model.fits").exists()


def test_a_wrong_map_count_stops_before_any_change(tmp_path: Path) -> None:
    """A wrong number of map files stops the run, even with ``--apply``."""
    database = make_library(tmp_path)
    before = database.read_bytes()
    status = migration.main([
        "--library-folder",
        str(tmp_path),
        "--stacks-folder",
        str(tmp_path / "stacks"),
        "--expected-map-count",
        "2",
        "--backup-folder",
        str(tmp_path / "backup"),
        "--apply",
    ])
    assert status == 1
    assert database.read_bytes() == before


def test_apply_renames_every_stored_name_and_backs_up(tmp_path: Path) -> None:
    """The metric, summary text and map file change; the backup opens."""
    database = make_library(tmp_path)
    backups = tmp_path / "backup"
    status = migration.main([
        "--library-folder",
        str(tmp_path),
        "--stacks-folder",
        str(tmp_path / "stacks"),
        "--expected-map-count",
        "1",
        "--backup-folder",
        str(backups),
        "--apply",
    ])
    assert status == 0
    connection = sqlite3.connect(database)
    metrics = sorted(row[0] for row in connection.execute("SELECT metric FROM quality_measurements"))
    summary = json.loads(connection.execute("SELECT data_json FROM targets").fetchone()[0])
    connection.close()
    assert metrics == [NEW_METRIC, NEW_METRIC, "stacking.background_spread_fraction"]
    assert summary == {"companions": ["M_1_Stacked_background_sky_map.fits"], "name": NEW_METRIC}
    assert (tmp_path / "stacks" / "M 1" / "M_1_Stacked_background_sky_map.fits").exists()
    assert not (tmp_path / "stacks" / "M 1" / "M_1_Stacked_background_model.fits").exists()
    assert len(list(backups.glob("astrometrics_before_background_sky_rename_*.db"))) == 1


def test_table_counts_cover_tables_with_unusual_names(tmp_path: Path) -> None:
    """Verify a table named with a space and quotes is counted too."""
    database = tmp_path / "counts.db"
    connection = sqlite3.connect(database)
    connection.execute("CREATE TABLE plain (value INTEGER)")
    connection.execute('CREATE TABLE "odd ""name"" here" (value INTEGER)')
    connection.executemany("INSERT INTO plain VALUES (?)", [(1,), (2,), (3,)])
    connection.execute('INSERT INTO "odd ""name"" here" VALUES (1)')
    connection.commit()
    connection.close()

    assert migration._table_counts(database) == {"plain": 3, 'odd "name" here': 1}
