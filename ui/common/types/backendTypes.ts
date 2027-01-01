/**
 * @fileoverview Auto-generated TypeScript interfaces from Pydantic models,
 * and the backend's public interface (its RPC methods and routes).
 */

/**
 * Optical filter or spectroscopy accessory used to capture a frame.
 *
 * Notes
 * -----
 * ``LUMINANCE``, ``RED``, ``GREEN``, and ``BLUE`` are separate
 * members (not true Python Enum aliases, since their values differ
 * from ``L``, ``R``, ``G``, and ``B``) kept so that FITS headers
 * written by capture software using the full color-name spelling
 * still resolve to a matching filter.
 */
export enum FilterType {
  L = "L",
  R = "R",
  G = "G",
  B = "B",
  Ha = "Ha",
  OIII = "OIII",
  SII = "SII",
  SPEC = "SPEC",
  NONE = "None"
}

/**
 * The kind of sky object a target is, read from its name.
 *
 * See `astrometricslib.utilities.target_classification` for the
 * rules. `STAR` is every name that fits no other kind.
 */
export enum TargetObjectType {
  SOLAR_SYSTEM = "solar_system",
  MESSIER = "messier",
  NGC = "ngc",
  IC = "ic",
  COMET = "comet",
  CALIBRATION = "calibration",
  STAR = "star"
}

/**
 * The serializable form of an error.
 *
 * Every adapter sends this shape: the JSON-RPC ``error.data`` field, an MCP
 * error result, a failed job record, and the failed items of a batch.
 *
 * Attributes
 * ----------
 * code : `str`
 * The error code, one of the keys of `RPC_CODES`.
 * message : `str`
 * A sentence a user can read.
 * details : `dict` [`str`, `Any`]
 * Facts about the error.
 * retryable : `bool`
 * Whether the same call may succeed if tried again later.
 * report : `str`
 * How to show the error: ``"status"``, ``"error"`` or ``"notify"``.
 * log_level : `str`
 * The `logging` level name to log the error at.
 * request_id : `str` or `None`
 * The id of the call that failed. It also appears on every log line of
 * that call.
 */
export interface ErrorInfo {
  code: string;
  message: string;
  details?: Record<string, any>;
  retryable?: boolean;
  report?: string;
  log_level?: string;
  request_id?: string | null;
}

/**
 * The camera and optic of a target's current stack.
 *
 * ``label`` is the stack's configuration key, such as
 * ``ZWO ASI 533MM Pro@405mm``.
 */
export interface StackConfigurationRef {
  camera?: string;
  focal_length_mm?: number | null;
  label?: string;
}

/**
 * One stack of a target, as the file list gives it.
 *
 * The file list names every stack whose file is on disk, images and
 * spectra alike, so a screen can open any of them.
 *
 * Attributes
 * ----------
 * configuration_key : `str`
 * The setup key of the stack, such as ``"ASI533MM@405mm"``.
 * configuration_id : `str` or `None`
 * The id of the observatory configuration the stack was made with.
 * camera : `str`
 * The stack's camera.
 * focal_length_mm : `int` or `None`
 * The stack's focal length in whole millimeters, or `None`.
 * filter : `str`
 * The filter of the stack's frames (``"None"`` for a camera with no
 * filter wheel).
 * frames_stacked : `int`
 * How many frames went into the stack.
 * stacked_image : `str`
 * The stacked FITS file, which exists on disk.
 * is_spectrum : `bool`
 * `True` when the filter is a grating (the stack is a spectrum).
 * created_at : `str` or `None`
 * When the stack was made (its stacking summary's ``created_at``, as
 * an ISO 8601 text), or `None` when it has no stacking summary.
 * is_default_configuration : `bool`
 * `True` when the stack was made with the default observatory
 * configuration.
 * has_previous_stack : `bool`
 * `True` when the stack it replaced is still kept, so the two can be
 * compared.
 */
export interface ListedStack {
  configuration_key: string;
  configuration_id?: string | null;
  camera?: string;
  focal_length_mm?: number | null;
  filter?: string;
  frames_stacked?: number | null;
  stacked_image: string;
  is_spectrum?: boolean;
  created_at?: string | null;
  is_default_configuration?: boolean;
  has_previous_stack?: boolean;
}

/**
 * The main record for an astronomical target (like a galaxy or nebula).
 */
export interface TargetObject {
  id?: string;
  common_name?: string;
  /** Hours, such as 18 53 35.08. Empty when it is not known. */
  ra?: string;
  /** Degrees, such as +33 01 45.03. Empty when it is not known. */
  dec?: string;
  position_unverified?: boolean;
  simbad_object_type?: string | null;
  /** The length on the sky. Without a width and an angle, the object is drawn as a circle. */
  major_axis_arcmin?: number | null;
  /** The width. Sent only with the angle, and from the same catalog as the length. */
  minor_axis_arcmin?: number | null;
  /** The direction of the length, from north toward east. */
  position_angle_deg?: number | null;
  /** What the object is, in plain words. Absent when it is not known. */
  kind?: string | null;
  stacks?: StackTransfer[];
  exposure_s?: number;
  frames?: FrameTransfer[];
  /** The kind of sky object this is, read from the target's id. */
  object_type?: string;
}

/**
 * A single image file ready to be shown in a UI list.
 */
export interface FileItem {
  path: string;
  name: string;
  camera?: string;
  gain?: number | null;
  exposure_s?: number;
  filter?: string;
  date?: string;
  focal_length_mm?: number | null;
}

/**
 * One frame of a target, as the file list gives it.
 *
 * Attributes
 * ----------
 * path : `str`
 * The frame's file.
 * name : `str`
 * The file's name.
 * camera : `str`
 * The camera that took the frame.
 * gain : `float` or `None`
 * The gain (or ISO) setting, or `None` when not known.
 * offset : `float` or `None`
 * The camera offset, or `None` when not known.
 * exposure_s : `float`
 * The exposure in seconds.
 * filter : `str`
 * The filter name (``"None"`` for no filter).
 * date : `str`
 * When the frame was taken.
 * focal_length_mm : `float` or `None`
 * The focal length of the optic in millimeters, or `None` when the
 * frame header has none.
 */
export interface ListedFile {
  path: string;
  name: string;
  camera?: string;
  gain?: number | null;
  offset?: number | null;
  exposure_s?: number;
  filter?: string;
  date?: string;
  focal_length_mm?: number | null;
}

/**
 * All the files and summary statistics that belong to a single target.
 *
 * ``target:get_files`` returns this. ``stacks`` lists every stack of the
 * target, newest first.
 */
export interface TargetFileList {
  files?: ListedFile[];
  total_exposure?: number;
  exposure_counts?: Record<string, number>;
  stacks?: ListedStack[];
}

/**
 * What the stacker would use of one calibration kind for a light group.
 *
 * The numbers come from the same selection the stacking stage runs
 * (`CalibrationLibrary.select_dark_frames`, `select_bias_frames` and
 * `select_flat_frames`), so a count above zero with no notes means stacking
 * finds an exact match.
 */
export interface CalibrationGroupMatch {
  count?: number;
  fallbacks?: string[];
  problem?: string;
  files?: string[];
}

/**
 * A count of how many images share the same filter and exposure time.
 */
export interface GroupedFrameStat {
  filter: string;
  gain: number | null;
  exposure_s: number;
  count: number;
  darks?: string | null;
  camera?: string | null;
  focal_length_mm?: number | null;
  offset?: number | null;
  binning?: string | null;
  dark_match?: CalibrationGroupMatch | null;
  flat_match?: CalibrationGroupMatch | null;
  bias_match?: CalibrationGroupMatch | null;
}

/**
 * Holds the X and Y coordinates needed to draw a spectrum graph.
 */
export interface PlotData {
  wavelengths?: number[];
  intensities?: number[];
}

/**
 * The main record for an individual star found in an image.
 *
 * The shape the app has always read, filled from the approved star
 * records by `star_to_transfer`. The fields after ``catalog_match_quality``
 * were computed fields of the old record; they are plain fields here.
 */
export interface Spectrum {
  id?: string;
  name?: string;
  aliases?: string[];
  ra?: any;
  dec?: any;
  flux?: any;
  magnitude?: any;
  b_minus_v?: any;
  spectral_type?: string;
  photometry?: StarPhotometryTransfer | null;
  star_data?: any;
  radius_px?: number | null;
  spectroscopy?: StarSpectroscopyTransfer | null;
  stellar_spectral_type?: string;
  target_ids?: string[];
  is_catalog_identified?: boolean;
  simbad_object_types?: string;
  gaia_variable_flag?: string;
  gaia_dr3_source_id?: number | null;
  vsx_variability_type?: string;
  vsx_bright_magnitude?: number | null;
  vsx_faint_magnitude?: number | null;
  vsx_amplitude_mag?: number | null;
  vsx_period_days?: number | null;
  vsx_magnitude_band?: string;
  vsx_range_checked?: boolean;
  catalog_match_quality?: Record<string, any> | null;
  /** The catalogs behind the catalog values, such as 'SIMBAD' or 'IAU WGSN + Skiff B/mk'. */
  catalog_source?: string;
  /** Gaia's reddening E(B-V) for the star, in magnitudes. A catalog value, shown only to compare with the reddening measured from the star's own spectrum. */
  catalog_reddening_ebv?: number | null;
  /** How much this star's brightness jumps around, on a display scale. */
  variability_score?: number | null;
  /** Check if this star's light spectrum has been measured. */
  has_spectra?: boolean;
  /** Check if the star's magnitude is a real catalog magnitude. */
  has_catalog_magnitude?: boolean;
  /** Check if the light curve has enough points for the cycle search. */
  can_run_period_search?: boolean;
  /** Check if the light curve has enough points for the dip search. */
  can_run_transit_search?: boolean;
  /** Check if this star's brightness has been tracked over time. */
  has_photometry?: boolean;
  /** The star's spectrum, formatted so it's easy to draw on a graph. */
  plot_data?: Record<string, number[]>;
}

/**
 * How confidently one star was matched to a catalog entry.
 *
 * `None` fields mean there was no catalog match to judge at all -- a
 * star that only got a position-based ``FIELD_J...`` id was never
 * compared against SIMBAD or Gaia in the first place.
 */
export interface CatalogMatchQuality {
  matched_via?: string | null;
  separation_arcsec?: number | null;
  is_ambiguous?: boolean;
  generated_by_job_id?: string | null;
}

/**
 * One star placed on a target's image, for drawing labels over it.
 *
 * The positions are pixels of the target's reference image (its stacked
 * image). The field names turn into the camelCase keys the app reads.
 */
export interface OverlayStar {
  id: string;
  name: string;
  x: number;
  y: number;
  spectral_type?: string;
  is_catalog_identified?: boolean;
  reference_width?: number | null;
  reference_height?: number | null;
  radius_px?: number | null;
}

/**
 * How many things of one kind a delete removed, or would remove.
 */
export interface DeleteCount {
  kind: string;
  count: number;
}

/**
 * A file that could not be deleted, and why.
 */
export interface DeleteFailure {
  path: string;
  reason: string;
}

/**
 * What a delete removed, or would remove.
 */
export interface DeleteAnswer {
  deleted: boolean;
  token?: string | null;
  counts: DeleteCount[];
  files: string[];
  failed: DeleteFailure[];
}

/**
 * What the extractor did while it read one star's spectrum.
 *
 * A short summary of the extractor's `ExtractionDiagnostics`. It shows
 * whether the sky background was read cleanly and how wide the reading
 * box was, so a reader can judge the spectrum without re-running the
 * extraction.
 */
export interface SpectralExtractionDiagnostics {
  sky_mode_counts?: Record<string, number>;
  dominant_sky_mode?: string | null;
  contaminated_sky_fraction?: number;
  aperture_half_width_median_px?: number | null;
  aperture_half_width_spread_px?: number | null;
}

/**
 * What the refraction correction did to a spectrum's wavelengths.
 *
 * Mirrors `DifferentialRefraction` in the spectroscopy pipeline. Air bends
 * blue light toward the zenith (the point straight overhead) more than red
 * light. The zero-order image is a white-light image, so each wavelength of
 * the spectrum lands slightly off the place the wavelength scale gives it.
 * The part of that shift along the dispersion changes the wavelength. The
 * part across it only widens the trail. Every number is `None` when it
 * could not be computed.
 */
export interface DifferentialRefractionRecord {
  is_computed: boolean;
  is_applied: boolean;
  reason?: string | null;
  mid_exposure_utc?: string | null;
  altitude_deg?: number | null;
  parallactic_angle_deg?: number | null;
  dispersion_position_angle_deg?: number | null;
  parallactic_to_dispersion_angle_deg?: number | null;
  pixel_scale_arcsec?: number | null;
  effective_wavelength_angstrom?: number | null;
  pressure_hpa?: number | null;
  temperature_c?: number | null;
  relative_humidity_pct?: number | null;
  atmosphere_source?: string | null;
  along_dispersion_arcsec_at_4200?: number | null;
  along_dispersion_arcsec_at_8000?: number | null;
  along_dispersion_angstrom_at_4200?: number | null;
  along_dispersion_angstrom_at_8000?: number | null;
  across_dispersion_arcsec_at_4200?: number | null;
  across_dispersion_arcsec_at_8000?: number | null;
  along_dispersion_span_angstrom?: number | null;
  across_dispersion_span_px?: number | null;
}

/**
 * The blur of one spectrum, measured in wavelength bands.
 *
 * Every list has one entry per band, in order of increasing wavelength.
 * A band that had too few working trail-width fits is left out of all the
 * lists, so the lists always have the same length.
 */
export interface MeasuredLineSpread {
  wavelength_angstrom?: number[];
  fwhm_angstrom?: number[];
  fwhm_px?: number[];
  scatter_px?: number[];
  sample_count?: number[];
}

/**
 * Whether the airmass correction was applied to a spectrum, and with what.
 *
 * Mirrors `ExtinctionCorrection` in the spectroscopy pipeline. Airmass is
 * how much air the light crossed (1.0 straight overhead, larger nearer the
 * horizon). The instrument response removes the air's dimming at the
 * standard star's airmass, and this correction rescales the spectrum for
 * the airmass of the target's frame.
 */
export interface ExtinctionCorrectionRecord {
  is_applied: boolean;
  target_airmass?: number | null;
  reference_airmass?: number | null;
  curve_name: string;
  reason?: string | null;
}

/**
 * The limits behind every absorption-feature label in one spectrum.
 *
 * Each feature entry carries a label (detected, possible, inconclusive,
 * not detected, not covered) and its statistic (p-value, depth). The limits
 * that turned the statistic into the label are the same for every feature
 * in the spectrum, so they are stored here once instead of on each entry.
 */
export interface AbsorptionFeatureLimits {
  detected_p_value: number;
  possible_p_value: number;
  inconclusive_p_value: number;
  inconclusive_minimum_depth: number;
  minimum_reported_depth: number;
  maximum_depth_uncertainty_for_label: number;
  register_entry: string;
}

/**
 * The limits behind every emission-line label in one spectrum.
 *
 * Each line entry carries a label (detected, possible, not seen, not
 * covered) and its significance. The limits are the same for every line in
 * the spectrum, so they are stored here once.
 */
export interface EmissionLineLimits {
  detected_significance: number;
  possible_significance: number;
  minimum_covered_fraction: number;
  minimum_detected_for_emission_source: number;
  register_entry: string;
}

/**
 * The limits behind one spectrum's labels.
 *
 * Spectral feature and emission-line entries keep only their statistics and
 * labels. This record, stored once per spectrum, says which limits turned
 * those statistics into labels. Old
 * stored rows lack it and load with `None` where it is used.
 */
export interface DetectionLabelLimits {
  absorption_features: AbsorptionFeatureLimits;
  emission_lines: EmissionLineLimits;
}

/**
 * How a star's self-determined spectrum compares with its catalog entry.
 *
 * The catalog (SIMBAD/Gaia) already has a spectral type and a B-V colour
 * for most stars, measured a different way. This is not used to help the
 * classification along -- it is a check done afterward, to catch a
 * spectrum that probably is not this star's at all (a bright neighbour's
 * light, glare from a nearby bright star, or a name given to the wrong
 * object).
 */
export interface CatalogComparison {
  spectral_type_note?: string;
  is_luminosity_class_uncertain?: boolean;
  luminosity_class_note?: string;
  closest_giant_type?: string | null;
  closest_giant_rms?: number | null;
  b_minus_v_difference_mag?: number | null;
  colour_note?: string;
}

/**
 * How much to trust a star's variability verdict, given its own CV.
 *
 * A star is flagged as variable when its coefficient of variation (CV)
 * exceeds the observing run's adaptive cutoff -- a single boolean that,
 * on its own, does not say whether a star sits far past that line or
 * right on top of it. This turns the same comparison into a continuous
 * margin, so a confident call is distinguishable from a borderline one.
 */
export interface OutputQualityAssessment {
  coefficient_of_variation: number;
  adaptive_cutoff: number;
  margin_in_mad_units: number;
}

/**
 * One absorption line used to measure a spectrum's zero-point offset.
 *
 * The pipeline looks for the dip a known line makes and compares where it
 * found the dip with the line's known (rest) wavelength.
 */
export interface WavelengthZeroPointLine {
  name: string;
  rest_wavelength_angstrom: number;
  measured_wavelength_angstrom: number;
  offset_angstrom: number;
  uncertainty_angstrom: number;
  depth: number;
  significance: number;
}

/**
 * The zero-point offset measured for one spectrum, and what was done.
 *
 * The offset is the spectrum's own: it comes from a template shift fit
 * (the spectrum slid against blurred reference spectra) when that is
 * measured well, or else from the known lines. The lines are also a
 * cross-check on the template fit. The pipeline shifts the spectrum's
 * wavelengths by it only when `is_applied` says so.
 */
export interface WavelengthZeroPointRecord {
  offset_angstrom?: number | null;
  uncertainty_angstrom?: number | null;
  line_count?: number;
  chi_square?: number | null;
  agreement_p_value?: number | null;
  is_applied?: boolean;
  zero_order_saturated_pixel_fraction?: number | null;
  is_zero_order_saturated?: boolean | null;
  lines?: WavelengthZeroPointLine[];
  reason?: string | null;
  method?: string | null;
  independent_line_count?: number;
  template_offset_angstrom?: number | null;
  template_offset_angstrom_err?: number | null;
  template_curvature_angstrom_err?: number | null;
  template_systematic_angstrom_err?: number | null;
  template_mismatch_angstrom_err?: number | null;
  template_reduced_chi_square?: number | null;
  template_chi_square_drop?: number | null;
  template_explained_signal_fraction?: number | null;
  template_is_well_measured?: boolean;
  template_nuisance_name?: string | null;
  line_offset_angstrom?: number | null;
  line_offset_angstrom_err?: number | null;
  lines_are_sufficient?: boolean;
  template_minus_line_offset_angstrom?: number | null;
  methods_agree?: boolean | null;
  neighbor_star_count?: number | null;
  neighbor_model?: string | null;
  neighbor_scatter_angstrom?: number | null;
  neighbor_stack_err_angstrom?: number | null;
  zero_order_position_err_angstrom?: number | null;
}

/**
 * Progress of copying new frames of a target to this computer.
 */
export interface FrameCopyPulse {
  active?: boolean;
  target_id?: string | null;
  measured?: number | null;
  total?: number | null;
}

/**
 * The status of one frame, with the reason when there is one.
 *
 * Attributes
 * ----------
 * path : `str`
 * The frame's file. For a set-aside frame, its place in `_excluded`.
 * name : `str`
 * The file name.
 * state : `str`
 * One of `FRAME_STATES`.
 * kind : `str` or `None`
 * The kind the stacker recorded for a set-aside frame, such as
 * ``clouded``, ``trailed``, ``out_of_focus`` or ``off_field``. `None`
 * when none is recorded.
 * reason : `str`
 * The stacker's own words for a set-aside frame; empty otherwise.
 * date : `str`
 * When the frame was taken, as ``YYYY-MM-DD HH:MM:SS``, or empty when
 * it is not known.
 * camera : `str`
 * The camera name from the frame's header.
 * filter : `str`
 * The filter name from the frame's header.
 * exposure_s : `float` or `None`
 * The exposure in seconds, or `None` when it is not known.
 * elongation : `float` or `None`
 * The stored elongation of the frame's stars (long axis over short
 * axis), or `None` when none is stored and for a set-aside frame.
 * original_path : `str` or `None`
 * Where a set-aside frame was before it was moved.
 * restorable : `bool`
 * Whether the app can put a set-aside frame back.
 * restore_note : `str`
 * Why a set-aside frame cannot be put back, when it cannot.
 */
export interface FrameStatus {
  path: string;
  name: string;
  state: string;
  kind?: string | null;
  reason?: string;
  date?: string;
  camera?: string;
  filter?: string;
  exposure_s?: number | null;
  elongation?: number | null;
  original_path?: string | null;
  restorable?: boolean;
  restore_note?: string;
}

/**
 * The statuses of every frame of a target.
 *
 * Attributes
 * ----------
 * frames : `list` [`FrameStatus`]
 * One entry per frame in the target, then one per set-aside frame.
 * stacked_at : `float` or `None`
 * When the latest stack file was written, in seconds since the Unix
 * epoch. `None` when the target has no stack.
 */
export interface FrameStatusReport {
  frames?: FrameStatus[];
  stacked_at?: number | null;
}

/**
 * The total guiding error, its limit and the judgment.
 */
export interface GuidingVerdict {
  guiding_rms_total?: number | null;
  guiding_limit_arcsec?: number | null;
  guiding_level?: string | null;
}

/**
 * What one stack made of one of the pictures of its setup and filter.
 */
export interface StackPicture {
  /** "included", "left_out", "not_stacked" or "set_aside". */
  state: string;
  /** Why, when the library or the stacking job said. */
  reason?: string;
}

/**
 * What the backend adds to the library's frame statuses.
 */
export interface LiveFrameChecks {
  /** By file path, for pictures in no stack yet that have a problem: "clouded", "trailed", "out_of_focus" or "drifting". */
  live_verdicts?: Record<string, string>;
  /** By file path: the camera offset of each set-aside picture that has one. */
  set_aside_offsets?: Record<string, number>;
  /** By stack file, then by frame path: the pictures of the stack's camera, optic and filter, and what that stack made of each. */
  stack_pictures?: Record<string, Record<string, StackPicture>>;
}

/**
 * Something the user must act on, decided by the backend.
 *
 * The system state lists the alerts that are raised now, so the desktop app
 * and a phone show the same ones.
 */
export interface SystemAlert {
  id: string;
  kind: string;
  message: string;
  since: string;
}

/**
 * The row of the plan being taken.
 */
export interface SessionExposure {
  filter: string;
  exposure_s: number;
  frames_taken: number;
  frames_planned: number;
}

/**
 * Which buttons the apps offer.
 */
export interface SessionActions {
  start?: boolean;
  pause?: boolean;
  skip?: boolean;
  stop?: boolean;
  park?: boolean;
  take_darks?: boolean;
}

/**
 * The session as every app shows it.
 */
export interface SessionState {
  state?: "idle" | "running" | "pausing" | "paused" | "stopping" | "done" | "offline";
  target_id?: string | null;
  target_name?: string | null;
  step?: "moving" | "aligning" | "focusing" | "guiding" | "imaging" | "dithering" | "waiting" | "parking" | null;
  exposure?: SessionExposure | null;
  remaining_s?: number | null;
  next_target_name?: string | null;
  message?: string | null;
  failed?: boolean;
  refused?: boolean;
  step_label?: string | null;
  step_is_held?: boolean;
  since?: string;
  can?: SessionActions;
  start_needs_daylight?: boolean;
  start_needs_solar_filter?: boolean;
  start_near_sun?: string[];
  controls_locked?: boolean;
  night_exposure_s?: number | null;
  night_left_s?: number | null;
  night_setup_s?: number | null;
  night_ends_at?: string | null;
  aligned_targets?: string[];
}

/**
 * Represents a single telemetry point from a guiding run.
 */
export interface GuidingSample {
  time: number;
  dra: number;
  ddec: number;
  pulse_ra: number;
  pulse_dec: number;
  snr?: number | null;
  rms_ra?: number | null;
  rms_dec?: number | null;
  star_mass?: number | null;
}

/**
 * Represents the result of a plate-solving alignment attempt.
 */
export interface AlignmentAttempt {
  status: string;
  delta_ra_arcsec?: number | null;
  delta_dec_arcsec?: number | null;
  ra?: number | null;
  dec?: number | null;
  pointing_error_arcsec?: number | null;
  timestamp?: number | null;
  target_name?: string | null;
  session_id?: string | null;
}

/**
 * Status and measurement metrics from Polar Alignment Assistant (PAA).
 */
export interface PolarAlignmentStatus {
  status?: string;
  total_error_arcsec?: number | null;
  alt_error_arcsec?: number | null;
  az_error_arcsec?: number | null;
  pole_ra?: number | null;
  pole_dec?: number | null;
  paa_points?: Record<string, any>[];
  timestamp?: number | null;
}

/**
 * One measured offset of a target, timed from its first one.
 */
export interface AlignmentTrackPoint {
  elapsed_s: number;
  delta_ra_arcsec: number;
  delta_dec_arcsec: number;
  total_error_arcsec: number;
  timestamp: number;
}

