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
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
from astropy.stats import mad_std, sigma_clip

from astrometricslib.models.stellar_source import PhotometryResult, StellarObject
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
    star_id: str, times: list[datetime], values: np.ndarray, rng: np.random.Generator
) -> StellarObject:
    """Build a star with a light curve, errors, saturation flags and airmasses.

    Returns
    -------
    star : `StellarObject`
        The star, with every per-frame array the same length.
    """
    count = len(times)
    star = StellarObject(id=star_id)
    star.star_data = {"x_centroid": float(rng.uniform(40, 2960)), "y_centroid": float(rng.uniform(40, 2960))}
    star.photometry = PhotometryResult(
        timestamps=list(times),
        fluxes=(1000.0 * values).tolist(),
        fluxes_normalized=values.tolist(),
        fluxes_detrended=values.tolist(),
        flux_errors=(rng.uniform(5.0, 9.0, count)).tolist(),
        fluxes_normalized_errors=(rng.uniform(0.004, 0.009, count)).tolist(),
        time_bjd_tdb=(2460000.5 + np.arange(count) / 700.0).tolist(),
        is_saturated=[bool(flag) for flag in rng.random(count) < 0.03],
        airmasses=np.linspace(1.1, 1.6, count).tolist(),
        saturated_points_removed=int(rng.integers(0, 3)),
    )
    return star


def _population(seed: int, star_count: int = 400) -> list[StellarObject]:
    """Build stars like a real session, with many hard cases.

    Most stars are constant with 0.7 percent noise and share all 42 frame
    times. The population also has: stars with frames missing (a different set
    of times, some missing a step frame), a field-wide jump of 0.4 percent
    at the second step that every star follows, stars that dim across the third
    step, isolated outliers, a two-point run and a long run on one side,
    a star with a value that is not finite, a star at zero level, a star with
    its points out of time order, and stars with only normalized values.

    Returns
    -------
    stars : `list` [`StellarObject`]
        The stars.
    """
    rng = np.random.default_rng(seed)
    stars = []
    for index in range(star_count):
        times = list(TIMESTAMPS)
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
            times, values = [times[i] for i in keep], values[keep]
        elif kind == 6:
            drop = [8, 18]  # missing two step frames
            keep = [i for i in range(FRAME_COUNT) if i not in drop]
            times, values = [times[i] for i in keep], values[keep]
        elif kind == 7:
            values[5] = np.nan
        elif kind == 8:
            values = values - 1.0  # median near zero, mixed sign
        elif kind == 9:
            values = np.full(FRAME_COUNT, 1.0)  # no spread
        elif kind == 10:
            values[[3, 4]] += 0.3  # outlier pair on one side
            values[[20, 21]] -= 0.3  # and on the other
        elif kind == 11:
            values[2] = np.inf
        star = _star_from_curve(f"S{index}", times, values, rng)
        if kind == 12:
            permutation = rng.permutation(len(times))
            photometry = star.photometry
            photometry.timestamps = [photometry.timestamps[i] for i in permutation]
            for name in ("fluxes", "fluxes_normalized", "fluxes_detrended", "flux_errors", "time_bjd_tdb"):
                values_of_name = getattr(photometry, name)
                setattr(photometry, name, [values_of_name[i] for i in permutation])
        if kind == 13:
            star.photometry.fluxes_detrended = []  # only normalized values
        if kind == 14:
            star.star_data = {"x_centroid": 15.0, "y_centroid": 1500.0}  # near the edge
        if kind == 15:
            star.photometry.saturated_points_removed = 25  # saturated in too many frames
        stars.append(star)
    return stars


def _reference_clip(star: StellarObject) -> None:
    """Clip one star's isolated outliers with the old per-star code."""
    photometry = star.photometry
    if len(photometry.fluxes_normalized) > 10:
        flux_values = np.array(photometry.fluxes_normalized)
        if mad_std(flux_values) > 0:
            clipped = sigma_clip(flux_values, sigma=5.0, maxiters=1, cenfunc="median", stdfunc="mad_std")
            above_median = flux_values > np.median(flux_values)
            valid_mask = ~_isolated_flagged_points(clipped.mask, above_median)
            if not np.all(valid_mask):
                photometry.timestamps = [t for i, t in enumerate(photometry.timestamps) if valid_mask[i]]
                photometry.fluxes = [f for i, f in enumerate(photometry.fluxes) if valid_mask[i]]
                photometry.fluxes_normalized = [
                    f for i, f in enumerate(photometry.fluxes_normalized) if valid_mask[i]
                ]
                photometry.is_saturated = [s for i, s in enumerate(photometry.is_saturated) if valid_mask[i]]
                photometry.airmasses = [a for i, a in enumerate(photometry.airmasses) if valid_mask[i]]
                for name in ("flux_errors", "fluxes_normalized_errors", "time_bjd_tdb"):
                    values = getattr(photometry, name)
                    if values and len(values) == len(valid_mask):
                        setattr(photometry, name, [v for v, ok in zip(values, valid_mask, strict=True) if ok])
                if not photometry.time_bjd_tdb:
                    photometry.time_basis = None


