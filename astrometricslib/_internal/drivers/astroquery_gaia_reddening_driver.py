"""Purpose: The Gaia driver that looks up a star's interstellar reddening.

Description: `AstroqueryGaiaReddeningDriver` implements the `ReddeningDriver`
interface (`drivers/interfaces/reddening_driver.py`) with Gaia Data Release 3
(DR3), reached through astroquery.

Gaia DR3 estimates the dust in front of many stars from their colours and
parallaxes (the GSP-Phot method). The table
``gaiadr3.astrophysical_parameters`` holds two of its results for each star:

* ``ebpminrp_gspphot``: the colour excess E(BP-RP), in magnitudes, where BP
  and RP are Gaia's blue and red bands.
* ``ag_gspphot``: the dimming A(G) in Gaia's broad G band, in magnitudes.

The pipeline works in E(B-V), the colour excess of the Johnson B and V bands.
This driver converts with two ratios from Casagrande and VandenBerg (2018,
MNRAS 479, L102), who give the dimming of each Gaia band per unit E(B-V) for
a typical star: R(BP) = 3.374 and R(RP) = 2.035, so E(BP-RP) is about
1.339 E(B-V), and R(G) = 2.740, so A(G) is about 2.740 E(B-V). The driver uses
E(BP-RP) when the catalog has it and falls back to A(G).

The ratios depend a little on the star's temperature and on how much dust
there is, so a converted E(B-V) is an estimate. GSP-Phot values for a single
star can also be wrong when the star is a binary or has a poorly measured
parallax.

Caching. The local catalog store (`drivers/catalog_store.py`) keeps both
extinction values beside each cached Gaia star, so a star whose tile was
downloaded from the Gaia archive already has its dust on disk. A lookup tries
three places in this order: the tile cache (by Gaia id, no network), the
driver's memory (kept for the life of the driver object, including the answer
"Gaia has no reddening for this star"), and only then the Gaia archive. The
archive's answer for a star that is in the tile cache is saved there, so the
next run finds it on disk; this also fills in the stars of tiles saved before
the store kept dust, one batch at a time, without downloading a tile again.
The tile cache is read through a small object given at construction
(`TileDustCache`); a driver built without one never touches the disk, which is
how the tests run. A disk error counts as a miss and never stops the run.
`archive_request_count` and `tile_cache_hit_count` say, for the life of the
driver, how many archive queries were sent and how many stars the tile cache
answered.

Batching. Asking Gaia once for each star is slow and unreliable: every query
is a job on the archive, the archive allows each user only a few running jobs,
and a query that times out leaves its request running. A run therefore
calls `prefetch_reddening` once, before its per-star loop, with every Gaia id
it will need. The driver asks for them in chunks of `GAIA_BATCH_SIZE` ids per
query and keeps every answer in the cache, so each later `get_reddening` is a
lookup by id. Each star gets the same two cells and the same conversion as a
one-star query would give.

A failed query (no network, a server error, a reply that cannot be read, or
no reply within `GAIA_QUERY_TIMEOUT_SECONDS`, or `GAIA_BATCH_TIMEOUT_SECONDS`
for a batch) is raised as `ExternalServiceError`. The deadline is kept inside
the gateway call, so one hang pauses the archive and the next query fails at
once. A failed chunk stops the
prefetch at once, so a failure costs one wait, not one for each chunk. The
ids that were not answered are marked unavailable, and `get_reddening` raises
for them without sending a query. Ids already answered stay usable. A later
prefetch tries again, and any success resets the count of failures in a row.
For an id that was not prefetched, `get_reddening` still sends a one-star
query, and after `CONSECUTIVE_FAILURE_LIMIT` failures in a row it raises at
once, so a run without a connection does not wait for a timeout on every
star.
"""

import logging
import math
import sqlite3
import threading
from collections.abc import Callable, Iterable
from typing import Any, Protocol

import numpy as np

from astrometricslib._internal.drivers import outside_services
from astrometricslib._internal.drivers.interfaces.reddening_driver import ReddeningDriver, ReddeningEstimate
from astrometricslib.foundation.errors import ExternalServiceError
from astrometricslib.foundation.offline import network_is_offline
from astrometricslib.utilities.exceptions import ONLINE_QUERY_ERRORS

logger = logging.getLogger(__name__)

