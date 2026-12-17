"""Purpose: Judge whether one star's science result can be trusted.

Description: `review.targets.get_result(star)` tells the user how far to
trust a spectrum's classification or a variable star's
period. The
numbers sit in the star's record, not in the measurement store, so a per-star
result has no row id. A statement points at it by star, run and statistic
(`StarResultReference`).

The rules here use only what the star record already holds. They add no
measurement and no new limit of their own beyond one design estimate:

* A spectrum. The classification holds the type found from the star's own
  spectrum, the likelihood that the class letter is right, the range of types
  within one standard deviation and, when no type was found, the reason. The
  rules read these as stored. A missing type is `insufficient_data` with the
  classifier's reason. A range that spans more than one type makes the subtype
  uncertain. The class likelihood is shown beside the type; it is not judged
  again here, because the classifier already states it. How well the best
  reference matched is not kept on the star, so no rule judges a "poor match".
  The answer "more time will not separate these classes at this resolution"
  needs a calibration of the class gap against the signal-to-noise ratio that
  does not exist yet, so it is an explicit `insufficient_data` statement and
  never a guess.
* A period or a repeating dip. The record holds the search's verdict, its
  false-alarm probability (the chance that noise alone looks this strong), the
  number of cycles seen, and the checks made on data the period was not found
  from. A failed check, an unconfirmed result and fewer than two full cycles
  are warnings.

Every statement gives the raw number with it, so no result shows a bare yes or
no. A probability is shown only as the pipeline stored it. Nothing here makes
a probability of its own.

The rules never read an exploratory metric, and the layering matches the rest
of the quality code: this module imports the science library from its root.
"""

from collections.abc import Mapping
from typing import Any

from astrometricslib.parameters import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
    resolve_parameter,
)
from astrometricslib.reports import LimitTier, MeasurementReference, StarResultReference
from wayfindinglib.analytics.result_quality.plain_text import format_plain, spectral_type_phrase
from wayfindinglib.analytics.result_quality.rules import build_limit
from wayfindinglib.models.quality.rule import QualityRule
from wayfindinglib.models.quality.statements import (
    ActionClass,
    Confidence,
    ProposedAction,
    Severity,
    StatementKind,
    TargetStatement,
)

STAR_RESULT_ENTRY = "WAY-73"
"""Register entry behind the judgment of per-star results."""

STAR_RESULT_ROW = "WAY-D73"
"""Register row behind the design estimates below."""

MINIMUM_CYCLES_FOR_PERIOD = TunedParameter(
    name="wayfinding.minimum_cycles_for_period",
    default=2.0,
    unit="cycles",
    description="The fewest full cycles of a period that the data should cover.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="WAY-D73",
)
"""The fewest full cycles of a period that the data should cover. One cycle
shows a pattern once; two show that it repeats. This is the usual minimum
for a period claim. Design estimate."""

NO_RUN_ID = "not recorded"
"""The run id given to a result saved before its job was recorded."""

SPECTRAL_SUBTYPE_AMBIGUOUS = "spectral_subtype_ambiguous"
SPECTRAL_TYPE_NOT_FOUND = "spectral_type_not_found"
SPECTRUM_USE_RESULT = "spectrum_use_result"
SPECTRAL_REACHABILITY = "spectral_reachability"
PERIOD_FAILED_CHECK = "period_failed_check"
PERIOD_UNCONFIRMED = "period_unconfirmed"
PERIOD_FEW_CYCLES = "period_few_cycles"
PERIOD_USE_RESULT = "period_use_result"
PERIOD_NOT_DETECTED = "period_not_detected"
PERIOD_NOT_TESTABLE = "period_not_testable"
NO_STAR_RESULT = "no_star_result"


_CYCLES_LIMIT = build_limit(
    resolve_parameter(MINIMUM_CYCLES_FOR_PERIOD).value,
    "cycles",
    LimitTier.DESIGN_ESTIMATE,
    "One cycle shows a pattern once. Two show that it repeats. The usual minimum for a period claim.",
    STAR_RESULT_ROW,
)

