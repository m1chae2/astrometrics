"""The one-time move of the library database from layout version 4 to 5.

What changes (issue #214):

- ``stacks`` gets a ``job_id`` column (and an index on it): the job that
  made each stacked image.
- The column is filled from what the library already knows. First the
  stack's own stacking summary names the job (``provenanceActivityId``). If
  it does not, the newest stacking quality row of that stack's file does. The
  job must also still be in the job list; a stack whose job is gone, or that
  nothing names, keeps an empty ``job_id``.
- ``stacks`` also gets ``mid_exposure_timestamp``, the exposure-weighted
  middle of the stacked frames' exposures (issue #237). The frames are the
  ones the library recorded as members of the stack, by the
  ``stacking.frame_weight`` rows of the run that made it. It is left empty
  unless those rows name exactly as many frames as that run stacked and each
  frame's start time is in the library. It is never worked out from all of
  the target's frames.
- ``stacks`` is keyed by target, observatory configuration and filter. It
  loses ``configuration_key``, ``camera`` and ``focal_length_mm`` (they are
  read from the configuration) and ``frames_stacked`` (the stacking summary
  has the true count). A stack that names no configuration gets the one with
  its configuration key, when there is exactly one. The others keep an empty
  configuration, and a target can have only one such stack for each filter:
  a library with two is refused.
- The asteroid results move from the target to the stack that was searched,
  which the result's summary names. Candidates whose stack is not known are
  dropped (they stay in the backup).
- ``targets`` loses the columns that nothing fills or reads
  (`DROPPED_TARGET_COLUMNS`): the position as text (``ra_deg`` and
  ``dec_deg`` hold it), the total exposure (it is added up from the frames),
  the image type, the field of view, and the main camera and scope. It gets
  ``minor_axis_arcmin`` and ``position_angle_deg``, filled from the offline
  catalogs on the disk. They stay empty for a target with no known shape, and
  for every nebula when Stellarium's catalog file is missing.
- A target whose position was never set sits at exactly 0, 0. Its position is
  emptied.
- ``frames`` loses ``role`` (every frame of a target is a light frame),
  ``telescope`` (the configuration names it) and ``date`` (local time; the
  start in UTC says the same moment). ``timestamp`` becomes ``started_at``. A
  camera called ``"Unknown"`` becomes empty. ``measurements_json`` becomes
  ``quality_json``, with the new names of the values and without the ones that
  nothing reads. A gain, an offset or an exposure that an older version made
  up stays as it is: the database cannot say which ones those are.
- The stored rows of the metrics that issue #214 removed (`CUT_METRICS`) are
  deleted.

The move is never made when the library opens. `migrate_library` is called by
`astrometricslib/scripts/migrate_library.py`, which only reports what it
would do unless told to apply it.

How an apply is made safe:

1. The library is claimed, and the database is switched out of write-ahead
   logging, which SQLite refuses while another program has the file open.
   A write lock is taken.
2. The database is copied to the local backup folder
   (``~/.cache/astrometrics/backup`` on Linux; never uploaded).
3. Every change, and the new layout version, is made in one transaction, with
   foreign keys off: ``stacks`` and ``frames`` are built again, and the
   spectra, detections and light-curve points that point at them must not be
   deleted with the old table. Row counts, the links to the stacks
   and SQLite's own check are read before it is committed.

Any failure before the commit rolls everything back. A database that is not
in layout version 4 is refused, so running the move twice does nothing the
second time.

A later layout change edits this module: `SOURCE_LAYOUT_VERSION`,
`plan_migration` and `_apply_changes`.
"""

import hashlib
import json
import logging
import os
import sqlite3
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

from astrometricslib._internal.drivers.library_tables import (
    FRAME_QUALITY_KEYS,
    LIBRARY_SCHEMA_VERSION,
    LibrarySchemaError,
    create_frames_table,
    create_stacks_table,
    forget_checked_databases,
    library_schema_version,
    table_row_counts,
)
from astrometricslib._internal.drivers.local_catalogs.openngc_objects import get_openngc_catalog
from astrometricslib._internal.drivers.local_catalogs.stellarium_objects import get_stellarium_nebulae
from astrometricslib._internal.drivers.local_database import backup_database_into_folder
from astrometricslib._internal.drivers.target_shape_fill import fill_target_shapes, find_target_shapes
from astrometricslib.foundation.enums import FilterType
from astrometricslib.foundation.errors import StorageError
from astrometricslib.foundation.storage.data_versions import QUALITY_KIND, TARGETS_KIND, bump_data_version
from astrometricslib.foundation.storage.local_database import safe_json_dumps
from astrometricslib.foundation.storage.process_locks import claim_library
from astrometricslib.utilities.frame_identity import frame_subject_id, mid_exposure_timestamp

__all__ = [
    "MigrationPlan",
    "MigrationReport",
    "migrate_library",
    "plan_migration",
]

logger = logging.getLogger(__name__)

SOURCE_LAYOUT_VERSION = 4
"""The layout version this move starts from."""

LOCK_WAIT_SECONDS = 10.0
"""How long the move waits for another program's write to end."""

_STACK_MADE_METRIC = "stacking.frames_stacked_count"
"""A quality row that only the run which made a stack writes on that stack.
Later measurements of a stack (its noise, its preview) have their own jobs
and must not be taken for the job that made it."""

_MEMBER_METRIC = "stacking.frame_weight"
"""The quality row a stacking run writes for each frame it put in a stack."""

