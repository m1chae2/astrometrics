"""Purpose: `PlannerPackages`, the packages of the planner.

Reached as ``wayfinder.planner.packages``.

Description: A package is one night's group of observations, in the order
they are to be taken. A night has at most one, and a target may be in it more
than once. `get` and `query` read packages; `create`, `update` and `delete`
change them. Every change checks the revision the package object carries.

The library's suggestions (`record_suggestions`) and a target's depth goal are
reached from here too. Each method is a thin wrapper of one owner function in
`wayfindinglib.tasks.planning_tasks`.
"""

from collections.abc import Sequence
from datetime import date
from typing import Any

from astrometricslib import ObservatoryConfiguration, Target
from astrometricslib.arguments import Page, TimeInput
from astrometricslib.jobs import background_job
from wayfindinglib.models.planning.delete_result import DeleteResult
from wayfindinglib.models.planning.depth_goal import DepthGoalStatus, DepthLevel
from wayfindinglib.models.planning.observation import Observation
from wayfindinglib.models.planning.observation_package import ObservationPackage
from wayfindinglib.models.planning.suggestion_log import ObservationChange, SuggestionLogEntry
from wayfindinglib.tasks.planning_tasks.planning_context import PlanningContext

__all__ = ["PlannerPackages"]


class PlannerPackages:
    """The packages of observations, one for each night.

    Parameters
    ----------
    context : `PlanningContext`
        The settings and storage the planner's groups share.
    """

    def __init__(self, context: PlanningContext) -> None:
        self._context = context

    def get(self, package_id: str) -> ObservationPackage | None:
        """Read one package by its id.

        Owner:
            wayfindinglib.tasks.planning_tasks.package_records.get_package

        Parameters
        ----------
        package_id : `str`
            The package's id.

        Returns
        -------
        package : `ObservationPackage` or `None`
            The package, or `None` when none has that id.
        """
        from wayfindinglib.tasks.planning_tasks.package_records import get_package

        return get_package(self._context, package_id)

    def query(
        self,
        *,
        night: str | date | None = None,
        status: str | Sequence[str] | None = None,
        since: TimeInput | None = None,
        until: TimeInput | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> Page[ObservationPackage]:
        """List packages, newest night first.

        Owner:
            wayfindinglib.tasks.planning_tasks.package_records.query_packages

        Parameters
        ----------
        night : `str` or `datetime.date`, optional
            Only the package of this observing night, such as
            ``"2026-12-22"``.
        status : `str` or `~collections.abc.Sequence` [`str`], optional
            Only these statuses: ``planned``, ``running``, ``complete`` or
            ``incomplete``.
        since, until : `TimeInput`, optional
            Only nights in this range.
        limit : `int`, optional
            The most packages to return. `None` returns every match.
        offset : `int`, optional
            How many matches to skip.

        Returns
        -------
        packages : `Page` [`ObservationPackage`]
            The matching packages, each with its observations.
        """
        from wayfindinglib.tasks.planning_tasks.package_records import query_packages

        return query_packages(self._context, night, status, since, until, limit, offset)

    def create(
        self,
        night: str | date,
        observations: Sequence[Observation] = (),
        *,
        configuration: ObservatoryConfiguration | None = None,
    ) -> ObservationPackage:
        """Make the package of one night.

        A suggestion that is put in becomes planned. To take a target twice,
        give two observations of it.

        Owner:
            wayfindinglib.tasks.planning_tasks.package_records.create_package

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
        package : `ObservationPackage`
            The stored package.

        Notes
        -----
        Raises `ConflictError` if the night already has a package, or an
        observation is in another one.
        """
        from wayfindinglib.tasks.planning_tasks.package_records import create_package

        return create_package(self._context, night, observations, configuration)

    def update(self, package: ObservationPackage, **changes: Any) -> ObservationPackage:
        """Change a package.

        Owner:
            wayfindinglib.tasks.planning_tasks.package_records.update_package

        Parameters
        ----------
        package : `ObservationPackage`
            The package as last read; its revision must be the stored one.
        **changes : `Any`
            ``observations``: the whole new list, so you add, take out and
            reorder with it. ``checklist``: the whole new list; an item whose
            ``ticked_at`` changed is ticked. ``night``: another night.

        Returns
        -------
        package : `ObservationPackage`
            The stored package.

        Notes
        -----
        Raises `ConflictError` if the package changed since it was read, an
        observation that has pictures is left out, or an observation is in
        another package.
        """
        from wayfindinglib.tasks.planning_tasks.package_records import update_package

        return update_package(self._context, package, changes)

    def delete(self, package: ObservationPackage) -> DeleteResult:
        """Remove a package. Its observations stay planned, with no night.

        Owner:
            wayfindinglib.tasks.planning_tasks.package_records.delete_package

        Parameters
        ----------
        package : `ObservationPackage`
            The package as last read; its revision must be the stored one.

        Returns
        -------
        result : `DeleteResult`
            The id removed.

        Notes
        -----
        Raises `ConflictError` if one of its observations has pictures.
        """
        from wayfindinglib.tasks.planning_tasks.package_records import delete_package

        return delete_package(self._context, package)

    @background_job("planning", grace_period_seconds=20.0)
    def record_suggestions(self, targets: list[Target] | None = None) -> ObservationChange:
        """Update the suggestions, the checklist and nights with new frames.

        A target whose quality report asks for frames gets one suggested
        observation with exposure rows while its noise is above the library's
        noise goal. A calibration rule adds a checklist item to tonight's
        package. The top targets of tonight's ranking become suggested
        observations tied to tonight. A night that was photographed without a
        plan, for example with Ekos, gets an observation. Missing data never
        deletes a suggestion, a dismissed suggestion stays hidden until its
        evidence changes, and every change is written to the suggestion log
        (`query_suggestion_log`). The run is recorded as a job.

        Owner:
            wayfindinglib.tasks.planning_tasks.suggestion_refresh.record_suggestions

        Parameters
        ----------
        targets : `list` [`Target`], optional
            The targets to refresh, after new frames were measured. `None`
            refreshes every library target and tonight's ranking.

        Returns
        -------
        change : `ObservationChange`
            The ids of the observations added, updated, deleted and recorded,
            the checklist items added, and notes on anything skipped.
        """
        from wayfindinglib.tasks.planning_tasks.suggestion_refresh import record_suggestions

        return record_suggestions(self._context, targets)

    def query_suggestion_log(
        self, *, target: Target | None = None, limit: int | None = None, offset: int = 0
    ) -> Page[SuggestionLogEntry]:
        """List the suggestion lifecycle log, newest first.

        Each line says what happened to a suggested package (created,
        updated, deleted with the cause, dismissed, promoted, completed).

        Owner:
            wayfindinglib.tasks.planning_tasks.suggestion_refresh.query_suggestion_log

        Parameters
        ----------
        target : `Target`, optional
            Only this target's lines.
        limit : `int`, optional
            Most lines to return. `None` (the default) returns every match.
        offset : `int`, optional
            How many matches to skip first.

        Returns
        -------
        entries : `Page` [`SuggestionLogEntry`]
            The log lines.
        """
        from wayfindinglib.tasks.planning_tasks.suggestion_refresh import query_suggestion_log

        return query_suggestion_log(self._context, target, limit, offset)

    def get_depth_goal(self, target: Target) -> DepthGoalStatus:
        """Say how close a target's image is to its chosen depth level.

        The levels are Quick look, Good (the default) and Deep, each a depth
        in magnitudes that depends on the kind of object.

        Owner:
            wayfindinglib.tasks.planning_tasks.depth_goal_tasks.get_depth_goal

        Parameters
        ----------
        target : `Target`
            The target.

        Returns
        -------
        status : `DepthGoalStatus`
            The chosen level, the newest stack's depth, the level it reaches
            and the time to reach the chosen level, with a sentence for a
            novice in ``message``.
        """
        from wayfindinglib.tasks.planning_tasks.depth_goal_tasks import get_depth_goal

        return get_depth_goal(self._context, target)

    def set_depth_goal(self, target: Target, level: DepthLevel | str) -> DepthGoalStatus:
        """Choose a target's depth level.

        The level belongs to the target and is
        kept in wayfindinglib's own database.

        Owner:
            wayfindinglib.tasks.planning_tasks.depth_goal_tasks.set_depth_goal

        Parameters
        ----------
        target : `Target`
            The target.
        level : `DepthLevel` or `str`
            ``"quick_look"``, ``"good"`` or ``"deep"``.

        Returns
        -------
        status : `DepthGoalStatus`
            The status for the new level.
        """
        from wayfindinglib.tasks.planning_tasks.depth_goal_tasks import set_depth_goal

        return set_depth_goal(self._context, target, level)
