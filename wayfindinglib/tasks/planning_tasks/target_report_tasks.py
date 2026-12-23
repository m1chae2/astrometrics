"""Purpose: Build the target dataset report for one target.

Description: The report tells the user what is wrong with the data already
taken on one target, and what to take next.
It is recomputed on every read and never stored. It joins:

* a summary of each capture setting, with its loss account (``aggregates``);
* the statements of the rule table: the plain rules (``judge_results``) and
  the rules that need a join or a fit (``report_rules``);
* what as much exposure again would do (``noise_forecast``);
* a starting point when the target has no frames;
* the checklist items the user ticked, returned when the measurements taken
  since show the fix did not work.

What the whole library knows (site, references, sky models, frame
observations) is read by the shared builder, ``library_inputs``.

Missing data is said, never skipped: a rule that could not be checked gives an
``insufficient_data`` statement with its reason. All reading is done in
``target_report_inputs``; this module only decides and assembles.

The checklist return rule
-------------------------
A ticked item of a stored night plan comes back as a ``checklist_return`` on
a statement when the statement is about the item's rule (and its capture
setting, when the item names one) and still fires. For a statement that cites
stored measurements, at least one cited row must have been measured after the
tick, on a night that began on or after the tick's night; rows measured before
the tick describe the world before the fix. A statement that cites no rows
(such as a missing calibration frame) comes back when it still fires, because
it is computed from the library as it is now.
"""

from __future__ import annotations

import logging
import math
import statistics
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from astrometricslib import CaptureSetting, ObservatoryConfiguration, Target
from astrometricslib.arguments import observing_night_id
from astrometricslib.drivers import VersionedCache
from astrometricslib.exceptions import AstrometricsError
from astrometricslib.parameters import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
    resolve_parameter,
)
from astrometricslib.reports import MeasurementReference, QualityMeasurement
from wayfindinglib.analytics.camera_profiles import profile_for_name
from wayfindinglib.analytics.data_versions import report_data_version
from wayfindinglib.analytics.result_quality.aggregates import (
    capture_setting_summaries,
    loss_account,
)
from wayfindinglib.analytics.result_quality.capture_overheads import (
    estimate_capture_overheads,
)
from wayfindinglib.analytics.result_quality.efficiency import (
    SKY_RATE_METRIC,
    FrameObservation,
    assess_efficiency,
    baseline_key,
)
from wayfindinglib.analytics.result_quality.evidence_order import order_statements_evidence
from wayfindinglib.analytics.result_quality.guiding_exposure import (
    GuidingExposureOutcome,
    assess_guiding_exposure,
    imaging_spans,
    star_width_budget,
)
from wayfindinglib.analytics.result_quality.guiding_join import FrameWindow
from wayfindinglib.analytics.result_quality.judge_results import (
    judge_results,
    needs_attention,
    order_statements,
)
from wayfindinglib.analytics.result_quality.library_inputs import (
    LibraryInputs,
    build_target_observations,
    dominant_setting,
    target_direction,
)
from wayfindinglib.analytics.result_quality.noise_forecast import (
    NOISE_RATIO_METRIC,
    StackDepth,
    read_stack_depths,
)
from wayfindinglib.analytics.result_quality.report_rules import (
    AltitudeSample,
    LightFrameGroup,
    altitude_cost_statement,
    calibration_gap_statement,
    find_altitude_cost,
    find_calibration_gaps,
    find_sharpness_tradeoff,
    frames_lost_statements,
    guiding_limits_statements,
    insufficient,
    more_frames_statement,
    seeing_limit_statements,
    sharpness_statement,
    sky_cost_statements,
)
from wayfindinglib.analytics.result_quality.rules import (
    DEFERRED_RULES,
    MINIMUM_SKY_TO_READ_NOISE_RATIO,
    STAR_WIDTH_ARCSEC_METRIC,
)
from wayfindinglib.analytics.result_quality.science_goal import (
    PHOTOMETRY_RUN_METRIC,
    group_by_goal,
    science_goal_for_setting,
    science_goal_for_target,
)
from wayfindinglib.analytics.result_quality.starting_point import (
    StartingPointInputs,
    build_starting_point,
    sky_dominated_exposure_seconds,
)
from wayfindinglib.analytics.star_definitions import most_used_definition
from wayfindinglib.models.planning.target_report import (
    ContextReading,
    ScienceOutcomeSummary,
    StartingPoint,
    TargetDatasetReport,
)
from wayfindinglib.models.quality.efficiency import ScienceGoal
from wayfindinglib.models.quality.statements import (
    ChecklistReturn,
    Confidence,
    StatementKind,
    TargetStatement,
)
from wayfindinglib.tasks.planning_tasks.target_report_inputs import (
    SET_ASIDE_METRICS,
    assign_stacks_to_settings,
    frame_altitudes,
    frame_sensor_temperatures,
    is_star_target,
    median_or_none,
    read_calibration_rows,
    read_target_rows,
    sessions_of_target,
    setup_in_use,
)

logger = logging.getLogger(__name__)

EXPOSURE_ROUNDING_SECONDS = TunedParameter(
    name="wayfinding.exposure_rounding_seconds",
    default=10.0,
    unit="s",
    description=(
        "A proposed exposure that follows from the sky is rounded up to a multiple of this, because "
        "nobody sets 47 s."
    ),
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="WAY-D61",
)
"""A proposed exposure that follows from the sky is rounded up to a multiple of
this, because nobody sets 47 s. Design estimate."""

STARTING_POINT_SAMPLE_STEP_HOURS = 0.5
"""The sky for the starting point is sampled this often over the next day."""

STARTING_POINT_MINIMUM_ALTITUDE_DEG = TunedParameter(
    name="wayfinding.starting_point_minimum_altitude_deg",
    default=30.0,
    unit="deg",
    description=(
        "The starting point uses the moonless sky at times the target stands at least this high (about "
        "an airmass of 2), because that is when it would be imaged."
    ),
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="WAY-D67",
)
"""The starting point uses the moonless sky at times the target stands at least
this high (about an airmass of 2), because that is when it would be imaged.
Design estimate."""

SPECTRUM_RULE_NAME = "spectrum_snr"
PHOTOMETRY_RULE_NAME = "photometry_precision"
EFFICIENCY_RULE_NAME = "efficiency_reference_missing"
"""The rule that says a capture setting has no efficiency reference (design
estimate)."""
CALIBRATION_RULE_NAME = "calibration_gap"
FRAMES_LOST_RULE_NAME = "frames_lost"

GUIDE_SAMPLE_READ_LIMIT = 200_000
"""Most guide samples read for one night. A long night holds about 10,000, so
this never cuts one (the same limit the performance envelope uses)."""

