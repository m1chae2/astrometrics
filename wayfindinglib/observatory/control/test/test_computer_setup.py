"""Purpose: Tests of what the app puts on the telescope computer.

Description: The telescope computer is stood in for: the transport's commands
run through ``sh`` in a home folder of their own, with programs written by the
test. ``crontab``, ``systemctl`` and ``loginctl`` are such programs, and the
PATH holds nothing else of the system's but plain tools, so no test can reach
the timed jobs of this computer. No test reaches another computer.
"""

import logging
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- runs the written shell scripts
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from astrometricslib.exceptions import ExternalServiceError
from wayfindinglib.drivers.ekos.dbus_client import SshTransport
from wayfindinglib.observatory.control import computer_setup

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="The scripts run on the telescope computer, which is Linux."
)

RECORDER = Path(__file__).parents[3] / "drivers" / "health_recorder.sh"

_TOOLS = (
    "awk", "base64", "cat", "chmod", "cp", "cut", "date", "dirname", "grep", "head", "id",
    "mkdir", "mv", "rm", "sh", "sha256sum", "tail", "timeout", "wc",
)  # fmt: skip
"""The plain programs that the commands and the recorder use."""

_OTHER_JOB = "0 1 * * * backup"

_CRONTAB = """
echo "crontab $*" >> "$HOME/calls"
if [ "$1" = -l ]; then
    [ -f "$HOME/crontab-broken" ] && { echo "crontab: your list cannot be opened" >&2; exit 1; }
    [ -f "$HOME/crontab" ] || { echo "no crontab for someone" >&2; exit 1; }
    cat "$HOME/crontab"
else
    cat > "$HOME/crontab.new" && mv "$HOME/crontab.new" "$HOME/crontab"
fi
"""
"""Stands in for ``crontab``: the list is a file in the stand-in home."""


class TelescopeComputer:
    """A telescope computer in a folder, reached as the real one is."""

    def __init__(self, folder: Path, *, cron: bool = True, other: bool = True) -> None:
        """Write the home folder and the programs.

        Parameters
        ----------
        folder : `pathlib.Path`
            An empty folder for it.
        cron : `bool`, optional
            Whether it has ``crontab``.
        other : `bool`, optional
            Whether it is another computer than this one.
        """
        self.home = folder / "home"
        self.home.mkdir()
        self.programs = folder / "programs"
        self.programs.mkdir()
        self.commands: list[str] = []
        for name in _TOOLS:
            found = shutil.which(name)
            if found is None:
                pytest.skip(f"This computer has no {name}.")
            (self.programs / name).symlink_to(found)
        if cron:
            self.write_program("crontab", _CRONTAB)
        for name in ("systemctl", "loginctl"):
            # Says yes to all but "is the timer on?", until it was turned on.
            self.write_program(
                name,
                f'echo "{name} $*" >> "$HOME/calls"\n'
                'case "$*" in\n'
                '  *is-enabled*) [ -f "$HOME/timer-on" ] ;;\n'
                '  *"enable --now"*) : > "$HOME/timer-on" ;;\n'
                "esac",
            )
        self.environment = {"HOME": str(self.home), "PATH": str(self.programs)}
        if other:
            proc = folder / "proc" / "sys" / "kernel" / "random"
            proc.mkdir(parents=True)
            (proc / "boot_id").write_text(f"{uuid.uuid4()}\n", encoding="utf-8")
            self.environment["HEALTH_PROC"] = str(folder / "proc")

    def write_program(self, name: str, body: str) -> None:
        """Write a stand-in program."""
        program = self.programs / name
        program.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        program.chmod(0o755)

    def run_remote_command(self, script: str) -> str:
        """Run a command as SSH does: by a shell, in the home folder.

        Returns
        -------
        output : `str`
            What it printed, without the space around it.
        """
        self.commands.append(script)
        return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
            [str(self.programs / "sh"), "-c", script],
            env=self.environment, cwd=self.home, capture_output=True, text=True, timeout=30, check=True,
        ).stdout.strip()  # fmt: skip

    def transport(self, host: str = "telescope") -> SshTransport:
        """Make the transport that the app would use.

        Returns
        -------
        transport : `SshTransport`
            Reaches this stand-in under the name `host`.
        """
        return SshTransport(SimpleNamespace(host_alias=host, run_remote_command=self.run_remote_command))

    @property
    def program(self) -> Path:
        """Where the recorder is kept."""
        return self.home / ".local" / "bin" / "astrometrics-health"

    @property
    def job(self) -> str:
        """The line of the recorder in the list of timed jobs."""
        return f'* * * * * sh "{self.program}" record'

    def jobs(self) -> list[str]:
        """Give the list of timed jobs.

        Returns
        -------
        lines : `list` [`str`]
            Empty without a list.
        """
        table = self.home / "crontab"
        return table.read_text(encoding="utf-8").splitlines() if table.exists() else []

    def calls(self) -> str:
        """Give what the stand-in programs were asked.

        Returns
        -------
        calls : `str`
            One line each; empty when none was run.
        """
        calls = self.home / "calls"
        return calls.read_text(encoding="utf-8") if calls.exists() else ""


