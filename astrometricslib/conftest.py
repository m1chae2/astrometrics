"""Setup tools for running the astrometricslib tests.

The temporary library, database and settings file the tests use are made once
for the whole repository, in the root `conftest.py`. This file adds only what
the astrometricslib tests need on top of them: a small synthetic library
(fake images and a fake database), fake connections to online astronomy
databases so tests run offline, and a stop on starting Siril for previews.
"""

import os
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

# Set the testing flag immediately so any module loading later sees it
os.environ["ASTROMETRICS_TESTING"] = "1"

# Use the headless Agg backend for Matplotlib, to avoid Tkinter warnings
import matplotlib

matplotlib.use("Agg")

# Populate synthetic test data for CI/CD environment
import astropy.io.fits as fits
import numpy as np


def _seed_synthetic_test_library(directories: SimpleNamespace) -> None:
    """Create fake images and a fake database for testing.

    Parameters
    ----------
    directories : `types.SimpleNamespace`
        The shared test folders (see the root `conftest.py`).

    Raises
    ------
    RuntimeError
        If it accidentally points to your real database instead of the
        safe temporary one.
    """
    m81_dir = directories.frames / "lights" / "M 81" / "ZWO ASI 533MM Pro"
    vega_dir = directories.frames / "lights" / "Vega"
    m13_dir = directories.frames / "lights" / "M 13"

    m81_dir.mkdir(parents=True, exist_ok=True)
    vega_dir.mkdir(parents=True, exist_ok=True)
    m13_dir.mkdir(parents=True, exist_ok=True)

    # 1. Create synthetic FITS images with headers
    arr = np.zeros((100, 100), dtype=np.float32)
    # Add synthetic star peak
    arr[50, 50] = 5000.0

    frame_records = []
    for i in range(3):
        frame_path = str(m81_dir / f"M81_Light_00{i + 1}.fits")
        hdu = fits.PrimaryHDU(arr)
        hdu.header["OBJECT"] = "M 81"
        hdu.header["FILTER"] = "L"
        hdu.header["INSTRUME"] = "ZWO ASI 533MM Pro"
        hdu.header["EXPOSURE"] = 30.0
        hdu.header["DATE-OBS"] = f"2026-05-01T00:0{i}:00"
        hdu.writeto(frame_path, overwrite=True)

        from astrometricslib import FrameRecord
        from astrometricslib.models.target import FrameCapture

        frame_records.append(
            FrameRecord(
                path=frame_path,
                capture=FrameCapture(
                    filter="Luminance",
                    camera="ZWO ASI 533MM Pro",
                    started_at=1777507200.0 + i * 60,
                    exposure_s=30.0,
                ),
            )
        )

    vega_fits = str(vega_dir / "Vega_Stacked.fits")
    vega_hdu = fits.PrimaryHDU(arr)
    vega_hdu.header["OBJECT"] = "Vega"
    vega_hdu.writeto(vega_fits, overwrite=True)

    m13_fits = str(m13_dir / "M_13_Stacked.fits")
    m13_hdu = fits.PrimaryHDU(arr)
    m13_hdu.header["OBJECT"] = "M 13"
    m13_hdu.writeto(m13_fits, overwrite=True)

    # 2. Seed SQLite database
    from astrometricslib import Target
    from astrometricslib._internal.drivers.local_database import save_target
    from astrometricslib.foundation.config import AppConfiguration

    app_config = AppConfiguration()
    resolved_library_path = Path(str(app_config.get_library_path())).resolve()
    # Resolved like the library path, so both use the same spelling. Windows
    # can name one folder two ways (a short RUNNER~1 form and the full
    # runneradmin name on a CI runner), and only resolving makes them equal.
    sandbox = Path(directories.temp).resolve()
    if sandbox not in resolved_library_path.parents and resolved_library_path != sandbox:
        raise RuntimeError(
            "Refusing to seed synthetic test data: resolved library path "
            f"'{resolved_library_path}' is outside the sandboxed test directory "
            f"'{directories.temp}'. This would overwrite the real production "
            "astrometrics.db. Check AppConfiguration._find_config_file patching."
        )

    t_m81 = Target(id="M 81", sky=SkyCoord("9h55m33s", "69d03m55s"), frames=frame_records)
    t_vega = Target(id="Vega", sky=SkyCoord("18h36m56s", "38d47m01s"))
    t_m13 = Target(id="M 13", sky=SkyCoord("16h41m41s", "36d27m35s"))

    save_target(app_config=app_config, target=t_m81)
    save_target(app_config=app_config, target=t_vega)
    save_target(app_config=app_config, target=t_m13)


