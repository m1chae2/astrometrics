"""Purpose: Test a start of a night that holds calibration frames of its own.

Description: The stand-ins are those of `test_ekos_session`: a planner and an
observatory over one storage in a temporary folder, and a fake Ekos. No
telescope is reached. The darks, flats and biases of a night are stored on its
schedule, with no target and no observation.
"""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from astrometricslib import FilterType
from astrometricslib.exceptions import ConflictError, InvalidArgumentError
from wayfindinglib import ExposureRequest
from wayfindinglib.observation.execution import night_darks, schedule_run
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
    assert (state.state, state.target_name) == ("paused", "Calibration")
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
    assert (rig.state().state, rig.state().target_name) == ("paused", "Calibration")


def test_the_wait_is_found_after_a_restart(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """A new app reads the marker files, then resumes."""
    _parks_at_once(rig, monkeypatch)
    schedule = _own_darks(rig, _dark(4))
    rig.observatory.start(schedule)

    rig.observatory = rig.restart()

    assert (rig.state().state, rig.state().target_name) == ("paused", "Calibration")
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


def _flat(count: int, exposure_s: float | None = None) -> ExposureRequest:
    """Make a row of flats through the Luminance filter.

    Returns
    -------
    row : `ExposureRequest`
        The row. With no exposure, it is found automatically.
    """
    return ExposureRequest(frame_type="FLAT", filter=FilterType.L, exposure_s=exposure_s, count=count)


def _bias(count: int) -> ExposureRequest:
    """Make a row of bias frames.

    Returns
    -------
    row : `ExposureRequest`
        The row.
    """
    return ExposureRequest(frame_type="BIAS", exposure_s=None, count=count)


def _saved(rig: Rig, **counts: int) -> None:
    """Note saved frames of the send on the telescope computer, by kind."""
    send_id = rig.ekos.files[f"{DARKS}/waiting"].rpartition(":")[2]
    names = {"Flat": "Flat1_L", "Dark": "Dark", "Bias": "Bias"}
    rig.ekos.captures += [
        f"Captured /{kind}/{send_id}/{names[kind]}_{number}.fits"
        for kind, count in counts.items()
        for number in range(count)
    ]


def _flats_started(rig: Rig, monkeypatch: pytest.MonkeyPatch, *rows: ExposureRequest) -> object:
    """Start a night of its own calibration and resume it under the light.

    Returns
    -------
    schedule : `ObservationSchedule`
        The night.
    """
    _parks_at_once(rig, monkeypatch)
    schedule = _own_darks(rig, *rows)
    rig.observatory.start(schedule)
    rig.observatory.start(schedule)
    return schedule


def test_the_flats_come_first_then_the_cover(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """Light on, resume, flats; then cover, resume, darks and biases."""
    _parks_at_once(rig, monkeypatch)
    schedule = _own_darks(rig, _flat(2), _dark(4), _bias(3))

    assert rig.observatory.start(schedule).outcome == "ran"

    state = rig.state()
    assert (state.state, state.target_name) == ("paused", "Calibration")
    assert state.message == "Put the light on the telescope, then press Resume."
    sent = json.loads(rig.ekos.files[f"{DARKS}/darks.json"])
    assert [(row.get("frame_type", "DARK"), row["count"]) for row in sent] == [
        ("DARK", 4),
        ("FLAT", 2),
        ("BIAS", 3),
    ] or [(row.get("frame_type", "DARK"), row["count"]) for row in sent] == [
        ("FLAT", 2),
        ("DARK", 4),
        ("BIAS", 3),
    ]

    rig.observatory.start(schedule)

    flats = rig.ekos.files[f"{DARKS}/flats.esq"]
    assert "<Filter>L</Filter>" in flats and "<Type>Flat</Type>" in flats
    assert "<Type>ADU</Type>" in flats and "<Count>2</Count>" in flats
    assert rig.state().state == "running"

    _saved(rig, Flat=2)
    rig.ekos.queue_status = "Complete"

    state = rig.state()
    assert (state.state, state.message) == ("paused", "Cover the telescope, then press Resume.")

    rig.observatory.start(schedule)
    assert rig.state().state == "running"
    _saved(rig, Dark=4, Bias=3)
    rig.ekos.queue_status = "Complete"

    assert rig.state().state == "done"
    _assert_still_connected(rig)


def test_a_pause_of_yours_during_the_flats_asks_for_no_light(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The session says it is paused, with no sentence; Resume goes on."""
    schedule = _flats_started(rig, monkeypatch, _flat(2))
    rig.ekos.picture_ends = True

    rig.observatory.pause()
    rig.state()

    state = rig.state()
    assert (state.state, state.step, state.message) == ("paused", "waiting", None)
    assert (state.target_name, state.exposure) == ("Calibration", None)

    rig.observatory.start(schedule)

    assert rig.ekos.log.count("Capture.toggleSequence") == 1
    assert rig.state().state == "running"


def test_flats_alone_end_the_night_without_a_cover(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """A part with nothing to take is left out, with its pause."""
    _flats_started(rig, monkeypatch, _flat(2))
    _saved(rig, Flat=2)
    rig.ekos.queue_status = "Complete"

    assert rig.state().state == "done"


def test_biases_alone_ask_only_for_the_cover(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """They take the camera's shortest exposure."""
    _parks_at_once(rig, monkeypatch)
    rig.observatory.start(_own_darks(rig, _bias(3)))

    assert rig.state().message == "Cover the telescope, then press Resume."
    assert f"<Exposure>{3.2e-05}</Exposure>" in rig.ekos.files[f"{DARKS}/darks.esq"]
    assert f"{DARKS}/flats.esq" not in rig.ekos.files


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ("Current ADU is 60000 Next exposure is 0.1 seconds.", night_darks.TOO_BRIGHT),
        ("Current image is saturated (65535). Next exposure is 0.1 seconds.", night_darks.TOO_BRIGHT),
        (
            "ADU stays near 900 at the shortest; the light is still too dark at the longest exposure.",
            night_darks.TOO_DIM,
        ),
        ("Current ADU is 900 Next exposure is 30 seconds.", night_darks.TOO_DIM),
    ],
    ids=["above the level", "saturated", "gave up as too dark", "below the level"],
)
def test_a_light_that_does_not_fit_pauses_the_night(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, line: str, message: str
) -> None:
    """No flat is saved for a while, and the log says why."""
    now = [1000.0]
    monkeypatch.setattr(night_darks.time, "monotonic", lambda: now[0])
    rig.ekos.capture_log = ["2026-12-31T20:00:00 Current ADU is 1 Next exposure is 1 seconds."]
    schedule = _flats_started(rig, monkeypatch, _flat(2))
    assert rig.state().state == "running"
    rig.ekos.capture_log.insert(0, f"2026-12-31T20:01:00 {line}")
    now[0] += 200.0

    state = rig.state()

    assert (state.state, state.message) == ("paused", message)
    assert "Capture.abort" in rig.ekos.log

    rig.observatory.start(schedule)
    assert rig.state().state == "running"


def test_what_was_logged_before_the_flats_is_not_read(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """An old level says nothing of this light: the telescope takes nothing."""
    now = [1000.0]
    monkeypatch.setattr(night_darks.time, "monotonic", lambda: now[0])
    rig.ekos.capture_log = ["2026-12-31T20:00:00 Current ADU is 60000 Next exposure is 1 seconds."]
    _flats_started(rig, monkeypatch, _flat(2))
    rig.state()
    now[0] += 200.0

    state = rig.state()

    assert (state.state, state.message) == ("running", night_darks.STUCK)


def test_a_start_takes_only_the_flats_and_biases_that_are_missing(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The library's frames of tonight are counted, flats by their filter."""
    _parks_at_once(rig, monkeypatch)
    schedule = _own_darks(rig, _flat(10), _bias(5))
    taken = datetime.now(UTC)
    flats = [
        make_frame(0, exposure_s=0.5, filter_value=kind, taken=taken)
        for kind in (FilterType.L,) * 3 + (FilterType.SPEC,)
    ]
    biases = [make_frame(0, exposure_s=3.2e-05, taken=taken) for _ in range(2)]
    rig.library.calibration = SimpleNamespace(
        frames=SimpleNamespace(query=lambda kind, **_k: {"flat": flats, "bias": biases}.get(kind, []))
    )

    rig.observatory.start(schedule)

    sent = json.loads(rig.ekos.files[f"{DARKS}/darks.json"])
    assert sorted((row["frame_type"], row["count"]) for row in sent) == [("BIAS", 3), ("FLAT", 7)]


def test_only_a_flat_or_a_bias_may_leave_the_exposure_out() -> None:
    """A light or a dark row says how long each picture is."""
    for kind in ("LIGHT", "DARK"):
        with pytest.raises(ValueError, match=f"A {kind} row needs exposure_s"):
            ExposureRequest(frame_type=kind, exposure_s=None, count=1)


def test_an_observation_refuses_an_automatic_flat(rig: Rig) -> None:
    """Its plan has no light to find the exposure against."""
    with pytest.raises(InvalidArgumentError, match="belongs to the night's own calibration"):
        rig.planner.observations.create(rig.library.targets.get("M 57"), [_flat(2)])


def test_the_nights_calibration_refuses_a_picture_of_the_sky(rig: Rig) -> None:
    """Targets are planned as observations."""
    with pytest.raises(InvalidArgumentError, match="Only dark, flat and bias frames"):
        _own_darks(rig, ExposureRequest(frame_type="LIGHT", exposure_s=60.0, count=1))
