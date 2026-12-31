"""Ask every outside catalog the same way: stored answer first, live second.

Gaia DR3 star positions were already kept in sky tiles (``catalog_store``).
This module gives every other catalog the same treatment. A question to
SIMBAD, to the AAVSO Variable Star Index (VSX) or to Gaia's variability
classes is asked once for a piece of sky, and the answer is stored with the
time it was fetched (``catalog_answer_store``). The rule for one question is:

1. A stored answer that is younger than the catalog's lifetime is used. Nothing
   goes over the network.
2. Otherwise the catalog is asked live, once, at its preferred server, and
   the new answer is stored. A catalog that failed is not asked again in the
   same run.
3. If the live question fails, the stored answer is used even though it is
   old, and a warning names the catalog and the date of the answer.
4. If nothing is stored and the live question fails, `CatalogUnavailableError`
   is raised, with a warning-level message. The caller then carries on with
   what it has: stars stay "unverified" and the run is not stopped.

An unreachable service is a status, not an error, so every message here is
a warning.

Sky questions are cut into the same HEALPix tiles the Gaia cache uses
(``sky_tiles``). A tile of the right size is asked for once, whatever circle
the caller wanted, so two images of the same field share their answers even
when their centers differ by a few arcseconds. `CatalogUseLog` records each
answer's origin (stored, live, stale or unavailable) so a run can list the
warnings it hit and a test can count live calls.
"""

import contextlib
import contextvars
import logging
from collections.abc import Callable, Generator
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Literal

import numpy as np
from astropy.table import Table, vstack

from astrometricslib._internal.drivers.catalog_answer_store import (
    StoredAnswer,
    read_stored_answer,
    write_stored_answer,
)
from astrometricslib._internal.drivers.gaia_cone_driver import tile_circle
from astrometricslib._internal.drivers.outside_services import (
    ServiceEvent,
    merge_identical_requests,
    record_service_events,
)
from astrometricslib._internal.drivers.sky_tiles import tiles_for_cone
from astrometricslib.foundation.errors import ExternalServiceError
from astrometricslib.foundation.service_run import service_run
from astrometricslib.utilities.exceptions import ONLINE_QUERY_ERRORS

logger = logging.getLogger(__name__)

# How long a stored answer is used before the catalog is asked again, in
# days (design estimate). SIMBAD's
# names and object types change rarely: a star's name and main type are
# fixed, and a new variable-star type appears for a few stars a year. Half a
# year keeps the types current enough for the comparison-star check, and an
# old answer still stands in during an outage.
SIMBAD_ANSWER_LIFETIME_DAYS = 180

# VSX gains new variables every week, and a new listing changes whether a star
# may serve as a comparison star, so its answers are renewed more often.
VSX_ANSWER_LIFETIME_DAYS = 90

# Gaia DR3 is a frozen release: its variability classes never change, so the
# answer is kept for ten years.
GAIA_VARIABILITY_ANSWER_LIFETIME_DAYS = 3650

# The HEALPix level of a stored SIMBAD sky answer.
# Level 7 tiles are about 0.46 degrees across (a quarter of the area of a
# level 6 tile, which is about 0.92 degrees). SIMBAD builds a whole answer
# before it sends any of it, so the time of a question grows with the stars in
# the tile. On the star-rich NGC 7331 field (2026-12-13) a 0.92 degree tile
# timed out at 30 s and the retry took 109 s. A quarter of the area should
# take about a quarter of the time. A typical imaged field then needs four to
# nine tiles, and a tile's answer stays below SIMBAD's row limit even in
# dense Milky Way fields.
SIMBAD_ANSWER_TILE_LEVEL = 7

# The level SIMBAD answers were stored at before the level changed to 7. A
# fresh stored answer at this level still serves a level 7 tile that has none
# of its own (see `answer_for_cone`), so old answers are not wasted and an
# offline run can still read them.
SIMBAD_PREVIOUS_ANSWER_TILE_LEVEL = 6

