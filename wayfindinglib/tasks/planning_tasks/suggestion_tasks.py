"""Purpose: The steps of the suggestion refresh.

Description: `record_suggestions` (`suggestion_refresh`) keeps the library's
suggested observations up to date. It hands the work to the functions here.
They do four jobs:

* Read the statements of a target's quality report (`read_rule_statements`)
  and turn the ones whose rule asks for frames into suggested rows.
* Create, update or delete the one suggestion of a target
  (`refresh_rule_suggestion`), only while the target has not reached its goal
  (its chosen depth level, or the default noise goal when it has no depth
  goal), and never because data is missing. A new one is made only for a
  target near the top of tonight's ranking (`top_target_ids`).
* Turn tonight's ranking into suggestions with no rows, and remove the ones
  that fell out of the top few or whose night ended
  (`refresh_ranking_suggestions`).
* Collect the checklist items that calibration statements ask for
  (`checklist_items_from`).

Every write checks that the suggestion is still one, at the revision that was
read, so a user edit made at the same time is never overwritten. A lost race
raises `ConflictError` and the caller reads again. Every change is also
written to the suggestion log, with the evidence row ids and the numbers that
mattered.

Skipped suggestions: a source key held by a planned observation is not
suggested again. A complete observation holds its key only until the target's
stack is made again after its last frame; a newer stack is new evidence.
"""

import logging
import uuid
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from astrometricslib.exceptions import ConflictError
from wayfindinglib.analytics.package_suggestions import (
    STOP_RULES,
    TargetNoise,
    evidence_fingerprint,
    package_fingerprint,
    ranking_fingerprint,
    ranking_source_key,
    row_source_key,
)
from wayfindinglib.analytics.result_quality.noise_forecast import BEST_CASE_TEXT
from wayfindinglib.drivers.butler import DiskButler, PlanRecords
from wayfindinglib.models.planning.observation import ExposureRequest, ObservationPlan
from wayfindinglib.models.planning.observation_package import ChecklistItem
from wayfindinglib.models.planning.stored_plan import StoredObservation, SuggestionRecord
from wayfindinglib.models.planning.suggestion_log import (
    ObservationChange,
    SuggestionEvent,
    SuggestionLogEntry,
)
from wayfindinglib.models.planning.tonight_ranking import (
    CandidateStatus,
    RankedCandidate,
    RankedList,
    TonightRanking,
)
from wayfindinglib.models.quality.rule import QualityRule
from wayfindinglib.models.quality.statements import Confidence, StatementKind, TargetStatement

logger = logging.getLogger(__name__)

_CONFIDENCE_ORDER = (Confidence.MEASURED, Confidence.PARTLY_MEASURED, Confidence.DESIGN_ESTIMATE)
"""From the best backed to the least."""


@dataclass
class RuleRow:
    """One suggested exposure row made from one statement.

    Parameters
    ----------
    key : `str`
        The row's source key (rule, target, capture setting).
    request : `ExposureRequest`
        The row, with its source key, reason and fingerprint filled in.
    fingerprint : `str`
        The row's evidence fingerprint.
    rule_name : `str`
        The rule that made it.
    confidence : `Confidence`
        How well that rule is backed.
    evidence_row_ids : `list` [`int`]
        The stored measurement rows the statement cites.
    """

    key: str
    request: ExposureRequest
    fingerprint: str
    rule_name: str
    confidence: Confidence
    evidence_row_ids: list[int] = field(default_factory=list)


@dataclass
class RuleReading:
    """What a target's statements say about suggested rows.

    Parameters
    ----------
    rows : `list` [`RuleRow`]
        The rows the package-row rules ask for.
    stopped : `bool`
        `True` when a stop rule says more frames will not help.
    missing : `bool`
        `True` when a package-row rule could not speak (missing data), so
        nothing may be deleted because of it.
    checklist : `list` [`TargetStatement`]
        Statements whose rule makes a checklist item.
    """

    rows: list[RuleRow] = field(default_factory=list)
    stopped: bool = False
    missing: bool = False
    checklist: list[TargetStatement] = field(default_factory=list)


