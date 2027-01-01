"""Purpose: Test ending a night to take its darks.

Description: `take_darks` ends the night, parks and holds only the missing
darks. The fake Ekos of the session tests stands for the telescope. That Ekos
really goes on this way needs the full simulator.
"""

import pytest

from astrometricslib.exceptions import HardwareError
from wayfindinglib.observation.execution.test.test_ekos_session import (
    DARKS,
    Rig,
    _darks_only,
    _parks_at_once,
    _with_darks,
    rig,
)
from wayfindinglib.observatory.control import hardware_operations

__all__ = ["rig"]


def test_it_ends_the_night_parks_and_holds_the_darks(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """The targets stay planned, and no light is sent again."""
    _parks_at_once(rig, monkeypatch)
    schedule = _with_darks(rig)
    rig.observatory.start(schedule)
    rig.ekos.log.clear()

    result = rig.observatory.take_darks(schedule)

    assert (result.outcome, result.reason) == ("ran", "")
    assert rig.ekos.log.index("Scheduler.stop") < rig.ekos.log.index("app.stop(park=True)")
    assert "Scheduler.start" not in rig.ekos.log
    state = rig.state()
    assert (state.state, state.target_name) == ("paused", "Calibration")
    assert state.message == "Cover the telescope, then press Resume."
    assert [item.status for item in result.schedule.observations] == ["planned", "planned"]


def test_with_no_night_running_it_parks_and_holds_the_darks(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """At any time, also by day."""
    _parks_at_once(rig, monkeypatch)
    for module in ("execution.schedule_run", "planning.schedule_reading"):
        monkeypatch.setattr(f"wayfindinglib.observation.{module}.sun_is_up", lambda *_: True)
    rig.ekos.indi_status = 0

    rig.observatory.take_darks(_darks_only(rig))

    assert rig.state().target_name == "Calibration"
    assert rig.ekos.park_status == 1


def test_with_no_dark_missing_nothing_is_stopped(rig: Rig) -> None:
    """The night goes on."""
    tonight = rig.tonight()
    rig.observatory.start(tonight)
    rig.ekos.log.clear()

    result = rig.observatory.take_darks(tonight)

    assert result.outcome == "skipped"
    assert "Scheduler.stop" not in rig.ekos.log
    assert rig.state().state == "running"


def test_darks_that_wait_already_are_left_as_they_are(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """A second press sends nothing."""
    _parks_at_once(rig, monkeypatch)
    rig.ekos.indi_status = 0
    schedule = _darks_only(rig)
    rig.observatory.take_darks(schedule)
    waiting = rig.ekos.files[f"{DARKS}/waiting"]
    rig.ekos.log.clear()

    rig.observatory.take_darks(schedule)

    assert rig.ekos.files[f"{DARKS}/waiting"] == waiting
    assert not [call for call in rig.ekos.log if call.startswith(("Scheduler.", "app.stop"))]


def test_a_mount_parked_at_the_wrong_place_holds_no_darks(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing unparks it to park it again."""
    _parks_at_once(rig, monkeypatch)
    rig.ekos.indi_status = 0
    rig.ekos.park_status = 1
    monkeypatch.setattr(
        hardware_operations,
        "mount_status",
        lambda context: type("Mount", (), {"tracking_status": "Parked elsewhere"})(),
    )
    schedule = _darks_only(rig)

    with pytest.raises(HardwareError, match="did not park"):
        rig.observatory.take_darks(schedule)

    assert f"{DARKS}/holding" not in rig.ekos.files
    assert "Mount.unpark" not in rig.ekos.log
