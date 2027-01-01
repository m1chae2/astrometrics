"""Purpose: Check when the backend says that a device dropped out.

Description: `DeviceLossWatch` is fed with made-up telescope statuses and
device settings on a fake clock. It must raise one alert for a device that was
in use and is gone at two readings, keep quiet at start-up, while nothing
runs, for a Disconnect pressed in the app, while a session closes down and
when the telescope computer does not answer. `TelescopeService` must put the
alert in the system state, and tell a guide camera that takes guiding with it
the way "Guiding lost" is told, as one alert. No device and no telescope
computer is used.
"""

from datetime import datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from astrometricslib import AppConfiguration
from astrometricslib.exceptions import HardwareError
from backend.services.infrastructure.astrometrics_service import AstrometricsService
from backend.services.observatory import telescope_service
from backend.services.observatory.device_loss_watch import DeviceLossWatch
from backend.services.observatory.guiding_judgment import GuideArrival
from backend.services.observatory.guiding_loss_watch import GuidingLossWatch
from backend.services.observatory.telescope_service import TelescopeService

POLL_SECONDS = 2.0
"""Seconds between two statuses, as the background loop polls."""

GUIDE = "ZWO CCD ASI120MC-S"
MAIN = "ZWO CCD ASI533MM Pro"
MOUNT = "EQMod Mount"
WHEEL = "ZWO EFW"
FOCUSER = "ZWO EAF"

WORDS = "The guide camera is disconnected. Check its cable, then connect it in the Observatory Manager."


def _device(interface: int, *, connected: bool = True, state: str = "Ok") -> dict[str, Any]:
    """Build one device's settings, as INDI gives them.

    Returns
    -------
    properties : `dict`
        What the device is and whether it is connected.
    """
    return {
        "DRIVER_INFO": {"elements": {"DRIVER_INTERFACE": str(interface)}},
        "CONNECTION": {"elements": {"CONNECT": "On" if connected else "Off"}, "state": state},
    }


def _equipment() -> dict[str, dict[str, Any]]:
    """Give the five devices, all connected.

    Returns
    -------
    devices : `dict`
        Device name to its settings.
    """
    return {
        MOUNT: _device(5),
        MAIN: _device(6),
        GUIDE: _device(6),
        WHEEL: _device(16),
        FOCUSER: _device(8),
        "Weather": _device(128),
    }


def _camera_role(name: str) -> tuple[str, bool]:
    """Name a camera as the telescope service would.

    Returns
    -------
    words : `str`
        The words.
    guides : `bool`
        Whether it guides.
    """
    return ("guide camera", True) if name == GUIDE else ("main camera", False)


class Night:
    """A watch fed with statuses as time passes on a fake clock."""

    def __init__(self, phase: str | None = "running") -> None:
        """Start with a session and every device connected."""
        self.now = 1_800_000_000.0
        self.phase = phase
        self.camera = "Idle"
        self.tracking = "Tracking"
        self.guider: str | None = None
        self.history: list[dict[str, float]] = []
        self.devices: dict[str, dict[str, Any]] | None = _equipment()
        self.reads = 0
        self.watch = DeviceLossWatch(_camera_role, clock=lambda: self.now)

    def _read(self) -> dict[str, dict[str, Any]] | None:
        """Give the devices, and count the reading.

        Returns
        -------
        devices : `dict` or `None`
            As set.
        """
        self.reads += 1
        return self.devices

    def poll(self, times: int = 1) -> list[str]:
        """Let polls pass.

        Returns
        -------
        messages : `list` [`str`]
            The words of the alerts raised at the end.
        """
        for _ in range(times):
            self.now += POLL_SECONDS
            status = {
                "camera_status": self.camera,
                "tracking_status": self.tracking,
                "guiding_state": self.guider,
                "guiding_history": self.history,
            }
            self.watch.observe(status, self.phase, self._read)
        return [alert["message"] for alert in self.watch.alerts()]

    def unplug(self, name: str = GUIDE) -> None:
        """Switch one device's connection off."""
        self.devices = {**self.devices, name: {**self.devices[name], **_off()}}

    def plug(self, name: str = GUIDE) -> None:
        """Connect one device again."""
        self.devices = {**self.devices, name: _equipment()[name]}

    def disconnect_in_app(self, name: str = GUIDE) -> None:
        """Press Disconnect in the app."""
        self.watch.note_command(
            "telescope:set_indi_property",
            {"device": name, "name": "CONNECTION", "value": "On", "element": "DISCONNECT"},
        )