VARIABLE_CANDIDATE_METRIC = PHOTOMETRY_RUN_METRIC
CATALOG_AMPLITUDE_METRIC = "photometry.target_catalog_amplitude_mag"
DETECTABLE_AMPLITUDE_METRIC = "photometry.gate_detectable_amplitude"
SENSOR_TEMPERATURE_METRIC = "frame.sensor_temperature_degc"
EFFECTIVE_TIME_METRIC = "stacking.effective_time_s"


# -----------------------------------------------------------------------------
# Small helpers
# -----------------------------------------------------------------------------


def _deferred_statement(name: str, reason: str) -> TargetStatement:
    """Say that a natural goal cannot be checked yet, and why.

    Parameters
    ----------
    name : `str`
        The rule or deferred-rule name of the goal.
    reason : `str`
        What is missing.

    Returns
    -------
    statement : `TargetStatement`
        An ``insufficient_data`` statement with a design-estimate confidence.
    """
    return TargetStatement(
        rule=name,
        kind=StatementKind.INSUFFICIENT_DATA,
        message=f"Cannot check {name.replace('_', ' ')}: data is missing.",
        reason=reason,
        confidence=Confidence.DESIGN_ESTIMATE,
    )


def _references(rows: Sequence[QualityMeasurement]) -> list[MeasurementReference]:
    """Cite rows by id.

    Parameters
    ----------
    rows : `Sequence` [`QualityMeasurement`]
        Rows read back from the store.

    Returns
    -------
    references : `list` [`MeasurementReference`]
        One reference for each row that has an id.
    """
    return [MeasurementReference(row_id=row.row_id) for row in rows if row.row_id is not None]


def _newest(rows: Sequence[QualityMeasurement], metric: str) -> QualityMeasurement | None:
    """Pick the newest row of a metric.

    Parameters
    ----------
    rows : `Sequence` [`QualityMeasurement`]
        Rows to search.
    metric : `str`
        The metric name.

    Returns
    -------
    row : `QualityMeasurement` or `None`
        The newest row, or ``None`` when there is none.
    """
    matches = [row for row in rows if row.metric == metric]
    return max(matches, key=lambda row: row.measured_at) if matches else None


# -----------------------------------------------------------------------------
# Report parts
# -----------------------------------------------------------------------------


def _science_outcomes(target: Target, rows: Sequence[QualityMeasurement]) -> ScienceOutcomeSummary:
    """Summarize the science results already made from the target.

    Parameters
    ----------
    target : `Target`
        The target, with its pipeline summaries.
    rows : `Sequence` [`QualityMeasurement`]
        The target's stored rows.

    Returns
    -------
    outcomes : `ScienceOutcomeSummary`
        Asteroid candidate counts, and the number of
        variable star candidates from the stored photometry count (0 when the
        photometry run stored none).
    """
    candidates = [candidate for stack in target.stacks for candidate in stack.asteroids]
    variable_row = _newest(rows, VARIABLE_CANDIDATE_METRIC)
    return ScienceOutcomeSummary(
        variable_star_candidate_count=(
            int(variable_row.value) if variable_row is not None and variable_row.value is not None else 0
        ),
        asteroid_candidate_count=len(candidates),
        confirmed_asteroid_candidate_count=sum(
            1 for candidate in candidates if candidate.cascade_stage.value == "ephemeris_matched"
        ),
    )


def context_readings(
    rows: Sequence[QualityMeasurement],
    purposes: Mapping[str, Any],
    stack_setting_by_subject: Mapping[str, int] | None = None,
) -> list[ContextReading]:
    """Gather the target's context measurements for the report.

    Every registered context metric that the target has a stored row for is
    shown once for each capture setting, with the newest value only. No list
    of values per frame is kept, so the section stays small however many
    frames the target has.

    Parameters
    ----------
    rows : `Sequence` [`QualityMeasurement`]
        The target's stored rows.
    purposes : `Mapping` [`str`, `MetricSummary`]
        The registered metrics by name; only those with the purpose
        ``context`` are shown.
    stack_setting_by_subject : `Mapping` [`str`, `int`], optional
        The capture setting of each stack subject, so a stack metric is
        shown under its setting.

    Returns
    -------
    readings : `list` [`ContextReading`]
        The readings, in metric-name then setting order.
    """
    stack_setting_by_subject = stack_setting_by_subject or {}
    groups: dict[tuple[str, int | None], list[QualityMeasurement]] = defaultdict(list)
    for row in rows:
        summary = purposes.get(row.metric)
        if summary is None or summary.purpose.value != "context":
            continue
        setting_id = row.subject.capture_setting_id
        if setting_id is None:
            setting_id = stack_setting_by_subject.get(row.subject.subject_id)
        groups[row.metric, setting_id].append(row)
    readings: list[ContextReading] = []
    for metric, setting_id in sorted(groups, key=lambda key: (key[0], -1 if key[1] is None else key[1])):
        group = groups[metric, setting_id]
        newest = max(group, key=lambda row: (row.measured_at, row.row_id or 0))
        readings.append(
            ContextReading(
                metric=metric,
                level=newest.subject.level.value,
                value=newest.value,
                unit=purposes[metric].unit,
                captureSettingId=setting_id,
                rowCount=len(group),
                rowId=newest.row_id,
            )
        )
    return readings


def _weight_effective_seconds(
    rows: Sequence[QualityMeasurement],
    stack_settings: Mapping[str, int],
    settings: Mapping[int, CaptureSetting],
) -> dict[CaptureSetting, float]:
    """Read the stacker's weighted effective time of each setting.

    Parameters
    ----------
    rows : `Sequence` [`QualityMeasurement`]
        The target's newest rows.
    stack_settings : `Mapping` [`str`, `int`]
        The setting id of each stack.
    settings : `Mapping` [`int`, `CaptureSetting`]
        The target's settings.

    Returns
    -------
    seconds : `dict` [`CaptureSetting`, `float`]
        The effective time (``stacking.effective_time_s``) of the combined
        stack tied to each setting. Exposure-group stacks are left out so
        the time is not counted twice.
    """
    seconds: dict[CaptureSetting, float] = {}
    for stack_id, setting_id in stack_settings.items():
        if "/groups/" in stack_id or "#group-" in stack_id:
            continue
        row = _newest([r for r in rows if r.subject.subject_id == stack_id], EFFECTIVE_TIME_METRIC)
        if row is not None and row.value is not None:
            seconds[settings[setting_id]] = float(row.value)
    return seconds


