"""Purpose: `PlannerObservations`, the observations of the planner.

Reached as ``wayfinder.planner.observations``.

Description: An observation is one target, planned and captured. `get` and
`query` read observations; their frames, counts and status are worked out on
each read. `create` plans a target, `update` changes the plan or the status,
and `delete` removes one that has no pictures. Every change checks the
revision the observation object carries. Each method is a thin wrapper of one
owner function in `wayfindinglib.observation.planning.observation_records`.
"""

from collections.abc import Sequence
from datetime import date
from typing import Any, Literal

from astrometricslib import ObservatoryConfiguration, Target
from astrometricslib.arguments import Page, TimeInput
from wayfindinglib.models.planning.delete_result import DeleteResult
from wayfindinglib.models.planning.framing import Framing
from wayfindinglib.models.planning.observation import (
    DitherConfig,
    ExposureRequest,
    Observation,
    ObservationTiming,
)
from wayfindinglib.observation.planning.planning_context import PlanningContext

__all__ = ["PlannerObservations"]


class PlannerObservations:
    """The planned, suggested and captured observations.

    Parameters
    ----------
    context : `PlanningContext`
        The settings and storage the planner's groups share.
    """

    def __init__(self, context: PlanningContext) -> None:
        self._context = context

    def get(self, observation_id: str) -> Observation | None:
        """Read one observation by its id.

        Owner:
            wayfindinglib.observation.planning.observation_records.get_observation

        Parameters
        ----------
        observation_id : `str`
            The observation's id.

        Returns
        -------
        observation : `Observation` or `None`
            The observation, or `None` when none has that id.
        """
        from wayfindinglib.observation.planning.observation_records import get_observation

        return get_observation(self._context, observation_id)

    def query(
        self,
        *,
        target: Target | None = None,
        night: str | date | None = None,
        status: str | Sequence[str] | None = None,
        since: TimeInput | None = None,
        until: TimeInput | None = None,
        order_by: Literal["newest", "time", "gain"] | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> Page[Observation]:
        """List observations.

        Owner:
            wayfindinglib.observation.planning.observation_records.query_observations

        Parameters
        ----------
        target : `Target`, optional
            Only this target's. A night may have more than one.
        night : `str` or `datetime.date`, optional
            Only those of this observing night, such as ``"2026-12-22"``.
        status : `str` or `~collections.abc.Sequence` [`str`], optional
            Only these statuses: ``suggested``, ``dismissed``, ``planned``,
            ``running``, ``complete`` or ``incomplete``.
        since, until : `TimeInput`, optional
            Only nights in this range. An observation with no night counts by
            the day it was made.
        order_by : `str`, optional
            ``"newest"`` (the default) gives the newest night first,
            ``"time"`` the order they were taken in, and ``"gain"`` the ones
            an hour helps most first.
        limit : `int`, optional
            The most observations to return. `None` returns every match.
        offset : `int`, optional
            How many matches to skip.

        Returns
        -------
        observations : `Page` [`Observation`]
            The matching observations.
        """
        from wayfindinglib.observation.planning.observation_records import query_observations

        return query_observations(self._context, target, night, status, since, until, order_by, limit, offset)

    def create(
        self,
        target: Target,
        exposures: Sequence[ExposureRequest] = (),
        *,
        dither: DitherConfig | None = None,
        minimum_altitude_deg: float | None = None,
        timing: ObservationTiming = ObservationTiming.SOONEST,
        timing_at: TimeInput | None = None,
        framing: Framing | None = None,
        configuration: ObservatoryConfiguration | None = None,
        notes: str = "",
    ) -> Observation:
        """Plan one target. It has no night until it is put in a schedule.

        A target that is planned already may be planned again.

        Owner:
            wayfindinglib.observation.planning.observation_records.create_observation

        Parameters
        ----------
        target : `Target`
            The library target.
        exposures : `~collections.abc.Sequence` [`ExposureRequest`], optional
            The exposures to take, in order.
        dither : `DitherConfig`, optional
            How to shift the pointing between exposures. Not at all when
            omitted.
        minimum_altitude_deg : `float`, optional
            The lowest altitude to photograph the target at.
        timing : `ObservationTiming`, optional
            When it is to run: as soon as possible, not before a time, or
            done by a time. Done by a time is an estimate from what the
            exposures need; nothing is cut off then.
        timing_at : `TimeInput`, optional
            The time to start at or to finish by. Needed with such a
            `timing`, and refused without one.
        framing : `Framing`, optional
            Where the camera points.
        configuration : `ObservatoryConfiguration`, optional
            The equipment. The default one when omitted.
        notes : `str`, optional
            Your own text.

        Returns
        -------
        observation : `Observation`
            The stored observation.

        Notes
        -----
        Raises `InvalidArgumentError` for a ``timing_at`` that has passed or
        falls in daylight, and for a filter that is not set up.
        """
        from wayfindinglib.observation.planning.observation_records import create_observation

        return create_observation(
            self._context,
            target,
            exposures,
            dither,
            minimum_altitude_deg,
            timing,
            timing_at,
            framing,
            configuration,
            notes,
        )

    def update(self, observation: Observation, **changes: Any) -> Observation:
        """Change an observation's plan, notes or status.

        Owner:
            wayfindinglib.observation.planning.observation_records.update_observation

        Parameters
        ----------
        observation : `Observation`
            The observation as last read; its revision must be the stored
            one.
        **changes : `Any`
            The plan: ``exposures``, ``dither``, ``minimum_altitude_deg``,
            ``timing``, ``timing_at``, ``framing`` and ``configuration``.
            ``timing`` of ``SOONEST`` clears the time. Changing the
            plan of a suggestion accepts it. ``notes``. ``status``:
            ``"planned"`` accepts a suggestion, ``"dismissed"`` hides it
            until its evidence changes, and ``"suggested"`` brings it back.
            ``"complete"`` marks an observation on a night's schedule finished
            with the pictures it has: no run takes another picture of it, and
            its darks are still taken. While a session runs, the next
            `~wayfindinglib.Observatory.start` takes it out of the night
            (`~wayfindinglib.Observatory.skip` ends the target being taken).

        Returns
        -------
        observation : `Observation`
            The stored observation.

        Notes
        -----
        Raises `ConflictError` if the observation changed since it was read,
        or its plan is changed after it has pictures. To take more, create
        another observation of the target. A new time or filter is refused
        as by `create`. While a session runs, the target being taken and one
        with pictures cannot be changed (`ConflictError`); any other can, and
        `~wayfindinglib.Observatory.start` sends it to the telescope.
        """
        from wayfindinglib.observation.planning.observation_records import update_observation

        return update_observation(self._context, observation, changes)

    def delete(self, observation: Observation) -> DeleteResult:
        """Remove a planned or suggested observation. No frame is touched.

        Owner:
            wayfindinglib.observation.planning.observation_records.delete_observation

        Parameters
        ----------
        observation : `Observation`
            The observation as last read; its revision must be the stored
            one.

        Returns
        -------
        result : `DeleteResult`
            The id removed.

        Notes
        -----
        Raises `ConflictError` if it has pictures.
        """
        from wayfindinglib.observation.planning.observation_records import delete_observation

        return delete_observation(self._context, observation)
