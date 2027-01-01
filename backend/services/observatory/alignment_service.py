"""Purpose: Start and stop mount centering, and serve its attempts.

Description: Centering the mount on a target by plate solving is
``observatory.mount.slew(destination, center=True)`` in the wayfinding
library, which records each round as an alignment attempt. This service
only runs that call on a background thread and stops it, and reads the
newest stored attempts from ``observatory.performance``. The
library stores what another program (such as Ekos) does by itself, and the
mount's status says when the newest alignment was made.
"""

import logging
import threading
import time
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

import astropy.units as u
from astropy.coordinates import SkyCoord

from astrometricslib.exceptions import AstrometricsError
from backend.services.coordinate_text import parse_coordinate_text
from backend.services.error_logging import log_failure

logger = logging.getLogger(__name__)

CENTERING_MAX_ITERATIONS = 10
"""Most plate-solve rounds one centering run makes."""

START_WAIT_SECONDS = 6.0
"""Longest wait for the mount to move, or for a refusal, after a start."""

_LOOK_SECONDS = 0.2
"""Time between two looks at the mount during that wait."""

SOLVING_ATTEMPT = {
    "status": "solving",
    "delta_ra_arcsec": None,
    "delta_dec_arcsec": None,
    "ra": None,
    "dec": None,
    "pointing_error_arcsec": None,
    "timestamp": None,
    "target_name": None,
    "session_id": None,
}
"""The placeholder row shown while a centering run waits for a solve."""


#: Seconds after which the kept attempt list is read again even when nothing
#: is known to have changed. Every way the list changes is already caught
#: (a stored sync from another program, a centering run starting, running
#: or ending), so this is only a safety net, for example for a record
#: another program wrote straight into the shared library. The app polls
#: every 2 s, so 60 s is 30 polls: long enough to save almost all of the
#: reads of an idle night (measured 2026-12-11: 50 attempts and 23 targets
#: rebuilt every 2 s), short enough that a missed change shows within a minute.
ATTEMPTS_REREAD_SECONDS = 60.0


class _KeptRead:
    """The last answer of one read, and when it was made.

    `AlignmentService._is_stale` decides when to read again.
    """

    def __init__(self) -> None:
        """Start with nothing read yet."""
        self.value: Any = None
        self.has_value = False
        self.change_count = 0
        self.while_active = False
        self.read_at = 0.0


def _attempts_of(nights: Iterable[Any]) -> list[Any]:
    """List the plate solves of some nights.

    Parameters
    ----------
    nights : `~collections.abc.Iterable` [`NightPerformance`]
        The nights.

    Returns
    -------
    attempts : `list` [`AlignmentAttempt`]
        The plate solves, target by target.
    """
    return [attempt for night in nights for alignment in night.alignments for attempt in alignment.attempts]