def _set_aside_parts(
    reasons_by_frame: Mapping[str, str],
    observations: Sequence[FrameObservation],
    rows: Sequence[QualityMeasurement],
) -> tuple[
    dict[CaptureSetting, Counter],
    dict[CaptureSetting, list[MeasurementReference]],
    Counter,
]:
    """Match the set-aside frames with the measured frames.

    Parameters
    ----------
    reasons_by_frame : `Mapping` [`str`, `str`]
        The reason of each set-aside frame, by frame subject id
        (`set_aside_reasons`).
    observations : `Sequence` [`FrameObservation`]
        The frames with stored measurements.
    rows : `Sequence` [`QualityMeasurement`]
        The target's stored rows.

    Returns
    -------
    reasons_by_setting, evidence_by_setting, unassigned : `tuple`
        The reasons counted for each setting; the stored set-aside rows of
        the matched frames for each setting; and the reasons counted for
        frames no stored measurement could place.
    """
    by_id = {observation.frame_id: observation for observation in observations}
    set_aside_rows: dict[str, list[QualityMeasurement]] = defaultdict(list)
    for row in rows:
        if row.metric in SET_ASIDE_METRICS:
            set_aside_rows[row.subject.subject_id].append(row)
    reasons_by_setting: dict[CaptureSetting, Counter] = defaultdict(Counter)
    evidence_by_setting: dict[CaptureSetting, list[MeasurementReference]] = defaultdict(list)
    unassigned: Counter = Counter()
    for frame_id, reason in reasons_by_frame.items():
        observation = by_id.get(frame_id)
        if observation is None or observation.capture_setting.is_unknown:
            unassigned[reason] += 1
            continue
        reasons_by_setting[observation.capture_setting][reason] += 1
        evidence_by_setting[observation.capture_setting].extend(_references(set_aside_rows.get(frame_id, [])))
    return reasons_by_setting, evidence_by_setting, unassigned


def _new_exposure(stack: StackDepth, observations: Sequence[FrameObservation]) -> tuple[float, str]:
    """Choose the length of a stack's new frames.

    It is the stack's usual length, or a longer one when the frames were
    limited by read noise.

    Parameters
    ----------
    stack : `StackDepth`
        The stack.
    observations : `Sequence` [`FrameObservation`]
        The stack's frames.

    Returns
    -------
    exposure_s, note : `tuple` [`float`, `str`]
        The length in seconds, and why it differs from the usual one.
    """
    usual = stack.usual_exposure_s
    sky_rate = median_or_none(
        o.sky_rate_e_per_s_per_px for o in observations if o.effective_exposure_seconds == usual
    )
    read_noise = median_or_none(o.read_noise_e for o in observations if o.effective_exposure_seconds == usual)
    if (
        not sky_rate
        or not read_noise
        or math.sqrt(sky_rate * usual) / read_noise
        >= resolve_parameter(MINIMUM_SKY_TO_READ_NOISE_RATIO).value
    ):
        return usual, ""
    step = resolve_parameter(EXPOSURE_ROUNDING_SECONDS).value
    longer = math.ceil(sky_dominated_exposure_seconds(sky_rate, read_noise) / step) * step
    if longer <= usual:
        return usual, ""
    return longer, (
        f"The earlier {usual:g} s frames were limited by read noise, so the new frames use {longer:g} s, "
        "where the sky dominates. Check that the brightest star will not clip."
    )


def _more_frames_statements(
    stacks: Sequence[StackDepth],
    setup: ObservatoryConfiguration | None,
    observations: Sequence[FrameObservation],
    ekos_contexts: Sequence[Any],
) -> list[TargetStatement]:
    """Say what as much exposure again would do for each stack.

    Parameters
    ----------
    stacks : `Sequence` [`StackDepth`]
        The target's stacks.
    setup : `ObservatoryConfiguration` or `None`
        The setup in use. Stacks of another setup are left out.
    observations : `Sequence` [`FrameObservation`]
        The target's frames.
    ekos_contexts : `Sequence` [`EkosSessionContext`]
        The stored Ekos session records, for the download times.

    Returns
    -------
    statements : `list` [`TargetStatement`]
        One statement for each stack of the setup in use, or one that says
        there is none.
    """
    statements = []
    for stack in stacks:
        if setup is not None and stack.configuration_id != setup.id:
            continue
        members = set(stack.frame_ids)
        stacked = [observation for observation in observations if observation.frame_id in members]
        setting = dominant_setting(stacked)
        if setting is None:
            statements.append(
                insufficient(
                    "more_frames",
                    "The frames of one of this target's stacks have no stored measurements. "
                    "Measure the target's frames.",
                )
            )
            continue
        exposure_s, note = _new_exposure(stack, stacked)
        statements.append(
            more_frames_statement(
                stack,
                setting,
                estimate_capture_overheads(ekos_contexts, exposure_s, setting.filter_name),
                [MeasurementReference(row_id=stack.evidence_row_id)] if stack.evidence_row_id else [],
                exposure_s=exposure_s,
                exposure_note=note,
            )
        )
    if observations and not statements:
        name = setup.name if setup is not None else "any setup"
        statements.append(
            insufficient(
                "more_frames", f"This target has no measured stack made with {name}. Stack its frames."
            )
        )
    return statements


def _quality_statements_of_settings(
    target: Target,
    goal_for_setting: Callable[[CaptureSetting], ScienceGoal],
    rows: Sequence[QualityMeasurement],
    observations: Sequence[FrameObservation],
    summaries: Sequence[Any],
    stacks: Sequence[StackDepth],
    context: LibraryInputs,
) -> list[TargetStatement]:
    """Make the sharpness and altitude statements of each capture setting.

    Parameters
    ----------
    target : `Target`
        The target.
    goal_for_setting : `Callable`
        Gives the science goal of a capture setting, for the efficiency of
        its frames.
    rows : `Sequence` [`QualityMeasurement`]
        The target's rows.
    observations : `Sequence` [`FrameObservation`]
        The frames.
    summaries : `Sequence` [`CaptureSettingSummary`]
        The setting summaries.
    stacks : `Sequence` [`StackDepth`]
        The target's stacks.
    context : `LibraryInputs`
        Library-wide references.

    Returns
    -------
    statements : `list` [`TargetStatement`]
        The statements.
    """
    statements: list[TargetStatement] = []
    altitudes = frame_altitudes(target)
    star_widths = _star_widths_by_frame(rows)
    for summary in summaries:
        setting = summary.capture_setting
        kept = [o for o in observations if o.capture_setting == setting and o.set_aside_reason is None]
        kept_ids = {o.frame_id for o in kept}
        stack = next((stack for stack in stacks if kept_ids & set(stack.frame_ids)), None)
        used = [
            o
            for o in kept
            if o.effective_exposure_seconds and (stack is None or o.frame_id in stack.frame_ids)
        ]
        found = [star_widths.get(o.frame_id, (None, None)) for o in used]
        widths = [width for width, _version in found]
        # Widths measured in two ways cannot be ranked together.
        comparable = len({version for _width, version in found}) == 1
        tradeoff = (
            find_sharpness_tradeoff(
                [o.effective_exposure_seconds or 0.0 for o in used],
                [width for width in widths if width is not None],
                stack,
            )
            if comparable and all(width is not None for width in widths)
            else None
        )
        if tradeoff is not None:
            used_ids = {o.frame_id for o in used}
            statements.append(
                sharpness_statement(
                    tradeoff,
                    setting,
                    _references([
                        row
                        for row in rows
                        if row.metric == STAR_WIDTH_ARCSEC_METRIC and row.subject.subject_id in used_ids
                    ]),
                )
            )
        reference = context.reference_for(setting)
        if reference is None:
            continue
        samples = []
        sampled_ids = set()
        for result in assess_efficiency(kept, goal_for_setting(setting), reference).frame_results:
            altitude = altitudes.get(result.frame_id)
            if result.eta is not None and altitude is not None:
                samples.append(AltitudeSample(altitude, result.eta, result.exposure_s))
                sampled_ids.add(result.frame_id)
        cost = find_altitude_cost(samples)
        if cost is not None:
            evidence = [
                row
                for row in rows
                if row.subject.subject_id in sampled_ids
                and row.metric in (SKY_RATE_METRIC, STAR_WIDTH_ARCSEC_METRIC)
            ]
            statements.append(altitude_cost_statement(cost, setting, _references(evidence)))
    return statements


