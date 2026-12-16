"""The tables of the library database (``astrometrics.db``), version 3.

This module owns how targets, their frames and stacks, and the star catalog
are laid out in the library database, and how they are read and saved.

Layout (``library_schema`` version 3):

- ``targets``: one row per target. Each scalar field of `Target` has its own
  column; the asteroid-detection result is a small JSON text. A library
  made before the preview's protected-object choice was removed has a
  ``preview_bright_object_json`` column too; opening it drops that column
  (`_drop_removed_columns`), so the layout stays version 3.
- ``frames``: one row per frame record of a target, keyed by
  ``(target_key, path)``, with a ``position`` that keeps the target's order.
- ``stacks``: one row per stack of a target, keyed by
  ``(target_key, configuration_key, filter)``.
- ``stellar_objects``: one row per star, with the same query columns as
  before. ``data_json`` holds neither the light-curve points, the spectrum
  nor (once a stack is known for them) the per-image detection values.
- ``photometry_measurements``: one row per star and frame
  (``UNIQUE(star_key, frame_key)``), with the frame's exposure length,
  filter and configuration, and the session, color channel, job and
  nonlinear flag of the measurement. A rerun replaces only the rows of the
  frames it measured.
- ``spectra``: one row per star and stack (``UNIQUE(star_key, stack_key)``).
  The arrays are kept in a FITS file beside the target's stacks
  (``lights/<target>/spectra/``); the row holds the other results and the
  file's path relative to the stacks folder. A rerun replaces its own row.
- ``stack_detections``: one row per star and stack, with the star's pixel
  position (0-based, photutils convention), flux and FWHM in that stack's
  image, and the rest of the star finder's row.

Writers that know a frame or a stack hand it to the store with
`attach_light_curve_frames`, `attach_spectrum_stack` and
`attach_detection_stack`. A star read from the library carries the keys it
was read with, so saving it again writes the same rows.

A target is still one object in memory. Reading it attaches a private
*baseline* (the column values as read). Saving compares the target with its
baseline and writes only the columns, frames and stacks that changed, in one
transaction. So two programs that change different frames or fields of one
target at the same time both keep their change. A target with no baseline
(made in a script or a test) replaces what is stored.

A database in any other layout is refused with a `LibrarySchemaError`. The
library reads and writes only the version 3 tables. The move from version 2
is made by `astrometricslib._internal.drivers.library_migration_v3`, never
on open.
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
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np
from astropy.coordinates import SkyCoord
from astropy.time import Time

from astrometricslib.foundation.errors import InvalidArgumentError, StorageError
from astrometricslib.foundation.storage.data_versions import STARS_KIND, TARGETS_KIND, bump_data_version
from astrometricslib.foundation.storage.local_database import connect_db, safe_json_dumps

__all__ = [
    "LIBRARY_SCHEMA_VERSION",
    "LIGHT_CURVE_FIELDS",
    "SPECTRUM_ARRAY_COLUMNS",
    "STAR_RECORD_COLUMNS",
    "LibrarySchemaError",
    "LightCurveFrame",
    "StackReference",
    "StarStore",
    "TargetStore",
    "attach_detection_stack",
    "attach_light_curve_frames",
    "attach_spectrum_stack",
    "copy_write_context",
    "ensure_library_schema",
    "library_schema_version",
    "list_missing_spectrum_files",
    "read_spectrum_file",
    "resolve_spectrum_path",
    "stellar_storage_payload",
    "sweep_orphan_spectrum_files",
    "table_row_counts",
    "write_spectrum_file",
]

logger = logging.getLogger(__name__)

LIBRARY_SCHEMA_VERSION = 3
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
  image_type TEXT NOT NULL,
  ra TEXT NOT NULL, dec TEXT NOT NULL,
  ra_deg REAL, dec_deg REAL,
  position_unverified INTEGER NOT NULL,
  simbad_object_type TEXT, major_axis_arcmin REAL,
  field_of_view TEXT NOT NULL, main_camera TEXT NOT NULL, main_scope TEXT NOT NULL,
  exposure_s REAL NOT NULL,
  asteroid_detection_json TEXT NOT NULL,
  extra_json TEXT,
  revision INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT NOT NULL
) STRICT""",
    """CREATE TABLE IF NOT EXISTS frames (
  frame_key INTEGER PRIMARY KEY,
  target_key INTEGER NOT NULL REFERENCES targets(target_key) ON DELETE CASCADE,
  position INTEGER NOT NULL,
  path TEXT NOT NULL, role TEXT NOT NULL, filter TEXT NOT NULL,
  gain INTEGER, "offset" INTEGER NOT NULL, exposure_s REAL NOT NULL, timestamp REAL,
  camera TEXT NOT NULL, telescope TEXT NOT NULL, date TEXT NOT NULL, pier_side TEXT,
  airmass REAL, altitude_deg REAL, azimuth_deg REAL, pixel_scale_arcsec REAL, focal_length_mm REAL,
  configuration_id TEXT, binning INTEGER, sensor_temperature_c REAL,
  focuser_position INTEGER, focuser_temperature_c REAL,
  file_size INTEGER, file_modified_ns INTEGER, header_fields_version INTEGER,
  quality_measured_file_size INTEGER, quality_measured_file_modified_ns INTEGER,
  quality_measured_metric_set TEXT,
  measurements_json TEXT NOT NULL,
  extra_json TEXT,
  UNIQUE (target_key, path)
) STRICT""",
    "CREATE INDEX IF NOT EXISTS frames_path ON frames(path)",
    "CREATE INDEX IF NOT EXISTS frames_date_target ON frames(date, target_key)",
    "CREATE INDEX IF NOT EXISTS frames_camera_time ON frames(camera, target_key, timestamp)",
    "CREATE INDEX IF NOT EXISTS frames_configuration ON frames(configuration_id) "
    "WHERE configuration_id IS NOT NULL",
    """CREATE TABLE IF NOT EXISTS stacks (
  stack_key INTEGER PRIMARY KEY,
  target_key INTEGER NOT NULL REFERENCES targets(target_key) ON DELETE CASCADE,
  position INTEGER NOT NULL,
  configuration_key TEXT NOT NULL, filter TEXT NOT NULL,
  configuration_id TEXT, camera TEXT NOT NULL, focal_length_mm REAL,
  frames_stacked INTEGER NOT NULL, stacked_image TEXT NOT NULL,
  quality_json TEXT NOT NULL,
  extra_json TEXT,
  UNIQUE (target_key, configuration_key, filter)
) STRICT""",
    "CREATE INDEX IF NOT EXISTS stacks_stacked_image ON stacks(stacked_image)",
    """CREATE TABLE IF NOT EXISTS stellar_objects (
  star_key INTEGER PRIMARY KEY,
  id TEXT NOT NULL UNIQUE,
  target_id TEXT, name TEXT, ra REAL, dec REAL, magnitude REAL,
  has_spectra INTEGER NOT NULL, has_photometry INTEGER NOT NULL, spectral_type TEXT NOT NULL DEFAULT '',
  light_curve_points INTEGER NOT NULL DEFAULT 0,
  light_curve_lists INTEGER NOT NULL DEFAULT 0,
  data_json TEXT NOT NULL
)""",
    "CREATE INDEX IF NOT EXISTS idx_stellar_objects_target_id ON stellar_objects(target_id)",
    "CREATE INDEX IF NOT EXISTS "
    "idx_stellar_objects_dec_ra_magnitude_has_spectra_has_photometry_spectral_type_name_target_id_id "
    "ON stellar_objects(dec, ra, magnitude, has_spectra, has_photometry, spectral_type, name, target_id, id)",
    """CREATE TABLE IF NOT EXISTS photometry_measurements (
  star_key INTEGER NOT NULL REFERENCES stellar_objects(star_key) ON DELETE CASCADE,
  frame_key INTEGER NOT NULL REFERENCES frames(frame_key) ON DELETE CASCADE,
  time_us INTEGER,
  time_bjd_tdb REAL NOT NULL,
  flux REAL, flux_normalized REAL, flux_detrended REAL, airmass REAL, magnitude REAL,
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
  self_determined_spectral_type TEXT NOT NULL DEFAULT '', self_determined_spectral_type_rms REAL,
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
  star_data_json TEXT NOT NULL,
  PRIMARY KEY (star_key, stack_key)
) WITHOUT ROWID""",
    "CREATE INDEX IF NOT EXISTS stack_detections_stack ON stack_detections(stack_key)",
)
"""The version 3 tables and indexes. Every statement can run again safely."""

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
    """Make sure the database uses the version 3 layout, creating it if new.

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
        If the database holds the old layout or a newer one. The message
        says which layout it found.
    """
    identity = _file_identity(database_path)
    if identity is not None and _ENSURED_DATABASES.get(database_path) == identity:
        return
    version = library_schema_version(connection)
    if version is not None and version != LIBRARY_SCHEMA_VERSION:
        raise LibrarySchemaError(
            f"The library database {database_path} uses storage layout version {version}; this "
            f"library reads and writes version {LIBRARY_SCHEMA_VERSION} only.",
            details={"database": database_path, "version": version},
        )
    create_library_tables(connection)
    identity = _file_identity(database_path)
    if identity is not None:
        with _ENSURED_LOCK:
            _ENSURED_DATABASES[database_path] = identity


def create_library_tables(connection: sqlite3.Connection) -> None:
    """Create the version 3 tables and record the version, then commit.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection with no transaction of its own in progress.
    """
    for statement in _SCHEMA_STATEMENTS:
        connection.execute(statement)
    _drop_removed_columns(connection)
    if connection.execute("SELECT COUNT(*) FROM library_schema").fetchone()[0] == 0:
        connection.execute("INSERT INTO library_schema (version) VALUES (?)", (LIBRARY_SCHEMA_VERSION,))
    connection.commit()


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


def open_library_database(database_path: str, *, read_only: bool = False) -> sqlite3.Connection:
    """Open the library database, checked to be in the version 3 layout.

    Parameters
    ----------
    database_path : `str`
        The database file.
    read_only : `bool`, optional
        Open the file read-only. The layout must then already be version 3.

    Returns
    -------
    connection : `sqlite3.Connection`
        The connection, with foreign keys switched on.

    Raises
    ------
    LibrarySchemaError
        If the database holds another layout.
    """
    if read_only:
        from urllib.parse import quote

        connection = sqlite3.connect(f"file:{quote(database_path)}?mode=ro", uri=True, timeout=30.0)
        connection.row_factory = sqlite3.Row
        version = library_schema_version(connection)
        if version != LIBRARY_SCHEMA_VERSION:
            connection.close()
            raise LibrarySchemaError(
                f"The library database {database_path} is not in storage layout version "
                f"{LIBRARY_SCHEMA_VERSION}.",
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

#: How a model field is kept in a column: as text, an enum's text, a 0/1
#: number, a floating-point number, a whole number, or JSON text.
_TEXT, _ENUM, _BOOL, _REAL, _INT, _JSON = "text", "enum", "bool", "real", "int", "json"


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
    ("name", "common_name", _TEXT),
    ("image_type", "image_type", _ENUM),
    ("ra", "ra", _TEXT),
    ("dec", "dec", _TEXT),
    ("position_unverified", "position_unverified", _BOOL),
    ("simbad_object_type", "simbad_object_type", _TEXT),
    ("major_axis_arcmin", "major_axis_arcmin", _REAL),
    ("field_of_view", "field_of_view", _TEXT),
    ("main_camera", "main_camera", _TEXT),
    ("main_scope", "main_scope", _TEXT),
    ("exposure_s", "exposure_s", _REAL),
    ("asteroid_detection_json", "asteroid_detection", _JSON),
))
"""The target's own columns. ``frames`` and ``stacks`` have tables."""

