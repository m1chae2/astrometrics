"""Purpose: Connect the telescope's devices, and PHD2 after them.

Description: KStars starts by itself on the telescope computer, but the
devices connect only when someone presses Start in Ekos.
`connect_after_start` does that, and then connects PHD2's camera and mount.
It only connects. It sends no slew, no unpark, no park, no tracking, no
cooling, no picture and no guiding. It writes the mount's park state to the
log, so that a change by the connecting can be seen.

The telescope computer has no kept clock, and Ekos gives the mount the time.
So nothing is connected while that clock differs from this computer's.

It acts once for each start of KStars, which it knows by the id of the
desktop's D-Bus and the name that D-Bus gave KStars. Once the devices were
connected, by this app or by hand, a later disconnect is never undone. It
sends nothing while a night runs or is being started, or while the app may
not command the telescope. A try that fails is made again after a longer
pause, a few times in all.

A device that drops out later, for example with a loose cable, is left alone
until you connect it (`set_device_property`). PHD2 loses its equipment with
the guide camera or the mount and does not take it back by itself, so a
Connect of either has PHD2 connect its equipment again, once both are there.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from astrometricslib.exceptions import AstrometricsError, ConflictError, ExternalServiceError, HardwareError
from wayfindinglib.data_access.ekos_start_record import EkosStartRecord, read_record, write_record
from wayfindinglib.drivers.ekos.dbus_client import Call, DBusTransport
from wayfindinglib.models.policy.delegation import ObservatoryCapability
from wayfindinglib.observation.execution import ekos_session
from wayfindinglib.observation.execution.night_darks import held_darks
from wayfindinglib.observation.execution.night_reading import (
    CONNECTED,
    EKOS,
    KSTARS,
    MOUNT,
    NightReading,
    is_open,
    look,
    reach_guider,
    read_property,
    transport_for,
)
from wayfindinglib.observatory.control import hardware_operations, observing_run
from wayfindinglib.shared.camera_profiles import find_camera

if TYPE_CHECKING:
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = ["connect_after_start", "set_device_property"]

logger = logging.getLogger(__name__)

_TRIES = 4
"""Tries in all for one start of KStars."""

_FIRST_PAUSE_SECONDS = 30.0
"""The pause after the first failed try. Each later one is twice as long, so
the last try comes three and a half minutes of pauses after the first."""

_CLOCK_DIFFERENCE_SECONDS = 5.0
"""How far the telescope computer's clock may be from this computer's. The
reading is rounded down to a whole second, which this leaves room for."""

_IDLE = 0
"""Ekos's number for an Ekos that was not started."""

_DEVICE_WAIT_SECONDS = 10.0
"""The longest wait for a camera or a mount that was asked to connect. It takes
a few seconds."""

_DEVICE_FAILED_SECONDS = 2.0
"""After this long, a connect that INDI marks as failed has failed. Earlier it
may still show how an older try ended."""

_DEVICE_POLL_SECONDS = 0.25
"""The pause between two looks at a device that is connecting."""

_GUIDER_CONNECT_SECONDS = 15.0
"""The longest wait for PHD2 to connect its equipment after a Connect. Someone
waits for that button, so it is far shorter than PHD2's own limit."""

_GUIDER_REFUSED = (
    "The {part} is connected, but PHD2 did not connect to it. Check PHD2 on the telescope computer."
)

_TELESCOPE_BIT = 1
_CAMERA_BIT = 2
"""The bits of INDI's ``DRIVER_INTERFACE`` that say a device is a mount or a
camera. It is there also while the device is disconnected."""

_PARK_STATES = {1: "parked", 2: "parking", 3: "unparking", 4: "not parked", 5: "in error"}
"""Ekos's numbers for the mount's park state, and the words for the log."""

_BUS = ("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus")
"""The part of D-Bus that knows which programs are open."""

_DEVICES_FAILED = "The telescope's devices did not connect."
_CLOCK_WRONG = "The telescope computer's clock is wrong, so its devices were not connected."
_GUIDER_FAILED = "PHD2's camera and mount did not connect."


