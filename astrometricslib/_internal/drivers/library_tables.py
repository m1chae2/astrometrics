"""The tables of the library database (``astrometrics.db``), version 5.

This module owns how targets, their frames and stacks, and the star catalog
are laid out in the library database, and how they are read and saved.

Layout (``library_schema`` version 5):

- ``targets``: one row per target. ``ra_deg`` and ``dec_deg`` hold its
  position (ICRS), and are NULL when it is not known. The catalog values have
  a column each. The total exposure is not stored: it is added up from the
  frames. A library made before the preview's protected-object choice was
  removed has a ``preview_bright_object_json`` column too; opening it drops
  that column
  (`_drop_removed_columns`), which keeps the layout version. A library made
  before the star query columns gets ``variable``, ``emission`` and the
  ``star_targets`` rows when it is opened (`_add_star_query_columns`); that
  also keeps the layout version.
- ``frames``: one row per usable frame of a target, keyed by
  ``(target_key, path)``, with a ``position`` that keeps the target's order.
  ``started_at`` is the start of the exposure in Unix seconds (UTC). The
  camera's settings and the pointing have a column each, NULL when the file
  does not hold the value. ``quality_json`` holds what we measured from the
  pixels, with the notes that say how it was measured. The ``file_*``,
  ``header_*`` and ``quality_measured_*`` columns only say whether the file
  must be read or measured again; they are private in `FrameRecord`. A frame
  that was set aside has no row: its file lies in an ``_excluded`` folder.
- ``stacks``: one row per stack of a target, keyed by
  ``(target_key, configuration_id, filter)``. ``configuration_id`` is empty
  for a stack whose frames mix setups or whose setup is not known (SQLite
  would let two ``NULL`` values share a key), so a target has at most one
  such stack for each filter. ``job_id`` names the job that made the stacked
  image, and is empty when that is not known. ``asteroids_json`` lists the
  moving objects found with the stack.
  ``mid_exposure_timestamp`` is the exposure-weighted middle of the stacked
  frames' exposures (Unix seconds, UTC), or NULL when that is not known.
- ``stellar_objects``: one row per star we detected. The query columns are
  the targets, the name, our measured position (``ra`` and ``dec`` from the
  star's ``sky``), the catalog magnitude, the data flags and the spectral
  type of the star's best spectrum, whether our photometry found a period or
  a dip (``variable``) and whether the star's best spectrum shows the star's
  own emission lines (``emission``). ``data_json`` holds the name, the target
  ids, ``sky``, ``sky_err`` and ``sky_job_id``, the catalog values, the
  photometry summary, the variability list and the light curve's table
  metadata.
- ``star_targets``: one row per star and target it belongs to, so a star in
  two targets is found from both. ``stellar_objects.target_id`` keeps the
  same ids joined by commas.
- ``star_features``: one row per star and spectral line that the star's best
  spectrum shows as detected or possible (``feature`` is a short name from
  `STAR_FEATURE_NAMES`, ``verdict`` the stored verdict). An index on
  ``(feature, star_key)`` answers the star query's ``feature`` filter. A
  library made before it gets the table and its rows when it is opened
  (`_add_star_query_columns`), which also keeps the layout version.
- ``equipment_corrections``, ``equipment_a_star_checks`` and
  ``equipment_detection_limits``: the spectroscopy pipeline's own record of the
  instrument shape built from typed stars, its A-star checks and its detection
  limits, per equipment setup (internal; the spectroscopy pipeline's
  `equipment_correction_store` reads and writes them). An older library
  gets the empty tables when it is opened, which keeps the layout version.
- ``photometry_measurements``: one row per star and frame
  (``UNIQUE(star_key, frame_key)``), one for each row of the star's light
  curve. A rerun replaces only the rows of the frames it measured.
- ``spectra``: one row per star and stack (``UNIQUE(star_key, stack_key)``).
  The arrays (wavelength, brightness, error bar and mask, and any extra
  arrays along the trail) are kept in a FITS file beside the target's stacks
  (``lights/<target>/spectra/``); the row holds the classification,
  features, calibration, extraction and quality as JSON, and the file's
  path relative to the stacks folder. A rerun replaces its own row.
- ``stack_detections``: one row per star and stack, with the star's pixel
  position (0-based, photutils convention), flux and FWHM in that stack's
  image, and a private ``radius_px`` that the app uses to draw a circle. A
  stack's rows are written together with `StarStore.write_stack_detections`,
  which replaces the stack's earlier rows.

A star read from the library has the record parts ``sky``, ``catalog``,
``photometry`` and ``variability`` and, loaded on first use, ``light_curve``
and ``spectra``.

A target is still one object in memory. Reading it attaches a private
*baseline* (the column values as read). Saving compares the target with its
baseline and writes only the columns, frames and stacks that changed, in one
transaction. So two programs that change different frames or fields of one
target at the same time both keep their change. A target with no baseline
(made in a script or a test) replaces what is stored. A stack's
``detections`` are read from the library on first use; a stack first saved
in this session gets its reader at the save, so it reads the stars that
astrometry detects on it later without the target being read again.

A database in any other layout is refused with a `LibrarySchemaError`. The
library reads and writes only the version 5 tables. The move from version 4
is made by `astrometricslib._internal.drivers.library_migration`, never on
open.
"""

import hashlib
import json
import logging
import math
import os
import re
import sqlite3
import threading
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import astropy.units as u
import numpy as np
from astropy.coordinates import Angle, SkyCoord
from astropy.time import Time
from pydantic import Field

from astrometricslib._internal.drivers.stored_quality import (
    SIGNAL_TO_NOISE_SOURCE,
    SIGNAL_TO_NOISE_SOURCE_KEY,
    SPECTRUM_SIGNAL_TO_NOISE_SQL,
)
from astrometricslib.foundation.errors import InvalidArgumentError, StorageError
from astrometricslib.foundation.storage import library_files
from astrometricslib.foundation.storage.data_versions import STARS_KIND, TARGETS_KIND, bump_data_version
from astrometricslib.foundation.storage.local_database import connect_db, connect_db_for_read, safe_json_dumps
from astrometricslib.foundation.storage.process_locks import library_holder
from astrometricslib.models.astropy_fields import AngleField, AstropyRecord, SkyCoordField
from astrometricslib.models.catalog_values import CatalogValues
from astrometricslib.models.light_curve import PhotometrySummary, Variability

__all__ = [
    "FRAME_QUALITY_KEYS",
    "LIBRARY_SCHEMA_VERSION",
    "STAR_RECORD_COLUMNS",
    "LibrarySchemaError",
    "StackReference",
    "StarStore",
    "TargetStarResults",
    "TargetStore",
    "create_frames_table",
    "create_stacks_table",
    "ensure_library_schema",
    "library_schema_version",
    "list_missing_spectrum_files",
    "resolve_spectrum_path",
    "sweep_orphan_spectrum_files",
    "table_row_counts",
    "write_spectrum_file",
]

logger = logging.getLogger(__name__)

LIBRARY_SCHEMA_VERSION = 5
"""The layout version this library reads and writes."""


class LibrarySchemaError(StorageError):
    """The library database is in a layout this library does not read."""


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

_SCHEMA_STATEMENTS = (
    "CREATE TABLE IF NOT EXISTS library_schema (version INTEGER NOT NULL)",
    """CREATE TABLE IF NOT EXISTS targets (
  target_key INTEGER PRIMARY KEY,
  id TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL DEFAULT '',
  ra_deg REAL, dec_deg REAL,
  position_unverified INTEGER NOT NULL,
  simbad_object_type TEXT, major_axis_arcmin REAL,
  extra_json TEXT,
  revision INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT NOT NULL,
  minor_axis_arcmin REAL,
  position_angle_deg REAL
) STRICT""",
    """CREATE TABLE IF NOT EXISTS frames (
  frame_key INTEGER PRIMARY KEY,
  target_key INTEGER NOT NULL REFERENCES targets(target_key) ON DELETE CASCADE,
  position INTEGER NOT NULL,
  path TEXT NOT NULL,
  configuration_id TEXT,
  started_at REAL, exposure_s REAL, filter TEXT NOT NULL,
  gain INTEGER, "offset" INTEGER, binning INTEGER,
  camera TEXT, focal_length_mm REAL, pixel_scale_arcsec REAL,
  sensor_temperature_c REAL, focuser_position INTEGER, focuser_temperature_c REAL,
  altitude_deg REAL, azimuth_deg REAL, airmass REAL, pier_side TEXT,
  file_size INTEGER, file_modified_ns INTEGER, header_fields_version INTEGER,
  quality_measured_file_size INTEGER, quality_measured_file_modified_ns INTEGER,
  quality_measured_metric_set TEXT,
  quality_json TEXT NOT NULL,
  extra_json TEXT,
  UNIQUE (target_key, path)
) STRICT""",
    "CREATE INDEX IF NOT EXISTS frames_path ON frames(path)",
    "CREATE INDEX IF NOT EXISTS frames_camera_start ON frames(camera, target_key, started_at)",
    "CREATE INDEX IF NOT EXISTS frames_configuration ON frames(configuration_id) "
    "WHERE configuration_id IS NOT NULL",
    """CREATE TABLE IF NOT EXISTS stacks (
  stack_key INTEGER PRIMARY KEY,
  target_key INTEGER NOT NULL REFERENCES targets(target_key) ON DELETE CASCADE,
  position INTEGER NOT NULL,
  configuration_id TEXT NOT NULL DEFAULT '', filter TEXT NOT NULL,
  stacked_image TEXT NOT NULL,
  asteroids_json TEXT NOT NULL DEFAULT '[]',
  quality_json TEXT NOT NULL,
  extra_json TEXT,
  job_id TEXT NOT NULL DEFAULT '',
  mid_exposure_timestamp REAL,
  UNIQUE (target_key, configuration_id, filter)
) STRICT""",
    "CREATE INDEX IF NOT EXISTS stacks_stacked_image ON stacks(stacked_image)",
    "CREATE INDEX IF NOT EXISTS stacks_job_id ON stacks(job_id)",
    """CREATE TABLE IF NOT EXISTS stellar_objects (
  star_key INTEGER PRIMARY KEY,
  id TEXT NOT NULL UNIQUE,
  target_id TEXT, name TEXT, ra REAL, dec REAL, magnitude REAL,
  has_spectra INTEGER NOT NULL, has_photometry INTEGER NOT NULL, spectral_type TEXT NOT NULL DEFAULT '',
  light_curve_points INTEGER NOT NULL DEFAULT 0,
  variable INTEGER NOT NULL DEFAULT 0, emission INTEGER NOT NULL DEFAULT 0,
  data_json TEXT NOT NULL
)""",
    """CREATE TABLE IF NOT EXISTS star_targets (
  star_key INTEGER NOT NULL REFERENCES stellar_objects(star_key) ON DELETE CASCADE,
  target_id TEXT NOT NULL,
  PRIMARY KEY (star_key, target_id)
) WITHOUT ROWID""",
    "CREATE INDEX IF NOT EXISTS star_targets_by_target ON star_targets(target_id, star_key)",
    """CREATE TABLE IF NOT EXISTS star_features (
  star_key INTEGER NOT NULL REFERENCES stellar_objects(star_key) ON DELETE CASCADE,
  feature TEXT NOT NULL,
  verdict TEXT NOT NULL,
  PRIMARY KEY (star_key, feature)
) WITHOUT ROWID""",
    "CREATE INDEX IF NOT EXISTS star_features_by_feature ON star_features(feature, star_key)",
    "CREATE INDEX IF NOT EXISTS idx_stellar_objects_target_id ON stellar_objects(target_id)",
    "CREATE INDEX IF NOT EXISTS "
    "idx_stellar_objects_dec_ra_magnitude_has_spectra_has_photometry_spectral_type_name_target_id_id "
    "ON stellar_objects(dec, ra, magnitude, has_spectra, has_photometry, spectral_type, name, target_id, id)",
    """CREATE TABLE IF NOT EXISTS photometry_measurements (
  star_key INTEGER NOT NULL REFERENCES stellar_objects(star_key) ON DELETE CASCADE,
  frame_key INTEGER NOT NULL REFERENCES frames(frame_key) ON DELETE CASCADE,
  time_bjd_tdb REAL NOT NULL,
  flux REAL, flux_normalized REAL, flux_detrended REAL, airmass REAL, magnitude REAL, magnitude_error REAL,
  is_saturated INTEGER,
  flux_error REAL, flux_normalized_error REAL, flux_detrended_error REAL,
  exposure_s REAL, session_id TEXT, configuration_id TEXT, filter TEXT, channel TEXT,
  job_id TEXT, nonlinear INTEGER,
  PRIMARY KEY (star_key, frame_key)
) WITHOUT ROWID""",
    "CREATE INDEX IF NOT EXISTS photometry_by_frame ON photometry_measurements(frame_key)",
    """CREATE TABLE IF NOT EXISTS spectra (
  spectrum_key INTEGER PRIMARY KEY,
  star_key INTEGER NOT NULL REFERENCES stellar_objects(star_key) ON DELETE CASCADE,
  stack_key INTEGER NOT NULL REFERENCES stacks(stack_key) ON DELETE CASCADE,
  file_path TEXT,
  file_sha256 TEXT, point_count INTEGER NOT NULL,
  wavelength_min_angstrom REAL, wavelength_max_angstrom REAL,
  self_determined_spectral_type TEXT NOT NULL DEFAULT '', class_probability REAL, signal_to_noise REAL,
  is_emission_line_source INTEGER NOT NULL DEFAULT 0, valid_fraction REAL,
  generated_by_job_id TEXT,
  result_json TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE (star_key, stack_key)
) STRICT""",
    "CREATE INDEX IF NOT EXISTS spectra_stack ON spectra(stack_key)",
    "CREATE INDEX IF NOT EXISTS spectra_type ON spectra(self_determined_spectral_type)",
    """CREATE TABLE IF NOT EXISTS stack_detections (
  star_key INTEGER NOT NULL REFERENCES stellar_objects(star_key) ON DELETE CASCADE,
  stack_key INTEGER NOT NULL REFERENCES stacks(stack_key) ON DELETE CASCADE,
  xcentroid REAL, ycentroid REAL, flux REAL, fwhm REAL, radius_px REAL,
  PRIMARY KEY (star_key, stack_key)
) WITHOUT ROWID""",
    "CREATE INDEX IF NOT EXISTS stack_detections_stack ON stack_detections(stack_key)",
    """CREATE TABLE IF NOT EXISTS equipment_corrections (
  correction_key INTEGER PRIMARY KEY,
  setup_key TEXT NOT NULL,
  version INTEGER NOT NULL,
  status TEXT NOT NULL,
  setup_fingerprint TEXT NOT NULL,
  typed_spectrum_count INTEGER NOT NULL,
  star_count INTEGER NOT NULL,
  night_count INTEGER NOT NULL,
  code_version TEXT NOT NULL,
  created_at TEXT NOT NULL,
  detail_json TEXT NOT NULL,
  UNIQUE (setup_key, version)
) STRICT""",
    """CREATE TABLE IF NOT EXISTS equipment_a_star_checks (
  check_key INTEGER PRIMARY KEY,
  setup_key TEXT NOT NULL,
  star_id TEXT NOT NULL,
  stack_id TEXT NOT NULL,
  response_version INTEGER,
  signal_to_noise REAL NOT NULL,
  tilt_per_1000_angstrom REAL NOT NULL,
  ripple REAL NOT NULL,
  recorded_at TEXT NOT NULL,
  UNIQUE (setup_key, star_id, stack_id)
) STRICT""",
    "CREATE INDEX IF NOT EXISTS equipment_a_star_checks_recent "
    "ON equipment_a_star_checks(setup_key, recorded_at)",
    """CREATE TABLE IF NOT EXISTS equipment_detection_limits (
  setup_key TEXT NOT NULL,
  version INTEGER NOT NULL,
  measured_at TEXT NOT NULL,
  limits_json TEXT NOT NULL,
  PRIMARY KEY (setup_key, version)
) STRICT, WITHOUT ROWID""",
)
"""The version 5 tables and indexes. Every statement can run again safely.

The ``equipment_*`` tables hold the instrument correction of the spectroscopy
pipeline (the spectroscopy pipeline's `equipment_correction_store` reads and
writes them). A library made before them gets them, empty, when it is opened.
"""

_ENSURED_DATABASES: dict[str, tuple[int, int]] = {}
"""Database files whose layout was checked in this process, with the
(device, inode) they had then. A file replaced by another is checked again."""

_ENSURED_LOCK = threading.Lock()
"""Guards `_ENSURED_DATABASES`."""


def _table_columns(connection: sqlite3.Connection, table: str) -> set[str]:
    """List the column names of a table.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection.
    table : `str`
        The table's name (a fixed name, never user text).

    Returns
    -------
    columns : `set` [`str`]
        The names; empty when the table does not exist.
    """
    return {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}


def library_schema_version(connection: sqlite3.Connection) -> int | None:
    """Say which layout a library database uses.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection to the database.

    Returns
    -------
    version : `int` or `None`
        The stored ``library_schema`` version; 1 for the old layout (a
        ``targets`` table with ``data_json``, or a ``stellar_objects`` table
        with no ``star_key``) when no version is stored; `None` for a file
        with neither (a new library).
    """
    if _table_columns(connection, "library_schema"):
        row = connection.execute("SELECT MAX(version) FROM library_schema").fetchone()
        if row is not None and row[0] is not None:
            return int(row[0])
    if "data_json" in _table_columns(connection, "targets"):
        return 1
    star_columns = _table_columns(connection, "stellar_objects")
    if star_columns and "star_key" not in star_columns:
        return 1
    return None


def table_row_counts(connection: sqlite3.Connection) -> dict[str, int]:
    """Count the rows of every table in the database.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection.

    Returns
    -------
    counts : `dict` [`str`, `int`]
        Row count by table name (SQLite's own tables left out).
    """
    names = [
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    ]
    return {name: int(connection.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]) for name in names}


def _file_identity(path: str) -> tuple[int, int] | None:
    """Give the device and inode of a non-empty file.

    Parameters
    ----------
    path : `str`
        The file.

    Returns
    -------
    identity : `tuple` [`int`, `int`] or `None`
        The pair, or `None` for a missing or empty file.
    """
    try:
        status = os.stat(path)
    except OSError:
        return None
    return (status.st_dev, status.st_ino) if status.st_size > 0 else None


def forget_checked_databases() -> None:
    """Forget which database files were checked, so each is checked again.

    Tests call this after they replace a database file by hand.
    """
    with _ENSURED_LOCK:
        _ENSURED_DATABASES.clear()


def ensure_library_schema(connection: sqlite3.Connection, database_path: str) -> None:
    """Make sure the database uses the version 5 layout, creating it if new.

    The check runs once per database file in a process.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection to the database.
    database_path : `str`
        The database file, to remember that it was checked.

    Raises
    ------
    LibrarySchemaError
        If the database holds an older layout or a newer one. The message
        says which layout it found and, when the library can be moved, names
        the script that moves it.
    """
    identity = _file_identity(database_path)
    if identity is not None and _ENSURED_DATABASES.get(database_path) == identity:
        return
    version = library_schema_version(connection)
    if version is not None and version != LIBRARY_SCHEMA_VERSION:
        raise LibrarySchemaError(
            _layout_message(database_path, version), details={"database": database_path, "version": version}
        )
    create_library_tables(connection)
    identity = _file_identity(database_path)
    if identity is not None:
        with _ENSURED_LOCK:
            _ENSURED_DATABASES[database_path] = identity


def _layout_message(database_path: str, version: int | None) -> str:
    """Make the message for a database in a layout this library does not read.

    Parameters
    ----------
    database_path : `str`
        The database file.
    version : `int` or `None`
        The layout version found.

    Returns
    -------
    message : `str`
        The message. For the layout just before this one, it names the script
        that moves the library.
    """
    message = (
        f"The library database {database_path} uses storage layout version {version}; this "
        f"library reads and writes version {LIBRARY_SCHEMA_VERSION} only."
    )
    if version == LIBRARY_SCHEMA_VERSION - 1:
        message += (
            " Stop the app, then run `python -m astrometricslib.scripts.migrate_library` to see what "
            "the move changes, and again with --apply to make it."
        )
    return message


