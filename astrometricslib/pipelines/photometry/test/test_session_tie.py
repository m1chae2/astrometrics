"""Tests that sessions are tied to the field before they are joined.

Purpose: each session divides a star's flux by its own comparison
ensemble. When two sessions share no comparison star, every star's
normalized level differs by one common factor (about 1.97 on M 57). These
tests build synthetic sessions with a known factor and check that the tie
finds it, that a constant star then joins without a step, that a star with a
real change between sessions keeps it, that a session with too few shared
stars is left untied with a reason and a warning, and that catalog variables
and flagged stars stay out of the factor.
"""

import logging
from datetime import date

import numpy as np
import pytest

from astrometricslib.models.quality.quality_summary import SessionTieRecord
from astrometricslib.models.target import Target
from astrometricslib.pipelines.photometry.batch import _match_and_merge_across_sessions
from astrometricslib.pipelines.photometry.processing.variability_analyzer import (
    identify_long_term_variable_candidates,
)
from astrometricslib.pipelines.photometry.session_tie import (
    MINIMUM_TIE_STARS,
    measure_session_tie,
    scale_session_stars,
)
from astrometricslib.pipelines.photometry.test.state_helpers import analyzer_stub, make_state
from astrometricslib.pipelines.photometry.test.test_between_session_variability import _session_state
from astrometricslib.pipelines.photometry.working_light_curve import StarRunState
from astrometricslib.pipelines.shared.target_sessions import TargetSession

# The ensemble factor of the second session, the size seen on M 57.
_FIELD_FACTOR = 1.965
_STAR_COUNT = 40

# The sky position of pixel (0, 0) and the scale of the flat map the old
# tests used, 0.0001 degrees per pixel. A star at pixel x sits at
# `_FIELD_RA_DEG + x * _DEGREES_PER_PIXEL`, so the same star index in two
# sessions is at the same place on the sky.
_FIELD_RA_DEG = 100.0
_FIELD_DEC_DEG = 20.0
_DEGREES_PER_PIXEL = 0.0001


def _make_session(index: int) -> TargetSession:
    """Build a session record for night `index`.

    Parameters
    ----------
    index : `int`
        Session number, used for the id and the night.

    Returns
    -------
    session : `TargetSession`
        The session record.
    """
    return TargetSession(
        id=f"T:night{index}",
        target_id="T",
        night_date=date(2026, 1, 1 + index),
        gain="800",
        offset="0",
        frame_paths=[f"night{index}_frame0.fits"],
    )


def _make_star(session: TargetSession, position: int, level: float, seed: int) -> StarRunState:
    """Build a star at a known sky position with a one-session light curve.

    Parameters
    ----------
    session : `TargetSession`
        The session the star was measured in.
    position : `int`
        Index of the star in the field; it sets the place on the sky, so the
        same index in two sessions is the same star.
    level : `float`
        The star's normalized level in this session.
    seed : `int`
        Noise seed.

    Returns
    -------
    state : `StarRunState`
        The star with its light curve.
    """
    day = 10 * int(session.id[-1])
    pixel_x = 30.0 * position + 10.0
    return _session_state(
        f"{session.id}:s{position}",
        level,
        day,
        seed,
        ra_deg=_FIELD_RA_DEG + pixel_x * _DEGREES_PER_PIXEL,
    )


