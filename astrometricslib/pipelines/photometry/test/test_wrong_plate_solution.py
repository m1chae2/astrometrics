"""Purpose: Test that a session with a wrong sky map saves no stars.

Description: On the M 31 photometry run of 2026-11-04 the session's map came
from the mount's pointing, about 56 arcseconds off, so none of its stars met
their catalog star and 303 false position-only stars were saved. Photometry
now gets every session's map from the stack, but a session's map is still
judged on its reference frame: when the stars it places are not on the
brightest stars the frame detects
(`MINIMUM_BRIGHT_DETECTIONS_WITH_A_LISTED_STAR`).
These tests check that the analyzer finds such a map, that the runner leaves
such a session out of the merge and saves nothing when no session has a map to
trust, and that the plate-solution judge that the astrometry stage still uses
passes a good map and fails a wrong one.
"""

from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from astrometricslib.models.quality.astrometry_quality import CatalogMatchQuality
from astrometricslib.models.stellar_source import PhotometryResult, StellarObject
from astrometricslib.pipelines.photometry import runner
from astrometricslib.pipelines.photometry.pre_processing.detector_noise import DetectorNoise
from astrometricslib.pipelines.photometry.pre_processing.frame_mapping import wcs_from_solved_header
from astrometricslib.pipelines.photometry.processing.variability_analyzer import VariabilityAnalyzer
from astrometricslib.pipelines.pipeline_base import PipelineRequest, Result
from astrometricslib.pipelines.shared.session_identification import plate_solution_problem
from astrometricslib.test.synthetic import SyntheticStar, drifted_frame_solves, make_photometry_fits


def _identified_stars(matched: int, total: int, offset_arcsec: float = 0.5) -> list[StellarObject]:
    """Build a session's identified stars, some matched to a catalog.

    Returns
    -------
    stars : `list` [`StellarObject`]
        ``total`` stars at a position, the first ``matched`` of them matched
        to a catalog star ``offset_arcsec`` away.
    """
    stars = []
    for index in range(total):
        star = StellarObject(id=f"FIELD_J{index}", right_ascension=10.0 + index * 0.01, declination=41.0)
        if index < matched:
            star.id = f"Gaia DR3 {index + 1}"
            star.is_catalog_identified = True
            star.catalog_match_quality = CatalogMatchQuality(
                matched_via="gaia", separation_arcsec=offset_arcsec
            )
        stars.append(star)
    return stars


def _fake_analyzer(session_id: str, map_problem: str | None) -> SimpleNamespace:
    """Build the parts of a `VariabilityAnalyzer` that the runner reads.

    Parameters
    ----------
    session_id : `str`
        The session's id, part of its stars' ids.
    map_problem : `str` or `None`
        The analyzer's `reference_map_problem`.

    Returns
    -------
    analyzer : `types.SimpleNamespace`
        A stand-in analyzer with three one-point light curves.
    """
    stars = []
    for index in range(3):
        star = StellarObject(id=f"Gaia DR3 {session_id}{index}")
        star.photometry = PhotometryResult(
            timestamps=[datetime(2026, 11, 4, 3, 0)], fluxes=[1.0], mean_flux=1.0
        )
        stars.append(star)
    return SimpleNamespace(
        stellar_objects=stars,
        normalization_failure_reason=None,
        frames_without_usable_date_obs=[],
        rejected_files=[],
        frame_ensemble_composition=[],
        comparison_set=None,
        session_zero_points=None,
        centroid_shift_summary=lambda: None,
        frame_exposure_s={},
        detector_noise=DetectorNoise(),
        scintillation=None,
        scintillation_fraction_by_frame={},
        reference_wcs=object(),
        reference_map_problem=map_problem,
        frame_paths_in_order=[f"/{session_id}/frame_001.fits"],
        frames_without_solution=[],
        light_curve_signal_to_noise={star.id: 1000.0 for star in stars},
    )


