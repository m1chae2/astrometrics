"""Purpose: Check the batched light-curve checks against the per-star ones.

Description: The photometry run clips outlying points, measures each star's
scatter, and judges every light curve for registration steps. These checks
used to run one star at a time. They now run on stars-by-frames matrices (see
`_isolated_outlier_points`, `_compute_star_coefficients_of_variation`,
`_judge_light_curves` and `step_artifact_reasons_of_matrix`). Each test
builds a
population of light curves shaped like a real session (neighbors that share
their times, stars with missing frames, outliers, runs of high points,
values that are not finite, stars that follow the field's own jumps, stars
that follow the registration steps) and runs the old per-star code, kept here
as a private reference, next to the new code. The answers must be the same.
"""

import copy
from dataclasses import fields
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
from astropy.stats import mad_std, sigma_clip

from astrometricslib.pipelines.photometry.processing import variability_analyzer as analyzer_module
from astrometricslib.pipelines.photometry.processing.instrumental_artifacts import (
    coverage_reason,
    edge_reason,
    field_step_summary,
    field_step_summary_of_matrices,
    registration_step_threshold_px,
    step_artifact_reason,
    step_artifact_reasons_of_matrix,
)
from astrometricslib.pipelines.photometry.processing.variability_analyzer import (
    VariabilityAnalyzer,
    _isolated_flagged_points,
    flux_mean_and_coefficient_of_variation,
)
from astrometricslib.pipelines.photometry.test.state_helpers import (
    analyzer_around_states,
    make_frame_table,
    make_state,
)
from astrometricslib.pipelines.photometry.working_light_curve import (
    NONLINEAR_UNKNOWN,
    StarRunState,
    WorkingLightCurve,
    utc_seconds,
)

# A value that is not finite makes astropy warn, which is expected here.
pytestmark = pytest.mark.filterwarnings("ignore:Input data contains invalid values")

FRAME_COUNT = 42
STEP_FRAMES = (8, 18, 28, 38)
START = datetime(2026, 10, 3, 4, 20, tzinfo=UTC)
TIMESTAMPS = [START + timedelta(seconds=130 * i) for i in range(FRAME_COUNT)]


def _step_shifts(seed: int) -> list[tuple[float, float]]:
    """Build the shifts of a night whose field jumps at four frames.

    Returns
    -------
    shifts : `list` [`tuple` [`float`, `float`]]
        One ``(x, y)`` shift per frame, in pixels.
    """
    rng = np.random.default_rng(seed)
    level = np.zeros(FRAME_COUNT)
    for frame in STEP_FRAMES:
        level[frame:] += 3.0
    jitter = rng.normal(0.0, 0.2, (FRAME_COUNT, 2))
    return [(float(level[i] + jitter[i, 0]), float(jitter[i, 1])) for i in range(FRAME_COUNT)]


def _star_from_curve(
    star_id: str, frames: list[int], values: np.ndarray, rng: np.random.Generator
) -> StarRunState:
    """Build a star with a light curve, errors and airmasses.

    Parameters
    ----------
    star_id : `str`
        The star's id.
    frames : `list` [`int`]
        The row of each point's frame in `TIMESTAMPS`.
    values : `numpy.ndarray`
        The normalized (and detrended) flux of each point.
    rng : `numpy.random.Generator`
        The source of the star's place, errors and removed-point count.

    Returns
    -------
    state : `StarRunState`
        The star, with every per-point array the same length and no
        saturated point left in the light curve.
    """
    count = len(frames)
    state = make_state(star_id)
    state.x_px = float(rng.uniform(40, 2960))
    state.y_px = float(rng.uniform(40, 2960))
    curve = WorkingLightCurve.from_raw(
        time_bjd=2460000.5 + np.arange(count) / 700.0,
        time_utc=np.array([utc_seconds(TIMESTAMPS[frame]) for frame in frames]),
        flux=1000.0 * values,
        flux_err=rng.uniform(5.0, 9.0, count),
        airmass=np.linspace(1.1, 1.6, count),
        saturated=np.zeros(count, dtype=bool),
        nonlinear=np.full(count, NONLINEAR_UNKNOWN, dtype=np.int8),
        frame_index=np.array(frames, dtype=np.int64),
    )
    curve.normalized = values.copy()
    curve.normalized_err = rng.uniform(0.004, 0.009, count)
    curve.detrended = values.copy()
    curve.detrended_err = curve.normalized_err.copy()
    state.curve = curve
    state.saturated_removed = int(rng.integers(0, 3))
    return state


