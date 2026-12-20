"""Red-team tests for the spectroscopy run gates.

Each gate has to fail on a run that is truly bad, pass on a good one, and
read "not checked" when it could not look. The last tests run the real
`validate_output`, which carries the gates into a saved summary.
"""

from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from astrometricslib.models.quality.gate_result import GateResult, GateStatus
from astrometricslib.models.quality.spectroscopy_quality import StageQualityCheckpoint, metric
from astrometricslib.models.target import Target
from astrometricslib.models.wavelength_scale import WavelengthScaleSummary
from astrometricslib.pipelines.pipeline_base import PipelineRequest, Result
from astrometricslib.pipelines.shared.quality.saturation import DEFAULT_SATURATION_FLAG_THRESHOLD
from astrometricslib.pipelines.shared.star_recording import StarIdentificationBreakdown
from astrometricslib.pipelines.spectroscopy import runner
from astrometricslib.pipelines.spectroscopy.post_processing import record_quality as rg
from astrometricslib.pipelines.spectroscopy.post_processing.spectrum_record import SpectrumRunRecord
from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import analyze_spectrum
from astrometricslib.pipelines.spectroscopy.processing.spectrum_signal import (
    MINIMUM_FEATURE_ANALYSIS_VALID_FRACTION,
)


def make_star(
    spectral_type: str = "G2V",
    agrees: bool | None = True,
    methods: tuple[str, ...] = ("control_calibrated",),
    resolution: float | None = 12.0,
    processing_failed: bool = False,
    inconclusive_features: int = 0,
) -> SpectrumRunRecord:
    """Build a stand-in run record with the spectrum fields the gates read.

    Parameters
    ----------
    spectral_type : `str`, optional
        The star's measured spectral type.
    agrees : `bool`, optional
        Whether the type is within the catalog limit of the catalog type,
        or `None` for a star with no catalog type.
    methods : `tuple` [`str`], optional
        The p-value method of each tested feature.
    resolution : `float`, optional
        The measured resolution element, or `None`.
    processing_failed : `bool`, optional
        Whether the star's processing checkpoint has a failed metric.
    inconclusive_features : `int`, optional
        How many named features have no verdict (not measurable: too few
        control positions, so no p-value).

    Returns
    -------
    record : `SpectrumRunRecord`
        A record that carries those fields.
    """
    # The catalog type is the same as the measured one when they agree, and
    # three classes away when they do not.
    catalog_type = None if agrees is None else (spectral_type if agrees else "B0V")
    return SpectrumRunRecord(
        star_id="S",
        catalog_spectral_type=catalog_type,
        self_determined_spectral_type=spectral_type,
        probable_spectral_features=[{"p_value_method": method} for method in methods]
        + [
            {"verdict": "not_measurable", "flags": ["too_few_controls"]} for _ in range(inconclusive_features)
        ],
        resolution_element_angstrom=resolution,
        stage_quality=[
            StageQualityCheckpoint(
                stage="processing",
                metrics=[metric("classification_rms", 0.3 if processing_failed else 0.05, "", 0.15, False)],
            )
        ],
    )


def run_gates(
    stars: list[Any],
    zero_order: list[float] | None = None,
    concerns: list[dict] | None = None,
    wavelength_scale: WavelengthScaleSummary | None = None,
) -> dict:
    """Build the gates for a set of stand-in stars.

    Parameters
    ----------
    stars : `list`
        The stand-in stars.
    zero_order : `list` [`float`], optional
        The saturated share of each star's zero-order image.
    concerns : `list` [`dict`], optional
        The classification concerns.
    wavelength_scale : `WavelengthScaleSummary`, optional
        The run's wavelength-scale summary.

    Returns
    -------
    gates : `dict` [`str`, `GateResult`]
        The gates keyed by name.
    """
    gates = rg.spectroscopy_run_gates(
        rg.spectrum_facts(stars), zero_order or [], concerns or [], wavelength_scale
    )
    return {gate.name: gate for gate in gates}


def test_a_healthy_run_passes_every_gate() -> None:
    """Good spectra give eight passes and no failure."""
    steady_scale = WavelengthScaleSummary(
        spectrum_count=3,
        applied_count=3,
        rms_before_correction_angstrom=6.0,
        rms_after_correction_angstrom=1.5,
    )
    gates = run_gates([make_star(), make_star("K0V")], zero_order=[0.0, 0.0], wavelength_scale=steady_scale)

    assert len(gates) == 8
    assert {gate.status for gate in gates.values()} == {GateStatus.PASSED}


