"""Tests that the downloaded Gaia catalog is read before the tile cache.

Each test writes a small catalog and an empty tile cache in its own folder.
"""

from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pytest

from astrometricslib._internal.drivers import catalog_store
from astrometricslib._internal.drivers.local_catalogs import gaia_catalog
from astrometricslib._internal.drivers.sky_tiles import pixel_source_id_range

TILE, OTHER_TILE = 1234, 5678
"""A sky tile the downloaded catalog holds, and one it does not."""

RA, DEC = 40.0, 30.0


def number(tile: int, counter: int) -> int:
    """Make a Gaia source number that lies in a tile.

    Parameters
    ----------
    tile : `int`
        A level-7 tile.
    counter : `int`
        Tells the tile's stars apart.

    Returns
    -------
    source_id : `int`
        The number.
    """
    return pixel_source_id_range(7, tile)[0] + counter


def write_catalog(folder: Path, magnitudes: Sequence[float], tiles: Sequence[int] = (TILE,)) -> None:
    """Write a downloaded catalog that holds some tiles whole.

    Each tile gets one star of each magnitude. The first star of a tile is
    variable and has a color and dust values; the others have neither.

    Parameters
    ----------
    folder : `pathlib.Path`
        The catalogs folder.
    magnitudes : `~collections.abc.Sequence` [`float`]
        The G magnitudes, all under the catalog's limit.
    tiles : `~collections.abc.Sequence` [`int`], optional
        The level-7 tiles.
    """
    count = len(magnitudes)
    writer = gaia_catalog.GaiaCatalogWriter(gaia_catalog.gaia_catalog_path(folder), "a test")
    writer.plan([(f"tile {tile}", 1) for tile in tiles])
    for tile in tiles:
        first = np.arange(count) == 0
        rows = gaia_catalog.encode_stars(
            np.array([number(tile, n) for n in range(count)], dtype=np.int64),
            np.full(count, RA),
            np.full(count, DEC),
            np.array(magnitudes, dtype=float),
            np.where(first, 0.8, np.nan),
            np.where(first, 3.0, np.nan),
            np.where(first, -4.0, np.nan),
            np.where(first, 0.25, np.nan),
            np.where(first, 0.125, np.nan),
            first,
        )
        writer.store_file(f"tile {tile}", rows, [tile], 1)
    writer.close()


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the downloaded catalog and the tile cache at an empty folder.

    Returns
    -------
    folder : `pathlib.Path`
        The folder.
    """
    monkeypatch.setattr(gaia_catalog, "catalog_cache_directory", lambda: str(tmp_path))
    monkeypatch.setattr(catalog_store, "catalog_cache_directory", lambda: str(tmp_path))
    return tmp_path


def cached_row(tile: int, counter: int, magnitude: float) -> tuple:
    """Make one star as a download saves it, with no dust asked.

    Returns
    -------
    row : `tuple`
        ``(source_id, ra, dec, G, name, pmra, pmdec)``.
    """
    return (number(tile, counter), RA, DEC, magnitude, "", 1.0, 2.0)


def test_a_tile_the_catalog_holds_is_complete_to_its_limit(folder: Path) -> None:
    """With no download at all, the tile counts as complete to G = 18."""
    write_catalog(folder, [9.0, 17.9])

    assert catalog_store.tile_status(None, [TILE, OTHER_TILE]) == {TILE: 18.0, OTHER_TILE: None}
    assert catalog_store.missing_tiles(None, [TILE, OTHER_TILE], 18.0) == [OTHER_TILE]
    assert catalog_store.missing_tiles(None, [TILE], 19.0) == [TILE]


def test_without_a_catalog_nothing_changes(folder: Path) -> None:
    """A missing or damaged catalog file is read as empty."""
    assert catalog_store.tile_status(None, [TILE]) == {TILE: None}
    path = gaia_catalog.gaia_catalog_path(folder)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"not a database")

    assert catalog_store.tile_status(None, [TILE]) == {TILE: None}
    assert catalog_store.stars_in_tiles(None, [TILE], 18.0) == []


def test_bright_stars_come_from_the_catalog_and_fainter_from_the_cache(folder: Path) -> None:
    """Each star is read once: the cache adds only stars past G = 18."""
    write_catalog(folder, [9.0, 17.9999])
    # A cache that also holds the bright star, and two fainter ones.
    catalog_store.record_tile_fetch(
        None, OTHER_TILE, 19.0, [cached_row(OTHER_TILE, 0, 12.0), cached_row(OTHER_TILE, 1, 18.5)], "test"
    )
    catalog_store.record_tile_fetch(
        None, TILE, 17.0, [cached_row(TILE, 0, 9.0), cached_row(TILE, 7, 18.7)], "x"
    )

    every = catalog_store.stars_in_tiles(None, [TILE, OTHER_TILE], 19.0)
    assert sorted(int(row[0]) for row in every) == sorted([
        number(TILE, 0),
        number(TILE, 1),
        number(TILE, 7),
        number(OTHER_TILE, 0),
        number(OTHER_TILE, 1),
    ])
    assert [int(row[0]) for row in catalog_store.stars_in_tiles(None, [TILE], 17.0)] == [number(TILE, 0)]
    assert every[0][4] == f"Gaia DR3 {number(TILE, 0)}"
    places = catalog_store.star_places_in_tiles(None, [TILE, OTHER_TILE], 19.0)
    assert sorted(places["source_id"].tolist()) == sorted(int(row[0]) for row in every)
    first = places[places["source_id"] == number(TILE, 0)][0]
    assert (first["g"], first["pmra"], first["pmdec"]) == pytest.approx((9.0, 3.0, -4.0))
    assert np.isnan(places[places["source_id"] == number(TILE, 1)][0]["pmra"])


def test_stars_and_dust_are_found_by_number(folder: Path) -> None:
    """A catalog star counts as asked for its dust, also with none."""
    write_catalog(folder, [9.0, 10.0])
    catalog_store.record_tile_fetch(None, OTHER_TILE, 19.0, [cached_row(OTHER_TILE, 0, 12.0)], "test")
    wanted = [number(TILE, 0), number(TILE, 1), number(OTHER_TILE, 0)]

    assert {int(row[0]) for row in catalog_store.stars_by_source_id(None, wanted)} == set(wanted)
    assert catalog_store.dust_by_source_id(None, wanted) == {
        number(TILE, 0): (0.125, 0.25),
        number(TILE, 1): (None, None),
    }


def test_saving_the_fainter_stars_keeps_the_cache_whole_on_its_own(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tile saved as complete to G = 19 holds its bright stars too."""
    write_catalog(folder, [9.0, 17.0])
    catalog_store.record_tile_fetch(None, TILE, 19.0, [cached_row(TILE, 5, 18.5)], "test")

    empty = folder / "without"
    monkeypatch.setattr(gaia_catalog, "catalog_cache_directory", lambda: str(empty))

    assert catalog_store.tile_status(None, [TILE]) == {TILE: 19.0}
    assert len(catalog_store.stars_in_tiles(None, [TILE], 19.0)) == 3
