"""Purpose: Tests for the plain-rule judge, ordering and attention count.

Description: Builds made-up stored measurements and checks that each plain
rule fires or stays quiet at its limit, that the evidence cites the exact
rows, that missing, not-measured and other-version rows give
``insufficient_data`` statements, and that ordering and the attention count
follow the rules every view shares.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from astrometricslib import CaptureSetting
from astrometricslib._internal.quality import QualitySubject
from astrometricslib.reports import LimitTier, QualityLimit, QualityMeasurement
from wayfindinglib.analytics.result_quality.judge_results import (
    PLAIN_RULE_NAMES,
    judge_results,
    needs_attention,
    order_statements,
)
from wayfindinglib.analytics.result_quality.rules import (
    REJECTED_PIXEL_FRACTION_LIMIT,
    RESULT_QUALITY_RULES,
    STACK_SHARPNESS_RATIO_LIMIT,
)
from wayfindinglib.models.quality.statements import (
    ActionClass,
    Severity,
    StatementKind,
    TargetStatement,
)
from wayfindinglib.test.plain_wording_support import assert_plain_message_is_sound

_NOW = datetime(2026, 10, 20, 22, 0, tzinfo=UTC)
_SETTING = CaptureSetting(camera="ASI533MM Pro", exposure_s=60.0, gain=100, offset=50, binning=1)

_next_row_id = 0


def _row(
    metric: str,
    value: float | None,
    *,
    level: str = "frame",
    version: int = 1,
    subject_id: str | None = None,
    setting_id: int | None = 1,
    status: str = "measured",
    reason: str = "",
    minutes: int = 0,
    check_outcome: str | None = None,
    check_limit: QualityLimit | None = None,
    variant: str | None = None,
) -> QualityMeasurement:
    """Build one stored measurement with a fresh row id.

    Returns
    -------
    row : `QualityMeasurement`
        The measurement.
    """
    global _next_row_id
    _next_row_id += 1
    return QualityMeasurement(
        metric=metric,
        definition_version=version,
        subject=QualitySubject(
            level=level,
            subject_id=subject_id or f"T/{metric}/{_next_row_id}",
            target_id="T",
            capture_setting_id=setting_id,
            variant=variant,
        ),
        status=status,
        value=value,
        reason=reason,
        check_outcome=check_outcome,
        check_limit=check_limit,
        origin="measured",
        run_id="run",
        measured_at=_NOW + timedelta(minutes=minutes),
        row_id=_next_row_id,
    )


def _judge(rows: list[QualityMeasurement], **keywords: Any) -> list[TargetStatement]:
    """Judge rows against setting 1.

    Returns
    -------
    statements : `list` [`TargetStatement`]
        The statements. Each one's plain message is checked on the way.
    """
    statements = judge_results(rows, capture_settings={1: _SETTING}, **keywords)
    for statement in statements:
        assert_plain_message_is_sound(statement)
    return statements


def _of_rule(statements: list[TargetStatement], name: str) -> list[TargetStatement]:
    """Pick the statements of one rule.

    Returns
    -------
    picked : `list` [`TargetStatement`]
        The statements whose rule is `name`.
    """
    return [statement for statement in statements if statement.rule == name]


def test_every_plain_rule_has_a_judge() -> None:
    """Every rule with no ``computed_by`` has a judging function."""
    plain = {rule.name for rule in RESULT_QUALITY_RULES if rule.computed_by is None}
    assert plain == PLAIN_RULE_NAMES


def test_overexposed_fires_at_the_ceiling_and_proposes_a_shorter_exposure() -> None:
    """A peak at 2 times the room warns and proposes 60 s * 0.8 / 2 = 24 s."""
    row = _row("stacking.group_brightest_star_peak_fraction", 2.0, level="stack")
    statements = _of_rule(_judge([row]), "overexposed_setting")
    assert len(statements) == 1
    statement = statements[0]
    assert statement.kind == StatementKind.WARNING
    assert statement.severity == Severity.WARNING
    assert statement.action_class == ActionClass.CAPTURE_SETTINGS
    assert statement.proposed_action.exposure_s == pytest.approx(24.0)
    assert [reference.row_id for reference in statement.evidence] == [row.row_id]
    assert "60 s" in statement.message


def test_overexposed_is_quiet_below_the_ceiling() -> None:
    """A peak at 0.9 of the room makes no overexposure statement."""
    row = _row("stacking.group_brightest_star_peak_fraction", 0.9, level="stack")
    assert _of_rule(_judge([row]), "overexposed_setting") == []


def test_assumed_peak_says_so_in_the_reason() -> None:
    """A peak estimated from the star's wings is labeled as assumed."""
    row = _row(
        "stacking.group_brightest_star_peak_fraction",
        3.0,
        level="stack",
        status="assumed",
        reason="estimated from the wings",
    )
    statement = _of_rule(_judge([row]), "overexposed_setting")[0]
    assert "assumed" in statement.reason
    assert "estimated from the wings" in statement.reason


