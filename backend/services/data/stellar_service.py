"""Purpose: Serve the app's star catalog, sky map sources and visibility.

Description: `StellarService` answers the Astronomy Manager's and the
Planetarium's requests by calling the libraries: `StellarCatalog.query` for
star listings, counts and spectral classes, `Visualization.get_star_overlay`
for the image overlay, and `Wayfinder.planner` for sky map sources and
visibility. It adds only
what a server needs on top: caching of the slow whole-catalog answers, a
limit on how many period searches run at once, archiving a star before it
is deleted, the mapping from the app's request arguments to library
arguments, and the summary rows the app's lists read.
"""

import logging
import math
import os
import threading
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, TypeVar

from astrometricslib import Astrometrics, StellarObject, Target
from astrometricslib.arguments import Page
from astrometricslib.drivers import (
    VersionedCache,
    is_path_inside,
    read_data_versions,
    resolve_mounted_path,
)
from astrometricslib.exceptions import (
    AstrometricsError,
    ConfigurationError,
    ConflictError,
    InvalidArgumentError,
    NotFoundError,
)
from backend.rpc_answers import (
    CatalogSourcesResult,
    ConstellationLineSegment,
    DeepCatalogStatus,
    DetectedFieldObjectsAnswer,
    FilteredStarsAnswer,
    OverlayStars,
    PlacedTarget,
    PlanetariumCounts,
    SkySourceAnswer,
    StackSkyPicture,
    StarData,
    SunPlace,
    VisibilityAnswer,
)
from backend.services.data.brightness import brightness_values, zero_points_of_frames
from backend.services.data.constellation_lines import read_constellation_lines
from backend.services.data.delete_answer import DeleteAnswer, delete_answer
from backend.services.data.deletion_archive import archive_record_before_delete
from backend.services.data.detected_field_objects import DetectedFieldObjects
from backend.services.data.detected_stars import DetectedStars
from backend.services.data.offline_catalog_status import OfflineCatalogReport, build_offline_catalog_report
from backend.services.data.stack_kinds import default_configuration_id, newest_stack_path
from backend.services.data.star_transfer import (
    StarTransfer,
    star_to_transfer,
)
from backend.services.data.target_transfer import drawn_axes

logger = logging.getLogger(__name__)

_Answer = TypeVar("_Answer")

SUN_PLACE_OFFSETS = (timedelta(hours=-24), timedelta(), timedelta(hours=24))
"""The moments around the shown time that the Sun's place is given for. The
Planetarium draws the Sun between them: it moves about a degree a day, so a
straight line between places a day apart is off by far less than its own
half-degree width."""

# The command that downloads the deep-star catalog the Planetarium draws
# from. Sent to the UI with the catalog's status so the first-launch prompt
# shows the same command the script documents.
DEEP_CATALOG_INSTALL_COMMAND = "python -m wayfindinglib.scripts.build_deep_star_catalog"

# How many period searches may run at once. A search is a few seconds of
# work on one processor core (a dip search shuffles the light curve 150 to
# 300 times), so two at a time cannot swamp the computer, while a click
# never waits behind a long stacking job the way it would if it shared the
# heavy-job slots that stacking and image analysis use.
_MAXIMUM_CONCURRENT_PERIOD_SEARCHES = 2

# The whole-catalog answers (per-target counts, class counts, a class's
# stars) each read every star's summary, which takes seconds on a large
# library. They are kept until the star catalog's data version
# (`star_catalog_version`, the library's write counter of its stars) says a
# write has happened, not on a timer. The version comes from a counter in
# the database, so it sees a write by another program too. This is only the
# fallback: how long an answer may be served for a version already confirmed
# current, in case a write was made by raw SQL that did not count itself.
_CATALOG_ANSWER_CACHE_FALLBACK_MAX_AGE_SECONDS = 300.0

SHARED_WAIT_SECONDS = 40.0
"""How long a request waits for the same answer that is being worked out. It is
just under the 45 seconds after which the app gives up."""

# How many overlay answers are remembered (see
# `get_astrometry_overlay_stars`).
_OVERLAY_CACHE_SIZE = 64

# The most count answers kept, one per scope (the library, a target or a set
# of targets). Kept apart from the overlay cache so a run of filter changes
# does not push its entries out.
_COUNTS_CACHE_SIZE = 32

# Most stars one overlay answer places when the app gives a limit.
_OVERLAY_STAR_CAP = 200

# The app's ``filter_type`` values and the library filter each one sets.
_SPECTRA_FILTERS = ("with spectra", "spectra", "hasspectra")
_PHOTOMETRY_FILTERS = ("with photometry", "photometry", "hasphotometry")

# The spectral classes the count chips show, hottest first, then carbon (C)
# and Wolf-Rayet (W) stars.
MEASURED_CLASSES = ("O", "B", "A", "F", "G", "K", "M", "C", "W")


# The spectral lines the Planetarium's By feature list offers, in order shown.
# These are the names `astrometrics.stars.query(feature=...)` accepts; see the
# docstring of that method for what each match means.
SPECTRAL_LINE_NAMES = ("H-alpha", "H-beta", "H-gamma", "H-delta", "Ca H&K", "Mg b", "Na D", "G band (CH)")

# Most stars one Astronomy Manager page lists, also when it asks for all.
_LISTING_PAGE_CAP = 500


def star_catalog_version(astrometrics: Astrometrics) -> str | None:
    """Read the library's opaque version of the star catalog.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library.

    Returns
    -------
    version : `str` or `None`
        The text, or `None` when the library cannot be read, so no answer is
        kept.
    """
    counters = _library_counters(astrometrics)
    return None if counters is None else str(counters.get("stars", 0))


def _library_counters(astrometrics: Astrometrics) -> dict[str, int] | None:
    """Read how often each kind of the library's data was written.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library.

    Returns
    -------
    counters : `dict` [`str`, `int`] or `None`
        The write count of each kind (``"targets"``, ``"stars"``,
        ``"quality"``), by any program, or `None` when the library cannot be
        read.
    """
    return read_data_versions(str(Path(astrometrics.config.get_library_path()) / "astrometrics.db"))


def library_version(astrometrics: Astrometrics) -> tuple[str, str, str] | None:
    """Read the library's opaque versions of its targets, quality and stars.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library.

    Returns
    -------
    version : `tuple` [`str`, `str`, `str`] or `None`
        The three texts, or `None` when the library cannot be read, so no
        answer is kept. A write of any of the three changes one of them.
    """
    counters = _library_counters(astrometrics)
    if counters is None:
        return None
    return (
        str(counters.get("targets", 0)),
        str(counters.get("quality", 0)),
        str(counters.get("stars", 0)),
    )


def _rounded(value: Any, digits: int) -> Any:
    """Round a number, leaving `None` and non-numbers alone.

    Returns
    -------
    value : `Any`
        The rounded number, or the value as it was.
    """
    if isinstance(value, int | float) and not isinstance(value, bool):
        return round(float(value), digits)
    return value


def _summary_row(summary: Any) -> dict[str, Any]:
    """Describe one star summary as the summary row the app's lists read.

    Parameters
    ----------
    summary : `StarSummary`
        The star's summary, read from the library's indexed columns.

    Returns
    -------
    row : `dict` [`str`, `Any`]
        ``id``, ``name``, ``ra``, ``dec``, ``target_ids``, ``has_spectra``,
        ``has_photometry``, ``magnitude``, ``has_catalog_magnitude`` and
        ``spectral_type`` (the class letter our own best spectrum gave; empty
        when the star has no typed spectrum).
    """
    return {
        "id": summary.id,
        "name": summary.name,
        "ra": summary.ra_deg,
        "dec": summary.dec_deg,
        "target_ids": summary.target_ids,
        "has_spectra": summary.has_spectra,
        "has_photometry": summary.has_photometry,
        "magnitude": summary.magnitude,
        "has_catalog_magnitude": summary.magnitude is not None,
        "spectral_type": summary.spectral_class or "",
    }


