"""Purpose: Unit tests for removing saturated points from a light curve.

Description: Verifies that `normalize_light_curves` takes the points where a
star was saturated out of that star's light curve. The tests check that the
points are gone from every per-frame array and the arrays stay aligned, that
the statistics are computed without them, that each star and the run count
what was removed, that the removed points are kept in the star's
`saturated_points` and come back flagged, with no normalized value, in the
stored light curve, that a star saturated in every frame has no light curve
but says why and is still in the run's warnings, and that a run with no
saturation is unchanged.
"""

import logging
from datetime import UTC, datetime

import numpy as np
import pytest

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.stellar_source import MINIMUM_POINTS_FOR_PERIOD_SEARCH
from astrometricslib.pipelines.photometry.metrics import (
    PHOTOMETRY_SATURATED_POINTS_REMOVED_COUNT,
    PHOTOMETRY_STARS_WITH_SATURATED_POINTS_COUNT,
)
from astrometricslib.pipelines.photometry.post_processing.record_quality import (
    PhotometryRunInputs,
    photometry_run_measurements,
)
from astrometricslib.pipelines.photometry.processing.variability_analyzer import (
    VariabilityAnalyzer,
    median_light_curve_scatter_mag,
)
from astrometricslib.pipelines.photometry.run_warnings import collect_logged_warnings
from astrometricslib.pipelines.photometry.test.conformance_fixture import (
    photometry_fixture_gates,
    photometry_fixture_inputs,
    photometry_fixture_metrics,
)
from astrometricslib.pipelines.photometry.test.state_helpers import (
    analyzer_around_states,
    make_curve,
    make_frame_table,
    make_state,
)
from astrometricslib.pipelines.photometry.working_light_curve import (
    StarRunState,
    build_time_series,
    utc_seconds,
)
from astrometricslib.pipelines.shared.quality.pipeline_measurements import PipelineRunContext

_STAR_COUNT = 40
_FRAME_COUNT = 30
_TARGET_INDEX = 20
_SATURATED_FRAMES = (3, 4, 5, 17)

# What a saturated frame reads for the target star: far above its true level,
# so a statistic that kept the point would show it.
_SATURATED_FLUX = 5000.0
_TRUE_FLUX = 2000.0


_META = {
    "time_basis": "BJD_TDB",
    "time_site": "geocenter",
    "saturation_level_adu": 60000.0,
    "nonlinear_level_adu": None,
}
"""The table meta of the stored light curve."""


def _build_stars(
    saturated_frames: tuple[int, ...], target_always_saturated: bool = False
) -> list[StarRunState]:
    """Build a field of steady stars; the target star saturates in some frames.

    Parameters
    ----------
    saturated_frames : `tuple` [`int`]
        The frames in which the target star is flagged saturated, with an
        inflated flux there.
    target_always_saturated : `bool`, optional
        Flag the target star in every frame.

    Returns
    -------
    states : `list` [`StarRunState`]
        ``Star_0`` is the brightest. ``Star_20`` is the target star. Every
        star has errors, airmasses and BJD times, one per frame.
    """
    states = []
    for index in range(_STAR_COUNT):
        flux = _TRUE_FLUX if index == _TARGET_INDEX else float(_STAR_COUNT - index) * 100.0 + 5000.0
        # A small repeating wiggle so the statistics are not degenerate.
        fluxes = [flux * (1.0 + 0.001 * ((frame % 5) - 2)) for frame in range(_FRAME_COUNT)]
        flags = [False] * _FRAME_COUNT
        if index == _TARGET_INDEX:
            for frame in range(_FRAME_COUNT) if target_always_saturated else saturated_frames:
                flags[frame] = True
                fluxes[frame] = _SATURATED_FLUX
        curve = make_curve(
            np.full(_FRAME_COUNT, np.nan),
            flux=fluxes,
            flux_err=np.ones(_FRAME_COUNT),
            saturated=flags,
            detrended=False,
        )
        curve.airmass = np.array([1.0 + 0.01 * frame for frame in range(_FRAME_COUNT)])
        state = make_state(f"Star_{index}", curve=curve)
        state.time_basis = "BJD_TDB"
        states.append(state)
    return states


