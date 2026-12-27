"""Purpose: Unit tests for site profile resolution and default seeding.

Description: Verifies configured_observer_location() for each state of
the [Observatory.Location] section, and that
get_or_seed_default_site_profile() seeds from that section when present,
refuses when absent, records the seeded profile
so a second call reads it back rather than re-seeding, and returns an
already-recorded profile unchanged.
"""

import configparser
from pathlib import Path
from types import SimpleNamespace

import pytest

from astrometricslib import AppConfiguration
from astrometricslib.exceptions import ConfigurationError
from wayfindinglib.data_access.site_profile_reader import (
    configured_observer_location,
    get_or_seed_default_site_profile,
)
from wayfindinglib.drivers.butler import DiskButler
from wayfindinglib.models.equipment_and_site.site_profile import SiteProfile


@pytest.fixture
def isolated_butler_and_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[DiskButler, AppConfiguration]:
    """Build a DiskButler and AppConfiguration, both fully isolated.

    Overrides `_find_config_file` directly via `monkeypatch.setattr`
    rather than the `ASTROMETRICS_CONFIG_PATH` env var, which
    `astrometricslib/conftest.py`'s session-scoped class-level override
    makes silently ineffective when this session also collects
    `astrometricslib/`.

    Returns
    -------
    butler, config : `tuple` [`DiskButler`, `AppConfiguration`]
        The constructed, isolated butler and its backing configuration.
    """
    config_path = tmp_path / "astrometrics.config.toml"
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: config_path)
    config = AppConfiguration()
    config.update_config({"Wayfinding Library": {"path": str(tmp_path / "wayfinding_library")}})
    return DiskButler(app_config=config), config


def test_nothing_is_seeded_without_a_site(
    isolated_butler_and_config: tuple[DiskButler, AppConfiguration],
) -> None:
    """No default site is made up: seeding refuses and stores nothing."""
    butler, config = isolated_butler_and_config
    with pytest.raises(ConfigurationError, match="location is not set"):
        get_or_seed_default_site_profile(butler, config)
    assert butler.exists("site_profile", {"id": "default"}) is False


def test_seeds_from_configured_location(
    isolated_butler_and_config: tuple[DiskButler, AppConfiguration],
) -> None:
    """Verify the profile seeds from [Observatory.Location] when set."""
    butler, config = isolated_butler_and_config
    config.update_config({
        "Observatory.Location": {"latitude": "34.0522", "longitude": "-118.2437", "elevation": "71.0"}
    })
    profile = get_or_seed_default_site_profile(butler, config)
    assert profile.latitude_deg == pytest.approx(34.0522)
    assert profile.longitude_deg == pytest.approx(-118.2437)
    assert profile.elevation_m == pytest.approx(71.0)


def test_seeding_persists_so_second_call_does_not_reseed(
    isolated_butler_and_config: tuple[DiskButler, AppConfiguration],
) -> None:
    """Verify the seeded profile records rather than regenerating."""
    butler, config = isolated_butler_and_config
    config.update_config({"Observatory.Location": {"latitude": "10", "longitude": "20"}})
    first = get_or_seed_default_site_profile(butler, config)
    second = get_or_seed_default_site_profile(butler, config)
    assert first.id == second.id
    assert butler.exists("site_profile", {"id": "default"}) is True


def test_returns_existing_profile_unchanged(
    isolated_butler_and_config: tuple[DiskButler, AppConfiguration],
) -> None:
    """Verify an already-recorded profile is returned as-is, not reseeded."""
    butler, config = isolated_butler_and_config
    existing = SiteProfile(id="default", name="My Backyard", latitude_deg=1.0, longitude_deg=2.0)
    butler.put(existing, "site_profile", {"id": "default"})

    resolved = get_or_seed_default_site_profile(butler, config)
    assert resolved.name == "My Backyard"
    assert resolved.latitude_deg == pytest.approx(1.0)


def _config(**location: str) -> SimpleNamespace:
    """Build a config that reads these location keys as the library does.

    Returns
    -------
    config : `types.SimpleNamespace`
        An object with `AppConfiguration.get_observatory_site`.
    """
    parser = configparser.ConfigParser()
    parser.add_section("Observatory.Location")
    for key, value in location.items():
        parser.set("Observatory.Location", key, value)
    reader = SimpleNamespace(
        get_value=lambda section, key, fallback=None: parser.get(section, key, fallback=fallback)
    )
    return SimpleNamespace(get_observatory_site=lambda: AppConfiguration.get_observatory_site(reader))


def test_full_section_is_read_as_numbers() -> None:
    """Latitude, longitude and elevation come back as floats."""
    site = configured_observer_location(_config(latitude="39.74", longitude="-104.99", elevation="1609"))
    assert site == {"latitude": 39.74, "longitude": -104.99, "elevation": 1609.0}


def test_missing_elevation_is_zero() -> None:
    """An unset elevation means unknown, which is 0 metres."""
    site = configured_observer_location(_config(latitude="39.74", longitude="-104.99"))
    assert site["elevation"] == pytest.approx(0.0)


@pytest.mark.parametrize("keys", [{}, {"latitude": "39.74"}, {"longitude": "-104.99"}])
def test_missing_latitude_or_longitude_gives_none(keys: dict[str, str]) -> None:
    """A site needs both latitude and longitude."""
    assert configured_observer_location(_config(**keys)) is None


@pytest.mark.parametrize(
    "keys",
    [{"latitude": "north", "longitude": "10"}, {"latitude": "91", "longitude": "10"}],
    ids=["not a number", "out of range"],
)
def test_a_bad_value_means_no_site(keys: dict[str, str]) -> None:
    """A value that is no coordinate is the same as none, not an error."""
    assert configured_observer_location(_config(**keys)) is None


def test_no_config_gives_none() -> None:
    """Without a configuration there is no site."""
    assert configured_observer_location(None) is None
    assert configured_observer_location(SimpleNamespace()) is None
