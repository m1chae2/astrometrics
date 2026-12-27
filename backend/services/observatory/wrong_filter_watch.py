"""Purpose: Notice pictures being taken through another filter than planned.

Description: A filter wheel that does not turn, or one whose slot names are
wrong, spoils every picture until somebody looks. `WrongFilterWatch` looks at
the newest pictures of the target being taken, as they arrive in the library,
and keeps the "wrong filter" alert while the newest one is wrong. The system
state carries it to the desktop app and to a phone.

The alert's id is made from the target and the time of the first wrong
picture, so each occurrence is announced once. It is taken down by a picture
in a planned filter, by the next target and by the end of the session.
"""

import logging
import math
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from astrometricslib.exceptions import AstrometricsError
from backend.services.infrastructure.system_status_service import SystemAlert

logger = logging.getLogger(__name__)

LOOK_SECONDS = 10.0
"""Seconds between two looks at the library. Pictures arrive far apart."""

CLOCK_MARGIN = timedelta(seconds=60)
"""How much older than the start of the target a picture may be and still
belong to it, for the clock of the telescope computer."""


class WrongFilterWatch:
    """Follow the pictures of the target being taken."""

    def __init__(
        self,
        read_frames: Callable[[str], Sequence[Any]],
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        """Start with nothing seen.

        Parameters
        ----------
        read_frames : callable
            Gives a target's frame records.
        clock : callable, optional
            Seconds on a clock that only goes forward.
        now : callable, optional
            The time of day, as the frames are dated.
        """
        self._read_frames = read_frames
        self._clock = clock
        self._now = now
        self._target: str | None = None
        self._since = now()
        self._looked_at: float | None = None
        self._alert: SystemAlert | None = None

    def alerts(self, taking: tuple[str, tuple[str, ...], tuple[float, ...]] | None) -> list[dict[str, str]]:
        """Give the alert that is raised now.

        Parameters
        ----------
        taking : `tuple` or `None`
            The target being taken, the short names of the filters its plan
            asks for and the plan's exposure times in seconds, or `None`
            without a session.

        Returns
        -------
        alerts : `list` of `dict`
            The fields of `SystemAlert`; empty when all is well.
        """
        target = None if taking is None else taking[0]
        if target != self._target:
            self._target, self._since = target, self._now()
            self._alert, self._looked_at = None, None
        if taking is not None and taking[1]:
            moment = self._clock()
            if self._looked_at is None or moment - self._looked_at >= LOOK_SECONDS:
                self._looked_at = moment
                self._look(*taking)
        return [] if self._alert is None else [self._alert.model_dump()]

    def _look(self, target: str, planned: tuple[str, ...], exposures: tuple[float, ...]) -> None:
        """Judge the newest picture of the target.

        Only pictures as long as the plan's count: a picture for aligning or
        focusing is taken through another filter on purpose.
        """
        try:
            frames = self._read_frames(target)
        except (AstrometricsError, OSError) as error:
            logger.debug("Could not read the pictures of %s: %s", target, error)
            return
        earliest = self._since - CLOCK_MARGIN
        newer = sorted(
            (
                (frame.capture.started_at, frame.capture.filter.name)
                for frame in frames
                if frame.capture.started_at is not None
                and frame.capture.started_at >= earliest
                # A picture that names no filter says nothing.
                and frame.capture.filter.name != "NONE"
                and frame.capture.exposure_s is not None
                and any(math.isclose(frame.capture.exposure_s, wanted, rel_tol=0.02) for wanted in exposures)
            ),
            key=lambda pair: pair[0],
        )
        if not newer:
            return
        if newer[-1][1] in planned:
            self._alert = None
            return
        if self._alert is not None:
            return
        first = newer[-1][0]
        for started_at, name in reversed(newer):
            if name in planned:
                break
            first = started_at
        self._alert = SystemAlert(
            id=f"wrong_filter:{target}:{int(first.timestamp())}",
            kind="wrong_filter",
            message=f"{target} is being taken through {newer[-1][1]}, not {' or '.join(planned)}.",
            since=first.isoformat(),
        )
