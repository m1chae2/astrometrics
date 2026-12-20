"""Purpose: Let slow work in a driver tell the running job what it is doing.

Description: A stack hands its frames to Siril, which can take many minutes
per exposure group. The driver that runs Siril must not know about the
stacking pipeline's stages, and the pipeline must not parse Siril's output.
This module is the small meeting point. The code that owns the job's status
line (the stage tracker) installs a sink with `install_work_sink`. The code
that knows what the work is (the caller of one exposure group) names it with
`work_label`. The driver calls `report_work_progress` as Siril advances. With
no sink installed, reporting does nothing.
"""

from collections.abc import Callable, Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

__all__ = [
    "WorkLabel",
    "current_work_label",
    "install_work_sink",
    "report_work_progress",
    "work_label",
]

#: Receives ``(fraction, detail)``: how far along the work is (0 to 1, or
#: `None` when unknown) and a short phrase such as ``registering · 45%``.
WorkSink = Callable[[float | None, str], None]


@dataclass(frozen=True)
class WorkLabel:
    """Names one piece of work, such as one exposure group of a stack.

    Parameters
    ----------
    text : `str`
        What the work is, such as ``Stacking exposure group 3 of 9 (0.05 s)``.
    start : `float`, optional
        Where this piece starts inside the whole stage, 0 to 1.
    span : `float`, optional
        How much of the stage this piece covers, 0 to 1.
    """

    text: str
    start: float = 0.0
    span: float = 1.0


_label: ContextVar[WorkLabel | None] = ContextVar("work_label", default=None)
_sink: ContextVar[WorkSink | None] = ContextVar("work_sink", default=None)


@contextmanager
def work_label(label: WorkLabel) -> Generator[None]:
    """Name the work done inside the block.

    Parameters
    ----------
    label : `WorkLabel`
        The name and the part of the stage the work covers.

    Yields
    ------
    None
    """
    token = _label.set(label)
    try:
        yield
    finally:
        _label.reset(token)


def current_work_label() -> WorkLabel | None:
    """Give the label of the work now running, if one was set.

    Returns
    -------
    label : `WorkLabel` or `None`
        The label, or `None`.
    """
    return _label.get()


@contextmanager
def install_work_sink(sink: WorkSink) -> Generator[None]:
    """Send the work's progress reports to a function while the block runs.

    Parameters
    ----------
    sink : `Callable`
        Called with ``(fraction, detail)``.

    Yields
    ------
    None
    """
    token = _sink.set(sink)
    try:
        yield
    finally:
        _sink.reset(token)


def report_work_progress(fraction: float | None, detail: str) -> None:
    """Report progress to the installed sink. Does nothing without one.

    Parameters
    ----------
    fraction : `float` or `None`
        How far along the work is, 0 to 1, or `None` when unknown.
    detail : `str`
        A short phrase for the job's status line.
    """
    sink = _sink.get()
    if sink is not None:
        sink(fraction, detail)
