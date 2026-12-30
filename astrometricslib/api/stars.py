"""Main interface for the stars the pipelines find in the images.

`StellarCatalog` is `Astrometrics.stars`, the one door to the library's star
catalog. `get` reads one whole star, decoded once, and `query` lists short
`StarSummary` rows of the stars that match some filters: a target, a patch of
sky, a measured class, our variable and emission findings, a spectral line.
`query` decodes no star record, and ``query(..., limit=0).total`` counts
the matches.
`update` and `delete` change the catalog, and `record_periodicity` searches a
light curve for a period. `get` fills every part
of the star's record (``sky``, ``catalog``, ``light_curve``, ``spectra`` and
the rest); `None` or an empty list means nothing is stored. A star's best
spectrum is ``star.spectrum``.

Each method is a thin wrapper of one function in
`astrometricslib.pipelines.shared.star_catalog_queries` or
`astrometricslib.pipelines.photometry.processing.star_periodicity`.
"""

from typing import Any, Literal

import astropy.units as u
from astropy.coordinates import SkyCoord

from astrometricslib._internal.drivers.catalog_access import AbstractCatalogAccess
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.models.delete_result import DeleteResult
from astrometricslib.models.page import Page
from astrometricslib.models.star_catalog import StarSummary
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

    def get(self, star_id: str) -> StellarObject | None:
        """Read one star by its id.

        Owner: astrometricslib.pipelines.shared.star_catalog_queries.get_star

        Parameters
        ----------
        star_id : `str`
            The star's id. Spaces, underscores and capital letters may
            differ from the stored id.

        Returns
        -------
        star : `StellarObject` or `None`
            The star, or `None` if there is none.

        Notes
        -----
        Raises `InvalidArgumentError` if ``star_id`` is empty.

        Examples
        --------
        >>> star = astrometrics.stars.get("V0335 Cyg")  # doctest: +SKIP
        """
        from astrometricslib.pipelines.shared.star_catalog_queries import get_star

        return get_star(self._catalog_access, star_id)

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

        It filters and orders on the catalog's indexed columns, so a page of
        thousands of stars takes a fraction of a second; no star record is
        decoded.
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
            summary has ``id``, ``name``, ``aliases``,
            ``gaia_source_id``, ``sky``, ``magnitude``,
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

    def delete(self, star: StellarObject, *, token: str | None = None) -> DeleteResult:
        """Delete a star with its light curve and its spectra.

        A star that has a light curve or a spectrum is not deleted at once:
        the first call lists what would go and gives a token, and the call
        with that token deletes it.

        Owner:

            astrometricslib.pipelines.shared.star_catalog_queries.delete_star

        Parameters
        ----------
        star : `StellarObject`
            The star to delete.
        token : `str`, optional
            The token of the list the first call gave.

        Returns
        -------
        result : `DeleteResult`
            ``outcome`` (``"needs_token"`` or ``"deleted"``), ``items`` (what
            would go, or went), ``token``, ``failed`` and ``job``.

        Notes
        -----
        Raises `NotFoundError` if the star is not stored, and `ConflictError`
        if the list changed since the token was given. Nothing is deleted
        then.
        """
        from astrometricslib.pipelines.shared.star_catalog_queries import delete_star

        return delete_star(self._config, self._catalog_access, star, token=token)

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