def _run(
    monkeypatch: pytest.MonkeyPatch,
    solutions_wrong: list[bool],
    job_id: str | None = None,
    saved_job_ids: list | None = None,
) -> tuple[list, list, list]:
    """Run the runner on stand-in sessions, each with a right or wrong map.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Replaces the measuring, merging and saving steps.
    solutions_wrong : `list` [`bool`]
        One flag per session, true when its map is wrong.
    job_id : `str`, optional
        The job id in the run's options.
    saved_job_ids : `list`, optional
        When given, receives the job id each star holds when it is saved.

    Returns
    -------
    saved_calls, merged_session_ids, period_calls : `tuple`
        The stars handed to each save, the sessions handed to each merge,
        and one entry per period search.
    """
    sessions = [
        SimpleNamespace(id=f"night-{index}", frame_paths=[f"/night-{index}/frame_001.fits"])
        for index in range(1, len(solutions_wrong) + 1)
    ]
    wrong_by_id = {session.id: wrong for session, wrong in zip(sessions, solutions_wrong, strict=True)}

    def fake_measure_run(photometry_sessions: list, **_options: object) -> tuple:
        """Return stand-in analyzers, the wrong sessions with a map problem.

        Returns
        -------
        measured : `tuple`
            The analyzers of the sessions and a stand-in star list.
        """
        analyzers = [
            _fake_analyzer(
                session.id,
                "no star has a centroid near the place the map gives" if wrong_by_id[session.id] else None,
            )
            for session in photometry_sessions
        ]
        return analyzers, SimpleNamespace(simbad_named_count=0)

    merged_session_ids: list[list[str]] = []

    def fake_merge(sessions_merged: list, results: list, *_arguments: object, **_options: object) -> tuple:
        """Record which sessions were merged and return their stars.

        Returns
        -------
        merged : `tuple`
            The stars, no session without a sky map, and no match.
        """
        merged_session_ids.append([session.id for session in sessions_merged])
        return [star for analyzer, _ in results for star in analyzer.stellar_objects], [], 0

    saved_calls: list[list[str]] = []

    def fake_record(stars: list, **_options: object) -> tuple:
        """Record the stars handed to the save.

        Returns
        -------
        recorded : `tuple`
            The stars and no breakdown.
        """
        saved_calls.append([star.id for star in stars])
        if saved_job_ids is not None:
            saved_job_ids.extend(star.photometry.generated_by_job_id for star in stars)
        return stars, None

    period_calls: list[str] = []
    monkeypatch.setattr(runner, "measure_run", fake_measure_run)
    monkeypatch.setattr(runner, "analyze_session", lambda _analyzer: [])
    monkeypatch.setattr(runner, "clear_stale_light_curves", lambda *_arguments: 0)
    monkeypatch.setattr(runner, "_match_and_merge_across_sessions", fake_merge)
    monkeypatch.setattr(runner, "record_pipeline_stars", fake_record)
    monkeypatch.setattr(runner, "search_periods_and_save", lambda *_arguments: period_calls.append("called"))
    monkeypatch.setattr(runner, "label_known_variability", lambda *_arguments, **_keywords: None)

    request = PipelineRequest(
        target=SimpleNamespace(id="M 31", frames=[]),
        catalog_access=None,
        options={"max_workers": 1, "job_id": job_id},
    )
    start = Result(
        payload={
            "photometry_sessions": sessions,
            "image_paths": [],
            "photometry_frames_without_timestamp": [],
            "stack_path": "/stack.fits",
            "identification": None,
            "orientation": None,
        }
    )
    runner.PhotometryPipelineAdapter().run(request, start)
    return saved_calls, merged_session_ids, period_calls


