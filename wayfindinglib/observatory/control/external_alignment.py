"""Purpose: Record the alignment that other programs do through the mount.

Description: Programs such as KStars and Ekos plate solve and sync the
mount, and run the Polar Alignment Assistant, without asking this app. The
INDI session sees these as property changes, queues them as records and
leaves a note with `ExternalRecorder`. The recorder's own thread then
empties the queues into the stored alignment records, with the guide
samples of another guider, so neither the thread that listens to the devices
nor a command ever waits for the database. This module also reports the polar
alignment, live if one is running and from the last stored run if not.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from astrometricslib.exceptions import AstrometricsError, StorageError
from wayfindinglib.data_access.site_profile_reader import configured_observer_location
from wayfindinglib.models.session.telemetry import PolarAlignmentStatus
from wayfindinglib.observatory.control import live_guiding

if TYPE_CHECKING:
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = ["ExternalRecorder", "read_polar_alignment", "store_external_records"]

logger = logging.getLogger(__name__)

LATE_SYNC_SECONDS = 20.0
"""How long after a centering a sync still counts as its own. The INDI session
gives a sync up as not measured after 15 s, and records it then."""

GATHER_SECONDS = 1.0
"""How long the recorder waits after a note, so records that arrive together
are stored together. A guider sends about one sample a second."""


class ExternalRecorder:
    """Stores what other programs did, on a thread of its own.

    Parameters
    ----------
    store : `~collections.abc.Callable`
        Fetches and stores everything that is waiting.
    gather_seconds : `float`, optional
        How long to wait after a note before storing.
    """

    def __init__(self, store: Callable[[], object], gather_seconds: float = GATHER_SECONDS) -> None:
        """Keep the work; the thread starts with the first note."""
        self._store = store
        self._gather_seconds = gather_seconds
        self._lock = threading.Lock()
        self._noted = threading.Event()
        self._closed = threading.Event()
        self._thread: threading.Thread | None = None

    def note(self) -> None:
        """Say that something is waiting. Returns at once."""
        with self._lock:
            if self._closed.is_set():
                return
            self._noted.set()
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="external-recorder", daemon=True)
                self._thread.start()

    def _run(self) -> None:
        """Store after each note; the top of the recorder's thread."""
        while True:
            self._noted.wait()
            if self._closed.wait(self._gather_seconds):
                return
            self._noted.clear()
            try:
                self._store()
            except (AstrometricsError, OSError, sqlite3.Error) as error:
                logger.debug("Could not store what another program did: %s", error)
            except Exception:  # the top of a background thread: log it, never lose it
                logger.exception("Storing what another program did failed")

    def close(self, timeout_seconds: float = 2.0) -> None:
        """Stop the thread for good. Safe to call more than once.

        Parameters
        ----------
        timeout_seconds : `float`, optional
            Longest wait for the thread to end.
        """
        with self._lock:
            self._closed.set()
            self._noted.set()
            thread = self._thread
        if thread is not None:
            thread.join(timeout=timeout_seconds)


def _is_own(context: ControlContext, at: float | None) -> bool:
    """Say whether a sync belongs to a centering that this app asked for.

    Ekos makes those syncs too, but the centering stores its tries itself,
    with their measured errors.

    Returns
    -------
    is_own : `bool`
        `False` without a time.
    """
    if context.own_alignment is None or at is None:
        return False
    began_at, ended_at = context.own_alignment
    return began_at <= at <= ended_at + LATE_SYNC_SECONDS


def store_external_records(context: ControlContext) -> None:
    """Store the plate-solve syncs and polar alignment runs queued by INDI.

    It also stores the guide samples of another guider, such as PHD2. The
    status reads only show those.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the INDI session, the guiding driver and the record store.

    Notes
    -----
    A session without these queues (or a storage error) stores nothing. The
    guide samples are stored only when guiding was read before: this never
    connects to a guider by itself.
    """
    if context.has_guiding_driver:
        try:
            live_guiding.record_new_samples(context)
        except AstrometricsError as error:
            logger.debug("Could not take in the guide samples: %s", error)
    driver = context.driver
    if not driver:
        return
    if hasattr(driver, "drain_external_syncs"):
        try:
            sync_records = driver.drain_external_syncs()
            driver_status = getattr(driver, "status", None)
            target_name = driver_status.get("TARGET_NAME") if isinstance(driver_status, dict) else None
            if not isinstance(target_name, str):
                target_name = None
            for record in sync_records:
                if _is_own(context, record.get("time")):
                    continue
                context.records.record_alignment_attempt({
                    "status": record.get("status", "aligned"),
                    "delta_ra_arcsec": record.get("delta_ra_arcsec"),
                    "delta_dec_arcsec": record.get("delta_dec_arcsec"),
                    "pointing_error_arcsec": record.get("pointing_error_arcsec"),
                    "timestamp": record.get("time", time.time()),
                    "ra": record.get("ra"),
                    "dec": record.get("dec"),
                    "target_name": target_name,
                })
        except (StorageError, ValueError) as error:
            logger.debug("Error polling external syncs: %s", error)


def _pole_dec(context: ControlContext, total_error_arcsec: float) -> float:
    """Give the declination that lies a polar error away from the site's pole.

    Returns
    -------
    declination_deg : `float`
        North of the equator unless the settings put the site south of it.
    """
    site = configured_observer_location(context.config)
    off_deg = total_error_arcsec / 3600.0
    return off_deg - 90.0 if site and site["latitude"] < 0 else 90.0 - off_deg


def read_polar_alignment(context: ControlContext) -> PolarAlignmentStatus:
    """Read the polar alignment error that Ekos last measured.

    It comes from the newest log that has one: a run of Ekos's Polar Alignment
    Assistant, read from the KStars log when the logs are copied
    (`ekos_log_ingestion`). The mount driver's own estimate is not read: from
    two syncs it was degrees off where the assistant measured 0.3 arcminutes.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the record store.

    Returns
    -------
    status : `PolarAlignmentStatus`
        The newest stored run, dated by ``timestamp``; otherwise an idle
        status with no numbers. ``pole_dec`` lies the error away from the
        site's pole of the sky; no direction is measured, so ``pole_ra`` is
        `None`.
    """
    try:
        # A run stored without its error is no measurement.
        logs = [
            row
            for row in context.records.get_polar_alignments(limit=10)
            if row.get("total_error_arcsec") is not None
        ]
    except StorageError as error:
        logger.debug("Error fetching polar alignment fallback: %s", error)
        logs = []
    if logs:
        row = logs[0]
        return PolarAlignmentStatus(
            status=row.get("status", "aligned"),
            total_error_arcsec=row.get("total_error_arcsec"),
            alt_error_arcsec=row.get("alt_error_arcsec"),
            az_error_arcsec=row.get("az_error_arcsec"),
            pole_ra=row.get("pole_ra"),
            pole_dec=_pole_dec(context, row["total_error_arcsec"]),
            paa_points=row.get("paa_points", []),
            timestamp=row.get("timestamp"),
        )
    return PolarAlignmentStatus()
