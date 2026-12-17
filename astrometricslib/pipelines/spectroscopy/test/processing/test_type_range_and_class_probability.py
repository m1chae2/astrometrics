"""Purpose: Test the 68% type range and the class probability of a spectrum.

Description: `type_range_and_class_probability` turns the template scores into
a probability for each main-sequence reference, then gives the shortest run of
neighboring references holding 68% of it and the probability of the best
reference's class letter. These tests check the rule on hand-made scores
whose answer can be worked out by hand, the edge cases, and the evidence the
fitted temperature records.
"""

import math

import pytest

from astrometricslib.models.tuned_parameter import EvidenceStatus, ParameterSource
from astrometricslib.pipelines.spectroscopy.processing.spectral_classifier import (
    TYPE_PROBABILITY_TEMPERATURE,
    TYPE_RANGE_PROBABILITY,
    type_range_and_class_probability,
)


def ranked(scores: dict[str, float]) -> list[dict[str, object]]:
    """Write reference scores as ``ranked_types`` entries, closest first.

    Parameters
    ----------
    scores : `dict` [`str`, `float`]
        The relative RMS of each reference label.

    Returns
    -------
    ranked_types : `list` [`dict`]
        One entry per reference with ``"spectral_type"`` and ``"rms"``.
    """
    return [
        {"spectral_type": label, "rms": rms}
        for label, rms in sorted(scores.items(), key=lambda item: item[1])
    ]


def test_the_probabilities_follow_the_documented_rule() -> None:
    """Verify a three-reference case worked out by hand.

    Scores 0.05, 0.06 and 0.10 give costs 0, 0.2 and 1.0 (each RMS over the
    best, minus 1). With T = 0.54 the weights are 1, exp(-0.2 / 0.54) and
    exp(-1 / 0.54), so the best holds about 54%, too little alone; the best
    two hold about 92%, so the range is G0 to G2. All three are G stars, so
    the class probability is 1.
    """
    type_range, class_probability = type_range_and_class_probability(
        ranked({"G0V": 0.05, "G2V": 0.06, "G5V": 0.10})
    )

    temperature = TYPE_PROBABILITY_TEMPERATURE.default
    weights = [1.0, math.exp(-0.2 / temperature), math.exp(-1.0 / temperature)]
    assert weights[0] / sum(weights) < TYPE_RANGE_PROBABILITY.default
    assert (weights[0] + weights[1]) / sum(weights) >= TYPE_RANGE_PROBABILITY.default
    assert type_range == ("G0", "G2")
    assert class_probability == pytest.approx(1.0)


def test_a_clear_best_reference_gives_a_one_type_range() -> None:
    """Verify a reference far ahead of the rest is the whole range."""
    type_range, class_probability = type_range_and_class_probability(
        ranked({"A0V": 0.02, "A2V": 0.08, "B9V": 0.09, "F0V": 0.2})
    )

    assert type_range == ("A0", "A0")
    assert class_probability is not None
    assert class_probability > 0.9


def test_a_tie_across_a_class_boundary_spans_both_classes_and_splits_the_letter() -> None:
    """Verify two equal references of different letters share the probability.

    A7V and F0V fit equally and every other reference is far worse, so each
    holds about half. One alone is below 68%, so the range runs from A7 to F0,
    and the best letter (A, the earlier of the tie) has about half.
    """
    type_range, class_probability = type_range_and_class_probability(
        ranked({"A7V": 0.03, "F0V": 0.03, "K0V": 0.5})
    )

    assert type_range == ("A7", "F0")
    assert class_probability == pytest.approx(0.5, abs=0.01)


def test_the_range_runs_along_the_ladder_and_includes_uncompared_rungs_between() -> None:
    """Verify the range is a run of neighboring rungs, earlier type first."""
    type_range, _ = type_range_and_class_probability(ranked({"K5V": 0.03, "K2V": 0.03}))

    assert type_range == ("K2", "K5")


def test_references_off_the_ladder_and_missing_scores_are_ignored() -> None:
    """Verify a giant reference or an entry without a score changes nothing."""
    with_extras = ranked({"G0V": 0.05, "G2V": 0.06, "G5V": 0.10, "K0III": 0.01})
    with_extras.append({"spectral_type": "M0V", "rms": None})

    assert type_range_and_class_probability(with_extras) == type_range_and_class_probability(
        ranked({"G0V": 0.05, "G2V": 0.06, "G5V": 0.10})
    )


def test_no_scores_give_no_range_and_no_probability() -> None:
    """Verify an unclassified result gives neither value."""
    assert type_range_and_class_probability([]) == (None, None)


def test_the_temperature_records_its_measurement() -> None:
    """Verify the fitted temperature is a measured value with its sample."""
    assert TYPE_PROBABILITY_TEMPERATURE.default == pytest.approx(0.54)
    assert TYPE_PROBABILITY_TEMPERATURE.source is ParameterSource.TUNED_PARAMETER
    assert TYPE_PROBABILITY_TEMPERATURE.status is EvidenceStatus.MEASURED
    assert any("2026-12-16" in entry for entry in TYPE_PROBABILITY_TEMPERATURE.measured_on)
    assert TYPE_RANGE_PROBABILITY.default == pytest.approx(0.68)