class ObservationWriter:
    """Writes suggestions with revision checks; keeps the log and change list.

    Parameters
    ----------
    butler : `DiskButler`
        The storage.
    now : `datetime`
        The time stamped on every write and log line.
    change : `ObservationChange`
        The result the refresh builds. Ids are added as writes succeed.
    """

    def __init__(self, butler: DiskButler, now: datetime, change: ObservationChange) -> None:
        self.butler = butler
        self.now = now
        self.change = change

    def log(
        self,
        event: SuggestionEvent,
        observation: StoredObservation,
        *,
        rule_name: str = "",
        source_key: str = "",
        cause: str = "",
        evidence_row_ids: Iterable[int] = (),
        values: Mapping[str, float | str | None] | None = None,
    ) -> None:
        """Add one line to the suggestion lifecycle log.

        Parameters
        ----------
        event : `SuggestionEvent`
            What happened.
        observation : `StoredObservation`
            The observation it happened to.
        rule_name : `str`, optional
            The rule behind it. Taken from the suggestion when empty.
        source_key : `str`, optional
            The row key, when the event is about one row.
        cause : `str`, optional
            Why it happened.
        evidence_row_ids : `Iterable` [`int`], optional
            The stored measurement rows behind it.
        values : `Mapping`, optional
            The numbers that mattered.
        """
        if not rule_name and observation.suggestion is not None:
            rule_name = observation.suggestion.rule_name
        entry = SuggestionLogEntry(
            time=self.now,
            event=event,
            observation_id=observation.id,
            target_id=observation.target_id,
            rule_name=rule_name,
            source_key=source_key,
            cause=cause,
            evidence_row_ids=sorted({int(row_id) for row_id in evidence_row_ids}),
            values=dict(values or {}),
        )
        self.butler.put(entry, "package_suggestion_event", {"id": entry.id})

    def create(self, observation: StoredObservation, **log_fields: Any) -> None:
        """Store a new suggestion and log it.

        Parameters
        ----------
        observation : `StoredObservation`
            The new suggestion.
        **log_fields : `Any`
            Passed to `log`.
        """

        def add(records: PlanRecords) -> None:
            """Add the suggestion."""
            records.observations[observation.id] = observation

        self.butler.change_plan(add)
        self.change.added.append(observation.id)
        self.log(SuggestionEvent.CREATED, observation, **log_fields)

    @staticmethod
    def _check_unchanged(records: PlanRecords, observation: StoredObservation, loaded_revision: int) -> None:
        """Refuse a write over a suggestion that changed since it was read.

        Parameters
        ----------
        records : `PlanRecords`
            The stored records.
        observation : `StoredObservation`
            The suggestion.
        loaded_revision : `int`
            The revision it was read at.

        Raises
        ------
        ConflictError
            If it was edited, accepted or removed meanwhile.
        """
        stored = records.observations.get(observation.id)
        if stored is None or stored.revision != loaded_revision or stored.state == "planned":
            raise ConflictError(
                "The suggestion changed while the suggestions were refreshed.",
                details={"observation_id": observation.id, "expected_revision": loaded_revision},
            )

    def update(self, observation: StoredObservation, loaded_revision: int, **log_fields: Any) -> None:
        """Store a changed suggestion if nobody changed it since it was read.

        Parameters
        ----------
        observation : `StoredObservation`
            The changed suggestion.
        loaded_revision : `int`
            The revision it was read at.
        **log_fields : `Any`
            Passed to `log`.

        Notes
        -----
        Raises `ConflictError` if it was edited, accepted or removed.
        """

        def replace(records: PlanRecords) -> None:
            """Replace the stored suggestion."""
            self._check_unchanged(records, observation, loaded_revision)
            observation.revision = loaded_revision + 1
            records.observations[observation.id] = observation

        self.butler.change_plan(replace)
        self.log(SuggestionEvent.UPDATED, observation, **log_fields)

    def delete(self, observation: StoredObservation, cause: str, **log_fields: Any) -> None:
        """Delete a suggestion if nobody changed it since it was read.

        Parameters
        ----------
        observation : `StoredObservation`
            The suggestion as read.
        cause : `str`
            Why it is deleted, for the log.
        **log_fields : `Any`
            Passed to `log`.

        Notes
        -----
        Raises `ConflictError` if it was edited, accepted or removed.
        """

        def remove(records: PlanRecords) -> None:
            """Take the suggestion out."""
            self._check_unchanged(records, observation, observation.revision)
            del records.observations[observation.id]

        self.butler.change_plan(remove)
        self.change.deleted.append(observation.id)
        self.log(SuggestionEvent.DELETED, observation, cause=cause, **log_fields)


