"""Purpose: Unit tests for the slow warm-up of the camera.

Description: A stand-in camera driver holds what a camera would say and lists
what it is sent. The tests change what the camera says, move the clock by hand
and ask `CameraWarmUp` to look once, so no test waits for a ramp.
"""

import threading
import time
from collections.abc import Generator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from astrometricslib.exceptions import (
    ConflictError,
    ExternalServiceError,
    PermissionDeniedError,
    StorageError,
)
from wayfindinglib.data_access import camera_warm_up_record
from wayfindinglib.drivers.interfaces.camera_driver import CameraCooling
from wayfindinglib.models.policy.delegation import (
    CapabilityDelegation,
    DelegationPolicy,
    DelegationState,
    ObservatoryCapability,
)
from wayfindinglib.observation.execution import ekos_warm_up
from wayfindinglib.observatory.control import hardware_operations
from wayfindinglib.observatory.control.camera_warm_up import CameraWarmUp
from wayfindinglib.observatory.control.capture_runs import CaptureRuns

CAMERA = "ZWO CCD ASI533MM Pro"


class FakeCamera:
    """A cooled camera that keeps what it is told."""

    def __init__(self, **says: Any) -> None:
        """Start cold, with the cooler on and no ramp set.

        Parameters
        ----------
        **says
            Fields of `CameraCooling` that differ from that.
        """
        start = CameraCooling(
            device=CAMERA,
            is_connected=True,
            temperature_c=-10.0,
            state="Ok",
            is_cooler_on=True,
            cooler_power_percent=40.0,
            ramp_slope_c_per_min=0.0,
            surroundings_c=20.0,
        )
        self.cooling: CameraCooling | None = replace(start, **says)
        self.sent: list[tuple[str, Any]] = []

    def says(self, **changes: Any) -> None:
        """Change what the camera says."""
        assert self.cooling is not None
        self.cooling = replace(self.cooling, **changes)

    async def read_cooling(self, device: str | None = None) -> CameraCooling | None:
        """Give what the camera says now.

        Returns
        -------
        cooling : `CameraCooling` or `None`
            `None` when there is no camera.
        """
        return self.cooling

    async def set_temperature(self, device: str, temperature_c: float) -> bool:
        """Take a set temperature and work toward it.

        Returns
        -------
        success : `bool`
            Always `True`.
        """
        self.sent.append(("temperature", temperature_c))
        self.says(state="Busy")
        return True

    async def set_ramp_slope(self, device: str, slope_c_per_min: float) -> bool:
        """Take a ramp slope.

        Returns
        -------
        success : `bool`
            Always `True`.
        """
        self.sent.append(("slope", slope_c_per_min))
        if self.cooling is not None and self.cooling.ramp_slope_c_per_min is not None:
            self.says(ramp_slope_c_per_min=slope_c_per_min)
        return True

    async def set_cooler(self, device: str, on: bool) -> bool:
        """Switch the cooler.

        Returns
        -------
        success : `bool`
            Always `True`.
        """
        self.sent.append(("cooler", on))
        self.says(is_cooler_on=on)
        return True


class Clock:
    """A clock that the test moves."""

    def __init__(self) -> None:
        """Start at zero."""
        self.now = 0.0

    def __call__(self) -> float:
        """Give the time.

        Returns
        -------
        now : `float`
            In seconds.
        """
        return self.now


