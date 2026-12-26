"""Purpose: The observing session: Start, Pause, Next target, Stop and Park.

Description: The app runs tonight's schedule through this service, and the
desktop app and a phone read the same state from it. Starting calls the
library's `observatory.start` on a thread of its own and answers as soon as the
run is in the job list, or with the reason when the library refuses it.
Pausing and stopping go straight to the library, so they work while the thread
waits. While a session runs or is paused, the other commands of the telescope
and the camera are refused (`refuse_if_locked`): going on after a pause does
not align again, so a moved telescope would take pictures of the wrong place.

The state is the library's report of the night on the telescope, or, while the
app takes the pictures itself, what the run, tonight's schedule and the last
polled telescope status show. Either way a restart of the backend reads it
again. The rules are in `backend.services.observatory.session_rules`. The
schedule itself is read and changed through the plan service.
"""

import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from astrometricslib.arguments import observing_night_id
from astrometricslib.exceptions import AstrometricsError, ConflictError, PermissionDeniedError
from astrometricslib.jobs import report_started_jobs
from backend.services.error_logging import log_failure
from backend.services.observatory.plan_service import PlanService
from backend.services.observatory.session_rules import (
    CHECKING_MESSAGE,
    GOING_PHASES,
    LOCKED_MESSAGE,
    PLAN_LOCKED_MESSAGE,
    SessionExposure,
    SessionState,
    SessionStep,
    is_locked_command,
    is_plan_change,
    session_actions,
    session_phase,
    step_label,
    wait_label,
)
from backend.services.observatory.setup_clock import SETUP_STEPS, SetupClock
from wayfindinglib import Wayfinder

logger = logging.getLogger(__name__)

START_WAIT_SECONDS = 10.0
"""The longest wait for a run to start or to be refused before the app gets
its answer. Both take well under a second on an idle computer."""

RUNNING_READ_SECONDS = 10.0
"""How old the read of tonight's schedule may be while a session runs."""

IDLE_READ_SECONDS = 30.0
"""The same with no session. A change of the plan through the app is read at
once."""

_RUN_CAPABILITIES = ("MOUNT_CONTROL", "CAPTURE_ORCHESTRATION")
"""What the app must be in charge of to run a session."""


_SKIPPED = "Skipped"
"""The library's word for a target you skipped, which no later run takes."""


def _frames_left(observation: Any) -> bool:
    """Say whether an observation still has pictures to take.

    Parameters
    ----------
    observation : `Observation`
        One observation of tonight's schedule.

    Returns
    -------
    has_frames_left : `bool`
        `True` when it has exposures and is not complete, or has darks left.
    """
    if getattr(observation, "reason", "") == _SKIPPED:
        return False
    if observation.status != "complete":
        return bool(observation.plan.exposures)
    # Complete means the pictures of the sky: darks may still be to take.
    rows = getattr(getattr(observation, "remaining", None), "exposures", None) or ()
    return any(row.frames_taken < row.frames_planned for row in rows)


def _is_left_out(observation: Any) -> bool:
    """Say whether tonight's night will not come back to an observation.

    Parameters
    ----------
    observation : `Observation`
        One observation of tonight's schedule.

    Returns
    -------
    is_left_out : `bool`
        `True` when it was skipped, given up or not sent.
    """
    # Pictures are missing and yet no time is left: nothing more is taken.
    return (
        getattr(observation, "status", "") == "incomplete"
        and getattr(observation, "light_left_s", None) == 0
        and getattr(observation, "light_frames_taken", 0) < getattr(observation, "light_frames", 0)
    )


def _is_day(schedule: Any) -> bool:
    """Say whether the Sun is up, by the times of the night shown.

    Parameters
    ----------
    schedule : `ObservationSchedule` or `None`
        Tonight's schedule, with its sunset and sunrise.

    Returns
    -------
    is_day : `bool`
        `True` before that night's sunset and after its sunrise; `False`
        when the times are not known.
    """
    sunset = getattr(schedule, "sunset_utc", None)
    sunrise = getattr(schedule, "sunrise_utc", None)
    now = datetime.now(UTC)
    return (sunset is not None and now < sunset) or (sunrise is not None and now >= sunrise)


def _start_leaves(
    observations: list[Any], schedule: Any, is_offered: bool, given: frozenset[str] = frozenset()
) -> dict[str, Any]:
    """Say which confirmations a Start needs, so that apps ask before sending.

    Parameters
    ----------
    observations : `list` [`Observation`]
        Tonight's observations.
    schedule : `ObservationSchedule` or `None`
        Tonight's schedule.
    is_offered : `bool`
        Whether a Start that moves the mount is offered.
    given : `frozenset` [`str`], optional
        The confirmations already given for the paused night.

    Returns
    -------
    leaves : `dict`
        The ``start_*`` fields of `SessionState`.
    """
    # Darks alone move nothing, so they need no confirmation.
    lights = [item for item in observations if is_offered and _frames_left(item) and not _is_darks_only(item)]
    near = [item.target_id for item in lights if getattr(item, "problem_kind", None) == "near_sun"]
    if "solar_filter_attached" in given:
        near = []
    return {
        "start_needs_daylight": bool(lights) and "in_daylight" not in given and _is_day(schedule),
        "start_needs_solar_filter": bool(near),
        "start_near_sun": list(dict.fromkeys(near)),
    }


