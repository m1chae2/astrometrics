"""Red-team tests for the photometry run gates.

Each gate has to fail on a run that is truly bad, pass on a good one, and
read "not checked" when it could not look. The last test runs the real
`validate_output`, which no earlier test covered.
"""

from datetime import datetime
from typing import Any

import numpy as np
import pytest

from astrometricslib.models.light_curve import Periodogram
from astrometricslib.models.quality.gate_result import GateResult, GateStatus
from astrometricslib.models.quality.quality_summary import ExcludedFrame
from astrometricslib.models.target import Target
from astrometricslib.pipelines.photometry import runner
from astrometricslib.pipelines.photometry.post_processing import record_quality as rg
from astrometricslib.pipelines.photometry.post_processing.variability_skill import (
    MINIMUM_DISCRIMINATION_AUC,
    discrimination,
)
from astrometricslib.pipelines.photometry.pre_processing.frame_photometry import (
    CentroidShiftSummary,
)
from astrometricslib.pipelines.photometry.pre_processing.observation_times import (
    TIME_BASIS_BJD_TDB,
    TIME_BASIS_BJD_TDB_GEOCENTRIC,
    TIME_BASIS_UTC_START,
)
from astrometricslib.pipelines.photometry.processing.comparison_ensemble import ComparisonSetResult
from astrometricslib.pipelines.photometry.processing.variability_indices import (
    MINIMUM_STARS_FOR_NOISE_MODEL,
)
from astrometricslib.pipelines.photometry.test.state_helpers import make_state
from astrometricslib.pipelines.photometry.working_light_curve import StarRunState
from astrometricslib.pipelines.pipeline_base import PipelineRequest


def comparison_set(size: int = 12, frames: int = 40, **changes: Any) -> ComparisonSetResult:
    """Build the comparison-set record of a healthy session.

    Parameters
    ----------
    size : `int`, optional
        The number of comparison stars in the set.
    frames : `int`, optional
        The number of frames of the session.
    **changes
        Fields of `ComparisonSetResult` to replace.

    Returns
    -------
    record : `ComparisonSetResult`
        A set with ``size`` stars used in every one of ``frames`` frames.
    """
    fields: dict[str, Any] = {
        "star_ids": tuple(f"Star_{index}" for index in range(size)),
        "rejected_ids": ("Star_90",),
        "scatter_mag": 0.0012,
        "expected_error_mag": 0.0011,
        "candidate_count": size + 1,
        "uses_errors": True,
        "frame_sizes": (size,) * frames,
    }
    fields.update(changes)
    return ComparisonSetResult(**fields)


def centroid_summary(**changes: Any) -> CentroidShiftSummary:
    """Build the per-star centroid summary of a well-aligned session.

    Parameters
    ----------
    **changes
        Fields of `CentroidShiftSummary` to replace.

    Returns
    -------
    summary : `CentroidShiftSummary`
        A summary with a median offset of 0.05 px, a 95th percentile of
        0.2 px, 2 of 400 measurements falling back, and a corner moved by
        rotation and scale of 0.1 px (95th percentile over the frames).
    """
    fields: dict[str, Any] = {
        "frame_count": 40,
        "measurement_count": 400,
        "fallback_count": 2,
        "median_offset_px": 0.05,
        "p95_offset_px": 0.2,
        "worst_frame": datetime(2026, 5, 24, 5, 30, 0),
        "worst_frame_p95_offset_px": 0.4,
        "corner_displacement_p95_px": 0.1,
        "worst_corner_frame": datetime(2026, 5, 24, 5, 12, 0),
        "worst_corner_displacement_px": 0.15,
        "mapped_frame_count": 39,
    }
    fields.update(changes)
    return CentroidShiftSummary(**fields)