def test_underexposed_proposes_a_longer_exposure() -> None:
    """Sky 1.5 and read noise 3 need (3/0.5)^2 = 36 times the exposure."""
    rows = [
        _row("frame.sky_noise_e", 1.5, version=3),
        _row("frame.read_noise_e", 3.0, status="assumed", reason="profile value", version=2),
    ]
    statement = _of_rule(_judge(rows), "underexposed_setting")[0]
    assert statement.kind == StatementKind.RECOMMENDATION
    assert statement.proposed_action.exposure_s == pytest.approx(60.0 * 36.0)
    assert "profile value" in statement.reason


def test_underexposed_is_quiet_when_sky_dominates() -> None:
    """A sky noise of 10 against read noise of 3 makes no statement."""
    rows = [_row("frame.sky_noise_e", 10.0, version=3), _row("frame.read_noise_e", 3.0, version=2)]
    assert _of_rule(_judge(rows), "underexposed_setting") == []


def _clipped_and_read_noise_limited_rows() -> list[QualityMeasurement]:
    """Make rows that would fire both exposure rules.

    Returns
    -------
    rows : `list` [`QualityMeasurement`]
        A peak at 2 times the room, and a sky noise far below the read noise.
    """
    return [
        _row("stacking.group_brightest_star_peak_fraction", 2.0, level="stack"),
        _row("frame.sky_noise_e", 1.5, version=3),
        _row("frame.read_noise_e", 3.0, version=2),
    ]


def test_underexposed_is_quiet_when_overexposed_fired_for_the_setting() -> None:
    """One setting is never told both to shorten and to lengthen."""
    statements = _judge(_clipped_and_read_noise_limited_rows())
    assert len(_of_rule(statements, "overexposed_setting")) == 1
    assert _of_rule(statements, "underexposed_setting") == []


def test_the_underexposed_silence_does_not_depend_on_rule_order() -> None:
    """Passing the rules with underexposed first gives the same answer."""
    rules = sorted(RESULT_QUALITY_RULES, key=lambda rule: rule.name != "underexposed_setting")
    assert rules[0].name == "underexposed_setting"
    statements = _judge(_clipped_and_read_noise_limited_rows(), rules=rules)
    assert len(_of_rule(statements, "overexposed_setting")) == 1
    assert _of_rule(statements, "underexposed_setting") == []


def test_underexposed_still_speaks_when_the_peak_is_within_the_ceiling() -> None:
    """A peak of 0.5 of the room does not silence the lengthen advice."""
    rows = _clipped_and_read_noise_limited_rows()
    rows[0] = _row("stacking.group_brightest_star_peak_fraction", 0.5, level="stack")
    statements = _judge(rows)
    assert _of_rule(statements, "overexposed_setting") == []
    assert len(_of_rule(statements, "underexposed_setting")) == 1


def test_frame_readings_use_the_median_over_frames() -> None:
    """The reading of a frame metric is the median over the frames."""
    rows = [_row("frame.star_elongation", value) for value in (1.0, 1.5, 1.6)]
    statement = _of_rule(_judge(rows), "trailed_stars")[0]
    assert "1.50" in statement.message
    assert len(statement.evidence) == 3


def test_evidence_lists_the_row_furthest_beyond_the_limit_first() -> None:
    """The stretched frame comes first and the frame within the limit last."""
    rows = [_row("frame.star_elongation", value) for value in (1.0, 1.6, 1.9, 1.5)]
    statement = _of_rule(_judge(rows), "trailed_stars")[0]
    by_id = {row.row_id: row.value for row in rows}
    assert [by_id[reference.row_id] for reference in statement.evidence] == [1.9, 1.6, 1.5, 1.0]


