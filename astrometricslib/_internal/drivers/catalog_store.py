"""The one place that opens the local Gaia star catalog cache database.

Downloading star positions from the internet (the Gaia DR3 catalog) is
slow, so astrometricslib keeps a copy on disk in a SQLite database. This
file is the only place that opens that database file directly. Everything
else asks these functions for cached stars or tells them to save some,
instead of running SQL itself.

The downloaded Gaia catalog (``local_catalogs/gaia_catalog``, every star to
G = 18) is put in front of the cache: a tile that catalog holds is complete
to its limit, its stars are read from it, and only fainter stars come from
the cache or are downloaded. So every caller reads that catalog first.

The cache is cut into sky tiles. A tile is one equal-area piece of the sky
(see ``sky_tiles``), and a Gaia star's ID tells which tile it is in. The
database has these tables:

- ``gaia_stars``: one row per star we have downloaded, keyed by its Gaia
  source ID, with the tile it is in, its position at Gaia's reference epoch
  (2016.0), its G magnitude and, when Gaia measured it, its proper motion
  (how far the star moves across the sky each year). It also keeps Gaia's
  two dust values for the star (``ebpminrp_gspphot`` and ``ag_gspphot``) and
  a flag, ``dust_checked``, that says whether the dust values were asked for.
  A star saved without them (from VizieR, or from a file written before
  version 3) has the flag at 0, and a reader must ask the Gaia archive for it;
  a star with the flag at 1 and empty values is one Gaia has no dust for.
- ``gaia_tiles``: one row per tile we have tried to download. It says how
  deep the tile is complete (every star brighter than ``complete_to_g`` is
  in ``gaia_stars``), where the answer came from, and when and why the last
  attempt failed. A later request for a fainter depth fetches only the
  missing fainter stars of the tile.
``PRAGMA user_version`` holds the schema version. A file from before tiles
existed (with a ``gaia_sources`` table and circle records) is treated as
empty: the tile tables are created next to the old ones and nothing is
converted, so the stars download again. The old tables are never read.
A file at version 2 gains the three dust columns in place (empty, flag 0), so
its tiles stay in use; the dust of an old star is filled in the first time it
is looked up (see `record_star_dust`), without downloading the tile again.
"""

import logging
import os
import sqlite3
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

import numpy as np

from astrometricslib._internal.drivers.local_catalogs import gaia_catalog
from astrometricslib._internal.drivers.sky_tiles import tile_of_source_id
from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.paths import catalog_cache_directory
from astrometricslib.foundation.storage.local_database import connect_db
from astrometricslib.models.tuned_parameter import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.utilities.gaia_record_ids import gaia_record_id

logger = logging.getLogger(__name__)

_CATALOG_DB_FILENAME = "catalog_cache.db"

# The schema version this file writes into ``PRAGMA user_version``.
_SCHEMA_VERSION = 3

# The HEALPix level of a cache tile. At level 7 a tile covers about 0.21
# square degrees and is about 0.46 degrees across. Counted on 2026-11-20
#: the central level-7 tile of ten fields held 3,143 to 44,150
# stars to G 21 (median 14,000), under the 50,000-row limit of one download,
# while level-6 tiles held up to 168,274. Two of the 23 level-7 tiles around
# NGC 6888 hold 50,283 and 57,278; such a tile is fetched as its four level-8
# children (see `gaia_field_stars`). Changing the level makes every stored
# tile number wrong, so the cache file must be deleted and rebuilt after a
# change.
GAIA_TILE_LEVEL = TunedParameter(
    name="astrometry.gaia_tile_level",
    default=7,
    unit="HEALPix level",
    description="How finely the Gaia cache cuts the sky into tiles (level 7: about 0.21 square degrees).",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="AST-D22",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("NGC 7331", "NGC 6888"),
)

# A tile counts as complete to a depth when its recorded depth is at least
# the wanted depth, give or take rounding of this size (magnitudes).
_DEPTH_TOLERANCE = 1e-6

