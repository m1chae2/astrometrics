"""Tests of the first settings file of the installed Windows app."""

import shutil
from pathlib import Path

import pytest

import astrometricslib
from astrometricslib.foundation import config as config_module
from astrometricslib.foundation.config import AppConfiguration

TEMPLATE = Path(astrometricslib.__file__).parent / "astrometrics.config.example.toml"


@pytest.fixture
def settings_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Pretend to be the installed app, before its first start.

    Returns
    -------
    path : `pathlib.Path`
        Where the settings file will be.
    """
    path = tmp_path / "config" / "astrometrics.config.toml"
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    shutil.copyfile(TEMPLATE, bundle / TEMPLATE.name)
    monkeypatch.setattr(config_module.sys, "_MEIPASS", str(bundle), raising=False)
    monkeypatch.setattr(config_module, "on_windows", lambda: True)
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: path)
    return path


def test_the_first_start_gets_the_camera_profiles(settings_file: Path) -> None:
    """Without the general profile the app cannot show its cameras."""
    settings = AppConfiguration()
    fallbacks = [
        name
        for name in settings.app_config.sections()
        if settings.app_config[name].get("is_generic_fallback") == "true"
    ]
    assert len(fallbacks) == 1


def test_a_settings_file_that_is_there_is_kept(settings_file: Path) -> None:
    """An update never replaces the user's settings."""
    settings_file.parent.mkdir()
    settings_file.write_text('["Image Library"]\npath = "mine"\n', encoding="utf-8")
    assert AppConfiguration().app_config["Image Library"]["path"] == "mine"


def test_linux_makes_its_settings_as_before(settings_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """There the file starts with the defaults in the code."""
    monkeypatch.setattr(config_module, "on_windows", lambda: False)
    settings = AppConfiguration()
    assert not [name for name in settings.app_config.sections() if name.startswith("Observatory.Camera.")]
