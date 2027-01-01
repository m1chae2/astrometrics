"""Purpose: Tests of the shell scripts that set up a telescope computer.

Description: The clock step, the start of PHD2 and the access step run against
a home and a root folder of the test. ``sudo``, ``apt-get``, ``systemctl``,
``ssh`` and ``phd2`` are programs written by the test, and the PATH holds
nothing else of the system's but plain tools, so no test can change this
computer or reach another.
"""

import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- runs the scripts under test
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).parents[1] / "telescope_setup"

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="The scripts run on Linux.")

_TOOLS = ("basename", "cat", "chmod", "cp", "dirname", "grep", "mkdir", "mv", "rm", "sed", "sh", "tail",
          "touch", "tr")  # fmt: skip

RECEIVER = "usb-u-blox_7_-_GPS_GNSS_Receiver-if00"

_APT_GET = """
echo "apt-get $*" >> "$HOME/calls"
for name in "$@"; do :; done
program=$name
[ "$name" = chrony ] && program=chronyd
program="$CLOCK_ROOT/usr/sbin/$program"
mkdir -p "$CLOCK_ROOT/usr/sbin" && : > "$program" && chmod +x "$program"
"""

_SUDO = """
if [ "$1" = -n ]; then
    [ -f "$HOME/sudo-asks" ] && { echo "sudo: a password is required" >&2; exit 1; }
    shift
fi
echo "sudo $*" >> "$HOME/calls"
SUDO=1
export SUDO
exec "$@"
"""


class StandIn:
    """A home, a root folder and programs for one script."""

    def __init__(self, folder: Path) -> None:
        """Make the folders and the plain programs."""
        self.home = folder / "home"
        self.root = folder / "root"
        self.programs = folder / "programs"
        for place in (self.home, self.root, self.programs):
            place.mkdir()
        for name in _TOOLS:
            found = shutil.which(name)
            if found is None:
                pytest.skip(f"This computer has no {name}.")
            (self.programs / name).symlink_to(found)
        self.environment = {
            "HOME": str(self.home),
            "PATH": str(self.programs),
            "CLOCK_ROOT": str(self.root),
        }
        # Root only when run through the stand-in sudo.
        self.program(
            "id",
            'case "$1" in -u) if [ -n "${SUDO:-}" ]; then echo 0; else echo 1000; fi ;; *) echo me ;; esac',
        )

    def program(self, name: str, body: str) -> None:
        """Write a stand-in program."""
        path = self.programs / name
        path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        path.chmod(0o755)

    def write(self, place: str, text: str) -> Path:
        """Write a file under the root folder.

        Returns
        -------
        path : `pathlib.Path`
            The file.
        """
        path = self.root / place
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def run(self, script: str, *words: str, entered: str = "") -> str:
        """Run one of the scripts, with what is typed.

        Returns
        -------
        output : `str`
            What it printed.
        """
        return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
            [str(self.programs / "sh"), str(SCRIPTS / script), *words],
            env=self.environment, cwd=self.home, input=entered, capture_output=True, text=True, timeout=30,
            check=False,
        ).stdout  # fmt: skip

    def calls(self) -> list[str]:
        """Give what the stand-in programs were asked.

        Returns
        -------
        calls : `list` [`str`]
            One line each.
        """
        calls = self.home / "calls"
        return calls.read_text(encoding="utf-8").splitlines() if calls.exists() else []


def _clock_computer(folder: Path, *, receiver: bool = True) -> StandIn:
    """Make a telescope computer whose clock is not set up.

    Returns
    -------
    computer : `StandIn`
        With Debian's files, and a GPS receiver if asked.
    """
    computer = StandIn(folder)
    computer.program("apt-get", _APT_GET)
    computer.program("sudo", _SUDO)
    computer.program("systemctl", 'echo "systemctl $*" >> "$HOME/calls"')
    computer.write("etc/chrony/chrony.conf", "confdir /etc/chrony/conf.d\nmakestep 1 3\n")
    computer.write("etc/default/gpsd", 'DEVICES=""\nGPSD_OPTIONS=""\nUSBAUTO="true"\n')
    if receiver:
        computer.write(f"dev/serial/by-id/{RECEIVER}", "")
    return computer