class Rig:
    """A warm-up with its camera, its clock and the context around it."""

    def __init__(self, camera: FakeCamera, folder: Path, *, may_command: bool = True) -> None:
        """Build a context that holds only what a warm-up uses."""
        self.folder = folder
        self.camera = camera
        self.clock = Clock()
        self.warm_up = CameraWarmUp()
        self.warm_up.clock = self.clock
        # The test looks by itself, so the warm-up's own thread stays asleep.
        self.warm_up.poll_seconds = 3600.0
        state = DelegationState.AUTHORITATIVE if may_command else DelegationState.DELEGATED
        policy = DelegationPolicy(
            id="test",
            capability_delegations=[
                CapabilityDelegation(capability=ObservatoryCapability.CAPTURE_ORCHESTRATION, state=state)
            ],
        )
        self.context: Any = SimpleNamespace(
            camera_driver=camera,
            camera_warm_up=self.warm_up,
            capture_runs=CaptureRuns(),
            night_session=SimpleNamespace(active=False, transport=None),
            is_simulated=True,
            delegation_policy=lambda: policy,
            config=SimpleNamespace(get_data_path=lambda: folder),
        )
        self.imaging: str | None = None

    def begin(self) -> None:
        """Start a warm-up and forget nothing."""
        self.warm_up.begin(self.context, lambda: self.imaging)

    def restart_app(self) -> None:
        """Close the app and open it again, with the same camera and disk."""
        self.warm_up.close()
        self.warm_up = CameraWarmUp()
        self.warm_up.clock = self.clock
        self.warm_up.poll_seconds = 3600.0
        self.context.camera_warm_up = self.warm_up
        self.context.capture_runs = CaptureRuns()

    def connect(self) -> None:
        """Do what the app does from time to time once it is open."""
        self.warm_up.finish_left_over(self.context, lambda: self.imaging)

    def noted(self) -> camera_warm_up_record.CameraWarmUpRecord | None:
        """Read what is noted on disk.

        Returns
        -------
        record : `CameraWarmUpRecord` or `None`
            `None` when nothing is left to put back.
        """
        return camera_warm_up_record.read_record(self.folder)

    def look(self, seconds: float = 20.0) -> bool:
        """Let time pass, then look at the camera once.

        Returns
        -------
        has_more : `bool`
            As `CameraWarmUp.look`.
        """
        self.clock.now += seconds
        return self.warm_up.look(self.context, lambda: self.imaging)

    def sent_since(self, mark: int) -> list[tuple[str, Any]]:
        """Give what the camera was sent after a mark.

        Returns
        -------
        sent : `list`
            The commands.
        """
        return self.camera.sent[mark:]


@pytest.fixture
def rigs(tmp_path: Path) -> Generator[Any]:
    """Build rigs, and stop their warm-ups afterwards.

    Yields
    ------
    build : `~collections.abc.Callable`
        Makes a rig whose camera says what it is given.
    """
    made: list[Rig] = []

    def build(**says: Any) -> Rig:
        """Build one rig.

        Returns
        -------
        rig : `Rig`
            With a camera that says `says`.
        """
        may_command = says.pop("may_command", True)
        folder = tmp_path / f"rig{len(made)}"
        folder.mkdir()
        rig = Rig(FakeCamera(**says), folder, may_command=may_command)
        made.append(rig)
        return rig

    yield build
    for rig in made:
        rig.warm_up.close()


def test_the_ramp_is_set_and_the_camera_is_warmed_to_fifteen(rigs: Any) -> None:
    """The driver does the ramp: its slope is set and one target is sent."""
    rig = rigs()
    rig.begin()
    assert rig.camera.sent == [("slope", 3.0), ("temperature", 15.0)]
    assert rig.warm_up.is_warming()

    rig.camera.says(temperature_c=2.0)
    assert rig.look()
    assert len(rig.camera.sent) == 2


def test_the_cooler_goes_off_at_the_target_and_the_slope_of_zero_is_back(rigs: Any) -> None:
    """At the target the ramp stops, then the cooler goes off."""
    rig = rigs()
    rig.begin()
    rig.camera.says(temperature_c=14.6)
    rig.look()
    assert rig.sent_since(2) == [("slope", 0.0), ("cooler", False)]
    assert not rig.look()
    assert rig.sent_since(4) == []
    assert rig.camera.cooling.ramp_slope_c_per_min == pytest.approx(0.0)


def test_a_slope_of_your_own_is_put_back_once_the_camera_is_no_longer_busy(rigs: Any) -> None:
    """The slope that was set before comes back, but not during the ramp."""
    rig = rigs(ramp_slope_c_per_min=5.0)
    rig.begin()
    rig.camera.says(temperature_c=15.0)
    rig.look()
    assert rig.sent_since(2) == [("slope", 0.0), ("cooler", False)]
    assert rig.look()
    assert rig.sent_since(4) == []

    rig.camera.says(state="Ok")
    assert not rig.look()
    assert rig.sent_since(4) == [("slope", 5.0)]


