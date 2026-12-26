"""Purpose: Remember the capture runs the app started, so they can stop.

Description: `observatory.imaging.capture` takes a run of exposures.
`CaptureRuns` is the list of runs going right now. A run adds itself when
it starts and removes itself when it ends. A stop request sets a flag on
every listed run. The run looks at its flag between frames and during the
wait for each exposure, so a stop does not wait for a long exposure to
finish.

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
    by_ekos : `bool`
        Whether Ekos takes its pictures, so the run ends them itself.
    """

    stop_flag: threading.Event
    by_ekos: bool = False


class CaptureRuns:
    """The capture runs this app has going, each with a stop flag."""

    def __init__(self) -> None:
        """Start with no runs going."""
        self._lock = threading.Lock()
        self._runs: list[_ListedRun] = []

    def begin(self, *, by_ekos: bool = False) -> threading.Event:
        """List a new run.

        Parameters
        ----------
        by_ekos : `bool`, optional
            Whether Ekos takes its pictures.

        Returns
        -------
        stop_flag : `threading.Event`
            The run's flag. It is set when a stop is requested.
        """
        run = _ListedRun(threading.Event(), by_ekos=by_ekos)
        with self._lock:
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
            self._runs = [run for run in self._runs if run.stop_flag is not stop_flag]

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
        """Ask every listed run to stop.

        Returns
        -------
        requested : `bool`
            `True` if at least one run was asked, `False` if none was
            going (nothing is changed then).
        """
        with self._lock:
            for run in self._runs:
                run.stop_flag.set()
            return bool(self._runs)
