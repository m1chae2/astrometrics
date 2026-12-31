"""Purpose: Keep each night's alignment, guiding and polar alignment records.

Description: `ControlRecordStore` reads and writes these tables in
wayfindinglib's own database, ``wayfinding.db``, which `DiskButler` places
in wayfindinglib's library folder:

* ``alignment_attempts``: one row per plate-solve sync or centering round,
  with the pointing error it measured. A row worked out from a frame's
  header names that frame in ``source_frame``, so the same frame brought
  into the library again, or solved again, updates its row instead of
  adding another (see `ControlRecordStore.record_alignment_attempt`).
* ``guiding_samples``: one row per guide-camera frame: the star's drift,
  the guide pulses sent, the signal-to-noise ratio, and where the sample
  came from (``source``, see `GuidingSampleSource`).
* ``polar_alignments``: one row per polar alignment assistant run.

A fourth table, ``night_results``, holds what was worked out for each finished
night, with a fingerprint of everything it was worked out from (see
`ControlRecordStore.keep_night_result`). A fifth, ``night_health``, holds one
record per night of how the telescope computer and its power did.

These records are high-volume and are read back by time range, so they
live in plain SQL tables rather than in the Butler's one-JSON-row-per-record
tables. `DiskButler.control_records` gives the store for its database.

A row's ``session_id`` names the observing night it belongs to. A record
saved without one is filed under the night its timestamp falls in (see
`astrometricslib.observing_night_id`). A night's date is the local date
on which it began, so a night that crosses midnight is one session. The
SQL below computes the same date with ``timestamp - 43200`` (twelve hours
earlier) in local time.
"""

from __future__ import annotations

import bisect
import json
import logging
import math
import re
import sqlite3
import threading
import zlib
from collections.abc import Iterable
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from astrometricslib.arguments import observing_night_id
from astrometricslib.drivers import (
    bump_data_version,
    connect_db,
    file_lock,
    locks_directory,
    read_data_versions,
)
from astrometricslib.exceptions import (
    DeviceInUseError,
    InvalidArgumentError,
    LibraryInUseError,
    StorageError,
)
from astrometricslib.parameters import (
    EquipmentKind,
    ParameterRole,
    ParameterSource,
    RunBasis,
    TunedParameter,
    factor_for,
    resolve_parameter,
)

if TYPE_CHECKING:
    from astrometricslib import AppConfiguration, Target

__all__ = ["ControlRecordStore"]

logger = logging.getLogger(__name__)

RECORD_VERSION_TABLES = ("guiding_samples", "guiding_runs", "ekos_session_contexts", "site_profiles")
"""The tables a night is read from, whose versions `data_versions` gives."""

BULK_GUIDING_SAMPLES_KIND = "guiding_samples_bulk"
"""Counter that `replace_guiding_samples` adds one to (a guide log sync).

Live guiding adds only to the ``guiding_samples`` counter. The
performance of a night watches this one instead, so a sync of past samples
works it out again and live guiding does not.
"""

_LIBRARY_CLAIM_FILE = "library_writer_slot_0.lock"
"""The file in the locks folder that the program writing the library holds.

`connect_db` claims it. A test checks the name against the science library.
"""

_SETUP_LOCK = threading.Lock()
"""Lets one thread at a time create the tables of a database.

Several threads that open the same new database together would each try to
switch it to write-ahead logging and create the tables, and SQLite answers
some of those attempts at once with "database is locked" instead of waiting.
"""

_NIGHT_OF_TIMESTAMP = "strftime('%Y-%m-%d', timestamp - 43200, 'unixepoch', 'localtime')"
"""SQL that names the observing night a row's ``timestamp`` falls in."""


def _night_bounds(night: str) -> tuple[float, float]:
    """Give the time span of an observing night, from local noon to noon.

    Comparing times is much faster than naming the night of every row
    (`_NIGHT_OF_TIMESTAMP`), and picks the same rows.

    Parameters
    ----------
    night : `str`
        The night, ``YYYY-MM-DD``, or another session name.

    Returns
    -------
    start, end : `float`
        Seconds since 1970; the end is not included. An empty span for a name
        that is not a date.
    """
    try:
        first = datetime.strptime(night, "%Y-%m-%d")
    except ValueError:
        return 0.0, 0.0
    if first.strftime("%Y-%m-%d") != night:
        return 0.0, 0.0
    half_day = 43200.0
    return first.timestamp() + half_day, (first + timedelta(days=1)).timestamp() + half_day


_SAMPLE_NIGHTS_AFTER_SQL = (
    f"SELECT DISTINCT session_id, {_NIGHT_OF_TIMESTAMP} FROM guiding_samples WHERE id > ?"
)
"""SQL that names the session ids and nights of the samples after a row."""

_SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS alignment_attempts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        session_id TEXT,
        target_name TEXT,
        timestamp REAL NOT NULL,
        status TEXT NOT NULL,
        delta_ra_arcsec REAL,
        delta_dec_arcsec REAL,
        pointing_error_arcsec REAL,
        mount_ra REAL,
        mount_dec REAL,
        source_frame TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_alignment_attempts_time ON alignment_attempts(timestamp)",
    "CREATE INDEX IF NOT EXISTS idx_alignment_attempts_target ON alignment_attempts(target_name)",
    """
    CREATE TABLE IF NOT EXISTS guiding_samples (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        session_id TEXT,
        target_name TEXT,
        timestamp REAL NOT NULL,
        dra REAL NOT NULL,
        ddec REAL NOT NULL,
        pulse_ra REAL DEFAULT 0.0,
        pulse_dec REAL DEFAULT 0.0,
        snr REAL,
        rms_ra REAL,
        rms_dec REAL,
        star_mass REAL,
        source TEXT NOT NULL DEFAULT 'unverified'
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_guiding_samples_time ON guiding_samples(timestamp)",
    """
    CREATE TABLE IF NOT EXISTS polar_alignments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        session_id TEXT,
        timestamp REAL NOT NULL,
        status TEXT NOT NULL,
        total_error_arcsec REAL,
        alt_error_arcsec REAL,
        az_error_arcsec REAL,
        pole_ra REAL,
        pole_dec REAL,
        paa_points_json TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_polar_alignments_time ON polar_alignments(timestamp)",
    "CREATE INDEX IF NOT EXISTS idx_polar_alignments_session ON polar_alignments(session_id)",
    """
    CREATE TABLE IF NOT EXISTS night_results (
        part TEXT NOT NULL,
        night TEXT NOT NULL,
        inputs TEXT NOT NULL,
        result BLOB NOT NULL,
        PRIMARY KEY (part, night)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS night_health (
        night TEXT PRIMARY KEY,
        data_json TEXT NOT NULL
    )
    """,
)
"""The tables and indexes the store creates when they are missing."""

