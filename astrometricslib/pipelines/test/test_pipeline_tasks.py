"""Purpose: Unit tests for analyze_target/stacking and Target workflow.

Description: Verifies analyze_target, stack_frames's homogeneous frame
validation, and the add_frame/analyze_frame_spectroscopy helpers that
workflow relies on -- the free functions that replaced Target's former
orchestration methods.
"""

import sqlite3
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Never

import numpy as np
import pytest
from astropy.io import fits
from astropy.modeling.models import Gaussian2D
from pytest_mock import MockerFixture

from astrometricslib import Astrometrics
from astrometricslib._internal.drivers.catalog_access import CatalogAccess, StarPosition
from astrometricslib._internal.drivers.test.library_measurement_support import (
    put_stars,
    seed_measurement_targets,
)
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.foundation.errors import ConflictError
from astrometricslib.models.moving_object import CascadeStage
from astrometricslib.models.stellar_source import SpectroscopyResult, StellarObject
from astrometricslib.models.target import FrameRecord, StackConfigurationResult, Target
from astrometricslib.pipelines import tasks
from astrometricslib.pipelines.shared.frame_grouping import add_frame
from astrometricslib.pipelines.shared.star_recording import (
    StarIdentificationBreakdown,
    _reconcile_position_only_star_ids,
    drop_unresolved_stars,
)
from astrometricslib.pipelines.spectroscopy.frame_analysis import analyze_frame_spectroscopy
from astrometricslib.pipelines.stacking import stage as stacking_stage
from astrometricslib.pipelines.test.test_pipeline_result_keys import (
    assert_result_keys,
)


def _make_image_fits(path: str, shape: tuple = (100, 100)) -> None:
    """Write a dummy FITS image file for use as test fixture data."""
    arr = np.zeros(shape, dtype=np.float32)
    hdu = fits.PrimaryHDU(arr)
    hdu.header["OBJECT"] = "Vega"
    hdu.header["INSTRUME"] = "TestCam"
    hdu.writeto(path, overwrite=True)


