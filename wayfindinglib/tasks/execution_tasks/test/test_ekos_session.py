"""Purpose: Test handing a night to Ekos, watching it and ending it.

Description: `FakeEkos` stands in for the D-Bus transport. It reads the plan
files the app writes and answers as KStars 3.8.6 answered on the simulator:
the status numbers, ``pause`` that waits for the picture, and
``toggleSequence`` that resumes. The planner, the storage and the policy are
real. The mount is never commanded: the park path is replaced and recorded.
"""

import json
import re
import subprocess
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from astropy.io import fits

from astrometricslib import AppConfiguration, FilterType
from astrometricslib.arguments import observing_night_id
from astrometricslib.exceptions import (
    ConflictError,
    ExternalServiceError,
    HardwareError,
    InvalidArgumentError,
    PermissionDeniedError,
)
from wayfindinglib import DitherConfig, ExposureRequest, Observation
from wayfindinglib.analytics.observation_reading import current_night
from wayfindinglib.analytics.remaining_time import TelescopeNight, with_telescope
from wayfindinglib.analytics.test.frame_library_helpers import FakeLibrary, make_frame
from wayfindinglib.api.observatory import Observatory
from wayfindinglib.api.planner import Planner
from wayfindinglib.drivers.butler import DiskButler
from wayfindinglib.drivers.ekos import dark_files
from wayfindinglib.drivers.ekos.dbus_client import Call, LocalTransport, Reply, SshTransport
from wayfindinglib.drivers.stellarmate_interface import StellarMateInterface
from wayfindinglib.models.policy.delegation import (
    CapabilityDelegation,
    DelegationPolicy,
    DelegationState,
    ObservatoryCapability,
)
from wayfindinglib.models.policy.safety import SafetyAssessment, SafetyVerdict
from wayfindinglib.tasks.control_tasks import (
    ekos_dither,
    ekos_focus,
    hardware_operations,
    night_darks,
    night_reading,
    observing_run,
    performance_records,
    remote_sync,
    remote_transfer_tasks,
)
from wayfindinglib.tasks.execution_tasks import ekos_session, package_run

ODD = "NGC <1>/2 & 'ü'"

SIMULATOR_WHEEL = ["L", "SPEC", "Blue", "H_Alpha", "SII", "OIII", "LPR", "Luminance"]
"""The slot names of the simulator's filter wheel."""

REAL_WHEEL = ["Luminance", "Spectroscopy"]
"""The slot names that the logs of the real telescope show."""


