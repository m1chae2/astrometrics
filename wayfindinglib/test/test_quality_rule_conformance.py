"""Purpose: Check the rule table and the metrics this library reads.

Description: These checks keep the rules and the metric registry of the
science library in step:

* every rule has its own name, a warning or a recommendation names an action
  class, and a note about missing data names none;
* every metric of the calibration checklist and the star width is read at its
  current definition version;
* every context metric states why it exists, and every exploratory metric
  states its question and a review date that has not passed.
"""

from datetime import date

import pytest

from astrometricslib._internal.quality import MetricPurpose, MetricSpec, get_metric_registry
from wayfindinglib.models.quality.statements import ActionClass, StatementKind
from wayfindinglib.observatory.performance.nights.session_rules import SESSION_RULES
from wayfindinglib.shared.calibration_checklist import PINNED_METRIC_VERSIONS
from wayfindinglib.shared.star_definitions import (
    PRESENT_STAR_DEFINITION,
    STAR_WIDTH_ARCSEC_METRIC,
    STAR_WIDTH_PIXELS_METRIC,
)


@pytest.fixture(scope="module")
def registry() -> dict[str, MetricSpec]:
    """Read the metric registry.

    Returns
    -------
    registry : `dict` [`str`, `MetricSpec`]
        Every registered metric, by name.
    """
    declared = get_metric_registry()
    return {name: declared.get(name) for name in declared.names()}


def test_rule_names_are_unique() -> None:
    """No two rules share a name."""
    names = [rule.name for rule in SESSION_RULES]
    assert len(names) == len(set(names))


def test_action_classes_fit_the_statement_kind() -> None:
    """Warnings and recommendations name a class; the others name none."""
    for rule in SESSION_RULES:
        if rule.statement_kind in (StatementKind.WARNING, StatementKind.RECOMMENDATION):
            assert rule.action_class in set(ActionClass), rule.name
        else:
            assert rule.action_class is None, rule.name


def test_every_pinned_metric_is_registered_at_its_current_version() -> None:
    """A row of another version is not used, so a pin must not fall behind."""
    declared = get_metric_registry()
    pinned = {
        **PINNED_METRIC_VERSIONS,
        STAR_WIDTH_ARCSEC_METRIC: PRESENT_STAR_DEFINITION,
        STAR_WIDTH_PIXELS_METRIC: PRESENT_STAR_DEFINITION,
    }
    for name, version in pinned.items():
        assert name in declared.row_names(), name
        assert declared.get(name).definition_version == version, (
            f"{name}: check what changed, then move the pin."
        )


def test_every_context_metric_states_a_reason(registry: dict[str, MetricSpec]) -> None:
    """A context metric explains why it is kept."""
    for spec in registry.values():
        if spec.purpose == MetricPurpose.CONTEXT:
            assert spec.purpose_reason.strip(), spec.name


def test_every_exploratory_metric_has_a_question_and_a_future_review_date(
    registry: dict[str, MetricSpec],
) -> None:
    """An exploratory metric is promoted or removed by its review date."""
    for spec in registry.values():
        if spec.purpose == MetricPurpose.EXPLORATORY:
            assert spec.exploratory_question.strip(), spec.name
            assert spec.review_date is not None and spec.review_date >= date.today(), (
                f"{spec.name} is past its review date {spec.review_date}: promote it or remove it"
            )
