"""Purpose: Stop the mount by itself before it points too low.

Description: The gate checks a move before it starts. Two kinds of motion
can still reach the horizon later: a hand move, which goes on until someone
stops it, and tracking, which follows a target as it sets. This watch
belongs to the INDI client. It wakes when the client sends something that
moves a mount, looks at each position the mount reports, and sends the stop
itself. Nothing above the client has to stay alive for that.

- **Hand move:** mounts do not say how fast they turn. So the watch assumes
  the fastest speed since the last report, and ends the move before the
  telescope could have reached the lowest altitude. A move that raises a low
  telescope may go on while the reports show that it rises.
- **Tracking and slews:** the watch works out where the mount points now, and
  stops it at the lowest altitude. It keeps asking until the mount reports
  that it stands still.
- **Parking:** the floor rule waits while the mount reports that it parks,
  because a park may end level with the horizon.
- **The Sun:** without a confirmed solar filter, a hand move ends at the edge
  of the zone around the Sun, in the same way as at the horizon, and so does
  a slew that left its path. One that begins inside may lead out. Tracking is
  not stopped there: a telescope that follows a star keeps its distance from
  the Sun, and one that stands still lets the Sun come closer.

One more fault it ends: a slew that never does. A guide pulse that ends in the
middle of a very short slew makes an EQMod driver track again, and it then
waits for a motor that never stops. No program notices, and the night stands
still. So a mount that says for a minute that it slews, and does not move, is
stopped and set to track again. This holds for the slews of every program,
because Ekos sends most of them.

It stops a mount only for the horizon, never at the meridian: a meridian flip
is for the code that runs the night. It follows only motion that this client
started, each mount on its own. When the connection is lost it asks for a new
one.

In monitor mode the app sends no command, not even a stop. When the mode is
switched on, the client first ends a hand move that still runs (`hand_moves`),
because nobody could end it afterwards. Then `set_commands_allowed` makes the
watch let go: it only logs when
a mount it was following nears the horizon, and it does not take that mount
back when the mode is switched off again.
"""

import logging
import math
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from typing import Protocol

from wayfindinglib.drivers.request_time import asked_at

from .motion_gate import SHORTEST_JOG_SECONDS, MotionGate
from .mount_writes import MOTION_PROPERTIES, PendingWrite, WriteKind

__all__ = ["MotionWatch", "MountStopper", "SafetyStop"]

logger = logging.getLogger(__name__)

_JOG_TICK_SECONDS = 0.1
_SLEW_TICK_SECONDS = 0.25
_LONGEST_TICK_SECONDS = 30.0
_REPEAT_STOP_SECONDS = 1.0

_SETTLE_SECONDS = 3.0
"""Time a mount gets to report that it moves, after it was told to."""

_RISING_SILENCE_SECONDS = 2.0
"""A rising hand move ends when the mount is silent this long."""

# TODO(#357): remove when the mount driver no longer hangs after a guide pulse
# inside a tiny slew.
_STUCK_SECONDS = 60.0
"""How long a mount may say that it slews without moving."""

_STUCK_LOOK_SECONDS = 1.0
"""Time between two looks at a slew."""

_MOVED_DEG = 0.02
"""A smaller change of the position in that time is no motion. The slowest
hand move covers ten times as much."""

_LOWER_THAN_START_DEG = 0.5
"""A move that starts at or below the floor ends when it sinks this far below
its start. Once it is this far above the floor, the usual rule holds. The same
goes for a move that starts near the Sun and comes closer."""


class MountStopper(Protocol):
    """What the watch needs from the client."""

    def stop_hand_move(self, device_name: str) -> None:
        """End a hand move; tracking goes on."""

    def stop_all_motion(self, device_name: str) -> None:
        """End every motion, and turn tracking off."""

    def turn_tracking_on(self, device_name: str, asked: int) -> None:
        """Let the mount follow the sky, if safe and not stopped since."""

    def reconnect_for_watch(self) -> bool:
        """Say whether the server is connected, and try to connect if not."""


@dataclass(frozen=True)
class SafetyStop:
    """One stop that the watch sent.

    Attributes
    ----------
    device_name : `str`
        The mount.
    motion : `str`
        ``"hand move"`` or ``"tracking or slew"``.
    altitude_deg : `float` or `None`
        The altitude at the time, `None` when it was not known.
    limit_deg : `float`
        The lowest altitude allowed.
    at_unix : `float`
        When, in seconds since 1970.
    """

    device_name: str
    motion: str
    altitude_deg: float | None
    limit_deg: float
    at_unix: float


