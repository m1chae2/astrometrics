"""Purpose: Say which offline catalogs and catalog caches are on the disk.

Description: `get_status` builds the list behind
`astrometrics.catalogs.get_status`. It reports the three local catalogs
(Skiff, IAU star names and VSX), the Gaia star catalog that Siril's plate
solver reads, and the Gaia stars the app has already cached. It only reads
file sizes, dates and counts: it never downloads, never builds a catalog and
never reads a large file in full (the Siril catalog is not checksummed here).
A missing catalog is reported as not present, not raised.
"""

import datetime
import os
from pathlib import Path

from astrometricslib._internal.drivers.catalog_store import summarize_catalog_coverage
from astrometricslib._internal.drivers.local_catalogs.status import local_catalog_status
from astrometricslib._internal.drivers.siril.core.catalog_setup import GAIA_ASTROMETRY_CATALOG
from astrometricslib._internal.drivers.siril.core.program import find_local_gaia_catalog
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.models.catalog_status import LocalCatalogStatus

__all__ = ["get_status"]


def _file_date(path: str) -> str | None:
    """Give a file's modification date.

    Parameters
    ----------
    path : `str`
        The file.

    Returns
    -------
    file_date : `str` or `None`
        ``YYYY-MM-DD``, or `None` when the file cannot be read.
    """
    try:
        return datetime.datetime.fromtimestamp(os.path.getmtime(path)).date().isoformat()
    except OSError:
        return None


def _siril_gaia_status() -> LocalCatalogStatus:
    """Report the Gaia catalog Siril's plate solver reads.

    Returns
    -------
    status : `LocalCatalogStatus`
        Present when a file is found with the pinned size. The checksum is
        not computed because it needs a read of the whole 1.5 GB file.
    """
    path = find_local_gaia_catalog()
    label = "Gaia astrometry catalog for Siril"
    if path is None:
        return LocalCatalogStatus(key="siril_gaia", label=label, present=False, path="")
    size_matches = os.path.getsize(path) == GAIA_ASTROMETRY_CATALOG.size_bytes
    return LocalCatalogStatus(
        key="siril_gaia",
        label=label,
        present=size_matches,
        path=path,
        file_date=_file_date(path) if size_matches else None,
    )


def _gaia_tiles_status(config: AppConfiguration) -> LocalCatalogStatus:
    """Report the Gaia stars the app has cached on the disk.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings, which say where the cache file is.

    Returns
    -------
    status : `LocalCatalogStatus`
        Present when the cache holds at least one star; ``row_count`` is
        the number of stars cached.
    """
    coverage = summarize_catalog_coverage(config)
    star_count = int(coverage["source_count"])
    return LocalCatalogStatus(
        key="gaia_tiles",
        label="Gaia stars cached by the app",
        present=star_count > 0,
        path=str(coverage["cache_path"]),
        file_date=_file_date(str(coverage["cache_path"])) if coverage["exists"] else None,
        row_count=star_count if star_count > 0 else None,
    )


def get_status(config: AppConfiguration, folder: str | Path | None = None) -> list[LocalCatalogStatus]:
    """List which offline catalogs are present.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings, for the Gaia star cache.
    folder : `str` or `pathlib.Path`, optional
        The folder of the Skiff, IAU and VSX catalogs. Default: the app's
        catalogs folder.

    Returns
    -------
    statuses : `list` [`LocalCatalogStatus`]
        Skiff, IAU, VSX, the Siril Gaia catalog, then the Gaia star cache.
    """
    statuses = [
        LocalCatalogStatus(
            key=entry.key,
            label=entry.label,
            present=entry.present,
            path=entry.path,
            file_date=entry.file_date,
            row_count=entry.row_count,
        )
        for entry in local_catalog_status(folder)
    ]
    statuses.append(_siril_gaia_status())
    statuses.append(_gaia_tiles_status(config))
    return statuses
