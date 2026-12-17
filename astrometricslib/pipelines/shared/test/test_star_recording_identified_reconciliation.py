"""Tests for saving one star under one name when two catalogs name it.

Purpose: a run that identified a star as ``HD 1`` and a later run that
identified it as ``Gaia DR3 1`` used to save two rows, splitting the
star's spectra and light curve. `record_pipeline_stars` now matches a new
star to a saved row by position first. These tests run it end to end on a
throwaway catalog (never the real one) and check the cases where matching
must NOT happen: two names from one catalog, a crowded spot, a far star.
Each test star carries a short light curve unless a test says otherwise.
"""

import math
import sqlite3
from pathlib import Path
from typing import Any

import astropy.units as u
import numpy as np
import pytest
from astropy.coordinates import SkyCoord
from astropy.timeseries import TimeSeries

from astrometricslib._internal.drivers.catalog_access import CatalogAccess
from astrometricslib._internal.drivers.test.library_measurement_support import (
    seed_measurement_targets,
    seeded_light_curve,
)
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.models.catalog_values import _SIMBAD_EPOCH, CatalogValues, _catalog_sky
from astrometricslib.models.light_curve import PhotometrySummary
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.stellar_spectrum import (
    SpectrumClassification,
    StellarSpectrum,
    build_stellar_spectrum,
)
from astrometricslib.pipelines.shared.catalog_star_identity import (
    catalog_family,
    choose_survivor_id,
    name_preference_rank,
)
from astrometricslib.pipelines.shared.star_recording import (
    _reconcile_identified_star_ids,
    merge_astrometry_stellar_object,
    merge_spectroscopy_stellar_object,
    record_pipeline_stars,
)

_RIGHT_ASCENSION = 250.0
_DECLINATION = 36.0
_ONE_ARCSECOND = 1.0 / 3600.0


def _spectrum(
    wavelengths: tuple[float, ...] = (4000.0, 4100.0), spectral_type: str | None = None
) -> StellarSpectrum:
    """Build a measured spectrum of the seeded spectral stack of M 13.

    Parameters
    ----------
    wavelengths : `tuple` [`float`, ...], optional
        The wavelengths in Angstroms.
    spectral_type : `str`, optional
        The spectral type the classification holds.

    Returns
    -------
    spectrum : `StellarSpectrum`
        The spectrum.
    """
    count = len(wavelengths)
    return build_stellar_spectrum(
        np.array(wavelengths),
        np.ones(count),
        np.full(count, 0.1),
        target_id="M 13",
        configuration_id="cam@405mm",
        filter="Star Analyzer 200",
        job_id="job-spec",
        classification=SpectrumClassification(spectral_type=spectral_type),
    )


def _curve(flux: float) -> TimeSeries:
    """Build a one-point light curve on the first seeded frame of M 13.

    Parameters
    ----------
    flux : `float`
        The flux in ADU per second.

    Returns
    -------
    light_curve : `astropy.timeseries.TimeSeries`
        The light curve.
    """
    series = seeded_light_curve("M 13", 1)
    series["flux"] = [flux] * u.adu / u.s
    return series


def _catalog(gaia_source_id: int | None = None) -> CatalogValues:
    """Build SIMBAD catalog values for a test star.

    Parameters
    ----------
    gaia_source_id : `int`, optional
        The star's Gaia DR3 source number.

    Returns
    -------
    values : `CatalogValues`
        The values.
    """
    return CatalogValues(
        source="SIMBAD",
        job_id="job",
        sky=_catalog_sky(_RIGHT_ASCENSION, _DECLINATION, _SIMBAD_EPOCH),
        gaia_source_id=gaia_source_id,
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
    arcseconds_east: float = 0.0,
    target_id: str = "M 13",
    right_ascension: float = _RIGHT_ASCENSION,
    **fields: Any,
) -> StellarObject:
    """Build a named star the given number of arcseconds from the test spot.

    Returns
    -------
    star : `StellarObject`
        A catalog-identified star, with a one-point light curve unless
        ``light_curve`` is given.
    """
    fields.setdefault("light_curve", _curve(1.0))
    fields.setdefault("catalog", _catalog())
    return StellarObject(
        id=star_id,
        name=star_id,
        # Right ascension lines squeeze together away from the equator, so
        # a true offset on the sky needs a larger right ascension step.
        sky=SkyCoord(
            (right_ascension + arcseconds_east * _ONE_ARCSECOND / math.cos(math.radians(_DECLINATION)))
            * u.deg,
            _DECLINATION * u.deg,
        ),
        target_ids=[target_id],
        **fields,
    )


