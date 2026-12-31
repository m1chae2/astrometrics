"""Purpose: Test the RPC methods of the night's plan and their events.

Description: The plan service is the adapter between the RPC route and the
planning library. The tests use the real planner over a temporary store and a
stand-in library, and check that each method is served, that ids and JSON
become the library's objects, that every write announces itself once and a
refused one not at all, and that a target can be added to tonight twice.
"""

import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.time import Time

from astrometricslib import AppConfiguration, Target
from astrometricslib.exceptions import ConflictError, InvalidArgumentError, NotFoundError
from backend.public_interface import RPC_METHODS, UI_EVENTS
from backend.routers import rpc_router
from backend.services.data.stellar_service import StellarService
from backend.services.infrastructure.library_call_service import LibraryCallService
from backend.services.observatory.plan_service import PlanService
from backend.services.observatory.plan_views import (
    Observation,
    ObservationChip,
    add_chips,
    label_observation,
    label_schedule,
)
from backend.services.rpc_protocol import serialize_rpc_result
from wayfindinglib import ExposureRequest
from wayfindinglib.api.planner import Planner
from wayfindinglib.observation.planning import planning_context
from wayfindinglib.shared.test.frame_library_helpers import FakeLibrary

ROWS = [{"frame_type": "LIGHT", "filter": "Luminance", "exposure_s": 60.0, "count": 5}]
"""One exposure row as the app sends it."""


class _Sockets:
    """A stand-in socket manager that records the events it is given."""

    def __init__(self) -> None:
        """Start with no events."""
        self.events: list[tuple[str, dict]] = []

    def broadcast_ui_event_sync(self, action: str, payload: dict | None = None) -> None:
        """Record one event."""
        self.events.append((action, payload or {}))

    def kinds(self) -> list[tuple[str, Any]]:
        """Give each event's name and what it says happened, then forget them.

        Returns
        -------
        kinds : `list` [`tuple`]
            The events since the last call.
        """
        kinds = [(name, payload.get("kind", payload.get("changed"))) for name, payload in self.events]
        self.events.clear()
        return kinds


@pytest.fixture
def service(tmp_path: object, monkeypatch: pytest.MonkeyPatch) -> PlanService:
    """Build the service over the real planner and an in-memory library.

    Returns
    -------
    service : `PlanService`
        The service. ``service.sockets`` holds the events.
    """
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: tmp_path / "config.toml")
    config = AppConfiguration()
    config.update_config({
        "Wayfinding Library": {"path": str(tmp_path / "wayfinding_library")},
        "Observatory.Location": {"latitude": "40.0", "longitude": "-105.0", "elevation": "0"},
    })
    library = FakeLibrary({"M 81": [], "M 57": []})

    def create(name: str) -> Target:
        """Add a catalog target; an unknown name has no position.

        Returns
        -------
        target : `Target`
            The target.
        """
        library.frames_by_target[name] = []
        return Target(id=name, sky=None if name == "Nowhere" else SkyCoord(10.0, 20.0, unit="deg"))

    library.targets.create = create
    library.targets.delete = lambda target: library.frames_by_target.pop(target.id)
    library.targets.resolve = lambda name: None
    sockets = _Sockets()
    wayfinder = SimpleNamespace(planner=Planner(config, astrometrics=library), astrometrics=library)
    made = PlanService(wayfinder, sockets)
    made.sockets = sockets
    return made


def test_the_methods_and_the_events_are_declared_and_served() -> None:
    """Every plan method is in the public interface and has a handler."""
    methods = {
        "plan:current_schedule",
        "plan:edit_schedule",
        "plan:add_to_tonight",
        "plan:arrange_schedule",
        "plan:get_clouds",
        "plan:list_observations",
        "plan:create_observation",
        "plan:plan_again",
        "plan:edit_observation",
    }
    assert {name for name in RPC_METHODS if name.startswith("plan:")} == methods
    assert {name for name in rpc_router.HANDLERS if name.startswith("plan:")} == methods
    # The cloud forecast has a service of its own.
    of_the_plan = methods - {"plan:get_clouds"}
    assert all(hasattr(PlanService, rpc_router.HANDLERS[name][1]) for name in of_the_plan)
    assert {"plan:changed", "observations:changed"} <= {event.name for event in UI_EVENTS}


