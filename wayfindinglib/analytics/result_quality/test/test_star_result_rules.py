"""Purpose: Tests for the judgment of per-star science results.

Description: Builds made-up spectra and variability results with stand-in
records and checks the statements: a good type, an uncertain subtype, a
spectrum with no type, a failed hold-out check, an unconfirmed result, too few
cycles, a search that found nothing, a search that cannot be tested, and a
star with no result at all. Every statement must cite the star result it used.
"""

from types import SimpleNamespace

from wayfindinglib.analytics.result_quality import star_result_rules as sr
from wayfindinglib.models.quality.statements import ActionClass, StatementKind
from wayfindinglib.test.plain_wording_support import assert_plain_message_is_sound

STAR = "star-1"


def _spectrum(
    spectral_type: str | None = "G2",
    spectral_type_range: tuple[str, str] | None = ("G2", "G2"),
    class_probability: float | None = 0.9,
    reason: str | None = None,
) -> SimpleNamespace:
    """Build a stand-in spectrum with a classification.

    Parameters
    ----------
    spectral_type : `str` or `None`, optional
        The type found. ``None`` for no type.
    spectral_type_range : `tuple` [`str`, `str`] or `None`, optional
        The 68% range of the type.
    class_probability : `float` or `None`, optional
        The likelihood that the class letter is right.
    reason : `str` or `None`, optional
        Why no type was found.

    Returns
    -------
    spectrum : `types.SimpleNamespace`
        Has ``job_id`` and ``classification``, the two fields the rules read.
    """
    return SimpleNamespace(
        job_id="job-9",
        classification=SimpleNamespace(
            spectral_type=spectral_type,
            spectral_type_range=spectral_type_range,
            class_probability=class_probability,
            reason=reason,
        ),
    )


def _variability(**fields: object) -> SimpleNamespace:
    """Build a stand-in variability result with a period search.

    Parameters
    ----------
    **fields
        Fields of the period search.

    Returns
    -------
    variability : `types.SimpleNamespace`
        Has a ``periodogram`` and no repeating-dip search.
    """
    base = {
        "best_period_days": 0.37,
        "verdict": "detected",
        "false_alarm_probability": 0.001,
        "family_wise_false_alarm_probability": 0.004,
        "cycles_observed": 12.0,
        "unconfirmed": False,
        "verdict_checks": [],
        "notes": [],
    }
    base.update(fields)
    return SimpleNamespace(periodogram=SimpleNamespace(**base), transit_candidate=None)


def _rules(statements: list) -> list[str]:
    """List the rule names of some statements.

    Returns
    -------
    names : `list` [`str`]
        The names, in order.
    """
    return [statement.rule for statement in statements]


def test_a_clear_type_gives_the_probability_behind_it() -> None:
    """A passing type is a result statement with the class likelihood."""
    statements = sr.judge_star_record(STAR, _spectrum(), None)

    assert _rules(statements) == [sr.SPECTRUM_USE_RESULT, sr.SPECTRAL_REACHABILITY]
    use = statements[0]
    assert use.kind == StatementKind.RESULT
    assert use.action_class is None
    assert "90%" in use.message and "G2" in use.message
    assert "yellow G-type star" in use.plain_message and "90%" in use.plain_message
    assert use.evidence[0].star_result is not None
    assert use.evidence[0].star_result.run_id == "job-9"
    assert use.evidence[0].star_result.star_id == STAR


def test_a_type_with_no_probability_is_still_a_result() -> None:
    """A missing class likelihood leaves it out of the message."""
    statements = sr.judge_star_record(STAR, _spectrum(class_probability=None), None)

    use = statements[_rules(statements).index(sr.SPECTRUM_USE_RESULT)]
    assert "chance" not in use.message
    assert len(use.evidence) == 1


