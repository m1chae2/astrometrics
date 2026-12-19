"""Purpose: Turn Siril's command and progress lines into the job's status line.

Description: Siril works for minutes per command and prints only
``progress: N%`` lines. Without more, the job card shows one old message and
the log shows one old line, so a working stack looks stuck. A
`SirilProgressReporter` follows the commands the driver sends (which step
Siril is on) and the progress lines it prints (how far along the step is),
and reports both to the running job as one phrase, such as
``Stacking exposure group 3 of 9 (0.05 s, relaxed retry): registering · 45%``.
The job's status line and a log line change at most once per
`MIN_REPORT_INTERVAL_SECONDS`, so the job store is not written on every
line. A step change is always shown at once.

The reporter of the run in progress is held in a context variable, so the
session code that sends commands and reads output can feed it without being
handed it (`observe_siril_command`, `observe_siril_line` and
`observe_siril_step` do nothing when no run is active). The name of the work
comes from `astrometricslib.foundation.work_progress`.
"""

import logging
import re
import threading
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from contextvars import ContextVar

from astrometricslib.foundation.work_progress import current_work_label, report_work_progress

logger = logging.getLogger(__name__)

__all__ = [
    "MIN_REPORT_INTERVAL_SECONDS",
    "SirilProgressReporter",
    "active_progress_reporter",
    "observe_siril_command",
    "observe_siril_line",
    "observe_siril_step",
]

#: The status line and the log line change at most this often. Siril prints
#: a progress line several times a second; one write a second is plenty for
#: a person watching and keeps the job store quiet.
MIN_REPORT_INTERVAL_SECONDS = 1.0

#: A progress line such as ``progress: Registering, 45.20%`` or
#: ``progress: 0.00%``.
_PROGRESS_PATTERN = re.compile(r"progress:.*?([0-9]+(?:\.[0-9]+)?)\s*%")

#: The step Siril is on, from the first word of the command sent to it. A
#: command that is not here (``cd``, ``setext``...) leaves the step alone.
_STEP_BY_COMMAND = {
    "convert": "calibrating",
    "calibrate": "calibrating",
    "preprocess": "calibrating",
    "register": "registering",
    "seqapplyreg": "registering",
    "stack": "stacking",
}

#: The order of the steps, used to put the percent of a step on one 0 to 1
#: scale for the whole run.
_STEP_ORDER = ("calibrating", "aligning", "registering", "stacking")

#: What each attempt of a spectral stack is called to the user.
_ATTEMPT_PHRASES = {
    "standard": "standard detection",
    "relaxed": "relaxed retry",
    "phase_correlation": "phase correlation retry",
}