def test_reading_tonight_never_makes_a_schedule(service: PlanService) -> None:
    """With nothing planned the answer is empty and nothing is stored."""
    assert service.current_schedule() is None
    assert service.wayfinder.planner.schedules.query().total == 0
    assert service.sockets.events == []


def test_a_target_is_added_to_tonight_and_then_again(service: PlanService) -> None:
    """The second time it is planned again, with the same exposures."""
    observation = service.create_observation("M 81", ROWS, dither={"enabled": True, "every_n_frames": 2})
    assert service.sockets.kinds() == [("observations:changed", "created")]

    schedule = service.add_to_tonight(observation.id)
    assert [item.id for item in schedule.observations] == [observation.id]
    assert service.sockets.kinds() == [
        ("plan:changed", ["observations_changed"]),
        ("observations:changed", "planned"),
    ]

    schedule = service.add_to_tonight(observation.id)
    first, second = schedule.observations
    assert first.id != second.id
    assert first.plan == second.plan
    assert service.current_schedule().id == schedule.id


def test_the_schedule_is_reordered_and_cut(service: PlanService) -> None:
    """The list of ids is the new schedule; an unknown id is refused."""
    for name in ("M 81", "M 57"):
        schedule = service.add_to_tonight(service.create_observation(name, ROWS).id)
    first, second = (item.id for item in schedule.observations)
    schedule = service.edit_schedule(schedule.night, [second, first], schedule.revision)
    assert [item.id for item in schedule.observations] == [second, first]
    service.sockets.kinds()
    schedule = service.edit_schedule(schedule.night, [second], schedule.revision)
    assert service.sockets.kinds() == [
        ("plan:changed", ["observations_changed"]),
        ("observations:changed", "edited"),
    ]
    with pytest.raises(NotFoundError):
        service.edit_schedule(schedule.night, [first])
    with pytest.raises(NotFoundError):
        service.edit_schedule("2000-01-01", [])


def test_an_observation_is_edited_and_deleted(service: PlanService) -> None:
    """Each write announces once with its kind and the new revision."""
    observation = service.create_observation("M 81")
    service.sockets.events.clear()
    framing = {"center_ra_deg": 148.9, "center_dec_deg": 69.1}
    observation = service.edit_observation(
        observation.id, exposures=ROWS, framing=framing, notes="Low", expected_revision=0
    )
    assert (observation.plan.exposures[0].count, observation.notes) == (5, "Low")
    assert observation.plan.framing.center_ra_deg == pytest.approx(148.9)
    assert service.sockets.events == [
        (
            "observations:changed",
            {"observation_id": observation.id, "target_id": "M 81", "kind": "edited", "revision": 1},
        )
    ]
    service.sockets.events.clear()
    service.edit_observation(observation.id, delete=True)
    assert service.sockets.kinds() == [("observations:changed", "deleted")]
    assert service.list_observations() == []


def test_a_refused_write_announces_nothing(service: PlanService) -> None:
    """A stale revision, a bad value, a mixed call or an unknown id."""
    observation = service.create_observation("M 81")
    service.edit_observation(observation.id, notes="first")
    service.sockets.events.clear()
    with pytest.raises(ConflictError):
        service.edit_observation(observation.id, notes="second", expected_revision=0)
    with pytest.raises(InvalidArgumentError):
        service.edit_observation(observation.id, exposures=[{"count": 1}])
    with pytest.raises(InvalidArgumentError):
        service.edit_observation(observation.id, delete=True, notes="both")
    with pytest.raises(NotFoundError):
        service.edit_observation("gone", notes="x")
    assert service.sockets.events == []


