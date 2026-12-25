"""Purpose: Test that running a package fills its observations.

Description: Runs `observatory.run` on a stored package, with the safety read,
the slew and the capture replaced by stand-ins, and a real butler on a
temporary folder. Checks that only missing exposures are taken, that a failed
capture is not complete, that a pause and a stop leave the rest planned, that a
later run goes on, that a command by hand ends the run, that an edit made
during a run is kept, and that a run which broke off does not look like one
that goes on. The commands themselves are tested on the simulator in
``simulator/test/test_observing_run_live.py``.
"""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from astrometricslib import AppConfiguration
from astrometricslib.exceptions import (
    ConflictError,
    HardwareError,
    InvalidArgumentError,
    NotFoundError,
    PermissionDeniedError,
)
from wayfindinglib import ExposureRequest, Observation, ObservationPackage
from wayfindinglib.analytics.observation_reading import current_night
from wayfindinglib.analytics.test.frame_library_helpers import FakeLibrary, make_frame
from wayfindinglib.api.observatory import Observatory
from wayfindinglib.api.planner import Planner
from wayfindinglib.drivers.butler import DiskButler, PlanRecords
from wayfindinglib.models.policy.delegation import (
    CapabilityDelegation,
    DelegationPolicy,
    DelegationState,
    ObservatoryCapability,
)
from wayfindinglib.models.policy.safety import SafetyAssessment, SafetyVerdict
from wayfindinglib.models.session.capture_result import CaptureResult
from wayfindinglib.models.session.observation_run_result import ObservationRunResult
from wayfindinglib.tasks.control_tasks.observing_run import RUN_CAPABILITIES
from wayfindinglib.tasks.execution_tasks import imaging_queue


class Rig:
    """A planner and an observatory over one storage, with fake equipment."""

    def __init__(self, butler: DiskButler, monkeypatch: pytest.MonkeyPatch) -> None:
        """Replace the safety read, the slew and the capture."""
        self.library = FakeLibrary({"M 106": [], "M 57": []})
        self.butler = butler
        self.planner = Planner(butler=butler, astrometrics=self.library)
        self.library.jobs = SimpleNamespace(get=lambda job_id: None)
        self.observatory = Observatory(
            butler.config, driver=object(), butler=butler, astrometrics=self.library
        )
        self.allow(*RUN_CAPABILITIES)
        self.verdict = SafetyVerdict.SAFE
        self.refusals: dict[str, Exception] = {}
        self.slews: list[str] = []
        self.captures: list[tuple[str, int]] = []
        self.on_capture: Callable[[int], CaptureResult | None] = lambda count: None
        monkeypatch.setattr(
            imaging_queue.hardware_operations,
            "refresh_safety_assessment",
            lambda context: SafetyAssessment(verdict=self.verdict),
        )
        monkeypatch.setattr(imaging_queue.hardware_operations, "observer_location", lambda _context: None)
        monkeypatch.setattr(imaging_queue, "slew_to", self._slew)
        monkeypatch.setattr(imaging_queue, "SETTLE_SECONDS", 0.0)
        monkeypatch.setattr(
            imaging_queue.hardware_operations, "wait_for_slew_end", lambda context, **options: True
        )
        monkeypatch.setattr(imaging_queue, "capture_frames", self._capture)

    def allow(self, *capabilities: ObservatoryCapability) -> None:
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

    def _slew(self, _context: object, target: str) -> None:
        """Record a slew, or refuse it."""
        if target in self.refusals:
            raise self.refusals[target]
        self.slews.append(target)

    def _capture(
        self,
        _context: object,
        exposure_s: float,
        count: int,
        on_frame: Callable[[], None],
        **_options: object,
    ) -> CaptureResult:
        """Record a capture and give what the test decided.

        Returns
        -------
        result : `CaptureResult`
            Every frame, unless the test said otherwise.
        """
        self.captures.append((self.slews[-1], count))
        result = self.on_capture(count) or CaptureResult(frames_captured=count, exposure_s=exposure_s)
        for _ in range(result.frames_captured):
            on_frame()
        return result

    def plan(self, name: str = "M 106", *counts: int) -> Observation:
        """Plan rows of 60 s luminance exposures.

        Returns
        -------
        observation : `Observation`
            The observation.
        """
        rows = [
            ExposureRequest(frame_type="LIGHT", filter=name_, exposure_s=60.0, count=count)
            for name_, count in zip(("Luminance", "Ha"), counts or (5,), strict=False)
        ]
        return self.planner.observations.create(self.library.targets.get(name), rows)

    def tonight(self, *observations: Observation) -> ObservationPackage:
        """Make tonight's package.

        Returns
        -------
        package : `ObservationPackage`
            The package.
        """
        return self.planner.packages.create(current_night(datetime.now(UTC)), observations)

    def result(self, plan: ObservationPackage | Observation) -> ObservationRunResult:
        """Run a plan until nothing is left.

        Returns
        -------
        result : `ObservationRunResult`
            What the run did.
        """
        return self.observatory.run(plan)

    def run(self, package: ObservationPackage) -> ObservationPackage:
        """Run the package until nothing is left.

        Returns
        -------
        package : `ObservationPackage`
            The package after the run.
        """
        return self.result(package).package

    def runs(self, observation: Observation) -> list:
        """Read the stored runs of an observation.

        Returns
        -------
        runs : `list` [`ObservationRun`]
            The runs.
        """
        return self.butler.read_plan().observations[observation.id].runs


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
    return Rig(DiskButler(app_config=config), monkeypatch)