def _star_widths_by_frame(rows: Sequence[QualityMeasurement]) -> dict[str, tuple[float | None, int]]:
    """Read every frame's star width in arcseconds, in one pass.

    Parameters
    ----------
    rows : `Sequence` [`QualityMeasurement`]
        The target's stored rows.

    Returns
    -------
    widths : `dict` [`str`, `tuple`]
        For each frame subject id that has a ``frame.star_width_moffat_arcsec``
        row: the value of its newest such row (the first of equally new
        rows), or ``None`` when that row has no value or its value is not
        above zero, and the row's definition version. A frame with no such
        row is not in the dict.
    """
    newest: dict[str, QualityMeasurement] = {}
    for row in rows:
        if row.metric != STAR_WIDTH_ARCSEC_METRIC:
            continue
        held = newest.get(row.subject.subject_id)
        if held is None or row.measured_at > held.measured_at:
            newest[row.subject.subject_id] = row
    return {
        frame_id: (
            float(row.value) if row.value is not None and row.value > 0.0 else None,
            row.definition_version,
        )
        for frame_id, row in newest.items()
    }


def _calibration_statements(
    target: Target,
    summaries: Sequence[Any],
    observations: Sequence[FrameObservation],
    astrometrics: Any,
    rows: Sequence[QualityMeasurement],
) -> list[TargetStatement]:
    """Make the calibration warnings, tied to the library's rows.

    Parameters
    ----------
    target : `Target`
        The target; its frame records give the sensor temperatures.
    summaries : `Sequence` [`CaptureSettingSummary`]
        The setting summaries.
    observations : `Sequence` [`FrameObservation`]
        The frames.
    astrometrics : `Astrometrics`
        The science library handle.
    rows : `Sequence` [`QualityMeasurement`]
        The target's stored rows (the sensor temperature rows are used when
        the frame record has none).

    Returns
    -------
    statements : `list` [`TargetStatement`]
        One recommendation for each missing dark or flat, or one
        ``insufficient_data`` statement when the library cannot be read.
    """
    if not summaries:
        return []
    darks, flats, tolerance, problem = read_calibration_rows(astrometrics)
    if problem is not None or tolerance is None:
        return [
            insufficient(
                CALIBRATION_RULE_NAME,
                problem or "The calibration library did not give its dark temperature tolerance.",
            )
        ]
    temperatures = frame_sensor_temperatures(target)
    for row in rows:
        if row.metric == SENSOR_TEMPERATURE_METRIC and row.value is not None:
            temperatures.setdefault(row.subject.subject_id, float(row.value))
    groups = []
    for summary in summaries:
        frame_ids = [o.frame_id for o in observations if o.capture_setting == summary.capture_setting]
        groups.append(
            LightFrameGroup(
                capture_setting=summary.capture_setting,
                sensor_temperature_c=median_or_none(temperatures.get(frame_id) for frame_id in frame_ids),
                frame_count=summary.frames_taken,
            )
        )
    findings = find_calibration_gaps(groups, darks, flats, tolerance)
    return [calibration_gap_statement(finding) for finding in findings]


def _natural_goal_statements(
    goals: set[ScienceGoal | None], rows: Sequence[QualityMeasurement], target_has_photometry: bool
) -> list[TargetStatement]:
    """Say what is missing for the natural finish lines.

    Parameters
    ----------
    goals : `set` [`ScienceGoal`]
        The science goals of the target's capture settings.
    rows : `Sequence` [`QualityMeasurement`]
        The target's stored rows.
    target_has_photometry : `bool`
        Whether a photometry run stored any row for the target.

    Returns
    -------
    statements : `list` [`TargetStatement`]
        An ``insufficient_data`` statement for each natural goal that has no
        calibration yet.
    """
    statements: list[TargetStatement] = []
    deferred = {entry.name: entry for entry in DEFERRED_RULES}
    if ScienceGoal.SLITLESS_SPECTRAL_RESOLUTION in goals:
        entry = deferred["spectrum_snr"]
        statements.append(
            _deferred_statement(SPECTRUM_RULE_NAME, f"{entry.reason} To unblock: {entry.unblocked_by}")
        )
    if target_has_photometry:
        catalog = _newest(rows, CATALOG_AMPLITUDE_METRIC)
        detectable = _newest(rows, DETECTABLE_AMPLITUDE_METRIC)
        if catalog is None or catalog.value is None:
            reason = (
                "The target's catalog amplitude (the magnitude range in its variable "
                "star record) is not stored, so there is no finish line for the "
                "photometry. Run the photometry again, or state an amplitude."
            )
        else:
            reason = (
                f"The catalog amplitude of {catalog.value:.2f} mag is stored"
                + (
                    f" and the run's detectable amplitude is {detectable.value:.2f} mag"
                    if detectable is not None and detectable.value is not None
                    else ""
                )
                + ", but no calibration yet turns that gap into a number of frames."
            )
        statements.append(_deferred_statement(PHOTOMETRY_RULE_NAME, reason))
    return statements