def test_only_the_newest_row_of_a_subject_counts() -> None:
    """A re-measurement of the same frame replaces the older row."""
    old = _row("frame.star_elongation", 1.6, subject_id="T/f1", minutes=0)
    new = _row("frame.star_elongation", 1.0, subject_id="T/f1", minutes=5)
    assert _of_rule(_judge([old, new]), "trailed_stars") == []


def test_offset_rule_follows_the_stored_self_check() -> None:
    """A failed stored check warns and cites the limit the check used."""
    limit = QualityLimit(
        value=0.2, unit="fraction", tier=LimitTier.VALIDATED_DATASET, derivation="d", registerEntry="STK-22"
    )
    failed = _row(
        "stacking.gate_raw_frame_clipping", 0.35, level="stack", check_outcome="failed", check_limit=limit
    )
    statement = _of_rule(_judge([failed]), "offset_too_low")[0]
    assert statement.kind == StatementKind.WARNING
    assert limit in statement.limits
    passed = _row(
        "stacking.gate_raw_frame_clipping", 0.01, level="stack", check_outcome="passed", check_limit=limit
    )
    assert _of_rule(_judge([passed]), "offset_too_low") == []


def test_flat_noise_limits_stack_counts_flats_to_take() -> None:
    """A flat adding 30% of stack noise asks for more flats."""
    rows = [
        _row("stacking.flat_noise_in_aperture_stack_unit", 0.3, level="stack"),
        _row("stacking.empty_aperture_noise_stack_unit", 1.0, level="stack", version=3),
        _row("stacking.flat_frame_count", 20.0, level="stack"),
    ]
    statement = _of_rule(_judge(rows), "flat_noise_limits_stack")[0]
    # Variance share 0.09, aim 0.01: 20 * 0.09 / 0.01 = 180 flats, so 160 more.
    assert statement.proposed_action.frame_count == 160
    assert statement.proposed_action.calibration_frame_type == "flat"
    assert statement.expected_effect.noise_change_fraction < 0
    assert len(statement.evidence) == 3


def test_master_flat_noisy_uses_the_register_limit() -> None:
    """A master flat at 1% noise from 10 flats needs 40 flats, 30 more."""
    rows = [
        _row("stacking.flat_noise_fraction", 0.01, level="stack"),
        _row("stacking.flat_frame_count", 10.0, level="stack"),
    ]
    statement = _of_rule(_judge(rows), "master_flat_noisy")[0]
    assert statement.proposed_action.frame_count == 30


def test_rejected_fraction_warns_at_the_limit_and_not_below_it() -> None:
    """A rejected share of 15% or more warns; 14.9% does not."""
    at_limit = _row("stacking.rejected_pixel_fraction", 0.15, level="stack")
    statement = _of_rule(_judge([at_limit]), "stack_rejected_fraction_high")[0]
    assert statement.kind == StatementKind.WARNING
    assert statement.action_class == ActionClass.DATA_SELECTION
    assert statement.limits[0].register_entry == "STK-24"
    assert "15.0%" in statement.message
    assert [reference.row_id for reference in statement.evidence] == [at_limit.row_id]
    below = _row("stacking.rejected_pixel_fraction", 0.149, level="stack")
    assert _of_rule(_judge([below]), "stack_rejected_fraction_high") == []


def test_sharpness_warns_above_the_ratio_limit_and_not_at_it() -> None:
    """Stars 1.3 times the predicted width warn; exactly 1.2 times does not."""
    wide = [
        _row("stacking.stacked_fwhm_px", 3.9, level="stack"),
        _row("stacking.expected_stack_fwhm_px", 3.0, level="stack", version=2),
    ]
    statement = _of_rule(_judge(wide), "stack_sharpness_poor")[0]
    assert statement.kind == StatementKind.WARNING
    assert statement.limits[0].register_entry == "STK-25"
    assert "1.30" in statement.message
    assert len(statement.evidence) == 2
    at_limit = [
        _row("stacking.stacked_fwhm_px", 3.6, level="stack"),
        _row("stacking.expected_stack_fwhm_px", 3.0, level="stack", version=2),
    ]
    assert _of_rule(_judge(at_limit), "stack_sharpness_poor") == []


