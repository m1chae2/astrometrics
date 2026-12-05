"""Purpose: Unit tests for equipment_activation.

Description: Verifies that making an observatory configuration active
checks it against the resolved catalog before recording, that the active
configuration is found or created, and that the active telescope's safety
limits are saved where the reader looks. It uses a real `AppConfiguration`
backed by a temporary config file (real parsing, not a mock), mirroring
`data_access/test/test_equipment_catalog_reader.py`'s isolation pattern.
"""

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from astrometricslib import AppConfiguration, Camera, ObservatoryConfiguration, Telescope
from astrometricslib._internal.frames import resolve_camera_profile
from astrometricslib.exceptions import InvalidArgumentError
from wayfindinglib.data_access.equipment_catalog_reader import (
    get_active_camera_id,
    get_active_telescope_id,
    get_equipment_catalog,
    list_telescopes,
)
from wayfindinglib.data_access.equipment_catalog_writer import build_telescope_limits_update
from wayfindinglib.tasks.control_tasks.equipment_activation import (
    get_active_configuration,
    get_equipment_configuration,
    list_camera_noise,
    list_camera_profiles,
    live_configuration,
    set_active_configuration,
    set_pointing_limits,
)
from wayfindinglib.test.camera_profile_support import library_with_camera_profiles


@pytest.fixture
def app_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AppConfiguration:
    """Build a real AppConfiguration backed by an isolated temp config file.

    Returns
    -------
    config : `AppConfiguration`
        A fresh, isolated configuration instance.
    """
    config_path = tmp_path / "astrometrics.config.toml"
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: config_path)
    return AppConfiguration()


RIG_SETTINGS = {
    "Observatory.Telescope": {"models": "Rig A, Rig B"},
    "Observatory.Telescope.Rig A": {"focal_length_mm": "450.0", "focal_ratio": "6.0"},
    "Observatory.Telescope.Rig B": {"focal_length_mm": "135.0"},
    "Observatory.Camera": {"models": "ASI2600MM, Guide Cam"},
    "Observatory.Camera.ASI2600MM": {
        "pixel_size_μm": "3.76",
        "sensor_width_px": "6248",
        "sensor_height_px": "4176",
    },
    "Observatory.Camera.Guide Cam": {
        "pixel_size_um": "2.9",
        "sensor_width_px": "1936",
        "sensor_height_px": "1096",
    },
}
"""Two telescopes and two cameras, with no setups."""


def _configuration(
    telescope: str = "Rig B", camera: str = "ASI2600MM", **fields: Any
) -> ObservatoryConfiguration:
    """Build a stored-looking configuration of the rig's equipment.

    Parameters
    ----------
    telescope : `str`, optional
        The telescope's name.
    camera : `str`, optional
        The camera's name.
    **fields
        Other fields of the configuration.

    Returns
    -------
    configuration : `ObservatoryConfiguration`
        A configuration with id ``rig-1`` unless `fields` say otherwise.
    """
    return ObservatoryConfiguration(
        id=fields.pop("id", "rig-1"),
        telescope=Telescope(id=telescope, name=telescope, focal_length_mm=135.0),
        camera=Camera(id=camera, name=camera, pixel_size_um=3.76, sensor_width_px=10, sensor_height_px=10),
        **fields,
    )


def test_set_active_configuration_saves_its_equipment(app_config: AppConfiguration) -> None:
    """Its telescope, camera and guide camera become active, with its id."""
    app_config.update_config(RIG_SETTINGS)
    guide = Camera(
        id="Guide Cam", name="Guide Cam", pixel_size_um=2.9, sensor_width_px=10, sensor_height_px=10
    )
    astrometrics = MagicMock()
    set_active_configuration(app_config, _configuration(guide_camera=guide), astrometrics)
    assert get_active_telescope_id(app_config) == "Rig B"
    assert get_active_camera_id(app_config) == "ASI2600MM"
    assert get_equipment_catalog(app_config).active_guide_camera().name == "Guide Cam"
    astrometrics.observatories.configurations.set_default.assert_called_once()
    assert astrometrics.observatories.configurations.set_default.call_args.args[0].id == "rig-1"
    live = live_configuration(app_config)
    assert live is not None and live.telescope.id == "Rig B" and live.guide_camera.name == "Guide Cam"


