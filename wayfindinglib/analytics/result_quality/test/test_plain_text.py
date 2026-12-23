"""Purpose: Tests for the plain-wording helpers.

Description: Checks the hedged spectral-type phrase, the exposure phrases and
the plain message of a rule that could not be checked.
"""

import pytest

from wayfindinglib.analytics.result_quality.all_rules import ALL_RULES
from wayfindinglib.analytics.result_quality.plain_text import (
    exposure_phrases,
    format_plain,
    plain_missing_data,
    spectral_type_phrase,
)
from wayfindinglib.models.quality.statements import Confidence, StatementKind, TargetStatement
from wayfindinglib.test.plain_wording_support import assert_plain_message_is_sound


@pytest.mark.parametrize(
    ("spectral_type", "phrase"),
    [
        ("K3V", "an orange K-type star"),
        ("G2V", "a yellow G-type star"),
        ("A0", "a white A-type star"),
        ("M5", "a red M-type star"),
        ("B8", "a blue-white B-type star"),
        ("O9", "a blue O-type star"),
        ("F6", "a yellow-white F-type star"),
        ("DA", "a star of type DA"),
    ],
)
def test_a_spectral_type_is_named_by_color_and_class(spectral_type: str, phrase: str) -> None:
    """The phrase names the class letter and the color a reader can picture."""
    assert spectral_type_phrase(spectral_type) == phrase


def test_exposure_phrases_read_well_with_and_without_an_exposure() -> None:
    """A known exposure is named; an unknown one says 'these frames'."""
    assert exposure_phrases(90.0) == {"exposure_phrase": "the 90 s frames", "exposure_clause": "90 s "}
    assert exposure_phrases(None) == {"exposure_phrase": "these frames", "exposure_clause": ""}


def test_missing_data_has_a_plain_message_that_names_the_rule() -> None:
    """The plain note for a rule that could not be checked says so in words."""
    assert "calibration gap" in plain_missing_data("calibration_gap")


def test_format_plain_fails_loudly_when_a_field_is_missing() -> None:
    """A template that needs a field the caller did not pass is a bug."""
    rule = next(rule for rule in ALL_RULES if rule.name == "altitude_cost")
    with pytest.raises(KeyError):
        format_plain(rule, {})
    assert "30 degrees" in format_plain(
        rule, {"altitude_deg": 30.0, "loss_percent": 38.0, "advice_altitude_degrees": 30.0}
    )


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
