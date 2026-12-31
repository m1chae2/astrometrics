"""Purpose: Test changing tonight's plan while a session runs.

Description: A target added, taken out or changed after the one being taken is
written beside the night's schedule, with a script that puts it in when that
target ends (the script itself is tested in
``drivers/ekos/test/test_change_files.py``). The fake Ekos of the session tests
stands for the telescope. How Ekos takes it up needs the full simulator.
"""

import re
from datetime import UTC, datetime
from pathlib import PurePosixPath

import pytest

from astrometricslib.exceptions import ConflictError, HardwareError
from wayfindinglib.drivers.ekos import plan_files
from wayfindinglib.observation.execution import night_change, schedule_run
from wayfindinglib.observation.execution.night_reading import SCHEDULER, ask
from wayfindinglib.observation.execution.test.test_ekos_session import (
    DARKS,
    ODD,
    Rig,
    _hold,
    rig,
)
from wayfindinglib.shared.observation_reading import current_night

__all__ = ["rig"]

_PLAN_LOCKED = "A session is running, so tonight's plan cannot be changed now."


def _tonight(rig: Rig) -> object:
    """Read tonight's schedule as it is stored now.

    Returns
    -------
    schedule : `ObservationSchedule`
        The schedule.
    """
    return rig.planner.schedules.get(current_night(datetime.now(UTC)))


def _running(rig: Rig, *names: str) -> object:
    """Start a night and take the first target.

    Returns
    -------
    schedule : `ObservationSchedule`
        Tonight's schedule.
    """
    # As `Wayfinder` wires it: the planner learns what the telescope runs.
    rig.planner._context.telescope_night = lambda: rig.observatory._context.night_session.reading
    schedule = rig.tonight(*names)
    rig.observatory.start(schedule)
    rig.state()
    rig.ekos.log.clear()
    rig.ekos.detached.clear()
    return _tonight(rig)


def _new(rig: Rig) -> object:
    """Plan an observation of a third target.

    Returns
    -------
    observation : `Observation`
        On no schedule yet.
    """
    return rig.planner.observations.create(
        rig.library.targets.get(ODD), list(_tonight(rig).observations[1].plan.exposures)
    )


def _next_list(rig: Rig) -> str:
    """Give the list that waits to be put in.

    Returns
    -------
    schedule : `str`
        Its text.
    """
    return next(text for path, text in rig.ekos.files.items() if path.endswith("plan-next.esl"))


def _names(schedule: str) -> list[str]:
    """List the targets of a schedule's jobs.

    Returns
    -------
    names : `list` [`str`]
        In the order of the jobs.
    """
    return [plan_files.target_id_of(f"/x/{name}") for name in plan_files.sequences_of(schedule)]


def _reorder(rig: Rig, observations: list) -> None:
    """Store a new order of tonight."""
    rig.planner.schedules.update(_tonight(rig), observations=observations)


def test_a_target_added_after_the_running_one_waits_for_its_end(rig: Rig) -> None:
    """Nothing is stopped or loaded now; a script waits there."""
    tonight = _running(rig)
    _reorder(rig, [*tonight.observations, _new(rig)])

    rig.observatory.start(_tonight(rig))

    assert not [call for call in rig.ekos.log if call.startswith(("Scheduler.", "Capture.abort", "Mount."))]
    assert len(_names(_next_list(rig))) == 3
    ((script, _arguments),) = rig.ekos.detached
    assert PurePosixPath(script).name.startswith("apply-")
    assert rig.ekos.files[f"{DARKS}/change"] in script
    # The running job keeps its own file; the others are written anew.
    assert plan_files.sequences_of(_next_list(rig))[0].startswith("000-")
    assert all(int(name[:3]) >= 2 for name in plan_files.sequences_of(_next_list(rig))[1:])


def test_every_job_runs_the_script_that_waits_at_its_end(rig: Rig) -> None:
    """Also in a night that is never changed."""
    rig.observatory.start(rig.tonight())

    sequences = [text for path, text in rig.ekos.files.items() if path.endswith(".esq")]

    assert all(f"<PostJobScript>{DARKS}/between-targets.sh</PostJobScript>" in text for text in sequences)
    assert f"{DARKS}/between-targets.sh" in rig.ekos.files


