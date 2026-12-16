"""Tests for the approved record parts a star gets when it is read (#239, 3f).

A star read from the library carries ``sky`` (our measured position, with the
time of the measurement), ``catalog``, ``variability``, and, loaded on first
use, ``light_curve`` and ``spectra``. A stack carries ``detections``. The
tests check each part, that a query leaves the two heavy parts to load later,
that ``None`` and an empty list mean nothing is stored, and that the catalog
values with a proper motion survive a save.
"""

from datetime import datetime, timedelta
from pathlib import Path

import astropy.units as u
import numpy as np
import pytest
from astropy.coordinates import SkyCoord
from astropy.time import Time

from astrometricslib._internal.drivers.library_tables import (
    LightCurveFrame,
    StackReference,
    StarStore,
    TargetStore,
    attach_detection_stack,
    attach_light_curve_frames,
    attach_spectrum_stack,
    forget_checked_databases,
)
from astrometricslib.models.catalog_values import _GAIA_EPOCH, CatalogValues, _catalog_sky
from astrometricslib.models.stellar_source import PhotometryResult, SpectroscopyResult, StellarObject
from astrometricslib.models.target import FrameRecord, StackConfigurationResult, Target

_START = datetime(2026, 10, 3, 4, 5, 6)
_FRAME_TIME = 1_700_000_000.0
_STACK = StackReference("M 27", "cam@405mm", "L")
_SPECTRAL_STACK = StackReference("M 27", "cam@405mm", "Star Analyzer 200")


@pytest.fixture
def library(tmp_path: Path) -> str:
    """Give a library with target M 27 and two stacks.

    Returns
    -------
    path : `str`
        The database file.
    """
    forget_checked_databases()
    database = str(tmp_path / "library" / "astrometrics.db")
    target = Target(
        id="M 27",
        common_name="M 27",
        ra="19h 59m 36s",
        dec="22° 43′ 16′′",
        major_axis_arcmin=8.0,
        frames=[
            FrameRecord(
                path=f"/frames/M 27/light_{index}.fits",
                exposure_s=60.0,
                timestamp=_FRAME_TIME + 100.0 * index,
                camera="cam",
                configurationId="setup-1",
            )
            for index in range(4)
        ],
        stacks=[
            StackConfigurationResult(
                configuration_key="cam@405mm",
                configuration_id="setup-1",
                camera="cam",
                filter=name,
                stacked_image=f"/s/{name.replace(' ', '_')}.fits",
            )
            for name in ("L", "Star Analyzer 200")
        ],
    )
    TargetStore(database).save([target])
    return database


@pytest.fixture
def stacks(tmp_path: Path) -> str:
    """Give an empty stacks folder.

    Returns
    -------
    path : `str`
        The folder.
    """
    folder = tmp_path / "stacks"
    folder.mkdir()
    return str(folder)


def _measured_star(star_id: str = "A", **fields: object) -> StellarObject:
    """Build a star with a light curve and a detection.

    Returns
    -------
    star : `StellarObject`
        The star.
    """
    star = StellarObject(
        id=star_id,
        target_ids=["M 27"],
        right_ascension=299.9,
        declination=22.7,
        star_data={"xcentroid": 10.5, "ycentroid": 20.5},
        flux=1234.0,
        radius_px=3.0,
        photometry=PhotometryResult(
            timestamps=[_START + timedelta(seconds=index) for index in range(3)],
            fluxes=[100.0, 110.0, 105.0],
            time_bjd_tdb=[2460000.5 + index for index in range(3)],
            is_saturated=[False, False, True],
            airmasses=[1.1, 1.2, 1.3],
            generated_by_job_id="job-1",
        ),
        **fields,
    )
    attach_light_curve_frames(
        star,
        [
            LightCurveFrame(frame_path=f"/frames/M 27/light_{index}.fits", session_id="night-1", channel="G")
            for index in range(3)
        ],
    )
    attach_detection_stack(star, _STACK)
    return star


def test_a_read_star_has_its_measured_position_and_loads_heavy_parts_late(library: str, stacks: str) -> None:
    """Position at once; light curve and spectra on first use."""
    store = StarStore(library, stacks)
    store.save([_measured_star()])
    (star,) = store.get_by_ids(["A"], light_curves=False)

    assert isinstance(star.sky, SkyCoord)
    assert star.sky.ra.deg == pytest.approx(299.9)
    # The time of our measurement is the mean time of the setup's light frames.
    assert star.sky.obstime.unix == pytest.approx(_FRAME_TIME + 150.0)
    assert star.catalog is None
    assert "light_curve" not in star.__dict__
    assert "spectra" not in star.__dict__

    series = star.light_curve
    assert len(series) == 3
    assert series["frame_path"][1] == "/frames/M 27/light_1.fits"
    assert series["exposure"].unit == u.s
    assert series["exposure"][0].value == pytest.approx(60.0)
    assert series["configuration_id"][0] == "setup-1"
    assert series["session_id"][0] == "night-1"
    assert series["job_id"][0] == "job-1"
    assert series.time.scale == "tdb"
    assert list(series["saturated"]) == [False, False, True]
    assert series["airmass"][2].value == pytest.approx(1.3)
    assert star.spectra == []
    assert star.spectrum is None
    assert len(star.variability) == 1
    assert star.variability[0].point_count == 3
    assert star.variability[0].configuration_id == "setup-1"
    assert star.variability[0].time_span_days == pytest.approx(2.0)