def test_the_list_filters_by_status_target_and_night(service: PlanService) -> None:
    """The filters go to the library as its own objects."""
    service.create_observation("M 81")
    service.create_observation("M 57")
    assert [item.target_id for item in service.list_observations(target="m_81")] == ["M 81"]
    assert service.list_observations(status="suggested") == []
    assert service.list_observations(night="2026-12-22") == []
    assert len(service.list_observations(status=["planned", "suggested"], limit=1)) == 1


def test_a_catalog_name_becomes_a_target(service: PlanService) -> None:
    """A name nobody knows is refused and leaves nothing behind."""
    assert service.create_observation("NGC 7000").target_id == "NGC 7000"
    with pytest.raises(NotFoundError):
        service.create_observation("Nowhere")
    assert "Nowhere" not in service.wayfinder.astrometrics.frames_by_target


def test_the_reply_leaves_the_frames_out(service: PlanService) -> None:
    """A reply carries the counts; the frames are read with the target."""
    observation = service.create_observation("M 81", ROWS)
    reply = observation.model_dump(mode="json")
    assert "frames" not in reply
    assert reply["plan"]["exposure_s"] == pytest.approx(300.0)


@pytest.mark.parametrize(
    ("status", "reason", "chip"),
    [
        ("incomplete", "Alignment failure", ("alignment_failed", "Alignment failure", "warning")),
        ("incomplete", "Focus failure", ("focus_failed", "Focus failure", "warning")),
        ("incomplete", "Guiding failure", ("guiding_failed", "Guiding failure", "warning")),
        ("incomplete", "Failed", ("failed", "Failed", "warning")),
        ("incomplete", "No filter", ("no_filter", "No filter", "warning")),
        ("incomplete", "Too low", ("too_low", "Too low", "warning")),
        ("incomplete", "Left out", ("left_out", "Left out", "warning")),
        ("incomplete", "Skipped", ("skipped", "Skipped", "neutral")),
        ("incomplete", "The night ended after 1 of 8 exposures.", ("incomplete", "Incomplete", "warning")),
        ("complete", "Every planned exposure was taken.", ("complete", "Done", "ok")),
        ("running", "The telescope is taking it now.", ("running", "Running", "info")),
    ],
)
def test_each_reply_carries_the_one_thing_to_say(
    service: PlanService, status: str, reason: str, chip: tuple[str, str, str]
) -> None:
    """The chip is sent with the observation, the library's sentence is not."""
    added = service.add_to_tonight(service.create_observation("M 57").id).observations[0]
    record = added.model_copy(update={"status": status, "reason": reason})
    schedule = service.current_schedule()
    changed = label_schedule(schedule.model_copy(update={"observations": [record]}))

    sent = serialize_rpc_result(changed)["observations"][0]

    assert (sent["chip"]["code"], sent["chip"]["label"], sent["chip"]["tone"]) == chip
    assert "reason" not in sent


def _observation(target: str, **values: Any) -> Observation:
    """Give an observation in the apps' form that waits for its turn.

    Returns
    -------
    observation : `Observation`
        With one row of five pictures, none taken.
    """
    row = {"frame_type": "LIGHT", "exposure_s": 60, "count": 5}
    left = {"filter": "None", "exposure_s": 60, "frames_taken": 0, "frames_planned": 5, "time_s": 300}
    base = {
        "id": target,
        "target_id": target,
        "status": "planned",
        "plan": {"exposures": [row]},
        "remaining": {"time_s": 300, "exposures": [left]},
    }
    return Observation.model_validate(base | values)


AT = datetime(2026, 12, 29, 4, 20, tzinfo=UTC)


@pytest.mark.parametrize(
    ("kind", "at", "chip"),
    [
        ("before_dark", AT, ("Before dark", "error", None)),
        ("after_dawn", AT, ("After dawn", "error", None)),
        ("not_up", AT, ("Not up yet", "warning", None)),
        ("sets", AT, ("Sets at", "warning", AT)),
        ("late", AT, ("Ends", "warning", AT)),
        ("near_sun", None, None),
    ],
)
def test_a_problem_with_the_place_in_the_night_is_said(kind: str, at: datetime | None, chip: Any) -> None:
    """Red for what spoils the pictures, and a time where one belongs."""
    item = _observation("M 81", problem_kind=kind, problem_at_utc=at)
    add_chips([item])
    said = item.chip and (item.chip.label, item.chip.tone, item.chip.at_utc)
    assert said == chip


