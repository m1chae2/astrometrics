"""Purpose: Test flux errors and BJD_TDB times through `VariabilityAnalyzer`.

Description: Review items S8 and S9 add parallel per-frame arrays to every
light curve: the flux errors, the normalized and detrended errors, and the
mid-exposure BJD_TDB times. Every step that drops a frame (the frame-level
rejection and the per-star clipping) must drop the same entries from every
array of a star's `WorkingLightCurve`. These tests run the real analyzer on
small synthetic star fields written to FITS files and check the arrays line
up, that the errors follow the propagation formula, that the errors match the
scatter of the fluxes, and that the period searches use the BJD_TDB times and
errors when they exist.
"""

from dataclasses import fields
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from astrometricslib.foundation.observatory_site import ObservatorySite
from astrometricslib.pipelines.photometry.pre_processing.observation_times import (
    TIME_BASIS_BJD_TDB,
    TIME_BASIS_BJD_TDB_GEOCENTRIC,
    barycentric_julian_dates,
)
from astrometricslib.pipelines.photometry.processing import periodicity_search
from astrometricslib.pipelines.photometry.processing.variability_analyzer import (
    VariabilityAnalyzer,
    median_flux_error_mag,
)
from astrometricslib.pipelines.photometry.test.state_helpers import make_curve, make_state
from astrometricslib.pipelines.photometry.working_light_curve import StarRunState
from astrometricslib.test.synthetic import SyntheticStar, drifted_frame_solves, make_photometry_fits

# The field has 121 stars, enough for the comparison ensemble.
GRID_SIZE = 11
GRID_SPACING_PX = 90.0
FRAME_SHAPE = (1100, 1100)
FRAME_COUNT = 12
EXPOSURE_S = 30.0
SKY_ADU = 200.0
READ_NOISE_ADU = 5.0
SITE = ObservatorySite(latitude_deg=39.74, longitude_deg=-104.99, elevation_m=1609.0)
TARGET_POSITION_DEG = (250.4, 36.5)
SPIKE_FRAME = 5


def _star_field(flux_scale: float = 1.0) -> list[SyntheticStar]:
    """Build 121 well-separated stars.

    Parameters
    ----------
    flux_scale : `float`, optional
        A factor applied to the flux of the first star only.

    Returns
    -------
    stars : `list` [`SyntheticStar`]
        Stars on a jittered 11 by 11 grid. The first one is the star that
        `flux_scale` changes.
    """
    rng = np.random.default_rng(5)
    stars = []
    for index in range(GRID_SIZE * GRID_SIZE):
        row, column = divmod(index, GRID_SIZE)
        x = 60.0 + GRID_SPACING_PX * column + rng.uniform(-8.0, 8.0)
        y = 60.0 + GRID_SPACING_PX * row + rng.uniform(-8.0, 8.0)
        flux = 20000.0 * (flux_scale if index == 0 else 1.0)
        stars.append(SyntheticStar(float(x), float(y), flux, 3.5))
    return stars


def _write_frame(folder: Path, index: int, spike: bool = False) -> str:
    """Write one noisy frame of the star field.

    Parameters
    ----------
    folder : `pathlib.Path`
        Where to write the file.
    index : `int`
        The frame's place in the sequence. It sets the capture time (one
        minute per frame) and the noise seed.
    spike : `bool`, optional
        Make the first star three times brighter, so the per-star clipping
        removes this measurement from that star's light curve.

    Returns
    -------
    path : `str`
        The file written.
    """
    path = folder / f"f{index:02d}{'_spike' if spike else ''}.fits"
    make_photometry_fits(
        path,
        _star_field(3.0 if spike else 1.0),
        date_obs=(datetime(2026, 5, 24, 4, 0, 0) + timedelta(minutes=index)).isoformat(),
        exptime_s=EXPOSURE_S,
        shape=FRAME_SHAPE,
        sky_adu=SKY_ADU,
        read_noise_adu=READ_NOISE_ADU,
        seed=index,
    )
    return str(path)


