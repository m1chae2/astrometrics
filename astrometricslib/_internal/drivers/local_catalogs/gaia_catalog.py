"""Purpose: Keep and read the local Gaia DR3 star catalog, one compact file.

Description: The catalog is one SQLite file, ``gaia/gaia_dr3.db`` in the
app's catalogs folder. It holds every Gaia DR3 star brighter than G = 18 and
north of declination -45 degrees. `gaia_download` fills it from STScI's
public copy of Gaia. This module is the only one that opens the file.
`catalog_store` puts its stars in front of the stars stored from online
downloads, so the pipelines read it first.

`find_local_gaia_stars` gives the stars of a circle of sky. It is public,
as ``astrometricslib.drivers.find_local_gaia_stars``.

The key of a star is its Gaia ``source_id``. Gaia builds that number from the
star's place on the sky (see `sky_tiles`), so all stars of one sky tile have
numbers in one unbroken range, and no other index is needed. To keep the file
small, each value is stored as a whole number in a fine unit:

- ``ra_e7`` is (right ascension - 180 degrees) in units of 1e-7 degrees, and
  ``dec_e7`` the declination in the same unit (0.36 milliarcseconds).
- ``g_milli``, ``bp_rp_milli``, ``ag_milli`` and ``ebpminrp_milli`` are
  magnitudes times 1000.
- ``pmra_centi`` and ``pmdec_centi`` are proper motions in units of 0.01
  milliarcseconds a year (``pmra`` includes the cos(declination) factor, as
  in Gaia).
- ``variable`` is 1 when Gaia lists the star as variable, and empty when not.

Positions are in the ICRS frame at the Gaia DR3 epoch, 2016.0.

The file is filled one source file at a time, each in one transaction that
also writes the list of sky tiles that are now complete. A reader takes a
tile's stars only when the tile is in that list, so a catalog that is only
partly downloaded can already be used. A tile is found by its stars' numbers,
and a few stars at a tile's edge have a number that belongs to the next tile,
so a complete tile next to a source file that is not downloaded yet may lack
one or two of them.

Reading a catalog that is missing or damaged gives no stars and no error: the
caller then asks what it asked before.
"""

import logging
import math
import sqlite3
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np
from astropy.coordinates import angular_separation

from astrometricslib._internal.drivers.sky_tiles import pixel_source_id_range, tiles_for_cone
from astrometricslib.foundation.paths import catalog_cache_directory

logger = logging.getLogger(__name__)

CATALOG_RELATIVE_PATH = "gaia/gaia_dr3.db"
"""Where the catalog sits inside the catalogs folder."""

MAGNITUDE_LIMIT = 18.0
"""The catalog holds the stars brighter than this Gaia G magnitude."""

MINIMUM_DECLINATION_DEG = -45.0
"""The catalog is complete north of this declination, in degrees."""

REFERENCE_EPOCH = 2016.0
"""The date of the stored positions, as a year (Gaia DR3)."""

COMPLETE_TILE_LEVEL = 7
"""The HEALPix level of the tiles that are marked complete (0.46 degrees)."""

FORMAT_VERSION = 1
"""Raised when the stored columns or their units change."""

POSITION_SCALE = 1e7
MAGNITUDE_SCALE = 1000.0
PROPER_MOTION_SCALE = 100.0

_CREATE_TABLES = (
    "CREATE TABLE IF NOT EXISTS stars ("
    " source_id INTEGER PRIMARY KEY,"
    " ra_e7 INTEGER NOT NULL,"
    " dec_e7 INTEGER NOT NULL,"
    " g_milli INTEGER NOT NULL,"
    " bp_rp_milli INTEGER,"
    " pmra_centi INTEGER,"
    " pmdec_centi INTEGER,"
    " ag_milli INTEGER,"
    " ebpminrp_milli INTEGER,"
    " variable INTEGER)",
    "CREATE TABLE IF NOT EXISTS source_files ("
    " name TEXT PRIMARY KEY,"
    " size_bytes INTEGER NOT NULL,"
    " completed_utc TEXT,"
    " stars INTEGER,"
    " fetched_bytes INTEGER)",
    "CREATE TABLE IF NOT EXISTS complete_tiles (tile INTEGER PRIMARY KEY)",
    "CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
)

