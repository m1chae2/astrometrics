"""Purpose: Test the one-time move of the library database to layout version 5.

Description: Version 5 records the job that made each stack and when its
frames were taken. The tests build a small library with the current code, turn
it back into layout version 4, and then check that a dry run changes nothing,
that an apply fills what the library knows and leaves the rest empty, that a
second run does nothing, that a failure leaves the library as it was, and that
the library claim is respected.
"""

import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from astrometricslib._internal.drivers import library_migration
from astrometricslib._internal.drivers.library_migration import migrate_library
from astrometricslib._internal.drivers.library_tables import (
    LibrarySchemaError,
    TargetStore,
    forget_checked_databases,
    library_schema_version,
    table_row_counts,
)
from astrometricslib.foundation.errors import StorageError
from astrometricslib.foundation.storage.process_locks import LibraryInUseError
from astrometricslib.models.quality.quality_summary import (
    StackingPipelineQualityMetrics,
    StackQualitySummary,
)
from astrometricslib.models.target import (
    FrameRecord,
    StackConfigurationResult,
    StackQualitySummaries,
    Target,
)
from astrometricslib.scripts.migrate_library import run_migration

_KNOWN_JOBS = ("job-summary", "job-rows")
"""The jobs still in the job list."""

_EXPECTED_JOBS = {
    "Luminance": "job-summary",
    "R": "job-rows",
    "G": "",
    "B": "",
}
"""The job each stack of the old library gets, by its filter."""


def _stack(name: str, job_id: str | None = None) -> StackConfigurationResult:
    """Make one stack, whose summary names a job when one is given.

    Parameters
    ----------
    name : `str`
        The stack's filter and file name.
    job_id : `str`, optional
        The job its stacking summary names.

    Returns
    -------
    stack : `StackConfigurationResult`
        The stack.
    """
    quality = StackQualitySummaries()
    if job_id:
        quality.stacking = StackQualitySummary(
            target_id="M 27",
            provenance_activity_id=job_id,
            stacking_metrics=StackingPipelineQualityMetrics(
                is_spectral=False, frames_submitted=2, frames_stacked=2
            ),
        )
    return StackConfigurationResult(
        configuration_key="cam@405mm",
        filter=name,
        camera="cam",
        # Three frames were given to the stacker and two were stacked.
        frames_stacked=3,
        stacked_image=f"/s/{name}.fits",
        quality=quality,
    )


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
            filter=name,
            camera="cam",
            exposure_s=exposure,
            timestamp=start,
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
        "subject_id TEXT, metric TEXT, value REAL, run_id TEXT, job_id TEXT, measured_at TEXT)"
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
    TargetStore(database).save([Target(id="M 27", frames=frames, stacks=stacks)])
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("DROP INDEX stacks_job_id")
        connection.execute("ALTER TABLE stacks DROP COLUMN job_id")
        connection.execute("ALTER TABLE stacks DROP COLUMN mid_exposure_timestamp")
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

    (target,) = TargetStore(database).load()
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