def test_spectra_gate_goes_red_when_no_star_produced_a_spectrum() -> None:
    """An empty run fails; it must not read as clean."""
    gates = run_gates([])

    assert gates[rg.SPECTRA_GATE_NAME].status is GateStatus.FAILED
    assert gates[rg.SPECTRA_GATE_NAME].detail == "no star produced a spectrum"


def test_zero_order_gate_goes_red_when_the_zero_order_is_saturated() -> None:
    """One percent saturated fails; none passes; unmeasured is not checked."""
    failed = run_gates([make_star()], zero_order=[0.01])[rg.ZERO_ORDER_GATE_NAME]
    assert failed.status is GateStatus.FAILED
    assert failed.limit == pytest.approx(DEFAULT_SATURATION_FLAG_THRESHOLD.default)

    assert run_gates([make_star()], zero_order=[0.0])[rg.ZERO_ORDER_GATE_NAME].status is GateStatus.PASSED
    assert run_gates([make_star()], zero_order=[])[rg.ZERO_ORDER_GATE_NAME].status is GateStatus.NOT_CHECKED


def test_classification_gate_goes_red_for_shaky_types_and_is_unchecked_without_any() -> None:
    """A concern fails; no classified star is not checked."""
    concern = {"star_id": "A", "reason": "poor_match"}
    failed = run_gates([make_star()], concerns=[concern])[rg.CLASSIFICATION_GATE_NAME]
    assert failed.status is GateStatus.FAILED
    assert failed.detail.startswith("spectral classification uncertain for 1 star(s)")

    unchecked = run_gates([make_star("Unknown"), make_star("")])[rg.CLASSIFICATION_GATE_NAME]
    assert unchecked.status is GateStatus.NOT_CHECKED


def test_classification_gate_fails_for_each_reason_the_limits_define() -> None:
    """A poor match or class tie fails the gate; a subtype-only tie does not.

    The stars go through `build_spectral_classification_concerns`, so the
    gate reads the same limits (`FIT_RMS_FLOOR`, `POOR_FIT_FACTOR` and
    `AMBIGUOUS_RMS_GAP`) as the star's own fields. A subtype-only tie is
    reported in the gate's detail but leaves it passed, and a clear match
    passes too.
    """
    from astrometricslib.models.stellar_source import AMBIGUOUS_RMS_GAP, poor_fit_limit
    from astrometricslib.pipelines.spectroscopy.post_processing.assess_output_quality import (
        build_spectral_classification_concerns,
    )

    def star(best: float, second: float, second_type: str = "M0V") -> SpectrumRunRecord:
        """Build a classified K5V record with the given best and second RMS.

        Returns
        -------
        record : `SpectrumRunRecord`
            The record.
        """
        return SpectrumRunRecord(
            star_id="S",
            self_determined_spectral_type="K5V",
            self_determined_spectral_type_rms=best,
            self_determined_spectral_type_candidates=[
                {"spectral_type": "K5V", "rms": best},
                {"spectral_type": second_type, "rms": second},
            ],
            stage_quality=[
                StageQualityCheckpoint(
                    stage="processing",
                    metrics=[metric("classification_rms", best, "relative RMS", poor_fit_limit(0.01), False)],
                )
            ],
        )

    poor_star = star((poor_fit_limit(0.01) or 0.0) + 0.05, 0.5)
    class_tie = star(0.05, 0.05 + AMBIGUOUS_RMS_GAP.default / 2)
    subtype_tie = star(0.05, 0.05 + AMBIGUOUS_RMS_GAP.default / 2, second_type="K7V")
    clear = star(0.05, 0.05 + 2 * AMBIGUOUS_RMS_GAP.default)

    for failing in (poor_star, class_tie):
        concerns = build_spectral_classification_concerns([failing])
        gate = run_gates([failing], concerns=concerns)[rg.CLASSIFICATION_GATE_NAME]
        assert gate.status is GateStatus.FAILED
    for passing in (subtype_tie, clear):
        concerns = build_spectral_classification_concerns([passing])
        assert concerns == []
        gate = run_gates([passing], concerns=concerns)[rg.CLASSIFICATION_GATE_NAME]
        assert gate.status is GateStatus.PASSED
    subtype_gate = run_gates([subtype_tie])[rg.CLASSIFICATION_GATE_NAME]
    assert "1 of 1 classifications ambiguous at subtype level" in subtype_gate.detail
    clear_gate = run_gates([clear])[rg.CLASSIFICATION_GATE_NAME]
    assert "0 of 1 classifications ambiguous at subtype level" in clear_gate.detail


