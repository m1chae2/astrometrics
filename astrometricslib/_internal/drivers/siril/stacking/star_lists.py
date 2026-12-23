"""Purpose: Read the width and shape of the stars in images, with Siril.

Description: `measure_star_lists` runs Siril's star finder (``findstar``) on
single images and reads the list it writes: each star's place, its two widths,
the direction of its long axis, and whether it is saturated. Nothing is
aligned or stacked, so one raw frame or one finished stack is enough. A raw
color mosaic is given as it is; Siril reads its color pattern from the header.

Many images share one Siril start, because starting Siril costs about as much
as reading one frame. An image that Siril cannot open ends its script, so the
images after it are then tried again one by one.
"""

import logging
import math
import os
import tempfile
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from astrometricslib._internal.drivers.file_staging import stage_file
from astrometricslib._internal.drivers.fits_access import FITS_READ_ERRORS, read_header
from astrometricslib._internal.drivers.siril.core.script_run import SirilScriptTimeout, run_siril_script
from astrometricslib.foundation.errors import ProcessingError
from astrometricslib.foundation.paths import siril_work_directory

logger = logging.getLogger(__name__)

__all__ = ["IMAGES_PER_SIRIL_RUN", "ListedStar", "StarList", "measure_star_lists"]

IMAGES_PER_SIRIL_RUN = 20
"""How many images one Siril start measures. Siril takes about a second to
start and 1 to 4 seconds for each frame, so 20 makes the start cheap and still
lets a cancel or a progress report through every minute."""

SECONDS_ALLOWED_PER_IMAGE = 60
"""How long one image may take before the run is stopped. The slowest frame of
519 took 5 seconds on a busy computer."""

SECONDS_ALLOWED_TO_START = 120
"""The time added for Siril to start."""

LISTED_STAR_LIMIT = 1000
"""How many stars Siril lists, brightest first."""

# Relaxed checks and a roundness down to 0.15 keep trailed stars in the list:
# Siril's own limits drop them, so a trailed frame would list only its odd
# round blobs. ``reset`` first, so no saved setting changes the result.
STAR_LIST_FINDER_COMMAND = "setfindstar reset -relax=on -roundness=0.15"

_COLUMN_COUNT = 15
_WIDEST_STAR_PX = 200.0


@dataclass(frozen=True)
class ListedStar:
    """One star of Siril's list.

    Attributes
    ----------
    x_px, y_px : `float`
        Its place, counted from 0 at the first pixel of the file (the column
        and the row of the array).
    width_major_px, width_minor_px : `float`
        The full width at half maximum along its long and its short axis.
    angle_deg : `float`
        The direction of the long axis, from the x axis toward the y axis of
        the array, from 0 up to but not including 180.
    peak : `float`
        The height of the fitted star above the sky, in the file's units.
    is_saturated : `bool`
        Whether Siril found clipped pixels in it.
    """

    x_px: float
    y_px: float
    width_major_px: float
    width_minor_px: float
    angle_deg: float
    peak: float
    is_saturated: bool


@dataclass(frozen=True)
class StarList:
    """The stars Siril found in one image.

    Attributes
    ----------
    stars : `tuple` [`ListedStar`, ...]
        The stars, at most `LISTED_STAR_LIMIT`. Empty when there are none.
    shape_px : `tuple` [`int`, `int`]
        The image's rows and columns.
    """

    stars: tuple[ListedStar, ...]
    shape_px: tuple[int, int]


def measure_star_lists(
    paths: Sequence[str], siril_executable: str | None, *, wait_for_slot: bool = True
) -> Iterator[StarList | None]:
    """List the stars of images, `IMAGES_PER_SIRIL_RUN` at a time.

    Parameters
    ----------
    paths : `Sequence` [`str`]
        The FITS files. They are only read.
    siril_executable : `str` or `None`
        The command that starts Siril.
    wait_for_slot : `bool`, optional
        Whether to wait while other Siril programs run (see
        `script_run.run_siril_script`).

    Yields
    ------
    stars : `StarList` or `None`
        The stars of each image, in the order of `paths`. `None` for an image
        that Siril or this program cannot open.

    Raises
    ------
    ProcessingError
        If Siril is not set up, cannot be started or takes too long.
    """
    if not siril_executable:
        raise ProcessingError("Siril is not set up, so star widths cannot be measured.")
    for start in range(0, len(paths), IMAGES_PER_SIRIL_RUN):
        batch = list(paths[start : start + IMAGES_PER_SIRIL_RUN])
        succeeded, lists = _run_batch(batch, siril_executable, wait_for_slot)
        if not succeeded and len(batch) > 1:
            lists = [
                _run_batch([path], siril_executable, wait_for_slot)[1][0] if found is None else found
                for path, found in zip(batch, lists, strict=True)
            ]
        yield from lists