@dataclass
class _Followed:
    """The motion of one mount.

    A new command makes a new record, so a look that started before it never
    ends the watch of the new motion.

    Attributes
    ----------
    moving_since : `float`
        When the last command that moves the mount went out.
    jog_started : `dict` [`str`, `float`]
        When each axis of a hand move started.
    low_start_deg : `float` or `None`
        The altitude at the start, for a motion that started too low.
    near_start_deg : `float` or `None`
        The distance from the zone around the Sun at the start, for a motion
        that started in it or at its edge.
    park_sent_at : `float` or `None`
        When a park went out, until the mount answered it.
    stop_sent_at : `float` or `None`
        When the watch last asked for a full stop.
    resumed : `bool`
        Whether this was taken over from a client that is gone.
    released : `bool`
        Whether monitor mode was switched on since: nothing may be sent.
    """

    moving_since: float
    jog_started: dict[str, float] = field(default_factory=dict)
    low_start_deg: float | None = None
    near_start_deg: float | None = None
    park_sent_at: float | None = None
    stop_sent_at: float | None = None
    resumed: bool = False
    released: bool = False


@dataclass
class _Slew:
    """A slew as the mount reports it, whoever sent it.

    Attributes
    ----------
    since : `float`
        When the mount last moved, on the clock that only counts forward.
    place : `tuple` [`float`, `float`, `float`]
        Where it was then, as `MotionGate.reported_place` gives it.
    track_asked : `int` or `None`
        When the watch ended it, by `request_time.asked_at`, if the mount is
        to track again. A stop that a person asks for later wins.
    """

    since: float
    place: tuple[float, float, float]
    track_asked: int | None = None


