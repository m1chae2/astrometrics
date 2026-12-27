"""Purpose: Keep star widths and shapes measured in two ways apart.

Description: The science library changed how it measures the star width and
roundness of a frame (definition version 2, from Siril; version 1 was a fit of
its own, which reads narrower and rounder). A frame that was never measured
again keeps its version 1 numbers. The two cannot be compared, so every
analysis picks one version with the functions here, uses only frames of that
version, and judges them by the limits made for it.
"""

import math
from collections import Counter
from collections.abc import Iterable, Mapping

__all__ = [
    "EARLIER_STAR_DEFINITION",
    "PRESENT_STAR_DEFINITION",
    "STAR_DEFINITIONS",
    "STAR_WIDTH_ARCSEC_METRIC",
    "STAR_WIDTH_PIXELS_METRIC",
    "definition_with_enough",
    "most_used_definition",
    "with_pixel_blur",
]

STAR_WIDTH_PIXELS_METRIC = "frame.star_width_moffat_px"
STAR_WIDTH_ARCSEC_METRIC = "frame.star_width_moffat_arcsec"
"""The star width of a frame, in pixels and in arcseconds."""

PIXEL_BLUR_FWHM_SQUARED_FACTOR = 2.0 * math.log(2.0) / 3.0
"""The squared width, in pixel sides, that a square pixel adds to a star: the
blur of a square of width 1, matched to a Gaussian of the same variance. This
is a mathematical value, not a tuned one."""

PRESENT_STAR_DEFINITION = 2
"""The definition version of the star width and elongation the science library
measures now. A test compares it with the library's registry."""

EARLIER_STAR_DEFINITION = 1
"""The version whose stored rows are still read, on their own."""

STAR_DEFINITIONS = (PRESENT_STAR_DEFINITION, EARLIER_STAR_DEFINITION)
"""The versions that are read, newest first."""


def definition_with_enough(counts: Mapping[int, int], enough: int) -> int:
    """Choose the version an equipment's history is read in.

    The present version is used as soon as it has enough samples. Until then
    the earlier one keeps serving, with its own limits.

    Parameters
    ----------
    counts : `~collections.abc.Mapping` [`int`, `int`]
        How many samples each version has.
    enough : `int`
        The fewest samples the analysis needs.

    Returns
    -------
    version : `int`
        The newest version with enough samples, else the one with the most
        (the present one when no version has any).
    """
    for version in STAR_DEFINITIONS:
        if counts.get(version, 0) >= enough:
            return version
    return max(STAR_DEFINITIONS, key=lambda version: (counts.get(version, 0), version))


def most_used_definition(versions: Iterable[int | None]) -> int:
    """Choose the version most of some frames were measured in.

    Parameters
    ----------
    versions : `~collections.abc.Iterable` [`int` or `None`]
        The version of each frame, `None` for a frame with no measurement.

    Returns
    -------
    version : `int`
        The most common version; the newer one of two that are equally common.
    """
    counts = Counter(version for version in versions if version is not None)
    return max(STAR_DEFINITIONS, key=lambda version: (counts[version], version))


def with_pixel_blur(width_arcsec: float, pixel_scale_arcsec: float | None) -> float:
    """Add the pixel's blur to a star width of the earlier definition.

    That width had the blur taken out. The present width has it in.

    Parameters
    ----------
    width_arcsec : `float`
        The width.
    pixel_scale_arcsec : `float` or `None`
        The pixel scale. Without one the width is given back as it is.

    Returns
    -------
    width_arcsec : `float`
        The width with the blur in it.
    """
    if not pixel_scale_arcsec:
        return width_arcsec
    return math.sqrt(width_arcsec**2 + PIXEL_BLUR_FWHM_SQUARED_FACTOR * pixel_scale_arcsec**2)
