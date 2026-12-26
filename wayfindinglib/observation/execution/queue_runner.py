"""Purpose: Keep advancing a run's queue until it is done.

Description: `advance_run` runs one cycle: at most one entry. A
run's queue is worked through by calling it again and again.
`run_queue` does that until the queue has nothing left to run, the
run is stopped or held back (for example, because the safety gate does
not permit observing), or the caller pauses it. An entry whose
start time is still ahead is waited for, a few seconds at a time.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

from wayfindinglib.models.session.schedule_run_state import QueueEntryStatus, RunStatus

if TYPE_CHECKING:
    from wayfindinglib.models.session.schedule_run_state import ScheduleRunState

__all__ = ["POLL_SECONDS", "has_pending", "run_queue"]

logger = logging.getLogger(__name__)

POLL_SECONDS = 5.0
"""Wait between cycles while the next entry's start time is still ahead."""

_STOPPING_STATUSES = (RunStatus.COMPLETED, RunStatus.ABORTED, RunStatus.SUSPENDED)


def has_pending(state: ScheduleRunState | None) -> bool:
    """Say whether an entry still waits to run.

    Parameters
    ----------
    state : `ScheduleRunState` or `None`
        The run.

    Returns
    -------
    has_pending : `bool`
        `True` when an entry with a start time has not run. Also for a
        run that is not known yet.
    """
    return state is None or any(
        entry.status == QueueEntryStatus.PENDING and entry.computed_start_time is not None
        for entry in state.queue
    )


def run_queue(
    advance_once: Callable[[], ScheduleRunState],
    is_pausing: Callable[[], bool],
    wait: Callable[[float], None],
) -> ScheduleRunState | None:
    """Advance a run cycle after cycle until there is nothing to run.

    Parameters
    ----------
    advance_once : `Callable` [[], `ScheduleRunState`]
        Runs one cycle and returns the saved run.
    is_pausing : `Callable` [[], `bool`]
        Says whether to end after the current cycle.
    wait : `Callable` [[`float`], `None`]
        Waits between cycles. It may return early.

    Returns
    -------
    state : `ScheduleRunState` or `None`
        The run after the last cycle, or `None` if it was paused before
        the first.
    """
    state = None
    while not is_pausing():
        before = {entry.id: entry.status for entry in state.queue} if state else {}
        state = advance_once()
        if state.status in _STOPPING_STATUSES:
            logger.info("Queue of run %s stopped: %s %s", state.id, state.status, state.status_detail)
            break
        if not has_pending(state):
            break
        ran = any(before.get(entry.id) != entry.status for entry in state.queue)
        if not ran:
            wait(POLL_SECONDS)
    return state