class AlignmentService:
    """Run mount centering in the background and report alignment records."""

    def __init__(self, observatory_api: Any) -> None:
        """Keep the control.

        Parameters
        ----------
        observatory_api : `Any`
            The Wayfinder's `observatory`, which runs the centering and keeps
            the stored attempts.
        """
        self._observatory = observatory_api
        self._alignment_thread: threading.Thread | None = None
        # Set by a cancel, so a run that is only just starting does not begin.
        self._cancel_requested = threading.Event()
        self._run_started_at: float | None = None
        # The last read of the recorded attempts, and the time of the newest
        # alignment the mount reported. `_change_count` goes up whenever
        # something new may have been stored; a kept read made at an older
        # count is read again.
        self._change_count = 1
        self._kept_attempts = _KeptRead()
        self._reading_thread: threading.Thread | None = None
        self._last_alignment_at: datetime | None = None

    def get_attempts(self) -> dict[str, list[dict]]:
        """List the live alignment attempts.

        Since a centering run was started, these are the attempts recorded
        from then on, with a ``solving`` entry while it runs. Before any
        run, they are the attempts of the newest night that has any.

        Returns
        -------
        live : `dict` [`str`, `list` [`dict`]]
            ``alignment_attempts``: one dict per attempt, oldest first.

        Notes
        -----
        The recorded attempts are read again only when they can have
        changed: a newer alignment was stored
        (`note_last_alignment`), a centering run started, is running or has
        just ended, or `ATTEMPTS_REREAD_SECONDS` have passed. Otherwise the
        last read is reused. While no run is active the read is made on a
        thread of its own and the last answer is given meanwhile: the first
        read of a night may take some seconds, and the telescope status is
        polled through this method. The ``solving`` entry is added on every
        call, so it appears and disappears at once.
        """
        active = self.is_active()
        kept = self._kept_attempts
        if self._is_stale(kept, active):
            if active or kept.while_active:
                self._read_again(kept, active)
            elif self._reading_thread is None or not self._reading_thread.is_alive():
                self._reading_thread = threading.Thread(
                    target=self._read_again, args=(kept, active), name="alignment-attempts", daemon=True
                )
                self._reading_thread.start()
        attempts = list(kept.value or [])
        if active:
            attempts.append(dict(SOLVING_ATTEMPT))
        return {"alignment_attempts": attempts}

    def _is_stale(self, kept: _KeptRead, active: bool) -> bool:
        """Say whether the kept attempts can have changed since they were read.

        Parameters
        ----------
        kept : `_KeptRead`
            The last read.
        active : `bool`
            Whether a centering run is active now.

        Returns
        -------
        stale : `bool`
            `True` when nothing was read yet, something may have been stored
            since (`note_last_alignment`, a run starting), a run is active or
            was at the last read, or `ATTEMPTS_REREAD_SECONDS` have passed.
        """
        return (
            not kept.has_value
            or kept.change_count != self._change_count
            or active
            or kept.while_active
            or time.monotonic() - kept.read_at >= ATTEMPTS_REREAD_SECONDS
        )

    def _read_again(self, kept: _KeptRead, active: bool) -> None:
        """Read the attempts and keep them.

        Parameters
        ----------
        kept : `_KeptRead`
            Where to keep them.
        active : `bool`
            Whether a centering run is active now.
        """
        change_count = self._change_count
        try:
            kept.value = self._read_attempts()
        except AstrometricsError as error:
            # The list is only information; the next poll tries again.
            logger.debug("Could not read the alignment attempts: %s", error)
            return
        kept.change_count = change_count
        kept.has_value = True
        kept.while_active = active
        kept.read_at = time.monotonic()

    def _read_attempts(self) -> list[dict]:
        """Read the recorded attempts from the library.

        Returns
        -------
        attempts : `list` [`dict`]
            As in `get_attempts`, but without the ``solving`` entry.
        """
        performance = self._observatory.performance
        started = self._run_started_at
        attempts: list[Any] = []
        if started is not None:
            nights = performance.query(since=datetime.fromtimestamp(started, UTC))
            attempts = [item for item in _attempts_of(nights) if (item.timestamp or 0.0) >= started]
        else:
            offset: int | None = 0
            while offset is not None and not attempts:
                page = performance.query(limit=1, offset=offset)
                attempts, offset = _attempts_of(page), page.next_offset
        attempts.sort(key=lambda item: item.timestamp or 0.0)
        # The live list names no night.
        return [{**item.model_dump(mode="json"), "session_id": None} for item in attempts]

    def note_last_alignment(self, last_alignment_at: datetime | None) -> None:
        """Take in when the newest alignment was made.

        Parameters
        ----------
        last_alignment_at : `datetime` or `None`
            From the mount's status. A new time makes the next
            `get_attempts` read the attempts again.
        """
        if last_alignment_at != self._last_alignment_at:
            self._last_alignment_at = last_alignment_at
            self._change_count += 1

    def start_alignment(self, target_ra: str, target_dec: str) -> bool:
        """Start centering the mount on a sky position, in the background.

        Parameters
        ----------
        target_ra : `str`
            Target right ascension as text, such as ``"12h 00m 00s"``.
        target_dec : `str`
            Target declination as text, such as ``"+45d 00m 00s"``.

        Returns
        -------
        started : `bool`
            `True` if the centering thread was started, `False` if a run
            is already active. A coordinate that cannot be read raises
            `InvalidArgumentError` instead.

        Notes
        -----
        It returns when the mount moves. A run that ends before that raises
        its error here, so the user sees why: the target is below the
        horizon, a night runs, KStars is closed, or the app is in monitor
        mode. Nothing has moved then.
        """
        ra_deg = parse_coordinate_text(target_ra, is_right_ascension=True)
        dec_deg = parse_coordinate_text(target_dec, is_right_ascension=False)
        if self.is_active():
            logger.warning("Alignment already in progress")
            return False
        position = SkyCoord(ra_deg * u.deg, dec_deg * u.deg)
        self._cancel_requested.clear()
        self._run_started_at = time.time()
        refusals: list[Exception] = []
        is_waiting = threading.Event()
        is_waiting.set()
        self._change_count += 1

        def run() -> None:
            """Center the mount; the top of a background thread."""
            if self._cancel_requested.is_set():
                logger.info("Centering on RA=%s, DEC=%s was cancelled", target_ra, target_dec)
                return
            try:
                self._observatory.mount.slew(position, center=True, max_iterations=CENTERING_MAX_ITERATIONS)
                logger.info("Centering on RA=%s, DEC=%s finished", target_ra, target_dec)
            except AstrometricsError as error:
                if is_waiting.is_set():
                    refusals.append(error)
                    return
                log_failure(logger, error, "Centering on RA=%s, DEC=%s failed", target_ra, target_dec)
            except Exception:  # the top of a background thread: log it, never lose it
                logger.exception("Centering on RA=%s, DEC=%s failed", target_ra, target_dec)

        thread = threading.Thread(target=run, name="centering", daemon=True)
        self._alignment_thread = thread
        thread.start()
        deadline = time.monotonic() + START_WAIT_SECONDS
        while thread.is_alive() and time.monotonic() < deadline and not self._mount_moves():
            thread.join(timeout=_LOOK_SECONDS)
        is_waiting.clear()
        if refusals:
            raise refusals[0]
        logger.info("Started alignment for RA=%s, DEC=%s", target_ra, target_dec)
        return True

    def _mount_moves(self) -> bool:
        """Say whether the mount is on its way.

        Returns
        -------
        moves : `bool`
            `False` as well when the mount does not answer.
        """
        try:
            mount = self._observatory.get_status(parts=["mount"]).mount
            return mount.tracking_status in ("Slewing", "Parking")
        except AstrometricsError:
            return False

    def cancel_alignment(self) -> bool:
        """Stop the current centering run.

        Stops the mount through `observatory.mount.stop`, which also ends the
        centering loop before its next step. The stop is sent even when no
        run is active; stopping a still mount does nothing.

        Returns
        -------
        cancelled : `bool`
            `True` once the run has been stopped and its thread joined;
            `False` if no run was active.

        Notes
        -----
        In monitor mode the library raises `PermissionDeniedError` (issue
        #95, decision U4); this service lets the error through.
        """
        active = self.is_active()
        self._cancel_requested.set()
        self._observatory.mount.stop()
        if not active:
            logger.warning("No alignment in progress")
            return False
        logger.info("Cancelled alignment")
        # One stop is enough: the loop knows of each stop since its first
        # slew. Another one could end a motion that the user starts next.
        if self._alignment_thread is not None:
            self._alignment_thread.join(timeout=5.0)
        return True

    def is_active(self) -> bool:
        """Check whether a centering run is active.

        Returns
        -------
        active : `bool`
            `True` if a centering thread is running.
        """
        return self._alignment_thread is not None and self._alignment_thread.is_alive()
