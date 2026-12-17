"""Purpose: Tests for Gaia dust values kept in the tile cache.

Description: The tile cache (``catalog_store``) keeps each star's two Gaia
GSP-Phot dust values beside its position. These tests check that an old
version-2 cache file gains the columns without losing a star, that a tile
answer from the ESA archive is parsed with the two new columns, that a
VizieR-style row is saved as "dust not asked for", and that
`AstroqueryGaiaReddeningDriver` answers from the tile cache with no archive
query, asks the archive only for the stars the tiles lack, and saves what the
archive answers. Nothing uses the network.
"""

import sqlite3
import sys
import types
from collections.abc import Iterable
from pathlib import Path

import pytest
from astropy.table import Table

from astrometricslib._internal.drivers import catalog_store, gaia_cone_driver
from astrometricslib._internal.drivers.astroquery_gaia_reddening_driver import (
    A_G_PER_E_B_V,
    E_BP_RP_PER_E_B_V,
    AstroqueryGaiaReddeningDriver,
    CatalogStoreDustCache,
)

TILE = 1234


class _Config:
    """A stand-in for `AppConfiguration`; the cache folder does not use it."""


def _source_id(serial: int) -> int:
    """Build a Gaia source id that lies in `TILE`.

    Parameters
    ----------
    serial : `int`
        A number that makes the id unique within the tile.

    Returns
    -------
    source_id : `int`
        The id.
    """
    return (TILE << 45) + serial


@pytest.fixture
def cache_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the catalog cache folder at a temporary folder.

    Parameters
    ----------
    tmp_path : `pathlib.Path`
        The test's own folder.
    monkeypatch : `pytest.MonkeyPatch`
        Used to replace the folder lookup.

    Returns
    -------
    folder : `pathlib.Path`
        The folder that now holds ``catalog_cache.db``.
    """
    monkeypatch.setattr(catalog_store, "catalog_cache_directory", lambda: str(tmp_path))
    return tmp_path


def _star_row(serial: int, *dust: float | None) -> tuple:
    """Build a tile row, with the two dust values when given.

    Parameters
    ----------
    serial : `int`
        Makes the source id unique.
    *dust : `float` or `None`
        Either nothing or the two dust values.

    Returns
    -------
    row : `tuple`
        ``(source_id, ra, dec, g, designation, pmra, pmdec, *dust)``.
    """
    source_id = _source_id(serial)
    return (str(source_id), 10.0, 20.0, 12.0, f"Gaia DR3 {source_id}", 1.0, 2.0, *dust)


def test_a_version_two_file_gains_the_dust_columns_and_keeps_its_stars(cache_folder: Path) -> None:
    """The old tiles stay usable; their stars read as "dust not asked for"."""
    path = cache_folder / "catalog_cache.db"
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE gaia_stars (source_id INTEGER PRIMARY KEY, tile INTEGER NOT NULL, ra REAL, dec REAL, "
        "g REAL, pmra REAL, pmdec REAL)"
    )
    connection.execute(
        "CREATE TABLE gaia_tiles (tile INTEGER PRIMARY KEY, complete_to_g REAL, row_count INTEGER, "
        "service TEXT, fetched_at TEXT, last_attempt_at TEXT, last_error TEXT, "
        "attempts INTEGER NOT NULL DEFAULT 0)"
    )
    connection.execute(
        "INSERT INTO gaia_stars VALUES (?, ?, 10.0, 20.0, 12.0, 1.0, 2.0)", (_source_id(1), TILE)
    )
    connection.execute("INSERT INTO gaia_tiles (tile, complete_to_g, row_count) VALUES (?, 18.0, 1)", (TILE,))
    connection.execute("PRAGMA user_version = 2")
    connection.commit()
    connection.close()
    config = _Config()

    assert catalog_store.tile_status(config, [TILE]) == {TILE: 18.0}
    assert len(catalog_store.stars_in_tiles(config, [TILE], 99.0)) == 1
    assert catalog_store.dust_by_source_id(config, [_source_id(1)]) == {}
    assert catalog_store.summarize_catalog_coverage(config)["stars_without_dust"] == 1

    connection = sqlite3.connect(path)
    try:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(gaia_stars)")}
        version = connection.execute("PRAGMA user_version").fetchone()[0]
    finally:
        connection.close()
    assert {"ebpminrp_gspphot", "ag_gspphot", "dust_checked"} <= columns
    assert version == 3


def test_dust_is_saved_with_the_tile_and_a_row_without_dust_is_not_marked(cache_folder: Path) -> None:
    """A nine-value row records its dust; a seven-value row does not."""
    config = _Config()
    with_dust = _star_row(1, 0.2, 0.5)
    gaia_has_none = _star_row(2, None, None)
    without = _star_row(3)
    catalog_store.record_tile_fetch(
        config, TILE, 18.0, [with_dust, gaia_has_none, without], "ESA Gaia archive"
    )

    found = catalog_store.dust_by_source_id(config, [_source_id(n) for n in (1, 2, 3, 4)])

    assert found == {_source_id(1): (0.2, 0.5), _source_id(2): (None, None)}
    assert catalog_store.summarize_catalog_coverage(config)["stars_without_dust"] == 1
    assert len(catalog_store.stars_in_tiles(config, [TILE], 99.0, include_proper_motion=True)) == 3


def test_record_star_dust_fills_cached_stars_only(cache_folder: Path) -> None:
    """The archive's answer is kept for cached stars only."""
    config = _Config()
    catalog_store.record_tile_fetch(config, TILE, 18.0, [_star_row(1)], "VizieR")

    updated = catalog_store.record_star_dust(config, {_source_id(1): (0.1, None), _source_id(9): (0.3, 0.4)})

    assert updated == 1
    assert catalog_store.dust_by_source_id(config, [_source_id(1), _source_id(9)]) == {
        _source_id(1): (0.1, None)
    }


