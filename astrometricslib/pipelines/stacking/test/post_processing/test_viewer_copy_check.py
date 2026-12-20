"""Purpose: Tests of the check that a viewer copy lies on its stack's pixels.

Description: M 13's stretched FITS had its pixels moved by one 2880-byte
block (720 pixels) from the stack's, so its picture sat 0.4 degrees off the
sky. These tests build a small star field, make its viewer copy right and
make it wrong in that same way (the pixels moved along the raster), and check
that the comparison tells them apart, that a copy it cannot judge is not
blamed, and that the three places that use it (saving the plate solution, the
picture's up-to-date test and the sky chart) act on it.
"""

import logging
from functools import cache
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits

from astrometricslib._internal.drivers.fits_access import header_is_plate_solved, read_header
from astrometricslib.foundation.paths import resolve_mounted_path
from astrometricslib.pipelines.shared.header_wcs import celestial_wcs
from astrometricslib.pipelines.shared.stack_preview_path import preview_path_for
from astrometricslib.pipelines.stacking.post_processing.preview_settings import preview_is_out_of_date
from astrometricslib.pipelines.stacking.post_processing.viewer_copy_check import (
    check_viewer_copy,
    measure_shift_pixels,
)
from astrometricslib.pipelines.stacking.stage import save_solution_in_viewer_copy
from astrometricslib.utilities.stack_preview_path import processed_fits_path_for

SIZE = 600
CROP_X0 = 11
CROP_Y0 = 3
CROP_SIZE = SIZE - 20


@cache
def _star_field() -> np.ndarray:
    """Make a linear star field with stars of many brightnesses and noise.

    Returns
    -------
    stack : `numpy.ndarray`
        A SIZE by SIZE image.
    """
    generator = np.random.default_rng(7)
    rows, columns = np.mgrid[:SIZE, :SIZE]
    image = generator.normal(100.0, 5.0, (SIZE, SIZE))
    for _ in range(400):
        row, column = generator.uniform(0, SIZE, 2)
        peak = 10 ** generator.uniform(1.5, 4.0)
        image += peak * np.exp(-((rows - row) ** 2 + (columns - column) ** 2) / (2 * 1.8**2))
    return image.astype(np.float32)


def _stretch(image: np.ndarray) -> np.ndarray:
    """Stretch a linear image the way a picture is, to 0 to 1.

    Parameters
    ----------
    image : `numpy.ndarray`
        The linear image.

    Returns
    -------
    stretched : `numpy.ndarray`
        The stretched image.
    """
    return np.arcsinh((image - image.min()) / 50.0).astype(np.float32) / 10.0


def _stack_header() -> fits.Header:
    """Build a plate-solved header for the stack.

    Returns
    -------
    header : `astropy.io.fits.Header`
        The header.
    """
    header = fits.Header()
    header["CTYPE1"], header["CTYPE2"] = "RA---TAN", "DEC--TAN"
    header["CRVAL1"], header["CRVAL2"] = 250.0, 36.0
    header["CRPIX1"] = header["CRPIX2"] = SIZE / 2 + 0.5
    header["CD1_1"], header["CD2_2"] = -1.0 / 3600.0, 1.0 / 3600.0
    header["CD1_2"] = header["CD2_1"] = 0.0
    header["PLTSOLVD"] = True
    return header


def _crop_header() -> fits.Header:
    """Build the crop cards of a viewer copy.

    Returns
    -------
    header : `astropy.io.fits.Header`
        The cards.
    """
    header = fits.Header()
    header["CROPX0"], header["CROPY0"] = CROP_X0, CROP_Y0
    header["CROPW"] = header["CROPH"] = CROP_SIZE
    return header


def _crop(image: np.ndarray) -> np.ndarray:
    """Cut the viewer copy's part out of an image.

    Parameters
    ----------
    image : `numpy.ndarray`
        A full-size image.

    Returns
    -------
    part : `numpy.ndarray`
        The cropped part.
    """
    return image[CROP_Y0 : CROP_Y0 + CROP_SIZE, CROP_X0 : CROP_X0 + CROP_SIZE]


