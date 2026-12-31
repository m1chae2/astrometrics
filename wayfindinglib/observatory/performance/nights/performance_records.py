"""Purpose: Work out how the equipment did, for a night and for an observation.

Description: The owners behind ``observatory.performance``. `get_performance`
and `query_performance` put one night together from what other modules work
out: the guiding analysis, the plate solves, the pointing model, the focus
drift and the capture analysis, and the stored health record of the telescope
computer. `get_limits` puts the equipment's limits into
one short record. `measure_observation` gives the same values for the
exposures of one observation; the planner is handed this function, so it needs
no hardware code.

Only what the equipment did is reported here. How good the pictures are is in
the ``quality`` of each frame and stack.

The parts of each night are kept in the context's ``performance_cache``, and
those of a finished night also in ``wayfinding.db`` (`stored_results`), so the
next program reads them back. A finished night is worked out again only when
the data of the finished nights, the equipment or the method changed. The
night in progress is not stored. It follows each new guide sample, plate solve
and frame.
"""

from __future__ import annotations

import bisect
import itertools
import logging
import math
import sqlite3
import time
from collections import defaultdict
from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any

import numpy as np

from astrometricslib import FilterType, FrameRecord, Target
from astrometricslib.arguments import Page, TimeInput, check_limit, observing_night_id, to_epoch_seconds
from astrometricslib.exceptions import (
    AstrometricsError,
    ConfigurationError,
    InvalidArgumentError,
    StorageError,
)
from astrometricslib.parameters import (
    EquipmentKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
    resolve_parameter,
)
from wayfindinglib.data_access.site_profile_reader import note_missing_site
from wayfindinglib.data_access.telescope_options import available_filters
from wayfindinglib.drivers.control_record_store import RECORD_VERSION_TABLES
from wayfindinglib.models.equipment_and_site.equipment_limits import EquipmentLimits
from wayfindinglib.models.quality.statements import StatementKind, TargetStatement
from wayfindinglib.models.session.equipment_performance import (
    GuidingRun,
    NightHealth,
    NightPerformance,
    ObservationPerformance,
)
from wayfindinglib.models.session.session_quality import GuidingSessionAnalysis
from wayfindinglib.models.session.telemetry import Alignment, AlignmentAttempt, PointingModel
from wayfindinglib.observatory.performance.focus.focus_drift import FocusDriftResult
from wayfindinglib.observatory.performance.focus.focus_drift_task import FOCUS_FILTER, focus_drift_for_night
from wayfindinglib.observatory.performance.line_fit import MINIMUM_POINTS_FOR_SLOPE_ERROR
from wayfindinglib.observatory.performance.nights import night_analysis, stored_results
from wayfindinglib.observatory.performance.nights.performance_envelope_tasks import get_performance_envelope
from wayfindinglib.observatory.performance.nights.session_analysis_tasks import measured_night_samples
from wayfindinglib.observatory.performance.pointing.alignment_history import attempt_models
from wayfindinglib.observatory.performance.pointing.alignment_sessions import (
    drift_rates,
    group_alignment_attempts,
)
from wayfindinglib.observatory.performance.pointing.pointing_model import fit_pointing_model
from wayfindinglib.shared.capture_history import read_star_widths
from wayfindinglib.shared.data_versions import (
    library_counter,
    night_performance_versions,
    nights_context_signs,
    read_once,
)
from wayfindinglib.shared.frame_observations import target_direction
from wayfindinglib.shared.library_inputs import LibraryInputs
from wayfindinglib.shared.night_index import NightIndex, build_night_index
from wayfindinglib.shared.observation_reading import fold_target_id
from wayfindinglib.shared.performance_envelope import guiding_limit_total_arcsec
from wayfindinglib.shared.star_definitions import STAR_WIDTH_PIXELS_METRIC

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from wayfindinglib.models.session.ekos_session import EkosSessionContext
    from wayfindinglib.models.session.guiding_run import GuidingRunSummary
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = [
    "get_limits",
    "get_performance",
    "measure_observation",
    "performance_version",
    "query_performance",
    "store_finished_nights",
]

NIGHT_SOURCE_TABLES = (*RECORD_VERSION_TABLES, "alignment_attempts", "polar_alignments", "night_health")
"""The ``wayfinding.db`` tables that the nights are read from."""


@dataclass
class _Nights:
    """What every night of one call is worked out from, read once.

    Attributes
    ----------
    index : `NightIndex`
        The default equipment's frames, and the recorded sessions, by night.
    contexts, runs : `list`
        Every Ekos session record and guiding run.
    targets : `dict` [`str`, `Target`]
        The library's targets, by id.
    frame_times : `dict`
        For each night, the start times of each target's frames, of every
        camera.
    solves : `dict` [`str`, `list` [`dict`]]
        The plate solves of each night, oldest first.
    polar_runs : `dict` [`str`, `dict`]
        The last polar alignment run of each night.
    sample_nights : `frozenset` [`str`]
        The nights that have guide samples.
    versions : `tuple` or `None`
        The data versions of the finished nights and of the night in
        progress. `None` when they are not known; nothing is kept then.
    health : `dict` [`str`, `str`]
        The stored health record of each night that has one, as JSON.
    library_cache : `dict`
        Frame reads shared by the nights.
    """

    index: NightIndex
    contexts: list[EkosSessionContext]
    runs: list[GuidingRunSummary]
    targets: dict[str, Target]
    frame_times: Mapping[str, Mapping[str, tuple[float, ...]]]
    solves: dict[str, list[dict[str, Any]]]
    polar_runs: dict[str, dict[str, Any]]
    sample_nights: frozenset[str]
    versions: tuple[Hashable, Hashable] | None
    health: Mapping[str, str] = field(default_factory=dict)
    library_cache: dict[tuple[str, str, str], Any] = field(default_factory=dict)

    def names(self) -> list[str]:
        """List every night that has something recorded, newest first.

        Returns
        -------
        nights : `list` [`str`]
            The nights. A name that is not a date is left out.
        """
        found = {
            *(frame.night for frame in self.index.frames),
            *self.index.ekos_nights,
            *self.index.guiding_nights,
            *self.solves,
            *self.sample_nights,
        }
        return sorted((night for night in found if _is_night(night)), reverse=True)

    def recorded_names(self) -> list[str]:
        """List every night that can be asked about, newest first.

        A night with only a health record is one of them, though nothing was
        measured in it.

        Returns
        -------
        nights : `list` [`str`]
            The nights.
        """
        return sorted({*self.names(), *filter(_is_night, self.health)}, reverse=True)

    def version_of(self, night: str) -> Hashable | None:
        """Give the data version of one night's guiding and focus.

        Returns
        -------
        version : `~collections.abc.Hashable` or `None`
            The version, or `None` when it is not known.
        """
        if self.versions is None:
            return None
        return self.versions[0] if night < self.index.tonight else self.versions[1]