def test_the_esa_tile_answer_is_parsed_with_the_dust_columns(monkeypatch: pytest.MonkeyPatch) -> None:
    """The ESA query asks for both columns and the table keeps them."""
    sent: list[str] = []
    rows = Table({
        "source_id": ["5", "6"],
        "ra": [1.0, 2.0],
        "dec": [3.0, 4.0],
        "phot_g_mean_mag": [10.0, 11.0],
        "designation": ["Gaia DR3 5", "Gaia DR3 6"],
        "pmra": [0.1, 0.2],
        "pmdec": [0.3, 0.4],
        "ebpminrp_gspphot": [0.12, float("nan")],
        "ag_gspphot": [0.3, float("nan")],
    })

    class _Job:
        """A finished fake job."""

        def get_results(self) -> Table:
            """Return the two fake rows.

            Returns
            -------
            table : `astropy.table.Table`
                The rows.
            """
            return rows

    class _Gaia:
        """A fake archive client."""

        @staticmethod
        def launch_job(query: str, dump_to_file: bool = False) -> _Job:
            """Remember the query.

            Parameters
            ----------
            query : `str`
                The ADQL text.
            dump_to_file : `bool`
                Ignored.

            Returns
            -------
            job : `_Job`
                A finished job.
            """
            sent.append(query)
            return _Job()

    module = types.ModuleType("astroquery.gaia")
    module.Gaia = _Gaia  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "astroquery.gaia", module)

    table = gaia_cone_driver.query_gaia_tile_esa(7, 42, 0.0, 20.0, 100)

    assert "ebpminrp_gspphot, ag_gspphot" in sent[0]
    assert tuple(table.colnames) == (*gaia_cone_driver.GAIA_CONE_COLUMNS, *gaia_cone_driver.GAIA_DUST_COLUMNS)
    assert table["ebpminrp_gspphot"][0] == pytest.approx(0.12)
    assert table["ag_gspphot"][1] != table["ag_gspphot"][1]  # NaN: no value


class _Archive:
    """A fake Gaia archive that counts the queries it gets."""

    def __init__(self, values: dict[int, tuple[float, float]]) -> None:
        """Store the answers.

        Parameters
        ----------
        values : `dict` [`int`, `tuple` [`float`, `float`]]
            ``(E(BP-RP), A(G))`` by source id.
        """
        self.values = values
        self.queries: list[str] = []

    def __call__(self, adql_query: str) -> Table:
        """Answer a batch query for the ids it names.

        Parameters
        ----------
        adql_query : `str`
            The ADQL text.

        Returns
        -------
        table : `astropy.table.Table`
            One row per known id in the query.
        """
        self.queries.append(adql_query)
        ids = [int(text) for text in adql_query.split("IN (")[1].rstrip(")").split(",")]
        known = [source_id for source_id in ids if source_id in self.values]
        return Table({
            "source_id": known,
            "ebpminrp_gspphot": [self.values[source_id][0] for source_id in known],
            "ag_gspphot": [self.values[source_id][1] for source_id in known],
        })


class _MemoryTileCache:
    """A tile cache held in a dictionary, for the driver tests."""

    def __init__(self, saved: dict[int, tuple[float | None, float | None]]) -> None:
        """Store the saved dust.

        Parameters
        ----------
        saved : `dict`
            ``(ebpminrp_gspphot, ag_gspphot)`` by source id.
        """
        self.saved = dict(saved)
        self.written: dict[int, tuple[float | None, float | None]] = {}

    def read(self, gaia_source_ids: Iterable[int]) -> dict[int, tuple[float | None, float | None]]:
        """Give the saved dust of the asked stars.

        Parameters
        ----------
        gaia_source_ids : `Iterable` [`int`]
            The ids.

        Returns
        -------
        dust : `dict`
            The saved entries among them.
        """
        return {i: self.saved[i] for i in gaia_source_ids if i in self.saved}

    def write(self, dust: dict[int, tuple[float | None, float | None]]) -> None:
        """Keep the written dust.

        Parameters
        ----------
        dust : `dict`
            The dust to keep.
        """
        self.written.update(dust)
        self.saved.update(dust)