def _population(seed: int, star_count: int = 400) -> list[StarRunState]:
    """Build stars like a real session, with many hard cases.

    Most stars are constant with 0.7 percent noise and share all 42 frame
    times. The population also has: stars with frames missing (a different set
    of times, some missing a step frame), a field-wide jump of 0.4 percent
    at the second step that every star follows, stars that dim across the third
    step, isolated outliers, a two-point run and a long run on one side,
    a star with a value that is not finite, a star at zero level, a star with
    its points out of time order, and stars with only normalized values.

    Parameters
    ----------
    seed : `int`
        Seed of the population.
    star_count : `int`, optional
        How many stars.

    Returns
    -------
    states : `list` [`StarRunState`]
        The stars, each with its own row in the session's tables.
    """
    rng = np.random.default_rng(seed)
    states = []
    for index in range(star_count):
        frames = list(range(FRAME_COUNT))
        values = 1.0 + rng.normal(0.0, 0.007, FRAME_COUNT)
        values[18:] += 0.004  # the field's own jump
        kind = index % 20
        if kind == 1:
            values[28:38] -= rng.uniform(0.03, 0.09)  # follows the registration step
        elif kind == 2:
            values[rng.integers(0, FRAME_COUNT)] += rng.choice([-1, 1]) * 0.2  # one outlier
        elif kind == 3:
            at = int(rng.integers(1, FRAME_COUNT - 2))
            values[at : at + 2] += 0.2  # a run of two: kept as real
        elif kind == 4:
            values[10:16] += 0.2  # a long run: kept as real
        elif kind == 5:
            drop = sorted(rng.choice(FRAME_COUNT, size=4, replace=False).tolist())
            keep = [i for i in range(FRAME_COUNT) if i not in drop]
            frames, values = [frames[i] for i in keep], values[keep]
        elif kind == 6:
            drop = [8, 18]  # missing two step frames
            keep = [i for i in range(FRAME_COUNT) if i not in drop]
            frames, values = [frames[i] for i in keep], values[keep]
        elif kind == 7:
            values[5] = np.nan
        elif kind == 8:
            values = values - 1.01  # level just below zero, mixed sign, mean not above zero
        elif kind == 9:
            values = np.full(FRAME_COUNT, 1.0)  # no spread
        elif kind == 10:
            values[[3, 4]] += 0.3  # outlier pair on one side
            values[[20, 21]] -= 0.3  # and on the other
        elif kind == 11:
            values[2] = np.inf
        state = _star_from_curve(f"S{index}", frames, values, rng)
        if kind == 12:
            state.curve = state.curve.keep(rng.permutation(len(frames)))  # out of time order
        if kind == 13:
            state.curve.detrended[:] = np.nan  # only normalized values
            state.curve.detrended_err[:] = np.nan
        if kind == 14:
            state.x_px, state.y_px = 15.0, 1500.0  # near the edge
        if kind == 15:
            state.saturated_removed = 25  # saturated in too many frames
        states.append(state)
    return states


def _reference_clip(state: StarRunState) -> None:
    """Clip one star's isolated outliers with the old per-star code.

    Parameters
    ----------
    state : `StarRunState`
        The star. Its light curve is replaced by the clipped one.
    """
    curve = state.curve
    if len(curve) > 10:
        flux_values = curve.normalized
        if mad_std(flux_values) > 0:
            clipped = sigma_clip(flux_values, sigma=5.0, maxiters=1, cenfunc="median", stdfunc="mad_std")
            above_median = flux_values > np.median(flux_values)
            valid_mask = ~_isolated_flagged_points(clipped.mask, above_median)
            if not np.all(valid_mask):
                state.curve = curve.keep(valid_mask)


