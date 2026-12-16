"""Purpose: Unit tests for saving spectroscopy stars and flagging shaky ones.

Description: `record_and_flag_spectroscopy_stars` is the one place the
spectroscopy runner goes through to reconcile, save, and flag its
extracted stars -- these
tests confirm it actually does both halves (drops an unresolved
placeholder and saves the rest, then flags a shaky classification among
the saved stars), on a throwaway catalog, the same way
`test_star_recording_identified_reconciliation.py` tests
`record_pipeline_stars` itself.
"""

from pathlib import Path

import pytest

from astrometricslib._internal.drivers.catalog_access import CatalogAccess
from astrometricslib._internal.drivers.test.library_measurement_support import seed_measurement_targets
from astrometricslib.models.stellar_source import SpectroscopyResult, StellarObject
from astrometricslib.pipelines.spectroscopy.post_processing.assess_output_quality import (
    build_spectral_classification_concerns,
)
from astrometricslib.pipelines.spectroscopy.record_and_flag_spectroscopy_stars import (
    record_and_flag_spectroscopy_stars,
)


@pytest.fixture
def catalog_access(tmp_path: Path) -> CatalogAccess:
    """Give each test its own empty catalog inside the test's temporary folder.

    Returns
    -------
    catalog_access : `CatalogAccess`
        Catalog access over a library that holds no stars.
    """
    from astrometricslib.foundation.config import AppConfiguration

    library_path = tmp_path / "library"
    (library_path / "targets").mkdir(parents=True)
    (library_path / "frames").mkdir(parents=True)
    config = AppConfiguration()
    config.update_config({"Image Library": {"path": str(library_path)}})
    seed_measurement_targets(str(library_path / "astrometrics.db"), ["TestTarget"])
    return CatalogAccess(config)


def test_an_unresolved_star_is_dropped_and_the_rest_are_saved(catalog_access: CatalogAccess) -> None:
    """An unresolved placeholder is dropped; a star with a spectrum is saved.

    A named star with no spectrum is handed back but not saved, since the
    catalog keeps only measured stars.
    """
    unresolved = StellarObject(id="Star_1")
    spectrum = SpectroscopyResult(wavelengths_angstrom=[4000.0, 4100.0], intensities=[1.0, 1.0])
    identified = StellarObject(id="HD 1", right_ascension=10.0, declination=20.0, spectroscopy=spectrum)
    without_spectrum = StellarObject(id="HD 3", right_ascension=50.0, declination=20.0)

    saved, breakdown, _concerns = record_and_flag_spectroscopy_stars(
        [unresolved, identified, without_spectrum], catalog_access=catalog_access, target_id="TestTarget"
    )

    assert [star.id for star in saved] == ["HD 1", "HD 3"]
    assert catalog_access.get_by_ids("stellar_catalog", ["HD 3"]) == []
    assert breakdown is not None
    assert breakdown.unresolved == 1
    assert breakdown.catalog_matched + breakdown.position_only == 2
    stored = catalog_access.get_by_ids("stellar_catalog", ["HD 1"])
    assert len(stored) == 1
    assert "Star_1" not in [row.id for row in catalog_access.get_by_ids("stellar_catalog", ["Star_1"])]


def test_concerns_are_built_from_the_saved_stars_not_the_raw_input(catalog_access: CatalogAccess) -> None:
    """A shaky classification among the saved stars is flagged.

    Confirms the concerns come from calling
    `build_spectral_classification_concerns` on the same list that got
    saved (after reconciliation), not on whatever was passed in --
    exercised here by including an unresolved star that must not appear
    in the concerns list either, since it never gets saved at all.
    """
    unresolved = StellarObject(id="Star_2")
    poor_match = StellarObject(
        id="HD 2",
        right_ascension=30.0,
        declination=40.0,
        spectroscopy=SpectroscopyResult(
            self_determined_spectral_type="O5V",
            self_determined_spectral_type_rms=0.4,
            self_determined_spectral_type_candidates=[
                {"spectral_type": "O5V", "rms": 0.4, "correlation": 0.33},
                {"spectral_type": "B0V", "rms": 0.6, "correlation": 0.32},
            ],
        ),
    )

    saved, _breakdown, concerns = record_and_flag_spectroscopy_stars(
        [unresolved, poor_match], catalog_access=catalog_access, target_id="TestTarget"
    )

    assert concerns == build_spectral_classification_concerns(saved)
    assert {concern["star_id"] for concern in concerns} == {"HD 2"}
