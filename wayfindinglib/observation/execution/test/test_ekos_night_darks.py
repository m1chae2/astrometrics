"""Purpose: Test a start of a night that holds darks of its own.

Description: The stand-ins are those of `test_ekos_session`: a planner and an
observatory over one storage in a temporary folder, and a fake Ekos. No
telescope is reached. The darks of a night are stored on its schedule, with no
target and no observation.
"""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from astrometricslib.exceptions import ConflictError
from wayfindinglib import ExposureRequest
from wayfindinglib.observation.execution import schedule_run
from wayfindinglib.observation.execution.test.test_ekos_session import (
    DARKS,
    Rig,
    _assert_still_connected,
    _parks_at_once,
    _save_darks,
    _with_darks,
    rig,
)
from wayfindinglib.observation.planning import planning_context
from wayfindinglib.observation.planning.schedule_records import move_unfinished_darks
from wayfindinglib.shared.observation_reading import current_night
from wayfindinglib.shared.test.frame_library_helpers import make_frame

__all__ = ["rig"]


@pytest.fixture(autouse=True)
def _named_camera(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """Give the rig's camera the name that its frames are found by."""
    camera = SimpleNamespace(
        name="Test Camera", sensor_width_px=3008, sensor_height_px=3008, pixel_size_um=3.76
    )
    monkeypatch.setattr(type(rig.observatory._context), "active_camera", lambda self: camera)


def _dark(count: int, exposure_s: float = 60.0) -> ExposureRequest:
    """Make a row of dark frames.

    Returns
    -------
    row : `ExposureRequest`
        The row.
    """
    return ExposureRequest(frame_type="DARK", exposure_s=exposure_s, count=count)


def _own_darks(rig: Rig, *rows: ExposureRequest) -> object:
    """Make tonight's schedule of darks alone, with no observation.

    Returns
    -------
    schedule : `ObservationSchedule`
        The schedule.
    """
    schedule = rig.planner.schedules.create(current_night(datetime.now(UTC)))
    return rig.planner.schedules.update(schedule, calibration=list(rows))


def _take(rig: Rig, count: int, exposure_s: float = 60.0) -> None:
    """Let darks of tonight be in the calibration library."""
    frames = [make_frame(0, exposure_s=exposure_s, taken=datetime.now(UTC)) for _ in range(count)]
    rig.library.calibration = SimpleNamespace(frames=SimpleNamespace(query=lambda **_kind: frames))


def _sent_rows(rig: Rig) -> list[tuple[float, int]]:
    """Read the darks that were sent to the telescope computer.

    Returns
    -------
    rows : `list` [`tuple`]
        The exposure and count of each.
    """
    return [(row["exposure_s"], row["count"]) for row in json.loads(rig.ekos.files[f"{DARKS}/darks.json"])]


def test_darks_with_no_target_start_parked_and_wait(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """No slew and no schedule: cover the telescope, then resume."""
    _parks_at_once(rig, monkeypatch)
    rig.ekos.indi_status = 0
    schedule = _own_darks(rig, _dark(4))

    result = rig.observatory.start(schedule)

    assert result.outcome == "ran"
    assert _sent_rows(rig) == [(60.0, 4)]
    assert "PARK" in rig.ekos.log
    assert not [entry for entry in rig.ekos.log if entry.startswith(("Scheduler.", "Mount.slew"))]
    state = rig.state()
    assert (state.state, state.target_name) == ("paused", "Darks")
    assert state.message == "Cover the telescope, then press Resume."

    rig.observatory.start(schedule)
    assert rig.state().state == "running"
    _save_darks(rig)
    rig.ekos.queue_status = "Complete"

    assert rig.state().state == "done"
    _assert_still_connected(rig)


def test_a_start_takes_only_the_darks_that_are_missing(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """The library's darks of tonight are counted."""
    _parks_at_once(rig, monkeypatch)
    schedule = _own_darks(rig, _dark(20))
    _take(rig, 3)

    rig.observatory.start(schedule)

    assert _sent_rows(rig) == [(60.0, 17)]


def test_with_every_dark_taken_nothing_is_started(rig: Rig) -> None:
    """There is nothing left to do."""
    schedule = _own_darks(rig, _dark(2))
    _take(rig, 2)

    result = rig.observatory.start(schedule)

    assert (result.outcome, result.reason) == ("skipped", schedule_run.NOTHING_MISSING)
    assert f"{DARKS}/darks.json" not in rig.ekos.files


def test_a_stop_ends_the_wait_and_a_new_start_takes_them(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """The darks stay planned."""
    _parks_at_once(rig, monkeypatch)
    schedule = _own_darks(rig, _dark(4))
    rig.observatory.start(schedule)

    rig.observatory.stop()

    assert rig.ekos.files[f"{DARKS}/waiting"].startswith("skipped:")
    assert [row.count for row in rig.planner.schedules.get(schedule.night).calibration] == [4]
    rig.observatory.start(schedule)
    assert (rig.state().state, rig.state().target_name) == ("paused", "Darks")


def test_the_wait_is_found_after_a_restart(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """A new app reads the marker files, then resumes."""
    _parks_at_once(rig, monkeypatch)
    schedule = _own_darks(rig, _dark(4))
    rig.observatory.start(schedule)

    rig.observatory = rig.restart()

    assert (rig.state().state, rig.state().target_name) == ("paused", "Darks")
    rig.observatory.start(schedule)
    assert rig.state().state == "running"


def test_the_darks_follow_the_targets_and_are_taken_once(rig: Rig) -> None:
    """Those of the observations and of the night, equal ones once."""
    schedule = _with_darks(rig)
    schedule = rig.planner.schedules.update(schedule, calibration=[_dark(30), _dark(3, 5.0)])

    rig.observatory.start(schedule)

    assert sorted(_sent_rows(rig)) == [(5.0, 3), (60.0, 30)]
    assert "Scheduler.start" in rig.ekos.log


def test_the_cooling_is_that_of_the_newest_pictures(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """With no target to take it from, the camera's last night is asked."""
    _parks_at_once(rig, monkeypatch)
    schedule = _own_darks(rig, _dark(4))
    frame = make_frame(0, target_id="M 57")
    frame.capture.sensor_temperature_c = -10.0
    rig.library.targets.query = lambda **_k: SimpleNamespace(items=(SimpleNamespace(frames=[frame]),))

    rig.observatory.start(schedule)

    assert "<Temperature force='true'>-10</Temperature>" in rig.ekos.files[f"{DARKS}/darks.esq"]


@pytest.mark.parametrize("taking", [False, True], ids=["while they wait", "while they are taken"])
def test_the_library_keeps_tonights_plan_while_darks_alone_are_on(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, taking: bool
) -> None:
    """A script is refused as the app is, and may change it once they stop."""
    _parks_at_once(rig, monkeypatch)
    rig.planner._context.holds_darks = lambda: rig.observatory._context.night_session.holds_darks
    schedule = _own_darks(rig, _dark(4))
    rig.observatory.start(schedule)
    if taking:
        rig.observatory.start(schedule)
    rig.state()

    with pytest.raises(ConflictError, match="session is running"):
        rig.planner.schedules.update(rig.planner.schedules.get(schedule.night), calibration=[])
    with pytest.raises(ConflictError, match="session is running"):
        rig.planner.schedules.arrange(night=schedule.night)

    rig.observatory.stop()

    assert (
        rig.planner.schedules.update(rig.planner.schedules.get(schedule.night), calibration=[]).calibration
        == []
    )


def test_a_new_app_keeps_the_plan_once_it_has_seen_the_darks(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The darks wait on the telescope computer, not in the app."""
    _parks_at_once(rig, monkeypatch)
    schedule = _own_darks(rig, _dark(4))
    rig.observatory.start(schedule)
    rig.observatory = rig.restart()
    rig.planner._context.holds_darks = lambda: rig.observatory._context.night_session.holds_darks
    assert not rig.observatory._context.night_session.holds_darks

    rig.state()

    with pytest.raises(ConflictError, match="session is running"):
        rig.planner.schedules.update(rig.planner.schedules.get(schedule.night), calibration=[])


def test_the_plan_is_free_again_once_the_last_dark_is_saved(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing waits any more."""
    _parks_at_once(rig, monkeypatch)
    schedule = _own_darks(rig, _dark(4))
    rig.observatory.start(schedule)
    rig.observatory.start(schedule)
    _save_darks(rig)
    rig.ekos.queue_status = "Complete"

    assert rig.state().state == "done"
    assert not rig.observatory._context.night_session.holds_darks


def test_darks_that_wait_past_the_night_are_moved_only_once_they_end(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The waiting session still works for its own night."""
    _parks_at_once(rig, monkeypatch)
    _take(rig, 0)
    context = rig.planner._context
    context.holds_darks = lambda: rig.observatory._context.night_session.holds_darks
    schedule = _own_darks(rig, _dark(4))
    rig.observatory.start(schedule)
    later = datetime.now(UTC) + timedelta(days=1)
    monkeypatch.setattr(planning_context, "utc_now", lambda: later)
    tonight = current_night(later)

    move_unfinished_darks(context)

    assert rig.planner.schedules.get(tonight).id == ""
    assert [row.count for row in rig.planner.schedules.get(schedule.night).calibration] == [4]
    rig.observatory.stop()
    move_unfinished_darks(context)

    assert [row.count for row in rig.planner.schedules.get(tonight).calibration] == [4]
    assert rig.planner.schedules.get(schedule.night).calibration == []