def create_stacks_table(connection: sqlite3.Connection) -> None:
    """Create the ``stacks`` table and its indexes, when they are missing.

    The move from an older layout builds the table again with this.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection.
    """
    for statement in _SCHEMA_STATEMENTS:
        if "EXISTS stacks " in statement or " ON stacks(" in statement:
            connection.execute(statement)


def create_frames_table(connection: sqlite3.Connection) -> None:
    """Create the ``frames`` table and its indexes, where missing.

    `astrometricslib._internal.drivers.library_migration` uses it to build the
    table again, inside its own transaction.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection.
    """
    for statement in _SCHEMA_STATEMENTS:
        if " frames (" in statement or " ON frames(" in statement:
            connection.execute(statement)


def create_library_tables(connection: sqlite3.Connection) -> None:
    """Create the version 5 tables and record the version, then commit.

    A library made before the star query columns also gets them here (see
    `_add_star_query_columns`).

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection with no transaction of its own in progress.
    """
    had_star_targets = bool(_table_columns(connection, "star_targets"))
    had_star_features = bool(_table_columns(connection, "star_features"))
    for statement in _SCHEMA_STATEMENTS:
        connection.execute(statement)
    _drop_removed_columns(connection)
    _add_star_query_columns(connection, had_star_targets, had_star_features)
    if connection.execute("SELECT COUNT(*) FROM library_schema").fetchone()[0] == 0:
        connection.execute("INSERT INTO library_schema (version) VALUES (?)", (LIBRARY_SCHEMA_VERSION,))
    connection.commit()


_PERIOD_OR_DIP_FOUND = ("detected", "possible")
"""The verdicts of a period search or a dip search that make a star variable.

They are the values of `VERDICT_DETECTED` and `VERDICT_POSSIBLE` in
`astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector`.
The drivers do not import the pipelines, so the words are repeated here."""

_BEST_SPECTRUM_ORDER = f"ORDER BY {SPECTRUM_SIGNAL_TO_NOISE_SQL} DESC NULLS LAST, spectrum_key LIMIT 1"
"""Puts a star's best spectrum first: the highest signal-to-noise ratio; a
spectrum with no ratio ranks last, and the oldest of equals wins (the one
`StellarObject.spectrum` gives)."""


def best_spectrum_value_sql(star_key_sql: str, expression: str) -> str:
    """Build the SQL that reads one fact of a star's best spectrum.

    Parameters
    ----------
    star_key_sql : `str`
        The SQL that gives the star's key (a ``?`` or a column).
    expression : `str`
        The SQL expression of one ``spectra`` row to read.

    Returns
    -------
    sql : `str`
        A scalar sub-select, `NULL` when the star has no spectrum.
    """
    return f"(SELECT {expression} FROM spectra WHERE star_key = {star_key_sql} {_BEST_SPECTRUM_ORDER})"


BEST_CLASS_PROBABILITY_QUERY = (
    "SELECT s.id, " + best_spectrum_value_sql("s.star_key", "class_probability") + " "
    "FROM stellar_objects s WHERE s.id IN (SELECT value FROM json_each(?))"
)
"""Reads the probability of each listed star's class (the ids go in as one JSON
list), from the same best spectrum that gives the star's ``spectral_type``."""


OTHER_NAMES_QUERY = (
    "SELECT id, json_extract(data_json, '$.catalog.aliases'), "
    "json_extract(data_json, '$.catalog.gaia_source_id') "
    "FROM stellar_objects WHERE id IN (SELECT value FROM json_each(?))"
)
"""Reads the other names and the Gaia DR3 number of each listed star (the ids
go in as one JSON list). The database takes them out of the stored record, so
no record is decoded."""


STAR_FEATURE_NAMES: dict[str, str] = {
    "Hydrogen Balmer series (H-alpha)": "H-alpha",
    "Hydrogen Balmer series (H-beta)": "H-beta",
    "Hydrogen Balmer series (H-gamma)": "H-gamma",
    "Hydrogen Balmer series (H-delta)": "H-delta",
    "Calcium II H & K": "Ca H&K",
    "Magnesium b triplet": "Mg b",
    "Sodium D doublet": "Na D",
    "G band (CH)": "G band (CH)",
    "CH and iron blend (G band)": "G band (CH)",
    "H-alpha": "H-alpha",
    "H-beta": "H-beta",
}
"""The line names the star query's ``feature`` filter knows, by stored name.

A spectrum's features table stores the long names of
`NAMED_FEATURES` (``Hydrogen Balmer series (H-alpha)``); older spectra use
``CH and iron blend (G band)``, and a spectrum of glowing gas names a plain
``H-alpha`` or ``H-beta``. Each maps to one short name. A blend of several
lines (``H-alpha + [N II]``), the titanium oxide bands and the nebular lines
are not listed, so they are never matched. The drivers do not import the
pipelines, so the names are repeated here."""

STAR_FEATURE_FILTER_NAMES: tuple[str, ...] = tuple(dict.fromkeys(STAR_FEATURE_NAMES.values()))
"""The short line names a star query can ask for, in a fixed order."""

_FEATURE_FOUND_VERDICTS = ("detected", "possible")
"""The verdicts that count as the line being in the spectrum."""

_EMISSION_EXPRESSION = "(self_determined_spectral_type GLOB '*e' AND is_emission_line_source = 0)"
"""True for the spectrum of an emission-line star.

The classifier ends the type of a star that shows its own emission with "e"
(``Be``, see `reported_spectral_type`). A spectrum of glowing gas has no
type and ``is_emission_line_source`` set, so it never counts."""

_VARIABLE_FROM_JSON_SQL = (
    "CASE WHEN json_valid(data_json) THEN EXISTS ("
    "SELECT 1 FROM json_each(stellar_objects.data_json, '$.variability') AS found "
    "WHERE json_extract(found.value, '$.periodogram.verdict') IN ('detected', 'possible') "
    "OR json_extract(found.value, '$.transit_candidate.verdict') IN ('detected', 'possible')) "
    "ELSE 0 END"
)
"""SQL that reads ``variable`` out of a stored record (the one-time fill)."""


def _add_star_query_columns(
    connection: sqlite3.Connection, had_star_targets: bool, had_star_features: bool = True
) -> None:
    """Give an older library the star query columns and fill them once.

    A library made before this change lacks ``stellar_objects.variable`` and
    ``emission`` and has an empty ``star_targets`` table, and one made
    before the spectral-line filter has an empty ``star_features`` table.
    This adds the columns and fills all four from what is stored (the
    variability list of ``data_json``, the spectra rows and the
    ``target_id`` column). Nothing
    is dropped or rewritten, so it is safe to run again: the work happens in
    one transaction, only when a column or the link table is missing, and
    the link rows are inserted with ``OR IGNORE``. The indexes are made
    whenever the columns exist.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection with no transaction of its own in progress.
    had_star_targets : `bool`
        Whether the ``star_targets`` table existed before this open. A table
        that was just made is empty and is filled from ``target_id``.
    had_star_features : `bool`, optional
        Whether the ``star_features`` table existed before this open. A table
        that was just made is filled from each star's best spectrum.
    """
    columns = _table_columns(connection, "stellar_objects")
    if not {"variable", "emission"} <= columns or not had_star_targets or not had_star_features:
        if connection.in_transaction:
            connection.commit()
        connection.execute("BEGIN IMMEDIATE")
        try:
            # Another program may have made the change while this one waited
            # for the lock, so look again.
            columns = _table_columns(connection, "stellar_objects")
            if "variable" not in columns:
                connection.execute(
                    "ALTER TABLE stellar_objects ADD COLUMN variable INTEGER NOT NULL DEFAULT 0"
                )
                connection.execute(f"UPDATE stellar_objects SET variable = {_VARIABLE_FROM_JSON_SQL}")
            if "emission" not in columns:
                connection.execute(
                    "ALTER TABLE stellar_objects ADD COLUMN emission INTEGER NOT NULL DEFAULT 0"
                )
                connection.execute(
                    "UPDATE stellar_objects SET emission = COALESCE("
                    f"{best_spectrum_value_sql('stellar_objects.star_key', _EMISSION_EXPRESSION)}, 0)"
                )
            if not had_star_targets:
                links = [
                    (int(row[0]), target_id)
                    for row in connection.execute(
                        "SELECT star_key, target_id FROM stellar_objects "
                        "WHERE target_id IS NOT NULL AND target_id != ''"
                    )
                    for target_id in split_target_ids(row[1])
                ]
                connection.executemany(
                    "INSERT OR IGNORE INTO star_targets (star_key, target_id) VALUES (?, ?)", links
                )
            if not had_star_features:
                for (star_key,) in connection.execute("SELECT DISTINCT star_key FROM spectra").fetchall():
                    _refresh_star_features(connection, int(star_key))
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
    connection.execute(
        "CREATE INDEX IF NOT EXISTS stellar_objects_variable ON stellar_objects(star_key) WHERE variable = 1"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS stellar_objects_emission ON stellar_objects(star_key) WHERE emission = 1"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS stellar_objects_spectral_type ON stellar_objects(spectral_type) "
        "WHERE spectral_type != ''"
    )


_REMOVED_TARGET_COLUMNS = ("preview_bright_object_json",)
"""Columns of ``targets`` that the library no longer uses.

``preview_bright_object_json`` held the preview's protected-object choice,
removed in issue #229. It is ``NOT NULL`` with no default, so a library that
still has it could not take a new target.
"""


def _drop_removed_columns(connection: sqlite3.Connection) -> None:
    """Drop the columns in `_REMOVED_TARGET_COLUMNS` from an older library.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection with no transaction of its own in progress.
    """
    present = _table_columns(connection, "targets")
    for column in _REMOVED_TARGET_COLUMNS:
        if column in present:
            connection.execute(f"ALTER TABLE targets DROP COLUMN {column}")


_TABLE_NAME = re.compile(r"CREATE TABLE IF NOT EXISTS (\w+)")
"""Finds the table a statement of `_SCHEMA_STATEMENTS` creates."""


def _layout_is_current(connection: sqlite3.Connection) -> bool:
    """Tell whether the database needs no change before it is read.

    The version number alone is not enough: a version 5 library made before
    the star query columns, the star-to-target links or the spectral-line
    table still needs `create_library_tables` to add and fill them, and that
    is a write.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection, which may be read-only.

    Returns
    -------
    current : `bool`
        `True` when the version is 5, every table exists, the star query
        columns exist and no removed column is left.
    """
    if library_schema_version(connection) != LIBRARY_SCHEMA_VERSION:
        return False
    tables = {
        str(row[0]) for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    needed = {match.group(1) for statement in _SCHEMA_STATEMENTS if (match := _TABLE_NAME.search(statement))}
    if not needed <= tables:
        return False
    if not {"variable", "emission"} <= _table_columns(connection, "stellar_objects"):
        return False
    return not set(_REMOVED_TARGET_COLUMNS) & _table_columns(connection, "targets")


def open_library_database(
    database_path: str, *, read_only: bool = False, for_read: bool = False
) -> sqlite3.Connection:
    """Open the library database, checked to be in the version 5 layout.

    Parameters
    ----------
    database_path : `str`
        The database file.
    read_only : `bool`, optional
        Open the file read-only. The layout must then already be version 5.
    for_read : `bool`, optional
        The caller only reads. A database already in the version 5 layout
        opens without taking the library claim (read-only while another
        process holds it). A new or old database must be created or
        migrated, which is a write: that takes the claim, or, when another
        process holds it, raises `LibrarySchemaError`.

    Returns
    -------
    connection : `sqlite3.Connection`
        The connection, with foreign keys switched on.

    Raises
    ------
    LibrarySchemaError
        If the database holds another layout, or (with `for_read`) has to be
        created or migrated while another process holds the library claim.
    """
    if for_read and not read_only:
        connection = connect_db_for_read(database_path)
        if _layout_is_current(connection):
            connection.execute("PRAGMA foreign_keys=ON")
            return connection
        version = library_schema_version(connection)
        connection.close()
        holder = library_holder()
        if version is not None and version != LIBRARY_SCHEMA_VERSION:
            raise LibrarySchemaError(
                _layout_message(database_path, version),
                details={"database": database_path, "version": version},
            )
        if holder is not None:
            raise LibrarySchemaError(
                f"The library database {database_path} is not in storage layout version "
                f"{LIBRARY_SCHEMA_VERSION}, and another program (process {holder['process_id']}) "
                "holds the library, so it cannot be created or migrated now. Close that program "
                "and try again.",
                details={"database": database_path, "version": version},
            )
    if read_only:
        from urllib.parse import quote

        connection = sqlite3.connect(f"file:{quote(database_path)}?mode=ro", uri=True, timeout=30.0)
        connection.row_factory = sqlite3.Row
        version = library_schema_version(connection)
        if version != LIBRARY_SCHEMA_VERSION:
            connection.close()
            raise LibrarySchemaError(
                _layout_message(database_path, version),
                details={"database": database_path, "version": version},
            )
        return connection
    connection = connect_db(database_path)
    try:
        ensure_library_schema(connection, database_path)
        connection.execute("PRAGMA foreign_keys=ON")
    except BaseException:
        connection.close()
        raise
    return connection


def _now_text() -> str:
    """Give the time now in UTC as ISO 8601 text.

    Returns
    -------
    now : `str`
        The time, for an ``updated_at`` column.
    """
    return datetime.now(UTC).isoformat()


def _same_value(first: Any, second: Any) -> bool:
    """Compare two column values, counting two NaN values as equal.

    Returns
    -------
    same : `bool`
        `True` when the values are equal, or both are NaN.
    """
    if isinstance(first, float) and isinstance(second, float) and math.isnan(first) and math.isnan(second):
        return True
    return type(first) is type(second) and first == second


# ---------------------------------------------------------------------------
# Mapping models to columns
# ---------------------------------------------------------------------------

#: How a model field is kept in a column: as text, as text (or an enum's
#: text) that is empty for `None`, an enum's text, a 0/1 number, a
#: floating-point number, a whole number, JSON text, or a moment as Unix
#: seconds (UTC).
_TEXT, _TEXT_OR_EMPTY, _ENUM = "text", "text_or_empty", "enum"
_BOOL, _REAL, _INT, _JSON, _TIME = "bool", "real", "int", "json", "time"


@dataclass(frozen=True)
class _ColumnMap:
    """How the fields of one model class are kept in the columns of a table.

    Attributes
    ----------
    columns : `tuple` [`tuple` [`str`, `str`, `str`]]
        ``(column, field name, kind)`` for each field with a column.
    """

    columns: tuple[tuple[str, str, str], ...]

    @property
    def field_names(self) -> frozenset[str]:
        """The model fields that have a column.

        Returns
        -------
        names : `frozenset` [`str`]
            The field names.
        """
        return frozenset(name for _, name, _ in self.columns)

    @property
    def column_names(self) -> tuple[str, ...]:
        """The table columns, in order, with ``extra_json`` last.

        Returns
        -------
        names : `tuple` [`str`, ...]
            The column names.
        """
        return (*(column for column, _, _ in self.columns), "extra_json")


_TARGET_COLUMNS = _ColumnMap((
    ("id", "id", _TEXT),
    ("name", "name", _TEXT),
    ("position_unverified", "sky_unverified", _BOOL),
))
"""The target's own columns. ``frames`` and ``stacks`` have tables, and
``sky`` and ``catalog`` are spread over the columns named below."""

_TARGET_SKY_COLUMNS = ("ra_deg", "dec_deg")
"""The columns of ``Target.sky``."""

_TARGET_CATALOG_ANGLES = (
    ("major_axis_arcmin", "major_axis", u.arcmin),
    ("minor_axis_arcmin", "minor_axis", u.arcmin),
    ("position_angle_deg", "position_angle", u.deg),
)
"""The angles of ``Target.catalog``: column, field and the column's unit."""

_TARGET_WRITE_COLUMNS = (
    *_TARGET_COLUMNS.column_names,
    *_TARGET_SKY_COLUMNS,
    "simbad_object_type",
    *(column for column, _, _ in _TARGET_CATALOG_ANGLES),
)
"""The target columns a save writes (besides revision and update time)."""

_TARGET_CHILD_FIELDS = frozenset({"frames", "stacks", "sky", "catalog"})
"""Target fields kept in tables of their own, or in several columns."""

_FRAME_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("path", "path", _TEXT),
    ("configuration_id", "configuration_id", _TEXT),
    ("started_at", "capture.started_at", _TIME),
    ("exposure_s", "capture.exposure_s", _REAL),
    ("filter", "capture.filter", _ENUM),
    ("gain", "capture.gain", _INT),
    ('"offset"', "capture.offset", _INT),
    ("binning", "capture.binning", _INT),
    ("camera", "capture.camera", _TEXT),
    ("focal_length_mm", "capture.focal_length_mm", _REAL),
    ("pixel_scale_arcsec", "capture.pixel_scale_arcsec", _REAL),
    ("sensor_temperature_c", "capture.sensor_temperature_c", _REAL),
    ("focuser_position", "capture.focuser_position", _INT),
    ("focuser_temperature_c", "capture.focuser_temperature_c", _REAL),
    ("altitude_deg", "pointing.altitude_deg", _REAL),
    ("azimuth_deg", "pointing.azimuth_deg", _REAL),
    ("airmass", "pointing.airmass", _REAL),
    ("pier_side", "pointing.pier_side", _TEXT),
)
"""The frame record's columns that are fields: column, field and kind. A
field inside a group is written ``group.field``."""

_FRAME_PRIVATE_COLUMNS = (
    ("file_size", "_file_size"),
    ("file_modified_ns", "_file_modified_ns"),
    ("header_fields_version", "_header_fields_version"),
    ("quality_measured_file_size", "_quality_measured_file_size"),
    ("quality_measured_file_modified_ns", "_quality_measured_file_modified_ns"),
    ("quality_measured_metric_set", "_quality_measured_metric_set"),
)
"""The frame columns kept in private attributes: column and attribute."""

FRAME_QUALITY_KEYS = (
    ("starWidthPx", "star_width_px"),
    ("starRoundness", "star_roundness"),
    ("skyLevelAdu", "sky_level_adu"),
    ("skyGlow", "sky_glow"),
    ("sensitivityMag", "sensitivity_mag"),
    ("saturatedFraction", "saturated_fraction"),
    ("saturatedStarFraction", "saturated_star_fraction"),
    ("driftPx", "drift_px"),
    ("verdict", "verdict"),
    ("starWidthMethod", "_star_width_method"),
    ("skyLevelMethod", "_sky_level_method"),
    ("saturatedFractionLimitAdu", "_saturated_fraction_limit_adu"),
    ("registrationDxPx", "_registration_dx_px"),
    ("registrationDyPx", "_registration_dy_px"),
)
"""The keys of ``frames.quality_json``, with the attribute of `FrameQuality`
each one holds. A value that is not known has no key."""

_KEPT_BY_HAND_KEY = "keptByHand"
"""The key of ``frames.extra_json`` that marks a frame a person put back
(``FrameRecord._kept_by_hand``). A library made before it has no such key."""

_FRAME_FIELDS_NOT_STORED = frozenset({"target_id", "exclusion"})
"""Frame fields with no column: the row points at its target, and only a
usable frame has a row."""

_FRAME_COLUMN_NAMES = (
    *(column for column, _, _ in _FRAME_COLUMNS),
    *(column for column, _ in _FRAME_PRIVATE_COLUMNS),
    "quality_json",
    "extra_json",
)
"""Every column of a frame row that a save writes."""

_STACK_COLUMNS = _ColumnMap((
    ("configuration_id", "configuration_id", _TEXT_OR_EMPTY),
    ("filter", "filter", _TEXT_OR_EMPTY),
    ("stacked_image", "stacked_image", _TEXT),
    ("job_id", "job_id", _TEXT_OR_EMPTY),
    ("asteroids_json", "asteroids", _JSON),
))
"""The stack record's columns that are fields of the model."""

_STACK_RUNS_COLUMN = "quality_json"
"""The stack column that holds the private record of the runs made on it."""

_STACK_FIELDS_NOT_STORED = frozenset({"target_id"})
"""Stack fields worked out on read: the row already points at its target."""

_STACK_TIME_COLUMN = "mid_exposure_timestamp"
"""The stack column kept in a private attribute, not a model field."""

