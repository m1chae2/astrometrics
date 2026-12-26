"""Purpose: Pause and stop the run of a night's schedule.

Description: `observatory.start` works through a schedule on the thread of its
caller (`observation.execution.schedule_run`). `ObservingRun` is what that
thread and the threads that pause or stop it share. It belongs to the
`ControlContext`, so a context has at most one run.

A stop must end the run at any moment, also between two commands:

- The run is listed in `CaptureRuns` from its start to its end. Its stop flag
  is therefore set by a stop, and also by a park, a slew or a stop of the
  camera that somebody asks for while it goes on.
- The run says that it slews (`is_slewing`) before it looks at the flag for
  the last time, and a stop sets the flag before it looks at `is_slewing`. So
  either the slew is not sent, or the stop also stops the mount. The stop is
  then the newer of the two commands, and the INDI client ends the slew even
  if the stop overtakes it.

A stop is sent from the thread that asks for it. It waits for no write to the
database: what was taken, and why the run ended, is stored by the run.
"""

from __future__ import annotations

import logging
import threading
from contextlib import contextmanager
from typing import TYPE_CHECKING

from astrometricslib.exceptions import AstrometricsError, ConflictError
from wayfindinglib.drivers.phd2.guiding_driver import Phd2GuidingDriver
from wayfindinglib.models.policy.delegation import ObservatoryCapability
from wayfindinglib.observatory.control import hardware_operations, live_guiding

if TYPE_CHECKING:
    from collections.abc import Generator

    from wayfindinglib.observatory.control.context import ControlContext

__all__ = ["RUN_CAPABILITIES", "ObservingRun", "pause_run", "stop_run"]

logger = logging.getLogger(__name__)

RUN_CAPABILITIES = (ObservatoryCapability.MOUNT_CONTROL, ObservatoryCapability.CAPTURE_ORCHESTRATION)
"""What the app must be allowed to command to run a schedule."""

STOP_SETTLE_SECONDS = 10.0
"""The longest wait for a stopped slew to end before the mount is parked. The
park position of some mounts cannot be checked while they move. Design
estimate: an axis at 5 degrees per second stops well within it."""

_POLL_SECONDS = 0.25
"""How often a waiting run looks whether it was paused."""


class ObservingRun:
    """The run of a schedule that goes on, as its stop and its pause see it."""

    def __init__(self) -> None:
        """Start with no run."""
        self._lock = threading.Lock()
        self._stop_flag: threading.Event | None = None
        self._reason = ""
        self._stops_before = 0
        self.is_pausing = False
        """Set to end the run after the observation being taken."""
        self.is_slewing = False
        """Whether the run is sending the mount to a target."""

    @property
    def is_going(self) -> bool:
        """Whether this app's own run goes on."""
        return self._stop_flag is not None

    @contextmanager
    def going(self, context: ControlContext) -> Generator[None]:
        """Mark the run as going on, on this thread, until the block ends.

        Parameters
        ----------
        context : `ControlContext`
            Holds the list of captures and the count of mount stops.

        Yields
        ------
        None
            The run works inside the block.

        Raises
        ------
        ConflictError
            If a run goes on already.
        """
        with self._lock:
            if self._stop_flag is not None:
                raise ConflictError("The app is already taking observations. Stop that run first.")
            stop_flag = context.capture_runs.begin(whole_schedule=True)
            self._stop_flag = stop_flag
            self._stops_before = context.motion_stop.count
            self._reason = ""
            self.is_pausing = False
            self.is_slewing = False
        try:
            yield
        finally:
            with self._lock:
                self._stop_flag = None
            context.capture_runs.end(stop_flag)

    def request_pause(self) -> None:
        """End the run after the observation being taken. Needs no run."""
        with self._lock:
            self.is_pausing = self._stop_flag is not None

    def request_stop(self, reason: str) -> None:
        """Tell the run to end now. Needs no run.

        Parameters
        ----------
        reason : `str`
            Why, as a sentence for the user.
        """
        with self._lock:
            if self._stop_flag is not None:
                self._reason = self._reason or reason
                self._stop_flag.set()

    def end_reason(self, context: ControlContext) -> str:
        """Say why the run must take nothing more.

        Parameters
        ----------
        context : `ControlContext`
            Supplies the policy and the count of mount stops.

        Returns
        -------
        reason : `str`
            A sentence for the user, or an empty text while the run may go
            on.
        """
        if self._stop_flag is None or self._stop_flag.is_set():
            return self._reason or "The run ended because the mount or the camera was given another command."
        if context.motion_stop.is_set(self._stops_before):
            return "The run ended because the mount was stopped."
        policy = context.delegation_policy()
        if not all(policy.is_authoritative(capability) for capability in RUN_CAPABILITIES):
            return "The run ended because the app may no longer command the telescope."
        return ""

    def note_mount_stop(self, context: ControlContext) -> None:
        """Set the stop flag if the mount was stopped by hand.

        Parameters
        ----------
        context : `ControlContext`
            Counts the stops of the mount.
        """
        if context.motion_stop.is_set(self._stops_before):
            self.request_stop("The run ended because the mount was stopped.")

    def wait_for_arrival(self, context: ControlContext) -> bool:
        """Wait until the mount says that the run's slew is done.

        Parameters
        ----------
        context : `ControlContext`
            Supplies the mount.

        Returns
        -------
        arrived : `bool`
            `False` when the run was stopped, or the mount never said so.
        """
        return hardware_operations.wait_for_slew_end(
            context, stops_before=self._stops_before, stop_flag=self._stop_flag
        )

    def wait(self, seconds: float, *, until_pause: bool = True) -> None:
        """Wait, but not longer than until a stop or a pause.

        Parameters
        ----------
        seconds : `float`
            How long.
        until_pause : `bool`, optional
            Whether a pause ends the wait too.
        """
        left = seconds
        while left > 0 and not (until_pause and self.is_pausing):
            if self._stop_flag is None or self._stop_flag.wait(min(left, _POLL_SECONDS)):
                return
            left -= _POLL_SECONDS