def good_run(**changes: Any) -> dict[str, GateResult]:
    """Build the gates for a healthy run, with some inputs changed.

    Parameters
    ----------
    **changes
        Inputs of `photometry_run_gates` to replace.

    Returns
    -------
    gates : `dict` [`str`, `GateResult`]
        The gates keyed by name.
    """
    inputs: dict[str, Any] = {
        "frames_contributed": 40,
        "rejected_frame_count": 2,
        "frames_without_timestamp": 0,
        "session_count": 2,
        "session_empty_reasons": [],
        "sessions_missing_wcs": [],
        "no_work_reason": None,
        "comparison_sets": [comparison_set(12), comparison_set(15)],
        "registration_drifts_px": [3.0, 5.0, None],
        "centroid_shift_summaries": [centroid_summary()],
        "stars_with_scatter": 80,
        # Catalogued variables clearly score higher than the others here.
        "known_variable_scores": [3.0 + 0.01 * index for index in range(20)],
        "unlisted_scores": [0.05 + 0.001 * index for index in range(60)],
        "cutoff_cv": 0.04,
        "median_flux_error_mag": 0.02,
        "errors_assume_unit_gain": False,
        "target_crowding": rg.TargetCrowding("Star_1", False, 40.0, 0.01),
        "period_cycles": {"Star_1": 12.0},
    }
    inputs.update(changes)
    return {gate.name: gate for gate in rg.photometry_run_gates(**inputs)}


def test_a_healthy_run_passes_every_gate() -> None:
    """Nothing wrong gives thirteen passes and no failure."""
    gates = good_run()

    assert len(gates) == 13
    assert {gate.status for gate in gates.values()} == {GateStatus.PASSED}


def test_outlier_rejection_gate_goes_red_on_a_cloudy_night() -> None:
    """Ten of 30 frames rejected (33%) fails; 2 of 40 passes."""
    failed = good_run(frames_contributed=30, rejected_frame_count=10)[rg.ENSEMBLE_REJECTION_GATE_NAME]
    assert failed.status is GateStatus.FAILED
    assert "10 of 30" in failed.detail

    assert good_run()[rg.ENSEMBLE_REJECTION_GATE_NAME].status is GateStatus.PASSED


def test_outlier_rejection_gate_needs_enough_frames_to_judge() -> None:
    """Three frames are too few to call any an outlier; that is not a pass."""
    gate = good_run(frames_contributed=3, rejected_frame_count=1)[rg.ENSEMBLE_REJECTION_GATE_NAME]

    assert gate.status is GateStatus.NOT_CHECKED


def test_timestamp_gate_goes_red_when_frames_have_no_capture_time() -> None:
    """Frames without a timestamp fail the gate."""
    gate = good_run(frames_without_timestamp=3)[rg.CAPTURE_TIMESTAMP_GATE_NAME]

    assert gate.status is GateStatus.FAILED
    assert gate.detail == "3 frame(s) excluded for missing capture timestamp"


def test_timestamp_gate_detail_quotes_why_header_dates_were_unreadable() -> None:
    """Reasons for unreadable DATE-OBS headers reach the gate's detail.

    Four frames fail. The gate quotes the first three reasons and counts
    the rest, so a long list does not flood the summary.
    """
    reasons = [f"f{index}.fits: DATE-OBS is missing from the FITS header" for index in range(4)]

    gate = good_run(frames_without_timestamp=4, timestamp_exclusion_reasons=reasons)[
        rg.CAPTURE_TIMESTAMP_GATE_NAME
    ]

    assert gate.status is GateStatus.FAILED
    assert gate.detail.startswith("4 frame(s) excluded for missing capture timestamp: f0.fits")
    assert "f2.fits: DATE-OBS is missing" in gate.detail
    assert "f3.fits" not in gate.detail
    assert gate.detail.endswith("; and 1 more")


def test_validate_output_lists_frames_with_unreadable_date_obs() -> None:
    """`validate_output` fails the gate and keeps each frame's reason."""
    request = PipelineRequest(target=Target(id="Test Target"), catalog_access=None)
    result = runner._empty_photometry_result("placeholder")
    result.payload["unreadable_date_obs_frames"] = [
        ExcludedFrame(path="/data/night/a.fits", reason="DATE-OBS is missing from the FITS header"),
        ExcludedFrame(path="/data/night/b.fits", reason="DATE-OBS 'not a date' is not a valid FITS date"),
    ]

    summary = runner.PhotometryPipelineAdapter().validate_output(request, result)

    gate = summary.gate(rg.CAPTURE_TIMESTAMP_GATE_NAME)
    assert gate.status is GateStatus.FAILED
    assert "2 frame(s) excluded" in gate.detail
    assert "a.fits: DATE-OBS is missing" in gate.detail
    assert "b.fits: DATE-OBS 'not a date'" in gate.detail
    excluded = {frame.path: frame.reason for frame in summary.photometry_metrics.rejected_frames}
    assert "DATE-OBS is missing" in excluded["/data/night/a.fits"]
    assert "not a date" in excluded["/data/night/b.fits"]


