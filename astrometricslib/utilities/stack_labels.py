"""Reads the small labels file beside a stack, and the field built from it.

An astrometry run names the stars it can match to a catalog and saves the
result next to the stack in two files. The full record is
``<stack>_identification.json`` (megabytes on a dense field, with every
detection and every catalog star the finder missed). The small one is
``<stack>_labels.json``. It holds only what a label on the picture needs for
each matched star: the name, the 1-based pixel position on the stack and the
id of the star's library record.

This module reads the small file and the stack's plate solution. A stack
entry of a target gives them as its ``field_stars`` and ``wcs`` properties
(see `StackConfigurationResult`). It
imports no pipeline code, so reading a target stays cheap. The pipeline code
that writes the file lives in
`astrometricslib.pipelines.astrometry.processing.stack_identification`.

The file carries the stack's stamp: the stack's size in bytes and its
modification time in nanoseconds. A file whose stamp differs from the stack
now describes a different picture (the stack was made again), so it is read
as if it were missing. The stamp has the same form as
`astrometricslib.pipelines.shared.stack_sidecar.file_stamp`; a test keeps the
two the same. Nothing is cached: each read goes to the files, so a run that
changes them is seen at once.
"""

import json
import logging
import os
import warnings
from typing import Any

from pydantic import BaseModel, ConfigDict

__all__ = [
    "LABELS_FILE_VERSION",
    "LABELS_SIDECAR_SUFFIX",
    "LABELS_STAMP_KEY",
    "FieldStar",
    "labels_path_for",
    "read_field_stars",
    "read_labels_record",
    "read_stack_wcs",
    "stack_stamp",
]

logger = logging.getLogger(__name__)

# What follows the stack's name (without .fits) in the labels file's name.
LABELS_SIDECAR_SUFFIX = "_labels.json"

# Raise this when the layout of the labels file changes.
LABELS_FILE_VERSION = 1

# The key that holds the stack's stamp in the labels file.
LABELS_STAMP_KEY = "stack_stamp"


class FieldStar(BaseModel):
    """One star of a stack that astrometry matched to a catalog.

    The star holds only what a label needs.

    Parameters
    ----------
    name : `str`
        The text drawn: the star's most familiar catalog name.
    x, y : `float`
        The measured position in 1-based pixels of the stack (the center of
        the first pixel is 1, 1), as in FITS and DS9. The star's sky position
        is ``wcs.pixel_to_world(x - 1, y - 1)`` with the stack's `wcs`.
    star_id : `str`
        The id the star's `StellarObject` has, or would have once a pipeline
        records the star: SIMBAD's record id for a star SIMBAD names, else
        ``Gaia DR3 <number>``. ``stars.get(star_id)`` returns `None` while no
        pipeline has recorded the star.
    """

    model_config = ConfigDict(frozen=True)

    name: str
    x: float
    y: float
    star_id: str


def labels_path_for(stack_path: str) -> str:
    """Give the path of the labels file kept beside a stack.

    Parameters
    ----------
    stack_path : `str`
        The stack's FITS file.

    Returns
    -------
    path : `str`
        ``<stack without extension>_labels.json``.
    """
    return os.path.splitext(stack_path)[0] + LABELS_SIDECAR_SUFFIX


def stack_stamp(stack_path: str) -> list[int] | None:
    """Describe a stack by its size and modification time, to see a change.

    Parameters
    ----------
    stack_path : `str`
        The stack's FITS file.

    Returns
    -------
    stamp : `list` [`int`] or `None`
        ``[size in bytes, modification time in nanoseconds]``, or `None` when
        the file cannot be read.
    """
    try:
        status = os.stat(stack_path)
    except OSError:
        return None
    return [int(status.st_size), int(status.st_mtime_ns)]


def read_labels_record(stack_path: str) -> dict[str, Any] | None:
    """Read the labels file of a stack, if it is for the stack as it is now.

    Parameters
    ----------
    stack_path : `str`
        The stack's FITS file.

    Returns
    -------
    record : `dict` or `None`
        The whole saved record, or `None` when there is no file, it cannot be
        read, or its version or its stamp differs from the stack now.
    """
    stamp = stack_stamp(stack_path)
    if stamp is None:
        return None
    saved_path = labels_path_for(stack_path)
    try:
        with open(saved_path, encoding="utf-8") as handle:
            record = json.load(handle)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        logger.debug("Could not read the labels file %s: %s", saved_path, error)
        return None
    if not isinstance(record, dict) or record.get("version") != LABELS_FILE_VERSION:
        return None
    return record if record.get(LABELS_STAMP_KEY) == stamp else None


def read_field_stars(stack_path: str) -> list[FieldStar]:
    """Read the matched stars of a stack from its labels file.

    Parameters
    ----------
    stack_path : `str`
        The stack's FITS file.

    Returns
    -------
    stars : `list` [`FieldStar`]
        The stars, in the file's order. Empty when there is no current file.
    """
    record = read_labels_record(stack_path)
    if record is None:
        return []
    try:
        return [FieldStar.model_validate(star) for star in record.get("stars", [])]
    except (ValueError, TypeError) as error:
        logger.debug("The labels file of %s holds a bad star: %s", stack_path, error)
        return []


def read_stack_wcs(stack_path: str) -> Any | None:
    """Read the plate solution from a stack's FITS header.

    A sky map in the header counts only when a plate solve wrote it. A map
    that is only the mount's pointing is not a plate solution, so it gives
    `None`.

    Parameters
    ----------
    stack_path : `str`
        The stack's FITS file.

    Returns
    -------
    wcs : `astropy.wcs.WCS` or `None`
        The two sky axes with any distortion terms, or `None` when the file
        cannot be read or has no plate solution.
    """
    from astropy.wcs import WCS, FITSFixedWarning

    from astrometricslib._internal.drivers.fits_access import header_is_plate_solved, read_header

    if not stack_path or not os.path.isfile(stack_path):
        return None
    try:
        header = read_header(stack_path)
        if not header_is_plate_solved(header):
            return None
        with warnings.catch_warnings():
            # astropy repairs old date and unit cards and says so; the repaired
            # map is what is wanted.
            warnings.simplefilter("ignore", FITSFixedWarning)
            wcs = WCS(header, naxis=2)
    except (OSError, ValueError, KeyError, TypeError, MemoryError) as error:
        logger.debug("Could not read the plate solution of %s: %s", stack_path, error)
        return None
    return wcs.celestial if wcs.has_celestial else None
