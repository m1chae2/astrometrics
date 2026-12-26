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
import time
from pathlib import Path
from statistics import median

from astrometricslib.arguments import observing_night_id

logger = logging.getLogger(__name__)

SETUP_STEPS = frozenset({"moving", "aligning", "focusing", "guiding"})
"""The steps of a session that come before a target's pictures."""

KEPT_SAMPLES = 10
"""How many of the newest measurements count, so that the usual time follows
the conditions."""


OVERDUE_SETUP_S = 60.0
"""What a setup that has taken longer than usual is still given, in seconds."""

FIRST_SETUP_S = 540.0
"""What a night's first target usually takes, before one was measured. The
library plans with the same value; a test compares them."""

LATER_SETUP_S = 300.0
"""What a later target usually takes, before one was measured."""


def running_first(target_ids: list[str], current: str | None) -> list[int]:
    """Put the job under way at the front of the running order.

    Parameters
    ----------
    target_ids : `list` [`str`]
        The target of each observation, in the plan's order.
    current : `str` or `None`
        The target being taken.

    Returns
    -------
    order : `list` [`int`]
        The places in `target_ids`: the first run of `current` in a row, then
        the rest as they were.
    """
    start = next((index for index, target in enumerate(target_ids) if target == current), None)
    if start is None:
        return list(range(len(target_ids)))
    end = start
    while end < len(target_ids) and target_ids[end] == current:
        end += 1
    return [*range(start, end), *range(start), *range(end, len(target_ids))]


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
        # The night these are of, the targets whose setup has begun in it, and
        # whether one of those setups reached its first picture.
        self._night = ""
        self._begun: set[str] = set()
        self._is_first = True
        # Whether the setup under way is one to keep.
        self._is_sample = False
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
            if stored.get("night") == observing_night_id(time.time()):
                self._night = stored["night"]
                self._begun = set(stored["begun"])
                self._is_first = bool(stored["is_first"])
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
        night = observing_night_id(time.time())
        if night != self._night:
            self._night, self._begun, self._is_first = night, set(), True
        if target_id != self._target:
            self._target, self._since, self._is_ready = target_id, None, False
            self.taken_s = None
        if target_id is None or self._is_ready:
            return
        if step in SETUP_STEPS:
            if self._since is None:
                self._since = now_s
                # One set up before tonight is already aligned and focused, so
                # its setup is short and says nothing of another target's.
                self._is_sample = target_id not in self._begun
                self._begun.add(target_id)
                self._save()
        elif step == "imaging":
            if self._since is not None:
                self.taken_s = now_s - self._since
                self.taken_by_target[target_id] = self.taken_s
                if self._is_sample:
                    samples = self._first if self._is_first else self._later
                    samples.append(self.taken_s)
                    del samples[:-KEPT_SAMPLES]
                self._is_first = False
                self._save()
            self._is_ready = True

    def _save(self) -> None:
        """Write the measurements and what tonight has set up."""
        if self._path is None:
            return
        stored = {
            "first": self._first,
            "later": self._later,
            "night": self._night,
            "begun": sorted(self._begun),
            "is_first": self._is_first,
        }
        try:
            self._path.write_text(json.dumps(stored), encoding="utf-8")
        except OSError as error:
            logger.warning("The measured setup times could not be saved: %s", error)

    def times_s(self, unfinished_ids: list[str], now_s: float) -> list[float]:
        """Estimate the setup time still to come before each observation.

        Observations of one target in a row are one job on the telescope, set
        up once. The same target later in the night is set up again.

        Parameters
        ----------
        unfinished_ids : `list` [`str`]
            The target of each observation with pictures left, in running
            order.
        now_s : `float`
            The clock `observe` is given.

        Returns
        -------
        times_s : `list` [`float`]
            For each observation: the usual time of its job before the first
            of the job, less what the current one has spent, and 0 before the
            others.
        """
        later_s = float(median(self._later or self._first or [LATER_SETUP_S]))
        first_s = float(median(self._first or self._later or [FIRST_SETUP_S]))
        is_first = self._is_first
        times = [0.0] * len(unfinished_ids)
        start = next((index for index, target in enumerate(unfinished_ids) if target == self._target), None)
        # The job under way comes first, whatever its place in the plan.
        previous = None
        for index in running_first(unfinished_ids, self._target):
            target_id = unfinished_ids[index]
            if target_id == previous:
                continue
            previous = target_id
            if index == start and self._is_ready:
                continue
            usual_s = first_s if is_first else later_s
            is_first = False
            if index == start and self._since is not None:
                # A setup under way lasts until its first picture, also
                # past its usual time.
                usual_s = max(usual_s - (now_s - self._since), OVERDUE_SETUP_S)
            times[index] = usual_s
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
        return sum(self.times_s(unfinished_ids, now_s))
