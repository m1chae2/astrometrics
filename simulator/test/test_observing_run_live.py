"""Purpose: Live tests of a night's run on the INDI simulators.

Description: The whole path runs for real: ``observatory.start``, ``pause`` and
``stop`` of the public API, the worker process that holds the INDI client, an
``indiserver`` these tests start on a free port, and the INDI telescope and
camera simulators. A second INDI client only listens. It notes where the mount
points when each exposure begins and how each exposure ends, so what was
photographed is judged from outside the code under test.

The weather sensor is a stand-in, because the simulators have none. Nothing
real is touched (see `indi_server_support`).
"""

import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from astropy.coordinates import SkyCoord

from astrometricslib import AppConfiguration
from simulator.test import indi_server_support as support
from simulator.test.telescope_support import private_bus, running_telescope
from simulator.test.test_motion_gate_live import Listener, World, sky_position, wait_until
from wayfindinglib import ExposureRequest, Observation, ObservationSchedule, Wayfinder
from wayfindinglib.data_access.safety_policy_reader import save_safety_rule_set
from wayfindinglib.drivers.indi.pyindi_compatibility import PyIndi
from wayfindinglib.drivers.unsafe_motion import UnsafeMotionError
from wayfindinglib.models.policy.delegation import (
    CapabilityDelegation,
    DelegationPolicy,
    DelegationState,
    ObservatoryCapability,
)
from wayfindinglib.models.policy.safety import SafetyRule, SafetyRuleSet
from wayfindinglib.observation.execution import schedule_run
from wayfindinglib.shared.observation_reading import current_night

pytestmark = support.needs_indi_simulators

CAMERA_DEVICE = "CCD Simulator"


@dataclass
class Exposure:
    """One exposure, as the camera reported it.

    Attributes
    ----------
    declination : `float`
        Where the mount pointed when it began.
    is_whole : `bool`
        Whether it ran to its end.
    """

    declination: float
    is_whole: bool = False


class CameraListener(Listener):
    """Keeps every exposure and every position. It sends nothing."""

    def __init__(self) -> None:
        """Start with no reports."""
        super().__init__()
        self.exposures: list[Exposure] = []
        self.is_exposing = False

    def updateProperty(self, changed: PyIndi.Property) -> None:
        """Keep the start and the end of an exposure.

        Parameters
        ----------
        changed : `PyIndi.Property`
            What the server sent.
        """
        super().updateProperty(changed)
        if changed.getName() != "CCD_EXPOSURE":
            return
        is_busy = changed.getState() == PyIndi.IPS_BUSY
        if is_busy and not self.is_exposing:
            self.exposures.append(Exposure(self.positions[-1][2]))
        elif self.is_exposing and not is_busy:
            self.exposures[-1].is_whole = changed.getState() == PyIndi.IPS_OK
        self.is_exposing = is_busy


@dataclass
class Night(World):
    """The running simulators, with a plan to run.

    Attributes
    ----------
    results : `list`
        What each run that `start` began gave back, or the error it raised.
    """

    results: list[Any] = field(default_factory=list)

    @property
    def exposures(self) -> list[Exposure]:
        """The exposures since the test began."""
        return self.listener.exposures

    def plan(self, name: str, *exposures_s: float) -> Observation:
        """Plan one observation.

        Parameters
        ----------
        name : `str`
            The target.
        *exposures_s : `float`
            The length of each picture. Equal ones share a row.

        Returns
        -------
        observation : `Observation`
            The observation.
        """
        rows = [
            ExposureRequest(frame_type="LIGHT", exposure_s=length, count=exposures_s.count(length))
            for length in dict.fromkeys(exposures_s)
        ]
        target = self.wayfinder.astrometrics.targets.get(name)
        return self.wayfinder.planner.observations.create(target, rows)

    def tonight(self, *observations: Observation) -> ObservationSchedule:
        """Make tonight's package.

        Returns
        -------
        package : `ObservationSchedule`
            The package.
        """
        equipment = self.wayfinder.astrometrics.equipment.query()[0]
        return self.wayfinder.planner.schedules.create(
            current_night(datetime.now(UTC)), observations, configuration=equipment
        )

    def start(self, package: ObservationSchedule) -> threading.Thread:
        """Run the package on a thread, as the app does.

        Returns
        -------
        thread : `threading.Thread`
            The thread. `results` gets the outcome.
        """

        def run() -> None:
            """Keep the result."""
            self.results.append(self.wayfinder.observatory.start(package))

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        return thread

    def frames(self, package: ObservationSchedule) -> list[int]:
        """Count the frames that the app stored for each observation.

        Returns
        -------
        counts : `list` [`int`]
            In the package's order.
        """
        records = self.wayfinder.observatory._context.butler.read_plan()
        return [
            sum(sum(run.frames_taken) for run in records.observations[item.id].runs)
            for item in package.observations
        ]