def test_a_type_range_spanning_two_types_makes_the_subtype_uncertain() -> None:
    """A 68% range from G2 to G5 warns about the subtype, not the class."""
    statements = sr.judge_star_record(STAR, _spectrum(spectral_type_range=("G2", "G5")), None)

    assert sr.SPECTRAL_SUBTYPE_AMBIGUOUS in _rules(statements)
    assert sr.SPECTRUM_USE_RESULT not in _rules(statements)
    warning = statements[_rules(statements).index(sr.SPECTRAL_SUBTYPE_AMBIGUOUS)]
    assert warning.kind == StatementKind.WARNING
    assert warning.action_class == ActionClass.DATA_SELECTION
    assert "G2" in warning.message and "G5" in warning.message
    assert warning.evidence[-1].star_result is not None
    assert warning.evidence[-1].star_result.metric == "spectrum.classification.spectral_type_range"


def test_a_missing_type_range_does_not_warn() -> None:
    """A type with no recorded range makes no subtype warning."""
    statements = sr.judge_star_record(STAR, _spectrum(spectral_type_range=None), None)

    assert sr.SPECTRAL_SUBTYPE_AMBIGUOUS not in _rules(statements)
    assert sr.SPECTRUM_USE_RESULT in _rules(statements)


def test_the_retired_match_rules_are_gone() -> None:
    """The classifier's probability replaces the poor-match and class rules."""
    names = {rule.name for rule in sr.STAR_RESULT_RULES}

    assert "spectral_type_poor_match" not in names
    assert "spectral_class_ambiguous" not in names


def test_reachability_is_always_an_explicit_gap_in_knowledge() -> None:
    """'Not reachable at this resolution' is never guessed."""
    statements = sr.judge_star_record(STAR, _spectrum(), None)

    note = statements[_rules(statements).index(sr.SPECTRAL_REACHABILITY)]
    assert note.kind == StatementKind.INSUFFICIENT_DATA
    assert "signal-to-noise" in note.reason


def test_a_spectrum_with_no_type_says_why() -> None:
    """No type found is missing data with the classifier's note."""
    statements = sr.judge_star_record(
        STAR, _spectrum(spectral_type=None, reason="the trail left the image"), None
    )

    assert statements[0].rule == sr.SPECTRAL_TYPE_NOT_FOUND
    assert "trail left the image" in statements[0].reason


def test_a_detected_period_gives_the_period_and_the_probability() -> None:
    """A passing period search states the period and the false-alarm chance."""
    statements = sr.judge_star_record(STAR, None, _variability(), "job-3")

    use = next(s for s in statements if s.rule == sr.PERIOD_USE_RESULT)
    assert "0.37" in use.message and "0.004" in use.message
    assert use.evidence[0].star_result is not None
    assert use.evidence[0].star_result.run_id == "job-3"
    assert not [s for s in statements if s.kind == StatementKind.WARNING]


def test_a_failed_held_out_check_is_a_warning() -> None:
    """A failed check names itself and removes the use-it note."""
    checks = [
        SimpleNamespace(
            name="leave_one_night_out", status=SimpleNamespace(value="failed"), detail="period moved by 8%"
        )
    ]
    statements = sr.judge_star_record(STAR, None, _variability(verdict_checks=checks))

    assert sr.PERIOD_FAILED_CHECK in _rules(statements)
    assert sr.PERIOD_USE_RESULT not in _rules(statements)
    assert "leave_one_night_out" in statements[_rules(statements).index(sr.PERIOD_FAILED_CHECK)].message


def test_an_unconfirmed_result_and_few_cycles_are_advice() -> None:
    """Unchecked or short results warn at advice level and say what to do."""
    statements = sr.judge_star_record(STAR, None, _variability(unconfirmed=True, cycles_observed=1.2))

    assert {sr.PERIOD_UNCONFIRMED, sr.PERIOD_FEW_CYCLES} <= set(_rules(statements))
    few = statements[_rules(statements).index(sr.PERIOD_FEW_CYCLES)]
    assert few.action_class == ActionClass.SESSION_PROCEDURE
    assert "1.2" in few.message


