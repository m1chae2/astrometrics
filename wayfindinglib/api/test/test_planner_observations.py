"""Purpose: Test ``planner.observations`` and ``planner.packages``.

Description: Runs the planner on a stored plan in a temporary folder and a
stand-in library that holds frames in memory. The tests follow a night: plan
targets, put them in the night's package, let frames arrive, and read what
each observation got. They also check what is refused: a second package for a
night, a changed plan after the first picture, a stale copy.
"""

import contextlib
from collections.abc import Callable
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from astrometricslib import AppConfiguration, Target
from astrometricslib.exceptions import ConfigurationError, ConflictError, InvalidArgumentError, NotFoundError
from wayfindinglib import (
    ChecklistItem,
    DitherConfig,
    ExposureRequest,
    Framing,
    Observation,
    ObservationTiming,
)
from wayfindinglib.analytics.observation_reading import record_captured_observations
from wayfindinglib.analytics.test.frame_library_helpers import NIGHT_START, SETUP, FakeLibrary, make_frame
from wayfindinglib.api.planner import Planner
from wayfindinglib.drivers.butler import DiskButler, PlanRecords
from wayfindinglib.drivers.ekos.dbus_client import SessionMemory
from wayfindinglib.models.planning.observation import ObservationPlan
from wayfindinglib.models.planning.stored_plan import ObservationRun, StoredObservation, SuggestionRecord
from wayfindinglib.tasks.planning_tasks import planning_context
from wayfindinglib.test.camera_profile_support import use_camera_profile

NIGHT = "2026-10-24"
"""The observing night of `NIGHT_START`."""

AFTERNOON = NIGHT_START - timedelta(hours=5)
"""When the tests plan the night."""

NEXT_DAY = NIGHT_START + timedelta(hours=30)
"""A time when the night is over."""


class Night:
    """A planner, its library, and a clock the test can move."""

    def __init__(self, butler: DiskButler, monkeypatch: pytest.MonkeyPatch) -> None:
        """Build the planner over an empty library."""
        self.butler = butler
        self.library = FakeLibrary({"M 106": [], "M 57": []})
        self.planner = Planner(butler=butler, astrometrics=self.library)
        self.now = AFTERNOON
        monkeypatch.setattr(planning_context, "utc_now", lambda: self.now)

    def target(self, name: str = "M 106") -> Target:
        """Read a target.

        Returns
        -------
        target : `Target`
            The target.
        """
        return self.library.targets.get(name)

    def plan(self, name: str = "M 106", count: int = 20) -> Observation:
        """Plan luminance exposures of 60 s for a target.

        Returns
        -------
        observation : `Observation`
            The planned observation.
        """
        return self.planner.observations.create(self.target(name), [row(count)])

    def take(self, name: str, *minutes: int, **changes: object) -> None:
        """Let frames of a target arrive in the library."""
        self.library.frames_by_target[name] += [
            make_frame(minute, target_id=name, **changes) for minute in minutes
        ]

    def again(self, observation: Observation) -> Observation:
        """Read an observation again.

        Returns
        -------
        observation : `Observation`
            The observation as it is now.
        """
        return self.planner.observations.get(observation.id)

    def record_frames(self, *names: str) -> list[str]:
        """Do what a download does after new frames came in.

        Returns
        -------
        observation_ids : `list` [`str`]
            What it wrote.
        """
        return record_captured_observations(self.butler, self.library, names, self.now)

    def store_run(
        self, observation: Observation, first_minute: int, last_minute: int, **changes: object
    ) -> None:
        """Store that the app took an observation."""
        values = {
            "started_at": NIGHT_START + timedelta(minutes=first_minute),
            "ended_at": NIGHT_START + timedelta(minutes=last_minute),
            "is_open": False,
            "process_id": 1,
        }

        def add(records: PlanRecords) -> None:
            """Add the run."""
            records.observations[observation.id].runs.append(ObservationRun(**{**values, **changes}))

        self.butler.change_plan(add)


