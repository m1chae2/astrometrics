"""Tests for the period search a photometry run does on its main stars.

Purpose: a period search takes several seconds per star, so a photometry
run searches only the target's own star and its brightest stars, and does
it after the light curves are saved. These tests check which stars are
chosen, that results are saved without disturbing the rest of the row, and
that one star's failed search does not stop the others.
"""

import zlib
from pathlib import Path

import astropy.units as u
import numpy as np
import pytest
from astropy.coordinates import SkyCoord

from astrometricslib._internal.drivers.catalog_access import CatalogAccess
from astrometricslib._internal.drivers.test.library_measurement_support import (
    frame_path,
    seed_measurement_targets,
)
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.foundation.run_abandonment import RunAbandonedError
from astrometricslib.models.catalog_values import CatalogValues
from astrometricslib.models.stellar_source import MINIMUM_POINTS_FOR_PERIOD_SEARCH
from astrometricslib.models.target import Target
from astrometricslib.pipelines.photometry import batch
from astrometricslib.pipelines.photometry.batch import (
    MAXIMUM_BRIGHTEST_STARS_FOR_PERIOD_SEARCH,
    build_stars_to_store,
    search_periods_and_save,
    select_period_search_stars,
)
from astrometricslib.pipelines.photometry.processing.variability_analyzer import VariabilityAnalyzer
from astrometricslib.pipelines.photometry.test.state_helpers import make_frame_table, make_state
from astrometricslib.pipelines.photometry.working_light_curve import FrameTable, StarRunState

_CENTER_RA = 250.4225
_CENTER_DEC = 36.4603
# The same spot written the way a target stores it.
_TARGET = Target(id="M 13", sky=SkyCoord("16h41m41.4s", "+36d27m37s"))
_POINTS = 12


def _star(
    star_id: str,
    mean_flux: float,
    points: int = _POINTS,
    arcseconds_from_center: float = 600.0,
    identified: bool = True,
) -> StarRunState:
    """Build a star with a short, flat light curve.

    Returns
    -------
    state : `StarRunState`
        A star `arcseconds_from_center` north of the test target.
    """
    random_generator = np.random.default_rng(zlib.crc32(star_id.encode()))
    fluxes = 1.0 + random_generator.normal(0.0, 0.01, points)
    state = make_state(
        star_id,
        fluxes,
        minutes=1.0,
        ra_deg=_CENTER_RA,
        dec_deg=_CENTER_DEC + arcseconds_from_center / 3600.0,
    )
    state.is_catalog_identified = identified
    state.mean_flux = mean_flux
    state.catalog = CatalogValues(
        source="Gaia DR3", job_id="job-1", sky=SkyCoord(_CENTER_RA * u.deg, _CENTER_DEC * u.deg), mag=10.0
    )
    return state


def test_the_targets_own_star_comes_first_then_the_brightest() -> None:
    """Verify the target star comes first, then falling brightness."""
    stars = [
        _star("HD 1", mean_flux=50.0, arcseconds_from_center=900.0),
        _star("HD 2", mean_flux=5.0, arcseconds_from_center=3.0),  # the target's own, and faint
        _star("HD 3", mean_flux=80.0, arcseconds_from_center=400.0),
        _star("HD 4", mean_flux=20.0, arcseconds_from_center=700.0),
    ]

    chosen = select_period_search_stars(stars, _CENTER_RA, _CENTER_DEC, limit=2)

    assert [state.star_id for state in chosen] == ["HD 2", "HD 3", "HD 1"]


def test_only_stars_with_enough_measurements_are_chosen() -> None:
    """Verify a star with too few points is never chosen."""
    too_few = MINIMUM_POINTS_FOR_PERIOD_SEARCH.default - 1
    stars = [
        _star("HD 1", mean_flux=100.0, points=too_few, arcseconds_from_center=1.0),
        _star("HD 2", mean_flux=10.0),
    ]

    chosen = select_period_search_stars(stars, _CENTER_RA, _CENTER_DEC)

    assert [state.star_id for state in chosen] == ["HD 2"]


def test_a_position_only_star_is_never_the_targets_star() -> None:
    """Verify a position-only star is never the target's star."""
    stars = [
        _star("FIELD_J250.4225+36.4604", mean_flux=1.0, arcseconds_from_center=1.0, identified=False),
        _star("HD 2", mean_flux=10.0, arcseconds_from_center=500.0),
    ]

    chosen = select_period_search_stars(stars, _CENTER_RA, _CENTER_DEC)

    # HD 2 is the target's star (the only identified one). The position-only
    # star can still be chosen, but only as one of the bright stars.
    assert [state.star_id for state in chosen] == ["HD 2", "FIELD_J250.4225+36.4604"]


def test_without_target_coordinates_only_the_brightest_are_chosen() -> None:
    """Verify an unknown target position gives just the brightest stars."""
    stars = [_star(f"HD {number}", mean_flux=float(number)) for number in range(1, 16)]

    chosen = select_period_search_stars(stars, None, None)

    assert len(chosen) == MAXIMUM_BRIGHTEST_STARS_FOR_PERIOD_SEARCH.default
    assert [state.star_id for state in chosen[:2]] == ["HD 15", "HD 14"]


