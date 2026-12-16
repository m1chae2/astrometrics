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

        frame_records.append(
            FrameRecord(
                path=frame_path,
                filter="Luminance",
                role="LIGHT",
                camera="ZWO ASI 533MM Pro",
                date=f"2026-05-01 00:0{i}:00",
                timestamp=1777507200.0 + i * 60,
                exposure_s=30.0,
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

    t_m81 = Target(id="M 81", right_ascension="09:55:33", declination="+69:03:55", frames=frame_records)
    t_vega = Target(id="Vega", right_ascension="18:36:56", declination="+38:47:01", stacked_image=vega_fits)
    t_m13 = Target(id="M 13", right_ascension="16:41:41", declination="+36:27:35", stacked_image=m13_fits)

    save_target(app_config=app_config, target=t_m81)
    save_target(app_config=app_config, target=t_vega)
    save_target(app_config=app_config, target=t_m13)


# 5. Mock astroquery to avoid external calls
from unittest.mock import MagicMock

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
mock_astroquery.exceptions.TimeoutError = type("TimeoutError", (Exception,), {})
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


def pytest_configure(config) -> None:  # ruff: ignore[missing-type-function-argument]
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
def no_siril_stack_preview(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stop tests from starting Siril or GraXpert to draw a preview picture.

    Stacking writes a picture of each finished stack by running GraXpert and
    Siril. Tests that stack with a fake driver must not launch the real
    programs, and the white-balance check must not ask the Gaia archive.
    Tests of the preview code replace these stand-ins with their own.
    """
    for module in ("stack_preview", "starnet_stretch"):
        monkeypatch.setattr(
            f"astrometricslib.pipelines.stacking.post_processing.{module}.run_siril_script",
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
def fill_stored_parts() -> Callable[..., Any]:
    """Give a test star the record parts a library read fills.

    A star made in memory from the older fields has none of the approved
    parts (``sky``, ``catalog``, ``light_curve``, ``spectra``). A star read
    from the library has them. This fixture fills them the same way the
    library does (from the older fields), so a test can pass a star to code
    that reads the parts.

    Returns
    -------
    fill : `~collections.abc.Callable`
        ``fill(star)`` fills the parts of the star in place and gives it
        back. A catalog-identified star gets its ``catalog``; any other star
        with a position gets its ``sky``. A star with light-curve points gets
        its ``light_curve``, and one with a spectrum gets its ``spectra``.
    """
    from astropy.coordinates import SkyCoord

    from astrometricslib.models.catalog_values import _from_legacy as catalog_from_legacy
    from astrometricslib.models.light_curve import _light_curve_from_legacy
    from astrometricslib.models.stellar_spectrum import LegacySpectrumContext
    from astrometricslib.models.stellar_spectrum import _from_legacy as spectrum_from_legacy

    def fill(star: Any) -> Any:
        """Fill the parts of one star in place.

        Parameters
        ----------
        star : `StellarObject`
            The star, made from the older fields.

        Returns
        -------
        star : `StellarObject`
            The same star.
        """
        if star.is_catalog_identified:
            star.__dict__["catalog"] = catalog_from_legacy(star)
        elif star.right_ascension is not None and star.declination is not None:
            star.__dict__["sky"] = SkyCoord(float(star.right_ascension), float(star.declination), unit="deg")
        if star.photometry is not None and star.photometry.timestamps:
            star.__dict__["light_curve"] = _light_curve_from_legacy(star.photometry)
        else:
            star.__dict__["light_curve"] = None
        spectroscopy = star.spectroscopy
        if spectroscopy is not None and spectroscopy.wavelengths_angstrom:
            context = LegacySpectrumContext(target_id="T", configuration_id="c", job_id="j")
            star.__dict__["spectra"] = [spectrum_from_legacy(spectroscopy, context)]
        else:
            star.__dict__["spectra"] = []
        return star

    return fill
