"""Purpose: Unit tests for equipment_activation.

Description: Verifies that the settings of a set of equipment (its pointing
limits, device protocols, cooling limits and blocked sky) are checked and then
saved where the reader looks, and that the camera profiles and the imaging
geometry are reported. It uses a real `AppConfiguration`
backed by a temporary config file (real parsing, not a mock), mirroring
`data_access/test/test_equipment_catalog_reader.py`'s isolation pattern.
"""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from astrometricslib import AppConfiguration, ObservatoryConfiguration
from astrometricslib._internal.frames import resolve_camera_profile
from astrometricslib.exceptions import ConfigurationError, InvalidArgumentError
from wayfindinglib.data_access.equipment_catalog_reader import (
    get_equipment_catalog,
    get_meridian_flip_delay_min,
    list_telescopes,
)
from wayfindinglib.data_access.telescope_options import FlipOption, write_flip_option
from wayfindinglib.drivers.butler import wayfinding_library_path
from wayfindinglib.models.planning.visibility import HorizonZone
from wayfindinglib.observatory.control.equipment_activation import (
    get_equipment_configuration,
    get_settings,
    list_camera_noise,
    list_camera_profiles,
    update_settings,
)
from wayfindinglib.test.camera_profile_support import use_camera_profile, use_settings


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
    profiles = list_camera_profiles(app_config, SimpleNamespace(config=app_config))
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
        "pixel_size_um": 3.76,
        "sensor_width_px": 6248,
        "sensor_height_px": 4176,
    }
    assert configuration["telescope"] == {
        "name": "Apertura 75Q",
        "focal_length_mm": 450.0,
        "focal_ratio": 6.0,
    }
    assert configuration["plate_scale_arcsec_per_px"] == pytest.approx(206.265 * 3.76 / 450.0, abs=1e-4)
    assert configuration["fov_width_deg"] == pytest.approx(206.265 * 3.76 / 450.0 * 6248 / 3600.0, abs=1e-5)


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
    # A library of its own: the test session's folder is shared, and another
    # test may have kept Ekos's flip there.
    config.update_config({"Wayfinding Library": {"path": str(tmp_path / "wayfinding")}})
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
    sections["Observatory.Camera"] = {"models": "Cam A"}
    sections["Observatory.Camera.Cam A"] = {
        "pixel_size_um": "3.76",
        "sensor_width_px": "300",
        "sensor_height_px": "200",
    }
    config.update_config(sections)


def _context(config: AppConfiguration, stored: ObservatoryConfiguration | None = None) -> SimpleNamespace:
    """Stand in for the control context over one settings file.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings.
    stored : `ObservatoryConfiguration`, optional
        The default configuration. None is stored when omitted.

    Returns
    -------
    context : `types.SimpleNamespace`
        The settings, the equipment in use and the stored configurations.
    """
    return SimpleNamespace(
        config=config,
        active_telescope=lambda: get_equipment_catalog(config).active_telescope(),
        active_camera=lambda: get_equipment_catalog(config).active_camera(),
        astrometrics=SimpleNamespace(
            equipment=SimpleNamespace(get_default=lambda: stored, get=lambda configuration_id: stored)
        ),
    )


def _update(config: AppConfiguration, **changes: Any) -> None:
    """Change settings of the equipment in use."""
    context = _context(config)
    update_settings(context, get_settings(context), **changes)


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
    _update(limits_config, min_altitude_deg=30.0, max_altitude_deg=80.0)
    assert path.read_text() != before
    saved = _reloaded().app_config
    assert saved["Observatory.Telescope.Rig A"]["min_altitude_deg"] == "30.0"
    assert saved["Observatory.Telescope.Rig A"]["max_altitude_deg"] == "80.0"
    assert "min_altitude_deg" not in saved["Observatory.Telescope"]


def test_limits_never_create_a_section(limits_config: AppConfiguration) -> None:
    """No new section appears when limits are saved."""
    _seed_rig(limits_config)
    sections_before = set(_reloaded().app_config.sections())
    _update(limits_config, hour_angle_limits_enabled=True)
    assert set(_reloaded().app_config.sections()) == sections_before


def test_limits_fall_back_to_base_section_when_named_one_is_absent(limits_config: AppConfiguration) -> None:
    """With no per-name section, the base section receives the limits."""
    _seed_rig(limits_config, own_section=False)
    sections_before = set(limits_config.app_config.sections())
    _update(limits_config, min_altitude_deg=25.0)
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
    with pytest.raises(InvalidArgumentError, match="no section"):
        _update(limits_config, min_altitude_deg=25.0)
    assert path.read_text() == before
    assert set(limits_config.app_config.sections()) == sections_before


def test_settings_need_equipment_in_use(limits_config: AppConfiguration) -> None:
    """With no telescope and camera there are no settings to read."""
    with pytest.raises(ConfigurationError, match="No telescope and camera"):
        get_settings(_context(limits_config))


