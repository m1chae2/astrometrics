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
from astrometricslib.models.quality.spectroscopy_quality import StageQualityCheckpoint, metric
from astrometricslib.models.stellar_source import StellarObject, poor_fit_limit
from astrometricslib.models.stellar_spectrum import (
    SpectrumClassification,
    StellarSpectrum,
    build_stellar_spectrum,
)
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
        stage_quality=[
            StageQualityCheckpoint(
                stage="processing",
                metrics=[metric("classification_rms", 0.4, "relative RMS", poor_fit_limit(0.01), False)],
            )
        ],
    )

    _saved, _breakdown, concerns = record_and_flag_spectroscopy_stars(
        [unresolved, poor_match], records=[record], catalog_access=catalog_access, target_id="TestTarget"
    )

    assert concerns == build_spectral_classification_concerns([record])
    assert {concern["star_id"] for concern in concerns} == {"HD 2"}


def _spectrum(
    filter_name: str = "Star Analyzer 200", configuration_id: str = "cam@405mm", job_id: str = "job"
) -> StellarSpectrum:
    """Build a small spectrum on a stack of the seeded target.

    Parameters
    ----------
    filter_name, configuration_id, job_id : `str`, optional
        The stack the spectrum names, and the job that made it.

    Returns
    -------
    spectrum : `StellarSpectrum`
        The spectrum.
    """
    return build_stellar_spectrum(
        np.array([4000.0, 4100.0]),
        np.array([1.0, 1.0]),
        None,
        target_id="TestTarget",
        configuration_id=configuration_id,
        filter=filter_name,
        job_id=job_id,
        classification=SpectrumClassification(spectral_type="A0e"),
    )


def _spectrum_rows(catalog_access: CatalogAccess, star_id: str) -> list[tuple[int, str]]:
    """Read a star's spectrum rows straight from the database.

    Returns
    -------
    rows : `list` [`tuple` [`int`, `str`]]
        ``(stack_key, file_path)`` of each row.
    """
    import sqlite3

    with sqlite3.connect(catalog_access._database_path()) as connection:
        return connection.execute(
            "SELECT p.stack_key, p.file_path FROM spectra p JOIN stellar_objects s USING (star_key) "
            "WHERE s.id = ? ORDER BY p.stack_key",
            (star_id,),
        ).fetchall()


def _star_columns(catalog_access: CatalogAccess, star_id: str) -> tuple[int, str, int, int]:
    """Read a star's spectrum-derived columns.

    Returns
    -------
    columns : `tuple` [`int`, `str`, `int`, `int`]
        ``has_spectra``, ``spectral_type``, ``emission`` and the number of
        ``star_features`` rows.
    """
    import sqlite3

    with sqlite3.connect(catalog_access._database_path()) as connection:
        row = connection.execute(
            "SELECT has_spectra, spectral_type, emission, "
            "(SELECT COUNT(*) FROM star_features f WHERE f.star_key = s.star_key) "
            "FROM stellar_objects s WHERE id = ?",
            (star_id,),
        ).fetchone()
    return row


def test_a_rerun_that_drops_a_star_removes_its_record_and_keeps_the_file(
    catalog_access: CatalogAccess,
) -> None:
    """A star the rerun no longer extracts loses its record, not its file."""
    first = [
        StellarObject(id="HD 1", sky=_sky(10.0, 20.0), spectra=[_spectrum(job_id="old")]),
        StellarObject(id="HD 2", sky=_sky(30.0, 20.0), spectra=[_spectrum(job_id="old")]),
    ]
    record_and_flag_spectroscopy_stars(
        first, records=[], catalog_access=catalog_access, target_id="TestTarget"
    )
    ((_stack_key, dropped_path),) = _spectrum_rows(catalog_access, "HD 2")
    stacks_path = Path(catalog_access._stacks_path())
    assert (stacks_path / dropped_path).exists() or any(stacks_path.rglob(Path(dropped_path).name))
    assert _star_columns(catalog_access, "HD 2")[:2] == (1, "A0e")

    rerun = [StellarObject(id="HD 1", sky=_sky(10.0, 20.0), spectra=[_spectrum(job_id="new")])]
    record_and_flag_spectroscopy_stars(
        rerun, records=[], catalog_access=catalog_access, target_id="TestTarget"
    )

    assert _spectrum_rows(catalog_access, "HD 2") == []
    assert _star_columns(catalog_access, "HD 2") == (0, "", 0, 0)
    assert len(_spectrum_rows(catalog_access, "HD 1")) == 1
    assert catalog_access.get_by_ids("stellar_catalog", ["HD 2"])  # the star stays
    assert any(stacks_path.rglob(Path(dropped_path).name))  # the file stays