_TARGET_CHILD_FIELDS = frozenset({"frames", "stacks"})
"""Target fields kept in tables of their own."""

_FRAME_COLUMNS = _ColumnMap((
    ("path", "path", _TEXT),
    ("role", "role", _TEXT),
    ("filter", "filter", _ENUM),
    ("gain", "gain", _INT),
    ('"offset"', "offset", _INT),
    ("exposure_s", "exposure_s", _REAL),
    ("timestamp", "timestamp", _REAL),
    ("camera", "camera", _TEXT),
    ("telescope", "telescope", _TEXT),
    ("date", "date", _TEXT),
    ("pier_side", "pier_side", _TEXT),
    ("airmass", "airmass", _REAL),
    ("altitude_deg", "altitude_deg", _REAL),
    ("azimuth_deg", "azimuth_deg", _REAL),
    ("pixel_scale_arcsec", "pixel_scale_arcsec", _REAL),
    ("focal_length_mm", "focal_length_mm", _REAL),
    ("configuration_id", "configuration_id", _TEXT),
    ("binning", "binning", _INT),
    ("sensor_temperature_c", "sensor_temperature_c", _REAL),
    ("focuser_position", "focuser_position", _INT),
    ("focuser_temperature_c", "focuser_temperature_c", _REAL),
    ("file_size", "file_size", _INT),
    ("file_modified_ns", "file_modified_ns", _INT),
    ("header_fields_version", "header_fields_version", _INT),
    ("quality_measured_file_size", "quality_measured_file_size", _INT),
    ("quality_measured_file_modified_ns", "quality_measured_file_modified_ns", _INT),
    ("quality_measured_metric_set", "quality_measured_metric_set", _TEXT),
    ("measurements_json", "measurements", _JSON),
))
"""The frame record's columns."""

_STACK_COLUMNS = _ColumnMap((
    ("configuration_key", "configuration_key", _TEXT),
    ("filter", "filter", _TEXT),
    ("configuration_id", "configuration_id", _TEXT),
    ("camera", "camera", _TEXT),
    ("focal_length_mm", "focal_length_mm", _REAL),
    ("frames_stacked", "frames_stacked", _INT),
    ("stacked_image", "stacked_image", _TEXT),
    ("quality_json", "quality", _JSON),
))
"""The stack record's columns."""


def _dump_json(value: Any) -> str:
    """Write a field value (a model or plain data) as JSON text.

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
    if value is None:
        return None
    if kind == _BOOL:
        return bool(value)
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

    A new field of `Target`, `FrameRecord` or `StackConfigurationResult` is
    kept in ``extra_json`` until a column is added for it. The unit tests call
    this so a new field is noticed.

    Returns
    -------
    unmapped : `dict` [`str`, `list` [`str`]]
        For each model class name, the fields with no mapping. Empty lists
        when every field is mapped.
    """
    from astrometricslib.models.target import FrameRecord, StackConfigurationResult, Target

    return {
        "Target": sorted(set(Target.model_fields) - _TARGET_COLUMNS.field_names - _TARGET_CHILD_FIELDS),
        "FrameRecord": sorted(set(FrameRecord.model_fields) - _FRAME_COLUMNS.field_names),
        "StackConfigurationResult": sorted(
            set(StackConfigurationResult.model_fields) - _STACK_COLUMNS.field_names
        ),
    }


# ---------------------------------------------------------------------------
# Targets
# ---------------------------------------------------------------------------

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
        The column values of each stack, by (configuration key, filter).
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


def _stack_key(stack: Any) -> tuple[str, str]:
    """Give the key that names a stack within its target.

    Returns
    -------
    key : `tuple` [`str`, `str`]
        (configuration key, filter).
    """
    return (stack.configuration_key, stack.filter)


def _unique_stacks(target: Any) -> list[Any]:
    """Give the target's stacks with each key once, warning on a repeat.

    Returns
    -------
    stacks : `list` [`StackConfigurationResult`]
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
    """Give a target's own column values, the numeric position included.

    Returns
    -------
    values : `dict` [`str`, `Any`]
        The value of each target column.
    """
    values = _row_values(target, _TARGET_COLUMNS, skip=_TARGET_CHILD_FIELDS)
    for column, attribute in (("ra_deg", "ra_deg"), ("dec_deg", "dec_deg")):
        try:
            values[column] = float(getattr(target, attribute))
        except InvalidArgumentError, ValueError, TypeError:  # an unreadable position stays text only
            values[column] = None
    return values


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
        frames={frame.path: _row_values(frame, _FRAME_COLUMNS) for frame in frames},
        frame_order=[frame.path for frame in frames],
        stacks={_stack_key(stack): _row_values(stack, _STACK_COLUMNS) for stack in stacks},
        stack_order=[_stack_key(stack) for stack in stacks],
    )


_TARGET_WRITE_COLUMNS = (*_TARGET_COLUMNS.column_names, "ra_deg", "dec_deg")
"""The target columns a save writes (besides revision and update time)."""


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
        connection = self._connect()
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
            An open connection to a version 3 database.
        ids : `Sequence` [`str`] or `None`, optional
            The ids to read. Every target when `None`.

        Returns
        -------
        targets : `list` [`Target`]
            The targets found, in key order.
        """
        from astrometricslib.models.target import FrameRecord, StackConfigurationResult, Target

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
            payload = _payload(row, _TARGET_COLUMNS, Target)
            payload["frames"] = [
                _payload(frame_row, _FRAME_COLUMNS, FrameRecord) for frame_row in frames_by_target[key]
            ]
            payload["stacks"] = [
                _payload(stack_row, _STACK_COLUMNS, StackConfigurationResult)
                for stack_row in stacks_by_target[key]
            ]
            target = Target.model_validate(payload)
            for stack, stack_row in zip(target.stacks, stacks_by_target[key], strict=True):
                stack._detection_reader = _StackDetectionReader(database_file, int(stack_row["stack_key"]))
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
        connection = self._connect()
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
            for target in targets:
                to_save = target
                if merge_function is not None:
                    stored = self.load_with(connection, [target.id])
                    to_save = merge_function(stored[0] if stored else None, target)
                    if to_save is None:
                        continue
                target_key, revision = self.write_with(connection, to_save)
                saved.append((to_save, target_key, revision))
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
            ("configuration_key", "filter"),
            [_stack_key(stack) for stack in stacks],
        )
        frame_columns = list(_FRAME_COLUMNS.column_names)
        frame_update = ", ".join(f"{column} = excluded.{column}" for column in (*frame_columns, "position"))
        connection.executemany(
            f"INSERT INTO frames (target_key, position, {', '.join(frame_columns)}) "
            f"VALUES (?, ?, {', '.join('?' * len(frame_columns))}) "
            f"ON CONFLICT(target_key, path) DO UPDATE SET {frame_update}",
            (
                [target_key, position, *_row_values(frame, _FRAME_COLUMNS).values()]
                for position, frame in enumerate(frames)
            ),
        )
        stack_columns = list(_STACK_COLUMNS.column_names)
        stack_update = ", ".join(f"{column} = excluded.{column}" for column in (*stack_columns, "position"))
        connection.executemany(
            f"INSERT INTO stacks (target_key, position, {', '.join(stack_columns)}) "
            f"VALUES (?, ?, {', '.join('?' * len(stack_columns))}) "
            f"ON CONFLICT(target_key, configuration_key, filter) DO UPDATE SET {stack_update}",
            (
                [target_key, position, *_row_values(stack, _STACK_COLUMNS).values()]
                for position, stack in enumerate(stacks)
            ),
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
            items=[(frame.path, _row_values(frame, _FRAME_COLUMNS)) for frame in _unique_frames(target)],
            stored=baseline.frames,
            stored_order=baseline.frame_order,
            column_names=_FRAME_COLUMNS.column_names,
        )
        cls._write_child_changes(
            connection,
            table="stacks",
            key_columns=("configuration_key", "filter"),
            target_key=target_key,
            items=[
                (_stack_key(stack), _row_values(stack, _STACK_COLUMNS)) for stack in _unique_stacks(target)
            ],
            stored=baseline.stacks,
            stored_order=baseline.stack_order,
            column_names=_STACK_COLUMNS.column_names,
        )
        return target_key, stored_revision + 1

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

_STAR_FIELDS_HELD_IN_COLUMNS = (("name", "name"), ("ra", "ra"), ("dec", "dec"), ("magnitude", "magnitude"))
"""The star's own columns that also stand for a field of its stored record,
as (record key, column name)."""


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


def stellar_extra_columns(stellar_object: Any) -> dict[str, Any]:
    """Give the query columns of a star's row.

    Returns
    -------
    columns : `dict`
        The targets, name, position, brightness, data flags and spectral type.
    """
    target_ids = getattr(stellar_object, "target_ids", None)
    return {
        "target_id": ",".join(target_ids) if target_ids else None,
        "name": stellar_object.name,
        "ra": coerce_float(stellar_object.right_ascension),
        "dec": coerce_float(stellar_object.declination),
        "magnitude": coerce_float(getattr(stellar_object, "magnitude", None)),
        "has_spectra": int(stellar_object.has_spectra),
        "has_photometry": int(stellar_object.has_photometry),
        "spectral_type": stellar_object.spectral_type or "",
    }


def _column_gives_back(value: Any, column_value: Any) -> bool:
    """Tell whether a column holds a field's value exactly.

    Returns
    -------
    gives_back : `bool`
        `True` for the same text, or the same finite number of the same type.
    """
    if isinstance(value, str):
        return value == column_value
    if type(value) is float and math.isfinite(value):
        return column_value == value
    return False


@dataclass(frozen=True)
class _LightCurveField:
    """One per-point list of `PhotometryResult` and its column.

    Attributes
    ----------
    field_name : `str`
        The `PhotometryResult` field.
    alias : `str`
        Its stored key.
    column : `str`
        The ``photometry_measurements`` column.
    bit : `int`
        Its bit in ``light_curve_lists``.
    """

    field_name: str
    alias: str
    column: str
    bit: int


