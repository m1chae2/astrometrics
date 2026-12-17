"""Purpose: Check the batched cross-session merge steps against per-star code.

Description: Merging the sessions of a target used to take the median and
scatter of each star's light curve one star at a time, in the session summary,
in the tie-star level and in the merged curve's own mean and scatter. They are
now found for all the stars of a session together
(`_normalized_flux_statistics`,
`_tie_levels`, `_record_merged_statistics`). These tests keep the old per-star
code as a private reference and run both on a population of run states
(`StarRunState`) shaped like a real
target: stars with different numbers of points, values that are not finite,
a star with a single point and one with none, stars at or below zero level,
stars with a saturated point removed, stars a catalog lists as variable, and
close neighbors that the position match must pair one to one. The end-to-end
test wraps the real merge so that every batched call is compared with the
per-star answer on the very inputs the merge gave it.
"""

from dataclasses import fields
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import astropy.units as u
import numpy as np
import pytest
from astropy.wcs import WCS

from astrometricslib.models.light_curve import SessionPhotometry
from astrometricslib.models.quality.quality_summary import FrameEnsembleComposition
from astrometricslib.pipelines.photometry import batch
from astrometricslib.pipelines.photometry.batch import (
    _match_and_merge_across_sessions,
    _merge_light_curve_segments,
    _merge_light_curves,
    _record_merged_statistics,
    _summarize_session_for_stars,
    _tie_levels,
)
from astrometricslib.pipelines.photometry.processing.variability_analyzer import (
    flux_mean_and_coefficient_of_variation,
)
from astrometricslib.pipelines.photometry.test.state_helpers import make_state
from astrometricslib.pipelines.photometry.working_light_curve import StarRunState, WorkingLightCurve
from astrometricslib.utilities.robust_statistics import robust_sigma

START = datetime(2026, 9, 24, 3, 0, tzinfo=UTC)


def _old_summary(
    session_id: str, analyzer: Any, curve: WorkingLightCurve, tie: Any | None = None
) -> SessionPhotometry:
    """Summarize one star's session with the old per-star code.

    Returns
    -------
    summary : `SessionPhotometry`
        The record the one-star code made.
    """
    normalized = curve.normalized[np.isfinite(curve.normalized)]
    median_level = float(np.median(normalized)) if normalized.size else None
    scatter = robust_sigma(normalized) if normalized.size >= 2 else None
    ensemble_sizes = [c.ensemble_size for c in getattr(analyzer, "frame_ensemble_composition", None) or []]
    ensemble_fluxes = [
        float(flux) for flux in (getattr(analyzer, "frame_reference_flux", None) or {}).values() if flux > 0
    ]
    comparison_set = getattr(analyzer, "comparison_set", None)
    return SessionPhotometry(
        session_id=session_id,
        point_count=int(normalized.size),
        median_normalized_flux=median_level,
        normalized_flux_scatter=scatter,
        comparison_star_count=int(np.median(ensemble_sizes)) if ensemble_sizes else None,
        ensemble_median_flux=float(np.median(ensemble_fluxes)) * u.adu / u.s if ensemble_fluxes else None,
        comparison_star_ids=list(comparison_set.star_ids) if comparison_set is not None else [],
        comparison_scatter_mag=comparison_set.scatter_mag if comparison_set is not None else None,
        comparison_rejected_count=comparison_set.rejected_count if comparison_set is not None else None,
        tie_status=None if tie is None else tie.status,
        tie_factor=None if tie is None else tie.factor,
        tie_err=None if tie is None else tie.uncertainty,
    )


def _old_tie_level(state: StarRunState, is_listed_variable: bool, minimum_points: int) -> float | None:
    """Find one star's tie level with the old per-star code.

    Returns
    -------
    level : `float` or `None`
        The median of the finite normalized fluxes, or `None`.
    """
    if state.saturated_removed > 0 or is_listed_variable:
        return None
    values = state.curve.normalized[np.isfinite(state.curve.normalized)]
    if values.size < minimum_points:
        return None
    level = float(np.median(values))
    return level if level > 0 else None


def _is_listed_variable(index: int) -> bool:
    """Say whether a catalog lists the star of this index as variable.

    Parameters
    ----------
    index : `int`
        The star's index. The kinds 9 and 10 of `_star` are the listed ones.

    Returns
    -------
    listed : `bool`
        Whether the star is listed as a variable.
    """
    return index % 17 in (9, 10)


