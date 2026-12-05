"""Shadow run: wayfindinglib quality rules against astrometricslib flags.

Issue #97 moves judgments out of `astrometricslib` into `wayfindinglib`. Before
any reader switches, this script runs both sides on every target and lists
each place where they disagree (issues #93 and #97: a reader
switches only after a person has reviewed every disagreement). A person then
marks each difference as a
bug fixed or a change approved.

The old side is what the stored pipeline summaries say: each gate's outcome
and, for a summary saved before `flagged` and `flag_reasons` were removed,
those two fields. The models no longer have them, so the script reads
them from the raw stored JSON of the catalog database (read-only). A
summary saved after the
removal has no flag: its flag is true when a gate failed, and it has no flag
reasons, because its warnings are the rows. The old side covers stacking,
spectral stacking, astrometry, photometry, spectroscopy and asteroid detection,
plus a star's match distance and gaps, read against their limits. The new side
is the statements of
`review.targets.get_report` for a target and `review.targets.get_result` for a
star. A rule is tied to a gate when the rule reads the gate's metric
(``<pipeline>.gate_<name>``). A gate that no rule reads is listed as having no
rule. Detection labels (period, transit, spectral feature verdicts) stay in
`astrometricslib` and are not compared.

Issue #97 adds a second check, the warnings
check: no warning may be lost. Every stored flag reason must appear as a
warning row in the measurement table (a stored quality row whose check
failed), the rows `Jobs.query(detail="warnings")` lists for a job. The check
matches each flag reason, word for word, with the reason of a failed row of
the same pipeline (a stored reason that contains the sentence counts: a
backfilled row adds a note after it, and two gates join sentences). A flag
reason with no such row is either old data or a gap. Rows written before the
notice rows existed cannot match a reason that is not a gate, so a reason is
old data when the newest row of its pipeline on that target is older than
`NEW_ROWS_SINCE` (the `--new-rows-since` option). The report states the
old-data count apart from the gaps.

The script is read-only. It writes one file, the report given with
``--report``, and nothing to any database. Run it on the data copy only (see
`build/agent_tools/README.md`).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sqlite3
import sys
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from astrometricslib import FilterType
from astrometricslib.parameters import resolve_parameter
from wayfindinglib.analytics.result_quality.star_result_rules import (
    AMBIGUOUS_RMS_GAP_LIMIT,
    POOR_MATCH_RMS_LIMIT,
)

logger = logging.getLogger(__name__)

# Where each pipeline's summary lives on a `Target`, and the metric prefix its
# gates use. A spectral stack's gates use the stacking prefix.
PIPELINE_METRIC_PREFIX = {
    "stacking": "stacking",
    "spectral_stacking": "stacking",
    "astrometry": "astrometry",
    "photometry": "photometry",
    "spectroscopy": "spectroscopy",
    "asteroid_detection": "asteroid_detection",
}

STAR_PIPELINE = "star_spectrum"
"""The label for the per-star spectral comparison."""

UNATTRIBUTED = "(no pipeline)"
"""The label for rules that read no pipeline metric, or only frame metrics."""

FIRING_KINDS = frozenset({"warning", "recommendation"})
"""Statement kinds that count as the rule saying "something is wrong"."""

# Star rules the old star flags map to. The flags are gone from stored results,
# so each is worked out from the stored number it rested on.
STAR_FLAG_RULES = {
    "is_poor_match": "spectral_type_poor_match",
    "is_class_ambiguous": "spectral_class_ambiguous",
    "is_ambiguous": "spectral_subtype_ambiguous",
}

NEW_ROWS_SINCE = datetime(2026, 11, 2, tzinfo=UTC)
"""When the warning rows (gates and notices) started to be stored.

