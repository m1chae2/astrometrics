"""Tests of finding the Siril, GraXpert and StarNet the user installed."""

import configparser
import contextlib
import sys
from pathlib import Path

import pytest

from astrometricslib._internal.drivers import installed_programs, program_setup
from astrometricslib._internal.drivers.siril.core import settings as siril_settings
from astrometricslib.foundation.config import AppConfiguration


class _Settings(AppConfiguration):
    """The settings, kept in memory."""

    def __init__(self, siril: str = "siril-cli", graxpert: str = "") -> None:
        """Set the two programs; nothing is read from disk."""
        self.app_config = configparser.RawConfigParser()
        self.app_config.read_dict({
            "Processing.Siril": {"siril_executable": siril},
            "Processing.GraXpert": {"graxpert_executable": graxpert},
        })
        self.saves = 0

    def write_lock(self) -> contextlib.AbstractContextManager:  # type: ignore[override]
        """Give a lock that does nothing.

        Returns
        -------
        lock : `contextlib.AbstractContextManager`
            It never waits.
        """
        return contextlib.nullcontext()

    def save_configuration(self) -> None:
        """Count the save."""
        self.saves += 1

    def get_value(self, section: str, key: str, fallback: object = None) -> object:  # type: ignore[override]
        """Read a value.

        Returns
        -------
        value : `object`
            As it is in the settings.
        """
        return self.app_config.get(section, key, fallback=fallback)

    @property
    def programs(self) -> tuple[str, str]:
        """The Siril and the GraXpert setting."""
        return (
            self.app_config["Processing.Siril"]["siril_executable"],
            self.app_config["Processing.GraXpert"]["graxpert_executable"],
        )


