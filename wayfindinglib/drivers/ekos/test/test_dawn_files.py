"""Purpose: Test the script that ends a night at dawn.

Description: The script runs here with a stand-in ``busctl`` and ``sleep`` on
the path, so nothing is sent anywhere and nothing waits. The stand-in answers
with the states a test puts in files and notes each call.
"""

import os
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
from pathlib import Path

import pytest

from wayfindinglib.drivers.ekos.dawn_files import write_dawn_script

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="The script runs on the telescope computer, which is Linux."
)

_SEND = "20261002T200000_abc"

_BUSCTL = """#!/bin/sh
echo "$@" >> "$DAWN_LOG"
case "$*" in
    *get-property*Scheduler*) echo "i $(cat "$DAWN_STATE/scheduler")" ;;
    # KStars gives some numbers inside a structure.
    *get-property*parkStatus*) echo "(i) $(cat "$DAWN_STATE/park")" ;;
    *get-property*) echo "i 0" ;;
esac
"""


def _run(tmp_path: Path, *, scheduler: int = 2, token: str = _SEND, waiting: str | None = None) -> str:
    """Run the script once.

    Returns
    -------
    calls : `str`
        The calls it made, one a line.
    """
    folder = tmp_path / "darks"
    folder.mkdir()
    files = write_dawn_script(str(folder), _SEND)
    for path, text in files.items():
        Path(path).write_text(text)
    (folder / "night-send").write_text(token)
    if waiting is not None:
        (folder / "waiting").write_text(waiting)
    programs = tmp_path / "bin"
    programs.mkdir()
    (programs / "busctl").write_text(_BUSCTL)
    (programs / "sleep").write_text("#!/bin/sh\nexit 0\n")
    for program in programs.iterdir():
        program.chmod(0o755)
    (tmp_path / "scheduler").write_text(str(scheduler))
    (tmp_path / "park").write_text("1")
    log = tmp_path / "calls.log"
    log.write_text("")
    environment = {
        **os.environ,
        "PATH": f"{programs}{os.pathsep}{os.environ['PATH']}",
        "DAWN_LOG": str(log),
        "DAWN_STATE": str(tmp_path),
    }
    subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
        ["sh", list(files)[-1], "0"],  # ruff: ignore[start-process-with-partial-path]
        env=environment,
        check=True,
        timeout=30,
    )
    return log.read_text()


@pytest.mark.parametrize("scheduler", [1, 2, 3], ids=["starting", "running", "paused"])
def test_a_running_night_is_stopped_and_parked(tmp_path: Path, scheduler: int) -> None:
    """The picture may finish first, and the guider stops before the park."""
    calls = _run(tmp_path, scheduler=scheduler, waiting=_SEND)

    order = [calls.index(name) for name in ("Capture pause", "Scheduler stop", "Guide abort", "Mount park")]
    assert order == sorted(order)
    assert calls.count("Mount park\n") == 1
    folder = tmp_path / "darks"
    assert (folder / "holding").read_text().strip() == (folder / "here").read_text().strip() == _SEND


@pytest.mark.parametrize(
    ("scheduler", "token"),
    [(0, _SEND), (4, _SEND), (2, "released"), (2, "20261003T200000_abc")],
    ids=["already ended", "closing by itself", "stopped", "a later night"],
)
def test_a_night_that_is_over_or_another_is_left_alone(tmp_path: Path, scheduler: int, token: str) -> None:
    """No call changes anything then."""
    calls = _run(tmp_path, scheduler=scheduler, token=token)

    assert " call " not in calls


def test_darks_that_are_not_waiting_are_not_held(tmp_path: Path) -> None:
    """A night without darks leaves no mark for them."""
    _run(tmp_path, waiting="released")

    assert not (tmp_path / "darks" / "holding").exists()
