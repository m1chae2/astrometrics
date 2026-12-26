"""Purpose: Start and stop guiding with Ekos's guide tool, outside a night.

Description: A telescope with Ekos guides through Ekos, which drives PHD2 or
its own guider. `start` asks Ekos to guide: it picks a star, calibrates the
guider when it must, and guides. The call returns once the guider guides, or
fails and says why. `stop` aborts it. During a night Ekos guides by itself,
so a start is refused then.

The app's own guide loop (`observatory.control.live_guiding`) serves the
built-in test telescope and the ``simulator`` guiding driver, which have no
Ekos.
"""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING

from astrometricslib.exceptions import AstrometricsError, ConflictError, ExternalServiceError, HardwareError
from wayfindinglib.models.policy.delegation import ObservatoryCapability
from wayfindinglib.observation.execution.night_reading import (
    ALIGN,
    CAPTURE,
    EKOS,
    GUIDE,
    ask,
    darks_of,
    is_open,
    look,
    read_property,
    transport_for,
)
from wayfindinglib.observatory.control import hardware_operations, live_guiding

if TYPE_CHECKING:
    from wayfindinglib.drivers.ekos.dbus_client import DBusTransport
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = ["start", "stop"]

logger = logging.getLogger(__name__)

_APP_GUIDER = "simulator"
"""The ``guiding_protocol`` of the app's own guide loop."""

_CONNECTED = 2
"""Ekos's number for devices that are connected."""

# Ekos's `GuideState` numbers (KStars 3.8.6, ``kstars/ekos/ekos.h``).
_ABORTED = 1
_DISCONNECTED = 3
_CALIBRATION_ERROR = 10
_GUIDES = frozenset({12, 13, 14, 15, 16, 19})
"""Guiding, suspended, reacquiring or dithering: the guider has its star."""
_AT_REST = frozenset({0, _ABORTED, 2, _DISCONNECTED, _CALIBRATION_ERROR})
"""Idle, stopped, connected or failed: nothing is being started."""

_ALIGN_BUSY = frozenset({4, 6, 7, 8})
"""Ekos's alignment states while it works."""

_CLOSED = "Open the observing software on the telescope, then press Start Guiding again."
_NOT_CONNECTED = "Connect the equipment in the telescope's software, then press Start Guiding again."
_NIGHT = "The telescope is running a night. Stop it before you start guiding."
_NIGHT_STOP = (
    "The telescope is running a night. Ekos would only start guiding again. Use Stop to end the night."
)
_CAPTURING = "The telescope is taking pictures. Stop them first."
_PARKED = "The mount is parked. Unpark it first."
_SLEWING = "The mount is moving. Wait until it stops."
_NOT_TRACKING = "The mount is not tracking. Turn tracking on first."
_ALIGNING = "The telescope is aligning. Wait until it ends."
_STARTING = "The guider is starting already."
_NO_GUIDER = "The guider could not be connected. Check that PHD2 runs on the telescope computer."

_POLL_SECONDS = 1.0
"""Time between two looks."""

_BEGIN_SECONDS = 20.0
"""How long the guider may take to show that it began."""

_GUIDING_SECONDS = 600.0
"""The longest wait for a star, a calibration and the settling."""


def start(context: ControlContext, exposure_s: float | None = None, gain: float | None = None) -> None:
    """Start guiding, and return when the guider guides.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the policy and the telescope.
    exposure_s : `float`, optional
        Guide exposure length in seconds. The guider's own when omitted.
    gain : `float`, optional
        Guide camera gain, for the app's own loop only: Ekos and PHD2 keep
        their own.

    Raises
    ------
    ConflictError
        With what to do first, or if the guiding was stopped meanwhile.
    HardwareError
        If the guider did not come to guide.

    Notes
    -----
    Raises `PermissionDeniedError` in monitor mode and `ExternalServiceError`
    when the telescope computer does not answer.
    """
    transport = _ekos(context)
    if transport is None:
        live_guiding.start_loop(context, exposure_s, gain)
        return
    hardware_operations.require_authoritative(context, ObservatoryCapability.AUTOGUIDING)
    status = _require_free(context, transport)
    if status in _GUIDES:
        return
    if status not in _AT_REST:
        raise ConflictError(_STARTING)
    stops = context.night_session.guide_stops
    if status == _DISCONNECTED:
        _connect(transport)
    if exposure_s is not None:
        path, interface = GUIDE
        transport.run([
            ask(
                (path, "org.freedesktop.DBus.Properties"),
                "Set",
                "ssv",
                interface,
                "exposure",
                "d",
                str(float(exposure_s)),
            )
        ])
    reply = transport.run([ask(GUIDE, "guide")])[0]
    if reply.value is not True:
        raise HardwareError(f"The telescope's software did not start guiding.{_last_line(transport)}")
    _wait_until_guiding(context, transport, stops)


