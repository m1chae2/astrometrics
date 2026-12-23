"""Purpose: Write the suggested observations of ``wayfinder.planner.suggest``.

Description: One run of `suggest` does four things:

* **New frames.** A night a target was photographed gets an observation when
  it has none, such as a night that Ekos ran
  (`wayfindinglib.analytics.observation_reading`).
* **Suggestions.** Each target gets at most one suggested observation, with
  the exposures to take, the reason, and how much an hour lowers the noise
  (`suggestion_forecast`). A target that is planned already gets none. A
  dismissed one stays hidden until its stack changes. Missing data changes
  nothing.
* **A package.** With a night, the suggestions that fit into its dark hours
  are grouped, those an hour helps most first. A night the user has planned
  gets none.
* **The checklist.** A calibration problem in a target's report becomes an
  item of the checklist of tonight's package.

The slow part, reading frames and measurements, comes first. The suggestions
are then written in one transaction against the records as they are at that
moment, so a change the user makes meanwhile is never overwritten. The log of
the job says what changed and why.
"""

import logging
import sqlite3
import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from astrometricslib import JobSummary, Target
from astrometricslib.exceptions import AstrometricsError, InvalidArgumentError
from astrometricslib.jobs import registered_job
from wayfindinglib.analytics.observation_reading import (
    ObservationReader,
    current_night,
    record_captured_observations,
)
from wayfindinglib.analytics.result_quality.all_rules import ALL_RULES
from wayfindinglib.drivers.butler import PlanRecords
from wayfindinglib.models.planning.observation import ObservationPlan
from wayfindinglib.models.planning.observation_package import ChecklistItem
from wayfindinglib.models.planning.stored_plan import StoredObservation, StoredPackage
from wayfindinglib.models.quality.statements import StatementKind
from wayfindinglib.models.session.observation_run_result import ObservationRunResult
from wayfindinglib.tasks.planning_tasks import planning_context
from wayfindinglib.tasks.planning_tasks.package_records import add_checklist_items
from wayfindinglib.tasks.planning_tasks.planning_context import (
    PlanningContext,
    fold_target_id,
    night_text,
    observation_reader,
)
from wayfindinglib.tasks.planning_tasks.suggestion_forecast import (
    ClearSpan,
    Outlook,
    SuggestionForecast,
    Verdict,
)

__all__ = ["suggest"]

logger = logging.getLogger(__name__)

JOB_TYPE = "planning"
JOB_SUBJECT = "suggestions"
"""What the job of a run is listed as."""

READ_ERRORS = (AstrometricsError, OSError, sqlite3.Error, ValueError)
"""What a target that cannot be read raises. The run goes on without it."""


@dataclass
class _Writes:
    """What one run wrote.

    Parameters
    ----------
    observation_ids : `list` [`str`], optional
        The suggestions added or changed.
    lines : `list` [`str`], optional
        What changed and why, for the log of the job.
    """

    observation_ids: list[str] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _Visit:
    """One observation that may go into a night's package."""

    observation_id: str
    span: ClearSpan
    clock_time: timedelta


def suggest(
    context: PlanningContext, night: str | date | None = None, targets: Sequence[Target] | None = None
) -> ObservationRunResult:
    """Write the suggested observations, and a suggested package for a night.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    night : `str` or `datetime.date`, optional
        The observing night to suggest for.
    targets : `~collections.abc.Sequence` [`Target`], optional
        Only these targets. Every library target when omitted.

    Returns
    -------
    result : `ObservationRunResult`
        The job, the night's package, the observations written, and notes on
        targets that lack data.

    Raises
    ------
    InvalidArgumentError
        If the night is over.
    """
    now = planning_context.utc_now()
    tonight = current_night(now)
    wanted_night = None if night is None else night_text(night)
    if wanted_night is not None and wanted_night < tonight:
        raise InvalidArgumentError(f"The night {wanted_night} is over.", details={"night": wanted_night})
    with registered_job(job_type=JOB_TYPE, target_id=JOB_SUBJECT) as job:
        observation_ids, notes = _refresh(context, now, tonight, wanted_night, targets, job.job_id)
    reader = observation_reader(context)
    package = None if wanted_night is None else reader.records.package_for_night(wanted_night)
    if package is None:
        suggested = _suggested_packages(reader.records)
        package = next((item for item in suggested if item.night == wanted_night), None)
    found = context.astrometrics.jobs.get(job.job_id) if job.job_id else None
    return ObservationRunResult(
        job=found
        or JobSummary(id=job.job_id or "", job_type=JOB_TYPE, target_id=JOB_SUBJECT, status="completed"),
        outcome="ran",
        package=None if package is None else reader.read_package(package),
        observations=[
            reader.read(reader.records.observations[key])
            for key in dict.fromkeys(observation_ids)
            if key in reader.records.observations
        ],
        notes=notes,
    )