/**
 * How one target was pointed at and tracked over a night.
 *
 * ``attempts`` holds the plate solves made on the target. ``time_series``
 * holds every measured offset: those solves, and the guide star's offsets
 * while the target was photographed. Each visit to the target is a run of
 * its own; a gap of more than two hours also starts a new run.
 *
 * Jitter is the root-mean-square (RMS) scatter of the offsets around the
 * run's own average offset, so a deliberate framing offset is not counted
 * as tracking error. Drift is the slope of a straight-line fit of the
 * offsets against time.
 */
export interface Alignment {
  id: string;
  target_name: string;
  /** Average right ascension, wrapped at 0/360 degrees. `None` when every solve failed. */
  mean_ra_deg?: number | null;
  /** Average declination. `None` when every solve failed. */
  mean_dec_deg?: number | null;
  /** How many offsets were measured. */
  frame_count: number;
  /** Pointing error of the first solve, after the slew. */
  initial_error_arcsec?: number | null;
  rms_ra_arcsec: number;
  rms_dec_arcsec: number;
  /** Tracking jitter: RMS scatter around each run's mean offset. */
  rms_total_arcsec: number;
  drift_ra_arcsec_per_min: number;
  drift_dec_arcsec_per_min: number;
  start_time?: number | null;
  end_time?: number | null;
  /** Time spent tracking, summed over runs. The time between visits is not counted. */
  elapsed_s: number;
  /** Every offset, oldest first. */
  time_series?: AlignmentTrackPoint[];
  /** The plate solves, oldest first. */
  attempts?: AlignmentAttempt[];
}

/**
 * What the default equipment normally manages.
 */
export interface EquipmentLimits {
  /** The largest good guiding error for each axis: together the two axes make one pixel of the main camera. */
  guiding_rms_arcsec?: number | null;
  /** How far a star may move during one exposure before it looks wider than it should. */
  trailing_arcsec?: number | null;
  /** A guide error above this is a jump, such as a wrong star. */
  guide_excursion_arcsec?: number | null;
  /** Losing a larger share of the guide frames than this is unusual. */
  guiding_lost_fraction?: number | null;
  /** By filter name: focus again after the focuser temperature changed this many degrees C. Empty when nothing can be worked out. */
  refocus_interval_c?: Record<string, number>;
  /** What each limit rests on. */
  notes?: string[];
}

/**
 * A dominant harmonic frequency identified in guiding telemetry.
 */
export interface GuidingSpectrumPeak {
  period_s: number;
  amplitude_arcsec: number;
  power: number;
  probable_source?: string;
}

/**
 * Periodic error, worm harmonic spectrum, and backlash diagnostics.
 *
 * `id`/`telescope_id`/`schema_version` support this model's other use
 * (`Wayfinding_Library_Architecture.md` Section 6.7): as standing,
 * cross-night mount-mechanical Foundation state persisted via
 * `DiskButler`, kept as the same status as
 * `GuiderCalibration`/`FocusModel` (`Wayfinding_Library_Architecture.md`
 * Section 3.2). All
 * three default so existing ad hoc, non-persisted analysis results
 * (e.g. `GuidingService.analyze_guiding_spectrum`'s live RPC response)
 * are unaffected.
 */
export interface GuidingSpectrumAnalysis {
  id?: string;
  telescope_id?: string;
  schema_version?: number;
  sample_count: number;
  duration_s: number;
  periodic_error_peak_to_peak_arcsec?: number;
  dominant_period_s?: number | null;
  dec_backlash_estimate_ms?: number | null;
  peaks?: GuidingSpectrumPeak[];
  psd_curve?: Record<string, number>[];
  message?: string;
}

/**
 * High-level execution status of a processing pipeline run.
 *
 * Includes the active job identifier and references to generated
 * logs or outputs.
 *
 * Attributes
 * ----------
 * status : `str`
 * Current execution status of the pipeline run.
 * target_id : `str` or `None`
 * Identifier of the target being processed, by default `None`.
 * job_id : `str` or `None`
 * Identifier of the active `ProcessingJob`, by default `None`.
 * expected_output : `str` or `None`
 * Path where the run's output is expected to be written, by
 * default `None`.
 * log_file : `str` or `None`
 * Filesystem path to the run's log file, by default `None`.
 */
export interface ProcessStatus {
  status: string;
  target_id?: string | null;
  job_id?: string | null;
  expected_output?: string | null;
  log_file?: string | null;
}

/**
 * Represents a background scientific processing or ingestion task.
 *
 * Enforces validation on the job's lifecycle status, progress
 * metrics, and associated metadata.
 *
 * Attributes
 * ----------
 * id : `str`
 * Unique identifier for this processing job.
 * target_id : `str`
 * Identifier of the target this job operates on.
 * job_type : `str`
 * Type of job being tracked (e.g. stacking, analysis).
 * status : `str`
 * Current lifecycle status of the job.
 * progress_current : `int`
 * Current progress count toward `progress_total`, by default 0.
 * progress_total : `int`
 * Total expected progress count, by default 0.
 * message : `str` or `None`
 * Optional human-readable status message, by default `None`.
 * log_file_path : `str` or `None`
 * Filesystem path to the job's log file, by default `None`.
 * created_at : `str` or `None`
 * Timestamp the job was created, by default `None`.
 * updated_at : `str` or `None`
 * Timestamp the job was last updated, by default `None`.
 * completed_at : `str` or `None`
 * Timestamp the job completed, by default `None`.
 * owner_pid : `int` or `None`
 * Number of the program running the job, by default `None` (jobs
 * recorded before this was kept).
 * owner_started_at : `str` or `None`
 * When that program started. With `owner_pid` it tells whether the
 * program is still the one that took the job (see
 * `astrometricslib.foundation.jobs.process_identity`).
 */
export interface ProcessingJob {
  id: string;
  target_id: string;
  job_type: string;
  status: string;
  progress_current?: number;
  progress_total?: number;
  message?: string | null;
  log_file_path?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  completed_at?: string | null;
  input_metrics?: Record<string, any> | null;
  output_metrics?: Record<string, any> | null;
  owner_pid?: number | null;
  owner_started_at?: string | null;
}

/**
 * A star that might be changing brightness over time.
 */
export interface VariableCandidate {
  id: string;
  mean_flux: number;
  coefficient_of_variation: number;
  ra: number;
  dec: number;
  known_variability?: string;
  known_variability_note?: string;
  excess_scatter?: number | null;
  reduced_chi_square?: number | null;
  stetson_j?: number | null;
  variability_score?: number | null;
  false_alarm_probability?: number | null;
  false_discovery_q_value?: number | null;
  /** How confident the code is that this star is truly variable. */
  score?: number;
}

/**
 * A single piece of metadata (key/value pair) from a FITS image file.
 */
export interface FitsHeaderEntry {
  key: string;
  value: string;
  comment?: string;
}

/**
 * One offline catalog and whether it is on this computer.
 */
export interface OfflineCatalogEntry {
  key: string;
  label: string;
  present: boolean;
  path: string;
  file_date?: string | null;
  row_count?: number | null;
}

/**
 * Every offline catalog, plus a hint when any is missing.
 */
export interface OfflineCatalogReport {
  catalogs: OfflineCatalogEntry[];
  hint?: string | null;
}

/**
 * Status of the connected INDI hardware driver layer.
 *
 * Only the system health report uses it, so it lives here rather than in
 * wayfindinglib.
 */
export interface IndiStatus {
  status?: string;
}

/**
 * Aggregates health and resource status of the hardware bus and system.
 */
export interface SystemHealth {
  resources?: Record<string, any>;
  indi?: IndiStatus;
}

/**
 * Statistical RMS errors and tracking SNR for active guiding.
 */
export interface GuidingStats {
  rms_ra?: number;
  rms_dec?: number;
  rms_total?: number;
  star_mass?: number;
  snr?: number;
}

/**
 * The guiding now: whether it runs, its RMS and its newest samples.
 *
 * RMS (root-mean-square) error is the usual measure of guiding accuracy,
 * in arcseconds.
 */
export interface LiveGuidingStatus {
  is_guiding?: boolean;
  stats?: GuidingStats;
  history?: GuidingSample[];
  exposure_s?: number;
  gain?: number | null;
}

/**
 * The automatic stretch used to draw a picture, so a viewer can redo it.
 *
 * The stretch maps a pixel value v to ``(v - black_point) / (white_point
 * - black_point)``, clipped to 0..1, and then applies the midtones
 * transfer function (MTF) with the balance ``midtones``. The black point
 * sits 2.8 noise levels below the sky (the median), with the noise taken
 * from the median absolute deviation (MAD); the white point is the
 * brightest pixel; and the balance puts the sky at 25% brightness. These
 * are the PixInsight and Siril defaults.
 *
 * Attributes
 * ----------
 * black_point : `float`
 * The pixel value drawn black.
 * white_point : `float`
 * The pixel value drawn white.
 * midtones : `float`
 * The midtones balance, between 0 and 1. 0.5 leaves values unchanged.
 */
export interface StretchParameters {
  black_point: number;
  white_point: number;
  midtones: number;
}

/**
 * A picture the way the app's viewer reads it.
 *
 * Attributes
 * ----------
 * id : `str`
 * What the picture shows, such as the target id or the frame's folder.
 * min, max : `float`
 * The brightness range shown, in pixel values (0 and 255 for a JPEG).
 * image_data : `str`
 * The picture as a ``data:image/png;base64,...`` (or JPEG) URL.
 * headers : `list` [`dict` [`str`, `str`]]
 * The FITS header of the file that was drawn: ``key``, ``value`` and
 * ``comment`` of each card.
 * path : `str` or `None`
 * The file that was drawn.
 * stretch_parameters : `dict` [`str`, `float`] or `None`
 * The automatic stretch the picture was drawn with (``black_point``,
 * ``white_point``, ``midtones``), or `None` when it was drawn without
 * one.
 * tonight_until : `datetime.datetime` or `None`
 * For the last picture (``images:last``): when its observing night ends,
 * so a screen stops showing it then. `None` for every other picture.
 */
export interface RenderedImage {
  id: string;
  min: number;
  max: number;
  image_data: string;
  headers?: FitsHeaderEntry[];
  path: string | null;
  stretch_parameters?: StretchParameters | null;
  tonight_until?: string | null;
}

/**
 * One stretched FITS picture of a target, as the picture list gives it.
 *
 * ``images:list_pictures`` returns these.
 *
 * Attributes
 * ----------
 * path : `str`
 * The stretched FITS file.
 * kind : `str`
 * ``"black and white"`` or ``"color"``.
 * configuration_key : `str`
 * The camera-and-telescope setup key of the stack, such as
 * ``"ASI533MM@1000mm"``.
 * camera : `str`
 * The stack's camera.
 * focal_length_mm : `float` or `None`
 * The stack's focal length, or `None` when not known.
 * stack_path : `str`
 * The stacked FITS file the picture was made from.
 * is_default_configuration : `bool`
 * `True` when the stack was made with the default observatory
 * configuration. The viewer opens on the newest such picture.
 * modified_time : `float`
 * The picture file's modification time, in seconds since the epoch.
 * made_time : `float`
 * When the picture was made: its FITS header ``DATE`` in seconds
 * since the epoch, or the file's modification time when the header
 * has no ``DATE``. The list is sorted by this.
 */
export interface TargetPicture {
  path: string;
  kind: string;
  configuration_key: string;
  camera?: string;
  focal_length_mm?: number | null;
  stack_path: string;
  is_default_configuration?: boolean;
  modified_time: number;
  made_time: number;
}

/**
 * One corner of a panel, as a point on the sky.
 */
export interface SkyCorner {
  /** Right ascension, in degrees. */
  ra_deg: number;
  /** Declination, in degrees. */
  dec_deg: number;
}

/**
 * One panel of a mosaic grid and where its center is.
 */
export interface MosaicPanel {
  /** Grid row, counted from 0. */
  row: number;
  /** Grid column, counted from 0. */
  col: number;
  /** Right ascension of the center, as hours, minutes and seconds. */
  ra_str: string;
  /** Declination of the center, as degrees, minutes and seconds. */
  dec_str: string;
  /** Right ascension of the center, in degrees. */
  ra_deg: number;
  /** Declination of the center, in degrees. */
  dec_deg: number;
  /** Short panel name such as "P1_2" (row 1, column 2). */
  panel_id: string;
  /** How far the camera is turned, in degrees east of north (the way Ekos and KStars give it). 0 puts the grid rows along declination and the columns along right ascension. */
  rotation_deg?: number;
  /** What `rotation_deg` means, in words, for display. */
  rotation_convention?: string;
  /** The four corners of the panel's field of view, in drawing order: lower left, lower right, upper right, upper left of the camera image. Empty when the field of view is not known. */
  corners?: SkyCorner[];
}

/**
 * One stretch of time, such as a span when an object is usable.
 */
export interface TimeSpan {
  /** When the stretch begins, as ISO 8601 text. */
  start: string;
  /** When the stretch ends, as ISO 8601 text. */
  end: string;
  /** Length of the stretch, in hours. */
  hours: number;
}

/**
 * Where an object stands relative to the meridian at one moment.
 */
export interface MeridianStatus {
  /** Hour angle, from -12 to 12 hours. Negative means east of the meridian. */
  hour_angle_hours: number;
  /** True once the object is past the meridian by more than the flip delay. */
  flip_required: boolean;
  /** Seconds until the object crosses the meridian. Negative once it has crossed. */
  time_to_flip_s: number;
}

/**
 * One meridian crossing inside the span, and when the flip is due.
 */
export interface MeridianCrossing {
  /** When the object crosses the meridian, as ISO 8601 text. */
  crossing: string;
  /** When the meridian flip is due, after the configured delay. */
  flip_due: string;
}

/**
 * The smallest and largest angle between an object and the Moon.
 */
export interface SeparationRange {
  /** Smallest separation over the span, in degrees. */
  minimum_deg: number;
  /** Largest separation over the span, in degrees. */
  maximum_deg: number;
}

/**
 * One row of the time table for one object.
 */
export interface VisibilitySample {
  /** The moment, as ISO 8601 text. */
  time: string;
  /** Altitude of the object. */
  altitude_deg: number;
  /** Azimuth of the object, from north through east. */
  azimuth_deg: number;
  /** True when the object is above the horizon limit at its azimuth. */
  clear: boolean;
  /** Altitude of the Sun. */
  sun_altitude_deg: number;
  /** Altitude of the Moon. */
  moon_altitude_deg: number;
  /** Angle between the object and the Moon. */
  moon_separation_deg: number;
}

/**
 * How one object moves across the sky over the requested span.
 */
export interface VisibilitySpan {
  /** The highest altitude the object reaches in the span. */
  highest_altitude_deg: number;
  /** When it is highest, as ISO 8601 text. */
  highest_altitude_at: string;
  /** Each meridian crossing inside the span. */
  meridian_crossings?: MeridianCrossing[];
  /** When the object is above the horizon limit. */
  clear_of_horizon?: TimeSpan[];
  /** When the object is above the horizon limit and the Sun is below -18 degrees. */
  usable?: TimeSpan[];
  /** How close the Moon comes. */
  moon_separation: SeparationRange;
  /** The time table, one row per step. Filled with include=["samples"]. */
  samples?: VisibilitySample[] | null;
}

/**
 * Where one object is at the start moment, and over the span if asked.
 */
export interface ObjectVisibility {
  /** The object's id. */
  id: string;
  /** The object's common name, when it has one. */
  name?: string | null;
  /** Right ascension (J2000), in degrees. */
  ra_deg: number;
  /** Declination (J2000), in degrees. */
  dec_deg: number;
  /** Altitude at the start moment. */
  altitude_deg: number;
  /** Azimuth at the start moment, from north through east. */
  azimuth_deg: number;
  /** True when the altitude is above 0 degrees. */
  above_horizon: boolean;
  /** True when the object is above the horizon limit at its azimuth. */
  clear: boolean;
  /** UTC time of day it rises, or "Circumpolar" or "Never Rises". */
  rise_utc: string;
  /** UTC time of day it sets, or "Circumpolar" or "Never Rises". */
  set_utc: string;
  /** UTC time of day it crosses the meridian. */
  transit_utc: string;
  /** When it can first be observed in the dark of this night, or by day of the coming one: within the telescope's altitude limits, in UTC with its time zone. The start of the dark, or the start moment in the dark, when it can be observed from then. None when not at all. */
  observable_from?: string | null;
  /** When that time ends, in UTC with its time zone; the end of the dark when it lasts so long. Of two such times in one night, the longer one is given. None when it cannot be observed. */
  observable_until?: string | null;
  /** Hour angle and flip status. Filled with include=["meridian"]. */
  meridian?: MeridianStatus | null;
  /** Movement over the span. Filled when an end time is given. */
  span?: VisibilitySpan | null;
}

/**
 * A star or target placed on the sky, ready for the Planetarium.
 */
export interface SkySource {
  /** The star's or target's id. */
  id: string;
  /** Right ascension, in degrees. */
  ra: number;
  /** Declination, in degrees. */
  dec: number;
  /** The name to show. The id when there is no other name. */
  name: string;
  /** The common name, or the id. */
  common_name: string;
  /** A star's catalog spectral type. None for a target. */
  spectral_type?: string | null;
  /** The catalog's object type, such as SIMBAD's 'Star' or 'Galaxy'. None when the catalog gave none, and for the library's own stars and targets. */
  object_type?: string | null;
  /** A star's magnitude. None when unknown. */
  magnitude?: number | null;
  /** True when the library holds a spectrum for it. */
  has_spectra?: boolean;
  /** A star: true when it has a light curve. A target: true when it has a stacked or processed image. */
  has_photometry?: boolean;
  /** Whether this is a star or a target. */
  type: "star" | "target";
  /** True when it came from an online catalog, not from the user's own library. */
  is_global?: boolean;
  /** The online catalog driver that found it, such as 'deep_stars'. None for the library. */
  catalog_source?: string | null;
  /** A target's stacked image, or its longest light frame when it has no stack. */
  stacked_image?: string | null;
  /** A target's catalog size: SIMBAD's major axis of the object, in arcminutes. None for a star, a planet, or an object the catalog gives no size for. */
  major_axis_arcmin?: number | null;
  /** Check if the magnitude is a real catalog magnitude. */
  has_catalog_magnitude?: boolean;
}

/**
 * The three possible answers of a quality check.
 */
export enum GateStatus {
  PASSED = "passed",
  FAILED = "failed",
  NOT_CHECKED = "not_checked"
}

/**
 * What one quality check found on one run.
 *
 * Parameters
 * ----------
 * name : `str`
 * A short, stable name for the gate, such as ``"flat_noise"``. Tests and
 * the UI match on it, so it must not be reworded once in use.
 * status : `GateStatus`
 * Whether the check passed, failed, or could not be run.
 * measured_value : `float` or `None`
 * The number the check measured, if it measures one.
 * limit : `float` or `None`
 * The limit the measured value was compared with, if there is one.
 * limit_source : `str` or `None`
 * Where the limit came from, such as ``"camera profile (measured)"`` or
 * ``"validated on M 57 only"``.
 * detail : `str`
 * One plain sentence. For a failed gate it says what is wrong. For a
 * ``not_checked`` gate it says why the check could not run.
 */
export interface GateResult {
  name: string;
  status: GateStatus;
  measured_value?: number | null;
  limit?: number | null;
  limit_source?: string | null;
  detail?: string;
}

/**
 * Which camera profile a pipeline run used, and the numbers from it.
 *
 * A camera profile holds facts about one camera model (see
 * `astrometricslib.models.camera_profile`). Recording it on each summary
 * lets a reader see which assumptions a result rests on, in particular
 * whether the camera was recognised at all.
 */
export interface AppliedCameraProfile {
  camera_name?: string | null;
  profile_name: string;
  is_generic_fallback: boolean;
  clip_ceiling_adu: number;
  clip_ceiling_source: string;
  saturation_threshold_adu: number;
  saturation_threshold_source: string;
  saturation_threshold_can_be_reached: boolean;
  has_quantum_efficiency_curve: boolean;
}

/**
 * A dot of light in one picture, which might be an asteroid.
 */
export interface FrameDetection {
  frame_path: string;
  timestamp: number;
  pixel_x: number;
  pixel_y: number;
  right_ascension_deg: number;
  declination_deg: number;
  brightness?: number | null;
  picture_brightness_level?: number | null;
  astrometric_error_arcsec?: number | null;
  astrometric_error_ra_arcsec?: number | null;
  astrometric_error_dec_arcsec?: number | null;
  astrometric_error_correlation?: number | null;
  exposure_s?: number | null;
}

/**
 * The calculated path (speed, direction) of an object across pictures.
 */
export interface MovingObjectTrack {
  right_ascension_rate_arcsec_per_hour: number;
  declination_rate_arcsec_per_hour: number;
  total_rate_arcsec_per_hour: number;
  linear_fit_r_squared: number;
  residual_rms_right_ascension_arcsec?: number | null;
  residual_rms_declination_arcsec?: number | null;
  astrometric_error_arcsec?: number | null;
  astrometric_error_ra_arcsec?: number | null;
  astrometric_error_dec_arcsec?: number | null;
  residual_limit_arcsec?: number | null;
  astrometric_error_assumed?: boolean | null;
  fit_start_timestamp: number;
  fit_end_timestamp: number;
}

/**
 * Tracks how far a possible asteroid made it through the checking process.
 *
 * Several tests are run to see if a moving dot is really an asteroid.
 * This shows if it passed all tests, or at which step it was rejected
 * (e.g., it was just a dead pixel).
 */
export enum CascadeStage {
  REFERENCE_FRAME_CONFIRMED = "reference_frame_confirmed",
  RATE_LINEARITY_CONFIRMED = "rate_linearity_confirmed",
  EPHEMERIS_MATCHED = "ephemeris_matched",
  REJECTED_SINGLE_FRAME = "rejected_single_frame",
  REJECTED_STATIONARY_SKY = "rejected_stationary_sky",
  REJECTED_STATIONARY_PIXEL = "rejected_stationary_pixel",
  REJECTED_NONLINEAR_OR_OUT_OF_RANGE_RATE = "rejected_nonlinear_or_out_of_range_rate",
  REJECTED_NON_MONOTONIC = "rejected_non_monotonic"
}

/**
 * A match between the detected object and a real, known asteroid.
 *
 * The object's speed and location are compared against databases
 * (like SkyBoT) that predict where known asteroids should be.
 */
export interface EphemerisMatch {
  designation: string;
  angular_separation_arcsec: number;
  first_detection_separation_arcsec?: number | null;
  last_detection_separation_arcsec?: number | null;
}

/**
 * A potential asteroid tracked across several pictures.
 *
 * It holds all the individual detections, its calculated path, and
 * whether it matched any known asteroids.
 */
export interface AsteroidDetectionCandidate {
  id: string;
  target_id: string;
  frame_detections?: FrameDetection[];
  track?: MovingObjectTrack | null;
  cascade_stage: CascadeStage;
  ephemeris_match?: EphemerisMatch | null;
}

/**
 * What a measurement describes. There is no night or target level.
 *
 * ``LIGHT_CURVE`` and ``SPECTRUM`` are the levels of a star's own products.
 * They hold judgements of how far to trust one star's light curve or one
 * star's spectrum, never the measurements the product itself carries.
 */
export enum SubjectLevel {
  FRAME = "frame",
  STACK = "stack",
  RUN = "run",
  LIGHT_CURVE = "light_curve",
  SPECTRUM = "spectrum"
}

/**
 * Whether a value was measured, assumed, or not measured at all.
 */
export enum MeasurementStatus {
  MEASURED = "measured",
  ASSUMED = "assumed",
  NOT_MEASURED = "not_measured"
}

/**
 * How a stored row came to exist.
 */
export enum MeasurementOrigin {
  MEASURED = "measured",
  BACKFILLED = "backfilled"
}

/**
 * How a limit was obtained, from most fixed to most data-driven.
 */
export enum LimitTier {
  GEOMETRY = "geometry",
  SENSOR_PROFILE = "sensor_profile",
  PHYSICAL_BUDGET = "physical_budget",
  DESIGN_ESTIMATE = "design_estimate",
  OWN_BASELINE = "own_baseline",
  VALIDATED_DATASET = "validated_dataset",
  PROCESSING_SETTING = "processing_setting",
  TUNED_PARAMETER = "tuned_parameter"
}

/**
 * The thing a measurement is about.
 *
 * Parameters
 * ----------
 * level : `SubjectLevel`
 * Whether the subject is a frame, a stack or a run.
 * subject_id : `str`
 * A stable id: target plus relative frame path, stack id or run id.
 * Never a mount path.
 * target_id : `str` or `None`
 * The target the subject belongs to.
 * observing_night_id : `str` or `None`
 * A plain time label for the observing night.
 * capture_setting_id : `int` or `None`
 * Row in the capture-setting table.
 * channel : `str` or `None`
 * The color channel for a one-shot-color camera, else ``None``.
 * variant : `str` or `None`
 * ``None`` for a library stack (and for every frame and run). For a
 * subset stack made from some of a library stack's frames, the subset's
 * label. A reader filters on this field; it never has to parse the
 * subject id for ``_subsets/``.
 */
export interface QualitySubject {
  level: SubjectLevel;
  subject_id: string;
  target_id?: string | null;
  observing_night_id?: string | null;
  capture_setting_id?: number | null;
  channel?: string | null;
  variant?: string | null;
}

