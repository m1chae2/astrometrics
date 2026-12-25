"""Purpose: `PlannerPackages`, the packages of the planner.

Reached as ``wayfinder.planner.packages``.

Description: A package is one night's group of observations, in the order
they are to be taken. A night has at most one, and a target may be in it more
than once. `get` and `query` read packages; `create`, `update` and `delete`
change them. Every change checks the revision the package object carries.

Each method is a thin wrapper of one owner function in
`wayfindinglib.tasks.planning_tasks`.
"""

from collections.abc import Sequence
from datetime import date
from typing import Any

from astrometricslib import ObservatoryConfiguration
from astrometricslib.arguments import Page, TimeInput
from wayfindinglib.models.planning.delete_result import DeleteResult
from wayfindinglib.models.planning.observation import Observation
from wayfindinglib.models.planning.observation_package import ObservationPackage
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
            Only these statuses: ``suggested``, ``planned``, ``running``,
            ``complete`` or ``incomplete``.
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
        give two observations of it. The package the library suggested for
        the night is replaced.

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
        """Change a package. Changing a suggested one accepts it.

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

    def schedule(
        self, package: ObservationPackage | None = None, *, night: str | date | None = None
    ) -> ObservationPackage:
        """Put a night in the order with the least air mass, or build it.

        With a package, or when the night has one, only its order changes,
        and what does not fit the night goes to its end. Without one, or with
        an empty one, it is filled from your planned observations and then the
        suggestions, with what fits wholly in the dark. A start at or finish
        by time is kept. No exposure is changed.

        Owner:
            wayfindinglib.tasks.planning_tasks.night_scheduling.schedule

        Parameters
        ----------
        package : `ObservationPackage`, optional
            The package to sort, as last read.
        night : `str` or `datetime.date`, optional
            The observing night, when no package is given. Tonight when
            omitted.

        Returns
        -------
        package : `ObservationPackage`
            The stored package.

        Notes
        -----
        Raises `ConflictError` while a session runs, or if the package changed
        since it was read.
        """
        from wayfindinglib.tasks.planning_tasks.night_scheduling import schedule

        return schedule(self._context, package, night)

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
