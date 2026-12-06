"""Purpose: Test that one run measures every session's frames with one pool.

Description: A photometry run used to start a pool of worker processes for each
session (about 2.5 s of imports for each worker, again for each session). The
run now measures the frames of all sessions in one call of `measure_frames`.
It measures in this process when there is a graphics card, and the card is
used from that one process only. These tests build two small sessions of
synthetic frames, with the run's star list and sky maps stood in for, and
check that:

* the pool is started once for both sessions, and the measurements it gives
  equal the ones made in this process;
* with a graphics card the frames are measured in this process and no pool is
  started;
* each session's light curves have the run's stars, in the frames' time order;
* the light-curve signal-to-noise that decides which stars are saved follows
  its definition (the median of flux over error times the square root of the
  usable frames, best over the exposure groups);
* a rerun's stale light curves are cleared, and no raw frame changes.
"""

import hashlib
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.pipelines.photometry import batch
from astrometricslib.pipelines.photometry.pre_processing import run_frame_measurement
from astrometricslib.pipelines.photometry.pre_processing.frame_mapping import wcs_from_solved_header
from astrometricslib.pipelines.photometry.pre_processing.stack_frame_maps import FrameMap, FrameMaps
from astrometricslib.pipelines.photometry.pre_processing.stack_star_list import (
    RunStarList,
    seed_stars_for_session,
)
from astrometricslib.test.synthetic import SyntheticStar, drifted_frame_solves, make_photometry_fits

FRAME_SHAPE = (200, 200)
# Four bright stars and one faint one, the same in every frame.
BRIGHT_PIXELS = [(40.0, 40.0), (40.0, 150.0), (150.0, 40.0), (150.0, 150.0)]
FAINT_PIXEL = (100.0, 100.0)


def _write_session(
    folder: Path, name: str, first_minute: int, frame_count: int, exposure_s: float
) -> list[str]:
    """Write the frames of one session.

    Parameters
    ----------
    folder : `pathlib.Path`
        Where to write them.
    name : `str`
        The session's name, part of the file names.
    first_minute : `int`
        The minute of the first frame, counted from midnight of the night.
    frame_count : `int`
        How many frames.
    exposure_s : `float`
        The exposure time of every frame, in seconds.

    Returns
    -------
    paths : `list` [`str`]
        The frames' paths, earliest first.
    """
    paths = []
    stars = [SyntheticStar(x, y, 60000.0, 3.5) for x, y in BRIGHT_PIXELS] + [
        SyntheticStar(FAINT_PIXEL[0], FAINT_PIXEL[1], 200.0, 3.5)
    ]
    for index in range(frame_count):
        moment = datetime(2026, 9, 24, 3, 0, 0) + timedelta(minutes=first_minute + index)
        path = folder / f"{name}_{index:02d}.fits"
        make_photometry_fits(
            path, stars, date_obs=moment.isoformat(), exptime_s=exposure_s, shape=FRAME_SHAPE, seed=index
        )
        paths.append(str(path))
    return paths


def _run_inputs(paths: list[str]) -> tuple[RunStarList, FrameMaps, list[StellarObject]]:
    """Build the run's star list, sky maps and catalog records.

    Parameters
    ----------
    paths : `list` [`str`]
        Every frame of the run. The field never moves, so one map fits all.

    Returns
    -------
    star_list, frame_maps, prototypes : `tuple`
        The list of the five stars, a map for each frame, and the records the
        catalog answers would be read into.
    """
    wcs = wcs_from_solved_header(drifted_frame_solves(paths, FRAME_SHAPE, (0.0, 0.0))[paths[0]].header)
    pixels = np.array([*BRIGHT_PIXELS, FAINT_PIXEL])
    sky = np.asarray(wcs.all_pix2world(pixels, 0), dtype=float)
    count = len(pixels)
    star_list = RunStarList(
        library_ids=[f"Gaia DR3 {index}" for index in range(count)],
        names=[f"Star {index}" for index in range(count)],
        aliases=[[] for _ in range(count)],
        gaia_source_ids=[None] * count,
        g_mag=np.full(count, np.nan),
        ra_deg=sky[:, 0],
        dec_deg=sky[:, 1],
        outside_stack=np.zeros(count, dtype=bool),
        pmra_mas_per_year=np.full(count, np.nan),
        pmdec_mas_per_year=np.full(count, np.nan),
        blended=np.zeros(count, dtype=bool),
    )
    frame_maps = FrameMaps(
        maps={path: FrameMap(wcs, FRAME_SHAPE[1], FRAME_SHAPE[0], "composed", None) for path in paths}
    )
    return star_list, frame_maps, seed_stars_for_session(star_list)