/**
 * One limit that a measurement can be compared with.
 *
 * Parameters
 * ----------
 * value : `float` or `None`
 * The limit itself. ``None`` when the limit could not be computed.
 * unit : `str`
 * The unit of `value`, such as ``"arcsec"``.
 * tier : `LimitTier`
 * How the limit was obtained.
 * derivation : `str`
 * A plain-language statement of how the value was found.
 * sample_count : `int` or `None`
 * The number of samples behind the limit, when it comes from data.
 * register_entry : `str` or `None`
 * The validation register entry that holds the evidence, such as
 * ``"STK-07"``. Required when `tier` is ``validated_dataset``.
 */
export interface QualityLimit {
  value: number | null;
  unit: string;
  tier: LimitTier;
  derivation: string;
  sample_count?: number | null;
  register_entry?: string | null;
}

/**
 * One combination of equipment and exposure settings.
 *
 * Parameters
 * ----------
 * camera : `str`
 * The camera model name.
 * telescope : `str` or `None`
 * The telescope or lens name.
 * focal_length_mm : `float` or `None`
 * The focal length in millimeters.
 * pixel_scale_arcsec : `float` or `None`
 * The size of one pixel on the sky, in arcseconds per pixel, rounded to
 * `PIXEL_SCALE_SIGNIFICANT_FIGURES` significant figures.
 * filter_name : `str` or `None`
 * The filter in the light path, such as ``"L"`` or ``"Ha"``.
 * exposure_s : `float` or `None`
 * The exposure time of one frame, in seconds.
 * gain : `int` or `None`
 * The camera's gain setting (a unitless number in the FITS ``GAIN``
 * card, not electrons per ADU).
 * offset : `int` or `None`
 * The constant the camera adds to every pixel.
 * binning : `int` or `None`
 * The binning factor (1 means no binning).
 * temperature_c : `float` or `None`
 * The sensor temperature, in degrees Celsius. It says which darks a
 * calibration call means. The quality store does not keep it, because
 * a measurement's setting is the same at any temperature.
 */
export interface CaptureSetting {
  camera: string;
  telescope?: string | null;
  focal_length_mm?: number | null;
  pixel_scale_arcsec?: number | null;
  filter_name?: string | null;
  exposure_s?: number | null;
  gain?: number | null;
  offset?: number | null;
  binning?: number | null;
  temperature_c?: number | null;
}

/**
 * One measured fact about a subject.
 *
 * Parameters
 * ----------
 * metric : `str`
 * A registered metric name, such as ``"frame.star_width_moffat_arcsec"``.
 * definition_version : `int`
 * The registered definition version of that metric.
 * subject : `QualitySubject`
 * What the measurement is about.
 * status : `MeasurementStatus`
 * Measured, assumed or not measured.
 * value : `float` or `None`
 * The value. ``None`` exactly when the status is ``not_measured``.
 * uncertainty : `float` or `None`
 * The uncertainty of the value, in the same unit.
 * sample_count : `int` or `None`
 * The number of samples behind the value, such as the number of stars.
 * reason : `str`
 * Why the value is missing or assumed. Required for ``not_measured``.
 * check_outcome : `GateStatus` or `None`
 * For a self-check, whether it passed, failed or was not checked.
 * check_limit : `QualityLimit` or `None`
 * For a self-check, the limit it used.
 * action_taken : `str` or `None`
 * For a processing decision, what was done, such as
 * ``"frame moved to _excluded/"``.
 * origin : `MeasurementOrigin`
 * Whether a pipeline run wrote the row or it was backfilled.
 * pipeline_version : `str` or `None`
 * The pipeline version. ``None`` when a backfilled row did not record it.
 * run_id : `str`
 * The job id, or a generated id when there was no job.
 * job_id : `str` or `None`
 * A soft link to the activity record of the job.
 * measured_at : `datetime`
 * When the measurement was made. It must carry a time zone.
 * row_id : `int` or `None`
 * The store's row id. Filled only when the measurement is read back.
 * unit : `str` or `None`
 * The metric's unit from its declaration. Not stored:
 * `query_measurements` fills it on a read.
 */
export interface QualityMeasurement {
  metric: string;
  definition_version: number;
  subject: QualitySubject;
  status: MeasurementStatus;
  value?: number | null;
  uncertainty?: number | null;
  sample_count?: number | null;
  reason?: string;
  check_outcome?: GateStatus | null;
  check_limit?: QualityLimit | null;
  action_taken?: string | null;
  origin: MeasurementOrigin;
  pipeline_version?: string | null;
  run_id: string;
  job_id?: string | null;
  measured_at: string;
  row_id?: number | null;
  unit?: string | null;
}

/**
 * Gain and read noise measured at one camera setting.
 *
 * Gain and read noise change with the camera's gain setting, offset and
 * binning, so a measurement belongs to exactly one setting. A measurement
 * that could not be made has the status ``not_measured`` and a reason, and
 * holds no numbers.
 *
 * Attributes
 * ----------
 * status : `MeasurementStatus`
 * ``measured`` or ``not_measured``.
 * reason : `str` or `None`
 * Why nothing was measured. `None` when ``status`` is ``measured``.
 * camera_id : `str`
 * The camera the frames came from.
 * gain : `int` or `None`
 * The camera's gain setting (or the ISO of a DSLR), or `None` when it
 * is not a number.
 * offset : `int` or `None`
 * The camera offset, or `None` when it is not a number.
 * binning : `str`
 * The binning, such as ``"1x1"``.
 * temperature_c : `float` or `None`
 * The mean sensor temperature of the frames, in degrees C.
 * exposure_s : `float` or `None`
 * The exposure of the flat frames, in seconds.
 * gain_e_per_adu : `float` or `None`
 * The conversion gain: the median over the flat pairs.
 * gain_spread_e_per_adu : `float` or `None`
 * The sample standard deviation of the gain over the flat pairs. It
 * says how steady the pairs agree, not how accurate the gain is.
 * read_noise_adu : `float` or `None`
 * The read noise in ADU (RMS, root mean square): the median over the
 * bias pairs. This is the figure the noise model uses.
 * read_noise_adu_robust : `float` or `None`
 * The same noise from the median absolute deviation, which ignores hot
 * pixels and cosmic-ray hits. Kept for the record only.
 * read_noise_e : `float` or `None`
 * The read noise in electrons: ``read_noise_adu`` times the gain.
 * signal_level_adu : `float` or `None`
 * The mean flat signal, bias removed, in ADU. A gain from one signal
 * level cannot show whether the sensor is linear (a full photon
 * transfer curve uses many levels), so the level is recorded.
 * region_shape_pixels : `list` [`int`] or `None`
 * The height and width, in pixels, of the central region measured
 * (two numbers).
 * flat_pair_count : `int`
 * Flat pairs that gave a gain.
 * bias_pair_count : `int`
 * Bias pairs that gave a read noise.
 * pair_gains_e_per_adu : `list` [`float`]
 * The gain of each flat pair.
 * pair_read_noises_adu : `list` [`float`]
 * The read noise of each bias pair, in ADU.
 * flat_frame_count : `int`
 * Flat frames read.
 * bias_frame_count : `int`
 * Bias frames read.
 * provenance : `str` or `None`
 * A sentence for the camera profile: the method, frames, region and
 * date. `None` when nothing was measured.
 * saved : `bool`
 * `True` when the values were written to the camera profile.
 * backup_path : `str` or `None`
 * The config backup made before the write, if one was made.
 * notes : `list` [`str`]
 * Plain sentences about choices the measurement made, such as other
 * flat groups that were not used.
 */
export interface SensorNoiseMeasurement {
  status: MeasurementStatus;
  reason?: string | null;
  camera_id: string;
  gain: number | null;
  offset: number | null;
  binning: string;
  temperature_c?: number | null;
  exposure_s?: number | null;
  gain_e_per_adu?: number | null;
  gain_spread_e_per_adu?: number | null;
  read_noise_adu?: number | null;
  read_noise_adu_robust?: number | null;
  read_noise_e?: number | null;
  signal_level_adu?: number | null;
  region_shape_pixels?: number[] | null;
  flat_pair_count?: number;
  bias_pair_count?: number;
  pair_gains_e_per_adu?: number[];
  pair_read_noises_adu?: number[];
  flat_frame_count?: number;
  bias_frame_count?: number;
  provenance?: string | null;
  saved?: boolean;
  backup_path?: string | null;
  notes?: string[];
}

/**
 * One fitted curve of a star's radial profile.
 *
 * Parameters
 * ----------
 * model : `str`
 * ``"moffat"`` or ``"gaussian"``.
 * fitted : `bool`
 * `True` when the fit worked. When `False`, the numbers are `None`
 * and ``reason`` says why.
 * reason : `str` or `None`
 * Why the fit failed.
 * fwhm_px : `float` or `None`
 * Full width at half maximum of this one-star fit, in pixels.
 * estimator : `str` or `None`
 * The `StarWidthEstimator` whose ratio puts ``fwhm_px`` on the
 * library's one star-width scale: ``"frame Moffat"`` for the Moffat
 * fit, ``"frame Gaussian"`` for the Gaussian fit. The frame estimators
 * are medians over many stars, so for one star the scaled width is an
 * estimate.
 * fwhm_on_scale_px : `float` or `None`
 * ``fwhm_px`` on the one star-width scale (the per-frame Gaussian of
 * the brightest stars), in pixels, comparable with every other width
 * the library records.
 * fwhm_arcsec : `float` or `None`
 * The same width in arcseconds, when the header gives a pixel scale.
 * peak : `float` or `None`
 * The curve's value at the center, above the sky, in image units.
 * beta : `float` or `None`
 * Moffat power index (the Gaussian has none).
 * center_x, center_y : `float` or `None`
 * The fitted center, in 1-based pixels.
 * curve_radius_px, curve_values : `list` [`float`]
 * The curve drawn along the distance from the center, for plotting.
 * r_squared : `float` or `None`
 * How much of the spread of the pixel values the curve explains.
 */
export interface ProfileFit {
  model: string;
  fitted: boolean;
  reason?: string | null;
  fwhm_px?: number | null;
  estimator?: string | null;
  fwhm_on_scale_px?: number | null;
  fwhm_arcsec?: number | null;
  peak?: number | null;
  beta?: number | null;
  center_x?: number | null;
  center_y?: number | null;
  curve_radius_px?: number[];
  curve_values?: number[];
  r_squared?: number | null;
}

/**
 * One term of the Fourier fit to the brightness around the ring.
 *
 * The fit is to the ring pixels divided by the mean at their radius, as a
 * constant plus ``a cos(m t) + b sin(m t)`` for each order ``m``, where
 * ``t`` is the direction angle (from +y toward +x).
 *
 * Parameters
 * ----------
 * order : `int`
 * The number of lobes: 1 is one-sided, 2 is oval, 3 is three-fold.
 * amplitude : `float`
 * The size of the term as a fraction of the constant term. It is
 * biased upward when the signal is weak: noise alone gives a positive
 * amplitude.
 * amplitude_error : `float`
 * The 1 sigma uncertainty of ``amplitude``, from the scatter of the
 * fit residuals and the covariance of the fit.
 * amplitude_debiased : `float`
 * ``amplitude`` with the expected noise contribution removed (zero
 * when the amplitude is below the noise).
 * significance : `float`
 * ``amplitude`` divided by ``amplitude_error``.
 * significant : `bool`
 * `True` when ``significance`` reaches the declared threshold.
 * direction_deg : `float`
 * The direction of the pattern's brightest lobe, from +y toward +x,
 * from 0 up to ``360 / order``. The other lobes follow at steps of
 * ``360 / order``.
 */
export interface RingHarmonic {
  order: number;
  amplitude: number;
  amplitude_error: number;
  amplitude_debiased: number;
  significance: number;
  significant: boolean;
  direction_deg: number;
}

/**
 * A neighbor star whose light was left out of the ring.
 *
 * Parameters
 * ----------
 * x, y : `float`
 * The neighbor's position, in 1-based pixels.
 * mask_radius_px : `float`
 * Pixels within this distance of the neighbor were left out.
 * pixels_masked : `int`
 * How many ring pixels this neighbor's mask removed (pixels already
 * removed by an earlier neighbor are not counted again).
 */
export interface RingNeighbor {
  x: number;
  y: number;
  mask_radius_px: number;
  pixels_masked: number;
}

/**
 * How likely one detection is to be a point source, and what the fit gave.
 *
 * Parameters
 * ----------
 * probability : `float` or `None`
 * The probability that the detection is a point source (a star), from 0
 * to 1, with a prior of 0.5. Detections below 0.05 are left out of the
 * star list, so a listed detection has at least that. It is 0.5 when the
 * detection could not be tested (``status`` says why). `None` when not
 * set. One status is the exception to the floor: a detection that a
 * bright catalog star sits on stays listed however low this is.
 * qfit : `float` or `None`
 * The fit residual of the image's own star shape, relative to the flux
 * (photutils' ``qfit``). A star is small; an extended source is large.
 * `None` when the detection was not fitted.
 * cfit : `float` or `None`
 * The residual of the central pixel, relative to the flux (photutils'
 * ``cfit``). `None` when the detection was not fitted.
 * snr : `float` or `None`
 * The signal-to-noise ratio in an aperture, with the background and noise
 * read from a ring around the detection. `None` when not measured.
 * status : `str`
 * ``"tested"``, ``"saturated"`` (a saturated star is not tested),
 * ``"untested"`` (the image had too few clean stars, or the fit failed)
 * or ``"kept_bright_star"`` (the test called the image extended, but a
 * catalog star too bright to be missed sits on it, so it is listed; its
 * scores stay as a note).
 */
export interface PointSourceScore {
  probability?: number | null;
  qfit?: number | null;
  cfit?: number | null;
  snr?: number | null;
  status?: string;
}

/**
 * One star the star finder reported.
 *
 * Parameters
 * ----------
 * x, y : `float`
 * The star's position in 1-based pixels (as in FITS and DS9): the
 * center of the first pixel is (1, 1). Same convention as
 * `StarProfileMeasurement`.
 * flux : `float`
 * The finder's brightness for the star, in image units. For a merged
 * star it is the sum of the reports that were merged.
 * merged : `bool`
 * `True` when two or more reports of one star were merged into this
 * detection. The position is that of the brightest report.
 * point_source : `PointSourceScore` or `None`
 * The point-source scores. `None` when the test did not run on this
 * search (a color frame, or a caller that asked for the raw finder).
 */
export interface StarDetection {
  x: number;
  y: number;
  flux: number;
  merged?: boolean;
  point_source?: PointSourceScore | null;
}

/**
 * The stars one of the library's star finders found in one image.
 *
 * Parameters
 * ----------
 * finder : {``"astrometry"``, ``"daofind"``}
 * Which finder searched: the astrometry run's finder (a sky map that
 * follows the image, merged double reports, a color image searched on
 * a smaller averaged copy) or the plain DAOStarFinder on one sky level.
 * sky_level : `float` or `None`
 * The one sky level subtracted before a ``"daofind"`` search, in image
 * units. `None` for ``"astrometry"``, which subtracts a sky map.
 * noise : `float`
 * The sky noise the threshold was set from, in image units, on the
 * plane that was searched.
 * kernel_fwhm_px : `float`
 * The star width, in pixels of the searched plane, that sized the
 * finder's star-shaped template. It is a setting of the search, not a
 * measured star width.
 * threshold_sigma : `float`
 * How many noise levels above the sky a star had to stand.
 * binned_on_color : `bool`
 * `True` when the astrometry finder searched an averaged, smaller copy
 * of a color image. Positions are given back in full image pixels.
 * debayered : `bool`
 * `True` when a raw color mosaic was first turned into a color image
 * of 2 by 2 super-pixels. Positions are given back in the raw frame's
 * pixels.
 * star_width_px : `float` or `None`
 * Only for the ``"astrometry"`` search of one saved file: the star width
 * measured on the image, in pixels, put on the library's one star-width
 * scale. It sizes the photometry circle. `None` when no star could be
 * measured, or for another search.
 * star_width_estimator : `str` or `None`
 * The `StarWidthEstimator` that measured ``star_width_px``: ``"stack
 * Gaussian"`` for a stack of two or more frames, else ``"frame
 * Gaussian, brightest stars"``. `None` with no width.
 * aperture_radius_px : `float` or `None`
 * Only for the ``"astrometry"`` search of one saved file: the radius, in
 * image pixels, of the circle photometry measures each star in, sized
 * from ``star_width_px``. `None` for another search.
 * stars : `list` [`StarDetection`]
 * The stars, brightest first. ``x`` and ``y`` are 1-based pixels (as
 * in FITS and DS9), as in `visualization.measure_star`. Each has
 * a ``point_source`` score when the point-source test ran.
 * ``flux`` is the finder's own brightness: the sum of the
 * sky-subtracted pixel values inside the template's footprint (a
 * circle about 1.5 template widths across), in image units, on the
 * searched plane. It is not the star's total light. For a merged star it
 * is the sum of the merged reports, and ``merged`` is `True`.
 * star_count : `int`
 * The number of stars (the length of ``stars``).
 */
export interface FoundStars {
  finder: "astrometry" | "daofind";
  sky_level: number | null;
  noise: number;
  kernel_fwhm_px: number;
  threshold_sigma: number;
  binned_on_color?: boolean;
  debayered?: boolean;
  star_width_px?: number | null;
  star_width_estimator?: string | null;
  aperture_radius_px?: number | null;
  stars: StarDetection[];
  star_count: number;
}

/**
 * The radial profile and a straight cut for one star.
 *
 * A cut at any angle can be rebuilt from ``cutout``. With ``a`` the angle in
 * radians, and ``center_x``, ``center_y`` as above, take for each
 * ``k = -n .. n`` (``n = floor(cut_half_length_px / cut_step_px)``) the
 * distance ``t = k * cut_step_px`` and the 1-based image position
 * ``(center_x + t sin a, center_y + t cos a)``. Convert it to a position in
 * the cutout, ``column = x - cutout_origin_x`` and ``row = y -
 * cutout_origin_y`` (0-based), and read the value by bilinear
 * interpolation of the four surrounding cutout pixels. Keep a point only
 * when it lies inside the image (1-based x from 1 to the image width, y from
 * 1 to the height; a point whose neighbors are `None` has no value). The
 * value is already sky-subtracted, and ``cut_distance_px`` is ``t``.
 *
 * Pixel positions are 1-based, as in FITS and DS9: the center of the first
 * pixel is (1, 1). ``x`` runs along the columns and ``y`` along the rows.
 *
 * Every direction on the image in this result (the cut, the ring bins,
 * the ring harmonics and the long axis of the star's core) is one angle
 * convention: degrees from +y (increasing row) toward +x (increasing
 * column). So a cut at ``star_elongation_angle_deg`` runs along the long
 * axis.
 *
 * Parameters
 * ----------
 * path : `str`
 * The image that was measured.
 * color_note : `str` or `None`
 * Says that a color image was averaged over its channels. `None` for
 * a single-channel image.
 * clicked_x, clicked_y : `float`
 * The position that was asked for.
 * center_x, center_y : `float`
 * The center after refining to the brightness-weighted centroid.
 * radius_px : `float`
 * The radius of the profile.
 * radius_from_star_width : `bool`
 * `True` when the radius, or the cut length, was taken from the star
 * width instead of from the caller.
 * sky : `float`
 * The sky level (sigma-clipped median of the annulus), in image units.
 * sky_noise : `float`
 * The sky scatter (sigma-clipped standard deviation of the annulus).
 * sky_pixel_count : `int`
 * How many annulus pixels were kept for the sky.
 * pixel_scale_arcsec : `float` or `None`
 * The pixel scale from the header.
 * profile_radius_px, profile_values : `list` [`float`]
 * For each pixel within the radius: its distance from the center and
 * its value minus the sky.
 * peak : `float`
 * The brightest pixel within the radius, minus the sky.
 * peak_raw : `float`
 * The same pixel's raw value.
 * image_maximum : `float`
 * The largest value in the whole image.
 * clipped : `bool`
 * `True` when the peak looks clipped: at least two pixels share the
 * peak value and the peak is at or near the image maximum.
 * clipped_reason : `str`
 * A plain sentence about the clipped check.
 * moffat, gaussian : `ProfileFit`
 * The two fits.
 * cut_angle_deg : `float`
 * The angle of the cut, measured from +y toward +x.
 * cut_half_length_px : `float`
 * How far the cut reaches each way from the center.
 * cut_distance_px, cut_values : `list` [`float`]
 * The cut: signed distance from the center (positive toward the
 * direction of the angle) and value minus the sky.
 * cut_step_px : `float`
 * The spacing of the cut samples.
 * cutout : `list` [`list` [`float` or `None`]]
 * A square piece of the image, value minus the sky, as a list of rows.
 * Its side is ``2 * ceil(cut_half_length_px) + 3`` pixels, centered on
 * the pixel nearest the center. Rows increase with the image's y, as
 * in the file (the first row is the lowest y), and columns with x. A
 * pixel outside the image, or not finite, is `None`.
 * cutout_origin_x, cutout_origin_y : `int`
 * The 1-based image pixel of the cutout's first column and first row.
 * They may be zero or negative when the star is near an edge.
 * snapped : `bool`
 * `True` when a search radius was given and the center moved at least
 * one pixel from the click.
 * snap_distance_px : `float`
 * How far the final center is from the clicked position.
 * star_found : `bool`
 * `False` when the profile does not look like a star. The data are
 * still returned.
 * not_a_star_reason : `str` or `None`
 * The sentence to show when ``star_found`` is `False`.
 * ring_inner_px, ring_outer_px : `float`
 * The radii of the "around the star" ring, in pixels. The inner one is
 * where the mean brightness falls below a small fraction of the peak;
 * the outer one is a margin beyond where it falls to twice the sky
 * noise.
 * ring_sky : `float`
 * The sky level at the star's center that the ring's values are
 * measured above. It comes from a tilted plane fitted far outside the
 * star's glow, so it can be lower than ``sky``, and a smooth gradient
 * of the sky is removed from the ring.
 * ring_bin_angle_deg, ring_bin_values, ring_bin_counts : `list`
 * The ring's brightness by direction: for each 5 degree bin that holds
 * a pixel, the middle angle (from +y toward +x), the mean value above
 * the sky of its unmasked pixels, and how many pixels that is.
 * ring_harmonics : `list` [`RingHarmonic`]
 * The Fourier terms, orders 1 to 8. Empty when the ring could not be
 * analyzed (see ``ring_note``).
 * ring_constant : `float` or `None`
 * The fitted constant term, in units of the divisor (the radial mean,
 * held at a floor of a few sky noise). It is 1 where the divisor is
 * the radial mean, and lower where the floor applies.
 * ring_scale_value : `float` or `None`
 * The mean, over the fitted pixels, of the radial mean brightness. The
 * brightness drawn for a direction ``t`` is ``ring_scale_value *
 * ring_constant * (1 + sum of amplitude * cos(order * (t -
 * direction)))`` over the orders that are significant.
 * ring_neighbors : `list` [`RingNeighbor`]
 * The neighbor stars left out of the ring.
 * ring_masked_neighbor_count : `int`
 * How many neighbors removed at least one ring pixel.
 * ring_masked_fraction : `float`
 * The fraction of the ring's pixels that the neighbor masks removed.
 * ring_note : `str` or `None`
 * A sentence that says why the ring could not be analyzed, or `None`.
 * peak_over_sky_noise : `float`
 * The brightest pixel above the sky divided by the sky noise (one
 * standard deviation of a sky pixel). It is the peak's height in noise
 * levels, not the signal-to-noise ratio of the star's total light.
 * edge_distance_px : `float`
 * How far the star's center is from the nearest image edge, in pixels.
 * coverage_fraction : `float`
 * The share of the sky ring's area (the outer radius of the photometry
 * sky ring) that lies inside the image and holds a real value.
 * aperture_radius_px, sky_inner_px, sky_outer_px : `float`
 * The photometry circle and the radii of its sky ring, in pixels.
 * circle_neighbor_count : `int`
 * How many bright neighbors crowd the photometry circle.
 * sky_ring_neighbor_count : `int`
 * How many neighbors lie in the photometry sky ring.
 * star_elongation : `float` or `None`
 * The star's core elongation, long axis divided by short axis (1 is
 * round), from the second moments of its light. It is the one-star form
 * of the estimator that makes the frame's `frame.star_elongation`. `None`
 * when ``star_shape_judgeable`` is `False`.
 * star_elongation_angle_deg : `float` or `None`
 * The direction of the long axis, from 0 up to but not including 180
 * degrees, from +y (increasing row) toward +x (increasing column), the
 * convention of the cut. It is set by noise for a round star. `None`
 * when the shape is not judgeable.
 * star_elongation_position_angle_deg : `float` or `None`
 * The same direction on the sky: the position angle from north toward
 * east, 0 up to but not including 180 degrees, from the image's plate
 * solution. `None` when the shape is not judgeable or the image has no
 * plate solution.
 * star_shape_judgeable : `bool`
 * `True` when the frame measurement would accept this star: bright
 * enough, not clipped, no close neighbor, inside the image, and a
 * Moffat fit within its limits.
 * star_shape_note : `str` or `None`
 * The short reason the shape is not judgeable (for example "a neighbor
 * is too close"), or `None`.
 * star_shape_detail : `str` or `None`
 * The same reason as a full sentence, or `None`.
 * trailing_elongation_limit : `float` or `None`
 * The elongation above which one star counts as trailed.
 * The library fills it in; `None` when it is not known.
 */