def test_the_clock_check_changes_nothing(tmp_path: Path) -> None:
    """It says what is missing without rights."""
    computer = _clock_computer(tmp_path)

    assert computer.run("pi_clock.sh", "check").splitlines() == ["missing chrony", "missing gpsd"]
    assert computer.calls() == []


def test_the_clock_is_set_up_once(tmp_path: Path) -> None:
    """A second run installs and restarts nothing."""
    computer = _clock_computer(tmp_path)

    computer.run("pi_clock.sh", "apply", "chrony", "gpsd")

    conf = (computer.root / "etc/chrony/conf.d/gps.conf").read_text(encoding="utf-8")
    assert "refclock SHM 0 refid GPS precision 1e-1 offset 0.1 delay 0.2" in conf
    gpsd = computer.root / "etc/default/gpsd"
    assert gpsd.read_text(encoding="utf-8") == (
        f'DEVICES="/dev/serial/by-id/{RECEIVER}"\nGPSD_OPTIONS="-n"\nUSBAUTO="true"\n'
    )
    assert 'DEVICES=""' in gpsd.with_name("gpsd.before-astrometrics").read_text(encoding="utf-8")
    calls = computer.calls()
    assert "systemctl restart chrony" in calls
    assert "systemctl restart gpsd.socket gpsd" in calls
    assert computer.run("pi_clock.sh", "check").splitlines() == ["present chrony", "present gpsd"]

    computer.run("pi_clock.sh", "apply", "chrony", "gpsd")

    assert computer.calls()[len(calls) :] == [f"sudo sh {SCRIPTS / 'pi_clock.sh'} apply chrony gpsd"]


def test_settings_of_your_own_are_left(tmp_path: Path) -> None:
    """A time source of yours, and a GPS device that is there."""
    computer = _clock_computer(tmp_path)
    for name in ("chronyd", "gpsd"):
        computer.write(f"usr/sbin/{name}", "").chmod(0o755)
    computer.write("etc/chrony/conf.d/mine.conf", "refclock PPS /dev/pps0\n")
    computer.write("dev/ttyACM0", "")
    gpsd = computer.write("etc/default/gpsd", 'DEVICES="/dev/ttyACM0"\nGPSD_OPTIONS="-n -b"\n')

    assert computer.run("pi_clock.sh", "check").splitlines() == ["present chrony", "present gpsd"]
    computer.run("pi_clock.sh", "apply", "chrony", "gpsd")

    assert gpsd.read_text(encoding="utf-8") == 'DEVICES="/dev/ttyACM0"\nGPSD_OPTIONS="-n -b"\n'
    assert not (computer.root / "etc/chrony/conf.d/gps.conf").exists()
    assert not [call for call in computer.calls() if "systemctl" in call or "apt-get" in call]


def test_without_a_receiver_gpsd_is_left(tmp_path: Path) -> None:
    """There is nothing to point it at."""
    computer = _clock_computer(tmp_path, receiver=False)

    assert computer.run("pi_clock.sh", "check").splitlines()[-1] == "unknown gpsd"


def test_in_a_terminal_it_says_what_it_does_and_waits(tmp_path: Path) -> None:
    """Closing the window before Enter changes nothing."""
    computer = _clock_computer(tmp_path)

    said = computer.run("pi_clock.sh", "ask", "chrony", "gpsd")

    assert "keep the telescope computer's clock right" in said
    assert computer.calls() == []

    said = computer.run("pi_clock.sh", "ask", "chrony", "gpsd", entered="\n\n")

    assert "Done." in said
    assert "apt-get install -y -q --no-install-recommends chrony" in computer.calls()


def test_by_itself_it_never_waits_for_a_password(tmp_path: Path) -> None:
    """Where sudo asks, it stops and says so in its log."""
    computer = _clock_computer(tmp_path)
    (computer.home / "sudo-asks").write_text("", encoding="utf-8")
    script = computer.home / "pi_clock.sh"
    shutil.copy(SCRIPTS / "pi_clock.sh", script)

    subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
        [str(computer.programs / "sh"), str(script), "auto", "chrony"],
        env=computer.environment, cwd=computer.home, timeout=30, check=False,
    )  # fmt: skip

    assert "password is required" in (computer.home / "clock.log").read_text(encoding="utf-8")
    assert computer.calls() == []


