"""Purpose: Build small synthetic version 2 and version 3 library databases.

Description: The migration to layout version 4 reads either older layout, and
the code that wrote them is gone. This helper holds the table definitions of
both layouts as they were (taken from the library code of those versions) and
fills them with a few rows, so the migration tests do not depend on the
current library code.
"""

import sqlite3
from contextlib import closing
from pathlib import Path

SPECTRUM_FILE = "lights/M 27/spectra/old__abc.fits"
"""The relative path of the spectrum file the old spectrum row names."""

_KEPT_TABLES = (
    """CREATE TABLE IF NOT EXISTS library_schema (version INTEGER NOT NULL)""",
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
    """CREATE INDEX IF NOT EXISTS frames_path ON frames(path)""",
    """CREATE INDEX IF NOT EXISTS frames_date_target ON frames(date, target_key)""",
    """CREATE INDEX IF NOT EXISTS frames_camera_time ON frames(camera, target_key, timestamp)""",
    """CREATE INDEX IF NOT EXISTS frames_configuration ON frames(configuration_id) WHERE
    configuration_id IS NOT NULL""",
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
    """CREATE INDEX IF NOT EXISTS stacks_stacked_image ON stacks(stacked_image)""",
)
"""Targets, frames and stacks: the same in layouts 2, 3 and 4."""

_VERSION_2_STAR_TABLES = (
    """CREATE TABLE IF NOT EXISTS stellar_objects (
  star_key INTEGER PRIMARY KEY,
  id TEXT NOT NULL UNIQUE,
  target_id TEXT, name TEXT, ra REAL, dec REAL, magnitude REAL,
  has_spectra INTEGER NOT NULL, has_photometry INTEGER NOT NULL, spectral_type TEXT NOT NULL
    DEFAULT '',
  light_curve_points INTEGER NOT NULL DEFAULT 0,
  light_curve_lists INTEGER NOT NULL DEFAULT 0,
  light_curve_hash TEXT,
  data_json TEXT NOT NULL
)""",
    """CREATE INDEX IF NOT EXISTS idx_stellar_objects_target_id ON stellar_objects(target_id)""",
    """CREATE INDEX IF NOT EXISTS
    idx_stellar_objects_dec_ra_magnitude_has_spectra_has_photometry_spectral_type_name_target_id_id
    ON stellar_objects(dec, ra, magnitude, has_spectra, has_photometry, spectral_type, name,
    target_id, id)""",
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
    """CREATE INDEX IF NOT EXISTS photometry_by_frame ON photometry_measurements(frame_key) WHERE
    frame_key IS NOT NULL""",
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
    """CREATE INDEX IF NOT EXISTS spectra_target ON spectra(target_id)""",
    """CREATE INDEX IF NOT EXISTS spectra_type ON spectra(self_determined_spectral_type)""",
)
"""The version 2 star tables and indexes."""

_VERSION_3_STAR_TABLES = (
    """CREATE TABLE IF NOT EXISTS stellar_objects (
  star_key INTEGER PRIMARY KEY,
  id TEXT NOT NULL UNIQUE,
  target_id TEXT, name TEXT, ra REAL, dec REAL, magnitude REAL,
  has_spectra INTEGER NOT NULL, has_photometry INTEGER NOT NULL, spectral_type TEXT NOT NULL
    DEFAULT '',
  light_curve_points INTEGER NOT NULL DEFAULT 0,
  light_curve_lists INTEGER NOT NULL DEFAULT 0,
  data_json TEXT NOT NULL
)""",
    """CREATE INDEX IF NOT EXISTS idx_stellar_objects_target_id ON stellar_objects(target_id)""",
    """CREATE INDEX IF NOT EXISTS
    idx_stellar_objects_dec_ra_magnitude_has_spectra_has_photometry_spectral_type_name_target_id_id
    ON stellar_objects(dec, ra, magnitude, has_spectra, has_photometry, spectral_type, name,
    target_id, id)""",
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
    """CREATE INDEX IF NOT EXISTS photometry_by_frame ON photometry_measurements(frame_key)""",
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
    """CREATE INDEX IF NOT EXISTS spectra_stack ON spectra(stack_key)""",
    """CREATE INDEX IF NOT EXISTS spectra_type ON spectra(self_determined_spectral_type)""",
    """CREATE TABLE IF NOT EXISTS stack_detections (
  star_key INTEGER NOT NULL REFERENCES stellar_objects(star_key) ON DELETE CASCADE,
  stack_key INTEGER NOT NULL REFERENCES stacks(stack_key) ON DELETE CASCADE,
  xcentroid REAL, ycentroid REAL, flux REAL, fwhm REAL, radius_px REAL,
  star_data_json TEXT NOT NULL,
  PRIMARY KEY (star_key, stack_key)
) WITHOUT ROWID""",
    """CREATE INDEX IF NOT EXISTS stack_detections_stack ON stack_detections(stack_key)""",
)
"""The version 3 star tables and indexes."""