def test_nothing_stored_reads_as_none_and_empty(library: str, stacks: str) -> None:
    """No light curve gives None; no spectrum gives an empty list."""
    store = StarStore(library, stacks)
    star = StellarObject(
        id="B",
        target_ids=["M 27"],
        spectroscopy=SpectroscopyResult(wavelengths_angstrom=[4000.0, 5000.0], intensities=[1.0, 2.0]),
    )
    attach_spectrum_stack(star, _SPECTRAL_STACK)
    store.save([star])
    (read,) = store.get_by_ids(["B"])
    assert read.light_curve is None
    assert read.variability == []


def test_spectra_load_with_the_stack_context(library: str, stacks: str) -> None:
    """One spectrum per row, with its stack's setup and filter."""
    store = StarStore(library, stacks)
    star = StellarObject(
        id="C",
        target_ids=["M 27"],
        spectroscopy=SpectroscopyResult(
            wavelengths_angstrom=[4000.0, 5000.0, 6000.0],
            intensities=[1.0, 2.0, 3.0],
            intensity_errors=[0.1, 0.1, 0.1],
            generated_by_job_id="job-spec",
        ),
    )
    attach_spectrum_stack(star, _SPECTRAL_STACK)
    store.save([star])
    (read,) = store.get_by_ids(["C"])
    assert len(read.spectra) == 1
    spectrum = read.spectrum
    assert spectrum is read.spectra[0]
    assert spectrum.target_id == "M 27"
    assert spectrum.configuration_id == "setup-1"
    assert spectrum.filter == "Star Analyzer 200"
    assert spectrum.job_id == "job-spec"
    assert len(spectrum.data.flux) == 3


def test_a_stored_catalog_keeps_our_position_and_the_proper_motion(library: str, stacks: str) -> None:
    """The star keeps our position; catalog.sky has the motion."""
    store = StarStore(library, stacks)
    catalog_sky = _catalog_sky(299.90003, 22.70002, _GAIA_EPOCH, 100.0, -50.0)
    star = _measured_star(
        "Gaia DR3 1",
        is_catalog_identified=True,
        catalog=CatalogValues(source="Gaia DR3", job_id="", sky=catalog_sky, mag=11.0, band="G"),
    )
    store.save([star])
    (read,) = store.get_by_ids(["Gaia DR3 1"], light_curves=False)

    assert read.sky.ra.deg == pytest.approx(299.9)
    assert read.catalog is not None
    assert read.catalog.sky.ra.deg == pytest.approx(299.90003)
    assert read.catalog.sky.pm_ra_cosdec.to_value(u.mas / u.yr) == pytest.approx(100.0)
    assert read.catalog.sky.pm_dec.to_value(u.mas / u.yr) == pytest.approx(-50.0)
    assert read.catalog.source == "Gaia DR3"
    # The saved record carries the new key; the old fields stay as they were.
    assert read.right_ascension == pytest.approx(299.9)


def test_an_older_catalog_star_has_no_measured_position(library: str, stacks: str) -> None:
    """Without a stored catalog our sky is unknown."""
    store = StarStore(library, stacks)
    star = _measured_star("HD 1", is_catalog_identified=True, spectral_type="G2V", magnitude=6.0)
    store.save([star])
    (read,) = store.get_by_ids(["HD 1"], light_curves=False)
    assert read.sky is None
    assert read.catalog is not None
    assert read.catalog.source == "SIMBAD"
    assert read.catalog.spectral_type == "G2V"
    assert read.catalog.sky.obstime == Time(2000.0, format="jyear")
    assert read.catalog.sky.ra.deg == pytest.approx(299.9)


def test_stack_detections_are_a_table_with_units(library: str, stacks: str) -> None:
    """A stack's detections list the stars found on it, with units."""
    store = StarStore(library, stacks)
    star = _measured_star()
    store.save([star])
    (target,) = TargetStore(library).load(["M 27"])
    imaging, spectral = target.stacks
    table = imaging.detections
    assert table.colnames == ["star_id", "xcentroid", "ycentroid", "flux", "fwhm"]
    assert list(table["star_id"]) == ["A"]
    assert table["xcentroid"].unit == u.pix
    assert table["xcentroid"][0].value == pytest.approx(10.5)
    assert table["flux"].unit == u.adu
    assert table["flux"][0].value == pytest.approx(1234.0)
    assert np.isnan(table["fwhm"][0].value)
    assert len(spectral.detections) == 0
    assert imaging.detections is table