def _save(catalog_access: CatalogAccess, *stars: StellarObject) -> None:
    """Write stars straight into the catalog, as an earlier run would have."""
    catalog_access.merge_and_record("stellar_catalog", list(stars), lambda _existing, updated: updated)


def _saved_ids(catalog_access: CatalogAccess) -> list[str]:
    """List every id in the catalog.

    Returns
    -------
    ids : `list` [`str`]
        The ids, sorted.
    """
    return sorted(summary.id for summary in catalog_access.list_star_summaries())


def _record(catalog_access: CatalogAccess, *stars: StellarObject) -> list[StellarObject]:
    """Save stars the way a pipeline does.

    Returns
    -------
    recorded : `list` [`StellarObject`]
        The stars as recorded.
    """
    recorded, _ = record_pipeline_stars(
        list(stars),
        catalog_access=catalog_access,
        target_id="M 13",
        merge_function=merge_astrometry_stellar_object,
        already_dropped=True,
    )
    return recorded


def test_a_gaia_star_at_a_saved_hd_position_renames_the_hd_row(catalog_access: CatalogAccess) -> None:
    """Verify the HD row moves to the Gaia id and keeps HD 1 as its name."""
    _save(catalog_access, _star("HD 1"))

    (recorded,) = _record(catalog_access, _star("Gaia DR3 1", arcseconds_east=0.5, target_id="M 92"))

    assert recorded.id == "Gaia DR3 1"
    assert recorded.name == "HD 1"
    assert _saved_ids(catalog_access) == ["Gaia DR3 1"]
    (row,) = catalog_access.get_by_ids("stellar_catalog", ["Gaia DR3 1"])
    assert sorted(row.target_ids) == ["M 13", "M 92"]
    assert row.name == "HD 1"


def test_an_hd_star_at_a_saved_gaia_position_reuses_the_row_and_keeps_its_data(
    catalog_access: CatalogAccess,
) -> None:
    """Verify the Gaia row survives with its spectrum and curve, named HD 1."""
    spectrum = _spectrum((4000.0, 4100.0, 4200.0), "K2V")
    _save(
        catalog_access,
        _star(
            "Gaia DR3 1",
            light_curve=None,
            spectra=[spectrum],
            photometry=PhotometrySummary(mean_flux=12.0 * u.adu / u.s, job_id="job-1"),
        ),
    )

    (recorded,) = _record(catalog_access, _star("HD 1", arcseconds_east=0.5))

    assert recorded.id == "Gaia DR3 1"
    assert _saved_ids(catalog_access) == ["Gaia DR3 1"]
    (row,) = catalog_access.get_by_ids("stellar_catalog", ["Gaia DR3 1"])
    assert row.name == "HD 1"
    assert list(row.spectrum.data.spectral_axis.value) == [4000.0, 4100.0, 4200.0]
    assert row.spectrum.classification.spectral_type == "K2V"
    assert row.photometry.mean_flux.value == pytest.approx(12.0)


def test_two_ids_from_one_catalog_are_left_as_two_stars(catalog_access: CatalogAccess) -> None:
    """Verify a close double star, with two Gaia ids, is not collapsed."""
    _save(catalog_access, _star("Gaia DR3 1"))

    (recorded,) = _record(catalog_access, _star("Gaia DR3 2", arcseconds_east=1.0))

    assert recorded.id == "Gaia DR3 2"
    assert _saved_ids(catalog_access) == ["Gaia DR3 1", "Gaia DR3 2"]