@pytest.mark.parametrize(
    "configuration",
    [
        _configuration(telescope="No Such Rig"),
        _configuration(camera="No Such Camera"),
        _configuration(id=""),
    ],
)
def test_set_active_configuration_refuses_what_the_settings_lack(
    app_config: AppConfiguration, configuration: ObservatoryConfiguration
) -> None:
    """Unlisted equipment, or an unstored configuration, saves nothing."""
    app_config.update_config(RIG_SETTINGS)
    astrometrics = MagicMock()
    with pytest.raises(InvalidArgumentError):
        set_active_configuration(app_config, configuration, astrometrics)
    assert get_active_telescope_id(app_config) is None
    astrometrics.observatories.configurations.set_default.assert_not_called()


def test_set_active_configuration_saves_nothing_when_the_default_is_refused(
    app_config: AppConfiguration,
) -> None:
    """A configuration the library does not store changes no setting."""
    app_config.update_config(RIG_SETTINGS)
    astrometrics = MagicMock()
    astrometrics.observatories.configurations.set_default.side_effect = InvalidArgumentError("not stored")
    with pytest.raises(InvalidArgumentError):
        set_active_configuration(app_config, _configuration(), astrometrics)
    assert get_active_telescope_id(app_config) is None


def test_get_active_configuration_is_the_default_configuration(app_config: AppConfiguration) -> None:
    """The default configuration is the active one."""
    app_config.update_config(RIG_SETTINGS)
    astrometrics = MagicMock()
    default = _configuration(telescope="Rig B")
    astrometrics.observatories.configurations.get_default.return_value = default
    assert get_active_configuration(app_config, astrometrics) == default
    astrometrics.observatories.configurations.create.assert_not_called()


def test_get_active_configuration_creates_and_records_one_when_there_is_no_default(
    app_config: AppConfiguration,
) -> None:
    """With no default, the equipment in use is stored and made the default."""
    app_config.update_config(RIG_SETTINGS)
    app_config.update_config({
        "Observatory.Telescope": {"active_telescope": "Rig A"},
        "Observatory.Camera": {"default_primary_camera": "ASI2600MM"},
    })
    configurations = MagicMock()
    configurations.get_default.return_value = None
    configurations.query.return_value = []
    configurations.create.side_effect = lambda configuration: configuration.model_copy(
        update={"id": "new-1", "revision": 1}
    )
    astrometrics = MagicMock()
    astrometrics.observatories.configurations = configurations
    created = get_active_configuration(app_config, astrometrics)
    assert created is not None and created.id == "new-1" and created.telescope.id == "Rig A"
    configurations.set_default.assert_called_once_with(created)
    configurations.query.return_value = [created]
    configurations.create.reset_mock()
    assert get_active_configuration(app_config, astrometrics) == created
    configurations.create.assert_not_called()


def test_list_camera_profiles_returns_configured_cameras_as_dicts(app_config: AppConfiguration) -> None:
    """Verify every configured camera is returned as a serialized dict."""
    app_config.update_config({
        "Observatory.Camera": {"models": "ASI2600MM"},
        "Observatory.Camera.ASI2600MM": {
            "pixel_size_μm": "3.76",
            "sensor_width_px": "6248",
            "sensor_height_px": "4176",
        },
    })
    profiles = list_camera_profiles(app_config, library_with_camera_profiles(app_config))
    assert len(profiles) == 1
    assert profiles[0]["name"] == "ASI2600MM"


