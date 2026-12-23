"""Purpose: Tests of how photometry names the frame of each light-curve point.

Description: A point of a light curve names its frame by a row number
(`frame_index`) into a `FrameTable`, which holds the frame's path, session,
equipment setup and filter. These tests check that a point with no BJD_TDB
time is dropped from every array of the light curve and keeps the frame of the
points that stay (`drop_points_without_time`); that merging two sessions' stars
keeps each point's own frame row; that `join_session_frames` renumbers the
rows of a later session to the run's table; and that the stored light curve of
a star (`build_stars_to_store`) gives every row its frame path, session, setup
and filter, saturated points included.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pytest

from astrometricslib.pipelines.photometry.batch import (
    _merge_light_curves,
    build_stars_to_store,
    join_session_frames,
)
from astrometricslib.pipelines.photometry.processing.variability_analyzer import VariabilityAnalyzer
from astrometricslib.pipelines.photometry.test.state_helpers import make_curve, make_state
from astrometricslib.pipelines.photometry.working_light_curve import FrameTable, StarRunState

_START = datetime(2026, 1, 1, tzinfo=UTC)
_MINUTES_PER_DAY = 1440.0


def _frame_table(
    session_id: str, offsets: list[int], paths: list[str], configuration_id: str, filter_name: str
) -> FrameTable:
    """Build the frame table of one session.

    Parameters
    ----------
    session_id : `str`
        The session of every frame.
    offsets : `list` [`int`]
        Minutes after the start of each frame.
    paths : `list` [`str`]
        The path of each frame.
    configuration_id : `str`
        The equipment setup of every frame.
    filter_name : `str`
        The filter of every frame.

    Returns
    -------
    frames : `FrameTable`
        One row per frame.
    """
    count = len(offsets)
    return FrameTable(
        start_utc=[_START + timedelta(minutes=offset) for offset in offsets],
        path=list(paths),
        session_id=[session_id] * count,
        configuration_id=[configuration_id] * count,
        filter=[filter_name] * count,
        channel=[""] * count,
        job_id=[""] * count,
        exposure_s=np.full(count, 30.0),
    )


def _star(first_minute: int, count: int, step_minutes: int) -> StarRunState:
    """Build a star with `count` points, `step_minutes` apart.

    Parameters
    ----------
    first_minute : `int`
        Minutes after the start of the first point.
    count : `int`
        How many points.
    step_minutes : `int`
        The gap between points, in minutes.

    Returns
    -------
    state : `StarRunState`
        A star whose points name the frame rows ``0, 1, 2, ...``.
    """
    return make_state(
        "HD 1",
        curve=make_curve(
            np.ones(count), day_offset=first_minute / _MINUTES_PER_DAY, minutes=float(step_minutes)
        ),
    )


def _two_sessions() -> tuple[list[SimpleNamespace], StarRunState, StarRunState]:
    """Build two sessions whose points interleave in time.

    Returns
    -------
    analyzers, first, second : `tuple`
        The two sessions as stand-in analyzers (the first with the points at
        10 and 20 minutes, the second with the points at 0 and 15 minutes),
        and the star of each.
    """
    first = _star(10, 2, 10)
    second = _star(0, 2, 15)
    analyzers = [
        SimpleNamespace(
            states=[first],
            frame_table=_frame_table("night-1", [10, 20], ["/f/10", "/f/20"], "setup-a", "L"),
        ),
        SimpleNamespace(
            states=[second],
            frame_table=_frame_table("night-2", [0, 15], ["/f/0", "/f/15"], "setup-b", "R"),
        ),
    ]
    return analyzers, first, second


def _finished_analyzer(state: StarRunState, paths: list[str], nonlinear: list[int]) -> VariabilityAnalyzer:
    """Build an analyzer that has measured the given star.

    Parameters
    ----------
    state : `StarRunState`
        The star.
    paths : `list` [`str`]
        The frame path of each of the star's points.
    nonlinear : `list` [`int`]
        Whether each point reached the nonlinear range (1) or not (0).

    Returns
    -------
    analyzer : `VariabilityAnalyzer`
        The analyzer, with its frame table and the star.
    """
    state.curve.nonlinear = np.array(nonlinear, dtype=np.int8)
    analyzer = VariabilityAnalyzer()
    analyzer.session_id = "night-1"
    analyzer.states = [state]
    analyzer.frame_table = _frame_table(
        "night-1", [5 * index for index in range(len(paths))], paths, "setup-a", "L"
    )
    return analyzer


def test_a_point_with_no_time_is_dropped_and_the_rest_keep_their_frames() -> None:
    """The point with a NaN time leaves every array; the rest keep a frame."""
    state = _star(0, 3, 5)
    state.curve.time_bjd[1] = np.nan
    analyzer = _finished_analyzer(state, ["/f/0.fits", "/f/1.fits", "/f/2.fits"], [0, 0, 1])

    analyzer.drop_points_without_time()

    curve = state.curve
    assert len(curve) == 2
    assert curve.flux.tolist() == [1000.0, 1000.0]
    assert [analyzer.frame_table.path[index] for index in curve.frame_index] == ["/f/0.fits", "/f/2.fits"]
    assert {analyzer.frame_table.session_id[index] for index in curve.frame_index} == {"night-1"}
    assert curve.nonlinear.tolist() == [0, 1]


def test_a_point_with_no_time_is_dropped_from_the_saturated_points_too() -> None:
    """A saturated point with no time is not kept either."""
    state = _star(0, 3, 5)
    state.saturated_points = make_curve([np.nan, np.nan], day_offset=1.0, detrended=False)
    state.saturated_points.time_bjd[0] = np.nan
    analyzer = _finished_analyzer(state, ["/f/0.fits", "/f/1.fits", "/f/2.fits"], [0, 0, 0])

    analyzer.drop_points_without_time()

    assert len(state.curve) == 3
    assert len(state.saturated_points) == 1


def test_a_light_curve_with_no_times_is_emptied_and_says_why() -> None:
    """With no BJD_TDB time at all, no point is stored."""
    state = make_state("HD 1", curve=make_curve(np.ones(2), bjd=False))
    state.time_basis = "BJD_TDB"
    analyzer = _finished_analyzer(state, ["/f/0.fits", "/f/1.fits"], [0, 0])

    analyzer.drop_points_without_time()

    assert len(state.curve) == 0
    assert state.reason
    assert state.time_basis is None


def test_joining_the_sessions_renumbers_the_frames_of_a_later_session() -> None:
    """The second session's rows start after the first session's rows."""
    analyzers, first, second = _two_sessions()
    second.saturated_points = make_curve([np.nan], day_offset=1.0, detrended=False)

    frames = join_session_frames(analyzers)

    assert frames.path == ["/f/10", "/f/20", "/f/0", "/f/15"]
    assert first.curve.frame_index.tolist() == [0, 1]
    assert second.curve.frame_index.tolist() == [2, 3]
    assert second.saturated_points.frame_index.tolist() == [2]
    assert frames.session_id == ["night-1", "night-1", "night-2", "night-2"]


def test_merged_points_keep_their_own_frames() -> None:
    """Frame rows are joined and sorted in step with the merged points."""
    analyzers, first, second = _two_sessions()
    frames = join_session_frames(analyzers)

    merged = _merge_light_curves(first, second)

    assert [frames.path[index] for index in merged.curve.frame_index] == ["/f/0", "/f/10", "/f/15", "/f/20"]
    assert np.all(np.diff(merged.curve.time_utc) > 0)


def test_the_stored_light_curve_gives_every_row_its_frame_session_setup_and_filter() -> None:
    """A stored point names its frame path, session, setup and filter."""
    analyzers, first, second = _two_sessions()
    frames = join_session_frames(analyzers)
    merged = _merge_light_curves(first, second)

    (star,) = build_stars_to_store(
        [merged],
        frames=frames,
        session_frame_counts={"night-1": 4, "night-2": 2},
        meta={},
        star_list=None,
        job_id="job-1",
        target_id="M 13",
    )

    table = star.light_curve
    assert list(table["frame_path"]) == ["/f/0", "/f/10", "/f/15", "/f/20"]
    assert list(table["session_id"]) == ["night-2", "night-1", "night-2", "night-1"]
    assert list(table["configuration_id"]) == ["setup-b", "setup-a", "setup-b", "setup-a"]
    assert list(table["filter"]) == ["R", "L", "R", "L"]
    assert list(table["target_id"]) == ["M 13"] * 4
    assert {(record.configuration_id, record.filter) for record in star.variability} == {
        ("setup-a", "L"),
        ("setup-b", "R"),
    }


def test_the_coverage_of_a_star_seen_on_two_nights_counts_both() -> None:
    """Two points of 4 frames and two of 2 frames cover 4 of 6 frames."""
    analyzers, first, second = _two_sessions()
    frames = join_session_frames(analyzers)
    merged = _merge_light_curves(first, second)

    (star,) = build_stars_to_store(
        [merged],
        frames=frames,
        session_frame_counts={"night-1": 4, "night-2": 2, "night-3": 9},
        meta={},
        star_list=None,
        job_id="job-1",
        target_id="M 13",
    )

    assert star.photometry.quality.frame_coverage_fraction == pytest.approx(4 / 6)
    assert star.photometry._session_frame_counts == {"night-1": 4, "night-2": 2}


def test_a_saturated_point_is_stored_flagged_with_its_own_frame() -> None:
    """The saturated points taken out of the run come back, flagged."""
    analyzers, first, _second = _two_sessions()
    frames = join_session_frames(analyzers)
    first.curve = first.curve.keep(np.array([0]))
    first.saturated_points = make_curve(
        [np.nan], day_offset=20 / _MINUTES_PER_DAY, saturated=[True], frame_index=[1], detrended=False
    )
    first.saturated_removed = 1

    (star,) = build_stars_to_store(
        [first],
        frames=frames,
        session_frame_counts={},
        meta={},
        star_list=None,
        job_id="job-1",
        target_id="M 13",
    )

    table = star.light_curve
    assert list(table["frame_path"]) == ["/f/10", "/f/20"]
    assert [bool(flag) for flag in table["saturated"]] == [False, True]
    assert np.isnan(table["normalized_flux"][1])
    assert star.photometry.quality.saturated_points_removed == 1


def test_a_star_with_no_point_is_not_stored() -> None:
    """A star whose light curve is empty makes no record."""
    state = make_state("HD 9", curve=make_curve([]))

    frames = _frame_table("night-1", [], [], "setup-a", "L")

    stars = build_stars_to_store(
        [state],
        frames=frames,
        session_frame_counts={},
        meta={},
        star_list=None,
        job_id="job-1",
        target_id="M 13",
    )

    assert stars == []


def test_the_frame_table_names_the_setup_of_each_point() -> None:
    """`setup_of` gives the setup and filter of the rows it is asked for."""
    analyzers, _first, _second = _two_sessions()
    frames = join_session_frames(analyzers)

    assert frames.setup_of(np.array([0, 3])) == [("setup-a", "L"), ("setup-b", "R")]
    assert pytest.approx(frames.exposure_s.tolist()) == [30.0] * 4
