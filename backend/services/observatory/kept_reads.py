"""Purpose: Answer a plan read quickly, however long the plan takes to read.

Description: The plan is read from every frame and night behind it. Right
after a start that takes many seconds. It also does while new frames are
measured: each stored measurement means that the plan has to be read again,
and the desktop, the phone and scripts all ask at once.

So one answer is worked out at a time, and everyone who asks meanwhile shares
it. When it takes longer than a moment, a reader gets the last answer, and
the apps are told to read again when a different one is there. Each answer is
also kept in a file for the next start. A change made through this backend
ends the kept answers, so a change is never hidden.
"""

import contextvars
import json
import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SAVE_EVERY_SECONDS = 60.0
"""How often one answer is written to the file again."""

ANSWER_WITHIN_SECONDS = 0.7
"""How long a reader waits for a new answer when there is an older one."""

OLDEST_SECONDS = 300.0
"""How old an answer may be that a reader gets instead of a new one."""

TELL_EVERY_SECONDS = 10.0
"""The shortest time between two calls to read one thing again. Some values,
such as the expected times, move with every read; without this the apps would
read without a pause."""


class _Work:
    """One answer that is being worked out.

    Attributes
    ----------
    turn : `int`
        How many changes there had been when it began.
    began_at : `float`
        When it began, on the clock that only counts forward.
    done : `threading.Event`
        Set at its end.
    answer, error : `object`
        How it ended.
    given_old : `bool`
        Whether a reader got an older answer meanwhile.
    """

    def __init__(self, turn: int) -> None:
        self.turn = turn
        self.began_at = time.monotonic()
        self.done = threading.Event()
        self.answer: Any = None
        self.error: Exception | None = None
        self.given_old = False


class KeptReads:
    """Share the answers of reads, and keep them from one start to the next.

    Parameters
    ----------
    path : `~pathlib.Path` or `None`
        The file. `None` keeps nothing for the next start.
    announce : callable
        Tells the apps to read again.
    """

    def __init__(self, path: Path | None, announce: Callable[[], None]) -> None:
        """Read what the last run kept."""
        self._path = path
        self._announce = announce
        self._guard = threading.Lock()
        self._answers: dict[str, Any] = {}
        self._saved: dict[str, float] = {}
        self._fresh: set[str] = set()
        self._last: dict[str, tuple[float, Any]] = {}
        self._working: dict[str, _Work] = {}
        self._told: dict[str, float] = {}
        self._turn = 0
        if path is None or not path.is_file():
            return
        try:
            self._answers = dict(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError) as error:
            logger.warning("The kept plan could not be read: %s", error)

    def changed(self) -> None:
        """Give no answer from before now: something was changed."""
        with self._guard:
            self._turn += 1
            self._last.clear()

    def read[Answer](
        self,
        key: str,
        compute: Callable[[], Answer],
        dump: Callable[[Answer], Any],
        load: Callable[[Any], Answer],
    ) -> Answer:
        """Give the answer of a read.

        Parameters
        ----------
        key : `str`
            What is read, with its arguments.
        compute : callable
            Reads it. An error it raises goes to the readers that wait.
        dump, load : callable
            Turn an answer into plain data for the file, and back.

        Returns
        -------
        answer : `object`
            The new one, or the last one when the new one takes longer than
            `ANSWER_WITHIN_SECONDS`. Several readers may get the same object,
            so do not change it.
        """
        asked_at = time.monotonic()
        kept = self._from_file(key, load)
        while True:
            with self._guard:
                work = self._working.get(key)
                if work is None or work.turn != self._turn:
                    work = self._begin(key, compute, dump)
                found = self._older(key, asked_at) if self._turn or key in self._fresh else kept
            left = ANSWER_WITHIN_SECONDS - (time.monotonic() - asked_at)
            if not work.done.wait(max(left, 0.0) if found else None):
                with self._guard:
                    # It may have ended just now; then its answer is newer.
                    if not work.done.is_set():
                        work.given_old = True
                        return found[0]
            # One that had begun before may miss what this reader asks for.
            if work.began_at >= asked_at:
                if work.error is not None:
                    raise work.error
                return work.answer

    def _older(self, key: str, now: float) -> tuple[Any, ...]:
        """Give the last answer, if it is not too old. Call it with the guard.

        Returns
        -------
        found : `tuple`
            The answer, or nothing.
        """
        began_at, answer = self._last.get(key, (float("-inf"), None))
        return (answer,) if now - began_at <= OLDEST_SECONDS else ()

    def _from_file(self, key: str, load: Callable[[Any], Any]) -> tuple[Any, ...]:
        """Give what the last run kept, until something newer is known.

        Returns
        -------
        found : `tuple`
            The answer, or nothing.
        """
        with self._guard:
            if self._turn or key in self._fresh or key not in self._answers:
                return ()
            data = self._answers[key]
        try:
            return (load(data),)
        except ValueError as error:
            logger.warning("A kept answer could not be used: %s", error)
            return ()

    def _begin(self, key: str, compute: Callable[[], Any], dump: Callable[[Any], Any]) -> _Work:
        """Start to work an answer out on a thread of its own.

        Returns
        -------
        work : `_Work`
            What to wait for. The caller holds the guard.
        """
        work = self._working[key] = _Work(self._turn)
        # The request's log fields go along.
        run = contextvars.copy_context().run
        threading.Thread(
            target=run, args=(self._work_out, key, work, compute, dump), name="plan-read", daemon=True
        ).start()
        return work

    def _work_out(
        self, key: str, work: _Work, compute: Callable[[], Any], dump: Callable[[Any], Any]
    ) -> None:
        """Work one answer out, and tell the apps if one got an older one."""
        try:
            work.answer = compute()
        except Exception as error:  # ruff: ignore[catch-exception-or-base-exception] -- given to the readers
            # The readers that wait raise it; nobody may wait for ever.
            work.error = error
        with self._guard:
            if self._working.get(key) is work:
                del self._working[key]
            is_current = work.turn == self._turn and work.error is None
            if is_current:
                self._last[key] = (work.began_at, work.answer)
            work.done.set()
        if work.error is not None:
            if work.given_old:
                logger.warning("The plan could not be read in the background", exc_info=work.error)
            return
        if is_current:
            self._keep(key, work.answer, dump)
        if work.given_old:
            self._tell(key)

    def _tell(self, key: str) -> None:
        """Tell the apps to read again, but not without a pause."""
        with self._guard:
            now = time.monotonic()
            pause = self._told.get(key, float("-inf")) + TELL_EVERY_SECONDS - now
            if pause > TELL_EVERY_SECONDS:
                # Somebody waits already to tell them.
                return
            self._told[key] = now + max(pause, 0.0)
        if pause > 0:
            time.sleep(pause)
        self._announce()

    def _keep(self, key: str, answer: Any, dump: Callable[[Any], Any]) -> None:
        """Note that an answer is fresh, and write it to the file."""
        with self._guard:
            is_first = key not in self._fresh
            self._fresh.add(key)
            if self._path is None:
                return
            if not is_first and time.monotonic() - self._saved.get(key, 0.0) < SAVE_EVERY_SECONDS:
                return
            self._saved[key] = time.monotonic()
        data = dump(answer)
        with self._guard:
            self._answers[key] = data
            try:
                partial = self._path.with_suffix(".part")
                partial.write_text(json.dumps(self._answers), encoding="utf-8")
                partial.replace(self._path)
            except (OSError, TypeError) as error:
                logger.warning("The plan could not be kept: %s", error)