def test_session_content_gate_goes_red_for_an_empty_session() -> None:
    """An empty session fails; no sessions at all is not checked."""
    failed = good_run(session_empty_reasons=["session A detected zero stars"])[rg.SESSION_CONTENT_GATE_NAME]
    assert failed.status is GateStatus.FAILED
    assert failed.detail == "session A detected zero stars"

    unchecked = good_run(session_count=0)[rg.SESSION_CONTENT_GATE_NAME]
    assert unchecked.status is GateStatus.NOT_CHECKED


def test_plate_solve_gate_goes_red_and_skips_a_single_session() -> None:
    """An unsolved session fails; one session needs no matching."""
    failed = good_run(sessions_missing_wcs=["night-2"])[rg.SESSION_PLATE_SOLVE_GATE_NAME]
    assert failed.status is GateStatus.FAILED
    assert "night-2" in failed.detail

    single = good_run(session_count=1)[rg.SESSION_PLATE_SOLVE_GATE_NAME]
    assert single.status is GateStatus.NOT_CHECKED


def test_work_gate_goes_red_when_the_run_found_nothing_to_do() -> None:
    """A run with a no-work reason fails and says why."""
    gate = good_run(no_work_reason="no frames for the requested filter")[rg.PHOTOMETRY_WORK_GATE_NAME]

    assert gate.status is GateStatus.FAILED
    assert gate.detail == "no frames for the requested filter"


def test_ensemble_gate_goes_red_when_a_session_had_too_few_comparison_stars() -> None:
    """A set of four stars fails; no session normalized is not checked."""
    failed = good_run(comparison_sets=[comparison_set(12), comparison_set(4)])[
        rg.COMPARISON_ENSEMBLE_GATE_NAME
    ]
    assert failed.status is GateStatus.FAILED
    assert failed.measured_value == pytest.approx(4.0)
    assert failed.limit == pytest.approx(5.0)
    assert "fewer than 5 comparison stars (the smallest had 4)" in failed.detail

    unchecked = good_run(comparison_sets=[])[rg.COMPARISON_ENSEMBLE_GATE_NAME]
    assert unchecked.status is GateStatus.NOT_CHECKED


def test_ensemble_gate_goes_red_when_the_set_changes_within_a_session() -> None:
    """A session that used different numbers of comparison stars fails."""
    moving = comparison_set(12, frame_sizes=(12,) * 20 + (11,) * 20)

    gate = good_run(comparison_sets=[comparison_set(12), moving])[rg.COMPARISON_ENSEMBLE_GATE_NAME]

    assert gate.status is GateStatus.FAILED
    assert "different number of comparison stars in different frames" in gate.detail


def test_ensemble_gate_reports_the_set_size_that_it_is_fixed_and_the_scatter() -> None:
    """A passing gate gives set sizes, that they are fixed, and the scatter."""
    gate = good_run()[rg.COMPARISON_ENSEMBLE_GATE_NAME]

    assert gate.status is GateStatus.PASSED
    assert gate.measured_value == pytest.approx(12.0)
    assert "comparison set sizes 12, 15" in gate.detail
    assert "the same in every frame of its session" in gate.detail
    assert "ensemble scatter 0.0012 mag" in gate.detail
    assert "errors predict 0.0011 mag" in gate.detail
    assert "2 star(s) turned away" in gate.detail


