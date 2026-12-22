"""Purpose: Test that a save records new equipment only when it changed.

Description: Every reindex of the equipment records a job, so a save of other
settings must not start one. A small stand-in holds the settings.
"""

from typing import Any
from unittest.mock import MagicMock

import pytest

from astrometricslib.exceptions import LibraryInUseError
from backend.services.infrastructure.settings_service import SettingsService


class _Settings:
    """Settings that hold two cameras' names and one other value."""

    def __init__(self) -> None:
        """Start with one camera."""
        self.values: dict[str, Any] = {"cameras": ["ZWO"], "active_telescope": "RedCat", "gpu": "auto"}

    def update_config(self, update: dict[str, dict[str, Any]]) -> None:
        """Take over the new values of every section."""
        for section in update.values():
            self.values.update(section)

    def get_telescopes(self) -> list[str]:
        """Return the one telescope.

        Returns
        -------
        telescopes : `list` [`str`]
            Its name.
        """
        return ["RedCat"]

    def get_cameras(self) -> list[str]:
        """Return the cameras.

        Returns
        -------
        cameras : `list` [`str`]
            Their names.
        """
        return list(self.values["cameras"])

    def get_observatory_setups(self) -> None:
        """Return no setups."""

    def get_value(self, section: str, key: str, fallback: Any = None) -> Any:
        """Return one value.

        Returns
        -------
        value : `Any`
            The value, or `fallback`.
        """
        return self.values.get(key, fallback)


@pytest.mark.parametrize(
    ("update", "count"),
    [
        ({"Performance": {"gpu": "off"}}, 0),
        ({"Observatory.Cameras": {"cameras": ["ZWO"]}}, 0),
        ({"Observatory.Cameras": {"cameras": ["ZWO", "Nikon"]}}, 1),
        ({"Observatory.Telescope": {"active_telescope": "Newton"}}, 1),
    ],
)
def test_only_a_change_of_equipment_is_recorded(update: dict[str, dict[str, Any]], count: int) -> None:
    """The settings page sends everything, so the same value is no change."""
    equipment = MagicMock()
    settings = _Settings()

    assert SettingsService(settings, configurations=equipment).save_config(update) is True

    assert equipment.reindex.call_count == count


def test_a_save_works_while_another_program_holds_the_library() -> None:
    """The setting is saved, although the equipment cannot be stored now."""
    equipment = MagicMock()
    equipment.reindex.side_effect = LibraryInUseError("held")
    settings = _Settings()

    assert SettingsService(settings, configurations=equipment).save_config({"C": {"cameras": ["Nikon"]}})

    assert settings.get_cameras() == ["Nikon"]