# 5. Mock astroquery to avoid external calls
from unittest.mock import MagicMock

from astropy.coordinates import SkyCoord

# The exception classes the library already holds (set by the root conftest)
# are kept, so a test that raises one is caught by the library's own handlers.
_earlier_exceptions = sys.modules.get("astroquery.exceptions")
mock_astroquery = MagicMock()
sys.modules["astroquery"] = mock_astroquery
sys.modules["astroquery.simbad"] = mock_astroquery.simbad
sys.modules["astroquery.astrometry_net"] = mock_astroquery.astrometry_net
sys.modules["astroquery.imcce"] = mock_astroquery.imcce
sys.modules["astroquery.gaia"] = mock_astroquery.gaia
sys.modules["astroquery.vizier"] = mock_astroquery.vizier
# VizieR answers a Gaia cone search with an empty list of tables, as it does
# for a part of the sky with no catalog stars, so no test needs the network.
mock_astroquery.vizier.Vizier.return_value.query_region.return_value = []
# Code catches astroquery's own TimeoutError, so the stand-in must be a
# real exception class rather than a mock attribute.
mock_astroquery.exceptions.TimeoutError = getattr(
    _earlier_exceptions, "TimeoutError", type("TimeoutError", (Exception,), {})
)
mock_astroquery.exceptions.RemoteServiceError = getattr(
    _earlier_exceptions, "RemoteServiceError", type("RemoteServiceError", (Exception,), {})
)
mock_astroquery.exceptions.TableParseError = getattr(
    _earlier_exceptions, "TableParseError", type("TableParseError", (Exception,), {})
)
sys.modules["astroquery.exceptions"] = mock_astroquery.exceptions