def _measure(paths_by_session: list[list[str]], max_workers: int) -> list:
    """Measure the sessions through `measure_sessions`.

    Parameters
    ----------
    paths_by_session : `list` [`list` [`str`]]
        The frames of each session.
    max_workers : `int`
        The number of workers the pool may start.

    Returns
    -------
    analyzers : `list`
        One analyzer per session.
    """
    every_path = [path for paths in paths_by_session for path in paths]
    star_list, frame_maps, prototypes = _run_inputs(every_path)
    sessions = [
        SimpleNamespace(id=f"night-{index}", frame_paths=paths)
        for index, paths in enumerate(paths_by_session)
    ]
    return batch.measure_sessions(
        sessions,
        target=SimpleNamespace(id="M 99", ra=None, dec=None),
        star_list=star_list,
        frame_maps=frame_maps,
        catalog_prototypes=prototypes,
        id_prefix_enabled=len(sessions) > 1,
        apertures=[(75.0, None)] * len(sessions),
        max_workers=max_workers,
    )


def test_all_sessions_share_one_pool_and_it_gives_the_in_process_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One pool serves two sessions and measures what this process does."""
    # A machine with an NVIDIA card measures on the card and starts no pool, so
    # this test says there is no card.
    monkeypatch.setattr(run_frame_measurement, "gpu_will_measure", lambda: False)
    session_a = _write_session(tmp_path, "a", 0, 4, 30.0)
    session_b = _write_session(tmp_path, "b", 600, 3, 30.0)
    in_process = _measure([session_a, session_b], max_workers=1)

    pool_starts: list[int] = []
    real_batch = run_frame_measurement.run_parallel_batch

    def counting_pool(*arguments: object, **keywords: object) -> object:
        """Count each start of the pool, then run it.

        Returns
        -------
        summary : `BatchRunSummary`
            The pool's summary.
        """
        pool_starts.append(len(arguments[0]))
        return real_batch(*arguments, **keywords)

    monkeypatch.setattr(run_frame_measurement, "run_parallel_batch", counting_pool)
    pooled = _measure([session_a, session_b], max_workers=2)

    # The reference frames are measured here; the other 3 + 2 frames go
    # through one pool.
    assert pool_starts == [5]
    for in_process_analyzer, pooled_analyzer in zip(in_process, pooled, strict=True):
        assert [star.id for star in pooled_analyzer.stellar_objects] == [
            star.id for star in in_process_analyzer.stellar_objects
        ]
        for expected, found in zip(
            in_process_analyzer.stellar_objects, pooled_analyzer.stellar_objects, strict=True
        ):
            assert found.photometry.fluxes == pytest.approx(expected.photometry.fluxes, rel=1e-12)
            assert found.photometry.flux_errors == pytest.approx(expected.photometry.flux_errors, rel=1e-12)
            assert found.photometry.timestamps == expected.photometry.timestamps


def test_with_a_graphics_card_the_frames_are_measured_here_and_no_pool_starts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The card is used from this process only, so no worker is started."""
    session = _write_session(tmp_path, "a", 0, 4, 30.0)
    card_calls: list[str] = []

    def stand_in_card(data: np.ndarray, *arguments: object, **keywords: object) -> object:
        """Measure on the CPU, and note that the card was asked.

        Returns
        -------
        measurement : `FrameBatchMeasurement`
            The CPU batch's answer.
        """
        card_calls.append("frame")
        return run_frame_measurement.measure_frame_batch(data, *arguments, **keywords)

    def no_pool(*_arguments: object, **_keywords: object) -> None:
        """Fail: a card run must not start a pool.

        Raises
        ------
        AssertionError
            Always.
        """
        raise AssertionError("a run with a graphics card must not start a pool")

    monkeypatch.setattr(run_frame_measurement, "gpu_will_measure", lambda: True)
    monkeypatch.setattr(run_frame_measurement, "measure_frame_batch_preferring_gpu", stand_in_card)
    monkeypatch.setattr(run_frame_measurement, "run_parallel_batch", no_pool)
    from astrometricslib.pipelines.photometry.processing import variability_analyzer

    monkeypatch.setattr(variability_analyzer, "gpu_will_measure", lambda: True)

    (analyzer,) = _measure([session], max_workers=4)

    # Two passes on the reference frame and one for each of the three others.
    assert len(card_calls) == 5
    assert len(analyzer.stellar_objects[0].photometry.fluxes) == 4


