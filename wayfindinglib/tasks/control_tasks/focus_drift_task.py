"""Purpose: Work out how the focus drifted during one night.

Description: `focus_drift_for_night` gathers what the fit in
`wayfindinglib.analytics.result_quality.focus_drift` needs: the star widths
and focuser temperatures of the night's luminance frames, and the autofocus
runs of the stored Ekos records. How the equipment did on a night
(`performance_records`) shows the result. Nothing here writes.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from astrometricslib import CaptureSetting, FilterType
from astrometricslib.reports import (
    MeasurementReference,
    MeasurementStatus,
    QualityMeasurement,
    SubjectLevel,
)
from wayfindinglib.analytics.result_quality.allowed_capture_values import filter_names_match
from wayfindinglib.analytics.result_quality.focus_drift import (
    FocusFrameSample,
    fit_focus_drift,
    focus_drift_statement,
)
from wayfindinglib.analytics.result_quality.library_inputs import LibraryInputs
from wayfindinglib.analytics.result_quality.observing_values import FrameObservingInputs, observing_values
from wayfindinglib.analytics.result_quality.rules import FOCUSER_TEMPERATURE_METRIC, STAR_WIDTH_PIXELS_METRIC
from wayfindinglib.analytics.star_definitions import most_used_definition
from wayfindinglib.models.quality.statements import TargetStatement
from wayfindinglib.models.session.ekos_session import EkosSessionContext

FOCUS_FILTER = FilterType.L
"""The filter whose frames the focus drift is fitted to. Each filter has its
own best focus, so frames of different filters must not share one fit."""


def _latest_values(rows: Iterable[QualityMeasurement], metric: str) -> dict[str, QualityMeasurement]:
    """Pick the newest measured row of a metric for each frame.

    Parameters
    ----------
    rows : `Iterable` [`QualityMeasurement`]
        Frame rows.
    metric : `str`
        The metric.

    Returns
    -------
    latest : `dict` [`str`, `QualityMeasurement`]
        The newest row with a value, by frame subject id.
    """
    latest: dict[str, QualityMeasurement] = {}
    for row in rows:
        if (
            row.metric != metric
            or row.subject.level != SubjectLevel.FRAME
            or row.status != MeasurementStatus.MEASURED
            or row.value is None
        ):
            continue
        current = latest.get(row.subject.subject_id)
        if current is None or (row.measured_at, row.row_id or 0) >= (
            current.measured_at,
            current.row_id or 0,
        ):
            latest[row.subject.subject_id] = row
    return latest


def focus_drift_for_night(
    night_rows: Sequence[QualityMeasurement],
    settings: Mapping[int, CaptureSetting],
    epochs: Mapping[str, float],
    directions: Mapping[str, tuple[float, float]],
    contexts: Sequence[EkosSessionContext],
    inputs: LibraryInputs,
) -> tuple[Any, list[TargetStatement]]:
    """Fit the focus drift of the night's luminance frames.

    The frames are those with a star width in pixels, a focuser temperature
    and a time. When the night's frames were measured in two ways, only the
    more numerous kind is used. The autofocus runs are the successful runs of
    the stored Ekos records of the night (those through the luminance filter,
    else those that name no filter).

    Parameters
    ----------
    night_rows : `Sequence` [`QualityMeasurement`]
        The night's rows.
    settings : `Mapping` [`int`, `CaptureSetting`]
        Every capture setting by id.
    epochs, directions : `Mapping`
        The middle of each frame's exposure and where it points, by frame id.
    contexts : `Sequence` [`EkosSessionContext`]
        The night's stored Ekos records.
    inputs : `LibraryInputs`
        Gives the observing site (for the airmass).

    Returns
    -------
    result, statements : `tuple`
        The fit result and the statement it makes (empty when the data show
        no drift).
    """
    widths = _latest_values(night_rows, STAR_WIDTH_PIXELS_METRIC)
    # A slope through widths measured in two ways would mean nothing.
    version = most_used_definition(row.definition_version for row in widths.values())
    widths = {frame_id: row for frame_id, row in widths.items() if row.definition_version == version}
    temperatures = _latest_values(night_rows, FOCUSER_TEMPERATURE_METRIC)
    frame_ids = [
        frame_id
        for frame_id, row in widths.items()
        if frame_id in temperatures
        and frame_id in epochs
        and row.subject.capture_setting_id in settings
        and settings[row.subject.capture_setting_id].filter_name
        and filter_names_match(settings[row.subject.capture_setting_id].filter_name, FOCUS_FILTER)
    ]
    airmass_by_frame: dict[str, float] = {}
    if frame_ids and all(frame_id in directions for frame_id in frame_ids):
        site = inputs.site
        values = observing_values(
            [
                FrameObservingInputs(
                    frame_id=frame_id,
                    start_epoch_seconds=epochs[frame_id],
                    requested_ra_deg=directions[frame_id][0],
                    requested_dec_deg=directions[frame_id][1],
                )
                for frame_id in frame_ids
            ],
            site.latitude_deg,
            site.longitude_deg,
            site.elevation_m,
        )
        airmass_by_frame = {
            value.frame_id: value.geometry.airmass
            for value in values
            if value.geometry is not None and value.geometry.airmass is not None
        }
    samples = [
        FocusFrameSample(
            captured_at=datetime.fromtimestamp(epochs[frame_id], tz=UTC),
            focuser_temperature_degc=temperatures[frame_id].value,
            star_width_px=widths[frame_id].value,
            airmass=airmass_by_frame.get(frame_id),
            evidence=MeasurementReference(row_id=widths[frame_id].row_id)
            if widths[frame_id].row_id is not None
            else None,
        )
        for frame_id in frame_ids
        if widths[frame_id].value and widths[frame_id].value > 0.0
    ]
    runs = [run for record in contexts for run in record.autofocus_runs if run.succeeded]
    through_filter = [
        run for run in runs if run.filter_name and filter_names_match(run.filter_name, FOCUS_FILTER)
    ]
    chosen = through_filter or [run for run in runs if not run.filter_name]
    times = [datetime.fromtimestamp(run.timestamp, tz=UTC) for run in chosen]
    result = fit_focus_drift(samples, times)
    statement = focus_drift_statement(result)
    return result, [statement] if statement is not None else []


__all__ = ["focus_drift_for_night"]