_STACK_COLUMN_NAMES = (*_STACK_COLUMNS.column_names, _STACK_RUNS_COLUMN, _STACK_TIME_COLUMN)
"""Every column of a stack row that a save writes."""


def _dump_json(value: Any) -> str:
    """Write a field value (a model, a list of models or a dict) as JSON text.

    Parameters
    ----------
    value : `Any`
        The value.

    Returns
    -------
    text : `str`
        The JSON text, with field aliases as keys.
    """
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="python", by_alias=True)
    elif isinstance(value, list):
        value = [item.model_dump(mode="python", by_alias=True) for item in value]
    return safe_json_dumps(value)


def _to_column(value: Any, kind: str) -> Any:
    """Turn a field value into the value its column stores.

    Parameters
    ----------
    value : `Any`
        The field value.
    kind : `str`
        How the column keeps it (see `_TEXT` and the others).

    Returns
    -------
    stored : `Any`
        Text, a number, or `None`.
    """
    if kind == _JSON:
        return _dump_json(value)
    if kind == _TEXT_OR_EMPTY:
        return "" if value is None else str(value)
    if value is None:
        return None
    if kind == _ENUM:
        return str(getattr(value, "value", value))
    if kind == _BOOL:
        return int(bool(value))
    if kind == _REAL:
        return float(value)
    if kind == _INT:
        return int(value)
    if kind == _TIME:
        return value.timestamp()
    return str(value)


def _from_column(value: Any, kind: str) -> Any:
    """Turn a stored column value back into the value a field takes.

    Parameters
    ----------
    value : `Any`
        The stored value.
    kind : `str`
        How the column keeps it.

    Returns
    -------
    field_value : `Any`
        The value to validate into the model.
    """
    if kind == _JSON:
        return json.loads(value)
    if kind == _TEXT_OR_EMPTY:
        return value or None
    if value is None:
        return None
    if kind == _BOOL:
        return bool(value)
    if kind == _TIME:
        return datetime.fromtimestamp(value, UTC)
    return value


def _row_values(model: Any, column_map: _ColumnMap, skip: frozenset[str] = frozenset()) -> dict[str, Any]:
    """Give the column values of one model instance.

    Fields with no column (other than those in ``skip``) go into
    ``extra_json``, so a new model field is kept until it gets a column. A
    NaN number goes there too, because SQLite stores NaN as ``NULL``, which
    would read back as `None`.

    Parameters
    ----------
    model : `pydantic.BaseModel`
        The instance.
    column_map : `_ColumnMap`
        How its fields map to columns.
    skip : `frozenset` [`str`], optional
        Fields kept elsewhere (a target's frames and stacks).

    Returns
    -------
    values : `dict` [`str`, `Any`]
        The value of each column, by column name.
    """
    model_fields = type(model).model_fields
    values: dict[str, Any] = {}
    extra: dict[str, Any] = {}
    for column, name, kind in column_map.columns:
        value = _to_column(getattr(model, name), kind)
        if kind == _REAL and value is not None and math.isnan(value):
            extra[model_fields[name].alias or name] = value
            value = None
        values[column.strip('"')] = value
    for name in model_fields:
        if name not in column_map.field_names and name not in skip:
            extra[model_fields[name].alias or name] = getattr(model, name)
    values["extra_json"] = _dump_json(extra) if extra else None
    return values


def _payload(row: Any, column_map: _ColumnMap, model_class: type) -> dict[str, Any]:
    """Build the dictionary a model validates from, out of one stored row.

    Parameters
    ----------
    row : `sqlite3.Row`
        The stored row.
    column_map : `_ColumnMap`
        How the model's fields map to columns.
    model_class : `type`
        The model class (for the field aliases).

    Returns
    -------
    payload : `dict` [`str`, `Any`]
        The field values keyed by alias.
    """
    model_fields = model_class.model_fields
    payload: dict[str, Any] = {}
    for column, name, kind in column_map.columns:
        payload[model_fields[name].alias or name] = _from_column(row[column.strip('"')], kind)
    extra = row["extra_json"]
    if extra:
        payload.update(json.loads(extra))
    return payload


def unmapped_model_fields() -> dict[str, list[str]]:
    """List the model fields that have neither a column nor a JSON column.

    A new field of `Target`, `FrameRecord` or `Stack` is
    kept in ``extra_json`` until a column is added for it. The unit tests call
    this so a new field is noticed.

    Returns
    -------
    unmapped : `dict` [`str`, `list` [`str`]]
        For each model class name, the fields with no mapping. Empty lists
        when every field is mapped.
    """
    from astrometricslib.models.target import FrameQuality, FrameRecord, Stack, Target

    mapped = {name for _, name, _ in _FRAME_COLUMNS} | _FRAME_FIELDS_NOT_STORED
    frame_fields = set(FrameRecord.model_fields) - {"capture", "pointing", "quality"}
    for group in ("capture", "pointing"):
        group_fields = FrameRecord.model_fields[group].annotation.model_fields
        frame_fields |= {f"{group}.{name}" for name in group_fields}
    frame_fields |= {
        name for name in FrameQuality.model_fields if name not in dict(FRAME_QUALITY_KEYS).values()
    }
    return {
        "Target": sorted(set(Target.model_fields) - _TARGET_COLUMNS.field_names - _TARGET_CHILD_FIELDS),
        "FrameRecord": sorted(frame_fields - mapped),
        "Stack": sorted(set(Stack.model_fields) - _STACK_COLUMNS.field_names - _STACK_FIELDS_NOT_STORED),
    }


# ---------------------------------------------------------------------------
# Targets
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TargetStarResults:
    """What the stars lose when a target is deleted with its results.

    Attributes
    ----------
    star_ids : `list` [`str`]
        The stars that belong to no other target.
    light_curve_star_ids : `list` [`str`]
        The stars with light-curve points measured on the target's frames.
    spectra : `list` [`tuple` [`str`, `str` or `None`]]
        The star and the file (relative to the stacks folder) of each
        spectrum extracted from the target's stacks.
    other_spectrum_files : `frozenset` [`str`]
        The spectrum files of the other targets' stacks. They stay.
    """

    star_ids: list[str] = field(default_factory=list)
    light_curve_star_ids: list[str] = field(default_factory=list)
    spectra: list[tuple[str, str | None]] = field(default_factory=list)
    other_spectrum_files: frozenset[str] = frozenset()


_BASELINE_ATTRIBUTE = "_stored_baseline"
"""Where a read target keeps its baseline. It is kept in the instance's
``__dict__`` under a name that is not a model field, so it is copied with the
target (``model_copy``, a refresh that moves ``__dict__``) but never saved,
dumped or compared."""


@dataclass
class TargetBaseline:
    """The stored column values of one target, as last read or saved.

    Attributes
    ----------
    target_key : `int`
        The target's row key.
    revision : `int`
        The target's revision when it was read or saved.
    target : `dict` [`str`, `Any`]
        The target's own column values.
    frames : `dict` [`str`, `dict` [`str`, `Any`]]
        The column values of each frame, by path.
    frame_order : `list` [`str`]
        The frame paths in order.
    stacks : `dict` [`tuple` [`str`, `str`], `dict` [`str`, `Any`]]
        The column values of each stack, by (configuration id, filter).
    stack_order : `list` [`tuple` [`str`, `str`]]
        The stack keys in order.
    """

    target_key: int
    revision: int
    target: dict[str, Any] = field(default_factory=dict)
    frames: dict[str, dict[str, Any]] = field(default_factory=dict)
    frame_order: list[str] = field(default_factory=list)
    stacks: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    stack_order: list[tuple[str, str]] = field(default_factory=list)


def target_baseline(target: Any) -> TargetBaseline | None:
    """Give the baseline a target carries, if it was read from the library.

    Parameters
    ----------
    target : `Target`
        The target.

    Returns
    -------
    baseline : `TargetBaseline` or `None`
        The baseline, or `None` for a target made in memory.
    """
    baseline = target.__dict__.get(_BASELINE_ATTRIBUTE)
    return baseline if isinstance(baseline, TargetBaseline) else None


def _set_baseline(target: Any, baseline: TargetBaseline | None) -> None:
    """Attach a baseline to a target (or remove it).

    Parameters
    ----------
    target : `Target`
        The target.
    baseline : `TargetBaseline` or `None`
        The baseline.
    """
    if baseline is None:
        target.__dict__.pop(_BASELINE_ATTRIBUTE, None)
    else:
        target.__dict__[_BASELINE_ATTRIBUTE] = baseline


def _unique_frames(target: Any) -> list[Any]:
    """Give the target's frames with each path once, warning on a repeat.

    Returns
    -------
    frames : `list` [`FrameRecord`]
        The frames in order, the first of each path kept.
    """
    seen: set[str] = set()
    frames = []
    for frame in target.frames:
        if frame.path in seen:
            logger.warning("Target %s lists frame %s twice; it is saved once.", target.id, frame.path)
            continue
        seen.add(frame.path)
        frames.append(frame)
    return frames


def _frame_values(frame: Any) -> dict[str, Any]:
    """Give the column values of one frame.

    A NaN number goes into ``extra_json``, because SQLite stores NaN as
    ``NULL``, which would read back as `None`. So does the mark of a frame a
    person put back, which only such a frame has.

    Parameters
    ----------
    frame : `FrameRecord`
        The frame.

    Returns
    -------
    values : `dict` [`str`, `Any`]
        The value of each column of `_FRAME_COLUMN_NAMES`, in that order.
    """
    parts = {"capture": frame.capture, "pointing": frame.pointing}
    values: dict[str, Any] = {}
    extra: dict[str, float | bool] = {}
    for column, name, kind in _FRAME_COLUMNS:
        group, _, own_name = name.rpartition(".")
        value = _to_column(getattr(parts[group] if group else frame, own_name), kind)
        if kind == _REAL and value is not None and math.isnan(value):
            extra[name] = value
            value = None
        values[column.strip('"')] = value
    for column, name in _FRAME_PRIVATE_COLUMNS:
        values[column] = getattr(frame, name)
    if frame._kept_by_hand:
        extra[_KEPT_BY_HAND_KEY] = True
    values["quality_json"] = safe_json_dumps({
        key: value for key, name in FRAME_QUALITY_KEYS if (value := getattr(frame.quality, name)) is not None
    })
    values["extra_json"] = _dump_json(extra) if extra else None
    return values


def _frame_payload(row: Any) -> dict[str, Any]:
    """Build the dictionary a `FrameRecord` validates from.

    Parameters
    ----------
    row : `sqlite3.Row`
        The stored row.

    Returns
    -------
    payload : `dict` [`str`, `Any`]
        The field values, without the private ones (see
        `_fill_private_frame_values`).
    """
    payload: dict[str, Any] = {"capture": {}, "pointing": {}}
    extra = json.loads(row["extra_json"]) if row["extra_json"] else {}
    for column, name, kind in _FRAME_COLUMNS:
        group, _, own_name = name.rpartition(".")
        place = payload[group] if group else payload
        place[own_name] = extra.get(name, _from_column(row[column.strip('"')], kind))
    quality = json.loads(row["quality_json"])
    payload["quality"] = {
        name: quality.get(key) for key, name in FRAME_QUALITY_KEYS if not name.startswith("_")
    }
    return payload


def _fill_private_frame_values(frame: Any, row: Any) -> None:
    """Give a frame just read the private values of its row.

    Parameters
    ----------
    frame : `FrameRecord`
        The frame.
    row : `sqlite3.Row`
        The stored row.
    """
    for column, name in _FRAME_PRIVATE_COLUMNS:
        setattr(frame, name, row[column])
    if row["extra_json"]:
        frame._kept_by_hand = bool(json.loads(row["extra_json"]).get(_KEPT_BY_HAND_KEY))
    quality = json.loads(row["quality_json"])
    for key, name in FRAME_QUALITY_KEYS:
        if name.startswith("_"):
            setattr(frame.quality, name, quality.get(key))


def _stack_key(stack: Any) -> tuple[str, str]:
    """Give the key that names a stack within its target.

    Returns
    -------
    key : `tuple` [`str`, `str`]
        (configuration id, filter), each empty when the stack names none.
    """
    return (stack.configuration_id or "", stack.filter or "")


def _stack_values(stack: Any) -> dict[str, Any]:
    """Give the column values of one stack.

    Parameters
    ----------
    stack : `Stack`
        The stack.

    Returns
    -------
    values : `dict` [`str`, `Any`]
        The value of each column of `_STACK_COLUMN_NAMES`.
    """
    values = _row_values(stack, _STACK_COLUMNS, skip=_STACK_FIELDS_NOT_STORED)
    return {
        **values,
        _STACK_RUNS_COLUMN: _to_column(stack._runs, _JSON),
        _STACK_TIME_COLUMN: stack._mid_exposure_timestamp,
    }


def _unique_stacks(target: Any) -> list[Any]:
    """Give the target's stacks with each key once, warning on a repeat.

    Returns
    -------
    stacks : `list` [`Stack`]
        The stacks in order, the first of each key kept.
    """
    seen: set[tuple[str, str]] = set()
    stacks = []
    for stack in target.stacks:
        key = _stack_key(stack)
        if key in seen:
            logger.warning("Target %s lists stack %s twice; it is saved once.", target.id, key)
            continue
        seen.add(key)
        stacks.append(stack)
    return stacks


def _target_values(target: Any) -> dict[str, Any]:
    """Give a target's own column values.

    Returns
    -------
    values : `dict` [`str`, `Any`]
        The value of each column of `_TARGET_WRITE_COLUMNS`.
    """
    values = _row_values(target, _TARGET_COLUMNS, skip=_TARGET_CHILD_FIELDS)
    sky, catalog = target.sky, target.catalog
    values["ra_deg"] = None if sky is None else float(sky.ra.deg)
    values["dec_deg"] = None if sky is None else float(sky.dec.deg)
    values["simbad_object_type"] = None if catalog is None else catalog.object_type
    for column, name, unit in _TARGET_CATALOG_ANGLES:
        angle = None if catalog is None else getattr(catalog, name)
        values[column] = None if angle is None else float(angle.to_value(unit))
    return values


def _target_payload(row: Any) -> dict[str, Any]:
    """Build the dictionary a `Target` validates from, without its children.

    Parameters
    ----------
    row : `sqlite3.Row`
        The stored row.

    Returns
    -------
    payload : `dict` [`str`, `Any`]
        The field values. ``catalog`` is `None` when no catalog value is
        stored.
    """
    from astrometricslib.models.target import Target

    payload = _payload(row, _TARGET_COLUMNS, Target)
    if row["ra_deg"] is not None and row["dec_deg"] is not None:
        payload["sky"] = SkyCoord(row["ra_deg"], row["dec_deg"], unit=u.deg, frame="icrs")
    catalog = {
        name: None if row[column] is None else Angle(row[column], unit)
        for column, name, unit in _TARGET_CATALOG_ANGLES
    }
    catalog["object_type"] = row["simbad_object_type"]
    if any(value is not None for value in catalog.values()):
        payload["catalog"] = catalog
    return payload


def _baseline_of(target: Any, target_key: int, revision: int) -> TargetBaseline:
    """Work out a target's baseline from its current values.

    Parameters
    ----------
    target : `Target`
        The target, as just read or saved.
    target_key : `int`
        Its row key.
    revision : `int`
        Its stored revision.

    Returns
    -------
    baseline : `TargetBaseline`
        The baseline.
    """
    frames = _unique_frames(target)
    stacks = _unique_stacks(target)
    return TargetBaseline(
        target_key=target_key,
        revision=revision,
        target=_target_values(target),
        frames={frame.path: _frame_values(frame) for frame in frames},
        frame_order=[frame.path for frame in frames],
        stacks={_stack_key(stack): _stack_values(stack) for stack in stacks},
        stack_order=[_stack_key(stack) for stack in stacks],
    )


@dataclass(frozen=True)
class _StackDetectionReader:
    """Reads the stars detected on one stack, for its `detections` table.

    It holds only the database path and the stack's key, so a stack that is
    copied or sent to another process still reads its own rows.

    Attributes
    ----------
    database_path : `str`
        The library database file.
    stack_key : `int`
        The stack's key.
    """

    database_path: str
    stack_key: int

    def __call__(self) -> Any:
        """Read the stack's detection rows as a table.

        Returns
        -------
        detections : `astropy.table.QTable`
            One row per star in star id order, with the columns of
            `STACK_DETECTION_COLUMNS`.
        """
        from astrometricslib.models.target import _detection_table

        connection = open_library_database(self.database_path, read_only=True)
        try:
            rows = connection.execute(
                "SELECT o.id AS star_id, d.xcentroid, d.ycentroid, d.flux, d.fwhm FROM stack_detections d "
                "JOIN stellar_objects o USING (star_key) WHERE d.stack_key = ? ORDER BY o.id",
                (self.stack_key,),
            ).fetchall()
        finally:
            connection.close()
        return _detection_table(
            [row["star_id"] for row in rows],
            [row["xcentroid"] for row in rows],
            [row["ycentroid"] for row in rows],
            [row["flux"] for row in rows],
            [row["fwhm"] for row in rows],
        )


def _database_file(connection: sqlite3.Connection) -> str:
    """Give the file an open connection reads.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection to the library database.

    Returns
    -------
    path : `str`
        The main database's file path.
    """
    return str(connection.execute("PRAGMA database_list").fetchone()["file"])


def _missing_detection_readers(
    connection: sqlite3.Connection, target: Any, target_key: int
) -> list[tuple[Any, _StackDetectionReader]]:
    """Give a reader for each saved stack of a target that has none yet.

    A stack made in this session (a new stack, or the entry of a restack)
    has no reader until the target is read again, so the stars astrometry
    detects on it later would look missing. After the save the stack has a
    row, and its reader can be made.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        The connection whose transaction holds the save.
    target : `Target`
        The saved target.
    target_key : `int`
        The target's row key.

    Returns
    -------
    readers : `list` [`tuple`]
        Each stack with no reader and the reader to give it once the save is
        committed.
    """
    stacks = [stack for stack in target.stacks if stack._detection_reader is None]
    if not stacks:
        return []
    keys = {
        (row["configuration_id"], row["filter"]): int(row["stack_key"])
        for row in connection.execute(
            "SELECT stack_key, configuration_id, filter FROM stacks WHERE target_key = ?", (target_key,)
        )
    }
    database_file = _database_file(connection)
    return [
        (stack, _StackDetectionReader(database_file, keys[_stack_key(stack)]))
        for stack in stacks
        if _stack_key(stack) in keys
    ]


def _attach_detection_readers(readers: list[tuple[Any, _StackDetectionReader]]) -> None:
    """Give each stack its reader, dropping any empty table it read before.

    Parameters
    ----------
    readers : `list` [`tuple`]
        From `_missing_detection_readers`.
    """
    for stack, reader in readers:
        stack._detection_reader = reader
        stack._detections = None


