"""Purpose: Keep one phone's motion calls safe.

Description: A phone is on a wireless network, so its calls can be late, and
it can vanish while an arrow is held. `PhoneMotion`, one per connection,
makes these rules hold:

* Calls that move the mount or the focuser, or run the night's plan, go one
  at a time, in the order received.
* A stop or an abort never waits for them. An older call that has not started
  is dropped. A call that is running when the stop arrives, and could move the
  mount afterwards, is followed by another stop.
* Stopping the night (``sequencer:stop``) drops every call that waits, but
  does not let go of held arrows. If a start of the night was running, the
  same stop is sent again once the start returns.
* A held arrow is a lease that each repeat renews. When it runs out, or the
  connection ends, the stop is sent from here, and an abort if that fails.
* A stop from anywhere else (the desktop, a script, another phone) counts like
  the phone's own. An arrow that was held then moves nothing until the phone
  lets go of it and presses it again.

The desktop's own calls do not pass through this module. `note_request` only
tells it of a stop among them.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Coroutine
from contextvars import ContextVar
from typing import Any
from weakref import WeakSet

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
_BEGIN = "sequencer:begin"
_NIGHT_STOP = "sequencer:stop"

#: The calls that can still move the mount after an abort that arrived while
#: they ran, so the abort is sent again when they return.
_ABORT_AGAIN = frozenset({
    _MOVE,
    _ALIGN_START,
    _BEGIN,
    "telescope:park",
    # A raw device property can move the mount.
    "telescope:set_indi_property",
    "telescope:slew_coordinates",
    "telescope:slew_target",
})

#: The calls whose order matters for the mount.
MOTION_METHODS = _ABORT_AGAIN | frozenset({
    _ABORT,
    _ALIGN_STOP,
    _NIGHT_STOP,
    "sequencer:pause",
    "sequencer:skip",
    "sequencer:take_darks",
    "sequencer:finish",
    "telescope:focus_move",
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

#: The library call with which a script stops the mount.
_LIBRARY_STOP = "observatory.mount.stop"

#: Every phone connected now.
_phones: WeakSet[PhoneMotion] = WeakSet()

#: The phone whose motion call is being dispatched, if it is a phone's.
_sender: ContextVar[PhoneMotion | None] = ContextVar("sender", default=None)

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


def note_request(method: str, params: dict[str, Any]) -> None:
    """Tell the phones of a stop that somebody else asked for.

    Every RPC request passes here before it runs.

    Parameters
    ----------
    method : `str`
        The RPC method about to run.
    params : `dict`
        Its parameters.
    """
    is_library_stop = method == "library:call" and params.get("path") == _LIBRARY_STOP
    if method == _ABORT or is_library_stop:
        for phone in list(_phones):
            if phone is not _sender.get():
                phone.stopped_by_another()


class PhoneMotion:
    """Order one phone connection's motion calls and watch its arrows."""

    def __init__(self, dispatch: Dispatch) -> None:
        """Start with nothing held.

        Parameters
        ----------
        dispatch : callable
            Runs one backend call.
        """
        self._send = dispatch
        # Waiters take an asyncio lock in the order they asked for it.
        self._order = asyncio.Lock()
        self._aborts = 0
        self._stops: dict[str, int] = {}
        # The parameters of each stop of the night, oldest first.
        self._night_stops: list[dict[str, Any]] = []
        self._leases: dict[str, asyncio.TimerHandle] = {}
        # The arrows whose start waits or runs, with the stop count then.
        self._starting: dict[str, tuple[int, int, int]] = {}
        # The arrows held when somebody else stopped the mount, until the
        # phone lets go of them.
        self._ended: set[str] = set()
        self._closed = False
        _phones.add(self)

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
            # The phone lets go of its arrows itself, without a release.
            self._ended.clear()
            held = dict(self._leases)
            return await asyncio.shield(_spawn(self._abort(params, encode, held)))
        if method == _ALIGN_STOP:
            self._stops["align"] = self._stops.get("align", 0) + 1
            return await asyncio.shield(_spawn(self._dispatch(method, params, encode)))
        if method == _NIGHT_STOP:
            self._night_stops.append(params)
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
            self._ended.discard(direction)
            lease = self._leases.get(direction)
            return await asyncio.shield(_spawn(self._stop_arrow(direction, params, encode, lease)))
        if direction in self._ended:
            return SUPERSEDED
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

    def stopped_by_another(self) -> None:
        """End the held arrows and drop what waits.

        The leases go on, so each arrow still gets its own stop, also when
        the other stop fails.
        """
        self._aborts += 1
        self._ended.update(self._leases)

    async def _dispatch(
        self, method: str, params: dict[str, Any], encode: Callable[[Any], Any] | None
    ) -> Any:
        """Run a backend call as this phone's own.

        Returns
        -------
        outcome : `object`
            The outcome.
        """
        token = _sender.set(self)
        try:
            return await self._send(method, params, encode)
        finally:
            _sender.reset(token)

    def _mark(self, subject: str) -> tuple[int, int, int]:
        """Count the stops that apply to a subject so far.

        Returns
        -------
        mark : `tuple` [`int`, `int`, `int`]
            The aborts, the subject's own stops, and the stops of the night.
        """
        return self._aborts, self._stops.get(subject, 0), len(self._night_stops)

    async def _in_order(
        self,
        method: str,
        params: dict[str, Any],
        encode: Callable[[Any], Any] | None,
        subject: str,
        mark: tuple[int, int, int],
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
                aborts, stops, night_stops = self._mark(subject)
                if aborts != mark[0] and method in _ABORT_AGAIN:
                    await self._dispatch(_ABORT, {}, None)
                elif stops != mark[1] and method == _MOVE:
                    await self._release(subject)
                elif stops != mark[1] and method == _ALIGN_START:
                    await self._dispatch(_ALIGN_STOP, {}, None)
                # After any abort, so that a park that was asked for still
                # happens. If one of the stops asked to park, send that one.
                if night_stops != mark[2] and method == _BEGIN:
                    since = self._night_stops[mark[2] :]
                    again = next((asked for asked in since if asked.get("park")), since[-1])
                    await self._dispatch(_NIGHT_STOP, again, None)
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