class FakeEkos:
    """A scheduler and a capture tool that behave as the evidence shows."""

    def __init__(self) -> None:
        """Start open, with no night."""
        self.files: dict[str, str] = {}
        self.moved: list[tuple[str, str]] = []
        self.captures: list[str] = []
        self.queue_status = "Idle"
        self.settings = ""
        self.options: dict[str, object] = {"DitherEnabled": False, "DitherPixels": 2.0, "DitherSettle": 0}
        self.refuses_options = False
        self.indi_status = 2
        self.park_status = 2
        self.open = True
        self.offline = False
        self.stops_work = True
        self.loads_work = True
        self.status = 0
        self.capture = 0
        self.stage = 13
        self.mount = 3
        self.jobs: list[dict] = []
        self.current: int | None = None
        self.missing: dict[str, str] = {}
        self.completed = 0
        self.filter_name = "L"
        self.scheduler_log: list[str] = []
        self.focus = 0
        self.focus_runs: list[int] = []
        """The focus statuses to give, one a look, after a start."""
        self.focus_log = ""
        self.on_focus: Callable[[], None] = lambda: None
        self.busy_pauses = 0
        self.refuses_resume = False
        self.picture_ends = False
        """Set to have a planned pause take effect after one look."""
        self.on_pause: Callable[[], None] = lambda: None
        self.log: list[str] = []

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
        return {"name": name, "sequence": f"file://{sequence}", "state": 0, "stage": 0}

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
                "Ekos.indiStatus": self.indi_status,
                "Guide.exposure": 2.0,
                "Mount.parkStatus": self.park_status,
                "Mount.status": self.mount,
            }[name]
            if name == "Capture.status" and value == 3 and self.picture_ends:
                self.capture = 4
            return Reply(ok=True, values=[{"type": "v", "data": value}])
        tool = call.path.rsplit("/", 1)[1]
        if tool == "KStars" and call.method == "getOption":
            value = self.options[call.arguments[0]]
            return Reply(ok=True, values=[{"type": "v", "data": value}])
        if tool == "KStars" and call.method == "setOption":
            assert call.no_reply, "KStars sends no answer to a change"
            name, kind, text = call.arguments
            self.log.append(f"set {name}={text}")
            if not self.refuses_options:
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

    def _command(self, tool: str, call: Call) -> list:
        """Do one command.

        Returns
        -------
        values : `list`
            What the method returns.
        """
        key = f"{tool}.{call.method}"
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
        elif key == "Ekos.start":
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
                "ImageProgress": 2,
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
        self.allow(*observing_run.RUN_CAPABILITIES)
        self.wheel: list[str] | None = list(SIMULATOR_WHEEL)
        monkeypatch.setattr(hardware_operations, "filter_names", self._names)
        self.parks: list[bool] = []
        self.low: set[str] = set()
        self.dusk: datetime | None = None
        monkeypatch.setattr(package_run, "_darkness", lambda _site: (self.dusk, ""))
        monkeypatch.setattr(ekos_session, "_WAIT_SECONDS", 0.0)
        monkeypatch.setattr(ekos_session, "_PAUSE_RETRY_SECONDS", 0.2)
        for name in ("_POLL_SECONDS", "_PAUSE_REQUEST_SECONDS", "_FOCUS_START_SECONDS"):
            monkeypatch.setattr(ekos_focus, name, 0.0 if name == "_POLL_SECONDS" else 0.05)
        monkeypatch.setattr(observing_run, "stop_run", self._stop_run)
        self.image_refocus_degc: float | None = None
        monkeypatch.setattr(
            performance_records,
            "get_limits",
            lambda _context: SimpleNamespace(refocus_interval_c=self.image_refocus_degc),
        )
        monkeypatch.setattr(
            ekos_session,
            "measure_focus_temperature_coefficient",
            lambda *_: SimpleNamespace(coefficient_steps_per_c=None),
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
        monkeypatch.setattr(
            type(context), "observer_location", lambda self: {"latitude": 45.0, "longitude": -111.0}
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
        """Make tonight's package of one row for each target.

        Returns
        -------
        package : `ObservationPackage`
            The package.
        """
        observations: list[Observation] = [
            self.planner.observations.create(
                self.library.targets.get(name),
                [ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=60.0, count=5)],
            )
            for name in names or ("M 106", "M 57")
        ]
        return self.planner.packages.create(current_night(datetime.now(UTC)), observations)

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
    config.update_config({"Wayfinding Library": {"path": str(tmp_path / "wayfinding_library")}})
    return Rig(DiskButler(app_config=config), monkeypatch)


def test_run_sends_the_plan_and_returns_at_once(rig: Rig) -> None:
    """The result says the telescope has the night, and the state follows."""
    result = rig.observatory.run(rig.tonight())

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
    rig.observatory.run(rig.tonight(ODD, "M 57"))

    rig.observatory = rig.restart()

    assert rig.state().target_id == ODD
    assert rig.state().state == "running"


def test_kstars_closed_and_computer_offline_are_states(rig: Rig) -> None:
    """Reading never raises."""
    rig.ekos.open = False
    assert rig.state().state == "idle"
    rig.ekos.offline = True
    state = rig.state()
    assert state.state == "offline"
    assert not re.search(r"Ekos|KStars|D-Bus|\bPi\b", state.message)


@pytest.mark.parametrize("seen_before", [True, False], ids=["night seen", "after a restart"])
def test_no_command_goes_past_a_night_that_cannot_be_reached(rig: Rig, seen_before: bool) -> None:
    """Nothing is sent; a stop still parks and says that it cannot tell."""
    package = rig.tonight()
    rig.observatory.run(package)
    if not seen_before:
        rig.observatory = rig.restart()
    rig.ekos.offline = True
    rig.ekos.log.clear()

    for command in (lambda: rig.observatory.run(package), rig.observatory.pause, rig.observatory.skip):
        with pytest.raises(ExternalServiceError, match="Nothing was sent"):
            command()
    assert rig.parks == []
    with pytest.raises(ExternalServiceError, match="may move again"):
        rig.observatory.stop(park=True)

    assert rig.parks == [True]
    assert rig.state().state == "offline"


def test_a_plan_started_twice_is_sent_once(rig: Rig) -> None:
    """The second start does nothing; another plan is refused."""
    package = rig.tonight()
    rig.observatory.run(package)
    sent = rig.ekos.log.count("Scheduler.start")

    rig.observatory.run(package)

    assert rig.ekos.log.count("Scheduler.start") == sent
    with pytest.raises(ConflictError, match="already running"):
        rig.observatory.run(package.observations[1])


def test_pause_waits_for_the_picture_and_start_resumes(rig: Rig) -> None:
    """A pause never cuts; a start during it is refused; then it resumes."""
    package = rig.tonight()
    rig.observatory.run(package)

    rig.observatory.pause()
    assert rig.state().state == "pausing"
    with pytest.raises(ConflictError, match="finishing"):
        rig.observatory.run(package)
    rig.ekos.capture = 4
    assert rig.state().state == "paused"
    rig.observatory.run(package)

    assert rig.state().state == "running"
    assert "Capture.abort" not in rig.ekos.log


def test_pause_while_moving_is_refused(rig: Rig) -> None:
    """Ekos cannot pause between pictures."""
    rig.observatory.run(rig.tonight())
    rig.ekos.capture, rig.ekos.stage = 0, 1

    with pytest.raises(ConflictError, match="only be paused"):
        rig.observatory.pause()


def test_pause_between_pictures_tries_again(rig: Rig) -> None:
    """The next picture takes the pause."""
    rig.observatory.run(rig.tonight())
    rig.ekos.busy_pauses = 3

    rig.observatory.pause()

    assert rig.ekos.log.count("Capture.pause") == 4
    assert rig.state().state == "pausing"


def test_a_stop_ends_the_wait_of_a_pause(rig: Rig) -> None:
    """The stop goes through while the pause waits, and no error follows."""
    rig.observatory.run(rig.tonight())
    rig.ekos.busy_pauses = 1000
    rig.ekos.on_pause = lambda: rig.observatory.stop()

    rig.observatory.pause()

    assert rig.ekos.log.count("Capture.pause") == 1
    assert rig.state().state == "idle"


def test_skip_starts_again_without_the_current_target(rig: Rig) -> None:
    """The night is stopped, then started with the targets left."""
    rig.observatory.run(rig.tonight())

    rig.observatory.skip()

    assert [job["name"] for job in rig.ekos.jobs] == ["M 57"]
    assert rig.state().target_name == "M 57"
    assert rig.parks == []


def test_skip_of_the_last_target_ends_and_parks(rig: Rig) -> None:
    """With nothing next, the night ends as it would at dawn."""
    rig.observatory.run(rig.tonight("M 57"))

    rig.observatory.skip()

    assert rig.parks == [True]
    assert rig.state().state == "idle"


def test_a_skip_that_cannot_go_on_parks(rig: Rig) -> None:
    """The mount is not left tracking with no night."""
    rig.observatory.run(rig.tonight())
    rig.ekos.loads_work = False

    with pytest.raises(HardwareError, match="parked"):
        rig.observatory.skip()

    assert rig.parks == [True]


def test_stop_ends_the_night_before_the_park(rig: Rig) -> None:
    """Ekos is ended first, and a slew under way is stopped."""
    rig.observatory.run(rig.tonight())
    rig.ekos.mount = 2
    rig.ekos.log.clear()

    rig.observatory.stop(park=True)

    assert rig.ekos.log.index("Scheduler.stop") < rig.ekos.log.index("app.stop(park=True)")
    assert "Mount.abort" in rig.ekos.log
    assert rig.state().state == "idle"


def test_park_goes_on_when_the_night_does_not_end(rig: Rig) -> None:
    """The park is sent and the failure is told."""
    rig.observatory.run(rig.tonight())
    rig.ekos.stops_work = False

    with pytest.raises(HardwareError, match="may move again"):
        rig.observatory.stop(park=True)

    assert rig.parks == [True]


def test_a_finished_night_is_done_and_names_what_failed(rig: Rig) -> None:
    """Every job ended, one of them aborted."""
    rig.observatory.run(rig.tonight())
    rig.ekos.status, rig.ekos.current = 0, None
    rig.ekos.jobs[0]["state"], rig.ekos.jobs[1]["state"] = 5, 7

    state = rig.state()

    assert state.state == "done"
    assert state.message == "The night is finished."


def test_a_plan_with_nothing_missing_sends_nothing(rig: Rig) -> None:
    """An empty package is skipped."""
    package = rig.planner.packages.create(current_night(datetime.now(UTC)), [])

    result = rig.observatory.run(package)

    assert result.outcome == "skipped"
    assert rig.ekos.files == {}


def test_targets_below_the_limit_are_left_out(rig: Rig) -> None:
    """One is named in the notes; a plan of only such targets is refused."""
    rig.low = {"M 106"}
    package = rig.tonight()

    result = rig.observatory.run(package)

    assert [job["name"] for job in rig.ekos.jobs] == ["M 57"]
    assert any("altitude limits" in note for note in result.notes)
    rig.observatory.stop()
    with pytest.raises(InvalidArgumentError):
        rig.observatory.run(package.observations[0])


def test_monitor_mode_sends_nothing(rig: Rig) -> None:
    """Every command is refused; reading still works."""
    rig.observatory.run(rig.tonight())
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
        """Start in a state."""
        self.app_state = app_state
        self.stops = stops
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


def test_a_busy_guider_is_stopped_before_the_plan_starts(rig: Rig) -> None:
    """A calibration that another program started is ended first."""
    guider = _with_guider(rig, FakeGuider("Calibrating"))

    rig.observatory.run(rig.tonight())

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
        rig.observatory.run(rig.tonight())

    assert "Scheduler.start" not in rig.ekos.log
    assert bool(guider.asked) == may_command


def test_a_calibration_with_no_progress_is_reported(rig: Rig) -> None:
    """After a minute with no calibration step, you are told to look."""
    rig.observatory.run(rig.tonight())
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
    rig.observatory.run(rig.tonight())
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
def test_a_window_never_opened_is_idle_and_start_says_what_to_do(rig: Rig, error: str) -> None:
    """Not offline: the computer answered."""
    rig.ekos.missing = {"Scheduler": error, "Capture": error}

    assert rig.state().state == "idle"
    with pytest.raises(ConflictError, match="Open the observing window"):
        rig.observatory.run(rig.tonight())
    assert rig.ekos.files == {}


def test_a_capture_tool_not_yet_made_does_not_block(rig: Rig) -> None:
    """The scheduler starts Ekos itself."""
    rig.ekos.missing = {"Capture": "Call failed: No such object path '/KStars/Ekos/Capture'"}

    assert rig.state().state == "idle"
    rig.observatory.run(rig.tonight())

    assert rig.ekos.status == 2


def test_the_plan_never_switches_the_equipment_profile(rig: Rig) -> None:
    """The schedule names no profile of its own."""
    rig.observatory.run(rig.tonight())

    schedule = next(text for path, text in rig.ekos.files.items() if path.endswith("plan.esl"))
    assert "<Profile>Default</Profile>" in schedule


def _shown(rig: Rig, package: object) -> list:
    """Read the package as the planner shows it.

    Returns
    -------
    observations : `list` [`Observation`]
        In the package's order.
    """
    session = rig.observatory._context.night_session
    rig.planner._context.telescope_night = lambda: session.reading
    return rig.planner.packages.get(package.id).observations


def test_the_plan_counts_what_the_telescope_has_taken(rig: Rig) -> None:
    """Before any download, the queue and its time left follow the night."""
    package = rig.tonight()
    rig.observatory.run(package)
    rig.ekos.jobs[0]["completedCount"] = 5
    rig.ekos.jobs[1]["completedCount"] = 2
    rig.ekos.current = 1
    rig.state()

    done, going = _shown(rig, package)

    assert (done.status, done.remaining.time_s) == ("complete", 0)
    assert going.status == "running"
    assert going.remaining.exposures[0].frames_taken == 2
    rig.observatory.stop()
    assert _shown(rig, package)[1].remaining.exposures[0].frames_taken == 2
    rig.observatory = rig.restart()
    assert _shown(rig, package)[1].remaining.exposures[0].frames_taken == 2


def test_a_downloaded_picture_is_not_counted_twice(rig: Rig) -> None:
    """Three were there before the plan was sent; two were taken since."""
    package = rig.tonight("M 106")
    observation = rig.butler.read_plan().observations[package.observations[0].id]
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
    package = rig.tonight()
    rig.observatory.run(package)
    rig.ekos.stage = stage
    rig.state()
    rig.ekos.jobs[0]["state"], rig.ekos.current = 5, 1
    rig.ekos.stage = 1

    assert rig.state().message is None
    left_out = _shown(rig, package)[0]
    assert (left_out.status, left_out.reason) == ("incomplete", f"Left out tonight: it could not be {why}.")


def test_a_skipped_and_a_passed_over_target_are_marked(rig: Rig) -> None:
    """Each says so on its own observation."""
    rig.low = {"M 57"}
    package = rig.tonight("M 106", "M 57", ODD)

    rig.observatory.run(package)
    assert _shown(rig, package)[1].reason == "Left out tonight: it stays outside the altitude limits."
    rig.observatory.skip()
    rig.state()

    skipped, low, going = _shown(rig, package)
    assert skipped.reason == "Skipped by you after 0 of 5 pictures."
    assert low.status == "incomplete"
    assert going.status == "running"


def test_a_read_during_a_stop_leaves_nothing_out(rig: Rig) -> None:
    """Ekos marks every job given up when it is stopped."""
    package = rig.tonight()
    rig.observatory.run(package)
    rig.observatory._context.night_session.ending = True
    rig.ekos.jobs[0]["state"] = 5
    rig.state()
    rig.observatory._context.night_session.ending = False

    assert not _shown(rig, package)[0].reason.startswith("Left out")


def test_an_earlier_target_that_waits_is_named_next(rig: Rig) -> None:
    """Ekos takes a later one while an earlier one is too low."""
    rig.observatory.run(rig.tonight())
    rig.ekos.current = 1

    assert rig.state().next_target_name == "M 106"


PARKED_LOG = [
    "2026-12-24T20:25:28 Shutdown complete.",
    "2026-12-24T20:25:28 Ekos stopped.",
    "2026-12-24T20:25:15 Telescope Simulator.TELESCOPE_PARK.PARK set command acknowledged",
    "2026-12-24T20:25:12 Job 'M 57' is complete.",
]


def test_a_finished_night_stays_done_and_says_it_parked(rig: Rig) -> None:
    """Also after a restart, and after KStars is closed."""
    rig.observatory.run(rig.tonight())
    rig.ekos.status, rig.ekos.current = 0, None
    for job in rig.ekos.jobs:
        job["state"] = 7
    rig.ekos.scheduler_log = PARKED_LOG
    said = "The night is finished and the telescope is parked."

    assert (rig.state().state, rig.state().message) == ("done", said)
    rig.ekos.open = False
    assert (rig.state().state, rig.state().message) == ("done", said)
    rig.ekos.open = True
    rig.observatory = rig.restart()
    assert (rig.state().state, rig.state().message) == ("done", said)


def test_the_end_of_the_night_reads_as_parking(rig: Rig) -> None:
    """Every job ended and the scheduler still works."""
    rig.observatory.run(rig.tonight())
    rig.ekos.current = None
    for job in rig.ekos.jobs:
        job["state"] = 7

    assert rig.state().step == "parking"


def test_a_resume_does_not_read_the_plan(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """You wait for this answer."""
    package = rig.tonight()
    rig.observatory.run(package)
    rig.ekos.capture = 4
    monkeypatch.setattr(package_run, "PackageRun", None)

    result = rig.observatory.run(package)

    assert (result.outcome, result.package) == ("ran", None)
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
    package = rig.tonight("M 106", "M 57")
    rig.observatory.run(package)
    rig.ekos.completed = 1
    rig.ekos.jobs[0]["completedCount"] = 1
    rig.state()
    rig.observatory.skip()
    rig.ekos.jobs[0]["state"] = 5
    rig.observatory.stop()
    rig.observatory = rig.restart()

    rig.observatory.run(package)

    assert [job["name"] for job in rig.ekos.jobs] == ["M 57"]
    skipped = _shown(rig, package)[0]
    assert skipped.status == "incomplete"
    assert skipped.reason.startswith("Skipped by you after ")
    assert skipped.remaining.time_s == 0


def test_a_run_with_only_skipped_targets_says_so(rig: Rig) -> None:
    """Nothing is sent."""
    package = rig.tonight("M 57")
    rig.observatory.run(package)
    rig.observatory.skip()
    rig.ekos.files.clear()

    result = rig.observatory.run(package)

    assert (result.outcome, result.reason) == ("skipped", package_run.SKIPPED_ALL)
    assert rig.ekos.files == {}


def test_adding_it_anew_takes_it_again(rig: Rig) -> None:
    """A new observation of the target is not skipped."""
    package = rig.tonight("M 57")
    rig.observatory.run(package)
    rig.observatory.skip()
    again = rig.planner.observations.create(
        rig.library.targets.get("M 57"),
        [ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=60.0, count=3)],
    )
    current = rig.planner.packages.get(package.id)
    package = rig.planner.packages.update(current, observations=[*current.observations, again])

    rig.observatory.run(package)

    assert [job["name"] for job in rig.ekos.jobs] == ["M 57"]
    sequences = [text for path, text in rig.ekos.files.items() if path.endswith(".esq")]
    assert "<Count>3</Count>" in sequences[-1]
    old, new = _shown(rig, package)
    assert old.reason.startswith("Skipped by you")
    assert not new.reason.startswith(("Skipped", "Left out"))


def _planned(rig: Rig, name: str, chosen: str) -> object:
    """Make tonight's package of one row through one filter.

    Returns
    -------
    package : `ObservationPackage`
        The package.
    """
    observation = rig.planner.observations.create(
        rig.library.targets.get(name),
        [ExposureRequest(frame_type="LIGHT", filter=chosen, exposure_s=60.0, count=2)],
    )
    return rig.planner.packages.create(current_night(datetime.now(UTC)), [observation])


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
    rig.butler.config.update_config({"Observatory.Filters": {"available": "L, SPEC"}})
    rig.wheel = wheel

    rig.observatory.run(_planned(rig, "M 57", chosen))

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
        rig.observatory.run(_planned(rig, "M 57", "OIII"))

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
    rig.observatory.run(_planned(rig, "M 57", "Star Analyzer 200"))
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
def test_the_apps_own_run_matches_the_wheels_names_too(wheel: list[str]) -> None:
    """Its filter change finds the slot, or refuses."""
    wanted = FilterType.SPEC.value

    assert hardware_operations._equivalent_filter_name(wanted, wheel) == wheel[1]


def test_a_reading_without_the_target_keeps_the_skip_and_its_count(rig: Rig) -> None:
    """Ekos drops its jobs during the reload and at the end."""
    package = rig.tonight("M 106", "M 57")
    rig.observatory.run(package)
    rig.ekos.completed = 2
    rig.observatory.skip()

    for jobs in (rig.ekos.jobs, []):
        rig.ekos.jobs = jobs
        rig.ekos.status, rig.ekos.current = 0, None
        rig.state()
        skipped = _shown(rig, package)[0]
        assert skipped.reason == "Skipped by you after 2 of 5 pictures."
        assert skipped.remaining.exposures[0].frames_taken == 2
    rig.observatory = rig.restart()
    assert _shown(rig, package)[0].reason == "Skipped by you after 2 of 5 pictures."


def test_complete_and_its_count_come_from_one_reading(rig: Rig) -> None:
    """Also before the last picture is downloaded."""
    package = rig.tonight("M 106")
    rig.observatory.run(package)
    rig.ekos.jobs[0]["completedCount"] = 5
    rig.state()

    done = _shown(rig, package)[0]

    assert done.status == "complete"
    assert [(row.frames_taken, row.frames_planned) for row in done.remaining.exposures] == [(5, 5)]


@pytest.mark.parametrize(("slot", "short"), [("Luminance", "L"), ("L", "L"), ("Spectroscopy", "SPEC")])
def test_the_status_names_a_filter_one_way(rig: Rig, slot: str, short: str) -> None:
    """Whatever the wheel calls it."""
    rig.observatory.run(rig.tonight())
    rig.ekos.filter_name = slot

    assert rig.state().exposure.filter == short


PICTURES = "/home/stellarmate/Pictures"
DARKS = f"{PICTURES}/.astrometrics-plans/darks"


def _with_darks(rig: Rig, names: tuple[str, ...] = ("M 106", "M 57")) -> object:
    """Make tonight's package with darks on each observation.

    Returns
    -------
    package : `ObservationPackage`
        The package.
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
    return rig.planner.packages.create(current_night(datetime.now(UTC)), observations)


def _hold(rig: Rig) -> str:
    """Run a night with darks to its end, where the closing script waits.

    Returns
    -------
    send_id : `str`
        The send.
    """
    rig.package = _with_darks(rig)
    rig.observatory.run(rig.package)
    send_id = rig.ekos.files[f"{DARKS}/waiting"]
    rig.ekos.files[f"{DARKS}/holding"] = send_id
    rig.ekos.current, rig.ekos.capture = None, 19
    for job in rig.ekos.jobs:
        job["state"] = 7
    rig.ekos.log.clear()
    return send_id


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
    rig.observatory.run(rig.tonight())

    schedule = next(text for path, text in rig.ekos.files.items() if path.endswith("plan.esl"))
    assert "<ShutdownProcedure></ShutdownProcedure>" in schedule
    assert not any("/darks/" in path for path in rig.ekos.files)


def test_the_darks_wait_for_you_and_resume_takes_them(rig: Rig) -> None:
    """Also after a restart; nothing moves the mount."""
    _hold(rig)
    rig.observatory = rig.restart()

    state = rig.state()
    assert (state.state, state.step, state.target_name, state.target_id) == (
        "paused",
        "waiting",
        "Darks",
        None,
    )
    assert state.message == "Cover the telescope, then press Resume."
    rig.observatory.pause()
    assert "Capture.pause" not in rig.ekos.log

    rig.observatory.run(rig.package)

    asked = "Capture.getSequenceQueueStatus"
    assert [entry for entry in rig.ekos.log if entry.startswith("Capture.") and entry != asked] == [
        "Capture.clearSequenceQueue",
        "Capture.loadSequenceQueue",
        "Capture.start",
    ]
    assert not [entry for entry in rig.ekos.log if entry.split(".")[0] in ("Scheduler", "Mount", "Guide")]
    state = rig.state()
    assert (state.state, state.step, state.target_name) == ("running", "imaging", "Darks")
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
    rig.observatory.run(rig.package)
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

    assert rig.state().target_name != "Darks"
    assert f"{DARKS}/go-on" in rig.ekos.files


def test_the_waiting_script_holds_and_lets_go(tmp_path: Path) -> None:
    """Run in a real shell: it ends when the darks are saved, or released."""
    folder = tmp_path / "plans" / "darks"
    pictures = tmp_path / "night's pictures"
    files = dark_files.write_darks(
        [dark_files.DarkRow(60.0, 1)],
        folder=str(folder),
        send_id="20261225T000000_abc",
        pictures_path=str(pictures),
        frame_size_px=(10, 10),
    )
    LocalTransport("unused").write_files(files)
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
    """Make tonight's package of darks alone.

    Returns
    -------
    package : `ObservationPackage`
        The package.
    """
    observation = rig.planner.observations.create(
        rig.library.targets.get("M 57"), [ExposureRequest(frame_type="DARK", exposure_s=60.0, count=4)]
    )
    return rig.planner.packages.create(current_night(datetime.now(UTC)), [observation])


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
    package = _darks_only(rig)

    rig.observatory.run(package)

    assert parked == [True]
    assert "Ekos.start" in rig.ekos.log
    assert not [entry for entry in rig.ekos.log if entry.startswith("Scheduler.")]
    state = rig.state()
    assert (state.state, state.target_name) == ("paused", "Darks")
    assert state.message == "Cover the telescope, then press Resume."

    rig.observatory.run(package)
    assert rig.state().state == "running"
    rig.ekos.queue_status = "Complete"

    assert (rig.state().state, rig.state().message) == ("done", None)
    assert "Ekos.stop" in rig.ekos.log


def test_next_target_on_the_last_target_goes_on_to_the_darks(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The schedule ends, the mount parks and the darks wait."""
    monkeypatch.setattr(hardware_operations, "park", lambda context: setattr(rig.ekos, "park_status", 1))
    rig.observatory.run(_with_darks(rig, ("M 106",)))

    rig.observatory.skip()

    state = rig.state()
    assert (state.state, state.target_name) == ("paused", "Darks")
    assert rig.parks == []
    assert "Ekos.stop" not in rig.ekos.log

    rig.observatory.stop()
    assert "Ekos.stop" in rig.ekos.log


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
    package = _with_darks(rig)

    rig.observatory.run(package)

    names = [task["template_id"] for task in json.loads(rig.ekos.files[f"{DARKS}/after-night.json"])["tasks"]]
    assert names.count("mount_park") == 1
    assert names[0] == "mount_park"
    assert names[-2:] == ["dome_park", "script_execute"]
    rig.observatory.stop()
    rig.ekos.jobs, rig.ekos.status = [], 0
    rig.ekos.files = {path: text for path, text in rig.ekos.files.items() if not path.endswith(".esl")}
    rows = [ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=60.0, count=1)]
    without = rig.planner.observations.create(rig.library.targets.get(ODD), rows)

    rig.observatory.run(without)

    schedule = next(text for path, text in rig.ekos.files.items() if path.endswith("plan.esl"))
    assert f"<PreShutdownQueue>{own}</PreShutdownQueue>" in schedule
    assert "<ShutdownProcedure enabled='true'>" in schedule