export interface StarProfileMeasurement {
  path: string;
  color_note?: string | null;
  clicked_x: number;
  clicked_y: number;
  center_x: number;
  center_y: number;
  radius_px: number;
  radius_from_star_width: boolean;
  sky: number;
  sky_noise: number;
  sky_pixel_count: number;
  pixel_scale_arcsec?: number | null;
  profile_radius_px: number[];
  profile_values: number[];
  peak: number;
  peak_raw: number;
  image_maximum: number;
  clipped: boolean;
  clipped_reason: string;
  moffat: ProfileFit;
  gaussian: ProfileFit;
  cut_angle_deg: number;
  cut_half_length_px: number;
  cut_distance_px: number[];
  cut_values: number[];
  cut_step_px: number;
  cutout: (number | null)[][];
  cutout_origin_x: number;
  cutout_origin_y: number;
  snapped: boolean;
  snap_distance_px: number;
  star_found: boolean;
  not_a_star_reason?: string | null;
  ring_inner_px: number;
  ring_outer_px: number;
  ring_sky: number;
  ring_bin_angle_deg: number[];
  ring_bin_values: number[];
  ring_bin_counts: number[];
  ring_harmonics: RingHarmonic[];
  ring_constant?: number | null;
  ring_scale_value?: number | null;
  ring_neighbors: RingNeighbor[];
  ring_masked_neighbor_count: number;
  ring_masked_fraction: number;
  ring_note?: string | null;
  peak_over_sky_noise?: number;
  edge_distance_px?: number;
  coverage_fraction?: number;
  aperture_radius_px?: number;
  sky_inner_px?: number;
  sky_outer_px?: number;
  circle_neighbor_count?: number;
  sky_ring_neighbor_count?: number;
  star_elongation?: number | null;
  star_elongation_angle_deg?: number | null;
  star_elongation_position_angle_deg?: number | null;
  star_shape_judgeable?: boolean;
  star_shape_note?: string | null;
  star_shape_detail?: string | null;
  trailing_elongation_limit?: number | null;
}

/**
 * A night's schedule as the apps read it.
 */
export interface ObservationSchedule {
  id: string;
  /** The observing night, ``YYYY-MM-DD``: the local date it begins. */
  night: string;
  /** The equipment the night is planned for. */
  configuration_id: string;
  /** ``suggested``, ``dismissed``, ``planned``, ``running``, ``complete`` or ``incomplete``. */
  status: string;
  /** Why it has this status, in one sentence. */
  reason?: string;
  observations?: Observation[];
  /** The night's own calibration frames, which belong to no target: dark, flat and bias rows. They are taken after the targets, together with those of the observations, equal ones once: flats first, then darks and biases. */
  calibration?: ExposureRequest[];
  /** Of each row of `calibration`, in order, the frames taken: the library's frames of the night at its settings, at most its count. Worked out when the schedule is read and not stored, so `update` does not take it. `None` in a list of schedules. */
  calibration_taken?: number[] | null;
  checklist?: ChecklistItem[];
  weather?: WeatherSample[];
  faults?: Fault[];
  /** The job that ran or suggested it. */
  job_id?: string | null;
  created_at?: string;
  /** Counts the changes. A change made from an older copy is refused. */
  revision?: number;
  /** The Moon this night. `None` when the site is not known. */
  moon?: NightMoon | null;
  /** Pictures of the sky planned tonight. */
  light_frames?: number;
  /** Those taken. */
  light_frames_taken?: number;
  /** Time the ones still to take need, in seconds. */
  light_left_s?: number;
  /** The Sun's noon at the telescope with which this night begins. A picture taken from then on is from this night, whatever zone a screen is in. `None` when the site is not known. */
  night_starts_utc?: string | null;
  /** When the Sun sets before this night. */
  sunset_utc?: string | null;
  /** When it is fully dark (Sun 18 degrees down). `None` if it never is. */
  dark_starts_utc?: string | null;
  /** When full darkness ends. */
  dark_ends_utc?: string | null;
  /** When the Sun rises after this night. */
  sunrise_utc?: string | null;
  /** The night's own calibration frames and those of its observations, equal rows merged, in the order they are taken: flats, then darks, then biases. */
  night_darks?: DarkRow[];
  /** The night in running order: before each target its gap and setup, the calibration frames last. */
  night_events?: NightEvent[];
}

/**
 * The cloud of the planned night, hour by hour.
 */
export interface CloudForecast {
  /** From sunset to sunrise, in order. */
  hours?: CloudHour[];
  /** When the forecast was had. `None` with no hours. */
  fetched_at_utc?: string | null;
  /** The Moon that night. `None` when the site is not known. */
  moon?: NightMoon | null;
}

/**
 * The newest picture's quality, each value with whether it is off.
 */
export interface ImageQuality {
  /** The picture's file, as Last Image reads it. */
  path: string;
  /** Whether values can come. `False` for a picture that is no light frame, such as a dark, a bias or a test picture. */
  is_measurable?: boolean;
  /** The width of the stars. */
  star_width_arcsec?: number | null;
  star_width_is_off?: boolean;
  /** How far the stars moved since the session's first picture. */
  drift_px?: number | null;
  drift_is_off?: boolean;
  /** The share of the brightest stars listed that have saturated pixels. */
  saturated_stars_percent?: number | null;
  saturated_stars_is_off?: boolean;
  /** How much the camera's read noise adds to the noise. `None` when that noise was not measured at the frame's setting. */
  camera_noise_percent?: number | null;
  camera_noise_is_off?: boolean;
  /** Whether the picture shows spectra. */
  is_spectral?: boolean;
  /** The brightest part of the main spectrum, in percent of the camera's limit. */
  spectrum_brightness_percent?: number | null;
  spectrum_brightness_is_off?: boolean;
  /** How wide the main spectrum is across its length. */
  spectrum_width_px?: number | null;
  /** "good", "clouded", "trailed", "out_of_focus" or "drifting". `None` when the picture was not judged. */
  verdict?: string | null;
}

/**
 * What a typed name means, before a target is made of it.
 */
export interface TargetLookup {
  /** The library target the name means. `None` when there is none. */
  target_id?: string | null;
  /** Whether a target can be made from the name alone: its position is known or it moves. */
  found?: boolean;
}

/**
 * An observation as the apps read it.
 */
export interface Observation {
  id: string;
  target_id: string;
  /** The equipment it is planned for. */
  configuration_id?: string | null;
  /** The observing night, ``YYYY-MM-DD``. `None` until it has one. */
  night?: string | null;
  /** ``suggested``, ``dismissed``, ``planned``, ``running``, ``complete`` or ``incomplete``. */
  status: string;
  plan?: ObservationPlan;
  /** What was taken. `None` with no frames. */
  captured?: CapturedFrames | null;
  /** What is left to take and how long it takes. `None` when nothing is left, or the plan has no exposures. */
  remaining?: RemainingTime | null;
  /** The dark and flat rows that the library does not hold for the light rows and the plan does not ask for, ready to be added to the plan. Empty when nothing is missing, or when it cannot be told. */
  missing_calibration?: ExposureRequest[];
  /** How the equipment did. `None` until frames were taken, and while they are taken. */
  performance?: ObservationPerformance | null;
  /** Why the library suggested it. Kept after you accept it. */
  suggestion?: Suggestion | null;
  /** Your own text. */
  notes?: string;
  /** The job that ran it or suggested it. `None` for a night Ekos ran. */
  job_id?: string | null;
  created_at?: string;
  /** Counts the changes. A change made from an older copy is refused. */
  revision?: number;
  /** Pictures of the sky planned. */
  light_frames?: number;
  /** Those taken. */
  light_frames_taken?: number;
  /** Time the ones left take, in seconds. */
  light_left_s?: number;
  /** The one thing to say about it. `None` when it only waits for its turn. */
  chip?: ObservationChip | null;
  /** Whether pictures were taken, so a changed plan would be another observation. */
  is_plan_fixed?: boolean;
  /** "galaxy", "nebula", "cluster" or "star". Two for a cluster with a nebula. */
  target_kinds?: string[];
  /** The target is a known variable star, or a variable star was found in its field. */
  is_variable?: boolean;
  /** Your spectra found a star with emission lines in the target's field, or the target is such a star. A possible line counts; a glowing nebula does not. */
  has_emission_star?: boolean;
  /** Of the observation being taken: how many of its pictures got each word of the live check, such as {"good": 12, "clouded": 3}. Empty for the others. */
  frame_verdicts?: Record<string, number>;
  /** When it is expected to start. `None` outside tonight's schedule and when done. */
  expected_start_utc?: string | null;
  /** When it is expected to end. */
  expected_end_utc?: string | null;
  /** ``"before_dark"``, ``"after_dawn"``, ``"overlaps"``, ``"not_up"``, ``"sets"`` or ``"late"`` when the plan cannot be kept, else `None`. */
  problem_kind?: string | null;
  /** When that happens. */
  problem_at_utc?: string | null;
  /** The one it interrupts, or that interrupts it, for ``"overlaps"``. */
  problem_target?: string | null;
  /** ``"start_time"``, ``"altitude"`` or ``"darkness"`` when the telescope waits for it. */
  wait_kind?: string | null;
  /** When that wait ends. */
  wait_until_utc?: string | null;
  /** Minutes the telescope stands still before it, after the observation before it, or after full darkness for the first one. `None` when under five. */
  gap_before_min?: number | null;
  /** Degrees between the Moon and the target in the middle of its expected time or, without one, of the time it is high enough in full darkness. `None` outside tonight's schedule. */
  moon_distance_deg?: number | null;
  /** Whether moonlight is likely to spoil it: the Moon within 30 degrees, more than half lit and up during its expected pictures or, without them, while it is high enough in full darkness. */
  moon_is_close?: boolean;
}

/**
 * A telescope or camera lens, with the safe pointing limits of its mount.
 *
 * The focal length and focal ratio describe the optic. The altitude and
 * hour angle limits, the meridian-flip point and the device protocols
 * describe the mount that carries it and the devices on it.
 * `flip_hour_angle_deg` is the one stored meridian-flip threshold;
 * `meridian_flip_delay_min` is worked out from it
 * (`Wayfinding_Library_Architecture.md` Section 5.5, Equation (3)).
 */
export interface Telescope {
  id: string;
  name: string;
  /** Effective focal length in millimetres. */
  focal_length_mm: number;
  /** Focal ratio (f/number). */
  focal_ratio?: number;
  altitude_limits_enabled?: boolean;
  min_altitude_deg?: number;
  max_altitude_deg?: number;
  hour_angle_limits_enabled?: boolean;
  max_hour_angle_hours?: number;
  /** Hour angle past transit at which a meridian flip is triggered, in degrees. */
  flip_hour_angle_deg?: number;
  /** Hardware-control protocol driving this telescope's mount. */
  mount_protocol?: string;
  /** Hardware-control protocol driving this telescope's focuser. Lives here rather than on a standalone catalog entry because the focuser has no `EquipmentCatalog` entry of its own -- it is discovered heuristically off the same connection as the mount. */
  focuser_protocol?: string;
  /** Hardware-control protocol driving this telescope's filter wheel. Lives here rather than on a standalone catalog entry for the same reason as `focuser_protocol`. */
  filter_wheel_protocol?: string;
  /** Which guider guides this telescope: 'phd2' (PHD2), 'internal' (KStars/Ekos sends the mount its own guide pulses) or 'simulator' (a stand-in guide loop). */
  guiding_protocol?: string;
}

/**
 * One row of a plan: a number of equal exposures.
 */
export interface ExposureRequest {
  frame_type: FrameType;
  filter?: FilterType;
  /** The exposure of one frame, in seconds. `None` only for a flat, whose exposure is then found automatically, and for a bias, which is taken with the camera's shortest. */
  exposure_s: number | null;
  count: number;
  delay_s?: number;
  /** The camera's gain setting (a unitless index, not electrons per ADU). None: not set. */
  gain?: number | null;
  /** The constant the camera adds to every pixel. None: not set. */
  offset?: number | null;
  /** The binning factor (1 means no binning). None: not set. */
  binning?: number | null;
}

/**
 * How the equipment did over one observing night.
 *
 * It has every field of `ObservationPerformance`, for the whole night. The
 * frames counted are those of the default equipment.
 */
export interface NightPerformance {
  /** Typical guiding error for each axis, without single jumps. Look at this first. */
  guiding_rms_arcsec?: number | null;
  /** Share of the guide frames that were lost, from 0 to 1. */
  guiding_lost_fraction?: number | null;
  /** How far off the target the first slew ended. For a night, the average of all its plate solves. */
  pointing_error_arcsec?: number | null;
  /** How fast the target moved while it was tracked. 0 when no drift shows. */
  tracking_drift_arcsec_per_min?: number | null;
  /** Largest change of the focuser temperature since the last focus. */
  focus_change_c?: number | null;
  /** Time between its exposures not spent on another observation. For a night, all the time from its first to its last picture that was not spent on a picture that is kept. */
  time_lost_s?: number | null;
  /** Remarks, one sentence or two each. */
  notes?: string[];
  /** The local date on which the night began, ``YYYY-MM-DD``. */
  night: string;
  /** The equipment that took the frames. `None` when the default equipment took none. */
  configuration_id?: string | null;
  /** The targets it photographed. */
  target_ids?: string[];
  /** Guide frames with an error too large to be normal, such as a wrong star. */
  guiding_excursions?: number | null;
  /** From the last polar alignment run of the night. */
  polar_alignment_error_arcmin?: number | null;
  /** Oldest first. */
  guiding_runs?: GuidingRun[];
  /** How each target was pointed at and tracked. */
  alignments?: Alignment[];
  /** How the telescope computer and its power did. `None` when nothing was read from it. */
  health?: NightHealth | null;
}

/**
 * The weather verdict, the enclosure and who may command the hardware.
 */
export interface SafetyStatus {
  /** Saved safety rules. */
  rule_set?: SafetyRuleSet | null;
  /** Verdict from a fresh weather reading. */
  assessment?: SafetyAssessment | null;
  /** The configured enclosure. */
  enclosure?: Enclosure | null;
  /** The enclosure's live motion state. */
  enclosure_state?: EnclosureState | null;
  /** Which capabilities this app may command. */
  delegation_policy?: DelegationPolicy | null;
}

/**
 * The gain and read noise of a camera at one setting.
 */
export interface CameraNoiseSetting {
  /** The camera's name in the configuration. */
  camera_name: string;
  /** The camera's gain setting (an index, not electrons per ADU) or a DSLR's ISO, or None when it is not a number. */
  gain: number | null;
  /** The camera offset, or None when it is not a number. */
  offset: number | null;
  /** The binning, such as "1x1". */
  binning: string;
  /** Sensor temperature of the measurement, in degrees C. */
  temperature_c?: number | null;
  /** The conversion gain in electrons per ADU, or None when only read noise is recorded. */
  gain_e_per_adu?: CameraNoiseValue | null;
  /** The read noise in electrons (RMS), or None when only the gain is recorded. */
  read_noise?: CameraNoiseValue | null;
  /** Measured when every number recorded here is measured. Partly measured when some are. Design estimate when none is. */
  status: NoiseEvidenceStatus;
}

/**
 * The reply of ``calibration:query``.
 *
 * Attributes
 * ----------
 * detail : `str`
 * The detail asked for.
 * dark_temperature_tolerance_c : `float` or `None`
 * How far, in degrees Celsius, a dark's sensor temperature may differ
 * from a light frame's and still match.
 * kind : `str` or `None`
 * The kind asked for, or `None` for all.
 * target_id : `str` or `None`
 * The target, for the target details.
 * darks, biases, flats : `list` [`dict`] or `None`
 * ``counts``: one row per calibration set, with the fields of the
 * library's `CalibrationSet` (its settings, frame count, status, reason
 * and checks) and its ``row_key``.
 * groups : `list` [`dict`] or `None`
 * ``target_match``: the target's light frames grouped by filter, gain
 * and exposure, each with the darks, biases and flats that match.
 * lights : `list` [`dict`] or `None`
 * ``target_frames``: the target's light frames counted by telescope,
 * camera, gain, exposure and filter.
 * camera_totals : `list` [`dict`] or `None`
 * ``counts``: the frame totals of each camera.
 */
export interface CalibrationQueryResult {
  detail: string;
  dark_temperature_tolerance_c?: number | null;
  kind?: string | null;
  target_id?: string | null;
  darks?: Record<string, any>[] | null;
  biases?: Record<string, any>[] | null;
  flats?: Record<string, any>[] | null;
  groups?: Record<string, any>[] | null;
  lights?: Record<string, any>[] | null;
  camera_totals?: Record<string, any>[] | null;
}

/**
 * The dark, bias or flat frames of one setting, and how good they are.
 *
 * The stacker builds one master frame from a set. The checks are
 * `GateResult` records, the same shape the stack's gates use, so a check
 * that did not run (``not_checked``) is never mistaken for one that passed.
 * The set is judged when it is asked for, from the stored numbers and the
 * current limits.
 *
 * Attributes
 * ----------
 * kind : `str`
 * ``"dark"``, ``"bias"`` or ``"flat"``.
 * camera : `str`
 * The camera name the frames are filed under.
 * telescope : `str` or `None`
 * A flat's telescope.
 * filter : `FilterType` or `None`
 * A flat's filter.
 * gain, offset, binning : `int` or `None`
 * The camera settings. The gain is the ISO of a DSLR. A value that is
 * not a whole number, or a binning that differs by axis, is `None`.
 * exposure_s : `float` or `None`
 * A dark's exposure.
 * sensor_temperature_c : `float` or `None`
 * A dark's temperature, rounded to the step the library files darks by.
 * frame_count : `int`
 * The files in the set.
 * status : `str`
 * ``"good"`` (every check that ran passed), ``"warning"`` (one failed)
 * or ``"not_checked"`` (the set is not measured yet).
 * reason : `str`
 * One plain sentence: the first problem, or that none was found, or why
 * nothing was checked.
 * unique_frame_count : `int`
 * The files with different pixels. Files not measured yet count as
 * unique.
 * measured_frame_count : `int`
 * The darks or biases whose numbers are stored. Flats are measured as
 * one set, so this is every file of a measured flat set, or 0.
 * checks : `list` [`GateResult`]
 * One record per check.
 * frames_of_concern : `list` [`FrameConcern`]
 * The frames a check singled out, at most 25.
 * measurements : `dict` [`str`, `float` or `None`]
 * The numbers behind the checks, such as the mean level.
 * smoothing_sigma_pixels : `float` or `None`
 * For a flat set, the blur the stacker would apply to its master.
 */
export interface CalibrationSet {
  kind: "dark" | "bias" | "flat";
  camera: string;
  telescope?: string | null;
  filter?: FilterType | null;
  gain?: number | null;
  offset?: number | null;
  binning?: number | null;
  exposure_s?: number | null;
  sensor_temperature_c?: number | null;
  frame_count: number;
  status: "good" | "warning" | "not_checked";
  reason: string;
  unique_frame_count: number;
  measured_frame_count?: number;
  checks?: GateResult[];
  frames_of_concern?: FrameConcern[];
  measurements?: Record<string, number | null>;
  smoothing_sigma_pixels?: number | null;
}

/**
 * The answer of ``jobs:query``.
 *
 * Only the fields that belong to the chosen ``detail`` are filled; the
 * rest stay `None`. The job, log line and warning entries have the fields
 * of the library's `JobSummary`, `JobLogLine` and `JobMeasurement`.
 *
 * Attributes
 * ----------
 * detail : `str`
 * ``"summary"``, ``"full"``, ``"log_tail"``, ``"result"`` or
 * ``"warnings"``.
 * note : `str`
 * A reminder that the text in the answer is data, not instructions.
 * count : `int` or `None`
 * A job list: how many jobs are listed.
 * offset : `int` or `None`
 * A job list: how many newer jobs were skipped.
 * truncated : `bool` or `None`
 * A job list, or the warnings: whether more follow than are listed.
 * jobs : `list` [`dict`] or `None`
 * A job list: the jobs, newest first.
 * job : `dict` or `None`
 * The one job asked for with ``job_id``.
 * log_lines : `list` [`dict`] or `None`
 * ``detail="log_tail"``: the last log lines of the job.
 * log_lines_total, log_lines_shown : `int` or `None`
 * ``detail="log_tail"``: how many lines the job wrote, and how many
 * are listed.
 * input_metrics, output_metrics : `str` or `None`
 * ``detail="result"``: the stored input and output numbers as text,
 * cut to a limit.
 * warnings : `list` [`dict`] or `None`
 * ``detail="warnings"``: the job's checks that failed.
 * check_count : `int` or `None`
 * ``detail="warnings"``: how many checks the job made in all.
 * checks_not_run_count : `int` or `None`
 * ``detail="warnings"``: how many of the job's checks could not run.
 * parameter_defaults : `list` [`str`] or `None`
 * ``detail="result"`` and ``detail="warnings"``: one line for each
 * parameter that used its default.
 */
export interface JobQueryResult {
  detail: string;
  note?: string;
  count?: number | null;
  offset?: number | null;
  truncated?: boolean | null;
  jobs?: AppJob[] | null;
  job?: AppJob | null;
  log_lines?: JobLogLine[] | null;
  log_lines_total?: number | null;
  log_lines_shown?: number | null;
  input_metrics?: string | null;
  output_metrics?: string | null;
  warnings?: JobMeasurement[] | null;
  check_count?: number | null;
  checks_not_run_count?: number | null;
  parameter_defaults?: string[] | null;
}

/**
 * One job in a few fields.
 *
 * Parameters
 * ----------
 * id : `str`
 * The job's id.
 * job_type : `str`
 * What kind of job it is, such as ``"stacking"``.
 * target_id : `str` or `None`
 * The target the job worked on.
 * status : `str`
 * ``"started"``, ``"running"``, ``"completed"``, ``"failed"`` and so on.
 * progress_done, progress_total : `int`
 * How many steps are done, out of how many. Both are zero when the
 * job did not count its steps.
 * message : `str`
 * The latest status message, whole.
 * created_at, updated_at, completed_at : `datetime.datetime` or `None`
 * UTC times.
 * is_active : `bool`
 * The job is unfinished and was updated recently.
 * looks_stale : `bool`
 * The job is unfinished but has not been updated for an hour, so its
 * process most likely died and left the row at ``started`` or
 * ``running``.
 * idle_min : `int` or `None`
 * Whole minutes since the last update, for an unfinished job.
 * input_metrics, output_metrics : `dict` [`str`, `Any`] or `None`
 * What the job was asked to do and what it stored as its result, as
 * JSON data.
 * log_file_path : `str` or `None`
 * The job's log file, when it wrote one. A pipeline run made inside
 * another job has none: its lines are in that job's file.
 * pipeline_version : `str` or `None`
 * The version of the pipeline that ran.
 * library_version : `str` or `None`
 * The version of astrometricslib that ran it.
 * parameters : `dict` [`str`, `Any`]
 * The settings the run used, after filling in the defaults.
 * camera_profile : `AppliedCameraProfile` or `None`
 * The camera profile the run used.
 * catalogs : `dict` [`str`, `str` or `None`]
 * The catalogs the pipeline reads that were on the disk, each with the
 * date of its file, or its release for Gaia.
 *
 * Notes
 * -----
 * The last five say what a pipeline run used. They are empty for a job that
 * is not one pipeline run, and for a run that was skipped, apart from
 * ``library_version``.
 */
export interface JobSummary {
  id: string;
  job_type: string;
  target_id?: string | null;
  status: string;
  progress_done?: number;
  progress_total?: number;
  message?: string;
  created_at?: string | null;
  updated_at?: string | null;
  completed_at?: string | null;
  is_active?: boolean;
  looks_stale?: boolean;
  idle_min?: number | null;
  input_metrics?: Record<string, any> | null;
  output_metrics?: Record<string, any> | null;
  log_file_path?: string | null;
  pipeline_version?: string | null;
  library_version?: string | null;
  parameters?: Record<string, any>;
  camera_profile?: AppliedCameraProfile | null;
  catalogs?: Record<string, string | null>;
}

/**
 * A job as the apps show it.
 */
export interface AppJob {
  id: string;
  job_type: string;
  target_id?: string | null;
  status: string;
  progress_done?: number;
  progress_total?: number;
  message?: string;
  created_at?: string | null;
  updated_at?: string | null;
  completed_at?: string | null;
  is_active?: boolean;
  looks_stale?: boolean;
  idle_min?: number | null;
  input_metrics?: Record<string, any> | null;
  output_metrics?: Record<string, any> | null;
  log_file_path?: string | null;
  pipeline_version?: string | null;
  library_version?: string | null;
  parameters?: Record<string, any>;
  camera_profile?: AppliedCameraProfile | null;
  catalogs?: Record<string, string | null>;
  kind?: string | null;
  label?: string;
  is_listed?: boolean;
  error_detail?: string | null;
}

/**
 * One line from a job's log.
 *
 * Parameters
 * ----------
 * time : `str`
 * When the line was written.
 * level : `str`
 * The log level, such as ``"INFO"``.
 * text : `str`
 * The message, whole.
 */
export interface JobLogLine {
  time: string;
  level: string;
  text: string;
}

