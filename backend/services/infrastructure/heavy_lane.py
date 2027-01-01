"""Purpose: The shared places for heavy work, so it does not crowd light calls.

Description: Some work spends seconds of pure Python on a large library:
the heavy RPC methods and the start-up warm-ups. Python lets one thread run
Python code at a time (the global interpreter lock), so every extra busy
thread slows the event loop and the light calls. All heavy work therefore
shares `HEAVY_LANE_SLOTS` places. The RPC router uses `run_heavy`. The
warm-ups after the first one use `run_background` instead: a separate lane
of `BACKGROUND_LANE_SLOTS` place.
Before this, a warm-up step of 12 to 18 s held one of the two heavy places,
and after the quiet-wait limit it started even while the app was loading, so
the Planetarium, Target and Astronomy Manager requests queued behind it past
the UI's 30 s limit (backend log 2026-12-17). Now a warm-up never holds a
place an interactive request needs.

The start-up warm-ups that follow the first one also wait for a quiet lane
(`wait_for_quiet_heavy_lane`): the app asks for its first screens in bursts,
and a warm-up that started in a gap between two bursts would hold a place
while the next burst queued behind it. The router marks every user RPC
call, light or heavy, with `user_call` (except the app's timer polls, see
`backend.routers.rpc_router.POLLED_METHODS`), so the warm-ups themselves do
not count. Light calls are the reliable sign that the app is loading: on a
slow laptop (power-saver, about 1.3 GHz, measured 2026-12-11) the app's load
took 21 s, its first requests were all light, and its heavy calls came more
than 2 s apart.

The sky map's reads run one at a time (`run_sky`): the map asks again on every
pan, and left alone those calls hold both places while a list on another
screen waits behind them. A read the app has stopped waiting for is not
started (`unless_given_up`).
"""

import asyncio
import contextlib
import functools
import threading
import time
from collections.abc import AsyncGenerator, Callable
from contextvars import ContextVar
from typing import Any

import anyio

from astrometricslib.exceptions import ConflictError

#: How many heavy calls may run at once. Two keeps the processor busy while
#: leaving the lock mostly free for light calls.
HEAVY_LANE_SLOTS = 2

#: How many background steps (warm-ups) may run at once.
#: One: they only prepare caches, so they may take their time, and a single
#: thread adds the least delay to the user's calls (global interpreter lock).
BACKGROUND_LANE_SLOTS = 1

#: Seconds the lane must be free of user calls (light or heavy) before a
#: later warm-up step starts. The app's first screens send their requests in
#: bursts with gaps of about 0.3 to 2 s (measured 2026-12-11: about 6.4 s of
#: requests on a fast machine). Counting light calls too, the gaps during the
#: load stay under 2 s even on the slow laptop, so 2 s is kept: a warm-up
#: step starts only after the app's load has really ended.
QUIET_PERIOD_SECONDS = 2.0

#: The most seconds a warm-up step waits for a quiet lane. The warm-up must
#: still run when no app is connected (an AI tool used alone) or the app
#: stays busy. 30 s is longer than the 21 s the app needed to load on the
#: slow laptop (6.4 s on a fast one), and the same limit the review
#: re-reader uses for a target that keeps changing (`LONGEST_WAIT_SECONDS`).
QUIET_WAIT_LIMIT_SECONDS = 30.0

call_given_up: ContextVar[threading.Event | None] = ContextVar("call_given_up", default=None)
"""The request socket sets this for each call it runs. The event is set once
the app says it no longer waits for the answer."""

_user_calls_running = 0
"""How many user calls (light or heavy) are running or waiting now."""

_last_user_call_time = float("-inf")
"""Monotonic time of the last user call start or end, or `note_lane_ready`."""

_heavy_lane_limiters: dict[Any, anyio.CapacityLimiter] = {}
"""One limiter per running event loop, made on first use."""

_background_lane_limiters: dict[Any, anyio.CapacityLimiter] = {}
"""One background-lane limiter per running event loop, made on first use."""

_sky_limiters: dict[Any, anyio.CapacityLimiter] = {}
"""One limiter of the sky map's single place per running event loop."""


def heavy_lane_limiter() -> anyio.CapacityLimiter:
    """Give the limiter that holds the heavy lane's places for this loop.

    Returns
    -------
    limiter : `anyio.CapacityLimiter`
        Holds `HEAVY_LANE_SLOTS` places. A call waits for a place without
        using a worker thread.
    """
    loop = asyncio.get_running_loop()
    if loop not in _heavy_lane_limiters:
        _heavy_lane_limiters.clear()
        _heavy_lane_limiters[loop] = anyio.CapacityLimiter(HEAVY_LANE_SLOTS)
    return _heavy_lane_limiters[loop]


