"""Purpose: Keep the spectroscopy equipment correction in the library database.

Description: The pipeline's fixed instrument shape is built from the typed
stars of every spectral stack of one equipment setup, so it lives in the
library, not in one spectrum. This module owns the three ``equipment_*`` tables
(made by `library_tables.ensure_library_schema`, so an older library gets them
empty on open) and how they are read and written:

- ``equipment_corrections``: one row per build attempt of a setup, with its
  version, whether it was accepted or rejected, the stars and nights it used,
  the code version and the date. The shape itself is in ``detail_json``.
- ``equipment_a_star_checks``: one row per A0 to A3 dwarf or subgiant spectrum,
  with its residual tilt and ripple after correction.
- ``equipment_detection_limits``: the detection limits of a setup, one row for
  each measurement (accepted or rejected) with its own version, the number of
  control positions and spectra it used and the date. A setup is one camera,
  grating and focal length (`EquipmentSetup`), so each combination keeps its
  own versions.

It also reads the typed spectra the shape is built from. The tables and this
module are private to the library: no public name reads or writes them.
"""

import json
import logging
import math
import os
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import numpy as np

from astrometricslib._internal.drivers.fits_access import FITS_READ_ERRORS, read_table_file
from astrometricslib._internal.drivers.library_tables import open_library_database, resolve_spectrum_path
from astrometricslib._internal.drivers.stored_quality import stored_signal_to_noise
from astrometricslib.pipelines.spectroscopy.pre_processing.equipment_correction import (
    GRID_STEP_ANGSTROM,
    EquipmentSetup,
    ShapeFit,
    TypedSpectrum,
    is_a_star_check_star,
    is_calibration_star,
)

__all__ = [
    "EquipmentAttempt",
    "EquipmentCorrectionStore",
    "StoredDetectionLimits",
    "StoredShape",
    "store_for_catalog_access",
]

logger = logging.getLogger(__name__)

# The name of the table extension that holds a stored spectrum (the one
# `library_tables` reads).
_SPECTRUM_EXTENSION = "SPECTRUM"

ACCEPTED = "accepted"
REJECTED = "rejected"


@dataclass(frozen=True)
class EquipmentAttempt:
    """One stored build attempt of a setup's shape.

    Attributes
    ----------
    version : `int`
        The attempt's version number, counted up for the setup.
    status : `str`
        ``"accepted"`` or ``"rejected"``.
    setup_fingerprint : `str`
        The setup's fingerprint when the attempt was made.
    typed_spectrum_count : `int`
        How many typed spectra the library held then.
    """

    version: int
    status: str
    setup_fingerprint: str
    typed_spectrum_count: int


@dataclass(frozen=True)
class StoredShape:
    """An accepted shape read back from the library.

    Attributes
    ----------
    version : `int`
        The version number.
    wavelength_angstrom : `numpy.ndarray`
        The grid the shape is sampled on.
    log_shape : `numpy.ndarray`
        The natural log of the shape on that grid.
    star_count : `int`
        How many stars built it.
    night_count : `int`
        How many nights they came from.
    """

    version: int
    wavelength_angstrom: np.ndarray
    log_shape: np.ndarray
    star_count: int
    night_count: int


@dataclass(frozen=True)
class StoredDetectionLimits:
    """One stored measurement of a setup's detection limits.

    Attributes
    ----------
    version : `int`
        The measurement's version number, counted up for the setup.
    status : `str`
        ``"accepted"`` or ``"rejected"``.
    detected_significance, possible_significance : `float`
        The measured significances.
    position_count : `int`
        How many line-free control positions they were measured on.
    spectrum_count : `int`
        How many spectra those positions came from.
    measured_at : `str`
        When it was measured (UTC, ISO text).
    """

    version: int
    status: str
    detected_significance: float
    possible_significance: float
    position_count: int
    spectrum_count: int
    measured_at: str


