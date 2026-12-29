"""Purpose: Share the live mount tests between the runners by their time.

Description: Continuous integration runs the live tests on several runners at
once (``.github/workflows/simulator.yml``). Shared by count, one runner got
both of the slowest tests and took twice as long as the others. This script
reads the test names pytest collected and prints the ones of one runner. Every
test goes to exactly one runner, a new test included.

    python -m simulator.test.share_live_tests PART PARTS < all_tests.txt
"""

import sys

USUAL_SECONDS = 15
"""The time of a test that is not in `SLOW_TESTS`."""

SLOW_TESTS = {
    "test_no_sequence_of_allowed_calls_goes_below_the_horizon": 133,
    "test_kstars_runs_the_simulated_telescope_and_its_scripts": 105,
    "test_tracking_is_turned_off_when_the_target_sets[True]": 131,
    "test_tracking_is_turned_off_when_the_target_sets[False]": 86,
    "test_monitor_mode_ends_a_hand_move_and_then_sends_nothing": 65,
    "test_a_mount_on_the_old_side_past_the_meridian_can_be_synced_and_slewed": 51,
    "test_a_sync_near_the_pole_is_refused_and_a_slew_away_from_it_is_not": 43,
    "test_a_hand_move_that_is_never_stopped_ends_above_the_floor": 40,
    "test_centering_syncs_the_mount_with_the_correct_units[-10.0--13.0-True]": 38,
    "test_a_stop_in_an_exposure_ends_it_at_once": 37,
    "test_park_and_unpark": 36,
    "test_each_observation_gets_its_own_frames": 32,
    "test_a_slew_just_past_the_meridian_is_allowed_and_tracks": 29,
}
"""Seconds of the slowest tests, start of the simulated mount included, from
the pull request run of 2026-12-24. They only balance the runners: a name that
is gone or a time that is wrong never leaves a test out."""


def share_tests(tests: list[str], parts: int) -> list[list[str]]:
    """Give each test, the slowest first, to the runner with the least to do.

    Parameters
    ----------
    tests : `list` [`str`]
        The test names, as pytest prints them.
    parts : `int`
        How many runners there are.

    Returns
    -------
    shares : `list` [`list` [`str`]]
        The tests of each runner, in the order of ``tests``.
    """
    seconds = {test: SLOW_TESTS.get(test.split("::")[-1], USUAL_SECONDS) for test in tests}
    totals = [0] * parts
    runner: dict[str, int] = {}
    for test in sorted(seconds, key=lambda name: -seconds[name]):
        runner[test] = totals.index(min(totals))
        totals[runner[test]] += seconds[test]
    return [[test for test in seconds if runner[test] == part] for part in range(parts)]


if __name__ == "__main__":
    part, parts = int(sys.argv[1]), int(sys.argv[2])
    collected = [line.strip() for line in sys.stdin if "::" in line]
    sys.stdout.write("\n".join(share_tests(collected, parts)[part - 1]) + "\n")