def _refresh(
    context: PlanningContext,
    now: datetime,
    tonight: str,
    night: str | None,
    targets: Sequence[Target] | None,
    job_id: str | None,
) -> tuple[list[str], list[str]]:
    """Do the work of `suggest`.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    now : `datetime.datetime`
        The time of the run.
    tonight : `str`
        The observing night it is now.
    night : `str` or `None`
        The night to suggest for.
    targets : `~collections.abc.Sequence` [`Target`] or `None`
        The targets, or `None` for all.
    job_id : `str` or `None`
        The job of the run.

    Returns
    -------
    observation_ids, notes : `list` [`str`], `list` [`str`]
        The observations written, and sentences for the user.
    """
    forecast = SuggestionForecast(context, night)
    library = forecast.inputs.targets()
    asked = list(library) if targets is None else list(dict.fromkeys(target.id for target in targets))
    recorded = record_captured_observations(context.butler, context.astrometrics, asked, now)

    missing: dict[str, list[str]] = defaultdict(list)
    outlooks: list[Outlook] = []
    for target_id in asked:
        if target_id not in library:
            missing["They are not in the library."].append(target_id)
            continue
        try:
            outlook = forecast.judge(library[target_id])
        except READ_ERRORS as error:
            logger.warning("%s could not be judged: %s", target_id, error)
            outlook = Outlook(target_id, Verdict.UNKNOWN, "Their data could not be read.")
        if outlook.verdict == Verdict.UNKNOWN:
            missing[outlook.cause].append(target_id)
        outlooks.append(outlook)

    # The frames do not change while the suggestions are worked out, so one
    # reader serves the whole run. No frame is read inside the transaction.
    reader = observation_reader(context)
    taken = {
        fold_target_id(outlook.target_id)
        for outlook in outlooks
        if outlook.verdict == Verdict.SUGGEST and _is_taken(reader, outlook, tonight, night or tonight)
    }
    known_plans = {item.id for item in reader.records.observations.values() if item.state == "planned"}
    spans = {
        fold_target_id(target_id): span
        for target_id in {item.target_id for item in reader.records.observations.values() if item.suggestion}
        | {outlook.target_id for outlook in outlooks if outlook.verdict == Verdict.SUGGEST}
        if target_id in library and (span := forecast.clear_span(library[target_id])) is not None
    }

    def write(records: PlanRecords) -> _Writes:
        """Bring the stored suggestions in line with the answers.

        Returns
        -------
        writes : `_Writes`
            What was written.
        """
        writes = _Writes()
        planned_meanwhile = {
            fold_target_id(item.target_id)
            for item in records.observations.values()
            if item.state == "planned" and item.id not in known_plans
        }
        for outlook in outlooks:
            if fold_target_id(outlook.target_id) not in planned_meanwhile:
                _write_suggestion(records, outlook, taken, now, job_id, writes)
        _write_package(records, forecast, spans, now, tonight, night, job_id)
        return writes

    writes = context.butler.change_plan(write)
    for line in writes.lines:
        logger.info(line)
    checklist_note = _add_calibration_items(context, tonight, [item.target_id for item in outlooks])
    notes = [f"{cause} Left as they are: {', '.join(names)}." for cause, names in missing.items()]
    notes.extend(forecast.inputs.notes)
    if checklist_note:
        notes.append(checklist_note)
    return [*recorded, *writes.observation_ids], notes


