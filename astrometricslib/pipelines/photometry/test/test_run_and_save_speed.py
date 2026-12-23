"""Purpose: Check that a run's tables and its save stay fast on a large field.

Description: A real run measures tens of thousands of stars. These tests build
2,000 synthetic stars of 100 frames each in the run's arrays and time the
steps that touch every star (normalization of the saved stars, the variability
test, the stored records). The limits are generous: they guard the order of
magnitude, not a precise time.
"""

import time

import numpy as np

from astrometricslib.pipelines.photometry.batch import build_stars_to_store
from astrometricslib.pipelines.photometry.processing.variability_analyzer import flag_variable_stars
from astrometricslib.pipelines.photometry.test.state_helpers import make_frame_table, make_state

STAR_COUNT = 2000
FRAME_COUNT = 100
ASSESS_LIMIT_S = 30.0
BUILD_LIMIT_S = 60.0


def test_the_variability_test_and_the_stored_records_of_2000_stars_stay_in_the_old_time_order() -> None:
    """Assess 2,000 stars of 100 frames, then build records for 200 of them."""
    rng = np.random.default_rng(3)
    states = [
        make_state(
            f"S{index}",
            1.0 + rng.normal(0.0, 0.01, FRAME_COUNT),
            row=index,
            ra_deg=100.0 + 0.001 * index,
            dec_deg=20.0,
        )
        for index in range(STAR_COUNT)
    ]
    for state in states:
        state.curve.normalized_err = np.full(FRAME_COUNT, 0.01)
        state.curve.detrended_err = np.full(FRAME_COUNT, 0.01)
        state.curve.flux = 1000.0 * state.curve.normalized
    started = time.perf_counter()
    flag_variable_stars(states, 7.4)
    assess_s = time.perf_counter() - started
    frames = make_frame_table(FRAME_COUNT)
    started = time.perf_counter()
    stars = build_stars_to_store(
        states[:200],
        frames=frames,
        session_frame_counts={},
        meta={"time_basis": "BJD_TDB"},
        star_list=None,
        job_id="job",
        target_id="T",
    )
    build_s = time.perf_counter() - started
    assert len(stars) == 200
    assert len(stars[0].light_curve) == FRAME_COUNT
    assert assess_s < ASSESS_LIMIT_S
    assert build_s < BUILD_LIMIT_S