def _guiding_exposure_statements(
    summaries: Sequence[Any],
    observations: Sequence[FrameObservation],
    butler: Any,
    star_width_evidence: Mapping[str, MeasurementReference],
) -> list[TargetStatement]:
    """Make the "guiding limits exposure" statement of each capture setting.

    The guide samples are read from the stored control records (Foundation),
    only for the nights the setting was used.

    Parameters
    ----------
    summaries : `Sequence` [`CaptureSettingSummary`]
        The setting summaries.
    observations : `Sequence` [`FrameObservation`]
        The frames.
    butler : `DiskButler`
        The storage layer, which holds the guide samples.
    star_width_evidence : `Mapping` [`str`, `MeasurementReference`]
        The star-width row of each frame.

    Returns
    -------
    statements : `list` [`TargetStatement`]
        The statements of `guiding_limits_statements`.
    """
    from wayfindinglib.models.session.telemetry import MEASURED_GUIDING_SAMPLE_SOURCES

    records = getattr(butler, "control_records", None)
    sources = [source.value for source in MEASURED_GUIDING_SAMPLE_SOURCES]
    statements: list[TargetStatement] = []
    sample_cache: dict[str, list[dict[str, Any]]] = {}
    for summary in summaries:
        setting = summary.capture_setting
        kept = [
            o
            for o in observations
            if o.capture_setting == setting
            and o.set_aside_reason is None
            and o.start_epoch_seconds is not None
            and o.night_id is not None
        ]
        windows_by_night: dict[str, list[tuple[float, float]]] = defaultdict(list)
        for observation in kept:
            start = float(observation.start_epoch_seconds)
            windows_by_night[observation.night_id].append((
                start,
                start + float(setting.exposure_s),
            ))
        if records is None or not setting.exposure_s:
            reason = (
                "The setting has no exposure time."
                if not setting.exposure_s
                else "No stored guide samples are available to this report."
            )
            statements.extend(guiding_limits_statements(setting, GuidingExposureOutcome(reason=reason)))
            continue
        spans = {night: imaging_spans(windows) for night, windows in windows_by_night.items()}
        for night in spans:
            if night not in sample_cache:
                sample_cache[night] = records.get_guiding_samples(
                    session_id=night, limit=GUIDE_SAMPLE_READ_LIMIT, sources=sources
                )
        version = most_used_definition(
            o.star_definition_version for o in kept if o.star_width_effective_arcsec is not None
        )
        outcome = assess_guiding_exposure(
            float(setting.exposure_s),
            [
                o.star_width_effective_arcsec
                for o in kept
                if o.star_width_effective_arcsec is not None and o.star_definition_version == version
            ],
            spans,
            {night: sample_cache[night] for night in spans},
            [
                FrameWindow(
                    frame_id=o.frame_id,
                    start_epoch_seconds=o.start_epoch_seconds,
                    exposure_s=float(setting.exposure_s),
                )
                for o in kept
            ],
            budget_fraction=star_width_budget(version),
        )
        evidence = [star_width_evidence[o.frame_id] for o in kept if o.frame_id in star_width_evidence]
        statements.extend(guiding_limits_statements(setting, outcome, evidence))
    return statements


def _state_goals(statements: Sequence[TargetStatement], summaries: Sequence[Any]) -> list[TargetStatement]:
    """Put the science goal into each statement that is about one setting.

    The user decided on 2026-10-24 (issue #95) that each
    statement states its goal. The goal goes in ``values["science_goal"]``. A
    statement about the whole target gets it only when every setting has the
    same goal.

    Parameters
    ----------
    statements : `Sequence` [`TargetStatement`]
        The statements.
    summaries : `Sequence` [`CaptureSettingSummary`]
        The setting summaries, which carry the goals.

    Returns
    -------
    statements : `list` [`TargetStatement`]
        Copies with the goal added where it is known.
    """
    goal_by_setting = {summary.capture_setting: summary.science_goal for summary in summaries}
    distinct = {goal for goal in goal_by_setting.values() if goal is not None}
    result = []
    for statement in statements:
        goal = (
            goal_by_setting.get(statement.capture_setting)
            if statement.capture_setting is not None
            else (next(iter(distinct)) if len(distinct) == 1 else None)
        )
        if goal is None or "science_goal" in statement.values:
            result.append(statement)
        else:
            result.append(
                statement.model_copy(update={"values": {**statement.values, "science_goal": goal.value}})
            )
    return result


def _checklist_returns(
    statements: Sequence[TargetStatement], sessions: Sequence[Any], rows: Sequence[QualityMeasurement]
) -> list[TargetStatement]:
    """Attach a checklist return where a ticked fix did not hold.

    Parameters
    ----------
    statements : `Sequence` [`TargetStatement`]
        The statements of the report.
    sessions : `Sequence` [`ObservationSession`]
        The target's stored night plans.
    rows : `Sequence` [`QualityMeasurement`]
        The target's stored rows, to find when the cited rows were measured.

    Returns
    -------
    statements : `list` [`TargetStatement`]
        The statements, with ``checklist_return`` set where a ticked item
        came back. See the module description for the rule.
    """
    by_id = {row.row_id: row for row in rows if row.row_id is not None}
    ticked = [
        (item, item.ticked_at)
        for session in sessions
        for item in session.checklist
        if item.ticked_at is not None
    ]
    if not ticked:
        return list(statements)
    result: list[TargetStatement] = []
    for statement in statements:
        returned: ChecklistReturn | None = None
        if statement.kind in (StatementKind.WARNING, StatementKind.RECOMMENDATION):
            for item, ticked_at in ticked:
                if item.rule != statement.rule:
                    continue
                if item.capture_setting is not None and item.capture_setting != statement.capture_setting:
                    continue
                tick_night = observing_night_id(ticked_at.timestamp())
                cited = [by_id[ref.row_id] for ref in statement.evidence if ref.row_id in by_id]
                since = [
                    row
                    for row in cited
                    if row.measured_at > ticked_at
                    and (
                        row.subject.observing_night_id is None or row.subject.observing_night_id >= tick_night
                    )
                ]
                if cited and not since:
                    continue
                newest = max((row.measured_at for row in since), default=None)
                reason = f"Ticked {ticked_at:%b %d}; the rule still fires" + (
                    f" on measurements taken {newest:%b %d}."
                    if newest is not None
                    else " on the library as it is now."
                )
                returned = ChecklistReturn(item_id=item.item_id, ticked_at=ticked_at, reason=reason)
                break
        result.append(statement.model_copy(update={"checklist_return": returned}) if returned else statement)
    return result


# -----------------------------------------------------------------------------
# Starting point
# -----------------------------------------------------------------------------


def _camera_spellings(astrometrics: Any, camera_name: str) -> list[str]:
    """List the names a camera may be stored under in the measurement store.

    The catalog name, the FITS header name and the library record name can
    differ, and the store matches the camera name exactly.

    Parameters
    ----------
    astrometrics : `Any`
        The science library's high-level interface (``Astrometrics``); it
        holds the camera profiles.
    camera_name : `str`
        The camera's name in the equipment catalog.

    Returns
    -------
    spellings : `list` [`str`]
        The catalog name first, then the profile's names, without repeats.
    """
    from astrometricslib.exceptions import ConfigurationError

    names = [camera_name]
    try:
        profile = profile_for_name(astrometrics, camera_name)
    except ConfigurationError:
        return names
    names.extend([profile.camera_name, profile.record_name, *profile.name_aliases])
    return list(dict.fromkeys(name for name in names if name))


def _provenance_text(value: Any) -> str:
    """Say where a camera profile value came from.

    Parameters
    ----------
    value : `ProvenancedValue`
        A profile value that carries its provenance.

    Returns
    -------
    text : `str`
        The kind (measured, datasheet, assumed) and the source.
    """
    return f"{value.provenance.kind}: {value.provenance.source}"


