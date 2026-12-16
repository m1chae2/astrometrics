"""Tests that the star catalog keeps only stars the library measured.

Purpose: a star record is saved only when it holds a light curve or a
spectrum. Astrometry measures neither, so it may rename a saved star but
never adds one; photometry saves the stars it measured and spectroscopy the
stars with a spectrum. These tests run `record_pipeline_stars` end to end on
a throwaway catalog (never the real one).
"""

from pathlib import Path

import pytest

from astrometricslib._internal.drivers.catalog_access import CatalogAccess
from astrometricslib._internal.drivers.library_tables import (
    StackReference,
    attach_detection_stack,
    open_library_database,
)
from astrometricslib._internal.drivers.test.library_measurement_support import (
    name_measurements,
    seed_measurement_targets,
)
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.models.stellar_source import PhotometryResult, SpectroscopyResult, StellarObject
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


def _star(star_id: str, declination: float, **fields: object) -> StellarObject:
    """Build a named star far enough from the others to stay its own star.

    Returns
    -------
    star : `StellarObject`
        A catalog-identified star of M 13.
    """
    star = StellarObject(
        id=star_id,
        name=star_id,
        right_ascension=250.0,
        declination=declination,
        **{"is_catalog_identified": True, "target_ids": ["M 13"], **fields},
    )
    return name_measurements(star)


def _light_curve() -> PhotometryResult:
    """Build a two-point light curve.

    Returns
    -------
    photometry : `PhotometryResult`
        The light curve.
    """
    return PhotometryResult(timestamps=["2026-01-01T00:00:00", "2026-01-01T00:01:00"], fluxes=[5.0, 5.1])


def _spectrum() -> SpectroscopyResult:
    """Build a short measured spectrum.

    Returns
    -------
    spectroscopy : `SpectroscopyResult`
        The spectrum.
    """
    return SpectroscopyResult(wavelengths_angstrom=[4000.0, 4100.0], intensities=[1.0, 1.0])


def _saved_ids(catalog_access: CatalogAccess) -> list[str]:
    """List every id in the catalog.

    Returns
    -------
    ids : `list` [`str`]
        The ids, sorted.
    """
    return sorted(catalog_access.list_star_ids())


def test_astrometry_stars_are_not_saved(catalog_access: CatalogAccess) -> None:
    """Verify an astrometry run adds no star record."""
    stars, _ = record_pipeline_stars(
        [_star("Gaia DR3 1", 36.0), _star("Gaia DR3 2", 36.1)],
        catalog_access=catalog_access,
        target_id="M 13",
        merge_function=merge_astrometry_stellar_object,
        already_dropped=True,
    )

    assert [star.id for star in stars] == ["Gaia DR3 1", "Gaia DR3 2"]
    assert _saved_ids(catalog_access) == []


def test_astrometry_still_renames_a_saved_measured_star(catalog_access: CatalogAccess) -> None:
    """Verify a saved star with a light curve takes astrometry's names."""
    catalog_access.merge_and_record(
        "stellar_catalog",
        [_star("Gaia DR3 1", 36.0, photometry=_light_curve())],
        lambda _existing, updated: updated,
    )

    record_pipeline_stars(
        [_star("Gaia DR3 1", 36.0, aliases=["HD 1"], target_ids=["M 92"])],
        catalog_access=catalog_access,
        target_id="M 92",
        merge_function=merge_astrometry_stellar_object,
        already_dropped=True,
    )

    (row,) = catalog_access.get_by_ids("stellar_catalog", ["Gaia DR3 1"])
    assert row.name == "HD 1"
    assert sorted(row.target_ids) == ["M 13", "M 92"]
    assert row.photometry.fluxes == [5.0, 5.1]


