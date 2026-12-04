"""Unit tests for ImageService.list_pictures.

The listing joins the pictures of every stack of a target (imaging and
spectral), reads only the FITS header to tell color from black and white,
and sorts newest first by header DATE (file time when there is none).
"""

import os
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import numpy
import pytest
from astropy.io import fits

from astrometricslib import Target
from astrometricslib.models.target import StackConfigurationResult
from backend.services.data.image_service import ImageService


def _stack(folder: Path, name: str, key: str, camera: str, focal_mm: float) -> StackConfigurationResult:
    """Make a stack record whose file name is ``name`` in ``folder``.

    Parameters
    ----------
    folder : `Path`
        Where the stack and its pictures are.
    name : `str`
        The stack file's name.
    key : `str`
        The configuration key.
    camera : `str`
        The camera name.
    focal_mm : `float`
        The focal length.

    Returns
    -------
    stack : `StackConfigurationResult`
        The record. No file is created.
    """
    return StackConfigurationResult(
        configuration_key=key, camera=camera, focal_length_mm=focal_mm, stacked_image=str(folder / name)
    )


def _write(path: Path, planes: int, modified: float, date: str | None = None) -> None:
    """Write a small FITS picture with a set modified time.

    Parameters
    ----------
    path : `Path`
        The file to write.
    planes : `int`
        1 for a flat picture, 3 for a color one.
    modified : `float`
        The modified time to give the file, in seconds since the epoch.
    date : `str` or `None`, optional
        The header ``DATE`` to write, or `None` for none.
    """
    shape = (4, 4) if planes == 1 else (planes, 4, 4)
    hdu = fits.PrimaryHDU(numpy.zeros(shape, dtype=numpy.float32))
    if date is not None:
        hdu.header["DATE"] = date
    hdu.writeto(path)
    os.utime(path, (modified, modified))


def _service(target: Target) -> ImageService:
    """Make an image service that finds ``target``.

    Parameters
    ----------
    target : `Target`
        The target the service gives.

    Returns
    -------
    service : `ImageService`
        The service.
    """
    subjects = SimpleNamespace(target=lambda _id: target)
    return ImageService(SimpleNamespace(subjects=subjects, config=None, astrometrics=None))


def test_list_pictures_is_newest_first_across_both_stackings_and_reads_the_kind(tmp_path: Path) -> None:
    """Imaging and spectral pictures come back newest first, with kinds."""
    imaging = _stack(tmp_path, "M_57_L.fits", "ASI533@1000mm", "ASI533", 1000.0)
    other = _stack(tmp_path, "M_57_RGB.fits", "D5600@400mm", "D5600", 400.0)
    spectral = _stack(tmp_path, "M_57_S.fits", "ASI120@300mm", "ASI120", 300.0)
    _write(tmp_path / "M_57_L_processed.fits", 1, 1000.0)
    _write(tmp_path / "M_57_L_color_preview.fits", 3, 3000.0)
    _write(tmp_path / "M_57_RGB_processed.fits", 3, 2000.0)
    _write(tmp_path / "M_57_S_processed.fits", 1, 500.0)
    target = Target(id="M 57")
    target.stacking.stacks = [imaging, other]
    target.spectral_stacking.stacks = [spectral]

    pictures = _service(target).list_pictures("M 57")

    assert [(Path(p["path"]).name, p["kind"]) for p in pictures] == [
        ("M_57_L_color_preview.fits", "color"),
        ("M_57_RGB_processed.fits", "color"),
        ("M_57_L_processed.fits", "black and white"),
        ("M_57_S_processed.fits", "black and white"),
    ]
    first = pictures[0]
    assert first["configurationKey"] == "ASI533@1000mm"
    assert first["camera"] == "ASI533"
    assert first["focalLengthMm"] == pytest.approx(1000.0)
    assert first["stackPath"] == imaging.stacked_image
    assert first["modifiedTime"] == pytest.approx(3000.0)
    assert first["madeTime"] == pytest.approx(3000.0)


def test_list_pictures_orders_by_header_date_not_file_time(tmp_path: Path) -> None:
    """A picture with a newer file time but an older DATE sorts after."""
    stack = _stack(tmp_path, "M_57_L.fits", "ASI533@1000mm", "ASI533", 1000.0)
    other = _stack(tmp_path, "M_57_S.fits", "ASI120@300mm", "ASI120", 300.0)
    _write(tmp_path / "M_57_L_processed.fits", 1, 9000.0, "2026-01-01T00:00:00")
    _write(tmp_path / "M_57_S_processed.fits", 1, 1000.0, "2026-06-01T00:00:00")
    target = Target(id="M 57")
    target.stacking.stacks = [stack]
    target.spectral_stacking.stacks = [other]

    pictures = _service(target).list_pictures("M 57")

    assert [Path(p["path"]).name for p in pictures] == ["M_57_S_processed.fits", "M_57_L_processed.fits"]
    assert pictures[0]["madeTime"] == pytest.approx(datetime(2026, 6, 1, tzinfo=UTC).timestamp())
    assert pictures[1]["modifiedTime"] == pytest.approx(9000.0)


def test_list_pictures_is_empty_when_no_picture_file_exists(tmp_path: Path) -> None:
    """A stack with no picture files, or no stacks, lists nothing."""
    target = Target(id="M 57")
    stack = _stack(tmp_path, "M_57_L.fits", "ASI533@1000mm", "ASI533", 1000.0)
    target.stacking.stacks = [stack]

    assert _service(target).list_pictures("M 57") == []
    assert _service(Target(id="M 1")).list_pictures("M 1") == []