@pytest.mark.parametrize("set_start", [True, False])
def test_the_one_that_cuts_the_other_off_interrupts(set_start: bool) -> None:
    """It is the one with a set start, else the later one. Both are red."""
    plan = {"exposures": [{"frame_type": "LIGHT", "exposure_s": 60, "count": 5}]}
    timing = {"timing": "START_AT", "timing_at": AT} if set_start else {}
    first = _observation(
        "M 81", problem_kind="overlaps", problem_target="M 57", expected_start_utc=AT, plan=plan
    )
    second = _observation(
        "M 57",
        problem_kind="overlaps",
        problem_target="M 81",
        expected_start_utc=AT + timedelta(hours=-1 if set_start else 1),
        plan=plan | timing,
    )
    add_chips([first, second])
    assert (first.chip.label, first.chip.tone) == ("Interrupted by M 57", "error")
    assert (second.chip.label, second.chip.tone) == ("Interrupts M 81", "error")


def test_pictures_still_on_the_telescope_are_said_and_fix_the_plan() -> None:
    """Every picture was taken, though none is in the library yet."""
    row = {"filter": "None", "exposure_s": 60, "frames_taken": 5, "frames_planned": 5, "time_s": 0}
    item = label_observation(_observation("M 82", remaining={"time_s": 0, "exposures": [row]}))
    assert (item.chip.code, item.chip.label) == ("waiting_for_download", "Not downloaded")
    assert item.is_plan_fixed
    waiting = label_observation(_observation("M 82"))
    assert waiting.chip is None
    assert not waiting.is_plan_fixed


@pytest.fixture
def before_dusk(monkeypatch: pytest.MonkeyPatch) -> datetime:
    """Hold the clock at an afternoon; after dawn nothing can be planned.

    Returns
    -------
    now : `datetime`
        The time the planner reads.
    """
    now = datetime(2026, 12, 25, 22, 0, tzinfo=UTC)
    monkeypatch.setattr(planning_context, "utc_now", lambda: now)
    monkeypatch.setattr(time, "time", now.timestamp)
    return now


@pytest.mark.usefixtures("before_dusk")
def test_tonight_waits_for_darkness(service: PlanService) -> None:
    """The expected start comes from the library's Sun and target altitudes."""
    service.wayfinder.astrometrics.targets.get = lambda name: Target(
        id=name, sky=SkyCoord(10.0, 41.0, unit="deg")
    )
    exposure = {"frame_type": "LIGHT", "filter": "Luminance", "exposure_s": 60, "count": 10}
    observation = service.create_observation("M 81", exposures=[exposure])

    (member,) = service.add_to_tonight(observation.id).observations

    times = service.night_times()
    assert member.expected_end_utc > member.expected_start_utc
    # The exact dark time, or later where the target is not yet up.
    dark = times.get("dark_starts_utc")
    assert dark is None or member.expected_start_utc >= dark - timedelta(seconds=1)


def test_tonight_carries_the_nights_times(service: PlanService) -> None:
    """Sunset, full darkness and sunrise come in order from the library."""
    service.add_to_tonight(service.create_observation("M 81").id)

    schedule = service.current_schedule()

    assert schedule.sunset_utc < schedule.dark_starts_utc < schedule.dark_ends_utc < schedule.sunrise_utc


