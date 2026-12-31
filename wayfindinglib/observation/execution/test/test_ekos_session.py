"""Purpose: Test handing a night to Ekos, watching it and ending it.

Description: `FakeEkos` stands in for the D-Bus transport. It reads the plan
files the app writes and answers as KStars 3.8.6 answered on the simulator:
the status numbers, ``pause`` that waits for the picture, and
``toggleSequence`` that resumes. The planner, the storage and the policy are
real. The mount is never commanded: the park path is replaced and recorded.
"""

import json
import logging
import re
import subprocess
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from astropy.io import fits

from astrometricslib import AppConfiguration, FilterType
from astrometricslib.arguments import observing_night_id
from astrometricslib.exceptions import (
    AstrometricsError,
    ConfigurationError,
    ConflictError,
    ExternalServiceError,
    HardwareError,
    InvalidArgumentError,
    NotFoundError,
    PermissionDeniedError,
)
from wayfindinglib import DitherConfig, ExposureRequest, Observation
from wayfindinglib.api.observatory import Observatory
from wayfindinglib.api.planner import Planner
from wayfindinglib.drivers.butler import DiskButler, PlanRecords
from wayfindinglib.drivers.ekos import dark_files
from wayfindinglib.drivers.ekos.dbus_client import Call, Reply, SshTransport
from wayfindinglib.drivers.stellarmate_interface import StellarMateInterface
from wayfindinglib.models.policy.delegation import (
    CapabilityDelegation,
    DelegationPolicy,
    DelegationState,
    ObservatoryCapability,
)
from wayfindinglib.models.policy.safety import SafetyAssessment, SafetyVerdict
from wayfindinglib.models.session.night_session import NightSessionExposure
from wayfindinglib.observation.execution import (
    ekos_dither,
    ekos_focus,
    ekos_session,
    night_closing,
    night_darks,
    night_reading,
    night_state,
    schedule_run,
)
from wayfindinglib.observation.planning import observation_records, planning_context
from wayfindinglib.observation.planning.schedule_records import add_to_tonight
from wayfindinglib.observatory.control import (
    hardware_operations,
    observing_run,
    remote_sync,
    remote_transfer_tasks,
)
from wayfindinglib.observatory.performance.nights import performance_records
from wayfindinglib.shared import sun_check
from wayfindinglib.shared.observation_reading import current_night
from wayfindinglib.shared.remaining_time import TelescopeNight, with_telescope
from wayfindinglib.shared.test.frame_library_helpers import FakeLibrary, make_frame

_REAL_DARKNESS = schedule_run._darkness
"""The library's own, kept before a rig puts its own in place."""

ODD = "NGC <1>/2 & 'ü'"

SIMULATOR_WHEEL = ["L", "SPEC", "Blue", "H_Alpha", "SII", "OIII", "LPR", "Luminance"]
"""The slot names of the simulator's filter wheel."""

REAL_WHEEL = ["Spectroscopy", "Luminance", "None", "None", "None"]
"""The slot names of the real telescope's wheel, with three empty slots."""


CLOSING_TASKS = ("dustcap_park", "mount_park", "dome_park")
"""The usual closing tasks of the real telescope's KStars 3.8.3."""


def task_files(closing: Sequence[str] = CLOSING_TASKS, known: Sequence[str] = ()) -> dict[str, str]:
    """Write what a KStars has for closing a night.

    Returns
    -------
    texts : `dict` [`str`, `str`]
        Its usual closing tasks, and the templates of those, of a script and
        of the ones in `known`.
    """
    names = {*CLOSING_TASKS, "script_execute", *known}
    return {
        "collections/observatory_shutdown.json": json.dumps({
            "tasks": [{"template_id": name, "parameters": {"wait_timeout": 30}} for name in closing]
        }),
        "templates/system/all.json": json.dumps({"templates": [{"id": name} for name in sorted(names)]}),
    }


class FakeEkos:
    """A scheduler and a capture tool that behave as the evidence shows."""

    def __init__(self) -> None:
        """Start open, with no night."""
        self.files: dict[str, str] = {}
        self.moved: list[tuple[str, str]] = []
        self.captures: list[str] = []
        self.queue_status = "Idle"
        self.settings = ""
        self.task_files = task_files()
        self.window_opens = True
        self.options: dict[str, object] = {
            "DitherEnabled": False,
            "DitherFrames": 5,
            "DitherPixels": 2.0,
            "DitherSettle": 0,
            "RememberJobProgress": False,
        }
        self.standing: dict[str, bool] = {
            "AstrometryUseRotator": True,
            "SaveFailedAlignImages": False,
            "StopEkosAfterShutdown": True,
            "PreemptiveShutdown": True,
        }
        """What the app sets and leaves set, as KStars has them at first."""
        self.utc_offset_h: float | None = None
        """What KStars says its clock is ahead of UTC; `None` says nothing."""
        self.shutter: dict[str, list[str]] = {"shutterfulCCDs": []}
        self.camera_name = "ZWO CCD ASI533MM Pro"
        self.flip: dict[str, object] = {"ExecuteMeridianFlip": True, "MeridianFlipOffsetDegrees": 1.0}
        self.refuses_options = False
        self.indi_status = 2
        self.ekos_status = 0
        """Ekos's own state, read only when the devices are not connected."""
        self.park_status = 2
        self.open = True
        self.offline = False
        self.stops_work = True
        self.loads_work = True
        # Starts after which the telescope's startup fails, and the reads of
        # the scheduler's state before it has.
        self.startup_fails, self.startup_dies_in = 0, 0
        self.status = 0
        self.capture = 0
        self.stage = 13
        self.mount = 3
        self.jobs: list[dict] = []
        self.current: int | None = None
        self.missing: dict[str, str] = {}
        self.completed = 0
        self.pictures_taken = 2
        self.filter_name = "L"
        self.scheduler_log: list[str] = []
        self.focus = 0
        self.focus_runs: list[int] = []
        """The focus statuses to give, one a look, after a start."""
        self.focus_log = ""
        self.capture_log: list[str] = []
        self.on_focus: Callable[[], None] = lambda: None
        self.busy_pauses = 0
        self.refuses_resume = False
        self.picture_ends = False
        """Set to have a planned pause take effect after one look."""
        self.on_pause: Callable[[], None] = lambda: None
        self.log: list[str] = []
        self.locks: dict[str, str] = {}
        self.detached: list[tuple[str, tuple[str, ...]]] = []
        """The scripts started to go on by themselves, with what they got."""

    def run(self, calls: Sequence[Call]) -> list[Reply]:
        """Answer each call.

        Returns
        -------
        replies : `list` [`Reply`]
            One for each call.

        Raises
        ------
        ExternalServiceError
            When the computer is set to be offline.
        """
        if self.offline:
            raise ExternalServiceError("SSH/Command Failed: no route", report="status")
        return [self._answer(call) for call in calls]

    def write_files(self, files: dict[str, str]) -> None:
        """Keep the files."""
        self.files.update(files)

    def take_lock(self, path: str, owner: str) -> bool:
        """Give the lock when nobody holds it.

        Returns
        -------
        is_taken : `bool`
            Whether `owner` got it.
        """
        if self.locks.get(path, owner) != owner:
            return False
        if path not in self.locks:
            self.locks[path] = owner
            self.log.append(f"lock {owner}")
        return True

    def free_lock(self, path: str, owner: str) -> None:
        """Take the lock back from its owner."""
        if self.locks.get(path) == owner:
            del self.locks[path]
            self.log.append(f"unlock {owner}")

    def lock_owner(self, path: str) -> str:
        """Say who holds the lock.

        Returns
        -------
        owner : `str`
            Empty when free.
        """
        return self.locks.get(path, "")

    def run_detached(self, script: str, *arguments: str) -> None:
        """Note a script that was started to go on by itself."""
        self.detached.append((script, arguments))
        self.log.append("run_detached")

    def move_file(self, path: str, new_path: str) -> None:
        """Note a file that was set aside."""
        self.moved.append((path, new_path))

    def read_settings(self) -> str:
        """Give the settings file.

        Returns
        -------
        text : `str`
            What the test put there.
        """
        return self.settings

    def read_task_files(self) -> dict[str, str]:
        """Give the closing tasks and templates.

        Returns
        -------
        texts : `dict` [`str`, `str`]
            What the test put there.
        """
        return self.task_files

    def read_captures(self, containing: str) -> str:
        """Give the lines of saved pictures.

        Returns
        -------
        text : `str`
            Those the test put there that hold the text.
        """
        return "\n".join(line for line in self.captures if containing in line)

    def read_file(self, path: str) -> str:
        """Give a kept file.

        Returns
        -------
        text : `str`
            Its text.

        Raises
        ------
        HardwareError
            If there is no such file.
        """
        if path not in self.files:
            raise HardwareError("The night's plan could not be read back.")
        return self.files[path]

    def read_focus_log(self) -> str:
        """Give the focus lines.

        Returns
        -------
        text : `str`
            What the test put there.
        """
        return self.focus_log

    def _job(self, block: str) -> dict:
        """Read one job of a schedule.

        Returns
        -------
        job : `dict`
            The job as Ekos reports it.
        """
        name = re.search(r"<Name>(.*?)</Name>", block).group(1)
        sequence = re.search(r"<Sequence>(.*?)</Sequence>", block).group(1)
        # As the real Ekos, which gives "--" for what it does not know and
        # never a completion time for a plan like ours.
        times = {"startupTime": "--", "stopTime": "--", "completionTime": "--"}
        return {"name": name, "sequence": f"file://{sequence}", "state": 0, "stage": 0, **times}

    def _answer(self, call: Call) -> Reply:
        """Answer one call.

        Returns
        -------
        reply : `Reply`
            The answer.
        """
        if call.method == "NameHasOwner":
            return Reply(ok=True, values=[self.open])
        if not self.open:
            return Reply(ok=False, error="The name has no owner")
        if call.method == "Get":
            name = f"{call.path.rsplit('/', 1)[1]}.{call.arguments[1]}"
            if name == "Scheduler.status" and self.startup_dies_in:
                self.startup_dies_in -= 1
                if not self.startup_dies_in:
                    self._give_up()
            if name.split(".")[0] in self.missing:
                return Reply(ok=False, error=self.missing[name.split(".")[0]])
            if name == "Focus.status":
                # Ekos 3.8.6 has no such property: `status` is a method.
                return Reply(ok=False, error="Property status was not found in object /KStars/Ekos/Focus")
            value = {
                "Scheduler.status": self.status,
                "Scheduler.jsonJobs": json.dumps(self.jobs),
                "Scheduler.currentJobJson": ""
                if self.current is None
                else json.dumps({
                    **self.jobs[self.current],
                    "stage": self.stage,
                    "completedCount": self.completed,
                }),
                "Scheduler.logText": self.scheduler_log,
                "Capture.status": self.capture,
                "Capture.camera": self.camera_name,
                # Newest first, as Ekos keeps it.
                "Capture.logText": self.capture_log,
                "Ekos.indiStatus": self.indi_status,
                "Ekos.ekosStatus": self.ekos_status,
                "Guide.exposure": 2.0,
                "Mount.parkStatus": self.park_status,
                "Mount.status": self.mount,
            }[name]
            if name == "Capture.status" and value == 3 and self.picture_ends:
                self.capture = 4
            return Reply(ok=True, values=[{"type": "v", "data": value}])
        tool = call.path.rsplit("/", 1)[1]
        if tool == "KStars" and call.method == "location":
            if self.utc_offset_h is None:
                return Reply(ok=True)
            return Reply(ok=True, values=[json.dumps({"tz0": self.utc_offset_h, "tz": self.utc_offset_h})])
        if tool == "KStars" and call.method == "getOption":
            value = {**self.options, **self.flip, **self.shutter, **self.standing}[call.arguments[0]]
            return Reply(ok=True, values=[{"type": "v", "data": value}])
        if tool == "KStars" and call.method == "setOption":
            assert call.no_reply, "KStars sends no answer to a change"
            if call.arguments[1] == "as":
                name, _, count, *cameras = call.arguments
                assert int(count) == len(cameras)
                self.shutter[name] = cameras
                self.log.append(f"set {name}={','.join(cameras)}")
                return Reply(ok=True)
            name, kind, text = call.arguments
            self.log.append(f"set {name}={text}")
            if name in self.standing:
                self.standing[name] = text == "true"
            elif not self.refuses_options:
                self.options[name] = text == "true" if kind == "b" else (int if kind == "u" else float)(text)
            return Reply(ok=True)
        if tool == "Focus" and call.method == "status":
            assert call.arguments == ("Primary",)
            if self.focus_runs and "Focus.start" in self.log:
                self.focus = self.focus_runs.pop(0)
                self.on_focus()
            # A structure of one number, as busctl prints it.
            return Reply(ok=True, values=[[self.focus]])
        self.log.append(f"{tool}.{call.method}")
        if self.refuses_resume and call.method == "toggleSequence":
            return Reply(ok=False, error="refused")
        values = self._command(tool, call)
        return Reply(ok=True, values=values)

    def _give_up(self) -> None:
        """Stop the scheduler as after a startup that failed."""
        self.status, self.current, self.stage = 0, None, 13
        for job in self.jobs:
            job["state"] = 5
        self.scheduler_log = ["2026-12-31T04:36:36 Startup queue failed: Timeout evaluating the park"]

    def _command(self, tool: str, call: Call) -> list:
        """Do one command.

        Returns
        -------
        values : `list`
            What the method returns.
        """
        key = f"{tool}.{call.method}"
        if key == "KStars.activateAction":
            if self.window_opens:
                self.missing.clear()
            return [self.window_opens]
        if key == "Scheduler.removeAllJobs":
            self.jobs, self.current = [], None
        elif key == "Scheduler.loadScheduler":
            if not self.loads_work:
                return [False]
            blocks = re.findall(r"<Job>.*?</Job>", self.files[call.arguments[0]], re.DOTALL)
            self.jobs = [self._job(block) for block in blocks]
            for job in self.jobs:
                sequence = self.files[job["sequence"].removeprefix("file://")]
                job["sequenceCount"] = sum(map(int, re.findall(r"<Count>(\d+)<", sequence)))
                job["completedCount"] = 0
            return [True]
        elif key == "Scheduler.start" and self.startup_fails:
            self.startup_fails -= 1
            # As Ekos does, the first job is named during the startup.
            self.status, self.current, self.startup_dies_in = 2, 0, 3
            self.stage = 0
        elif key == "Scheduler.start":
            self.status, self.current, self.capture = 2, 0, 2
            self.jobs[0]["state"] = 3
        elif key == "Scheduler.stop" and self.stops_work:
            self.status, self.current, self.capture = 0, None, 6
            for job in self.jobs:
                job["state"] = 5 if job["state"] <= 3 else job["state"]
        elif key == "Capture.pause":
            self.on_pause()
            self.busy_pauses -= 1
            if self.capture == 2 and self.busy_pauses < 0:
                self.capture = 3
        elif key in ("Ekos.start", "Ekos.connectDevices"):
            self.indi_status = 2
        elif key == "Ekos.stop":
            self.indi_status = 0
        elif key == "Capture.getSequenceQueueStatus":
            return [self.queue_status]
        elif key == "Capture.loadSequenceQueue":
            return [True]
        elif key == "Capture.start":
            self.queue_status, self.capture = "Running", 2
        elif key == "Capture.abort":
            self.queue_status, self.capture = "Aborted", 6
        elif key == "Capture.toggleSequence":
            self.capture = 2
        elif key == "Capture.getActiveJobID":
            return [0]
        elif key == "Capture.getOverallRemainingTime":
            return [120]
        elif key.startswith("Capture.getJob"):
            answers = {
                "FilterName": self.filter_name,
                "ImageProgress": self.pictures_taken,
                "ImageCount": 5,
                "ExposureDuration": 60.0,
            }
            return [answers[call.method.removeprefix("getJob")]]
        return []