def _star(index: int, rng: np.random.Generator, point_count: int, session_shift: float = 0.0) -> StarRunState:
    """Build a star with `point_count` points and one of many odd kinds.

    Returns
    -------
    state : `StarRunState`
        The star, with kind `index % 17` setting its oddity.
    """
    kind = index % 17
    count = point_count - (3 if kind == 1 else 0) - (point_count - 1 if kind == 2 else 0)
    count = 0 if kind == 3 else count
    values = (1.0 + session_shift + rng.normal(0.0, 0.01, max(count, 0))).tolist()
    if kind == 4 and values:
        values[2] = float("nan")
    if kind == 5 and len(values) > 3:
        values[0] = float("nan")
        values[1] = float("nan")
        values[3] = float("inf")
    if kind == 6:
        values = [value - 1.0 for value in values]  # median near zero
    if kind == 7:
        values = [-abs(value) for value in values]  # below zero
    state = make_state(
        f"S{index}",
        values,
        row=index,
        minutes=2.0,
        flux_err=[10.0] * len(values),
        normalized_err=[0.01] * len(values),
        airmass=1.2,
    )
    state.saturated_removed = 3 if kind == 8 else 0
    return state


def _analyzer(point_count: int, star_count: int, seed: int, ensemble_size: int) -> SimpleNamespace:
    """Build a session analyzer holding stars and comparison facts.

    Returns
    -------
    analyzer : `SimpleNamespace`
        The stars and the attributes the merge reads.
    """
    rng = np.random.default_rng(seed)
    return SimpleNamespace(
        states=[_star(i, rng, point_count, 0.0) for i in range(star_count)],
        listed_variable=np.array([_is_listed_variable(i) for i in range(star_count)]),
        frame_ensemble_composition=[
            FrameEnsembleComposition(frame_path=f"f{i}.fits", ensemble_size=ensemble_size + (i % 3))
            for i in range(point_count)
        ],
        frame_reference_flux={START + timedelta(minutes=2 * i): 5000.0 + 10 * i for i in range(point_count)},
        comparison_set=SimpleNamespace(star_ids=["C1", "C2"], scatter_mag=0.01, rejected_count=4),
    )


def _assert_same_curve(first: WorkingLightCurve, second: WorkingLightCurve) -> None:
    """Check that two light curves hold the same numbers, NaN with NaN.

    Parameters
    ----------
    first, second : `WorkingLightCurve`
        The light curves to compare.
    """
    for column in fields(WorkingLightCurve):
        np.testing.assert_array_equal(getattr(first, column.name), getattr(second, column.name))


@pytest.mark.parametrize("point_count", [12, 20])
def test_the_session_summaries_equal_the_per_star_summaries(point_count: int) -> None:
    """Verify every field of every star's summary matches the one-star code."""
    analyzer = _analyzer(point_count, 340, 1, 40)
    curves = [state.curve for state in analyzer.states]
    tie = SimpleNamespace(status="tied", factor=1.02, uncertainty=0.003)

    batched = _summarize_session_for_stars("night_a", analyzer, curves, tie)
    expected = [_old_summary("night_a", analyzer, curve, tie) for curve in curves]

    assert batched == expected
    assert any(summary.point_count == 0 for summary in batched)
    assert any(summary.normalized_flux_scatter is None and summary.point_count == 1 for summary in batched)
    assert any(summary.point_count == point_count - 1 for summary in batched)  # a non-finite value left out


def test_the_tie_levels_equal_the_per_star_levels() -> None:
    """Verify each star's tie level, or `None`, matches the one-star code."""
    analyzer = _analyzer(20, 340, 2, 40)
    listed = analyzer.listed_variable.tolist()
    for minimum_points in (3, 5, 18):
        batched = _tie_levels(analyzer.states, listed, minimum_points)
        expected = [
            _old_tie_level(state, listed[index], minimum_points)
            for index, state in enumerate(analyzer.states)
        ]
        assert batched == expected
    assert any(level is None for level in batched)
    assert any(level is not None for level in batched)


