"""Purpose: Center the mount on a sky position with Ekos's alignment tool.

Description: `center` is the work behind
``observatory.mount.slew(destination, center=True)``. A slew alone lands near
the target but not on it, because the mount's own idea of where it points is
off by some arcminutes. Ekos closes that gap: it takes a picture, solves it
(reads from the star pattern where it really points), tells the mount so (a
*sync*), and slews again until the target is near enough.

The app slews first, over INDI as for any slew, so a target that is not safe
is refused at once. Ekos then does the rest with its own settings: how near
is near enough, the exposure, the gain and the filter. The app only follows
it: it stores one alignment attempt for each try, counts the tries, and ends
the alignment when the mount is stopped or parked.
"""

from __future__ import annotations

import logging
import math
import time
from typing import TYPE_CHECKING, Any

from astrometricslib import SkyPosition
from astrometricslib.exceptions import (
    AstrometricsError,
    ConflictError,
    ExternalServiceError,
    HardwareError,
    InvalidArgumentError,
)
from wayfindinglib.astronomy.coordinate_transforms import (
    angular_separation_arcsec,
    signed_offset_components_arcsec,
)
from wayfindinglib.drivers.request_time import keeps_request_time
from wayfindinglib.models.policy.delegation import ObservatoryCapability
from wayfindinglib.observation.execution import ekos_session, play_takeup
from wayfindinglib.observation.execution.night_darks import (
    darks_of,
)
from wayfindinglib.observation.execution.night_reading import (
    ALIGN,
    CAPTURE,
    ask,
    is_open,
    look,
    read_property,
    transport_for,
)
from wayfindinglib.observatory.control import hardware_operations

if TYPE_CHECKING:
    from astropy.coordinates import SkyCoord

    from astrometricslib import StellarObject, Target
    from wayfindinglib.drivers.ekos.dbus_client import DBusTransport, Reply
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = ["center"]

logger = logging.getLogger(__name__)

# Ekos's `AlignState` numbers (KStars 3.8.6, ``kstars/ekos/ekos.h``).
_COMPLETE = 1
_FAILED = 2
_ABORTED = 3
_BUSY = frozenset({4, 5, 6, 7, 8})
"""Working, solved, syncing, slewing or rotating."""

_SLEW_TO_TARGET = 1
"""Ekos's number for "after a solve, sync and slew to the target". A night
sets it too, and Ekos does not store it."""

_SOLVE_ONLY = 2
"""Ekos's number for "solve and do nothing more"."""

_CHECK_SECONDS = 90.0
"""The longest one picture without a slew may take."""

_OPTIONS = ("/KStars", "org.kde.kstars")
_ACCURACY_OPTION = "AlignAccuracyThreshold"
"""Ekos's limit in arcseconds. It is only read, to tell a try that Ekos goes
on from at once from one it may end with."""

_USUAL_ACCURACY_ARCSEC = 30.0
"""Ekos's limit when it cannot be read: the one KStars comes with."""

_UNREACHABLE = "The telescope cannot be reached."
_CLOSED = "Open the observing software on the telescope, then press Start Alignment again."
_NIGHT = "The telescope is running a night. Stop it before you start an alignment."
_CAPTURING = "The telescope is taking pictures. Stop them first."
_ALIGNING = "The telescope is aligning already."

_POLL_SECONDS = 0.5
"""Time between two looks at Ekos."""

_STOP_POLL_SECONDS = 0.1
"""Time between two looks whether the mount was stopped."""

_LINK_SECONDS = 60.0
"""How long the telescope computer may be out of reach."""

_TRY_SECONDS = 240.0
"""The longest one try may take. Ekos solves a failed picture anew with fewer
hints before it gives up, and settles for 5 s after each slew."""

_SETTLE_SECONDS = 1.5
"""Wait after the mount says its slew is done, so that it is still."""