def _is_taken(reader: ObservationReader, outlook: Outlook, tonight: str, night: str) -> bool:
    """Say whether a target is planned already, so it needs no suggestion.

    Parameters
    ----------
    reader : `ObservationReader`
        Reads the stored observations and their frames.
    outlook : `Outlook`
        The answer for the target.
    tonight : `str`
        The observing night it is now.
    night : `str`
        The night the suggestions are for.

    Returns
    -------
    taken : `bool`
        `True` for a target planned for that night, for an accepted
        suggestion that still waits, and for one whose new frames are not in
        the stack yet.
    """
    name = fold_target_id(outlook.target_id)
    for observation in reader.records.observations.values():
        if observation.state != "planned" or fold_target_id(observation.target_id) != name:
            continue
        if observation.night == night:
            return True
        if observation.suggestion is None:
            continue
        if observation.night is None or observation.night >= tonight:
            return True
        share = reader.share_of(observation)
        if share and outlook.stacked_at is not None and share[-1].capture.started_at > outlook.stacked_at:
            return True
    return False


def _write_suggestion(
    records: PlanRecords,
    outlook: Outlook,
    taken: set[str],
    now: datetime,
    job_id: str | None,
    writes: _Writes,
) -> None:
    """Add, change or remove the one suggestion of a target.

    Parameters
    ----------
    records : `PlanRecords`
        The stored records, changed in place.
    outlook : `Outlook`
        The answer for the target.
    taken : `set` [`str`]
        The targets that are planned already.
    now : `datetime.datetime`
        The time of the run.
    job_id : `str` or `None`
        The job of the run.
    writes : `_Writes`
        What was written so far, added to in place.
    """
    if outlook.verdict == Verdict.UNKNOWN:
        return
    name = fold_target_id(outlook.target_id)
    stored = sorted(
        (
            item
            for item in records.observations.values()
            if item.state != "planned" and fold_target_id(item.target_id) == name
        ),
        key=lambda item: item.created_at,
        reverse=True,
    )
    for extra in stored[1:]:
        del records.observations[extra.id]
    keeper = stored[0] if stored else None
    cause = "It is planned already." if name in taken else outlook.cause
    if cause or outlook.exposures is None or outlook.suggestion is None:
        # A dismissal is kept while the target may come back.
        may_return = name in taken or outlook.verdict == Verdict.NOT_UP
        if keeper is not None and not (keeper.state == "dismissed" and may_return):
            del records.observations[keeper.id]
            writes.lines.append(f"Removed the suggestion for {outlook.target_id}: {cause}")
        return
    if keeper is None:
        keeper = StoredObservation(
            id=str(uuid.uuid4()), target_id=outlook.target_id, state="suggested", created_at=now
        )
        records.observations[keeper.id] = keeper
        verb = "Suggested"
    else:
        verb = "Changed the suggestion for"
    before = keeper.model_dump()
    old = keeper.suggestion
    if (
        keeper.state == "dismissed"
        and old is not None
        and old.evidence_fingerprint != outlook.suggestion.evidence_fingerprint
    ):
        keeper.state = "suggested"
    keeper.plan = ObservationPlan(exposures=[outlook.exposures])
    keeper.suggestion = outlook.suggestion
    keeper.configuration_id = outlook.configuration_id
    if verb != "Suggested":
        if keeper.model_dump() == before:
            return
        keeper.revision += 1
    keeper.job_id = job_id
    writes.observation_ids.append(keeper.id)
    writes.lines.append(f"{verb} {outlook.target_id}: {outlook.suggestion.reason}")


def _suggested_packages(records: PlanRecords) -> list[StoredPackage]:
    """List the packages the library suggested.

    Parameters
    ----------
    records : `PlanRecords`
        The stored records.

    Returns
    -------
    packages : `list` [`StoredPackage`]
        The packages the user has not accepted.
    """
    return [package for package in records.packages.values() if package.state == "suggested"]