@pytest.fixture(autouse=True)
def nothing_seen_to(monkeypatch: pytest.MonkeyPatch) -> None:
    """Forget the computers that earlier tests saw to."""
    monkeypatch.setattr(computer_setup, "_seen_to", set())


def _context(*, may_command: bool = True) -> SimpleNamespace:
    """Make a context whose app may, or may not, command the telescope.

    Returns
    -------
    context : `types.SimpleNamespace`
        It has only the delegation policy.
    """
    policy = SimpleNamespace(is_authoritative=lambda capability: may_command)
    return SimpleNamespace(delegation_policy=lambda: policy)


def _set_up(computer: TelescopeComputer, start: str = "start-1") -> None:
    """Set the computer up, and wait until that is done."""
    thread = computer_setup.set_up(_context(), computer.transport(), start)
    assert thread is not None
    thread.join(timeout=60)
    assert not thread.is_alive()


def test_a_new_computer_gets_the_recorder(tmp_path: Path) -> None:
    """The file is this app's, and cron runs it."""
    computer = TelescopeComputer(tmp_path)

    _set_up(computer)

    assert computer.program.read_text(encoding="utf-8") == RECORDER.read_text(encoding="utf-8")
    assert computer.jobs() == [computer.job]


def test_a_current_recorder_is_left_alone_and_other_jobs_are_kept(tmp_path: Path) -> None:
    """A later start asks one question and writes nothing."""
    computer = TelescopeComputer(tmp_path)
    (computer.home / "crontab").write_text(f"{_OTHER_JOB}\n", encoding="utf-8")
    _set_up(computer)
    written = computer.program.stat().st_mtime_ns
    computer.commands.clear()

    _set_up(computer, "start-2")

    assert len(computer.commands) == 1
    assert computer.program.stat().st_mtime_ns == written
    assert computer.jobs() == [_OTHER_JOB, computer.job]


def test_it_works_once_for_each_start(tmp_path: Path) -> None:
    """A second look at the same start sends nothing."""
    computer = TelescopeComputer(tmp_path)
    _set_up(computer)
    computer.commands.clear()

    assert computer_setup.set_up(_context(), computer.transport(), "start-1") is None
    assert computer.commands == []


