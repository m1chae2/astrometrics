"""Purpose: Test that the simulator can stand at another site.

Description: Pictures of the app give the observer's place away, so they are
taken at a public observatory. The real settings are only read.
"""

import tomllib
from pathlib import Path

import pytest

from simulator.errors import SimulationUnavailableError
from simulator.observatory import SITE_VARIABLE, SimulatedObservatory, SimulationKind, with_chosen_site

SETTINGS = """["Observatory.Location"]
latitude = "40.0"
longitude = "-105.0"
elevation = "1500"

["Observatory.Filters"]
available = "NONE, L"
"""


def test_the_site_is_replaced_and_the_rest_stays() -> None:
    """Only the three values of the place change."""
    changed = tomllib.loads(with_chosen_site(SETTINGS, {SITE_VARIABLE: "19.82, -155.47, 4205"}))

    assert changed == {
        "Observatory.Location": {"latitude": "19.82", "longitude": "-155.47", "elevation": "4205.0"},
        "Observatory.Filters": {"available": "NONE, L"},
    }


def test_without_a_choice_nothing_changes() -> None:
    """The simulator stands where the settings say."""
    assert with_chosen_site(SETTINGS, {}) == SETTINGS


def test_a_world_with_no_library_stands_there_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A world that copies no library writes its own settings."""
    monkeypatch.setenv(SITE_VARIABLE, "19.82,-155.47,4205")
    observatory = SimulatedObservatory(tmp_path, SimulationKind.SIMULATED_SKY, 7001, 7002)

    observatory._write_settings()

    location = tomllib.loads(observatory.config_path.read_text(encoding="utf-8"))["Observatory.Location"]
    assert location == {"latitude": "19.82", "longitude": "-155.47", "elevation": "4205.0"}


@pytest.mark.parametrize("chosen", ["Hawaii", "19.82,-155.47"])
def test_a_choice_that_cannot_be_read_ends_the_start(chosen: str) -> None:
    """Else the pictures would show the real place."""
    with pytest.raises(SimulationUnavailableError, match=SITE_VARIABLE):
        with_chosen_site(SETTINGS, {SITE_VARIABLE: chosen})