def test_drop_unresolved_stars_separates_catalog_position_and_dropped(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify drop_unresolved_stars buckets, filters, and logs correctly.

    Catalog-matched (SIMBAD/Gaia) and position-only (FIELD_J) stars
    are kept and counted separately; bare Star_N placeholders --
    including session-prefixed ones -- are dropped and counted as
    unresolved.
    """
    import logging

    catalog_star = StellarObject(id="* alf Lyr", name="Vega")
    catalog_star.is_catalog_identified = True

    position_only_star = StellarObject(id="FIELD_J083344.3-263740")
    position_only_star.is_catalog_identified = False

    bare_placeholder = StellarObject(id="Star_3")
    prefixed_placeholder = StellarObject(id="sess1:Star_7")

    with caplog.at_level(logging.INFO, logger="astrometricslib.pipelines.shared.star_recording"):
        resolved, breakdown = drop_unresolved_stars(
            [catalog_star, position_only_star, bare_placeholder, prefixed_placeholder],
            target_id="TestTarget",
            pipeline_name="astrometry",
        )

    assert resolved == [catalog_star, position_only_star]
    assert breakdown.catalog_matched == 1
    assert breakdown.position_only == 1
    assert breakdown.unresolved == 2

    assert "TestTarget" in caplog.text
    assert "astrometry" in caplog.text
    assert "1 catalog-matched" in caplog.text
    assert "1 position-only" in caplog.text
    assert "2 dropped" in caplog.text


def test_drop_unresolved_stars_empty_input_returns_zero_counts() -> None:
    """Verify an empty input produces an empty result and all-zero counts."""
    resolved, breakdown = drop_unresolved_stars([], target_id="EmptyTarget", pipeline_name="photometry")

    assert resolved == []
    assert breakdown == StarIdentificationBreakdown(catalog_matched=0, position_only=0, unresolved=0)


def _position_only_star(id_: str, ra: float, dec: float) -> StellarObject:
    """Build a minimal position-only StellarObject for reconciliation tests.

    Returns
    -------
    star : `StellarObject`
        A star with a FIELD_J-style id and a real position, but no
        catalog match.
    """
    star = StellarObject(id=id_, name=id_)
    star.right_ascension = ra
    star.declination = dec
    star.is_catalog_identified = False
    return star


class _StubCatalogAccess:
    """Fake catalog_access that only answers list_position_only_stars."""

    def __init__(self, stars: list[StarPosition]) -> None:
        self._stars = stars

    def list_position_only_stars(self, target_id: str | None = None) -> list[StarPosition]:
        """Return this stub's stars, filtered the way the real one would.

        Returns
        -------
        list [`StarPosition`]
            The stub's stars belonging to `target_id`.
        """
        if target_id is None:
            return list(self._stars)
        return [star for star in self._stars if target_id in star.target_ids]


def test_reconcile_position_only_star_ids_reuses_a_nearby_existing_row(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify a star within the match radius reuses that row's id.

    FIELD_J{ra:.4f}{dec:+.4f} bins position to 0.36 arcsec, well inside
    the solve-to-solve scatter a real re-solve produces, so two solves
    of the same physical star mint two different ids without this
    reconciliation.
    """
    import logging

    existing_id = "FIELD_J083344.3000-263740.0000"
    new_star = _position_only_star("FIELD_J083344.3050-263739.9980", ra=128.834305, dec=-26.62777)
    stub_catalog_access = _StubCatalogAccess([
        StarPosition(id=existing_id, right_ascension=128.834300, declination=-26.627778, target_ids=["M42"])
    ])

    with caplog.at_level(logging.INFO, logger="astrometricslib.pipelines.shared.star_recording"):
        result = _reconcile_position_only_star_ids(
            [new_star], catalog_access=stub_catalog_access, target_id="M42"
        )

    assert result[0].id == existing_id
    assert result[0].name == existing_id
    assert "Reconciled 1 position-only" in caplog.text


def test_reconcile_position_only_star_ids_leaves_a_distant_star_alone() -> None:
    """Verify a distant star keeps its own freshly minted id."""
    fresh_id = "FIELD_J083344.3050-263739.9980"
    new_star = _position_only_star(fresh_id, ra=128.834305, dec=-26.62777)
    stub_catalog_access = _StubCatalogAccess([
        # 0.5 degrees away -- nowhere near CATALOG_MATCH_RADIUS_ARCSEC.
        StarPosition(
            id="FIELD_J083744.3000-263740.0000",
            right_ascension=129.334300,
            declination=-26.627778,
            target_ids=["M42"],
        )
    ])

    result = _reconcile_position_only_star_ids(
        [new_star], catalog_access=stub_catalog_access, target_id="M42"
    )

    assert result[0].id == fresh_id


def test_reconcile_position_only_star_ids_only_matches_the_same_targets_rows() -> None:
    """Verify a row belonging only to a different target is not reused.

    target_id is a comma-joined string, so membership must be checked
    by splitting it, not by substring or exact equality against the
    whole field -- the same reasoning
    StellarCatalog.list_object_summaries's identical filter documents.
    """
    new_star = _position_only_star("FIELD_J083344.3050-263739.9980", ra=128.834305, dec=-26.62777)
    stub_catalog_access = _StubCatalogAccess([
        StarPosition(
            id="FIELD_J083344.3000-263740.0000",
            right_ascension=128.834300,
            declination=-26.627778,
            target_ids=["OtherTarget"],
        )
    ])

    result = _reconcile_position_only_star_ids(
        [new_star], catalog_access=stub_catalog_access, target_id="M42"
    )

    assert result[0].id == "FIELD_J083344.3050-263739.9980"


def test_reconcile_position_only_star_ids_matches_a_multi_target_row() -> None:
    """Verify a comma-joined target_id matches this target among several."""
    existing_id = "FIELD_J083344.3000-263740.0000"
    new_star = _position_only_star("FIELD_J083344.3050-263739.9980", ra=128.834305, dec=-26.62777)
    stub_catalog_access = _StubCatalogAccess([
        StarPosition(
            id=existing_id,
            right_ascension=128.834300,
            declination=-26.627778,
            target_ids=["M42", "M43"],
        )
    ])

    result = _reconcile_position_only_star_ids(
        [new_star], catalog_access=stub_catalog_access, target_id="M42"
    )

    assert result[0].id == existing_id


def test_reconcile_position_only_star_ids_never_lets_two_new_stars_collide() -> None:
    """Verify two new stars matching one existing row don't collapse onto it.

    Colliding two genuinely different stars onto one row would silently
    lose one of them the next time that id is upserted -- the second
    match keeps its own id rather than claiming an already-reused one.
    """
    existing_id = "FIELD_J083344.3000-263740.0000"
    first = _position_only_star("FIELD_J083344.3010-263739.9990", ra=128.834304, dec=-26.627777)
    second = _position_only_star("FIELD_J083344.3020-263739.9970", ra=128.834308, dec=-26.627769)
    stub_catalog_access = _StubCatalogAccess([
        StarPosition(id=existing_id, right_ascension=128.834300, declination=-26.627778, target_ids=["M42"])
    ])

    result = _reconcile_position_only_star_ids(
        [first, second], catalog_access=stub_catalog_access, target_id="M42"
    )

    reconciled_ids = {star.id for star in result}
    assert existing_id in reconciled_ids
    # Exactly one of the two claimed the existing row; the other kept
    # its own id rather than colliding onto the same one.
    assert len(reconciled_ids) == 2


def test_reconcile_position_only_star_ids_skips_catalog_matched_stars() -> None:
    """Verify a SIMBAD/Gaia-matched star is never touched by reconciliation.

    Only FIELD_J-prefixed ids are ever position-derived; a real catalog
    id must never be overwritten by a positional match.
    """
    catalog_star = StellarObject(id="* alf Lyr", name="Vega")
    catalog_star.right_ascension = 279.234735
    catalog_star.declination = 38.783689
    catalog_star.is_catalog_identified = True
    stub_catalog_access = _StubCatalogAccess([
        StarPosition(
            id="FIELD_J184257.9364+384701.2804",
            right_ascension=279.234735,
            declination=38.783689,
            target_ids=["Vega"],
        )
    ])

    result = _reconcile_position_only_star_ids(
        [catalog_star], catalog_access=stub_catalog_access, target_id="Vega"
    )

    assert result[0].id == "* alf Lyr"


def test_reconcile_position_only_star_ids_handles_a_lookup_failure_gracefully() -> None:
    """Verify a lookup error doesn't block recording of this run's stars.

    Reconciliation is an optimisation over an already-correct (if
    duplicative) storage path, so its own failure must be
    swallowed rather than propagated.
    """

    class _BrokenCatalogAccess:
        def list_position_only_stars(self, *args: Any, **kwargs: Any) -> Never:
            raise sqlite3.OperationalError("catalog unreachable")

    new_star = _position_only_star("FIELD_J083344.3050-263739.9980", ra=128.834305, dec=-26.62777)

    result = _reconcile_position_only_star_ids(
        [new_star], catalog_access=_BrokenCatalogAccess(), target_id="M42"
    )

    assert result[0].id == "FIELD_J083344.3050-263739.9980"


@pytest.mark.filterwarnings("ignore:No sources were found")
def test_target_analyze_target(tmp_path: Any) -> None:
    """Test that analyzing a target frame runs the astrometry pipeline.

    Confirms the pipeline correctly identifies stars in the frame.
    """
    config = AppConfiguration()
    original_path = config.get_value("Image Library", "path", fallback="./library")
    config.update_config({"Image Library": {"path": str(tmp_path)}})

    try:
        astrometrics = Astrometrics(config=config)

        image_path = str(tmp_path / "test_image.fits")
        _make_image_fits(image_path)

        target = astrometrics.targets.create("Vega")
        from astrometricslib import FrameRecord

        results = tasks.analyze_target(target, frames=[FrameRecord(path=image_path)])
        assert "stellar_objects" in results
        assert "wcs" in results
    finally:
        config.update_config({"Image Library": {"path": original_path}})


def test_target_stack_frames_homogeneous_validation() -> None:
    """Verifies that stacking.

    validates that only homogeneous frame types are stacked,.
    and raises a ConflictError if frames are mixed or missing.
    """
    # 1. Test empty frames
    target = Target(id="EmptyTarget")
    with pytest.raises(ConflictError, match=r"Target has no frames available to stack\."):
        stacking_stage.stack_frames(target)

    # 2. Test mixed frames (SPEC + standard LIGHT)
    target_mixed = Target(
        id="MixedTarget",
        frames=[
            FrameRecord(path="/path/to/frame1.fits", type="light", filter="SPEC", exposure_s=10.0),
            FrameRecord(path="/path/to/frame2.fits", type="light", filter="Ha", exposure_s=10.0),
        ],
    )
    with pytest.raises(
        ConflictError, match=r"Target contains a mixed set of spectral.*and standard imaging frames"
    ):
        stacking_stage.stack_frames(target_mixed)

    # 3. Test homogeneous frames (no mixed-frame error, though it might
    # fail later due to missing file/Siril execution)
    target_homog = Target(
        id="SpectralTarget",
        frames=[
            FrameRecord(path="/path/to/frame1.fits", type="light", filter="SPEC", exposure_s=10.0),
            FrameRecord(path="/path/to/frame2.fits", type="light", filter="SPEC", exposure_s=10.0),
        ],
    )

    # It should pass the homogeneous check and return None due to
    # dummy paths and unconfigured Siril driver
    result = stacking_stage.stack_frames(target_homog)
    assert result is None


def test_target_add_frame_validation(tmp_path: Path) -> None:
    """Verify that add_frame extracts FITS metadata, prevents duplicate paths.

    Also verifies multi-modal frame types can be added to a single target.
    """
    # Create test FITS files
    standard_fit = tmp_path / "standard.fits"
    spectral_fit = tmp_path / "spectral.fits"

    # Write standard FITS
    arr = np.zeros((10, 10), dtype=np.float32)
    hdu1 = fits.PrimaryHDU(arr)
    hdu1.header["OBJECT"] = "Vega"
    hdu1.header["FILTER"] = "LUMINANCE"
    hdu1.header["EXPTIME"] = 5.0
    hdu1.header["GAIN"] = "800"
    hdu1.writeto(standard_fit, overwrite=True)

    # Write spectral FITS
    hdu2 = fits.PrimaryHDU(arr)
    hdu2.header["OBJECT"] = "Vega"
    hdu2.header["FILTER"] = "SPECTROSCOPY"
    hdu2.header["EXPTIME"] = 10.0
    hdu2.header["GAIN"] = "1600"
    hdu2.writeto(spectral_fit, overwrite=True)

    target = Target(id="Vega")

    # 1. Add standard frame
    rec1 = add_frame(target, str(standard_fit))
    assert rec1.filter.name == "L"
    assert rec1.exposure_s == pytest.approx(5.0)
    assert rec1.gain == 800
    assert target.exposure_s == pytest.approx(5.0)
    assert len(target.frames) == 1

    # 2. Add duplicate frame
    rec2 = add_frame(target, str(standard_fit))
    assert rec2 == rec1
    assert len(target.frames) == 1

    # 3. Add spectral frame to the same target (multi-modal target support)
    rec3 = add_frame(target, str(spectral_fit))
    assert rec3.filter.name == "SPEC"
    assert rec3.exposure_s == pytest.approx(10.0)
    assert target.exposure_s == pytest.approx(15.0)
    assert len(target.frames) == 2


def _spectral_stack() -> StackConfigurationResult:
    """Make the spectral stack that a saved spectrum of the target belongs to.

    Returns
    -------
    stack : `StackConfigurationResult`
        A Star Analyzer stack entry.
    """
    return StackConfigurationResult(
        configuration_key="cam@405mm", filter="Star Analyzer 200", stacked_image="/library/spectrum.fits"
    )


def test_target_analyze_frame_spectroscopy(tmp_path: Path, mocker: MockerFixture) -> None:
    """Tests analyze_frame_spectroscopy.

    coordinates execution and target ID mapping, and stores nothing.
    """
    from astrometricslib.foundation import config as config_loader

    config = AppConfiguration()
    original_instance = config_loader._instance
    config_loader._instance = config

    original_path = config.get_value("Image Library", "path", fallback="./library")
    config.update_config({"Image Library": {"path": str(tmp_path)}})

    try:
        # Create a mock fits file
        fit_path = tmp_path / "vega_spec.fits"
        arr = np.zeros((10, 10), dtype=np.float32)
        hdu = fits.PrimaryHDU(arr)
        hdu.header["OBJECT"] = "Vega"
        hdu.header["FILTER"] = "SPECTROSCOPY"
        hdu.header["EXPTIME"] = 5.0
        hdu.writeto(fit_path, overwrite=True)

        # Mock Pipelines
        from astrometricslib._internal.drivers.image import AstrometricsImage
        from astrometricslib.pipelines.shared.analysis_context import AnalysisContext

        img = AstrometricsImage(str(fit_path))
        mock_context = AnalysisContext(image=img, stellar_objects=[StellarObject(id="Vega_Star")], wcs=None)

        mocker.patch(
            "astrometricslib.pipelines.astrometry.pipeline.AstrometryPipeline.detect_stars",
            return_value=mock_context,
        )
        mocker.patch(
            "astrometricslib.pipelines.spectroscopy.pipeline.SpectroscopyPipeline.process",
            # Only a star with a spectrum is saved.
            return_value=[
                StellarObject(
                    id="Vega_Star",
                    spectroscopy=SpectroscopyResult(wavelengths_angstrom=[4000.0], intensities=[1.0]),
                )
            ],
        )

        target = Target(id="Vega", stacks=[_spectral_stack()])
        # The saved spectrum belongs to a stack of the library's target.
        CatalogAccess(config).put([target], "target_catalog", {})
        _context, objs = analyze_frame_spectroscopy(target, str(fit_path))

        assert len(objs) == 1
        assert objs[0].id == "Vega_Star"
        assert "Vega" in objs[0].target_ids
        assert len(target.frames) == 1

        # A single frame is no stack, so its spectrum is not stored.
        assert CatalogAccess(config).get("stellar_catalog", {}) == []
    finally:
        config.update_config({"Image Library": {"path": original_path}})
        config_loader._instance = original_instance


def test_analyze_frame_spectroscopy_does_not_disturb_other_stars_indexed_columns(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    """Verify an unrelated star's has_spectra survives the write.

    Regression test: analyze_frame_spectroscopy used to load every
    stellar object, merge this frame's stars in, and write the whole
    table back out through a hand-rolled INSERT that never populated
    has_spectra/has_photometry -- silently blanking those two indexed
    columns for every other star in the catalog on every single-frame
    analysis. Recording through CatalogAccess.merge_and_record touches
    only this frame's own star ids, so an unrelated row's indexed
    columns must come back unchanged.
    """
    from astrometricslib.foundation import config as config_loader

    config = AppConfiguration()
    original_instance = config_loader._instance
    config_loader._instance = config

    original_path = config.get_value("Image Library", "path", fallback="./library")
    config.update_config({"Image Library": {"path": str(tmp_path)}})

    try:
        from astrometricslib._internal.drivers.catalog_access import CatalogAccess

        catalog_access = CatalogAccess(config)
        other_star = StellarObject(id="Unrelated_Star", name="Unrelated_Star")
        other_star.spectroscopy = SpectroscopyResult(
            wavelengths_angstrom=[4000.0, 5000.0],
            intensities=[1.0, 2.0],
        )
        assert other_star.has_spectra
        # The spectrum belongs to a spectral stack of a library target.
        seed_measurement_targets(catalog_access._database_path(), ["M 13"])
        put_stars(catalog_access, [other_star])

        fit_path = tmp_path / "vega_spec.fits"
        arr = np.zeros((10, 10), dtype=np.float32)
        hdu = fits.PrimaryHDU(arr)
        hdu.header["OBJECT"] = "Vega"
        hdu.header["FILTER"] = "SPECTROSCOPY"
        hdu.header["EXPTIME"] = 5.0
        hdu.writeto(fit_path, overwrite=True)

        from astrometricslib._internal.drivers.image import AstrometricsImage
        from astrometricslib.pipelines.shared.analysis_context import AnalysisContext

        img = AstrometricsImage(str(fit_path))
        mock_context = AnalysisContext(image=img, stellar_objects=[StellarObject(id="Vega_Star")], wcs=None)

        mocker.patch(
            "astrometricslib.pipelines.astrometry.pipeline.AstrometryPipeline.detect_stars",
            return_value=mock_context,
        )
        mocker.patch(
            "astrometricslib.pipelines.spectroscopy.pipeline.SpectroscopyPipeline.process",
            # Only a star with a spectrum is saved.
            return_value=[
                StellarObject(
                    id="Vega_Star",
                    spectroscopy=SpectroscopyResult(wavelengths_angstrom=[4000.0], intensities=[1.0]),
                )
            ],
        )

        target = Target(id="Vega", stacks=[_spectral_stack()])
        catalog_access.put([target], "target_catalog", {})
        analyze_frame_spectroscopy(target, str(fit_path))

        summaries = {s.id: s for s in catalog_access.list_star_summaries()}
        assert summaries["Unrelated_Star"].has_spectra is True
        assert "Vega_Star" not in summaries
    finally:
        config.update_config({"Image Library": {"path": original_path}})
        config_loader._instance = original_instance


def _write_asteroid_detection_frame_fits(path, star_pixel_xy, extra_source_pixel_xy_list=()) -> None:  # ruff: ignore[missing-type-function-argument]
    """Write a synthetic light frame FITS file with Gaussian source(s).

    `extra_source_pixel_xy_list` adds further one-off point sources to
    this single frame only, e.g. to simulate a cosmic ray that a real
    moving object's persistence chain must not absorb.
    """
    rng = np.random.default_rng(0)
    data = rng.normal(100.0, 5.0, (64, 64)).astype(np.float32)
    yy, xx = np.mgrid[0:64, 0:64]
    data += Gaussian2D(5000.0, star_pixel_xy[0], star_pixel_xy[1], 2.0, 2.0)(xx, yy)
    for extra_pixel_x, extra_pixel_y in extra_source_pixel_xy_list:
        data += Gaussian2D(5000.0, extra_pixel_x, extra_pixel_y, 2.0, 2.0)(xx, yy)
    header = fits.Header()
    header["RA"] = 150.0
    header["DEC"] = 0.0
    fits.PrimaryHDU(data.astype(np.float32), header=header).writeto(path, overwrite=True)


def _write_asteroid_detection_stack_fits(path) -> None:  # ruff: ignore[missing-type-function-argument]
    """Write a synthetic stack FITS file with a real TAN WCS header."""
    header = fits.Header()
    header["NAXIS1"] = 64
    header["NAXIS2"] = 64
    header["CTYPE1"] = "RA---TAN"
    header["CTYPE2"] = "DEC--TAN"
    header["CRVAL1"] = 150.0
    header["CRVAL2"] = 0.0
    header["CRPIX1"] = 32.0
    header["CRPIX2"] = 32.0
    header["CD1_1"] = -0.0005
    header["CD1_2"] = 0.0
    header["CD2_1"] = 0.0
    header["CD2_2"] = 0.0005
    header["CUNIT1"] = "deg"
    header["CUNIT2"] = "deg"
    fits.PrimaryHDU(np.zeros((64, 64), dtype=np.float32), header=header).writeto(path, overwrite=True)


def test_target_analyze_target_asteroid_detection(tmp_path: Path, mocker: MockerFixture) -> None:
    """Verify analyze_target wires the asteroid detection pipeline.

    Candidates are populated on the Target, and the quality summary
    reflects the pipeline's own metrics and session provenance.
    """
    mocker.patch("astroquery.imcce.Skybot.cone_search", return_value=None)

    star_pixel_positions = [(20.0, 20.0), (25.0, 23.0), (30.0, 26.0), (35.0, 29.0)]
    timestamps = [0.0, 600.0, 1200.0, 1800.0]
    frames = []
    for index, (star_pixel, timestamp) in enumerate(zip(star_pixel_positions, timestamps, strict=False)):
        frame_path = tmp_path / f"frame{index}.fits"
        _write_asteroid_detection_frame_fits(frame_path, star_pixel)
        frames.append(FrameRecord(path=str(frame_path), timestamp=timestamp))

    stack_path = tmp_path / "stack.fits"
    _write_asteroid_detection_stack_fits(stack_path)

    target = Target(id="AsteroidDetectionTestTarget", frames=frames)
    target.stacks.append(StackConfigurationResult(configuration_key="main", stacked_image=str(stack_path)))

    result = tasks.analyze_target(target, pipeline_type="asteroid_detection")

    assert_result_keys(result, "asteroid_detection")
    assert result["status"] == "completed"
    assert len(target.asteroid_detection.candidates) == 1
    assert target.asteroid_detection.candidates[0].cascade_stage == CascadeStage.RATE_LINEARITY_CONFIRMED

    summary = target.asteroid_detection.quality_summary
    assert summary is not None
    assert summary.upstream_quality_summary_reference == "astrometry"
    assert summary.asteroid_detection_metrics.frames_with_wcs_estimate == 4
    assert summary.asteroid_detection_metrics.candidates_rate_linearity_confirmed == 1
    assert len(summary.target_session_breakdown) == 1
    assert summary.target_session_breakdown[0].frames_contributed == 4
    failed_details = [gate.detail for gate in summary.gates if gate.status.value == "failed"]
    assert "not matched to a known body" in failed_details[0]


def test_target_analyze_target_asteroid_detection_drops_rejected_candidates(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    """Verify only surviving candidates are recorded onto the target.

    A cosmic-ray-like point source appearing in a single frame only
    chains into its own single-detection candidate alongside the
    genuine moving-object track. `analyze_target` should still report
    it in the run's metrics (the full discrimination-cascade audit
    trail), but must not record it onto `target.asteroid_detection.candidates`
    -- otherwise a dense field's rejected noise chains bloat the
    target's recorded record without limit.
    """
    mocker.patch("astroquery.imcce.Skybot.cone_search", return_value=None)

    star_pixel_positions = [(20.0, 20.0), (25.0, 23.0), (30.0, 26.0), (35.0, 29.0)]
    timestamps = [0.0, 600.0, 1200.0, 1800.0]
    frames = []
    for index, (star_pixel, timestamp) in enumerate(zip(star_pixel_positions, timestamps, strict=False)):
        frame_path = tmp_path / f"frame{index}.fits"
        extra_sources = [(50.0, 10.0)] if index == 0 else []
        _write_asteroid_detection_frame_fits(frame_path, star_pixel, extra_sources)
        frames.append(FrameRecord(path=str(frame_path), timestamp=timestamp))

    stack_path = tmp_path / "stack.fits"
    _write_asteroid_detection_stack_fits(stack_path)

    target = Target(id="AsteroidDetectionMixedTestTarget", frames=frames)
    target.stacks.append(StackConfigurationResult(configuration_key="main", stacked_image=str(stack_path)))

    result = tasks.analyze_target(target, pipeline_type="asteroid_detection")

    assert_result_keys(result, "asteroid_detection")
    assert result["status"] == "completed"
    # Only the confirmed track is recorded -- the single-frame cosmic
    # ray is dropped, not carried onto the target.
    assert len(target.asteroid_detection.candidates) == 1
    assert target.asteroid_detection.candidates[0].cascade_stage == CascadeStage.RATE_LINEARITY_CONFIRMED

    # But the pipeline's own metrics still account for both candidates
    # it evaluated, proving the drop happens at recording time, not
    # inside the discrimination cascade itself.
    summary = target.asteroid_detection.quality_summary
    assert summary.asteroid_detection_metrics.candidates_detected == 2
    assert summary.asteroid_detection_metrics.candidates_rate_linearity_confirmed == 1
    assert result["candidates"] == target.asteroid_detection.candidates


def _grid_star_positions(count, spacing=30.0, margin=30.0, per_row=6):  # ruff: ignore[missing-return-type-private-function, missing-type-function-argument]
    """Well-separated star pixel positions on a grid, generous clearance.

    Returns
    -------
    positions : `list` [`tuple` [`float`, `float`]]
        Each star's `(x, y)` pixel position.
    """
    return [
        (margin + (index % per_row) * spacing, margin + (index // per_row) * spacing)
        for index in range(count)
    ]


def _write_photometry_frame_fits(path, star_pixel_positions, date_obs, faint_positions=()) -> None:  # ruff: ignore[missing-type-function-argument]
    """Write a synthetic light frame FITS file with many Gaussian sources.

    The stars at ``faint_positions`` are given a peak of 60 ADU, about 12 times
    the 5 ADU noise of the sky, instead of 5000.
    """
    rng = np.random.default_rng(0)
    shape = (256, 256)
    data = rng.normal(100.0, 5.0, shape).astype(np.float32)
    yy, xx = np.mgrid[0 : shape[0], 0 : shape[1]]
    for star_x, star_y in star_pixel_positions:
        data += Gaussian2D(5000.0, star_x, star_y, 2.0, 2.0)(xx, yy)
    for star_x, star_y in faint_positions:
        data += Gaussian2D(60.0, star_x, star_y, 2.0, 2.0)(xx, yy)
    header = fits.Header()
    header["DATE-OBS"] = date_obs
    fits.PrimaryHDU(data.astype(np.float32), header=header).writeto(path, overwrite=True)


def _use_a_synthetic_stack(
    monkeypatch: pytest.MonkeyPatch,
    frame_paths: Sequence[str],
    stars: Sequence[tuple[str, str, tuple[float, float]]],
    simbad_named_count: int = 0,
) -> None:
    """Give the photometry run a stack star list and a sky map for every frame.

    The run takes its star list from the stack's identification and every
    frame's sky map from the stack's registration. This test has neither, so
    the readers are replaced: the stack has a current identification, every
    frame has the same exact sky map (these frames never move), and the star
    list holds the given stars at the sky positions their pixels have in that
    map. No Siril and no catalog is used.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        The fixture that undoes the change after the test.
    frame_paths : `Sequence` [`str`]
        Every frame of the run.
    stars : `Sequence` [`tuple`]
        Each star's library id, name and ``(x, y)`` pixel in the frames.
    simbad_named_count : `int`, optional
        How many of the stars the star list says SIMBAD named.
    """
    import numpy as np

    from astrometricslib.pipelines.photometry import batch, runner
    from astrometricslib.pipelines.photometry.pre_processing.frame_mapping import wcs_from_solved_header
    from astrometricslib.pipelines.photometry.pre_processing.stack_frame_maps import FrameMap, FrameMaps
    from astrometricslib.pipelines.photometry.pre_processing.stack_star_list import RunStarList
    from astrometricslib.test.synthetic import drifted_frame_solves

    solves = drifted_frame_solves(list(frame_paths), (256, 256), (0.0, 0.0))
    wcs = wcs_from_solved_header(solves[frame_paths[0]].header)
    pixels = np.array([position for _, _, position in stars], dtype=float)
    sky = np.asarray(wcs.all_pix2world(pixels, 0), dtype=float)
    star_list = RunStarList(
        library_ids=[star_id for star_id, _, _ in stars],
        names=[name for _, name, _ in stars],
        aliases=[[] for _ in stars],
        gaia_source_ids=[None for _ in stars],
        g_mag=np.full(len(stars), np.nan),
        ra_deg=sky[:, 0],
        dec_deg=sky[:, 1],
        outside_stack=np.zeros(len(stars), dtype=bool),
        pmra_mas_per_year=np.full(len(stars), np.nan),
        pmdec_mas_per_year=np.full(len(stars), np.nan),
        blended=np.zeros(len(stars), dtype=bool),
        simbad_named_count=simbad_named_count,
    )
    frame_maps = FrameMaps(
        maps={path: FrameMap(wcs, 256, 256, "composed", None) for path in frame_paths},
    )
    monkeypatch.setattr(runner, "read_stack_identification", lambda _path: object())
    monkeypatch.setattr(runner, "read_stack_orientation", lambda *_arguments: object())
    monkeypatch.setattr(runner, "read_header", lambda *_arguments, **_keywords: {})
    monkeypatch.setattr(batch, "read_run_star_list", lambda _identification: star_list)
    monkeypatch.setattr(batch, "build_frame_maps", lambda *_arguments: frame_maps)
    monkeypatch.setattr(batch, "add_stars_outside_the_stack", lambda *_arguments: None)
    monkeypatch.setattr(batch, "merge_blended_stars", lambda *_arguments: 0)
    monkeypatch.setattr(batch, "fill_catalog_variability", lambda *_arguments: None)


def _photometry_stack() -> StackConfigurationResult:
    """Make the image stack a photometry run keeps its summary on.

    Returns
    -------
    stack : `StackConfigurationResult`
        A stack entry with no camera, so no frame is left out for it.
    """
    return StackConfigurationResult(configuration_key="Test", stacked_image="/library/stack.fits")


def test_target_analyze_target_photometry_runs_each_session_independently(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify photometry measures each session in its own frames.

    Session A's frames show 12 stars at one set of pixel positions; session B's
    frames (a different calendar night) show 18 stars at other positions. The
    run's one star list holds all 30 stars, each under its own library id. A
    star that a session's reference frame does not show is dropped from that
    session, so session A tracks its 12 stars and session B its 18. If the
    sessions were measured as one, the counts would not add up to the 30.
    """
    monkeypatch.setenv("ASTROMETRICS_CONFIG_PATH", str(tmp_path / "astrometrics.config.toml"))
    config = AppConfiguration()
    config.update_config({"Image Library": {"path": str(tmp_path)}})
    catalog_access = CatalogAccess(config=config)

    session_a_positions = _grid_star_positions(12)
    # Session B's stars sit on a grid shifted away from session A's, so every
    # star of the list is in one session's frames only.
    session_b_positions = [(x + 15.0, y + 100.0) for x, y in _grid_star_positions(18)]

    import datetime as datetime_module

    session_a_base = datetime_module.datetime(2026, 1, 1, 22, 0, 0)
    session_b_base = datetime_module.datetime(2026, 1, 5, 22, 0, 0)

    frames = []
    for session_index, (base_datetime, positions) in enumerate([
        (session_a_base, session_a_positions),
        (session_b_base, session_b_positions),
    ]):
        for frame_index in range(2):
            frame_datetime = base_datetime + datetime_module.timedelta(minutes=5 * frame_index)
            frame_path = tmp_path / f"session{session_index}_frame{frame_index}.fits"
            _write_photometry_frame_fits(frame_path, positions, frame_datetime.isoformat())
            frames.append(
                FrameRecord(
                    path=str(frame_path),
                    role="LIGHT",
                    timestamp=frame_datetime.timestamp(),
                )
            )

    stars = [
        (f"{label}-{index:03d}", f"{label}-{index:03d}", position)
        for label, positions in (("SessA", session_a_positions), ("SessB", session_b_positions))
        for index, position in enumerate(positions)
    ]
    _use_a_synthetic_stack(monkeypatch, [frame.path for frame in frames], stars)

    target = Target(id="PhotometrySessionSplitTestTarget", frames=frames, stacks=[_photometry_stack()])
    # The light curves go on frames of the library, so save the target.
    catalog_access.put([target], "target_catalog", {})

    result = tasks.analyze_target(target, pipeline_type="photometry", catalog_access=catalog_access)

    expected_independent_total = len(session_a_positions) + len(session_b_positions)

    assert_result_keys(result, "photometry")
    assert result["status"] == "completed"
    assert result["starsProcessed"] == expected_independent_total
    assert result["starsFound"] == expected_independent_total

    summary = target.stacks[0].quality.photometry
    assert summary is not None
    assert len(summary.target_session_ids) == 2

    # The stack's star list names every star, so each is catalog-matched, and
    # nothing is unresolved.
    assert summary.photometry_metrics.catalog_matched_star_count == expected_independent_total
    assert summary.photometry_metrics.position_only_star_count == 0
    assert summary.photometry_metrics.unresolved_star_count == 0
    # Every session's map came from the stack's: none was solved or replaced.
    assert summary.photometry_metrics.sessions_with_reused_header_wcs == summary.target_session_ids
    assert summary.photometry_metrics.sessions_with_replaced_header_wcs == []

    # Each session's stars keep their own distinct, real ids -- proof
    # both sessions' measurements made it into the merged, recorded set
    # rather than one session's output overwriting or crowding out the other's.
    recorded_stars = catalog_access.get("stellar_catalog", {}) or []
    recorded_ids = {star.id for star in recorded_stars}
    assert sum(1 for star_id in recorded_ids if star_id.startswith("SessA-")) == len(session_a_positions)
    assert sum(1 for star_id in recorded_ids if star_id.startswith("SessB-")) == len(session_b_positions)


def test_target_analyze_target_photometry_names_stars_from_the_stack_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify the stack's star list gives the recorded star its identity.

    The run places the star from its sky position through the frame's own map,
    measures it, and saves it under the library id and name the stack's
    identification gave it, with the SIMBAD count of the list in the summary.
    """
    monkeypatch.setenv("ASTROMETRICS_CONFIG_PATH", str(tmp_path / "astrometrics.config.toml"))
    config = AppConfiguration()
    config.update_config({"Image Library": {"path": str(tmp_path)}})
    catalog_access = CatalogAccess(config=config)

    positions = _grid_star_positions(5)

    import datetime as datetime_module

    frame_datetime = datetime_module.datetime(2026, 1, 1, 22, 0, 0)
    frame_path = tmp_path / "frame0.fits"
    _write_photometry_frame_fits(frame_path, positions, frame_datetime.isoformat())
    frames = [FrameRecord(path=str(frame_path), role="LIGHT", timestamp=frame_datetime.timestamp())]
    _use_a_synthetic_stack(
        monkeypatch, [str(frame_path)], [("* alf Lyr", "Vega", positions[0])], simbad_named_count=1
    )

    target = Target(id="PhotometryAstrometrySeedTestTarget", frames=frames, stacks=[_photometry_stack()])
    # The light curves go on frames of the library, so save the target.
    catalog_access.put([target], "target_catalog", {})

    result = tasks.analyze_target(target, pipeline_type="photometry", catalog_access=catalog_access)

    assert_result_keys(result, "photometry")
    assert result["status"] == "completed"
    assert result["starsProcessed"] == 1

    recorded_stars = catalog_access.get("stellar_catalog", {}) or []
    matching = [star for star in recorded_stars if star.id == "* alf Lyr"]
    assert len(matching) == 1
    assert matching[0].name == "Vega"

    summary = target.stacks[0].quality.photometry
    assert summary is not None
    assert summary.photometry_metrics.astrometry_identified_star_count == 1
    assert summary.photometry_metrics.sessions_with_reused_header_wcs == summary.target_session_ids
    assert summary.photometry_metrics.catalog_matched_star_count == 1
    assert summary.photometry_metrics.position_only_star_count == 0
    assert summary.photometry_metrics.unresolved_star_count == 0


def test_target_analyze_target_photometry_measures_all_stars_but_saves_only_those_above_the_floor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify a faint star is measured, counted and not saved.

    One star is bright (a light-curve signal-to-noise far above 250) and one
    has a flux of about the sky noise. Both are in the star list and are
    measured. Only the bright one is saved, and the summary says one star was
    processed (saved) of two found (measured).
    """
    monkeypatch.setenv("ASTROMETRICS_CONFIG_PATH", str(tmp_path / "astrometrics.config.toml"))
    config = AppConfiguration()
    config.update_config({"Image Library": {"path": str(tmp_path)}})
    catalog_access = CatalogAccess(config=config)

    import datetime as datetime_module

    frame_datetime = datetime_module.datetime(2026, 1, 1, 22, 0, 0)
    frames = []
    for frame_index in range(3):
        moment = frame_datetime + datetime_module.timedelta(minutes=5 * frame_index)
        frame_path = tmp_path / f"frame{frame_index}.fits"
        _write_photometry_frame_fits(
            frame_path, [(60.0, 60.0)], moment.isoformat(), faint_positions=[(150.0, 150.0)]
        )
        frames.append(FrameRecord(path=str(frame_path), role="LIGHT", timestamp=moment.timestamp()))
    _use_a_synthetic_stack(
        monkeypatch,
        [frame.path for frame in frames],
        [("Bright", "Bright", (60.0, 60.0)), ("Faint", "Faint", (150.0, 150.0))],
    )
    target = Target(id="PhotometryFloorTestTarget", frames=frames, stacks=[_photometry_stack()])
    # The light curves go on frames of the library, so save the target.
    catalog_access.put([target], "target_catalog", {})

    result = tasks.analyze_target(target, pipeline_type="photometry", catalog_access=catalog_access)

    assert result["starsFound"] == 2
    assert result["starsProcessed"] == 1
    recorded_ids = {star.id for star in catalog_access.get("stellar_catalog", {}) or []}
    assert recorded_ids == {"Bright"}


def test_a_rerun_of_photometry_replaces_the_targets_earlier_light_curves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify a second run removes the light curve of a star it does not save.

    The first run saves two stars. In the second run one of them is gone from
    the star list (it was misnamed, or fell below the floor), so its saved
    light
    curve is removed, and the other is replaced by the new run's light curve.
    """
    monkeypatch.setenv("ASTROMETRICS_CONFIG_PATH", str(tmp_path / "astrometrics.config.toml"))
    config = AppConfiguration()
    config.update_config({"Image Library": {"path": str(tmp_path)}})
    catalog_access = CatalogAccess(config=config)

    import datetime as datetime_module

    positions = [(60.0, 60.0), (150.0, 150.0)]
    frame_datetime = datetime_module.datetime(2026, 1, 1, 22, 0, 0)
    frames = []
    for frame_index in range(3):
        moment = frame_datetime + datetime_module.timedelta(minutes=5 * frame_index)
        frame_path = tmp_path / f"frame{frame_index}.fits"
        _write_photometry_frame_fits(frame_path, positions, moment.isoformat())
        frames.append(FrameRecord(path=str(frame_path), role="LIGHT", timestamp=moment.timestamp()))
    paths = [frame.path for frame in frames]
    target = Target(id="PhotometryRerunTestTarget", frames=frames, stacks=[_photometry_stack()])
    # The light curves go on frames of the library, so save the target.
    catalog_access.put([target], "target_catalog", {})

    _use_a_synthetic_stack(monkeypatch, paths, [("One", "One", positions[0]), ("Two", "Two", positions[1])])
    tasks.analyze_target(target, pipeline_type="photometry", catalog_access=catalog_access)
    assert {star.id for star in catalog_access.get("stellar_catalog", {}) or []} == {"One", "Two"}

    _use_a_synthetic_stack(monkeypatch, paths, [("One", "One", positions[0])])
    tasks.analyze_target(target, pipeline_type="photometry", catalog_access=catalog_access)

    remaining = {star.id: star for star in catalog_access.get("stellar_catalog", {}) or []}
    assert set(remaining) == {"One"}
    assert len(remaining["One"].photometry.timestamps) == 3


def test_target_analyze_target_photometry_without_a_current_identification_measures_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify a stack with no current star identification has no work.

    Photometry has no star list to measure without the stack's identification,
    and finds none by itself. The run saves nothing and says why.
    """
    from astrometricslib.pipelines.photometry import runner

    monkeypatch.setenv("ASTROMETRICS_CONFIG_PATH", str(tmp_path / "astrometrics.config.toml"))
    config = AppConfiguration()
    config.update_config({"Image Library": {"path": str(tmp_path)}})
    catalog_access = CatalogAccess(config=config)

    import datetime as datetime_module

    frame_datetime = datetime_module.datetime(2026, 1, 1, 22, 0, 0)
    frame_path = tmp_path / "frame0.fits"
    _write_photometry_frame_fits(frame_path, _grid_star_positions(5), frame_datetime.isoformat())
    frames = [FrameRecord(path=str(frame_path), role="LIGHT", timestamp=frame_datetime.timestamp())]
    monkeypatch.setattr(runner, "read_stack_identification", lambda _path: None)

    target = Target(id="PhotometryNoIdentificationTestTarget", frames=frames, stacks=[_photometry_stack()])

    result = tasks.analyze_target(target, pipeline_type="photometry", catalog_access=catalog_access)

    assert_result_keys(result, "photometry")
    assert result["status"] == "completed"
    assert result["starsProcessed"] == 0
    assert result["starsFound"] == 0
    summary = target.stacks[0].quality.photometry
    assert summary.photometry_metrics.astrometry_identified_star_count == 0
    assert summary.photometry_metrics.sessions_with_reused_header_wcs == []
    assert (catalog_access.get("stellar_catalog", {}) or []) == []


class _FakeLinearWcs:
    """A trivial linear pixel->world stand-in for a real plate solve.

    ra = ra_offset + x*scale_deg_per_px; dec = dec_offset + y*scale_deg_per_px
    Precise enough for unit tests that only need controllable, known sky
    positions -- not a real WCS, just duck-types `wcs_pix2world` the way
    `dispatch._stars_to_sky` calls it.
    """

    def __init__(self, ra_offset: float, dec_offset: float, scale_deg_per_px: float = 0.0001) -> None:
        self.ra_offset = ra_offset
        self.dec_offset = dec_offset
        self.scale_deg_per_px = scale_deg_per_px

    def wcs_pix2world(self, x_array, y_array, _origin):  # ruff: ignore[missing-return-type-private-function, missing-type-function-argument]
        ra = self.ra_offset + np.array(x_array) * self.scale_deg_per_px
        dec = self.dec_offset + np.array(y_array) * self.scale_deg_per_px
        return ra, dec


def _make_matching_test_star(star_id: str, pixel_x: float, pixel_y: float) -> StellarObject:
    """Build a minimal StellarObject with a pixel position and light curve.

    Enough for `_match_and_merge_across_sessions`/
    `_merge_light_curves` to operate on without needing a
    real VariabilityAnalyzer run.

    Returns
    -------
    star : `StellarObject`
        The constructed test star.
    """
    from datetime import datetime, timedelta

    from astrometricslib.models.stellar_source import PhotometryResult

    t0 = datetime(2026, 1, 1)
    timestamps = [t0 + timedelta(minutes=5 * i) for i in range(5)]
    fluxes = [100.0, 101.0, 99.0, 100.0, 102.0]
    star = StellarObject(id=star_id)
    star.star_data = {"xcentroid": pixel_x, "ycentroid": pixel_y}
    star.photometry = PhotometryResult(
        timestamps=timestamps,
        fluxes=fluxes,
        fluxes_normalized=fluxes,
        fluxes_detrended=fluxes,
        airmasses=[1.1] * 5,
        is_saturated=[False] * 5,
    )
    return star


def _make_test_session(session_index: int) -> object:
    from datetime import date as date_cls

    from astrometricslib.pipelines.shared.target_sessions import TargetSession

    return TargetSession(
        id=f"MatchTestTarget:session{session_index}",
        target_id="MatchTestTarget",
        night_date=date_cls(2026, 1, 1 + session_index),
        gain="800",
        offset="0",
        frame_paths=[f"session{session_index}_frame0.fits"],
    )


def test_match_and_merge_across_sessions_merges_matching_stars(mocker: MockerFixture) -> None:
    """Verify a star detected in two sessions merges into one canonical entry.

    Session A's star at pixel (10, 10) and session B's star at pixel
    (30, 30) are given WCS solutions that place them at the identical
    sky position -- they must merge into one canonical StellarObject
    (keeping session A's id, since it's chronologically first),
    recording a `StellarSessionMatch` for the contributing session.
    Session A's second star and session B's second star sit far from
    everything and must remain standalone.
    """
    session_a = _make_test_session(0)
    session_b = _make_test_session(1)

    star_a1 = _make_matching_test_star(f"{session_a.id}:Star_1", 10.0, 10.0)
    star_a2 = _make_matching_test_star(f"{session_a.id}:Star_2", 500.0, 500.0)
    star_b1 = _make_matching_test_star(f"{session_b.id}:Star_1", 30.0, 30.0)
    star_b2 = _make_matching_test_star(f"{session_b.id}:Star_2", 900.0, 900.0)

    # session B's WCS is chosen so its star at (30, 30) lands exactly on
    # session A's star-1 sky position, while both sessions' second stars
    # land far away from anything.
    wcs_a = _FakeLinearWcs(ra_offset=100.0, dec_offset=20.0)
    wcs_b = _FakeLinearWcs(
        ra_offset=100.0 + 10 * 0.0001 - 30 * 0.0001, dec_offset=20.0 + 10 * 0.0001 - 30 * 0.0001
    )

    from astrometricslib.pipelines.photometry.batch import _match_and_merge_across_sessions

    target = Target(id="MatchTestTarget")
    per_session_results = [
        (SimpleNamespace(stellar_objects=[star_a1, star_a2]), []),
        (SimpleNamespace(stellar_objects=[star_b1, star_b2]), []),
    ]

    merged, sessions_missing_wcs, match_count = _match_and_merge_across_sessions(
        [session_a, session_b],
        per_session_results,
        target,
        session_wcs_map={session_a.id: wcs_a, session_b.id: wcs_b},
    )

    assert sessions_missing_wcs == []
    assert match_count == 1
    assert len(merged) == 3

    merged_by_id = {star.id: star for star in merged}
    assert star_a1.id in merged_by_id
    assert star_b1.id not in merged_by_id  # folded into star_a1, not recorded separately
    assert star_a2.id in merged_by_id
    assert star_b2.id in merged_by_id

    merged_star = merged_by_id[star_a1.id]
    assert len(merged_star.session_matches) == 1
    assert merged_star.session_matches[0].session_id == session_b.id
    assert len(merged_star.photometry.timestamps) == 10  # 5 from each session


def test_match_and_merge_across_sessions_leaves_a_session_without_a_map_separate() -> None:
    """A session with no entry in `session_wcs_map` has no sky positions.

    Its stars stay separate records, and the session is listed as missing a
    sky map. Nothing is plate-solved to give it one.
    """
    session_a = _make_test_session(0)
    star_a1 = _make_matching_test_star(f"{session_a.id}:Star_1", 10.0, 10.0)

    from astrometricslib.pipelines.photometry.batch import _match_and_merge_across_sessions

    target = Target(id="MatchTestTarget")
    per_session_results = [(SimpleNamespace(stellar_objects=[star_a1]), [])]

    merged, sessions_missing_wcs, match_count = _match_and_merge_across_sessions(
        [session_a], per_session_results, target, session_wcs_map={}
    )

    assert sessions_missing_wcs == [session_a.id]
    assert match_count == 0
    assert merged == [star_a1]


def test_match_and_merge_across_sessions_avoids_double_assignment_when_ambiguous(
    mocker: MockerFixture,
) -> None:
    """Verify a canonical star only absorbs its nearest session-star match.

    One canonical star (from session A) and two session-B stars both
    fall within the matching tolerance of it -- a naive "first match
    within tolerance wins" per-star loop could merge both B stars into
    the same canonical entry, corrupting its light curve with two
    unrelated stars' data. The nearer B star must win; the farther one
    must become its own standalone canonical entry instead.
    """
    session_a = _make_test_session(0)
    session_b = _make_test_session(1)

    star_a1 = _make_matching_test_star(f"{session_a.id}:Star_1", 0.0, 0.0)
    # Both B stars project to within 5" of star_a1 at dec=20 with this
    # scale, but star_b1 (closer) must win over star_b2 (farther).
    star_b1 = _make_matching_test_star(f"{session_b.id}:Star_1", 1.0, 0.0)
    star_b2 = _make_matching_test_star(f"{session_b.id}:Star_2", 2.0, 0.0)

    wcs_a = _FakeLinearWcs(ra_offset=100.0, dec_offset=20.0, scale_deg_per_px=0.0000003)
    wcs_b = _FakeLinearWcs(ra_offset=100.0, dec_offset=20.0, scale_deg_per_px=0.0000003)

    from astrometricslib.pipelines.photometry.batch import _match_and_merge_across_sessions

    target = Target(id="MatchTestTarget")
    per_session_results = [
        (SimpleNamespace(stellar_objects=[star_a1]), []),
        (SimpleNamespace(stellar_objects=[star_b1, star_b2]), []),
    ]

    merged, sessions_missing_wcs, match_count = _match_and_merge_across_sessions(
        [session_a, session_b],
        per_session_results,
        target,
        tolerance_arcsec=5.0,
        session_wcs_map={session_a.id: wcs_a, session_b.id: wcs_b},
    )

    assert sessions_missing_wcs == []
    assert match_count == 1
    assert len(merged) == 2  # star_a1 (absorbed star_b1) + star_b2 standalone

    merged_star_a1 = next(star for star in merged if star.id == star_a1.id)
    assert len(merged_star_a1.session_matches) == 1
    assert len(merged_star_a1.photometry.timestamps) == 10  # merged with star_b1, not star_b2

    assert any(star.id == star_b2.id for star in merged)


def test_merge_light_curves_keeps_inter_session_level_difference() -> None:
    """Verify merging keeps each session's own normalized level.

    Each session is normalized against its own comparison stars, so its
    level is the between-night comparison of the star. Rescaling the
    incoming segment to the canonical segment's median would remove a real
    brightness change between nights. The merge must concatenate both
    segments unchanged and sort them by time.
    """
    from datetime import datetime, timedelta

    from astrometricslib.models.stellar_source import PhotometryResult
    from astrometricslib.pipelines.photometry.batch import _merge_light_curves

    t0 = datetime(2026, 1, 1)
    canonical = PhotometryResult(
        timestamps=[t0 + timedelta(minutes=i) for i in range(5)],
        fluxes=[100.0] * 5,
        fluxes_normalized=[1.0, 1.01, 0.99, 1.0, 1.02],
        fluxes_detrended=[1.0, 1.01, 0.99, 1.0, 1.02],
        airmasses=[1.1] * 5,
        is_saturated=[False] * 5,
    )
    # A different session, same star, at about 5x the canonical level.
    new_segment = PhotometryResult(
        timestamps=[t0 + timedelta(days=10, minutes=i) for i in range(5)],
        fluxes=[500.0] * 5,
        fluxes_normalized=[5.0, 5.05, 4.95, 5.0, 5.1],
        fluxes_detrended=[5.0, 5.05, 4.95, 5.0, 5.1],
        airmasses=[1.2] * 5,
        is_saturated=[False] * 5,
    )

    merged = _merge_light_curves(canonical, new_segment)

    assert len(merged.timestamps) == 10
    assert merged.timestamps == sorted(merged.timestamps)
    assert merged.fluxes_normalized == canonical.fluxes_normalized + new_segment.fluxes_normalized
    assert merged.fluxes_detrended == canonical.fluxes_detrended + new_segment.fluxes_detrended
