"""Purpose: Record the suggested observations, checklist items and nights.

Description: `record_suggestions` is the owner behind
``wayfinder.planner.packages.record_suggestions``. One run does four things:

* **New frames.** A night a target was photographed gets an observation when
  it has none, such as a night that Ekos ran
  (`wayfindinglib.analytics.observation_reading`).
* **Rule suggestions.** While a target's noise is above the library's default
  noise goal and its quality report asks for frames, the target gets one
  suggestion with exposure rows. Missing data never deletes a suggestion.
* **Calibration suggestions.** A rule whose action is a checklist item adds
  it to the checklist of tonight's package.
* **Ranking suggestions.** The top targets of each use in tonight's ranking
  become suggestions with no rows, tied to tonight. The ranking is read only
  when every target is refreshed.

Every write checks the revision it read (a lost race is read again, up to
three times), and every change is written to the suggestion log. The steps
themselves are in `suggestion_tasks`.
"""

import logging
import sqlite3
from collections.abc import Callable, Sequence
from datetime import datetime
from functools import partial
from typing import Any

from astrometricslib import Target
from astrometricslib.arguments import Page, check_limit
from astrometricslib.exceptions import AstrometricsError, ConflictError
from astrometricslib.parameters import resolve_parameter
from wayfindinglib.analytics.observation_reading import (
    ObservationReader,
    current_night,
    record_captured_observations,
)
from wayfindinglib.drivers.butler import PlanRecords
from wayfindinglib.models.planning.stored_plan import StoredObservation
from wayfindinglib.models.planning.suggestion_log import ObservationChange, SuggestionLogEntry
from wayfindinglib.models.quality.statements import TargetStatement
from wayfindinglib.tasks.planning_tasks import planning_context
from wayfindinglib.tasks.planning_tasks.package_records import add_checklist_items
from wayfindinglib.tasks.planning_tasks.planning_context import (
    PlanningContext,
    fold_target_id,
    observation_reader,
)

__all__ = ["query_suggestion_log", "record_suggestions"]

logger = logging.getLogger(__name__)


def _refresh_rule_suggestion_of(
    tasks: Any,
    target_id: str,
    reading: Any,
    noise: Any,
    depth_met: bool | None,
    may_create: bool,
    held_keys: Callable[[], set[str]],
    writer: Any,
    observations: list[StoredObservation],
) -> None:
    """Refresh one target's suggestion of rule rows.

    Parameters
    ----------
    tasks : `module`
        The suggestion tasks module.
    target_id : `str`
        The target.
    reading : `RuleReading`
        What the target's statements ask for.
    noise : `TargetNoise` or `None`
        The target's noise.
    depth_met : `bool` or `None`
        Whether the target reached its chosen depth level, or `None` when it
        has no depth goal.
    may_create : `bool`
        Whether a new suggestion may be made for the target.
    held_keys : `Callable`
        Gives the source keys no suggestion may take now.
    writer : `ObservationWriter`
        Writes with revision checks and logs.
    observations : `list` [`StoredObservation`]
        Every observation, freshly read.
    """
    from wayfindinglib.analytics.package_suggestions import DEFAULT_NOISE_GOAL

    tasks.refresh_rule_suggestion(
        writer,
        observations,
        target_id,
        reading,
        noise,
        resolve_parameter(DEFAULT_NOISE_GOAL).value,
        held_keys(),
        may_create=may_create,
        depth_goal_met=depth_met,
    )


def _add_calibration_items(
    context: PlanningContext, night: str, statements: list[TargetStatement], change: ObservationChange
) -> None:
    """Add the checklist items that calibration statements ask for.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    night : `str`
        Tonight. With no package for it, nothing is added (a note says so).
    statements : `list` [`TargetStatement`]
        Statements whose rule makes a checklist item.
    change : `ObservationChange`
        The refresh result. The new item ids and any note are added.
    """
    from wayfindinglib.tasks.planning_tasks.suggestion_tasks import checklist_items_from

    items = checklist_items_from(statements)
    if not items:
        return

    def add(records: PlanRecords) -> list[str] | None:
        """Add the items to tonight's package.

        Returns
        -------
        item_ids : `list` [`str`] or `None`
            The items added, or `None` when tonight has no package.
        """
        package = records.package_for_night(night)
        if package is None:
            return None
        added = add_checklist_items(package, items)
        if added:
            package.revision += 1
        return added

    added = context.butler.change_plan(add)
    if added is None:
        change.notes.append("Tonight has no package, so calibration items were not added to a checklist.")
    else:
        change.checklist_item_ids.extend(added)