def _off() -> dict[str, Any]:
    """Give the connection setting of a device that is gone.

    Returns
    -------
    properties : `dict`
        The switch, off.
    """
    return {"CONNECTION": {"elements": {"CONNECT": "Off"}, "state": "Idle"}}


def test_a_drop_during_a_session_is_told_at_the_second_reading() -> None:
    """One alert, with the same id until the device is back."""
    night = Night()
    night.poll(3)
    night.unplug()

    assert night.poll() == []
    assert night.poll() == [WORDS]
    first = night.watch.alerts()[0]
    assert first["kind"] == "device_lost"
    assert datetime.fromisoformat(first["since"]).timestamp() == night.now - POLL_SECONDS
    night.poll(30)
    assert night.watch.alerts() == [first]

    night.plug()
    assert night.poll() == []


@pytest.mark.parametrize(
    ("name", "words"),
    [(MOUNT, "mount"), (MAIN, "main camera"), (WHEEL, "filter wheel"), (FOCUSER, "focuser")],
)
def test_each_piece_of_equipment_is_named_plainly(name: str, words: str) -> None:
    """The five pieces in use each have their own word."""
    night = Night()
    night.poll()
    night.unplug(name)

    assert night.poll(2) == [
        f"The {words} is disconnected. Check its cable, then connect it in the Observatory Manager."
    ]


def test_each_device_has_its_own_alert_and_other_things_none() -> None:
    """Two drops give two alerts; a weather station is not equipment."""
    night = Night()
    night.poll()
    night.unplug(FOCUSER)
    night.unplug(GUIDE)
    night.unplug("Weather")

    assert len(night.poll(2)) == 2
    night.plug(FOCUSER)
    assert night.poll() == [WORDS]


def test_one_missed_reading_raises_nothing() -> None:
    """A device that is back at the next reading was not lost."""
    night = Night()
    night.poll()
    night.unplug()
    night.poll()
    night.plug()

    assert night.poll(5) == []


def test_a_device_that_leaves_the_list_is_gone_too() -> None:
    """A driver may take its device away altogether."""
    night = Night()
    night.poll()
    night.devices = {name: value for name, value in night.devices.items() if name != GUIDE}

    assert night.poll(2) == [WORDS]


def test_nothing_running_raises_nothing_and_reads_nothing() -> None:
    """Without a session, a picture or guiding, the status chip is enough."""
    night = Night(phase=None)
    night.poll(3)
    night.unplug()

    assert night.poll(5) == []
    assert night.reads == 0


@pytest.mark.parametrize("phase", ["running", None])
def test_a_device_that_was_never_connected_raises_nothing(phase: str | None) -> None:
    """At start-up a device that is off is only off."""
    night = Night(phase=phase)
    night.camera = "Exposing (30s)"
    night.unplug()

    assert night.poll(10) == []


@pytest.mark.parametrize(
    ("camera", "guider", "age_s"),
    [("Exposing (300s)", None, None), ("Idle", "guiding", None), ("Idle", None, 3.0)],
)
def test_pictures_or_guiding_count_without_a_session(
    camera: str, guider: str | None, age_s: float | None
) -> None:
    """The drop ends the guiding or the picture, and is still told."""
    night = Night(phase=None)
    night.camera, night.guider = camera, guider
    if age_s is not None:
        night.history = [{"time": night.now - age_s, "dra": 0.1, "ddec": 0.1}]
    night.poll(2)
    night.camera, night.guider, night.history = "Unknown", None, []
    night.unplug()

    assert night.poll(2) == [WORDS]


def test_a_drop_long_after_the_last_picture_raises_nothing() -> None:
    """A minute after the last activity nothing runs any more."""
    night = Night(phase=None)
    night.camera = "Exposing (30s)"
    night.poll(2)
    night.camera = "Idle"
    night.poll(40)
    night.unplug()

    assert night.poll(5) == []


@pytest.mark.parametrize("devices", [None, {}, {GUIDE: {}, MOUNT: {}}])
def test_an_unreachable_telescope_computer_is_one_status(devices: dict | None) -> None:
    """No alert for any device, also while they come back one by one."""
    night = Night()
    night.poll()
    night.devices = devices

    assert night.poll(5) == []

    night.devices = {name: {**value, **_off()} for name, value in _equipment().items()}
    assert night.poll(5) == []


