"""Purpose: Tests that a rerun renames a saved star in place.

Description: A star an earlier run could only name by position (``FIELD_J...``)
is named by a later run (here from the local catalogs: HD 5394, gam Cas). The
saved row must keep its ``star_key``, so the spectra, light curve and
detections stored on it stay attached, and a later run that names the star
another way must not add a second row. The tests run `record_pipeline_stars`
on a throwaway library, never the real one.
"""

import sqlite3
from pathlib import Path

import astropy.units as u
import pytest
from astropy.coordinates import SkyCoord

from astrometricslib._internal.drivers.catalog_access import CatalogAccess
from astrometricslib._internal.drivers.local_catalogs import skiff_types
from astrometricslib._internal.drivers.local_catalogs.test.test_local_catalog_readers import (
    skiff_line,
    write_skiff,
)
from astrometricslib._internal.drivers.test.library_measurement_support import seed_measurement_targets
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.models.catalog_values import _SIMBAD_EPOCH, CatalogValues, _catalog_sky
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.pipelines.shared.star_recording import name_saved_position_only_stars
from astrometricslib.pipelines.shared.test.test_star_recording_identified_reconciliation import (
    _record,
    _save,
    _saved_ids,
    _spectrum,
    _star,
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


def _star_keys(tmp_path: Path) -> dict[str, int]:
    """Read the ``star_key`` of every saved star.

    Parameters
    ----------
    tmp_path : `pathlib.Path`
        The test's folder, which holds the throwaway library.

    Returns
    -------
    keys : `dict` [`str`, `int`]
        The key of each star, by id.
    """
    connection = sqlite3.connect(tmp_path / "library" / "astrometrics.db")
    try:
        return {row[0]: row[1] for row in connection.execute("SELECT id, star_key FROM stellar_objects")}
    finally:
        connection.close()


def _saved_position_only_star() -> StellarObject:
    """Build a star saved by position only, with a spectrum and a light curve.

    Returns
    -------
    star : `StellarObject`
        A ``FIELD_J...`` star holding a spectrum.
    """
    return _star("FIELD_J250.0000+36.0000", spectra=[_spectrum((4000.0, 4100.0, 4200.0), "B0IV")])


def test_a_position_only_row_is_renamed_in_place_to_the_catalog_name(
    catalog_access: CatalogAccess, tmp_path: Path
) -> None:
    """The row keeps its star_key, spectrum and curve, and takes the name."""
    _save(catalog_access, _saved_position_only_star())
    old_key = _star_keys(tmp_path)["FIELD_J250.0000+36.0000"]

    named = _star("HD 5394", arcseconds_east=0.5)
    named.name = "* gam Cas"
    (recorded,) = _record(catalog_access, named)

    assert recorded.id == "HD 5394"
    assert _saved_ids(catalog_access) == ["HD 5394"]
    assert _star_keys(tmp_path) == {"HD 5394": old_key}
    (row,) = catalog_access.get_by_ids("stellar_catalog", ["HD 5394"])
    assert row.name == "* gam Cas"
    assert list(row.spectrum.data.spectral_axis.value) == [4000.0, 4100.0, 4200.0]
    assert row.spectrum.classification.spectral_type == "B0IV"
    assert len(row.light_curve) == 1


def test_a_later_simbad_named_run_does_not_add_a_second_row(
    catalog_access: CatalogAccess, tmp_path: Path
) -> None:
    """After the rename, a SIMBAD-named rerun reuses the row."""
    _save(catalog_access, _saved_position_only_star())
    old_key = _star_keys(tmp_path)["FIELD_J250.0000+36.0000"]
    named = _star("HD 5394", arcseconds_east=0.5)
    named.name = "* gam Cas"
    _record(catalog_access, named)

    simbad_named = _star("* gam Cas", arcseconds_east=0.7)
    (recorded,) = _record(catalog_access, simbad_named)

    assert recorded.id == "HD 5394"
    assert _saved_ids(catalog_access) == ["HD 5394"]
    assert _star_keys(tmp_path) == {"HD 5394": old_key}


def test_a_gaia_named_rerun_renames_a_saved_hd_row_in_place(
    catalog_access: CatalogAccess, tmp_path: Path
) -> None:
    """The HD row moves to the Gaia id with the same star_key and spectrum."""
    _save(catalog_access, _star("HD 5394", spectra=[_spectrum((4000.0, 4100.0), "B0IV")]))
    old_key = _star_keys(tmp_path)["HD 5394"]

    (recorded,) = _record(catalog_access, _star("Gaia DR3 1", arcseconds_east=0.5))

    assert recorded.id == "Gaia DR3 1"
    assert _star_keys(tmp_path) == {"Gaia DR3 1": old_key}
    (row,) = catalog_access.get_by_ids("stellar_catalog", ["Gaia DR3 1"])
    assert row.spectrum.classification.spectral_type == "B0IV"


def test_renaming_to_a_taken_id_changes_nothing(catalog_access: CatalogAccess, tmp_path: Path) -> None:
    """A rename onto an id that has a row is refused, and no row is lost."""
    _save(catalog_access, _star("HD 1"), _star("HD 2", arcseconds_east=60.0))
    before = _star_keys(tmp_path)

    assert catalog_access.rename_star("HD 1", "HD 2", "HD 2") is False
    assert catalog_access.rename_star("HD 99", "HD 100", "HD 100") is False

    assert _star_keys(tmp_path) == before
    assert len(before) == 2


def _local_folder(tmp_path: Path) -> str:
    """Write gam Cas into a Skiff file at the test spot.

    Parameters
    ----------
    tmp_path : `pathlib.Path`
        The test's folder.

    Returns
    -------
    folder : `str`
        The catalogs folder.
    """
    skiff_types._loaded.clear()
    folder = tmp_path / "catalogs"
    write_skiff(
        folder,
        [
            skiff_line("1943MKAtl.C......0M", "gam Cas", "16 40 00.00", "+36 00 00.0", "B0IV", standard="+"),
            skiff_line("1977PW&SO...2...71S", "HD 5394", "16 40 00.00", "+36 00 00.0", "B0IV"),
        ],
    )
    return str(folder)


def test_a_run_names_its_position_only_star_locally_and_renames_the_saved_row(
    catalog_access: CatalogAccess, tmp_path: Path
) -> None:
    """A run star with no catalog name gets HD 5394, in place."""
    _save(catalog_access, _saved_position_only_star())
    old_key = _star_keys(tmp_path)["FIELD_J250.0000+36.0000"]
    from astrometricslib.pipelines.shared.star_recording import (
        merge_astrometry_stellar_object,
        record_pipeline_stars,
    )

    run_star = _star("FIELD_J250.0000+36.0000", arcseconds_east=0.5)
    recorded, _ = record_pipeline_stars(
        [run_star],
        catalog_access=catalog_access,
        target_id="M 13",
        merge_function=merge_astrometry_stellar_object,
        already_dropped=True,
        local_catalog_folder=_local_folder(tmp_path),
    )

    assert recorded[0].id == "HD 5394"
    assert recorded[0].name == "* gam Cas"
    assert _star_keys(tmp_path) == {"HD 5394": old_key}
    (row,) = catalog_access.get_by_ids("stellar_catalog", ["HD 5394"])
    assert row.catalog.spectral_type == "B0IV"
    assert row.spectrum.classification.spectral_type == "B0IV"


def test_a_saved_position_only_row_is_named_locally_without_a_detection(
    catalog_access: CatalogAccess, tmp_path: Path
) -> None:
    """Astrometry names a target's saved FIELD_ row that it did not detect."""
    _save(catalog_access, _saved_position_only_star())
    old_key = _star_keys(tmp_path)["FIELD_J250.0000+36.0000"]

    count = name_saved_position_only_stars(catalog_access, "M 13", folder=_local_folder(tmp_path))

    assert count == 1
    assert _star_keys(tmp_path) == {"HD 5394": old_key}
    (row,) = catalog_access.get_by_ids("stellar_catalog", ["HD 5394"])
    assert row.name == "* gam Cas"
    assert row.catalog.mag == pytest.approx(2.4)
    assert len(row.spectra) == 1
    assert name_saved_position_only_stars(catalog_access, "M 13", folder=_local_folder(tmp_path)) == 0


def _albireo_folder(tmp_path: Path) -> str:
    """Write Albireo's two Skiff entries, 0.4 arcseconds apart.

    Parameters
    ----------
    tmp_path : `pathlib.Path`
        The test's folder.

    Returns
    -------
    folder : `str`
        The catalogs folder.
    """
    skiff_types._loaded.clear()
    folder = tmp_path / "albireo_catalogs"
    write_skiff(
        folder,
        [
            skiff_line("1943MKAtl.C......0M", "HD 183912", "19 30 43.25", "+27 57 34.8", "K3II", " 3.1"),
            skiff_line("1943MKAtl.C......0M", "HD 183913", "19 30 43.28", "+27 57 34.8", "B9.5V", " 5.2"),
        ],
    )
    return str(folder)


def test_a_row_named_after_the_companion_is_renamed_to_the_brighter_star(
    catalog_access: CatalogAccess, tmp_path: Path
) -> None:
    """HD 183913 becomes HD 183912 in place, with its star_key and spectrum."""
    companion = _star("HD 183913", spectra=[_spectrum((4000.0, 4100.0), "K3II")])
    companion.sky = SkyCoord(292.680333 * u.deg, 27.959667 * u.deg)
    companion.name = "HD 183913"
    companion.catalog = CatalogValues(
        source="Skiff B/mk",
        job_id="",
        sky=_catalog_sky(292.680333, 27.959667, _SIMBAD_EPOCH),
        mag=5.2,
        band="V",
        spectral_type="B9.5V",
    )
    _save(catalog_access, companion)
    old_key = _star_keys(tmp_path)["HD 183913"]

    count = name_saved_position_only_stars(catalog_access, "M 13", folder=_albireo_folder(tmp_path))

    assert count == 1
    assert _star_keys(tmp_path) == {"HD 183912": old_key}
    (row,) = catalog_access.get_by_ids("stellar_catalog", ["HD 183912"])
    assert row.catalog.mag == pytest.approx(3.1)
    assert row.catalog.spectral_type == "K3II"
    assert len(row.spectra) == 1
    assert name_saved_position_only_stars(catalog_access, "M 13", folder=_albireo_folder(tmp_path)) == 0