def test_every_setting_is_read_back_as_saved(limits_config: AppConfiguration) -> None:
    """Protocols, cooling limits and blocked sky are kept in the file too."""
    _seed_rig(limits_config)
    zone = HorizonZone(azimuth_start_deg=80.0, azimuth_end_deg=120.0, min_clear_altitude_deg=35.0)
    _update(
        limits_config,
        guiding_protocol="internal",
        min_cooling_temperature_c=-20.0,
        max_cooling_rate_c_per_min=1.5,
        horizon_zones=[zone],
    )

    saved = get_settings(_context(_reloaded()))
    assert saved.guiding_protocol == "internal"
    assert saved.min_cooling_temperature_c == pytest.approx(-20.0)
    assert saved.max_cooling_rate_c_per_min == pytest.approx(1.5)
    assert saved.horizon_zones == [zone]


@pytest.mark.parametrize("read_from_ekos", [False, True])
def test_the_meridian_flip_is_ekos_own_setting(limits_config: AppConfiguration, read_from_ekos: bool) -> None:
    """It shows the value in force, a change is refused and nothing is lost."""
    _seed_rig(limits_config)
    stored = get_settings(_context(limits_config)).flip_hour_angle_deg
    if read_from_ekos:
        write_flip_option(wayfinding_library_path(limits_config), FlipOption(is_on=True, offset_deg=10.0))
    shown = get_settings(_context(limits_config)).flip_hour_angle_deg
    assert shown == pytest.approx(10.0 if read_from_ekos else stored)

    with pytest.raises(InvalidArgumentError, match="set in Ekos"):
        _update(limits_config, flip_hour_angle_deg=3.0, min_altitude_deg=25.0)
    _update(limits_config, flip_hour_angle_deg=shown, min_altitude_deg=26.0)

    assert get_settings(_context(_reloaded())).min_altitude_deg == pytest.approx(26.0)
    # Until Ekos was read, planning goes by the stored value.
    assert get_meridian_flip_delay_min(_reloaded()) == pytest.approx(stored * 4.0)


def test_only_the_changed_kind_of_setting_is_written(limits_config: AppConfiguration) -> None:
    """A new protocol does not freeze a limit that comes from elsewhere."""
    _seed_rig(limits_config)
    _update(limits_config, guiding_protocol="internal")
    assert "max_altitude_deg" not in _reloaded().app_config["Observatory.Telescope.Rig A"]


def test_list_telescopes_still_returns_the_telescope_with_new_limits(limits_config: AppConfiguration) -> None:
    """After saving, the catalog still lists the rig with the new limits."""
    _seed_rig(limits_config)
    _update(limits_config, altitude_limits_enabled=False, min_altitude_deg=35.0, max_hour_angle_hours=3.5)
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
        {"guiding_protocol": "telepathy"},
        {"configuration_id": "other"},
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
        _update(limits_config, **limits)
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
    config = AppConfiguration()
    use_settings(monkeypatch, config)
    return config


def test_camera_noise_reports_the_measured_setting_with_its_status_word(
    shipped_config: AppConfiguration,
) -> None:
    """The shipped ASI533 entry is measured, with its numbers and source."""
    (setting,) = list_camera_noise(SimpleNamespace(config=shipped_config), "ZWO ASI533MM Pro")
    assert (setting.gain, setting.offset, setting.binning) == (0, 10, "1x1")
    assert setting.status == "measured"
    assert setting.temperature_c == pytest.approx(-10.0)
    assert setting.gain_e_per_adu.value == pytest.approx(0.783)
    assert setting.gain_e_per_adu.status == "measured"
    assert setting.read_noise.value == pytest.approx(3.8)
    assert "bias-frame pairs" in setting.read_noise.source


def test_camera_noise_status_is_partly_measured_when_only_one_number_is(
    shipped_config: AppConfiguration,
    monkeypatch: pytest.MonkeyPatch,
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
    library = SimpleNamespace(config=shipped_config)
    use_camera_profile(monkeypatch, profile)
    (setting,) = list_camera_noise(library, "ZWO ASI533MM Pro")
    assert setting.status == "partly_measured"
    assert setting.gain_e_per_adu.status == "measured"
    assert setting.read_noise.status == "design_estimate"


def test_camera_without_a_profile_or_entries_reports_none(shipped_config: AppConfiguration) -> None:
    """An unknown camera, or one with no entries, gives an empty list."""
    assert list_camera_noise(SimpleNamespace(config=shipped_config), "No Such Camera") == []
    assert list_camera_noise(SimpleNamespace(config=shipped_config), "ZWO ASI120MC-S") == []


def test_camera_profiles_carry_the_noise_of_the_sensor(shipped_config: AppConfiguration) -> None:
    """The profile list gives each camera its `sensor_noise` entries."""
    profiles = {
        profile["name"]: profile
        for profile in list_camera_profiles(shipped_config, SimpleNamespace(config=shipped_config))
    }
    first = profiles["ZWO ASI533MM Pro"]["sensor_noise"][0]
    assert first["gain"] == 0
    assert first["read_noise"]["status"] == "measured"
    assert first["gain_e_per_adu"]["kind"] == "measured"
    assert first["camera_name"] == "ZWO ASI533MM Pro"