def test_ensemble_gate_goes_red_when_the_comparison_stars_scatter_far_above_their_errors() -> None:
    """NGC 2403: 0.0655 mag of scatter where the errors predict 0.0036.

    On that night the comparison stars' brightness fell by 30 percent and
    recovered, and no ratio to the ensemble could remove it. The gate had
    passed. The M 13 (1.3 times) and M 81 (1.7 times) cases still pass.
    """
    cloudy = comparison_set(20, scatter_mag=0.0655, expected_error_mag=0.0036)

    failed = good_run(comparison_sets=[comparison_set(12), cloudy])[rg.COMPARISON_ENSEMBLE_GATE_NAME]
    m13 = good_run(comparison_sets=[comparison_set(20, scatter_mag=0.0142, expected_error_mag=0.0112)])[
        rg.COMPARISON_ENSEMBLE_GATE_NAME
    ]
    m81 = good_run(comparison_sets=[comparison_set(20, scatter_mag=0.0073, expected_error_mag=0.0044)])[
        rg.COMPARISON_ENSEMBLE_GATE_NAME
    ]

    assert failed.status is GateStatus.FAILED
    assert failed.measured_value == pytest.approx(0.0655 / 0.0036)
    assert failed.limit == pytest.approx(rg.MAXIMUM_ENSEMBLE_SCATTER_OVER_PREDICTED.default)
    assert "18.2 times what their errors predict" in failed.detail
    assert "patchy cloud" in failed.detail
    assert m13.status is GateStatus.PASSED
    assert m81.status is GateStatus.PASSED


def test_ensemble_gate_passes_when_the_scatter_cannot_be_compared() -> None:
    """With no predicted error there is no ratio; the gate passes as before."""
    gate = good_run(comparison_sets=[comparison_set(12, expected_error_mag=None)])[
        rg.COMPARISON_ENSEMBLE_GATE_NAME
    ]

    assert gate.status is GateStatus.PASSED


def test_drift_gate_does_not_judge_how_far_the_field_moved() -> None:
    """A field 60 px from its first place passes: the solutions follow it."""
    gate = good_run(registration_drifts_px=[2.0, 60.0], centroid_shift_summaries=[centroid_summary()])[
        rg.REGISTRATION_CORNER_DISPLACEMENT_GATE_NAME
    ]

    assert gate.status is GateStatus.PASSED
    assert "field offset from the reference frame up to 60.0 px" in gate.detail


def test_drift_gate_passes_and_reports_the_per_star_distribution() -> None:
    """A well-aligned session passes and the detail gives the distribution."""
    gate = good_run(centroid_shift_summaries=[centroid_summary()])[
        rg.REGISTRATION_CORNER_DISPLACEMENT_GATE_NAME
    ]

    assert gate.status is GateStatus.PASSED
    assert gate.measured_value == pytest.approx(0.1)
    assert "field offset from the reference frame up to 5.0 px" in gate.detail
    assert "median 0.05 px" in gate.detail
    assert "95th percentile 0.20 px" in gate.detail
    assert "0.5% of star measurements kept the solution's position" in gate.detail
    assert "worst frame 2026-05-24 05:30:00" in gate.detail
    assert "rank" not in gate.detail


def test_drift_gate_reports_but_does_not_judge_the_per_star_offsets() -> None:
    """A 95th-percentile offset of 1.6 px is centroid noise, not drift.

    On 2026-10-11, M 13 and M 81 failed the old per-star rule with a corner
    displacement near zero: faint and crowded stars have noisy centroids.
    """
    summary = centroid_summary(p95_offset_px=1.6, median_offset_px=0.6)

    gate = good_run(centroid_shift_summaries=[summary])[rg.REGISTRATION_CORNER_DISPLACEMENT_GATE_NAME]

    assert gate.status is GateStatus.PASSED
    assert "95th percentile 1.60 px" in gate.detail
    assert "median 0.60 px" in gate.detail