def _star_at(star_id: str, name: str, ra_deg: float, dec_deg: float) -> dict[str, Any]:
    """Make a point in the sky, for a visibility answer.

    Parameters
    ----------
    star_id : `str`
        The id of the point.
    name : `str`
        Its name.
    ra_deg, dec_deg : `float`
        Its position in degrees.

    Returns
    -------
    point : `dict` [`str`, `Any`]
        ``id``, ``name``, ``ra_deg`` and ``dec_deg``, the form the planning
        library takes for a point. It is not a library star: those are only
        stars detected in our images.
    """
    return {"id": star_id, "name": name, "ra_deg": ra_deg, "dec_deg": dec_deg}


def _overlay_reference_image_path(target: Any, default_configuration_id: str | None = None) -> str | None:
    """Find the image the overlay star positions are measured on.

    Used only to notice when that image changes, so a remembered overlay is
    not served for a new image.

    Parameters
    ----------
    target : `Any`
        The target record, or `None` when the target is unknown.
    default_configuration_id : `str`, optional
        The id of the default observatory configuration, whose newest image
        stack comes first.

    Returns
    -------
    path : `str` or `None`
        The newest image stack's path, or `None` when the target has none.
    """
    if target is None:
        return None
    return newest_stack_path(target, spectral=False, default_configuration_id=default_configuration_id)


_DARK_EDGE_SLACK = timedelta(minutes=2)
"""A time this close to an end of the darkness is taken to be at it."""


def observable_kind(
    observable_from: str | None, observable_until: str | None, dark_from: datetime, dark_until: datetime
) -> str:
    """Say how an object's time lies in the darkness.

    Parameters
    ----------
    observable_from, observable_until : `str` or `None`
        The library's times (ISO 8601); both `None` when not tonight.
    dark_from, dark_until : `datetime`
        The darkness; during it, ``dark_from`` is the present moment.

    Returns
    -------
    kind : `str`
        ``"all_night"``, ``"until"`` (from the start of the dark), ``"from"``
        (to its end), ``"between"`` or ``"not_tonight"``.
    """
    if observable_from is None or observable_until is None:
        return "not_tonight"
    at_start = datetime.fromisoformat(observable_from) - dark_from <= _DARK_EDGE_SLACK
    at_end = dark_until - datetime.fromisoformat(observable_until) <= _DARK_EDGE_SLACK
    if at_start:
        return "all_night" if at_end else "until"
    return "from" if at_end else "between"


