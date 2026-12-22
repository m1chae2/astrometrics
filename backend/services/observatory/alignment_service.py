"""Purpose: Start and stop mount centering, and serve the alignment records.

Description: Centering the mount on a target by plate solving is
``control.mount.slew(destination, center=True)`` in the wayfinding
library, which records each round as an alignment attempt. This service
only runs that call on a background thread and stops it, lists the
recorded nights through ``review.alignment.query_nights``, reads the
stored attempts, grouped by target, with ``review.alignment.query``, and
records the plate-solve syncs and polar alignment runs that another
program (such as Ekos) sends to the mount
(``review.alignment.record_external``).
"""

import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from astrometricslib import SkyPosition, TargetCatalog
from astrometricslib.exceptions import AstrometricsError, InvalidArgumentError, StorageError
from backend.services.coordinate_text import parse_coordinate_text
from backend.services.error_logging import log_failure
from wayfindinglib import ObservatoryControl

logger = logging.getLogger(__name__)

CENTERING_MAX_ITERATIONS = 10
"""Most plate-solve rounds one centering run makes."""

RECENT_ATTEMPTS_SHOWN = 50
"""How many recorded attempts the live status lists when no run is active."""

SOLVING_ATTEMPT = {
    "status": "solving",
    "deltaRaArcsec": None,
    "deltaDecArcsec": None,
    "ra": None,
    "dec": None,
    "pointingErrorArcsec": None,
    "timestamp": None,
    "targetName": None,
    "sessionId": None,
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

    `AlignmentService` keeps one of these for each read it repeats on every
    poll, and `AlignmentService._reread_if_stale` decides when to read again.
    """

    def __init__(self) -> None:
        """Start with nothing read yet."""
        self.value: Any = None
        self.has_value = False
        self.change_count = 0
        self.while_active = False
        self.read_at = 0.0


class AlignmentService:
    """Run mount centering in the background and report alignment records."""

    def __init__(
        self,
        observatory_api: ObservatoryControl,
        targets: TargetCatalog | None = None,
        review: Any = None,
    ) -> None:
        """Keep the control, the review and the targets.

        Parameters
        ----------
        observatory_api : `ObservatoryControl`
            The Wayfinder's `control`, which runs the centering.
        review : `ObservationReview`, optional
            The Wayfinder's `review`, which lists the recorded nights and
            groups attempts by target.
        targets : `astrometricslib.TargetCatalog`, optional
            The target library, whose frames show when each target was
            tracked in a night's view.
        """
        self._observatory = observatory_api
        self._review = review
        self._targets = targets
        self._alignment_thread: threading.Thread | None = None
        # Set by a cancel, so a run that is only just starting does not begin.
        self._cancel_requested = threading.Event()
        self._is_starting = False
        self._run_started_at: float | None = None
        # The last reads of the recorded attempts and of the polar alignment.
        # `_change_count` goes up whenever something new may have been
        # stored; a kept read made at an older count is read again.
        self._change_count = 1
        self._kept_attempts = _KeptRead()
        self._kept_polar_alignment = _KeptRead()

    def get_attempts(self) -> dict[str, list[dict]]:
        """List the live alignment attempts, and the same grouped by target.

        Since a centering run was started, these are the attempts recorded
        from then on, with a ``solving`` entry while it runs. Before any
        run, they are the most recent recorded attempts.

        Returns
        -------
        live : `dict` [`str`, `list` [`dict`]]
            ``alignmentAttempts``: one dict per attempt, oldest first.
            ``alignmentTargets``: the same attempts grouped into one
            session per target, with jitter and drift rates, worked out by
            the library.

        Notes
        -----
        The recorded attempts are read again only when they can have
        changed: a program other than this one stored a sync
        (`poll_external_syncs`), a centering run started, is running or has
        just ended, or `ATTEMPTS_REREAD_SECONDS` have passed. Otherwise the
        last read is reused. The ``solving`` entry is added on every call,
        so it appears and disappears at once.
        """
        active = self.is_active()
        kept = self._reread_if_stale(self._kept_attempts, self._read_attempts, active)
        attempts = list(kept["alignmentAttempts"])
        if active:
            attempts.append(dict(SOLVING_ATTEMPT))
        return {"alignmentAttempts": attempts, "alignmentTargets": kept["alignmentTargets"]}

    def _reread_if_stale(self, kept: _KeptRead, read: Callable[[], Any], active: bool) -> Any:
        """Return a kept read, reading again only when it can have changed.

        Parameters
        ----------
        kept : `_KeptRead`
            The last answer of this read.
        read : `~collections.abc.Callable`
            Makes a fresh read.
        active : `bool`
            Whether a centering run is active now.

        Returns
        -------
        value : `Any`
            The kept answer, or the fresh one when it was stale. It is stale
            when nothing was read yet, something may have been stored since
            (`poll_external_syncs`, a run starting), a run is active or was
            at the last read, or `ATTEMPTS_REREAD_SECONDS` have passed.
        """
        stale = (
            not kept.has_value
            or kept.change_count != self._change_count
            or active
            or kept.while_active
            or time.monotonic() - kept.read_at >= ATTEMPTS_REREAD_SECONDS
        )
        if stale:
            kept.change_count = self._change_count
            kept.value = read()
            kept.has_value = True
            kept.while_active = active
            kept.read_at = time.monotonic()
        return kept.value

    def _read_attempts(self) -> dict[str, list[dict]]:
        """Read the recorded attempts from the review.

        Returns
        -------
        recorded : `dict` [`str`, `list` [`dict`]]
            ``alignmentAttempts`` and ``alignmentTargets``, as in
            `get_attempts` but without the ``solving`` entry.
        """
        started = self._run_started_at
        records = self._require_review().alignment.query(
            limit=RECENT_ATTEMPTS_SHOWN,
            since=None if started is None else datetime.fromtimestamp(started, UTC),
        )
        # The live list names no night, as before the library kept it.
        attempts = [
            {**attempt.model_dump(mode="json", by_alias=True), "sessionId": None}
            for attempt in records.attempts
        ]
        return {
            "alignmentAttempts": attempts,
            "alignmentTargets": [target.model_dump(mode="json", by_alias=True) for target in records.targets],
        }

    def _require_review(self) -> Any:
        """Return the review, or fail clearly if none was given.

        Returns
        -------
        review : `ObservationReview`
            The Wayfinder's review.

        Raises
        ------
        InvalidArgumentError
            If the service was built without a review.
        """
        if self._review is None:
            raise InvalidArgumentError("The alignment service was built without a review.")
        return self._review

    def get_polar_alignment(self) -> dict[str, Any]:
        """Get current or latest polar alignment assistant status.

        The answer is kept and read again only when it can have changed, by
        the same rules as `get_attempts`.

        Returns
        -------
        status : `dict` [`str`, `Any`]
            Polar alignment metrics and coordinates, camelCase keys. The
            library reads a run in progress first, then the last stored
            run.
        """
        return self._reread_if_stale(self._kept_polar_alignment, self._read_polar_alignment, self.is_active())

    def _read_polar_alignment(self) -> dict[str, Any]:
        """Read the polar alignment status from the review.

        Returns
        -------
        status : `dict` [`str`, `Any`]
            As in `get_polar_alignment`.
        """
        return self._require_review().alignment.get_polar_alignment().model_dump(by_alias=True)

    def list_sessions(self) -> list[dict[str, Any]]:
        """List the nights that recorded alignment data, newest first.

        Returns
        -------
        sessions : `list` [`dict` [`str`, `Any`]]
            One summary per night, from ``review.alignment.query_nights``,
            with camelCase keys.
        """
        nights = self._require_review().alignment.query_nights(limit=50)
        return [night.model_dump(mode="json", by_alias=True) for night in nights]

    def get_session_data(self, session_id: str = "") -> dict[str, Any]:
        """Fetch alignment attempts and polar alignment data for a session.

        Parameters
        ----------
        session_id : `str`, optional
            Session identifier or date string. Empty by default.

        Returns
        -------
        data : `dict` [`str`, `Any`]
            ``alignmentAttempts`` (a status the model does not know reads
            as ``aligned``), ``alignmentTargets`` (the attempts grouped by
            target, with jitter and drift rates, from
            ``review.alignment.query``) and ``polarAlignment``. ``"all"``
            reads every night.
        """
        if not session_id:
            return {"alignmentAttempts": [], "alignmentTargets": [], "polarAlignment": None}
        night = None if session_id in ("all", "*") else session_id
        try:
            records = self._require_review().alignment.query(
                night=night, include=["tracking"] if self._targets is not None else None
            )
        except (StorageError, ValueError, TypeError) as exc:
            logger.debug("Error loading session %s alignment data: %s", session_id, exc)
            return {"alignmentAttempts": [], "alignmentTargets": [], "polarAlignment": None}
        polar = records.polar_alignment
        return {
            "alignmentAttempts": [
                attempt.model_dump(mode="json", by_alias=True) for attempt in records.attempts
            ],
            "alignmentTargets": [target.model_dump(mode="json", by_alias=True) for target in records.targets],
            "polarAlignment": polar.model_dump(mode="json", by_alias=True) if polar is not None else None,
        }

    def get_cumulative_tracking_data(self, limit: int = 10000) -> dict[str, Any]:
        """Fetch cumulative tracking attempts across all recorded sessions.

        Parameters
        ----------
        limit : `int`, optional
            Maximum number of alignment attempts to return (default 10000).

        Returns
        -------
        data : `dict` [`str`, `Any`]
            Dictionary containing cumulative attempts and polar alignment.
        """
        return self.get_session_data("all")

    def poll_external_syncs(self) -> None:
        """Store the plate-solve syncs and polar alignment of other programs.

        The library drains what the INDI session queued and stores it as
        alignment records (``review.alignment.record_external``). The same
        call stores the guide samples of PHD2 or KStars/Ekos.
        """
        poll = self._require_review().alignment.record_external()
        # Anything but a clear "stored nothing" counts as a change.
        if not (poll.sync_count == 0 and poll.polar_alignment_recorded is False):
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
        The first slew is made before the thread starts, so a slew the
        library refuses (a target below the horizon, or monitor mode) raises
        here and the user sees why. Centering then goes on from this slew.
        """
        ra_deg = parse_coordinate_text(target_ra, is_right_ascension=True)
        dec_deg = parse_coordinate_text(target_dec, is_right_ascension=False)
        if self.is_active():
            logger.warning("Alignment already in progress")
            return False
        position = SkyPosition(ra_deg=ra_deg % 360.0, dec_deg=dec_deg)
        self._cancel_requested.clear()
        self._is_starting = True
        try:
            self._observatory.mount.slew(position)
        except BaseException:
            self._is_starting = False
            raise
        self._run_started_at = time.time()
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
                log_failure(logger, error, "Centering on RA=%s, DEC=%s failed", target_ra, target_dec)
            except Exception:  # the top of a background thread: log it, never lose it
                logger.exception("Centering on RA=%s, DEC=%s failed", target_ra, target_dec)

        self._alignment_thread = threading.Thread(target=run, name="centering", daemon=True)
        self._alignment_thread.start()
        self._is_starting = False
        logger.info("Started alignment for RA=%s, DEC=%s", target_ra, target_dec)
        return True

    def cancel_alignment(self) -> bool:
        """Stop the current centering run.

        Stops the mount through `control.mount.stop`, which also ends the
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
        return self._is_starting or (self._alignment_thread is not None and self._alignment_thread.is_alive())
