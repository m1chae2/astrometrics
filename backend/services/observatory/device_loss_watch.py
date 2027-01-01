"""Purpose: Notice equipment that drops out while it is in use.

Description: A camera, mount, filter wheel or focuser can lose its connection
during a night, for example when a cable comes loose. Nothing connects it
again by itself, and the night goes wrong until somebody presses Connect.
`DeviceLossWatch` is fed with each polled telescope status. It reads the
devices only while something runs: a session, a picture or the guiding. A
device that was connected then, and is not at two readings in a row, raises
one "disconnected" alert. The alert is taken down when the device is connected
again.

Nothing is raised at start-up, while nothing runs, for a device that was
disconnected in the app, while a session ends and closes the telescope down,
or when the telescope computer or its INDI server (the program that talks to
the devices) does not answer, which the status already says.

Guiding and pictures stop when their camera drops out, so a drop still counts
for a short time after the last of them.

When the camera that guides takes guiding with it, the alert is told the way
"Guiding lost" is, with the camera's words: the same kind and the same id, so
the desktop app and the phone treat it as they treat lost guiding, and there
is one alert. PHD2's own warning that it lost the device is left out from the
first reading without it (`DeviceLossWatch.guider_losses`).

What was seen is kept in memory only. Only the background loop reads and
changes it. A request of an app is put in a queue, so it never waits for a
reading of the devices.
"""

import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from backend.services.infrastructure.system_status_service import SystemAlert
from backend.services.observatory.guiding_loss_watch import (
    READING_MAX_AGE_SECONDS,
    is_taking_picture,
    newest_reading,
)

ACTIVITY_GRACE_SECONDS = 60.0
"""Seconds after the last picture or guide reading that a drop still counts.

The drop itself can end both, and two readings of the devices are a few polls
apart. 60 s is the age at which a guide reading no longer shows that guiding
runs.
"""

RELEASE_WAIT_SECONDS = 30.0
"""Seconds a Disconnect pressed in the app has to take effect. After that it is
taken to have failed, so that a later drop of the device is told."""

_TELESCOPE_FLAG, _CAMERA_FLAG, _FOCUSER_FLAG, _WHEEL_FLAG = 1, 2, 8, 16
"""The bits of INDI's ``DRIVER_INTERFACE``, which says what a device is."""

_GUIDING_STATES = ("guiding", "settling", "calibrating")


@dataclass(frozen=True)
class _Device:
    """A device of the equipment in use."""

    words: str
    """What it is, such as ``"guide camera"``."""
    guides: bool
    """Whether it is the camera that guides."""


@dataclass
class _Loss:
    """A device that dropped out."""

    device: _Device
    since: float
    """When it was first seen gone, in Unix seconds."""
    last_seen_at: float
    """When it was last seen connected."""
    guiding_id: str | None = None
    """The id of "Guiding lost" when this drop is told as that."""


@dataclass
class _Release:
    """A Disconnect pressed in the app."""

    asked_at: float
    took_effect: bool = False


def _kind(properties: dict[str, Any]) -> str | None:
    """Say what a device is, from what it tells about itself.

    Parameters
    ----------
    properties : `dict`
        The device's INDI settings.

    Returns
    -------
    kind : `str` or `None`
        ``"mount"``, ``"camera"``, ``"filter wheel"`` or ``"focuser"``, or
        `None` for anything else.
    """
    try:
        flags = int(properties["DRIVER_INFO"]["elements"]["DRIVER_INTERFACE"])
    except KeyError, TypeError, ValueError:
        flags = 0
    if flags & _TELESCOPE_FLAG or "EQUATORIAL_EOD_COORD" in properties:
        return "mount"
    if flags & _CAMERA_FLAG or "CCD_EXPOSURE" in properties:
        return "camera"
    if flags & _WHEEL_FLAG or "FILTER_SLOT" in properties:
        return "filter wheel"
    if flags & _FOCUSER_FLAG or "ABS_FOCUS_POSITION" in properties or "REL_FOCUS_POSITION" in properties:
        return "focuser"
    return None


def _link(properties: dict[str, Any]) -> bool | None:
    """Say whether a device is connected.

    Parameters
    ----------
    properties : `dict`
        The device's INDI settings.

    Returns
    -------
    is_connected : `bool` or `None`
        `None` while a connect is under way or has just failed, which says
        neither.
    """
    switch = properties.get("CONNECTION") or {}
    if (switch.get("elements") or {}).get("CONNECT") != "On":
        return False
    return None if switch.get("state") in ("Busy", "Alert") else True


def is_off_equipment(properties: dict[str, Any]) -> bool:
    """Say whether this is a piece of the equipment whose connection is off.

    Parameters
    ----------
    properties : `dict`
        The device's INDI settings.

    Returns
    -------
    is_off : `bool`
        `True` for a mount, camera, filter wheel or focuser that says it is
        not connected.
    """
    switch = properties.get("CONNECTION") or {}
    return (switch.get("elements") or {}).get("CONNECT") == "Off" and _kind(properties) is not None


