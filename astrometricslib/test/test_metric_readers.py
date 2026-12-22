"""Tests that every registered metric has a reader.

A metric is stored for each run, so it must be worth something: a file that
reads it, or a place in the approved starting set. A metric that lost its last
reader waits in `WITHOUT_READER` until it is removed. To register a new metric,
add it here with the file that reads it.
"""

import importlib
from pathlib import Path

from astrometricslib._internal.quality import get_metric_registry

_REPOSITORY = Path(__file__).parents[2]

# Kept for the starting set, or shown with a star's light curve or spectrum.
STARTING_SET = frozenset({
    "astrometry.gaia_match_rms_arcsec",
    "astrometry.gaia_match_star_count",
    "photometry.frame_coverage_fraction",
    "spectroscopy.classification_rms",
    "spectroscopy.rms_gap_to_next_class",
    "spectroscopy.rms_gap_to_second_best",
    "spectroscopy.signal_to_noise",
    "spectroscopy.sky_contamination_fraction",
    "spectroscopy.zero_order_saturated_fraction",
    "stacking.frames_set_aside_count",
    "stacking.median_input_fwhm_px",
})

# Stored by stacking, but read by nothing. They are to be removed (#214).
WITHOUT_READER = frozenset({
    "stacking.effective_frame_count",
    "stacking.expected_master_dark_noise_stack_unit",
    "stacking.group_frames_stacked_count",
    "stacking.group_gain_applied",
    "stacking.group_reference_exposure_s",
    "stacking.noise_reference_flux_stack_unit",
    "stacking.normalization_scale",
    "stacking.odd_even_difference_aperture_record_count",
    "stacking.odd_even_difference_aperture_set_number",
    "stacking.odd_even_difference_column_average_scatter_stack_unit",
    "stacking.odd_even_difference_model_variance_ratio",
    "stacking.odd_even_difference_noise_normalized",
    "stacking.odd_even_difference_row_average_scatter_stack_unit",
    "stacking.odd_even_difference_variance_factor",
    "stacking.odd_even_sum_column_average_scatter_stack_unit",
    "stacking.odd_even_sum_row_average_scatter_stack_unit",
})