@pytest.fixture(scope="module")
def simulators(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Night]:
    """Run the simulators, with the app in command of all of them.

    Yields
    ------
    night : `Night`
        The mount tracks at 3 hours east, declination 40. The library has
        targets nearby, one far off, one too low and one with no position.
    """
    root = tmp_path_factory.mktemp("run")
    with (
        pytest.MonkeyPatch.context() as patch,
        private_bus(root) as bus_address,
        running_telescope(root, root, bus_address),
        support.running_simulators(root, support.MOUNT_DRIVER, support.CAMERA_DRIVER) as port,
    ):
        config_path = support.write_settings(root, port)
        # The worker process reads its settings from this variable.
        patch.setenv("ASTROMETRICS_CONFIG_PATH", str(config_path))
        patch.setenv("ASTROMETRICS_CONFIG", str(config_path))
        patch.setattr(AppConfiguration, "_find_config_file", lambda self: config_path)
        config = AppConfiguration()
        # This telescope has no filter wheel, so its pictures name no filter.
        config.update_config({"Observatory.Filters": {"available": ""}})
        wayfinder = Wayfinder(config, simulated=False, separate_process=True)
        listener = CameraListener()
        listener.setServer("127.0.0.1", port)
        context = wayfinder.observatory._context
        entries = [
            CapabilityDelegation(capability=item, state=DelegationState.AUTHORITATIVE)
            for item in ObservatoryCapability
        ]
        context.butler.put(
            DelegationPolicy(id="default", capability_delegations=entries),
            "delegation_policy",
            {"id": "default"},
        )
        rule = SafetyRule(id="wind", measurement="wind", comparison="greater_than", unsafe_threshold=40.0)
        save_safety_rule_set(context.butler, SafetyRuleSet(id="default", rules=[rule]))

        weather = SimpleNamespace(
            get_readings=AsyncMock(side_effect=lambda: {"wind": (5.0, datetime.now(UTC))})
        )
        context.weather_driver = weather
        try:
            wayfinder.observatory.equipment.connect()
            assert listener.connectServer()
            wait_until(
                lambda: (
                    wayfinder.observatory.get_status(parts=["mount"]).mount.connection_status == "Connected"
                ),
                30,
            )
            wait_until(lambda: listener.getDevice(CAMERA_DEVICE) is not None, 10)
            wait_until(lambda: bool(listener.getDevice(CAMERA_DEVICE).getNumber("CCD_EXPOSURE")), 20)
            support.set_property(
                port, f"{support.MOUNT_DEVICE}.GEOGRAPHIC_COORD.LAT;LONG;ELEV=40.0;255.0;1500"
            )
            time.sleep(1.0)
            night = Night(wayfinder, listener, config, config_path, port)
            for name, hour_angle, declination in (
                ("Near", -3.0, 40.0),
                ("Next", -3.0, 44.0),
                ("Far", -1.0, 5.0),
                ("Low", -11.0, -60.0),
            ):
                position = sky_position(hour_angle, declination)
                wayfinder.astrometrics.targets.create(
                    name, sky=SkyCoord(position.ra_deg, position.dec_deg, unit="deg")
                )
            # Pluto moves, and the app cannot work out where it is.
            assert wayfinder.astrometrics.targets.create("Pluto").sky is None
            night.slew(-3.0, support.NEAR_POLE_DEC)
            night.slew(-3.0, 40.0)
            yield night
        finally:
            wayfinder.close()
            listener.disconnectServer()
            time.sleep(0.3)


@pytest.fixture
def night(simulators: Night, monkeypatch: pytest.MonkeyPatch) -> Iterator[Night]:
    """Give the simulators with an empty plan.

    Yields
    ------
    night : `Night`
        No exposure was noted yet.
    """
    # These tests run at any time of day, so nothing waits for darkness and
    # nothing is too late for it.
    monkeypatch.setattr(schedule_run, "_darkness", lambda _site, _night: (None, ""))
    monkeypatch.setattr(simulators.wayfinder.observatory._context, "planned_night", None)
    simulators.wayfinder.observatory._context.butler.change_plan(
        lambda records: (records.observations.clear(), records.schedules.clear())
    )
    simulators.listener.exposures.clear()
    simulators.results.clear()
    yield simulators
    simulators.wayfinder.observatory.stop()


def _pointing(night: Night) -> list[int]:
    """Round where the mount pointed at each exposure.

    Returns
    -------
    declinations : `list` [`int`]
        In whole degrees.
    """
    return [round(exposure.declination) for exposure in night.exposures]


def test_each_observation_gets_its_own_frames(night: Night) -> None:
    """The first target comes again at the end, and two cannot be taken."""
    package = night.tonight(
        night.plan("Near", 1.0, 1.0),
        night.plan("Low", 1.0),
        night.plan("Next", 1.0),
        night.plan("Pluto", 1.0),
        night.plan("Near", 1.0),
    )
    result = night.wayfinder.observatory.start(package)

    assert result.outcome == "ran"
    assert _pointing(night) == [40, 40, 44, 40]
    assert all(exposure.is_whole for exposure in night.exposures)
    assert night.frames(package) == [2, 0, 1, 0, 1]
    low, pluto = result.schedule.observations[1], result.schedule.observations[3]
    assert (low.status, pluto.status) == ("incomplete", "incomplete")
    assert "degrees" in low.reason
    assert "no coordinates" in pluto.reason
    assert (result.job.job_type, result.job.status) == ("observation_run", "completed")
    assert result.schedule.job_id == result.job.id

    # Again: only the two that failed are tried, and nothing is photographed.
    again = night.wayfinder.observatory.start(result.schedule)
    assert [item.target_id for item in again.observations] == ["Low", "Pluto"]
    assert len(night.exposures) == 4


