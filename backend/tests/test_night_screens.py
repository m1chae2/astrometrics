"""Purpose: Check that a night looks the same on the screens as before.

Description: One night is played through a stand-in for Ekos (`FakeEkos`)
with a real planner, plan service and session: three targets, a pause taken
back, a target with a set start that cuts in, a stop, a second start, a lost
connection, and darks that wait. After each step the test takes what the
backend sends to the apps (the session, tonight's schedule and the events) and
compares it with the record in ``fixtures/night_screens.json``. Only what
changed since the step before is written there.

A change of a screen fails the test. A wanted change is listed, with its
reason and its new value, in ``fixtures/night_screens_allowed.json``, or the
record is written anew with
``WRITE_NIGHT_SCREENS=1``.
"""

import json
import os
import re
import sys
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from astropy.coordinates import SkyCoord

from astrometricslib import AppConfiguration
from backend.services.observatory.plan_service import PlanService
from backend.services.observatory.target_imaging_executor import TargetImagingExecutor
from wayfindinglib import ExposureRequest
from wayfindinglib.drivers.butler import DiskButler
from wayfindinglib.models.planning.observation import ObservationTiming
from wayfindinglib.observation.execution.test import test_ekos_session as ekos_rig
from wayfindinglib.observation.planning.schedule_records import get_schedule
from wayfindinglib.shared.observation_reading import current_night
from wayfindinglib.shared.test.frame_library_helpers import FakeLibrary, make_frame

GOLDEN = Path(__file__).parent / "fixtures" / "night_screens.json"

ALLOWED = Path(__file__).parent / "fixtures" / "night_screens_allowed.json"
"""Differences that are wanted: under each reason, ``step | key`` and the one
value that may stand there now. Any other value fails."""

START = datetime(2027, 1, 15, 2, 0, tzinfo=UTC)
"""Early in a winter night at latitude 40, longitude -105."""

_SKY = {"NGC 1023": (40.1, 39.06), "M 1": (83.63, 22.01), "NGC 1499": (60.2, 36.42)}
_EXPOSURE_S = {"NGC 1023": 10.0, "M 1": 10.0, "NGC 1499": 60.0}
_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[0-9a-f]{32}")


class _Clock:
    """The time of the played night, which only the script moves."""

    def __init__(self) -> None:
        """Start at the beginning of the night."""
        self.seconds = 0.0

    def now(self) -> datetime:
        """Give the time of day.

        Returns
        -------
        now : `datetime`
            In UTC.
        """
        return START + timedelta(seconds=self.seconds)


def _loaded_modules() -> list[ModuleType]:
    """Give our modules, with all that they import lazily (PEP 810) loaded.

    One loaded later would still have the real clock.

    Returns
    -------
    modules : `list` [`~types.ModuleType`]
        The modules of the libraries and the backend.
    """
    seen: dict[str, ModuleType] = {}
    while True:
        new = {
            name: module
            for name, module in list(sys.modules.items())
            if name.split(".")[0] in ("astrometricslib", "wayfindinglib", "backend")
            and ".test" not in name
            and name not in seen
        }
        if not new:
            return list(seen.values())
        seen.update(new)
        for module in new.values():
            for name in list(vars(module)):
                # Asking for a lazy name loads it.
                getattr(module, name, None)


def _freeze(monkeypatch: pytest.MonkeyPatch, clock: _Clock) -> None:
    """Make the libraries and the backend read the played night's clock."""
    real = datetime

    class _Meta(type):
        """Let real moments pass as this class."""

        def __instancecheck__(cls, value: object) -> bool:
            return isinstance(value, real)

        def __call__(cls, *args: Any, **kwargs: Any) -> datetime:
            return real(*args, **kwargs)

    class _Played(real, metaclass=_Meta):
        """`datetime` whose now is the clock's."""

        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            moment = clock.now()
            return moment.astimezone(tz) if tz else moment.astimezone().replace(tzinfo=None)

    played_time = ModuleType("time")
    played_time.__dict__.update(time.__dict__)
    played_time.monotonic = lambda: 1000.0 + clock.seconds
    played_time.time = lambda: clock.now().timestamp()
    played_time.sleep = lambda seconds: None
    for module in _loaded_modules():
        if getattr(module, "datetime", None) is real:
            monkeypatch.setattr(module, "datetime", _Played)
        if getattr(module, "time", None) is time:
            monkeypatch.setattr(module, "time", played_time)


