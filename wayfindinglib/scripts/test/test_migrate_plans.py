"""Tests for the one-time move of the stored plans, on a made-up database.

The database has the tables that the library wrote before: packages of one
target, night plans, depth goals and the suggestion log. The tests check that
only the user's own packages are kept, that a count changes nothing, that a
backup is made first, and that a second run finds nothing to move.
"""

import contextlib
import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from astrometricslib import AppConfiguration
from wayfindinglib.analytics.test.frame_library_helpers import FakeLibrary, make_frame
from wayfindinglib.drivers.butler import DiskButler
from wayfindinglib.scripts import migrate_plans

ROW = {"frameType": "LIGHT", "filter": "Luminance", "exposureS": 60.0, "count": 5, "baselineCaptured": 0}


def _package(package_id: str, target: str, **changes: Any) -> dict[str, Any]:
    """Build a package as the library stored it.

    Returns
    -------
    package : `dict` [`str`, `Any`]
        The row's content.
    """
    return {
        "id": package_id,
        "name": target,
        "target_id": target,
        "exposure_requests": [ROW],
        "notes": "",
        "created_at": "2026-10-20T12:00:00Z",
        "status": "PLANNED",
        "revision": 2,
        **changes,
    }


SUGGESTION = {"sourceKind": "rule", "sourceKey": "rules|M 13", "reason": "Too noisy.", "confidence": "measured"}

PACKAGES = [
    _package("own", "M 81", notes="Low in the north.", dither_config={"enabled": True, "everyNFrames": 2}),
    _package("accepted", "M 13", name="Globular", suggestion=SUGGESTION, status="COMPLETE"),
    _package("waiting", "M 57", suggestion=SUGGESTION, status="SUGGESTED"),
]


@pytest.fixture
def butler(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DiskButler:
    """Build a database with the old tables, and stand-ins around it.

    Returns
    -------
    butler : `DiskButler`
        The storage the script moves.
    """
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: tmp_path / "config.toml")
    config = AppConfiguration()
    config.update_config({"Wayfinding Library": {"path": str(tmp_path / "wayfinding_library")}})
    butler = DiskButler(app_config=config)
    connection = sqlite3.connect(butler.library_path / "wayfinding.db")
    connection.executescript(
        "CREATE TABLE observation_packages (id TEXT PRIMARY KEY, data_json TEXT);"
        "CREATE TABLE wayfinding_observation_sessions (id TEXT PRIMARY KEY, data_json TEXT);"
        "CREATE TABLE target_depth_goals (id TEXT PRIMARY KEY, data_json TEXT);"
        "INSERT INTO wayfinding_observation_sessions VALUES ('night', '{}');"
        "INSERT INTO target_depth_goals VALUES ('M 81', '{}');"
    )
    connection.executemany(
        "INSERT INTO observation_packages VALUES (?, ?)", [(row["id"], json.dumps(row)) for row in PACKAGES]
    )
    connection.commit()
    connection.close()
    library = FakeLibrary({"M 81": [make_frame(index) for index in range(3)], "M 13": [], "M 57": []})
    monkeypatch.setattr(migrate_plans, "get_configuration", lambda: config)
    monkeypatch.setattr(migrate_plans, "Astrometrics", lambda config: library)
    monkeypatch.setattr(migrate_plans, "configure_logging", lambda *_arguments, **_options: None)
    monkeypatch.setattr(migrate_plans, "registered_job", lambda **_options: contextlib.nullcontext())
    return butler


def _tables(butler: DiskButler) -> set[str]:
    """List the tables of the database.

    Returns
    -------
    names : `set` [`str`]
        The names.
    """
    connection = sqlite3.connect(butler.library_path / "wayfinding.db")
    names = {name for (name,) in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    connection.close()
    return names


def test_counting_changes_nothing(butler: DiskButler, capsys: pytest.CaptureFixture[str]) -> None:
    """Without --apply the rows are shown and stay."""
    before = _tables(butler)
    assert migrate_plans.main([]) == 0
    assert _tables(butler) == before
    text = capsys.readouterr().out
    assert "packages (one target each): 3" in text
    assert "become planned observations: 2" in text
    assert "never accepted, not kept: 1" in text
    assert "Nothing was changed" in text


def test_only_the_users_own_packages_are_kept(
    butler: DiskButler, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """They keep their id, plan and notes; the old tables go."""
    assert migrate_plans.main(["--apply", "--backup-root", str(tmp_path / "backup")]) == 0
    observations = butler.read_plan().observations
    assert set(observations) == {"own", "accepted"}
    own, accepted = observations["own"], observations["accepted"]
    assert own.plan.exposures[0].count == 5
    assert own.plan.dither.every_n_frames == 2
    assert (own.notes, accepted.notes) == ("Low in the north.", "Globular.")
    assert accepted.suggestion.source_key == "rules|M 13"
    # The night with 3 of its 5 frames is the first that needs the plan.
    assert (own.night, accepted.night) == ("2026-10-24", None)
    assert not _tables(butler) & set(migrate_plans.OLD_TABLES)
    assert "Nights filled in from the frames: 1" in capsys.readouterr().out

    (backup,) = (tmp_path / "backup").glob("plans-*/wayfinding.db")
    copy = sqlite3.connect(backup)
    assert copy.execute("SELECT count(*) FROM observation_packages").fetchone() == (3,)
    copy.close()


def test_a_second_run_moves_nothing(butler: DiskButler, tmp_path: Path) -> None:
    """The records stay as they are, with every change made since."""
    arguments = ["--apply", "--backup-root", str(tmp_path / "backup")]
    assert migrate_plans.main(arguments) == 0
    before = butler.read_plan()
    assert migrate_plans.main(["--apply", "--backup-root", str(tmp_path / "second")]) == 0
    assert butler.read_plan() == before


def test_no_backup_means_no_move(butler: DiskButler, tmp_path: Path) -> None:
    """A folder that cannot be made stops the script before any change."""
    blocked = tmp_path / "file"
    blocked.write_text("not a folder")
    before = _tables(butler)
    assert migrate_plans.main(["--apply", "--backup-root", str(blocked)]) == 1
    assert _tables(butler) == before


def test_a_reopened_package_counts_only_later_frames(butler: DiskButler) -> None:
    """Its earlier frames were counted already, so it starts now."""
    from datetime import UTC, datetime

    now = datetime(2026, 12, 22, tzinfo=UTC)
    reopened = _package("again", "M 81", exposure_requests=[{**ROW, "baselineCaptured": 5}])
    assert migrate_plans.convert_package(reopened, now).created_at == now