_INSERT_STAR = "INSERT OR REPLACE INTO stars VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"

# The stored whole numbers back in degrees, magnitudes and mas a year. An
# empty value stays empty.
_SELECT_STARS = (
    "SELECT source_id, ra_e7 / 1e7 + 180.0, dec_e7 / 1e7, g_milli / 1e3, bp_rp_milli / 1e3,"
    " pmra_centi / 100.0, pmdec_centi / 100.0, ag_milli / 1e3, ebpminrp_milli / 1e3,"
    " variable IS NOT NULL FROM stars WHERE "
)

# The same values that place a star and its motion, for a whole field.
_SELECT_PLACES = (
    "SELECT source_id, ra_e7 / 1e7 + 180.0, dec_e7 / 1e7, g_milli / 1e3, pmra_centi / 100.0,"
    " pmdec_centi / 100.0 FROM stars WHERE "
)

PLACE_COLUMNS = np.dtype([
    ("source_id", np.int64),
    ("ra", float),
    ("dec", float),
    ("g", float),
    ("pmra", float),
    ("pmdec", float),
])
"""The columns of `star_places_in_tiles`; an unknown motion is NaN."""

# Only where a star is and how bright, for `find_local_gaia_stars`. A dense
# field holds over 100,000 stars, and leaving out the motions reads them
# about a fifth faster (measured on 2026-12-31).
_SELECT_POSITIONS = "SELECT source_id, ra_e7 / 1e7 + 180.0, dec_e7 / 1e7, g_milli / 1e3 FROM stars WHERE "

_POSITION_COLUMNS = np.dtype([("source_id", np.int64), ("ra", float), ("dec", float), ("g", float)])

# How many tiles `find_local_gaia_stars` reads before it cuts to the brightest
# stars wanted. Once it has enough, the later tiles are asked only for stars
# at least as bright as the faintest kept one, so far fewer rows are read out
# of a crowded field. Measured on 2026-12-31 on a 1.3 degree circle in Baade's
# Window to G = 16, keeping 20,001 stars: 0.8 s read all at once, 0.4 s in
# groups of 8.
_TILES_PER_CUT = 8

_IN_RANGE = "source_id >= ? AND source_id < ? AND g_milli < ?"

# The most values put into one SQL statement (SQLite allows 999).
_SQL_CHUNK = 500


class CatalogStar(NamedTuple):
    """One star of the local catalog.

    Attributes
    ----------
    source_id : `int`
        The Gaia DR3 source number.
    ra, dec : `float`
        ICRS position at epoch 2016.0, in degrees.
    g : `float`
        Gaia G magnitude.
    bp_rp : `float` or `None`
        Gaia BP - RP color, in magnitudes.
    pmra, pmdec : `float` or `None`
        Proper motion, in milliarcseconds a year (``pmra`` includes
        cos(declination)).
    ag : `float` or `None`
        Gaia's estimate of the dust's dimming in G (``ag_gspphot``).
    ebpminrp : `float` or `None`
        Gaia's estimate of the dust's reddening (``ebpminrp_gspphot``).
    variable : `int`
        1 when Gaia lists the star as variable, else 0.
    """

    source_id: int
    ra: float
    dec: float
    g: float
    bp_rp: float | None
    pmra: float | None
    pmdec: float | None
    ag: float | None
    ebpminrp: float | None
    variable: int


@dataclass(frozen=True)
class CatalogState:
    """How far the download of the catalog has come.

    Attributes
    ----------
    path : `pathlib.Path`
        The catalog file.
    files_done, files_total : `int`
        Source files stored, and source files the whole catalog needs.
    stars : `int`
        Stars stored.
    stored_bytes : `int`
        Size of the catalog on the disk.
    fetched_bytes : `int`
        Bytes downloaded to build it.
    source_bytes_done, source_bytes_total : `int`
        Sizes of the source files stored and of all of them.
    """

    path: Path
    files_done: int
    files_total: int
    stars: int
    stored_bytes: int
    fetched_bytes: int
    source_bytes_done: int
    source_bytes_total: int

    @property
    def complete(self) -> bool:
        """Whether every source file is stored."""
        return self.files_total > 0 and self.files_done == self.files_total


