"""Tests for the cut of an Ekos record.

`night_history` holds the helpers that cut an Ekos session record to the
sections a reader asked for.
"""

from pydantic import BaseModel

from wayfindinglib.observatory.performance.nights.night_history import sample_evenly, to_plain


class _Analysis(BaseModel):
    """A small stand-in for a nightly analysis."""

    flagged: bool


def test_to_plain_turns_models_and_nested_data_into_plain_data() -> None:
    """Models, tuples and nested dicts become plain JSON-safe data."""
    assert to_plain({"a": (_Analysis(flagged=True),)}) == {"a": [{"flagged": True}]}


def test_sample_evenly_keeps_the_ends() -> None:
    """A sample keeps the first and last items and spreads the rest."""
    assert sample_evenly(list(range(10)), 4) == [0, 3, 6, 9]
    assert sample_evenly([1, 2], 5) == [1, 2]
    assert sample_evenly([1, 2, 3], 1) == [1]