def test_stars_in_the_tile_cache_need_no_archive_query() -> None:
    """A prefetch and later lookups are answered from the tiles."""
    archive = _Archive({})
    cache = _MemoryTileCache({1: (0.1339, 0.9), 2: (None, 0.274), 3: (None, None)})
    driver = AstroqueryGaiaReddeningDriver(run_query=archive, tile_cache=cache)

    driver.prefetch_reddening([1, 2, 3])

    assert archive.queries == []
    assert driver.archive_request_count == 0
    assert driver.tile_cache_hit_count == 3
    first = driver.get_reddening(1)
    assert first is not None
    assert first.ebv == pytest.approx(0.1339 / E_BP_RP_PER_E_B_V)
    second = driver.get_reddening(2)
    assert second is not None
    assert second.ebv == pytest.approx(0.274 / A_G_PER_E_B_V)
    assert driver.get_reddening(3) is None
    assert archive.queries == []


def test_only_the_missing_stars_go_to_the_archive_and_the_answer_is_saved() -> None:
    """One batch asks for the missing star; the answer is saved."""
    archive = _Archive({7: (0.2678, 0.5)})
    cache = _MemoryTileCache({1: (0.1339, 0.9)})
    driver = AstroqueryGaiaReddeningDriver(run_query=archive, tile_cache=cache)

    driver.prefetch_reddening([1, 7, 8])

    assert len(archive.queries) == 1
    assert "1," not in archive.queries[0].split("IN (")[1] and "7, 8" in archive.queries[0]
    assert driver.archive_request_count == 1
    seven = driver.get_reddening(7)
    assert seven is not None
    assert seven.ebv == pytest.approx(0.2678 / E_BP_RP_PER_E_B_V)
    assert driver.get_reddening(8) is None
    assert cache.written == {7: (0.2678, 0.5)}


def test_a_one_star_lookup_falls_back_to_the_archive_when_the_tiles_lack_it() -> None:
    """With no prefetch, a star missing from the tiles is asked for alone."""
    seen: list[str] = []

    def one_star(adql_query: str) -> Table:
        """Answer a one-star query.

        Parameters
        ----------
        adql_query : `str`
            The ADQL text.

        Returns
        -------
        table : `astropy.table.Table`
            One row.
        """
        seen.append(adql_query)
        return Table({"source_id": [9], "ebpminrp_gspphot": [0.1339], "ag_gspphot": [0.3]})

    cache = _MemoryTileCache({})
    driver = AstroqueryGaiaReddeningDriver(run_query=one_star, tile_cache=cache)

    estimate = driver.get_reddening(9)

    assert estimate is not None
    assert estimate.ebv == pytest.approx(0.1)
    assert len(seen) == 1
    assert cache.written == {9: (0.1339, 0.3)}


def test_a_broken_tile_cache_is_a_miss_not_a_failure() -> None:
    """A disk error falls back to the archive and the run goes on."""

    class _BrokenCache(_MemoryTileCache):
        """A cache whose disk always fails."""

        def read(self, gaia_source_ids: Iterable[int]) -> dict[int, tuple[float | None, float | None]]:
            """Fail like a locked database.

            Parameters
            ----------
            gaia_source_ids : `Iterable` [`int`]
                Ignored.

            Raises
            ------
            sqlite3.OperationalError
                Always.
            """
            raise sqlite3.OperationalError("database is locked")

    archive = _Archive({4: (0.1339, 0.3)})
    driver = AstroqueryGaiaReddeningDriver(run_query=archive, tile_cache=_BrokenCache({}))

    driver.prefetch_reddening([4])

    estimate = driver.get_reddening(4)
    assert estimate is not None
    assert len(archive.queries) == 1


def test_the_real_tile_cache_serves_the_driver_end_to_end(cache_folder: Path) -> None:
    """Saved dust reaches the driver; an old star is filled in later."""
    config = _Config()
    catalog_store.record_tile_fetch(config, TILE, 18.0, [_star_row(1, 0.1339, None), _star_row(2)], "mixed")
    archive = _Archive({_source_id(2): (0.2678, 0.5)})
    driver = AstroqueryGaiaReddeningDriver(run_query=archive, tile_cache=CatalogStoreDustCache())

    driver.prefetch_reddening([_source_id(1), _source_id(2)])

    assert len(archive.queries) == 1
    assert str(_source_id(1)) not in archive.queries[0]
    later = AstroqueryGaiaReddeningDriver(run_query=_Archive({}), tile_cache=CatalogStoreDustCache())
    later.prefetch_reddening([_source_id(1), _source_id(2)])
    assert later.archive_request_count == 0
    assert later.tile_cache_hit_count == 2
    assert cache_folder.joinpath("catalog_cache.db").exists()
