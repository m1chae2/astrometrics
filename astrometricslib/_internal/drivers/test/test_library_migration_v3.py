"""Tests for the move of the library database to storage layout version 3.

They run on a small synthetic version 2 database (never the real library).
They check the dry run (it reports and changes nothing), the apply (row
counts, spectra tied to their stack, ``::spectroscopy`` copies folded or
renamed, detections moved only for a target with one stack, light-curve points
dropped, other tables carried over, the backup and the orphaned spectrum
files copied, the file swapped by an atomic rename), the refusal of a
database that is not in version 2, a second run, a failed check that leaves
the library as it was, and that the new database reads through the stores
with today's public shape.
"""

import json
import os
import sqlite3
from pathlib import Path

import pytest

from astrometricslib._internal.drivers import library_migration_v3
from astrometricslib._internal.drivers.library_migration_v3 import migrate_library_to_v3, plan_migration
from astrometricslib._internal.drivers.library_tables import (
    LibrarySchemaError,
    StarStore,
    forget_checked_databases,
    library_schema_version,
    open_library_database,
)
from astrometricslib._internal.drivers.test.library_version_2_fixture import build_version_2_library
from astrometricslib.foundation.errors import StorageError


@pytest.fixture
def version_2_library(tmp_path: Path) -> tuple[str, str, dict[str, int]]:
    """Build a version 2 library and its stacks folder.

    Returns
    -------
    database : `str`
        The database file.
    stacks : `str`
        The stacks folder.
    keys : `dict` [`str`, `int`]
        The ``star_key`` of each star, by id.
    """
    forget_checked_databases()
    database = tmp_path / "library" / "astrometrics.db"
    stacks = tmp_path / "stacks"
    keys = build_version_2_library(database, stacks)
    return str(database), str(stacks), keys


def _query(database: str, sql: str) -> list[tuple]:
    """Run a query and give its rows.

    Returns
    -------
    rows : `list` [`tuple`]
        The rows.
    """
    connection = sqlite3.connect(database)
    try:
        return connection.execute(sql).fetchall()
    finally:
        connection.close()


def test_dry_run_reports_and_changes_nothing(version_2_library: tuple[str, str, dict[str, int]]) -> None:
    """The default call works out the plan and leaves the file as it was."""
    database, stacks, _ = version_2_library
    before = Path(database).read_bytes()
    report = migrate_library_to_v3(database, stacks)
    assert not report.applied
    plan = report.plan
    assert plan.light_curve_points == 6
    assert plan.spectrum_rows == 5
    assert len(plan.kept_spectra) == 3
    assert sorted(reason for _, reason in plan.dropped_spectra if "has 2 spectral stacks" in reason) == [
        "target 'TWO' has 2 spectral stacks, so the stack of the spectrum is unknown"
    ]
    assert plan.folded_copies == ["S_BOTH::spectroscopy"]
    assert list(plan.renamed_stars.values()) == ["S_LONE"]
    assert plan.detections_moved == 1
    assert plan.detections_cleared == 2
    assert plan.orphaned_files == [
        "lights/SPEC/spectra/s_both_old.fits",
        "lights/TWO/spectra/s_ambiguous.fits",
    ]
    assert plan.stars_without_measurements == 2
    assert Path(database).read_bytes() == before
    assert not os.path.exists(database + ".v3-new")