# The dust columns of ``gaia_stars`` that a version-2 file lacks, with their
# SQL definitions. The names are fixed strings, never user input.
_DUST_COLUMNS = (
    ("ebpminrp_gspphot", "REAL"),
    ("ag_gspphot", "REAL"),
    ("dust_checked", "INTEGER NOT NULL DEFAULT 0"),
)

# The most tile numbers put into one SQL statement (SQLite allows 999 values).
_SQL_CHUNK = 500

__all__ = [
    "GAIA_TILE_LEVEL",
    "dust_by_source_id",
    "get_catalog_cache_path",
    "missing_tiles",
    "record_star_dust",
    "record_tile_failure",
    "record_tile_fetch",
    "star_places_in_tiles",
    "stars_by_source_id",
    "stars_in_tiles",
    "summarize_catalog_coverage",
    "tile_status",
]


def get_catalog_cache_path(config: Any) -> Path:
    """Find where the local Gaia catalog cache database lives on disk.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings. Unused: the cache is in the shared catalog
        cache folder, not in the library.

    Returns
    -------
    path : `pathlib.Path`
        The full path to the cache database file, which can be deleted and
        downloaded again. The file may not exist
        yet -- that just means nothing has been cached.
    """
    return Path(catalog_cache_directory()) / _CATALOG_DB_FILENAME


def _create_tables(connection: sqlite3.Connection) -> None:
    """Create every table of the current schema if it is missing.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection to the cache database.
    """
    connection.execute("""
        CREATE TABLE IF NOT EXISTS gaia_stars (
            source_id INTEGER PRIMARY KEY,
            tile INTEGER NOT NULL,
            ra REAL,
            dec REAL,
            g REAL,
            pmra REAL,
            pmdec REAL,
            ebpminrp_gspphot REAL,
            ag_gspphot REAL,
            dust_checked INTEGER NOT NULL DEFAULT 0
        )
    """)
    connection.execute("CREATE INDEX IF NOT EXISTS gaia_stars_tile_g ON gaia_stars (tile, g)")
    connection.execute("""
        CREATE TABLE IF NOT EXISTS gaia_tiles (
            tile INTEGER PRIMARY KEY,
            complete_to_g REAL,
            row_count INTEGER,
            service TEXT,
            fetched_at TEXT,
            last_attempt_at TEXT,
            last_error TEXT,
            attempts INTEGER NOT NULL DEFAULT 0
        )
    """)


def _table_exists(connection: sqlite3.Connection, name: str) -> bool:
    """Check whether the database has a table of this name.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection to the cache database.
    name : `str`
        The table name.

    Returns
    -------
    exists : `bool`
        True if the table exists.
    """
    row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ).fetchone()
    return row is not None


def _add_missing_dust_columns(connection: sqlite3.Connection) -> None:
    """Add the three dust columns to a ``gaia_stars`` table that lacks them.

    A file written before schema version 3 has the table without the dust
    columns. Adding a column in SQLite changes only the table definition, so
    this is instant however many stars are saved. The old stars get empty
    dust values and ``dust_checked`` 0, which means "not asked yet".

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection to the cache database, inside a transaction.
    """
    present = {row[1] for row in connection.execute("PRAGMA table_info(gaia_stars)")}
    for name, definition in _DUST_COLUMNS:
        if name not in present:
            connection.execute(f"ALTER TABLE gaia_stars ADD COLUMN {name} {definition}")


def _ensure_schema(connection: sqlite3.Connection) -> None:
    """Make sure the tile tables exist and the schema version is set.

    Safe to call every time a connection is opened: a file already at the
    current version is left alone after one cheap check. A file with any
    other version, such as one from before tiles existed, is treated as
    empty: the tile tables are created next to whatever it holds and
    nothing is converted or copied. The stars then download again.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection to the cache database.
    """
    if connection.execute("PRAGMA user_version").fetchone()[0] == _SCHEMA_VERSION:
        return
    connection.execute("BEGIN IMMEDIATE")
    _create_tables(connection)
    _add_missing_dust_columns(connection)
    connection.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
    connection.commit()


