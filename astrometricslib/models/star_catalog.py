"""Purpose: The answers of the star catalog's lists and searches.

Description: `StellarCatalog.query` returns a `Page` of `StarSummary` rows,
read from the catalog's indexed columns, and `StellarCatalog.get` returns the
whole `StellarObject`. Its other read methods return these small, frozen
models:

- `StarSummary` from `StellarCatalog.query`: the few facts a list of stars
  needs about each star, without the star's full record.
- `PeriodicitySearch`: what the period and transit searches of
  `StellarCatalog.record_periodicity` found in one star's light curve.
- `StarOverlay` from `Visualization.get_star_overlay`: a target's stars
  placed on an image (`OverlayStar` rows, from `catalog_queries`).
"""

from functools import cached_property

import astropy.units as u
from astropy.coordinates import SkyCoord
from pydantic import BaseModel, ConfigDict, Field

from astrometricslib.models.catalog_queries import OverlayStar
from astrometricslib.models.light_curve import Periodogram, TransitCandidate

__all__ = ["PeriodicitySearch", "StarOverlay", "StarSummary"]


class StarSummary(BaseModel):
    """The few facts a list of stars needs about one star.

    It is read from the catalog's indexed columns, and the star's other names
    and Gaia number from its stored record inside the database, so no star
    record is decoded to make it. Read the whole star with
    `StellarCatalog.get`.

    Attributes
    ----------
    id : `str`
        The star's id.
    name : `str`
        The name the catalog or the user gave; empty when there is none.
    aliases : `list` [`str`]
        The star's other names, as the catalog gave them (the ``aliases`` of
        `StellarObject.catalog`); empty when there are none.
    gaia_source_id : `str` or `None`
        The number of the star's Gaia DR3 source, as text; `None` when no
        Gaia match is stored.
    ra_deg, dec_deg : `float` or `None`
        Where we measured the star (ICRS, degrees); `None` when it has no
        position. These are the cheap way to read the position of many
        stars; `sky` gives the same position as a `SkyCoord`.
    magnitude : `float` or `None`
        The catalog magnitude (V from SIMBAD, G from Gaia DR3); `None` when
        no catalog gave a real one.
    spectral_class : `str` or `None`
        The class letter (O, B, A, F, G, K, M, C or W) of the type that our
        own best spectrum gave (`StellarObject.spectrum`); `None` when no
        spectrum has a type. The catalog's type is not used.
    class_probability : `float` or `None`
        How likely it is that `spectral_class` is right (0 to 1), from the
        same best spectrum (the one with the highest signal-to-noise ratio);
        `None` when the star has no classified spectrum.
    variable : `bool`
        Whether our photometry found a period or a dip (detected or
        possible). The catalogs' word on variability is not used.
    emission : `bool`
        Whether our best spectrum shows the star's own emission lines, as a
        Be star does. Glowing gas does not count.
    has_photometry, has_spectra : `bool`
        Whether the star has a light curve, or a spectrum.
    target_ids : `list` [`str`]
        The ids of the targets the star belongs to.
    """

    model_config = ConfigDict(frozen=True)

    id: str
    name: str = ""
    aliases: list[str] = Field(default_factory=list)
    gaia_source_id: str | None = None
    ra_deg: float | None = None
    dec_deg: float | None = None
    magnitude: float | None = None
    spectral_class: str | None = None
    class_probability: float | None = None
    variable: bool = False
    emission: bool = False
    has_photometry: bool = False
    has_spectra: bool = False
    target_ids: list[str] = Field(default_factory=list)

    @cached_property
    def sky(self) -> SkyCoord | None:
        """Give the measured position as a `SkyCoord`, made on first use.

        A `SkyCoord` takes about a tenth of a millisecond to build, so a page
        of thousands of stars does not build one for each star unless the
        caller asks.

        Returns
        -------
        sky : `astropy.coordinates.SkyCoord` or `None`
            The position (ICRS), or `None` when the star has none.
        """
        if self.ra_deg is None or self.dec_deg is None:
            return None
        return SkyCoord(ra=self.ra_deg * u.deg, dec=self.dec_deg * u.deg, frame="icrs")


class PeriodicitySearch(BaseModel):
    """What the period and transit searches found in one star's light curve.

    Attributes
    ----------
    star_id : `str`
        The star that was searched.
    periodogram : `Periodogram` or `None`
        The Lomb-Scargle period search, or `None` when the light curve has
        fewer than 5 points.
    transit_candidate : `TransitCandidate` or `None`
        The box-shaped dip search, or `None` when the light curve has fewer
        than 8 points or no positive brightness.
    warnings : `tuple` [`str`, ...]
        Why a search did not run, such as too few points.
    """

    model_config = ConfigDict(frozen=True)

    star_id: str
    periodogram: Periodogram | None = None
    transit_candidate: TransitCandidate | None = None
    warnings: tuple[str, ...] = ()


class StarOverlay(BaseModel):
    """A target's catalog stars placed on an image.

    Attributes
    ----------
    stars : `tuple` [`OverlayStar`, ...]
        The placed stars, most useful first, in 1-based pixels.
    reason : `str` or `None`
        Why there are no stars when the image has no sky solution (WCS) and
        no saved pixel center fits it. Otherwise `None`.
    """

    model_config = ConfigDict(frozen=True)

    stars: tuple[OverlayStar, ...] = ()
    reason: str | None = None
