"""Purpose: Find the FITS file the cameras wrote last.

Description: The app's last-image panel shows the newest frame, whatever it
is. The frames folder holds every target's frames and the calibration frames,
so this module looks through all of it. It passes over the stacks, because
those files are made on this computer and not by a camera.
"""

import logging
import os
from typing import Any

logger = logging.getLogger(__name__)

__all__ = ["SPECTRUM_FOLDER_NAME", "newest_capture_path"]

SPECTRUM_FOLDER_NAME = "spectra"
"""The folder beside a target's stacks that holds its spectrum tables."""


def newest_capture_path(config: Any) -> str | None:
    """Find the newest FITS file in the frames folder, the stacks left out.

    Each folder and file is checked on its own, so one that cannot be read
    is skipped and the search goes on.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings that name the frames folder and the stacks folder.

    Returns
    -------
    path : `str` or `None`
        The FITS file changed last, or `None` when there is none.
    """
    frames_path = config.get_frames_path()
    if not frames_path or not os.path.isdir(frames_path):
        return None
    latest_path: str | None = None
    latest_mtime = -1.0
    stacks_path = os.path.abspath(config.get_stacks_path())
    folders = [str(frames_path)]
    while folders:
        current = folders.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            # A `spectra` folder holds spectrum tables,
                            # not pictures.
                            if (
                                entry.name != SPECTRUM_FOLDER_NAME
                                and os.path.abspath(entry.path) != stacks_path
                            ):
                                folders.append(entry.path)
                        elif entry.is_file(follow_symlinks=False) and entry.name.lower().endswith((
                            ".fits",
                            ".fit",
                            ".fts",
                        )):
                            mtime = entry.stat().st_mtime
                            if mtime > latest_mtime:
                                latest_mtime, latest_path = mtime, entry.path
                    except OSError:
                        continue
        except OSError as scan_error:
            logger.debug("Error scanning %s for the last image: %s", current, scan_error)
    return latest_path