# The HEALPix level of a stored VSX or Gaia variability sky answer (design
# estimate). Level 5 tiles are about 1.8 degrees across, close to the
# 1.5 degree field one VizieR request used to cover, so a field needs one to
# four requests.
VARIABLE_CATALOG_TILE_LEVEL = 5

CatalogOutcome = Literal["stored", "live", "stale", "unavailable", "skipped"]


class CatalogUnavailableError(ExternalServiceError):
    """A catalog could not be reached and nothing is stored for the question.

    It is a status, not a fault: callers treat the stars as unverified and
    log the message at warning level.
    """

    report = "status"
    log_level = "WARNING"


class LiveLookupOffError(CatalogUnavailableError):
    """A catalog was not asked: live lookups are off and nothing is stored.

    Turning a live lookup off is the user's choice (for SIMBAD, the setting
    ``[Catalogs] ask_simbad_online``), so this is plain information, not a
    warning. Callers that treat an unreachable catalog as a status treat this
    the same way, and they get the answer at once, with no waiting.
    """

    log_level = "INFO"


@dataclass(frozen=True)
class CatalogUse:
    """What happened to one catalog question.

    Attributes
    ----------
    catalog : `str`
        The catalog's name.
    key : `str`
        The question.
    outcome : `str`
        ``"stored"`` (a fresh stored answer was used), ``"live"`` (the
        catalog was asked), ``"stale"`` (the catalog could not be reached and
        an old stored answer was used) or ``"unavailable"`` (no answer at
        all) or ``"skipped"`` (live lookups were off by the user's choice and
        nothing was stored, so the catalog was not asked).
    fetched_at : `datetime.datetime` or `None`
        When the answer used was fetched; `None` for ``"unavailable"``.
    """

    catalog: str
    key: str
    outcome: CatalogOutcome
    fetched_at: datetime | None = None