STAR_RESULT_RULES: tuple[QualityRule, ...] = (
    QualityRule(
        name=SPECTRAL_SUBTYPE_AMBIGUOUS,
        statement_kind=StatementKind.WARNING,
        action_class=ActionClass.DATA_SELECTION,
        severity=Severity.ADVICE,
        register_entry=STAR_RESULT_ROW,
        confidence=Confidence.DESIGN_ESTIMATE,
        wording="The 68% range of the spectral type runs from {earlier} to {later}.",
        plain_wording=(
            "The spectrum looks like {type_phrase}, but the type could be anywhere from {earlier} to "
            "{later}. Report the subtype as uncertain."
        ),
        purpose=(
            "When the classifier's 68% range spans more than one type, the type is not pinned to one "
            "subtype (the digit after the class letter)."
        ),
    ),
    QualityRule(
        name=SPECTRAL_TYPE_NOT_FOUND,
        statement_kind=StatementKind.INSUFFICIENT_DATA,
        register_entry=STAR_RESULT_ROW,
        confidence=Confidence.DESIGN_ESTIMATE,
        wording="No spectral type was found for this spectrum.",
        plain_wording=("No spectral type could be found for this spectrum. The reason says what to try."),
        purpose="Says that the classifier named no type, and why.",
    ),
    QualityRule(
        name=SPECTRUM_USE_RESULT,
        statement_kind=StatementKind.RESULT,
        register_entry=STAR_RESULT_ROW,
        confidence=Confidence.DESIGN_ESTIMATE,
        wording="The spectral type found from this spectrum is {spectral_type}{probability_text}.",
        plain_wording="The spectrum looks like {type_phrase}{probability_text}.",
        purpose=(
            "Gives the type, and the classifier's own likelihood for its class letter, when no warning "
            "applies."
        ),
    ),
    QualityRule(
        name=SPECTRAL_REACHABILITY,
        statement_kind=StatementKind.INSUFFICIENT_DATA,
        register_entry=STAR_RESULT_ROW,
        confidence=Confidence.DESIGN_ESTIMATE,
        wording="Whether more exposure would separate the best classes is not known.",
        plain_wording=("It is not yet known whether a longer exposure would tell the closest classes apart."),
        purpose=(
            "Says that 'not reachable at this resolution' cannot be judged until the class gap is "
            "calibrated against the signal-to-noise ratio."
        ),
    ),
    QualityRule(
        name=PERIOD_FAILED_CHECK,
        statement_kind=StatementKind.WARNING,
        action_class=ActionClass.DATA_SELECTION,
        severity=Severity.WARNING,
        register_entry=STAR_RESULT_ROW,
        confidence=Confidence.DESIGN_ESTIMATE,
        wording="The {label} failed a check made on data it was not found from: {checks}.",
        plain_wording=(
            "The {label} failed a test on data it was not found from, so it may be a false alarm. "
            "Do not rely on it yet."
        ),
        purpose="A result that fails a held-out check is lowered a level, and the user should see which.",
    ),
    QualityRule(
        name=PERIOD_UNCONFIRMED,
        statement_kind=StatementKind.WARNING,
        action_class=ActionClass.SESSION_PROCEDURE,
        severity=Severity.ADVICE,
        register_entry=STAR_RESULT_ROW,
        confidence=Confidence.DESIGN_ESTIMATE,
        wording="The {label} has not been confirmed on data it was not found from.",
        plain_wording=(
            "The {label} has not been checked on separate data, so it may not be real. "
            "Observe on another night to check it."
        ),
        purpose="Too few nights to leave one out: the result stands, but it is unchecked.",
    ),
    QualityRule(
        name=PERIOD_FEW_CYCLES,
        statement_kind=StatementKind.WARNING,
        action_class=ActionClass.SESSION_PROCEDURE,
        severity=Severity.ADVICE,
        limits=[_CYCLES_LIMIT],
        register_entry=STAR_RESULT_ROW,
        confidence=Confidence.DESIGN_ESTIMATE,
        wording="The data cover {cycles:.1f} cycles of the {label}; two are needed to show it repeats.",
        plain_wording=(
            "Your data cover only {cycles:.1f} cycles of the {label}, so it may just be a trend. "
            "Two cycles show it repeats, so observe longer or on more nights."
        ),
        purpose="A period seen for less than two cycles may be a trend.",
    ),
    QualityRule(
        name=PERIOD_USE_RESULT,
        statement_kind=StatementKind.RESULT,
        register_entry=STAR_RESULT_ROW,
        confidence=Confidence.DESIGN_ESTIMATE,
        wording=(
            "The search found a {label} of {period:.4g} days; the chance that noise alone looks this "
            "strong is {probability:.2g}."
        ),
        plain_wording=(
            "The search found a {label} of {period:.4g} days, with a false-alarm chance of about "
            "{probability:.2g}."
        ),
        purpose="Gives the number behind a detected or possible period that passed every check.",
    ),
    QualityRule(
        name=PERIOD_NOT_DETECTED,
        statement_kind=StatementKind.RECOMMENDATION,
        action_class=ActionClass.DATA_SELECTION,
        register_entry=STAR_RESULT_ROW,
        confidence=Confidence.DESIGN_ESTIMATE,
        wording="The search found no {label} stronger than noise would give.",
        plain_wording=(
            "The search found no clear {label}, so this star probably has none that these data can show. "
            "Do not claim one."
        ),
        purpose="A search with enough data that found nothing is a result: do not claim a period.",
    ),
    QualityRule(
        name=PERIOD_NOT_TESTABLE,
        statement_kind=StatementKind.INSUFFICIENT_DATA,
        register_entry=STAR_RESULT_ROW,
        confidence=Confidence.DESIGN_ESTIMATE,
        wording="The data cannot test for a {label}.",
        plain_wording=(
            "Your data may be too few or too short to test for a {label}. "
            "Collect more measurements over a longer time."
        ),
        purpose="Says that the measurements are too few or too short, and what the search reported.",
    ),
    QualityRule(
        name=NO_STAR_RESULT,
        statement_kind=StatementKind.INSUFFICIENT_DATA,
        register_entry=STAR_RESULT_ROW,
        confidence=Confidence.DESIGN_ESTIMATE,
        wording="This star has no result to judge.",
        plain_wording=("This star has no spectrum or period search yet. Run one to get a result."),
        purpose="Names the results that are missing, so the user knows what to run.",
    ),
)
"""The rules that judge a per-star result, one row each."""

