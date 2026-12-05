"""Purpose: Test the December 2026 migration of the stored target records.

Description: Each test builds a small library database in a temporary folder
with target records of the old shape (a photometry summary on the target),
runs the migration and checks the records, the backup, the read-only dry run
and that a second run changes nothing.
"""

import json
import sqlite3
from pathlib import Path

import pytest

from astrometricslib.scripts import migrate_library_2026_12 as migration


def _photometry(
    path: str | None, configuration_id: str | None = None, created_at: str = "2026-11-01"
) -> dict:
    """Build an old target-level photometry summary.

    Parameters
    ----------
    path : `str` or `None`
        The stack file its ``stacksUsed`` names; `None` for an empty list.
    configuration_id : `str`, optional
        The configuration its ``stacksUsed`` names.
    created_at : `str`, optional
        When it was made.

    Returns
    -------
    summary : `dict`
        The stored summary.
    """
    used = [] if path is None else [{"configurationId": configuration_id, "path": path}]
    return {
        "pipelineName": "photometry",
        "targetId": "T",
        "createdAt": created_at,
        "photometryMetrics": {"framesProcessed": 7},
        "stacksUsed": used,
    }


def _stack(
    path: str, configuration_id: str = "c1", made_at: str = "2026-10-01", filter_name: str = "L"
) -> dict:
    """Build a stored stack entry.

    Parameters
    ----------
    path : `str`
        Its file.
    configuration_id : `str`, optional
        Its configuration.
    made_at : `str`, optional
        Its stacking summary's ``createdAt``.
    filter_name : `str`, optional
        Its filter.

    Returns
    -------
    stack : `dict`
        The stored entry.
    """
    return {
        "configurationKey": "Cam@400mm",
        "configurationId": configuration_id,
        "filter": filter_name,
        "stackedImage": path,
        "quality": {"stacking": {"createdAt": made_at}},
    }


RECORDS = {
    "By path": {
        "id": "By path",
        "stacks": [_stack("/s/a.fits"), _stack("/s/b.fits", made_at="2026-10-05")],
        "quality": {"photometry": _photometry("/s/a.fits", "c1")},
    },
    "By configuration": {
        "id": "By configuration",
        "stacks": [
            _stack("/s/old.fits", made_at="2026-09-01"),
            _stack("/s/new.fits", made_at="2026-10-01"),
            _stack("/s/spec.fits", made_at="2026-12-01", filter_name="Star Analyzer 200"),
            _stack("/s/other.fits", configuration_id="c2", made_at="2026-12-01"),
        ],
        "quality": {"photometry": _photometry("/s/gone.fits", "c1")},
    },
    "No match": {
        "id": "No match",
        "stacks": [_stack("/s/a.fits")],
        "quality": {"photometry": _photometry("/s/gone.fits", "c9")},
    },
    "Empty quality": {"id": "Empty quality", "stacks": [], "quality": {"photometry": None}},
    "Already new": {"id": "Already new", "stacks": [_stack("/s/a.fits")]},
}