/**
 * One check a job made on what it measured.
 *
 * A check compares a number with a limit. A check that failed is a warning
 * of the job.
 *
 * Parameters
 * ----------
 * pipeline : `str`
 * The pipeline that made it: the first part of the name, such as
 * ``"stacking"`` or ``"photometry"``.
 * name : `str`
 * The check's name, such as ``"stacking.gate_flat_noise"``.
 * subject : `str`
 * What the check is about: the stack, exposure group or run.
 * subject_level : `str`
 * ``"frame"``, ``"stack"`` or ``"run"``.
 * target_id : `str` or `None`
 * The target the subject belongs to.
 * reason : `str`
 * One plain sentence saying what is wrong, or why the check could not
 * run. It can be empty for a check that passed.
 * outcome : `str`
 * ``"passed"``, ``"failed"``, or ``"not_checked"`` when the check
 * could not run.
 * value : `float` or `None`
 * The number that was checked. `None` when the
 * check has no number.
 * limit : `float` or `None`
 * The limit the number was checked against. `None` when the limit has
 * no number.
 * unit : `str` or `None`
 * The unit of the value and the limit.
 * limit_tier : `str` or `None`
 * How the limit was obtained, such as ``"design_estimate"``.
 * limit_derivation : `str` or `None`
 * How the limit was found, in words.
 * register_entry : `str` or `None`
 * The validation register entry that backs the limit.
 * action_taken : `str` or `None`
 * What the pipeline did about it, when it acted.
 * measured_at : `str`
 * When the check was made, in ISO 8601 form.
 * row_id : `int` or `None`
 * The row in the measurement table, for citing the check.
 */
export interface JobMeasurement {
  pipeline: string;
  name: string;
  subject: string;
  subject_level: string;
  target_id?: string | null;
  reason?: string;
  outcome: string;
  value?: number | null;
  limit?: number | null;
  unit?: string | null;
  limit_tier?: string | null;
  limit_derivation?: string | null;
  register_entry?: string | null;
  action_taken?: string | null;
  measured_at: string;
  row_id?: number | null;
}

/**
 * The short description of one stack of a target.
 *
 * It is put together from the stack and from what the job that made it kept,
 * so nothing is measured again.
 */
export interface StackSummary {
  target_id: string;
  kind?: "imaging" | "spectral";
  stack_path?: string | null;
  job_id?: string | null;
  made_at: string;
  frames_submitted?: number | null;
  frames_stacked: number;
  frames_skipped?: number;
  skipped_reasons?: Record<string, any>[];
  frames_set_aside_before_stacking?: number | null;
  exposure_groups?: Record<string, any>[];
}

/**
 * What the app reads about one stack: the summary, groups and warnings.
 */
export interface StackSummaryAnswer {
  target_id: string;
  kind?: "imaging" | "spectral";
  stack_path?: string | null;
  job_id?: string | null;
  made_at: string;
  frames_submitted?: number | null;
  frames_stacked: number;
  frames_skipped?: number;
  skipped_reasons?: Record<string, any>[];
  frames_set_aside_before_stacking?: number | null;
  exposure_groups?: Record<string, any>[];
  /** A short name for each thing that is wrong with the stack. */
  warnings?: string[];
  /** The exposure groups, with their calibration. */
  group_rows?: StackGroupRow[];
  /** The stack's frames by exposure, the longest first. Empty when they are not known. */
  frame_exposures?: FrameExposure[];
}

/**
 * What the app reads from a finished picture remake.
 */
export interface PreviewRemakeResult {
  target_id: string;
  stack_path: string;
}

/**
 * What a stack would do with its frames, made without stacking.
 *
 * The frame checks and the calibration choice are the ones the stack runs
 * (`frame_screening.screen_frames` and `batch_calibration`), so the answer
 * and the stack cannot disagree. Nothing is stacked, moved, stored or saved.
 */
export interface FrameCheck {
  target_id: string;
  kind: "imaging" | "spectral";
  camera?: string | null;
  frames_selected: number;
  frames_kept: number;
  first_file?: string;
  last_file?: string;
  checks_run?: boolean;
  set_aside?: PredictedFrame[];
  flagged?: PredictedFrame[];
  groups?: PredictedGroup[];
  warnings?: string[];
  gates?: GateResult[];
  unreadable?: string[];
  nothing_left?: boolean;
  forecast?: StackForecast | null;
  note?: string;
}

/**
 * What planned exposures would do for the stack they go into.
 */
export interface StackForecast {
  exposure_s: number;
  noise_ratio: number;
  noise_fraction?: number | null;
  limiting_magnitude?: number | null;
  more_time_helps?: boolean | null;
  notes?: string[];
}

/**
 * One exposure group of a stack and the calibration it would get.
 */
export interface PredictedGroup {
  exposure_s: number;
  night?: string | null;
  frames_kept: number;
  first_file: string;
  last_file: string;
  filter_name: string;
  gain: string;
  offset: string;
  binning: string;
  temperature_c?: number | null;
  dark: PredictedCalibration;
  bias: PredictedCalibration;
  flat: PredictedCalibration;
  flat_bias?: PredictedCalibration | null;
  warnings?: string[];
}

/**
 * The calibration frames of one kind that an exposure group would use.
 */
export interface PredictedCalibration {
  kind: string;
  frame_count: number;
  folders?: string[];
  settings?: string;
  flags?: string[];
  blocking_flags?: string[];
}

/**
 * One frame a stack would set aside, or keep with a warning.
 */
export interface PredictedFrame {
  path: string;
  file: string;
  reason: string;
  kind: string;
}

/**
 * One frame the stacker moved into an `_excluded` folder, and why.
 */
export interface SetAsideFrameTransfer {
  file: string;
  path: string;
  original_path?: string | null;
  /** clouded, trailed, out_of_focus or off_field, or `None` when unknown. */
  kind?: string | null;
  reason?: string;
  exposure_s?: number | null;
  restorable?: boolean;
  /** Why the app cannot put the frame back. */
  restore_note?: string;
}

/**
 * A frame, a typical frame of its night and one star in both.
 *
 * Parameters
 * ----------
 * found : `bool`
 * `True` when a typical frame and a reference star were found.
 * reason : `str`
 * Why nothing was found, or an empty string.
 * path : `str`
 * The frame that was asked about.
 * typical_path : `str` or `None`
 * The frame of the same night whose stored star elongation and sky
 * unevenness lie closest to that night's medians.
 * star_x, star_y : `float` or `None`
 * The reference star in ``path``, in 1-based pixels.
 * typical_star_x, typical_star_y : `float` or `None`
 * The same star in ``typical_path``, in 1-based pixels.
 * turned : `bool`
 * `True` when ``typical_path`` is turned half a revolution from
 * ``path``.
 * votes : `int`
 * How many star pairs agreed when the two frames were lined up.
 * session_frame_count : `int`
 * How many frames of the night could be a typical frame.
 * width, height : `int`
 * The size of the frames in pixels (both frames share one size), so a
 * picture drawn at another size can place the star. 0 when nothing was
 * found.
 */
export interface BlinkPair {
  found: boolean;
  reason?: string;
  path: string;
  typical_path?: string | null;
  star_x?: number | null;
  star_y?: number | null;
  typical_star_x?: number | null;
  typical_star_y?: number | null;
  turned?: boolean;
  votes?: number;
  session_frame_count?: number;
  width?: number;
  height?: number;
}

/**
 * The answer to starting a slow stack review.
 *
 * Attributes
 * ----------
 * status : `str`
 * ``"completed"`` when the work finished within the short wait,
 * ``"running"`` when it is still going, or ``"cancelled"`` when the
 * user cancelled it within the short wait.
 * job_id : `str` or `None`
 * The job to follow with ``jobs:query``. `None` when the work
 * has not recorded a job yet, for example because it waits for another
 * job to finish.
 * result : `dict` or `None`
 * The library's result as plain data, when the status is
 * ``"completed"``.
 * configuration : `str` or `None`
 * The key of the stack chosen by camera and optic (such as
 * ``ZWO ASI 533MM Pro@405mm``), when one was chosen that way.
 */
export interface StackReviewStart {
  status: "completed" | "running" | "cancelled";
  job_id?: string | null;
  result?: Record<string, any> | null;
  configuration?: string | null;
}

/**
 * Measurements of one stack, and optionally a comparison with another.
 */
export interface StackQualityReport {
  stack_path: string;
  target_id?: string | null;
  included?: string[];
  fwhm_px?: number | null;
  fwhm_estimator?: string | null;
  fwhm_on_scale_px?: number | null;
  rejected_fraction?: number | null;
  registration?: RegistrationRow[] | null;
  registration_fwhm_estimator?: string | null;
  comparison?: StackComparison | null;
  notes?: string[];
}

/**
 * The star's brightness over time, as the app reads it.
 *
 * The lists hold one entry per light-curve point, in time order. The
 * single numbers and the ``periodogram`` and ``transit_candidate`` are those
 * of the setup with the most points; ``setups`` holds the result of every
 * setup.
 */
export interface StarPhotometryTransfer {
  timestamps?: string[];
  fluxes?: number[];
  fluxes_normalized?: number[];
  fluxes_detrended?: number[];
  airmasses?: number[];
  magnitudes?: number[];
  is_saturated?: boolean[];
  /** The brightness both plots draw, one for each timestamp; brighter is smaller. */
  brightness_magnitudes?: (number | null)[];
  /** gaia_g (Gaia G magnitudes) or night_change (change from each night's median). */
  brightness_kind?: string | null;
  light_curve_withheld_reason?: string | null;
  not_judged_reason?: string | null;
  flux_errors?: number[];
  fluxes_normalized_errors?: number[];
  fluxes_detrended_errors?: number[];
  errors_assume_unit_gain?: boolean | null;
  errors_assume_zero_read_noise?: boolean | null;
  time_bjd_tdb?: number[];
  time_basis?: string | null;
  nearest_neighbor_distance_px?: number | null;
  nearest_neighbor_flux_ratio?: number | null;
  masked_sky_fraction?: number | null;
  crowded?: boolean | null;
  periodogram?: StarPeriodogramTransfer | null;
  transit_candidate?: StarTransitTransfer | null;
  mean_flux?: number | null;
  coefficient_of_variation?: number | null;
  generated_by_job_id?: string | null;
  session_summaries?: StarSessionTransfer[];
  setups?: StarSetupVariabilityTransfer[];
  between_session_amplitude_mag?: number | null;
  between_session_significance?: number | null;
  excess_scatter?: number | null;
  reduced_chi_square?: number | null;
  stetson_j?: number | null;
  variability_score?: number | null;
  false_alarm_probability?: number | null;
  false_discovery_q_value?: number | null;
}

/**
 * The star's spectrum and what it suggests, as the app reads it.
 *
 * Arrays are plain lists. ``features`` holds the lines the classifier
 * tested, one entry per row of the spectrum's features table.
 */
export interface StarSpectroscopyTransfer {
  wavelengths_angstrom?: number[];
  intensities?: number[];
  intensity_errors?: number[] | null;
  response_corrected_intensities?: number[] | null;
  response_corrected_intensity_errors?: number[] | null;
  self_determined_spectral_type?: string;
  /** The two types that bound the 68% range of the type, earlier type first. */
  spectral_type_range?: string[] | null;
  /** How likely it is, from 0 to 1, that the spectral class (the letter) is right. */
  class_probability?: number | null;
  self_determined_spectral_type_note?: string;
  reddening_ebv?: number | null;
  reddening_ebv_lower?: number | null;
  reddening_ebv_upper?: number | null;
  redshift?: number | null;
  redshift_err?: number | null;
  features?: StarSpectralFeatureTransfer[];
  /** Up to two reference spectra to draw over the spectrum: best match and catalog. */
  reference_spectra?: StarReferenceSpectrumTransfer[];
  /** How the p-values of the absorption tests were made. */
  p_value_method?: string | null;
  detection_label_limits?: Record<string, any> | null;
  is_emission_line_source?: boolean;
  star_position_px?: number[] | null;
  requested_wavelength_range_angstrom?: number[] | null;
  valid_fraction?: number | null;
  rectangle?: any | null;
  detected_angle?: number | null;
  dispersion_angle?: number | null;
  trail_centerline_px?: number[] | null;
  trail_width_px?: number[] | null;
  resolution_element_angstrom?: number | null;
  measured_line_spread?: Record<string, any> | null;
  extraction_radius?: number | null;
  neighbor_share_estimate?: number | null;
  neighbor_overlap_count?: number;
  possible_neighbor_contamination?: Record<string, number | null>[] | null;
  counts_per_second_factor?: number | null;
  catalog_comparison?: Record<string, any> | null;
  wavelength_zero_point?: Record<string, any> | null;
  extraction_diagnostics?: Record<string, any> | null;
  extinction_correction?: Record<string, any> | null;
  differential_refraction?: Record<string, any> | null;
  generated_by_job_id?: string | null;
}

/**
 * One stacked image of a target, with the equipment it was made with.
 */
export interface StackTransfer {
  /** The setup's short name, such as ASI533MM@405mm. */
  configuration_key: string;
  configuration_id?: string | null;
  camera?: string;
  telescope?: string;
  focal_length_mm?: number | null;
  /** The frames in the stack, or `None` when it is not known. */
  frames_stacked?: number | null;
  /** When the stack was made, or `None` when it is not known. */
  created_at?: string | null;
  filter?: string;
  stacked_image?: string;
  job_id?: string;
  /** The moving objects found with this stack. */
  asteroids?: Record<string, any>[];
}

/**
 * One raw photograph of a target: what the Image Viewer counts.
 */
export interface FrameTransfer {
  path: string;
  filter?: string;
  exposure_s?: number | null;
}

/**
 * What the ``system_state_update`` event carries, always whole.
 */
export interface SystemState {
  telescope: TelescopeStatus;
  /** The jobs that run now. */
  processing: AppJob[];
  health: Record<string, any>;
  library: LibraryClaimStatus;
  /** What the user must act on now. `None` until the telescope was read. */
  alerts: SystemAlert[] | null;
  /** The observing session. `None` until it was read. */
  session: SessionState | null;
}

/**
 * A blocked part of the sky, such as a tree line or a roof.
 */
export interface HorizonZone {
  /** Where the zone starts. A zone may wrap past north. */
  azimuth_start_deg: number;
  /** Where the zone ends. */
  azimuth_end_deg: number;
  /** An object in the zone must be above this altitude. */
  min_clear_altitude_deg: number;
}

/**
 * How often and how far to shift the pointing between exposures.
 */
export interface DitherConfig {
  enabled?: boolean;
  every_n_frames?: number;
  pixels?: number;
}

/**
 * When an observation is to run.
 */
export enum ObservationTiming {
  SOONEST = "SOONEST",
  START_AT = "START_AT",
  FINISH_BY = "FINISH_BY"
}

/**
 * Where the camera points and how it is turned, with any mosaic panels.
 *
 * The rotation is in degrees east of north, the way Ekos and KStars give
 * it. The first version shows the numbers only.
 */
export interface Framing {
  center_ra_deg: number;
  center_dec_deg: number;
  rotation_deg?: number;
  panels?: MosaicPanel[];
}

/**
 * The answer of a health check.
 */
export interface SystemHealthAnswer {
  status: string;
  data: HealthData;
}

/**
 * A program the app starts, such as Siril, and whether it is there.
 */
export interface OutsideProgram {
  name: string;
  path: string;
  is_found: boolean;
  purpose: string;
  download_url: string;
}

/**
 * A folder the backend serves, and its URL.
 */
export interface StaticMount {
  root: string;
  url_prefix: string;
}

/**
 * Whether this computer can be asked where it is.
 */
export interface CanLocate {
  available: boolean;
  reason: "offline" | "no_service" | null;
}

/**
 * Where this computer is, when that was found.
 */
export interface Located {
  found: boolean;
  latitude?: number;
  longitude?: number;
  elevation?: number;
}

/**
 * One page of the documentation.
 */
export interface DocumentationTopic {
  id: string;
  title: string;
  content: string;
}

/**
 * What the user has selected in the app.
 */
export interface AppSelectionAnswer {
  view: string | null;
  target: NamedTarget | null;
  star: SelectedStarAnswer | null;
}

/**
 * A saved picture of the app's window.
 */
export interface WindowPicture {
  path: string;
  width: number;
  height: number;
}

/**
 * What is picked in Image Processing.
 */
export interface ImageSelection {
  target: string | null;
  path: string | null;
  kind: "stack" | "frame" | null;
  star: SelectedStarOnPicture | null;
  set_at: string | null;
}

/**
 * The workspace state that follows the user between devices.
 */
export interface HandoffState {
  active_mode: string;
  selected_target: string | null;
  /** The moment the planning screens work at, in ISO 8601 with a UTC offset. Null for Now. */
  planning_time: string | null;
  coordinates: Record<string, any>;
  telemetry: Record<string, any>;
  origin_device: string;
  updated_at: number;
}

/**
 * What a phone needs to connect.
 */
export interface PhoneAccess {
  /** The phone key in groups of letters, or null when there is none. */
  key: string | null;
  host_name: string;
  address: string | null;
  port: number;
}

/**
 * What the telescope reports now. The values are texts to show.
 */
export interface TelescopeStatus {
  ra: string;
  dec: string;
  altitude: string;
  azimuth: string;
  temperature?: string | null;
  humidity?: string | null;
  tracking_status: string;
  connection_status: string;
  track_mode?: string | null;
  pier_side?: string | null;
  target_name?: string | null;
  camera_status?: string | null;
  camera_temperature?: string | null;
  filter?: string | null;
  focuser_position?: number | null;
  /** How much the temperature changed since the last autofocus. */
  temperature_change_since_focus_c?: number | null;
  /** The change after which the telescope focuses again. */
  refocus_limit_c?: number | null;
  guiding_history?: any[];
  guiding_state?: string | null;
  /** Why guiding cannot be started now. */
  guiding_start_refusal?: string | null;
  guiding_rms_total?: number | null;
  guiding_limit_arcsec?: number | null;
  guiding_level?: "good" | "high" | null;
  alignment_active?: boolean | null;
  alignment_attempts?: any[];
  polar_alignment?: Record<string, any> | null;
  /** The frames being copied and measured now. */
  frame_copy?: Record<string, any> | null;
  /** A stop of the tracking that nobody asked for. */
  unasked_stop?: UnaskedStop | null;
  /** Words to show in place of "Not connected", such as "Connecting". */
  connection_note?: string | null;
  /** Words to show where there is no guiding error. */
  guiding_note?: string | null;
}

/**
 * Whether a copy of frames from the telescope was started.
 */
export interface TelescopeSync {
  started: boolean;
  target_id: string;
  reason?: string;
  dry_run?: boolean;
  plan?: Record<string, any>;
}

/**
 * What a copy of the telescope's logs brought.
 */
export interface LogSync {
  status: string;
  guide_logs_downloaded?: number;
  guiding_samples_ingested?: number;
  fits_solves_recorded?: number;
  message?: string;
  plan?: Record<string, any>;
}

/**
 * A configured camera, with what is known about its noise.
 */
export interface EquipmentCameraProfile {
  name: string;
  pixel_size_um: number;
  sensor_width_px: number;
  sensor_height_px: number;
  /** Other spellings of the name, such as the one in its headers. */
  aliases: string[];
  /** Empty when none is recorded. */
  sensor_noise: CameraNoise[];
}

/**
 * What the active telescope and camera can see.
 */
export interface EquipmentConfigurationResult {
  telescope: TelescopeOptics;
  camera: CameraSensor;
  plate_scale_arcsec_per_px: number;
  fov_width_deg: number;
  fov_height_deg: number;
}

/**
 * The stored observatory configurations.
 */
export interface ObservatoryConfigurationChoices {
  default_id: string | null;
  configurations: ObservatoryConfigurationChoice[];
}

/**
 * What a change of the keep-out zones did.
 */
export interface HorizonZonesChange {
  /** The zones as saved now. */
  zones: HorizonZone[];
  /** The zones before the change. */
  previous: HorizonZone[];
  /** The file that holds the previous zones, or null when there were none. */
  backup: string | null;
}

/**
 * The sky that trees and houses leave open, and the skyline scan.
 */
export interface SkylineMapAnswer {
  /** Changes when the rest does; empty when there is nothing to draw. */
  version: string;
  /** Whether a scan is writing the map now. */
  scanning: boolean;
  /** How wide a spot or cell is. */
  azimuth_step_deg: number;
  /** How tall a spot or cell is. */
  height_step_deg: number;
  /** The whole sky above the horizon; empty when there is no skyline. */
  cells: SkyCell[];
  /** The lowest altitude the telescope points at; 0 with no limit. */
  min_altitude_deg: number;
  /** What the newest scan has saved, spot by spot. */
  spots: SkylineSpot[];
  /** Spots a running scan has still to look at. */
  planned: SkylinePlace[];
  /** The spot a running scan is looking at, or null. */
  current: SkylinePlace | null;
}

/**
 * Which telescope the backend runs with, real or simulated.
 */
export interface ObservatorySourceState {
  source: string;
  /** The saved choice. It differs from `source` until the restart. */
  chosen: string;
  /** The text of the status chip, or an empty text for the real telescope. */
  label: string;
  restart_pending: boolean;
  starting: boolean;
  step: string;
  ready: boolean;
  running: boolean;
  error: string | null;
  missing_programs: string[];
  notes: string[];
  available: boolean;
  unavailable_reason: string;
  library_copy: Record<string, any>;
  failed: boolean;
  reason: string;
  commands: SourceCommands | null;
  setup: SimulatorSetup;
  launch: Record<string, any> | null;
}

/**
 * The answer to a change of the observatory source.
 */
export interface SourceChange {
  restarting: boolean;
  source: string;
}

/**
 * How far the setup of the simulator is.
 */
export interface SimulatorSetup {
  /** ``unavailable``: this start of the app has no setup to run. ``restart``: Windows must restart, and the setup must then be started again. */
  state: "unavailable" | "offered" | "running" | "restart" | "failed" | "done";
  /** The step that runs with an estimate in percent, or why it failed. */
  text: string;
}

/**
 * The step of the telescope computer's setup that needs your password.
 */
export interface ComputerSetup {
  /** The line to run in a terminal, or null when no step is missing. */
  command: string | null;
  /** Whether the app can open a terminal with it on this computer. */
  can_open_terminal: boolean;
}

/**
 * Which capabilities changed hands, and why others did not.
 */
export interface SafetyModeResult {
  applied: Record<string, string>;
  rejected: Record<string, string>;
}

/**
 * The id of a job that was started.
 */
export interface StartedJob {
  job_id: string;
}

/**
 * How far a copy of frames is.
 */
export interface IngestionProgress {
  status: string;
  progress: string;
  logs: string[];
}

/**
 * The target folders on the telescope computer.
 */
export interface RemoteFolders {
  folders: string[];
  reachable: boolean;
}

/**
 * How many files a folder on the telescope computer holds.
 */
export interface RemoteFolderCount {
  file_count: number;
  resolved_folder: string;
  reachable: boolean;
}

/**
 * The files of a folder on the telescope computer.
 */
export interface RemoteFiles {
  files: string[];
  resolved_folder: string;
  reachable: boolean;
}

/**
 * The answer to a request to stack.
 */
export interface StackingStart {
  status: "started" | "already_running";
  job_id: string;
  expected_output: string;
  log_file: string;
  /** The job of the spectra, when the Luminance is stacked first in ``job_id``. */
  spectra_job_id?: string;
}

/**
 * The answer to a request to stop a stacking job.
 */
export interface CancelProcessingResult {
  status: "cancelled" | "other_process" | "none";
  /** Why the job was not stopped; null when it was. */
  message: string | null;
}

/**
 * Whether a target is being stacked.
 */
export interface IsProcessing {
  processing: boolean;
}

/**
 * The signal and exposure chart of one stack.
 *
 * Attributes
 * ----------
 * target_id : `str`
 * The target.
 * stack_path : `str`
 * The stack's file.
 * reason : `str`
 * Why there is no chart. Empty when there is one, and for a stack that
 * shows nothing at all, such as a color picture or a spectrum.
 * chart : `StackingGainChart` or `None`
 * What to draw.
 */
export interface StackingGain {
  target_id: string;
  stack_path: string;
  reason?: string;
  chart?: StackingGainChart | null;
}

/**
 * The answer to a request to analyze.
 */
export interface AnalysisStart {
  status: "started" | "already_running";
  job_id: string;
  log_file: string | null;
  stages: string[] | null;
  configuration?: string;
}

/**
 * The newest analysis of a target, or how it is going.
 */
export interface AnalysisResult {
  status: string;
  job_id?: string;
  progress?: AnalysisProgress;
  error?: string | null;
  target_id?: string;
  message?: string;
  stages_run?: string[];
  /** The stages left out, each with why. */
  stages_skipped?: Record<string, string>;
}

/**
 * The answer to a request to stop an analysis.
 */
export interface CancelAnalysisResult {
  cancelled: boolean;
  own_process: boolean;
  /** Why the job was not stopped; null when it was. */
  reason: string | null;
}

/**
 * The answer to a request to name the stars of a stack.
 */
export interface NamingStart {
  status: "started" | "already_running";
  job_id: string;
}

/**
 * The star names of a stack, and whether a job is making them.
 */
export interface StackIdentificationState {
  running: boolean;
  job_id: string | null;
  /** Share done, 0 to 1, while running. */
  progress: number | null;
  message: string | null;
  error: string | null;
  identification: StackIdentificationResult | null;
}

/**
 * A target's id and the files of its stacks.
 */
export interface ListedTarget {
  id: string;
  stacks: string[];
}

/**
 * The frame that was added to a target.
 */
export interface AddedFrame {
  status: string;
  frame: any;
}

/**
 * How a picture was sent to the phone.
 */
export interface SentPicture {
  path: string;
  method: string;
  device?: string;
}

/**
 * The frames that were put back into their target.
 */
export interface RestoredFrames {
  restored: string[];
}

/**
 * What the target list filters and sorts on.
 */
export interface TargetCameraIndex {
  cameras: TargetCameraSummary[];
  targets: Record<string, TargetCameras>;
}

/**
 * Light frames with the same settings, and their calibration.
 */
