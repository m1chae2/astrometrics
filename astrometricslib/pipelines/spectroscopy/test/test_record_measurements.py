"""Tests that the spectroscopy pipeline stores its quality as measurements.

The pipeline declares its job checks in `metrics.py` and emits them in
`post_processing/record_quality.py`. These tests check that the record step
emits each declared check exactly once, that gates keep their outcome and
limit, and that the runner writes one row per check into a temporary quality
store.
"""

from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from astrometricslib._internal.drivers.quality_store import QualityStore
from astrometricslib.models.quality.gate_result import GateStatus, failed_gate
from astrometricslib.models.quality.limit import LimitTier
from astrometricslib.models.quality.measurement import MeasurementOrigin, MeasurementStatus, SubjectLevel
from astrometricslib.models.quality.quality_summary import SpectroscopyPipelineQualityMetrics
from astrometricslib.models.target import Target
from astrometricslib.pipelines.pipeline_base import PipelineRequest, Result
from astrometricslib.pipelines.shared.quality.pipeline_measurements import PipelineRunContext
from astrometricslib.pipelines.spectroscopy import runner
from astrometricslib.pipelines.spectroscopy.metrics import (
    SPECTROSCOPY_CHECKS,
    SPECTROSCOPY_GATE_CATALOG_AGREEMENT,
    SPECTROSCOPY_GATE_SPECTRA_EXTRACTED,
    SPECTROSCOPY_GATE_WAVELENGTH_SCALE,
)
from astrometricslib.pipelines.spectroscopy.post_processing import record_quality as rg
from astrometricslib.pipelines.spectroscopy.test.conformance_fixture import (
    MEASURED_AT,
    healthy_gates,
    healthy_summary_metrics,
    run_context,
)
from astrometricslib.pipelines.spectroscopy.test.post_processing.test_record_quality import make_star


def _declared_names() -> set[str]:
    """Give the names of every check the pipeline declares.

    Returns
    -------
    names : `set` [`str`]
        The declared check names, less the notices, whose rows are
        stored only when the condition occurs (see `test_notices.py`).
    """
    return {spec.name for spec in SPECTROSCOPY_CHECKS if ".notice_" not in spec.name}


def test_a_healthy_run_emits_one_row_per_declared_check() -> None:
    """Every declared check is emitted once, about the run, as measured."""
    measurements = rg.spectroscopy_run_measurements(healthy_summary_metrics(), healthy_gates(), run_context())

    names = [m.metric for m in measurements]
    assert len(names) == len(set(names))
    assert set(names) == _declared_names()
    assert all(m.subject.level is SubjectLevel.RUN for m in measurements)
    assert all(m.origin is MeasurementOrigin.MEASURED and m.run_id == "job-1" for m in measurements)
    assert all(m.pipeline_version == "1.11.0" and m.measured_at == MEASURED_AT for m in measurements)
    assert all(m.status is MeasurementStatus.MEASURED for m in measurements)


def test_every_gate_is_declared_as_a_check() -> None:
    """Each gate of a run has its check."""
    assert {
        f"spectroscopy.gate_{name}"
        for name in (
            rg.SPECTRA_GATE_NAME,
            rg.ZERO_ORDER_GATE_NAME,
            rg.CLASSIFICATION_GATE_NAME,
            rg.CATALOG_GATE_NAME,
            rg.FEATURE_GATE_NAME,
            rg.RESOLUTION_GATE_NAME,
            rg.PROCESSING_QUALITY_GATE_NAME,
            "wavelength_scale",
            "gaia_xp_agreement",
        )
    } <= _declared_names()


def test_a_run_with_no_gates_and_nothing_to_report_stores_no_row() -> None:
    """A number that was not made is never stored as a default."""
    assert rg.spectroscopy_run_measurements(SpectroscopyPipelineQualityMetrics(), [], run_context()) == []


def test_gates_keep_their_outcome_value_and_limit() -> None:
    """A passed, a failed and an unchecked gate each read back correctly."""
    gates = healthy_gates()
    disagreeing = failed_gate(rg.CATALOG_GATE_NAME, "2 of 4 disagree", 2.0, 0.0, "within 20 subtype steps")
    gates = [disagreeing if gate.name == rg.CATALOG_GATE_NAME else gate for gate in gates]
    gates = [gate for gate in gates if gate.name != "wavelength_scale"] + [rg.wavelength_scale_gate(None)]
    by_metric = {
        m.metric: m for m in rg.spectroscopy_run_measurements(healthy_summary_metrics(), gates, run_context())
    }

    catalog = by_metric[SPECTROSCOPY_GATE_CATALOG_AGREEMENT]
    assert catalog.check_outcome is GateStatus.FAILED
    assert catalog.value == pytest.approx(2.0)
    assert catalog.check_limit is not None
    assert catalog.check_limit.value == pytest.approx(0.0)
    assert catalog.check_limit.tier is not LimitTier.VALIDATED_DATASET
    spectra = by_metric[SPECTROSCOPY_GATE_SPECTRA_EXTRACTED]
    assert spectra.check_outcome is GateStatus.PASSED
    assert spectra.value == pytest.approx(4.0)
    scale = by_metric[SPECTROSCOPY_GATE_WAVELENGTH_SCALE]
    assert scale.check_outcome is GateStatus.NOT_CHECKED
    assert scale.status is MeasurementStatus.NOT_MEASURED
    assert scale.value is None
    assert "at least" in scale.reason