def test_the_target_is_not_above_what_is_around_the_telescope(rigs: Any) -> None:
    """A cold night caps the target at the focuser's temperature."""
    rig = rigs(surroundings_c=4.8)
    rig.begin()
    assert rig.camera.sent == [("slope", 3.0), ("temperature", 4.0)]


def test_with_no_sensor_around_the_target_is_fifteen(rigs: Any) -> None:
    """Without a focuser temperature nothing caps the target."""
    rig = rigs(surroundings_c=None)
    rig.begin()
    assert rig.camera.sent[-1] == ("temperature", 15.0)


@pytest.mark.parametrize(("temperature_c", "surroundings_c"), [(16.0, 20.0), (15.0, None), (-5.0, -5.0)])
def test_a_camera_that_is_warm_enough_just_gets_its_cooler_off(
    rigs: Any, temperature_c: float, surroundings_c: float | None
) -> None:
    """No ramp is set up for a camera at or above the target."""
    rig = rigs(temperature_c=temperature_c, surroundings_c=surroundings_c)
    rig.begin()
    assert rig.camera.sent == [("cooler", False)]
    assert not rig.warm_up.is_warming()


def test_nothing_is_sent_with_the_cooler_off(rigs: Any) -> None:
    """There is nothing to warm."""
    rig = rigs(is_cooler_on=False)
    rig.begin()
    assert rig.camera.sent == []
    assert not rig.warm_up.is_warming()


def test_a_second_start_changes_nothing(rigs: Any) -> None:
    """A warm-up that goes on is left to go on."""
    rig = rigs()
    rig.begin()
    rig.begin()
    assert rig.camera.sent == [("slope", 3.0), ("temperature", 15.0)]


def test_a_cooler_as_warm_as_around_it_counts_as_warm(rigs: Any) -> None:
    """A camera that stops short with an idle cooler gets no warmer."""
    rig = rigs(surroundings_c=None)
    rig.begin()
    rig.camera.says(temperature_c=3.0, state="Ok", cooler_power_percent=0.0)
    rig.look()
    assert rig.sent_since(2) == [("slope", 0.0), ("cooler", False)]


def test_a_cold_camera_that_no_longer_rises_counts_as_warm(rigs: Any) -> None:
    """The same, while the driver still says it is busy."""
    rig = rigs(surroundings_c=None)
    rig.begin()
    rig.camera.says(temperature_c=3.0, cooler_power_percent=0.0)
    rig.look()
    rig.look(299.0)
    assert rig.sent_since(2) == []
    rig.look(2.0)
    assert rig.sent_since(2) == [("slope", 0.0), ("cooler", False)]


def test_the_cooler_stays_on_when_pictures_are_taken_by_the_end(rigs: Any) -> None:
    """A last question before the cooler goes off can keep it on."""
    rig = rigs()
    rig.begin()
    rig.imaging = "A session is running."
    rig.camera.says(temperature_c=15.0)
    rig.look()
    assert rig.sent_since(2) == [("slope", 0.0)]


def test_switching_the_cooler_off_in_another_program_stops_the_ramp(rigs: Any) -> None:
    """The ramp would switch the cooler on again, so it is stopped."""
    rig = rigs()
    rig.begin()
    rig.camera.says(temperature_c=-4.0, is_cooler_on=False)
    rig.look()
    assert rig.sent_since(2) == [("slope", 0.0)]
    assert not rig.warm_up.is_warming()
    assert not rig.look()


def test_a_set_temperature_from_the_app_gets_the_slope_back_first(rigs: Any) -> None:
    """The user's temperature goes out with the user's ramp."""
    rig = rigs(ramp_slope_c_per_min=5.0)
    rig.begin()
    rig.warm_up.before_device_write(rig.context, CAMERA, "CCD_TEMPERATURE", "-10", "CCD_TEMPERATURE_VALUE")
    assert rig.sent_since(2) == [("slope", 5.0)]
    assert not rig.warm_up.is_warming()
    assert not rig.look()
    assert rig.sent_since(3) == []


@pytest.mark.parametrize("element", ["COOLER_OFF", "COOLER_ON"])
def test_the_cooler_switch_of_the_app_stops_the_warming(rigs: Any, element: str) -> None:
    """Either switch ends the warm-up, and the slope goes back."""
    rig = rigs()
    rig.begin()
    rig.warm_up.before_device_write(rig.context, CAMERA, "CCD_COOLER", "On", element)
    assert rig.sent_since(2) == [("slope", 0.0)]
    assert not rig.warm_up.is_warming()