def test_catalog_gate_goes_red_on_disagreement_and_is_unchecked_without_a_catalog_type() -> None:
    """A disagreeing star fails; stars with no catalog type are not checked."""
    failed = run_gates([make_star(agrees=True), make_star(agrees=False)])[rg.CATALOG_GATE_NAME]
    assert failed.status is GateStatus.FAILED
    assert "1 of 2" in failed.detail

    unchecked = run_gates([make_star(agrees=None)])[rg.CATALOG_GATE_NAME]
    assert unchecked.status is GateStatus.NOT_CHECKED


def test_feature_gate_warns_when_a_named_feature_has_no_verdict() -> None:
    """One inconclusive feature fails the gate; none tested is unchecked."""
    failed = run_gates([make_star(inconclusive_features=1), make_star()])[rg.FEATURE_GATE_NAME]
    assert failed.status is GateStatus.FAILED
    assert failed.measured_value == pytest.approx(1.0)
    assert "no verdict" in failed.detail
    assert "Gaussian" not in failed.detail

    only_inconclusive = run_gates([make_star(methods=(), inconclusive_features=2)])[rg.FEATURE_GATE_NAME]
    assert only_inconclusive.status is GateStatus.FAILED

    unchecked = run_gates([make_star(methods=())])[rg.FEATURE_GATE_NAME]
    assert unchecked.status is GateStatus.NOT_CHECKED


def test_a_not_measurable_feature_with_a_p_value_is_not_a_feature_without_a_verdict() -> None:
    """A noise-limited detection was still tested, so it has a p-value."""
    star = make_star(methods=())
    star.probable_spectral_features = [
        {"verdict": "not_measurable", "p_value": 0.003, "p_value_method": "control_windows"}
    ]

    facts = rg.spectrum_facts([star])

    assert facts["feature_stars_tested"] == 1
    assert facts["feature_stars_inconclusive"] == 0


def test_a_row_stored_before_the_not_measurable_verdict_still_counts() -> None:
    """An old "inconclusive" feature with a reason has no verdict."""
    star = make_star(methods=())
    star.probable_spectral_features = [{"verdict": "inconclusive", "reason": "too few control positions"}]

    assert rg.spectrum_facts([star])["feature_stars_inconclusive"] == 1


def test_spectrum_facts_counts_stars_with_an_inconclusive_feature_once() -> None:
    """Two inconclusive features on one star count that star once."""
    facts = rg.spectrum_facts([make_star(inconclusive_features=2), make_star()])

    assert facts["feature_stars_tested"] == 2
    assert facts["feature_stars_inconclusive"] == 1


def test_a_thin_spectrum_skipped_for_feature_tests_does_not_turn_the_feature_gate_red() -> None:
    """A skipped star has no tested features, so the gate does not count it."""
    healthy = make_star()
    wavelengths = np.arange(3800.0, 8000.0, 11.0)
    intensity = 1e-3 * (1.0 + np.random.default_rng(2).normal(0.0, 0.05, wavelengths.size))
    thin_share = MINIMUM_FEATURE_ANALYSIS_VALID_FRACTION.default / 2.0
    analysis = analyze_spectrum(wavelengths, intensity, None, valid_fraction=thin_share)
    skipped = make_star(methods=tuple(feature["p_value_method"] for feature in analysis.features))
    assert analysis.features == []

    alongside = run_gates([healthy, skipped])[rg.FEATURE_GATE_NAME]
    alone = run_gates([skipped])[rg.FEATURE_GATE_NAME]

    assert alongside.status is GateStatus.PASSED
    assert alone.status is GateStatus.NOT_CHECKED


def test_resolution_gate_is_not_checked_when_it_was_assumed_for_every_spectrum() -> None:
    """An assumed resolution is on record as not measured, not as a pass."""
    gate = run_gates([make_star(resolution=None), make_star(resolution=None)])[rg.RESOLUTION_GATE_NAME]

    assert gate.status is GateStatus.NOT_CHECKED


def test_resolution_gate_names_how_many_spectra_were_measured() -> None:
    """A partly measured run passes and says how many."""
    gate = run_gates([make_star(resolution=10.0), make_star(resolution=None)])[rg.RESOLUTION_GATE_NAME]

    assert gate.status is GateStatus.PASSED
    assert "1 of 2" in gate.detail


def test_each_finished_spectrum_is_counted_once() -> None:
    """Each finished spectrum adds one to the count."""
    facts = rg.spectrum_facts([make_star()])

    assert facts["spectra"] == 1