@dataclass
class CatalogUseLog:
    """The list of catalog questions answered while a scope was open.

    Attributes
    ----------
    uses : `list` [`CatalogUse`]
        One entry per question, in order.
    service_events : `list` [`ServiceEvent`]
        What the outside-service gateway did while the scope was open: the
        requests sent, the failures, the requests refused because a service
        was paused or the launch is offline, the pauses that started and the
        waits the rate limit caused.
    live_off_announced : `set` [`str`]
        The catalogs whose "live lookups are off" line this scope already
        logged (see `announce_live_lookup_off`).
    """

    uses: list[CatalogUse] = field(default_factory=list)
    service_events: list[ServiceEvent] = field(default_factory=list)
    live_off_announced: set[str] = field(default_factory=set)

    def requests_sent(self, service: str | None = None) -> int:
        """Count the requests sent over the network.

        Parameters
        ----------
        service : `str`, optional
            Count only this service's requests.

        Returns
        -------
        count : `int`
            The number of requests, including repeats and failed ones.
        """
        return sum(1 for e in self.service_events if e.kind == "live" and service in (None, e.service))

    def requests_skipped(self, service: str | None = None) -> int:
        """Count the requests refused with no network use.

        Parameters
        ----------
        service : `str`, optional
            Count only this service's requests.

        Returns
        -------
        count : `int`
            The refusals: a service paused, or a launch that is offline.
        """
        return sum(1 for e in self.service_events if e.kind == "skipped" and service in (None, e.service))

    def pause_seconds(self, service: str) -> float:
        """Give the longest pause seen for a service while the scope was open.

        Parameters
        ----------
        service : `str`
            The service's name.

        Returns
        -------
        seconds : `float`
            The longest pause started, or the longest left when a request was
            refused; 0 when the service was never paused.
        """
        return max(
            (
                e.seconds
                for e in self.service_events
                if e.service == service and e.kind in ("paused", "skipped")
            ),
            default=0.0,
        )

    def summary(self) -> str:
        """Say in one line what the questions did.

        Returns
        -------
        text : `str`
            For example ``"12 live, 340 stored; SIMBAD paused 4 min"``.
        """
        parts = [
            f"{self.count('live')} live",
            f"{self.count('stored')} stored",
            f"{self.count('stale')} stale",
        ]
        if self.count("unavailable"):
            parts.append(f"{self.count('unavailable')} unavailable")
        if self.count("skipped"):
            parts.append(f"{self.count('skipped')} not asked (live lookups off)")
        text = ", ".join(parts)
        paused = [
            f"{service} paused {self.pause_seconds(service) / 60:.0f} min"
            for service in dict.fromkeys(e.service for e in self.service_events)
            if self.pause_seconds(service) > 0
        ]
        skipped = self.requests_skipped()
        if paused:
            text += "; " + ", ".join(paused)
        if skipped:
            text += f" ({skipped} requests skipped)"
        return text

    def count(self, outcome: CatalogOutcome, catalog: str | None = None) -> int:
        """Count the questions with one outcome.

        Parameters
        ----------
        outcome : `str`
            One of the `CatalogOutcome` values.
        catalog : `str`, optional
            Count only this catalog's questions.

        Returns
        -------
        count : `int`
            The number of matching questions.
        """
        return sum(1 for use in self.uses if use.outcome == outcome and catalog in (None, use.catalog))

    @property
    def live_calls(self) -> int:
        """Count the questions that went to a live service.

        Returns
        -------
        count : `int`
            The number of ``"live"`` answers.
        """
        return self.count("live")

    def warnings(self) -> list[str]:
        """List one plain sentence for each question that fell short.

        Returns
        -------
        warnings : `list` [`str`]
            For each catalog, one sentence for its stale answers and one for
            its unavailable ones, with the oldest date among the stale ones.
        """
        sentences = []
        for catalog in dict.fromkeys(use.catalog for use in self.uses):
            stale = [use for use in self.uses if use.catalog == catalog and use.outcome == "stale"]
            if stale:
                oldest = min(use.fetched_at for use in stale if use.fetched_at is not None)
                sentences.append(
                    f"{catalog} could not be reached; used stored results from {oldest:%Y-%m-%d}"
                )
            if self.count("unavailable", catalog):
                sentences.append(f"{catalog} could not be reached; no stored results for part of the field")
        for service in dict.fromkeys(e.service for e in self.service_events):
            paused = [
                e for e in self.service_events if e.service == service and e.kind in ("paused", "skipped")
            ]
            if any(e.seconds > 0 for e in paused):
                sentences.append(
                    f"{service} was paused after trouble (up to {self.pause_seconds(service) / 60:.0f} min); "
                    f"{self.requests_skipped(service)} requests were not sent"
                )
        return sentences


_current_log: contextvars.ContextVar[CatalogUseLog | None] = contextvars.ContextVar(
    "catalog_use_log", default=None
)
_refresh_requested: contextvars.ContextVar[bool] = contextvars.ContextVar("catalog_refresh", default=False)


@contextlib.contextmanager
def catalog_use_scope(*, refresh: bool = False) -> Generator[CatalogUseLog]:
    """Record the catalog questions answered inside a ``with`` block.

    Parameters
    ----------
    refresh : `bool`, optional
        Ask the catalogs again even when a fresh stored answer exists. The
        old answer still stands in when the live question fails.

    Yields
    ------
    log : `CatalogUseLog`
        The log, filled as questions are answered. Scopes nest: the inner
        scope's questions are also added to the outer log.
    """
    outer = _current_log.get()
    log = CatalogUseLog()
    log_token = _current_log.set(log)
    refresh_token = _refresh_requested.set(refresh or _refresh_requested.get())
    try:
        with record_service_events(log.service_events):
            yield log
    finally:
        _current_log.reset(log_token)
        _refresh_requested.reset(refresh_token)
        if outer is not None:
            outer.uses.extend(log.uses)
            outer.service_events.extend(log.service_events)
            outer.live_off_announced |= log.live_off_announced


def current_catalog_use_log() -> CatalogUseLog | None:
    """Give the log of the innermost open `catalog_use_scope`.

    Returns
    -------
    log : `CatalogUseLog` or `None`
        The log filled so far, or `None` outside a scope.
    """
    return _current_log.get()