class TargetStore:
    """Reads and saves targets, their frames and their stacks.

    Parameters
    ----------
    database_path : `str`
        The library database file.
    """

    def __init__(self, database_path: str) -> None:
        """Remember which database to use.

        Parameters
        ----------
        database_path : `str`
            The library database file.
        """
        self.database_path = database_path

    def _connect(self) -> sqlite3.Connection:
        """Open the database, checked and with foreign keys on.

        Returns
        -------
        connection : `sqlite3.Connection`
            A new connection.
        """
        return open_library_database(self.database_path)

    def _connect_for_read(self) -> sqlite3.Connection:
        """Open the database to read it, taking no library claim.

        Returns
        -------
        connection : `sqlite3.Connection`
            A new connection (read-only while another program holds
            the library).
        """
        return open_library_database(self.database_path, for_read=True)

    def load(self, ids: Sequence[str] | None = None) -> list[Any]:
        """Read targets, each with its frames, stacks and baseline.

        Parameters
        ----------
        ids : `Sequence` [`str`] or `None`, optional
            The ids to read. Every target when `None`.

        Returns
        -------
        targets : `list` [`Target`]
            The targets found, in the order they were first saved.
        """
        if not os.path.exists(self.database_path):
            return []
        connection = self._connect_for_read()
        try:
            return self.load_with(connection, ids)
        finally:
            connection.close()

    @staticmethod
    def load_with(connection: sqlite3.Connection, ids: Sequence[str] | None = None) -> list[Any]:
        """Read targets on an open connection (see `load`).

        Parameters
        ----------
        connection : `sqlite3.Connection`
            An open connection to a version 5 database.
        ids : `Sequence` [`str`] or `None`, optional
            The ids to read. Every target when `None`.

        Returns
        -------
        targets : `list` [`Target`]
            The targets found, in key order.
        """
        from astrometricslib._internal.drivers.stored_quality import fill_stack_noise
        from astrometricslib.models.target import Stack, StackRuns, Target

        if ids is None:
            target_rows = connection.execute("SELECT * FROM targets ORDER BY target_key").fetchall()
        else:
            target_rows = []
            unique_ids = list(dict.fromkeys(ids))
            for start in range(0, len(unique_ids), _IDS_PER_QUERY):
                chunk = unique_ids[start : start + _IDS_PER_QUERY]
                target_rows.extend(
                    connection.execute(
                        f"SELECT * FROM targets WHERE id IN ({','.join('?' * len(chunk))})", chunk
                    ).fetchall()
                )
            target_rows.sort(key=lambda row: row["target_key"])
        if not target_rows:
            return []
        keys = [row["target_key"] for row in target_rows]
        frames_by_target: dict[int, list[Any]] = {key: [] for key in keys}
        stacks_by_target: dict[int, list[Any]] = {key: [] for key in keys}
        if ids is None:
            frame_rows = connection.execute("SELECT * FROM frames ORDER BY target_key, position, frame_key")
            stack_rows = connection.execute("SELECT * FROM stacks ORDER BY target_key, position, stack_key")
            for row in frame_rows:
                if row["target_key"] in frames_by_target:
                    frames_by_target[row["target_key"]].append(row)
            for row in stack_rows:
                if row["target_key"] in stacks_by_target:
                    stacks_by_target[row["target_key"]].append(row)
        else:
            for key in keys:
                frames_by_target[key] = connection.execute(
                    "SELECT * FROM frames WHERE target_key = ? ORDER BY position, frame_key", (key,)
                ).fetchall()
                stacks_by_target[key] = connection.execute(
                    "SELECT * FROM stacks WHERE target_key = ? ORDER BY position, stack_key", (key,)
                ).fetchall()
        targets = []
        database_file = _database_file(connection)
        for row in target_rows:
            key = row["target_key"]
            payload = _target_payload(row)
            payload["frames"] = [_frame_payload(frame_row) for frame_row in frames_by_target[key]]
            payload["stacks"] = [
                _payload(stack_row, _STACK_COLUMNS, Stack) for stack_row in stacks_by_target[key]
            ]
            target = Target.model_validate(payload)
            for frame, frame_row in zip(target.frames, frames_by_target[key], strict=True):
                _fill_private_frame_values(frame, frame_row)
            for stack, stack_row in zip(target.stacks, stacks_by_target[key], strict=True):
                stack._detection_reader = _StackDetectionReader(database_file, int(stack_row["stack_key"]))
                stack._mid_exposure_timestamp = stack_row[_STACK_TIME_COLUMN]
                stack._runs = StackRuns.model_validate(json.loads(stack_row[_STACK_RUNS_COLUMN]))
            fill_stack_noise(connection, target.stacks)
            _set_baseline(target, _baseline_of(target, key, int(row["revision"])))
            targets.append(target)
        return targets

    def signs(self) -> dict[str, tuple[int, str]]:
        """Give each target's revision, which changes with every save of it.

        Returns
        -------
        signs : `dict` [`str`, `tuple` [`int`, `str`]]
            ``(revision, str(revision))`` for each target id, in key order.
        """
        if not os.path.exists(self.database_path):
            return {}
        connection = self._connect_for_read()
        try:
            rows = connection.execute("SELECT id, revision FROM targets ORDER BY target_key").fetchall()
        finally:
            connection.close()
        return {str(row[0]): (int(row[1]), str(row[1])) for row in rows}

    def save(
        self,
        targets: Iterable[Any],
        merge_function: Callable[[Any | None, Any], Any] | None = None,
    ) -> None:
        """Save targets, writing only what changed since each was read.

        All targets are saved in one transaction.

        Parameters
        ----------
        targets : `Iterable` [`Target`]
            The targets to save.
        merge_function : `Callable`, optional
            Combines the stored target (read in the same transaction, or
            `None`) with the given one and returns the target to save, or
            `None` to save nothing for it. Without it the given target is
            saved.
        """
        targets = list(targets)
        if not targets:
            return
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            saved: list[tuple[Any, int, int]] = []
            readers: list[tuple[Any, _StackDetectionReader]] = []
            for target in targets:
                to_save = target
                if merge_function is not None:
                    stored = self.load_with(connection, [target.id])
                    to_save = merge_function(stored[0] if stored else None, target)
                    if to_save is None:
                        continue
                target_key, revision = self.write_with(connection, to_save)
                saved.append((to_save, target_key, revision))
                readers.extend(_missing_detection_readers(connection, to_save, target_key))
            if saved:
                bump_data_version(connection, TARGETS_KIND)
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
        for target, target_key, revision in saved:
            _set_baseline(target, _baseline_of(target, target_key, revision))
        _attach_detection_readers(readers)

    def replace_all(self, targets: Iterable[Any]) -> None:
        """Make the stored targets exactly the given ones.

        Each given target is saved as `save` does; a stored target not given
        is deleted.

        Parameters
        ----------
        targets : `Iterable` [`Target`]
            Every target the library should hold.
        """
        targets = list(targets)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            saved = [(target, *self.write_with(connection, target)) for target in targets]
            readers = [
                reader
                for target, target_key, _revision in saved
                for reader in _missing_detection_readers(connection, target, target_key)
            ]
            kept = {target.id for target in targets}
            removed = [row[0] for row in connection.execute("SELECT id FROM targets") if row[0] not in kept]
            self._delete_with(connection, removed)
            bump_data_version(connection, TARGETS_KIND)
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
        for target, target_key, revision in saved:
            _set_baseline(target, _baseline_of(target, target_key, revision))
        _attach_detection_readers(readers)

    def delete(self, ids: Sequence[str]) -> None:
        """Delete targets with their frames and stacks.

        Parameters
        ----------
        ids : `Sequence` [`str`]
            The ids to delete. An id with no row is ignored.
        """
        if not ids or not os.path.exists(self.database_path):
            return
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self._delete_with(connection, list(ids))
            bump_data_version(connection, TARGETS_KIND)
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def _delete_with(connection: sqlite3.Connection, ids: list[str]) -> None:
        """Delete targets and their child rows inside an open transaction.

        Parameters
        ----------
        connection : `sqlite3.Connection`
            The connection whose transaction holds the delete.
        ids : `list` [`str`]
            The target ids.
        """
        for target_id in ids:
            row = connection.execute("SELECT target_key FROM targets WHERE id = ?", (target_id,)).fetchone()
            if row is None:
                continue
            connection.execute("DELETE FROM frames WHERE target_key = ?", (row[0],))
            connection.execute("DELETE FROM stacks WHERE target_key = ?", (row[0],))
            connection.execute("DELETE FROM targets WHERE target_key = ?", (row[0],))

    def list_star_results(self, target_id: str) -> TargetStarResults:
        """List what deleting a target with its results takes from the stars.

        Parameters
        ----------
        target_id : `str`
            The target's id.

        Returns
        -------
        results : `TargetStarResults`
            The stars of this target only, and the light curves and spectra
            that were measured on its frames and stacks.
        """
        if not os.path.exists(self.database_path):
            return TargetStarResults()
        connection = self._connect_for_read()
        try:
            row = connection.execute("SELECT target_key FROM targets WHERE id = ?", (target_id,)).fetchone()
            target_key = -1 if row is None else row[0]
            own_stars = _own_stars(connection, target_id)
            curves = connection.execute(
                "SELECT id FROM stellar_objects WHERE star_key IN (SELECT m.star_key "
                "FROM photometry_measurements m JOIN frames f USING (frame_key) WHERE f.target_key = ?) "
                "ORDER BY id",
                (target_key,),
            ).fetchall()
            spectra = connection.execute(
                "SELECT s.id, p.file_path FROM spectra p JOIN stellar_objects s USING (star_key) "
                "JOIN stacks k USING (stack_key) WHERE k.target_key = ? ORDER BY s.id, p.spectrum_key",
                (target_key,),
            ).fetchall()
            others = connection.execute(
                "SELECT p.file_path FROM spectra p JOIN stacks k USING (stack_key) "
                "WHERE k.target_key != ? AND p.file_path IS NOT NULL",
                (target_key,),
            ).fetchall()
        finally:
            connection.close()
        return TargetStarResults(
            star_ids=[star_id for _, star_id in own_stars],
            light_curve_star_ids=[row[0] for row in curves],
            spectra=[(row[0], row[1]) for row in spectra],
            other_spectrum_files=frozenset(row[0] for row in others),
        )

    def delete_with_results(self, target_id: str) -> None:
        """Delete a target's rows with everything measured on it.

        Its frame and stack rows go, and with them the light-curve rows of
        those frames and the spectra and detections of those stacks. A star
        that belongs to no other target goes too. A star of another target
        stays, without this target and without what was measured on it. No
        file is touched.

        Parameters
        ----------
        target_id : `str`
            The target's id. One with no row is ignored.
        """
        if not os.path.exists(self.database_path):
            return
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT target_key FROM targets WHERE id = ?", (target_id,)).fetchone()
            target_key = -1 if row is None else row[0]
            touched = {
                found[0]
                for found in connection.execute(
                    "SELECT star_key FROM star_targets WHERE target_id = ? "
                    "UNION SELECT p.star_key FROM spectra p JOIN stacks k USING (stack_key) "
                    "WHERE k.target_key = ? "
                    "UNION SELECT m.star_key FROM photometry_measurements m JOIN frames f USING (frame_key) "
                    "WHERE f.target_key = ?",
                    (target_id, target_key, target_key),
                )
            }
            own_keys = [(star_key,) for star_key, _ in _own_stars(connection, target_id)]
            connection.execute(
                "DELETE FROM photometry_measurements WHERE frame_key IN "
                "(SELECT frame_key FROM frames WHERE target_key = ?)",
                (target_key,),
            )
            for table in ("spectra", "stack_detections"):
                connection.execute(
                    f"DELETE FROM {table} WHERE stack_key IN "
                    "(SELECT stack_key FROM stacks WHERE target_key = ?)",
                    (target_key,),
                )
            for table in _STAR_CHILD_TABLES:
                connection.executemany(f"DELETE FROM {table} WHERE star_key = ?", own_keys)
            connection.executemany("DELETE FROM stellar_objects WHERE star_key = ?", own_keys)
            for star_key in touched - {key for (key,) in own_keys}:
                _take_star_out_of_target(connection, star_key, target_id)
            self._delete_with(connection, [target_id])
            bump_data_version(connection, TARGETS_KIND)
            if touched:
                bump_data_version(connection, STARS_KIND)
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    @classmethod
    def write_with(cls, connection: sqlite3.Connection, target: Any) -> tuple[int, int]:
        """Write one target inside an open transaction.

        With a baseline whose row still exists, only the changed columns,
        frames and stacks are written. Otherwise the target replaces any
        stored target with its id.

        Parameters
        ----------
        connection : `sqlite3.Connection`
            The connection whose transaction holds the write.
        target : `Target`
            The target.

        Returns
        -------
        written : `tuple` [`int`, `int`]
            The target's row key and its new revision.
        """
        from astrometricslib._internal.drivers.stored_quality import fill_stack_noise

        # A stack that was just made takes the noise numbers its job stored.
        fill_stack_noise(connection, target.stacks)
        baseline = target_baseline(target)
        if baseline is not None:
            row = connection.execute(
                "SELECT revision FROM targets WHERE target_key = ?", (baseline.target_key,)
            ).fetchone()
            if row is not None:
                return cls._write_changes(connection, target, baseline, int(row[0]))
        return cls._write_whole(connection, target)

    @staticmethod
    def _write_whole(connection: sqlite3.Connection, target: Any) -> tuple[int, int]:
        """Replace the stored target, frames and stacks with the given ones.

        Returns
        -------
        written : `tuple` [`int`, `int`]
            The row key and the new revision.
        """
        values = _target_values(target)
        columns = list(_TARGET_WRITE_COLUMNS)
        assignments = ", ".join(f"{column} = excluded.{column}" for column in columns)
        row = connection.execute(
            f"INSERT INTO targets ({', '.join(columns)}, revision, updated_at) "
            f"VALUES ({', '.join('?' * len(columns))}, 1, ?) "
            f"ON CONFLICT(id) DO UPDATE SET {assignments}, revision = targets.revision + 1, "
            "updated_at = excluded.updated_at RETURNING target_key, revision",
            [*(values[column] for column in columns), _now_text()],
        ).fetchone()
        target_key, revision = int(row[0]), int(row[1])
        # A frame or stack that is still there keeps its row key (an upsert on
        # its name), because light-curve points, spectra and detections are
        # tied to those keys and a delete would remove them.
        frames = _unique_frames(target)
        stacks = _unique_stacks(target)
        TargetStore._delete_absent(
            connection, "frames", target_key, ("path",), [(frame.path,) for frame in frames]
        )
        TargetStore._delete_absent(
            connection,
            "stacks",
            target_key,
            ("configuration_id", "filter"),
            [_stack_key(stack) for stack in stacks],
        )
        frame_columns = list(_FRAME_COLUMN_NAMES)
        frame_update = ", ".join(f"{column} = excluded.{column}" for column in (*frame_columns, "position"))
        connection.executemany(
            f"INSERT INTO frames (target_key, position, {', '.join(frame_columns)}) "
            f"VALUES (?, ?, {', '.join('?' * len(frame_columns))}) "
            f"ON CONFLICT(target_key, path) DO UPDATE SET {frame_update}",
            ([target_key, position, *_frame_values(frame).values()] for position, frame in enumerate(frames)),
        )
        stack_columns = list(_STACK_COLUMN_NAMES)
        stack_update = ", ".join(f"{column} = excluded.{column}" for column in (*stack_columns, "position"))
        connection.executemany(
            f"INSERT INTO stacks (target_key, position, {', '.join(stack_columns)}) "
            f"VALUES (?, ?, {', '.join('?' * len(stack_columns))}) "
            f"ON CONFLICT(target_key, configuration_id, filter) DO UPDATE SET {stack_update}",
            ([target_key, position, *_stack_values(stack).values()] for position, stack in enumerate(stacks)),
        )
        return target_key, revision

    @staticmethod
    def _delete_absent(
        connection: sqlite3.Connection,
        table: str,
        target_key: int,
        key_columns: tuple[str, ...],
        keep_keys: Sequence[Any],
    ) -> None:
        """Delete the frames (or stacks) of a target that are not in a list.

        Parameters
        ----------
        connection : `sqlite3.Connection`
            The connection whose transaction holds the write.
        table : `str`
            ``"frames"`` or ``"stacks"``.
        target_key : `int`
            The target's row key.
        key_columns : `tuple` [`str`, ...]
            The columns that name a child within its target.
        keep_keys : `Sequence`
            The key of each child to keep, as a tuple of the key columns'
            values.
        """
        kept = {tuple(key) for key in keep_keys}
        where = " AND ".join(f"{column} = ?" for column in key_columns)
        columns = ", ".join(key_columns)
        stored = connection.execute(
            f"SELECT {columns} FROM {table} WHERE target_key = ?", (target_key,)
        ).fetchall()
        for row in stored:
            if tuple(row) not in kept:
                connection.execute(
                    f"DELETE FROM {table} WHERE target_key = ? AND {where}", [target_key, *row]
                )

    @classmethod
    def _write_changes(
        cls, connection: sqlite3.Connection, target: Any, baseline: TargetBaseline, stored_revision: int
    ) -> tuple[int, int]:
        """Write only what differs from the baseline.

        Parameters
        ----------
        connection : `sqlite3.Connection`
            The connection whose transaction holds the write.
        target : `Target`
            The target.
        baseline : `TargetBaseline`
            What the target held when it was read or last saved.
        stored_revision : `int`
            The revision stored now (another program may have saved since).

        Returns
        -------
        written : `tuple` [`int`, `int`]
            The row key and the new revision.
        """
        target_key = baseline.target_key
        values = _target_values(target)
        changed = [
            column
            for column in _TARGET_WRITE_COLUMNS
            if not _same_value(values[column], baseline.target.get(column))
        ]
        assignments = "".join(f"{column} = ?, " for column in changed)
        connection.execute(
            f"UPDATE targets SET {assignments}revision = revision + 1, updated_at = ? WHERE target_key = ?",
            [*(values[column] for column in changed), _now_text(), target_key],
        )
        cls._write_child_changes(
            connection,
            table="frames",
            key_columns=("path",),
            target_key=target_key,
            items=[(frame.path, _frame_values(frame)) for frame in _unique_frames(target)],
            stored=baseline.frames,
            stored_order=baseline.frame_order,
            column_names=_FRAME_COLUMN_NAMES,
        )
        stored_stacks, stored_stack_order = cls._rename_kept_stacks(connection, target, baseline)
        cls._write_child_changes(
            connection,
            table="stacks",
            key_columns=("configuration_id", "filter"),
            target_key=target_key,
            items=[(_stack_key(stack), _stack_values(stack)) for stack in _unique_stacks(target)],
            stored=stored_stacks,
            stored_order=stored_stack_order,
            column_names=_STACK_COLUMN_NAMES,
        )
        return target_key, stored_revision + 1

    @staticmethod
    def _rename_kept_stacks(
        connection: sqlite3.Connection, target: Any, baseline: TargetBaseline
    ) -> tuple[dict[tuple[str, str], dict[str, Any]], list[tuple[str, str]]]:
        """Give a stack that learned its setup or filter its new key.

        The key of a stack is its setup and filter, so without this step the
        save would delete the stack's row, and with it the spectra and the
        detections made on it, and add a new one. A stack is the same one
        when its file and the job that made it are the same.

        Parameters
        ----------
        connection : `sqlite3.Connection`
            The connection whose transaction holds the write.
        target : `Target`
            The target.
        baseline : `TargetBaseline`
            What the target held when it was read or last saved.

        Returns
        -------
        stacks, order : `dict`, `list`
            The baseline's stacks and their order, under the new keys. The
            baseline itself is not changed, since the save may be undone.
        """
        stacks, order = dict(baseline.stacks), list(baseline.stack_order)
        current = {_stack_key(stack): stack for stack in _unique_stacks(target)}
        for new_key, stack in current.items():
            if new_key in stacks:
                continue
            old_key = next(
                (
                    key
                    for key, values in stacks.items()
                    if key not in current
                    and values["stacked_image"] == stack.stacked_image
                    and values["job_id"] == (stack.job_id or "")
                ),
                None,
            )
            if old_key is None:
                continue
            renamed = connection.execute(
                "UPDATE OR IGNORE stacks SET configuration_id = ?, filter = ? "
                "WHERE target_key = ? AND configuration_id = ? AND filter = ?",
                (*new_key, baseline.target_key, *old_key),
            )
            if renamed.rowcount == 1:
                stacks[new_key] = {
                    **stacks.pop(old_key),
                    "configuration_id": new_key[0],
                    "filter": new_key[1],
                }
                order[order.index(old_key)] = new_key
        return stacks, order

    @staticmethod
    def _write_child_changes(
        connection: sqlite3.Connection,
        *,
        table: str,
        key_columns: tuple[str, ...],
        target_key: int,
        items: list[tuple[Any, dict[str, Any]]],
        stored: dict[Any, dict[str, Any]],
        stored_order: list[Any],
        column_names: tuple[str, ...],
    ) -> None:
        """Write the changed, added and removed frames (or stacks) of a target.

        A child row that another program changed is left alone unless this
        target changed the same column. One that another program added is
        kept. One this target removed (it was in the baseline and is not in
        the list now) is deleted.

        Parameters
        ----------
        connection : `sqlite3.Connection`
            The connection whose transaction holds the write.
        table : `str`
            ``"frames"`` or ``"stacks"``.
        key_columns : `tuple` [`str`, ...]
            The columns that name a child within its target.
        target_key : `int`
            The target's row key.
        items : `list` [`tuple`]
            (key, column values) of each child now, in order.
        stored : `dict`
            The baseline column values, by key.
        stored_order : `list`
            The baseline keys, in order.
        column_names : `tuple` [`str`, ...]
            Every column of a child row (the key columns included).
        """

        def key_values(key: Any) -> list[Any]:
            """Give the key's column values.

            Returns
            -------
            values : `list`
                One value per key column.
            """
            return [key] if len(key_columns) == 1 else list(key)

        where = " AND ".join(f"{column} = ?" for column in key_columns)
        current_keys = [key for key, _ in items]
        current_set = set(current_keys)
        for key in stored_order:
            if key not in current_set:
                connection.execute(
                    f"DELETE FROM {table} WHERE target_key = ? AND {where}", [target_key, *key_values(key)]
                )
        kept_now = [key for key in current_keys if key in stored]
        kept_before = [key for key in stored_order if key in current_set]
        reorder = kept_now != kept_before
        next_position = connection.execute(
            f"SELECT COALESCE(MAX(position), -1) + 1 FROM {table} WHERE target_key = ?", (target_key,)
        ).fetchone()[0]
        for index, (key, values) in enumerate(items):
            before = stored.get(key)
            if before is None:
                position = index if reorder else next_position
                next_position += 1
                columns = list(column_names)
                update = ", ".join(f"{column} = excluded.{column}" for column in (*columns, "position"))
                connection.execute(
                    f"INSERT INTO {table} (target_key, position, {', '.join(columns)}) "
                    f"VALUES (?, ?, {', '.join('?' * len(columns))}) "
                    f"ON CONFLICT(target_key, {', '.join(key_columns)}) DO UPDATE SET {update}",
                    [target_key, position, *(values[column.strip('"')] for column in columns)],
                )
                continue
            changed = [
                column
                for column in column_names
                if not _same_value(values[column.strip('"')], before.get(column.strip('"')))
            ]
            if reorder:
                changed_sql = "".join(f"{column} = ?, " for column in changed) + "position = ?"
                parameters = [*(values[column.strip('"')] for column in changed), index]
            elif changed:
                changed_sql = ", ".join(f"{column} = ?" for column in changed)
                parameters = [values[column.strip('"')] for column in changed]
            else:
                continue
            # The key is looked up by its baseline value: a changed key column
            # is a rename of this child.
            connection.execute(
                f"UPDATE {table} SET {changed_sql} WHERE target_key = ? AND {where}",
                [*parameters, target_key, *key_values(key)],
            )


