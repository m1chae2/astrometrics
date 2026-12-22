"""Say which offline catalogs are on the disk.

`LocalCatalogs` is `Astrometrics.catalogs`. It reports, without downloading
or changing anything, whether each offline catalog is present, the date of
its file and how many records it holds. A missing catalog is a status, not an
error. The method is a thin wrapper of one function in
`pipelines/shared/catalog_status.py`.
"""

from pathlib import Path

from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.models.catalog_status import LocalCatalogStatus

__all__ = ["LocalCatalogs"]


class LocalCatalogs:
    """The offline catalogs and catalog caches the app reads.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings. They say where the Gaia star cache is.
    """

    def __init__(self, config: AppConfiguration) -> None:
        self._config = config

    def get_status(self, *, folder: str | Path | None = None) -> list[LocalCatalogStatus]:
        """Say which offline catalogs are present.

        Owner: astrometricslib.pipelines.shared.catalog_status.get_status

        Parameters
        ----------
        folder : `str` or `pathlib.Path`, optional
            The folder of the offline catalog files (Skiff, IAU, VSX, OpenNGC,
            Stellarium, Hipparcos and the Bright Star Catalogue). Defaults to
            the app's catalogs folder.

        Returns
        -------
        statuses : `list` [`LocalCatalogStatus`]
            One entry each for ``skiff``, ``iau``, ``vsx``, ``openngc``,
            ``openngc_addendum``, ``stellarium``, ``hipparcos``, ``bsc``,
            ``siril_gaia`` and ``gaia_tiles``, with ``present``,
            ``file_date`` and ``row_count``. A missing catalog has
            ``present`` `False`.

        Examples
        --------
        >>> statuses = astrometrics.catalogs.get_status()  # doctest: +SKIP
        """
        from astrometricslib.pipelines.shared.catalog_status import get_status

        return get_status(self._config, folder)