def announce_live_lookup_off(catalog: str, sentence: str) -> None:
    """Log once per scope that a catalog is read from stored answers only.

    Parameters
    ----------
    catalog : `str`
        The catalog's name.
    sentence : `str`
        The line to log at ``INFO`` level. Outside any scope it is logged at
        ``DEBUG`` level, so a long-lived process does not repeat it.
    """
    log = _current_log.get()
    if log is None:
        logger.debug("%s", sentence)
    elif catalog not in log.live_off_announced:
        log.live_off_announced.add(catalog)
        logger.info("%s", sentence)


def describe_outside_requests(log: CatalogUseLog) -> str:
    """Say in one line how many requests a run sent to each outside service.

    Parameters
    ----------
    log : `CatalogUseLog`
        The log of the run's scope.

    Returns
    -------
    text : `str`
        For example ``"SIMBAD 0, VizieR 1, Gaia archive 2 requests"``. The
        counts include repeats and failed requests.
    """
    from astrometricslib._internal.drivers import outside_services

    simbad = log.requests_sent(outside_services.SIMBAD.name)
    vizier = log.requests_sent(outside_services.VIZIER.name)
    gaia = log.requests_sent(outside_services.ESA_GAIA.name)
    return f"SIMBAD {simbad}, VizieR {vizier}, Gaia archive {gaia} requests"


def _note(use: CatalogUse) -> None:
    """Add one entry to the open log, if there is one.

    Parameters
    ----------
    use : `CatalogUse`
        What happened.
    """
    log = _current_log.get()
    if log is not None:
        log.uses.append(use)


def _age_days(fetched_at: datetime, now: datetime) -> float:
    """Give the age of an answer.

    Returns
    -------
    age_days : `float`
        Days between `fetched_at` and `now`.
    """
    return (now - fetched_at).total_seconds() / 86400.0


def read_fresh_answer(catalog: str, key: str, lifetime_days: float) -> StoredAnswer | None:
    """Read a stored answer only if it is still within its lifetime.

    Parameters
    ----------
    catalog, key : `str`
        The question.
    lifetime_days : `float`
        The catalog's lifetime.

    Returns
    -------
    answer : `StoredAnswer` or `None`
        The answer, or `None` when it is missing or too old. No network is
        used.
    """
    stored = read_stored_answer(catalog, key)
    if stored is None or _age_days(stored.fetched_at, datetime.now(UTC)) > lifetime_days:
        return None
    return stored