CUT_METRICS = (
    "asteroid_detection.candidates_detected_count",
    "asteroid_detection.candidates_ephemeris_matched_count",
    "asteroid_detection.candidates_persistence_confirmed_count",
    "asteroid_detection.candidates_rate_linearity_confirmed_count",
    "asteroid_detection.ephemeris_queries_attempted_count",
    "asteroid_detection.ephemeris_queries_failed_count",
    "asteroid_detection.frames_excluded_missing_pointing_metadata_count",
    "asteroid_detection.frames_with_wcs_estimate_count",
    "asteroid_detection.residual_assumed_error_detections_count",
    "asteroid_detection.residual_chains_non_monotonic_count",
    "asteroid_detection.residual_chains_rejected_count",
    "asteroid_detection.residual_chains_tested_count",
    "asteroid_detection.residual_worst_accepted_ratio",
    "astrometry.catalog_match_separation_rms_arcsec",
    "astrometry.catalog_matched_star_count",
    "astrometry.expected_centroid_noise_rms_arcsec",
    "astrometry.expected_gaia_epoch_error_rms_arcsec",
    "astrometry.expected_pixel_phase_rms_arcsec",
    "astrometry.expected_residual_star_count",
    "astrometry.frame_target_clipped_fraction",
    "astrometry.frame_target_nonlinear_fraction",
    "astrometry.plate_scale_arcsec_per_pixel",
    "astrometry.plate_solve_attempts_count",
    "astrometry.plate_solve_fit_residual_rms_arcsec",
    "astrometry.plate_solve_matched_star_count",
    "astrometry.position_only_star_count",
    "astrometry.remote_catalog_queries_attempted_count",
    "astrometry.remote_catalog_queries_failed_count",
    "astrometry.simbad_matched_count",
    "astrometry.sources_detected_count",
    "astrometry.star_width_gaussian_px",
    "astrometry.unresolved_star_count",
    "frame.set_aside_roundness",
    "frame.star_width_effective_px",
    "photometry.catalog_matched_star_count",
    "photometry.catalog_zero_point_color_slope",
    "photometry.catalog_zero_point_simbad_v_mag",
    "photometry.catalog_zero_point_star_sample_error_gaia_g_mag",
    "photometry.catalog_zero_point_star_sample_error_simbad_v_mag",
    "photometry.centroid_fallback_worst_fraction",
    "photometry.comparison_scatter_over_predicted_worst",
    "photometry.corner_displacement_p95_worst_px",
    "photometry.cross_session_match_count",
    "photometry.frames_processed_count",
    "photometry.light_curve_scatter_rms_median_mag",
    "photometry.long_term_variable_candidate_count",
    "photometry.model_noise_photon_at_mag10_mag",
    "photometry.model_noise_photon_at_mag12_mag",
    "photometry.model_noise_photon_at_mag14_mag",
    "photometry.model_noise_read_at_mag10_mag",
    "photometry.model_noise_read_at_mag12_mag",
    "photometry.model_noise_read_at_mag14_mag",
    "photometry.model_noise_scintillation_mag",
    "photometry.model_noise_sky_at_mag10_mag",
    "photometry.model_noise_sky_at_mag12_mag",
    "photometry.model_noise_sky_at_mag14_mag",
    "photometry.noise_model_star_count",
    "photometry.position_only_star_count",
    "photometry.saturated_points_removed_count",
    "photometry.scintillation_coefficient",
    "photometry.scintillation_not_measured_sessions_count",
    "photometry.scintillation_term_median_mag",
    "photometry.session_tie_spread_worst_fraction",
    "photometry.sessions_tied_count",
    "photometry.sessions_untied_count",
    "photometry.simbad_named_star_count",
    "photometry.stars_found_count",
    "photometry.stars_processed_count",
    "photometry.stars_with_light_curve_scatter_count",
    "photometry.stars_with_saturated_points_removed_count",
    "photometry.target_light_curve_amplitude_mag",
    "photometry.target_phase_coverage_fraction",
    "photometry.unresolved_star_count",
    "photometry.variability_call_margin",
    "photometry.window_alias_1_frequency_per_day",
    "photometry.window_alias_1_power_fraction",
    "photometry.window_alias_2_frequency_per_day",
    "photometry.window_alias_2_power_fraction",
    "photometry.window_alias_3_frequency_per_day",
    "photometry.window_alias_3_power_fraction",
    "spectroscopy.ambiguous_classification_count",
    "spectroscopy.catalog_matched_star_count",
    "spectroscopy.catalog_type_steps_apart",
    "spectroscopy.colour_difference_mag",
    "spectroscopy.dispersion_angle_first_star_deg",
    "spectroscopy.gaia_xp_band_4200_5000_median_ratio",
    "spectroscopy.gaia_xp_band_4200_5000_scatter",
    "spectroscopy.gaia_xp_band_4200_5000_star_count",
    "spectroscopy.gaia_xp_band_5000_6000_median_ratio",
    "spectroscopy.gaia_xp_band_5000_6000_scatter",
    "spectroscopy.gaia_xp_band_5000_6000_star_count",
    "spectroscopy.gaia_xp_band_6000_7000_median_ratio",
    "spectroscopy.gaia_xp_band_6000_7000_scatter",
    "spectroscopy.gaia_xp_band_6000_7000_star_count",
    "spectroscopy.gaia_xp_band_7000_8000_median_ratio",
    "spectroscopy.gaia_xp_band_7000_8000_scatter",
    "spectroscopy.gaia_xp_band_7000_8000_star_count",
    "spectroscopy.gaia_xp_compared_star_count",
    "spectroscopy.gaia_xp_median_absolute_slope_percent_per_1000_angstrom",
    "spectroscopy.gaia_xp_median_slope_percent_per_1000_angstrom",
    "spectroscopy.gaia_xp_residual_rms_fraction",
    "spectroscopy.gaia_xp_slope_percent_per_kiloangstrom",
    "spectroscopy.gaia_xp_wavelength_shift_angstrom",
    "spectroscopy.luminosity_class_uncertain",
    "spectroscopy.poor_match_classification_count",
    "spectroscopy.position_only_star_count",
    "spectroscopy.raw_frame_dar_along_dispersion_angstrom",
    "spectroscopy.raw_frame_target_altitude_deg",
    "spectroscopy.raw_frame_zero_order_saturated_fraction",
    "spectroscopy.resolution_measured",
    "spectroscopy.second_order_risky_fraction",
    "spectroscopy.signal_to_noise_post_hoc",
    "spectroscopy.skipped_no_trail_star_count",
    "spectroscopy.skipped_unidentified_star_count",
    "spectroscopy.stage_post_processing_catalog_type_steps_apart",
    "spectroscopy.stage_post_processing_colour_difference_mag",
    "spectroscopy.stage_post_processing_gaia_xp_residual_rms_fraction",
    "spectroscopy.stage_post_processing_gaia_xp_slope_percent_per_1000_angstrom",
    "spectroscopy.stage_post_processing_gaia_xp_wavelength_shift_angstrom",
    "spectroscopy.stage_post_processing_rms_gap_to_second_best",
    "spectroscopy.stage_post_processing_spectrum_count",
    "spectroscopy.stage_pre_processing_chromatic_defocus_ratio",
    "spectroscopy.stage_pre_processing_measured_vs_stored_line_spread_ratio_halpha",
    "spectroscopy.stage_pre_processing_median_snr_per_resolution_element",
    "spectroscopy.stage_pre_processing_resolution_element_angstrom",
    "spectroscopy.stage_pre_processing_signal_to_noise",
    "spectroscopy.stage_pre_processing_snr_at_classifying_lines",
    "spectroscopy.stage_pre_processing_snr_below_5_fraction",
    "spectroscopy.stage_pre_processing_snr_estimate_ratio",
    "spectroscopy.stage_pre_processing_spectrum_count",
    "spectroscopy.stage_pre_processing_trail_fwhm_blue_px",
    "spectroscopy.stage_pre_processing_trail_fwhm_red_px",
    "spectroscopy.stage_pre_processing_valid_fraction",
    "spectroscopy.stage_pre_processing_wavelength_zero_point_line_count",
    "spectroscopy.stage_pre_processing_wavelength_zero_point_offset_angstrom",
    "spectroscopy.stage_pre_processing_wavelength_zero_point_signed_offset_angstrom",
    "spectroscopy.stage_pre_processing_wavelength_zero_point_uncertainty_angstrom",
    "spectroscopy.stage_pre_processing_zero_order_saturated_fraction",
    "spectroscopy.stage_processing_best_feature_p_value",
    "spectroscopy.stage_processing_best_template_reduced_chi_square",
    "spectroscopy.stage_processing_classification_rms",
    "spectroscopy.stage_processing_dereddening_type_shift_steps",
    "spectroscopy.stage_processing_ebv_used_mag",
    "spectroscopy.stage_processing_emission_lines_detected_count",
    "spectroscopy.stage_processing_halpha_equivalent_width_angstrom",
    "spectroscopy.stage_processing_hbeta_equivalent_width_angstrom",
    "spectroscopy.stage_processing_inconclusive_feature_count",
    "spectroscopy.stage_processing_median_equivalent_width_relative_error_fraction",
    "spectroscopy.stage_processing_rms_gap_to_next_class",
    "spectroscopy.stage_processing_rms_gap_to_second_best",
    "spectroscopy.stage_processing_second_order_max_blue_to_red_ratio",
    "spectroscopy.stage_processing_second_order_risky_fraction",
    "spectroscopy.stage_processing_significant_feature_count",
    "spectroscopy.stage_processing_spectrum_count",
    "spectroscopy.stage_processing_synthetic_b_minus_v_mag",
    "spectroscopy.stage_raw_frame_contaminated_sky_fraction",
    "spectroscopy.stage_raw_frame_dar_across_dispersion_px",
    "spectroscopy.stage_raw_frame_dar_along_dispersion_angstrom",
    "spectroscopy.stage_raw_frame_median_trail_width_px",
    "spectroscopy.stage_raw_frame_parallactic_to_dispersion_angle_deg",
    "spectroscopy.stage_raw_frame_peak_above_sky_adu",
    "spectroscopy.stage_raw_frame_spectrum_count",
    "spectroscopy.stage_raw_frame_streak_tilt_deg",
    "spectroscopy.stage_raw_frame_target_altitude_deg",
    "spectroscopy.stage_raw_frame_valid_fraction",
    "spectroscopy.stage_raw_frame_zero_order_saturated_fraction",
    "spectroscopy.synthetic_colour_measured",
    "spectroscopy.trail_width_median_px",
    "spectroscopy.unresolved_star_count",
    "spectroscopy.valid_sample_fraction",
    "spectroscopy.wavelength_scale_applied_count",
    "spectroscopy.wavelength_scale_correlation_spectrum_count",
    "spectroscopy.wavelength_scale_rms_after_correction_angstrom",
    "spectroscopy.wavelength_scale_rms_before_correction_angstrom",
    "spectroscopy.wavelength_scale_saturation_correlation",
    "spectroscopy.wavelength_scale_spectrum_count",
    "spectroscopy.zero_order_saturated_max_fraction",
    "stacking.background_plane_fit_rms_fraction",
    "stacking.background_radial_fit_rms_fraction",
    "stacking.background_radial_fraction",
    "stacking.background_range_fraction",
    "stacking.background_sky_level_stack_unit",
    "stacking.background_spread_fraction",
    "stacking.background_tilt_angle_deg",
    "stacking.background_tilt_fraction",
    "stacking.background_tilt_position_angle_deg",
    "stacking.bias_unique_frame_count",
    "stacking.dark_unique_frame_count",
    "stacking.duration_s",
    "stacking.effective_time_read_noise_s",
    "stacking.empty_aperture_noise_size_exponent",
    "stacking.expected_noise_aperture_area_px",
    "stacking.expected_noise_scale_stack_unit_per_adu",
    "stacking.expected_read_noise_stack_unit",
    "stacking.expected_sky_level_stack_unit",
    "stacking.expected_sky_noise_stack_unit",
    "stacking.flat_dust_shadow_count",
    "stacking.flat_light_best_correlation",
    "stacking.flat_light_best_rotation_deg",
    "stacking.flat_light_best_shift_x_px",
    "stacking.flat_light_best_shift_y_px",
    "stacking.flat_light_correlation_outside_shadows",
    "stacking.flat_light_displaced_correlation_std",
    "stacking.flat_light_dust_correlation_at_zero_offset",
    "stacking.flat_light_search_excess_sigmas",
    "stacking.flat_noise_after_smoothing_fraction",
    "stacking.flat_smoothing_sigma_px",
    "stacking.frames_accepted_count",
    "stacking.frames_excluded_for_background_count",
    "stacking.frames_excluded_for_gain_count",
    "stacking.frames_submitted_count",
    "stacking.group_alignment_shift_px",
    "stacking.group_brightest_star_peak_above_sky_adu",
    "stacking.group_clip_ceiling_adu",
    "stacking.group_clipped_frame_count",
    "stacking.group_frames_submitted_count",
    "stacking.group_gain_bright_end_ratio",
    "stacking.group_gain_disagreement_fraction",
    "stacking.group_gain_mid_range",
    "stacking.group_linearity_limit_adu",
    "stacking.group_peak_estimated_frame_count",
    "stacking.group_raw_sky_level_adu",
    "stacking.half_fine_scale_difference_variance_stack_unit_squared",
    "stacking.half_shared_fine_scale_covariance_stack_unit_squared",
    "stacking.half_shared_fine_scale_reference_correction_stack_unit_squared",
    "stacking.half_shared_fine_scale_rms_stack_unit",
    "stacking.half_shared_fine_scale_variance_ratio",
    "stacking.light_dust_split_half_correlation",
    "stacking.night_weight_fraction",
    "stacking.noise_difference_without_night",
    "stacking.noise_without_night",
    "stacking.odd_even_difference_even_effective_frame_count",
    "stacking.odd_even_difference_odd_effective_frame_count",
    "stacking.odd_even_difference_reference_flux_stack_unit",
    "stacking.odd_even_difference_shared_frame_even_weight_fraction",
    "stacking.odd_even_difference_shared_frame_odd_weight_fraction",
    "stacking.registration_drift_direction_deg",
    "stacking.registration_drift_extent_px",
    "stacking.registration_drift_rate_px_per_hour",
    "stacking.registration_reference_star_count",
    "stacking.registration_step_after_drift_median_px",
    "stacking.registration_step_degenerate_count",
    "stacking.registration_step_jump_count",
    "stacking.registration_step_mad_px",
    "stacking.registration_step_median_px",
    "stacking.saturated_pixel_fraction",
    "stacking.stack_sky_level_stack_unit",
    "stacking.subset_expected_noise_ratio",
    "stacking.walking_noise_across_drift_correlation",
    "stacking.walking_noise_along_drift_correlation",
    "stacking.walking_noise_correlation_excess",
)
"""The metrics that issue #214 removed. Their stored rows are deleted."""