def _analyze(paths: list[str], **process_options: object) -> VariabilityAnalyzer:
    """Run the analyzer's steps on a sequence.

    Returns
    -------
    analyzer : `VariabilityAnalyzer`
        The analyzer after processing, normalizing and detrending.
    """
    analyzer = VariabilityAnalyzer()
    solves = drifted_frame_solves(paths, FRAME_SHAPE, (0.0, 0.0))
    analyzer.process(paths, solves, max_workers=1, **process_options)
    analyzer.normalize_light_curves()
    analyzer.detrend_light_curves_airmass()
    return analyzer


def _frame_starts(analyzer: VariabilityAnalyzer, state: StarRunState) -> list[datetime]:
    """Give the exposure start of the frame of each point of a star.

    Parameters
    ----------
    analyzer : `VariabilityAnalyzer`
        The analyzer that holds the frame table.
    state : `StarRunState`
        The star.

    Returns
    -------
    starts : `list` [`datetime.datetime`]
        One exposure start per point.
    """
    return [analyzer.frame_table.start_utc[index] for index in state.curve.frame_index.tolist()]


def _star_near(analyzer: VariabilityAnalyzer, x: float, y: float) -> StarRunState:
    """Find the tracked star closest to a position in the reference frame.

    Parameters
    ----------
    analyzer : `VariabilityAnalyzer`
        The analyzer that tracks the stars.
    x, y : `float`
        The position, in pixels of the reference frame.

    Returns
    -------
    state : `StarRunState`
        The star whose detected position is nearest ``(x, y)``.
    """
    return min(analyzer.states, key=lambda state: float(np.hypot(state.x_px - x, state.y_px - y)))


@pytest.fixture(scope="module")
def quiet_frame_paths(tmp_path_factory: pytest.TempPathFactory) -> list[str]:
    """Write the quiet sequence once for all the analyses that use it.

    Returns
    -------
    paths : `list` [`str`]
        The frames, in time order.
    """
    folder = tmp_path_factory.mktemp("frames")
    return [_write_frame(folder, index) for index in range(FRAME_COUNT)]


@pytest.fixture(scope="module")
def analyzer_with_a_spike(
    tmp_path_factory: pytest.TempPathFactory, quiet_frame_paths: list[str]
) -> VariabilityAnalyzer:
    """Analyze a sequence in which one star has one outlying measurement.

    Returns
    -------
    analyzer : `VariabilityAnalyzer`
        The analyzer, run with a target position and a site.
    """
    paths = list(quiet_frame_paths)
    paths[SPIKE_FRAME] = _write_frame(tmp_path_factory.mktemp("spike"), SPIKE_FRAME, spike=True)
    return _analyze(paths, target_position_deg=TARGET_POSITION_DEG, observer_site=SITE)


@pytest.fixture(scope="module")
def plain_analyzer(quiet_frame_paths: list[str]) -> VariabilityAnalyzer:
    """Analyze a quiet sequence with no target position and no site.

    Returns
    -------
    analyzer : `VariabilityAnalyzer`
        The analyzer, run with only the frames.
    """
    return _analyze(quiet_frame_paths)


def test_every_per_frame_array_has_the_same_length_after_all_the_rejection_steps(
    analyzer_with_a_spike: VariabilityAnalyzer,
) -> None:
    """The errors and BJD_TDB times drop the same frames as the fluxes.

    The first star is three times brighter in one frame, so the per-star
    clipping removes that point from its light curve (11 points left). The
    other stars keep their own number of points.
    """
    first_star = _star_field()[0]
    spiked = _star_near(analyzer_with_a_spike, first_star.x, first_star.y)

    assert len(spiked.curve) == FRAME_COUNT - 1
    for state in analyzer_with_a_spike.states:
        lengths = {field.name: len(getattr(state.curve, field.name)) for field in fields(state.curve)}
        assert set(lengths.values()) == {len(state.curve)}, lengths