def test_the_real_validate_output_records_the_gates() -> None:
    """The runner puts the gates on the summary and flags what failed."""
    stars = [make_star(agrees=False)]
    spectroscopy = SimpleNamespace(
        last_run_records=stars,
        last_run_zero_order_saturation_fractions=[0.02],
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
    request = PipelineRequest(target=Target(id="Test Target"), catalog_access=None)

    summary = runner.SpectroscopyPipelineAdapter().validate_output(request, result)

    assert (
        summary.gate(rg.ZERO_ORDER_GATE_NAME).detail == "zero-order saturated in at least one processed star"
    )
    assert summary.gate(rg.ZERO_ORDER_GATE_NAME).status is GateStatus.FAILED
    assert summary.gate(rg.CATALOG_GATE_NAME).status is GateStatus.FAILED
    assert summary.gate(rg.SPECTRA_GATE_NAME).status is GateStatus.PASSED


def test_gates_are_distinct_results() -> None:
    """Every gate returned is a `GateResult` with its own name."""
    gates = rg.spectroscopy_run_gates(rg.spectrum_facts([make_star()]), [0.0], [])

    assert all(isinstance(gate, GateResult) for gate in gates)
    assert len({gate.name for gate in gates}) == len(gates)


def test_a_classification_concern_fails_the_gate_even_without_a_classified_count() -> None:
    """A concern proves classification ran, so it fails rather than skips."""
    facts = rg.spectrum_facts([])
    facts["spectra"] = 1
    gates = {
        gate.name: gate
        for gate in rg.spectroscopy_run_gates(facts, [0.0], [{"star_id": "A", "reason": "ambiguous"}])
    }

    assert gates[rg.CLASSIFICATION_GATE_NAME].status is GateStatus.FAILED


def test_processing_quality_gate_goes_red_when_most_classified_spectra_fail_a_metric() -> None:
    """More than the designed share failing fails the gate."""
    stars = [make_star(processing_failed=True), make_star(processing_failed=True), make_star()]

    failed = run_gates(stars)[rg.PROCESSING_QUALITY_GATE_NAME]

    assert failed.status is GateStatus.FAILED
    assert failed.measured_value == pytest.approx(2 / 3)
    assert failed.limit == rg.PROCESSING_QUALITY_MAXIMUM_FAILED_FRACTION.default
    assert "2 of 3 classified spectra" in failed.detail


def test_processing_quality_gate_passes_at_exactly_the_designed_share() -> None:
    """Half the spectra failing is not more than half, so the gate passes."""
    stars = [make_star(processing_failed=True), make_star()]

    gate = run_gates(stars)[rg.PROCESSING_QUALITY_GATE_NAME]

    assert gate.status is GateStatus.PASSED
    assert gate.measured_value == pytest.approx(0.5)
    assert "1 of 2" in gate.detail


def test_processing_quality_gate_is_not_checked_without_a_classified_spectrum() -> None:
    """No spectra, unclassified ones or no checkpoint: not checked."""
    no_spectra = run_gates([])[rg.PROCESSING_QUALITY_GATE_NAME]
    unclassified = run_gates([make_star("Unknown", processing_failed=True)])[rg.PROCESSING_QUALITY_GATE_NAME]
    old_star = make_star()
    old_star.stage_quality = []
    without_checkpoint = run_gates([old_star])[rg.PROCESSING_QUALITY_GATE_NAME]

    assert no_spectra.status is GateStatus.NOT_CHECKED
    assert unclassified.status is GateStatus.NOT_CHECKED
    assert without_checkpoint.status is GateStatus.NOT_CHECKED


def test_the_designed_share_is_half() -> None:
    """The processing-quality limit is the documented 50 percent."""
    assert rg.PROCESSING_QUALITY_MAXIMUM_FAILED_FRACTION.default == pytest.approx(0.5)


def test_the_real_validate_output_records_the_stage_quality_summary() -> None:
    """The runner puts the per-stage roll-up on the summary's metrics."""
    stars = [make_star(processing_failed=True), make_star()]
    spectroscopy = SimpleNamespace(
        last_run_records=stars,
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
    request = PipelineRequest(target=Target(id="Test Target"), catalog_access=None)

    summary = runner.SpectroscopyPipelineAdapter().validate_output(request, result)

    rollups = summary.spectroscopy_metrics.stage_quality_summary
    assert rollups is not None
    assert [rollup.stage for rollup in rollups] == ["processing"]
    assert rollups[0].spectrum_count == 2
    assert rollups[0].failed_spectrum_count == 1
    assert rollups[0].metric_medians["classification_rms"] == pytest.approx(0.175)
    assert summary.gate(rg.PROCESSING_QUALITY_GATE_NAME).status is GateStatus.PASSED
