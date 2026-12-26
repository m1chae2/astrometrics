"""Purpose: Check every quality rule for plain wording.

Description: The user interface shows only the plain message of a statement
(issue #96). These checks walk `SESSION_RULES`, the one list of every
rule, so a new rule cannot be added without plain wording:

* every rule has a plain template;
* the template uses no statistics term, has at most two sentences, and each
  sentence stays short (about 20 words; the limit here is 30, because a
  placeholder stands for a short phrase);
* a design-estimate rule that gives a finding or advice (not a note about
  missing data) uses a forecast or best-guess word.
"""

import re

import pytest

from wayfindinglib.models.quality.rule import QualityRule
from wayfindinglib.models.quality.statements import Confidence, StatementKind
from wayfindinglib.observatory.performance.nights.session_rules import SESSION_RULES
from wayfindinglib.test.plain_wording_support import (
    FORECAST_WORDS,
    MAXIMUM_SENTENCES,
    banned_terms_in,
    sentences_of,
)

MAXIMUM_WORDS_PER_SENTENCE = 30
"""The most words a plain sentence may have (a placeholder counts as one)."""

MAXIMUM_WORDS_IN_ALL = 50
"""The most words a whole plain message may have."""


def _word_count(text: str) -> int:
    """Count the words of a template, a placeholder counting as one word.

    Returns
    -------
    count : `int`
        The number of whitespace-separated words.
    """
    return len(text.split())


@pytest.mark.parametrize("rule", SESSION_RULES, ids=lambda rule: rule.name)
def test_every_rule_has_plain_wording(rule: QualityRule) -> None:
    """Every rule of every table has a plain template."""
    assert rule.plain_wording.strip(), rule.name


@pytest.mark.parametrize("rule", SESSION_RULES, ids=lambda rule: rule.name)
def test_plain_wording_avoids_statistics_terms(rule: QualityRule) -> None:
    """The plain template uses none of the banned statistics terms."""
    assert banned_terms_in(rule.plain_wording) == [], rule.name


@pytest.mark.parametrize("rule", SESSION_RULES, ids=lambda rule: rule.name)
def test_plain_wording_is_short(rule: QualityRule) -> None:
    """The plain template has at most two sentences of about 20 words."""
    sentences = sentences_of(rule.plain_wording)
    assert 1 <= len(sentences) <= MAXIMUM_SENTENCES, rule.name
    assert all(_word_count(sentence) <= MAXIMUM_WORDS_PER_SENTENCE for sentence in sentences), rule.name
    assert _word_count(rule.plain_wording) <= MAXIMUM_WORDS_IN_ALL, rule.name


@pytest.mark.parametrize("rule", SESSION_RULES, ids=lambda rule: rule.name)
def test_design_estimates_use_forecast_words(rule: QualityRule) -> None:
    """A design-estimate finding hedges: it says it is a forecast."""
    if (
        rule.confidence != Confidence.DESIGN_ESTIMATE
        or rule.statement_kind == StatementKind.INSUFFICIENT_DATA
    ):
        pytest.skip("only design-estimate findings and advice need a forecast word")
    lowered = rule.plain_wording.lower()
    assert any(word in lowered for word in FORECAST_WORDS), rule.name


@pytest.mark.parametrize("rule", SESSION_RULES, ids=lambda rule: rule.name)
def test_plain_wording_has_no_unbalanced_braces(rule: QualityRule) -> None:
    """Every placeholder is a closed ``{name}`` or ``{name:format}``."""
    for placeholder in re.findall(r"\{([^{}]*)\}", rule.plain_wording):
        assert re.fullmatch(r"[a-z_]+(:[.0-9a-z]+)?", placeholder), (rule.name, placeholder)
    assert rule.plain_wording.count("{") == rule.plain_wording.count("}"), rule.name