LIGHT_CURVE_FIELDS = (
    _LightCurveField("timestamps", "timestamps", "time_us", 1 << 0),
    _LightCurveField("fluxes", "fluxes", "flux", 1 << 1),
    _LightCurveField("fluxes_normalized", "fluxesNormalized", "flux_normalized", 1 << 2),
    _LightCurveField("fluxes_detrended", "fluxesDetrended", "flux_detrended", 1 << 3),
    _LightCurveField("airmasses", "airmasses", "airmass", 1 << 4),
    _LightCurveField("magnitudes", "magnitudes", "magnitude", 1 << 5),
    _LightCurveField("is_saturated", "isSaturated", "is_saturated", 1 << 6),
    _LightCurveField("flux_errors", "fluxErrors", "flux_error", 1 << 7),
    _LightCurveField("fluxes_normalized_errors", "fluxesNormalizedErrors", "flux_normalized_error", 1 << 8),
    _LightCurveField("fluxes_detrended_errors", "fluxesDetrendedErrors", "flux_detrended_error", 1 << 9),
    _LightCurveField("time_bjd_tdb", "timeBjdTdb", "time_bjd_tdb", 1 << 10),
)
"""The light-curve lists, each in a ``photometry_measurements`` column."""

_TIMES_ARE_AWARE_BIT = 1 << 16
"""Set in ``light_curve_lists`` when the timestamps carried a time zone (they
are kept in UTC and read back with the UTC zone)."""

_LENGTHS_KEY = "_lightCurveListLengths"
"""Key of the stored record that holds each list's length, written only when
the lists of one star differ in length (none do in practice)."""

_EPOCH = datetime(1970, 1, 1)
"""The zero of ``time_us``."""


def _time_to_microseconds(moment: datetime) -> int:
    """Count whole microseconds from 1970 to a moment, exactly.

    Parameters
    ----------
    moment : `datetime.datetime`
        A naive time, or an aware one (converted to UTC first).

    Returns
    -------
    microseconds : `int`
        The count.
    """
    if moment.tzinfo is not None:
        moment = moment.astimezone(UTC).replace(tzinfo=None)
    return (moment - _EPOCH) // timedelta(microseconds=1)


def _microseconds_to_time(microseconds: int, aware: bool) -> datetime:
    """Turn a ``time_us`` count back into a time.

    Parameters
    ----------
    microseconds : `int`
        The count.
    aware : `bool`
        Give a UTC-aware time.

    Returns
    -------
    moment : `datetime.datetime`
        The time.
    """
    moment = _EPOCH + timedelta(microseconds=int(microseconds))
    return moment.replace(tzinfo=UTC) if aware else moment


@dataclass
class _LightCurve:
    """A star's light-curve lists, laid out as one row of values per point.

    Attributes
    ----------
    point_count : `int`
        Rows (the length of the longest list).
    lists : `int`
        The ``light_curve_lists`` bit mask of the lists that are present.
    lengths : `dict` [`str`, `int`] or `None`
        Each list's length when they differ.
    rows : `list` [`tuple`]
        One tuple per point: one value per entry of `LIGHT_CURVE_FIELDS`, in
        that order. A missing number is `None` (NaN is stored as `None`).
    """

    point_count: int
    lists: int
    lengths: dict[str, int] | None
    rows: list[tuple[Any, ...]]


def _light_curve_of(photometry: Any) -> _LightCurve:
    """Lay out a star's light-curve lists as rows.

    Parameters
    ----------
    photometry : `PhotometryResult` or `None`
        The star's photometry.

    Returns
    -------
    light_curve : `_LightCurve`
        The rows to store.
    """
    if photometry is None:
        return _LightCurve(0, 0, None, [])
    present = [(spec, getattr(photometry, spec.field_name) or []) for spec in LIGHT_CURVE_FIELDS]
    present = [(spec, values) for spec, values in present if values]
    if not present:
        return _LightCurve(0, 0, None, [])
    point_count = max(len(values) for _, values in present)
    lists = 0
    lengths = {spec.alias: len(values) for spec, values in present}
    columns: list[list[Any]] = []
    for spec in LIGHT_CURVE_FIELDS:
        values = getattr(photometry, spec.field_name) or []
        if not values:
            columns.append([None] * point_count)
            continue
        lists |= spec.bit
        if spec.field_name == "timestamps":
            if any(moment.tzinfo is not None for moment in values):
                lists |= _TIMES_ARE_AWARE_BIT
            converted = [_time_to_microseconds(moment) for moment in values]
        elif spec.field_name == "is_saturated":
            converted = [int(bool(value)) for value in values]
        else:
            converted = [None if math.isnan(float(value)) else float(value) for value in values]
        columns.append(converted + [None] * (point_count - len(converted)))
    rows = [tuple(column[index] for column in columns) for index in range(point_count)]
    return _LightCurve(
        point_count,
        lists,
        lengths if len(set(lengths.values())) > 1 else None,
        rows,
    )


def _light_curve_lists_from_rows(
    rows: Sequence[Any], lists: int, lengths: dict[str, int] | None
) -> dict[str, list[Any]]:
    """Rebuild the light-curve lists from stored rows.

    Parameters
    ----------
    rows : `Sequence` [`sqlite3.Row`]
        The star's ``photometry_measurements`` rows in time order.
    lists : `int`
        The ``light_curve_lists`` bit mask.
    lengths : `dict` [`str`, `int`] or `None`
        Each list's length, when they differ.

    Returns
    -------
    values : `dict` [`str`, `list`]
        Each present list by its stored key. A missing (``NULL``) number in a
        present list reads as NaN, which is what was saved.
    """
    aware = bool(lists & _TIMES_ARE_AWARE_BIT)
    result: dict[str, list[Any]] = {}
    for spec in LIGHT_CURVE_FIELDS:
        if not lists & spec.bit:
            continue
        count = lengths.get(spec.alias, len(rows)) if lengths else len(rows)
        column = [row[spec.column] for row in rows[:count]]
        if spec.field_name == "timestamps":
            result[spec.alias] = [_microseconds_to_time(value, aware) for value in column]
        elif spec.field_name == "is_saturated":
            result[spec.alias] = [bool(value) for value in column]
        else:
            result[spec.alias] = [math.nan if value is None else value for value in column]
    return result


# ---------------------------------------------------------------------------
# Where a star's measurements belong: frames and stacks
# ---------------------------------------------------------------------------

_DETECTION_RECORD_KEYS = ("starData", "flux", "radiusPx")
"""The stored keys of the per-image detection values that leave the record.
The star's ``stack_detections`` row holds them, and
`CatalogAccess.read_star_radii` reads the radius from that row."""


@dataclass(frozen=True)
class StackReference:
    """Names one stack of one target.

    Attributes
    ----------
    target_id : `str`
        The target's id.
    configuration_key : `str`
        The stack's configuration key (camera and optic).
    filter : `str`
        The stack's filter.
    """

    target_id: str
    configuration_key: str
    filter: str


@dataclass(frozen=True, slots=True)
class LightCurveFrame:
    """Says which frame one light-curve point was measured on.

    A star read from the library carries one of these for each point, with
    the frame's key, so saving it again (even under another id) writes the
    same frames. A pipeline names a frame by its path.

    Attributes
    ----------
    frame_path : `str` or `None`
        The frame's path, as in the target's frame record.
    frame_key : `int` or `None`
        The frame row's key. Used before ``frame_path`` when set.
    target_id : `str` or `None`
        The target that holds the frame record. Needed only when the same
        path is recorded in more than one target.
    session_id : `str` or `None`
        The observing session of the measurement.
    channel : `str` or `None`
        The Bayer channel of a color camera's measurement.
    nonlinear : `bool` or `None`
        Whether the measurement reached the camera's nonlinear range.
    job_id : `str` or `None`
        The job that made the measurement. The star's photometry job is used
        when this is `None`.
    time_us : `int` or `None`
        The point's time in microseconds, set when the star is read. A save
        refuses a point whose time no longer matches, so edited lists cannot
        be written against the wrong frames.
    """

    frame_path: str | None = None
    frame_key: int | None = None
    target_id: str | None = None
    session_id: str | None = None
    channel: str | None = None
    nonlinear: bool | None = None
    job_id: str | None = None
    time_us: int | None = None


_LIGHT_CURVE_FRAMES_ATTRIBUTE = "_light_curve_frames"
"""Set (in the star's ``__dict__``) to the `LightCurveFrame` of each point,
in the order of the point lists."""

_SPECTRUM_STACK_ATTRIBUTE = "_spectrum_stack"
"""Set (in the star's ``__dict__``) to the stack its spectrum belongs to: a
`StackReference`, or the ``stack_key`` the star was read with."""

_DETECTION_STACK_ATTRIBUTE = "_detection_stack"
"""Set (in the star's ``__dict__``) to the stack its detection values belong
to: a `StackReference`, or the ``stack_key`` the star was read with."""

_WRITE_CONTEXT_ATTRIBUTES = {
    "light_curve": _LIGHT_CURVE_FRAMES_ATTRIBUTE,
    "spectrum": _SPECTRUM_STACK_ATTRIBUTE,
    "detections": _DETECTION_STACK_ATTRIBUTE,
}
"""The three kinds of write context and the attribute that holds each."""


def attach_light_curve_frames(star: Any, frames: Sequence[LightCurveFrame]) -> None:
    """Say which frame each light-curve point of a star was measured on.

    The store keeps one row per star and frame, so a star saved with a light
    curve needs this (or points that were read from the library).

    Parameters
    ----------
    star : `StellarObject`
        The star.
    frames : `Sequence` [`LightCurveFrame`]
        One entry per point, in the order of the star's point lists.
    """
    star.__dict__[_LIGHT_CURVE_FRAMES_ATTRIBUTE] = list(frames)


def attach_spectrum_stack(star: Any, stack: StackReference | int) -> None:
    """Say which stack a star's spectrum was extracted from.

    Parameters
    ----------
    star : `StellarObject`
        The star.
    stack : `StackReference` or `int`
        The stack, or its ``stack_key``.
    """
    star.__dict__[_SPECTRUM_STACK_ATTRIBUTE] = stack


def attach_detection_stack(star: Any, stack: StackReference | int) -> None:
    """Say which stack a star's pixel position, flux and radius were found in.

    Parameters
    ----------
    star : `StellarObject`
        The star.
    stack : `StackReference` or `int`
        The stack, or its ``stack_key``.
    """
    star.__dict__[_DETECTION_STACK_ATTRIBUTE] = stack


def copy_write_context(source: Any, destination: Any, parts: Iterable[str]) -> None:
    """Hand the write context of one star object to another.

    A merge rule that moves a result from the star a run made onto the star
    read from the library calls this, so the store still knows which frames
    or stack the result belongs to.

    Parameters
    ----------
    source : `StellarObject`
        The star that carries the context.
    destination : `StellarObject`
        The star that takes it. Its own context for that part is dropped when
        the source has none.
    parts : `Iterable` [`str`]
        Any of ``"light_curve"``, ``"spectrum"`` and ``"detections"``.
    """
    for part in parts:
        attribute = _WRITE_CONTEXT_ATTRIBUTES[part]
        if attribute in source.__dict__:
            destination.__dict__[attribute] = source.__dict__[attribute]
        else:
            destination.__dict__.pop(attribute, None)