@keeps_request_time
def center(
    context: ControlContext,
    destination: Target | StellarObject | SkyCoord,
    *,
    max_iterations: int | None = None,
    solar_filter: bool = False,
) -> None:
    """Slew to a destination and center it. Return when it is centered.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the drivers, the policy and the telescope.
    destination : `Target`, `StellarObject` or `SkyCoord`
        Where to point.
    max_iterations : `int`, optional
        Most tries. The setting ``alignment_iteration_limit`` when omitted.
    solar_filter : `bool`, optional
        Whether the person confirmed that a solar filter is attached.

    Raises
    ------
    HardwareError
        If the target was not centered in the tries. A centering that the
        mount's stop or park ended returns without an error.
    InvalidArgumentError
        For the Sun and the Moon, beside which no stars show.

    Notes
    -----
    With a play of the mount's gears set, it is taken up after the last slew,
    and one more picture shows that the telescope did not move
    (`play_takeup`). When it did, the target is centered again.

    It raises `ConflictError` with what to do first, `PermissionDeniedError`
    in monitor mode, `UnsafeMotionError` when the slew is not known to be safe
    and `ExternalServiceError` when the telescope computer does not answer.
    """
    # First of all, so that no stop from now on is missed.
    stops_before = context.motion_stop.count
    body = (hardware_operations.solar_system_body(destination) or "").strip().lower()
    if body in hardware_operations.TRACK_MODES:
        raise InvalidArgumentError(
            f"The {body.capitalize()} cannot be centered by plate solving, because no stars show beside it. "
            "Slew without centering, then center it by hand."
        )
    position = hardware_operations.resolve_destination(context, destination)
    for capability in (
        ObservatoryCapability.MOUNT_CONTROL,
        ObservatoryCapability.CAPTURE_ORCHESTRATION,
        ObservatoryCapability.PLATE_SOLVE_ALIGNMENT,
    ):
        hardware_operations.require_authoritative(context, capability)
    # Before the slew, so nothing moves when Ekos cannot center.
    transport = _ready(context)
    alignment = _Alignment(context, transport, position, getattr(destination, "id", None), stops_before)
    if alignment.is_stopped():
        return
    # Before the slew: how much to take up is worked out from the slews.
    take_up = play_takeup.CenteringTakeUp.start(context, transport)
    try:
        hardware_operations.slew(context, position, solar_filter=solar_filter)
        hardware_operations.wait_for_slew_end(context, stops_before=stops_before)
        time.sleep(_SETTLE_SECONDS)
        tries = max_iterations or context.correction_config.alignment_iteration_limit
        is_centered = alignment.run(tries)
        if take_up is not None and is_centered and not alignment.is_stopped():
            is_centered = _take_up_play(alignment, take_up, tries)
    finally:
        if take_up is not None:
            take_up.end()
    if not is_centered and not alignment.is_stopped():
        raise HardwareError("Ekos could not center the target.")


def _take_up_play(alignment: _Alignment, take_up: play_takeup.CenteringTakeUp, tries: int) -> bool:
    """Take up the mount's play, and see that the telescope did not move.

    Returns
    -------
    is_centered : `bool`
        Whether the target is centered afterwards, as far as known.
    """
    if not take_up.take_up():
        return True
    error_arcsec = alignment.look()
    if error_arcsec is None or error_arcsec <= take_up.limit_arcsec:
        return True
    take_up.give_up(f"the picture after the take-up was {error_arcsec:.0f} arcsec off")
    return alignment.run(alignment.tried + tries)