def test_no_gate_limit_claims_a_validated_data_set() -> None:
    """Every limit here is a design estimate, so none may be validated."""
    measurements = rg.spectroscopy_run_measurements(healthy_summary_metrics(), healthy_gates(), run_context())
    limits = [m.check_limit for m in measurements if m.check_limit is not None]

    assert len(limits) == 9
    assert all(limit.tier is not LimitTier.VALIDATED_DATASET for limit in limits)


def _use_temporary_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> QualityStore:
    """Point the quality store at a temporary library.

    Returns
    -------
    store : `QualityStore`
        The store on the temporary library's database.
    """
    from astrometricslib.foundation.config import get_configuration

    monkeypatch.setattr(get_configuration(), "get_library_path", lambda: tmp_path)
    return QualityStore(str(tmp_path / "astrometrics.db"))


def test_the_single_image_runner_writes_one_row_per_check_and_a_repeat_writes_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """validate_output stores the run once; storing again adds nothing."""
    from types import SimpleNamespace

    from astrometricslib.pipelines.shared.star_recording import StarIdentificationBreakdown

    store = _use_temporary_store(tmp_path, monkeypatch)
    spectroscopy = SimpleNamespace(
        last_run_records=[make_star(), make_star("K0V")],
        last_run_zero_order_saturation_fractions=[0.0],
        last_run_skipped_no_trail_count=0,
        last_run_skipped_unidentified_count=0,
        last_run_below_feature_limit_count=0,
        last_run_gaia_xp_download_failed_count=0,
        last_run_reddening_lookup_failed_count=0,
        last_run_a_star_drift_reason=None,
        last_run_equipment_rejection_reasons=[],
        config=SimpleNamespace(camera=SimpleNamespace(name="ZWO ASI 533MM Pro")),
    )
    result = Result(
        stellar_objects=[],
        payload={
            "star_id_breakdown": StarIdentificationBreakdown(
                catalog_matched=2, position_only=0, unresolved=0
            ),
            "spectroscopy": spectroscopy,
            "flagged_spectral_classifications": [],
        },
    )
    target = Target(id="Row Target")
    request = PipelineRequest(
        target=target, catalog_access=None, options={"job_id": "job-7", "measured_at": MEASURED_AT}
    )

    summary = runner.SpectroscopyPipelineAdapter().validate_output(request, result)
    rows = [row for row in store.query(target_id=target.id, latest_only=False) if row.run_id == "job-7"]

    assert {row.metric for row in rows} == _declared_names()
    assert len(rows) == len(_declared_names())
    context = PipelineRunContext(target.id, "spectroscopy", "1.11.0", "job-7", "job-7", MEASURED_AT)
    again = rg.record_spectroscopy_quality(summary.spectroscopy_metrics, list(summary.gates), context)
    assert again == 0


