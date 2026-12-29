"""Purpose: Test that the calibration RPC replies keep their shapes.

Description: `CalibrationService` turns the app's ``calibration:query``
arguments into library calls and the library's rows back into the reply.
The library here is a real calibration library with a fixed index and no
files, so the tests check the reply fields: the rows of the sets, the camera
totals and the frame groups of a target.
"""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from astrometricslib import AppConfiguration, FrameRecord, Target
from astrometricslib._internal.drivers.calibration_library import CalibrationLibrary
from astrometricslib.api.calibration import CalibrationCatalog
from astrometricslib.exceptions import InvalidArgumentError
from astrometricslib.models.target import FrameCapture
from backend.services.processing.calibration_service import CalibrationService

INDEX = {
    "dark_frames": {"ASI533": {"100@offset=10@temp=-9": {"60.0": [f"dark_{n}.fits" for n in range(20)]}}},
    "bias_frames": {"ASI533": {"100@offset=10@bin=2x2": [f"bias_{n}.fits" for n in range(30)]}},
    "flat_frames": {
        "Refractor": {
            "ASI533": {"Luminance": {"100@offset=10@bin=2x2": [f"flat_{n}.fits" for n in range(25)]}}
        }
    },
}
"""The fixed index of the library."""


@pytest.fixture
def service(tmp_path: Path) -> CalibrationService:
    """Make the service over a catalog with the index `INDEX`.

    Parameters
    ----------
    tmp_path : `pathlib.Path`
        Where the empty library saves.

    Returns
    -------
    service : `CalibrationService`
        The service.
    """
    catalog = CalibrationCatalog(AppConfiguration(), None)
    library = CalibrationLibrary(
        app_config=SimpleNamespace(
            get_library_file_path=lambda name: str(tmp_path / name), get_library_path=lambda: str(tmp_path)
        )
    )
    library.deserialize(INDEX)
    catalog._library = library
    target = Target(
        id="M 81",
        frames=[
            FrameRecord(
                path="a.fits",
                configuration_id="setup",
                capture=FrameCapture(exposure_s=60.0, camera="ASI533", gain=100, offset=10),
            ),
            FrameRecord(
                path="b.fits",
                configuration_id="setup",
                capture=FrameCapture(exposure_s=60.0, camera="ASI533", gain=100, offset=10),
            ),
        ],
    )
    astrometrics: Any = SimpleNamespace(
        calibration=catalog,
        targets=SimpleNamespace(get=lambda target_id, refresh=False: target),
        equipment=SimpleNamespace(
            query=lambda: [SimpleNamespace(id="setup", telescope=SimpleNamespace(name="Refractor"))]
        ),
    )
    return CalibrationService(astrometrics)


def test_counts_rows_carry_the_set_and_a_key(service: CalibrationService) -> None:
    """A row holds the set's settings, count and health; totals agree."""
    answer = service.query()

    assert answer.detail == "counts"
    assert answer.dark_temperature_tolerance_c == pytest.approx(3.0)
    (dark,) = answer.darks
    assert (dark["gain"], dark["offset"], dark["binning"]) == (100, 10, 1)
    assert (dark["exposure_s"], dark["sensor_temperature_c"], dark["frame_count"]) == (60.0, -9.0, 20)
    assert dark["status"] == "not_checked"
    assert "has been measured yet" in dark["reason"]
    assert {"checks", "frames_of_concern", "row_key"} <= set(dark)
    assert answer.biases[0]["binning"] == 2
    assert (answer.flats[0]["filter"], answer.flats[0]["telescope"]) == ("Luminance", "Refractor")
    assert answer.camera_totals == [
        {"camera": "ASI533", "dark_count": 20, "bias_count": 30, "flat_count": 25}
    ]
    assert service.query(kind="bias").darks is None
    with pytest.raises(InvalidArgumentError):
        service.query(detail="counts", camera_id="ASI533")
    with pytest.raises(InvalidArgumentError):
        service.query(detail="match")  # ty: ignore[invalid-argument-type]


def test_target_details_keep_their_shapes(service: CalibrationService) -> None:
    """The frame groups and light counts keep the fields the list reads."""
    groups = service.query(detail="target_match", target="M 81").groups
    lights = service.query(detail="target_frames", target="M 81").lights

    assert set(groups[0]) == {
        "filter",
        "gain",
        "offset",
        "exposure_s",
        "count",
        "darks",
        "camera",
        "focal_length_mm",
        "dark_match",
        "flat_match",
        "bias_match",
        "binning",
    }
    assert (groups[0]["exposure_s"], groups[0]["count"]) == (60.0, 2)
    assert set(groups[0]["dark_match"]) == {"count", "fallbacks", "problem"}
    assert (lights[0]["count"], lights[0]["telescope"]) == (2, "Refractor")
    assert set(lights[0]) == {"telescope", "camera", "gain", "exposure_s", "filter", "count"}