DROPPED_TARGET_COLUMNS = (
    "image_type",
    "ra",
    "dec",
    "field_of_view",
    "main_camera",
    "main_scope",
    "exposure_s",
    "asteroid_detection_json",
)
"""The columns of ``targets`` that version 5 does not have."""

_KEPT_FRAME_COLUMNS = (
    'frame_key, target_key, position, path, configuration_id, exposure_s, filter, gain, "offset", binning, '
    "focal_length_mm, pixel_scale_arcsec, sensor_temperature_c, focuser_position, focuser_temperature_c, "
    "altitude_deg, azimuth_deg, airmass, pier_side, file_size, file_modified_ns, header_fields_version, "
    "quality_measured_file_size, quality_measured_file_modified_ns, quality_measured_metric_set"
)
"""The columns of ``frames`` that keep their name and their values."""

_OLD_QUALITY_KEYS = {
    "starWidthPx": "registrationFwhmXPx",
    "starRoundness": "registrationRoundness",
    "skyLevelAdu": "backgroundLevel",
    "saturatedFraction": "saturatedPixelFraction",
    "skyLevelMethod": "backgroundLevelMethod",
    "saturatedFractionLimitAdu": "saturatedPixelFractionLimitAdu",
}
"""The version 4 name of each key of ``frames.quality_json`` that changed.
The keys that are in neither list are dropped: nothing reads them."""

