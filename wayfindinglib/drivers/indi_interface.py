"""Description: INDI driver interface for wayfindinglib.

Provides connectivity to INDI server and handles mounts, focusers, filter
wheels, and weather/environmental telemetry.
"""

# Note to use this you must first install PyIndi
# https://github.com/indilib/pyindi-client/tree/master
#   sudo apt-add-repository ppa:mutlaqja/ppa
#   sudo apt-get -y install python3-indi-client
import contextlib
import logging
import math
import threading
import time
from collections.abc import Callable, Generator, Mapping
from datetime import datetime
from typing import Any

import astropy.units as u
from astropy.coordinates import EarthLocation
from astropy.time import Time
from pydantic import BaseModel, ConfigDict, Field

from astrometricslib import AppConfiguration
from astrometricslib.exceptions import AstrometricsError, HardwareError, PermissionDeniedError
from astrometricslib.parameters import (
    EquipmentKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
    resolve_parameter,
)
from wayfindinglib.drivers.request_time import asked_at
from wayfindinglib.models.equipment_and_site.enclosure import EnclosureState

from .indi import coordinate_utils
from .indi.camera_controller import CameraController
from .indi.connection_manager import ConnectionManager
from .indi.device_discovery import DeviceDiscovery
from .indi.enclosure_controller import EnclosureController
from .indi.filter_wheel_controller import FilterWheelController
from .indi.focuser_controller import FocuserController
from .indi.hardware_lock import hold_hardware
from .indi.motion_gate import MotionGate
from .indi.motion_watch import MotionWatch, SafetyStop
from .indi.mount_controller import MountController
from .indi.mount_writes import PendingWrite, StoppedBeforeSendError, StopTimes, WriteKind, classify_write
from .indi.property_readings import PropertyReadings, private_copy, read_elements, typed_property
from .indi.property_state import get_property_state, property_state_name
from .indi.pyindi_compatibility import INDI_ERRORS, PyIndi
from .indi.switch_controller import SwitchController
from .indi.weather_controller import WeatherController
from .unsafe_motion import MONITOR_MODE_REFUSAL, UnsafeMotionError, UnsafeMotionReason, refusal_details

# Declares this module's own public surface. Without it, sphinx-automodapi
# documents every imported name too, which is what produced the
# "stub file not found" warnings for re-exports and typing helpers.
__all__ = [
    "IndiClient",
    "IndiInterface",
    "TelescopeStatus",
]

logger = logging.getLogger(__name__)

OWN_SYNC_SECONDS = 5.0
"""A sync switch seen this soon after this app sent a sync is its own."""

TARGET_LEFT_BEHIND_DEG = 2.0
"""A target name is dropped once the mount is this far from where it was
given. Wider than a camera's field, so dithering and re-centering keep it."""

_DEVICE_ANNOUNCEMENT_SECONDS = 3.0
"""How long after a new connection `connect_to_telescope` waits for devices.
Design estimate: a server announces what it has within a second or so."""

_DEVICES_SETTLED_SECONDS = 0.5
"""The list of devices counts as complete when it did not change this long."""

# How far (seconds) the camera's reported remaining time may fall below the
# countdown clock before the clock is moved to match. About one poll interval
# plus transport delay; stale readings are always too high, so they never
# reach this rule.
_EXPOSURE_CLOCK_TOLERANCE_SECONDS = TunedParameter(
    name="wayfinding.exposure_clock_tolerance_seconds",
    default=3.0,
    unit="seconds",
    description="How far the camera's remaining time may fall below the countdown clock before it is moved.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.PROCESSING_SETTING,
    equipment=frozenset({EquipmentKind.CAMERA}),
    register_entry="WAY-D134",
    config_key=("Wayfinding.Control", "exposure_clock_tolerance_seconds"),
)


class TelescopeStatus(BaseModel):
    """Represents the current status and telemetry of the telescope.

    Uses aliases to provide camelCase names for the frontend.
    """

    model_config = ConfigDict(populate_by_name=True)

    ra: str = Field(..., alias="ra")
    dec: str = Field(..., alias="dec")
    altitude: str = Field(..., alias="altitude")
    azimuth: str = Field(..., alias="azimuth")
    temperature: str = Field(..., alias="temperature")
    humidity: str = Field(..., alias="humidity")
    tracking_status: str = Field(..., alias="trackingStatus")
    connection_status: str = Field("Disconnected", alias="connectionStatus")
    focuser_position: int = Field(0, alias="focuserPosition")
    filter: str = Field("Unknown", alias="filter")
    guiding_history: list = Field([], alias="guidingHistory")
    camera_temperature: str = Field("-", alias="cameraTemperature")
    camera_status: str = Field("Idle", alias="cameraStatus")
    target_name: str | None = Field(default=None, alias="targetName")
    pier_side: str | None = Field(default=None, alias="pierSide")
    parked: bool | None = Field(default=None, alias="parked")
    track_mode: str | None = Field(default=None, alias="trackMode")


# Maps an INDI property type constant to the name of the per-type
# callback `IndiClient.updateProperty` should hand it to, and the wrapper
# class that casts the generic property into the specific one that
# callback expects. Built once at import time, and empty when PyIndi
# isn't installed (the stub in pyindi_compatibility carries none of these
# names), in which case updateProperty simply has nothing to dispatch.
_INDI_PROPERTY_TYPE_DISPATCH: list[tuple[Any, str, Any]] = [
    (getattr(PyIndi, type_constant_name, None), callback_name, getattr(PyIndi, wrapper_name, None))
    for type_constant_name, callback_name, wrapper_name in (
        ("INDI_NUMBER", "newNumber", "PropertyNumber"),
        ("INDI_SWITCH", "newSwitch", "PropertySwitch"),
        ("INDI_TEXT", "newText", "PropertyText"),
        ("INDI_LIGHT", "newLight", "PropertyLight"),
    )
    if getattr(PyIndi, type_constant_name, None) is not None
    and getattr(PyIndi, wrapper_name, None) is not None
]


