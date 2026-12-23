"""Tests for keeping star widths measured in two ways apart."""

import pytest

from astrometricslib.pipelines.shared.quality.metric_registry import get_metric_registry
from wayfindinglib.analytics.star_definitions import (
    PRESENT_STAR_DEFINITION,
    definition_with_enough,
    most_used_definition,
)


@pytest.mark.parametrize(
    "metric",
    [
        "frame.star_width_moffat_px",
        "frame.star_width_moffat_arcsec",
        "frame.star_elongation",
        "stacking.star_elongation",
        "stacking.stacked_fwhm_px",
    ],
)
def test_the_present_definition_is_the_registered_one(metric: str) -> None:
    """A change in the library must be followed here."""
    assert get_metric_registry().get(metric).definition_version == PRESENT_STAR_DEFINITION


@pytest.mark.parametrize(
    ("counts", "expected"), [({1: 50, 2: 10}, 2), ({1: 50, 2: 9}, 1), ({1: 3, 2: 9}, 2), ({}, 2)]
)
def test_the_present_definition_serves_once_it_has_enough(counts: dict[int, int], expected: int) -> None:
    """Until then the earlier history keeps serving."""
    assert definition_with_enough(counts, 10) == expected


def test_the_most_used_definition_prefers_the_newer_of_equals() -> None:
    """A frame with no measurement does not vote."""
    assert most_used_definition([1, 1, 2, None]) == 1
    assert most_used_definition([1, 2]) == 2
    assert most_used_definition([None]) == 2
