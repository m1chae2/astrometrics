"""Purpose: Check when a start uses an earlier fit, and the background fit.

Description: No library is read: results files are written by hand.
"""

import json
from pathlib import Path

import pytest

from astrometricslib import AppConfiguration
from simulator.fit.refit import FitPlan, copy_for_next_fit, keep_next_fit, plan_fit
from simulator.fit.results import (
    RESULTS_FILE_NAME,
    SCHEMA_VERSION,
    mark_reused,
    stamp_equipment,
    stored_results,
)
from simulator.fit.run import with_recorded_cameras
from simulator.fit.saved import equipment_key
from simulator.real_folders import real_folders
from simulator.settings import SIMULATOR_INSTRUMENT_NAME

#: One value as the fit writes it.
VALUE = {
    "row": "noise",
    "device": "CCD Simulator",
    "property_name": "SIMULATOR_SETTINGS",
    "element": "SIM_NOISE",
    "value": 26.0,
    "applied": True,
}


def _write(folder: Path, **changes: object) -> Path:
    """Write a results file.

    Returns
    -------
    path : `pathlib.Path`
        The file.
    """
    folder.mkdir(parents=True, exist_ok=True)
    document = {
        "schema_version": SCHEMA_VERSION,
        "source_key": "data",
        "equipment_key": "gear",
        "values": [VALUE],
        **changes,
    }
    path = folder / RESULTS_FILE_NAME
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("source", "equipment", "plan"),
    [
        ("data", "gear", FitPlan.REUSE),
        ("new night", "gear", FitPlan.REUSE_AND_REFIT),
        ("data", "new camera", FitPlan.FIT),
    ],
)
def test_the_plan_follows_what_changed(tmp_path: Path, source: str, equipment: str, plan: FitPlan) -> None:
    """Nothing, the data, or the equipment."""
    _write(tmp_path)
    assert plan_fit(tmp_path, source, equipment) is plan


@pytest.mark.parametrize(
    "text",
    [
        None,
        "",
        '{"schema_version": 1, "values": [',
        json.dumps({"schema_version": SCHEMA_VERSION, "values": [VALUE]}),
        json.dumps({
            "schema_version": SCHEMA_VERSION,
            "source_key": "data",
            "equipment_key": "gear",
            "values": [{"applied": True, "value": 1}],
        }),
    ],
)
def test_a_missing_or_damaged_result_means_fitting(tmp_path: Path, text: str | None) -> None:
    """No stored file of any shape stops a start."""
    if text is not None:
        (tmp_path / RESULTS_FILE_NAME).write_text(text, encoding="utf-8")
    assert plan_fit(tmp_path, "data", "gear") is FitPlan.FIT


def test_a_reused_result_says_so(tmp_path: Path) -> None:
    """The file records that this start did not fit."""
    path = _write(tmp_path)
    mark_reused(path, stored_results(path))
    document = stored_results(path)
    assert document["reused"] is True
    assert document["reused_at"]


def test_the_background_fit_replaces_the_result_only_when_it_is_whole(tmp_path: Path) -> None:
    """A failed or half-written fit leaves the old values."""
    _write(tmp_path)
    (tmp_path / "next_fit").mkdir()
    (tmp_path / "next_fit" / RESULTS_FILE_NAME).write_text("{", encoding="utf-8")
    assert not keep_next_fit(tmp_path, "gear")
    assert stored_results(tmp_path / RESULTS_FILE_NAME)["source_key"] == "data"
    new = _write(tmp_path / "next_fit", source_key="new night", equipment_key=None)
    stamp_equipment(new, "gear")
    assert keep_next_fit(tmp_path, "gear")
    assert plan_fit(tmp_path, "new night", "gear") is FitPlan.REUSE


def test_the_second_copy_has_its_own_paths(tmp_path: Path) -> None:
    """The background fit reads databases that the session never writes."""
    for name in ("library/astrometrics.db", "library/frames/other.db", "wayfinding/wayfinding.db"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(name, encoding="utf-8")
    config = tmp_path / "astrometrics.config.toml"
    config.write_text(f'path = "{tmp_path / "library"}"\nother = "{tmp_path / "wayfinding"}"\n', "utf-8")
    second = copy_for_next_fit(tmp_path, config)
    folder = tmp_path / "next_fit"
    assert (folder / "library" / "astrometrics.db").is_file()
    assert (folder / "wayfinding" / "wayfinding.db").is_file()
    assert not (folder / "library" / "frames").exists()
    assert f'"{folder / "library"}"' in second.read_text(encoding="utf-8")


def test_only_equipment_settings_change_the_equipment_key(tmp_path: Path) -> None:
    """Another setting may change without a fit before the start."""
    config = tmp_path / "config" / "astrometrics" / "astrometrics.config.toml"
    config.parent.mkdir(parents=True)
    folders = real_folders({"XDG_CONFIG_HOME": str(tmp_path / "config"), "HOME": str(tmp_path)})

    def key(focal_length: int, theme: str) -> str:
        """Write the settings and give their equipment key.

        Returns
        -------
        key : `str`
            The key.
        """
        folders.config_file.parent.mkdir(parents=True, exist_ok=True)
        folders.config_file.write_text(
            f'["Observatory.Telescope"]\nfocal_length_mm = {focal_length}\n[App]\ntheme = "{theme}"\n',
            encoding="utf-8",
        )
        return equipment_key(folders)

    assert key(405, "dark") == key(405, "light")
    assert key(405, "dark") != key(300, "dark")


def test_the_fit_reads_the_nights_with_the_recorded_cameras() -> None:
    """The simulated camera's name goes, the user's own names stay."""
    configuration = AppConfiguration()
    settings = configuration.app_config
    section = "Observatory.Camera.Test camera"
    settings.add_section(section)
    settings.set(section, "name_aliases", f"ZWO CCD ASI533MM Pro, {SIMULATOR_INSTRUMENT_NAME}")
    assert with_recorded_cameras(configuration) is configuration
    assert settings.get(section, "name_aliases") == "ZWO CCD ASI533MM Pro"