@pytest.fixture
def gaia_module(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Give one test its own stand-in for the ``astroquery.gaia`` module.

    The session-wide stand-in above is shared by every test. A test that
    patches an attribute of a shared mock (``monkeypatch.setattr`` on it)
    makes pytest 9.2 and later delete that attribute when the patch is undone,
    and every later test then finds it missing. Code under test imports
    ``Gaia`` from ``astroquery.gaia`` when it runs, so a fresh mock in
    ``sys.modules`` is found there, and it is thrown away after the test.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Puts the stand-in into ``sys.modules`` for this test only.

    Returns
    -------
    module : `unittest.mock.MagicMock`
        The stand-in module. Its ``Gaia`` attribute is the client to patch.
    """
    own_module = MagicMock(name="astroquery.gaia")
    monkeypatch.setitem(sys.modules, "astroquery.gaia", own_module)
    return own_module


def pytest_configure(config: pytest.Config) -> None:
    """Register custom markers to stop pytest from printing warnings."""
    config.addinivalue_line("markers", "slow: marks tests as slow subprocess integration tests")


@pytest.fixture(scope="session", autouse=True)
def synthetic_test_library(test_directories: SimpleNamespace, isolate_config_singleton: object) -> None:
    """Fill the shared test library with fake images and a fake database.

    Runs once per session, after the root `conftest.py` has pointed every
    settings object at the shared test settings file, so nothing is written
    to the real library.

    Parameters
    ----------
    test_directories : `types.SimpleNamespace`
        The shared test folders.
    isolate_config_singleton : `AppConfiguration`
        Makes sure the shared settings object exists and is the test one.
    """
    _seed_synthetic_test_library(test_directories)


@pytest.fixture(autouse=True)
def isolated_outside_services(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Give each test its own outside-service state and stop it sleeping.

    The gateway keeps request times and pauses in a file shared by every
    process. A test must neither read the pauses another test left nor wait
    for a rate limit, so it gets a private file and a wait that does nothing.
    """
    from astrometricslib._internal.drivers.outside_services import gateway, host_state

    monkeypatch.setattr(host_state, "outside_state_path", lambda: tmp_path / "outside_services.db")
    monkeypatch.setattr(gateway, "_sleep", lambda seconds: None)


@pytest.fixture(autouse=True)
def headless_matplotlib() -> None:
    """Draw each test's plots with the headless Agg backend.

    The backend's script console switches Matplotlib, for the whole process,
    to the browser backend (WebAgg) when it builds its workspace. The backend
    tests build that workspace once for the session, so a library test run
    after them in the same process would get browser figures with a toolbar,
    whose default click handler fails on a made-up mouse event. Setting Agg
    once at import is not enough; this puts it back before each test.
    """
    import matplotlib.pyplot as plt

    if matplotlib.get_backend().lower() != "agg":
        plt.switch_backend("Agg")


@pytest.fixture(autouse=True)
def no_stack_plate_solve(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stop tests from plate-solving a stack that has no coordinate solution.

    The noise step solves the stack itself as its last source of a solution
    (`stack_noise._plate_solve_stack_wcs`), which would start the real solver.
    Tests that stack or measure a stack without a solution get a failed solve
    instead. Tests of the fallback replace this stand-in with their own.
    """
    from astrometricslib.pipelines.stacking.post_processing import stack_noise

    def failed_solve(stack_path: str, drivers: object = None) -> tuple[None, str, str]:
        """Give the answer of a solve that was not run.

        Parameters
        ----------
        stack_path : `str`
            The stack that would have been solved (unused).
        drivers : `Drivers`, optional
            The caller's drivers (unused).

        Returns
        -------
        wcs : `None`
            Never a solution.
        reason : `str`
            Says the solve was not run.
        wcs_source : `str`
            The source a solve would have recorded (unused).
        """
        return None, "plate-solving the stack itself was not run in this test", "plate solve of the stack"

    # The real function stays reachable for the test of its own error handling.
    failed_solve.real_function = stack_noise._plate_solve_stack_wcs  # type: ignore[attr-defined]
    monkeypatch.setattr(stack_noise, "_plate_solve_stack_wcs", failed_solve)


@pytest.fixture(autouse=True)
def no_siril_star_lists(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stop tests from starting Siril to measure star widths.

    Every image then has no stars, so its star width is not measured. A test
    that needs widths replaces ``measure_star_shapes`` where it is used.
    """
    from astrometricslib._internal.drivers.siril.stacking.star_lists import StarList

    monkeypatch.setattr(
        "astrometricslib.pipelines.shared.quality.star_shapes.measure_star_lists",
        lambda paths, siril_executable, **options: iter([StarList((), (1, 1)) for _ in paths]),
    )


@pytest.fixture(autouse=True)
def no_siril_stack_preview(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stop tests from starting Siril or GraXpert to draw a preview picture.

    Stacking writes a picture of each finished stack by running GraXpert and
    Siril. Tests that stack with a fake driver must not launch the real
    programs, and the white-balance check must not ask the Gaia archive.
    Tests of the preview code replace these stand-ins with their own.
    """
    monkeypatch.setattr(
        "astrometricslib.pipelines.stacking.post_processing.stack_preview.run_siril_script",
        lambda directory, commands, siril_executable: False,
    )
    monkeypatch.setattr(
        "astrometricslib.pipelines.stacking.post_processing.sun_like_balance.gaia_star_colors_in_footprint",
        lambda corners, margin_degrees, **options: None,
    )
    monkeypatch.setattr(
        "astrometricslib.pipelines.stacking.post_processing.preview_graxpert.flatten_background",
        lambda graxpert_executable, input_path, output_stem: False,
    )
    monkeypatch.setattr(
        "astrometricslib.pipelines.stacking.post_processing.stack_preview.denoise_with_cosmic_clarity",
        lambda executable, input_path, output_path, strength: False,
    )


@pytest.fixture
def make_light_curve() -> Callable[..., Any]:
    """Give a function that builds a star's light-curve table.

    Returns
    -------
    make : `~collections.abc.Callable`
        ``make(frame_paths, ...)`` builds the table with
        `build_light_curve`: one row for each frame path, in time order, with
        a flux that rises by 1 ADU/s a frame from ``base_flux``. Keyword
        arguments: ``target_id``, ``configuration_id``, ``filter_name``,
        ``job_id``, ``first_jd`` (BJD_TDB of the first frame; each later
        frame is 0.01 day after the last), ``base_flux`` and ``exposure_s``.
    """
    from astropy.time import Time

    from astrometricslib.models.light_curve import build_light_curve

    def make(
        frame_paths: list[str],
        *,
        target_id: str = "M 27",
        configuration_id: str = "setup-1",
        filter_name: str = "L",
        job_id: str = "job-1",
        first_jd: float = 2460000.5,
        base_flux: float = 1000.0,
        exposure_s: float = 60.0,
    ) -> Any:
        """Build one light curve.

        Parameters
        ----------
        frame_paths : `list` [`str`]
            The path of the frame of each row.
        target_id : `str`, optional
            The target that holds the frames.
        configuration_id : `str`, optional
            The equipment setup of the frames.
        filter_name : `str`, optional
            The filter of the frames.
        job_id : `str`, optional
            The job that made the rows.
        first_jd : `float`, optional
            BJD_TDB of the first row.
        base_flux : `float`, optional
            The flux of the first row, in ADU per second.
        exposure_s : `float`, optional
            The exposure time of every frame.

        Returns
        -------
        light_curve : `astropy.timeseries.TimeSeries`
            The table.
        """
        count = len(frame_paths)
        flux = base_flux + np.arange(count, dtype=float)
        flux_err = np.full(count, 3.0)
        frames = {
            "exposure_s": [exposure_s] * count,
            "nonlinear": [False] * count,
            "frame_path": list(frame_paths),
            "target_id": [target_id] * count,
            "session_id": ["night-1"] * count,
            "configuration_id": [configuration_id] * count,
            "filter": [filter_name] * count,
            "channel": [""] * count,
            "job_id": [job_id] * count,
        }
        meta = {
            "time_basis": "BJD_TDB",
            "time_site": "test site",
            "saturation_level_adu": 65535.0,
            "nonlinear_level_adu": 60000.0,
        }
        return build_light_curve(
            Time(first_jd + 0.01 * np.arange(count), format="jd", scale="tdb"),
            meta,
            frames,
            flux=flux,
            flux_err=flux_err,
            normalized_flux=np.ones(count),
            normalized_flux_err=np.full(count, 0.003),
            detrended_flux=np.ones(count),
            detrended_flux_err=np.full(count, 0.003),
            airmass=np.full(count, 1.2),
            saturated=np.zeros(count, dtype=bool),
        )

    return make


@pytest.fixture
def make_spectrum() -> Callable[..., Any]:
    """Give a function that builds a star's spectrum record.

    Returns
    -------
    make : `~collections.abc.Callable`
        ``make(...)`` builds the record with `build_stellar_spectrum`: 50
        samples from 4000 to 7000 Angstroms, a type ``"A0"`` and a headline
        signal-to-noise ratio. Keyword arguments: ``target_id``,
        ``configuration_id``, ``filter_name``, ``job_id``,
        ``spectral_type`` and ``signal_to_noise``.
    """
    from astrometricslib.models.stellar_spectrum import (
        SpectrumClassification,
        SpectrumQuality,
        build_stellar_spectrum,
    )

    def make(
        *,
        target_id: str = "M 27",
        configuration_id: str = "setup-1",
        filter_name: str = "Star Analyzer 200",
        job_id: str = "job-1",
        spectral_type: str | None = "A0",
        signal_to_noise: float | None = 40.0,
    ) -> Any:
        """Build one spectrum.

        Parameters
        ----------
        target_id, configuration_id, filter_name, job_id : `str`, optional
            Which stack and job the spectrum came from.
        spectral_type : `str` or `None`, optional
            The spectral type the classification holds.
        signal_to_noise : `float` or `None`, optional
            The headline signal-to-noise ratio, `None` for none.

        Returns
        -------
        spectrum : `StellarSpectrum`
            The record.
        """
        wavelength = np.linspace(4000.0, 7000.0, 50)
        return build_stellar_spectrum(
            wavelength,
            1.0 + 0.1 * np.sin(wavelength / 300.0),
            np.full(50, 0.02),
            target_id=target_id,
            configuration_id=configuration_id,
            filter=filter_name,
            job_id=job_id,
            classification=SpectrumClassification(spectral_type=spectral_type),
            quality=SpectrumQuality(signal_to_noise=signal_to_noise),
            extra_arrays={"TRAIL_Y": np.linspace(100.0, 101.0, 50)},
        )

    return make


@pytest.fixture
def make_star(make_light_curve: Callable[..., Any], make_spectrum: Callable[..., Any]) -> Callable[..., Any]:
    """Give a function that builds a star from the new records.

    Returns
    -------
    make : `~collections.abc.Callable`
        ``make(star_id, ...)`` builds a `StellarObject` with ``sky``
        (and its error and job), and, when asked, ``catalog``,
        ``light_curve`` and ``spectra``. Keyword arguments: ``ra_deg``,
        ``dec_deg``, ``target_ids``, ``with_catalog``, ``frame_paths`` (a
        light curve with a row for each path) and ``spectra`` (a list of
        spectra, for example from ``make_spectrum``).
    """
    import astropy.units as u
    from astropy.coordinates import Angle, SkyCoord

    from astrometricslib.models.catalog_values import _SIMBAD_EPOCH, CatalogValues, _catalog_sky
    from astrometricslib.models.stellar_source import StellarObject

    def make(
        star_id: str,
        *,
        ra_deg: float = 299.9,
        dec_deg: float = 22.7,
        target_ids: list[str] | None = None,
        with_catalog: bool = False,
        frame_paths: list[str] | None = None,
        spectra: list[Any] | None = None,
    ) -> Any:
        """Build one star.

        Parameters
        ----------
        star_id : `str`
            The star's id (also its name).
        ra_deg, dec_deg : `float`, optional
            The position we measured, in degrees.
        target_ids : `list` [`str`], optional
            The targets; ``["M 27"]`` when omitted.
        with_catalog : `bool`, optional
            Give the star SIMBAD catalog values.
        frame_paths : `list` [`str`], optional
            Give the star a light curve with a row for each frame path.
        spectra : `list`, optional
            The star's spectra.

        Returns
        -------
        star : `StellarObject`
            The star.
        """
        fields: dict[str, Any] = {
            "id": star_id,
            "name": star_id,
            "target_ids": target_ids or ["M 27"],
            "sky": SkyCoord(ra_deg * u.deg, dec_deg * u.deg),
            "sky_err": Angle(0.3, u.arcsec),
            "sky_job_id": "job-astrometry",
        }
        if with_catalog:
            fields["catalog"] = CatalogValues(
                source="SIMBAD",
                job_id="job-astrometry",
                sky=_catalog_sky(ra_deg, dec_deg, _SIMBAD_EPOCH),
                aliases=[f"{star_id} alias"],
                spectral_type="A0V",
                object_types=["*"],
                mag=5.5,
                band="V",
            )
        if frame_paths:
            fields["light_curve"] = make_light_curve(frame_paths, target_id=fields["target_ids"][0])
        if spectra is not None:
            fields["spectra"] = spectra
        return StellarObject(**fields)

    return make
