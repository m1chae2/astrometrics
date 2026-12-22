"""Tests for the report of stored ISO values a re-scan changes.

Uses stand-in frames and small FITS files, so it never reads the real library.
"""

from pathlib import Path
from types import SimpleNamespace

import numpy as np
from astropy.io import fits

from astrometricslib.models.test.frame_support import make_frame
from astrometricslib.scripts.report_equipment_disagreements import (
    find_iso_disagreements,
)

CAMERA = "Nikon DSLR DSC D5300"


def test_a_target_with_no_frames_attribute_is_skipped() -> None:
    """Check that a target with no frames does not raise."""
    assert dict(find_iso_disagreements([SimpleNamespace(frames=None)])) == {}


def test_iso_disagreements_compare_the_header_with_the_stored_value(tmp_path: Path) -> None:
    """Check the forced-800 case: the header says 100 but 800 is stored."""

    def write(name: str, **cards: object) -> str:
        """Write a small FITS file and return its path.

        Returns
        -------
        path : `str`
            The file just written.
        """
        hdu = fits.PrimaryHDU(np.zeros((4, 4), dtype=np.float32))
        for key, value in cards.items():
            hdu.header[key] = value
        path = tmp_path / name
        hdu.writeto(path)
        return str(path)

    target = SimpleNamespace(
        frames=[
            make_frame(camera=CAMERA, path=write("a.fits", ISOSPEED=100), gain=800),
            make_frame(camera=CAMERA, path=write("b.fits", ISOSPEED=800), gain=800),
            make_frame(camera=CAMERA, path=write("c.fits"), gain=800),
            make_frame(camera=CAMERA, path=str(tmp_path / "missing.fits"), gain=800),
        ]
    )
    result = find_iso_disagreements([target])
    assert dict(result) == {("Nikon DSLR DSC D5300", "800", "100"): 1}
