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
from backend.services.observatory.plan_service import PlanService, RunProgress, TargetSky
from backend.services.observatory.plan_views import label_package
from backend.services.observatory.run_times import Job, run_times
from backend.services.observatory.setup_clock import SetupClock
from backend.services.rpc_protocol import serialize_rpc_result
from wayfindinglib import ChecklistItem, ExposureRequest
from wayfindinglib.analytics.test.frame_library_helpers import FakeLibrary
from wayfindinglib.api.planner import Planner

ROWS = [{"frameType": "LIGHT", "filter": "Luminance", "exposureS": 60.0, "count": 5}]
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
    config.update_config({"Wayfinding Library": {"path": str(tmp_path / "wayfinding_library")}})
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
        "plan:current_package",
        "plan:edit_package",
        "plan:add_to_tonight",
        "plan:schedule",
        "plan:get_clouds",
        "plan:list_observations",
        "plan:create_observation",
        "plan:plan_again",
        "plan:edit_observation",
        "plan:refresh_suggestions",
        "plan:tick_checklist_item",
    }
    assert {name for name in RPC_METHODS if name.startswith("plan:")} == methods
    assert {name for name in rpc_router._HANDLERS if name.startswith("plan:")} == methods
    # The cloud forecast has a service of its own.
    of_the_plan = methods - {"plan:get_clouds"}
    assert all(hasattr(PlanService, rpc_router._HANDLERS[name][1]) for name in of_the_plan)
    assert {"plan:changed", "observations:changed"} <= {event.name for event in UI_EVENTS}


def test_reading_tonight_never_makes_a_package(service: PlanService) -> None:
    """With nothing planned the answer is empty and nothing is stored."""
    assert service.current_package() is None
    assert service.wayfinder.planner.packages.query().total == 0
    assert service.sockets.events == []


def test_a_target_is_added_to_tonight_and_then_again(service: PlanService) -> None:
    """The second time it is planned again, with the same exposures."""
    observation = service.create_observation("M 81", ROWS, dither={"enabled": True, "everyNFrames": 2})
    assert service.sockets.kinds() == [("observations:changed", "created")]

    package = service.add_to_tonight(observation.id)
    assert [item.id for item in package.observations] == [observation.id]
    assert service.sockets.kinds() == [
        ("plan:changed", ["observations_changed"]),
        ("observations:changed", "planned"),
    ]

    package = service.add_to_tonight(observation.id)
    first, second = package.observations
    assert first.id != second.id
    assert first.plan == second.plan
    assert service.current_package().id == package.id


def test_the_package_is_reordered_and_cut(service: PlanService) -> None:
    """The list of ids is the new package; an unknown id is refused."""
    for name in ("M 81", "M 57"):
        package = service.add_to_tonight(service.create_observation(name, ROWS).id)
    first, second = (item.id for item in package.observations)
    package = service.edit_package(package.id, [second, first], package.revision)
    assert [item.id for item in package.observations] == [second, first]
    service.sockets.kinds()
    package = service.edit_package(package.id, [second], package.revision)
    assert service.sockets.kinds() == [
        ("plan:changed", ["observations_changed"]),
        ("observations:changed", "edited"),
    ]
    with pytest.raises(NotFoundError):
        service.edit_package(package.id, [first])
    with pytest.raises(NotFoundError):
        service.edit_package("gone", [])


