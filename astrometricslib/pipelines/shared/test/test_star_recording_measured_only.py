"""Tests of which stars each pipeline saves into the star catalog.

Purpose: a detected star is a star record, so astrometry saves every star it
finds. Photometry saves the stars it measured and spectroscopy the stars with
a spectrum. These tests run `record_pipeline_stars` end to end on a throwaway
catalog (never the real one).
"""

from pathlib import Path

import astropy.units as u
import numpy as np
import pytest
from astropy.coordinates import Angle, SkyCoord
from astropy.table import QTable
from astropy.timeseries import TimeSeries

from astrometricslib._internal.drivers.catalog_access import CatalogAccess
from astrometricslib._internal.drivers.library_tables import StackReference, open_library_database
from astrometricslib._internal.drivers.test.library_measurement_support import (
    seed_measurement_targets,
    seeded_light_curve,
)
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.models.catalog_values import _SIMBAD_EPOCH, CatalogValues, _catalog_sky
from astrometricslib.models.light_curve import PhotometrySummary
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.stellar_spectrum import StellarSpectrum, build_stellar_spectrum
from astrometricslib.pipelines.shared.star_recording import (
    merge_astrometry_stellar_object,
    merge_photometry_stellar_object,
    merge_spectroscopy_stellar_object,
    record_pipeline_stars,
)


@pytest.fixture
def catalog_access(tmp_path: Path) -> CatalogAccess:
    """Give each test its own empty catalog inside the test's temporary folder.

    Returns
    -------
    catalog_access : `CatalogAccess`
        Catalog access over a library that holds no stars.
    """
    library_path = tmp_path / "library"
    (library_path / "targets").mkdir(parents=True)
    (library_path / "frames").mkdir(parents=True)
    config = AppConfiguration()
    config.update_config({"Image Library": {"path": str(library_path)}})
    seed_measurement_targets(str(library_path / "astrometrics.db"), ["M 13", "M 27", "M 92"])
    return CatalogAccess(config)


def _star(
    star_id: str,
    declination: float,
    *,
    light_curve: TimeSeries | None = None,
    spectra: list[StellarSpectrum] | None = None,
    photometry: PhotometrySummary | None = None,
    target_ids: list[str] | None = None,
) -> StellarObject:
    """Build a named star far enough from the others to stay its own star.

    Parameters
    ----------
    star_id : `str`
        The star's id (also its name).
    declination : `float`
        The star's declination in degrees.
    light_curve, spectra, photometry : optional
        The star's measurements.
    target_ids : `list` [`str`], optional
        The targets; ``["M 13"]`` when omitted.

    Returns
    -------
    star : `StellarObject`
        A star of M 13 with catalog values.
    """
    return StellarObject(
        id=star_id,
        name=star_id,
        sky=SkyCoord(250.0 * u.deg, declination * u.deg),
        catalog=_catalog_values(None, 9.0, None),
        target_ids=target_ids or ["M 13"],
        light_curve=light_curve,
        spectra=spectra or [],
        photometry=photometry,
    )


def _light_curve() -> TimeSeries:
    """Build a two-point light curve on the seeded frames of M 13.

    Returns
    -------
    light_curve : `astropy.timeseries.TimeSeries`
        The light curve, with fluxes 5.0 and 5.1 ADU per second.
    """
    series = seeded_light_curve("M 13", 2)
    series["flux"] = [5.0, 5.1] * u.adu / u.s
    return series


def _spectrum() -> StellarSpectrum:
    """Build a short measured spectrum of the seeded spectral stack.

    Returns
    -------
    spectrum : `StellarSpectrum`
        The spectrum.
    """
    return build_stellar_spectrum(
        np.array([4000.0, 4100.0]),
        np.array([1.0, 1.0]),
        np.array([0.1, 0.1]),
        target_id="M 13",
        configuration_id="cam@405mm",
        filter="Star Analyzer 200",
        job_id="job-spec",
    )


def _saved_ids(catalog_access: CatalogAccess) -> list[str]:
    """List every id in the catalog.

    Returns
    -------
    ids : `list` [`str`]
        The ids, sorted.
    """
    return sorted(catalog_access.list_star_ids())


