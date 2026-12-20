"""Purpose: Open an offline catalog without letting its failure stop a run.

Description: The offline catalogs (Skiff, IAU, Hipparcos, Bright Star,
OpenNGC, VSX) only add names and comparison values. A catalog that cannot be
built or read must never stop a pipeline. `open_optional_catalog` calls a
catalog's own opening function and, when it fails, logs one warning and
answers `None`, the same answer as a catalog that is not on the disk.

It catches only the failures a catalog can really have: the library's own
errors (`AstrometricsError`), file problems (`OSError`), bad file content
(`ValueError`) and a missing package (`ImportError`). Any other exception is
a programming error and passes through, so tests still show it.
"""

import logging
from collections.abc import Callable
from pathlib import Path

from astrometricslib.foundation.errors import AstrometricsError

logger = logging.getLogger(__name__)

CATALOG_FAILURES = (AstrometricsError, OSError, ValueError, ImportError)
"""The failures that turn into a skipped catalog."""

_failed: set[tuple[str, str]] = set()
"""Catalogs that failed in this process, so a run asks each one only once."""


def open_optional_catalog[Catalog](
    label: str, opener: Callable[[str | Path | None], Catalog | None], folder: str | Path | None
) -> Catalog | None:
    """Open one offline catalog, or skip it when it fails.

    A catalog that failed is not tried again in this process, so a run with
    hundreds of stars logs one warning and does not repeat a slow build.

    Parameters
    ----------
    label : `str`
        The catalog's name, for the warning.
    opener : `~collections.abc.Callable`
        The catalog's own function, taking the catalogs folder.
    folder : `str` or `pathlib.Path` or `None`
        The catalogs folder.

    Returns
    -------
    catalog : object or `None`
        What `opener` gives, or `None` when the catalog is not on the disk or
        failed.
    """
    key = (label, str(folder))
    if key in _failed:
        return None
    try:
        return opener(folder)
    except CATALOG_FAILURES as error:
        _failed.add(key)
        logger.warning(
            "The %s catalog could not be read (%s: %s), so its names are skipped in this run.",
            label,
            type(error).__name__,
            error,
        )
        return None


def forget_failed_catalogs() -> None:
    """Forget which catalogs failed, so each is tried again."""
    _failed.clear()
