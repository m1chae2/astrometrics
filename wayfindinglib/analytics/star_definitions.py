"""Purpose: Keep star widths and shapes measured in two ways apart.

Description: The science library changed how it measures the star width and
roundness of a frame (definition version 2, from Siril; version 1 was a fit of
its own, which reads narrower and rounder). A frame that was never measured
again keeps its version 1 numbers. The two cannot be compared, so every
analysis picks one version with the functions here, uses only frames of that
version, and judges them by the limits made for it.
"""

from collections import Counter
from collections.abc import Iterable, Mapping

__all__ = [
    "EARLIER_STAR_DEFINITION",
    "PRESENT_STAR_DEFINITION",
    "STAR_DEFINITIONS",
    "definition_with_enough",
    "most_used_definition",
]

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