__all__ = [
    "A_G_PER_E_B_V",
    "E_BP_RP_PER_E_B_V",
    "AstroqueryGaiaReddeningDriver",
    "CatalogStoreDustCache",
    "TileDustCache",
    "build_reddening_batch_query",
    "build_reddening_query",
    "estimate_from_gaia_values",
]

E_BP_RP_PER_E_B_V = 1.339
"""The ratio E(BP-RP) / E(B-V) for a typical star: R(BP) - R(RP) =
3.374 - 2.035 (Casagrande and VandenBerg 2018, MNRAS 479, L102). Divide Gaia's
E(BP-RP) by it to get E(B-V)."""

A_G_PER_E_B_V = 2.740
"""The ratio A(G) / E(B-V) for a typical star: R(G) (Casagrande and
VandenBerg 2018, MNRAS 479, L102). Divide Gaia's A(G) by it to get E(B-V)."""

GAIA_REDDENING_TABLE = "gaiadr3.astrophysical_parameters"
"""The Gaia archive table with the GSP-Phot extinction values. The release is
pinned (DR3) so the ids and values always come from the same release as the
star identifier's Gaia queries."""

GAIA_QUERY_TIMEOUT_SECONDS = 60.0
"""How long to wait for one Gaia reply, in seconds. Gaia's client has no
timeout of its own, so a stalled connection would otherwise wait for ever.
The same 60 seconds as the star identifier's Gaia queries."""

GAIA_BATCH_TIMEOUT_SECONDS = 180.0
"""How long to wait for one batch reply, in seconds. The archive's answer time
is erratic: on 2026-11-01 one-star queries took 35 s and a 313-star query
63 s, while other queries of 100 and 200 stars took 6 s and 3 s, so the
queueing, not the size, sets the time. A run asks once, so a long wait is
paid at most once."""

CONSECUTIVE_FAILURE_LIMIT = 3
"""How many failed one-star queries in a row make the driver stop asking."""

GAIA_BATCH_SIZE = 200
"""How many Gaia ids one batch query asks for. A crowded field has about
a hundred stars, so a run is usually one query. The cap keeps each query
short and each reply well under the archive's row limit for a synchronous
query."""

_SOURCE_NOTE_BP_RP = f"Gaia DR3 GSP-Phot E(BP-RP) / {E_BP_RP_PER_E_B_V}"
_SOURCE_NOTE_A_G = f"Gaia DR3 GSP-Phot A(G) / {A_G_PER_E_B_V}"


class TileDustCache(Protocol):
    """Where the driver reads and saves Gaia's dust values on disk.

    The tile cache of `catalog_store` is the real one
    (`CatalogStoreDustCache`).
    A test passes a small fake.
    """

    def read(self, gaia_source_ids: Iterable[int]) -> dict[int, tuple[float | None, float | None]]:
        """Read the dust of the stars whose dust is saved.

        Parameters
        ----------
        gaia_source_ids : `Iterable` [`int`]
            The Gaia DR3 source ids.

        Returns
        -------
        dust : `dict` [`int`, `tuple` [`float` or `None`, `float` or `None`]]
            ``(ebpminrp_gspphot, ag_gspphot)`` for each star whose dust was
            asked for; both `None` means Gaia has none. Other stars are left
            out.
        """
        ...

    def write(self, dust: dict[int, tuple[float | None, float | None]]) -> None:
        """Save the dust of stars the archive just answered for.

        Parameters
        ----------
        dust : `dict` [`int`, `tuple` [`float` or `None`, `float` or `None`]]
            ``(ebpminrp_gspphot, ag_gspphot)`` for each star. Stars that are
            not in the tile cache are skipped.
        """
        ...


class CatalogStoreDustCache:
    """The tile cache database (`catalog_store`) as a `TileDustCache`."""

    def read(self, gaia_source_ids: Iterable[int]) -> dict[int, tuple[float | None, float | None]]:
        """Read the dust of cached stars from the tile cache.

        Parameters
        ----------
        gaia_source_ids : `Iterable` [`int`]
            The Gaia DR3 source ids.

        Returns
        -------
        dust : `dict` [`int`, `tuple` [`float` or `None`, `float` or `None`]]
            See `TileDustCache.read`.
        """
        from astrometricslib._internal.drivers import catalog_store

        return catalog_store.dust_by_source_id(None, gaia_source_ids)

    def write(self, dust: dict[int, tuple[float | None, float | None]]) -> None:
        """Save dust values onto stars already in the tile cache.

        Parameters
        ----------
        dust : `dict` [`int`, `tuple` [`float` or `None`, `float` or `None`]]
            See `TileDustCache.write`.
        """
        from astrometricslib._internal.drivers import catalog_store

        catalog_store.record_star_dust(None, dust)