# ---------------------------------------------------------------------------
# Stars: the stored record
# ---------------------------------------------------------------------------

_IDS_PER_QUERY = 900
"""How many ids one ``IN (...)`` query carries (below SQLite's limit)."""

STAR_RECORD_COLUMNS = ("id", "name", "ra", "dec", "magnitude", "target_id")
"""The columns of the star table that are read together with the stored
record."""


def split_target_ids(joined_target_ids: Any) -> list[str]:
    """Split the stored, comma-joined target ids back into a list.

    Returns
    -------
    target_ids : `list` [`str`]
        One id per target, empty if the star belongs to none.
    """
    if not joined_target_ids:
        return []
    return [piece.strip() for piece in str(joined_target_ids).split(",") if piece.strip()]


def coerce_float(value: Any) -> float | None:
    """Try to convert a value into a floating-point number.

    Returns
    -------
    coerced : `float` or `None`
        The number, or `None` if it could not be converted.
    """
    if value in ("", None):
        return None
    try:
        return float(value)
    except ValueError, TypeError:
        return None


# ---------------------------------------------------------------------------
# Where a star's measurements belong: frames and stacks
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StackReference:
    """Names one stack of one target.

    Attributes
    ----------
    target_id : `str`
        The target's id.
    configuration_id : `str` or `None`
        The stack's observatory configuration, or `None` when it names none.
    filter : `str` or `None`
        The stack's filter, or `None` when it names none.
    """

    target_id: str
    configuration_id: str | None
    filter: str | None


# ---------------------------------------------------------------------------
# The stored star record
# ---------------------------------------------------------------------------


class _StoredStarRecord(AstropyRecord):
    """The parts of a star that its ``data_json`` holds.

    The light curve, the spectra and the detections live in their own tables
    and files; everything else of the star's record is here. The class only
    gives the parts a JSON shape: it is written with ``model_dump`` and read
    back with ``model_validate``.

    Attributes
    ----------
    name : `str`
        The star's name.
    target_ids : `list` [`str`]
        The targets the star was found in.
    sky : `astropy.coordinates.SkyCoord` or `None`
        Where we measured the star, with the time of the measurement.
    sky_err : `astropy.coordinates.Angle` or `None`
        The 1-sigma error of ``sky``.
    sky_job_id : `str`
        The job that measured ``sky``.
    catalog : `CatalogValues` or `None`
        What the catalog says about the star.
    photometry : `PhotometrySummary` or `None`
        What was measured around the light curve. Its ``quality`` is not
        stored: it is worked out from the points.
    session_frame_counts : `dict` [`str`, `int`]
        How many frames each session of the light curve measured.
    variability : `list` [`Variability`]
        The variability results, one per setup and filter.
    light_curve_meta : `dict` [`str`, `Any`]
        The light curve's table metadata (time basis, site, levels).
    """

    name: str = ""
    target_ids: list[str] = Field(default_factory=list)
    sky: SkyCoordField | None = None
    sky_err: AngleField | None = None
    sky_job_id: str = ""
    catalog: CatalogValues | None = None
    photometry: PhotometrySummary | None = None
    session_frame_counts: dict[str, int] = Field(default_factory=dict)
    variability: list[Variability] = Field(default_factory=list)
    light_curve_meta: dict[str, Any] = Field(default_factory=dict)


_LIGHT_CURVE_META_KEYS = ("time_basis", "time_site", "saturation_level_adu", "nonlinear_level_adu")
"""The keys of a light curve's table metadata the library keeps with the star
(the flux unit and magnitude kind are fixed by `build_light_curve`)."""


def _light_curve_meta_of(star: Any) -> dict[str, Any]:
    """Pick the light-curve metadata to store for a star.

    Parameters
    ----------
    star : `StellarObject`
        The star.

    Returns
    -------
    meta : `dict` [`str`, `Any`]
        The metadata of the star's loaded or assigned light curve; else the
        metadata the star was read with (its light curve is not loaded and
        stays as stored); else empty.
    """
    series = star.__dict__.get("light_curve")
    if series is not None:
        return {key: series.meta[key] for key in _LIGHT_CURVE_META_KEYS if key in series.meta}
    loader = (getattr(star, "__pydantic_private__", None) or {}).get("_parts_loader")
    return dict(loader.light_curve_meta) if loader is not None else {}


def _star_data_json(star: Any) -> str:
    """Write the part of a star's record that ``data_json`` holds.

    Parameters
    ----------
    star : `StellarObject`
        The star.

    Returns
    -------
    text : `str`
        The JSON text.
    """
    record = _StoredStarRecord(
        name=star.name,
        target_ids=list(star.target_ids),
        sky=star.sky,
        sky_err=star.sky_err,
        sky_job_id=star.sky_job_id,
        catalog=star.catalog,
        photometry=star.photometry,
        session_frame_counts={} if star.photometry is None else star.photometry._session_frame_counts,
        variability=list(star.variability),
        light_curve_meta=_light_curve_meta_of(star),
    )
    return safe_json_dumps(record.model_dump(mode="json", exclude={"photometry": {"quality"}}))


def _is_variable(star: Any) -> bool:
    """Tell whether our photometry found the star's brightness changing.

    Parameters
    ----------
    star : `StellarObject`
        The star.

    Returns
    -------
    variable : `bool`
        `True` when the period search or the dip search of any of the star's
        light curves gave the verdict "detected" or "possible". The
        catalogs' own word about the star is not used.
    """
    for found in star.variability:
        for search in (found.periodogram, found.transit_candidate):
            if search is not None and search.verdict in _PERIOD_OR_DIP_FOUND:
                return True
    return False


def _star_columns(star: Any) -> dict[str, Any]:
    """Give the query columns that a star's own record fills.

    The flags (``has_spectra``, ``has_photometry``), the light-curve count
    and the spectral type depend on the rows of the star's light curve and
    spectra, so `_refresh_star_columns` sets them after those are written.

    Parameters
    ----------
    star : `StellarObject`
        The star.

    Returns
    -------
    columns : `dict` [`str`, `Any`]
        ``id``, ``target_id`` (joined), ``name``, ``ra`` and ``dec`` (our
        measured position, ICRS degrees), ``magnitude`` (the catalog's),
        ``variable`` and ``data_json``.
    """
    sky = star.sky
    icrs = None if sky is None else sky.icrs
    magnitude = None if star.catalog is None else star.catalog.mag
    return {
        "id": star.id,
        "target_id": ",".join(star.target_ids) if star.target_ids else None,
        "name": star.name,
        "ra": None if icrs is None else float(icrs.ra.deg),
        "dec": None if icrs is None else float(icrs.dec.deg),
        "magnitude": coerce_float(magnitude),
        "variable": int(_is_variable(star)),
        "data_json": _star_data_json(star),
    }


def _refresh_star_features(connection: sqlite3.Connection, star_key: int) -> None:
    """Make a star's ``star_features`` rows the lines its best spectrum shows.

    The rows are the lines of the star's best spectrum (the highest
    signal-to-noise ratio; see `_BEST_SPECTRUM_ORDER`) whose verdict is
    ``detected`` or ``possible`` and whose stored name is in
    `STAR_FEATURE_NAMES`. A star with no spectrum has none.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        The connection whose transaction holds the write.
    star_key : `int`
        The star's row key.
    """
    best = connection.execute(
        f"SELECT result_json FROM spectra WHERE star_key = ? {_BEST_SPECTRUM_ORDER}", (star_key,)
    ).fetchone()
    found: dict[str, str] = {}
    if best is not None:
        try:
            columns = json.loads(best[0])["features"]["columns"]
            names, verdicts = columns["name"], columns["verdict"]
        except ValueError, KeyError, TypeError:
            names, verdicts = [], []
        for name, verdict in zip(names, verdicts, strict=False):
            short = STAR_FEATURE_NAMES.get(name)
            if short is not None and verdict in _FEATURE_FOUND_VERDICTS and found.get(short) != "detected":
                found[short] = verdict
    stored = {
        row[0]: row[1]
        for row in connection.execute(
            "SELECT feature, verdict FROM star_features WHERE star_key = ?", (star_key,)
        )
    }
    if stored == found:
        return
    connection.execute("DELETE FROM star_features WHERE star_key = ?", (star_key,))
    connection.executemany(
        "INSERT INTO star_features (star_key, feature, verdict) VALUES (?, ?, ?)",
        [(star_key, feature, verdict) for feature, verdict in found.items()],
    )


def _refresh_star_columns(
    connection: sqlite3.Connection, star_key: int, refresh_features: bool = True
) -> None:
    """Set the columns of a star that its stored rows decide.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        The connection whose transaction holds the write.
    star_key : `int`
        The star's row key.
    refresh_features : `bool`, optional
        Whether to rebuild the star's ``star_features`` rows too. A write
        that changes no spectrum passes `False`.

    Notes
    -----
    ``has_photometry`` and ``light_curve_points`` come from the star's
    measurement rows, ``has_spectra`` from its spectrum rows, and
    ``spectral_type`` and ``emission`` from the spectrum with the highest
    signal-to-noise ratio (the one `StellarObject.spectrum` gives); a
    spectrum with no ratio ranks last, and the oldest of equals wins. The
    star's ``star_features`` rows are the lines that spectrum shows
    (`_refresh_star_features`).
    """
    connection.execute(
        "UPDATE stellar_objects SET "
        "light_curve_points = (SELECT COUNT(*) FROM photometry_measurements WHERE star_key = ?), "
        "has_photometry = EXISTS (SELECT 1 FROM photometry_measurements WHERE star_key = ?), "
        "has_spectra = EXISTS (SELECT 1 FROM spectra WHERE star_key = ?), "
        f"spectral_type = COALESCE({best_spectrum_value_sql('?', 'self_determined_spectral_type')}, ''), "
        f"emission = COALESCE({best_spectrum_value_sql('?', _EMISSION_EXPRESSION)}, 0) "
        "WHERE star_key = ?",
        (star_key,) * 6,
    )
    if refresh_features:
        _refresh_star_features(connection, star_key)


_STAR_CHILD_TABLES = (
    "photometry_measurements",
    "spectra",
    "stack_detections",
    "star_targets",
    "star_features",
)
"""The tables whose rows belong to one star."""


def _own_stars(connection: sqlite3.Connection, target_id: str) -> list[tuple[int, str]]:
    """List the stars that belong to one target and to no other.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection.
    target_id : `str`
        The target's id.

    Returns
    -------
    stars : `list` [`tuple` [`int`, `str`]]
        Each star's row key and id, in id order.
    """
    return [
        (int(row[0]), str(row[1]))
        for row in connection.execute(
            "SELECT s.star_key, s.id FROM star_targets t JOIN stellar_objects s USING (star_key) "
            "WHERE t.target_id = ? AND NOT EXISTS "
            "(SELECT 1 FROM star_targets o WHERE o.star_key = t.star_key AND o.target_id != t.target_id) "
            "ORDER BY s.id",
            (target_id,),
        )
    ]


def _take_star_out_of_target(connection: sqlite3.Connection, star_key: int, target_id: str) -> None:
    """Make a star that stays forget a target that is being deleted.

    The rows measured on the target must be gone already. A star left with no
    light curve also loses what was worked out from it (the photometry
    summary and the variability results).

    Parameters
    ----------
    connection : `sqlite3.Connection`
        The connection whose transaction holds the write.
    star_key : `int`
        The star's row key.
    target_id : `str`
        The target that goes.
    """
    record = json.loads(
        connection.execute(
            "SELECT data_json FROM stellar_objects WHERE star_key = ?", (star_key,)
        ).fetchone()[0]
    )
    kept_ids = [kept for kept in record.get("target_ids") or [] if kept != target_id]
    record["target_ids"] = kept_ids
    has_light_curve = connection.execute(
        "SELECT 1 FROM photometry_measurements WHERE star_key = ? LIMIT 1", (star_key,)
    ).fetchone()
    if has_light_curve is None:
        record.update({"photometry": None, "variability": [], "light_curve_meta": {}})
        connection.execute("UPDATE stellar_objects SET variable = 0 WHERE star_key = ?", (star_key,))
    connection.execute(
        "UPDATE stellar_objects SET target_id = ?, data_json = ? WHERE star_key = ?",
        (",".join(kept_ids) or None, safe_json_dumps(record), star_key),
    )
    connection.execute("DELETE FROM star_targets WHERE star_key = ? AND target_id = ?", (star_key, target_id))
    _refresh_star_columns(connection, star_key)


# ---------------------------------------------------------------------------
# The light curve: one row per star and frame
# ---------------------------------------------------------------------------

_MEASUREMENT_VALUE_COLUMNS = (
    "time_bjd_tdb",
    "flux",
    "flux_normalized",
    "flux_detrended",
    "airmass",
    "magnitude",
    "magnitude_error",
    "is_saturated",
    "flux_error",
    "flux_normalized_error",
    "flux_detrended_error",
    "exposure_s",
    "session_id",
    "configuration_id",
    "filter",
    "channel",
    "job_id",
    "nonlinear",
)
"""The ``photometry_measurements`` columns after ``frame_key``, in the order a
row is written."""

_FLOAT_COLUMN_OF = (
    ("flux", "flux", u.adu / u.s),
    ("flux_normalized", "normalized_flux", u.dimensionless_unscaled),
    ("flux_detrended", "detrended_flux", u.dimensionless_unscaled),
    ("airmass", "airmass", u.dimensionless_unscaled),
    ("magnitude", "mag", u.mag),
    ("magnitude_error", "mag_err", u.mag),
    ("flux_error", "flux_err", u.adu / u.s),
    ("flux_normalized_error", "normalized_flux_err", u.dimensionless_unscaled),
    ("flux_detrended_error", "detrended_flux_err", u.dimensionless_unscaled),
    ("exposure_s", "exposure", u.s),
)
"""Each measurement column that holds a number: (database column, light-curve
column, the unit the light curve states for it)."""

_TEXT_COLUMN_OF = (
    ("session_id", "session_id"),
    ("configuration_id", "configuration_id"),
    ("filter", "filter"),
    ("channel", "channel"),
    ("job_id", "job_id"),
)
"""Each measurement column that holds text: (database column, light-curve
column)."""


def _numbers(values: Any, unit: u.UnitBase) -> list[float | None]:
    """Turn a column of numbers into plain floats, with `None` for a gap.

    Parameters
    ----------
    values : `astropy.units.Quantity` or `~collections.abc.Sequence`
        The column. A Quantity is converted to ``unit``; a plain sequence is
        taken to be in ``unit`` already.
    unit : `astropy.units.UnitBase`
        The unit the light curve states for the column.

    Returns
    -------
    numbers : `list` [`float` or `None`]
        One entry per row; `None` for a masked or non-finite value.
    """
    if isinstance(values, u.Quantity):
        values = values.to_value(unit)
    array = np.ma.filled(np.ma.asarray(values, dtype=float), np.nan)
    return [None if not math.isfinite(value) else float(value) for value in array.tolist()]


def _texts(values: Any, count: int) -> list[str | None]:
    """Turn a column of text into a list, with `None` for an empty entry.

    Parameters
    ----------
    values : `~collections.abc.Sequence` or `None`
        The column, or `None` when the table has none.
    count : `int`
        The number of rows.

    Returns
    -------
    texts : `list` [`str` or `None`]
        One entry per row.
    """
    if values is None:
        return [None] * count
    return [None if value is None or str(value) == "" else str(value) for value in values]


def _plain_light_curve_columns(source: Any) -> dict[str, Any]:
    """Read a light-curve table (or a mapping of columns) as plain columns.

    Parameters
    ----------
    source : `astropy.timeseries.TimeSeries` or `~collections.abc.Mapping`
        A light curve, or a mapping from the names in
        `astrometricslib.models.light_curve.LIGHT_CURVE_COLUMNS` to columns.
        ``time`` is a `~astropy.time.Time` or BJD_TDB days; a quantity is a
        `~astropy.units.Quantity` or a plain number in the stated unit. A
        missing ``mag`` and ``mag_err`` are worked out from the flux.

    Returns
    -------
    columns : `dict` [`str`, `Any`]
        Keyed by ``photometry_measurements`` column (and ``frame_path`` and
        ``target_id``): numbers as lists of `float` or `None`, flags as
        lists of `bool` or `None`, text as lists of `str` or `None`.

    Raises
    ------
    StorageError
        If a required column is missing, or the columns differ in length.
    """
    names = set(source.colnames) if hasattr(source, "colnames") else set(source)
    for required in ("time", "flux", "frame_path"):
        if required not in names:
            raise StorageError(
                f"Cannot write a light curve without its {required!r} column.", details={"column": required}
            )
    time = source["time"]
    jd = time.tdb.jd if isinstance(time, Time) else np.asarray(time, dtype=float)
    count = len(jd)
    columns: dict[str, Any] = {"time_bjd_tdb": [None if not math.isfinite(v) else float(v) for v in jd]}
    for database_column, light_curve_column, unit in _FLOAT_COLUMN_OF:
        if light_curve_column in names:
            columns[database_column] = _numbers(source[light_curve_column], unit)
    if "mag" not in names or "mag_err" not in names:
        from astrometricslib.models.light_curve import _instrumental_magnitudes

        flux_values = np.array([np.nan if v is None else v for v in columns["flux"]], dtype=float)
        error_values = np.array(
            [np.nan if v is None else v for v in columns.get("flux_error", [None] * count)], dtype=float
        )
        magnitude, magnitude_error = _instrumental_magnitudes(flux_values, error_values)
        columns.setdefault("magnitude", _numbers(magnitude, u.mag))
        columns.setdefault("magnitude_error", _numbers(magnitude_error, u.mag))
    for database_column, _, _ in _FLOAT_COLUMN_OF:
        columns.setdefault(database_column, [None] * count)
    saturated = source["saturated"] if "saturated" in names else np.zeros(count, dtype=bool)
    columns["is_saturated"] = [bool(value) for value in np.ma.filled(np.ma.asarray(saturated), False)]
    if "nonlinear" in names:
        masked = np.ma.asarray(source["nonlinear"])
        mask = np.ma.getmaskarray(masked)
        columns["nonlinear"] = [
            None if is_masked else bool(value) for value, is_masked in zip(masked.data, mask, strict=True)
        ]
    else:
        columns["nonlinear"] = [None] * count
    for database_column, light_curve_column in _TEXT_COLUMN_OF:
        columns[database_column] = _texts(
            source[light_curve_column] if light_curve_column in names else None, count
        )
    columns["frame_path"] = _texts(source["frame_path"], count)
    columns["target_id"] = _texts(source["target_id"] if "target_id" in names else None, count)
    for name, values in columns.items():
        if len(values) != count:
            raise StorageError(
                f"The light-curve column {name!r} has {len(values)} entries for {count} rows.",
                details={"column": name},
            )
    return columns


