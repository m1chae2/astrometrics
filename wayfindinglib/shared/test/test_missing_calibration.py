"""Purpose: Test which dark and flat rows a plan lacks."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from wayfindinglib import ExposureRequest
from wayfindinglib.shared.calibration_matching import covering_frames, missing_calibration
from wayfindinglib.test.calibration_support import stacker_match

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


@pytest.fixture(autouse=True)
def _folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Give each test a folder for its calibration frames."""
    monkeypatch.chdir(tmp_path)


def _rows(
    rows: list[ExposureRequest], darks: list, flats: list, temperature: float | None, **more: object
) -> list:
    """Ask for the missing rows, with the stacker's rule over the sets.

    Returns
    -------
    rows : `list` [`ExposureRequest`]
        The missing rows.
    """
    folder = Path(f"library_{len(list(Path().iterdir()))}").resolve()
    folder.mkdir()
    match = stacker_match(folder, darks, flats)
    return missing_calibration(rows, CAMERAS, temperature, match, darks, flats, 3, telescope="Scope", **more)


def _missing(
    rows: list[ExposureRequest], darks: list, flats: list, temperature: float | None = -10.0
) -> list:
    """List what is missing, as short words.

    Returns
    -------
    words : `list` [`tuple`]
        The kind, filter and exposure of each missing row.
    """
    found = _rows(rows, darks, flats, temperature, offset=50)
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

    found = _rows(rows, [*at_ten, *at_zero], flats, -10.0, offset=10)

    assert [(row.frame_type.value, row.exposure_s, row.count, row.gain, row.offset) for row in found] == [
        ("DARK", 300.0, 29, 0, 10),
        ("DARK", 600.0, 30, 0, 10),
    ]


def test_a_dark_at_another_offset_does_not_cover_a_row() -> None:
    """The stacker would use it only with a warning."""
    darks = [_set(offset=0)]

    assert _missing([_light()], darks, [_set()]) == [("DARK", "NONE", 300.0)]
    assert _missing([_light()], [_set(offset=50)], [_set()]) == []


def test_flats_take_the_usual_count_and_past_exposure() -> None:
    """The most common number of the camera's flats, at their exposure."""
    flats = [_set(filter="SPEC", frame_count=25), _set(filter="Ha", frame_count=25), _set(filter="R")]

    found = _rows([_light()], [_set()], flats, -10.0, offset=50, flat_exposures_s={"L": [2.0, 4.0, 3.0]})

    assert [(row.count, row.exposure_s) for row in found] == [(25, pytest.approx(3.0))]


def test_no_filter_and_luminance_flats_do_not_stand_in_for_each_other() -> None:
    """Lights with no filter need flats taken with none, and the reverse."""
    darks = [_set()]

    assert _missing([_light("None")], darks, [_set()]) == [("FLAT", "NONE", 1.0)]
    assert _missing([_light("None")], darks, [_set(filter="None")]) == []
    assert _missing([_light()], darks, [_set(filter="None")]) == [("FLAT", "L", 1.0)]


def test_a_set_used_only_with_a_warning_does_not_count() -> None:
    """The stacker's own answer says so."""
    exact = SimpleNamespace(problem="", fallbacks=[], count=30)
    warned = SimpleNamespace(problem="", fallbacks=["Taken at another gain."], count=30)

    assert (covering_frames(exact), covering_frames(warned)) == (30, 0)