def test_drift_gate_goes_red_when_the_field_rotated_too_much() -> None:
    """A corner that moves 1.8 px (NGC 2403, 2026-10-11) fails the gate."""
    summary = centroid_summary(
        corner_displacement_p95_px=1.8, worst_corner_displacement_px=1.9, mapped_frame_count=35
    )

    gate = good_run(centroid_shift_summaries=[summary])[rg.REGISTRATION_CORNER_DISPLACEMENT_GATE_NAME]

    assert gate.status is GateStatus.FAILED
    assert gate.measured_value == pytest.approx(1.8)
    assert gate.limit == pytest.approx(rg.MAXIMUM_CORNER_DISPLACEMENT_PX.reference_value)
    assert "a corner moves 1.80 px" in gate.detail
    assert "beyond the shift of the field (95th percentile over 35 frames)" in gate.detail


def test_drift_gate_passes_a_field_that_did_not_rotate_when_no_rotation_was_fitted() -> None:
    """With no frame mapped, only the other limits apply."""
    summary = centroid_summary(
        corner_displacement_p95_px=None,
        worst_corner_frame=None,
        worst_corner_displacement_px=None,
        mapped_frame_count=0,
    )

    gate = good_run(centroid_shift_summaries=[summary])[rg.REGISTRATION_CORNER_DISPLACEMENT_GATE_NAME]

    assert gate.status is GateStatus.PASSED
    assert "beyond the shift of the field" not in gate.detail


def test_drift_gate_goes_red_when_more_than_a_fifth_of_the_stars_fell_back() -> None:
    """A fallback share of 25 percent fails; exactly 20 percent passes."""
    failed = good_run(centroid_shift_summaries=[centroid_summary(fallback_count=100)])[
        rg.REGISTRATION_CORNER_DISPLACEMENT_GATE_NAME
    ]
    edge = good_run(centroid_shift_summaries=[centroid_summary(fallback_count=80)])[
        rg.REGISTRATION_CORNER_DISPLACEMENT_GATE_NAME
    ]

    assert failed.status is GateStatus.FAILED
    assert failed.measured_value == pytest.approx(0.25)
    assert failed.limit == pytest.approx(rg.MAXIMUM_CENTROID_FALLBACK_FRACTION.default)
    assert "25.0% of star measurements kept the solution's position" in failed.detail
    assert edge.status is GateStatus.PASSED


def test_drift_gate_uses_the_worst_session() -> None:
    """The worst session decides, and the detail says there were two."""
    sessions = [
        centroid_summary(),
        centroid_summary(corner_displacement_p95_px=1.3),
    ]

    gate = good_run(centroid_shift_summaries=sessions)[rg.REGISTRATION_CORNER_DISPLACEMENT_GATE_NAME]

    assert gate.status is GateStatus.FAILED
    assert "worst of 2 sessions" in gate.detail


def test_drift_gate_is_not_checked_without_a_summary() -> None:
    """With no per-star summary, nothing was looked at."""
    gate = good_run(registration_drifts_px=[5.0], centroid_shift_summaries=[])[
        rg.REGISTRATION_CORNER_DISPLACEMENT_GATE_NAME
    ]

    assert gate.status is GateStatus.NOT_CHECKED


def test_drift_gate_can_run_on_the_per_star_summary_alone() -> None:
    """A summary without any global drift is enough to check the gate."""
    gate = good_run(registration_drifts_px=[None], centroid_shift_summaries=[centroid_summary()])[
        rg.REGISTRATION_CORNER_DISPLACEMENT_GATE_NAME
    ]

    assert gate.status is GateStatus.PASSED
    assert gate.measured_value == pytest.approx(0.1)
    assert gate.limit == pytest.approx(rg.MAXIMUM_CORNER_DISPLACEMENT_PX.reference_value)


def test_scatter_population_gate_is_not_checked_with_few_stars() -> None:
    """Four stars cannot say what normal scatter is."""
    gate = good_run(stars_with_scatter=4)[rg.SCATTER_POPULATION_GATE_NAME]

    assert gate.status is GateStatus.NOT_CHECKED
    assert "4 star(s)" in gate.detail