class _Events:
    """Keep what would be sent to the apps."""

    def __init__(self) -> None:
        """Start empty."""
        self.sent: list[Any] = []

    def broadcast_ui_event_sync(self, name: str, payload: dict[str, Any]) -> None:
        """Note one event."""
        self.sent.append([name, payload])

    def update_session(self, session: dict[str, Any]) -> None:
        """Take the session, which the record already holds."""


class Night:
    """The telescope, the app and the record of what the app is told."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Set up the app over a stand-in for Ekos."""
        monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: tmp_path / "config.toml")
        # Its own measurements, such as setup times, never another test's.
        monkeypatch.setattr(AppConfiguration, "get_logs_db_path", lambda self: str(tmp_path / "logs.db"))
        config = AppConfiguration()
        config.update_config({
            "Wayfinding Library": {"path": str(tmp_path / "wayfinding_library")},
            "Observatory.Location": {"latitude": "40.0", "longitude": "-105.0", "elevation": "1600"},
        })
        self.clock = _Clock()
        self.rig = rig = ekos_rig.Rig(DiskButler(app_config=config), monkeypatch)
        rig.library = library = FakeLibrary({name: [] for name in _SKY})
        rig.library.jobs = SimpleNamespace(get=lambda job_id: None)
        found = library.targets.get
        library.targets.get = lambda name: found(name).model_copy(
            update={"sky": SkyCoord(*_SKY[name], unit="deg")}
        )
        rig.planner = ekos_rig.Planner(config, rig.butler, astrometrics=library)
        rig.observatory = rig.restart()
        context, planning = rig.observatory._context, rig.planner._context
        # As `Wayfinder` wires the two halves together.
        session = context.night_session
        planning.telescope_night = lambda: session.reading
        planning.run_progress = lambda: session.progress
        context.add_to_tonight = ekos_rig.partial(ekos_rig.add_to_tonight, planning)
        context.planned_night = lambda night: get_schedule(planning, night)
        monkeypatch.setattr(ekos_rig.schedule_run, "_darkness", ekos_rig._REAL_DARKNESS)
        monkeypatch.setattr(
            type(context),
            "observer_location",
            lambda self: {"latitude": 40.0, "longitude": -105.0, "elevation": 1600.0},
        )
        _freeze(monkeypatch, self.clock)
        self.events = _Events()
        wayfinder = SimpleNamespace(
            observatory=rig.observatory, planner=rig.planner, astrometrics=library, config=config
        )
        self.plans = PlanService(wayfinder, self.events)
        self.app = TargetImagingExecutor(wayfinder, self.plans, astrometrics_service=self.events)
        # The safety part of the status reads a dome this rig does not have.
        monkeypatch.setattr(self.app._library, "can_command", lambda: True)
        self.record: list[dict[str, Any]] = []
        self._last: dict[str, str] = {}
        self._ids: dict[str, str] = {}
        self._frames = 0

    @property
    def ekos(self) -> Any:
        """The stand-in for Ekos."""
        return self.rig.ekos

    def look(self, step: str, at_s: float) -> None:
        """Move the clock, read as the apps do, and note what changed."""
        self.clock.seconds = at_s
        session = self.app.get_status()
        schedule = self.plans.current_schedule()
        seen: dict[str, str] = {}
        self._flatten("session", session, seen)
        self._flatten("schedule", None if schedule is None else schedule.model_dump(mode="json"), seen)
        changed = {key: value for key, value in seen.items() if self._last.get(key) != value}
        changed.update({key: "<gone>" for key in self._last if key not in seen})
        events = [self._plain(json.dumps(event, sort_keys=True, default=str)) for event in self.events.sent]
        self.events.sent.clear()
        self._last = seen
        self.record.append({"step": step, "changed": dict(sorted(changed.items())), "events": events})

    def _plain(self, text: str) -> str:
        """Replace made-up ids by their order of appearance.

        Returns
        -------
        text : `str`
            The text, which two runs give alike.
        """
        return _ID.sub(lambda found: self._ids.setdefault(found[0], f"id{len(self._ids)}"), text)

    def _flatten(self, path: str, value: Any, into: dict[str, str]) -> None:
        """Write a nested answer as one line for each value."""
        if isinstance(value, dict) and value:
            for key, item in value.items():
                self._flatten(f"{path}.{self._plain(str(key))}", item, into)
        elif isinstance(value, list) and value:
            for place, item in enumerate(value):
                self._flatten(f"{path}[{place}]", item, into)
        else:
            if isinstance(value, float):
                value = round(value, 2)
            into[path] = self._plain(json.dumps(value, default=str))

    def plan(self) -> None:
        """Make tonight's three observations, as the night of the replay."""
        rows = {
            "NGC 1023": [ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=10.0, count=3)],
            "M 1": [ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=10.0, count=2)],
            "NGC 1499": [
                ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=60.0, count=12),
                ExposureRequest(frame_type="DARK", exposure_s=60.0, count=4),
            ],
        }
        made = []
        for name, asked in rows.items():
            timed: dict[str, Any] = {}
            if name == "M 1":
                timed = {
                    "timing": ObservationTiming.START_AT,
                    "timing_at": START + timedelta(seconds=900),
                }
            made.append(
                self.rig.planner.observations.create(self.rig.library.targets.get(name), asked, **timed)
            )
        self.rig.planner.schedules.create(current_night(START), made)

    def start(self) -> None:
        """Press Start or Resume, and let the call come back."""
        # A night that is sent waits for its first target.
        if self.ekos.status == 0:
            self.ekos.stage = 0
        self.app.begin_imaging()
        self.app._library._thread.join(timeout=10.0)

    def on(self, target: str, stage: int, *, taken: int = 0, at_s: float = 0.0) -> None:
        """Have Ekos work on a target.

        A target that a set start can break off has two jobs. Ekos works on
        the first of them that it has not given up.
        """
        here = next(
            (job for job in self.ekos.jobs if job["name"] == target and job["state"] not in (5, 7)), None
        )
        for place, job in enumerate(self.ekos.jobs):
            if job is here:
                self.ekos.current = place
                job["state"] = 3
                job["completedCount"] = taken
                job["startupTime"] = (START + timedelta(seconds=at_s)).isoformat()
            elif job["state"] == 3:
                job["state"] = 1
        self.ekos.status, self.ekos.capture = 2, 2 if stage == 13 else 0
        self.ekos.stage, self.ekos.completed = stage, taken
        self.ekos.mount = 1 if stage in (1, 2) else 3

    def planned(self, **jobs: tuple[float, float]) -> None:
        """Have Ekos give its start and end of the jobs it has planned."""
        given: set[str] = set()
        for job in self.ekos.jobs:
            times = jobs.get(job["name"].replace(" ", "_"))
            # An ended job has no times, and a copy gets its own later.
            if times and job["state"] not in (5, 7) and job["name"] not in given:
                given.add(job["name"])
                job["startupTime"], job["stopTime"] = (
                    (START + timedelta(seconds=seconds)).isoformat() for seconds in times
                )

    def ends(self, target: str, state: int = 7) -> None:
        """Have Ekos finish a target, or break it off.

        With every picture there, the copy of its job is complete too. A job
        that is broken off leaves its copy waiting.
        """
        jobs = [job for job in self.ekos.jobs if job["name"] == target]
        if state != 7:
            jobs = [next(job for job in jobs if job["state"] not in (5, 7))]
        for job in jobs:
            job["state"] = state
            # Ekos gives no times of a job that has ended.
            job["startupTime"] = job["stopTime"] = "--"

    def arrive(self, target: str, count: int) -> None:
        """Have pictures of a target come into the library."""
        frames = self.rig.library.frames_by_target.setdefault(target, [])
        for _ in range(count):
            self._frames += 1
            frames.append(
                make_frame(
                    self._frames, target_id=target, exposure_s=_EXPOSURE_S[target], taken=self.clock.now()
                )
            )