def _merge(
    levels_by_session: list[list[float]],
    session_flagged_positions: list[set[int]] | None = None,
    catalog_variable_positions: set[int] | None = None,
    tie_positions: set[int] | None = None,
) -> tuple[list[StarRunState], list[SessionTieRecord]]:
    """Merge synthetic sessions through the real matching code.

    Parameters
    ----------
    levels_by_session : `list` [`list` [`float`]]
        For each session, the normalized level of the star at each position.
    session_flagged_positions : `list` [`set` [`int`]], optional
        For each session, the star positions its variability search flagged.
    catalog_variable_positions : `set` [`int`], optional
        Star positions a catalog lists as variable, in every session.
    tie_positions : `set` [`int`], optional
        The star positions that may serve as tie stars, in every session. By
        default every star may.

    Returns
    -------
    merged : `list` [`StarRunState`]
        The merged stars.
    records : `list` [`SessionTieRecord`]
        The tie record of each session.
    """
    sessions = [_make_session(index) for index in range(len(levels_by_session))]
    flagged_sets = session_flagged_positions or [set() for _ in sessions]
    catalog_variables = catalog_variable_positions or set()
    results = []
    for index, (session, levels) in enumerate(zip(sessions, levels_by_session, strict=True)):
        stars = [
            _make_star(session, position, level, seed=1000 * index + position)
            for position, level in enumerate(levels)
        ]
        analyzer = analyzer_stub(
            stars,
            ensemble_size=20,
            ensemble_flux=5000.0 * (1 + index),
            day_offset=10.0 * index,
            listed_variable=[position in catalog_variables for position in range(len(stars))],
        )
        results.append((analyzer, [stars[position] for position in sorted(flagged_sets[index])]))
    records: list[SessionTieRecord] = []
    merged, _missing, _count = _match_and_merge_across_sessions(
        sessions,
        results,
        Target(id="T"),
        session_wcs_map={session.id: object() for session in sessions},
        session_tie_records=records,
        tie_star_ids_by_session=(
            None
            if tie_positions is None
            else [{f"{session.id}:s{position}" for position in tie_positions} for session in sessions]
        ),
    )
    return merged, records


def _merged_by_position(merged: list[StarRunState], position: int) -> StarRunState:
    """Pick the merged star at a field position.

    Parameters
    ----------
    merged : `list` [`StarRunState`]
        The merged stars.
    position : `int`
        The star's index in the field.

    Returns
    -------
    star : `StarRunState`
        The star whose canonical id is the first session's id for `position`.
    """
    return next(star for star in merged if star.star_id == f"T:night0:s{position}")


def test_measure_session_tie_recovers_the_factor_and_clips_outliers() -> None:
    """The factor is the clipped median of the ratios, not their mean."""
    rng = np.random.default_rng(3)
    session_levels = rng.uniform(0.5, 2.0, 60)
    reference_levels = session_levels * 0.5 * (1 + rng.normal(0.0, 0.02, 60))
    # Three stars that really changed would drag a mean, not a clipped
    # median.
    reference_levels[:3] *= 3.0

    record = measure_session_tie("b", "a", reference_levels.tolist(), session_levels.tolist())

    assert record.status == "tied"
    assert record.factor == pytest.approx(0.5, rel=0.01)
    assert record.tie_star_count == 57
    assert record.spread == pytest.approx(0.02, abs=0.01)
    assert record.uncertainty == pytest.approx(1.2533 * record.spread / np.sqrt(57), rel=1e-6)


def test_measure_session_tie_without_enough_stars_is_untied_with_a_reason() -> None:
    """Fewer stars than the minimum leave the session untied and say why."""
    from astrometricslib.foundation.parameters import resolve

    minimum = int(resolve(MINIMUM_TIE_STARS).value)
    levels = [1.0 + 0.01 * index for index in range(minimum - 1)]

    record = measure_session_tie("b", "a", levels, [2.0 * level for level in levels])

    assert record.status == "untied"
    assert record.factor is None
    assert f"only {minimum - 1} tie star" in (record.reason or "")
    assert measure_session_tie("b", "a", [], []).status == "untied"


def test_scale_session_stars_scales_levels_and_errors_but_not_raw_flux() -> None:
    """The tie scales normalized and detrended values and errors, not raw."""
    session = _make_session(0)
    star = _make_star(session, 0, 1.0, seed=5)
    point_count = len(star.curve)
    star.curve.normalized_err = np.full(point_count, 0.01)
    star.curve.detrended_err = np.full(point_count, 0.02)
    star.mean_flux = 1.0
    raw = star.curve.flux.copy()
    normalized = star.curve.normalized.copy()

    scale_session_stars([star, make_state("no-light-curve")], 2.0)

    np.testing.assert_array_equal(star.curve.flux, raw)
    assert star.curve.normalized == pytest.approx(2.0 * normalized)
    assert star.curve.normalized_err[0] == pytest.approx(0.02)
    assert star.curve.detrended_err[0] == pytest.approx(0.04)
    assert star.mean_flux == pytest.approx(2.0)