def store_for_catalog_access(catalog_access: Any) -> EquipmentCorrectionStore | None:
    """Open the equipment tables of the library a catalog access reads.

    Parameters
    ----------
    catalog_access : `Any`
        A catalog access whose ``config`` names the library.

    Returns
    -------
    store : `EquipmentCorrectionStore` or `None`
        The store, or `None` when the settings do not name a library folder
        with a database (a test double or an unset configuration).
    """
    config = getattr(catalog_access, "config", None)
    if config is None:
        return None
    try:
        database_path = os.path.join(str(config.get_library_path()), "astrometrics.db")
        stacks_path = str(config.get_stacks_path())
    except AttributeError, OSError, TypeError, ValueError:
        return None
    if not os.path.isfile(database_path):
        return None
    return EquipmentCorrectionStore(database_path, stacks_path)


class EquipmentCorrectionStore:
    """Reads and writes the ``equipment_*`` tables of one library."""

    def __init__(self, database_path: str, stacks_path: str | None) -> None:
        """Remember where the library is.

        Parameters
        ----------
        database_path : `str`
            The library's ``astrometrics.db``.
        stacks_path : `str` or `None`
            The stacks folder that holds the spectrum files.
        """
        self.database_path = database_path
        self.stacks_path = stacks_path

    def _connect(self) -> sqlite3.Connection:
        """Open the database with the library layout checked.

        Returns
        -------
        connection : `sqlite3.Connection`
            A connection whose rows are read by name.
        """
        connection = open_library_database(self.database_path)
        connection.row_factory = sqlite3.Row
        return connection

    def latest_attempt(self, setup_key: str) -> EquipmentAttempt | None:
        """Give the newest build attempt of a setup, accepted or rejected.

        Parameters
        ----------
        setup_key : `str`
            The setup.

        Returns
        -------
        attempt : `EquipmentAttempt` or `None`
            The attempt, or `None` when none was made.
        """
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT version, status, setup_fingerprint, typed_spectrum_count FROM equipment_corrections "
                "WHERE setup_key = ? ORDER BY version DESC LIMIT 1",
                (setup_key,),
            ).fetchone()
        finally:
            connection.close()
        return None if row is None else EquipmentAttempt(*(row[name] for name in row.keys()))

    def current_shape(self, setup_key: str) -> StoredShape | None:
        """Give the newest accepted shape of a setup.

        Parameters
        ----------
        setup_key : `str`
            The setup.

        Returns
        -------
        shape : `StoredShape` or `None`
            The shape, or `None` when no version was accepted.
        """
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT version, star_count, night_count, detail_json FROM equipment_corrections "
                "WHERE setup_key = ? AND status = ? ORDER BY version DESC LIMIT 1",
                (setup_key, ACCEPTED),
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            return None
        detail = json.loads(row["detail_json"])
        start = float(detail["grid_start_angstrom"])
        values = np.asarray(detail["log_shape"], dtype=float)
        return StoredShape(
            version=int(row["version"]),
            wavelength_angstrom=start + GRID_STEP_ANGSTROM * np.arange(values.size),
            log_shape=values,
            star_count=int(row["star_count"]),
            night_count=int(row["night_count"]),
        )

    def save_attempt(
        self,
        setup_key: str,
        *,
        status: str,
        fingerprint: str,
        typed_spectrum_count: int,
        shape: ShapeFit,
        code_version: str,
        detail: dict[str, Any],
    ) -> int:
        """Store one build attempt, with the next version number.

        Parameters
        ----------
        setup_key : `str`
            The setup.
        status : `str`
            ``"accepted"`` or ``"rejected"``.
        fingerprint : `str`
            The setup's fingerprint now.
        typed_spectrum_count : `int`
            How many typed spectra the library holds.
        shape : `ShapeFit`
            The fitted shape (stored even when rejected, for audit).
        code_version : `str`
            The version of the code that built it.
        detail : `dict`
            Scores and reasons, stored as JSON beside the shape.

        Returns
        -------
        version : `int`
            The version number given.
        """
        payload = {
            **detail,
            "grid_start_angstrom": float(shape.wavelength_angstrom[0]),
            "grid_step_angstrom": GRID_STEP_ANGSTROM,
            "log_shape": [float(value) for value in shape.log_shape],
            "star_ids": list(shape.star_ids),
        }
        connection = self._connect()
        try:
            with connection:
                row = connection.execute(
                    "SELECT COALESCE(MAX(version), 0) FROM equipment_corrections WHERE setup_key = ?",
                    (setup_key,),
                ).fetchone()
                version = int(row[0]) + 1
                connection.execute(
                    "INSERT INTO equipment_corrections (setup_key, version, status, setup_fingerprint, "
                    "typed_spectrum_count, star_count, night_count, code_version, created_at, detail_json) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        setup_key,
                        version,
                        status,
                        fingerprint,
                        typed_spectrum_count,
                        len(shape.star_ids),
                        shape.night_count,
                        code_version,
                        datetime.now(UTC).isoformat(timespec="seconds"),
                        json.dumps(payload),
                    ),
                )
        finally:
            connection.close()
        return version

    def record_a_star_checks(self, setup_key: str, checks: list[dict[str, Any]]) -> None:
        """Store A-star checks; one for a star and stack replaces the older.

        Parameters
        ----------
        setup_key : `str`
            The setup.
        checks : `list` [`dict`]
            Each has ``star_id``, ``stack_id``, ``response_version`` (or
            `None`), ``signal_to_noise``, ``tilt_per_1000_angstrom`` and
            ``ripple``.
        """
        if not checks:
            return
        now = datetime.now(UTC).isoformat(timespec="seconds")
        connection = self._connect()
        try:
            with connection:
                connection.executemany(
                    "INSERT OR REPLACE INTO equipment_a_star_checks (setup_key, star_id, stack_id, "
                    "response_version, signal_to_noise, tilt_per_1000_angstrom, ripple, recorded_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        (
                            setup_key,
                            check["star_id"],
                            str(check["stack_id"]),
                            check["response_version"],
                            float(check["signal_to_noise"]),
                            float(check["tilt_per_1000_angstrom"]),
                            float(check["ripple"]),
                            now,
                        )
                        for check in checks
                    ],
                )
        finally:
            connection.close()

    def recent_a_star_checks(self, setup_key: str, count: int) -> list[tuple[float, float]]:
        """Give a setup's newest A-star checks that still qualify.

        A stored check counts only when its star's library record passes
        `is_a_star_check_star` today: a known E(B-V), a catalog type of an A0
        to A3 dwarf or subgiant, and a name that is not on the exclusion list
        (Vega). Rows stored under looser rules, and rows whose star is no
        longer in the library, are skipped, not deleted.

        Parameters
        ----------
        setup_key : `str`
            The setup.
        count : `int`
            How many qualifying checks to read.

        Returns
        -------
        checks : `list` [`tuple` [`float`, `float`]]
            Each check's residual tilt per 1000 Angstroms and ripple, newest
            first.
        """
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT c.tilt_per_1000_angstrom, c.ripple, s.name, s.data_json "
                "FROM equipment_a_star_checks c JOIN stellar_objects s ON s.id = c.star_id "
                "WHERE c.setup_key = ? ORDER BY c.recorded_at DESC, c.check_key DESC",
                (setup_key,),
            ).fetchall()
        finally:
            connection.close()
        checks: list[tuple[float, float]] = []
        # The spectrum's signal-to-noise was judged when the check was stored,
        # and older rows hold it on another scale, so it is not judged again.
        for row in rows:
            catalog = json.loads(row["data_json"]).get("catalog") or {}
            if is_a_star_check_star(
                catalog.get("spectral_type"),
                math.inf,
                False,
                row["name"] or "",
                catalog.get("reddening_ebv"),
            ):
                checks.append((float(row["tilt_per_1000_angstrom"]), float(row["ripple"])))
                if len(checks) == count:
                    break
        return checks

    def save_detection_limits(self, setup_key: str, status: str, limits: dict[str, Any]) -> int:
        """Store one measurement of a setup's detection limits.

        Parameters
        ----------
        setup_key : `str`
            The setup.
        status : `str`
            ``"accepted"`` or ``"rejected"``. A rejected measurement is kept
            for audit and never read back as current.
        limits : `dict`
            The measurement: ``detected_significance``,
            ``possible_significance``, ``position_count``,
            ``spectrum_count`` and anything else worth keeping (the shape
            version, the reason, the false-alarm goals).

        Returns
        -------
        version : `int`
            The version number given.
        """
        connection = self._connect()
        try:
            with connection:
                row = connection.execute(
                    "SELECT COALESCE(MAX(version), 0) FROM equipment_detection_limits WHERE setup_key = ?",
                    (setup_key,),
                ).fetchone()
                version = int(row[0]) + 1
                connection.execute(
                    "INSERT INTO equipment_detection_limits (setup_key, version, measured_at, limits_json) "
                    "VALUES (?, ?, ?, ?)",
                    (
                        setup_key,
                        version,
                        datetime.now(UTC).isoformat(timespec="seconds"),
                        json.dumps({**limits, "status": status}),
                    ),
                )
        finally:
            connection.close()
        return version

    def detection_limit_history(self, setup_key: str) -> list[StoredDetectionLimits]:
        """Give a setup's stored detection-limit measurements.

        Parameters
        ----------
        setup_key : `str`
            The setup.

        Returns
        -------
        history : `list` [`StoredDetectionLimits`]
            The measurements, accepted and rejected. Empty when none was made.
        """
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT version, measured_at, limits_json FROM equipment_detection_limits "
                "WHERE setup_key = ? ORDER BY version DESC",
                (setup_key,),
            ).fetchall()
        finally:
            connection.close()
        history = []
        for row in rows:
            detail = json.loads(row["limits_json"])
            history.append(
                StoredDetectionLimits(
                    version=int(row["version"]),
                    status=str(detail.get("status", REJECTED)),
                    detected_significance=float(detail["detected_significance"]),
                    possible_significance=float(detail["possible_significance"]),
                    position_count=int(detail.get("position_count", 0)),
                    spectrum_count=int(detail.get("spectrum_count", 0)),
                    measured_at=str(row["measured_at"]),
                )
            )
        return history

    def current_detection_limits(self, setup_key: str) -> StoredDetectionLimits | None:
        """Give the newest accepted detection limits of a setup.

        Parameters
        ----------
        setup_key : `str`
            The setup.

        Returns
        -------
        limits : `StoredDetectionLimits` or `None`
            The limits, or `None` when none was accepted.
        """
        for stored in self.detection_limit_history(setup_key):
            if stored.status == ACCEPTED:
                return stored
        return None

    def _calibration_rows(self, setup: EquipmentSetup) -> list[sqlite3.Row]:
        """Select the stored spectra of a setup whose star may calibrate it.

        Parameters
        ----------
        setup : `EquipmentSetup`
            The camera, grating and focal length.

        Returns
        -------
        rows : `list` [`sqlite3.Row`]
            Each spectrum row whose stack matches the setup, with a catalog
            type, a signal-to-noise and no emission that pass
            `is_calibration_star`. A stack's camera and focal length are its
            observatory configuration's; a stack that names no stored one is
            left out. A spectrum with no `sample_correlation`
            in its extraction record is left out: it was read before the
            error bars held the noise of the empty sky (issue #297), so its
            signal-to-noise is on another scale, about twice as high. It
            counts again once spectroscopy has run on its stack. No spectrum
            file is opened.
        """
        connection = self._connect()
        try:
            if not connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'observatory_configurations'"
            ).fetchone():
                return []
            rows = connection.execute(
                "SELECT p.stack_key, p.file_path, p.is_emission_line_source, "
                "p.result_json, s.id AS star_id, s.name, s.data_json, "
                "k.filter AS stack_filter, json_extract(c.data_json, '$.camera.name') AS camera, "
                "json_extract(c.data_json, '$.telescope.focal_length_mm') AS focal_length_mm "
                "FROM spectra p JOIN stellar_objects s USING (star_key) JOIN stacks k USING (stack_key) "
                "JOIN observatory_configurations c ON c.id = k.configuration_id "
                "WHERE p.file_path IS NOT NULL"
            ).fetchall()
        finally:
            connection.close()
        selected = []
        for row in rows:
            if not setup.matches(row["camera"], row["stack_filter"], row["focal_length_mm"]):
                continue
            result = json.loads(row["result_json"] or "{}")
            extraction = result.get("extraction") or {}
            if not extraction.get("sample_correlation"):
                continue
            catalog = json.loads(row["data_json"]).get("catalog") or {}
            if is_calibration_star(
                catalog.get("spectral_type"),
                stored_signal_to_noise(result.get("quality") or {}),
                bool(row["is_emission_line_source"]),
                str(row["name"] or ""),
            ):
                selected.append(row)
        return selected

    def count_calibration_spectra(self, setup: EquipmentSetup) -> int:
        """Count the stored spectra that may calibrate a setup.

        Parameters
        ----------
        setup : `EquipmentSetup`
            The camera, grating and focal length.

        Returns
        -------
        count : `int`
            The number of spectra `typed_spectra` would try to read.
        """
        return len(self._calibration_rows(setup))

    def typed_spectra(self, setup: EquipmentSetup) -> list[TypedSpectrum]:
        """Read the stored spectra a setup's shape is built from.

        Only a spectrum whose star passes `is_calibration_star` and that has
        a quantum-efficiency-corrected array and a recorded airmass is read.
        That flux was never touched by a response, so spectra made under any
        earlier version are equal inputs.

        Parameters
        ----------
        setup : `EquipmentSetup`
            The camera, grating and focal length.

        Returns
        -------
        spectra : `list` [`TypedSpectrum`]
            The spectra.
        """
        if self.stacks_path is None:
            return []
        spectra = []
        for row in self._calibration_rows(setup):
            spectrum = self._typed_spectrum(row)
            if spectrum is not None:
                spectra.append(spectrum)
        return spectra

    def _typed_spectrum(self, row: sqlite3.Row) -> TypedSpectrum | None:
        """Make one typed spectrum from a library row and its file.

        Parameters
        ----------
        row : `sqlite3.Row`
            A row of the query in `typed_spectra`.

        Returns
        -------
        spectrum : `TypedSpectrum` or `None`
            The spectrum, or `None` when the star has no catalog type, the
            record has no airmass, or the file has no usable arrays.
        """
        catalog = (json.loads(row["data_json"]).get("catalog")) or {}
        catalog_type = catalog.get("spectral_type")
        if not catalog_type:
            return None
        result = json.loads(row["result_json"])
        calibration = result.get("calibration") or {}
        airmass = (calibration.get("extinction_correction") or {}).get("target_airmass")
        if airmass is None:
            return None
        path = resolve_spectrum_path(str(row["file_path"]), str(self.stacks_path))
        try:
            _, columns = read_table_file(path, _SPECTRUM_EXTENSION)
        except FITS_READ_ERRORS:
            logger.info("Equipment correction: the spectrum file %s could not be read.", path)
            return None
        if "QE_FLUX" not in columns:
            return None
        wavelength = columns["WAVELENGTH"]
        flux = columns["QE_FLUX"]
        mask = columns.get("MASK", np.zeros(wavelength.size))
        flux = np.where(mask > 0, np.nan, flux)
        zero_point = calibration.get("wavelength_zero_point") or {}
        zero_point_uncertainty = (
            zero_point.get("uncertainty_angstrom") if zero_point.get("is_applied") else None
        )
        resolution_element = (result.get("extraction") or {}).get("resolution_element_angstrom")
        mid_exposure = (calibration.get("differential_refraction") or {}).get("mid_exposure_utc") or ""
        ebv = catalog.get("reddening_ebv")
        return TypedSpectrum(
            star_id=str(row["star_id"]),
            name=str(row["name"] or ""),
            stack_key=int(row["stack_key"]),
            night=str(mid_exposure)[:10],
            catalog_type=str(catalog_type),
            signal_to_noise=float(stored_signal_to_noise(result.get("quality") or {}) or 0.0),
            is_emission=bool(row["is_emission_line_source"]),
            reddening_ebv=None if ebv is None else float(ebv),
            airmass=float(airmass),
            wavelength_angstrom=wavelength,
            flux=flux,
            resolution_element_angstrom=None if resolution_element is None else float(resolution_element),
            zero_point_uncertainty_angstrom=(
                None if zero_point_uncertainty is None else float(zero_point_uncertainty)
            ),
        )
