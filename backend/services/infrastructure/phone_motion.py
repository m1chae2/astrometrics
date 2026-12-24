"""Purpose: Keep one phone's motion calls safe.

Description: A phone is on a wireless network, so its calls can be late, and
it can vanish while an arrow is held. `PhoneMotion`, one per connection,
makes three rules hold:

* Calls that move the mount run one at a time, in the order received.
* A stop or an abort never waits for them. An older call that has not started
  is dropped. One that is running is followed by another stop.
* A held arrow is a lease that each repeat renews. When it runs out, or the
  connection ends, the stop is sent from here, and an abort if that fails.

The desktop's own calls do not pass through this module.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any

logger = logging.getLogger(__name__)

#: Seconds a held arrow moves the mount without a repeat from the phone. The
#: phone repeats every 0.5 s, so this allows for four lost repeats.
LEASE_SECONDS = 2.5

#: The most arrows held at once. The mount has four directions and four
#: diagonals.
MAXIMUM_LEASES = 8

#: Seconds the backend waits for stops still being sent when it ends.
FINISH_SECONDS = 5.0

_MOVE = "telescope:manual_move"
_ABORT = "telescope:abort_motion"
_ALIGN_START = "telescope:alignment_start"
_ALIGN_STOP = "telescope:alignment_stop"

#: The calls whose order matters for the mount.
MOTION_METHODS = frozenset({
    _MOVE,
    _ABORT,
    _ALIGN_START,
    _ALIGN_STOP,
    "telescope:park",
    "telescope:set_slew_rate",
    "telescope:set_tracking",
    "telescope:unpark",
})

#: Answers in place of an outcome: the call was a repeat of one still
#: running, or a stop arrived before it could run.
RENEWED = "renewed"
SUPERSEDED = "superseded"

#: Runs one backend call, as ``dispatch_rpc`` does: method, parameters and
#: the function that encodes the result.
Dispatch = Callable[[str, dict[str, Any], Callable[[Any], Any] | None], Awaitable[Any]]

#: Calls that go on even if the connection that asked for them is gone.
_running: set[asyncio.Task] = set()


def _spawn(work: Coroutine[Any, Any, Any]) -> asyncio.Task:
    """Start a task that outlives its caller.

    Returns
    -------
    task : `asyncio.Task`
        The started task.
    """
    task = asyncio.create_task(work)
    _running.add(task)
    task.add_done_callback(_running.discard)
    return task


async def finish_stops() -> None:
    """Wait for calls still running, so a stop is sent before the end."""
    if _running:
        await asyncio.wait(set(_running), timeout=FINISH_SECONDS)


class PhoneMotion:
    """Order one phone connection's motion calls and watch its arrows."""

    def __init__(self, dispatch: Dispatch) -> None:
        """Start with nothing held.

        Parameters
        ----------
        dispatch : callable
            Runs one backend call.
        """
        self._dispatch = dispatch
        # Waiters take an asyncio lock in the order they asked for it.
        self._order = asyncio.Lock()
        self._aborts = 0
        self._stops: dict[str, int] = {}
        self._leases: dict[str, asyncio.TimerHandle] = {}
        # The arrows whose start waits or runs, with the stop count then.
        self._starting: dict[str, tuple[int, int]] = {}
        self._closed = False

    async def call(
        self, method: str, params: dict[str, Any], encode: Callable[[Any], Any] | None = None
    ) -> Any:
        """Run a motion call under the rules of this module.

        The caller must start these in the order the phone sent them.

        Parameters
        ----------
        method : `str`
            One of `MOTION_METHODS`.
        params : `dict`
            The phone's parameters.
        encode : callable, optional
            Encodes the result.

        Returns
        -------
        outcome : `object`
            The outcome of `dispatch`, or `RENEWED` or `SUPERSEDED`.
        """
        if self._closed:
            return SUPERSEDED
        if method == _ABORT:
            self._aborts += 1
            held = dict(self._leases)
            return await asyncio.shield(_spawn(self._abort(params, encode, held)))
        if method == _ALIGN_STOP:
            self._stops["align"] = self._stops.get("align", 0) + 1
            return await asyncio.shield(_spawn(self._dispatch(method, params, encode)))
        if method != _MOVE:
            subject = "align" if method == _ALIGN_START else ""
            return await asyncio.shield(
                _spawn(self._in_order(method, params, encode, subject, self._mark(subject)))
            )

        direction = str(params.get("direction"))
        params = {"direction": params.get("direction"), "start": bool(params.get("start", True))}
        if not params["start"]:
            self._stops[direction] = self._stops.get(direction, 0) + 1
            lease = self._leases.get(direction)
            return await asyncio.shield(_spawn(self._stop_arrow(direction, params, encode, lease)))
        if direction not in self._leases and len(self._leases) >= MAXIMUM_LEASES:
            return SUPERSEDED
        self._hold(direction)
        mark = self._mark(direction)
        if self._starting.get(direction) == mark:
            return RENEWED
        self._starting[direction] = mark
        return await asyncio.shield(_spawn(self._in_order(method, params, encode, direction, mark)))

    def close(self) -> None:
        """Stop every held arrow and drop what waits; safe to call twice."""
        self._closed = True
        for direction in list(self._leases):
            self._expire(direction)

    def _mark(self, subject: str) -> tuple[int, int]:
        """Count the stops that apply to a subject so far.

        Returns
        -------
        mark : `tuple` [`int`, `int`]
            The aborts and the subject's own stops.
        """
        return self._aborts, self._stops.get(subject, 0)

    async def _in_order(
        self,
        method: str,
        params: dict[str, Any],
        encode: Callable[[Any], Any] | None,
        subject: str,
        mark: tuple[int, int],
    ) -> Any:
        """Run a call after the ones before it, unless a stop arrived.

        Returns
        -------
        outcome : `object`
            The outcome, or `SUPERSEDED`.
        """
        try:
            async with self._order:
                if self._closed or self._mark(subject) != mark:
                    return SUPERSEDED
                outcome = await self._dispatch(method, params, encode)
                # A stop that arrived meanwhile may have been carried out
                # first, so it is sent again.
                aborts, stops = self._mark(subject)
                if aborts != mark[0] and method in (_MOVE, _ALIGN_START, "telescope:park"):
                    await self._dispatch(_ABORT, {}, None)
                elif stops != mark[1] and method == _MOVE:
                    await self._release(subject)
                elif stops != mark[1] and method == _ALIGN_START:
                    await self._dispatch(_ALIGN_STOP, {}, None)
                return outcome
        finally:
            if method == _MOVE and self._starting.get(subject) == mark:
                del self._starting[subject]

    async def _abort(
        self,
        params: dict[str, Any],
        encode: Callable[[Any], Any] | None,
        held: dict[str, asyncio.TimerHandle],
    ) -> Any:
        """Abort at once; the arrows held before it are then let go.

        An arrow pressed after the abort arrived keeps its lease.

        Returns
        -------
        outcome : `object`
            The outcome.
        """
        outcome = await self._dispatch(_ABORT, params, encode)
        if outcome.error is None:
            for direction, lease in held.items():
                if self._leases.get(direction) is lease:
                    self._let_go(direction)
        return outcome

    async def _stop_arrow(
        self,
        direction: str,
        params: dict[str, Any],
        encode: Callable[[Any], Any] | None,
        lease: asyncio.TimerHandle | None,
    ) -> Any:
        """Send the phone's own stop. A failed one leaves the lease running.

        Returns
        -------
        outcome : `object`
            The outcome.
        """
        outcome = await self._dispatch(_MOVE, params, encode)
        if outcome.error is None and outcome.result is not False:
            if lease is not None and self._leases.get(direction) is lease:
                self._let_go(direction)
        elif self._closed:
            await self._dispatch(_ABORT, {}, None)
        return outcome

    def _hold(self, direction: str) -> None:
        """Start or renew an arrow's lease."""
        self._let_go(direction)
        self._leases[direction] = asyncio.get_running_loop().call_later(
            LEASE_SECONDS, self._expire, direction
        )

    def _let_go(self, direction: str) -> None:
        """End an arrow's lease without a stop."""
        timer = self._leases.pop(direction, None)
        if timer is not None:
            timer.cancel()

    def _expire(self, direction: str) -> None:
        """Stop an arrow whose phone went quiet or left."""
        self._let_go(direction)
        self._stops[direction] = self._stops.get(direction, 0) + 1
        logger.info("Stopping the %s move of a phone that no longer holds it", direction)
        _spawn(self._release(direction))

    async def _release(self, direction: str) -> None:
        """Send the stop for an arrow, and an abort if that fails."""
        outcome = await self._dispatch(_MOVE, {"direction": direction, "start": False}, None)
        if outcome.error is not None or outcome.result is False:
            await self._dispatch(_ABORT, {}, None)