def build_old_library(tmp_path: Path, version: int) -> tuple[str, str]:
    """Build a small library in layout version 2 or 3.

    It holds one target with three frames and two stacks, one star with one
    light-curve row and one spectrum row (which names a file on disk), a
    calibration-style extra table, and the data-version counters. A version 3
    library also has one detection row.

    Parameters
    ----------
    tmp_path : `pathlib.Path`
        The test's temporary folder.
    version : `int`
        The layout version to build (2 or 3).

    Returns
    -------
    paths : `tuple` [`str`, `str`]
        The database file and the stacks folder.
    """
    database = tmp_path / "library" / "astrometrics.db"
    database.parent.mkdir(parents=True)
    stacks = tmp_path / "stacks"
    (stacks / "lights" / "M 27" / "spectra").mkdir(parents=True)
    (stacks / SPECTRUM_FILE).write_bytes(b"spectrum")
    star_tables = _VERSION_2_STAR_TABLES if version == 2 else _VERSION_3_STAR_TABLES
    with closing(sqlite3.connect(database)) as connection:
        for statement in (*_KEPT_TABLES, *star_tables):
            connection.execute(statement)
        connection.execute("INSERT INTO library_schema (version) VALUES (?)", (version,))
        connection.execute(
            "INSERT INTO targets (target_key, id, name, image_type, ra, dec, position_unverified, "
            "field_of_view, main_camera, main_scope, exposure_s, asteroid_detection_json, updated_at) "
            "VALUES (1, 'M 27', 'M 27', 'Cluster', '19h', '22d', 0, '{}', 'cam', 'scope', 60.0, '{}', 'now')"
        )
        for index in range(3):
            connection.execute(
                'INSERT INTO frames (frame_key, target_key, position, path, role, filter, "offset", '
                "exposure_s, camera, telescope, date, measurements_json) "
                "VALUES (?, 1, ?, ?, 'light', 'L', 0, 60.0, 'cam', 'scope', '2026-01-01', '{}')",
                (index + 1, index, f"/f/{index}.fits"),
            )
        for index, name in enumerate(("L", "Star Analyzer 200")):
            connection.execute(
                "INSERT INTO stacks (stack_key, target_key, position, configuration_key, filter, "
                "camera, frames_stacked, stacked_image, quality_json) "
                "VALUES (?, 1, ?, 'cam@405mm', ?, 'cam', 3, ?, '{}')",
                (index + 1, index, name, f"/s/{index}.fits"),
            )
        connection.execute("CREATE TABLE calibration_notes (note_id INTEGER PRIMARY KEY, text TEXT)")
        connection.execute("CREATE INDEX calibration_notes_text ON calibration_notes(text)")
        connection.execute("INSERT INTO calibration_notes (text) VALUES ('bias ok')")
        connection.execute("CREATE TABLE data_versions (kind TEXT PRIMARY KEY, version INTEGER NOT NULL)")
        connection.execute("INSERT INTO data_versions VALUES ('stars', 5)")
        connection.execute(
            "INSERT INTO stellar_objects (star_key, id, has_spectra, has_photometry, data_json) "
            "VALUES (1, 'Gaia DR3 1', 1, 1, '{}')"
        )
        if version == 2:
            connection.execute(
                "INSERT INTO photometry_measurements (star_key, seq, time_bjd_tdb, flux) "
                "VALUES (1, 0, 2460000.5, 1.0)"
            )
            connection.execute(
                "INSERT INTO spectra (star_key, file_path, point_count, result_json, updated_at) "
                "VALUES (1, ?, 3, '{}', '2026-01-01')",
                (SPECTRUM_FILE,),
            )
        else:
            connection.execute(
                "INSERT INTO photometry_measurements (star_key, frame_key, time_bjd_tdb, flux) "
                "VALUES (1, 1, 2460000.5, 1.0)"
            )
            connection.execute(
                "INSERT INTO spectra (star_key, stack_key, file_path, point_count, result_json, updated_at) "
                "VALUES (1, 2, ?, 3, '{}', '2026-01-01')",
                (SPECTRUM_FILE,),
            )
            connection.execute(
                "INSERT INTO stack_detections (star_key, stack_key, xcentroid, star_data_json) "
                "VALUES (1, 1, 5.0, '{}')"
            )
        connection.commit()
    return str(database), str(stacks)
