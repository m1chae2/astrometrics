"""Red-team tests for the spectroscopy run gates.

Each gate has to fail on a run that is truly bad, pass on a good one, and
read "not checked" when it could not look. The last tests run the real
`validate_output`, which carries the gates into a saved summary.
"""

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from astrometricslib.models.quality.gate_result import GateResult, GateStatus
from astrometricslib.models.quality.spectroscopy_quality import StageQualityCheckpoint, metric
from astrometricslib.models.target import Target
from astrometricslib.models.wavelength_scale import WavelengthScaleSummary
from astrometricslib.pipelines.pipeline_base import PipelineRequest, Result
from astrometricslib.pipelines.shared.quality.pipeline_measurements import PipelineRunContext
from astrometricslib.pipelines.shared.quality.saturation import DEFAULT_SATURATION_FLAG_THRESHOLD
from astrometricslib.pipelines.shared.star_recording import StarIdentificationBreakdown
from astrometricslib.pipelines.spectroscopy import runner
from astrometricslib.pipelines.spectroscopy.post_processing import record_quality as rg
from astrometricslib.pipelines.spectroscopy.post_processing.spectrum_record import SpectrumRunRecord
from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import analyze_spectrum
from astrometricslib.pipelines.spectroscopy.processing.spectrum_signal import (
    MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE,
    MINIMUM_FEATURE_ANALYSIS_VALID_FRACTION,
)


def make_star(
    spectral_type: str = "G2V",
    agrees: bool | None = True,
    methods: tuple[str, ...] = ("control_calibrated",),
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
    wavelength_scale: WavelengthScaleSummary | None = None,
) -> dict:
    """Build the gates for a set of stand-in stars.

    Parameters
    ----------
    stars : `list`
        The stand-in stars.
    zero_order : `list` [`float`], optional
        The saturated share of each star's zero-order image.
    wavelength_scale : `WavelengthScaleSummary`, optional
        The run's wavelength-scale summary.

    Returns
    -------
    gates : `dict` [`str`, `GateResult`]
        The gates keyed by name.
    """
    gates = rg.spectroscopy_run_gates(rg.spectrum_facts(stars), zero_order or [], wavelength_scale)
    return {gate.name: gate for gate in gates}


def test_a_healthy_run_passes_every_gate() -> None:
    """Good spectra give six passes and no failure."""
    steady_scale = WavelengthScaleSummary(
        spectrum_count=3,
        applied_count=3,
        rms_before_correction_angstrom=6.0,
        rms_after_correction_angstrom=1.5,
    )
    gates = run_gates([make_star(), make_star("K0V")], zero_order=[0.0, 0.0], wavelength_scale=steady_scale)

    assert len(gates) == 6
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
    gates = rg.spectroscopy_run_gates(rg.spectrum_facts([make_star()]), [0.0])

    assert all(isinstance(gate, GateResult) for gate in gates)
    assert len({gate.name for gate in gates}) == len(gates)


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


def _noticed(record: SpectrumRunRecord) -> dict[str, str]:
    """Give the notices one spectrum raises.

    Parameters
    ----------
    record : `SpectrumRunRecord`
        The run's record of the spectrum.

    Returns
    -------
    notices : `dict` [`str`, `str`]
        The reason of each failed check, by the last part of its name.
    """
    context = PipelineRunContext(
        "M 99", "spectroscopy", "1.0.0", "job-1", "job-1", datetime(2026, 12, 1, tzinfo=UTC)
    )
    rows = rg.spectrum_notice_measurements([make_star(), record], context, context.run_subject())
    assert all(row.check_outcome is GateStatus.FAILED and int(row.value) == 1 for row in rows)
    return {row.metric.split(".notice_")[1]: row.reason for row in rows}


def test_what_limits_the_trust_in_a_spectrum_is_a_check_that_names_it() -> None:
    """Each condition a quality entry used to carry is a job check now."""
    minimum = MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE.default
    faint = SpectrumRunRecord(star_id="A", name="Vega", signal_to_noise=minimum - 0.1)
    assumed = SpectrumRunRecord(star_id="A", signal_to_noise=minimum, noise_assumptions="gain assumed")
    uncertain = SpectrumRunRecord(
        star_id="A",
        stage_quality=[
            StageQualityCheckpoint(
                stage="post_processing", metrics=[metric("rms_gap_to_second_best", 0.01, "", 0.02)]
            )
        ],
    )

    assert _noticed(faint) == {
        "low_signal_to_noise": (
            f"1 spectrum(s) have a signal-to-noise below {minimum:g} per resolution element: Vega"
        )
    }
    assert _noticed(assumed) == {
        "noise_assumed": "1 spectrum(s) have error bars that rest on assumptions (gain assumed): A"
    }
    assert set(_noticed(make_star(processing_failed=True))) == {"poor_match"}
    assert set(_noticed(uncertain)) == {"uncertain_class"}
    assert _noticed(make_star()) == {}
