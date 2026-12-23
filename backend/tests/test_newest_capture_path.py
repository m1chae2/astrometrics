"""Tests for `newest_capture_path`, the search for the newest picture file.

A stack's `spectra` folder holds spectrum tables, which are FITS files but
not pictures, so the search must never return one of them.
"""

import os
from pathlib import Path
from types import SimpleNamespace

from backend.services.data.newest_capture import SPECTRUM_FOLDER_NAME, newest_capture_path


def _touch(path: Path, mtime: float) -> None:
    """Create an empty file and set its change time.

    Parameters
    ----------
    path : `Path`
        The file to create.
    mtime : `float`
        The change time to give it, in seconds since 1970.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    os.utime(path, (mtime, mtime))


def test_a_spectrum_table_is_never_the_newest_capture(tmp_path: Path) -> None:
    """A newer spectrum file in a `spectra` folder is passed over."""
    frame = tmp_path / "lights" / "M 27" / "frame_001.fits"
    spectrum = tmp_path / "stacks" / "lights" / "M 27" / SPECTRUM_FOLDER_NAME / "star__abc.fits"
    _touch(frame, 1_000.0)
    _touch(spectrum, 2_000.0)
    config = SimpleNamespace(
        get_frames_path=lambda: str(tmp_path), get_stacks_path=lambda: tmp_path / "stacks"
    )

    assert newest_capture_path(config) == str(frame)


def test_a_file_made_by_stacking_is_never_the_newest_capture(tmp_path: Path) -> None:
    """The stacks folder may lie inside the frames folder."""
    frame = tmp_path / "lights" / "M 31" / "M_31_Light_001.fits"
    helper = tmp_path / "stacks" / "lights" / "M 31" / "M_31_L_Stacked_background_sky_map.fits"
    _touch(frame, 1_000.0)
    _touch(helper, 2_000.0)
    config = SimpleNamespace(
        get_frames_path=lambda: str(tmp_path), get_stacks_path=lambda: tmp_path / "stacks"
    )
    assert newest_capture_path(config) == str(frame)
