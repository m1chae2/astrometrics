"""Tests that a between-session brightness change survives the merge.

Purpose: a star that fades or brightens over days or weeks shows up as a
different normalized level in each observing session. The merge of
sessions must keep those levels, and the long-term search must measure the
change between them. These tests inject a constant star and a star 0.3 mag
fainter in the second session (a flux ratio of 0.759), merge them, and check
that the merge keeps the ratio and the search flags only the fainter star.
"""

import math
from types import SimpleNamespace

import astropy.units as u
import numpy as np
import pytest
from scipy.stats import norm

from astrometricslib.pipelines.photometry.batch import (
    _match_and_merge_across_sessions,
    _merge_light_curves,
    _not_recentered_ids,
    _summarize_session_for_star,
)
from astrometricslib.pipelines.photometry.processing.variability_analyzer import (
    identify_long_term_variable_candidates,
)
from astrometricslib.pipelines.photometry.runner import _format_variable_candidates
from astrometricslib.pipelines.photometry.test.state_helpers import (
    analyzer_stub,
    make_state,
)
from astrometricslib.pipelines.photometry.working_light_curve import StarRunState

# 0.3 mag fainter: 10 ** (-0.4 * 0.3) = 0.7586, written to three places.
_FAINT_RATIO = 0.759
_POINTS_PER_SESSION = 12
_NOISE_SIGMA = 0.01


def _session_state(
    star_id: str, level: float, day_offset: int, seed: int, ra_deg: float = np.nan
) -> StarRunState:
    """Build one session of a star's light curve at a given normalized level.

    Parameters
    ----------
    star_id : `str`
        The star's id.
    level : `float`
        The star's normalized flux for the session before noise is added.
    day_offset : `int`
        Days after the first night that the session starts.
    seed : `int`
        Seed for the noise, so every run sees the same numbers.
    ra_deg : `float`, optional
        The place the star was measured at.

    Returns
    -------
    state : `StarRunState`
        A session with `_POINTS_PER_SESSION` frames, 5 minutes apart.
    """
    rng = np.random.default_rng(seed)
    normalized = level + rng.normal(0.0, _NOISE_SIGMA, _POINTS_PER_SESSION)
    return make_state(star_id, normalized, day_offset=day_offset, ra_deg=ra_deg, dec_deg=20.0)


def _session_summary(state: StarRunState, session_id: str, ensemble_size: int, ensemble_flux: float):  # ruff: ignore[missing-return-annotation-for-private-function]
    """Record what one session contributed to a star.

    Parameters
    ----------
    state : `StarRunState`
        The star as the session measured it.
    session_id : `str`
        The session.
    ensemble_size : `int`
        The comparison stars used in every frame.
    ensemble_flux : `float`
        The ensemble flux in every frame.

    Returns
    -------
    summary : `SessionPhotometry`
        The summary.
    """
    return _summarize_session_for_star(
        session_id,
        analyzer_stub([state], ensemble_size=ensemble_size, ensemble_flux=ensemble_flux),
        state.curve,
    )


def _merged_star(star_id: str, level_a: float, level_b: float, seed: int) -> StarRunState:
    """Build a star seen in two sessions and merge the two light curves.

    Parameters
    ----------
    star_id : `str`
        The id of the merged star.
    level_a, level_b : `float`
        The normalized level in the first and second session.
    seed : `int`
        Base seed for the noise of the two sessions.

    Returns
    -------
    state : `StarRunState`
        A star whose light curve is the merge of the two sessions, with
        session summaries recorded.
    """
    session_a = _session_state(star_id, level_a, 0, seed)
    session_b = _session_state(star_id, level_b, 10, seed + 1)
    session_a.sessions = [_session_summary(session_a, "night_a", 100, 5000.0)]
    session_b.sessions = [_session_summary(session_b, "night_b", 80, 4200.0)]
    return _merge_light_curves(session_a, session_b)


def _second_to_first_median_ratio(state: StarRunState) -> float:
    """Measure the level of the second session relative to the first.

    Parameters
    ----------
    state : `StarRunState`
        A merged star of two sessions with `_POINTS_PER_SESSION` frames each,
        sorted by time.

    Returns
    -------
    ratio : `float`
        Median normalized flux of the later session over that of the
        earlier session.
    """
    fluxes = state.curve.normalized
    return float(np.median(fluxes[_POINTS_PER_SESSION:]) / np.median(fluxes[:_POINTS_PER_SESSION]))


