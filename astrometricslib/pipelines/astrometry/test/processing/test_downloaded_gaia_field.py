"""Tests of naming a new field from the downloaded Gaia catalog.

No tile was ever downloaded for these fields, and no network is used.
"""

from pathlib import Path

import pytest
from astropy.table import Table
from astropy.wcs import WCS

from astrometricslib._internal.drivers.gaia_cone_driver import TileFetch
from astrometricslib._internal.drivers.test.test_catalog_store_downloaded_gaia import (
    DEC,
    OTHER_TILE,
    RA,
    TILE,
    folder,
    number,
    write_catalog,
)
from astrometricslib.pipelines.astrometry.processing.gaia_field_stars import (
    field_catalog_density,
    fill_field_tiles,
    load_field_gaia_stars,
)

__all__ = ["folder"]


def _sky_map() -> WCS:
    """Make a sky map of a 100 by 100 pixel image around the test stars.

    Returns
    -------
    wcs : `astropy.wcs.WCS`
        The map, at 4 arcseconds a pixel.
    """
    wcs = WCS(naxis=2)
    wcs.wcs.crpix = [50.0, 50.0]
    wcs.wcs.crval = [RA, DEC]
    wcs.wcs.cdelt = [-4.0 / 3600.0, 4.0 / 3600.0]
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    return wcs


def test_a_new_field_gets_its_gaia_names_offline(folder: Path) -> None:
    """To the catalog's limit the tile is complete and nothing is missing."""
    write_catalog(folder, [9.0, 17.5])

    field = load_field_gaia_stars(None, [TILE], 18.0, None)

    assert field.complete_tiles == [TILE]
    assert field.missing_tiles == field.shallow_tiles == []
    assert list(field.table["DESIGNATION"]) == [f"Gaia DR3 {number(TILE, n)}" for n in (0, 1)]
    assert list(field.table["source_id"]) == [str(number(TILE, n)) for n in (0, 1)]


def test_bright_stars_are_named_when_fainter_ones_cannot_be_had(folder: Path) -> None:
    """Asked deeper with no network, the tile is missing but not empty."""
    write_catalog(folder, [9.0, 17.5])

    field = load_field_gaia_stars(None, [TILE], 19.6, None, skipped_reason="offline")

    assert field.missing_tiles == field.shallow_tiles == [TILE]
    assert field.complete_tiles == []
    assert len(field.table) == 2
    assert field_catalog_density(field, _sky_map(), 100, 100) is not None


def test_a_tile_the_catalog_lacks_stays_empty(folder: Path) -> None:
    """It gives no stars, and no density either."""
    write_catalog(folder, [9.0])

    field = load_field_gaia_stars(None, [TILE, OTHER_TILE], 19.0, None)

    assert field.missing_tiles == [TILE, OTHER_TILE]
    assert field.shallow_tiles == [TILE]
    assert field_catalog_density(field, _sky_map(), 100, 100) is None


def test_only_the_fainter_stars_are_downloaded(folder: Path) -> None:
    """The download is asked for what lies past the catalog's limit."""
    write_catalog(folder, [9.0])
    asked: list[tuple[int, float, float]] = []

    def fetch(_level: int, tile: int, have: float, want: float) -> TileFetch:
        """Give an empty answer and keep what was asked.

        Returns
        -------
        answer : `TileFetch`
            No stars, complete to the depth wanted.
        """
        asked.append((tile, have, want))
        columns = ("source_id", "ra", "dec", "phot_g_mean_mag", "designation", "pmra", "pmdec")
        return TileFetch(Table(names=columns), want, "test", False)

    assert fill_field_tiles(None, [TILE], 18.0, fetch) == ([], [])
    assert asked == []
    assert fill_field_tiles(None, [TILE], 19.5, fetch) == ([], [])
    assert asked == [(TILE, pytest.approx(18.0), 19.5)]
    assert load_field_gaia_stars(None, [TILE], 19.5, None).complete_tiles == [TILE]