def test_apply_builds_the_new_layout(
    version_2_library: tuple[str, str, dict[str, int]], tmp_path: Path
) -> None:
    """An apply gives a version 3 library with the rows the plan names."""
    database, stacks, keys = version_2_library
    backup_root = tmp_path / "backups"
    report = migrate_library_to_v3(database, stacks, apply=True, backup_root=str(backup_root))
    assert report.applied
    assert _query(database, "SELECT version FROM library_schema") == [(3,)]
    assert _query(database, "SELECT COUNT(*) FROM photometry_measurements") == [(0,)]
    assert _query(database, "SELECT COUNT(*) FROM stellar_objects") == [(5,)]
    assert _query(database, "SELECT COUNT(*) FROM other_table") == [(2,)]
    assert _query(database, "SELECT COUNT(*) FROM targets") == [(3,)]
    assert _query(database, "SELECT COUNT(*) FROM frames") == [(9,)]
    assert _query(database, "SELECT COUNT(*) FROM stacks") == [(5,)]
    assert _query(database, "SELECT version FROM data_versions WHERE kind = 'stars'") == [(5,)]
    stars = dict(_query(database, "SELECT id, star_key FROM stellar_objects"))
    assert sorted(stars) == ["S_AMBIGUOUS", "S_BOTH", "S_LONE", "S_ONE", "S_SPEC"]
    assert stars["S_LONE"] == keys["S_LONE::spectroscopy"]
    assert "light_curve_hash" not in {
        row[1] for row in _query(database, "PRAGMA table_info(stellar_objects)")
    }
    spectra = _query(
        database,
        "SELECT s.id, t.id, p.file_path FROM spectra p JOIN stellar_objects s USING (star_key) "
        "JOIN stacks k USING (stack_key) JOIN targets t ON t.target_key = k.target_key ORDER BY s.id",
    )
    assert spectra == [
        ("S_BOTH", "SPEC", "lights/SPEC/spectra/s_both_new.fits"),
        ("S_LONE", "SPEC", "lights/SPEC/spectra/s_lone.fits"),
        ("S_SPEC", "SPEC", "lights/SPEC/spectra/s_spec.fits"),
    ]
    assert dict(_query(database, "SELECT id, has_spectra FROM stellar_objects")) == {
        "S_AMBIGUOUS": 0,
        "S_BOTH": 1,
        "S_LONE": 1,
        "S_ONE": 0,
        "S_SPEC": 1,
    }
    assert set(
        _query(database, "SELECT has_photometry, light_curve_points, light_curve_lists FROM stellar_objects")
    ) == {(0, 0, 0)}
    (target_ids,) = _query(database, "SELECT target_id FROM stellar_objects WHERE id = 'S_BOTH'")[0]
    assert target_ids == "SPEC,ONE"
    record = json.loads(_query(database, "SELECT data_json FROM stellar_objects WHERE id = 'S_BOTH'")[0][0])
    assert record["targetIds"] == ["SPEC", "ONE"]
    assert not os.path.exists(database + ".v3-new")
    assert not os.path.exists(database + "-wal")


def test_detections_move_only_for_a_target_with_one_stack(
    version_2_library: tuple[str, str, dict[str, int]], tmp_path: Path
) -> None:
    """A one-stack target's star gets a detection row; others stay empty."""
    database, stacks, _ = version_2_library
    migrate_library_to_v3(database, stacks, apply=True, backup_root=str(tmp_path / "backups"))
    rows = _query(
        database,
        "SELECT s.id, t.id, d.xcentroid, d.ycentroid, d.flux, d.radius_px FROM stack_detections d "
        "JOIN stellar_objects s USING (star_key) JOIN stacks k USING (stack_key) "
        "JOIN targets t ON t.target_key = k.target_key",
    )
    assert rows == [("S_ONE", "ONE", 10.5, 20.5, 99.5, 3.0)]
    for record_text in (row[0] for row in _query(database, "SELECT data_json FROM stellar_objects")):
        record = json.loads(record_text)
        assert not {"starData", "flux", "radiusPx"} & record.keys()


def test_apply_backs_up_the_database_and_the_orphaned_files(
    version_2_library: tuple[str, str, dict[str, int]], tmp_path: Path
) -> None:
    """The backup holds the version 2 database and the files no row names."""
    database, stacks, _ = version_2_library
    backup_root = tmp_path / "backups"
    report = migrate_library_to_v3(database, stacks, apply=True, backup_root=str(backup_root))
    assert report.backup_folder is not None
    assert Path(report.backup_folder).parent == backup_root
    backup_database = os.path.join(report.backup_folder, "astrometrics.db")
    assert _query(backup_database, "SELECT version FROM library_schema") == [(2,)]
    assert _query(backup_database, "SELECT COUNT(*) FROM photometry_measurements") == [(6,)]
    assert sorted(report.copied_files) == [
        "lights/SPEC/spectra/s_both_old.fits",
        "lights/TWO/spectra/s_ambiguous.fits",
    ]
    for relative in report.copied_files:
        assert Path(report.backup_folder, "files", *relative.split("/")).is_file()
        assert Path(stacks, *relative.split("/")).is_file()


