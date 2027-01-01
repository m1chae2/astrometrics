"""Purpose: Live test of how PHD2 starts on the telescope computer.

Description: The app's own files run here with the real PHD2, in a home folder
of the test: ``pi_setup.py`` fills in a PHD2 that was never opened, and
``phd2_start.sh`` starts it, as the desktop does after the telescope is
switched on. PHD2 itself says whether that worked, over its usual port.

The case of 30 December 2026 is tried first without the app's start script:
after a power cut PHD2's number file is still there, and another program has
that number by now. PHD2 then waits at a question on its screen and answers
nobody.

PHD2 has its usual port here, which is also the real one's. So everything runs
in a network of its own (``unshare``), which holds nothing else and reaches
nothing. Its window is on a hidden screen. The test is skipped where PHD2, a
hidden screen or such a network is missing.
"""

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

import pytest

from simulator import phd2_launch
from wayfindinglib.drivers.test.test_pi_setup import VALUES

SCRIPTS = Path(__file__).resolve().parents[2] / "wayfindinglib" / "drivers" / "telescope_setup"
OWN_NETWORK = ["unshare", "--map-root-user", "--net", "sh", "-c", 'ip link set lo up && exec "$@"', "sh"]
"""Runs a command in a network that holds nothing but itself."""

ASK = """
import json, socket
with socket.create_connection(("127.0.0.1", 4400), timeout=5) as link:
    link.sendall(b'{"method": "get_profile", "id": 1}\\r\\n')
    for line in link.makefile():
        answer = json.loads(line)
        if answer.get("id") == 1:
            print(answer["result"]["name"])
            break
"""
"""Asks PHD2 for the name of its profile."""

ANSWER_LIMIT_S = 40.0
"""PHD2 answers about 3 s after its start here."""
SILENT_S = 15.0
"""How long a PHD2 that waits at its question is asked."""


def _can_run() -> bool:
    """Say whether the programs and a network of its own are there.

    Returns
    -------
    can_run : `bool`
        `False` also where the system does not allow such a network.
    """
    if phd2_launch.find_phd2() is None or not all(
        map(shutil.which, ("xvfb-run", "unshare", "nsenter", "ip"))
    ):
        return False
    return subprocess.run([*OWN_NETWORK, "true"], capture_output=True, check=False).returncode == 0


pytestmark = pytest.mark.skipif(
    os.environ.get("ASTROMETRICS_FAST_TEST") == "1" or not _can_run(),
    reason="PHD2, a hidden screen or a network of its own is missing, or ASTROMETRICS_FAST_TEST is set.",
)


class Computer:
    """A telescope computer that was just switched on, with a real PHD2."""

    def __init__(self, folder: Path) -> None:
        """Make the home folder, and the app's files in it."""
        self.home = folder / "home"
        setup = self.home / ".local/share/astrometrics-setup"
        setup.mkdir(parents=True)
        (setup / "values.json").write_text(json.dumps(VALUES), encoding="utf-8")
        self.number_file = self.home / "phd2.1"
        programs = folder / "programs"
        programs.mkdir()
        phd2 = phd2_launch.find_phd2()
        assert phd2 is not None
        # Under the name that the script starts. PHD2's own start program looks
        # beside itself, so it is named and not linked.
        (programs / "phd2").write_text(f'#!/bin/sh\nexec "{phd2}" "$@"\n', encoding="utf-8")
        (programs / "phd2").chmod(0o755)
        self.environment = {
            **{name: os.environ[name] for name in ("LANG",) if name in os.environ},
            **phd2_launch.phd2_environment(self.home),
            "PATH": f"{programs}{os.pathsep}{os.environ['PATH']}",
        }
        self.log = folder / "phd2.log"

    def set_up(self) -> dict[str, str]:
        """Fill in what is missing, as the app does.

        Returns
        -------
        items : `dict` [`str`, `str`]
            The state of each item.
        """
        # Another PHD2 of this computer must not count as this one's.
        environment = {**self.environment, "SETUP_PROC": str(self.home / "no-programs")}
        done = subprocess.run(
            [sys.executable, "-I", str(SCRIPTS / "pi_setup.py"), "apply"],
            env=environment,
            capture_output=True,
            text=True,
            check=True,
        )
        return json.loads(done.stdout)["items"]

    @contextmanager
    def running(self, *command: str) -> Generator[subprocess.Popen]:
        """Run a command on a hidden screen, in a network of its own.

        Yields
        ------
        process : `subprocess.Popen`
            It and everything it started end with the block.
        """
        with self.log.open("ab") as log:
            process = subprocess.Popen(
                [*OWN_NETWORK, "xvfb-run", "-a", *command],
                env=self.environment,
                stdout=log,
                stderr=log,
                start_new_session=True,
            )
        try:
            yield process
        finally:
            for sent in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(process.pid, sent)
                except ProcessLookupError:
                    break
                time.sleep(1.0)
            process.wait(timeout=10)

    def profile_in(self, process: subprocess.Popen, seconds: float) -> str | None:
        """Ask the PHD2 of a running command for its profile.

        Returns
        -------
        name : `str` or `None`
            `None` when nothing answers in that time.
        """
        inside = ["nsenter", "--preserve-credentials", "-U", "-n", "-t", str(process.pid)]
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            asked = subprocess.run(
                [*inside, sys.executable, "-I", "-c", ASK], capture_output=True, text=True, check=False
            )
            if asked.returncode == 0:
                return asked.stdout.strip()
            time.sleep(1.0)
        return None


def test_phd2_starts_after_a_power_cut_and_a_second_start_leaves_it_alone(tmp_path: Path) -> None:
    """With its old number file, whose number another program has now."""
    computer = Computer(tmp_path)
    assert computer.set_up()["phd2_profile"] == "filled"
    with subprocess.Popen(["sleep", "300"]) as another:
        try:
            computer.number_file.write_text(f"{another.pid}\n", encoding="utf-8")
            computer.number_file.chmod(0o600)
            with computer.running("phd2") as alone:
                assert computer.profile_in(alone, SILENT_S) is None, "PHD2 no longer stops at the old file."
                assert alone.poll() is None
            assert computer.number_file.read_text(encoding="utf-8").strip() == str(another.pid)

            start = str(SCRIPTS / "phd2_start.sh")
            with computer.running("sh", start) as started:
                # The profile is the one the setup wrote: PHD2 took its file.
                assert computer.profile_in(started, ANSWER_LIMIT_S) == VALUES["phd2"]["name"]
                number = computer.number_file.read_text(encoding="utf-8").strip()
                assert number != str(another.pid)
                # As when the desktop and something else both start it.
                second = subprocess.run(
                    ["sh", start], env={**computer.environment, "DISPLAY": ":none"}, timeout=20, check=False
                )
                assert second.returncode == 0
                assert computer.number_file.read_text(encoding="utf-8").strip() == number
                assert computer.profile_in(started, 10.0) == VALUES["phd2"]["name"]
        finally:
            another.kill()