_NAN_FIELD_GROUPS = {
    "exposureS": "capture.exposure_s",
    "focalLengthMm": "capture.focal_length_mm",
    "pixelScaleArcsec": "capture.pixel_scale_arcsec",
    "sensorTemperatureC": "capture.sensor_temperature_c",
    "focuserTemperatureC": "capture.focuser_temperature_c",
    "altitudeDeg": "pointing.altitude_deg",
    "azimuthDeg": "pointing.azimuth_deg",
    "airmass": "pointing.airmass",
}
"""Where a number that is not a number (NaN) is now. ``extra_json`` holds
those, since a column cannot."""


@dataclass
class MigrationPlan:
    """What the move would do, worked out from the version 4 database.

    Attributes
    ----------
    stack_job_ids : `dict` [`int`, `str`]
        The job id each stack gets, by the stack's row key. Stacks that keep
        an empty job id are left out.
    stack_times : `dict` [`int`, `float`]
        The mid-exposure time each stack gets, by the stack's row key. Stacks
        whose frames are not known are left out.
    stack_count : `int`
        The stacks in the library.
    from_summary_count : `int`
        Stacks filled from their own stacking summary.
    from_quality_count : `int`
        Stacks filled from their stacking quality rows.
    job_gone_count : `int`
        Stacks that name a job which is no longer in the job list.
    unknown_count : `int`
        Stacks for which the library records no job.
    job_list_found : `bool`
        `False` when there is no job database, so every job counts as gone.
    found_configurations : `dict` [`int`, `str`]
        The configuration id found for each stack that named none, by the
        stack's row key.
    no_configuration_count : `int`
        Stacks that keep an empty configuration.
    asteroid_results : `dict` [`int`, `dict`]
        The asteroid result (``candidates`` and ``qualitySummary``) each
        searched stack gets, by the stack's row key.
    dropped_candidates : `dict` [`str`, `int`]
        The asteroid candidates that are dropped, by target id.
    placeholder_targets : `list` [`str`]
        The targets whose position was never set, so it is emptied.
    shape_count : `int`
        The targets that get a width and an angle from the offline catalogs.
    galaxy_shapes_found, nebula_shapes_found : `bool`
        `False` when the catalog file with the shapes of galaxies (OpenNGC) or
        of nebulae (Stellarium) is not on the disk. Those targets then keep an
        empty width and angle.
    cut_row_count : `int`
        The stored rows of the removed metrics.
    frame_count : `int`
        The frames in the library. Each one is written in the new form.
    unnamed_camera_count : `int`
        The frames whose camera is ``"Unknown"``, which becomes empty.
    kept_counts : `dict` [`str`, `int`]
        The row count each table has after the move.
    """

    stack_job_ids: dict[int, str] = field(default_factory=dict)
    stack_times: dict[int, float] = field(default_factory=dict)
    stack_count: int = 0
    from_summary_count: int = 0
    from_quality_count: int = 0
    job_gone_count: int = 0
    unknown_count: int = 0
    job_list_found: bool = True
    found_configurations: dict[int, str] = field(default_factory=dict)
    no_configuration_count: int = 0
    asteroid_results: dict[int, dict[str, Any]] = field(default_factory=dict)
    dropped_candidates: dict[str, int] = field(default_factory=dict)
    placeholder_targets: list[str] = field(default_factory=list)
    shape_count: int = 0
    galaxy_shapes_found: bool = True
    nebula_shapes_found: bool = True
    cut_row_count: int = 0
    frame_count: int = 0
    unnamed_camera_count: int = 0
    kept_counts: dict[str, int] = field(default_factory=dict)