def test_astrometry_saves_every_detected_star(catalog_access: CatalogAccess) -> None:
    """Verify an astrometry run saves each star it found, measured or not."""
    stars, _ = record_pipeline_stars(
        [_star("Gaia DR3 1", 36.0), _star("Gaia DR3 2", 36.1)],
        catalog_access=catalog_access,
        target_id="M 13",
        merge_function=merge_astrometry_stellar_object,
        already_dropped=True,
    )

    assert [star.id for star in stars] == ["Gaia DR3 1", "Gaia DR3 2"]
    assert _saved_ids(catalog_access) == ["Gaia DR3 1", "Gaia DR3 2"]


def test_astrometry_renames_a_saved_star(catalog_access: CatalogAccess) -> None:
    """Verify a saved star takes astrometry's more familiar name."""
    catalog_access.merge_and_record(
        "stellar_catalog",
        [_star("Gaia DR3 1", 36.0, light_curve=_light_curve())],
        lambda _existing, updated: updated,
    )
    update = _star("Gaia DR3 1", 36.0, target_ids=["M 92"])
    update.catalog = _catalog_values("K0", 9.0, None).model_copy(update={"aliases": ["HD 1"]})

    record_pipeline_stars(
        [update],
        catalog_access=catalog_access,
        target_id="M 92",
        merge_function=merge_astrometry_stellar_object,
        already_dropped=True,
    )

    (row,) = catalog_access.get_by_ids("stellar_catalog", ["Gaia DR3 1"])
    assert row.name == "HD 1"
    assert sorted(row.target_ids) == ["M 13", "M 92"]
    assert list(row.light_curve["flux"].value) == [5.0, 5.1]


def test_photometry_saves_only_the_stars_it_measured(catalog_access: CatalogAccess) -> None:
    """Verify a star photometry could not measure is not saved."""
    withheld = PhotometrySummary(reason="saturated in every frame", job_id="job-1")
    record_pipeline_stars(
        [
            _star("Gaia DR3 1", 36.0, light_curve=_light_curve()),
            _star("Gaia DR3 2", 36.1, photometry=withheld),
            _star("Gaia DR3 3", 36.2),
        ],
        catalog_access=catalog_access,
        target_id="M 13",
        merge_function=merge_photometry_stellar_object,
        pipeline_name="photometry",
        measured_only=True,
    )

    assert _saved_ids(catalog_access) == ["Gaia DR3 1"]


def test_an_unmeasured_photometry_star_leaves_its_saved_row_alone(catalog_access: CatalogAccess) -> None:
    """Verify a run that did not measure a saved star does not empty it."""
    catalog_access.merge_and_record(
        "stellar_catalog",
        [_star("Gaia DR3 1", 36.0, light_curve=_light_curve())],
        lambda _existing, updated: updated,
    )

    record_pipeline_stars(
        [_star("Gaia DR3 1", 36.0)],
        catalog_access=catalog_access,
        target_id="M 13",
        merge_function=merge_photometry_stellar_object,
        pipeline_name="photometry",
        measured_only=True,
    )

    (row,) = catalog_access.get_by_ids("stellar_catalog", ["Gaia DR3 1"])
    assert list(row.light_curve["flux"].value) == [5.0, 5.1]


def test_spectroscopy_saves_a_star_with_only_a_spectrum(catalog_access: CatalogAccess) -> None:
    """Verify a star with a spectrum and no light curve is saved."""
    record_pipeline_stars(
        [_star("Gaia DR3 1", 36.0, spectra=[_spectrum()]), _star("Gaia DR3 2", 36.1)],
        catalog_access=catalog_access,
        target_id="M 13",
        merge_function=merge_spectroscopy_stellar_object,
        pipeline_name="spectroscopy",
        measured_only=True,
    )

    assert _saved_ids(catalog_access) == ["Gaia DR3 1"]
    (row,) = catalog_access.get_by_ids("stellar_catalog", ["Gaia DR3 1"])
    assert row._holds_part("spectra")
    assert catalog_access.count_spectra_of_job("job-spec") == 1
    assert catalog_access.count_spectra_of_job("another job") == 0


# -- A photometry rerun replaces what it measured ----------------------------