@pytest.mark.parametrize(("element", "value"), [("DISCONNECT", "On"), ("CONNECT", "Off")])
def test_a_disconnect_from_the_app_gets_the_slope_back_first(rigs: Any, element: str, value: str) -> None:
    """The slope goes back while the camera still takes it."""
    rig = rigs()
    rig.begin()
    rig.warm_up.before_device_write(rig.context, CAMERA, "CONNECTION", value, element)
    assert rig.sent_since(2) == [("slope", 0.0)]
    assert not rig.warm_up.is_warming()


@pytest.mark.parametrize(
    ("device", "property_name", "element"),
    [
        (CAMERA, "CONNECTION", "CONNECT"),
        (CAMERA, "CCD_BINNING", "HOR_BIN"),
        ("Guide Camera", "CCD_COOLER", "COOLER_OFF"),
    ],
)
def test_other_settings_leave_the_warm_up_alone(
    rigs: Any, device: str, property_name: str, element: str
) -> None:
    """Only the camera's cooling and its disconnect end a warm-up."""
    rig = rigs()
    rig.begin()
    rig.warm_up.before_device_write(rig.context, device, property_name, "On", element)
    assert rig.sent_since(2) == []
    assert rig.warm_up.is_warming()


def test_the_app_sends_a_device_setting_after_the_warm_up_made_way(rigs: Any) -> None:
    """The one path of the app's device settings tells the warm-up first."""
    rig = rigs(ramp_slope_c_per_min=5.0)
    rig.begin()
    order: list[Any] = rig.camera.sent

    def send(device: str, name: str, value: Any, element: str | None) -> bool:
        """Note the user's setting.

        Returns
        -------
        success : `bool`
            Always `True`.
        """
        order.append((name, value))
        return True

    rig.context.indi_diagnostics = SimpleNamespace(set_property=send)
    hardware_operations.set_device_property(
        rig.context, CAMERA, "CCD_TEMPERATURE", "-10", "CCD_TEMPERATURE_VALUE"
    )
    assert order[2:] == [("slope", 5.0), ("CCD_TEMPERATURE", "-10")]


def test_a_colder_temperature_set_elsewhere_ends_the_warm_up(rigs: Any) -> None:
    """The slope waits, so that the other program's cooling is not frozen."""
    rig = rigs()
    rig.begin()
    rig.camera.says(temperature_c=-4.0)
    rig.look()
    rig.camera.says(temperature_c=-5.5)
    rig.look()
    assert not rig.warm_up.is_warming()
    assert rig.look()
    assert rig.sent_since(2) == []

    rig.camera.says(temperature_c=-10.0, state="Ok")
    assert not rig.look()
    assert rig.sent_since(2) == [("slope", 0.0)]


def test_a_warmer_temperature_set_elsewhere_ends_the_warm_up(rigs: Any) -> None:
    """A temperature past the target is not this warm-up's."""
    rig = rigs()
    rig.begin()
    rig.camera.says(temperature_c=16.5)
    rig.look()
    assert not rig.warm_up.is_warming()
    assert ("cooler", False) not in rig.camera.sent


def test_a_temperature_held_short_of_the_target_ends_the_warm_up(rigs: Any) -> None:
    """A cooler that still works holds a temperature someone else set."""
    rig = rigs()
    rig.begin()
    rig.camera.says(temperature_c=0.0, state="Ok", cooler_power_percent=25.0)
    rig.look()
    assert not rig.warm_up.is_warming()
    assert ("cooler", False) not in rig.camera.sent


def test_the_first_answer_of_the_camera_is_waited_for(rigs: Any) -> None:
    """A state read before the camera answered is not judged."""
    rig = rigs()
    rig.begin()
    rig.camera.says(state="Ok", ramp_slope_c_per_min=0.0)
    rig.look(1.0)
    assert rig.warm_up.is_warming()


def test_a_ramp_set_elsewhere_ends_the_warm_up_and_stays(rigs: Any) -> None:
    """Another program's ramp is not overwritten."""
    rig = rigs()
    rig.begin()
    rig.camera.says(ramp_slope_c_per_min=8.0)
    assert not rig.look()
    assert rig.sent_since(2) == []