def _checked_source_id(gaia_source_id: object) -> int:
    """Check that a Gaia source id is a positive whole number.

    Parameters
    ----------
    gaia_source_id : `object`
        The value to check.

    Returns
    -------
    source_id : `int`
        The id as a plain `int`.

    Raises
    ------
    ValueError
        If the id is not a positive whole number.
    """
    if isinstance(gaia_source_id, bool) or not isinstance(gaia_source_id, int | np.integer):
        raise ValueError(f"A Gaia source id must be a whole number, got {gaia_source_id!r}.")
    if gaia_source_id <= 0:
        raise ValueError(f"A Gaia source id must be positive, got {gaia_source_id}.")
    return int(gaia_source_id)


def build_reddening_query(gaia_source_id: int) -> str:
    """Write the ADQL query that asks Gaia for one star's extinction values.

    Parameters
    ----------
    gaia_source_id : `int`
        The Gaia DR3 source id.

    Returns
    -------
    query : `str`
        An ADQL ``SELECT`` for the star's ``source_id``, ``ebpminrp_gspphot``
        and ``ag_gspphot`` from `GAIA_REDDENING_TABLE`. A `ValueError` is
        raised if the id is not a positive whole number.
    """
    checked_id = _checked_source_id(gaia_source_id)
    # The id was checked above to be a positive whole number, so it carries
    # no query text. The parts are joined, not formatted into one string.
    return " ".join([
        "SELECT source_id, ebpminrp_gspphot, ag_gspphot",
        "FROM",
        GAIA_REDDENING_TABLE,
        "WHERE source_id =",
        str(checked_id),
    ])


def build_reddening_batch_query(gaia_source_ids: Iterable[int]) -> str:
    """Write the ADQL query that asks Gaia for many stars' extinction values.

    Parameters
    ----------
    gaia_source_ids : `Iterable` [`int`]
        The Gaia DR3 source ids. Each is checked like the id of
        `build_reddening_query`.

    Returns
    -------
    query : `str`
        An ADQL ``SELECT`` of ``source_id``, ``ebpminrp_gspphot`` and
        ``ag_gspphot`` from `GAIA_REDDENING_TABLE` for every id.

    Raises
    ------
    ValueError
        If there is no id, or an id is not a positive whole number.
    """
    checked_ids = [_checked_source_id(source_id) for source_id in gaia_source_ids]
    if not checked_ids:
        raise ValueError("A batch reddening query needs at least one Gaia source id.")
    # Every id was checked above to be a positive whole number, so none
    # carries query text.
    return " ".join([
        "SELECT source_id, ebpminrp_gspphot, ag_gspphot",
        "FROM",
        GAIA_REDDENING_TABLE,
        "WHERE source_id IN (" + ", ".join(str(source_id) for source_id in checked_ids) + ")",
    ])


def _finite_non_negative(value: object) -> float | None:
    """Read a catalog cell as a number that is zero or more.

    Parameters
    ----------
    value : `object`
        A table cell: a number, a masked value or `None`.

    Returns
    -------
    number : `float` or `None`
        The value as a `float`, or `None` when it is missing, masked, not a
        number, infinite or negative.
    """
    if value is None or np.ma.is_masked(value):
        return None
    try:
        number = float(value)
    except TypeError, ValueError:
        return None
    return number if math.isfinite(number) and number >= 0.0 else None


def estimate_from_gaia_values(gaia_source_id: int, e_bp_rp: object, a_g: object) -> ReddeningEstimate | None:
    """Turn Gaia's two extinction values into an E(B-V) estimate.

    Parameters
    ----------
    gaia_source_id : `int`
        The Gaia DR3 source id the values belong to.
    e_bp_rp : `object`
        Gaia's ``ebpminrp_gspphot`` cell, in magnitudes.
    a_g : `object`
        Gaia's ``ag_gspphot`` cell, in magnitudes.

    Returns
    -------
    estimate : `ReddeningEstimate` or `None`
        E(B-V) from E(BP-RP) divided by `E_BP_RP_PER_E_B_V` when that is
        usable, otherwise from A(G) divided by `A_G_PER_E_B_V`. `None` when
        neither is usable.
    """
    colour_excess = _finite_non_negative(e_bp_rp)
    if colour_excess is not None:
        return ReddeningEstimate(
            ebv=colour_excess / E_BP_RP_PER_E_B_V,
            source=_SOURCE_NOTE_BP_RP,
            gaia_source_id=int(gaia_source_id),
        )
    dimming = _finite_non_negative(a_g)
    if dimming is not None:
        return ReddeningEstimate(
            ebv=dimming / A_G_PER_E_B_V, source=_SOURCE_NOTE_A_G, gaia_source_id=int(gaia_source_id)
        )
    return None