def _clipping_note(astrometrics: Any, camera_name: str, goal: ScienceGoal) -> str:
    """Write what is known about the camera's limits and the star's peak.

    The numbers come from the camera's stored profile and are never typed in
    here: the clip ceiling (where a saturated pixel tops out), the saturation
    threshold (where a raw frame counts a pixel as saturated) and the
    photometric linearity limit (where brightness stops being proportional to
    light), each with its source.

    Parameters
    ----------
    astrometrics : `Any`
        The science library's high-level interface (``Astrometrics``); it
        holds the camera profiles.
    camera_name : `str`
        The active camera.
    goal : `ScienceGoal`
        The target's goal. A slitless spectrum is capped by its zero-order
        image, a different star peak, and says so.

    Returns
    -------
    note : `str`
        Why no cap is computed, and the camera's limits.
    """
    if goal == ScienceGoal.SLITLESS_SPECTRAL_RESOLUTION:
        note = (
            "Not computed. A slitless spectrum is capped by the zero-order image of the brightest star, "
            "which keeps a share of the star's light in one point. That share depends on the grating, "
            "and no stored measurement gives it, so the zero-order peak cannot be predicted."
        )
    else:
        note = (
            "Not computed. No photometric zero point that is not exploratory exists, so the star's peak "
            "cannot be predicted."
        )
    try:
        profile = profile_for_name(astrometrics, camera_name)
    except AstrometricsError:
        return note + " The camera's saturation limits are not known."
    clip, saturation = profile.clip_ceiling_adu, profile.pixel_saturation_level_adu
    note += (
        f" The camera's pixels top out at {clip.value:.0f} ADU ({_provenance_text(clip)}); a raw frame "
        f"counts a pixel as saturated at or above {saturation.value:.0f} ADU "
        f"({_provenance_text(saturation)})."
    )
    if not profile.saturation_threshold_can_be_reached:
        note += (
            " The profile's own saturation threshold is above the ceiling, so no pixel could reach it; "
            "the ceiling is used instead."
        )
    linearity = profile.photometric_linearity_limit_adu
    if linearity is not None:
        note += (
            f" Brightness stops being proportional to light above {linearity.value:.0f} ADU "
            f"({_provenance_text(linearity)})."
        )
    return note


def _starting_point(
    target: Target, goal: ScienceGoal, context: LibraryInputs, config: Any, at: datetime
) -> StartingPoint:
    """Build the starting point of a target with no frames.

    The equipment is the active camera. The capture setting is the one the
    camera's library frames use most among those that suit the goal (the
    spectroscopy filter for a spectrum, any other filter otherwise). The sky
    rate is the sky model's moonless prediction at the times in the next day
    when the target stands above `STARTING_POINT_MINIMUM_ALTITUDE_DEG`;
    without a model it is the median of the library's own sky rates for that
    equipment, which includes the Moon. The read noise is the median measured
    read noise of the equipment's library frames.

    Parameters
    ----------
    target : `Target`
        The target.
    goal : `ScienceGoal`
        The target's goal, read from its type.
    context : `LibraryInputs`
        Library-wide frames and sky model.
    config : `AppConfiguration`
        The configuration, for the active equipment.
    at : `datetime`
        The time to start from.

    Returns
    -------
    starting_point : `StartingPoint`
        The starting point. It is labeled a design estimate.
    """
    from wayfindinglib.analytics.result_quality.observing_values import sky_geometry
    from wayfindinglib.analytics.result_quality.sky_model import predict_sky_rate
    from wayfindinglib.data_access.equipment_catalog_reader import get_equipment_catalog

    def missing(reason: str) -> StartingPoint:
        """Build a starting point that says why nothing was computed.

        Parameters
        ----------
        reason : `str`
            Why.

        Returns
        -------
        starting_point : `StartingPoint`
            One with no numbers.
        """
        return build_starting_point(
            StartingPointInputs(None, None, reason, None, reason, None, None, f"Not computed. {reason}")
        )

    catalog = get_equipment_catalog(config)
    camera = catalog.active_camera()
    if camera is None:
        return missing(
            "No camera is active in the equipment catalog, so there is no equipment to start from."
        )
    observations: list[FrameObservation] = []
    for spelling in _camera_spellings(context.astrometrics, camera.name):
        observations = [o for o in context.camera_observations(spelling) if o.set_aside_reason is None]
        if observations:
            break
    if not observations:
        return missing(
            f"The library holds no measured frames from the camera {camera.name}, so the sky and the "
            "read noise are not known for it."
        )
    wants_spectral = goal == ScienceGoal.SLITLESS_SPECTRAL_RESOLUTION
    suited = [o for o in observations if o.capture_setting.is_spectral == wants_spectral]
    goal_note = ""
    if not suited:
        suited = observations
        goal_note = (
            f" The camera has no {'spectroscopy' if wants_spectral else 'imaging'} frames in the library, "
            "so the setting does not suit the target's goal."
        )
    best_setting = Counter(o.capture_setting for o in suited).most_common(1)[0][0]
    key = baseline_key(best_setting)
    same_equipment = [o for o in observations if baseline_key(o.capture_setting) == key]
    read_noise = median_or_none(o.read_noise_e for o in same_equipment)
    read_note = (
        f"Read noise: the median of {len(same_equipment)} measured frames of {key}."
        if read_noise
        else f"No measured read noise exists for {key}."
    )
    direction = target_direction(target)
    model, model_reason = context.sky_model_for(best_setting)
    sky_rate: float | None = None
    sky_note = ""
    if model is not None and direction is not None:
        site = context.site
        step = STARTING_POINT_SAMPLE_STEP_HOURS * 3600.0
        epochs = [
            at.timestamp() + index * step for index in range(int(24 / STARTING_POINT_SAMPLE_STEP_HOURS))
        ]
        geometries = sky_geometry(
            epochs,
            [direction[0]] * len(epochs),
            [direction[1]] * len(epochs),
            site.latitude_deg,
            site.longitude_deg,
            site.elevation_m,
        )
        rates = [
            prediction.moonless_sky_rate_e_per_s_per_px
            for geometry in geometries
            if geometry.altitude_deg >= resolve_parameter(STARTING_POINT_MINIMUM_ALTITUDE_DEG).value
            for prediction in [predict_sky_rate(model, geometry)]
            if prediction.moonless_sky_rate_e_per_s_per_px
        ]
        if rates:
            sky_rate = float(statistics.median(rates))
            sky_note = (
                f"Sky: the sky model's moonless rate for {key} while the target is above "
                f"{resolve_parameter(STARTING_POINT_MINIMUM_ALTITUDE_DEG).value:.0f} degrees in the next day "
                "(a moonless sky gives the longest exposure the rule asks for)."
            )
        else:
            sky_note = (
                f"The target does not rise above "
                f"{resolve_parameter(STARTING_POINT_MINIMUM_ALTITUDE_DEG).value:.0f} "
                "degrees in the next day."
            )
    if sky_rate is None:
        fallback = median_or_none(o.sky_rate_e_per_s_per_px for o in same_equipment)
        if fallback:
            sky_rate = fallback
            sky_note = (
                f"Sky: the median measured rate of {key}, Moon included ({model_reason or 'no direction'}); "
                "it is brighter than a moonless sky, so the exposure may be shorter than needed."
            )
        elif not sky_note:
            sky_note = f"No measured sky rate exists for {key}."
    return build_starting_point(
        StartingPointInputs(
            capture_setting=best_setting,
            sky_rate_e_per_s_per_px=sky_rate,
            sky_note=sky_note + goal_note,
            read_noise_e=read_noise,
            read_noise_note=read_note,
            peak_rate_adu_per_s=None,
            room_adu=None,
            clipping_note=_clipping_note(context.astrometrics, camera.name, goal),
        )
    )