class IndiClient(PyIndi.BaseClient):
    """Define properties and methods for an INDI server connection.

    Defines the per-property-type callbacks (`newNumber`, `newSwitch`,
    `newText`, `newLight`) as no-op hooks for subclasses to override,
    and dispatches to them from `updateProperty`.

    INDI Core 2.0 removed those four callbacks from `BaseClient` and
    replaced them with a single `updateProperty`, so on a 2.x client
    library nothing calls them unless `updateProperty` does. Keeping
    them as the extension point (rather than making subclasses override
    `updateProperty` and re-derive the property type themselves) means a
    subclass reads the same either way, and works on a 1.x client
    library too, where PyIndi calls them directly and `updateProperty`
    is never invoked.

    It is also the only way out to the devices. The ``sendNew...`` methods
    ask the motion gate first (see `wayfindinglib.drivers.indi.motion_gate`)
    and raise `UnsafeMotionError` instead of sending a command that is not
    known to be safe. A client without a gate sends nothing.
    """

    motion_gate: MotionGate | None = None
    """Decides whether a write may be sent."""

    motion_watch: MotionWatch | None = None
    """Stops the mount before motion this client started goes too low."""

    stop_times = StopTimes()
    """When each kind of stop was last asked for. A command that was asked for
    earlier is not sent any more."""

    in_monitor_mode = False
    """Whether another program runs the equipment, so nothing at all is sent.
    Written while `_send_lock` is held."""

    has_mount = True
    """Whether the app may move the mount by hand. Turned off before the last
    hand move is ended, so that no new one starts after it. Written while
    `_send_lock` is held."""

    def __init__(self) -> None:
        """Initialize the INDI client."""
        super().__init__()

    # ------------------------------------------------------------------
    # Sending: every command passes the motion gate
    # ------------------------------------------------------------------

    def _send_checked(
        self,
        send: Callable[..., Any],
        write: PendingWrite,
        vector: Any,
        asked: int | None = None,
    ) -> Any:
        """Ask the gate about one write, then send exactly what it saw.

        The client library keeps one copy of each property for all threads,
        and a report from the mount can overwrite it at any moment. So what
        goes out is a new object with the checked values.

        Parameters
        ----------
        send : `Callable`
            The client library's own send method.
        write : `PendingWrite`
            What would be sent.
        vector : `Any`
            The property.
        asked : `int`, optional
            When the operation was asked for. A stop asked for later keeps
            a motion from going out after it. Now when omitted.

        Returns
        -------
        result : `Any`
            What the client library returned.

        Raises
        ------
        PermissionDeniedError
            If the app is in monitor mode, or starts a hand move without
            having the mount.
        UnsafeMotionError
            If the write may not be sent.
        StoppedBeforeSendError
            If the mount was stopped while the command was being prepared.
        """
        gate, watch = self.motion_gate, self.motion_watch
        if gate is None or watch is None:
            raise UnsafeMotionError(
                "This connection has no safety check, so it sends no commands.",
                details=refusal_details(UnsafeMotionReason.CANNOT_BE_CHECKED),
            )
        name = write.device_name
        if self.in_monitor_mode:
            raise PermissionDeniedError(MONITOR_MODE_REFUSAL)
        asked = asked or asked_at()
        try:
            kind = gate.check(write)
        except UnsafeMotionError as refusal:
            logger.warning(
                "Refused %s on %s (%s): %s",
                write.property_name,
                name,
                refusal.details.get("reason"),
                refusal.message,
            )
            if classify_write(write, is_mount=True) is WriteKind.PARK:
                self.stop_all_motion(name)
            raise
        if kind is WriteKind.COORDINATES and watch.hand_move_is_on(name):
            # The path of the slew was checked for a mount that does nothing
            # else, so the hand move ends first.
            self.stop_hand_move(name)
        if write.values:
            vector = private_copy(vector, write.values)
        # Held only while one message goes out, so a stop never waits long.
        with self._send_lock:
            # The mode can change while the command is being prepared.
            if self.in_monitor_mode:
                raise PermissionDeniedError(MONITOR_MODE_REFUSAL)
            if kind is WriteKind.JOG and not self.has_mount:
                raise PermissionDeniedError(
                    "This app has no control of the mount, so it did not start to move it."
                )
            if self.stop_times.cancels(kind, asked):
                raise StoppedBeforeSendError(
                    "The mount was stopped before this command went out, so it was not sent."
                )
            if kind is WriteKind.STOP:
                self.stop_times = self.stop_times.after(write.property_name, asked)
            watch.before_send(write, kind)
            result = send(vector)
            gate.note_sent(write, kind)
        watch.after_send(write, kind)
        return result

    def _note_stop_request(self, property_name: str, asked: int | None) -> int:
        """Remember a stop before the search for the mount begins.

        So it also ends an operation when no mount is found for the stop
        itself.

        Parameters
        ----------
        property_name : `str`
            The property that the stop goes to.
        asked : `int` or `None`
            When it was asked for, `None` for now.

        Returns
        -------
        asked : `int`
            The time that was noted.
        """
        asked = asked or asked_at()
        with self._send_lock:
            self.stop_times = self.stop_times.after(property_name, asked)
        return asked

    def send_values(
        self,
        device_name: str,
        property_name: str,
        values: Mapping[str, float | bool | str],
        asked: int | None = None,
    ) -> Any:
        """Send values to a property, after the motion gate allowed it.

        Nothing is written into the client library's own copy, so a refused
        command leaves no trace and two threads cannot mix their values.

        Parameters
        ----------
        device_name, property_name : `str`
            Where to send them.
        values : `~collections.abc.Mapping`
            The new values. An element that is left out keeps its present
            value, except in a switch where only one may be on.
        asked : `int`, optional
            When the operation was asked for. Now when omitted.

        Returns
        -------
        result : `Any`
            What the client library returned.

        Raises
        ------
        HardwareError
            If the device does not have the property.
        """
        device = self.getDevice(device_name)
        general = device.getProperty(property_name) if device else None
        vector = typed_property(general) if general else None
        if vector is None:
            raise HardwareError(f"{device_name} has no property {property_name}.")
        complete = read_elements(vector)
        is_switch = vector.getType() == PyIndi.INDI_SWITCH
        if is_switch and any(values.values()) and vector.getRule() != PyIndi.ISR_NOFMANY:
            complete = dict.fromkeys(complete, False)
        complete.update(values)
        write = PendingWrite(device_name, property_name, complete)
        if is_switch:
            return self._send_checked(super().sendNewSwitch, write, vector, asked)
        if vector.getType() == PyIndi.INDI_NUMBER:
            return self._send_checked(super().sendNewNumber, write, vector, asked)
        return self._send_checked(super().sendNewText, write, vector, asked)

    @staticmethod
    def _pending_vector(vector: Any) -> PendingWrite:
        """Describe a whole property that is about to be sent.

        Parameters
        ----------
        vector : `Any`
            The property.

        Returns
        -------
        write : `PendingWrite`
            Its device, name and element values.
        """
        return PendingWrite(vector.getDeviceName(), vector.getName(), read_elements(vector))

    def sendNewNumber(self, *arguments: Any) -> Any:
        """Send a number property, after the motion gate allowed it.

        Parameters
        ----------
        *arguments
            The property, or device name, property name, element name and
            value.

        Returns
        -------
        result : `Any`
            What the client library returned.
        """
        if len(arguments) > 1:
            device_name, property_name, element, value = arguments
            return self.send_values(device_name, property_name, {element: float(value)})
        (vector,) = arguments
        return self._send_checked(super().sendNewNumber, self._pending_vector(vector), vector)

    def sendNewSwitch(self, *arguments: Any) -> Any:
        """Send a switch property, after the motion gate allowed it.

        Parameters
        ----------
        *arguments
            The property, or device name, property name and the element to
            turn on.

        Returns
        -------
        result : `Any`
            What the client library returned.
        """
        if len(arguments) > 1:
            device_name, property_name, element = arguments
            return self.send_values(device_name, property_name, {element: True})
        (vector,) = arguments
        return self._send_checked(super().sendNewSwitch, self._pending_vector(vector), vector)

    def sendNewText(self, *arguments: Any) -> Any:
        """Send a text property, after the motion gate allowed it.

        Parameters
        ----------
        *arguments
            The property, or device name, property name, element name and
            text.

        Returns
        -------
        result : `Any`
            What the client library returned.
        """
        if len(arguments) > 1:
            device_name, property_name, element, value = arguments
            return self.send_values(device_name, property_name, {element: str(value)})
        (vector,) = arguments
        return self._send_checked(super().sendNewText, self._pending_vector(vector), vector)

    def sendNewProperty(self, property: PyIndi.Property) -> Any:
        """Send a property of any type, after the motion gate allowed it.

        Parameters
        ----------
        property : `PyIndi.Property`
            The property.

        Returns
        -------
        result : `Any`
            What the client library returned.
        """
        typed = typed_property(property)
        values = read_elements(typed) if typed is not None else {}
        write = PendingWrite(property.getDeviceName(), property.getName(), values)
        return self._send_checked(super().sendNewProperty, write, typed if typed is not None else property)

    def _stop_switches(self, device_name: str, properties: tuple[tuple[str, str | None], ...]) -> None:
        """Send stop switches to a mount, each on its own.

        Parameters
        ----------
        device_name : `str`
            The mount.
        properties : `tuple` [`tuple` [`str`, `str` or `None`], ...]
            Each property with the element to turn on, or `None` to turn all
            of them off. One the mount does not have is left out, and one
            that fails does not keep the others from being sent.
        """
        device = self.getDevice(device_name)
        for property_name, element_name in properties:
            try:
                switch = device.getSwitch(property_name) if device else None
                if switch:
                    values = {name: name == element_name for name in read_elements(switch)}
                    self.send_values(device_name, property_name, values)
            except (HardwareError, PermissionDeniedError, *INDI_ERRORS) as stop_error:
                logger.warning("Could not send %s to %s: %s", property_name, device_name, stop_error)

    def stop_hand_move(self, device_name: str) -> None:
        """End a hand move on both axes; tracking goes on.

        Parameters
        ----------
        device_name : `str`
            The mount.
        """
        self._stop_switches(device_name, (("TELESCOPE_MOTION_NS", None), ("TELESCOPE_MOTION_WE", None)))

    def stop_all_motion(self, device_name: str) -> None:
        """End every motion of a mount and turn its tracking off.

        Tracking is turned off last, because an abort alone puts some mounts
        back to tracking.

        Parameters
        ----------
        device_name : `str`
            The mount.
        """
        self.stop_hand_move(device_name)
        self._stop_switches(
            device_name, (("TELESCOPE_ABORT_MOTION", "ABORT"), ("TELESCOPE_TRACK_STATE", "TRACK_OFF"))
        )

    def turn_tracking_on(self, device_name: str, asked: int) -> None:
        """Let a mount follow the sky, if the motion gate allows it.

        Parameters
        ----------
        device_name : `str`
            The mount.
        asked : `int`
            When it was asked for. A later stop cancels it.
        """
        try:
            self.send_values(device_name, "TELESCOPE_TRACK_STATE", {"TRACK_ON": True}, asked)
        except (AstrometricsError, *INDI_ERRORS) as error:
            logger.warning("%s could not be set to track again: %s", device_name, error)

    def _readings(self) -> PropertyReadings | None:
        """Return where device reports are kept.

        Returns
        -------
        readings : `PropertyReadings` or `None`
            `None` while the client is being built or torn down.
        """
        gate = vars(self).get("motion_gate")
        return gate.readings if gate is not None else None

    def newDevice(self, device: PyIndi.BaseDevice) -> None:
        """Handle a new INDI device.

        No-op hook; override in a subclass to react to a device
        appearing on the server.
        """
        pass

    def removeDevice(self, device: PyIndi.BaseDevice) -> None:
        """Handle a removed INDI device.

        The motion gate forgets what it reported. Extend it in a subclass to
        react to a device leaving the server.
        """
        readings = self._readings()
        if readings is None or device is None:
            return
        try:
            readings.forget(device.getDeviceName())
        except INDI_ERRORS as name_error:
            logger.debug("Failed to query device name on removeDevice: %s", name_error)

    def newProperty(self, property: PyIndi.Property) -> None:
        """Handle an INDI property being created.

        Keeps its first values for the motion gate. Value *changes* to an
        existing property arrive through `updateProperty` instead.
        """
        readings = self._readings()
        if readings is not None:
            readings.record(property)

    def removeProperty(self, property: PyIndi.Property) -> None:
        """Handle a removed INDI property.

        The motion gate forgets it: a mount that was disconnected has no
        known position.
        """
        readings = self._readings()
        if readings is not None:
            readings.forget(property.getDeviceName(), property.getName())

    def updateProperty(self, property: PyIndi.Property) -> None:
        """Route an updated INDI property to its per-type callback.

        Casts the generic property into the specific type its callback
        expects and calls that callback, so a subclass can override
        `newNumber` (or the switch/text/light equivalents) and have it
        fire on a 2.x client library. This is the compatibility
        dispatcher the pyindi-client migration guide describes.

        Parameters
        ----------
        property : `PyIndi.Property`
            The property whose value the server just changed.
        """
        readings = self._readings()
        if readings is not None:
            readings.record(property)
            if self.motion_watch is not None and property.getName() == "EQUATORIAL_EOD_COORD":
                self.motion_watch.notice_position(property.getDeviceName())
                self.motion_gate.notice_position(property.getDeviceName())
        property_type = property.getType()
        if property_type == getattr(PyIndi, "INDI_BLOB", None):
            self._note_picture(property)
            return
        for dispatch_type, callback_name, wrapper_class in _INDI_PROPERTY_TYPE_DISPATCH:
            if property_type == dispatch_type:
                getattr(self, callback_name)(wrapper_class(property))
                return

    def _note_picture(self, property: PyIndi.Property) -> None:
        """Handle a picture a device sent.

        No-op hook; override in a subclass. A camera sends pictures only
        after the client asked for them (``setBLOBMode``).

        Parameters
        ----------
        property : `PyIndi.Property`
            The BLOB property that was updated.
        """

    def newMessage(self, device: PyIndi.BaseDevice, id: int) -> None:
        """Handle a new INDI message.

        No-op hook; override in a subclass to react to a device's log
        messages.
        """
        pass

    def newLight(self, property: PyIndi.Property) -> None:
        """Handle an updated INDI light property.

        No-op hook; override in a subclass. Reached via
        `updateProperty` on a 2.x client library, and called directly by
        PyIndi on a 1.x one.
        """
        pass

    def newNumber(self, property: PyIndi.Property) -> None:
        """Handle an updated INDI number property.

        No-op hook; override in a subclass. Reached via
        `updateProperty` on a 2.x client library, and called directly by
        PyIndi on a 1.x one.
        """
        pass

    def newSwitch(self, property: PyIndi.Property) -> None:
        """Handle an updated INDI switch property.

        No-op hook; override in a subclass. Reached via
        `updateProperty` on a 2.x client library, and called directly by
        PyIndi on a 1.x one.
        """
        pass

    def newText(self, property: PyIndi.Property) -> None:
        """Handle an updated INDI text property.

        No-op hook; override in a subclass. Reached via
        `updateProperty` on a 2.x client library, and called directly by
        PyIndi on a 1.x one.
        """
        pass


