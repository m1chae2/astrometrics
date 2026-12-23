"""Purpose: Test that running a package fills its observations.

Description: Runs `ObservationExecution` on a stored package, with the safety
read, the slew and the capture replaced by stand-ins, and a real butler on a
temporary folder. Checks that only missing exposures are taken, that a failed
capture is not complete, that a stop leaves the rest planned, that a later run
goes on, that an edit made during a run is kept, and that a run which broke off
does not look like one that goes on.
"""

import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from astrometricslib import AppConfiguration
from astrometricslib.exceptions import ConfigurationError, HardwareError, NotFoundError
from wayfindinglib import ExposureRequest, Observation, ObservationPackage
from wayfindinglib.analytics.observation_reading import current_night
from wayfindinglib.analytics.test.frame_library_helpers import FakeLibrary, make_frame
from wayfindinglib.api.execution import ObservationExecution
from wayfindinglib.api.planner import Planner
from wayfindinglib.drivers.butler import DiskButler
from wayfindinglib.models.policy.delegation import (
    CapabilityDelegation,
    DelegationPolicy,
    DelegationState,
    ObservatoryCapability,
)
from wayfindinglib.models.session.capture_result import CaptureResult
from wayfindinglib.tasks.execution_tasks import imaging_queue


class Rig:
    """A planner and an execution over one storage, with fake equipment."""

    def __init__(self, butler: DiskButler, monkeypatch: pytest.MonkeyPatch) -> None:
        """Replace the safety read, the slew and the capture."""
        self.library = FakeLibrary({"M 106": [], "M 57": []})
        self.butler = butler
        self.planner = Planner(butler=butler, astrometrics=self.library)
        policy = DelegationPolicy(
            id="default",
            capability_delegations=[
                CapabilityDelegation(
                    capability=ObservatoryCapability.MOUNT_CONTROL, state=DelegationState.AUTHORITATIVE
                )
            ],
        )
        context = SimpleNamespace(delegation_policy=lambda: policy)
        self.execution = ObservationExecution(
            butler.config, butler, astrometrics=self.library, observatory=SimpleNamespace(_context=context)
        )
        self.is_safe = True
        self.slews: list[str] = []
        self.captures: list[tuple[str, int]] = []
        self.on_capture: Callable[[int], CaptureResult | None] = lambda count: None
        monkeypatch.setattr(
            imaging_queue.hardware_operations,
            "refresh_safety_assessment",
            lambda context: SimpleNamespace(permits_observing=lambda: self.is_safe),
        )
        monkeypatch.setattr(imaging_queue, "slew_to", lambda context, target: self.slews.append(target))
        monkeypatch.setattr(imaging_queue, "capture_frames", self._capture)

    def _capture(self, _context: object, exposure_s: float, count: int, **_options: object) -> CaptureResult:
        """Record a capture and give what the test decided.

        Returns
        -------
        result : `CaptureResult`
            Every frame, unless the test said otherwise.
        """
        self.captures.append((self.slews[-1], count))
        return self.on_capture(count) or CaptureResult(frames_captured=count, exposure_s=exposure_s)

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

    def run(self, package: ObservationPackage) -> ObservationPackage:
        """Run the package until nothing is left.

        Returns
        -------
        package : `ObservationPackage`
            The package after the run.
        """
        return self.execution.run(package, stop=threading.Event())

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


def test_a_capture_that_was_stopped_is_incomplete(rig: Rig) -> None:
    """A stop of the camera gives fewer frames and no error."""
    observation = rig.plan("M 106", 5)
    rig.on_capture = lambda count: CaptureResult(frames_captured=2, exposure_s=60.0, stopped=True)
    package = rig.run(rig.tonight(observation))
    assert package.observations[0].status == "incomplete"
    assert package.observations[0].reason == "The camera was stopped. 2 of 5 exposures were taken."


def test_after_a_stop_the_rest_stays_planned(rig: Rig) -> None:
    """The one being taken is finished; the next waits for another start."""
    package = rig.tonight(rig.plan("M 106", 3), rig.plan("M 57", 2))
    stop = threading.Event()

    def abort(count: int) -> None:
        """Stop the run from its first capture."""
        rig.execution.abort(package, "Stopped by you.")

    rig.on_capture = abort
    after = rig.execution.run(package, stop=stop)
    assert stop.is_set()
    assert rig.captures == [("M 106", 3)]
    assert (after.observations[1].status, after.reason) == ("planned", "Stopped by you.")

    rig.on_capture = lambda count: None
    after = rig.run(after)
    assert rig.captures[-1] == ("M 57", 2)
    assert after.reason == ""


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
    rig.is_safe = False
    package = rig.run(rig.tonight(rig.plan("M 106", 1)))
    assert rig.slews == []
    assert "does not permit observing" in package.reason
    assert package.observations[0].status == "planned"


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


def test_one_cycle_takes_one_observation(rig: Rig) -> None:
    """Without a stop event, a run does a single step."""
    package = rig.tonight(rig.plan("M 106", 1), rig.plan("M 57", 1))
    rig.execution.run(package)
    assert rig.captures == [("M 106", 1)]


def test_a_package_that_is_gone_or_has_no_control_is_refused(rig: Rig) -> None:
    """Both errors come before anything moves."""
    package = rig.tonight()
    rig.planner.packages.delete(package)
    with pytest.raises(NotFoundError):
        rig.run(package)
    with pytest.raises(ConfigurationError):
        ObservationExecution(rig.butler.config, rig.butler, astrometrics=rig.library).run(package)