class _Computer:
    """A computer with Windows' list of programs and Siril's settings."""

    def __init__(self, folder: Path) -> None:
        """Start with nothing installed."""
        self.folder = folder
        self.registered: list[tuple[str, str, str]] = []
        self.siril_settings = folder / "siril"
        self.siril_settings.mkdir()

    def make(self, *parts: str) -> str:
        """Make a program file.

        Returns
        -------
        path : `str`
            Where it is.
        """
        path = self.folder.joinpath(*parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")
        return str(path)

    def install_siril(self, version: str) -> str:
        """Install Siril.

        Returns
        -------
        program : `str`
            Its command-line program.
        """
        program = self.make(f"Siril-{version}", "bin", "siril-cli.exe")
        folder = str(self.folder / f"Siril-{version}")
        self.registered.append((f"Siril version {version}", version, folder))
        return program

    def tell_siril(self, **tools: str) -> None:
        """Write tools into Siril's settings, as Siril does on Windows."""
        lines = [f"{key}={value.replace(chr(92), chr(92) * 2)}" for key, value in tools.items()]
        (self.siril_settings / "config.1.4.ini").write_text("\n".join(["[core]", *lines]), encoding="utf-8")


@pytest.fixture
def computer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Computer:
    """Give a Windows computer without any program.

    Returns
    -------
    computer : `_Computer`
        Its folder is a temporary one.
    """
    made = _Computer(tmp_path)
    monkeypatch.setattr(installed_programs, "on_windows", lambda: True)
    monkeypatch.setattr(installed_programs, "_registered_programs", lambda: iter(made.registered))
    monkeypatch.setattr(installed_programs.shutil, "which", lambda name: None)
    monkeypatch.setattr(siril_settings, "user_settings_folder", lambda siril: str(made.siril_settings))
    monkeypatch.setattr(program_setup, "data_directory", lambda: str(tmp_path / "data"))
    return made


def test_an_installed_siril_and_its_graxpert_are_used(computer: _Computer) -> None:
    """The first start needs nothing from the user."""
    siril = computer.install_siril("1.4.6")
    graxpert = computer.make("GraXpert", "GraXpert.exe")
    computer.tell_siril(graxpert_path=graxpert)
    settings = _Settings()
    assert installed_programs.use_installed_programs(settings) == ["Siril", "GraXpert"]
    assert settings.programs == (siril, graxpert)
    assert installed_programs.use_installed_programs(settings) == []
    assert settings.saves == 1


def test_the_newest_siril_is_used_and_an_old_one_never(computer: _Computer) -> None:
    """The pipeline's commands need Siril 1.4."""
    settings = _Settings()
    computer.install_siril("1.2.6")
    assert installed_programs.use_installed_programs(settings) == []
    computer.install_siril("1.4.9")
    newest = computer.install_siril("1.4.10")
    installed_programs.use_installed_programs(settings)
    assert settings.programs[0] == newest


def test_a_program_the_user_set_is_kept(computer: _Computer) -> None:
    """Only the app's own download gives way."""
    computer.install_siril("1.4.6")
    computer.tell_siril(graxpert_path=computer.make("GraXpert", "GraXpert.exe"))
    chosen = (computer.make("mine", "siril-cli.exe"), computer.make("mine", "GraXpert.exe"))
    settings = _Settings(*chosen)
    assert installed_programs.use_installed_programs(settings) == []
    assert settings.programs == chosen


def test_the_apps_own_download_gives_way(computer: _Computer) -> None:
    """Someone who installs Siril expects the app to use that one."""
    settings = _Settings(
        computer.make("data", "Siril", "1.4.5", "siril", "bin", "siril-cli.exe"),
        computer.make("data", "GraXpert", "3.0.2", "GraXpert.exe"),
    )
    assert installed_programs.use_installed_programs(settings) == []
    siril = computer.install_siril("1.4.6")
    graxpert = computer.make("GraXpert", "GraXpert.exe")
    computer.tell_siril(graxpert_path=graxpert)
    installed_programs.use_installed_programs(settings)
    assert settings.programs == (siril, graxpert)


def test_graxpert_turned_off_stays_off(computer: _Computer) -> None:
    """``off`` is a choice, and a blank setting is not."""
    computer.install_siril("1.4.6")
    computer.tell_siril(graxpert_path=computer.make("GraXpert", "GraXpert.exe"))
    settings = _Settings(graxpert="off")
    assert installed_programs.use_installed_programs(settings) == ["Siril"]
    assert settings.programs[1] == "off"
    assert settings.get_graxpert_executable() is None


def test_nothing_is_searched_on_linux(computer: _Computer, monkeypatch: pytest.MonkeyPatch) -> None:
    """There a blank GraXpert setting stays blank."""
    monkeypatch.setattr(installed_programs, "on_windows", lambda: False)
    computer.install_siril("1.4.6")
    settings = _Settings()
    assert installed_programs.use_installed_programs(settings) == []
    assert settings.programs == ("siril-cli", "")


def test_a_settings_file_that_cannot_be_written_does_not_stop_the_start(
    computer: _Computer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The programs are used all the same."""
    siril = computer.install_siril("1.4.6")
    settings = _Settings()

    def refuse() -> None:
        """Fail to save.

        Raises
        ------
        PermissionError
            Always.
        """
        raise PermissionError("read-only")

    monkeypatch.setattr(settings, "save_configuration", refuse)
    installed_programs.use_installed_programs(settings)
    assert settings.programs[0] == siril


def test_the_report_names_what_is_there(computer: _Computer) -> None:
    """StarNet comes from Siril's settings only."""
    siril = computer.install_siril("1.4.6")
    starnet = computer.make("StarNet2", "bin", "starnet2.exe")
    computer.tell_siril(starnet_exe=starnet)
    report = installed_programs.read_outside_programs(_Settings(siril))
    assert [(program.name, program.path, program.is_found) for program in report] == [
        ("Siril", siril, True),
        ("GraXpert", "", False),
        ("StarNet", starnet, True),
    ]
    assert all(program.download_url.startswith("https://") for program in report)


@pytest.mark.skipif(sys.platform != "win32", reason="Reads the Windows registry.")
def test_the_registry_of_this_computer_can_be_read() -> None:
    """Every Windows has some registered program with a folder or none."""
    for name, _version, folder in installed_programs._registered_programs():
        assert name and folder