def _reference_judge(analyzer: VariabilityAnalyzer) -> None:
    """Mark the stars that cannot be judged with the old per-star code."""
    shifts_by_time = analyzer.frame_registration_drift
    ordered_shifts = [shifts_by_time[timestamp] for timestamp in sorted(shifts_by_time)]
    threshold = registration_step_threshold_px(ordered_shifts)
    largest_shift = max((np.hypot(*shift) for shift in ordered_shifts), default=0.0)
    ordered_curves = []
    for star in analyzer.stellar_objects:
        photometry = star.photometry
        values = photometry.fluxes_detrended or photometry.fluxes_normalized
        if (
            values
            and len(values) == len(photometry.timestamps)
            and all(timestamp in shifts_by_time for timestamp in photometry.timestamps)
        ):
            order = sorted(range(len(values)), key=lambda index: photometry.timestamps[index])
            ordered_curves.append((
                [values[i] for i in order],
                [photometry.timestamps[i] for i in order],
                [shifts_by_time[photometry.timestamps[i]] for i in order],
            ))
    field_steps = field_step_summary(ordered_curves, threshold)
    for star in analyzer.stellar_objects:
        photometry = star.photometry
        photometry.not_judged_reason = None
        values = photometry.fluxes_detrended or photometry.fluxes_normalized
        if not values:
            continue
        kept = len(photometry.is_saturated or [])
        measured = kept + photometry.saturated_points_removed
        unsaturated = (kept - sum(photometry.is_saturated or [])) / measured if measured else None
        reasons = []
        reason = coverage_reason(unsaturated)
        if reason:
            reasons.append(reason)
        reason = edge_reason(
            star.star_data.get("x_centroid"),
            star.star_data.get("y_centroid"),
            analyzer.reference_frame_shape,
            largest_shift,
        )
        if reason:
            reasons.append(reason)
        if len(values) == len(photometry.timestamps) and all(
            t in shifts_by_time for t in photometry.timestamps
        ):
            order = sorted(range(len(values)), key=lambda index: photometry.timestamps[index])
            reason = step_artifact_reason(
                [values[i] for i in order],
                [shifts_by_time[photometry.timestamps[i]] for i in order],
                threshold,
                timestamps=[photometry.timestamps[i] for i in order],
                field_steps=field_steps,
            )
            if reason:
                reasons.append(reason)
        if reasons:
            photometry.not_judged_reason = "Not judged for variability: " + "; ".join(reasons)


def _per_frame_arrays(star: StellarObject) -> dict[str, object]:
    """Collect every per-frame array and flag a clip can change.

    Returns
    -------
    arrays : `dict` [`str`, `object`]
        The arrays and fields of the star's light curve.
    """
    photometry = star.photometry
    names = (
        "timestamps",
        "fluxes",
        "fluxes_normalized",
        "flux_errors",
        "fluxes_normalized_errors",
        "time_bjd_tdb",
        "is_saturated",
        "airmasses",
        "time_basis",
    )
    return {name: getattr(photometry, name) for name in names}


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
        assert _per_frame_arrays(new) == _per_frame_arrays(old), new.id
        removed += FRAME_COUNT - len(new.photometry.fluxes_normalized)
    assert removed > 20  # the population does have outliers to clip
    assert any(len(star.photometry.fluxes_normalized) != FRAME_COUNT for star in new_stars)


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
        statistics = flux_mean_and_coefficient_of_variation(star.photometry)
        if statistics is not None:
            expected.append(statistics[1])
    assert cv_list == expected
    assert len(cv_list) < len(stars)  # the star at zero level has no coefficient
    for star, old in zip(stars, reference, strict=True):
        statistics = flux_mean_and_coefficient_of_variation(old.photometry)
        if statistics is None:
            assert star.photometry.coefficient_of_variation is None
        else:
            assert (star.photometry.mean_flux, star.photometry.coefficient_of_variation) == statistics


def _judge_inputs(seed: int) -> VariabilityAnalyzer:
    """Build an analyzer holding a population and the night's shifts.

    Returns
    -------
    analyzer : `VariabilityAnalyzer`
        The analyzer, ready for `_judge_light_curves`.
    """
    analyzer = VariabilityAnalyzer()
    analyzer.reference_frame_shape = (3008, 3008)
    analyzer.frame_registration_drift = dict(zip(TIMESTAMPS, _step_shifts(seed), strict=True))
    analyzer.stellar_objects = _population(seed)
    return analyzer


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_the_matrix_judge_marks_the_same_stars_with_the_same_reasons(seed: int) -> None:
    """Verify every star's `not_judged_reason` is the per-star judge's text."""
    batched = _judge_inputs(seed)
    reference = _judge_inputs(seed)

    batched._judge_light_curves()
    _reference_judge(reference)

    reasons = [star.photometry.not_judged_reason for star in batched.stellar_objects]
    assert reasons == [star.photometry.not_judged_reason for star in reference.stellar_objects]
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
    for star in analyzer.stellar_objects:
        photometry = star.photometry
        values = photometry.fluxes_detrended or photometry.fluxes_normalized
        order = sorted(range(len(values)), key=lambda index: photometry.timestamps[index])
        curves.append((
            [values[i] for i in order],
            [photometry.timestamps[i] for i in order],
            [shifts_by_time[photometry.timestamps[i]] for i in order],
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
