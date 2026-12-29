"""Purpose: Let a pipeline run work on a copy, so the library stays unchanged.

Description: A run with ``save=False`` does the same work as any other, but on
a temporary copy of the library's databases and stacks. This module holds the
two things the code below the pipelines must know about such a run:

* Which settings are in force. `bind_unsaved_run` makes `get_configuration`
  give settings whose library and stacks folders are the copy, so code that
  looks a folder up writes to the copy.
* That the library itself must not be written. `claim_library`, which every
  library write goes through, refuses while a run is bound. It is the
  backstop for a write that still names a real library file.

Both are context variables, so other work in the same program is not
affected. A thread that the run starts must run in a copy of its context
(`contextvars.copy_context`).
"""

from __future__ import annotations

import contextlib
import contextvars
import os
from collections.abc import Generator
from typing import TYPE_CHECKING

from astrometricslib.foundation.paths import scratch_directory

if TYPE_CHECKING:
    from astrometricslib.foundation.config import AppConfiguration

__all__ = [
    "bind_unsaved_run",
    "in_unsaved_run",
    "is_scratch_path",
    "unsaved_run_configuration",
    "unsaved_run_folder_of",
    "unsaved_runs_directory",
]

_configuration: contextvars.ContextVar[AppConfiguration | None] = contextvars.ContextVar(
    "unsaved_run_configuration", default=None
)
"""The settings of the unsaved run the calling work belongs to."""


@contextlib.contextmanager
def bind_unsaved_run(configuration: AppConfiguration) -> Generator[None]:
    """Run the work inside as a run that saves nothing in the library.

    Parameters
    ----------
    configuration : `AppConfiguration`
        The settings, whose library folder is the temporary copy.

    Yields
    ------
    nothing : `None`
        While the run works.
    """
    token = _configuration.set(configuration)
    try:
        yield
    finally:
        _configuration.reset(token)


def unsaved_run_configuration() -> AppConfiguration | None:
    """Give the settings of the unsaved run the calling work belongs to.

    Returns
    -------
    configuration : `AppConfiguration` or `None`
        The settings, or `None` when the work may save.
    """
    return _configuration.get()


def in_unsaved_run() -> bool:
    """Say whether the calling work must leave the library unchanged.

    Returns
    -------
    unsaved : `bool`
        `True` inside a run made with ``save=False``.
    """
    return _configuration.get() is not None


def unsaved_runs_directory() -> str:
    """Give the folder that holds one folder for each unsaved run.

    Returns
    -------
    path : `str`
        ``<scratch folder>/unsaved_runs``. It is not created here.
    """
    return os.path.join(scratch_directory(), "unsaved_runs")


def unsaved_run_folder_of(path: str) -> str | None:
    """Give the folder of the unsaved run that made a file.

    Parameters
    ----------
    path : `str`
        The file, which need not exist any more.

    Returns
    -------
    folder : `str` or `None`
        The run's folder, or `None` for a file made any other way.
    """
    root = os.path.realpath(unsaved_runs_directory())
    real = os.path.realpath(path)
    if not real.startswith(root + os.sep):
        return None
    return os.path.join(root, os.path.relpath(real, root).split(os.sep)[0])


def is_scratch_path(path: str | os.PathLike[str], *, follow_link: bool = True) -> bool:
    """Say whether a change of a path stays inside the cache folder.

    Parameters
    ----------
    path : `str` or `os.PathLike`
        The file or folder to change.
    follow_link : `bool`, optional
        `True` when the change goes through a symbolic link to the file it
        names, as a write does. `False` when it changes the name itself, as a
        delete or a rename does.

    Returns
    -------
    is_scratch : `bool`
        `True` if what would change is inside the cache folder.
    """
    text = os.path.abspath(os.fspath(path))
    if follow_link and os.path.isfile(text) and os.stat(text).st_nlink > 1:
        # A hard link, as Windows makes. Its other name can be the library's.
        return False
    real = (
        os.path.realpath(text)
        if follow_link
        else os.path.join(os.path.realpath(os.path.dirname(text)), os.path.basename(text))
    )
    return real.startswith(os.path.realpath(scratch_directory()) + os.sep)