def _run(states: list[StarRunState]) -> VariabilityAnalyzer:
    """Normalize the stars, detrend them and flag variables.

    Parameters
    ----------
    states : `list` [`StarRunState`]
        The stars, measured in `_FRAME_COUNT` frames.

    Returns
    -------
    analyzer : `VariabilityAnalyzer`
        The analyzer after the three steps.
    """
    analyzer = analyzer_around_states(states, make_frame_table(_FRAME_COUNT))
    analyzer.total_frames = _FRAME_COUNT
    analyzer.normalize_light_curves()
    analyzer.detrend_light_curves_airmass()
    analyzer.identify_variable_stars()
    return analyzer


def test_saturated_points_leave_every_per_frame_array_and_the_arrays_stay_aligned() -> None:
    """Verify the saturated frames leave all the target star's arrays."""
    states = _build_stars(_SATURATED_FRAMES)

    analyzer = _run(states)

    state = states[_TARGET_INDEX]
    curve = state.curve
    kept_frames = [frame for frame in range(_FRAME_COUNT) if frame not in _SATURATED_FRAMES]
    assert curve.frame_index.tolist() == kept_frames
    for array in (
        curve.time_utc,
        curve.time_bjd,
        curve.flux,
        curve.flux_err,
        curve.normalized,
        curve.normalized_err,
        curve.detrended,
        curve.detrended_err,
        curve.saturated,
        curve.nonlinear,
        curve.airmass,
    ):
        assert len(array) == len(kept_frames)
    assert not curve.saturated.any()
    assert curve.airmass == pytest.approx([1.0 + 0.01 * frame for frame in kept_frames])
    removed_times = {utc_seconds(analyzer.frame_table.start_utc[frame]) for frame in _SATURATED_FRAMES}
    assert not removed_times & {float(value) for value in curve.time_utc}
    assert state.time_basis == "BJD_TDB"


def test_the_removed_points_are_kept_and_come_back_flagged_in_the_stored_light_curve() -> None:
    """Verify the saturated points are set aside, then stored flagged.

    The star keeps the removed points in `saturated_points`, with their own
    raw flux and no normalized or detrended value. The stored light curve has
    them again, in time order and flagged, with a NaN normalized and
    detrended flux, and the other points keep their values.
    """
    states = _build_stars(_SATURATED_FRAMES)

    analyzer = _run(states)

    state = states[_TARGET_INDEX]
    held_back = state.saturated_points
    assert held_back is not None
    assert held_back.frame_index.tolist() == list(_SATURATED_FRAMES)
    assert held_back.saturated.all()
    assert held_back.flux == pytest.approx([_SATURATED_FLUX] * len(_SATURATED_FRAMES))
    assert np.isnan(held_back.normalized).all()
    assert np.isnan(held_back.detrended).all()
    assert state.saturated_removed == len(_SATURATED_FRAMES)

    series = build_time_series(
        state.curve, analyzer.frame_table, dict(_META), saturated_points=held_back, target_id="M 99"
    )

    assert len(series) == _FRAME_COUNT
    flagged = np.asarray(series["saturated"], dtype=bool)
    assert np.flatnonzero(flagged).tolist() == list(_SATURATED_FRAMES)
    normalized = np.asarray(series["normalized_flux"], dtype=float)
    detrended = np.asarray(series["detrended_flux"], dtype=float)
    assert np.isnan(normalized[flagged]).all()
    assert np.isnan(detrended[flagged]).all()
    assert np.isfinite(normalized[~flagged]).all()
    assert np.isfinite(detrended[~flagged]).all()
    assert series["frame_path"].tolist() == analyzer.frame_table.path
    # A star that never saturated stores no flagged point.
    clean = states[0]
    clean_series = build_time_series(clean.curve, analyzer.frame_table, dict(_META))
    assert not np.asarray(clean_series["saturated"], dtype=bool).any()


def test_statistics_are_computed_without_the_saturated_points() -> None:
    """Verify the star's statistics ignore the removed points."""
    saturated_field = _build_stars(_SATURATED_FRAMES)
    clean_field = _build_stars(())

    _run(saturated_field)
    _run(clean_field)
    clean_target = clean_field[_TARGET_INDEX]

    target = saturated_field[_TARGET_INDEX]
    # The saturated flux (2.5 times the true level) would lift the scatter far
    # above the wiggle of 0.1 percent if it were kept.
    assert target.mean_flux == pytest.approx(clean_target.mean_flux, rel=0.01)
    assert target.coefficient_of_variation is not None
    assert target.coefficient_of_variation < 0.01
    assert target.coefficient_of_variation == pytest.approx(clean_target.coefficient_of_variation, abs=0.002)
    assert max(target.curve.flux) < _SATURATED_FLUX
    assert median_light_curve_scatter_mag(saturated_field) < 0.01