def _has_work_in_time(observations: list[Any], schedule: Any) -> bool:
    """Say whether a start would find something it can still take.

    Parameters
    ----------
    observations : `list` [`Observation`]
        Tonight's observations.
    schedule : `ObservationSchedule` or `None`
        Tonight's schedule, with the end of the dark and the darks left.

    Returns
    -------
    has_work : `bool`
        `True` with darks left, or with an observation that has frames left and
        whose first picture is expected before the dark ends.
    """
    if any(row.count > row.frames_taken for row in getattr(schedule, "night_darks", None) or []):
        return True
    # By day a start takes everything now, whatever the dark.
    end = None if _is_day(schedule) else getattr(schedule, "dark_ends_utc", None)
    is_past = end is not None and datetime.now(UTC) >= end

    def is_in_time(item: Any) -> bool:
        """Say whether one observation can start before the dark ends.

        Returns
        -------
        is_in_time : `bool`
            As above; `True` when the end of the dark is not known.
        """
        if end is None:
            return True
        start = getattr(item, "expected_start_utc", None)
        if start is None and getattr(item, "problem_kind", None) == "after_dawn":
            start = end
        return not is_past and (start is None or start < end)

    return any(_frames_left(item) and is_in_time(item) for item in observations)


def _is_darks_only(observation: Any) -> bool:
    """Say whether only dark frames of an observation are still to be taken.

    Parameters
    ----------
    observation : `Observation`
        One observation of tonight's schedule.

    Returns
    -------
    is_darks_only : `bool`
        `False` also when what is left of it is not known.
    """
    is_known = getattr(observation, "remaining", None) is not None
    return is_known and getattr(observation, "light_left_s", 0.0) <= 0


def _aligned_targets(state: SessionState, observations: list[Any]) -> list[str]:
    """List the targets whose alignment is known to have worked.

    Pictures are taken only after the telescope points at the target, so a
    large first error there was corrected.

    Parameters
    ----------
    state : `SessionState`
        The session.
    observations : `list` [`Observation`]
        Tonight's observations.

    Returns
    -------
    target_ids : `list` [`str`]
        The targets.
    """
    found = [
        item.target_id
        for item in observations
        if item.status == "complete"
        or (item.remaining is not None and any(row.frames_taken for row in item.remaining.exposures))
    ]
    if (
        _picture_step(state.step) in ("guiding", "imaging")
        and state.target_id
        and state.target_id not in found
    ):
        found.append(state.target_id)
    return found


def _exposure(row: Any) -> SessionExposure | None:
    """Give a row of exposures as the apps read it.

    Parameters
    ----------
    row : `object` or `None`
        A row with ``filter``, ``exposure_s``, ``frames_taken`` and
        ``frames_planned``.

    Returns
    -------
    exposure : `SessionExposure` or `None`
        The row, or `None` without one.
    """
    if row is None:
        return None
    return SessionExposure(
        # The short name, as the telescope's night gives it.
        filter=str(getattr(row.filter, "name", row.filter)),
        exposureS=row.exposure_s,
        framesTaken=row.frames_taken,
        framesPlanned=row.frames_planned,
    )


def _current_row(observation: Any) -> Any:
    """Give the first row of an observation with pictures left.

    Parameters
    ----------
    observation : `Observation`
        The current observation.

    Returns
    -------
    row : `RemainingExposure` or `None`
        The row, or `None`.
    """
    if observation.remaining is None:
        return None
    rows = observation.remaining.exposures
    return next((row for row in rows if row.frames_taken < row.frames_planned), None)


def _picture_step(step: str | None) -> str | None:
    """Read a dither as part of taking pictures, for all but the label.

    Returns
    -------
    step : `str` or `None`
        ``imaging`` in place of ``dithering``.
    """
    return "imaging" if step == "dithering" else step


def _step_of(status: dict[str, Any]) -> SessionStep:
    """Say what the telescope does, from the last polled status.

    Parameters
    ----------
    status : `dict`
        The answer of the telescope service.

    Returns
    -------
    step : `str`
        ``moving``, ``aligning``, ``imaging`` or ``waiting``. The status says
        nothing about focusing or the start of guiding.
    """
    if status.get("trackingStatus") == "Slewing":
        return "moving"
    if status.get("alignmentActive"):
        return "aligning"
    if str(status.get("cameraStatus") or "").lower().startswith(("exposing", "downloading")):
        return "imaging"
    return "waiting"


_START_SETTLE_S = 120.0
"""How long after a start the telescope may take to report its night."""

_NOT_OFFERED = {
    "pause": "The session can only be paused while pictures are being taken.",
    "skip": "There is no target to leave now.",
}
"""The words for a command the session does not offer at the moment."""

_SESSION_PATHS = {"observatory.pause": "pause", "observatory.skip": "skip"}
"""The library calls a script makes that are buttons of the session."""