def test_a_run_takes_the_observations_in_order(rig: Rig) -> None:
    """M 106, M 57 and M 106 again; each keeps its own count."""
    visits = [rig.plan("M 106", 3), rig.plan("M 57", 2), rig.plan("M 106", 4)]
    package = rig.run(rig.tonight(*visits))

    assert rig.captures == [("M 106", 3), ("M 57", 2), ("M 106", 4)]
    assert [rig.runs(item)[0].frames_taken for item in visits] == [[3], [2], [4]]
    assert not any(rig.runs(item)[0].is_open for item in visits)
    assert "not in the library yet" in package.observations[0].reason
    # Everything is on its way, so a second start takes nothing.
    rig.run(package)
    assert len(rig.captures) == 3


def test_a_failed_capture_is_not_complete_and_the_next_one_starts(rig: Rig) -> None:
    """The reason stays on the observation, and Start goes on with it."""
    first, second = rig.plan("M 106", 5, 2), rig.plan("M 57", 2)

    def fail_on_two(count: int) -> None:
        """Refuse the second row of the first observation.

        Raises
        ------
        HardwareError
            For it.
        """
        if rig.captures[-1] == ("M 106", 2):
            raise HardwareError("Camera offline.")

    rig.on_capture = fail_on_two
    package = rig.run(rig.tonight(first, second))
    assert [item.status for item in package.observations] == ["incomplete", "planned"]
    assert "Camera offline." in package.observations[0].reason
    assert "5 of 7 exposures" in package.observations[0].reason

    rig.on_capture = lambda count: None
    rig.captures.clear()
    rig.run(package)
    assert rig.captures == [("M 106", 2)]


def test_a_camera_stopped_by_hand_ends_the_run(rig: Rig) -> None:
    """What was taken is kept, and the next target is not slewed to."""
    package = rig.tonight(rig.plan("M 106", 5), rig.plan("M 57", 2))

    def stop_camera(count: int) -> CaptureResult:
        """Stop the camera from another place, after two frames.

        Returns
        -------
        result : `CaptureResult`
            Two frames, stopped.
        """
        with ThreadPoolExecutor(1) as pool:
            assert pool.submit(rig.observatory._context.capture_runs.request_stop).result()
        return CaptureResult(frames_captured=2, exposure_s=60.0, stopped=True)

    rig.on_capture = stop_camera
    result = rig.result(package)
    assert (result.outcome, rig.slews) == ("stopped", ["M 106"])
    assert result.observations[0].status == "incomplete"
    assert result.observations[0].reason.endswith("another command. 2 of 5 exposures were taken.")
    assert result.package.observations[1].status == "planned"
    assert result.notes == [f"M 106: {result.observations[0].reason}"]


def test_a_mount_stopped_by_hand_is_not_moved_again(rig: Rig) -> None:
    """The stop comes during an exposure; nothing slews after it."""
    package = rig.tonight(rig.plan("M 106", 1), rig.plan("M 57", 2))
    rig.on_capture = lambda count: rig.observatory._context.motion_stop.set()
    result = rig.result(package)
    assert (result.outcome, rig.slews) == ("stopped", ["M 106"])
    assert "the mount was stopped" in result.reason


