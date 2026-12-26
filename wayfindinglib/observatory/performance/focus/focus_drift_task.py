"""Purpose: Work out how the focus drifted during one night.

Description: `focus_drift_for_night` gathers what the fit in
`wayfindinglib.observatory.performance.focus.focus_drift` needs: the star
widths
and focuser temperatures of the night's luminance frames, and the autofocus
runs of the stored Ekos records. How the equipment did on a night
(`performance_records`) shows the result. Nothing here writes.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from astrometricslib import FilterType
from wayfindinglib.models.equipment_and_site.site_profile import SiteProfile
from wayfindinglib.models.quality.statements import TargetStatement
from wayfindinglib.models.session.ekos_session import EkosSessionContext
from wayfindinglib.observatory.performance.capture.allowed_capture_values import filter_names_match
from wayfindinglib.observatory.performance.focus.focus_drift import (
    FocusFrameSample,
    fit_focus_drift,
    focus_drift_statement,
)
from wayfindinglib.shared.frame_observations import FrameObservation
from wayfindinglib.shared.sky_geometry import sky_geometry
from wayfindinglib.shared.star_definitions import most_used_definition

FOCUS_FILTER = FilterType.L
"""The filter whose frames the focus drift is fitted to. Each filter has its
own best focus, so frames of different filters must not share one fit."""


def focus_drift_for_night(
    frames: Sequence[FrameObservation],
    star_widths: Mapping[str, tuple[float, int]],
    contexts: Sequence[EkosSessionContext],
    site: SiteProfile,
    filter_type: FilterType = FOCUS_FILTER,
) -> tuple[Any, list[TargetStatement]]:
    """Fit the focus drift of the night's frames through one filter.

    The frames are those with a star width in pixels, a focuser temperature
    and a time. When the night's frames were measured in two ways, only the
    more numerous kind is used. The autofocus runs are the successful runs of
    the stored Ekos records of the night (those through the luminance filter,
    else those that name no filter).

    Parameters
    ----------
    frames : `~collections.abc.Sequence` [`FrameObservation`]
        The night's frames.
    star_widths : `~collections.abc.Mapping`
        The star width of each frame in pixels, and the version it was
        measured in (`capture_history.read_star_widths`).
    contexts : `~collections.abc.Sequence` [`EkosSessionContext`]
        The night's stored Ekos records.
    site : `SiteProfile`
        The observing site (for the airmass).
    filter_type : `FilterType`, optional
        The filter. Luminance when omitted.

    Returns
    -------
    result, statements : `tuple`
        The fit result and the statement it makes (empty when the data show
        no drift).
    """
    # A slope through widths measured in two ways would mean nothing.
    version = most_used_definition(
        star_widths[frame.frame_id][1] for frame in frames if frame.frame_id in star_widths
    )
    used = [
        frame
        for frame in frames
        if frame.focuser_temperature_c is not None
        and frame.epoch_seconds is not None
        and star_widths.get(frame.frame_id, (None, None))[1] == version
        # A frame that names no filter was taken without one.
        and filter_names_match(frame.capture_setting.filter_name or FilterType.NONE.value, filter_type)
    ]
    airmasses: list[float | None] = [None] * len(used)
    if used and all(frame.ra_deg is not None for frame in used):
        found = sky_geometry(
            [frame.epoch_seconds for frame in used],
            [frame.ra_deg for frame in used],
            [frame.dec_deg for frame in used],
            site.latitude_deg,
            site.longitude_deg,
            site.elevation_m,
        )
        airmasses = [geometry.airmass for geometry in found]
    samples = [
        FocusFrameSample(
            captured_at=datetime.fromtimestamp(frame.epoch_seconds, tz=UTC),
            focuser_temperature_degc=frame.focuser_temperature_c,
            star_width_px=star_widths[frame.frame_id][0],
            airmass=airmass,
        )
        for frame, airmass in zip(used, airmasses, strict=True)
    ]
    runs = [run for record in contexts for run in record.autofocus_runs if run.succeeded]
    through_filter = [
        run for run in runs if run.filter_name and filter_names_match(run.filter_name, filter_type)
    ]
    chosen = through_filter or [run for run in runs if not run.filter_name]
    times = [datetime.fromtimestamp(run.timestamp, tz=UTC) for run in chosen]
    result = fit_focus_drift(samples, times)
    statement = focus_drift_statement(result)
    return result, [statement] if statement is not None else []


__all__ = ["focus_drift_for_night"]