def test_the_real_validate_output_records_the_gates_for_a_run_with_no_work() -> None:
    """A run with nothing to do is flagged; the other gates are unchecked."""
    request = PipelineRequest(target=Target(id="Test Target"), catalog_access=None)
    result = runner._empty_photometry_result("no frames for the requested filter")

    summary = runner.PhotometryPipelineAdapter().validate_output(request, result)

    assert summary.gate(rg.PHOTOMETRY_WORK_GATE_NAME).detail == "no frames for the requested filter"
    assert summary.gate(rg.PHOTOMETRY_WORK_GATE_NAME).status is GateStatus.FAILED
    for name in (
        rg.COMPARISON_ENSEMBLE_GATE_NAME,
        rg.REGISTRATION_CORNER_DISPLACEMENT_GATE_NAME,
        rg.SCATTER_POPULATION_GATE_NAME,
    ):
        assert summary.gate(name).status is GateStatus.NOT_CHECKED


def test_the_discrimination_gate_goes_red_when_the_score_cannot_see_known_variables() -> None:
    """Known variables that score like the rest give a failed gate."""
    same = [0.05 + 0.001 * index for index in range(60)]
    gate = good_run(known_variable_scores=same[:20], unlisted_scores=same[20:])[
        rg.VARIABILITY_DISCRIMINATION_GATE_NAME
    ]

    assert gate.status is GateStatus.FAILED
    assert "does not pick out the 20 stars the catalogs list as variable" in gate.detail


def test_the_discrimination_gate_goes_red_below_the_auc_floor_even_when_it_beats_chance() -> None:
    """An AUC near 0.64 beats chance but misses the 0.7 floor.

    The groups hold 200 and 600 stars.

    The floor is a design choice (`MINIMUM_DISCRIMINATION_AUC`). The gate
    reports the larger of the floor and the chance level as its threshold.
    """
    generator = np.random.default_rng(3)
    known = list(generator.normal(0.5, 1.0, 200))
    unlisted = list(generator.normal(0.0, 1.0, 600))
    skill = discrimination(known, unlisted)
    assert skill is not None
    assert skill.required_auc < skill.auc < MINIMUM_DISCRIMINATION_AUC.default

    gate = good_run(known_variable_scores=known, unlisted_scores=unlisted)[
        rg.VARIABILITY_DISCRIMINATION_GATE_NAME
    ]

    assert gate.status is GateStatus.FAILED
    assert gate.limit == pytest.approx(MINIMUM_DISCRIMINATION_AUC.default)
    assert "needs 0.70" in gate.detail


def test_the_discrimination_gate_passes_when_known_variables_stand_out() -> None:
    """Catalogued variables with clearly more scatter pass."""
    gate = good_run()[rg.VARIABILITY_DISCRIMINATION_GATE_NAME]

    assert gate.status is GateStatus.PASSED
    assert gate.measured_value == pytest.approx(1.0)


def test_the_discrimination_gate_is_not_checked_without_enough_catalogued_stars() -> None:
    """Too few known variables or unlisted stars cannot show skill."""
    few_known = good_run(known_variable_scores=[0.4] * 5)[rg.VARIABILITY_DISCRIMINATION_GATE_NAME]
    few_unlisted = good_run(unlisted_scores=[0.05] * 10)[rg.VARIABILITY_DISCRIMINATION_GATE_NAME]
    nothing = good_run(known_variable_scores=[], unlisted_scores=[])[rg.VARIABILITY_DISCRIMINATION_GATE_NAME]

    assert few_known.status is GateStatus.NOT_CHECKED
    assert few_unlisted.status is GateStatus.NOT_CHECKED
    assert nothing.status is GateStatus.NOT_CHECKED


def test_the_amplitude_gate_goes_red_when_the_cutoff_hides_small_variables() -> None:
    """A 30% scatter cutoff needs a variable of about 0.9 mag."""
    gate = good_run(cutoff_cv=0.3)[rg.DETECTABLE_AMPLITUDE_GATE_NAME]

    assert gate.status is GateStatus.FAILED
    assert gate.measured_value == pytest.approx(0.92, abs=0.01)
    assert "smaller variables cannot be flagged" in gate.detail


def test_the_amplitude_gate_passes_for_a_sensitive_run_and_skips_a_run_with_no_cutoff() -> None:
    """A 4% cutoff sees about 0.12 mag; no cutoff is not checked."""
    assert good_run()[rg.DETECTABLE_AMPLITUDE_GATE_NAME].status is GateStatus.PASSED
    assert good_run(cutoff_cv=None)[rg.DETECTABLE_AMPLITUDE_GATE_NAME].status is GateStatus.NOT_CHECKED