_RULES_BY_NAME = {rule.name: rule for rule in STAR_RESULT_RULES}


def star_rule_by_name(name: str) -> QualityRule:
    """Find a per-star rule by name.

    Parameters
    ----------
    name : `str`
        The rule's name.

    Returns
    -------
    rule : `QualityRule`
        The rule.
    """
    return _RULES_BY_NAME[name]


def _reference(star_id: str, run_id: str | None, metric: str) -> MeasurementReference:
    """Point at one statistic of a star's result.

    Parameters
    ----------
    star_id : `str`
        The star.
    run_id : `str` or `None`
        The job that produced the result, or ``None`` for an unrecorded one.
    metric : `str`
        The name of the statistic (a field of the star's record).

    Returns
    -------
    reference : `MeasurementReference`
        A reference to the per-star result.
    """
    return MeasurementReference(
        star_result=StarResultReference(star_id=star_id, run_id=run_id or NO_RUN_ID, metric=metric)
    )


def _statement(
    name: str,
    message: str,
    reason: str,
    evidence: list[MeasurementReference],
    *,
    plain_values: Mapping[str, Any] | None = None,
    proposed_note: str | None = None,
) -> TargetStatement:
    """Build a statement from a rule row.

    Parameters
    ----------
    name : `str`
        The rule's name.
    message : `str`
        One plain sentence with the numbers filled in.
    reason : `str`
        Why, or for missing data, what is missing.
    evidence : `list` [`MeasurementReference`]
        The statistics used.
    plain_values : `Mapping` [`str`, `Any`], optional
        The fields of the rule's plain template. The plain message is the
        template filled with them.
    proposed_note : `str`, optional
        A short plain action for a warning or recommendation. It becomes the
        note of the proposed action.

    Returns
    -------
    statement : `TargetStatement`
        The statement, with the rule's kind, severity, action class, limits
        and confidence.
    """
    rule = star_rule_by_name(name)
    return TargetStatement(
        rule=rule.name,
        kind=rule.statement_kind,
        severity=rule.severity,
        action_class=rule.action_class,
        message=message,
        plain_message=format_plain(rule, plain_values or {}),
        reason=reason,
        proposed_action=ProposedAction(note=proposed_note) if proposed_note and rule.action_class else None,
        evidence=evidence,
        limits=list(rule.limits),
        confidence=rule.confidence,
    )


