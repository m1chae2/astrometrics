"""Purpose: Tests for the Gaia XP driver and its on-disk cache.

Description: The driver fetches Gaia DR3 XP spectra with astroquery and keeps
each answer in a compressed NumPy file. These tests replace astroquery's
download with a function that returns a canned reply or fails, and check that
the cache round-trips and records the download date, that a source with no XP
spectrum is remembered, that a failed download raises `GaiaXpDownloadError`
and is logged once, and that the cache folder follows the same location rule
as the Gaia star catalog cache. The fail-fast tests check that a hung or
failing archive is asked once, not once per star, and that a batch download
asks for many sources in one request. No network is used.
"""

import dataclasses
import logging
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import numpy as np
import pytest
from astropy.table import Table

from astrometricslib._internal.drivers import gaia_xp_driver as driver_module
from astrometricslib._internal.drivers import outside_services
from astrometricslib._internal.drivers.catalog_store import get_catalog_cache_path
from astrometricslib._internal.drivers.driver_set import Drivers
from astrometricslib._internal.drivers.gaia_xp_driver import (
    AstroqueryGaiaXpDriver,
    _spectrum_from_files,
    gaia_xp_cache_path,
)
from astrometricslib._internal.drivers.interfaces.gaia_xp_driver import GaiaXpDownloadError, GaiaXpDriver
from astrometricslib._internal.drivers.outside_services import clients as clients_module
from astrometricslib._internal.drivers.outside_services import host_state

SOURCE_ID = 3225773709225508736


def xp_reply(source_id: int = SOURCE_ID) -> dict[str, list[Table]]:
    """Build a reply shaped like ``Gaia.load_data`` gives for one source.

    Parameters
    ----------
    source_id : `int`, optional
        The source the file is named for.

    Returns
    -------
    files : `dict` [`str`, `list` [`astropy.table.Table`]]
        One file name mapped to a one-table list. The table holds 343 rows,
        336 to 1020 nm in steps of 2 nm, in the archive's units.
    """
    wavelength_nm = np.arange(336.0, 1021.0, 2.0)
    table = Table({
        "source_id": np.full(wavelength_nm.size, source_id),
        "wavelength": wavelength_nm,
        "flux": 1e-12 * np.exp(-(((wavelength_nm - 550.0) / 300.0) ** 2)),
        "flux_error": np.full(wavelength_nm.size, 1e-14),
    })
    return {f"XP_SAMPLED_Gaia_DR3_{source_id}.csv": [table]}


@pytest.fixture
def archive(monkeypatch: pytest.MonkeyPatch, gaia_module: MagicMock) -> SimpleNamespace:
    """Replace the Gaia archive client's download with a controllable one.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Replaces the download.
    gaia_module : `unittest.mock.MagicMock`
        This test's own stand-in for ``astroquery.gaia`` (see `conftest.py`).

    Returns
    -------
    state : `types.SimpleNamespace`
        ``calls`` lists the first source id of each request and ``id_lists``
        lists every request's source ids. Set ``reply`` to the reply
        to give, or ``error`` to an exception to raise.
    """
    state = SimpleNamespace(calls=[], id_lists=[], reply=xp_reply(), error=None)

    def load_data(*, ids: list[int], **keywords: Any) -> dict[str, list[Table]]:
        """Stand in for ``Gaia.load_data``.

        Returns
        -------
        files : `dict`
            The configured reply. The configured error, when there is one,
            is raised instead.

        """
        state.calls.append(ids[0])
        state.id_lists.append(list(ids))
        state.keywords = keywords
        if state.error is not None:
            raise state.error
        return state.reply

    monkeypatch.setattr(gaia_module.Gaia, "load_data", load_data, raising=False)
    return state


def test_the_driver_asks_for_a_data_structure_the_archive_accepts(
    tmp_path: Path, archive: SimpleNamespace
) -> None:
    """The request names the one-row-per-wavelength structure the reader needs.

    The archive answers HTTP 500 to the retired ``INDIVIDUAL`` structure, and
    ``DATAMODEL_GAIA`` holds a whole spectrum in one row.
    """
    AstroqueryGaiaXpDriver(cache_directory=tmp_path).sampled_spectrum(SOURCE_ID)
    assert archive.keywords["data_structure"] == "DATAMODEL_STANDARD"
    assert archive.keywords["retrieval_type"] == "XP_SAMPLED"


def test_the_driver_is_a_gaia_xp_driver(tmp_path: Path) -> None:
    """The concrete driver implements the interface."""
    assert isinstance(AstroqueryGaiaXpDriver(cache_directory=tmp_path), GaiaXpDriver)


