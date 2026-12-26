"""Purpose: Have the telescope focus now.

Description: Ekos does the autofocus. With no night going, it is asked to
focus and watched until it ends. During a night, the capture is first paused,
which waits for the picture being taken, then Ekos focuses, and the capture
goes on. No picture is cut and the night's plan stays.

When a focus asked for here fails, you are told, and the pictures that were
paused for it are resumed. A stop, a park or a skip that comes meanwhile
wins: nothing more is sent. A pause asked for is kept. This is not about the
focus Ekos runs by itself: when that one fails, Ekos retries and then gives
up the target.

The wait is done by this app. The pause is marked on the telescope computer,
so if the app closes or loses the telescope meanwhile, the next read of the
night resumes it once the focus has ended.
"""

from __future__ import annotations

import contextlib
import logging
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from astrometricslib.exceptions import (
    AstrometricsError,
    ConflictError,
    ExternalServiceError,
    HardwareError,
)
from wayfindinglib.drivers.ekos.dbus_client import DBusTransport
from wayfindinglib.models.policy.delegation import ObservatoryCapability
from wayfindinglib.observation.execution.night_reading import (
    CAPTURE,
    CAPTURE_DITHERING,
    CAPTURE_PAUSE_PLANNED,
    CAPTURE_PAUSED,
    FOCUS,
    FOCUS_BUSY,
    FOCUS_COMPLETE,
    FOCUS_TRAIN,
    SCHEDULER_PAUSED,
    STAGE_CAPTURING,
    NightReading,
    ask,
    focus_status_call,
    focus_status_of,
    is_open,
    look,
    mark_focus_pause,
    transport_for,
)
from wayfindinglib.observatory.control import hardware_operations

if TYPE_CHECKING:
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = ["refocus"]

logger = logging.getLogger(__name__)

_UNREACHABLE = "The telescope cannot be reached."
_NOT_NOW = "The telescope is not taking pictures now. Try again in a moment."
_STOPPED = "Focusing was stopped."
_FAILED = "Refocus failed."
_FAILED_AND_PAUSED = "Refocus failed. The night is paused. Press Start to go on."

_POLL_SECONDS = 1.0
"""Time between two looks."""

_PAUSE_REQUEST_SECONDS = 10.0
"""How long to ask for a pause, long enough for a download and a dither."""

_DITHER_PAUSE_SECONDS = 90.0
"""The longest the pause waits for a dither and its settling to end."""

_PICTURE_WAIT_SECONDS = 1800.0
"""The longest wait for the picture being taken to end."""

_FOCUS_START_SECONDS = 15.0
"""How long Ekos may take to show that it focuses."""

_FOCUS_WAIT_SECONDS = 900.0
"""The longest autofocus, with its retries."""


def refocus(context: ControlContext) -> None:
    """Focus now, and return when the telescope has finished.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the policy and the telescope.

    Raises
    ------
    ConflictError
        If it focuses already, the app takes pictures itself, a night is
        doing something other than taking pictures, or a stop came meanwhile.
    ExternalServiceError
        If the telescope cannot be reached.

    Notes
    -----
    Raises `HardwareError` if the focus failed, or the night could not be
    resumed after it, and `PermissionDeniedError` in monitor mode.
    """
    hardware_operations.require_authoritative(context, ObservatoryCapability.AUTOFOCUS)
    memory = context.night_session
    if context.observing_run.is_going:
        raise ConflictError("The app is taking pictures. Stop it first.")
    transport = transport_for(context)
    if transport is None:
        raise ExternalServiceError(_UNREACHABLE, report="status")
    if not memory.focus_lock.acquire(blocking=False):
        raise ConflictError("The telescope is already focusing.")
    try:
        if not is_open(transport):
            raise ExternalServiceError(_UNREACHABLE, report="status")
        night = look(transport)
        if night.focus_status in FOCUS_BUSY:
            raise ConflictError("The telescope is already focusing.")
        memory.focus_message = None
        if night.is_active:
            _refocus_in_night(context, transport, night)
        elif not _focus(context, transport, memory.ends):
            _fail(context, _FAILED)
    finally:
        memory.focus_holds_pause = False
        memory.focus_log = None
        memory.focus_lock.release()


def _check_not_stopped(context: ControlContext, ends: int) -> None:
    """Give up when a stop or a skip has come.

    Raises
    ------
    ConflictError
        If one came.
    """
    if context.night_session.ends != ends:
        raise ConflictError(_STOPPED)


def _wait_until(context: ControlContext, ends: int, seconds: float, done: Callable[[], bool]) -> bool:
    """Look until something happens. A lost connection is waited out.

    Returns
    -------
    happened : `bool`
        Whether it did in time.

    Notes
    -----
    A stop or a skip raises `ConflictError`.
    """
    deadline = time.monotonic() + seconds
    while True:
        _check_not_stopped(context, ends)
        try:
            if done():
                return True
        except ExternalServiceError as error:
            logger.debug("The telescope did not answer: %s", error)
        if time.monotonic() >= deadline:
            return False
        time.sleep(_POLL_SECONDS)