def _is_working(status: dict[str, Any], now: float) -> bool:
    """Say whether a picture is being taken or guiding runs.

    Parameters
    ----------
    status : `dict`
        The polled telescope status.
    now : `float`
        The time now, in Unix seconds.

    Returns
    -------
    is_working : `bool`
        `True` while the equipment is in use.
    """
    if is_taking_picture(status.get("camera_status")) or status.get("guiding_state") in _GUIDING_STATES:
        return True
    reading = newest_reading(status.get("guiding_history"))
    return reading is not None and now - reading <= READING_MAX_AGE_SECONDS


def _connection_write(method: str, params: dict[str, Any]) -> tuple[str, bool] | None:
    """Read a request that connects or disconnects one device.

    Parameters
    ----------
    method : `str`
        The RPC method.
    params : `dict`
        Its parameters, not yet checked.

    Returns
    -------
    write : `tuple` or `None`
        The device, and `True` to connect it or `False` to disconnect it.
        `None` for any other request.
    """
    if method == "library:call":
        is_write = params.get("path") == "observatory.equipment.set_device_property"
        if params.get("library") != "wayfinder" or not is_write:
            return None
        placed = params.get("args") or []
        named = params.get("kwargs") or {}
        values = {**dict(zip(("device", "name", "value"), placed, strict=False)), **named}
    elif method == "telescope:set_indi_property":
        values = params
    else:
        return None
    element = values.get("element")
    if values.get("name") != "CONNECTION" or element not in ("CONNECT", "DISCONNECT"):
        return None
    is_on = str(values.get("value", "On")).casefold() in ("on", "true", "1")
    if element == "DISCONNECT":
        return (str(values.get("device")), False) if is_on else None
    return str(values.get("device")), is_on