def stop(context: ControlContext) -> None:
    """Stop guiding. With nothing guiding this does nothing.

    It stops during an alignment or with the mount parked as well. During a
    night it is refused: Ekos would throw away the picture and start guiding
    again by itself. Stop the night instead.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the policy and the telescope.

    Raises
    ------
    ConflictError
        During a night.
    HardwareError
        If Ekos did not take the stop.

    Notes
    -----
    Raises `PermissionDeniedError` in monitor mode, in which the app sends
    nothing.
    """
    transport = _ekos(context)
    if transport is None:
        live_guiding.stop_loop(context)
        return
    hardware_operations.require_authoritative(context, ObservatoryCapability.AUTOGUIDING)
    if not is_open(transport):
        context.night_session.guide_stops += 1
        return
    if look(transport).is_active:
        raise ConflictError(_NIGHT_STOP)
    context.night_session.guide_stops += 1
    reply = transport.run([ask(GUIDE, "abort")])[0]
    # Ekos has no guide tool before it first starts: nothing guides then.
    if not reply.ok and transport.run([read_property(GUIDE, "status")])[0].ok:
        raise HardwareError("The guider did not stop. Stop it in the telescope's software.")


def _ekos(context: ControlContext) -> DBusTransport | None:
    """Give the way to Ekos, when Ekos is what guides here.

    Returns
    -------
    transport : `DBusTransport` or `None`
        `None` for the app's own guide loop.
    """
    telescope = context.active_telescope()
    if telescope is not None and getattr(telescope, "guiding_protocol", None) == _APP_GUIDER:
        return None
    return transport_for(context)


def _require_free(context: ControlContext, transport: DBusTransport) -> int:
    """Refuse a start that would disturb something, or that cannot work.

    Returns
    -------
    status : `int`
        What the guider does now.

    Raises
    ------
    ConflictError
        With what to do first.
    """
    if context.observing_run.is_going:
        raise ConflictError("The app is taking pictures. Stop it first.")
    if context.capture_runs.is_running():
        raise ConflictError(_CAPTURING)
    if not is_open(transport):
        raise ConflictError(_CLOSED)
    night = look(transport)
    if not night.ready or transport.run([read_property(EKOS, "indiStatus")])[0].value != _CONNECTED:
        raise ConflictError(_NOT_CONNECTED)
    if night.is_active or darks_of(context, transport, night) is not None:
        raise ConflictError(_NIGHT)
    queue, aligning, guiding = transport.run([
        ask(CAPTURE, "getSequenceQueueStatus"),
        read_property(ALIGN, "status"),
        read_property(GUIDE, "status"),
    ])
    if queue.value == "Running":
        raise ConflictError(_CAPTURING)
    if aligning.ok and aligning.value in _ALIGN_BUSY:
        raise ConflictError(_ALIGNING)
    mount = hardware_operations.mount_status(context)
    if mount.parked or mount.tracking_status == "Parked":
        raise ConflictError(_PARKED)
    if mount.tracking_status == "Slewing":
        raise ConflictError(_SLEWING)
    if mount.tracking_status != "Tracking":
        raise ConflictError(_NOT_TRACKING)
    if not guiding.ok or not isinstance(guiding.value, int):
        raise ConflictError(_NOT_CONNECTED)
    return guiding.value


def _status(transport: DBusTransport) -> int | None:
    """Read what the guider does.

    Returns
    -------
    status : `int` or `None`
        `None` when it cannot be told now.
    """
    try:
        value = transport.run([read_property(GUIDE, "status")])[0].value
    except (ExternalServiceError, OSError) as error:
        logger.debug("The telescope did not answer: %s", error)
        return None
    return value if isinstance(value, int) else None


def _connect(transport: DBusTransport) -> None:
    """Connect Ekos to its guider.

    Raises
    ------
    HardwareError
        If it does not connect.
    """
    transport.run([ask(GUIDE, "connectGuider")])
    deadline = time.monotonic() + _BEGIN_SECONDS
    while _status(transport) in (None, _DISCONNECTED):
        if time.monotonic() >= deadline:
            raise HardwareError(_NO_GUIDER)
        time.sleep(_POLL_SECONDS)


def _wait_until_guiding(context: ControlContext, transport: DBusTransport, stops: int) -> None:
    """Look until the guider guides.

    Raises
    ------
    ConflictError
        If the guiding was stopped meanwhile.
    HardwareError
        If the guider gave up, never began, or did not get there in time. It
        is then stopped.
    """
    started = time.monotonic()
    began = False
    while True:
        status = _status(transport)
        # Looked at after the status: a stop also makes the guider rest.
        if context.night_session.guide_stops != stops:
            raise ConflictError("Guiding was stopped.")
        now = time.monotonic()
        if status in _GUIDES:
            return
        if status is not None and status not in _AT_REST:
            began = True
        elif status is not None and (began or now - started >= _BEGIN_SECONDS):
            raise HardwareError(f"Guiding did not start.{_last_line(transport)}")
        if now - started >= _GUIDING_SECONDS:
            transport.run([ask(GUIDE, "abort")])
            raise HardwareError(f"Guiding did not start in time.{_last_line(transport)}")
        time.sleep(_POLL_SECONDS)


def _last_line(transport: DBusTransport) -> str:
    """Read the last thing the guide tool wrote.

    Returns
    -------
    text : `str`
        A sentence, or an empty string.
    """
    try:
        lines = transport.run([read_property(GUIDE, "logText")])[0].value
    except AstrometricsError, OSError:
        return ""
    if not isinstance(lines, list) or not lines:
        return ""
    # Newest first, each with its time before a space.
    _, _, text = str(lines[0]).partition(" ")
    return f" It says: {text.strip()}"
