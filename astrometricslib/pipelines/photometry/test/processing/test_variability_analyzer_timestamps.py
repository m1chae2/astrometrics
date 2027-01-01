"""Purpose: Test that `VariabilityAnalyzer` rejects bad DATE-OBS frames.

Description: A frame's capture time comes from its FITS ``DATE-OBS`` card.
When the card is missing or unreadable, the frame must be left out of every
light curve and the analyzer must record why. It must never stamp the frame
with the current time. These tests run the real analyzer on
small synthetic star fields written to FITS files, including the case where
the reference (first) frame is the bad one.
"""

from dataclasses import replace
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits

from astrometricslib._internal.drivers.interfaces.plate_solve_driver import FrameSolve
from astrometricslib.pipelines.photometry.processing.variability_analyzer import VariabilityAnalyzer
from astrometricslib.pipelines.photometry.working_light_curve import StarRunState
from astrometricslib.test.synthetic import SyntheticStar, drifted_frame_solves, make_photometry_fits

FRAME_SHAPE = (300, 300)
STAR_COUNT = 16
GOOD_DATES = [f"2026-05-24T04:{minute:02d}:30.570" for minute in range(0, 12)]


def _star_field() -> list[SyntheticStar]:
    """Build sixteen well-separated stars of moderate brightness.

    Returns
    -------
    stars : `list` [`SyntheticStar`]
        Stars on a jittered 4 by 4 grid, so no two are close together.
    """
    rng = np.random.default_rng(5)
    stars = []
    for row in range(4):
        for column in range(4):
            x = 40.0 + 70.0 * column + rng.uniform(-8.0, 8.0)
            y = 40.0 + 70.0 * row + rng.uniform(-8.0, 8.0)
            stars.append(SyntheticStar(float(x), float(y), 20000.0, 3.5))
    assert len(stars) == STAR_COUNT
    return stars


def _solves(paths: list[str]) -> dict[str, FrameSolve]:
    """Give every frame the exact plate solution of the same field.

    Parameters
    ----------
    paths : `list` [`str`]
        The frame files. Their stars do not move, so one solution fits all.

    Returns
    -------
    solves : `dict` [`str`, `FrameSolve`]
        The solved header of each frame, keyed by path.
    """
    return drifted_frame_solves(paths, FRAME_SHAPE, (0.0, 0.0))


def _write_frame(path: Path, date_obs: str | None, seed: int) -> str:
    """Write one frame of the star field, with or without a DATE-OBS card.

    Parameters
    ----------
    path : `pathlib.Path`
        Where to write the file.
    date_obs : `str` or `None`
        The ``DATE-OBS`` value. `None` removes the card.
    seed : `int`
        Noise seed.

    Returns
    -------
    path_text : `str`
        The path as text.
    """
    make_photometry_fits(
        path,
        _star_field(),
        date_obs=date_obs or "2026-01-01T00:00:00",
        exptime_s=30.0,
        shape=FRAME_SHAPE,
        seed=seed,
    )
    if date_obs is None:
        with fits.open(path, mode="update", memmap=False) as handle:
            del handle[0].header["DATE-OBS"]
    return str(path)


def _exposure_starts(analyzer: VariabilityAnalyzer, state: StarRunState) -> set[datetime]:
    """Give the exposure starts of the points of a star's light curve.

    Parameters
    ----------
    analyzer : `VariabilityAnalyzer`
        The analyzer that holds the frame table.
    state : `StarRunState`
        The star.

    Returns
    -------
    starts : `set` [`datetime.datetime`]
        The exposure start of each point's frame.
    """
    return {analyzer.frame_table.start_utc[index] for index in state.curve.frame_index.tolist()}


def test_frames_without_a_readable_date_obs_are_rejected_with_reasons(tmp_path: Path) -> None:
    """Missing and malformed DATE-OBS frames are recorded and not measured.

    Two of eight frames are bad: one has no card and one says "not a date".
    The light curves must hold only the six good timestamps, all of them
    the dates written in the files and none of them today.
    """
    dates: list[str | None] = [GOOD_DATES[0], GOOD_DATES[1], None, GOOD_DATES[2]]
    dates += ["not a date", GOOD_DATES[3], GOOD_DATES[4], GOOD_DATES[5]]
    paths = [_write_frame(tmp_path / f"f{index}.fits", date, index) for index, date in enumerate(dates)]
    analyzer = VariabilityAnalyzer()

    analyzer.process(paths, _solves(paths), max_workers=2)

    reasons = {Path(frame.path).name: frame.reason for frame in analyzer.frames_without_usable_date_obs}
    assert set(reasons) == {"f2.fits", "f4.fits"}
    assert "missing" in reasons["f2.fits"]
    assert "not a date" in reasons["f4.fits"]
    assert len(analyzer.states) >= 10
    expected = {datetime.fromisoformat(date) for date in GOOD_DATES[:6]}
    for state in analyzer.states:
        assert _exposure_starts(analyzer, state) == expected


