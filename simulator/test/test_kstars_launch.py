"""Purpose: Test when the simulator opens KStars, with no KStars at hand.

Description: ``test_kstars_live.py`` runs the real program.
"""

import logging
from pathlib import Path

import pytest

from simulator import kstars_launch
from simulator.observatory import SimulatedObservatory, SimulationKind


@pytest.fixture
def ready(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Pretend that everything KStars needs is there.

    Returns
    -------
    installation : `pathlib.Path`
        The made-up Flatpak installation.
    """
    installation = tmp_path / "flatpak"
    (installation / "app" / kstars_launch.APPLICATION).mkdir(parents=True)
    monkeypatch.setattr(kstars_launch, "FLATPAK_FOLDERS", (installation,))
    monkeypatch.setattr(kstars_launch.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(kstars_launch, "kstars_is_open", lambda: False)
    return installation


def test_kstars_can_run_unless_something_is_missing(ready: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each reason stops it by itself."""
    assert kstars_launch.why_not({}) is None
    assert "off" in (kstars_launch.why_not({kstars_launch.KSTARS_VARIABLE: "off"}) or "")
    monkeypatch.setattr(kstars_launch, "kstars_is_open", lambda: True)
    assert "open already" in (kstars_launch.why_not({}) or "")
    monkeypatch.setattr(kstars_launch, "FLATPAK_FOLDERS", (ready / "none",))
    assert "not installed" in (kstars_launch.why_not({}) or "")
    monkeypatch.setattr(kstars_launch.shutil, "which", lambda name: None)
    assert "xvfb-run" in (kstars_launch.why_not({}) or "")


def test_it_runs_hidden_and_keeps_its_scripts_inside(tmp_path: Path) -> None:
    """No window, no right to run programs outside, and none of the files."""
    command = kstars_launch.kstars_command(tmp_path)

    assert command[0] == "xvfb-run"
    assert command[-1] == "unset FLATPAK_ID; exec kstars"
    assert not any("org.freedesktop.Flatpak" in word for word in command)
    assert "--nofilesystem=host" in command


def test_the_installation_is_found_from_another_home_folder(ready: Path, tmp_path: Path) -> None:
    """Flatpak looks for the user's programs below ``HOME``."""
    variables = kstars_launch.kstars_environment(tmp_path, {"DBUS_SESSION_BUS_ADDRESS": "unix:path=/x"})

    assert variables == {
        "HOME": str(tmp_path),
        "DBUS_SESSION_BUS_ADDRESS": "unix:path=/x",
        "FLATPAK_USER_DIR": str(ready),
    }


def test_a_closed_kstars_is_not_opened_by_asking(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The bus opens it for any question to KStars itself."""
    asked: list[list[str]] = []

    def run(command: list[str], **_options: object) -> object:
        """Note the question, and say that nobody has the name.

        Returns
        -------
        reply : `object`
            Like a finished ``busctl``.
        """
        asked.append(command)
        return type("Reply", (), {"returncode": 0, "stdout": "b false\n"})()

    monkeypatch.setattr(kstars_launch.subprocess, "run", run)

    assert kstars_launch.is_on_bus({}) is False
    assert [command[3] for command in asked] == ["org.freedesktop.DBus"]


def test_the_simulator_goes_on_without_kstars(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Only the log says so."""
    observatory = SimulatedObservatory(tmp_path, SimulationKind.SIMULATED_SKY, 5001, 5002, kstars=True)
    monkeypatch.setattr(kstars_launch, "why_not", lambda: "the Flatpak KStars is not installed")

    with caplog.at_level(logging.WARNING):
        reason = observatory._start_kstars()

    assert reason == "the Flatpak KStars is not installed"
    assert observatory.notes == []
    assert observatory._processes == {}


def test_kstars_does_not_start_with_another_telescopes_port(
    ready: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nobody listens on the ports of this simulator, so none is right."""
    observatory = SimulatedObservatory(tmp_path, SimulationKind.SIMULATED_SKY, 5001, 5002, kstars=True)
    observatory.kstars_home = tmp_path / "home"
    monkeypatch.setattr(kstars_launch, "why_not", lambda: None)
    monkeypatch.setattr(kstars_launch, "make_first_files", lambda *_: True)
    monkeypatch.setattr("simulator.observatory.is_listening", lambda _port: False)
    monkeypatch.setattr("simulator.ekos_options.write_setup", lambda *_: None)
    seen: list[set[int]] = []
    monkeypatch.setattr(
        "simulator.ekos_options.wrong_ports", lambda _folder, allowed: seen.append(allowed) or ["INDI"]
    )
    monkeypatch.setattr(observatory, "_launch_kstars", lambda: pytest.fail("KStars was started"))

    assert "another telescope" in (observatory._start_kstars() or "")
    assert seen == [set()]


def test_kstars_does_not_run_in_the_repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Its crash reporter leaves a folder where it is started."""
    observatory = SimulatedObservatory(tmp_path, SimulationKind.SIMULATED_SKY, 5001, 5002, kstars=True)
    started: list[Path] = []

    def start(_command: list[str], *, cwd: Path, **_options: object) -> object:
        """Note the working directory.

        Returns
        -------
        process : `object`
            Nothing that runs.
        """
        started.append(Path(cwd))
        return object()

    monkeypatch.setattr("simulator.observatory.subprocess.Popen", start)

    observatory._launch_kstars()

    assert started == [tmp_path]