class _Alignment:
    """One centering by Ekos, from the end of the first slew."""

    def __init__(
        self,
        context: ControlContext,
        transport: DBusTransport,
        position: SkyPosition,
        target_name: str | None,
        stops_before: int,
    ) -> None:
        """Keep what is asked for."""
        self.context = context
        self.transport = transport
        self.position = position
        self.target_name = target_name
        self.stops_before = stops_before
        self.accuracy_arcsec = _USUAL_ACCURACY_ARCSEC
        self.tried = 0
        self.started_at = time.time()

    def is_stopped(self) -> bool:
        """Say whether the mount was stopped or parked since the start.

        Returns
        -------
        is_stopped : `bool`
            `True` after either.
        """
        return self.context.motion_stop.is_set(self.stops_before)

    def run(self, tries: int) -> bool:
        """Let Ekos center, and ask it again after a picture without stars.

        Parameters
        ----------
        tries : `int`
            Most pictures.

        Returns
        -------
        is_centered : `bool`
            Whether Ekos says so.
        """
        accuracy = self.transport.run([ask(_OPTIONS, "getOption", "s", _ACCURACY_OPTION)])[0].value
        if isinstance(accuracy, int | float):
            self.accuracy_arcsec = float(accuracy)
        # Ekos's syncs are this alignment's own, so the reading of what other
        # programs do must not store them a second time.
        began_at = time.time()
        self.context.own_alignment = (began_at, math.inf)
        try:
            while self.tried < tries and not self.is_stopped():
                old = _solution(self.transport.run([ask(ALIGN, "getSolutionResult")])[0].value)
                place = (f"{self.position.ra_deg / 15.0:.9f}", f"{self.position.dec_deg:.9f}")
                started = self.transport.run([
                    ask(ALIGN, "setTargetCoords", "dd", *place),
                    ask(ALIGN, "setSolverAction", "i", str(_SLEW_TO_TARGET)),
                    ask(ALIGN, "captureAndSolve"),
                ])[-1]
                if started.value is not True:
                    self._fail("Ekos took no picture")
                    self._wait()
                elif self._follow(old, tries):
                    return True
            return False
        finally:
            self.context.own_alignment = (began_at, time.time())

    def _follow(self, old: SkyPosition | None, tries: int) -> bool:
        """Follow Ekos until it has centered the target, or gives up.

        Parameters
        ----------
        old : `SkyPosition` or `None`
            The solution of an earlier picture, which Ekos still gives.
        tries : `int`
            Most pictures.

        Returns
        -------
        is_centered : `bool`
            `False` when Ekos found no solution, no try is left, or the mount
            was stopped.

        Raises
        ------
        ExternalServiceError
            If the telescope computer was out of reach for too long.
        HardwareError
            If the alignment was stopped in Ekos, or the mount was stopped
            because it went too low.
        """
        last_news = answered = time.monotonic()
        near: SkyPosition | None = None
        while True:
            if self.is_stopped():
                self._end_after_stop()
                return False
            if self._went_too_low():
                _abort(self.transport)
                raise HardwareError("The mount went too low during the alignment and was stopped.")
            try:
                # The status first: a solution is there once Ekos has ended.
                status, solution, reason = self.transport.run([
                    read_property(ALIGN, "status"),
                    ask(ALIGN, "getSolutionResult"),
                    ask(ALIGN, "lastFailReason"),
                ])
            except ExternalServiceError as error:
                logger.debug("The telescope did not answer: %s", error)
                if time.monotonic() - answered > _LINK_SECONDS:
                    raise
                self._wait()
                continue
            answered = time.monotonic()
            found = _solution(solution.value)
            is_complete = status.ok and status.value == _COMPLETE
            if found is not None and (found != old or (is_complete and near is None)):
                if near is not None:
                    # It looked near enough, and still Ekos went on.
                    self._note(near, is_centered=False)
                old, last_news, near = found, answered, found
                if not is_complete and self._error_of(found) > self.accuracy_arcsec:
                    self._note(found, is_centered=False)
                    near = None
            if is_complete and near is not None:
                self._note(near, is_centered=True)
                return True
            if self.tried >= tries:
                _abort(self.transport)
                return False
            if status.ok and status.value not in _BUSY:
                if status.value == _ABORTED:
                    raise HardwareError("The alignment was stopped in the telescope's software.")
                self._fail("no plate solution")
                return False
            if _gave_up(reason):
                _abort(self.transport)
                self._fail("no plate solution, and no star in the picture")
                return False
            if answered - last_news > _TRY_SECONDS:
                _abort(self.transport)
                self._fail("Ekos did not finish in time")
                return False
            self._wait()

    def look(self) -> float | None:
        """Take one picture without a slew, and give how far off it points.

        Ekos is then set back to slewing to the target, as it was.

        Returns
        -------
        error_arcsec : `float` or `None`
            `None` when nothing was solved, or the mount was stopped.
        """
        old = _solution(self.transport.run([ask(ALIGN, "getSolutionResult")])[0].value)
        started = self.transport.run([
            ask(ALIGN, "setSolverAction", "i", str(_SOLVE_ONLY)),
            ask(ALIGN, "captureAndSolve"),
        ])[-1]
        try:
            if started.value is not True:
                return None
            was_busy = False
            end = time.monotonic() + _CHECK_SECONDS
            while time.monotonic() < end and not self.is_stopped():
                self._wait()
                status, solution = self.transport.run([
                    read_property(ALIGN, "status"),
                    ask(ALIGN, "getSolutionResult"),
                ])
                found = _solution(solution.value)
                was_busy = was_busy or (status.ok and status.value in _BUSY)
                # A solution can equal the one before, to the last digit.
                is_new = found is not None and (was_busy or found != old)
                if status.ok and status.value == _COMPLETE and is_new:
                    return self._error_of(found)
                if status.ok and status.value in (_FAILED, _ABORTED):
                    return None
            _abort(self.transport)
            return None
        finally:
            self.transport.run([ask(ALIGN, "setSolverAction", "i", str(_SLEW_TO_TARGET))])

    def _error_of(self, found: SkyPosition) -> float:
        """Give how far a picture is from the target.

        Returns
        -------
        error_arcsec : `float`
            The angle between the two.
        """
        return angular_separation_arcsec(
            self.position.ra_deg, self.position.dec_deg, found.ra_deg, found.dec_deg
        )

    def _note(self, found: SkyPosition, *, is_centered: bool) -> None:
        """Store one solved picture as an alignment attempt.

        Parameters
        ----------
        found : `SkyPosition`
            Where the picture points.
        is_centered : `bool`
            Whether Ekos took it as near enough.
        """
        self.tried += 1
        # The stored offset runs from the target to where the picture points.
        to_target = signed_offset_components_arcsec(
            found.ra_deg, found.dec_deg, self.position.ra_deg, self.position.dec_deg
        )
        error = self._error_of(found)
        self.context.records.record_alignment_attempt({
            "status": "aligned" if is_centered else "warning",
            "timestamp": time.time(),
            "target_name": self.target_name,
            "delta_ra_arcsec": -to_target[0],
            "delta_dec_arcsec": -to_target[1],
            "pointing_error_arcsec": error,
            "ra": found.ra_deg,
            "dec": found.dec_deg,
            "force_record": True,
        })
        logger.info("Centering try %s: pointing error %.1f arcsec", self.tried, error)

    def _fail(self, why: str) -> None:
        """Store a try without a solution."""
        self.tried += 1
        self.context.records.record_alignment_attempt({
            "status": "failed",
            "timestamp": time.time(),
            "target_name": self.target_name,
        })
        logger.warning("Centering try %s failed: %s.%s", self.tried, why, _last_line(self.transport))

    def _wait(self) -> None:
        """Wait until the next look, or until the mount is stopped."""
        end = time.monotonic() + _POLL_SECONDS
        while time.monotonic() < end and not self.is_stopped():
            time.sleep(_STOP_POLL_SECONDS)

    def _end_after_stop(self) -> None:
        """End Ekos's alignment after the mount was stopped or parked.

        The stop went to the mount directly. Ekos may have sent a slew
        between the two, which its own abort does not end, so that is stopped
        too. After a park nothing more is sent: the park is watched by itself.
        """
        commands = self.context.mount_commands
        _abort(self.transport)
        logger.info("Centering was stopped after %s tries", self.tried)
        if self.context.motion_stop.by_park or self.context.mount_commands != commands:
            return
        is_moving = hardware_operations.mount_status(self.context).tracking_status in ("Slewing", "Parking")
        # Not when the user has sent the mount somewhere else meanwhile.
        if is_moving and self.context.mount_commands == commands:
            hardware_operations.stop_mount(self.context)

    def _went_too_low(self) -> bool:
        """Say whether the motion watch stopped the mount since the start.

        Returns
        -------
        was_stopped : `bool`
            `True` when it did. Ekos would only slew again.
        """
        read = getattr(self.context.driver, "last_safety_stop", None)
        at = getattr(read() if callable(read) else None, "at_unix", None)
        return isinstance(at, float) and at >= self.started_at


