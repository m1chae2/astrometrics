"""Tests for downloading a target's star tiles when it gets its position."""

import logging
import math
from types import SimpleNamespace

import pytest
from astropy.coordinates import SkyCoord

from astrometricslib import AppConfiguration
from astrometricslib._internal.drivers import default_configuration
from astrometricslib._internal.testing import astrometrics_with_drivers
from astrometricslib.foundation.errors import ExternalServiceError
from astrometricslib.models.target import Target
from astrometricslib.pipelines.astrometry.processing import gaia_tile_queries
from astrometricslib.pipelines.astrometry.utilities import catalog_seeding, tile_download
from astrometricslib.pipelines.shared import target_records

EQUIPMENT = SimpleNamespace(fov_width_deg=1.6, fov_height_deg=1.2)
"""Default equipment whose image corners are 1.0 degree from the center."""


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> list[tuple]:
    """Record each circle of sky asked for, instead of downloading it.

    Returns
    -------
    asked : `list` [`tuple`]
        The arguments of each download.
    """
    circles: list[tuple] = []
    monkeypatch.setattr(default_configuration, "default_configuration", lambda config: EQUIPMENT)
    monkeypatch.setattr(catalog_seeding, "seed_field_tiles", lambda *circle: circles.append(circle) or 10)
    return circles


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record the targets a download was started for.

    Returns
    -------
    started : `list` [`str`]
        The ids of the targets, in order.
    """
    ids: list[str] = []
    monkeypatch.setattr(tile_download, "start_tile_download", lambda config, target: ids.append(target.id))
    return ids


def test_the_circle_reaches_the_corners_of_the_image(asked: list[tuple]) -> None:
    """The download covers the default equipment's whole field."""
    tile_download.download_tiles_around(None, "M 57", 283.4, 33.0)
    assert len(asked) == 1
    ra_deg, dec_deg, radius_deg, depth = asked[0]
    assert (ra_deg, dec_deg, depth) == (283.4, 33.0, None)
    assert math.isclose(radius_deg, 1.0)


def test_a_failed_download_is_only_a_note_in_the_log(
    asked: list[tuple], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A busy service is logged as information, and nothing is raised."""

    def busy(*circle: object) -> int:
        """Refuse the download, as a busy archive does.

        Raises
        ------
        ExternalServiceError
            Always.
        """
        raise ExternalServiceError("The archive is busy.")

    monkeypatch.setattr(catalog_seeding, "seed_field_tiles", busy)
    with caplog.at_level(logging.INFO):
        tile_download.download_tiles_around(None, "M 57", 283.4, 33.0)
    assert "the next run fetches them" in caplog.text
    assert all(record.levelno <= logging.INFO for record in caplog.records)


def test_an_earlier_failure_does_not_stop_the_next_download(
    asked: list[tuple], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each new target's download is a new try of the services."""
    state: list[bool] = []
    failed = gaia_tile_queries._GaiaRunState(circuit_open=True)
    gaia_tile_queries._current_gaia_state.set(failed)
    monkeypatch.setattr(
        catalog_seeding,
        "seed_field_tiles",
        lambda *circle: state.append(gaia_tile_queries._gaia_remote_queries_disabled()) or 10,
    )

    tile_download.download_tiles_around(None, "M 57", 283.4, 33.0)

    assert state == [False]


def test_nothing_is_downloaded_without_default_equipment(
    asked: list[tuple], monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no equipment set, the size of the field is not guessed."""
    monkeypatch.setattr(default_configuration, "default_configuration", lambda config: None)
    tile_download.download_tiles_around(None, "M 57", 283.4, 33.0)
    assert asked == []


def test_a_target_without_a_position_starts_nothing(real_tile_download: None) -> None:
    """A target that has no position yet has no tiles to fetch."""
    assert tile_download.start_tile_download(None, Target(id="No position")) is False


def test_an_offline_launch_starts_nothing(monkeypatch: pytest.MonkeyPatch, real_tile_download: None) -> None:
    """An offline launch sends nothing off the computer."""
    monkeypatch.setattr(tile_download, "network_is_offline", lambda: True)
    target = Target(id="M 57", sky=SkyCoord("18h 53m 35s", "+33° 01′ 45″", unit=("hourangle", "deg")))
    assert tile_download.start_tile_download(None, target) is False


def test_a_download_starts_when_a_target_gets_its_position(started: list[str]) -> None:
    """Making, adding and moving a target each start one; renaming does not."""
    catalog = astrometrics_with_drivers(AppConfiguration()).targets
    place = SkyCoord(283.396, 33.029, unit="deg")
    made = target_records.create_target(catalog, "Tile made", sky=place)
    target_records.add_target(catalog, Target(id="Tile added", sky=place))
    assert started == ["Tile made", "Tile added"]
    catalog.update(made, name="Ring")
    assert started == ["Tile made", "Tile added"]
    catalog.update(made, sky=SkyCoord(283.5, 33.03, unit="deg"))
    assert started == ["Tile made", "Tile added", "Tile made"]