def _resolve_frames(
    connection: sqlite3.Connection,
    star_target_ids: Sequence[str],
    pairs: Iterable[tuple[str | None, str | None]],
) -> dict[tuple[str | None, str | None], tuple[int, float | None, str | None, str | None]]:
    """Find the frame row of each (target, path) pair a light curve names.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection.
    star_target_ids : `~collections.abc.Sequence` [`str`]
        The star's targets. They pick the frame when a pair names no target
        and the path is held by several.
    pairs : `~collections.abc.Iterable` [`tuple`]
        Distinct ``(target_id, frame_path)`` pairs; either may be `None`.

    Returns
    -------
    frames : `dict`
        For each pair the library holds a frame for: ``(frame_key, exposure
        in seconds, filter, configuration id)``.

    Raises
    ------
    StorageError
        If a path is held by several targets and neither the pair nor the
        star's targets pick one.
    """
    by_target: dict[str | None, set[str]] = {}
    for target_id, path in pairs:
        if path is not None:
            by_target.setdefault(target_id, set()).add(path)
    found: dict[tuple[str | None, str | None], tuple[int, float | None, str | None, str | None]] = {}
    for target_id, paths in by_target.items():
        select = (
            "SELECT t.id, f.path, f.frame_key, f.exposure_s, f.filter, f.configuration_id FROM frames f "
            "JOIN targets t USING (target_key) WHERE f.path IN (SELECT value FROM json_each(?))"
        )
        parameters: list[Any] = [json.dumps(sorted(paths))]
        if target_id is not None:
            select += " AND t.id = ?"
            parameters.append(target_id)
        rows_by_path: dict[str, list[Any]] = {}
        for row in connection.execute(select, parameters):
            rows_by_path.setdefault(row[1], []).append(row)
        for path, rows in rows_by_path.items():
            if len(rows) > 1:
                own = [row for row in rows if row[0] in star_target_ids]
                rows = own if len(own) == 1 else rows
            if len(rows) > 1:
                raise StorageError(
                    f"The frame {path!r} belongs to several targets; name the target.",
                    details={"frame_path": path},
                )
            found[target_id, path] = (int(rows[0][2]), rows[0][3], rows[0][4], rows[0][5])
    return found


def _upsert_light_curve_rows(
    connection: sqlite3.Connection,
    star_id: str,
    star_key: int,
    star_target_ids: Sequence[str],
    columns: dict[str, Any],
) -> None:
    """Write light-curve rows, one per frame, changed rows only.

    A row of a frame that already has one replaces it; the rows of other
    frames stay. An exposure, setup or filter the table leaves empty is taken
    from the frame's record.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        The connection whose transaction holds the write.
    star_id : `str`
        The star's id, for messages.
    star_key : `int`
        The star's row key.
    star_target_ids : `~collections.abc.Sequence` [`str`]
        The star's targets.
    columns : `dict` [`str`, `Any`]
        The rows as plain columns (see `_plain_light_curve_columns`).

    Raises
    ------
    StorageError
        If a row has no time, a row names no frame of the library, or two
        rows name one frame.
    """
    count = len(columns["time_bjd_tdb"])
    if count == 0:
        return
    pairs = set(zip(columns["target_id"], columns["frame_path"], strict=True))
    frames = _resolve_frames(connection, star_target_ids, pairs)
    stored_by_frame = {
        row[0]: tuple(row)
        for row in connection.execute(
            f"SELECT frame_key, {', '.join(_MEASUREMENT_VALUE_COLUMNS)} FROM photometry_measurements "
            "WHERE star_key = ?",
            (star_key,),
        )
    }
    rows_to_write: list[tuple[Any, ...]] = []
    seen: set[int] = set()
    unresolved = 0
    for index in range(count):
        if columns["time_bjd_tdb"][index] is None:
            raise StorageError(
                f"Cannot save the light curve of star {star_id!r}: row {index} has no time.",
                details={"star_id": star_id, "row": index},
            )
        frame = frames.get((columns["target_id"][index], columns["frame_path"][index]))
        if frame is None:
            unresolved += 1
            continue
        frame_key, frame_exposure, frame_filter, frame_configuration = frame
        if frame_key in seen:
            raise StorageError(
                f"Cannot save the light curve of star {star_id!r}: two rows are on one frame (frame key "
                f"{frame_key}).",
                details={"star_id": star_id, "frame_key": frame_key},
            )
        seen.add(frame_key)
        values = {name: columns[name][index] for name in _MEASUREMENT_VALUE_COLUMNS}
        if values["exposure_s"] is None:
            values["exposure_s"] = frame_exposure
        if values["filter"] is None:
            values["filter"] = frame_filter
        if values["configuration_id"] is None:
            values["configuration_id"] = frame_configuration
        for flag in ("is_saturated", "nonlinear"):
            values[flag] = None if values[flag] is None else int(values[flag])
        row = (frame_key, *(values[name] for name in _MEASUREMENT_VALUE_COLUMNS))
        if stored_by_frame.get(frame_key) != row:
            rows_to_write.append(row)
    if unresolved:
        raise StorageError(
            f"Cannot save the light curve of star {star_id!r}: {unresolved} of {count} rows have no frame "
            "of the library. Name each frame with its frame_path (and target_id).",
            details={"star_id": star_id, "rows_without_frame": unresolved},
        )
    all_columns = ["frame_key", *_MEASUREMENT_VALUE_COLUMNS]
    update = ", ".join(f"{column} = excluded.{column}" for column in all_columns[1:])
    connection.executemany(
        f"INSERT INTO photometry_measurements (star_key, {', '.join(all_columns)}) "
        f"VALUES (?, {', '.join('?' * len(all_columns))}) "
        f"ON CONFLICT(star_key, frame_key) DO UPDATE SET {update}",
        ((star_key, *row) for row in rows_to_write),
    )


# ---------------------------------------------------------------------------
# Spectra: one row and one FITS file per star and stack
# ---------------------------------------------------------------------------

SPECTRUM_FILE_SCHEMA = 2
"""The ``SCHEMA`` card of a spectrum file. Version 2 holds the columns of
`_SPECTRUM_BASE_COLUMNS` and any extra arrays."""

_SPECTRUM_EXTENSION = "SPECTRUM"
"""The name of the FITS table that holds the arrays."""

_SPECTRUM_BASE_COLUMNS = ("WAVELENGTH", "FLUX", "FLUX_ERR", "MASK")
"""The FITS columns every spectrum file can hold: the air wavelengths in
Angstroms, the relative brightness, its 1-sigma error bar (absent when the
spectrum has none) and the mask (1.0 where a sample is not to be used). Any
other column is an extra array along the trail and goes to and from
``data.meta["extra_arrays"]``."""


def _slug(text: str) -> str:
    """Make a short file-name-safe text from a star id.

    Returns
    -------
    slug : `str`
        Letters, digits, dots, dashes and underscores only, at most 60.
    """
    return (re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("._") or "star")[:60]


def _target_folder(target_id: str | None) -> str:
    """Name the target's folder under ``lights`` safely.

    Returns
    -------
    folder : `str`
        The id with path separators replaced, or ``"_no_target"``.
    """
    if not target_id:
        return "_no_target"
    return target_id.replace("/", "_").replace("\\", "_").strip() or "_no_target"


def spectrum_relative_path(star_id: str, target_id: str | None, digest: str) -> str:
    """Give a spectrum file's path relative to the stacks folder.

    Returns
    -------
    relative_path : `str`
        ``lights/<target>/spectra/<star>__<hash12>.fits``.
    """
    return "/".join(("lights", _target_folder(target_id), "spectra", f"{_slug(star_id)}__{digest[:12]}.fits"))


def resolve_spectrum_path(relative_path: str, stacks_path: str) -> str:
    """Give the full path of a spectrum file.

    Parameters
    ----------
    relative_path : `str`
        The ``file_path`` of a ``spectra`` row.
    stacks_path : `str`
        The library's stacks folder.

    Returns
    -------
    path : `str`
        The file's path on this computer.
    """
    return os.path.join(stacks_path, *relative_path.split("/"))


def _ascii_card(text: str) -> str:
    """Make text safe for a FITS header card (ASCII only).

    Returns
    -------
    card : `str`
        The text, with other characters written as escapes.
    """
    return text.encode("ascii", "backslashreplace").decode("ascii")


def write_spectrum_file(
    path: str,
    arrays: dict[str, list[float]],
    empty_columns: Sequence[str],
    *,
    star_id: str,
    target_id: str | None,
    configuration_id: str | None,
    job_id: str | None,
) -> str:
    """Write a spectrum FITS file safely and give its SHA-256.

    The file is written to a temporary name, flushed to disk and then
    renamed, so a reader never sees half a file.

    Parameters
    ----------
    path : `str`
        Where the file goes. Its folder is created.
    arrays : `dict` [`str`, `list` [`float`]]
        The columns (FITS name -> values), all the same length.
    empty_columns : `Sequence` [`str`]
        Present-but-empty arrays, listed in the ``EMPTYCOL`` card.
    star_id, target_id, configuration_id, job_id : `str` or `None`
        Written into the primary header.

    Returns
    -------
    sha256 : `str`
        The hash of the written file.
    """
    from astrometricslib._internal.drivers.fits_access import write_table_file

    library_files.make_folder(os.path.dirname(path), exist_ok=True)
    header = {
        "STARID": _ascii_card(star_id),
        "TARGET": _ascii_card(target_id or ""),
        "CONFID": _ascii_card(configuration_id or ""),
        "JOBID": _ascii_card(job_id or ""),
        "DATE": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S"),
        "SCHEMA": SPECTRUM_FILE_SCHEMA,
        "EMPTYCOL": ",".join(empty_columns),
    }
    temporary = f"{path}.tmp{os.getpid()}"
    try:
        with library_files.open_for_writing(temporary, "wb") as handle:
            write_table_file(
                handle,
                {name: np.asarray(values, dtype=np.float64) for name, values in arrays.items()},
                header,
                _SPECTRUM_EXTENSION,
            )
            handle.flush()
            os.fsync(handle.fileno())
        library_files.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            library_files.delete_file(temporary)
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def _write_spectrum_arrays(
    path: str, spectrum: Any, star_id: str, target_id: str, configuration_id: str, job_id: str
) -> tuple[str, int]:
    """Write one spectrum's arrays to its FITS file.

    Parameters
    ----------
    path : `str`
        Where the file goes.
    spectrum : `StellarSpectrum`
        The spectrum.
    star_id, target_id, configuration_id, job_id : `str`
        Written into the file's header.

    Returns
    -------
    sha256, point_count : `str`, `int`
        The hash of the written file and the number of samples.

    Raises
    ------
    InvalidArgumentError
        If an extra array has the name of a base column.
    """
    from astrometricslib.models.stellar_spectrum import EXTRA_ARRAYS_KEY

    data = spectrum.data
    arrays: dict[str, Any] = {"WAVELENGTH": data.spectral_axis.to_value(u.AA), "FLUX": data.flux.value}
    if data.uncertainty is not None:
        arrays["FLUX_ERR"] = np.asarray(data.uncertainty.array, dtype=float)
    arrays["MASK"] = (
        np.zeros(len(arrays["WAVELENGTH"]))
        if data.mask is None
        else np.asarray(data.mask, dtype=bool).astype(float)
    )
    for name, values in (data.meta.get(EXTRA_ARRAYS_KEY) or {}).items():
        if name.upper() in _SPECTRUM_BASE_COLUMNS:
            raise InvalidArgumentError(f"The extra spectrum array {name!r} has the name of a base column.")
        arrays[name.upper()] = np.asarray(values, dtype=float)
    sha256 = write_spectrum_file(
        path,
        {name: list(values) for name, values in arrays.items()},
        [],
        star_id=star_id,
        target_id=target_id,
        configuration_id=configuration_id,
        job_id=job_id,
    )
    return sha256, len(arrays["WAVELENGTH"])


def _read_spectrum_data(path: str, data_meta: dict[str, Any]) -> Any:
    """Read a spectrum's arrays from its FITS file as a specutils spectrum.

    Parameters
    ----------
    path : `str`
        The file.
    data_meta : `dict`
        The spectrum's metadata as stored (without the extra arrays).

    Returns
    -------
    spectrum : `specutils.Spectrum`
        The spectrum, with the extra arrays back in ``meta["extra_arrays"]``.
        A missing or damaged file raises one of `FITS_READ_ERRORS`.
    """
    from astrometricslib._internal.drivers.fits_access import read_table_file
    from astrometricslib.models.stellar_spectrum import EXTRA_ARRAYS_KEY, build_spectrum_data

    _, columns = read_table_file(path, _SPECTRUM_EXTENSION)
    meta = dict(data_meta)
    extras = {
        name: np.asarray(values) for name, values in columns.items() if name not in _SPECTRUM_BASE_COLUMNS
    }
    if extras:
        meta[EXTRA_ARRAYS_KEY] = extras
    mask = np.asarray(columns["MASK"]).astype(bool) if "MASK" in columns else None
    flux_error = np.asarray(columns["FLUX_ERR"]) if "FLUX_ERR" in columns else None
    return build_spectrum_data(
        np.asarray(columns["WAVELENGTH"]), np.asarray(columns["FLUX"]), flux_error, meta, mask=mask
    )


def _spectrum_digest(star_id: str, stack_key: int, spectrum: Any) -> str:
    """Hash a spectrum's arrays, to name its file and notice a change.

    Parameters
    ----------
    star_id : `str`
        The star's id.
    stack_key : `int`
        The stack's key (so two stacks never share a file).
    spectrum : `StellarSpectrum`
        The spectrum.

    Returns
    -------
    digest : `str`
        The SHA-256 of the star id, the stack key and every array.
    """
    from astrometricslib.models.stellar_spectrum import EXTRA_ARRAYS_KEY

    data = spectrum.data
    hasher = hashlib.sha256(f"{star_id}\0{stack_key}".encode())
    pieces = [data.spectral_axis.to_value(u.AA), data.flux.value]
    if data.uncertainty is not None:
        pieces.append(np.asarray(data.uncertainty.array, dtype=float))
    if data.mask is not None:
        pieces.append(np.asarray(data.mask, dtype=bool).astype(float))
    for name, values in sorted((data.meta.get(EXTRA_ARRAYS_KEY) or {}).items()):
        hasher.update(name.encode("ascii", "replace"))
        pieces.append(np.asarray(values, dtype=float))
    for piece in pieces:
        hasher.update(np.asarray(piece, dtype=np.float64).tobytes())
    return hasher.hexdigest()


def _spectrum_stack(connection: sqlite3.Connection, star_id: str, spectrum: Any) -> tuple[int, str, str]:
    """Find the stack a spectrum came from.

    The stack is named by the spectrum's target, setup and filter. A
    spectrum that names no setup and no filter belongs to the target's one
    spectral stack.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection.
    star_id : `str`
        The star's id, for messages.
    spectrum : `StellarSpectrum`
        The spectrum.

    Returns
    -------
    stack : `tuple` [`int`, `str`, `str`]
        The stack's key, target id and configuration id.

    Raises
    ------
    StorageError
        If the library holds no such stack, or the spectrum names none and
        the target does not have exactly one spectral stack.
    """
    base = (
        "SELECT s.stack_key, t.id, s.configuration_id, s.filter FROM stacks s "
        "JOIN targets t USING (target_key) WHERE t.id = ? "
    )
    if spectrum.configuration_id or spectrum.filter:
        rows = connection.execute(
            base + "AND s.filter = ? AND s.configuration_id = ?",
            (spectrum.target_id, spectrum.filter, spectrum.configuration_id or ""),
        ).fetchall()
    else:
        from astrometricslib.utilities.frame_identity import filter_is_spectral

        rows = [
            row
            for row in connection.execute(base + "ORDER BY s.position", (spectrum.target_id,))
            if filter_is_spectral(row[3])
        ]
        if len(rows) != 1:
            rows = []
    if not rows:
        raise StorageError(
            f"Cannot save the spectrum of star {star_id!r}: the library has no stack for target "
            f"{spectrum.target_id!r}, setup {spectrum.configuration_id!r} and filter {spectrum.filter!r}.",
            details={
                "star_id": star_id,
                "target_id": spectrum.target_id,
                "configuration_id": spectrum.configuration_id,
                "filter": spectrum.filter,
            },
        )
    return int(rows[0][0]), str(rows[0][1]), str(rows[0][2])


def _spectrum_result_json(spectrum: Any) -> str:
    """Write everything of a spectrum except its arrays as JSON.

    Parameters
    ----------
    spectrum : `StellarSpectrum`
        The spectrum.

    Returns
    -------
    text : `str`
        The classification, features, calibration, extraction and quality
        (with the limit its best match was judged by), the identity fields,
        and the spectrum's metadata (``data_meta``, without its extra
        arrays).
    """
    from astrometricslib.models.stellar_spectrum import EXTRA_ARRAYS_KEY

    record = spectrum.model_dump(mode="json", exclude={"data"})
    record["quality"]["classification_rms_limit"] = spectrum.quality._classification_rms_limit
    record["quality"][SIGNAL_TO_NOISE_SOURCE_KEY] = SIGNAL_TO_NOISE_SOURCE
    record["data_meta"] = {
        key: value for key, value in _plain_meta(spectrum.data.meta).items() if key != EXTRA_ARRAYS_KEY
    }
    return safe_json_dumps(record)


def _plain_meta(meta: Any) -> dict[str, Any]:
    """Make a spectrum's metadata JSON-safe.

    Parameters
    ----------
    meta : `~collections.abc.Mapping`
        The metadata.

    Returns
    -------
    plain : `dict`
        Text, numbers, booleans and `None` kept; anything else written as
        text.
    """
    return {
        str(key): value if isinstance(value, str | bool | int | float | type(None)) else str(value)
        for key, value in dict(meta or {}).items()
    }