def test_a_download_gives_angstroms_flux_and_error_in_order(tmp_path: Path, archive: SimpleNamespace) -> None:
    """The archive's nanometres become Angstroms and the arrays line up."""
    driver = AstroqueryGaiaXpDriver(cache_directory=tmp_path)

    wavelength, flux, flux_error = driver.sampled_spectrum(SOURCE_ID)

    assert archive.calls == [SOURCE_ID]
    assert wavelength.size == flux.size == flux_error.size == 343
    assert wavelength[0] == pytest.approx(3360.0)
    assert wavelength[-1] == pytest.approx(10200.0)
    assert np.all(np.diff(wavelength) == pytest.approx(20.0))
    assert flux.max() == pytest.approx(1e-12, rel=0.2)


def test_the_cache_round_trips_and_a_second_request_does_not_download(
    tmp_path: Path, archive: SimpleNamespace
) -> None:
    """A cached spectrum is read back identically, even by a new driver."""
    first = AstroqueryGaiaXpDriver(cache_directory=tmp_path).sampled_spectrum(SOURCE_ID)
    assert (tmp_path / f"gaia_dr3_{SOURCE_ID}.npz").exists()

    second = AstroqueryGaiaXpDriver(cache_directory=tmp_path).sampled_spectrum(SOURCE_ID)

    assert archive.calls == [SOURCE_ID]
    for downloaded, cached in zip(first, second, strict=True):
        assert np.array_equal(downloaded, cached)


def test_the_cache_records_the_download_date(tmp_path: Path, archive: SimpleNamespace) -> None:
    """The date of the download is stored with the spectrum."""
    driver = AstroqueryGaiaXpDriver(cache_directory=tmp_path)
    assert driver.download_date(SOURCE_ID) is None

    driver.sampled_spectrum(SOURCE_ID)

    date_text = driver.download_date(SOURCE_ID)
    assert date_text is not None
    assert len(date_text) == 10
    assert date_text[4] == "-"
    with np.load(tmp_path / f"gaia_dr3_{SOURCE_ID}.npz", allow_pickle=False) as stored:
        assert int(stored["source_id"]) == SOURCE_ID


def test_a_source_without_xp_gives_none_and_is_remembered(tmp_path: Path, archive: SimpleNamespace) -> None:
    """An empty reply is `None`, and the source is not asked about again."""
    archive.reply = {}
    driver = AstroqueryGaiaXpDriver(cache_directory=tmp_path)

    assert driver.sampled_spectrum(SOURCE_ID) is None
    assert driver.sampled_spectrum(SOURCE_ID) is None

    assert archive.calls == [SOURCE_ID]
    assert driver.download_date(SOURCE_ID) is not None


def test_a_failed_download_raises_is_not_cached_and_is_noted_once_at_debug(
    tmp_path: Path, archive: SimpleNamespace, caplog: pytest.LogCaptureFixture
) -> None:
    """A network failure raises, is noted once at debug, and is not cached.

    The pipeline that asked writes the run's one warning.
    """
    archive.error = OSError("network is down")
    driver = AstroqueryGaiaXpDriver(cache_directory=tmp_path)

    with caplog.at_level(logging.DEBUG, logger=driver_module.logger.name):
        with pytest.raises(GaiaXpDownloadError, match="could not be downloaded"):
            driver.sampled_spectrum(SOURCE_ID)
        with pytest.raises(GaiaXpDownloadError):
            driver.sampled_spectrum(SOURCE_ID + 1)

    warnings = [record for record in caplog.records if "Gaia XP download failed" in record.getMessage()]
    assert len(warnings) == 1
    assert warnings[0].levelno == logging.DEBUG
    assert not list(tmp_path.glob("*.npz"))


