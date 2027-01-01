"""Purpose: Test the one-time move of the library database to layout version 5.

Description: Version 5 records the job that made each stack and when its
frames were taken, names a stack's equipment by its configuration, keeps
asteroid results on the searched stack, gives each frame its new form, and
drops target columns nothing reads and the rows of removed metrics.
The tests build a small library with the current code, turn it back into layout
version 4, and then check that a dry run changes nothing, that an apply fills
what the library knows and leaves the rest empty, that no star result is lost,
that a second run does nothing, that a failure leaves the library as it was,
and that a library another program holds, has open or writes to is refused.
"""

import json
import math
import os
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from astropy.coordinates import Angle, SkyCoord

from astrometricslib._internal.drivers import library_migration
from astrometricslib._internal.drivers.library_migration import CUT_METRICS, migrate_library
from astrometricslib._internal.drivers.library_tables import (
    LibrarySchemaError,
    TargetStore,
    _frame_values,
    forget_checked_databases,
    library_schema_version,
    table_row_counts,
)
from astrometricslib._internal.drivers.local_catalogs import openngc_objects, stellarium_objects
from astrometricslib.foundation.errors import StorageError
from astrometricslib.foundation.storage.process_locks import LibraryInUseError
from astrometricslib.models.moving_object import AsteroidDetectionCandidate, CascadeStage
from astrometricslib.models.quality.quality_summary import (
    AsteroidDetectionPipelineQualityMetrics,
    AsteroidDetectionQualitySummary,
    StackingPipelineQualityMetrics,
    StackQualitySummary,
)
from astrometricslib.models.target import (
    FrameCapture,
    FrameRecord,
    Stack,
    Target,
)
from astrometricslib.pipelines.shared.provenance_recording import stacked_image_entity_id
from astrometricslib.pipelines.shared.quality.metric_registry import metrics
from astrometricslib.scripts.migrate_library import run_migration
from astrometricslib.utilities.test.test_target_shape import STELLARIUM_TEXT

_KNOWN_JOBS = ("job-summary", "job-rows")
"""The jobs still in the job list."""

_EXPECTED_JOBS = {
    "Luminance": "job-summary",
    "R": "job-rows",
    "G": None,
    "B": None,
}
"""The job each stack of the old library gets, by its filter."""

_VERSION_4_STACKS = """CREATE TABLE stacks (
  stack_key INTEGER PRIMARY KEY,
  target_key INTEGER NOT NULL REFERENCES targets(target_key) ON DELETE CASCADE,
  position INTEGER NOT NULL,
  configuration_key TEXT NOT NULL, filter TEXT NOT NULL,
  configuration_id TEXT, camera TEXT NOT NULL, focal_length_mm REAL,
  frames_stacked INTEGER NOT NULL, stacked_image TEXT NOT NULL,
  quality_json TEXT NOT NULL,
  extra_json TEXT,
  UNIQUE (target_key, configuration_key, filter)
) STRICT"""
"""The stacks table of layout version 4."""


_VERSION_4_FRAMES = """CREATE TABLE frames (
  frame_key INTEGER PRIMARY KEY,
  target_key INTEGER NOT NULL REFERENCES targets(target_key) ON DELETE CASCADE,
  position INTEGER NOT NULL,
  path TEXT NOT NULL, role TEXT NOT NULL, filter TEXT NOT NULL,
  gain INTEGER, "offset" INTEGER NOT NULL, exposure_s REAL NOT NULL, timestamp REAL,
  camera TEXT NOT NULL, telescope TEXT NOT NULL, date TEXT NOT NULL, pier_side TEXT,
  airmass REAL, altitude_deg REAL, azimuth_deg REAL, pixel_scale_arcsec REAL, focal_length_mm REAL,
  configuration_id TEXT, binning INTEGER, sensor_temperature_c REAL,
  focuser_position INTEGER, focuser_temperature_c REAL,
  file_size INTEGER, file_modified_ns INTEGER, header_fields_version INTEGER,
  quality_measured_file_size INTEGER, quality_measured_file_modified_ns INTEGER,
  quality_measured_metric_set TEXT,
  measurements_json TEXT NOT NULL,
  extra_json TEXT,
  UNIQUE (target_key, path)
) STRICT"""
"""The frames table of layout version 4."""