def test_a_raised_alert_stays_while_the_computer_is_out_of_reach() -> None:
    """Only the device being connected again takes it down."""
    night = Night()
    night.poll()
    night.unplug()
    night.poll(2)
    night.devices = {}

    assert night.poll(5) == [WORDS]
    night.phase = None
    night.devices = _equipment()
    assert night.poll() == []


@pytest.mark.parametrize(
    ("method", "params"),
    [
        (
            "telescope:set_indi_property",
            {"device": GUIDE, "name": "CONNECTION", "value": "On", "element": "DISCONNECT"},
        ),
        (
            "library:call",
            {
                "library": "wayfinder",
                "path": "observatory.equipment.set_device_property",
                "args": [GUIDE, "CONNECTION"],
                "kwargs": {"element": "DISCONNECT"},
            },
        ),
    ],
)
def test_a_disconnect_pressed_in_the_app_raises_nothing(method: str, params: dict[str, Any]) -> None:
    """You know what you pressed. Connected again, it counts again."""
    night = Night()
    night.poll()
    night.watch.note_command(method, params)
    night.unplug()

    assert night.poll(10) == []

    night.plug()
    night.poll()
    night.unplug()
    assert night.poll(2) == [WORDS]


def test_a_disconnect_takes_a_raised_alert_down() -> None:
    """Pressing Disconnect answers the alert."""
    night = Night()
    night.poll()
    night.unplug()
    night.poll(2)
    night.disconnect_in_app()

    assert night.poll() == []


def test_a_disconnect_that_did_not_work_is_forgotten() -> None:
    """A refused command must not hide a later drop."""
    night = Night()
    night.poll()
    night.disconnect_in_app()
    night.poll(20)
    night.unplug()

    assert night.poll(2) == [WORDS]


@pytest.mark.parametrize("phase", ["closing", None])
def test_the_end_of_a_session_raises_nothing(phase: str | None) -> None:
    """Closing down disconnects the devices on purpose."""
    night = Night()
    night.camera = "Exposing (60s)"
    night.poll(3)
    night.camera = "Idle"
    night.phase = phase
    night.unplug()

    assert night.poll(10) == []


def test_a_drop_that_ends_the_session_is_still_told() -> None:
    """Seen gone while it ran, and confirmed after it ended."""
    night = Night()
    night.poll()
    night.unplug()
    night.poll()
    night.phase = None

    assert night.poll() == [WORDS]


def test_parking_at_the_end_raises_nothing() -> None:
    """Without a session, a park ends the night's work."""
    night = Night(phase=None)
    night.camera = "Exposing (30s)"
    night.poll(3)
    night.camera, night.tracking = "Idle", "Parked"
    night.poll()
    night.unplug()

    assert night.poll(5) == []


def test_a_connect_under_way_leaves_the_alert_up() -> None:
    """Only a connect that worked takes it down, so it is told once."""
    night = Night()
    night.poll()
    night.unplug()
    night.poll(2)
    night.devices = {**night.devices, GUIDE: _device(6, state="Busy")}

    assert night.poll() == [WORDS]
    night.plug()
    assert night.poll() == []


def test_only_the_camera_that_guides_can_stand_for_lost_guiding() -> None:
    """Once for its drop, and asked again while guiding lost nothing."""
    night = Night()
    asked: list[tuple[float, float]] = []

    def take(last_seen_at: float, gone_at: float) -> str | None:
        """Note the question, and say yes at the second one.

        Returns
        -------
        alert_id : `str` or `None`
            The id the second time.
        """
        asked.append((last_seen_at, gone_at))
        return None if len(asked) == 1 else "guiding_lost:7"

    night.poll()
    night.unplug(MAIN)
    night.poll(2)
    night.watch.tell_as_guiding_lost(take)
    assert asked == []

    night.unplug(GUIDE)
    night.poll(2)
    for _ in range(3):
        night.watch.tell_as_guiding_lost(take)

    assert asked == [(night.now - 2 * POLL_SECONDS, night.now - POLL_SECONDS)] * 2
    assert [(alert["id"], alert["kind"]) for alert in night.watch.alerts()][-1] == (
        "guiding_lost:7",
        "guiding_lost",
    )