def test_the_clipped_measurement_takes_its_error_and_time_with_it(
    analyzer_with_a_spike: VariabilityAnalyzer,
) -> None:
    """The kept entries still describe the same frames after clipping.

    The BJD_TDB value of each kept point must equal an independent
    conversion of that point's exposure start. A one-position slip in any
    filter would pair a time with another frame's start.
    """
    first_star = _star_field()[0]
    spiked = _star_near(analyzer_with_a_spike, first_star.x, first_star.y)
    starts = _frame_starts(analyzer_with_a_spike, spiked)
    expected = barycentric_julian_dates(starts, [EXPOSURE_S] * len(starts), *TARGET_POSITION_DEG, SITE)

    assert spiked.curve.time_bjd == pytest.approx(expected, abs=1e-9)
    assert spiked.time_basis == TIME_BASIS_BJD_TDB


def test_the_normalized_error_follows_the_propagation_formula(
    analyzer_with_a_spike: VariabilityAnalyzer,
) -> None:
    """The normalized error adds the star's and the ensemble's errors.

    The ensemble level ``N`` and its error ``sigma_N`` are the analyzer's
    own, for a frame in which a star that is not a comparison star kept its
    measurement. The error of the ratio is
    ``sqrt((sigma_F / N)**2 + (F * sigma_N / N**2)**2)``. The weighted
    ensemble itself is rebuilt independently in
    `test_comparison_ensemble_injection`.
    """
    analyzer = analyzer_with_a_spike
    assert analyzer.comparison_set is not None
    assert len(analyzer.comparison_set.star_ids) >= 5
    outsiders = [
        state
        for state in analyzer.states
        if state.star_id not in analyzer.comparison_set.star_ids and len(state.curve) == FRAME_COUNT
    ]
    state = outsiders[-1]
    index = FRAME_COUNT // 2
    timestamp = _frame_starts(analyzer, state)[index]
    level = analyzer.frame_reference_flux[timestamp]
    level_error = analyzer.frame_reference_flux_error[timestamp]
    flux, flux_error = state.curve.flux[index], state.curve.flux_err[index]

    expected = np.hypot(flux_error / level, flux * level_error / level**2)

    assert state.curve.normalized_err[index] == pytest.approx(expected)
    assert state.curve.normalized[index] == pytest.approx(flux / level)


def test_detrending_leaves_the_normalized_light_curve_and_its_errors_unchanged() -> None:
    """No star's own flux is fitted against airmass.

    The star has an airmass that rises over the run and a normalized flux
    that falls with it. An older version fitted a quadratic of the star's
    own flux against airmass and divided it out, which flattened the fall and
    would flatten a transit or half a pulsation cycle the same way. Now the
    detrended values and errors equal the normalized ones.
    """
    count = 20
    airmass = np.linspace(1.1, 1.9, count)
    normalized = 1.0 - 0.1 * (airmass - 1.0) + 0.002 * np.sin(np.arange(count))
    curve = make_curve(
        normalized, flux=normalized, normalized_err=np.full(count, 0.01), airmass=1.0, detrended=False
    )
    curve.airmass = airmass
    state = make_state("Star_1", curve=curve)
    analyzer = VariabilityAnalyzer()
    analyzer.states = [state]

    analyzer.detrend_light_curves_airmass()

    assert curve.detrended == pytest.approx(normalized, rel=1e-12)
    assert curve.detrended_err == pytest.approx(np.full(count, 0.01), rel=1e-12)


@pytest.fixture(scope="module")
def geocentric_analyzer(quiet_frame_paths: list[str]) -> VariabilityAnalyzer:
    """Analyze a quiet sequence with a target position but no site.

    Returns
    -------
    analyzer : `VariabilityAnalyzer`
        The analyzer, run with the frames and the target position.
    """
    return _analyze(quiet_frame_paths, target_position_deg=TARGET_POSITION_DEG)