def test_a_constant_star_joins_without_a_step_when_the_ensembles_differ() -> None:
    """A field factor of 1.965 is removed, so pooled scatter is small."""
    merged, records = _merge([[1.0] * _STAR_COUNT, [1.0 * _FIELD_FACTOR] * _STAR_COUNT])

    assert [record.status for record in records] == ["reference", "tied"]
    assert records[1].factor == pytest.approx(1 / _FIELD_FACTOR, rel=0.01)
    assert records[1].tie_star_count >= 30
    constant = _merged_by_position(merged, 5)
    # Untied, the 1.965 step alone would give a CV near 0.33.
    assert constant.coefficient_of_variation < 0.03
    levels = [summary.median_normalized_flux for summary in constant.sessions]
    assert levels[1] / levels[0] == pytest.approx(1.0, abs=0.02)
    assert [summary.tie_status for summary in constant.sessions] == ["reference", "tied"]
    assert identify_long_term_variable_candidates(merged) == []


def test_a_real_change_between_sessions_survives_the_tie() -> None:
    """A star 0.3 mag fainter in session B stays 0.759 times as bright."""
    levels_a = [1.0] * _STAR_COUNT
    levels_b = [_FIELD_FACTOR] * _STAR_COUNT
    levels_b[7] = _FIELD_FACTOR * 0.759
    merged, _records = _merge([levels_a, levels_b])

    flagged = identify_long_term_variable_candidates(merged)

    assert [state.star_id for state in flagged] == ["T:night0:s7"]
    summaries = flagged[0].sessions
    assert summaries[1].median_normalized_flux / summaries[0].median_normalized_flux == pytest.approx(
        0.759, abs=0.02
    )
    assert flagged[0].between_session_amplitude_mag == pytest.approx(0.30, abs=0.03)


def test_three_sessions_are_all_tied_to_the_reference_session() -> None:
    """Each later session gets its own factor onto the first session."""
    merged, records = _merge([
        [1.0] * _STAR_COUNT,
        [1.5] * _STAR_COUNT,
        [0.8] * _STAR_COUNT,
    ])

    assert [record.status for record in records] == ["reference", "tied", "tied"]
    assert records[1].factor == pytest.approx(1 / 1.5, rel=0.01)
    assert records[2].factor == pytest.approx(1 / 0.8, rel=0.01)
    assert _merged_by_position(merged, 3).coefficient_of_variation < 0.03


def test_the_session_with_the_most_measured_stars_is_the_reference() -> None:
    """The reference is the session with the most stars, not the earliest."""
    merged, records = _merge([[1.0] * 25, [2.0] * _STAR_COUNT])

    assert records[0].reference_session_id == "T:night1"
    assert [record.status for record in records] == ["tied", "reference"]
    assert records[0].factor == pytest.approx(2.0, rel=0.01)
    assert merged