def connect_after_start(context: ControlContext, *, on_connecting: Callable[[], None] | None = None) -> None:
    """Connect the devices and PHD2, once for each start of KStars.

    Call it as often as you like. Most calls find that there is nothing to do.
    Without Ekos, or with KStars closed, it does nothing.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the policy, the configuration and the transport.
    on_connecting : callable, optional
        Called when a try begins, which can take a minute or more.

    Notes
    -----
    Raises `ExternalServiceError` when the telescope computer cannot be
    reached. Raises `HardwareError`, to be shown as a status, after a try that
    failed and at each later call until the devices are connected. Its
    ``details`` hold ``part`` (``"devices"``, ``"clock"`` or ``"guider"``),
    ``missing`` (the names that did not connect, when known) and ``gave_up``.
    Raises `OSError` when what it does cannot be noted, and sends nothing then.
    """
    transport = transport_for(context)
    if transport is None or context.night_session.ekos_lock.locked() or not is_open(transport):
        return
    say = on_connecting or (lambda: None)
    folder = context.config.get_data_path()
    record = read_record(folder, _kstars_start(transport))
    if record.devices_done and not record.guider_wanted:
        return
    if transport.run([read_property(EKOS, "indiStatus")])[0].value == CONNECTED:
        if not record.devices_done:
            record.devices_done = True
            # PHD2 follows only after a connect of the app's own. Devices that
            # were connected without one are left as they are.
            record.guider_wanted = record.started
            write_record(folder, record)
            if record.started:
                _log_park_state(transport)
    elif record.devices_done:
        # Disconnected since: that is never undone.
        return
    else:
        _connect_devices(context, transport, folder, record, say)
    if record.devices_done and record.guider_wanted:
        _connect_guider(context, transport, folder, record, say)


def _kstars_start(transport: DBusTransport) -> str:
    """Name the present start of KStars.

    D-Bus gives each open program a name that it never gives again, and has an
    id of its own that changes when the computer starts.

    Returns
    -------
    start : `str`
        The id of the bus and the name of KStars on it.

    Raises
    ------
    ExternalServiceError
        If the telescope computer does not say.
    """
    replies = transport.run([Call(*_BUS, "GetId"), Call(*_BUS, "GetNameOwner", "s", (KSTARS,))])
    if not all(reply.ok and reply.value for reply in replies):
        raise ExternalServiceError("The telescope computer did not say what runs on it.", report="status")
    return f"{replies[0].value} {replies[1].value}"


def _may(context: ControlContext, *capabilities: ObservatoryCapability) -> bool:
    """Say whether the app may command all of these.

    Returns
    -------
    may : `bool`
        `False` in Safe Mode and in monitor mode.
    """
    policy = context.delegation_policy()
    return all(map(policy.is_authoritative, capabilities))


def _is_busy(context: ControlContext, transport: DBusTransport, night: NightReading) -> bool:
    """Say whether something is at work that a connect must not get into.

    Returns
    -------
    is_busy : `bool`
        `True` while a night runs or is being started or stopped, while darks
        wait, and while the app focuses or takes pictures.
    """
    memory = context.night_session
    if memory.connecting or memory.darks_starting or memory.ending or memory.dither_sending:
        return True
    if memory.focus_lock.locked() or context.capture_runs.is_running():
        return True
    return night.is_active or held_darks(context, transport) is not None


def _pause_s(tries: int) -> float:
    """Give the pause after a try.

    Returns
    -------
    pause_s : `float`
        In seconds, twice as long after each try.
    """
    return _FIRST_PAUSE_SECONDS * 2 ** (tries - 1)


def _as_status(part: str, missing: list[str], gave_up: bool) -> dict[str, Any]:
    """Give what makes an error of a failed connect a status.

    Returns
    -------
    arguments : `dict`
        For `HardwareError`: the facts, and that it is shown as a status and
        never as an error.
    """
    details = {"part": part, "missing": missing, "gave_up": gave_up}
    return {"details": details, "report": "status", "log_level": "INFO"}


def _clock_difference_s(transport: DBusTransport) -> float:
    """Say how far the telescope computer's clock is from this computer's.

    Returns
    -------
    difference_s : `float`
        In seconds. The time that the reading took is not counted.
    """
    before = time.time()
    there = transport.read_clock()
    after = time.time()
    return max(before - there, there - after, 0.0)


