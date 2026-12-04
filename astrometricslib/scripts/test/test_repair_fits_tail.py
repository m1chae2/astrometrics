"""Tests for the stale-tail repair and the viewer-copy solution sync."""

import os
from pathlib import Path

import numpy as np
from astropy.io import fits

from astrometricslib._internal.drivers import fits_access
from astrometricslib.pipelines.shared.header_wcs import celestial_wcs
from astrometricslib.pipelines.stacking.post_processing.solution_alignment import placement_in_stack
from astrometricslib.scripts.repair_fits_tail import repair_file, run_repair, sync_viewer_solution
from astrometricslib.test.synthetic.sky_map import tan_sky_map
from astrometricslib.utilities.stack_preview_path import processed_fits_path_for


def _long_header_file(path: Path) -> np.ndarray:
    """Write a FITS file whose header spans several blocks.

    Returns
    -------
    pixels : `numpy.ndarray`
        The pixels written.
    """
    pixels = np.arange(60 * 50, dtype=np.float32).reshape(50, 60)
    header = fits.Header()
    for index in range(120):
        header[f"KEY{index}"] = index
    fits.PrimaryHDU(pixels, header=header).writeto(path)
    return pixels


def _shrink(header: fits.Header) -> bool:
    """Remove most cards from a header.

    Returns
    -------
    changed : `bool`
        Always True.
    """
    for index in range(120):
        del header[f"KEY{index}"]
    return True


def test_a_shorter_header_leaves_a_file_that_opens(tmp_path: Path) -> None:
    """Shrinking a header through update_first_header cuts the old block."""
    path = tmp_path / "a.fits"
    pixels = _long_header_file(path)
    fits_access.update_first_header(str(path), _shrink)
    with fits.open(path, memmap=False) as hdul:
        assert len(hdul) == 1
        assert np.array_equal(hdul[0].data, pixels)
    assert fits_access.stale_tail_start(str(path)) is None


def test_repair_cuts_a_damaged_file_after_backing_it_up(tmp_path: Path) -> None:
    """A stale last block is backed up and cut; a dry run changes nothing."""
    path = tmp_path / "b.fits"
    pixels = _long_header_file(path)
    with fits.open(path, mode="update", memmap=False) as hdul:
        _shrink(hdul[0].header)
    with open(path, "ab") as file:
        file.write(b"KEY5    = 5".ljust(2880))
    size = os.path.getsize(path)
    assert "would cut" in repair_file(str(path), str(tmp_path / "bak"), dry_run=True)
    assert os.path.getsize(path) == size
    assert "cut 2880" in repair_file(str(path), str(tmp_path / "bak"))
    assert os.path.getsize(tmp_path / "bak" / "b.fits") == size
    with fits.open(path, memmap=False) as hdul:
        assert np.array_equal(hdul[0].data, pixels)
    assert run_repair(["--backup-folder", str(tmp_path / "bak"), str(path)]) == 0


def test_an_extension_is_never_cut(tmp_path: Path) -> None:
    """A real second HDU after HDU 0 is left alone."""
    path = tmp_path / "c.fits"
    fits.HDUList([
        fits.PrimaryHDU(np.zeros((4, 4), dtype=np.float32)),
        fits.ImageHDU(np.ones((3, 3))),
    ]).writeto(path)
    size = os.path.getsize(path)
    assert "no stale tail" in repair_file(str(path), str(tmp_path / "bak"))
    assert os.path.getsize(path) == size


def _stack_and_cropped_copy(tmp_path: Path) -> str:
    """Write a solved stack and a cropped copy with an old solution.

    Returns
    -------
    stack_path : `str`
        The stack file.
    """
    stack_wcs = tan_sky_map(100.0, 30.0, (100.0, 100.0), degrees_per_pixel=2.0 / 3600.0)
    header = stack_wcs.to_header()
    header["PLTSOLVD"] = True
    header["STACKCNT"] = 20
    stack_path = tmp_path / "T_L_Stacked.fits"
    fits.PrimaryHDU(np.zeros((200, 200), dtype=np.float32), header=header).writeto(stack_path)
    old = tan_sky_map(100.01, 30.01, (50.0, 50.0), degrees_per_pixel=2.0 / 3600.0).to_header()
    old["PLTSOLVD"] = True
    old.update({"CROPX0": 20, "CROPY0": 30, "CROPW": 120, "CROPH": 100})
    fits.PrimaryHDU(np.zeros((100, 120), dtype=np.float32), header=old).writeto(
        processed_fits_path_for(str(stack_path))
    )
    return str(stack_path)


def test_the_viewer_copy_gets_the_stack_solution_shifted_by_the_crop(tmp_path: Path) -> None:
    """After the sync the copy is a whole-pixel crop at its crop offset."""
    stack_path = _stack_and_cropped_copy(tmp_path)
    processed_path = processed_fits_path_for(stack_path)
    stack_header = fits.getheader(stack_path)
    assert placement_in_stack(stack_header, fits.getheader(processed_path), (100, 120)) is None
    assert "given" in sync_viewer_solution(stack_path, str(tmp_path / "bak"))
    assert (tmp_path / "bak").is_dir()
    assert placement_in_stack(stack_header, fits.getheader(processed_path), (100, 120)) == (30, 20)
    assert celestial_wcs(fits.getheader(processed_path)) is not None