def test_merge_keeps_the_ratio_between_session_levels() -> None:
    """Check the merge does not rescale the second session to the first.

    Session B is 0.759 times session A. After the merge, the median of the
    second session's points must still be 0.759 times the median of the
    first session's points, for both the normalized and the detrended flux.
    """
    star = _merged_star("faint", 1.0, _FAINT_RATIO, seed=10)

    for merged in (star.curve.normalized, star.curve.detrended):
        ratio = np.median(merged[_POINTS_PER_SESSION:]) / np.median(merged[:_POINTS_PER_SESSION])
        assert ratio == pytest.approx(_FAINT_RATIO, abs=0.01)
    assert np.all(np.diff(star.curve.time_utc) >= 0)


def test_long_term_search_flags_only_the_star_that_faded() -> None:
    """Check the injected 0.3 mag fade is flagged and a constant star is not.

    Both stars carry the same noise. The faded star drops from 1.0 to 0.759
    between the two sessions, which is 0.30 mag. The constant star stays at
    1.0. The search must return only the faded star, report an amplitude
    near 0.30 mag for it, and report no meaningful change for the other.
    """
    constant = _merged_star("constant", 1.0, 1.0, seed=20)
    faded = _merged_star("faded", 1.0, _FAINT_RATIO, seed=30)

    flagged = identify_long_term_variable_candidates([constant, faded])

    assert [state.star_id for state in flagged] == ["faded"]
    assert _second_to_first_median_ratio(faded) == pytest.approx(_FAINT_RATIO, abs=0.01)
    assert faded.between_session_amplitude_mag == pytest.approx(0.30, abs=0.03)
    assert faded.between_session_significance > 10.0
    assert constant.between_session_amplitude_mag < 0.02
    assert constant.between_session_significance < 3.0


def test_long_term_search_leaves_the_within_session_scatter_alone() -> None:
    """Check the search does not overwrite the star's own scatter statistics.

    The coefficient of variation measured per session stays on the star,
    so the long-term search does not mix the two quantities.
    """
    faded = _merged_star("faded", 1.0, _FAINT_RATIO, seed=40)
    faded.coefficient_of_variation = 0.011
    faded.mean_flux = 0.9

    identify_long_term_variable_candidates([faded])

    assert faded.coefficient_of_variation == pytest.approx(0.011)
    assert faded.mean_flux == pytest.approx(0.9)


def test_session_summaries_record_the_comparison_ensemble_of_each_session() -> None:
    """Check each session's ensemble and star level are recorded.

    These fields let a later reader judge whether a level difference comes
    from the star or from the comparison stars chosen for each night.
    """
    star = _merged_star("faded", 1.0, _FAINT_RATIO, seed=50)
    summary_a, summary_b = star.sessions

    assert (summary_a.session_id, summary_b.session_id) == ("night_a", "night_b")
    assert (summary_a.comparison_star_count, summary_b.comparison_star_count) == (100, 80)
    assert summary_a.ensemble_median_flux.to_value(u.adu / u.s) == pytest.approx(5000.0)
    assert summary_b.ensemble_median_flux.to_value(u.adu / u.s) == pytest.approx(4200.0)
    assert summary_a.point_count == summary_b.point_count == _POINTS_PER_SESSION
    assert summary_a.median_normalized_flux == pytest.approx(1.0, abs=0.02)
    assert summary_b.median_normalized_flux == pytest.approx(_FAINT_RATIO, abs=0.02)
    assert summary_a.normalized_flux_scatter == pytest.approx(_NOISE_SIGMA, abs=0.01)


def test_long_term_search_needs_two_sessions_with_enough_points() -> None:
    """Check a one-session star and a thin session are never flagged.

    A single session has no between-session change to measure. A session
    with fewer than three usable points has a median too uncertain to use.
    Both cases must leave the between-session fields empty.
    """
    single = _session_state("single", 1.0, 0, seed=60)
    single.sessions = [_session_summary(single, "night_a", 100, 5000.0)]

    thin = _merged_star("thin", 1.0, _FAINT_RATIO, seed=70)
    thin.sessions[1].point_count = 2

    assert identify_long_term_variable_candidates([single, thin]) == []
    for state in (single, thin):
        assert state.between_session_amplitude_mag is None
        assert state.between_session_significance is None


