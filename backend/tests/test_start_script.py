"""Purpose: Test that a second start of the app never breaks the first one.

Description: The desktop icon runs ``run_astrometrics.sh foreground``. The
tests run a copy of that script in a temporary folder, with small fake
programs in place of Vite, Electron, the backend script and every tool that
looks for or stops processes. So nothing outside the folder is started,
found or stopped, also when the app itself is running on this computer.
"""

import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

REPOSITORY = Path(__file__).resolve().parents[2]
SCRIPT = REPOSITORY / "build" / "linux" / "run_astrometrics.sh"

pytestmark = pytest.mark.skipif(
    sys.platform != "linux" or shutil.which("flock") is None, reason="the Linux start script needs flock"
)


class FakeCheckout:
    """A folder that looks like the repository to the start script.

    Attributes
    ----------
    root : `pathlib.Path`
        The folder.
    events : `pathlib.Path`
        One line for each thing the fake programs were asked to do.
    vite_ready : `pathlib.Path`
        The fake Vite answers once this file exists.
    """

    def __init__(self, root: Path) -> None:
        """Copy the script and write the fake programs."""
        self.root = root
        self.events = root / "events"
        self.events.write_text("")
        self.vite_ready = root / "vite_ready"
        self.runs: list[subprocess.Popen] = []
        self.script = root / "build" / "linux" / "run_astrometrics.sh"
        self.script.parent.mkdir(parents=True)
        shutil.copy(SCRIPT, self.script)
        modules = root / "node_modules" / ".bin"
        self._program(root / "build" / "linux" / "run_backend.sh", f'echo "backend $*" >> {self.events}')
        self._program(modules / "vite", "exit 0")
        # The second Electron gets the request and exits, as the real one does.
        self._program(
            modules / "electron",
            f'echo "electron $*" >> {self.events}\ncase "$*" in *remote-debugging*) exec sleep 60 ;; esac',
        )
        tools = root / "tools"
        self._program(tools / "npm", "exec sleep 60")
        self._program(tools / "curl", f'case "$*" in *5999*) test -f {self.vite_ready} ;; *) exit 1 ;; esac')
        for name in ("ss", "lsof", "netstat", "fuser", "pgrep", "systemd-run", "systemctl", "node", "sudo"):
            self._program(tools / name, "exit 1")
        self.environment = {
            "PATH": f"{tools}:/usr/bin:/bin",
            "HOME": str(root),
            "XDG_STATE_HOME": str(root / "state"),
        }

    @staticmethod
    def _program(path: Path, body: str) -> None:
        """Write one executable shell program."""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"#!/bin/bash\n{body}\n")
        path.chmod(0o755)

    def click(self, *arguments: str) -> subprocess.Popen:
        """Start the app the way the desktop icon does.

        Returns
        -------
        run : `subprocess.Popen`
            The running script, with its output as text.
        """
        run = subprocess.Popen(
            [str(self.script), "foreground", "5999", *arguments],
            env=self.environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
        )
        self.runs.append(run)
        return run

    def lines(self) -> list[str]:
        """Give what the fake programs were asked to do.

        Returns
        -------
        lines : `list` [`str`]
            One entry for each call.
        """
        return self.events.read_text().splitlines()

    def close(self) -> None:
        """End everything the runs started."""
        for run in self.runs:
            try:
                os.killpg(run.pid, 9)
            except ProcessLookupError:
                pass
            run.communicate()


@pytest.fixture
def checkout(tmp_path: Path) -> Iterator[FakeCheckout]:
    """Give a fake checkout and end its programs after the test.

    Yields
    ------
    checkout : `FakeCheckout`
        The folder.
    """
    made = FakeCheckout(tmp_path)
    yield made
    made.close()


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


def test_a_second_click_during_a_start_does_nothing(checkout: FakeCheckout) -> None:
    """The first start goes on; the backend is started once, never stopped."""
    first = checkout.click()
    assert _wait_for(lambda: (checkout.root / ".run_pids" / "vite.pid").exists())
    second = checkout.click()
    output, _ = second.communicate(timeout=15)
    assert second.returncode == 0
    assert "already starting" in output
    assert first.poll() is None
    checkout.vite_ready.touch()
    assert _wait_for(lambda: any(line.startswith("electron") for line in checkout.lines()))
    assert [line for line in checkout.lines() if line.startswith("backend")] == ["backend launch"]


def test_a_click_while_the_app_runs_goes_to_the_open_window(checkout: FakeCheckout) -> None:
    """The request is handed over, and closing that run stops nothing."""
    checkout.vite_ready.touch()
    first = checkout.click()
    assert _wait_for(lambda: any("remote-debugging" in line for line in checkout.lines()))
    assert _wait_for(lambda: (checkout.root / ".run_pids" / "electron.pid").exists())
    second = checkout.click("--mode=Planetarium")
    output, _ = second.communicate(timeout=20)
    assert "switching the open window" in output
    assert checkout.lines()[-1] == "electron . --mode=Planetarium"
    assert first.poll() is None
    assert "backend stop" not in checkout.lines()