def test_a_rerun_clears_the_light_curves_the_run_did_not_save_again(catalog_access: CatalogAccess) -> None:
    """A star with only a light curve is deleted; one with a spectrum stays.

    Three stars of M 13 hold a light curve from an earlier run: one is saved
    again, one has nothing else, and one also holds a spectrum. A star of
    another target, and a star shared with another target, keep their light
    curves.
    """
    from astrometricslib.pipelines.shared.star_recording import clear_stale_light_curves

    kept = _star("Kept", 30.0, light_curve=_light_curve())
    curve_only = _star("CurveOnly", 31.0, light_curve=_light_curve())
    with_spectrum = _star("WithSpectrum", 32.0, light_curve=_light_curve(), spectra=[_spectrum()])
    other_target = _star("Other", 33.0, light_curve=_light_curve(), target_ids=["M 27"])
    shared = _star("Shared", 34.0, light_curve=_light_curve(), target_ids=["M 13", "M 27"])
    catalog_access.merge_and_record(
        "stellar_catalog",
        [kept, curve_only, with_spectrum, other_target, shared],
        merge_photometry_stellar_object,
    )

    run_frames = [str(path) for path in _light_curve()["frame_path"]]
    cleared = clear_stale_light_curves(catalog_access, "M 13", {"Kept"}, run_frames)

    assert cleared == 2
    saved = {star.id: star for star in catalog_access.get("stellar_catalog", {})}
    assert set(saved) == {"Kept", "WithSpectrum", "Other", "Shared"}
    assert saved["Kept"]._holds_part("light_curve")
    assert not saved["WithSpectrum"]._holds_part("light_curve")
    assert saved["WithSpectrum"]._holds_part("spectra")
    assert saved["Other"]._holds_part("light_curve")
    assert saved["Shared"]._holds_part("light_curve")


def _catalog_values(spectral_type: str | None, magnitude: float, color: float | None) -> CatalogValues:
    """Build SIMBAD catalog values for a synthetic star.

    Parameters
    ----------
    spectral_type : `str` or `None`
        The catalog's spectral type.
    magnitude : `float`
        The catalog's magnitude.
    color : `float` or `None`
        The catalog's B minus V color.

    Returns
    -------
    values : `CatalogValues`
        The values.
    """
    return CatalogValues(
        source="SIMBAD",
        job_id="job",
        sky=_catalog_sky(250.0, 36.0, _SIMBAD_EPOCH),
        spectral_type=spectral_type,
        mag=magnitude,
        b_minus_v=color,
        band="V",
    )


def test_a_spectrum_run_keeps_the_saved_catalog_values(catalog_access: CatalogAccess) -> None:
    """Verify a spectroscopy update does not replace the catalog values saved.

    A reference star read from a stack's identification has a Gaia magnitude
    and no spectral type or color. The saved record's SIMBAD values stay.
    """
    saved = _star("Gaia DR3 1", 36.0, spectra=[_spectrum()])
    saved.catalog = _catalog_values("K0", 9.01, 1.21)
    catalog_access.merge_and_record("stellar_catalog", [saved], lambda _existing, updated: updated)
    update = _star("Gaia DR3 1", 36.0, spectra=[_spectrum()])
    update.catalog = _catalog_values(None, 8.57, None)

    record_pipeline_stars(
        [update],
        catalog_access=catalog_access,
        target_id="M 13",
        merge_function=merge_spectroscopy_stellar_object,
        pipeline_name="spectroscopy",
        measured_only=True,
    )

    (row,) = catalog_access.get_by_ids("stellar_catalog", ["Gaia DR3 1"])
    assert row.catalog.spectral_type == "K0"
    assert row.catalog.b_minus_v == pytest.approx(1.21)
    assert row.catalog.mag == pytest.approx(9.01)


def test_photometry_does_not_move_the_measured_position() -> None:
    """Verify a photometry run leaves the position astrometry measured."""
    saved = _star("Gaia DR3 1", 36.0, light_curve=_light_curve())
    saved.sky = SkyCoord(250.0 * u.deg, 36.0 * u.deg)
    measured = _star("Gaia DR3 1", 36.0, light_curve=_light_curve())
    measured.sky = SkyCoord(
        (250.0 + 6.0 / 3600.0) * u.deg, 36.0 * u.deg
    )  # a saturated centroid, 6 arcseconds off

    merged = merge_photometry_stellar_object(saved, measured)

    assert merged.sky.ra.deg == pytest.approx(250.0)