@pytest.mark.parametrize("hour", range(0, 24, 3))
def test_the_night_is_whole_at_any_hour_in_any_time_zone(
    service: PlanService, monkeypatch: pytest.MonkeyPatch, hour: int
) -> None:
    """The night follows the Sun at the telescope, not this computer."""
    monkeypatch.setenv("TZ", "Pacific/Auckland" if hour % 2 else "UTC")
    if hasattr(time, "tzset"):
        time.tzset()
    now = datetime(2026, 12, 25, hour, 50, tzinfo=UTC)

    monkeypatch.setattr(planning_context, "utc_now", lambda: now)
    monkeypatch.setattr(time, "time", now.timestamp)

    times = service.night_times()

    order = [times[name] for name in ("sunset_utc", "dark_starts_utc", "dark_ends_utc", "sunrise_utc")]
    assert order == sorted(order)
    assert now < order[-1] < now + timedelta(hours=25)
    assert order[-1] - order[0] < timedelta(hours=16)
    monkeypatch.undo()
    if hasattr(time, "tzset"):
        time.tzset()


def test_tonight_merges_the_darks_and_names_what_is_missing(service: PlanService) -> None:
    """Equal dark rows of two targets are one, with the larger count."""
    light = {"frame_type": "LIGHT", "filter": "Luminance", "exposure_s": 60, "count": 5}
    for name, count in (("M 81", 10), ("M 57", 20)):
        dark = {"frame_type": "DARK", "exposure_s": 60, "count": count}
        service.add_to_tonight(service.create_observation(name, exposures=[light, dark]).id)

    schedule = service.current_schedule()

    assert [(row.exposure_s, row.count, row.frames_taken) for row in schedule.night_darks] == [(60.0, 20, 0)]
    labels = {item.chip.label for item in schedule.observations if item.chip}
    assert "No darks" not in " ".join(labels)


def test_each_listed_time_says_how_it_lies_in_the_dark(service: PlanService) -> None:
    """The finished facts for the words, worked out with the real planner."""
    stellar = StellarService.__new__(StellarService)
    stellar._wayfinder, stellar._dark_kept = service.wayfinder, None
    report = service.wayfinder.planner.sky.get_visibility([
        Target(id="up", sky=SkyCoord(0.0, 89.0, unit="deg")),
        Target(id="never", sky=SkyCoord(0.0, -89.0, unit="deg")),
    ])
    entries = stellar._with_night_kind([entry.model_dump(mode="json") for entry in report.objects])
    assert [entry["observable_kind"] for entry in entries] == ["all_night", "not_tonight"]


@pytest.mark.usefixtures("before_dusk")
def test_a_target_twice_in_a_row_has_one_setup(service: PlanService) -> None:
    """The second card follows the first; a later visit is set up again."""
    service.wayfinder.astrometrics.targets.get = lambda name: Target(
        id=name, sky=SkyCoord(10.0, 80.0, unit="deg")
    )
    light = {"frame_type": "LIGHT", "filter": "Luminance", "exposure_s": 60, "count": 5}
    for name in ("M 81", "M 81", "M 57", "M 81"):
        service.add_to_tonight(service.create_observation(name, exposures=[light]).id)

    schedule = service.current_schedule()

    first, second = schedule.observations[:2]
    assert second.expected_start_utc == first.expected_end_utc
    assert [event.kind for event in schedule.night_events].count("setup") == 3


def test_tonight_carries_the_moon_and_the_meridian_flip(service: PlanService, before_dusk: datetime) -> None:
    """The night has its Moon, and a target crossing the meridian its flip."""
    night = service.night_times()
    crossing = max(before_dusk, night["dark_starts_utc"]) + timedelta(minutes=90)
    location = service.wayfinder.planner.sky.get_visibility([]).site
    ra_deg = Time(crossing).sidereal_time("apparent", longitude=location.longitude_deg * u.deg).deg
    service.wayfinder.astrometrics.targets.get = lambda name: Target(
        id=name, sky=SkyCoord(ra_deg, 80.0, unit="deg")
    )
    light = {"frame_type": "LIGHT", "filter": "Luminance", "exposure_s": 60, "count": 180}
    service.add_to_tonight(service.create_observation("M 81", exposures=[light]).id)

    schedule = service.current_schedule()

    moon = schedule.moon
    assert 0.0 <= moon.illumination_percent <= 100.0
    assert moon.up_at_sunset in (True, False)
    assert schedule.observations[0].moon_is_close in (True, False)
    for moment in (moon.rise_utc, moon.set_utc):
        assert moment is None or schedule.sunset_utc < moment < schedule.sunrise_utc
    (member,) = schedule.observations
    assert 0.0 <= member.moon_distance_deg <= 180.0
    (event,) = [event for event in schedule.night_events if event.kind == "target"]
    delay = event.meridian_flip_utc - crossing
    assert timedelta(0) < delay < timedelta(minutes=20)