def make_library(folder: Path) -> Path:
    """Build a library database holding the test records.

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
    connection.execute("CREATE TABLE targets (id TEXT PRIMARY KEY, data_json TEXT)")
    connection.executemany(
        "INSERT INTO targets VALUES (?, ?)",
        [(target_id, json.dumps(record)) for target_id, record in RECORDS.items()] + [("Broken", "not json")],
    )
    connection.commit()
    connection.close()
    return database


def read_records(database: Path) -> dict[str, dict]:
    """Read back the stored records that are JSON.

    Parameters
    ----------
    database : `pathlib.Path`
        The database file.

    Returns
    -------
    records : `dict` [`str`, `dict`]
        Each target's record, by id.
    """
    connection = sqlite3.connect(database)
    try:
        rows = connection.execute("SELECT id, data_json FROM targets").fetchall()
    finally:
        connection.close()
    return {target_id: json.loads(text) for target_id, text in rows if text != "not json"}


def test_the_summary_moves_onto_the_stack_whose_file_it_used() -> None:
    """The stack with the ``stacksUsed`` file gets the summary, no list."""
    outcome = migration.move_photometry_summary_onto_stack(RECORDS["By path"])

    assert outcome.document is not None and not outcome.problem
    assert "quality" not in outcome.document
    first, second = outcome.document["stacks"]
    assert first["quality"]["photometry"]["photometryMetrics"] == {"framesProcessed": 7}
    assert "stacksUsed" not in first["quality"]["photometry"]
    assert first["quality"]["stacking"] == {"createdAt": "2026-10-01"}
    assert "photometry" not in second["quality"]
    assert "quality" in RECORDS["By path"]


def test_without_the_file_the_newest_image_stack_of_the_configuration_is_used() -> None:
    """Spectra and other configurations are passed over."""
    outcome = migration.move_photometry_summary_onto_stack(RECORDS["By configuration"])

    assert outcome.document is not None
    holding = [
        stack["stackedImage"] for stack in outcome.document["stacks"] if "photometry" in stack["quality"]
    ]
    assert holding == ["/s/new.fits"]
    assert "newest image stack of configuration c1" in outcome.message


def test_a_summary_listing_no_stack_goes_onto_the_newest_image_stack() -> None:
    """An empty ``stacksUsed`` falls back to the newest image stack.

    The stored stacking time decides; spectra are passed over; with no
    stored time the last image stack listed is used; with no image stack
    the record is left and reported.
    """
    record = {
        "id": "Alcor",
        "stacks": [
            _stack("/s/new.fits", made_at="2026-11-01"),
            _stack("/s/old.fits", made_at="2026-09-01"),
            _stack("/s/spec.fits", made_at="2026-12-01", filter_name="Star Analyzer 200"),
        ],
        "quality": {"photometry": _photometry(None)},
    }
    outcome = migration.move_photometry_summary_onto_stack(record)
    holding = [
        stack["stackedImage"] for stack in outcome.document["stacks"] if "photometry" in stack["quality"]
    ]
    assert holding == ["/s/new.fits"]
    assert "the summary lists no stack used" in outcome.message and not outcome.problem

    untimed = {
        **record,
        "stacks": [{**_stack("/s/a.fits"), "quality": {}}, {**_stack("/s/b.fits"), "quality": {}}],
    }
    outcome = migration.move_photometry_summary_onto_stack(untimed)
    assert "photometry" in outcome.document["stacks"][1]["quality"]
    assert "photometry" not in outcome.document["stacks"][0]["quality"]

    no_image = {**record, "stacks": [_stack("/s/spec.fits", filter_name="Star Analyzer 200")]}
    outcome = migration.move_photometry_summary_onto_stack(no_image)
    assert outcome.document is None and outcome.problem


def test_a_record_where_no_stack_matches_is_left_and_reported() -> None:
    """No stack has the file or the configuration: nothing changes."""
    outcome = migration.move_photometry_summary_onto_stack(RECORDS["No match"])

    assert outcome.document is None
    assert outcome.problem
    assert "c9" in outcome.message


def test_an_empty_quality_section_is_removed_and_a_new_record_is_untouched() -> None:
    """No photometry summary: the section goes; no section: nothing to do."""
    emptied = migration.move_photometry_summary_onto_stack(RECORDS["Empty quality"])
    untouched = migration.move_photometry_summary_onto_stack(RECORDS["Already new"])

    assert emptied.document == {"id": "Empty quality", "stacks": []}
    assert untouched.document is None and untouched.message == "" and not untouched.problem


def test_a_newer_summary_already_on_the_stack_is_kept() -> None:
    """Of two summaries, the newer one stays on the stack."""
    record = {
        "id": "Both",
        "stacks": [{**_stack("/s/a.fits"), "quality": {"photometry": {"createdAt": "2026-12-01"}}}],
        "quality": {"photometry": _photometry("/s/a.fits", created_at="2026-11-01")},
    }
    outcome = migration.move_photometry_summary_onto_stack(record)

    assert outcome.document["stacks"][0]["quality"]["photometry"] == {"createdAt": "2026-12-01"}
    assert "quality" not in outcome.document


def test_a_dry_run_reports_each_target_and_writes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The default run prints a line per target and leaves the file alone."""
    database = make_library(tmp_path)
    before = database.read_bytes()

    status = migration.main(["--database", str(database), "--backup-folder", str(tmp_path / "backup")])

    printed = capsys.readouterr().out
    assert status == 1
    assert database.read_bytes() == before
    assert not (tmp_path / "backup").exists()
    assert "By path: move_photometry_summary_onto_stack: moved the photometry summary" in printed
    assert "No match: move_photometry_summary_onto_stack: left as it is" in printed
    assert "Broken: the record is not a JSON object" in printed
    assert "6 target(s); 3 would change; 2 left as they are with a problem" in printed


def test_apply_backs_up_writes_and_a_second_run_changes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--apply`` keeps a checked copy, writes, and is idempotent."""
    database = make_library(tmp_path)
    original = read_records(database)
    backup_folder = tmp_path / "backup"

    migration.main(["--database", str(database), "--backup-folder", str(backup_folder), "--apply"])

    copies = list(backup_folder.glob("astrometrics_before_migrate_library_2026_12_*.db"))
    assert len(copies) == 1
    assert read_records(copies[0]) == original
    records = read_records(database)
    assert "quality" not in records["By path"]
    assert records["No match"] == original["No match"]
    assert records["Already new"] == original["Already new"]
    assert "stacksUsed" not in json.dumps(records["By path"])

    capsys.readouterr()
    migration.main(["--database", str(database), "--backup-folder", str(backup_folder), "--apply"])
    assert "6 target(s); 0 changed" in capsys.readouterr().out
    assert read_records(database) == records
    assert len(list(backup_folder.iterdir())) == 1
