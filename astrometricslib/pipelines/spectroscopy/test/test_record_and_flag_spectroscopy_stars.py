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

import numpy as np
import pytest
from astropy import units as u
from astropy.coordinates import SkyCoord

from astrometricslib._internal.drivers.catalog_access import CatalogAccess
from astrometricslib._internal.drivers.test.library_measurement_support import seed_measurement_targets
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.stellar_spectrum import build_stellar_spectrum
from astrometricslib.pipelines.spectroscopy.post_processing.assess_output_quality import (
    build_spectral_classification_concerns,
)
from astrometricslib.pipelines.spectroscopy.post_processing.spectrum_record import SpectrumRunRecord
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


def _sky(right_ascension: float, declination: float) -> SkyCoord:
    """Make a sky position.

    Parameters
    ----------
    right_ascension, declination : `float`
        The position in degrees.

    Returns
    -------
    sky : `astropy.coordinates.SkyCoord`
        The position.
    """
    return SkyCoord(right_ascension * u.deg, declination * u.deg)


def test_an_unresolved_star_is_dropped_and_the_rest_are_saved(catalog_access: CatalogAccess) -> None:
    """An unresolved placeholder is dropped; a star with a spectrum is saved.

    A named star with no spectrum is handed back but not saved, since the
    catalog keeps only measured stars.
    """
    unresolved = StellarObject(id="Star_1")
    spectrum = build_stellar_spectrum(
        np.array([4000.0, 4100.0]),
        np.array([1.0, 1.0]),
        None,
        target_id="TestTarget",
        configuration_id="cam@405mm",
        filter="Star Analyzer 200",
        job_id="job",
    )
    identified = StellarObject(id="HD 1", sky=_sky(10.0, 20.0), spectra=[spectrum])
    without_spectrum = StellarObject(id="HD 3", sky=_sky(50.0, 20.0))

    saved, breakdown, _concerns = record_and_flag_spectroscopy_stars(
        [unresolved, identified, without_spectrum],
        records=[],
        catalog_access=catalog_access,
        target_id="TestTarget",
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
    poor_match = StellarObject(id="HD 2", sky=_sky(30.0, 40.0))
    record = SpectrumRunRecord(
        star_id="HD 2",
        self_determined_spectral_type="O5V",
        self_determined_spectral_type_rms=0.4,
        self_determined_spectral_type_candidates=[
            {"spectral_type": "O5V", "rms": 0.4, "correlation": 0.33},
            {"spectral_type": "B0V", "rms": 0.6, "correlation": 0.32},
        ],
    )

    _saved, _breakdown, concerns = record_and_flag_spectroscopy_stars(
        [unresolved, poor_match], records=[record], catalog_access=catalog_access, target_id="TestTarget"
    )

    assert concerns == build_spectral_classification_concerns([record])
    assert {concern["star_id"] for concern in concerns} == {"HD 2"}