class _Library:
    """An observatory that reports a mount, a camera, devices and equipment."""

    def __init__(self) -> None:
        """Start with everything connected and a picture being taken."""
        self.devices = _equipment()
        self.fails = False
        self.camera_status = "Exposing (60s)"
        self.mount_connection = "Connected"
        self.performance = SimpleNamespace(get_limits=lambda: None)

    def get_status(self, *, parts: list[str]) -> Any:
        """Answer the parts the telescope service asks for.

        Returns
        -------
        status : `SimpleNamespace`
            The parts.

        Raises
        ------
        HardwareError
            When the devices are set not to be readable.
        """
        if parts == ["device_properties"]:
            if self.fails:
                raise HardwareError("The devices did not answer.")
            return SimpleNamespace(device_properties=self.devices)
        if parts == ["equipment"]:
            equipment = SimpleNamespace(
                guide_camera=SimpleNamespace(name="ZWO ASI120MC-S"),
                camera=SimpleNamespace(name="ZWO ASI 533MM Pro"),
            )
            return SimpleNamespace(equipment=equipment)
        mount = MagicMock()
        mount.model_dump.return_value = {
            "connection_status": self.mount_connection,
            "tracking_status": "Tracking",
        }
        mount.ra_deg = mount.dec_deg = mount.altitude_deg = mount.azimuth_deg = 10.0
        mount.last_alignment_at = None
        imaging = SimpleNamespace(
            camera_status=self.camera_status,
            current_filter="L",
            focuser_position=100,
            camera_temperature="-10.0°C",
            capture_running=False,
        )
        return SimpleNamespace(mount=mount, imaging=imaging)


def _service(monkeypatch: pytest.MonkeyPatch) -> tuple[TelescopeService, _Library, AstrometricsService]:
    """Build a telescope service over the stand-ins.

    Returns
    -------
    service : `TelescopeService`
        The service.
    library : `_Library`
        The observatory it reads.
    state : `AstrometricsService`
        Where it puts the alerts.
    """
    library = _Library()
    state = MagicMock(spec=AstrometricsService)
    service = TelescopeService(
        wayfinder=SimpleNamespace(observatory=library, astrometrics=MagicMock()),
        astrometrics_service=state,
    )
    cameras = {GUIDE: "ZWO ASI120MC-S", MAIN: "ZWO ASI 533MM Pro"}
    monkeypatch.setattr(
        telescope_service,
        "find_camera",
        lambda _astrometrics, name: SimpleNamespace(name=cameras[name]) if name in cameras else None,
    )
    service.set_night_phase(lambda: "running")
    return service, library, state


def _raised(state: MagicMock) -> list[str]:
    """Give the kinds of the alerts last published.

    Returns
    -------
    kinds : `list` [`str`]
        Their kinds.
    """
    return [alert["kind"] for alert in state.update_alerts.call_args.args[0]]


@pytest.mark.parametrize(("lost", "expected"), [(GUIDE, []), (FOCUSER, ["guiding_lost"])])
class _GuidedNight:
    """A telescope service with a guider, both watches on one fake clock."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Start a session with everything connected."""
        self.service, self.library, self.state = _service(monkeypatch)
        self.now = 1_800_000_000.0
        self.guiding = True
        self.history: list[dict[str, float]] = []
        self.service._guiding_service = SimpleNamespace(
            get_status=lambda: {"history": list(self.history), "state": "guiding" if self.guiding else None}
        )
        self.service._guiding_watch = GuidingLossWatch(clock=lambda: self.now)
        self.service._guide_arrival = GuideArrival(clock=lambda: self.now)
        self.service._device_watch = DeviceLossWatch(self.service._camera_role, clock=lambda: self.now)

    def run(self, seconds: float) -> list[tuple[str, str, str]]:
        """Poll for a while.

        Returns
        -------
        alerts : `list` of `tuple`
            The id, kind and words of each alert published last.
        """
        for _ in range(max(int(seconds / POLL_SECONDS), 1)):
            self.now += POLL_SECONDS
            if self.guiding:
                self.history = [*self.history[-20:], {"time": self.now, "dra": 0.1, "ddec": 0.1}]
            self.service.poll()
        alerts = self.state.update_alerts.call_args.args[0]
        return [(alert["id"], alert["kind"], alert["message"]) for alert in alerts]

    def set_connected(self, name: str, connected: bool) -> None:
        """Drop one device, or bring it back."""
        properties = _equipment()[name]
        if not connected:
            properties = {**properties, **_off()}
        self.library.devices = {**self.library.devices, name: properties}


GUIDING_LOST_WORDS = "Guiding lost. Check the guide star and the guider."