class Rig:
    """A planner and an observatory over one storage, with a fake Ekos."""

    def __init__(self, butler: DiskButler, monkeypatch: pytest.MonkeyPatch) -> None:
        """Replace the telescope computer, the weather and the park."""
        self.library = FakeLibrary({"M 106": [], "M 57": [], ODD: []})
        self.butler = butler
        self.planner = Planner(butler=butler, astrometrics=self.library)
        self.library.jobs = SimpleNamespace(get=lambda job_id: None)
        self.ekos = FakeEkos()
        self.observatory = self.restart()
        # As `Wayfinder` does: an observation is started through the schedule.
        self.observatory._context.add_to_tonight = partial(add_to_tonight, self.planner._context)
        # The tests run at any hour, so no dawn is known unless one says so.
        self.observatory._context.planned_night = None
        self.allow(*observing_run.RUN_CAPABILITIES)
        self.wheel: list[str] | None = list(SIMULATOR_WHEEL)
        monkeypatch.setattr(hardware_operations, "filter_names", self._names)
        self.parks: list[bool] = []
        self.paces: list[str] = []
        monkeypatch.setattr(
            hardware_operations,
            "follow_the_stars",
            lambda context: self.paces.append("Scheduler.start" in self.ekos.log),
        )
        self.low: set[str] = set()
        self.dusk: datetime | None = None
        monkeypatch.setattr(schedule_run, "_darkness", lambda *_: (self.dusk, ""))
        monkeypatch.setattr(ekos_session, "_WAIT_SECONDS", 0.0)
        monkeypatch.setattr(ekos_session, "_PAUSE_RETRY_SECONDS", 0.2)
        for name in ("_POLL_SECONDS", "_PAUSE_REQUEST_SECONDS", "_FOCUS_START_SECONDS"):
            monkeypatch.setattr(ekos_focus, name, 0.0 if name == "_POLL_SECONDS" else 0.05)
        monkeypatch.setattr(observing_run, "stop_run", self._stop_run)
        monkeypatch.setattr(
            performance_records,
            "get_limits",
            lambda _context: SimpleNamespace(refocus_interval_c={}),
        )
        monkeypatch.setattr(
            hardware_operations,
            "resolve_destination",
            lambda context, target: SimpleNamespace(
                ra_deg=10.0, dec_deg=-90.0 if target in self.low else 89.0
            ),
        )
        monkeypatch.setattr(
            hardware_operations,
            "refresh_safety_assessment",
            lambda context: SafetyAssessment(verdict=SafetyVerdict.SAFE),
        )
        context = self.observatory._context
        # No INDI mount; `test_mount_syncs.py` puts one here.
        monkeypatch.setattr(type(context), "indi_diagnostics", None)
        monkeypatch.setattr(
            type(context), "observer_location", lambda self: {"latitude": 48.0, "longitude": 11.0}
        )
        monkeypatch.setattr(
            type(context),
            "active_camera",
            lambda self: SimpleNamespace(sensor_width_px=3008, sensor_height_px=3008, pixel_size_um=3.76),
        )
        monkeypatch.setattr(
            type(context),
            "active_telescope",
            lambda self: SimpleNamespace(
                altitude_limits_enabled=True, min_altitude_deg=20.0, max_altitude_deg=90.0, focal_ratio=5.4
            ),
        )

    def _names(self, _context: object) -> list[str]:
        """Give the wheel's names.

        Returns
        -------
        names : `list` [`str`]
            The slots.

        Raises
        ------
        HardwareError
            When the wheel cannot be read.
        """
        if self.wheel is None:
            raise HardwareError("no filter wheel")
        return self.wheel

    def _stop_run(self, _context: object, park: bool = False) -> None:
        """Record the app's own stop and park."""
        self.parks.append(park)
        self.ekos.log.append(f"app.stop(park={park})")

    def restart(self) -> Observatory:
        """Build a new observatory, as after a restart of the app.

        Returns
        -------
        observatory : `Observatory`
            It remembers nothing.
        """
        observatory = Observatory(
            self.butler.config, driver=object(), butler=self.butler, astrometrics=self.library
        )
        observatory._context.night_session.transport = self.ekos
        return observatory

    def allow(self, *capabilities: object) -> None:
        """Let the app command these capabilities and no others."""
        entries = [
            CapabilityDelegation(capability=item, state=DelegationState.AUTHORITATIVE)
            for item in capabilities
        ]
        self.butler.put(
            DelegationPolicy(id="default", capability_delegations=entries),
            "delegation_policy",
            {"id": "default"},
        )

    def tonight(self, *names: str) -> object:
        """Make tonight's schedule of one row for each target.

        Returns
        -------
        schedule : `ObservationSchedule`
            The schedule.
        """
        observations: list[Observation] = [
            self.planner.observations.create(
                self.library.targets.get(name),
                [ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=60.0, count=5)],
            )
            for name in names or ("M 106", "M 57")
        ]
        return self.planner.schedules.create(current_night(datetime.now(UTC)), observations)

    def state(self) -> object:
        """Read the session part of the status.

        Returns
        -------
        session : `NightSessionState`
            The state.
        """
        return self.observatory.get_status(parts=["session"]).session


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Rig:
    """Set up a rig over a temporary folder.

    Returns
    -------
    rig : `Rig`
        The rig.
    """
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: tmp_path / "config.toml")
    config = AppConfiguration()
    config.update_config({
        "Wayfinding Library": {"path": str(tmp_path / "wayfinding_library")},
        "Observatory.Location": {"latitude": "39.7392", "longitude": "-104.9903", "elevation": "1600"},
    })
    return Rig(DiskButler(app_config=config), monkeypatch)


def test_run_sends_the_plan_and_returns_at_once(rig: Rig) -> None:
    """The result says the telescope has the night, and the state follows."""
    result = rig.observatory.start(rig.tonight())

    assert (result.outcome, result.reason) == ("ran", ekos_session.ACCEPTED)
    state = rig.state()
    assert (state.state, state.step, state.target_id, state.next_target_name) == (
        "running",
        "imaging",
        "M 106",
        "M 57",
    )
    assert (state.exposure.frames_taken, state.exposure.frames_planned, state.remaining_s) == (2, 5, 120)
    assert "<Count>5</Count>" in next(iter(rig.ekos.files.values()))


def test_the_state_is_rebuilt_after_a_restart(rig: Rig) -> None:
    """A new app reads the same target from Ekos alone."""
    rig.observatory.start(rig.tonight(ODD, "M 57"))

    rig.observatory = rig.restart()

    assert rig.state().target_id == ODD
    assert rig.state().state == "running"


def test_kstars_closed_and_computer_offline_are_states(rig: Rig) -> None:
    """Reading never raises."""
    rig.ekos.open = False
    assert rig.state().state == "idle"
    rig.ekos.offline = True
    state = rig.state()
    assert (state.state, state.message) == ("offline", None)


@pytest.mark.parametrize("seen_before", [True, False], ids=["night seen", "after a restart"])
def test_no_command_goes_past_a_night_that_cannot_be_reached(rig: Rig, seen_before: bool) -> None:
    """Nothing is sent; a stop still parks and says that it cannot tell."""
    schedule = rig.tonight()
    rig.observatory.start(schedule)
    if not seen_before:
        rig.observatory = rig.restart()
    rig.ekos.offline = True
    rig.ekos.log.clear()

    for command in (lambda: rig.observatory.start(schedule), rig.observatory.pause, rig.observatory.skip):
        with pytest.raises(ExternalServiceError, match="Nothing was sent"):
            command()
    assert rig.parks == []
    with pytest.raises(ExternalServiceError, match="may move again"):
        rig.observatory.stop(park=True)

    assert rig.parks == [True]
    assert rig.state().state == "offline"


def test_a_night_whose_startup_fails_is_sent_once_more(rig: Rig) -> None:
    """After a park that did not work, the first startup can fail."""
    rig.ekos.startup_fails = 1

    rig.observatory.start(rig.tonight())

    assert rig.ekos.log.count("Scheduler.start") == 2
    assert rig.state().state == "running"


def test_a_start_that_takes_nothing_says_why(rig: Rig) -> None:
    """Once more, and then the reason."""
    rig.ekos.startup_fails = 2

    with pytest.raises(HardwareError, match=r"did not start it\. It says: Startup queue failed"):
        rig.observatory.start(rig.tonight())

    assert rig.ekos.log.count("Scheduler.start") == 2


def test_a_plan_started_twice_is_sent_once(rig: Rig) -> None:
    """The second start does nothing; another plan is refused."""
    schedule = rig.tonight()
    rig.observatory.start(schedule)
    sent = rig.ekos.log.count("Scheduler.start")

    rig.observatory.start(schedule)

    assert rig.ekos.log.count("Scheduler.start") == sent
    # One of its observations is on it already: the same answer.
    rig.observatory.start(schedule.observations[1])
    assert rig.ekos.log.count("Scheduler.start") == sent
    # One with nothing to take is not put on the night.
    with pytest.raises(InvalidArgumentError, match="no exposures"):
        rig.observatory.start(rig.planner.observations.create(rig.library.targets.get(ODD), []))


def test_pause_waits_for_the_picture_and_start_resumes(rig: Rig) -> None:
    """A pause never cuts; a start takes a planned one back, or resumes."""
    schedule = rig.tonight()
    rig.observatory.start(schedule)

    rig.observatory.pause()
    assert rig.state().state == "pausing"
    rig.observatory.start(schedule)
    assert rig.state().state == "running"
    assert rig.ekos.log.count("Capture.toggleSequence") == 1

    rig.observatory.pause()
    rig.ekos.capture = 4
    assert rig.state().state == "paused"
    rig.observatory.start(schedule)

    assert rig.state().state == "running"
    assert "Capture.abort" not in rig.ekos.log


def test_pause_while_moving_is_refused(rig: Rig) -> None:
    """Ekos cannot pause between pictures."""
    rig.observatory.start(rig.tonight())
    rig.ekos.capture, rig.ekos.stage = 0, 1

    with pytest.raises(ConflictError, match="only be paused"):
        rig.observatory.pause()


def test_pause_between_pictures_tries_again(rig: Rig) -> None:
    """The next picture takes the pause."""
    rig.observatory.start(rig.tonight())
    rig.ekos.busy_pauses = 3

    rig.observatory.pause()

    assert rig.ekos.log.count("Capture.pause") == 4
    assert rig.state().state == "pausing"


def test_a_stop_ends_the_wait_of_a_pause(rig: Rig) -> None:
    """The stop goes through while the pause waits, and no error follows."""
    rig.observatory.start(rig.tonight())
    rig.ekos.busy_pauses = 1000
    rig.ekos.on_pause = lambda: rig.observatory.stop()

    rig.observatory.pause()

    assert rig.ekos.log.count("Capture.pause") == 1
    assert rig.state().state == "idle"


def test_skip_starts_again_without_the_current_target(rig: Rig) -> None:
    """The night is stopped, then started with the targets left."""
    rig.observatory.start(rig.tonight())

    rig.observatory.skip()

    assert [job["name"] for job in rig.ekos.jobs] == ["M 57"]
    assert rig.state().target_name == "M 57"
    assert rig.parks == []


def test_skip_of_the_last_target_ends_and_parks(rig: Rig) -> None:
    """With nothing next, the night ends as it would at dawn."""
    rig.observatory.start(rig.tonight("M 57"))

    rig.observatory.skip()

    assert rig.parks == [True]
    assert rig.state().state == "idle"


def test_a_skip_that_cannot_go_on_parks(rig: Rig) -> None:
    """The mount is not left tracking with no night."""
    rig.observatory.start(rig.tonight())
    rig.ekos.loads_work = False

    with pytest.raises(HardwareError, match="parked"):
        rig.observatory.skip()

    assert rig.parks == [True]


def test_stop_ends_the_night_before_the_park(rig: Rig) -> None:
    """Ekos is ended first, and a slew under way is stopped."""
    rig.observatory.start(rig.tonight())
    rig.ekos.mount = 2
    rig.ekos.log.clear()

    rig.observatory.stop(park=True)

    assert rig.ekos.log.index("Scheduler.stop") < rig.ekos.log.index("app.stop(park=True)")
    assert "Mount.abort" in rig.ekos.log
    assert rig.state().state == "idle"


def test_park_goes_on_when_the_night_does_not_end(rig: Rig) -> None:
    """The park is sent and the failure is told."""
    rig.observatory.start(rig.tonight())
    rig.ekos.stops_work = False

    with pytest.raises(HardwareError, match="may move again"):
        rig.observatory.stop(park=True)

    assert rig.parks == [True]


def test_a_finished_night_is_done_and_names_what_failed(rig: Rig) -> None:
    """Every job ended, one of them aborted."""
    rig.observatory.start(rig.tonight())
    rig.ekos.status, rig.ekos.current = 0, None
    rig.ekos.jobs[0]["state"], rig.ekos.jobs[1]["state"] = 5, 7

    state = rig.state()

    assert (state.state, state.message) == ("done", None)


def test_a_plan_with_nothing_missing_sends_nothing(rig: Rig) -> None:
    """An empty schedule is skipped."""
    schedule = rig.planner.schedules.create(current_night(datetime.now(UTC)), [])

    result = rig.observatory.start(schedule)

    assert result.outcome == "skipped"
    assert rig.ekos.files == {}


def test_targets_below_the_limit_are_left_out(rig: Rig) -> None:
    """One is named in the notes; a plan of only such targets is refused."""
    rig.low = {"M 106"}
    schedule = rig.tonight()

    result = rig.observatory.start(schedule)

    assert [job["name"] for job in rig.ekos.jobs] == ["M 57"]
    assert any("altitude limits" in note for note in result.notes)
    rig.observatory.stop()
    # The one that is too low stays on the schedule; the rest is sent again.
    again = rig.observatory.start(schedule.observations[0])
    assert any("altitude limits" in note for note in again.notes)


def test_monitor_mode_sends_nothing(rig: Rig) -> None:
    """Every command is refused; reading still works."""
    rig.observatory.start(rig.tonight())
    rig.allow()
    rig.ekos.log.clear()

    for command in (rig.observatory.pause, rig.observatory.skip, rig.observatory.stop):
        with pytest.raises(PermissionDeniedError):
            command()

    assert not [entry for entry in rig.ekos.log if entry.startswith("Scheduler.")]
    assert rig.state().state == "running"


def test_the_ssh_transport_quotes_every_value(tmp_path: Path) -> None:
    """The script runs in a real shell against a stand-in ``busctl``."""
    stand_in = tmp_path / "busctl"
    stand_in.write_text('#!/bin/sh\nfor last; do :; done\nprintf \'{"type":"s","data":["%s"]}\' "$last"\n')
    stand_in.chmod(0o755)

    def run_remote_command(script: str) -> str:
        """Run the script here.

        Returns
        -------
        output : `str`
            What it printed.
        """
        path = {"PATH": f"{tmp_path}:/usr/bin:/bin"}
        done = subprocess.run(["sh", "-c", script], capture_output=True, text=True, env=path, check=True)
        return done.stdout.strip()

    transport = SshTransport(SimpleNamespace(run_remote_command=run_remote_command))
    value = "a 'b' $(touch gone) ü"
    target = tmp_path / "night's plans" / "plan.esl"

    replies = transport.run([Call("d", "/p", "i", "m", "s", (value,))] * 2)
    transport.write_files({str(target): "<a>ü</a>\n"})

    assert [reply.value for reply in replies] == [value, value]
    assert transport.read_file(str(target)) == "<a>ü</a>\n"
    assert not Path("gone").exists()


class FakeGuider:
    """A PHD2 session that is busy until it is told to stop."""

    def __init__(self, app_state: str, *, stops: bool = True) -> None:
        """Start in a state, with its camera and mount connected."""
        self.app_state = app_state
        self.stops = stops
        self.connected = True
        self.refuses = False
        self.events: list[dict] = []
        self.asked: list[str] = []
        self.is_open = True

    def __enter__(self) -> FakeGuider:
        """Give the session.

        Returns
        -------
        session : `FakeGuider`
            This one.
        """
        return self

    def __exit__(self, *_details: object) -> None:
        """Close nothing."""

    def get_app_state(self) -> str:
        """Give the state.

        Returns
        -------
        state : `str`
            PHD2's name for it.
        """
        return self.app_state

    def get_connected(self) -> bool:
        """Say whether the camera and mount are connected.

        Returns
        -------
        connected : `bool`
            As set.
        """
        return self.connected

    def set_connected(self, connected: bool = True, timeout_seconds: float = 120.0) -> None:
        """Connect the camera and mount.

        Raises
        ------
        ExternalServiceError
            When it is set to refuse.
        """
        self.asked.append("set_connected")
        if self.refuses:
            raise ExternalServiceError("PHD2 refused set_connected: no camera", report="status")
        self.connected = connected

    def call(self, _method: str, **_options: object) -> str:
        """Answer the one question the watcher asks.

        Returns
        -------
        state : `str`
            PHD2's name for it.
        """
        return self.app_state

    def stop_capture(self, _timeout_seconds: float) -> None:
        """Stop, unless it is set not to."""
        self.asked.append("stop_capture")
        if self.stops:
            self.app_state = "Stopped"

    def events_since(self, after: int) -> list[dict]:
        """Give the newer events.

        Returns
        -------
        events : `list` [`dict`]
            The events.
        """
        return self.events[after:]

    @property
    def event_count(self) -> int:
        """How many events there are."""
        return len(self.events)

    def close(self) -> None:
        """Close."""
        self.is_open = False


def _with_guider(rig: Rig, guider: FakeGuider) -> FakeGuider:
    """Put a guider in the rig, which the app may command.

    Returns
    -------
    guider : `FakeGuider`
        The same one.
    """
    rig.allow(*observing_run.RUN_CAPABILITIES, ObservatoryCapability.AUTOGUIDING)
    rig.observatory._context.night_session.open_guider = lambda: guider
    return guider


def test_a_start_connects_phd2_before_the_plan_starts(rig: Rig) -> None:
    """PHD2 drops its camera and mount, and does not take them back."""
    guider = _with_guider(rig, FakeGuider("Stopped"))
    guider.connected = False

    result = rig.observatory.start(rig.tonight())

    assert (result.outcome, guider.connected) == ("ran", True)
    assert guider.asked == ["set_connected"]
    assert "Scheduler.start" in rig.ekos.log


def test_a_phd2_that_is_connected_is_left_alone(rig: Rig) -> None:
    """Only asked."""
    guider = _with_guider(rig, FakeGuider("Stopped"))

    rig.observatory.start(rig.tonight())

    assert guider.asked == []


def test_a_phd2_that_will_not_connect_is_told_and_nothing_starts(rig: Rig) -> None:
    """In plain words, before the plan is sent."""
    guider = _with_guider(rig, FakeGuider("Stopped"))
    guider.connected, guider.refuses = False, True

    with pytest.raises(HardwareError, match="PHD2 did not connect to the guide camera and the mount"):
        rig.observatory.start(rig.tonight())

    assert "Scheduler.start" not in rig.ekos.log
    assert rig.observatory._context.night_session.connecting is False


def test_phd2_is_not_connected_without_command_of_the_guider(rig: Rig) -> None:
    """The night starts, and PHD2 is Ekos's to speak to."""
    guider = _with_guider(rig, FakeGuider("Stopped"))
    guider.connected = False
    rig.allow(*observing_run.RUN_CAPABILITIES)

    result = rig.observatory.start(rig.tonight())

    assert (result.outcome, guider.asked) == ("ran", [])


def test_a_busy_guider_is_stopped_before_the_plan_starts(rig: Rig) -> None:
    """A calibration that another program started is ended first."""
    guider = _with_guider(rig, FakeGuider("Calibrating"))

    rig.observatory.start(rig.tonight())

    assert guider.asked == ["stop_capture"]
    assert rig.ekos.log.index("Guide.abort") < rig.ekos.log.index("Scheduler.start")