class _StarPartsLoader:
    """Reads a star's light curve and spectra the first time they are used.

    The star calls it once (`StellarObject.__getattr__`). It holds only paths
    and keys, so a star that is copied or sent to another process can still
    load its parts.

    Attributes
    ----------
    database_path : `str`
        The library database file.
    stacks_path : `str` or `None`
        The stacks folder, where the spectrum files live.
    star_key : `int`
        The star's key.
    star_id : `str`
        The star's id.
    light_curve_meta : `dict` [`str`, `Any`]
        The light curve's stored table metadata.
    """

    def __init__(
        self,
        database_path: str,
        stacks_path: str | None,
        star_key: int,
        star_id: str,
        light_curve_meta: dict[str, Any],
    ) -> None:
        """Remember where the star's parts are.

        Parameters
        ----------
        database_path : `str`
            The library database file.
        stacks_path : `str` or `None`
            The stacks folder.
        star_key : `int`
            The star's key.
        star_id : `str`
            The star's id.
        light_curve_meta : `dict` [`str`, `Any`]
            The light curve's stored table metadata.
        """
        self.database_path = database_path
        self.stacks_path = stacks_path
        self.star_key = star_key
        self.star_id = star_id
        self.light_curve_meta = light_curve_meta

    def __call__(self, connection: sqlite3.Connection | None = None) -> dict[str, Any]:
        """Read the star's light curve and spectra.

        Parameters
        ----------
        connection : `sqlite3.Connection`, optional
            An open connection to read with. A read-only one is opened (and
            closed) when not given.

        Returns
        -------
        parts : `dict` [`str`, `Any`]
            ``light_curve`` (a `TimeSeries`, or `None` when none is stored),
            ``spectra`` (a list of `StellarSpectrum`, empty when none is
            stored) and ``spectrum_stacks`` (the stack keys the spectra
            were read from).
        """
        own = connection is None
        if own:
            connection = open_library_database(self.database_path, read_only=True)
        try:
            spectra, stack_keys = self._spectra(connection)
            return {
                "light_curve": self._light_curve(connection),
                "spectra": spectra,
                "spectrum_stacks": stack_keys,
            }
        finally:
            if own:
                connection.close()

    def _light_curve(self, connection: sqlite3.Connection) -> Any:
        """Build the light curve from the star's measurement rows.

        Parameters
        ----------
        connection : `sqlite3.Connection`
            An open connection.

        Returns
        -------
        light_curve : `astropy.timeseries.TimeSeries` or `None`
            One row per frame, `None` when the star has no measurement.
        """
        from astrometricslib.models.light_curve import _light_curve_from_rows

        rows = connection.execute(
            "SELECT m.*, f.path AS frame_path, t.id AS target_text FROM photometry_measurements m "
            "JOIN frames f USING (frame_key) JOIN targets t ON t.target_key = f.target_key "
            "WHERE m.star_key = ? ORDER BY m.time_bjd_tdb, m.frame_key",
            (self.star_key,),
        ).fetchall()
        return _light_curve_from_rows(rows, self.light_curve_meta)

    def _spectra(self, connection: sqlite3.Connection) -> tuple[list[Any], frozenset[int]]:
        """Build one `StellarSpectrum` for each stored spectrum of the star.

        A spectrum whose file is missing or unreadable is left out, with a
        warning.

        Parameters
        ----------
        connection : `sqlite3.Connection`
            An open connection.

        Returns
        -------
        spectra : `list` [`StellarSpectrum`]
            The spectra, oldest first.
        stack_keys : `frozenset` [`int`]
            The stack keys of the spectra that were read.
        """
        from astrometricslib._internal.drivers.fits_access import FITS_READ_ERRORS
        from astrometricslib._internal.drivers.stored_quality import plain_spectrum_quality
        from astrometricslib.models.stellar_spectrum import StellarSpectrum

        spectra = []
        stack_keys = set()
        for row in connection.execute(
            "SELECT * FROM spectra WHERE star_key = ? ORDER BY updated_at, spectrum_key", (self.star_key,)
        ):
            record = json.loads(row["result_json"])
            data_meta = record.pop("data_meta", {})
            if not row["file_path"] or not self.stacks_path:
                logger.warning(
                    "Star %s has a spectrum row for stack %s but no readable file; it is left out of "
                    "`spectra`.",
                    self.star_id,
                    row["stack_key"],
                )
                continue
            path = resolve_spectrum_path(row["file_path"], self.stacks_path)
            try:
                data = _read_spectrum_data(path, data_meta)
            except (*FITS_READ_ERRORS, KeyError, ValueError):
                logger.warning(
                    "The spectrum file of star %s is missing or unreadable (%s); it is left out of "
                    "`spectra`.",
                    self.star_id,
                    path,
                )
                continue
            record["quality"], match_limit = plain_spectrum_quality(record.get("quality"))
            spectrum = StellarSpectrum.model_validate({**record, "data": data})
            spectrum.quality._classification_rms_limit = match_limit
            spectra.append(spectrum)
            stack_keys.add(int(row["stack_key"]))
        return spectra, frozenset(stack_keys)


# ---------------------------------------------------------------------------
# Stars: the store
# ---------------------------------------------------------------------------


