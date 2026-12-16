"""Tests for the script that moves the library to layout version 3.

They run on a small synthetic version 2 database (never the real library): the
default run is a dry run that prints the plan and changes nothing, `--apply`
makes the move and a second `--apply` reports that nothing is left to do.
"""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from astrometricslib._internal.drivers.library_tables import forget_checked_databases
from astrometricslib._internal.drivers.test.library_version_2_fixture import build_version_2_library
from astrometricslib.scripts.migrate_library_v3 import run_migration


def test_the_script_reports_applies_and_then_finds_nothing_to_do(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A dry run changes nothing, an apply moves it, a repeat does nothing."""
    forget_checked_databases()
    database = tmp_path / "library" / "astrometrics.db"
    stacks = tmp_path / "stacks"
    build_version_2_library(database, stacks)
    options = [
        "--database",
        str(database),
        "--stacks",
        str(stacks),
        "--backup-root",
        str(tmp_path / "backups"),
    ]

    assert run_migration(options) == 0
    output = capsys.readouterr().out
    assert "Would move 6 stars" in output
    assert "Dry run: nothing was changed" in output
    with closing(sqlite3.connect(database)) as connection:
        assert connection.execute("SELECT version FROM library_schema").fetchone() == (2,)

    assert run_migration([*options, "--apply"]) == 0
    assert "Did move 6 stars" in capsys.readouterr().out
    with closing(sqlite3.connect(database)) as connection:
        assert connection.execute("SELECT version FROM library_schema").fetchone() == (3,)

    assert run_migration([*options, "--apply"]) == 0
    assert "already in storage layout version 3" in capsys.readouterr().out