def _log_park_state(transport: DBusTransport) -> None:
    """Write the mount's park state to the log, as it is after connecting.

    Nothing is sent to the mount.
    """
    try:
        number = transport.run([read_property(MOUNT, "parkStatus")])[0].value
    except (AstrometricsError, OSError) as error:
        logger.info("The mount's park state could not be read after connecting: %s", error)
        return
    logger.info(
        "Park state of the mount after connecting: %s (Ekos number %s).",
        _PARK_STATES.get(number, "unknown"),
        number,
    )


def _ekos_status(transport: DBusTransport) -> int:
    """Read what Ekos says of itself.

    Returns
    -------
    status : `int`
        Ekos's number; idle before Ekos was made.
    """
    value = transport.run([read_property(EKOS, "ekosStatus")])[0].value
    return value if isinstance(value, int) else _IDLE


def _ekos_log(transport: DBusTransport) -> list[str]:
    """Read what Ekos wrote, newest first.

    Returns
    -------
    lines : `list` [`str`]
        Empty when it cannot be read.
    """
    value = transport.run([read_property(EKOS, "logText")])[0].value
    return [str(line) for line in value] if isinstance(value, list) else []


def _missing(context: ControlContext, transport: DBusTransport, lines_before: int) -> list[str]:
    """Name the devices that did not connect, as far as it can be told.

    Ekos names a device that it never got in its log, after "Unable to
    establish". One that is there and switched off shows over INDI.

    Returns
    -------
    names : `list` [`str`]
        Empty when neither says.
    """
    names: list[str] = []
    try:
        log = _ekos_log(transport)
        # Newest first, so the lines of this try are at the top.
        for entry in log[: max(len(log) - lines_before, 0)]:
            if "Unable to" in entry and "establish" in entry:
                names += [line[1:].strip() for line in entry.splitlines() if line.startswith("+ ")]
        diagnostics = context.indi_diagnostics
        if diagnostics is not None:
            for name in diagnostics.get_devices():
                switch = diagnostics.get_properties(name).get("CONNECTION")
                if switch and switch["elements"].get("CONNECT") != "On":
                    names.append(name)
    except (AstrometricsError, OSError) as error:
        logger.debug("The missing devices could not be named: %s", error)
    return list(dict.fromkeys(names))


def _connect_devices(
    context: ControlContext,
    transport: DBusTransport,
    folder: Path,
    record: EkosStartRecord,
    on_connecting: Callable[[], None],
) -> None:
    """Make one try to open Ekos and connect its devices, when one is due.

    Raises
    ------
    HardwareError
        As `connect_after_start`.
    """
    if record.left_alone or not _may(context, *observing_run.RUN_CAPABILITIES):
        return
    night = look(transport)
    if _is_busy(context, transport, night):
        return
    status = _ekos_status(transport)
    if not record.started and status != _IDLE:
        # Someone pressed Start in Ekos: theirs to see through.
        return
    if record.started and status == _IDLE and record.status_after_try not in (None, _IDLE):
        # Someone pressed Stop in Ekos after a try of the app.
        record.left_alone = True
        write_record(folder, record)
        return
    if record.tries >= _TRIES or time.time() < record.next_try_s:
        part = "clock" if record.clock_off else "devices"
        status_of = _as_status(part, record.missing, record.tries >= _TRIES)
        raise HardwareError(_CLOCK_WRONG if record.clock_off else _DEVICES_FAILED, **status_of)
    difference_s = _clock_difference_s(transport)
    record.tries += 1
    record.next_try_s = time.time() + _pause_s(record.tries)
    record.clock_off = difference_s > _CLOCK_DIFFERENCE_SECONDS
    if record.clock_off:
        record.missing = []
        write_record(folder, record)
        logger.info(
            "Try %s of %s: the telescope computer's clock differs from this computer's by %.0f s, so "
            "nothing was connected.",
            record.tries,
            _TRIES,
            difference_s,
        )
        status_of = _as_status("clock", [], record.tries >= _TRIES)
        raise HardwareError(_CLOCK_WRONG, **status_of)
    # Noted before anything is sent, so that a restart of the app knows of it.
    record.started = True
    record.status_after_try = None
    write_record(folder, record)
    on_connecting()
    lines = len(_ekos_log(transport))
    try:
        ekos_session.open_and_connect(context, transport, night, start_again=False)
    except (ConflictError, HardwareError) as error:
        record.status_after_try = _ekos_status(transport)
        record.missing = _missing(context, transport, lines)
        record.next_try_s = time.time() + _pause_s(record.tries)
        write_record(folder, record)
        logger.info("Try %s of %s to connect the devices failed: %s", record.tries, _TRIES, error)
        status_of = _as_status("devices", record.missing, record.tries >= _TRIES)
        raise HardwareError(_DEVICES_FAILED, **status_of) from error
    record.devices_done = record.guider_wanted = True
    write_record(folder, record)
    logger.info("The telescope's devices were connected.")
    _log_park_state(transport)