def _star_row(row: Sequence[Any], level: int) -> tuple:
    """Turn one star tuple into a ``gaia_stars`` row.

    Parameters
    ----------
    row : `Sequence`
        ``(source_id, ra, dec, phot_g_mean_mag)``, then optionally a name,
        ``pmra`` and ``pmdec``, then optionally ``ebpminrp_gspphot`` and
        ``ag_gspphot`` (each `None` when Gaia has no value). The name is not
        stored: it is always ``"Gaia DR3 <source_id>"``. A row with the two
        dust values counts as "dust asked for", even when both are `None`.
    level : `int`
        The tile level.

    Returns
    -------
    stored : `tuple`
        ``(source_id, tile, ra, dec, g, pmra, pmdec, ebpminrp_gspphot,
        ag_gspphot, dust_checked)``.
    """
    dust_asked = len(row) >= _ROW_LENGTH_WITH_DUST
    full = tuple(row) + (None,) * (_ROW_LENGTH_WITH_DUST - len(row))
    number = int(full[0])
    return (
        number,
        int(tile_of_source_id(number, level)),
        full[1],
        full[2],
        full[3],
        full[5],
        full[6],
        full[7],
        full[8],
        int(dust_asked),
    )


def _star_tuple(row: Sequence[Any], include_proper_motion: bool) -> tuple:
    """Turn one ``gaia_stars`` row into the tuple callers read.

    Parameters
    ----------
    row : `Sequence`
        ``(source_id, ra, dec, g, pmra, pmdec)``.
    include_proper_motion : `bool`
        Add ``pmra`` and ``pmdec`` at the end.

    Returns
    -------
    star : `tuple`
        ``(source_id, ra, dec, g, designation)`` with the source ID as text,
        as the cache has always returned it, plus the proper motion if asked.
    """
    source_id = str(row[0])
    star = (source_id, row[1], row[2], row[3], gaia_record_id(source_id))
    return (*star, row[4], row[5]) if include_proper_motion else star


def _catalog_tuple(star: gaia_catalog.CatalogStar, include_proper_motion: bool) -> tuple:
    """Turn a star of the downloaded catalog into the tuple callers read.

    Parameters
    ----------
    star : `~gaia_catalog.CatalogStar`
        The star.
    include_proper_motion : `bool`
        Add ``pmra`` and ``pmdec`` at the end.

    Returns
    -------
    star_tuple : `tuple`
        The layout of `_star_tuple`.
    """
    row = (star.source_id, star.ra, star.dec, star.g, star.pmra, star.pmdec)
    return _star_tuple(row, include_proper_motion)


# The length of a star tuple that carries the two dust values.
_ROW_LENGTH_WITH_DUST = 9

_STAR_COLUMNS = "source_id, ra, dec, g, pmra, pmdec"


def tile_status(config: Any, tiles: Iterable[int]) -> dict[int, float | None]:
    """Look up how deep each tile is complete.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings.
    tiles : `iterable` of `int`
        Tile numbers at the `GAIA_TILE_LEVEL` level.

    Returns
    -------
    depths : `dict` [`int`, `float` or `None`]
        For each tile, the depth to which every star is stored (a Gaia G
        magnitude), or `None` when the downloaded catalog does not hold the
        tile and no download of it has succeeded.
    """
    wanted = [int(tile) for tile in tiles]
    depths: dict[int, float | None] = dict.fromkeys(wanted)
    connection = connect_db(str(get_catalog_cache_path(config)))
    try:
        _ensure_schema(connection)
        for start in range(0, len(wanted), _SQL_CHUNK):
            chunk = wanted[start : start + _SQL_CHUNK]
            marks = ",".join("?" * len(chunk))
            for tile, depth in connection.execute(
                f"SELECT tile, complete_to_g FROM gaia_tiles WHERE tile IN ({marks})",  # ruff: ignore[suspicious-sql-string-construction]
                chunk,
            ):
                depths[int(tile)] = depth
    finally:
        connection.close()
    for tile in gaia_catalog.complete_tiles(wanted, int(resolve(GAIA_TILE_LEVEL).value)):
        depths[tile] = max(depths[tile] or 0.0, gaia_catalog.MAGNITUDE_LIMIT)
    return depths


