"""Purpose: The record that says whether one offline catalog is on the disk.

Description: `LocalCatalogStatus` is one line of the catalog status report
(`astrometrics.catalogs.get_status`). It is read-only data: a catalog that is
missing is a normal answer (``present`` is `False`), never an error.
"""

from pydantic import BaseModel, ConfigDict

__all__ = ["LocalCatalogStatus"]


class LocalCatalogStatus(BaseModel):
    """The state of one offline catalog or catalog cache.

    Parameters
    ----------
    key : `str`
        Short name: ``skiff``, ``iau``, ``vsx``, ``siril_gaia`` or
        ``gaia_tiles``.
    label : `str`
        The catalog's name, for a person to read.
    present : `bool`
        Whether the catalog is on the disk and usable. The Siril Gaia
        catalog counts as present when its file has the expected size. The
        Gaia tile cache counts as present when it holds at least one star.
    path : `str`
        Where the file is, or would be.
    file_date : `str` or `None`
        The file's modification date (``YYYY-MM-DD``), `None` if absent.
    row_count : `int` or `None`
        Records held: rows (Skiff), names (IAU), variables kept (VSX) or
        stars cached (``gaia_tiles``). `None` when the catalog is absent or
        the count is not known without reading the whole file.
    """

    model_config = ConfigDict(frozen=True)

    key: str
    label: str
    present: bool
    path: str
    file_date: str | None = None
    row_count: int | None = None