_ADDED_COLUMNS = (("alignment_attempts", "source_frame", "TEXT"), ("polar_alignments", "source", "TEXT"))
"""Columns added after a table was first created: (table, column, SQL type).

A database made before a column existed gets it, empty, when the store
opens. Nothing else in the table changes.
"""

POLAR_FROM_EKOS_ASSISTANT = "ekos_polar_alignment_assistant"
"""The source of a polar alignment run read from Ekos's log, the only kind
that is shown. Rows with no source were made from the mount driver's own
estimate, which is no measurement; they stay in the file and are not read."""

_ALIGNMENT_VALUE_COLUMNS = (
    "session_id",
    "target_name",
    "timestamp",
    "status",
    "delta_ra_arcsec",
    "delta_dec_arcsec",
    "pointing_error_arcsec",
    "mount_ra",
    "mount_dec",
    "source_frame",
)
"""The alignment attempt columns a record writes, in order of its values."""

_INSERT_GUIDING_SAMPLE_SQL = """
    INSERT INTO guiding_samples (
        session_id, target_name, timestamp, dra, ddec,
        pulse_ra, pulse_dec, snr, rms_ra, rms_dec, star_mass, source
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

_SAME_LOG_SAMPLES_SQL = """
    SELECT session_id, target_name, timestamp, dra, ddec,
        pulse_ra, pulse_dec, snr, rms_ra, rms_dec, star_mass, source
    FROM guiding_samples WHERE source = ? AND timestamp BETWEEN ? AND ? ORDER BY id
"""
"""SQL that reads what `_INSERT_GUIDING_SAMPLE_SQL` stored, in its order."""

SPURIOUS_ALIGNMENT_ERROR_ARCSEC = TunedParameter(
    name="wayfinding.spurious_alignment_error_arcsec",
    default=factor_for(0.5, RunBasis.PLATE_SCALE_ARCSEC_PER_PX),
    unit="arcseconds (× plate scale)",
    description="A sync with a smaller pointing error is treated as a tracking-loop echo and is not stored.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.DETERMINED_EACH_RUN,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="WAY-D124",
    basis=RunBasis.PLATE_SCALE_ARCSEC_PER_PX,
    reference_value=0.5,
)
"""A sync with a smaller pointing error is a tracking-loop echo, not a solve.

