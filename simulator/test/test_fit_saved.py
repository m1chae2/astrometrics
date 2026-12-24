"""Purpose: Test that the fit's measurements are reused only while valid.

Description: The databases, the settings and the code are small files in a
temporary folder. The tests check that the source key changes with each of
them, that the night in progress counts only while something was recorded
during it, and that a file with another key, or a damaged one, is not used.
"""

import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from simulator.fit.measurements import Candidate, Measurements
from simulator.fit.saved import SAVED_FILE_NAME, read_saved, source_key, write_saved

#: A moment in the evening (UTC) and one day in seconds.
NOW = 1_790_000_000.0
DAY = 86_400.0


@pytest.fixture
def places(tmp_path: Path) -> SimpleNamespace:
    """Make the real folders and the code, last changed three days ago.

    Returns
    -------
    places : `~types.SimpleNamespace`
        ``real`` and ``repository``.
    """
    repository = tmp_path / "code"
    real = SimpleNamespace(
        library=tmp_path / "library", wayfinding=tmp_path / "wayfinding", config_file=tmp_path / "c.toml"
    )
    for path in (
        real.library / "astrometrics.db",
        real.wayfinding / "wayfinding.db",
        real.config_file,
        repository / "wayfindinglib" / "a.py",
        repository / "uv.lock",
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x", encoding="utf-8")
        os.utime(path, (NOW - 3 * DAY, NOW - 3 * DAY))
    return SimpleNamespace(real=real, repository=repository)


def _key(places: SimpleNamespace, now: float = NOW) -> str:
    """Give the key of the temporary folders.

    Returns
    -------
    key : `str`
        The key.
    """
    return source_key(places.real, now, places.repository)


@pytest.mark.parametrize(
    "changed",
    [
        "library/astrometrics.db",
        "library/astrometrics.db-wal",
        "wayfinding/wayfinding.db",
        "c.toml",
        "code/wayfindinglib/a.py",
        "code/simulator/new.py",
        "code/uv.lock",
    ],
)
def test_a_change_of_any_source_changes_the_key(
    places: SimpleNamespace, tmp_path: Path, changed: str
) -> None:
    """Data, settings, code and package versions all count."""
    before = _key(places)
    assert _key(places) == before
    path = tmp_path / changed
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("changed", encoding="utf-8")
    assert _key(places) != before


def test_the_job_log_and_tests_do_not_count(places: SimpleNamespace, tmp_path: Path) -> None:
    """The app writes the job log all the time; no measurement reads it."""
    before = _key(places)
    (places.real.library / "astrometrics_log.db").write_text("x", encoding="utf-8")
    test_file = tmp_path / "code" / "simulator" / "test" / "test_a.py"
    test_file.parent.mkdir(parents=True)
    test_file.write_text("x", encoding="utf-8")
    assert _key(places) == before


def test_the_night_counts_only_when_something_was_recorded_during_it(places: SimpleNamespace) -> None:
    """A new day alone does not make finished nights be read again."""
    assert _key(places, NOW) == _key(places, NOW + DAY)
    database = places.real.wayfinding / "wayfinding.db"
    os.utime(database, (NOW, NOW))
    tonight = _key(places, NOW)
    assert _key(places, NOW + DAY) != tonight
    assert _key(places, NOW + DAY) == _key(places, NOW + 2 * DAY)


def test_saved_measurements_come_back_unchanged_with_the_same_key(tmp_path: Path) -> None:
    """Every number is exactly the one that was measured."""
    found = Measurements(notes=["a note"])
    found.add("seeing", Candidate("history fit", {"x": 0.1 + 0.2}, "call", {"parts": ["mount"]}, ["n"], "t"))
    write_saved(tmp_path, "key", {"step": found, "empty": Measurements()})
    assert read_saved(tmp_path, "key") == {"step": found, "empty": Measurements()}
    assert read_saved(tmp_path, "another key") == {}


def test_the_sky_rate_is_used_again_only_in_the_same_night(tmp_path: Path) -> None:
    """The other measurements stay valid the next night."""
    saved = {"sky rate": Measurements(notes=["sky"]), "step": Measurements(notes=["step"])}
    write_saved(tmp_path, "key", saved, NOW)
    assert read_saved(tmp_path, "key", NOW + 60.0) == saved
    assert read_saved(tmp_path, "key", NOW + DAY) == {"step": saved["step"]}


@pytest.mark.parametrize("content", ["", "[]", '{"key": "key"}', '{"key": "key", "steps": {"a": 1}}'])
def test_a_damaged_file_is_not_used(tmp_path: Path, content: Any) -> None:
    """The fit then measures again."""
    (tmp_path / SAVED_FILE_NAME).write_text(content, encoding="utf-8")
    assert read_saved(tmp_path, "key") == {}