def _stack_choice(
    connection: sqlite3.Connection, star: Any, attribute: str, *, spectral: bool
) -> tuple[int, str, str] | None:
    """Work out the stack a star's spectrum or detection values belong to.

    The star's own mark (`attach_spectrum_stack` or `attach_detection_stack`,
    or the key it was read with) decides. Without one, the last target of the
    star is used when it has exactly one stack of the right kind (a spectral
    stack for a spectrum, any other for detections). Nothing is guessed
    beyond that.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        The connection whose transaction holds the write.
    star : `StellarObject`
        The star.
    attribute : `str`
        `_SPECTRUM_STACK_ATTRIBUTE` or `_DETECTION_STACK_ATTRIBUTE`.
    spectral : `bool`
        Whether the stack must be a spectral one (`True`) or not (`False`).

    Returns
    -------
    choice : `tuple` [`int`, `str`, `str`] or `None`
        (stack key, target id, configuration key), or `None` when no stack is
        named and none can be chosen.

    Raises
    ------
    StorageError
        If the star's mark names a stack that the library does not hold.
    """
    mark = star.__dict__.get(attribute)
    query = (
        "SELECT s.stack_key, t.id, s.configuration_key, s.filter FROM stacks s "
        "JOIN targets t USING (target_key) "
    )
    if isinstance(mark, int):
        row = connection.execute(query + "WHERE s.stack_key = ?", (mark,)).fetchone()
        if row is not None:
            return int(row[0]), str(row[1]), str(row[2])
    elif isinstance(mark, StackReference):
        row = connection.execute(
            query + "WHERE t.id = ? AND s.configuration_key = ? AND s.filter = ?",
            (mark.target_id, mark.configuration_key, mark.filter),
        ).fetchone()
        if row is None:
            raise StorageError(
                f"Star {star.id!r} names the stack {mark.configuration_key!r} / {mark.filter!r} of target "
                f"{mark.target_id!r}, but the library has no such stack.",
                details={"star_id": star.id, "stack": str(mark)},
            )
        return int(row[0]), str(row[1]), str(row[2])
    target_ids = getattr(star, "target_ids", None) or []
    if not target_ids:
        return None
    from astrometricslib.utilities.frame_identity import frame_is_spectral

    candidates = [
        (int(row[0]), str(row[1]), str(row[2]))
        for row in connection.execute(query + "WHERE t.id = ? ORDER BY s.position", (target_ids[-1],))
        if frame_is_spectral({"filter": row[3]}) is spectral
    ]
    return candidates[0] if len(candidates) == 1 else None


def stellar_storage_payload(stellar_object: Any, *, detections_stored: bool = False) -> dict[str, Any]:
    """Build the record saved in a star's ``data_json``.

    The record keeps only what reading the row back needs: a field at its
    default is left out, the values worked out from other fields are left
    out, and so are the id, name, position, brightness and targets when the
    row's own columns give them back exactly. The light-curve points
    (``photometry_measurements``) and the spectrum (``spectra`` and its FITS
    file) are kept in their own tables, so they are left out too. A
    ``spectroscopy`` that is `None` is kept, so it reads back as `None`.
    The per-image detection values (``starData``, ``flux`` and ``radiusPx``;
    see `_DETECTION_RECORD_KEYS`) are left out too when ``detections_stored``
    says a ``stack_detections`` row holds them; with no stack known for them
    they stay in the record.

    Parameters
    ----------
    stellar_object : `StellarObject`
        The star to save.
    detections_stored : `bool`, optional
        Whether the detection values go to ``stack_detections``.

    Returns
    -------
    payload : `dict`
        The record, keyed by the field aliases.

    Raises
    ------
    InvalidArgumentError
        If the star was read without its light curve: saving it would erase
        the stored points.
    """
    if not getattr(stellar_object, "light_curves_included", True):
        raise InvalidArgumentError(
            f"Star {stellar_object.id!r} was read without its light curve, so saving it would erase the "
            "light curve. Read it with include=['light_curves'] first.",
            details={"star_id": stellar_object.id},
        )
    payload = stellar_object.model_dump(
        mode="python", by_alias=True, exclude_defaults=True, exclude_computed_fields=True
    )
    payload.pop("id", None)
    columns = stellar_extra_columns(stellar_object)
    for key, column in _STAR_FIELDS_HELD_IN_COLUMNS:
        if key in payload and _column_gives_back(payload[key], columns[column]):
            del payload[key]
    target_ids = payload.get("targetIds")
    if target_ids is not None and split_target_ids(columns["target_id"]) == target_ids:
        del payload["targetIds"]
    photometry = payload.get("photometry")
    if isinstance(photometry, dict):
        for spec in LIGHT_CURVE_FIELDS:
            photometry.pop(spec.alias, None)
    if payload.get("spectroscopy", 0) is not None:
        payload.pop("spectroscopy", None)
    if detections_stored:
        for key in _DETECTION_RECORD_KEYS:
            payload.pop(key, None)
    # The catalog values are not part of `model_dump` (the other new parts
    # are read from their own tables), so they are written by name.
    catalog = getattr(stellar_object, "catalog", None)
    if catalog is not None:
        payload["catalog"] = catalog.model_dump(mode="json")
    return payload


_POINT_CONTEXT_COLUMNS = (
    "exposure_s",
    "session_id",
    "configuration_id",
    "filter",
    "channel",
    "job_id",
    "nonlinear",
)
"""The ``photometry_measurements`` columns that describe the frame and the
measurement rather than hold a value of the light curve."""


def _merge_list_masks(stored: int, supplied: int) -> int:
    """Combine the stored and the supplied ``light_curve_lists`` masks.

    Parameters
    ----------
    stored : `int`
        The mask of the points already stored.
    supplied : `int`
        The mask of the lists a save brings.

    Returns
    -------
    mask : `int`
        A list is present when either side has it.
    """
    return stored | supplied


def _upsert_points(
    connection: sqlite3.Connection, star: Any, star_key: int, light_curve: _LightCurve
) -> None:
    """Write the points of a light curve, one row per frame, changed rows only.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        The connection whose transaction holds the write.
    star : `StellarObject`
        The star.
    star_key : `int`
        Its row key.
    light_curve : `_LightCurve`
        The points to write (at least one).

    Raises
    ------
    StorageError
        If a point has no frame the library can name, a point has no
        ``time_bjd_tdb``, or two points name one frame.
    """
    value_columns = [spec.column for spec in LIGHT_CURVE_FIELDS]
    all_columns = ["frame_key", *value_columns, *_POINT_CONTEXT_COLUMNS]
    stored_by_frame = {
        row[0]: tuple(row)
        for row in connection.execute(
            f"SELECT {', '.join(all_columns)} FROM photometry_measurements WHERE star_key = ?", (star_key,)
        )
    }
    frame_by_time = {
        values[1]: frame_key for frame_key, values in stored_by_frame.items() if values[1] is not None
    }
    time_position = value_columns.index("time_us")
    bjd_position = value_columns.index("time_bjd_tdb")
    contexts = star.__dict__.get(_LIGHT_CURVE_FRAMES_ATTRIBUTE)
    frame_cache: dict[tuple[Any, ...], tuple[int, float, str, str | None] | None] = {}
    time_cache: dict[int, tuple[int, tuple[Any, ...]] | None] = {}
    job_id = getattr(star.photometry, "generated_by_job_id", None)
    rows_to_write: list[tuple[Any, ...]] = []
    seen_frames: set[int] = set()
    unresolved = 0
    for index, values in enumerate(light_curve.rows):
        if values[bjd_position] is None:
            raise StorageError(
                f"Cannot save the light curve of star {star.id!r}: point {index} has no time_bjd_tdb, which "
                "every stored point needs.",
                details={"star_id": star.id, "point": index},
            )
        context = contexts[index] if contexts is not None and index < len(contexts) else None
        if (
            context is not None
            and context.time_us is not None
            and values[time_position] is not None
            and context.time_us != values[time_position]
        ):
            # The lists were changed after the read (points removed or joined
            # in from another star), so this frame is not this point's. The
            # point's own time still finds its frame below.
            context = None
        if context is not None:
            frame = _frame_row(connection, star, context, frame_cache)
            if frame is None:
                unresolved += 1
                continue
            extras = (
                frame[1],
                context.session_id,
                frame[3],
                frame[2],
                context.channel,
                context.job_id or job_id,
                None if context.nonlinear is None else int(context.nonlinear),
            )
            frame_key = frame[0]
        else:
            frame_key = (
                frame_by_time.get(values[time_position]) if values[time_position] is not None else None
            )
            if frame_key is not None:
                extras = stored_by_frame[frame_key][1 + len(value_columns) :]
            else:
                other = _row_of_other_star_at_time(connection, star, values[time_position], time_cache)
                if other is None:
                    unresolved += 1
                    continue
                frame_key, extras = other
        if frame_key in seen_frames:
            raise StorageError(
                f"Cannot save the light curve of star {star.id!r}: two points are on one frame (frame key "
                f"{frame_key}).",
                details={"star_id": star.id, "frame_key": frame_key},
            )
        seen_frames.add(frame_key)
        row = (frame_key, *values, *extras)
        if stored_by_frame.get(frame_key) != row:
            rows_to_write.append(row)
    if unresolved:
        raise StorageError(
            f"Cannot save the light curve of star {star.id!r}: {unresolved} of "
            f"{light_curve.point_count} points have no frame of the library. Name the frames with "
            "attach_light_curve_frames.",
            details={"star_id": star.id, "points_without_frame": unresolved},
        )
    update = ", ".join(f"{column} = excluded.{column}" for column in all_columns[1:])
    connection.executemany(
        f"INSERT INTO photometry_measurements (star_key, {', '.join(all_columns)}) "
        f"VALUES (?, {', '.join('?' * len(all_columns))}) "
        f"ON CONFLICT(star_key, frame_key) DO UPDATE SET {update}",
        ((star_key, *row) for row in rows_to_write),
    )


def _row_of_other_star_at_time(
    connection: sqlite3.Connection,
    star: Any,
    time_us: int | None,
    cache: dict[int, tuple[int, tuple[Any, ...]] | None],
) -> tuple[int, tuple[Any, ...]] | None:
    """Find the frame of a point from a point of another star at the same time.

    A star made by joining two stored stars (see `merge_cluster`) carries
    points from both, and the join does not keep their frames. The library
    still knows them: another star has a point at the same time, in a frame of
    one of this star's targets. Two frames of one target never start at the
    same instant, so one such frame names the point's frame. Nothing is
    guessed: no match, or frames that differ, gives `None`.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        The connection whose transaction holds the write.
    star : `StellarObject`
        The star (its targets say which frames are possible).
    time_us : `int` or `None`
        The point's time in microseconds.
    cache : `dict`
        Answers already found, by time. Changed in place.

    Returns
    -------
    match : `tuple` or `None`
        (frame key, the context values of that row as in
        `_POINT_CONTEXT_COLUMNS`), or `None`.
    """
    if time_us is None:
        return None
    if time_us in cache:
        return cache[time_us]
    target_ids = list(getattr(star, "target_ids", None) or [])
    marks = ",".join("?" * len(target_ids))
    rows = connection.execute(
        "SELECT DISTINCT p.frame_key, p.exposure_s, p.session_id, p.configuration_id, p.filter, p.channel, "
        "p.job_id, p.nonlinear FROM photometry_measurements p JOIN frames f USING (frame_key) "
        f"JOIN targets t USING (target_key) WHERE p.time_us = ? AND t.id IN ({marks})",
        [time_us, *target_ids],
    ).fetchall()
    found = (int(rows[0][0]), tuple(rows[0][1:])) if len({row[0] for row in rows}) == 1 else None
    cache[time_us] = found
    return found