_FULL_FRAME = {
    "path": "/f/lights/M 27/R_2.fits",
    "role": "LIGHT",
    "filter": "R",
    "gain": 800,
    "offset": 0,
    "exposure_s": 10.0,
    "timestamp": 1791088413.566,
    "camera": "cam",
    "telescope": "scope",
    "date": "2026-10-04 00:33:33",
    "pier_side": "EAST",
    "airmass": 1.25,
    "altitude_deg": 53.0,
    "azimuth_deg": 121.5,
    "pixel_scale_arcsec": 1.92,
    "focal_length_mm": 405.0,
    "configuration_id": "setup-1",
    "binning": 1,
    "sensor_temperature_c": -10.5,
    "focuser_position": 29987,
    "focuser_temperature_c": 18.25,
    "file_size": 11,
    "file_modified_ns": 12,
    "header_fields_version": 1,
    "quality_measured_file_size": 13,
    "quality_measured_file_modified_ns": 14,
    "quality_measured_metric_set": "abc",
    "measurements_json": json.dumps({
        "backgroundLevel": 812.5,
        "backgroundLevelMethod": 2,
        "saturatedPixelFraction": 0.001,
        "saturatedPixelFractionLimitAdu": 65000.0,
        "measuredFwhmPx": None,
        "registrationFwhmXPx": 3.25,
        "registrationWeightedFwhmPx": 3.5,
        "registrationRoundness": 0.9,
        "registrationQuality": 0.0,
        "registrationBackgroundLevel": 0.02,
        "registrationRotationDeg": 0.001,
        "registrationStarCount": 42,
        "registrationDxPx": 1.5,
        "registrationDyPx": -2.5,
    }),
}
"""A version 4 frame row in which every column has a value."""


_VERSION_4_TARGET_COLUMNS = {
    "image_type": "TEXT NOT NULL DEFAULT 'target_image'",
    "ra": "TEXT NOT NULL DEFAULT '19 59 36.36'",
    "dec": "TEXT NOT NULL DEFAULT '22 43 16.31'",
    "field_of_view": "TEXT NOT NULL DEFAULT '0′'",
    "main_camera": "TEXT NOT NULL DEFAULT 'cam'",
    "main_scope": "TEXT NOT NULL DEFAULT 'scope'",
    "exposure_s": "REAL NOT NULL DEFAULT 90.0",
    "asteroid_detection_json": "TEXT NOT NULL DEFAULT '{}'",
}
"""The columns of the targets table that only layout version 4 has."""


def _stack(name: str, job_id: str | None = None) -> Stack:
    """Make one stack, whose summary names a job when one is given.

    Parameters
    ----------
    name : `str`
        The stack's filter and file name.
    job_id : `str`, optional
        The job its stacking summary names.

    Returns
    -------
    stack : `Stack`
        The stack.
    """
    stack = Stack(configuration_id="cam@405mm", filter=name, stacked_image=f"/s/{name}.fits")
    if job_id:
        stack._runs.stacking = StackQualitySummary(
            target_id="M 27",
            provenance_activity_id=job_id,
            stacking_metrics=StackingPipelineQualityMetrics(
                is_spectral=False, frames_submitted=2, frames_stacked=2
            ),
        )
    return stack


def _frames(name: str) -> list[FrameRecord]:
    """Make the three frames of one filter.

    Parameters
    ----------
    name : `str`
        The filter.

    Returns
    -------
    frames : `list` [`FrameRecord`]
        Frames of 10 s, 30 s and 10 s. Only the first two are ever stacked.
    """
    return [
        FrameRecord(
            path=f"/f/lights/M 27/{name}_{index}.fits",
            capture=FrameCapture(filter=name, camera="cam", exposure_s=exposure, started_at=start),
        )
        for index, (start, exposure) in enumerate([(0.0, 10.0), (100.0, 30.0), (5000.0, 10.0)])
    ]


