"""How far a night that runs has come, for the times of its targets."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

__all__ = ["RunProgress"]

_GOING = ("running", "pausing", "stopping", "paused")
_SETUP_STEPS = ("moving", "aligning", "focusing", "guiding")
_PICTURE_STEPS = ("imaging", "dithering")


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