def row(count: int = 20, **changes: object) -> ExposureRequest:
    """Build a row of luminance exposures.

    Returns
    -------
    row : `ExposureRequest`
        The row.
    """
    values = {"frame_type": "LIGHT", "filter": "Luminance", "exposure_s": 60.0, "count": count}
    return ExposureRequest(**{**values, **changes})


@pytest.fixture
def night(tmp_path: object, monkeypatch: pytest.MonkeyPatch) -> Night:
    """Build a planner over an isolated database.

    Returns
    -------
    night : `Night`
        The planner, the library and the clock.
    """
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: tmp_path / "config.toml")
    config = AppConfiguration()
    config.update_config({"Wayfinding Library": {"path": str(tmp_path / "wayfinding_library")}})
    return Night(DiskButler(app_config=config), monkeypatch)


def test_the_worked_example_shares_the_frames_between_two_visits(night: Night) -> None:
    """M 106, M 57, M 106 again: 20 frames fill the first, 12 the second."""
    visits = [night.plan(), night.plan("M 57", 5), night.plan()]
    package = night.planner.packages.create(NIGHT, visits)
    assert [item.target_id for item in package.observations] == ["M 106", "M 57", "M 106"]
    assert [item.status for item in package.observations] == ["planned"] * 3

    night.take("M 106", *range(20), *range(60, 72))
    night.take("M 57", *range(30, 35))
    night.now = NIGHT_START + timedelta(minutes=75)
    tonight = night.planner.packages.get(package.id)
    assert [item.status for item in tonight.observations] == ["complete", "complete", "running"]
    assert tonight.status == "running"

    night.now = NEXT_DAY
    first, between, second = night.planner.packages.query(night=NIGHT)[0].observations
    assert (first.status, first.captured.frame_count, first.captured.planned_fraction) == (
        "complete",
        20,
        1.0,
    )
    assert (between.status, between.captured.frame_count) == ("complete", 5)
    assert (second.status, second.captured.frame_count) == ("incomplete", 12)
    assert second.captured.planned_fraction == pytest.approx(0.6)
    assert second.reason == "The night ended after 12 of 20 exposures."
    assert len(second.frames) == 12
    assert night.planner.packages.get(package.id).status == "incomplete"


def test_frames_the_app_took_go_to_the_visit_that_ran(night: Night) -> None:
    """The second visit ran, so its frames do not fill the first."""
    first, second = night.plan(), night.plan()
    night.planner.packages.create(NIGHT, [first, second])
    night.store_run(first, 0, 5, stop_reason="Stopped by you.")
    night.store_run(second, 60, 65)
    night.take("M 106", 1, 2, 61, 62, 63)
    night.now = NIGHT_START + timedelta(hours=3)

    first, second = night.again(first), night.again(second)
    assert (first.captured.frame_count, second.captured.frame_count) == (2, 3)
    assert first.status == "incomplete"
    assert first.reason == "Stopped by you. 2 of 20 exposures were taken."


def test_a_failed_capture_is_not_complete(night: Night) -> None:
    """The status comes from the frames, not from the end of the run."""
    observation = night.plan(count=5)
    night.planner.packages.create(NIGHT, [observation])
    night.store_run(observation, 0, 3, frames_taken=[2], stop_reason="Camera offline.")
    night.now = NIGHT_START + timedelta(minutes=30)

    observation = night.again(observation)
    assert observation.status == "incomplete"
    assert observation.reason == "Camera offline. 2 of 5 exposures were taken."


def test_frames_on_the_telescope_computer_are_named_in_the_reason(night: Night) -> None:
    """The app took all of them, and the download has not run yet."""
    observation = night.plan(count=5)
    night.planner.packages.create(NIGHT, [observation])
    night.store_run(observation, 0, 5, frames_taken=[5])
    night.now = NIGHT_START + timedelta(minutes=30)

    observation = night.again(observation)
    assert observation.status == "planned"
    assert observation.reason == (
        "Waiting for download. The app took 5 pictures that are not in the library yet."
    )
    with pytest.raises(ConflictError, match="has pictures"):
        night.planner.observations.update(observation, exposures=[row(9)])