def _add_quality_rows(connection: sqlite3.Connection) -> None:
    """Add the quality rows the stacking runs left.

    The ``Luminance`` stack's run names both its frames. The ``R`` stack's
    newest run names both too. The ``G`` stack's run names only one, and the
    ``B`` stack has no rows.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        The library database.
    """
    connection.execute(
        "CREATE TABLE quality_measurements (row_id INTEGER PRIMARY KEY, subject_level TEXT, "
        "subject_id TEXT, metric TEXT, value REAL, uncertainty REAL, run_id TEXT, job_id TEXT, "
        "measured_at TEXT)"
    )
    made = "stacking.frames_stacked_count"
    rows = [
        ("stack", "M 27/Luminance.fits", made, 2, "job-summary", "2026-01-01"),
        ("stack", "M 27/R.fits", made, 2, "job-old", "2026-01-01"),
        ("stack", "M 27/R.fits", made, 2, "job-rows", "2026-02-01"),
        # A later measurement of the stack, which did not make it.
        ("stack", "M 27/R.fits", "stacking.other", 2, "job-summary", "2026-03-01"),
        ("stack", "M 27/G.fits", made, 2, "job-pruned", "2026-01-01"),
    ]
    for name, run_id, members in (
        ("Luminance", "job-summary", 2),
        ("R", "job-rows", 2),
        ("G", "job-pruned", 1),
    ):
        rows += [
            ("frame", f"M 27/{name}_{index}.fits", "stacking.frame_weight", 1, run_id, "2026-01-01")
            for index in range(members)
        ]
    connection.executemany(
        "INSERT INTO quality_measurements (subject_level, subject_id, metric, value, run_id, job_id, "
        "measured_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [(level, subject, metric, value, run, run, at) for level, subject, metric, value, run, at in rows],
    )


def _turn_stacks_back(connection: sqlite3.Connection) -> None:
    """Give the library the stacks and target columns of version 4.

    Each stack has a camera and a frame count, and only the ``R`` stack names
    its configuration. A star was detected on the ``R`` stack, and has a
    spectrum from it.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        The library database.
    """
    rows = connection.execute(
        "SELECT stack_key, target_key, position, filter, stacked_image, quality_json FROM stacks"
    ).fetchall()
    connection.execute("DROP TABLE stacks")
    connection.execute(_VERSION_4_STACKS)
    connection.executemany(
        "INSERT INTO stacks (stack_key, target_key, position, filter, stacked_image, quality_json, "
        "configuration_key, camera, focal_length_mm, frames_stacked, configuration_id) "
        "VALUES (?, ?, ?, ?, ?, ?, 'cam@405mm', 'cam', 405.0, 3, CASE WHEN ?4 = 'R' THEN 'setup-1' END)",
        rows,
    )
    for column in ("minor_axis_arcmin", "position_angle_deg"):
        connection.execute(f"ALTER TABLE targets DROP COLUMN {column}")
    for column, kind in _VERSION_4_TARGET_COLUMNS.items():
        connection.execute(f"ALTER TABLE targets ADD COLUMN {column} {kind}")
    # A target whose position was never set sat at 0, 0.
    connection.execute("UPDATE targets SET ra_deg = 0.0, dec_deg = 0.0 WHERE ra_deg IS NULL")
    connection.execute("CREATE TABLE observatory_configurations (id TEXT, configuration_key TEXT)")
    connection.execute("INSERT INTO observatory_configurations VALUES ('setup-1', 'cam@405mm')")
    connection.execute(
        "INSERT INTO stellar_objects (star_key, id, has_spectra, has_photometry, data_json) "
        "VALUES (1, 'star', 1, 0, '{}')"
    )
    connection.execute(
        "INSERT INTO stack_detections (star_key, stack_key, flux) "
        "SELECT 1, stack_key, 9.0 FROM stacks WHERE filter = 'R'"
    )
    connection.execute(
        "INSERT INTO spectra (star_key, stack_key, point_count, result_json, updated_at) "
        "SELECT 1, stack_key, 10, '{}', 'now' FROM stacks WHERE filter = 'R'"
    )