export interface FrameGroup {
  filter: string;
  gain: any;
  offset: any;
  exposure_s: number;
  count: number;
  darks: string;
  camera: string | null;
  focal_length_mm: number | null;
  dark_match: Record<string, any>;
  flat_match: Record<string, any>;
  bias_match: Record<string, any>;
  binning: string | null;
}

/**
 * A frame's header, and the turn that shows the frame like the stack.
 */
export interface FrameHeaderAnswer {
  entries: HeaderCard[];
  /** The quarter turn (0, 90, 180 or 270 degrees, clockwise). */
  display_turn: number;
}

/**
 * How many stars a target has, and what data they have.
 */
export interface StarData {
  has_spectra: boolean;
  has_photometry: boolean;
  star_count: number;
}

/**
 * The stars to draw on an image.
 */
export interface OverlayStars {
  stars: OverlayStar[];
  /** Why there are none. */
  reason: string | null;
}

/**
 * A target on the sky map, with the shape to draw.
 */
export interface PlacedTarget {
  id: string;
  ra: number;
  dec: number;
  name: string;
  common_name: string;
  type: string;
  stacked_image?: string | null;
  /** The object's length, from the catalog of its shape. */
  major_axis_arcmin?: number | null;
  /** The object's width. Missing for an object to draw as a circle. */
  minor_axis_arcmin?: number | null;
  /** The direction of the major axis, from north toward east. */
  position_angle_deg?: number | null;
}

/**
 * Where the Sun stands against the stars at one moment.
 */
export interface SunPlace {
  at_unix_ms: number;
  /** Right ascension as a catalog gives a star's (J2000), in degrees. */
  ra_deg: number;
  dec_deg: number;
}

/**
 * Where the observatory is.
 */
export interface ObserverLocation {
  latitude: number;
  longitude: number;
  elevation: number;
}

/**
 * The stars that online catalogs know in a region.
 */
export interface CatalogSourcesResult {
  sources: SkySource[];
  stars_truncated: boolean;
  /** The catalogs that could not answer; empty when all did. */
  failed_catalogs: string[];
}

/**
 * How much of the downloaded deep-star catalog is installed.
 */
export interface DeepCatalogStatus {
  installed: boolean;
  complete: boolean;
  star_count: number;
  pixels_downloaded: number;
  pixels_total: number | null;
  healpix_level: number | null;
  magnitude_limit: number | null;
  size_megabytes: number;
  /** The command that downloads the catalog. */
  install_command: string;
}

/**
 * One line of a constellation's figure, in degrees.
 */
export interface ConstellationLineSegment {
  constellation: string;
  ra1: number;
  dec1: number;
  ra2: number;
  dec2: number;
}

/**
 * The numbers on the Planetarium's chips.
 */
export interface PlanetariumCounts {
  /** Stars with photometry or a spectrum. */
  measured: number;
  /** Stars whose period or dip search found something. */
  variable: number;
  /** Emission-line stars. */
  emission: number;
  /** Distinct stars the image stacks detected. */
  detected_stars: number;
  /** Distinct galaxies the image stacks show. */
  galaxies: number;
  /** Stars of each measured class, by its letter. */
  classes: Record<string, number>;
  /** Stars that show each spectral line, by the line's name. */
  lines: Record<string, number>;
}

/**
 * Everything the image stacks show besides stars.
 */
export interface DetectedFieldObjectsAnswer {
  objects: DetectedFieldObject[];
  galaxy_count: number;
  group_count: number;
  nebula_count: number;
  stacks_without_objects: StackWithoutObjects[];
}

/**
 * One page of the stars that match the filter chips.
 */
export interface FilteredStarsAnswer {
  stars: FilteredStarRow[];
  total: number;
}

/**
 * A target's stack picture, and where it lies on the sky.
 */
export interface StackSkyPicture {
  target_id: string;
  picture_path: string;
  /** Changes when the picture file is made again. */
  picture_version: string;
  width: number;
  height: number;
  /** Points along each side of the grid, edges included. */
  grid_size: number;
  grid: [number, number][];
}

/**
 * Where a pixel of one image is on another.
 */
export interface MappedPosition {
  x: number | null;
  y: number | null;
  method: string;
  note: string;
}

/**
 * One fix the user means to try, kept with the night's schedule.
 *
 * The rule name and capture setting say what the fix is about. Ticking
 * the item records when the user did it.
 */
export interface ChecklistItem {
  item_id?: string;
  /** The name of the quality rule that raised the item. */
  rule: string;
  /** The capture setting the item is about. */
  capture_setting?: CaptureSetting | null;
  created_at?: string;
  /** When the user last ticked the item. None: not ticked. */
  ticked_at?: string | null;
  /** Every time the item was ticked, oldest first. The last one equals `ticked_at`. */
  tick_history?: string[];
  note?: string;
  /** The item in plain words, for display. Filled from the rule's plain wording, and from its purpose for an item stored without one. */
  label?: string;
}

/**
 * The weather at one moment, as the equipment reported it.
 */
export interface WeatherSample {
  time: string;
  ambient_temperature_c?: number | null;
  humidity_percent?: number | null;
  dew_point_c?: number | null;
}

/**
 * One failure of a device during the night.
 */
export interface Fault {
  time: string;
  device: string;
  reason: string;
  recovered?: boolean;
}

/**
 * The Moon during the night that the plan shows.
 */
export interface NightMoon {
  /** The lit part of the Moon, from 0 to 100. */
  illumination_percent: number;
  /** Whether it is up at sunset. With no rise or set, it says if it is up all night. */
  up_at_sunset?: boolean;
  /** When it rises between sunset and sunrise. `None` if it does not. */
  rise_utc?: string | null;
  /** When it sets between sunset and sunrise. `None` if it does not. */
  set_utc?: string | null;
}

/**
 * Calibration frames the session takes after all the targets.
 */
export interface DarkRow {
  /** The kind of frame. */
  frame_type?: "DARK" | "FLAT" | "BIAS";
  /** A flat's filter; none for the others. */
  filter?: FilterType;
  /** The exposure of one frame, in seconds. `None` for a bias, and for a flat whose exposure is found automatically. */
  exposure_s: number | null;
  gain?: number | null;
  offset?: number | null;
  binning?: number | null;
  /** Frames asked for: the largest count asked for this setting. */
  count: number;
  /** Frames taken tonight. */
  frames_taken: number;
}

/**
 * One thing the night holds, in running order.
 */
export interface NightEvent {
  kind: "setup" | "target" | "gap" | "dark" | "darks";
  state: "done" | "running" | "next";
  start_utc?: string | null;
  end_utc?: string | null;
  /** How long it takes, in seconds. */
  duration_s?: number;
  /** Of a setup or a target. */
  observation_id?: string | null;
  /** What a setup under way does, in words. */
  step?: string | null;
  /** Of a target: when the mount changes sides while its pictures are taken. `None` when it does not. The times do not allow for how long that takes. */
  meridian_flip_utc?: string | null;
}

/**
 * The cloud of one hour of the night.
 */
export interface CloudHour {
  /** When the hour starts. */
  start_utc: string;
  /** How much of the sky is under cloud, 0 to 100. `None` when not forecast. */
  cloud_percent?: number | null;
}

/**
 * What an observation asks for.
 */
export interface ObservationPlan {
  /** The rows, in order. */
  exposures?: ExposureRequest[];
  /** `None` for no dithering. */
  dither?: DitherConfig | null;
  /** The lowest altitude to photograph the target at. */
  minimum_altitude_deg?: number | null;
  /** When it is to run. */
  timing?: ObservationTiming;
  /** The time `timing` is about. `None` with ``SOONEST``. */
  timing_at?: string | null;
  /** Where the camera points, with any mosaic panels. */
  framing?: Framing | null;
  /** The total planned exposure, in seconds. */
  exposure_s?: number;
}

/**
 * What was taken for an observation, counted from its own frames.
 */
export interface CapturedFrames {
  /** Every frame taken. */
  frame_count: number;
  /** How many of them were set aside later. */
  frames_excluded: number;
  /** The total exposure of the frames kept, in seconds. */
  exposure_s: number;
  /** How much of the plan is there, from 0 to 1. `None` when nothing was planned. */
  planned_fraction: number | null;
  /** When the first frame began. */
  started_at: string;
  /** When the last frame ended. */
  ended_at: string;
}

/**
 * What is left of an observation, and how long it takes by the clock.
 *
 * The times hold the exposures, the waits between them, the downloads and
 * the dithers. They do not hold autofocus, or the slews and alignment
 * between targets.
 */
export interface RemainingTime {
  /** The time still needed, in seconds: the sum of the rows. It leaves out autofocus, and the moves and alignment between targets. */
  time_s: number;
  /** One entry for each row of the plan, in plan order, finished rows included. */
  exposures: RemainingExposure[];
}

/**
 * How the equipment did during an observation's own exposures.
 */
export interface ObservationPerformance {
  /** Typical guiding error for each axis, without single jumps. Look at this first. */
  guiding_rms_arcsec?: number | null;
  /** Share of the guide frames that were lost, from 0 to 1. */
  guiding_lost_fraction?: number | null;
  /** How far off the target the first slew ended. For a night, the average of all its plate solves. */
  pointing_error_arcsec?: number | null;
  /** How fast the target moved while it was tracked. 0 when no drift shows. */
  tracking_drift_arcsec_per_min?: number | null;
  /** Largest change of the focuser temperature since the last focus. */
  focus_change_c?: number | null;
  /** Time between its exposures not spent on another observation. For a night, all the time from its first to its last picture that was not spent on a picture that is kept. */
  time_lost_s?: number | null;
  /** Remarks, one sentence or two each. */
  notes?: string[];
}

/**
 * Why the library suggests an observation.
 */
export interface Suggestion {
  /** One sentence for the user. */
  reason: string;
  /** ``partly_measured``, or ``estimate`` for a best case. */
  confidence: string;
  /** How much time to add, in seconds. */
  exposure_s?: number | null;
  /** The faintest star the stack shows now. */
  limiting_magnitude_now?: number | null;
  /** The faintest star it would show with the time added. */
  limiting_magnitude_after?: number | null;
  /** How much an hour lowers the noise, from 0 to 1. */
  noise_reduction_per_hour?: number | null;
  /** ``imaging``, ``photometry`` or ``spectroscopy``. */
  use?: string;
}

/**
 * The one thing to say about an observation.
 */
export interface ObservationChip {
  /** What it says, for a program. */
  code: "suggested" | "running" | "complete" | "incomplete" | "waiting_for_download" | "skipped" | "alignment_failed" | "focus_failed" | "guiding_failed" | "failed" | "left_out" | "no_filter" | "too_low" | "no_position" | "before_dark" | "after_dawn" | "interrupts" | "interrupted" | "not_up" | "sets" | "late" | "no_exposures" | "calibration_missing";
  /** The words to show, such as "Too low". */
  label: string;
  /** How it looks. */
  tone: "error" | "warning" | "info" | "ok" | "neutral";
  /** A time to show after the words, as local clock time. `None` for none. */
  at_utc?: string | null;
}

/**
 * The role of a requested exposure within an observation.
 */
export enum FrameType {
  LIGHT = "LIGHT",
  DARK = "DARK",
  FLAT = "FLAT",
  BIAS = "BIAS"
}

/**
 * One stretch of guiding, with its error and the guider's settings.
 */
export interface GuidingRun {
  /** The guide log's file name and the run's place in it. */
  id: string;
  started_at: string;
  /** `None` when the log stops before the run ends. */
  ended_at?: string | null;
  /** Typical guiding error for each axis. `None` for a very short run. */
  guiding_rms_arcsec?: number | null;
  /** Share of the guide frames that were lost, from 0 to 1. */
  guiding_lost_fraction?: number | null;
  /** How far the guider moved the mount north each minute, on average. */
  net_dec_correction_arcsec_per_min?: number | null;
  /** Altitude when the run began. */
  altitude_deg?: number | null;
  /** Azimuth when the run began. */
  azimuth_deg?: number | null;
  /** Declination when the run began. */
  declination_deg?: number | null;
  /** ``East`` or ``West``. */
  pier_side?: string | null;
  /** True for the Ekos guider, false for PHD2. */
  written_by_ekos: boolean;
  guide_exposure_s?: number | null;
  /** Of the guide camera. */
  pixel_scale_arcsec_per_px?: number | null;
  /** Of the guide scope. */
  focal_length_mm?: number | null;
  /** Calibrated guide speed in right ascension. */
  ra_rate_arcsec_per_s?: number | null;
  /** Calibrated guide speed in declination. */
  dec_rate_arcsec_per_s?: number | null;
  ra_algorithm?: string | null;
  dec_algorithm?: string | null;
  /** Share of each error that is corrected, from 0 to 1. */
  ra_aggressiveness?: number | null;
  /** Share of each error that is corrected, from 0 to 1. */
  dec_aggressiveness?: number | null;
  /** Weight of the previous correction. */
  ra_hysteresis?: number | null;
  /** Weight of the previous correction. */
  dec_hysteresis?: number | null;
  /** Smallest error that is corrected. */
  ra_minimum_move_px?: number | null;
  /** Smallest error that is corrected. */
  dec_minimum_move_px?: number | null;
  /** Longest correction pulse. */
  maximum_ra_duration_ms?: number | null;
  /** Longest correction pulse. */
  maximum_dec_duration_ms?: number | null;
}

/**
 * How the telescope computer and its power did during a night.
 */
export interface NightHealth {
  /** Lowest supply voltage the power box read, in volts. */
  lowest_voltage_v?: number | null;
  /** Energy the power box gave out between its first and last reading. */
  energy_used_wh?: number | null;
  /** Highest temperature of the telescope computer's processor. */
  highest_temperature_c?: number | null;
  /** What went wrong, oldest first. `None` when the computer's log was not read. */
  events?: HealthEvent[] | null;
}

/**
 * The full configured set of environmental safety rules.
 */
export interface SafetyRuleSet {
  id: string;
  rules?: SafetyRule[];
  /** Duration conditions must remain continuously safe before the enclosure may reopen. */
  settling_period_s?: number;
}

/**
 * The current verdict, which rule produced it, and its freshness.
 */
export interface SafetyAssessment {
  verdict: SafetyVerdict;
  triggering_rule_id?: string | null;
  assessed_at?: string;
  oldest_reading_at?: string | null;
}

/**
 * The observatory's roof or dome and its mechanical interlock envelope.
 *
 * `present=False` distinguishes an observatory with no enclosure from
 * one whose enclosure is offline -- a distinction that matters because
 * the first permits unattended operation under the remaining safety
 * actions while the second is a fault.
 */
export interface Enclosure {
  id: string;
  enclosure_type: EnclosureType;
  present?: boolean;
  park_azimuth_deg: number;
  park_altitude_deg: number;
  clearance_tolerance_deg?: number;
  motion_timeout_s?: number;
  /** Hardware-control protocol driving this enclosure. */
  protocol?: string;
}

/**
 * A device's motion state, published uniformly for the interlock.
 *
 * `UNKNOWN` is treated as unsafe for both mount motion and enclosure
 * motion, per `Wayfinding_Library_Architecture.md` Section 6.6 (an
 * unknown enclosure state blocks mount motion; see also Section 6.5,
 * "Absence of information is not safety").
 */
export enum EnclosureState {
  OPEN = "open",
  OPENING = "opening",
  CLOSED = "closed",
  CLOSING = "closing",
  UNKNOWN = "unknown",
  FAULT = "fault"
}

/**
 * The delegation state of every capability -- the observatory phase.
 */
export interface DelegationPolicy {
  id: string;
  capability_delegations?: CapabilityDelegation[];
  updated_at?: string;
}

/**
 * One gain or read noise number with where it came from.
 */
export interface CameraNoiseValue {
  /** The number: electrons per ADU for a gain, electrons for a read noise. */
  value: number;
  /** Measured when someone measured it on frames. Design estimate when it comes from a datasheet or an assumption. A single number is never Partly measured. */
  status: NoiseEvidenceStatus;
  /** How the profile records its origin: "measured", "datasheet" or "assumed". */
  kind: string;
  /** Enough detail to find the origin again: a file, a paper or the frames. */
  source: string;
}

/**
 * How well a gain or read noise is backed, in the register's words.
 */
export enum NoiseEvidenceStatus {
  MEASURED = "measured",
  PARTLY_MEASURED = "partly_measured",
  DESIGN_ESTIMATE = "design_estimate"
}

/**
 * One calibration frame that a check found fault with.
 *
 * Attributes
 * ----------
 * path : `str`
 * The frame's file path.
 * reason : `str`
 * One plain sentence saying what is wrong with this frame.
 */
export interface FrameConcern {
  path: string;
  reason: string;
}

/**
 * One exposure group of a stack, with its calibration.
 */
export interface StackGroupRow {
  /** The exposure of one picture, in seconds. */
  exposure_s?: number | null;
  /** How many of its pictures are in the stack. */
  frames_used?: number | null;
  /** How many pictures the group had. */
  frames_given?: number | null;
  /** `None` when not known. */
  darks?: GroupCalibration | null;
  /** `None` when not known. */
  flats?: GroupCalibration | null;
  /** `None` when not known. */
  bias?: GroupCalibration | null;
}

/**
 * How many frames of a stack have one exposure length.
 */
export interface FrameExposure {
  /** The exposure of one frame, in seconds. */
  exposure_s: number;
  /** How many of the stack's frames have it. */
  frames: number;
}

/**
 * What Siril's registration found for one frame of a stack.
 *
 * The fields match the keys that `parse_seq_file` returns for each
 * registration line of the ``_Registration.seq`` file.
 *
 * Attributes
 * ----------
 * fwhm_px : `float`
 * Width of the stars in pixels (Siril's plain FWHM).
 * weighted_fwhm_px : `float`
 * Siril's weighted FWHM in pixels, which counts each star by how well
 * its fit went.
 * roundness : `float`
 * Star roundness, 0 to 1 (1 is a perfect circle).
 * quality : `float`
 * Siril's registration quality score for the frame.
 * background_level : `float`
 * Sky background level, normalized to the 0 to 1 image range.
 * star_count : `int`
 * The number of stars Siril matched in the frame.
 * homography : `list` [`float`]
 * The 3 by 3 transform that moves the frame onto the reference, as nine
 * numbers in row order.
 * dx, dy : `float`
 * The shift in pixels (the homography's ``h02`` and ``h12``).
 * rotation_deg : `float`
 * The rotation in degrees.
 * scale : `float`
 * The scale factor (1.0 means the same size as the reference).
 */
export interface RegistrationRow {
  fwhm_px: number;
  weighted_fwhm_px: number;
  roundness: number;
  quality: number;
  background_level: number;
  star_count: number;
  homography: number[];
  dx: number;
  dy: number;
  rotation_deg: number;
  scale: number;
}

/**
 * Two stacks of the same target, measured and compared.
 */
export interface StackComparison {
  before: StackMeasurements;
  after: StackMeasurements;
  changes?: Record<string, number | null>;
  summary?: string[];
}

/**
 * The result of searching a star's brightness for repeating cycles.
 */
export interface StarPeriodogramTransfer {
  best_period_days?: number;
  power?: number;
  false_alarm_probability?: number;
  verdict?: string;
  note?: string;
  cycles_observed?: number | null;
  searched_min_period_days?: number | null;
  searched_max_period_days?: number | null;
  shuffle_count?: number | null;
  null_block_length?: number | null;
  /** The false-discovery value of the search among the field's searches. */
  q_value?: number | null;
  searches_in_family?: number | null;
  uncorrected_verdict?: string;
  verdict_checks?: Record<string, any>[];
  unconfirmed?: boolean;
}

/**
 * A brief, repeating dip in a star's brightness.
 */
export interface StarTransitTransfer {
  period_days?: number;
  transit_depth_mag?: number;
  transit_duration_hours?: number;
  epoch_t0?: number;
  transit_snr?: number;
  transit_confidence?: number;
  false_alarm_probability?: number;
  transit_count?: number;
  points_in_transit?: number;
  verdict?: string;
  note?: string;
  searched_min_period_days?: number | null;
  searched_max_period_days?: number | null;
  shuffle_count?: number | null;
  null_block_length?: number | null;
  /** The false-discovery value of the search among the field's searches. */
  q_value?: number | null;
  searches_in_family?: number | null;
  uncorrected_verdict?: string;
  verdict_checks?: Record<string, any>[];
  unconfirmed?: boolean;
}

/**
 * What one observing session contributed to a merged light curve.
 */
export interface StarSessionTransfer {
  session_id: string;
  point_count?: number;
  median_normalized_flux?: number | null;
  normalized_flux_scatter?: number | null;
  comparison_star_count?: number | null;
  ensemble_median_flux?: number | null;
  comparison_star_ids?: string[];
  comparison_scatter_mag?: number | null;
  comparison_rejected_count?: number | null;
  tie_status?: string | null;
  tie_factor?: number | null;
  tie_uncertainty?: number | null;
}

/**
 * Whether a star's brightness changes, for one setup and filter.
 */
export interface StarSetupVariabilityTransfer {
  configuration_id?: string | null;
  filter?: string | null;
  point_count?: number;
  time_span_days?: number | null;
  score?: number | null;
  excess_scatter?: number | null;
  reduced_chi_square?: number | null;
  stetson_j?: number | null;
  coefficient_of_variation?: number | null;
  /** Chance that a constant star scatters this much by noise alone. */
  p_value?: number | null;
  p_value_method?: string | null;
  /** The false-discovery value of the test among the field's stars. */
  q_value?: number | null;
  /** How many stars the false-discovery correction ran over. */
  q_family?: number | null;
  between_session_amplitude_mag?: number | null;
  between_session_significance?: number | null;
  periodogram?: StarPeriodogramTransfer | null;
  transit_candidate?: StarTransitTransfer | null;
  /** Why the variability was not judged, or `None`. */
  reason?: string | null;
  /** The library's answer: whether the brightness changes by more than the noise, or `None` when it was not judged. */
  brightness_changes?: boolean | null;
  notes?: string[];
}

/**
 * One line the classifier tested in a spectrum, as the app reads it.
 *
 * A value that was not measured is `None`. The verdict is ``detected``,
 * ``possible``, ``not_seen`` or ``not_measurable``, or ``nebula_light`` for
 * a line the sky bands show too, so it is not the star's own.
 */
export interface StarSpectralFeatureTransfer {
  name: string;
  /** Where the line sits at rest, in Angstroms. */
  rest_wavelength?: number | null;
  /** absorption (a dip), band (a molecular dip) or emission (a bump). */
  line_type: string;
  /** Where the dip or bump was found, in Angstroms. */
  measured_wavelength?: number | null;
  /** How far a dip falls below the continuum, or a bump rises above it, as a fraction of it. */
  depth?: number | null;
  /** Lower end of the 68% range of the depth. */
  depth_lower?: number | null;
  /** Upper end of the 68% range of the depth. */
  depth_upper?: number | null;
  /** Width of continuum with the same area as the line, in Angstroms. */
  equivalent_width?: number | null;
  /** The 1-sigma error bar of the equivalent width, in Angstroms. */
  equivalent_width_err?: number | null;
  /** The depth divided by its error bar, in sigma. */
  significance?: number | null;
  /** Chance that noise alone gives a feature this strong. */
  p_value?: number | null;
  verdict: string;
  /** A nearby line or band that shares the dip, or `None`. */
  blended_with?: string | null;
  /** Whether the best-fit reference spectrum shows this feature: `True`, `False`, or `None` when the star has no type or the reference does not cover it. */
  expected_by_best_fit?: boolean | null;
}

/**
 * A reference spectrum to draw over the star's spectrum.
 *
 * It lies on the same brightness scale as ``intensities``, at the observed
 * wavelengths the classifier compared.
 */
export interface StarReferenceSpectrumTransfer {
  /** best_match (the reference the classifier picked) or catalog. */
  role: string;
  /** The reference's label, such as F6V. */
  type: string;
  wavelengths_angstrom?: number[];
  flux?: number[];
}

/**
 * Who may write the library: this backend, or another program.
 */
export interface LibraryClaimStatus {
  /** Another program holds the library, so this backend can only read. */
  read_only: boolean;
  holder_process_id: number | null;
  holder_command: string;
}

/**
 * What a health check found.
 */
export interface HealthData {
  resources: ResourceUse;
  indi: IndiConnection;
}

/**
 * The selected target.
 */
export interface NamedTarget {
  id: string;
  name: string;
}

/**
 * The selected star.
 */
export interface SelectedStarAnswer {
  id: string | null;
  name: string | null;
  library_id: string | null;
  ra: number | null;
  dec: number | null;
}

/**
 * The selected star, with its place on the picture shown.
 */
export interface SelectedStarOnPicture {
  id: string | null;
  name: string | null;
  library_id: string | null;
  ra: number | null;
  dec: number | null;
  /** Pixels from 1, on the picture shown. */
  x: number | null;
  y: number | null;
}

/**
 * A stop of the tracking that nobody asked for.
 */
export interface UnaskedStop {
  kind: string;
  at_unix_ms: number;
}

/**
 * The gain and read noise recorded for one camera setting.
 */
export interface CameraNoise {
  camera_name: string;
  gain: any;
  offset: any;
  binning: string;
  temperature_c: number | null;
  gain_e_per_adu: CameraNoiseNumber | null;
  read_noise: CameraNoiseNumber | null;
  status: "measured" | "partly_measured" | "design_estimate";
}

/**
 * A telescope's optics.
 */
export interface TelescopeOptics {
  name: string;
  focal_length_mm: number;
  focal_ratio: number;
}