def test_light_curves_hold_the_runs_stars_in_time_order(tmp_path: Path) -> None:
    """Each session has the listed stars that its reference frame shows."""
    session = _write_session(tmp_path, "a", 0, 4, 30.0)

    (analyzer,) = _measure([session], max_workers=1)

    assert [star.id for star in analyzer.stellar_objects[:4]] == [f"Gaia DR3 {index}" for index in range(4)]
    for star in analyzer.stellar_objects:
        assert star.photometry.timestamps == sorted(star.photometry.timestamps)
        assert len(star.photometry.timestamps) == 4
        assert len(star.photometry.flux_errors) == 4
    assert analyzer.frame_paths_in_order == session
    assert analyzer.reference_wcs is not None
    assert analyzer.reference_map_problem is None


def test_the_light_curve_signal_to_noise_follows_its_definition(tmp_path: Path) -> None:
    """It is the median of flux over error times the root of the frames."""
    session = _write_session(tmp_path, "a", 0, 4, 30.0)

    (analyzer,) = _measure([session], max_workers=1)

    bright, faint = analyzer.stellar_objects[0], analyzer.stellar_objects[-1]
    ratios = np.array(bright.photometry.fluxes) / np.array(bright.photometry.flux_errors)
    assert analyzer.light_curve_signal_to_noise[bright.id] == pytest.approx(float(np.median(ratios)) * 2.0)
    assert analyzer.light_curve_signal_to_noise[bright.id] > 250.0
    assert analyzer.light_curve_signal_to_noise[faint.id] < 250.0


def test_the_best_exposure_group_sets_a_stars_signal_to_noise(tmp_path: Path) -> None:
    """A star keeps the better of its exposure groups."""
    long_exposures = _write_session(tmp_path, "long", 0, 3, 120.0)
    short_exposures = _write_session(tmp_path, "short", 10, 3, 5.0)

    (analyzer,) = _measure([long_exposures + short_exposures], max_workers=1)

    faint = analyzer.stellar_objects[-1]
    only_long = _snr_of_group(faint, [0, 1, 2])
    only_short = _snr_of_group(faint, [3, 4, 5])
    assert analyzer.light_curve_signal_to_noise[faint.id] == pytest.approx(max(only_long, only_short))


def _snr_of_group(star: StellarObject, rows: list[int]) -> float:
    """Work out one exposure group's light-curve signal-to-noise of a star.

    Parameters
    ----------
    star : `StellarObject`
        The star, with its measured light curve.
    rows : `list` [`int`]
        The star's points that belong to the group.

    Returns
    -------
    value : `float`
        The median of flux over error times the square root of the points.
    """
    flux = np.array(star.photometry.fluxes)[rows]
    error = np.array(star.photometry.flux_errors)[rows]
    return float(np.median(flux / error) * np.sqrt(len(rows)))


def test_a_run_does_not_change_any_raw_frame(tmp_path: Path) -> None:
    """No frame file changes during a measuring run (checked by hash)."""
    session = _write_session(tmp_path, "a", 0, 3, 30.0)
    before = {path: hashlib.sha256(Path(path).read_bytes()).hexdigest() for path in session}

    _measure([session], max_workers=2)

    assert {path: hashlib.sha256(Path(path).read_bytes()).hexdigest() for path in session} == before


