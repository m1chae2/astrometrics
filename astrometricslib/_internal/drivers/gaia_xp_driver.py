"""Purpose: The Gaia XP driver, which fetches and caches Gaia DR3 XP spectra.

Description: `AstroqueryGaiaXpDriver` implements the `GaiaXpDriver`
interface (`drivers/interfaces/gaia_xp_driver.py`) with astroquery's Gaia
archive client.

Downloading a spectrum takes seconds and a spectroscopy run asks for the same
star once per frame, so every answer is kept on disk. The cache follows the
same location rule as the Gaia star catalog cache (`drivers/catalog_store.py`):
it lives in the ``catalogs`` folder of the cache folder
(``~/.cache/astrometrics``), in the sub-folder ``gaia_xp``. Deleting it only
costs a new download. There is one compressed NumPy file (``.npz``) per
Gaia source id. Each file holds the wavelengths, the flux, the flux error, the
source id and the date the spectrum was downloaded. A Gaia DR3 spectrum never
changes, so a cached file is never refreshed. A source that the archive says
has no XP spectrum is cached too, as a file with empty arrays, so it is not
asked about again.

A source with no XP spectrum gives `None`. A failed download (no network, a
server error, a reply that cannot be read, or no answer inside the Gaia XP
service's time limit, see ``outside_services``) raises `GaiaXpDownloadError`,
so the caller can tell it from a missing spectrum. A failed download is
logged once per driver, at the debug level: the pipeline that asked says so
once per run. It is not cached. The time limit is kept inside the gateway
call, so one timeout, or repeated server errors, make the outside-service
gateway pause the Gaia archive, and the driver then raises at once during that
pause. A run with the network down does not wait for a timeout on every star
of every frame.

`prefetch_spectra` asks for many sources in one request (the archive's data
link service takes a list of ids), `BATCH_SIZE` at a time, and caches each
answer. A pipeline calls it once, before its per-star loop, so a crowded field
is a few requests and not one per star.

The spectroscopy pipeline does not download at present. The archive builds each
spectrum in about 28 seconds, so a request for a whole field always ran out of
time. The pipeline asks `has_cached_spectrum` and reads only what is on disk;
the download code is kept for when the archive can be asked another way.
"""

import logging
import os
import re
import tempfile
import threading
import zipfile
from collections.abc import Iterable
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np

from astrometricslib._internal.drivers import outside_services
from astrometricslib._internal.drivers.interfaces.gaia_xp_driver import GaiaXpDownloadError, GaiaXpDriver
from astrometricslib.foundation.config import AppConfiguration, get_configuration
from astrometricslib.foundation.errors import ExternalServiceError
from astrometricslib.foundation.offline import OfflineModeError, require_online
from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.paths import catalog_cache_directory
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.utilities.exceptions import ONLINE_QUERY_ERRORS

logger = logging.getLogger(__name__)

# The sub-folder of the cache's ``catalogs`` folder that holds the cache.
CACHE_FOLDER_NAME = "gaia_xp"

# How many sources one batch download asks for. The archive's data link
# service takes a list of ids, so a crowded field (about 160 stars in M 13) is
# a few requests instead of one for each star. A spectrum file is a few tens of
# kilobytes, so 50 sources is a reply of about 1 to 2 MB, small enough to come
# back inside the service's time limit, and a failed batch costs one request.
# A design choice, not a measured limit.
BATCH_SIZE = 50

# The longest run of digits that cannot be a source id is shorter than this.
# Gaia DR3 source ids have 9 to 19 digits; a file name with fewer digits in a
# row is not read as a source id.
_MINIMUM_SOURCE_ID_DIGITS = 6

# Gaia's sampled XP spectra are in nanometres; the library works in Angstroms.
ANGSTROM_PER_NANOMETRE = 10.0

# The fewest samples a downloaded spectrum must have to be believed. Gaia's
# sampled spectra have 343 (336 to 1020 nm in 2 nm steps).
MINIMUM_SAMPLE_COUNT = TunedParameter(
    name="internal.minimum_sample_count",
    default=10,
    unit="samples",
    description="Fewest usable samples needed to compare a spectrum with Gaia XP.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.EQUIPMENT_PROFILE,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-D29",
)

# The errors a download can raise: the online-query errors, a reply that is
# not a valid zip file, and astroquery's own RuntimeError, KeyError and
# IndexError for a reply with no usable table.
_DOWNLOAD_ERRORS = (
    ExternalServiceError,
    *ONLINE_QUERY_ERRORS,
    zipfile.BadZipFile,
    RuntimeError,
    KeyError,
    IndexError,
)