def test_a_disconnect_ends_the_warm_up_and_the_slope_goes_back_later(rigs: Any) -> None:
    """Nothing can be sent while the camera is away."""
    rig = rigs()
    rig.begin()
    rig.camera.says(is_connected=False, ramp_slope_c_per_min=None)
    rig.look()
    assert not rig.warm_up.is_warming()
    assert rig.look()
    assert rig.sent_since(2) == []

    rig.camera.says(is_connected=True, ramp_slope_c_per_min=3.0, state="Idle")
    assert not rig.look()
    assert rig.sent_since(2) == [("slope", 0.0)]


def test_a_camera_that_stays_away_is_given_up(rigs: Any) -> None:
    """The warm-up does not wait for it for good."""
    rig = rigs()
    rig.begin()
    rig.camera.cooling = None
    rig.look()
    assert not rig.look(1200.0)


def test_the_slope_still_owed_is_remembered_by_the_next_warm_up(rigs: Any) -> None:
    """The warm-up's own slope is never taken for yours."""
    rig = rigs()
    rig.begin()
    rig.camera.says(temperature_c=-4.0)
    rig.look()
    rig.camera.says(temperature_c=-6.0)
    rig.look()
    rig.camera.says(state="Busy")
    rig.begin()
    rig.camera.says(temperature_c=15.0)
    rig.look()
    rig.look()
    assert rig.camera.cooling.ramp_slope_c_per_min == pytest.approx(0.0)


@pytest.mark.parametrize("source", ["capture", "night"])
def test_pictures_that_begin_stop_the_warming(rigs: Any, source: str) -> None:
    """The cooler stays on for them."""
    rig = rigs()
    rig.begin()
    if source == "capture":
        rig.context.capture_runs.begin()
    else:
        rig.context.night_session.active = True
    rig.look()
    assert rig.sent_since(2) == [("slope", 0.0)]
    assert not rig.warm_up.is_warming()


def test_a_night_last_seen_before_it_ended_does_not_stop_the_warming(rigs: Any) -> None:
    """What was last seen of the night can be old; a new one still counts."""
    rig = rigs()
    rig.context.night_session.active = True
    rig.begin()
    rig.look()
    assert rig.warm_up.is_warming()

    rig.context.night_session.active = False
    rig.look()
    rig.context.night_session.active = True
    rig.look()
    assert not rig.warm_up.is_warming()


def test_a_camera_still_cooling_may_dip_before_it_turns(rigs: Any) -> None:
    """The first seconds set the temperature the warming starts from."""
    rig = rigs()
    rig.begin()
    for temperature_c in (-11.0, -12.0, -12.5):
        rig.camera.says(temperature_c=temperature_c)
        rig.look(3.0)
    rig.camera.says(temperature_c=-11.0)
    rig.look()
    assert rig.warm_up.is_warming()


def test_a_driver_with_no_ramp_is_stepped_once_a_minute(rigs: Any) -> None:
    """Each step is three degrees warmer, up to the target."""
    rig = rigs(ramp_slope_c_per_min=None)
    rig.begin()
    assert rig.camera.sent == [("temperature", -7.0)]
    for temperature_c, step in ((-7.0, -4.0), (-4.0, -1.0), (13.0, 15.0)):
        rig.camera.says(temperature_c=temperature_c, state="Ok")
        mark = len(rig.camera.sent)
        rig.look(30.0)
        assert rig.sent_since(mark) == []
        rig.look(31.0)
        assert rig.sent_since(mark) == [("temperature", step)]
    mark = len(rig.camera.sent)
    rig.camera.says(temperature_c=15.0)
    rig.look()
    assert rig.sent_since(mark) == [("cooler", False)]
    assert not rig.warm_up.is_warming()


@pytest.mark.parametrize(
    "says", [{"is_connected": False}, {"is_cooler_on": None}, {"temperature_c": None}], ids=str
)
def test_a_warm_up_needs_a_connected_cooled_camera(rigs: Any, says: dict[str, Any]) -> None:
    """Without one the call is refused and nothing is sent."""
    rig = rigs(**says)
    with pytest.raises(ConflictError, match="No cooled camera"):
        rig.begin()
    assert rig.camera.sent == []