def test_repeated_failures_pause_the_archive_until_the_pause_ends(
    tmp_path: Path, archive: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run with the network down pays for two failures, not one per star."""
    archive.error = ConnectionError("network is down")
    driver = AstroqueryGaiaXpDriver(cache_directory=tmp_path)
    for offset in range(2):
        with pytest.raises(GaiaXpDownloadError):
            driver.sampled_spectrum(SOURCE_ID + offset)
    with pytest.raises(GaiaXpDownloadError, match="paused"):
        driver.sampled_spectrum(SOURCE_ID + 2)
    assert archive.calls == [SOURCE_ID, SOURCE_ID + 1]

    # Time passes, and the network comes back.
    real_clock = host_state._clock
    monkeypatch.setattr(host_state, "_clock", lambda: real_clock() + 1e6)
    archive.error = None
    assert driver.sampled_spectrum(SOURCE_ID + 2) is not None
    assert archive.calls == [SOURCE_ID, SOURCE_ID + 1, SOURCE_ID + 2]


def test_a_reply_that_cannot_be_read_raises(tmp_path: Path, archive: SimpleNamespace) -> None:
    """A reply that is not a dictionary of tables is a failed download."""
    archive.reply = "not a reply"
    driver = AstroqueryGaiaXpDriver(cache_directory=tmp_path)

    with pytest.raises(GaiaXpDownloadError):
        driver.sampled_spectrum(SOURCE_ID)
    assert not list(tmp_path.glob("*.npz"))


def test_a_table_without_the_flux_columns_is_refused() -> None:
    """A stalled archive raises after the timeout, not a hang."""
    with pytest.raises(ValueError, match="lacks"):
        _spectrum_from_files({"file.csv": [Table({"wavelength": [1.0, 2.0]})]})
    with pytest.raises(ValueError, match="too few"):
        _spectrum_from_files({"file.csv": [Table({"wavelength": [1.0], "flux": [1.0], "flux_error": [1.0]})]})


def test_a_download_that_never_answers_is_abandoned(
    tmp_path: Path, archive: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, gaia_module: MagicMock
) -> None:
    """A stalled archive raises after the timeout instead of hanging.

    The abandoned download thread may still be waiting for its rate-limit
    slot when the deadline passes. The test waits until that thread has
    reached the stand-in archive, so it cannot call the next test's stand-in.
    """
    release = threading.Event()
    reached = threading.Event()

    def stalled(**_keywords: Any) -> dict[str, list[Table]]:
        """Wait until the test lets go, as a stalled connection would.

        Returns
        -------
        files : `dict`
            An empty reply.
        """
        reached.set()
        release.wait(5.0)
        return {}

    monkeypatch.setattr(gaia_module.Gaia, "load_data", stalled, raising=False)
    monkeypatch.setattr(
        clients_module, "GAIA_XP", dataclasses.replace(outside_services.GAIA_XP, timeout_seconds=0.2)
    )
    driver = AstroqueryGaiaXpDriver(cache_directory=tmp_path)

    try:
        with pytest.raises(GaiaXpDownloadError):
            driver.sampled_spectrum(SOURCE_ID)
    finally:
        reached.wait(10.0)
        release.set()
    assert not list(tmp_path.glob("*.npz"))


def test_an_unreadable_cache_file_is_downloaded_again(tmp_path: Path, archive: SimpleNamespace) -> None:
    """A damaged cache file is ignored and replaced by a fresh download."""
    (tmp_path / f"gaia_dr3_{SOURCE_ID}.npz").write_bytes(b"not an npz file")

    spectrum = AstroqueryGaiaXpDriver(cache_directory=tmp_path).sampled_spectrum(SOURCE_ID)

    assert spectrum is not None
    assert archive.calls == [SOURCE_ID]


def test_the_cache_sits_in_the_catalogs_folder_next_to_the_gaia_star_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The XP cache follows the Gaia catalog cache's location rule."""
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    config = SimpleNamespace(get_library_path=lambda: tmp_path / "library")
    catalogs_folder = tmp_path / "astrometrics" / "catalogs"

    assert gaia_xp_cache_path(config) == catalogs_folder / "gaia_xp"
    assert gaia_xp_cache_path(config).parent == get_catalog_cache_path(config).parent
    assert AstroqueryGaiaXpDriver(config).cache_directory == catalogs_folder / "gaia_xp"


def test_the_driver_set_builds_the_built_in_driver_only_when_none_was_chosen(tmp_path: Path) -> None:
    """`Drivers` gives the chosen driver, else the built-in one."""
    chosen = AstroqueryGaiaXpDriver(cache_directory=tmp_path)

    assert Drivers(gaia_xp=chosen).gaia_xp_or_default() is chosen
    assert Drivers(gaia_xp=chosen).any_chosen
    assert isinstance(Drivers().gaia_xp_or_default(), AstroqueryGaiaXpDriver)
    assert not Drivers().any_chosen


def batch_reply(source_ids: list[int]) -> dict[str, list[Table]]:
    """Build a reply shaped like ``Gaia.load_data`` gives for several sources.

    Parameters
    ----------
    source_ids : `list` [`int`]
        The sources that have a spectrum. Each gets one file.

    Returns
    -------
    files : `dict` [`str`, `list` [`astropy.table.Table`]]
        One file for each source, as `xp_reply` builds them.
    """
    files: dict[str, list[Table]] = {}
    for source_id in source_ids:
        files.update(xp_reply(source_id))
    return files


def test_a_hung_download_pauses_the_archive_so_the_next_star_is_not_asked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gaia_module: MagicMock
) -> None:
    """One timeout is seen by the gateway, which pauses the archive at once.

    Before the fix the deadline sat outside the gateway call, so the gateway
    never saw the timeout and every star waited the full deadline.
    """
    release = threading.Event()
    requests: list[int] = []

    def stalled(**keywords: Any) -> dict[str, list[Table]]:
        """Wait until the test lets go, as a stalled connection would.

        Returns
        -------
        files : `dict`
            An empty reply.
        """
        requests.append(keywords["ids"][0])
        release.wait(5.0)
        return {}

    monkeypatch.setattr(gaia_module.Gaia, "load_data", stalled, raising=False)
    monkeypatch.setattr(
        clients_module, "GAIA_XP", dataclasses.replace(outside_services.GAIA_XP, timeout_seconds=0.2)
    )
    driver = AstroqueryGaiaXpDriver(cache_directory=tmp_path)

    try:
        with pytest.raises(GaiaXpDownloadError):
            driver.sampled_spectrum(SOURCE_ID)
        with pytest.raises(GaiaXpDownloadError, match="paused"):
            driver.sampled_spectrum(SOURCE_ID + 1)
    finally:
        release.set()
    assert requests == [SOURCE_ID]