def test_sharpness_makes_no_ratio_from_a_zero_predicted_width() -> None:
    """A predicted width of zero gives no ratio, so no warning and no error."""
    rows = [
        _row("stacking.stacked_fwhm_px", 3.0, level="stack"),
        _row("stacking.expected_stack_fwhm_px", 0.0, level="stack", version=2),
    ]
    assert _of_rule(_judge(rows), "stack_sharpness_poor") == []


def test_sharpness_ignores_a_prediction_of_the_old_definition() -> None:
    """A version-1 prediction asks for a restack, not a warning."""
    rows = [
        _row("stacking.stacked_fwhm_px", 3.9, level="stack"),
        _row("stacking.expected_stack_fwhm_px", 3.0, level="stack", version=1),
    ]
    statements = _of_rule(_judge(rows), "stack_sharpness_poor")
    assert [statement.kind for statement in statements] == [StatementKind.INSUFFICIENT_DATA]


def test_the_copied_stack_limits_agree_with_the_stacking_pipeline() -> None:
    """The rule table's copies equal the limits the stacker applies."""
    from astrometricslib.pipelines.stacking.post_processing.stack_quality import (
        DEFAULT_FWHM_DEGRADATION_RATIO,
        DEFAULT_REJECTED_FRACTION_FLAG_THRESHOLD,
    )

    # The library's limits are declared parameters; compare their defaults.
    library_rejected_limit = DEFAULT_REJECTED_FRACTION_FLAG_THRESHOLD.default
    library_sharpness_limit = DEFAULT_FWHM_DEGRADATION_RATIO.default
    assert REJECTED_PIXEL_FRACTION_LIMIT.default == library_rejected_limit
    assert STACK_SHARPNESS_RATIO_LIMIT.default == library_sharpness_limit
    limits = {rule.name: rule.limits[0].value for rule in RESULT_QUALITY_RULES if rule.limits}
    assert limits["stack_rejected_fraction_high"] == library_rejected_limit
    assert limits["stack_sharpness_poor"] == library_sharpness_limit


def test_missing_metric_gives_insufficient_data_that_names_it() -> None:
    """With no rows, each plain rule says what is missing and how to get it."""
    statements = _judge([])
    assert {statement.rule for statement in statements} == PLAIN_RULE_NAMES
    assert all(statement.kind == StatementKind.INSUFFICIENT_DATA for statement in statements)
    overexposed = _of_rule(statements, "overexposed_setting")[0]
    assert "stacking.group_brightest_star_peak_fraction" in overexposed.reason
    assert "Stack the target again" in overexposed.reason


def test_other_definition_version_is_not_used() -> None:
    """A row of another definition version is refused; remeasure."""
    row = _row("frame.star_elongation", 2.0, version=9)
    statement = _of_rule(_judge([row]), "trailed_stars")[0]
    assert statement.kind == StatementKind.INSUFFICIENT_DATA
    assert "Remeasure" in statement.reason
    assert [reference.row_id for reference in statement.evidence] == [row.row_id]


def test_not_measured_row_gives_its_reason() -> None:
    """A not-measured row is not used as a number; its reason is passed on."""
    row = _row(
        "stacking.group_brightest_star_peak_fraction",
        None,
        level="stack",
        status="not_measured",
        reason="estimate beyond the checked range",
    )
    statement = _of_rule(_judge([row]), "overexposed_setting")[0]
    assert statement.kind == StatementKind.INSUFFICIENT_DATA
    assert "estimate beyond the checked range" in statement.reason


def test_subset_stack_rows_are_ignored() -> None:
    """Rows of a subset stack never stand in for the library stack."""
    row = _row("stacking.group_brightest_star_peak_fraction", 5.0, level="stack", variant="subset-a")
    statement = _of_rule(_judge([row]), "overexposed_setting")[0]
    assert statement.kind == StatementKind.INSUFFICIENT_DATA


def test_stack_rows_join_a_setting_through_the_subject_map() -> None:
    """Stack rows with no setting id use the caller's subject map."""
    row = _row(
        "stacking.group_brightest_star_peak_fraction", 2.0, level="stack", setting_id=None, subject_id="T/g60"
    )
    statements = _judge([row], subject_capture_settings={"T/g60": 1})
    statement = _of_rule(statements, "overexposed_setting")[0]
    assert statement.kind == StatementKind.WARNING
    assert statement.capture_setting == _SETTING


