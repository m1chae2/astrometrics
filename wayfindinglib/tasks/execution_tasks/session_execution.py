"""Purpose: The work behind `execution`: run and stop a night's package.

Description: `PackageRun` connects the stored package to the step-by-step
runner (`session_runner`). Before each step it reads the package again, so
observations that were added or reordered meanwhile are seen, and lists the
ones that still miss exposures. While the step goes on it stores, for each
observation, when the app took it and how many frames the camera gave. The
frames' own observation is worked out from those times on every read.

`run_package` does one step, or step after step. `build_recorder` makes the
recorder that saves the weather during a night.
"""

from __future__ import annotations

import logging
import os
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from astrometricslib.exceptions import NotFoundError
from wayfindinglib.analytics.frame_sharing import TargetFrameReader, missing_exposures
from wayfindinglib.analytics.observation_reading import ObservationReader
from wayfindinglib.models.planning.stored_plan import ObservationRun
from wayfindinglib.models.session.observation_session import (
    ObservationSession,
    QueuedObservation,
    QueueEntryStatus,
    SessionStatus,
)
from wayfindinglib.tasks.execution_tasks.imaging_queue import imaging_dependencies
from wayfindinglib.tasks.execution_tasks.queue_runner import run_queue
from wayfindinglib.tasks.execution_tasks.session_recorder import WeatherRecorder
from wayfindinglib.tasks.execution_tasks.session_runner import advance_session

if TYPE_CHECKING:
    import threading

    from astrometricslib import Astrometrics
    from wayfindinglib.api.observatory.context import ControlContext
    from wayfindinglib.drivers.butler import DiskButler, PlanRecords
    from wayfindinglib.models.planning.observation_package import ObservationPackage

__all__ = ["PackageRun", "build_recorder", "read_package", "run_package", "store_stop_reason"]

logger = logging.getLogger(__name__)

_ENDED = (QueueEntryStatus.COMPLETED, QueueEntryStatus.FAILED)
"""The states of an entry that the run has finished with."""


def read_package(butler: DiskButler, astrometrics: Astrometrics, package_id: str) -> ObservationPackage:
    """Read a package as it is now.

    Parameters
    ----------
    butler : `DiskButler`
        The storage.
    astrometrics : `Astrometrics`
        The science library handle, for the frames.
    package_id : `str`
        The package.

    Returns
    -------
    package : `ObservationPackage`
        The package.

    Raises
    ------
    NotFoundError
        If it is no longer stored.
    """
    reader = ObservationReader(butler.read_plan(), TargetFrameReader(astrometrics), datetime.now(UTC))
    stored = reader.records.packages.get(package_id)
    if stored is None:
        raise NotFoundError(f"No observation package {package_id!r}.", details={"package_id": package_id})
    return reader.read_package(stored)


class PackageRun:
    """One run of a package: what it has done, and what is left.

    Parameters
    ----------
    butler : `DiskButler`
        The storage.
    astrometrics : `Astrometrics`
        The science library handle. The frames are read once, at the start:
        what the run itself takes is counted as it is taken.
    package_id : `str`
        The package.
    """

    def __init__(self, butler: DiskButler, astrometrics: Astrometrics, package_id: str) -> None:
        self._butler = butler
        self._frames = TargetFrameReader(astrometrics)
        self._package_id = package_id
        self._finished: dict[str, QueuedObservation] = {}

    def session(self) -> ObservationSession:
        """List what is left to take, from the package as stored now.

        Returns
        -------
        session : `ObservationSession`
            One waiting entry for each observation with exposures missing,
            in the package's order, and the entries this run has finished.

        Raises
        ------
        NotFoundError
            If the package is no longer stored.
        """
        now = datetime.now(UTC)
        reader = ObservationReader(self._butler.read_plan(), self._frames, now)
        package = reader.records.packages.get(self._package_id)
        if package is None:
            raise NotFoundError(
                f"No observation package {self._package_id!r}.", details={"package_id": self._package_id}
            )
        session = ObservationSession(id=self._package_id)
        for key in package.observation_ids:
            if key in self._finished:
                session.queue.append(self._finished[key])
                continue
            observation = reader.records.observations.get(key)
            if observation is None:
                continue
            missing = missing_exposures(observation, reader.share_of(observation))
            if not missing:
                continue
            session.queue.append(
                QueuedObservation(
                    id=observation.id,
                    target_id=observation.target_id,
                    exposure_requests=[
                        observation.plan.exposures[row].model_copy(update={"count": count})
                        for row, count in missing.items()
                    ],
                    plan_rows=list(missing),
                    dither_config=observation.plan.dither,
                    computed_start_time=observation.plan.start_at or now,
                )
            )
        return session

    def entry_started(self, entry: QueuedObservation) -> None:
        """Store that the app begins to take an observation.

        Parameters
        ----------
        entry : `QueuedObservation`
            The entry.
        """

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
            package = records.packages.get(self._package_id)
            if package is not None:
                package.reason = ""

        self._butler.change_plan(start)

    def frames_taken(self, entry: QueuedObservation, request_index: int, count: int) -> None:
        """Store the frames that one exposure request gave.

        Parameters
        ----------
        entry : `QueuedObservation`
            The entry.
        request_index : `int`
            The place of the request in the entry.
        count : `int`
            The frames the camera took.
        """

        def add(records: PlanRecords) -> None:
            """Add the frames to the open run."""
            observation = records.observations.get(entry.id)
            if observation is None or not observation.runs:
                return
            run = observation.runs[-1]
            run.frames_taken[entry.plan_rows[request_index]] += count
            run.ended_at = datetime.now(UTC)

        self._butler.change_plan(add)

    def checkpoint(self, session: ObservationSession) -> None:
        """Store how each entry ended, and why the run was held back.

        Parameters
        ----------
        session : `ObservationSession`
            The run's state at the end of a step.
        """
        ended = [
            entry for entry in session.queue if entry.status in _ENDED and entry.id not in self._finished
        ]
        for entry in ended:
            self._finished[entry.id] = entry
        suspended = session.status == SessionStatus.SUSPENDED
        if not ended and not suspended:
            return

        def store(records: PlanRecords) -> None:
            """Close the runs that ended."""
            for entry in ended:
                observation = records.observations.get(entry.id)
                if observation is None or not observation.runs or not observation.runs[-1].is_open:
                    continue
                run = observation.runs[-1]
                run.is_open = False
                run.ended_at = entry.actual_end_time or datetime.now(UTC)
                run.stop_reason = "" if entry.status == QueueEntryStatus.COMPLETED else entry.status_detail
            package = records.packages.get(self._package_id)
            if package is not None and suspended:
                package.reason = session.status_detail

        self._butler.change_plan(store)

    def close(self) -> None:
        """Close a run that an unexpected error left open."""

        def close_open(records: PlanRecords) -> None:
            """Close this program's open runs of the package."""
            for observation in records.observations.values():
                if observation.package_id != self._package_id:
                    continue
                for run in observation.runs:
                    if run.is_open and run.process_id == os.getpid():
                        run.is_open = False
                        run.stop_reason = "The run broke off."

        self._butler.change_plan(close_open)


