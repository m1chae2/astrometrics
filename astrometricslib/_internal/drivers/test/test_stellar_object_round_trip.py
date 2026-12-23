"""Purpose: Check that a saved star keeps its records through the merges.

Description: A star is saved to the catalog and loaded again. These tests
build stars from the new records (position, catalog values, light curve,
photometry summary, variability and spectra) and save them in two ways:
straight into the catalog, and through the pipeline merge rules
(`merge_astrometry_stellar_object`, `merge_photometry_stellar_object` and
`merge_spectroscopy_stellar_object`) with `record_pipeline_stars`. They check
that every record comes back equal, that a rerun replaces only what it
measured, and that astrometry, photometry and spectroscopy keep what the
others saved. The catalog is a throwaway one inside the test's temporary
folder, never the real one.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import astropy.units as u
import pytest
from astropy.coordinates import SkyCoord

from astrometricslib._internal.drivers.catalog_access import CatalogAccess
from astrometricslib._internal.drivers.test.library_measurement_support import (
    frame_path,
    seed_measurement_targets,
)
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.models.light_curve import PhotometrySummary, Variability
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.pipelines.shared.star_recording import (
    merge_astrometry_stellar_object,
    merge_photometry_stellar_object,
    merge_spectroscopy_stellar_object,
    record_pipeline_stars,
)

STAR_ID = "HD 86728"
"""A catalog name, so the star is not dropped as unresolved."""

_PATHS = [frame_path("M 13", index) for index in range(6)]


@pytest.fixture
def catalog_access(tmp_path: Path) -> CatalogAccess:
    """Give each test its own empty catalog inside the test's temporary folder.

    Parameters
    ----------
    tmp_path : `pathlib.Path`
        The test's temporary folder.

    Returns
    -------
    catalog_access : `CatalogAccess`
        Catalog access over a library that holds the target M 13 and no stars.
    """
    library_path = tmp_path / "library"
    (library_path / "targets").mkdir(parents=True)
    (library_path / "frames").mkdir(parents=True)
    config = AppConfiguration()
    config.update_config({"Image Library": {"path": str(library_path)}})
    seed_measurement_targets(str(library_path / "astrometrics.db"), ["M 13"])
    return CatalogAccess(config)


def _reload(catalog_access: CatalogAccess) -> StellarObject:
    """Load the test star back from the catalog.

    Parameters
    ----------
    catalog_access : `CatalogAccess`
        The catalog the star was saved into.

    Returns
    -------
    star : `StellarObject`
        The saved row.
    """
    (row,) = catalog_access.get_by_ids("stellar_catalog", [STAR_ID])
    return row


def _record(catalog_access: CatalogAccess, star: StellarObject, merge: Callable[..., Any]) -> None:
    """Save a run's star through a merge rule.

    Parameters
    ----------
    catalog_access : `CatalogAccess`
        The catalog.
    star : `StellarObject`
        The star the run made.
    merge : `~collections.abc.Callable`
        The merge rule of the run.
    """
    record_pipeline_stars(
        [star], catalog_access=catalog_access, target_id="M 13", merge_function=merge, already_dropped=True
    )


def _run_star(make_star: Callable[..., Any], **fields: Any) -> StellarObject:
    """Build the star a pipeline run makes.

    Parameters
    ----------
    make_star : `~collections.abc.Callable`
        The conftest fixture.
    **fields : `Any`
        Arguments of the fixture, such as ``frame_paths``.

    Returns
    -------
    star : `StellarObject`
        The star on target M 13.
    """
    star = make_star(STAR_ID, target_ids=["M 13"], **fields)
    star.sky = SkyCoord(250.0 * u.deg, 36.0 * u.deg)
    return star


def test_every_record_survives_a_plain_save(
    catalog_access: CatalogAccess, make_star: Callable[..., Any], make_spectrum: Callable[..., Any]
) -> None:
    """A star saved as it is comes back equal, part by part."""
    star = _run_star(
        make_star,
        with_catalog=True,
        frame_paths=_PATHS[:3],
        spectra=[make_spectrum(target_id="M 13", configuration_id="cam@405mm")],
    )
    star.photometry = PhotometrySummary(notes=["a note"], job_id="job-1")
    star.variability = [Variability(configuration_id="setup-1", filter="L", point_count=3)]
    catalog_access.merge_and_record("stellar_catalog", [star], lambda _existing, updated: updated)
    loaded = _reload(catalog_access)
    # The quality of a light curve is worked out from its points on every read.
    quality = loaded.photometry.quality
    assert quality.saturated_points_removed == 0
    star.photometry = star.photometry.model_copy(update={"quality": quality})
    assert loaded == star


def test_a_photometry_rerun_replaces_only_the_frames_it_measured(
    catalog_access: CatalogAccess, make_star: Callable[..., Any]
) -> None:
    """The second run wins on shared frames; other frames and entries stay."""
    first = _run_star(make_star, frame_paths=_PATHS[:3])
    first.variability = [
        Variability(configuration_id="setup-1", filter="L", score=1.0),
        Variability(configuration_id="setup-2", filter="L", score=2.0),
    ]
    _record(catalog_access, first, merge_photometry_stellar_object)

    second = _run_star(make_star, frame_paths=_PATHS[2:5])
    second.light_curve["flux"][:] = 9000.0 * second.light_curve["flux"].unit
    second.variability = [Variability(configuration_id="setup-1", filter="L", score=5.0)]
    second.photometry = PhotometrySummary(notes=["second run"], job_id="job-2")
    _record(catalog_access, second, merge_photometry_stellar_object)

    loaded = _reload(catalog_access)
    fluxes = dict(zip(loaded.light_curve["frame_path"], loaded.light_curve["flux"].value, strict=True))
    assert set(fluxes) == set(_PATHS[:5])
    assert fluxes[_PATHS[0]] == pytest.approx(1000.0)
    assert fluxes[_PATHS[2]] == pytest.approx(9000.0)
    scores = {record.configuration_id: record.score for record in loaded.variability}
    assert scores == {"setup-1": 5.0, "setup-2": 2.0}
    assert loaded.photometry.notes == ["second run"]


def test_spectroscopy_replaces_its_own_stack_and_keeps_the_others(
    catalog_access: CatalogAccess, make_star: Callable[..., Any], make_spectrum: Callable[..., Any]
) -> None:
    """A rerun replaces the spectrum of its own stack; photometry stays."""
    photometry_star = _run_star(make_star, frame_paths=_PATHS[:2])
    _record(catalog_access, photometry_star, merge_photometry_stellar_object)

    first = _run_star(
        make_star,
        spectra=[make_spectrum(target_id="M 13", configuration_id="cam@405mm", spectral_type="K0")],
    )
    _record(catalog_access, first, merge_spectroscopy_stellar_object)
    second = _run_star(
        make_star,
        spectra=[make_spectrum(target_id="M 13", configuration_id="cam@405mm", spectral_type="G2")],
    )
    _record(catalog_access, second, merge_spectroscopy_stellar_object)

    loaded = _reload(catalog_access)
    assert len(loaded.spectra) == 1
    assert loaded.spectra[0].classification.spectral_type == "G2"
    assert len(loaded.light_curve) == 2


def test_astrometry_takes_the_position_and_catalog_and_keeps_the_measurements(
    catalog_access: CatalogAccess, make_star: Callable[..., Any]
) -> None:
    """Astrometry updates sky and catalog values and keeps the light curve."""
    _record(catalog_access, _run_star(make_star, frame_paths=_PATHS[:2]), merge_photometry_stellar_object)
    update = _run_star(make_star, with_catalog=True, ra_deg=250.0001, dec_deg=36.0001)
    update.sky_job_id = "job-astrometry-2"
    update.target_ids = ["M 13", "M 92"]
    _record(catalog_access, update, merge_astrometry_stellar_object)

    loaded = _reload(catalog_access)
    assert loaded.sky.ra.deg == pytest.approx(250.0001)
    assert loaded.sky_job_id == "job-astrometry-2"
    assert loaded.catalog is not None
    assert loaded.target_ids == ["M 13", "M 92"]
    assert len(loaded.light_curve) == 2


def test_a_detected_star_with_no_measurement_is_added_by_astrometry(
    catalog_access: CatalogAccess, make_star: Callable[..., Any]
) -> None:
    """Astrometry saves a detected star that has no light curve or spectrum."""
    _record(catalog_access, _run_star(make_star, with_catalog=True), merge_astrometry_stellar_object)
    (saved,) = catalog_access.get_by_ids("stellar_catalog", [STAR_ID])
    assert saved.catalog is not None