def test_the_new_file_replaces_the_old_one_by_rename(
    version_2_library: tuple[str, str, dict[str, int]],
) -> None:
    """A program holding the old file keeps it; a new open finds version 3."""
    database, stacks, _ = version_2_library
    old_identity = os.stat(database).st_ino
    migrate_library_to_v3(
        database, stacks, apply=True, backup_root=os.path.join(os.path.dirname(stacks), "b")
    )
    assert os.stat(database).st_ino != old_identity
    connection = sqlite3.connect(database)
    try:
        assert library_schema_version(connection) == 3
    finally:
        connection.close()


def test_another_program_with_the_library_open_stops_the_move(
    version_2_library: tuple[str, str, dict[str, int]],
) -> None:
    """Write-ahead logging cannot be left while another connection is open."""
    database, stacks, _ = version_2_library
    other = sqlite3.connect(database)
    other.execute("SELECT COUNT(*) FROM targets").fetchone()
    try:
        with pytest.raises(StorageError, match="Another program has the library"):
            migrate_library_to_v3(database, stacks, apply=True, backup_root=os.path.join(stacks, "b"))
    finally:
        other.close()
    assert _query(database, "SELECT version FROM library_schema") == [(2,)]


def test_a_database_that_is_not_version_2_is_refused(
    version_2_library: tuple[str, str, dict[str, int]], tmp_path: Path
) -> None:
    """A second run, and a run on any other layout, is refused."""
    database, stacks, _ = version_2_library
    backup_root = str(tmp_path / "backups")
    migrate_library_to_v3(database, stacks, apply=True, backup_root=backup_root)
    for apply in (False, True):
        with pytest.raises(LibrarySchemaError, match="layout version 3"):
            migrate_library_to_v3(database, stacks, apply=apply, backup_root=backup_root)
    other = tmp_path / "old.db"
    connection = sqlite3.connect(other)
    connection.execute("CREATE TABLE targets (id TEXT, data_json TEXT)")
    connection.commit()
    connection.close()
    with pytest.raises(LibrarySchemaError, match="layout version 1"):
        migrate_library_to_v3(str(other), stacks, apply=True, backup_root=backup_root)


def test_a_failed_check_leaves_the_library_as_it_was(
    version_2_library: tuple[str, str, dict[str, int]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new file that fails its check is removed; the old one stays."""
    database, stacks, _ = version_2_library

    def refuse(*_arguments: object) -> None:
        """Fail the way a count check does.

        Raises
        ------
        StorageError
            Always.
        """
        raise StorageError("counts differ")

    monkeypatch.setattr(library_migration_v3, "_check_counts", refuse)
    with pytest.raises(StorageError, match="counts differ"):
        migrate_library_to_v3(database, stacks, apply=True, backup_root=str(tmp_path / "backups"))
    assert _query(database, "SELECT version FROM library_schema") == [(2,)]
    assert _query(database, "SELECT COUNT(*) FROM photometry_measurements") == [(6,)]
    assert not os.path.exists(database + ".v3-new")


def test_the_stores_read_the_new_library_in_todays_shape(
    version_2_library: tuple[str, str, dict[str, int]], tmp_path: Path
) -> None:
    """After the move, stars read with a spectrum and detection values."""
    database, stacks, _ = version_2_library
    migrate_library_to_v3(database, stacks, apply=True, backup_root=str(tmp_path / "backups"))
    forget_checked_databases()
    connection = open_library_database(database)
    connection.close()
    store = StarStore(database, stacks)
    stars = {star.id: star for star in store.get_by_ids(["S_ONE", "S_SPEC", "S_BOTH", "S_LONE"])}
    assert stars["S_ONE"].star_data == {"xcentroid": 10.5, "ycentroid": 20.5, "sharpness": 0.5}
    assert stars["S_ONE"].flux == pytest.approx(99.5)
    assert stars["S_ONE"].radius_px == pytest.approx(3.0)
    assert stars["S_SPEC"].star_data == {}
    assert stars["S_ONE"].photometry.timestamps == []
    assert stars["S_SPEC"].spectroscopy.self_determined_spectral_type == "G"
    assert stars["S_BOTH"].has_spectra
    assert stars["S_LONE"].has_spectra
    assert stars["S_BOTH"].target_ids == ["SPEC", "ONE"]


def test_the_plan_can_be_made_on_an_open_connection(
    version_2_library: tuple[str, str, dict[str, int]],
) -> None:
    """`plan_migration` works on any connection to a version 2 database."""
    database, _, _ = version_2_library
    connection = sqlite3.connect(database)
    try:
        plan = plan_migration(connection)
    finally:
        connection.close()
    assert plan.star_count == 6