def test_photometry_saves_only_the_stars_it_measured(catalog_access: CatalogAccess) -> None:
    """Verify a star photometry could not measure is not saved."""
    withheld = PhotometryResult(light_curve_withheld_reason="saturated in every frame")
    record_pipeline_stars(
        [
            _star("Gaia DR3 1", 36.0, photometry=_light_curve()),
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
        [_star("Gaia DR3 1", 36.0, photometry=_light_curve())],
        lambda _existing, updated: updated,
    )

    record_pipeline_stars(
        [_star("Gaia DR3 1", 36.0, photometry=PhotometryResult())],
        catalog_access=catalog_access,
        target_id="M 13",
        merge_function=merge_photometry_stellar_object,
        pipeline_name="photometry",
        measured_only=True,
    )

    (row,) = catalog_access.get_by_ids("stellar_catalog", ["Gaia DR3 1"])
    assert row.photometry.fluxes == [5.0, 5.1]


def test_spectroscopy_saves_a_star_with_only_a_spectrum(catalog_access: CatalogAccess) -> None:
    """Verify a star with a spectrum and no light curve is saved."""
    record_pipeline_stars(
        [_star("Gaia DR3 1", 36.0, spectroscopy=_spectrum()), _star("Gaia DR3 2", 36.1)],
        catalog_access=catalog_access,
        target_id="M 13",
        merge_function=merge_spectroscopy_stellar_object,
        pipeline_name="spectroscopy",
        measured_only=True,
    )

    assert _saved_ids(catalog_access) == ["Gaia DR3 1"]
    (row,) = catalog_access.get_by_ids("stellar_catalog", ["Gaia DR3 1"])
    assert row.has_spectra


# -- A photometry rerun replaces the target's light curves -------------------


def test_a_rerun_clears_the_light_curves_the_run_did_not_save_again(catalog_access: CatalogAccess) -> None:
    """A star with only a light curve is deleted; one with a spectrum stays.

    Three stars of M 13 hold a light curve from an earlier run: one is saved
    again, one has nothing else, and one also holds a spectrum. A star of
    another target, and a star shared with another target, keep their light
    curves.
    """
    from astrometricslib.pipelines.shared.star_recording import clear_stale_light_curves

    kept = _star("Kept", 30.0, photometry=_light_curve())
    curve_only = _star("CurveOnly", 31.0, photometry=_light_curve())
    with_spectrum = _star("WithSpectrum", 32.0, photometry=_light_curve(), spectroscopy=_spectrum())
    other_target = _star("Other", 33.0, photometry=_light_curve(), target_ids=["M 27"])
    shared = _star("Shared", 34.0, photometry=_light_curve(), target_ids=["M 13", "M 27"])
    catalog_access.merge_and_record(
        "stellar_catalog",
        [kept, curve_only, with_spectrum, other_target, shared],
        merge_photometry_stellar_object,
    )

    cleared = clear_stale_light_curves(catalog_access, "M 13", {"Kept"})

    assert cleared == 2
    saved = {star.id: star for star in catalog_access.get("stellar_catalog", {})}
    assert set(saved) == {"Kept", "WithSpectrum", "Other", "Shared"}
    assert saved["Kept"].has_photometry
    assert not saved["WithSpectrum"].has_photometry
    assert saved["WithSpectrum"].has_spectra
    assert saved["Other"].has_photometry
    assert saved["Shared"].has_photometry


def test_a_spectrum_without_catalog_facts_keeps_the_saved_ones(catalog_access: CatalogAccess) -> None:
    """Verify an update with no spectral type does not erase a saved type.

    A reference star read from a stack's identification has a Gaia magnitude
    and no spectral type or color. The saved record's SIMBAD type and color
    stay, and the magnitude the update holds replaces the old one.
    """
    saved = _star("Gaia DR3 1", 36.0, spectroscopy=_spectrum())
    saved.spectral_type = "K0"
    saved.stellar_spectral_type = "K0"
    saved.b_minus_v = 1.21
    saved.magnitude = 9.01
    catalog_access.merge_and_record("stellar_catalog", [saved], lambda _existing, updated: updated)
    update = _star("Gaia DR3 1", 36.0, spectroscopy=_spectrum())
    update.magnitude = 8.57

    record_pipeline_stars(
        [update],
        catalog_access=catalog_access,
        target_id="M 13",
        merge_function=merge_spectroscopy_stellar_object,
        pipeline_name="spectroscopy",
        measured_only=True,
    )

    (row,) = catalog_access.get_by_ids("stellar_catalog", ["Gaia DR3 1"])
    assert (row.spectral_type, row.stellar_spectral_type) == ("K0", "K0")
    assert row.b_minus_v == pytest.approx(1.21)
    assert row.magnitude == pytest.approx(8.57)


def test_a_measured_position_does_not_move_a_catalog_star() -> None:
    """Verify a measured centroid does not move a catalog star."""
    saved = _star("Gaia DR3 1", 36.0, photometry=_light_curve())
    measured = _star("Gaia DR3 1", 36.0, photometry=_light_curve(), is_catalog_identified=False)
    measured.right_ascension = 250.0 + 6.0 / 3600.0  # a saturated centroid, 6 arcseconds off

    merged = merge_photometry_stellar_object(saved, measured)

    assert merged.right_ascension == pytest.approx(250.0)


def test_a_catalog_position_replaces_a_drifted_one() -> None:
    """Verify a catalog position replaces a drifted one."""
    existing = _star("Gaia DR3 1", 36.0)
    existing.right_ascension = 250.0 + 6.0 / 3600.0
    updated = _star("Gaia DR3 1", 36.0)

    merged = merge_astrometry_stellar_object(existing, updated)

    assert merged.right_ascension == pytest.approx(250.0)


def test_a_star_with_no_catalog_position_takes_the_measured_one() -> None:
    """Verify a star with no catalog position takes the measured one."""
    existing = _star("FIELD_J250.0+36.0", 36.0, is_catalog_identified=False)
    updated = _star("FIELD_J250.0+36.0", 36.0, is_catalog_identified=False)
    updated.right_ascension = 250.001

    merged = merge_photometry_stellar_object(existing, updated)

    assert merged.right_ascension == pytest.approx(250.001)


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


def test_an_astrometry_rerun_replaces_the_detection_row_of_its_own_stack_only(
    catalog_access: CatalogAccess,
) -> None:
    """Verify a rerun refreshes its own stack's pixel values only."""

    def detected(x_centroid: float, flux: float, filter_name: str) -> StellarObject:
        star = _star(
            "Gaia DR3 1",
            36.0,
            photometry=_light_curve(),
            star_data={"xcentroid": x_centroid, "ycentroid": 7.0},
            flux=flux,
            radius_px=x_centroid / 10,
        )
        attach_detection_stack(star, StackReference("M 13", "cam@405mm", filter_name))
        return star

    for first_run in (detected(10.0, 100.0, "L"), detected(50.0, 500.0, "Star Analyzer 200")):
        catalog_access.merge_and_record("stellar_catalog", [first_run], lambda _existing, updated: updated)
    assert _stored_detections(catalog_access) == {
        "L": (10.0, 100.0, 1.0),
        "Star Analyzer 200": (50.0, 500.0, 5.0),
    }

    record_pipeline_stars(
        [detected(12.0, 120.0, "L")],
        catalog_access=catalog_access,
        target_id="M 13",
        merge_function=merge_astrometry_stellar_object,
        already_dropped=True,
    )

    assert _stored_detections(catalog_access) == {
        "L": (12.0, 120.0, pytest.approx(1.2)),
        "Star Analyzer 200": (50.0, 500.0, 5.0),
    }