def test_a_pause_finishes_the_observation_and_a_later_run_takes_the_rest(night: Night) -> None:
    """The first target gets both pictures, the second waits."""
    package = night.tonight(night.plan("Near", 1.0, 1.0), night.plan("Next", 1.0))
    thread = night.start(package)
    wait_until(lambda: night.listener.is_exposing, 30)
    night.wayfinder.observatory.pause()
    thread.join(20)

    assert (night.results[0].outcome, night.results[0].reason) == ("stopped", "Paused by you.")
    assert night.frames(package) == [2, 0]
    assert night.switch("TELESCOPE_TRACK_STATE")["TRACK_ON"]

    assert night.wayfinder.observatory.start(package).outcome == "ran"
    assert _pointing(night) == [40, 40, 44]
    assert night.frames(package) == [2, 1]


def test_a_stop_in_an_exposure_ends_it_at_once(night: Night) -> None:
    """Tracking goes on. The next run takes only the missing pictures."""
    package = night.tonight(night.plan("Near", 1.0, 5.0), night.plan("Next", 1.0))
    thread = night.start(package)
    wait_until(lambda: len(night.exposures) == 2, 40)
    begin = time.monotonic()
    night.wayfinder.observatory.stop()
    assert time.monotonic() - begin < 1.0
    wait_until(lambda: not night.listener.is_exposing, 1.0)
    thread.join(5)

    assert not thread.is_alive()
    assert time.monotonic() - begin < 4.0
    assert [exposure.is_whole for exposure in night.exposures] == [True, False]
    assert night.switch("TELESCOPE_TRACK_STATE")["TRACK_ON"]
    result = night.results[0]
    assert (result.outcome, result.reason) == ("stopped", "Stopped by you.")
    assert result.schedule.observations[0].reason == "Stopped by you. 1 of 2 exposures were taken."
    assert result.schedule.observations[1].status == "planned"

    assert night.wayfinder.observatory.start(package).outcome == "ran"
    assert night.frames(package) == [2, 1]
    assert _pointing(night) == [40, 40, 40, 44]


def test_a_stop_in_a_slew_stops_the_mount(night: Night) -> None:
    """It ends far from the target, and nothing is photographed."""
    package = night.tonight(night.plan("Far", 1.0))
    thread = night.start(package)
    wait_until(night.is_busy, 20)
    begin = time.monotonic()
    night.wayfinder.observatory.stop()
    assert time.monotonic() - begin < 1.0
    wait_until(lambda: not night.is_busy(), 2.0)
    thread.join(5)

    assert not thread.is_alive()
    assert night.exposures == []
    assert night.listener.positions[-1][2] > 10.0
    assert night.results[0].reason == "Stopped by you."
    assert night.results[0].schedule.observations[0].status == "planned"
    time.sleep(1.0)
    assert not night.is_busy()


def test_a_park_that_is_not_safe_stops_the_mount(night: Night) -> None:
    """The park position is changed behind the app's back."""
    position = f"{support.MOUNT_DEVICE}.TELESCOPE_PARK_POSITION.PARK_HA;PARK_DEC="
    package = night.tonight(night.plan("Near", 10.0))
    try:
        support.set_property(night.port, position + "-7;0")
        time.sleep(1.0)
        thread = night.start(package)
        wait_until(lambda: night.listener.is_exposing, 40)
        with pytest.raises(UnsafeMotionError) as refusal:
            night.wayfinder.observatory.stop(park=True)
        thread.join(5)
    finally:
        support.set_property(night.port, position + "-6;0")

    assert refusal.value.details["reason"] == "park_below_horizon"
    assert not thread.is_alive()
    assert not night.exposures[0].is_whole
    wait_until(lambda: night.switch("TELESCOPE_TRACK_STATE")["TRACK_OFF"], 3.0)
    assert not night.switch("TELESCOPE_PARK")["PARK"]


def test_park_telescope_works_in_a_slew(night: Night) -> None:
    """The mount arrives at its park position and stays there."""
    package = night.tonight(night.plan("Far", 1.0), night.plan("Near", 1.0))
    thread = night.start(package)
    wait_until(night.is_busy, 20)
    night.wayfinder.observatory.stop(park=True)
    thread.join(5)
    assert not thread.is_alive()
    wait_until(lambda: night.switch("TELESCOPE_PARK")["PARK"] and not night.is_busy(), 90)

    assert night.exposures == []
    assert [item.status for item in night.results[0].schedule.observations] == ["planned", "planned"]
    time.sleep(1.0)
    assert night.switch("TELESCOPE_PARK")["PARK"]