def _fail(context: ControlContext, message: str) -> None:
    """Keep what went wrong for the night's state, and raise it.

    Raises
    ------
    HardwareError
        Always.
    """
    logger.warning(message)
    context.night_session.focus_message = message
    context.night_session.focus_retried = False
    raise HardwareError(message)


def _refocus_in_night(context: ControlContext, transport: DBusTransport, night: NightReading) -> None:
    """Pause after the picture, focus, and go on.

    Raises
    ------
    ConflictError
        If the night takes no pictures now, or the pause did not happen.
    ExternalServiceError
        If the telescope was lost. The mark of the pause then stays.
    """
    hardware_operations.require_authoritative(context, ObservatoryCapability.CAPTURE_ORCHESTRATION)
    memory = context.night_session
    ends, pauses = memory.ends, memory.pauses
    paused = (CAPTURE_PAUSE_PLANNED, CAPTURE_PAUSED)
    was_paused = night.capture_status in paused or night.status == SCHEDULER_PAUSED
    if not was_paused:
        if night.current is None or night.current.get("stage") != STAGE_CAPTURING:
            raise ConflictError(_NOT_NOW)
        memory.focus_holds_pause = True
        mark_focus_pause(transport, night, paused=True)
    keep_mark = False
    try:
        if not was_paused:
            dithered = False

            def asked() -> bool:
                """Ask for the pause.

                Returns
                -------
                taken : `bool`
                    Whether the pause was taken.
                """
                nonlocal dithered
                transport.run([ask(CAPTURE, "pause")])
                status = look(transport).capture_status
                dithered = dithered or status == CAPTURE_DITHERING
                return status in paused

            longest = time.monotonic() + _DITHER_PAUSE_SECONDS
            while not _wait_until(context, ends, _PAUSE_REQUEST_SECONDS, asked):
                # Ekos takes no pause during a dither, so ask again after it.
                if not dithered or time.monotonic() >= longest:
                    raise ConflictError(_NOT_NOW)
                dithered = False
        if night.status != SCHEDULER_PAUSED and not _wait_until(
            context,
            ends,
            _PICTURE_WAIT_SECONDS,
            lambda: look(transport).capture_status != CAPTURE_PAUSE_PLANNED,
        ):
            # A later read resumes it once the picture has ended.
            keep_mark = True
            raise ConflictError("The picture did not end in time.")
        if not was_paused and look(transport).capture_status != CAPTURE_PAUSED:
            # The last picture of a sequence ends it, so there is no pause.
            raise ConflictError(_NOT_NOW)
        worked = _focus(context, transport, ends)
        stays_paused = was_paused or memory.pauses != pauses
        if not stays_paused and not _go_on(context, transport, ends):
            if not worked:
                _fail(context, _FAILED_AND_PAUSED)
            _fail(context, "The night is still paused. Press Start to go on.")
        if not worked:
            _fail(context, _FAILED)
    except ExternalServiceError:
        keep_mark = True
        raise
    finally:
        if not was_paused and not keep_mark:
            mark_focus_pause(transport, night, paused=False)


def _go_on(context: ControlContext, transport: DBusTransport, ends: int) -> bool:
    """Resume the pictures.

    Returns
    -------
    went_on : `bool`
        `False` when the telescope did not take the resume.

    Notes
    -----
    A stop or a skip raises `ConflictError`. A telescope that cannot be
    reached raises `ExternalServiceError`.
    """
    _check_not_stopped(context, ends)
    after = look(transport)
    if not after.is_active or after.capture_status != CAPTURE_PAUSED:
        return True
    return transport.run([ask(CAPTURE, "toggleSequence")])[0].ok


def _focus(context: ControlContext, transport: DBusTransport, ends: int) -> bool:
    """Start Ekos's autofocus and watch it to its end.

    Returns
    -------
    worked : `bool`
        Whether it ended with a focus.

    Notes
    -----
    A stop or a skip raises `ConflictError`.
    """
    _check_not_stopped(context, ends)
    if not transport.run([ask(FOCUS, "start", "s", FOCUS_TRAIN)])[0].ok:
        return False
    status = 0

    def busy() -> bool:
        """Read the focus tool.

        Returns
        -------
        working : `bool`
            Whether it works now.

        Raises
        ------
        ExternalServiceError
            If it does not answer.
        """
        nonlocal status
        reply = transport.run([focus_status_call()])[0]
        if not reply.ok:
            raise ExternalServiceError(_UNREACHABLE, report="status")
        status = focus_status_of(reply)
        return status in FOCUS_BUSY

    # The status of the focus before stays until this one starts.
    if not _wait_until(context, ends, _FOCUS_START_SECONDS, busy):
        return False
    if not _wait_until(context, ends, _FOCUS_WAIT_SECONDS, lambda: not busy()):
        with contextlib.suppress(AstrometricsError, OSError):
            transport.run([ask(FOCUS, "abort", "s", FOCUS_TRAIN)])
        return False
    return status == FOCUS_COMPLETE