def gaia_catalog_path(folder: str | Path | None = None) -> Path:
    """Give the path of the catalog file.

    Parameters
    ----------
    folder : `str` or `pathlib.Path`, optional
        The catalogs folder. Default: the app's catalogs folder.

    Returns
    -------
    path : `pathlib.Path`
        Where the file is or will be.
    """
    return Path(folder or catalog_cache_directory()) / CATALOG_RELATIVE_PATH


def _stored_bytes(path: Path) -> int:
    """Add up the sizes of the catalog file and its journal.

    Parameters
    ----------
    path : `pathlib.Path`
        The catalog file.

    Returns
    -------
    size : `int`
        The bytes on the disk.
    """
    return sum(
        candidate.stat().st_size
        for candidate in (path, path.with_name(path.name + "-wal"))
        if candidate.exists()
    )


def _scaled_or_none(values: np.ndarray, scale: float) -> list[int | None]:
    """Turn decimal values into whole numbers, leaving unknown ones empty.

    Parameters
    ----------
    values : `numpy.ndarray`
        The values, with NaN where a value is unknown.
    scale : `float`
        How many stored units make one unit of the value.

    Returns
    -------
    scaled : `list` [`int` or `None`]
        One entry per value.
    """
    known = ~np.isnan(values)
    scaled = np.full(len(values), None, dtype=object)
    scaled[known] = np.rint(values[known] * scale).astype(np.int64).tolist()
    return scaled.tolist()


def encode_stars(
    source_id: np.ndarray,
    ra: np.ndarray,
    dec: np.ndarray,
    g: np.ndarray,
    bp_rp: np.ndarray,
    pmra: np.ndarray,
    pmdec: np.ndarray,
    ag: np.ndarray,
    ebpminrp: np.ndarray,
    variable: np.ndarray,
) -> list[tuple]:
    """Turn columns of Gaia values into the rows the file stores.

    Parameters
    ----------
    source_id : `numpy.ndarray`
        Gaia DR3 source numbers.
    ra, dec : `numpy.ndarray`
        ICRS positions at epoch 2016.0, in degrees.
    g : `numpy.ndarray`
        Gaia G magnitudes (never unknown here).
    bp_rp, ag, ebpminrp : `numpy.ndarray`
        Color, extinction and reddening in magnitudes; NaN when unknown.
    pmra, pmdec : `numpy.ndarray`
        Proper motions in milliarcseconds a year; NaN when unknown.
    variable : `numpy.ndarray`
        True for a star Gaia lists as variable.

    Returns
    -------
    rows : `list` [`tuple`]
        One row per star, in the order of the ``stars`` table.
    """
    return list(
        zip(
            source_id.tolist(),
            np.rint((ra - 180.0) * POSITION_SCALE).astype(np.int64).tolist(),
            np.rint(dec * POSITION_SCALE).astype(np.int64).tolist(),
            np.rint(g.astype(float) * MAGNITUDE_SCALE).astype(np.int64).tolist(),
            _scaled_or_none(bp_rp.astype(float), MAGNITUDE_SCALE),
            _scaled_or_none(pmra.astype(float), PROPER_MOTION_SCALE),
            _scaled_or_none(pmdec.astype(float), PROPER_MOTION_SCALE),
            _scaled_or_none(ag.astype(float), MAGNITUDE_SCALE),
            _scaled_or_none(ebpminrp.astype(float), MAGNITUDE_SCALE),
            np.where(variable.astype(bool), 1, None).tolist(),
            strict=True,
        )
    )


