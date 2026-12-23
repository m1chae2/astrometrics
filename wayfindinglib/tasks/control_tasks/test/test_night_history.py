"""Tests for the capture analysis of a night and the cut of an Ekos record.

`night_history` holds the owner of `review.nights.get_capture`, and the
helpers that cut an Ekos session record to the sections a reader asked for.
The night analysis is replaced with a fake.
"""

from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from astrometricslib.exceptions import NotFoundError
from wayfindinglib.tasks.control_tasks import night_analysis, night_history
from wayfindinglib.tasks.control_tasks.night_history import sample_evenly, to_plain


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


def test_a_night_gets_its_capture_analysis_or_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """A night with nothing recorded raises `NotFoundError`."""
    monkeypatch.setattr(
        night_analysis,
        "capture_night_analysis",
        lambda context, night: None if night == "none" else _Analysis(flagged=True),
    )
    context = SimpleNamespace()
    assert night_history.get_capture_analysis(context, "2026-10-02").flagged is True
    with pytest.raises(NotFoundError, match="Nothing is recorded"):
        night_history.get_capture_analysis(context, "none")