@pytest.mark.parametrize("pictures", ["Exposing (60s)", "Idle"])
def test_a_guide_camera_that_stops_guiding_is_told_as_guiding_lost(
    monkeypatch: pytest.MonkeyPatch, pictures: str
) -> None:
    """At once, one alert, in the camera's words, with the guiding kind."""
    night = _GuidedNight(monkeypatch)
    night.library.camera_status = pictures
    night.run(30)
    last_reading = night.now
    night.guiding = False
    night.set_connected(GUIDE, False)

    expected = [(f"guiding_lost:{int(last_reading)}", "guiding_lost", WORDS)]
    assert night.run(4) == expected
    # "Guiding lost" would be due now. It is the same loss, told once.
    assert night.run(200) == expected

    night.set_connected(GUIDE, True)
    assert night.run(2) == [(expected[0][0], "guiding_lost", GUIDING_LOST_WORDS)]
    night.guiding = True
    assert night.run(2) == []


@pytest.mark.parametrize(
    ("device", "code", "words"),
    [(GUIDE, "camera_lost", "PHD2 lost the guide camera"), (MOUNT, "mount_lost", "PHD2 lost the mount")],
)
@pytest.mark.parametrize("is_gone", [True, False], ids=["unplugged", "only PHD2 lost it"])
def test_a_loss_that_phd2_tells_first_raises_one_alert(
    monkeypatch: pytest.MonkeyPatch, device: str, code: str, words: str, is_gone: bool
) -> None:
    """PHD2's words come only for a device that is still connected."""
    night = _GuidedNight(monkeypatch)
    night.run(30)
    night.state.update_alerts.reset_mock()
    night.guiding = False
    night.set_connected(device, not is_gone)
    warning = {"code": code, "text": "", "since": night.now}
    night.service._guiding_service = SimpleNamespace(
        get_status=lambda: {"history": list(night.history), "state": None, "warnings": [warning]}
    )

    night.run(12)

    published = [alert for call in night.state.update_alerts.call_args_list for alert in call.args[0]]
    told = {alert["message"] for alert in published}
    assert len(told) == 1
    assert (told == {words}) is not is_gone
    if not is_gone:
        # Told at the first poll, with no wait.
        assert night.state.update_alerts.call_args_list[0].args[0]


