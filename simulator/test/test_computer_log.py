"""Purpose: Test the simulated telescope computer's log and health file.

Description: The stand-in ``journalctl`` is run as the app runs it over SSH,
and the written recorder file is checked. No SSH server or telescope program
is started.
"""

import json
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- runs the written stand-in
from pathlib import Path

from simulator.computer_log import write_computer_log


def _journalctl(programs: Path, *arguments: str) -> str:
    """Run the written stand-in.

    Returns
    -------
    output : `str`
        What it printed.
    """
    shell = shutil.which("sh") or "/bin/sh"
    return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
        [shell, str(programs / "journalctl"), *arguments],
        capture_output=True, text=True, timeout=30, check=True,
    ).stdout  # fmt: skip


def test_the_stand_in_answers_the_apps_questions(tmp_path: Path) -> None:
    """One start of the computer, readable, with nothing wrong in it."""
    write_computer_log(tmp_path / "programs", tmp_path / "home")
    programs = tmp_path / "programs"

    assert _journalctl(programs, "-k", "-b", "0", "-n", "1", "-q", "-o", "cat").strip()
    [start] = _journalctl(programs, "--list-boots", "--no-pager", "-q").split()[1:2]
    last = json.loads(_journalctl(programs, "-b", start, "-n", "1", "-q", "-o", "json"))
    assert last["_BOOT_ID"] == start
    assert int(last["__MONOTONIC_TIMESTAMP"]) > 0
    assert _journalctl(programs, "-b", start, "-k", "-q", "-o", "json") == ""


def test_the_recorder_file_holds_readings_of_that_start(tmp_path: Path) -> None:
    """The file is where the app looks for it."""
    write_computer_log(tmp_path / "programs", tmp_path / "home")

    record = tmp_path / "home" / ".local" / "share" / "astrometrics-health" / "health.csv"
    lines = record.read_text(encoding="utf-8").splitlines()

    assert len(lines) == 3
    assert all(len(line.split(",")) == 6 for line in lines)