def missing_tiles(config: Any, tiles: Iterable[int], g_wanted: float) -> list[int]:
    """List the tiles that are not yet complete to a depth.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings.
    tiles : `iterable` of `int`
        Tile numbers at the `GAIA_TILE_LEVEL` level.
    g_wanted : `float`
        The depth wanted, as a Gaia G magnitude.

    Returns
    -------
    missing : `list` [`int`]
        The tiles never downloaded or complete only to a shallower depth, in
        the order given, without repeats.
    """
    depths = tile_status(config, tiles)
    return [tile for tile, depth in depths.items() if depth is None or depth < g_wanted - _DEPTH_TOLERANCE]


def stars_in_tiles(
    config: Any, tiles: Iterable[int], g_max: float, *, include_proper_motion: bool = False
) -> list[tuple]:
    """Read the cached stars of some tiles down to a depth.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings.
    tiles : `iterable` of `int`
        Tile numbers at the `GAIA_TILE_LEVEL` level.
    g_max : `float`
        Only stars brighter than this G magnitude are returned.
    include_proper_motion : `bool`, optional
        Add ``pmra`` and ``pmdec`` to the end of each tuple.

    Returns
    -------
    rows : `list` of `tuple`
        One tuple per star: ``(source_id, ra, dec, G, designation)``, followed
        by ``pmra`` and ``pmdec`` (milliarcseconds per year, `None` when
        unknown) if `include_proper_motion` is set. This says nothing about
        completeness; ask `tile_status` or `missing_tiles` for that.
    """
    wanted = [int(tile) for tile in tiles]
    level = int(resolve(GAIA_TILE_LEVEL).value)
    held = gaia_catalog.complete_tiles(wanted, level)
    found: list[tuple] = [
        _catalog_tuple(star, include_proper_motion)
        for star in gaia_catalog.stars_in_tiles([t for t in wanted if t in held], level, g_max)
    ]
    found.extend(_star_tuple(row, include_proper_motion) for row in _cached_rows(config, wanted, held, g_max))
    return found


def star_places_in_tiles(config: Any, tiles: Iterable[int], g_max: float) -> np.ndarray:
    """Read the places and motions of the stored stars of some tiles.

    The same stars as `stars_in_tiles`, as columns: a wide field holds more
    than 100,000 stars, which are far quicker to read this way.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings.
    tiles : `iterable` of `int`
        Tile numbers at the `GAIA_TILE_LEVEL` level.
    g_max : `float`
        Only stars brighter than this G magnitude are returned.

    Returns
    -------
    stars : `numpy.ndarray`
        One record per star with the fields of
        `~gaia_catalog.PLACE_COLUMNS`; an unknown value is NaN.
    """
    wanted = [int(tile) for tile in tiles]
    level = int(resolve(GAIA_TILE_LEVEL).value)
    held = gaia_catalog.complete_tiles(wanted, level)
    downloaded = gaia_catalog.star_places_in_tiles([t for t in wanted if t in held], level, g_max)
    cached = np.array(
        [(int(row[0]), *row[1:6]) for row in _cached_rows(config, wanted, held, g_max)],
        dtype=gaia_catalog.PLACE_COLUMNS,
    )
    return np.concatenate([downloaded, cached])