@pytest.mark.parametrize(
    ("version", "filter_name", "elongation", "warns"),
    [
        (1, "L", 1.22, True),
        (2, "L", 1.22, False),
        (2, "L", 1.27, True),
        (2, None, 1.27, False),
        (2, None, 1.35, True),
    ],
)
def test_stretched_stars_are_judged_by_the_limit_of_their_measurement(
    version: int, filter_name: str | None, elongation: float, warns: bool
) -> None:
    """The earlier fits had one limit; now a color camera has its own."""
    setting = _SETTING.model_copy(update={"filter_name": filter_name})
    rows = [_row("frame.star_elongation", elongation, version=version)]
    statements = _of_rule(judge_results(rows, capture_settings={1: setting}), "trailed_stars")
    assert [statement.kind for statement in statements] == [StatementKind.WARNING] * warns


def test_frames_measured_in_two_ways_are_not_judged_together() -> None:
    """Only the present numbers count once some frames have them."""
    rows = [
        *(_row("frame.star_elongation", 1.6, version=1) for _ in range(5)),
        *(_row("frame.star_elongation", 1.1, version=2) for _ in range(3)),
    ]
    statements = _of_rule(_judge(rows), "trailed_stars")
    assert StatementKind.WARNING not in {statement.kind for statement in statements}


def test_limits_override_replaces_the_rule_limits() -> None:
    """A caller's limit changes when the rule fires."""
    rows = [_row("frame.star_elongation", 1.1)]
    assert _of_rule(_judge(rows), "trailed_stars") == []
    tighter = QualityLimit(value=1.05, unit="", tier=LimitTier.OWN_BASELINE, derivation="own best nights")
    statements = _judge(rows, limits_override={"trailed_stars": [tighter]})
    assert _of_rule(statements, "trailed_stars")[0].kind == StatementKind.WARNING


def test_row_without_row_id_is_refused() -> None:
    """A measurement that was not read back from the store cannot be cited."""
    row = _row("frame.star_elongation", 2.0).model_copy(update={"row_id": None})
    with pytest.raises(ValueError, match="row_id"):
        _judge([row])


def test_ordering_puts_warnings_first_and_missing_data_last() -> None:
    """Warnings come first, then recommendations, then missing data."""
    rows = [
        _row("stacking.group_brightest_star_peak_fraction", 2.0, level="stack"),
        _row("frame.star_elongation", 1.5),
        _row("frame.sky_noise_e", 1.5, version=3),
        _row("frame.read_noise_e", 3.0, version=2),
    ]
    statements = _judge(rows)
    kinds = [statement.kind for statement in statements]
    assert kinds == sorted(kinds, key=["warning", "recommendation", "constraint", "insufficient_data"].index)
    assert statements[0].rule == "overexposed_setting"
    assert statements[1].rule == "trailed_stars"
    assert statements == order_statements(reversed(statements))


def test_needs_attention_counts_warnings_and_finds_the_worst() -> None:
    """The count is of warnings only; the worst severity is the most severe."""
    rows = [
        _row("stacking.group_brightest_star_peak_fraction", 2.0, level="stack"),
        _row("frame.star_elongation", 1.5),
    ]
    attention = needs_attention(_judge(rows))
    assert attention.warning_count == 2
    assert attention.worst_severity == Severity.WARNING
    assert needs_attention([]).warning_count == 0
    assert needs_attention([]).worst_severity is None


_CALIBRATION_GATES = {
    "dark_zero_pixel_fraction": 0.96,
    "bias_zero_pixel_fraction": 0.96,
    "dark_light_leak": 8.0,
    "dark_level": 7.5,
    "bias_level": 9.0,
    "dark_noise": 0.4,
    "bias_noise": 0.35,
    "calibration_frame_count": 1.0,
}