def test_a_later_target_taken_out_leaves_the_new_list(rig: Rig) -> None:
    """With nothing left after the running one, the night ends there."""
    tonight = _running(rig)
    _reorder(rig, tonight.observations[:1])

    rig.observatory.start(_tonight(rig))

    assert len(_names(_next_list(rig))) == 1
    ((script, _arguments),) = rig.ekos.detached
    # No list is loaded: the script ends the night where the running one does.
    assert "plan-next.esl" not in rig.ekos.files[script]
    assert "Ekos.Mount park" in rig.ekos.files[script]


def test_an_unchanged_plan_sends_nothing(rig: Rig) -> None:
    """A second Start of the running plan does nothing."""
    _running(rig)

    rig.observatory.start(_tonight(rig))

    assert rig.ekos.detached == []


def test_a_change_taken_back_is_called_off(rig: Rig) -> None:
    """The plan is what the telescope has again."""
    tonight = _running(rig)
    added = _new(rig)
    _reorder(rig, [*tonight.observations, added])
    rig.observatory.start(_tonight(rig))
    _reorder(rig, list(tonight.observations))

    rig.observatory.start(_tonight(rig))

    assert rig.ekos.files[f"{DARKS}/change"] == "released"


@pytest.mark.parametrize(
    ("order", "is_allowed"),
    [
        ([0, 1], True),
        ([0], True),
        ([1, 0], False),
        ([1], False),
    ],
    ids=["unchanged", "the later one out", "ahead of the running one", "the running one out"],
)
def test_nothing_comes_ahead_of_the_target_being_taken(rig: Rig, order: list, is_allowed: bool) -> None:
    """The library refuses what a running night cannot take."""
    tonight = _running(rig)
    wanted = [tonight.observations[place] for place in order]

    if is_allowed:
        _reorder(rig, wanted)
        return
    with pytest.raises(ConflictError) as refusal:
        _reorder(rig, wanted)
    assert str(refusal.value) == _PLAN_LOCKED


def test_only_a_target_not_begun_can_be_edited(rig: Rig) -> None:
    """The one being taken stays as it was sent."""
    tonight = _running(rig)
    first, second = tonight.observations
    rows = [row.model_copy(update={"count": 9}) for row in second.plan.exposures]

    rig.planner.observations.update(rig.planner.observations.get(second.id), exposures=rows)
    with pytest.raises(ConflictError):
        rig.planner.observations.update(rig.planner.observations.get(first.id), exposures=rows)

    rig.observatory.start(_tonight(rig))
    assert any("<Count>9</Count>" in text for path, text in rig.ekos.files.items() if path.endswith(".esq"))


def test_a_change_made_while_paused_goes_with_resume(rig: Rig) -> None:
    """It is sent before the pictures go on."""
    tonight = _running(rig)
    rig.ekos.capture = 4
    _reorder(rig, [*tonight.observations, _new(rig)])

    rig.observatory.start(_tonight(rig))

    assert len(_names(_next_list(rig))) == 3
    assert rig.ekos.log.index("run_detached") < rig.ekos.log.index("Capture.toggleSequence")


