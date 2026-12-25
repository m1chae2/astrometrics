"""Purpose: Test which dark and flat rows a plan lacks."""

from types import SimpleNamespace

import pytest

from astrometricslib import CaptureSetting
from wayfindinglib import ExposureRequest
from wayfindinglib.analytics.calibration_matching import dark_fits, missing_calibration

CAMERAS = ("ZWO ASI533MM Pro", "ASI533")
"""The names of the camera."""


def _light(filter_name: str = "Luminance", exposure_s: float = 300.0) -> ExposureRequest:
    """Make a row of lights.

    Returns
    -------
    row : `ExposureRequest`
        With a gain of 100.
    """
    return ExposureRequest(frame_type="LIGHT", filter=filter_name, exposure_s=exposure_s, count=10, gain=100)


def _set(**values: object) -> SimpleNamespace:
    """Make a set of darks or flats of the camera.

    Returns
    -------
    found : `~types.SimpleNamespace`
        300 s darks at -10 C, or flats through L.
    """
    base = {
        "camera": "ASI533",
        "gain": 100,
        "offset": 50,
        "binning": 1,
        "exposure_s": 300.0,
        "sensor_temperature_c": -10.0,
        "filter": "L",
        "frame_count": 30,
    }
    return SimpleNamespace(**{**base, **values})


def _missing(
    rows: list[ExposureRequest], darks: list, flats: list, temperature: float | None = -10.0
) -> list:
    """List what is missing, as short words.

    Returns
    -------
    words : `list` [`tuple`]
        The kind, filter and exposure of each missing row.
    """
    found = missing_calibration(rows, CAMERAS, temperature, darks, flats, 3)
    return [(row.frame_type.value, row.filter.name, row.exposure_s) for row in found]


def test_frames_in_the_library_are_not_missing() -> None:
    """Also with another spelling of the filter and of the camera."""
    assert _missing([_light()], [_set()], [_set()]) == []


def test_what_the_library_lacks_is_listed() -> None:
    """A dark too warm and a flat of another filter do not serve."""
    warm = _set(exposure_s=60.0, sensor_temperature_c=20.0)
    found = _missing([_light("Star Analyzer 200", 60.0)], [warm], [_set()])

    assert found == [("DARK", "NONE", 60.0), ("FLAT", "SPEC", 1.0)]


def test_rows_in_the_plan_count_as_not_missing() -> None:
    """The box is ticked by the rows themselves."""
    rows = [
        _light(),
        ExposureRequest(frame_type="DARK", exposure_s=300.0, count=3, gain=100),
        ExposureRequest(frame_type="FLAT", filter="Luminance", exposure_s=2.0, count=3),
    ]

    assert _missing(rows, [], []) == []


def test_equal_rows_are_listed_once() -> None:
    """Two light rows that differ only in count need one dark."""
    assert _missing([_light(), _light()], [], [_set()]) == [("DARK", "NONE", 300.0)]


def test_the_library_of_a_camera_at_offset_ten() -> None:
    """Darks of another offset do not fit, and one frame is no master."""
    at_ten = [_set(offset=10, gain=0, exposure_s=60.0), _set(offset=10, gain=0, frame_count=1)]
    at_zero = [
        _set(offset=0, gain=0, frame_count=60),
        _set(offset=0, gain=0, exposure_s=600.0, frame_count=10),
    ]
    rows = [
        ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=length, count=5, gain=0)
        for length in (60.0, 300.0, 600.0)
    ]
    flats = [_set(offset=10, gain=0)]

    found = missing_calibration(rows, CAMERAS, -10.0, [*at_ten, *at_zero], flats, 3, offset=10)

    assert [(row.frame_type.value, row.exposure_s, row.count, row.gain, row.offset) for row in found] == [
        ("DARK", 300.0, 29, 0, 10),
        ("DARK", 600.0, 30, 0, 10),
    ]


def test_the_rule_for_frames_taken_compares_the_offset() -> None:
    """A dark at another offset does not fit."""
    setting = CaptureSetting(camera="ASI533", exposure_s=300.0, gain=100, offset=10)

    assert not dark_fits(setting, -10.0, _set(offset=0))
    assert dark_fits(setting, -10.0, _set(offset=10))


def test_flats_take_the_usual_count_and_past_exposure() -> None:
    """The most common number of the camera's flats, at their exposure."""
    flats = [_set(filter="SPEC", frame_count=25), _set(filter="Ha", frame_count=25), _set(filter="R")]

    found = missing_calibration(
        [_light()], CAMERAS, -10.0, [_set()], flats, 3, flat_exposures_s={"L": [2.0, 4.0, 3.0]}
    )

    assert [(row.count, row.exposure_s) for row in found] == [(25, pytest.approx(3.0))]
