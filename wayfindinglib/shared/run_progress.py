"""How far a night that runs has come, and how long its setups take.

Before the first picture of a target the telescope moves, aligns and starts
guiding, and before the first target of a night it also calibrates the guider,
which takes much longer. Both times are measured while a night runs, from the
first of those steps to the first picture, and kept in a small file beside the
logs. `measured_setup_s` gives what to expect of one; before anything was
measured, the usual times of the practice nights count.
"""

import json
import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from statistics import median

from astrometricslib.arguments import observing_night_id
from astrometricslib.parameters import HardcodedKind, ParameterRole, ParameterSource, TunedParameter

__all__ = ["RunProgress", "measured_setup_s"]

logger = logging.getLogger(__name__)

_GOING = ("running", "pausing", "stopping", "paused")
_SETUP_STEPS = ("moving", "aligning", "focusing", "guiding")
_PICTURE_STEPS = ("imaging", "dithering")
# A paused night measures nothing: its wait is no part of a setup.
_MEASURED_STATES = ("running", "pausing", "stopping")

_SETUP_FILE = "session_setup_times.json"
"""The file of measured setup times, in the folder of the logs database."""

KEPT_SAMPLES = 10
"""How many of the newest measurements count, so that the usual time follows
the conditions."""

FIRST_SETUP_S = TunedParameter(
    name="wayfinding.first_target_setup_time",
    default=540.0,
    unit="s",
    description="Time to slew, align, calibrate and guide on the night's first target before one was timed.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
)
"""About 9 minutes in the simulated practice nights of December 2026. The
first measured session replaces it."""

LATER_SETUP_S = TunedParameter(
    name="wayfinding.later_target_setup_time",
    default=300.0,
    unit="s",
    description="Time to slew, align and guide on a later target before one was timed.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
)
"""It took 3 to 5 minutes in the simulated practice nights of December 2026.
The longest is used, so that a plan leaves room. The first measured session
replaces it."""


def measured_setup_s(logs_db_path: str, *, is_first: bool) -> float:
    """Give the usual time from a target's first move to its first picture.

    Parameters
    ----------
    logs_db_path : `str`
        The logs database, whose folder holds the measurements.
    is_first : `bool`
        Whether it is the night's first target, which also calibrates the
        guider.

    Returns
    -------
    setup_s : `float`
        The median of the measurements, in seconds, or the usual time without
        any.
    """
    usual_s = float((FIRST_SETUP_S if is_first else LATER_SETUP_S).default)
    try:
        stored = json.loads((Path(logs_db_path).parent / _SETUP_FILE).read_text(encoding="utf-8"))
        first = [float(value) for value in stored["first"]]
        later = [float(value) for value in stored["later"]]
    except OSError, ValueError, KeyError, TypeError:
        return usual_s
    # Never one for the other: the first also calibrates the guider.
    samples = first if is_first else later
    return float(median(samples)) if samples else usual_s


class _SetupSamples:
    """Time each target from its first setup step to its first picture.

    A setup that was broken off, or one of a target already set up tonight,
    measures nothing.
    """

    def __init__(self) -> None:
        """Start with nothing measured and no file."""
        self._path: Path | None = None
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

    def keep_in(self, path: Path) -> None:
        """Read what was measured before, and write what comes to `path`."""
        self._path = path
        if not path.is_file():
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
        """Take in one look; `target_id` is `None` while none is measured."""
        night = observing_night_id(time.time())
        if night != self._night:
            self._night, self._begun, self._is_first = night, set(), True
        if target_id != self._target:
            self._target, self._since, self._is_ready = target_id, None, False
        if target_id is None or self._is_ready:
            return
        if step in _SETUP_STEPS:
            if self._since is None:
                self._since = now_s
                # One set up before tonight is already aligned and focused, so
                # its setup is short and says nothing of another target's.
                self._is_sample = target_id not in self._begun
                self._begun.add(target_id)
                self._save()
        elif step in _PICTURE_STEPS:
            if self._since is not None:
                if self._is_sample:
                    samples = self._first if self._is_first else self._later
                    samples.append(now_s - self._since)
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


@dataclass
class RunProgress:
    """What has been seen of the night that runs.

    Times of the setup are measured from one look at the night to another, on
    a clock that only goes forward.
    """

    is_running: bool = False
    """Whether a session runs or is paused."""
    target_id: str | None = None
    """The target being taken."""
    began: datetime | None = None
    """When it was started on; `None` while the telescope waits for it."""
    step: str | None = None
    """What the telescope does."""
    taken_s: float | None = None
    """What its setup took, once done."""
    taken_by_target: dict[str, float] = field(default_factory=dict)
    """What each setup of this run of the program took, by target id."""
    since: float | None = None
    is_ready: bool = False
    is_first: bool = True
    samples: _SetupSamples = field(default_factory=_SetupSamples)
    """The setup times kept for later nights."""

    def keep_setup_times(self, logs_db_path: str) -> None:
        """Keep the measured setup times beside the logs database."""
        self.samples.keep_in(Path(logs_db_path).parent / _SETUP_FILE)

    def observe(self, state: str, target_id: str | None, step: str | None, now_s: float) -> None:
        """Take note of one look at the night.

        Parameters
        ----------
        state : `str`
            The session's state.
        target_id : `str` or `None`
            The target it names.
        step : `str` or `None`
            What the telescope does for it.
        now_s : `float`
            The forward-only clock.
        """
        self.samples.observe(target_id if state in _MEASURED_STATES else None, step, now_s)
        # Out of reach, what was seen last still holds.
        if state == "offline":
            return
        self.is_running = state in _GOING
        self.step = step
        target = target_id if self.is_running else None
        if target is None:
            self.is_first = True
        if target != self.target_id:
            self.target_id, self.began, self.since, self.is_ready = target, None, None, False
            self.taken_s = None
        if target is None:
            return
        if self.began is None and step not in (None, "waiting"):
            self.began = datetime.now(UTC)
        if self.is_ready:
            return
        if step in _SETUP_STEPS:
            self.since = now_s if self.since is None else self.since
        elif step in _PICTURE_STEPS:
            if self.since is not None:
                self.taken_s = now_s - self.since
                self.taken_by_target[target] = self.taken_s
            self.is_ready = True
            self.is_first = False

    def setup_left_s(
        self, target_ids: Sequence[str], first_s: float, later_s: float, now_s: float
    ) -> list[float]:
        """Give the setup time still to come before each observation.

        Observations of one target in a row are one job, set up once. The job
        under way comes first, whatever its place in the plan.

        Parameters
        ----------
        target_ids : `~collections.abc.Sequence` [`str`]
            The target of each observation with pictures left, in the plan's
            order.
        first_s, later_s : `float`
            What the night's first setup and a later one usually take.
        now_s : `float`
            The forward-only clock.

        Returns
        -------
        times_s : `list` [`float`]
            For each observation; 0 before all but the first of a job.
        """
        ids = list(target_ids)
        order = list(range(len(ids)))
        start = next((index for index, target in enumerate(ids) if target == self.target_id), None)
        if start is not None:
            end = start
            while end < len(ids) and ids[end] == self.target_id:
                end += 1
            order = [*range(start, end), *range(start), *range(end, len(ids))]
        times = [0.0] * len(ids)
        is_first, previous = self.is_first, None
        for index in order:
            if ids[index] == previous:
                continue
            previous = ids[index]
            if index == start and self.is_ready:
                continue
            usual_s = first_s if is_first else later_s
            is_first = False
            if index == start and self.since is not None:
                usual_s = max(usual_s - (now_s - self.since), 0.0)
            times[index] = usual_s
        return times