def _failure_reason(failure: BaseException) -> str:
    """Say why a Gaia query failed, with the underlying error if any.

    Parameters
    ----------
    failure : `BaseException`
        The error the query raised.

    Returns
    -------
    reason : `str`
        The error's message, followed by the type and message of the error it
        came from (such as an HTTP 503 reply) when it has one.
    """
    reason = str(failure)
    cause = failure.__cause__
    if cause is not None:
        reason = f"{reason} {type(cause).__name__}: {cause}"
    return reason


def _ask_archive(run_query: Callable[[str], Any] | None, adql_query: str, timeout_seconds: float) -> Any:
    """Send one ADQL query and wait for the rows, for at most a deadline.

    Without a query function of its own, the query goes to the Gaia archive
    through the outside-service gateway, and the deadline is kept inside that
    call. A hang then counts as trouble with the archive, and the gateway
    pauses it at once, so the next query waits for nothing. A query function
    given by a test does not use the network and has no deadline.

    Parameters
    ----------
    run_query : `Callable` or `None`
        The function that sends the query and returns the rows, or `None` for
        the Gaia archive.
    adql_query : `str`
        The query.
    timeout_seconds : `float`
        How long to wait for the archive, in seconds.

    Returns
    -------
    result_table : `astropy.table.Table` or `None`
        The rows Gaia returned.

    Raises
    ------
    ExternalServiceError
        If the query failed, did not answer in time, or the archive is paused.
    """
    try:
        if run_query is None:
            return outside_services.gaia_archive_query(adql_query, deadline_seconds=timeout_seconds)
        return run_query(adql_query)
    except ExternalServiceError:
        raise
    except ONLINE_QUERY_ERRORS as query_error:
        raise ExternalServiceError("The Gaia reddening query failed.") from query_error


def _first_row_values(result_table: Any) -> tuple[object, object] | None:
    """Pick the two extinction cells out of a Gaia reply.

    Parameters
    ----------
    result_table : `astropy.table.Table` or `None`
        The rows Gaia returned.

    Returns
    -------
    values : `tuple` [`object`, `object`] or `None`
        The ``ebpminrp_gspphot`` and ``ag_gspphot`` cells of the first row,
        or `None` when the reply has no rows. Column names are matched
        without regard to case.

    Raises
    ------
    ExternalServiceError
        If the reply has rows but lacks the expected columns.
    """
    if result_table is None or len(result_table) == 0:
        return None
    columns = {str(name).lower(): name for name in result_table.colnames}
    if "ebpminrp_gspphot" not in columns or "ag_gspphot" not in columns:
        raise ExternalServiceError(
            "The Gaia reddening reply lacks the extinction columns.", details={"columns": sorted(columns)}
        )
    row = result_table[0]
    return row[columns["ebpminrp_gspphot"]], row[columns["ag_gspphot"]]


def _values_by_source_id(result_table: Any) -> dict[int, tuple[object, object]]:
    """Pick the two extinction cells of every star out of a batch reply.

    Parameters
    ----------
    result_table : `astropy.table.Table` or `None`
        The rows Gaia returned.

    Returns
    -------
    values : `dict` [`int`, `tuple` [`object`, `object`]]
        For each ``source_id`` in the reply, its ``ebpminrp_gspphot`` and
        ``ag_gspphot`` cells. Empty when the reply has no rows. Column names
        are matched without regard to case.

    Raises
    ------
    ExternalServiceError
        If the reply has rows but lacks the expected columns.
    """
    if result_table is None or len(result_table) == 0:
        return {}
    columns = {str(name).lower(): name for name in result_table.colnames}
    if not {"source_id", "ebpminrp_gspphot", "ag_gspphot"} <= columns.keys():
        raise ExternalServiceError(
            "The Gaia reddening reply lacks the expected columns.", details={"columns": sorted(columns)}
        )
    values: dict[int, tuple[object, object]] = {}
    for row in result_table:
        values[int(row[columns["source_id"]])] = (
            row[columns["ebpminrp_gspphot"]],
            row[columns["ag_gspphot"]],
        )
    return values


