"""Purpose: Find the catalog rows that lie near a position on the sky.

Description: `SkyIndex` keeps the positions of a catalog sorted by
declination. A cone search finds the band of rows whose declination is close
enough with two binary searches, then measures the true angular distance of
only those rows. The index is three plain number arrays, so it can be saved
in the compact cache and opened without reading it all into memory.
"""

import numpy as np

ARCSECONDS_PER_DEGREE = 3600.0


class SkyIndex:
    """Positions sorted by declination, for cone searches.

    Parameters
    ----------
    ra_sorted : `numpy.ndarray`
        Right ascensions in degrees, in order of increasing declination.
    dec_sorted : `numpy.ndarray`
        Declinations in degrees, increasing.
    order : `numpy.ndarray` or `None`
        For each sorted position, the row of the catalog it came from. `None`
        when the catalog's own rows are already in this order, so the sorted
        position is the row.
    """

    def __init__(self, ra_sorted: np.ndarray, dec_sorted: np.ndarray, order: np.ndarray | None) -> None:
        """Keep the three arrays."""
        self.ra_sorted = ra_sorted
        self.dec_sorted = dec_sorted
        self.order = order

    @classmethod
    def build(cls, ra_deg: np.ndarray, dec_deg: np.ndarray) -> SkyIndex:
        """Sort positions by declination.

        Parameters
        ----------
        ra_deg : `numpy.ndarray`
            Right ascensions in degrees (J2000), one per catalog row.
        dec_deg : `numpy.ndarray`
            Declinations in degrees, one per catalog row.

        Returns
        -------
        index : `SkyIndex`
            The index. Rows with a position that is not a finite number
            are left out.
        """
        finite_rows = np.flatnonzero(np.isfinite(ra_deg) & np.isfinite(dec_deg))
        order = finite_rows[np.argsort(dec_deg[finite_rows], kind="stable")]
        return cls(
            ra_deg[order].astype(np.float64), dec_deg[order].astype(np.float64), order.astype(np.int64)
        )

    def as_arrays(self, prefix: str = "sky") -> dict[str, np.ndarray]:
        """Give the arrays to save in the cache.

        Parameters
        ----------
        prefix : `str`, optional
            Start of each array's name.

        Returns
        -------
        arrays : `dict` [`str`, `numpy.ndarray`]
            The three arrays by name.
        """
        arrays = {f"{prefix}_ra_sorted": self.ra_sorted, f"{prefix}_dec_sorted": self.dec_sorted}
        if self.order is not None:
            arrays[f"{prefix}_order"] = self.order
        return arrays

    @classmethod
    def from_arrays(cls, arrays: dict[str, np.ndarray], prefix: str = "sky") -> SkyIndex:
        """Rebuild an index from the arrays `as_arrays` gave.

        Parameters
        ----------
        arrays : `dict` [`str`, `numpy.ndarray`]
            The saved arrays.
        prefix : `str`, optional
            The prefix used when they were saved.

        Returns
        -------
        index : `SkyIndex`
            The index.
        """
        return cls(
            arrays[f"{prefix}_ra_sorted"], arrays[f"{prefix}_dec_sorted"], arrays.get(f"{prefix}_order")
        )

    def cone(self, ra_deg: float, dec_deg: float, radius_arcsec: float) -> tuple[np.ndarray, np.ndarray]:
        """Find the rows within a radius of a position.

        Parameters
        ----------
        ra_deg : `float`
            Right ascension of the center, in degrees.
        dec_deg : `float`
            Declination of the center, in degrees.
        radius_arcsec : `float`
            Search radius in arcseconds.

        Returns
        -------
        rows : `numpy.ndarray`
            Catalog row numbers, nearest first.
        separations_arcsec : `numpy.ndarray`
            The distance of each row from the center, in arcseconds.
        """
        radius_deg = radius_arcsec / ARCSECONDS_PER_DEGREE
        first = int(np.searchsorted(self.dec_sorted, dec_deg - radius_deg, side="left"))
        last = int(np.searchsorted(self.dec_sorted, dec_deg + radius_deg, side="right"))
        if last <= first:
            return np.empty(0, dtype=np.int64), np.empty(0, dtype=np.float64)
        band_ra = np.radians(np.asarray(self.ra_sorted[first:last], dtype=np.float64))
        band_dec = np.radians(np.asarray(self.dec_sorted[first:last], dtype=np.float64))
        center_ra = np.radians(ra_deg)
        center_dec = np.radians(dec_deg)
        # Haversine formula: accurate for the small angles of a cone search
        # and correct across the 0/360 degree edge of right ascension.
        half_sine_squared = (
            np.sin((band_dec - center_dec) / 2.0) ** 2
            + np.cos(band_dec) * np.cos(center_dec) * np.sin((band_ra - center_ra) / 2.0) ** 2
        )
        separations = (
            np.degrees(2.0 * np.arcsin(np.sqrt(np.clip(half_sine_squared, 0.0, 1.0)))) * ARCSECONDS_PER_DEGREE
        )
        inside = np.flatnonzero(separations <= radius_arcsec)
        nearest_first = inside[np.argsort(separations[inside], kind="stable")]
        if self.order is None:
            rows = first + nearest_first
        else:
            rows = np.asarray(self.order[first:last])[nearest_first]
        return rows.astype(np.int64), separations[nearest_first]