def test_get_equipment_configuration_returns_none_without_active_camera(app_config: AppConfiguration) -> None:
    """Verify no active camera configured yields None rather than raising."""
    app_config.update_config({"Observatory.Telescope": {"focal_length_mm": "450.0", "focal_ratio": "6.0"}})
    assert get_equipment_configuration(app_config) is None


def test_get_equipment_configuration_reports_fov_geometry_for_active_rig(
    app_config: AppConfiguration,
) -> None:
    """Verify the active telescope+camera pairing reports FOV geometry.

    With no telescope ``models`` list, the catalog builds its one
    telescope from the flat `[Observatory.Telescope]` section.
    """
    app_config.update_config({
        "Observatory.Telescope": {"focal_length_mm": "450.0", "focal_ratio": "6.0"},
        "Observatory.Camera": {"models": "ASI2600MM", "default_primary_camera": "ASI2600MM"},
        "Observatory.Camera.ASI2600MM": {
            "pixel_size_μm": "3.76",
            "sensor_width_px": "6248",
            "sensor_height_px": "4176",
        },
    })
    configuration = get_equipment_configuration(app_config)
    assert configuration is not None
    assert configuration["camera"] == {
        "name": "ASI2600MM",
        "pixelSizeUm": 3.76,
        "sensorWidthPx": 6248,
        "sensorHeightPx": 4176,
    }
    assert configuration["telescope"] == {"name": "Apertura 75Q", "focalLengthMm": 450.0, "focalRatio": 6.0}
    assert configuration["plateScaleArcsecPerPx"] == pytest.approx(206.265 * 3.76 / 450.0, abs=1e-4)
    assert configuration["fovWidthDeg"] == pytest.approx(206.265 * 3.76 / 450.0 * 6248 / 3600.0, abs=1e-5)


@pytest.fixture
def limits_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AppConfiguration:
    """Build a fresh `AppConfiguration` saved to a per-test temp file.

    The path is set through ``ASTROMETRICS_CONFIG_PATH`` and the file lookup,
    so saving really writes the temp file and can never reach the user's
    config. The configuration starts without any telescope section.

    Returns
    -------
    config : `AppConfiguration`
        A fresh configuration saved to the temp file.
    """
    config_path = tmp_path / "astrometrics.config.toml"
    monkeypatch.setenv("ASTROMETRICS_CONFIG_PATH", str(config_path))
    # The test session patches the file lookup; patch it for this test too.
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: config_path)
    config = AppConfiguration()
    assert Path(config.config_file_path or config._find_config_file()) == config_path
    return config


def _seed_rig(config: AppConfiguration, own_section: bool = True) -> None:
    """Add telescope "Rig A", with or without its own section.

    The change is saved to the temp config file.
    """
    base = {"models": "Rig A", "focal_length_mm": "300.0"}
    sections: dict[str, dict[str, str]] = {"Observatory.Telescope": base}
    if own_section:
        sections["Observatory.Telescope.Rig A"] = {
            "focal_length_mm": "450.0",
            "focal_ratio": "6.0",
            "min_altitude_deg": "20.0",
        }
    config.update_config(sections)


def _config_path(config: AppConfiguration) -> Path:
    """Return the file a configuration saves to.

    Returns
    -------
    path : `Path`
        The config file path.
    """
    return Path(config.config_file_path or config._find_config_file())


def _reloaded() -> AppConfiguration:
    """Read the config file from disk into a new `AppConfiguration`.

    Returns
    -------
    config : `AppConfiguration`
        A new configuration loaded from the file.
    """
    return AppConfiguration()


def test_limits_written_only_to_the_resolved_section(limits_config: AppConfiguration) -> None:
    """Limits land in the named section, and the file on disk changes."""
    _seed_rig(limits_config)
    path = _config_path(limits_config)
    before = path.read_text()
    set_pointing_limits(limits_config, {"min_altitude_deg": 30.0, "max_altitude_deg": 80.0})
    assert path.read_text() != before
    saved = _reloaded().app_config
    assert saved["Observatory.Telescope.Rig A"]["min_altitude_deg"] == "30.0"
    assert saved["Observatory.Telescope.Rig A"]["max_altitude_deg"] == "80.0"
    assert "min_altitude_deg" not in saved["Observatory.Telescope"]


