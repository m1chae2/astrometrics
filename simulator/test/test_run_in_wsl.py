"""Purpose: Test the script that runs the simulator in WSL for Windows.

Description: ``run_in_wsl.sh`` runs here with a small shell script in place of
the environment's Python, so no simulator starts. The tests check what the
Windows launcher relies on: the simulator stops when the script's input
closes, and the exit code passes through.
"""

import hashlib
import os
import subprocess
import time
from pathlib import Path

import pytest

REPOSITORY = Path(__file__).resolve().parents[2]


def start(tmp_path: Path, program: str, lock_changed: bool = False) -> subprocess.Popen:
    """Start the script with a stand-in for Python.

    Parameters
    ----------
    tmp_path : `pathlib.Path`
        The test's folder; it becomes the home folder.
    program : `str`
        What the stand-in does, in shell.
    lock_changed : `bool`, optional
        Whether the setup was made for other package versions.

    Returns
    -------
    session : `subprocess.Popen`
        The running script, with its input open.
    """
    python = tmp_path / "wsl" / "venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text(f"#!/usr/bin/env bash\n{program.replace('RECORD', str(tmp_path / 'record'))}\n")
    python.chmod(0o755)
    digest = "0" * 64 if lock_changed else hashlib.sha256((REPOSITORY / "uv.lock").read_bytes()).hexdigest()
    (tmp_path / "wsl" / "uv.lock.sha256").write_text(f"{digest}  uv.lock\n")
    environment = {
        **os.environ,
        "HOME": str(tmp_path),
        "XDG_STATE_HOME": str(tmp_path / "state"),
        "ASTROMETRICS_WSL_VENV": str(tmp_path / "wsl" / "venv"),
        "ASTROMETRICS_WSL_BUS_WAIT": "0",
    }
    return subprocess.Popen(
        ["bash", "simulator/run_in_wsl.sh", "--port", "5001"],
        cwd=REPOSITORY,
        env=environment,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def test_closing_the_input_stops_the_simulator_and_waits_for_it(tmp_path: Path) -> None:
    """The simulator gets SIGTERM and may finish its clean-up."""
    session = start(
        tmp_path,
        "trap 'sleep 0.5; echo cleaned > RECORD; exit 0' TERM\n"
        "echo started > RECORD; while :; do sleep 0.05; done",
    )
    record = tmp_path / "record"
    deadline = time.monotonic() + 20.0
    while not record.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert record.read_text() == "started\n"
    assert session.poll() is None

    session.communicate(timeout=20.0)

    assert session.returncode == 0
    assert record.read_text() == "cleaned\n"


@pytest.mark.parametrize("status", [0, 75])
def test_the_exit_code_and_the_options_pass_through(tmp_path: Path, status: int) -> None:
    """75 tells Windows that the real telescope was chosen."""
    session = start(tmp_path, f'echo "$@" > RECORD; echo hello; exit {status}')
    assert session.stdin is not None
    assert session.wait(timeout=20.0) == status
    session.communicate()
    assert (tmp_path / "record").read_text() == "-u -m simulator.launch --hand-back --port 5001\n"
    log = tmp_path / "state" / "astrometrics" / "logs" / "run" / "simulator.log"
    assert log.read_text() == "hello\n"


def test_a_setup_for_other_packages_is_refused(tmp_path: Path) -> None:
    """After an update the script asks for the setup and starts nothing."""
    session = start(tmp_path, "echo started > RECORD", lock_changed=True)
    output, _ = session.communicate(timeout=20.0)
    assert session.returncode == 78
    assert "setup_simulator.ps1" in output
    assert not (tmp_path / "record").exists()