class _LibraryRun:
    """Every call to the library about the run, in one place.

    A night that the telescope runs by itself is read from the ``session``
    part of `Observatory.get_status`. When the app takes the pictures itself
    (no program on the telescope computer to run the night), that report stays
    idle, so the session is worked out from the run's thread, tonight's
    schedule
    and the telescope status (`_derive`).
    """

    def __init__(self, wayfinder: Wayfinder, on_ended: Callable[[], None]) -> None:
        """Keep the Wayfinder whose observatory does the work.

        Parameters
        ----------
        wayfinder : `Wayfinder`
            The shared Wayfinder.
        on_ended : callable
            Called when the library's run call returns or fails.
        """
        self._wayfinder = wayfinder
        self._thread: threading.Thread | None = None
        self._reported = SessionState()
        self._reported_going = False
        self._reported_paused = False
        self._on_ended = on_ended
        self._has_ended = False
        self.is_starting = False
        """Set from the press of Start until the run call is under way."""
        self.failed = False
        """Whether the latest start was refused, or its run broke off."""
        # Whether the latest start is, so far, a run of the app itself.
        self._is_own_run = False
        # Set from a start until the telescope has taken its first job. Until
        # then what it reports is partly left over from the night before.
        self._is_taking = False
        self._taking_until = 0.0
        self.is_pausing = False
        """Whether the user asked to pause the latest run."""
        self.stop_requested = False
        """Whether a stop of the latest run is under way."""
        self.ended_reason = ""
        """Why the latest run broke off or was held back, for the user."""

    @property
    def reported(self) -> SessionState:
        """The library's latest report of the telescope's night."""
        return self._reported

    @property
    def dark_folder_wanted(self) -> bool:
        """Whether the session takes or waits for its darks."""
        return self._reported.target_name == "Darks"

    @property
    def can_skip(self) -> bool:
        """Whether the current target can be ended for good."""
        return self._reported_going and not self.is_taking

    @property
    def can_pause(self) -> bool:
        """Whether a pause would be taken now.

        A night on the telescope can only be paused while it takes a picture.
        """
        if getattr(self, "is_taking", False):
            return False
        return not self._reported_going or _picture_step(self._reported.step) == "imaging"

    @property
    def is_taking(self) -> bool:
        """Say whether a start is still waiting for its first job.

        A night the telescope does not report within `_START_SETTLE_S` is a
        run of the app itself, which this does not hold back.
        """
        if not getattr(self, "_is_taking", False):
            return False
        return self._reported_going or time.monotonic() < self._taking_until

    @property
    def is_night_reported(self) -> bool:
        """Say whether the telescope reports a night of its own."""
        return self._reported_going

    @property
    def is_pause_planned(self) -> bool:
        """Say whether a pause is asked for and has not yet taken place."""
        return self._reported.state == "pausing"

    def is_call_running(self) -> bool:
        """Report whether the library's run call has not returned.

        Returns
        -------
        is_call_running : `bool`
            `True` while this app takes the pictures itself, or while the
            telescope has not accepted the plan yet.
        """
        return self.is_starting or (
            self._thread is not None and self._thread.is_alive() and not self._has_ended
        )

    def is_going(self) -> bool:
        """Report whether a session runs now. It reads no device.

        Returns
        -------
        is_going : `bool`
            From the library's last report, or from the run's thread.
        """
        return self._reported_going or self.is_call_running()

    def holds(self) -> bool:
        """Report whether the telescope belongs to a session. It reads nothing.

        Returns
        -------
        holds : `bool`
            `True` while a session runs, or the telescope's night is paused.
        """
        return self.is_going() or self._reported_paused

    def refresh(self) -> None:
        """Read the night that the telescope runs from the library."""
        try:
            session = self._wayfinder.observatory.get_status(parts=["session"]).session
        except (AstrometricsError, OSError, RuntimeError) as error:
            # A computer that cannot be reached is a status, not an error.
            logger.debug("Could not read the session: %s", error)
            self._reported = self._reported.model_copy(update={"state": "offline"})
            return
        self._reported = SessionState(
            state=session.state,
            targetId=session.target_id,
            targetName=session.target_name,
            step=session.step,
            exposure=_exposure(session.exposure),
            remainingS=session.remaining_s,
            nextTargetName=session.next_target_name,
            message=session.message,
            since=session.since,
        )
        # Out of reach, a night that ran is still taken to run.
        if session.state != "offline":
            self._reported_going = session.state in GOING_PHASES
            self._reported_paused = session.state == "paused"
        if self._is_taking:
            taken = 0 if session.exposure is None else session.exposure.frames_taken
            self._is_taking = not self._has_taken(session.state, session.step, session.target_id, taken)
        # A pause, a run or a stop that shows here is the telescope's own.
        if session.state in GOING_PHASES or session.state == "paused":
            self._is_own_run = False

    def _has_taken(self, state: str, step: str | None, target_id: str | None, frames_taken: int) -> bool:
        """Say whether the telescope is on the first job of a start.

        Parameters
        ----------
        state : `str`
            The state it reports.
        step : `str` or `None`
            What it reports to be doing.
        target_id : `str` or `None`
            The target it reports to be on.
        frames_taken : `int`
            The pictures it reports of the row being taken.

        Returns
        -------
        has_taken : `bool`
            `True` once it moves, aligns, focuses or guides, or is paused. Once
            the start is over, also when it waits on a target, has a picture,
            or runs no more.
        """
        if state == "paused" or (state in GOING_PHASES and step in SETUP_STEPS):
            return True
        if self.is_call_running():
            return False
        # "Taking pictures" with none taken and no move before it is what the
        # camera still showed of the last run.
        is_on_target = target_id is not None and (step == "waiting" or frames_taken > 0)
        return state not in GOING_PHASES or is_on_target

    def read(self, observations: list[Any], telescope: dict[str, Any]) -> SessionState:
        """Give the session, without the buttons and the lock.

        Parameters
        ----------
        observations : `list` [`Observation`]
            Tonight's observations, as last read.
        telescope : `dict`
            The last polled telescope status, or an empty dictionary.

        Returns
        -------
        state : `SessionState`
            The library's report, else what can be worked out here. ``since``
            is empty when the library does not give it.
        """
        is_offline = telescope.get("connectionStatus") == "Disconnected"
        state = self._reported
        if self.is_taking and self.is_going() and not self.stop_requested:
            # One steady answer: the telescope waits for its first target.
            starting = self._derive(observations, telescope, False)
            return starting.model_copy(update={"state": "running", "step": "waiting"})
        # From the press of Start until the call returns, the night is being
        # started: what was last read of the telescope is of the night before.
        is_starting = self.is_call_running() and state.state in ("idle", "done", "offline")
        if is_starting or (self._is_own_run and state.state in ("idle", "done")):
            return self._derive(observations, telescope, is_offline and not is_starting)
        if not self.is_going():
            self.stop_requested = False
        if self.stop_requested and state.state in GOING_PHASES:
            return state.model_copy(update={"state": "stopping"})
        # Ekos disconnects the devices when it closes, and Start connects them
        # again. So once the library has read the telescope computer, it alone
        # says whether that is out of reach.
        if is_offline and state.state == "idle" and not state.since:
            return state.model_copy(update={"state": "offline"})
        return state

    def _derive(self, observations: list[Any], telescope: dict[str, Any], is_offline: bool) -> SessionState:
        """Work out the session of a run of the app itself.

        Parameters
        ----------
        observations : `list` [`Observation`]
            Tonight's observations.
        telescope : `dict`
            The last polled telescope status.
        is_offline : `bool`
            Whether the telescope cannot be reached.

        Returns
        -------
        state : `SessionState`
            The session.
        """
        unfinished = [item for item in observations if _frames_left(item)]
        is_going = self.is_going()
        if not is_going:
            self.stop_requested = False
        phase = session_phase(
            is_going=is_going,
            pause_requested=self.is_pausing,
            stop_requested=self.stop_requested,
            has_work=bool(unfinished),
            is_complete=bool(observations) and all(item.status == "complete" for item in observations),
            is_offline=is_offline,
        )
        # With no pictures of the sky left, a start takes the darks, and the
        # telescope's night names them before any target of the schedule.
        takeable = [item for item in unfinished if not _is_left_out(item)]
        if is_going and takeable and all(_is_darks_only(item) for item in takeable):
            return SessionState(
                state=phase,
                targetName="Darks",
                step="waiting" if phase in ("running", "pausing") else None,
                message=self.ended_reason or None,
            )
        current = None
        if is_going or phase == "paused":
            running = [item for item in observations if item.status == "running"]
            current = next(iter(running or unfinished), None)
        if current is None:
            return SessionState(state=phase, message=self.ended_reason or None)
        later = observations[observations.index(current) + 1 :]
        following = next((item for item in later if _frames_left(item)), None)
        return SessionState(
            state=phase,
            targetId=current.target_id,
            targetName=current.target_id,
            step=_step_of(telescope) if phase in ("running", "pausing") else None,
            exposure=_exposure(_current_row(current)),
            remainingS=None if current.remaining is None else current.remaining.time_s,
            nextTargetName=None if following is None else following.target_id,
            message=self.ended_reason or None,
        )

    def can_command(self) -> bool:
        """Report whether the app may command the telescope and the camera.

        Returns
        -------
        can_command : `bool`
            `True` when the app is in charge of both.
        """
        safety = self._wayfinder.observatory.get_status(parts=["safety"]).safety
        states = {
            str(getattr(entry.capability, "value", entry.capability)): str(
                getattr(entry.state, "value", entry.state)
            )
            for entry in safety.delegation_policy.capability_delegations
        }
        return all(states.get(name) == "AUTHORITATIVE" for name in _RUN_CAPABILITIES)

    def start(self, schedule: Any, **leaves: bool) -> None:
        """Send a schedule to be run, on a background thread.

        Parameters
        ----------
        schedule : `ObservationSchedule`
            Tonight's schedule.

        Raises
        ------
        ConflictError
            If a session runs already.

        Notes
        -----
        Also raises the library's own refusal, such as in monitor mode. The
        return of the library's `run` does not say that the session ended: a
        night handed to the telescope goes on.
        """
        if self._reported_going and not self.is_pause_planned:
            raise ConflictError("A session is already running.")
        answered = threading.Event()
        refusals: list[Exception] = []

        def run() -> None:
            """Run the schedule; the top of a background thread."""
            try:
                with report_started_jobs(lambda job: answered.set()):
                    result = self._wayfinder.observatory.start(schedule, **leaves)
                logger.info("The run call ended: %s %s", result.outcome, result.reason)
                # A pause or a stop you asked for needs no word.
                if result.outcome == "stopped" and not (self.is_pausing or self.stop_requested):
                    self.ended_reason = str(result.reason)
                    self.failed = True
            except Exception as error:  # ruff: ignore[blind-except] the top of a thread: never lose it
                if answered.is_set():
                    log_failure(logger, error, "The imaging run broke off")
                    self.ended_reason = str(getattr(error, "message", error))
                    self.failed = True
                else:
                    refusals.append(error)
            finally:
                # A night the telescope took goes on: read that before the call
                # counts as over, so that no look sees it idle in between.
                self.refresh()
                self._has_ended = True
                answered.set()
                self._on_ended()

        self._has_ended = False
        self.is_pausing = False
        self.stop_requested = False
        self.ended_reason = ""
        self._is_own_run = True
        # Going on with a night is not taking its first job.
        self._is_taking = not (self._reported_going or self._reported_paused)
        self._taking_until = time.monotonic() + _START_SETTLE_S
        thread = threading.Thread(target=run, name="sequencer", daemon=True)
        self._thread = thread
        thread.start()
        if not answered.wait(START_WAIT_SECONDS):
            # Too slow to wait for: from here on a failure is logged.
            answered.set()
        if refusals:
            self._thread = None
            raise refusals[0]

    def pause(self) -> None:
        """End the run after the picture being taken."""
        # Noted first: the run may end while the request is still being sent.
        self.is_pausing = self.is_going()
        try:
            self._wayfinder.observatory.pause()
        except Exception:
            self.is_pausing = False
            raise

    def skip(self) -> None:
        """End the current target for good and go on with the next one.

        Raises
        ------
        ConflictError
            During a run of the app itself, which cannot skip.

        Notes
        -----
        Also raises the library's own refusal.
        """
        if not self.can_skip:
            raise ConflictError("A target can only be skipped while the telescope runs the night.")
        self._wayfinder.observatory.skip()

    def stop(self, *, park: bool) -> None:
        """End the exposure and the run now, and park the telescope if asked.

        Parameters
        ----------
        park : `bool`
            Also stop the guiding and park the telescope.
        """
        self._wayfinder.observatory.stop(park=park)

    def park_mount(self) -> None:
        """Park the telescope with the plain mount command."""
        self._wayfinder.observatory.mount.park()