Some mount drivers report each tracking update as a sync. Those updates
move the mount by a tiny amount and are not plate solves, so they are not
stored unless the caller forces it. A plate solve cannot measure a pointing
error much finer than about a quarter of a pixel, so the limit is a quarter
of a pixel in arcseconds: 0.5 arcseconds at the reference plate scale of
1.915 arcseconds per pixel, and more on a coarser one.
"""


class ControlRecordStore:
    """Read and write the alignment, guiding and polar alignment records.

    Each method opens and closes its own connection, so one store may be
    shared between threads.

    Parameters
    ----------
    db_path : `str`
        Path of the ``wayfinding.db`` file. `DiskButler.control_records`
        passes the file in wayfindinglib's library folder.

    Attributes
    ----------
    db_path : `str`
        Path of the database file.
    failed_reads : `int`
        How many reads gave no rows because the database could not be read.
        A result worked out while it grew rests on missing records.
    """

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self.failed_reads = 0
        self._tables_ready = False
        """Whether this store has set up the tables of the file (a write)."""

    def _create_tables(self, connection: sqlite3.Connection) -> None:
        """Create the missing tables, indexes and columns, then commit.

        Setting up the tables is a write, so it runs only on a connection that
        holds the library claim, the first time this store writes.

        Parameters
        ----------
        connection : `sqlite3.Connection`
            A write connection (from `connect_db`).

        Raises
        ------
        StorageError
            Raised if the database cannot be set up.
        """
        try:
            for statement in _SCHEMA:
                connection.execute(statement)
            for table, column, sql_type in _ADDED_COLUMNS:
                existing = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
                if column not in existing:
                    connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {sql_type}")
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_alignment_attempts_frame ON alignment_attempts(source_frame)"
            )
            connection.commit()
        except sqlite3.Error as schema_error:
            raise StorageError(f"Could not set up the control records in {self.db_path}.") from schema_error

    def _has_old_columns(self, connection: sqlite3.Connection) -> bool:
        """Say whether a control record table lacks a column added later.

        Parameters
        ----------
        connection : `sqlite3.Connection`
            Any open connection to the file.

        Returns
        -------
        old : `bool`
            `True` when a table exists without a column of `_ADDED_COLUMNS`.
        """
        for table, column, _sql_type in _ADDED_COLUMNS:
            present = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
            if present and column not in present:
                return True
        return False

    @classmethod
    def for_configuration(cls, app_config: AppConfiguration) -> ControlRecordStore:
        """Give the store in the ``wayfinding.db`` a configuration names.

        This is how a program outside the library, such as the backend,
        reaches the records the `Wayfinder` keeps: the file is found the
        same way `DiskButler` finds it.

        Parameters
        ----------
        app_config : `astrometricslib.AppConfiguration`
            The application configuration.

        Returns
        -------
        records : `ControlRecordStore`
            The store.
        """
        from wayfindinglib.drivers.butler import DiskButler

        return DiskButler(app_config=app_config).control_records

    def _connect(self, for_write: bool = True) -> sqlite3.Connection:
        """Open a connection with named-column rows.

        Parameters
        ----------
        for_write : `bool`, optional
            `True` (the default) when the caller will change the database.
            The connection then has write-ahead logging, and the library is
            claimed first. A caller that only reads passes `False`: it takes
            no claim and opens the file read-only.

        Returns
        -------
        connection : `sqlite3.Connection`
            The open connection. The caller closes it.

        Raises
        ------
        StorageError
            Raised if the database file cannot be opened. A write while
            another process holds the library raises `LibraryInUseError`.
        """
        try:
            if for_write:
                connection = connect_db(self.db_path)
                if not self._tables_ready:
                    try:
                        with _SETUP_LOCK:
                            self._create_tables(connection)
                            self._tables_ready = True
                    except BaseException:
                        connection.close()
                        raise
                return connection
            return self._connect_for_read()
        except (sqlite3.Error, OSError) as open_error:
            raise StorageError(f"Could not open the control records in {self.db_path}.") from open_error

    def _connect_for_read(self) -> sqlite3.Connection:
        """Open a read-only connection, taking no claim.

        A file that does not exist yet gives an empty in-memory database. A
        control record table the file lacks is made as an empty temporary
        table of this connection, so a read finds no records and the file is
        not touched. A file whose table lacks a column added later is brought
        up to date when no other process holds the library (a migration,
        which is a write); otherwise it is read as it is.

        Returns
        -------
        connection : `sqlite3.Connection`
            The connection, with named-column rows.
        """
        if not Path(self.db_path).exists():
            connection = sqlite3.connect(":memory:")
        else:
            connection = self._open_read_only_file()
            if self._has_old_columns(connection):
                connection.close()
                try:
                    self._connect().close()
                except LibraryInUseError:
                    logger.info("The control records are not up to date: another process holds the library.")
                connection = self._open_read_only_file()
        connection.row_factory = sqlite3.Row
        present = {
            row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        for statement in _SCHEMA:
            made = re.match(r"\s*CREATE TABLE IF NOT EXISTS (\w+)", statement)
            if made and made.group(1) not in present:
                connection.execute(statement.replace("CREATE TABLE", "CREATE TEMP TABLE", 1))
        return connection

    def _open_read_only_file(self) -> sqlite3.Connection:
        """Open the database file read-only.

        Returns
        -------
        connection : `sqlite3.Connection`
            The connection, which cannot change the file.
        """
        connection = sqlite3.connect(
            f"{Path(self.db_path).resolve().as_uri()}?mode=ro", uri=True, timeout=30.0
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=60000;")
        return connection

    def open_for_writing(self) -> None:
        """Open the database for writing, which claims the library.

        Every hardware session records what the devices did, so connecting
        hardware calls this first. If another process holds the library, the
        `LibraryInUseError` passes to the caller, before any device is
        touched.
        """
        self._connect().close()

    # -- Alignment attempts ------------------------------------------------

    def record_alignment_attempt(self, attempt: dict[str, Any]) -> None:
        """Store one plate-solve sync or centering round.

        A sync whose pointing error is below `SPURIOUS_ALIGNMENT_ERROR_ARCSEC`
        is a tracking-loop echo and is skipped, unless ``force_record`` is
        set. A record that cannot be stored is logged and dropped, so a
        database problem never stops the hardware loop that reported it.

        Recording the same attempt twice keeps one row:

        * An attempt with ``source_frame`` (the file name of the frame it
          was worked out from) replaces the row of that frame, so the
          frame's latest plate solve wins. A row stored before frames were
          named, with the same target and time, counts as that frame's row.
        * Any other attempt is skipped when a row with the same target,
          time, status and offsets is already stored.

        Parameters
        ----------
        attempt : `dict` [`str`, `Any`]
            The attempt: ``timestamp`` (or ``time``), ``status``,
            ``delta_ra_arcsec``, ``delta_dec_arcsec``,
            ``pointing_error_arcsec`` (worked out from the two offsets when
            missing), ``target_name``, ``session_id``, the mount position as
            ``ra`` and ``dec`` in degrees, and ``source_frame``. Optional
            ``force_record`` stores even a tiny error.
        """
        d_ra = attempt.get("delta_ra_arcsec")
        d_dec = attempt.get("delta_dec_arcsec")
        pointing_error = attempt.get("pointing_error_arcsec")
        if pointing_error is None and d_ra is not None and d_dec is not None:
            pointing_error = math.hypot(d_ra, d_dec)
        if (
            pointing_error is not None
            and pointing_error < resolve_parameter(SPURIOUS_ALIGNMENT_ERROR_ARCSEC).value
            and not attempt.get("force_record")
        ):
            logger.debug("Ignoring a tracking-loop echo of %.3f arcsec.", pointing_error)
            return
        timestamp = attempt.get("timestamp", attempt.get("time", datetime.now().timestamp()))
        target_name = attempt.get("target_name")
        status = attempt.get("status", "unknown")
        source_frame = attempt.get("source_frame")
        values = (
            attempt.get("session_id") or observing_night_id(timestamp),
            target_name,
            timestamp,
            status,
            d_ra,
            d_dec,
            pointing_error,
            attempt.get("ra", attempt.get("mount_ra")),
            attempt.get("dec", attempt.get("mount_dec")),
            source_frame,
        )
        connection = None
        try:
            connection = self._connect()
            if source_frame:
                existing = connection.execute(
                    "SELECT id FROM alignment_attempts WHERE source_frame = ? "
                    "OR (source_frame IS NULL AND target_name IS ? AND timestamp = ?) "
                    "ORDER BY id DESC LIMIT 1",
                    (source_frame, target_name, timestamp),
                ).fetchone()
            else:
                existing = connection.execute(
                    "SELECT id FROM alignment_attempts WHERE target_name IS ? AND timestamp = ? "
                    "AND status = ? AND delta_ra_arcsec IS ? AND delta_dec_arcsec IS ? LIMIT 1",
                    (target_name, timestamp, status, d_ra, d_dec),
                ).fetchone()
            if existing is None:
                columns = ", ".join(_ALIGNMENT_VALUE_COLUMNS)
                placeholders = ", ".join("?" for _ in _ALIGNMENT_VALUE_COLUMNS)
                insert = f"INSERT INTO alignment_attempts ({columns}) VALUES ({placeholders})"
                connection.execute(insert, values)
            elif source_frame:
                assignments = ", ".join(f"{column} = ?" for column in _ALIGNMENT_VALUE_COLUMNS)
                connection.execute(
                    f"UPDATE alignment_attempts SET {assignments} WHERE id = ?", (*values, existing["id"])
                )
            else:
                logger.debug("Skipping an alignment attempt that is already stored.")
            bump_data_version(connection, "alignment_attempts")
            connection.commit()
        except sqlite3.Error, StorageError:
            logger.exception("Could not store an alignment attempt.")
        finally:
            if connection is not None:
                connection.close()

    def remove_repeated_alignment_attempts(self, apply: bool = False) -> dict[str, Any]:
        """Find, and on request delete, alignment attempts stored twice.

        Rows with the same target and the same time are one attempt: a
        frame brought into the library twice, or solved twice. The newest
        row of each group (the latest solve) is kept and the others are
        removed. Rows of different frames (different ``source_frame``) are
        never grouped. Nothing is deleted unless ``apply`` is true, so a
        first call shows what would go.

        Parameters
        ----------
        apply : `bool`, optional
            True to delete the repeated rows. Defaults to False (report only).

        Returns
        -------
        report : `dict` [`str`, `Any`]
            ``groups``: how many attempts were stored more than once.
            ``repeated_ids``: the ids of the rows that are (or would be)
            removed. ``removed``: how many rows were deleted (0 unless
            ``apply``).

        Raises
        ------
        StorageError
            Raised if the database cannot be read or written.
        """
        grouping = (
            "target_name IS a.target_name AND timestamp = a.timestamp AND source_frame IS a.source_frame"
        )
        query = (
            "SELECT a.id FROM alignment_attempts AS a WHERE EXISTS ("
            f"SELECT 1 FROM alignment_attempts WHERE {grouping} AND id > a.id) ORDER BY a.id"
        )
        group_query = (
            "SELECT COUNT(*) FROM (SELECT 1 FROM alignment_attempts "
            "GROUP BY target_name, timestamp, source_frame HAVING COUNT(*) > 1)"
        )
        connection = None
        try:
            connection = self._connect()
            repeated_ids = [row["id"] for row in connection.execute(query)]
            groups = connection.execute(group_query).fetchone()[0]
            removed = 0
            if apply and repeated_ids:
                connection.executemany(
                    "DELETE FROM alignment_attempts WHERE id = ?", [(row_id,) for row_id in repeated_ids]
                )
                bump_data_version(connection, "alignment_attempts")
                connection.commit()
                removed = len(repeated_ids)
        except sqlite3.Error as error:
            raise StorageError(f"Could not check the alignment attempts in {self.db_path}.") from error
        finally:
            if connection is not None:
                connection.close()
        return {"groups": groups, "repeated_ids": repeated_ids, "removed": removed}

    def get_alignment_attempts(
        self, target_name: str | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        """Read the most recent alignment attempts, newest first.

        Parameters
        ----------
        target_name : `str`, optional
            Only attempts on this target.
        limit : `int`, optional
            Most rows to return. Defaults to 100.

        Returns
        -------
        attempts : `list` [`dict` [`str`, `Any`]]
            One dictionary per row, keyed by column name. Empty if the
            records cannot be read.
        """
        return self._read(
            "SELECT * FROM alignment_attempts WHERE (? IS NULL OR target_name = ?) "
            "ORDER BY timestamp DESC LIMIT ?",
            (target_name, target_name, limit),
        )

    def get_session_alignment_attempts(
        self, session_id: str | None = None, limit: int | None = 10000
    ) -> list[dict[str, Any]]:
        """Read the alignment attempts of one night, or of every night.

        Parameters
        ----------
        session_id : `str`, optional
            The night's session id or date (``YYYY-MM-DD``). `None`, ``"all"``
            or ``"*"`` reads every night.
        limit : `int` or `None`, optional
            Most rows to return when reading every night, the oldest first.
            Defaults to 10000; `None` returns every row.

        Returns
        -------
        attempts : `list` [`dict` [`str`, `Any`]]
            The attempts, oldest first.
        """
        if session_id in ("all", "*", None):
            # SQLite reads a negative LIMIT as no limit.
            return self._read(
                "SELECT * FROM alignment_attempts ORDER BY timestamp ASC LIMIT ?",
                (-1 if limit is None else limit,),
            )
        return self._read(
            f"SELECT * FROM alignment_attempts WHERE session_id = ? OR {_NIGHT_OF_TIMESTAMP} = ? "
            "ORDER BY timestamp ASC",
            (session_id, session_id),
        )

    def get_session_target_telemetry(
        self, session_id: str | None, targets: Iterable[Target]
    ) -> list[dict[str, Any]]:
        """Build tracking attempts for the targets imaged during a night.

        For each target with frames taken that night, the night's guiding
        samples taken on it become attempts that carry the guiding drift as
        the offset. A sample named for the target is its own. A sample named
        for another of the targets is that one's. A sample with no name (or a
        name no target has, for a target with no sample of its own name)
        belongs to the target when it was taken during one of its visits: a
        stretch of its frames with no sign of another target in between. A
        target imaged without guiding samples gets one zero-offset attempt per
        frame, so the night view still shows when it was tracked.

        Parameters
        ----------
        session_id : `str` or `None`
            The night's date (``YYYY-MM-DD``). `None`, ``"all"`` or ``"*"``
            uses every night.
        targets : `~collections.abc.Iterable` [`astrometricslib.Target`]
            The targets to look at, usually every target in the library.

        Returns
        -------
        attempts : `list` [`dict` [`str`, `Any`]]
            Attempt dictionaries with camelCase keys, as
            `AlignmentAttempt` reads them.
        """
        every_night = session_id in ("all", "*", None)
        if every_night:
            guiding_rows = self._read(
                "SELECT timestamp, dra, ddec, rms_ra, rms_dec, target_name FROM guiding_samples "
                "ORDER BY timestamp ASC",
                (),
            )
        else:
            guiding_rows = self._read(
                "SELECT timestamp, dra, ddec, rms_ra, rms_dec, target_name FROM guiding_samples "
                "WHERE session_id = ? OR (timestamp >= ? AND timestamp < ?) ORDER BY timestamp ASC",
                (session_id, *_night_bounds(str(session_id))),
            )

        imaged: list[tuple[Target, list[float]]] = []
        for target in targets:
            frame_times = sorted(
                started
                for started in (
                    frame.capture.started_at.timestamp()
                    for frame in target.frames
                    if frame.capture.started_at is not None
                )
                if every_night or datetime.fromtimestamp(started - 43200).strftime("%Y-%m-%d") == session_id
            )
            if frame_times and target.sky is not None:
                imaged.append((target, frame_times))

        imaged_names = {_target_name_key(target.id) for target, _ in imaged}
        row_names = [_target_name_key(sample.get("target_name")) for sample in guiding_rows]
        # Every moment the telescope is known to have been on a target.
        sightings = sorted(
            [(time, _target_name_key(target.id)) for target, times in imaged for time in times]
            + [
                (sample["timestamp"], name)
                for sample, name in zip(guiding_rows, row_names, strict=True)
                if name in imaged_names
            ]
        )

        attempts: list[dict[str, Any]] = []
        for target, frame_times in imaged:
            target_ra_deg, target_dec_deg = float(target.sky.ra.deg), float(target.sky.dec.deg)
            own_name = _target_name_key(target.id)
            visits = _visits(frame_times, [time for time, name in sightings if name != own_name])
            has_own_samples = own_name in row_names
            matched = [
                sample
                for sample, name in zip(guiding_rows, row_names, strict=True)
                if name == own_name
                or (
                    name not in imaged_names
                    and not (name and has_own_samples)
                    and any(first - 60 <= sample["timestamp"] <= last + 60 for first, last in visits)
                )
            ]
            if matched:
                for sample in matched:
                    dra = float(sample.get("dra") or 0.0)
                    ddec = float(sample.get("ddec") or 0.0)
                    attempts.append(
                        _tracking_attempt(
                            target.id, target_ra_deg, target_dec_deg, sample["timestamp"], dra, ddec
                        )
                    )
            else:
                attempts.extend(
                    _tracking_attempt(target.id, target_ra_deg, target_dec_deg, time, 0.0, 0.0)
                    for time in frame_times
                )
        return attempts

    # -- Guiding samples ---------------------------------------------------

    def record_guiding_samples(self, samples: list[dict[str, Any]]) -> None:
        """Store guiding samples.

        A batch that cannot be stored is logged and dropped, so a database
        problem never stops the guiding loop that reported it.

        Parameters
        ----------
        samples : `list` [`dict` [`str`, `Any`]]
            Samples with ``timestamp`` (or ``time``), ``dra``, ``ddec``,
            ``pulse_ra``, ``pulse_dec``, ``snr``, ``rms_ra``, ``rms_dec``,
            ``star_mass``, ``target_name``, ``session_id`` and ``source``.
            A sample with no ``source`` is stored as ``"unverified"``;
            callers should say where each sample came from, so that
            estimates are never mistaken for measurements.
        """
        if not samples:
            return
        connection = None
        try:
            connection = self._connect()
            connection.executemany(_INSERT_GUIDING_SAMPLE_SQL, _guiding_sample_rows(samples))
            bump_data_version(connection, "guiding_samples")
            connection.commit()
        except sqlite3.Error, StorageError:
            logger.exception("Could not store %d guiding samples.", len(samples))
        finally:
            if connection is not None:
                connection.close()

    def replace_guiding_samples(self, samples: list[dict[str, Any]]) -> int:
        """Store guiding samples, replacing any earlier copy of the same log.

        Reading the same log file twice must not double its samples. This
        deletes every stored sample with the same ``source`` whose time
        falls inside the batch's time span, then inserts the batch, all in
        one transaction. Samples from other sources are untouched, so a
        measurement is never replaced by an estimate covering the same time.

        Parameters
        ----------
        samples : `list` [`dict` [`str`, `Any`]]
            Samples, as for `record_guiding_samples`. Every sample must
            carry the same ``source`` and a timestamp.

        Returns
        -------
        replaced_count : `int`
            How many earlier samples the batch took the place of. When they
            were the same as the batch, nothing is written, so no counter
            changes and nothing is worked out again.

        Raises
        ------
        InvalidArgumentError
            Raised if the samples do not all have one ``source``, or one
            has no timestamp.
        StorageError
            Raised if the database cannot be written. Unlike the
            ``record_*`` methods, this one does not drop the error:
            ingestion reports how many samples it stored, and that count
            must not claim samples that never reached the database.
        """
        if not samples:
            return 0
        sources = {sample.get("source") or "unverified" for sample in samples}
        if len(sources) != 1:
            raise InvalidArgumentError(
                f"replace_guiding_samples needs a single source, got {sorted(sources)}"
            )
        (source,) = sources
        timestamps = [sample.get("timestamp", sample.get("time")) for sample in samples]
        if any(timestamp is None for timestamp in timestamps):
            raise InvalidArgumentError("replace_guiding_samples needs a timestamp on every sample")
        connection = None
        try:
            connection = self._connect()
            rows = _guiding_sample_rows(samples)
            span = (source, min(timestamps), max(timestamps))
            stored = connection.execute(_SAME_LOG_SAMPLES_SQL, span).fetchall()
            if [tuple(row) for row in stored] == rows:
                return len(stored)
            cursor = connection.execute(
                "DELETE FROM guiding_samples WHERE source = ? AND timestamp BETWEEN ? AND ?", span
            )
            replaced_count = cursor.rowcount
            connection.executemany(_INSERT_GUIDING_SAMPLE_SQL, rows)
            bump_data_version(connection, "guiding_samples")
            bump_data_version(connection, BULK_GUIDING_SAMPLES_KIND)
            connection.commit()
        except sqlite3.Error as write_error:
            raise StorageError(f"Could not store {len(samples)} guiding samples.") from write_error
        finally:
            if connection is not None:
                connection.close()
        return replaced_count

    def get_guiding_samples(
        self,
        target_name: str | None = None,
        session_id: str | None = None,
        start_time: float | None = None,
        limit: int = 1000,
        sources: Iterable[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Read stored guiding samples, oldest first.

        Parameters
        ----------
        target_name : `str`, optional
            Only samples on this target.
        session_id : `str`, optional
            Only samples of this night, by session id or date.
        start_time : `float`, optional
            Only samples at or after this time, in seconds since 1970.
        limit : `int`, optional
            Most rows to return. Defaults to 1000.
        sources : `~collections.abc.Iterable` [`str`], optional
            Keep only samples whose ``source`` is one of these. `None`
            keeps every sample, including estimates.

        Returns
        -------
        samples : `list` [`dict` [`str`, `Any`]]
            One dictionary per row, keyed by column name.
        """
        query = "SELECT * FROM guiding_samples WHERE 1=1"
        parameters: list[Any] = []
        if target_name:
            query += " AND target_name = ?"
            parameters.append(target_name)
        if session_id:
            query += " AND (session_id = ? OR (timestamp >= ? AND timestamp < ?))"
            parameters.extend([session_id, *_night_bounds(session_id)])
        if start_time is not None:
            query += " AND timestamp >= ?"
            parameters.append(start_time)
        if sources is not None:
            allowed_sources = list(sources)
            query += f" AND source IN ({','.join('?' * len(allowed_sources))})"
            parameters.extend(allowed_sources)
        query += " ORDER BY timestamp ASC LIMIT ?"
        parameters.append(limit)
        return self._read(query, tuple(parameters))

    # -- Polar alignment ---------------------------------------------------

    def record_polar_alignment(self, data: dict[str, Any]) -> None:
        """Store one polar alignment assistant run.

        A run of the same source and time replaces the stored one, so reading
        a log again keeps one row. A run that cannot be stored is logged and
        dropped.

        Parameters
        ----------
        data : `dict` [`str`, `Any`]
            The run: ``session_id``, ``timestamp``, ``status``,
            ``total_error_arcsec``, ``alt_error_arcsec``,
            ``az_error_arcsec``, ``pole_ra``, ``pole_dec``, ``paa_points``
            and ``source``. Only a run of `POLAR_FROM_EKOS_ASSISTANT` is
            read back.
        """
        points = data.get("paa_points") or []
        values = (
            data.get("session_id"),
            data.get("timestamp", datetime.now().timestamp()),
            data.get("status", "aligned"),
            data.get("total_error_arcsec"),
            data.get("alt_error_arcsec"),
            data.get("az_error_arcsec"),
            data.get("pole_ra"),
            data.get("pole_dec"),
            json.dumps(points) if points else None,
            data.get("source"),
        )
        columns = (
            "session_id, timestamp, status, total_error_arcsec, alt_error_arcsec, "
            "az_error_arcsec, pole_ra, pole_dec, paa_points_json, source"
        )
        connection = None
        try:
            connection = self._connect()
            same = "source IS ? AND timestamp = ?"
            stored = connection.execute(
                f"SELECT {columns} FROM polar_alignments WHERE {same}",
                (values[-1], values[1]),
            ).fetchall()
            if [tuple(row) for row in stored] == [values]:
                return
            connection.execute(f"DELETE FROM polar_alignments WHERE {same}", (values[-1], values[1]))
            connection.execute(
                f"INSERT INTO polar_alignments ({columns}) VALUES ({', '.join('?' * len(values))})",
                values,
            )
            bump_data_version(connection, "polar_alignments")
            connection.commit()
        except sqlite3.Error, StorageError:
            logger.exception("Could not store a polar alignment run.")
        finally:
            if connection is not None:
                connection.close()

    def get_polar_alignments(self, session_id: str | None = None, limit: int = 10) -> list[dict[str, Any]]:
        """Read the runs of Ekos's Polar Alignment Assistant, newest first.

        Rows from another source are not measurements and are left in the
        file, unread.

        Parameters
        ----------
        session_id : `str`, optional
            Only runs of this session.
        limit : `int`, optional
            Most runs to return. Defaults to 10; below zero means all.

        Returns
        -------
        runs : `list` [`dict` [`str`, `Any`]]
            One dictionary per run, with the stored columns and the
            measured points decoded into ``paa_points``.
        """
        rows = self._read(
            "SELECT * FROM polar_alignments WHERE (? IS NULL OR session_id = ?) ORDER BY timestamp DESC",
            (session_id, session_id),
        )
        # Picked out here: a file that no program could bring up to date yet
        # has no ``source`` column at all.
        rows = [row for row in rows if row.get("source") == POLAR_FROM_EKOS_ASSISTANT]
        rows = rows if limit < 0 else rows[:limit]
        for row in rows:
            try:
                row["paa_points"] = json.loads(row["paa_points_json"]) if row.get("paa_points_json") else []
            except ValueError:
                row["paa_points"] = []
        return rows

    def newest_alignment_time(self) -> float | None:
        """Give the time of the newest alignment, of either kind.

        Returns
        -------
        timestamp : `float` or `None`
            Seconds since 1970 of the newest plate-solve sync, centering
            round or polar alignment run, or `None` when none is stored.
        """
        rows = self._read(
            "SELECT MAX(newest) AS newest FROM (SELECT MAX(timestamp) AS newest FROM alignment_attempts "
            "UNION ALL SELECT MAX(timestamp) FROM polar_alignments)",
            (),
        )
        return rows[0]["newest"] if rows else None

    # -- Health of the telescope computer ----------------------------------

    def record_night_health(self, night: str, data_json: str) -> None:
        """Store how the telescope computer did in one night.

        The record replaces the night's earlier one. An unchanged record is
        not written again.

        Parameters
        ----------
        night : `str`
            The observing night.
        data_json : `str`
            The record as JSON.
        """
        connection = None
        try:
            connection = self._connect()
            stored = connection.execute(
                "SELECT data_json FROM night_health WHERE night = ?", (night,)
            ).fetchone()
            if stored is not None and stored[0] == data_json:
                return
            connection.execute(
                "INSERT OR REPLACE INTO night_health (night, data_json) VALUES (?, ?)", (night, data_json)
            )
            bump_data_version(connection, "night_health")
            connection.commit()
        except sqlite3.Error, StorageError:
            logger.exception("Could not store the health record of %s.", night)
        finally:
            if connection is not None:
                connection.close()

    def get_night_health_records(self) -> dict[str, str]:
        """Read every stored health record.

        Returns
        -------
        records : `dict` [`str`, `str`]
            The JSON of each night that has one.
        """
        return {
            row["night"]: row["data_json"]
            for row in self._read("SELECT night, data_json FROM night_health", ())
        }

    # -- Data versions -----------------------------------------------------

    def data_versions(self, tables: Iterable[str] = RECORD_VERSION_TABLES) -> dict[str, int] | None:
        """Give a small value per table that changes whenever the table does.

        Every write method of this store, and every write of the wayfinding
        butler, adds one to a counter named after the table inside the same
        transaction as the write (see
        `astrometricslib.drivers.bump_data_version`). An insert, an update in
        place, a delete, and a row number used again all change the counter,
        which row counts and largest row numbers could miss. Reading costs
        one small query.

        Parameters
        ----------
        tables : `~collections.abc.Iterable` [`str`], optional
            Names of counters, normally table names in ``wayfinding.db``. A
            counter never written counts as 0. Defaults to
            `RECORD_VERSION_TABLES`.

        Returns
        -------
        versions : `dict` [`str`, `int`] or `None`
            The counter of each name, or `None` if the database could not be
            read.

        Raises
        ------
        InvalidArgumentError
            If a name is not a plain identifier.
        """
        names = list(tables)
        for name in names:
            if not name.isidentifier():
                raise InvalidArgumentError(f"{name!r} is not a table name.")
        counters = read_data_versions(self.db_path)
        if counters is None:
            logger.error("Could not read the versions of the control records.")
            return None
        return {name: counters.get(name, 0) for name in names}

    def recorded_session_nights(self) -> tuple[frozenset[str], frozenset[str]] | None:
        """Name the nights that have an Ekos session record or a guiding run.

        Only the ``sessionId`` of each stored record is read, inside the
        database, so the records are not decoded into models. The list of
        nights needs nothing else from them.

        Returns
        -------
        nights : `tuple` [`frozenset` [`str`], `frozenset` [`str`]] or `None`
            The session ids of the Ekos session records, then those of the
            guiding runs. `None` if the database could not be read.
        """
        connection = None
        try:
            connection = self._connect(for_write=False)
            result = []
            for statement in (
                "SELECT json_extract(data_json, '$.sessionId') FROM ekos_session_contexts",
                "SELECT json_extract(data_json, '$.sessionId') FROM guiding_runs",
            ):
                try:
                    rows = connection.execute(statement).fetchall()
                except sqlite3.OperationalError as error:
                    if "no such table" not in str(error):
                        logger.exception("Could not read the nights of the recorded sessions.")
                        return None
                    rows = []
                result.append(frozenset(str(row[0]) for row in rows if row[0] is not None))
            return result[0], result[1]
        except sqlite3.Error, StorageError:
            logger.exception("Could not read the nights of the recorded sessions.")
            return None
        finally:
            if connection is not None:
                connection.close()

    def newest_guiding_sample_id(self) -> int | None:
        """Give the row number of the newest stored guiding sample.

        The row numbers only grow (the table uses ``AUTOINCREMENT``), and
        samples are removed only by `replace_guiding_samples`, which also
        adds one to the `BULK_GUIDING_SAMPLES_KIND` counter. So while that
        counter stays the same, the samples stored since a moment are
        exactly those with a larger row number than the newest one then.

        Returns
        -------
        row_id : `int` or `None`
            The largest row number, 0 when there are no samples, or `None`
            if the database could not be read.
        """
        connection = None
        try:
            connection = self._connect(for_write=False)
            return int(connection.execute("SELECT COALESCE(MAX(id), 0) FROM guiding_samples").fetchone()[0])
        except sqlite3.Error, StorageError:
            logger.exception("Could not read the newest guiding sample.")
            return None
        finally:
            if connection is not None:
                connection.close()

    def guiding_sample_nights_after(self, row_id: int) -> frozenset[str] | None:
        """Name the nights that the samples stored after a row belong to.

        A sample belongs to a night, for `get_guiding_samples`, when its
        session id is that night or it was taken during that night. Both are
        named here, so a night not named has exactly the samples it had.

        Parameters
        ----------
        row_id : `int`
            Look at the samples with a larger row number than this
            (`newest_guiding_sample_id`).

        Returns
        -------
        nights : `frozenset` [`str`] or `None`
            The session ids and observing nights of those samples. `None`
            if the database could not be read.
        """
        connection = None
        try:
            connection = self._connect(for_write=False)
            rows = connection.execute(_SAMPLE_NIGHTS_AFTER_SQL, (int(row_id),)).fetchall()
            return frozenset(str(name) for row in rows for name in row if name is not None)
        except sqlite3.Error, StorageError:
            logger.exception("Could not read the nights of the newest guiding samples.")
            return None
        finally:
            if connection is not None:
                connection.close()

    # -- What was worked out for finished nights ---------------------------

    def get_night_result(self, part: str, night: str, inputs: str) -> str | None:
        """Read one kept result of a finished night, if it is still valid.

        Parameters
        ----------
        part : `str`
            What was worked out, such as ``"guiding"``.
        night : `str`
            The observing night.
        inputs : `str`
            The fingerprint of what the result is worked out from now.

        Returns
        -------
        result : `str` or `None`
            The text given to `keep_night_result`. `None` when there is none,
            it was worked out from something else, or it cannot be read.
        """
        rows = self._read(
            "SELECT result FROM night_results WHERE part = ? AND night = ? AND inputs = ?",
            (part, night, inputs),
        )
        try:
            return zlib.decompress(rows[0]["result"]).decode("utf-8") if rows else None
        except zlib.error, TypeError, UnicodeDecodeError:
            logger.warning("The kept %s result of %s cannot be read.", part, night)
            return None

    def keep_night_result(self, part: str, night: str, inputs: str, result: str) -> bool:
        """Keep one result of a finished night, in place of an earlier one.

        Only a program that already writes the library keeps results. Working
        out a night is a read, and a read must not claim the library or fail
        because another program holds it.

        Parameters
        ----------
        part, night, inputs : `str`
            As for `get_night_result`.
        result : `str`
            The result as text.

        Returns
        -------
        kept : `bool`
            `False` when this program may not write, or the write failed.
        """
        if not self._library_has_a_writer():
            return False
        connection = None
        try:
            connection = self._connect()
            connection.execute(
                "INSERT OR REPLACE INTO night_results (part, night, inputs, result) VALUES (?, ?, ?, ?)",
                (part, night, inputs, zlib.compress(result.encode("utf-8"), 1)),
            )
            connection.commit()
            return True
        except LibraryInUseError:
            return False
        except (sqlite3.Error, StorageError) as error:
            # The answer is right without it; it is only worked out again.
            logger.info("The %s result of %s was not kept: %s", part, night, error)
            return False
        finally:
            if connection is not None:
                connection.close()

    @staticmethod
    def _library_has_a_writer() -> bool:
        """Say whether a program holds the library claim, without taking it.

        Returns
        -------
        has_writer : `bool`
            `False` when nobody holds it, so this program does not either.
            When it is held, `_connect` lets the holder and the programs it
            started write, and refuses every other.
        """
        try:
            with file_lock(str(Path(locks_directory()) / _LIBRARY_CLAIM_FILE)):
                return False
        except DeviceInUseError:
            return True

    # -- Shared ------------------------------------------------------------

    def _read(self, query: str, parameters: tuple[Any, ...]) -> list[dict[str, Any]]:
        """Run a read query and return its rows as dictionaries.

        A query that fails is logged, and no rows are returned, so a view
        of past nights shows nothing rather than failing.

        Returns
        -------
        rows : `list` [`dict` [`str`, `Any`]]
            The rows, keyed by column name.
        """
        connection = None
        try:
            connection = self._connect(for_write=False)
            return [dict(row) for row in connection.execute(query, parameters).fetchall()]
        except sqlite3.Error, StorageError:
            logger.exception("Could not read the control records.")
            self.failed_reads += 1
            return []
        finally:
            if connection is not None:
                connection.close()