def test_a_frame_set_aside_leaves_the_observation_incomplete(night: Night) -> None:
    """It still counts as taken, but not as kept."""
    first, second = night.plan(count=3), night.plan(count=3)
    night.planner.packages.create(NIGHT, [first, second])
    night.take("M 106", 0, 2, 60, 61, 62)
    night.take("M 106", 1, excluded=True)
    night.now = NEXT_DAY

    first, second = night.again(first), night.again(second)
    assert (first.captured.frame_count, first.captured.frames_excluded, first.captured.exposure_s) == (
        3,
        1,
        120,
    )
    assert (first.status, second.status) == ("incomplete", "complete")


def test_a_night_can_have_one_package(night: Night) -> None:
    """The second one is refused, and so is moving another to the night."""
    night.planner.packages.create(NIGHT)
    with pytest.raises(ConflictError, match="already has a package"):
        night.planner.packages.create(NIGHT)
    other = night.planner.packages.create("2026-10-25")
    with pytest.raises(ConflictError, match="already has a package"):
        night.planner.packages.update(other, night=NIGHT)
    assert night.planner.packages.update(other, night="2026-10-26").night == "2026-10-26"
    assert [package.night for package in night.planner.packages.query()] == ["2026-10-26", NIGHT]


def test_a_package_takes_the_whole_new_list(night: Night) -> None:
    """Add, reorder and take out, all with one list of observations."""
    first, second = night.plan(), night.plan("M 57")
    package = night.planner.packages.create(NIGHT, [first])
    package = night.planner.packages.update(package, observations=[second, *package.observations])
    assert [item.id for item in package.observations] == [second.id, first.id]
    assert {item.night for item in package.observations} == {NIGHT}

    package = night.planner.packages.update(package, observations=[package.observations[0]])
    left_out = night.again(first)
    assert (left_out.package_id, left_out.night, left_out.status) == (None, None, "planned")


def test_a_package_refuses_what_it_cannot_hold(night: Night) -> None:
    """The same one twice, one of another night, one that is not stored."""
    observation = night.plan()
    package = night.planner.packages.create(NIGHT, [observation])
    other = night.planner.packages.create("2026-10-25")
    with pytest.raises(InvalidArgumentError, match="there twice"):
        night.planner.packages.update(package, observations=[observation, observation])
    with pytest.raises(ConflictError, match="another night"):
        night.planner.packages.update(other, observations=[observation])
    with pytest.raises(NotFoundError):
        night.planner.packages.update(other, observations=[observation.model_copy(update={"id": "gone"})])


def test_an_observation_with_pictures_stays_as_it_is(night: Night) -> None:
    """No new plan, no removal, no delete; notes may change."""
    observation = night.plan()
    package = night.planner.packages.create(NIGHT, [observation])
    night.take("M 106", 0)
    observation = night.again(observation)

    with pytest.raises(ConflictError, match="plan the target again"):
        night.planner.observations.update(observation, exposures=[row(40)])
    with pytest.raises(ConflictError, match="stays in the package"):
        night.planner.packages.update(package, observations=[])
    with pytest.raises(ConflictError, match="cannot be deleted"):
        night.planner.observations.delete(observation)
    with pytest.raises(ConflictError, match="has run"):
        night.planner.packages.delete(package)
    assert night.planner.observations.update(observation, notes="Windy.").notes == "Windy."

    # To take more, the target is planned again and comes last.
    package = night.planner.packages.get(package.id)
    more = night.planner.packages.update(package, observations=[*package.observations, night.plan()])
    assert [item.captured is not None for item in more.observations] == [True, False]


