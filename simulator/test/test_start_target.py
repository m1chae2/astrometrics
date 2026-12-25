"""Purpose: Check which library target a simulator session starts on."""

import sqlite3
from pathlib import Path

from simulator.library_copy import start_target

#: The site's latitude, and the right ascension on the meridian (hours).
LATITUDE = 40.0
MERIDIAN = 3.0


def _library(root: Path, targets: list[tuple[str, float, float, bool]]) -> None:
    """Make a library of targets as ``(id, ra_hours, dec, has_frames)``."""
    (root / "library").mkdir(parents=True)
    connection = sqlite3.connect(root / "library" / "astrometrics.db")
    with connection:
        connection.execute("CREATE TABLE targets (target_key INTEGER, id TEXT, ra_deg REAL, dec_deg REAL)")
        connection.execute("CREATE TABLE frames (target_key INTEGER)")
        for key, (name, ra_hours, dec, has_frames) in enumerate(targets):
            connection.execute("INSERT INTO targets VALUES (?, ?, ?, ?)", (key, name, ra_hours * 15, dec))
            if has_frames:
                connection.execute("INSERT INTO frames VALUES (?)", (key,))
    connection.close()


def test_the_highest_western_target_with_frames_wins(tmp_path: Path) -> None:
    """A set target, a higher eastern one and an empty one are passed over."""
    _library(
        tmp_path,
        [
            ("set", 16.7, 36.5, True),
            ("east", 3.5, 45.0, True),
            ("empty", 2.5, 45.0, False),
            ("low west", 0.5, 30.0, True),
            ("high west", 1.5, 40.0, True),
        ],
    )
    assert start_target(tmp_path, LATITUDE, MERIDIAN) == ("high west", 1.5, 40.0)


def test_without_a_western_target_the_highest_of_all(tmp_path: Path) -> None:
    """An eastern target is better than none; a low sky gives none."""
    _library(tmp_path, [("east", 5.0, 40.0, True), ("set", 16.7, 36.5, True)])
    assert start_target(tmp_path, LATITUDE, MERIDIAN) == ("east", 5.0, 40.0)
    assert start_target(tmp_path, LATITUDE, 10.0) is None
    assert start_target(tmp_path / "missing", LATITUDE, MERIDIAN) is None
