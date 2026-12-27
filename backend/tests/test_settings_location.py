"""Purpose: Test how the settings save a change of the observatory's site.

Description: A new site is checked before it is written, cannot change while a
session runs, and drops the answers worked out for the old one. No message
names a value. Every site here is made up.
"""

import logging
from unittest.mock import MagicMock

import pytest

from astrometricslib import AppConfiguration
from astrometricslib.exceptions import ConflictError, InvalidArgumentError
from backend.services.infrastructure.settings_service import SettingsService

SECTION = "Observatory.Location"
STORED = {"latitude": "10.123456", "longitude": "250.5", "elevation": "30"}


def _service(locked: bool = False) -> tuple[SettingsService, MagicMock, MagicMock]:
    """Build the service over a configuration that holds a made-up site.

    Returns
    -------
    built : `tuple`
        The service, the configuration and the call for a moved site.
    """
    config = MagicMock()
    config.get_value.side_effect = lambda _section, key, fallback=None: STORED.get(key, fallback)
    moved = MagicMock()
    service = SettingsService(
        config, launch_reader=lambda: None, is_session_locked=lambda: locked, on_site_changed=moved
    )
    return service, config, moved


def test_a_new_site_is_written_and_the_old_answers_dropped() -> None:
    """A valid change reaches the file and tells the app the site moved."""
    service, config, moved = _service()

    service.save_config({SECTION: {"latitude": "-20"}})

    config.update_config.assert_called_once_with({SECTION: {"latitude": "-20"}})
    moved.assert_called_once()


def test_sending_the_stored_values_back_is_no_change() -> None:
    """An old longitude above 180 is not judged when it is not edited."""
    service, _, moved = _service(locked=True)

    service.save_config({SECTION: dict(STORED)})

    moved.assert_not_called()


@pytest.mark.parametrize(
    "change",
    [
        {"latitude": "91"},
        {"longitude": "181"},
        {"elevation": "high"},
        {"latitude": "nan"},
        {"latitude": ""},
    ],
)
def test_a_bad_value_is_not_saved_and_not_named(change: dict[str, str]) -> None:
    """Out of range, not a number, or one of the pair alone."""
    service, config, _ = _service()

    with pytest.raises(InvalidArgumentError) as refused:
        service.save_config({SECTION: change})

    config.update_config.assert_not_called()
    assert not any(value and value in str(refused.value) for value in (*change.values(), *STORED.values()))


def test_latitude_and_longitude_can_be_cleared_together() -> None:
    """No site is a setting too."""
    service, config, _ = _service()

    service.save_config({SECTION: {"latitude": "", "longitude": ""}})

    config.update_config.assert_called_once()


def test_the_site_cannot_change_during_a_session() -> None:
    """The telescope was told where it is when the session began."""
    service, config, _ = _service(locked=True)

    with pytest.raises(ConflictError):
        service.save_config({SECTION: {"latitude": "-20"}})

    config.update_config.assert_not_called()


@pytest.mark.parametrize(
    "values",
    [{"latitude": "", "longitude": ""}, {"latitude": "95.4321", "longitude": "10"}],
)
def test_reading_an_empty_or_bad_site_logs_no_value(
    values: dict[str, str], caplog: pytest.LogCaptureFixture
) -> None:
    """The library gives no site, and never writes the values to the log."""
    reader = MagicMock()
    reader.get_value.side_effect = lambda _section, key, fallback=None: values.get(key, fallback)

    with caplog.at_level(logging.DEBUG):
        assert AppConfiguration.get_observatory_site(reader) is None

    assert "95.4321" not in caplog.text