@pytest.mark.parametrize("what", ["an older recorder", "no job"])
def test_a_recorder_that_differs_or_does_not_run_is_put_right(tmp_path: Path, what: str) -> None:
    """It is brought up to date, with its job once."""
    computer = TelescopeComputer(tmp_path)
    (computer.home / "crontab").write_text(f"{_OTHER_JOB}\n", encoding="utf-8")
    _set_up(computer)
    if what == "no job":
        (computer.home / "crontab").write_text(f"{_OTHER_JOB}\n# {computer.job}\n", encoding="utf-8")
    else:
        # One from before the app asked for the state.
        computer.program.write_text("#!/bin/sh\necho 'Use: record' >&2\nexit 2\n", encoding="utf-8")

    _set_up(computer, "start-2")

    assert computer.program.read_text(encoding="utf-8") == RECORDER.read_text(encoding="utf-8")
    assert computer.jobs() == [_OTHER_JOB, computer.job]


def test_a_list_of_jobs_that_cannot_be_read_is_not_written_over(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Else the user's own jobs would be lost."""
    computer = TelescopeComputer(tmp_path)
    (computer.home / "crontab").write_text(f"{_OTHER_JOB}\n", encoding="utf-8")
    (computer.home / "crontab-broken").write_text("", encoding="utf-8")
    caplog.set_level(logging.INFO)

    _set_up(computer)

    assert computer.jobs() == [_OTHER_JOB]
    assert "crontab -\n" not in computer.calls()
    assert "so it was left as it is" in caplog.text


def test_without_cron_a_timer_of_the_user_runs_it(tmp_path: Path) -> None:
    """Lingering is asked for, so that it runs with nobody logged in."""
    computer = TelescopeComputer(tmp_path, cron=False)

    _set_up(computer)

    units = computer.home / ".config" / "systemd" / "user"
    assert "OnCalendar=minutely" in (units / "astrometrics-health.timer").read_text(encoding="utf-8")
    assert "systemctl --user enable --now astrometrics-health.timer" in computer.calls()
    assert "loginctl enable-linger" in computer.calls()
    computer.commands.clear()
    _set_up(computer, "start-2")
    assert len(computer.commands) == 1


def test_nothing_is_sent_while_the_app_may_not_command(tmp_path: Path) -> None:
    """As in monitor mode; the start is not counted as seen to."""
    computer = TelescopeComputer(tmp_path)

    assert computer_setup.set_up(_context(may_command=False), computer.transport(), "start-1") is None
    assert computer.commands == []

    _set_up(computer)
    assert computer.jobs() == [computer.job]


@pytest.mark.parametrize("host", ["localhost", "telescope.localhost", "127.0.0.1", "::1"])
def test_this_computer_is_sent_nothing(tmp_path: Path, host: str) -> None:
    """The simulator's telescope computer is this computer."""
    computer = TelescopeComputer(tmp_path)

    assert computer_setup.set_up(_context(), computer.transport(host), "start-1") is None

    assert computer.commands == []


def test_this_computer_under_another_name_is_not_changed(tmp_path: Path) -> None:
    """With the same start id, it is only asked and nothing is written."""
    if not computer_setup._this_start():
        pytest.skip("This computer gives no id of its start.")
    computer = TelescopeComputer(tmp_path, other=False)

    _set_up(computer)

    assert len(computer.commands) == 1
    assert list(computer.home.iterdir()) == []


def test_a_failure_is_only_logged(caplog: pytest.LogCaptureFixture) -> None:
    """Nothing is raised to the connection that asked."""

    def unreachable(script: str) -> str:
        """Fail as a computer that does not answer.

        Raises
        ------
        ExternalServiceError
            Always.
        """
        raise ExternalServiceError("no route", report="status")

    transport = SshTransport(SimpleNamespace(host_alias="telescope", run_remote_command=unreachable))
    caplog.set_level(logging.INFO)

    thread = computer_setup.set_up(_context(), transport, "start-1")

    assert thread is not None
    thread.join(timeout=60)
    assert "was not installed" in caplog.text


def test_a_telescope_that_is_not_reached_with_ssh_is_left_out() -> None:
    """A test's own transport, for one."""
    assert computer_setup.set_up(_context(), SimpleNamespace(), "start-1") is None
