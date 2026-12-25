"""Purpose: Measure how long the telescope takes to get ready for a target.

Description: Before the first picture of a target the telescope moves, aligns
and starts guiding, and before the first target of a night it also calibrates
the guider, which takes much longer. Both times are measured while a session
runs, from the first of those steps to the first picture, and kept in a small
file, so that a night's time left holds them from the start. Before anything
was measured, the usual times of the practice nights count.
"""

import json
import logging
from pathlib import Path
from statistics import median

logger = logging.getLogger(__name__)

SETUP_STEPS = frozenset({"moving", "aligning", "focusing", "guiding"})
"""The steps of a session that come before a target's pictures."""

KEPT_SAMPLES = 10
"""How many of the newest measurements count, so that the usual time follows
the conditions."""


FIRST_SETUP_S = 540.0
"""What a night's first target usually takes, before one was measured. The
library plans with the same value; a test compares them."""

LATER_SETUP_S = 300.0
"""What a later target usually takes, before one was measured."""


class SetupClock:
    """Time each target from its first setup step to its first picture.

    Parameters
    ----------
    path : `~pathlib.Path`, optional
        The file that keeps the measurements. Without it they are kept until
        the program ends.
    """

    def __init__(self, path: Path | None = None) -> None:
        """Read what was measured before."""
        self._path = path
        self._first: list[float] = []
        self._later: list[float] = []
        self._target: str | None = None
        self._since: float | None = None
        self._is_ready = False
        self._is_first = True
        self.taken_s: float | None = None
        """What the target under way took to get ready."""
        self.taken_by_target: dict[str, float] = {}
        """What each target took since the program started."""
        if path is None or not path.is_file():
            return
        try:
            stored = json.loads(path.read_text(encoding="utf-8"))
            self._first = [float(value) for value in stored["first"]][-KEPT_SAMPLES:]
            self._later = [float(value) for value in stored["later"]][-KEPT_SAMPLES:]
        except (OSError, ValueError, KeyError, TypeError) as error:
            logger.warning("The measured setup times could not be read: %s", error)

    def observe(self, target_id: str | None, step: str | None, now_s: float) -> None:
        """Take in what the session does.

        Parameters
        ----------
        target_id : `str` or `None`
            The target the session is on, or `None` while no session runs.
        step : `str` or `None`
            What the telescope does.
        now_s : `float`
            A monotonic clock, in seconds.
        """
        if target_id is None:
            self._is_first = True
        if target_id != self._target:
            self._target, self._since, self._is_ready = target_id, None, False
            self.taken_s = None
        if target_id is None or self._is_ready:
            return
        if step in SETUP_STEPS:
            if self._since is None:
                self._since = now_s
        elif step == "imaging":
            if self._since is not None:
                self.taken_s = now_s - self._since
                self.taken_by_target[target_id] = self.taken_s
                self._keep(self.taken_s)
            self._is_ready = True
            self._is_first = False

    def _keep(self, taken_s: float) -> None:
        """Add one measurement and write the file."""
        samples = self._first if self._is_first else self._later
        samples.append(taken_s)
        del samples[:-KEPT_SAMPLES]
        if self._path is None:
            return
        try:
            self._path.write_text(json.dumps({"first": self._first, "later": self._later}), encoding="utf-8")
        except OSError as error:
            logger.warning("The measured setup times could not be saved: %s", error)

    def times_s(self, unfinished_ids: list[str], now_s: float) -> dict[str, float]:
        """Estimate the setup time still to come for each target.

        Parameters
        ----------
        unfinished_ids : `list` [`str`]
            The target of each observation with pictures left.
        now_s : `float`
            The clock `observe` is given.

        Returns
        -------
        times_s : `dict` [`str`, `float`]
            The usual time of each target not ready yet, less what the
            current one has spent.
        """
        later_s = float(median(self._later or self._first or [LATER_SETUP_S]))
        first_s = float(median(self._first or self._later or [FIRST_SETUP_S]))
        is_first = self._is_first
        times: dict[str, float] = {}
        # The target under way comes first, whatever its place in the plan.
        for target_id in sorted(unfinished_ids, key=lambda item: item != self._target):
            if target_id == self._target and self._is_ready:
                continue
            usual_s = first_s if is_first else later_s
            is_first = False
            if target_id == self._target and self._since is not None:
                usual_s = max(usual_s - (now_s - self._since), 0.0)
            times[target_id] = times.get(target_id, 0.0) + usual_s
        return times

    def time_left_s(self, unfinished_ids: list[str], now_s: float) -> float:
        """Estimate all the setup time still to come.

        Parameters
        ----------
        unfinished_ids : `list` [`str`]
            The target of each observation with pictures left.
        now_s : `float`
            The clock `observe` is given.

        Returns
        -------
        time_left_s : `float`
            The sum of `times_s`.
        """
        return sum(self.times_s(unfinished_ids, now_s).values())