def _ready(context: ControlContext) -> DBusTransport:
    """Open Ekos, connect its devices, and refuse to disturb other work.

    Returns
    -------
    transport : `DBusTransport`
        The way to Ekos.

    Raises
    ------
    ConflictError
        With what to do first.
    ExternalServiceError
        If the telescope cannot be reached.
    """
    transport = transport_for(context)
    if transport is None:
        raise ExternalServiceError(_UNREACHABLE, report="status")
    if not is_open(transport):
        raise ConflictError(_CLOSED)
    night = look(transport)
    if night.is_active or darks_of(context, transport, night) is not None:
        raise ConflictError(_NIGHT)
    ekos_session.open_and_connect(context, transport, night)
    queue, aligning, reason = transport.run([
        ask(CAPTURE, "getSequenceQueueStatus"),
        read_property(ALIGN, "status"),
        ask(ALIGN, "lastFailReason"),
    ])
    if queue.value == "Running":
        raise ConflictError(_CAPTURING)
    if aligning.ok and aligning.value in _BUSY and not _gave_up(reason):
        raise ConflictError(_ALIGNING)
    return transport


def _gave_up(reason: Reply) -> bool:
    """Say whether Ekos has ended the last alignment without a solution.

    Its status tells this too, except after a picture without a single star:
    then it goes on saying that it works (KStars 3.8.6), and only the reason
    shows the end. A new alignment sets the reason back to zero.

    Parameters
    ----------
    reason : `Reply`
        The answer to ``lastFailReason``. An older KStars has no such call.

    Returns
    -------
    gave_up : `bool`
        `True` with a reason.
    """
    return reason.ok and isinstance(reason.value, int) and reason.value > 0