class MotionWatch:
    """Follow the motion this client started and stop it at the floor."""

    def __init__(self, gate: MotionGate, stopper: MountStopper) -> None:
        """Set up the watch. Its thread starts with the first motion.

        Parameters
        ----------
        gate : `MotionGate`
            Knows the limits and where the mounts point.
        stopper : `MountStopper`
            Sends the stops.
        """
        self._gate = gate
        self._stopper = stopper
        self._lock = threading.Lock()
        self._stop_lock = threading.Lock()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._closed = False
        self._commands_allowed = True
        self._followed: dict[str, _Followed] = {}
        self._slewing: set[str] = set()
        self._slews: dict[str, _Slew] = {}
        self._reported_names: tuple[str, ...] = ()
        self.on_followed_change: Callable[[tuple[str, ...]], None] | None = None
        """Called with the names of the mounts the watch may stop, when they
        change. The owner of a worker process keeps them for a restart."""
        self.last_stop: SafetyStop | None = None

    # ------------------------------------------------------------------
    # What the client tells the watch
    # ------------------------------------------------------------------

    def before_send(self, write: PendingWrite, kind: WriteKind) -> None:
        """Start to watch a motion, just before its command goes out.

        Parameters
        ----------
        write : `PendingWrite`
            The write that is about to be sent.
        kind : `WriteKind`
            What it does.
        """
        moving = (WriteKind.COORDINATES, WriteKind.JOG, WriteKind.TRACKING_ON, WriteKind.UNPARK)
        name = write.device_name
        if kind is WriteKind.PARK:
            with self._lock:
                state = self._followed.get(name)
                if state is not None:
                    state.park_sent_at = state.moving_since = time.monotonic()
            return
        if kind not in moving:
            return
        position = self._gate.last_known_position(name)
        too_low = False
        if position is not None and kind is WriteKind.JOG:
            too_low = self._gate.seconds_to_floor(position.altitude_deg, axes=2) < SHORTEST_JOG_SECONDS
        elif position is not None:
            too_low = position.altitude_deg < self._gate.limits().floor_deg + _LOWER_THAN_START_DEG
        distance = self._gate.degrees_from_sun_zone(name)
        if distance is not None and kind is WriteKind.JOG:
            is_near = self._gate.seconds_to_sun(distance, axes=2) < SHORTEST_JOG_SECONDS
        else:
            is_near = distance is not None and distance < 0.0
        with self._lock:
            now = time.monotonic()
            before = self._followed.get(name)
            state = _Followed(now, released=not self._commands_allowed)
            if before is not None:
                state.jog_started = dict(before.jog_started)
            if kind is WriteKind.JOG:
                state.jog_started[write.property_name] = now
            if position is not None and too_low:
                state.low_start_deg = position.altitude_deg
            if is_near:
                state.near_start_deg = distance
            self._followed[name] = state
        self._start()

    def after_send(self, write: PendingWrite, kind: WriteKind) -> None:
        """Note the end of a hand move after it went out.

        Parameters
        ----------
        write : `PendingWrite`
            The write that was sent.
        kind : `WriteKind`
            What it does.
        """
        if kind is not WriteKind.STOP:
            return
        with self._lock:
            state = self._followed.get(write.device_name)
            if state is None:
                return
            if write.property_name in MOTION_PROPERTIES:
                state.jog_started.pop(write.property_name, None)
            elif "ABORT" in write.property_name:
                state.jog_started.clear()

    def hand_move_is_on(self, device_name: str) -> bool:
        """Say whether this client started a hand move that still runs.

        Parameters
        ----------
        device_name : `str`
            The mount.

        Returns
        -------
        is_on : `bool`
            `True` until the move of both axes was stopped.
        """
        with self._lock:
            state = self._followed.get(device_name)
            return state is not None and bool(state.jog_started)

    def hand_moves(self) -> list[str]:
        """Return the mounts that this client still moves by hand.

        Returns
        -------
        names : `list` [`str`]
            Their names. A mount that was let go is left out. For one taken
            over from an earlier client, the mount's own report counts too.
        """
        with self._lock:
            states = {name: state for name, state in self._followed.items() if not state.released}
        return sorted(
            name
            for name, state in states.items()
            if state.jog_started or (state.resumed and self._gate.hand_moves_reported(name))
        )

    def notice_position(self, device_name: str) -> None:
        """Look at once, because the mount reported a new position.

        A mount can move in ways its state does not show, so the watch never
        relies on its own timer alone.

        Parameters
        ----------
        device_name : `str`
            The mount.
        """
        if device_name not in self._slewing and self._gate.is_slewing(device_name):
            self._slewing.add(device_name)
            self._start()
        elif device_name in self._followed:
            self._wake.set()

    def followed(self) -> tuple[str, ...]:
        """Return the mounts that the watch would stop.

        Returns
        -------
        names : `tuple` [`str`, ...]
            Their names.
        """
        with self._lock:
            return tuple(sorted(name for name, state in self._followed.items() if not state.released))

    @property
    def commands_allowed(self) -> bool:
        """Whether the app may command the mount; `False` in monitor mode."""
        return self._commands_allowed

    def set_commands_allowed(self, allowed: bool) -> None:
        """Take over whether the app may command the mount.

        When this returns, the watch sends nothing more to the mounts it was
        following, whatever happens later.

        Parameters
        ----------
        allowed : `bool`
            `False` in monitor mode.
        """
        # Waits for a stop that is going out, so none follows the change.
        with self._stop_lock, self._lock:
            self._commands_allowed = allowed
            if not allowed:
                for state in self._followed.values():
                    state.released = True
        self._report_change()

    def resume(self, device_names: Iterable[str]) -> None:
        """Follow mounts that a client before this one had set in motion.

        Parameters
        ----------
        device_names : `~collections.abc.Iterable` [`str`]
            The mounts. One that turns out to stand still is dropped.
        """
        with self._lock:
            if not self._commands_allowed:
                return
            for name in device_names:
                self._followed.setdefault(name, _Followed(time.monotonic(), resumed=True))
        self._start()

    def adopt(self, previous: MotionWatch) -> None:
        """Go on with what an older client's watch was following.

        Parameters
        ----------
        previous : `MotionWatch`
            The watch of the client that this one replaces.
        """
        with previous._lock:
            states = dict(previous._followed)
            allowed = previous._commands_allowed
        self.last_stop = previous.last_stop
        with self._lock:
            self._commands_allowed = allowed
            self.on_followed_change = previous.on_followed_change
            self._reported_names = previous._reported_names
            for name, state in states.items():
                self._followed[name] = replace(state, moving_since=time.monotonic(), resumed=True)
        if states:
            self._start()

    def close(self) -> None:
        """End the thread, when the client is dropped."""
        self._closed = True
        self._wake.set()

    def _start(self) -> None:
        """Make sure the thread runs, and let it look at once."""
        with self._lock:
            if self._thread is None and not self._closed:
                self._thread = threading.Thread(target=self._run, name="MotionWatch", daemon=True)
                self._thread.start()
        self._report_change()
        self._wake.set()

    def _report_change(self) -> None:
        """Tell the owner which mounts are followed, when that changed."""
        names = self.followed()
        if names != self._reported_names:
            self._reported_names = names
            if self.on_followed_change is not None:
                self.on_followed_change(names)

    # ------------------------------------------------------------------
    # The watch itself
    # ------------------------------------------------------------------

    def _run(self) -> None:
        """Look at the mounts again and again until the client is closed."""
        while not self._closed:
            try:
                wait = self.look()
            except Exception:
                # The watch must outlive any fault, or the mount would go on
                # unwatched. It is logged, and the next look comes soon.
                logger.exception("Watching the mount's altitude failed; trying again")
                wait = _REPEAT_STOP_SECONDS
            self._wake.wait(wait)
            self._wake.clear()

    def look(self) -> float | None:
        """Look at each followed mount once, and stop it if it is too low.

        Returns
        -------
        wait_seconds : `float` or `None`
            Time until the next look. `None` when nothing is followed.
        """
        with self._lock:
            states = dict(self._followed)
        if any(not state.released for state in states.values()) and not self._stopper.reconnect_for_watch():
            return _REPEAT_STOP_SECONDS
        waits = [self._look_at(name, state) for name, state in states.items()]
        waits += [self._look_at_slew(name) for name in tuple(self._slewing)]
        self._report_change()
        return min((wait for wait in waits if wait is not None), default=None)

    def _look_at_slew(self, name: str) -> float | None:
        """End a slew that says it goes on while nothing moves.

        Parameters
        ----------
        name : `str`
            The mount.

        Returns
        -------
        wait_seconds : `float` or `None`
            Time until the next look, `None` when no slew goes on.
        """
        now = time.monotonic()
        slew = self._slews.get(name)
        with self._lock:
            followed = self._followed.get(name)
            by_hand = followed is not None and bool(followed.jog_started)
        if not self._gate.is_slewing(name):
            self._slewing.discard(name)
            self._slews.pop(name, None)
            with self._stop_lock:
                if slew is not None and slew.track_asked is not None and self._commands_allowed:
                    self._stopper.turn_tracking_on(name, slew.track_asked)
            return None
        # A park moves little near its end, and a hand move may be as slow
        # as the sky.
        place = self._gate.reported_place(name, now - _STUCK_SECONDS / 2.0)
        if (
            place is None
            or by_hand
            or not self._commands_allowed
            or self._gate.hand_moves_reported(name)
            or self._gate.is_parking(name)
            or self._gate.is_parked(name)
        ):
            self._slews.pop(name, None)
        elif slew is None or _has_moved(slew.place, place):
            self._slews[name] = _Slew(now, place)
        elif now - slew.since >= _STUCK_SECONDS:
            logger.warning(
                "%s says that it slews, but it has not moved for %.0f s. Stopping it, so that it can go on.",
                name,
                _STUCK_SECONDS,
            )
            tracks = self._gate.tracks_after_slew(name)
            self._slews[name] = _Slew(now, place)
            with self._stop_lock:
                if self._commands_allowed:
                    self._stopper.stop_all_motion(name)
                    self._slews[name].track_asked = asked_at() if tracks else None
        return _STUCK_LOOK_SECONDS

    def _look_at(self, name: str, state: _Followed) -> float | None:
        """Look at one mount.

        Parameters
        ----------
        name : `str`
            The mount.
        state : `_Followed`
            Its motion.

        Returns
        -------
        wait_seconds : `float` or `None`
            Time until the next look, `None` when it is not followed any more.
        """
        heard_at = self._gate.readings.last_message_at(name)
        # Only what the mount said after it had time to act tells whether it
        # moves. A silent mount may still get the command.
        settled = heard_at is not None and heard_at > state.moving_since + _SETTLE_SECONDS
        if self._is_parking(name, state):
            if settled and self._gate.is_parked(name):
                self._forget(name, state)
                return None
            return _SLEW_TICK_SECONDS
        if state.resumed and not state.jog_started:
            state.jog_started = self._gate.hand_moves_reported(name)
        position = self._gate.last_known_position(name)
        altitude = position.altitude_deg if position is not None else None
        if state.jog_started:
            return self._look_at_jog(name, state, altitude)
        return self._look_at_tracking(name, state, altitude, settled)

    def _is_parking(self, name: str, state: _Followed) -> bool:
        """Say whether the mount parks or is parked, so the floor rule waits.

        Parameters
        ----------
        name : `str`
            The mount.
        state : `_Followed`
            Its motion.

        Returns
        -------
        is_parking : `bool`
            Right after a park went out it is taken as accepted until the
            mount answers, for at most `_SETTLE_SECONDS`.
        """
        reading = self._gate.readings.get(name, "TELESCOPE_PARK")
        sent_at = state.park_sent_at
        if sent_at is not None and (reading is None or reading.monotonic <= sent_at):
            return time.monotonic() - sent_at <= _SETTLE_SECONDS
        return self._gate.is_parking(name) or self._gate.is_parked(name)

    def _forget(self, name: str, state: _Followed) -> None:
        """Stop following a mount, unless a new command came meanwhile.

        Parameters
        ----------
        name : `str`
            The mount.
        state : `_Followed`
            The motion that has ended.
        """
        with self._lock:
            if self._followed.get(name) is state:
                del self._followed[name]

    def _look_at_jog(self, name: str, state: _Followed, altitude: float | None) -> float | None:
        """Decide whether a hand move has to end now.

        Parameters
        ----------
        name : `str`
            The mount.
        state : `_Followed`
            Its motion.
        altitude : `float` or `None`
            Its altitude at the last report.

        Returns
        -------
        wait_seconds : `float` or `None`
            Time until the next look.
        """
        with self._lock:
            starts = list(state.jog_started.values())
        if not starts:
            return _JOG_TICK_SECONDS
        reading = self._gate.readings.get(name, "EQUATORIAL_EOD_COORD")
        now = time.monotonic()
        unseen = now - max(min(starts), reading.monotonic if reading is not None else 0.0)
        low_start = state.low_start_deg
        if altitude is None:
            must_end = True
        elif low_start is None:
            must_end = self._gate.seconds_to_floor(altitude, axes=len(starts)) <= unseen
        else:
            must_end = altitude < low_start - _LOWER_THAN_START_DEG or unseen > _RISING_SILENCE_SECONDS
            if self._gate.seconds_to_floor(altitude, axes=2) > _RISING_SILENCE_SECONDS:
                # High enough now: from here the usual rule holds.
                state.low_start_deg = None
        if self._jog_nears_sun(name, state, len(starts), unseen):
            must_end = True
        if must_end and not self._stop(name, state, "hand move", altitude, self._stopper.stop_hand_move):
            return None
        return _JOG_TICK_SECONDS

    def _jog_nears_sun(self, name: str, state: _Followed, axes: int, unseen: float) -> bool:
        """Say whether a hand move has to end because of the Sun.

        Parameters
        ----------
        name : `str`
            The mount.
        state : `_Followed`
            Its motion.
        axes : `int`
            How many axes turn.
        unseen : `float`
            Seconds of motion since the last report.

        Returns
        -------
        must_end : `bool`
            `False` with a confirmed solar filter.
        """
        distance = self._gate.degrees_from_sun_zone(name)
        if distance is None or self._gate.solar_filter_is_confirmed(name):
            return False
        near_start = state.near_start_deg
        if near_start is None:
            return self._gate.seconds_to_sun(distance, axes=axes) <= unseen
        if self._gate.seconds_to_sun(distance, axes=2) > _RISING_SILENCE_SECONDS:
            # Far enough now: from here the usual rule holds.
            state.near_start_deg = None
        return distance < near_start - _LOWER_THAN_START_DEG or unseen > _RISING_SILENCE_SECONDS

    def _slew_nears_sun(self, name: str, state: _Followed) -> bool:
        """Say whether a slew has to end because it came close to the Sun.

        Its path was checked before, so this is a mount that left it.

        Parameters
        ----------
        name : `str`
            The mount.
        state : `_Followed`
            Its motion.

        Returns
        -------
        must_end : `bool`
            `False` with a confirmed solar filter, and while the slew leads
            away from the Sun.
        """
        distance = self._gate.degrees_from_sun_zone(name)
        if distance is None or distance >= 0.0:
            return False
        nearest = 0.0 if state.near_start_deg is None else state.near_start_deg - _LOWER_THAN_START_DEG
        return distance < nearest and not self._gate.solar_filter_is_confirmed(name)

    def _look_at_tracking(
        self, name: str, state: _Followed, altitude: float | None, settled: bool
    ) -> float | None:
        """Decide whether tracking or a slew has to end now.

        Parameters
        ----------
        name : `str`
            The mount.
        state : `_Followed`
            Its motion.
        altitude : `float` or `None`
            Its altitude now.
        settled : `bool`
            Whether the mount has reported since it had time to act.

        Returns
        -------
        wait_seconds : `float` or `None`
            Time until the next look, `None` when the mount stands still.
        """
        slewing = self._gate.is_slewing(name)
        if settled and not slewing:
            self._gate.warn_if_side_was_kept(name)
            if self._gate.is_tracking(name) is False:
                self._forget(name, state)
                return None
        if altitude is None:
            return _REPEAT_STOP_SECONDS
        floor = self._gate.slew_floor(name) if slewing else self._gate.limits().floor_deg
        if state.low_start_deg is not None and altitude >= floor + _LOWER_THAN_START_DEG:
            state.low_start_deg = None
        lowest = floor
        just_sent = time.monotonic() - state.moving_since <= _SETTLE_SECONDS
        if state.low_start_deg is not None and (slewing or just_sent):
            lowest = min(floor, state.low_start_deg - _LOWER_THAN_START_DEG)
        if altitude < lowest or (slewing and self._slew_nears_sun(name, state)):
            if not self._stop(name, state, "tracking or slew", altitude, self._stopper.stop_all_motion):
                return None
            return _REPEAT_STOP_SECONDS
        if slewing or not settled:
            return _SLEW_TICK_SECONDS
        remaining = self._gate.seconds_until_target_sets(name)
        if remaining is None:
            return _LONGEST_TICK_SECONDS
        return min(_LONGEST_TICK_SECONDS, max(_SLEW_TICK_SECONDS, remaining))

    def _stop(
        self,
        name: str,
        state: _Followed,
        motion: str,
        altitude: float | None,
        send: Callable[[str], None],
    ) -> bool:
        """Send a stop, or in monitor mode only log and let go.

        Parameters
        ----------
        name : `str`
            The mount.
        state : `_Followed`
            Its motion.
        motion : `str`
            What is stopped, as for `SafetyStop`.
        altitude : `float` or `None`
            Its altitude now.
        send : `~collections.abc.Callable`
            Sends the stop.

        Returns
        -------
        is_followed : `bool`
            `False` when the watch has let go of the mount.
        """
        floor = self._gate.limits().floor_deg
        height = "unknown" if altitude is None else f"{altitude:.1f}"
        distance, near_sun = self._gate.degrees_from_sun_zone(name), ""
        if distance is not None and distance < 90.0:
            near_sun = f" It is {distance:.1f} degrees from the zone around the Sun."
        with self._stop_lock:
            if state.released:
                logger.warning(
                    "%s is close to a limit in a %s: altitude %s degrees, lowest allowed %.1f.%s The app "
                    "does not stop it, because monitor mode was switched on.",
                    name,
                    motion,
                    height,
                    floor,
                    near_sun,
                )
                self._forget(name, state)
                return False
            if state.stop_sent_at is None or motion == "hand move":
                self.last_stop = SafetyStop(name, motion, altitude, floor, time.time())
                logger.warning(
                    "Stopped the %s of %s: altitude %s degrees, lowest allowed %.1f.%s",
                    motion,
                    name,
                    height,
                    floor,
                    near_sun,
                )
            state.stop_sent_at = time.monotonic()
            send(name)
        return True


def _has_moved(before: tuple[float, float, float], now: tuple[float, float, float]) -> bool:
    """Say whether a mount went from one place to another.

    Parameters
    ----------
    before, now : `tuple` [`float`, `float`, `float`]
        Two places, as `MotionGate.reported_place` gives them.

    Returns
    -------
    has_moved : `bool`
        `False` when it only followed the sky, or only stood still.
    """
    turns = [abs((new - old + 180.0) % 360.0 - 180.0) for old, new in zip(before[:2], now[:2], strict=True)]
    across = min(turns) * math.cos(math.radians(min(abs(now[2]), 90.0)))
    return max(across, abs(now[2] - before[2])) > _MOVED_DEG