@dataclass
class MigrationReport:
    """The result of `migrate_library`.

    Attributes
    ----------
    plan : `MigrationPlan`
        What was (or would be) done.
    applied : `bool`
        `True` when the library was changed; `False` for a dry run.
    backup_folder : `str` or `None`
        The folder that holds the database backup, after an apply.
    """

    plan: MigrationPlan
    applied: bool = False
    backup_folder: str | None = None


def _open_read_only(database_path: str) -> sqlite3.Connection:
    """Open a database for reading only.

    Parameters
    ----------
    database_path : `str`
        The database file.

    Returns
    -------
    connection : `sqlite3.Connection`
        The connection.
    """
    return sqlite3.connect(f"file:{quote(database_path)}?mode=ro", uri=True, timeout=30.0)


def _has_table(connection: sqlite3.Connection, table: str) -> bool:
    """Say whether a database has a table.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection.
    table : `str`
        The table's name.

    Returns
    -------
    found : `bool`
        `True` when the table exists.
    """
    row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    ).fetchone()
    return row is not None


def _require_source_version(connection: sqlite3.Connection, database_path: str) -> None:
    """Refuse a database that is not in layout version 4.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection.
    database_path : `str`
        The database file, for the message.

    Raises
    ------
    LibrarySchemaError
        If the database is in another layout (version 5 means the move was
        already made).
    """
    version = library_schema_version(connection)
    if version != SOURCE_LAYOUT_VERSION:
        raise LibrarySchemaError(
            f"The library database {database_path} uses storage layout version {version}; the move to "
            f"version {LIBRARY_SCHEMA_VERSION} needs version {SOURCE_LAYOUT_VERSION}.",
            details={"database": database_path, "version": version},
        )


def _known_job_ids(log_database_path: str) -> set[str] | None:
    """Read the ids of the jobs still in the job list.

    Parameters
    ----------
    log_database_path : `str`
        The database that holds the job list (``astrometrics_log.db``).

    Returns
    -------
    job_ids : `set` [`str`] or `None`
        The ids, or `None` when there is no job list to read.
    """
    if not os.path.isfile(log_database_path):
        return None
    connection = _open_read_only(log_database_path)
    try:
        if not _has_table(connection, "processing_jobs"):
            return None
        return {str(row[0]) for row in connection.execute("SELECT id FROM processing_jobs")}
    finally:
        connection.close()


def _summary_job_id(quality_json: str) -> str:
    """Read the job a stack's stacking summary names.

    Parameters
    ----------
    quality_json : `str`
        The stack's stored quality summaries.

    Returns
    -------
    job_id : `str`
        The job id, or ``""`` when the summary names none.
    """
    try:
        stacking = json.loads(quality_json).get("stacking") or {}
    except ValueError, AttributeError:
        return ""
    return str(stacking.get("provenanceActivityId") or "")


def _summary_frame_count(quality_json: str) -> float | None:
    """Read how many frames a stack's stacking summary says it holds.

    Parameters
    ----------
    quality_json : `str`
        The stack's stored quality summaries.

    Returns
    -------
    count : `float` or `None`
        The number, or `None` when there is no stacking summary.
    """
    try:
        return json.loads(quality_json)["stacking"]["stackingMetrics"]["framesStacked"]
    except ValueError, KeyError, TypeError:
        return None


def _making_run(
    connection: sqlite3.Connection, subject_id: str, summary_job_id: str
) -> tuple[str, str, float | None] | None:
    """Find the quality rows of the run that made a stack.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        A connection to the library database.
    subject_id : `str`
        The stack's quality subject, ``<target id>/<file name>``.
    summary_job_id : `str`
        The job the stack's summary names, or ``""``. When it is given, only
        that run's rows count; otherwise the newest rows do.

    Returns
    -------
    run : `tuple` [`str`, `str`, `float` or `None`] or `None`
        The run id, the job id (``""`` when none) and the number of frames
        stacked, or `None` when there are no such rows.
    """
    if not _has_table(connection, "quality_measurements"):
        return None
    row = connection.execute(
        "SELECT run_id, job_id, value FROM quality_measurements WHERE subject_id = ? "
        "AND subject_level = 'stack' AND metric = ? AND (? = '' OR run_id = ?) "
        "ORDER BY measured_at DESC, row_id DESC LIMIT 1",
        (subject_id, _STACK_MADE_METRIC, summary_job_id, summary_job_id),
    ).fetchone()
    return (str(row[0]), str(row[1] or ""), row[2]) if row else None