def _guider_is_connected(context: ControlContext, *, connect: bool, timeout_s: float | None = None) -> bool:
    """Say whether PHD2 has its camera and mount, and connect them if asked.

    PHD2 starts no exposure when it connects them.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the guider.
    connect : `bool`
        Whether to connect them when they are not.
    timeout_s : `float`, optional
        The longest wait for PHD2 to connect them; its usual limit when
        omitted.

    Returns
    -------
    is_connected : `bool`
        `True` also when the telescope does not guide with PHD2.
    """
    guider = reach_guider(context)
    if guider is None:
        return True
    with guider:
        if guider.get_connected():
            return True
        if not connect:
            return False
        if timeout_s is None:
            guider.set_connected(True)
        else:
            guider.set_connected(True, timeout_seconds=timeout_s)
        return True


def _connect_guider(
    context: ControlContext,
    transport: DBusTransport,
    folder: Path,
    record: EkosStartRecord,
    on_connecting: Callable[[], None],
) -> None:
    """Make one try to connect PHD2's camera and mount, when one is due.

    Raises
    ------
    HardwareError
        As `connect_after_start`.
    """
    if not _may(context, ObservatoryCapability.AUTOGUIDING) or _is_busy(context, transport, look(transport)):
        return
    due = record.guider_tries < _TRIES and time.time() >= record.guider_next_try_s
    if due:
        record.guider_tries += 1
        record.guider_next_try_s = time.time() + _pause_s(record.guider_tries)
        write_record(folder, record)
        on_connecting()
    try:
        # Asked also after the last try, so that a connect by hand is seen.
        connected = _guider_is_connected(context, connect=due)
    except (AstrometricsError, OSError) as error:
        # Said once for each try: the looks in between would fill the log.
        level = logging.INFO if due else logging.DEBUG
        logger.log(level, "PHD2 does not answer, or did not connect its equipment: %s", error)
        connected = False
    if not connected:
        status_of = _as_status("guider", ["PHD2"], record.guider_tries >= _TRIES)
        raise HardwareError(_GUIDER_FAILED, **status_of)
    record.guider_wanted = False
    write_record(folder, record)


def set_device_property(
    context: ControlContext,
    device_name: str,
    property_name: str,
    value: Any = "On",
    element: str | None = None,
) -> None:
    """Set one raw INDI property; a Connect gives PHD2 its equipment back.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the INDI session, the policy and the guider.
    device_name, property_name, value, element
        As `hardware_operations.set_device_property`, which sends them and
        refuses what may not be sent.

    Notes
    -----
    After a Connect of the camera that guides or of the mount, it waits for the
    device. It then has PHD2 connect its equipment, when PHD2 answers and says
    it is not, and both of them are connected. Nothing else is sent: no
    guiding, no move and no picture. Raises `HardwareError`, whose ``details``
    hold ``setting_taken``, when PHD2 does not connect.
    """
    hardware_operations.set_device_property(context, device_name, property_name, value, element)
    is_connect = (property_name, element) == ("CONNECTION", "CONNECT")
    if is_connect and str(value).casefold() in ("on", "true", "1"):
        _reconnect_guider(context, device_name)


def _is_guide_camera(context: ControlContext, device_name: str) -> bool:
    """Say whether a device is the camera that guides.

    Returns
    -------
    is_guide_camera : `bool`
        The guide camera of the equipment in use, or its main camera when it
        has no other. A device named "guide" also counts.
    """
    if "guide" in device_name.casefold():
        return True
    try:
        camera = context.active_guide_camera() or context.active_camera()
        named = None if camera is None else find_camera(context.astrometrics, device_name)
    except AstrometricsError as error:
        logger.debug("Could not tell whether %s guides: %s", device_name, error)
        return False
    return named is not None and named.name == camera.name