@pytest.mark.parametrize(
    ("may_command", "error"), [(True, HardwareError), (False, ConflictError)], ids=["stuck", "not ours"]
)
def test_a_guider_that_stays_busy_stops_the_start(rig: Rig, may_command: bool, error: type) -> None:
    """Nothing is sent while the guider works."""
    guider = _with_guider(rig, FakeGuider("Calibrating", stops=False))
    if not may_command:
        rig.allow(*observing_run.RUN_CAPABILITIES)

    with pytest.raises(error, match="guider"):
        rig.observatory.start(rig.tonight())

    assert "Scheduler.start" not in rig.ekos.log
    assert bool(guider.asked) == may_command


def test_a_calibration_with_no_progress_is_reported(rig: Rig) -> None:
    """After a minute with no calibration step, you are told to look."""
    rig.observatory.start(rig.tonight())
    guider = _with_guider(rig, FakeGuider("Calibrating"))
    rig.ekos.stage = 11
    assert rig.state().message is None

    rig.observatory._context.night_session.guider_progress_at -= 61
    assert rig.state().message == "The guide star is lost. Check the guider."

    guider.events.append({"Event": "Calibrating"})
    assert rig.state().message is None


@pytest.mark.parametrize("stage", [1, 5, 11, 13], ids=["moving", "aligning", "guiding", "imaging"])
def test_every_step_shows_the_frames_of_the_target(rig: Rig, stage: int) -> None:
    """Before the pictures, the counts come from the plan."""
    rig.observatory.start(rig.tonight())
    rig.ekos.stage, rig.ekos.completed = stage, 2

    state = rig.state()

    assert (state.exposure.frames_taken, state.exposure.frames_planned) == (2, 5)
    assert state.remaining_s == (120 if stage == 13 else 180)


@pytest.mark.parametrize(
    "error",
    [
        "Call failed: No such object path '/KStars/Ekos/Scheduler'",
        "Call failed: Property status was not found in object /KStars/Ekos/Scheduler",
    ],
    ids=["no object", "no property"],
)
def test_start_opens_a_window_never_opened(rig: Rig, error: str) -> None:
    """Before it, the telescope is idle, not offline: the computer answered."""
    rig.ekos.missing = {"Scheduler": error, "Capture": error}
    rig.ekos.indi_status = 0
    assert (rig.state().state, rig.state().message) == ("idle", None)

    rig.observatory.start(rig.tonight())

    names = [
        entry for entry in rig.ekos.log if entry in ("KStars.activateAction", "Ekos.start", "Scheduler.start")
    ]
    assert names == ["KStars.activateAction", "Ekos.start", "Scheduler.start"]


def test_a_window_that_does_not_open_is_told(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """Then only you can open it."""
    monkeypatch.setattr(ekos_session, "_OPEN_TRIES", 2)
    monkeypatch.setattr(ekos_session, "_WAIT_SECONDS", 0.0)
    rig.ekos.missing = {"Scheduler": "Call failed: No such object path '/KStars/Ekos/Scheduler'"}
    rig.ekos.window_opens = False

    with pytest.raises(ConflictError, match="Open the observing window"):
        rig.observatory.start(rig.tonight())

    assert rig.ekos.files == {}


def test_the_flip_is_shown_when_the_telescope_makes_it(rig: Rig) -> None:
    """The telescope's own option counts, also later when it is off."""
    sky = rig.planner._context.sky_engine
    assert sky.meridian_flip_delay_min == pytest.approx(4.0)
    rig.ekos.flip["MeridianFlipOffsetDegrees"] = 10.0

    rig.state()

    assert (sky.mount_flips, sky.meridian_flip_delay_min) == (True, pytest.approx(40.0))
    rig.ekos.offline = True
    rig.observatory = rig.restart()
    rig.state()
    assert sky.meridian_flip_delay_min == pytest.approx(40.0)
    rig.ekos.offline = False
    rig.ekos.flip["ExecuteMeridianFlip"] = False
    rig.observatory._context.night_session.flip_read_at = None
    rig.state()
    assert sky.mount_flips is False
    assert not [entry for entry in rig.ekos.log if entry.startswith("set MeridianFlip")]


def test_an_open_window_is_never_switched_off(rig: Rig) -> None:
    """The menu entry that opens the window also closes it."""
    rig.observatory.start(rig.tonight())

    assert "KStars.activateAction" not in rig.ekos.log


def test_a_capture_tool_not_yet_made_does_not_block(rig: Rig) -> None:
    """The scheduler starts Ekos itself."""
    rig.ekos.missing = {"Capture": "Call failed: No such object path '/KStars/Ekos/Capture'"}

    assert rig.state().state == "idle"
    rig.observatory.start(rig.tonight())

    assert rig.ekos.status == 2


def test_the_plan_never_switches_the_equipment_profile(rig: Rig) -> None:
    """The schedule names no profile of its own."""
    rig.observatory.start(rig.tonight())

    schedule = next(text for path, text in rig.ekos.files.items() if path.endswith("plan.esl"))
    assert "<Profile>Default</Profile>" in schedule


def _shown(rig: Rig, schedule: object) -> list:
    """Read the schedule as the planner shows it.

    Returns
    -------
    observations : `list` [`Observation`]
        In the schedule's order.
    """
    session = rig.observatory._context.night_session
    rig.planner._context.telescope_night = lambda: session.reading
    return rig.planner.schedules.get(schedule.night).observations


def test_the_plan_counts_what_the_telescope_has_taken(rig: Rig) -> None:
    """Before any download, the queue and its time left follow the night."""
    schedule = rig.tonight()
    rig.observatory.start(schedule)
    rig.ekos.jobs[0]["completedCount"] = 5
    rig.ekos.jobs[1]["completedCount"] = 2
    rig.ekos.current = 1
    rig.state()

    done, going = _shown(rig, schedule)

    assert (done.status, done.remaining.time_s) == ("complete", 0)
    assert going.status == "running"
    assert going.remaining.exposures[0].frames_taken == 2
    rig.observatory.stop()
    assert _shown(rig, schedule)[1].remaining.exposures[0].frames_taken == 2
    rig.observatory = rig.restart()
    assert _shown(rig, schedule)[1].remaining.exposures[0].frames_taken == 2


def test_a_downloaded_picture_is_not_counted_twice(rig: Rig) -> None:
    """Three were there before the plan was sent; two were taken since."""
    schedule = rig.tonight("M 106")
    observation = rig.butler.read_plan().observations[schedule.observations[0].id]
    telescope = TelescopeNight(observation.night, {"M 106": (2, 1)})

    for in_library, expected in ((3, 1), (4, 1), (5, 0)):
        missing = {0: 5 - in_library} if in_library < 5 else {}
        left = with_telescope(missing, observation, [observation], telescope)
        assert left.get(0, 0) == expected, in_library


@pytest.mark.parametrize(
    ("stage", "why"),
    [(5, "aligned"), (11, "guided"), (3, "focused"), (1, "photographed")],
)
def test_a_target_left_out_says_why(rig: Rig, stage: int, why: str) -> None:
    """On the session and on its own observation."""
    schedule = rig.tonight()
    rig.observatory.start(schedule)
    rig.ekos.stage = stage
    rig.state()
    rig.ekos.jobs[0]["state"], rig.ekos.current = 5, 1
    rig.ekos.stage = 1

    assert rig.state().message is None
    left_out = _shown(rig, schedule)[0]
    assert (left_out.status, left_out.reason) == (
        "incomplete",
        {
            "aligned": "Alignment failure",
            "focused": "Focus failure",
            "guided": "Guiding failure",
            "photographed": "Failed",
        }[why],
    )


def test_a_skipped_and_a_passed_over_target_are_marked(rig: Rig) -> None:
    """Each says so on its own observation."""
    rig.low = {"M 57"}
    schedule = rig.tonight("M 106", "M 57", ODD)

    rig.observatory.start(schedule)
    assert _shown(rig, schedule)[1].reason == "Too low"
    rig.observatory.skip()
    rig.state()

    skipped, low, going = _shown(rig, schedule)
    assert skipped.reason == "Skipped"
    assert low.status == "incomplete"
    assert going.status == "running"


def test_a_read_during_a_stop_leaves_nothing_out(rig: Rig) -> None:
    """Ekos marks every job given up when it is stopped."""
    schedule = rig.tonight()
    rig.observatory.start(schedule)
    rig.observatory._context.night_session.ending = True
    rig.ekos.jobs[0]["state"] = 5
    rig.state()
    rig.observatory._context.night_session.ending = False

    assert not _shown(rig, schedule)[0].reason.endswith("failure")


def test_an_earlier_target_that_waits_is_named_next(rig: Rig) -> None:
    """Ekos takes a later one while an earlier one is too low."""
    rig.observatory.start(rig.tonight())
    rig.ekos.current = 1

    assert rig.state().next_target_name == "M 106"


def test_a_finished_night_stays_done_and_says_nothing(rig: Rig) -> None:
    """Also after a restart, and after KStars is closed."""
    rig.observatory.start(rig.tonight())
    rig.ekos.status, rig.ekos.current = 0, None
    for job in rig.ekos.jobs:
        job["state"] = 7

    assert (rig.state().state, rig.state().message) == ("done", None)
    rig.ekos.open = False
    assert (rig.state().state, rig.state().message) == ("done", None)
    rig.ekos.open = True
    rig.observatory = rig.restart()
    assert (rig.state().state, rig.state().message) == ("done", None)


def test_the_end_of_the_night_reads_as_parking(rig: Rig) -> None:
    """Every job ended and the scheduler still works."""
    rig.observatory.start(rig.tonight())
    rig.ekos.current = None
    for job in rig.ekos.jobs:
        job["state"] = 7

    assert rig.state().step == "parking"


def test_a_resume_does_not_read_the_plan(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """You wait for this answer."""
    schedule = rig.tonight()
    rig.observatory.start(schedule)
    rig.ekos.capture = 4
    monkeypatch.setattr(schedule_run, "ScheduleRun", None)

    result = rig.observatory.start(schedule)

    assert (result.outcome, result.schedule) == ("ran", None)
    assert rig.ekos.capture == 2


def test_frames_are_found_under_the_folder_name_kstars_makes(tmp_path: Path) -> None:
    """The paths of the first night: "M 81" beside "M_81"."""
    send = "20261225T030542_5a0ed180a4"
    saved = {
        "M_81": f"Light/Luminance/{send}/M_81_Light_Luminance_30_secs_2026-12-24T20-24-45_008.fits",
        "M_52_-_Bubble_Nebula": (
            f"Light/Luminance/{send}/M_52_-_Bubble_Nebula_Light_Luminance_30_secs_2026-12-24T20-10-08_001.fits"
        ),
    }
    for folder, name in saved.items():
        (tmp_path / folder / name).parent.mkdir(parents=True)
        (tmp_path / folder / name).write_bytes(b"x")
    (tmp_path / "M 81").mkdir()
    driver = StellarMateInterface(host_alias="localhost", remote_pictures_path=str(tmp_path))

    def run_here(command: list[str]) -> str:
        """Run the remote command in a local shell.

        Returns
        -------
        output : `str`
            What it printed.
        """
        return subprocess.run(
            ["sh", "-c", command[-1]], capture_output=True, text=True, check=True
        ).stdout.strip()

    driver._run_command = run_here

    assert driver.remote_folder_names("M 81") == ["M 81", "M_81"]
    assert driver.remote_folder_names("M 52 - Bubble Nebula") == ["M_52_-_Bubble_Nebula"]
    for target, folder in (("M 81", "M_81"), ("M 52 - Bubble Nebula", "M_52_-_Bubble_Nebula")):
        names = driver.remote_folder_names(target)
        found = [path for name in names for path, _ in driver.list_remote_files_with_sizes(name)]
        assert found == [saved[folder]]


def test_a_skip_is_kept_and_no_later_run_takes_it(rig: Rig) -> None:
    """Also after a restart; a failed target is still sent."""
    schedule = rig.tonight("M 106", "M 57")
    rig.observatory.start(schedule)
    rig.ekos.completed = 1
    rig.ekos.jobs[0]["completedCount"] = 1
    rig.state()
    rig.observatory.skip()
    rig.ekos.jobs[0]["state"] = 5
    rig.observatory.stop()
    rig.observatory = rig.restart()

    rig.observatory.start(schedule)

    assert [job["name"] for job in rig.ekos.jobs] == ["M 57"]
    skipped = _shown(rig, schedule)[0]
    assert skipped.status == "incomplete"
    assert skipped.reason == "Skipped"
    assert skipped.remaining.time_s == 0


def test_a_run_with_only_skipped_targets_says_so(rig: Rig) -> None:
    """Nothing is sent."""
    schedule = rig.tonight("M 57")
    rig.observatory.start(schedule)
    rig.observatory.skip()
    rig.ekos.files.clear()

    result = rig.observatory.start(schedule)

    assert (result.outcome, result.reason) == ("skipped", schedule_run.SKIPPED_ALL)
    assert rig.ekos.files == {}


def test_adding_it_anew_takes_it_again(rig: Rig) -> None:
    """A new observation of the target is not skipped."""
    schedule = rig.tonight("M 57")
    rig.observatory.start(schedule)
    rig.observatory.skip()
    again = rig.planner.observations.create(
        rig.library.targets.get("M 57"),
        [ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=60.0, count=3)],
    )
    current = rig.planner.schedules.get(schedule.night)
    schedule = rig.planner.schedules.update(current, observations=[*current.observations, again])

    rig.observatory.start(schedule)

    assert [job["name"] for job in rig.ekos.jobs] == ["M 57"]
    sequences = [text for path, text in rig.ekos.files.items() if path.endswith(".esq")]
    assert "<Count>3</Count>" in sequences[-1]
    old, new = _shown(rig, schedule)
    assert old.reason == "Skipped"
    assert not new.reason.startswith(("Skipped", "Too low"))


def _planned(rig: Rig, name: str, chosen: str) -> object:
    """Make tonight's schedule of one row through one filter.

    Returns
    -------
    schedule : `ObservationSchedule`
        The schedule.
    """
    observation = rig.planner.observations.create(
        rig.library.targets.get(name),
        [ExposureRequest(frame_type="LIGHT", filter=chosen, exposure_s=60.0, count=2)],
    )
    return rig.planner.schedules.create(current_night(datetime.now(UTC)), [observation])


@pytest.mark.parametrize(
    ("wheel", "chosen", "sent"),
    [
        (SIMULATOR_WHEEL, "Star Analyzer 200", "SPEC"),
        (REAL_WHEEL, "Star Analyzer 200", "Spectroscopy"),
        (SIMULATOR_WHEEL, "Luminance", "L"),
        (REAL_WHEEL, "Luminance", "Luminance"),
        (SIMULATOR_WHEEL, "Ha", "H_Alpha"),
        (SIMULATOR_WHEEL, "OIII", "OIII"),
    ],
)
def test_the_plan_names_the_wheels_own_filter(rig: Rig, wheel: list[str], chosen: str, sent: str) -> None:
    """With two slots for one filter, the equipment's settings decide."""
    schedule = _planned(rig, "M 57", chosen)
    rig.butler.config.update_config({"Observatory.Filters": {"available": "L, SPEC"}})
    rig.wheel = wheel

    rig.observatory.start(schedule)

    sequence = next(text for path, text in rig.ekos.files.items() if path.endswith(".esq"))
    assert f"<Filter>{sent}</Filter>" in sequence


@pytest.mark.parametrize(
    ("wheel", "why"),
    [(REAL_WHEEL, "does not have"), (None, "cannot be read")],
    ids=["no such slot", "unreadable"],
)
def test_a_filter_is_never_sent_on_trust(rig: Rig, wheel: list[str] | None, why: str) -> None:
    """The start is refused and names the filter."""
    rig.wheel = wheel

    with pytest.raises(InvalidArgumentError, match=rf"OIII filter.*{why}"):
        rig.observatory.start(_planned(rig, "M 57", "OIII"))

    assert rig.ekos.files == {}


@pytest.mark.parametrize(
    ("header", "planned", "wrong"),
    [
        ("L", "SPEC", True),
        ("SPEC", "SPEC", False),
        ("Spectroscopy", "Spectroscopy", False),
        ("H_Alpha", "H_Alpha", False),
        ("Luminance", "L", False),
    ],
)
def test_a_picture_in_the_wrong_filter_is_not_counted(
    rig: Rig, tmp_path: Path, header: str, planned: str, wrong: bool
) -> None:
    """The header is read before the library sorts the picture."""
    rig.observatory.start(_planned(rig, "M 57", "Star Analyzer 200"))
    rig.ekos.jobs[0]["completedCount"] = 2
    rig.state()
    folder = tmp_path / "staging" / "Light" / planned / "20261225T030542_5a0ed180a4"
    folder.mkdir(parents=True)
    hdu = fits.PrimaryHDU()
    hdu.header["FILTER"] = header
    hdu.writeto(folder / "M_57.fits")

    remote_transfer_tasks._check_filters(rig.observatory._context, "M 57", [str(tmp_path / "staging")])

    # The app raises an alert for it, so the session does not say it too.
    assert rig.state().message is None
    session = rig.observatory._context.night_session
    assert ("M 57" in session.reading.miscounted) == wrong


@pytest.mark.parametrize("wheel", [SIMULATOR_WHEEL, REAL_WHEEL], ids=["simulator", "telescope"])
def test_a_filter_is_found_under_the_wheels_name(wheel: list[str]) -> None:
    """By either of its names."""
    found = hardware_operations.equivalent_filter_name(FilterType.SPEC.value, wheel)

    assert found in ("SPEC", "Spectroscopy")


def test_an_empty_slot_is_never_a_filter(rig: Rig) -> None:
    """A picture without a filter leaves the wheel where it is."""
    names = [
        hardware_operations.wheel_slot(rig.observatory._context, item, REAL_WHEEL) for item in FilterType
    ]
    assert set(names) == {None, "Spectroscopy", "Luminance"}
    rig.wheel = REAL_WHEEL

    rig.observatory.start(_planned(rig, "M 57", "None"))

    sequence = next(text for path, text in rig.ekos.files.items() if path.endswith(".esq"))
    assert "<Filter>" not in sequence


def test_a_reading_without_the_target_keeps_the_skip_and_its_count(rig: Rig) -> None:
    """Ekos drops its jobs during the reload and at the end."""
    schedule = rig.tonight("M 106", "M 57")
    rig.observatory.start(schedule)
    rig.ekos.completed = 2
    rig.observatory.skip()

    for jobs in (rig.ekos.jobs, []):
        rig.ekos.jobs = jobs
        rig.ekos.status, rig.ekos.current = 0, None
        rig.state()
        skipped = _shown(rig, schedule)[0]
        assert skipped.reason == "Skipped"
        assert skipped.remaining.exposures[0].frames_taken == 2
    rig.observatory = rig.restart()
    assert _shown(rig, schedule)[0].reason == "Skipped"


def test_complete_and_its_count_come_from_one_reading(rig: Rig) -> None:
    """Also before the last picture is downloaded."""
    schedule = rig.tonight("M 106")
    rig.observatory.start(schedule)
    rig.ekos.jobs[0]["completedCount"] = 5
    rig.state()

    done = _shown(rig, schedule)[0]

    assert done.status == "complete"
    assert [(row.frames_taken, row.frames_planned) for row in done.remaining.exposures] == [(5, 5)]


@pytest.mark.parametrize(("slot", "short"), [("Luminance", "L"), ("L", "L"), ("Spectroscopy", "SPEC")])
def test_the_status_names_a_filter_one_way(rig: Rig, slot: str, short: str) -> None:
    """Whatever the wheel calls it."""
    rig.observatory.start(rig.tonight())
    rig.ekos.filter_name = slot

    assert rig.state().exposure.filter == short


PICTURES = "/home/stellarmate/Pictures"
DARKS = f"{PICTURES}/.astrometrics-plans/darks"


def _with_darks(rig: Rig, names: tuple[str, ...] = ("M 106", "M 57")) -> object:
    """Make tonight's schedule with darks on each observation.

    Returns
    -------
    schedule : `ObservationSchedule`
        The schedule.
    """
    observations = [
        rig.planner.observations.create(
            rig.library.targets.get(name),
            [
                ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=60.0, count=5),
                ExposureRequest(frame_type="DARK", exposure_s=60.0, count=count),
            ],
        )
        for name, count in zip(names, (10, 20), strict=False)
    ]
    return rig.planner.schedules.create(current_night(datetime.now(UTC)), observations)