/**
 * A camera's sensor.
 */
export interface CameraSensor {
  name: string;
  pixel_size_um: number;
  sensor_width_px: number;
  sensor_height_px: number;
}

/**
 * One stored observatory configuration.
 */
export interface ObservatoryConfigurationChoice {
  id: string;
  name: string;
  camera: string;
  telescope: string;
  focal_length_mm: number;
}

/**
 * What is known of one patch of sky, around the point it names.
 */
export interface SkyCell {
  azimuth_deg: number;
  height_deg: number;
  /** ``thin`` is sky seen through twigs; ``below_limit`` is sky wholly under the telescope's minimum altitude. */
  state: "clear" | "thin" | "blocked" | "unknown" | "below_limit";
  /** The share of the light lost, from 0 to 1, or null when not measured. */
  loss: number | null;
  /** The scan was not sure, or pictures were taken where it saw blocked. */
  doubtful: boolean;
  /** What the state comes from. */
  source: "measured" | "zone" | "below_blocked" | "above_clear" | "picture" | "limit" | "none";
  /** Nobody measured it: a rule or a picture decided the state. */
  assumed: boolean;
}

/**
 * A spot the skyline scan has saved.
 */
export interface SkylineSpot {
  azimuth_deg: number;
  height_deg: number;
  /** ``thin`` is sky seen through twigs. */
  state: "clear" | "thin" | "blocked" | "not_measured";
  /** The pictures did not agree well enough to be sure. */
  doubtful: boolean;
}

/**
 * A spot of the sky as the skyline scan names it.
 */
export interface SkylinePlace {
  azimuth_deg: number;
  height_deg: number;
}

/**
 * What the app may command on a simulator.
 */
export interface SourceCommands {
  allowed: string[];
  off: Record<string, string>;
  error: string | null;
}

/**
 * What the chart draws. The words come with it.
 *
 * Attributes
 * ----------
 * x_label, y_label : `str`
 * The axis titles.
 * y_suffix : `str`
 * What follows each number of the vertical axis, such as ``"%"``.
 * x_max : `float`
 * The right end of the chart, in frames.
 * most_possible : `float` or `None`
 * The level of the most this target can reach, which gets a level line:
 * 100. `None` when there is no such limit.
 * most_possible_label : `str`
 * The name of that line. Empty when there is none.
 * curve_label : `str`
 * Words on the curve. Empty, or ``"At best"`` when the part of the noise
 * that stays is not known.
 * now_label, exposure_target_label : `str`
 * The names of the marks, with their percent when there is a limit.
 * now : `StackingGainPoint`
 * Today's stack.
 * exposure_target : `StackingGainPoint` or `None`
 * From here on, one more hour makes faint stars less than 5% clearer.
 * Left of today's point when that is already so.
 * forecast : `list` [`StackingGainPoint`]
 * The curve from stored numbers.
 */
export interface StackingGainChart {
  x_label: string;
  y_label: string;
  y_suffix: string;
  x_max: number;
  most_possible?: number | null;
  most_possible_label?: string;
  curve_label?: string;
  now_label: string;
  exposure_target_label: string;
  now: StackingGainPoint;
  exposure_target?: StackingGainPoint | null;
  forecast?: StackingGainPoint[];
}

/**
 * How far an analysis is.
 */
export interface AnalysisProgress {
  current: number;
  total: number;
}

/**
 * The names found on a stack.
 */
export interface StackIdentificationResult {
  stars: AstrometryOverlayStar[];
  named_count: number;
  photometry_count: number;
  spectroscopy_count?: number;
  objects?: AstrometryOverlayObject[];
  /** True when the stack has no real plate solution. */
  no_plate_solution?: boolean;
  notes?: string[];
}

/**
 * A configured camera, and how many targets have light frames from it.
 */
export interface TargetCameraSummary {
  name: string;
  target_count: number;
}

/**
 * The cameras that took a target's light frames.
 */
export interface TargetCameras {
  last_frame_time: number | null;
  cameras: Record<string, TargetCameraFrames>;
}

/**
 * One card of a FITS header.
 */
export interface HeaderCard {
  key: string;
  value: string;
  comment: string;
}

/**
 * A galaxy, nebula or group that image stacks show.
 */
export interface DetectedFieldObject {
  name: string;
  simbad_id: string;
  /** The members of a group are named, not listed as objects of their own. */
  kind: "galaxy" | "nebula" | "group";
  ra: number;
  dec: number;
  major_axis_arcmin: number;
  minor_axis_arcmin: number;
  /** Degrees east of north, or null when it could not be found. */
  position_angle_deg: number | null;
  /** True when the catalog gave no shape, so the outline is a circle. */
  shape_assumed: boolean;
  members: string[];
  /** The ids of the targets whose image stacks show the object. */
  seen_in: string[];
}

/**
 * A stack made before the search for objects existed.
 */
export interface StackWithoutObjects {
  target_id: string;
  stack: string;
}

/**
 * A star that matches the filter chips.
 */
export interface FilteredStarRow {
  id: string;
  name: string;
  ra: number | null;
  dec: number | null;
  magnitude: number | null;
  /** True when `magnitude` is a real catalog magnitude. */
  has_catalog_magnitude?: boolean;
  /** The class letter our own spectrum gave, empty when none. */
  spectral_type: string;
  has_spectra: boolean;
  has_photometry: boolean;
  target_ids?: string[];
  /** How likely the measured class is right (0 to 1), or null. */
  class_probability: number | null;
  emission?: boolean;
}

/**
 * What is left of one row of a plan.
 */
export interface RemainingExposure {
  /** The row's filter. */
  filter: FilterType;
  /** The exposure of one frame, in seconds. */
  exposure_s: number;
  /** Frames taken and not set aside, whether or not they are in the library yet. */
  frames_taken: number;
  /** Frames the row asks for. */
  frames_planned: number;
  /** The time the row still needs by the clock, in seconds. 0 when done. */
  time_s: number;
}

/**
 * Something that went wrong on the telescope computer during a night.
 */
export interface HealthEvent {
  /** When it happened. */
  time: string;
  /** What happened. */
  kind: "low_voltage" | "device_lost" | "computer_restart" | "kstars_restart" | "phd2_restart";
  /** For a lost device, which one, such as ``Guide camera``. */
  device?: string | null;
}

/**
 * One environmental threshold the safety monitor evaluates.
 *
 * `comparison` names how `unsafe_threshold` is applied to the named
 * measurement -- e.g. ``"greater_than"``, ``"less_than"`` -- rather
 * than being hardcoded per measurement, so a new sensor is
 * configuration, not a new evaluation path
 * (`Wayfinding_Library_Architecture.md` Section 6.5).
 */
export interface SafetyRule {
  id: string;
  measurement: string;
  comparison: string;
  unsafe_threshold: number;
  marginal_threshold?: number | null;
  staleness_bound_s?: number;
}

/**
 * The current environmental judgment.
 *
 * `UNKNOWN` says that no reading tells whether the weather is safe. It is
 * not a level between `SAFE` and `UNSAFE` (see
 * `SafetyAssessment.permits_observing`).
 */
export enum SafetyVerdict {
  SAFE = "SAFE",
  MARGINAL = "MARGINAL",
  UNSAFE = "UNSAFE",
  UNKNOWN = "UNKNOWN"
}

/**
 * The physical form of the observatory's protective structure.
 */
export enum EnclosureType {
  ROLL_OFF_ROOF = "roll_off_roof",
  DOME = "dome"
}

/**
 * The delegation state of one capability, and since when.
 */
export interface CapabilityDelegation {
  capability: ObservatoryCapability;
  state: DelegationState;
  effective_since?: string;
  promotion_evidence_note?: string;
}

/**
 * The calibration frames of one kind that fit one exposure group.
 */
export interface GroupCalibration {
  /** How many the stacker would use; 0 when none fits. */
  count: number;
  /** Whether they were taken at another setting than the pictures. */
  near?: boolean;
}

/**
 * What was measured on one stacked image.
 *
 * A number that could not be measured is `None`, and ``not_measured`` says
 * why. No number is ever replaced by a default.
 */
export interface StackMeasurements {
  path: string;
  sky_level?: number | null;
  normalized_noise?: number | null;
  normalized_noise_uncertainty?: number | null;
  fine_grain_noise_fraction?: number | null;
  flatness_rms?: number | null;
  flatness_peak_to_peak?: number | null;
  fwhm_px?: number | null;
  fwhm_estimator?: string | null;
  fwhm_on_scale_px?: number | null;
  zero_fraction?: number | null;
  not_measured?: Record<string, string>;
  notes?: string[];
}

/**
 * How much of the computer the app uses.
 */
export interface ResourceUse {
  system_ram_usage_percent: number;
  vram_status: string;
}

/**
 * Whether the telescope's device server is connected.
 */
export interface IndiConnection {
  status: string;
  devices: string[];
}

/**
 * A gain or a read noise, and where it came from.
 */
export interface CameraNoiseNumber {
  value: number;
  status: string;
  kind: string;
  source: string;
}

/**
 * One point of the chart.
 *
 * Attributes
 * ----------
 * frames : `float`
 * The exposure, counted in frames of the stack's usual length.
 * signal_to_noise : `float`
 * How clear faint stars are, in the units of the vertical axis: percent
 * of the most possible, or a multiple of today's stack when there is no
 * such limit.
 */
export interface StackingGainPoint {
  frames: number;
  signal_to_noise: number;
}

/**
 * A star on a stack, with its name.
 */
export interface AstrometryOverlayStar {
  id: string;
  name: string;
  /** Pixels from 1, on the stack's processed picture. */
  x: number;
  y: number;
  match_kind?: "matched" | "unmatched" | "catalog_only";
  is_catalog_identified?: boolean;
  ra_deg?: number | null;
  dec_deg?: number | null;
  g_mag?: number | null;
  gaia_source_id?: string | null;
  name_source?: string | null;
  library_id?: string | null;
  has_photometry?: boolean;
  has_spectroscopy?: boolean;
  reference_width: number;
  reference_height: number;
  radius_px?: number | null;
}

/**
 * A galaxy, nebula or group drawn on a stack.
 */
export interface AstrometryOverlayObject {
  name: string;
  simbad_id: string;
  kind: string;
  /** Pixels from 1, on the stack's processed picture. */
  x: number;
  y: number;
  major_axis_px: number;
  minor_axis_px: number;
  /** The major axis in the picture, in degrees from +x toward +y. */
  angle_deg: number;
  ra_deg: number;
  dec_deg: number;
  major_axis_arcmin: number;
  minor_axis_arcmin: number;
  shape_assumed: boolean;
  members: string[];
  reference_width: number;
  reference_height: number;
}

/**
 * A target's light frames from one camera.
 */
export interface TargetCameraFrames {
  frame_count: number;
  last_frame_time: number | null;
}

/**
 * One hardware-facing capability whose delegation state is tracked.
 *
 * Corresponds one-to-one with the functional modules of the incumbent
 * software this architecture is designed to replace
 * (`Wayfinding_Library_Architecture.md` Section 2.3).
 */
export enum ObservatoryCapability {
  MOUNT_CONTROL = "MOUNT_CONTROL",
  PLATE_SOLVE_ALIGNMENT = "PLATE_SOLVE_ALIGNMENT",
  AUTOGUIDING = "AUTOGUIDING",
  AUTOFOCUS = "AUTOFOCUS",
  CAPTURE_ORCHESTRATION = "CAPTURE_ORCHESTRATION",
  OBSERVATORY_SAFETY = "OBSERVATORY_SAFETY"
}

/**
 * Which system currently performs a capability.
 *
 * `SHADOWED` is not a valid state for `OBSERVATORY_SAFETY`
 * (`Wayfinding_Library_Architecture.md` Section 2.3, "Safety is never
 * shadowed") -- enforced by the delegation policy reader, not by this
 * enum, since the restriction is per-capability rather than global.
 */
export enum DelegationState {
  DELEGATED = "DELEGATED",
  SHADOWED = "SHADOWED",
  AUTHORITATIVE = "AUTHORITATIVE"
}

/**
 * Every RPC method the backend serves, from backend/public_interface.py.
 */
export const RPC_METHODS = [
  "system:health",
  "system:catalog_status",
  "system:programs",
  "system:static_mounts",
  "system:frontend_log",
  "system:get_config",
  "system:can_locate",
  "system:locate",
  "system:save_config",
  "system:cameras",
  "system:filters",
  "system:notifications",
  "system:save",
  "library:call",
  "docs:get_topic",
  "ui:show",
  "ui:get_displays",
  "ui:get_selection",
  "ui:save_screenshot",
  "ui:set_selection",
  "ui:capture_window",
  "handoff:get_state",
  "handoff:update_state",
  "phone:get_access",
  "phone:create_key",
  "phone:remove_key",
  "guiding:status",
  "guiding:start",
  "guiding:stop",
  "guiding:capture_frame",
  "telescope:abort_motion",
  "telescope:focus_move",
  "telescope:get_focuser_position",
  "telescope:manual_move",
  "telescope:park",
  "telescope:refocus",
  "telescope:set_filter",
  "telescope:set_slew_rate",
  "telescope:set_tracking",
  "telescope:slew_coordinates",
  "telescope:slew_target",
  "telescope:status",
  "telescope:sync",
  "telescope:is_syncing",
  "telescope:unpark",
  "telescope:warm_camera",
  "telescope:indi_devices",
  "telescope:indi_properties",
  "telescope:set_indi_property",
  "telescope:alignment_start",
  "telescope:alignment_stop",
  "telescope:sync_logs",
  "observatory:list_cameras",
  "observatory:get_equipment_configuration",
  "observatory:list_configurations",
  "observatory:set_default_configuration",
  "observatory:set_active_camera",
  "observatory:get_active_telescope",
  "observatory:set_active_telescope",
  "observatory:get_horizon_zones",
  "observatory:set_horizon_zones",
  "observatory:clear_horizon_zones",
  "observatory:get_skyline_map",
  "observatory:get_source",
  "observatory:set_source",
  "observatory:set_up_simulator",
  "observatory:get_computer_setup",
  "observatory:open_computer_setup",
  "observatory:enter_monitoring_mode",
  "observatory:enter_controller_mode",
  "ingestion:start",
  "ingestion:status",
  "ingestion:scan",
  "ingestion:stats",
  "ingestion:list_files",
  "ingestion:reindex",
  "processing:stack",
  "processing:cancel",
  "processing:status",
  "processing:stack_summary",
  "processing:remake_preview",
  "processing:check_stack",
  "processing:stacking_gain",
  "quality:set_aside_frames",
  "quality:choose_blink_pair",
  "quality:measure_stack",
  "quality:query",
  "jobs:query",
  "analysis:analyze_image",
  "analysis:get_results",
  "analysis:cancel",
  "analysis:identify_stack",
  "analysis:get_stack_identification",
  "target:list",
  "target:get",
  "target:create",
  "target:lookup",
  "target:update",
  "target:delete",
  "target:add_data",
  "target:send_to_phone",
  "target:refresh",
  "target:get_files",
  "target:get_frame_statuses",
  "target:put_back_frames",
  "target:get_camera_index",
  "target:get_frames_grouped",
  "target:get_frame_header",
  "astronomy:list",
  "astronomy:count",
  "astronomy:target_data_availability",
  "astronomy:get",
  "astronomy:delete",
  "astronomy:analyze_periodicity",
  "astronomy:get_overlay_stars",
  "astronomy:visible",
  "planetarium:get_sources",
  "planetarium:get_targets",
  "planetarium:get_visibility",
  "planetarium:get_sun",
  "planetarium:get_observer_location",
  "planetarium:get_catalog_sources",
  "planetarium:get_deep_catalog_status",
  "planetarium:get_constellation_lines",
  "planetarium:get_counts",
  "planetarium:get_galaxy_targets",
  "planetarium:get_detected_field_objects",
  "stars:query_filtered",
  "planetarium:get_stack_pictures",
  "imaging:capture",
  "imaging:stop_capture",
  "images:list_pictures",
  "images:get_target_frame",
  "images:get_light_frame_data",
  "images:convert_fits",
  "images:measure_star_profile",
  "images:map_position",
  "images:measure_detections",
  "images:delete",
  "images:last",
  "images:last_quality",
  "calibration:measure_sensor_noise",
  "mosaic:preview",
  "plan:current_schedule",
  "plan:edit_schedule",
  "plan:add_to_tonight",
  "plan:arrange_schedule",
  "plan:get_clouds",
  "plan:list_observations",
  "plan:create_observation",
  "plan:plan_again",
  "plan:edit_observation",
  "performance:query",
  "performance:get",
  "performance:query_newest_alignments",
  "performance:get_limits",
  "observatory:safety_status",
  "calibration:query",
  "sequencer:begin",
  "sequencer:pause",
  "sequencer:skip",
  "sequencer:stop",
  "sequencer:status",
  "sequencer:take_darks",
  "sequencer:finish",
] as const;

/** The name of one RPC method the backend serves. */
export type RpcMethod = (typeof RPC_METHODS)[number];

/**
 * Every event the backend pushes to the app over the events WebSocket,
 * from backend/public_interface.py.
 */
export const UI_EVENTS = {
  /** The stellar catalog was written to somewhere, so cached star lists are stale. */
  "catalog:changed": "catalog:changed",
  /** A frame measurement job stored new quality rows. The payload is {target_id, frames_measured, observing_night_ids}. */
  "quality:measured": "quality:measured",
  /** A new picture was copied while a frame sync still runs, before it is measured. Last Image reads again. The payload is empty. */
  "library:picture_arrived": "library:picture_arrived",
  /** A frame sync (the Download Frames button, an automatic download or an AI tool) ended, with new frames in the library and measured. The payload is {target_id, frames_added, is_calibration}, where is_calibration is true when the sync was of a calibration folder (bias, dark or flat) and not a target. */
  "library:frames_updated": "library:frames_updated",
  /** The skyline scan wrote its map or stopped writing it, or new pictures showed more open sky. The Planetarium reads the map again. The payload is empty. */
  "skyline:map_changed": "skyline:map_changed",
  /** A guide log sync (the sync button or the automatic download) stored guiding samples. The payload is {night_ids, samples_stored}, where night_ids lists the observing nights the samples belong to. Past-night guiding views read again. */
  "library:guiding_updated": "library:guiding_updated",
  /** A write changed a night's schedule. The payload is {schedule_id, revision, changed}, where revision is the revision now stored and changed lists the kind of each change. */
  "plan:changed": "plan:changed",
  /** A write created, edited, deleted, dismissed, brought back or planned an observation, or a suggestion refresh ran. The payload is {observation_id, target_id, kind, revision}; kind says which. After a refresh, kind is "refreshed", observation_id and target_id are null, and the payload adds the counts added, updated, deleted, recorded and checklist_items_added, and deleted_observation_ids (the suggestions removed). */
  "observations:changed": "observations:changed",
  /** Library data changed through a write of the backend, such as a target, star or setting edit. The payload is {domain, reason}. The domain is targets, stars, settings or jobs (any data may be new); the reason is the RPC method, or library:claimed. The views showing that data read it again. */
  "library:changed": "library:changed",
  /** A job ended, whichever program ran it. It is sent once for each job, and nothing else tells of it. The payload is the job's full record, as jobs:query gives it. Any library data may be new, above all that of the job's target. */
  "job:ended": "job:ended",
  /** The mount, processing jobs, health status, library claim, alerts or observing session changed. The processing part lists the running jobs, as jobs:query gives them. The session part is what sequencer:status answers. The library part says whether another program holds the library (the backend can then only read) and who. The alerts part lists {id, kind, message, since} for what the user must act on now. It is null until the telescope was read once after a start of the backend; the apps then change nothing. */
  "system_state_update": "system_state_update",
  /** A backend log line, for the app's log panel. */
  "log": "log",
  /** The shared workspace state changed, such as the selected target. */
  "handoff": "handoff",
  /** Another client asked the app to switch to a screen. */
  "navigate-mode": "navigate-mode",
  /** Another client asked the desktop app to save a picture of its main window. The payload is {path}, the PNG file to write; Electron checks it before saving. */
  "capture-window": "capture-window",
} as const;

/** The name of one event the backend pushes to the app. */
export type UiEvent = (typeof UI_EVENTS)[keyof typeof UI_EVENTS];

/** The app's displays in screen order, from backend/public_interface.py. */
export const DISPLAYS = [
  "Image Viewer",
  "Astronomy Manager",
  "Planetarium",
  "Image Processing",
  "Observatory Manager",
  "Observation Manager",
] as const;

/** The name of one display. */
export type DisplayName = (typeof DISPLAYS)[number];

/**
 * The path of every other route the backend serves, by name, from
 * backend/public_interface.py.
 */
export const BACKEND_ROUTES = {
  /** Answers every RPC method in RPC_METHODS. */
  rpc: "/api/rpc",
  /** Says whether start-up warm-up has finished. */
  ready: "/api/ready",
  /** Gives the token to the app on this computer. */
  sessionToken: "/api/session-token",
  /** Tells a companion phone where to connect. */
  pairingInfo: "/api/pairing-info",
  /** Says the backend is running. */
  root: "/",
  /** Streams live events and telemetry to the app. */
  eventsSocket: "/ws/events",
  /** Carries app requests without the browser's limit of 6 at a time. */
  rpcSocket: "/ws/rpc",
  /** Serves raw frames, then stacks, by their path in the frames folder. */
  staticFrames: "/static/frames",
  /** Serves files by their path in the library folder. */
  staticLibrary: "/static",
} as const;