def test_the_timestamp_gate_names_the_time_scale_when_it_passes() -> None:
    """A passing gate says which time scale the light curves use."""
    gate = good_run(time_basis="BJD_TDB, mid-exposure")[rg.CAPTURE_TIMESTAMP_GATE_NAME]

    assert gate.status is GateStatus.PASSED
    assert gate.detail == "times: BJD_TDB, mid-exposure"


def test_the_timestamp_gate_keeps_its_detail_and_adds_the_time_scale_when_it_fails() -> None:
    """The failed detail keeps its first sentence; the time scale follows."""
    gate = good_run(frames_without_timestamp=3, time_basis=TIME_BASIS_UTC_START)[
        rg.CAPTURE_TIMESTAMP_GATE_NAME
    ]

    assert gate.status is GateStatus.FAILED
    assert gate.detail.startswith("3 frame(s) excluded for missing capture timestamp")
    assert gate.detail.endswith(f"Times of the other frames: {TIME_BASIS_UTC_START}")


def test_the_flux_uncertainty_gate_reports_the_median_error_when_the_gain_is_known() -> None:
    """With a known gain the gate passes and quotes the median error in mag."""
    gate = good_run(median_flux_error_mag=0.0123)[rg.FLUX_UNCERTAINTY_GATE_NAME]

    assert gate.status is GateStatus.PASSED
    assert gate.measured_value == pytest.approx(0.0123)
    assert "0.0123 mag" in gate.detail


def test_the_flux_uncertainty_gate_says_when_read_noise_was_assumed_zero() -> None:
    """A known gain with an unknown read noise still passes, with a caveat."""
    gate = good_run(errors_assume_zero_read_noise=True)[rg.FLUX_UNCERTAINTY_GATE_NAME]

    assert gate.status is GateStatus.PASSED
    assert "read noise assumed to be zero" in gate.detail


def test_the_flux_uncertainty_gate_is_not_checked_when_unit_gain_was_assumed() -> None:
    """Errors that assume 1 e-/ADU are a guide, so the gate cannot pass them.

    The sentence still quotes the median error so a reader can see its size.
    """
    gate = good_run(errors_assume_unit_gain=True, median_flux_error_mag=0.0456)[rg.FLUX_UNCERTAINTY_GATE_NAME]

    assert gate.status is GateStatus.NOT_CHECKED
    assert "errors assume unit gain" in gate.detail
    assert "0.0456 mag" in gate.detail


def test_the_flux_uncertainty_gate_is_not_checked_without_any_errors() -> None:
    """A run whose light curves carry no errors has nothing to report."""
    gate = good_run(median_flux_error_mag=None)[rg.FLUX_UNCERTAINTY_GATE_NAME]

    assert gate.status is GateStatus.NOT_CHECKED
    assert "no light curve carries measurement errors" in gate.detail


def _light_curve(time_basis: str | None, has_bjd: bool) -> StarRunState:
    """Build a two-point star with or without BJD_TDB times.

    Returns
    -------
    state : `StarRunState`
        A star whose time basis is `time_basis`.
    """
    state = make_state("star", [1.0, 1.0], minutes=1.0, bjd=has_bjd)
    state.time_basis = time_basis
    return state


def test_the_run_time_basis_is_the_least_exact_one_any_light_curve_has() -> None:
    """One light curve without BJD_TDB times makes the run read UTC start."""
    full = _light_curve(TIME_BASIS_BJD_TDB, True)
    geocentric = _light_curve(TIME_BASIS_BJD_TDB_GEOCENTRIC, True)
    bare = _light_curve(None, False)

    assert runner._run_time_basis([full, full]) == TIME_BASIS_BJD_TDB
    assert runner._run_time_basis([full, geocentric]) == TIME_BASIS_BJD_TDB_GEOCENTRIC
    assert runner._run_time_basis([full, geocentric, bare]) == TIME_BASIS_UTC_START
    assert runner._run_time_basis([]) is None


