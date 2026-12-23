"""Purpose: Unit tests for the recorder of a night's weather.

Description: `WeatherRecorder` reads the temperature and humidity from the
INDI status and adds each reading to the package of the night. The tests use a
stand-in driver and a real butler on a temporary folder.
"""

import threading
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from astrometricslib import AppConfiguration
from astrometricslib.exceptions import NotFoundError
from wayfindinglib.drivers.butler import DiskButler, PlanRecords
from wayfindinglib.models.planning.stored_plan import StoredPackage
from wayfindinglib.tasks.execution_tasks.session_recorder import WeatherRecorder


def _driver(temperature: str = "12.3°C", humidity: str = "45.0%") -> SimpleNamespace:
    """Build a driver whose status never changes.

    Returns
    -------
    driver : `types.SimpleNamespace`
        The stand-in.
    """
    status = SimpleNamespace(temperature=temperature, humidity=humidity)
    return SimpleNamespace(get_status=lambda: status)


@pytest.fixture
def butler(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DiskButler:
    """Build a DiskButler backed by an isolated temporary database.

    Returns
    -------
    butler : `DiskButler`
        A fresh butler.
    """
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: tmp_path / "config.toml")
    config = AppConfiguration()
    config.update_config({"Wayfinding Library": {"path": str(tmp_path / "wayfinding_library")}})
    return DiskButler(app_config=config)


def test_the_numbers_are_read_from_the_status(butler: DiskButler) -> None:
    """A text such as "12.3 C" gives its number; a dash gives none."""
    sample = WeatherRecorder(_driver(), butler).read_weather()
    assert (sample.ambient_temperature_c, sample.humidity_percent) == (12.3, 45.0)
    sample = WeatherRecorder(_driver("-", "Unknown"), butler).read_weather()
    assert (sample.ambient_temperature_c, sample.humidity_percent) == (None, None)


def test_each_reading_joins_the_package_until_stopped(butler: DiskButler) -> None:
    """The loop stores every reading and ends when the event is set."""
    package = StoredPackage(id="p", night="2026-10-24", configuration_id="c", created_at=datetime.now(UTC))

    def add(records: PlanRecords) -> None:
        """Store the package."""
        records.packages["p"] = package

    butler.change_plan(add)
    stop = threading.Event()
    driver = _driver()
    status = driver.get_status()
    reads: list[int] = []

    def get_status() -> SimpleNamespace:
        """Count the reads and stop after two.

        Returns
        -------
        status : `types.SimpleNamespace`
            The status.
        """
        reads.append(1)
        if len(reads) == 2:
            stop.set()
        return status

    driver.get_status = get_status
    WeatherRecorder(driver, butler, snapshot_interval_seconds=0).run("p", stop)

    assert len(butler.read_plan().packages["p"].weather) == 2


def test_a_package_that_is_not_stored_is_refused(butler: DiskButler) -> None:
    """The recorder makes no package of its own."""
    with pytest.raises(NotFoundError):
        WeatherRecorder(_driver(), butler, snapshot_interval_seconds=0).run("gone", threading.Event())