def read_rule_statements(
    target_id: str,
    statements: Iterable[TargetStatement],
    rules: Mapping[str, QualityRule],
    make_request: Callable[[TargetStatement], ExposureRequest | None],
) -> RuleReading:
    """Sort a target's statements by what their rules make of them.

    Parameters
    ----------
    target_id : `str`
        The target.
    statements : `Iterable` [`TargetStatement`]
        The statements of the target's quality report.
    rules : `Mapping` [`str`, `QualityRule`]
        Every rule by name. A rule's `produces` says what its action becomes.
    make_request : `Callable`
        `exposure_request_from_statement`: turns a recommendation into an
        exposure row, or `None` when it cannot.

    Returns
    -------
    reading : `RuleReading`
        The rows, whether a stop rule spoke, whether data was missing and
        the checklist statements.
    """
    reading = RuleReading()
    seen: set[str] = set()
    for statement in statements:
        rule = rules.get(statement.rule)
        produces = getattr(rule, "produces", "none")
        if statement.rule in STOP_RULES and statement.kind == StatementKind.WARNING:
            reading.stopped = True
        elif produces == "checklist_item" and statement.kind in (
            StatementKind.WARNING,
            StatementKind.RECOMMENDATION,
        ):
            reading.checklist.append(statement)
        elif produces == "package_row" and statement.kind == StatementKind.INSUFFICIENT_DATA:
            reading.missing = True
        elif produces == "package_row" and statement.kind == StatementKind.RECOMMENDATION:
            request = make_request(statement)
            if request is None:
                reading.missing = True
                continue
            key = row_source_key(statement.rule, target_id, statement.capture_setting)
            if key in seen:
                continue
            seen.add(key)
            fingerprint = evidence_fingerprint(
                rule, statement.rule, statement.kind.value, statement.proposed_action
            )
            reading.rows.append(
                RuleRow(
                    key=key,
                    request=request.model_copy(
                        update={
                            "source_key": key,
                            "reason": statement.plain_message or statement.message,
                            "evidence_fingerprint": fingerprint,
                        }
                    ),
                    fingerprint=fingerprint,
                    rule_name=statement.rule,
                    confidence=statement.confidence,
                    evidence_row_ids=[
                        reference.row_id for reference in statement.evidence if reference.row_id is not None
                    ],
                )
            )
    return reading


def checklist_items_from(statements: Iterable[TargetStatement]) -> list[ChecklistItem]:
    """Make checklist items from the statements of calibration rules.

    Parameters
    ----------
    statements : `Iterable` [`TargetStatement`]
        Statements whose rule makes a checklist item.

    Returns
    -------
    items : `list` [`ChecklistItem`]
        One item for each distinct rule and capture setting.
    """
    items: list[ChecklistItem] = []
    keys: set[tuple[str, Any]] = set()
    for statement in statements:
        key = (statement.rule, statement.capture_setting)
        if key in keys:
            continue
        keys.add(key)
        items.append(
            ChecklistItem(
                rule=statement.rule,
                capture_setting=statement.capture_setting,
                label=statement.plain_message or statement.message,
            )
        )
    return items