def _run_batch(
    paths: list[str], siril_executable: str, wait_for_slot: bool
) -> tuple[bool, list[StarList | None]]:
    """Measure one batch of images in one Siril run.

    Returns
    -------
    succeeded : `bool`
        Whether Siril reached the end of its script.
    lists : `list` [`StarList` or `None`]
        One entry for each image. An image without a list file has no stars
        when the script succeeded, and is unknown (`None`) when it did not.

    Raises
    ------
    ProcessingError
        If Siril cannot be started or takes too long.
    """
    shapes = [_image_shape(path) for path in paths]
    with tempfile.TemporaryDirectory(prefix="star_lists_", dir=siril_work_directory()) as folder:
        commands = ["requires 1.4.0", STAR_LIST_FINDER_COMMAND]
        for number, (path, shape) in enumerate(zip(paths, shapes, strict=True)):
            if shape is None:
                continue
            name = f"image_{number}{os.path.splitext(path)[1]}"
            stage_file(os.path.abspath(path), os.path.join(folder, name))
            commands += [f'load "{name}"', f"findstar -out=stars_{number}.lst -maxstars={LISTED_STAR_LIMIT}"]
        if all(shape is None for shape in shapes):
            return True, [None] * len(paths)
        try:
            succeeded = run_siril_script(
                folder,
                [*commands, "close"],
                siril_executable,
                timeout_seconds=SECONDS_ALLOWED_TO_START + SECONDS_ALLOWED_PER_IMAGE * len(paths),
                wait_for_slot=wait_for_slot,
                offline=True,
                script_name="star_lists",
            )
        except (OSError, SirilScriptTimeout) as error:
            raise ProcessingError(f"Siril could not measure the stars: {error}") from error
        lists: list[StarList | None] = []
        for number, shape in enumerate(shapes):
            list_path = os.path.join(folder, f"stars_{number}.lst")
            if shape is None or not (succeeded or os.path.exists(list_path)):
                lists.append(None)
            else:
                lists.append(StarList(_read_star_list(list_path, shape[0]), shape))
        return succeeded, lists


def _image_shape(path: str) -> tuple[int, int] | None:
    """Read an image's rows and columns from its header.

    Returns
    -------
    shape : `tuple` [`int`, `int`] or `None`
        The size, or `None` when the file cannot be read.
    """
    try:
        header = read_header(path, first_hdu_only=True)
        return int(header["NAXIS2"]), int(header["NAXIS1"])
    except (KeyError, *FITS_READ_ERRORS) as error:
        logger.debug("Could not read the size of %s: %s", path, error)
        return None


def _read_star_list(list_path: str, row_count: int) -> tuple[ListedStar, ...]:
    """Read one list file that ``findstar`` wrote.

    Siril counts places from the outer edge of the first pixel and its y axis
    starts at the other end of the image, so both are turned into the array's
    own columns and rows here. The angle turns with the y axis.

    Parameters
    ----------
    list_path : `str`
        The file. A missing file means Siril found no stars.
    row_count : `int`
        The image's rows.

    Returns
    -------
    stars : `tuple` [`ListedStar`, ...]
        The stars. A line that is broken, or a width that is absurd, is left
        out.
    """
    if not os.path.exists(list_path):
        return ()
    stars = []
    with open(list_path, encoding="utf-8", errors="replace") as list_file:
        for line in list_file:
            if line.startswith("#"):
                continue
            try:
                values = [float(text) for text in line.rstrip("\n").split("\t")[:_COLUMN_COUNT]]
            except ValueError:
                continue
            if len(values) < _COLUMN_COUNT or not all(math.isfinite(value) for value in values):
                continue
            first_width, second_width = values[7], values[8]
            if not (
                0.0 < min(first_width, second_width) and max(first_width, second_width) < _WIDEST_STAR_PX
            ):
                continue
            stars.append(
                ListedStar(
                    x_px=values[5] - 0.5,
                    y_px=row_count - 0.5 - values[6],
                    width_major_px=max(first_width, second_width),
                    width_minor_px=min(first_width, second_width),
                    angle_deg=(180.0 - values[11]) % 180.0,
                    peak=values[3],
                    is_saturated=values[14] > 0.0,
                )
            )
    return tuple(stars)