class GaiaCatalogWriter:
    """Fill the catalog file, one source file at a time.

    Parameters
    ----------
    path : `pathlib.Path`
        The catalog file. It and its folder are made when missing.
    source : `str`
        The address the stars come from, kept in the file's notes.

    Raises
    ------
    ValueError
        If the file was made with another magnitude limit, declination limit
        or format.
    """

    def __init__(self, path: Path, source: str) -> None:
        """Open the file, make the tables and check its notes."""
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._connection = sqlite3.connect(path, timeout=60.0)
        # Write-ahead logging lets the app read while this writes. A full
        # sync means a finished file survives a power cut.
        self._connection.execute("PRAGMA journal_mode=WAL")
        self._connection.execute("PRAGMA synchronous=FULL")
        with self._connection:
            for statement in _CREATE_TABLES:
                self._connection.execute(statement)
            self._write_notes(source)

    def _write_notes(self, source: str) -> None:
        """Write the notes of a new file, or check those of an old one.

        Parameters
        ----------
        source : `str`
            The address the stars come from.

        Raises
        ------
        ValueError
            If the file was made with other limits or another format.
        """
        fixed = {
            "format_version": str(FORMAT_VERSION),
            "magnitude_limit": str(MAGNITUDE_LIMIT),
            "minimum_declination_deg": str(MINIMUM_DECLINATION_DEG),
        }
        stored = dict(self._connection.execute("SELECT key, value FROM metadata"))
        if stored:
            for key, value in fixed.items():
                if stored.get(key) != value:
                    raise ValueError(
                        f"{self.path} was made with {key} = {stored.get(key)}, not {value}. "
                        "Delete the file to download it again."
                    )
            return
        notes = {
            **fixed,
            "release": "Gaia DR3 (gaia_source)",
            "source": source,
            "accessed_utc": datetime.now(UTC).strftime("%Y-%m-%d"),
            "license": "CC BY-NC 3.0 IGO (https://www.cosmos.esa.int/web/gaia-users/license)",
            "credit": "ESA/Gaia/DPAC; copy published by STScI (MAST)",
            "reference_epoch": str(REFERENCE_EPOCH),
            "coordinates": (
                "ICRS at the reference epoch. ra_e7 = (ra - 180 deg) * 1e7, dec_e7 = dec * 1e7. "
                "Proper motions in 0.01 mas/yr; pmra includes cos(dec). Magnitudes times 1000."
            ),
        }
        self._connection.executemany("INSERT INTO metadata VALUES (?, ?)", notes.items())

    def plan(self, files: Sequence[tuple[str, int]]) -> None:
        """Record the source files the whole catalog needs.

        Parameters
        ----------
        files : `~collections.abc.Sequence` [`tuple` [`str`, `int`]]
            Each file's name and size in bytes.
        """
        with self._connection:
            self._connection.executemany(
                "INSERT OR IGNORE INTO source_files (name, size_bytes) VALUES (?, ?)", files
            )

    def planned_files(self) -> list[tuple[str, int, bool]]:
        """List the source files of the plan.

        Returns
        -------
        files : `list` [`tuple` [`str`, `int`, `bool`]]
            Each file's name, size in bytes and whether it is stored. Empty
            when no plan was made yet.
        """
        rows = self._connection.execute(
            "SELECT name, size_bytes, completed_utc IS NOT NULL FROM source_files"
        )
        return [(name, size, bool(done)) for name, size, done in rows]

    def store_file(
        self, name: str, rows: Sequence[tuple], complete_tiles: Sequence[int], fetched_bytes: int
    ) -> None:
        """Store one source file's stars and mark it done, all at once.

        Parameters
        ----------
        name : `str`
            The source file, as in the plan.
        rows : `~collections.abc.Sequence` [`tuple`]
            Its stars (see `encode_stars`).
        complete_tiles : `~collections.abc.Sequence` [`int`]
            The sky tiles at `COMPLETE_TILE_LEVEL` that are complete once
            these stars are in.
        fetched_bytes : `int`
            Bytes downloaded for the file.
        """
        with self._connection:
            self._connection.executemany(_INSERT_STAR, rows)
            self._connection.executemany(
                "INSERT OR IGNORE INTO complete_tiles VALUES (?)", ((tile,) for tile in complete_tiles)
            )
            self._connection.execute(
                "UPDATE source_files SET completed_utc = ?, stars = ?, fetched_bytes = ? WHERE name = ?",
                (datetime.now(UTC).isoformat(timespec="seconds"), len(rows), fetched_bytes, name),
            )

    def state(self) -> CatalogState:
        """Say how far the download has come.

        Returns
        -------
        state : `CatalogState`
            The counts.
        """
        return _state_of(self._connection, self.path)

    def close(self) -> None:
        """Close the file."""
        self._connection.close()