def _stack_time(
    connection: sqlite3.Connection, run_id: str, frame_count: float, stack: sqlite3.Row
) -> float | None:
    """Work out when the frames of a stack were taken.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        A connection to the library database.
    run_id : `str`
        The run that made the stack.
    frame_count : `float`
        How many frames that run says it stacked.
    stack : `sqlite3.Row`
        The stack's row, with its target's id.

    Returns
    -------
    timestamp : `float` or `None`
        The exposure-weighted middle of the member frames' exposures, or
        `None` when the library does not know all of them.
    """
    members = {
        str(row[0])
        for row in connection.execute(
            "SELECT subject_id FROM quality_measurements WHERE run_id = ? AND subject_level = 'frame' "
            "AND metric = ?",
            (run_id, _MEMBER_METRIC),
        )
    }
    # One job can make several stacks, so the camera and filter narrow its
    # frames to this stack's.
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    frames = [
        (row["timestamp"], row["exposure_s"])
        for row in cursor.execute(
            "SELECT path, filter, camera, timestamp, exposure_s FROM frames WHERE target_key = ?",
            (stack["target_key"],),
        )
        if row["camera"] == stack["camera"]
        and (not stack["filter"] or row["filter"] == stack["filter"])
        and frame_subject_id(row["path"], stack["target_id"]) in members
    ]
    if len(frames) != frame_count:
        return None
    return mid_exposure_timestamp(frames)


def _plan_stack_keys(connection: sqlite3.Connection, plan: MigrationPlan, stacks: list[sqlite3.Row]) -> None:
    """Find a configuration for the stacks that name none, and check the keys.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        A connection to the version 4 database.
    plan : `MigrationPlan`
        The plan to fill in.
    stacks : `list` [`sqlite3.Row`]
        Every stack, with its target's id.

    Raises
    ------
    StorageError
        If a stack has a filter the library does not know, or two stacks of a
        target would have the same configuration and filter.
    """
    ids_by_key: dict[str, list[str]] = {}
    if _has_table(connection, "observatory_configurations"):
        for row in connection.execute("SELECT configuration_key, id FROM observatory_configurations"):
            ids_by_key.setdefault(row[0], []).append(row[1])
    known_filters = {"", *(str(known) for known in FilterType)}
    seen: set[tuple[str, str, str]] = set()
    problems = []
    for stack in stacks:
        configuration_id = stack["configuration_id"] or ""
        found = ids_by_key.get(stack["configuration_key"], [])
        if not configuration_id and len(found) == 1:
            configuration_id = plan.found_configurations[int(stack["stack_key"])] = found[0]
        if not configuration_id:
            plan.no_configuration_count += 1
        name = f"{stack['target_id']}, {stack['configuration_key'] or 'no setup'}, {stack['filter']!r}"
        if stack["filter"] not in known_filters:
            problems.append(f"unknown filter: {name}")
        key = (stack["target_id"], configuration_id, stack["filter"])
        if key in seen:
            problems.append(f"a second stack with the same configuration and filter: {name}")
        seen.add(key)
    if problems:
        raise StorageError(
            "These stacks cannot be moved: " + "; ".join(problems), details={"problems": problems}
        )


def _plan_asteroids(connection: sqlite3.Connection, plan: MigrationPlan, stacks: list[sqlite3.Row]) -> None:
    """Find the stack each target's asteroid result belongs to.

    The result's summary names the searched image by the id
    `astrometricslib.pipelines.shared.provenance_recording` gives it: the
    target's id and a hash of the image's path.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        A connection to the version 4 database.
    plan : `MigrationPlan`
        The plan to fill in.
    stacks : `list` [`sqlite3.Row`]
        Every stack, with its target's id.
    """
    stack_keys = {
        f"entity:stack-image:{stack['target_id']}:"
        f"{hashlib.sha256(stack['stacked_image'].encode()).hexdigest()[:12]}": int(stack["stack_key"])
        for stack in stacks
        if stack["stacked_image"]
    }
    for target_id, text in connection.execute("SELECT id, asteroid_detection_json FROM targets"):
        result = json.loads(text)
        candidates = result.get("candidates") or []
        summary = result.get("qualitySummary")
        stack_key = stack_keys.get((summary or {}).get("upstreamEntityId") or "")
        if stack_key is not None:
            plan.asteroid_results[stack_key] = result
        elif candidates:
            plan.dropped_candidates[target_id] = len(candidates)


def _plan_positions(connection: sqlite3.Connection) -> list[str]:
    """Find the targets whose position was never set.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        A connection to the version 4 database.

    Returns
    -------
    target_ids : `list` [`str`]
        The targets at exactly 0, 0, where a new target used to start.

    Raises
    ------
    StorageError
        If a target's position is only stored as text, because that text goes.
    """
    rows = connection.execute(
        "SELECT id, ra, dec, ra_deg, dec_deg FROM targets ORDER BY target_key"
    ).fetchall()
    unread = [f"{row[0]}: {row[1]}, {row[2]}" for row in rows if row[3] is None or row[4] is None]
    if unread:
        raise StorageError(
            "The position of these targets cannot be read. Correct or delete it first: " + "; ".join(unread),
            details={"problems": unread},
        )
    # ruff: ignore[float-equality-comparison] -- the placeholder is exactly 0, 0
    return [str(row[0]) for row in rows if row[3] == 0.0 and row[4] == 0.0]


def _plan_frames(connection: sqlite3.Connection, plan: MigrationPlan) -> None:
    """Count the frames, and check that each one is a light frame.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        A connection to the version 4 database.
    plan : `MigrationPlan`
        The plan to fill in.

    Raises
    ------
    StorageError
        If a target lists a calibration frame, because a frame no longer
        says what kind it is.
    """
    plan.frame_count = connection.execute("SELECT COUNT(*) FROM frames").fetchone()[0]
    plan.unnamed_camera_count = connection.execute(
        "SELECT COUNT(*) FROM frames WHERE camera IN ('', 'Unknown')"
    ).fetchone()[0]
    others = [
        str(row[0]) for row in connection.execute("SELECT path FROM frames WHERE UPPER(role) != 'LIGHT'")
    ]
    if others:
        raise StorageError(
            f"{len(others)} frames in the targets are not light frames. Remove them from their target first: "
            + "; ".join(others[:5]),
            details={"problems": others},
        )


