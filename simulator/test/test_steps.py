"""Purpose: Test that a launcher step ends with a stop and leaves nothing.

Description: The steps are small Python programs that print or sleep. The
tests check the result of a finished step, that a stop and a time limit end
the program, that it ends when the launcher is killed, and that a new start
ends only programs that belong to its own world.
"""

import os
import subprocess
import sys
import textwrap
import time
from collections.abc import Callable
from pathlib import Path

import psutil
import pytest

from simulator.errors import SimulatorStartStoppedError
from simulator.source_choice import ACTIVE_ROOT_VARIABLE
from simulator.steps import run_step, stop_leftover_processes

REPOSITORY = Path(__file__).resolve().parents[2]


def _sleeper(marker: Path) -> list[str]:
    """Give a program that writes its process number, then sleeps.

    Returns
    -------
    command : `list` [`str`]
        The command.
    """
    code = (
        f"import os,time,pathlib; pathlib.Path({str(marker)!r}).write_text(str(os.getpid())); time.sleep(60)"
    )
    return [sys.executable, "-c", code]


def _wait_for(condition: Callable[[], bool], seconds: float = 15.0) -> bool:
    """Wait until `condition` is true.

    Returns
    -------
    met : `bool`
        `False` if it did not become true in time.
    """
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.05)
    return False


def _written(marker: Path) -> bool:
    """Say whether the program has written its process number.

    Returns
    -------
    written : `bool`
        `True` when the file has content.
    """
    return marker.is_file() and bool(marker.read_text())


def test_a_finished_step_gives_its_output_and_exit_code(tmp_path: Path) -> None:
    """Standard output, standard error and the code reach the launcher."""
    command = [sys.executable, "-c", "import sys; print('out'); sys.stderr.write('err'); sys.exit(3)"]
    completed = run_step(command, dict(os.environ), tmp_path, 30.0)
    assert (completed.returncode, completed.stdout, completed.stderr) == (3, "out\n", "err")


def test_a_stop_ends_the_program(tmp_path: Path) -> None:
    """The program is gone when the error is raised."""
    marker = tmp_path / "pid"
    with pytest.raises(SimulatorStartStoppedError):
        run_step(_sleeper(marker), dict(os.environ), tmp_path, 60.0, lambda: _written(marker))
    assert not psutil.pid_exists(int(marker.read_text()))


def test_a_time_limit_ends_the_program(tmp_path: Path) -> None:
    """A step that hangs does not hold up the start for ever."""
    marker = tmp_path / "pid"
    with pytest.raises(subprocess.TimeoutExpired):
        run_step(_sleeper(marker), dict(os.environ), tmp_path, 2.0)
    assert _written(marker)
    assert not psutil.pid_exists(int(marker.read_text()))


def test_the_program_ends_when_the_launcher_is_killed(tmp_path: Path) -> None:
    """SIGKILL gives the launcher no chance to clean up itself."""
    marker = tmp_path / "pid"
    script = textwrap.dedent(
        f"""
        import os
        from pathlib import Path
        from simulator.steps import run_step
        run_step({_sleeper(marker)!r}, dict(os.environ), Path({str(tmp_path)!r}), 60.0)
        """
    )
    launcher = subprocess.Popen(
        [sys.executable, "-c", script], env={**os.environ, "PYTHONPATH": str(REPOSITORY)}
    )
    try:
        assert _wait_for(lambda: _written(marker), 30.0)
    finally:
        launcher.kill()
        launcher.wait()
    assert _wait_for(lambda: not psutil.pid_exists(int(marker.read_text())))


def test_a_new_start_ends_only_the_programs_of_its_own_world(tmp_path: Path) -> None:
    """Another world's program and a terminal in this world are left alone."""
    package = tmp_path / "code" / "simulator"
    package.mkdir(parents=True)
    (package / "fit.py").write_text("import time; time.sleep(60)")

    def start(arguments: list[str], root: Path) -> subprocess.Popen:
        """Start a sleeping program with a world in its environment.

        Returns
        -------
        process : `subprocess.Popen`
            The program.
        """
        environment = {**os.environ, "PYTHONPATH": "", ACTIVE_ROOT_VARIABLE: str(root)}
        return subprocess.Popen([sys.executable, *arguments], cwd=tmp_path / "code", env=environment)

    leftover = start(["-m", "simulator.fit"], tmp_path / "mine")
    other_world = start(["-m", "simulator.fit"], tmp_path / "other")
    terminal = start(["-c", "import time; time.sleep(60)"], tmp_path / "mine")
    try:
        assert _wait_for(lambda: "simulator.fit" in psutil.Process(leftover.pid).cmdline())
        assert stop_leftover_processes(tmp_path / "mine") == [leftover.pid]
        assert not psutil.pid_exists(leftover.pid)
        assert other_world.poll() is None
        assert terminal.poll() is None
    finally:
        for process in (leftover, other_world, terminal):
            process.kill()
            process.wait()