def _reference_judge(analyzer: VariabilityAnalyzer) -> None:
    """Mark the stars that cannot be judged with the old per-star code.

    Parameters
    ----------
    analyzer : `VariabilityAnalyzer`
        The analyzer that holds the stars, the frame table and the shifts.
    """
    shifts_by_time = analyzer.frame_registration_drift
    frame_starts = analyzer.frame_table.start_utc
    ordered_shifts = [shifts_by_time[timestamp] for timestamp in sorted(shifts_by_time)]
    threshold = registration_step_threshold_px(ordered_shifts)
    largest_shift = max((np.hypot(*shift) for shift in ordered_shifts), default=0.0)
    ordered_curves = []
    for state in analyzer.states:
        curve = state.curve
        values = curve.values().tolist()
        times = [frame_starts[frame] for frame in curve.frame_index.tolist()]
        if values and all(timestamp in shifts_by_time for timestamp in times):
            order = sorted(range(len(values)), key=lambda index: times[index])
            ordered_curves.append((
                [values[i] for i in order],
                [times[i] for i in order],
                [shifts_by_time[times[i]] for i in order],
            ))
    field_steps = field_step_summary(ordered_curves, threshold)
    for state in analyzer.states:
        curve = state.curve
        state.not_judged_reason = None
        values = curve.values().tolist()
        if not values:
            continue
        times = [frame_starts[frame] for frame in curve.frame_index.tolist()]
        kept = len(values)
        measured = kept + state.saturated_removed
        unsaturated = kept / measured if measured else None
        reasons = []
        reason = coverage_reason(unsaturated)
        if reason:
            reasons.append(reason)
        reason = edge_reason(state.x_px, state.y_px, analyzer.reference_frame_shape, largest_shift)
        if reason:
            reasons.append(reason)
        if all(t in shifts_by_time for t in times):
            order = sorted(range(len(values)), key=lambda index: times[index])
            reason = step_artifact_reason(
                [values[i] for i in order],
                [shifts_by_time[times[i]] for i in order],
                threshold,
                timestamps=[times[i] for i in order],
                field_steps=field_steps,
            )
            if reason:
                reasons.append(reason)
        if reasons:
            state.not_judged_reason = "Not judged for variability: " + "; ".join(reasons)


def _assert_same_light_curves(new: StarRunState, old: StarRunState) -> None:
    """Check every array of two stars' light curves holds the same values.

    Parameters
    ----------
    new, old : `StarRunState`
        The stars to compare. A value that is NaN equals another NaN.
    """
    for field in fields(new.curve):
        assert np.array_equal(
            getattr(new.curve, field.name), getattr(old.curve, field.name), equal_nan=True
        ), (new.star_id, field.name)


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_the_matrix_clip_cuts_the_same_points_as_the_per_star_clip(seed: int) -> None:
    """Verify every per-frame array comes out the same.

    The population mixes stars with different numbers of points, so the stars
    are clipped in several matrices, and a star with a value that is not
    finite goes through the one-star rule.
    """
    new_stars = _population(seed)
    old_stars = copy.deepcopy(new_stars)

    VariabilityAnalyzer()._reject_outlier_measurements(new_stars)
    for star in old_stars:
        _reference_clip(star)

    removed = 0
    for new, old in zip(new_stars, old_stars, strict=True):
        _assert_same_light_curves(new, old)
        removed += FRAME_COUNT - len(new.curve)
    assert removed > 20  # the population does have outliers to clip
    assert any(len(star.curve) != FRAME_COUNT for star in new_stars)


@pytest.mark.parametrize("frame_count", [11, 12, 20, 33, 64])
def test_the_matrix_clip_matches_the_clip_of_one_curve_on_random_rows(frame_count: int) -> None:
    """Verify the flags are the same on thousands of random rows.

    Rows have odd and even lengths, isolated and paired outliers on both sides,
    and a constant row (a robust spread of zero).
    """
    rng = np.random.default_rng(frame_count)
    matrix = 1.0 + rng.normal(0.0, 0.01, (3000, frame_count))
    for row in range(matrix.shape[0]):
        for _ in range(int(rng.integers(0, 4))):
            at = int(rng.integers(0, frame_count))
            matrix[row, at] += rng.choice([-1, 1]) * rng.uniform(0.05, 0.5)
            if rng.random() < 0.4 and at + 1 < frame_count:
                matrix[row, at + 1] = matrix[row, at] + rng.normal(0.0, 0.001)
    matrix[5] = 1.0
    batched = analyzer_module._isolated_outlier_points(matrix)
    for row in range(matrix.shape[0]):
        assert np.array_equal(batched[row], analyzer_module._isolated_outlier_points_of_curve(matrix[row]))
    assert batched.any()