def _bright_stars(analyzer: VariabilityAnalyzer) -> list[StarRunState]:
    """Pick the tracked stars that are real stars, not noise detections.

    Parameters
    ----------
    analyzer : `VariabilityAnalyzer`
        The analyzer that tracks the stars.

    Returns
    -------
    states : `list` [`StarRunState`]
        Stars whose reference-frame flux is above 300 ADU per second (the
        injected stars measure about 650).
    """
    return [state for state in analyzer.states if (state.reference_flux or 0.0) > 300.0]


def test_the_predicted_errors_match_the_scatter_of_the_fluxes(plain_analyzer: VariabilityAnalyzer) -> None:
    """The stars are constant, so the fluxes scatter by their predicted error.

    The synthetic frames have gain 1 e-/ADU, which is also what the analyzer
    assumes without a camera profile. The root-mean-square scatter of the
    stars' fluxes is compared with the root-mean-square predicted error
    (both in ADU per second).
    """
    states = _bright_stars(plain_analyzer)
    variances = [np.var(state.curve.flux, ddof=1) for state in states]
    predicted = [np.mean(np.square(state.curve.flux_err)) for state in states]

    assert len(states) == GRID_SIZE * GRID_SIZE
    assert float(np.sqrt(np.mean(variances) / np.mean(predicted))) == pytest.approx(1.0, rel=0.10)


def test_a_run_without_a_camera_gain_says_the_errors_assume_unit_gain(
    plain_analyzer: VariabilityAnalyzer,
) -> None:
    """With no gain known, the star records the unit-gain assumption."""
    state = _bright_stars(plain_analyzer)[0]

    assert state.errors_assume_unit_gain is True
    assert state.errors_assume_zero_read_noise is True
    assert median_flux_error_mag(plain_analyzer.states) > 0


def test_without_a_target_position_only_the_utc_start_times_are_kept(
    plain_analyzer: VariabilityAnalyzer,
) -> None:
    """No BJD_TDB times are written when the target's direction is unknown."""
    state = _bright_stars(plain_analyzer)[0]

    assert np.isnan(state.curve.time_bjd).all()
    assert np.isfinite(state.curve.time_utc).all()
    assert state.time_basis is None
    assert len(state.curve) >= FRAME_COUNT - 2


def test_without_a_site_the_times_are_marked_as_taken_from_earths_center(
    geocentric_analyzer: VariabilityAnalyzer,
) -> None:
    """No site means a geocentric correction, and the star says so."""
    state = _bright_stars(geocentric_analyzer)[0]

    assert np.isfinite(state.curve.time_bjd).all()
    assert len(state.curve) >= FRAME_COUNT - 2
    assert state.time_basis == TIME_BASIS_BJD_TDB_GEOCENTRIC


def _state_with_times(offsets_s: list[float]) -> StarRunState:
    """Build a star whose BJD_TDB times differ from its UTC times.

    Parameters
    ----------
    offsets_s : `list` [`float`]
        Seconds added to each frame's BJD_TDB time, on top of the exposure
        start's own Julian Date.

    Returns
    -------
    state : `StarRunState`
        A star with frames a minute apart and normalized fluxes of 1.
    """
    count = len(offsets_s)
    curve = make_curve(np.ones(count), minutes=1.0, detrended=False)
    curve.time_bjd = curve.time_bjd + np.array(offsets_s) / 86400.0
    return make_state("Star_1", curve=curve)


def test_the_searches_take_their_time_axis_from_the_bjd_times() -> None:
    """With BJD_TDB times present, the days come from them, not the starts."""
    state = _state_with_times([0.0, 0.0, 600.0, 0.0, 0.0, 0.0, 0.0, 0.0])

    time_days, _ = VariabilityAnalyzer.light_curve_arrays(state)

    assert time_days[2] == pytest.approx(2.0 / 1440.0 + 600.0 / 86400.0)
    assert time_days[3] == pytest.approx(3.0 / 1440.0)


