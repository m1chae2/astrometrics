"""Tests for the file names of a stack's pictures.

The image viewer finds a stack's pictures by name, beside the stack. These
tests check the name helpers tell the stack's own pictures from other files.
"""

from astrometricslib.pipelines.shared.stack_preview_path import (
    is_preview_path,
    is_processed_fits_path,
    processed_fits_path_for,
)

_PREVIEW = "/lib/M 13/M_13_L_Stacked_preview.jpg"


def test_only_preview_names_are_recognised() -> None:
    """Verify the name check matches previews, not a person's pictures."""
    assert is_preview_path(_PREVIEW)
    assert is_preview_path("/x/Y_preview.JPG")
    assert not is_preview_path("/home/me/Pictures/M13_final.jpg")
    assert not is_preview_path("/lib/M 13/M_13_L_Stacked_preview.png")


def test_only_stretched_fits_names_are_recognised() -> None:
    """Verify the FITS name check matches the automatic file only."""
    assert processed_fits_path_for("/x/M_13_L_Stacked.fits") == "/x/M_13_L_Stacked_processed.fits"
    assert is_processed_fits_path("/x/M_13_L_Stacked_processed.fits")
    assert not is_processed_fits_path("/x/M_13_L_Stacked.fits")
    assert not is_processed_fits_path("/x/M_13_L_Stacked_processed.jpg")
