"""Purpose: Unit tests for pipelines/spectroscopy/batch.py.

Description: Verifies the session-grouped spectroscopy processing path
(process_spectroscopy_frames_by_session and its worker/helpers) --
frame-pixel projection, per-frame WCS resolution priority (own header
over session-level over fallback), recording, and session-level
orchestration -- without depending on solve-field or real
multiprocessing dispatch.
"""

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from astropy.io import fits
from astropy.modeling.models import Gaussian2D
from astropy.wcs import WCS

from astrometricslib._internal.drivers.catalog_access import CatalogAccess
from astrometricslib.foundation import config as config_loader
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.models.quality.gate_result import GateStatus
from astrometricslib.models.quality.spectroscopy_quality import StageQualityCheckpoint, metric
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.target import FrameRecord, Target
from astrometricslib.pipelines.spectroscopy import batch
from astrometricslib.pipelines.spectroscopy.post_processing.record_quality import PROCESSING_QUALITY_GATE_NAME
from astrometricslib.test.synthetic.sky_map import tan_sky_map
from astrometricslib.utilities import parallel_batch


@pytest.fixture
def isolated_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[AppConfiguration]:
    """Swap the process-wide config singleton for a fresh, tmp_path-scoped one.

    `_process_single_spectroscopy_frame_worker_v2` constructs its own
    `CatalogAccess()` with no arguments (mirroring the real subprocess
    worker's self-contained-process design), which resolves config via
    `get_configuration()`'s process-wide singleton -- fine for a real,
    separate OS process, but means calling the worker function
    in-process (as these unit tests do, to avoid real multiprocessing
    dispatch) would otherwise silently reuse whatever config singleton
    an earlier test in the same pytest run already cached, pointing at
    a different (possibly non-existent, possibly some other test's)
    library path.

    Yields
    ------
    config : `AppConfiguration`
        The fresh, tmp_path-scoped configuration now installed as the
        process-wide singleton for the duration of the test.
    """
    config = AppConfiguration()
    config.update_config({
        "Image Library": {"path": str(tmp_path)},
        # A real camera section. Without one the instrument model has no
        # dispersion geometry, so it extracts a spectrum of zero length;
        # the pipeline now reports that as an error instead of quietly
        # saving an empty spectrum.
        "Observatory.Camera": {"models": "ZWO ASI 533MM Pro"},
        "Observatory.Camera.ZWO ASI 533MM Pro": {
            "name": "ZWO ASI 533MM Pro",
            "pixel_size_μm": "3.76",
            "sensor_width_px": "3008",
            "sensor_height_px": "3008",
            "grating_distance_mm": "16.54",
            "sensor_min_wavelength": "300",
            "sensor_max_wavelength": "1000",
            "dispersion_orientation": "vertical",
            "dispersion_direction": "positive",
            "dispersion_start_px": "335.3",
            "grating_lines_per_mm": "200",
        },
    })
    # The default observatory configuration has this camera.
    monkeypatch.setattr(
        "astrometricslib._internal.drivers.default_configuration.default_camera_name",
        lambda _config: "ZWO ASI 533MM Pro",
    )
    original_instance = config_loader._instance
    config_loader._instance = config
    yield config
    config_loader._instance = original_instance


def _make_wcs_header(
    ra_center: float = 279.0, dec_center: float = 38.0, scale_deg_per_px: float = 0.0001
) -> fits.Header:
    """Give the header cards of a plain sky map centered on the frame.

    Parameters
    ----------
    ra_center, dec_center : `float`
        The sky position of the frame's middle, in degrees.
    scale_deg_per_px : `float`
        The pixel size on the sky, in degrees.

    Returns
    -------
    header : `astropy.io.fits.Header`
        The sky-map cards.
    """
    return tan_sky_map(ra_center, dec_center, (128, 128), degrees_per_pixel=scale_deg_per_px).to_header()


def _write_frame_fits(path, date_obs, with_own_wcs=False) -> None:  # ruff: ignore[missing-type-function-argument]
    rng = np.random.default_rng(0)
    # Tall enough for the spectrum trail: with the default vertical
    # dispersion it starts about 335 pixels below the star and runs on
    # from there. A frame too short to hold it has no usable spectrum, and
    # the worker rightly records no star for it.
    shape = (1300, 256)
    data = rng.normal(100.0, 5.0, shape).astype(np.float32)
    yy, xx = np.mgrid[0 : shape[0], 0 : shape[1]]
    data += Gaussian2D(5000.0, 128.0, 128.0, 2.0, 2.0)(xx, yy)
    header = fits.Header()
    header["DATE-OBS"] = date_obs
    if with_own_wcs:
        header.update(_make_wcs_header())
    fits.PrimaryHDU(data.astype(np.float32), header=header).writeto(path, overwrite=True)


