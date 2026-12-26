"""What each writer of the plan stores, in one transaction each.

These tests were written before the writes moved behind one doorway
(`data_access.plan_store`), and hold it to what was stored then.
"""

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from astrometricslib import AppConfiguration
from wayfindinglib import ExposureRequest
from wayfindinglib.api.planner import Planner
from wayfindinglib.drivers.butler import DiskButler, PlanRecords
from wayfindinglib.models.planning.observation import ObservationPlan
from wayfindinglib.models.planning.stored_plan import StoredObservation, StoredSchedule
from wayfindinglib.models.session.schedule_run_state import QueuedObservation, ScheduleRunState
from wayfindinglib.observation.execution import ekos_session, night_reading, schedule_run
from wayfindinglib.observatory.control import remote_sync
from wayfindinglib.shared import observation_reading
from wayfindinglib.shared.remaining_time import TelescopeNight
from wayfindinglib.shared.session_memory import SessionMemory
from wayfindinglib.shared.test.frame_library_helpers import NIGHT_START, FakeLibrary, make_frame

NIGHT = observation_reading.current_night(datetime.now(UTC))


@pytest.fixture
def butler(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DiskButler:
    """Give storage with two planned observations on tonight's schedule.

    Returns
    -------
    butler : `DiskButler`
        The storage; ``butler.writes`` counts its transactions.
    """
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: tmp_path / "config.toml")
    config = AppConfiguration()
    config.update_config({"Wayfinding Library": {"path": str(tmp_path / "wayfinding_library")}})
    made = DiskButler(app_config=config)
    plan = ObservationPlan(
        exposures=[ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=60.0, count=3)]
    )

    def add(records: PlanRecords) -> None:
        """Store the records."""
        for key, target in (("a", "M 81"), ("b", "M 57")):
            records.observations[key] = StoredObservation(
                id=key, target_id=target, plan=plan, schedule_id="s", night=NIGHT
            )
        records.schedules["s"] = StoredSchedule(
            id="s", night=NIGHT, configuration_id="", observation_ids=["a", "b"], reason="Old."
        )

    made.change_plan(add)
    made.writes = 0
    change = made.change_plan

    def counted(edit: object) -> object:
        """Count one transaction.

        Returns
        -------
        result : `object`
            What the edit returned.
        """
        made.writes += 1
        return change(edit)

    made.change_plan = counted
    return made


def stored(butler: DiskButler, key: str = "a") -> StoredObservation:
    """Read one stored observation.

    Returns
    -------
    observation : `StoredObservation`
        As stored now.
    """
    return butler.read_plan().observations[key]


def control(butler: DiskButler) -> SimpleNamespace:
    """Make the parts of a control context that the writers read.

    Returns
    -------
    context : `types.SimpleNamespace`
        With the storage and a night memory.
    """
    return SimpleNamespace(butler=butler, night_session=SessionMemory())


def app_run(butler: DiskButler, job: object = None) -> schedule_run.ScheduleRun:
    """Make the app's own run without its equipment.

    Returns
    -------
    run : `ScheduleRun`
        Over the stored schedule.
    """
    run = schedule_run.ScheduleRun.__new__(schedule_run.ScheduleRun)
    run._butler, run._schedule_id, run._night = butler, "s", NIGHT
    run.job, run.started, run._finished = job, [], {}
    return run


def entry(butler: DiskButler) -> QueuedObservation:
    """Queue the first observation.

    Returns
    -------
    entry : `QueuedObservation`
        With its one row.
    """
    return QueuedObservation(
        id="a", target_id="M 81", exposure_requests=[stored(butler).plan.exposures[0]], plan_rows=[0]
    )


def test_the_counts_the_telescope_reports_are_kept_and_grow_only(butler: DiskButler) -> None:
    """One write when there is news, none when there is not."""
    context = control(butler)
    night_reading._store_counts(context, NIGHT, "send-1", {"a": {0: (3, 2)}, "b": {0: (9, 9)}})

    item = stored(butler)
    assert (item.telescope_rows, item.telescope_send, item.telescope_settled, item.revision) == (
        {0: 2},
        "send-1",
        False,
        1,
    )
    # A row that was changed since the send keeps the library's count.
    assert stored(butler, "b").telescope_rows == {}
    assert butler.writes == 1

    night_reading._store_counts(context, NIGHT, "send-1", {"a": {0: (3, 1)}})
    assert stored(butler).telescope_rows == {0: 2}
    assert butler.writes == 1


def test_a_send_marks_its_observations(butler: DiskButler) -> None:
    """Each gets the send and is not settled."""
    ekos_session._note_sent(control(butler), "send-2", ["a", "missing"])

    item = stored(butler)
    assert (item.telescope_send, item.telescope_settled, item.revision) == ("send-2", False, 1)
    assert stored(butler, "b").telescope_send is None
    assert butler.writes == 1


def test_a_skip_is_stored_with_tonights_observations_of_the_target(butler: DiskButler) -> None:
    """Only those of the job's target."""
    ekos_session._store_skip(control(butler), "M 81", {"sequence": "file:///x/000.esq"})

    assert stored(butler).skipped_at is not None
    assert stored(butler).revision == 1
    assert stored(butler, "b").skipped_at is None
    assert butler.writes == 1