def test_the_moon_is_given_with_nothing_planned(service: PlanService) -> None:
    """No schedule and no observation are needed, and it is worked out once."""
    assert service.current_schedule() is None

    moon = service.night_moon()

    assert 0.0 <= moon.illumination_percent <= 100.0
    times = service.night_times()
    assert moon.rise_utc is None or times["sunset_utc"] < moon.rise_utc < times["sunrise_utc"]
    assert service.night_moon() == moon


def test_the_words_counted_are_those_of_the_observation_being_taken(service: PlanService) -> None:
    """Not those of an earlier one of the same target that night."""
    since = datetime(2026, 12, 26, 3, tzinfo=UTC)

    def frame(minutes: int, verdict: str | None) -> SimpleNamespace:
        """Make a frame with a word.

        Returns
        -------
        frame : `SimpleNamespace`
            The parts that are read.
        """
        return SimpleNamespace(
            capture=SimpleNamespace(started_at=since + timedelta(minutes=minutes)),
            quality=SimpleNamespace(verdict=verdict),
        )

    frames = [frame(-30, "clouded"), frame(0, "good"), frame(5, "clouded"), frame(10, None)]
    service.wayfinder.astrometrics.targets.get = lambda name: SimpleNamespace(frames=frames)
    running = SimpleNamespace(
        status="running", target_id="M 81", captured=SimpleNamespace(started_at=since), frame_verdicts={}
    )
    earlier = SimpleNamespace(status="complete", target_id="M 81", captured=None, frame_verdicts={})

    service._count_verdicts([earlier, running])

    assert (earlier.frame_verdicts, running.frame_verdicts) == ({}, {"good": 1, "clouded": 1})


@pytest.mark.parametrize(
    ("taken_with", "planned_again"),
    [(["None", "None"], []), (["None", "Luminance"], ["Luminance"])],
    ids=["no filter", "mixed"],
)
def test_a_past_night_is_planned_again_without_the_filters_that_are_gone(
    service: PlanService, taken_with: list[str], planned_again: list[str]
) -> None:
    """Planning it again never fails over a filter."""
    earlier = service.create_observation(
        "M 81", exposures=[{**ROWS[0], "filter": name} for name in taken_with]
    )
    row = ExposureRequest(**ROWS[0])
    service._available_filters = lambda: [row.filter]
    service.wayfinder.planner._context.config.update_config({"Observatory.Filters": {"available": "L"}})

    again = service.plan_again(earlier.id)

    assert [item.filter.value for item in again.plan.exposures] == planned_again


def test_planning_again_keeps_the_note(service: PlanService) -> None:
    """The reason for a target is still true on the next night."""
    earlier = service.create_observation("M 81", exposures=[ROWS[0]])
    service.edit_observation(earlier.id, notes="Faint outer arm")

    assert service.plan_again(earlier.id).notes == "Faint outer arm"


def test_a_script_changes_a_schedule_with_what_it_read(service: PlanService) -> None:
    """``library:call`` gets records as plain JSON and hands models on."""
    calls = LibraryCallService(service.wayfinder.astrometrics, service.wayfinder)
    planner = service.wayfinder.planner
    rows = [ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=60.0, count=5)]
    observations = [
        planner.observations.create(service.wayfinder.astrometrics.targets.get(name), rows)
        for name in ("M 81", "M 57")
    ]
    night = planning_context.current_night(planning_context.utc_now())
    schedule = planner.schedules.create(night, observations)
    sent = serialize_rpc_result(schedule)

    changed = calls.call(
        "wayfinder", "planner.schedules.update", [sent], {"observations": sent["observations"][::-1]}
    )

    assert [item.target_id for item in changed.observations] == ["M 57", "M 81"]
    for wrong in ([{"nothing": 1}], "M 81"):
        with pytest.raises(InvalidArgumentError, match="observations"):
            calls.call("wayfinder", "planner.schedules.update", [sent], {"observations": wrong})