def _cached_rows(config: Any, tiles: list[int], held: set[int], g_max: float) -> list[tuple]:
    """Read from the tile cache the stars the downloaded catalog lacks.

    Those are all stars of the tiles the catalog does not hold, and of the
    tiles it holds only the stars fainter than its limit.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings.
    tiles : `list` [`int`]
        The tiles wanted.
    held : `set` [`int`]
        The tiles the downloaded catalog holds.
    g_max : `float`
        Only stars brighter than this G magnitude are wanted.

    Returns
    -------
    rows : `list` [`tuple`]
        ``(source_id, ra, dec, g, pmra, pmdec)`` of each star.
    """
    limit = gaia_catalog.MAGNITUDE_LIMIT
    parts: list[tuple[list[int], float | None]] = [([t for t in tiles if t not in held], None)]
    if g_max > limit:
        parts.append(([t for t in tiles if t in held], limit))
    found: list[tuple] = []
    connection = connect_db(str(get_catalog_cache_path(config)))
    try:
        _ensure_schema(connection)
        for part, g_min in parts:
            for start in range(0, len(part), _SQL_CHUNK):
                chunk = part[start : start + _SQL_CHUNK]
                marks = ",".join("?" * len(chunk))
                fainter = "" if g_min is None else " AND g >= ?"
                values = [*chunk, g_max] if g_min is None else [*chunk, g_max, g_min]
                cursor = connection.execute(
                    f"SELECT {_STAR_COLUMNS} FROM gaia_stars WHERE tile IN ({marks}) AND g < ?{fainter}",  # ruff: ignore[suspicious-sql-string-construction]
                    values,
                )
                found.extend(cursor.fetchall())
    finally:
        connection.close()
    return found


def stars_by_source_id(
    config: Any, source_ids: Iterable[int | str], *, include_proper_motion: bool = False
) -> list[tuple]:
    """Read cached stars by their Gaia source IDs.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings.
    source_ids : `iterable` of `int` or `str`
        The Gaia DR3 source IDs.
    include_proper_motion : `bool`, optional
        Add ``pmra`` and ``pmdec`` to the end of each tuple.

    Returns
    -------
    rows : `list` of `tuple`
        The tuples of `stars_in_tiles`, for the IDs that are cached. IDs not
        cached are left out.
    """
    wanted = [int(source_id) for source_id in source_ids]
    held = gaia_catalog.stars_by_source_id(wanted)
    found: list[tuple] = [_catalog_tuple(star, include_proper_motion) for star in held]
    known = {star.source_id for star in held}
    wanted = [source_id for source_id in wanted if source_id not in known]
    connection = connect_db(str(get_catalog_cache_path(config)))
    try:
        _ensure_schema(connection)
        for start in range(0, len(wanted), _SQL_CHUNK):
            chunk = wanted[start : start + _SQL_CHUNK]
            marks = ",".join("?" * len(chunk))
            cursor = connection.execute(
                f"SELECT {_STAR_COLUMNS} FROM gaia_stars WHERE source_id IN ({marks})",  # ruff: ignore[suspicious-sql-string-construction]
                chunk,
            )
            found.extend(_star_tuple(row, include_proper_motion) for row in cursor.fetchall())
    finally:
        connection.close()
    return found


def dust_by_source_id(
    config: Any, source_ids: Iterable[int | str]
) -> dict[int, tuple[float | None, float | None]]:
    """Read Gaia's dust values for cached stars, by Gaia source ID.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings.
    source_ids : `iterable` of `int` or `str`
        The Gaia DR3 source IDs.

    Returns
    -------
    dust : `dict` [`int`, `tuple` [`float` or `None`, `float` or `None`]]
        For each star whose dust was asked for, ``(ebpminrp_gspphot,
        ag_gspphot)`` in magnitudes, with `None` for a value Gaia lacks (both
        `None` means Gaia has no dust estimate for the star). A star that is
        not cached, or was saved without its dust, is left out: the caller
        must ask the Gaia archive about it.
    """
    wanted = [int(source_id) for source_id in source_ids]
    # The downloaded catalog holds the dust values of all its stars.
    found: dict[int, tuple[float | None, float | None]] = {
        star.source_id: (star.ebpminrp, star.ag) for star in gaia_catalog.stars_by_source_id(wanted)
    }
    wanted = [source_id for source_id in wanted if source_id not in found]
    connection = connect_db(str(get_catalog_cache_path(config)))
    try:
        _ensure_schema(connection)
        for start in range(0, len(wanted), _SQL_CHUNK):
            chunk = wanted[start : start + _SQL_CHUNK]
            marks = ",".join("?" * len(chunk))
            cursor = connection.execute(
                "SELECT source_id, ebpminrp_gspphot, ag_gspphot FROM gaia_stars "  # ruff: ignore[suspicious-sql-string-construction]
                f"WHERE dust_checked = 1 AND source_id IN ({marks})",
                chunk,
            )
            for source_id, colour_excess, dimming in cursor.fetchall():
                found[int(source_id)] = (colour_excess, dimming)
    finally:
        connection.close()
    return found