def test_the_scatter_population_gate_reads_the_noise_model_star_count() -> None:
    """Enough stars for a noise model pass; fewer are not checked."""
    enough = good_run(noise_model_stars=MINIMUM_STARS_FOR_NOISE_MODEL)[rg.SCATTER_POPULATION_GATE_NAME]
    too_few = good_run(noise_model_stars=MINIMUM_STARS_FOR_NOISE_MODEL - 1)[rg.SCATTER_POPULATION_GATE_NAME]

    assert enough.status is GateStatus.PASSED
    assert "noise model fitted from" in enough.detail
    assert too_few.status is GateStatus.NOT_CHECKED
    assert "candidates were picked by the CV cutoff alone" in too_few.detail


def test_the_amplitude_gate_reads_the_noise_floor_when_the_run_has_a_noise_model() -> None:
    """A typical scatter of 0.1 mag needs 0.32 mag peak to peak: red.

    The same gate passes for a typical scatter of 0.02 mag (about 0.06 mag),
    and the noise floor takes precedence over the CV cutoff.
    """
    noisy = good_run(noise_floor_mag=0.1, cutoff_cv=0.001)[rg.DETECTABLE_AMPLITUDE_GATE_NAME]
    quiet = good_run(noise_floor_mag=0.02, cutoff_cv=0.3)[rg.DETECTABLE_AMPLITUDE_GATE_NAME]

    assert noisy.status is GateStatus.FAILED
    assert noisy.measured_value == pytest.approx(0.1 * 2.0 * 2**0.5 * (1.5**2 - 1.0) ** 0.5)
    assert "from the noise model" in noisy.limit_source
    assert quiet.status is GateStatus.PASSED


def test_the_target_crowding_gate_fails_for_a_crowded_target() -> None:
    """A crowded target gives a warning that names the star."""
    gate = good_run(target_crowding=rg.TargetCrowding("Star_1", True, 3.0, 0.5))[rg.TARGET_CROWDING_GATE_NAME]
    assert gate.status is GateStatus.FAILED
    assert "Star_1" in gate.detail
    assert gate.measured_value == pytest.approx(0.5)


def test_the_target_crowding_gate_is_not_checked_without_a_target_star() -> None:
    """No single target star, or no recorded crowding, is not a pass."""
    assert good_run(target_crowding=None)[rg.TARGET_CROWDING_GATE_NAME].status is GateStatus.NOT_CHECKED
    unrecorded = rg.TargetCrowding("Star_1", None)
    assert good_run(target_crowding=unrecorded)[rg.TARGET_CROWDING_GATE_NAME].status is GateStatus.NOT_CHECKED


def test_a_period_seen_for_too_few_cycles_gives_a_warning() -> None:
    """The warning names the star; three cycles are enough."""
    gate = good_run(period_cycles={"Star_1": 2.1, "Star_2": 9.0})[rg.PERIOD_CYCLES_GATE_NAME]
    assert gate.status is GateStatus.FAILED
    assert (gate.measured_value, gate.limit) == (2.1, 3.0)
    assert "Star_1 (2.1 cycles)" in gate.detail
    assert "Star_2" not in gate.detail
    assert good_run(period_cycles={"Star_1": 3.0})[rg.PERIOD_CYCLES_GATE_NAME].status is GateStatus.PASSED
    assert good_run(period_cycles={})[rg.PERIOD_CYCLES_GATE_NAME].status is GateStatus.NOT_CHECKED


def test_only_the_periods_that_were_found_are_counted() -> None:
    """A search that found nothing is left out; the fewest cycles count."""
    found, nothing = make_state("Star_1"), make_state("Star_2")
    found.periodogram = Periodogram(verdict="possible", cycles_observed=8.0)
    second_setup = make_state("Star_1")
    second_setup.periodogram = Periodogram(verdict="detected", cycles_observed=4.0)
    found.setup_states = {("setup", "L"): second_setup}
    nothing.periodogram = Periodogram(verdict="not_detected", cycles_observed=2.0)
    assert rg.cycles_of_found_periods([found, nothing]) == {"Star_1": 4.0}
