"""Purpose: Prove that a status read commands nothing and stores nothing.

Description: Every part of `observatory.get_status` is read, in monitor mode
and in control mode, while another guider delivers new samples. Recording
drivers show any command or connect, and the wayfinding database is compared
before and after. Storing the samples is the job of the recorder that hears
about them when they arrive (`external_alignment.ExternalRecorder`).
"""

import sqlite3
from contextlib import closing
from unittest.mock import AsyncMock, MagicMock

import pytest

from astrometricslib import AppConfiguration
from wayfindinglib import Wayfinder
from wayfindinglib.drivers.interfaces.guiding_driver import GuidingReading
from wayfindinglib.models.equipment_and_site.enclosure import EnclosureState
from wayfindinglib.models.session.telemetry import GuidingSample, GuidingSampleSource
from wayfindinglib.tasks.control_tasks.control_status import STATUS_PARTS
from wayfindinglib.tasks.control_tasks.external_alignment import store_external_records
from wayfindinglib.test import monitor_mode_support as support


@pytest.fixture(params=["monitor", "control"])
def wayfinder(request: pytest.FixtureRequest) -> Wayfinder:
    """Build a `Wayfinder` in one of the modes, with recording drivers.

    Returns
    -------
    wayfinder : `Wayfinder`
        Its guider reports one new sample at each read.
    """
    wayfinder = Wayfinder(AppConfiguration())
    wayfinder.recording = support.RecordingDrivers(wayfinder.observatory._context)
    drivers = wayfinder.recording.drivers
    drivers["guiding"].read_samples = AsyncMock(
        side_effect=lambda: GuidingReading(
            samples=[GuidingSample(time=1000.0, dra=0.5, ddec=-0.25, pulse_ra=10.0, pulse_dec=5.0)],
            source=GuidingSampleSource.PHD2_LIVE,
        )
    )
    drivers["mount"].get_observer_location = AsyncMock(return_value=None)
    drivers["camera"].get_sensor_temperature_c = AsyncMock(return_value=-10.0)
    drivers["filter_wheel"].get_names = AsyncMock(return_value=["L"])
    drivers["filter_wheel"].get_current_filter = AsyncMock(return_value="L")
    drivers["focuser"].get_position = AsyncMock(return_value=100)
    drivers["enclosure"].get_state = AsyncMock(return_value=EnclosureState.UNKNOWN)
    session = wayfinder.recording.indi_session
    session.get_weather_readings.return_value = {}
    session.get_device_names.return_value = ["Mount"]
    session.get_device_properties.return_value = {}
    session.drain_external_syncs.return_value = []
    session.drain_polar_alignment.return_value = None
    session.get_polar_alignment_status.return_value = {"status": "idle"}
    if request.param == "control":
        wayfinder.observatory.safety.set_mode("shadow")
    wayfinder.observatory.safety.set_mode(request.param, reason="test of the status reads")
    return wayfinder


def _read_everything(wayfinder: Wayfinder) -> None:
    """Read every part of the status, and check that each answered.

    Parameters
    ----------
    wayfinder : `Wayfinder`
        The entry point.
    """
    status = wayfinder.observatory.get_status(parts=STATUS_PARTS)
    # No session log was copied, so only "run" has nothing to say.
    assert [part for part in STATUS_PARTS if getattr(status, part) is None] == ["run"]
    assert set(status.device_properties) == {"Mount"}
    assert status.guiding.live.history


def _database(wayfinder: Wayfinder) -> list[str]:
    """Return everything in the wayfinding database as text.

    Returns
    -------
    lines : `list` [`str`]
        The database written out as SQL.
    """
    path = wayfinder.observatory._context.butler.library_path / "wayfinding.db"
    with closing(sqlite3.connect(path)) as connection:
        return list(connection.iterdump())


def test_status_reads_command_nothing_and_store_nothing(wayfinder: Wayfinder) -> None:
    """The samples are shown and stay unstored until they are recorded."""
    # The first read of a kind of record creates its empty table.
    _read_everything(wayfinder)
    before = _database(wayfinder)

    _read_everything(wayfinder)

    assert wayfinder.recording.commands_sent() == []
    assert wayfinder.recording.calls_to("connect") == 0
    wayfinder.recording.indi_session.connect_to_telescope.assert_not_called()
    wayfinder.recording.indi_session.set_property.assert_not_called()
    assert _database(wayfinder) == before

    # Two reads and the recording itself took in one sample each. The same
    # comparison sees the write, so "nothing stored" above means something.
    store_external_records(wayfinder.observatory._context)
    stored = set(_database(wayfinder)) - set(before)
    assert sum("INSERT" in line and "phd2_live" in line for line in stored) == 3


def test_a_new_session_is_told_the_mode_before_it_is_used() -> None:
    """A session starts in monitor mode when the saved policy says so."""
    wayfinder = Wayfinder(AppConfiguration(), simulated=True)
    wayfinder.observatory.safety.set_mode("monitor", reason="test")
    assert wayfinder.observatory._context.driver.in_monitor_mode is True
    wayfinder.observatory.safety.set_mode("shadow", reason="test")
    wayfinder.observatory.safety.set_mode("control", reason="test")
    assert wayfinder.observatory._context.driver.in_monitor_mode is False


def test_a_policy_that_cannot_be_read_counts_as_monitor_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """The devices can still be read, and nothing is switched on."""
    wayfinder = Wayfinder(AppConfiguration(), simulated=True)
    context = wayfinder.observatory._context
    monkeypatch.setattr(
        context, "delegation_policy", MagicMock(side_effect=sqlite3.OperationalError("locked"))
    )
    assert context.driver.in_monitor_mode is True
    assert context.driver.get_status() is not None