class StarStore:
    """Reads and saves stars with their light curves and spectra.

    A star's record is stored in four places: the ``stellar_objects`` row
    (query columns and ``data_json``: name, targets, position, catalog
    values, photometry summary and variability), its light-curve rows
    (``photometry_measurements``, one per frame), its spectra (``spectra``
    rows and FITS files, one per stack) and the detections of its stacks
    (``stack_detections``, written for a whole stack at once).

    A star read from storage has its position, catalog values, photometry
    summary and variability at once. Its ``light_curve`` and ``spectra`` load
    on first use.

    Parameters
    ----------
    database_path : `str`
        The library database file.
    stacks_path : `str` or `None`
        The stacks folder, where spectrum files live. Without it a star's
        spectra cannot be read or written.
    """

    def __init__(self, database_path: str, stacks_path: str | None) -> None:
        """Remember the database and the stacks folder.

        Parameters
        ----------
        database_path : `str`
            The library database file.
        stacks_path : `str` or `None`
            The stacks folder.
        """
        self.database_path = database_path
        self.stacks_path = stacks_path

    def _connect(self) -> sqlite3.Connection:
        """Open the database, checked and with foreign keys on.

        Returns
        -------
        connection : `sqlite3.Connection`
            A new connection.
        """
        return open_library_database(self.database_path)

    def _connect_for_read(self) -> sqlite3.Connection:
        """Open the database to read it, taking no library claim.

        Returns
        -------
        connection : `sqlite3.Connection`
            A new connection (read-only while another program holds
            the library).
        """
        return open_library_database(self.database_path, for_read=True)

    def ensure_ready(self) -> None:
        """Check the database layout, before a read.

        A library already in the current layout is left alone and takes no
        claim. A new one gets its tables, or an old one is migrated, only when
        no other program holds the library. A database in another layout
        that cannot be changed raises `LibrarySchemaError`.
        """
        self._connect_for_read().close()

    # -- reading -----------------------------------------------------------

    def get_by_ids(self, ids: Sequence[str]) -> list[Any]:
        """Read stars by id.

        Parameters
        ----------
        ids : `Sequence` [`str`]
            The ids.

        Returns
        -------
        stars : `list` [`StellarObject`]
            The stars found, in no particular order. Each has its position,
            catalog values, photometry summary and variability; its
            ``light_curve`` and ``spectra`` load on first use.
        """
        if not ids or not os.path.exists(self.database_path):
            return []
        connection = self._connect_for_read()
        try:
            return self.read_with(connection, list(dict.fromkeys(ids)))
        finally:
            connection.close()

    def get_all(self) -> list[Any]:
        """Read every star.

        Returns
        -------
        stars : `list` [`StellarObject`]
            Every star, in key order.
        """
        if not os.path.exists(self.database_path):
            return []
        connection = self._connect_for_read()
        try:
            ids = [row[0] for row in connection.execute("SELECT id FROM stellar_objects ORDER BY star_key")]
            return self.read_with(connection, ids)
        finally:
            connection.close()

    def read_with(
        self, connection: sqlite3.Connection, ids: Sequence[str], *, eager: bool = False
    ) -> list[Any]:
        """Read stars by id on an open connection.

        Parameters
        ----------
        connection : `sqlite3.Connection`
            An open connection to a version 5 database.
        ids : `Sequence` [`str`]
            The ids, each once.
        eager : `bool`, optional
            Load each star's light curve and spectra now, on ``connection``,
            instead of on first use. A merge inside a write transaction needs
            this so the parts are read in the same transaction.

        Returns
        -------
        stars : `list` [`StellarObject`]
            The stars found.
        """
        stars: list[Any] = []
        for start in range(0, len(ids), _IDS_PER_QUERY):
            chunk = list(ids[start : start + _IDS_PER_QUERY])
            marks = ",".join("?" * len(chunk))
            rows = connection.execute(
                f"SELECT * FROM stellar_objects WHERE id IN ({marks})", chunk
            ).fetchall()
            found = [self._star_from_row(row, connection if eager else None) for row in rows]
            self._fill_light_curve_quality(connection, rows, found)
            stars += found
        return stars

    @staticmethod
    def _fill_light_curve_quality(connection: sqlite3.Connection, rows: list[Any], stars: list[Any]) -> None:
        """Give each star's photometry summary the quality of its light curve.

        Parameters
        ----------
        connection : `sqlite3.Connection`
            The open connection the stars were read with.
        rows : `list` [`sqlite3.Row`]
            The ``stellar_objects`` rows.
        stars : `list` [`StellarObject`]
            The star of each row. Their photometry summaries are replaced.
        """
        from astrometricslib._internal.drivers.stored_quality import read_light_curve_quality

        measured = {
            int(row["star_key"]): (row, star)
            for row, star in zip(rows, stars, strict=True)
            if row["has_photometry"] and star.photometry is not None
        }
        if not measured:
            return
        stored_coverage = {}
        for star_key, (row, _) in measured.items():
            # A star saved before the quality held plain numbers keeps the
            # coverage of one session in its record.
            entry = (json.loads(row["data_json"])["photometry"].get("quality") or {}).get(
                "frame_coverage_fraction"
            )
            if isinstance(entry, dict) and entry.get("value") is not None:
                stored_coverage[star_key] = float(entry["value"])
        found = read_light_curve_quality(
            connection,
            list(measured),
            {star_key: star.photometry._session_frame_counts for star_key, (_, star) in measured.items()},
            stored_coverage,
        )
        for star_key, (_, star) in measured.items():
            if star_key in found:
                star.photometry.quality, star.photometry._session_frame_counts = found[star_key]

    def _star_from_row(self, row: Any, eager_connection: sqlite3.Connection | None) -> Any:
        """Build one star from its row.

        Parameters
        ----------
        row : `sqlite3.Row`
            The ``stellar_objects`` row.
        eager_connection : `sqlite3.Connection` or `None`
            When given, the light curve and spectra are read now with it.

        Returns
        -------
        star : `StellarObject`
            The star, with its light curve and spectra not yet loaded (unless
            read eagerly).
        """
        from astrometricslib.models.stellar_source import StellarObject

        stored = json.loads(row["data_json"])
        if stored.get("photometry"):
            # Worked out from the points, by `_fill_light_curve_quality`.
            stored["photometry"].pop("quality", None)
        record = _StoredStarRecord.model_validate(stored)
        if record.photometry is not None:
            record.photometry._session_frame_counts = dict(record.session_frame_counts)
        star = StellarObject(
            id=row["id"],
            name=record.name or row["name"] or "",
            target_ids=record.target_ids or split_target_ids(row["target_id"]),
            sky=record.sky,
            sky_err=record.sky_err,
            sky_job_id=record.sky_job_id,
            catalog=record.catalog,
            photometry=record.photometry,
            variability=record.variability,
        )
        star.__dict__.pop("light_curve", None)
        star.__dict__.pop("spectra", None)
        star._stored_parts = {"light_curve": bool(row["has_photometry"]), "spectra": bool(row["has_spectra"])}
        loader = _StarPartsLoader(
            self.database_path, self.stacks_path, int(row["star_key"]), star.id, record.light_curve_meta
        )
        if eager_connection is not None:
            parts = loader(eager_connection)
            star._read_spectrum_stacks = parts.pop("spectrum_stacks")
            star.__dict__.update(parts)
        else:
            star._parts_loader = loader
        return star

    # -- writing -----------------------------------------------------------

    def save(
        self,
        stars: Iterable[Any],
        merge_function: Callable[[Any | None, Any], Any] | None = None,
        *,
        chunk_size: int = 500,
    ) -> None:
        """Save stars, each with its light curve and spectra.

        Up to ``chunk_size`` stars are saved per transaction. A star's rows
        are rewritten only when they changed, and its spectrum files only
        when their arrays changed. An old spectrum file no longer used is
        deleted after the commit.

        Parameters
        ----------
        stars : `Iterable` [`StellarObject`]
            The stars.
        merge_function : `Callable`, optional
            Combines the stored star (read in the same transaction, with its
            light curve and spectra loaded, or `None`) with the given one and
            returns the star to save, or `None` to save nothing for it.
        chunk_size : `int`, optional
            Stars per transaction.
        """
        stars = list(stars)
        for start in range(0, len(stars), chunk_size):
            self._save_chunk(stars[start : start + chunk_size], merge_function)

    def _save_chunk(self, stars: list[Any], merge_function: Callable[[Any | None, Any], Any] | None) -> None:
        """Save one chunk of stars in one transaction (see `save`).

        Parameters
        ----------
        stars : `list` [`StellarObject`]
            The stars.
        merge_function : `Callable` or `None`
            The merge rule.
        """
        if not stars:
            return
        connection = self._connect()
        written_files: list[str] = []
        replaced_files: list[str] = []
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing: dict[str, Any] = {}
            if merge_function is not None:
                existing = {
                    star.id: star
                    for star in self.read_with(
                        connection, list(dict.fromkeys(star.id for star in stars)), eager=True
                    )
                }
            wrote = False
            for star in stars:
                to_save = star
                if merge_function is not None:
                    to_save = merge_function(existing.get(star.id), star)
                    if to_save is None:
                        continue
                    existing[to_save.id] = to_save
                self.write_with(connection, to_save, written_files, replaced_files)
                wrote = True
            if wrote:
                bump_data_version(connection, STARS_KIND)
            connection.commit()
        except BaseException:
            connection.rollback()
            connection.close()
            self._remove_unreferenced(written_files)
            raise
        self._remove_unreferenced(replaced_files, connection)
        connection.close()

    def replace_all(self, stars: Iterable[Any]) -> None:
        """Make the stored stars exactly the given ones.

        Parameters
        ----------
        stars : `Iterable` [`StellarObject`]
            Every star the catalog should hold.
        """
        stars = list(stars)
        self.save(stars)
        kept = {star.id for star in stars}
        if not os.path.exists(self.database_path):
            return
        connection = self._connect()
        try:
            stored = [row[0] for row in connection.execute("SELECT id FROM stellar_objects")]
        finally:
            connection.close()
        self.delete([star_id for star_id in stored if star_id not in kept])

    def rename(self, old_id: str, new_id: str, new_name: str) -> bool:
        """Give a saved star a new id and name, keeping its row and its data.

        The row keeps its ``star_key``, so the star's light curve, spectra and
        stack detections stay attached. Spectrum files keep their file names;
        the rows say where they are.

        Parameters
        ----------
        old_id : `str`
            The id the star is saved under now.
        new_id : `str`
            The id to save it under.
        new_name : `str`
            The display name to save with it (the id when empty).

        Returns
        -------
        renamed : `bool`
            `True` when the row now has `new_id`. `False` (nothing changed)
            when there is no row under `old_id` or a row already has `new_id`.
        """
        if old_id == new_id:
            return False
        if not os.path.exists(self.database_path):
            return False
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT star_key, data_json FROM stellar_objects WHERE id = ?", (old_id,)
            ).fetchone()
            taken = connection.execute("SELECT 1 FROM stellar_objects WHERE id = ?", (new_id,)).fetchone()
            if row is None or taken is not None:
                connection.rollback()
                return False
            record = json.loads(row[1])
            record["name"] = new_name or new_id
            connection.execute(
                "UPDATE stellar_objects SET id = ?, name = ?, data_json = ? WHERE star_key = ?",
                (new_id, new_name or new_id, safe_json_dumps(record), row[0]),
            )
            bump_data_version(connection, STARS_KIND)
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
        return True

    def list_results(self, star_id: str) -> tuple[bool, list[str | None]]:
        """List what is stored for one star, for its delete.

        Parameters
        ----------
        star_id : `str`
            The star's id.

        Returns
        -------
        has_light_curve : `bool`
            `True` when the star has light-curve points.
        spectrum_files : `list` [`str` or `None`]
            The file of each spectrum, relative to the stacks folder. `None`
            for a spectrum with no file.
        """
        if not os.path.exists(self.database_path):
            return False, []
        connection = self._connect_for_read()
        try:
            row = connection.execute(
                "SELECT star_key, has_photometry FROM stellar_objects WHERE id = ?", (star_id,)
            ).fetchone()
            if row is None:
                return False, []
            files = connection.execute(
                "SELECT file_path FROM spectra WHERE star_key = ? ORDER BY spectrum_key", (row[0],)
            ).fetchall()
        finally:
            connection.close()
        return bool(row[1]), [found[0] for found in files]

    def delete(self, ids: Sequence[str]) -> None:
        """Delete stars with their light curves and spectra.

        Parameters
        ----------
        ids : `Sequence` [`str`]
            The star ids. An id with no row is ignored.
        """
        if not ids or not os.path.exists(self.database_path):
            return
        connection = self._connect()
        files: list[str] = []
        try:
            connection.execute("BEGIN IMMEDIATE")
            for start in range(0, len(ids), _IDS_PER_QUERY):
                chunk = list(ids[start : start + _IDS_PER_QUERY])
                marks = ",".join("?" * len(chunk))
                keys = [
                    row[0]
                    for row in connection.execute(
                        f"SELECT star_key FROM stellar_objects WHERE id IN ({marks})", chunk
                    )
                ]
                if not keys:
                    continue
                key_marks = ",".join("?" * len(keys))
                files.extend(
                    row[0]
                    for row in connection.execute(
                        f"SELECT file_path FROM spectra WHERE star_key IN ({key_marks}) "
                        "AND file_path IS NOT NULL",
                        keys,
                    )
                )
                for table in _STAR_CHILD_TABLES:
                    connection.execute(f"DELETE FROM {table} WHERE star_key IN ({key_marks})", keys)
                connection.execute(f"DELETE FROM stellar_objects WHERE star_key IN ({key_marks})", keys)
            bump_data_version(connection, STARS_KIND)
            connection.commit()
        except BaseException:
            connection.rollback()
            connection.close()
            raise
        self._remove_unreferenced(files, connection)
        connection.close()

    def remove_stale_spectra(self, saved_stars: Sequence[Any]) -> int:
        """Remove the spectrum rows of a stack that a run did not save again.

        A spectroscopy run saves a spectrum for each star it extracts. A star
        that an earlier run extracted and this run did not (dropped by the
        signal-to-noise cut, say) keeps its old row, which then shows as
        current. This removes those rows, for the stacks the run saved
        spectra on only. A star left with no spectrum gets its spectrum
        columns and feature rows reset, as for a star never extracted; a star
        that still has a spectrum on another stack keeps the best of those.
        The spectrum files stay on disk, and no star is deleted.

        Parameters
        ----------
        saved_stars : `Sequence` [`StellarObject`]
            The stars the run saved, with the spectra it wrote. Stars with no
            spectrum are ignored. With no spectrum at all, nothing is removed.

        Returns
        -------
        removed : `int`
            How many spectrum rows were removed.
        """
        if not os.path.exists(self.database_path):
            return 0
        kept_ids_by_stack: dict[int, set[str]] = {}
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            for star in saved_stars:
                for spectrum in star.__dict__.get("spectra", []):
                    stack_key = _spectrum_stack(connection, star.id, spectrum)[0]
                    kept_ids_by_stack.setdefault(stack_key, set()).add(star.id)
            touched: set[int] = set()
            removed = 0
            for stack_key, kept_ids in kept_ids_by_stack.items():
                for star_key, star_id in connection.execute(
                    "SELECT p.star_key, s.id FROM spectra p JOIN stellar_objects s USING (star_key) "
                    "WHERE p.stack_key = ?",
                    (stack_key,),
                ).fetchall():
                    if star_id in kept_ids:
                        continue
                    connection.execute(
                        "DELETE FROM spectra WHERE star_key = ? AND stack_key = ?", (star_key, stack_key)
                    )
                    touched.add(int(star_key))
                    removed += 1
            for star_key in touched:
                _refresh_star_columns(connection, star_key)
            if touched:
                bump_data_version(connection, STARS_KIND)
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
        return removed

    def write_with(
        self,
        connection: sqlite3.Connection,
        star: Any,
        written_files: list[str] | None = None,
        replaced_files: list[str] | None = None,
    ) -> int:
        """Write one star inside an open transaction.

        The star's own record goes to its row. Its light curve goes to one
        row per frame, and each of its spectra to one row and one file per
        stack. A part that was never loaded (a star read from storage whose
        ``light_curve`` or ``spectra`` nobody touched) is left as stored. A
        loaded light curve replaces the rows of the frames it holds and
        leaves the rows of other frames. A star whose ``light_curve`` was set
        to `None` loses its rows. A spectrum the star was read with and no
        longer lists is removed.

        A light-curve row that names no frame of the library, or a spectrum
        that names no stack of it, makes the write raise `StorageError`.

        Parameters
        ----------
        connection : `sqlite3.Connection`
            The connection whose transaction holds the write.
        star : `StellarObject`
            The star.
        written_files : `list` [`str`], optional
            Receives the relative path of each spectrum file written, so a
            failed transaction can remove it.
        replaced_files : `list` [`str`], optional
            Receives the relative path of each spectrum file this write
            stopped using, to delete after the commit.

        Returns
        -------
        star_key : `int`
            The star's row key.
        """
        loader = (getattr(star, "__pydantic_private__", None) or {}).get("_parts_loader")
        if loader is not None and loader.star_id != star.id:
            # A star saved under a new id must bring its light curve and
            # spectra along, so they are read now, under the old id.
            _ = (star.light_curve, star.spectra)
        values = _star_columns(star)
        values.update({"has_spectra": 0, "has_photometry": 0})
        names = list(values)
        fixed = ("id", "has_spectra", "has_photometry")
        update = ", ".join(f"{name} = excluded.{name}" for name in names if name not in fixed)
        star_key = int(
            connection.execute(
                f"INSERT INTO stellar_objects ({', '.join(names)}) VALUES ({', '.join('?' * len(names))}) "
                f"ON CONFLICT(id) DO UPDATE SET {update} RETURNING star_key",
                [values[name] for name in names],
            ).fetchone()[0]
        )
        self._write_star_targets(connection, star_key, star.target_ids)
        self._write_light_curve(connection, star, star_key)
        self._write_spectra(connection, star, star_key, written_files, replaced_files)
        _refresh_star_columns(connection, star_key)
        return star_key

    @staticmethod
    def _write_star_targets(connection: sqlite3.Connection, star_key: int, target_ids: Iterable[str]) -> None:
        """Make a star's ``star_targets`` rows the targets it now names.

        Only the rows that differ are written, so a star saved again with the
        same targets changes nothing.

        Parameters
        ----------
        connection : `sqlite3.Connection`
            The connection whose transaction holds the write.
        star_key : `int`
            The star's row key.
        target_ids : `Iterable` [`str`]
            The ids of the targets the star belongs to.
        """
        wanted = {target_id for target_id in target_ids if target_id}
        stored = {
            row[0]
            for row in connection.execute(
                "SELECT target_id FROM star_targets WHERE star_key = ?", (star_key,)
            )
        }
        for target_id in stored - wanted:
            connection.execute(
                "DELETE FROM star_targets WHERE star_key = ? AND target_id = ?", (star_key, target_id)
            )
        connection.executemany(
            "INSERT INTO star_targets (star_key, target_id) VALUES (?, ?)",
            [(star_key, target_id) for target_id in sorted(wanted - stored)],
        )

    def write_light_curve_rows(
        self,
        star_id: str,
        columns: Any,
        *,
        light_curve_meta: dict[str, Any] | None = None,
        replaced_frames: Sequence[tuple[str, str]] = (),
    ) -> int:
        """Write light-curve rows of one star straight from columns.

        A pipeline that keeps its numbers in plain arrays calls this and does
        not need to build a `TimeSeries` first. The rows replace those of the
        same frames and of `replaced_frames`, and leave the rows of other
        frames, in one transaction. The star must already be saved.

        Parameters
        ----------
        star_id : `str`
            The star's id.
        columns : `~collections.abc.Mapping` or `astropy.timeseries.TimeSeries`
            The rows by column name, as in
            `astrometricslib.models.light_curve.LIGHT_CURVE_COLUMNS`: ``time``
            (a `~astropy.time.Time`, or BJD_TDB days), ``flux`` and
            ``frame_path`` are required; ``exposure``, ``flux_err``,
            ``normalized_flux``, ``normalized_flux_err``, ``detrended_flux``,
            ``detrended_flux_err``, ``mag``, ``mag_err``, ``airmass``,
            ``saturated``, ``nonlinear``, ``target_id``, ``session_id``,
            ``configuration_id``, ``filter``, ``channel`` and ``job_id`` are
            optional. A quantity is a `~astropy.units.Quantity` or a plain
            number in the unit `LIGHT_CURVE_COLUMNS` states. A missing
            ``mag`` and ``mag_err`` are worked out from the flux. Every
            column has one entry per row.
        light_curve_meta : `dict`, optional
            New table metadata to keep with the star (``time_basis``,
            ``time_site``, ``saturation_level_adu``, ``nonlinear_level_adu``).
            The stored metadata stays when omitted.
        replaced_frames : `~collections.abc.Sequence` [`tuple`], optional
            ``(target_id, frame_path)`` of frames measured again: the star's
            earlier rows of them go, also where `columns` has no new row.

        Returns
        -------
        row_count : `int`
            The number of rows the star has after the write.

        Raises
        ------
        StorageError
            If the star is not saved, a row names no frame of the library or
            has no time, or two rows name one frame.
        """
        plain = _plain_light_curve_columns(columns)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            found = connection.execute(
                "SELECT star_key, target_id, data_json FROM stellar_objects WHERE id = ?", (star_id,)
            ).fetchone()
            if found is None:
                raise StorageError(
                    f"Cannot write light-curve rows for star {star_id!r}: it is not saved.",
                    details={"star_id": star_id},
                )
            star_key = int(found["star_key"])
            if replaced_frames:
                connection.execute(
                    "DELETE FROM photometry_measurements WHERE star_key = ? AND frame_key IN ("
                    "SELECT f.frame_key FROM frames f JOIN targets t USING (target_key) "
                    "WHERE (t.id, f.path) IN (SELECT json_extract(value, '$[0]'), "
                    "json_extract(value, '$[1]') FROM json_each(?)))",
                    (star_key, json.dumps([list(frame) for frame in replaced_frames])),
                )
            _upsert_light_curve_rows(
                connection, star_id, star_key, split_target_ids(found["target_id"]), plain
            )
            if light_curve_meta is not None:
                record = json.loads(found["data_json"])
                record["light_curve_meta"] = {
                    key: light_curve_meta[key] for key in _LIGHT_CURVE_META_KEYS if key in light_curve_meta
                }
                connection.execute(
                    "UPDATE stellar_objects SET data_json = ? WHERE star_key = ?",
                    (safe_json_dumps(record), star_key),
                )
            _refresh_star_columns(connection, star_key, refresh_features=False)
            count = int(
                connection.execute(
                    "SELECT light_curve_points FROM stellar_objects WHERE star_key = ?", (star_key,)
                ).fetchone()[0]
            )
            bump_data_version(connection, STARS_KIND)
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
        return count

    def write_stack_detections(self, stack: StackReference, table: Any) -> int:
        """Replace the detection rows of one stack.

        The stars the star finder detected on a stack are written for the
        whole stack at once. The stack's earlier rows are removed first, so a
        star that is no longer detected loses its row. Rows of other stacks
        stay. The write raises `StorageError` when the library has no such
        stack or a star of the table is not saved.

        Parameters
        ----------
        stack : `StackReference`
            The stack.
        table : `astropy.table.QTable`
            One row per detected star with ``star_id``, ``xcentroid`` and
            ``ycentroid`` (pixels, counted from 0), ``flux`` (ADU) and
            ``fwhm`` (pixels); a quantity may be a plain number in that unit.
            An optional ``radius_px`` column (pixels) keeps the radius of the
            circle the app draws around the star. The stars must already be
            saved.

        Returns
        -------
        row_count : `int`
            The number of rows written.
        """
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            count = self.write_stack_detections_with(connection, stack, table)
            bump_data_version(connection, STARS_KIND)
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
        return count

    @staticmethod
    def write_stack_detections_with(connection: sqlite3.Connection, stack: StackReference, table: Any) -> int:
        """Replace the detection rows of one stack inside an open transaction.

        Parameters
        ----------
        connection : `sqlite3.Connection`
            The connection whose transaction holds the write.
        stack : `StackReference`
            The stack.
        table : `astropy.table.QTable`
            The detections (see `write_stack_detections`).

        Returns
        -------
        row_count : `int`
            The number of rows written.

        Raises
        ------
        StorageError
            If the library has no such stack, or a star of the table is not
            saved.
        """
        found = connection.execute(
            "SELECT s.stack_key FROM stacks s JOIN targets t USING (target_key) "
            "WHERE t.id = ? AND s.configuration_id = ? AND s.filter = ?",
            (stack.target_id, stack.configuration_id or "", stack.filter or ""),
        ).fetchone()
        if found is None:
            raise StorageError(
                f"The library has no stack {stack.configuration_id!r} / {stack.filter!r} of target "
                f"{stack.target_id!r}.",
                details={"stack": str(stack)},
            )
        stack_key = int(found[0])
        star_ids = [str(value) for value in table["star_id"]]
        keys: dict[str, int] = {}
        for start in range(0, len(star_ids), _IDS_PER_QUERY):
            chunk = star_ids[start : start + _IDS_PER_QUERY]
            marks = ",".join("?" * len(chunk))
            keys.update(
                (row[0], int(row[1]))
                for row in connection.execute(
                    f"SELECT id, star_key FROM stellar_objects WHERE id IN ({marks})", chunk
                )
            )
        missing = [star_id for star_id in star_ids if star_id not in keys]
        if missing:
            raise StorageError(
                f"Cannot save the detections of stack {stack.configuration_id!r} / {stack.filter!r}: "
                f"{len(missing)} stars are not saved (for example {missing[0]!r}).",
                details={"missing_star_ids": missing[:20]},
            )
        names = set(table.colnames)
        columns = {
            "xcentroid": u.pix,
            "ycentroid": u.pix,
            "flux": u.adu,
            "fwhm": u.pix,
            "radius_px": u.pix,
        }
        values = {
            name: _numbers(table[name], unit) if name in names else [None] * len(star_ids)
            for name, unit in columns.items()
        }
        connection.execute("DELETE FROM stack_detections WHERE stack_key = ?", (stack_key,))
        connection.executemany(
            "INSERT INTO stack_detections (star_key, stack_key, xcentroid, ycentroid, flux, fwhm, radius_px) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                (
                    keys[star_id],
                    stack_key,
                    values["xcentroid"][index],
                    values["ycentroid"][index],
                    values["flux"][index],
                    values["fwhm"][index],
                    values["radius_px"][index],
                )
                for index, star_id in enumerate(star_ids)
            ),
        )
        return len(star_ids)

    @staticmethod
    def _write_light_curve(connection: sqlite3.Connection, star: Any, star_key: int) -> None:
        """Write a star's light-curve rows, one per frame.

        Nothing is written when the star's ``light_curve`` was never loaded
        or assigned. An assigned `None` removes every row of the star.

        Parameters
        ----------
        connection : `sqlite3.Connection`
            The connection whose transaction holds the write.
        star : `StellarObject`
            The star.
        star_key : `int`
            Its row key.
        """
        if "light_curve" not in star.__dict__:
            return
        series = star.__dict__["light_curve"]
        if series is None:
            if "light_curve" in star.model_fields_set:
                connection.execute("DELETE FROM photometry_measurements WHERE star_key = ?", (star_key,))
            return
        _upsert_light_curve_rows(
            connection, star.id, star_key, star.target_ids, _plain_light_curve_columns(series)
        )

    def _write_spectra(
        self,
        connection: sqlite3.Connection,
        star: Any,
        star_key: int,
        written_files: list[str] | None,
        replaced_files: list[str] | None,
    ) -> None:
        """Write a star's spectra, one row and one file per stack.

        Nothing is written when the star's ``spectra`` were never loaded or
        assigned. A spectrum of a stack that has a row replaces it (its file
        is rewritten only when the arrays changed). A stack the star was
        read with and no longer lists loses its row; other stacks' rows stay.
        A spectrum that names no stack of the library, or a library with no
        stacks folder, makes the write raise `StorageError`.

        Parameters
        ----------
        connection : `sqlite3.Connection`
            The connection whose transaction holds the write.
        star : `StellarObject`
            The star.
        star_key : `int`
            Its row key.
        written_files, replaced_files : `list` [`str`] or `None`
            See `write_with`.
        """
        if "spectra" not in star.__dict__:
            return
        written_stacks: set[int] = set()
        for spectrum in star.__dict__["spectra"]:
            stack_key = self._write_spectrum(
                connection, star, star_key, spectrum, written_files, replaced_files
            )
            written_stacks.add(stack_key)
        for stack_key in star._read_spectrum_stacks - written_stacks:
            stored = connection.execute(
                "SELECT file_path FROM spectra WHERE star_key = ? AND stack_key = ?", (star_key, stack_key)
            ).fetchone()
            if stored is None:
                continue
            connection.execute(
                "DELETE FROM spectra WHERE star_key = ? AND stack_key = ?", (star_key, stack_key)
            )
            if stored[0] and replaced_files is not None:
                replaced_files.append(stored[0])
        star._read_spectrum_stacks = frozenset(written_stacks)

    def _write_spectrum(
        self,
        connection: sqlite3.Connection,
        star: Any,
        star_key: int,
        spectrum: Any,
        written_files: list[str] | None,
        replaced_files: list[str] | None,
    ) -> int:
        """Write one spectrum's row and file.

        Parameters
        ----------
        connection : `sqlite3.Connection`
            The connection whose transaction holds the write.
        star : `StellarObject`
            The star.
        star_key : `int`
            Its row key.
        spectrum : `StellarSpectrum`
            The spectrum.
        written_files, replaced_files : `list` [`str`] or `None`
            See `write_with`.

        Returns
        -------
        stack_key : `int`
            The key of the stack the spectrum belongs to.

        Raises
        ------
        StorageError
            If the spectrum names no stack of the library, or the library has
            no stacks folder.
        """
        stack_key, target_id, configuration_id = _spectrum_stack(connection, star.id, spectrum)
        if not self.stacks_path:
            raise StorageError(
                f"Cannot save the spectrum of star {star.id!r}: the library has no stacks folder.",
                details={"star_id": star.id},
            )
        stored = connection.execute(
            "SELECT file_path, file_sha256 FROM spectra WHERE star_key = ? AND stack_key = ?",
            (star_key, stack_key),
        ).fetchone()
        digest = _spectrum_digest(star.id, stack_key, spectrum)
        relative_path = spectrum_relative_path(star.id, target_id, digest)
        path = resolve_spectrum_path(relative_path, self.stacks_path)
        if stored is not None and stored[0] == relative_path and os.path.exists(path):
            file_sha256 = stored[1]
            point_count = len(spectrum.data.spectral_axis)
        else:
            file_sha256, point_count = _write_spectrum_arrays(
                path, spectrum, star.id, target_id, configuration_id, spectrum.job_id
            )
            if written_files is not None:
                written_files.append(relative_path)
        if stored is not None and stored[0] and stored[0] != relative_path and replaced_files is not None:
            replaced_files.append(stored[0])
        wavelengths = spectrum.data.spectral_axis.to_value(u.AA)
        finite = wavelengths[np.isfinite(wavelengths)]
        signal_to_noise = coerce_float(spectrum.quality.headline)
        row = {
            "star_key": star_key,
            "stack_key": stack_key,
            "file_path": relative_path,
            "file_sha256": file_sha256,
            "point_count": point_count,
            "wavelength_min_angstrom": float(finite.min()) if finite.size else None,
            "wavelength_max_angstrom": float(finite.max()) if finite.size else None,
            "self_determined_spectral_type": spectrum.classification.spectral_type or "",
            "class_probability": coerce_float(spectrum.classification.class_probability),
            "signal_to_noise": signal_to_noise
            if signal_to_noise is None or math.isfinite(signal_to_noise)
            else None,
            "is_emission_line_source": int(bool(spectrum.classification.is_emission_source)),
            "valid_fraction": coerce_float(spectrum.extraction.valid_fraction),
            "generated_by_job_id": spectrum.job_id,
            "result_json": _spectrum_result_json(spectrum),
            "updated_at": _now_text(),
        }
        names = list(row)
        update = ", ".join(
            f"{name} = excluded.{name}" for name in names if name not in ("star_key", "stack_key")
        )
        connection.execute(
            f"INSERT INTO spectra ({', '.join(names)}) VALUES ({', '.join('?' * len(names))}) "
            f"ON CONFLICT(star_key, stack_key) DO UPDATE SET {update}",
            [row[name] for name in names],
        )
        return stack_key

    def _remove_unreferenced(
        self, relative_paths: list[str], connection: sqlite3.Connection | None = None
    ) -> None:
        """Delete spectrum files that no ``spectra`` row names.

        Parameters
        ----------
        relative_paths : `list` [`str`]
            Candidate files, relative to the stacks folder.
        connection : `sqlite3.Connection`, optional
            An open connection to check the rows with; a new one is opened
            when not given.
        """
        if not relative_paths or not self.stacks_path:
            return
        own = connection is None
        if own:
            if not os.path.exists(self.database_path):
                return
            connection = self._connect()
        try:
            for relative_path in set(relative_paths):
                referenced = connection.execute(
                    "SELECT 1 FROM spectra WHERE file_path = ? LIMIT 1", (relative_path,)
                ).fetchone()
                if referenced is not None:
                    continue
                path = resolve_spectrum_path(relative_path, self.stacks_path)
                try:
                    library_files.delete_file(path)
                except FileNotFoundError:
                    pass
                except OSError:
                    logger.warning("Could not delete the unused spectrum file %s.", path, exc_info=True)
        finally:
            if own:
                connection.close()


def list_missing_spectrum_files(database_path: str, stacks_path: str | None) -> list[tuple[str, str]]:
    """List the stars whose spectrum file is not on disk.

    Parameters
    ----------
    database_path : `str`
        The library database file.
    stacks_path : `str` or `None`
        The stacks folder.

    Returns
    -------
    missing : `list` [`tuple` [`str`, `str`]]
        (star id, relative file path) for each missing file. Empty when the
        database does not exist or is not in the version 3 layout.
    """
    if not stacks_path or not os.path.exists(database_path):
        return []
    try:
        connection = open_library_database(database_path, read_only=True)
    except LibrarySchemaError, sqlite3.Error:
        return []
    try:
        rows = connection.execute(
            "SELECT s.id, p.file_path FROM spectra p JOIN stellar_objects s ON s.star_key = p.star_key "
            "WHERE p.file_path IS NOT NULL ORDER BY s.id"
        ).fetchall()
    finally:
        connection.close()
    return [
        (str(star_id), str(relative_path))
        for star_id, relative_path in rows
        if not os.path.exists(resolve_spectrum_path(relative_path, stacks_path))
    ]


ORPHAN_SPECTRUM_FILE_AGE_SECONDS = 86400.0
"""How old an unused spectrum file must be before `sweep_orphan_spectrum_files`
deletes it: one day, so a file written by a save that has not committed yet
is never taken."""


def sweep_orphan_spectrum_files(
    database_path: str,
    stacks_path: str | None,
    *,
    minimum_age_seconds: float = ORPHAN_SPECTRUM_FILE_AGE_SECONDS,
) -> list[str]:
    """Delete spectrum files that no star uses any more.

    A save deletes the file it replaces, so an unused file is left only when
    a program stopped between writing a file and committing, or after a
    backup was restored. Files newer than ``minimum_age_seconds`` are kept.

    Parameters
    ----------
    database_path : `str`
        The library database file.
    stacks_path : `str` or `None`
        The stacks folder.
    minimum_age_seconds : `float`, optional
        Keep files changed more recently than this.

    Returns
    -------
    deleted : `list` [`str`]
        The deleted files.
    """
    import time

    if not stacks_path or not os.path.exists(database_path):
        return []
    try:
        connection = open_library_database(database_path, read_only=True)
    except LibrarySchemaError, sqlite3.Error:
        return []
    try:
        used = {
            os.path.normpath(resolve_spectrum_path(row[0], stacks_path))
            for row in connection.execute("SELECT file_path FROM spectra WHERE file_path IS NOT NULL")
        }
    finally:
        connection.close()
    lights = os.path.join(stacks_path, "lights")
    deleted: list[str] = []
    now = time.time()
    if not os.path.isdir(lights):
        return deleted
    for target_folder in os.listdir(lights):
        folder = os.path.join(lights, target_folder, "spectra")
        if not os.path.isdir(folder):
            continue
        for name in os.listdir(folder):
            if not (name.endswith(".fits") or ".fits.tmp" in name):
                continue
            path = os.path.normpath(os.path.join(folder, name))
            if path in used:
                continue
            try:
                if now - os.path.getmtime(path) < minimum_age_seconds:
                    continue
                library_files.delete_file(path)
                deleted.append(path)
            except OSError:
                logger.warning("Could not delete the unused spectrum file %s.", path, exc_info=True)
    return deleted