def record_suggestions(
    context: PlanningContext, targets: Sequence[Target] | None = None
) -> ObservationChange:
    """Update the suggestions, the checklist and nights with new frames.

    The run is recorded as a ``planning`` job (or joins the job it runs in).

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    targets : `Sequence` [`Target`], optional
        The targets to refresh. `None` refreshes every library target and
        tonight's ranking.

    Returns
    -------
    change : `ObservationChange`
        What changed.
    """
    from astrometricslib.jobs import registered_job

    with registered_job(job_type="planning", target_id="package_suggestions"):
        return _record_suggestions(context, targets)


def _record_suggestions(context: PlanningContext, targets: Sequence[Target] | None) -> ObservationChange:
    """Run the suggestion refresh. See `record_suggestions`.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    targets : `Sequence` [`Target`], optional
        The targets to refresh (after new frames were measured). `None`
        refreshes every library target and tonight's ranking.

    Returns
    -------
    change : `ObservationChange`
        The ids of the observations added, updated, deleted and recorded, the
        checklist items added, and notes on anything skipped.
    """
    from wayfindinglib.analytics.package_suggestions import RANKING_SUGGESTIONS_PER_USE, read_target_noise
    from wayfindinglib.analytics.result_quality.all_rules import ALL_RULES
    from wayfindinglib.tasks.planning_tasks import advisory_tasks
    from wayfindinglib.tasks.planning_tasks import suggestion_tasks as tasks
    from wayfindinglib.tasks.planning_tasks.depth_goal_tasks import depth_goal_met
    from wayfindinglib.tasks.planning_tasks.tonight_ranking_tasks import rank_tonight

    astrometrics = context.astrometrics
    butler = context.butler
    now = planning_context.utc_now()
    change = ObservationChange(as_of=now)
    night_id = current_night(now)
    rules = {rule.name: rule for rule in ALL_RULES}
    try:
        from wayfindinglib.analytics.result_quality.exposure_request import exposure_request_from_statement
    except ImportError:
        exposure_request_from_statement = None
        change.notes.append("Rule suggestions are not available: no function turns a statement into a row.")
    target_ids = (
        list(dict.fromkeys(target.id for target in targets))
        if targets is not None
        else [target.id for target in astrometrics.targets.query().items]
    )
    change.recorded = record_captured_observations(butler, astrometrics, target_ids, now)
    # The frames do not change while the suggestions are worked out, so one
    # reader serves the whole refresh.
    completed: dict[str, datetime | None] = {}
    reader: ObservationReader = observation_reader(context)

    def completed_at(observation: StoredObservation) -> datetime | None:
        """Give the end of the last frame of a complete observation.

        Parameters
        ----------
        observation : `StoredObservation`
            The observation.

        Returns
        -------
        completed_at : `datetime` or `None`
            The time, or `None` when it is not complete.
        """
        if observation.id not in completed:
            read = reader.read(observation)
            is_complete = read.status == "complete" and read.captured is not None
            completed[observation.id] = read.captured.ended_at if is_complete else None
        return completed[observation.id]

    noise_by_target: dict[str, Any] = {}

    def noise_for(target_id: str) -> Any:
        """Read a target's noise once per refresh.

        Parameters
        ----------
        target_id : `str`
            The target.

        Returns
        -------
        noise : `TargetNoise` or `None`
            The target's noise, or `None` when unknown.
        """
        if target_id not in noise_by_target:
            noise_by_target[target_id] = read_target_noise(astrometrics, target_id)
        return noise_by_target[target_id]

    def held_keys() -> set[str]:
        """Collect the source keys no suggestion may take now.

        Returns
        -------
        keys : `set` [`str`]
            The held keys, read fresh.
        """
        return tasks.held_source_keys(
            butler.get_all("observation"),
            completed_at,
            lambda target_id: getattr(noise_for(target_id), "measured_at", None),
        )

    def retrying(work: Any, label: str) -> None:
        """Run one write step, reading again when it loses a race.

        Parameters
        ----------
        work : `Callable`
            Takes an `ObservationWriter` and the freshly read observations.
        label : `str`
            What the step is, for the note when it gives up.
        """
        for _attempt in range(3):
            writer = tasks.ObservationWriter(butler, now, change)
            try:
                work(writer, butler.get_all("observation"))
                return
            except ConflictError:
                continue
        change.notes.append(f"{label}: a suggestion kept changing, so it was left for the next refresh.")

    ranking = None
    if targets is None:
        try:
            ranking = rank_tonight(now, astrometrics=astrometrics, butler=butler, config=context.config)
        except (AstrometricsError, OSError, sqlite3.Error, ValueError) as error:
            logger.warning("Suggestions: no ranking: %s", error)
            change.notes.append(
                f"No ranking for tonight ({error}). Ranking suggestions were left as they are."
            )
    ranking_suggestions_per_use = resolve_parameter(RANKING_SUGGESTIONS_PER_USE).value
    # Asking for more frames of every target at once would bury the few that
    # gain most, so a new suggestion needs a place near the top of the ranking.
    top_targets = tasks.top_target_ids(
        ranking, butler.get_all("observation"), night_id, ranking_suggestions_per_use
    )
    checklist_statements: list[TargetStatement] = []
    for target_id in target_ids:
        if exposure_request_from_statement is None:
            break
        try:
            report = advisory_tasks.build_advisory(
                "quality", target_id, astrometrics=astrometrics, butler=butler, config=context.config
            )
        except (AstrometricsError, OSError, sqlite3.Error, ValueError) as error:
            logger.warning("Suggestions: no report for %s: %s", target_id, error)
            change.notes.append(f"{target_id}: no report ({error}). Its suggestions were left as they are.")
            continue
        reading = tasks.read_rule_statements(
            target_id, report.statements, rules, exposure_request_from_statement
        )
        checklist_statements.extend(reading.checklist)
        depth_met = depth_goal_met(astrometrics, butler, target_id)
        retrying(
            partial(
                _refresh_rule_suggestion_of,
                tasks,
                target_id,
                reading,
                noise_for(target_id),
                depth_met,
                target_id in top_targets,
                held_keys,
            ),
            target_id,
        )
    _add_calibration_items(context, night_id, checklist_statements, change)
    records = butler.read_plan()
    tonight = records.package_for_night(night_id)
    tonight_targets = (
        {
            records.observations[key].target_id
            for key in tonight.observation_ids
            if key in records.observations
        }
        if tonight is not None
        else set()
    )
    retrying(
        lambda writer, observations: tasks.refresh_ranking_suggestions(
            writer,
            observations,
            ranking,
            night_id,
            ranking_suggestions_per_use,
            held_keys(),
            tonight_targets,
        ),
        "ranking",
    )
    for name in ("added", "updated", "deleted"):
        setattr(change, name, list(dict.fromkeys(getattr(change, name))))
    return change


def query_suggestion_log(
    context: PlanningContext, target: Target | None = None, limit: int | None = None, offset: int = 0
) -> Page[SuggestionLogEntry]:
    """List the suggestion log, newest first.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    target : `Target`, optional
        Only this target's lines.
    limit : `int`, optional
        Most lines to return; `None` returns every match.
    offset : `int`, optional
        How many matches to skip.

    Returns
    -------
    entries : `Page` [`SuggestionLogEntry`]
        The log lines.
    """
    check_limit(limit, 1, None)
    check_limit(offset, 0, None, name="offset", allow_none=False)
    wanted = None if target is None else fold_target_id(target.id)
    entries = [
        entry
        for entry in context.butler.get_all("package_suggestion_event")
        if wanted is None or fold_target_id(entry.target_id) == wanted
    ]
    entries.sort(key=lambda entry: entry.time, reverse=True)
    return Page.of(entries, offset=offset, limit=limit)