def answer_through_cache(
    catalog: str,
    key: str,
    lifetime_days: float,
    fetch: Callable[[], Table | None],
    *,
    service: str | None = None,
    allow_live: bool = True,
    fallback_answer: Callable[[], StoredAnswer | None] | None = None,
    live_off_by_choice: bool = False,
) -> Table | None:
    """Answer one catalog question from the store, or live when needed.

    Parameters
    ----------
    catalog : `str`
        The catalog's name, used in messages and as the store's group.
    key : `str`
        The question.
    lifetime_days : `float`
        How long a stored answer counts as fresh.
    fetch : `Callable`
        Asks the catalog live. It returns the rows, or `None` for no rows. It
        raises `ExternalServiceError` (or an online query error) when the
        catalog cannot be reached.
    service : `str`, optional
        The name stored as the answering service. Defaults to `catalog`.
    allow_live : `bool`, optional
        When `False` only a stored answer is used and no network call is
        made; a missing answer then raises `CatalogUnavailableError`.
    fallback_answer : `Callable`, optional
        Gives an older answer of another key (of any age) to stand in when
        the question has no stored answer of its own and nothing fresh was
        got. It is used and recorded as a stale answer.
    live_off_by_choice : `bool`, optional
        `True` when `allow_live` is `False` because the user turned live
        lookups off. A stored answer of any age is then used with no warning
        (nothing failed), and a missing answer raises `LiveLookupOffError`.

    Returns
    -------
    table : `astropy.table.Table` or `None`
        The rows; `None` when the catalog has nothing for the question.

    Raises
    ------
    CatalogUnavailableError
        If the catalog cannot be reached and nothing is stored.
    LiveLookupOffError
        If live lookups are off by choice and nothing is stored.
    """
    now = datetime.now(UTC)
    stored = read_stored_answer(catalog, key)
    if (
        stored is not None
        and _age_days(stored.fetched_at, now) <= lifetime_days
        and not _refresh_requested.get()
    ):
        _note(CatalogUse(catalog, key, "stored", stored.fetched_at))
        return stored.table
    failure: BaseException | None = None
    if allow_live:
        try:
            table = merge_identical_requests(f"{catalog}|{key}", fetch)
        except (ExternalServiceError, *ONLINE_QUERY_ERRORS) as live_error:
            failure = live_error
        else:
            write_stored_answer(catalog, key, table, service or catalog)
            _note(CatalogUse(catalog, key, "live", now))
            return table
    if stored is None and fallback_answer is not None:
        stored = fallback_answer()
    if live_off_by_choice and not allow_live:
        if stored is not None:
            _note(CatalogUse(catalog, key, "stored", stored.fetched_at))
            return stored.table
        _note(CatalogUse(catalog, key, "skipped"))
        raise LiveLookupOffError(f"{catalog} was not asked (live lookups are off) and has no stored results")
    if stored is not None:
        logger.warning(
            "%s could not be reached; used stored results from %s (%.0f days old).",
            catalog,
            f"{stored.fetched_at:%Y-%m-%d}",
            _age_days(stored.fetched_at, now),
        )
        _note(CatalogUse(catalog, key, "stale", stored.fetched_at))
        return stored.table
    _note(CatalogUse(catalog, key, "unavailable"))
    reason = f": {failure}" if failure is not None else ""
    raise CatalogUnavailableError(
        f"{catalog} could not be reached; no stored results for this field{reason}"
        if allow_live
        else f"{catalog} has no stored results for this field"
    ) from failure


