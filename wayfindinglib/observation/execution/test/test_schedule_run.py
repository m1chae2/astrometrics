"""Purpose: Test how the rows of tonight's schedule are worked out.

Description: `ScheduleRun` reads a stored schedule into the queue that a
night is sent from. These tests use a real butler on a temporary folder and
ask it directly: when a target that is still low starts, and which target
gets the night's first setup. Starting a night is tested with a stand-in for
Ekos in ``test_ekos_session.py``.
"""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from astropy import units
from astropy.coordinates import SkyCoord
from astropy.time import Time

from astrometricslib import AppConfiguration
from wayfindinglib import ExposureRequest, Observation, ObservationSchedule
from wayfindinglib.api.planner import Planner
from wayfindinglib.drivers.butler import DiskButler
from wayfindinglib.models.planning.observation import ObservationTiming
from wayfindinglib.observation.execution import schedule_run
from wayfindinglib.observation.execution.schedule_run import ScheduleRun
from wayfindinglib.observation.planning import observation_records
from wayfindinglib.observation.planning.target_rise import first_time_within
from wayfindinglib.shared.observation_reading import current_night
from wayfindinglib.shared.test.frame_library_helpers import FakeLibrary, make_frame


class Rig:
    """A planner over a temporary storage, with a library of two targets."""

    def __init__(self, butler: DiskButler) -> None:
        """Set up the planner."""
        self.library = FakeLibrary({"M 106": [], "M 57": []})
        self.butler = butler
        self.planner = Planner(butler=butler, astrometrics=self.library)
        self.library.jobs = SimpleNamespace(get=lambda job_id: None)

    def plan(self, name: str, count: int) -> Observation:
        """Plan 60 s luminance exposures.

        Returns
        -------
        observation : `Observation`
            The observation.
        """
        rows = [ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=60.0, count=count)]
        return self.planner.observations.create(self.library.targets.get(name), rows)

    def tonight(self, *observations: Observation) -> ObservationSchedule:
        """Make tonight's schedule.

        Returns
        -------
        schedule : `ObservationSchedule`
            The schedule.
        """
        return self.planner.schedules.create(current_night(datetime.now(UTC)), observations)


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Rig:
    """Build the rig over a temporary database.

    Returns
    -------
    rig : `Rig`
        The rig.
    """
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: tmp_path / "config.toml")
    config = AppConfiguration()
    config.update_config({"Wayfinding Library": {"path": str(tmp_path / "wayfinding_library")}})
    return Rig(DiskButler(app_config=config))


def test_a_target_below_the_limit_waits_and_a_later_one_goes_first(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The order stays; only the start of the one that is low is later."""
    # The test runs at any hour, so only the altitude counts.
    monkeypatch.setattr(schedule_run, "_darkness", lambda *_: (None, ""))
    site = {"latitude": 40.0, "longitude": -105.0, "elevation": 0.0}
    now = datetime.now(UTC)
    # On the meridian is high; just past the eastern horizon rises later.
    meridian_deg = float(Time(now).sidereal_time("mean", longitude=-105.0 * units.deg).deg)
    skies = {"M 106": (meridian_deg + 120.0) % 360.0, "M 57": meridian_deg}
    found = rig.library.targets.get
    rig.library.targets.get = lambda name: found(name).model_copy(
        update={"sky": SkyCoord(skies[name], 40.0, unit="deg")}
    )
    schedule = rig.tonight(rig.plan("M 106", 3), rig.plan("M 57", 2))
    telescope = SimpleNamespace(altitude_limits_enabled=True, min_altitude_deg=30.0)

    low, high = ScheduleRun(rig.butler, rig.library, schedule, site, telescope).state().queue

    assert (low.target_id, high.target_id) == ("M 106", "M 57")
    assert low.computed_start_time > high.computed_start_time
    risen = first_time_within(skies["M 106"], 40.0, site, 30.0, now)
    if risen > high.computed_start_time:
        assert abs((low.computed_start_time - risen).total_seconds()) < 60.0


@pytest.mark.parametrize("has_run_before", [False, True])
def test_only_the_first_target_of_the_night_gets_the_first_setup(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, has_run_before: bool
) -> None:
    """A new run after a pause or a stop has finished nothing itself."""
    asked: list[bool] = []

    def measured(_logs: str, *, is_first: bool) -> float:
        """Note which setup was asked for.

        Returns
        -------
        seconds : `float`
            No time.
        """
        asked.append(is_first)
        return 0.0

    monkeypatch.setattr(schedule_run, "measured_setup_s", measured)
    first, second = rig.plan("M 106", 2), rig.plan("M 57", 2)
    schedule = rig.tonight(first, second)
    if has_run_before:
        now = datetime.now(UTC)
        rig.library.frames_by_target["M 106"] = [make_frame(index, taken=now) for index in range(2)]
    monkeypatch.setattr(rig.library.config, "get_logs_db_path", lambda: "logs.db", raising=False)
    asked.clear()

    ScheduleRun(rig.butler, rig.library, schedule, None, None).state()

    # Only the one taken first calibrates the guider.
    assert asked == ([False] if has_run_before else [True, False])


def test_a_set_start_listed_first_is_not_given_the_first_setup(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The others are taken while it waits, so it starts little before."""
    monkeypatch.setattr(
        schedule_run, "measured_setup_s", lambda _logs, *, is_first: 540.0 if is_first else 300.0
    )
    monkeypatch.setattr(rig.library.config, "get_logs_db_path", lambda: "logs.db", raising=False)
    monkeypatch.setattr(schedule_run, "_darkness", lambda *_: (None, ""))
    at = datetime.now(UTC) + timedelta(hours=2)
    timed = rig.planner.observations.create(
        rig.library.targets.get("M 106"),
        [ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=60.0, count=2)],
        timing=ObservationTiming.START_AT,
        timing_at=at,
    )
    schedule = rig.tonight(timed, rig.plan("M 57", 2))

    queue = ScheduleRun(rig.butler, rig.library, schedule, None, None).state().queue

    starts = {entry.target_id: entry.computed_start_time for entry in queue}
    # A later setup and the reserve of a minute.
    assert at - starts["M 106"] == timedelta(seconds=360)


