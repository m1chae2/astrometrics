"""Purpose: Build a small library database in storage layout version 2.

Description: The migration tests need a database laid out as the library was
before version 3. `VERSION_2_STATEMENTS` is the version 2 schema as it was
(copied from the library code before the change). `build_version_2_library`
fills one with a few targets, stacks, frames, stars, light-curve points and
spectra, including a ``::spectroscopy`` copy and a star with detection values.
"""

import json
import os
import sqlite3
from pathlib import Path

from astrometricslib._internal.drivers.library_tables import write_spectrum_file

VERSION_2_STATEMENTS = (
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
  light_curve_hash TEXT,
  data_json TEXT NOT NULL
)""",
    "CREATE INDEX IF NOT EXISTS idx_stellar_objects_target_id ON stellar_objects(target_id)",
    "CREATE INDEX IF NOT EXISTS "
    "idx_stellar_objects_dec_ra_magnitude_has_spectra_has_photometry_spectral_type_name_target_id_id "
    "ON stellar_objects(dec, ra, magnitude, has_spectra, has_photometry, spectral_type, name, target_id, id)",
    """CREATE TABLE IF NOT EXISTS photometry_measurements (
  star_key INTEGER NOT NULL REFERENCES stellar_objects(star_key) ON DELETE CASCADE,
  seq INTEGER NOT NULL,
  time_us INTEGER,
  flux REAL, flux_normalized REAL, flux_detrended REAL, airmass REAL, magnitude REAL,
  is_saturated INTEGER,
  flux_error REAL, flux_normalized_error REAL, flux_detrended_error REAL, time_bjd_tdb REAL,
  frame_key INTEGER REFERENCES frames(frame_key) ON DELETE SET NULL,
  PRIMARY KEY (star_key, seq)
) WITHOUT ROWID""",
    "CREATE INDEX IF NOT EXISTS photometry_by_frame ON photometry_measurements(frame_key) "
    "WHERE frame_key IS NOT NULL",
    """CREATE TABLE IF NOT EXISTS spectra (
  spectrum_key INTEGER PRIMARY KEY,
  star_key INTEGER NOT NULL UNIQUE REFERENCES stellar_objects(star_key) ON DELETE CASCADE,
  target_id TEXT, configuration_key TEXT,
  file_path TEXT,
  file_sha256 TEXT, point_count INTEGER NOT NULL,
  wavelength_min_angstrom REAL, wavelength_max_angstrom REAL,
  self_determined_spectral_type TEXT NOT NULL DEFAULT '', self_determined_spectral_type_rms REAL,
  is_emission_line_source INTEGER NOT NULL DEFAULT 0, valid_fraction REAL,
  generated_by_job_id TEXT,
  result_json TEXT NOT NULL,
  updated_at TEXT NOT NULL
) STRICT""",
    "CREATE INDEX IF NOT EXISTS spectra_target ON spectra(target_id)",
    "CREATE INDEX IF NOT EXISTS spectra_type ON spectra(self_determined_spectral_type)",
)
"""The version 2 tables and indexes, as they were."""


def _insert_target(
    connection: sqlite3.Connection, target_id: str, filters: list[str], frame_count: int
) -> None:
    """Add a target with stacks of the given filters and some frames.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection to a version 2 database.
    target_id : `str`
        The target's id.
    filters : `list` [`str`]
        The filter of each stack (one stack for each entry).
    frame_count : `int`
        How many frames to add.
    """
    target_key = connection.execute(
        "INSERT INTO targets (id, name, image_type, ra, dec, position_unverified, field_of_view, "
        "main_camera, main_scope, exposure_s, asteroid_detection_json, updated_at) "
        "VALUES (?, ?, 'LIGHT', '0h', '0d', 0, '{}', 'cam', 'scope', 1.0, '{}', 'now') RETURNING target_key",
        (target_id, target_id),
    ).fetchone()[0]
    for position, stack_filter in enumerate(filters):
        connection.execute(
            "INSERT INTO stacks (target_key, position, configuration_key, filter, camera, frames_stacked, "
            "stacked_image, quality_json) VALUES (?, ?, 'cam@405mm', ?, 'cam', 3, ?, '{}')",
            (target_key, position, stack_filter, f"/s/{target_id}_{position}.fits"),
        )
    for position in range(frame_count):
        connection.execute(
            'INSERT INTO frames (target_key, position, path, role, filter, "offset", exposure_s, timestamp, '
            "camera, telescope, date, measurements_json) VALUES (?, ?, ?, 'LIGHT', 'L', 0, 60.0, ?, 'cam', "
            "'scope', '2026-10-03', '{}')",
            (target_key, position, f"/frames/{target_id}/light_{position}.fits", 1_700_000_000.0 + position),
        )


def _insert_star(
    connection: sqlite3.Connection,
    star_id: str,
    target_ids: list[str],
    record: dict[str, object] | None = None,
    point_count: int = 0,
) -> int:
    """Add a star with an optional stored record and light-curve points.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection to a version 2 database.
    star_id : `str`
        The star's id.
    target_ids : `list` [`str`]
        The star's targets.
    record : `dict`, optional
        The star's stored record.
    point_count : `int`, optional
        How many light-curve points to add.

    Returns
    -------
    star_key : `int`
        The star's row key.
    """
    star_key = connection.execute(
        "INSERT INTO stellar_objects (id, target_id, name, has_spectra, has_photometry, spectral_type, "
        "light_curve_points, light_curve_lists, light_curve_hash, data_json) "
        "VALUES (?, ?, ?, 0, ?, '', ?, 3, 'hash', ?) RETURNING star_key",
        (
            star_id,
            ",".join(target_ids),
            star_id,
            int(point_count > 0),
            point_count,
            json.dumps(record or {}),
        ),
    ).fetchone()[0]
    for sequence in range(point_count):
        connection.execute(
            "INSERT INTO photometry_measurements (star_key, seq, time_us, flux) VALUES (?, ?, ?, ?)",
            (star_key, sequence, 1_000_000 * sequence, 10.0 + sequence),
        )
    return int(star_key)


def _insert_spectrum(
    connection: sqlite3.Connection,
    stacks_path: Path,
    star_key: int,
    target_id: str,
    file_name: str,
    updated_at: str,
) -> None:
    """Add a spectrum row and the file it names.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection to a version 2 database.
    stacks_path : `pathlib.Path`
        The stacks folder, where the file is written.
    star_key : `int`
        The star's row key.
    target_id : `str`
        The target the row names.
    file_name : `str`
        The spectrum file's name.
    updated_at : `str`
        The row's time stamp.
    """
    relative = f"lights/{target_id}/spectra/{file_name}"
    path = stacks_path.joinpath(*relative.split("/"))
    os.makedirs(path.parent, exist_ok=True)
    write_spectrum_file(
        str(path),
        {"WAVELENGTH": [4000.0, 5000.0, 6000.0], "FLUX": [1.0, 2.0, 3.0]},
        [],
        star_id=file_name,
        target_id=target_id,
        configuration_key=None,
        job_id=None,
    )
    connection.execute(
        "INSERT INTO spectra (star_key, target_id, file_path, file_sha256, point_count, "
        "self_determined_spectral_type, result_json, updated_at) VALUES (?, ?, ?, 'sha', 3, 'G', ?, ?)",
        (star_key, target_id, relative, json.dumps({"selfDeterminedSpectralType": "G"}), updated_at),
    )
    connection.execute("UPDATE stellar_objects SET has_spectra = 1 WHERE star_key = ?", (star_key,))


def build_version_2_library(database_path: Path, stacks_path: Path) -> dict[str, int]:
    """Build a small version 2 library in write-ahead-log mode.

    The library holds:

    - ``ONE`` (one imaging stack), ``SPEC`` (an imaging and a spectral
      stack) and ``TWO`` (two spectral stacks), each with frames.
    - ``S_ONE``: three points and detection values; target ``ONE``.
    - ``S_SPEC``: three points, a spectrum and detection values; target
      ``SPEC``.
    - ``S_BOTH`` and ``S_BOTH::spectroscopy``: each has a spectrum of ``SPEC``;
      the copy's is newer and its target list adds ``ONE``.
    - ``S_LONE::spectroscopy``: a copy whose star has no row.
    - ``S_AMBIGUOUS``: a spectrum of ``TWO``, which cannot be tied to a stack.
    - ``other_table``: a table the move must carry over untouched.

    Parameters
    ----------
    database_path : `pathlib.Path`
        Where to create the database.
    stacks_path : `pathlib.Path`
        The stacks folder for the spectrum files.

    Returns
    -------
    keys : `dict` [`str`, `int`]
        The ``star_key`` of each star, by id.
    """
    os.makedirs(database_path.parent, exist_ok=True)
    connection = sqlite3.connect(database_path)
    connection.execute("PRAGMA journal_mode=WAL")
    for statement in VERSION_2_STATEMENTS:
        connection.execute(statement)
    connection.execute("INSERT INTO library_schema (version) VALUES (2)")
    _insert_target(connection, "ONE", ["L"], 3)
    _insert_target(connection, "SPEC", ["L", "Star Analyzer 200"], 3)
    _insert_target(connection, "TWO", ["Star Analyzer 200", "SPEC"], 3)
    detection = {
        "starData": {"xcentroid": 10.5, "ycentroid": 20.5, "sharpness": 0.5},
        "flux": 99.5,
        "radiusPx": 3.0,
    }
    keys = {
        "S_ONE": _insert_star(connection, "S_ONE", ["ONE"], detection, point_count=3),
        "S_SPEC": _insert_star(connection, "S_SPEC", ["SPEC"], detection, point_count=3),
        "S_BOTH": _insert_star(connection, "S_BOTH", ["SPEC"], {"targetIds": ["SPEC"]}),
        "S_BOTH::spectroscopy": _insert_star(connection, "S_BOTH::spectroscopy", ["ONE"], detection),
        "S_LONE::spectroscopy": _insert_star(connection, "S_LONE::spectroscopy", ["SPEC"]),
        "S_AMBIGUOUS": _insert_star(connection, "S_AMBIGUOUS", ["TWO"]),
    }
    _insert_spectrum(connection, stacks_path, keys["S_SPEC"], "SPEC", "s_spec.fits", "2026-10-01T00:00:00")
    _insert_spectrum(
        connection, stacks_path, keys["S_BOTH"], "SPEC", "s_both_old.fits", "2026-10-01T00:00:00"
    )
    _insert_spectrum(
        connection,
        stacks_path,
        keys["S_BOTH::spectroscopy"],
        "SPEC",
        "s_both_new.fits",
        "2026-11-01T00:00:00",
    )
    _insert_spectrum(
        connection, stacks_path, keys["S_LONE::spectroscopy"], "SPEC", "s_lone.fits", "2026-10-01T00:00:00"
    )
    _insert_spectrum(
        connection, stacks_path, keys["S_AMBIGUOUS"], "TWO", "s_ambiguous.fits", "2026-10-01T00:00:00"
    )
    connection.execute("CREATE TABLE other_table (value TEXT)")
    connection.executemany("INSERT INTO other_table VALUES (?)", [("a",), ("b",)])
    connection.execute("CREATE TABLE data_versions (kind TEXT PRIMARY KEY, version INTEGER NOT NULL)")
    connection.execute("INSERT INTO data_versions VALUES ('stars', 4)")
    connection.commit()
    connection.close()
    return keys