def _play(night: Night) -> None:
    """Play the night."""
    night.plan()
    night.look("before the start", 0)
    night.start()
    night.planned(NGC_1023=(10, 70), NGC_1499=(190, 930))
    night.look("start", 10)
    for at_s, stage, step in ((30, 1, "slewing"), (60, 5, "aligning"), (80, 11, "guiding")):
        night.on("NGC 1023", stage, at_s=30)
        night.look(step, at_s)
    night.on("NGC 1023", 13, taken=1, at_s=30)
    night.look("first picture", 110)
    night.on("NGC 1023", 13, taken=2, at_s=30)
    night.look("second picture", 125)
    night.on("NGC 1023", 13, taken=3, at_s=30)
    night.ends("NGC 1023")
    night.arrive("NGC 1023", 3)
    night.look("first target done", 180)
    night.on("NGC 1499", 1, at_s=190)
    night.planned(M_1=(840, 960))
    night.look("to the next", 200)
    night.on("NGC 1499", 13, taken=1, at_s=190)
    night.look("second target imaging", 320)
    night.on("NGC 1499", 13, taken=3, at_s=190)
    night.arrive("NGC 1499", 3)
    night.look("three pictures", 440)
    night.app.pause_imaging()
    night.look("pause planned", 450)
    night.start()
    night.look("pause taken back", 470)
    night.on("NGC 1499", 13, taken=5, at_s=190)
    night.arrive("NGC 1499", 2)
    night.look("five pictures", 560)
    night.ends("NGC 1499", state=5)
    night.on("M 1", 9, at_s=840)
    # The copy of the job broken off goes on after the one that cut in.
    night.planned(NGC_1499=(960, 1500))
    night.look("the set start cuts in", 850)
    night.app.stop_imaging()
    night.look("stop", 960)
    night.look("after the stop", 1000)
    night.start()
    night.planned(NGC_1499=(1030, 1600), M_1=(1600, 1700))
    night.look("second start", 1020)
    night.on("NGC 1499", 5, at_s=1030)
    night.look("aligning again", 1050)
    night.on("NGC 1499", 13, taken=2, at_s=1030)
    night.arrive("NGC 1499", 2)
    night.look("imaging again", 1200)
    night.ekos.offline = True
    night.look("connection lost", 1230)
    night.ekos.offline = False
    night.look("connection back", 1260)
    night.on("NGC 1499", 13, taken=7, at_s=1030)
    night.arrive("NGC 1499", 5)
    night.ends("NGC 1499")
    night.on("M 1", 1, at_s=1600)
    night.look("to the last target", 1610)
    night.on("M 1", 13, taken=1, at_s=1600)
    night.look("last target imaging", 1680)
    night.on("M 1", 13, taken=2, at_s=1600)
    night.ends("M 1")
    night.arrive("M 1", 2)
    folder = ekos_rig.DARKS
    night.ekos.files[f"{folder}/holding"] = night.ekos.files[f"{folder}/waiting"]
    night.ekos.current, night.ekos.capture = None, 19
    night.look("darks wait", 1720)
    night.ekos.offline = True
    night.look("connection lost in the wait", 1750)
    night.ekos.offline = False
    night.look("connection back in the wait", 1780)
    night.start()
    night.ekos.queue_status = "Running"
    night.look("darks running", 1900)
    # The script that waited for you ends, and takes its mark with it.
    del night.ekos.files[f"{folder}/holding"]
    send_id = night.ekos.files[f"{folder}/waiting"]
    night.ekos.captures = [f"Captured /Dark/{send_id}/dark_{place}.fits" for place in range(4)]
    night.ekos.queue_status, night.ekos.status = "Complete", 0
    night.look("done", 2150)
    night.look("later", 2400)


