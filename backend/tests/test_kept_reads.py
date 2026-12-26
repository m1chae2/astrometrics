"""Purpose: Test the plan answers kept from one start to the next."""

import threading
from pathlib import Path

from backend.services.observatory.kept_reads import KeptReads


def _same(value: object) -> object:
    """Give a value as it is.

    Returns
    -------
    value : `object`
        The same.
    """
    return value


def test_after_a_start_the_kept_answer_comes_first(tmp_path: Path) -> None:
    """Then it is read in the background and the apps are told."""
    path = tmp_path / "kept.json"
    KeptReads(path, lambda: None).read("list", lambda: [1], _same, _same)
    told = threading.Event()
    release = threading.Event()
    reads = KeptReads(path, told.set)

    def slow() -> list[int]:
        """Wait, then read.

        Returns
        -------
        found : `list` [`int`]
            The new answer.
        """
        release.wait(5.0)
        return [1, 2]

    assert reads.read("list", slow, _same, _same) == [1]
    release.set()
    assert told.wait(5.0)
    assert reads.read("list", slow, _same, _same) == [1, 2]


def test_a_change_ends_the_kept_answers(tmp_path: Path) -> None:
    """What was just changed is never hidden."""
    path = tmp_path / "kept.json"
    KeptReads(path, lambda: None).read("list", lambda: [1], _same, _same)
    reads = KeptReads(path, lambda: None)

    reads.changed()

    assert reads.read("list", lambda: [2], _same, _same) == [2]