def test_a_session_with_too_few_shared_stars_stays_untied_and_warns(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Five shared stars are too few: untied, with a reason and a warning."""
    with caplog.at_level(logging.WARNING):
        merged, records = _merge([[1.0] * 5, [_FIELD_FACTOR] * 5])

    assert records[1].status == "untied"
    assert records[1].factor is None
    assert "tie star" in (records[1].reason or "")
    assert any("was not tied to the field" in message for message in caplog.messages)
    star = _merged_by_position(merged, 0)
    summaries = star.sessions
    assert summaries[1].tie_status == "untied"
    assert summaries[1].median_normalized_flux == pytest.approx(_FIELD_FACTOR, abs=0.05)
    # An untied session is not comparable: no between-session amplitude.
    identify_long_term_variable_candidates(merged)
    assert star.between_session_amplitude_mag is None


def test_catalog_variables_and_flagged_stars_are_left_out_of_the_factor() -> None:
    """Catalog variables and flagged stars do not move the factor.

    Twenty-five constant stars rise by a factor of 2 between the sessions.
    Fifteen catalog variables, ten flagged stars and fifteen more stars keep
    a ratio of 1. Counted, the 40 stars at a ratio of 1 would outnumber the 25
    and set the median to 1. With the 25 catalog and flagged stars left out,
    the 25 constant stars outnumber the 15 that remain, so the tie finds 0.5.
    """
    count = 65
    levels_a = [1.0] * count
    levels_b = [2.0] * 25 + [1.0] * 40
    catalog_variables = set(range(25, 40))
    flagged_positions = [set(range(40, 50)), set()]

    _merged, records = _merge(
        [levels_a, levels_b],
        session_flagged_positions=flagged_positions,
        catalog_variable_positions=catalog_variables,
    )

    assert records[1].status == "tied"
    assert records[1].factor == pytest.approx(0.5, rel=0.02)
    # Positions 50 to 64 keep a ratio of 1 and stay in with the first 25 stars.
    assert records[1].tie_star_count <= 40


def test_a_tied_session_logs_its_factor_stars_and_spread(caplog: pytest.LogCaptureFixture) -> None:
    """A tied session logs one INFO line: factor, shared stars, spread."""
    with caplog.at_level(logging.INFO):
        _merge([[1.0] * _STAR_COUNT, [_FIELD_FACTOR] * _STAR_COUNT])

    lines = [message for message in caplog.messages if "tied to" in message and "factor" in message]
    assert len(lines) == 1
    assert "factor 0.509" in lines[0]
    assert f"from {_STAR_COUNT} shared stars" in lines[0]
    assert "spread" in lines[0]


def test_the_tie_follows_the_stars_it_is_limited_to() -> None:
    """Faint stars that outnumber the bright ones do not set the factor.

    The bright stars' second session sits at a factor of 1.965 and the faint
    stars' at 1.5, as when a faint star's level carries a sky-level error.
    With every star as a tie star the faint ones, being most, set the factor.
    Limited to the bright stars it is theirs, and the bright stars join
    without a step.
    """
    bright = 25
    faint = 60
    levels = [[1.0] * (bright + faint), [_FIELD_FACTOR] * bright + [1.5] * faint]

    _merged, every_star = _merge(levels)
    merged, bright_only = _merge(levels, tie_positions=set(range(bright)))

    assert every_star[1].factor == pytest.approx(1.0 / 1.5, rel=0.02)
    assert bright_only[1].factor == pytest.approx(1.0 / _FIELD_FACTOR, rel=0.02)
    assert bright_only[1].tie_star_count == bright
    joined = _merged_by_position(merged, 0).curve.normalized
    assert float(np.std(joined) / np.mean(joined)) < 0.02


def test_the_long_term_floor_follows_the_widest_tie_spread() -> None:
    """The floor is 3 spreads in magnitudes, never under 0.02 mag."""
    from astrometricslib.pipelines.photometry.processing.variability_analyzer import (
        long_term_amplitude_floor_mag,
    )

    assert long_term_amplitude_floor_mag([]) == pytest.approx(0.02)
    assert long_term_amplitude_floor_mag([None, 0.004]) == pytest.approx(0.02)
    assert long_term_amplitude_floor_mag([0.0068, 0.0083]) == pytest.approx(2.5 / np.log(10) * 3 * 0.0083)
    assert long_term_amplitude_floor_mag([0.0083]) > 0.02


def test_a_change_inside_the_tie_spread_is_not_flagged() -> None:
    """A 0.025 mag change is flagged at 0.02 mag but not at 3 spreads."""
    from astrometricslib.pipelines.photometry.processing.variability_analyzer import (
        identify_long_term_variable_candidates,
        long_term_amplitude_floor_mag,
    )

    change = 10 ** (0.4 * 0.025)
    merged, _records = _merge([
        [1.0] * _STAR_COUNT,
        [_FIELD_FACTOR] * (_STAR_COUNT - 1) + [_FIELD_FACTOR * change],
    ])
    star = _merged_by_position(merged, _STAR_COUNT - 1)

    assert star in identify_long_term_variable_candidates(merged, significance_threshold=0.0)
    floor = long_term_amplitude_floor_mag([0.0083])
    assert star not in identify_long_term_variable_candidates(
        merged, significance_threshold=0.0, minimum_amplitude_mag=floor
    )


def test_a_night_of_four_points_is_not_used_for_long_term_judging() -> None:
    """A night of four points is not used for long-term judging."""
    from types import SimpleNamespace

    from astrometricslib.pipelines.photometry.processing.variability_analyzer import (
        _between_session_change,
    )

    def night(points: int, level: float) -> SimpleNamespace:
        """Make a session summary.

        Returns
        -------
        summary : `SimpleNamespace`
            The summary.
        """
        return SimpleNamespace(
            tie_status="tied",
            median_normalized_flux=level,
            normalized_flux_scatter=0.01,
            point_count=points,
            tie_err=0.0,
        )

    short = SimpleNamespace(sessions=[night(30, 1.0), night(4, 1.2)])
    enough = SimpleNamespace(sessions=[night(30, 1.0), night(5, 1.2)])

    assert _between_session_change(short) is None
    assert _between_session_change(enough) is not None


def _short_night(level: float, position: int, session: TargetSession, points: int) -> StarRunState:
    """Build a star of a night with only a few pictures.

    Returns
    -------
    state : `StarRunState`
        The star of `_make_star`, cut to `points`.
    """
    state = _make_star(session, position, level, seed=position)
    state.curve = state.curve.keep(np.arange(len(state.curve)) < points)
    return state


def _merge_short(
    points: int, shared: int, flatless_session_ids: tuple[str, ...] = ()
) -> tuple[list[StarRunState], list[SessionTieRecord]]:
    """Merge a night of `points` pictures with a full night.

    Returns
    -------
    merged, records : `list`, `list`
        The merged stars and the tie records.
    """
    sessions = [_make_session(0), _make_session(1)]
    results = [
        (
            analyzer_stub(
                [_short_night(_FIELD_FACTOR, position, sessions[0], points) for position in range(shared)],
                ensemble_size=20,
                ensemble_flux=5000.0,
                day_offset=0.0,
                listed_variable=[False] * shared,
            ),
            [],
        ),
        (
            analyzer_stub(
                [
                    _make_star(sessions[1], position, 1.0, seed=100 + position)
                    for position in range(_STAR_COUNT + 5)
                ],
                ensemble_size=20,
                ensemble_flux=9000.0,
                day_offset=10.0,
                listed_variable=[False] * (_STAR_COUNT + 5),
            ),
            [],
        ),
    ]
    records: list[SessionTieRecord] = []
    merged, _missing, _count = _match_and_merge_across_sessions(
        sessions,
        results,
        Target(id="T"),
        session_wcs_map={session.id: object() for session in sessions},
        session_tie_records=records,
        flatless_session_ids=flatless_session_ids,
    )
    return merged, records


def test_a_night_without_flats_is_left_untied_and_out_of_the_joined_series() -> None:
    """Its raw fluxes stay; its brightness is not compared with the other's."""
    short_night = _make_session(0).id

    merged, records = _merge_short(points=3, shared=_STAR_COUNT, flatless_session_ids=(short_night,))

    by_session = {record.session_id: record for record in records}
    assert by_session[short_night].status == "untied"
    assert by_session[short_night].reason == "the night has no matching flats"
    assert by_session[_make_session(1).id].status == "reference"
    star = _merged_by_position(merged, 3)
    assert np.isfinite(star.curve.flux).all()
    assert np.isfinite(star.curve.normalized).sum() == len(star.curve) - 3


def test_a_night_of_two_pictures_is_tied_and_no_constant_star_steps() -> None:
    """The long-term search needs more points; the tie does not."""
    merged, records = _merge_short(points=2, shared=_STAR_COUNT)

    assert [record.status for record in records] == ["tied", "reference"]
    star = _merged_by_position(merged, 3)
    assert np.nanmedian(star.curve.normalized) == pytest.approx(1.0, rel=0.05)
    assert np.ptp(star.curve.normalized) < 0.2


def test_an_untied_night_stays_out_of_the_joined_series() -> None:
    """Raw fluxes stay; the other night's scale and statistics are kept."""
    merged, records = _merge_short(points=3, shared=5)

    assert records[0].status == "untied"
    assert "only 5 tie star(s) were usable" in records[0].reason
    star = _merged_by_position(merged, 3)
    assert np.isfinite(star.curve.flux).all()
    known = np.isfinite(star.curve.normalized)
    assert known.sum() == len(star.curve) - 3
    assert np.median(star.curve.normalized[known]) == pytest.approx(1.0, rel=0.05)
    # The variation is that of the tied night alone, with no step in it.
    assert star.coefficient_of_variation < 0.1


def test_the_reason_says_the_stars_were_seen_but_could_not_serve() -> None:
    """One picture gives no level; the reason must not say no star was seen."""
    _merged, records = _merge_short(points=1, shared=_STAR_COUNT)

    assert records[0].status == "untied"
    assert f"{_STAR_COUNT} star(s) were measured in both" in records[0].reason