def test_counts_are_given_back_after_a_download_once_the_night_is_over(butler: DiskButler) -> None:
    """Not while the telescope still has the night."""
    context = control(butler)
    night_reading._store_counts(context, NIGHT, "send-1", {"a": {0: (3, 3)}})
    context.night_session.reading = TelescopeNight(NIGHT, {"M 81": (3, 3)}, "M 81")
    remote_sync._settle_counts(context, ["M 81"])
    assert stored(butler).telescope_rows == {0: 3}

    context.night_session.reading = TelescopeNight(NIGHT)
    remote_sync._settle_counts(context, ["M 81"])

    item = stored(butler)
    assert (item.telescope_rows, item.telescope_settled, item.revision) == (None, True, 2)
    assert butler.writes == 2


def test_the_apps_own_run_stores_what_it_takes(butler: DiskButler) -> None:
    """Start, capture, each picture and the end of the run."""
    run = app_run(butler, SimpleNamespace(job_id="job-1", report_count=lambda *_: None))
    taking = entry(butler)

    run.entry_started(taking)
    run.capture_started(taking)
    run.frame_taken(taking, 0)
    run.frame_taken(taking, 0)

    (taken,) = stored(butler).runs
    assert (taken.frames_taken, taken.is_open, len(taken.pauses_s)) == ([2], True, 1)
    assert taken.capture_started_at is not None
    schedule = butler.read_plan().schedules["s"]
    assert (schedule.reason, schedule.job_id, stored(butler).job_id) == ("", "job-1", "job-1")
    assert butler.writes == 4

    run.end("Paused by you.")

    (taken,) = stored(butler).runs
    assert (taken.is_open, taken.stop_reason) == (False, "The run broke off.")
    assert butler.read_plan().schedules["s"].reason == "Paused by you."
    assert butler.writes == 5


def test_an_entry_that_ended_closes_its_run(butler: DiskButler) -> None:
    """A whole one keeps no reason."""
    run = app_run(butler)
    taking = entry(butler)
    run.entry_started(taking)
    done = taking.model_copy(update={"status": "COMPLETED", "status_detail": "All taken."})

    run.checkpoint(ScheduleRunState(id="s", queue=[done]))

    (taken,) = stored(butler).runs
    assert (taken.is_open, taken.stop_reason) == (False, "")
    assert butler.writes == 2


def test_past_nights_are_recorded_once(butler: DiskButler) -> None:
    """Frames with no observation get a record; a second look adds none."""
    library = FakeLibrary({"NGC 7000": [make_frame(1, target_id="NGC 7000")]})

    written = observation_reading.record_captured_observations(butler, library, ["NGC 7000"], NIGHT_START)

    (key,) = written
    record = stored(butler, key)
    assert (record.target_id, record.night, record.state) == ("NGC 7000", "2026-10-24", "planned")
    assert butler.writes == 1
    assert observation_reading.record_captured_observations(butler, library, ["NGC 7000"], NIGHT_START) == []
    assert butler.writes == 1


def test_an_observation_is_made_changed_and_removed(butler: DiskButler) -> None:
    """Each in one write; a change counts the revision up."""
    planner = Planner(butler=butler, astrometrics=FakeLibrary({"M 106": []}))
    library = planner._context.astrometrics

    made = planner.observations.create(library.targets.get("M 106"), [])
    assert (butler.writes, stored(butler, made.id).revision) == (1, 0)

    changed = planner.observations.update(made, notes="Kept.")
    assert (butler.writes, stored(butler, made.id).notes, changed.revision) == (2, "Kept.", 1)

    planner.observations.delete(changed)
    assert butler.writes == 3
    assert made.id not in butler.read_plan().observations


def test_a_schedule_is_made_changed_and_removed(butler: DiskButler) -> None:
    """Members get the night and the schedule, and lose them again."""
    planner = Planner(butler=butler, astrometrics=FakeLibrary({"M 106": []}))
    observation = planner.observations.create(planner._context.astrometrics.targets.get("M 106"), [])
    butler.writes = 0

    schedule = planner.schedules.create("2031-05-05", [observation])
    member = stored(butler, observation.id)
    assert (butler.writes, member.schedule_id, member.night) == (1, schedule.id, "2031-05-05")

    emptied = planner.schedules.update(schedule, observations=[])
    member = stored(butler, observation.id)
    assert (butler.writes, member.schedule_id, member.night) == (2, None, None)

    planner.schedules.delete(emptied)
    assert butler.writes == 3
    assert schedule.id not in butler.read_plan().schedules


def test_nothing_else_writes_the_plan() -> None:
    """`change_plan` is called only behind the doorway."""
    library = Path(__file__).resolve().parents[2]
    writers = [
        str(path.relative_to(library))
        for path in library.rglob("*.py")
        if "test" not in path.parts and "change_plan(" in path.read_text(encoding="utf-8")
    ]
    assert writers == ["data_access/plan_store.py"]
