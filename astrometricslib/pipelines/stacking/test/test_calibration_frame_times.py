"""Purpose: Test that a listed calibration frame says when it was taken.

Description: The time comes from the frame's header when the frame is filed,
so listing the frames opens no file again.
"""

import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from astropy.io import fits

from astrometricslib._internal.drivers import calibration_library
from astrometricslib._internal.drivers.calibration_library import CalibrationLibrary
from astrometricslib.pipelines.stacking.calibration_catalog import calibration_frames


def _library(tmp_path: Path) -> CalibrationLibrary:
    """Open the library of the test's folder, as a new program would.

    Returns
    -------
    library : `CalibrationLibrary`
        With what the folder's index holds.
    """
    return CalibrationLibrary(
        app_config=SimpleNamespace(get_library_file_path=lambda name: str(tmp_path / name))
    )


def _frame(path: Path, taken: str | None) -> str:
    """Write a small frame, with or without a time.

    Returns
    -------
    path : `str`
        The file.
    """
    hdu = fits.PrimaryHDU(np.zeros((8, 8), dtype=np.float32))
    hdu.header["INSTRUME"] = "Cam"
    hdu.header["EXPTIME"] = 30.0
    hdu.header["GAIN"] = 100
    if taken is not None:
        hdu.header["DATE-OBS"] = taken
    hdu.writeto(path)
    return str(path)


def _listed(library: CalibrationLibrary) -> dict[str, datetime | None]:
    """List the darks' times by file name.

    Returns
    -------
    times : `dict`
        By file name.
    """
    return {
        Path(frame.path).name: frame.capture.started_at for frame in calibration_frames(library, None, "dark")
    }


def test_each_frame_carries_its_own_time(tmp_path: Path) -> None:
    """Each dark keeps its own time, and none is made up."""
    library = _library(tmp_path)
    for name, taken in (("a", "2026-12-25T05:00:00"), ("b", "2026-12-25T09:30:00"), ("c", None)):
        library.add_dark_frame(_frame(tmp_path / f"{name}.fits", taken))

    assert _listed(library) == {
        "a.fits": datetime(2026, 12, 25, 5, 0, tzinfo=UTC),
        "b.fits": datetime(2026, 12, 25, 9, 30, tzinfo=UTC),
        "c.fits": None,
    }


def test_listing_filed_frames_opens_no_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The time was kept when the frame was filed."""
    library = _library(tmp_path)
    library.add_dark_frame(_frame(tmp_path / "a.fits", "2026-12-25T05:00:00"))
    library.add_dark_frame(_frame(tmp_path / "b.fits", None))
    library.save_library()

    def refuse(*_args: object, **_kwargs: object) -> None:
        pytest.fail("a header was read")

    monkeypatch.setattr(calibration_library.fits, "getheader", refuse)

    assert _listed(_library(tmp_path))["a.fits"] is not None


def test_a_frame_filed_before_times_were_kept_is_read_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its header is read at the first listing and kept with the next save."""
    library = _library(tmp_path)
    library.add_dark_frame(_frame(tmp_path / "a.fits", "2026-12-25T05:00:00"))
    library.save_library()
    index = tmp_path / "calibration_frames.json"
    stored = json.loads(index.read_text())
    del stored["frame_times"]
    index.write_text(json.dumps(stored))
    reads = []
    read = calibration_library.fits.getheader

    def counted(path: str, **options: object) -> fits.Header:
        reads.append(path)
        return read(path, **options)

    monkeypatch.setattr(calibration_library.fits, "getheader", counted)
    library = _library(tmp_path)

    assert _listed(library) == _listed(library)
    assert len(reads) == 1

    library.save_library()
    assert _listed(_library(tmp_path))["a.fits"] is not None
    assert len(reads) == 1


def test_a_forgotten_frame_leaves_no_time(tmp_path: Path) -> None:
    """A deleted file's entry goes with it."""
    library = _library(tmp_path)
    path = _frame(tmp_path / "a.fits", "2026-12-25T05:00:00")
    library.add_dark_frame(path)

    library.forget_frames([path], [])

    assert library.frame_times == {}


def test_a_change_to_the_library_fills_in_old_frames(tmp_path: Path) -> None:
    """Filing anything keeps the times of the frames filed before."""
    library = _library(tmp_path)
    library.add_dark_frame(_frame(tmp_path / "a.fits", "2026-12-25T05:00:00"))
    library.frame_times.clear()

    library.save_library()

    assert list(_library(tmp_path).frame_times) == [str(tmp_path / "a.fits")]