def _solution(value: Any) -> SkyPosition | None:
    """Read Ekos's answer about the last solved picture.

    Parameters
    ----------
    value : `object`
        The orientation, right ascension and declination in degrees (J2000).

    Returns
    -------
    position : `SkyPosition` or `None`
        `None` when nothing was solved since Ekos started, for which it gives
        a million below zero.
    """
    if not isinstance(value, list) or len(value) != 3:
        return None
    _, ra_deg, dec_deg = value
    if not -90.0 <= dec_deg <= 90.0:
        return None
    return SkyPosition(ra_deg=float(ra_deg) % 360.0, dec_deg=float(dec_deg))


def _abort(transport: DBusTransport) -> None:
    """End Ekos's alignment."""
    try:
        transport.run([ask(ALIGN, "abort")])
    except (AstrometricsError, OSError) as error:
        logger.warning("The alignment could not be ended in Ekos: %s", error)


def _last_line(transport: DBusTransport) -> str:
    """Read the last thing the alignment tool wrote, for the log.

    Returns
    -------
    text : `str`
        A sentence, or an empty string.
    """
    try:
        lines = transport.run([read_property(ALIGN, "logText")])[0].value
    except AstrometricsError, OSError:
        return ""
    if not isinstance(lines, list) or not lines:
        return ""
    # Newest first, each with its time before a space.
    return f" It says: {str(lines[0]).partition(' ')[2].strip()}"
