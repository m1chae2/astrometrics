"""Tests of what exposures would add: the range and the rule."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from backend.services.observatory.outlook import noise_words, outlook


@pytest.mark.parametrize(
    ("ratio", "expected"),
    [(0.76, ("range", 20, 30)), (0.69, ("range", 25, 35)), (0.94, ("under", None, 10))],
)
def test_the_forecast_is_given_as_a_range(ratio: float, expected: tuple) -> None:
    """Ten points around it, rounded to 5; a small one is under 10."""
    assert noise_words(ratio) == expected


def _target(stack_exposure_s: float) -> SimpleNamespace:
    """Make a target with one stack of ten frames.

    Returns
    -------
    target : `SimpleNamespace`
        With `stacks` and `frames`.
    """
    made = datetime(2026, 6, 1, tzinfo=UTC)
    stack = SimpleNamespace(
        filter="Luminance", configuration_id="c", created_at=made, exposure_s=10 * stack_exposure_s
    )
    capture = SimpleNamespace(exposure_s=stack_exposure_s, filter="Luminance", started_at=made)
    return SimpleNamespace(
        stacks=[stack], frames=[SimpleNamespace(configuration_id="c", capture=capture)] * 10
    )


def _astrometrics(forecast: object) -> SimpleNamespace:
    """Make a science library that answers with one forecast.

    Returns
    -------
    astrometrics : `SimpleNamespace`
        With `processing.stacking.check_frames`.
    """
    stacking = SimpleNamespace(check_frames=lambda target, planned: SimpleNamespace(forecast=forecast))
    return SimpleNamespace(processing=SimpleNamespace(stacking=stacking))


def test_a_range_is_given_only_for_the_stacks_own_exposure_length() -> None:
    """Another length, or lengths mixed, show only the two times."""
    library = _astrometrics(SimpleNamespace(exposure_s=1200.0, noise_ratio=0.76))
    same = outlook(library, _target(60.0), "c", [("Luminance", 60.0, 10)]).lines[0]
    assert (same.have_s, same.with_s, same.result, same.low, same.high) == (600.0, 1200.0, "range", 20, 30)
    other = outlook(library, _target(60.0), "c", [("Luminance", 120.0, 5)]).lines[0]
    assert (other.have_s, other.result) == (600.0, None)
    mixed = outlook(library, _target(60.0), "c", [("Luminance", 60.0, 5), ("Luminance", 30.0, 10)]).lines[0]
    assert mixed.result is None


def test_with_no_stack_they_are_the_first_pictures() -> None:
    """Also for a target the library does not hold."""
    line = outlook(_astrometrics(None), _target(60.0), "c", [("Ha", 60.0, 10)]).lines[0]
    assert (line.have_s, line.with_s, line.result) == (None, 600.0, "first")
    assert outlook(_astrometrics(None), None, None, [("Ha", 60.0, 10)]).lines[0].result == "first"
