"""Purpose: Place a target's catalog stars on its image, for drawing labels.

Description: `Visualization.get_star_overlay` calls
`place_target_stars`, which wraps `build_overlay`. The app draws the result
as labels over the target's reference image: its stacked image.

The image can be named by the caller (the file the app is showing). Without
a name, the target's current stack is used.

A star's pixel position comes from the stack the image belongs to. The star
finder wrote the stars it found on each stack into the stack's ``detections``
table, so a star on that table is placed at its measured pixel center. Any
other star is placed through the image's world coordinate system (WCS) from
its measured sky position (``star.sky``, our own plate-solved position). The
WCS is the block of FITS header keywords that maps pixels to sky positions,
so a star's right ascension and declination give its pixel column and row.
Only a plate solution counts: the sky-map keywords a capture program writes
are the position the mount was told to point at, and stars placed with them
can sit tens of pixels off. Such an image is treated as having no WCS, with a
reason that says so. Stars that land outside the image are left out. The
pixels are worked out from 0 (as Astropy and the saved detection centers
count) and given 1-based, as in FITS and DS9. Files ending in ``.fits``,
``.fit`` or ``.fts`` (any case) are read.

The target's star summaries are read most useful first (stars with spectra,
then named stars, then stars with photometry, then the brightest). They are
placed in batches, and each batch's records are read (without light curves)
for the catalog values: the star's label and whether the catalog named it.
Reading stops when ``limit`` stars are placed.

A detection center belongs to the pixel grid of its stack, so it is used only
when the image is that stack's file, and not when the stack was turned by a
quarter turn after the centers were measured.

A star that the catalog lists as a cluster (its ``catalog.object_types``) and
a ``Star_<n>`` field detection are never labeled. The object types are used
only as that label; nothing else reads them.
"""

import logging
from typing import Any

import astropy.units as u
import numpy as np

from astrometricslib._internal.drivers.fits_access import (
    FITS_READ_ERRORS,
    header_is_plate_solved,
    read_header,
)
from astrometricslib.foundation.errors import InvalidArgumentError
from astrometricslib.models.catalog_queries import OverlayStar
from astrometricslib.models.star_catalog import StarOverlay, StarSummary
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.target import Target
from astrometricslib.pipelines.shared.header_wcs import celestial_wcs
from astrometricslib.pipelines.shared.stack_entries import stack_entry_for_path
from astrometricslib.pipelines.shared.star_catalog_queries import query_star_summaries, read_stars
from astrometricslib.utilities.exceptions import DATA_ERRORS

logger = logging.getLogger(__name__)

__all__ = ["build_overlay", "place_target_stars", "target_id_spellings"]

BATCH_SIZE = 200
"""How many star summaries are placed, and their records read, at a time. A
batch is small so that a small ``limit`` reads few records, and large enough
that a target with tens of thousands of stars needs few reads."""

NO_SKY_SOLUTION_REASON = "No sky solution for this image yet"
"""Reason given when an image has no WCS and no saved center fits it."""

POINTING_ONLY_REASON = "Header pointing only, not plate-solved"
"""Reason given when an image has a sky map that is only a pointing guess."""

FITS_SUFFIXES = (".fits", ".fit", ".fts")
"""File name endings (compared in lower case) that are read as FITS."""

CLUSTER_OBJECT_TYPES = frozenset({"GlC", "OpC", "Cl*", "As*"})
"""SIMBAD object types of a star cluster (globular, open, a cluster of stars,
an association): a star whose catalog lists one is not labeled. The type is
used only as this label, never to steer a measurement."""


def target_id_spellings(target_id: str) -> list[str]:
    """List the spellings a target id may be stored under.

    Some targets were saved as ``"M 13"`` and others as ``"M_13"``, so both
    are tried.

    Parameters
    ----------
    target_id : `str`
        The id as given.

    Returns
    -------
    spellings : `list` [`str`]
        The id itself first, then the form with spaces and underscores
        swapped, without repeats.
    """
    spellings = [target_id]
    for other in (target_id.replace("_", " "), target_id.replace(" ", "_")):
        if other not in spellings:
            spellings.append(other)
    return spellings


def _reference_image_path(target: Any) -> str | None:
    """Find the image whose pixel grid the overlay positions use.

    Parameters
    ----------
    target : `Target` or `None`
        The target record.

    Returns
    -------
    path : `str` or `None`
        The path of the target's newest image stack, or `None` when the
        target has none.
    """
    from astrometricslib.pipelines.shared.stack_entries import newest_stack_path

    return newest_stack_path(target, spectral=False) if target is not None else None


