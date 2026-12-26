"""Purpose: The work behind `observatory.start`: take a night's observations.

Description: `ScheduleRun` connects what is stored to the step-by-step runner
(`queue_step`). Before each step it reads the schedule again, so
observations that were added or reordered meanwhile are seen, and lists the
ones that still miss exposures. While the step goes on it stores, for each
observation, when the app took it and how many frames the camera gave. The
frames' own observation is worked out from those times on every read.

`run_observations` checks that the run may start, does step after step as one
job, and says what came of it. The pause and the stop are in
`observatory.control.observing_run`.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING, Any, Literal

from astrometricslib import JobSummary
from astrometricslib.exceptions import ConflictError, InvalidArgumentError, NotFoundError
from astrometricslib.jobs import registered_job
from wayfindinglib.data_access import plan_store
from wayfindinglib.models.planning.observation import Observation, ObservationTiming
from wayfindinglib.models.planning.stored_plan import StoredObservation
from wayfindinglib.models.session.observation_run_result import ObservationRunResult
from wayfindinglib.models.session.schedule_run_state import (
    QueuedObservation,
    QueueEntryStatus,
    RunStatus,
    ScheduleRunState,
)
from wayfindinglib.observation.execution.imaging_queue import imaging_dependencies
from wayfindinglib.observation.execution.queue_runner import has_pending, run_queue
from wayfindinglib.observation.execution.queue_step import advance_run
from wayfindinglib.observation.planning.night_window import night_dark, sun_is_up
from wayfindinglib.observation.planning.start_time import measured_setup_s, planned_start
from wayfindinglib.observation.planning.target_rise import first_time_within, lowest_altitude_deg
from wayfindinglib.observatory.control.hardware_operations import require_authoritative
from wayfindinglib.observatory.control.observing_run import RUN_CAPABILITIES
from wayfindinglib.shared.frame_sharing import TargetFrameReader
from wayfindinglib.shared.observation_reading import ObservationReader, current_night
from wayfindinglib.shared.remaining_time import OverheadLookup
from wayfindinglib.shared.sun_check import Visit, targets_near_sun

if TYPE_CHECKING:
    from astrometricslib import Astrometrics
    from wayfindinglib.drivers.butler import DiskButler
    from wayfindinglib.models.planning.observation_schedule import ObservationSchedule
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = ["JOB_TYPE", "ScheduleRun", "run_observations"]

_ENDED = (QueueEntryStatus.COMPLETED, QueueEntryStatus.FAILED)
"""The states of an entry that the run has finished with."""

_ENDED_EARLY = (RunStatus.SUSPENDED, RunStatus.ABORTED)
"""The states of a run that was held back or stopped."""

JOB_TYPE = "observation_run"
"""The type of the job that a run is recorded as."""

SKIPPED_ALL = "You skipped everything that was left, so there is nothing to take."
"""Why a run whose missing exposures were all skipped was not started."""

NOTHING_MISSING = "No exposure is missing."
"""Why a run with nothing to do was skipped."""


PAST_DAWN = "It is past dawn. Nothing can be taken tonight."
NOTHING_BEFORE_DAWN = "Nothing on the schedule can be taken before dawn."
"""Why a start is refused when the dark leaves no time."""

SUN_IS_UP = "The Sun is up, so nothing was started."
"""Why a start by day is refused unless it is asked for."""

NEAR_THE_SUN = "A target is at or near the Sun, so nothing was started."
"""Why a start is refused until a solar filter is confirmed."""


def refuse_unconfirmed(
    site: Mapping[str, float] | None, near_sun: list[str], *, in_daylight: bool, takes_light: bool = True
) -> None:
    """Refuse a start that needs a leave it was not given.

    One refusal names every leave that is missing, so an app asks once.

    Parameters
    ----------
    site : `~collections.abc.Mapping` or `None`
        The telescope's place.
    near_sun : `list` [`str`]
        The targets near the Sun with no solar filter confirmed.
    in_daylight : `bool`
        Whether a start by day is asked for.
    takes_light : `bool`, optional
        Whether pictures of the sky are to be taken. Darks move nothing and
        need no leave.

    Raises
    ------
    ConflictError
        With ``daylight``, or ``solarFilter`` and ``nearSun``, in its details.
    """
    if not takes_light:
        return
    missing: dict[str, Any] = {}
    if not in_daylight and sun_is_up(site, datetime.now(UTC)):
        missing["daylight"] = True
    if near_sun:
        missing["solarFilter"] = True
        missing["nearSun"] = near_sun
    if missing:
        raise ConflictError(NEAR_THE_SUN if near_sun else SUN_IS_UP, details=missing)


def _darkness(site: Mapping[str, float] | None, cards: Any) -> tuple[datetime | None, str]:
    """Find when the night of the plan gets fully dark, as the cards have it.

    The schedule the apps show is the one source, so a start and its cards
    speak of the same night also on a computer in another time zone than the
    telescope.

    Parameters
    ----------
    site : `~collections.abc.Mapping` or `None`
        The telescope's place.
    cards : `ObservationSchedule` or `None`
        The night's schedule with its times; `None` without a planner.

    Returns
    -------
    dusk : `datetime` or `None`
        When the night is fully dark, or at its darkest where it never is.
        `None` when it is not known.
    note : `str`
        A remark for a night that never gets fully dark, else empty.
    """
    dusk = getattr(cards, "dark_start_at", None)
    sunset = getattr(cards, "sunset_at", None)
    if dusk is not None or sunset is None or site is None:
        return dusk, ""
    # No full dark: the darkest span of the night that begins at that sunset.
    night = (sunset + timedelta(hours=site["longitude"] / 15.0)).date()
    dusk, _dawn, _is_fully_dark = night_dark(
        site["latitude"], site["longitude"], site.get("elevation", 0.0), night
    )
    return dusk, "It does not get fully dark tonight, so the darkest hours are used."


class ScheduleRun:
    """One run of a plan: what it has done, and what is left.

    Parameters
    ----------
    butler : `DiskButler`
        The storage.
    astrometrics : `Astrometrics`
        The science library handle. The frames are read once, at the start:
        what the run itself takes is counted as it is taken.
    plan : `ObservationSchedule` or `Observation`
        What to take. A single observation is taken alone, also when it is in
        a schedule.
    site : `~collections.abc.Mapping`, optional
        ``latitude``, ``longitude`` and ``elevation``. Without it nothing
        waits for darkness.
    telescope : `Telescope`, optional
        The telescope in use, whose lowest altitude a target must be above.
    """

    def __init__(
        self,
        butler: DiskButler,
        astrometrics: Astrometrics,
        plan: ObservationSchedule | Observation,
        site: Mapping[str, float] | None = None,
        telescope: Any = None,
        planned_night: Callable[[str], Any] | None = None,
        *,
        in_daylight: bool = False,
    ) -> None:
        self._butler = butler
        self._site = site
        self._telescope = telescope
        self._astrometrics = astrometrics
        self._night = current_night(datetime.now(UTC))
        self._planned_night = planned_night
        self._cards: Any = None
        self.by_day = in_daylight and sun_is_up(site, datetime.now(UTC))
        """Whether this is a start by day: it waits for no dark, and nothing
        that needs stars is done."""
        self._dusk, self.night_note = (None, "") if self.by_day else _darkness(site, self._night_cards())
        self._too_late: dict[str, str] | None = None
        self._frames = TargetFrameReader(astrometrics)
        self._overheads = OverheadLookup(partial(butler.get_all, "ekos_session_context"))
        self._observation_id = plan.id if isinstance(plan, Observation) else None
        self._schedule_id = plan.id
        if isinstance(plan, Observation):
            stored = butler.read_plan().observations.get(plan.id)
            self._schedule_id = (None if stored is None else stored.schedule_id) or ""
        self._finished: dict[str, QueuedObservation] = {}
        self.job: Any = None
        """The handle of the job that the run is recorded as."""
        self.started: list[str] = []
        """The observations the run worked on, by id, in order."""

    def _night_cards(self) -> Any:
        """Give the night's schedule as the apps show it, read once.

        Returns
        -------
        cards : `ObservationSchedule` or `None`
            `None` without a planner.
        """
        if self._cards is None and self._planned_night is not None:
            self._cards = self._planned_night(self._night)
        return self._cards

    def _reader(self) -> ObservationReader:
        """Read the plan as it is stored now.

        Returns
        -------
        reader : `ObservationReader`
            A fresh reader.
        """
        return ObservationReader(
            self._butler.read_plan(), self._frames, datetime.now(UTC), overheads=self._overheads
        )

    def _planned(self, reader: ObservationReader) -> list[StoredObservation]:
        """List the observations of the plan, in the order to take them.

        Parameters
        ----------
        reader : `ObservationReader`
            Holds the stored records.

        Returns
        -------
        observations : `list` [`StoredObservation`]
            The observations.

        Raises
        ------
        NotFoundError
            If the schedule or the observation is no longer stored.
        """
        records = reader.records
        if self._observation_id is not None:
            observation = records.observations.get(self._observation_id)
            if observation is None:
                raise NotFoundError(
                    f"No observation {self._observation_id!r}.",
                    details={"observation_id": self._observation_id},
                )
            return [observation]
        schedule = records.schedules.get(self._schedule_id)
        if schedule is None:
            raise NotFoundError(
                f"No observation schedule {self._schedule_id!r}.", details={"schedule_id": self._schedule_id}
            )
        return [records.observations[key] for key in schedule.observation_ids if key in records.observations]

    def check(self) -> None:
        """Refuse a plan that is not for tonight.

        Raises
        ------
        InvalidArgumentError
            If it is for another night, or is only suggested.

        Notes
        -----
        Raises `NotFoundError` if it is not stored.
        """
        reader = self._reader()
        observations = self._planned(reader)
        if self._observation_id is not None:
            night = observations[0].night
            if observations[0].state != "planned":
                raise InvalidArgumentError(
                    "This observation is not planned. Plan it first, then run it.",
                    details={"observation_id": self._observation_id, "status": observations[0].state},
                )
        else:
            schedule = reader.records.schedules[self._schedule_id]
            night = schedule.night
            if schedule.state != "planned":
                raise InvalidArgumentError(
                    "This schedule is only suggested. Make it the schedule of the night first, then run it.",
                    details={"schedule_id": schedule.id, "status": schedule.state},
                )
        if night is not None and night != self._night:
            raise InvalidArgumentError(
                f"This plan is for the night of {night}, and tonight is {self._night}. "
                "Plan the observations again for tonight.",
                details={"night": night, "tonight": self._night},
            )

    @property
    def too_late(self) -> dict[str, str]:
        """The observations that cannot be taken before the dark ends.

        Worked out once, when first asked, from the forecast the apps show: a
        target whose first picture is expected at or after the end of the
        dark, or any target once dawn has passed.

        Returns
        -------
        too_late : `dict` [`str`, `str`]
            Each such observation's target, by observation id.
        """
        if self._too_late is None:
            self._too_late = {}
            schedule = None if self.by_day else self._night_cards()
            end = None if schedule is None else schedule.dark_end_at
            if end is not None:
                is_past = datetime.now(UTC) >= end
                for item in schedule.observations:
                    expected = item.expected
                    start = None if expected is None else expected.start_at
                    if start is None and expected is not None and expected.problem_kind == "after_dawn":
                        start = end
                    if is_past or (start is not None and start >= end):
                        self._too_late[item.id] = item.target_id
        return self._too_late

    def nothing_in_time(self) -> str:
        """Say why nothing can be taken before the dark ends.

        Returns
        -------
        reason : `str`
            `PAST_DAWN` once dawn has passed, else `NOTHING_BEFORE_DAWN`.
        """
        end = getattr(self._night_cards(), "dark_end_at", None)
        return PAST_DAWN if end is not None and datetime.now(UTC) >= end else NOTHING_BEFORE_DAWN

    def near_sun(self, mount_at: tuple[float, float] | None = None) -> list[str]:
        """List the targets left to take that come too close to the Sun.

        Parameters
        ----------
        mount_at : `tuple` [`float`, `float`], optional
            Where the mount points, in ICRS degrees.

        Returns
        -------
        target_ids : `list` [`str`]
            The targets.
        """
        reader = self._reader()
        visits = []
        for observation in self._planned(reader):
            missing = reader.missing(observation)
            if observation.skipped_at is not None or not missing:
                continue
            rows = observation.plan.exposures
            length_s = sum(
                count * rows[row].exposure_s
                for row, count in missing.items()
                if rows[row].frame_type == "LIGHT"
            )
            if length_s:
                is_set = observation.plan.timing == ObservationTiming.START_AT
                start_at = observation.plan.timing_at if is_set else None
                visits.append(Visit(observation.target_id, length_s, start_at))
        return targets_near_sun(self._astrometrics, self._site, visits, datetime.now(UTC), mount_at)

    def takes_light(self) -> bool:
        """Say whether pictures of the sky are left to take.

        Returns
        -------
        takes_light : `bool`
            `False` when at most darks are left.
        """
        return any(
            request.frame_type == "LIGHT"
            for entry in self.state().queue
            for request in entry.exposure_requests
        )

    def state(self) -> ScheduleRunState:
        """List what is left to take, from the plan as stored now.

        Returns
        -------
        state : `ScheduleRunState`
            One waiting entry for each observation with exposures missing,
            in the schedule's order, and the entries this run has finished.

        Notes
        -----
        Raises `NotFoundError` if the plan is no longer stored.
        """
        now = datetime.now(UTC)
        reader = self._reader()
        state = ScheduleRunState(id=self._schedule_id or self._observation_id or "")
        for observation in self._planned(reader):
            if observation.id in self._finished:
                state.queue.append(self._finished[observation.id])
                continue
            missing = reader.missing(observation)
            if not missing or observation.skipped_at is not None:
                continue
            if observation.id in self.too_late:
                # Its darks are still the night's to take.
                rows = observation.plan.exposures
                missing = {row: count for row, count in missing.items() if rows[row].frame_type != "LIGHT"}
                if not missing:
                    continue
            state.queue.append(
                QueuedObservation(
                    id=observation.id,
                    target_id=observation.target_id,
                    exposure_requests=[
                        observation.plan.exposures[row].model_copy(update={"count": count})
                        for row, count in missing.items()
                    ],
                    plan_rows=list(missing),
                    dither_config=observation.plan.dither,
                    computed_start_time=self._start_of(observation, reader, now),
                    not_before=self._first_picture_floor(observation),
                )
            )
        return state

    def _first_picture_floor(self, observation: StoredObservation) -> datetime | None:
        """Give the earliest moment of an observation's first picture.

        Returns
        -------
        moment : `datetime` or `None`
            The start its plan asks for, else full darkness; `None` when
            neither is known.
        """
        plan = observation.plan
        if plan.timing == ObservationTiming.START_AT and plan.timing_at is not None:
            return plan.timing_at
        return self._dusk

    def _start_of(self, observation: StoredObservation, reader: ObservationReader, now: datetime) -> datetime:
        """Give when an observation may start.

        That is the latest of now, the start its plan asks for (which is its
        setup time before full darkness at the earliest), and the moment its
        target is first above the lowest altitude.

        Returns
        -------
        start : `datetime`
            The moment. A target with no position, or one that does not get
            high enough in the next day, does not wait for its altitude.
        """
        plan = observation.plan
        config = getattr(self._frames.astrometrics, "config", None)
        logs = getattr(config, "get_logs_db_path", None)
        # The first one taken tonight also has the guider to calibrate. A new
        # run after a pause has finished nothing, so the night's pictures say.
        is_first = not self._finished and not any(
            any(run.capture_started_at for run in other.runs) or reader.read(other).captured
            for other in list(reader.records.observations.values())
            if other.night == observation.night and other.id != observation.id
        )
        setup_s = 0.0 if logs is None else measured_setup_s(logs(), is_first=is_first)
        # What is left is only needed to count back from a finish time.
        is_counted = plan.timing == ObservationTiming.FINISH_BY
        remaining = reader.read(observation).remaining if is_counted else None
        planned = planned_start(plan, remaining, setup_s, self._dusk)
        start = now if planned is None else max(planned, now)
        target = None if self._site is None else self._astrometrics.targets.get(observation.target_id)
        if target is None or target.sky is None:
            return start
        floor = lowest_altitude_deg(
            (
                other.plan.minimum_altitude_deg
                for other in self._planned(reader)
                if other.target_id == observation.target_id
            ),
            self._telescope,
        )
        risen = first_time_within(
            float(target.sky.ra.deg), float(target.sky.dec.deg), self._site, floor, start
        )
        return start if risen is None else risen

    def entry_started(self, entry: QueuedObservation) -> None:
        """Store that the app begins to take an observation.

        Parameters
        ----------
        entry : `QueuedObservation`
            The entry.
        """
        self.started.append(entry.id)
        job_id = self.job.job_id if self.job is not None else None
        plan_store.mark_run_started(self._butler, entry.id, self._schedule_id, self._night, job_id)

    def capture_started(self, entry: QueuedObservation) -> None:
        """Store that the first exposure begins, now the slew is over.

        Parameters
        ----------
        entry : `QueuedObservation`
            The entry.
        """
        plan_store.mark_capture_started(self._butler, entry.id)

    def frame_taken(self, entry: QueuedObservation, request_index: int) -> None:
        """Store that the camera took one more frame.

        Parameters
        ----------
        entry : `QueuedObservation`
            The entry.
        request_index : `int`
            The place of the request in the entry.
        """
        row = entry.plan_rows[request_index]
        request = entry.exposure_requests[request_index]
        plan_store.note_frame(self._butler, entry.id, row, request, entry.dither_config)
        entry.frames_captured += 1
        if self.job is not None:
            done, asked = entry.frames_captured, sum(request.count for request in entry.exposure_requests)
            self.job.report_count(done, asked, f"{entry.target_id}: {done} of {asked} frames")

    def checkpoint(self, state: ScheduleRunState) -> None:
        """Store how each entry ended.

        Parameters
        ----------
        state : `ScheduleRunState`
            The run's state at the end of a step.
        """
        ended = [entry for entry in state.queue if entry.status in _ENDED and entry.id not in self._finished]
        for entry in ended:
            self._finished[entry.id] = entry
        if not ended:
            return
        closed = [
            (
                entry.id,
                entry.actual_end_time,
                entry.status == QueueEntryStatus.COMPLETED,
                entry.status_detail,
            )
            for entry in ended
        ]
        plan_store.finish_entries(self._butler, closed, state.status == RunStatus.ABORTED)

    def end(self, reason: str) -> None:
        """Close what an error left open, and keep why the run ended.

        Parameters
        ----------
        reason : `str`
            For the schedule, as a sentence. An empty text changes nothing.
        """
        plan_store.end_run(self._butler, self.started, self._schedule_id, reason)

    def nothing_reason(self) -> str:
        """Say why the plan holds nothing to take.

        Returns
        -------
        reason : `str`
            `SKIPPED_ALL` or `NOTHING_MISSING`.

        Notes
        -----
        Raises `NotFoundError` if the plan is no longer stored.
        """
        reader = self._reader()
        skipped = any(item.skipped_at is not None and reader.missing(item) for item in self._planned(reader))
        return SKIPPED_ALL if skipped else NOTHING_MISSING

    def result(self, job: JobSummary, reason: str) -> ObservationRunResult:
        """Say what the run did.

        Parameters
        ----------
        job : `JobSummary`
            The job.
        reason : `str`
            Why the run ended early. Empty when it did not.

        Returns
        -------
        result : `ObservationRunResult`
            The schedule and the observations as they are now.
        """
        reader = self._reader()
        records = reader.records
        schedule = records.schedules.get(self._schedule_id)
        observations = [
            reader.read(records.observations[key]) for key in self.started if key in records.observations
        ]
        outcome: Literal["ran", "skipped", "stopped"] = "ran" if self.started else "skipped"
        return ObservationRunResult(
            job=job,
            outcome="stopped" if reason else outcome,
            schedule=None if schedule is None else reader.read_schedule(schedule),
            observations=observations,
            reason=reason or ("" if self.started else self.nothing_reason()),
            notes=[
                *([self.night_note] if self.night_note else []),
                *(
                    f"{observation.target_id}: {observation.reason}"
                    for observation in observations
                    if observation.status == "incomplete"
                ),
            ],
        )


def _summary(astrometrics: Astrometrics, job_id: str | None, subject: str) -> JobSummary:
    """Read the job of a run.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library handle.
    job_id : `str` or `None`
        The job.
    subject : `str`
        What the job works on.

    Returns
    -------
    summary : `JobSummary`
        The job as stored, or only its id and type when it cannot be read.
    """
    found = astrometrics.jobs.get(job_id) if job_id else None
    return found or JobSummary(id=job_id or "", job_type=JOB_TYPE, target_id=subject, status="completed")


def run_observations(
    context: ControlContext,
    plan: ObservationSchedule | Observation,
    *,
    in_daylight: bool = False,
    solar_filter_attached: bool = False,
) -> ObservationRunResult:
    """Take what is missing of tonight's plan, one observation after another.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the storage, safety, the policy, the mount and the camera.
    plan : `ObservationSchedule` or `Observation`
        What to take.

    Returns
    -------
    result : `ObservationRunResult`
        What the run did.

    Raises
    ------
    ConflictError
        If nothing on the plan can be taken before the dark ends.

    Notes
    -----
    This blocks until the run ends. Before anything is sent or recorded it
    raises `PermissionDeniedError` unless the app may command the mount and
    the camera, `ConflictError` if a run goes on or nothing can be taken
    before the dark ends, `NotFoundError` if the plan is not stored and
    `InvalidArgumentError` if it is not for tonight.
    """
    for capability in RUN_CAPABILITIES:
        require_authoritative(context, capability)
    observing = context.observing_run
    with observing.going(context):
        run = ScheduleRun(
            context.butler,
            context.astrometrics,
            plan,
            context.observer_location(),
            context.active_telescope(),
            context.planned_night,
            in_daylight=in_daylight,
        )
        run.check()
        refuse_unconfirmed(
            context.observer_location(),
            [] if solar_filter_attached else run.near_sun(),
            in_daylight=in_daylight,
            takes_light=run.takes_light(),
        )
        if not run.state().queue and run.too_late:
            raise ConflictError(run.nothing_in_time())
        dependencies = imaging_dependencies(context, run)

        def step() -> ScheduleRunState:
            """Take one observation, then list what is left.

            The list is made again after the step, so what was taken meanwhile
            is counted.

            Returns
            -------
            state : `ScheduleRunState`
                What is left, and whether the run was held back or stopped.
            """
            done = advance_run(run.state(), dependencies)
            left = run.state()
            left.status = done.status if done.status in _ENDED_EARLY else RunStatus.RUNNING
            left.status_detail = done.status_detail
            return left

        subject = plan.target_id if isinstance(plan, Observation) else f"Night of {plan.night}"
        with registered_job(job_type=JOB_TYPE, target_id=subject) as job:
            run.job = job
            reason = ""
            try:
                state = run_queue(step, lambda: observing.is_pausing, observing.wait)
                if state is not None and state.status in _ENDED_EARLY:
                    reason = state.status_detail
                elif observing.is_pausing and has_pending(state):
                    reason = "Paused by you."
            finally:
                run.end(reason)
            job.mark(
                "completed", 100, progress_total=100, message=reason or "Every observation had its turn."
            )
    return run.result(_summary(context.astrometrics, job.job_id, subject), reason)
