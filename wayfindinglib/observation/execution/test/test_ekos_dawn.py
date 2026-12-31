"""Purpose: Test that a night ends when full darkness ends.

Description: A start has the telescope computer end the night at dawn, with a
script of its own, so that it happens with the app switched off. The fake Ekos
of the session tests stands for the telescope; the script itself is tested in
``drivers/ekos/test/test_dawn_files.py``. How Ekos behaves when the script
stops its schedule needs the full simulator.
"""

from datetime import UTC, datetime

import pytest

from wayfindinglib.observation.execution.test.test_ekos_session import (
    DARKS,
    Rig,
    _forecast,
    _with_darks,
    rig,
)

__all__ = ["rig"]


def _ended_at_dawn(rig: Rig) -> str:
    """Leave the telescope as the script leaves it: stopped, and noted.

    Returns
    -------
    send_id : `str`
        The send.
    """
    send_id = rig.ekos.files[f"{DARKS}/night-send"]
    rig.ekos.status, rig.ekos.current, rig.ekos.capture = 0, None, 0
    return send_id


def test_a_start_has_the_telescope_computer_end_the_night_at_dawn(rig: Rig) -> None:
    """Before the night starts, counted in seconds, whatever its clock says."""
    tonight = rig.tonight()
    _forecast(rig, 6.0, {})

    rig.observatory.start(tonight)

    ((script, arguments),) = rig.ekos.detached
    assert script == f"{DARKS}/end-at-dawn.sh"
    assert float(arguments[0]) == pytest.approx(6 * 3600.0, abs=60.0)
    assert rig.ekos.files[f"{DARKS}/night-send"] in rig.ekos.files[script]
    assert rig.ekos.log.index("run_detached") < rig.ekos.log.index("Scheduler.start")


def test_a_night_with_no_known_end_of_the_dark_is_not_ended(rig: Rig) -> None:
    """As with no planner; a start by day asks for no end either."""
    rig.observatory.start(rig.tonight())

    assert rig.ekos.detached == []


def test_a_start_by_day_has_no_end_at_dawn(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """A test session in daylight runs until it is done or stopped."""
    for module in ("execution.schedule_run", "planning.schedule_reading"):
        monkeypatch.setattr(f"wayfindinglib.observation.{module}.sun_is_up", lambda *_: True)
    tonight = rig.tonight()
    _forecast(rig, 6.0, {})

    rig.observatory.start(tonight, in_daylight=True)

    assert rig.ekos.detached == []


def test_a_stop_calls_off_the_end_at_dawn(rig: Rig) -> None:
    """A night you start by hand in Ekos afterward is left alone."""
    _forecast(rig, 6.0, {})
    rig.observatory.start(rig.tonight())

    rig.observatory.stop()

    assert rig.ekos.files[f"{DARKS}/night-send"] == "released"


def test_a_night_ended_at_dawn_is_not_running(rig: Rig) -> None:
    """Its jobs stay in Ekos unfinished, and no sentence is added."""
    _forecast(rig, 6.0, {})
    rig.observatory.start(rig.tonight())
    _ended_at_dawn(rig)

    state = rig.state()

    assert (state.state, state.message) == ("idle", None)


def test_the_darks_of_a_night_ended_at_dawn_wait_for_you(rig: Rig) -> None:
    """No closing of Ekos waits for them, so none is let go on."""
    tonight = _with_darks(rig)
    _forecast(rig, 6.0, {})
    rig.observatory.start(tonight)
    send_id = _ended_at_dawn(rig)
    rig.ekos.files[f"{DARKS}/holding"] = rig.ekos.files[f"{DARKS}/here"] = send_id
    assert datetime.strptime(send_id.split("_")[0], "%Y%m%dT%H%M%S").replace(tzinfo=UTC)

    state = rig.state()

    assert (state.state, state.target_name, state.message) == (
        "paused",
        "Calibration",
        "Cover the telescope, then press Resume.",
    )
    assert f"{DARKS}/go-on" not in rig.ekos.files