def test_no_camera_at_all_is_refused(rigs: Any) -> None:
    """The same with no camera."""
    rig = rigs()
    rig.camera.cooling = None
    with pytest.raises(ConflictError, match="No cooled camera"):
        rig.begin()


def test_monitor_mode_sends_nothing(rigs: Any) -> None:
    """An app that only watches warms nothing."""
    rig = rigs(may_command=False)
    with pytest.raises(PermissionDeniedError):
        ekos_warm_up.warm_camera(rig.context)
    assert rig.camera.sent == []


@pytest.mark.parametrize("source", ["capture", "night"])
def test_the_call_is_refused_while_pictures_are_taken(rigs: Any, source: str) -> None:
    """A capture and a night both need the camera cold."""
    rig = rigs()
    if source == "capture":
        rig.context.capture_runs.begin()
    else:
        rig.context.night_session.active = True
    with pytest.raises(ConflictError):
        ekos_warm_up.warm_camera(rig.context)
    assert rig.camera.sent == []


@pytest.mark.parametrize(
    ("is_active", "darks", "queue", "message"),
    [
        (True, None, "Idle", "session"),
        (False, object(), "Idle", "session"),
        (False, None, "Running", "taking pictures"),
    ],
)
def test_the_telescope_computer_is_asked_what_it_does(
    rigs: Any,
    monkeypatch: pytest.MonkeyPatch,
    is_active: bool,
    darks: object,
    queue: str,
    message: str,
) -> None:
    """A night, its darks and a capture on Ekos all refuse the call."""
    rig = rigs()
    transport = SimpleNamespace(run=lambda calls: [SimpleNamespace(value=queue)])
    monkeypatch.setattr(ekos_warm_up, "transport_for", lambda context: transport)
    monkeypatch.setattr(ekos_warm_up, "is_open", lambda transport: True)
    monkeypatch.setattr(ekos_warm_up, "look", lambda transport: SimpleNamespace(is_active=is_active))
    monkeypatch.setattr(ekos_warm_up, "darks_of", lambda context, transport, night: darks)
    with pytest.raises(ConflictError, match=message):
        ekos_warm_up.warm_camera(rig.context)
    assert rig.camera.sent == []