def _make_seed_star(star_id="* alf Lyr", name="Vega", ra=279.0, dec=38.0) -> StellarObject:  # ruff: ignore[missing-type-function-argument]
    star = StellarObject(id=star_id, name=name)
    star.right_ascension = ra
    star.declination = dec
    star.spectral_type = "A0Va"
    star.star_data = {"xcentroid": 128.0, "ycentroid": 128.0}
    return star


class TestProjectSessionStarsToFramePixels:
    """Unit tests for _project_session_stars_to_frame_pixels."""

    def test_projects_stars_with_known_sky_position(self) -> None:
        """Verify a star with a sky position gets a pixel centroid."""
        wcs = WCS(_make_wcs_header())
        star = _make_seed_star()

        projected = batch._project_session_stars_to_frame_pixels([star], wcs)

        assert len(projected) == 1
        assert projected[0] is not star  # deep copy, not the original
        assert projected[0].id == star.id
        assert "xcentroid" in projected[0].star_data
        assert "ycentroid" in projected[0].star_data

    def test_skips_stars_with_no_sky_position(self) -> None:
        """Verify a star with no ra/dec is silently skipped."""
        wcs = WCS(_make_wcs_header())
        star = StellarObject(id="Unidentified")
        star.star_data = {}

        projected = batch._project_session_stars_to_frame_pixels([star], wcs)

        assert projected == []

    def test_mutation_of_projected_star_does_not_leak_back(self) -> None:
        """Verify mutating a projected copy never mutates the session star."""
        wcs = WCS(_make_wcs_header())
        star = _make_seed_star()

        projected = batch._project_session_stars_to_frame_pixels([star], wcs)
        projected[0].star_data["xcentroid"] = 999.0

        assert star.star_data["xcentroid"] == pytest.approx(128.0)


class TestMergeBatchSummaries:
    """Unit tests for _merge_batch_summaries."""

    def test_merges_succeeded_failed_and_results(self) -> None:
        """Verify multiple sessions' summaries concatenate into one."""
        from astrometricslib.utilities import parallel_batch

        summary_a = parallel_batch.BatchRunSummary(
            succeeded=["a.fits"], failed=[], results={"a.fits": {"status": "success"}}
        )
        summary_b = parallel_batch.BatchRunSummary(
            succeeded=[], failed=[("b.fits", "boom")], results={"b.fits": {"status": "failed"}}
        )

        merged = batch._merge_batch_summaries([summary_a, summary_b])

        assert merged.succeeded == ["a.fits"]
        assert merged.failed == [("b.fits", "boom")]
        assert merged.results == {"a.fits": {"status": "success"}, "b.fits": {"status": "failed"}}