def test_the_searches_fall_back_to_the_utc_stamps_without_usable_bjd_times() -> None:
    """A point with no BJD_TDB time gives the days-from-exposure-start axis."""
    state = _state_with_times([0.0] * 8)
    state.curve.time_bjd[5:] = np.nan

    time_days, _ = VariabilityAnalyzer.light_curve_arrays(state)

    assert time_days == pytest.approx(np.arange(8) / 1440.0)


def test_the_light_curve_errors_come_back_only_when_they_can_be_used() -> None:
    """Errors come back for a complete, positive list, else `None`."""
    state = _state_with_times([0.0] * 8)
    curve = state.curve

    assert VariabilityAnalyzer.light_curve_errors(state) is None

    curve.normalized_err = np.full(8, 0.01)
    assert VariabilityAnalyzer.light_curve_errors(state) == pytest.approx(np.full(8, 0.01))

    curve.detrended = np.ones(8)
    assert VariabilityAnalyzer.light_curve_errors(state) is None  # no detrended errors

    curve.detrended_err = np.full(8, 0.02)
    assert VariabilityAnalyzer.light_curve_errors(state) == pytest.approx(np.full(8, 0.02))

    curve.detrended_err = np.array([0.02] * 7 + [0.0])
    assert VariabilityAnalyzer.light_curve_errors(state) is None


# The errors given to each Lomb-Scargle model built during a test.
LOMB_SCARGLE_ERRORS_SEEN: list = []


class _RecordingLombScargle(periodicity_search.LombScargle):
    """A Lomb-Scargle model that remembers the errors it was built with."""

    def __init__(self, t: np.ndarray, y: np.ndarray, dy: np.ndarray | None = None, **options: object) -> None:
        """Record `dy` and build the real model.

        Parameters
        ----------
        t, y : `numpy.ndarray`
            Times and values.
        dy : `numpy.ndarray`, optional
            The errors given to the model.
        **options
            Passed through.
        """
        LOMB_SCARGLE_ERRORS_SEEN.append(None if dy is None else np.array(dy))
        super().__init__(t, y, dy, **options)


def _sinusoid_star(count: int = 60, with_errors: bool = True) -> StarRunState:
    """Build a star with a clean 0.35 day cycle.

    Parameters
    ----------
    count : `int`, optional
        The number of points.
    with_errors : `bool`, optional
        Whether the star has detrended errors.

    Returns
    -------
    state : `StarRunState`
        Detrended fluxes, 20 minutes apart, with or without detrended
        errors, and no BJD_TDB times (the UTC exposure starts are used).
    """
    days = np.arange(count) * 20.0 / 1440.0
    rng = np.random.default_rng(3)
    fluxes = 1.0 + 0.05 * np.sin(2 * np.pi * days / 0.35) + rng.normal(0.0, 0.01, count)
    return make_state(
        "Star_1",
        fluxes,
        minutes=20.0,
        normalized_err=np.full(count, 0.01) if with_errors else None,
        bjd=False,
    )