def _rebuilt(record: list[dict[str, Any]]) -> Iterator[tuple[str, dict[str, str]]]:
    """Give every value of each step, from the changes written down.

    Yields
    ------
    step, values : `str`, `dict`
        The step's name, and all it showed.
    """
    values: dict[str, str] = {}
    for entry in record:
        values.update(entry["changed"])
        values = {key: value for key, value in values.items() if value != "<gone>"}
        values["events"] = json.dumps(entry["events"])
        yield entry["step"], dict(values)


def test_the_screens_of_a_night_are_as_recorded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every value of every step, but for the listed differences."""
    night = Night(tmp_path, monkeypatch)
    _play(night)
    if os.environ.get("WRITE_NIGHT_SCREENS"):
        GOLDEN.write_text(json.dumps(night.record, indent=1) + "\n", encoding="utf-8")
        # The new record holds what was allowed until now.
        ALLOWED.write_text("{}\n", encoding="utf-8")
    kept = json.loads(GOLDEN.read_text(encoding="utf-8"))

    assert [entry["step"] for entry in night.record] == [entry["step"] for entry in kept]
    allowed: dict[str, str | None] = {}
    for listed in json.loads(ALLOWED.read_text(encoding="utf-8")).values():
        allowed.update(listed)
    differences = []
    for (step, before), (_, now) in zip(_rebuilt(kept), _rebuilt(night.record), strict=True):
        for key in sorted({*before, *now}):
            if before.get(key) != now.get(key):
                line = f"{step} | {key}"
                if line not in allowed or allowed[line] != now.get(key):
                    differences.append(f"{line}: {before.get(key)} -> {now.get(key)}")
    assert not differences, "\n".join(differences[:60])