def judge_spectrum(star_id: str, spectrum: Any) -> list[TargetStatement]:
    """Judge one star's spectral classification.

    Parameters
    ----------
    star_id : `str`
        The star.
    spectrum : `StellarSpectrum`
        The star's spectrum (``star.spectrum``). The rules read its
        ``classification`` and ``job_id``.

    Returns
    -------
    statements : `list` [`TargetStatement`]
        The warnings found, then, if there are none, the type with the
        classifier's likelihood for its class letter; always the note that
        reachability cannot be judged yet.
    """
    run = spectrum.job_id
    classification = spectrum.classification
    spectral_type = classification.spectral_type
    type_reference = _reference(star_id, run, "spectrum.classification.spectral_type")
    if not spectral_type:
        note = classification.reason or "The classifier gave no reason."
        return [
            _statement(
                SPECTRAL_TYPE_NOT_FOUND,
                "No spectral type was found for this spectrum.",
                note,
                [type_reference],
            )
        ]
    statements: list[TargetStatement] = []
    type_range = classification.spectral_type_range
    if type_range is not None and type_range[0] != type_range[1]:
        statements.append(
            _statement(
                SPECTRAL_SUBTYPE_AMBIGUOUS,
                (
                    f"The 68% range of the spectral type ({spectral_type}) runs from {type_range[0]} "
                    f"to {type_range[1]}."
                ),
                "The subtype is uncertain; the class letter may still be clear.",
                [type_reference, _reference(star_id, run, "spectrum.classification.spectral_type_range")],
                plain_values={
                    "type_phrase": spectral_type_phrase(spectral_type),
                    "earlier": type_range[0],
                    "later": type_range[1],
                },
                proposed_note="Report the subtype as uncertain, with the neighbouring subtype.",
            )
        )
    probability = classification.class_probability
    evidence = [type_reference]
    probability_text = ""
    if probability is not None:
        probability_text = f", with a {probability:.0%} chance that its class letter is right"
        evidence.append(_reference(star_id, run, "spectrum.classification.class_probability"))
    if not statements:
        statements.append(
            _statement(
                SPECTRUM_USE_RESULT,
                f"The spectral type found from this spectrum is {spectral_type}{probability_text}.",
                "The classifier gave one type, and its range does not span another.",
                evidence,
                plain_values={
                    "type_phrase": spectral_type_phrase(spectral_type),
                    "probability_text": probability_text,
                },
                proposed_note=f"The type {spectral_type} may be used.",
            )
        )
    statements.append(
        _statement(
            SPECTRAL_REACHABILITY,
            "Whether more exposure would separate the best classes at this resolution is not known.",
            (
                "Judging 'not reachable at this resolution' needs the class gap measured against the "
                "signal-to-noise ratio for this grating, and that calibration does not exist yet."
            ),
            [type_reference],
        )
    )
    return statements