@pytest.mark.parametrize(
    ("running", "starts", "file_left"),
    [(None, True, False), ("bash", True, False), ("phd2", False, True), ("phd2.bin", False, True)],
    ids=["gone", "another program", "PHD2 runs", "PHD2 runs under another name"],
)
def test_phd2_starts_after_a_power_cut(
    tmp_path: Path, running: str | None, starts: bool, file_left: bool
) -> None:
    """The number left in its file may belong to another program by then."""
    computer = StandIn(tmp_path)
    computer.program("phd2", 'echo started >> "$HOME/calls"')
    computer.environment["PHD2_PROC"] = str(tmp_path / "proc")
    if running:
        (tmp_path / "proc" / "812").mkdir(parents=True)
        (tmp_path / "proc" / "812" / "comm").write_text(f"{running}\n", encoding="utf-8")
    (computer.home / "phd2.1").write_text("812\n", encoding="utf-8")

    computer.run("phd2_start.sh")

    assert computer.calls() == (["started"] if starts else [])
    assert (computer.home / "phd2.1").exists() is file_left


def _app_computer(folder: Path, *, named_user: str = "me") -> StandIn:
    """Make the computer that runs the app, with an ssh of its own.

    Returns
    -------
    computer : `StandIn`
        ssh takes `named_user` for the telescope computer.
    """
    computer = StandIn(folder)
    computer.program(
        "ssh",
        f'if [ "$1" = -G ]; then echo "user {named_user}"; else echo "ssh $*" >> "$HOME/calls"; fi',
    )
    computer.program(
        "ssh-keygen",
        'echo "ssh-keygen" >> "$HOME/calls"; for last; do :; done; : > "$last"; : > "$last.pub"',
    )
    computer.program("ssh-copy-id", 'echo "ssh-copy-id $*" >> "$HOME/calls"')
    return computer


def test_access_makes_a_key_and_names_the_user(tmp_path: Path) -> None:
    """The user's own ssh settings are copied and kept below."""
    computer = _app_computer(tmp_path)
    (computer.home / ".ssh").mkdir()
    (computer.home / ".ssh" / "config").write_text("Host other\n    User someone\n", encoding="utf-8")

    said = computer.run("telescope_access.sh", "telescope", entered="\n\n\n")

    assert "Done." in said
    config = (computer.home / ".ssh" / "config").read_text(encoding="utf-8")
    assert config == "Host telescope\n    User stellarmate\n\nHost other\n    User someone\n"
    assert (computer.home / ".ssh" / "config.before-astrometrics").is_file()
    key = computer.home / ".ssh" / "id_ed25519"
    assert computer.calls() == [
        "ssh-keygen",
        f"ssh-copy-id -i {key}.pub stellarmate@telescope",
        "ssh -o BatchMode=yes -- telescope true",
    ]


def test_access_keeps_a_key_and_a_user_that_are_there(tmp_path: Path) -> None:
    """Nothing of ~/.ssh changes then."""
    computer = _app_computer(tmp_path, named_user="pi")
    (computer.home / ".ssh").mkdir()
    (computer.home / ".ssh" / "id_rsa").write_text("key", encoding="utf-8")

    computer.run("telescope_access.sh", "telescope", entered="\n\n\n")

    assert not (computer.home / ".ssh" / "config").exists()
    assert computer.calls()[0] == f"ssh-copy-id -i {computer.home}/.ssh/id_rsa.pub pi@telescope"


def test_closing_the_window_changes_nothing(tmp_path: Path) -> None:
    """Before Enter, nothing is made or sent."""
    computer = _app_computer(tmp_path)

    said = computer.run("telescope_access.sh", "telescope")

    assert "Password: of your user on telescope. You type it here." in said
    assert computer.calls() == []
    assert not (computer.home / ".ssh").exists()


def test_at_each_start_what_had_to_wait_is_filled_in(tmp_path: Path) -> None:
    """By cron, before the desktop opens KStars."""
    computer = StandIn(tmp_path)
    computer.program("python3", 'echo "python3 $*" >> "$HOME/calls"')
    folder = computer.home / ".local/share/astrometrics-setup"
    folder.mkdir(parents=True)

    computer.run("../health_recorder.sh", "boot")
    assert computer.calls() == []

    (folder / "pi_setup.py").write_text("", encoding="utf-8")
    computer.run("../health_recorder.sh", "boot")

    assert computer.calls() == [f"python3 {folder}/pi_setup.py apply"]