def test_a_star_farther_than_the_tolerance_is_a_different_star(catalog_access: CatalogAccess) -> None:
    """Verify a neighbor 5 arcseconds away keeps its own name."""
    _save(catalog_access, _star("HD 1"))

    (recorded,) = _record(catalog_access, _star("Gaia DR3 9", arcseconds_east=5.0))

    assert recorded.id == "Gaia DR3 9"
    assert _saved_ids(catalog_access) == ["Gaia DR3 9", "HD 1"]


def test_a_spot_with_two_saved_rows_is_left_for_the_cleanup_script(catalog_access: CatalogAccess) -> None:
    """Verify an ambiguous match changes nothing rather than guessing."""
    _save(catalog_access, _star("HD 1"), _star("2MASS J1", arcseconds_east=0.4))

    (recorded,) = _record(catalog_access, _star("Gaia DR3 1", arcseconds_east=0.2))

    assert recorded.id == "Gaia DR3 1"
    assert _saved_ids(catalog_access) == ["2MASS J1", "Gaia DR3 1", "HD 1"]


def test_a_star_that_is_already_saved_under_its_own_name_is_not_moved(catalog_access: CatalogAccess) -> None:
    """Verify saving the same name again updates the one row."""
    _save(catalog_access, _star("Gaia DR3 1"))

    (recorded,) = _record(catalog_access, _star("Gaia DR3 1", arcseconds_east=0.3))

    assert recorded.id == "Gaia DR3 1"
    assert _saved_ids(catalog_access) == ["Gaia DR3 1"]


def test_two_new_stars_never_collapse_onto_one_saved_row(catalog_access: CatalogAccess) -> None:
    """Verify only the first of two new stars takes the saved row."""
    _save(catalog_access, _star("HD 1"))

    recorded = _record(
        catalog_access, _star("Gaia DR3 1", arcseconds_east=0.2), _star("2MASS J1", arcseconds_east=0.4)
    )

    assert [star.id for star in recorded] == ["Gaia DR3 1", "2MASS J1"]


def test_between_two_unpreferred_catalogs_the_saved_name_is_kept(catalog_access: CatalogAccess) -> None:
    """Verify a 2MASS name does not replace a saved Tycho name."""
    _save(catalog_access, _star("TYC 1-2-1"))

    (recorded,) = _record(catalog_access, _star("2MASS J1", arcseconds_east=0.5))

    assert recorded.id == "TYC 1-2-1"
    assert _saved_ids(catalog_access) == ["TYC 1-2-1"]


def test_a_star_across_the_zero_right_ascension_seam_is_matched(catalog_access: CatalogAccess) -> None:
    """Verify a pair straddling 0/360 degrees is found as one star."""
    _save(catalog_access, _star("HD 1", right_ascension=359.9999))

    (recorded,) = _record(
        catalog_access,
        StellarObject(
            id="Gaia DR3 1",
            name="Gaia DR3 1",
            sky=SkyCoord(0.0001 * u.deg, _DECLINATION * u.deg),
            catalog=_catalog(),
            light_curve=_curve(1.0),
            target_ids=["M 13"],
        ),
    )

    # 0.0002 degrees of right ascension is 0.58 arcseconds at declination 36.
    assert recorded.id == "Gaia DR3 1"
    assert recorded.name == "HD 1"


def test_position_only_and_unpositioned_stars_are_ignored(catalog_access: CatalogAccess) -> None:
    """Verify FIELD_J ids and stars without a position are not matched here."""
    _save(catalog_access, _star("HD 1"))
    position_only = _star("FIELD_J250.0000+36.0000")
    no_position = StellarObject(id="Gaia DR3 5", name="Gaia DR3 5", target_ids=["M 13"])

    result = _reconcile_identified_star_ids(
        [position_only, no_position], catalog_access=catalog_access, target_id="M 13"
    )

    assert [star.id for star in result] == ["FIELD_J250.0000+36.0000", "Gaia DR3 5"]