def test_cross_session_matching_keeps_levels_and_feeds_the_long_term_search() -> None:
    """Check the whole path from two sessions to a flagged star.

    Two sessions each hold a constant star and a star that is 0.3 mag
    fainter in session B. The matching code merges each pair by sky
    position. The search must flag the fainter star and not the constant one,
    and the merged result must name both sessions in the faded star's
    summaries. Thirty more constant stars give the tie to the field enough
    stars; their factor is 1, so the levels stay.
    """
    from datetime import date

    from astrometricslib.models.target import Target
    from astrometricslib.pipelines.shared.target_sessions import TargetSession

    def make_session(index: int) -> TargetSession:
        """Build a session record with one frame path.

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

    def make_star(session: TargetSession, name: str, ra_deg: float, level: float, seed: int) -> StarRunState:
        """Build a star at a sky position with a one-session light curve.

        Parameters
        ----------
        session : `TargetSession`
            The session the star was measured in.
        name : `str`
            Short star name appended to the session id.
        ra_deg : `float`
            Right ascension of the star, in degrees.
        level : `float`
            Normalized level in this session.
        seed : `int`
            Noise seed.

        Returns
        -------
        state : `StarRunState`
            The star with its light curve.
        """
        day = 0 if session.id.endswith("0") else 10
        return _session_state(f"{session.id}:{name}", level, day, seed, ra_deg=ra_deg)

    session_a, session_b = make_session(0), make_session(1)
    stars_a = [
        make_star(session_a, "constant", 100.001, 1.0, 1),
        make_star(session_a, "faded", 100.05, 1.0, 2),
    ]
    stars_b = [
        make_star(session_b, "constant", 100.001, 1.0, 3),
        make_star(session_b, "faded", 100.05, _FAINT_RATIO, 4),
    ]
    # The sessions are tied to the field before the merge, and a tie needs at
    # least `MINIMUM_TIE_STARS` shared stars. These 30 constant stars give it,
    # at the same level in both sessions (a factor of 1).
    for filler in range(30):
        stars_a.append(make_star(session_a, f"filler{filler}", 100.1 + 0.002 * filler, 1.0, 100 + filler))
        stars_b.append(make_star(session_b, f"filler{filler}", 100.1 + 0.002 * filler, 1.0, 200 + filler))
    analyzer_a = analyzer_stub(stars_a, ensemble_size=100, ensemble_flux=5000.0)
    analyzer_b = analyzer_stub(stars_b, ensemble_size=90, ensemble_flux=4600.0, day_offset=10)

    merged, missing_wcs, match_count = _match_and_merge_across_sessions(
        [session_a, session_b],
        [(analyzer_a, []), (analyzer_b, [])],
        Target(id="T"),
        session_wcs_map={session_a.id: object(), session_b.id: object()},
    )

    assert missing_wcs == []
    assert match_count == 32
    flagged = identify_long_term_variable_candidates(merged)
    assert [state.star_id for state in flagged] == [f"{session_a.id}:faded"]
    assert _second_to_first_median_ratio(flagged[0]) == pytest.approx(_FAINT_RATIO, abs=0.01)
    assert [s.session_id for s in flagged[0].sessions] == [session_a.id, session_b.id]
    assert [s.comparison_star_count for s in flagged[0].sessions] == [100, 90]


def test_a_merged_star_has_a_mean_and_a_scatter_so_it_can_be_a_candidate() -> None:
    """A merged light curve carries its own mean flux and scatter.

    The merge left both empty, and the first star flagged by its change
    between sessions then stopped the M 13 photometry run (2026-10-11): a
    variable candidate needs both numbers.
    """
    star = _merged_star("S1", 1.0, _FAINT_RATIO, seed=21)

    assert star.mean_flux is not None
    assert star.coefficient_of_variation is not None
    values = star.curve.detrended
    assert star.mean_flux == pytest.approx(float(np.mean(values)))
    assert star.coefficient_of_variation == pytest.approx(float(np.std(values, ddof=1) / np.mean(values)))
    # The two sessions differ by 0.3 mag, which dominates the merged scatter.
    assert star.coefficient_of_variation > 0.1

    candidates = _format_variable_candidates([star])

    assert candidates[0].coefficient_of_variation == pytest.approx(star.coefficient_of_variation)


def test_a_level_difference_inside_the_nights_systematic_error_is_not_flagged() -> None:
    """Check two quiet nights that differ by 2% are not called a change.

    Both nights have a scatter of 0.05% and 12 points, so the errors of their
    medians are tiny and the 2% step is hundreds of times them. Each night
    still carries an error its scatter does not show
    (`BETWEEN_SESSION_SYSTEMATIC_FRACTION`, 0.5% of the level), so the step
    is 2.8 times the combined error and must stay below the flag at 3.
    """
    star = _merged_star("steady", 1.0, 0.98, seed=80)
    for summary, level in zip(star.sessions, (1.0, 0.98), strict=True):
        summary.median_normalized_flux = level
        summary.normalized_flux_scatter = 0.0005

    flagged = identify_long_term_variable_candidates([star])

    assert flagged == []
    assert star.between_session_significance == pytest.approx(2.83, abs=0.1)


def test_a_star_the_run_could_not_re_center_is_left_out_of_the_long_term_search() -> None:
    """Check a refused star is not flagged and keeps empty fields.

    The star fades by 0.3 mag between the nights, so it would be flagged. Its
    id is in the set the run could not re-center, so the search leaves it
    out and clears its amplitude and significance. Another star with the
    same fade is still flagged.
    """
    refused = _merged_star("pair", 1.0, _FAINT_RATIO, seed=90)
    refused.between_session_amplitude_mag = 0.5
    refused.between_session_significance = 9.0
    judged = _merged_star("alone", 1.0, _FAINT_RATIO, seed=91)

    flagged = identify_long_term_variable_candidates([refused, judged], not_compared_star_ids={"pair"})

    assert [state.star_id for state in flagged] == ["alone"]
    assert refused.between_session_amplitude_mag is None
    assert refused.between_session_significance is None


def test_only_refused_stars_are_named_as_not_re_centered() -> None:
    """Check the decision state gives the refused stars and no others."""
    state = np.array([1, -1, 0, -1, 1], dtype=np.int8)

    assert _not_recentered_ids(["a", "b", "c", "d", "e"], state) == {"b", "d"}


def _made_up_stars(medians: np.ndarray, scatters: np.ndarray, points: int = 30) -> list[SimpleNamespace]:
    """Make stars whose sessions have the given medians and scatters.

    Returns
    -------
    stars : `list` [`types.SimpleNamespace`]
        One per row of `medians`, with the fields the search reads.
    """
    stars = []
    for row, levels in enumerate(medians):
        sessions = [
            SimpleNamespace(
                tie_status="tied",
                tie_err=None,
                point_count=points,
                median_normalized_flux=float(level),
                normalized_flux_scatter=float(scatter),
            )
            for level, scatter in zip(levels, scatters, strict=True)
        ]
        stars.append(SimpleNamespace(star_id=f"star-{row}", sessions=sessions))
    return stars


def _expected_errors(scatters: np.ndarray, points: int = 30) -> np.ndarray:
    """Give the error of a session median at level 1.

    Returns
    -------
    errors : `numpy.ndarray`
        The median's error with the night's 0.5% added.
    """
    return np.hypot(math.sqrt(math.pi / 2) * scatters / math.sqrt(points), 0.005)


@pytest.mark.parametrize("sessions", [2, 5, 10, 20])
@pytest.mark.parametrize("unequal", [False, True], ids=["equal errors", "errors 1 to 3 times"])
def test_constant_stars_are_flagged_at_one_rate_for_any_number_of_sessions(
    sessions: int, unequal: bool
) -> None:
    """Noise alone passes the 3 sigma rule 0.27% of the time, always."""
    stars = 20_000
    scatters = 0.02 * (np.linspace(1.0, 3.0, sessions) if unequal else np.ones(sessions))
    rng = np.random.default_rng(100 * sessions + unequal)
    medians = 1.0 + rng.standard_normal((stars, sessions)) * _expected_errors(scatters)

    flagged = identify_long_term_variable_candidates(
        _made_up_stars(medians, scatters), minimum_amplitude_mag=0.0
    )

    expected = 2.0 * norm.sf(3.0) * stars
    # Four times the counting error of the expected number.
    assert abs(len(flagged) - expected) < 4.0 * math.sqrt(expected)


@pytest.mark.parametrize("sessions", [2, 5, 10, 20])
def test_a_slow_change_of_five_hundredths_of_a_magnitude_is_found(sessions: int) -> None:
    """A star fading steadily over the sessions is still flagged."""
    scatters = np.full(sessions, 0.01)
    fading = 10.0 ** (-0.4 * np.linspace(0.0, 0.05, sessions))
    rng = np.random.default_rng(sessions)
    medians = fading + rng.standard_normal((200, sessions)) * _expected_errors(scatters)

    flagged = identify_long_term_variable_candidates(_made_up_stars(medians, scatters))

    # With errors of half a percent the fade is far above the noise.
    assert len(flagged) > 0.95 * len(medians)