def test_the_matrix_coefficients_of_variation_equal_the_per_star_ones() -> None:
    """Verify each star's mean and coefficient of variation are identical."""
    stars = _population(3)
    reference = copy.deepcopy(stars)
    cv_list = analyzer_module._compute_star_coefficients_of_variation(stars)
    expected = []
    for star in reference:
        statistics = flux_mean_and_coefficient_of_variation(star.curve)
        if statistics is not None:
            expected.append(statistics[1])
    assert cv_list == expected
    assert len(cv_list) < len(stars)  # the star at zero level has no coefficient
    for star, old in zip(stars, reference, strict=True):
        statistics = flux_mean_and_coefficient_of_variation(old.curve)
        if statistics is None:
            assert star.coefficient_of_variation is None
        else:
            assert (star.mean_flux, star.coefficient_of_variation) == statistics


def _judge_inputs(seed: int) -> VariabilityAnalyzer:
    """Build an analyzer holding a population and the night's shifts.

    Returns
    -------
    analyzer : `VariabilityAnalyzer`
        The analyzer, ready for `_judge_light_curves`.
    """
    frame_table = make_frame_table(FRAME_COUNT)
    frame_table.start_utc = list(TIMESTAMPS)
    analyzer = analyzer_around_states(_population(seed), frame_table)
    analyzer.reference_frame_shape = (3008, 3008)
    analyzer.frame_registration_drift = dict(zip(TIMESTAMPS, _step_shifts(seed), strict=True))
    return analyzer


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_the_matrix_judge_marks_the_same_stars_with_the_same_reasons(seed: int) -> None:
    """Verify every star's `not_judged_reason` is the per-star judge's text."""
    batched = _judge_inputs(seed)
    reference = _judge_inputs(seed)

    batched._judge_light_curves()
    _reference_judge(reference)

    reasons = [state.not_judged_reason for state in batched.states]
    assert reasons == [state.not_judged_reason for state in reference.states]
    joined = " ".join(reason or "" for reason in reasons)
    for kind in ("registration steps", "frame edge", "saturated"):
        assert kind in joined, kind
    assert sum(reason is None for reason in reasons) > 100


def test_the_field_steps_of_the_matrices_equal_the_field_steps_of_the_stars() -> None:
    """Verify the field's jump and spread at each step are identical."""
    analyzer = _judge_inputs(4)
    shifts_by_time = analyzer.frame_registration_drift
    threshold = registration_step_threshold_px([shifts_by_time[t] for t in sorted(shifts_by_time)])
    curves = []
    for state in analyzer.states:
        values = state.curve.values().tolist()
        times = [analyzer.frame_table.start_utc[frame] for frame in state.curve.frame_index.tolist()]
        order = sorted(range(len(values)), key=lambda index: times[index])
        curves.append((
            [values[i] for i in order],
            [times[i] for i in order],
            [shifts_by_time[times[i]] for i in order],
        ))
    expected = field_step_summary(curves, threshold)

    full = [c for c in curves if len(c[0]) == FRAME_COUNT and np.isfinite(c[0]).all()]
    rest = [c for c in curves if c not in full]
    matrix = (np.array([c[0] for c in full]), full[0][1], full[0][2])
    assert field_step_summary_of_matrices(rest, [matrix], threshold) == expected
    assert len(expected) >= 3


def test_the_matrix_step_reasons_equal_the_per_star_reasons_with_and_without_the_field() -> None:
    """Verify the matrix step reasons match the per-star reasons row by row.

    Both a field with its own jumps and no field at all are tried, so the
    removal of the field's jump and the plain path are both covered.
    """
    rng = np.random.default_rng(8)
    shifts = _step_shifts(8)
    threshold = registration_step_threshold_px(shifts)
    matrix = 1.0 + rng.normal(0.0, 0.007, (600, FRAME_COUNT))
    matrix[:, 18:] += 0.004
    stepping = rng.random(600) < 0.2
    matrix[stepping, 28:38] -= rng.uniform(0.03, 0.09, int(stepping.sum()))[:, np.newaxis]
    matrix[7] = -matrix[7]
    matrix[8, 10:16] += 0.2
    full_curves = [(row.tolist(), TIMESTAMPS, shifts) for row in matrix]
    field_steps = field_step_summary(full_curves, threshold)
    for steps in (field_steps, None):
        batched = step_artifact_reasons_of_matrix(matrix, shifts, threshold, TIMESTAMPS, steps)
        expected = [
            step_artifact_reason(row.tolist(), shifts, threshold, timestamps=TIMESTAMPS, field_steps=steps)
            for row in matrix
        ]
        assert batched == expected
        assert any(reason is not None for reason in expected)
        assert any(reason is None for reason in expected)