def test_a_stale_copy_is_refused(night: Night) -> None:
    """The error names the stored revision."""
    observation = night.plan()
    night.planner.observations.update(observation, notes="first")
    with pytest.raises(ConflictError) as refused:
        night.planner.observations.update(observation, notes="second")
    assert refused.value.details["current_revision"] == 1

    package = night.planner.packages.create(NIGHT)
    night.planner.packages.update(package, checklist=[ChecklistItem(rule="flats_noisy")])
    with pytest.raises(ConflictError):
        night.planner.packages.update(package, checklist=[])


def test_the_plan_holds_everything_that_was_given(night: Night) -> None:
    """Each part of a plan is stored, changed and cleared by its name."""
    observation = night.planner.observations.create(
        night.target(),
        [row(3)],
        dither=DitherConfig(enabled=True, every_n_frames=2),
        minimum_altitude_deg=30.0,
        timing=ObservationTiming.START_AT,
        timing_at="2026-10-25T02:00:00",
        framing=Framing(center_ra_deg=184.7, center_dec_deg=47.3),
        notes="Dust lanes.",
    )
    observation = night.again(observation)
    assert observation.configuration_id == SETUP
    assert observation.plan.exposure_s == pytest.approx(180.0)
    assert observation.plan.dither.every_n_frames == 2
    assert observation.plan.timing == ObservationTiming.START_AT
    assert observation.plan.timing_at == datetime.fromisoformat("2026-10-25T02:00:00+00:00")
    assert observation.plan.framing.center_ra_deg == pytest.approx(184.7)

    observation = night.planner.observations.update(observation, dither=None, exposures=[row(4)])
    assert observation.plan.dither is None
    assert observation.plan.minimum_altitude_deg == pytest.approx(30.0)
    assert observation.plan.exposures[0].count == 4


@pytest.mark.parametrize(
    "change",
    [
        lambda planner, item: planner.observations.update(item),
        lambda planner, item: planner.observations.update(item, color="red"),
        lambda planner, item: planner.observations.update(item, status="complete"),
        lambda planner, item: planner.observations.update(item, minimum_altitude_deg=200.0),
        lambda planner, item: planner.observations.create("M 106"),
        lambda planner, item: planner.observations.query(status="done"),
        lambda planner, item: planner.observations.query(order_by="name"),
        lambda planner, item: planner.packages.create("tonight"),
    ],
)
def test_a_value_that_makes_no_sense_is_refused(
    night: Night, change: Callable[[Planner, Observation], object]
) -> None:
    """An unknown name, status, order or night, or a bad number."""
    with pytest.raises(InvalidArgumentError):
        change(night.planner, night.plan())


def test_observations_and_packages_are_deleted(night: Night) -> None:
    """A package goes and its observations stay; an observation goes."""
    observation = night.plan()
    package = night.planner.packages.create(NIGHT, [observation])
    assert night.planner.packages.delete(package).items == [package.id]
    observation = night.again(observation)
    assert (observation.night, observation.status) == (None, "planned")
    assert night.planner.observations.delete(observation).outcome == "deleted"
    assert night.again(observation) is None
    with pytest.raises(NotFoundError):
        night.planner.observations.delete(observation)


def test_a_suggestion_is_accepted_dismissed_and_brought_back(night: Night) -> None:
    """The status changes; putting it in a package accepts it too."""
    record = SuggestionRecord(reason="An hour helps.", confidence="estimate")
    stored = [
        StoredObservation(
            id=name, target_id="M 57", state="suggested", suggestion=record, created_at=AFTERNOON
        )
        for name in ("one", "two")
    ]

    def add(records: PlanRecords) -> None:
        """Store the suggestions."""
        records.observations.update({item.id: item for item in stored})

    night.butler.change_plan(add)
    observations = night.planner.observations
    one = observations.get("one")
    assert (one.status, one.reason, one.suggestion.confidence) == ("suggested", "An hour helps.", "estimate")

    one = observations.update(one, status="dismissed")
    assert [item.id for item in observations.query(status="suggested")] == ["two"]
    one = observations.update(one, status="suggested")
    one = observations.update(one, exposures=[row(3)])
    assert (one.status, one.suggestion.reason) == ("planned", "An hour helps.")
    with pytest.raises(ConflictError):
        observations.update(one, status="dismissed")

    package = night.planner.packages.create(NIGHT, [observations.get("two")])
    assert package.observations[0].status == "planned"


