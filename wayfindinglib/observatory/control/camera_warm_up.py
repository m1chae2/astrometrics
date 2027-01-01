"""Purpose: Warm the main camera slowly, then switch its cooler off.

Description: A cooled sensor that is warmed at once can collect moisture, so
the camera is warmed by `WARM_UP_RATE_C_PER_MINUTE` to `WARM_UP_TARGET_C`
before its cooler goes off. The camera's INDI driver does the ramp: this sets
``RAMP_SLOPE`` of ``CCD_TEMP_RAMP``, sends the target temperature once, and
afterwards puts the slope back as it was. A camera whose driver has no ramp is
sent a set temperature one step warmer every minute instead.

`CameraWarmUp` follows the camera on a thread of its own, so the call that
starts it returns at once. The following ends with the app. If the app closes
during a warm-up, the driver's ramp goes on to the target and the cooler stays
on there, which is harmless. What was set is noted on disk
(`data_access.camera_warm_up_record`), and `finish_left_over` puts it back at
the camera's next connection: the ramp slope, and the cooler off if the camera
is at the target. A slope or a temperature that someone changed since is left
alone.

Three facts about the driver's ramp decide the order of the commands:

- Each step of the ramp sends the camera a set temperature, which switches a
  ZWO cooler on again. So to stop warming, the slope is set to 0 first.
- A slope of 0 during a ramp leaves the temperature where it is. So after
  another program set a temperature, the slope is put back only once the camera
  is no longer busy with it.
- Another program's set temperature is not announced to this one. It shows
  only in the camera: the temperature falls, passes the target, or stops short
  of it while the cooler still works.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from astrometricslib.exceptions import AstrometricsError, ConflictError, StorageError
from wayfindinglib.data_access.camera_warm_up_record import (
    CameraWarmUpRecord,
    forget_record,
    read_record,
    write_record,
)
from wayfindinglib.observatory.control import hardware_operations

if TYPE_CHECKING:
    from wayfindinglib.drivers.interfaces.camera_driver import CameraCooling
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = ["WARM_UP_RATE_C_PER_MINUTE", "WARM_UP_TARGET_C", "CameraWarmUp"]

logger = logging.getLogger(__name__)

WARM_UP_RATE_C_PER_MINUTE = 3.0
"""How fast the camera is warmed, in degrees Celsius per minute (owner's
decision of 2026-12-30, issue #350)."""

WARM_UP_TARGET_C = 15.0
"""How warm the camera gets before its cooler goes off, in degrees Celsius,
when what is around it is not colder (owner's decision of 2026-12-30, issue
#350)."""

_STEP_SECONDS = 60.0
"""Time between two steps for a driver with no ramp. INDI's ramp steps once a
minute too."""

_POLL_SECONDS = 2.0
"""Time between two looks at the camera."""

_ANSWER_SECONDS = 10.0
"""How long the camera gets to show a new setting before what it says is
judged."""

_REACHED_WITHIN_C = 0.5
"""This close below the target counts as there. A sensor reads to 0.1 C."""

_OFF_PATH_C = 1.0
"""A temperature this far below the warmest one seen, or above the target,
means another temperature was set."""

_RISE_C = 0.2
"""A rise smaller than this is not a rise. It is INDI's own threshold."""

_IDLE_POWER_PERCENT = 1.0
"""A cooler at or below this power does nothing: the camera is as warm as what
is around it."""

_STALLED_SECONDS = 300.0
"""A camera that stays cold this long with an idle cooler gets no warmer."""

_LONGEST_WARM_UP_SECONDS = 1800.0
"""The longest warm-up followed. From -30 C to the target takes 15 minutes."""

_LONGEST_HAND_BACK_SECONDS = 1200.0
"""The longest wait to put the slope back."""

_SAME_SLOPE = 0.01
"""Two slopes, or two set temperatures, this close are the same."""


def _same(slope: float | None, other: float | None) -> bool:
    """Say whether two numbers are the same setting.

    Returns
    -------
    is_same : `bool`
        `False` when either is not known.
    """
    return slope is not None and other is not None and abs(slope - other) <= _SAME_SLOPE


def _record(run: _Run) -> CameraWarmUpRecord:
    """Give what is noted on disk of a warm-up.

    Returns
    -------
    record : `CameraWarmUpRecord`
        As the warm-up stands now.
    """
    return CameraWarmUpRecord(
        run.device, run.target_c, run.setpoint_c, run.slope_before, run.slope_set, run.is_warming
    )


@dataclass
class _Run:
    """One warm-up, and afterwards the slope it still has to put back.

    Attributes
    ----------
    device : `str`
        The camera.
    target_c : `float`
        The temperature to reach.
    slope_before : `float` or `None`
        The driver's ramp slope before the warm-up. `None` for a driver with
        no ramp.
    slope_set : `float` or `None`
        The ramp slope the app set last.
    started_at, sent_at, risen_at : `float`
        When the warm-up began, when a temperature was last sent, and when the
        temperature last rose, on the forward-only clock.
    setpoint_c : `float`
        The temperature last sent.
    highest_c : `float`
        The warmest temperature seen.
    is_warming : `bool`
        Cleared once only the slope is left to put back.
    ended_at : `float`
        When the warming ended.
    was_idle : `bool`
        Whether no night has been seen going on at some moment, so that a
        night seen afterwards is a new one.
    """

    device: str
    target_c: float
    slope_before: float | None
    started_at: float
    sent_at: float
    risen_at: float
    setpoint_c: float
    highest_c: float
    slope_set: float | None = None
    is_warming: bool = True
    ended_at: float = 0.0
    was_idle: bool = False


class CameraWarmUp:
    """The warm-up of the camera that this app has going, if any."""

    def __init__(self) -> None:
        """Start with no warm-up."""
        self._lock = threading.RLock()
        self._run: _Run | None = None
        self._is_closed = threading.Event()
        self.clock: Callable[[], float] = time.monotonic
        """The forward-only clock. A test puts its own here."""
        self.poll_seconds = _POLL_SECONDS
        """Time between two looks at the camera."""

    def is_warming(self) -> bool:
        """Say whether the camera is being warmed.

        Returns
        -------
        is_warming : `bool`
            `False` once the warm-up ended, also while the slope still has to
            be put back.
        """
        run = self._run
        return run is not None and run.is_warming

    def begin(self, context: ControlContext, imaging: Callable[[], str | None]) -> None:
        """Start to warm the camera, and return at once.

        A camera that is warm enough gets its cooler off now. A cooler that is
        off already is left alone, and so is a warm-up that goes on.

        Parameters
        ----------
        context : `ControlContext`
            Supplies the camera driver and the policy.
        imaging : `~collections.abc.Callable`
            Says why pictures are being taken, or `None`. It is asked once
            more before the cooler is switched off.

        Raises
        ------
        ConflictError
            If no cooled camera is connected.

        Notes
        -----
        Raises `PermissionDeniedError` in monitor mode, `HardwareError` if
        the camera does not take a command and `StorageError` if what it will
        set cannot be noted.
        """
        hardware_operations.check_camera_cooling_command(context)
        with self._lock:
            if self.is_warming():
                return
            cooling = hardware_operations.camera_cooling(context)
            if (
                cooling is None
                or not cooling.is_connected
                or cooling.is_cooler_on is None
                or cooling.temperature_c is None
            ):
                raise ConflictError("No cooled camera is connected.")
            if not cooling.is_cooler_on:
                return
            # An earlier warm-up may still owe the driver its slope.
            owed = self._owed(context, cooling)
            slope_before = cooling.ramp_slope_c_per_min if owed is None else owed.slope_before
            target_c = WARM_UP_TARGET_C
            if cooling.surroundings_c is not None:
                # Whole degrees, rounded down: the camera takes no fraction,
                # and the target stays at or below what is around it.
                target_c = min(target_c, float(math.floor(cooling.surroundings_c)))
            now = self.clock()
            run = _Run(
                cooling.device,
                target_c,
                slope_before,
                started_at=now,
                sent_at=now,
                risen_at=now,
                setpoint_c=target_c,
                highest_c=cooling.temperature_c,
                was_idle=not context.night_session.active,
            )
            if cooling.temperature_c >= target_c - _REACHED_WITHIN_C:
                # Warm enough: the cooler just goes off. A ramp that is set
                # would switch it on again, so it is stopped first.
                is_ramping = owed is not None or bool(slope_before)
                if is_ramping:
                    self._halt(context, run)
                hardware_operations.set_camera_cooler(context, run.device, False)
                self._run = run if is_ramping else None
                if not is_ramping:
                    self._forget(context)
            else:
                self._send_first(context, run, cooling.temperature_c)
                self._run = run
            if self._run is None:
                return
        threading.Thread(
            target=self._follow, args=(context, run, imaging), name="camera-warm-up", daemon=True
        ).start()

    def _owed(self, context: ControlContext, cooling: CameraCooling) -> CameraWarmUpRecord | _Run | None:
        """Find an earlier warm-up of this camera whose slope is still set.

        Parameters
        ----------
        context : `ControlContext`
            Supplies the app's data folder.
        cooling : `CameraCooling`
            What the camera says now.

        Returns
        -------
        owed : `_Run` or `CameraWarmUpRecord` or `None`
            One this run of the app still follows, or one noted on disk whose
            slope the camera still has.
        """
        if self._run is not None:
            return self._run if self._run.device == cooling.device else None
        record = read_record(context.config.get_data_path())
        if (
            record is None
            or record.device != cooling.device
            or cooling.ramp_slope_c_per_min is None
            or not _same(cooling.ramp_slope_c_per_min, record.slope_set)
        ):
            return None
        return record

    def _send_first(self, context: ControlContext, run: _Run, temperature_c: float) -> None:
        """Send the commands that start the warming.

        Parameters
        ----------
        context : `ControlContext`
            Supplies the camera driver and the policy.
        run : `_Run`
            The warm-up.
        temperature_c : `float`
            The camera's temperature now.

        Raises
        ------
        AstrometricsError
            If the camera does not take the temperature. The ramp is put back
            first.
        StorageError
            If what will be set cannot be noted. Nothing is sent then.
        """
        if run.slope_before is None:
            run.setpoint_c = min(run.target_c, temperature_c + WARM_UP_RATE_C_PER_MINUTE)
        else:
            run.slope_set = WARM_UP_RATE_C_PER_MINUTE
        try:
            write_record(context.config.get_data_path(), _record(run))
        except OSError as error:
            raise StorageError("The warm-up could not be noted, so it was not started.") from error
        if run.slope_set is not None:
            hardware_operations.set_camera_ramp_slope(context, run.device, run.slope_set)
        try:
            hardware_operations.set_camera_temperature(context, run.device, run.setpoint_c)
        except AstrometricsError:
            self._restore(context, run)
            self._forget(context)
            raise

    def _follow(self, context: ControlContext, run: _Run, imaging: Callable[[], str | None]) -> None:
        """Look at the camera until the warm-up is done with it."""
        while not self._is_closed.wait(self.poll_seconds):
            if not self.look(context, imaging, run):
                return

    def look(
        self, context: ControlContext, imaging: Callable[[], str | None], run: _Run | None = None
    ) -> bool:
        """Look at the camera once, and do what is due.

        Parameters
        ----------
        context : `ControlContext`
            Supplies the camera driver, the policy and what takes pictures.
        imaging : `~collections.abc.Callable`
            As in `begin`.
        run : `_Run`, optional
            The warm-up to follow. The present one when left out.

        Returns
        -------
        has_more : `bool`
            `False` once there is nothing left to do for this warm-up.
        """
        with self._lock:
            run = run or self._run
            if run is None or run is not self._run:
                return False
        cooling = None
        try:
            cooling = hardware_operations.camera_cooling(context, run.device)
        except (AstrometricsError, OSError) as error:
            logger.debug("The camera could not be read: %s", error)
        try:
            is_warm = False
            with self._lock:
                if run is not self._run:
                    return False
                if run.is_warming:
                    is_warm = self._judge(context, run, cooling)
                else:
                    self._hand_back(context, run, cooling)
            if is_warm:
                self._finish(context, run, imaging)
        except (AstrometricsError, OSError) as error:
            with self._lock:
                if run is self._run and run.is_warming:
                    logger.warning("The warm-up of the camera ended: %s", error)
                    self._end(context, run)
                elif run is self._run and self.clock() - run.ended_at >= _LONGEST_HAND_BACK_SECONDS:
                    logger.warning("The temperature ramp of the camera could not be put back: %s", error)
                    self._run = None
        return run is self._run

    def _judge(self, context: ControlContext, run: _Run, cooling: CameraCooling | None) -> bool:
        """Decide what one reading of the camera means for the warm-up.

        Parameters
        ----------
        context : `ControlContext`
            Supplies the camera driver, the policy and what takes pictures.
        run : `_Run`
            The warm-up.
        cooling : `CameraCooling` or `None`
            What the camera says, or `None` when it cannot be read.

        Returns
        -------
        is_warm : `bool`
            `True` when the camera is warm enough, so that the cooler goes off.
        """
        now = self.clock()
        if cooling is None or not cooling.is_connected or cooling.temperature_c is None:
            self._end(context, run, "the camera is not connected")
            return False
        is_answered = now - run.sent_at >= _ANSWER_SECONDS
        slope = cooling.ramp_slope_c_per_min
        if (
            run.slope_before is not None
            and is_answered
            and slope is not None
            and abs(slope - WARM_UP_RATE_C_PER_MINUTE) > _SAME_SLOPE
        ):
            logger.info("The warm-up of the camera ended: its temperature ramp was changed.")
            self._run = None  # What was set now stands.
            self._forget(context)
            return False
        if cooling.is_cooler_on is False:
            logger.info("The warm-up of the camera ended: the cooler was switched off.")
            self._halt(context, run)
            return False
        temperature_c = cooling.temperature_c
        if now - run.started_at < _ANSWER_SECONDS:
            # A camera that was still cooling goes on a little before it turns.
            run.highest_c = min(run.highest_c, temperature_c)
        if temperature_c < run.highest_c - _OFF_PATH_C or temperature_c > run.target_c + _OFF_PATH_C:
            self._end(context, run, "another temperature was set")
            return False
        # What was last seen of the night can be a few seconds old, so a night
        # counts only once it was seen not to run.
        is_night = context.night_session.active
        run.was_idle = run.was_idle or not is_night
        if context.capture_runs.is_running() or (is_night and run.was_idle):
            logger.info("The warm-up of the camera ended: pictures are being taken.")
            self._halt(context, run)
            return False
        if temperature_c > run.highest_c + _RISE_C:
            run.risen_at = now
        run.highest_c = max(run.highest_c, temperature_c)
        if temperature_c >= run.target_c - _REACHED_WITHIN_C:
            return True
        if is_answered and cooling.state == "Alert":
            self._end(context, run, "the camera reports a fault")
            return False
        power = cooling.cooler_power_percent
        is_idle = power is not None and power <= _IDLE_POWER_PERCENT
        if run.slope_before is not None and is_answered and cooling.state != "Busy":
            if is_idle:
                return True
            self._end(context, run, "the camera holds another set temperature")
            return False
        if is_idle and now - run.risen_at >= _STALLED_SECONDS:
            return True
        if now - run.started_at >= _LONGEST_WARM_UP_SECONDS:
            logger.warning("The camera did not get warm, so its cooler stays on.")
            self._halt(context, run)
            return False
        if run.slope_before is None and run.setpoint_c < run.target_c and now - run.sent_at >= _STEP_SECONDS:
            run.setpoint_c = min(run.target_c, temperature_c + WARM_UP_RATE_C_PER_MINUTE)
            run.sent_at = now
            self._note(context, run)
            hardware_operations.set_camera_temperature(context, run.device, run.setpoint_c)
        return False

    def _finish(self, context: ControlContext, run: _Run, imaging: Callable[[], str | None]) -> None:
        """Switch the cooler off, unless pictures are being taken by now.

        `imaging` may ask the telescope computer, so it is asked without the
        lock.
        """
        why_not = imaging()
        with self._lock:
            if run is not self._run or not run.is_warming:
                return
            self._halt(context, run)
            if why_not is None:
                hardware_operations.set_camera_cooler(context, run.device, False)
                logger.info("The camera is warm, so its cooler was switched off.")
            else:
                logger.info("The camera is warm, but its cooler stays on: %s", why_not)

    def before_device_write(
        self,
        context: ControlContext,
        device: str,
        property_name: str,
        value: Any,
        element: str | None,
    ) -> None:
        """Make way for a setting that the user sends to the camera.

        A new set temperature, a disconnect and a ramp of the user's own end
        the warm-up with the slope as it has to be for what follows. A cooler
        switch ends the warming; its slope is put back once the camera is no
        longer busy. The same holds for a warm-up left over from an earlier
        run of the app.

        Parameters
        ----------
        context : `ControlContext`
            Supplies the camera driver and the policy.
        device, property_name, value, element
            The setting that is about to be sent.
        """
        with self._lock:
            run = self._run
            left = None if run is not None else read_record(context.config.get_data_path())
            owner = run or left
            if owner is None or owner.device != device:
                return
            is_on = str(value).casefold() in ("on", "true", "1")
            is_disconnect = property_name == "CONNECTION" and (
                (element == "DISCONNECT" and is_on) or (element == "CONNECT" and not is_on)
            )
            try:
                if property_name == "CCD_TEMP_RAMP":
                    self._run = None
                    self._forget(context)
                elif property_name == "CCD_TEMPERATURE" or is_disconnect:
                    self._run = None
                    if left is not None:
                        # Only a slope the camera still has from then.
                        cooling = hardware_operations.camera_cooling(context, device)
                        slope = None if cooling is None else cooling.ramp_slope_c_per_min
                        if slope is None or not _same(slope, left.slope_set):
                            self._forget(context)
                            return
                    # If the slope cannot be set now, the note stays and it is
                    # tried again later, but the cooler is the user's now.
                    owner.is_warming = False
                    self._keep(context, left if left is not None else _record(run))
                    self._restore(context, owner)
                    self._forget(context)
                elif property_name == "CCD_COOLER":
                    if run is not None and run.is_warming:
                        self._halt(context, run)
                    elif left is not None:
                        left.is_warming = False
                        self._keep(context, left)
            except (AstrometricsError, OSError) as error:
                # The user's own setting is still sent.
                logger.warning("The temperature ramp of the camera could not be set: %s", error)

    def finish_left_over(self, context: ControlContext, imaging: Callable[[], str | None]) -> None:
        """Put back what an earlier warm-up left set on the camera.

        It does nothing while this run of the app follows a warm-up, with no
        note on disk, in monitor mode or with the camera not connected. A ramp
        slope that someone changed since is left alone, and so is the camera
        then. A camera that is still busy is looked at again later, unless its
        cooler is off. The slope is put back, and the cooler goes off if the
        app never ended the warming and the camera stands at its target.
        Call it as often as you like.

        Parameters
        ----------
        context : `ControlContext`
            Supplies the camera driver, the policy and the app's data folder.
        imaging : `~collections.abc.Callable`
            As in `begin`.
        """
        try:
            if not self._put_slope_back(context):
                return
            why_not = imaging()
            with self._lock:
                record = read_record(context.config.get_data_path())
                if self._run is not None or record is None:
                    return
                if why_not is None:
                    hardware_operations.set_camera_cooler(context, record.device, False)
                    logger.info("The camera is warm, so its cooler was switched off.")
                self._forget(context)
        except (AstrometricsError, OSError) as error:
            logger.debug("What a warm-up left set could not be put back yet: %s", error)

    def _put_slope_back(self, context: ControlContext) -> bool:
        """Put back the slope that was noted on disk, if it still stands.

        Parameters
        ----------
        context : `ControlContext`
            As in `finish_left_over`.

        Returns
        -------
        cooler_is_due : `bool`
            `True` when the cooler is still to be switched off; the note is
            then kept until it is.
        """
        with self._lock:
            folder = context.config.get_data_path()
            record = None if self._run is not None else read_record(folder)
            if record is None:
                return False
            hardware_operations.check_camera_cooling_command(context)
            cooling = hardware_operations.camera_cooling(context, record.device)
            if cooling is None or not cooling.is_connected or cooling.temperature_c is None:
                return False
            slope = cooling.ramp_slope_c_per_min
            if record.slope_before is not None:
                if slope is None:
                    return False
                if not _same(slope, record.slope_set):
                    self._forget(context)
                    return False
            # A slope of 0 would freeze a cooling that goes on. With the
            # cooler off, a ramp of the app's own would switch it on again.
            if cooling.state == "Busy" and cooling.is_cooler_on:
                return False
            if record.slope_before is not None and not _same(slope, record.slope_before):
                hardware_operations.set_camera_ramp_slope(context, record.device, record.slope_before)
                logger.info("The temperature ramp of the camera was put back to what it was.")
                record.slope_set = record.slope_before
                self._keep(context, record)
            is_due = (
                record.is_warming
                and bool(cooling.is_cooler_on)
                and _same(record.setpoint_c, record.target_c)
                and abs(cooling.temperature_c - record.target_c) <= _REACHED_WITHIN_C
            )
            if not is_due:
                self._forget(context)
            return is_due

    def close(self) -> None:
        """Stop following the camera, and command nothing more."""
        self._is_closed.set()

    def _halt(self, context: ControlContext, run: _Run) -> None:
        """Stop the driver's ramp where it is; the slope goes back later."""
        if run.slope_before is not None:
            hardware_operations.set_camera_ramp_slope(context, run.device, 0.0)
            run.slope_set = 0.0
        self._end(context, run)

    def _end(self, context: ControlContext, run: _Run, why: str | None = None) -> None:
        """End the warming, leaving only the slope to put back."""
        if why is not None:
            logger.info("The warm-up of the camera ended: %s.", why)
        if run.is_warming:
            run.is_warming = False
            run.ended_at = self.clock()
        self._note(context, run)

    def _note(self, context: ControlContext, run: _Run) -> None:
        """Note on disk what the warm-up has set."""
        self._keep(context, _record(run))

    @staticmethod
    def _keep(context: ControlContext, record: CameraWarmUpRecord) -> None:
        """Write a record; a disk that does not take it is only logged."""
        try:
            write_record(context.config.get_data_path(), record)
        except OSError as error:
            logger.warning("The warm-up of the camera could not be noted: %s", error)

    @staticmethod
    def _forget(context: ControlContext) -> None:
        """Remove the note; a disk that does not let it go is only logged."""
        try:
            forget_record(context.config.get_data_path())
        except OSError as error:
            logger.warning("The note of the camera's warm-up could not be removed: %s", error)

    def _hand_back(self, context: ControlContext, run: _Run, cooling: CameraCooling | None) -> None:
        """Put the slope back once the camera is no longer busy.

        A camera that is not connected is waited for. A slope that another
        program set meanwhile is left as it is.

        Parameters
        ----------
        context : `ControlContext`
            Supplies the camera driver and the policy.
        run : `_Run`
            The warm-up that ended.
        cooling : `CameraCooling` or `None`
            What the camera says, or `None` when it cannot be read.
        """
        waited = self.clock() - run.ended_at
        is_late = waited >= _LONGEST_HAND_BACK_SECONDS
        slope = None if cooling is None or not cooling.is_connected else cooling.ramp_slope_c_per_min
        if run.slope_before is None:
            self._run = None
            self._forget(context)
            return
        if cooling is None or slope is None:
            if is_late:
                # The note stays, for the camera's next connection.
                self._run = None
            return
        # A reading taken just after a setting can still show the one before.
        is_back = waited >= _ANSWER_SECONDS and _same(slope, run.slope_before)
        is_other = not (_same(slope, WARM_UP_RATE_C_PER_MINUTE) or _same(slope, 0.0))
        if is_back or is_other:
            self._run = None
            self._forget(context)
        elif is_late or (cooling.state != "Busy" and waited >= _ANSWER_SECONDS):
            self._restore(context, run)
            self._run = None
            self._forget(context)

    @staticmethod
    def _restore(context: ControlContext, run: _Run | CameraWarmUpRecord) -> None:
        """Set the driver's ramp slope back to what it was."""
        if run.slope_before is not None:
            hardware_operations.set_camera_ramp_slope(context, run.device, run.slope_before)