def record_star_dust(config: Any, dust: dict[int, tuple[float | None, float | None]]) -> int:
    """Save Gaia's dust values for stars that are already cached.

    This is how a star saved without dust (from VizieR, or from a file
    written before schema version 3) gains it: the Gaia archive is asked
    about the star once, and the answer is kept here. A star that is not
    cached is skipped, because a row needs its position and magnitude.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings.
    dust : `dict` [`int`, `tuple` [`float` or `None`, `float` or `None`]]
        For each Gaia source ID, ``(ebpminrp_gspphot, ag_gspphot)`` in
        magnitudes, with `None` where Gaia has no value.

    Returns
    -------
    updated : `int`
        How many cached stars were updated.
    """
    connection = connect_db(str(get_catalog_cache_path(config)))
    try:
        _ensure_schema(connection)
        updated = 0
        for source_id, (colour_excess, dimming) in dust.items():
            updated += connection.execute(
                "UPDATE gaia_stars SET ebpminrp_gspphot = ?, ag_gspphot = ?, dust_checked = 1 "
                "WHERE source_id = ?",
                (colour_excess, dimming, int(source_id)),
            ).rowcount
        connection.commit()
    finally:
        connection.close()
    return updated


def record_tile_fetch(config: Any, tile: int, complete_to_g: float, rows: list[tuple], service: str) -> None:
    """Save the stars of one tile download and record how deep it is complete.

    The stars and the tile record are saved in one transaction, so the cache
    never says a tile is complete without its stars. A tile's recorded depth
    never goes down: a later, shallower answer adds stars but keeps the
    deeper record. A success clears the tile's last error.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings.
    tile : `int`
        The tile number.
    complete_to_g : `float`
        Every star of the tile brighter than this Gaia G magnitude is now
        cached. When the download hit the row limit, this is the faintest G
        reached, not the depth asked for.
    rows : `list` of `tuple`
        The stars downloaded: ``(source_id, ra, dec, G, designation)``,
        optionally followed by ``pmra`` and ``pmdec`` in milliarcseconds per
        year (``pmra`` already includes the cosine of the declination, as in
        the Gaia catalog; `None` when unknown), then optionally Gaia's
        ``ebpminrp_gspphot`` and ``ag_gspphot`` in magnitudes (`None` when
        Gaia has none). A row with only seven values is saved as "dust not
        asked for". A star already cached is replaced.
    service : `str`
        The service that answered.
    """
    from datetime import UTC, datetime

    level = int(resolve(GAIA_TILE_LEVEL).value)
    limit = gaia_catalog.MAGNITUDE_LIMIT
    if complete_to_g > limit and gaia_catalog.complete_tiles([tile], level):
        # Only the fainter stars were downloaded. The brighter ones are copied
        # from the downloaded catalog, so that the cache alone still holds
        # every star of a tile it says it holds.
        rows = [
            (s.source_id, s.ra, s.dec, s.g, None, s.pmra, s.pmdec, s.ebpminrp, s.ag)
            for s in gaia_catalog.stars_in_tiles([tile], level, limit + 1.0)
        ] + list(rows)
    stored = [_star_row(row, level) for row in rows]
    now = datetime.now(UTC).isoformat(timespec="seconds")
    connection = connect_db(str(get_catalog_cache_path(config)))
    try:
        _ensure_schema(connection)
        connection.executemany(
            "INSERT OR REPLACE INTO gaia_stars (source_id, tile, ra, dec, g, pmra, pmdec, "
            "ebpminrp_gspphot, ag_gspphot, dust_checked) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            stored,
        )
        connection.execute(
            "INSERT INTO gaia_tiles (tile, complete_to_g, row_count, service, fetched_at, last_attempt_at, "
            "last_error, attempts) VALUES "
            "(?, ?, (SELECT COUNT(*) FROM gaia_stars WHERE tile = ?), ?, ?, ?, NULL, 0) "
            "ON CONFLICT(tile) DO UPDATE SET complete_to_g = MAX(IFNULL(complete_to_g, ?), ?), "
            "row_count = (SELECT COUNT(*) FROM gaia_stars WHERE tile = ?), service = ?, fetched_at = ?, "
            "last_attempt_at = ?, last_error = NULL, attempts = 0",
            (
                tile,
                complete_to_g,
                tile,
                service,
                now,
                now,
                complete_to_g,
                complete_to_g,
                tile,
                service,
                now,
                now,
            ),
        )
        connection.commit()
    finally:
        connection.close()


