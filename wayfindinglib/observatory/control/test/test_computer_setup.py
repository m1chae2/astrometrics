"""Purpose: Tests of what the app puts on the telescope computer.

Description: The telescope computer is stood in for: the transport's commands
run through ``sh`` in a home folder of their own, with programs written by the
test. ``crontab``, ``systemctl``, ``loginctl`` and ``sudo`` are such programs,
and the PATH holds nothing else of the system's but plain tools and Python, so
no test can reach the timed jobs or the settings of this computer. No test
reaches another computer. ``test_pi_setup.py`` and
``test_telescope_setup_scripts.py`` test the scripts by themselves.
"""

import json
import logging
import shutil
import sqlite3
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- runs the written shell scripts
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from astrometricslib.exceptions import ExternalServiceError
from wayfindinglib.drivers.ekos.dbus_client import SshTransport
from wayfindinglib.drivers.stellarmate_interface import StellarMateInterface
from wayfindinglib.observatory.control import computer_setup, hardware_operations

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="The scripts run on the telescope computer, which is Linux."
)

RECORDER = Path(__file__).parents[3] / "drivers" / "health_recorder.sh"

_TOOLS = (
    "awk", "base64", "basename", "cat", "chmod", "cp", "cut", "date", "dirname", "grep", "head", "id",
    "mkdir", "mv", "rm", "sed", "sh", "sha256sum", "tail", "timeout", "touch", "tr", "wc",
)  # fmt: skip
"""The plain programs that the commands and the scripts use."""

_GUIDE_CAMERA = "ZWO CCD ASI120MC-S"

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
        (self.programs / "python3").symlink_to(sys.executable)
        # Says that sudo asks for a password, unless a test says otherwise.
        self.write_program("sudo", '[ -f "$HOME/sudo-free" ]')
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
        self.root = folder / "root"
        self.root.mkdir()
        self.environment = {
            "HOME": str(self.home),
            "PATH": str(self.programs),
            "CLOCK_ROOT": str(self.root),
            "SETUP_ROOT": str(self.root),
            "SETUP_PROC": str(folder / "running"),
        }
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
    def folder(self) -> Path:
        """Where the setup keeps its files."""
        return self.home / ".local" / "share" / "astrometrics-setup"

    @property
    def scheduled(self) -> list[str]:
        """The lines of the recorder in the list of timed jobs."""
        return [f'* * * * * sh "{self.program}" record', f'@reboot sh "{self.program}" boot']

    def writes(self) -> list[str]:
        """Give the commands that wrote a file or installed something.

        Returns
        -------
        commands : `list` [`str`]
            Those that did.
        """
        return [command for command in self.commands if "base64 -d" in command or " install " in command]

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
    """Forget how far earlier tests set computers up."""
    monkeypatch.setattr(computer_setup, "_progress", {})


def _context(*, may_command: bool = True, diagnostics: Any = None) -> SimpleNamespace:
    """Make a context with the equipment, whose app may or may not command.

    Returns
    -------
    context : `types.SimpleNamespace`
        It has what the setup asks of a context.
    """
    policy = SimpleNamespace(is_authoritative=lambda capability: may_command)
    generic = SimpleNamespace(is_generic_fallback=True)
    camera = SimpleNamespace(
        name="Guide camera", aliases=(_GUIDE_CAMERA,), profile=generic, pixel_size_um=3.75
    )
    config = SimpleNamespace(
        get_cameras=lambda: [camera], get_indi_port=lambda: 7624, get_phd2_remote_port=lambda: 4400
    )
    return SimpleNamespace(
        delegation_policy=lambda: policy,
        active_guide_camera=lambda: camera,
        active_guide_scope=lambda: SimpleNamespace(name="Guide scope", focal_length_mm=121.05),
        active_telescope=lambda: None,
        astrometrics=SimpleNamespace(config=config),
        config=config,
        indi_diagnostics=diagnostics,
        is_simulated=False,
    )


def _set_up(computer: TelescopeComputer, start: str = "start-1", context: Any = None, **kwargs: Any) -> None:
    """Set the computer up, and wait until that is done."""
    thread = computer_setup.set_up(context or _context(), computer.transport(), start, **kwargs)
    assert thread is not None
    thread.join(timeout=60)
    assert not thread.is_alive()


def test_a_new_computer_gets_the_recorder(tmp_path: Path) -> None:
    """The file is this app's, and cron runs it."""
    computer = TelescopeComputer(tmp_path)

    _set_up(computer)

    assert computer.program.read_text(encoding="utf-8") == RECORDER.read_text(encoding="utf-8")
    assert computer.jobs() == computer.scheduled
    assert (computer.folder / "pi_setup.py").is_file()
    assert (computer.home / ".local/bin/astrometrics-phd2").is_file()