class TargetImagingExecutor:
    """Run tonight's schedule, and tell every app where it stands."""

    def __init__(
        self,
        wayfinder: Wayfinder,
        plan_service: PlanService | None = None,
        telescope_service: Any = None,
        astrometrics_service: Any = None,
    ) -> None:
        """Keep the services the session works with.

        Parameters
        ----------
        wayfinder : `Wayfinder`
            The shared Wayfinder.
        plan_service : `PlanService`, optional
            Finds tonight's schedule. A new one when omitted.
        telescope_service : `TelescopeService`, optional
            Gives the last polled telescope status.
        astrometrics_service : `AstrometricsService`, optional
            Sends the state to every app. With none, nothing is sent.
        """
        self._library = _LibraryRun(wayfinder, self._run_ended)
        self._is_paused = False
        self._is_session_read = False
        self._step_label: str | None = None
        self._plan_service = plan_service or PlanService(wayfinder=wayfinder)
        self._telescope_service = telescope_service
        self._astrometrics_service = astrometrics_service
        self._lock = threading.Lock()
        self._schedule: Any = None
        # When the schedule was last read: monotonic clock and time of day.
        self._schedule_read: tuple[float, datetime] = (0.0, datetime.now(UTC))
        # Kept beside the library, so the first night after a start has them.
        logs = getattr(getattr(wayfinder, "config", None), "get_logs_db_path", lambda: None)()
        self._is_parking = False
        # The target the run is on, and when it was first seen on it.
        self._setup_clock = SetupClock(
            Path(logs).parent / "session_setup_times.json" if isinstance(logs, str) else None
        )
        self._plan_service.step_label = lambda: self._step_label
        # The darks seen taken, by exposure, and the night they are of.
        self._darks_seen: tuple[str, dict[float, int]] = ("", {})
        self._plan_service.darks_live = self._darks_taken_tonight
        # `None` until it was read while the telescope could be reached.
        self._can_command: bool | None = None
        self._read_at: float | None = None
        self._has_read = False
        self._message = ""
        # The confirmations given for the night that goes on.
        self._confirmed: frozenset[str] = frozenset()
        self._phase = ""
        self._since = ""

    def is_running(self) -> bool:
        """Report whether this app runs work that a restart would lose.

        Returns
        -------
        is_running : `bool`
            `True` while the app takes the pictures itself or hands over the
            plan. A night on the telescope goes on without the app.
        """
        return self._library.is_call_running()

    def is_locked(self) -> bool:
        """Report whether a session runs or is paused. It reads no device.

        Returns
        -------
        is_locked : `bool`
            `True` while only Park and Stop may command the equipment.
        """
        return self._library.holds() or self._is_paused

    def is_session_going(self) -> bool:
        """Report whether a session holds the telescope, or may. Reads nothing.

        Returns
        -------
        is_session_going : `bool`
            `True` while a session runs or is paused, and while a telescope
            that answers has not yet said whether it runs one.
        """
        return self.is_locked() or (not self._is_session_read and self._is_telescope_connected())

    def _run_ended(self) -> None:
        """Tell every app at once that the library's run call is over."""
        self.note_plan_changed()
        self.get_status()

    def refuse_if_locked(self, method: str, params: dict[str, Any]) -> None:
        """Refuse a command that a running session locks.

        Parameters
        ----------
        method : `str`
            The RPC method about to run.
        params : `dict`
            Its parameters.

        Raises
        ------
        ConflictError
            While a session runs or is paused, for any command of the
            telescope or the camera except a park or a stop. Also before the
            session was read once, while the telescope can be reached. Also
            for a change of tonight's plan while a session runs or is paused.
        """
        observations = self._schedule.observations if self._schedule is not None else []
        tonight_ids = {str(getattr(item, "id", "")) for item in observations}
        if self.is_locked() and is_plan_change(method, params, tonight_ids):
            raise ConflictError(PLAN_LOCKED_MESSAGE, details={"sessionLocked": True})
        if method == "library:call" and params.get("library") == "wayfinder":
            command = _SESSION_PATHS.get(str(params.get("path")))
            if command is not None:
                self._refuse_unless_offered(command)
        if not is_locked_command(method, params):
            return
        if self.is_locked():
            raise ConflictError(LOCKED_MESSAGE, details={"sessionLocked": True})
        if not self._is_session_read and self._is_telescope_connected():
            raise ConflictError(CHECKING_MESSAGE, details={"sessionLocked": True})

    def _is_telescope_connected(self) -> bool:
        """Report whether the last poll reached the telescope.

        Returns
        -------
        is_connected : `bool`
            `False` before the first poll and while it is offline.
        """
        if self._telescope_service is None:
            return False
        status = self._telescope_service.get_last_status() or {}
        return status.get("connectionStatus") == "Connected"

    def _session_schedule(self) -> Any:
        """Give tonight's schedule, or the one a waiting session belongs to.

        Returns
        -------
        schedule : `ObservationSchedule` or `None`
            While darks wait, a later day's read still gives their schedule.
        """
        schedule = self._plan_service.current_schedule()
        if schedule is None and self._library.dark_folder_wanted:
            schedule = self._plan_service.last_schedule()
        return schedule

    def _is_telescope_reached(self) -> bool:
        """Report whether the telescope has answered, or cannot be asked.

        Returns
        -------
        is_reached : `bool`
            `True` once a poll reached it, and always without a telescope
            service.
        """
        return self._telescope_service is None or self._is_telescope_connected()

    def note_plan_changed(self) -> None:
        """Read tonight's schedule again at the next look."""
        self._read_at = None

    def _read(self) -> None:
        """Read the session, and the schedule and command when they are old."""
        try:
            self._library.refresh()
        finally:
            # The first read ends the wait, whatever it found.
            self._is_session_read = True
        age_allowed = RUNNING_READ_SECONDS if self._library.is_going() else IDLE_READ_SECONDS
        # Just after a start it is read again as soon as the telescope answers.
        is_unknown = self._can_command is None and self._is_telescope_reached()
        # Another thread may clear `_read_at` at any time, so it is read once.
        last_read = self._read_at
        if not is_unknown and last_read is not None and time.monotonic() - last_read < age_allowed:
            return
        read_at = time.monotonic()
        self._read_at = read_at
        self._has_read = True
        try:
            self._schedule = self._session_schedule()
            self._schedule_read = (read_at, datetime.now(UTC))
            announce = getattr(self._plan_service, "announce_moved_times", None)
            if announce is not None and not self._library.holds():
                announce(self._schedule)
            can_command = self._library.can_command()
            # Before the telescope answers, a "no" is not yet an answer.
            self._can_command = can_command if can_command or self._is_telescope_reached() else None
        except (AstrometricsError, OSError, RuntimeError) as error:
            # The last read stays; an unreachable computer is not an error.
            logger.debug("Could not read the plan for the session: %s", error)

    def _compose(self) -> SessionState:
        """Add the buttons and the lock to what was read. It reads no device.

        Returns
        -------
        state : `SessionState`
            The state.
        """
        telescope = None
        if self._telescope_service is not None:
            telescope = self._telescope_service.get_last_status()
        observations = list(self._schedule.observations) if self._schedule is not None else []
        state = self._library.read(observations, telescope or {})
        if state.state != self._phase:
            self._phase = state.state
            self._since = datetime.now(UTC).isoformat()
        is_going = self._library.is_going()
        # Out of reach, a paused session is still taken to be paused.
        if state.state != "offline":
            self._is_paused = state.state == "paused"
        message = self._message or self._library.ended_reason or state.message
        label = step_label(state.step, (telescope or {}).get("guidingState"), is_parking=self._is_parking)
        if label is not None and state.step == "waiting":
            label = wait_label(label, observations, state.target_id)
        self._step_label = label
        self._note_darks(state)
        return state.model_copy(
            update={
                "message": message or None,
                "since": state.since or self._since,
                "step_label": label,
                "can": session_actions(
                    state.state,
                    is_going=is_going,
                    has_work=_has_work_in_time(observations, self._schedule),
                    can_command=bool(self._can_command),
                    # While the telescope parks there is no target to leave.
                    can_skip=self._library.can_skip and not self._is_parking_at(state),
                    can_pause=self._library.can_pause and not self._is_parking_at(state),
                ),
                "failed": self._library.failed,
                **_start_leaves(
                    observations,
                    self._schedule,
                    state.state in ("idle", "done", "paused")
                    and _has_work_in_time(observations, self._schedule),
                    # A pause keeps what was confirmed; a planned one asks
                    # nothing, since taking it back moves nothing.
                    self._confirmed if state.state == "paused" else frozenset(),
                ),
                "controls_locked": self.is_locked(),
                **self._night_totals(state, observations),
                "aligned_targets": _aligned_targets(state, observations),
            }
        )

    def _is_parking_at(self, state: SessionState) -> bool:
        """Say whether the telescope is being parked.

        Returns
        -------
        is_parking : `bool`
            By a command of this app, or at the end of the night.
        """
        return self._is_parking or state.step == "parking"

    def _night_totals(self, state: SessionState, observations: list[Any]) -> dict[str, Any]:
        """Add up tonight's schedule, so that every app shows the same times.

        The times count from the last read of the schedule, so they do not
        move between reads.

        Parameters
        ----------
        state : `SessionState`
            The session.
        observations : `list` [`Observation`]
            Tonight's observations.

        Returns
        -------
        totals : `dict`
            The ``night_*`` fields of `SessionState`.
        """
        is_going = state.state in GOING_PHASES
        # A pause breaks a setup off: its time until then is no measurement.
        target_id = state.target_id if is_going else None
        self._setup_clock.observe(target_id, _picture_step(state.step), time.monotonic())
        if not observations:
            return {}
        read_s, read_at = self._schedule_read
        unfinished = [item for item in observations if _frames_left(item) and not _is_left_out(item)]
        # While the mount parks nothing more is taken, so no time is left.
        if state.step == "parking":
            unfinished = []
        # Darks need no setup, and are merged over the night's observations.
        lights = [item for item in unfinished if getattr(item, "light_left_s", 0.0) > 0]
        setup_s = self._setup_clock.time_left_s([item.target_id for item in lights], read_s)
        darks = getattr(getattr(self, "_schedule", None), "night_darks", None) or []
        left_s = sum(item.light_left_s for item in lights)
        left_s += sum(row.exposure_s * max(row.count - row.frames_taken, 0) for row in darks)
        left_s += setup_s or 0.0
        # With the night laid out, its end is the one the cards show, so that
        # setups and waits count. The spare darkness after it is no work.
        ends = [
            event.end_utc
            for event in getattr(getattr(self, "_schedule", None), "night_events", None) or []
            if event.kind != "dark" and event.end_utc is not None
        ]
        if ends and (lights or darks) and state.step != "parking":
            left_s = max((max(ends) - read_at).total_seconds(), 0.0)
        ends_at = None
        if is_going and left_s > 0:
            ends_at = (read_at + timedelta(seconds=left_s)).isoformat(timespec="seconds")
        return {
            "night_exposure_s": sum(getattr(item.plan, "exposure_s", 0.0) for item in observations),
            "night_left_s": left_s,
            "night_setup_s": setup_s,
            "night_ends_at": ends_at,
        }

    def _note_darks(self, state: Any) -> None:
        """Keep how many darks the session has seen taken.

        A dark is on the telescope computer for a while before it is here to
        be counted. Darks that stopped to wait for you were set aside.
        """
        if state.target_name != "Darks":
            return
        night = observing_night_id(time.time())
        if state.state == "paused":
            self._darks_seen = (night, {})
            return
        exposure = state.exposure
        if exposure is None or exposure.exposure_s is None:
            return
        seen = self._darks_seen[1] if self._darks_seen[0] == night else {}
        self._darks_seen = (night, {**seen, exposure.exposure_s: exposure.frames_taken})

    def _darks_taken_tonight(self) -> dict[float, int]:
        """Give the darks seen taken tonight, by exposure.

        Returns
        -------
        taken : `dict` [`float`, `int`]
            Empty on another night.
        """
        night, seen = self._darks_seen
        return seen if night == observing_night_id(time.time()) else {}

    def _publish(self) -> dict[str, Any]:
        """Work out the state and send it to every app when it changed.

        Returns
        -------
        state : `dict`
            The state, with the field names the apps read.
        """
        with self._lock:
            state = self._compose().model_dump(by_alias=True)
            if self._astrometrics_service is not None:
                self._astrometrics_service.update_session(state)
        return state

    def current_step(self) -> str | None:
        """Give the step of the running session from the last read.

        Returns
        -------
        step : `str` or `None`
            One of `SessionStep`, or `None` without a session or before the
            first read. It never waits for the telescope.
        """
        return _picture_step(self._publish().get("step")) if self._has_read else None

    def dark_folder(self) -> str | None:
        """Give the folder the session's darks come from. Reads no device.

        Returns
        -------
        folder : `str` or `None`
            ``"Dark"`` while the session takes or waits for its darks.
        """
        return "Dark" if self._library.reported.target_name == "Darks" else None

    def taking(self) -> tuple[str, tuple[str, ...], tuple[float, ...]] | None:
        """Say what is being taken and through which filters. Reads no device.

        Returns
        -------
        taking : `tuple` or `None`
            The session's target, the short names of the filters that
            tonight's plan asks for it, and the plan's exposure times in
            seconds. `None` without a session.
        """
        report = self._library.reported
        if report.state in ("idle", "done") or report.target_id is None or self._schedule is None:
            return None
        rows = [
            row
            for item in self._schedule.observations
            if item.target_id == report.target_id
            for row in item.plan.exposures
            if row.filter.name != "NONE"
        ]
        filters = sorted({row.filter.name for row in rows})
        return report.target_id, tuple(filters), tuple(sorted({row.exposure_s for row in rows}))

    def current_state(self) -> dict[str, Any]:
        """Give the state of the session without waiting for the telescope.

        The background loop keeps the read fresh. Only before its first read
        does this read itself.

        Returns
        -------
        state : `dict`
            The fields of `SessionState`.
        """
        if not self._has_read:
            return self.get_status()
        return self._publish()

    def get_status(self) -> dict[str, Any]:
        """Read the session and give its state.

        The background loop calls this, so a change reaches every app.

        Returns
        -------
        state : `dict`
            The fields of `SessionState`.
        """
        self._read()
        return self._publish()

    def _answer(self) -> dict[str, Any]:
        """Give the state right after a command, without reading the plan.

        The background loop reads the plan at its next look, so the button
        that was pressed is not kept waiting for it.

        Returns
        -------
        state : `dict`
            The fields of `SessionState`.
        """
        self._library.refresh()
        self._is_session_read = True
        return self._publish()

    def begin_imaging(self, in_daylight: bool = False, solar_filter_attached: bool = False) -> dict[str, Any]:
        """Start tonight's schedule, or go on with it after a pause.

        Parameters
        ----------
        in_daylight : `bool`, optional
            The user confirmed a start while the Sun is up.
        solar_filter_attached : `bool`, optional
            The user confirmed that a solar filter is on.

        Returns
        -------
        state : `dict`
            The state after the start.

        Raises
        ------
        ConflictError
            If nothing is planned for tonight.

        Notes
        -----
        Also raises the library's own refusal, such as in monitor mode or
        while a run goes on.
        """
        if self._library.is_call_running():
            # Start was pressed already.
            return self._answer()
        self._message = ""
        # A start while a pause is still planned takes it back.
        is_resume = self._is_paused or self._library.is_pause_planned
        if not is_resume:
            # A new send: the target is timed from this Start.
            self._setup_clock.observe(None, None, time.monotonic())
        if not self._library.is_going():
            self._library.ended_reason = ""
            self._library.failed = False
        try:
            # A paused night's plan is locked, so the last read serves and the
            # resume does not wait for a new one.
            schedule = self._schedule if is_resume else None
            self._library.is_starting = True
            try:
                self._publish()
                schedule = schedule or self._session_schedule()
                if schedule is None or not schedule.observations:
                    raise ConflictError("Nothing is planned for tonight.")
                asked = {"in_daylight": in_daylight, "solar_filter_attached": solar_filter_attached}
                leaves = {name: True for name, is_given in asked.items() if is_given}
                self._library.start(schedule, **leaves)
                self._confirmed = frozenset(leaves) | (self._confirmed if is_resume else frozenset())
            finally:
                self._library.is_starting = False
        except Exception as error:
            # Every app shows why, not only the one that pressed Start.
            if not self._library.is_going():
                self._library.ended_reason = str(getattr(error, "message", error))
                self._library.failed = True
                self._publish()
            raise
        self.note_plan_changed()
        return self._answer()

    def pause_imaging(self) -> dict[str, Any]:
        """Pause after the picture being taken.

        Returns
        -------
        state : `dict`
            The state after the request.
        """
        self._refuse_unless_offered("pause")
        self._library.pause()
        return self._answer()

    def skip_target(self, target_id: str | None = None) -> dict[str, Any]:
        """End the current target for good and go on with the next one.

        Parameters
        ----------
        target_id : `str`, optional
            The target the user was looking at. When the session has gone on
            to another one, nothing is skipped.

        Returns
        -------
        state : `dict`
            The state after the request.

        Raises
        ------
        PermissionDeniedError
            If the app may not command the telescope.
        ConflictError
            If no session runs, its target is not `target_id`, or it cannot
            be skipped.
        """
        if not self._library.can_command():
            raise PermissionDeniedError(
                "The telescope is run by another program."
                if self._is_telescope_reached()
                else CHECKING_MESSAGE
            )
        if not self._library.is_going():
            raise ConflictError("No session is running.")
        if target_id is not None and self.get_status()["targetId"] != target_id:
            raise ConflictError("The telescope has already moved on to the next target.")
        self._refuse_unless_offered("skip")
        self._library.skip()
        self.note_plan_changed()
        return self._answer()

    def _refuse_unless_offered(self, command: str) -> None:
        """Refuse a command that the session's buttons do not offer.

        Both apps show only what is offered, so this is one rule for every
        way in. Stop and Park are never refused.

        Parameters
        ----------
        command : `str`
            ``"pause"`` or ``"skip"``.

        Raises
        ------
        ConflictError
            If the command is not offered now.
        """
        # Without command of the telescope the library refuses, and says why.
        if self.get_status()["can"][command] or not self._library.can_command():
            return
        if not self._library.is_going():
            raise ConflictError("No session is running.")
        # With no night on the telescope, the app's own run takes the request.
        if self._library.is_night_reported:
            raise ConflictError(_NOT_OFFERED[command])

    def end_for_stop(self) -> None:
        """End the session after a Stop of the telescope's motion.

        The motion was stopped first. Without this the session would move the
        telescope again. When it cannot be ended, the state says so.
        """
        if not self.is_locked():
            return
        self._library.stop_requested = True
        self._confirmed = frozenset()
        try:
            self._library.stop(park=False)
        except (AstrometricsError, OSError, RuntimeError) as error:
            logger.warning("The session could not be ended after the stop: %s", error)
            self._library.stop_requested = False
            self._message = "The telescope was told to stop, but the session could not be ended."
        else:
            self._message = ""
            self._library.is_pausing = False
            self._library.ended_reason = ""
        self.note_plan_changed()
        self.get_status()

    def stop_imaging(self, park: bool = False) -> dict[str, Any]:
        """End the session now, and park the telescope if asked.

        Neither is ever refused by the session's lock. A park goes ahead even
        when the session cannot be ended first, and the state says so.

        Parameters
        ----------
        park : `bool`, optional
            Also stop the guiding and park the telescope.

        Returns
        -------
        state : `dict`
            The state after the request. What was not taken stays planned.
        """
        self._library.stop_requested = True
        self._confirmed = frozenset()
        self._message = ""
        try:
            if park:
                self._park()
            else:
                self._publish()
                self._library.stop(park=False)
        except Exception:
            self._library.stop_requested = False
            self._publish()
            raise
        self._library.is_pausing = False
        self._library.ended_reason = ""
        self.note_plan_changed()
        return self._answer()

    def _park(self) -> None:
        """End the session, then park the telescope whatever happened."""
        self._is_parking = True
        failure = self._end_before_park()
        parked = False
        try:
            self._library.stop(park=True)
            parked = True
        except (AstrometricsError, OSError, RuntimeError) as error:
            logger.warning("The park after the stop failed, so only the mount is parked: %s", error)
        finally:
            # Also after an error nobody expected: the mount must be parked.
            try:
                if not parked:
                    self._library.park_mount()
            finally:
                self._is_parking = False
        self._message = failure

    def _end_before_park(self) -> str:
        """Try to end the session before a park.

        Returns
        -------
        failure : `str`
            Empty, or the sentence that says the session could not be ended.
        """
        self._publish()
        try:
            self._library.stop(park=False)
        except (AstrometricsError, OSError, RuntimeError) as error:
            logger.warning("The session could not be ended before the park: %s", error)
            return "The telescope was told to park, but the session could not be ended."
        return ""

    def park_telescope(self) -> bool:
        """Answer the plain park command: end a running session, then park.

        Returns
        -------
        result : `bool`
            `True` once the telescope took the park command.
        """
        failure = ""
        self._confirmed = frozenset()
        if self.is_locked():
            self._library.stop_requested = True
            failure = self._end_before_park()
            self._library.is_pausing = False
            if failure:
                self._library.stop_requested = False
        if self._telescope_service is not None:
            parked = self._telescope_service.park_telescope()
        else:
            self._library.park_mount()
            parked = True
        self._message = failure
        self.get_status()
        return parked
