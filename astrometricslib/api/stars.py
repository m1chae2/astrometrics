"""Main interface for the stars the pipelines find in the images.

`StellarCatalog` is `Astrometrics.stars`, the one door to the library's star
catalog. `get` reads one whole star, decoded once, and `query` lists short
`StarSummary` rows of the stars that match some filters: a target, a patch of
sky, a measured class, our variable and emission findings, a spectral line.
`query` reads only indexed columns, and ``query(..., limit=0).total`` counts
the matches.
`count_by_class`, `count_by_target` and `get_statistics` count the catalog.
`update` and `delete` change it, and `measure_periodicity` and
`record_periodicity` search a light curve for a period. `get` fills every part
of the star's record (``sky``, ``catalog``, ``light_curve``, ``spectra`` and
the rest); `None` or an empty list means nothing is stored. A star's best
spectrum is ``star.spectrum``.

Each method is a thin wrapper of one function in
`astrometricslib.pipelines.shared.star_catalog_queries` or
`astrometricslib.pipelines.photometry.processing.star_periodicity`.
"""

from collections.abc import Iterable
from typing import Any, Literal, overload

import astropy.units as u
from astropy.coordinates import SkyCoord

from astrometricslib._internal.drivers.catalog_access import AbstractCatalogAccess
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.models.catalog_queries import TargetStarCount
from astrometricslib.models.page import Page
from astrometricslib.models.star_catalog import (
    PeriodicitySearch,
    SpectralClassCount,
    StarCatalogStatistics,
    StarSummary,
)
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.target import Target

__all__ = ["StellarCatalog"]