def test_a_bad_reference_frame_stops_the_session_and_says_why(tmp_path: Path) -> None:
    """A reference frame with no DATE-OBS yields no stars and a reason."""
    paths = [
        _write_frame(tmp_path / "ref.fits", None, 0),
        _write_frame(tmp_path / "f1.fits", GOOD_DATES[1], 1),
    ]
    analyzer = VariabilityAnalyzer()

    analyzer.process(paths, _solves(paths), max_workers=1)

    assert analyzer.states == []
    assert [Path(frame.path).name for frame in analyzer.frames_without_usable_date_obs] == ["ref.fits"]
    assert "missing" in analyzer.frames_without_usable_date_obs[0].reason


def _refuse_the_first_stars_centroid(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make every frame after the reference refuse the first star's centroid.

    The real measuring runs. Its result is changed afterwards: the first star
    of each later frame is marked as having kept the solution's position, and
    every other star as having kept its own centroid.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        The fixture that undoes the change after the test.
    """
    from astrometricslib.pipelines.photometry.pre_processing import run_frame_measurement
    from astrometricslib.pipelines.photometry.processing import variability_analyzer

    real_measure_frame = run_frame_measurement.measure_frame

    def measure_with_a_refusal(job: object, setup: object, *, use_gpu: bool = False) -> dict:
        """Measure a frame, then refuse the first star's centroid.

        Returns
        -------
        outcome : `dict`
            The outcome of the real measuring, changed for later frames.
        """
        outcome = real_measure_frame(job, setup, use_gpu=use_gpu)
        if job.slot > 0 and outcome["status"] == "success":
            measurement = outcome["measurement"]
            # Every other star keeps a centroid (a noise detection among the
            # faint stars may have lost its own in the real measuring).
            refined = measurement.centroid_attempted.copy()
            refined[0] = False
            offsets = np.where(refined, np.nan_to_num(measurement.centroid_offset_px, nan=0.0), np.nan)
            outcome["measurement"] = replace(
                measurement, centroid_refined=refined, centroid_offset_px=offsets
            )
        return outcome

    monkeypatch.setattr(run_frame_measurement, "measure_frame", measure_with_a_refusal)
    monkeypatch.setattr(variability_analyzer, "measure_frame", measure_with_a_refusal)


def test_stars_whose_centroid_is_refused_are_counted_per_star(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The analyzer counts, per star, the frames that used the fallback.

    The measuring refuses the first star's centroid in every frame after the
    reference. With three extra frames, that star's count is three and no
    other star appears in the counts.
    """
    paths = [_write_frame(tmp_path / f"f{index}.fits", GOOD_DATES[index], index) for index in range(4)]
    _refuse_the_first_stars_centroid(monkeypatch)
    analyzer = VariabilityAnalyzer()

    analyzer.process(paths, _solves(paths), max_workers=1)

    assert list(analyzer.centroid_fallback_counts.values()) == [3]
    assert list(analyzer.centroid_fallback_counts) == [analyzer.states[0].star_id]


def test_the_analyzer_summarizes_the_per_star_centroid_offsets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The session summary holds the offsets, the fallbacks and the frames.

    The field does not move, and the first star's centroid is refused in every
    later frame. The summary then covers 3 frames and one measurement per
    tracked star per frame, 3 of which fell back, with small offsets. The
    reference frame holds 16 bright stars.
    """
    paths = [_write_frame(tmp_path / f"f{index}.fits", GOOD_DATES[index], index) for index in range(4)]
    _refuse_the_first_stars_centroid(monkeypatch)
    analyzer = VariabilityAnalyzer()

    analyzer.process(paths, _solves(paths), max_workers=1)
    summary = analyzer.centroid_shift_summary()

    assert summary is not None
    assert summary.frame_count == 3
    tracked_stars = len(analyzer.states)
    assert summary.measurement_count == 3 * tracked_stars
    assert summary.fallback_count == 3
    assert summary.fallback_fraction == pytest.approx(3 / (3 * tracked_stars))
    assert summary.median_offset_px is not None
    # The field does not move. The faint noise detections among the 61 stars
    # have centroids of their own noise, which sets the size of the offsets.
    assert summary.median_offset_px < 0.2
    assert summary.p95_offset_px is not None
    assert summary.p95_offset_px < 3.0
    assert summary.mapped_frame_count == 3


def test_a_one_frame_session_has_no_centroid_summary(tmp_path: Path) -> None:
    """With only the reference frame there is nothing to summarize."""
    analyzer = VariabilityAnalyzer()

    only_frame = [_write_frame(tmp_path / "f0.fits", GOOD_DATES[0], 0)]
    analyzer.process(only_frame, _solves(only_frame), max_workers=1)

    assert analyzer.centroid_shift_summary() is None


@pytest.mark.parametrize("bad_date", [None, "not a date"])
def test_light_curves_hold_only_dates_written_in_the_files(tmp_path: Path, bad_date: str | None) -> None:
    """Every light-curve timestamp is a date from a file, never the clock.

    The middle frame is bad. The two good frames carry fixed dates, and
    those two dates must be the only timestamps in every light curve. A
    clock-stamped frame would add a third, different timestamp.
    """
    paths = [
        _write_frame(tmp_path / "f0.fits", GOOD_DATES[0], 0),
        _write_frame(tmp_path / "f1.fits", bad_date, 1),
        _write_frame(tmp_path / "f2.fits", GOOD_DATES[2], 2),
    ]
    analyzer = VariabilityAnalyzer()

    analyzer.process(paths, _solves(paths), max_workers=1)

    expected = {datetime.fromisoformat(GOOD_DATES[0]), datetime.fromisoformat(GOOD_DATES[2])}
    assert len(analyzer.frames_without_usable_date_obs) == 1
    for state in analyzer.states:
        assert _exposure_starts(analyzer, state) == expected


def test_a_frame_with_no_plate_solution_is_left_out_with_the_reason(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A frame the solver could not solve gives no points and a warning.

    The frame is not placed by any other means: it is listed in
    `frames_without_solution` with the solver's reason, it is in no light
    curve, and the log carries one warning that the job lists.
    """
    paths = [_write_frame(tmp_path / f"f{index}.fits", GOOD_DATES[index], index) for index in range(4)]
    solves = _solves(paths)
    solves[paths[2]] = FrameSolve(None, "Siril found no solution from the start position")
    analyzer = VariabilityAnalyzer()

    with caplog.at_level("WARNING"):
        analyzer.process(paths, solves, max_workers=1)

    assert [Path(frame.path).name for frame in analyzer.frames_without_solution] == ["f2.fits"]
    assert "Siril found no solution" in analyzer.frames_without_solution[0].reason
    assert any("left out of photometry" in record.getMessage() for record in caplog.records)
    expected = {datetime.fromisoformat(GOOD_DATES[index]) for index in (0, 1, 3)}
    assert len(analyzer.states) >= 10
    for state in analyzer.states:
        assert _exposure_starts(analyzer, state) == expected


def test_a_reference_frame_with_no_plate_solution_stops_the_session(tmp_path: Path) -> None:
    """Every star is placed through the reference frame; none is measured."""
    paths = [_write_frame(tmp_path / f"f{index}.fits", GOOD_DATES[index], index) for index in range(3)]
    solves = _solves(paths)
    solves[paths[0]] = FrameSolve(None, "Siril could not solve the reference frame")
    analyzer = VariabilityAnalyzer()

    analyzer.process(paths, solves, max_workers=1)

    assert analyzer.states == []
    assert [Path(frame.path).name for frame in analyzer.frames_without_solution] == ["f0.fits"]


def test_a_solution_without_a_sky_map_leaves_the_frame_out(tmp_path: Path) -> None:
    """A solved header that holds no sky map is not a solution."""
    paths = [_write_frame(tmp_path / f"f{index}.fits", GOOD_DATES[index], index) for index in range(3)]
    solves = _solves(paths)
    solves[paths[1]] = FrameSolve(fits.Header())
    analyzer = VariabilityAnalyzer()

    analyzer.process(paths, solves, max_workers=1)

    assert [Path(frame.path).name for frame in analyzer.frames_without_solution] == ["f1.fits"]
    assert "no sky map" in analyzer.frames_without_solution[0].reason


def test_a_left_out_first_frame_is_named(tmp_path: Path) -> None:
    """The session's reference frame is reported by its path when rejected."""
    # A thin cloud dims the first frame only, by a fifth.
    dimmed = [replace(star, flux_adu=0.8 * star.flux_adu) for star in _star_field()]
    first = tmp_path / "f0.fits"
    make_photometry_fits(first, dimmed, date_obs=GOOD_DATES[0], exptime_s=30.0, shape=FRAME_SHAPE, seed=0)
    paths = [str(first)]
    paths += [_write_frame(tmp_path / f"f{index}.fits", GOOD_DATES[index], index) for index in range(1, 8)]
    analyzer = VariabilityAnalyzer()
    analyzer.process(paths, _solves(paths), max_workers=1)

    analyzer.normalize_light_curves()

    assert analyzer.rejected_files == [str(first)]
    assert "Unknown" not in [frame.frame_path for frame in analyzer.frame_ensemble_composition]
