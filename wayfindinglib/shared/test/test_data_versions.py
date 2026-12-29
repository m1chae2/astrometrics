"""Purpose: Tests which settings make a stored result old.

Description: `config_signs` gives a text that changes when a setting that a
result rests on changes. A setting that only says how the telescope is
reached must leave it as it is, or every stored night is worked out again.
"""

import pytest

from wayfindinglib.shared.data_versions import config_signs

SETTINGS = {
    "Observatory.Telescope": {"hostname": "telescope.local", "indi_port": "7624", "focal_length_mm": 405},
    "Observatory.Guiding": {"phd2_location": "observatory", "aggression": 0.7},
    "Observatory.RemoteTransfer": {"auto_download": False},
    "Observatory.Camera.ZWO": {"name_aliases": "ZWO CCD"},
    "Image Library": {"path": "/library"},
}


class _Settings(dict):
    """Settings by section, as the configuration gives them."""

    def sections(self) -> list[str]:
        """List the sections.

        Returns
        -------
        names : `list` [`str`]
            Their names.
        """
        return list(self)


def _signs(section: str = "", key: str = "", value: object = None) -> str:
    """Give the text for the settings, with one of them changed.

    Returns
    -------
    signs : `str`
        From `config_signs`.
    """
    settings = {name: dict(values) for name, values in SETTINGS.items()}
    if section and value is None:
        # A section with nothing else in it is as good as none.
        del settings[section]
    elif section:
        settings.setdefault(section, {})[key] = value
    return config_signs(_Settings(settings))


@pytest.mark.parametrize(
    ("section", "key", "value"),
    [
        ("Observatory.Telescope", "hostname", "127.0.0.1"),
        ("Observatory.Telescope", "indi_port", "45615"),
        ("Observatory.Telescope", "remote_pictures_path", "/tmp/pictures"),
        ("Observatory.Guiding", "phd2_port", "4500"),
        ("Observatory.Guiding", "phd2_location", "local"),
        ("Observatory.RemoteTransfer", "auto_download", True),
        ("Image Library", "path", "/copy"),
        ("Observatory.RemoteTransfer", "auto_download", None),
    ],
)
def test_how_the_telescope_is_reached_changes_no_result(section: str, key: str, value: object) -> None:
    """Such a setting keeps every stored night, set or missing."""
    assert _signs(section, key, value) == _signs()


@pytest.mark.parametrize(
    ("section", "key", "value"),
    [
        ("Observatory.Telescope", "focal_length_mm", 300),
        ("Observatory.Guiding", "aggression", 0.5),
        ("Observatory.Camera.ZWO", "name_aliases", "Another name"),
        ("Wayfinding.Guiding", "limit", 2),
    ],
)
def test_a_setting_that_results_rest_on_makes_them_old(section: str, key: str, value: object) -> None:
    """The equipment, the cameras' names and the analyses still count."""
    assert _signs(section, key, value) != _signs()
