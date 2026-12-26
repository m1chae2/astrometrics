"""Purpose: Test that a raw frame is measured once and gives the same numbers.

Description: Real `measure_raw_frame` calls on small star fields, kept in a
store in the test's folder.
"""

import os
import sqlite3
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- a real second process is the point
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from astropy.io import fits

from astrometricslib._internal.drivers.frame_check_store import FrameCheckStore, file_key
from astrometricslib.pipelines.shared.quality import kept_frame_checks, raw_frame_check
from astrometricslib.pipelines.shared.quality.kept_frame_checks import (
    frame_check_store,
    kept_raw_frame_measurement,
)

_measure = raw_frame_check.measure_raw_frame


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FrameCheckStore:
    """Keep measurements in the test's folder.

    Returns
    -------
    store : `FrameCheckStore`
        The store the code under test uses.
    """
    kept = FrameCheckStore(str(tmp_path / "frame_checks.db"))
    monkeypatch.setattr(kept_frame_checks, "frame_check_store", lambda: kept)
    return kept


@pytest.fixture
def reads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Count the frames whose pixels are read.

    Returns
    -------
    reads : `list` [`str`]
        The paths, in order.
    """
    seen: list[str] = []

    def counted(path: str) -> dict[str, Any]:
        """Read one frame and note it.

        Returns
        -------
        measurement : `dict`
            The real measurement.
        """
        seen.append(path)
        return _measure(path)

    monkeypatch.setattr(raw_frame_check, "measure_raw_frame", counted)
    return seen


def _frame(folder: Path, name: str = "light.fits", stars: int = 40) -> str:
    """Write a noisy sky with round stars.

    Returns
    -------
    path : `str`
        The file.
    """
    random = np.random.default_rng(7)
    image = random.normal(1000.0, 11.3, (256, 256))
    rows, columns = np.mgrid[0:256, 0:256]
    for _ in range(stars):
        y, x = random.uniform(12, 244, 2)
        image += random.uniform(500, 9000) * np.exp(-((rows - y) ** 2 + (columns - x) ** 2) / 6.0)
    path = str(folder / name)
    fits.writeto(path, image.astype(np.float32), overwrite=True)
    return path


def _assert_same(first: dict[str, Any], second: dict[str, Any]) -> None:
    """Check two measurements are equal to the last digit."""
    assert first.keys() == second.keys()
    np.testing.assert_array_equal(first["_stars"], second["_stars"])
    for key in first.keys() - {"_stars"}:
        assert first[key] == second[key], key


def test_a_frame_is_read_once_and_comes_back_unrounded(
    tmp_path: Path, store: FrameCheckStore, reads: list[str]
) -> None:
    """The kept result is the whole fresh result."""
    path = _frame(tmp_path)

    fresh = kept_raw_frame_measurement(path)
    kept = kept_raw_frame_measurement(path)

    assert reads == [path]
    _assert_same(fresh, kept)
    _assert_same(kept, _measure(path))


def test_a_moved_frame_keeps_its_measurement(
    tmp_path: Path, store: FrameCheckStore, reads: list[str]
) -> None:
    """Moving into `_excluded` changes neither name, size nor time."""
    path = _frame(tmp_path)
    kept_raw_frame_measurement(path)
    (tmp_path / "_excluded").mkdir()
    moved = str(tmp_path / "_excluded" / "light.fits")
    os.rename(path, moved)

    assert kept_raw_frame_measurement(moved)["path"] == moved
    assert reads == [path]


def test_a_changed_file_is_read_again(tmp_path: Path, store: FrameCheckStore, reads: list[str]) -> None:
    """A new size or change time is another file."""
    path = _frame(tmp_path)
    kept_raw_frame_measurement(path)
    state = os.stat(path)
    os.utime(path, ns=(state.st_atime_ns, state.st_mtime_ns + 1_000_000))

    kept_raw_frame_measurement(path)

    assert len(reads) == 2


def test_a_changed_method_reads_again(
    tmp_path: Path, store: FrameCheckStore, reads: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Numbers of an older method are not used."""
    path = _frame(tmp_path)
    kept_raw_frame_measurement(path)
    monkeypatch.setattr(raw_frame_check, "RAW_FRAME_METHOD", raw_frame_check.RAW_FRAME_METHOD + 1)

    kept_raw_frame_measurement(path)
    kept_raw_frame_measurement(path)

    assert len(reads) == 2


def test_a_damaged_entry_is_measured_and_replaced(
    tmp_path: Path, store: FrameCheckStore, reads: list[str]
) -> None:
    """Damage costs one new read and nothing else."""
    path = _frame(tmp_path)
    kept_raw_frame_measurement(path)
    with sqlite3.connect(store.database_path) as connection:
        connection.execute("UPDATE frame_checks SET data = X'00'")

    kept_raw_frame_measurement(path)
    kept_raw_frame_measurement(path)

    assert len(reads) == 2


def test_a_damaged_file_stops_nothing(tmp_path: Path, store: FrameCheckStore, reads: list[str]) -> None:
    """The frame is measured although nothing can be kept."""
    path = _frame(tmp_path)
    Path(store.database_path).write_bytes(b"not a database" * 100)

    assert kept_raw_frame_measurement(path)["star_count"] > 0


def test_a_forgotten_frame_has_no_entry(tmp_path: Path, store: FrameCheckStore, reads: list[str]) -> None:
    """A frame removed from the library leaves nothing behind."""
    path = _frame(tmp_path)
    kept_raw_frame_measurement(path)

    store.forget([file_key(path)])

    assert store.read(file_key(path)) is None


def test_writers_at_once_keep_every_row(tmp_path: Path, store: FrameCheckStore) -> None:
    """The live check reads with several threads."""
    measurement = {"star_count": 1, "_stars": np.zeros((1, 3))}

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda number: store.write((f"{number}.fits", 1, 1), "m", measurement), range(64)))

    assert all(store.read((f"{number}.fits", 1, 1)) is not None for number in range(64))


def test_another_program_holding_the_library_stops_only_the_keeping(
    tmp_path: Path, store: FrameCheckStore, reads: list[str]
) -> None:
    """One program writes at a time; the other still gets its measurement."""
    path = _frame(tmp_path)
    holder = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import sys\n"
            "from astrometricslib.foundation.storage.process_locks import claim_library\n"
            "claim_library()\n"
            "print('ready', flush=True)\n"
            "sys.stdin.readline()\n",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None
        assert holder.stdout.readline().strip() == "ready"

        assert kept_raw_frame_measurement(path)["star_count"] > 0
        assert store.read(file_key(path)) is None
    finally:
        holder.communicate("\n", timeout=30)


def test_the_store_of_a_test_is_outside_the_repository_and_the_home_library(
    test_directories: SimpleNamespace,
) -> None:
    """Without a stand-in, the file is in the tests' own temporary library."""
    path = Path(frame_check_store().database_path).resolve()

    assert Path(test_directories.temp).resolve() in path.parents
