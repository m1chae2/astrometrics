"""Purpose: Test the launcher that starts the app's backend on Windows.

Description: Small Python programs take the place of the backend, of WSL and
of the backend with no telescope. So the tests run on both systems and never
start WSL. Every test has a settings folder of its own. The setup is in
``build/windows/setup_simulator.ps1``.
"""

import json
import os
import shutil
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.public_interface import (
    LAUNCHER_VARIABLE,
    MISSING_PROGRAMS_VARIABLE,
    REAL,
    RESTART_EXIT_CODE,
    SETUP_COMMAND_VARIABLE,
    SIMULATED,
    SourceChoice,
    read_choice,
    write_choice,
)
from simulator import connection_guard, launch, observatory, windows_launch
from simulator.windows_launch import WindowsLauncher, read_wsl_distribution

#: Notes its name, options and environment, then ends with the next exit code
#: of its name's list. It waits for its input to close when the code is "wait".
PROGRAM = f"""
import json, os, pathlib, sys
folder, name = pathlib.Path(sys.argv[1]), sys.argv[2]
notes = folder / "runs.json"
runs = json.loads(notes.read_text()) if notes.exists() else []
variables = {{key: os.environ.get(key) for key in ({LAUNCHER_VARIABLE!r}, {MISSING_PROGRAMS_VARIABLE!r})}}
runs.append([name, sys.argv[3:], variables])
notes.write_text(json.dumps(runs))
codes = json.loads((folder / (name + ".json")).read_text())
code = codes[min(sum(run[0] == name for run in runs), len(codes)) - 1]
if code == "real":
    pathlib.Path(os.environ["CHOICE"]).write_text(json.dumps({{"source": "real"}}))
    code = {RESTART_EXIT_CODE}
if code == "simulated":
    pathlib.Path(os.environ["CHOICE"]).write_text(json.dumps({{"source": "simulated"}}))
    code = {RESTART_EXIT_CODE}
sys.exit(code)
"""


class Rig:
    """A settings folder and the stand-in programs."""

    def __init__(self, folder: Path, source: str, answers: bool = True, **codes: list[int | str]) -> None:
        """Save the choice and what each stand-in ends with, run by run."""
        self.folder = folder
        environ = {
            "XDG_CONFIG_HOME": str(folder / "config"),
            "CHOICE": str(folder / "config" / "astrometrics" / "observatory_source.json"),
            "SYSTEMROOT": r"C:\Windows",
        }
        write_choice(SourceChoice(source), environ)
        for name in ("backend", "wsl", "offline"):
            (folder / f"{name}.json").write_text(json.dumps(codes.get(name, [0])))
        script = folder / "program.py"
        script.write_text(PROGRAM)
        self.launcher = WindowsLauncher(environ=environ, port=59998, ready_check=lambda port: answers)
        command = [sys.executable, str(script), str(folder)]
        self.launcher.backend_command = [*command, "backend"]
        self.launcher.wsl_program = [*command, "wsl"]
        self.launcher.offline_command = [*command, "offline"]

    def set_up_wsl(self) -> None:
        """Leave the note of the setup script, as PowerShell may write it."""
        note = self.folder / "config" / "astrometrics" / windows_launch.WSL_NOTE_FILE_NAME
        note.write_text(json.dumps({"distribution": "Ubuntu-26.04"}), encoding="utf-8-sig")

    def runs(self) -> list[list]:
        """Give the name, options and variables of each program that ran.

        Returns
        -------
        runs : `list` [`list`]
            One entry per start, in order.
        """
        return json.loads((self.folder / "runs.json").read_text())


def test_real_runs_the_windows_backend_and_never_wsl(tmp_path: Path) -> None:
    """Without the setup the backend is told that WSL is missing."""
    rig = Rig(tmp_path, REAL, backend=[3])
    assert rig.launcher.run() == 3
    [[name, _options, variables]] = rig.runs()
    assert name == "backend"
    assert variables == {LAUNCHER_VARIABLE: "1", MISSING_PROGRAMS_VARIABLE: "WSL"}


def test_the_source_switches_in_both_directions(tmp_path: Path) -> None:
    """Real, then the simulator in WSL, then Real again."""
    rig = Rig(tmp_path, REAL, backend=["simulated", 0], wsl=[RESTART_EXIT_CODE])
    rig.set_up_wsl()
    assert rig.launcher.run() == 0
    assert [run[0] for run in rig.runs()] == ["backend", "wsl", "backend"]
    assert not rig.runs()[0][2][MISSING_PROGRAMS_VARIABLE]
    assert read_choice(rig.launcher.environ).source == REAL


def test_the_simulator_runs_from_this_folder_in_the_named_distribution(tmp_path: Path) -> None:
    """The command names the distribution, the folder and the port."""
    rig = Rig(tmp_path, SIMULATED)
    rig.set_up_wsl()
    assert rig.launcher.run() == 0
    options = rig.runs()[0][1]
    assert options[:4] == ["--distribution", "Ubuntu-26.04", "--cd", str(windows_launch.REPOSITORY)]
    assert options[4:] == ["--exec", "bash", "simulator/run_in_wsl.sh", "--port", "59998"]


@pytest.mark.parametrize(
    ("code", "text"), [(73, "already running"), (78, "Set it up again"), (1, "exit code 1")]
)
def test_a_simulator_that_does_not_start_leaves_no_telescope(tmp_path: Path, code: int, text: str) -> None:
    """It never falls back to the real telescope."""
    rig = Rig(tmp_path, SIMULATED, answers=False, wsl=[code])
    rig.set_up_wsl()
    assert rig.launcher.run() == 0
    assert [run[0] for run in rig.runs()] == ["wsl", "offline"]
    assert text in rig.runs()[1][1][0]