def pause_run(context: ControlContext) -> None:
    """End the run after the observation being taken.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the policy and the run.

    Notes
    -----
    Raises `PermissionDeniedError` unless `CAPTURE_ORCHESTRATION` is
    `AUTHORITATIVE`, also when no run goes on.
    """
    hardware_operations.require_authoritative(context, ObservatoryCapability.CAPTURE_ORCHESTRATION)
    context.observing_run.request_pause()


def stop_run(context: ControlContext, park: bool = False) -> None:
    """End the exposure and the run now, and park the mount if asked.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the policy, the run and the drivers.
    park : `bool`, optional
        Also stop the guiding, PHD2's too, and park the mount.

    Notes
    -----
    Raises `PermissionDeniedError` before anything is sent, unless
    `CAPTURE_ORCHESTRATION` (to park: `MOUNT_CONTROL`) is `AUTHORITATIVE`.
    Raises `HardwareError` if the mount did not take the stop of a slew; the
    exposure has ended all the same. A park that is refused raises
    `UnsafeMotionError`; the mount was then stopped where it is.
    """
    hardware_operations.require_authoritative(
        context, ObservatoryCapability.MOUNT_CONTROL if park else ObservatoryCapability.CAPTURE_ORCHESTRATION
    )
    run = context.observing_run
    # The flag first: see the module description.
    run.request_stop("Stopped by you.")
    was_slewing = run.is_slewing
    refusal: AstrometricsError | None = None
    if was_slewing:
        try:
            hardware_operations.stop_mount(context)
        except AstrometricsError as error:
            refusal = error
    hardware_operations.stop_own_capture(context)
    if not park:
        if refusal is not None:
            raise refusal
        return
    if refusal is not None:
        logger.warning("The slew could not be stopped before the park: %s", refusal.message)
    # When another program guides, its guide loop is not the app's to stop.
    if context.delegation_policy().is_authoritative(ObservatoryCapability.AUTOGUIDING):
        live_guiding.stop_loop(context)
        guiding_driver = context.guiding_driver if context.has_guiding_driver else None
        try:
            if isinstance(guiding_driver, Phd2GuidingDriver):
                guiding_driver.stop_guiding()
        except (AstrometricsError, OSError) as error:
            # The mount is parked all the same.
            logger.warning("PHD2 did not stop guiding before the park: %s", error)
    if was_slewing:
        hardware_operations.wait_for_slew_end(context, timeout_s=STOP_SETTLE_SECONDS)
    hardware_operations.park(context)