def gaia_xp_cache_path(config: AppConfiguration) -> Path:
    """Find where the Gaia XP spectrum cache lives on disk.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings. Unused: the cache is in the shared catalog
        cache folder, not in the library.

    Returns
    -------
    path : `pathlib.Path`
        The cache folder. It can be deleted and downloaded again. It may
        not exist yet, which only means nothing has been cached.
    """
    return Path(catalog_cache_directory()) / CACHE_FOLDER_NAME


class AstroqueryGaiaXpDriver(GaiaXpDriver):
    """Fetches Gaia DR3 XP spectra with astroquery and caches them on disk.

    Parameters
    ----------
    config : `AppConfiguration`, optional
        The application settings, used to find the cache folder. The current
        settings are loaded when this is left out.
    cache_directory : `pathlib.Path`, optional
        The cache folder to use instead of the one the settings give. Tests
        pass a temporary folder.
    """

    def __init__(self, config: AppConfiguration | None = None, cache_directory: Path | None = None) -> None:
        """Choose the cache folder and set up the failure handling.

        Parameters
        ----------
        config : `AppConfiguration`, optional
            The application settings, used to find the cache folder.
        cache_directory : `pathlib.Path`, optional
            The cache folder to use instead of the one the settings give.
        """
        if cache_directory is not None:
            self.cache_directory = Path(cache_directory)
        else:
            self.cache_directory = gaia_xp_cache_path(config or get_configuration())
        # One download at a time: astroquery writes a temporary folder in the
        # working directory, named from the clock, so two at once could clash.
        self._download_lock = threading.Lock()
        self._failure_logged = False

    def cache_file(self, source_id: int) -> Path:
        """Give the path of one source's cache file.

        Parameters
        ----------
        source_id : `int`
            The Gaia DR3 source id.

        Returns
        -------
        path : `pathlib.Path`
            The ``.npz`` file, which may not exist.
        """
        return self.cache_directory / f"gaia_dr3_{int(source_id)}.npz"

    def download_date(self, source_id: int) -> str | None:
        """Say when a source's spectrum was downloaded.

        Parameters
        ----------
        source_id : `int`
            The Gaia DR3 source id.

        Returns
        -------
        downloaded_on : `str` or `None`
            The date as ``YYYY-MM-DD``, or `None` when the source is not in
            the cache.
        """
        try:
            with np.load(self.cache_file(source_id), allow_pickle=False) as stored:
                return str(stored["downloaded_on"])
        except OSError, ValueError, KeyError, zipfile.BadZipFile:
            return None

    def has_cached_spectrum(self, source_id: int) -> bool:
        """Say whether a source is in the disk cache. Sends no request.

        A source cached as having no XP spectrum counts as cached.

        Parameters
        ----------
        source_id : `int`
            The Gaia DR3 source id.

        Returns
        -------
        cached : `bool`
            `True` when `sampled_spectrum` would read the cache.
        """
        return self._read_cache(int(source_id)) is not None

    def sampled_spectrum(self, source_id: int) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
        """Give the sampled XP spectrum of one Gaia DR3 source.

        The cache is read first. A source that is not cached is downloaded
        and the answer is cached.

        Parameters
        ----------
        source_id : `int`
            The Gaia DR3 source id.

        Returns
        -------
        spectrum : `tuple` or `None`
            The wavelengths in Angstroms, the flux in W m^-2 nm^-1 and its
            error, or `None` when the source has no XP spectrum.

        Raises
        ------
        GaiaXpDownloadError
            If the download failed, or if downloads are paused after an
            earlier failure.
        """
        source_id = int(source_id)
        cached = self._read_cache(source_id)
        if cached is not None:
            return cached if cached[0].size else None
        try:
            require_online("the Gaia archive")
        except OfflineModeError as offline_error:
            # Not a failed download: nothing was tried, so no pause starts.
            raise GaiaXpDownloadError(str(offline_error)) from offline_error
        with self._download_lock:
            # A second caller waited on the lock: the first may have cached it.
            cached = self._read_cache(source_id)
            if cached is not None:
                return cached if cached[0].size else None
            try:
                spectrum = self._download(source_id)
            except _DOWNLOAD_ERRORS as download_error:
                self._note_failure(source_id, download_error)
                raise GaiaXpDownloadError(
                    f"the Gaia XP spectrum of source {source_id} could not be downloaded: {download_error}"
                ) from download_error
            self._write_cache(source_id, spectrum)
        return spectrum

    def prefetch_spectra(self, source_ids: Iterable[int]) -> None:
        """Download many sources' spectra in as few requests as possible.

        The sources already cached are left out. The others are asked for
        `BATCH_SIZE` at a time and every answer is cached, a source the
        archive has no spectrum for as "none". Later `sampled_spectrum` calls
        for these sources read the cache and send nothing.

        Parameters
        ----------
        source_ids : `Iterable` [`int`]
            The Gaia DR3 source ids the run will ask for.

        Raises
        ------
        GaiaXpDownloadError
            If a download failed or Gaia is paused. The prefetch stops at
            that batch, so a failure costs one request. Batches already
            answered stay cached.
        """
        wanted = sorted({int(source_id) for source_id in source_ids})
        missing = [source_id for source_id in wanted if self._read_cache(source_id) is None]
        if not missing:
            return
        try:
            require_online("the Gaia archive")
        except OfflineModeError as offline_error:
            raise GaiaXpDownloadError(str(offline_error)) from offline_error
        with self._download_lock:
            for start in range(0, len(missing), BATCH_SIZE):
                # A second caller may have cached some while this one waited.
                batch = [
                    source_id
                    for source_id in missing[start : start + BATCH_SIZE]
                    if self._read_cache(source_id) is None
                ]
                if not batch:
                    continue
                try:
                    spectra = _spectra_from_files(self._load(batch), batch)
                except _DOWNLOAD_ERRORS as download_error:
                    self._note_failure(batch[0], download_error)
                    raise GaiaXpDownloadError(
                        f"the Gaia XP spectra of {len(batch)} sources could not be downloaded: "
                        f"{download_error}"
                    ) from download_error
                for source_id in batch:
                    self._write_cache(source_id, spectra.get(source_id))

    def _read_cache(self, source_id: int) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
        """Read one source from the cache.

        Parameters
        ----------
        source_id : `int`
            The Gaia DR3 source id.

        Returns
        -------
        spectrum : `tuple` or `None`
            The three arrays (empty arrays for a source known to have no XP
            spectrum), or `None` when the source is not cached or its file
            cannot be read.
        """
        path = self.cache_file(source_id)
        if not path.exists():
            return None
        try:
            with np.load(path, allow_pickle=False) as stored:
                return (
                    np.asarray(stored["wavelength_angstrom"], dtype=float),
                    np.asarray(stored["flux"], dtype=float),
                    np.asarray(stored["flux_error"], dtype=float),
                )
        except OSError, ValueError, KeyError, zipfile.BadZipFile:
            logger.warning("Ignoring an unreadable Gaia XP cache file: %s", path)
            return None

    def _write_cache(
        self, source_id: int, spectrum: tuple[np.ndarray, np.ndarray, np.ndarray] | None
    ) -> None:
        """Save one source to the cache, with today's date.

        The file is written under a temporary name and then renamed, so a
        second process reading the cache never sees half a file.

        Parameters
        ----------
        source_id : `int`
            The Gaia DR3 source id.
        spectrum : `tuple` or `None`
            The three arrays, or `None` to record that the source has no XP
            spectrum.
        """
        wavelength, flux, flux_error = spectrum if spectrum is not None else (np.empty(0),) * 3
        try:
            self.cache_directory.mkdir(parents=True, exist_ok=True)
            handle, temporary_name = tempfile.mkstemp(dir=self.cache_directory, suffix=".tmp")
            with os.fdopen(handle, "wb") as temporary_file:
                np.savez_compressed(
                    temporary_file,
                    wavelength_angstrom=wavelength,
                    flux=flux,
                    flux_error=flux_error,
                    source_id=np.int64(source_id),
                    downloaded_on=np.array(date.today().isoformat()),
                )
            os.replace(temporary_name, self.cache_file(source_id))
        except OSError as write_error:
            logger.warning("Could not cache the Gaia XP spectrum of %s: %s", source_id, write_error)

    def _note_failure(self, source_id: int, download_error: Exception) -> None:
        """Record a failed download: log it once, at the debug level.

        The pipeline that asked for the spectra writes the one warning of the
        run (a service that is down is a status, not an error).

        Parameters
        ----------
        source_id : `int`
            The source whose download failed.
        download_error : `Exception`
            What went wrong.
        """
        if not self._failure_logged:
            self._failure_logged = True
            logger.debug(
                "Gaia XP download failed for source %s (%s); a failure pauses the Gaia archive.",
                source_id,
                download_error,
            )

    def _download(self, source_id: int) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
        """Download one source's sampled XP spectrum from the Gaia archive.

        Parameters
        ----------
        source_id : `int`
            The Gaia DR3 source id.

        Returns
        -------
        spectrum : `tuple` or `None`
            The wavelengths in Angstroms, the flux and its error, or `None`
            when the archive answered that the source has no XP spectrum.

        Notes
        -----
        A `ServiceTimeoutError` comes if the archive does not answer within
        the Gaia XP service's time limit. Other errors come straight from
        astroquery.
        """
        return _spectrum_from_files(self._load([source_id]))

    def _load(self, source_ids: list[int]) -> object:
        """Send one download request for one or more sources.

        Parameters
        ----------
        source_ids : `list` [`int`]
            The Gaia DR3 source ids, all in the one request.

        Returns
        -------
        files : `object`
            The archive's reply: a dictionary from file name to a list of
            tables.
        """
        return outside_services.gaia_archive_load_data(
            ids=source_ids,
            data_release="Gaia DR3",
            retrieval_type="XP_SAMPLED",
            data_structure="DATAMODEL_STANDARD",
            format="csv",
        )