# The file that reads each other metric.
READERS: dict[str, tuple[str, ...]] = {
    "astrometricslib/foundation/run_bases.py": ("frame.star_width_gaussian_brightest_px",),
    "astrometricslib/pipelines/stacking/post_processing/registration_shifts.py": (
        "stacking.registration_step_mad_px",
        "stacking.registration_step_median_px",
    ),
    "astrometricslib/pipelines/stacking/post_processing/stack_blank_tuning.py": (
        "stacking.negative_pixel_max_fraction",
        "stacking.zero_pixel_fraction",
    ),
    "astrometricslib/pipelines/stacking/pre_processing/calibration_assessment.py": (
        "frame.block_range_adu",
        "frame.clipped_mean_level_adu",
        "frame.neighbor_noise_adu",
        "frame.pixel_checksum",
        "frame.value_step_adu",
        "frame.zero_pixel_fraction",
    ),
    "astrometricslib/pipelines/stacking/pre_processing/dark_defect_judgement.py": (
        "frame.dark_edge_to_edge_streak",
        "frame.dark_hit_count",
        "frame.dark_longest_streak_px",
        "frame.dark_outlier_pixel_count",
    ),
    "astrometricslib/scripts/run_all_target_processing.py": (
        "stacking.aperture_set_number",
        "stacking.expected_empty_aperture_noise_stack_unit",
        "stacking.odd_even_difference_noise_stack_unit",
    ),
    "wayfindinglib/analytics/capture_history.py": (
        "frame.background_level_adu",
        "frame.saturated_pixel_fraction",
    ),
    "wayfindinglib/analytics/result_quality/efficiency.py": ("frame.star_width_effective_arcsec",),
    "wayfindinglib/analytics/result_quality/noise_forecast.py": (
        "stacking.empty_aperture_noise_normalized",
        "stacking.frame_weight",
        "stacking.frames_stacked_count",
        "stacking.measured_to_predicted_noise_ratio",
        "stacking.point_source_depth_5sigma_mag",
        "stacking.surface_brightness_limit_3sigma_10arcsec_mag_per_arcsec2",
    ),
    "wayfindinglib/analytics/result_quality/observing_values.py": (
        "stacking.frame_registration_rotation_deg",
    ),
    "wayfindinglib/analytics/result_quality/rules.py": (
        "frame.detected_region_count",
        "frame.focuser_temperature_degc",
        "frame.read_noise_e",
        "frame.set_aside_sky_median_adu",
        "frame.sky_noise_e",
        "frame.sky_rate_e_per_s_per_px",
        "frame.star_elongation",
        "frame.star_width_moffat_arcsec",
        "frame.star_width_moffat_px",
        "stacking.empty_aperture_noise_stack_unit",
        "stacking.expected_stack_fwhm_px",
        "stacking.flat_frame_count",
        "stacking.flat_noise_fraction",
        "stacking.flat_noise_in_aperture_stack_unit",
        "stacking.group_brightest_star_peak_fraction",
        "stacking.rejected_pixel_fraction",
        "stacking.stacked_fwhm_px",
    ),
    "wayfindinglib/analytics/star_shape_review.py": (
        "frame.star_elongation_angle_deg",
        "frame.star_elongation_coherence",
        "frame.star_width_center_px",
        "frame.star_width_corner_xhigh_yhigh_px",
        "frame.star_width_corner_xhigh_ylow_px",
        "frame.star_width_corner_xlow_yhigh_px",
        "frame.star_width_corner_xlow_ylow_px",
        "stacking.star_elongation",
        "stacking.star_elongation_angle_deg",
        "stacking.star_elongation_coherence",
        "stacking.star_width_center_px",
        "stacking.star_width_corner_xhigh_yhigh_px",
        "stacking.star_width_corner_xhigh_ylow_px",
        "stacking.star_width_corner_xlow_yhigh_px",
        "stacking.star_width_corner_xlow_ylow_px",
    ),
    "wayfindinglib/tasks/control_tasks/centering_exposure.py": ("photometry.catalog_zero_point_gaia_g_mag",),
    "wayfindinglib/tasks/planning_tasks/target_report_inputs.py": (
        "frame.pointing_offset_fraction",
        "frame.sky_unevenness",
        "stacking.group_exposure_s",
    ),
    "wayfindinglib/tasks/planning_tasks/target_report_tasks.py": (
        "frame.sensor_temperature_degc",
        "photometry.target_catalog_amplitude_mag",
        "photometry.variable_candidate_count",
        "stacking.effective_time_s",
    ),
}


def _constant_names(metric: str) -> list[str]:
    """Give the names of the constants that hold a metric's name.

    Parameters
    ----------
    metric : `str`
        The metric name.

    Returns
    -------
    names : `list` [`str`]
        The constants of the pipelines' ``metrics`` modules with that value.
    """
    names = []
    for module_path in sorted((_REPOSITORY / "astrometricslib" / "pipelines").rglob("metrics.py")):
        module = importlib.import_module(".".join(module_path.relative_to(_REPOSITORY).with_suffix("").parts))
        names += [name for name, value in vars(module).items() if name.isupper() and value == metric]
    return names


def test_the_table_lists_exactly_the_registered_metrics() -> None:
    """A metric added or removed must be added to or removed from here."""
    listed = [*STARTING_SET, *WITHOUT_READER, *(metric for metrics in READERS.values() for metric in metrics)]

    assert sorted(listed) == sorted(get_metric_registry().names())


def test_every_reader_names_its_metric() -> None:
    """Each listed file exists and names the metric or its constant."""
    unread = []
    for path, metrics in READERS.items():
        text = (_REPOSITORY / path).read_text(encoding="utf-8")
        for metric in metrics:
            # A stack's corner widths are read under names built from the
            # frame's.
            spellings = [
                metric,
                metric.replace("stacking.star_width_corner", "frame.star_width_corner"),
                *_constant_names(metric),
            ]
            if not any(spelling in text for spelling in spellings):
                unread.append(f"{path}: {metric}")

    assert unread == []