def test_a_failed_catalog_lookup_does_not_stop_the_save() -> None:
    """Verify a broken lookup leaves the stars as they were."""

    class BrokenCatalogAccess:
        def list_stars_in_region(self, *args: object, **kwargs: object) -> None:
            raise sqlite3.OperationalError("database is locked")

    star = _star("Gaia DR3 1")

    result = _reconcile_identified_star_ids([star], catalog_access=BrokenCatalogAccess(), target_id="M 13")

    assert result == [star]
    assert star.id == "Gaia DR3 1"


def test_the_shared_naming_rules() -> None:
    """Verify the ranking the save step and the cleanup script both use."""
    assert name_preference_rank("HD 1") == name_preference_rank("BD+36 2775") == 0
    assert name_preference_rank("Gaia DR3 1") == 1
    assert name_preference_rank("2MASS J1") == 2
    assert choose_survivor_id(["2MASS J1", "Gaia DR3 1", "HD 1"]) == "Gaia DR3 1"
    assert catalog_family("HD  151086") == "HD"


def _with_object_types(star_id: str, object_types: list[str]) -> StellarObject:
    """Build a star whose catalog values hold some object types.

    Parameters
    ----------
    star_id : `str`
        The star's id.
    object_types : `list` [`str`]
        The SIMBAD object types.

    Returns
    -------
    star : `StellarObject`
        The star.
    """
    from astrometricslib.models.catalog_values import _SIMBAD_EPOCH, CatalogValues, _catalog_sky

    return StellarObject(
        id=star_id,
        catalog=CatalogValues(
            source="SIMBAD",
            job_id="job",
            sky=_catalog_sky(250.0, 36.0, _SIMBAD_EPOCH),
            object_types=object_types,
        ),
    )


def test_astrometry_merge_keeps_object_types_when_the_new_run_has_none() -> None:
    """A run that missed SIMBAD must not erase earlier object types."""
    saved = _with_object_types("Algol", ["*", "EB*", "V*"])

    merged = merge_astrometry_stellar_object(saved, StellarObject(id="Algol"))

    assert merged.catalog.object_types == ["*", "EB*", "V*"]


def test_astrometry_merge_takes_new_object_types() -> None:
    """A run that found types updates the saved ones."""
    saved = _with_object_types("Algol", ["*"])
    found = _with_object_types("Algol", ["*", "EB*", "V*"])

    assert merge_astrometry_stellar_object(saved, found).catalog.object_types == ["*", "EB*", "V*"]


def _position_only_star(arcseconds_east: float, **fields: Any) -> StellarObject:
    """Build a saved position-only row the given distance from the test spot.

    Returns
    -------
    star : `StellarObject`
        A ``FIELD_J`` star of M 13, not catalog-identified.
    """
    star = _star("FIELD_J", arcseconds_east=arcseconds_east, catalog=None, **fields)
    star.id = star.name = f"FIELD_J{star.sky.ra.deg:.4f}{star.sky.dec.deg:+.4f}"
    return star


def test_a_named_star_takes_over_a_position_only_row_within_three_arcsec(
    catalog_access: CatalogAccess,
) -> None:
    """Verify the FIELD_J row's light curve moves onto the new named star."""
    field_row = _position_only_star(2.5, light_curve=_curve(5.0))
    _save(catalog_access, field_row)

    (recorded,) = _record(catalog_access, _star("Gaia DR3 7", light_curve=None))

    assert recorded.id == "Gaia DR3 7"
    assert _saved_ids(catalog_access) == ["Gaia DR3 7"]
    (row,) = catalog_access.get_by_ids("stellar_catalog", ["Gaia DR3 7"])
    assert list(row.light_curve["flux"].value) == [5.0]
    assert row.catalog is not None


