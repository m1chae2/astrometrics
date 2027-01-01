"""Purpose: The observing session: Start, Pause, Next target, Stop and Park.

Description: The app runs tonight's schedule through this service, and the
desktop app and a phone read the same state from it. Starting calls the
library's `observatory.start` on a thread of its own and answers as soon as the
run is in the job list, or with the reason when the library refuses it.
Pausing and stopping go straight to the library, so they work while the thread
waits. While a session runs or is paused, the other commands of the telescope
and the camera are refused (`refuse_if_locked`): going on after a pause does
not align again, so a moved telescope would take pictures of the wrong place.

The state is the library's report of the night on the telescope. While a start
is still under way, it is worked out from tonight's schedule and the last
polled telescope status. A restart of the backend reads the night again. The
rules are in `backend.services.observatory.session_rules`. The schedule itself
is read and changed through the plan service.
"""

import logging
import re
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

from astrometricslib.arguments import observing_night_id
from astrometricslib.exceptions import AstrometricsError, ConflictError, PermissionDeniedError
from astrometricslib.jobs import report_started_jobs
from backend.services.error_logging import log_failure
from backend.services.observatory.plan_service import PlanService
from backend.services.observatory.plan_views import line_key, stretch_end
from backend.services.observatory.session_rules import (
    CALIBRATION_NAME,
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
    waits_for_guiding,
)
from wayfindinglib import Wayfinder

logger = logging.getLogger(__name__)

_SEND_WAIT_SECONDS = 60.0
"""How long Next target waits for a change that is still being sent."""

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

_COUNTDOWN = re.compile(r"exposing\D*([\d.]+)", re.IGNORECASE)
"""The time left of the picture under way, in the camera's status."""


def _exposure_left_s(camera_status: Any) -> float | None:
    """Read the seconds left of the picture under way.

    Parameters
    ----------
    camera_status : `str` or `None`
        What the camera does, such as ``"Exposing (49s)"``.

    Returns
    -------
    seconds : `float` or `None`
        `None` when no countdown is given.
    """
    found = _COUNTDOWN.search(str(camera_status or ""))
    return None if found is None else float(found.group(1))


def _darks_left(schedule: Any) -> bool:
    """Say whether tonight's schedule has dark frames still to take.

    Returns
    -------
    has_darks_left : `bool`
        `False` without a schedule.
    """
    return any(row.count > row.frames_taken for row in getattr(schedule, "night_darks", None) or [])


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
    # Complete means no more pictures of the sky, taken or given up by you:
    # only darks may still be to take.
    rows = getattr(getattr(observation, "remaining", None), "exposures", None) or ()
    return any(
        row.frames_taken < row.frames_planned and getattr(planned, "frame_type", None) != "LIGHT"
        for planned, row in zip(observation.plan.exposures, rows, strict=False)
    )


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
    if _darks_left(schedule):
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
        exposure_s=row.exposure_s,
        frames_taken=row.frames_taken,
        frames_planned=row.frames_planned,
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
    if status.get("tracking_status") in ("Slewing", "Parking"):
        return "moving"
    if status.get("alignment_active"):
        return "aligning"
    if str(status.get("camera_status") or "").lower().startswith(("exposing", "downloading")):
        return "imaging"
    return "waiting"