def test_the_wait_goes_on_into_the_next_day(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """The afternoon after, it is the same session and Resume still works."""
    _hold(rig)
    tomorrow = observing_night_id(time.time() + 86400.0)
    monkeypatch.setattr(night_reading, "_tonight", lambda: tomorrow)
    monkeypatch.setattr(package_run, "current_night", lambda now: tomorrow)
    rig.observatory = rig.restart()

    assert (rig.state().state, rig.state().target_name) == ("paused", "Darks")
    rig.observatory.run(rig.package)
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

    level, margin = night_darks.expected_level(context, dark_files.DarkRow(60.0, 1, gain=0, offset=10))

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

    rig.observatory.run(rig.planner.packages.create(current_night(datetime.now(UTC)), [observation]))

    schedule = next(text for path, text in rig.ekos.files.items() if path.endswith(".esl"))
    assert f'<Condition value="{day}T{starts_at}Z">At</Condition>' in schedule
    assert "Twilight" not in schedule


def test_every_focus_shows_as_focusing_and_a_good_one_clears_the_failure(rig: Rig) -> None:
    """Ekos's focus status is read by its method, for any focus run."""
    rig.observatory.run(rig.tonight())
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
    rig.observatory.run(rig.tonight())
    rig.ekos.focus = 5
    rig.ekos.log.clear()

    if how == "skip":
        rig.observatory.skip()
    else:
        rig.observatory.stop(park=how == "park")

    assert "Focus.abort" in rig.ekos.log


def test_counts_of_two_jobs_of_one_target_add_up(rig: Rig) -> None:
    """M 106, M 57, M 106: two jobs of M 106, each with its own pictures."""
    package = rig.tonight("M 106", "M 57", "M 106")
    rig.observatory.run(package)

    names = [job["name"] for job in rig.ekos.jobs]
    assert names == ["M 106", "M 57", "M 106"]

    rig.ekos.jobs[0]["completedCount"] = 5
    rig.ekos.jobs[2]["completedCount"] = 2
    rig.ekos.current = 2
    rig.state()

    assert [one.remaining.exposures[0].frames_taken if one.remaining else 5 for one in _shown(rig, package)][
        2
    ] == 2


def test_rows_of_one_target_that_follow_each_other_stay_one_job(rig: Rig) -> None:
    """No second slew, and the row that may start now does not wait."""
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
    package = rig.planner.packages.create(current_night(datetime.now(UTC)), observations)

    rig.observatory.run(package)

    schedule = next(text for path, text in rig.ekos.files.items() if path.endswith("plan.esl"))
    assert schedule.count("<Job>") == 1
    assert "<Condition>ASAP</Condition>" in schedule
    sequence = next(text for path, text in rig.ekos.files.items() if path.endswith(".esq"))
    assert "<OneElement name='OFFSET'>10</OneElement>" in sequence


def test_the_last_night_is_taken_out_before_the_new_one_loads(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its failed jobs must not read as this night's."""
    rig.observatory.run(rig.tonight())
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

    rig.observatory.run(rig.planner.observations.create(rig.library.targets.get("M 106"), rows))

    assert left == [0]


def test_darks_that_never_waited_are_said_to_be_missing(rig: Rig) -> None:
    """The waiting script failed and Ekos disconnected: say so."""
    _hold(rig)
    del rig.ekos.files[f"{DARKS}/holding"]
    rig.ekos.status, rig.ekos.indi_status = 0, 0

    state = rig.state()

    assert (state.state, state.message) == ("idle", "The darks were not taken.")
    rig.observatory.run(rig.package)
    assert "Scheduler.loadScheduler" in rig.ekos.log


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

    rig.observatory.run(_darks_only(rig))

    assert seen == [("running", "Darks")]
    assert rig.ekos.files[f"{DARKS}/waiting"].startswith("skipped:")
    assert rig.state().state != "paused"


def test_a_wait_for_darks_alone_is_found_after_a_restart(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """A new app reads the marker files and the capture tool, then resumes."""
    monkeypatch.setattr(hardware_operations, "park", lambda context: setattr(rig.ekos, "park_status", 1))
    package = _darks_only(rig)
    rig.observatory.run(package)
    rig.ekos.log.clear()

    rig.observatory = rig.restart()

    state = rig.state()
    assert (state.state, state.target_name, state.message) == (
        "paused",
        "Darks",
        "Cover the telescope, then press Resume.",
    )
    assert "Capture.getSequenceQueueStatus" in rig.ekos.log
    rig.observatory.run(package)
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

    level, margin = night_darks.expected_level(context, dark_files.DarkRow(60.0, 1, gain=0, offset=offset))

    assert level == pytest.approx(396.0, abs=1.0)
    assert 4.0 < margin < 8.0


def _dithering(rig: Rig, **sizes: float) -> object:
    """Make tonight's package with one row each, some with dithering.

    Parameters
    ----------
    rig : `Rig`
        The planner.
    **sizes : `float`
        By target name with ``_`` for a space, the dither size; 0 for none.

    Returns
    -------
    package : `ObservationPackage`
        The package.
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
    return rig.planner.packages.create(current_night(datetime.now(UTC)), observations)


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


def test_a_plan_without_dithering_leaves_the_options_alone(rig: Rig, sizes: None) -> None:
    """Every row says -1."""
    rig.observatory.run(_dithering(rig, M_106=0, M_57=0))

    assert _rows_dither(rig) == ["-1", "-1"]
    assert not [entry for entry in rig.ekos.log if entry.startswith("set ")]


def test_the_largest_size_serves_the_night_and_stop_gives_yours_back(rig: Rig, sizes: None) -> None:
    """Frequency stays per row."""
    rig.observatory.run(_dithering(rig, M_106=3.0, M_57=5.0))

    assert _rows_dither(rig) == ["2", "2"]
    assert rig.ekos.options == {"DitherEnabled": True, "DitherPixels": 1.5, "DitherSettle": 6}
    rig.observatory.stop()
    assert rig.ekos.options == {"DitherEnabled": False, "DitherPixels": 2.0, "DitherSettle": 0}


def test_a_restart_and_a_second_send_do_not_save_our_values(rig: Rig, sizes: None) -> None:
    """A lost app and a night that ended meanwhile: yours come back."""
    package = _dithering(rig, M_106=3.0)
    rig.observatory.run(package)
    rig.observatory = rig.restart()
    rig.ekos.status, rig.ekos.current, rig.ekos.jobs = 0, None, []
    rig.observatory._context.night_session.dither_sending = True
    rig.observatory.run(package)
    rig.ekos.status, rig.ekos.current, rig.ekos.jobs = 0, None, []
    rig.observatory = rig.restart()

    rig.state()

    assert rig.ekos.options == {"DitherEnabled": False, "DitherPixels": 2.0, "DitherSettle": 0}


def test_a_value_you_changed_meanwhile_stays(rig: Rig, sizes: None) -> None:
    """Only what still holds our value is put back."""
    rig.observatory.run(_dithering(rig, M_106=3.0))
    rig.ekos.options["DitherPixels"] = 4.0

    rig.observatory.stop()

    assert rig.ekos.options == {"DitherEnabled": False, "DitherPixels": 4.0, "DitherSettle": 0}


def test_the_night_starts_when_ekos_takes_no_dither_setting(rig: Rig, sizes: None) -> None:
    """It is not dithered then."""
    rig.ekos.refuses_options = True

    rig.observatory.run(_dithering(rig, M_106=3.0))

    assert "Scheduler.start" in rig.ekos.log


def test_a_dither_shows_as_dithering_and_keeps_the_count(rig: Rig) -> None:
    """Then as taking pictures again; the phase stays running."""
    rig.observatory.run(rig.tonight())
    rig.ekos.stage, rig.ekos.capture = 13, 9

    state = rig.state()
    assert (state.state, state.step, state.exposure.frames_taken) == ("running", "dithering", 2)

    rig.ekos.capture = 2
    assert rig.state().step == "imaging"


def test_a_pause_waits_out_a_long_dither(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """Ekos takes no pause during a dither; the pause is asked again."""
    monkeypatch.setattr(ekos_session, "_WAIT_SECONDS", 0.05)
    rig.observatory.run(rig.tonight())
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
    """Make an observation and put it in tonight's package.

    Returns
    -------
    observation : `Observation`
        The new observation.
    """
    observation = rig.planner.observations.create(rig.library.targets.get(name), rows)
    night = current_night(datetime.now(UTC))
    existing = rig.planner.packages.query(night=night)
    packages = list(existing)
    if packages:
        current = packages[0]
        rig.planner.packages.update(current, observations=[*current.observations, observation])
    else:
        rig.planner.packages.create(night, [observation])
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
    rig.observatory.run(rig.planner.packages.query(night=current_night(datetime.now(UTC)))[0])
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
    rig.observatory.run(rig.planner.packages.query(night=current_night(datetime.now(UTC)))[0])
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
    rig.observatory.run(rig.planner.packages.query(night=current_night(datetime.now(UTC)))[0])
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
    package = rig.planner.packages.query(night=current_night(datetime.now(UTC)))[0]
    return next(item for item in _shown(rig, package) if item.id == observation.id)


def test_new_darks_alone_are_not_complete_while_a_night_is_known(rig: Rig) -> None:
    """Nothing was taken for them."""
    _observe(rig, _lights(2), "M 57")
    rig.observatory.run(rig.planner.packages.query(night=current_night(datetime.now(UTC)))[0])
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
    rig.observatory.run(rig.tonight("M 57"))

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

    result = rig.observatory.run(rig.tonight("M 57"))

    assert seen == ["running"]
    assert result.outcome == "skipped"
    assert "Scheduler.loadScheduler" not in rig.ekos.log


def test_the_settle_time_keeps_a_longer_one_of_yours(rig: Rig, sizes: None) -> None:
    """And puts it back as it was."""
    rig.ekos.options["DitherSettle"] = 30

    rig.observatory.run(_dithering(rig, M_106=3.0))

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
        The observation, in tonight's package.
    """
    rows = [
        ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=20.0, count=6),
        ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=30.0, count=4),
    ]
    return _observe(rig, rows)


def _start(rig: Rig) -> None:
    """Press Start on tonight's package."""
    rig.observatory.run(rig.planner.packages.query(night=current_night(datetime.now(UTC)))[0])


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