def test_simulated_without_the_setup_leaves_no_telescope(tmp_path: Path) -> None:
    """The user can then go back to Real."""
    rig = Rig(tmp_path, SIMULATED, offline=["real"])
    assert rig.launcher.run() == 0
    assert [run[0] for run in rig.runs()] == ["offline", "backend"]


def test_a_missing_wsl_program_leaves_no_telescope(tmp_path: Path) -> None:
    """WSL may have been removed after the setup."""
    rig = Rig(tmp_path, SIMULATED)
    rig.set_up_wsl()
    rig.launcher.wsl_program = [str(tmp_path / "no_such_program")]
    assert rig.launcher.run() == 0
    assert [run[0] for run in rig.runs()] == ["offline"]


@pytest.mark.parametrize("text", ["", "[]", "{}", '{"distribution": ""}', '{"distribution": 5}'])
def test_a_damaged_note_counts_as_no_setup(tmp_path: Path, text: str) -> None:
    """Only a distribution's name counts."""
    environ = {"XDG_CONFIG_HOME": str(tmp_path)}
    (tmp_path / "astrometrics").mkdir()
    (tmp_path / "astrometrics" / windows_launch.WSL_NOTE_FILE_NAME).write_text(text)
    assert read_wsl_distribution(environ) is None


def test_the_repeated_exit_code_matches_the_launcher() -> None:
    """The light launcher repeats this code to avoid a slow import."""
    assert windows_launch.LOCKED_EXIT_CODE == launch.LOCKED_EXIT_CODE


def test_the_world_with_no_telescope_works_on_this_system(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The settings can be read, and the real ``ssh`` cannot be found."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    root = tmp_path / "simulator"

    settings = tomllib.loads(observatory.prepare_offline_world(root).read_text(encoding="utf-8"))

    assert Path(settings["Image Library"]["path"]) == root / "library"
    found = shutil.which("ssh", path=observatory.offline_environment(root)["PATH"])
    assert found is None or Path(found).is_relative_to(root)


def test_no_telescope_on_windows_leaves_the_way_back_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Missing Linux programs would switch off the Real button."""
    monkeypatch.setattr(launch.sys, "platform", "win32")
    world = launch.World(tmp_path, launch.NO_TELESCOPE, tmp_path / "settings.toml", {}, error="WSL is off")
    environment = launch.world_environment({}, world, {"XDG_CONFIG_HOME": str(tmp_path)})
    assert not environment[MISSING_PROGRAMS_VARIABLE]
    assert environment[launch.LAUNCH_ERROR_VARIABLE] == "WSL is off"


def test_the_guard_on_windows_lists_only_what_leaves_this_computer(monkeypatch: pytest.MonkeyPatch) -> None:
    """A phone that calls in, and this computer itself, are let through."""

    def connection(local_port: int, address: str | None) -> SimpleNamespace:
        """Make one connection as `psutil` describes it.

        Returns
        -------
        connection : `types.SimpleNamespace`
            The connection; a listener has no peer.
        """
        peer = SimpleNamespace(ip=address, port=443) if address else ()
        return SimpleNamespace(
            laddr=SimpleNamespace(ip="192.0.2.2", port=local_port), raddr=peer, status="UP"
        )

    found = [connection(5000, None), connection(5000, "192.0.2.7"), connection(6000, "127.0.0.1")]
    process = SimpleNamespace(pid=7, children=lambda recursive: [], net_connections=lambda kind: found)
    monkeypatch.setattr(connection_guard.sys, "platform", "win32")
    monkeypatch.setattr(connection_guard.psutil, "Process", lambda pid: process)
    assert connection_guard.non_loopback_connections(7, listen_port=5000) == []

    found.append(connection(6001, "192.0.2.1"))
    [line] = connection_guard.non_loopback_connections(7, listen_port=5000)
    assert "192.0.2.1:443" in line


def test_the_backend_is_told_how_to_set_the_simulator_up(tmp_path: Path) -> None:
    """Settings runs the command, so its script must be there."""
    command = json.loads(WindowsLauncher({}).environ[SETUP_COMMAND_VARIABLE])
    assert command[0] == "powershell.exe"
    assert Path(command[-1]).name == "setup_simulator.ps1" and Path(command[-1]).is_file()


def test_the_backend_in_wsl_gets_the_token_of_the_app(tmp_path: Path) -> None:
    """The installed app makes the token, and WSL passes on only named ones."""
    show = "import os, sys; sys.exit(9 if os.environ['WSLENV'] == 'MINE:ASTROMETRICS_SESSION_TOKEN' else 1)"
    launcher = WindowsLauncher({**os.environ, "WSLENV": "MINE"}, ready_check=lambda port: False)
    launcher.wsl_program = [sys.executable, "-c", show]
    assert launcher._run_in_wsl("Ubuntu") == (False, 9)


def test_the_installed_launcher_starts_the_programs_beside_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """The installed app has no Python to run a module with."""
    monkeypatch.setattr(windows_launch, "IS_INSTALLED", True)
    monkeypatch.setattr(windows_launch.sys, "executable", str(Path("app") / "launcher.exe"))
    launcher = WindowsLauncher({})
    assert launcher.backend_command == [str(Path("app") / "backend.exe")]
    assert launcher.offline_command == [str(Path("app") / "launcher.exe"), "--no-telescope-because"]
    assert "PYTHONPATH" not in launcher.environ
