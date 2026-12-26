"""Purpose: Remember the capture runs the app started, so they can stop.

Description: `observatory.imaging.capture` takes a run of exposures.
`CaptureRuns` is the list of runs going right now. A run adds itself when
it starts and removes itself when it ends. A stop request sets a flag on
every listed run. The run looks at its flag between frames and during the
wait for each exposure, so a stop does not wait for a long exposure to
finish.

A run of the night's schedule (`observing_run`) is listed too, for as long as
it goes on, together with the thread it works on. Anything that stops the
camera from another thread, such as a park or a slew by hand, then ends the
whole run. What the run does itself, such as its own slew, does not end it.

Only runs started by this app are listed. A run started by another
program, such as Ekos, is not listed here and is never stopped from here.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

__all__ = ["CaptureRuns"]


@dataclass
class _ListedRun:
    """One run that is going.

    Attributes
    ----------
    stop_flag : `threading.Event`
        Set to ask it to stop.
    worker : `int` or `None`
        For a run of a schedule, the thread it works on.
    depth : `int`
        How many times `CaptureRuns.begin` gave out its flag.
    by_ekos : `bool`
        Whether Ekos takes its pictures, so the run ends them itself.
    """

    stop_flag: threading.Event
    worker: int | None = None
    depth: int = 1
    by_ekos: bool = False


class CaptureRuns:
    """The capture runs this app has going, each with a stop flag."""

    def __init__(self) -> None:
        """Start with no runs going."""
        self._lock = threading.Lock()
        self._runs: list[_ListedRun] = []

    def begin(self, *, whole_schedule: bool = False, by_ekos: bool = False) -> threading.Event:
        """List a new run.

        A capture that a run of a schedule makes joins that run and shares its
        flag, so a stop that comes just before the capture still ends it.

        Parameters
        ----------
        whole_schedule : `bool`, optional
            Whether this is a run of a schedule, which works on this thread.
        by_ekos : `bool`, optional
            Whether Ekos takes its pictures.

        Returns
        -------
        stop_flag : `threading.Event`
            The run's flag. It is set when a stop is requested.
        """
        worker = threading.get_ident()
        with self._lock:
            for run in self._runs:
                if run.worker == worker:
                    run.depth += 1
                    return run.stop_flag
            run = _ListedRun(threading.Event(), worker if whole_schedule else None, by_ekos=by_ekos)
            self._runs.append(run)
        return run.stop_flag

    def end(self, stop_flag: threading.Event) -> None:
        """Remove a run that has ended.

        Parameters
        ----------
        stop_flag : `threading.Event`
            The flag `begin` returned for the run.
        """
        with self._lock:
            for run in self._runs:
                if run.stop_flag is stop_flag:
                    run.depth -= 1
            self._runs = [run for run in self._runs if run.depth > 0]

    def is_running(self) -> bool:
        """Say whether any run is going.

        Returns
        -------
        running : `bool`
            `True` if at least one run is listed.
        """
        with self._lock:
            return bool(self._runs)

    def exposes_itself(self) -> bool:
        """Say whether a run is going whose exposures this app starts.

        Returns
        -------
        exposes_itself : `bool`
            `False` when Ekos takes the pictures of every run.
        """
        with self._lock:
            return any(not run.by_ekos for run in self._runs)

    def request_stop(self) -> bool:
        """Ask every listed run to stop, except the one this thread works on.

        Returns
        -------
        requested : `bool`
            `True` if at least one run was asked, `False` if none was
            going (nothing is changed then).
        """
        caller = threading.get_ident()
        with self._lock:
            others = [run for run in self._runs if run.worker != caller]
            for run in others:
                run.stop_flag.set()
            return bool(others)