def test_each_star_records_how_many_points_were_removed() -> None:
    """Verify the per-star count and the input-quality fraction."""
    states = _build_stars(_SATURATED_FRAMES)

    _run(states)

    target = states[_TARGET_INDEX]
    assert target.saturated_removed == len(_SATURATED_FRAMES)
    assert target.reason is None
    assert target.input_quality.saturated_fraction == pytest.approx(len(_SATURATED_FRAMES) / _FRAME_COUNT)
    assert all(state.saturated_removed == 0 for state in states if state is not target)
    assert all(state.saturated_points is None for state in states if state is not target)


def test_the_run_counts_are_emitted_as_measurements() -> None:
    """Verify the run-level counts reach the stored measurements."""
    inputs = photometry_fixture_inputs()
    context = PipelineRunContext(
        "M 99", "photometry", "1.3.0", "job-1", "job-1", datetime(2026, 10, 22, tzinfo=UTC)
    )

    measurements = photometry_run_measurements(
        photometry_fixture_metrics(), photometry_fixture_gates(), inputs, context
    )

    values = {measurement.metric: measurement.value for measurement in measurements}
    assert values[PHOTOMETRY_SATURATED_POINTS_REMOVED_COUNT] == pytest.approx(12.0)
    assert values[PHOTOMETRY_STARS_WITH_SATURATED_POINTS_COUNT] == pytest.approx(3.0)
    assert PhotometryRunInputs().saturated_points_removed is None


def test_a_star_saturated_in_every_frame_has_no_light_curve_but_says_why() -> None:
    """Verify an all-saturated star stays listed with a reason."""
    states = _build_stars((), target_always_saturated=True)

    _run(states)

    target = states[_TARGET_INDEX]
    assert len(target.curve) == 0
    assert len(target.curve.flux) == 0
    assert len(target.curve.normalized) == 0
    assert target.saturated_removed == _FRAME_COUNT
    assert target.saturated_points is not None
    assert len(target.saturated_points) == _FRAME_COUNT
    assert "saturated in every frame" in target.reason
    assert target.mean_flux is None
    assert target.coefficient_of_variation is None
    assert target.input_quality.saturated_fraction == pytest.approx(1.0)
    assert target.input_quality.frames_measured == 0


def test_a_star_left_with_too_few_points_gets_no_statistics_or_search() -> None:
    """Verify a star left with two points has no scatter and no search."""
    states = _build_stars(tuple(range(_FRAME_COUNT - 2)))

    _run(states)

    target = states[_TARGET_INDEX]
    assert len(target.curve) == 2
    assert target.saturated_removed == _FRAME_COUNT - 2
    assert target.coefficient_of_variation is None
    assert len(target.curve) < resolve(MINIMUM_POINTS_FOR_PERIOD_SEARCH).value


def test_the_removal_is_logged_as_a_warning_the_job_can_list(caplog: pytest.LogCaptureFixture) -> None:
    """Verify the run's warning collector receives the removal."""
    states = _build_stars(_SATURATED_FRAMES)

    with collect_logged_warnings() as collector, caplog.at_level(logging.WARNING):
        _run(states)

    texts = [warning.message for warning in collector.warnings()]
    assert any("removed 4 saturated point(s) from the light curves of 1 star(s)" in text for text in texts)


def test_a_run_with_no_saturation_is_unchanged() -> None:
    """Verify nothing is removed, counted or logged when no star saturates."""
    states = _build_stars(())

    with collect_logged_warnings() as collector:
        _run(states)

    for state in states:
        assert state.saturated_removed == 0
        assert state.saturated_points is None
        assert state.reason is None
        assert len(state.curve) == _FRAME_COUNT
        assert np.all(np.isfinite(state.curve.normalized))
    assert not any("Saturation" in warning.message for warning in collector.warnings())
