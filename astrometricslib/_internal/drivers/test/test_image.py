"""Purpose: Unit tests for AstrometricsImage.

Description: Verifies FITS header/data lazy-loading and the in-memory fix for
deprecated headers. Reading a file must never change it.
"""

import gc
import os
import weakref
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits
from astropy.time import Time
from pytest_mock import MockerFixture

from astrometricslib._internal.drivers.image import AstrometricsImage
from astrometricslib.foundation.errors import NotFoundError


def _make_deprecated_header_fits(path) -> None:  # ruff: ignore[missing-type-function-argument]
    """Write a FITS file with a deprecated RADECSYS header and no MJD-OBS."""
    arr = np.zeros((5, 5), dtype=np.float32)
    hdu = fits.PrimaryHDU(arr)
    hdu.header["RADECSYS"] = "FK5"
    hdu.header["DATE-OBS"] = "2024-01-01T00:00:00"
    hdu.writeto(path, overwrite=True)


def _make_clean_header_fits(path) -> None:  # ruff: ignore[missing-type-function-argument]
    """Write a FITS file with no deprecated headers."""
    arr = np.zeros((5, 5), dtype=np.float32)
    hdu = fits.PrimaryHDU(arr)
    hdu.header["DATE-OBS"] = "2024-01-01T00:00:00"
    hdu.header["MJD-OBS"] = Time(hdu.header["DATE-OBS"]).mjd
    hdu.writeto(path, overwrite=True)


def test_deprecated_headers_are_fixed_in_memory_only(tmp_path: Path) -> None:
    """Verify the header comes back fixed while the file stays as it was."""
    path = str(tmp_path / "deprecated.fits")
    _make_deprecated_header_fits(path)
    with open(path, "rb") as handle:
        original_bytes = handle.read()
    before_mtime = os.path.getmtime(path)

    image = AstrometricsImage(path)
    header = image.header

    assert "RADECSYS" not in header
    assert header["RADESYS"] == "FK5"
    assert "MJD-OBS" in header
    with open(path, "rb") as handle:
        assert handle.read() == original_bytes
    assert os.path.getmtime(path) == before_mtime
    assert "RADECSYS" in fits.getheader(path)


def test_clean_file_is_untouched(tmp_path: Path) -> None:
    """Verifies a file with no deprecated headers is never rewritten."""
    path = str(tmp_path / "clean.fits")
    _make_clean_header_fits(path)

    before_mtime = os.path.getmtime(path)
    image = AstrometricsImage(path)
    _ = image.header
    after_mtime = os.path.getmtime(path)

    assert before_mtime == after_mtime


def test_header_access_opens_clean_file_once(tmp_path: Path, mocker: MockerFixture) -> None:
    """Verify a header access on a clean file only opens the file once."""
    path = str(tmp_path / "clean_spy.fits")
    _make_clean_header_fits(path)

    spy = mocker.spy(fits, "open")
    image = AstrometricsImage(path)
    _ = image.header

    assert spy.call_count == 1


def test_header_access_opens_deprecated_file_once(tmp_path: Path, mocker: MockerFixture) -> None:
    """Verify fixing a header in memory needs no second open of the file."""
    path = str(tmp_path / "deprecated_spy.fits")
    _make_deprecated_header_fits(path)

    spy = mocker.spy(fits, "open")
    image = AstrometricsImage(path)
    _ = image.header

    assert spy.call_count == 1


def test_a_missing_file_raises_not_found(tmp_path: Path) -> None:
    """Reading the header of a file that is not there raises NotFoundError."""
    with pytest.raises(NotFoundError, match="Image not found"):
        _ = AstrometricsImage(str(tmp_path / "missing.fits")).header


@pytest.mark.parametrize(
    "filter_value",
    [
        "Luminance",
        "LUMINANCE",
        "Lum",
        "L",
        "Ha",
        "H-Alpha",
        "OIII",
        "SII",
        "Red",
        "Green",
        "Blue",
        "Spectroscopy",
        "",
        "Clear",
    ],
)
def test_filter_type_property_agrees_with_the_filter_detection_table(
    filter_value: str, tmp_path: Path
) -> None:
    """The image property and `get_filter_type` give the same answer."""
    from astrometricslib._internal.drivers.filter_detection import get_filter_type
    from astrometricslib.foundation.enums import FilterType

    path = tmp_path / "frame.fits"
    header = fits.Header()
    header["FILTER"] = filter_value
    fits.PrimaryHDU(data=np.zeros((4, 4), dtype=np.float32), header=header).writeto(path)

    assert AstrometricsImage(str(path)).filter_type == get_filter_type({"FILTER": filter_value})
    if filter_value.upper().startswith("L"):
        assert get_filter_type({"FILTER": filter_value}) == FilterType.L


def test_header_read_picks_the_right_hdu_without_reading_pixels(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify the header comes from the HDU with the image, pixels unread.

    A plain file keeps its image in HDU 0. A file with a bare HDU 0 keeps
    it in HDU 1. Both headers must come back without the pixel data being
    read, since reading it is what made header-only visits slow.
    """
    from astropy.io.fits.hdu.image import _ImageBaseHDU

    plain_path = str(tmp_path / "plain.fits")
    fits.PrimaryHDU(np.zeros((300, 400), dtype=np.uint16)).writeto(plain_path)
    two_hdu_path = str(tmp_path / "two.fits")
    extension = fits.ImageHDU(np.zeros((30, 40), dtype=np.uint16))
    extension.header["OBJECT"] = "In HDU 1"
    fits.HDUList([fits.PrimaryHDU(), extension]).writeto(two_hdu_path)

    reads: list[int] = []
    original_reader = _ImageBaseHDU._get_scaled_image_data

    def _counting_reader(self: _ImageBaseHDU, offset: int, shape: tuple[int, ...]) -> np.ndarray:
        """Record one pixel read, then read the pixels as astropy would.

        Returns
        -------
        pixels : `numpy.ndarray`
            The pixels astropy's own reader gives.
        """
        reads.append(1)
        return original_reader(self, offset, shape)

    monkeypatch.setattr(_ImageBaseHDU, "_get_scaled_image_data", _counting_reader)

    assert AstrometricsImage(plain_path).header["NAXIS1"] == 400
    two_hdu_header = AstrometricsImage(two_hdu_path).header
    assert two_hdu_header["NAXIS1"] == 40
    assert two_hdu_header["OBJECT"] == "In HDU 1"
    assert reads == []

    assert AstrometricsImage(two_hdu_path).data.shape == (30, 40)
    assert len(reads) == 1


def test_an_image_leaves_memory_as_soon_as_it_is_dropped(tmp_path: Path) -> None:
    """Nothing keeps the pixels alive after the last use of the image."""
    path = tmp_path / "deprecated.fits"
    _make_deprecated_header_fits(path)
    was_enabled = gc.isenabled()
    gc.disable()
    try:
        image = AstrometricsImage(str(path))
        assert image.data.shape == (5, 5)
        assert "MJD-OBS" in image.header
        dropped = weakref.ref(image)
        del image
        assert dropped() is None
    finally:
        if was_enabled:
            gc.enable()