def test_an_observation_is_edited_and_deleted(service: PlanService) -> None:
    """Each write announces once with its kind and the new revision."""
    observation = service.create_observation("M 81")
    service.sockets.events.clear()
    framing = {"centerRaDeg": 148.9, "centerDecDeg": 69.1}
    observation = service.edit_observation(
        observation.id, exposures=ROWS, framing=framing, notes="Low", expected_revision=0
    )
    assert (observation.plan.exposures[0].count, observation.notes) == (5, "Low")
    assert observation.plan.framing.center_ra_deg == pytest.approx(148.9)
    assert service.sockets.events == [
        (
            "observations:changed",
            {"observationId": observation.id, "targetId": "M 81", "kind": "edited", "revision": 1},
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


def test_a_checklist_item_is_ticked(service: PlanService) -> None:
    """The tick is stored and announced; a bad time or item is refused."""
    package = service.add_to_tonight(service.create_observation("M 81").id)
    package = service.wayfinder.planner.packages.update(package, checklist=[ChecklistItem(rule="flats")])
    item_id = package.checklist[0].item_id
    service.sockets.events.clear()

    ticked = service.tick_checklist_item(package.id, item_id, package.revision, note="Done")
    assert ticked.checklist[0].ticked_at is not None
    assert ticked.checklist[0].note == "Done"
    assert service.sockets.kinds() == [("plan:changed", ["checklist_ticked"])]
    with pytest.raises(NotFoundError):
        service.tick_checklist_item(package.id, "gone")
    with pytest.raises(InvalidArgumentError):
        service.tick_checklist_item(package.id, item_id, ticked_at="yesterday")


def test_refresh_suggestions_hands_the_targets_to_the_worker(service: PlanService) -> None:
    """With a worker the refresh starts; without one it says so."""
    assert service.refresh_suggestions() == {"started": False}
    asked: list[Any] = []
    service._refresh_worker = SimpleNamespace(request=asked.append)
    assert service.refresh_suggestions(["M 81"]) == {"started": True}
    assert asked == [["M 81"]]


def test_the_reply_leaves_the_frames_out(service: PlanService) -> None:
    """A reply carries the counts; the frames are read with the target."""
    observation = service.create_observation("M 81", ROWS)
    reply = observation.model_dump(mode="json")
    assert "frames" not in reply
    assert reply["plan"]["exposure_s"] == pytest.approx(300.0)


@pytest.mark.parametrize(
    ("status", "reason", "label"),
    [
        ("incomplete", "Left out tonight: it could not be aligned.", "Alignment failure"),
        ("incomplete", "Left out tonight: it could not be focused.", "Focus failure"),
        ("incomplete", "Left out tonight: it could not be guided.", "Guiding failure"),
        ("incomplete", "Left out tonight: it could not be photographed.", "Failed"),
        (
            "incomplete",
            "Left out tonight: it needs the RED filter, which the filter wheel does not have.",
            "No filter",
        ),
        ("incomplete", "Left out tonight: it stays outside the altitude limits.", "Too low"),
        ("incomplete", "Left out tonight: it does something new.", "Left out"),
        ("incomplete", "Skipped by you after 1 of 8 pictures.", "Skipped"),
        ("incomplete", "The night ended after 1 of 8 exposures.", None),
        ("complete", "Every planned exposure was taken.", None),
    ],
)
def test_each_reply_says_why_a_target_was_left(
    service: PlanService, status: str, reason: str, label: str | None
) -> None:
    """The label is sent with the observation, also inside a package."""
    added = service.add_to_tonight(service.create_observation("M 57").id).observations[0]
    record = added.model_copy(update={"status": status, "reason": reason})
    package = service.current_package()
    changed = label_package(package.model_copy(update={"observations": [record]}))

    sent = serialize_rpc_result(changed)["observations"][0]

    assert sent["left_out_label"] == label
    assert serialize_rpc_result(service.list_observations())[0]["left_out_label"] is None


def test_a_filter_the_telescope_does_not_have_is_refused(service: PlanService) -> None:
    """A phone or a script can plan only the filters there are."""
    row = ExposureRequest(**ROWS[0])
    spectrum = ExposureRequest(**{**ROWS[0], "filter": "Star Analyzer 200"})
    service._available_filters = lambda: [row.filter, spectrum.filter]

    with pytest.raises(InvalidArgumentError, match="RED filter cannot be used: the telescope has L, SPEC"):
        service.create_observation("M 81", exposures=[{**ROWS[0], "filter": "Red"}])
    with pytest.raises(InvalidArgumentError, match="without a filter"):
        service.create_observation("M 81", exposures=[{**ROWS[0], "filter": "None"}])
    planned = service.create_observation("M 81", exposures=ROWS)
    with pytest.raises(InvalidArgumentError, match="RED"):
        service.edit_observation(planned.id, exposures=[{**ROWS[0], "filter": "Red"}])
    dark = {**ROWS[0], "frameType": "DARK", "filter": "None"}
    assert service.create_observation("M 57", exposures=[dark]).id


def test_tonight_waits_for_darkness(service: PlanService) -> None:
    """The expected start comes from the library's Sun and target altitudes."""
    service.wayfinder.astrometrics.targets.get = lambda name: Target(
        id=name, sky=SkyCoord(10.0, 41.0, unit="deg")
    )
    exposure = {"frameType": "LIGHT", "filter": "Luminance", "exposureS": 60, "count": 10}
    observation = service.create_observation("M 81", exposures=[exposure])

    (member,) = service.add_to_tonight(observation.id).observations

    samples = service._sky[2]["M 81"]
    dark = next(sample for sample in samples if sample.sun_deg <= -12.0 and sample.target_deg >= 0.0)
    assert member.expected_end_utc > member.expected_start_utc
    before = [sample for sample in samples if sample.at <= member.expected_start_utc]
    assert before[-1].sun_deg <= -12.0 or member.expected_start_utc == dark.at


def test_a_passed_time_is_refused(service: PlanService) -> None:
    """A fixed time must still lie ahead."""
    observation = service.create_observation("M 81")
    with pytest.raises(InvalidArgumentError, match="has passed"):
        service.edit_observation(observation.id, timing="START_AT", timing_at="2020-01-01T03:00:00+00:00")


def test_tonight_carries_the_nights_times(service: PlanService) -> None:
    """Sunset, full darkness and sunrise come in order from the library."""
    service.add_to_tonight(service.create_observation("M 81").id)

    package = service.current_package()

    assert package.sunset_utc < package.dark_starts_utc < package.dark_ends_utc < package.sunrise_utc


@pytest.mark.parametrize("hour", range(0, 24, 3))
def test_the_night_is_whole_at_any_hour_in_any_time_zone(
    service: PlanService, monkeypatch: pytest.MonkeyPatch, hour: int
) -> None:
    """The night follows the Sun at the telescope, not this computer."""
    monkeypatch.setenv("TZ", "Pacific/Auckland" if hour % 2 else "UTC")
    if hasattr(time, "tzset"):
        time.tzset()
    now = datetime(2026, 12, 25, hour, 50, tzinfo=UTC)

    times = service._night_times(now)

    order = [times[name] for name in ("sunset_utc", "dark_starts_utc", "dark_ends_utc", "sunrise_utc")]
    assert order == sorted(order)
    assert now < order[-1] < now + timedelta(hours=25)
    assert order[-1] - order[0] < timedelta(hours=16)
    monkeypatch.undo()
    if hasattr(time, "tzset"):
        time.tzset()


def test_tonight_merges_the_darks_and_names_what_is_missing(service: PlanService) -> None:
    """Equal dark rows of two targets are one, with the larger count."""
    light = {"frameType": "LIGHT", "filter": "Luminance", "exposureS": 60, "count": 5}
    for name, count in (("M 81", 10), ("M 57", 20)):
        dark = {"frameType": "DARK", "exposureS": 60, "count": count}
        service.add_to_tonight(service.create_observation(name, exposures=[light, dark]).id)

    package = service.current_package()

    assert [(row.exposure_s, row.count, row.frames_taken) for row in package.night_darks] == [(60.0, 20, 0)]
    assert {item.calibration_label for item in package.observations} <= {None, "No L flats"}


def test_a_soonest_target_starts_when_its_row_says(service: PlanService) -> None:
    """The card's start and the row's time are the same moment."""
    service.wayfinder.astrometrics.targets.get = lambda name: Target(
        id=name, sky=SkyCoord(float(name), 20.0, unit="deg")
    )
    sky = service.wayfinder.planner.sky
    moment = datetime.now(UTC)
    names = [str(hours * 15) for hours in range(0, 24, 2)]
    report = sky.get_visibility(
        [service.wayfinder.astrometrics.targets.get(name) for name in names],
        time=moment,
        minimum_altitude_deg=30.0,
    )
    samples = service._sky_samples(names)
    night = service._night_times(moment)
    for entry in report.objects:
        if entry.observable_from is None:
            continue
        job = Job("a", exposures_s=60.0, floor_deg=30.0, sky=samples[entry.id])
        start = run_times(
            [job],
            moment,
            is_running=False,
            dark_starts=night["dark_starts_utc"],
            dark_ends=night["dark_ends_utc"],
        )["a"].start
        assert abs((start - entry.observable_from).total_seconds()) < 120.0, entry.id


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


def test_a_target_twice_in_a_row_has_one_setup(service: PlanService) -> None:
    """The second card follows the first; a later visit is set up again."""
    service.wayfinder.astrometrics.targets.get = lambda name: Target(
        id=name, sky=SkyCoord(10.0, 80.0, unit="deg")
    )
    service.run_progress = lambda: RunProgress(setup_s=lambda ids: SetupClock().times_s(ids, 0.0))
    light = {"frameType": "LIGHT", "filter": "Luminance", "exposureS": 60, "count": 5}
    for name in ("M 81", "M 81", "M 57", "M 81"):
        service.add_to_tonight(service.create_observation(name, exposures=[light]).id)

    package = service.current_package()

    first, second = package.observations[:2]
    assert second.expected_start_utc == first.expected_end_utc
    assert [event.kind for event in package.night_events].count("setup") == 3


def test_tonight_carries_the_moon_and_the_meridian_flip(service: PlanService) -> None:
    """The night has its Moon, and a target crossing the meridian its flip."""
    night = service._night_times(datetime.now(UTC))
    crossing = max(datetime.now(UTC), night["dark_starts_utc"]) + timedelta(minutes=90)
    location = service.wayfinder.planner.sky.get_visibility([]).site
    ra_deg = Time(crossing).sidereal_time("apparent", longitude=location.longitude_deg * u.deg).deg
    service.wayfinder.astrometrics.targets.get = lambda name: Target(
        id=name, sky=SkyCoord(ra_deg, 80.0, unit="deg")
    )
    light = {"frameType": "LIGHT", "filter": "Luminance", "exposureS": 60, "count": 180}
    service.add_to_tonight(service.create_observation("M 81", exposures=[light]).id)

    package = service.current_package()

    moon = package.moon
    assert 0.0 <= moon.illumination_percent <= 100.0
    assert moon.up_at_sunset in (True, False)
    assert package.observations[0].moon_is_close in (True, False)
    for moment in (moon.rise_utc, moon.set_utc):
        assert moment is None or package.sunset_utc < moment < package.sunrise_utc
    (member,) = package.observations
    assert 0.0 <= member.moon_distance_deg <= 180.0
    (event,) = [event for event in package.night_events if event.kind == "target"]
    delay = event.meridian_flip_utc - crossing
    assert timedelta(0) < delay < timedelta(minutes=20)


def test_a_flip_needs_pictures_on_both_sides() -> None:
    """Pictures that start after the meridian see no change of side."""
    noon = datetime(2026, 12, 25, 18, tzinfo=UTC)
    crossing, due = noon + timedelta(hours=10), noon + timedelta(hours=10, minutes=4)
    sky = TargetSky(crossings=[(crossing, due)])
    hour = timedelta(hours=1)

    assert sky.flip_between(crossing - hour, crossing + hour) == due
    assert sky.flip_between(crossing + timedelta(minutes=1), crossing + hour) is None
    assert sky.flip_between(crossing - hour, crossing) is None


def test_the_moon_distance_is_that_of_the_middle() -> None:
    """Of the expected time, else of the dark time the target is high."""
    dusk = datetime(2026, 12, 26, 1, tzinfo=UTC)
    rows = [(dusk + timedelta(hours=step), -30.0, 10.0 * step, 40.0 + step) for step in range(6)]
    sky = TargetSky(moon=rows)

    assert sky.moon_distance(dusk, dusk + timedelta(hours=2), 0.0) == 41
    assert sky.moon_distance(None, None, 20.0) == 44
    assert sky.moon_distance(None, None, 80.0) is None


def test_the_moon_is_close_only_when_near_bright_and_up() -> None:
    """All three are needed, over the expected or the usable time."""
    dusk = datetime(2026, 12, 26, 1, tzinfo=UTC)
    hour = timedelta(hours=1)
    near = TargetSky(moon=[(dusk + hour * step, -30.0, 50.0, 20.0) for step in range(6)])
    far = TargetSky(moon=[(dusk + hour * step, -30.0, 50.0, 31.0) for step in range(6)])
    up = [(dusk, dusk + 2 * hour)]

    assert near.is_moon_close(dusk, dusk + hour, 20.0, 0.8, up)
    assert near.is_moon_close(None, None, 20.0, 0.8, up)
    assert not near.is_moon_close(dusk + 3 * hour, dusk + 4 * hour, 20.0, 0.8, up)
    assert not near.is_moon_close(dusk, dusk + hour, 20.0, 0.5, up)
    assert not near.is_moon_close(None, None, 60.0, 0.8, up)
    assert not far.is_moon_close(dusk, dusk + hour, 20.0, 0.8, up)


@pytest.mark.parametrize(
    ("spans", "expected"),
    [
        ([(-8, 20)], (True, None, None)),
        ([], (False, None, None)),
        ([(-8, 4)], (True, None, 4)),
        ([(5, 20)], (False, 5, None)),
    ],
)
def test_a_moon_up_all_night_is_told_from_one_never_up(
    service: PlanService, spans: list[tuple[int, int]], expected: tuple[bool, int | None, int | None]
) -> None:
    """Without a rise or set, `up_at_sunset` says which."""
    sunset = datetime(2026, 12, 26, 0, tzinfo=UTC)
    night = {"sunset_utc": sunset, "sunrise_utc": sunset + timedelta(hours=14)}
    noon = sunset - timedelta(hours=5)
    service._night_noon = lambda now: noon
    service._moons = {
        noon: SimpleNamespace(
            illumination_fraction=0.75,
            above_horizon=[
                SimpleNamespace(
                    start=(sunset + timedelta(hours=a)).isoformat(),
                    end=(sunset + timedelta(hours=b)).isoformat(),
                )
                for a, b in spans
            ],
        )
    }

    moon = service._night_moon(night)

    hours = [
        None if value is None else int((value - sunset).total_seconds() // 3600)
        for value in (moon.rise_utc, moon.set_utc)
    ]
    assert (moon.up_at_sunset, *hours) == expected


def test_the_moon_is_given_with_nothing_planned(service: PlanService) -> None:
    """No package and no observation are needed, and it is worked out once."""
    assert service.current_package() is None

    moon = service.night_moon()

    assert 0.0 <= moon.illumination_percent <= 100.0
    times = service.night_times()
    assert moon.rise_utc is None or times["sunset_utc"] < moon.rise_utc < times["sunrise_utc"]
    assert service.night_moon() == moon


@pytest.mark.parametrize(("ended_min", "started_min"), [(-60, -5), (-2, -2)])
def test_a_target_sent_anew_keeps_its_new_start(
    service: PlanService, ended_min: int, started_min: int
) -> None:
    """Pictures of an earlier send do not set when this one began."""
    service.wayfinder.astrometrics.targets.get = lambda name: Target(
        id=name, sky=SkyCoord(10.0, 80.0, unit="deg")
    )
    light = {"frameType": "LIGHT", "filter": "Luminance", "exposureS": 60, "count": 5}
    for _ in range(2):
        service.add_to_tonight(service.create_observation("M 81", exposures=[light]).id)
    now = datetime.now(UTC)
    began = now - timedelta(minutes=5)
    service.run_progress = lambda: RunProgress(target_id="M 81", began=began, is_running=True)
    package = service.current_package()
    first, second = package.observations
    first.status = "complete"
    first.captured = SimpleNamespace(
        started_at=now - timedelta(hours=2),
        ended_at=now + timedelta(minutes=ended_min),
        exposure_s=300.0,
    )

    service._add_run_times(package, service.night_times())

    assert second.expected_start_utc == now + timedelta(minutes=started_min)
