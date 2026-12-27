"""Purpose: Tests for the simulated and offline observatory settings.

Description: The simulated observatory's telescope has a name that means this
computer. The offline settings exist so that the app never reaches a telescope.
"""

import tomllib

from simulator.settings import OFFLINE_TELESCOPE_SETTINGS, SIMULATED_TELESCOPE_SETTINGS
from simulator.telescope_ssh import host_name


def _telescope(settings_text: str) -> dict:
    """Read the telescope section of a settings text, ports filled in.

    Parameters
    ----------
    settings_text : `str`
        One of the settings texts.

    Returns
    -------
    telescope : `dict`
        The ``Observatory.Telescope`` section.
    """
    filled = settings_text.format(
        hostname=host_name(), indi_port=7624, phd2_port=4400, pictures="/tmp/pictures"
    )
    return tomllib.loads(filled)["Observatory.Telescope"]


def test_each_world_names_a_telescope_of_its_own() -> None:
    """The simulated one has a name, and the offline one is never there."""
    assert _telescope(SIMULATED_TELESCOPE_SETTINGS)["hostname"] == host_name()
    offline = _telescope(OFFLINE_TELESCOPE_SETTINGS)
    assert (offline["hostname"], offline["indi_port"]) == ("localhost", "1")