def _guider_part(context: ControlContext, device_name: str, properties: dict[str, Any]) -> str | None:
    """Say which of the two devices PHD2 guides with a device is.

    Returns
    -------
    part : `str` or `None`
        ``"mount"``, ``"guide camera"``, or `None` for any other device.
    """
    try:
        flags = int(properties["DRIVER_INFO"]["elements"]["DRIVER_INTERFACE"])
    except KeyError, TypeError, ValueError:
        flags = 0
    if flags & _TELESCOPE_BIT or "EQUATORIAL_EOD_COORD" in properties:
        return "mount"
    is_camera = flags & _CAMERA_BIT or "CCD_EXPOSURE" in properties
    return "guide camera" if is_camera and _is_guide_camera(context, device_name) else None


def _is_connected(properties: dict[str, Any]) -> bool:
    """Say whether a device's settings show it connected.

    Returns
    -------
    is_connected : `bool`
        `False` also while a connect is under way or has failed.
    """
    switch = properties.get("CONNECTION") or {}
    is_on = (switch.get("elements") or {}).get("CONNECT") == "On"
    return is_on and switch.get("state") not in ("Busy", "Alert")


def _guider_devices_are_connected(context: ControlContext) -> bool:
    """Say whether the mount and the camera that guides are both connected.

    Returns
    -------
    are_connected : `bool`
        `False` also when the devices cannot be listed.
    """
    diagnostics = context.indi_diagnostics
    if diagnostics is None:
        return False
    parts = set()
    for name in diagnostics.get_devices():
        properties = diagnostics.get_properties(name)
        if _is_connected(properties):
            parts.add(_guider_part(context, name, properties))
    return {"mount", "guide camera"} <= parts


def _has_connected(context: ControlContext, device_name: str) -> bool:
    """Wait for a device that was asked to connect.

    Returns
    -------
    has_connected : `bool`
        `False` when it did not connect in time.
    """
    diagnostics = context.indi_diagnostics
    if diagnostics is None:
        return False
    began = time.monotonic()
    while True:
        properties = diagnostics.get_properties(device_name)
        if _is_connected(properties):
            return True
        state = (properties.get("CONNECTION") or {}).get("state")
        waited_s = time.monotonic() - began
        if waited_s >= _DEVICE_WAIT_SECONDS or (state == "Alert" and waited_s >= _DEVICE_FAILED_SECONDS):
            return False
        time.sleep(_DEVICE_POLL_SECONDS)


def _has_its_equipment(context: ControlContext) -> bool:
    """Ask PHD2 once more whether its camera and mount are connected.

    Returns
    -------
    has_its_equipment : `bool`
        `False` also when it does not answer.
    """
    try:
        return _guider_is_connected(context, connect=False)
    except (AstrometricsError, OSError) as error:
        logger.debug("PHD2 did not say whether it has its equipment: %s", error)
        return False


def _reconnect_guider(context: ControlContext, device_name: str) -> None:
    """Have PHD2 connect its equipment again, once what it lost is back.

    This follows a Connect of the guide camera or of the mount, also during a
    night. While the other one is still disconnected, nothing is done: its own
    Connect does it. It starts, stops and calibrates no guiding: that stays
    with Ekos. A PHD2 that does not answer is left alone: that is a status.
    Ekos may connect PHD2 at the same moment, so a refusal counts only when its
    equipment is still off.

    Raises
    ------
    HardwareError
        If PHD2 answers and does not connect.
    """
    diagnostics = context.indi_diagnostics
    if diagnostics is None or not _may(context, ObservatoryCapability.AUTOGUIDING):
        return
    part = _guider_part(context, device_name, diagnostics.get_properties(device_name))
    if part is None or not _has_connected(context, device_name):
        return
    try:
        if _guider_is_connected(context, connect=False):
            return
    except (AstrometricsError, OSError) as error:
        logger.debug("PHD2 could not be reached after the %s connected: %s", part, error)
        return
    if not _guider_devices_are_connected(context):
        return
    try:
        _guider_is_connected(context, connect=True, timeout_s=_GUIDER_CONNECT_SECONDS)
    except (AstrometricsError, OSError) as error:
        if not _has_its_equipment(context):
            logger.info("PHD2 did not connect its equipment: %s", error)
            refusal = _GUIDER_REFUSED.format(part=part)
            raise HardwareError(refusal, details={"setting_taken": True}) from error
    logger.info("PHD2 has its camera and mount again.")