# -----------------------------------------------------------------------------
# The report
# -----------------------------------------------------------------------------


TARGET_REPORT_CACHE_MAXIMUM_ENTRIES = 32
"""How many target reports are kept (one per target).

Design estimate: a night's planning asks for a report on each of its targets.
A report is some tens of kilobytes, so 32 of them stay under a few megabytes.
Not measured."""

_TARGET_REPORT_CACHE = VersionedCache(maximum_entries=TARGET_REPORT_CACHE_MAXIMUM_ENTRIES)
"""The built reports, each kept until the data behind it changes."""


EKOS_CONTEXT_CACHE_MAXIMUM_ENTRIES = 4
"""How many libraries' Ekos session records are kept. An app works on one
library; a few more cover tests and a library switch. Design estimate."""

_EKOS_CONTEXT_CACHE = VersionedCache(maximum_entries=EKOS_CONTEXT_CACHE_MAXIMUM_ENTRIES)
"""The Ekos session records of each library, kept until the table that holds
them is written. Decoding them is the same work for every report and a new
frame does not change it. The records are only read."""


def _read_ekos_contexts(butler: Any, config: Any) -> list[Any]:
    """Read the stored Ekos session records, or give the ones read before.

    The records are kept until the ``ekos_session_contexts`` table is written
    (its write counter changes). The list is shared between callers, so the
    caller must not change it or its records.

    Parameters
    ----------
    butler : `DiskButler`
        The storage layer.
    config : `AppConfiguration`
        The configuration, for the library folder.

    Returns
    -------
    contexts : `list` [`EkosSessionContext`]
        The records.
    """
    try:
        library = str(config.get_library_path())
    except AttributeError, OSError, TypeError, ValueError:
        return butler.get_all("ekos_session_context")

    def version() -> Any:
        """Work out the write counter of the Ekos session records.

        Returns
        -------
        version : `Any`
            The counter, or `None` when it cannot be read.
        """
        try:
            found = butler.control_records.data_versions(("ekos_session_contexts",))
        except AttributeError:
            return None
        return None if found is None else tuple(sorted(found.items()))

    return _EKOS_CONTEXT_CACHE.get_or_build(
        ("ekos_contexts", library),
        version,
        lambda: butler.get_all("ekos_session_context"),
        copy_result=False,
    )


def _report_cache_key(target: Target, config: Any) -> tuple | None:
    """Name the report for the cache.

    The report depends on more than the data version: on which library and
    target it is for and the hour (the starting point uses the sky and the
    Moon at the time).

    Parameters
    ----------
    target : `Target`
        The target.
    config : `AppConfiguration`
        The configuration.

    Returns
    -------
    key : `tuple` or `None`
        The key, or `None` if the library cannot be named (nothing is kept).
    """
    try:
        library = str(config.get_library_path())
    except AttributeError, OSError, TypeError, ValueError:
        return None
    hour = datetime.now(UTC).strftime("%Y-%m-%dT%H")
    # The frame count catches frames the held target gained but has not saved.
    return (
        "target_report",
        library,
        target.id,
        len(target.frames),
        hour,
    )


def build_target_dataset_report(
    target: Target,
    *,
    astrometrics: Any,
    butler: Any,
    config: Any,
    at: datetime | None = None,
) -> TargetDatasetReport:
    """Build the report on one target's data, or give the one built before.

    A report takes seconds to build, and the display that asks for it asks
    again a moment later. A report built for "now" (`at` omitted) is kept in
    a `VersionedCache` until the data behind it changes: the library's write
    counters, the wayfinding tables the report reads, and the active
    equipment and site (see `report_data_version`). It reflects what is
    stored, so frames the held target gained but has not saved are seen only
    by their count. A report for a given `at` is built every time. The caller
    gets its own copy.

    Parameters
    ----------
    target : `Target`
        The target.
    astrometrics : `Astrometrics`
        The science library handle. Its ``quality``, ``processing`` and
        ``targets`` parts are read.
    butler : `DiskButler`
        The storage layer, for the stored night plans, the Ekos session
        records and the site.
    config : `AppConfiguration`
        The configuration, for the equipment.
    at : `datetime`, optional
        The time the report is for. Used only by the starting point.
        Defaults to now.

    Returns
    -------
    report : `TargetDatasetReport`
        The summaries, the statements in priority order, how many warnings
        need attention, the starting point when there are no frames and the
        science outcomes. Nothing is stored.
    """
    key = None if at is not None else _report_cache_key(target, config)
    if key is None:
        return _build_target_dataset_report(
            target,
            astrometrics=astrometrics,
            butler=butler,
            config=config,
            at=at,
        )
    return _TARGET_REPORT_CACHE.get_or_build(
        key,
        lambda: report_data_version(config, butler, astrometrics),
        lambda: _build_target_dataset_report(
            target,
            astrometrics=astrometrics,
            butler=butler,
            config=config,
            at=at,
        ),
    )


