"""Purpose: Test how the live mount tests are shared between the runners.

Description: No live test may be left out or run twice, and no runner may get
much more work than the others.
"""

from simulator.test.share_live_tests import SLOW_TESTS, USUAL_SECONDS, share_tests

TESTS = [f"simulator/test/test_live.py::{name}" for name in [*SLOW_TESTS, *(f"test_{i}" for i in range(48))]]


def test_every_test_goes_to_exactly_one_runner() -> None:
    """The shares together are the whole list, unknown tests included."""
    shares = share_tests(TESTS, 4)
    assert len(shares) == 4 and all(shares)
    assert sorted(test for share in shares for test in share) == sorted(TESTS)


def test_the_runners_get_about_the_same_work() -> None:
    """The busiest and the least busy differ by one usual test at most."""
    totals = [
        sum(SLOW_TESTS.get(test.split("::")[-1], USUAL_SECONDS) for test in share)
        for share in share_tests(TESTS, 4)
    ]
    assert max(totals) - min(totals) <= USUAL_SECONDS