def judge_period_search(
    star_id: str, search: Any, search_label: str, metric_prefix: str, run_id: str | None = None
) -> list[TargetStatement]:
    """Judge one period search or repeating-dip search.

    Parameters
    ----------
    star_id : `str`
        The star.
    search : `Periodogram` or `TransitCandidate`
        The search result. It must have a verdict.
    search_label : `str`
        How the statements name it: ``"period"`` or ``"repeating dip"``.
    metric_prefix : `str`
        The prefix of the statistics' names, such as
        ``"variability.periodogram"``.
    run_id : `str`, optional
        The job that wrote the light curve, if it was recorded.

    Returns
    -------
    statements : `list` [`TargetStatement`]
        The warnings, then the number behind the result when there is none.
    """
    verdict = search.verdict
    verdict_reference = _reference(star_id, run_id, f"{metric_prefix}.verdict")
    if verdict == "insufficient_data" or not verdict:
        return [
            _statement(
                PERIOD_NOT_TESTABLE,
                f"The data cannot test for a {search_label}.",
                "; ".join(search.notes) or "The search reported too few or too short measurements.",
                [verdict_reference],
                plain_values={"label": search_label},
            )
        ]
    if verdict == "not_detected":
        return [
            _statement(
                PERIOD_NOT_DETECTED,
                f"The search found no {search_label} stronger than noise would give.",
                "; ".join(search.notes) or "More nights, or longer exposures, may reveal a weaker signal.",
                [verdict_reference],
                plain_values={"label": search_label},
                proposed_note=f"Do not report a {search_label} for this star.",
            )
        ]
    probability = (
        search.family_wise_false_alarm_probability
        if search.family_wise_false_alarm_probability is not None
        else search.false_alarm_probability
    )
    period = getattr(search, "best_period_days", None) or getattr(search, "period_days", 0.0)
    evidence = [
        verdict_reference,
        _reference(star_id, run_id, f"{metric_prefix}.false_alarm_probability"),
    ]
    statements: list[TargetStatement] = []
    failed = [check for check in search.verdict_checks if check.status.value == "failed"]
    if failed:
        names = "; ".join(
            f"{check.name} ({check.detail})" if check.detail else check.name for check in failed
        )
        statements.append(
            _statement(
                PERIOD_FAILED_CHECK,
                f"The {search_label} failed a check made on data it was not found from: {names}.",
                "The pipeline lowered the verdict one level for each failed check.",
                [*evidence, _reference(star_id, run_id, f"{metric_prefix}.verdict_checks")],
                plain_values={"label": search_label},
                proposed_note=f"Do not rely on this {search_label} until it passes the check.",
            )
        )
    if search.unconfirmed:
        statements.append(
            _statement(
                PERIOD_UNCONFIRMED,
                f"The {search_label} has not been confirmed on data it was not found from.",
                "Too few nights to leave one out, so the check could not be made.",
                [*evidence, _reference(star_id, run_id, f"{metric_prefix}.unconfirmed")],
                plain_values={"label": search_label},
                proposed_note="Observe on another night so the result can be checked on held-out data.",
            )
        )
    cycles = getattr(search, "cycles_observed", None)
    if cycles is not None and cycles < resolve_parameter(MINIMUM_CYCLES_FOR_PERIOD).value:
        statements.append(
            _statement(
                PERIOD_FEW_CYCLES,
                (
                    f"The data cover {cycles:.1f} cycles of the {search_label}; "
                    f"{resolve_parameter(MINIMUM_CYCLES_FOR_PERIOD).value:.0f} are needed to show it repeats."
                ),
                "A pattern seen for less than two cycles may be a trend.",
                [*evidence, _reference(star_id, run_id, f"{metric_prefix}.cycles_observed")],
                plain_values={"label": search_label, "cycles": cycles},
                proposed_note="Observe over more cycles, on more nights.",
            )
        )
    if not statements:
        statements.append(
            _statement(
                PERIOD_USE_RESULT,
                (
                    f"The search found a {search_label} of {period:.4g} days ({verdict}); the chance that "
                    f"noise alone looks this strong is {probability:.2g}."
                ),
                "The result passed every check that could be made.",
                evidence,
                plain_values={"label": search_label, "period": period, "probability": probability},
                proposed_note=f"The {search_label} may be used, with its probability.",
            )
        )
    return statements


def judge_star_record(
    star_id: str,
    spectrum: Any | None,
    variability: Any | None,
    variability_run_id: str | None = None,
) -> list[TargetStatement]:
    """Judge every per-star result a star record holds.

    Parameters
    ----------
    star_id : `str`
        The star.
    spectrum : `StellarSpectrum` or `None`
        The star's spectrum (``star.spectrum``).
    variability : `Variability` or `None`
        The star's variability result, with its period searches.
    variability_run_id : `str`, optional
        The job that measured the light curve, if it was recorded.

    Returns
    -------
    statements : `list` [`TargetStatement`]
        The statements of every result that exists. When none exists, one
        ``insufficient_data`` statement names what is missing.
    """
    statements: list[TargetStatement] = []
    missing: list[str] = []
    if spectrum is not None:
        statements += judge_spectrum(star_id, spectrum)
    else:
        missing.append("no extracted spectrum (run spectroscopy on a frame that holds the star)")
    periodogram = getattr(variability, "periodogram", None)
    if periodogram is not None and periodogram.verdict:
        statements += judge_period_search(
            star_id, periodogram, "period", "variability.periodogram", variability_run_id
        )
    else:
        missing.append("no period search (run photometry with a period search on the star)")
    transit = getattr(variability, "transit_candidate", None)
    if transit is not None and transit.verdict:
        statements += judge_period_search(
            star_id, transit, "repeating dip", "variability.transit_candidate", variability_run_id
        )
    if not statements:
        statements.append(
            _statement(
                NO_STAR_RESULT,
                "This star has no spectrum or period search to judge.",
                "Missing: " + "; ".join(missing) + ".",
                [],
            )
        )
    return statements


__all__ = [
    "MINIMUM_CYCLES_FOR_PERIOD",
    "STAR_RESULT_ENTRY",
    "STAR_RESULT_ROW",
    "STAR_RESULT_RULES",
    "judge_period_search",
    "judge_spectrum",
    "judge_star_record",
    "star_rule_by_name",
]