def test_a_run_without_a_time_stores_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With no measured_at the runner stores no rows."""
    from types import SimpleNamespace

    from astrometricslib.pipelines.shared.star_recording import StarIdentificationBreakdown

    store = _use_temporary_store(tmp_path, monkeypatch)
    spectroscopy = SimpleNamespace(
        last_run_records=[make_star()],
        last_run_zero_order_saturation_fractions=[],
        last_run_skipped_no_trail_count=0,
        last_run_skipped_unidentified_count=0,
        last_run_below_feature_limit_count=0,
        last_run_gaia_xp_download_failed_count=0,
        last_run_reddening_lookup_failed_count=0,
        last_run_a_star_drift_reason=None,
        last_run_equipment_rejection_reasons=[],
        config=SimpleNamespace(camera=SimpleNamespace(name="ZWO ASI 533MM Pro")),
    )
    result = Result(
        stellar_objects=[],
        payload={
            "star_id_breakdown": StarIdentificationBreakdown(
                catalog_matched=1, position_only=0, unresolved=0
            ),
            "spectroscopy": spectroscopy,
            "flagged_spectral_classifications": [],
        },
    )
    target = Target(id="Timeless Target")
    request = PipelineRequest(target=target, catalog_access=None, options={})

    summary = runner.SpectroscopyPipelineAdapter().validate_output(request, result)

    assert summary.gates
    assert store.query(target_id=target.id, latest_only=False) == []


def test_a_storage_failure_does_not_fail_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    """A broken store is logged and the summary is still returned."""
    from types import SimpleNamespace

    from astrometricslib.foundation.errors import StorageError
    from astrometricslib.pipelines.shared.star_recording import StarIdentificationBreakdown

    _use_temporary_store(tmp_path, monkeypatch)
    mocker.patch(
        "astrometricslib.pipelines.shared.quality.pipeline_measurements.record_measurements",
        side_effect=StorageError("disk full"),
    )
    spectroscopy = SimpleNamespace(
        last_run_records=[make_star()],
        last_run_zero_order_saturation_fractions=[],
        last_run_skipped_no_trail_count=0,
        last_run_skipped_unidentified_count=0,
        last_run_below_feature_limit_count=0,
        last_run_gaia_xp_download_failed_count=0,
        last_run_reddening_lookup_failed_count=0,
        last_run_a_star_drift_reason=None,
        last_run_equipment_rejection_reasons=[],
        config=SimpleNamespace(camera=SimpleNamespace(name="ZWO ASI 533MM Pro")),
    )
    result = Result(
        stellar_objects=[],
        payload={
            "star_id_breakdown": StarIdentificationBreakdown(
                catalog_matched=1, position_only=0, unresolved=0
            ),
            "spectroscopy": spectroscopy,
            "flagged_spectral_classifications": [],
        },
    )
    request = PipelineRequest(
        target=Target(id="Broken Store"), catalog_access=None, options={"measured_at": MEASURED_AT}
    )

    summary = runner.SpectroscopyPipelineAdapter().validate_output(request, result)

    assert summary.gates


def test_spectra_below_the_feature_limit_are_stored_as_a_notice() -> None:
    """Too-faint spectra give a failed notice, only when there are some."""
    metrics = healthy_summary_metrics().model_copy(update={"below_feature_limit_star_count": 3})

    stored = rg.spectroscopy_run_measurements(metrics, healthy_gates(), run_context())
    quiet = rg.spectroscopy_run_measurements(healthy_summary_metrics(), healthy_gates(), run_context())

    notices = [m for m in stored if m.metric == "spectroscopy.notice_stars_below_feature_limit"]
    assert len(notices) == 1
    assert notices[0].value == pytest.approx(3.0)
    assert notices[0].check_outcome is GateStatus.FAILED
    assert not [m for m in quiet if ".notice_" in m.metric]


def test_failed_gaia_xp_downloads_are_stored_as_a_notice() -> None:
    """Failed Gaia downloads give a failed notice, only when there are some."""
    metrics = healthy_summary_metrics().model_copy(update={"gaia_xp_download_failed_star_count": 5})

    stored = rg.spectroscopy_run_measurements(metrics, healthy_gates(), run_context())
    quiet = rg.spectroscopy_run_measurements(healthy_summary_metrics(), healthy_gates(), run_context())

    notices = [m for m in stored if m.metric == "spectroscopy.notice_gaia_xp_download_failed"]
    assert len(notices) == 1
    assert notices[0].value == pytest.approx(5.0)
    assert notices[0].check_outcome is GateStatus.FAILED
    assert not [m for m in quiet if ".notice_" in m.metric]


def test_failed_reddening_lookups_are_stored_as_a_notice() -> None:
    """Failed reddening lookups give a failed notice, if there are any."""
    metrics = healthy_summary_metrics().model_copy(update={"reddening_lookup_failed_star_count": 4})

    stored = rg.spectroscopy_run_measurements(metrics, healthy_gates(), run_context())
    quiet = rg.spectroscopy_run_measurements(healthy_summary_metrics(), healthy_gates(), run_context())

    notices = [m for m in stored if m.metric == "spectroscopy.notice_reddening_lookup_failed"]
    assert len(notices) == 1
    assert notices[0].value == pytest.approx(4.0)
    assert notices[0].check_outcome is GateStatus.FAILED
    assert not [m for m in quiet if ".notice_" in m.metric]


def test_equipment_drift_is_stored_as_a_notice_with_its_plain_sentence() -> None:
    """A drift of the A stars gives a failed notice with its sentence."""
    sentence = "Several A-type stars now look tilted the same way, so the correction may be out of date."
    metrics = healthy_summary_metrics().model_copy(update={"equipment_a_star_drift_reason": sentence})

    stored = rg.spectroscopy_run_measurements(metrics, healthy_gates(), run_context())
    quiet = rg.spectroscopy_run_measurements(healthy_summary_metrics(), healthy_gates(), run_context())

    notices = [m for m in stored if m.metric == "spectroscopy.notice_equipment_correction_drift"]
    assert len(notices) == 1
    assert notices[0].check_outcome is GateStatus.FAILED
    assert sentence in str(notices[0].reason)
    assert not [m for m in quiet if ".notice_" in m.metric]


def test_a_refused_equipment_rebuild_is_stored_as_a_notice_counting_the_refusals() -> None:
    """Each refused correction or set of limits is counted and told."""
    reasons = [
        "The correction fit worse, so the earlier one stays.",
        "The limits were thin, so the old stay.",
    ]
    metrics = healthy_summary_metrics().model_copy(update={"equipment_rejection_reasons": reasons})

    stored = rg.spectroscopy_run_measurements(metrics, healthy_gates(), run_context())

    notices = [m for m in stored if m.metric == "spectroscopy.notice_equipment_rebuild_rejected"]
    assert len(notices) == 1
    assert notices[0].value == pytest.approx(2.0)
    assert all(reason in str(notices[0].reason) for reason in reasons)