def _gate_row(name: str, value: float | None, outcome: str) -> QualityMeasurement:
    """Build the stored row of one of the stack's calibration gates.

    Returns
    -------
    row : `QualityMeasurement`
        A stack-level row with the check outcome. A gate that was not
        checked has no value and is stored ``not_measured``.
    """
    limit = (
        QualityLimit(
            value=0.001, unit="", tier=LimitTier.DESIGN_ESTIMATE, derivation="d", registerEntry="STK-47"
        )
        if outcome != "not_checked"
        else None
    )
    return _row(
        f"stacking.gate_{name}",
        value,
        level="stack",
        check_outcome=outcome,
        check_limit=limit,
        status="measured" if value is not None else "not_measured",
        reason="" if value is not None else "the frames were not measured",
    )


def test_a_cut_off_dark_set_is_named_with_the_offset_advice() -> None:
    """Dark frames cut off at zero ask to raise the offset and retake."""
    rows = [_gate_row("dark_zero_pixel_fraction", 0.96, "failed"), _gate_row("dark_level", 0.5, "passed")]
    (statement,) = _of_rule(_judge(rows), "retake_bad_calibration_set")
    assert statement.kind == StatementKind.RECOMMENDATION
    assert statement.action_class == ActionClass.CALIBRATION
    assert "96%" in statement.message
    assert "offset raised" in statement.message
    assert statement.proposed_action.calibration_frame_type == "dark"
    assert [reference.row_id for reference in statement.evidence] == [rows[0].row_id]


def test_the_offset_advice_is_not_repeated_when_offset_too_low_fires() -> None:
    """When the lights are cut off too, the offset advice is given once."""
    limit = QualityLimit(
        value=0.2, unit="fraction", tier=LimitTier.VALIDATED_DATASET, derivation="d", registerEntry="STK-22"
    )
    rows = [
        _gate_row("dark_zero_pixel_fraction", 0.96, "failed"),
        _row(
            "stacking.gate_raw_frame_clipping", 0.35, level="stack", check_outcome="failed", check_limit=limit
        ),
    ]
    statements = _judge(rows)
    assert len(_of_rule(statements, "offset_too_low")) == 1
    (statement,) = _of_rule(statements, "retake_bad_calibration_set")
    assert "offset" not in statement.message
    assert "Retake the darks" in statement.message


def test_a_light_struck_dark_asks_to_remove_the_frames() -> None:
    """A light leak asks to remove the struck frames, not raise the offset."""
    (statement,) = _of_rule(
        _judge([_gate_row("dark_light_leak", 8.0, "failed")]), "retake_bad_calibration_set"
    )
    assert "Remove the struck dark frames" in statement.message
    assert "offset" not in statement.message


def test_a_thin_set_asks_for_more_frames() -> None:
    """A failed frame count gate asks to take more frames."""
    (statement,) = _of_rule(
        _judge([_gate_row("calibration_frame_count", 1.0, "failed")]), "retake_bad_calibration_set"
    )
    assert "Take more frames" in statement.message


def test_several_conditions_make_one_statement_that_names_each() -> None:
    """Every failed gate is named once, and the plain message stays short."""
    rows = [_gate_row(name, value, "failed") for name, value in _CALIBRATION_GATES.items()]
    (statement,) = _of_rule(_judge(rows), "retake_bad_calibration_set")
    assert len(statement.evidence) == len(rows)
    assert statement.message.count("; ") >= len(rows) - 1


def test_passed_and_unchecked_gates_make_no_statement() -> None:
    """A set whose checks passed, or could not run, is not called bad."""
    rows = [
        _gate_row("dark_zero_pixel_fraction", 0.0, "passed"),
        _gate_row("dark_level", None, "not_checked"),
    ]
    assert _of_rule(_judge(rows), "retake_bad_calibration_set") == []


def test_a_stack_with_no_calibration_gate_rows_says_the_data_are_missing() -> None:
    """Old stacks have no such rows until they are stacked again."""
    row = _row("stacking.flat_frame_count", 20.0, level="stack")
    (statement,) = _of_rule(_judge([row]), "retake_bad_calibration_set")
    assert statement.kind == StatementKind.INSUFFICIENT_DATA
    assert "None of the 8 metrics" in statement.reason


def test_a_gate_row_of_another_definition_version_is_not_used() -> None:
    """A row measured under version 2 of a gate says to remeasure."""
    row = _gate_row("dark_zero_pixel_fraction", 0.96, "failed").model_copy(update={"definition_version": 2})
    (statement,) = _of_rule(_judge([row]), "retake_bad_calibration_set")
    assert statement.kind == StatementKind.INSUFFICIENT_DATA