/** What each RPC method takes, read from its handler in the backend. */
export interface RpcInputs {
  /** Aggregate hardware and system health status. */
  "system:health": Record<string, never>;
  /** Say which offline catalogs are on this computer. */
  "system:catalog_status": Record<string, never>;
  /** Tell a client which image programs are on this computer. */
  "system:programs": Record<string, never>;
  /** Tell a client which folders the backend serves and at which URL. */
  "system:static_mounts": Record<string, never>;
  /** Write a message from the browser app to the backend log. */
  "system:frontend_log": { level: string; message: string; stack?: string | null; [key: string]: any };
  /** Return the entire configuration as a dictionary of sections. */
  "system:get_config": Record<string, never>;
  /** Say whether a position can be asked for, and if not, why. */
  "system:can_locate": Record<string, never>;
  /** Find the position now. */
  "system:locate": Record<string, never>;
  /** Save new settings. */
  "system:save_config": { config: Record<string, any> };
  /** Return a list of available camera names from configuration. */
  "system:cameras": Record<string, never>;
  /** List the filters you can plan with. */
  "system:filters": Record<string, never>;
  /** Retrieve notifications. */
  "system:notifications": { unread_only?: boolean };
  /** Answer the app's "save" request; there is nothing left to save. */
  "system:save": Record<string, never>;
  /** Run one public library method. */
  "library:call": { library: "astrometrics" | "wayfinder"; path: string; args?: any[] | null; kwargs?: Record<string, any> | null };
  /** Retrieve markdown content for a documentation topic. */
  "docs:get_topic": { topic_id: string };
  /** Ask every open app window to open a screen and select on it. */
  "ui:show": { view: string; target?: string | null; star?: string | null; fov_deg?: number | null };
  /** Give the names of the app's displays, in screen order. */
  "ui:get_displays": Record<string, never>;
  /** Return what the user has selected in the app (``ui:get_selection``). */
  "ui:get_selection": Record<string, never>;
  /** Save a picture of the desktop app's main window. */
  "ui:save_screenshot": { path?: string | null };
  /** Store what Image Processing has picked now. */
  "ui:set_selection": { target?: string | null; path?: string | null; kind?: "stack" | "frame" | null; star?: Record<string, any> | null };
  /** Ask the desktop app to save a picture of its main window. */
  "ui:capture_window": { name: string; folder?: "docs" | "scratch"; timeout_seconds?: number };
  /** Return the current active workspace state. */
  "handoff:get_state": Record<string, never>;
  /** Update active state fields and broadcast changes to all devices. */
  "handoff:update_state": { active_mode?: string | null; selected_target?: string | null; coordinates?: Record<string, any> | null; telemetry?: Record<string, any> | null; origin_device?: string; planning_time?: string | null; clear_planning_time?: boolean };
  /** Say what a phone needs to connect. */
  "phone:get_access": Record<string, never>;
  /** Make or replace the key. */
  "phone:create_key": Record<string, never>;
  /** Delete the key, which drops the phones within a second. */
  "phone:remove_key": Record<string, never>;
  /** Report the guiding going on now. */
  "guiding:status": Record<string, never>;
  /** Start guiding, and return when the guider guides. */
  "guiding:start": { exposure_s?: number | null; gain?: number | null };
  /** Stop the guide loop and wait for it to end. */
  "guiding:stop": Record<string, never>;
  /** Take one exposure with the guide camera. */
  "guiding:capture_frame": { exposure_s?: number; gain?: number | null };
  /** Abort all telescope mount motion immediately via astrometrics. */
  "telescope:abort_motion": Record<string, never>;
  /** Move focuser via the high-level interface. */
  "telescope:focus_move": { steps: number };
  /** Get current focuser position via the high-level interface. */
  "telescope:get_focuser_position": Record<string, never>;
  /** Start or stop manual movement via the high-level interface. */
  "telescope:manual_move": { direction: string; start?: boolean };
  /** Answer the plain park command: end a running session, then park. */
  "telescope:park": Record<string, never>;
  /** Have the telescope focus now. A running session allows this. */
  "telescope:refocus": Record<string, never>;
  /** Set the active filter on the filterwheel. */
  "telescope:set_filter": { filter: string };
  /** Set slew rate (0-3) via the high-level interface. */
  "telescope:set_slew_rate": { rate_index: number };
  /** Set tracking state via the high-level interface. */
  "telescope:set_tracking": { enabled: boolean };
  /** Command the telescope to slew to the specified coordinates. */
  "telescope:slew_coordinates": { ra: number; dec: number; solar_filter_attached?: boolean };
  /** Resolve a target name from the library and slew to it. */
  "telescope:slew_target": { target_id: string; solar_filter_attached?: boolean };
  /** Return the last polled status when it is fresh, else poll now. */
  "telescope:status": Record<string, never>;
  /** Start copying one target's (or calibration folder's) new frames. */
  "telescope:sync": { object_id: string; dry_run?: boolean };
  /** Return whether `object_id` has a sync running. */
  "telescope:is_syncing": { object_id: string };
  /** Command the telescope to unpark via the high-level interface. */
  "telescope:unpark": Record<string, never>;
  /** Warm the camera slowly, then switch its cooler off. */
  "telescope:warm_camera": Record<string, never>;
  /** List connected INDI device names. */
  "telescope:indi_devices": Record<string, never>;
  /** List all registered properties for an INDI device. */
  "telescope:indi_properties": { device: string };
  /** Modify a property element on an INDI device. */
  "telescope:set_indi_property": { device: string; name: string; value: any; element?: string | null };
  /** Start centering the mount on a sky position, in the background. */
  "telescope:alignment_start": { target_ra: string; target_dec: string };
  /** Stop the current centering run. */
  "telescope:alignment_stop": Record<string, never>;
  /** Copy the new guide and Ekos logs and store their guiding samples. */
  "telescope:sync_logs": { dry_run?: boolean };
  /** List the camera profiles the configuration knows. */
  "observatory:list_cameras": Record<string, never>;
  /** Report the active telescope and camera and what they can see. */
  "observatory:get_equipment_configuration": Record<string, never>;
  /** List the stored configurations and say which is the default. */
  "observatory:list_configurations": Record<string, never>;
  /** Make a stored configuration the default one. */
  "observatory:set_default_configuration": { configuration_id: string };
  /** Make a camera the active one. */
  "observatory:set_active_camera": { camera_name: string };
  /** Read the active telescope with its safety limits. */
  "observatory:get_active_telescope": Record<string, never>;
  /** Choose the active telescope, and optionally save its safety limits. */
  "observatory:set_active_telescope": { telescope_id: string; limits?: Record<string, number | boolean> | null };
  /** Read the keep-out zones of the equipment in use. */
  "observatory:get_horizon_zones": Record<string, never>;
  /** Replace the keep-out zones of the equipment in use. */
  "observatory:set_horizon_zones": { zones: HorizonZone[] };
  /** Remove the keep-out zones of the equipment in use. */
  "observatory:clear_horizon_zones": Record<string, never>;
  /** Give the whole sky, and what a running scan is doing. */
  "observatory:get_skyline_map": { view?: "even" | "raw" };
  /** Describe the observatory source for the settings and the header. */
  "observatory:get_source": Record<string, never>;
  /** Save a new source and end the backend for the launcher. */
  "observatory:set_source": { source: string };
  /** Start the setup of the simulator, which goes on in the background. */
  "observatory:set_up_simulator": Record<string, never>;
  /** Say which command the setup needs you to run, if any. */
  "observatory:get_computer_setup": Record<string, never>;
  /** Open a terminal with the command of the missing step. */
  "observatory:open_computer_setup": Record<string, never>;
  /** Hand every capability back to the outside software, to watch only. */
  "observatory:enter_monitoring_mode": { reason?: string };
  /** Let this app drive every capability it is allowed to drive. */
  "observatory:enter_controller_mode": { reason?: string; shadow_first?: boolean };
  /** Start ingestion from structured arguments. */
  "ingestion:start": { type: "local" | "remote"; source_path: string; target_name?: string | null; telescope?: string | null; selected_files?: string[] | null };
  /** Return ingestion job status, progress, and tail of log lines. */
  "ingestion:status": { job_id: string };
  /** RPC wrapper for scanning remote targets. */
  "ingestion:scan": Record<string, never>;
  /** Return file count for a remote folder resolving the name first. */
  "ingestion:stats": { folder: string };
  /** List individual FITS filenames in a remote target folder. */
  "ingestion:list_files": { folder: string };
  /** Start a full library re-indexing background task. */
  "ingestion:reindex": Record<string, never>;
  /** Start a background stacking job for a target. */
  "processing:stack": { target_id: string; image_files?: string[] | null; kind?: "imaging" | "spectral" | null; filter_name?: string | null; first_file?: string | null; last_file?: string | null; since?: string | null; until?: string | null; camera_id?: string | null; focal_length_mm?: number | null; force?: boolean; denoise?: boolean | null; denoise_strength?: number | null; star_toning?: boolean | null };
  /** Cancel active stacking jobs and picture remakes for a target. */
  "processing:cancel": { target_id: string };
  /** Verify if a target has any running stacking jobs. */
  "processing:status": { target_id: string };
  /** Summarize one stack of a target (``processing:stack_summary``). */
  "processing:stack_summary": { target: string; stack_path: string };
  /** Make a target's preview picture again, as a background job. */
  "processing:remake_preview": { target_id: string; kind?: "imaging" | "spectral"; denoise?: boolean | null; denoise_strength?: number | null; star_toning?: boolean | null; stack_path?: string | null; camera_id?: string | null; focal_length_mm?: number | null };
  /** Check what a stack would do with its frames, as a background job. */
  "processing:check_stack": { target_id: string; image_files?: string[] | null; kind?: "imaging" | "spectral" | null; filter_name?: string | null; first_file?: string | null; last_file?: string | null; since?: string | null; until?: string | null; camera_id?: string | null; focal_length_mm?: number | null };
  /** Give the signal and exposure chart of one stack. */
  "processing:stacking_gain": { target_id: string; stack_path: string };
  /** List the frames the stacker set aside for a target, with reasons. */
  "quality:set_aside_frames": { target: string };
  /** Pick a typical frame and a reference star to blink a frame against. */
  "quality:choose_blink_pair": { target: string; path: string };
  /** Compare one of a target's stacks with the previous one, as a job. */
  "quality:measure_stack": { target_id: string; stack_path?: string | null };
  /** Read the newest stored measurements of a target, as a plain list. */
  "quality:query": { target_id: string; level?: string | null };
  /** List jobs, read one job or its warnings, or tail its log. */
  "jobs:query": { job_id?: string | null; target_id?: string | null; job_type?: string | null; status?: string | null; active_only?: boolean; detail?: "summary" | "full" | "log_tail" | "result" | "warnings"; lines?: number; limit?: number; offset?: number; before?: string | null; max_line_chars?: number | null };
  /** Start a background analysis job. */
  "analysis:analyze_image": { target_id: string; image_files?: string[] | null; filter_name?: string | null; type?: string; stages?: ("astrometry" | "photometry" | "spectroscopy")[] | null; camera_id?: string | null; focal_length_mm?: number | null; force?: boolean; stack_path?: string | null };
  /** Get the results of the analysis job if complete. */
  "analysis:get_results": { target_id: string; filter_name?: string | null };
  /** Cancel an active analysis job, or say why it cannot be cancelled. */
  "analysis:cancel": { target_id: string; filter_name?: string | null };
  /** Start the astrometry run on a target's stack, as a job. */
  "analysis:identify_stack": { target_id: string; stack_path: string; force?: boolean };
  /** Read the star names of a stack, and whether a job is making them. */
  "analysis:get_stack_identification": { target_id: string; stack_path: string; on_stack?: boolean };
  /** Return a summarized catalog list of all registered targets. */
  "target:list": Record<string, never>;
  /** Answer ``target:get``: one target, or all, as the app reads them. */
  "target:get": { target_id?: string | null; detail?: "full" | "summary" };
  /** Answer ``target:create``: make a target and send it. */
  "target:create": { target_id: string; ra?: string | null; dec?: string | null };
  /** Say which library target a name means, or whether it is known. */
  "target:lookup": { name: string };
  /** Update specific attributes on a target by ID. */
  "target:update": { target_id: string; updates: Record<string, any> };
  /** Delete a target with its results, or list what would go with it. */
  "target:delete": { target_id: string; token?: string | null };
  /** Add a captured frame file to a target, and measure it. */
  "target:add_data": { target_id: string; image_file: string };
  /** Send the JPEG that goes with a chosen picture to the user's phone. */
  "target:send_to_phone": { target_id: string; picture_path?: string | null };
  /** RPC wrapper to trigger frame scans on a target. */
  "target:refresh": { target_id: string; prune_missing?: boolean };
  /** Return a formatted catalog file list with all frame details. */
  "target:get_files": { target_id: string };
  /** Say what state each frame of a target is in, for the File Browser. */
  "target:get_frame_statuses": { target_id: string };
  /** Move set-aside frames back into a target, where they stay. */
  "target:put_back_frames": { target_id: string; paths: string[] };
  /** Summarize which camera took each target's frames, and when. */
  "target:get_camera_index": Record<string, never>;
  /** Calculate exposure specs grouped by filter, with calibration status. */
  "target:get_frames_grouped": { target_id: string; camera?: string | null };
  /** Read a frame's FITS header and the turn that shows it as the stack. */
  "target:get_frame_header": { frame_path: string; target_id?: string | null };
  /** List one page of star summaries for the Astronomy Manager. */
  "astronomy:list": { target_id?: string | null; limit?: number | null; offset?: number | null; search?: string | null; filter_type?: string | null };
  /** Count the stars a scoped, filtered listing would return. */
  "astronomy:count": { target_id?: string | null; search?: string | null; filter_type?: string | null };
  /** Say how many stars each target has, and what data they have. */
  "astronomy:target_data_availability": Record<string, never>;
  /** RPC wrapper to resolve an astronomy object using fuzzy matching. */
  "astronomy:get": { star_id?: string | null; search_term?: string | null };
  /** Delete a star, or list what would go with it. */
  "astronomy:delete": { star_id: string; token?: string | null };
  /** Search a star's light curve for a repeating pattern, and save it. */
  "astronomy:analyze_periodicity": { star_id: string };
  /** Place a target's catalog stars on an image, remembering answers. */
  "astronomy:get_overlay_stars": { target_id: string; limit?: number; image_path?: string | null };
  /** List the library targets above the horizon now, highest first. */
  "astronomy:visible": { all_targets?: boolean };
  /** List the library targets and stars to draw in a sky region. */
  "planetarium:get_sources": { ra_deg: number; dec_deg: number; radius_deg: number; include_catalog?: boolean; magnitude_max?: number | null; include_stars_without_catalog_magnitude?: boolean };
  /** List every library target that has coordinates, for the sky map. */
  "planetarium:get_targets": Record<string, never>;
  /** Say where objects are in the sky, for the Planetarium's details. */
  "planetarium:get_visibility": { objects: Record<string, any>[]; time?: string | null; until?: string | null; include?: string[] | null };
  /** Say where the Sun stands around a moment, for the Planetarium. */
  "planetarium:get_sun": { time?: string | null };
  /** Return where the observatory is. */
  "planetarium:get_observer_location": Record<string, never>;
  /** List the stars the enabled online catalog drivers find in a region. */
  "planetarium:get_catalog_sources": { ra_deg: number; dec_deg: number; radius_deg: number; catalog_drivers: string[]; magnitude_max?: number | null };
  /** Say how much of the downloaded deep-star catalog is installed. */
  "planetarium:get_deep_catalog_status": Record<string, never>;
  /** Return all bundled constellation stick-figure line segments. */
  "planetarium:get_constellation_lines": Record<string, never>;
  /** Count the stars and galaxies the Planetarium's chips show. */
  "planetarium:get_counts": { target?: string | null; target_ids?: string[] | null };
  /** List the library targets that are, or show, a galaxy. */
  "planetarium:get_galaxy_targets": Record<string, never>;
  /** List every galaxy, nebula and group the library's image stacks show. */
  "planetarium:get_detected_field_objects": Record<string, never>;
  /** List the stars that match every filter chip that is on. */
  "stars:query_filtered": { target?: string | null; spectral_class?: string | null; variable?: boolean | null; emission?: boolean | null; measured?: boolean | null; feature?: string | null; text?: string | null; limit?: number | null; offset?: number; target_ids?: string[] | null };
  /** List each target's stack picture with where it lies on the sky. */
  "planetarium:get_stack_pictures": Record<string, never>;
  /** Start a capture run in the background. */
  "imaging:capture": { target_id: string; exposure_s: number; count?: number; image_type?: string; filter?: string | null; delay_s?: number; dither?: boolean };
  /** Stop the capture run the app started, keeping the frames taken. */
  "imaging:stop_capture": Record<string, never>;
  /** List every stretched FITS picture of a target, newest made first. */
  "images:list_pictures": { target_id: string };
  /** Find the path of a target's frame by gain, exposure and order. */
  "images:get_target_frame": { target_id: string; gain: number | null; exposure_s: number; index?: number };
  /** Draw one of a target's frames, chosen by gain, exposure and order. */
  "images:get_light_frame_data": { target_id: string; gain: number | null; exposure_s: number; index?: number; stretch?: boolean };
  /** Draw a FITS file, named by its path, for the viewer. */
  "images:convert_fits": { path: string; maxdim?: number; stretch?: boolean };
  /** Measure the profile of the star at a clicked position. */
  "images:measure_star_profile": { path: string; x: number; y: number; radius_px?: number | null; cut_angle_deg?: number; cut_half_length_px?: number | null; search_radius_px?: number | null };
  /** Find where a pixel of one image is on another image. */
  "images:map_position": { from_path: string; x: number; y: number; to_path: string };
  /** List the stars the astrometry run's star finder detects in an image. */
  "images:measure_detections": { path: string };
  /** Delete frame files of a target, or list what would go. */
  "images:delete": { paths: string[]; target_id: string; token?: string | null };
  /** Draw tonight's most recently created FITS file. */
  "images:last": { stretch?: boolean };
  /** Say how good the newest picture is, the one `get_last_image` draws. */
  "images:last_quality": Record<string, never>;
  /** Measure a camera setting's gain and read noise; save it if asked. */
  "calibration:measure_sensor_noise": { camera_id: string; gain: number; offset: number; binning?: string; temperature_c?: number | null; exposure_s?: number | null; telescope?: string | null; filter_name?: string | null; save?: boolean };
  /** Work out the panel centers of a grid around a point. */
  "mosaic:preview": { center_ra: number; center_dec: number; grid: Record<string, any>; rotation_deg?: number };
  /** Read tonight's schedule for the apps, at once after a start. */
  "plan:current_schedule": Record<string, never>;
  /** Reorder a schedule, take observations out or set its calibration. */
  "plan:edit_schedule": { night?: string | null; observation_ids?: string[] | null; expected_revision?: number | null; calibration?: ExposureRequest[] | null };
  /** Put an observation at the end of tonight's schedule. */
  "plan:add_to_tonight": { observation_id: string };
  /** Sort tonight's schedule for the least air mass, or build it. */
  "plan:arrange_schedule": Record<string, never>;
  /** Give the cloud of each hour from sunset to sunrise. */
  "plan:get_clouds": Record<string, never>;
  /** List observations for the apps, at once after a start. */
  "plan:list_observations": { status?: string | string[] | null; target?: string | null; night?: string | null; order_by?: "newest" | "time" | "gain" | null; limit?: number | null };
  /** Plan a target and announce it. */
  "plan:create_observation": { target: string; exposures?: ExposureRequest[] | null; dither?: DitherConfig | null; minimum_altitude_deg?: number | null; timing?: ObservationTiming | null; timing_at?: string | null; framing?: Framing | null; notes?: string | null };
  /** Plan a target again, with the plan and note of an earlier one. */
  "plan:plan_again": { observation_id: string };
  /** Change or delete an observation and announce it. */
  "plan:edit_observation": { observation_id: string; exposures?: ExposureRequest[] | null; dither?: DitherConfig | null; minimum_altitude_deg?: number | null; timing?: ObservationTiming | null; timing_at?: string | null; framing?: Framing | null; notes?: string | null; status?: "planned" | "dismissed" | "suggested" | "complete" | null; delete?: boolean; expected_revision?: number | null };
  /** List the newest nights, without the points of their alignments. */
  "performance:query": { limit?: number };
  /** Read one night. */
  "performance:get": { night: string };
  /** Read the newest alignment of each target, from every night. */
  "performance:query_newest_alignments": Record<string, never>;
  /** Read what the equipment normally manages. */
  "performance:get_limits": Record<string, never>;
  /** Read who is in control of the equipment. */
  "observatory:safety_status": Record<string, never>;
  /** Report on the calibration library. Nothing is written. */
  "calibration:query": { kind?: "dark" | "bias" | "flat" | null; detail?: "counts" | "target_match" | "target_frames"; target?: string | null; camera_id?: string | null };
  /** Start tonight's schedule, or go on with it after a pause. */
  "sequencer:begin": { in_daylight?: boolean; solar_filter_attached?: boolean };
  /** Pause after the picture being taken. */
  "sequencer:pause": Record<string, never>;
  /** End the current target for good and go on with the next one. */
  "sequencer:skip": { target_id?: string | null };
  /** End the session now, and park the telescope if asked. */
  "sequencer:stop": { park?: boolean };
  /** Give the state of the session without waiting for the telescope. */
  "sequencer:status": Record<string, never>;
  /** End the night, park, and hold the missing calibration for you. */
  "sequencer:take_darks": Record<string, never>;
  /** Mark one observation of tonight finished. */
  "sequencer:finish": { observation_id: string };
}

/** What each RPC method answers, read from its handler in the backend. */
export interface RpcAnswers {
  "system:health": SystemHealthAnswer;
  "system:catalog_status": OfflineCatalogReport;
  "system:programs": OutsideProgram[];
  "system:static_mounts": StaticMount[];
  "system:frontend_log": null;
  "system:get_config": Record<string, any>;
  "system:can_locate": CanLocate;
  "system:locate": Located;
  "system:save_config": boolean;
  "system:cameras": string[];
  "system:filters": FilterType[];
  "system:notifications": Record<string, any>[];
  "system:save": null;
  "library:call": any;
  "docs:get_topic": DocumentationTopic;
  "ui:show": null;
  "ui:get_displays": string[];
  "ui:get_selection": AppSelectionAnswer;
  "ui:save_screenshot": WindowPicture;
  "ui:set_selection": ImageSelection;
  "ui:capture_window": WindowPicture;
  "handoff:get_state": HandoffState;
  "handoff:update_state": HandoffState;
  "phone:get_access": PhoneAccess;
  "phone:create_key": PhoneAccess;
  "phone:remove_key": PhoneAccess;
  "guiding:status": LiveGuidingStatus | null;
  "guiding:start": boolean;
  "guiding:stop": boolean;
  "guiding:capture_frame": boolean;
  "telescope:abort_motion": boolean;
  "telescope:focus_move": boolean;
  "telescope:get_focuser_position": number;
  "telescope:manual_move": boolean;
  "telescope:park": boolean;
  "telescope:refocus": boolean;
  "telescope:set_filter": boolean;
  "telescope:set_slew_rate": boolean;
  "telescope:set_tracking": boolean;
  "telescope:slew_coordinates": boolean;
  "telescope:slew_target": boolean;
  "telescope:status": TelescopeStatus;
  "telescope:sync": TelescopeSync;
  "telescope:is_syncing": boolean;
  "telescope:unpark": boolean;
  "telescope:warm_camera": boolean;
  "telescope:indi_devices": string[];
  "telescope:indi_properties": Record<string, any>;
  "telescope:set_indi_property": boolean;
  "telescope:alignment_start": boolean;
  "telescope:alignment_stop": boolean;
  "telescope:sync_logs": LogSync;
  "observatory:list_cameras": EquipmentCameraProfile[];
  "observatory:get_equipment_configuration": EquipmentConfigurationResult | null;
  "observatory:list_configurations": ObservatoryConfigurationChoices;
  "observatory:set_default_configuration": boolean;
  "observatory:set_active_camera": boolean;
  "observatory:get_active_telescope": Telescope | null;
  "observatory:set_active_telescope": boolean;
  "observatory:get_horizon_zones": HorizonZone[];
  "observatory:set_horizon_zones": HorizonZonesChange;
  "observatory:clear_horizon_zones": HorizonZonesChange;
  "observatory:get_skyline_map": SkylineMapAnswer;
  "observatory:get_source": ObservatorySourceState;
  "observatory:set_source": SourceChange;
  "observatory:set_up_simulator": SimulatorSetup;
  "observatory:get_computer_setup": ComputerSetup;
  "observatory:open_computer_setup": ComputerSetup;
  "observatory:enter_monitoring_mode": SafetyModeResult;
  "observatory:enter_controller_mode": SafetyModeResult;
  "ingestion:start": StartedJob;
  "ingestion:status": IngestionProgress;
  "ingestion:scan": RemoteFolders;
  "ingestion:stats": RemoteFolderCount;
  "ingestion:list_files": RemoteFiles;
  "ingestion:reindex": string;
  "processing:stack": StackingStart;
  "processing:cancel": CancelProcessingResult;
  "processing:status": IsProcessing;
  "processing:stack_summary": StackSummaryAnswer;
  "processing:remake_preview": StackReviewStart;
  "processing:check_stack": StackReviewStart;
  "processing:stacking_gain": StackingGain;
  "quality:set_aside_frames": SetAsideFrameTransfer[];
  "quality:choose_blink_pair": BlinkPair;
  "quality:measure_stack": StackReviewStart;
  "quality:query": QualityMeasurement[];
  "jobs:query": JobQueryResult;
  "analysis:analyze_image": AnalysisStart;
  "analysis:get_results": AnalysisResult | null;
  "analysis:cancel": CancelAnalysisResult;
  "analysis:identify_stack": NamingStart;
  "analysis:get_stack_identification": StackIdentificationState;
  "target:list": ListedTarget[];
  "target:get": TargetObject | TargetObject[] | null;
  "target:create": TargetObject;
  "target:lookup": TargetLookup;
  "target:update": TargetObject | null;
  "target:delete": DeleteAnswer | null;
  "target:add_data": AddedFrame;
  "target:send_to_phone": SentPicture;
  "target:refresh": null;
  "target:get_files": TargetFileList;
  "target:get_frame_statuses": (FrameStatusReport & LiveFrameChecks);
  "target:put_back_frames": RestoredFrames;
  "target:get_camera_index": TargetCameraIndex;
  "target:get_frames_grouped": FrameGroup[];
  "target:get_frame_header": FrameHeaderAnswer;
  "astronomy:list": Spectrum[];
  "astronomy:count": number;
  "astronomy:target_data_availability": Record<string, StarData>;
  "astronomy:get": Spectrum | null;
  "astronomy:delete": DeleteAnswer | null;
  "astronomy:analyze_periodicity": Spectrum | null;
  "astronomy:get_overlay_stars": OverlayStars;
  "astronomy:visible": ObjectVisibility[];
  "planetarium:get_sources": SkySource[];
  "planetarium:get_targets": PlacedTarget[];
  "planetarium:get_visibility": ObjectVisibility[];
  "planetarium:get_sun": SunPlace[];
  "planetarium:get_observer_location": ObserverLocation | null;
  "planetarium:get_catalog_sources": CatalogSourcesResult;
  "planetarium:get_deep_catalog_status": DeepCatalogStatus;
  "planetarium:get_constellation_lines": ConstellationLineSegment[];
  "planetarium:get_counts": PlanetariumCounts;
  "planetarium:get_galaxy_targets": string[];
  "planetarium:get_detected_field_objects": DetectedFieldObjectsAnswer;
  "stars:query_filtered": FilteredStarsAnswer;
  "planetarium:get_stack_pictures": StackSkyPicture[];
  "imaging:capture": string;
  "imaging:stop_capture": boolean;
  "images:list_pictures": TargetPicture[];
  "images:get_target_frame": string;
  "images:get_light_frame_data": RenderedImage;
  "images:convert_fits": RenderedImage;
  "images:measure_star_profile": StarProfileMeasurement;
  "images:map_position": MappedPosition;
  "images:measure_detections": FoundStars;
  "images:delete": DeleteAnswer;
  "images:last": RenderedImage | null;
  "images:last_quality": ImageQuality | null;
  "calibration:measure_sensor_noise": SensorNoiseMeasurement;
  "mosaic:preview": MosaicPanel[];
  "plan:current_schedule": ObservationSchedule | null;
  "plan:edit_schedule": ObservationSchedule;
  "plan:add_to_tonight": ObservationSchedule;
  "plan:arrange_schedule": ObservationSchedule;
  "plan:get_clouds": CloudForecast;
  "plan:list_observations": Observation[];
  "plan:create_observation": Observation;
  "plan:plan_again": Observation;
  "plan:edit_observation": Observation;
  "performance:query": (NightPerformance & GuidingVerdict)[];
  "performance:get": (NightPerformance & GuidingVerdict) | null;
  "performance:query_newest_alignments": Alignment[];
  "performance:get_limits": EquipmentLimits | null;
  "observatory:safety_status": SafetyStatus;
  "calibration:query": CalibrationQueryResult;
  "sequencer:begin": SessionState;
  "sequencer:pause": SessionState;
  "sequencer:skip": SessionState;
  "sequencer:stop": SessionState;
  "sequencer:status": SessionState;
  "sequencer:take_darks": SessionState;
  "sequencer:finish": SessionState;
}
