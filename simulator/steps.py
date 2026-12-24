"""Purpose: Run the launcher's short steps so that a stop always ends them.

Description: Before the backend starts, the launcher runs programs of its own
that read the library copy (the fit, see `simulator.fit`). `run_step` starts
such a program through the supervisor (`simulator.supervisor`) and watches the
launcher's stop request while it runs. A stop ends the program at once, and
the supervisor ends it when the launcher itself is killed.

`stop_leftover_processes` clears what an earlier start left behind anyway. A
program that outlives its launcher keeps the world's lock on the telescope
connection, so the next session could not reach the simulated telescope.
"""

import logging
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import psutil

from simulator.errors import SimulatorStartStoppedError
from simulator.source_choice import ACTIVE_ROOT_VARIABLE

__all__ = ["run_step", "stop_leftover_processes"]

logger = logging.getLogger(__name__)

#: The supervisor, run by its path so that it imports nothing but the
#: standard library.
SUPERVISOR_SCRIPT = Path(__file__).with_name("supervisor.py")
#: Seconds between looks at the stop request.
STOP_POLL_SECONDS = 0.25
#: Seconds a stopped step gets to end. The supervisor kills the step after
#: its own 3 s, so this is only reached when the supervisor hangs.
STOP_WAIT_SECONDS = 10.0
#: Seconds a leftover process gets to end after SIGTERM before it is killed.
LEFTOVER_WAIT_SECONDS = 3.0
#: The programs a launcher starts in its world and that must end with it.
WORLD_MODULES = ("simulator.fit", "simulator.simulated_calibration", "backend.main_backend")


def run_step(
    command: list[str],
    environment: dict[str, str],
    folder: Path,
    timeout: float,
    should_stop: Callable[[], bool] = lambda: False,
) -> subprocess.CompletedProcess[str]:
    """Run one program to its end, unless a stop is asked for first.

    Parameters
    ----------
    command : `list` [`str`]
        The program and its arguments.
    environment : `dict` [`str`, `str`]
        Its whole environment.
    folder : `pathlib.Path`
        The folder it runs in.
    timeout : `float`
        Seconds it may take.
    should_stop : `~collections.abc.Callable`, optional
        Says whether the launcher was asked to stop. Default: never.

    Returns
    -------
    completed : `subprocess.CompletedProcess`
        The exit code and the output as text.

    Raises
    ------
    SimulatorStartStoppedError
        If a stop was asked for. The program has ended.
    subprocess.TimeoutExpired
        If it took longer than `timeout`. The program has ended.
    """
    process = subprocess.Popen(
        [sys.executable, str(SUPERVISOR_SCRIPT), "--", *command],
        env=environment,
        cwd=folder,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    deadline = time.monotonic() + timeout
    try:
        while True:
            if should_stop():
                raise SimulatorStartStoppedError("The start was stopped.")
            if time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired(command, timeout)
            try:
                output, errors = process.communicate(timeout=STOP_POLL_SECONDS)
            except subprocess.TimeoutExpired:
                continue
            return subprocess.CompletedProcess(command, process.returncode, output, errors)
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.communicate(timeout=STOP_WAIT_SECONDS)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()


def _belongs_to_world(process: psutil.Process, root: Path) -> bool:
    """Say whether a process is a program that a launcher ran in a world.

    Parameters
    ----------
    process : `psutil.Process`
        The process to look at.
    root : `pathlib.Path`
        The simulator folder, resolved.

    Returns
    -------
    belongs : `bool`
        `True` when it runs one of `WORLD_MODULES` and its environment names
        this simulator folder. Both must hold: a terminal opened from the app
        has the same environment and is not the launcher's.
    """
    try:
        arguments = process.cmdline()
        if "-m" not in arguments[:-1] or arguments[arguments.index("-m") + 1] not in WORLD_MODULES:
            return False
        named = process.environ().get(ACTIVE_ROOT_VARIABLE)
    except psutil.Error, OSError:
        return False
    return bool(named) and Path(named).resolve() == root


def stop_leftover_processes(root: Path) -> list[int]:
    """End the programs that an earlier launcher left running in a world.

    Only call this while holding the simulator folder's lock: the lock says
    that no launcher runs the world, so its programs have no owner.

    Parameters
    ----------
    root : `pathlib.Path`
        The simulator folder.

    Returns
    -------
    stopped : `list` [`int`]
        The process numbers that were ended.
    """
    world = root.resolve()
    leftovers = [
        process
        for process in psutil.process_iter()
        if process.pid != os.getpid() and _belongs_to_world(process, world)
    ]
    for process in leftovers:
        logger.warning("Ending process %d, which an earlier simulator session left running.", process.pid)
        try:
            process.terminate()
        except psutil.Error:
            continue
    _, alive = psutil.wait_procs(leftovers, timeout=LEFTOVER_WAIT_SECONDS)
    for process in alive:
        try:
            process.kill()
        except psutil.Error:
            continue
    psutil.wait_procs(alive, timeout=LEFTOVER_WAIT_SECONDS)
    return [process.pid for process in leftovers]