def test_a_current_recorder_is_left_alone_and_other_jobs_are_kept(tmp_path: Path) -> None:
    """A later start writes nothing."""
    computer = TelescopeComputer(tmp_path)
    (computer.home / "crontab").write_text(f"{_OTHER_JOB}\n", encoding="utf-8")
    _set_up(computer)
    written = computer.program.stat().st_mtime_ns
    computer.commands.clear()

    _set_up(computer, "start-2")

    assert computer.writes() == []
    assert computer.program.stat().st_mtime_ns == written
    assert computer.jobs() == [_OTHER_JOB, *computer.scheduled]


def test_it_works_once_for_each_start(tmp_path: Path) -> None:
    """A second look at the same start sends nothing for a few minutes."""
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
        (computer.home / "crontab").write_text(
            f"{_OTHER_JOB}\n# {computer.scheduled[0]}\n{computer.scheduled[1]}\n", encoding="utf-8"
        )
    else:
        # One from before the app asked for the state.
        computer.program.write_text("#!/bin/sh\necho 'Use: record' >&2\nexit 2\n", encoding="utf-8")

    _set_up(computer, "start-2")

    assert computer.program.read_text(encoding="utf-8") == RECORDER.read_text(encoding="utf-8")
    assert computer.jobs() == [_OTHER_JOB, *computer.scheduled]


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
    assert computer.writes() == []


def test_nothing_is_sent_while_the_app_may_not_command(tmp_path: Path) -> None:
    """As in monitor mode; the start is not counted as seen to."""
    computer = TelescopeComputer(tmp_path)

    assert computer_setup.set_up(_context(may_command=False), computer.transport(), "start-1") is None
    assert computer.commands == []

    _set_up(computer)
    assert computer.jobs() == computer.scheduled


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
    assert "was not set up completely" in caplog.text


def test_a_telescope_that_is_not_reached_with_ssh_is_left_out() -> None:
    """A test's own transport, for one."""
    assert computer_setup.set_up(_context(), SimpleNamespace(), "start-1") is None


def _with_kstars(computer: TelescopeComputer) -> None:
    """Give the stand-in KStars's equipment profile and PHD2's blank file."""
    settings = computer.home / ".config"
    settings.mkdir()
    (settings / "kstarsrc").write_text("[Ekos]\nprofile=My Gear\n", encoding="utf-8")
    data = computer.home / ".local/share/kstars"
    data.mkdir(parents=True)
    database = sqlite3.connect(data / "userdb.sqlite")
    database.executescript(
        """
        CREATE TABLE profile (id INTEGER PRIMARY KEY, name TEXT, guidertype INTEGER, guiderhost TEXT,
                              guiderport INTEGER);
        CREATE TABLE filter (id INTEGER PRIMARY KEY, Vendor TEXT, Color TEXT, LockedFilter TEXT);
        CREATE TABLE opticaltrains (id INTEGER PRIMARY KEY, profile INTEGER, name TEXT, mount TEXT,
                                    camera TEXT, filterwheel TEXT);
        CREATE TABLE opticaltrainsettings (id INTEGER PRIMARY KEY, opticaltrain INTEGER, settings TEXT);
        CREATE TABLE profilesettings (id INTEGER PRIMARY KEY, profile INTEGER, settings TEXT);
        INSERT INTO profilesettings VALUES (1, 2, '{"1":3}');
        INSERT INTO profile VALUES (2, 'My Gear', 0, NULL, NULL);
        INSERT INTO filter VALUES (1, 'Wheel', 'Spectroscopy', '--'), (2, 'Wheel', 'Luminance', '--');
        INSERT INTO opticaltrains VALUES (3, 2, 'Primary', 'Mount', 'Main', 'Wheel'),
            (4, 2, 'Secondary', 'Mount', 'ZWO CCD ASI120MC-S', '--');
        INSERT INTO opticaltrainsettings VALUES (1, 3, '{}');
        """
    )
    database.commit()
    database.close()
    computer.write_program("phd2", ":")


def test_the_equipment_the_app_knows_is_filled_in(tmp_path: Path) -> None:
    """The values come from the equipment, the names from Ekos."""
    computer = TelescopeComputer(tmp_path)
    _with_kstars(computer)

    _set_up(computer)

    values = json.loads((computer.folder / "values.json").read_text(encoding="utf-8"))
    assert values["phd2"] == {
        "name": "Guide scope",
        "camera": _GUIDE_CAMERA,
        "mount": "Mount",
        "focal_length_mm": 121,
        "pixel_size_um": 3.75,
        "exposure_ms": 2000,
        "calibration_step_ms": 1800,
        "dec_aggression": 0.65,
        "dec_fast_switch": 0,
        "indi_port": 7624,
        "phd2_port": 4400,
    }
    assert values["filters"] == {"wheel": "Wheel", "gratings": ["Spectroscopy"], "luminance": "Luminance"}
    noted = json.loads((computer.folder / "filled.json").read_text(encoding="utf-8"))
    assert set(noted) == {
        "phd2_profile",
        "phd2_autostart",
        "ekos_guider:My Gear",
        "filter_lock:Wheel:Spectroscopy",
        "focus_filter:My Gear",
    }