def _spectrum_from_files(files: object) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    """Turn the archive's reply into three arrays.

    Parameters
    ----------
    files : `object`
        The reply of ``Gaia.load_data``: a dictionary from file name to a list
        of tables. An empty dictionary means the source has no such spectrum.

    Returns
    -------
    spectrum : `tuple` or `None`
        The wavelengths in Angstroms (increasing), the flux and its error,
        with samples that are not finite dropped. `None` when the reply is
        empty.

    Raises
    ------
    ValueError
        If the reply is not a dictionary, or its table lacks the columns
        ``wavelength``, ``flux`` and ``flux_error``, or has too few samples.
    """
    if not isinstance(files, dict):
        raise ValueError("the Gaia archive reply is not a dictionary of files")
    if not files:
        return None
    return _spectrum_from_table(next(iter(files.values()))[0])


def _spectrum_from_table(table: Any) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Turn one reply table into three arrays.

    Parameters
    ----------
    table : `astropy.table.Table`
        One source's table, with the columns ``wavelength`` (nm), ``flux`` and
        ``flux_error``.

    Returns
    -------
    spectrum : `tuple`
        The wavelengths in Angstroms (increasing), the flux and its error,
        with samples that are not finite dropped.

    Raises
    ------
    ValueError
        If the table lacks a column or has too few usable samples.
    """
    try:
        wavelength = np.asarray(table["wavelength"], dtype=float) * ANGSTROM_PER_NANOMETRE
        flux = np.asarray(table["flux"], dtype=float)
        flux_error = np.asarray(table["flux_error"], dtype=float)
    except (KeyError, TypeError) as column_error:
        raise ValueError("the Gaia XP table lacks a wavelength, flux or flux_error column") from column_error
    usable = np.isfinite(wavelength) & np.isfinite(flux) & np.isfinite(flux_error)
    if usable.sum() < resolve(MINIMUM_SAMPLE_COUNT).value:
        raise ValueError("the Gaia XP table has too few usable samples")
    order = np.argsort(wavelength[usable])
    return wavelength[usable][order], flux[usable][order], flux_error[usable][order]


def _source_id_of_file(name: str, tables: Any) -> int | None:
    """Find which source a file of a batch reply belongs to.

    Parameters
    ----------
    name : `str`
        The file name, which holds the source id (for example
        ``XP_SAMPLED-Gaia DR3 4295806720.csv``).
    tables : `list`
        The file's tables. The first one's ``source_id`` column is read when
        it has one.

    Returns
    -------
    source_id : `int` or `None`
        The id from the ``source_id`` column, else the last long run of digits
        in the file name, else `None`.
    """
    table = tables[0]
    if "source_id" in table.colnames and len(table):
        return int(table["source_id"][0])
    digit_runs = re.findall(rf"\d{{{_MINIMUM_SOURCE_ID_DIGITS},}}", name)
    return int(digit_runs[-1]) if digit_runs else None


def _spectra_from_files(
    files: object, wanted_ids: list[int]
) -> dict[int, tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """Turn a batch reply into one spectrum for each source that has one.

    Parameters
    ----------
    files : `object`
        The reply of ``Gaia.load_data`` for several sources: a dictionary from
        file name to a list of tables, one file for each source that has a
        spectrum. A source with none has no file.
    wanted_ids : `list` [`int`]
        The sources asked for. A file for any other source is ignored.

    Returns
    -------
    spectra : `dict` [`int`, `tuple`]
        The wavelengths in Angstroms, the flux and its error of each source
        that has a spectrum. A wanted source missing from it has none.

    Raises
    ------
    ValueError
        If the reply is not a dictionary, if it holds files but none can be
        matched to a wanted source (so an unreadable reply is not mistaken for
        "no spectra"), or if a table cannot be read.
    """
    if not isinstance(files, dict):
        raise ValueError("the Gaia archive reply is not a dictionary of files")
    wanted = set(wanted_ids)
    spectra: dict[int, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
    for name, tables in files.items():
        source_id = _source_id_of_file(str(name), tables)
        if source_id in wanted:
            spectra[source_id] = _spectrum_from_table(tables[0])
    if files and not spectra:
        raise ValueError("no file of the Gaia archive reply matches a source that was asked for")
    return spectra