class IndiInterface(IndiClient):
    """Connect wayfindinglib to an INDI server."""

    _server_unreachable_logged = False
    """Whether the current run of failed connections was already logged."""

    def _init_runtime_state(self) -> None:
        """Create the plain in-memory state shared by every interface.

        Holds the external pulse and sync queues, polar alignment
        tracking, the exposure countdown and the reconnect flags. It
        opens no connection, so the built-in simulator calls it too.
        Add any new state of this kind here so the two ``__init__``
        methods cannot drift apart.
        """
        # Thread-safe external pulse event queue
        self._external_pulses_lock = threading.Lock()
        self._external_pulses = []
        # How many pictures each camera has sent, to tell a new one.
        self._picture_counts: dict[str, int] = {}
        self._last_pulse_ns: float = 0.0
        self._last_pulse_we: float = 0.0

        # Thread-safe external alignment sync event queue
        self._external_syncs_lock = threading.Lock()
        self._external_syncs: list[dict[str, Any]] = []
        self._sync_mode_active: bool = False
        self._sync_mode_start_time: float | None = None
        self._pre_sync_ra: float | None = None
        self._pre_sync_dec: float | None = None
        # True while the armed sync is this app's own, recorded elsewhere.
        self._sync_is_own = False
        self._own_sync_at = float("-inf")
        self._last_mount_ra: float | None = None
        self._last_mount_dec: float | None = None
        # The target name another program gave last, and where the mount was
        # once at rest after that.
        self._given_target_name: str | None = None
        self._target_position: tuple[float, float] | None = None
        # Polar alignment tracking state
        self._polar_alignment_lock = threading.Lock()
        self._polar_alignment_status: dict[str, Any] = {
            "status": "idle",
            "total_error_arcsec": None,
            "alt_error_arcsec": None,
            "az_error_arcsec": None,
            "pole_ra": None,
            "pole_dec": None,
            "paa_points": [],
            "timestamp": None,
        }
        self._pending_polar_alignment_record: dict[str, Any] | None = None
        # Called when one of the three queues above got something new. It runs
        # on the thread that listens to the devices, so it may only leave a
        # note.
        self.on_external_record: Callable[[], None] | None = None

        # Camera exposure tracking state for countdown clock
        self._exposure_in_progress: bool = False
        self._active_exposure_duration: float | None = None
        self._exposure_start_time: float | None = None
        self._last_exposure_val: float | None = None
        self._exposure_lock = threading.Lock()
        # Clock used for the countdown. Tests replace it with a fake clock.
        self._monotonic_clock = time.monotonic

        # Fresh-client recovery (see `_reconnect`). The worker sets
        # `supports_rebuild` when it can swap in a new client object.
        self.supports_rebuild: bool = False
        self.stale_client: bool = False
        self._connection_loss_reported: bool = False
        self._expected_disconnect: bool = False
        self._has_initialized_defaults = False

        # What the devices reported, the check every command passes, and the
        # watch that stops the mount before it points too low.
        self._send_lock = threading.Lock()
        self._connect_lock = threading.RLock()
        self._server_connected_at = float("-inf")
        self.motion_gate = MotionGate(vars(self).get("config"), PropertyReadings())
        self.motion_watch = MotionWatch(self.motion_gate, self)

    def set_commands_allowed(self, mount: bool, any_device: bool) -> None:
        """Take over what the app may command.

        The library hands this down when the delegation policy changes. When
        the app gives the mount up, a hand move that still runs ends first,
        because the release of the button could not end it any more. Tracking
        and slews go on. When this returns after a change to monitor mode,
        nothing more is sent.

        Parameters
        ----------
        mount : `bool`
            Whether the app has the mount. If not, the motion watch lets go
            and `connect_to_telescope` switches nothing on. Whether another
            command may be given is decided above, where it starts.
        any_device : `bool`
            Whether the app has anything at all. `False` is monitor mode:
            every write to a device is refused.
        """
        # From here on no hand move starts. One that is going out now holds the
        # lock, so the watch knows it when the lock is free.
        with self._send_lock:
            self.has_mount = mount
        # The watch lets go before the writes are refused, and takes over
        # after they are allowed, so it never sends a stop that is refused.
        if self.motion_watch is not None and not mount:
            self._end_hand_moves(self.motion_watch)
            self.motion_watch.set_commands_allowed(False)
        with self._send_lock:
            self.in_monitor_mode = not any_device
        if self.motion_watch is not None and mount:
            self.motion_watch.set_commands_allowed(True)

    def _end_hand_moves(self, watch: MotionWatch) -> None:
        """End each hand move that this client started and that still runs.

        Parameters
        ----------
        watch : `MotionWatch`
            Knows the hand moves. One that could not be ended is logged with
            the name of its mount, and the change goes on.
        """
        for name in watch.hand_moves():
            if self.isServerConnected():
                self.stop_hand_move(name)
                if not watch.hand_move_is_on(name):
                    logger.info("Ended the hand move of %s, because the app gives up the mount.", name)
                    continue
            logger.warning(
                "The hand move of %s could not be ended before the app gave up the mount. It may still "
                "turn: stop it in the program that runs the telescope, or at the mount.",
                name,
            )

    def resume_motion_watch(self, device_names: list[str]) -> None:
        """Follow mounts that a client before this one had set in motion.

        Parameters
        ----------
        device_names : `list` [`str`]
            The mounts.
        """
        if self.motion_watch is not None:
            self.motion_watch.resume(device_names)

    def last_safety_stop(self) -> SafetyStop | None:
        """Return the last stop the motion watch sent.

        Returns
        -------
        stop : `SafetyStop` or `None`
            `None` when it never had to stop the mount.
        """
        return self.motion_watch.last_stop if self.motion_watch is not None else None

    def __init__(self, config: AppConfiguration) -> None:
        """Initialize the interface to an INDI server.

        Parameters
        ----------
        config
            Configuration object providing telescope hostname and
            INDI host/port, injected by the caller.

        """
        super().__init__()
        self.config = config
        # Created first: the client library can call back from its own
        # thread as soon as the object exists, and the callbacks use it.
        self.device_discovery = DeviceDiscovery(self)
        self.sync_configuration()
        self.device_map = {}
        self._init_runtime_state()

        # Modular Controllers
        self.mount_controller = MountController(self)
        self.focuser_controller = FocuserController(self)
        self.filter_wheel_controller = FilterWheelController(self)
        self.camera_controller = CameraController(self)
        self.enclosure_controller = EnclosureController(self)
        self.switch_controller = SwitchController(self)
        self.weather_controller = WeatherController()
        self.connection_manager = ConnectionManager(config.get_indi_host(), config.get_indi_port())

        self._reset_status()
        # self._ensure_connection() is removed to prevent blocking startup.
        # Connection will be established lazily on first use.

    def newDevice(self, device: Any) -> None:
        """Handle a newly announced INDI device.

        Dynamically updates the device map if the device has a valid name.

        Parameters
        ----------
        device : `Any`
            The new INDI device object from the server.
        """
        if not hasattr(self, "deviceMap") or self.deviceMap is None:
            self.deviceMap = {}
        if device is not None:
            try:
                name = device.getDeviceName()
                if name and name.strip():
                    self.deviceMap[name] = device
            except INDI_ERRORS as e:
                logger.debug("Failed to query device name on newDevice: %s", e)

    def removeDevice(self, device: Any) -> None:
        """Handle a removed INDI device.

        Evicts the removed device from the internal device map.

        Parameters
        ----------
        device : `Any`
            The removed INDI device object.
        """
        super().removeDevice(device)
        if hasattr(self, "deviceMap") and self.deviceMap and device is not None:
            try:
                name = device.getDeviceName()
                if name in self.deviceMap:
                    self.deviceMap.pop(name, None)
            except INDI_ERRORS as e:
                logger.debug("Failed to query device name on removeDevice: %s", e)

    def sync_configuration(self) -> None:
        """Read the telescope host and INDI port from the configuration again.

        Points the INDI client at that host and port (``indi_port`` in
        ``[Observatory.Telescope]``, 7624 unless the settings say otherwise).
        It does not reconnect; see `reload_connection` for that.
        """
        self.hostname = self.config.get_telescope_hostname()
        self.setServer(self.hostname, self.config.get_indi_port())
        if hasattr(self, "connection_manager"):
            self.connection_manager.hostname = self.hostname

    def reload_connection(self) -> None:
        """Force a reload of the configuration and reconnection.

        Useful when hostname changes.
        """
        logger.info("Reloading INDI connection...")
        # Force refresh config in the injected object (it might have
        # been updated via API). But usually the config object stays
        # the same, its state changes.
        self.sync_configuration()

        # If we are already connected, we might need to disconnect
        # first if host changed
        if self.isServerConnected():
            current_host = self.getHost()
            known_address = self.connection_manager.known_address.cached_address
            if current_host not in (self.hostname, known_address):
                logger.info("Hostname changed from %s to %s. Reconnecting...", current_host, self.hostname)
                self._expected_disconnect = True
                self.disconnectServer()
                # self.setServer is called in _load_config

                self._reset_status()
                # Allow slight pause?
                time.sleep(0.5)
                self.connect_to_server()
            else:
                logger.debug("Hostname unchanged.")
                # Optional: Verify connection anyway?
                pass
        else:
            # Not connected, try connecting with new config
            self.connect_to_server()

    def connect_to_server(self) -> IndiInterface | None:
        """Connect to an INDI server.

        Returns
        -------
        client : `IndiInterface` or `None`
            This instance if the connection succeeded, `None` if the
            server could not be reached.

        If another program already holds the telescope connection, this
        raises `DeviceInUseError`.
        """
        # A stop or the motion watch may need the connection while another
        # thread is already making it. They wait for that one.
        others_connect = not self._connect_lock.acquire(blocking=False)
        if others_connect:
            self._connect_lock.acquire()
        try:
            if others_connect and self.isServerConnected():
                return self
            return self._open_connection()
        finally:
            self._connect_lock.release()

    def reconnect_for_watch(self) -> bool:
        """Say whether the server is connected, and connect if it is not.

        The motion watch asks this while it follows a mount. In a worker
        process the owner swaps in a new client instead (`RebuildingSession`).

        Returns
        -------
        is_connected : `bool`
            Whether the server is connected now.
        """
        if self.isServerConnected():
            return True
        if not self.supports_rebuild:
            try:
                self.connect_to_server_if_due()
            except AstrometricsError as refusal:
                logger.debug("The motion watch could not connect: %s", refusal)
        return self.isServerConnected()

    def _open_connection(self) -> IndiInterface | None:
        """Do the work of `connect_to_server`, for one thread at a time.

        Returns
        -------
        client : `IndiInterface` or `None`
            As for `connect_to_server`.
        """
        # One program at a time connects to the telescope. The lock is held
        # until this process exits.
        hold_hardware("indi", self.config)
        # If we are not connected, try to sync config in case
        # hostname changed
        if not self.isServerConnected():
            self.sync_configuration()

        if not self.connection_manager.is_host_resolvable(self.getHost(), self.getPort()):
            # Skips the client's own connect call, which would wait about five
            # seconds on the name lookup while holding the INDI worker.
            self._note_server_unreachable()
            self._reset_status()
            return None

        # The name, or its last known address while the name lookup fails.
        connect_address = self.connection_manager.connect_address
        if connect_address and connect_address != self.getHost():
            self.setServer(connect_address, self.getPort())

        if not self.connectServer():
            self._note_server_unreachable()
            self._reset_status()
            return None

        self._server_connected_at = time.monotonic()
        if self._server_unreachable_logged:
            self._server_unreachable_logged = False
            logger.info("The indiserver on %s:%s is reachable again.", self.getHost(), self.getPort())

        # Waiting for devices to be discovered
        # Loop for up to 2 seconds to allow devices to show up
        for _ in range(5):  # Reduced from 10 to 5
            if self.getDevices():
                break
            time.sleep(0.2)

        self.deviceMap = {}
        device_list = self.getDevices()
        for device in device_list:
            try:
                name = device.getDeviceName()
                if name and name.strip():
                    self.deviceMap[name] = self.getDevice(name)
            except INDI_ERRORS as e:
                logger.debug("Failed to resolve device name in connect_to_server: %s", e)

        if self._connection_loss_reported and self.deviceMap:
            self._connection_loss_reported = False
            logger.info("INDI connection restored with %d device(s).", len(self.deviceMap))
        return self

    def _ensure_connection(self) -> None:
        """Lazily ensures that we are connected to the INDI server."""
        now = time.time()
        connection_manager = self.connection_manager
        cooldown_elapsed = (
            now - connection_manager.last_connection_attempt
        ) >= connection_manager.connection_cooldown

        if not self.isServerConnected():
            if cooldown_elapsed:
                self._reconnect(now)
        else:
            # Check physical connection to port AND application
            # responsiveness. Simple port check gave false positives.
            # We must attempt to talk to the server. isServerConnected()
            # is re-checked here too: the INDI client runs a background
            # thread that can flip it False concurrently with the
            # responsiveness probe above.
            # One failed handshake is not enough to drop a working connection:
            # only a run of them is (see `MAX_CONSECUTIVE_PROBE_FAILURES`). A
            # lost connection itself shows in `isServerConnected()`.
            self._is_server_responsive()
            server_ok = not connection_manager.probe_failures_exhausted() and self.isServerConnected()
            if not server_ok and cooldown_elapsed:
                self._reconnect(now)

        # Re-check device map population logic
        has_valid_devices = (
            hasattr(self, "deviceMap")
            and bool(self.deviceMap)
            and any(bool(k and str(k).strip()) for k in self.deviceMap)
        )
        if self.isServerConnected() and not has_valid_devices:
            self.device_discovery.refresh_device_map()
            has_valid_devices = (
                hasattr(self, "deviceMap")
                and bool(self.deviceMap)
                and any(bool(k and str(k).strip()) for k in self.deviceMap)
            )
            if not has_valid_devices and cooldown_elapsed:
                self._reconnect(now)

    def _reconnect(self, now: float) -> None:
        """Tear down (if needed) and re-establish the connection.

        Only reconnect() should update
        connection_manager.last_connection_attempt, so that both the
        "not yet connected" and "connected but unresponsive" paths in
        _ensure_connection share one debounce timer.
        """
        self.connection_manager.last_connection_attempt = now
        self.connection_manager.reset_probe_failures()
        if self.supports_rebuild:
            # A client object that lost its server is not trusted to
            # reconnect: after an indiserver restart a reused client kept
            # connecting and being dropped, so the owner builds a new one.
            # Nothing is closed or opened here; the owner does that after
            # this call returns, outside any PyIndi callback.
            self.stale_client = True
            return
        if self.isServerConnected():
            self._expected_disconnect = True
            self.disconnectServer()
        self.deviceMap = {}
        self._reset_status()
        self.connect_to_server()
        self.connection_manager.record_connection_result(self.isServerConnected())

    def connect_to_server_if_due(self) -> None:
        """Try to connect to the INDI server, but only when the wait is over.

        Shares the connection timer with `_ensure_connection`, and records
        whether the attempt worked so the wait grows while the server stays
        down (see `ConnectionManager.record_connection_result`). Callers that
        only want to read, such as the device listing, use this instead of
        connecting on every call: an attempt to a telescope that is switched
        off blocks for seconds.
        """
        if self.connection_manager.can_attempt_reconnect():
            self.connect_to_server()
            self.connection_manager.record_connection_result(self.isServerConnected())

    def _is_server_responsive(self) -> bool:
        """Check if the INDI server is reachable and responsive.

        Sends a handshake and delegates to ConnectionManager
        (drivers/indi/connection_manager.py), which caches the result
        for 5 seconds to prevent blocking frequent status polls.

        Returns
        -------
        responsive : `bool`
            `True` if the server responded to the handshake.
        """
        return self.connection_manager.is_server_responsive()

    def serverDisconnected(self, code: int) -> None:
        """Handle the server-disconnected callback.

        Runs on PyIndi's own thread, so it only logs and resets the status.
        It never connects or disconnects. A loss is logged as a warning once;
        the matching "restored" line is logged by `connect_to_server`.
        """
        if self._expected_disconnect:
            self._expected_disconnect = False
            logger.debug("INDI client closed its own connection (code %s)", code)
        elif not self._connection_loss_reported:
            self._connection_loss_reported = True
            logger.warning("INDI Server connection lost (code %s); will reconnect.", code)
        else:
            logger.debug("INDI Server disconnected again (code %s)", code)
        self._reset_status()
        gate = vars(self).get("motion_gate")
        if gate is not None:
            gate.forget_connection()

    def _note_server_unreachable(self) -> None:
        """Log once, at info level, that the indiserver cannot be reached.

        An offline telescope is a status, not an error, and the connection is
        tried again on every poll, so only the first failure after a working
        connection is logged.
        """
        if not self._server_unreachable_logged:
            self._server_unreachable_logged = True
            logger.info("No indiserver running on %s:%s", self.getHost(), self.getPort())

    def _reset_status(self) -> None:
        """Reset the status dictionary to default/disconnected state."""
        self.status = {
            "CONNECTION_STATUS": "Disconnected",
            "TRACKING_STATUS": "Unknown",
            "RA": "Unknown",
            "DEC": "Unknown",
            "ALTITUDE": "Unknown",
            "AZIMUTH": "Unknown",
            "TEMPERATURE": "-",
            "HUMIDITY": "-",
            "FILTER": "Unknown",
            "CAMERA_TEMPERATURE": "-",
            # Not "Idle": a network drop in the middle of an exposure would
            # look like a finished frame to the backend's frame-end detector.
            "CAMERA_STATUS": "Unknown",
            "TARGET_NAME": None,
            "PIER_SIDE": None,
            "PARKED": None,
            "TRACK_MODE": None,
        }

    def read_telescope(self) -> PyIndi.BaseDevice | None:
        """Find the mount and read its state. A read: it sends nothing.

        It opens the connection to the INDI server when there is none, and
        then only listens. A device that is off stays off and shows as
        ``"Disconnected"``. `connect_to_telescope` switches devices on.

        Returns
        -------
        device : `PyIndi.BaseDevice` or `None`
            The telescope device if found, `None` if the server is
            unreachable.
        """
        self._ensure_connection()
        if not self.isServerConnected():
            self.status["CONNECTION_STATUS"] = "Disconnected"
            return None

        device_telescope = self._find_telescope_device()
        connection_status = "Disconnected"
        tracking_status = "Not Tracking"
        telescope_connect = device_telescope.getSwitch("CONNECTION") if device_telescope else None
        if telescope_connect and telescope_connect[0].getState() == PyIndi.ISS_ON:
            # A mount without coordinates is not ready yet: its properties
            # can arrive a moment after it is switched on.
            if device_telescope.getNumber("EQUATORIAL_EOD_COORD") or device_telescope.getNumber(
                "HORIZONTAL_COORD"
            ):
                connection_status = "Connected"
            self.status.update(self._read_mount_switches(device_telescope))
            tracking_status = self._read_tracking_status(device_telescope)

        # Mark defaults initialized without forcibly altering
        # hardware tracking state
        if connection_status == "Connected" and not self._has_initialized_defaults:
            self._has_initialized_defaults = True

        self.status["TRACKING_STATUS"] = tracking_status
        self.status["CONNECTION_STATUS"] = connection_status
        return device_telescope

    def connect_to_telescope(self) -> PyIndi.BaseDevice | None:
        """Switch on every device that is off, and return the mount.

        A command, never part of a read. While another program, such as
        Ekos, has the mount, this only connects to the server and listens.

        Returns
        -------
        device : `PyIndi.BaseDevice` or `None`
            The telescope device if found, `None` if the server is
            unreachable.
        """
        self._ensure_connection()
        may_connect = self.motion_watch is not None and self.motion_watch.commands_allowed
        if may_connect and self.isServerConnected():
            self._wait_for_devices()
            for device_name, device in list(self.deviceMap.items()):
                try:
                    switch = device.getSwitch("CONNECTION")
                    is_off = switch and switch[0].getState() != PyIndi.ISS_ON
                    # Busy: the device is already on its way.
                    if is_off and get_property_state(switch) != PyIndi.IPS_BUSY:
                        self.send_values(device_name, "CONNECTION", {"CONNECT": True})
                except (HardwareError, *INDI_ERRORS) as connect_error:
                    # Best effort: one device does not keep the others off.
                    logger.warning("Could not switch on device '%s': %s", device_name, connect_error)
        return self.read_telescope()

    def _wait_for_devices(self) -> None:
        """Wait, right after a new connection, until the devices are known.

        The server announces them one by one. One that is not known yet would
        be left off. There is no wait on a connection that is older than
        `_DEVICE_ANNOUNCEMENT_SECONDS`.
        """
        deadline = self._server_connected_at + _DEVICE_ANNOUNCEMENT_SECONDS
        known: list[str] = []
        unchanged_since = time.monotonic()
        while time.monotonic() < deadline:
            self.device_discovery.refresh_device_map()
            names = sorted(
                name for name, device in list(self.deviceMap.items()) if device.getSwitch("CONNECTION")
            )
            if names != known or len(names) < len(self.deviceMap):
                known, unchanged_since = names, time.monotonic()
            elif names and time.monotonic() - unchanged_since >= _DEVICES_SETTLED_SECONDS:
                return
            time.sleep(0.05)

    @staticmethod
    def _read_tracking_status(device_telescope: Any) -> str:
        """Decide whether the mount is parked, tracking or idle.

        The order of trust is: the park switch, then the state of the
        coordinates, which is "busy" while the mount is on its way to a
        target (a mount turns tracking off meanwhile), then the track-state
        switch, then (only when the mount has no track-state switch) the
        SkyWatcher ``RASTATUS`` lights.

        Parameters
        ----------
        device_telescope : `PyIndi.BaseDevice`
            The mount device.

        Returns
        -------
        tracking_status : `str`
            ``"Parked"``, ``"Slewing"``, ``"Tracking"`` or ``"Idle"``.
        """

        def element_is_on(switch: Any, element_name: str) -> bool:
            """Tell whether the named element of a switch property is on.

            Returns
            -------
            is_on : `bool`
                `True` when the element exists and is on.
            """
            return any(
                element.getName() == element_name and element.getState() == PyIndi.ISS_ON
                for element in switch or []
            )

        park = device_telescope.getSwitch("TELESCOPE_PARK")
        if element_is_on(park, "PARK"):
            return "Slewing" if park.getState() == PyIndi.IPS_BUSY else "Parked"

        coordinates = device_telescope.getNumber("EQUATORIAL_EOD_COORD")
        if coordinates and coordinates.getState() == PyIndi.IPS_BUSY:
            return "Slewing"

        track_state = device_telescope.getSwitch("TELESCOPE_TRACK_STATE")
        if track_state:
            # The track-state switch is the driver's own statement, so no
            # other property may override it.
            return "Tracking" if element_is_on(track_state, "TRACK_ON") else "Idle"

        # No track-state switch: fall back to the SkyWatcher RASTATUS
        # lights. The Star Adventurer GTi driver shows Ok for true and Busy
        # for false on these lights (seen live: a stopped mount reports
        # RARunning Busy). That convention is not documented in the repo,
        # so only Ok counts as running.
        for light in device_telescope.getLight("RASTATUS") or []:
            if light.getName() == "RARunning" and light.getState() == PyIndi.IPS_OK:
                return "Tracking"
        return "Idle"

    def _read_mount_switches(self, device_telescope: Any) -> dict[str, Any]:
        """Read the mount's pier side, park switch and tracking rate.

        Parameters
        ----------
        device_telescope : `PyIndi.BaseDevice`
            The mount device.

        Returns
        -------
        switches : `dict` [`str`, `Any`]
            ``PIER_SIDE`` (``"EAST"`` or ``"WEST"``), ``PARKED`` (`bool`)
            and ``TRACK_MODE`` (such as ``"SIDEREAL"``). A value is `None`
            when the mount does not report that switch.
        """

        def switched_on(property_name: str) -> list[str] | None:
            """List the element names that are on in one switch property.

            Returns
            -------
            names : `list` [`str`] or `None`
                The names of the elements that are on, or `None` if the
                mount has no such property.
            """
            switch = device_telescope.getSwitch(property_name)
            if not switch:
                return None
            return [element.getName() for element in switch if element.getState() == PyIndi.ISS_ON]

        pier = switched_on("TELESCOPE_PIER_SIDE")
        park = switched_on("TELESCOPE_PARK")
        if park and device_telescope.getSwitch("TELESCOPE_PARK").getState() == PyIndi.IPS_BUSY:
            # On its way there: the switch already stands on "park".
            park = []
        mode = switched_on("TELESCOPE_TRACK_MODE")
        return {
            "PIER_SIDE": pier[0].removeprefix("PIER_") if pier else None,
            "PARKED": ("PARK" in park) if park is not None else None,
            "TRACK_MODE": mode[0].removeprefix("TRACK_") if mode else None,
        }

    def _find_telescope_device(self) -> PyIndi.BaseDevice | None:
        """Heuristic to find the telescope device.

        Returns
        -------
        device : `PyIndi.BaseDevice` or `None`
            The telescope device, or `None` if none is found.
        """
        return self.device_discovery.find_telescope()

    def _find_powerbox_device(self) -> PyIndi.BaseDevice | None:
        """Heuristic to find powerbox.

        Returns
        -------
        device : `PyIndi.BaseDevice` or `None`
            The powerbox device, or `None` if none is found.
        """
        return self.device_discovery.find_powerbox()

    def _find_focuser_device(self) -> PyIndi.BaseDevice | None:
        """Heuristic to find focuser.

        Returns
        -------
        device : `PyIndi.BaseDevice` or `None`
            The focuser device, or `None` if none is found.
        """
        return self.device_discovery.find_focuser()

    def _find_enclosure_device(self) -> PyIndi.BaseDevice | None:
        """Heuristic to find the roll-off-roof/dome device.

        Returns
        -------
        device : `PyIndi.BaseDevice` or `None`
            The enclosure device, or `None` if none is found.
        """
        return self.device_discovery.find_enclosure()

    def get_enclosure_state(self) -> EnclosureState:
        """Return the enclosure's current motion state.

        Returns
        -------
        state : `EnclosureState`
            The current enclosure state (`UNKNOWN` if unavailable).
        """
        return self.enclosure_controller.get_state(self._find_enclosure_device())

    def open_enclosure(self) -> bool:
        """Command the enclosure shutter open.

        Returns
        -------
        success : `bool`
            True if the open command was sent and confirmed.
        """
        return self.enclosure_controller.open(self._find_enclosure_device())

    def close_enclosure(self) -> bool:
        """Command the enclosure shutter closed.

        Returns
        -------
        success : `bool`
            True if the close command was sent and confirmed.
        """
        return self.enclosure_controller.close(self._find_enclosure_device())

    def get_switch_states(self) -> dict[str, bool]:
        """Return the powerbox's `POWER_CONTROL` outlet states.

        Returns
        -------
        states : `dict` [`str`, `bool`]
            Outlet name to on/off state, or empty if unavailable.
        """
        return self.switch_controller.get_switch_states(self._find_powerbox_device())

    def set_switch_state(self, switch_name: str, on: bool) -> bool:
        """Command one powerbox `POWER_CONTROL` outlet on or off.

        Returns
        -------
        success : `bool`
            Whether the command was sent.
        """
        return self.switch_controller.set_switch_state(self._find_powerbox_device(), switch_name, on)

    def get_switch_variable_values(self) -> dict[str, float]:
        """Return the powerbox's `DEW_PWM`/`POWER_SENSORS` element values.

        Returns
        -------
        values : `dict` [`str`, `float`]
            Element name to value, or empty if unavailable.
        """
        return self.switch_controller.get_variable_values(self._find_powerbox_device())

    def set_switch_variable_value(self, name: str, value: float) -> bool:
        """Command one powerbox `DEW_PWM` element to a new duty cycle.

        Returns
        -------
        success : `bool`
            Whether the command was sent.
        """
        return self.switch_controller.set_variable_value(self._find_powerbox_device(), name, value)

    def get_weather_readings(self) -> dict[str, tuple[float, datetime]]:
        """Return the powerbox's `WEATHER_PARAMETERS` as sensor readings.

        Returns
        -------
        readings : `SensorReadings`
            Measurement name to `(value, observed_at)`, or empty if
            unavailable.
        """
        return self.weather_controller.get_readings(self._find_powerbox_device())

    def _find_filterwheel_device(self) -> PyIndi.BaseDevice | None:
        """Heuristic to find filter wheel.

        Returns
        -------
        device : `PyIndi.BaseDevice` or `None`
            The filter wheel device, or `None` if none is found.
        """
        return self.device_discovery.find_filterwheel()

    def get_filter_names(self) -> list[str]:
        """Return the available filter names from the filter wheel.

        Returns
        -------
        names : `list` [`str`]
            The configured filter names, or an empty list if the
            filter wheel is unavailable.
        """
        return self.filter_wheel_controller.get_names(self._find_filterwheel_device())

    def resolve_filter_name(self, filter_name: str) -> str | None:
        """Resolve a target filter name to the device's actual name.

        Uses exact and prefix/fuzzy matches to bridge telescope
        control requests.

        Returns
        -------
        resolved_name : `str` or `None`
            The matching device filter name, or `None` if no match
            was found.
        """
        return self.filter_wheel_controller.resolve_name(self._find_filterwheel_device(), filter_name)

    def _find_guide_camera_device(self) -> PyIndi.BaseDevice | None:
        """Heuristic to find guide camera.

        Returns
        -------
        device : `PyIndi.BaseDevice` or `None`
            The guide camera device, or `None` if none is found.
        """
        return self.device_discovery.find_guide_camera()

    def _refresh_device_map(self) -> None:
        """Refresh the internal device map from the client's list."""
        self.device_discovery.refresh_device_map()

    def _find_device_with_property(self, property_name: str) -> PyIndi.BaseDevice | None:
        """Search connected devices for one with the given property.

        Returns
        -------
        device : `PyIndi.BaseDevice` or `None`
            The matching device object, or `None` if none is found.
        """
        return self.device_discovery.find_device_with_property(property_name)

    def coordinate_dms_to_decimal(self, coordinate: str) -> float:
        """Convert a sexagesimal (D:M:S) coordinate to decimal.

        Returns
        -------
        decimal_value : `float`
            The coordinate expressed in decimal form.
        """
        return coordinate_utils.coordinate_dms_to_decimal(coordinate)

    def coordinate_decimal_to_dms(self, coordinate: float) -> str:
        """Convert a decimal coordinate to sexagesimal (D:M:S).

        Returns
        -------
        dms_value : `str`
            The coordinate expressed in D:M:S form.
        """
        return coordinate_utils.coordinate_decimal_to_dms(coordinate)

    def get_environmentals(self) -> None:
        """Retrieve environmental telemetry from the powerbox/weather.

        Fetches temperature and humidity and updates the status
        dictionary for observatory display.
        """
        if self.status.get("CONNECTION_STATUS") == "Connected":
            powerbox = self._find_powerbox_device()
            if powerbox:
                weather_parameters = powerbox.getNumber("WEATHER_PARAMETERS")
                if weather_parameters and len(weather_parameters) >= 2:
                    self.status["TEMPERATURE"] = f"{weather_parameters[0].value:.1f}°C"
                    self.status["HUMIDITY"] = f"{weather_parameters[1].value:.1f}%"
                    return

        if "TEMPERATURE" not in self.status or self.status["TEMPERATURE"] == "Unknown":
            self.status["TEMPERATURE"] = "-"
        if "HUMIDITY" not in self.status or self.status["HUMIDITY"] == "Unknown":
            self.status["HUMIDITY"] = "-"

    def _refresh_filter_status(self) -> None:
        """Poll the filter wheel for the current slot and update status."""
        if self.status.get("CONNECTION_STATUS") != "Connected":
            return

        # A wheel that is gone or does not answer leaves the filter unknown:
        # the last name it gave may no longer be the one in the beam.
        device = self._find_filterwheel_device()
        current = self.filter_wheel_controller.get_current_filter(device) if device else None
        self.status["FILTER"] = current if current is not None else "Unknown"

    def _refresh_camera_status(self) -> None:
        """Poll the main camera for temperature, exposure, and target."""
        if self.status.get("CONNECTION_STATUS") != "Connected":
            return

        camera = self._find_main_camera_device()
        if not camera:
            return

        # Read camera sensor temperature
        ccd_temp = camera.getNumber("CCD_TEMPERATURE")
        if ccd_temp and len(ccd_temp) > 0:
            self.status["CAMERA_TEMPERATURE"] = f"{ccd_temp[0].value:.1f}°C"

        # Read camera exposure countdown or status
        ccd_exposure = camera.getNumber("CCD_EXPOSURE")
        if ccd_exposure and len(ccd_exposure) > 0:
            val = ccd_exposure[0].value
            state = get_property_state(ccd_exposure)
            if state is None:
                with self._exposure_lock:
                    self.status["CAMERA_STATUS"] = "Unknown"
            else:
                fits_exptime = self._extract_exptime_from_camera(camera)
                self._handle_exposure_update(val, state == PyIndi.IPS_BUSY, fits_exptime)
        else:
            self.status["CAMERA_STATUS"] = "Idle"

        # Inspect camera FITS header for target name if available
        self._extract_target_from_camera(camera)

    def _extract_exptime_from_camera(self, camera: Any) -> float | None:
        """Extract commanded exposure duration from camera FITS_HEADER.

        Parameters
        ----------
        camera : `Any`
            INDI camera device handle.

        Returns
        -------
        exptime : `float` | `None`
            Target exposure seconds if found in header.
        """
        try:
            fits_header = camera.getText("FITS_HEADER")
            if not fits_header:
                return None
            import re

            for i in range(len(fits_header)):
                elem = fits_header[i]
                raw_text = elem.getText() if hasattr(elem, "getText") else getattr(elem, "text", "") or ""
                match = re.search(r"EXPTIME\s*=\s*([\d\.]+)", raw_text, re.IGNORECASE)
                if match:
                    return float(match.group(1))
        except INDI_ERRORS as exptime_err:
            logger.debug("Failed to read EXPTIME from FITS_HEADER: %s", exptime_err)
        return None

    def _handle_exposure_update(self, val: float, is_busy: bool, fits_exptime: float | None = None) -> None:
        """Process camera exposure progress with a clock-based countdown.

        INDI camera drivers report the REMAINING time in
        ``CCD_EXPOSURE_VALUE``.
        Readings can arrive late or out of order, and the poll and the
        ``newNumber`` callback both feed this method. So the countdown is
        driven by a clock and the reported value is used only for two things:

        * Detecting a new frame. A frame starts when the property goes from
          not busy to busy, or when it is busy and the reported value jumps up
          by more than ``max(1 s, half the frame length)``. The jump rule
          catches back-to-back frames (for example from Ekos), where the
          property stays busy between frames. A small rise, such as a stale
          57 s reading followed by 59 s, is not a new frame.
        * Correcting the clock when the camera is clearly ahead of it. If the
          reported value is more than ``_EXPOSURE_CLOCK_TOLERANCE_SECONDS``
          below the clock's remaining time, the clock is moved to match. A
          reported value above the clock is ignored, because a stale reading
          is always too high.

        The frame length is the FITS header EXPTIME when present, otherwise
        the first value seen for the frame. When the countdown reaches 0 while
        the camera is still busy, the status is "Downloading".

        Parameters
        ----------
        val : `float`
            Current remaining exposure time reported by the camera driver.
        is_busy : `bool`
            Whether the camera exposure property state is IPS_BUSY.
        fits_exptime : `float` | `None`, optional
            Target exposure duration extracted from FITS_HEADER.
        """
        with self._exposure_lock:
            if not is_busy:
                self._exposure_in_progress = False
                self._active_exposure_duration = None
                self._exposure_start_time = None
                self._last_exposure_val = None
                self.status["CAMERA_STATUS"] = "Idle"
                return

            now = self._monotonic_clock()
            length = self._active_exposure_duration
            new_frame = not self._exposure_in_progress or length is None or self._exposure_start_time is None
            if not new_frame and self._last_exposure_val is not None:
                jump_threshold = max(1.0, 0.5 * length)
                new_frame = val - self._last_exposure_val > jump_threshold

            if new_frame:
                if fits_exptime is not None and fits_exptime > 0:
                    length = fits_exptime
                elif val > 0:
                    length = val
                else:
                    length = 0.0
                self._exposure_in_progress = True
                self._active_exposure_duration = length
                self._exposure_start_time = now
            self._last_exposure_val = val

            if length is None or self._exposure_start_time is None:
                return
            if val <= 0:
                # The camera says the exposure is over; hold the clock at zero.
                self._exposure_start_time = now - length
            remaining = max(0.0, length - (now - self._exposure_start_time))
            if val > 0 and val < remaining - resolve_parameter(_EXPOSURE_CLOCK_TOLERANCE_SECONDS).value:
                # The camera is ahead of the clock, so move the clock forward.
                self._exposure_start_time = now - (length - val)
                remaining = val

            if remaining > 0:
                self.status["CAMERA_STATUS"] = f"Exposing ({math.ceil(remaining)}s)"
            else:
                self.status["CAMERA_STATUS"] = "Downloading"

    def _give_target_name(self, name: str | None, fresh: bool) -> None:
        """Take a target name another program gave, or clear it.

        Parameters
        ----------
        name : `str` or `None`
            The name; `None`, empty or "unknown" clears it.
        fresh : `bool`
            `True` when the program has just sent it. A header read again by
            a poll is not fresh, so it cannot bring back a name that was
            dropped when the mount moved away.
        """
        name = (name or "").strip("'\" \t\r\n")
        if name.upper() in ("", "UNKNOWN", "-", "NONE"):
            name = None
        if not fresh and name == self._given_target_name:
            return
        self._given_target_name = name
        self._target_position = None
        self.status["TARGET_NAME"] = name

    def _drop_target_left_behind(self, ra_hours: float, dec: float) -> None:
        """Drop the target name once the mount has moved well away from it.

        The position is noted on the first reading after the name was given
        with the mount at rest.

        Parameters
        ----------
        ra_hours, dec : `float`
            Where the mount points now: hours and degrees.
        """
        if not self.status.get("TARGET_NAME"):
            return
        if self._target_position is None:
            self._target_position = (ra_hours, dec)
            return
        given_ra, given_dec = self._target_position
        east_west = ((ra_hours - given_ra + 12.0) % 24.0 - 12.0) * 15.0 * math.cos(math.radians(dec))
        if math.hypot(east_west, dec - given_dec) > TARGET_LEFT_BEHIND_DEG:
            self.status["TARGET_NAME"] = None

    def _extract_target_from_camera(self, camera: Any) -> None:
        """Check camera device properties for celestial target metadata.

        Parameters
        ----------
        camera : `Any`
            INDI camera device handle.
        """
        try:
            fits_header = camera.getText("FITS_HEADER")
            if fits_header:
                self._extract_target_from_text_property(fits_header, fresh=False)
        except INDI_ERRORS as header_error:
            logger.debug("Failed to read camera FITS_HEADER: %s", header_error)

    def _extract_target_from_text_property(self, text_vector: Any, fresh: bool = True) -> None:
        """Extract celestial target name from FITS_HEADER or target text.

        Current INDI cameras send one header keyword at a time, as the
        elements ``KEYWORD_NAME``, ``KEYWORD_VALUE`` and ``KEYWORD_COMMENT``.
        Older ones have an ``OBJECT`` element or a whole header card.

        Parameters
        ----------
        text_vector : `Any`
            INDI text property containing target keywords or headers.
        fresh : `bool`, optional
            See `_give_target_name`.
        """
        try:
            import re

            texts = {}
            for i in range(len(text_vector)):
                elem = text_vector[i]
                name = elem.getName() if hasattr(elem, "getName") else getattr(elem, "name", "")
                raw_text = elem.getText() if hasattr(elem, "getText") else getattr(elem, "text", "") or ""
                texts[name.upper()] = raw_text.strip()

            if "KEYWORD_NAME" in texts:
                if texts["KEYWORD_NAME"].upper() == "OBJECT":
                    self._give_target_name(texts.get("KEYWORD_VALUE"), fresh)
                return

            for name, text in texts.items():
                if not text:
                    continue
                if name in ("OBJECT", "FITS_OBJECT", "TARGET", "TARGET_NAME", "OBJECT_NAME"):
                    self._give_target_name(text, fresh)
                    return
                # FITS header card text match: OBJECT  = 'M31' / Target name
                card_match = re.search(r"OBJECT\s*=\s*['\"]?([^'\"/]+)", text, re.IGNORECASE)
                if card_match:
                    self._give_target_name(card_match.group(1), fresh)
                    return
        except INDI_ERRORS as extract_error:
            logger.debug("Failed to extract target from text property: %s", extract_error)

    def is_mount_slewing(self) -> bool:
        """Say whether the mount is still moving to a position.

        The INDI mount sets the state of its coordinates property
        (``EQUATORIAL_EOD_COORD``) to ``Busy`` while it slews and back to
        ``Ok`` when it arrives.

        Returns
        -------
        slewing : `bool`
            `True` while the coordinates property is ``Busy``. `False` when
            the mount or the property is not there.
        """
        telescope = self.read_telescope()
        if not telescope:
            return False
        coordinates = telescope.getNumber("EQUATORIAL_EOD_COORD")
        return bool(coordinates) and coordinates.getState() == PyIndi.IPS_BUSY

    def get_coordinates(self) -> None:
        """Get the coordinates the telescope is pointing at. A read."""
        telescope = self.read_telescope()

        if self.status.get("CONNECTION_STATUS") == "Connected":
            # Get coordinates and save to status dictionary
            telescope_coordinates = telescope.getNumber("EQUATORIAL_EOD_COORD")
            horizontal_coordinates = telescope.getNumber("HORIZONTAL_COORD")

            place = None
            if telescope_coordinates:
                place = coordinate_utils.equatorial_place(
                    telescope_coordinates[0].value, telescope_coordinates[1].value
                )
                if place is None:
                    self.status["RA"] = self.status["DEC"] = "Unknown"
                else:
                    if telescope_coordinates.getState() != PyIndi.IPS_BUSY:
                        self._drop_target_left_behind(*place)
                    self.status["RA"] = self.coordinate_decimal_to_dms(place[0])
                    self.status["DEC"] = self.coordinate_decimal_to_dms(place[1])

            if horizontal_coordinates and not all(
                math.isfinite(horizontal_coordinates[index].value) for index in (0, 1)
            ):
                self.status["ALTITUDE"] = self.status["AZIMUTH"] = "Unknown"
            elif horizontal_coordinates:
                self.status["ALTITUDE"] = self.coordinate_decimal_to_dms(horizontal_coordinates[0].value)
                self.status["AZIMUTH"] = self.coordinate_decimal_to_dms(horizontal_coordinates[1].value)
            else:
                # If we don't have horizontal coords (e.g. some
                # simulators), calculate them if possible
                try:
                    self._calculate_horizontal_coordinates(telescope, telescope_coordinates)
                except (*INDI_ERRORS, u.UnitsError) as coord_error:
                    logger.warning("Error calculating horizontal coordinates: %s", coord_error)

        if "RA" not in self.status:
            self.status["RA"] = "Unknown"
        if "DEC" not in self.status:
            self.status["DEC"] = "Unknown"
        if "ALTITUDE" not in self.status:
            self.status["ALTITUDE"] = "Unknown"
        if "AZIMUTH" not in self.status:
            self.status["AZIMUTH"] = "Unknown"

    def _calculate_horizontal_coordinates(self, telescope_device: Any, equatorial_coords: Any) -> None:
        """Calculate Alt/Az from RA/Dec, Location, and Time if valid.

        Updates self.status.

        Parameters
        ----------
        telescope_device : `Any`
            INDI device handle for the mount, read for its location.
        equatorial_coords : `Any`
            The mount's ``EQUATORIAL_EOD_COORD`` vector: Right Ascension
            in hours and Declination in degrees, in the current-epoch
            frame (JNow).
        """
        if not equatorial_coords:
            return

        # 1. Get Location
        geographic_coordinates = telescope_device.getNumber("GEOGRAPHIC_COORD")
        if not geographic_coordinates:
            return

        latitude = geographic_coordinates[0].value
        longitude = geographic_coordinates[1].value
        elevation = geographic_coordinates[2].value if len(geographic_coordinates) > 2 else 0

        # 2. Get Time
        # For live status updates, system time is more reliable for
        # coordinate projection than the potentially stale TIME_UTC
        # property from the mount.
        observation_time = Time.now()

        # 3. Calculate
        location = EarthLocation(lat=latitude * u.deg, lon=longitude * u.deg, height=elevation * u.m)
        place = coordinate_utils.equatorial_place(equatorial_coords[0].value, equatorial_coords[1].value)
        if place is None:
            self.status["ALTITUDE"] = self.status["AZIMUTH"] = "Unknown"
            return
        ra, dec = place  # Hours and degrees

        from wayfindinglib.astronomy.coordinate_transforms import compute_altaz, current_epoch_to_icrs

        # INDI gives RA in hours, in the current-epoch frame; compute_altaz
        # takes ICRS degrees.
        icrs_ra_deg, icrs_dec_deg = current_epoch_to_icrs((ra * 15.0) % 360.0, dec, observation_time)
        alt_deg, az_deg = compute_altaz(icrs_ra_deg, icrs_dec_deg, location, observation_time)

        self.status["ALTITUDE"] = self.coordinate_decimal_to_dms(alt_deg)
        self.status["AZIMUTH"] = self.coordinate_decimal_to_dms(az_deg)

    def get_observer_location(self) -> tuple[float, float, float] | None:
        """Retrieve observer geographic coordinates from the telescope.

        Returns
        -------
        Optional[Tuple[float, float, float]]
            (latitude, longitude, elevation) if connected and
            available, else None. INDI counts longitude from 0 to 360 east;
            it is given here from -180 to 180.
        """
        telescope = self._find_telescope_device()
        if not telescope or self.status.get("CONNECTION_STATUS") != "Connected":
            return None

        geographic_coordinates = telescope.getNumber("GEOGRAPHIC_COORD")
        if not geographic_coordinates:
            return None

        latitude = geographic_coordinates[0].value
        longitude = (geographic_coordinates[1].value + 180.0) % 360.0 - 180.0
        elevation = geographic_coordinates[2].value if len(geographic_coordinates) > 2 else 0.0
        return latitude, longitude, elevation

    def get_status(self) -> TelescopeStatus:
        """Get current telescope status. A read: no device is switched on.

        Returns
        -------
        status : `TelescopeStatus`
            The current telescope coordinates, environmentals,
            tracking/connection state, and filter/focuser position.
        """
        # Refresh Data from INDI
        self.get_coordinates()
        self.get_environmentals()
        self._refresh_filter_status()
        self._refresh_camera_status()

        # Check for disconnection signal from get_coordinates (which
        # calls read_telescope -> _ensure_connection). If
        # get_coordinates failed to populate 'RA' properly or
        # connection_status indicates disconnect:
        if self.status.get("CONNECTION_STATUS") == "Disconnected":
            self._reset_status()  # Force full reset to ensure defaults

        return TelescopeStatus(
            ra=self.status.get("RA", "-"),
            dec=self.status.get("DEC", "-"),
            altitude=self.status.get("ALTITUDE", "-"),
            azimuth=self.status.get("AZIMUTH", "-"),
            temperature=self.status.get("TEMPERATURE", "-"),
            humidity=self.status.get("HUMIDITY", "-"),
            connection_status=self.status.get("CONNECTION_STATUS", "Disconnected"),
            tracking_status=self.status.get("TRACKING_STATUS", "Unknown"),
            focuser_position=self.get_focuser_position(),
            filter=self.status.get("FILTER", "Unknown"),
            guiding_history=[],  # observatory.guiding.status(include=["live"]) reports guiding
            camera_temperature=self.status.get("CAMERA_TEMPERATURE", "-"),
            camera_status=self.status.get("CAMERA_STATUS", "Idle"),
            target_name=self.status.get("TARGET_NAME"),
            pier_side=self.status.get("PIER_SIDE"),
            parked=self.status.get("PARKED"),
            track_mode=self.status.get("TRACK_MODE"),
        )

    def set_filterwheel_position(self, filter_name: str) -> bool:
        """Set the active filter by slot number or text name.

        Handles fuzzy matching for standard filters.

        Returns
        -------
        success : `bool`
            `True` if the filter position was set successfully.
        """
        device = self._find_filterwheel_device()
        if not device:
            return False

        success = self.filter_wheel_controller.set_position(device, filter_name)
        if success:
            self.status["FILTER"] = filter_name
        return success

    @contextlib.contextmanager
    def _solar_filter(self, telescope: PyIndi.BaseDevice | None, is_attached: bool) -> Generator[None]:
        """Let one command go near the Sun, when the person said so.

        A confirmation holds after the command only when the command was
        taken, so a refused one never lets a later one through.

        Parameters
        ----------
        telescope : `PyIndi.BaseDevice` or `None`
            The mount.
        is_attached : `bool`
            Whether the person confirmed a solar filter with this command.

        Yields
        ------
        nothing : `None`
            While the command is sent.
        """
        if not is_attached or telescope is None:
            yield
            return
        name = telescope.getDeviceName()
        was_confirmed = self.motion_gate.solar_filter_is_confirmed(name)
        self.motion_gate.confirm_solar_filter(name)
        try:
            yield
        except Exception:
            if not was_confirmed:
                self.motion_gate.withdraw_solar_filter(name)
            raise

    def slew(
        self,
        ra: float,
        dec: float,
        asked: int | None = None,
        *,
        solar_filter: bool = False,
        track_mode: str = "SIDEREAL",
    ) -> bool:
        """Slew the telescope to the given RA/Dec coordinates.

        Parameters
        ----------
        ra, dec : `float`
            Right ascension in hours and declination in degrees, of the date.
        asked : `int`, optional
            When it was asked for. Now when omitted.
        solar_filter : `bool`, optional
            Whether the person confirmed, for this slew, that a solar filter
            is attached (`MotionGate.confirm_solar_filter`).
        track_mode : `str`, optional
            As for `MountDriver.slew`.

        Returns
        -------
        success : `bool`
            `True` if the slew command was accepted.
        """
        asked = asked or asked_at()
        telescope = self.connect_to_telescope()
        with self._solar_filter(telescope, solar_filter):
            return self.mount_controller.slew(telescope, ra, dec, asked, track_mode=track_mode)

    def park(self, asked: int | None = None) -> bool:
        """Park the telescope mount.

        Returns
        -------
        success : `bool`
            `True` if the park command was accepted.
        """
        asked = asked or asked_at()
        return self.mount_controller.park(self.connect_to_telescope(), asked=asked)

    def get_park_state(self) -> str | None:
        """Say how far the last park has come. It sends nothing.

        Returns
        -------
        state : `str` or `None`
            As `MotionGate.park_state`; `None` with no mount.
        """
        name = self.motion_gate.mount_name()
        return None if name is None else self.motion_gate.park_state(name)

    def _telescope_to_stop(self) -> PyIndi.BaseDevice | None:
        """Find the mount for a stop, as fast as possible.

        `connect_to_telescope` first tests the server and connects devices,
        which can take seconds. A stop does not wait for that while there is
        a connection. Right after a new connection the mount needs a moment
        to show up.

        Returns
        -------
        device : `PyIndi.BaseDevice` or `None`
            The mount, `None` when there is none.
        """
        if not self.isServerConnected():
            return self.connect_to_telescope()
        deadline = time.monotonic() + 3.0
        while self.isServerConnected():
            device = self._find_telescope_device()
            if device is not None or time.monotonic() >= deadline:
                return device
            time.sleep(0.1)
        return None

    def abort_motion(self, asked: int | None = None) -> bool:
        """Abort all telescope mount motion immediately.

        Returns
        -------
        success : `bool`
            `True` if the abort command was accepted.
        """
        asked = self._note_stop_request("TELESCOPE_ABORT_MOTION", asked)
        return self.mount_controller.abort(self._telescope_to_stop(), asked)

    def _finish_sync_unmeasured(self) -> None:
        """Record a sync by another program whose error was never read.

        Many mounts, and the INDI telescope simulator, do not report the
        synced position before the program slews again. The sync itself is
        still recorded, so it shows as it happens, with no error values.
        """
        armed, own = self._sync_mode_active, self._sync_is_own
        self._sync_mode_active = False
        self._pre_sync_ra = None
        self._pre_sync_dec = None
        if not armed or own:
            return
        ra_hours, dec = self._last_mount_ra, self._last_mount_dec
        with self._external_syncs_lock:
            self._external_syncs.append({
                "time": time.time(),
                "status": "idle",
                "delta_ra_arcsec": None,
                "delta_dec_arcsec": None,
                "pointing_error_arcsec": None,
                "ra": None if ra_hours is None else (ra_hours * 15.0) % 360.0,
                "dec": dec,
            })
        self._tell_external_record()

    def _tell_external_record(self) -> None:
        """Say that another program's sync, polar run or pulse was queued."""
        if self.on_external_record is not None:
            self.on_external_record()

    def drain_external_syncs(self) -> list[dict[str, Any]]:
        """Drain and return queued external alignment sync events.

        Returns
        -------
        sync_records : `list` [`dict` [`str`, `Any`]]
            List of detected plate-solve sync events containing
            pointing error offsets and target coordinates.
        """
        with self._external_syncs_lock:
            sync_records = list(self._external_syncs)
            self._external_syncs.clear()
        return sync_records

    def drain_polar_alignment(self) -> dict[str, Any] | None:
        """Drain and return newly detected polar alignment record, if any.

        Returns
        -------
        record : `dict` [`str`, `Any`] | `None`
            Latest polar alignment telemetry record for persistence, or
            `None` if no new measurement occurred.
        """
        with self._polar_alignment_lock:
            record = self._pending_polar_alignment_record
            self._pending_polar_alignment_record = None
        return record

    def get_polar_alignment_status(self) -> dict[str, Any]:
        """Return the current polar alignment status and metrics.

        Returns
        -------
        status : `dict` [`str`, `Any`]
            Dictionary containing polar error, alt/az offsets, and pole coords.
        """
        with self._polar_alignment_lock:
            data = dict(self._polar_alignment_status)
        return {
            "status": data.get("status", "idle"),
            "totalErrorArcsec": data.get("total_error_arcsec"),
            "altErrorArcsec": data.get("alt_error_arcsec"),
            "azErrorArcsec": data.get("az_error_arcsec"),
            "poleRa": data.get("pole_ra"),
            "poleDec": data.get("pole_dec"),
            "paaPoints": data.get("paa_points", []),
            "timestamp": data.get("timestamp"),
        }

    def _can_handle_callbacks(self) -> bool:
        """Tell whether this interface still takes property updates.

        The client library calls back from its own thread, so an update can
        arrive after the interface was closed (see `close_callbacks`), or
        while Python is deleting the object. Python removes the object's
        attributes before the client library's own clean-up runs, and that
        clean-up can still send one last update.

        Returns
        -------
        ready : `bool`
            `False` once the interface has been closed, or when its runtime
            state (see `_init_runtime_state`) does not exist (yet or any more).
        """
        state = vars(self)
        return "_exposure_lock" in state and not state.get("_callbacks_closed", False)

    def close_callbacks(self) -> None:
        """Ignore every property update from now on.

        Call this before dropping the interface, so updates still in flight
        from the client library's thread do no work.
        """
        self._callbacks_closed = True
        if self.motion_watch is not None:
            self.motion_watch.close()

    def close_session(self) -> None:
        """Close the connection for good, before the interface is dropped.

        Without this, a program can hang when it ends. Python then deletes
        the client while its listening thread still delivers an update: the
        deletion waits for the thread, and the thread waits for Python.
        Closing is best effort, so a failure is logged and not raised.
        """
        try:
            self._expected_disconnect = True
            self.close_callbacks()
            self.disconnectServer()
        except INDI_ERRORS as close_error:
            logger.debug("Closing the INDI client failed: %s", close_error)

    def newSwitch(self, switch_vector: Any) -> None:
        """Handle a switch property update from the INDI server.

        Passively observes mount coordinate sync mode changes commanded by
        external programs such as KStars or Ekos.

        Parameters
        ----------
        switch_vector : `Any`
            Updated INDI switch property from the server.
        """
        if not self._can_handle_callbacks():
            return
        try:
            property_name = switch_vector.getName()
            if property_name == "ON_COORD_SET":
                import time

                for switch_item in switch_vector:
                    name = switch_item.getName()
                    state = switch_item.getState()
                    if name == "SYNC" and state == PyIndi.ISS_ON:
                        self._sync_mode_active = True
                        self._sync_mode_start_time = time.time()
                        self._pre_sync_ra = self._last_mount_ra
                        self._pre_sync_dec = self._last_mount_dec
                        self._sync_is_own = time.monotonic() - self._own_sync_at < OWN_SYNC_SECONDS
                    elif name in ("TRACK", "SLEW") and state == PyIndi.ISS_ON:
                        # A slew follows: the readings now show the motion, so
                        # the error can no longer be measured.
                        self._finish_sync_unmeasured()
        except INDI_ERRORS as switch_error:
            logger.debug("Error checking external switch property: %s", switch_error)

    def newNumber(self, number_vector: Any) -> None:
        """Handle a number property update from the INDI server.

        Passively intercepts timed guide pulse commands and mount coordinate
        syncs sent by external clients like KStars/Ekos/PHD2.

        Parameters
        ----------
        number_vector : `Any`
            Updated INDI number property from the server.
        """
        if not self._can_handle_callbacks():
            return
        try:
            property_name = number_vector.getName()
            if property_name in ("TELESCOPE_TIMED_GUIDE_NS", "TELESCOPE_TIMED_GUIDE_WE"):
                pulse_north = 0.0
                pulse_south = 0.0
                pulse_west = 0.0
                pulse_east = 0.0

                for guide_element in number_vector:
                    element_name = guide_element.getName()
                    pulse_value = guide_element.getValue()
                    if element_name == "TIMED_GUIDE_N":
                        pulse_north = pulse_value
                    elif element_name == "TIMED_GUIDE_S":
                        pulse_south = pulse_value
                    elif element_name == "TIMED_GUIDE_W":
                        pulse_west = pulse_value
                    elif element_name == "TIMED_GUIDE_E":
                        pulse_east = pulse_value

                # Filter driver countdown decrements: only record new
                # commanding pulses; ignore decrements until 0.
                if property_name == "TELESCOPE_TIMED_GUIDE_NS":
                    current_ns = (
                        pulse_north if pulse_north > 0 else (-pulse_south if pulse_south > 0 else 0.0)
                    )
                    last_ns = getattr(self, "_last_pulse_ns", 0.0)
                    is_new_pulse = abs(current_ns) > 0 and (
                        abs(current_ns) > abs(last_ns) or abs(last_ns) < 1e-3
                    )
                    self._last_pulse_ns = current_ns
                    if not is_new_pulse:
                        return
                elif property_name == "TELESCOPE_TIMED_GUIDE_WE":
                    current_we = pulse_west if pulse_west > 0 else (-pulse_east if pulse_east > 0 else 0.0)
                    last_we = getattr(self, "_last_pulse_we", 0.0)
                    is_new_pulse = abs(current_we) > 0 and (
                        abs(current_we) > abs(last_we) or abs(last_we) < 1e-3
                    )
                    self._last_pulse_we = current_we
                    if not is_new_pulse:
                        return

                if pulse_north > 0 or pulse_south > 0 or pulse_west > 0 or pulse_east > 0:
                    import time

                    # Dict keys below are a data contract with
                    # wayfindinglib.drivers.guide_pulses (read by the
                    # guiding drivers) -- do not rename them.
                    with self._external_pulses_lock:
                        self._external_pulses.append({
                            "time": time.time(),
                            "pulse_n": pulse_north,
                            "pulse_s": pulse_south,
                            "pulse_w": pulse_west,
                            "pulse_e": pulse_east,
                        })
                    self._tell_external_record()

            elif property_name in ("EQUATORIAL_EOD_COORD", "EQUATORIAL_COORD"):
                import math
                import time

                ra_val = None
                dec_val = None
                for coord_element in number_vector:
                    coord_name = coord_element.getName()
                    if coord_name == "RA":
                        ra_val = coord_element.getValue()
                    elif coord_name == "DEC":
                        dec_val = coord_element.getValue()

                place = None
                if ra_val is not None and dec_val is not None:
                    place = coordinate_utils.equatorial_place(ra_val, dec_val)
                if place is not None:
                    ra_val, dec_val = place
                    # Expire stale sync mode if no plate-solve sync arrived
                    # within 15 seconds
                    if (
                        self._sync_mode_active
                        and self._sync_mode_start_time is not None
                        and time.time() - self._sync_mode_start_time > 15.0
                    ):
                        self._finish_sync_unmeasured()

                    if self._sync_mode_active:
                        base_ra = self._pre_sync_ra if self._pre_sync_ra is not None else self._last_mount_ra
                        base_dec = (
                            self._pre_sync_dec if self._pre_sync_dec is not None else self._last_mount_dec
                        )

                        if base_ra is not None and base_dec is not None:
                            d_ra_hours = (ra_val - base_ra + 12.0) % 24.0 - 12.0
                            dec_rad = math.radians(dec_val)
                            delta_ra_arcsec = d_ra_hours * 15.0 * 3600.0 * math.cos(dec_rad)
                            delta_dec_arcsec = (dec_val - base_dec) * 3600.0

                            pointing_error = math.hypot(delta_ra_arcsec, delta_dec_arcsec)

                            # Ignore mount tracking loop heartbeat echoes and
                            # minor jitter (error < 2.0 arcsec or stationary
                            # Dec with negligible RA). Legitimate plate solves
                            # correct slewing errors (> 3-5 arcsec). Keep
                            # _sync_mode_active = True so we wait for actual
                            # plate-solved coordinates rather than consuming a
                            # sub-tick tracking update.
                            is_tracking_jitter = abs(delta_dec_arcsec) < 1e-4 and abs(delta_ra_arcsec) < 2.0
                            if pointing_error < 2.0 or is_tracking_jitter:
                                return

                            if pointing_error < 36000.0:
                                status = "aligned" if pointing_error <= 120.0 else "warning"
                                ra_deg = (ra_val * 15.0) % 360.0 if ra_val is not None else None
                                with self._external_syncs_lock:
                                    self._external_syncs.append({
                                        "time": time.time(),
                                        "status": status,
                                        "delta_ra_arcsec": round(delta_ra_arcsec, 2),
                                        "delta_dec_arcsec": round(delta_dec_arcsec, 2),
                                        "pointing_error_arcsec": round(pointing_error, 2),
                                        "ra": ra_deg,
                                        "dec": dec_val,
                                    })
                                self._tell_external_record()
                                if abs(dec_val) > 65.0 and ra_deg is not None:
                                    with self._polar_alignment_lock:
                                        pts = self._polar_alignment_status.get("paa_points", [])
                                        if not any(
                                            abs(p.get("ra", 0) - ra_deg) < 0.01
                                            and abs(p.get("dec", 0) - dec_val) < 0.01
                                            for p in pts
                                        ):
                                            pts.append({"ra": ra_deg, "dec": dec_val, "time": time.time()})
                                            self._polar_alignment_status["paa_points"] = pts[-5:]
                            self._sync_mode_active = False
                            self._pre_sync_ra = None
                            self._pre_sync_dec = None

                    self._last_mount_ra = ra_val
                    self._last_mount_dec = dec_val

            elif property_name in ("ALIGNPOINT", "POLAR_ALIGNMENT_POINT"):
                import time

                ra_val = None
                dec_val = None
                for elem in number_vector:
                    ename = elem.getName()
                    if ename in ("ALIGNPOINT_CELESTIAL_RA", "RA", "CELESTIAL_RA"):
                        ra_val = elem.getValue()
                    elif ename in ("ALIGNPOINT_CELESTIAL_DE", "DEC", "DE", "CELESTIAL_DEC"):
                        dec_val = elem.getValue()

                if ra_val is not None and dec_val is not None:
                    # In INDI, RA is reported in hours (0..24); convert
                    # to decimal degrees (0..360).
                    ra_deg = (ra_val * 15.0) % 360.0
                    with self._polar_alignment_lock:
                        pts = self._polar_alignment_status.get("paa_points", [])
                        if not any(
                            abs(p.get("ra", 0) - ra_deg) < 0.01 and abs(p.get("dec", 0) - dec_val) < 0.01
                            for p in pts
                        ):
                            pts.append({
                                "ra": round(ra_deg, 4),
                                "dec": round(dec_val, 4),
                                "time": time.time(),
                            })
                            self._polar_alignment_status["paa_points"] = pts[-5:]

            elif property_name == "SYNCPOLARALIGN":
                import math
                import time

                alt_err = None
                az_err = None
                for elem in number_vector:
                    ename = elem.getName()
                    if ename in ("SYNCPOLARALIGN_ALT", "ALT", "ALTITUDE"):
                        alt_err = elem.getValue()
                    elif ename in ("SYNCPOLARALIGN_AZ", "AZ", "AZIMUTH"):
                        az_err = elem.getValue()

                # The mount reports "not a number" while its own estimate of
                # the pole has no solution, for example after one sync. That
                # is no measurement, so the last one stays.
                is_measured = all(math.isfinite(error) for error in (alt_err, az_err) if error is not None)
                if is_measured and (alt_err is not None or az_err is not None):
                    alt_val = alt_err or 0.0
                    az_val = az_err or 0.0
                    total_err = math.hypot(alt_val, az_val)
                    status = "aligned" if total_err <= 60.0 else "warning"
                    current_dec = self._last_mount_dec if self._last_mount_dec is not None else 90.0
                    pole_dec = (
                        90.0 - (total_err / 3600.0) if current_dec >= 0 else -90.0 + (total_err / 3600.0)
                    )
                    pole_record = {
                        "status": status,
                        "total_error_arcsec": round(total_err, 2),
                        "alt_error_arcsec": round(alt_val, 2),
                        "az_error_arcsec": round(az_val, 2),
                        "pole_ra": self._last_mount_ra,
                        "pole_dec": round(pole_dec, 5),
                        "paa_points": list(self._polar_alignment_status.get("paa_points", [])),
                        "timestamp": time.time(),
                    }
                    with self._polar_alignment_lock:
                        self._polar_alignment_status = dict(pole_record)
                        self._pending_polar_alignment_record = dict(pole_record)
                    self._tell_external_record()

            elif property_name == "CCD_EXPOSURE":
                if len(number_vector) > 0:
                    val = number_vector[0].getValue()
                    state = get_property_state(number_vector)
                    if state is None:
                        with self._exposure_lock:
                            self.status["CAMERA_STATUS"] = "Unknown"
                    else:
                        camera = self._find_main_camera_device()
                        fits_exptime = self._extract_exptime_from_camera(camera) if camera else None
                        self._handle_exposure_update(val, state == PyIndi.IPS_BUSY, fits_exptime)

        except Exception:
            # PyIndi calls this from its own thread. An error that escaped
            # into the C++ library would stop the client, so every error is
            # logged here with its traceback and the update is dropped.
            logger.exception("Error handling property update in newNumber")

    def newText(self, text_vector: Any) -> None:
        """Handle a text property update from the INDI server.

        Passively intercepts FITS header keywords (such as OBJECT) and
        target info sent by external capture software (e.g. KStars/Ekos).

        Parameters
        ----------
        text_vector : `Any`
            Updated INDI text property from the server.
        """
        if not self._can_handle_callbacks():
            return
        try:
            property_name = text_vector.getName()
            if property_name in ("FITS_HEADER", "OBJECT_INFO", "TARGET_NAME", "OBJECT_NAME"):
                self._extract_target_from_text_property(text_vector)
        except INDI_ERRORS as text_error:
            logger.debug("Error checking external text property: %s", text_error)

    def get_device_names(self) -> list[str]:
        """List the names of the INDI devices the client knows about.

        Callers outside this process (the INDI worker proxy) use this instead
        of reading `deviceMap`: the map's values are PyIndi device objects,
        which cannot be sent between processes, but the names can.

        Returns
        -------
        device_names : `list` [`str`]
            The device names, from the device map when it has any, otherwise
            from the server's device list. Empty when there are none.
        """
        device_map = getattr(self, "deviceMap", None)
        if device_map:
            return [name for name in device_map if name and str(name).strip()]
        names = []
        for device in self.getDevices() or []:
            try:
                name = device.getDeviceName()
            except INDI_ERRORS as error:
                logger.debug("Failed to read an INDI device name: %s", error)
                continue
            if name and name.strip():
                names.append(name)
        return names

    def get_device_properties(self, device_name: str) -> dict[str, Any]:
        """Retrieve all properties for a device in a structured format.

        Returns
        -------
        properties : `dict`
            Mapping of property name to a dict describing its label,
            group, permission, type, state, and elements. Empty if
            the server is disconnected or the device is unknown.
        """
        if not self.isServerConnected():
            return {}

        device = self.deviceMap.get(device_name)
        if not device:
            return {}

        result = {}
        # getProperties() might return a list of property objects
        for property_item in device.getProperties():
            try:
                property_name = property_item.getName()
                property_type = property_item.getType()

                property_info = {
                    "name": property_name,
                    "label": (
                        property_item.getLabel() if hasattr(property_item, "getLabel") else property_name
                    ),
                    "group": (
                        property_item.getGroupName() if hasattr(property_item, "getGroupName") else "Main"
                    ),
                    "perm": (
                        "ro"
                        if (
                            hasattr(property_item, "getPermission")
                            and property_item.getPermission() == PyIndi.IP_RO
                        )
                        else "rw"
                    ),
                    "state": property_state_name(get_property_state(property_item)),
                }

                # Extract elements based on type
                elements = {}
                try:
                    if property_type == PyIndi.INDI_NUMBER:
                        property_info["type"] = "Number"
                        vector = device.getNumber(property_name)
                        if vector:
                            for i in range(len(vector)):
                                elements[vector[i].name] = vector[i].value
                    elif property_type == PyIndi.INDI_SWITCH:
                        property_info["type"] = "Switch"
                        vector = device.getSwitch(property_name)
                        if vector:
                            for i in range(len(vector)):
                                elements[vector[i].name] = "On" if vector[i].s == PyIndi.ISS_ON else "Off"
                    elif property_type == PyIndi.INDI_TEXT:
                        property_info["type"] = "Text"
                        vector = device.getText(property_name)
                        if vector:
                            for i in range(len(vector)):
                                elements[vector[i].name] = vector[i].text
                    elif property_type == PyIndi.INDI_LIGHT:
                        property_info["type"] = "Light"
                        vector = device.getLight(property_name)
                        if vector:
                            for i in range(len(vector)):
                                elements[vector[i].name] = property_state_name(vector[i].s)
                except INDI_ERRORS as element_error:
                    property_info["error"] = str(element_error)

                property_info["elements"] = elements
                result[property_name] = property_info
            except INDI_ERRORS as property_error:
                logger.warning("Error processing property: %s", property_error)

        return result

    def set_property(
        self,
        device_name: str,
        property_name: str,
        element_name: str,
        value: float | str | bool,
        asked: int | None = None,
    ) -> bool:
        """Set a specific element of an INDI property.

        Returns
        -------
        success : `bool`
            `True` if the element was found and the update was sent.
        """
        device = self.deviceMap.get(device_name)
        if not device:
            return False

        target_property = device.getProperty(property_name)
        if not target_property:
            return False

        vector = typed_property(target_property)
        if vector is None or element_name not in read_elements(vector):
            return False
        new_value: float | bool | str = str(value)
        try:
            if vector.getType() == PyIndi.INDI_NUMBER:
                new_value = float(value)
            elif vector.getType() == PyIndi.INDI_SWITCH:
                new_value = str(value).lower() in ("on", "true", "1")
            self.send_values(device_name, property_name, {element_name: new_value}, asked)
        except INDI_ERRORS as property_error:
            logger.warning("Error setting property %s: %s", property_name, property_error)
            return False
        return True

    def _enforce_default_tracking_off(self, telescope_device: PyIndi.BaseDevice) -> None:
        """Force tracking OFF.

        Does not call connect_to_telescope to avoid recursion.
        Best-effort: this runs automatically on first connection, so
        a failure here must not break the connection/status flow that
        called it.
        """
        try:
            self.mount_controller.set_tracking(telescope_device, False)
        except INDI_ERRORS as tracking_error:
            logger.warning("Error enforcing default tracking: %s", tracking_error)

    def unpark(self, asked: int | None = None) -> bool:
        """Unparks the telescope.

        Returns
        -------
        success : `bool`
            `True` if the unpark command was accepted.
        """
        asked = asked or asked_at()
        telescope = self.connect_to_telescope()
        if not telescope or self.status.get("CONNECTION_STATUS") != "Connected":
            return False
        return self.mount_controller.unpark(telescope, asked=asked)

    def set_tracking(self, enabled: bool, asked: int | None = None) -> bool:
        """Set the tracking state.

        Returns
        -------
        success : `bool`
            `True` if the tracking command was accepted.
        """
        if not enabled:
            asked = self._note_stop_request("TELESCOPE_TRACK_STATE", asked)
            return self.mount_controller.set_tracking(self._telescope_to_stop(), False, asked=asked)
        asked = asked or asked_at()
        telescope = self.connect_to_telescope()
        if not telescope or self.status.get("CONNECTION_STATUS") != "Connected":
            return False
        return self.mount_controller.set_tracking(telescope, enabled, asked=asked)

    def follow_the_stars(self, asked: int | None = None) -> bool:
        """Set the pace of tracking to that of the stars.

        Returns
        -------
        success : `bool`
            As for `MountDriver.follow_the_stars`.
        """
        asked = asked or asked_at()
        telescope = self.connect_to_telescope()
        if not telescope or self.status.get("CONNECTION_STATUS") != "Connected":
            return False
        return self.mount_controller.set_track_mode(telescope, "SIDEREAL", asked)

    def set_slew_rate(self, rate_index: int) -> bool:
        """Set the manual-slew rate.

        Returns
        -------
        success : `bool`
            `True` if the slew-rate command was accepted.
        """
        telescope = self.connect_to_telescope()
        if not telescope or self.status.get("CONNECTION_STATUS") != "Connected":
            return False
        return self.mount_controller.set_slew_rate(telescope, rate_index)

    def _set_coord_mode(self, telescope_device: PyIndi.BaseDevice, mode: str = "TRACK") -> bool:
        """Set the ON_COORD_SET switch (TRACK / SLEW / SYNC).

        mode: 'TRACK', 'SLEW', 'SYNC'

        Returns
        -------
        success : `bool`
            `True` if the coordinate mode switch was set.
        """
        return self.mount_controller._set_coord_mode(telescope_device, mode)

    def sync_coordinates(self, ra: float, dec: float) -> bool:
        """Sync the telescope to the specified coordinates.

        Uses ON_COORD_SET = SYNC.

        Returns
        -------
        success : `bool`
            `True` if the sync command was accepted.
        """
        telescope = self.connect_to_telescope()
        if not telescope:
            return False
        self._own_sync_at = time.monotonic()
        return self.mount_controller.sync_coordinates(telescope, ra, dec)

    def get_focuser_position(self) -> int:
        """Get the current focuser absolute position.

        Returns
        -------
        position : `int`
            The absolute focuser position, or ``0`` if no focuser
            device is found.
        """
        device = self._find_focuser_device()
        if not device:
            return 0
        return self.focuser_controller.get_position(device)

    def focus_move(self, steps: int) -> bool:
        """Move the focuser.

        Positive or Negative steps. If device supports
        REL_FOCUS_POSITION, use that. Else if ABS_FOCUS_POSITION,
        read + add. Else if FOCUS_MOTION (in/out) + FOCUS_TIMER?
        (Simulators often use REL or ABS).

        Returns
        -------
        success : `bool`
            `True` if the focuser move command was accepted.
        """
        device = self._find_focuser_device()
        if not device:
            return False
        return self.focuser_controller.move_relative(device, steps)

    def pulse_guide(self, direction: str, duration_ms: float) -> bool:
        """Send a pulse guide command to the telescope/mount.

        direction: 'N', 'S', 'W', 'E' duration_ms: Duration in milliseconds

        Returns
        -------
        success : `bool`
            `True` if the pulse guide command was accepted.
        """
        device = self.connect_to_telescope()
        if not device:
            return False
        return self.camera_controller.pulse_guide(device, direction, duration_ms)

    def drain_external_pulses(self) -> list[dict]:
        """Return and clear guide pulses issued by an external commander.

        Detects timed guide pulses sent to the mount by something other
        than this process (e.g. KStars/Ekos or PHD2 driving the mount
        directly) so a passive observer can still see guiding activity
        without having issued the pulses itself.

        Returns
        -------
        pulses : `list` [`dict`]
            Each entry has ``"time"``, ``"pulse_n"``, ``"pulse_s"``,
            ``"pulse_w"``, and ``"pulse_e"`` keys -- this shape is a
            data contract with `wayfindinglib.drivers.guide_pulses`,
            which the guiding drivers use; do not rename these keys.
        """
        with self._external_pulses_lock:
            pulses = list(self._external_pulses)
            self._external_pulses.clear()
        return pulses

    def guide_expose(self, exposure_s: float, gain: float | None = None) -> bool:
        """Take an exposure with the guide camera.

        Starts the exposure and returns without waiting for the image.

        Returns
        -------
        result
            The exposure result (blob/data) from the guide camera
            controller, whatever form it returns for the current
            exposure state.
        """
        device = self._find_guide_camera_device()
        return self.camera_controller.expose(device, exposure_s, gain=gain)

    def get_guide_camera_gain(self) -> float | None:
        """Read the gain the guide camera reports. A read: nothing is sent.

        Returns
        -------
        gain : `float` or `None`
            From ``CCD_GAIN``, or from the ``Gain`` element of
            ``CCD_CONTROLS`` (ZWO and similar drivers). `None` when there is
            no guide camera or it reports no gain.
        """
        if self.status.get("CONNECTION_STATUS") != "Connected":
            return None
        device = self._find_guide_camera_device()
        if not device:
            return None
        return self._read_gain(device)

    @staticmethod
    def _read_gain(device: PyIndi.BaseDevice) -> float | None:
        """Read the gain a camera reports.

        Parameters
        ----------
        device : `PyIndi.BaseDevice`
            The camera.

        Returns
        -------
        gain : `float` or `None`
            `None` when it reports none.
        """
        for property_name in ("CCD_GAIN", "CCD_CONTROLS"):
            values = device.getNumber(property_name)
            if not values:
                continue
            for element in values:
                if element.getName().upper() == "GAIN":
                    return float(element.getValue())
        return None

    def _note_picture(self, property: PyIndi.Property) -> None:
        """Count a picture a camera sent.

        Parameters
        ----------
        property : `PyIndi.Property`
            The BLOB property that was updated.
        """
        name = property.getDeviceName()
        self._picture_counts[name] = self._picture_counts.get(name, 0) + 1

    def _guide_camera_of_its_own(self) -> PyIndi.BaseDevice | None:
        """Find the guide camera, unless it may be the main camera.

        With one camera alone, the search for a guide camera gives that
        camera. It counts as the guide camera only when its name says so.

        Returns
        -------
        device : `PyIndi.BaseDevice` or `None`
            The guide camera, or `None`.
        """
        guide = self._find_guide_camera_device()
        if guide is None:
            return None
        main = self._find_main_camera_device()
        name = guide.getDeviceName()
        if main is not None and main.getDeviceName() == name and "guide" not in name.lower():
            return None
        return guide

    def read_guide_camera_setup(self) -> dict[str, Any] | None:
        """Read how the guide camera is set, before a picture. Sends nothing.

        It opens the connection to the INDI server when there is none. No
        device is switched on.

        Returns
        -------
        setup : `dict` or `None`
            ``device``, ``is_main_camera``, ``upload_to_client``, ``is_busy``,
            ``is_streaming``, ``repeats_exposures`` and ``gain``. `None`
            without a connected camera.
        """
        self._ensure_connection()
        if not self.isServerConnected():
            return None
        device = self._find_guide_camera_device()
        if device is None:
            return None

        def is_on(property_name: str, element_name: str) -> bool:
            """Tell whether one switch element is on.

            Returns
            -------
            is_on : `bool`
                `False` when the camera has no such element.
            """
            return any(
                element.getName() == element_name and element.getState() == PyIndi.ISS_ON
                for element in device.getSwitch(property_name) or []
            )

        exposure = device.getNumber("CCD_EXPOSURE")
        return {
            "device": device.getDeviceName(),
            "is_main_camera": self._guide_camera_of_its_own() is None,
            "upload_to_client": is_on("UPLOAD_MODE", "UPLOAD_CLIENT"),
            "is_busy": bool(exposure) and get_property_state(exposure) == PyIndi.IPS_BUSY,
            "is_streaming": is_on("CCD_VIDEO_STREAM", "STREAM_ON"),
            "repeats_exposures": is_on("CCD_FAST_TOGGLE", "INDI_ENABLED"),
            "gain": self._read_gain(device),
        }

    def set_guide_pictures(self, enabled: bool) -> bool:
        """Have the guide camera send its pictures to this computer, or stop.

        This is INDI's ``enableBLOB``, a setting of this connection, not of
        the camera. It is only ever set for the guide camera's ``CCD1``.

        Parameters
        ----------
        enabled : `bool`
            `True` to receive pictures.

        Returns
        -------
        success : `bool`
            `False` without a guide camera of its own.
        """
        device = self._guide_camera_of_its_own()
        if device is None:
            return False
        mode = PyIndi.B_ALSO if enabled else PyIndi.B_NEVER
        self.setBLOBMode(mode, device.getDeviceName(), "CCD1")
        return True

    def count_guide_pictures(self) -> int:
        """Count the pictures the guide camera has sent to this connection.

        Returns
        -------
        count : `int`
            0 without a guide camera.
        """
        device = self._guide_camera_of_its_own()
        return 0 if device is None else self._picture_counts.get(device.getDeviceName(), 0)

    def set_guide_gain(self, gain: float) -> None:
        """Set the guide camera's gain.

        Parameters
        ----------
        gain : `float`
            In the camera's own numbers.

        Raises
        ------
        HardwareError
            If there is no guide camera, or it takes no gain.
        """
        device = self._guide_camera_of_its_own()
        if device is None:
            raise HardwareError("No guide camera is connected.")
        self.camera_controller.set_gain(device, gain)

    def get_guide_image(self) -> bytes | None:
        """Retrieve the last image frame from the guide camera, as raw bytes.

        Returns
        -------
        data : `bytes` or `None`
            The last guide camera frame's raw data (usually a FITS file in
            memory), as returned by the camera controller, or `None` if
            there is no guide camera or no frame yet.
        """
        device = self._find_guide_camera_device()
        return self.camera_controller.get_last_image(device)

    def get_main_image(self) -> bytes | None:
        """Retrieve the last image frame from the main camera, as raw bytes.

        Returns
        -------
        data : `bytes` or `None`
            The last main camera frame's raw data (usually a FITS file in
            memory), or `None` if there is no main camera or no frame yet.
        """
        return self.camera_controller.get_last_image(self._find_main_camera_device())

    def _find_main_camera_device(self) -> PyIndi.BaseDevice | None:
        """Heuristic to find the main imaging camera.

        Returns
        -------
        device : `PyIndi.BaseDevice` or `None`
            The main camera device, or `None` if none is found.
        """
        # Absent only while the object is being built or torn down.
        discovery = vars(self).get("device_discovery")
        return discovery.find_main_camera() if discovery is not None else None

    def capture_image(self, exposure_s: float) -> bool:
        """Take an exposure with the main camera.

        Returns
        -------
        result
            The exposure result from the camera controller.
        """
        device = self._find_main_camera_device()
        return self.camera_controller.expose(device, exposure_s)

    def abort_main_exposure(self) -> bool:
        """Cancel the exposure the main camera is taking.

        Returns
        -------
        success : `bool`
            `True` if the abort command was sent, `False` if there is no
            main camera or it cannot abort.
        """
        device = self._find_main_camera_device()
        return self.camera_controller.abort(device)

    def abort_guide_exposure(self) -> bool:
        """Cancel the exposure the guide camera is taking.

        Returns
        -------
        success : `bool`
            `True` if the abort command was sent, `False` if there is no
            guide camera or it cannot abort.
        """
        device = self._find_guide_camera_device()
        return self.camera_controller.abort(device)

    def move(self, direction: str, start: bool = True, asked: int | None = None) -> bool:
        """Start or stops manual movement in a direction.

        direction: 'N', 'S', 'E', 'W', 'NW', 'NE', 'SW', 'SE' or 'STOP'

        Returns
        -------
        success : `bool`
            `True` if the move command was accepted.
        """
        is_stop = not start or direction.strip().upper() == "STOP"
        if is_stop:
            asked = self._note_stop_request("TELESCOPE_MOTION_NS", asked)
        asked = asked or asked_at()
        device = self._telescope_to_stop() if is_stop else self.connect_to_telescope()
        if not device:
            return False
        return self.mount_controller.move(device, direction, start, asked)
