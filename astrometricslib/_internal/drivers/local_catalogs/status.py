"""Purpose: Say which local catalogs are on the disk, for a status line.

Description: `local_catalog_status` gives, for each of the catalogs
(Skiff, IAU star names, VSX, OpenNGC, Stellarium, Hipparcos, Bright Star
Catalogue), whether its file is present, the date of the
file and how many records it holds. It reads no catalog in full. The record
count comes from the compact cache when that is current, and from the file
itself for the small IAU list; a catalog that has no current cache yet reports
`None` for its count. Nothing is downloaded and nothing is built.
"""

import datetime
from dataclasses import dataclass
from pathlib import Path

from astrometricslib._internal.drivers.local_catalogs import (
    iau_star_names,
    openngc_objects,
    skiff_types,
    stellarium_objects,
    vsx_variables,
)
from astrometricslib._internal.drivers.local_catalogs.catalog_files import CATALOG_FILES, catalogs_folder
from astrometricslib._internal.drivers.local_catalogs.column_cache import read_column_cache


@dataclass(frozen=True)
class LocalCatalogStatus:
    """The state of one local catalog file.

    Attributes
    ----------
    key : `str`
        Short name: ``skiff``, ``iau``, ``vsx``, ``openngc``,
        ``openngc_addendum``, ``stellarium``, ``hipparcos`` or ``bsc``.
    label : `str`
        The catalog's name.
    present : `bool`
        Whether the file is on the disk.
    path : `str`
        Where the file is, or would be.
    file_date : `str` or `None`
        The file's modification date (``YYYY-MM-DD``), `None` if absent.
    row_count : `int` or `None`
        Records in the file, `None` when absent or not yet counted.
    """

    key: str
    label: str
    present: bool
    path: str
    file_date: str | None
    row_count: int | None


def _row_count(key: str, path: Path) -> int | None:
    """Count the records of one catalog without parsing it all.

    Parameters
    ----------
    key : `str`
        The catalog's short name.
    path : `pathlib.Path`
        The catalog file.

    Returns
    -------
    count : `int` or `None`
        The count, or `None` when it is not known without a long parse.
    """
    if key == "iau":
        try:
            return len(iau_star_names.parse_iau_star_names(path.read_text(encoding="utf-8")))
        except OSError, UnicodeDecodeError:
            return None
    if key in ("openngc", "openngc_addendum"):
        try:
            return len(openngc_objects.parse_openngc(path.read_text(encoding="utf-8")))
        except OSError, UnicodeDecodeError:
            return None
    if key == "stellarium":
        try:
            return stellarium_objects.count_stellarium_rows(path.read_text(encoding="utf-8"))
        except OSError, UnicodeDecodeError:
            return None
    if key in ("hipparcos", "bsc"):
        return None
    cache_format = skiff_types.CACHE_FORMAT if key == "skiff" else vsx_variables.CACHE_FORMAT
    cached = read_column_cache(path, cache_format)
    if cached is None:
        return None
    return int(cached[1]["row_count"]) if key == "skiff" else int(cached[1]["star_count"])


def local_catalog_status(folder: str | Path | None = None) -> list[LocalCatalogStatus]:
    """Report which local catalogs are present.

    Parameters
    ----------
    folder : `str` or `pathlib.Path`, optional
        The catalogs folder. Default: the app's catalogs folder.

    Returns
    -------
    statuses : `list` [`LocalCatalogStatus`]
        One entry per catalog, in the order of `CATALOG_FILES`. The Skiff
        count is rows of the file; the VSX count is the variables kept; the
        OpenNGC count is the objects of the kept types; the Stellarium count
        is every object; the Hipparcos and
        Bright Star counts are not read (`None`).
    """
    root = catalogs_folder(folder)
    statuses = []
    for catalog_file in CATALOG_FILES:
        path = root / catalog_file.relative_path
        if not path.is_file():
            statuses.append(
                LocalCatalogStatus(catalog_file.key, catalog_file.label, False, str(path), None, None)
            )
            continue
        file_date = datetime.datetime.fromtimestamp(path.stat().st_mtime).date().isoformat()
        statuses.append(
            LocalCatalogStatus(
                catalog_file.key,
                catalog_file.label,
                True,
                str(path),
                file_date,
                _row_count(catalog_file.key, path),
            )
        )
    return statuses