def test_a_pause_finishes_the_observation_being_taken(rig: Rig) -> None:
    """The next one, of the same target, waits for another start."""
    package = rig.tonight(rig.plan("M 106", 3), rig.plan("M 106", 2))
    rig.on_capture = lambda count: rig.observatory.pause()
    result = rig.result(package)
    assert rig.captures == [("M 106", 3)]
    assert (result.outcome, result.reason) == ("stopped", "Paused by you.")
    assert (result.package.observations[1].status, result.package.reason) == ("planned", "Paused by you.")

    rig.on_capture = lambda count: None
    result = rig.result(result.package)
    assert rig.captures[1:] == [("M 106", 2)]
    assert (result.outcome, result.package.reason) == ("ran", "")


def test_a_pause_of_the_last_observation_changes_nothing(rig: Rig) -> None:
    """Everything was taken, so the run was not cut short."""
    rig.on_capture = lambda count: rig.observatory.pause()
    assert rig.result(rig.tonight(rig.plan("M 106", 3))).outcome == "ran"


def test_a_pause_with_no_run_does_nothing_to_the_next_one(rig: Rig) -> None:
    """The pause does not wait for a run to come."""
    rig.observatory.pause()
    assert rig.result(rig.tonight(rig.plan("M 106", 3))).outcome == "ran"


def test_a_stop_before_the_first_frame_leaves_the_observation_planned(rig: Rig) -> None:
    """Nothing was taken, so nothing is incomplete."""
    package = rig.tonight(rig.plan("M 106", 3), rig.plan("M 57", 2))

    def stop_at_once(count: int) -> CaptureResult:
        """Stop the run during the first exposure.

        Returns
        -------
        result : `CaptureResult`
            No frame, stopped.
        """
        rig.observatory._context.observing_run.request_stop("Stopped by you.")
        return CaptureResult(frames_captured=0, exposure_s=60.0, stopped=True)

    rig.on_capture = stop_at_once
    result = rig.result(package)
    assert (result.outcome, result.reason) == ("stopped", "Stopped by you.")
    assert [item.status for item in result.package.observations] == ["planned", "planned"]
    assert len(rig.captures) == 1


@pytest.mark.parametrize("refusal", [InvalidArgumentError("No position."), HardwareError("Mount offline.")])
def test_a_target_that_is_not_reached_is_not_photographed(rig: Rig, refusal: Exception) -> None:
    """It is incomplete with the reason, and the next one starts."""
    rig.refusals["M 106"] = refusal
    result = rig.result(rig.tonight(rig.plan("M 106", 3), rig.plan("M 57", 2)))
    assert rig.captures == [("M 57", 2)]
    assert result.outcome == "ran"
    assert result.observations[0].status == "incomplete"
    assert result.observations[0].reason.startswith(refusal.message)
    assert len(result.notes) == 1


def test_a_run_that_loses_its_command_ends(rig: Rig) -> None:
    """After a change to monitor mode nothing more is sent."""
    rig.on_capture = lambda count: rig.allow()
    result = rig.result(rig.tonight(rig.plan("M 106", 1), rig.plan("M 57", 2)))
    assert (result.outcome, rig.slews) == ("stopped", ["M 106"])
    assert "may no longer command" in result.reason


@pytest.mark.parametrize("capability", RUN_CAPABILITIES)
def test_a_run_needs_the_mount_and_the_camera(rig: Rig, capability: ObservatoryCapability) -> None:
    """With only one of them, nothing starts."""
    package = rig.tonight(rig.plan("M 106", 1))
    rig.allow(capability)
    with pytest.raises(PermissionDeniedError):
        rig.run(package)
    assert rig.slews == []


def test_a_second_run_is_refused(rig: Rig) -> None:
    """The first one goes on."""
    package = rig.tonight(rig.plan("M 106", 1))
    seen: list[str] = []

    def run_again(count: int) -> None:
        """Try to run the package from inside its run."""
        with pytest.raises(ConflictError) as refusal:
            rig.run(package)
        seen.append(refusal.value.message)

    rig.on_capture = run_again
    assert rig.result(package).outcome == "ran"
    assert "already taking observations" in seen[0]


def test_a_package_of_another_night_is_refused(rig: Rig) -> None:
    """The message names both nights."""
    night = current_night(datetime.now(UTC) + timedelta(days=2))
    package = rig.planner.packages.create(night, [rig.plan("M 106", 1)])
    with pytest.raises(InvalidArgumentError, match=night):
        rig.run(package)
    assert rig.slews == []


def test_a_package_that_is_only_suggested_is_refused(rig: Rig) -> None:
    """You make it your own first."""
    package = rig.tonight(rig.plan("M 106", 1))

    def suggest(records: PlanRecords) -> None:
        """Store the package as one the library suggested."""
        records.packages[package.id].state = "suggested"

    rig.butler.change_plan(suggest)
    with pytest.raises(InvalidArgumentError, match="only suggested"):
        rig.run(package)
    assert rig.slews == []