@service_run()
def answer_for_cone(
    catalog: str,
    variant: str,
    ra_degrees: float,
    dec_degrees: float,
    radius_degrees: float,
    *,
    healpix_level: int,
    lifetime_days: float,
    fetch_circle: Callable[[float, float, float], Table | None],
    key_columns: tuple[str, ...],
    allow_live: bool = True,
    coarser_level: int | None = None,
    rows_inside_circle: Callable[[Table, float, float, float], Table | None] | None = None,
    live_off_by_choice: bool = False,
) -> Table | None:
    """Answer a circle on the sky by asking for, and storing, whole tiles.

    Every tile that touches the circle is answered through
    `answer_through_cache`. The tile is asked for as the circle that holds it
    (see ``tile_circle``), so the stored answer does not depend on the circle
    the caller wanted. The tiles' rows are joined and rows seen twice (a row
    near a tile edge sits in two tile circles) are kept once. The result
    holds the rows of every touching tile, a little more than the circle.

    Parameters
    ----------
    catalog : `str`
        The catalog's name.
    variant : `str`
        What distinguishes one kind of question to this catalog from another
        (the columns asked for and the row limit), part of the stored key.
    ra_degrees, dec_degrees, radius_degrees : `float`
        The circle wanted.
    healpix_level : `int`
        The tile level.
    lifetime_days : `float`
        The catalog's lifetime.
    fetch_circle : `Callable`
        Asks the catalog live for a circle: ``(ra, dec, radius)`` in degrees.
    key_columns : `tuple` [`str`]
        The columns that identify a row, used to drop rows seen twice.
    allow_live : `bool`, optional
        When `False` only stored tiles are used.
    coarser_level : `int`, optional
        An earlier, coarser tile level. A tile with no fresh stored answer of
        its own is answered from the fresh stored answer of the coarser tile
        that holds it, cut down to the tile's circle, before the catalog is
        asked. Needs `rows_inside_circle`.
    rows_inside_circle : `Callable`, optional
        Keeps the rows of a table inside a circle: ``(table, ra, dec,
        radius)`` in degrees, giving the rows or `None` when there are none.
    live_off_by_choice : `bool`, optional
        As for `answer_through_cache`: `allow_live` is `False` because the
        user turned live lookups off.

    Returns
    -------
    table : `astropy.table.Table` or `None`
        The joined rows; `None` when no tile has any row.

    """
    pieces: list[Table] = []
    tiles_asked_live = 0
    tiles_served_stored = 0
    for tile in tiles_for_cone(ra_degrees, dec_degrees, radius_degrees, healpix_level):
        tile_ra, tile_dec, tile_radius = tile_circle(healpix_level, tile)
        tile_key = f"{variant}|L{healpix_level}|{tile}"
        coarser_key = None
        if coarser_level is not None and rows_inside_circle is not None:
            # The coarser tile that holds this one has the HEALPix nested
            # number of this tile with its last two bits dropped, once per
            # level of difference.
            coarser_key = f"{variant}|L{coarser_level}|{tile >> (2 * (healpix_level - coarser_level))}"
        if (
            coarser_key is not None
            and rows_inside_circle is not None
            and not _refresh_requested.get()
            and read_fresh_answer(catalog, tile_key, lifetime_days) is None
        ):
            coarser = read_fresh_answer(catalog, coarser_key, lifetime_days)
            if coarser is not None:
                _note(CatalogUse(catalog, coarser_key, "stored", coarser.fetched_at))
                tiles_served_stored += 1
                inside = rows_inside_circle(coarser.table, tile_ra, tile_dec, tile_radius)
                if inside is not None and len(inside):
                    pieces.append(inside)
                continue
        asked_live = False

        def fetch(ra: float = tile_ra, dec: float = tile_dec, radius: float = tile_radius) -> Table | None:
            """Ask the catalog live for this tile's circle.

            Returns
            -------
            table : `astropy.table.Table` or `None`
                The rows.
            """
            nonlocal asked_live
            asked_live = True
            return fetch_circle(ra, dec, radius)

        def older_coarser_answer(
            key: str | None = coarser_key,
            ra: float = tile_ra,
            dec: float = tile_dec,
            radius: float = tile_radius,
        ) -> StoredAnswer | None:
            """Give the coarser tile's answer, of any age, cut to this tile.

            Returns
            -------
            answer : `StoredAnswer` or `None`
                The answer, or `None` when nothing is stored or no rows are
                in the tile.
            """
            if key is None or rows_inside_circle is None:
                return None
            coarser_stored = read_stored_answer(catalog, key)
            if coarser_stored is None or coarser_stored.table is None:
                return None
            return replace(coarser_stored, table=rows_inside_circle(coarser_stored.table, ra, dec, radius))

        piece = answer_through_cache(
            catalog,
            tile_key,
            lifetime_days,
            fetch,
            allow_live=allow_live,
            fallback_answer=older_coarser_answer,
            live_off_by_choice=live_off_by_choice,
        )
        if asked_live:
            tiles_asked_live += 1
        else:
            tiles_served_stored += 1
        if piece is not None and len(piece):
            pieces.append(piece)
    logger.info(
        "%s sky question of %d tiles: %d asked live (one request each), %d served from stored answers.",
        catalog,
        tiles_asked_live + tiles_served_stored,
        tiles_asked_live,
        tiles_served_stored,
    )
    if not pieces:
        return None
    joined = vstack(pieces, metadata_conflicts="silent") if len(pieces) > 1 else pieces[0]
    # The name column differs by astroquery version, so only the key columns
    # this table has are used.
    key_columns = tuple(column for column in key_columns if column in joined.colnames)
    if len(pieces) > 1 and key_columns:
        # A row's identity is the text of its key cells. The cells of a column
        # are read at once (`tolist`), because reading them one at a time from
        # a table took 8 s for 170,000 rows on M 27.
        texts = [[str(value) for value in joined[column].tolist()] for column in key_columns]
        seen: set[tuple] = set()
        keep = np.zeros(len(joined), dtype=bool)
        for index, identity in enumerate(zip(*texts, strict=True)):
            if identity not in seen:
                seen.add(identity)
                keep[index] = True
        joined = joined[keep]
    return joined