def held_source_keys(
    observations: Iterable[StoredObservation],
    completed_at: Callable[[StoredObservation], datetime | None],
    noise_measured_at: Callable[[str], datetime | None],
) -> set[str]:
    """Collect the source keys the refresh must not suggest again.

    A key is held by a planned observation, and by a complete one until the
    target's stack was made again after its last frame.

    Parameters
    ----------
    observations : `Iterable` [`StoredObservation`]
        Every observation.
    completed_at : `Callable`
        Gives the end of the last frame of a complete observation, or `None`
        for one that is not complete.
    noise_measured_at : `Callable`
        Gives the time of a target's newest stack noise row, or `None`.

    Returns
    -------
    keys : `set` [`str`]
        The held keys. An accepted ranking suggestion holds its own key.
    """
    keys: set[str] = set()
    for observation in observations:
        if observation.state != "planned":
            continue
        held = {row.source_key for row in observation.plan.exposures if row.source_key}
        if observation.suggestion is not None and observation.suggestion.source_key:
            held.add(observation.suggestion.source_key)
        if not held:
            continue
        completed = completed_at(observation)
        measured = None if completed is None else noise_measured_at(observation.target_id)
        if completed is not None and measured is not None and measured > completed:
            continue
        keys.update(held)
    return keys


def _weakest(confidences: Iterable[Confidence]) -> Confidence:
    """Pick the least backed of some confidences.

    Parameters
    ----------
    confidences : `Iterable` [`Confidence`]
        The confidences.

    Returns
    -------
    weakest : `Confidence`
        The weakest one, or `DESIGN_ESTIMATE` when there are none.
    """
    found = list(confidences)
    if not found:
        return Confidence.DESIGN_ESTIMATE
    return max(found, key=_CONFIDENCE_ORDER.index)


def _rule_suggestion_of(
    observations: Iterable[StoredObservation], target_id: str
) -> tuple[StoredObservation | None, list[StoredObservation]]:
    """Find a target's one suggestion of rule rows, and any extra ones.

    Parameters
    ----------
    observations : `Iterable` [`StoredObservation`]
        Every observation.
    target_id : `str`
        The target.

    Returns
    -------
    keeper, extras : `StoredObservation` or `None`, `list`
        The target's newest one, and the older ones.
    """
    found = sorted(
        (
            observation
            for observation in observations
            if observation.target_id == target_id
            and observation.state != "planned"
            and observation.suggestion is not None
            and observation.suggestion.source_kind == "rule"
        ),
        key=lambda observation: observation.created_at,
        reverse=True,
    )
    return (found[0] if found else None), found[1:]


def refresh_rule_suggestion(
    writer: ObservationWriter,
    observations: list[StoredObservation],
    target_id: str,
    reading: RuleReading,
    noise: TargetNoise | None,
    noise_goal: float,
    held_keys: Collection[str],
    *,
    may_create: bool,
    depth_goal_met: bool | None = None,
) -> None:
    """Create, update or delete a target's suggestion of rule rows.

    A suggestion for more frames stands only while the target's goal is not
    met. When the target has a depth goal (`depth_goal_met` is not ``None``),
    its chosen depth level is the goal. Otherwise the goal is the
    noise at or below `noise_goal`. It is deleted only when the rules say
    frames are no longer needed (the goal is met, or a stop rule spoke).
    A target with no noise reading, or whose rules lacked data, changes
    nothing: missing data never deletes a suggestion.

    Parameters
    ----------
    writer : `ObservationWriter`
        Writes with revision checks and logs.
    observations : `list` [`StoredObservation`]
        Every observation, as read for this refresh.
    target_id : `str`
        The target.
    reading : `RuleReading`
        What the target's statements ask for.
    noise : `TargetNoise` or `None`
        The target's noise, or `None` when unknown.
    noise_goal : `float`
        The default noise goal.
    held_keys : `Collection` [`str`]
        Source keys held by a planned or complete observation. They are not
        suggested.
    may_create : `bool`
        Whether a new suggestion may be made. An existing one is brought up
        to date either way.
    depth_goal_met : `bool` or `None`, optional
        Whether the target's image has reached its chosen depth level. ``None``
        when the target has no depth kind or no measured depth; the noise goal
        then decides.
    """
    keeper, extras = _rule_suggestion_of(observations, target_id)
    values: dict[str, float | str | None] = {
        "noise": None if noise is None else noise.value,
        "noise_goal": noise_goal,
    }
    noise_rows = [] if noise is None or noise.row_id is None else [noise.row_id]
    for extra in extras:
        writer.delete(extra, "a target has one suggestion", values=values)
    if depth_goal_met is not None:
        goal_met = depth_goal_met
        goal_cause = "the depth goal is met"
    else:
        goal_met = noise is not None and noise.value <= noise_goal
        goal_cause = "the noise goal is met"
    if reading.stopped or goal_met:
        if keeper is not None:
            cause = "a rule says more frames will not help" if reading.stopped else goal_cause
            writer.delete(keeper, cause, evidence_row_ids=noise_rows, values=values)
        return
    if noise is None or not reading.rows:
        # No noise reading, or the rules said nothing this time (missing
        # data): leave the suggestion as it is.
        return
    desired = [row for row in reading.rows if row.key not in held_keys]
    all_fingerprint = package_fingerprint(row.fingerprint for row in desired)
    if keeper is None:
        if not desired or not may_create:
            return
        _create_rule_suggestion(writer, target_id, desired, all_fingerprint, noise_rows, values)
        return
    _update_rule_suggestion(writer, keeper, reading, desired, held_keys, all_fingerprint, noise_rows, values)