class TestProcessSingleSpectroscopyFrameWorkerV2:
    """Unit tests for _process_single_spectroscopy_frame_worker_v2."""

    def test_prefers_frame_own_header_wcs_over_session_wcs(
        self, tmp_path: Path, isolated_config: AppConfiguration
    ) -> None:
        """Verify a frame's own header WCS wins over the session's WCS."""
        config = isolated_config
        frame_path = tmp_path / "frame.fits"
        _write_frame_fits(frame_path, "2026-01-01T00:00:00", with_own_wcs=True)

        seed_star = _make_seed_star()
        # A deliberately different session WCS -- if the frame's own
        # header WCS wasn't actually preferred, projection would use
        # this wildly different center instead.
        wrong_session_header = _make_wcs_header(ra_center=10.0, dec_center=-10.0)

        result = batch._process_single_spectroscopy_frame_worker_v2(
            str(frame_path), "WorkerTestTarget", [seed_star], wrong_session_header
        )

        assert result["status"] == "success"
        assert result["stars_processed"] == 1

        catalog_access = CatalogAccess(config=config)
        recorded = catalog_access.get("stellar_catalog", {}) or []
        assert any(star.id == "* alf Lyr" for star in recorded)

    def test_uses_session_wcs_when_frame_has_no_own_header_wcs(
        self, tmp_path: Path, isolated_config: AppConfiguration
    ) -> None:
        """Verify the session WCS is used when a frame has none of its own."""
        frame_path = tmp_path / "frame.fits"
        _write_frame_fits(frame_path, "2026-01-01T00:00:00", with_own_wcs=False)

        seed_star = _make_seed_star()
        session_header = _make_wcs_header()

        result = batch._process_single_spectroscopy_frame_worker_v2(
            str(frame_path), "WorkerTestTarget2", [seed_star], session_header
        )

        assert result["status"] == "success"
        assert result["stars_processed"] == 1

    def test_falls_back_to_independent_analysis_when_no_seed_stars(
        self, tmp_path: Path, isolated_config: AppConfiguration
    ) -> None:
        """Verify an empty seed list falls back to the independent flow."""
        frame_path = tmp_path / "frame.fits"
        _write_frame_fits(frame_path, "2026-01-01T00:00:00")

        from astrometricslib import Astrometrics

        astrometrics = Astrometrics()
        astrometrics.targets.create("WorkerFallbackTestTarget")

        result = batch._process_single_spectroscopy_frame_worker_v2(
            str(frame_path), "WorkerFallbackTestTarget", [], None
        )

        assert result["status"] == "success"
        assert result["dispersion_angles"] == []

    def test_falls_back_when_no_wcs_available_at_all(
        self, tmp_path: Path, isolated_config: AppConfiguration
    ) -> None:
        """Verify no usable WCS anywhere falls back to the independent flow."""
        frame_path = tmp_path / "frame.fits"
        _write_frame_fits(frame_path, "2026-01-01T00:00:00", with_own_wcs=False)

        from astrometricslib import Astrometrics

        astrometrics = Astrometrics()
        astrometrics.targets.create("WorkerNoWcsFallbackTarget")

        seed_star = _make_seed_star()

        result = batch._process_single_spectroscopy_frame_worker_v2(
            str(frame_path), "WorkerNoWcsFallbackTarget", [seed_star], None
        )

        assert result["status"] == "success"
        # Fallback path doesn't track per-star quality inputs.
        assert result["dispersion_angles"] == []