def _moved_one_block(image: np.ndarray) -> np.ndarray:
    """Move the pixels along the raster, as a header block put in front does.

    Parameters
    ----------
    image : `numpy.ndarray`
        The image.

    Returns
    -------
    moved : `numpy.ndarray`
        The image with its flattened pixels moved by a block (a fifth of a
        row's worth here), the end dropped and the start filled.
    """
    flat = image.ravel()
    moved = np.concatenate([
        np.full(CROP_SIZE // 2, flat.mean(), dtype=flat.dtype),
        flat[: -(CROP_SIZE // 2)],
    ])
    return moved.reshape(image.shape)


def _write(folder: Path, copy: np.ndarray) -> tuple[str, str]:
    """Write a solved stack and a viewer copy of it.

    Parameters
    ----------
    folder : `Path`
        Where to write.
    copy : `numpy.ndarray`
        The viewer copy's pixels.

    Returns
    -------
    stack, processed : `tuple` [`str`, `str`]
        The two paths.
    """
    stack = str(folder / "M_13_L_Stacked_ZWO_ASI_533MM_Pro_405mm.fits")
    fits.PrimaryHDU(_star_field(), header=_stack_header()).writeto(stack)
    processed = processed_fits_path_for(stack)
    fits.PrimaryHDU(copy, header=_crop_header()).writeto(processed)
    return stack, processed


def test_a_true_copy_matches_and_a_moved_copy_does_not(tmp_path: Path) -> None:
    """A true crop is at 0 pixels; one moved along the raster is far."""
    stack_image = _star_field()
    good = measure_shift_pixels(stack_image, _stretch(_crop(stack_image)), CROP_X0, CROP_Y0)
    bad = measure_shift_pixels(stack_image, _moved_one_block(_stretch(_crop(stack_image))), CROP_X0, CROP_Y0)

    assert good is not None and good[0] == pytest.approx(0.0)
    assert bad is not None and bad[0] > 100.0


def test_check_viewer_copy_reads_the_files_and_blames_only_a_moved_copy(tmp_path: Path) -> None:
    """The file check blames a moved copy and clears a true one."""
    good_folder, bad_folder = tmp_path / "good", tmp_path / "bad"
    good_folder.mkdir()
    bad_folder.mkdir()
    good_stack, _ = _write(good_folder, _stretch(_crop(_star_field())))
    bad_stack, _ = _write(bad_folder, _moved_one_block(_stretch(_crop(_star_field()))))

    good, bad = check_viewer_copy(good_stack), check_viewer_copy(bad_stack)

    assert good.matches and good.shift_pixels == pytest.approx(0.0)
    assert not bad.matches and bad.shift_pixels is not None and bad.shift_pixels > 100.0
    assert "pixels from its place" in bad.reason


def test_a_copy_that_cannot_be_judged_is_not_blamed(tmp_path: Path) -> None:
    """A missing or unrelated copy counts as matching."""
    stack, processed = _write(tmp_path, np.random.default_rng(1).normal(size=(CROP_SIZE, CROP_SIZE)))

    unrelated = check_viewer_copy(stack)
    Path(processed).unlink()
    missing = check_viewer_copy(stack)

    assert unrelated.matches and unrelated.shift_pixels is None
    assert missing.matches and missing.shift_pixels is None


def test_the_plate_solution_is_saved_in_a_true_copy_and_not_in_a_moved_one(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A moved copy gets a warning, not a solution; a true copy gets it."""
    good_folder, bad_folder = tmp_path / "good", tmp_path / "bad"
    good_folder.mkdir()
    bad_folder.mkdir()
    good_stack, good_copy = _write(good_folder, _stretch(_crop(_star_field())))
    bad_stack, bad_copy = _write(bad_folder, _moved_one_block(_stretch(_crop(_star_field()))))
    wcs = celestial_wcs(_stack_header())

    with caplog.at_level(logging.WARNING):
        save_solution_in_viewer_copy(good_stack, wcs, replace=True)
        assert not [record for record in caplog.records if record.levelno >= logging.WARNING]
        save_solution_in_viewer_copy(bad_stack, wcs, replace=True)

    assert header_is_plate_solved(read_header(good_copy))
    assert not header_is_plate_solved(read_header(bad_copy))
    assert any("will be made again" in message for message in caplog.messages)


def test_a_moved_copy_makes_the_picture_out_of_date(tmp_path: Path) -> None:
    """A stretched FITS away from the stack makes the picture out of date."""
    good_folder, bad_folder = tmp_path / "good", tmp_path / "bad"
    good_folder.mkdir()
    bad_folder.mkdir()
    good_stack, _ = _write(good_folder, _stretch(_crop(_star_field())))
    bad_stack, _ = _write(bad_folder, _moved_one_block(_stretch(_crop(_star_field()))))
    for stack in (good_stack, bad_stack):
        Path(preview_path_for(stack)).write_bytes(b"jpeg")

    assert preview_is_out_of_date(good_stack) is None
    reason = preview_is_out_of_date(bad_stack)
    assert reason is not None and "pixels from its place" in reason


def test_a_moved_copy_is_left_off_the_sky(tmp_path: Path) -> None:
    """The sky chart places a true copy's picture and not a moved copy's."""
    from astrometricslib.models.target import StackConfigurationResult, Target
    from astrometricslib.visualization.sky_placement import get_sky_picture

    placements = {}
    for label, copy in (
        ("good", _stretch(_crop(_star_field()))),
        ("bad", _moved_one_block(_stretch(_crop(_star_field())))),
    ):
        folder = tmp_path / label
        folder.mkdir()
        stack, processed = _write(folder, copy)
        wcs = celestial_wcs(_stack_header())
        save_solution_in_viewer_copy(stack, wcs, replace=True)
        if label == "bad":
            # A copy damaged after it was solved still has a solution to place.
            with fits.open(processed, mode="update") as hdul:
                hdul[0].header.update(_stack_header())
        Path(preview_path_for(stack)).write_bytes(b"jpeg")
        target = Target(
            id=f"M {label}",
            stacks=[
                StackConfigurationResult(
                    configuration_key="ZWO@405mm", stacked_image=resolve_mounted_path(stack)
                )
            ],
        )
        placements[label] = get_sky_picture(target)

    assert placements["good"] is not None
    assert placements["bad"] is None


def test_a_blank_block_before_the_pixels_is_found_from_the_bytes(
    tmp_path: Path,
) -> None:
    """A float image with 2880 spaces after its header is displaced."""
    from astrometricslib.pipelines.stacking.post_processing.viewer_copy_check import (
        data_block_is_displaced,
    )

    good = tmp_path / "good.fits"
    fits.PrimaryHDU(_star_field()).writeto(good)
    raw = good.read_bytes()
    header_end = next(
        start + 2880 - start % 2880
        for start in range(0, len(raw), 80)
        if raw[start : start + 8] == b"END     "
    )
    bad = tmp_path / "bad.fits"
    bad.write_bytes(raw[:header_end] + b" " * 2880 + raw[header_end:])
    integers = tmp_path / "integers.fits"
    fits.PrimaryHDU(np.zeros((50, 50), dtype=np.int16)).writeto(integers)
    raw = integers.read_bytes()
    integers.write_bytes(raw[:2880] + b" " * 2880 + raw[2880:])

    assert not data_block_is_displaced(str(good))
    assert data_block_is_displaced(str(bad))
    assert not data_block_is_displaced(str(integers))


def test_a_displaced_viewer_copy_fails_without_reading_pixels(
    tmp_path: Path,
) -> None:
    """The check blames a copy whose bytes are displaced."""
    stack, processed = _write(tmp_path, _stretch(_crop(_star_field())))
    raw = Path(processed).read_bytes()
    Path(processed).write_bytes(raw[:2880] + b" " * 2880 + raw[2880:])

    result = check_viewer_copy(stack)

    assert not result.matches
    assert "blank block" in result.reason


def test_color_copies_are_compared_by_their_green_plane(tmp_path: Path) -> None:
    """A three-plane copy is judged like a single plane."""
    field = _star_field()
    stack = str(tmp_path / "M_1_NONE_Stacked_Nikon_DSLR_DSC_D5300_300mm.fits")
    fits.PrimaryHDU(np.stack([field, field, field]), header=_stack_header()).writeto(stack)
    processed = processed_fits_path_for(stack)
    copy = _stretch(_crop(field))
    fits.PrimaryHDU(np.stack([copy, copy, copy]), header=_crop_header()).writeto(processed)

    assert check_viewer_copy(stack).shift_pixels == pytest.approx(0.0)

    moved = _moved_one_block(copy)
    fits.PrimaryHDU(np.stack([moved, moved, moved]), header=_crop_header()).writeto(processed, overwrite=True)

    result = check_viewer_copy(stack)
    assert not result.matches and result.shift_pixels is not None