def _read_reference_geometry(image_path: str | None) -> tuple[int | None, int | None, Any, str | None]:
    """Read an image's size and its WCS, if it is a FITS file.

    Only a plate solution counts as a WCS. The sky-map keywords of a camera
    program are the place the mount was told to point, so stars drawn with
    them can sit far from where they really are.

    Parameters
    ----------
    image_path : `str` or `None`
        The reference image.

    Returns
    -------
    width : `int` or `None`
        ``NAXIS1``, or `None` when unknown.
    height : `int` or `None`
        ``NAXIS2``, or `None` when unknown.
    wcs : `astropy.wcs.WCS` or `None`
        The image's sky mapping, or `None` when it has none or it is not a
        plate solution.
    reason : `str` or `None`
        `POINTING_ONLY_REASON` when the header has a sky map that is not a
        plate solution, else `None`.
    """
    if not image_path or not str(image_path).lower().endswith(FITS_SUFFIXES):
        return None, None, None, None
    width = height = wcs = None
    try:
        header = read_header(image_path)
    except FITS_READ_ERRORS as error:
        logger.debug("Could not read the WCS of reference image %s: %s", image_path, error)
        return None, None, None, None
    if header.get("NAXIS1") is not None:
        width = int(header["NAXIS1"])
    if header.get("NAXIS2") is not None:
        height = int(header["NAXIS2"])
    reason = None
    candidate = celestial_wcs(header)
    if candidate is not None and header_is_plate_solved(header):
        wcs = candidate
    elif candidate is not None:
        reason = POINTING_ONLY_REASON
    return width, height, wcs, reason


def _project(wcs: Any, ra_deg: Any, dec_deg: Any) -> tuple[float, float] | None:
    """Turn a sky position into a pixel position through a WCS.

    Returns
    -------
    pixel : `tuple` [`float`, `float`] or `None`
        Column and row counted from 0, or `None` when there is no WCS or the
        position cannot be projected.
    """
    if wcs is None or ra_deg is None or dec_deg is None:
        return None
    try:
        column, row = wcs.all_world2pix(float(ra_deg), float(dec_deg), 0)
        return float(column), float(row)
    except DATA_ERRORS as error:
        logger.debug("WCS projection failed for RA %s, Dec %s: %s", ra_deg, dec_deg, error)
        return None


def _inside(pixel: tuple[float, float], width: int | None, height: int | None) -> bool:
    """Tell whether a pixel lies on the image.

    Returns
    -------
    bool
        `True` when the image size is unknown, or the pixel is inside it.
    """
    if width is None or height is None:
        return True
    return 0 <= pixel[0] <= width and 0 <= pixel[1] <= height


def _is_labelable(star_id: str, name: str) -> bool:
    """Tell whether a star's id and name allow a label at all.

    Returns
    -------
    bool
        `False` for a ``Star_<n>`` field detection and for a name that says
        it is a cluster.
    """
    return "Cluster" not in name and not star_id.startswith("Star_")


def is_cluster_label(star: StellarObject) -> bool:
    """Tell whether the catalog lists a star as a star cluster.

    Parameters
    ----------
    star : `StellarObject`
        The star, read without its light curve.

    Returns
    -------
    is_cluster : `bool`
        `True` when ``catalog.object_types`` holds a cluster type. This is a
        label only: no measurement reads it.
    """
    return star.catalog is not None and bool(CLUSTER_OBJECT_TYPES & set(star.catalog.object_types))


def _detection_centers(target: Any, image_path: str | None) -> dict[str, tuple[float, float]]:
    """Read the pixel centers the star finder measured on an image's stack.

    A center belongs to the pixel grid of its stack, so the centers are used
    only when the image is the stack's own file. A stack saved turned by a
    quarter turn (header card ``QTURN`` not 0) is not trusted: the centers
    may have been saved before the turn, so its stars are placed from the
    plate solution instead.

    Parameters
    ----------
    target : `Target` or `None`
        The target.
    image_path : `str` or `None`
        The image the stars are drawn on.

    Returns
    -------
    centers : `dict` [`str`, `tuple` [`float`, `float`]]
        Column and row (counted from 0) of each detected star, by star id.
        Empty when the image is no stack of the target, the stack has no
        detections, or the centers cannot be trusted.
    """
    stack = stack_entry_for_path(target, image_path) if target is not None else None
    if stack is None:
        return {}
    try:
        if read_header(str(image_path)).get("QTURN"):
            return {}
    except FITS_READ_ERRORS:
        return {}
    table = stack.detections
    if len(table) == 0:
        return {}
    columns = np.asarray(table["xcentroid"].to_value(u.pix), dtype=float)
    rows = np.asarray(table["ycentroid"].to_value(u.pix), dtype=float)
    return {
        str(star_id): (float(column), float(row))
        for star_id, column, row in zip(table["star_id"], columns, rows, strict=True)
        if np.isfinite(column) and np.isfinite(row)
    }