def _turn_frames_back(connection: sqlite3.Connection) -> None:
    """Give the library the frames table of version 4.

    One frame has a value in every column (`_FULL_FRAME`) and one light-curve
    point. One has an unknown camera and an airmass that is not a number.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        The library database.
    """
    rows = connection.execute(
        "SELECT frame_key, target_key, position, path, filter, exposure_s, started_at FROM frames"
    ).fetchall()
    connection.execute("DROP TABLE frames")
    connection.execute(_VERSION_4_FRAMES)
    connection.executemany(
        "INSERT INTO frames (frame_key, target_key, position, path, filter, exposure_s, timestamp, role, "
        'gain, "offset", camera, telescope, date, measurements_json) '
        "VALUES (?, ?, ?, ?, ?, ?, ?, 'LIGHT', 800, 0, 'cam', 'scope', '1970-01-01 00:00:00', '{}')",
        rows,
    )
    assignments = ", ".join(f'"{column}" = ?' for column in _FULL_FRAME)
    connection.execute(
        # ruff: ignore[suspicious-sql-string-construction] -- constant column names
        f"UPDATE frames SET {assignments} WHERE path = ?",
        [*_FULL_FRAME.values(), _FULL_FRAME["path"]],
    )
    connection.execute(
        "UPDATE frames SET camera = 'Unknown', extra_json = '{\"airmass\": NaN}' WHERE path LIKE '%/B_2.fits'"
    )
    connection.execute(
        "INSERT INTO photometry_measurements (star_key, frame_key, time_bjd_tdb, flux) "
        "SELECT 1, frame_key, 2461300.5, 7.0 FROM frames WHERE path = ?",
        (_FULL_FRAME["path"],),
    )


def _name_searched_stack(database: str, stacked_image: str) -> None:
    """Give the target an asteroid result that names the image it searched.

    Parameters
    ----------
    database : `str`
        The version 4 library.
    stacked_image : `str`
        The searched image.
    """
    candidate = AsteroidDetectionCandidate(
        id="mover", target_id="M 27", cascade_stage=CascadeStage.RATE_LINEARITY_CONFIRMED
    )
    summary = AsteroidDetectionQualitySummary(
        target_id="M 27",
        upstream_entity_id=stacked_image_entity_id("M 27", stacked_image),
        asteroid_detection_metrics=AsteroidDetectionPipelineQualityMetrics(
            frames_with_wcs_estimate=3,
            frames_excluded_missing_pointing_metadata=0,
            candidates_detected=1,
            candidates_persistence_confirmed=1,
            candidates_rate_linearity_confirmed=1,
            candidates_ephemeris_matched=0,
        ),
    )
    result = {
        "candidates": [candidate.model_dump(mode="json", by_alias=True)],
        "qualitySummary": summary.model_dump(mode="json", by_alias=True),
    }
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute(
            "UPDATE targets SET asteroid_detection_json = ? WHERE id = 'M 27'", (json.dumps(result),)
        )


@pytest.fixture
def library(tmp_path: Path) -> tuple[str, str]:
    """Build a small library in layout version 4, with its job list.

    Parameters
    ----------
    tmp_path : `pathlib.Path`
        The test's temporary folder.

    Returns
    -------
    paths : `tuple` [`str`, `str`]
        The library database and the database that holds the job list.
    """
    forget_checked_databases()
    database = str(tmp_path / "library" / "astrometrics.db")
    stacks = [
        _stack("Luminance", "job-summary"),
        _stack("R"),
        _stack("G", "job-pruned"),
        _stack("B"),
    ]
    frames = [frame for stack in stacks for frame in _frames(stack.filter)]
    target = Target(
        id="M 27",
        name="Dumbbell Nebula",
        sky=SkyCoord(299.9015, 22.72119722222222, unit="deg"),
        catalog={"object_type": "PN", "major_axis": Angle(6.7, "arcmin")},
        frames=frames,
        stacks=stacks,
    )
    TargetStore(database).save([target, Target(id="Dark")])
    with closing(sqlite3.connect(database)) as connection, connection:
        _turn_stacks_back(connection)
        _turn_frames_back(connection)
        connection.execute("UPDATE library_schema SET version = 4")
        _add_quality_rows(connection)
    logs = str(tmp_path / "library" / "astrometrics_log.db")
    with closing(sqlite3.connect(logs)) as connection, connection:
        connection.execute("CREATE TABLE processing_jobs (id TEXT PRIMARY KEY)")
        connection.executemany("INSERT INTO processing_jobs VALUES (?)", [(job,) for job in _KNOWN_JOBS])
    forget_checked_databases()
    return database, logs