def test_the_merged_curves_get_the_same_mean_and_scatter_as_the_one_at_a_time_merge() -> None:
    """Verify batching the merged statistics changes no number."""
    # A merge changes the first star it is given, so each way builds its own
    # copies of the same stars (same seeds).
    single_first = _analyzer(20, 120, 3, 40).states
    single_second = _analyzer(17, 120, 4, 40).states
    batch_first = _analyzer(20, 120, 3, 40).states
    batch_second = _analyzer(17, 120, 4, 40).states
    merged_one_by_one = [_merge_light_curves(a, b) for a, b in zip(single_first, single_second, strict=True)]
    segments = [_merge_light_curve_segments(a, b) for a, b in zip(batch_first, batch_second, strict=True)]
    _record_merged_statistics(segments)

    for batched, single in zip(segments, merged_one_by_one, strict=True):
        _assert_same_curve(batched.curve, single.curve)
        assert batched.saturated_removed == single.saturated_removed
        assert (batched.mean_flux, batched.coefficient_of_variation) == (
            single.mean_flux,
            single.coefficient_of_variation,
        )
    assert any(state.coefficient_of_variation is None for state in segments)
    assert any(state.coefficient_of_variation is not None for state in segments)


def _sky_world() -> WCS:
    """Build the sky map shared by the test sessions.

    Returns
    -------
    wcs : `astropy.wcs.WCS`
        A tangent-plane map, 1.4 arcsec per pixel.
    """
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [299.9, 22.72]
    wcs.wcs.crpix = [2072, 1411]
    wcs.wcs.cdelt = [-1.4 / 3600, 1.4 / 3600]
    return wcs


def test_the_merge_gives_the_per_star_answers_on_the_inputs_it_really_uses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify the cross-session merge on three sessions with close neighbors.

    The stars are the same in all sessions, with 15 close pairs (1.4 arcsec
    apart) that the one-to-one position match must keep apart. The real merge
    runs, and each batched call it makes (the session summaries and the tie
    levels) is compared with the one-star code on its own inputs. The final
    mean and scatter of every merged star are compared with the one-star code
    too.
    """
    rng = np.random.default_rng(7)
    star_count = 300
    positions = np.column_stack([rng.uniform(300, 3800, star_count), rng.uniform(300, 2500, star_count)])
    positions[1::20] = positions[0::20][: len(positions[1::20])] + np.array([1.0, 0.0])  # close pairs
    sky_ra, sky_dec = _sky_world().wcs_pix2world(positions[:, 0], positions[:, 1], 0)
    sessions, results, wcs_map = [], [], {}
    for number, point_count in enumerate((19, 20, 9)):
        analyzer = _analyzer(point_count, star_count, 10 + number, 40 + number)
        for state, ra_deg, dec_deg in zip(analyzer.states, sky_ra, sky_dec, strict=True):
            state.ra_deg = float(ra_deg)
            state.dec_deg = float(dec_deg)
        session = SimpleNamespace(id=f"session{number}", frame_paths=["frame.fits"])
        sessions.append(session)
        results.append((analyzer, []))
        wcs_map[session.id] = _sky_world()

    checked = {"summaries": 0, "levels": 0}
    real_summaries, real_levels = batch._summarize_session_for_stars, batch._tie_levels

    def checked_summaries(session_id: str, analyzer: Any, light_curves: Any, tie: Any = None) -> list[Any]:
        """Run the batched summaries and compare them with the one-star code.

        Returns
        -------
        summaries : `list`
            The batched summaries.
        """
        summaries = real_summaries(session_id, analyzer, light_curves, tie)
        assert summaries == [_old_summary(session_id, analyzer, curve, tie) for curve in light_curves]
        checked["summaries"] += len(summaries)
        return summaries

    def checked_levels(states: Any, listed_variable: Any, minimum_points: int) -> list[float | None]:
        """Run the batched tie levels and compare them with the one-star code.

        Returns
        -------
        levels : `list`
            The batched levels.
        """
        levels = real_levels(states, listed_variable, minimum_points)
        assert levels == [
            _old_tie_level(state, bool(listed_variable[index]), minimum_points)
            for index, state in enumerate(states)
        ]
        checked["levels"] += len(levels)
        return levels

    monkeypatch.setattr(batch, "_summarize_session_for_stars", checked_summaries)
    monkeypatch.setattr(batch, "_tie_levels", checked_levels)
    target = SimpleNamespace(id="M 27", name="M 27")

    merged, missing, matches = _match_and_merge_across_sessions(
        sessions, results, target, session_wcs_map=wcs_map
    )

    assert missing == []
    assert checked["summaries"] > 600 and checked["levels"] > 600
    assert matches > 300
    for state in merged:
        statistics = flux_mean_and_coefficient_of_variation(state.curve)
        if statistics is None:
            assert state.coefficient_of_variation is None
        else:
            assert (state.mean_flux, state.coefficient_of_variation) == statistics