def _hold(rig: Rig) -> str:
    """Run a night with darks to its end, where the closing script waits.

    Returns
    -------
    send_id : `str`
        The send.
    """
    rig.package = _with_darks(rig)
    rig.observatory.start(rig.package)
    send_id = rig.ekos.files[f"{DARKS}/waiting"]
    rig.ekos.files[f"{DARKS}/holding"] = send_id
    rig.ekos.current, rig.ekos.capture = None, 19
    for job in rig.ekos.jobs:
        job["state"] = 7
    rig.ekos.log.clear()
    return send_id


def _save_darks(rig: Rig) -> None:
    """Put the log lines of every dark asked for on the telescope computer."""
    send_id = rig.ekos.files[f"{DARKS}/waiting"]
    count = sum(row["count"] for row in json.loads(rig.ekos.files[f"{DARKS}/darks.json"]))
    rig.ekos.captures = [f"Captured /Dark/{send_id}/dark_{place}.fits" for place in range(count)]


def test_the_darks_are_taken_once_after_the_last_target(rig: Rig) -> None:
    """Equal darks of two targets, the larger count; no target holds one."""
    send_id = _hold(rig)

    targets = [text for path, text in rig.ekos.files.items() if "-t4d" in path]
    assert not any("<Type>Dark</Type>" in text for text in targets)
    darks = rig.ekos.files[f"{DARKS}/darks.esq"]
    assert darks.count("<Job>") == 1
    assert "<Count>20</Count>" in darks
    assert f"/Dark/{send_id}/" in darks
    schedule = next(text for path, text in rig.ekos.files.items() if path.endswith("plan.esl"))
    assert f"<PreShutdownQueue>{DARKS}/after-night.json</PreShutdownQueue>" in schedule


def test_a_night_without_darks_closes_as_before(rig: Rig) -> None:
    """The schedule names no queue, and nothing is written for darks."""
    rig.observatory.start(rig.tonight())

    schedule = next(text for path, text in rig.ekos.files.items() if path.endswith("plan.esl"))
    assert "<ShutdownProcedure></ShutdownProcedure>" in schedule
    marks = {path.rsplit("/", 1)[1] for path in rig.ekos.files if "/darks/" in path}
    assert marks == {"between-targets.sh", "night-send"}


def test_the_darks_wait_for_you_and_resume_takes_them(rig: Rig) -> None:
    """Also after a restart; nothing moves the mount."""
    _hold(rig)
    rig.observatory = rig.restart()

    state = rig.state()
    assert (state.state, state.step, state.target_name, state.target_id) == (
        "paused",
        "waiting",
        "Calibration",
        None,
    )
    assert state.message == "Cover the telescope, then press Resume."
    rig.observatory.pause()
    assert "Capture.pause" not in rig.ekos.log

    rig.observatory.start(rig.package)

    asked = "Capture.getSequenceQueueStatus"
    assert [entry for entry in rig.ekos.log if entry.startswith("Capture.") and entry != asked] == [
        "Capture.clearSequenceQueue",
        "Capture.loadSequenceQueue",
        "Capture.start",
    ]
    assert not [entry for entry in rig.ekos.log if entry.split(".")[0] in ("Scheduler", "Mount", "Guide")]
    state = rig.state()
    assert (state.state, state.step, state.target_name) == ("running", "imaging", "Calibration")
    assert (state.exposure.filter, state.exposure.frames_planned, state.remaining_s) == ("Dark", 5, 120)


@pytest.mark.parametrize("command", ["stop", "skip"])
def test_stop_and_next_target_let_the_night_close(rig: Rig, command: str) -> None:
    """The scheduler is left to finish its closing."""
    _hold(rig)

    getattr(rig.observatory, command)()

    assert rig.ekos.files[f"{DARKS}/waiting"].startswith("skipped:")
    assert "Capture.abort" in rig.ekos.log
    assert "Scheduler.stop" not in rig.ekos.log


@pytest.mark.parametrize(("level", "covered"), [(505.0, True), (512.0, False)])
def test_a_dark_that_is_not_dark_stops_them(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, level: float, covered: bool
) -> None:
    """The first picture is compared with the library's level and set aside."""
    send_id = _hold(rig)
    monkeypatch.setattr(night_darks, "expected_level", lambda context, row: (500.0, 6.0))
    rig.observatory.start(rig.package)
    path = f"{PICTURES}/Dark/{send_id}/Dark_60_001.fits"
    rig.ekos.captures = [f"CaptureComplete,10.0,60.000,,-1.000,{path},0,{level},-1.000,ZWO"]

    state = rig.state()

    if covered:
        assert (state.state, rig.ekos.moved) == ("running", [])
        return
    assert (state.state, state.message) == (
        "paused",
        "The telescope is not covered. Cover it, then press Resume.",
    )
    assert rig.ekos.moved == [(path, f"{DARKS}/not-dark/Dark_60_001.fits")]
    assert "Capture.abort" in rig.ekos.log


def test_a_closing_before_the_last_target_is_let_go_on(rig: Rig) -> None:
    """Ekos also closes while it waits hours for a later target."""
    _hold(rig)
    rig.ekos.jobs[1]["state"] = 2

    assert rig.state().target_name != "Calibration"
    assert f"{DARKS}/go-on" in rig.ekos.files


def test_the_waiting_script_holds_and_lets_go(tmp_path: Path) -> None:
    """Run in a real shell: it ends when the darks are saved, or released."""
    folder = tmp_path / "plans" / "darks"
    pictures = tmp_path / "night's pictures"
    files = dark_files.write_darks(
        [dark_files.CalibrationRow(60.0, 1)],
        folder=str(folder),
        send_id="20261225T000000_abc",
        pictures_path=str(pictures),
        frame_size_px=(10, 10),
    )
    here = SimpleNamespace(
        run_remote_command=lambda text: subprocess.run(
            ["sh", "-c", text], capture_output=True, text=True, check=True
        ).stdout.strip()
    )
    SshTransport(here).write_files(files)
    script = str(folder / "wait-for-darks.sh")
    saved = pictures / "Dark" / "20261225T000000_abc"
    saved.mkdir(parents=True)
    (saved / "Dark_001.fits").write_bytes(b"x")

    subprocess.run([script], check=True, timeout=20)

    assert not (folder / "holding").exists()
    (folder / "waiting").write_text("released", encoding="utf-8")
    (saved / "Dark_001.fits").unlink()
    subprocess.run([script], check=True, timeout=20)


def _darks_only(rig: Rig) -> object:
    """Make tonight's schedule of darks alone.

    Returns
    -------
    schedule : `ObservationSchedule`
        The schedule.
    """
    observation = rig.planner.observations.create(
        rig.library.targets.get("M 57"), [ExposureRequest(frame_type="DARK", exposure_s=60.0, count=4)]
    )
    return rig.planner.schedules.create(current_night(datetime.now(UTC)), [observation])


