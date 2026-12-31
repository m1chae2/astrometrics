"""Purpose: Give the active equipment's limits, as worked out on demand.

Description: The performance envelope is assembled in Foundation
(`wayfindinglib.observatory.performance.nights.envelope_assembly`), so
Planning can read it too. This module is the Control side's way to ask for
it: it reads the recorded nights first and can leave nights out.
"""

from __future__ import annotations

from collections.abc import Collection
from typing import TYPE_CHECKING

from astrometricslib.arguments import TimeInput, observing_night_id, to_epoch_seconds

if TYPE_CHECKING:
    from wayfindinglib.models.equipment_and_site.performance_envelope import PerformanceEnvelope
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = ["get_performance_envelope"]


def get_performance_envelope(
    context: ControlContext,
    until: TimeInput | None = None,
    exclude_nights: Collection[str] | None = None,
) -> PerformanceEnvelope | None:
    """Work out the active equipment's limits.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the active equipment and the recorded data.
    until : `str`, `datetime` or `astropy.time.Time`, optional
        Use only the nights that began before the observing night of this
        moment for the baseline limits. Every recorded night when omitted.
    exclude_nights : `Collection` [`str`], optional
        Nights to leave out of every source of the limits.

    Returns
    -------
    envelope : `PerformanceEnvelope` or `None`
        The limits. `None` if no telescope and camera are active.

    Notes
    -----
    Raises `InvalidArgumentError` if `until` cannot be read as a time.
    """
    from wayfindinglib.observatory.performance.nights import night_analysis

    until_seconds = to_epoch_seconds(until, "until")
    before_night = None if until_seconds is None else observing_night_id(until_seconds)
    excluded = list(exclude_nights) if exclude_nights is not None else None
    contexts, runs = night_analysis.recorded_sessions(context)
    return night_analysis.performance_envelope(
        context, None, before_night, contexts, runs, {}, exclude_nights=excluded
    )