def test_one_observation_is_taken_alone(rig: Rig) -> None:
    """In a package or not, only that one is taken, and it gets tonight."""
    first, second, loose = rig.plan("M 106", 1), rig.plan("M 57", 2), rig.plan("M 57", 1)
    rig.tonight(first, second)
    result = rig.result(rig.planner.observations.get(second.id))
    assert rig.captures == [("M 57", 2)]
    assert [item.id for item in result.observations] == [second.id]
    assert len(result.package.observations) == 2

    result = rig.result(loose)
    assert rig.captures[1:] == [("M 57", 1)]
    assert result.package is None
    assert result.observations[0].night == current_night(datetime.now(UTC))


def test_a_run_with_nothing_missing_is_skipped(rig: Rig) -> None:
    """No observation starts."""
    result = rig.result(rig.tonight())
    assert (result.outcome, result.reason) == ("skipped", "No exposure is missing.")


def test_the_app_shows_the_observation_it_takes(rig: Rig) -> None:
    """While the camera works, the observation is running and locked."""
    observation = rig.plan("M 106", 3)
    seen = []
    rig.on_capture = lambda count: seen.append(rig.planner.observations.get(observation.id))
    rig.run(rig.tonight(observation))
    assert (seen[0].status, seen[0].reason) == ("running", "The app is taking it now.")


def test_an_edit_made_during_the_run_is_kept(rig: Rig) -> None:
    """A target added meanwhile is taken, and the revision is the user's."""
    package = rig.tonight(rig.plan("M 106", 1))

    def add_once(count: int) -> None:
        """Add another target during the first capture."""
        if len(rig.captures) == 1:
            stored = rig.planner.packages.get(package.id)
            rig.planner.packages.update(stored, observations=[*stored.observations, rig.plan("M 57", 2)])

    rig.on_capture = add_once
    after = rig.run(package)
    assert rig.captures == [("M 106", 1), ("M 57", 2)]
    assert after.revision == 1


def test_only_missing_exposures_are_taken(rig: Rig) -> None:
    """Frames that Ekos brought are not taken again."""
    observation = rig.plan("M 106", 5)
    package = rig.tonight(observation)
    now = datetime.now(UTC)
    rig.library.frames_by_target["M 106"] = [make_frame(index, taken=now) for index in range(3)]
    rig.run(package)
    assert rig.captures == [("M 106", 2)]


def test_an_unsafe_sky_holds_the_package_back(rig: Rig) -> None:
    """Nothing moves, and the package says why."""
    rig.verdict = SafetyVerdict.UNSAFE
    result = rig.result(rig.tonight(rig.plan("M 106", 1)))
    assert rig.slews == []
    assert result.outcome == "stopped"
    assert result.reason == "The weather is not safe for observing."
    assert result.package.reason == result.reason
    assert result.package.observations[0].status == "planned"


def test_a_run_that_broke_off_is_closed(rig: Rig) -> None:
    """An error nobody expected leaves no observation running."""
    observation = rig.plan("M 106", 1)

    def crash(count: int) -> None:
        """Fail in a way the runner does not know.

        Raises
        ------
        RuntimeError
            Always.
        """
        raise RuntimeError("bug")

    rig.on_capture = crash
    with pytest.raises(RuntimeError):
        rig.run(rig.tonight(observation))
    after = rig.planner.observations.get(observation.id)
    assert (after.status, after.reason) == ("incomplete", "The run broke off. 0 of 1 exposures were taken.")


def test_a_package_that_is_gone_is_refused(rig: Rig) -> None:
    """The error comes before anything moves."""
    package = rig.tonight()
    rig.planner.packages.delete(package)
    with pytest.raises(NotFoundError):
        rig.run(package)


def test_a_run_keeps_the_pauses_between_its_frames(rig: Rig) -> None:
    """Pauses within a row are kept; dithered ones apart."""
    observation = rig.planner.observations.create(
        rig.library.targets.get("M 106"),
        [ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=60.0, count=4)],
        dither={"enabled": True, "everyNFrames": 2},
    )
    rig.result(observation)

    run = rig.runs(observation)[0]
    assert run.capture_started_at is not None
    # Three pauses; the one after the second frame held a dither.
    assert (len(run.pauses_s), len(run.dither_pauses_s)) == (2, 1)