class StellarCatalog:
    """The library's catalog of stars and what the analyses found about them.

    While the target catalog deals with whole pictures, this catalog tracks
    single stars over time: their brightness (photometry) and their light
    split by wavelength (spectroscopy).

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings.
    storage : `AbstractCatalogAccess`
        The database the star catalog is read from and saved to.
    """

    def __init__(self, config: AppConfiguration, storage: AbstractCatalogAccess) -> None:
        self._config = config
        self._catalog_access = storage

    @overload
    def get(
        self, star_id: str, *, include: Iterable[str] | None = None, required: Literal[True]
    ) -> StellarObject: ...

    @overload
    def get(
        self, star_id: str, *, include: Iterable[str] | None = None, required: bool = False
    ) -> StellarObject | None: ...

    def get(
        self, star_id: str, *, include: Iterable[str] | None = None, required: bool = False
    ) -> StellarObject | None:
        """Read one star by its id.

        Owner: astrometricslib.pipelines.shared.star_catalog_queries.get_star

        Parameters
        ----------
        star_id : `str`
            The star's id. Spaces, underscores and capital letters may
            differ from the stored id.
        include : `Iterable` [`str`] or `None`, optional
            Heavy parts to read too: ``"light_curves"`` reads the star's
            light curve (`StellarObject.light_curve`) with it. Without it
            the light curve loads the first time it is read, and the
            photometry summary and variability results are there.
        required : `bool`, optional
            Raise `NotFoundError` instead of returning `None` when no star
            has the id. Defaults to `False`.

        Returns
        -------
        star : `StellarObject` or `None`
            The star, or `None` if there is none and ``required`` is
            `False`.

        Notes
        -----
        Raises `InvalidArgumentError` if ``star_id`` is empty or an include
        part is unknown.

        Examples
        --------
        >>> star = astrometrics.stars.get("V0335 Cyg")  # doctest: +SKIP
        """
        from astrometricslib.pipelines.shared.star_catalog_queries import get_star

        return get_star(self._catalog_access, star_id, include=include, required=required)

    def query(
        self,
        *,
        target: Target | None = None,
        near: SkyCoord | Target | StellarObject | StarSummary | None = None,
        radius: u.Quantity | None = None,
        text: str | None = None,
        spectral_class: str | None = None,
        variable: bool | None = None,
        emission: bool | None = None,
        feature: str | None = None,
        has_photometry: bool | None = None,
        has_spectra: bool | None = None,
        magnitude_max: float | None = None,
        order_by: Literal["id", "useful"] | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> Page[StarSummary]:
        """List the stars that match every filter given, as short summaries.

        It reads only the catalog's indexed columns, so a page of thousands
        of stars takes a fraction of a second; no star record is decoded.
        Read the whole star with `get`. Single-frame detections, the point
        sources that photometry finds in one frame, are never listed. With
        no filter, every star is listed. It reads only; nothing is changed.

        Owner:

            astrometricslib.pipelines.shared.star_catalog_queries.query_star_summaries

        Parameters
        ----------
        target : `Target`, optional
            Only the stars that belong to this target. A star in two targets
            is found from both.
        near : `SkyCoord`, `Target` or star, optional
            The center of a circle on the sky: a position, or a target or
            star that has one. It uses our measurement: the circle is
            compared with the position we measured. Give ``radius`` too.
        radius : `~astropy.units.Quantity`, optional
            The circle's radius, an angle such as ``2 * u.deg``. Give
            ``near`` too.
        text : `str`, optional
            Only stars whose id or name contains this text, ignoring case.
            The name is the one the catalog or the user gave.
        spectral_class : `str`, optional
            Only stars whose class is this letter (O, B, A, F, G, K, M, C
            or W; a full type such as ``"G2V"`` uses its first letter). It
            uses our measurement: the letter of the type that our own
            highest signal-to-noise spectrum gives. The catalog's type is
            not used.
        variable : `bool`, optional
            It uses our measurement. `True` keeps the stars whose period
            search or dip search found something (a "detected" or "possible"
            verdict); `False` keeps the rest. What the catalogs say about
            variability stays on the full star (`StellarObject.catalog`).
        emission : `bool`, optional
            It uses our measurement. `True` keeps the emission-line stars:
            stars whose best spectrum shows the star's own emission lines,
            such as a Be star (its type ends in "e"). Glowing gas, such as
            a nebula, does not count. `False` keeps the rest.
        feature : `str`, optional
            It uses our measurement. Keeps the stars whose best spectrum (the
            one with the highest signal-to-noise ratio) shows this spectral
            line as "detected" or "possible", not "not_seen". The names are
            ``"H-alpha"``, ``"H-beta"``, ``"H-gamma"``, ``"H-delta"``,
            ``"Ca H&K"``, ``"Mg b"``, ``"Na D"`` and ``"G band (CH)"``;
            case is ignored.
        has_photometry : `bool`, optional
            Only stars that do (or do not) have a light curve. It uses our
            measurements.
        has_spectra : `bool`, optional
            Only stars that do (or do not) have a spectrum. It uses our
            measurements.
        magnitude_max : `float`, optional
            Only stars with a real catalog magnitude at or below this (the
            SIMBAD V or Gaia G). Stars the catalog gave no magnitude are
            dropped.
        order_by : `str`, optional
            ``"id"`` (the default) or ``"useful"`` (the target's own star
            first, the one named like the target; then stars with spectra,
            then named stars, then brightest first).
        limit : `int` or `None`, optional
            Most summaries to return. `None` (the default) returns every
            match. ``limit=0`` returns none but still counts, so
            ``query(..., limit=0).total`` is the number of matches.
        offset : `int`, optional
            How many matches to skip, for paging. Defaults to 0.

        Returns
        -------
        page : `Page` [`StarSummary`]
            The matching stars (``items``, ``total``, ``next_offset``). A
            summary has ``id``, ``name``, ``sky``, ``magnitude``,
            ``spectral_class``, ``variable``, ``emission``,
            ``has_photometry``, ``has_spectra`` and ``target_ids``.

        Notes
        -----
        Raises `InvalidArgumentError` if only one of ``near`` and ``radius``
        is given, the radius is not an angle above 0, the spectral class or
        order is unknown, ``feature`` is not one of the names above (the
        message lists them), or ``limit`` or ``offset`` is out of range.

        Examples
        --------
        >>> page = astrometrics.stars.query(emission=True)  # doctest: +SKIP
        >>> page = astrometrics.stars.query(variable=True)  # doctest: +SKIP
        >>> page = astrometrics.stars.query(feature="Mg b")  # doctest: +SKIP
        >>> page.total  # doctest: +SKIP
        """
        from astrometricslib.pipelines.shared.star_catalog_queries import (
            query_star_summaries,
            target_filter_id,
        )

        return query_star_summaries(
            self._catalog_access,
            target_id=target_filter_id(target),
            near=near,
            radius=radius,
            text=text,
            spectral_class=spectral_class,
            variable=variable,
            emission=emission,
            feature=feature,
            has_photometry=has_photometry,
            has_spectra=has_spectra,
            magnitude_max=magnitude_max,
            order_by=order_by,
            limit=limit,
            offset=offset,
        )

    def get_data_version(self) -> str:
        """Give a short text that changes whenever the star catalog does.

        Owner:
            astrometricslib.pipelines.shared.data_version_texts.get_kind_data_version

        Any write to a stored star (a new star, an update, a delete, new
        photometry) changes it, whichever program made it. A result built
        from the catalog can keep its answer while this text stays the same.
        The text is opaque: compare it with an earlier one.

        Returns
        -------
        version : `str`
            The text.
        """
        from astrometricslib.pipelines.shared.data_version_texts import get_kind_data_version

        return get_kind_data_version(self._config, "stars")

    def count_by_class(
        self, *, target: Target | None = None, include_unresolved: bool = False
    ) -> Page[SpectralClassCount]:
        """Count the stars by the spectral class our own spectra gave.

        Owner:

            astrometricslib.pipelines.shared.star_catalog_queries.count_stars_by_class

        Parameters
        ----------
        target : `Target`, optional
            Count only the stars of this target.
        include_unresolved : `bool`, optional
            Also count single-frame detections. Defaults to `False`.

        Returns
        -------
        classes : `Page` [`SpectralClassCount`]
            One entry per class present, in class order. Stars with no
            classified spectrum are not counted.
        """
        from astrometricslib.pipelines.shared.star_catalog_queries import (
            count_stars_by_class,
            target_filter_id,
        )

        return count_stars_by_class(
            self._catalog_access, target_id=target_filter_id(target), include_unresolved=include_unresolved
        )

    def count_by_target(self, *, include_unresolved: bool = False) -> Page[TargetStarCount]:
        """Count each target's stars and say what data they have.

        Owner:

            astrometricslib.pipelines.shared.star_catalog_queries.count_stars_by_target

        Parameters
        ----------
        include_unresolved : `bool`, optional
            Also count single-frame detections. Defaults to `False`.

        Returns
        -------
        counts : `Page` [`TargetStarCount`]
            One entry per target id that at least one star belongs to.
        """
        from astrometricslib.pipelines.shared.star_catalog_queries import count_stars_by_target

        return count_stars_by_target(self._catalog_access, include_unresolved=include_unresolved)

    def get_statistics(self) -> StarCatalogStatistics:
        """Count how much the catalog holds, single-frame detections included.

        Owner:

            astrometricslib.pipelines.shared.star_catalog_queries.get_star_catalog_statistics

        Returns
        -------
        statistics : `StarCatalogStatistics`
            The counts and how much of the catalog has a name, a spectral
            type and a magnitude.
        """
        from astrometricslib.pipelines.shared.star_catalog_queries import get_star_catalog_statistics

        return get_star_catalog_statistics(self._catalog_access)

    def update(self, star: StellarObject, **changes: Any) -> StellarObject:
        """Change some of a stored star's fields and save it.

        The stored record, light curve included, is what changes, so a star
        read without its light curve can be updated safely.

        Owner:

            astrometricslib.pipelines.shared.star_catalog_queries.update_star

        Parameters
        ----------
        star : `StellarObject`
            The star, as `get` or `query` gave it. It is not changed.
        **changes
            New values, by `StellarObject` field name (``target_ids``,
            not ``targetIds``). The id cannot change.

        Returns
        -------
        star : `StellarObject`
            The saved star, with its light curve.

        Notes
        -----
        Raises `InvalidArgumentError` if a name is not a star field (nothing
        is changed), and `NotFoundError` if the star is not stored.
        """
        from astrometricslib.pipelines.shared.star_catalog_queries import update_star

        return update_star(self._catalog_access, star, **changes)

    def delete(self, star: StellarObject) -> None:
        """Delete a star from the catalog.

        Owner:

            astrometricslib.pipelines.shared.star_catalog_queries.delete_star

        Parameters
        ----------
        star : `StellarObject`
            The star to delete.

        Notes
        -----
        Raises `NotFoundError` if the star is not stored.
        """
        from astrometricslib.pipelines.shared.star_catalog_queries import delete_star

        delete_star(self._catalog_access, star)

    def measure_periodicity(self, star: StellarObject) -> PeriodicitySearch:
        """Search a star's light curve for a repeating pattern, saving nothing.

        Runs the Lomb-Scargle periodogram (needs at least 5 brightness
        measurements) and the box-fitting transit search (needs at least
        8). The photometry pipeline already runs these for a target's own
        star and its brightest stars.

        Owner:

            astrometricslib.pipelines.photometry.processing.star_periodicity.measure_star_periodicity

        Parameters
        ----------
        star : `StellarObject`
            The star, with or without its light curve.

        Returns
        -------
        search : `PeriodicitySearch`
            Both results. A search that could not run is `None`, with a
            warning saying why.
        """
        from astrometricslib.pipelines.photometry.processing.star_periodicity import measure_star_periodicity

        return measure_star_periodicity(self._catalog_access, star)

    def record_periodicity(self, star: StellarObject) -> StellarObject:
        """Search a star's light curve for a repeating pattern, and save it.

        Owner:

            astrometricslib.pipelines.photometry.processing.star_periodicity.record_star_periodicity

        Parameters
        ----------
        star : `StellarObject`
            The star, with or without its light curve.

        Returns
        -------
        star : `StellarObject`
            The saved star with its new period and transit results. A star
            with too few measurements is returned as stored.

        Notes
        -----
        Raises `NotFoundError` if the star is not stored.
        """
        from astrometricslib.pipelines.photometry.processing.star_periodicity import record_star_periodicity

        return record_star_periodicity(self._catalog_access, star)
