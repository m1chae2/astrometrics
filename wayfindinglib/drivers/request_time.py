"""Purpose: Remember when a command to the mount was asked for.

Description: A stop must end every command that was asked for before it, and
none that was asked for after it. Commands take different ways to the mount: a
stop overtakes the others. So the order in which they arrive says nothing, and
each one carries the time at which it entered the library. The time comes from
the computer's clock that only counts forward, which all processes share.
"""

import time
from collections.abc import Callable
from contextvars import ContextVar
from functools import wraps

__all__ = ["asked_at", "keeps_request_time"]

_ASKED_AT: ContextVar[int | None] = ContextVar("asked_at", default=None)


def asked_at() -> int:
    """Return when the command that is being carried out was asked for.

    Returns
    -------
    asked_at : `int`
        In nanoseconds, on the clock that only counts forward. The time now
        outside of a command.
    """
    entered = _ASKED_AT.get()
    return time.monotonic_ns() if entered is None else entered


def keeps_request_time[**P, R](function: Callable[P, R]) -> Callable[P, R]:
    """Mark a function as the place where a command enters the library.

    Everything the function calls sees the time of its start in `asked_at`,
    also in a thread that ``asyncio`` starts for it. A marked function that
    another one calls keeps the time of the outer one.

    Parameters
    ----------
    function : `~collections.abc.Callable`
        The function.

    Returns
    -------
    marked : `~collections.abc.Callable`
        The function with the mark.
    """

    @wraps(function)
    def marked(*args: P.args, **kwargs: P.kwargs) -> R:
        """Note the time, then call the function.

        Returns
        -------
        result : `Any`
            What the function returned.
        """
        token = _ASKED_AT.set(asked_at())
        try:
            return function(*args, **kwargs)
        finally:
            _ASKED_AT.reset(token)

    return marked
