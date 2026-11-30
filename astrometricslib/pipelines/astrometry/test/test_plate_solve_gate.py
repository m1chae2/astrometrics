"""Tests that astrometry records its plate-solve check as a gate.

A solved image passes; an image with no solution fails and flags the run.
Both are on record, so a reader can tell "solved" from "never looked".
"""

from types import SimpleNamespace
from typing import Any

import pytest

from astrometricslib.models.quality.gate_result import GateStatus
from astrometricslib.models.quality.quality_summary import AstrometryQualitySummary
from astrometricslib.models.target import Target
from astrometricslib.pipelines.astrometry import runner
from astrometricslib.pipelines.astrometry.processing import gaia_tile_queries
from astrometricslib.pipelines.pipeline_base import PipelineRequest, Result


def validate_with_options(
    monkeypatch: pytest.MonkeyPatch,
    options: dict[str, Any],
    wcs: Any,
    **context_fields: Any,
) -> AstrometryQualitySummary:
    """Run `validate_output` on a canned context, with request options.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Used to stub the driver statistics the summary reads.
    options : `dict`
        The request options, such as ``job_id`` and ``measured_at``.
    wcs : `Any`
        The solved coordinate system, or `None` for an unsolved image.
    **context_fields
        Context fields to replace, such as the fit residual.

    Returns
    -------
    summary : `AstrometryQualitySummary`
        The summary `validate_output` built.
    """
    monkeypatch.setattr(gaia_tile_queries, "get_gaia_query_statistics", lambda: {})
    context = SimpleNamespace(
        stellar_objects=[],
        sources_detected=5,
        solve_attempted=True,
        catalog_match_separation_rms_arcsec=None,
        plate_solve_fit_residual_rms_arcsec=None,
        plate_solve_matched_star_count=None,
        gaia_match=None,
        astrometry_flags=[],
        gaia_tiles_count=0,
        gaia_tiles_missing_count=0,
        extended_detections_dropped_count=0,
        point_source_warnings=[],
        wcs=wcs,
        wcs_is_header_fallback=False,
        image=SimpleNamespace(header={}),
    )
    for name, value in context_fields.items():
        setattr(context, name, value)
    breakdown = SimpleNamespace(catalog_matched=0, position_only=0, unresolved=0)
    gaia = {"attempted": 0, "failed": 0, "circuit_breaker_tripped": False}
    result = Result(
        context=context,
        stellar_objects=[],
        payload={
            "star_id_breakdown": breakdown,
            "simbad_matched_count": 0,
            "gaia_statistics": gaia,
            "plate_solve_attempts": 1,
            "target_center_deg": (None, None),
        },
    )
    request = PipelineRequest(
        target=Target(id="Test Target"), catalog_access=None, path="stack.fits", options=options
    )
    return runner.AstrometryPipelineAdapter().validate_output(request, result)


def _validate(monkeypatch: pytest.MonkeyPatch, wcs: Any, **context_fields: Any) -> AstrometryQualitySummary:
    """Run `validate_output` on a canned context with no request options.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Used to stub the driver statistics the summary reads.
    wcs : `Any`
        The solved coordinate system, or `None` for an unsolved image.
    **context_fields
        Context fields to replace.

    Returns
    -------
    summary : `AstrometryQualitySummary`
        The summary `validate_output` built.
    """
    return validate_with_options(monkeypatch, {}, wcs, **context_fields)


def test_an_unsolved_image_fails_the_gate_with_the_old_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    """No solution gives a failed gate that carries the old reason."""
    summary = _validate(monkeypatch, wcs=None)

    assert summary.gate(runner.PLATE_SOLVE_GATE_NAME).status is GateStatus.FAILED
    assert summary.gate(runner.PLATE_SOLVE_GATE_NAME).detail == "plate solve failed"


def test_a_solved_image_passes_the_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """A solution gives a passed gate that is on record."""
    summary = _validate(monkeypatch, wcs=object())

    assert summary.gate(runner.PLATE_SOLVE_GATE_NAME).status is GateStatus.PASSED
    assert summary.gate(runner.PLATE_SOLVE_GATE_NAME).detail != "plate solve failed"


def _validate_with_measured_scale(
    monkeypatch: pytest.MonkeyPatch, **context_fields: Any
) -> AstrometryQualitySummary:
    """Run `validate_output` with a plate scale and star width on record.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Used to stub the measurements.
    **context_fields
        Context fields to replace, such as the fit residual.

    Returns
    -------
    summary : `AstrometryQualitySummary`
        The summary `validate_output` built.
    """
    monkeypatch.setattr(runner, "_plate_scale_arcsec_per_pixel", lambda wcs: 1.9)
    monkeypatch.setattr(runner, "_measure_star_fwhm_px", lambda image, target=None: 3.0)
    return _validate(monkeypatch, wcs=object(), **context_fields)


def test_the_summary_records_the_fit_residual_beside_the_catalog_separation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The fit residual, star count and catalog proxy are separate."""
    summary = _validate_with_measured_scale(
        monkeypatch,
        plate_solve_fit_residual_rms_arcsec=0.6,
        plate_solve_matched_star_count=37,
        catalog_match_separation_rms_arcsec=4.2,
    )

    metrics = summary.astrometry_metrics
    assert metrics.plate_solve_fit_residual_rms_arcsec == pytest.approx(0.6)
    assert metrics.plate_solve_matched_star_count == 37
    assert metrics.catalog_match_separation_rms_arcsec == pytest.approx(4.2)
    gate = summary.gate("astrometric_residual")
    assert gate.status is GateStatus.PASSED
    assert "plate-solve fit residual" in gate.detail


def test_the_summary_gate_falls_back_to_the_catalog_separation_and_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With no driver fit residual, the gate names the proxy it judged."""
    summary = _validate_with_measured_scale(monkeypatch, catalog_match_separation_rms_arcsec=1.2)

    gate = summary.gate("astrometric_residual")
    assert summary.astrometry_metrics.plate_solve_fit_residual_rms_arcsec is None
    assert gate.status is GateStatus.PASSED
    assert "catalog match separation" in gate.detail
    assert "reported no fit residual" in gate.detail