def _place_batch(
    storage: Any,
    batch: list[StarSummary],
    centers: dict[str, tuple[float, float]],
    wcs: Any,
    width: int | None,
    height: int | None,
) -> list[OverlayStar]:
    """Place one batch of star summaries on the image.

    Parameters
    ----------
    storage : `AbstractCatalogAccess`
        The catalog storage.
    batch : `list` [`StarSummary`]
        Star summaries.
    centers : `dict`
        Detection centers by star id (see `_detection_centers`).
    wcs : `astropy.wcs.WCS` or `None`
        The image's plate solution.
    width, height : `int` or `None`
        The image size.

    Returns
    -------
    overlay : `list` [`OverlayStar`]
        The placed stars in row order. The radius is filled in later.
    """
    pixels: dict[str, tuple[float, float]] = {}
    for row in batch:
        star_id = str(row.id or "")
        if not _is_labelable(star_id, str(row.name or "")):
            continue
        pixel = centers.get(star_id) or _project(wcs, row.ra_deg, row.dec_deg)
        if pixel is not None and _inside(pixel, width, height):
            pixels[star_id] = pixel
    records = {star.id: star for star in read_stars(storage, list(pixels))}
    placed: list[OverlayStar] = []
    for row in batch:
        star_id = str(row.id or "")
        pixel = pixels.get(star_id)
        star = records.get(star_id)
        if pixel is None or star is None or is_cluster_label(star):
            continue
        best_spectrum = star.spectrum
        measured_type = best_spectrum.classification.spectral_type if best_spectrum is not None else None
        placed.append(
            OverlayStar(
                id=star_id,
                name=str(row.name or star_id),
                x=round(pixel[0] + 1.0, 1),
                y=round(pixel[1] + 1.0, 1),
                # Our own type, from the star's best spectrum.
                spectral_type=str(measured_type or ""),
                is_catalog_identified=star.catalog is not None,
                reference_width=width,
                reference_height=height,
            )
        )
    return placed


def build_overlay(
    storage: Any, target_id: str, limit: int | None, image_path: str | None = None
) -> tuple[list[OverlayStar], str | None]:
    """Place a target's stars on an image.

    Parameters
    ----------
    storage : `AbstractCatalogAccess`
        The catalog storage.
    target_id : `str`
        The target. ``"M 13"`` and ``"M_13"`` name the same target.
    limit : `int` or `None`
        Most stars to place. `None` places every star found.
    image_path : `str`, optional
        The image to place the stars on (the file being shown). Its size and
        WCS are read from the file. By default, the target's current stack.

    Returns
    -------
    overlay : `list` [`OverlayStar`]
        The placed stars, most useful first. Empty when the target has no
        stars that can be placed.
    reason : `str` or `None`
        Why the list is empty when the image has no plate-solved WCS and no
        detection center fits it, else `None`.
    """
    spellings = target_id_spellings(target_id)
    target = None
    for spelling in spellings:
        found = storage.get_by_ids("target_catalog", [spelling])
        if found:
            target = found[0]
            break
    reference_path = _reference_image_path(target)
    chosen_path = str(image_path) if image_path else reference_path
    width, height, wcs, wcs_reason = _read_reference_geometry(chosen_path)
    centers = _detection_centers(target, chosen_path)

    for spelling in spellings:
        rows = list(query_star_summaries(storage, target_id=spelling, order_by="useful").items)
        if not rows:
            continue
        placed: list[OverlayStar] = []
        for start in range(0, len(rows), BATCH_SIZE):
            placed.extend(
                _place_batch(storage, rows[start : start + BATCH_SIZE], centers, wcs, width, height)
            )
            if limit is not None and len(placed) >= limit:
                break
        placed = placed if limit is None else placed[:limit]
        if placed:
            # Only the radius is read, never the stars' full records.
            radii = storage.read_star_radii([star.id for star in placed])
            for star in placed:
                star.radius_px = radii.get(star.id)
            return placed, None
        reason = None if wcs is not None or centers else wcs_reason or NO_SKY_SOLUTION_REASON
        return [], reason
    return [], None


def place_target_stars(
    storage: Any, target: Target, image_path: str | None = None, limit: int | None = None
) -> StarOverlay:
    """Place a target's catalog stars on an image, as one answer.

    Parameters
    ----------
    storage : `AbstractCatalogAccess`
        The catalog storage.
    target : `Target`
        The target.
    image_path : `str`, optional
        The image to place the stars on. By default, the target's current
        stack.
    limit : `int` or `None`, optional
        Most stars to place, at least 1. `None` places every star found.

    Returns
    -------
    overlay : `StarOverlay`
        The placed stars (see `build_overlay`) and the reason when there
        are none.

    Raises
    ------
    InvalidArgumentError
        If ``target`` is not a `Target` or ``limit`` is below 1.
    """
    from astrometricslib.foundation.arguments import check_limit
    from astrometricslib.pipelines.shared.star_catalog_queries import target_filter_id

    target_id = target_filter_id(target)
    if target_id is None:
        raise InvalidArgumentError("A star overlay needs a target.")
    check_limit(limit, 1, None)
    placed, reason = build_overlay(storage, target_id, limit, image_path)
    return StarOverlay(stars=tuple(placed), reason=reason)