def _create_rule_suggestion(
    writer: ObservationWriter,
    target_id: str,
    rows: list[RuleRow],
    fingerprint: str,
    noise_rows: list[int],
    values: dict[str, float | str | None],
) -> None:
    """Create a target's suggestion from its rows.

    Parameters
    ----------
    writer : `ObservationWriter`
        The writer.
    target_id : `str`
        The target.
    rows : `list` [`RuleRow`]
        The rows, none of them held.
    fingerprint : `str`
        The observation's evidence fingerprint.
    noise_rows : `list` [`int`]
        The noise row id, for the log.
    values : `dict`
        The numbers for the log.
    """
    suggestion = SuggestionRecord(
        source_kind="rule",
        rule_name=", ".join(sorted({row.rule_name for row in rows})),
        source_key=f"rules|{target_id}",
        reason=rows[0].request.reason,
        confidence=_weakest(row.confidence for row in rows).value,
        evidence_fingerprint=fingerprint,
        updated_at=writer.now,
    )
    observation = StoredObservation(
        id=str(uuid.uuid4()),
        target_id=target_id,
        state="suggested",
        plan=ObservationPlan(exposures=[row.request for row in rows]),
        suggestion=suggestion,
        created_at=writer.now,
    )
    writer.create(
        observation,
        source_key=suggestion.source_key,
        evidence_row_ids=[*noise_rows, *(row_id for row in rows for row_id in row.evidence_row_ids)],
        values={
            **values,
            "frame_count": float(sum(row.request.count for row in rows)),
            "rows": float(len(rows)),
        },
    )