def _frame_quality_text(measurements_json: str) -> str:
    """Write a frame's version 4 measurements under their new names.

    Parameters
    ----------
    measurements_json : `str`
        The stored ``measurements_json``.

    Returns
    -------
    quality_json : `str`
        The text of ``quality_json``, as a save of the frame would write it.
    """
    old = json.loads(measurements_json)
    values = {key: old.get(_OLD_QUALITY_KEYS.get(key, key)) for key, _ in FRAME_QUALITY_KEYS}
    return safe_json_dumps({key: value for key, value in values.items() if value is not None})


def _frame_extra_text(extra_json: str) -> str | None:
    """Write a frame's NaN values under their new names.

    Parameters
    ----------
    extra_json : `str`
        The stored ``extra_json``.

    Returns
    -------
    extra_json : `str` or `None`
        The new text, or `None` when nothing is left in it.
    """
    old = json.loads(extra_json)
    kept = {name: old[key] for key, name in _NAN_FIELD_GROUPS.items() if key in old}
    return safe_json_dumps(kept) if kept else None


def _rebuild_frames(connection: sqlite3.Connection) -> None:
    """Build the ``frames`` table again in the version 5 form.

    Exposure, offset and camera may be empty now, which only a new table can
    allow. The rows keep their row keys, so the light-curve points still point
    at them.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        The connection whose transaction holds the move.
    """
    connection.create_function("frame_quality_text", 1, _frame_quality_text, deterministic=True)
    connection.create_function("frame_extra_text", 1, _frame_extra_text, deterministic=True)
    connection.execute("CREATE TABLE frames_version_4 AS SELECT * FROM frames")
    connection.execute("DROP TABLE frames")
    create_frames_table(connection)
    connection.execute(
        # ruff: ignore[suspicious-sql-string-construction] -- constant column names
        f"INSERT INTO frames ({_KEPT_FRAME_COLUMNS}, started_at, camera, quality_json, extra_json) "
        f"SELECT {_KEPT_FRAME_COLUMNS}, timestamp, "
        "CASE WHEN camera IN ('', 'Unknown') THEN NULL ELSE camera END, "
        "frame_quality_text(measurements_json), "
        "CASE WHEN extra_json IS NULL THEN NULL ELSE frame_extra_text(extra_json) END FROM frames_version_4"
    )
    connection.execute("DROP TABLE frames_version_4")


def plan_migration(connection: sqlite3.Connection, log_database_path: str) -> MigrationPlan:
    """Work out what every stack gets, and which rows go.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        A connection to the version 4 database (read-only is enough).
    log_database_path : `str`
        The database that holds the job list.

    Returns
    -------
    plan : `MigrationPlan`
        The changes and the counts.

    Notes
    -----
    Raises `StorageError` if a stack cannot be moved (see
    `_plan_stack_keys`), a target's position cannot be read (see
    `_plan_positions`), or a target lists a calibration frame (see
    `_plan_frames`).
    """
    known_jobs = _known_job_ids(log_database_path)
    plan = MigrationPlan(kept_counts=table_row_counts(connection), job_list_found=known_jobs is not None)
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    rows = cursor.execute(
        "SELECT s.*, t.id AS target_id FROM stacks s JOIN targets t USING (target_key) ORDER BY s.stack_key"
    ).fetchall()
    plan.stack_count = len(rows)
    _plan_stack_keys(connection, plan, rows)
    _plan_asteroids(connection, plan, rows)
    plan.placeholder_targets = _plan_positions(connection)
    plan.shape_count = len(find_target_shapes(connection))
    plan.galaxy_shapes_found = get_openngc_catalog() is not None
    plan.nebula_shapes_found = get_stellarium_nebulae() is not None
    _plan_frames(connection, plan)
    if _has_table(connection, "quality_measurements"):
        plan.cut_row_count = connection.execute(
            "SELECT COUNT(*) FROM quality_measurements WHERE metric IN (SELECT value FROM json_each(?))",
            (json.dumps(CUT_METRICS),),
        ).fetchone()[0]
        plan.kept_counts["quality_measurements"] -= plan.cut_row_count
    for stack in rows:
        stack_key = int(stack["stack_key"])
        summary_job_id = _summary_job_id(stack["quality_json"])
        subject_id = f"{stack['target_id']}/{os.path.basename(stack['stacked_image'])}"
        run = _making_run(connection, subject_id, summary_job_id) if stack["stacked_image"] else None
        # Rows that count another number of frames than the stack's summary
        # belong to an older stack.
        summary_count = _summary_frame_count(stack["quality_json"])
        if run is not None and run[2] is not None and summary_count in (None, run[2]):
            time = _stack_time(connection, run[0], run[2], stack)
            if time is not None:
                plan.stack_times[stack_key] = time
        job_id = summary_job_id or (run[1] if run else "")
        from_summary = bool(summary_job_id)
        if not job_id:
            plan.unknown_count += 1
        elif job_id not in (known_jobs or set()):
            plan.job_gone_count += 1
        else:
            plan.stack_job_ids[stack_key] = job_id
            if from_summary:
                plan.from_summary_count += 1
            else:
                plan.from_quality_count += 1
    return plan


