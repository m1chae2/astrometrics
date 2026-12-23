"""Purpose: Keep advancing an observing session's queue until it is done.

Description: `advance_session` runs one cycle: at most one entry. A
session's queue is worked through by calling it again and again.
`run_queue` does that until the queue has nothing left to run, the
run is stopped or held back (for example, because the safety gate does
not permit observing), or the caller pauses it. An entry whose
start time is still ahead is waited for, a few seconds at a time.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

from wayfindinglib.models.session.observation_session import QueueEntryStatus, SessionStatus

if TYPE_CHECKING:
    from wayfindinglib.models.session.observation_session import ObservationSession

__all__ = ["POLL_SECONDS", "has_pending", "run_queue"]

logger = logging.getLogger(__name__)

POLL_SECONDS = 5.0
"""Wait between cycles while the next entry's start time is still ahead."""

_STOPPING_STATUSES = (SessionStatus.COMPLETED, SessionStatus.ABORTED, SessionStatus.SUSPENDED)


def has_pending(session: ObservationSession | None) -> bool:
    """Say whether an entry still waits to run.

    Parameters
    ----------
    session : `ObservationSession` or `None`
        The session.

    Returns
    -------
    has_pending : `bool`
        `True` when an entry with a start time has not run. Also for a
        session that is not known yet.
    """
    return session is None or any(
        entry.status == QueueEntryStatus.PENDING and entry.computed_start_time is not None
        for entry in session.queue
    )


def run_queue(
    advance_once: Callable[[], ObservationSession],
    is_pausing: Callable[[], bool],
    wait: Callable[[float], None],
) -> ObservationSession | None:
    """Advance a session cycle after cycle until there is nothing to run.

    Parameters
    ----------
    advance_once : `Callable` [[], `ObservationSession`]
        Runs one cycle and returns the saved session.
    is_pausing : `Callable` [[], `bool`]
        Says whether to end after the current cycle.
    wait : `Callable` [[`float`], `None`]
        Waits between cycles. It may return early.

    Returns
    -------
    session : `ObservationSession` or `None`
        The session after the last cycle, or `None` if it was paused before
        the first.
    """
    session = None
    while not is_pausing():
        before = {entry.id: entry.status for entry in session.queue} if session else {}
        session = advance_once()
        if session.status in _STOPPING_STATUSES:
            logger.info(
                "Queue of session %s stopped: %s %s", session.id, session.status, session.status_detail
            )
            break
        if not has_pending(session):
            break
        ran = any(before.get(entry.id) != entry.status for entry in session.queue)
        if not ran:
            wait(POLL_SECONDS)
    return session