def test_a_free_telescope_warms_its_camera(rigs: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """With Ekos closed there is nothing to disturb."""
    rig = rigs()
    monkeypatch.setattr(ekos_warm_up, "transport_for", lambda context: object())
    monkeypatch.setattr(ekos_warm_up, "is_open", lambda transport: False)
    ekos_warm_up.warm_camera(rig.context)
    assert rig.camera.sent == [("slope", 3.0), ("temperature", 15.0)]


def test_a_computer_that_does_not_answer_refuses_the_call(rigs: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """It cannot be told whether a night runs, so nothing is sent."""

    def silent(transport: object) -> bool:
        """Fail as a computer that does not answer.

        Raises
        ------
        ExternalServiceError
            Always.
        """
        raise ExternalServiceError("The telescope computer did not say what runs on it.")

    rig = rigs()
    monkeypatch.setattr(ekos_warm_up, "transport_for", lambda context: object())
    monkeypatch.setattr(ekos_warm_up, "is_open", silent)
    with pytest.raises(ExternalServiceError):
        ekos_warm_up.warm_camera(rig.context)
    assert rig.camera.sent == []


def test_the_warm_up_follows_the_camera_by_itself(rigs: Any) -> None:
    """The call returns at once, and a thread switches the cooler off."""
    rig = rigs()
    rig.warm_up.poll_seconds = 0.01
    rig.warm_up.clock = time.monotonic
    is_off = threading.Event()
    original = rig.camera.set_cooler

    async def set_cooler(device: str, on: bool) -> bool:
        """Note that the cooler was switched.

        Returns
        -------
        success : `bool`
            As the camera's own.
        """
        success = await original(device, on)
        is_off.set()
        return success

    rig.camera.set_cooler = set_cooler  # type: ignore[method-assign]
    rig.begin()
    assert not is_off.is_set()
    rig.camera.says(temperature_c=15.0)
    assert is_off.wait(5.0)


def test_closing_the_app_sends_nothing_more(rigs: Any) -> None:
    """The driver's ramp goes on by itself."""
    rig = rigs()
    rig.warm_up.poll_seconds = 0.01
    rig.begin()
    rig.warm_up.close()
    for thread in threading.enumerate():
        if thread.name == "camera-warm-up":
            thread.join(5.0)
    rig.camera.says(temperature_c=15.0)
    assert rig.camera.sent == [("slope", 3.0), ("temperature", 15.0)]


def _close_during_a_warm_up(rigs: Any, **says: Any) -> Rig:
    """Start a warm-up and close the app partway through it.

    Returns
    -------
    rig : `Rig`
        With a new app over the same camera and disk.
    """
    rig = rigs(**says)
    rig.begin()
    rig.camera.says(temperature_c=-4.0)
    rig.look()
    rig.restart_app()
    return rig


def test_what_a_warm_up_sets_is_noted_before_it_is_sent(rigs: Any) -> None:
    """The note holds the slope to put back and the one that was set."""
    rig = rigs(ramp_slope_c_per_min=5.0)
    rig.begin()

    record = rig.noted()
    assert record is not None
    assert (record.device, record.slope_before, record.slope_set, record.is_warming) == (
        CAMERA,
        5.0,
        3.0,
        True,
    )
    assert (record.target_c, record.setpoint_c) == (15.0, 15.0)


def test_a_finished_warm_up_leaves_no_note(rigs: Any) -> None:
    """Nothing is owed once the slope is back."""
    rig = rigs()
    rig.begin()
    rig.camera.says(temperature_c=15.0)
    rig.look()
    rig.look()
    assert rig.noted() is None


def test_after_a_closed_app_the_slope_goes_back_and_the_cooler_off(rigs: Any) -> None:
    """The driver warmed the camera to the target on its own."""
    rig = _close_during_a_warm_up(rigs)
    rig.camera.says(temperature_c=15.0, state="Ok")
    mark = len(rig.camera.sent)

    rig.connect()
    assert rig.sent_since(mark) == [("slope", 0.0), ("cooler", False)]
    assert rig.noted() is None

    rig.connect()
    assert len(rig.camera.sent) == mark + 2


def test_a_ramp_that_still_goes_on_is_left_until_it_ends(rigs: Any) -> None:
    """A slope of 0 now would freeze the camera where it is."""
    rig = _close_during_a_warm_up(rigs)
    mark = len(rig.camera.sent)

    rig.connect()
    assert rig.sent_since(mark) == []
    assert rig.noted() is not None

    rig.camera.says(temperature_c=15.0, state="Ok")
    rig.connect()
    assert rig.sent_since(mark) == [("slope", 0.0), ("cooler", False)]


def test_the_next_night_only_the_slope_goes_back(rigs: Any) -> None:
    """A camera that was switched off has its cooler off already."""
    rig = _close_during_a_warm_up(rigs)
    rig.camera.says(temperature_c=8.0, state="Idle", is_cooler_on=False)
    mark = len(rig.camera.sent)

    rig.connect()

    assert rig.sent_since(mark) == [("slope", 0.0)]
    assert rig.noted() is None


def test_a_slope_of_your_own_is_the_one_put_back(rigs: Any) -> None:
    """Not 0, when another was set before."""
    rig = _close_during_a_warm_up(rigs, ramp_slope_c_per_min=5.0)
    rig.camera.says(temperature_c=15.0, state="Ok")

    rig.connect()

    assert rig.camera.cooling.ramp_slope_c_per_min == pytest.approx(5.0)


def test_a_slope_changed_since_is_never_touched(rigs: Any) -> None:
    """Someone else looks after the camera now, its cooler too."""
    rig = _close_during_a_warm_up(rigs)
    rig.camera.says(temperature_c=15.0, state="Ok", ramp_slope_c_per_min=8.0)
    mark = len(rig.camera.sent)

    rig.connect()

    assert rig.sent_since(mark) == []
    assert rig.noted() is None


@pytest.mark.parametrize("temperature_c", [-10.0, 3.0, 20.0])
def test_a_temperature_changed_since_keeps_the_cooler_on(rigs: Any, temperature_c: float) -> None:
    """A camera that is not at the target holds another temperature."""
    rig = _close_during_a_warm_up(rigs)
    rig.camera.says(temperature_c=temperature_c, state="Ok")
    mark = len(rig.camera.sent)

    rig.connect()

    assert rig.sent_since(mark) == [("slope", 0.0)]
    assert rig.noted() is None


def test_a_cooling_that_goes_on_is_waited_for(rigs: Any) -> None:
    """A camera passing the target on its way down is busy."""
    rig = _close_during_a_warm_up(rigs)
    rig.camera.says(temperature_c=15.0, state="Busy")
    mark = len(rig.camera.sent)

    rig.connect()

    assert rig.sent_since(mark) == []


@pytest.mark.parametrize("element", ["COOLER_OFF", "COOLER_ON"])
def test_a_warm_up_that_was_stopped_never_switches_the_cooler_off(rigs: Any, element: str) -> None:
    """A stop while the app ran holds after it closed."""
    rig = rigs(ramp_slope_c_per_min=5.0)
    rig.begin()
    rig.warm_up.before_device_write(rig.context, CAMERA, "CCD_COOLER", "On", element)
    rig.restart_app()
    rig.camera.says(temperature_c=15.0, state="Ok", is_cooler_on=True)
    mark = len(rig.camera.sent)

    rig.connect()

    assert rig.sent_since(mark) == [("slope", 5.0)]


def test_the_cooler_stays_on_after_a_restart_while_pictures_are_taken(rigs: Any) -> None:
    """The slope still goes back."""
    rig = _close_during_a_warm_up(rigs)
    rig.camera.says(temperature_c=15.0, state="Ok")
    rig.imaging = "A session is running."
    mark = len(rig.camera.sent)

    rig.connect()

    assert rig.sent_since(mark) == [("slope", 0.0)]
    assert rig.noted() is None


def test_a_camera_not_connected_yet_is_looked_at_again(rigs: Any) -> None:
    """The note waits for the camera."""
    rig = _close_during_a_warm_up(rigs)
    cooling = rig.camera.cooling
    rig.camera.cooling = None
    rig.connect()
    assert rig.noted() is not None

    rig.camera.cooling = replace(cooling, temperature_c=15.0, state="Ok")
    rig.connect()
    assert rig.noted() is None


def test_monitor_mode_puts_nothing_back(rigs: Any) -> None:
    """The note stays until the app may command."""
    rig = _close_during_a_warm_up(rigs)
    rig.camera.says(temperature_c=15.0, state="Ok")
    policy = DelegationPolicy(id="watching", capability_delegations=[])
    rig.context.delegation_policy = lambda: policy
    mark = len(rig.camera.sent)

    rig.connect()

    assert rig.sent_since(mark) == []
    assert rig.noted() is not None


def test_a_warm_up_this_run_follows_is_left_alone(rigs: Any) -> None:
    """Only a left-over one is finished this way."""
    rig = rigs()
    rig.begin()
    rig.camera.says(temperature_c=15.0, state="Ok")
    rig.connect()
    assert rig.sent_since(2) == []


def test_a_new_temperature_from_the_app_gets_the_left_over_slope_back_first(rigs: Any) -> None:
    """Your temperature ramps as before, and the cooler stays yours."""
    rig = _close_during_a_warm_up(rigs)
    mark = len(rig.camera.sent)

    rig.warm_up.before_device_write(rig.context, CAMERA, "CCD_TEMPERATURE", "-10", "CCD_TEMPERATURE_VALUE")

    assert rig.sent_since(mark) == [("slope", 0.0)]
    assert rig.noted() is None


def test_the_next_warm_up_remembers_the_slope_noted_on_disk(rigs: Any) -> None:
    """The warm-up's own slope of 3 is never taken for yours."""
    rig = _close_during_a_warm_up(rigs)

    rig.begin()

    record = rig.noted()
    assert record is not None
    assert record.slope_before == pytest.approx(0.0)


def test_nothing_is_sent_when_the_note_cannot_be_written(rigs: Any) -> None:
    """A slope that could not be put back later is not set."""
    rig = rigs()
    rig.context.config = SimpleNamespace(get_data_path=lambda: rig.folder / "missing")
    with pytest.raises(StorageError):
        rig.begin()
    assert rig.camera.sent == []