class StellarService:
    """Answer the app's star catalog, sky map and visibility requests."""

    def __init__(
        self, config: Any, astrometrics: Astrometrics | None = None, wayfinder: Any | None = None
    ) -> None:
        """Hold the libraries and set up the caches.

        Parameters
        ----------
        config : `AppConfiguration`
            The application configuration.
        astrometrics : `Astrometrics`, optional
            The science library. Built from ``config`` when omitted.
        wayfinder : `Wayfinder`, optional
            The planning library. Built on first use when omitted.
        """
        self.config = config
        self._overlay_cache = VersionedCache(maximum_entries=_OVERLAY_CACHE_SIZE)
        self._counts_cache = VersionedCache(maximum_entries=_COUNTS_CACHE_SIZE)
        self.astrometrics = astrometrics or Astrometrics(config)
        self._wayfinder = wayfinder
        # When it was worked out, and the start and end of that darkness.
        self._dark_kept: tuple[datetime, datetime, datetime] | None = None
        self._no_site_noted = False
        self._detected_field_objects = DetectedFieldObjects(self.astrometrics)
        self._detected_stars = DetectedStars(self.astrometrics)
        self._period_search_slots = threading.BoundedSemaphore(_MAXIMUM_CONCURRENT_PERIOD_SEARCHES)
        self._catalog_answers: dict[str, tuple[float, int, Any]] = {}
        self._catalog_answers_lock = threading.Lock()
        # One lock per question, so two requests for the same slow answer
        # make one scan between them instead of racing two.
        self._catalog_compute_locks: dict[str, threading.Lock] = {}
        self._announced_catalog_version: int | None = None
        self._socket_manager = None

    def set_socket_manager(self, socket_manager: Any) -> None:
        """Give this service a socket manager to notify the UI through.

        Set once, after construction, by `backend.container` -- the socket
        manager is built after this service is, so it can't be a
        constructor argument. Notifications are silently skipped until
        this is called (e.g. in a test that constructs `StellarService`
        directly).

        Parameters
        ----------
        socket_manager : `SocketManager`
            Socket manager used to broadcast catalog-change events to
            connected UI clients.
        """
        self._socket_manager = socket_manager

    @property
    def wayfinder(self) -> Any:
        """The planning library, built on first use when not injected.

        Returns
        -------
        wayfinder : `Wayfinder`
            The injected instance, or one built over the configuration.
        """
        if self._wayfinder is None:
            from wayfindinglib import Wayfinder

            self._wayfinder = Wayfinder(config=self.config)
        return self._wayfinder

    def _cached_catalog_answer(self, key: str, compute: Callable[[], _Answer]) -> _Answer:
        """Answer a whole-catalog question, reusing the last answer if current.

        Freshness is checked against the library's star write counter
        rather than a timer, so nothing is recomputed while the catalog is
        unchanged. `_CATALOG_ANSWER_CACHE_FALLBACK_MAX_AGE_SECONDS` is only a
        backstop for a write that counter missed.

        Only one thread computes a given answer at a time; others asking for
        the same answer wait for it rather than starting a second scan.

        An empty answer (no targets, no classes) is never kept, so a catalog
        that was still empty at start-up cannot hide the data that arrives
        later.

        The first answer computed for a new catalog version broadcasts a
        ``"catalog:changed"`` UI event (see `set_socket_manager`), so a
        connected client can refetch instead of polling on a timer.

        Parameters
        ----------
        key : `str`
            Names the question, such as ``"class_counts"``.
        compute : `Callable`
            Computes the answer from the library.

        Returns
        -------
        answer : `Any`
            The cached or newly computed answer.

        Raises
        ------
        ConflictError
            If a scan of the same answer is still running after the wait.
        """
        with self._catalog_answers_lock:
            compute_lock = self._catalog_compute_locks.setdefault(key, threading.Lock())

        # A request that arrives while the same answer is being computed
        # waits here, then finds the finished answer in the cache.
        # Wait for a running scan of the same answer only as long as a client
        # would; after that the request is refused so it frees its thread.
        if not compute_lock.acquire(timeout=SHARED_WAIT_SECONDS):
            logger.info("Catalog answer %r refused: the scan is still running", key)
            raise ConflictError(
                "The star catalog is busy with other large reads. Try again in a moment.",
                details={"reason": "busy"},
                retryable=True,
            )
        try:
            current_version = star_catalog_version(self.astrometrics)
            now = time.monotonic()
            with self._catalog_answers_lock:
                cached = self._catalog_answers.get(key)
                if cached is not None and current_version is not None:
                    cached_at, cached_version, answer = cached
                    if (
                        cached_version == current_version
                        and now - cached_at < _CATALOG_ANSWER_CACHE_FALLBACK_MAX_AGE_SECONDS
                    ):
                        return answer

            answer = compute()

            if not answer:
                # An empty answer is cheap to compute again and often wrong,
                # because the library may not be filled yet (start-up, or a
                # library copy swapped in). Keeping it would show "0 stars"
                # for every target until the cache expires. Not keeping it
                # also means the first real answer is announced.
                return answer

            with self._catalog_answers_lock:
                self._catalog_answers[key] = (now, current_version, answer)
                announce = self._announced_catalog_version != current_version
                self._announced_catalog_version = current_version
        finally:
            compute_lock.release()
        if announce:
            self._notify_catalog_changed()
        return answer

    def _notify_catalog_changed(self) -> None:
        """Tell connected UI clients the stellar catalog changed.

        A no-op until `set_socket_manager` has been called.
        """
        if self._socket_manager is None:
            return
        self._socket_manager.broadcast_ui_event_sync("catalog:changed", {"dataset": "stellar_catalog"})

    def _allowed_image_roots(self) -> list[str]:
        """List the folders an overlay image may be in.

        Returns
        -------
        roots : `list` [`str`]
            The real paths of the library folder, plus the frames and
            stacks folders when the configuration names them.
        """
        roots = [Path(self.config.get_library_path())]
        for getter in ("get_frames_path", "get_stacks_path"):
            method = getattr(self.config, getter, None)
            if callable(method):
                roots.append(Path(method()))
        return [os.path.realpath(root) for root in roots]

    def _checked_image_path(self, image_path: str) -> str:
        """Refuse an image path that is outside the library folders.

        Returns
        -------
        path : `str`
            The resolved path.

        Raises
        ------
        InvalidArgumentError
            If the path is not inside the library, frames or stacks folder.
        """
        # The same check the AI tools make (`_check_path_sandbox` in
        # mcp_servers/common/tool_registry.py), so both refuse the same paths.
        resolved = os.path.realpath(resolve_mounted_path(image_path))
        if not any(is_path_inside(root, resolved) for root in self._allowed_image_roots()):
            raise InvalidArgumentError("The image must be inside the library folders.")
        return resolved

    def get_astrometry_overlay_stars(
        self, target_id: str, limit: int = 35, image_path: str | None = None
    ) -> OverlayStars:
        """Place a target's catalog stars on an image, remembering answers.

        Working out the overlay for a target with tens of thousands of
        stars takes seconds. The answer only changes when the library
        data (see `library_version`) or the
        image changes, so it is kept in a `VersionedCache` (the 64 most
        recent) and reused until one of them does.

        Parameters
        ----------
        target_id : `str`
            Target identifier to retrieve overlay stars for.
        limit : `int`, optional
            Maximum number of stars to return (default 35). Zero or less
            returns every star the library places, up to its cap.
        image_path : `str`, optional
            The image the app is showing. The stars are placed on it. By
            default, the target's current stack. It must be inside the
            library, frames or stacks folder; otherwise the call is refused.

        Returns
        -------
        result : `dict`
            ``stars``: one `OverlayStar` per star, with the keys ``id``,
            ``name``, ``x``, ``y``, ``spectral_type``,
            ``is_catalog_identified``, ``reference_width``,
            ``reference_height`` and ``radius_px``.
            ``reason``: why there are no stars when the image has no sky
            solution, else `None`.
        """
        if not target_id:
            return {"stars": [], "reason": None}
        checked_path = self._checked_image_path(image_path) if image_path else None
        try:
            target = self.astrometrics.targets.get(target_id)
            reference_path = checked_path or _overlay_reference_image_path(
                target, default_configuration_id(self.astrometrics)
            )
            image_time = Path(reference_path).stat().st_mtime_ns if reference_path else 0
            key = (target_id, limit, str(reference_path), image_time)
        except AstrometricsError, OSError:
            return self._compute_overlay(target_id, limit, checked_path)

        # The version is the library's write counters, which see a write by
        # any program, so the answer is rebuilt after any change to the stars,
        # the targets or the quality rows.
        return self._overlay_cache.get_or_build(
            key,
            lambda: library_version(self.astrometrics),
            lambda: self._compute_overlay(target_id, limit, checked_path),
        )

    def _compute_overlay(self, target_id: str, limit: int, image_path: str | None = None) -> dict[str, Any]:
        """Ask the library to place a target's stars on an image.

        Returns
        -------
        result : `dict`
            ``stars``: the library's overlay stars, with the app's camelCase
            keys. ``reason``: why there are none, or `None`.
        """
        # The library reads the target again under each spelling of its id,
        # so a target record it does not hold still finds its stars.
        target = self.astrometrics.targets.get(target_id) or Target(id=target_id)
        # A limit of zero or less places every star; a positive limit is
        # cut to the most stars one overlay draws.
        cap = min(limit, _OVERLAY_STAR_CAP) if limit and limit > 0 else None
        overlay = self.astrometrics.visualization.get_star_overlay(
            target, image=image_path or None, limit=cap
        )
        return {
            "stars": [star.model_dump() for star in overlay.stars],
            "reason": overlay.reason,
        }

    def _query_listing(
        self,
        target_id: str | None,
        search: str | None,
        filter_type: str | None,
        limit: int | None,
        offset: int,
    ) -> Any:
        """Run a star listing query with the app's scope arguments.

        Parameters
        ----------
        target_id : `str`, optional
            Restrict to stars belonging to this target.
        search : `str`, optional
            Text to find in a star's id or name.
        filter_type : `str`, optional
            The app's filter, such as ``"With Spectra"`` or
            ``"photometry"``. An unknown value filters nothing.
        limit : `int`
            Most stars to return.
        offset : `int`
            How many matching stars to skip.

        Returns
        -------
        page : `Page` [`StarSummary`]
            The library's answer, or an empty page when ``target_id`` names
            no target. A scoped, searched or filtered listing is sorted most
            useful first; a plain browse is in id order.
        """
        return self._run_listing_query(target_id, search, filter_type, limit, offset)

    def _run_listing_query(
        self,
        target_id: str | None,
        search: str | None,
        filter_type: str | None,
        limit: int | None,
        offset: int,
    ) -> Any:
        """Ask the library for a star listing, without any limiting.

        Parameters are those of `_query_listing`.

        Returns
        -------
        page : `Page` [`StarSummary`]
            The library's answer.
        """
        needle = search.strip() if search and search.strip() else None
        normalized_filter = filter_type.strip().lower() if filter_type else ""
        target = None
        if target_id:
            target = self.astrometrics.targets.get(target_id)
            if target is None:
                return Page[Any](items=(), total=0)
        return self.astrometrics.stars.query(
            target=target,
            text=needle,
            has_spectra=True if normalized_filter in _SPECTRA_FILTERS else None,
            has_photometry=True if normalized_filter in _PHOTOMETRY_FILTERS else None,
            order_by="useful" if (target_id or needle or filter_type) else "id",
            limit=limit,
            offset=offset,
        )

    def count_displayable_stellar_objects(
        self,
        target_id: str | None = None,
        search: str | None = None,
        filter_type: str | None = None,
    ) -> int:
        """Count the stars a scoped, filtered listing would return.

        Single-frame photometry detections are not counted.

        Parameters
        ----------
        target_id : `str`, optional
            Restrict to stars belonging to this target.
        search : `str`, optional
            Text to find in a star's id or name.
        filter_type : `str`, optional
            Filter category, e.g. "With Spectra" / "spectra" or
            "With Photometry" / "photometry".

        Returns
        -------
        total : `int`
            Number of stars matching `target_id`, `search`, and
            `filter_type`.
        """
        return self._query_listing(target_id, search, filter_type, 0, 0).total

    def get_displayable_stellar_object_summaries(
        self,
        target_id: str | None = None,
        limit: int | None = 100,
        offset: int | None = 0,
        search: str | None = None,
        filter_type: str | None = None,
    ) -> list[StarTransfer]:
        """List one page of star summaries for the Astronomy Manager.

        Single-frame photometry detections are left out.

        Parameters
        ----------
        target_id : `str`, optional
            Restrict to stars belonging to this target.
        limit : `int`, optional
            Maximum number of stars to return. Defaults to 100. Zero or
            `None` returns every match (the library caps a page at 500).
        offset : `int`, optional
            Number of initial matching stars to skip for pagination.
            Defaults to 0.
        search : `str`, optional
            Text to find in a star's id or name.
        filter_type : `str`, optional
            Filter category, e.g. "With Spectra" / "spectra" or
            "With Photometry" / "photometry".

        Returns
        -------
        summaries : `list` [`dict`]
            One summary row per star (``id``, ``name``, ``ra``, ``dec``,
            ``target_ids``, ``has_spectra``, ``has_photometry``,
            ``magnitude``, ``has_catalog_magnitude`` and ``spectral_type``).
            A listing for a target, a search or a filter is sorted with
            spectra first, then named stars, then photometry, then
            brightest first; an unfiltered listing is in id order.
        """
        capped_limit = min(limit, _LISTING_PAGE_CAP) if limit is not None and limit > 0 else _LISTING_PAGE_CAP
        capped_offset = max(0, offset or 0)
        rows = self._run_summary_listing(target_id, search, filter_type, capped_limit, capped_offset)
        return [dict(row) for row in rows]

    def _run_summary_listing(
        self,
        target_id: str | None,
        search: str | None,
        filter_type: str | None,
        limit: int,
        offset: int,
    ) -> list[dict[str, Any]]:
        """Build one page of summary rows, without any limiting.

        Parameters are those of `_query_listing`.

        Returns
        -------
        rows : `list` [`dict`]
            One summary row per listed star, from the library's indexed
            columns alone.
        """
        page = self._run_listing_query(target_id, search, filter_type, limit, offset)
        return [_summary_row(summary) for summary in page]

    def warm_catalog_summary_cache(self) -> None:
        """Compute the slow whole-catalog answers now, so they are cached.

        Call this once during backend startup, so a user who opens the
        Astronomy Manager first does not wait for the per-target counts there.
        It also looks up one id that no star has, which builds the library's
        map of spelling-free star ids, so the first Planetarium click on a
        star does not wait for it.
        """
        self.get_target_data_availability()
        self.get_object("warm-up: no such star")

    def get_target_data_availability(self) -> dict[str, StarData]:
        """Say how many stars each target has, and what data they have.

        Returns
        -------
        availability : `dict` [`str`, `dict` [`str`, `bool` or `int`]]
            One entry per target id a star belongs to, each holding
            ``has_spectra`` and ``has_photometry`` (true if any of that
            target's stars has that kind of data) and ``star_count`` (how
            many stars belong to it).
        """

        def compute() -> dict[str, dict[str, bool | int]]:
            """Count each target's stars with the library's star query.

            Returns
            -------
            availability : `dict`
                The counts, with the app's camelCase keys.
            """
            stars = self.astrometrics.stars
            counts: dict[str, dict[str, bool | int]] = {}
            for target in self.astrometrics.targets.query():
                total = stars.query(target=target, limit=0).total
                if total:
                    counts[target.id] = {
                        "star_count": total,
                        "has_spectra": stars.query(target=target, has_spectra=True, limit=0).total > 0,
                        "has_photometry": stars.query(target=target, has_photometry=True, limit=0).total > 0,
                    }
            return counts

        return self._cached_catalog_answer("target_counts", compute)

    def get_planetarium_counts(
        self, target: str | None = None, target_ids: list[str] | None = None
    ) -> PlanetariumCounts:
        """Count the stars and galaxies the Planetarium's chips show.

        Inside one target, or the whole library, every count is one indexed
        count query (``limit=0``), so the answer takes a few milliseconds.
        Inside a set of targets the stars of each target are listed once and
        merged, so a star that two targets share counts once. The answer is
        kept until a star, target or quality write changes the library.

        Parameters
        ----------
        target : `str`, optional
            A target id. Stars and galaxies are counted only inside this
            target. Left out, the whole library is counted.
        target_ids : `list` [`str`], optional
            Count only inside these targets (the ones the target list shows
            under the camera, catalog and search filters). An empty list
            counts nothing, so every count is zero. Used instead of
            ``target`` when given.

        Returns
        -------
        counts : `dict` [`str`, `Any`]
            ``measured`` (stars with photometry or a spectrum), ``variable``
            (our period or dip search found something), ``emission``
            (emission-line stars), ``galaxies`` (the distinct galaxies the
            image stacks show, see `get_detected_field_objects`),
            ``detected_stars`` (the distinct stars the image stacks detected,
            see `DetectedStars.read`; the Stars chip shows it) and
            ``classes`` (a dict of the stars of each measured class O, B, A,
            F, G, K, M, C and W) and
            ``lines`` (a dict of the stars that show each spectral line in
            `SPECTRAL_LINE_NAMES`).
        """
        scope: str | tuple[str, ...] | None = None if target is None or target == "" else target
        if target_ids is not None:
            scope = tuple(sorted(set(target_ids)))
        counts = self._counts_cache.get_or_build(
            ("planetarium_counts", scope),
            lambda: library_version(self.astrometrics),
            lambda: self._count_planetarium(scope),
        )
        # The galaxies and detected stars come from files an astrometry run
        # saves without touching the database, so they are not kept with the
        # cached counts (each stack's answer is kept by its file).
        if isinstance(scope, tuple):
            galaxies = self._detected_field_objects.read(target_ids=scope)["galaxy_count"]
            detected = self._detected_stars.read(target_ids=scope)["star_count"]
        else:
            galaxies = self._detected_field_objects.read(scope)["galaxy_count"]
            detected = self._detected_stars.read(scope)["star_count"]
        return {**counts, "galaxies": galaxies, "detected_stars": detected}

    def _count_planetarium(self, target_id: str | tuple[str, ...] | None) -> dict[str, Any]:
        """Run the count queries behind `get_planetarium_counts`.

        Parameters
        ----------
        target_id : `str`, `tuple` [`str`] or `None`
            The target to count inside, the set of targets, or `None` for
            the whole library.

        Returns
        -------
        counts : `dict` [`str`, `Any`]
            The counts, as `get_planetarium_counts` describes them.
        """
        if isinstance(target_id, tuple):
            return self._count_planetarium_in_targets(target_id)
        stars = self.astrometrics.stars
        scope: dict[str, Any] = {}
        known_target = None
        if target_id is not None:
            known_target = self.astrometrics.targets.get(target_id)
            if known_target is None:
                # A name that is not a library target has no stars of its own.
                return self._empty_counts()
            scope = {"target": known_target}

        def total(**filters: Any) -> int:
            """Count the stars that match the scope and these filters.

            Returns
            -------
            count : `int`
                The number of matches.
            """
            return stars.query(**scope, **filters, limit=0).total

        # Photometry or a spectrum: the stars with a spectrum, plus the
        # stars with photometry only.
        measured = total(has_spectra=True) + total(has_photometry=True, has_spectra=False)
        return {
            "measured": measured,
            "variable": total(variable=True),
            "emission": total(emission=True),
            "classes": {letter: total(spectral_class=letter) for letter in MEASURED_CLASSES},
            "lines": {name: total(feature=name) for name in SPECTRAL_LINE_NAMES},
        }

    @staticmethod
    def _empty_counts() -> dict[str, Any]:
        """Give the counts of a scope with no stars.

        Returns
        -------
        counts : `dict` [`str`, `Any`]
            Every count zero.
        """
        return {
            "measured": 0,
            "variable": 0,
            "emission": 0,
            "classes": dict.fromkeys(MEASURED_CLASSES, 0),
            "lines": dict.fromkeys(SPECTRAL_LINE_NAMES, 0),
        }

    def _stars_in_targets(self, target_ids: Sequence[str]) -> dict[str, Any]:
        """List the stars of a set of targets, each star once.

        The library lists one target at a time, and a star can belong to two
        targets, so the lists are merged by star id. The chip counts and the
        filtered star list both use this, so they cover the same stars.

        Parameters
        ----------
        target_ids : `~collections.abc.Sequence` [`str`]
            The targets to list inside. A name that is not a library target
            adds nothing.

        Returns
        -------
        members : `dict` [`str`, `Any`]
            Each star's summary, by star id.
        """
        members: dict[str, Any] = {}
        for name in target_ids:
            known_target = self.astrometrics.targets.get(name)
            if known_target is None:
                continue
            for summary in self.astrometrics.stars.query(target=known_target).items:
                members.setdefault(summary.id, summary)
        return members

    def _count_planetarium_in_targets(self, target_ids: tuple[str, ...]) -> dict[str, Any]:
        """Count the stars of a set of targets, each star once.

        The library counts inside one target at a time, and a star can
        belong to two targets, so each target's stars are listed and merged
        by star id. A spectral line is counted from the library's list of
        stars that show it, cut down to the stars of the set.

        Parameters
        ----------
        target_ids : `tuple` [`str`]
            The targets to count inside.

        Returns
        -------
        counts : `dict` [`str`, `Any`]
            The counts, as `get_planetarium_counts` describes them.
        """
        stars = self.astrometrics.stars
        members = self._stars_in_targets(target_ids)
        if not members:
            return self._empty_counts()
        measured = [star for star in members.values() if star.has_spectra or star.has_photometry]
        classes = dict.fromkeys(MEASURED_CLASSES, 0)
        for star in measured:
            letter = star.spectral_class
            if letter in classes:
                classes[letter] += 1
        lines = {
            name: sum(1 for star in stars.query(feature=name).items if star.id in members)
            for name in SPECTRAL_LINE_NAMES
        }
        return {
            "measured": len(measured),
            "variable": sum(1 for star in members.values() if star.variable),
            "emission": sum(1 for star in members.values() if star.emission),
            "classes": classes,
            "lines": lines,
        }

    def get_galaxy_targets(self) -> list[str]:
        """List the library targets that are, or show, a galaxy.

        The Galaxies chip filters the target list with this answer: a target
        is listed when its own object category is ``"galaxy"``, or when one
        of its image stacks shows a galaxy (or a group of galaxies).

        Returns
        -------
        target_ids : `list` [`str`]
            The id of each such target.
        """
        ids = {entry.id for entry in self.astrometrics.targets.query() if entry._category == "galaxy"}
        for item in self._detected_field_objects.read()["objects"]:
            if item["kind"] in ("galaxy", "group"):
                ids.update(item["seen_in"])
        return sorted(ids)

    def get_detected_field_objects(self) -> DetectedFieldObjectsAnswer:
        """List every galaxy, nebula and group the library's image stacks show.

        The Planetarium draws the objects on the sky and counts the galaxies.
        Spectral stacks are left out. See `DetectedFieldObjects.read` for how
        the objects are merged; the names here are the app's camel-case ones.

        Returns
        -------
        answer : `dict` [`str`, `Any`]
            ``objects`` (each with ``name``, ``simbad_id``, ``kind``, ``ra``,
            ``dec``, ``major_axis_arcmin``, ``minor_axis_arcmin``,
            ``position_angle_deg`` or `None`, ``shape_assumed``, ``members``
            and ``seen_in``, the ids of the targets that show it),
            ``galaxy_count``, ``group_count``, ``nebula_count`` and
            ``stacks_without_objects`` (each with ``target_id`` and ``stack``).
        """
        answer = self._detected_field_objects.read()
        return {
            "objects": [
                {
                    "name": item["name"],
                    "simbad_id": item["simbad_id"],
                    "kind": item["kind"],
                    "ra": item["ra_deg"],
                    "dec": item["dec_deg"],
                    "major_axis_arcmin": item["major_axis_arcmin"],
                    "minor_axis_arcmin": item["minor_axis_arcmin"],
                    "position_angle_deg": item["position_angle_deg"],
                    "shape_assumed": item["shape_assumed"],
                    "members": item["members"],
                    "seen_in": item["seen_in"],
                }
                for item in answer["objects"]
            ],
            "galaxy_count": answer["galaxy_count"],
            "group_count": answer["group_count"],
            "nebula_count": answer["nebula_count"],
            "stacks_without_objects": [
                {"target_id": item["target_id"], "stack": item["stack"]}
                for item in answer["stacks_without_objects"]
            ],
        }

    def query_filtered_stars(
        self,
        target: str | None = None,
        spectral_class: str | None = None,
        variable: bool | None = None,
        emission: bool | None = None,
        measured: bool | None = None,
        feature: str | None = None,
        text: str | None = None,
        limit: int | None = None,
        offset: int = 0,
        target_ids: list[str] | None = None,
    ) -> FilteredStarsAnswer:
        """List the stars that match every filter chip that is on.

        The Planetarium and the Astronomy Manager share this one answer. It
        reads only star summaries, so no whole star is read. Every filter given
        must hold (they are combined with AND).

        Parameters
        ----------
        target : `str`, optional
            A target id; only its stars are listed. Left out, the whole
            library is searched. An unknown target lists no stars.
        spectral_class : `str`, optional
            One class letter (O, B, A, F, G, K, M, C or W), the class our own
            best spectrum gave.
        variable : `bool`, optional
            `True` keeps the stars whose period or dip search found something.
        emission : `bool`, optional
            `True` keeps the emission-line stars.
        measured : `bool`, optional
            `True` keeps the stars that have a spectrum or photometry.
        feature : `str`, optional
            One of `SPECTRAL_LINE_NAMES`: stars whose best spectrum shows it.
        text : `str`, optional
            Text to find in a star's id or name.
        limit : `int`, optional
            Most stars to return. Left out (or zero), every match is returned.
        offset : `int`, optional
            How many matching stars to skip.
        target_ids : `list` [`str`], optional
            List only stars inside these targets (the ones the Planetarium's
            target list shows under its filters), each star once. This is the
            scope `get_planetarium_counts` counts in, so the list and the chip
            counts always agree. An empty list matches no star. Used instead
            of ``target`` when given.

        Returns
        -------
        answer : `dict` [`str`, `Any`]
            ``stars``: one summary row per star (the rows of
            `get_displayable_stellar_object_summaries` plus
            ``class_probability``, `None` when the star has none), and
            ``total``, how many stars match before paging. With a class
            chosen the stars are ranked by class probability (highest first,
            those with no probability last); otherwise they are in the
            library's "useful" order: the target's own star, stars with
            spectra, then named and bright stars. With ``measured`` and no
            filter that needs a spectrum, the stars with a spectrum come
            first, then the stars with photometry only.

        Raises
        ------
        InvalidArgumentError
            If ``feature`` is not a line name or ``spectral_class`` is not one
            of O, B, A, F, G, K, M, C and W.
        """
        if feature is not None and feature not in SPECTRAL_LINE_NAMES:
            raise InvalidArgumentError("feature must be a spectral line name.", details={"feature": feature})
        if spectral_class is not None and spectral_class not in MEASURED_CLASSES:
            raise InvalidArgumentError(
                "spectral_class must be one of O, B, A, F, G, K, M, C or W.",
                details={"spectral_class": spectral_class},
            )
        capped_offset = max(0, offset or 0)
        wanted = limit if limit is not None and limit > 0 else None
        needle = text.strip() if text and text.strip() else None
        if target_ids is not None:
            scope_ids = tuple(sorted(set(target_ids)))
            return self._run_filtered_query_in_targets(
                scope_ids,
                spectral_class,
                variable,
                emission,
                measured,
                feature,
                needle,
                wanted,
                capped_offset,
            )
        return self._run_filtered_query(
            target, spectral_class, variable, emission, measured, feature, needle, wanted, capped_offset
        )

    def _run_filtered_query_in_targets(
        self,
        target_ids: tuple[str, ...],
        spectral_class: str | None,
        variable: bool | None,
        emission: bool | None,
        measured: bool | None,
        feature: str | None,
        text: str | None,
        limit: int | None,
        offset: int,
    ) -> dict[str, Any]:
        """Run the filtered query inside a set of targets, each star once.

        Every match in the library is listed in the order the filter gives,
        then cut down to the stars of the targets (`_stars_in_targets`, the
        same stars the chip counts cover) and paged.

        Parameters
        ----------
        target_ids : `tuple` [`str`]
            The targets to list inside.

        Returns
        -------
        answer : `dict` [`str`, `Any`]
            ``stars`` and ``total``, as `query_filtered_stars` describes them.
        """
        members = self._stars_in_targets(target_ids)
        if not members:
            return {"stars": [], "total": 0}
        everything = self._run_filtered_query(
            None, spectral_class, variable, emission, measured, feature, text, None, 0
        )
        matches = [row for row in everything["stars"] if row["id"] in members]
        page = matches[offset : None if limit is None else offset + limit]
        return {"stars": page, "total": len(matches)}

    def _run_filtered_query(
        self,
        target_id: str | None,
        spectral_class: str | None,
        variable: bool | None,
        emission: bool | None,
        measured: bool | None,
        feature: str | None,
        text: str | None,
        limit: int | None,
        offset: int,
    ) -> dict[str, Any]:
        """Run the queries behind `query_filtered_stars`, without any limiting.

        Parameters are those of `query_filtered_stars`, with ``text`` already
        trimmed and ``limit`` `None` for "all".

        Returns
        -------
        answer : `dict` [`str`, `Any`]
            ``stars`` and ``total``, as `query_filtered_stars` describes them.
        """
        scope: dict[str, Any] = {}
        if target_id:
            known_target = self.astrometrics.targets.get(target_id)
            if known_target is None:
                return {"stars": [], "total": 0}
            scope = {"target": known_target}
        stars = self.astrometrics.stars
        filters: dict[str, Any] = {"text": text}
        if variable:
            filters["variable"] = True
        if emission:
            filters["emission"] = True
        if feature is not None:
            filters["feature"] = feature
        if spectral_class is not None:
            filters["spectral_class"] = spectral_class
        # A class, an emission line or a line feature comes from a spectrum, so
        # these stars are all measured already.
        needs_spectrum = spectral_class is not None or emission or feature is not None

        if spectral_class is not None:
            # Ranked by class probability, which the library cannot sort by, so
            # every match is read (summaries only) and the page is cut from it.
            matches = list(
                stars.query(**scope, **filters, has_spectra=True if measured else None, order_by="useful")
            )
            matches.sort(
                key=lambda summary: (summary.class_probability is None, -(summary.class_probability or 0.0))
            )
            page = matches[offset : None if limit is None else offset + limit]
            return {"stars": [self._filtered_row(summary) for summary in page], "total": len(matches)}

        if measured and not needs_spectrum:
            # Photometry or a spectrum: the stars with a spectrum first, then
            # the stars with photometry only. Paging runs across the two lists.
            with_spectra = stars.query(
                **scope, **filters, has_spectra=True, order_by="useful", limit=limit, offset=offset
            )
            rows = list(with_spectra)
            photometry_only_total = stars.query(
                **scope, **filters, has_photometry=True, has_spectra=False, limit=0
            ).total
            remaining = None if limit is None else limit - len(rows)
            if remaining is None or remaining > 0:
                photometry_offset = max(0, offset - with_spectra.total)
                rows.extend(
                    stars.query(
                        **scope,
                        **filters,
                        has_photometry=True,
                        has_spectra=False,
                        order_by="useful",
                        limit=remaining,
                        offset=photometry_offset,
                    )
                )
            total = with_spectra.total + photometry_only_total
        else:
            page = stars.query(**scope, **filters, order_by="useful", limit=limit, offset=offset)
            rows = list(page)
            total = page.total
        return {"stars": [self._filtered_row(summary) for summary in rows], "total": total}

    @staticmethod
    def _filtered_row(summary: Any) -> dict[str, Any]:
        """Describe one filtered star: its summary row and class probability.

        Returns
        -------
        row : `dict` [`str`, `Any`]
            The summary row, ``class_probability`` and ``emission`` (the star
            is an emission-line star, whose class has no probability by
            design).
        """
        return {
            **_summary_row(summary),
            "class_probability": summary.class_probability,
            "emission": bool(getattr(summary, "emission", False)),
        }

    def get_stack_sky_pictures(self) -> list[StackSkyPicture]:
        """List each target's stack picture with where it lies on the sky.

        For the Planetarium's Images layer. A target is listed only when it
        has a stretched stack with a plate solution and a picture file; the
        rest are left out. The library reads each stack's header once and
        keeps the answer until the stack or its picture changes
        (`Visualization.get_sky_picture`).

        Returns
        -------
        pictures : `list` [`dict`]
            One entry per target with a placed picture: ``target_id``,
            ``picture_path``, ``picture_version``, ``width``, ``height``,
            ``grid_size`` and ``grid`` (``[ra, dec]`` pairs in degrees, row by
            row from the picture's top-left corner). ``picture_version`` is a
            text that changes when the picture file is rewritten (a remake
            keeps the file name), so the app knows to load it again.
        """
        pictures = []
        for target in self.astrometrics.targets.query().items:
            placement = self.astrometrics.visualization.get_sky_picture(target)
            if placement is not None:
                entry = placement.model_dump()
                entry["picture_version"] = self._picture_version(entry.get("picture_path"))
                entry["target_id"] = target.id
                pictures.append(entry)
        return pictures

    @staticmethod
    def _picture_version(picture_path: Any) -> str:
        """Name the current state of a picture file, for the app's caches.

        Returns
        -------
        version : `str`
            The file's modification time in nanoseconds and its size, joined
            by a dash; an empty text when the file cannot be read.
        """
        try:
            status = os.stat(str(picture_path))
        except OSError, ValueError:
            return ""
        return f"{status.st_mtime_ns}-{status.st_size}"

    def save_objects(self) -> str:
        """Report that the stellar catalog is saved; there is nothing to do.

        Every change to a star is written to the database at the moment it
        is made (see `StellarCatalog.update`, `create` and
        `delete`), so there is no unsaved list to write.
        This used to load every star from the database and write them all
        back, replacing the whole table. That cost about 12 seconds and
        2.8 GB each time, ran at the end of every re-index, and could
        delete a star that another process added between the read and the
        write. It stays as a method because the re-index job still calls it.

        Returns
        -------
        result : `str`
            A status message.
        """
        return "stellar catalog saved"

    def get_object(self, star_id: str) -> StellarObject | None:
        """Retrieve a stellar object by ID.

        Returns
        -------
        result : `StellarObject` or `None`
            The matching stellar object, or `None` if not found.
        """
        return self.astrometrics.stars.get(star_id)

    def get_object_fuzzy(self, search_term: str) -> StellarObject | None:
        """Retrieve a stellar object by ID or name.

        Matching is case-insensitive and allows partial matches.

        Returns
        -------
        result : `StellarObject` or `None`
            The matching stellar object, or `None` if not found.
        """
        return self.astrometrics.stars.get(search_term)

    def get_object_fuzzy_by_id(
        self, star_id: str | None = None, search_term: str | None = None
    ) -> StarTransfer | None:
        """RPC wrapper to resolve an astronomy object using fuzzy matching.

        Accepts either param name (star_id or search_term).

        Returns
        -------
        result : `StarTransfer` or `None`
            The resolved star in the shape the app reads (see
            `star_to_transfer`), or `None` if not found.

        Raises
        ------
        InvalidArgumentError
            If neither ``star_id`` nor ``search_term`` is provided.
        """
        term = search_term or star_id
        if not term:
            raise InvalidArgumentError("Missing search term or star_id")
        star = self.get_object_fuzzy(term)
        return None if star is None else self._transfer(star)

    def _transfer(self, star: StellarObject) -> StarTransfer:
        """Put a star in the shape the app reads.

        Parameters
        ----------
        star : `StellarObject`
            The star, from the library.

        Returns
        -------
        transfer : `StarTransfer`
            The star's record for the app, with its pixel position and
            brightness from the newest stack that detected it.
        """
        transfer = star_to_transfer(star, self._detection_of(star))
        light_curve = star.light_curve
        if light_curve is not None and len(light_curve) > 0:
            values, kind = brightness_values(light_curve, self._zero_points_of(star))
            transfer.photometry.brightness_magnitudes = values
            transfer.photometry.brightness_kind = kind
        return transfer

    def _zero_points_of(self, star: StellarObject) -> dict[str, float]:
        """Read the zero points of the pictures of a star's targets.

        Parameters
        ----------
        star : `StellarObject`
            The star.

        Returns
        -------
        zero_points : `dict` [`str`, `float`]
            As `zero_points_of_frames` gives them. Empty when none can be
            read.
        """
        profiles: dict[str | None, Any] = {}

        def gain_of(frame: Any) -> float | None:
            """Give a frame's electrons for each camera unit.

            Returns
            -------
            gain : `float` or `None`
                From the camera's profile, `None` when it does not say.
            """
            identifier = frame.configuration_id
            if identifier not in profiles:
                setup = self.astrometrics.equipment.get(identifier) if identifier else None
                profiles[identifier] = None if setup is None else setup.camera.profile
            profile = profiles[identifier]
            capture = frame.capture
            noise = (
                None
                if profile is None or capture.gain is None
                # The gain does not change with the offset, so an entry
                # measured at another offset serves.
                else profile.sensor_noise_for(
                    capture.gain, capture.offset or 0, capture.binning or 1, clipped_at_zero=False
                )
            )
            return None if noise is None or noise.gain_e_per_adu is None else noise.gain_e_per_adu.value

        found: dict[str, float] = {}
        for target_id in star.target_ids:
            try:
                target = self.astrometrics.targets.get(target_id)
                if target is not None:
                    found.update(zero_points_of_frames(target.frames, gain_of))
            except (AstrometricsError, OSError) as error:
                logger.debug("The zero points of %s could not be read: %s", target_id, error)
        return found

    def _detection_of(self, star: StellarObject) -> dict[str, float | None] | None:
        """Find where a stack's star finder placed a star.

        Parameters
        ----------
        star : `StellarObject`
            The star.

        Returns
        -------
        detection : `dict` or `None`
            ``xcentroid``, ``ycentroid``, ``flux`` and ``fwhm`` as plain
            numbers (`None` for a missing one), from the first stack of the
            star's targets that holds a detection of it; `None` when none does.
        """
        for target_id in star.target_ids:
            try:
                target = self.astrometrics.targets.get(target_id)
            except AstrometricsError:
                logger.debug("No detections for %s: target %s could not be read", star.id, target_id)
                continue
            for stack in () if target is None else target.stacks:
                table = stack.detections
                rows = table[table["star_id"] == star.id]
                if len(rows):
                    return {
                        name: (None if math.isnan(value) else value)
                        for name in ("xcentroid", "ycentroid", "flux", "fwhm")
                        for value in (float(rows[name][0].value),)
                    }
        return None

    def analyze_periodicity(self, star_id: str) -> StarTransfer | None:
        """Search a star's light curve for a repeating pattern, and save it.

        Parameters
        ----------
        star_id : `str`
            The id of the star to analyze.

        Returns
        -------
        result : `StarTransfer` or `None`
            The star, in the shape the app reads, with any new analysis
            saved, or `None` if no such star exists.
        """
        star = self.astrometrics.stars.get(star_id)
        if star is None:
            return None
        with self._period_search_slots:
            return self._transfer(self.astrometrics.stars.record_periodicity(star))

    def delete_object(self, star_id: str, token: str | None = None) -> DeleteAnswer | None:
        """Delete a star, or list what would go with it.

        Parameters
        ----------
        star_id : `str`
            The star's id.
        token : `str`, optional
            The token of the list the app showed. Without one, a star with a
            light curve or a spectrum is only listed.

        Returns
        -------
        answer : `DeleteAnswer` or `None`
            What was deleted, or what would be. `None` when there is no such
            star.
        """
        existing = self.astrometrics.stars.get(star_id)
        if existing is None:
            return None
        record = existing.serialize()
        if token is not None:
            archive_record_before_delete(
                self.config.get_library_path(), "stellar_object", existing.id, record
            )
        result = self.astrometrics.stars.delete(existing, token=token)
        if token is None and result.outcome == "deleted":
            archive_record_before_delete(
                self.config.get_library_path(), "stellar_object", existing.id, record
            )
        return delete_answer(result)

    def update_object(self, star_id: str, updates: dict) -> StellarObject | None:
        """Update stellar object properties.

        Returns
        -------
        result : `StellarObject` or `None`
            The updated stellar object, or `None` if not found.
        """
        existing = self.astrometrics.stars.get(star_id)
        if existing is None:
            return None
        return self.astrometrics.stars.update(existing, **updates)

    def get_spectroscopy_list(self) -> list[str]:
        """Get list of objects with processed spectrum data.

        Returns
        -------
        result : `list` of `str`
            IDs of objects with processed spectrum data.
        """
        return [summary.id for summary in self.astrometrics.stars.query(has_spectra=True)]

    def get_sources(
        self,
        ra_deg: float,
        dec_deg: float,
        radius_deg: float,
        include_catalog: bool = False,
        magnitude_max: float | None = None,
        include_stars_without_catalog_magnitude: bool = True,
    ) -> list[SkySourceAnswer]:
        """List the library targets and stars to draw in a sky region.

        Parameters
        ----------
        ra_deg : float
            Center Right Ascension in degrees.
        dec_deg : float
            Center Declination in degrees.
        radius_deg : float
            Viewport radius in degrees.
        include_catalog : bool
            Also add SIMBAD's objects that the library does not hold.
        magnitude_max : float, optional
            Faintest catalog magnitude worth returning. `None` disables the
            filter. Targets are never filtered.
        include_stars_without_catalog_magnitude : bool
            Whether to return stars that have no real catalog magnitude. The
            Planetarium passes `False` above the field of view at which it
            stops drawing them.

        Returns
        -------
        sources : `list` [`dict`]
            One `SkySource` per object, with the Planetarium's camelCase
            keys.
        """
        result = self.wayfinder.planner.catalogs.query_sources(
            ra_deg,
            dec_deg,
            radius_deg,
            source=["targets", "stars", "simbad"] if include_catalog else ["targets", "stars"],
            magnitude_max=magnitude_max,
            include_stars_without_catalog_magnitude=include_stars_without_catalog_magnitude,
        )
        return [source.model_dump() for source in result.sources]

    def get_planetarium_targets(self) -> list[PlacedTarget]:
        """List every library target that has coordinates, for the sky map.

        A target with no stack shows its longest LIGHT frame instead. Each
        target also carries its size, so the map can draw a marker the size
        of the object. A target whose shape is known has its length, width
        and angle, all from one catalog (``major_axis_arcmin``,
        ``minor_axis_arcmin`` and ``position_angle_deg``, from north toward
        east). Any other has only SIMBAD's length, when the library has it.

        Returns
        -------
        targets : `list` [`dict`]
            One `SkySource` per target, with the Planetarium's camelCase
            keys.
        """
        whole_sky_radius_deg = 180.0
        result = self.wayfinder.planner.catalogs.query_sources(
            0.0, 0.0, whole_sky_radius_deg, source=["targets"]
        )
        axes = {target.id: drawn_axes(target) for target in self.astrometrics.targets.query()}
        rows = []
        for source in result.sources:
            row = source.model_dump()
            row.update(axes.get(source.id, {}))
            rows.append(row)
        return rows

    def get_online_catalog_sources(
        self,
        ra_deg: float,
        dec_deg: float,
        radius_deg: float,
        catalog_drivers: list[str],
        magnitude_max: float | None = None,
    ) -> CatalogSourcesResult:
        """List the stars the enabled online catalog drivers find in a region.

        Never reads or changes the library. Each source names the driver
        that found it in ``catalog_source``.

        Parameters
        ----------
        ra_deg : float
            Center Right Ascension in degrees.
        dec_deg : float
            Center Declination in degrees.
        radius_deg : float
            Search radius in degrees.
        catalog_drivers : List[str]
            Registry keys of drivers to query, e.g. ['deep_stars'].
        magnitude_max : float, optional
            Faintest star magnitude the map can draw at the current zoom
            (the same value the UI sends to get_sources). Drivers that can
            use it fetch fewer stars.

        Returns
        -------
        result : `dict`
            ``sources`` is one `SkySource` per star, with the Planetarium's
            camelCase keys. ``stars_truncated`` is true when a driver cut its
            answer short (the Gaia driver stops at 20,000 stars), so fainter
            stars in the region are missing and the map must ask again for a
            different view instead of reusing this answer. ``failed_catalogs``
            names the drivers that could not answer (empty when all did), so
            an empty ``sources`` list is not mistaken for empty sky.
        """
        result = self.wayfinder.planner.catalogs.query_sources(
            ra_deg,
            dec_deg,
            radius_deg,
            source=["catalogs"],
            catalog_drivers=catalog_drivers,
            magnitude_max=magnitude_max,
        )
        return {
            "sources": [source.model_dump() for source in result.sources],
            "stars_truncated": bool(result.stars_truncated),
            "failed_catalogs": list(result.failed_catalogs),
        }

    def deep_catalog_status(self) -> DeepCatalogStatus:
        """Say how much of the downloaded deep-star catalog is installed.

        The Planetarium draws faint stars from a copy of Gaia DR3 saved on
        this computer. This tells it whether that copy is there, so it can
        prompt to download it when it is not.

        Returns
        -------
        dict
            ``installed``, ``complete``, ``star_count``, ``pixels_downloaded``,
            ``pixels_total``, ``healpix_level``, ``magnitude_limit`` and
            ``size_megabytes`` (which the library gives with every search),
            plus ``install_command``: the command that downloads it.
        """
        # A search of a tiny circle among the library's targets reads only this
        # computer, and its answer says what is installed.
        found = self.wayfinder.planner.catalogs.query_sources(0.0, 0.0, 0.01, source=["targets"])
        status = found.deep_catalog.model_dump(mode="json", exclude={"estimate"})
        status["install_command"] = DEEP_CATALOG_INSTALL_COMMAND
        return status

    def offline_catalog_status(self) -> OfflineCatalogReport:
        """Say which offline catalogs are on this computer.

        A missing catalog is a status, not an error.

        Returns
        -------
        report : `OfflineCatalogReport`
            Each catalog with ``present``, ``file_date`` and ``row_count``,
            and a ``hint`` when one is missing.
        """
        return build_offline_catalog_report(self.astrometrics.catalogs.get_status())

    def get_constellation_lines(self) -> list[ConstellationLineSegment]:
        """Return all bundled constellation stick-figure line segments.

        Unlike get_sources() and get_online_catalog_sources(), this takes no
        ra/dec/radius — the full bundled dataset (a few hundred segments) is
        small enough to return in one shot and let the frontend project/cull
        it client-side, decoupled from whatever stars the user currently has
        toggled on screen.

        Returns
        -------
        result : `list` of `dict`
            Constellation stick-figure line segments.
        """
        return read_constellation_lines()

    def _sky_object(self, name: str) -> Target | StellarObject | dict[str, Any]:
        """Turn a name into the object the visibility read takes.

        The library looks among its targets, then its stars, then SIMBAD
        (``targets.resolve``). A name only SIMBAD knows becomes a point with
        that name at SIMBAD's position.

        Parameters
        ----------
        name : `str`
            A target id or common name, a star name, or a catalog name.

        Returns
        -------
        sky_object : `Target`, `StellarObject` or `dict`
            The library target or star, or a point for a SIMBAD name.

        Raises
        ------
        NotFoundError
            If neither the library nor SIMBAD knows the name.
        """
        resolution = self.astrometrics.targets.resolve(name)
        if resolution is None:
            raise NotFoundError(f"Cannot find {name!r} in the library or SIMBAD.", details={"name": name})
        if resolution.target is not None:
            return resolution.target
        if resolution.star is not None:
            return resolution.star
        return _star_at(name, resolution.name, resolution.ra_deg, resolution.dec_deg)

    def get_visibility(
        self,
        objects: list[dict[str, Any]],
        time: str | None = None,
        until: str | None = None,
        include: list[str] | None = None,
    ) -> list[VisibilityAnswer]:
        """Say where objects are in the sky, for the Planetarium's details.

        Parameters
        ----------
        objects : `list` [`dict`]
            Each with ``id`` and ``type``, and optionally ``ra`` and
            ``dec`` in degrees. A ``"star"`` is read from the library's
            stars; a star the library does not hold (a background catalog
            star) is placed by its ``ra`` and ``dec`` when they are given.
            Any other type is looked up by name in the library, then
            SIMBAD.
        time : `str`, optional
            ISO 8601 moment. Defaults to now.
        until : `str`, optional
            ISO 8601 end of a span. With it the library reports over the
            whole span instead of one moment.
        include : `list` [`str`], optional
            Report sections to add. ``["meridian"]`` when left out.

        Returns
        -------
        visibility : `list` [`dict`]
            One `ObjectVisibility` per object found, with its meridian
            status. A star the library does not hold, sent without a
            position, is left out.
        """
        resolved: list[Any] = []
        for object_entry in objects:
            if object_entry.get("type", "star") == "star":
                star = self.get_object(object_entry.get("id"))
                if star is not None:
                    resolved.append(star)
                elif isinstance(object_entry.get("ra"), int | float) and isinstance(
                    object_entry.get("dec"), int | float
                ):
                    point_id = str(object_entry.get("id"))
                    resolved.append(
                        _star_at(point_id, point_id, float(object_entry["ra"]), float(object_entry["dec"]))
                    )
            else:
                resolved.append(self._sky_object(str(object_entry.get("id"))))
        if not resolved:
            return []
        try:
            report = self.wayfinder.planner.sky.get_visibility(
                resolved, time=time, until=until, include=include if include is not None else ["meridian"]
            )
        except ConfigurationError as error:
            self._note_no_values(error)
            return []
        moment = datetime.fromisoformat(time) if time else None
        return self._with_night_kind([entry.model_dump(mode="json") for entry in report.objects], moment)

    def get_sun_places(self, time: str | None = None) -> list[SunPlace]:
        """Say where the Sun stands around a moment, for the Planetarium.

        Parameters
        ----------
        time : `str`, optional
            ISO 8601 moment, UTC when it names no zone. Defaults to now.

        Returns
        -------
        places : `list` [`dict`]
            The Sun a day before, at and a day after the moment, in order.
            Empty when the observatory's site is not set.

        Raises
        ------
        InvalidArgumentError
            If ``time`` cannot be read.
        """
        try:
            moment = datetime.fromisoformat(time) if time else datetime.now(UTC)
        except ValueError as error:
            raise InvalidArgumentError(f"Not a time: {time!r}.") from error
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        places: list[SunPlace] = []
        for offset in SUN_PLACE_OFFSETS:
            at = moment + offset
            try:
                # The library works out where the Sun is, as for a slew.
                report = self.wayfinder.planner.sky.get_visibility([Target(id="Sun")], time=at.isoformat())
            except ConfigurationError as error:
                self._note_no_values(error)
                return []
            places.extend(
                {"at_unix_ms": round(at.timestamp() * 1000), "ra_deg": sun.ra_deg, "dec_deg": sun.dec_deg}
                for sun in report.objects
            )
        return places

    def _with_night_kind(self, entries: list[dict], moment: datetime | None = None) -> list[dict]:
        """Add how each object's time lies in the dark, for the apps' words.

        Parameters
        ----------
        entries : `list` [`dict`]
            `ObjectVisibility` records.
        moment : `datetime`, optional
            The moment they were worked out for. Defaults to now.

        Returns
        -------
        entries : `list` [`dict`]
            The same records, each with ``observable_kind`` (see
            `observable_kind`). Unchanged when the dark span is not known.
        """
        moment = moment or datetime.now(UTC)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        dark = self._dark_span(moment) if entries else None
        if dark is not None:
            for entry in entries:
                entry["observable_kind"] = observable_kind(
                    entry.get("observable_from"), entry.get("observable_until"), max(dark[0], moment), dark[1]
                )
        return entries

    def _dark_span(self, moment: datetime) -> tuple[datetime, datetime] | None:
        """Give the darkness that is going on at a moment, or the next one.

        Returns
        -------
        span : `tuple` [`datetime`, `datetime`] or `None`
            Its start and end. `None` when the Sun does not get fully dark.
        """
        kept = self._dark_kept
        if kept is not None and kept[0] <= moment < kept[2]:
            return kept[1], kept[2]
        try:
            report = self.wayfinder.planner.sky.get_visibility(
                [_star_at("zenith", "zenith", 0.0, 0.0)],
                time=moment.isoformat(),
                until=(moment + timedelta(hours=36)).isoformat(),
                step_min=15.0,
            )
        except ConfigurationError as error:
            self._note_no_values(error)
            return None
        spans = report.night.astronomical_night if report.night is not None else []
        if not spans:
            return None
        start, end = (datetime.fromisoformat(text) for text in (spans[0].start, spans[0].end))
        self._dark_kept = (moment, start, end)
        return start, end

    def forget_site_answers(self) -> None:
        """Drop the answers worked out for the observatory's old site."""
        self._dark_kept = None
        self._no_site_noted = False

    def _note_no_values(self, error: ConfigurationError) -> None:
        """Say once why a screen gets no values, such as with no site set."""
        if not self._no_site_noted:
            self._no_site_noted = True
            logger.info("%s", error.message)

    def list_visible_targets(self, all_targets: bool = False) -> list[VisibilityAnswer]:
        """List the library targets above the horizon now, highest first.

        Parameters
        ----------
        all_targets : `bool`, optional
            Also list the targets that are not above the horizon, for a
            screen that says when each one can next be observed.

        Returns
        -------
        targets : `list` [`dict`]
            One `ObjectVisibility` per target listed, highest first.
        """
        try:
            report = self.wayfinder.planner.sky.get_visibility(clear_only=not all_targets)
        except ConfigurationError as error:
            self._note_no_values(error)
            return []
        return self._with_night_kind([entry.model_dump(mode="json") for entry in report.objects])