class TestProcessSpectroscopyFramesBySession:
    """Unit tests for process_spectroscopy_frames_by_session."""

    def test_identifies_once_per_session_and_dispatches_that_sessions_frames(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify each session identifies once, dispatches its own frames."""
        monkeypatch.setenv("ASTROMETRICS_CONFIG_PATH", str(tmp_path / "astrometrics.config.toml"))
        config = AppConfiguration()
        config.update_config({"Image Library": {"path": str(tmp_path)}})

        import datetime as datetime_module

        session_a_base = datetime_module.datetime(2026, 1, 1, 22, 0, 0)
        session_b_base = datetime_module.datetime(2026, 1, 5, 22, 0, 0)

        frame_records = []
        for session_index, base_datetime in enumerate([session_a_base, session_b_base]):
            for frame_index in range(2):
                frame_datetime = base_datetime + datetime_module.timedelta(minutes=5 * frame_index)
                frame_path = tmp_path / f"session{session_index}_frame{frame_index}.fits"
                _write_frame_fits(frame_path, frame_datetime.isoformat())
                frame_records.append(
                    FrameRecord(path=str(frame_path), role="LIGHT", timestamp=frame_datetime.timestamp())
                )

        target = Target(id="SessionGroupingTestTarget", frames=frame_records)

        from astrometricslib.pipelines.shared import session_identification

        identify_calls = []

        def _fake_identify_session_stars(  # ruff: ignore[missing-return-type-private-function]
            reference_image,  # ruff: ignore[missing-type-function-argument]
            star_identifier,  # ruff: ignore[missing-type-function-argument]
            center_ra=None,  # ruff: ignore[missing-type-function-argument]
            center_dec=None,  # ruff: ignore[missing-type-function-argument]
            **_kw,  # ruff: ignore[missing-type-kwargs]
        ):
            identify_calls.append(reference_image.path)
            return session_identification.SessionIdentificationResult(
                wcs=None,
                stellar_objects=[],
                reused_existing_header_wcs=False,
                solve_attempted=True,
                plate_solve_succeeded=False,
                simbad_matched_count=0,
                sources_detected=0,
            )

        monkeypatch.setattr(session_identification, "identify_session_stars", _fake_identify_session_stars)

        dispatched_batches = []

        def _fake_run_parallel_batch(item_ids, worker_function, worker_arguments=(), **_kw):  # ruff: ignore[missing-return-type-private-function, missing-type-function-argument, missing-type-kwargs]
            from astrometricslib.utilities import parallel_batch

            dispatched_batches.append((list(item_ids), worker_arguments))
            summary = parallel_batch.BatchRunSummary()
            for item_id in item_ids:
                summary.succeeded.append(item_id)
                summary.results[item_id] = {"status": "success", "stars_processed": 0}
            return summary

        from astrometricslib.utilities import parallel_batch as parallel_batch_module

        monkeypatch.setattr(parallel_batch_module, "run_parallel_batch", _fake_run_parallel_batch)

        summary, session_results = batch.process_spectroscopy_frames_by_session(config, target, frame_records)

        assert len(identify_calls) == 2
        assert len(session_results) == 2
        assert len(dispatched_batches) == 2
        dispatched_paths = [set(paths) for paths, _args in dispatched_batches]
        assert {
            str(tmp_path / "session0_frame0.fits"),
            str(tmp_path / "session0_frame1.fits"),
        } in dispatched_paths
        assert {
            str(tmp_path / "session1_frame0.fits"),
            str(tmp_path / "session1_frame1.fits"),
        } in dispatched_paths
        assert len(summary.succeeded) == 4

    def test_excludes_frames_with_no_timestamp(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verify a frame with no timestamp is excluded from sessions."""
        monkeypatch.setenv("ASTROMETRICS_CONFIG_PATH", str(tmp_path / "astrometrics.config.toml"))
        config = AppConfiguration()
        config.update_config({"Image Library": {"path": str(tmp_path)}})

        frame_path = tmp_path / "no_timestamp.fits"
        _write_frame_fits(frame_path, "2026-01-01T00:00:00")
        frame_records = [FrameRecord(path=str(frame_path), role="LIGHT", timestamp=None)]

        target = Target(id="NoTimestampTestTarget", frames=frame_records)

        from astrometricslib.pipelines.shared import session_identification

        monkeypatch.setattr(
            session_identification,
            "identify_session_stars",
            lambda *a, **k: pytest.fail("should never be called: no sessions to identify"),
        )

        summary, session_results = batch.process_spectroscopy_frames_by_session(config, target, frame_records)

        assert session_results == []
        assert summary.succeeded == []


def _make_session(session_id, frame_paths) -> SimpleNamespace:  # ruff: ignore[missing-type-function-argument]
    return SimpleNamespace(id=session_id, frame_paths=frame_paths)


class TestAttachSpectroscopyQualitySummary:
    """Unit tests for _attach_spectroscopy_quality_summary.

    Ported from backend/tests/test_analysis_orchestrator.py when this
    aggregation moved from AnalysisOrchestrator into astrometricslib
    itself, so `target.quality.spectroscopy_variation` is attached by
    the library run, not built by the backend after the fact.
    """

    def test_aggregates_dispersion_and_trail_width_across_frames(self) -> None:
        """Verify per-frame quality inputs aggregate into one summary."""
        target = Target(id="QualitySummaryTestTarget")

        summary = parallel_batch.BatchRunSummary(
            succeeded=["a.fits", "b.fits"],
            failed=[],
            results={
                "a.fits": {
                    "status": "success",
                    "stars_processed": 1,
                    "dispersion_angles": [12.5],
                    "trail_widths": [3.0, 4.0],
                    "zero_order_saturation_fractions": [0.0],
                },
                "b.fits": {
                    "status": "success",
                    "stars_processed": 1,
                    "dispersion_angles": [],
                    "trail_widths": [5.0],
                    "zero_order_saturation_fractions": [0.2],
                },
            },
        )
        session = _make_session("Target:2026-01-01:800:0", ["a.fits", "b.fits"])
        session_results = [(session, SimpleNamespace())]

        batch._attach_spectroscopy_quality_summary(target, summary, session_results)

        assert target.quality.spectroscopy_variation is not None
        metrics = target.quality.spectroscopy_variation.spectroscopy_metrics
        assert metrics.dispersion_angle_deg == pytest.approx(12.5)
        assert metrics.trail_width_profile_available is True
        assert metrics.median_trail_width_px == pytest.approx(4.0)
        assert metrics.zero_order_saturated_pixel_fraction == pytest.approx(0.2)

        assert target.quality.spectroscopy_variation.target_session_ids == [session.id]
        breakdown = target.quality.spectroscopy_variation.target_session_breakdown
        assert len(breakdown) == 1
        assert breakdown[0].frames_contributed == 2
        assert breakdown[0].frames_clipped == 0
        assert target.quality.spectroscopy_variation.upstream_quality_summary_reference == "raw_frames"

    def test_merges_the_stage_quality_rows_of_every_frame(self) -> None:
        """Checkpoints from every frame roll up into one summary and gate."""
        target = Target(id="StageQualityBatchTarget")

        def row(rms: float) -> list[dict]:
            """Build one spectrum's checkpoint as a worker returns it.

            Returns
            -------
            row : `list` [`dict`]
                The spectrum's checkpoints as plain dictionaries.
            """
            return [
                StageQualityCheckpoint(
                    stage="processing", metrics=[metric("classification_rms", rms, "", 0.15, False)]
                ).model_dump()
            ]

        results = {
            "a.fits": {
                "status": "success",
                "stars_processed": 2,
                "zero_order_saturation_fractions": [0.0],
                "spectrum_facts": {
                    "spectra": 2,
                    "classified": 2,
                    "processing_checked": 2,
                    "processing_failed": 1,
                },
                "stage_quality": [row(0.05), row(0.30)],
            },
            "b.fits": {
                "status": "success",
                "stars_processed": 1,
                "zero_order_saturation_fractions": [0.0],
                "spectrum_facts": {
                    "spectra": 1,
                    "classified": 1,
                    "processing_checked": 1,
                    "processing_failed": 1,
                },
                "stage_quality": [row(0.40)],
            },
        }
        summary = parallel_batch.BatchRunSummary(succeeded=list(results), failed=[], results=results)
        session = _make_session("Target:2026-01-01:0.0:0", list(results))

        batch._attach_spectroscopy_quality_summary(target, summary, [(session, SimpleNamespace())])

        recorded = target.quality.spectroscopy_variation
        rollups = recorded.spectroscopy_metrics.stage_quality_summary
        assert rollups is not None
        assert rollups[0].stage == "processing"
        assert rollups[0].spectrum_count == 3
        assert rollups[0].failed_spectrum_count == 2
        assert rollups[0].metric_medians["classification_rms"] == pytest.approx(0.30)
        gate = recorded.gate(PROCESSING_QUALITY_GATE_NAME)
        assert gate.status is GateStatus.FAILED

    def test_records_the_camera_profile_of_the_frames_that_were_processed(self) -> None:
        """The summary names the camera of the session's frames."""
        frames = [
            FrameRecord(path="a.fits", role="LIGHT", camera="ZWO ASI 533MM Pro", exposure_s=1.0),
            FrameRecord(path="b.fits", role="LIGHT", camera="ZWO ASI 533MM Pro", exposure_s=1.0),
            FrameRecord(path="other.fits", role="LIGHT", camera="Acme Imager 9000", exposure_s=1.0),
        ]
        target = Target(id="CameraProfileTestTarget", frames=frames)
        results = {
            path: {
                "status": "success",
                "stars_processed": 1,
                "zero_order_saturation_fractions": [0.0],
                "spectrum_facts": {"spectra": 1},
            }
            for path in ("a.fits", "b.fits")
        }
        summary = parallel_batch.BatchRunSummary(succeeded=["a.fits", "b.fits"], failed=[], results=results)
        session = _make_session("Target:2026-01-01:0.0:0", ["a.fits", "b.fits"])

        batch._attach_spectroscopy_quality_summary(target, summary, [(session, SimpleNamespace())])

        recorded = target.quality.spectroscopy_variation
        assert recorded.camera_profile is not None
        assert recorded.camera_profile.profile_name == "ZWO ASI533MM Pro"

    def test_flags_a_batch_in_which_no_frame_produced_a_spectrum(self) -> None:
        """Frames that yielded no spectrum no longer read as clean."""
        target = Target(id="NoSpectrumTestTarget")
        summary = parallel_batch.BatchRunSummary(succeeded=["a.fits"], failed=[], results={})
        session = _make_session("Target:2026-01-01:0.0:0", ["a.fits"])

        batch._attach_spectroscopy_quality_summary(target, summary, [(session, SimpleNamespace())])

        recorded = target.quality.spectroscopy_variation
        assert recorded.gate("spectra_extracted").detail == "no star produced a spectrum"

    def test_flags_target_when_zero_order_saturation_significant(self) -> None:
        """Verify significant zero-order saturation flags with a reason."""
        target = Target(id="SaturationFlagTestTarget")

        summary = parallel_batch.BatchRunSummary(
            succeeded=["a.fits"],
            failed=[],
            results={
                "a.fits": {
                    "status": "success",
                    "stars_processed": 1,
                    "dispersion_angles": [10.0],
                    "trail_widths": [],
                    "zero_order_saturation_fractions": [0.9],
                }
            },
        )
        session = _make_session("Target:2026-01-01:800:0", ["a.fits"])
        session_results = [(session, SimpleNamespace())]

        batch._attach_spectroscopy_quality_summary(target, summary, session_results)

        gate = target.quality.spectroscopy_variation.gate("zero_order_saturation")
        assert gate.status.value == "failed"
        assert "zero-order saturated" in gate.detail

    def test_flags_target_when_spectral_classification_uncertain(self) -> None:
        """Verify per-frame classification concerns aggregate and flag."""
        target = Target(id="ClassificationConcernTestTarget")

        summary = parallel_batch.BatchRunSummary(
            succeeded=["a.fits", "b.fits"],
            failed=[],
            results={
                "a.fits": {
                    "status": "success",
                    "stars_processed": 1,
                    "dispersion_angles": [10.0],
                    "trail_widths": [],
                    "zero_order_saturation_fractions": [0.0],
                    "spectral_classification_concerns": [
                        {
                            "star_id": "HD 150579",
                            "reason": "poor_match",
                            "spectral_type": "O5V",
                            "classification_rms": 0.4,
                            "rms_gap_to_next_class": 0.2,
                        }
                    ],
                },
                "b.fits": {
                    "status": "success",
                    "stars_processed": 1,
                    "dispersion_angles": [],
                    "trail_widths": [],
                    "zero_order_saturation_fractions": [0.0],
                    "spectral_classification_concerns": [
                        {
                            "star_id": "HD 150998",
                            "reason": "class_ambiguous",
                            "spectral_type": "K5V",
                            "classification_rms": 0.07,
                            "rms_gap_to_next_class": 0.001,
                        }
                    ],
                },
            },
        )
        session = _make_session("Target:2026-01-01:800:0", ["a.fits", "b.fits"])
        session_results = [(session, SimpleNamespace())]

        batch._attach_spectroscopy_quality_summary(target, summary, session_results)

        metrics = target.quality.spectroscopy_variation.spectroscopy_metrics
        assert metrics.poor_match_classification_count == 1
        assert metrics.ambiguous_classification_count == 1
        classification_gate = target.quality.spectroscopy_variation.gate("spectral_classification")
        assert classification_gate.status.value == "failed"
        assert classification_gate.detail.startswith("spectral classification uncertain for 2 star(s)")

    def test_frames_clipped_counts_failed_paths_per_session(self) -> None:
        """Verify frames_clipped only counts that session's own failures."""
        target = Target(id="ClippedFramesTestTarget")

        summary = parallel_batch.BatchRunSummary(
            succeeded=["a.fits"],
            failed=[("b.fits", "boom")],
            results={
                "a.fits": {
                    "status": "success",
                    "stars_processed": 1,
                    "dispersion_angles": [],
                    "trail_widths": [],
                    "zero_order_saturation_fractions": [],
                }
            },
        )
        session_a = _make_session("Target:session_a", ["a.fits", "b.fits"])
        session_b = _make_session("Target:session_b", ["c.fits"])
        session_results = [(session_a, SimpleNamespace()), (session_b, SimpleNamespace())]

        batch._attach_spectroscopy_quality_summary(target, summary, session_results)

        breakdown_by_session = {
            contribution.session_id: contribution
            for contribution in target.quality.spectroscopy_variation.target_session_breakdown
        }
        assert breakdown_by_session[session_a.id].frames_contributed == 2
        assert breakdown_by_session[session_a.id].frames_clipped == 1
        assert breakdown_by_session[session_b.id].frames_contributed == 1
        assert breakdown_by_session[session_b.id].frames_clipped == 0

    def test_an_empty_run_builds_a_summary_and_says_nothing_was_checked(self) -> None:
        """An empty run builds a summary flagged as having no spectrum."""
        target = Target(id="NoDataTestTarget")

        summary = parallel_batch.BatchRunSummary(succeeded=[], failed=[], results={})

        batch._attach_spectroscopy_quality_summary(target, summary, [])

        assert (
            target.quality.spectroscopy_variation.gate("spectra_extracted").detail
            == "no star produced a spectrum"
        )
        assert (
            target.quality.spectroscopy_variation.gate("zero_order_saturation").status.value == "not_checked"
        )
        assert (
            target.quality.spectroscopy_variation.spectroscopy_metrics.zero_order_saturated_pixel_fraction
            is None
        )
        assert target.quality.spectroscopy_variation.spectroscopy_metrics.median_trail_width_px is None


if __name__ == "__main__":
    pytest.main([__file__, "-v"])


def _make_catalog_star(
    star_id: str,
    ra: float,
    dec: float,
    magnitude: float = 8.0,
    spectral_type: str = "A0V",
    identified: bool = True,
) -> StellarObject:
    """Build a star as the session identification would return it.

    Returns
    -------
    StellarObject
        A star with the given position, brightness and catalog match state.
    """
    star = StellarObject(id=star_id, name=star_id)
    star.right_ascension = ra
    star.declination = dec
    star.magnitude = magnitude
    star.spectral_type = spectral_type
    star.is_catalog_identified = identified
    return star


class TestSelectTemporalTrackingStars:
    """Unit tests for select_temporal_tracking_stars."""

    def test_puts_the_star_nearest_the_target_first_then_bright_verified_stars(self) -> None:
        """Verify the primary star leads, then verified stars by brightness."""
        target_star = _make_catalog_star("* alf Lyr", 279.234, 38.783, magnitude=0.03)
        faint = _make_catalog_star("HD 1", 279.5, 38.9, magnitude=9.0)
        bright = _make_catalog_star("HD 2", 279.4, 38.8, magnitude=6.0)

        chosen = batch.select_temporal_tracking_stars([faint, bright, target_star], 279.234, 38.783)

        assert [star.id for star in chosen] == ["* alf Lyr", "HD 2", "HD 1"]

    def test_never_chooses_position_only_or_unverified_stars(self) -> None:
        """Verify field stubs and unverified stars are left out."""
        target_star = _make_catalog_star("* alf Lyr", 279.234, 38.783)
        field_stub = _make_catalog_star("FIELD_J279.2400+38.7900", 279.24, 38.79, identified=False)
        field_stub_marked = _make_catalog_star("FIELD_J279.3000+38.8000", 279.3, 38.8)
        unknown_type = _make_catalog_star("Gaia DR3 1", 279.3, 38.8, spectral_type="Unknown")
        instrumental_magnitude = _make_catalog_star("Gaia DR3 2", 279.3, 38.8, magnitude=-16.4)

        chosen = batch.select_temporal_tracking_stars(
            [target_star, field_stub, field_stub_marked, unknown_type, instrumental_magnitude],
            279.234,
            38.783,
        )

        assert [star.id for star in chosen] == ["* alf Lyr"]

    def test_caps_the_number_of_stars(self) -> None:
        """Verify no more than the limit are returned from a crowded field."""
        stars = [_make_catalog_star(f"HD {i}", 279.0 + i * 0.01, 38.0, magnitude=5.0 + i) for i in range(40)]

        chosen = batch.select_temporal_tracking_stars(stars, 279.0, 38.0, limit=7)

        assert len(chosen) == 7
        assert chosen[0].id == "HD 0"

    def test_without_a_target_position_only_verified_stars_are_used(self) -> None:
        """Verify no target position means no primary star."""
        stars = [
            _make_catalog_star("HD 2", 10.0, 10.0, magnitude=7.0),
            _make_catalog_star("HD 1", 11.0, 10.0, magnitude=5.0),
        ]

        chosen = batch.select_temporal_tracking_stars(stars, None, None)

        assert [star.id for star in chosen] == ["HD 1", "HD 2"]


class TestFollowOnlyMode:
    """Unit tests for the spectral variation mode (``follow_only``)."""

    def test_worker_skips_a_frame_with_no_session_stars_and_saves_nothing(
        self, tmp_path: Path, isolated_config: AppConfiguration
    ) -> None:
        """Verify a frame is skipped, so the stack's spectra stay."""
        frame_path = tmp_path / "frame.fits"
        _write_frame_fits(frame_path, "2026-01-01T00:00:00")

        result = batch._process_single_spectroscopy_frame_worker_v2(
            str(frame_path), "FollowOnlyTarget", [], None, True
        )

        assert result["status"] == "skipped"
        assert result["error"]
        assert not CatalogAccess(config=isolated_config).get("stellar_catalog", {})

    def test_worker_measures_a_frame_without_saving_its_stars(
        self, tmp_path: Path, isolated_config: AppConfiguration
    ) -> None:
        """Verify spectra are measured but not written to the catalog."""
        frame_path = tmp_path / "frame.fits"
        _write_frame_fits(frame_path, "2026-01-01T00:00:00", with_own_wcs=True)

        result = batch._process_single_spectroscopy_frame_worker_v2(
            str(frame_path), "FollowOnlyTarget2", [_make_seed_star()], None, True
        )

        assert result["status"] == "success"
        assert result["stars_processed"] == 1
        assert not CatalogAccess(config=isolated_config).get("stellar_catalog", {})

    def test_a_session_of_one_frame_is_skipped_with_a_reason_and_the_summary_is_kept_apart(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify short sessions are skipped and the summary is kept."""
        monkeypatch.setenv("ASTROMETRICS_CONFIG_PATH", str(tmp_path / "astrometrics.config.toml"))
        config = AppConfiguration()
        config.update_config({"Image Library": {"path": str(tmp_path)}})

        import datetime as datetime_module

        frame_records = []
        for session_index, (day, frame_count) in enumerate([(1, 2), (5, 1)]):
            for frame_index in range(frame_count):
                moment = datetime_module.datetime(2026, 1, day, 22, 0, 0) + datetime_module.timedelta(
                    minutes=5 * frame_index
                )
                frame_path = tmp_path / f"s{session_index}_f{frame_index}.fits"
                _write_frame_fits(frame_path, moment.isoformat())
                frame_records.append(
                    FrameRecord(path=str(frame_path), role="LIGHT", timestamp=moment.timestamp())
                )

        target = Target(id="FollowOnlyBatchTarget", frames=frame_records)

        from astrometricslib.pipelines.shared import session_identification

        identify_calls = []

        def _fake_identify(reference_image: object, *_args: object, **_kw: object) -> object:
            identify_calls.append(reference_image.path)
            return session_identification.SessionIdentificationResult(
                wcs=None,
                stellar_objects=[],
                reused_existing_header_wcs=False,
                solve_attempted=True,
                plate_solve_succeeded=False,
                simbad_matched_count=0,
                sources_detected=0,
            )

        monkeypatch.setattr(session_identification, "identify_session_stars", _fake_identify)

        def _fake_run_parallel_batch(
            item_ids: list[str],
            worker_function: object,
            worker_arguments: tuple = (),
            **_kw: object,
        ) -> parallel_batch.BatchRunSummary:
            """Check the workers run in follow-only mode, and pass every frame.

            Returns
            -------
            summary : `BatchRunSummary`
                Every frame succeeded.
            """
            # The arguments are the target, the stars, the sky map,
            # follow_only and the camera.
            assert worker_arguments[3] is True
            summary = parallel_batch.BatchRunSummary()
            for item_id in item_ids:
                summary.succeeded.append(item_id)
                summary.results[item_id] = {"status": "success", "stars_processed": 1}
            return summary

        monkeypatch.setattr(parallel_batch, "run_parallel_batch", _fake_run_parallel_batch)

        summary, session_results = batch.process_spectroscopy_frames_by_session(
            config, target, frame_records, follow_only=True
        )

        assert len(identify_calls) == 1
        assert len(session_results) == 1
        assert [path for path, _reason in summary.skipped] == [str(tmp_path / "s1_f0.fits")]
        assert "fewer than 2 frames" in summary.skipped[0][1]
        assert target.quality.spectroscopy_variation is not None
        assert target.quality.spectroscopy_variation.upstream_quality_summary_reference == "raw_frames"


class TestSelectBrightestStars:
    """Unit tests for select_brightest_stars and the named/unnamed split."""

    def _star(self, star_id: str, flux: float, named: bool = True) -> StellarObject:
        """Build a star with a sky position and a detection flux.

        Returns
        -------
        star : `StellarObject`
            The star.
        """
        star = _make_seed_star(star_id=star_id, name=star_id)
        star.is_catalog_identified = named
        star.flux = flux
        return star

    def test_picks_the_brightest_whether_or_not_they_are_named(self) -> None:
        """Verify position-named stars are chosen and the order is by flux."""
        stars = [
            self._star("A", 10.0),
            self._star("FIELD_J1.0+2.0", 500.0, named=False),
            self._star("C", 100.0),
        ]

        chosen = batch.select_brightest_stars(stars, limit=2)

        assert [star.id for star in chosen] == ["FIELD_J1.0+2.0", "C"]
        assert batch._is_named(chosen[1]) and not batch._is_named(chosen[0])

    def test_caps_the_count_and_skips_stars_with_no_position(self) -> None:
        """Verify position-named stars are chosen, ordered by flux."""
        stars = [self._star(f"S{index}", float(index)) for index in range(15)]
        no_position = self._star("NoPos", 1e9)
        no_position.right_ascension = None

        chosen = batch.select_brightest_stars([*stars, no_position])

        assert len(chosen) == batch.MAXIMUM_TRACKED_STARS_PER_FRAME
        assert "NoPos" not in [star.id for star in chosen]