def test_a_night_ekos_ran_without_a_plan_gets_an_observation(night: Night) -> None:
    """The oldest fitting plan takes the night; else a new one is made."""
    night.now = NEXT_DAY
    night.take("M 57", 0, 1)
    assert len(night.record_frames("M 57", "M 106")) == 1
    assert night.record_frames("M 57", "M 106") == []
    (found,) = night.planner.observations.query(night=NIGHT)
    assert (found.target_id, found.status, found.reason) == ("M 57", "complete", "Taken without a plan.")
    assert found.captured.planned_fraction is None


def test_a_waiting_plan_takes_the_night_it_was_photographed(night: Night) -> None:
    """Only a plan that asks for such a frame does."""
    other_filter = night.planner.observations.create(night.target(), [row(5, filter="Ha")])
    waiting, newer = night.plan(), night.plan()
    night.take("M 106", 0, 1)

    assert night.record_frames("M 106") == [waiting.id]
    assert night.again(waiting).captured.frame_count == 2
    assert [night.again(item).night for item in (other_filter, newer)] == [None, None]


def test_frames_older_than_a_plan_do_not_use_it_up(night: Night) -> None:
    """The past is recorded without a plan; the new plan stays open."""
    night.take("M 106", 0)
    night.now = NEXT_DAY
    waiting = night.plan()
    night.record_frames("M 106")
    assert night.again(waiting).night is None


def test_query_filters_and_orders(night: Night) -> None:
    """By target, night, status, time range and order."""
    first, second = night.plan(), night.plan("M 57")
    night.planner.packages.create(NIGHT, [first, second])
    waiting = night.plan()
    night.take("M 57", 0)
    night.take("M 106", 30)
    night.now = NEXT_DAY
    query = night.planner.observations.query

    assert [item.id for item in query(target=night.target("M 57"))] == [second.id]
    assert [item.id for item in query(night=NIGHT, order_by="time")] == [second.id, first.id]
    assert [item.id for item in query(status=["planned", "suggested"])] == [waiting.id]
    assert query(until="2026-10-23").total == 0
    page = query(limit=1)
    assert (len(page), page.total) == (1, 3)


def test_the_checklist_is_ticked_and_keeps_its_history(night: Night) -> None:
    """A new time on an item is a tick; a repeated item is not added."""
    package = night.planner.packages.create(NIGHT)
    package = night.planner.packages.update(
        package, checklist=[ChecklistItem(rule="flats_noisy"), ChecklistItem(rule="flats_noisy")]
    )
    (item,) = package.checklist
    assert item.label
    for hour in (1, 2):
        item = item.model_copy(update={"ticked_at": NIGHT_START + timedelta(hours=hour)})
        package = night.planner.packages.update(package, checklist=[item])
        (item,) = package.checklist
    assert len(item.tick_history) == 2
    assert night.planner.packages.update(package, checklist=[]).checklist == []


def test_an_unreadable_target_says_so(night: Night) -> None:
    """A night whose frames cannot be read is not called empty."""
    observation = night.plan()
    night.planner.packages.create(NIGHT, [observation])
    night.library.read_failures.add("M 106")
    night.now = NEXT_DAY
    assert "could not be read" in night.again(observation).reason