class SirilProgressReporter:
    """Report the step and percent of one Siril run to the running job.

    Parameters
    ----------
    run_name : `str`
        What to call the work when no label was set, such as the target.
    attempt : `str` or `None`, optional
        The attempt of a spectral stack (``"standard"``, ``"relaxed"`` or
        ``"phase_correlation"``). `None` for an ordinary stack.
    clock : `Callable`, optional
        Gives the time in seconds. Tests pass a fake clock.
    report : `Callable`, optional
        Receives ``(fraction, detail)``. Defaults to
        `report_work_progress`.
    """

    def __init__(
        self,
        run_name: str,
        attempt: str | None = None,
        clock: Callable[[], float] = time.monotonic,
        report: Callable[[float | None, str], None] = report_work_progress,
    ) -> None:
        """Start with no step known."""
        self.run_name = run_name
        self.attempt = attempt
        self.clock = clock
        self.report = report
        self.step: str | None = None
        self.percent: float | None = None
        self._last_report_time: float | None = None
        self._last_shown: tuple[str | None, int | None] | None = None
        self._lock = threading.Lock()

    def observe_command(self, command: str) -> None:
        """Note that a command is sent, and show its step if it is a new one.

        Parameters
        ----------
        command : `str`
            The command line sent to Siril.
        """
        words = command.split(None, 1)
        step = _STEP_BY_COMMAND.get(words[0].lower()) if words else None
        if step is not None:
            self.observe_step(step)

    def observe_step(self, step: str) -> None:
        """Set the step Siril, or the driver, is on, and show it at once.

        Parameters
        ----------
        step : `str`
            A step name, such as ``"registering"`` or ``"aligning"``.
        """
        with self._lock:
            self.step = step
            self.percent = None
            self._show(force=True)

    def observe_line(self, line: str) -> None:
        """Read one line of Siril's output for a progress percent.

        Parameters
        ----------
        line : `str`
            A line printed by Siril.
        """
        match = _PROGRESS_PATTERN.search(line)
        if match is None:
            return
        with self._lock:
            self.percent = min(100.0, float(match.group(1)))
            self._show(force=False)

    def _phrase(self) -> str:
        """Build the status phrase for the current step and percent.

        Returns
        -------
        phrase : `str`
            Such as ``Stacking exposure group 3 of 9 (0.05 s, relaxed
            retry): registering · 45%``.
        """
        label = current_work_label()
        base = label.text if label is not None else f"Stacking {self.run_name}"
        attempt = _ATTEMPT_PHRASES.get(self.attempt or "", self.attempt)
        if attempt:
            base = f"{base[:-1]}, {attempt})" if base.endswith(")") else f"{base} ({attempt})"
        if self.step is None:
            return base
        detail = self.step if self.percent is None else f"{self.step} · {int(self.percent)}%"
        return f"{base}: {detail}"

    def _fraction(self) -> float | None:
        """Give how far through the run Siril is, on one 0 to 1 scale.

        Returns
        -------
        fraction : `float` or `None`
            The place inside the work's part of the stage, or `None` when
            the step is unknown.
        """
        if self.step not in _STEP_ORDER:
            return None
        steps_done = _STEP_ORDER.index(self.step)
        inside_step = (self.percent or 0.0) / 100.0
        fraction = (steps_done + inside_step) / len(_STEP_ORDER)
        label = current_work_label()
        if label is None:
            return fraction
        return label.start + label.span * fraction

    def _show(self, force: bool) -> None:
        """Send the status phrase to the job and the log, when due.

        Parameters
        ----------
        force : `bool`
            Show now, even inside the interval (a new step).
        """
        now = self.clock()
        shown = (self.step, None if self.percent is None else int(self.percent))
        if shown == self._last_shown:
            return
        due = self._last_report_time is None or now - self._last_report_time >= MIN_REPORT_INTERVAL_SECONDS
        if not (force or due):
            return
        self._last_report_time = now
        self._last_shown = shown
        phrase = self._phrase()
        logger.info("%s", phrase)
        self.report(self._fraction(), phrase)


_active: ContextVar[SirilProgressReporter | None] = ContextVar("siril_progress_reporter", default=None)


@contextmanager
def active_progress_reporter(reporter: SirilProgressReporter) -> Generator[SirilProgressReporter]:
    """Make a reporter the one the session code feeds, while the block runs.

    Parameters
    ----------
    reporter : `SirilProgressReporter`
        The run's reporter.

    Yields
    ------
    reporter : `SirilProgressReporter`
        The same reporter.
    """
    token = _active.set(reporter)
    try:
        yield reporter
    finally:
        _active.reset(token)


def observe_siril_command(command: str) -> None:
    """Tell the active reporter a command is sent (no-op without one).

    Parameters
    ----------
    command : `str`
        The command line.
    """
    reporter = _active.get()
    if reporter is not None:
        reporter.observe_command(command)


def observe_siril_line(line: str) -> None:
    """Give the active reporter a line of Siril output (no-op without one).

    Parameters
    ----------
    line : `str`
        The line.
    """
    reporter = _active.get()
    if reporter is not None:
        reporter.observe_line(line)


def observe_siril_step(step: str) -> None:
    """Tell the active reporter the run is on a step (no-op without one).

    Parameters
    ----------
    step : `str`
        The step name.
    """
    reporter = _active.get()
    if reporter is not None:
        reporter.observe_step(step)
