"""Purpose: Find where in the sky good pictures were taken.

Description: A picture with stars in it shows that nothing stood in front of
that part of the sky. Each frame records the height and azimuth it was taken
at. This reads them from the library's frame records, in the background, so
the Planetarium's map is never kept waiting and no image file is opened. A
frame that the live check called clouded or trailed, or that the stacker set
aside, shows nothing.
"""

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from astrometricslib.arguments import observing_night_id
from astrometricslib.exceptions import AstrometricsError

__all__ = ["PictureSky"]

logger = logging.getLogger(__name__)

READ_EVERY_S = 60.0
"""The least seconds between two looks at the library. Pictures arrive every
few minutes, and one look at what changed costs a small query."""
BAD_VERDICTS = frozenset({"clouded", "trailed"})
"""What the live check says of a picture that does not show open sky."""

Pointings = frozenset[tuple[str, float, float]]
"""Observing night, azimuth and height of the good pictures."""


def _in_a_thread(work: Callable[[], None]) -> None:
    """Run the work in the background."""
    threading.Thread(target=work, name="pictured-sky", daemon=True).start()


class PictureSky:
    """Keep the list of where good pictures were taken.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The library.
    on_change : callable, optional
        Called when a read found a list that differs from the last one.
    clock : callable, optional
        Gives seconds for spacing the reads. For tests.
    start : callable, optional
        Runs a piece of work without waiting for it. For tests.
    """

    def __init__(
        self,
        astrometrics: Any,
        on_change: Callable[[], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
        start: Callable[[Callable[[], None]], None] = _in_a_thread,
    ) -> None:
        """Keep the library; nothing is read yet."""
        self._astrometrics = astrometrics
        self._on_change = on_change
        self._clock = clock
        self._start = start
        self._lock = threading.Lock()
        self._is_reading = False
        self._next_read = float("-inf")
        self._versions: dict[str, str] | None = None
        self._pointings: Pointings = frozenset()

    def pointings(self) -> Pointings:
        """Give the list as last read. It is empty before the first read.

        Returns
        -------
        pointings : `frozenset` [`tuple`]
            Observing night (``YYYY-MM-DD``), azimuth and height.
        """
        return self._pointings

    def refresh(self) -> None:
        """Start a read in the background, unless one ran lately or runs."""
        with self._lock:
            now = self._clock()
            if self._is_reading or now < self._next_read:
                return
            self._is_reading = True
            self._next_read = now + READ_EVERY_S
        self._start(self._read)

    def _read(self) -> None:
        """Read the frame records again, if any target changed.

        A library that cannot be read keeps the last list, and is tried again
        at the next refresh.
        """
        try:
            versions = dict(self._astrometrics.targets.get_record_versions().versions)
            if versions == self._versions:
                return
            found: set[tuple[str, float, float]] = set()
            for target in self._astrometrics.targets.query():
                for frame in target.frames:
                    azimuth, height = frame.pointing.azimuth_deg, frame.pointing.altitude_deg
                    started = frame.capture.started_at
                    if (
                        azimuth is None
                        or height is None
                        or started is None
                        or height < 0
                        or frame.exclusion is not None
                        or frame.quality.verdict in BAD_VERDICTS
                    ):
                        continue
                    night = observing_night_id(started.timestamp())
                    found.add((night, round(float(azimuth), 2), round(float(height), 2)))
            self._versions = versions
            is_new = found != self._pointings
            self._pointings = frozenset(found)
            if is_new and self._on_change is not None:
                self._on_change()
        except (AstrometricsError, OSError) as error:
            logger.debug("Could not read where pictures were taken: %s", error)
        finally:
            with self._lock:
                self._is_reading = False