def _frame_row(
    connection: sqlite3.Connection,
    star: Any,
    context: LightCurveFrame,
    cache: dict[tuple[Any, ...], tuple[int, float, str, str | None] | None],
) -> tuple[int, float, str, str | None] | None:
    """Find the frame row a light-curve point was measured on.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection.
    star : `StellarObject`
        The star (its targets narrow a path that more than one target holds).
    context : `LightCurveFrame`
        The frame the point names (by key, else by path).
    cache : `dict`
        Answers already found, by (target id, path). Changed in place.

    Returns
    -------
    frame : `tuple` or `None`
        (frame key, exposure in seconds, filter, configuration id), or `None`
        when the library has no such frame.

    Raises
    ------
    StorageError
        If the path is held by several targets and the star's targets do not
        pick one.
    """
    cache_key = (context.frame_key, context.target_id, context.frame_path)
    if cache_key in cache:
        return cache[cache_key]
    select = (
        "SELECT f.frame_key, f.exposure_s, f.filter, f.configuration_id, t.id FROM frames f "
        "JOIN targets t USING (target_key) "
    )
    if context.frame_key is not None:
        rows = connection.execute(select + "WHERE f.frame_key = ?", (context.frame_key,)).fetchall()
    elif context.frame_path is not None:
        rows = connection.execute(select + "WHERE f.path = ?", (context.frame_path,)).fetchall()
    else:
        rows = []
    if context.target_id is not None:
        rows = [row for row in rows if row[4] == context.target_id]
    elif len(rows) > 1:
        own = [row for row in rows if row[4] in (getattr(star, "target_ids", None) or [])]
        rows = own if len(own) == 1 else rows
    if len(rows) > 1:
        raise StorageError(
            f"The frame {context.frame_path!r} belongs to several targets; name the target.",
            details={"frame_path": context.frame_path},
        )
    found = (int(rows[0][0]), float(rows[0][1]), str(rows[0][2]), rows[0][3]) if rows else None
    cache[cache_key] = found
    return found


def _fill_from_columns(payload: dict[str, Any], columns: dict[str, Any]) -> dict[str, Any]:
    """Put back the fields a record left out because its columns hold them.

    Parameters
    ----------
    payload : `dict`
        The parsed record. It is changed in place.
    columns : `dict`
        The row's values for `STAR_RECORD_COLUMNS`.

    Returns
    -------
    payload : `dict`
        The same dict.
    """
    payload.setdefault("id", columns["id"])
    for key, column in _STAR_FIELDS_HELD_IN_COLUMNS:
        if key not in payload and columns.get(column) is not None:
            payload[key] = columns[column]
    if "targetIds" not in payload:
        payload["targetIds"] = split_target_ids(columns.get("target_id"))
    return payload


# ---------------------------------------------------------------------------
# Spectra
# ---------------------------------------------------------------------------

SPECTRUM_ARRAY_COLUMNS = (
    ("wavelengths_angstrom", "wavelengthsAngstrom", "WAVELENGTH"),
    ("intensities", "intensities", "FLUX"),
    ("intensity_errors", "intensityErrors", "FLUX_ERR"),
    ("quantum_efficiency_corrected_intensities", "quantumEfficiencyCorrectedIntensities", "FLUX_QE"),
    ("response_corrected_intensities", "responseCorrectedIntensities", "FLUX_RESP"),
    ("response_corrected_intensity_errors", "responseCorrectedIntensityErrors", "FLUX_RESP_ERR"),
    ("trail_centerline_px", "trailCenterlinePx", "TRAIL_Y"),
    ("trail_width_px", "trailWidthPx", "TRAIL_WIDTH"),
    ("second_order_blue_to_red_ratio", "secondOrderBlueToRedRatio", "ORDER2_RATIO"),
    ("neighbor_wing_fraction", "neighborWingFraction", "WING_FRACTION"),
)
"""The spectrum arrays kept in the FITS file: (field, stored key, column)."""

SPECTRUM_FILE_SCHEMA = 1
"""The ``SCHEMA`` card of a spectrum file."""

_SPECTRUM_EXTENSION = "SPECTRUM"
"""The name of the FITS table that holds the arrays."""


@dataclass
class _SpectrumParts:
    """A star's spectrum split into what the row and the file keep.

    Attributes
    ----------
    result : `dict` [`str`, `Any`]
        The stored spectroscopy record without the file's arrays.
    arrays : `dict` [`str`, `list` [`float`]]
        The file's columns (FITS name -> values), all the same length.
    empty_columns : `list` [`str`]
        Arrays that are present but empty.
    digest : `str`
        A hash of the star id and the arrays.
    """

    result: dict[str, Any]
    arrays: dict[str, list[float]]
    empty_columns: list[str]
    digest: str


def _spectrum_parts(star_id: str, spectroscopy_record: dict[str, Any]) -> _SpectrumParts:
    """Split a stored spectroscopy record into its row part and its arrays.

    An array goes to the file when it is not empty and has the table's
    length (the wavelength count, or the longest array). An empty array is
    listed in ``EMPTYCOL``. An array of another length stays in the row.

    Parameters
    ----------
    star_id : `str`
        The star's id (part of the hash, so two stars never share a file).
    spectroscopy_record : `dict` [`str`, `Any`]
        The star's stored spectroscopy record (aliases as keys).

    Returns
    -------
    parts : `_SpectrumParts`
        The split.
    """
    result = dict(spectroscopy_record)
    present = {
        alias: result[alias] for _, alias, _ in SPECTRUM_ARRAY_COLUMNS if isinstance(result.get(alias), list)
    }
    wavelengths = present.get("wavelengthsAngstrom") or []
    length = len(wavelengths) or max((len(values) for values in present.values()), default=0)
    arrays: dict[str, list[float]] = {}
    empty_columns: list[str] = []
    for _, alias, column in SPECTRUM_ARRAY_COLUMNS:
        values = present.get(alias)
        if values is None:
            continue
        if not values:
            empty_columns.append(column)
            result.pop(alias)
        elif len(values) == length:
            arrays[column] = [float(value) for value in values]
            result.pop(alias)
    hasher = hashlib.sha256(star_id.encode("utf-8"))
    for column in sorted(arrays):
        hasher.update(column.encode("ascii"))
        hasher.update(np.asarray(arrays[column], dtype=np.float64).tobytes())
    hasher.update(repr(sorted(empty_columns)).encode("ascii"))
    return _SpectrumParts(result, arrays, empty_columns, hasher.hexdigest())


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
    configuration_key: str | None,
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
    star_id, target_id, configuration_key, job_id : `str` or `None`
        Written into the primary header.

    Returns
    -------
    sha256 : `str`
        The hash of the written file.
    """
    from astrometricslib._internal.drivers.fits_access import write_table_file

    os.makedirs(os.path.dirname(path), exist_ok=True)
    header = {
        "STARID": _ascii_card(star_id),
        "TARGET": _ascii_card(target_id or ""),
        "CONFKEY": _ascii_card(configuration_key or ""),
        "JOBID": _ascii_card(job_id or ""),
        "DATE": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S"),
        "SCHEMA": SPECTRUM_FILE_SCHEMA,
        "EMPTYCOL": ",".join(empty_columns),
    }
    temporary = f"{path}.tmp{os.getpid()}"
    try:
        with open(temporary, "wb") as handle:
            write_table_file(
                handle,
                {name: np.asarray(values, dtype=np.float64) for name, values in arrays.items()},
                header,
                _SPECTRUM_EXTENSION,
            )
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def read_spectrum_file(path: str) -> dict[str, list[float]]:
    """Read the arrays of a spectrum file.

    Parameters
    ----------
    path : `str`
        The file.

    Returns
    -------
    arrays : `dict` [`str`, `list` [`float`]]
        Each stored array by its spectroscopy key (alias); an array listed in
        ``EMPTYCOL`` is an empty list. A missing or damaged file raises
        one of `FITS_READ_ERRORS` (an `OSError` for a missing file).
    """
    from astrometricslib._internal.drivers.fits_access import read_table_file

    header, columns = read_table_file(path, _SPECTRUM_EXTENSION)
    by_column = {column: alias for _, alias, column in SPECTRUM_ARRAY_COLUMNS}
    arrays = {by_column[name]: values.tolist() for name, values in columns.items() if name in by_column}
    for name in str(header.get("EMPTYCOL", "") or "").split(","):
        if name in by_column:
            arrays[by_column[name]] = []
    return arrays


_MISSING_SPECTRUM_ATTRIBUTE = "_missing_spectrum_file"
"""Set (in the star's ``__dict__``) when the star was read but its spectrum
file was missing, so a save keeps the stored spectrum instead of erasing it."""


# ---------------------------------------------------------------------------
# The star's approved record parts (issue #239, step 3f)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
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
    """

    database_path: str
    stacks_path: str | None
    star_key: int
    star_id: str

    def __call__(self) -> dict[str, Any]:
        """Read the star's light curve and spectra.

        Returns
        -------
        parts : `dict` [`str`, `Any`]
            ``light_curve`` (a `TimeSeries`, or `None` when none is stored)
            and ``spectra`` (a list of `StellarSpectrum`, empty when none is
            stored).
        """
        connection = open_library_database(self.database_path, read_only=True)
        try:
            return {
                "light_curve": self._light_curve(connection),
                "spectra": self._spectra(connection),
            }
        finally:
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
            "WHERE m.star_key = ? ORDER BY m.time_us, m.frame_key",
            (self.star_key,),
        ).fetchall()
        return _light_curve_from_rows(rows)

    def _spectra(self, connection: sqlite3.Connection) -> list[Any]:
        """Build one `StellarSpectrum` for each stored spectrum of the star.

        The arrays come from each spectrum's FITS file. A spectrum whose
        file is missing or unreadable is left out, with a warning.

        Parameters
        ----------
        connection : `sqlite3.Connection`
            An open connection.

        Returns
        -------
        spectra : `list` [`StellarSpectrum`]
            The spectra, oldest first.
        """
        from astrometricslib.models.stellar_source import SpectroscopyResult
        from astrometricslib.models.stellar_spectrum import LegacySpectrumContext, _from_legacy

        store = StarStore(self.database_path, self.stacks_path)
        spectra = []
        for row in connection.execute(
            "SELECT sp.*, s.configuration_id AS stack_configuration_id, s.configuration_key, "
            "s.filter AS stack_filter, s.camera AS stack_camera, t.id AS target_text FROM spectra sp "
            "JOIN stacks s ON s.stack_key = sp.stack_key JOIN targets t ON t.target_key = s.target_key "
            "WHERE sp.star_key = ? ORDER BY sp.updated_at, sp.spectrum_key",
            (self.star_key,),
        ):
            record, _missing = store._spectroscopy_record(self.star_id, row)
            spectroscopy = SpectroscopyResult.model_validate(record)
            context = LegacySpectrumContext(
                target_id=row["target_text"],
                configuration_id=row["stack_configuration_id"] or row["configuration_key"],
                filter=row["stack_filter"],
                job_id=row["generated_by_job_id"] or "",
                instrument_camera_name=row["stack_camera"] or None,
            )
            try:
                spectra.append(_from_legacy(spectroscopy, context))
            except ValueError:
                logger.warning(
                    "Star %s has a spectrum row for stack %s with no readable arrays; it is left out of "
                    "`spectra`.",
                    self.star_id,
                    row["stack_key"],
                )
        return spectra


