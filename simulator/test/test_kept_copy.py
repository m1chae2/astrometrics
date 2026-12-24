"""Purpose: Test that kept database copies are used only while they are right.

Description: The real library is a small made-up one in a temporary folder and
the overlay mount is replaced, so nothing is mounted. The tests check that a
second start gives the same files without reading the databases again, that a
changed database, a changed kept file and a missing index each mean a new
copy, that the kept files are not the ones the app writes to, and that the
check for paths outside the world runs on kept copies too.
"""

import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from simulator import library_copy
from simulator.errors import SimulationUnavailableError
from simulator.kept_copy import INDEX_FILE_NAME, KEPT_FOLDER_NAME


class Start:
    """Starts a world again and again, and counts the full copies.

    Attributes
    ----------
    root : `pathlib.Path`
        The simulator's folder.
    database : `pathlib.Path`
        The real image library database.
    copies : `int`
        How many times the databases were copied in full.
    """

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Make a real library with one stored path and count the copies."""
        library = tmp_path / "real"
        library.mkdir()
        self.root = tmp_path / "simulator"
        self.root.mkdir()
        self.database = library / "astrometrics.db"
        self.real = SimpleNamespace(
            library=library, frames=library, stacks=library, wayfinding=library / "w", logs=tmp_path / "logs"
        )
        self.real.wayfinding.mkdir()
        for path in (self.database, self.real.wayfinding / "wayfinding.db"):
            with sqlite3.connect(path) as connection:
                connection.execute("CREATE TABLE targets (path TEXT)")
                connection.execute("INSERT INTO targets VALUES (?)", (f"{library}/a.fits",))
        (library / "calibration_frames.json").write_text(f'["{library}/b.fits"]')
        self.copies = 0
        full_copy = library_copy.copy_databases

        def count(*arguments: object) -> dict:
            """Count one full copy and do it.

            Returns
            -------
            report : `dict`
                The real report.
            """
            self.copies += 1
            return full_copy(*arguments)

        monkeypatch.setattr(library_copy, "copy_databases", count)
        monkeypatch.setattr(library_copy, "mount_overlay", lambda *arguments: None)

    def __call__(self, reuse: bool = True) -> tuple[list[str], str]:
        """Start once and read the world's copies.

        Returns
        -------
        paths, text : `tuple`
            The stored paths of both databases, and the JSON file's text.
        """
        library_copy.prepare_library_copy(self.root, real=self.real, reuse=reuse)
        paths = []
        for name in ("library/astrometrics.db", "wayfinding/wayfinding.db"):
            with sqlite3.connect(self.root / name) as connection:
                paths += [row[0] for row in connection.execute("SELECT path FROM targets")]
        return paths, (self.root / "library" / "calibration_frames.json").read_text()


@pytest.fixture
def start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Start:
    """Give a world that can be started again and again.

    Returns
    -------
    start : `Start`
        The starter.
    """
    return Start(tmp_path, monkeypatch)


def test_an_unchanged_library_is_copied_once_and_gives_the_same_files(start: Start) -> None:
    """The second start has every path in the world, as the first."""
    first = start()
    assert all(path.startswith(str(start.root)) for path in first[0])
    assert start() == first
    assert start.copies == 1


def test_the_app_does_not_write_to_the_kept_files(start: Start) -> None:
    """What a session changed is gone at the next start."""
    first = start()
    with sqlite3.connect(start.root / "library" / "astrometrics.db") as connection:
        connection.execute("DELETE FROM targets")
    assert start() == first
    assert start.copies == 1


def test_a_changed_real_database_is_copied_again(start: Start) -> None:
    """A new row reaches the world."""
    start()
    with sqlite3.connect(start.database) as connection:
        connection.execute("INSERT INTO targets VALUES ('new')")
    assert "new" in start()[0]
    assert start.copies == 2


@pytest.mark.parametrize("damage", ["library/astrometrics.db", INDEX_FILE_NAME])
def test_changed_kept_files_are_not_used(start: Start, damage: str) -> None:
    """A half-written or edited copy means a full copy."""
    first = start()
    (start.root / KEPT_FOLDER_NAME / damage).write_text("broken")
    assert start() == first
    assert start.copies == 2


def test_a_kept_copy_is_still_checked_for_paths_outside_the_world(
    start: Start, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The check stops the start, whatever the copy came from."""
    start()
    monkeypatch.setattr(
        library_copy.path_guard, "outside_paths", lambda *arguments: [("a.db", "t", "1", "path", "/real/x")]
    )
    with pytest.raises(SimulationUnavailableError, match="outside the world"):
        start()
    assert start.copies == 1


def test_without_reuse_nothing_is_kept(start: Start) -> None:
    """The performance runs copy every time and use no more disk."""
    start(reuse=False)
    assert not (start.root / KEPT_FOLDER_NAME).exists()