def _state_of(connection: Any, path: Path) -> CatalogState:
    """Count what a catalog file holds.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        The open file.
    path : `pathlib.Path`
        Where it is.

    Returns
    -------
    state : `CatalogState`
        The counts.
    """
    files_total, source_total = connection.execute(
        "SELECT COUNT(*), COALESCE(SUM(size_bytes), 0) FROM source_files"
    ).fetchone()
    files_done, stars, fetched, source_done = connection.execute(
        "SELECT COUNT(*), COALESCE(SUM(stars), 0), COALESCE(SUM(fetched_bytes), 0),"
        " COALESCE(SUM(size_bytes), 0) FROM source_files WHERE completed_utc IS NOT NULL"
    ).fetchone()
    return CatalogState(
        path=path,
        files_done=files_done,
        files_total=files_total,
        stars=stars,
        stored_bytes=_stored_bytes(path),
        fetched_bytes=fetched,
        source_bytes_done=source_done,
        source_bytes_total=source_total,
    )


def read_catalog_state(folder: str | Path | None = None) -> CatalogState | None:
    """Say how far the download has come, changing nothing.

    Parameters
    ----------
    folder : `str` or `pathlib.Path`, optional
        The catalogs folder. Default: the app's catalogs folder.

    Returns
    -------
    state : `CatalogState` or `None`
        The counts, or `None` when there is no catalog file that can be read.
    """
    path = gaia_catalog_path(folder)
    if not path.is_file():
        return None
    try:
        connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=30.0)
        try:
            return _state_of(connection, path)
        finally:
            connection.close()
    except sqlite3.Error:
        return None


def _read[T](folder: str | Path | None, ask: Callable[[sqlite3.Connection], T], nothing: T) -> T:
    """Ask the catalog file a question, if there is a file to ask.

    Parameters
    ----------
    folder : `str`, `pathlib.Path` or `None`
        The catalogs folder. `None` for the app's catalogs folder.
    ask : `~collections.abc.Callable`
        Reads from the open file.
    nothing : `object`
        What to give when there is no file, or it cannot be read.

    Returns
    -------
    answer : `object`
        What `ask` gave, or `nothing`.
    """
    path = gaia_catalog_path(folder)
    if not path.is_file():
        return nothing
    try:
        # Read only: a reader must never stop or change a running download.
        connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=30.0)
        try:
            return ask(connection)
        finally:
            connection.close()
    except sqlite3.Error as error:
        logger.warning("The local Gaia catalog at %s could not be read: %s", path, error)
        return nothing


def complete_tiles(tiles: Iterable[int], level: int, folder: str | Path | None = None) -> set[int]:
    """Say which sky tiles the catalog holds whole.

    Parameters
    ----------
    tiles : `~collections.abc.Iterable` [`int`]
        HEALPix tile numbers (nested).
    level : `int`
        Their HEALPix level.
    folder : `str` or `pathlib.Path`, optional
        The catalogs folder. Default: the app's catalogs folder.

    Returns
    -------
    complete : `set` [`int`]
        The tiles whose every star brighter than `MAGNITUDE_LIMIT` is stored.
        Empty when there is no catalog.
    """
    wanted = [int(tile) for tile in tiles]
    return _read(folder, lambda connection: _whole_tiles(connection, wanted, level), set())


def _whole_tiles(connection: sqlite3.Connection, tiles: list[int], level: int) -> set[int]:
    """Say which tiles an open catalog holds whole (see `complete_tiles`).

    Parameters
    ----------
    connection : `sqlite3.Connection`
        The open catalog.
    tiles : `list` [`int`]
        HEALPix tile numbers (nested).
    level : `int`
        Their HEALPix level.

    Returns
    -------
    complete : `set` [`int`]
        The whole ones.
    """
    # A finer tile is whole when the stored tile holding it is; a coarser
    # one when all the stored tiles inside it are.
    finer = 2 * max(0, level - COMPLETE_TILE_LEVEL)
    coarser = 2 * max(0, COMPLETE_TILE_LEVEL - level)
    if coarser:
        query = "SELECT COUNT(*) FROM complete_tiles WHERE tile >= ? AND tile < ?"
        return {
            tile
            for tile in tiles
            if connection.execute(query, (tile << coarser, (tile + 1) << coarser)).fetchone()[0]
            == 1 << coarser
        }
    holders = sorted({tile >> finer for tile in tiles})
    stored: set[int] = set()
    for start in range(0, len(holders), _SQL_CHUNK):
        chunk = holders[start : start + _SQL_CHUNK]
        marks = ",".join("?" * len(chunk))
        query = f"SELECT tile FROM complete_tiles WHERE tile IN ({marks})"  # ruff: ignore[suspicious-sql-string-construction]
        stored.update(row[0] for row in connection.execute(query, chunk))
    return {tile for tile in tiles if tile >> finer in stored}