def _contents(database: str) -> tuple[int | None, dict[str, int], list[str]]:
    """Read what tells whether a library changed.

    Parameters
    ----------
    database : `str`
        The database file.

    Returns
    -------
    contents : `tuple`
        The layout version, the row counts and the table definitions.
    """
    with closing(sqlite3.connect(database)) as connection:
        definitions = [
            str(row[0])
            for row in connection.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY name")
        ]
        return library_schema_version(connection), table_row_counts(connection), definitions


def test_a_dry_run_counts_the_jobs_and_changes_nothing(library: tuple[str, str], tmp_path: Path) -> None:
    """The plan says where each job comes from; the library is unchanged."""
    database, logs = library
    before = _contents(database)

    report = migrate_library(database, logs, backup_root=str(tmp_path / "backup"))

    plan = report.plan
    assert not report.applied
    assert (plan.stack_count, plan.from_summary_count, plan.from_quality_count) == (4, 1, 1)
    assert (plan.job_gone_count, plan.unknown_count) == (1, 1)
    assert len(plan.stack_times) == 2
    assert _contents(database) == before
    assert not (tmp_path / "backup").exists()


def test_apply_fills_the_known_jobs_and_backs_up(library: tuple[str, str], tmp_path: Path) -> None:
    """Known jobs are filled in, the rest stay empty, and nothing is lost."""
    database, logs = library
    version, counts, _ = _contents(database)

    report = migrate_library(database, logs, apply=True, backup_root=str(tmp_path / "backup"))

    (target,) = TargetStore(database).load(["M 27"])
    assert {stack.filter: stack.job_id for stack in target.stacks} == _EXPECTED_JOBS
    # (5 s x 10 + 115 s x 30) / 40; the third frame was never stacked.
    assert {stack.filter: stack._mid_exposure_timestamp for stack in target.stacks} == {
        "Luminance": 87.5,
        "R": 87.5,
        "G": None,
        "B": None,
    }
    after_version, after_counts, _ = _contents(database)
    assert (version, after_version) == (4, 5)
    assert {name: after_counts[name] for name in counts} == {
        **counts,
        "data_versions": after_counts["data_versions"],
    }
    assert report.backup_folder is not None
    assert _contents(os.path.join(report.backup_folder, "astrometrics.db"))[0] == 4


def test_the_targets_keep_what_the_library_still_reads(library: tuple[str, str], tmp_path: Path) -> None:
    """Dropped columns go, a position never set is emptied, the rest stays."""
    database, logs = library

    plan = migrate_library(database, logs, apply=True, backup_root=str(tmp_path / "backup")).plan

    assert plan.placeholder_targets == ["Dark"]
    target, dark = TargetStore(database).load()
    assert (target.name, target.sky.ra.deg, target.sky.dec.deg) == (
        "Dumbbell Nebula",
        299.9015,
        22.72119722222222,
    )
    assert (target.catalog.object_type, target.catalog.major_axis.arcmin) == ("PN", 6.7)
    assert (target.catalog.minor_axis, target.catalog.position_angle) == (None, None)
    assert target.exposure_s == sum(frame.capture.exposure_s for frame in target.frames) > 0
    assert (dark.sky, dark.catalog) == (None, None)
    with closing(sqlite3.connect(database)) as connection:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(targets)")}
    assert not columns & set(_VERSION_4_TARGET_COLUMNS)