@pytest.mark.parametrize("zone", ["UTC", "Pacific/Auckland"])
def test_tonight_says_when_its_night_began_at_the_telescope(
    service: PlanService, monkeypatch: pytest.MonkeyPatch, before_dusk: datetime, zone: str
) -> None:
    """Noon by the Sun there, whatever zone this computer is in."""
    monkeypatch.setenv("TZ", zone)
    time.tzset()
    try:
        service.create_observation("M 81", ROWS)
        schedule = service.add_to_tonight(service.list_observations()[0].id)
    finally:
        monkeypatch.delenv("TZ")
        time.tzset()

    assert schedule.night_starts_utc is not None and schedule.sunset_utc is not None
    # The site is 105 degrees west, where the Sun's noon is about 19:00 UTC.
    assert schedule.night_starts_utc.hour in (18, 19)
    assert timedelta(hours=3) < schedule.sunset_utc - schedule.night_starts_utc < timedelta(hours=7)


def test_a_target_the_night_has_left_keeps_its_count(service: PlanService) -> None:
    """Broken off or finished, its pictures stay counted."""
    frames = [
        SimpleNamespace(
            capture=SimpleNamespace(started_at=datetime(2026, 10, 10, 3, 0, tzinfo=UTC)),
            quality=SimpleNamespace(verdict="good"),
        )
    ]
    reads: list[str] = []

    def get(name: str) -> SimpleNamespace:
        """Give the target and note that it was read.

        Returns
        -------
        target : `SimpleNamespace`
            The target with its frames.
        """
        reads.append(name)
        return SimpleNamespace(frames=frames)

    service.wayfinder.astrometrics.targets.get = get
    card = SimpleNamespace(
        id="a",
        target_id="M 81",
        status="running",
        captured=SimpleNamespace(started_at=datetime(2026, 10, 10, 2, 0, tzinfo=UTC)),
        frame_verdicts={},
    )
    service._count_verdicts([card])
    card.status, card.frame_verdicts = "incomplete", {}

    service._count_verdicts([card])

    assert card.frame_verdicts == {"good": 1}
    assert reads == ["M 81"]


def test_darks_the_session_saw_taken_count_before_they_are_here(service: PlanService) -> None:
    """A downloaded count is never lowered, nor a row overfilled."""
    rows = [*ROWS, {"frame_type": "DARK", "exposure_s": 5.0, "count": 3}]
    service.create_observation("M 81", rows)
    service.add_to_tonight(service.list_observations()[0].id)
    taken = []
    line = ("DARK", "", 5.0)
    for seen in ({}, {line: 2}, {line: 9}):
        service.darks_live = lambda seen=seen: seen
        taken.append(service.read_current_schedule().night_darks[0].frames_taken)

    assert taken == [0, 2, 3]


def test_the_plan_kept_for_the_next_start_has_the_chips(service: PlanService) -> None:
    """A kept plan is what the apps read until it is worked out again."""
    service.add_to_tonight(service.create_observation("M 57").id)
    kept: dict[str, Any] = {}

    def read(_name: str, _build: Any, dump: Any, load: Any) -> Any:
        """Give the plan as the next start reads it from the file.

        Returns
        -------
        schedule : `ObservationSchedule`
            The kept one.
        """
        schedule = service.current_schedule()
        schedule.observations[0].chip = ObservationChip(code="skipped", label="Skipped", tone="neutral")
        kept.update(dump(schedule))
        return load(kept)

    service._kept.read = read
    (observation,) = service.read_current_schedule().observations
    assert observation.chip.label == "Skipped"