A stored summary whose pipeline rows are all older than this was made before
the notice rows existed, so a flag reason that is not a gate has no row to
match. The date is the day after the notice rows were written (issue #97);
change it with ``--new-rows-since``.
"""

# Difference kinds, in the order the report lists them.
GATE_FAILED_RULE_QUIET = "gate failed, rule did not fire"
GATE_FAILED_NO_RULE = "gate failed, no rule reads it"
RULE_FIRED_GATE_OK = "rule fired, gate did not fail"
RULE_UNSURE_GATE_DECIDED = "rule has insufficient data, gate decided"
FLAGGED_NO_RULE_FIRED = "pipeline flagged, no rule of the pipeline fired"
FLAG_REASON_NOT_A_GATE = "flag reason with no failed gate"
RULE_FIRED_NOT_FLAGGED = "pipeline rule fired, pipeline not flagged"
RULE_NO_FLAG_COUNTERPART = "rule fired, no pipeline flag to compare"
STAR_FLAG_RULE_QUIET = "star flag set, rule did not fire"
STAR_RULE_FIRED_FLAG_CLEAR = "star rule fired, flag not set"
STAR_FLAG_NO_RULE = "star flag with no rule"
FLAG_REASON_NO_WARNING_ROW = "flag reason with no warning row"
FLAG_REASON_OLD_DATA = "flag reason, rows predate the warning rows"
COULD_NOT_JUDGE = "could not be judged"

DIFFERENCE_KIND_ORDER = (
    GATE_FAILED_RULE_QUIET,
    GATE_FAILED_NO_RULE,
    RULE_FIRED_GATE_OK,
    RULE_UNSURE_GATE_DECIDED,
    FLAGGED_NO_RULE_FIRED,
    FLAG_REASON_NOT_A_GATE,
    RULE_FIRED_NOT_FLAGGED,
    STAR_FLAG_RULE_QUIET,
    STAR_RULE_FIRED_FLAG_CLEAR,
    STAR_FLAG_NO_RULE,
    RULE_NO_FLAG_COUNTERPART,
    FLAG_REASON_NO_WARNING_ROW,
    FLAG_REASON_OLD_DATA,
    COULD_NOT_JUDGE,
)


@dataclass(frozen=True)
class Difference:
    """One place where the rules and the old flags disagree.

    Parameters
    ----------
    target : `str`
        The target id.
    pipeline : `str`
        The pipeline, or `STAR_PIPELINE`, or `UNATTRIBUTED`.
    kind : `str`
        One of the difference kind constants.
    item : `str`
        The gate name, rule name or star flag the difference is about.
    detail : `str`
        A short sentence with the old and new outcome.
    """

    target: str
    pipeline: str
    kind: str
    item: str
    detail: str


@dataclass
class OldPipelineState:
    """What a stored pipeline summary says.

    Parameters
    ----------
    flagged : `bool`
        The stored `flagged` of a summary saved before the field was removed,
        otherwise true when a gate failed.
    flag_reasons : `list` [`str`]
        The stored `flag_reasons` of a summary saved before the field was
        removed, otherwise empty.
    gates : `dict` [`str`, `tuple` [`str`, `str`]]
        Gate name to (status, detail). Status is ``passed``, ``failed`` or
        ``not_checked``.
    """

    flagged: bool = False
    flag_reasons: list[str] = field(default_factory=list)
    gates: dict[str, tuple[str, str]] = field(default_factory=dict)


@dataclass
class RuleIndex:
    """Which rules read which metrics, and which pipelines a rule belongs to.

    Parameters
    ----------
    rules_by_metric : `dict` [`str`, `set` [`str`]]
        Metric name to the names of the rules that require it.
    pipelines_by_rule : `dict` [`str`, `set` [`str`]]
        Rule name to the metric prefixes (``stacking``, ``frame`` ...) of the
        metrics it requires. Empty for a rule that names no metric.
    """

    rules_by_metric: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    pipelines_by_rule: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))


def build_rule_index(rules: Iterable[Any]) -> RuleIndex:
    """Index rules by the metrics they read.

    Parameters
    ----------
    rules : iterable of `QualityRule`
        Rules with a ``name`` and a ``requires`` list of metric requirements.

    Returns
    -------
    index : `RuleIndex`
        The two lookups.
    """
    index = RuleIndex()
    for rule in rules:
        index.pipelines_by_rule[rule.name]
        for requirement in rule.requires:
            index.rules_by_metric[requirement.name].add(rule.name)
            index.pipelines_by_rule[rule.name].add(requirement.name.split(".", 1)[0])
    return index


def _status_text(status: Any) -> str:
    """Return a status or kind as plain text.

    Parameters
    ----------
    status : `Any`
        An enum member or a string.

    Returns
    -------
    text : `str`
        The enum's value, or the string itself.
    """
    return str(getattr(status, "value", status))


# Where each pipeline's summary sits in a stored target document.
STORED_SUMMARY_LOCATIONS = {
    "stacking": ("stacking", "qualitySummary"),
    "spectral_stacking": ("spectralStacking", "qualitySummary"),
    "asteroid_detection": ("asteroidDetection", "qualitySummary"),
    "astrometry": ("quality", "astrometry"),
    "photometry": ("quality", "photometry"),
    "spectroscopy": ("quality", "spectroscopy"),
}

StoredFlags = dict[str, dict[str, Any]]
"""One stored target's raw summaries, by pipeline name."""


def stored_summaries_from_document(document: Mapping[str, Any]) -> StoredFlags:
    """Pick the raw pipeline summaries out of a stored target document.

    Parameters
    ----------
    document : `dict`
        A target as stored: its ``asteroidDetection`` result and its
        ``stacks`` (each with ``filter`` and ``quality``).

    Returns
    -------
    summaries : `dict` [`str`, `dict`]
        The raw summary of each pipeline that has one, by pipeline name.
    """
    found: StoredFlags = {}
    for pipeline, location in STORED_SUMMARY_LOCATIONS.items():
        node: Any = document
        for key in location:
            node = node.get(key) if isinstance(node, dict) else None
        if isinstance(node, dict):
            found[pipeline] = node
    # A record saved since the main stack was removed keeps the stacking,
    # astrometry, photometry and spectroscopy summaries on each stack. The
    # newest stack of each kind stands for the target, where the old record
    # had one.
    stacks = [stack for stack in document.get("stacks") or [] if isinstance(stack, dict)]
    for spectral, names in (
        (False, ("stacking", "astrometry", "photometry")),
        (True, ("spectral_stacking", "spectroscopy")),
    ):
        newest = _newest_stored_stack([
            stack for stack in stacks if _is_grating_filter(stack.get("filter")) == spectral
        ])
        for name in names:
            summary = (newest or {}).get("quality", {}).get(name.removeprefix("spectral_"))
            if isinstance(summary, dict):
                found.setdefault(name, summary)
    return found


def _is_grating_filter(name: Any) -> bool:
    """Say whether a stored stack's filter is a grating.

    Parameters
    ----------
    name : `Any`
        The filter name the stack entry records.

    Returns
    -------
    is_grating : `bool`
        `True` when the name is the library's spectroscopy filter.
    """
    return str(name or "").upper() in {FilterType.SPEC.value.upper(), FilterType.SPEC.name, "SPECTROSCOPY"}


def _newest_stored_stack(stacks: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Pick the stored stack entry whose stacking summary is the newest.

    Parameters
    ----------
    stacks : `list` [`dict`]
        Stored stack entries of one kind.

    Returns
    -------
    stack : `dict` or `None`
        The entry with the latest ``quality.stacking.createdAt`` (a stack
        with no stacking summary counts as oldest, and of two equal ones the
        later entry wins), or `None` when there is no entry.
    """
    newest: dict[str, Any] | None = None
    newest_time = ""
    for stack in stacks:
        made_at = str((stack.get("quality", {}).get("stacking") or {}).get("createdAt") or "")
        if newest is None or made_at >= newest_time:
            newest, newest_time = stack, made_at
    return newest


def read_stored_summaries(
    database_path: str,
) -> dict[str, StoredFlags]:
    """Read every target's raw pipeline summaries, read-only.

    Parameters
    ----------
    database_path : `str`
        The catalog database (``astrometrics.db``).

    Returns
    -------
    summaries : `dict` [`str`, `StoredFlags`]
        The raw summaries of each target, by target id, read from the
        ``targets`` and ``stacks`` tables.

    Raises
    ------
    FileNotFoundError
        If the database file does not exist.
    """
    if not os.path.isfile(database_path):
        raise FileNotFoundError(f"No catalog database at {database_path}.")
    connection = sqlite3.connect(f"file:{quote(database_path)}?mode=ro", uri=True)
    try:
        targets = connection.execute(
            "SELECT target_key, id, asteroid_detection_json FROM targets ORDER BY target_key"
        ).fetchall()
        stacks: dict[int, list[dict[str, Any]]] = {}
        for target_key, filter_name, quality_json in connection.execute(
            "SELECT target_key, filter, quality_json FROM stacks ORDER BY target_key, position, stack_key"
        ):
            stacks.setdefault(target_key, []).append({
                "filter": filter_name,
                "quality": _parsed(quality_json),
            })
    finally:
        connection.close()
    summaries: dict[str, StoredFlags] = {}
    for target_key, target_id, asteroid_detection_json in targets:
        document = {
            "asteroidDetection": _parsed(asteroid_detection_json),
            "stacks": stacks.get(target_key, []),
        }
        summaries[str(target_id)] = stored_summaries_from_document(document)
    return summaries


def _parsed(text: Any) -> Any:
    """Parse a stored JSON column, or give an empty object.

    Parameters
    ----------
    text : `Any`
        The stored text.

    Returns
    -------
    value : `Any`
        The parsed value, or ``{}`` when the text is not JSON.
    """
    try:
        return json.loads(text)
    except TypeError, ValueError:
        return {}


def old_state_from_summary(summary: Any, stored: Mapping[str, Any] | None = None) -> OldPipelineState | None:
    """Read the flag and gates of a stored pipeline summary.

    Parameters
    ----------
    summary : `PipelineQualitySummaryBase` or `None`
        A stored summary with ``gates``.
    stored : `dict`, optional
        The same summary as raw stored JSON. A summary saved before the
        flag fields were removed keeps ``flagged`` and ``flagReasons`` there
        (the models ignore them). Without them, the state is worked out from
        the gates.

    Returns
    -------
    state : `OldPipelineState` or `None`
        What the summary says, or `None` when the pipeline never ran.
    """
    if summary is None:
        return None
    gates = {gate.name: (_status_text(gate.status), gate.detail or "") for gate in summary.gates}
    stored = stored or {}
    if "flagged" in stored or "flagReasons" in stored or "flag_reasons" in stored:
        reasons = stored.get("flagReasons", stored.get("flag_reasons")) or []
        return OldPipelineState(
            flagged=bool(stored.get("flagged")), flag_reasons=[str(reason) for reason in reasons], gates=gates
        )
    flagged = any(status == "failed" for status, _detail in gates.values())
    return OldPipelineState(flagged=flagged, flag_reasons=[], gates=gates)


def _newest_stack(target: Any, *, spectral: bool) -> Any | None:
    """Pick the target's newest stack of one kind.

    Parameters
    ----------
    target : `Target`
        The target record.
    spectral : `bool`
        `True` for the spectral stacks, `False` for the image stacks.

    Returns
    -------
    stack : `StackConfigurationResult` or `None`
        The stack whose stacking summary is the latest (a stack with no
        summary counts as oldest, and of two equal ones the later entry
        wins), or `None` when the target has none of that kind.
    """
    newest: Any = None
    newest_time = datetime.min.replace(tzinfo=UTC)
    for stack in target.stacks:
        if _is_grating_filter(stack.filter) != spectral:
            continue
        summary = stack.quality.stacking
        made_at = newest_time
        if summary is not None:
            made_at = summary.created_at
            if made_at.tzinfo is None:
                made_at = made_at.replace(tzinfo=UTC)
        if newest is None or made_at >= newest_time:
            newest, newest_time = stack, made_at
    return newest


def old_states_from_target(
    target: Any, stored: Mapping[str, Mapping[str, Any]] | None = None
) -> dict[str, OldPipelineState]:
    """Collect the stored summaries of one target, by pipeline.

    Parameters
    ----------
    target : `Target`
        The target record.
    stored : `dict`, optional
        The target's raw stored summaries by pipeline (see
        `read_stored_summaries`).

    Returns
    -------
    states : `dict` [`str`, `OldPipelineState`]
        One entry per pipeline that has a stored summary.
    """
    image_stack = _newest_stack(target, spectral=False)
    spectral_stack = _newest_stack(target, spectral=True)
    summaries = {
        "stacking": image_stack.quality.stacking if image_stack else None,
        "spectral_stacking": spectral_stack.quality.stacking if spectral_stack else None,
        "asteroid_detection": target.asteroid_detection.quality_summary,
        "astrometry": image_stack.quality.astrometry if image_stack else None,
        "photometry": image_stack.quality.photometry if image_stack else None,
        "spectroscopy": spectral_stack.quality.spectroscopy if spectral_stack else None,
    }
    states = {}
    for pipeline, summary in summaries.items():
        state = old_state_from_summary(summary, (stored or {}).get(pipeline))
        if state is not None:
            states[pipeline] = state
    return states


def fired_and_unsure_rules(statements: Iterable[Any]) -> tuple[set[str], set[str]]:
    """Split statements into rules that fired and rules that lacked data.

    Parameters
    ----------
    statements : iterable of `TargetStatement`
        The statements of one report.

    Returns
    -------
    fired, unsure : `set` [`str`], `set` [`str`]
        Rule names with a warning or recommendation, and rule names with an
        ``insufficient_data`` statement.
    """
    fired: set[str] = set()
    unsure: set[str] = set()
    for statement in statements:
        kind = _status_text(statement.kind)
        if kind in FIRING_KINDS:
            fired.add(statement.rule)
        elif kind == "insufficient_data":
            unsure.add(statement.rule)
    return fired, unsure


def compare_target_pipelines(
    target_id: str,
    old_states: Mapping[str, OldPipelineState],
    statements: Iterable[Any],
    index: RuleIndex,
) -> list[Difference]:
    """List the differences between one target's rules and its stored flags.

    Parameters
    ----------
    target_id : `str`
        The target id.
    old_states : `dict` [`str`, `OldPipelineState`]
        The stored summaries, by pipeline.
    statements : iterable of `TargetStatement`
        The target report's statements.
    index : `RuleIndex`
        The rules by the metrics they read.

    Returns
    -------
    differences : `list` [`Difference`]
        Every disagreement, in pipeline order.
    """
    fired, unsure = fired_and_unsure_rules(statements)
    differences: list[Difference] = []
    accounted: set[str] = set()
    for pipeline, state in old_states.items():
        prefix = PIPELINE_METRIC_PREFIX[pipeline]
        pipeline_rules = {name for name, prefixes in index.pipelines_by_rule.items() if prefix in prefixes}
        accounted |= pipeline_rules
        failed_gate_details = set()
        # A rule that reads several gates fires on the ones that failed, and
        # its statement names only those. Its other gates are no disagreement.
        rules_with_failed_gate = {
            rule
            for name, (status, _detail) in state.gates.items()
            if status == "failed"
            for rule in index.rules_by_metric.get(f"{prefix}.gate_{name}", set())
        }
        for gate_name, (status, detail) in sorted(state.gates.items()):
            readers = index.rules_by_metric.get(f"{prefix}.gate_{gate_name}", set())
            if status == "failed":
                failed_gate_details.add(detail)
                if not readers:
                    differences.append(
                        Difference(target_id, pipeline, GATE_FAILED_NO_RULE, gate_name, detail)
                    )
                elif not readers & fired:
                    differences.append(
                        Difference(
                            target_id,
                            pipeline,
                            GATE_FAILED_RULE_QUIET,
                            gate_name,
                            f"rules {sorted(readers)} did not fire. {detail}".strip(),
                        )
                    )
            else:
                for rule_name in sorted((readers & fired) - rules_with_failed_gate):
                    differences.append(
                        Difference(
                            target_id,
                            pipeline,
                            RULE_FIRED_GATE_OK,
                            gate_name,
                            f"rule {rule_name} fired; gate {status}",
                        )
                    )
            if status in ("passed", "failed"):
                for rule_name in sorted(readers & unsure):
                    differences.append(
                        Difference(
                            target_id,
                            pipeline,
                            RULE_UNSURE_GATE_DECIDED,
                            gate_name,
                            f"rule {rule_name} lacked data; gate {status}",
                        )
                    )
        for reason in state.flag_reasons:
            if reason not in failed_gate_details:
                differences.append(
                    Difference(target_id, pipeline, FLAG_REASON_NOT_A_GATE, "flag_reasons", reason)
                )
        gate_rules = {
            rule for name in state.gates for rule in index.rules_by_metric.get(f"{prefix}.gate_{name}", set())
        }
        if state.flagged and not (pipeline_rules & fired):
            differences.append(
                Difference(
                    target_id,
                    pipeline,
                    FLAGGED_NO_RULE_FIRED,
                    "flagged",
                    "; ".join(state.flag_reasons) or "no reason stored",
                )
            )
        if not state.flagged:
            for rule_name in sorted((pipeline_rules - gate_rules) & fired):
                differences.append(
                    Difference(
                        target_id,
                        pipeline,
                        RULE_FIRED_NOT_FLAGGED,
                        rule_name,
                        "rule fired on a pipeline the stored summary did not flag",
                    )
                )
    for rule_name in sorted(fired - accounted):
        prefixes = sorted(index.pipelines_by_rule.get(rule_name, set())) or ["no metric"]
        differences.append(
            Difference(
                target_id,
                UNATTRIBUTED,
                RULE_NO_FLAG_COUNTERPART,
                rule_name,
                f"reads {', '.join(prefixes)}; astrometricslib stores no flag for it",
            )
        )
    return differences


def star_flags_from_numbers(spectroscopy: Any) -> dict[str, bool]:
    """Work out a star's old spectral flags from its stored numbers.

    Parameters
    ----------
    spectroscopy : `SpectroscopyResult`
        The star's spectrum result.

    Returns
    -------
    flags : `dict` [`str`, `bool`]
        Each old flag's name to whether its number crosses the limit. A number
        that is missing leaves its flag clear.
    """
    rms = getattr(spectroscopy, "self_determined_spectral_type_rms", None)
    class_gap = getattr(spectroscopy, "rms_gap_to_next_class", None)
    subtype_gap = getattr(spectroscopy, "rms_gap_to_second_best", None)
    poor_match_limit = resolve_parameter(POOR_MATCH_RMS_LIMIT).value
    ambiguous_gap_limit = resolve_parameter(AMBIGUOUS_RMS_GAP_LIMIT).value
    return {
        "is_poor_match": rms is not None and rms > poor_match_limit,
        "is_class_ambiguous": class_gap is not None and class_gap < ambiguous_gap_limit,
        "is_ambiguous": subtype_gap is not None and subtype_gap < ambiguous_gap_limit,
    }


def compare_star(
    target_id: str, star_id: str, spectroscopy: Any, statements: Iterable[Any]
) -> list[Difference]:
    """List the differences between a star's spectral flags and the star rules.

    Parameters
    ----------
    target_id : `str`
        The target id.
    star_id : `str`
        The star's id.
    spectroscopy : `SpectroscopyResult`
        The star's spectrum result, with its match distance and the gaps
        to the next match and the next class.
    statements : iterable of `TargetStatement`
        The star's statements from the ``"result"`` advisory.

    Returns
    -------
    differences : `list` [`Difference`]
        Every disagreement for this star.
    """
    fired, _ = fired_and_unsure_rules(statements)
    flags = star_flags_from_numbers(spectroscopy)
    differences = []
    for flag_name, rule_name in STAR_FLAG_RULES.items():
        rule_fired = rule_name in fired
        if flags[flag_name] and not rule_fired:
            differences.append(
                Difference(target_id, STAR_PIPELINE, STAR_FLAG_RULE_QUIET, flag_name, f"star {star_id}")
            )
        elif rule_fired and not flags[flag_name]:
            differences.append(
                Difference(target_id, STAR_PIPELINE, STAR_RULE_FIRED_FLAG_CLEAR, rule_name, f"star {star_id}")
            )
    return differences


@dataclass
class WarningRows:
    """The stored warning rows of one target, by pipeline prefix.

    Parameters
    ----------
    reasons : `dict` [`str`, `set` [`str`]]
        Metric prefix (``stacking``, ``photometry`` ...) to the reasons of
        the failed rows of that pipeline.
    without_job : `dict` [`str`, `int`]
        Metric prefix to how many failed rows have no job id.
    newest : `dict` [`str`, `datetime`]
        Metric prefix to the time of the newest row of any outcome.
    """

    reasons: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    without_job: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    newest: dict[str, datetime] = field(default_factory=dict)


@dataclass
class WarningCheckCounts:
    """How the flag reasons fared against the warning rows.

    Parameters
    ----------
    matched : `int`
        Flag reasons with a failed row of the same pipeline and sentence.
    old_data : `int`
        Unmatched reasons whose pipeline rows predate the warning rows.
    gaps : `int`
        Unmatched reasons whose rows are recent: a warning that would be lost.
    matched_without_job : `int`
        Matched reasons whose row has no job id (a row from a path with no
        job, or from before job ids were filled).
    """

    matched: int = 0
    old_data: int = 0
    gaps: int = 0
    matched_without_job: int = 0


def warning_rows_from_measurements(measurements: Iterable[Any]) -> WarningRows:
    """Collect the failed rows of one target, by pipeline prefix.

    Parameters
    ----------
    measurements : iterable of `QualityMeasurement`
        The target's stored rows.

    Returns
    -------
    rows : `WarningRows`
        The reasons of the failed rows, how many have no job id, and the
        newest row time, each by the first part of the metric name.
    """
    rows = WarningRows()
    for measurement in measurements:
        prefix = measurement.metric.split(".", 1)[0]
        newest = rows.newest.get(prefix)
        if newest is None or measurement.measured_at > newest:
            rows.newest[prefix] = measurement.measured_at
        if _status_text(measurement.check_outcome) == "failed":
            rows.reasons[prefix].add(measurement.reason)
            if measurement.job_id is None:
                rows.without_job[prefix] += 1
    return rows


def _reason_has_row(flag_reason: str, stored_reasons: Iterable[str]) -> bool:
    """Say whether a failed row carries a flag reason.

    A row written by the backfill script keeps the summary's sentence and adds
    a note after it ("Backfilled from the stored summary ..."). A gate that
    joins several sentences with "; " (the calibration metadata gate) or a
    notice that does (the flat calibration note) holds each of them. So a
    stored reason that contains the flag reason counts as the same sentence.

    Parameters
    ----------
    flag_reason : `str`
        The sentence from a summary's `flag_reasons`.
    stored_reasons : iterable of `str`
        The reasons of the failed rows of the pipeline.

    Returns
    -------
    found : `bool`
        `True` when a stored reason contains the flag reason.
    """
    return any(flag_reason in stored for stored in stored_reasons)


def compare_flag_reasons_to_warnings(
    target_id: str,
    old_states: Mapping[str, OldPipelineState],
    warning_rows: WarningRows,
    new_rows_since: datetime,
) -> tuple[list[Difference], WarningCheckCounts]:
    """Check that every stored flag reason is also a warning row.

    Parameters
    ----------
    target_id : `str`
        The target id.
    old_states : `dict` [`str`, `OldPipelineState`]
        The stored summaries, by pipeline.
    warning_rows : `WarningRows`
        The target's failed rows.
    new_rows_since : `datetime`
        Rows older than this were stored before the notice rows existed.

    Returns
    -------
    differences, counts : `list` [`Difference`], `WarningCheckCounts`
        One difference for each flag reason with no matching row, labelled
        old data or no warning row, and the counts for the report.
    """
    differences: list[Difference] = []
    counts = WarningCheckCounts()
    for pipeline, state in old_states.items():
        prefix = PIPELINE_METRIC_PREFIX[pipeline]
        for reason in state.flag_reasons:
            if _reason_has_row(reason, warning_rows.reasons.get(prefix, set())):
                counts.matched += 1
                if warning_rows.without_job.get(prefix, 0):
                    counts.matched_without_job += 1
                continue
            newest = warning_rows.newest.get(prefix)
            if newest is None or newest < new_rows_since:
                counts.old_data += 1
                kind = FLAG_REASON_OLD_DATA
                detail = f"{reason} (newest {prefix} row: {newest.isoformat() if newest else 'none'})"
            else:
                counts.gaps += 1
                kind = FLAG_REASON_NO_WARNING_ROW
                detail = reason
            differences.append(Difference(target_id, pipeline, kind, "flag_reasons", detail))
    return differences, counts


def gates_without_rule(gate_metric_names: Iterable[str], index: RuleIndex) -> list[str]:
    """List the declared gate metrics that no rule reads.

    Parameters
    ----------
    gate_metric_names : iterable of `str`
        Registered metric names that hold a ``.gate_``.
    index : `RuleIndex`
        The rules by the metrics they read.

    Returns
    -------
    names : `list` [`str`]
        The gate metric names no rule requires, sorted.
    """
    return sorted(name for name in set(gate_metric_names) if name not in index.rules_by_metric)


def build_report(
    differences: list[Difference],
    targets_checked: int,
    stars_checked: int,
    unruled_gates: list[str],
    gate_counts: Mapping[str, Mapping[str, int]],
    warning_counts: WarningCheckCounts | None = None,
    new_rows_since: datetime = NEW_ROWS_SINCE,
) -> str:
    """Write the Markdown report.

    Parameters
    ----------
    differences : `list` [`Difference`]
        Every difference found.
    targets_checked, stars_checked : `int`
        How many targets and stars were compared.
    unruled_gates : `list` [`str`]
        Registered gate metrics that no rule reads.
    gate_counts : `dict` [`str`, `dict` [`str`, `int`]]
        For each gate metric seen in stored summaries, how many times it was
        ``passed``, ``failed`` and ``not_checked``.
    warning_counts : `WarningCheckCounts`, optional
        The result of the warnings check. Left out, the section is skipped.
    new_rows_since : `datetime`, optional
        The date that separates old data from new rows.

    Returns
    -------
    text : `str`
        The report.
    """
    lines = [
        "# Shadow comparison: wayfindinglib rules against astrometricslib flags",
        "",
        f"Targets compared: {targets_checked}. Stars compared (spectra): {stars_checked}. "
        f"Differences: {len(differences)}.",
        "",
        "Every difference must be marked as a bug fixed or a change approved before a reader switches.",
        "",
        "## Differences by pipeline and kind",
        "",
        "| Pipeline | Kind | Differences | Targets |",
        "| :--- | :--- | ---: | ---: |",
    ]
    grouped: dict[tuple[str, str], list[Difference]] = defaultdict(list)
    for difference in differences:
        grouped[difference.pipeline, difference.kind].append(difference)
    for (pipeline, kind), items in sorted(
        grouped.items(), key=lambda pair: (pair[0][0], DIFFERENCE_KIND_ORDER.index(pair[0][1]))
    ):
        lines.append(f"| {pipeline} | {kind} | {len(items)} | {len({item.target for item in items})} |")
    lines += [
        "",
        "## Largest kinds of difference, by item",
        "",
        "| Pipeline | Kind | Item | Count |",
        "| :--- | :--- | :--- | ---: |",
    ]
    by_item: dict[tuple[str, str, str], int] = defaultdict(int)
    for difference in differences:
        by_item[difference.pipeline, difference.kind, difference.item] += 1
    for (pipeline, kind, item), count in sorted(by_item.items(), key=lambda pair: (-pair[1], pair[0])):
        lines.append(f"| {pipeline} | {kind} | {item} | {count} |")
    if warning_counts is not None:
        total = warning_counts.matched + warning_counts.old_data + warning_counts.gaps
        lines += [
            "",
            "## Flag reasons against job warnings",
            "",
            "Each stored flag reason must also be a warning row (a failed check in the measurement "
            'table), so `Jobs.query(detail="warnings")` can list it.',
            "",
            "| Result | Flag reasons |",
            "| :--- | ---: |",
            f"| Total | {total} |",
            f"| Has a matching warning row | {warning_counts.matched} |",
            f"| No row, and the pipeline's rows are older than {new_rows_since.date().isoformat()} "
            f"(old data, written before the notice rows existed) | {warning_counts.old_data} |",
            f"| No row, and the rows are recent (a warning that would be lost) | {warning_counts.gaps} |",
            f"| Matched, but some failed rows of the pipeline have no job id | "
            f"{warning_counts.matched_without_job} |",
            "",
            "Old data is not a defect of the code: it is stored data that a restack replaces. "
            "Only the recent-rows line counts against phase 3.",
        ]
    lines += ["", "## Gates with no matching rule", ""]
    if unruled_gates:
        lines += [
            "| Gate metric | Passed | Failed | Not checked |",
            "| :--- | ---: | ---: | ---: |",
        ]
        for name in unruled_gates:
            counts = gate_counts.get(name, {})
            lines.append(
                f"| {name} | {counts.get('passed', 0)} | {counts.get('failed', 0)} | "
                f"{counts.get('not_checked', 0)} |"
            )
    else:
        lines.append("Every registered gate is read by at least one rule.")
    lines += ["", "## Every difference, by target", ""]
    for target in sorted({difference.target for difference in differences}):
        lines.append(f"### {target}")
        lines.append("")
        for difference in sorted(
            (item for item in differences if item.target == target),
            key=lambda item: (item.pipeline, DIFFERENCE_KIND_ORDER.index(item.kind), item.item),
        ):
            lines.append(
                f"- {difference.pipeline} / {difference.kind} / {difference.item}: {difference.detail}"
            )
        lines.append("")
    return "\n".join(lines) + "\n"


def run_comparison(
    wayfinder: Any,
    only_targets: list[str] | None = None,
    new_rows_since: datetime = NEW_ROWS_SINCE,
    stored_summaries: Mapping[str, StoredFlags] | None = None,
) -> tuple[str, list[Difference]]:
    """Compare every target and return the report text.

    Reads the library through the public calls and stores nothing.

    Parameters
    ----------
    wayfinder : `Wayfinder`
        The library handle.
    only_targets : `list` [`str`], optional
        Limit the run to these target ids.
    new_rows_since : `datetime`, optional
        Rows older than this predate the notice rows (see `NEW_ROWS_SINCE`).
    stored_summaries : `dict`, optional
        Every target's raw stored summaries (see `read_stored_summaries`),
        which hold the removed ``flagged`` and ``flagReasons``. Without them,
        each flag is worked out from the gates.

    Returns
    -------
    text, differences : `str`, `list` [`Difference`]
        The report and the differences it lists.
    """
    from wayfindinglib.analytics.result_quality.all_rules import ALL_RULES

    index = build_rule_index(ALL_RULES)
    astrometrics = wayfinder.astrometrics
    registered = [spec.name for spec in astrometrics.quality.records.get_metrics() if ".gate_" in spec.name]
    unruled = gates_without_rule(registered, index)
    differences: list[Difference] = []
    gate_counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    targets_checked = 0
    stars_checked = 0
    warning_counts = WarningCheckCounts()
    for target in astrometrics.targets.query(include_empty=True).items:
        if only_targets and target.id not in only_targets:
            continue
        targets_checked += 1
        old_states = old_states_from_target(target, (stored_summaries or {}).get(target.id))
        for pipeline, state in old_states.items():
            for gate_name, (status, _detail) in state.gates.items():
                gate_counts[f"{PIPELINE_METRIC_PREFIX[pipeline]}.gate_{gate_name}"][status] += 1
        try:
            rows = astrometrics.quality.records.query(target=target, latest_only=True)
            reason_differences, counts = compare_flag_reasons_to_warnings(
                target.id, old_states, warning_rows_from_measurements(rows), new_rows_since
            )
            differences += reason_differences
            warning_counts.matched += counts.matched
            warning_counts.old_data += counts.old_data
            warning_counts.gaps += counts.gaps
            warning_counts.matched_without_job += counts.matched_without_job
        except Exception as error:  # ruff: ignore[blind-except] - one bad target must not stop the run
            differences.append(
                Difference(target.id, UNATTRIBUTED, COULD_NOT_JUDGE, repr(error)[:120], "warning rows")
            )
        try:
            report = wayfinder.review.targets.get_report(target)
            differences += compare_target_pipelines(target.id, old_states, report.statements, index)
        except Exception as error:  # ruff: ignore[blind-except] - one bad target must not stop the run
            differences.append(
                Difference(target.id, UNATTRIBUTED, COULD_NOT_JUDGE, repr(error)[:120], "quality report")
            )
        stars_checked += _compare_target_stars(wayfinder, target, differences)
    text = build_report(
        differences, targets_checked, stars_checked, unruled, gate_counts, warning_counts, new_rows_since
    )
    return text, differences


def _compare_target_stars(wayfinder: Any, target: Any, differences: list[Difference]) -> int:
    """Compare the spectra of one target's stars and add the differences.

    Parameters
    ----------
    wayfinder : `Wayfinder`
        The library handle.
    target : `Target`
        The target.
    differences : `list` [`Difference`]
        Appended to.

    Returns
    -------
    count : `int`
        How many stars with a spectrum were compared.
    """
    count = 0
    for star in wayfinder.astrometrics.stars.query(target=target, include=["light_curves"]):
        spectroscopy = star.spectroscopy
        if spectroscopy is None or not spectroscopy.intensities:
            continue
        count += 1
        try:
            statements = wayfinder.review.targets.get_result(star, target=target)
            differences += compare_star(target.id, star.id, spectroscopy, statements)
        except Exception as error:  # ruff: ignore[blind-except] - one bad star must not stop the run
            differences.append(
                Difference(target.id, STAR_PIPELINE, COULD_NOT_JUDGE, repr(error)[:120], f"star {star.id}")
            )
    return count


def _build_argument_parser() -> argparse.ArgumentParser:
    """Build the command-line parser.

    Returns
    -------
    parser : `argparse.ArgumentParser`
        Parser with ``--report`` and ``--target``.
    """
    parser = argparse.ArgumentParser(
        prog="shadow_compare_verdicts",
        description="Compare wayfindinglib rules with astrometricslib flags. Writes only the report.",
    )
    parser.add_argument("--report", required=True, type=Path, help="Markdown report file to write.")
    parser.add_argument("--target", action="append", help="Limit to this target id (repeatable).")
    parser.add_argument(
        "--new-rows-since",
        type=datetime.fromisoformat,
        default=NEW_ROWS_SINCE,
        help="ISO date with time zone. Pipeline rows older than this are old data (default: %(default)s).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the comparison and write the report.

    Parameters
    ----------
    argv : `list` [`str`], optional
        Arguments; defaults to the command line.

    Returns
    -------
    status : `int`
        0 on success.
    """
    arguments = _build_argument_parser().parse_args(argv)
    from wayfindinglib import Wayfinder

    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    wayfinder = Wayfinder()
    database = os.path.join(str(wayfinder.astrometrics.config.get_library_path()), "astrometrics.db")
    text, differences = run_comparison(
        wayfinder, arguments.target, arguments.new_rows_since, read_stored_summaries(database)
    )
    arguments.report.write_text(text, encoding="utf-8")
    print(f"Wrote {arguments.report}: {len(differences)} differences.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