@pytest.fixture
def catalog_access(tmp_path: Path) -> CatalogAccess:
    """Give the test its own empty catalog.

    Returns
    -------
    catalog_access : `CatalogAccess`
        Catalog access over a library that holds no stars.
    """
    library_path = tmp_path / "library"
    (library_path / "targets").mkdir(parents=True)
    (library_path / "frames").mkdir(parents=True)
    config = AppConfiguration()
    config.update_config({"Image Library": {"path": str(library_path)}})
    access = CatalogAccess(config)
    # The light curves' points are on frames of the target M 13.
    seed_measurement_targets(access._database_path(), ["M 13"])
    return access


def _frames() -> FrameTable:
    """Build the run's frame table, with the seeded frames of target M 13.

    Returns
    -------
    frames : `FrameTable`
        `_POINTS` frames, one minute apart, named like the frames of the
        library's seeded target.
    """
    frames = make_frame_table(_POINTS, minutes=1.0, session_id="night-1")
    frames.path = [frame_path("M 13", index) for index in range(_POINTS)]
    return frames


def _save_stars(catalog_access: CatalogAccess, states: list[StarRunState]) -> FrameTable:
    """Save the stars' light curves as the run does, and give the frame table.

    Parameters
    ----------
    catalog_access : `CatalogAccess`
        The catalog to save to.
    states : `list` [`StarRunState`]
        The stars.

    Returns
    -------
    frames : `FrameTable`
        The run's frame table, which the period search needs.
    """
    frames = _frames()
    stars = build_stars_to_store(
        states,
        frames=frames,
        session_frame_counts={},
        meta={},
        star_list=None,
        job_id="job-1",
        target_id="M 13",
    )
    catalog_access.merge_and_record("stellar_catalog", stars, lambda _existing, updated: updated)
    return frames


def test_results_are_saved_without_disturbing_the_rest_of_the_row(catalog_access: CatalogAccess) -> None:
    """Verify the search adds a periodogram and changes nothing else."""
    stars = [_star("HD 1", mean_flux=50.0, arcseconds_from_center=2.0), _star("HD 2", mean_flux=40.0)]
    frames = _save_stars(catalog_access, stars)

    searched_count = search_periods_and_save(stars, _TARGET, catalog_access, frames)

    assert searched_count == 2
    for row in catalog_access.get_by_ids("stellar_catalog", ["HD 1", "HD 2"]):
        (variability,) = row.variability
        assert variability.periodogram is not None
        assert variability.periodogram.verdict in (
            "detected",
            "possible",
            "not_detected",
            "insufficient_data",
        )
        assert len(row.light_curve) == _POINTS
        assert set(row.light_curve["target_id"]) == {"M 13"}
        assert row.catalog.mag == pytest.approx(10.0)
        assert row.photometry.mean_flux is not None