class DeviceLossWatch:
    """Follow the polled status and keep the "disconnected" alerts.

    The background loop feeds it (through `TelescopeService.poll`), and the
    requests of the apps tell it what was disconnected on purpose.
    """

    def __init__(
        self, camera_role: Callable[[str], tuple[str, bool]], clock: Callable[[], float] = time.time
    ) -> None:
        """Start with nothing seen.

        Parameters
        ----------
        camera_role : callable
            Given a camera's device name, gives the words for it, such as
            ``"guide camera"``, and whether it is the camera that guides.
        clock : callable, optional
            Unix time in seconds, the clock of the guide readings.
        """
        self._camera_role = camera_role
        self._clock = clock
        # Connects and disconnects asked for, not yet taken in: the device,
        # whether it is a connect, and when.
        self._commands: deque[tuple[str, bool, float]] = deque()
        # Devices seen connected while something runs, by device name.
        self._in_use: dict[str, _Device] = {}
        # Gone at one reading, and gone at two.
        self._suspects: dict[str, _Loss] = {}
        self._alerts: dict[str, _Loss] = {}
        self._released: dict[str, _Release] = {}
        # When the devices were last read.
        self._read_at = 0.0
        self._last_working: float | None = None
        self._was_in_session = False
        self._was_parked = False

    def note_command(self, method: str, params: dict[str, Any]) -> None:
        """Note a Connect or Disconnect that an app asked for.

        A device disconnected on purpose raises nothing. This only queues the
        request and returns at once.

        Parameters
        ----------
        method : `str`
            The RPC method about to run.
        params : `dict`
            Its parameters.
        """
        write = _connection_write(method, params)
        if write is not None:
            self._commands.append((*write, self._clock()))

    def _take_commands(self) -> None:
        """Take in the connects and disconnects asked for since last time."""
        while self._commands:
            name, connect, asked_at = self._commands.popleft()
            if connect:
                self._released.pop(name, None)
                continue
            self._released[name] = _Release(asked_at=asked_at)
            self._in_use.pop(name, None)
            self._suspects.pop(name, None)
            self._alerts.pop(name, None)

    def observe(
        self,
        status: dict[str, Any],
        phase: str | None,
        read_devices: Callable[[], dict[str, dict[str, Any]] | None],
    ) -> None:
        """Take in one polled telescope status.

        Parameters
        ----------
        status : `dict`
            ``camera_status``, ``tracking_status``, ``guiding_state`` and
            ``guiding_history``, as `TelescopeService.get_status` gives them.
        phase : `str` or `None`
            Where the session stands (`TargetImagingExecutor.night_phase`):
            ``"running"``, ``"paused"``, ``"closing"`` while it shuts the
            telescope down, ``"offline"``, or `None` without a session.
        read_devices : callable
            Gives each device's INDI settings, or `None` when they cannot be
            read. It is only called while there is a reason to.
        """
        now = self._clock()
        self._take_commands()
        is_active = self._note_activity(status, phase, now)
        if not is_active:
            self._in_use.clear()
            if not (self._suspects or self._alerts):
                return
        devices = read_devices()
        if not devices or not any(devices.values()):
            # The telescope computer or INDI is out of reach, which the status
            # says. What connects afterward is counted afresh.
            self._in_use.clear()
            self._suspects.clear()
            return
        self._judge(devices, is_active, now)

    def _note_activity(self, status: dict[str, Any], phase: str | None, now: float) -> bool:
        """Say whether something runs, and forget what a closing down ends.

        Parameters
        ----------
        status : `dict`
            The polled telescope status.
        phase : `str` or `None`
            Where the session stands.
        now : `float`
            The time now.

        Returns
        -------
        is_active : `bool`
            Whether a device that drops out now is to be told.
        """
        is_parked = status.get("tracking_status") == "Parked"
        just_parked = is_parked and not self._was_parked
        self._was_parked = is_parked
        has_ended = False
        # Out of reach says nothing of the session.
        if phase != "offline":
            has_ended = self._was_in_session and phase not in ("running", "paused")
            self._was_in_session = phase in ("running", "paused")
        if phase == "closing" or has_ended or (just_parked and phase != "running"):
            self._last_working = None
            self._in_use.clear()
        if phase == "closing":
            return False
        if _is_working(status, now):
            self._last_working = now
        is_recent = self._last_working is not None and now - self._last_working <= ACTIVITY_GRACE_SECONDS
        return phase == "running" or is_recent

    def _judge(self, devices: dict[str, dict[str, Any]], is_active: bool, now: float) -> None:
        """Compare one reading of the devices with what was in use.

        Parameters
        ----------
        devices : `dict`
            Each device's INDI settings.
        is_active : `bool`
            Whether something runs.
        now : `float`
            The time now.
        """
        links = {name: _link(properties) for name, properties in devices.items()}
        for name, release in list(self._released.items()):
            if links.get(name, False) is False:
                release.took_effect = True
            elif release.took_effect or now - release.asked_at > RELEASE_WAIT_SECONDS:
                del self._released[name]
        for name, link in links.items():
            if link:
                self._suspects.pop(name, None)
                self._alerts.pop(name, None)
        # A device that is not listed any more is gone too.
        for name in list(self._suspects):
            if links.get(name, False) is False:
                self._alerts[name] = self._suspects.pop(name)
        for name, device in list(self._in_use.items()):
            if links.get(name, False) is False:
                self._suspects[name] = _Loss(device, now, last_seen_at=self._read_at)
                del self._in_use[name]
        self._read_at = now
        if not is_active:
            return
        for name, link in links.items():
            if not link or name in self._released or name in self._in_use:
                continue
            kind = _kind(devices[name])
            if kind == "camera":
                self._in_use[name] = _Device(*self._camera_role(name))
            elif kind is not None:
                self._in_use[name] = _Device(kind, guides=False)

    def tell_as_guiding_lost(self, take: Callable[[float, float], str | None]) -> None:
        """Tell a lost guiding camera as "Guiding lost", when guiding went too.

        Parameters
        ----------
        take : callable
            `GuidingLossWatch.camera_lost`.
        """
        for loss in self._alerts.values():
            if loss.device.guides and loss.guiding_id is None:
                loss.guiding_id = take(loss.last_seen_at, loss.since)

    def is_mount_lost(self) -> bool:
        """Say whether the mount is told as dropped out.

        Returns
        -------
        is_lost : `bool`
            Until it is back.
        """
        return any(loss.device.words == "mount" for loss in self._alerts.values())

    def guider_losses(self) -> set[str]:
        """Say which losses of the guider's equipment this watch will tell.

        PHD2 says that it lost its camera or the mount as soon as they are
        gone, one reading before this watch tells it. Without this the loss
        would be told twice, one alert after the other.

        Returns
        -------
        codes : `set` [`str`]
            ``camera_lost`` and ``mount_lost``, the codes of PHD2's warnings,
            for a device that was gone at the last reading. A device that is
            still connected, so that only PHD2 lost it, is none.
        """
        gone = [loss.device for loss in (*self._suspects.values(), *self._alerts.values())]
        codes = {"camera_lost"} if any(device.guides for device in gone) else set()
        return codes | ({"mount_lost"} if any(device.words == "mount" for device in gone) else set())

    def alerts(self) -> list[dict[str, str]]:
        """Give the alerts that are raised now.

        Returns
        -------
        alerts : `list` of `dict`
            The fields of `SystemAlert`, one for each device that is gone.
        """
        lost = sorted(self._alerts.items(), key=lambda item: (item[1].since, item[0]))
        return [
            SystemAlert(
                id=loss.guiding_id or f"device_lost:{name}:{int(loss.since)}",
                kind="guiding_lost" if loss.guiding_id else "device_lost",
                message=(
                    f"The {loss.device.words} is disconnected. "
                    "Check its cable, then connect it in the Observatory Manager."
                ),
                since=datetime.fromtimestamp(loss.since, UTC).isoformat(),
            ).model_dump()
            for name, loss in lost
        ]