def _apply_changes(connection: sqlite3.Connection, plan: MigrationPlan) -> None:
    """Make every change of the move inside the open transaction.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        The connection whose transaction holds the move.
    plan : `MigrationPlan`
        The plan read from this database.
    """
    # A table's key can be changed only by building the table again. The rows
    # keep their row keys, so the spectra and detections still point at them.
    connection.execute("CREATE TABLE stacks_version_4 AS SELECT * FROM stacks")
    connection.execute("DROP TABLE stacks")
    create_stacks_table(connection)
    connection.execute(
        "INSERT INTO stacks (stack_key, target_key, position, configuration_id, filter, stacked_image, "
        "quality_json, extra_json) SELECT stack_key, target_key, position, COALESCE(configuration_id, ''), "
        "filter, stacked_image, quality_json, extra_json FROM stacks_version_4"
    )
    connection.execute("DROP TABLE stacks_version_4")
    connection.executemany(
        "UPDATE stacks SET configuration_id = ? WHERE stack_key = ?",
        [(configuration_id, stack_key) for stack_key, configuration_id in plan.found_configurations.items()],
    )
    for stack_key, result in plan.asteroid_results.items():
        quality = json.loads(
            connection.execute(
                "SELECT quality_json FROM stacks WHERE stack_key = ?", (stack_key,)
            ).fetchone()[0]
        )
        quality["asteroids"] = result.get("qualitySummary")
        connection.execute(
            "UPDATE stacks SET asteroids_json = ?, quality_json = ? WHERE stack_key = ?",
            (json.dumps(result.get("candidates") or []), json.dumps(quality), stack_key),
        )
    connection.executemany(
        "UPDATE targets SET ra_deg = NULL, dec_deg = NULL WHERE id = ?",
        [(target_id,) for target_id in plan.placeholder_targets],
    )
    for column in DROPPED_TARGET_COLUMNS:
        connection.execute(f"ALTER TABLE targets DROP COLUMN {column}")
    for column in ("minor_axis_arcmin", "position_angle_deg"):
        connection.execute(f"ALTER TABLE targets ADD COLUMN {column} REAL")
    fill_target_shapes(connection)
    if plan.cut_row_count:
        connection.execute(
            "DELETE FROM quality_measurements WHERE metric IN (SELECT value FROM json_each(?))",
            (json.dumps(CUT_METRICS),),
        )
        bump_data_version(connection, QUALITY_KIND)
    connection.executemany(
        "UPDATE stacks SET mid_exposure_timestamp = ? WHERE stack_key = ?",
        [(time, stack_key) for stack_key, time in plan.stack_times.items()],
    )
    connection.executemany(
        "UPDATE stacks SET job_id = ? WHERE stack_key = ?",
        [(job_id, stack_key) for stack_key, job_id in plan.stack_job_ids.items()],
    )
    _rebuild_frames(connection)
    connection.execute("DELETE FROM library_schema")
    connection.execute("INSERT INTO library_schema (version) VALUES (?)", (LIBRARY_SCHEMA_VERSION,))
    bump_data_version(connection, TARGETS_KIND)


def _check_result(connection: sqlite3.Connection, plan: MigrationPlan) -> None:
    """Check the changed database before the move is committed.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        The connection whose transaction holds the move.
    plan : `MigrationPlan`
        The plan that was applied.

    Raises
    ------
    StorageError
        If a table's row count is not the planned one, a spectrum or a
        detection lost its stack, a light-curve point lost its frame, or
        SQLite's own check fails.
    """
    after = table_row_counts(connection)
    problems = [
        f"{name}: expected {count} rows, found {after.get(name)}"
        for name, count in plan.kept_counts.items()
        if name not in ("data_versions", "library_schema") and after.get(name) != count
    ]
    lost = connection.execute(
        "SELECT (SELECT COUNT(*) FROM spectra WHERE stack_key NOT IN (SELECT stack_key FROM stacks)) "
        "+ (SELECT COUNT(*) FROM stack_detections WHERE stack_key NOT IN (SELECT stack_key FROM stacks))"
    ).fetchone()[0]
    if lost:
        problems.append(f"{lost} spectra or detections have no stack")
    lost = connection.execute(
        "SELECT COUNT(*) FROM photometry_measurements WHERE frame_key NOT IN (SELECT frame_key FROM frames)"
    ).fetchone()[0]
    if lost:
        problems.append(f"{lost} light-curve points have no frame")
    result = [row[0] for row in connection.execute("PRAGMA quick_check").fetchall()]
    if result != ["ok"]:
        problems.append(f"SQLite's check failed: {result[:3]}")
    if problems:
        raise StorageError(
            "The changed library does not hold what the plan says: " + "; ".join(problems),
            details={"problems": problems},
        )


def migrate_library(
    database_path: str, log_database_path: str, *, apply: bool = False, backup_root: str | None = None
) -> MigrationReport:
    """Report, or make, the move to storage layout version 5.

    Parameters
    ----------
    database_path : `str`
        The library database (``astrometrics.db``).
    log_database_path : `str`
        The database that holds the job list (``astrometrics_log.db``). It is
        only read.
    apply : `bool`, optional
        Make the move. Without it the call only works out the plan.
    backup_root : `str`, optional
        The folder to back up into. The local backup folder when omitted.

    Returns
    -------
    report : `MigrationReport`
        The plan, and after an apply the backup folder.

    Raises
    ------
    StorageError
        If another program has the library open, the backup or a check
        fails. The library is left as it was. A database that is not in
        layout version 4 (one already moved, for example) raises a
        `LibrarySchemaError`.
    """
    if not os.path.exists(database_path):
        raise StorageError(
            f"There is no library database at {database_path}.", details={"database": database_path}
        )
    if not apply:
        connection = _open_read_only(database_path)
        try:
            _require_source_version(connection, database_path)
            return MigrationReport(plan=plan_migration(connection, log_database_path))
        finally:
            connection.close()

    # Claim before the first change, so a refused move leaves all as it was.
    claim_library()
    connection = sqlite3.connect(database_path, timeout=LOCK_WAIT_SECONDS)
    connection.isolation_level = None
    try:
        try:
            mode = str(connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0]).lower()
        except sqlite3.OperationalError:
            mode = "locked"
        if mode != "delete":
            raise StorageError(
                f"Another program has the library database {database_path} open. Stop the app and the "
                "scripts that use it, then try again.",
                details={"database": database_path, "journal_mode": mode},
            )
        connection.execute("PRAGMA foreign_keys=OFF")
        try:
            connection.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as error:
            raise StorageError(
                f"Another program is writing to the library database {database_path}. Stop it and try again.",
                details={"database": database_path},
            ) from error
        _require_source_version(connection, database_path)
        plan = plan_migration(connection, log_database_path)
        report = MigrationReport(plan=plan, applied=True)
        report.backup_folder = backup_database_into_folder(database_path, backup_root, "library-v5")
        _apply_changes(connection, plan)
        _check_result(connection, plan)
        connection.execute("COMMIT")
    finally:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        connection.close()
    forget_checked_databases()
    logger.info(
        "Library %s is now in storage layout version %s: %s of %s stacks have the job that made them.",
        database_path,
        LIBRARY_SCHEMA_VERSION,
        len(plan.stack_job_ids),
        plan.stack_count,
    )
    return report