# The steps of a session that come before a target's pictures.
_SETUP_STEPS = frozenset({"moving", "aligning", "focusing", "guiding"})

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

    The night, which the telescope runs by itself, is read from the
    ``session`` part of `Observatory.get_status`. While a start is still under
    way that report is of the night before, so the session is then worked out
    from the start's thread, tonight's schedule and the telescope status
    (`_derive`).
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
        """Whether the latest start was refused, or broke off."""
        self.refused = False
        """Whether the latest start took nothing, so no session began."""
        # Whether the telescope has reported nothing of the latest start yet.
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
        """Whether the session takes or waits for its calibration frames."""
        return self._reported.target_name == CALIBRATION_NAME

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

        A night the telescope does not report within `_START_SETTLE_S` is no
        longer waited for.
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
            `True` while the telescope has not accepted the plan yet.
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
            target_id=session.target_id,
            target_name=session.target_name,
            step=session.step,
            exposure=_exposure(session.exposure),
            remaining_s=session.remaining_s,
            next_target_name=session.next_target_name,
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
        if state == "paused" or (state in GOING_PHASES and step in _SETUP_STEPS):
            return True
        if self.is_call_running():
            # The call may watch the night it sent for a while longer. A night
            # that waits on a target is that one, so Next target is offered.
            return state in GOING_PHASES and step == "waiting" and target_id is not None
        # "Taking pictures" with none taken and no move before it is what the
        # camera still showed of the last run.
        is_on_target = target_id is not None and (step == "waiting" or frames_taken > 0)
        return state not in GOING_PHASES or is_on_target

    def read(
        self, observations: list[Any], telescope: dict[str, Any], *, has_darks_left: bool = False
    ) -> SessionState:
        """Give the session, without the buttons and the lock.

        Parameters
        ----------
        observations : `list` [`Observation`]
            Tonight's observations, as last read.
        telescope : `dict`
            The last polled telescope status, or an empty dictionary.
        has_darks_left : `bool`, optional
            Whether dark frames of tonight are still to take.

        Returns
        -------
        state : `SessionState`
            The library's report, else what can be worked out here. ``since``
            is empty when the library does not give it.
        """
        is_offline = telescope.get("connection_status") == "Disconnected"
        state = self._reported
        if self.is_taking and self.is_going() and not self.stop_requested:
            # One steady answer: the telescope waits for its first target.
            starting = self._derive(observations, telescope, False, has_darks_left)
            return starting.model_copy(update={"state": "running", "step": "waiting"})
        # From the press of Start until the call returns, the night is being
        # started: what was last read of the telescope is of the night before.
        is_starting = self.is_call_running() and state.state in ("idle", "done", "offline")
        if is_starting or (self._is_own_run and state.state in ("idle", "done")):
            return self._derive(observations, telescope, is_offline and not is_starting, has_darks_left)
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

    def _derive(
        self, observations: list[Any], telescope: dict[str, Any], is_offline: bool, has_darks_left: bool
    ) -> SessionState:
        """Work out the session while the telescope reports nothing of it.

        Parameters
        ----------
        observations : `list` [`Observation`]
            Tonight's observations.
        telescope : `dict`
            The last polled telescope status.
        is_offline : `bool`
            Whether the telescope cannot be reached.
        has_darks_left : `bool`
            Whether dark frames of tonight are still to take.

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
            has_work=bool(unfinished) or has_darks_left,
            is_complete=bool(observations) and all(item.status == "complete" for item in observations),
            is_offline=is_offline,
        )
        # With no pictures of the sky left, a start takes the darks, and the
        # telescope's night names them before any target of the schedule.
        takeable = [item for item in unfinished if not _is_left_out(item)]
        only_darks = all(_is_darks_only(item) for item in takeable) and (takeable or has_darks_left)
        if is_going and only_darks:
            return SessionState(
                state=phase,
                target_name=CALIBRATION_NAME,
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
            target_id=current.target_id,
            target_name=current.target_id,
            step=_step_of(telescope) if phase in ("running", "pausing") else None,
            exposure=_exposure(_current_row(current)),
            remaining_s=None if current.remaining is None else current.remaining.time_s,
            next_target_name=None if following is None else following.target_id,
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

    def send_change(self, schedule: Any) -> None:
        """Send the changed plan to the night the telescope runs.

        Parameters
        ----------
        schedule : `ObservationSchedule`
            Tonight's schedule.
        """
        self._wayfinder.observatory.start(schedule)

    def take_darks(self, schedule: Any) -> None:
        """End the night and hold its calibration, on a background thread.

        Parameters
        ----------
        schedule : `ObservationSchedule`
            Tonight's schedule.

        Notes
        -----
        Raises the library's own refusal. A later failure is told as for a
        run that broke off.
        """
        self._run_in_thread(partial(self._wayfinder.observatory.take_darks, schedule))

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
        self._run_in_thread(partial(self._wayfinder.observatory.start, schedule, **leaves))

    def _run_in_thread(self, call: Callable[[], Any]) -> None:
        """Make one long library call on a background thread.

        It returns once the call has its job, or after `START_WAIT_SECONDS`.

        Parameters
        ----------
        call : callable
            The library call, which gives a run result.

        Notes
        -----
        Raises what the call raises before it has a job.
        """
        answered = threading.Event()
        refusals: list[Exception] = []

        def run() -> None:
            """Run the schedule; the top of a background thread."""
            try:
                with report_started_jobs(lambda job: answered.set()):
                    result = call()
                logger.info("The run call ended: %s %s", result.outcome, result.reason)
                # Nothing was sent to the telescope, and nothing was raised:
                # the screen says why, as for a refused start. A Stop of your
                # own needs no words.
                if result.outcome == "skipped" and not self.stop_requested:
                    self.ended_reason = result.reason
                    self.failed = True
            except Exception as error:  # ruff: ignore[catch-exception-or-base-exception] the top of a thread: never lose it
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
                self.refused = self.failed and not (self._reported_going or self._reported_paused)
                self._has_ended = True
                answered.set()
                self._on_ended()

        self._has_ended = False
        self.is_pausing = False
        self.stop_requested = False
        self.ended_reason = ""
        self.refused = False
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
            While the telescope runs no night that has a target to skip.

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
        # A change of tonight goes to the telescope on its own thread, one at
        # a time; a change made meanwhile is sent after it.
        self._send_lock = threading.Lock()
        self._send_wanted = False
        self._send_thread: threading.Thread | None = None
        self._schedule: Any = None
        # When the schedule was last read: monotonic clock and time of day.
        self._schedule_read: tuple[float, datetime] = (0.0, datetime.now(UTC))
        self._is_parking = False
        # When the counts of that schedule were read from the telescope, and
        # the end of the night as last worked out from a picture's countdown.
        self._counts_read_at = datetime.now(UTC)
        self._night_end: datetime | None = None
        self._exposure_length_s = 0.0
        self._plan_service.night_end_live = self._end_under_way
        self._plan_service.tonight_changed = self.send_change
        self._plan_service.step_label = lambda: self._step_label
        # The darks seen taken, by exposure, and the night they are of.
        self._darks_seen: tuple[str, dict[tuple[str, str, float | None], int]] = ("", {})
        # The folder of the calibration frames taken last.
        self._calibration_folder = "Dark"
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
            `True` while the app hands over the plan. A night on the telescope
            goes on without the app.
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

    def is_night_unsettled(self) -> bool:
        """Say whether a new night must wait before it is taken up.

        Returns
        -------
        is_unsettled : `bool`
            `True` while a session runs or is paused, and until the
            telescope's night was read once: only then can the library tell
            that no darks of an earlier night are still being taken.
        """
        return self.is_session_going() or not self._is_session_read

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
            for arranging tonight while a session runs or is paused.
        """
        if self.is_locked() and is_plan_change(method):
            raise ConflictError(PLAN_LOCKED_MESSAGE, details={"session_locked": True})
        if method == "library:call" and params.get("library") == "wayfinder":
            command = _SESSION_PATHS.get(str(params.get("path")))
            if command is not None:
                self._refuse_unless_offered(command)
        if not is_locked_command(method, params):
            return
        if self.is_locked():
            raise ConflictError(LOCKED_MESSAGE, details={"session_locked": True})
        if not self._is_session_read and self._is_telescope_connected():
            raise ConflictError(CHECKING_MESSAGE, details={"session_locked": True})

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
        return status.get("connection_status") == "Connected"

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
        looked_at = datetime.now(UTC)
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
            # The schedule counts the darks that this look has seen taken.
            self._note_darks(self._library.reported)
            self._schedule = self._session_schedule()
            self._schedule_read = (read_at, datetime.now(UTC))
            self._counts_read_at = looked_at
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
        state = self._library.read(observations, telescope or {}, has_darks_left=_darks_left(self._schedule))
        if state.state != self._phase:
            self._phase = state.state
            # Written as the library writes it.
            self._since = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        is_going = self._library.is_going()
        # Out of reach, a paused session is still taken to be paused.
        if state.state != "offline":
            self._is_paused = state.state == "paused"
        message = self._message or self._library.ended_reason or state.message
        label = step_label(state.step, (telescope or {}).get("guiding_state"), is_parking=self._is_parking)
        is_held = not self._is_parking and waits_for_guiding(state.step, telescope or {})
        if is_held:
            label = "Waiting for guiding"
        if label is not None and state.step == "waiting":
            label = wait_label(label, observations, state.target_id)
        self._step_label = label
        self._note_darks(state)
        return state.model_copy(
            update={
                "message": message or None,
                "since": state.since or self._since,
                "step_label": label,
                "step_is_held": is_held,
                "can": session_actions(
                    state.state,
                    is_going=is_going,
                    has_work=_has_work_in_time(observations, self._schedule),
                    can_command=bool(self._can_command),
                    # While the telescope parks there is no target to leave.
                    can_skip=self._library.can_skip and not self._is_parking_at(state),
                    can_pause=self._library.can_pause and not self._is_parking_at(state),
                    has_darks=_darks_left(self._schedule) and state.target_name != CALIBRATION_NAME,
                ),
                "failed": self._library.failed,
                "refused": self._library.refused,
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
                **self._time_left(state, telescope or {}, self._night_totals(state, observations)),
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
        darks = getattr(getattr(self, "_schedule", None), "night_darks", None) or []
        if not observations and not darks:
            return {}
        _read_s, read_at = self._schedule_read
        unfinished = [item for item in observations if _frames_left(item) and not _is_left_out(item)]
        # While the mount parks nothing more is taken, so no time is left.
        if state.step == "parking":
            unfinished = []
        # Darks need no setup, and are merged over the night's observations.
        lights = [item for item in unfinished if getattr(item, "light_left_s", 0.0) > 0]
        # The setups still to come are those the night's layout holds.
        setup_s = sum(
            (
                event.duration_s or 0.0
                for event in getattr(getattr(self, "_schedule", None), "night_events", None) or []
                if lights and event.kind == "setup" and event.state != "done"
            ),
            0.0,
        )
        # The library lays the night out; its end is the one the cards show,
        # so that setups and waits count. The spare darkness after it is no
        # work. Where nothing is laid out, the exposures left are all there is.
        # While the night goes on, what is over says nothing of the darks that
        # follow it. Once it has ended, nothing is left of it.
        is_over = state.state in ("done", "idle")
        ends = [
            event.end_utc
            for event in getattr(getattr(self, "_schedule", None), "night_events", None) or []
            if event.kind != "dark"
            and event.end_utc is not None
            and (is_over or getattr(event, "state", "next") != "done")
        ]
        if ends and (lights or darks) and state.step != "parking":
            left_s = max((max(ends) - read_at).total_seconds(), 0.0)
        else:
            left_s = sum(item.light_left_s for item in lights)
            left_s += sum((row.exposure_s or 0.0) * max(row.count - row.frames_taken, 0) for row in darks)
        ends_at = None
        if is_going and left_s > 0:
            ends_at = (read_at + timedelta(seconds=left_s)).isoformat(timespec="seconds")
        # Equal darks of several rows are taken once, so they are added once.
        planned_s = sum(getattr(item.plan, "exposure_s", 0.0) for item in observations)
        if darks:
            planned_s -= sum(
                (getattr(row, "exposure_s", 0.0) or 0.0) * getattr(row, "count", 0)
                for item in observations
                for row in item.plan.exposures
                if getattr(row, "frame_type", None) not in (None, "LIGHT")
            )
            planned_s += sum((row.exposure_s or 0.0) * row.count for row in darks)
        return {
            "night_exposure_s": planned_s,
            "night_left_s": left_s,
            "night_setup_s": setup_s,
            "night_ends_at": ends_at,
        }

    def _time_left(
        self, state: SessionState, telescope: dict[str, Any], totals: dict[str, Any]
    ) -> dict[str, Any]:
        """Take off the part of the picture under way that is already over.

        A picture counts as not taken until it is saved, so the totals hold the
        whole of the one under way, and the end would move later as it runs.
        The camera's countdown says how much of it is over. The end is worked
        out only from counts that were read after this picture began, and is
        kept while the picture is saved.

        Parameters
        ----------
        state : `SessionState`
            The session.
        telescope : `dict`
            The last polled telescope status.
        totals : `dict`
            As `_night_totals`.

        Returns
        -------
        totals : `dict`
            The same, with the end and the time left corrected.
        """
        events = getattr(self._schedule, "night_events", None) or []
        ends_at = totals.get("night_ends_at")
        is_taking = state.state in GOING_PHASES and state.step in ("imaging", "dithering")
        if ends_at is None or not is_taking:
            self._night_end = None
            return totals
        # A target that waits for its set time ends then, however far this
        # one is: only what comes before the wait ends sooner.
        is_held = any(event.kind == "gap" and event.state == "next" for event in events)
        counted = stretch_end(events) if is_held else datetime.fromisoformat(ends_at)
        read_at = self._schedule_read[1]
        now = datetime.now(UTC)
        left_s = _exposure_left_s(telescope.get("camera_status"))
        length_s = None if state.exposure is None else state.exposure.exposure_s
        if counted is not None and left_s is not None and length_s and left_s <= length_s + 1:
            began = now - timedelta(seconds=max(length_s - left_s, 0.0))
            if began <= self._counts_read_at:
                self._night_end = counted - (read_at - began)
                self._exposure_length_s = length_s
            else:
                # A picture was saved since the counts were read: read again.
                self._read_at = None
        if is_held or self._night_end is None or self._night_end < now:
            return totals
        return {
            **totals,
            "night_left_s": max((self._night_end - read_at).total_seconds(), 0.0),
            "night_ends_at": self._night_end.isoformat(timespec="seconds"),
        }

    def _end_under_way(self) -> tuple[datetime, float] | None:
        """Give when what is under way ends, for the times on the cards.

        Returns
        -------
        end, exposure_s : `tuple` [`datetime`, `float`] or `None`
            As `_time_left` worked it out, with the length of the picture
            under way in seconds. `None` without one.
        """
        end = self._night_end
        if end is None or end < datetime.now(UTC):
            return None
        return end, self._exposure_length_s

    def _note_darks(self, state: Any) -> None:
        """Keep how many calibration frames the session has seen taken.

        A frame is on the telescope computer for a while before it is here to
        be counted. Darks and biases that stopped to wait for you were set
        aside; a flat that was saved fitted.
        """
        if state.target_name != CALIBRATION_NAME:
            return
        night = observing_night_id(time.time())
        seen = self._darks_seen[1] if self._darks_seen[0] == night else {}
        if state.state == "paused":
            self._darks_seen = (night, {key: count for key, count in seen.items() if key[0] == "FLAT"})
            return
        exposure = state.exposure
        if exposure is None or exposure.exposure_s is None:
            return
        # The session names the frame being taken: "Dark", "Bias" or "Flat L".
        kind, _, filter_name = exposure.filter.partition(" ")
        key = (
            kind.upper(),
            filter_name if kind == "Flat" else "",
            exposure.exposure_s if kind == "Dark" else None,
        )
        taken = exposure.frames_taken
        schedule = getattr(self, "_schedule", None)
        rows = [row for row in getattr(schedule, "night_darks", None) or [] if line_key(row) == key]
        # Ekos counts its own job alone, which was sent with the frames then
        # missing: after a second start, the earlier frames count too.
        planned = getattr(exposure, "frames_planned", None)
        if len(rows) == 1 and planned is not None and rows[0].count >= planned:
            taken = rows[0].count - (planned - taken)
        self._darks_seen = (night, {**seen, key: taken})

    def _darks_taken_tonight(self) -> dict[tuple[str, str, float | None], int]:
        """Give the calibration frames seen taken tonight, by line.

        Returns
        -------
        taken : `dict` [`tuple`, `int`]
            By `line_key`. Empty on another night.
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
            state = self._compose().model_dump()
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

    def night_phase(self) -> str | None:
        """Say where the session stands, for the watch on the equipment.

        Returns
        -------
        phase : `str` or `None`
            ``"running"``, ``"paused"``, ``"closing"`` while the session ends
            or the telescope parks, or ``"offline"`` while a session that holds
            the telescope cannot be read. `None` without a session or before
            the first read. It never waits for the telescope.
        """
        if not self._has_read:
            return None
        state = self._publish()
        if self._is_parking or state.get("step") == "parking" or state.get("state") == "stopping":
            return "closing"
        if state.get("state") in ("running", "pausing"):
            return "running"
        if state.get("state") == "paused":
            return "paused"
        return "offline" if state.get("state") == "offline" and self.is_locked() else None

    def waits_for_time(self) -> bool:
        """Say whether the session waits for a set time now. Reads no device.

        Returns
        -------
        waits : `bool`
            `True` while the night's layout, as last read, holds a gap that is
            under way.
        """
        events = getattr(self._schedule, "night_events", None) or []
        return any(event.kind == "gap" and event.state == "running" for event in events)

    def reads_unasked_park(self) -> bool:
        """Say whether the session reads "parking" with no end under way.

        The step reads so once every target has ended, also the ones that were
        given up, while the night may only wait. A real end shows as
        ``stopping``, or is a park of this app.

        Returns
        -------
        is_unasked : `bool`
            `True` for such a reading. It never waits for the telescope.
        """
        if not self._has_read or self._is_parking:
            return False
        state = self._publish()
        return state.get("step") == "parking" and state.get("state") in ("running", "pausing")

    def dark_folder(self) -> str | None:
        """Give the folder of the calibration frames. Reads no device.

        Returns
        -------
        folder : `str` or `None`
            ``"Flat"``, ``"Dark"`` or ``"Bias"`` while the session takes or
            waits for its calibration frames: that of the frames taken last.
        """
        report = self._library.reported
        if report.target_name != CALIBRATION_NAME:
            return None
        if report.exposure is not None:
            kind = report.exposure.filter.partition(" ")[0]
            self._calibration_folder = kind if kind in ("Flat", "Bias") else "Dark"
        return self._calibration_folder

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

    def current_state(self) -> SessionState:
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

    def begin_imaging(self, in_daylight: bool = False, solar_filter_attached: bool = False) -> SessionState:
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
        if not self._library.is_going():
            self._library.ended_reason = ""
            self._library.failed = self._library.refused = False
        try:
            self._library.is_starting = True
            try:
                self._publish()
                schedule = self._session_schedule()
                # A night may hold darks alone, with no observation.
                if schedule is None or not (schedule.observations or getattr(schedule, "night_darks", None)):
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
                self._library.failed = self._library.refused = True
                self._publish()
            raise
        self.note_plan_changed()
        return self._answer()

    def pause_imaging(self) -> SessionState:
        """Pause after the picture being taken.

        Returns
        -------
        state : `dict`
            The state after the request.
        """
        self._refuse_unless_offered("pause")
        self._library.pause()
        return self._answer()

    def skip_target(self, target_id: str | None = None) -> SessionState:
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
        if target_id is not None and self.get_status()["target_id"] != target_id:
            raise ConflictError("The telescope has already moved on to the next target.")
        self._refuse_unless_offered("skip")
        # A change still on its way goes in first, so that it is not left out.
        sending = self._send_thread
        if sending is not None:
            sending.join(timeout=_SEND_WAIT_SECONDS)
        self._library.skip()
        self.note_plan_changed()
        return self._answer()

    def send_change(self) -> None:
        """Give a running night what was just changed of tonight's plan.

        It returns at once; the telescope gets the plan on another thread. A
        paused night gets it with Resume.
        """
        # The last read serves here, so that the click is answered at once.
        if not self._library.can_command() or self.current_state()["state"] != "running":
            return
        with self._send_lock:
            self._send_wanted = True
            if self._send_thread is not None:
                return
            self._send_thread = threading.Thread(target=self._send_changes, name="send-change", daemon=True)
            self._send_thread.start()

    def _send_changes(self) -> None:
        """Send the plan until no newer change waits."""
        while True:
            with self._send_lock:
                if not self._send_wanted:
                    self._send_thread = None
                    return
                self._send_wanted = False
            try:
                # Read anew: a pause or a stop pressed since holds.
                self._library.refresh()
                if self._publish()["state"] != "running":
                    continue
                schedule = self._session_schedule()
                if schedule is None:
                    continue
                self._library.send_change(schedule)
                self.note_plan_changed()
                self._plan_service.note_sent()
            except (AstrometricsError, OSError, ValueError) as error:
                # A night this app did not send, or a telescope that is gone.
                logger.warning("The change of tonight's plan was not sent: %s", error)
            except Exception:  # a send that breaks must not end the sending
                logger.exception("The change of tonight's plan was not sent")

    def take_darks(self) -> SessionState:
        """End the night, park, and hold the missing calibration for you.

        Returns
        -------
        state : `dict`
            The state after the request.

        Raises
        ------
        ConflictError
            If nothing is planned for tonight.

        Notes
        -----
        Also raises `PermissionDeniedError` while this app may not command the
        telescope, and the library's own refusal.
        """
        self._refuse_without_the_telescope()
        if self._library.is_call_running():
            return self._answer()
        schedule = self._session_schedule()
        if schedule is None:
            raise ConflictError("Nothing is planned for tonight.")
        self._confirmed = frozenset()
        self._message = ""
        self._library.take_darks(schedule)
        self.note_plan_changed()
        return self._answer()

    def finish_observation(self, observation_id: str) -> SessionState:
        """Mark one observation of tonight finished.

        The one being taken is ended first, and the night goes on with the
        next target. A later one is taken out of the running night.

        Parameters
        ----------
        observation_id : `str`
            The observation.

        Returns
        -------
        state : `dict`
            The state after the request.

        Notes
        -----
        Raises the library's own refusal, such as to end the target being
        taken while the session is paused.
        """
        schedule = self._session_schedule()
        observation = next(
            (item for item in getattr(schedule, "observations", []) if item.id == observation_id), None
        )
        if (self._library.is_going() or self._is_paused) and observation is not None:
            current = self.get_status()["target_id"]
            if observation.target_id == current:
                self.skip_target(current)
        self._plan_service.edit_observation(observation_id, status="complete")
        self.note_plan_changed()
        return self._answer()

    def _refuse_without_the_telescope(self) -> None:
        """Refuse a command while this app may not command the telescope.

        Raises
        ------
        PermissionDeniedError
            If another program runs it, or it was not read yet.
        """
        if not self._library.can_command():
            raise PermissionDeniedError(
                "The telescope is run by another program."
                if self._is_telescope_reached()
                else CHECKING_MESSAGE
            )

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
        # With no night reported yet, the library decides what it does.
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

    def stop_imaging(self, park: bool = False) -> SessionState:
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
