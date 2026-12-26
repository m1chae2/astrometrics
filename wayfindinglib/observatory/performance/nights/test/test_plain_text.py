"""Purpose: Tests for the plain-wording helpers.

Description: Checks the plain message of a rule that could not be checked.
"""

import pytest

from wayfindinglib.models.quality.statements import Confidence, StatementKind, TargetStatement
from wayfindinglib.observatory.performance.nights.plain_text import (
    format_plain,
    plain_missing_data,
)
from wayfindinglib.observatory.performance.nights.session_rules import SESSION_RULES_BY_NAME
from wayfindinglib.test.plain_wording_support import assert_plain_message_is_sound


def test_missing_data_has_a_plain_message_that_names_the_rule() -> None:
    """The plain note for a rule that could not be checked says so in words."""
    assert "focus drift" in plain_missing_data("focus_drift")


def test_format_plain_fails_loudly_when_a_field_is_missing() -> None:
    """A template that needs a field the caller did not pass is a bug."""
    rule = SESSION_RULES_BY_NAME["guiding_above_limit"]
    with pytest.raises(KeyError):
        format_plain(rule, {})
    assert "1.20 arcsec" in format_plain(rule, {"error": 1.2, "limit": 0.9})


def test_a_plain_message_check_catches_a_number_the_technical_text_lacks() -> None:
    """The shared check refuses a plain number the technical text lacks."""
    bad = TargetStatement(
        rule="x",
        kind=StatementKind.CONSTRAINT,
        message="The sky is bright.",
        plain_message="The sky is 7 times brighter.",
        confidence=Confidence.MEASURED,
    )
    with pytest.raises(AssertionError):
        assert_plain_message_is_sound(bad)
    with pytest.raises(AssertionError):
        assert_plain_message_is_sound(bad.model_copy(update={"plain_message": "The RMS is bright."}))
    with pytest.raises(AssertionError):
        assert_plain_message_is_sound(bad.model_copy(update={"plain_message": ""}))