def test_a_position_only_row_merges_into_an_already_saved_named_row(catalog_access: CatalogAccess) -> None:
    """Verify the FIELD_J data fills the saved named row and the row goes."""
    _save(
        catalog_access,
        _star("Gaia DR3 7", light_curve=None, spectra=[_spectrum()]),
        _position_only_star(1.0, light_curve=_curve(5.0)),
    )

    _record(catalog_access, _star("Gaia DR3 7", arcseconds_east=0.2, light_curve=None))

    assert _saved_ids(catalog_access) == ["Gaia DR3 7"]
    (row,) = catalog_access.get_by_ids("stellar_catalog", ["Gaia DR3 7"])
    assert list(row.light_curve["flux"].value) == [5.0]


def test_a_position_only_row_farther_than_three_arcsec_is_kept(catalog_access: CatalogAccess) -> None:
    """Verify a FIELD_J row 4 arcsec away is a different source and stays."""
    field_row = _position_only_star(4.0)
    _save(catalog_access, field_row)

    _record(catalog_access, _star("Gaia DR3 7"))

    assert _saved_ids(catalog_access) == sorted(["Gaia DR3 7", field_row.id])


def test_one_position_only_row_goes_to_its_nearest_named_star_only(catalog_access: CatalogAccess) -> None:
    """Verify two named stars never both take the same FIELD_J row."""
    field_row = _position_only_star(1.0)
    _save(catalog_access, field_row)

    _record(catalog_access, _star("Gaia DR3 7"), _star("Gaia DR3 8", arcseconds_east=2.5))

    assert _saved_ids(catalog_access) == ["Gaia DR3 7", "Gaia DR3 8"]


def test_a_name_keyed_row_without_a_gaia_number_matches_within_three_arcsec(
    catalog_access: CatalogAccess,
) -> None:
    """Verify Albireo's two rows 2.9 arcsec apart become one row."""
    _save(catalog_access, _star("* bet01 Cyg"))

    (recorded,) = _record(catalog_access, _star("Gaia DR3 2026116260337482112", arcseconds_east=2.9))

    assert recorded.id == "Gaia DR3 2026116260337482112"
    assert _saved_ids(catalog_access) == ["Gaia DR3 2026116260337482112"]


def test_a_name_keyed_row_three_and_a_half_arcsec_away_is_another_star(catalog_access: CatalogAccess) -> None:
    """Verify the wider distance stops at 3 arcsec."""
    _save(catalog_access, _star("* bet01 Cyg"))

    (recorded,) = _record(catalog_access, _star("Gaia DR3 5", arcseconds_east=3.5))

    assert recorded.id == "Gaia DR3 5"
    assert _saved_ids(catalog_access) == ["* bet01 Cyg", "Gaia DR3 5"]


def test_two_different_gaia_numbers_are_never_one_star(catalog_access: CatalogAccess) -> None:
    """Verify a named row whose Gaia number differs keeps its own row."""
    _save(catalog_access, _star("HD 1", catalog=_catalog(7)))

    (recorded,) = _record(catalog_access, _star("Gaia DR3 8", arcseconds_east=0.5, catalog=_catalog(8)))

    assert recorded.id == "Gaia DR3 8"
    assert _saved_ids(catalog_access) == ["Gaia DR3 8", "HD 1"]


def test_a_later_run_merges_a_pair_saved_for_one_star(catalog_access: CatalogAccess) -> None:
    """Verify a named row and a Gaia row of one star merge into one."""
    _save(
        catalog_access,
        _star("* bet01 Cyg", light_curve=_curve(7.0)),
        _star("Gaia DR3 5", arcseconds_east=2.9, light_curve=None, spectra=[_spectrum()]),
    )

    (recorded,) = _record(catalog_access, _star("Gaia DR3 5", arcseconds_east=2.9, light_curve=None))

    assert recorded.id == "Gaia DR3 5"
    assert _saved_ids(catalog_access) == ["Gaia DR3 5"]
    (row,) = catalog_access.get_by_ids("stellar_catalog", ["Gaia DR3 5"])
    assert list(row.light_curve["flux"].value) == [7.0]
    assert row._holds_part("spectra")
    assert "* bet01 Cyg" in [row.name, *row.catalog.aliases]