def _guiding_sample_rows(samples: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    """Turn guiding sample dictionaries into database rows.

    Returns
    -------
    rows : `list` [`tuple`]
        One tuple per sample, in the column order of
        `_INSERT_GUIDING_SAMPLE_SQL`.
    """
    rows = []
    for sample in samples:
        timestamp = sample.get("timestamp", sample.get("time", datetime.now().timestamp()))
        rows.append((
            sample.get("session_id") or observing_night_id(timestamp),
            sample.get("target_name"),
            timestamp,
            sample.get("dra", 0.0),
            sample.get("ddec", 0.0),
            sample.get("pulse_ra", 0.0),
            sample.get("pulse_dec", 0.0),
            sample.get("snr"),
            sample.get("rms_ra"),
            sample.get("rms_dec"),
            sample.get("star_mass"),
            sample.get("source") or "unverified",
        ))
    return rows


def _target_name_key(name: str | None) -> str:
    """Reduce a target's name so that its spellings match.

    The mount may write "M31" where the library has "M 31".

    Returns
    -------
    key : `str`
        The name without spaces and underscores, in lower case. Empty for
        no name.
    """
    return "".join((name or "").replace("_", " ").split()).casefold()


def _visits(frame_times: list[float], elsewhere: list[float]) -> list[tuple[float, float]]:
    """Split a target's frames into visits.

    Parameters
    ----------
    frame_times : `list` [`float`]
        When the target's frames began, oldest first. Must not be empty.
    elsewhere : `list` [`float`]
        When the telescope was on another target, oldest first.

    Returns
    -------
    visits : `list` [`tuple` [`float`, `float`]]
        The first and last frame time of each visit, oldest first.
    """
    visits = [(frame_times[0], frame_times[0])]
    for time in frame_times[1:]:
        first, last = visits[-1]
        next_elsewhere = bisect.bisect_right(elsewhere, last)
        if next_elsewhere < len(elsewhere) and elsewhere[next_elsewhere] < time:
            visits.append((time, time))
        else:
            visits[-1] = (first, time)
    return visits


def _tracking_attempt(
    target_id: str, ra_deg: float, dec_deg: float, timestamp: float, dra: float, ddec: float
) -> dict[str, Any]:
    """Build one attempt for `ControlRecordStore.get_session_target_telemetry`.

    Returns
    -------
    attempt : `dict` [`str`, `Any`]
        The attempt, with camelCase keys.
    """
    return {
        "status": "aligned",
        "deltaRaArcsec": dra,
        "deltaDecArcsec": ddec,
        "ra": ra_deg,
        "dec": dec_deg,
        "pointingErrorArcsec": math.hypot(dra, ddec),
        "timestamp": timestamp,
        "targetName": target_id,
    }