def test_darks_alone_park_and_wait_without_a_slew(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """By day too: no schedule is loaded, and the night ends after them."""
    parked: list[bool] = []

    def park(_context: object) -> None:
        """Note the park, and have the mount arrive."""
        parked.append(True)
        rig.ekos.park_status = 1

    monkeypatch.setattr(hardware_operations, "park", park)
    monkeypatch.setattr(
        hardware_operations,
        "refresh_safety_assessment",
        lambda context: SafetyAssessment(verdict=SafetyVerdict.UNSAFE),
    )
    rig.ekos.indi_status = 0
    schedule = _darks_only(rig)

    rig.observatory.start(schedule)

    assert parked == [True]
    assert "Ekos.start" in rig.ekos.log
    assert not [entry for entry in rig.ekos.log if entry.startswith("Scheduler.")]
    state = rig.state()
    assert (state.state, state.target_name) == ("paused", "Calibration")
    assert state.message == "Cover the telescope, then press Resume."

    rig.observatory.start(schedule)
    assert rig.state().state == "running"
    _save_darks(rig)
    rig.ekos.queue_status = "Complete"

    assert (rig.state().state, rig.state().message) == ("done", None)
    _assert_still_connected(rig)


def _assert_still_connected(rig: Rig) -> None:
    """Check that nothing disconnected, stopped Ekos or moved the mount."""
    forbidden = ("Ekos.stop", "Ekos.disconnectDevices", "Mount.unpark")
    assert not [entry for entry in rig.ekos.log if entry.startswith(forbidden)]
    assert (rig.ekos.indi_status, rig.ekos.park_status) == (2, 1)


@pytest.mark.parametrize("app_restarted", [False, True])
def test_the_last_dark_of_darks_alone_leaves_the_devices_connected(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, app_restarted: bool
) -> None:
    """Also when a new app sees it; the wait is marked as taken."""
    _parks_at_once(rig, monkeypatch)
    rig.ekos.indi_status = 0
    schedule = _darks_only(rig)
    rig.observatory.start(schedule)
    rig.observatory.start(schedule)
    if app_restarted:
        rig.observatory = rig.restart()
    _save_darks(rig)
    rig.ekos.queue_status = "Complete"

    for _look in range(2):
        assert rig.state().state == "done"
    assert rig.ekos.files[f"{DARKS}/waiting"].startswith("taken:")
    _assert_still_connected(rig)


@pytest.mark.parametrize("taking", [False, True], ids=["while they wait", "while they are taken"])
@pytest.mark.parametrize("button", ["stop", "park", "next target"])
def test_stop_park_and_next_target_on_darks_alone_leave_the_devices_connected(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, button: str, taking: bool
) -> None:
    """Only the darks end: nothing disconnects, and Ekos stays open."""
    _parks_at_once(rig, monkeypatch)
    rig.ekos.indi_status = 0
    schedule = _darks_only(rig)
    rig.observatory.start(schedule)
    if taking:
        rig.observatory.start(schedule)

    if button == "next target":
        rig.observatory.skip()
    else:
        rig.observatory.stop(park=button == "park")

    for _look in range(2):
        state = rig.state()
        assert (state.state, state.target_name) == ("idle", "Calibration")
    assert rig.ekos.files[f"{DARKS}/waiting"].startswith("skipped:")
    _assert_still_connected(rig)


@pytest.mark.parametrize("stale", ["Complete", "Aborted"])
def test_darks_held_after_a_skip_are_not_taken_until_they_are_saved(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, stale: str
) -> None:
    """The camera's queue can still say the lights before them are done."""
    monkeypatch.setattr(hardware_operations, "park", lambda context: setattr(rig.ekos, "park_status", 1))
    rig.observatory.start(_with_darks(rig, ("M 106",)))
    rig.ekos.queue_status = stale

    rig.observatory.skip()

    for _look in range(2):
        state = rig.state()
        assert (state.state, state.target_name) == ("paused", "Calibration")
    assert not rig.ekos.files[f"{DARKS}/waiting"].startswith("taken")


@pytest.mark.parametrize("app_restarted", [False, True])
def test_darks_the_app_never_saw_taken_are_not_taken_again(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, app_restarted: bool
) -> None:
    """They are on the telescope computer, and Start copies them first."""
    schedule = _with_darks(rig, ("M 106",))
    rig.observatory.start(schedule)
    rig.observatory.stop()
    rig.ekos.status, rig.ekos.current, rig.ekos.jobs = 0, None, []
    # Every picture was taken while the app read nothing of the night.
    now = datetime.now(UTC)
    rig.library.frames_by_target["M 106"].extend(
        make_frame(place, target_id="M 106", exposure_s=60.0, taken=now) for place in range(5)
    )
    on_telescope = [
        SimpleNamespace(
            capture=SimpleNamespace(exposure_s=60.0, gain=None, offset=None, binning=1, started_at=now)
        )
        for _ in range(10)
    ]
    here: list[object] = []
    rig.library.calibration = SimpleNamespace(frames=SimpleNamespace(query=lambda **_kind: list(here)))
    copied: list[str] = []

    def download(_context: object, kind: str) -> None:
        """Copy the darks into the library."""
        copied.append(kind)
        here[:] = on_telescope

    monkeypatch.setattr(ekos_session.remote_sync, "download_frames", download)
    if app_restarted:
        rig.observatory = rig.restart()
    sent_before = dict(rig.ekos.files)

    result = rig.observatory.start(schedule)

    assert copied == ["dark"]
    assert result.outcome == "skipped"
    assert rig.ekos.files == sent_before


def test_darks_of_a_finished_observation_go_with_the_next_send(rig: Rig) -> None:
    """Stop and Start leaves them the night's to take."""
    schedule = _with_darks(rig)
    rig.observatory.start(schedule)
    first = rig.ekos.files[f"{DARKS}/darks.json"]
    rig.observatory.stop()
    rig.ekos.status, rig.ekos.current, rig.ekos.jobs = 0, None, []
    done = schedule.observations[0]
    rig.library.frames_by_target[done.target_id].extend(
        make_frame(place, target_id=done.target_id, exposure_s=60.0, taken=datetime.now(UTC))
        for place in range(5)
    )

    rig.observatory.start(schedule)

    assert json.loads(rig.ekos.files[f"{DARKS}/darks.json"]) == json.loads(first)


def test_next_target_on_the_last_target_goes_on_to_the_darks(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The schedule ends, the mount parks and the darks wait."""
    monkeypatch.setattr(hardware_operations, "park", lambda context: setattr(rig.ekos, "park_status", 1))
    rig.observatory.start(_with_darks(rig, ("M 106",)))

    rig.observatory.skip()

    state = rig.state()
    assert (state.state, state.target_name) == ("paused", "Calibration")
    assert rig.parks == []
    assert "Ekos.stop" not in rig.ekos.log

    rig.observatory.stop()
    assert rig.ekos.files[f"{DARKS}/waiting"].startswith("skipped:")
    assert "Ekos.stop" not in rig.ekos.log


def test_your_own_shutdown_tasks_run_after_the_darks_and_come_back(rig: Rig) -> None:
    """Your park is not repeated; the next night names your queue again."""
    own = "/home/stellarmate/my-shutdown.json"
    rig.ekos.settings = f"[Scheduler]\nSchedulerPreShutdownScript={own}\nSchedulerShutdownEnabled=true\n"
    rig.ekos.files[own] = json.dumps({
        "tasks": [
            {"template_id": "mount_park"},
            {"template_id": "dome_park"},
            {"template_id": "script_execute", "parameters": {"script_path": "/x/power-off.sh"}},
        ]
    })
    schedule = _with_darks(rig)

    rig.observatory.start(schedule)

    names = [task["template_id"] for task in json.loads(rig.ekos.files[f"{DARKS}/after-night.json"])["tasks"]]
    assert names.count("mount_park") == 1
    assert names[0] == "mount_park"
    assert names[-2:] == ["dome_park", "script_execute"]
    rig.observatory.stop()
    rig.ekos.jobs, rig.ekos.status = [], 0
    rig.ekos.files = {path: text for path, text in rig.ekos.files.items() if not path.endswith(".esl")}
    rows = [ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=60.0, count=1)]
    without = rig.planner.observations.create(rig.library.targets.get(ODD), rows)
    # A night without darks: only the new observation is on the schedule.
    current = rig.planner.schedules.get(current_night(datetime.now(UTC)))
    rig.planner.schedules.update(current, observations=[])

    rig.observatory.start(without)

    schedule = next(text for path, text in rig.ekos.files.items() if path.endswith("plan.esl"))
    assert f"<PreShutdownQueue>{own}</PreShutdownQueue>" in schedule
    assert "<ShutdownProcedure enabled='true'>" in schedule


def _closing(rig: Rig) -> list[str]:
    """Send a night with darks and read how it closes.

    Returns
    -------
    names : `list` [`str`]
        The tasks of the queue, without the repeats of the wait.
    """
    rig.observatory.start(_with_darks(rig))
    tasks = json.loads(rig.ekos.files[f"{DARKS}/after-night.json"])["tasks"]
    return list(dict.fromkeys(task["template_id"] for task in tasks))


@pytest.mark.parametrize("setting", ["", "/usr/share/kstars/taskqueue/collections/observatory_shutdown.json"])
def test_the_usual_closing_is_the_one_of_that_kstars(rig: Rig, setting: str) -> None:
    """KStars 3.8.3 has no ``dome_shutter_close``; a later one may."""
    rig.ekos.settings = f"[Scheduler]\nSchedulerPreShutdownScript={setting}\n"

    assert _closing(rig) == ["dustcap_park", "mount_park", "script_execute", "dome_park"]


def test_a_closing_that_ekos_names_and_is_gone_is_written_again(rig: Rig) -> None:
    """With neither the darks queue nor your note, the night would not park."""
    rig.ekos.settings = f"[Scheduler]\nSchedulerPreShutdownScript={DARKS}/after-night.json\n"

    rig.observatory.start(rig.tonight())

    closing = json.loads(rig.ekos.files[f"{DARKS}/after-night.json"])["tasks"]
    assert "mount_park" in [task["template_id"] for task in closing]


def test_a_closing_of_your_own_is_left_alone(rig: Rig) -> None:
    """Nothing is written over what you set."""
    rig.ekos.settings = "[Scheduler]\nSchedulerPreShutdownScript=/home/stellarmate/mine.json\n"

    rig.observatory.start(rig.tonight())

    assert not any(path.endswith(("after-night.json", "mine.json")) for path in rig.ekos.files)


def test_the_apps_own_closing_is_never_taken_for_yours(rig: Rig) -> None:
    """With your note lost, each night would hold one more wait."""
    rig.ekos.settings = f"[Scheduler]\nSchedulerPreShutdownScript={DARKS}/after-night.json\n"
    earlier = [{"template_id": "script_execute", "device": "", "parameters": {"script_path": "w.sh"}}]
    rig.ekos.files[f"{DARKS}/after-night.json"] = json.dumps({"tasks": earlier})

    rig.observatory.start(_with_darks(rig))

    tasks = json.loads(rig.ekos.files[f"{DARKS}/after-night.json"])["tasks"]
    scripts = {task["parameters"].get("script_path") for task in tasks} - {None}
    assert scripts == {f"{DARKS}/wait-for-darks.sh"}


def test_a_newer_kstars_closes_the_shutter_too(rig: Rig) -> None:
    """Its own usual tasks are read, not a list in the app."""
    closing = (*CLOSING_TASKS[:2], "dome_shutter_close", "dome_park")
    rig.ekos.task_files = task_files(closing, known=("dome_shutter_close",))

    assert _closing(rig)[-2:] == ["dome_shutter_close", "dome_park"]


def test_a_task_that_kstars_does_not_know_is_never_sent(rig: Rig) -> None:
    """One such task would make KStars refuse the whole queue."""
    own = "/home/stellarmate/mine.json"
    rig.ekos.settings = f"[Scheduler]\nSchedulerPreShutdownScript={own}\n"
    rig.ekos.files[own] = json.dumps({
        "tasks": [{"template_id": "dome_shutter_close"}, {"template_id": "dome_park"}]
    })

    assert _closing(rig) == ["mount_park", "script_execute", "dome_park"]


def test_no_night_with_darks_starts_when_the_closing_cannot_be_read(rig: Rig) -> None:
    """The darks would never wait, and the telescope would just close."""
    rig.ekos.task_files = {}

    with pytest.raises(HardwareError, match="how it closes a night"):
        rig.observatory.start(_with_darks(rig))

    assert "Scheduler.start" not in rig.ekos.log


def test_the_wait_goes_on_into_the_next_day(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """The afternoon after, it is the same session and Resume still works."""
    _hold(rig)
    tomorrow = observing_night_id(time.time() + 86400.0)
    monkeypatch.setattr(night_reading, "tonight_id", lambda: tomorrow)
    monkeypatch.setattr(night_state, "tonight_id", lambda: tomorrow)
    monkeypatch.setattr(schedule_run, "current_night", lambda now: tomorrow)
    rig.observatory = rig.restart()

    assert (rig.state().state, rig.state().target_name) == ("paused", "Calibration")
    rig.observatory.start(rig.package)
    assert rig.state().state == "running"
    rig.ekos.status, rig.ekos.queue_status = 0, "Complete"
    del rig.ekos.files[f"{DARKS}/holding"]

    assert rig.state().state == "done"


def test_the_margin_comes_from_the_stored_darks(tmp_path: Path) -> None:
    """Their median, and at least one pixel noise above it."""
    generator = np.random.default_rng(1)
    frames = []
    for number in range(4):
        path = tmp_path / f"dark{number}.fits"
        fits.PrimaryHDU(np.round(generator.normal(396.0, 5.9, (210, 210))).astype(np.uint16)).writeto(path)
        capture = SimpleNamespace(camera="ZWO", exposure_s=60.0, gain=0, offset=10)
        frames.append(SimpleNamespace(path=str(path), capture=capture))
    library = SimpleNamespace(calibration=SimpleNamespace(frames=SimpleNamespace(query=lambda kind: frames)))
    context = SimpleNamespace(astrometrics=library, active_camera=lambda: SimpleNamespace(name="ZWO"))

    level, margin = night_darks.expected_level(context, dark_files.CalibrationRow(60.0, 1, gain=0, offset=10))

    assert level == pytest.approx(396.0, abs=1.0)
    assert 4.0 < margin < 8.0
    assert not night_darks.is_too_bright(399.0, (level, margin))
    assert night_darks.is_too_bright(410.0, (level, margin))


@pytest.mark.parametrize(
    ("values", "starts_at"),
    [
        ({}, "02:00:00"),
        ({"timing": "START_AT", "timing_at": "01:00:00"}, "01:00:00"),
        ({"timing": "FINISH_BY", "timing_at": "02:01:00"}, "02:00:00"),
    ],
    ids=["soonest waits for dark", "a set time is kept", "to finish by is not before dark"],
)
def test_the_start_sent_to_the_telescope(rig: Rig, values: dict[str, str], starts_at: str) -> None:
    """The telescope gets the start, and no twilight rule of its own."""
    day = (datetime.now(UTC) + timedelta(days=1)).date().isoformat()
    rig.dusk = datetime.fromisoformat(f"{day}T02:00:00+00:00")
    if "timing_at" in values:
        values = {**values, "timing_at": f"{day}T{values['timing_at']}+00:00"}
    observation = rig.planner.observations.create(
        rig.library.targets.get("M 106"),
        [ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=60.0, count=5)],
        **values,
    )

    rig.observatory.start(rig.planner.schedules.create(current_night(datetime.now(UTC)), [observation]))

    schedule = next(text for path, text in rig.ekos.files.items() if path.endswith(".esl"))
    assert f'<Condition value="{day}T{starts_at}Z">At</Condition>' in schedule
    assert "Twilight" not in schedule


@pytest.mark.parametrize(
    ("offset_h", "written"),
    [(6.0, "07:00:00+06:00"), (-7.0, "18:00:00-07:00"), (5.5, "06:30:00+05:30")],
    ids=["east of Greenwich", "west of it", "half an hour"],
)
def test_a_set_start_is_written_in_the_time_of_kstars(rig: Rig, offset_h: float, written: str) -> None:
    """KStars misreads a time given in UTC by the offset of its site."""
    day = datetime.now(UTC).date() + timedelta(days=1)
    rig.ekos.utc_offset_h = offset_h
    observation = rig.planner.observations.create(
        rig.library.targets.get("M 106"),
        [ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=60.0, count=5)],
        timing="START_AT",
        timing_at=f"{day.isoformat()}T01:00:00+00:00",
    )

    rig.observatory.start(rig.planner.schedules.create(current_night(datetime.now(UTC)), [observation]))

    schedule = next(text for path, text in rig.ekos.files.items() if path.endswith(".esl"))
    local = day if offset_h > 0 else day - timedelta(days=1)
    assert f'<Condition value="{local.isoformat()}T{written}">At</Condition>' in schedule


def test_every_focus_shows_as_focusing_and_a_good_one_clears_the_failure(rig: Rig) -> None:
    """Ekos's focus status is read by its method, for any focus run."""
    rig.observatory.start(rig.tonight())
    memory = rig.observatory._context.night_session
    memory.focus_message = "Refocus failed."
    rig.ekos.stage, rig.ekos.focus = 13, 5

    assert rig.state().step == "focusing"

    rig.ekos.focus = 1
    assert rig.state().message is None


@pytest.mark.parametrize("how", ["stop", "park", "skip"])
def test_stop_park_and_next_target_abort_a_running_focus(
    rig: Rig, how: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ekos goes on focusing when only its schedule is stopped."""
    monkeypatch.setattr(hardware_operations, "park", lambda context: None)
    rig.observatory.start(rig.tonight())
    rig.ekos.focus = 5
    rig.ekos.log.clear()

    if how == "skip":
        rig.observatory.skip()
    else:
        rig.observatory.stop(park=how == "park")

    assert "Focus.abort" in rig.ekos.log


def test_counts_of_two_jobs_of_one_target_add_up(rig: Rig) -> None:
    """M 106, M 57, M 106: two jobs of M 106, each with its own pictures."""
    schedule = rig.tonight("M 106", "M 57", "M 106")
    rig.observatory.start(schedule)

    names = [job["name"] for job in rig.ekos.jobs]
    assert names == ["M 106", "M 57", "M 106"]

    rig.ekos.jobs[0]["completedCount"] = 5
    rig.ekos.jobs[2]["completedCount"] = 2
    rig.ekos.current = 2
    rig.state()

    assert [one.remaining.exposures[0].frames_taken if one.remaining else 5 for one in _shown(rig, schedule)][
        2
    ] == 2


def test_rows_of_one_target_that_follow_each_other_stay_one_job(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No second slew, and the row that may start now does not wait."""
    # Whatever the time of day the test runs at.
    monkeypatch.setattr(observation_records, "solar_altitude_deg", lambda location, moment: -30.0)
    later = datetime.now(UTC) + timedelta(hours=3)
    observations = [
        rig.planner.observations.create(
            rig.library.targets.get("M 57"),
            [ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=60.0, count=2, offset=10)],
            timing="START_AT",
            timing_at=at,
        )
        for at in (later, datetime.now(UTC) + timedelta(seconds=1))
    ]
    time.sleep(1.1)
    schedule = rig.planner.schedules.create(current_night(datetime.now(UTC)), observations)

    rig.observatory.start(schedule)

    schedule = next(text for path, text in rig.ekos.files.items() if path.endswith("plan.esl"))
    assert schedule.count("<Job>") == 1
    assert "<Condition>ASAP</Condition>" in schedule
    sequence = next(text for path, text in rig.ekos.files.items() if path.endswith(".esq"))
    assert "<OneElement name='OFFSET'>10</OneElement>" in sequence


def test_the_last_night_is_taken_out_before_the_new_one_loads(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its failed jobs must not read as this night's."""
    rig.observatory.start(rig.tonight())
    rig.observatory.stop()
    rig.ekos.jobs = [{"name": "M 57", "sequence": "file:///x/old/000-t4d203537.esq", "state": 5}]
    rig.ekos.log.clear()

    rows = [ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=60.0, count=1)]
    left: list[int] = []

    def assess(_context: object) -> SafetyAssessment:
        """Count the jobs Ekos still holds while the night is prepared.

        Returns
        -------
        assessment : `SafetyAssessment`
            Safe weather.
        """
        left.append(len(rig.ekos.jobs))
        return SafetyAssessment(verdict=SafetyVerdict.SAFE)

    monkeypatch.setattr(hardware_operations, "refresh_safety_assessment", assess)

    rig.observatory.start(rig.planner.observations.create(rig.library.targets.get("M 106"), rows))

    # Looked at again after the last night is taken out.
    assert left[-1] == 0


def test_darks_that_never_waited_are_said_to_be_missing(rig: Rig) -> None:
    """The waiting script failed and Ekos disconnected: say so."""
    _hold(rig)
    del rig.ekos.files[f"{DARKS}/holding"]
    rig.ekos.status, rig.ekos.indi_status = 0, 0

    state = rig.state()

    assert (state.state, state.target_name, state.message) == ("idle", "Calibration", None)
    rig.observatory.start(rig.package)
    assert "Scheduler.loadScheduler" in rig.ekos.log


OWN_QUEUE = "/home/stellarmate/my-shutdown.json"


def _own_queue(rig: Rig) -> None:
    """Have the owner's queue in Ekos, and ours in its place after a load."""
    rig.ekos.settings = (
        f"[Scheduler]\nSchedulerPreShutdownScript={OWN_QUEUE}\nSchedulerShutdownEnabled=false\n"
    )
    rig.ekos.files[OWN_QUEUE] = json.dumps({"tasks": [{"template_id": "mount_park"}]})


def _script_never_starts(rig: Rig) -> None:
    """Ekos's closing fails, and Ekos disconnects its devices."""
    del rig.ekos.files[f"{DARKS}/holding"]
    rig.ekos.status, rig.ekos.indi_status = 0, 0


def _closing_fails_and_stays_connected(rig: Rig) -> None:
    """KStars ends a failed closing without closing Ekos."""
    del rig.ekos.files[f"{DARKS}/holding"]
    rig.ekos.status = 0
    rig.state()
    rig.observatory._context.night_session.unattended_since -= 61.0


def _ekos_closes_during_the_wait(rig: Rig) -> None:
    """Kill the script, so that its mark stays."""
    rig.ekos.status, rig.ekos.indi_status = 0, 0


def _kstars_closes_and_opens(rig: Rig) -> None:
    """Leave the mark, with a KStars that forgot the night."""
    rig.ekos.open = False
    state = rig.state()
    assert (state.state, state.target_name) == ("idle", "Calibration")
    rig.ekos.open, rig.ekos.status, rig.ekos.indi_status, rig.ekos.jobs = True, 0, 0, []


def _the_link_is_lost_meanwhile(rig: Rig) -> None:
    """Ekos closes while nobody can see it."""
    rig.ekos.offline = True
    assert rig.state().state == "offline"
    rig.ekos.offline = False
    _ekos_closes_during_the_wait(rig)


def _the_app_is_closed_meanwhile(rig: Rig) -> None:
    """Let a new app find it."""
    _ekos_closes_during_the_wait(rig)
    rig.observatory = rig.restart()


@pytest.mark.parametrize(
    "ending",
    [
        _script_never_starts,
        _closing_fails_and_stays_connected,
        _ekos_closes_during_the_wait,
        _kstars_closes_and_opens,
        _the_link_is_lost_meanwhile,
        _the_app_is_closed_meanwhile,
    ],
)
def test_a_night_whose_darks_nobody_waits_for_ends(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, ending: Callable[[Rig], None]
) -> None:
    """Your shutdown setting comes back, and Start takes only the darks."""
    monkeypatch.setattr(hardware_operations, "park", lambda context: setattr(rig.ekos, "park_status", 1))
    _own_queue(rig)
    _hold(rig)
    ending(rig)

    for _look in range(2):
        state = rig.state()
        assert (state.state, state.target_name) == ("idle", "Calibration")

    assert rig.ekos.files[f"{DARKS}/waiting"].startswith("skipped:")
    back = rig.ekos.files[f"{DARKS}/give-back.esl"]
    assert f"<ShutdownProcedure enabled='false'><PreShutdownQueue>{OWN_QUEUE}</PreShutdownQueue>" in back
    assert "<Job>" not in back
    assert rig.ekos.log.count("Scheduler.loadScheduler") == 1
    assert json.loads(rig.ekos.files[f"{DARKS}/your-shutdown.json"])["replaced"] is False

    monkeypatch.setattr(ekos_session, "_targets", _only_darks)
    rig.observatory.start(rig.package)
    state = rig.state()
    assert (state.state, state.target_name) == ("paused", "Calibration")
    assert rig.ekos.log.count("Scheduler.loadScheduler") == 1


def _only_darks(_context: object, state: object) -> tuple:
    """Say that every picture of the sky was taken.

    Returns
    -------
    targets : `tuple`
        No targets, and the darks.
    """
    return [], [], {}, [ExposureRequest(frame_type="DARK", exposure_s=60.0, count=20)]


def test_your_shutdown_setting_waits_for_ekos_to_take_it(rig: Rig) -> None:
    """Also with no queue of your own; and not while the darks wait."""
    rig.ekos.settings = "[Scheduler]\nSchedulerPreShutdownScript=\n"
    _hold(rig)
    assert rig.state().state == "paused"
    assert "Scheduler.loadScheduler" not in rig.ekos.log

    rig.ekos.loads_work = False
    _ekos_closes_during_the_wait(rig)
    rig.state()
    assert json.loads(rig.ekos.files[f"{DARKS}/your-shutdown.json"])["replaced"] is True

    rig.ekos.loads_work = True
    rig.observatory._context.night_session.shutdown_try_at = 0.0
    rig.state()
    assert json.loads(rig.ekos.files[f"{DARKS}/your-shutdown.json"])["replaced"] is False
    assert "<PreShutdownQueue></PreShutdownQueue>" in rig.ekos.files[f"{DARKS}/give-back.esl"]


def test_kstars_asks_nothing_before_the_darks(rig: Rig) -> None:
    """The camera counts as one with a shutter; the owner's list comes back."""
    rig.ekos.shutter["shutterfulCCDs"] = ["My DSLR"]
    _hold(rig)
    assert rig.ekos.shutter["shutterfulCCDs"] == ["My DSLR", "ZWO CCD ASI533MM Pro"]
    rig.observatory = rig.restart()
    rig.observatory.start(rig.package)
    assert rig.state().state == "running"
    assert len(rig.ekos.shutter["shutterfulCCDs"]) == 2

    _ekos_closes_during_the_wait(rig)
    rig.state()

    assert rig.ekos.shutter["shutterfulCCDs"] == ["My DSLR"]


def test_a_list_the_owner_changed_meanwhile_stays(rig: Rig) -> None:
    """Also for a camera that was in it already, nothing is written."""
    _hold(rig)
    rig.ekos.shutter["shutterfulCCDs"] = ["Another"]
    _ekos_closes_during_the_wait(rig)
    rig.state()
    assert rig.ekos.shutter["shutterfulCCDs"] == ["Another"]


def test_darks_that_do_not_begin_are_told(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """KStars remembers an answer it got before the list was set."""
    _hold(rig)
    rig.observatory.start(rig.package)
    none_yet = NightSessionExposure(filter="L", exposure_s=60.0, frames_taken=0, frames_planned=20)
    monkeypatch.setattr(night_darks, "exposure_of", lambda _transport: (none_yet, 9.0))
    assert rig.state().message is None

    rig.observatory._context.night_session.darks_started_at -= 151.0

    assert "waiting for an answer on its own screen" in rig.state().message


def test_after_the_darks_nobody_is_asked_to_cover_the_telescope(rig: Rig) -> None:
    """Ekos goes on closing; the sentence belongs to the time before them."""
    send_id = _hold(rig)
    rig.ekos.queue_status = "Complete"
    assert rig.state().message == "Cover the telescope, then press Resume."

    rig.ekos.captures = [
        f"CaptureComplete,1,60,,-1,/p/Dark/{send_id}/{number}.fits,0,400" for number in range(20)
    ]

    state = rig.state()
    assert (state.state, state.step, state.message) == ("stopping", "parking", None)


@pytest.mark.parametrize("with_darks", [True, False])
def test_a_closing_that_fails_in_ekos_is_told(rig: Rig, with_darks: bool) -> None:
    """Ekos commands this park, so the app only tells."""
    if with_darks:
        _hold(rig)
        del rig.ekos.files[f"{DARKS}/holding"]
    else:
        rig.observatory.start(rig.tonight())
        rig.ekos.current = None
        for job in rig.ekos.jobs:
            job["state"] = 7
    rig.ekos.status, rig.ekos.indi_status = 0, 0
    rig.ekos.scheduler_log = [
        "2026-12-26T01:00:09 Pre-shutdown queue failed: Mount Park timed out",
        "2026-12-26T01:00:01 Executing pre-shutdown tasks from /x.json...",
    ]

    state = rig.state()

    assert state.state == ("idle" if with_darks else "done")
    assert "(Mount Park timed out). Check that the mount is parked." in state.message


def test_an_old_failure_is_not_told_again(rig: Rig) -> None:
    """The last closing went well."""
    rig.ekos.scheduler_log = [
        "2026-12-26T01:00:01 Executing pre-shutdown tasks from /x.json...",
        "2026-12-25T01:00:09 Pre-shutdown queue failed: Mount Park timed out",
    ]
    assert night_closing.why_closing_failed(rig.ekos) is None


def test_a_schedule_of_somebody_else_is_left_alone(rig: Rig) -> None:
    """Giving the setting back would take its jobs out."""
    _hold(rig)
    _ekos_closes_during_the_wait(rig)
    rig.ekos.jobs = [{"name": "Mine", "sequence": "file:///home/me/mine.esq", "state": 0, "stage": 0}]

    rig.state()

    assert "Scheduler.loadScheduler" not in rig.ekos.log


def test_a_stop_before_the_darks_gives_the_setting_back(rig: Rig) -> None:
    """The night never comes to its darks, and no wait is left behind."""
    _own_queue(rig)
    rig.observatory.start(_with_darks(rig))
    rig.observatory.stop()

    state = rig.state()

    assert (state.state, state.target_name) == ("idle", None)
    assert rig.ekos.files[f"{DARKS}/waiting"] == "released"
    assert OWN_QUEUE in rig.ekos.files[f"{DARKS}/give-back.esl"]


def test_darks_all_in_the_log_are_said_to_be_taken(rig: Rig) -> None:
    """The sentence stays in place of the finished night's."""
    send_id = _hold(rig)
    del rig.ekos.files[f"{DARKS}/holding"]
    rig.ekos.status, rig.ekos.indi_status = 0, 0
    rig.ekos.captures = [
        f"CaptureComplete,1,60,,-1,/p/Dark/{send_id}/{number}.fits,0,400" for number in range(20)
    ]

    for _look in range(2):
        state = rig.state()
        assert (state.state, state.message) == ("done", None)


def test_darks_alone_are_named_darks_at_once_and_stop_is_honored(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """While the mount parks: a status, not offline, and Stop ends it."""
    seen: list[tuple[str, str | None]] = []

    def park(_context: object) -> None:
        """Look at the state, press Stop, then let the mount arrive."""
        state = rig.state()
        seen.append((state.state, state.target_name))
        rig.observatory.stop()
        rig.ekos.park_status = 1

    monkeypatch.setattr(hardware_operations, "park", park)

    rig.observatory.start(_darks_only(rig))

    assert seen == [("running", "Calibration")]
    assert not night_darks.is_waiting(rig.ekos, night_darks.darks_folder(rig.observatory._context))
    assert rig.state().state != "paused"


def test_a_wait_for_darks_alone_is_found_after_a_restart(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """A new app reads the marker files and the capture tool, then resumes."""
    monkeypatch.setattr(hardware_operations, "park", lambda context: setattr(rig.ekos, "park_status", 1))
    schedule = _darks_only(rig)
    rig.observatory.start(schedule)
    rig.ekos.log.clear()

    rig.observatory = rig.restart()

    state = rig.state()
    assert (state.state, state.target_name, state.message) == (
        "paused",
        "Calibration",
        "Cover the telescope, then press Resume.",
    )
    assert "Capture.getSequenceQueueStatus" in rig.ekos.log
    rig.observatory.start(schedule)
    assert rig.state().state == "running"


@pytest.mark.parametrize("offset", [None, 10])
def test_stored_darks_of_another_offset_do_not_move_the_limit(tmp_path: Path, offset: int | None) -> None:
    """Frames cut off at zero and offset 0 are left out of the level."""
    generator = np.random.default_rng(1)
    frames = []
    for number, (stored, level) in enumerate([(0, 0.0)] * 8 + [(0, 100.0)] * 2 + [(10, 396.0)] * 4):
        path = tmp_path / f"dark{number}.fits"
        noise = 0.0 if level == 0 else 5.9
        pixels = np.round(generator.normal(level, noise, (210, 210))).clip(0)
        fits.PrimaryHDU(pixels.astype(np.uint16)).writeto(path)
        capture = SimpleNamespace(camera="ZWO", exposure_s=60.0, gain=0, offset=stored)
        frames.append(SimpleNamespace(path=str(path), capture=capture))
    library = SimpleNamespace(calibration=SimpleNamespace(frames=SimpleNamespace(query=lambda kind: frames)))
    context = SimpleNamespace(astrometrics=library, active_camera=lambda: SimpleNamespace(name="ZWO"))

    level, margin = night_darks.expected_level(
        context, dark_files.CalibrationRow(60.0, 1, gain=0, offset=offset)
    )

    assert level == pytest.approx(396.0, abs=1.0)
    assert 4.0 < margin < 8.0


def _dithering(rig: Rig, **sizes: float) -> object:
    """Make tonight's schedule with one row each, some with dithering.

    Parameters
    ----------
    rig : `Rig`
        The planner.
    **sizes : `float`
        By target name with ``_`` for a space, the dither size; 0 for none.

    Returns
    -------
    schedule : `ObservationSchedule`
        The schedule.
    """
    rows = [ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=60.0, count=4)]
    observations = [
        rig.planner.observations.create(
            rig.library.targets.get(name.replace("_", " ")),
            rows,
            dither=DitherConfig(enabled=size > 0, every_n_frames=2, pixels=size or 3.0),
        )
        for name, size in sizes.items()
    ]
    return rig.planner.schedules.create(current_night(datetime.now(UTC)), observations)


def _rows_dither(rig: Rig) -> list[str]:
    """Give what each sequence says about dithering, in the plan's order.

    Returns
    -------
    values : `list` [`str`]
        The text of each ``GuideDitherPerJob``.
    """
    return [
        value
        for path, text in sorted(rig.ekos.files.items())
        if path.endswith(".esq") and "/darks/" not in path
        for value in re.findall(r"<GuideDitherPerJob>(-?\d+)<", text)
    ]


@pytest.fixture
def sizes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make 1 main camera pixel 0.3 guide camera pixels."""
    monkeypatch.setattr(ekos_dither, "guide_pixels", lambda context, pixels: round(pixels * 0.3, 2))


_YOURS = {
    "DitherEnabled": False,
    "DitherFrames": 5,
    "DitherPixels": 2.0,
    "DitherSettle": 0,
    "RememberJobProgress": False,
}
"""The fake's options before a night."""


def test_a_plan_without_dithering_switches_it_off_and_gives_yours_back(rig: Rig, sizes: None) -> None:
    """Every row says -1; only the switch and kept progress change."""
    rig.ekos.options["DitherEnabled"] = True
    rig.observatory.start(_dithering(rig, M_106=0, M_57=0))

    assert _rows_dither(rig) == ["-1", "-1"]
    assert rig.ekos.options == {**_YOURS, "RememberJobProgress": True}
    rig.observatory.stop()
    assert rig.ekos.options == {**_YOURS, "DitherEnabled": True}


def test_ekos_is_given_the_plans_interval_and_gets_yours_back(rig: Rig, sizes: None) -> None:
    """Ekos counts a job's first dither from the option, not from the row."""
    rig.observatory.start(_dithering(rig, M_106=3.0))

    assert "set DitherFrames=2" in rig.ekos.log
    assert rig.ekos.options["DitherFrames"] == 2
    rig.observatory.stop()
    assert rig.ekos.options["DitherFrames"] == 5


def test_the_largest_size_serves_the_night_and_stop_gives_yours_back(rig: Rig, sizes: None) -> None:
    """Frequency stays per row."""
    rig.observatory.start(_dithering(rig, M_106=3.0, M_57=5.0))

    assert _rows_dither(rig) == ["2", "2"]
    assert rig.ekos.options == {
        "DitherEnabled": True,
        "DitherFrames": 2,
        "DitherPixels": 1.5,
        "DitherSettle": 6,
        "RememberJobProgress": True,
    }
    rig.observatory.stop()
    assert rig.ekos.options == _YOURS


def test_a_restart_and_a_second_send_do_not_save_our_values(rig: Rig, sizes: None) -> None:
    """A lost app and a night that ended meanwhile: yours come back."""
    schedule = _dithering(rig, M_106=3.0)
    rig.observatory.start(schedule)
    rig.observatory = rig.restart()
    rig.ekos.status, rig.ekos.current, rig.ekos.jobs = 0, None, []
    rig.observatory._context.night_session.dither_sending = True
    rig.observatory.start(schedule)
    rig.ekos.status, rig.ekos.current, rig.ekos.jobs = 0, None, []
    rig.observatory = rig.restart()

    rig.state()

    assert rig.ekos.options == _YOURS


def test_a_value_you_changed_meanwhile_stays(rig: Rig, sizes: None) -> None:
    """Only what still holds our value is put back."""
    rig.observatory.start(_dithering(rig, M_106=3.0))
    rig.ekos.options["DitherPixels"] = 4.0

    rig.observatory.stop()

    assert rig.ekos.options == {**_YOURS, "DitherPixels": 4.0}


def test_the_night_starts_when_ekos_takes_no_dither_setting(rig: Rig, sizes: None) -> None:
    """It is not dithered then."""
    rig.ekos.refuses_options = True

    rig.observatory.start(_dithering(rig, M_106=3.0))

    assert "Scheduler.start" in rig.ekos.log


def test_a_dither_shows_as_dithering_and_keeps_the_count(rig: Rig) -> None:
    """Then as taking pictures again; the phase stays running."""
    rig.observatory.start(rig.tonight())
    rig.ekos.stage, rig.ekos.capture = 13, 9

    state = rig.state()
    assert (state.state, state.step, state.exposure.frames_taken) == ("running", "dithering", 2)

    rig.ekos.capture = 2
    assert rig.state().step == "imaging"


def test_a_pause_waits_out_a_long_dither(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """Ekos takes no pause during a dither; the pause is asked again."""
    monkeypatch.setattr(ekos_session, "_WAIT_SECONDS", 0.05)
    rig.observatory.start(rig.tonight())
    rig.ekos.stage, rig.ekos.capture = 13, 9
    looks: list[int] = []

    def dithering() -> None:
        """End the dither well after the usual wait for a pause."""
        looks.append(1)
        if len(looks) == 10:
            rig.ekos.capture = 2

    rig.ekos.on_pause = dithering

    rig.observatory.pause()

    assert rig.state().state == "pausing"
    assert len(looks) >= 10


def _observe(rig: Rig, rows: list[ExposureRequest], name: str = "M 106") -> object:
    """Make an observation and put it in tonight's schedule.

    Returns
    -------
    observation : `Observation`
        The new observation.
    """
    observation = rig.planner.observations.create(rig.library.targets.get(name), rows)
    night = current_night(datetime.now(UTC))
    existing = rig.planner.schedules.query(night=night)
    schedules = list(existing)
    if schedules:
        current = schedules[0]
        rig.planner.schedules.update(current, observations=[*current.observations, observation])
    else:
        rig.planner.schedules.create(night, [observation])
    return observation


def _lights(count: int) -> list[ExposureRequest]:
    """Give one row of sky pictures.

    Returns
    -------
    rows : `list` [`ExposureRequest`]
        The row.
    """
    return [ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=20.0, count=count)]


def _finish(rig: Rig) -> None:
    """Let the night take everything and end."""
    for job in rig.ekos.jobs:
        job["state"], job["completedCount"] = 7, job["sequenceCount"]
    rig.ekos.status, rig.ekos.current = 0, None


def _taken(rig: Rig, observation: object) -> tuple[str, int]:
    """Give an observation's status and first count.

    Returns
    -------
    status, frames : `str`, `int`
        The status and the frames of its first row.
    """
    shown = _shown_one(rig, observation)
    rows = shown.remaining.exposures if shown.remaining else []
    return shown.status, rows[0].frames_taken if rows else -1


def test_an_observation_made_after_the_send_counts_nothing(rig: Rig) -> None:
    """Twelve new pictures are not six already taken."""
    first = _observe(rig, _lights(6))
    rig.observatory.start(rig.planner.schedules.query(night=current_night(datetime.now(UTC)))[0])
    _finish(rig)
    rig.state()
    second = _observe(rig, _lights(12))
    for _look in range(2):
        rig.state()

    assert _taken(rig, second) == ("planned", 0)
    rig.observatory = rig.restart()
    rig.state()
    assert _taken(rig, second) == ("planned", 0)
    assert _taken(rig, first)[0] == "complete"


def test_two_observations_of_a_target_in_one_send_keep_their_own_counts(rig: Rig) -> None:
    """One job, counted in order; one made afterwards stays out."""
    first, second = _observe(rig, _lights(4)), _observe(rig, _lights(4))
    rig.observatory.start(rig.planner.schedules.query(night=current_night(datetime.now(UTC)))[0])
    rig.ekos.current, rig.ekos.completed, rig.ekos.stage = 0, 6, 13
    rig.ekos.jobs[0]["completedCount"] = 6
    rig.state()
    third = _observe(rig, _lights(4))
    rig.observatory.stop()
    rig.state()

    assert _taken(rig, first) == ("complete", 4)
    assert _taken(rig, second)[1] == 2
    assert _taken(rig, third)[1] == 0


def test_only_the_observations_of_the_job_taken_are_running(rig: Rig) -> None:
    """Not a later visit of the same target."""
    early = _observe(rig, _lights(4), "M 57")
    _observe(rig, _lights(4), "M 106")
    late = _observe(rig, _lights(4), "M 57")
    rig.observatory.start(rig.planner.schedules.query(night=current_night(datetime.now(UTC)))[0])
    rig.ekos.current, rig.ekos.stage, rig.ekos.completed = 0, 13, 0
    rig.state()

    assert _shown_status(rig, early) == "running"
    assert _shown_status(rig, late) == "planned"


def _shown_status(rig: Rig, observation: object) -> str:
    """Give an observation's status as the running app reads it.

    Returns
    -------
    status : `str`
        The status.
    """
    return _shown_one(rig, observation).status


def _shown_one(rig: Rig, observation: object) -> object:
    """Give one observation as the running app reads it.

    Returns
    -------
    observation : `Observation`
        With the telescope's counts.
    """
    schedule = rig.planner.schedules.query(night=current_night(datetime.now(UTC)))[0]
    return next(item for item in _shown(rig, schedule) if item.id == observation.id)


def test_new_darks_alone_are_not_complete_while_a_night_is_known(rig: Rig) -> None:
    """Nothing was taken for them."""
    _observe(rig, _lights(2), "M 57")
    rig.observatory.start(rig.planner.schedules.query(night=current_night(datetime.now(UTC)))[0])
    _finish(rig)
    rig.ekos.status, rig.ekos.current = 2, 0
    rig.state()
    darks = _observe(rig, [ExposureRequest(frame_type="DARK", exposure_s=60.0, count=6)])

    assert _shown_status(rig, darks) != "complete"


def test_a_start_after_a_finished_night_connects_first(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """The wheel cannot be read while the devices are disconnected."""

    def names(_context: object) -> list[str]:
        """Give the wheel's names only when connected.

        Returns
        -------
        names : `list` [`str`]
            The slots, or none.
        """
        return list(SIMULATOR_WHEEL) if rig.ekos.indi_status == 2 else []

    monkeypatch.setattr(hardware_operations, "read_filter_names", names)
    rig.ekos.indi_status = 0
    rig.observatory.start(rig.tonight("M 57"))

    assert rig.ekos.log.index("Ekos.start") < rig.ekos.log.index("Scheduler.loadScheduler")


def test_a_stop_while_connecting_sends_nothing(rig: Rig) -> None:
    """The state meanwhile is a status, not offline."""
    seen: list[str] = []
    rig.ekos.indi_status = 0
    original = rig.ekos._command

    def command(tool: str, call: Call) -> list:
        """Look and press Stop while the devices connect.

        Returns
        -------
        values : `list`
            The fake's answer.
        """
        if (tool, call.method) == ("Ekos", "start"):
            seen.append(rig.state().state)
            rig.observatory.stop()
        return original(tool, call)

    rig.ekos._command = command

    result = rig.observatory.start(rig.tonight("M 57"))

    assert seen == ["running"]
    assert result.outcome == "skipped"
    assert "Scheduler.loadScheduler" not in rig.ekos.log
    assert "Ekos.stop" not in rig.ekos.log
    assert rig.ekos.indi_status == 2


def test_the_settle_time_keeps_a_longer_one_of_yours(rig: Rig, sizes: None) -> None:
    """And puts it back as it was."""
    rig.ekos.options["DitherSettle"] = 30

    rig.observatory.start(_dithering(rig, M_106=3.0))

    assert rig.ekos.options["DitherSettle"] == 30
    rig.observatory.stop()
    assert rig.ekos.options["DitherSettle"] == 30


def _sent_counts(rig: Rig) -> list[str]:
    """Give the counts of every row that Ekos holds now, in job order.

    Returns
    -------
    counts : `list` [`str`]
        The text of each ``Count``.
    """
    return [
        value
        for job in rig.ekos.jobs
        for value in re.findall(r"<Count>(\d+)<", rig.ekos.files[job["sequence"].removeprefix("file://")])
    ]


def _two_rows(rig: Rig) -> object:
    """Plan six pictures through one filter and four through another.

    Returns
    -------
    observation : `Observation`
        The observation, in tonight's schedule.
    """
    rows = [
        ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=20.0, count=6),
        ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=30.0, count=4),
    ]
    return _observe(rig, rows)


def _start(rig: Rig) -> None:
    """Press Start on tonight's schedule."""
    rig.observatory.start(rig.planner.schedules.query(night=current_night(datetime.now(UTC)))[0])


def _stop_after(rig: Rig, taken: int) -> None:
    """Let the job take some pictures, then stop the night."""
    rig.ekos.current, rig.ekos.stage, rig.ekos.completed = 0, 13, taken
    rig.ekos.jobs[0]["completedCount"] = taken
    rig.state()
    rig.observatory.stop()
    rig.state()


def _missing_rows(rig: Rig, observation: object) -> list[int]:
    """Give the frames the card says are missing, row by row.

    Returns
    -------
    missing : `list` [`int`]
        One number for each row.
    """
    shown = _shown_one(rig, observation)
    return [row.frames_planned - row.frames_taken for row in shown.remaining.exposures]


def test_a_second_start_sends_what_the_card_says_is_missing(rig: Rig) -> None:
    """Also after a restart, and with nothing downloaded yet."""
    observation = _two_rows(rig)
    _start(rig)
    _stop_after(rig, 7)
    rig.observatory = rig.restart()

    assert _missing_rows(rig, observation) == [0, 3]
    _start(rig)

    assert _sent_counts(rig) == ["3"]
    _stop_after(rig, 2)
    assert _missing_rows(rig, observation) == [0, 1]
    _start(rig)
    assert _sent_counts(rig) == ["1"]


def test_a_bad_or_lost_frame_can_be_taken_again_after_the_download(rig: Rig) -> None:
    """A set-aside frame at once; one that never came after the download."""
    observation = _two_rows(rig)
    _start(rig)
    _stop_after(rig, 6)
    now = datetime.now(UTC)
    frames = [
        make_frame(
            index,
            target_id="M 106",
            exposure_s=20.0,
            taken=now + timedelta(seconds=index),
            excluded=index == 0,
        )
        for index in range(5)
    ]
    rig.library.frames_by_target["M 106"] = frames[:1]

    assert _missing_rows(rig, observation) == [1, 4]
    rig.library.frames_by_target["M 106"] = frames
    assert _missing_rows(rig, observation) == [1, 4]

    remote_sync._settle_counts(rig.observatory._context, ["M 106"])

    assert _missing_rows(rig, observation) == [2, 4]
    rig.state()
    assert _missing_rows(rig, observation) == [2, 4]


def test_a_download_during_the_night_drops_no_count(rig: Rig) -> None:
    """Only a night known to have ended settles its counts."""
    observation = _two_rows(rig)
    _start(rig)
    rig.ekos.current, rig.ekos.stage, rig.ekos.completed = 0, 13, 3
    rig.ekos.jobs[0]["completedCount"] = 3
    rig.state()

    remote_sync._settle_counts(rig.observatory._context, ["M 106"])

    assert _missing_rows(rig, observation) == [3, 4]


def test_a_finished_observation_keeps_full_rows_without_a_live_reading(rig: Rig) -> None:
    """While the next send goes out, its count must not fall."""
    observation = _observe(rig, _lights(6))
    _start(rig)
    _finish(rig)
    rig.state()
    rig.observatory._context.night_session.reading = None

    shown = _shown_one(rig, observation)

    assert [(row.frames_taken, row.frames_planned) for row in shown.remaining.exposures] == [(6, 6)]


def test_a_parked_telescopes_observation_is_not_running(rig: Rig) -> None:
    """A recent picture says nothing of a night the app knows of."""
    observation = _observe(rig, _lights(4))
    _start(rig)
    _stop_after(rig, 1)
    rig.library.frames_by_target["M 106"] = [
        make_frame(1, target_id="M 106", exposure_s=20.0, taken=datetime.now(UTC))
    ]

    assert _shown_status(rig, observation) != "running"


def _waiting_file(rig: Rig) -> str:
    """Name the file the wait script of the current job keeps.

    Returns
    -------
    path : `str`
        The path.
    """
    sequence = next(path for path in rig.ekos.files if path.endswith(".esq"))
    return f"{sequence.rsplit('/', 1)[0]}/000-waiting"


def test_a_picture_held_for_its_time_is_a_wait(rig: Rig) -> None:
    """The step says waiting, not that pictures are taken."""
    rig.observatory.start(rig.tonight())
    until = datetime.now(UTC).replace(microsecond=0) + timedelta(minutes=8)
    rig.ekos.pictures_taken = 0
    rig.ekos.files[_waiting_file(rig)] = f"{int(until.timestamp())}\n"

    assert rig.state().step == "waiting"
    rig.ekos.files[_waiting_file(rig)] = "1\n"
    assert rig.state().step == "imaging"


@pytest.mark.parametrize("command", ["stop", "skip"])
def test_stop_and_next_target_end_a_waiting_script(rig: Rig, command: str) -> None:
    """The script on the telescope computer is told to end."""
    rig.observatory.start(rig.tonight())
    folder = _waiting_file(rig).rsplit("/", 1)[0]

    getattr(rig.observatory, command)()

    assert f"{folder}/wait-over" in rig.ekos.files


def test_pictures_before_the_asked_time_are_logged_once(rig: Rig, caplog: pytest.LogCaptureFixture) -> None:
    """A telescope computer that cannot run the script says nothing itself."""
    rig.observatory.start(rig.tonight())
    until = (datetime.now(UTC) + timedelta(minutes=8)).strftime("%Y-%m-%dT%H:%M:%SZ")
    script = _waiting_file(rig).replace("000-waiting", "000-wait.sh")
    rig.ekos.files[script] = f"#!/bin/sh\n# Holds the first picture until {until}.\n"
    rig.ekos.completed = 2

    with caplog.at_level(logging.WARNING):
        rig.state()
        assert rig.state().step == "imaging"

    assert caplog.text.count("did not run the wait script") == 1


def test_each_job_keeps_its_own_observations_beside_a_wait_script(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A script written for a job is not counted as a job."""
    later = datetime.now(UTC) + timedelta(hours=1)
    monkeypatch.setattr(schedule_run.ScheduleRun, "_first_picture_floor", lambda *_: later)
    tonight = rig.tonight()

    rig.observatory.start(tonight)

    assert any(path.endswith("-wait.sh") for path in rig.ekos.files)
    sent = json.loads(next(text for path, text in rig.ekos.files.items() if path.endswith("sent.json")))
    sequences = sorted(path.rsplit("/", 1)[1] for path in rig.ekos.files if path.endswith(".esq"))
    assert sorted(sent) == sequences
    assert [sent[name][0][0] for name in sequences] == [item.id for item in tonight.observations]


def _forecast(rig: Rig, dark_ends_in_h: float, starts_in_h: dict[str, float]) -> None:
    """Give the start a forecast: when dark ends and when targets begin."""

    def planned_night(night: str) -> SimpleNamespace:
        """Make the night's schedule as the planner would give it.

        Returns
        -------
        schedule : `SimpleNamespace`
            The parts the start reads.
        """
        now = datetime.now(UTC)
        items = [
            SimpleNamespace(
                id=item.id,
                target_id=item.target_id,
                expected=SimpleNamespace(
                    start_at=now + timedelta(hours=starts_in_h.get(item.target_id, 0.0)), problem_kind=None
                ),
            )
            for item in rig.planner.observations.query(night=night)
        ]
        return SimpleNamespace(dark_end_at=now + timedelta(hours=dark_ends_in_h), observations=items)

    rig.observatory._context.planned_night = planned_night


@pytest.mark.parametrize(
    ("dark_ends_in_h", "starts_in_h", "sentence"),
    [
        (-0.1, {}, schedule_run.PAST_DAWN),
        (1.0, {"M 106": 2.0, "M 57": 14.0}, schedule_run.NOTHING_BEFORE_DAWN),
    ],
    ids=["after dawn", "in the dark"],
)
def test_a_start_with_nothing_left_before_dawn_moves_nothing(
    rig: Rig, dark_ends_in_h: float, starts_in_h: dict[str, float], sentence: str
) -> None:
    """Nothing is put on the coming evening, and nothing opens or slews."""
    tonight = rig.tonight()
    _forecast(rig, dark_ends_in_h, starts_in_h)
    rig.ekos.log.clear()

    with pytest.raises(ConflictError) as refusal:
        rig.observatory.start(tonight)

    assert str(refusal.value) == sentence
    assert rig.ekos.files == {}
    assert not [call for call in rig.ekos.log if call.startswith(("Scheduler.", "Ekos.", "INDI."))]


def test_a_target_too_late_for_the_dark_is_not_sent(rig: Rig) -> None:
    """It stays on the schedule as it was, and the start says so."""
    tonight = rig.tonight()
    _forecast(rig, 1.0, {"M 57": 2.0})

    result = rig.observatory.start(tonight)

    assert [job["name"] for job in rig.ekos.jobs] == ["M 106"]
    assert "M 57 was not sent: it cannot be taken before dawn." in result.notes
    kept = rig.planner.schedules.get(tonight.night).observations
    assert [(item.target_id, item.status == "incomplete") for item in kept][1] == ("M 57", False)


def test_darks_are_still_taken_when_no_picture_is_in_time(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """Darks need no sky, so those of a target too late are taken too."""
    started: list[list[ExposureRequest]] = []
    monkeypatch.setattr(ekos_session, "_start_darks_only", lambda *args: started.append(args[4]))
    schedule = _with_darks(rig)
    _forecast(rig, -0.1, {})

    result = rig.observatory.start(schedule)

    assert result.outcome == "ran"
    assert [(row.exposure_s, row.count) for row in started[0]] == [(60.0, 20)]
    assert rig.ekos.jobs == []


@pytest.mark.parametrize("hour", [2, 9, 14, 21])
@pytest.mark.parametrize("zone", ["UTC", "America/Denver", "Pacific/Auckland"])
def test_the_cards_and_a_start_have_the_same_dark(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, zone: str, hour: int
) -> None:
    """Also on a computer in another zone than the telescope, at any hour."""
    monkeypatch.setenv("TZ", zone)
    time.tzset()
    now = datetime(2026, 12, 26, hour, 54, tzinfo=UTC)
    monkeypatch.setattr(planning_context, "utc_now", lambda: now)
    try:
        cards = rig.planner.schedules.get(current_night(now))
        dusk, _note = _REAL_DARKNESS(None, cards)
    finally:
        monkeypatch.delenv("TZ")
        time.tzset()

    assert dusk == cards.dark_start_at is not None


def _day(monkeypatch: pytest.MonkeyPatch) -> None:
    """Put the Sun above the horizon for the start."""
    monkeypatch.setattr(schedule_run, "sun_is_up", lambda *_: True)


@pytest.mark.parametrize("alone", [False, True], ids=["a schedule", "one observation"])
def test_a_start_by_day_is_refused_and_told_apart(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, alone: bool
) -> None:
    """Nothing is stored or sent, and nothing waits for the evening."""
    plan = rig.tonight()
    if alone:
        plan = rig.planner.observations.create(
            rig.library.targets.get("M 106"),
            [ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=60.0, count=5)],
        )
    _day(monkeypatch)
    rig.ekos.log.clear()

    with pytest.raises(ConflictError) as refusal:
        rig.observatory.start(plan)

    assert (str(refusal.value), refusal.value.details) == (schedule_run.SUN_IS_UP, {"daylight": True})
    assert rig.ekos.files == {}
    assert not [call for call in rig.ekos.log if call.startswith(("Scheduler.", "Ekos.", "INDI."))]
    if alone:
        assert rig.planner.observations.get(plan.id).night is None


def test_a_start_in_daylight_only_tracks_and_waits_for_no_dark(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every target goes now, with nothing that needs stars."""
    later = datetime.now(UTC) + timedelta(hours=6)
    rig.dusk = later
    tonight = rig.tonight()
    _day(monkeypatch)
    _forecast(rig, -0.1, {})
    monkeypatch.setattr(schedule_run, "_darkness", lambda *_: (later, ""))

    result = rig.observatory.start(tonight, in_daylight=True)

    assert result.outcome == "ran"
    assert [job["name"] for job in rig.ekos.jobs] == ["M 106", "M 57"]
    schedule = next(text for path, text in rig.ekos.files.items() if path.endswith(".esl"))
    assert schedule.count("<Steps><Step>Track</Step></Steps>") == 2
    assert "Guide" not in schedule and "Focus" not in schedule and ">At</Condition>" not in schedule
    assert not [path for path in rig.ekos.files if path.endswith("-wait.sh")]


def test_in_daylight_changes_nothing_after_dark(rig: Rig) -> None:
    """The leave counts only while the Sun is up."""
    rig.observatory.start(rig.tonight(), in_daylight=True)

    schedule = next(text for path, text in rig.ekos.files.items() if path.endswith(".esl"))
    assert "Guide" in schedule


def _near(monkeypatch: pytest.MonkeyPatch) -> None:
    """Put every target near the Sun, as the astronomy layer would say."""
    monkeypatch.setattr(sun_check, "too_near_sun", lambda *_: True)
    # The stand-in library's targets hold no position.
    monkeypatch.setattr(sun_check, "body_direction", lambda *_: (10.0, 20.0))


def test_a_start_near_the_sun_asks_once_for_both_leaves(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing is sent, and no target is left out without a word."""
    tonight = rig.tonight()
    _day(monkeypatch)
    _near(monkeypatch)

    with pytest.raises(ConflictError) as refusal:
        rig.observatory.start(tonight)

    assert str(refusal.value) == schedule_run.NEAR_THE_SUN
    assert refusal.value.details == {"daylight": True, "solar_filter": True, "near_sun": ["M 106", "M 57"]}
    assert rig.ekos.files == {}


def test_with_a_solar_filter_everything_is_sent(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """The check is the filter's place, so nothing is left out."""
    tonight = rig.tonight()
    _day(monkeypatch)
    _near(monkeypatch)

    result = rig.observatory.start(tonight, in_daylight=True, solar_filter_attached=True)

    assert result.outcome == "ran"
    assert [job["name"] for job in rig.ekos.jobs] == ["M 106", "M 57"]
    rig.observatory.skip()
    assert [job["name"] for job in rig.ekos.jobs] == ["M 57"]


def test_the_moon_is_sent_where_it_stands(rig: Rig) -> None:
    """A body of the solar system has no stored position."""
    position = ekos_session._position(rig.observatory._context, "Moon")

    assert 0.0 <= position.ra_deg < 360.0 and -30.0 < position.dec_deg < 30.0


@pytest.mark.parametrize("is_planned", [True, False], ids=["a planned pause", "paused"])
def test_going_on_by_day_asks_only_when_the_mount_will_move(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, is_planned: bool
) -> None:
    """A pause that took place is gone on with only when confirmed."""
    tonight = rig.tonight()
    rig.observatory.start(tonight)
    rig.observatory.pause()
    if not is_planned:
        rig.ekos.capture = 4
    _day(monkeypatch)

    if is_planned:
        rig.observatory.start(tonight)
    else:
        with pytest.raises(ConflictError) as refusal:
            rig.observatory.start(tonight)
        assert refusal.value.details == {"daylight": True}
        rig.observatory.start(tonight, in_daylight=True)

    assert rig.state().state == "running"


def test_the_mount_follows_the_stars_again_before_ekos_takes_over(rig: Rig) -> None:
    """After a look at the Sun or the Moon it would keep their pace."""
    rig.observatory.start(rig.tonight())

    assert rig.paces == [False]


def test_a_target_that_made_way_for_a_timed_one_did_not_fail(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its pictures left still count, with no word on it."""
    # The night's hours are not what is tested, and the test runs at any time.
    monkeypatch.setattr(observation_records, "_refuse_time_outside_the_night", lambda *_: None)
    schedule = rig.tonight()
    rig.planner.observations.update(
        schedule.observations[1], timing="START_AT", timing_at=datetime.now(UTC) + timedelta(seconds=30)
    )
    rig.observatory.start(schedule)
    rig.ekos.stage = 13
    rig.state()
    rig.ekos.jobs[0]["state"], rig.ekos.current = 5, 1
    rig.ekos.stage = 1

    rig.state()
    rig.state()

    shown = _shown(rig, schedule)[0]
    assert shown.status != "incomplete" and shown.reason == ""
    assert shown.light_left_s > 0


@pytest.mark.parametrize("name", ["HOLDING_NAME", "WAITING_NAME"])
def test_a_cut_while_the_darks_wait_never_reads_as_parking(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """A file that cannot be asked for is not a file that is gone."""
    _hold(rig)
    before = rig.state()
    read = rig.ekos.read_file

    def cut(path: str) -> str:
        """Lose the connection when one file is asked for.

        Returns
        -------
        text : `str`
            The file, when it is another one.

        Raises
        ------
        ExternalServiceError
            For the chosen file.
        """
        if path.endswith(getattr(dark_files, name)):
            raise ExternalServiceError("The telescope computer could not be reached.")
        return read(path)

    monkeypatch.setattr(rig.ekos, "read_file", cut)
    during = rig.state()
    monkeypatch.setattr(rig.ekos, "read_file", read)
    after = rig.state()

    assert (during.state, during.step) == ("offline", None)
    assert (after.state, after.message) == (before.state, before.message)


@pytest.mark.parametrize("capability", observing_run.RUN_CAPABILITIES)
def test_a_start_needs_the_mount_and_the_camera(rig: Rig, capability: ObservatoryCapability) -> None:
    """With only one of them, nothing is sent."""
    schedule = rig.tonight()
    rig.allow(capability)

    with pytest.raises(PermissionDeniedError):
        rig.observatory.start(schedule)

    assert not [entry for entry in rig.ekos.log if entry.startswith("Scheduler.")]


def test_a_schedule_of_another_night_is_refused(rig: Rig) -> None:
    """The message names both nights."""
    night = current_night(datetime.now(UTC) + timedelta(days=2))
    observation = rig.planner.observations.create(
        rig.library.targets.get("M 106"),
        [ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=60.0, count=1)],
    )
    schedule = rig.planner.schedules.create(night, [observation])

    with pytest.raises(InvalidArgumentError, match=night):
        rig.observatory.start(schedule)

    assert rig.ekos.files == {}


def test_a_schedule_that_is_only_suggested_is_refused(rig: Rig) -> None:
    """You make it your own first."""
    schedule = rig.tonight()

    def suggest(records: PlanRecords) -> None:
        """Store the schedule as one the library suggested."""
        records.schedules[schedule.id].state = "suggested"

    rig.butler.change_plan(suggest)

    with pytest.raises(InvalidArgumentError, match="only suggested"):
        rig.observatory.start(schedule)

    assert rig.ekos.files == {}


def test_a_schedule_that_is_gone_is_refused(rig: Rig) -> None:
    """The error comes before anything is sent."""
    schedule = rig.tonight()
    rig.planner.schedules.delete(schedule)

    with pytest.raises(NotFoundError):
        rig.observatory.start(schedule)

    assert rig.ekos.files == {}


def test_one_observation_goes_on_tonight_and_the_schedule_starts(rig: Rig) -> None:
    """As Add and Start in the app: it is added after what is there."""
    first = rig.tonight("M 106").observations[0]
    loose = rig.planner.observations.create(
        rig.library.targets.get("M 57"),
        [ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=60.0, count=2)],
    )

    result = rig.observatory.start(loose)

    assert [item.id for item in result.schedule.observations] == [first.id, loose.id]
    assert "Scheduler.start" in rig.ekos.log
    # A second start of it adds nothing.
    rig.observatory.start(rig.planner.observations.get(loose.id))
    assert len(rig.planner.schedules.get(current_night(datetime.now(UTC))).observations) == 2


@pytest.mark.parametrize("refusal", ["weather", "monitor", "no site", "other night"])
def test_a_refused_start_leaves_the_schedule_as_it_was(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, refusal: str
) -> None:
    """Every check comes before anything is stored or sent."""
    observation = rig.planner.observations.create(
        rig.library.targets.get("M 57"),
        [ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=60.0, count=1)],
    )
    if refusal == "weather":
        monkeypatch.setattr(
            hardware_operations,
            "refresh_safety_assessment",
            lambda context: SafetyAssessment(verdict=SafetyVerdict.UNSAFE),
        )
    elif refusal == "monitor":
        rig.allow()
    elif refusal == "no site":
        monkeypatch.setattr(type(rig.observatory._context), "observer_location", lambda self: None)
        monkeypatch.setattr(ekos_session, "require_observer_location", _no_site)
    else:
        rig.planner.schedules.create("2030-01-01", [observation])

    with pytest.raises(AstrometricsError):
        rig.observatory.start(rig.planner.observations.get(observation.id))

    assert rig.planner.schedules.get(current_night(datetime.now(UTC))).observations == []
    assert rig.ekos.files == {}


def _no_site(_config: object) -> None:
    """Refuse for the lack of a site.

    Raises
    ------
    ConfigurationError
        Always.
    """
    raise ConfigurationError("The observatory's location is not set.")


def test_tonights_plan_cannot_be_changed_while_the_telescope_takes_it(rig: Rig) -> None:
    """The telescope was sent the order at the start."""
    schedule = rig.tonight("M 106")
    rig.observatory.start(schedule)
    rig.planner._context.telescope_night = lambda: TelescopeNight(schedule.night, {}, "M 106")
    stored = rig.planner.schedules.get(schedule.night)

    with pytest.raises(ConflictError, match="cannot be changed now"):
        rig.planner.schedules.update(stored, observations=[])


@pytest.mark.parametrize("given", ["schedule", "observation"])
def test_no_start_without_kstars_open(rig: Rig, given: str) -> None:
    """Nothing is sent or stored; you are told what to open."""
    observation = rig.planner.observations.create(
        rig.library.targets.get("M 57"),
        [ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=60.0, count=1)],
    )
    night = current_night(datetime.now(UTC))
    plan: object = observation
    if given == "schedule":
        plan = rig.planner.schedules.create(night, [observation])
    rig.ekos.open = False

    with pytest.raises(ConflictError, match="Open the observing window"):
        rig.observatory.start(plan)

    assert rig.ekos.files == {}
    assert rig.parks == []
    if given == "observation":
        schedule = rig.planner.schedules.get(night)
        assert schedule is None or schedule.observations == []
    assert rig.planner.observations.get(observation.id).status == "planned"


def test_no_filter_leaves_the_wheel_alone() -> None:
    """A request with no filter turns no wheel."""
    assert ekos_session._filter_name(FilterType.NONE) is None
    assert ekos_session._filter_name(FilterType.OIII) == "OIII"


def _set_start(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> object:
    """Send tonight with the second target at a set start.

    Returns
    -------
    schedule : `ObservationSchedule`
        The schedule sent.
    """
    # The night's hours are not what is tested, and a test runs at any time.
    monkeypatch.setattr(observation_records, "_refuse_time_outside_the_night", lambda *_: None)
    schedule = rig.tonight()
    rig.planner.observations.update(
        schedule.observations[1], timing="START_AT", timing_at=datetime.now(UTC) + timedelta(seconds=30)
    )
    rig.observatory.start(schedule)
    return schedule


def _sequences(rig: Rig) -> list[str]:
    """Give the sequence of each job that Ekos holds.

    Returns
    -------
    names : `list` [`str`]
        The file names, in order.
    """
    return [job["sequence"].rsplit("/", 1)[1] for job in rig.ekos.jobs]


def test_a_due_set_start_is_taken_first_and_each_job_once(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """The long one listed before it follows, with copies for a later one."""
    monkeypatch.setattr(observation_records, "_refuse_time_outside_the_night", lambda *_: None)
    monkeypatch.setattr(schedule_run, "measured_setup_s", lambda _logs, *, is_first: 300.0)
    monkeypatch.setattr(rig.library.config, "get_logs_db_path", lambda: "logs.db", raising=False)
    schedule = rig.tonight("M 106", "M 57", ODD)
    now = datetime.now(UTC)
    for index, minutes in ((1, 5), (2, 120)):
        rig.planner.observations.update(
            schedule.observations[index], timing="START_AT", timing_at=now + timedelta(minutes=minutes)
        )

    rig.observatory.start(schedule)

    plan = next(text for path, text in rig.ekos.files.items() if path.endswith(".esl"))
    jobs = re.findall(r"<Job>.*?</Job>", plan, re.DOTALL)
    # The due one, the one it passed, the far one, then the two copies.
    due, passed, far, due_copy, passed_copy = _sequences(rig)
    assert [job["name"] for job in rig.ekos.jobs][:2] == ["M 57", "M 106"]
    assert (due, passed) == (due_copy, passed_copy) and len({due, passed, far}) == 3
    assert [">ASAP</Condition></StartupCondition>" in job for job in jobs] == [True, True, False, True, True]
    # Its first picture is still held until its set time.
    held = next(text for path, text in rig.ekos.files.items() if path.endswith(due))
    assert "<PreJobScript>" in held


def test_a_job_that_a_set_start_can_break_off_has_a_copy_after_it(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With its count of saved pictures, and the ordinary start."""
    _set_start(rig, monkeypatch)

    first, fixed, copy = _sequences(rig)
    assert first == copy != fixed
    schedule = next(text for path, text in rig.ekos.files.items() if path.endswith(".esl"))
    jobs = schedule.split("<Job>")[1:]
    assert "<Condition>ASAP</Condition>" in jobs[2] and "Focus</Step>" not in jobs[2]
    assert rig.ekos.options["RememberJobProgress"] is True


def test_no_set_start_no_copy(rig: Rig) -> None:
    """The schedule and your option stay as they were."""
    rig.observatory.start(rig.tonight())

    assert len(set(_sequences(rig))) == len(rig.ekos.jobs) == 2
    # Kept progress lets the night be changed without pictures taken twice.
    assert rig.ekos.options["RememberJobProgress"] is True


@pytest.mark.parametrize("copy_fails", [False, True])
def test_a_broken_off_target_fails_only_when_its_copy_does_too(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, copy_fails: bool
) -> None:
    """One card, and no word while the copy has still to run."""
    schedule = _set_start(rig, monkeypatch)
    rig.ekos.jobs[0]["state"], rig.ekos.current = 5, 1
    if copy_fails:
        rig.ekos.jobs[2]["state"] = 5

    rig.state()

    shown = _shown(rig, schedule)
    assert len(shown) == 2
    assert (shown[0].status == "incomplete") == copy_fails


def test_skip_takes_a_target_and_its_copy_out(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the target with the set start is sent again."""
    _set_start(rig, monkeypatch)
    rig.ekos.current = 0

    rig.observatory.skip()

    assert len(rig.ekos.jobs) == 1


_LIGHT_STEPS = (
    "copy darks",
    "Ekos.start",
    "write darks.esq",
    "write 000-",
    "write sent.json",
    "set DitherEnabled",
    "set shutter",
    "Scheduler.loadScheduler",
    "Scheduler.start",
)
_DARK_STEPS = ("copy darks", "Ekos.start", "write darks.esq", "PARK", "write waiting")


class _Pressed(list):
    """Ekos's log, which has a button pressed once a step is reached."""

    def __init__(self, step: str, press: Callable[[], object]) -> None:
        super().__init__()
        self.step, self.press, self.was_pressed = step, press, False

    def append(self, entry: str) -> None:
        """Note a step, and press the button after the one waited for."""
        super().append(entry)
        if not self.was_pressed and entry.startswith(self.step):
            self.was_pressed = True
            self.press()


@pytest.mark.parametrize("button", ["stop", "stop and park", "park"])
@pytest.mark.parametrize(
    ("darks_alone", "step"),
    [(False, step) for step in _LIGHT_STEPS] + [(True, step) for step in _DARK_STEPS],
)
def test_a_stop_during_a_start_wins(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, darks_alone: bool, step: str, button: str
) -> None:
    """At whatever step it comes, nothing is left going or waiting."""
    schedule = _with_darks(rig, ("M 106",))
    if darks_alone:
        rig.library.frames_by_target["M 106"].extend(
            make_frame(place, target_id="M 106", exposure_s=60.0, taken=datetime.now(UTC))
            for place in range(5)
        )

    def press() -> None:
        """Press the button, as the app does while the Start is going."""
        if button == "park":
            rig.observatory.mount.park()
        else:
            rig.observatory.stop(park=button == "stop and park")

    def park(_context: object) -> None:
        """Park the mount at once."""
        rig.ekos.park_status = 1
        rig.ekos.log.append("PARK")

    write = rig.ekos.write_files

    def write_and_note(files: dict[str, str]) -> None:
        """Write, and note which files."""
        write(files)
        rig.ekos.log.append("write " + ",".join(path.rsplit("/", 1)[1] for path in files))

    monkeypatch.setattr(hardware_operations, "park", park)
    monkeypatch.setattr(rig.ekos, "write_files", write_and_note)
    monkeypatch.setattr(
        ekos_session.remote_sync,
        "download_frames",
        lambda _context, kind: rig.ekos.log.append("copy darks"),
    )
    rig.ekos.status, rig.ekos.indi_status = 0, 0
    rig.ekos.log = _Pressed(step, press)
    yours = dict(rig.ekos.options)

    result = rig.observatory.start(schedule)

    assert rig.ekos.log.was_pressed, rig.ekos.log
    assert result.outcome == "skipped"
    state = rig.state()
    assert (state.state, state.message) == ("idle", None)
    assert rig.ekos.status == 0
    assert not night_darks.is_waiting(rig.ekos, night_darks.darks_folder(rig.observatory._context))
    assert rig.ekos.options == yours
    assert "Ekos.stop" not in rig.ekos.log


def _parks_at_once(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """Have the mount park when it is told to, and note it."""

    def park(_context: object) -> None:
        """Park the mount at once."""
        rig.ekos.park_status = 1
        rig.ekos.log.append("PARK")

    monkeypatch.setattr(hardware_operations, "park", park)


def test_a_skip_while_a_resume_is_under_way_does_not_end_the_night(rig: Rig) -> None:
    """Only a Stop or a Park does."""
    schedule = _with_darks(rig)
    rig.observatory.start(schedule)
    rig.ekos.current, rig.ekos.capture = 0, 4
    rig.ekos.log = _Pressed("Capture.toggleSequence", rig.observatory.skip)

    result = rig.observatory.start(schedule)

    assert rig.ekos.log.was_pressed, rig.ekos.log
    assert result.outcome == "ran"
    assert rig.parks == []
    assert rig.ekos.status != 0


@pytest.mark.parametrize("button", ["stop", "park"])
@pytest.mark.parametrize("step", ["Scheduler.stop", "Scheduler.loadScheduler", "Scheduler.start"])
def test_a_stop_during_a_skip_wins(rig: Rig, monkeypatch: pytest.MonkeyPatch, step: str, button: str) -> None:
    """The night is not started again behind your back."""
    _parks_at_once(rig, monkeypatch)
    rig.observatory.start(_with_darks(rig))
    rig.ekos.current = 0
    press = rig.observatory.mount.park if button == "park" else rig.observatory.stop
    rig.ekos.log = _Pressed(step, press)

    rig.observatory.skip()

    assert rig.ekos.log.was_pressed, rig.ekos.log
    assert rig.ekos.status == 0
    assert rig.state().state == "idle"
    assert not night_darks.is_waiting(rig.ekos, night_darks.darks_folder(rig.observatory._context))


def test_a_stop_while_a_skip_goes_to_the_darks_wins(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """No darks wait for a night you stopped."""
    _parks_at_once(rig, monkeypatch)
    rig.observatory.start(_with_darks(rig, ("M 106",)))
    rig.ekos.log = _Pressed("PARK", rig.observatory.stop)

    rig.observatory.skip()

    assert rig.ekos.log.was_pressed, rig.ekos.log
    state = rig.state()
    assert (state.state, state.message) == ("idle", None)
    assert not night_darks.is_waiting(rig.ekos, night_darks.darks_folder(rig.observatory._context))


def test_a_step_that_fails_after_a_stop_is_no_error(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """The stop is why it failed."""
    _parks_at_once(rig, monkeypatch)
    rig.ekos.status, rig.ekos.indi_status = 0, 0

    def stop_and_fail(*_args: object, **_kwargs: object) -> None:
        """Press Stop, then fail as the step under way would.

        Raises
        ------
        HardwareError
            Always.
        """
        rig.observatory.stop()
        raise HardwareError("The telescope took the plan but did not start it.")

    monkeypatch.setattr(ekos_session, "_load_and_start", stop_and_fail)

    result = rig.observatory.start(rig.tonight())

    assert result.outcome == "skipped"
    assert rig.state().state == "idle"


def test_a_step_that_fails_by_itself_is_still_an_error(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing was pressed."""

    def fail(*_args: object, **_kwargs: object) -> None:
        """Fail as a step would.

        Raises
        ------
        HardwareError
            Always.
        """
        raise HardwareError("The telescope took the plan but did not start it.")

    monkeypatch.setattr(ekos_session, "_load_and_start", fail)

    with pytest.raises(HardwareError, match="did not start"):
        rig.observatory.start(rig.tonight())


def test_a_stop_that_fails_still_releases_the_darks_mark(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """No closing script may wait for a night that was stopped."""
    _parks_at_once(rig, monkeypatch)
    schedule = _with_darks(rig, ("M 106",))
    rig.ekos.status, rig.ekos.indi_status = 0, 0
    stop_night = ekos_session.stop_night
    calls: list[bool] = []

    def fails_the_second_time(context: object, park: bool = False) -> None:
        """Stop as pressed; fail when the Start stops again.

        Raises
        ------
        HardwareError
            The second time.
        """
        calls.append(park)
        if len(calls) > 1:
            raise HardwareError("The night's plan could not be ended.")
        stop_night(context, park=park)

    monkeypatch.setattr(ekos_session, "stop_night", fails_the_second_time)
    press = partial(fails_the_second_time, rig.observatory._context, park=True)
    rig.ekos.log = _Pressed("Scheduler.start", press)

    with pytest.raises(HardwareError, match="could not be ended"):
        rig.observatory.start(schedule)

    assert calls == [True, True]
    assert not night_darks.is_waiting(rig.ekos, night_darks.darks_folder(rig.observatory._context))
