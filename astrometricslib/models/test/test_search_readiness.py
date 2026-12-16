"""Purpose: Tests for the fewest points each brightness-pattern search accepts.

Description: The Astronomy Manager used to hold its own copies of the fewest
measurements each search accepts. The library holds them once
(`MINIMUM_POINTS_FOR_PERIOD_SEARCH` and `MINIMUM_POINTS_FOR_TRANSIT_SEARCH`).
"""

from astrometricslib.models.stellar_source import (
    MINIMUM_POINTS_FOR_PERIOD_SEARCH,
    MINIMUM_POINTS_FOR_TRANSIT_SEARCH,
)


def test_the_minimums_are_five_and_eight() -> None:
    """Five points allow the cycle search; eight also allow the dip search."""
    assert (MINIMUM_POINTS_FOR_PERIOD_SEARCH.default, MINIMUM_POINTS_FOR_TRANSIT_SEARCH.default) == (5, 8)