async def run_heavy(function: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Run blocking heavy work in a worker thread, in the heavy lane.

    Parameters
    ----------
    function : callable
        The blocking function.
    *args, **kwargs
        Passed to `function`.

    Returns
    -------
    result : `~typing.Any`
        What `function` returns.
    """
    return await anyio.to_thread.run_sync(
        functools.partial(function, *args, **kwargs), limiter=heavy_lane_limiter()
    )


def sky_limiter() -> anyio.CapacityLimiter:
    """Give the limiter that lets one sky map read run at a time.

    Returns
    -------
    limiter : `anyio.CapacityLimiter`
        Holds one place.
    """
    loop = asyncio.get_running_loop()
    if loop not in _sky_limiters:
        _sky_limiters.clear()
        _sky_limiters[loop] = anyio.CapacityLimiter(1)
    return _sky_limiters[loop]


async def run_sky(function: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Run a sky map read in the heavy lane, one at a time.

    It waits for the sky map's place before it asks for a heavy place, so the
    other heavy place stays free for other work.

    Parameters
    ----------
    function : callable
        The blocking function.
    *args, **kwargs
        Passed to `function`.

    Returns
    -------
    result : `~typing.Any`
        What `function` returns.
    """
    async with sky_limiter():
        return await run_heavy(function, *args, **kwargs)


def unless_given_up(function: Callable[..., Any]) -> Callable[..., Any]:
    """Skip a read the app has stopped waiting for, if it has not started.

    The check runs in the worker thread, when the work has its place. Work
    that has started is never interrupted. Use it for reads only.

    Parameters
    ----------
    function : callable
        The blocking read.

    Returns
    -------
    checked : callable
        `function` with the check before it. It raises `ConflictError`, a
        quiet status, when `call_given_up` is set.
    """

    @functools.wraps(function)
    def checked(*args: Any, **kwargs: Any) -> Any:
        given_up = call_given_up.get()
        if given_up is not None and given_up.is_set():
            raise ConflictError(
                "The app stopped waiting before this was started.", report="status", log_level="DEBUG"
            )
        return function(*args, **kwargs)

    return checked


def background_lane_limiter() -> anyio.CapacityLimiter:
    """Give the limiter that holds the background lane's places for this loop.

    Returns
    -------
    limiter : `anyio.CapacityLimiter`
        Holds `BACKGROUND_LANE_SLOTS` places, apart from the heavy lane's.
    """
    loop = asyncio.get_running_loop()
    if loop not in _background_lane_limiters:
        _background_lane_limiters.clear()
        _background_lane_limiters[loop] = anyio.CapacityLimiter(BACKGROUND_LANE_SLOTS)
    return _background_lane_limiters[loop]


async def run_background(function: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Run blocking background work in a worker thread, in the background lane.

    The work never holds a place of the heavy lane, so a user's heavy
    request never waits behind it for a place.

    Parameters
    ----------
    function : callable
        The blocking function.
    *args, **kwargs
        Passed to `function`.

    Returns
    -------
    result : `~typing.Any`
        What `function` returns.
    """
    return await anyio.to_thread.run_sync(
        functools.partial(function, *args, **kwargs), limiter=background_lane_limiter()
    )


def note_lane_ready() -> None:
    """Start counting the quiet period from now.

    The start-up warm-up calls this when the backend is ready (the splash
    leaves). The app's first request comes 0.3 to 1 s later (measured
    2026-12-11: 0.16 s after the next warm-up step began). Without this mark
    the lane would count as quiet before the app has sent anything, and the
    next warm-up step would start at once and collide with the app's load.
    With it, a warm-up step needs `QUIET_PERIOD_SECONDS` with no user call
    after ready, so the app's load keeps pushing it back, and with no
    app connected it starts that long after ready.
    """
    global _last_user_call_time
    _last_user_call_time = time.monotonic()


@contextlib.asynccontextmanager
async def user_call() -> AsyncGenerator[None]:
    """Mark an RPC call made for the user, so warm-ups stay clear.

    Use it around every RPC call, in either lane, except the app's timer
    polls. A running call keeps the lane busy, so a long light call (a
    remote scan of about 6 s with the telescope computer offline) holds the
    warm-up back while it runs. Warm-up steps do not use it, so they never
    count as the user's calls. Call it on the event loop thread.

    Yields
    ------
    None
        Control, while the call runs.
    """
    global _user_calls_running, _last_user_call_time
    _user_calls_running += 1
    _last_user_call_time = time.monotonic()
    try:
        yield
    finally:
        _user_calls_running -= 1
        _last_user_call_time = time.monotonic()


def heavy_lane_is_quiet(quiet_seconds: float = QUIET_PERIOD_SECONDS) -> bool:
    """Say whether no user call is running or has run lately.

    Parameters
    ----------
    quiet_seconds : `float`, optional
        How long ago the last user call started or ended, at the least.

    Returns
    -------
    is_quiet : `bool`
        `True` when no user call is running or waiting, and the last
        one started or ended at least `quiet_seconds` ago.
    """
    return _user_calls_running == 0 and time.monotonic() - _last_user_call_time >= quiet_seconds


async def wait_for_quiet_heavy_lane(
    quiet_seconds: float = QUIET_PERIOD_SECONDS,
    limit_seconds: float = QUIET_WAIT_LIMIT_SECONDS,
    poll_seconds: float = 0.25,
) -> bool:
    """Wait until the heavy lane has had no user call for a while.

    Parameters
    ----------
    quiet_seconds : `float`, optional
        The quiet spell needed, in seconds.
    limit_seconds : `float`, optional
        The most seconds to wait. The caller then goes on anyway.
    poll_seconds : `float`, optional
        Seconds between looks at the lane.

    Returns
    -------
    was_quiet : `bool`
        `True` if the lane became quiet, `False` if the limit ended the wait.
    """
    deadline = time.monotonic() + limit_seconds
    while not heavy_lane_is_quiet(quiet_seconds):
        if time.monotonic() >= deadline:
            return False
        await asyncio.sleep(poll_seconds)
    return True