def test_a_package_refuses_a_setting_the_camera_never_had(
    night: Night, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The camera's profile knows gain 100 with offset 10 only."""
    noise = [SimpleNamespace(gain="100", offset="10", binning="1x1")]
    use_camera_profile(
        monkeypatch,
        SimpleNamespace(camera_name="Test Camera", is_generic_fallback=False, sensor_noise=noise),
    )
    good, bad = (
        night.planner.observations.create(night.target(), [row(2, gain=gain, offset=10)])
        for gain in (100, 250)
    )
    package = night.planner.packages.create(NIGHT, [good])
    with pytest.raises(InvalidArgumentError, match="gain setting 100"):
        night.planner.packages.update(package, observations=[good, bad])
    assert len(night.planner.packages.get(package.id).observations) == 1


def test_a_package_needs_equipment(night: Night) -> None:
    """With no equipment given and no default, the error says what to do."""
    night.library.equipment.get_default = lambda: None
    with pytest.raises(ConfigurationError, match="Settings"):
        night.planner.packages.create(NIGHT)


def test_a_download_records_the_nights_of_the_new_frames(
    night: Night, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The night is there right after the copy; a failure is only logged."""
    from wayfindinglib.tasks.control_tasks import remote_sync

    context = SimpleNamespace(butler=night.butler, astrometrics=night.library, night_session=SessionMemory())
    monkeypatch.setattr(remote_sync, "_sync_folder", lambda *_arguments: {"success": True})
    monkeypatch.setattr(
        remote_sync.tasks, "sync_all_remote_folders", lambda *_arguments: {"succeeded": ["Bias", "M 57"]}
    )
    monkeypatch.setattr(remote_sync, "registered_job", lambda **_options: contextlib.nullcontext())

    night.take("M 106", 0)
    remote_sync.download_frames(context, night.target())
    night.take("M 57", 0)
    remote_sync.download_frames(context)
    assert {item.target_id for item in night.planner.observations.query()} == {"M 106", "M 57"}

    def refuse(*_arguments: object) -> None:
        """Fail as a locked database does.

        Raises
        ------
        OSError
            Always.
        """
        raise OSError("disk full")

    monkeypatch.setattr(remote_sync, "record_captured_observations", refuse)
    assert remote_sync.download_frames(context, night.target()).success is True


def test_a_time_goes_with_its_timing_and_only_then(night: Night) -> None:
    """It is needed, refused, kept or cleared."""
    observations = night.planner.observations
    for values in ({"timing": ObservationTiming.FINISH_BY}, {"timing_at": "2026-10-25T02:00:00"}):
        with pytest.raises(InvalidArgumentError):
            observations.create(night.target(), [row(3)], **values)
    observation = observations.create(
        night.target(), [row(3)], timing="FINISH_BY", timing_at="2026-10-25T02:00:00"
    )

    observation = observations.update(observation, timing=ObservationTiming.START_AT)
    assert observation.plan.timing_at is not None
    observation = observations.update(observation, timing=ObservationTiming.SOONEST)

    assert (observation.plan.timing, observation.plan.timing_at) == (ObservationTiming.SOONEST, None)


@pytest.mark.parametrize(
    ("start", "timing"),
    [("2026-10-25T02:00:00Z", ObservationTiming.START_AT), (None, ObservationTiming.SOONEST)],
)
def test_a_plan_stored_with_a_fixed_start_keeps_its_time(
    start: str | None, timing: ObservationTiming
) -> None:
    """The old field is read as a start at that time."""
    plan = ObservationPlan.model_validate({"exposures": [], "start_at": start})

    assert plan.timing == timing
    assert plan.timing_at == (None if start is None else datetime.fromisoformat("2026-10-25T02:00:00+00:00"))


def test_an_observation_says_which_calibration_rows_it_lacks(night: Night) -> None:
    """Until the library holds the frames, or the plan asks for them."""
    night.library.config = SimpleNamespace(get_minimum_calibration_frames=lambda: 3)
    night.library.calibration = SimpleNamespace(query=lambda kind: [])
    observation = night.plan()

    missing = observation.missing_calibration

    assert [(row.frame_type.value, row.exposure_s, row.count) for row in missing] == [
        ("DARK", 60.0, 30),
        ("FLAT", 1.0, 30),
    ]
    observation = night.planner.observations.update(
        observation, exposures=[*observation.plan.exposures, *missing]
    )
    assert observation.missing_calibration == []


def test_an_unreadable_library_calls_nothing_missing(night: Night) -> None:
    """No false alarm."""
    assert night.plan().missing_calibration == []