def test_astrometry_takes_the_new_measured_position() -> None:
    """Verify a later astrometry run replaces the position, error and job."""
    existing = _star("Gaia DR3 1", 36.0)
    existing.sky = SkyCoord((250.0 + 6.0 / 3600.0) * u.deg, 36.0 * u.deg)
    updated = _star("Gaia DR3 1", 36.0)
    updated.sky = SkyCoord(250.0 * u.deg, 36.0 * u.deg)
    updated.sky_err = Angle(0.4, u.arcsec)
    updated.sky_job_id = "job-2"

    merged = merge_astrometry_stellar_object(existing, updated)

    assert merged.sky.ra.deg == pytest.approx(250.0)
    assert merged.sky_err.to_value(u.arcsec) == pytest.approx(0.4)
    assert merged.sky_job_id == "job-2"


def test_a_star_with_no_position_takes_the_one_a_photometry_run_has() -> None:
    """Verify a stored star with no sky takes the sky of the update."""
    existing = _star("FIELD_J250.0+36.0", 36.0)
    existing.sky = None
    updated = _star("FIELD_J250.0+36.0", 36.0)
    updated.sky = SkyCoord(250.001 * u.deg, 36.0 * u.deg)

    merged = merge_photometry_stellar_object(existing, updated)

    assert merged.sky.ra.deg == pytest.approx(250.001)


def _stored_detections(catalog_access: CatalogAccess) -> dict[str, tuple[float, float, float]]:
    """Read every saved detection row as stack filter to x, flux and radius.

    Returns
    -------
    detections : `dict` [`str`, `tuple`]
        For each stack's filter: x centroid, flux and radius in pixels.
    """
    connection = open_library_database(catalog_access._database_path(), read_only=True)
    try:
        rows = connection.execute(
            "SELECT k.filter, d.xcentroid, d.flux, d.radius_px FROM stack_detections d "
            "JOIN stacks k USING (stack_key)"
        ).fetchall()
    finally:
        connection.close()
    return {row[0]: (row[1], row[2], row[3]) for row in rows}


def _detection_table(star_ids: list[str], x_centroid: float, flux: float) -> QTable:
    """Build a stack's detection table.

    Parameters
    ----------
    star_ids : `list` [`str`]
        The detected stars.
    x_centroid : `float`
        The x pixel of every star.
    flux : `float`
        The flux of every star, in ADU.

    Returns
    -------
    table : `astropy.table.QTable`
        One row for each star.
    """
    count = len(star_ids)
    return QTable({
        "star_id": star_ids,
        "xcentroid": np.full(count, x_centroid),
        "ycentroid": np.full(count, 7.0),
        "flux": np.full(count, flux),
        "fwhm": np.full(count, 3.0),
        "radius_px": np.full(count, x_centroid / 10),
    })


def test_an_astrometry_rerun_replaces_the_detection_rows_of_its_own_stack_only(
    catalog_access: CatalogAccess,
) -> None:
    """Verify a rerun saves new stars and refreshes only its own stack."""
    record_pipeline_stars(
        [_star("Gaia DR3 1", 36.0)],
        catalog_access=catalog_access,
        target_id="M 13",
        merge_function=merge_astrometry_stellar_object,
        already_dropped=True,
    )
    for filter_name, x_centroid, flux in (("Luminance", 10.0, 100.0), ("Star Analyzer 200", 50.0, 500.0)):
        count = catalog_access.write_stack_detections(
            StackReference("M 13", "cam@405mm", filter_name),
            _detection_table(["Gaia DR3 1"], x_centroid, flux),
        )
        assert count == 1
    assert _stored_detections(catalog_access) == {
        "Luminance": (10.0, 100.0, 1.0),
        "Star Analyzer 200": (50.0, 500.0, 5.0),
    }

    record_pipeline_stars(
        [_star("Gaia DR3 1", 36.0), _star("Gaia DR3 2", 36.1)],
        catalog_access=catalog_access,
        target_id="M 13",
        merge_function=merge_astrometry_stellar_object,
        already_dropped=True,
    )
    catalog_access.write_stack_detections(
        StackReference("M 13", "cam@405mm", "Luminance"),
        _detection_table(["Gaia DR3 1", "Gaia DR3 2"], 12.0, 120.0),
    )

    assert _saved_ids(catalog_access) == ["Gaia DR3 1", "Gaia DR3 2"]
    stored = _stored_detections(catalog_access)
    assert stored["Luminance"] == (12.0, 120.0, pytest.approx(1.2))
    assert stored["Star Analyzer 200"] == (50.0, 500.0, 5.0)


