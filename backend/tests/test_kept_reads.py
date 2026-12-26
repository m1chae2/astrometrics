"""Purpose: Test the plan answers kept from one start to the next."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from backend.services.observatory import kept_reads
from backend.services.observatory.kept_reads import KeptReads


def _same(value: object) -> object:
    """Give a value as it is.

    Returns
    -------
    value : `object`
        The same.
    """
    return value


def keep_one(path: Path) -> None:
    """Let an earlier start keep the answer ``[1]``."""
    KeptReads(path, lambda: None).read("list", lambda: [1], _same, _same)
    deadline = time.monotonic() + 5.0
    while not path.exists():
        assert time.monotonic() < deadline, "the answer was not written"
        time.sleep(0.01)


def test_after_a_start_the_kept_answer_comes_first(tmp_path: Path) -> None:
    """Then it is read in the background and the apps are told."""
    path = tmp_path / "kept.json"
    keep_one(path)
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
    keep_one(path)
    reads = KeptReads(path, lambda: None)

    reads.changed()

    assert reads.read("list", lambda: [2], _same, _same) == [2]


class SlowPlan:
    """A plan that takes as long to read as a test wants."""

    def __init__(self) -> None:
        """Start with a plan that can be read at once."""
        self.may_end = threading.Event()
        self.may_end.set()
        self.began = threading.Semaphore(0)
        self.value = 1
        self.reads = 0

    def read(self) -> int:
        """Read the value, then take the time.

        Returns
        -------
        value : `int`
            As it was when the read began.
        """
        self.reads += 1
        value = self.value
        self.began.release()
        assert self.may_end.wait(10.0)
        return value


def test_a_slow_read_gives_the_last_answer_and_tells_the_apps(monkeypatch: pytest.MonkeyPatch) -> None:
    """As while frames are measured: nobody waits, and the new one follows."""
    monkeypatch.setattr(kept_reads, "ANSWER_WITHIN_SECONDS", 0.05)
    plan, told = SlowPlan(), threading.Event()
    reads = KeptReads(None, told.set)
    assert reads.read("list", plan.read, _same, _same) == 1
    plan.value = 2
    plan.may_end.clear()

    assert reads.read("list", plan.read, _same, _same) == 1
    assert not told.is_set()

    plan.may_end.set()
    assert told.wait(5.0)
    assert reads.read("list", plan.read, _same, _same) == 2


def test_many_readers_share_the_work(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without it each reads the whole plan, one after the other."""
    monkeypatch.setattr(kept_reads, "ANSWER_WITHIN_SECONDS", 0.05)
    plan = SlowPlan()
    reads = KeptReads(None, lambda: None)
    reads.read("list", plan.read, _same, _same)
    plan.may_end.clear()

    with ThreadPoolExecutor(8) as pool:
        answers = list(pool.map(lambda _: reads.read("list", plan.read, _same, _same), range(8)))

    plan.may_end.set()
    assert answers == [1] * 8
    assert plan.reads == 2


def test_a_reader_never_gets_an_answer_from_before_a_change() -> None:
    """It waits, even when the read under way had begun before the change."""
    plan = SlowPlan()
    reads = KeptReads(None, lambda: None)
    reads.read("list", plan.read, _same, _same)
    plan.may_end.clear()
    with ThreadPoolExecutor(2) as pool:
        before = pool.submit(reads.read, "list", plan.read, _same, _same)
        for _ in range(2):
            assert plan.began.acquire(timeout=5.0)
        plan.value = 2
        reads.changed()
        after = pool.submit(reads.read, "list", plan.read, _same, _same)
        assert plan.began.acquire(timeout=5.0)
        plan.may_end.set()
        assert before.result(5.0) == 1
        assert after.result(5.0) == 2
    assert reads.read("list", plan.read, _same, _same) == 2


def test_a_reader_that_comes_late_gets_what_was_new_for_it() -> None:
    """The read under way may have missed it, so another one follows."""
    plan = SlowPlan()
    reads = KeptReads(None, lambda: None)
    plan.may_end.clear()
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(reads.read, "list", plan.read, _same, _same)
        assert plan.began.acquire(timeout=5.0)
        plan.value = 2
        late = pool.submit(reads.read, "list", plan.read, _same, _same)
        time.sleep(0.05)
        plan.may_end.set()
        assert first.result(5.0) == 1
        assert late.result(5.0) == 2


def test_an_error_reaches_the_reader_and_does_not_stay() -> None:
    """The next read works again."""
    reads = KeptReads(None, lambda: None)

    def broken() -> int:
        """Fail.

        Raises
        ------
        ValueError
            Always.
        """
        raise ValueError("no plan")

    with pytest.raises(ValueError, match="no plan"):
        reads.read("list", broken, _same, _same)
    assert reads.read("list", lambda: 1, _same, _same) == 1