class AstroqueryGaiaReddeningDriver(ReddeningDriver):
    """Looks up a star's reddening in Gaia DR3 through astroquery.

    Parameters
    ----------
    run_query : `Callable`, optional
        A function that takes an ADQL query string and returns the rows (an
        `astropy.table.Table`). Defaults to the Gaia archive through the
        outside-service gateway, with the timeouts below as deadlines. A test
        passes its own function so no network is used; it has no deadline.
    timeout_seconds : `float`, optional
        How long to wait for one one-star reply. Defaults to
        `GAIA_QUERY_TIMEOUT_SECONDS`.
    batch_timeout_seconds : `float`, optional
        How long to wait for one batch reply. Defaults to
        `GAIA_BATCH_TIMEOUT_SECONDS`.
    tile_cache : `TileDustCache`, optional
        The on-disk cache of Gaia stars to read first and to save archive
        answers into. Without one, the driver uses only memory and the
        archive. `Drivers` passes a `CatalogStoreDustCache`.

    Attributes
    ----------
    archive_request_count : `int`
        How many queries this driver sent to the Gaia archive (including
        failed ones).
    tile_cache_hit_count : `int`
        How many stars the tile cache answered with no archive query.
    """

    def __init__(
        self,
        run_query: Callable[[str], Any] | None = None,
        timeout_seconds: float = GAIA_QUERY_TIMEOUT_SECONDS,
        batch_timeout_seconds: float = GAIA_BATCH_TIMEOUT_SECONDS,
        tile_cache: TileDustCache | None = None,
    ) -> None:
        """Set up an empty cache."""
        self._tile_cache = tile_cache
        self.archive_request_count = 0
        self.tile_cache_hit_count = 0
        self._run_query = run_query
        self._timeout_seconds = timeout_seconds
        self._batch_timeout_seconds = batch_timeout_seconds
        self._lock = threading.Lock()
        self._cache: dict[int, ReddeningEstimate | None] = {}
        self._consecutive_failures = 0
        self._unavailable_ids: set[int] = set()

    def _refuse_when_offline(self) -> None:
        """Refuse quietly when this launch sends nothing off the computer.

        A driver given its own query function (a test's) is not refused,
        because that function does not use the network.

        Raises
        ------
        ExternalServiceError
            If the launch is offline and the driver would ask the Gaia archive.
        """
        if self._run_query is None and network_is_offline():
            raise ExternalServiceError(
                "Gaia reddening is not available: this launch sends nothing off the computer.",
                details={"offline": True},
            )

    def _read_tile_cache(self, source_ids: Iterable[int]) -> None:
        """Move the stars the tile cache can answer into the memory cache.

        A disk error is logged and treated as "the tile cache has nothing",
        so the archive is asked instead.

        Parameters
        ----------
        source_ids : `Iterable` [`int`]
            Gaia DR3 source ids not yet in the memory cache.
        """
        if self._tile_cache is None:
            return
        wanted = list(source_ids)
        if not wanted:
            return
        try:
            saved = self._tile_cache.read(wanted)
        except (sqlite3.Error, OSError) as cache_error:
            logger.warning(
                "The Gaia tile cache could not be read for dust (%s); asking the archive.", cache_error
            )
            return
        for source_id, (colour_excess, dimming) in saved.items():
            self._cache[source_id] = estimate_from_gaia_values(source_id, colour_excess, dimming)
        self.tile_cache_hit_count += len(saved)

    def _write_tile_cache(self, dust: dict[int, tuple[object, object]]) -> None:
        """Save the archive's answers into the tile cache, if there is one.

        Parameters
        ----------
        dust : `dict` [`int`, `tuple` [`object`, `object`]]
            The two raw cells for each star the archive answered for.
        """
        if self._tile_cache is None or not dust:
            return
        cleaned = {
            source_id: (_finite_non_negative(cells[0]), _finite_non_negative(cells[1]))
            for source_id, cells in dust.items()
        }
        try:
            self._tile_cache.write(cleaned)
        except (sqlite3.Error, OSError) as cache_error:
            logger.warning("The Gaia tile cache could not be updated with dust (%s).", cache_error)

    def prefetch_reddening(self, gaia_source_ids: Iterable[int]) -> None:
        """Ask Gaia for many stars at once and keep every answer.

        The ids not yet in the cache are asked for in chunks of
        `GAIA_BATCH_SIZE`. The tile cache is read first; only the stars it
        does not answer go to the archive. A star that Gaia holds no row for,
        or no usable value for, is cached as "no reddening", as a one-star
        query would.

        Parameters
        ----------
        gaia_source_ids : `Iterable` [`int`]
            The Gaia DR3 source ids the run will look up. Each must be a
            positive whole number.

        Raises
        ------
        ExternalServiceError
            If a chunk failed or did not answer in time. The prefetch stops at
            that chunk, so a failure costs one wait. Chunks already answered
            stay cached, and the ids not answered raise from `get_reddening`
            without a query.
        """
        wanted = sorted({_checked_source_id(source_id) for source_id in gaia_source_ids})
        with self._lock:
            self._read_tile_cache(source_id for source_id in wanted if source_id not in self._cache)
            missing = [source_id for source_id in wanted if source_id not in self._cache]
            # Stars the tile cache answered need no network, so an offline
            # launch is refused only when the archive would be asked.
            if missing:
                self._refuse_when_offline()
            # A new prefetch is a new try, so the earlier verdict is dropped.
            self._unavailable_ids.difference_update(wanted)
            logger.info(
                "Gaia dust: %d star(s) from the tile cache or memory, %d to ask the archive.",
                len(wanted) - len(missing),
                len(missing),
            )
            for start in range(0, len(missing), GAIA_BATCH_SIZE):
                chunk = missing[start : start + GAIA_BATCH_SIZE]
                try:
                    self.archive_request_count += 1
                    result_table = _ask_archive(
                        self._run_query, build_reddening_batch_query(chunk), self._batch_timeout_seconds
                    )
                    values_by_id = _values_by_source_id(result_table)
                except ExternalServiceError as failure:
                    self._consecutive_failures += 1
                    self._unavailable_ids.update(missing[start:])
                    logger.warning(
                        "Gaia reddening batch query failed for %d star(s) (%s); the rest of the run "
                        "goes without reddening.",
                        len(missing) - start,
                        _failure_reason(failure),
                    )
                    raise
                self._consecutive_failures = 0
                for source_id in chunk:
                    values = values_by_id.get(source_id)
                    self._cache[source_id] = (
                        None if values is None else estimate_from_gaia_values(source_id, *values)
                    )
                self._write_tile_cache(values_by_id)

    def get_reddening(self, gaia_source_id: int) -> ReddeningEstimate | None:
        """Look up the colour excess E(B-V) of one star in Gaia DR3.

        Parameters
        ----------
        gaia_source_id : `int`
            The star's Gaia DR3 source id. A value that is not a positive
            whole number is refused before any query is sent.

        Returns
        -------
        estimate : `ReddeningEstimate` or `None`
            E(B-V) with a note on its source, or `None` when Gaia has no
            usable extinction for the star. The tile cache is read first, then
            memory, then the archive. The answer is kept in memory, so asking
            again does not query Gaia.

        Raises
        ------
        ExternalServiceError
            If Gaia could not be reached, did not answer in time, or the
            driver has stopped asking after repeated failures.
        """
        adql_query = build_reddening_query(gaia_source_id)
        source_id = int(gaia_source_id)
        with self._lock:
            if source_id not in self._cache:
                self._read_tile_cache([source_id])
            if source_id in self._cache:
                return self._cache[source_id]
            self._refuse_when_offline()
            if source_id in self._unavailable_ids:
                raise ExternalServiceError(
                    "The Gaia reddening batch query for this run failed, so this star has no reddening."
                )
            if self._consecutive_failures >= CONSECUTIVE_FAILURE_LIMIT:
                raise ExternalServiceError(
                    "Gaia reddening queries are switched off after repeated failures.",
                    details={"failures": self._consecutive_failures},
                )
            try:
                self.archive_request_count += 1
                result_table = _ask_archive(self._run_query, adql_query, self._timeout_seconds)
                values = _first_row_values(result_table)
            except ExternalServiceError as failure:
                self._consecutive_failures += 1
                logger.warning(
                    "Gaia reddening lookup failed for source %s (%s).", source_id, _failure_reason(failure)
                )
                raise
            self._consecutive_failures = 0
            estimate = None if values is None else estimate_from_gaia_values(source_id, *values)
            self._cache[source_id] = estimate
            if values is not None:
                self._write_tile_cache({source_id: values})
            return estimate