def test_the_errors_reach_lomb_scargle_and_each_shuffle_keeps_its_own_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`dy` is given to the real model and to every noise-only version."""
    LOMB_SCARGLE_ERRORS_SEEN.clear()
    # The astropy path builds one model per shuffle, which this test records.
    # The batched nifty-ls path pairs each shuffle with its errors in the
    # same way, and test_periodicity_nifty_ls.py checks its results.
    monkeypatch.setattr(periodicity_search, "HAS_NIFTY_LS", False)
    monkeypatch.setattr(periodicity_search, "LombScargle", _RecordingLombScargle)
    star = _sinusoid_star()
    star.curve.detrended_err = np.linspace(0.008, 0.02, 60)

    VariabilityAnalyzer().run_lomb_scargle_periodogram(star, shuffle_count=5, stop_above=None)

    seen = LOMB_SCARGLE_ERRORS_SEEN
    assert len(seen) == 1 + 5
    assert all(errors is not None for errors in seen)
    assert seen[0] == pytest.approx(np.linspace(0.008, 0.02, 60))
    for shuffled in seen[1:]:
        assert sorted(shuffled) == pytest.approx(sorted(seen[0]))


def test_without_errors_lomb_scargle_is_given_no_dy(monkeypatch: pytest.MonkeyPatch) -> None:
    """A light curve with no errors is searched with equal weights."""
    LOMB_SCARGLE_ERRORS_SEEN.clear()
    monkeypatch.setattr(periodicity_search, "LombScargle", _RecordingLombScargle)

    VariabilityAnalyzer().run_lomb_scargle_periodogram(
        _sinusoid_star(with_errors=False), shuffle_count=3, stop_above=None
    )

    assert LOMB_SCARGLE_ERRORS_SEEN
    assert all(errors is None for errors in LOMB_SCARGLE_ERRORS_SEEN)


def test_the_errors_reach_the_box_search_scaled_by_the_median_flux(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`dy` goes to `BoxLeastSquares` divided by the median brightness.

    The box search divides the flux by its median first, so an error of 0.01
    on a light curve with median near 1 stays near 0.01; on a light curve
    scaled to a median of 100, the same relative error is 1.0 in flux units
    and must still reach the model as 0.01.
    """
    seen: list = []

    class Spy(periodicity_search.BoxLeastSquares):
        """A box-search model that remembers the errors it was built with."""

        def __init__(
            self, t: np.ndarray, y: np.ndarray, dy: np.ndarray | None = None, **options: object
        ) -> None:
            """Record `dy` and build the real model.

            Parameters
            ----------
            t, y : `numpy.ndarray`
                Times and values.
            dy : `numpy.ndarray`, optional
                The errors given to the model.
            **options
                Passed through.
            """
            seen.append(None if dy is None else np.array(dy))
            super().__init__(t, y, dy=dy, **options)

    monkeypatch.setattr(periodicity_search, "BoxLeastSquares", Spy)
    star = _sinusoid_star()
    star.curve.detrended = 100.0 * star.curve.detrended
    star.curve.detrended_err = np.full(60, 1.0)

    VariabilityAnalyzer().run_bls_transit_search(star, shuffle_count=3, stop_above=None)

    assert len(seen) == 1 + 3
    assert seen[0] == pytest.approx(np.full(60, 1.0) / np.median(star.curve.detrended))
    assert seen[0].mean() == pytest.approx(0.01, rel=0.1)


def test_a_box_search_with_unusable_errors_uses_the_neighbour_scatter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Errors with a zero in them are ignored; the old scatter is used."""
    seen: list = []

    class Spy(periodicity_search.BoxLeastSquares):
        """A box-search model that remembers the errors it was built with."""

        def __init__(
            self, t: np.ndarray, y: np.ndarray, dy: np.ndarray | None = None, **options: object
        ) -> None:
            """Record `dy` and build the real model.

            Parameters
            ----------
            t, y : `numpy.ndarray`
                Times and values.
            dy : `numpy.ndarray`, optional
                The errors given to the model.
            **options
                Passed through.
            """
            seen.append(np.array(dy))
            super().__init__(t, y, dy=dy, **options)

    monkeypatch.setattr(periodicity_search, "BoxLeastSquares", Spy)
    star = _sinusoid_star()
    star.curve.detrended_err = np.zeros(60)

    VariabilityAnalyzer().run_bls_transit_search(star, shuffle_count=1, stop_above=None)

    # One constant value for all points: the scatter estimated from neighbours.
    assert np.ptp(seen[0]) == pytest.approx(0.0, abs=1e-15)
    assert seen[0][0] > 0
