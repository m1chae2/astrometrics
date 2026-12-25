"""Purpose: The work behind `observatory.run`: take a night's observations.

Description: `PackageRun` connects what is stored to the step-by-step runner
(`queue_step`). Before each step it reads the package again, so
observations that were added or reordered meanwhile are seen, and lists the
ones that still miss exposures. While the step goes on it stores, for each
observation, when the app took it and how many frames the camera gave. The
frames' own observation is worked out from those times on every read.

`run_observations` checks that the run may start, does step after step as one
job, and says what came of it. The pause and the stop are in
`tasks.control_tasks.observing_run`.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING, Any, Literal

from astrometricslib import JobSummary
from astrometricslib.exceptions import InvalidArgumentError, NotFoundError
from astrometricslib.jobs import registered_job
from wayfindinglib.analytics.frame_sharing import TargetFrameReader, missing_exposures
from wayfindinglib.analytics.night_window import coming_dark
from wayfindinglib.analytics.observation_reading import ObservationReader, current_night
from wayfindinglib.analytics.remaining_time import OverheadLookup
from wayfindinglib.analytics.start_time import measured_setup_s, planned_start
from wayfindinglib.models.planning.observation import Observation, ObservationTiming
from wayfindinglib.models.planning.stored_plan import ObservationRun, StoredObservation
from wayfindinglib.models.session.observation_run_result import ObservationRunResult
from wayfindinglib.models.session.package_run_state import (
    PackageRunState,
    QueuedObservation,
    QueueEntryStatus,
    RunStatus,
)
from wayfindinglib.tasks.control_tasks.hardware_operations import require_authoritative
from wayfindinglib.tasks.control_tasks.observing_run import RUN_CAPABILITIES
from wayfindinglib.tasks.execution_tasks.imaging_queue import imaging_dependencies
from wayfindinglib.tasks.execution_tasks.queue_runner import has_pending, run_queue
from wayfindinglib.tasks.execution_tasks.queue_step import advance_run

if TYPE_CHECKING:
    from astrometricslib import Astrometrics
    from wayfindinglib.api.observatory.context import ControlContext
    from wayfindinglib.drivers.butler import DiskButler, PlanRecords
    from wayfindinglib.models.planning.observation_package import ObservationPackage

__all__ = ["JOB_TYPE", "PackageRun", "run_observations"]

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


def _darkness(site: Mapping[str, float] | None) -> tuple[datetime | None, str]:
    """Say when the sky is next dark enough to start.

    Returns
    -------
    dusk : `datetime` or `None`
        `None` without a site.
    note : `str`
        What to tell of a night that never gets fully dark, or an empty
        string.
    """
    if site is None:
        return None, ""
    dusk, _dawn, is_fully_dark = coming_dark(
        site["latitude"], site["longitude"], site.get("elevation", 0.0), datetime.now(UTC)
    )
    note = "" if is_fully_dark else "It does not get fully dark tonight, so the darkest hours are used."
    return dusk, note


class PackageRun:
    """One run of a plan: what it has done, and what is left.

    Parameters
    ----------
    butler : `DiskButler`
        The storage.
    astrometrics : `Astrometrics`
        The science library handle. The frames are read once, at the start:
        what the run itself takes is counted as it is taken.
    plan : `ObservationPackage` or `Observation`
        What to take. A single observation is taken alone, also when it is in
        a package.
    site : `~collections.abc.Mapping`, optional
        ``latitude``, ``longitude`` and ``elevation``. Without it nothing
        waits for darkness.
    """

    def __init__(
        self,
        butler: DiskButler,
        astrometrics: Astrometrics,
        plan: ObservationPackage | Observation,
        site: Mapping[str, float] | None = None,
    ) -> None:
        self._butler = butler
        self._dusk, self.night_note = _darkness(site)
        self._frames = TargetFrameReader(astrometrics)
        self._overheads = OverheadLookup(partial(butler.get_all, "ekos_session_context"))
        self._observation_id = plan.id if isinstance(plan, Observation) else None
        self._package_id = (plan.package_id or "") if isinstance(plan, Observation) else plan.id
        self._night = current_night(datetime.now(UTC))
        self._finished: dict[str, QueuedObservation] = {}
        self.job: Any = None
        """The handle of the job that the run is recorded as."""
        self.started: list[str] = []
        """The observations the run worked on, by id, in order."""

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
            If the package or the observation is no longer stored.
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
        package = records.packages.get(self._package_id)
        if package is None:
            raise NotFoundError(
                f"No observation package {self._package_id!r}.", details={"package_id": self._package_id}
            )
        return [records.observations[key] for key in package.observation_ids if key in records.observations]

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
            package = reader.records.packages[self._package_id]
            night = package.night
            if package.state != "planned":
                raise InvalidArgumentError(
                    "This package is only suggested. Make it the package of the night first, then run it.",
                    details={"package_id": package.id, "status": package.state},
                )
        if night is not None and night != self._night:
            raise InvalidArgumentError(
                f"This plan is for the night of {night}, and tonight is {self._night}. "
                "Plan the observations again for tonight.",
                details={"night": night, "tonight": self._night},
            )

    def state(self) -> PackageRunState:
        """List what is left to take, from the plan as stored now.

        Returns
        -------
        state : `PackageRunState`
            One waiting entry for each observation with exposures missing,
            in the package's order, and the entries this run has finished.

        Notes
        -----
        Raises `NotFoundError` if the plan is no longer stored.
        """
        now = datetime.now(UTC)
        reader = self._reader()
        state = PackageRunState(id=self._package_id or self._observation_id or "")
        for observation in self._planned(reader):
            if observation.id in self._finished:
                state.queue.append(self._finished[observation.id])
                continue
            missing = missing_exposures(observation, reader.share_of(observation))
            if not missing or observation.skipped_at is not None:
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
                    computed_start_time=self._start_of(observation, reader, not state.queue) or now,
                )
            )
        return state

    def _start_of(
        self, observation: StoredObservation, reader: ObservationReader, is_first: bool
    ) -> datetime | None:
        """Give the earliest start the plan of an observation asks for.

        Returns
        -------
        start : `datetime` or `None`
            `None` for as soon as possible.
        """
        plan = observation.plan
        config = getattr(self._frames.astrometrics, "config", None)
        logs = getattr(config, "get_logs_db_path", None)
        setup_s = 0.0 if logs is None else measured_setup_s(logs(), is_first=is_first)
        # What is left is only needed to count back from a finish time.
        is_counted = plan.timing == ObservationTiming.FINISH_BY
        remaining = reader.read(observation).remaining if is_counted else None
        return planned_start(plan, remaining, setup_s, self._dusk)

    def entry_started(self, entry: QueuedObservation) -> None:
        """Store that the app begins to take an observation.

        Parameters
        ----------
        entry : `QueuedObservation`
            The entry.
        """
        self.started.append(entry.id)

        def start(records: PlanRecords) -> None:
            """Open a run. One left open by a crash is closed first."""
            observation = records.observations.get(entry.id)
            if observation is None:
                return
            for run in observation.runs:
                run.is_open = False
            now = datetime.now(UTC)
            observation.runs.append(
                ObservationRun(
                    started_at=now,
                    ended_at=now,
                    process_id=os.getpid(),
                    frames_taken=[0] * len(observation.plan.exposures),
                )
            )
            observation.job_id = self.job.job_id if self.job is not None else None
            if observation.night is None:
                observation.night = self._night
            package = records.packages.get(self._package_id)
            if package is not None:
                package.reason = ""
                package.job_id = observation.job_id

        self._butler.change_plan(start)

    def capture_started(self, entry: QueuedObservation) -> None:
        """Store that the first exposure begins, now the slew is over.

        Parameters
        ----------
        entry : `QueuedObservation`
            The entry.
        """

        def mark(records: PlanRecords) -> None:
            """Put the time in the open run."""
            observation = records.observations.get(entry.id)
            if observation is not None and observation.runs:
                observation.runs[-1].capture_started_at = datetime.now(UTC)

        self._butler.change_plan(mark)

    def frame_taken(self, entry: QueuedObservation, request_index: int) -> None:
        """Store that the camera took one more frame.

        Parameters
        ----------
        entry : `QueuedObservation`
            The entry.
        request_index : `int`
            The place of the request in the entry.
        """

        def add(records: PlanRecords) -> None:
            """Add the frame to the open run."""
            observation = records.observations.get(entry.id)
            if observation is None or not observation.runs:
                return
            run = observation.runs[-1]
            row = entry.plan_rows[request_index]
            request = entry.exposure_requests[request_index]
            now = datetime.now(UTC)
            before = run.frames_taken[row]
            # The first frame of a row follows the slew or a filter change,
            # which are not pauses between frames.
            if before:
                pause = (now - run.ended_at).total_seconds() - request.exposure_s - request.delay_s
                dither = entry.dither_config
                dithered = dither is not None and dither.enabled and before % dither.every_n_frames == 0
                (run.dither_pauses_s if dithered else run.pauses_s).append(max(pause, 0.0))
            run.frames_taken[row] = before + 1
            run.ended_at = now

        self._butler.change_plan(add)
        entry.frames_captured += 1
        if self.job is not None:
            done, asked = entry.frames_captured, sum(request.count for request in entry.exposure_requests)
            self.job.report_count(done, asked, f"{entry.target_id}: {done} of {asked} frames")

    def checkpoint(self, state: PackageRunState) -> None:
        """Store how each entry ended.

        Parameters
        ----------
        state : `PackageRunState`
            The run's state at the end of a step.
        """
        ended = [entry for entry in state.queue if entry.status in _ENDED and entry.id not in self._finished]
        for entry in ended:
            self._finished[entry.id] = entry
        if not ended:
            return
        was_stopped = state.status == RunStatus.ABORTED

        def store(records: PlanRecords) -> None:
            """Close the runs that ended."""
            for entry in ended:
                observation = records.observations.get(entry.id)
                if observation is None or not observation.runs or not observation.runs[-1].is_open:
                    continue
                run = observation.runs[-1]
                run.is_open = False
                run.ended_at = entry.actual_end_time or datetime.now(UTC)
                # One that was stopped before its first frame stays planned.
                is_untouched = was_stopped and not any(any(item.frames_taken) for item in observation.runs)
                is_whole = entry.status == QueueEntryStatus.COMPLETED
                run.stop_reason = "" if is_whole or is_untouched else entry.status_detail

        self._butler.change_plan(store)

    def end(self, reason: str) -> None:
        """Close what an error left open, and keep why the run ended.

        Parameters
        ----------
        reason : `str`
            For the package, as a sentence. An empty text changes nothing.
        """

        def close_open(records: PlanRecords) -> None:
            """Close this run's open observations."""
            for key in self.started:
                observation = records.observations.get(key)
                for run in observation.runs if observation is not None else []:
                    if run.is_open and run.process_id == os.getpid():
                        run.is_open = False
                        run.stop_reason = "The run broke off."
            package = records.packages.get(self._package_id)
            if package is not None and reason:
                package.reason = reason

        self._butler.change_plan(close_open)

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
        skipped = any(
            item.skipped_at is not None and missing_exposures(item, reader.share_of(item))
            for item in self._planned(reader)
        )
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
            The package and the observations as they are now.
        """
        reader = self._reader()
        records = reader.records
        package = records.packages.get(self._package_id)
        observations = [
            reader.read(records.observations[key]) for key in self.started if key in records.observations
        ]
        outcome: Literal["ran", "skipped", "stopped"] = "ran" if self.started else "skipped"
        return ObservationRunResult(
            job=job,
            outcome="stopped" if reason else outcome,
            package=None if package is None else reader.read_package(package),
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


def run_observations(context: ControlContext, plan: ObservationPackage | Observation) -> ObservationRunResult:
    """Take what is missing of tonight's plan, one observation after another.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the storage, safety, the policy, the mount and the camera.
    plan : `ObservationPackage` or `Observation`
        What to take.

    Returns
    -------
    result : `ObservationRunResult`
        What the run did.

    Notes
    -----
    This blocks until the run ends. Before anything is sent or recorded it
    raises `PermissionDeniedError` unless the app may command the mount and
    the camera, `ConflictError` if a run goes on, `NotFoundError` if the plan
    is not stored and `InvalidArgumentError` if it is not for tonight.
    """
    for capability in RUN_CAPABILITIES:
        require_authoritative(context, capability)
    observing = context.observing_run
    with observing.going(context):
        run = PackageRun(context.butler, context.astrometrics, plan, context.observer_location())
        run.check()
        dependencies = imaging_dependencies(context, run)

        def step() -> PackageRunState:
            """Take one observation, then list what is left.

            The list is made again after the step, so an observation that was
            added during a long exposure is not missed.

            Returns
            -------
            state : `PackageRunState`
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