def test_limits_never_create_a_section(limits_config: AppConfiguration) -> None:
    """No new section appears when limits are saved."""
    _seed_rig(limits_config)
    sections_before = set(_reloaded().app_config.sections())
    set_pointing_limits(limits_config, {"hour_angle_limits_enabled": True})
    assert set(_reloaded().app_config.sections()) == sections_before


def test_limits_fall_back_to_base_section_when_named_one_is_absent(limits_config: AppConfiguration) -> None:
    """With no per-name section, the base section receives the limits."""
    _seed_rig(limits_config, own_section=False)
    sections_before = set(limits_config.app_config.sections())
    set_pointing_limits(limits_config, {"min_altitude_deg": 25.0})
    assert _reloaded().app_config["Observatory.Telescope"]["min_altitude_deg"] == "25.0"
    assert set(_reloaded().app_config.sections()) == sections_before


def test_limits_refused_when_no_section_resolves(
    limits_config: AppConfiguration, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When no section resolves, the writer refuses and saves nothing."""
    _seed_rig(limits_config)
    monkeypatch.setattr(limits_config, "get_telescope_limits_section", lambda name: None)
    path = _config_path(limits_config)
    before = path.read_text()
    sections_before = set(limits_config.app_config.sections())
    with pytest.raises(InvalidArgumentError, match="never created"):
        set_pointing_limits(limits_config, {"min_altitude_deg": 25.0})
    assert path.read_text() == before
    assert set(limits_config.app_config.sections()) == sections_before


def test_limits_for_an_unknown_telescope_are_refused(limits_config: AppConfiguration) -> None:
    """An unknown telescope is refused; with none active, nothing is set."""
    with pytest.raises(ValueError, match="not a known telescope"):
        build_telescope_limits_update(limits_config, "Rig A", {"min_altitude_deg": 25.0})
    with pytest.raises(InvalidArgumentError, match="No telescope is active"):
        set_pointing_limits(limits_config, {"min_altitude_deg": 25.0})


def test_list_telescopes_still_returns_the_telescope_with_new_limits(limits_config: AppConfiguration) -> None:
    """After saving, the catalog still lists the rig with the new limits."""
    _seed_rig(limits_config)
    set_pointing_limits(
        limits_config,
        {"altitude_limits_enabled": False, "min_altitude_deg": 35.0, "max_hour_angle_hours": 3.5},
    )
    telescopes = list_telescopes(_reloaded())
    assert [telescope.id for telescope in telescopes] == ["Rig A"]
    assert telescopes[0].min_altitude_deg == pytest.approx(35.0)
    assert telescopes[0].altitude_limits_enabled is False
    assert telescopes[0].max_hour_angle_hours == pytest.approx(3.5)
    assert telescopes[0].focal_length_mm == pytest.approx(450.0)


@pytest.mark.parametrize(
    "limits",
    [
        {"min_altitude_deg": 70.0, "max_altitude_deg": 60.0},
        {"max_hour_angle_hours": 0.0},
        {"min_altitude_deg": 120.0},
        {"focal_length_mm": 10.0},
    ],
)
def test_invalid_limits_are_refused_and_nothing_is_saved(
    limits_config: AppConfiguration, limits: dict[str, float]
) -> None:
    """Bad limits raise `InvalidArgumentError` and leave the file untouched."""
    _seed_rig(limits_config)
    path = _config_path(limits_config)
    before = path.read_text()
    with pytest.raises(InvalidArgumentError):
        set_pointing_limits(limits_config, limits)
    assert path.read_text() == before


def test_limits_use_the_temp_config_path_only(limits_config: AppConfiguration, tmp_path: Path) -> None:
    """The configuration points at the per-test file, not the user's."""
    path = _config_path(limits_config)
    assert path.parent == tmp_path
    assert ".config/astrometrics" not in str(path)


SHIPPED_CONFIG_PATH = (
    Path(__file__).resolve().parents[4] / "astrometricslib" / "astrometrics.config.example.toml"
)


@pytest.fixture
def shipped_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AppConfiguration:
    """Build a configuration from a temporary copy of the shipped example file.

    Returns
    -------
    config : `AppConfiguration`
        A configuration holding the shipped camera profiles, with the file
        in a temporary folder so the real configuration is never touched.
    """
    config_path = tmp_path / "astrometrics.config.toml"
    config_path.write_text(SHIPPED_CONFIG_PATH.read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: config_path)
    return AppConfiguration()


def test_camera_noise_reports_the_measured_setting_with_its_status_word(
    shipped_config: AppConfiguration,
) -> None:
    """The shipped ASI533 entry is measured, with its numbers and source."""
    (setting,) = list_camera_noise(library_with_camera_profiles(shipped_config), "ZWO ASI533MM Pro")
    assert (setting.gain, setting.offset, setting.binning) == (0, 10, "1x1")
    assert setting.status == "measured"
    assert setting.temperature_c == pytest.approx(-10.0)
    assert setting.gain_e_per_adu.value == pytest.approx(0.783)
    assert setting.gain_e_per_adu.status == "measured"
    assert setting.read_noise.value == pytest.approx(3.8)
    assert "bias-frame pairs" in setting.read_noise.source


def test_camera_noise_status_is_partly_measured_when_only_one_number_is(
    shipped_config: AppConfiguration,
) -> None:
    """A measured gain with a datasheet read noise is partly measured."""
    from astrometricslib.models.camera_profile import (
        CameraProfile,
        ProvenancedValue,
        SensorSettingNoise,
        ValueProvenance,
    )

    entry = SensorSettingNoise(
        gain="100",
        gain_e_per_adu=ProvenancedValue(
            value=0.9, provenance=ValueProvenance(kind="measured", source="flats")
        ),
        read_noise_e=ProvenancedValue(
            value=1.6, provenance=ValueProvenance(kind="datasheet", source="sheet")
        ),
    )
    base = resolve_camera_profile("ZWO ASI533MM Pro", shipped_config)
    profile = CameraProfile(**{**dict(base), "sensor_noise": (entry,)})
    library = library_with_camera_profiles(shipped_config)
    library.calibration.get_profile = lambda camera=None: profile
    (setting,) = list_camera_noise(library, "ZWO ASI533MM Pro")
    assert setting.status == "partly_measured"
    assert setting.gain_e_per_adu.status == "measured"
    assert setting.read_noise.status == "design_estimate"


def test_camera_without_a_profile_or_entries_reports_none(shipped_config: AppConfiguration) -> None:
    """An unknown camera, or one with no entries, gives an empty list."""
    assert list_camera_noise(library_with_camera_profiles(shipped_config), "No Such Camera") == []
    assert list_camera_noise(library_with_camera_profiles(shipped_config), "ZWO ASI120MC-S") == []


def test_camera_profiles_carry_the_noise_in_camel_case(shipped_config: AppConfiguration) -> None:
    """The profile list gives each camera its `sensorNoise` entries."""
    profiles = {
        profile["name"]: profile
        for profile in list_camera_profiles(shipped_config, library_with_camera_profiles(shipped_config))
    }
    first = profiles["ZWO ASI533MM Pro"]["sensorNoise"][0]
    assert first["gain"] == 0
    assert first["readNoise"]["status"] == "measured"
    assert first["gainEPerAdu"]["kind"] == "measured"
    assert first["cameraName"] == "ZWO ASI533MM Pro"