def run_package(
    context: ControlContext,
    butler: DiskButler,
    astrometrics: Astrometrics,
    package: ObservationPackage,
    stop: threading.Event | None = None,
) -> ObservationPackage | None:
    """Take a package's observations: one, or one after another.

    Parameters
    ----------
    context : `ControlContext`
        Supplies safety, the policy, the mount and the camera.
    butler : `DiskButler`
        The storage.
    astrometrics : `Astrometrics`
        The science library handle.
    package : `ObservationPackage`
        The package.
    stop : `threading.Event`, optional
        Given, go on until nothing is left to take, the safety check holds
        the run back, or `stop` is set. This blocks.

    Returns
    -------
    package : `ObservationPackage` or `None`
        The package after the last step (`None` if `stop` was already set).
    """
    run = PackageRun(butler, astrometrics, package.id)
    dependencies = imaging_dependencies(context, run)

    def step() -> ObservationSession:
        """Take one observation, then list what is left.

        The list is made again after the step, so an observation that was
        added during a long exposure is not missed.

        Returns
        -------
        session : `ObservationSession`
            What is left, and whether the run was held back.
        """
        done = advance_session(run.session(), dependencies)
        left = run.session()
        left.status = done.status if done.status == SessionStatus.SUSPENDED else SessionStatus.RUNNING
        left.status_detail = done.status_detail
        return left

    try:
        session = step() if stop is None else run_queue(step, stop)
    finally:
        run.close()
    return None if session is None else read_package(butler, astrometrics, package.id)


def store_stop_reason(butler: DiskButler, package_id: str, reason: str) -> None:
    """Keep why the user stopped a package. What was not taken stays planned.

    Parameters
    ----------
    butler : `DiskButler`
        The storage.
    package_id : `str`
        The package.
    reason : `str`
        Why, in one sentence.

    Notes
    -----
    Raises `NotFoundError` if the package is no longer stored.
    """

    def store(records: PlanRecords) -> None:
        """Set the package's reason.

        Raises
        ------
        NotFoundError
            If the package is no longer stored.
        """
        package = records.packages.get(package_id)
        if package is None:
            raise NotFoundError(f"No observation package {package_id!r}.", details={"package_id": package_id})
        package.reason = reason

    butler.change_plan(store)


def build_recorder(
    context: ControlContext, butler: DiskButler, snapshot_interval_s: int = 300
) -> WeatherRecorder:
    """Build the recorder that saves a night's weather.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the INDI session.
    butler : `DiskButler`
        Where the readings are saved.
    snapshot_interval_s : `int`, optional
        How often a reading is saved, in seconds.

    Returns
    -------
    recorder : `WeatherRecorder`
        The recorder, not yet running.
    """
    return WeatherRecorder(context.driver, butler, snapshot_interval_s)