def test_nothing_is_filled_in_while_a_session_runs(tmp_path: Path) -> None:
    """The app's own scripts are still kept up to date."""
    computer = TelescopeComputer(tmp_path)
    _with_kstars(computer)

    _set_up(computer, is_busy=lambda: True)

    assert computer.program.is_file()
    assert not (computer.folder / "values.json").exists()
    assert not (computer.folder / "filled.json").exists()


def test_the_gps_driver_is_told_once_not_to_set_the_clock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over INDI, and saved there; then noted."""
    computer = TelescopeComputer(tmp_path)
    connected = {"elements": {"CONNECT": "On"}}
    devices = {
        "Mount": {"CONNECTION": connected},
        "GPSD": {"CONNECTION": connected, "SYSTEM_TIME_UPDATE": {"elements": {"UPDATE_NEVER": "Off"}}},
    }
    diagnostics = SimpleNamespace(get_devices=lambda: list(devices), get_properties=devices.__getitem__)
    sent: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        hardware_operations,
        "set_device_property",
        lambda context, *what: sent.append(what),
    )

    _set_up(computer, context=_context(diagnostics=diagnostics))
    _set_up(computer, "start-2", context=_context(diagnostics=diagnostics))

    assert sent == [
        ("GPSD", "SYSTEM_TIME_UPDATE", "On", "UPDATE_NEVER"),
        ("GPSD", "CONFIG_PROCESS", "On", "CONFIG_SAVE"),
    ]


@pytest.mark.parametrize("sudo_free", [True, False])
def test_the_clock_is_set_up_by_itself_where_sudo_asks_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sudo_free: bool
) -> None:
    """Else it waits for the button."""
    computer = TelescopeComputer(tmp_path)
    if sudo_free:
        (computer.home / "sudo-free").write_text("", encoding="utf-8")
    started: list[tuple[str, ...]] = []
    monkeypatch.setattr(SshTransport, "run_detached", lambda self, *words: started.append(words))

    _set_up(computer)

    clock = ".local/share/astrometrics-setup/pi_clock.sh"
    assert started == ([(clock, "auto", "chrony")] if sudo_free else [])


def _driver(computer: TelescopeComputer) -> StellarMateInterface:
    """Make the app's remote driver, whose commands run on the stand-in.

    Returns
    -------
    driver : `StellarMateInterface`
        The driver.
    """
    driver = StellarMateInterface.__new__(StellarMateInterface)
    driver.host_alias = "telescope"
    driver.run_remote_command = computer.run_remote_command  # type: ignore[method-assign]
    return driver


@pytest.mark.parametrize("sudo_free", [True, False])
def test_the_clock_command_is_given_where_sudo_asks(tmp_path: Path, sudo_free: bool) -> None:
    """It runs in a terminal on this computer."""
    computer = TelescopeComputer(tmp_path)
    if sudo_free:
        (computer.home / "sudo-free").write_text("", encoding="utf-8")
    context = _context()
    context.remote_transfer_driver = _driver(computer)

    command = computer_setup.setup_command(context)

    clock = ".local/share/astrometrics-setup/pi_clock.sh"
    assert command == (None if sudo_free else f"ssh -t -- telescope 'sh {clock} ask chrony'")


@pytest.mark.parametrize(
    ("said", "offered"),
    [
        ("user@telescope: Permission denied (publickey,password).", True),
        ("Host key verification failed.", True),
        ("ssh: connect to host telescope port 22: No route to host", False),
    ],
)
def test_the_access_command_is_given_until_this_computer_may_log_in(said: str, offered: bool) -> None:
    """Also in monitor mode; a computer that is off is not offered it."""

    def refused(script: str) -> str:
        """Fail as ssh does.

        Raises
        ------
        ExternalServiceError
            Always.
        """
        raise ExternalServiceError(f"SSH/Command Failed: {said}")

    driver = StellarMateInterface.__new__(StellarMateInterface)
    driver.host_alias = "telescope"
    driver.run_remote_command = refused  # type: ignore[method-assign]
    context = _context(may_command=False)
    context.remote_transfer_driver = driver

    command = computer_setup.setup_command(context)

    if offered:
        assert command is not None
        assert command.startswith("sh ") and command.endswith("telescope_access.sh telescope")
    else:
        assert command is None


def test_no_command_is_given_for_this_computer(tmp_path: Path) -> None:
    """Such as the simulator's."""
    computer = TelescopeComputer(tmp_path)
    driver = _driver(computer)
    driver.host_alias = "telescope.localhost"
    context = _context()
    context.remote_transfer_driver = driver

    assert computer_setup.setup_command(context) is None
    assert computer.commands == []
