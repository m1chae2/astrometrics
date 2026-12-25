"""Purpose: Test that the outlook and a suggestion say a forecast alike.

Description: The backend's outlook and the library's suggestions each turn a
forecast noise ratio into words. Both must give the same range.
"""

import pytest

from backend.services.observatory.outlook import noise_words
from wayfindinglib.tasks.planning_tasks import suggestion_forecast


@pytest.mark.parametrize("percent", range(0, 101, 1))
def test_both_give_the_same_range(percent: int) -> None:
    """For every forecast, to the percent and between."""
    for ratio in (1.0 - percent / 100.0, 1.0 - (percent + 0.5) / 100.0):
        result, low, high = noise_words(ratio)
        expected = "under 10% less noise" if result == "under" else f"{low}–{high}% less noise"

        assert suggestion_forecast.noise_words(ratio) == expected