def _usual_setups(rig: Rig, monkeypatch: pytest.MonkeyPatch, dusk: datetime | None = None) -> None:
    """Take the usual setup times, and let it be dark from `dusk` on."""
    monkeypatch.setattr(
        schedule_run, "measured_setup_s", lambda _logs, *, is_first: 540.0 if is_first else 300.0
    )
    monkeypatch.setattr(rig.library.config, "get_logs_db_path", lambda: "logs.db", raising=False)
    monkeypatch.setattr(schedule_run, "_darkness", lambda *_: (dusk, ""))


def _set_at(rig: Rig, name: str, at: datetime) -> Observation:
    """Plan two 60 s exposures with a set start, which may have passed since.

    Returns
    -------
    observation : `Observation`
        The observation.
    """
    return rig.planner.observations.create(
        rig.library.targets.get(name),
        [ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=60.0, count=2)],
        timing=ObservationTiming.START_AT,
        timing_at=at,
    )


@pytest.mark.parametrize(
    ("set_in_min", "goes_first", "waits_until_min"),
    [
        (5, True, 0),
        (-10, True, 0),
        (12, False, 6),
        (-30, False, 0),
        (120, False, 114),
    ],
    ids=[
        "setup is due",
        "just passed",
        "due soon, Ekos takes it first itself",
        "long missed",
        "far off",
    ],
)
def test_a_set_start_whose_setup_is_due_is_sent_first(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, set_in_min: int, goes_first: bool, waits_until_min: int
) -> None:
    """With no time for Ekos, ahead of a long target listed before it."""
    _usual_setups(rig, monkeypatch)
    # A time that has passed was still to come when it was planned.
    monkeypatch.setattr(observation_records, "_refuse_time_outside_the_night", lambda *_: None)
    now = datetime.now(UTC)
    at = now + timedelta(minutes=set_in_min)
    schedule = rig.tonight(rig.plan("M 57", 200), _set_at(rig, "M 106", at))

    queue = ScheduleRun(rig.butler, rig.library, schedule, None, None).state().queue

    order = [entry.target_id for entry in queue]
    assert order == (["M 106", "M 57"] if goes_first else ["M 57", "M 106"])
    timed = next(entry for entry in queue if entry.target_id == "M 106")
    assert timed.not_before == at
    # A time still to come is given to Ekos, and none that has passed.
    wait_min = (timed.computed_start_time - datetime.now(UTC)).total_seconds() / 60.0
    assert wait_min <= 0.0 if waits_until_min == 0 else abs(wait_min - waits_until_min) < 1.0


def test_no_other_time_puts_a_job_ahead_of_a_due_set_start(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """Ekos takes a job with a time within ten minutes before one without."""
    monkeypatch.setattr(observation_records, "_refuse_time_outside_the_night", lambda *_: None)
    now = datetime.now(UTC)
    dusk = now + timedelta(minutes=12)
    _usual_setups(rig, monkeypatch, dusk)
    later, sooner = _set_at(rig, "M 57", now + timedelta(minutes=14)), _set_at(rig, "M 106", now)
    schedule = rig.tonight(rig.plan("M 57", 200), later, sooner)

    queue = ScheduleRun(rig.butler, rig.library, schedule, None, None).state().queue

    # By their set times, then the one without one, which waits for the dark.
    assert [entry.id for entry in queue] == [sooner.id, later.id, schedule.observations[0].id]
    assert all(entry.computed_start_time <= datetime.now(UTC) for entry in queue)
    assert queue[-1].not_before == dusk
