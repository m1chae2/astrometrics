"""Purpose: `PlannerSchedules`, the schedules of the planner.

Reached as ``wayfinder.planner.schedules``.

Description: A schedule is one night's group of observations, in the order
they are to be taken. A night has at most one, and a target may be in it more
than once. `get` and `query` read schedules; `create`, `update` and `delete`
change them. Every change checks the revision the schedule object carries.

Each method is a thin wrapper of one owner function in
`wayfindinglib.observation.planning`.
"""

from collections.abc import Sequence
from datetime import date
from typing import Any

from astrometricslib import ObservatoryConfiguration
from astrometricslib.arguments import Page, TimeInput
from wayfindinglib.models.planning.delete_result import DeleteResult
from wayfindinglib.models.planning.observation import Observation
from wayfindinglib.models.planning.observation_schedule import ObservationSchedule
from wayfindinglib.observation.planning.planning_context import PlanningContext

__all__ = ["PlannerSchedules"]


class PlannerSchedules:
    """The schedules of observations, one for each night.

    Parameters
    ----------
    context : `PlanningContext`
        The settings and storage the planner's groups share.
    """

    def __init__(self, context: PlanningContext) -> None:
        self._context = context

    def get(self, night: str | date) -> ObservationSchedule:
        """Read the schedule of one night.

        Owner:
            wayfindinglib.observation.planning.schedule_records.get_schedule

        Parameters
        ----------
        night : `str` or `datetime.date`
            The observing night, such as ``"2026-12-22"``.

        Returns
        -------
        schedule : `ObservationSchedule`
            The night's schedule with its times: darkness, the Moon, the
            events and each observation's ``expected``, and the frames taken
            of its own calibration rows (``calibration_taken``). With
            nothing planned it is empty and not stored, and its id is empty. A
            suggested schedule is found with `query`.
        """
        from wayfindinglib.observation.planning.schedule_records import get_schedule

        return get_schedule(self._context, night)

    def query(
        self,
        *,
        night: str | date | None = None,
        status: str | Sequence[str] | None = None,
        since: TimeInput | None = None,
        until: TimeInput | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> Page[ObservationSchedule]:
        """List schedules, newest night first.

        Owner:
            wayfindinglib.observation.planning.schedule_records.query_schedules

        Parameters
        ----------
        night : `str` or `datetime.date`, optional
            Only the schedule of this observing night, such as
            ``"2026-12-22"``.
        status : `str` or `~collections.abc.Sequence` [`str`], optional
            Only these statuses: ``suggested``, ``planned``, ``running``,
            ``complete`` or ``incomplete``.
        since, until : `TimeInput`, optional
            Only nights in this range.
        limit : `int`, optional
            The most schedules to return. `None` returns every match.
        offset : `int`, optional
            How many matches to skip.

        Returns
        -------
        schedules : `Page` [`ObservationSchedule`]
            The matching schedules, each with its observations.
        """
        from wayfindinglib.observation.planning.schedule_records import query_schedules

        return query_schedules(self._context, night, status, since, until, limit, offset)

    def create(
        self,
        night: str | date,
        observations: Sequence[Observation] = (),
        *,
        configuration: ObservatoryConfiguration | None = None,
    ) -> ObservationSchedule:
        """Make the schedule of one night.

        A suggestion that is put in becomes planned. To take a target twice,
        give two observations of it. The schedule the library suggested for
        the night is replaced.

        Owner:
            wayfindinglib.observation.planning.schedule_records.create_schedule

        Parameters
        ----------
        night : `str` or `datetime.date`
            The observing night, such as ``"2026-12-22"``.
        observations : `~collections.abc.Sequence` [`Observation`], optional
            The observations, in the order to take them.
        configuration : `ObservatoryConfiguration`, optional
            The equipment. The default one when omitted.

        Returns
        -------
        schedule : `ObservationSchedule`
            The stored schedule.

        Notes
        -----
        Raises `ConflictError` if the night already has a schedule, or an
        observation is in another one.
        """
        from wayfindinglib.observation.planning.schedule_records import create_schedule

        return create_schedule(self._context, night, observations, configuration)

    def update(self, schedule: ObservationSchedule, **changes: Any) -> ObservationSchedule:
        """Change a schedule. Changing a suggested one accepts it.

        Owner:
            wayfindinglib.observation.planning.schedule_records.update_schedule

        Parameters
        ----------
        schedule : `ObservationSchedule`
            The schedule as last read; its revision must be the stored one.
        **changes : `Any`
            ``observations``: the whole new list, so you add, take out and
            reorder with it. ``calibration``: the whole new list of the
            night's own calibration frames, `ExposureRequest` rows of frame
            type ``DARK``, ``FLAT`` or ``BIAS``. A flat with ``exposure_s``
            `None` gets its exposure found automatically, and names its
            filter when the telescope has a filter wheel. A bias may leave
            ``exposure_s`` `None`: it is taken with the camera's shortest. A
            gain or offset left out is that of the camera's newest light
            frame, a binning left out is 1. ``checklist``: the whole new list;
            an item whose ``ticked_at`` changed is ticked. ``night``: another
            night.
            ``calibration_taken`` cannot be set: it is worked out on each read.

        Returns
        -------
        schedule : `ObservationSchedule`
            The stored schedule.

        Notes
        -----
        Raises `ConflictError` if the schedule changed since it was read, an
        observation that has pictures is left out, an observation is in
        another schedule, or a session runs and the change would come ahead
        of the target being taken, reorder those with pictures, or change
        tonight's calibration or night. Raises `InvalidArgumentError` for a
        calibration row that is not a dark, flat or bias row, or that the
        camera cannot take.
        """
        from wayfindinglib.observation.planning.schedule_records import update_schedule

        return update_schedule(self._context, schedule, changes)

    def arrange(
        self, schedule: ObservationSchedule | None = None, *, night: str | date | None = None
    ) -> ObservationSchedule:
        """Put a night in the order with the least air mass, or build it.

        With a schedule, or when the night has one, only its order changes,
        and what does not fit the night goes to its end. Without one, or with
        an empty one, it is filled from your planned observations and then the
        suggestions, with what fits wholly in the dark. A night that holds only
        dark frames counts as empty, and keeps them. A start at or finish by
        time is kept. No exposure is changed.

        Owner:
            wayfindinglib.observation.planning.night_scheduling.arrange

        Parameters
        ----------
        schedule : `ObservationSchedule`, optional
            The schedule to sort, as last read.
        night : `str` or `datetime.date`, optional
            The observing night, when no schedule is given. Tonight when
            omitted.

        Returns
        -------
        schedule : `ObservationSchedule`
            The stored schedule.

        Notes
        -----
        Raises `ConflictError` while a session runs, or if the schedule changed
        since it was read.
        """
        from wayfindinglib.observation.planning.night_scheduling import arrange

        return arrange(self._context, schedule, night)

    def delete(self, schedule: ObservationSchedule) -> DeleteResult:
        """Remove a schedule. Its observations are taken out of it.

        They stay planned, with no night. A suggestion that `arrange` or a
        suggested schedule chose, unchanged and never run, is a suggestion
        again.

        Owner:
            wayfindinglib.observation.planning.schedule_records.delete_schedule

        Parameters
        ----------
        schedule : `ObservationSchedule`
            The schedule as last read; its revision must be the stored one.

        Returns
        -------
        result : `DeleteResult`
            The id removed.

        Notes
        -----
        Raises `ConflictError` if one of its observations has pictures.
        """
        from wayfindinglib.observation.planning.schedule_records import delete_schedule

        return delete_schedule(self._context, schedule)