def stars_in_tiles(
    tiles: Iterable[int], level: int, g_max: float, folder: str | Path | None = None
) -> list[CatalogStar]:
    """Read the stored stars of some sky tiles.

    This says nothing about whether a tile is whole; ask `complete_tiles`.

    Parameters
    ----------
    tiles : `~collections.abc.Iterable` [`int`]
        HEALPix tile numbers (nested).
    level : `int`
        Their HEALPix level.
    g_max : `float`
        Only stars brighter than this Gaia G magnitude.
    folder : `str` or `pathlib.Path`, optional
        The catalogs folder. Default: the app's catalogs folder.

    Returns
    -------
    stars : `list` [`CatalogStar`]
        The stars, tile by tile in the order given.
    """
    wanted = [int(tile) for tile in tiles]

    def ask(connection: sqlite3.Connection) -> list[CatalogStar]:
        """Read the tiles' rows.

        Returns
        -------
        stars : `list` [`CatalogStar`]
            The stars.
        """
        return list(map(CatalogStar._make, _rows_of_tiles(connection, _SELECT_STARS, wanted, level, g_max)))

    return _read(folder, ask, [])


def star_places_in_tiles(
    tiles: Iterable[int], level: int, g_max: float, folder: str | Path | None = None
) -> np.ndarray:
    """Read the places and motions of the stored stars of some sky tiles.

    This is `stars_in_tiles` for a whole field: the stars come as columns, so
    that a wide field with many thousands of stars is read quickly.

    Parameters
    ----------
    tiles : `~collections.abc.Iterable` [`int`]
        HEALPix tile numbers (nested).
    level : `int`
        Their HEALPix level.
    g_max : `float`
        Only stars brighter than this Gaia G magnitude.
    folder : `str` or `pathlib.Path`, optional
        The catalogs folder. Default: the app's catalogs folder.

    Returns
    -------
    stars : `numpy.ndarray`
        One record per star with the fields of `PLACE_COLUMNS`.
    """
    wanted = [int(tile) for tile in tiles]

    def ask(connection: sqlite3.Connection) -> np.ndarray:
        """Read the tiles' rows.

        Returns
        -------
        stars : `numpy.ndarray`
            The stars.
        """
        rows = _rows_of_tiles(connection, _SELECT_PLACES, wanted, level, g_max)
        return np.fromiter(rows, dtype=PLACE_COLUMNS)

    return _read(folder, ask, np.empty(0, dtype=PLACE_COLUMNS))


def _rows_of_tiles(
    connection: sqlite3.Connection, select: str, tiles: list[int], level: int, g_max: float
) -> Iterator[tuple]:
    """Give the rows of some tiles, one range of source numbers at a time.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        The open catalog.
    select : `str`
        The start of the query, up to ``WHERE``.
    tiles : `list` [`int`]
        The tiles.
    level : `int`
        Their HEALPix level.
    g_max : `float`
        Only stars brighter than this Gaia G magnitude.

    Yields
    ------
    row : `tuple`
        One star.
    """
    # A limit at or beyond the catalog's keeps every star it holds, also one
    # whose magnitude was rounded up to the limit.
    faintest = g_max * MAGNITUDE_SCALE if g_max < MAGNITUDE_LIMIT else 2.0 * MAGNITUDE_LIMIT * MAGNITUDE_SCALE
    for tile in tiles:
        low, high = pixel_source_id_range(level, tile)
        yield from connection.execute(select + _IN_RANGE, (low, high, faintest))