def _update_rule_suggestion(
    writer: ObservationWriter,
    observation: StoredObservation,
    reading: RuleReading,
    desired: list[RuleRow],
    held_keys: Collection[str],
    fingerprint: str,
    noise_rows: list[int],
    values: dict[str, float | str | None],
) -> None:
    """Bring a suggestion of rule rows in line with the rules.

    Parameters
    ----------
    writer : `ObservationWriter`
        The writer.
    observation : `StoredObservation`
        The observation as read.
    reading : `RuleReading`
        What the statements ask for.
    desired : `list` [`RuleRow`]
        The rows the rules ask for that no planned observation holds.
    held_keys : `Collection` [`str`]
        Held source keys.
    fingerprint : `str`
        The new evidence fingerprint of the observation.
    noise_rows : `list` [`int`]
        The noise row id, for the log.
    values : `dict`
        The numbers for the log.
    """
    suggestion = observation.suggestion
    if suggestion is None:
        return
    loaded_revision = observation.revision
    before = observation.model_dump(mode="json")
    rows = {row.source_key or str(index): row for index, row in enumerate(observation.plan.exposures)}
    for desired_row in desired:
        existing = rows.get(desired_row.key)
        if existing is None or existing.evidence_fingerprint != desired_row.fingerprint:
            rows[desired_row.key] = desired_row.request
    if reading.rows:
        # The rules spoke, so a row they no longer ask for (or that a planned
        # observation now holds) goes. When they were silent, rows stay.
        wanted = {row.key for row in desired}
        rows = {key: row for key, row in rows.items() if key in wanted}
    observation.plan.exposures = list(rows.values())
    if observation.state == "dismissed" and suggestion.evidence_fingerprint != fingerprint:
        # New evidence brings a dismissed suggestion back.
        observation.state = "suggested"
    suggestion.evidence_fingerprint = fingerprint
    if observation.plan.exposures:
        suggestion.reason = observation.plan.exposures[0].reason
    if not observation.plan.exposures:
        writer.delete(observation, "no rows are left", evidence_row_ids=noise_rows, values=values)
        return
    suggestion.rule_name = ", ".join(sorted({row.rule_name for row in desired})) or suggestion.rule_name
    suggestion.confidence = (
        _weakest(row.confidence for row in desired).value if desired else suggestion.confidence
    )
    if observation.model_dump(mode="json") == before:
        return
    suggestion.updated_at = writer.now
    writer.update(
        observation,
        loaded_revision,
        source_key=suggestion.source_key,
        evidence_row_ids=[*noise_rows, *(row_id for row in desired for row_id in row.evidence_row_ids)],
        values={
            **values,
            "frame_count": float(sum(row.count for row in observation.plan.exposures)),
            "rows": float(len(observation.plan.exposures)),
        },
    )
    writer.change.updated.append(observation.id)


def top_candidates(ranked_list: RankedList, count: int) -> list[RankedCandidate]:
    """Pick the best ranked targets of one list.

    Parameters
    ----------
    ranked_list : `RankedList`
        The list.
    count : `int`
        How many to pick at most.

    Returns
    -------
    candidates : `list` [`RankedCandidate`]
        The first ones. A target that more time barely helps is not picked.
    """
    return [
        candidate
        for candidate in sorted(ranked_list.candidates, key=lambda item: item.rank or 10**9)
        if candidate.status == CandidateStatus.RANKED and candidate.rank is not None
    ][:count]


def top_target_ids(
    ranking: TonightRanking | None, observations: Iterable[StoredObservation], night_id: str, per_use: int
) -> set[str]:
    """Name the targets that gain most from more frames tonight.

    Parameters
    ----------
    ranking : `TonightRanking` or `None`
        Tonight's ranking. With ``None``, the targets that an earlier ranking
        of tonight suggested are named.
    observations : `Iterable` [`StoredObservation`]
        Every observation.
    night_id : `str`
        The current observing night.
    per_use : `int`
        How many targets of each use to name.

    Returns
    -------
    target_ids : `set` [`str`]
        The targets.
    """
    if ranking is not None:
        return {
            candidate.target_id
            for ranked_list in ranking.lists
            for candidate in top_candidates(ranked_list, per_use)
        }
    return {
        observation.target_id
        for observation in observations
        if observation.suggestion is not None
        and observation.suggestion.source_kind == "ranking"
        and observation.suggestion.observing_night_id == night_id
    }