def test_a_session_with_a_wrong_solution_is_left_out_of_the_merge(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the well-solved session's stars are merged and saved."""
    saved_calls, merged_session_ids, _period_calls = _run(monkeypatch, [False, True])

    assert merged_session_ids == [["night-1"]]
    assert len(saved_calls) == 1
    assert all(star_id.startswith("Gaia DR3 night-1") for star_id in saved_calls[0])


def test_the_run_stamps_its_job_id_on_the_stars_before_they_are_saved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each saved star reaches the save already naming the job that made it."""
    saved_job_ids: list = []

    _run(monkeypatch, [False], job_id="job-7", saved_job_ids=saved_job_ids)

    assert saved_job_ids == ["job-7"] * 3


def test_no_star_is_saved_when_the_only_solution_is_wrong(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A lone session with a wrong map saves nothing and says why."""
    saved_calls, _merged_session_ids, period_calls = _run(monkeypatch, [True])

    assert saved_calls == []
    assert period_calls == []
    assert "/night-1/frame_001.fits" in caplog.text
    assert "looks wrong" in caplog.text


def test_the_plate_solution_judge() -> None:
    """A good map passes, few or scattered matches fail, small fields pass.

    The default match radius is 10 arcsec and the search circle 20 arcsec.
    The catalog density is not known, so the sparse-field chance share is
    used.
    """
    good_neighbors = [0.5] * 20 + [15.0] * 10
    assert plate_solution_problem(_identified_stars(20, 30), good_neighbors, None) is None
    assert "matched a catalog star" in plate_solution_problem(_identified_stars(1, 30), good_neighbors, None)
    scattered_neighbors = [5.0] * 8 + [15.0] * 22
    assert "match radius" in plate_solution_problem(_identified_stars(8, 30), scattered_neighbors, None)
    assert plate_solution_problem(_identified_stars(0, 10), [], None) is None


def test_a_map_that_misses_the_stars_is_found_on_the_reference_frame(tmp_path: Path) -> None:
    """A reference map that is off by many pixels is reported as a problem.

    The frame holds a grid of bright stars. With the right map every listed
    star lands on a detected star. With the map shifted 8 pixels, which is
    beyond the 3 px a centroid may move, none does.
    """
    path = tmp_path / "frame.fits"
    stars = [
        SyntheticStar(20.0 + 30.0 * column, 20.0 + 30.0 * row, 20000.0, 3.5)
        for row in range(6)
        for column in range(6)
    ]
    make_photometry_fits(path, stars, date_obs="2026-01-01T00:00:00", exptime_s=30.0, shape=(200, 200))
    right_wcs = wcs_from_solved_header(drifted_frame_solves([str(path)], (200, 200))[str(path)].header)

    def tracked_seeds() -> list[StellarObject]:
        """Make one seed star per synthetic star, placed by its sky position.

        Returns
        -------
        seeds : `list` [`StellarObject`]
            The stars, with only a sky position.
        """
        seeds = []
        for index, star in enumerate(stars):
            right_ascension, declination = right_wcs.all_pix2world(star.x, star.y, 0)
            seed = StellarObject(id=f"Gaia DR3 {index}")
            seed.right_ascension, seed.declination = float(right_ascension), float(declination)
            seeds.append(seed)
        return seeds

    good = VariabilityAnalyzer()
    good.process([str(path)], drifted_frame_solves([str(path)], (200, 200)), seed_stars=tracked_seeds())
    shifted_solves = drifted_frame_solves([str(path)], (200, 200), drift_px_per_frame=(8.0, 0.0))
    # The same sky positions through a map shifted by 8 px miss the stars.
    wrong = VariabilityAnalyzer()
    wrong.process([str(path)], _shift_only_the_map(path, shifted_solves), seed_stars=tracked_seeds())

    assert good.reference_map_problem is None
    assert wrong.reference_map_problem is not None
    assert "brightest stars" in wrong.reference_map_problem


def _shift_only_the_map(path: Path, shifted_solves: dict) -> dict:
    """Give the frame the sky map of a field that moved 8 px.

    The shifted solution of frame 0 is the first frame's own map, so the map
    is built from the second frame's solution and put on the first frame.

    Parameters
    ----------
    path : `pathlib.Path`
        The frame.
    shifted_solves : `dict`
        The solutions of two frames, the second moved by 8 px (this test
        builds one frame, so the shift comes from a longer sequence).

    Returns
    -------
    solves : `dict`
        The frame's path mapped to the shifted solution.
    """
    shifted = drifted_frame_solves([str(path), "second"], (200, 200), (8.0, 0.0))
    return {str(path): shifted["second"]}
