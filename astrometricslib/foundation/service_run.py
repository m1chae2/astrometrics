"""Purpose: Remember, for one run, which outside services have already failed.

Description: An online service that failed once is not asked again for the
rest of the run: the run goes on with what is stored, and a later run may try
once more. A run is a job, or one call that asks for many things. The
outside-service gateway reads and fills the list; `service_run` opens it. A
call made outside any run asks for itself, so each request a person makes is
one try.
"""

import contextlib
from collections.abc import Generator
from contextvars import ContextVar

__all__ = ["service_run", "silent_services"]

_silent: ContextVar[set[str] | None] = ContextVar("silent_services", default=None)


@contextlib.contextmanager
def service_run() -> Generator[None]:
    """Keep the services that fail silent until the end of the block.

    A block inside another one shares the outer list. Threads started with a
    copy of the context share it too. It also works as a decorator of a
    function that asks for many things.

    Yields
    ------
    None
    """
    if _silent.get() is not None:
        yield
        return
    token = _silent.set(set())
    try:
        yield
    finally:
        _silent.reset(token)


def silent_services() -> set[str] | None:
    """Give the services that are silent in the current run.

    Returns
    -------
    names : `set` [`str`] or `None`
        The names, which a caller may add to; `None` outside a run.
    """
    return _silent.get()