def test_a_change_that_does_not_reach_the_telescope_is_said(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The night goes on with the old plan."""
    tonight = _running(rig)
    _reorder(rig, [*tonight.observations, _new(rig)])

    def refuse(script: str, *arguments: str) -> None:
        """Fail as a computer that starts nothing.

        Raises
        ------
        HardwareError
            Always.
        """
        raise HardwareError("The telescope computer did not start the script.")

    monkeypatch.setattr(rig.ekos, "run_detached", refuse)

    rig.observatory.start(_tonight(rig))

    state = rig.state()
    assert (state.state, state.message) == ("running", "Change not applied. The old plan goes on.")


def test_a_change_ekos_refused_is_said_too(rig: Rig) -> None:
    """The script leaves its result on the telescope computer."""
    tonight = _running(rig)
    _reorder(rig, [*tonight.observations, _new(rig)])
    rig.observatory.start(_tonight(rig))
    rig.ekos.files[f"{DARKS}/change-result"] = f"{rig.ekos.files[f'{DARKS}/change']} failed"

    assert rig.state().message == "Change not applied. The old plan goes on."


def test_next_target_takes_a_waiting_change_along(rig: Rig) -> None:
    """The night starts again with the new list, without the skipped target."""
    tonight = _running(rig)
    _reorder(rig, [*tonight.observations, _new(rig)])
    rig.observatory.start(_tonight(rig))

    rig.observatory.skip()

    loaded = next(text for path, text in rig.ekos.files.items() if path.endswith("/plan.esl"))
    assert len(_names(loaded)) == 2
    assert rig.ekos.files[f"{DARKS}/change"] == "released"


def test_a_stop_calls_off_a_waiting_change(rig: Rig) -> None:
    """Nothing is put into a night you ended."""
    tonight = _running(rig)
    _reorder(rig, [*tonight.observations, _new(rig)])
    rig.observatory.start(_tonight(rig))

    rig.observatory.stop()

    assert rig.ekos.files[f"{DARKS}/change"] == "released"
    assert rig.ekos.files[f"{DARKS}/night-send"] == "released"


def test_while_a_change_is_put_in_the_night_still_runs(rig: Rig) -> None:
    """The scheduler is idle for a moment, held by the change."""
    _running(rig)
    send_id = rig.ekos.files[f"{DARKS}/night-send"]
    rig.ekos.files[f"{DARKS}/night-open"] = send_id
    rig.ekos.locks[f"{DARKS}/scheduler-lock"] = "swap"
    rig.ekos.status = 0

    state = rig.state()

    assert (state.state, state.step) == ("running", "waiting")


@pytest.mark.parametrize("holder", ["swap", "dawn"])
def test_next_target_waits_for_whoever_holds_the_scheduler(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, holder: str
) -> None:
    """It stops nothing while a change or the end at dawn works."""
    _running(rig)
    monkeypatch.setattr(night_change.time, "sleep", lambda _seconds: None)
    rig.ekos.locks[f"{DARKS}/scheduler-lock"] = holder

    with pytest.raises(HardwareError):
        rig.observatory.skip()

    assert "Scheduler.stop" not in rig.ekos.log


@pytest.mark.parametrize("holder", ["swap", "dawn"])
def test_stop_goes_on_after_waiting_for_the_holder(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, holder: str
) -> None:
    """A Stop is never refused."""
    _running(rig)
    waits: list[float] = []
    monkeypatch.setattr(night_change.time, "sleep", waits.append)
    rig.ekos.locks[f"{DARKS}/scheduler-lock"] = holder

    rig.observatory.stop()

    assert "Scheduler.stop" in rig.ekos.log
    assert len(waits) >= 30
    assert rig.ekos.locks[f"{DARKS}/scheduler-lock"] == holder


@pytest.mark.parametrize("dark_left_s", [3600.0, None], ids=["still dark", "after dawn"])
def test_a_target_added_after_the_last_one_is_taken_before_the_darks(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, dark_left_s: float | None
) -> None:
    """While it is dark, the darks give way. After dawn, they are taken."""
    monkeypatch.setattr(schedule_run.ScheduleRun, "seconds_to_dawn", lambda _self: dark_left_s)
    _hold(rig)
    added = rig.planner.observations.create(
        rig.library.targets.get("M 57"),
        [_tonight(rig).observations[0].plan.exposures[0].model_copy()],
    )
    _reorder(rig, [*_tonight(rig).observations, added])
    rig.ekos.log.clear()

    rig.observatory.start(_tonight(rig))

    assert ("Scheduler.start" in rig.ekos.log) == (dark_left_s is not None)
    assert ("Capture.start" in rig.ekos.log) == (dark_left_s is None)


def _swap(rig: Rig) -> None:
    """Give the fake Ekos the waiting list, as the script does at a job end."""
    path = next(path for path in rig.ekos.files if path.endswith("plan-next.esl"))
    rig.ekos.run([ask(SCHEDULER, "removeAllJobs"), ask(SCHEDULER, "loadScheduler", "s", path)])
    rig.ekos.run([ask(SCHEDULER, "start")])


def test_a_job_written_anew_is_counted_once(rig: Rig) -> None:
    """The pictures asked for of a target are not doubled by a change."""
    tonight = _running(rig)
    _reorder(rig, [*tonight.observations, _new(rig)])
    rig.observatory.start(_tonight(rig))
    _swap(rig)

    rig.state()

    counts = rig.observatory._context.night_session.job_counts
    assert sorted(target for target, _asked, _taken in counts.values()) == sorted(["M 106", "M 57", ODD])


def test_only_what_is_new_on_the_telescope_is_marked_as_sent(rig: Rig) -> None:
    """A mark changes the revision, which the screens hold on to."""
    tonight = _running(rig)
    before = [rig.planner.observations.get(item.id).revision for item in tonight.observations]
    added = _new(rig)
    _reorder(rig, [*tonight.observations, added])

    rig.observatory.start(_tonight(rig))

    after = [rig.planner.observations.get(item.id).revision for item in tonight.observations]
    assert after == before
    assert rig.planner.observations.get(added.id).revision > added.revision


def test_a_change_does_not_call_off_a_pause_for_focusing(rig: Rig) -> None:
    """The focus goes on; the change is sent."""
    tonight = _running(rig)
    memory = rig.observatory._context.night_session
    memory.focus_holds_pause, rig.ekos.capture = True, 4
    memory.focus_lock.acquire()
    _reorder(rig, [*tonight.observations, _new(rig)])

    rig.observatory.start(_tonight(rig))

    assert "Capture.toggleSequence" not in rig.ekos.log
    assert len(rig.ekos.detached) == 1


def test_a_start_leaves_darks_that_are_being_taken_alone(rig: Rig) -> None:
    """Nothing is loaded or begun again."""
    _hold(rig)
    rig.ekos.queue_status, rig.ekos.capture = "Running", 2

    rig.observatory.start(rig.package)

    # Asking whether they run is the only call.
    assert set(rig.ekos.log) <= {"Capture.getSequenceQueueStatus"}


def test_a_skipped_target_added_again_is_sent_again(rig: Rig) -> None:
    """The skipped observation stays out; a new one of the target goes in."""
    _running(rig)
    rig.observatory.skip()
    rig.state()
    again = rig.planner.observations.create(
        rig.library.targets.get("M 106"), list(_tonight(rig).observations[1].plan.exposures)
    )
    _reorder(rig, [*_tonight(rig).observations, again])

    rig.observatory.start(_tonight(rig))

    assert _names(_next_list(rig)) == ["M 57", "M 106"]


def test_the_next_target_named_is_the_one_of_the_waiting_change(rig: Rig) -> None:
    """A removed target is not named as next, though Ekos still lists it."""
    tonight = _running(rig)
    assert rig.state().next_target_name == "M 57"
    _reorder(rig, [tonight.observations[0], _new(rig)])

    rig.observatory.start(_tonight(rig))

    # As its job is named, which may not hold a slash.
    assert rig.state().next_target_name == ODD.replace("/", "-")
    _reorder(rig, tonight.observations[:1])
    rig.observatory.start(_tonight(rig))
    assert rig.state().next_target_name is None


def test_a_job_added_during_the_night_does_not_count_pictures_taken_before(rig: Rig) -> None:
    """Ekos counts what is in a job's folder, so each new job has its own."""
    tonight = _running(rig)
    _reorder(rig, [*tonight.observations, _new(rig)])

    rig.observatory.start(_tonight(rig))

    folders = [
        re.search(r"<PlaceholderFormat>/%t/%T/%F/([^/]+)/", rig.ekos.files[path]).group(1)
        for name in plan_files.sequences_of(_next_list(rig))
        for path in rig.ekos.files
        if path.endswith(f"/{name}")
    ]
    send_id = rig.ekos.files[f"{DARKS}/night-send"]
    assert folders[0] == send_id
    assert len(set(folders)) == len(folders)
    assert all(folder.startswith(f"{send_id}-n") for folder in folders[1:])


def test_a_pause_that_ekos_gives_up_is_asked_again(rig: Rig) -> None:
    """After a lost guide star Ekos starts the pictures again by itself."""
    _running(rig)
    rig.observatory.pause()
    rig.ekos.capture, rig.ekos.busy_pauses = 2, 0
    rig.ekos.log.clear()

    rig.state()

    assert "Capture.pause" in rig.ekos.log


def test_after_your_resume_nothing_is_paused_again(rig: Rig) -> None:
    """Also when the pictures run."""
    tonight = _running(rig)
    rig.observatory.pause()
    rig.ekos.capture = 4
    rig.observatory.start(tonight)
    rig.ekos.log.clear()

    rig.state()

    assert "Capture.pause" not in rig.ekos.log


@pytest.mark.parametrize("ending", ["stop", "skip"])
def test_a_pause_ends_with_a_stop_or_a_skip(rig: Rig, ending: str) -> None:
    """What comes after is not held."""
    _running(rig)
    rig.observatory.pause()

    getattr(rig.observatory, ending)()

    assert rig.observatory._context.night_session.paused_by_you is False


def test_an_earlier_failed_park_is_not_said_of_a_running_night(rig: Rig) -> None:
    """The night has the mount again, also once it is over."""
    context = rig.observatory._context
    context.park_watch._failure = (context.mount_commands, "The mount did not park.")
    assert rig.state().message == "The mount did not park."

    _running(rig)

    assert rig.state().message is None
    assert context.park_watch.failure(context) is None
