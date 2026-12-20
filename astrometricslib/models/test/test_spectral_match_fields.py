"""Purpose: Tests for the spectral-match numbers on the star models.

Description: How far a spectrum's best reference type is from it, and how
much closer that reference is than the runner-up (in RMS, the root-mean-square
difference), are worked out by `rms_gap_to_second_best` and
`rms_gap_to_next_class`. The functions make no verdict from them. The limits
the checks compare them with (`AMBIGUOUS_RMS_GAP`,
`DIFFERS_FROM_CATALOG_LETTER_STEPS`) are defined once in `stellar_source`.
"""

import math

import pytest

from astrometricslib.models.stellar_source import (
    AMBIGUOUS_RMS_GAP,
    DIFFERS_FROM_CATALOG_LETTER_STEPS,
    FIT_RMS_FLOOR,
    POOR_FIT_FACTOR,
    is_rms_gap_ambiguous,
    ladder_position,
    poor_fit_limit,
    rms_gap_to_next_class,
    rms_gap_to_second_best,
    types_differ_on_ladder,
)


def test_the_ladder_places_a_type_by_class_and_subtype() -> None:
    """A3V sits at 23 and G2V at 42; a carbon star is off the ladder."""
    assert ladder_position("A3V") == 23
    assert ladder_position("G2V") == 42
    assert ladder_position("K") == 55
    assert ladder_position("B9.5V") == pytest.approx(19.5)
    assert ladder_position("A5V+M3") == 25
    assert ladder_position("C5") is None
    assert ladder_position(None) is None


def test_the_gap_to_the_second_best_is_a_difference_in_rms_whatever_the_order() -> None:
    """The gap is the second-smallest RMS minus the smallest, in RMS units."""
    gap = rms_gap_to_second_best([0.063, 0.06, 0.2])
    assert gap == pytest.approx(0.003)
    assert is_rms_gap_ambiguous(gap) is True
    clear = rms_gap_to_second_best([0.05, 0.09])
    assert clear == pytest.approx(0.04)
    assert is_rms_gap_ambiguous(clear) is False


def test_with_fewer_than_two_candidates_there_is_no_gap_and_no_verdict() -> None:
    """No gap is `None`, which is not the same as "clearly separated"."""
    assert rms_gap_to_second_best([]) is None
    assert rms_gap_to_second_best([0.1]) is None
    assert is_rms_gap_ambiguous(None) is None


def test_the_gap_to_the_next_class_skips_same_class_neighbours() -> None:
    """The next class is the best candidate with a different class letter."""
    scores = [("K7V", 0.051), ("K5V", 0.05), ("M0V", 0.2), ("G8V", 0.15)]
    assert rms_gap_to_second_best(rms for _, rms in scores) == pytest.approx(0.001)
    gap = rms_gap_to_next_class(scores)
    assert gap == pytest.approx(0.10)
    assert is_rms_gap_ambiguous(gap) is False
    assert is_rms_gap_ambiguous(rms_gap_to_next_class([("G0V", 0.05), ("F8V", 0.06)])) is True


def test_with_one_class_compared_there_is_no_class_gap() -> None:
    """No other class means `None`, not "clearly separated"."""
    assert rms_gap_to_next_class([("K5V", 0.05), ("K7V", 0.06)]) is None
    assert rms_gap_to_next_class([]) is None


def test_a_gap_is_ambiguous_only_below_the_single_ambiguity_limit() -> None:
    """A gap at `AMBIGUOUS_RMS_GAP` is not ambiguous; just under it is."""
    assert is_rms_gap_ambiguous(AMBIGUOUS_RMS_GAP.default) is False
    assert is_rms_gap_ambiguous(AMBIGUOUS_RMS_GAP.default * 0.99) is True
    assert is_rms_gap_ambiguous(0.0) is True


def test_types_differ_on_ladder_needs_both_types_on_the_ladder() -> None:
    """M2 vs A0V differs; A3V vs A0V agrees; a missing type gives None."""
    assert types_differ_on_ladder("M2", "A0V") is True
    assert types_differ_on_ladder("A3V", "A0V") is False
    assert types_differ_on_ladder("Unknown", "A0V") is None
    assert types_differ_on_ladder("A3V", "") is None
    assert types_differ_on_ladder("A", "A9V") is False


def test_the_catalog_gate_needs_the_same_class_letter() -> None:
    """Any class letter difference differs; the subtype does not matter."""
    assert DIFFERS_FROM_CATALOG_LETTER_STEPS.default == pytest.approx(0.0)
    assert types_differ_on_ladder("K0V", "F8V") is True
    assert types_differ_on_ladder("A3V", "B9V") is True  # one letter apart
    assert types_differ_on_ladder("G", "G9V") is False
    assert types_differ_on_ladder("Be", "B9V") is False  # the subtype and the "e" are not compared


def test_the_poor_fit_limit_grows_with_the_noise_and_is_none_without_it() -> None:
    """The limit is the factor times the floor and the noise in quadrature."""
    expected = POOR_FIT_FACTOR.default * math.hypot(FIT_RMS_FLOOR.default, 0.18)
    assert poor_fit_limit(0.18) == pytest.approx(expected)
    assert poor_fit_limit(0.0) == pytest.approx(POOR_FIT_FACTOR.default * FIT_RMS_FLOOR.default)
    assert poor_fit_limit(0.18) > poor_fit_limit(0.01)
    assert poor_fit_limit(None) is None
    assert poor_fit_limit(float("nan")) is None