def _write_package(
    records: PlanRecords,
    forecast: SuggestionForecast,
    spans: Mapping[str, ClearSpan],
    now: datetime,
    tonight: str,
    night: str | None,
    job_id: str | None,
) -> None:
    """Group the suggestions that fit into a night.

    Parameters
    ----------
    records : `PlanRecords`
        The stored records, changed in place.
    forecast : `SuggestionForecast`
        Gives the equipment, the dark hours and the clock times.
    spans : `~collections.abc.Mapping` [`str`, `ClearSpan`]
        When each target is clear that night.
    now : `datetime.datetime`
        The time of the run.
    tonight : `str`
        The observing night it is now.
    night : `str` or `None`
        The night, or `None` to only remove suggested packages of past
        nights.
    job_id : `str` or `None`
        The job of the run.
    """
    existing = next((item for item in _suggested_packages(records) if item.night == night), None)
    for package in _suggested_packages(records):
        if package.night < tonight or package is existing:
            del records.packages[package.id]
    if night is None or forecast.sky is None or forecast.setup is None:
        return
    if records.package_for_night(night) is not None or forecast.sky.dawn <= now:
        return
    members = _choose_visits([
        _Visit(item.id, spans[fold_target_id(item.target_id)], forecast.clock_time(item.plan.exposures))
        for item in sorted(
            (item for item in records.observations.values() if item.state == "suggested"),
            key=lambda item: (item.suggestion and item.suggestion.noise_reduction_per_hour) or 0.0,
            reverse=True,
        )
        if item.plan.exposures and fold_target_id(item.target_id) in spans
    ])
    if not members:
        return
    if existing is not None and existing.observation_ids == members:
        records.packages[existing.id] = existing
        return
    package = StoredPackage(
        id=str(uuid.uuid4()) if existing is None else existing.id,
        night=night,
        configuration_id=forecast.setup.id,
        state="suggested",
        observation_ids=members,
        job_id=job_id,
        created_at=now,
        revision=0 if existing is None else existing.revision + 1,
    )
    records.packages[package.id] = package


def _choose_visits(visits: Iterable[_Visit]) -> list[str]:
    """Pick the observations that fit one after another into the night.

    Each is added if all of them still fit, each inside the time its target
    is clear. They are taken in the order their targets stop being clear.

    Parameters
    ----------
    visits : `~collections.abc.Iterable` [`_Visit`]
        The observations, the most useful first.

    Returns
    -------
    observation_ids : `list` [`str`]
        The chosen ones, in the order to take them.
    """
    chosen: list[_Visit] = []
    for visit in visits:
        trial = sorted([*chosen, visit], key=lambda item: item.span.end)
        clock = trial[0].span.start
        fits = True
        for item in trial:
            clock = max(clock, item.span.start) + item.clock_time
            fits = fits and clock <= item.span.end
        if fits:
            chosen = trial
    return [visit.observation_id for visit in chosen]


def _add_calibration_items(context: PlanningContext, tonight: str, target_ids: Iterable[str]) -> str:
    """Add what the targets' reports say about calibration to the checklist.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    tonight : `str`
        The observing night. With no package for it, nothing is added.
    target_ids : `~collections.abc.Iterable` [`str`]
        The targets.

    Returns
    -------
    note : `str`
        One sentence when nothing could be added. Else empty.
    """
    from wayfindinglib.tasks.planning_tasks.target_report_tasks import build_target_dataset_report

    checklist_rules = {rule.name for rule in ALL_RULES if rule.produces == "checklist_item"}
    items: list[ChecklistItem] = []
    for target_id in target_ids:
        try:
            report = build_target_dataset_report(
                planning_context.library_target(context.astrometrics, target_id),
                astrometrics=context.astrometrics,
                butler=context.butler,
                config=context.config,
            )
        except READ_ERRORS as error:
            logger.warning("%s has no report: %s", target_id, error)
            continue
        items.extend(
            ChecklistItem(
                rule=statement.rule,
                capture_setting=statement.capture_setting,
                label=statement.plain_message or statement.message,
            )
            for statement in report.statements
            if statement.rule in checklist_rules
            and statement.kind in (StatementKind.WARNING, StatementKind.RECOMMENDATION)
        )
    if not items:
        return ""

    def add(records: PlanRecords) -> bool:
        """Add the items to tonight's package.

        Returns
        -------
        has_package : `bool`
            Whether there is one.
        """
        package = records.package_for_night(tonight)
        if package is not None and add_checklist_items(package, items):
            package.revision += 1
        return package is not None

    if context.butler.change_plan(add):
        return ""
    return "Tonight has no package, so calibration problems were not added to a checklist."
