"""Purpose: Note which stars a pipeline run saves.

Description: Every star is saved through one call of the storage layer. While
a run works, that call notes the ids here, so the run can say which stars it
measured without each pipeline keeping a list of its own. The note is a
context variable, so other work in the same program is not affected.
"""

import contextlib
import contextvars
from collections.abc import Generator, Iterable

__all__ = ["note_saved_stars", "noting_saved_stars"]

_noted: contextvars.ContextVar[dict[str, None] | None] = contextvars.ContextVar("saved_stars", default=None)
"""The ids noted so far, in the order they were saved, each once."""


@contextlib.contextmanager
def noting_saved_stars() -> Generator[dict[str, None]]:
    """Note the stars that the work inside saves.

    Yields
    ------
    star_ids : `dict` [`str`, `None`]
        The ids as keys, in the order they are saved. It fills up while the
        work goes on.
    """
    noted: dict[str, None] = {}
    token = _noted.set(noted)
    try:
        yield noted
    finally:
        _noted.reset(token)


def note_saved_stars(star_ids: Iterable[str]) -> None:
    """Note stars that were just saved.

    Parameters
    ----------
    star_ids : `~collections.abc.Iterable` [`str`]
        Their ids. Nothing is noted outside a run.
    """
    noted = _noted.get()
    if noted is not None:
        noted.update(dict.fromkeys(star_ids))