def _build_target_dataset_report(
    target: Target,
    *,
    astrometrics: Any,
    butler: Any,
    config: Any,
    at: datetime | None = None,
) -> TargetDatasetReport:
    """Build the report on one target's data, without using the cache.

    Parameters
    ----------
    target : `Target`
        The target.
    astrometrics : `Astrometrics`
        The science library handle. Its ``quality``, ``processing`` and
        ``targets`` parts are read.
    butler : `DiskButler`
        The storage layer, for the stored night plans, the Ekos session
        records and the site.
    config : `AppConfiguration`
        The configuration, for the equipment.
    at : `datetime`, optional
        The time the report is for. Used only by the starting point.
        Defaults to now.

    Returns
    -------
    report : `TargetDatasetReport`
        The summaries, the statements in priority order, how many warnings
        need attention, the starting point when there are no frames and the
        science outcomes. Nothing is stored.
    """
    now = at or datetime.now(UTC)
    target_rows = read_target_rows(astrometrics, target.id)
    rows = target_rows.rows
    # The goal is chosen for each capture setting (user decision, issue #95).
    lights = list(target.frames)
    has_photometry = any(row.metric == VARIABLE_CANDIDATE_METRIC for row in rows)

    def goal_for_setting(setting: CaptureSetting) -> ScienceGoal:
        """Give the science goal of one capture setting of this target.

        Parameters
        ----------
        setting : `CaptureSetting`
            The setting.

        Returns
        -------
        goal : `ScienceGoal`
            Slitless spectral resolution for a grating setting; otherwise by
            the target's type and results.
        """
        return science_goal_for_setting(target, setting, lights, has_photometry=has_photometry)

    target_goal = science_goal_for_target(target, has_photometry=has_photometry)
    context = LibraryInputs(astrometrics, butler, config)
    statements: list[TargetStatement] = []
    notes: list[str] = []

    stacks = read_stack_depths(target, rows)
    newest_members = {stack.stack_subject_id: stack.frame_ids for stack in stacks}
    stack_settings, assignment_notes = assign_stacks_to_settings(rows, target_rows.settings, newest_members)
    target_rows.notes.extend(assignment_notes)
    stack_setting_by_subject = dict(stack_settings)

    # Set-aside frames (the rows that say so) and the frames' observations.
    reasons_by_frame = context.set_aside_reasons(target.id, rows)
    observations = build_target_observations(target, rows, target_rows.settings, reasons_by_frame)
    reasons_by_setting, evidence_by_setting, unassigned = _set_aside_parts(
        reasons_by_frame, observations, rows
    )
    if reasons_by_frame:
        notes.append(
            f"{len(reasons_by_frame)} frames are recorded as moved to the _excluded folder. The stored row "
            "says they were set aside but not why (clouded or trailed), so the reason shown is the row's own "
            "words."
        )
    else:
        notes.append(
            "No frame is recorded as set aside in the stored rows. The stacker does not store set-aside "
            "frames one by one, so the set-aside time may be higher than shown."
        )

    # Summaries, one group of settings for each science goal.
    moonless = context.moonless_sky_rates(observations)
    weight_seconds = _weight_effective_seconds(rows, stack_setting_by_subject, target_rows.settings)
    noise_over_predicted = {
        target_rows.settings[setting_id]: float(row.value)
        for stack_id, setting_id in stack_setting_by_subject.items()
        if (row := _newest([r for r in rows if r.subject.subject_id == stack_id], NOISE_RATIO_METRIC))
        and row.value is not None
    }
    summaries = []
    for group_goal, group in group_by_goal(
        observations, lambda observation: observation.capture_setting, goal_for_setting
    ).items():
        group_summaries = capture_setting_summaries(
            group,
            group_goal,
            context.reference_for,
            weight_effective_seconds_by_setting=weight_seconds,
            noise_over_predicted_by_setting=noise_over_predicted,
        )
        for summary in group_summaries:
            reference = context.reference_for(summary.capture_setting)
            update: dict[str, Any] = {"science_goal": group_goal}
            if reference is not None:
                result = loss_account(
                    [o for o in group if o.capture_setting == summary.capture_setting],
                    [],
                    group_goal,
                    lambda _setting, reference=reference: reference,
                    noise_over_predicted=noise_over_predicted.get(summary.capture_setting),
                    moonless_sky_rate_by_frame=moonless or None,
                )
                if result is not None:
                    update["loss_account"] = result.account
            summaries.append(summary.model_copy(update=update))
    notes.extend(
        context.reference_notes(
            [summary.capture_setting for summary in summaries], observations, goal_for_setting
        )
    )
    for note in context.notes:
        if note.startswith("No efficiency reference"):
            statements.append(insufficient(EFFICIENCY_RULE_NAME, note))
        else:
            notes.append(note)

    # Plain rules, then the rules that need a join or a fit.
    statements.extend(
        judge_results(
            rows,
            capture_settings=target_rows.settings,
            subject_capture_settings=stack_setting_by_subject,
        )
    )
    statements.extend(
        frames_lost_statements(
            summaries,
            reasons_by_setting,
            evidence_by_setting,
            unassigned,
            sum(summary.frames_taken for summary in summaries),
        )
    )
    statements.extend(sky_cost_statements(summaries))
    star_width_evidence = {
        row.subject.subject_id: MeasurementReference(row_id=row.row_id)
        for row in rows
        if row.metric == STAR_WIDTH_ARCSEC_METRIC and row.row_id is not None
    }
    statements.extend(
        seeing_limit_statements(observations, goal_for_setting, context.reference_for, star_width_evidence)
    )
    statements.extend(_guiding_exposure_statements(summaries, observations, butler, star_width_evidence))
    contexts = _read_ekos_contexts(butler, config)
    setup = setup_in_use(astrometrics)
    if not is_star_target(target):
        statements.extend(_more_frames_statements(stacks, setup, observations, contexts))
        left_out = [stack for stack in stacks if setup is not None and stack.configuration_id != setup.id]
        if left_out:
            notes.append(
                f"Stacks made with another setup than the one in use: {len(left_out)}. The report does not "
                "say what more exposure would do for them."
            )
    statements.extend(
        _quality_statements_of_settings(
            target, goal_for_setting, rows, observations, summaries, stacks, context
        )
    )
    statements.extend(_calibration_statements(target, summaries, observations, astrometrics, rows))
    has_photometry = any(row.metric.startswith("photometry.") for row in rows)
    goals_in_use = {summary.science_goal for summary in summaries} or {target_goal}
    statements.extend(_natural_goal_statements(goals_in_use, rows, has_photometry))
    statements = _checklist_returns(statements, sessions_of_target(butler, target.id), rows)
    statements = _state_goals(statements, summaries)

    starting_point = None
    if not observations:
        starting_point = _starting_point(target, target_goal, context, config, now)

    metric_summaries = {spec.name: spec for spec in astrometrics.quality.records.get_metrics()}
    # Each statement lists its most extreme evidence first, so a shortened
    # reply (the MCP tools shorten it) keeps the references that matter most.
    # Rows of job checks are not registered metrics, so their unit comes from
    # the row itself.
    units = {row.metric: row.unit for row in rows if row.unit is not None}
    units.update({name: summary.unit for name, summary in metric_summaries.items()})
    statements = order_statements_evidence(statements, rows, units)
    ordered = order_statements(statements)
    report = TargetDatasetReport(
        targetId=target.id,
        captureSettings=summaries,
        statements=ordered,
        needsAttention=needs_attention(ordered),
        startingPoint=starting_point,
        notes=notes,
        scienceOutcomes=_science_outcomes(target, rows),
        context=context_readings(rows, metric_summaries, stack_setting_by_subject),
        generatedAt=now,
    )
    return report


__all__ = ["build_target_dataset_report", "context_readings"]