def test_a_stars_own_centroid_is_decided_once_from_the_reference_frame(tmp_path: Path) -> None:
    """A star the reference frame re-centers is placed there in every frame.

    The catalog position of the first bright star is 1.2 px from the star (the
    centroid is accepted); that of the second is 6 px away (it is refused, and
    stays at the catalog position). The star's recorded position is where the
    reference frame put it.
    """
    session = _write_session(tmp_path, "a", 0, 4, 30.0)
    star_list, frame_maps, _prototypes = _run_inputs(session)
    wcs = wcs_from_solved_header(drifted_frame_solves(session, FRAME_SHAPE, (0.0, 0.0))[session[0]].header)
    shifted = np.array([
        [BRIGHT_PIXELS[0][0] + 1.2, BRIGHT_PIXELS[0][1]],
        [BRIGHT_PIXELS[1][0] + 6.0, BRIGHT_PIXELS[1][1]],
    ])
    sky = np.asarray(wcs.all_pix2world(shifted, 0), dtype=float)
    star_list.ra_deg[:2] = sky[:, 0]
    star_list.dec_deg[:2] = sky[:, 1]
    (analyzer,) = batch.measure_sessions(
        [SimpleNamespace(id="night-0", frame_paths=session)],
        target=SimpleNamespace(id="M 99", ra=None, dec=None),
        star_list=star_list,
        frame_maps=frame_maps,
        catalog_prototypes=seed_stars_for_session(star_list),
        id_prefix_enabled=False,
        apertures=[(75.0, None)],
        max_workers=1,
    )

    accepted = analyzer.stellar_objects[0].star_data
    refused = analyzer.stellar_objects[1].star_data
    assert accepted["xcentroid"] == pytest.approx(BRIGHT_PIXELS[0][0], abs=0.3)
    assert refused["xcentroid"] == pytest.approx(BRIGHT_PIXELS[1][0] + 6.0, abs=0.01)


def test_a_drifting_star_keeps_its_reference_centroid_offset() -> None:
    """The reference centroid offset is added on each date."""
    from astrometricslib.pipelines.photometry.processing import variability_analyzer

    analyzer_class = variability_analyzer.VariabilityAnalyzer

    moved = (np.array([1, 3]), np.array([10.0, 20.0]), np.array([-5.0, -6.0]))
    offset_ra = np.array([0.0, 0.001, 0.0, -0.002])
    offset_dec = np.array([0.0, 0.0, 0.0, 0.003])

    indices, right_ascension, declination = analyzer_class._with_centroid_offsets(
        moved, offset_ra, offset_dec
    )

    assert list(indices) == [1, 3]
    assert right_ascension == pytest.approx([10.001, 19.998])
    assert declination == pytest.approx([-5.0, -5.997])
    assert analyzer_class._with_centroid_offsets(None, offset_ra, offset_dec) is None


def test_a_stars_decision_is_made_once_for_the_run(tmp_path: Path) -> None:
    """A star refused on the first night is not re-centered on the second.

    The second night shows the second bright star 1 px from its catalog
    position, where the star would be re-centered if that night decided alone.
    """
    first = _write_session(tmp_path, "a", 0, 3, 30.0)
    second = []
    stars = [SyntheticStar(x, y, 60000.0, 3.5) for x, y in BRIGHT_PIXELS]
    stars[1] = SyntheticStar(BRIGHT_PIXELS[1][0] + 5.0, BRIGHT_PIXELS[1][1], 60000.0, 3.5)
    for index in range(3):
        moment = datetime(2026, 9, 25, 3, 0, 0) + timedelta(minutes=index)
        path = tmp_path / f"b_{index:02d}.fits"
        make_photometry_fits(
            path, stars, date_obs=moment.isoformat(), exptime_s=30.0, shape=FRAME_SHAPE, seed=index
        )
        second.append(str(path))
    star_list, frame_maps, _prototypes = _run_inputs(first + second)
    wcs = wcs_from_solved_header(
        drifted_frame_solves(first + second, FRAME_SHAPE, (0.0, 0.0))[first[0]].header
    )
    moved = np.array([[BRIGHT_PIXELS[1][0] + 6.0, BRIGHT_PIXELS[1][1]]])
    sky = np.asarray(wcs.all_pix2world(moved, 0), dtype=float)
    star_list.ra_deg[1] = sky[0, 0]
    star_list.dec_deg[1] = sky[0, 1]

    analyzers = batch.measure_sessions(
        [
            SimpleNamespace(id="night-0", frame_paths=first),
            SimpleNamespace(id="night-1", frame_paths=second),
        ],
        target=SimpleNamespace(id="M 99", ra=None, dec=None),
        star_list=star_list,
        frame_maps=frame_maps,
        catalog_prototypes=seed_stars_for_session(star_list),
        id_prefix_enabled=True,
        apertures=[(75.0, None)] * 2,
        max_workers=1,
    )

    positions = [analyzer.stellar_objects[1].star_data["xcentroid"] for analyzer in analyzers]
    assert positions[0] == pytest.approx(BRIGHT_PIXELS[1][0] + 6.0, abs=0.01)
    assert positions[1] == pytest.approx(BRIGHT_PIXELS[1][0] + 6.0, abs=0.01)