def refresh_ranking_suggestions(
    writer: ObservationWriter,
    observations: list[StoredObservation],
    ranking: TonightRanking | None,
    night_id: str,
    per_use: int,
    held_keys: Collection[str],
    tonight_target_ids: Collection[str],
) -> None:
    """Make tonight's ranking into suggestions and remove stale ones.

    The top `per_use` ranked targets of each use get a suggestion with no
    rows, labeled as a design estimate, tied to tonight. The order is the
    ranking's. A gain that is only the best case says so. A suggestion whose
    night has ended is deleted. When the ranking is known and a suggestion of
    tonight fell out of the top, it is deleted. When the ranking could not be
    made (`ranking` is `None`), nothing but the expiry changes.

    Parameters
    ----------
    writer : `ObservationWriter`
        The writer.
    observations : `list` [`StoredObservation`]
        Every observation, as read.
    ranking : `TonightRanking` or `None`
        Tonight's ranking, or `None` when it could not be made.
    night_id : `str`
        The current observing night.
    per_use : `int`
        How many targets of each use to suggest.
    held_keys : `Collection` [`str`]
        Source keys held by a planned or complete observation.
    tonight_target_ids : `Collection` [`str`]
        Targets already in tonight's package. They are not suggested.
    """
    existing = {
        observation.suggestion.source_key: observation
        for observation in observations
        if observation.state != "planned"
        and observation.suggestion is not None
        and observation.suggestion.source_kind == "ranking"
    }
    for key, observation in list(existing.items()):
        suggestion = observation.suggestion
        if suggestion is not None and (suggestion.observing_night_id or night_id) < night_id:
            writer.delete(observation, "the night ended")
            del existing[key]
    if ranking is None:
        return
    wanted: dict[str, tuple[str, str, str]] = {}
    for ranked_list in ranking.lists:
        for candidate in top_candidates(ranked_list, per_use):
            key = ranking_source_key(candidate.target_id, ranked_list.use.value, night_id)
            if key in held_keys or candidate.target_id in tonight_target_ids:
                continue
            gain = candidate.gain_per_hour_fraction
            reason = f"Ranked number {candidate.rank} for {ranked_list.use.value} tonight." + (
                f" One more hour is expected to cut its noise by roughly {gain * 100:.0f}%."
                if gain is not None
                else ""
            )
            if candidate.best_case:
                reason += f" {BEST_CASE_TEXT}"
            wanted[key] = (candidate.target_id, ranked_list.use.value, reason)
            _store_ranking_suggestion(
                writer, existing.get(key), key, candidate, ranked_list.use.value, night_id, reason
            )
    for key, observation in existing.items():
        if key not in wanted and (observation.suggestion.observing_night_id or night_id) == night_id:
            writer.delete(observation, "no longer in the top of tonight's ranking")


def _store_ranking_suggestion(
    writer: ObservationWriter,
    observation: StoredObservation | None,
    key: str,
    candidate: Any,
    use: str,
    night_id: str,
    reason: str,
) -> None:
    """Create a ranking suggestion, or refresh the reason of an existing one.

    Parameters
    ----------
    writer : `ObservationWriter`
        The writer.
    observation : `StoredObservation` or `None`
        The existing observation for this key, or `None`.
    key : `str`
        The source key.
    candidate : `RankedCandidate`
        The ranked target.
    use : `str`
        The ranked use.
    night_id : `str`
        The observing night.
    reason : `str`
        The plain reason.
    """
    values = {
        "rank": float(candidate.rank),
        "gain_per_hour": candidate.gain_per_hour_fraction,
        "use": use,
    }
    evidence = [reference.row_id for reference in candidate.evidence if reference.row_id is not None]
    if observation is None:
        suggestion = SuggestionRecord(
            source_kind="ranking",
            rule_name="ranking",
            source_key=key,
            reason=reason,
            confidence=Confidence.DESIGN_ESTIMATE.value,
            evidence_fingerprint=ranking_fingerprint(candidate.target_id, use, night_id),
            ranking_use=use,
            observing_night_id=night_id,
            noise_reduction_per_hour=candidate.gain_per_hour_fraction,
            updated_at=writer.now,
        )
        writer.create(
            StoredObservation(
                id=str(uuid.uuid4()),
                target_id=candidate.target_id,
                state="suggested",
                suggestion=suggestion,
                created_at=writer.now,
            ),
            rule_name="ranking",
            source_key=key,
            evidence_row_ids=evidence,
            values=values,
        )
        return
    suggestion = observation.suggestion
    if suggestion is None or suggestion.reason == reason:
        return
    loaded_revision = observation.revision
    suggestion.reason = reason
    suggestion.noise_reduction_per_hour = candidate.gain_per_hour_fraction
    suggestion.updated_at = writer.now
    writer.update(
        observation,
        loaded_revision,
        rule_name="ranking",
        source_key=key,
        evidence_row_ids=evidence,
        values=values,
    )
    writer.change.updated.append(observation.id)