def test_a_spectrum_on_another_stack_is_untouched(catalog_access: CatalogAccess) -> None:
    """A rerun of one stack leaves a star's spectrum on another stack."""
    from astrometricslib._internal.drivers.library_tables import TargetStore
    from astrometricslib.models.target import StackConfigurationResult

    database_path = catalog_access._database_path()
    store = TargetStore(database_path)
    (target,) = store.load(["TestTarget"])
    target.stacks.append(
        StackConfigurationResult(
            configuration_key="cam@200mm", filter="Star Analyzer 200", stacked_image="/s/other.fits"
        )
    )
    store.save([target])
    both = StellarObject(
        id="HD 2",
        sky=_sky(30.0, 20.0),
        spectra=[_spectrum(job_id="old"), _spectrum(configuration_id="cam@200mm", job_id="other")],
    )
    keeper = StellarObject(id="HD 1", sky=_sky(10.0, 20.0), spectra=[_spectrum(job_id="old")])
    record_and_flag_spectroscopy_stars(
        [both, keeper], records=[], catalog_access=catalog_access, target_id="TestTarget"
    )
    assert len(_spectrum_rows(catalog_access, "HD 2")) == 2

    rerun = [StellarObject(id="HD 1", sky=_sky(10.0, 20.0), spectra=[_spectrum(job_id="new")])]
    record_and_flag_spectroscopy_stars(
        rerun, records=[], catalog_access=catalog_access, target_id="TestTarget"
    )

    assert len(_spectrum_rows(catalog_access, "HD 2")) == 1
    assert _star_columns(catalog_access, "HD 2")[:2] == (1, "A0e")


def test_a_failed_run_removes_nothing(catalog_access: CatalogAccess, monkeypatch: pytest.MonkeyPatch) -> None:
    """When the save raises, no earlier spectrum record is removed."""
    first = [StellarObject(id="HD 2", sky=_sky(30.0, 20.0), spectra=[_spectrum(job_id="old")])]
    record_and_flag_spectroscopy_stars(
        first, records=[], catalog_access=catalog_access, target_id="TestTarget"
    )

    def fail(*_arguments: object, **_keywords: object) -> None:
        """Stand in for a save that fails.

        Raises
        ------
        RuntimeError
            Always.
        """
        raise RuntimeError("save failed")

    monkeypatch.setattr(catalog_access, "merge_and_record", fail)
    rerun = [StellarObject(id="HD 1", sky=_sky(10.0, 20.0), spectra=[_spectrum(job_id="new")])]
    with pytest.raises(RuntimeError):
        record_and_flag_spectroscopy_stars(
            rerun, records=[], catalog_access=catalog_access, target_id="TestTarget"
        )

    assert len(_spectrum_rows(catalog_access, "HD 2")) == 1
    assert _star_columns(catalog_access, "HD 2")[:2] == (1, "A0e")


def test_a_limited_run_removes_nothing(catalog_access: CatalogAccess) -> None:
    """A run capped to the brightest stars keeps the other stars' records."""
    first = [StellarObject(id="HD 2", sky=_sky(30.0, 20.0), spectra=[_spectrum(job_id="old")])]
    record_and_flag_spectroscopy_stars(
        first, records=[], catalog_access=catalog_access, target_id="TestTarget"
    )

    rerun = [StellarObject(id="HD 1", sky=_sky(10.0, 20.0), spectra=[_spectrum(job_id="new")])]
    record_and_flag_spectroscopy_stars(
        rerun, records=[], catalog_access=catalog_access, target_id="TestTarget", remove_stale=False
    )

    assert len(_spectrum_rows(catalog_access, "HD 2")) == 1
    assert _star_columns(catalog_access, "HD 2")[:2] == (1, "A0e")
