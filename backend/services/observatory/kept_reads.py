"""Purpose: Answer a plan read at once after a start.

Description: The first read of the plan after a start has to read every frame
and night behind it, which takes many seconds. So each answer is also kept in
a file. After a start a read gives the kept answer at once, works the answer
out in the background, and then tells the apps to read again. A change made
through this backend ends the kept answers, so a change is never hidden.
"""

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


class KeptReads:
    """Keep the answers of reads from one start to the next.

    Parameters
    ----------
    path : `~pathlib.Path` or `None`
        The file. `None` keeps nothing.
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
        self._refreshing: set[str] = set()
        self._fresh: set[str] = set()
        self._is_changed = False
        if path is None or not path.is_file():
            return
        try:
            self._answers = dict(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError) as error:
            logger.warning("The kept plan could not be read: %s", error)

    def changed(self) -> None:
        """Give no kept answer from now on: something was changed."""
        self._is_changed = True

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
            Reads it.
        dump, load : callable
            Turn an answer into plain data for the file, and back.

        Returns
        -------
        answer : `object`
            The read one, or right after a start the kept one.
        """
        with self._guard:
            kept = None if self._is_changed or key in self._fresh else self._answers.get(key)
        if kept is not None:
            try:
                answer = load(kept)
            except ValueError as error:
                logger.warning("A kept answer could not be used: %s", error)
            else:
                self._refresh(key, compute, dump)
                return answer
        answer = compute()
        self._keep(key, answer, dump)
        return answer

    def _refresh(self, key: str, compute: Callable[[], Any], dump: Callable[[Any], Any]) -> None:
        """Work an answer out in the background, once."""
        with self._guard:
            if key in self._refreshing:
                return
            self._refreshing.add(key)

        def work() -> None:
            """Read and keep; the top of a background thread."""
            try:
                self._keep(key, compute(), dump)
            except Exception:
                logger.warning("The plan could not be read in the background", exc_info=True)
                with self._guard:
                    self._fresh.add(key)
            self._announce()

        threading.Thread(target=work, name="kept-plan-read", daemon=True).start()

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