def record_tile_failure(config: Any, tile: int, error: str) -> None:
    """Record that a download of one tile failed.

    The tile's depth and stars are left as they were.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings.
    tile : `int`
        The tile number.
    error : `str`
        What went wrong, in words.
    """
    from datetime import UTC, datetime

    now = datetime.now(UTC).isoformat(timespec="seconds")
    connection = connect_db(str(get_catalog_cache_path(config)))
    try:
        _ensure_schema(connection)
        connection.execute(
            "INSERT INTO gaia_tiles (tile, last_attempt_at, last_error, attempts) VALUES (?, ?, ?, 1) "
            "ON CONFLICT(tile) DO UPDATE SET last_attempt_at = ?, last_error = ?, attempts = attempts + 1",
            (tile, now, error, now, error),
        )
        connection.commit()
    finally:
        connection.close()


def summarize_catalog_coverage(config: Any = None) -> dict[str, Any]:
    """Check how many stars we already have saved on our hard drive.

    Parameters
    ----------
    config : `AppConfiguration`, optional
        The system settings (so we know where the database file is).
        Uses the default application settings if not given.

    Returns
    -------
    coverage : `dict`
        Stats about our database: where it is, how many stars it holds,
        and how much disk space it takes up.
    """
    if config is None:
        from astrometricslib.foundation.config import get_configuration

        config = get_configuration()

    cache_path = get_catalog_cache_path(config)
    coverage: dict[str, Any] = {
        "cache_path": str(cache_path),
        "exists": os.path.exists(cache_path),
        "source_count": 0,
        "region_count": 0,
        "stars_without_dust": 0,
        "size_megabytes": 0.0,
    }
    if not coverage["exists"]:
        return coverage

    coverage["size_megabytes"] = round(os.path.getsize(cache_path) / 1_000_000, 2)
    try:
        connection = sqlite3.connect(f"file:{cache_path}?mode=ro", uri=True)
        try:
            # A file from before tiles has no tile tables and counts as empty.
            if _table_exists(connection, "gaia_stars"):
                coverage["source_count"] = connection.execute("SELECT COUNT(*) FROM gaia_stars").fetchone()[0]
                # A file before version 3 has no flag: every star lacks dust.
                has_flag = any(
                    row[1] == "dust_checked" for row in connection.execute("PRAGMA table_info(gaia_stars)")
                )
                coverage["stars_without_dust"] = (
                    connection.execute("SELECT COUNT(*) FROM gaia_stars WHERE dust_checked = 0").fetchone()[0]
                    if has_flag
                    else coverage["source_count"]
                )
                coverage["region_count"] = connection.execute(
                    "SELECT COUNT(*) FROM gaia_tiles WHERE complete_to_g IS NOT NULL"
                ).fetchone()[0]
        finally:
            connection.close()
    except sqlite3.Error as cache_error:
        # A cache that has never been written has no tables yet, which
        # is an empty result rather than a failure worth raising.
        logger.debug("Could not read local catalog cache: %s", cache_error)

    return coverage