def test_a_batch_download_asks_for_many_sources_in_one_request(
    tmp_path: Path, archive: SimpleNamespace
) -> None:
    """Prefetching three sources makes one request and fills the cache."""
    ids = [SOURCE_ID, SOURCE_ID + 1, SOURCE_ID + 2]
    # The archive has no spectrum for the third source: its file is absent.
    archive.reply = batch_reply(ids[:2])
    driver = AstroqueryGaiaXpDriver(cache_directory=tmp_path)

    driver.prefetch_spectra(ids)

    assert archive.id_lists == [ids]
    assert driver.sampled_spectrum(ids[0]) is not None
    assert driver.sampled_spectrum(ids[1]) is not None
    assert driver.sampled_spectrum(ids[2]) is None
    assert archive.id_lists == [ids]


def test_a_batch_skips_the_sources_already_cached(tmp_path: Path, archive: SimpleNamespace) -> None:
    """Only the sources missing from the cache are asked for."""
    driver = AstroqueryGaiaXpDriver(cache_directory=tmp_path)
    driver.sampled_spectrum(SOURCE_ID)
    archive.id_lists.clear()
    archive.reply = batch_reply([SOURCE_ID + 1])

    driver.prefetch_spectra([SOURCE_ID, SOURCE_ID + 1])
    driver.prefetch_spectra([SOURCE_ID, SOURCE_ID + 1])

    assert archive.id_lists == [[SOURCE_ID + 1]]


def test_a_long_batch_is_split_into_requests_of_the_batch_size(
    tmp_path: Path, archive: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Five sources with a batch size of two make three requests."""
    monkeypatch.setattr(driver_module, "BATCH_SIZE", 2)
    ids = [SOURCE_ID + offset for offset in range(5)]
    archive.reply = {}
    driver = AstroqueryGaiaXpDriver(cache_directory=tmp_path)

    driver.prefetch_spectra(ids)

    assert [len(request) for request in archive.id_lists] == [2, 2, 1]


def test_a_failed_batch_stops_after_one_request_and_warns_once(
    tmp_path: Path,
    archive: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A server error on the first batch ends the prefetch: one request."""
    monkeypatch.setattr(driver_module, "BATCH_SIZE", 2)
    archive.error = OSError("HTTP 500")
    driver = AstroqueryGaiaXpDriver(cache_directory=tmp_path)

    with caplog.at_level(logging.WARNING, logger=driver_module.logger.name):
        with pytest.raises(GaiaXpDownloadError):
            driver.prefetch_spectra([SOURCE_ID + offset for offset in range(6)])

    assert len(archive.id_lists) == 1
    assert not [record for record in caplog.records if record.levelno >= logging.ERROR]
    assert not list(tmp_path.glob("*.npz"))


def test_a_batch_reply_with_files_but_no_source_ids_is_refused(
    tmp_path: Path, archive: SimpleNamespace
) -> None:
    """A reply whose files match no source is not cached as "none"."""
    archive.reply = {
        "unnamed.csv": [Table({"wavelength": [1.0] * 20, "flux": [1.0] * 20, "flux_error": [1.0] * 20})]
    }
    driver = AstroqueryGaiaXpDriver(cache_directory=tmp_path)

    with pytest.raises(GaiaXpDownloadError):
        driver.prefetch_spectra([SOURCE_ID])
    assert not list(tmp_path.glob("*.npz"))
