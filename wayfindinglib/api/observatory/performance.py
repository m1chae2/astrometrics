"""Purpose: `observatory.performance`, how the equipment did.

Description: One night, every night, and what the equipment normally manages.
It is worked out from the guide logs, the Ekos logs, the plate solves and the
frames. The results of a finished night are stored, and worked out again only
when something they rest on changes. How good the pictures are is not here:
that is in the ``quality`` of each frame. Each method is a thin wrapper of one
owner function.
"""

from datetime import date

from astrometricslib.arguments import Page, TimeInput
from astrometricslib.jobs import background_job
from wayfindinglib.models.equipment_and_site.equipment_limits import EquipmentLimits
from wayfindinglib.models.session.equipment_performance import NightPerformance
from wayfindinglib.observatory.control.context import ControlChild

__all__ = ["EquipmentPerformance"]


class EquipmentPerformance(ControlChild):
    """How the equipment did on past nights, and what it normally manages."""

    @background_job("diagnostics", grace_period_seconds=20.0)
    def get(self, night: str | date) -> NightPerformance | None:
        """Say how the equipment did on one night.

        Owner:
            wayfindinglib.observatory.performance.nights.performance_records.get_performance

        Parameters
        ----------
        night : `str` or `datetime.date`
            The local date on which the night began, such as
            ``"2026-09-24"``.

        Returns
        -------
        performance : `NightPerformance` or `None`
            Guiding, pointing, tracking, focus and lost time, with the
            night's guiding runs and alignments. A value that was not
            measured is `None`. The whole record is `None` when nothing is
            recorded for the night.
        """
        from wayfindinglib.observatory.performance.nights.performance_records import get_performance

        return get_performance(self._context, night)

    @background_job("diagnostics", grace_period_seconds=20.0)
    def query(
        self,
        *,
        since: TimeInput | None = None,
        until: TimeInput | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> Page[NightPerformance]:
        """Say how the equipment did on each night, newest first.

        A night is listed when it has frames of the default equipment,
        guiding, plate solves or an Ekos record. The first read after a new
        night or a change of the equipment may take a minute; later ones are
        quick.

        Owner:
            wayfindinglib.observatory.performance.nights.performance_records.query_performance

        Parameters
        ----------
        since, until : `TimeInput`, optional
            Only the nights in this range.
        limit : `int`, optional
            The most nights to return. `None` returns every one.
        offset : `int`, optional
            How many nights to skip.

        Returns
        -------
        nights : `Page` [`NightPerformance`]
            One record for each night.
        """
        from wayfindinglib.observatory.performance.nights.performance_records import query_performance

        return query_performance(self._context, since=since, until=until, limit=limit, offset=offset)

    @background_job("diagnostics", grace_period_seconds=20.0)
    def get_limits(self) -> EquipmentLimits | None:
        """Say what the default equipment normally manages.

        The limits come from the equipment itself, the width of its stars and
        how it did on every recorded night.

        Owner:
            wayfindinglib.observatory.performance.nights.performance_records.get_limits

        Returns
        -------
        limits : `EquipmentLimits` or `None`
            The limits, how risky each part of the sky is for tracking, and
            notes on what each limit rests on. A limit without enough data is
            `None`. The whole record is `None` when no telescope and camera
            are chosen.
        """
        from wayfindinglib.observatory.performance.nights.performance_records import get_limits

        return get_limits(self._context)