# -- Gaia's reddening, stored with the catalog values ------------------------


def _saved_reddening(catalog_access: CatalogAccess) -> float | None:
    """Read the stored Gaia reddening of the test star.

    Returns
    -------
    reddening_ebv : `float` or `None`
        ``catalog.reddening_ebv`` of ``Gaia DR3 1``.
    """
    (row,) = catalog_access.get_by_ids("stellar_catalog", ["Gaia DR3 1"])
    return row.catalog.reddening_ebv


def _spectroscopy_update(reddening_ebv: float | None) -> StellarObject:
    """Build a spectroscopy update whose catalog values carry a reddening.

    Parameters
    ----------
    reddening_ebv : `float` or `None`
        Gaia's reddening found by the run, or `None` when the lookup failed.

    Returns
    -------
    star : `StellarObject`
        ``Gaia DR3 1`` with a spectrum, and catalog values with no type.
    """
    update = _star("Gaia DR3 1", 36.0, spectra=[_spectrum()])
    update.catalog = _catalog_values(None, 12.0, None).model_copy(update={"reddening_ebv": reddening_ebv})
    return update


def test_a_spectrum_run_stores_gaias_reddening_and_keeps_the_other_catalog_values(
    catalog_access: CatalogAccess,
) -> None:
    """Verify only ``reddening_ebv`` is taken onto the saved values."""
    saved = _star("Gaia DR3 1", 36.0)
    saved.catalog = _catalog_values("K0", 9.0, 0.8)
    catalog_access.merge_and_record("stellar_catalog", [saved], lambda _existing, updated: updated)

    record_pipeline_stars(
        [_spectroscopy_update(0.25)],
        catalog_access=catalog_access,
        target_id="M 13",
        merge_function=merge_spectroscopy_stellar_object,
        pipeline_name="spectroscopy",
        measured_only=True,
    )

    (row,) = catalog_access.get_by_ids("stellar_catalog", ["Gaia DR3 1"])
    assert row.catalog.reddening_ebv == pytest.approx(0.25)
    assert row.catalog.spectral_type == "K0"
    assert row.catalog.mag == pytest.approx(9.0)
    assert row.catalog.b_minus_v == pytest.approx(0.8)


def test_later_runs_without_the_lookup_keep_the_stored_reddening(catalog_access: CatalogAccess) -> None:
    """Verify later runs with no reddening keep the stored one."""
    saved = _star("Gaia DR3 1", 36.0)
    saved.catalog = _catalog_values("K0", 9.0, 0.8).model_copy(update={"reddening_ebv": 0.25})
    catalog_access.merge_and_record("stellar_catalog", [saved], lambda _existing, updated: updated)

    record_pipeline_stars(
        [_spectroscopy_update(None)],
        catalog_access=catalog_access,
        target_id="M 13",
        merge_function=merge_spectroscopy_stellar_object,
        pipeline_name="spectroscopy",
        measured_only=True,
    )
    assert _saved_reddening(catalog_access) == pytest.approx(0.25)

    astrometry_update = _star("Gaia DR3 1", 36.0)
    astrometry_update.catalog = _catalog_values("K1", 9.1, 0.85)
    record_pipeline_stars(
        [astrometry_update],
        catalog_access=catalog_access,
        target_id="M 13",
        merge_function=merge_astrometry_stellar_object,
        already_dropped=True,
    )
    (row,) = catalog_access.get_by_ids("stellar_catalog", ["Gaia DR3 1"])
    assert row.catalog.spectral_type == "K1"
    assert row.catalog.reddening_ebv == pytest.approx(0.25)
