"""Purpose: Tests of how photometry names the frame of each light-curve point.

Description: Checks that a point with no BJD_TDB time is dropped from every
list of a light curve, that `name_light_curve_frames` records the frame, the
session and the nonlinear flag of each point that stays, and that merging two
sessions keeps each point's own frame.
"""

import math
from datetime import UTC, datetime, timedelta

from astrometricslib._internal.drivers.library_tables import _LIGHT_CURVE_FRAMES_ATTRIBUTE
from astrometricslib.models.stellar_source import PhotometryResult, StellarObject
from astrometricslib.pipelines.photometry.batch import _merge_light_curve_frames
from astrometricslib.pipelines.photometry.processing.variability_analyzer import VariabilityAnalyzer

_START = datetime(2026, 1, 1, tzinfo=UTC)


def _star(offsets: list[int], bjd_times: list[float]) -> StellarObject:
    """Build a star with one point at each offset in minutes.

    Parameters
    ----------
    offsets : `list` [`int`]
        Minutes after the start of each point.
    bjd_times : `list` [`float`]
        The BJD_TDB time of each point.

    Returns
    -------
    star : `StellarObject`
        A star with a light curve.
    """
    return StellarObject(
        id="HD 1",
        photometry=PhotometryResult(
            timestamps=[_START + timedelta(minutes=offset) for offset in offsets],
            fluxes=[1.0] * len(offsets),
            time_bjd_tdb=bjd_times,
        ),
    )


def _analyzer(star: StellarObject, paths: dict[datetime, str], peaks: list[float]) -> VariabilityAnalyzer:
    """Build an analyzer that has measured the given star.

    Parameters
    ----------
    star : `StellarObject`
        The star.
    paths : `dict` [`datetime`, `str`]
        The frame path of each exposure start.
    peaks : `list` [`float`]
        The star's peak pixel in each measured frame.

    Returns
    -------
    analyzer : `VariabilityAnalyzer`
        The analyzer, with a linearity limit of 100 ADU.
    """
    analyzer = VariabilityAnalyzer()
    analyzer.session_id = "night-1"
    analyzer.stellar_objects = [star]
    analyzer.measured_timestamps = list(paths)
    analyzer.frame_path_by_timestamp = paths
    analyzer.star_peak_adu[star.id] = peaks
    analyzer.photometric_linearity_limit_adu = 100.0
    return analyzer


def test_a_point_with_no_time_is_dropped_and_the_rest_are_named() -> None:
    """The point with a NaN time leaves every list; the others get a frame."""
    star = _star([0, 5, 10], [2460000.5, math.nan, 2460000.6])
    paths = {stamp: f"/f/{index}.fits" for index, stamp in enumerate(star.photometry.timestamps)}
    analyzer = _analyzer(star, paths, [50.0, 60.0, 150.0])

    analyzer.name_light_curve_frames()

    assert len(star.photometry.timestamps) == 2
    assert star.photometry.fluxes == [1.0, 1.0]
    frames = star.__dict__[_LIGHT_CURVE_FRAMES_ATTRIBUTE]
    assert [frame.frame_path for frame in frames] == ["/f/0.fits", "/f/2.fits"]
    assert {frame.session_id for frame in frames} == {"night-1"}
    assert [frame.nonlinear for frame in frames] == [False, True]


def test_a_light_curve_with_no_times_is_emptied() -> None:
    """With no BJD_TDB list at all, no point is stored."""
    star = _star([0, 5], [])
    analyzer = _analyzer(star, {}, [])

    analyzer.name_light_curve_frames()

    assert star.photometry.timestamps == []
    assert star.photometry.light_curve_withheld_reason
    assert _LIGHT_CURVE_FRAMES_ATTRIBUTE not in star.__dict__


def test_merged_points_keep_their_own_frames() -> None:
    """Frames are joined and sorted in step with the merged points."""
    first = _star([10, 20], [2460000.6, 2460000.7])
    second = _star([0, 15], [2460000.5, 2460000.65])
    for star, names in ((first, ["/f/10", "/f/20"]), (second, ["/f/0", "/f/15"])):
        paths = dict(zip(star.photometry.timestamps, names, strict=True))
        _analyzer(star, paths, [1.0, 1.0]).name_light_curve_frames()

    _merge_light_curve_frames(first, second)

    frames = first.__dict__[_LIGHT_CURVE_FRAMES_ATTRIBUTE]
    assert [frame.frame_path for frame in frames] == ["/f/0", "/f/10", "/f/15", "/f/20"]