def test_a_search_that_found_nothing_does_not_claim_a_period() -> None:
    """Not detected is a result: do not claim a period."""
    statements = sr.judge_star_record(STAR, None, _variability(verdict="not_detected"))

    assert _rules(statements) == [sr.PERIOD_NOT_DETECTED]
    assert statements[0].proposed_action is not None


def test_a_search_with_too_little_data_cannot_be_tested() -> None:
    """Insufficient data keeps the search's own note."""
    statements = sr.judge_star_record(
        STAR, None, _variability(verdict="insufficient_data", notes=["only 3 measurements"])
    )

    assert statements[0].kind == StatementKind.INSUFFICIENT_DATA
    assert "only 3 measurements" in statements[0].reason


def test_a_star_with_nothing_to_judge_names_what_is_missing() -> None:
    """No spectrum and no search gives one missing-data statement."""
    statements = sr.judge_star_record(STAR, None, SimpleNamespace(periodogram=None, transit_candidate=None))

    assert _rules(statements) == [sr.NO_STAR_RESULT]
    assert "spectrum" in statements[0].reason and "period search" in statements[0].reason


def test_every_rule_row_is_consistent_with_its_register_entry() -> None:
    """Rule rows have a register entry, and design-estimate rows say so."""
    names = [rule.name for rule in sr.STAR_RESULT_RULES]
    assert len(names) == len(set(names))
    for rule in sr.STAR_RESULT_RULES:
        assert rule.register_entry
        if rule.register_entry.startswith("WAY-D"):
            assert rule.confidence.value == "design_estimate"


def test_every_star_statement_has_a_sound_plain_message() -> None:
    """Each star statement has short, jargon-free plain text."""
    statements = []
    statements += sr.judge_star_record(STAR, _spectrum(), None)
    statements += sr.judge_star_record(STAR, _spectrum(spectral_type_range=("G2", "G5")), None)
    statements += sr.judge_star_record(STAR, _spectrum(spectral_type=None), None)
    statements += sr.judge_star_record(STAR, None, _variability())
    statements += sr.judge_star_record(STAR, None, _variability(cycles_observed=1.2, unconfirmed=True))
    statements += sr.judge_star_record(STAR, None, _variability(verdict="not_detected"))
    statements += sr.judge_star_record(STAR, None, _variability(verdict="insufficient_data"))
    statements += sr.judge_star_record(STAR, None, None)
    assert {statement.rule for statement in statements} >= {
        sr.SPECTRAL_SUBTYPE_AMBIGUOUS,
        sr.SPECTRUM_USE_RESULT,
        sr.PERIOD_USE_RESULT,
        sr.PERIOD_FEW_CYCLES,
        sr.PERIOD_UNCONFIRMED,
        sr.PERIOD_NOT_DETECTED,
        sr.PERIOD_NOT_TESTABLE,
        sr.NO_STAR_RESULT,
        sr.SPECTRAL_TYPE_NOT_FOUND,
        sr.SPECTRAL_REACHABILITY,
    }
    for statement in statements:
        assert_plain_message_is_sound(statement)


def test_a_spectral_type_is_named_as_a_hedged_color_and_class() -> None:
    """An uncertain subtype says the star only looks like a type, in words."""
    statements = sr.judge_star_record(STAR, _spectrum(spectral_type_range=("G2", "G5")), None)
    warning = next(s for s in statements if s.rule == sr.SPECTRAL_SUBTYPE_AMBIGUOUS)
    assert "looks like a yellow G-type star" in warning.plain_message
    assert "uncertain" in warning.plain_message


def test_period_results_use_the_result_kind() -> None:
    """A passing period search is a result with no action."""
    statements = sr.judge_star_record(STAR, None, _variability())
    use = next(s for s in statements if s.rule == sr.PERIOD_USE_RESULT)
    assert use.kind == StatementKind.RESULT
    assert use.action_class is None and use.proposed_action is None