def find_local_gaia_stars(
    ra_deg: float,
    dec_deg: float,
    radius_deg: float,
    magnitude_limit: float,
    maximum_stars: int | None = None,
) -> list[tuple[int, float, float, float]] | None:
    """Find the stars of a circle of sky in the Gaia catalog on this computer.

    This reads the Gaia DR3 catalog that was downloaded to this computer. It
    never goes online. The catalog holds the stars brighter than G = 18 and
    north of declination -45 degrees. A `magnitude_limit` fainter than 18
    therefore gives the stars to 18 only.

    The time and memory it takes grow with the area of the circle. It is
    meant for fields of a few degrees: a circle of 2 degrees in the Milky Way
    holds over 100,000 stars.

    Parameters
    ----------
    ra_deg, dec_deg : `float`
        The center of the circle: right ascension and declination in degrees
        (ICRS).
    radius_deg : `float`
        The radius of the circle, in degrees.
    magnitude_limit : `float`
        Only stars brighter than or as bright as this Gaia G magnitude.
    maximum_stars : `int`, optional
        Give at most this many stars, keeping the brightest. `None` gives
        them all.

    Returns
    -------
    stars : `list` [`tuple`] or `None`
        One ``(source_id, ra, dec, g_magnitude)`` tuple per star, brightest
        first: the Gaia DR3 source number, and the position at epoch 2016.0
        in degrees. `None` when the catalog is not on this computer or does
        not cover the whole circle, so the caller can ask elsewhere. An empty
        list means the circle is covered and holds no such star.
    """
    tiles = tiles_for_cone(ra_deg, dec_deg, radius_deg, COMPLETE_TILE_LEVEL)
    # `_rows_of_tiles` keeps the stars brighter than its limit. Half a stored
    # unit more keeps a star that is exactly at the limit asked for.
    faintest_g = (math.floor(magnitude_limit * MAGNITUDE_SCALE + 1e-6) + 0.5) / MAGNITUDE_SCALE

    center = (math.radians(ra_deg), math.radians(dec_deg))

    def ask(connection: sqlite3.Connection) -> np.ndarray | None:
        """Read the circle's stars, if every tile under it is whole.

        Returns
        -------
        stars : `numpy.ndarray` or `None`
            The stars, brightest first, or `None` when a tile is not whole.
        """
        if len(_whole_tiles(connection, tiles, COMPLETE_TILE_LEVEL)) < len(tiles):
            return None
        found = np.empty(0, dtype=_POSITION_COLUMNS)
        g_max = faintest_g
        for start in range(0, len(tiles), _TILES_PER_CUT):
            group = tiles[start : start + _TILES_PER_CUT]
            rows = _rows_of_tiles(connection, _SELECT_POSITIONS, group, COMPLETE_TILE_LEVEL, g_max)
            stars = np.fromiter(rows, dtype=_POSITION_COLUMNS)
            # A tile sticks out past the circle: keep the stars truly inside.
            separation = angular_separation(*center, np.radians(stars["ra"]), np.radians(stars["dec"]))
            found = np.concatenate([found, stars[separation <= math.radians(radius_deg)]])
            found = found[np.argsort(found["g"], kind="stable")]
            if maximum_stars is not None and len(found) > maximum_stars:
                found = found[:maximum_stars]
                # Only a star as bright as the faintest one kept can get in.
                g_max = (round(found["g"].max(initial=0.0) * MAGNITUDE_SCALE) + 0.5) / MAGNITUDE_SCALE
        return found

    stars = _read(None, ask, None)
    if stars is None:
        return None
    return list(zip(*(stars[name].tolist() for name in _POSITION_COLUMNS.names), strict=True))


def stars_by_source_id(source_ids: Iterable[int], folder: str | Path | None = None) -> list[CatalogStar]:
    """Read stored stars by their Gaia source numbers.

    Parameters
    ----------
    source_ids : `~collections.abc.Iterable` [`int`]
        The Gaia DR3 source numbers.
    folder : `str` or `pathlib.Path`, optional
        The catalogs folder. Default: the app's catalogs folder.

    Returns
    -------
    stars : `list` [`CatalogStar`]
        The stars that are stored; a number that is not is left out.
    """
    wanted = [int(source_id) for source_id in source_ids]

    def ask(connection: sqlite3.Connection) -> list[CatalogStar]:
        """Look the numbers up, a few hundred at a time.

        Returns
        -------
        stars : `list` [`CatalogStar`]
            The stars.
        """
        found: list[CatalogStar] = []
        for start in range(0, len(wanted), _SQL_CHUNK):
            chunk = wanted[start : start + _SQL_CHUNK]
            marks = ",".join("?" * len(chunk))
            query = f"{_SELECT_STARS}source_id IN ({marks})"
            found.extend(map(CatalogStar._make, connection.execute(query, chunk)))
        return found

    return _read(folder, ask, [])