_UNIX_EPOCH_TEXT = "unix"
"""The `astropy.time.Time` format of a frame's ``timestamp`` column (seconds
since 1970, UTC)."""


def _stack_epochs(connection: sqlite3.Connection, stack_keys: Iterable[int]) -> dict[int, float]:
    """Give the time our measurement of each stack was made.

    The time is the mean ``timestamp`` of the target's light frames shot with
    the stack's setup (its configuration, or its camera when the stack has no
    configuration). The filter is not compared: the proper motion of a star
    moves it by far less than the plate solution's error over a night.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection.
    stack_keys : `Iterable` [`int`]
        The stacks to look up.

    Returns
    -------
    epochs : `dict` [`int`, `float`]
        The mean time of each stack that has timed frames, in seconds since
        1970 (UTC).
    """
    keys = sorted(set(stack_keys))
    epochs: dict[int, float] = {}
    for start in range(0, len(keys), _IDS_PER_QUERY):
        chunk = keys[start : start + _IDS_PER_QUERY]
        for row in connection.execute(
            "SELECT s.stack_key, AVG(f.timestamp) AS epoch FROM stacks s JOIN frames f "
            "ON f.target_key = s.target_key AND UPPER(f.role) = 'LIGHT' AND f.timestamp IS NOT NULL "
            "AND ((s.configuration_id IS NOT NULL AND f.configuration_id = s.configuration_id) "
            "OR (s.configuration_id IS NULL AND f.camera = s.camera)) "
            f"WHERE s.stack_key IN ({','.join('?' * len(chunk))}) GROUP BY s.stack_key",
            chunk,
        ):
            if row["epoch"] is not None:
                epochs[int(row["stack_key"])] = float(row["epoch"])
    return epochs


def _batch_positions(ra_deg: list[float], dec_deg: list[float], epochs: Time | None) -> SkyCoord | None:
    """Build many sky positions in one step.

    Building one `SkyCoord` for each star costs far more than building one
    array of positions and picking each star's out of it.

    Parameters
    ----------
    ra_deg, dec_deg : `list` [`float`]
        The positions in degrees (ICRS).
    epochs : `astropy.time.Time` or `None`
        The ``obstime`` of each position, or one time for all, or `None`.

    Returns
    -------
    positions : `astropy.coordinates.SkyCoord` or `None`
        The positions, `None` when there are none.
    """
    if not ra_deg:
        return None
    from astropy import units as u

    return SkyCoord(np.array(ra_deg) * u.deg, np.array(dec_deg) * u.deg, obstime=epochs)


def _usable_position(star: Any) -> tuple[float, float] | None:
    """Read a star's right ascension and declination if both are sound.

    Parameters
    ----------
    star : `StellarObject`
        The star.

    Returns
    -------
    position : `tuple` [`float`, `float`] or `None`
        ``(ra, dec)`` in degrees, `None` when the star has no usable position.
    """
    ra = coerce_float(star.right_ascension)
    dec = coerce_float(star.declination)
    if ra is None or dec is None or not (math.isfinite(ra) and math.isfinite(dec)) or abs(dec) > 90.0:
        return None
    return ra, dec


def _attach_positions(
    stars: Sequence[Any], detections: dict[int, Any], star_keys: Sequence[int], epochs: dict[int, float]
) -> None:
    """Give each star its measured position (`sky`) and its `catalog` values.

    A star whose record holds a stored ``catalog`` (written by a run since
    #239 step 3f) keeps the position we measured in its right ascension and
    declination. An older catalog-identified star holds the catalog's
    position there and no position of ours, so its ``sky`` stays `None`, and
    its ``catalog`` is built from the old fields. A star no catalog named has
    only the position we measured.

    The positions are built in batches, not one `SkyCoord` per star.

    Parameters
    ----------
    stars : `Sequence` [`StellarObject`]
        The stars, changed in place.
    detections : `dict` [`int`, `sqlite3.Row`]
        Each star's detection row by star key.
    star_keys : `Sequence` [`int`]
        The ``star_key`` of each star, in the order of ``stars``.
    epochs : `dict` [`int`, `float`]
        The time of our measurement of each stack (see `_stack_epochs`).
    """
    from astrometricslib.models.catalog_values import (
        _GAIA_EPOCH,
        _SIMBAD_EPOCH,
        _from_legacy,
        _is_gaia_star,
    )

    measured: list[tuple[Any, float, float, float | None]] = []
    legacy: list[tuple[Any, float, float, bool]] = []
    for star, star_key in zip(stars, star_keys, strict=True):
        position = _usable_position(star)
        if position is None:
            continue
        if star.catalog is not None or not star.is_catalog_identified:
            detection = detections.get(star_key)
            epoch = epochs.get(int(detection["stack_key"])) if detection is not None else None
            measured.append((star, position[0], position[1], epoch))
        else:
            legacy.append((star, position[0], position[1], _is_gaia_star(star)))

    timed = [entry for entry in measured if entry[3] is not None]
    untimed = [entry for entry in measured if entry[3] is None]
    timed_positions = _batch_positions(
        [e[1] for e in timed],
        [e[2] for e in timed],
        Time([e[3] for e in timed], format=_UNIX_EPOCH_TEXT) if timed else None,
    )
    untimed_positions = _batch_positions([e[1] for e in untimed], [e[2] for e in untimed], None)
    for index, entry in enumerate(timed):
        entry[0].__dict__["sky"] = timed_positions[index]
    for index, entry in enumerate(untimed):
        entry[0].__dict__["sky"] = untimed_positions[index]

    for is_gaia, epoch in ((True, _GAIA_EPOCH), (False, _SIMBAD_EPOCH)):
        group = [entry for entry in legacy if entry[3] is is_gaia]
        positions = _batch_positions([e[1] for e in group], [e[2] for e in group], epoch)
        for index, entry in enumerate(group):
            entry[0].__dict__["catalog"] = _from_legacy(entry[0], catalog_sky=positions[index])

    for star in stars:
        catalog = star.catalog
        quality = star.catalog_match_quality
        if catalog is not None and not catalog.job_id and quality is not None:
            # The astrometry run stamps the match with its job; the same job
            # found the catalog values and our position.
            star.__dict__["catalog"] = catalog.model_copy(
                update={"job_id": quality.generated_by_job_id or ""}
            )
        if star.sky is not None and quality is not None and not star.sky_job_id:
            star.__dict__["sky_job_id"] = quality.generated_by_job_id or ""


def _variability_of(star: Any, groups: Sequence[Any]) -> list[Any]:
    """Build a star's `variability` list from its photometry result.

    Today's result holds one set of variability numbers for the whole star.
    The setup and filter come from the frames the light curve was measured
    on; the point count and time span come from the measurement rows.

    Parameters
    ----------
    star : `StellarObject`
        The star.
    groups : `Sequence` [`sqlite3.Row`]
        The star's measurement rows grouped by setup and filter, each with
        ``configuration_id``, ``filter``, ``point_count``, ``first_time`` and
        ``last_time``.

    Returns
    -------
    variability : `list` [`Variability`]
        One record, or none when the star has no light curve.
    """
    if not groups or star.photometry is None:
        return []
    from astrometricslib.models.light_curve import _LightCurvePoint, _variability_from_legacy

    contexts = [_LightCurvePoint(configuration_id=g["configuration_id"], filter=g["filter"]) for g in groups]
    records = _variability_from_legacy(star.photometry, contexts)
    point_count = sum(int(g["point_count"]) for g in groups)
    first = min(float(g["first_time"]) for g in groups)
    last = max(float(g["last_time"]) for g in groups)
    return [
        record.model_copy(
            update={"point_count": point_count, "time_span_days": last - first if point_count > 1 else None}
        )
        for record in records
    ]


# ---------------------------------------------------------------------------
# Stars: the store
# ---------------------------------------------------------------------------