def test_one_stars_failed_search_does_not_stop_the_others(
    catalog_access: CatalogAccess, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify a search that raises is skipped and the rest are saved."""
    stars = [_star("HD 1", mean_flux=50.0, arcseconds_from_center=2.0), _star("HD 2", mean_flux=40.0)]
    frames = _save_stars(catalog_access, stars)
    real_search = VariabilityAnalyzer.run_lomb_scargle_periodogram

    def flaky_search(self: VariabilityAnalyzer, state: StarRunState) -> object:
        """Fail for the first star, search the others as usual.

        Parameters
        ----------
        state : `StarRunState`
            The star to search.

        Returns
        -------
        periodogram : `Periodogram` or `None`
            The search result.

        Raises
        ------
        ValueError
            For the star "HD 1".
        """
        if state.star_id == "HD 1":
            raise ValueError("the search broke")
        return real_search(self, state)

    monkeypatch.setattr(VariabilityAnalyzer, "run_lomb_scargle_periodogram", flaky_search)

    searched_count = search_periods_and_save(stars, _TARGET, catalog_access, frames)

    assert searched_count == 1
    (broken,) = catalog_access.get_by_ids("stellar_catalog", ["HD 1"])
    (working,) = catalog_access.get_by_ids("stellar_catalog", ["HD 2"])
    assert all(record.periodogram is None for record in broken.variability)
    assert working.variability[0].periodogram is not None


def test_nothing_is_saved_when_no_star_can_be_searched(catalog_access: CatalogAccess) -> None:
    """Verify a run with no usable light curves does nothing."""
    stars = [_star("HD 1", mean_flux=50.0, points=2)]

    assert search_periods_and_save(stars, _TARGET, catalog_access, _frames()) == 0


@pytest.mark.parametrize("points_left", [0, 1, 2])
def test_a_star_cut_short_by_saturation_is_skipped_and_the_slot_goes_on(points_left: int) -> None:
    """Verify a star left with 0, 1 or 2 points is skipped for the next star.

    Saturated-point removal can leave a star with almost no light curve; it
    must not be searched, and the next-brightest star takes its place.
    """
    short = _star("HD 1", mean_flux=100.0, points=12)
    short.curve = short.curve.keep(np.arange(points_left))
    stars = [short, _star("HD 2", mean_flux=50.0), _star("HD 3", mean_flux=10.0)]

    chosen = select_period_search_stars(stars, None, None, limit=2)

    assert [state.star_id for state in chosen] == ["HD 2", "HD 3"]
    analyzer = VariabilityAnalyzer()
    assert analyzer.run_lomb_scargle_periodogram(short) is None
    assert analyzer.run_bls_transit_search(short) is None


class _RecordingJob:
    """A stand-in for a running job that keeps the progress it is told."""

    def __init__(self) -> None:
        """Start with no reports."""
        self.reports: list[tuple[int, int, str]] = []

    def report_count(self, done: int, total: int, message: str) -> None:
        """Keep one progress report.

        Parameters
        ----------
        done : `int`
            How many items are finished.
        total : `int`
            How many items there are.
        message : `str`
            The status line.
        """
        self.reports.append((done, total, message))


def test_each_star_is_reported_to_the_running_job(
    catalog_access: CatalogAccess, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify the job hears the star count, each finish, then a final count."""
    stars = [_star("HD 1", mean_flux=50.0, arcseconds_from_center=2.0), _star("HD 2", mean_flux=40.0)]
    frames = _save_stars(catalog_access, stars)
    job = _RecordingJob()
    monkeypatch.setattr(batch, "get_current_job", lambda: job)

    search_periods_and_save(stars, _TARGET, catalog_access, frames)

    assert [(done, total) for done, total, _ in job.reports[:2]] == [(0, 2), (1, 2)]
    assert "Searching 2 stars for repeating patterns" in job.reports[0][2]
    assert "1 of 2 done" in job.reports[1][2]
    assert "M 13" in job.reports[0][2]
    assert job.reports[-1][:2] == (2, 2)
    assert "Searched 2 star(s)" in job.reports[-1][2]


def test_a_cancelled_job_stops_the_period_searches(
    catalog_access: CatalogAccess, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify a cancel is not swallowed as one star's failed search."""
    stars = [_star("HD 1", mean_flux=50.0, arcseconds_from_center=2.0), _star("HD 2", mean_flux=40.0)]
    frames = _save_stars(catalog_access, stars)
    checks: list[int] = []

    def cancel_on_second_check() -> None:
        """Raise on the second check, as a cancel during star 2 would.

        Raises
        ------
        RunAbandonedError
            From the second call on.
        """
        checks.append(1)
        if len(checks) >= 2:
            raise RunAbandonedError("cancelled")

    monkeypatch.setattr(batch, "raise_if_abandoned", cancel_on_second_check)

    with pytest.raises(RunAbandonedError):
        search_periods_and_save(stars, _TARGET, catalog_access, frames)

    (first,) = catalog_access.get_by_ids("stellar_catalog", ["HD 1"])
    # Nothing was saved after the cancel.
    assert all(record.periodogram is None for record in first.variability)


@pytest.mark.parametrize(
    ("search_name", "points_needed"),
    [("run_lomb_scargle_periodogram", 5), ("run_bls_transit_search", 8)],
)
def test_a_star_with_too_few_finite_points_gets_a_reason_not_silence(
    search_name: str, points_needed: int
) -> None:
    """Verify non-finite points are left out and the note counts the rest."""
    state = _star("HD 1", mean_flux=50.0, points=12)
    usable = points_needed - 1
    state.curve.detrended[usable:] = np.nan

    result = getattr(VariabilityAnalyzer(), search_name)(state)

    note = " ".join(result.notes)
    assert result.verdict == "insufficient_data"
    assert f"only {usable} usable measurements" in note
    assert f"{12 - usable} left out" in note
    assert f"{points_needed} are needed" in note
    saved = state.periodogram if search_name == "run_lomb_scargle_periodogram" else state.transit_candidate
    assert saved is result


def test_the_searches_on_threads_come_back_in_the_order_of_the_stars() -> None:
    """Verify the results keep the stars' order and each finish is reported."""
    reported: list[int] = []

    results = batch._run_in_threads(lambda item: item * 10, list(range(9)), reported.append)

    assert results == [item * 10 for item in range(9)]
    assert sorted(reported) == list(range(1, 10))


def test_a_report_that_raises_stops_the_searches_on_threads() -> None:
    """Verify an error from the progress report reaches the caller."""

    def cancel(_finished: int) -> None:
        """Raise as a cancelled job would.

        Raises
        ------
        RunAbandonedError
            Always.
        """
        raise RunAbandonedError("cancelled")

    with pytest.raises(RunAbandonedError):
        batch._run_in_threads(lambda item: item, [1, 2, 3], cancel)