@pytest.mark.parametrize("has_catalog", [True, False])
def test_a_nebula_gets_its_shape_when_the_catalog_is_there(
    library: tuple[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    has_catalog: bool,
) -> None:
    """The dry run counts the shapes the apply stores; no file is no error."""
    database, _ = library
    folder = tmp_path / "catalogs"
    monkeypatch.setattr(openngc_objects, "catalog_cache_directory", lambda: folder)
    monkeypatch.setattr(stellarium_objects, "catalog_cache_directory", lambda: folder)
    if has_catalog:
        path = folder / stellarium_objects.STELLARIUM_RELATIVE_PATH
        path.parent.mkdir(parents=True)
        path.write_text(STELLARIUM_TEXT, encoding="utf-8")

    assert run_migration(["--database", database]) == 0
    dry_run = capsys.readouterr().out
    assert run_migration(["--database", database, "--apply", "--backup-root", str(tmp_path / "bk")]) == 0
    applied = capsys.readouterr().out

    count = int(has_catalog)
    assert f"would get their true shape: {count}" in dry_run
    assert f"got their true shape: {count}" in applied
    assert ("--only stellarium" in dry_run) is not has_catalog
    (target,) = TargetStore(database).load(["M 27"])
    assert target.catalog is not None
    assert target.catalog.major_axis.arcmin == pytest.approx(6.7)
    width, angle = target.catalog.minor_axis, target.catalog.position_angle
    if has_catalog:
        assert (width.arcmin, angle.deg) == pytest.approx((5.6, 95.0))
    else:
        assert (width, angle) == (None, None)


def test_a_position_kept_only_as_text_is_refused(library: tuple[str, str], tmp_path: Path) -> None:
    """The text would be lost, so the move stops before it changes anything."""
    database, logs = library
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("UPDATE targets SET ra = 'nowhere', ra_deg = NULL WHERE id = 'M 27'")
    before = _contents(database)

    with pytest.raises(StorageError, match="M 27: nowhere"):
        migrate_library(database, logs, apply=True, backup_root=str(tmp_path / "backup"))

    assert _contents(database) == before


def test_the_stacks_are_named_by_their_configuration(library: tuple[str, str], tmp_path: Path) -> None:
    """A stack with no configuration gets the one with its camera and optic.

    The star's detection and spectrum stay with their stack, and the tables
    are those of a new library.
    """
    database, logs = library

    report = migrate_library(database, logs, apply=True, backup_root=str(tmp_path / "backup"))

    assert (len(report.plan.found_configurations), report.plan.no_configuration_count) == (3, 0)
    (target,) = TargetStore(database).load(["M 27"])
    assert [(stack.target_id, stack.configuration_id) for stack in target.stacks] == [("M 27", "setup-1")] * 4
    counts = {stack.filter: len(stack.detections) for stack in target.stacks}
    assert counts == {"Luminance": 0, "R": 1, "G": 0, "B": 0}
    new_library = str(tmp_path / "new" / "astrometrics.db")
    TargetStore(new_library).save([Target(id="M 1")])
    for table in ("stacks", "targets"):
        found = []
        for path in (database, new_library):
            with closing(sqlite3.connect(path)) as connection:
                rows = connection.execute("SELECT * FROM pragma_table_info(?)", (table,)).fetchall()
                found.append({row[1:] for row in rows})
        assert found[0] == found[1]


def test_a_stack_with_no_known_setup_keeps_an_empty_one(library: tuple[str, str], tmp_path: Path) -> None:
    """One such stack for each filter is moved; a second one is refused."""
    database, logs = library
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("UPDATE stacks SET configuration_key = '' WHERE filter = 'G'")

    report = migrate_library(database, logs)
    assert report.plan.no_configuration_count == 1

    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute(
            "UPDATE stacks SET configuration_key = 'other', filter = 'G' WHERE filter = 'Luminance'"
        )
    with pytest.raises(StorageError, match="a second stack with the same configuration and filter: M 27"):
        migrate_library(database, logs, apply=True, backup_root=str(tmp_path / "backup"))


def test_asteroid_results_move_to_the_searched_stack(library: tuple[str, str], tmp_path: Path) -> None:
    """The result goes to the stack its summary names."""
    database, logs = library
    _name_searched_stack(database, "/s/R.fits")

    report = migrate_library(database, logs, apply=True, backup_root=str(tmp_path / "backup"))

    assert report.plan.dropped_candidates == {}
    (target,) = TargetStore(database).load(["M 27"])
    found = {stack.filter: [candidate.id for candidate in stack.asteroids] for stack in target.stacks}
    assert found == {"Luminance": [], "R": ["mover"], "G": [], "B": []}
    summaries = [stack._runs.asteroids for stack in target.stacks if stack._runs.asteroids]
    assert [summary.asteroid_detection_metrics.candidates_detected for summary in summaries] == [1]


def test_asteroid_candidates_of_no_stack_are_dropped(library: tuple[str, str], tmp_path: Path) -> None:
    """Candidates whose image is no stack are counted and dropped."""
    database, logs = library
    _name_searched_stack(database, "/s/gone.fits")

    report = migrate_library(database, logs, apply=True, backup_root=str(tmp_path / "backup"))

    assert report.plan.dropped_candidates == {"M 27": 1}
    (target,) = TargetStore(database).load(["M 27"])
    assert not any(stack.asteroids for stack in target.stacks)


def test_rows_of_removed_metrics_are_deleted(library: tuple[str, str], tmp_path: Path) -> None:
    """Only the removed metrics lose their rows, and none is still in use."""
    assert not {spec.name for spec in metrics()} & set(CUT_METRICS)
    database, logs = library
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.executemany(
            "INSERT INTO quality_measurements (subject_level, subject_id, metric) "
            "VALUES ('stack', 'M 27/x', ?)",
            [(metric,) for metric in CUT_METRICS],
        )
    kept = _contents(database)[1]["quality_measurements"] - len(CUT_METRICS)

    report = migrate_library(database, logs, apply=True, backup_root=str(tmp_path / "backup"))

    assert report.plan.cut_row_count == len(CUT_METRICS) == 251
    assert _contents(database)[1]["quality_measurements"] == kept


def test_every_value_of_a_frame_is_kept(library: tuple[str, str], tmp_path: Path) -> None:
    """Each version 4 value is found under its new name, and nothing else."""
    database, logs = library

    report = migrate_library(database, logs, apply=True, backup_root=str(tmp_path / "backup"))

    assert (report.plan.frame_count, report.plan.unnamed_camera_count) == (12, 1)
    frames = {frame.path: frame for frame in TargetStore(database).load(["M 27"])[0].frames}
    frame = frames[str(_FULL_FRAME["path"])]
    assert frame.model_dump(mode="python") == {
        "path": _FULL_FRAME["path"],
        "target_id": "M 27",
        "configuration_id": "setup-1",
        "exclusion": None,
        "capture": {
            "started_at": datetime(2026, 10, 4, 4, 33, 33, 566000, tzinfo=UTC),
            "exposure_s": 10.0,
            "filter": "R",
            "gain": 800,
            "offset": 0,
            "binning": 1,
            "camera": "cam",
            "focal_length_mm": 405.0,
            "pixel_scale_arcsec": 1.92,
            "sensor_temperature_c": -10.5,
            "focuser_position": 29987,
            "focuser_temperature_c": 18.25,
        },
        "pointing": {"altitude_deg": 53.0, "azimuth_deg": 121.5, "airmass": 1.25, "pier_side": "EAST"},
        "quality": {
            "star_width_px": 3.25,
            "star_roundness": 0.9,
            "sky_level_adu": 812.5,
            "saturated_fraction": 0.001,
            # A library in the old layout has none of these.
            "sky_glow": None,
            "sensitivity_mag": None,
            "saturated_star_fraction": None,
            "drift_px": None,
            "verdict": None,
        },
    }
    assert frame.__pydantic_private__ == {
        "_file_size": 11,
        "_file_modified_ns": 12,
        "_header_fields_version": 1,
        "_quality_measured_file_size": 13,
        "_quality_measured_file_modified_ns": 14,
        "_quality_measured_metric_set": "abc",
        "_kept_by_hand": False,
    }
    assert frame.quality.__pydantic_private__ == {
        "_star_width_method": None,
        "_sky_level_method": 2,
        "_saturated_fraction_limit_adu": 65000.0,
        "_registration_dx_px": 1.5,
        "_registration_dy_px": -2.5,
    }
    unnamed = frames["/f/lights/M 27/B_2.fits"]
    assert unnamed.capture.camera is None
    assert unnamed.pointing.airmass is not None and math.isnan(unnamed.pointing.airmass)


def test_a_light_curve_point_keeps_its_frame(library: tuple[str, str], tmp_path: Path) -> None:
    """The points still point at their frame after the table is rebuilt."""
    database, logs = library

    migrate_library(database, logs, apply=True, backup_root=str(tmp_path / "backup"))

    with closing(sqlite3.connect(database)) as connection:
        found = connection.execute(
            "SELECT path, flux FROM photometry_measurements JOIN frames USING (frame_key)"
        ).fetchall()
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    assert found == [(_FULL_FRAME["path"], 7.0)]


def test_a_save_after_the_move_rewrites_no_frame(library: tuple[str, str], tmp_path: Path) -> None:
    """The moved rows are written the way a save writes them."""
    database, logs = library
    migrate_library(database, logs, apply=True, backup_root=str(tmp_path / "backup"))

    target = TargetStore(database).load(["M 27"])[0]
    with closing(sqlite3.connect(database)) as connection:
        connection.row_factory = sqlite3.Row
        stored = {row["path"]: dict(row) for row in connection.execute("SELECT * FROM frames")}

    for frame in target.frames:
        values = _frame_values(frame)
        assert values == {name: stored[frame.path][name] for name in values}


def test_a_calibration_frame_in_a_target_is_refused(library: tuple[str, str], tmp_path: Path) -> None:
    """A frame no longer says its kind, so only light frames can move."""
    database, logs = library
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("UPDATE frames SET role = 'DARK' WHERE path LIKE '%/B_2.fits'")

    with pytest.raises(StorageError, match="not light frames"):
        migrate_library(database, logs, apply=True, backup_root=str(tmp_path / "backup"))
    assert _contents(database)[0] == 4


def test_a_second_run_does_nothing(library: tuple[str, str], tmp_path: Path) -> None:
    """A library already moved is refused, and the script says it is done."""
    database, logs = library
    migrate_library(database, logs, apply=True, backup_root=str(tmp_path / "backup"))
    moved = _contents(database)

    with pytest.raises(LibrarySchemaError):
        migrate_library(database, logs, apply=True, backup_root=str(tmp_path / "again"))
    assert run_migration(["--database", database, "--apply"]) == 0
    assert _contents(database) == moved
    assert not (tmp_path / "again").exists()


def test_a_failure_leaves_the_library_as_it_was(
    library: tuple[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A check that fails after the changes rolls all of them back."""
    database, logs = library
    before = _contents(database)

    def refuse(*arguments: object) -> None:
        """Fail the check.

        Parameters
        ----------
        *arguments : `object`
            Not used.

        Raises
        ------
        StorageError
            Always.
        """
        raise StorageError("refused")

    monkeypatch.setattr(library_migration, "_check_result", refuse)

    with pytest.raises(StorageError, match="refused"):
        migrate_library(database, logs, apply=True, backup_root=str(tmp_path / "backup"))
    assert _contents(database) == before


def test_a_claimed_library_is_left_alone(
    library: tuple[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When another program holds the library, nothing is changed."""
    database, logs = library
    before = _contents(database)

    def refuse() -> None:
        """Refuse the claim.

        Raises
        ------
        LibraryInUseError
            Always.
        """
        raise LibraryInUseError("The library is in use.")

    monkeypatch.setattr(library_migration, "claim_library", refuse)

    with pytest.raises(LibraryInUseError):
        migrate_library(database, logs, apply=True, backup_root=str(tmp_path / "backup"))
    assert _contents(database) == before
    assert not (tmp_path / "backup").exists()


def test_a_library_another_program_has_open_is_refused(library: tuple[str, str], tmp_path: Path) -> None:
    """A reader that takes no claim still stops the move."""
    database, logs = library
    with closing(sqlite3.connect(database)) as other:
        other.execute("PRAGMA journal_mode=WAL")
        other.execute("SELECT COUNT(*) FROM targets").fetchone()
        before = _contents(database)

        with pytest.raises(StorageError, match="Another program has the library database"):
            migrate_library(database, logs, apply=True, backup_root=str(tmp_path / "backup"))

        assert _contents(database) == before
    assert not (tmp_path / "backup").exists()


def test_a_library_another_program_writes_to_is_refused(
    library: tuple[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A write that does not end in time stops the move."""
    monkeypatch.setattr(library_migration, "LOCK_WAIT_SECONDS", 0.1)
    database, logs = library
    with closing(sqlite3.connect(database, isolation_level=None)) as other:
        other.execute("PRAGMA journal_mode=DELETE")
        before = _contents(database)
        other.execute("BEGIN IMMEDIATE")

        with pytest.raises(StorageError, match="is writing to the library database"):
            migrate_library(database, logs, apply=True, backup_root=str(tmp_path / "backup"))

        other.execute("ROLLBACK")
    assert _contents(database) == before
    assert not (tmp_path / "backup").exists()
