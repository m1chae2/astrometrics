"""Purpose: Tell the screens which offline catalogs are on this computer.

Description: `build_offline_catalog_report` turns the library's catalog status
(``astrometrics.catalogs.get_status``) into the plain record the Settings
screen and the ``app_status`` tool show. A missing catalog is a status, not an
error: nothing is logged as an error and no notification is sent. The report
only adds a hint that says which setup script to run.
"""

from typing import Any

from pydantic import BaseModel

OFFLINE_CATALOG_SETUP_HINT = (
    "Run build/linux/setup_offline_catalogs.sh to download the missing catalogs "
    "(Windows: build\\windows\\setup_windows.ps1)."
)
"""What to run when an offline catalog is missing."""


class OfflineCatalogEntry(BaseModel):
    """One offline catalog and whether it is on this computer."""

    key: str
    label: str
    present: bool
    path: str
    file_date: str | None = None
    row_count: int | None = None


class OfflineCatalogReport(BaseModel):
    """Every offline catalog, plus a hint when any is missing."""

    catalogs: list[OfflineCatalogEntry]
    hint: str | None = None


def build_offline_catalog_report(statuses: list[Any]) -> OfflineCatalogReport:
    """Build the report the screens show.

    Parameters
    ----------
    statuses : `list`
        The library's catalog status records (read by field).

    Returns
    -------
    report : `OfflineCatalogReport`
        One entry per catalog. ``hint`` is set when any catalog is missing.
    """
    entries = [
        OfflineCatalogEntry(
            key=status.key,
            label=status.label,
            present=bool(status.present),
            path=status.path,
            file_date=status.file_date,
            row_count=status.row_count,
        )
        for status in statuses
    ]
    missing = any(not entry.present for entry in entries)
    return OfflineCatalogReport(catalogs=entries, hint=OFFLINE_CATALOG_SETUP_HINT if missing else None)