def _record_spectra(catalog_access: CatalogAccess, *stars: StellarObject) -> list[StellarObject]:
    """Save stars the way the spectroscopy pipeline does.

    Returns
    -------
    recorded : `list` [`StellarObject`]
        The stars as recorded.
    """
    recorded, _ = record_pipeline_stars(
        list(stars),
        catalog_access=catalog_access,
        target_id="M 13",
        merge_function=merge_spectroscopy_stellar_object,
        already_dropped=True,
        measured_only=True,
    )
    return recorded


def test_a_new_position_only_star_at_a_saved_gaia_row_is_saved_under_the_gaia_id(
    catalog_access: CatalogAccess,
) -> None:
    """Verify a FIELD_J star of a new run merges into the saved Gaia row.

    This is the M 27 case: an earlier run saved the star as ``Gaia DR3 7``
    with a light curve, and a later spectroscopy run could not name the star
    and gave it a ``FIELD_J`` id about 2 arcseconds away. One row must hold
    the light curve and the new spectrum.
    """
    _save(catalog_access, _star("Gaia DR3 7", light_curve=_curve(5.0), catalog=_catalog(7)))
    new_star = _position_only_star(2.1, light_curve=None, spectra=[_spectrum(spectral_type="M2")])

    (recorded,) = _record_spectra(catalog_access, new_star)

    assert recorded.id == "Gaia DR3 7"
    assert _saved_ids(catalog_access) == ["Gaia DR3 7"]
    (row,) = catalog_access.get_by_ids("stellar_catalog", ["Gaia DR3 7"])
    assert list(row.light_curve["flux"].value) == [5.0]
    assert row._holds_part("spectra")
    assert row.catalog is not None and row.catalog.gaia_source_id == 7


def test_a_saved_position_only_row_and_its_gaia_row_merge_on_the_next_run(
    catalog_access: CatalogAccess,
) -> None:
    """Verify a FIELD_J row and a Gaia row saved for one star become one.

    The library already holds both rows (the duplicate an earlier run left).
    A run that finds the star again without a name folds them together
    under the Gaia id, keeping the FIELD_J row's spectrum and the Gaia row's
    light curve.
    """
    field_row = _position_only_star(2.1, light_curve=None, spectra=[_spectrum()])
    _save(catalog_access, _star("Gaia DR3 7", light_curve=_curve(5.0), catalog=_catalog(7)), field_row)
    rerun_star = _position_only_star(2.1, light_curve=None, spectra=[_spectrum(spectral_type="M2")])

    (recorded,) = _record_spectra(catalog_access, rerun_star)

    assert recorded.id == "Gaia DR3 7"
    assert _saved_ids(catalog_access) == ["Gaia DR3 7"]
    (row,) = catalog_access.get_by_ids("stellar_catalog", ["Gaia DR3 7"])
    assert list(row.light_curve["flux"].value) == [5.0]
    assert row._holds_part("spectra")


def test_a_position_only_star_five_arcsec_from_a_gaia_row_is_another_star(
    catalog_access: CatalogAccess,
) -> None:
    """Verify a FIELD_J star 5 arcsec from a saved Gaia row keeps its row."""
    _save(catalog_access, _star("Gaia DR3 7"))
    new_star = _position_only_star(5.0)

    (recorded,) = _record(catalog_access, new_star)

    assert recorded.id == new_star.id
    assert _saved_ids(catalog_access) == sorted(["Gaia DR3 7", new_star.id])


def test_a_position_only_star_next_to_a_named_star_of_the_same_run_stays_apart(
    catalog_access: CatalogAccess,
) -> None:
    """Verify a FIELD_J star does not take a named id this run also saves.

    The run saw two separate stars there, so they must not collapse onto
    one row.
    """
    _save(catalog_access, _star("Gaia DR3 7"))
    new_star = _position_only_star(2.0)

    _record(catalog_access, _star("Gaia DR3 7"), new_star)

    assert new_star.id.startswith("FIELD_J")
    assert _saved_ids(catalog_access) == sorted(["Gaia DR3 7", new_star.id])