def test_a_guide_camera_that_drops_without_guiding_stays_quiet(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing was guiding, so it is the silent device alert."""
    night = _GuidedNight(monkeypatch)
    night.guiding = False
    night.run(30)
    night.set_connected(GUIDE, False)

    assert [kind for _id, kind, _words in night.run(200)] == ["device_lost"]


def test_guiding_that_cannot_come_back_after_a_move_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    """Dropped during a move: counts once "Guiding lost" is due."""
    night = _GuidedNight(monkeypatch)
    night.run(30)
    night.guiding = False
    night.library.camera_status = "Idle"
    night.run(90)
    night.set_connected(GUIDE, False)
    assert [kind for _id, kind, _words in night.run(4)] == ["device_lost"]

    night.library.camera_status = "Exposing (60s)"
    alerts = night.run(70)

    assert [(kind, words) for _id, kind, words in alerts] == [("guiding_lost", WORDS)]
    assert alerts[0][0].startswith("guiding_lost:")


def test_guiding_lost_before_the_drop_is_another_trouble(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both are shown: the camera did not cause the earlier loss."""
    night = _GuidedNight(monkeypatch)
    night.run(30)
    night.guiding = False
    assert [kind for _id, kind, _words in night.run(90)] == ["guiding_lost"]

    night.set_connected(GUIDE, False)

    assert [(kind, words) for _id, kind, words in night.run(4)] == [
        ("guiding_lost", GUIDING_LOST_WORDS),
        ("device_lost", WORDS),
    ]


def test_another_device_leaves_guiding_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    """A focuser that drops is not lost guiding."""
    night = _GuidedNight(monkeypatch)
    night.run(30)
    night.set_connected(FOCUSER, False)

    assert [kind for _id, kind, _words in night.run(4)] == ["device_lost"]


def test_a_drop_is_told_also_without_the_mount(monkeypatch: pytest.MonkeyPatch) -> None:
    """A backend that never reached the mount still says what dropped."""
    service, library, state = _service(monkeypatch)
    library.mount_connection = "Disconnected"
    service.poll()
    state.update_alerts.assert_not_called()
    library.devices = {**library.devices, GUIDE: {**library.devices[GUIDE], **_off()}}
    service.poll()
    service.poll()

    assert _raised(state) == ["device_lost"]


def test_the_service_names_the_cameras_and_hears_a_disconnect(monkeypatch: pytest.MonkeyPatch) -> None:
    """The names come from the equipment in use; a request mutes a device."""
    service, library, state = _service(monkeypatch)
    service.poll()
    service.note_request(
        "telescope:set_indi_property",
        {"device": MAIN, "name": "CONNECTION", "value": "On", "element": "DISCONNECT"},
    )
    for name in (GUIDE, MAIN):
        library.devices = {**library.devices, name: {**library.devices[name], **_off()}}
    service.poll()
    service.poll()

    alerts = state.update_alerts.call_args.args[0]
    assert [alert["message"] for alert in alerts] == [WORDS]


def test_devices_that_cannot_be_read_raise_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """A failed reading leaves the other alerts published."""
    service, library, state = _service(monkeypatch)
    service.poll()
    library.fails = True
    for _ in range(3):
        service.poll()

    assert _raised(state) == []


@pytest.mark.parametrize(
    ("device", "words", "guides"),
    [
        (GUIDE, "guide camera", True),
        (MAIN, "main camera", False),
        ("Guide Simulator", "guide camera", True),
        ("Other Cam", "camera Other Cam", False),
    ],
)
def test_the_camera_role_follows_the_equipment_in_use(
    monkeypatch: pytest.MonkeyPatch, device: str, words: str, guides: bool
) -> None:
    """The saved guide and main camera are matched; "guide" also counts."""
    service, _library, _state = _service(monkeypatch)

    assert service._camera_role(device) == (words, guides)


def test_the_names_on_the_telescope_match_the_saved_cameras(config_in_tmp_path: AppConfiguration) -> None:
    """The shipped camera settings know the INDI spellings."""
    config_in_tmp_path.update_config({"Observatory.Camera": {"models": "ZWO ASI533MM Pro, ZWO ASI120MC-S"}})
    equipment = SimpleNamespace(
        guide_camera=SimpleNamespace(name="ZWO ASI120MC-S"), camera=SimpleNamespace(name="ZWO ASI533MM Pro")
    )
    observatory = SimpleNamespace(get_status=lambda *, parts: SimpleNamespace(equipment=equipment))
    astrometrics = SimpleNamespace(config=config_in_tmp_path, equipment=SimpleNamespace(query=lambda: []))
    service = TelescopeService(wayfinder=SimpleNamespace(observatory=observatory, astrometrics=astrometrics))

    assert service._camera_role(GUIDE) == ("guide camera", True)
    assert service._camera_role(MAIN) == ("main camera", False)


def _connect_params(device: str) -> dict[str, str]:
    """Give the parameters of the app's Connect button.

    Returns
    -------
    params : `dict`
        The write of ``CONNECTION``.
    """
    return {"device": device, "name": "CONNECTION", "value": "On", "element": "CONNECT"}


@pytest.mark.parametrize("device", [MOUNT, MAIN, GUIDE, WHEEL, FOCUSER])
def test_a_piece_of_equipment_that_is_off_may_be_connected(
    monkeypatch: pytest.MonkeyPatch, device: str
) -> None:
    """Read at that moment: connected it is refused, off it is let through."""
    service, library, _state = _service(monkeypatch)
    assert not service.is_reconnect("telescope:set_indi_property", _connect_params(device))

    library.devices = {**library.devices, device: {**library.devices[device], **_off()}}

    assert service.is_reconnect("telescope:set_indi_property", _connect_params(device))


@pytest.mark.parametrize("device", ["Weather", "Unknown Device"])
def test_only_the_equipment_may_be_connected(monkeypatch: pytest.MonkeyPatch, device: str) -> None:
    """Not a weather station or a dome, nor a device that is not listed."""
    service, library, _state = _service(monkeypatch)
    library.devices = {**library.devices, "Weather": {**library.devices["Weather"], **_off()}}

    assert not service.is_reconnect("telescope:set_indi_property", _connect_params(device))


def test_a_device_that_cannot_be_read_may_not_be_connected(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without knowing that it is off, the lock holds."""
    service, library, _state = _service(monkeypatch)
    library.fails = True

    assert not service.is_reconnect("telescope:set_indi_property", _connect_params(GUIDE))


def test_a_lost_mount_is_one_trouble_not_also_lost_guiding(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing guides without it."""
    night = _GuidedNight(monkeypatch)
    night.run(30)
    night.guiding = False
    night.set_connected(MOUNT, False)

    assert [kind for _id, kind, _words in night.run(200)] == ["device_lost"]
