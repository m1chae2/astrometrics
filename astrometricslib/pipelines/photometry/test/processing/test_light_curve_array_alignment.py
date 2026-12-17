"""Purpose: Regression tests for per-frame light-curve array alignment.

Description: A star's `WorkingLightCurve` holds one array per measured
quantity (time, flux, flags, airmass, normalized and detrended values and
their errors), and entry i of each describes the same frame. A point also
names its frame by `frame_index`. `normalize_light_curves` drops frames twice
(those without a normalization factor, then per-star sigma clipping), and
both filters must apply to every array. Rewriting only some of them once left
the rest longer and positionally misaligned, so a flux was later paired with
a different frame's saturation verdict; recorded M 106 light curves showed 52
fluxes against 61 saturation flags because of it. These tests check that
every array keeps one length and that each point still belongs to its own
frame after each drop.
"""

from dataclasses import fields

import numpy as np
import pytest

from astrometricslib.pipelines.photometry.processing.variability_analyzer import VariabilityAnalyzer
from astrometricslib.pipelines.photometry.test.state_helpers import (
    analyzer_around_states,
    make_curve,
    make_frame_table,
    make_state,
)
from astrometricslib.pipelines.photometry.working_light_curve import StarRunState, utc_seconds

_FRAME_COUNT = 40


def _build_star(star_id: str, flux_per_frame: list[float]) -> StarRunState:
    """Build one star whose per-frame arrays all start aligned.

    Parameters
    ----------
    star_id : `str`
        The star's id.
    flux_per_frame : `list` [`float`]
        The star's raw flux in each frame.

    Returns
    -------
    state : `StarRunState`
        A star with equal-length arrays, not yet normalized, whose airmass
        rises by 0.01 per frame.
    """
    count = len(flux_per_frame)
    curve = make_curve(np.full(count, np.nan), flux=flux_per_frame, detrended=False)
    curve.airmass = np.array([1.0 + 0.01 * index for index in range(count)])
    return make_state(star_id, curve=curve)


def _run(states: list[StarRunState]) -> VariabilityAnalyzer:
    """Normalize the given stars through a configured analyzer.

    Parameters
    ----------
    states : `list` [`StarRunState`]
        The stars, measured in `_FRAME_COUNT` frames.

    Returns
    -------
    analyzer : `VariabilityAnalyzer`
        The analyzer after `normalize_light_curves` has run.
    """
    analyzer = analyzer_around_states(states, make_frame_table(_FRAME_COUNT))
    analyzer.normalize_light_curves()
    return analyzer


def _assert_points_belong_to_their_frames(analyzer: VariabilityAnalyzer, state: StarRunState) -> None:
    """Check every array has one length and each point names its own frame.

    Parameters
    ----------
    analyzer : `VariabilityAnalyzer`
        The analyzer that holds the frame table.
    state : `StarRunState`
        The star to check.
    """
    curve = state.curve
    lengths = {field.name: len(getattr(curve, field.name)) for field in fields(curve)}
    assert set(lengths.values()) == {len(curve)}, lengths
    for position, frame in enumerate(curve.frame_index.tolist()):
        assert curve.time_utc[position] == pytest.approx(utc_seconds(analyzer.frame_table.start_utc[frame]))
        assert curve.airmass[position] == pytest.approx(1.0 + 0.01 * frame)


# Frames from this index on carry no usable flux for any star, so they
# never get a normalization factor and are dropped from every light
# curve. That drop is the path that used to leave the saturation flags and
# airmasses at their original length.
_UNUSABLE_FRAME_START = 30


def _build_stars_with_unusable_tail() -> list[StarRunState]:
    """Build stars measured on only the first frames of the sequence.

    Returns
    -------
    states : `list` [`StarRunState`]
        Stars whose trailing frames carry zero flux.
    """
    return [
        _build_star(
            f"Star_{index}",
            [1000.0 + index if frame < _UNUSABLE_FRAME_START else 0.0 for frame in range(_FRAME_COUNT)],
        )
        for index in range(40)
    ]


def test_every_per_frame_array_stays_the_same_length() -> None:
    """Verify dropped frames are removed from every per-frame array."""
    analyzer = _run(_build_stars_with_unusable_tail())

    for state in analyzer.states:
        # The unusable tail really was dropped, so this exercises the
        # filter rather than passing because nothing changed.
        assert len(state.curve) == _UNUSABLE_FRAME_START
        assert state.curve.frame_index.tolist() == list(range(_UNUSABLE_FRAME_START))
        _assert_points_belong_to_their_frames(analyzer, state)


def test_arrays_stay_aligned_when_sigma_clipping_drops_frames() -> None:
    """Verify the per-star clipping pass filters every array alike.

    One star carries a single wild outlier so the clipping pass actually
    removes a frame, which is the path that previously left the saturation
    flags and airmasses behind at their original length.
    """
    states = [_build_star(f"Star_{index}", [1000.0 + index] * _FRAME_COUNT) for index in range(40)]
    outlier = states[0]
    outlier.curve.flux[7] = 500000.0
    outlier.curve.saturated[7] = True

    analyzer = _run(states)

    for state in analyzer.states:
        _assert_points_belong_to_their_frames(analyzer, state)
    assert 7 not in outlier.curve.frame_index.tolist()


def test_a_saturated_frame_is_removed_and_the_arrays_stay_aligned() -> None:
    """Verify the saturated frame leaves and the arrays stay aligned.

    A saturated point is removed from the star's light curve (see
    `VariabilityAnalyzer._remove_saturated_points`), so no flag remains and
    each surviving airmass still belongs to its own frame. The point is kept
    in `saturated_points`, on its own frame.
    """
    states = [_build_star(f"Star_{index}", [1000.0 + index] * _FRAME_COUNT) for index in range(40)]

    # Mark one frame saturated on a star that will not be clipped.
    marked = states[5]
    marked.curve.saturated[3] = True

    analyzer = _run(states)

    curve = marked.curve
    assert 3 not in curve.frame_index.tolist()
    assert len(curve) == _FRAME_COUNT - 1
    assert not curve.saturated.any()
    _assert_points_belong_to_their_frames(analyzer, marked)
    assert marked.saturated_removed == 1
    assert marked.saturated_points is not None
    assert marked.saturated_points.frame_index.tolist() == [3]
    assert marked.saturated_points.time_utc[0] == pytest.approx(
        utc_seconds(analyzer.frame_table.start_utc[3])
    )
    assert marked.saturated_points.saturated.all()