class StarStore:
    """Reads and saves stars with their light curves and spectra.

    Parameters
    ----------
    database_path : `str`
        The library database file.
    stacks_path : `str` or `None`
        The stacks folder, where spectrum files live. Without it a star's
        spectrum arrays cannot be read or written.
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

    def ensure_ready(self) -> None:
        """Check the database layout (creating a new library's tables).

        A database in another layout raises `LibrarySchemaError`.
        """
        self._connect().close()

    # -- reading -----------------------------------------------------------

    def get_by_ids(
        self, ids: Sequence[str], *, light_curves: bool = True, target_id: str | None = None
    ) -> list[Any]:
        """Read stars by id.

        Parameters
        ----------
        ids : `Sequence` [`str`]
            The ids.
        light_curves : `bool`, optional
            Read the light-curve points. Without them each star remembers
            its stored list lengths (`StellarObject.light_curves_included`
            is `False`).
        target_id : `str`, optional
            The target being read. A star's detection values (``star_data``,
            ``flux`` and ``radius_px``) come from its detection row in a
            stack of this target; without it, from the row of the star's
            first target that has one.

        Returns
        -------
        stars : `list` [`StellarObject`]
            The stars found, in no particular order.
        """
        if not ids or not os.path.exists(self.database_path):
            return []
        connection = self._connect()
        try:
            return self.read_with(
                connection, list(dict.fromkeys(ids)), light_curves=light_curves, target_id=target_id
            )
        finally:
            connection.close()

    def get_all(self) -> list[Any]:
        """Read every star with its light curve and spectrum.

        Returns
        -------
        stars : `list` [`StellarObject`]
            Every star, in key order.
        """
        if not os.path.exists(self.database_path):
            return []
        connection = self._connect()
        try:
            ids = [row[0] for row in connection.execute("SELECT id FROM stellar_objects ORDER BY star_key")]
            return self.read_with(connection, ids)
        finally:
            connection.close()

    def read_with(
        self,
        connection: sqlite3.Connection,
        ids: Sequence[str],
        *,
        light_curves: bool = True,
        target_id: str | None = None,
    ) -> list[Any]:
        """Read stars by id on an open connection.

        A star with spectra of several stacks reads as its newest spectrum,
        which keeps the shape of a star with one spectrum.

        Parameters
        ----------
        connection : `sqlite3.Connection`
            An open connection to a version 3 database.
        ids : `Sequence` [`str`]
            The ids, each once.
        light_curves : `bool`, optional
            Read the light-curve points.
        target_id : `str`, optional
            The target whose detection row is read (see `get_by_ids`).

        Returns
        -------
        stars : `list` [`StellarObject`]
            The stars found.
        """
        stars: list[Any] = []
        for start in range(0, len(ids), _IDS_PER_QUERY):
            chunk = list(ids[start : start + _IDS_PER_QUERY])
            marks = ",".join("?" * len(chunk))
            star_rows = connection.execute(
                f"SELECT * FROM stellar_objects WHERE id IN ({marks})", chunk
            ).fetchall()
            if not star_rows:
                continue
            keys = [row["star_key"] for row in star_rows]
            key_marks = ",".join("?" * len(keys))
            points: dict[int, list[Any]] = {}
            if light_curves:
                for row in connection.execute(
                    f"SELECT * FROM photometry_measurements WHERE star_key IN ({key_marks}) "
                    "ORDER BY star_key, time_us, frame_key",
                    keys,
                ):
                    points.setdefault(row["star_key"], []).append(row)
            spectra: dict[int, Any] = {}
            for row in connection.execute(
                f"SELECT * FROM spectra WHERE star_key IN ({key_marks}) ORDER BY updated_at, spectrum_key",
                keys,
            ):
                spectra[row["star_key"]] = row
            detections = self._detection_rows(connection, star_rows, keys, target_id)
            chunk_stars = [
                self._star_from_rows(
                    row,
                    points.get(row["star_key"], []),
                    spectra.get(row["star_key"]),
                    detections.get(row["star_key"]),
                    light_curves=light_curves,
                )
                for row in star_rows
            ]
            self._attach_record_parts(connection, chunk_stars, keys, detections)
            stars.extend(chunk_stars)
        return stars

    def _attach_record_parts(
        self,
        connection: sqlite3.Connection,
        stars: Sequence[Any],
        keys: Sequence[int],
        detections: dict[int, Any],
    ) -> None:
        """Fill the approved record parts of the stars of one chunk.

        The position, catalog values and variability are built now. The
        light curve and spectra are left to load on first use: the star gets
        a loader and its ``light_curve`` and ``spectra`` are taken out of the
        record until then.

        Parameters
        ----------
        connection : `sqlite3.Connection`
            An open connection.
        stars : `Sequence` [`StellarObject`]
            The stars, changed in place.
        keys : `Sequence` [`int`]
            The ``star_key`` of each star, in the same order.
        detections : `dict` [`int`, `sqlite3.Row`]
            Each star's detection row by star key.
        """
        key_marks = ",".join("?" * len(keys))
        groups: dict[int, list[Any]] = {}
        for row in connection.execute(
            "SELECT star_key, configuration_id, filter, COUNT(*) AS point_count, "
            "MIN(time_bjd_tdb) AS first_time, MAX(time_bjd_tdb) AS last_time FROM photometry_measurements "
            f"WHERE star_key IN ({key_marks}) GROUP BY star_key, configuration_id, filter",
            list(keys),
        ):
            groups.setdefault(row["star_key"], []).append(row)
        epochs = _stack_epochs(connection, (int(row["stack_key"]) for row in detections.values()))
        _attach_positions(stars, detections, keys, epochs)
        for star, star_key in zip(stars, keys, strict=True):
            star.__dict__["variability"] = _variability_of(star, groups.get(star_key, []))
            star.__dict__.pop("light_curve", None)
            star.__dict__.pop("spectra", None)
            star._parts_loader = _StarPartsLoader(
                self.database_path, self.stacks_path, int(star_key), star.id
            )

    @staticmethod
    def _detection_rows(
        connection: sqlite3.Connection, star_rows: Sequence[Any], keys: Sequence[int], target_id: str | None
    ) -> dict[int, Any]:
        """Pick the detection row each star reads its pixel values from.

        Parameters
        ----------
        connection : `sqlite3.Connection`
            An open connection.
        star_rows : `Sequence` [`sqlite3.Row`]
            The ``stellar_objects`` rows being read.
        keys : `Sequence` [`int`]
            Their ``star_key`` values.
        target_id : `str` or `None`
            The target being read, or `None`.

        Returns
        -------
        chosen : `dict` [`int`, `sqlite3.Row`]
            The row of each star that has one. With ``target_id`` it is the
            row in a stack of that target. Otherwise it is the row in a stack
            of the star's earliest-listed target, then the first stack.
        """
        key_marks = ",".join("?" * len(keys))
        order_of_targets = {row["star_key"]: split_target_ids(row["target_id"]) for row in star_rows}
        best: dict[int, tuple[tuple[int, int, int], Any]] = {}
        for row in connection.execute(
            "SELECT d.*, t.id AS target_text, s.position AS stack_position FROM stack_detections d "
            "JOIN stacks s USING (stack_key) JOIN targets t USING (target_key) "
            f"WHERE d.star_key IN ({key_marks})",
            list(keys),
        ):
            listed = order_of_targets.get(row["star_key"], [])
            if target_id is not None:
                rank = 0 if row["target_text"] == target_id else 1
            else:
                rank = listed.index(row["target_text"]) if row["target_text"] in listed else len(listed)
            score = (rank, int(row["stack_position"]), int(row["stack_key"]))
            if row["star_key"] not in best or score < best[row["star_key"]][0]:
                best[row["star_key"]] = (score, row)
        if target_id is not None:
            return {key: row for key, (score, row) in best.items() if score[0] == 0}
        return {key: row for key, (_, row) in best.items()}

    def _star_from_rows(
        self,
        row: Any,
        point_rows: list[Any],
        spectrum_row: Any | None,
        detection_row: Any | None,
        *,
        light_curves: bool,
    ) -> Any:
        """Build one star from its row, its points, its spectrum and detection.

        Parameters
        ----------
        row : `sqlite3.Row`
            The ``stellar_objects`` row.
        point_rows : `list` [`sqlite3.Row`]
            Its ``photometry_measurements`` rows (empty when not read).
        spectrum_row : `sqlite3.Row` or `None`
            Its newest ``spectra`` row.
        detection_row : `sqlite3.Row` or `None`
            Its ``stack_detections`` row.
        light_curves : `bool`
            Whether the points were read.

        Returns
        -------
        star : `StellarObject`
            The star.
        """
        from astrometricslib.models.stellar_source import StellarObject

        payload = json.loads(row["data_json"])
        lengths = payload.pop(_LENGTHS_KEY, None)
        lists = int(row["light_curve_lists"] or 0)
        if lists and light_curves:
            photometry = payload.get("photometry")
            photometry = dict(photometry) if isinstance(photometry, dict) else {}
            photometry.update(_light_curve_lists_from_rows(point_rows, lists, lengths))
            payload["photometry"] = photometry
        frames_of_points = [
            LightCurveFrame(
                frame_key=int(point["frame_key"]),
                session_id=point["session_id"],
                channel=point["channel"],
                nonlinear=None if point["nonlinear"] is None else bool(point["nonlinear"]),
                job_id=point["job_id"],
                time_us=point["time_us"],
            )
            for point in point_rows
        ]
        missing_file = None
        if spectrum_row is not None:
            spectroscopy, missing_file = self._spectroscopy_record(row["id"], spectrum_row)
            payload["spectroscopy"] = spectroscopy
        if detection_row is not None:
            payload["starData"] = json.loads(detection_row["star_data_json"])
            payload["flux"] = detection_row["flux"]
            payload["radiusPx"] = detection_row["radius_px"]
        star = StellarObject.model_validate(
            _fill_from_columns(payload, {column: row[column] for column in STAR_RECORD_COLUMNS})
        )
        if missing_file is not None:
            star.__dict__[_MISSING_SPECTRUM_ATTRIBUTE] = missing_file
        if frames_of_points:
            star.__dict__[_LIGHT_CURVE_FRAMES_ATTRIBUTE] = frames_of_points
        if spectrum_row is not None:
            star.__dict__[_SPECTRUM_STACK_ATTRIBUTE] = int(spectrum_row["stack_key"])
        if detection_row is not None:
            star.__dict__[_DETECTION_STACK_ATTRIBUTE] = int(detection_row["stack_key"])
        if not light_curves:
            points = int(row["light_curve_points"] or 0)
            star._left_out_light_curve_lengths = {
                spec.alias: ((lengths or {}).get(spec.alias, points) if lists & spec.bit else 0)
                for spec in LIGHT_CURVE_FIELDS
                if spec.field_name in ("timestamps", "magnitudes", "fluxes")
            }
        return star

    def _spectroscopy_record(self, star_id: str, spectrum_row: Any) -> tuple[dict[str, Any], str | None]:
        """Build a star's stored spectroscopy record from its row and file.

        Parameters
        ----------
        star_id : `str`
            The star's id, for the warning.
        spectrum_row : `sqlite3.Row`
            The ``spectra`` row.

        Returns
        -------
        record : `dict` [`str`, `Any`]
            The record (aliases as keys).
        missing_file : `str` or `None`
            The relative path of a spectrum file that could not be read.
        """
        record = json.loads(spectrum_row["result_json"])
        relative_path = spectrum_row["file_path"]
        if not relative_path:
            return record, None
        if not self.stacks_path:
            logger.warning(
                "Star %s has a spectrum file (%s) but no stacks folder is known; its arrays are empty.",
                star_id,
                relative_path,
            )
            return record, relative_path
        path = resolve_spectrum_path(relative_path, self.stacks_path)
        try:
            record.update(read_spectrum_file(path))
        except Exception as error:  # a missing or damaged file leaves empty arrays
            from astrometricslib._internal.drivers.fits_access import FITS_READ_ERRORS

            if not isinstance(error, FITS_READ_ERRORS):
                raise
            logger.warning(
                "The spectrum file of star %s is missing or unreadable (%s); its arrays are empty.",
                star_id,
                path,
            )
            return record, relative_path
        return record, None

    # -- writing -----------------------------------------------------------

    def save(
        self,
        stars: Iterable[Any],
        merge_function: Callable[[Any | None, Any], Any] | None = None,
        *,
        chunk_size: int = 500,
    ) -> None:
        """Save stars, each with its light curve and spectrum.

        Up to ``chunk_size`` stars are saved per transaction. A star's points
        are rewritten only when its light curve changed, and its spectrum
        file only when its arrays changed. An old spectrum file no longer
        used is deleted after the commit.

        Parameters
        ----------
        stars : `Iterable` [`StellarObject`]
            The stars.
        merge_function : `Callable`, optional
            Combines the stored star (read in the same transaction, or
            `None`) with the given one and returns the star to save, or
            `None` to save nothing for it.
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
                    for star in self.read_with(connection, list(dict.fromkeys(star.id for star in stars)))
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
                connection.execute(
                    f"DELETE FROM photometry_measurements WHERE star_key IN ({key_marks})", keys
                )
                connection.execute(f"DELETE FROM spectra WHERE star_key IN ({key_marks})", keys)
                connection.execute(f"DELETE FROM stack_detections WHERE star_key IN ({key_marks})", keys)
                connection.execute(f"DELETE FROM stellar_objects WHERE star_key IN ({key_marks})", keys)
            bump_data_version(connection, STARS_KIND)
            connection.commit()
        except BaseException:
            connection.rollback()
            connection.close()
            raise
        self._remove_unreferenced(files, connection)
        connection.close()

    def write_with(
        self,
        connection: sqlite3.Connection,
        star: Any,
        written_files: list[str] | None = None,
        replaced_files: list[str] | None = None,
    ) -> int:
        """Write one star inside an open transaction.

        The light-curve points go to one row per star and frame, the spectrum
        to one row per star and stack, and the pixel position, flux and
        radius to one row per star and stack. A rerun replaces only the rows
        it holds (see `_write_light_curve`, `_write_spectrum` and
        `_write_detection`).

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
            The star's row key. A spectrum or a light-curve point that cannot
            be tied to a stack or a frame of the library raises a
            `StorageError` (see `attach_spectrum_stack` and
            `attach_light_curve_frames`).
        """
        detection_choice = _stack_choice(connection, star, _DETECTION_STACK_ATTRIBUTE, spectral=False)
        payload = stellar_storage_payload(star, detections_stored=detection_choice is not None)
        light_curve = _light_curve_of(star.photometry)
        if light_curve.lengths:
            payload[_LENGTHS_KEY] = light_curve.lengths
        columns = stellar_extra_columns(star)
        values = {"id": star.id, **columns, "data_json": safe_json_dumps(payload)}
        names = list(values)
        update = ", ".join(f"{name} = excluded.{name}" for name in names if name != "id")
        star_key = int(
            connection.execute(
                f"INSERT INTO stellar_objects ({', '.join(names)}) VALUES ({', '.join('?' * len(names))}) "
                f"ON CONFLICT(id) DO UPDATE SET {update} RETURNING star_key",
                [values[name] for name in names],
            ).fetchone()[0]
        )
        self._write_light_curve(connection, star, star_key, light_curve)
        self._write_spectrum(connection, star, star_key, written_files, replaced_files)
        if detection_choice is not None:
            self._write_detection(connection, star, star_key, detection_choice[0])
        return star_key

    @staticmethod
    def _write_light_curve(
        connection: sqlite3.Connection, star: Any, star_key: int, light_curve: _LightCurve
    ) -> None:
        """Write a star's light-curve points, one row per frame.

        A star with no photometry record (`None`) loses all its points. A
        star whose light curve has points writes a row for each: a point of
        a frame that has a row replaces it, and the rows of other frames stay.
        A star with an empty light curve changes nothing. The frame of a
        point comes from the star's `attach_light_curve_frames`, or from the
        row the star was read with (same time), so a star read and saved
        again writes the same rows.

        Parameters
        ----------
        connection : `sqlite3.Connection`
            The connection whose transaction holds the write.
        star : `StellarObject`
            The star.
        star_key : `int`
            Its row key.
        light_curve : `_LightCurve`
            Its light-curve lists laid out as rows. A point with no frame or
            no ``time_bjd_tdb`` raises a `StorageError`.
        """
        mask = int(
            connection.execute(
                "SELECT light_curve_lists FROM stellar_objects WHERE star_key = ?", (star_key,)
            ).fetchone()[0]
            or 0
        )
        if star.photometry is None:
            connection.execute("DELETE FROM photometry_measurements WHERE star_key = ?", (star_key,))
            mask = 0
        elif light_curve.rows:
            mask = _merge_list_masks(mask, light_curve.lists)
            _upsert_points(connection, star, star_key, light_curve)
        connection.execute(
            "UPDATE stellar_objects SET light_curve_points = "
            "(SELECT COUNT(*) FROM photometry_measurements WHERE star_key = ?), "
            "light_curve_lists = ?, has_photometry = "
            "EXISTS (SELECT 1 FROM photometry_measurements WHERE star_key = ?) WHERE star_key = ?",
            (star_key, mask, star_key, star_key),
        )

    def _write_spectrum(
        self,
        connection: sqlite3.Connection,
        star: Any,
        star_key: int,
        written_files: list[str] | None,
        replaced_files: list[str] | None,
    ) -> None:
        """Write a star's spectrum row for its stack.

        The FITS file is written only when the arrays changed.

        A star has one spectrum row for each stack. This writes (or replaces)
        the row of the stack the star's spectrum belongs to and leaves the
        rows of other stacks alone. A star with no spectrum removes the row
        of the stack it was read with.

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

        Raises
        ------
        StorageError
            If the star has a spectrum and no stack can be named for it, or it
            has spectrum arrays and no stacks folder is known.
        """
        spectroscopy = star.spectroscopy
        missing_file = star.__dict__.get(_MISSING_SPECTRUM_ATTRIBUTE)
        choice = _stack_choice(connection, star, _SPECTRUM_STACK_ATTRIBUTE, spectral=True)
        empty = spectroscopy is None or spectroscopy == type(spectroscopy)()
        if empty or (missing_file is not None and not star.has_spectra):
            if empty and choice is not None and star.__dict__.get(_SPECTRUM_STACK_ATTRIBUTE) is not None:
                stored = connection.execute(
                    "SELECT file_path FROM spectra WHERE star_key = ? AND stack_key = ?",
                    (star_key, choice[0]),
                ).fetchone()
                if stored is not None:
                    connection.execute(
                        "DELETE FROM spectra WHERE star_key = ? AND stack_key = ?", (star_key, choice[0])
                    )
                    if stored[0] and replaced_files is not None:
                        replaced_files.append(stored[0])
            self._refresh_has_spectra(connection, star_key)
            return
        if choice is None:
            raise StorageError(
                f"Cannot save the spectrum of star {star.id!r}: no stack of the library is named for it. "
                "Name the stack the spectrum came from with attach_spectrum_stack, or give the star's "
                "last target exactly one spectral stack.",
                details={"star_id": star.id, "target_ids": list(star.target_ids)},
            )
        stack_key, target_id, configuration_key = choice
        stored = connection.execute(
            "SELECT file_path, file_sha256 FROM spectra WHERE star_key = ? AND stack_key = ?",
            (star_key, stack_key),
        ).fetchone()
        record = spectroscopy.model_dump(
            mode="python", by_alias=True, exclude_defaults=True, exclude_computed_fields=True
        )
        parts = _spectrum_parts(star.id, record)
        relative_path = None
        file_sha256 = None
        if parts.arrays or parts.empty_columns:
            relative_path = spectrum_relative_path(star.id, target_id, parts.digest)
            if not self.stacks_path:
                raise StorageError(
                    f"Cannot save the spectrum of star {star.id!r}: the library has no stacks folder.",
                    details={"star_id": star.id},
                )
            if (
                stored is not None
                and stored[0]
                and os.path.basename(stored[0]) == os.path.basename(relative_path)
            ):
                relative_path = stored[0]
            path = resolve_spectrum_path(relative_path, self.stacks_path)
            if stored is not None and stored[0] == relative_path and os.path.exists(path):
                file_sha256 = stored[1]
            else:
                file_sha256 = write_spectrum_file(
                    path,
                    parts.arrays,
                    parts.empty_columns,
                    star_id=star.id,
                    target_id=target_id,
                    configuration_key=configuration_key,
                    job_id=spectroscopy.generated_by_job_id,
                )
                if written_files is not None:
                    written_files.append(relative_path)
        if stored is not None and stored[0] and stored[0] != relative_path and replaced_files is not None:
            replaced_files.append(stored[0])
        wavelengths = spectroscopy.wavelengths_angstrom or []
        finite = [value for value in wavelengths if math.isfinite(value)]
        row = {
            "star_key": star_key,
            "stack_key": stack_key,
            "file_path": relative_path,
            "file_sha256": file_sha256,
            "point_count": len(next(iter(parts.arrays.values()), [])),
            "wavelength_min_angstrom": min(finite) if finite else None,
            "wavelength_max_angstrom": max(finite) if finite else None,
            "self_determined_spectral_type": spectroscopy.self_determined_spectral_type or "",
            "self_determined_spectral_type_rms": coerce_float(spectroscopy.self_determined_spectral_type_rms),
            "is_emission_line_source": int(bool(spectroscopy.is_emission_line_source)),
            "valid_fraction": coerce_float(spectroscopy.valid_fraction),
            "generated_by_job_id": spectroscopy.generated_by_job_id,
            "result_json": safe_json_dumps(parts.result),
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
        self._refresh_has_spectra(connection, star_key)

    @staticmethod
    def _refresh_has_spectra(connection: sqlite3.Connection, star_key: int) -> None:
        """Set a star's ``has_spectra`` flag from the spectrum rows it has.

        Parameters
        ----------
        connection : `sqlite3.Connection`
            The connection whose transaction holds the write.
        star_key : `int`
            The star's row key.
        """
        connection.execute(
            "UPDATE stellar_objects SET has_spectra = EXISTS (SELECT 1 FROM spectra WHERE star_key = ?) "
            "WHERE star_key = ?",
            (star_key, star_key),
        )

    @staticmethod
    def _write_detection(connection: sqlite3.Connection, star: Any, star_key: int, stack_key: int) -> None:
        """Write a star's pixel position, flux and radius for one stack.

        Parameters
        ----------
        connection : `sqlite3.Connection`
            The connection whose transaction holds the write.
        star : `StellarObject`
            The star.
        star_key : `int`
            Its row key.
        stack_key : `int`
            The stack the values were found in.
        """
        star_data = star.star_data if isinstance(star.star_data, dict) else {}
        if not star_data and star.flux is None and star.radius_px is None:
            connection.execute(
                "DELETE FROM stack_detections WHERE star_key = ? AND stack_key = ?", (star_key, stack_key)
            )
            return
        connection.execute(
            "INSERT INTO stack_detections "
            "(star_key, stack_key, xcentroid, ycentroid, flux, fwhm, radius_px, star_data_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(star_key, stack_key) DO UPDATE SET "
            "xcentroid = excluded.xcentroid, ycentroid = excluded.ycentroid, flux = excluded.flux, "
            "fwhm = excluded.fwhm, radius_px = excluded.radius_px, star_data_json = excluded.star_data_json",
            (
                star_key,
                stack_key,
                coerce_float(star_data.get("xcentroid")),
                coerce_float(star_data.get("ycentroid")),
                coerce_float(star.flux),
                coerce_float(star_data.get("fwhm")),
                coerce_float(star.radius_px),
                safe_json_dumps(star_data),
            ),
        )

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
                    os.remove(path)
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
                os.remove(path)
                deleted.append(path)
            except OSError:
                logger.warning("Could not delete the unused spectrum file %s.", path, exc_info=True)
    return deleted