def _is_night(name: str) -> bool:
    """Say whether a stored session name is an observing night.

    Returns
    -------
    is_night : `bool`
        True for a ``YYYY-MM-DD`` date.
    """
    try:
        return date.fromisoformat(name).isoformat() == name
    except ValueError:
        return False


def _rows_by_night(rows: Iterable[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Sort stored rows into nights, by their session name or their time.

    Returns
    -------
    nights : `dict` [`str`, `list` [`dict`]]
        The rows of each night, in the order given.
    """
    nights: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        for night in {row.get("session_id"), observing_night_id(row.get("timestamp") or 0.0)} - {None}:
            nights[night].append(row)
    return dict(nights)


def _frame_times(targets: Iterable[Target]) -> dict[str, dict[str, tuple[float, ...]]]:
    """Find when each target was photographed, night by night.

    Returns
    -------
    times : `dict` [`str`, `dict` [`str`, `tuple` [`float`, ...]]]
        The start times for each night and target, in seconds since 1970.
    """
    times: dict[str, dict[str, tuple[float, ...]]] = defaultdict(dict)
    for target in targets:
        by_night: dict[str, list[float]] = defaultdict(list)
        for frame in target.frames:
            if frame.capture.started_at is not None:
                started = frame.capture.started_at.timestamp()
                by_night[observing_night_id(started)].append(started)
        for night, starts in by_night.items():
            times[night][target.id] = tuple(sorted(starts))
    return dict(times)


def _read_nights(context: ControlContext, now: float | None = None) -> _Nights:
    """Read what the nights are worked out from, again only after a change.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the records, the science library and the caches.
    now : `float`, optional
        The moment that decides which night is in progress. The present when
        omitted.

    Returns
    -------
    nights : `_Nights`
        The recorded data. It is shared: treat it as read-only.
    """
    if now is None:
        return read_once(f"nights {id(context)}", lambda: _read_nights(context, time.time()))
    tonight = observing_night_id(now)
    signs = nights_context_signs(context.config)

    def version() -> Hashable | None:
        """Read the counters of everything that the nights are read from.

        Returns
        -------
        version : `~collections.abc.Hashable` or `None`
            The counters, or `None` when one cannot be read.
        """
        counters = context.records.data_versions(NIGHT_SOURCE_TABLES)
        library = library_counter(context.astrometrics, "targets")
        if counters is None or library is None:
            return None
        return (tuple(sorted(counters.items())), library, tonight, signs)

    return context.performance_cache.get_or_build(
        ("nights",), version, lambda: _read_night_sources(context, tonight, signs), copy_result=False
    )


def _read_night_sources(context: ControlContext, tonight: str, signs: Hashable) -> _Nights:
    """Read what the nights are worked out from.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the records, the science library and the caches.
    tonight : `str`
        The night in progress.
    signs : `~collections.abc.Hashable`
        The equipment and configuration signs.

    Returns
    -------
    nights : `_Nights`
        The recorded data.

    Raises
    ------
    StorageError
        If the recorded sessions cannot be read.
    """
    cache, records = context.performance_cache, context.records
    index = build_night_index(context, tonight)
    if index is None:
        raise StorageError("Could not read the recorded Ekos sessions and guiding runs.")
    contexts, runs = night_analysis.recorded_sessions(context)
    targets = context.astrometrics.targets.query().items
    return _Nights(
        index=index,
        contexts=contexts,
        runs=runs,
        targets={target.id: target for target in targets},
        frame_times=cache.get_or_build(
            ("frame_times",),
            library_counter(context.astrometrics, "targets"),
            lambda: _frame_times(targets),
            copy_result=False,
        ),
        solves=_rows_by_night(records.get_session_alignment_attempts(None, limit=None)),
        # The rows come newest first, so the first of a night is its last run.
        polar_runs={
            night: rows[0] for night, rows in _rows_by_night(records.get_polar_alignments(limit=-1)).items()
        },
        sample_nights=cache.get_or_build(
            ("sample_nights",),
            records.newest_guiding_sample_id(),
            lambda: records.guiding_sample_nights_after(0) or frozenset(),
            copy_result=False,
        ),
        versions=night_performance_versions(context, index, signs),
        health=records.get_night_health_records(),
    )


def _kept[Result](
    context: ControlContext,
    nights: _Nights,
    part: str,
    night: str,
    version: Hashable | None,
    kind: Any,
    build: Callable[[], Result],
) -> Result:
    """Give one part of a night, worked out again only after a change.

    It is kept in memory. A finished night's is also kept in the database.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the records and the cache.
    nights : `_Nights`
        What the nights are worked out from.
    part : `str`
        What is worked out, such as ``"guiding"``.
    night : `str`
        The night.
    version : `~collections.abc.Hashable` or `None`
        The data version of everything the part is worked out from.
    kind : `object`
        The type of the result.
    build : `~collections.abc.Callable`
        Works the part out.

    Returns
    -------
    result : `object`
        The part. It is shared: treat it as read-only.
    """

    def may_keep() -> bool:
        """Say whether the result rests on all finished nights and no other.

        Returns
        -------
        may_keep : `bool`
            `False` when something of tonight is recorded, or when the frames
            could not be read for the limits.
        """
        frames_missing = nights.index.frames and any(
            key[0] == "library" and not frames for key, frames in nights.library_cache.items()
        )
        return not frames_missing and all(name < nights.index.tonight for name in nights.names())

    def read_or_build() -> Result:
        """Read the stored part, or work it out.

        Returns
        -------
        result : `object`
            The part.
        """
        if version is None or night >= nights.index.tonight:
            return build()
        inputs = stored_results.fingerprint(version)
        return stored_results.read_or_build(context.records, part, night, inputs, kind, build, may_keep)

    return context.performance_cache.get_or_build((part, night), version, read_or_build, copy_result=False)


def _guiding(context: ControlContext, nights: _Nights, night: str) -> GuidingSessionAnalysis | None:
    """Give a night's guiding analysis, kept until its data change.

    Returns
    -------
    analysis : `GuidingSessionAnalysis` or `None`
        The analysis, or `None` with no guiding and no Ekos record.
    """
    return _kept(
        context,
        nights,
        "guiding",
        night,
        nights.version_of(night),
        GuidingSessionAnalysis | None,
        lambda: night_analysis.guiding_night_analysis(
            context,
            night,
            contexts=nights.contexts,
            runs=nights.runs,
            library_cache=nights.library_cache,
            targets=list(nights.targets.values()),
        ),
    )


def _alignments(context: ControlContext, nights: _Nights, night: str) -> list[Alignment]:
    """Put together how each target of a night was pointed at and tracked.

    Each target has the plate solves made on it. While it was photographed it
    also has the guide star's offsets, which show how well it was tracked, or
    one point without an offset for each picture when there was no guiding.
    Those points are in ``time_series``; ``attempts`` holds only the solves.

    Returns
    -------
    alignments : `list` [`Alignment`]
        One for each target, in the order they were pointed at.
    """

    def build() -> list[Alignment]:
        """Group the solves and the tracking of the night.

        Returns
        -------
        alignments : `list` [`Alignment`]
            One for each target.
        """
        solves = attempt_models(nights.solves.get(night, []))
        imaged = [
            nights.targets[target_id]
            for target_id in nights.targets
            if target_id in nights.frame_times.get(night, {})
        ]
        tracking = [
            AlignmentAttempt.model_validate(row)
            for row in context.records.get_session_target_telemetry(night, imaged)
        ]
        solve_ids = {id(solve) for solve in solves}
        grouped = [
            alignment.model_copy(
                update={"attempts": [item for item in alignment.attempts if id(item) in solve_ids]}
            )
            for alignment in group_alignment_attempts([*solves, *tracking])
        ]
        return _add_failed_solves(grouped, [item for item in solves if item.ra is None or item.dec is None])

    base = nights.version_of(night)
    version = base and (
        base,
        _solve_values(nights, night),
        # A target that is given a new position moves on the sky map too.
        tuple(
            (target_id, repr(target_direction(nights.targets[target_id])), starts)
            for target_id, starts in nights.frame_times.get(night, {}).items()
            if target_id in nights.targets
        ),
    )
    return _kept(context, nights, "alignments", night, version, list[Alignment], build)


def _add_failed_solves(alignments: list[Alignment], failed: list[AlignmentAttempt]) -> list[Alignment]:
    """Put the plate solves that gave no position with their target.

    Such a solve goes to the alignment of the target it names, else to the
    alignment nearest in time. With neither it starts an alignment that has no
    position, so a night on which every solve failed still shows them.

    Parameters
    ----------
    alignments : `list` [`Alignment`]
        The night's alignments.
    failed : `list` [`AlignmentAttempt`]
        The solves with no position, oldest first.

    Returns
    -------
    alignments : `list` [`Alignment`]
        The alignments with those solves added.
    """
    joined = list(alignments)
    for solve in failed:
        moment = solve.timestamp or 0.0
        named = [
            index
            for index, item in enumerate(joined)
            if solve.target_name and fold_target_id(item.target_name) == fold_target_id(solve.target_name)
        ]
        near = named or ([] if solve.target_name else list(range(len(joined))))
        if near:
            index = min(near, key=lambda choice: abs((joined[choice].start_time or 0.0) - moment))
            attempts = sorted([*joined[index].attempts, solve], key=lambda item: item.timestamp or 0.0)
            joined[index] = joined[index].model_copy(update={"attempts": attempts})
            continue
        joined.append(
            Alignment(
                id=f"session_cluster_{len(joined)}",
                target_name=solve.target_name or "Unknown target",
                frame_count=0,
                rms_ra_arcsec=0.0,
                rms_dec_arcsec=0.0,
                rms_total_arcsec=0.0,
                drift_ra_arcsec_per_min=0.0,
                drift_dec_arcsec_per_min=0.0,
                start_time=solve.timestamp,
                end_time=solve.timestamp,
                elapsed_s=0.0,
                attempts=[solve],
            )
        )
    return joined


def _focus_drift(
    context: ControlContext, nights: _Nights, night: str, filter_type: FilterType = FOCUS_FILTER
) -> tuple[FocusDriftResult | None, list[TargetStatement]]:
    """Fit how the focus of a night drifted, kept until its data change.

    Returns
    -------
    drift, statements : `tuple`
        The fit and what it says. `None` and nothing for a night with no
        successful autofocus run, because the best focus is not known then.
    """
    contexts = [record for record in nights.contexts if record.session_id == night]
    if not any(run.succeeded for record in contexts for run in record.autofocus_runs):
        return None, []

    filters = tuple(
        dict.fromkeys([
            FOCUS_FILTER,
            filter_type,
            *available_filters(context.butler.library_path, context.config),
        ])
    )

    def build() -> dict[FilterType, tuple[FocusDriftResult, list[TargetStatement]]]:
        """Fit the drift of every filter from one reading of the night.

        Returns
        -------
        found : `dict`
            The fit and its statements by filter.
        """
        inputs = LibraryInputs(context.astrometrics, context.butler, context.config)
        frames = [observation for observation in inputs.observations if observation.night_id == night]
        widths = read_star_widths(context.astrometrics, STAR_WIDTH_PIXELS_METRIC)
        return {one: focus_drift_for_night(frames, widths, contexts, inputs.site, one) for one in filters}

    try:
        found = _kept(
            context,
            nights,
            " ".join(("focus", *filters)),
            night,
            nights.version_of(night),
            dict[FilterType, tuple[FocusDriftResult, list[TargetStatement]]],
            build,
        )
        return found[filter_type]
    except ConfigurationError:
        note_missing_site()
        return None, []


def _capture(context: ControlContext, nights: _Nights, night: str) -> tuple[float | None, list[str]]:
    """Read the lost time and the camera's findings of a night.

    Returns
    -------
    time_lost_s, notes : `tuple`
        The time between the first and last exposure not spent exposing
        (`None` with fewer than two frames), and the findings.
    """

    def build() -> tuple[float | None, list[str]]:
        """Analyze the captures of the night.

        Returns
        -------
        time_lost_s, notes : `tuple`
            The lost time and the findings.
        """
        analysis = night_analysis.capture_night_analysis(
            context,
            night,
            contexts=nights.contexts,
            runs=nights.runs,
            library_cache=nights.library_cache,
        )
        if analysis is None:
            return None, []
        spent = analysis.performance
        return (
            None if spent.duty_cycle is None else max(spent.span_s - spent.light_exposure_s, 0.0),
            _sentences(analysis.recommendations),
        )

    return _kept(
        context,
        nights,
        "capture",
        night,
        nights.version_of(night),
        tuple[float | None, list[str]],
        build,
    )


def _sentences(statements: Iterable[TargetStatement]) -> list[str]:
    """Write statements in plain words.

    Returns
    -------
    sentences : `list` [`str`]
        One text for each.
    """
    return [statement.plain_message or statement.message for statement in statements]


def _guiding_runs(analysis: GuidingSessionAnalysis | None, runs: list[GuidingRunSummary]) -> list[GuidingRun]:
    """Join each guiding run's settings with its measured error.

    Parameters
    ----------
    analysis : `GuidingSessionAnalysis` or `None`
        The night's analysis, with the error of each run.
    runs : `list` [`GuidingRunSummary`]
        The night's runs.

    Returns
    -------
    joined : `list` [`GuidingRun`]
        The runs, oldest first.
    """
    measured = {} if analysis is None else {run.run_id: run for run in analysis.performance.runs}
    joined = []
    for run in sorted(runs, key=lambda item: item.started_at):
        result = measured.get(run.id)
        joined.append(
            GuidingRun(
                started_at=datetime.fromtimestamp(run.started_at, UTC),
                ended_at=None if run.ended_at is None else datetime.fromtimestamp(run.ended_at, UTC),
                guiding_rms_arcsec=None if result is None else result.rms_per_axis_arcsec,
                guiding_lost_fraction=run.lost_fraction,
                net_dec_correction_arcsec_per_min=(
                    None if result is None else result.net_dec_correction_arcsec_per_min
                ),
                **run.model_dump(include=set(GuidingRun.model_fields) - {"started_at", "ended_at"}),
            )
        )
    return joined


def _solve_values(nights: _Nights, night: str) -> Hashable:
    """List everything stored of a night's plate solves.

    A frame that is solved again keeps its row, with new values, so the row
    numbers alone would not show it.

    Returns
    -------
    values : `~collections.abc.Hashable`
        The columns of each solve, oldest first.
    """
    return tuple(tuple(row.items()) for row in nights.solves.get(night, []))


def _pointing_model(context: ControlContext, nights: _Nights, night: str) -> PointingModel | None:
    """Fit the mount's pointing model to a night's plate solves.

    Returns
    -------
    model : `PointingModel` or `None`
        The model, or `None` with too few solves or no known site.
    """
    solves = nights.solves.get(night, [])
    location = context.observer_location() if solves else None
    if location is None:
        return None
    latitude_deg, longitude_deg = location["latitude"], location["longitude"]

    def build() -> PointingModel | None:
        """Fit the model.

        Returns
        -------
        model : `PointingModel` or `None`
            The model, or `None` with too few solves.
        """
        model = fit_pointing_model(solves, latitude_deg=latitude_deg, longitude_deg=longitude_deg)
        return None if model.confidence == "insufficient_data" else model

    # The mount may give the place, so the settings alone do not tell it.
    base = nights.version_of(night)
    version = base and (base, _solve_values(nights, night), latitude_deg, longitude_deg)
    return _kept(context, nights, "pointing", night, version, PointingModel | None, build)


def _night_drift(alignments: Sequence[Alignment]) -> float | None:
    """Combine the tracking drift of a night's targets.

    Returns
    -------
    drift : `float` or `None`
        The average drift, where a target counts by its number of points.
        `None` when no target was guided or solved often enough to show one.
    """
    shown = [
        (len(item.time_series), math.hypot(item.drift_ra_arcsec_per_min, item.drift_dec_arcsec_per_min))
        for item in alignments
        if len(item.time_series) >= MINIMUM_POINTS_FOR_SLOPE_ERROR
        and any(point.total_error_arcsec for point in item.time_series)
    ]
    points = sum(count for count, _ in shown)
    return sum(count * drift for count, drift in shown) / points if points else None


def _night_performance(context: ControlContext, nights: _Nights, night: str) -> NightPerformance:
    """Put one night together.

    Returns
    -------
    performance : `NightPerformance`
        The night. A value that was not measured is `None`.
    """
    analysis = _guiding(context, nights, night)
    alignments = _alignments(context, nights, night)
    drift, focus_statements = _focus_drift(context, nights, night)
    time_lost_s, capture_notes = _capture(context, nights, night)
    solves = nights.solves.get(night, [])
    errors = [row["pointing_error_arcsec"] for row in solves if row.get("pointing_error_arcsec") is not None]
    polar_arcsec = nights.polar_runs.get(night, {}).get("total_error_arcsec")
    imaged = sorted({frame.target_id for frame in nights.index.frames if frame.night == night})
    configuration = context.astrometrics.equipment.get_default() if imaged else None
    notes = [] if analysis is None else _sentences(analysis.recommendations)
    widening = None if analysis is None else analysis.performance.expected_star_widening_fraction
    if widening is not None:
        notes.append(f"The guiding error makes stars about {widening:.1%} wider.")
    notes += _sentences(item for item in focus_statements if item.kind != StatementKind.INSUFFICIENT_DATA)
    return NightPerformance(
        night=night,
        configuration_id=None if configuration is None else configuration.id,
        target_ids=imaged,
        guiding_rms_arcsec=None if analysis is None else analysis.performance.rms_per_axis_arcsec,
        guiding_lost_fraction=None if analysis is None else analysis.input_quality.lost_fraction,
        guiding_excursions=None if analysis is None else analysis.input_quality.excursion_count,
        pointing_error_arcsec=round(sum(errors) / len(errors), 2) if errors else None,
        tracking_drift_arcsec_per_min=_night_drift(alignments),
        focus_change_c=None if drift is None else drift.temperature_change_degc,
        time_lost_s=time_lost_s,
        polar_alignment_error_arcmin=None if polar_arcsec is None else polar_arcsec / 60.0,
        guiding_runs=_guiding_runs(analysis, [run for run in nights.runs if run.session_id == night]),
        # The kept list is shared, so each caller gets a list of its own.
        alignments=list(alignments),
        pointing_model=_pointing_model(context, nights, night),
        notes=[*notes, *capture_notes],
        health=NightHealth.model_validate_json(nights.health[night]) if night in nights.health else None,
    )


def get_performance(context: ControlContext, night: str | date) -> NightPerformance | None:
    """Say how the equipment did on one night.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the recorded data.
    night : `str` or `datetime.date`
        The local date on which the night began.

    Returns
    -------
    performance : `NightPerformance` or `None`
        The night, or `None` when nothing is recorded for it.

    Raises
    ------
    InvalidArgumentError
        If `night` is not a date.
    """
    name = night.strftime("%Y-%m-%d") if isinstance(night, date) else str(night)
    if not _is_night(name):
        raise InvalidArgumentError(
            f"night must be a date such as 2026-09-24, not {night!r}.", details={"night": name}
        )
    nights = _read_nights(context)
    return _night_performance(context, nights, name) if name in nights.recorded_names() else None


def query_performance(
    context: ControlContext,
    since: TimeInput | None = None,
    until: TimeInput | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> Page[NightPerformance]:
    """Say how the equipment did on each night, newest first.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the recorded data.
    since, until : `TimeInput`, optional
        Only the nights from the observing night of one moment to that of the
        other. Text without a time zone is UTC.
    limit : `int`, optional
        The most nights to return. `None` returns every one.
    offset : `int`, optional
        How many nights to skip.

    Returns
    -------
    nights : `Page` [`NightPerformance`]
        The nights. Only those on the page are worked out.
    """
    check_limit(limit, 0, None)
    check_limit(offset, 0, None, name="offset", allow_none=False)
    first, last = (
        None if seconds is None else observing_night_id(seconds)
        for seconds in (to_epoch_seconds(since, "since"), to_epoch_seconds(until, "until"))
    )
    nights = _read_nights(context)
    names = [
        name
        for name in nights.recorded_names()
        if (first is None or name >= first) and (last is None or name <= last)
    ]
    page = Page.of(names, offset=offset, limit=limit)
    return Page(
        items=[_night_performance(context, nights, name) for name in page.items],
        total=page.total,
        next_offset=page.next_offset,
    )


def store_finished_nights(context: ControlContext) -> None:
    """Work out every finished night that is not stored yet, and store it.

    The log sync calls this. While the night in progress has something
    recorded, more of it will come, so nothing is done: the first read after
    that night stores it.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the recorded data.
    """
    nights = _read_nights(context)
    if any(name >= nights.index.tonight for name in nights.names()):
        return
    for night in nights.names():
        _night_performance(context, nights, night)
        _guiding_record(context, nights, night)


SPECTRUM_REFOCUS_DEGC = TunedParameter(
    name="wayfinding.spectrum_refocus_degc",
    default=2.8,
    unit="degrees C",
    description="The change of focuser temperature after which the telescope focuses again for spectra.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.EQUIPMENT_PROFILE,
    equipment=frozenset({EquipmentKind.TELESCOPE}),
    pending_conversion=True,
)

REFOCUS_MINIMUM_NIGHTS = TunedParameter(
    name="wayfinding.refocus_minimum_nights",
    default=3,
    unit="nights",
    description=(
        "How many nights of a filter must show star width following the focuser temperature before the "
        "measured refocus amount counts. One night out of eleven gave half the amount that the optics give, "
        "which is too little to act on. With three, the middle value outvotes one odd night."
    ),
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.EQUIPMENT_PROFILE,
    equipment=frozenset({EquipmentKind.TELESCOPE}),
    pending_conversion=True,
)

FOCUSER_STEP_UM = TunedParameter(
    name="wayfinding.focuser_step_um",
    default=2.07,
    unit="micrometres",
    description=(
        "How far the focuser moves in one step, from the growth of star size on recorded autofocus curves."
    ),
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.EQUIPMENT_PROFILE,
    equipment=frozenset({EquipmentKind.TELESCOPE}),
    pending_conversion=True,
)

FOCUS_STEPS_PER_DEGC = TunedParameter(
    name="wayfinding.focus_steps_per_degc",
    default=6.1,
    unit="steps per degree C",
    description="How far best focus moves per degree, used until the recorded nights give a value.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.EQUIPMENT_PROFILE,
    equipment=frozenset({EquipmentKind.TELESCOPE}),
    pending_conversion=True,
)


def _equipment_refocus_degc(context: ControlContext) -> float | None:
    """Work out the temperature change that blurs a star by one camera pixel.

    A focus error of ``d`` micrometres spreads a star into a disk ``d / N``
    across, where ``N`` is the focal ratio. It reaches one pixel ``p`` at
    ``d = N * p``. In focuser steps that is ``d`` over the travel of one step,
    and the temperature change is those steps over the steps that best focus
    moves per degree. For f/5.4, 3.76 micrometre pixels, 2.07 micrometres a
    step and 6.1 steps per degree it is 1.6 degrees C.

    Returns
    -------
    change_c : `float` or `None`
        `None` without a telescope, its focal ratio and a camera.
    """
    from wayfindinglib.observatory.performance.focus.focus_model_tasks import (
        measure_focus_temperature_coefficient,
    )

    telescope, camera = context.active_telescope(), context.active_camera()
    if telescope is None or camera is None or telescope.focal_ratio <= 0:
        return None
    try:
        slope = measure_focus_temperature_coefficient(context, None, "both").coefficient_steps_per_c
    except (AstrometricsError, OSError, ValueError, sqlite3.Error) as error:
        logger.info("The focus drift could not be measured: %s", error)
        slope = None
    slope = abs(slope or float(resolve_parameter(FOCUS_STEPS_PER_DEGC).value))
    step_um = float(resolve_parameter(FOCUSER_STEP_UM).value)
    return round(telescope.focal_ratio * camera.pixel_size_um / step_um / slope, 1)


def _refocus_limits(context: ControlContext) -> tuple[dict[str, float], list[str]]:
    """Give the temperature change after which to focus again, by filter.

    Returns
    -------
    limits : `dict` [`str`, `float`]
        By the filter's name as a frame has it, in degrees C. Empty when
        nothing can be worked out.
    notes : `list` [`str`]
        What each value rests on.
    """
    nights = _read_nights(context)
    optics = _equipment_refocus_degc(context)
    limits: dict[str, float] = {}
    notes: list[str] = []
    there = available_filters(context.butler.library_path, context.config)
    for filter_type in there or [FilterType.NONE]:
        name = filter_type.value
        if filter_type == FilterType.SPEC:
            limits[name] = float(resolve_parameter(SPECTRUM_REFOCUS_DEGC).value)
            notes.append(f"Refocus, {name}: the value set for spectra.")
            continue
        drifts = [_focus_drift(context, nights, night, filter_type)[0] for night in nights.names()]
        intervals = sorted(
            drift.refocus_interval_degc
            for drift in drifts
            if drift is not None and drift.refocus_interval_degc is not None
        )
        needed = int(resolve_parameter(REFOCUS_MINIMUM_NIGHTS).value)
        if len(intervals) >= needed and np.median(intervals) > 0:
            limits[name] = float(np.median(intervals))
            notes.append(
                f"Refocus, {name}: the middle value of {len(intervals)} night(s) on which stars got "
                "wider as the temperature changed."
            )
        elif optics:
            limits[name] = optics
            so_far = (
                f"{len(intervals)} night so far" if len(intervals) == 1 else f"{len(intervals)} nights so far"
            )
            shown = f" ({so_far}; {needed} are needed to measure it)" if intervals else ""
            notes.append(f"Refocus, {name}: worked out from the telescope and camera{shown}.")
    return limits, notes


LIMIT_NAMES = {
    "guiding_rms_arcsec": ("Guiding error", "guiding_rms_limit"),
    "trailing_arcsec": ("Trailing", "trailing_limit"),
    "guide_excursion_arcsec": ("Guiding jumps", "guide_excursion_limit"),
    "guiding_lost_fraction": ("Lost guide frames", "guide_lost_fraction_high_limit"),
}
"""For each limit of `EquipmentLimits`: its name in a note, and in the
envelope."""


def get_limits(context: ControlContext) -> EquipmentLimits | None:
    """Say what the default equipment normally manages.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the equipment and the recorded data.

    Returns
    -------
    limits : `EquipmentLimits` or `None`
        The limits, or `None` when no telescope and camera are chosen.
    """
    from wayfindinglib.observatory.performance.focus.focus_model_tasks import (
        measure_focus_temperature_coefficient,
    )

    envelope = get_performance_envelope(context)
    if envelope is None:
        return None
    notes = [
        f"{label}: {limit.derivation}"
        for field, (label, name) in LIMIT_NAMES.items()
        if field != "guiding_rms_arcsec" and (limit := envelope.limit(name)) is not None
    ]
    total_limit = guiding_limit_total_arcsec(envelope)
    if total_limit is not None:
        notes.insert(0, f"Guiding error: one camera pixel, {total_limit:.2f} arcsec for both axes together.")
    refocus, refocus_notes = _refocus_limits(context)
    notes += refocus_notes
    slope = measure_focus_temperature_coefficient(context, None, "both")
    if slope.coefficient_steps_per_c is not None:
        notes.append(
            f"The best focus moves {slope.coefficient_steps_per_c:.1f} focuser steps for each degree C "
            f"({len(slope.nights_used)} nights)."
        )
    return EquipmentLimits(
        **{name: envelope.value(limit_name) for name, (_, limit_name) in LIMIT_NAMES.items()}
        # The field is for one axis: the same limit, shared over two axes.
        | {"guiding_rms_arcsec": None if total_limit is None else total_limit / math.sqrt(2.0)},
        refocus_interval_c=refocus,
        notes=notes,
    )


@dataclass(frozen=True)
class _GuidingRecord:
    """A night's guiding, ready to be cut to the exposures of an observation.

    Attributes
    ----------
    times, ra_errors, dec_errors : `numpy.ndarray`
        The guide samples without the jumps: when, and the error on each axis
        in arcseconds.
    total_limit_arcsec : `float` or `None`
        The largest good guiding error for both axes together.
    """

    times: np.ndarray
    ra_errors: np.ndarray
    dec_errors: np.ndarray
    total_limit_arcsec: float | None


def _guiding_record(context: ControlContext, nights: _Nights, night: str) -> _GuidingRecord:
    """Read a night's guide samples, kept until its data change.

    Returns
    -------
    record : `_GuidingRecord`
        The samples and the limit. Empty for a night with no guiding.
    """

    def build() -> _GuidingRecord:
        """Read the samples and leave out the jumps.

        Returns
        -------
        record : `_GuidingRecord`
            The samples and the limit.
        """
        samples = measured_night_samples(context.records, night)

        def limits() -> tuple[float | None, float | None]:
            """Work out the limits that apply to the samples.

            Returns
            -------
            excursion_limit, total_limit : `tuple`
                The error above which a sample is a jump, and the largest good
                error for both axes together, in arcseconds.
            """
            envelope = night_analysis.night_guide_limits(
                context,
                night,
                samples,
                nights.contexts,
                nights.runs,
                nights.library_cache,
                list(nights.targets.values()),
            )
            return (
                None if envelope is None else envelope.value("guide_excursion_limit"),
                guiding_limit_total_arcsec(envelope),
            )

        excursion_limit, total_limit = _kept(
            context,
            nights,
            "guide_limits",
            night,
            nights.version_of(night),
            tuple[float | None, float | None],
            limits,
        )
        columns = np.array(
            [(item["timestamp"], item["dra"], item["ddec"]) for item in samples], dtype=float
        ).reshape(-1, 3)
        if excursion_limit is not None:
            columns = columns[np.hypot(columns[:, 1], columns[:, 2]) <= excursion_limit]
        return _GuidingRecord(
            times=columns[:, 0],
            ra_errors=columns[:, 1],
            dec_errors=columns[:, 2],
            total_limit_arcsec=total_limit,
        )

    return context.performance_cache.get_or_build(
        ("guide_samples", night), nights.version_of(night), build, copy_result=False
    )


def _exposure_windows(frames: Iterable[FrameRecord]) -> list[tuple[float, float]]:
    """List when each exposure began and ended, oldest first.

    Returns
    -------
    windows : `list` [`tuple` [`float`, `float`]]
        The start and end of each frame with a time, in seconds since 1970.
    """
    return sorted(
        (started, started + (frame.capture.exposure_s or 0.0))
        for frame in frames
        if frame.capture.started_at is not None
        for started in [frame.capture.started_at.timestamp()]
    )


def _time_lost(windows: Sequence[tuple[float, float]], other_starts: Sequence[float]) -> float | None:
    """Add up the pauses between an observation's exposures.

    Parameters
    ----------
    windows : `~collections.abc.Sequence`
        Its exposures, oldest first.
    other_starts : `~collections.abc.Sequence` [`float`]
        When the exposures of the night's other observations began, sorted. A
        pause in which one of them began was spent on that observation, so it
        does not count.

    Returns
    -------
    seconds : `float` or `None`
        The pauses together, or `None` with fewer than two exposures.
    """
    if len(windows) < 2:
        return None
    lost = 0.0
    for (_, ended), (started, _) in itertools.pairwise(windows):
        if bisect.bisect_left(other_starts, ended) == bisect.bisect_left(other_starts, started):
            lost += max(started - ended, 0.0)
    return lost


def _focus_change(
    frames: Iterable[FrameRecord], night_frames: Iterable[FrameRecord], focus_times: Sequence[float]
) -> float | None:
    """Find the largest temperature change since the last focus.

    The focuser temperature right after an autofocus run is that of the first
    frame taken after it, of any observation. The night's focus drift is
    measured from the same point.

    Parameters
    ----------
    frames : `~collections.abc.Iterable` [`FrameRecord`]
        The observation's frames.
    night_frames : `~collections.abc.Iterable` [`FrameRecord`]
        Every frame of the night, those of the observation too.
    focus_times : `~collections.abc.Sequence` [`float`]
        When the night's successful autofocus runs ended, sorted.

    Returns
    -------
    change_c : `float` or `None`
        The change in degrees Celsius, or `None` when no frame with a
        focuser temperature was taken after an autofocus run.
    """

    def readings(of: Iterable[FrameRecord]) -> list[tuple[int, float, float]]:
        """List the temperature of each frame taken after an autofocus run.

        Returns
        -------
        readings : `list` [`tuple`]
            The number of the autofocus run, the time and the temperature.
        """
        found = []
        for frame in of:
            started, temperature = frame.capture.started_at, frame.capture.focuser_temperature_c
            if started is None or temperature is None:
                continue
            run = bisect.bisect_right(focus_times, started.timestamp())
            if run:
                found.append((run, started.timestamp(), temperature))
        return sorted(found)

    at_focus: dict[int, float] = {}
    for run, _, temperature in readings(night_frames):
        at_focus.setdefault(run, temperature)
    changes = [abs(temperature - at_focus[run]) for run, _, temperature in readings(frames)]
    return max(changes, default=None)


def performance_version(context: ControlContext, night: str) -> Hashable | None:
    """Read the version of what `measure_observation` works one night out from.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the recorded sessions, the science library and the settings.
    night : `str`
        The observing night.

    Returns
    -------
    version : `~collections.abc.Hashable` or `None`
        A finished night's changes only with what finished nights hold, so a
        new frame tonight leaves it as it was. `None` when it cannot be told.
    """

    def read() -> tuple[str, tuple[Hashable, Hashable] | None]:
        """Work out both versions, once for a query.

        Returns
        -------
        found : `tuple`
            Tonight's night id, and the versions of the finished nights and
            of the night in progress.
        """
        tonight = observing_night_id(time.time())
        index = build_night_index(context, tonight)
        if index is None:
            return tonight, None
        return tonight, night_performance_versions(context, index, nights_context_signs(context.config))

    tonight, versions = read_once(f"performance versions {id(context)}", read)
    if versions is None:
        return None
    return versions[0] if night < tonight else versions[1]


def measure_observation(
    context: ControlContext,
    night: str,
    target_id: str,
    frames: Sequence[FrameRecord],
    other_frames: Sequence[FrameRecord],
) -> ObservationPerformance | None:
    """Say how the equipment did during one observation's own exposures.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the recorded data.
    night : `str`
        The observing night.
    target_id : `str`
        The target.
    frames : `~collections.abc.Sequence` [`FrameRecord`]
        The observation's frames, set aside or not.
    other_frames : `~collections.abc.Sequence` [`FrameRecord`]
        The frames of the night's other observations.

    Returns
    -------
    performance : `ObservationPerformance` or `None`
        The values, or `None` for an observation with no dated frame.
    """
    from wayfindinglib.observatory.performance.guiding.processing.measure_guiding_performance import (
        MINIMUM_SAMPLES_PER_RUN,
        per_axis_error,
    )

    windows = _exposure_windows(frames)
    if not windows:
        return None
    nights = _read_nights(context)
    guiding = _guiding_record(context, nights, night)
    inside = np.zeros(len(guiding.times), dtype=bool)
    for started, ended in windows:
        inside[np.searchsorted(guiding.times, started) : np.searchsorted(guiding.times, ended)] = True
    times, ra_errors, dec_errors = (
        values[inside].tolist() for values in (guiding.times, guiding.ra_errors, guiding.dec_errors)
    )
    enough = len(times) >= resolve_parameter(MINIMUM_SAMPLES_PER_RUN).value
    rms = per_axis_error(ra_errors, dec_errors)[2] if enough else None

    night_runs = sorted(
        (run for run in nights.runs if run.session_id == night), key=lambda run: run.started_at
    )
    # The log of some runs stops before it says when they ended. They ended at
    # the latest when the next one began.
    next_starts = [*(run.started_at for run in night_runs[1:]), math.inf]
    runs = [
        run
        for run, next_start in zip(night_runs, next_starts, strict=False)
        if rms is not None
        and any(
            run.started_at < ended and (run.ended_at or next_start) > started for started, ended in windows
        )
    ]
    guide_frames = sum(run.frames_total for run in runs)

    # The slew to this observation came after the last exposure of another one.
    other_starts = [started for started, _ in _exposure_windows(other_frames)]
    earlier = bisect.bisect_left(other_starts, windows[0][0])
    slew_after = other_starts[earlier - 1] if earlier else -math.inf
    solves = [
        solve
        for solve in attempt_models(nights.solves.get(night, []))
        if solve.timestamp is not None
        and slew_after < solve.timestamp <= windows[-1][1]
        and (not solve.target_name or fold_target_id(solve.target_name) == fold_target_id(target_id))
    ]
    drift: tuple[float, float] | None = None
    if enough:
        drift = drift_rates(times, ra_errors, dec_errors)
    elif (
        len(during := [solve for solve in solves if solve.timestamp >= windows[0][0]])
        >= MINIMUM_POINTS_FOR_SLOPE_ERROR
    ):
        drift = drift_rates(
            [solve.timestamp for solve in during],
            [solve.delta_ra_arcsec or 0.0 for solve in during],
            [solve.delta_dec_arcsec or 0.0 for solve in during],
        )

    focus_times = sorted(
        run.timestamp
        for record in nights.contexts
        if record.session_id == night
        for run in record.autofocus_runs
        if run.succeeded
    )
    notes = []
    if rms is None:
        notes.append("The guide logs hold too little for its exposures to measure the guiding.")
    elif guiding.total_limit_arcsec is not None and rms * math.sqrt(2.0) > guiding.total_limit_arcsec:
        notes.append(
            f"The guiding error was above the {guiding.total_limit_arcsec:.2f} arcsec of one camera pixel."
        )
    return ObservationPerformance(
        guiding_rms_arcsec=rms,
        guiding_lost_fraction=sum(run.frames_lost for run in runs) / guide_frames if guide_frames else None,
        pointing_error_arcsec=next(
            (solve.pointing_error for solve in solves if solve.pointing_error is not None), None
        ),
        tracking_drift_arcsec_per_min=None if drift is None else math.hypot(*drift),
        focus_change_c=_focus_change(frames, [*frames, *other_frames], focus_times) if focus_times else None,
        time_lost_s=_time_lost(windows, other_starts),
        notes=notes,
    )
