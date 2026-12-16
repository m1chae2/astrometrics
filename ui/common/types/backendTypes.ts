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
 * Lists the different categories of images that can be processed.
 */
export enum ImageType {
  STAR_FIELD = "star_field",
  TARGET_IMAGE = "target_image"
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
 * A product whose ``quality`` group is read through a generated class.
 *
 * A product's registered metrics become the fields of its typed quality
 * class (see `pipelines/shared/quality/quality_class_generator.py`). Frames
 * and stacks join this list when their quality groups are built from the
 * registry.
 */
export enum QualityProduct {
  LIGHT_CURVE = "light_curve",
  SPECTRUM = "spectrum"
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
  logLevel?: string;
  requestId?: string | null;
}

/**
 * Per-frame statistics our own code computed from the pixels.
 *
 * Unlike `FrameRecord`'s other fields, which are recorded straight
 * from the camera at capture time with zero analysis, every field
 * here is the output of some pipeline stage (frame scanning,
 * registration) running our own code against the pixels. Split out so
 * "what the instrument wrote down" and "what we calculated" are two
 * distinct, separately named things rather than fields interleaved in
 * one flat model.
 */
export interface FrameMeasurements {
  backgroundLevel?: number | null;
  backgroundLevelMethod?: number | null;
  saturatedPixelFraction?: number | null;
  saturatedPixelFractionLimitAdu?: number | null;
  measuredFwhmPx?: number | null;
  registrationFwhmXPx?: number | null;
  registrationWeightedFwhmPx?: number | null;
  registrationRoundness?: number | null;
  registrationQuality?: number | null;
  registrationBackgroundLevel?: number | null;
  registrationRotationDeg?: number | null;
  registrationStarCount?: number | null;
  registrationDxPx?: number | null;
  registrationDyPx?: number | null;
}

/**
 * A single raw photograph and its settings (like gain and exposure).
 */
export interface FrameRecord {
  path: string;
  filter?: FilterType;
  role?: string;
  gain?: number | null;
  offset?: number;
  exposureS?: number;
  timestamp?: number | null;
  camera?: string;
  telescope?: string;
  date?: string;
  pierSide?: string | null;
  airmass?: number | null;
  altitudeDeg?: number | null;
  azimuthDeg?: number | null;
  pixelScaleArcsec?: number | null;
  focalLengthMm?: number | null;
  configurationId?: string | null;
  binning?: number | null;
  sensorTemperatureC?: number | null;
  focuserPosition?: number | null;
  focuserTemperatureC?: number | null;
  fileSize?: number | null;
  fileModifiedNs?: number | null;
  headerFieldsVersion?: number | null;
  qualityMeasuredFileSize?: number | null;
  qualityMeasuredFileModifiedNs?: number | null;
  qualityMeasuredMetricSet?: string | null;
  measurements?: FrameMeasurements;
}

/**
 * Represents the current status and telemetry of the telescope.
 *
 * Uses aliases to provide camelCase names for the frontend.
 */
export interface TelescopeStatus {
  ra: string;
  dec: string;
  altitude: string;
  azimuth: string;
  temperature: string;
  humidity: string;
  trackingStatus: string;
  connectionStatus?: string;
  focuserPosition?: number;
  filter?: string;
  guidingHistory?: any;
  cameraTemperature?: string;
  cameraStatus?: string;
  targetName?: string | null;
  pierSide?: string | null;
  parked?: boolean | null;
  trackMode?: string | null;
  /** Flexible index to accommodate additional data from the backend. */
  [key: string]: any;
}

/**
 * The camera and optic of a target's current stack.
 *
 * ``label`` is the stack's configuration key, such as
 * ``ZWO ASI 533MM Pro@405mm``.
 */
export interface StackConfigurationRef {
  camera?: string;
  focalLengthMm?: number | null;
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
 */
export interface ListedStack {
  configurationKey: string;
  configurationId?: string | null;
  camera?: string;
  focalLengthMm?: number | null;
  filter?: string;
  framesStacked?: number;
  stackedImage: string;
  isSpectrum?: boolean;
  createdAt?: string | null;
  isDefaultConfiguration?: boolean;
}

/**
 * The quality summaries of the runs made on one stack.
 *
 * Each is `None` until a run of that kind has been made on the stack.
 */
export interface StackQualitySummaries {
  stacking?: StackQualitySummary | null;
  astrometry?: AstrometryQualitySummary | null;
  spectroscopy?: SpectroscopyQualitySummary | null;
  photometry?: PhotometryQualitySummary | null;
}

/**
 * The final stacked image for a specific telescope/camera setup.
 *
 * If a target was shot with two different telescopes, it will produce
 * two different stacked images. This structure tracks one of them.
 */
export interface StackConfigurationResult {
  configurationKey: string;
  configurationId?: string | null;
  camera?: string;
  focalLengthMm?: number | null;
  framesStacked?: number;
  filter?: string;
  stackedImage?: string;
  quality?: StackQualitySummaries;
}

/**
 * One asteroid-detection run's candidates and quality assessment.
 */
export interface AsteroidDetectionResult {
  candidates?: AsteroidDetectionCandidate[];
  qualitySummary?: AsteroidDetectionQualitySummary | null;
}

/**
 * The main record for an astronomical target (like a galaxy or nebula).
 *
 * This class only stores data. If stacking images or analyzing
 * the target, use the tools in the `TargetCatalog`.
 */
export interface TargetObject {
  id?: string;
  commonName?: string;
  imageType?: ImageType;
  ra?: string;
  dec?: string;
  positionUnverified?: boolean;
  simbadObjectType?: string | null;
  majorAxisArcmin?: number | null;
  fieldOfView?: string;
  mainCamera?: string;
  mainScope?: string;
  stacks?: StackConfigurationResult[];
  asteroidDetection?: AsteroidDetectionResult;
  exposureS?: number;
  frames?: FrameRecord[];
  /** The kind of sky object this is, read from the target's id. */
  objectType?: TargetObjectType;
  /** Flexible index to accommodate additional data from the backend. */
  [key: string]: any;
}

/**
 * A single image file ready to be shown in a UI list.
 */
export interface FileItem {
  path: string;
  name: string;
  camera?: string;
  gain?: number | null;
  exposureS?: number;
  filter?: string;
  date?: string;
  focalLengthMm?: number | null;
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
  exposureS?: number;
  filter?: string;
  date?: string;
  focalLengthMm?: number | null;
}

/**
 * All the files and summary statistics that belong to a single target.
 *
 * ``target:get_files`` returns this. ``stacks`` lists every stack of the
 * target, newest first.
 */
export interface TargetFileList {
  files?: ListedFile[];
  totalExposure?: number;
  exposureCounts?: Record<string, number>;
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
}

/**
 * A count of how many images share the same filter and exposure time.
 */
export interface GroupedFrameStat {
  filter: string;
  gain: number | null;
  exposureS: number;
  count: number;
  darks?: string | null;
  camera?: string | null;
  focalLengthMm?: number | null;
  offset?: number | null;
  binning?: string | null;
  darkMatch?: CalibrationGroupMatch | null;
  flatMatch?: CalibrationGroupMatch | null;
  biasMatch?: CalibrationGroupMatch | null;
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
 */
export interface Spectrum {
  id?: string;
  name?: string;
  aliases?: string[];
  ra?: any;
  dec?: any;
  flux?: any;
  magnitude?: any;
  bMinusV?: any;
  spectralType?: string;
  photometry?: PhotometryResult | null;
  starData?: any;
  radiusPx?: number | null;
  spectroscopy?: SpectroscopyResult | null;
  stellarSpectralType?: string;
  targetIds?: string[];
  sessionMatches?: StellarSessionMatch[];
  isCatalogIdentified?: boolean;
  simbadObjectTypes?: string;
  gaiaVariableFlag?: string;
  gaiaDr3SourceId?: number | null;
  vsxVariabilityType?: string;
  vsxBrightMagnitude?: number | null;
  vsxFaintMagnitude?: number | null;
  vsxAmplitudeMag?: number | null;
  vsxPeriodDays?: number | null;
  vsxMagnitudeBand?: string;
  vsxRangeChecked?: boolean;
  catalogMatchQuality?: CatalogMatchQuality | null;
  sky?: SkyCoordJson | null;
  sky_err?: QuantityJson | null;
  sky_job_id?: string;
  catalog?: CatalogValues | null;
  light_curve?: TableJson | null;
  variability?: Variability[];
  spectra?: StellarSpectrum[];
  /** How much this star's brightness jumps around, on a display scale. */
  variabilityScore?: number | null;
  /** Check if this star's light spectrum has been measured. */
  hasSpectra?: boolean;
  /** Check if the star's magnitude is a real catalog magnitude. */
  hasCatalogMagnitude?: boolean;
  /** Check if the light curve has enough points for the cycle search. */
  canRunPeriodSearch?: boolean;
  /** Check if the light curve has enough points for the dip search. */
  canRunTransitSearch?: boolean;
  /** Check if this star's brightness has been tracked over time. */
  hasPhotometry?: boolean;
  /** The star's spectrum, formatted so it's easy to draw on a graph. */
  plotData?: Record<string, number[]>;
  /** Flexible index to accommodate additional data from the backend. */
  [key: string]: any;
}

/**
 * Tracks when a star was detected during a specific observing session.
 *
 * If a star is observed on 5 different nights, it will have 5 of
 * these records combined into its final light curve.
 */
export interface StellarSessionMatch {
  sessionId: string;
  angularSeparationArcsec: number;
}

/**
 * How confidently one star was matched to a catalog entry.
 *
 * `None` fields mean there was no catalog match to judge at all -- a
 * star that only got a position-based ``FIELD_J...`` id was never
 * compared against SIMBAD or Gaia in the first place.
 */
export interface CatalogMatchQuality {
  matchedVia?: string | null;
  separationArcsec?: number | null;
  isAmbiguous?: boolean;
  generatedByJobId?: string | null;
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
  spectralType?: string;
  isCatalogIdentified?: boolean;
  referenceWidth?: number | null;
  referenceHeight?: number | null;
  radiusPx?: number | null;
}

/**
 * How many stars belong to one target, and what data they have.
 */
export interface TargetStarCount {
  targetId?: string;
  starCount?: number;
  hasSpectra?: boolean;
  hasPhotometry?: boolean;
}

/**
 * A star's own extracted spectrum, and what it suggests about the star.
 *
 * Bundles spectroscopy's results the same way `PhotometryResult` bundles
 * photometry's: the processed measurement itself alongside what was
 * derived from it, in one place on `StellarObject`, instead of as
 * several same-topic fields scattered directly on the star.
 */
export interface SpectroscopyResult {
  wavelengthsAngstrom?: number[];
  intensities?: number[];
  intensityErrors?: number[] | null;
  quantumEfficiencyCorrectedIntensities?: number[] | null;
  responseCorrectedIntensities?: number[] | null;
  responseCorrectedIntensityErrors?: number[] | null;
  intensityNoiseModel?: SpectralNoiseModelRecord | null;
  selfDeterminedSpectralType?: string;
  selfDeterminedSpectralTypeRms?: number | null;
  selfDeterminedSpectralTypeNote?: string;
  selfDeterminedSpectralTypeCandidates?: Record<string, any>[];
  probableSpectralFeatures?: Record<string, any>[];
  emissionLines?: Record<string, any>[];
  detectionLabelLimits?: DetectionLabelLimits | null;
  isEmissionLineSource?: boolean;
  starPositionPx?: number[] | null;
  requestedWavelengthRangeAngstrom?: number[] | null;
  validFraction?: number | null;
  rectangle?: any | null;
  detectedAngle?: number | null;
  dispersionAngle?: number | null;
  trailCenterlinePx?: number[] | null;
  trailWidthPx?: number[] | null;
  secondOrderBlueToRedRatio?: number[] | null;
  resolutionElementAngstrom?: number | null;
  measuredLineSpread?: MeasuredLineSpread | null;
  extractionRadius?: number | null;
  neighborWingFraction?: number[] | null;
  neighborWingStatus?: string | null;
  neighborShareEstimate?: number | null;
  neighborOverlapCount?: number;
  possibleNeighborContamination?: Record<string, number | null>[] | null;
  countsPerSecondFactor?: number | null;
  catalogComparison?: CatalogComparison | null;
  inputQuality?: InputQualityAssessment | null;
  stageQuality?: StageQualityCheckpoint[];
  wavelengthZeroPoint?: WavelengthZeroPointRecord | null;
  reddening?: ReddeningRecord | null;
  lineIndexClassification?: LineIndexClassification | null;
  extractionDiagnostics?: SpectralExtractionDiagnostics | null;
  extinctionCorrection?: ExtinctionCorrectionRecord | null;
  differentialRefraction?: DifferentialRefractionRecord | null;
  gaiaXpComparison?: GaiaXpComparison | null;
  generatedByJobId?: string | null;
  /** Measure how much closer the best reference is than the runner-up. */
  rmsGapToSecondBest?: number | null;
  /** Measure how much closer the best reference is than the next class. */
  rmsGapToNextClass?: number | null;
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
  skyModeCounts?: Record<string, number>;
  dominantSkyMode?: string | null;
  contaminatedSkyFraction?: number;
  apertureHalfWidthMedianPx?: number | null;
  apertureHalfWidthSpreadPx?: number | null;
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
  isComputed: boolean;
  isApplied: boolean;
  reason?: string | null;
  midExposureUtc?: string | null;
  altitudeDeg?: number | null;
  parallacticAngleDeg?: number | null;
  dispersionPositionAngleDeg?: number | null;
  parallacticToDispersionAngleDeg?: number | null;
  pixelScaleArcsec?: number | null;
  effectiveWavelengthAngstrom?: number | null;
  pressureHpa?: number | null;
  temperatureC?: number | null;
  relativeHumidityPct?: number | null;
  atmosphereSource?: string | null;
  alongDispersionArcsecAt4200?: number | null;
  alongDispersionArcsecAt8000?: number | null;
  alongDispersionAngstromAt4200?: number | null;
  alongDispersionAngstromAt8000?: number | null;
  acrossDispersionArcsecAt4200?: number | null;
  acrossDispersionArcsecAt8000?: number | null;
  alongDispersionSpanAngstrom?: number | null;
  acrossDispersionSpanPx?: number | null;
}

/**
 * The blur of one spectrum, measured in wavelength bands.
 *
 * Every list has one entry per band, in order of increasing wavelength.
 * A band that had too few working trail-width fits is left out of all the
 * lists, so the lists always have the same length.
 */
export interface MeasuredLineSpread {
  wavelengthAngstrom?: number[];
  fwhmAngstrom?: number[];
  fwhmPx?: number[];
  scatterPx?: number[];
  sampleCount?: number[];
}

/**
 * The camera numbers behind a spectrum's per-sample errors.
 *
 * Mirrors `PixelNoiseModel` in the spectroscopy pipeline. The error of each
 * sample comes from the photon noise of its pixels (which needs the camera's
 * gain), the read noise, and the error of the sky level. When a number is
 * not known for the camera, the pipeline assumes one and says so here.
 */
export interface SpectralNoiseModelRecord {
  gainEPerAdu: number;
  readNoiseE: number;
  gainIsAssumed: boolean;
  readNoiseIsAssumed: boolean;
  aduPerStoredUnit?: number;
  framesAveraged?: number;
  framesAreAssumed?: boolean;
  rejectionMapUsed?: boolean;
}

/**
 * The reddening correction applied before a spectrum was classified.
 *
 * Dust between us and a star dims blue light more than red light and tilts
 * the spectrum toward the red. The colour excess E(B-V) measures how much,
 * in magnitudes. When a catalog gives E(B-V) for a star, the pipeline
 * removes the tilt (see `interstellar_extinction`) and classifies both the
 * observed and the dereddened spectrum. This record keeps both results.
 */
export interface ReddeningRecord {
  ebv: number;
  ebvSource: string;
  gaiaSourceId?: string;
  observedBestType?: string;
  dereddenedBestType?: string;
  typeShiftSteps?: number | null;
}

/**
 * A spectral type estimated from line strengths alone.
 *
 * Each index is the depth of one spectral line or band below the continuum
 * next to it, as a fraction of that continuum (0.1 means 10% dimmer). The
 * same indices are measured on every bundled reference spectrum after
 * blurring it to the instrument's resolution. The best type is the
 * reference whose indices are closest to the star's. It is a cross-check on
 * the template classifier, not a replacement for it.
 */
export interface LineIndexClassification {
  bestType: string;
  distance: number;
  indices?: Record<string, number>;
  templateFitType?: string;
  stepsFromTemplateFit?: number | null;
}

/**
 * How one wavelength band of a spectrum compares with the XP spectrum.
 *
 * Both spectra are scaled to match at 5400-5600 Angstroms first, so the
 * numbers show the change of shape across the spectrum, not its brightness.
 */
export interface GaiaXpBandResidual {
  startAngstrom: number;
  endAngstrom: number;
  medianRatio?: number | null;
  rmsFraction?: number | null;
  sampleCount?: number;
}

/**
 * The result of checking one spectrum against its Gaia XP spectrum.
 *
 * ``status`` is ``"compared"`` when the check ran, and ``"not_checked"``
 * when it could not (no Gaia id, no XP spectrum, no response-corrected
 * spectrum). A not-checked record keeps its reason and has no numbers.
 */
export interface GaiaXpComparison {
  status: any;
  notCheckedReason?: string;
  gaiaSourceId?: number | null;
  sampleCount?: number;
  residualRmsFraction?: number | null;
  slopePctPer1000Angstrom?: number | null;
  slopeErrorPctPer1000Angstrom?: number | null;
  wavelengthShiftAngstrom?: number | null;
  wavelengthShiftCorrelation?: number | null;
  bands?: GaiaXpBandResidual[];
  normalizationWindowAngstrom?: number[];
  observedNormalization?: number | null;
  xpNormalization?: number | null;
  xpWasBlurred?: boolean;
  observedWasBlurred?: boolean;
  usedObservedErrors?: boolean;
}

/**
 * The run's comparison with XP in one wavelength band, over all stars.
 *
 * The median ratio of observed to XP is the measured residual instrument
 * response in this band: dividing the response-corrected spectra by it would
 * make them agree with Gaia.
 */
export interface GaiaXpBandSummary {
  startAngstrom: number;
  endAngstrom: number;
  medianRatio?: number | null;
  scatter?: number | null;
  starCount?: number;
}

/**
 * How a run's spectra compare with Gaia XP, summed over its stars.
 *
 * Each star counts once, however many spectra (frames) it has: its numbers
 * are the median over its own spectra.
 */
export interface GaiaXpRunSummary {
  comparedStarCount?: number;
  bands?: GaiaXpBandSummary[];
  medianSlopePctPer1000Angstrom?: number | null;
  medianAbsoluteSlopePctPer1000Angstrom?: number | null;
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
  isApplied: boolean;
  targetAirmass?: number | null;
  referenceAirmass?: number | null;
  curveName: string;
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
  detectedPValue: number;
  possiblePValue: number;
  inconclusivePValue: number;
  inconclusiveMinimumDepth: number;
  minimumReportedDepth: number;
  maximumDepthUncertaintyForLabel: number;
  registerEntry: string;
}

/**
 * The limits behind every emission-line label in one spectrum.
 *
 * Each line entry carries a label (detected, unclear, not seen, not
 * covered) and its significance. The limits are the same for every line in
 * the spectrum, so they are stored here once.
 */
export interface EmissionLineLimits {
  detectedSignificance: number;
  unclearSignificance: number;
  minimumCoveredFraction: number;
  minimumDetectedForEmissionSource: number;
  registerEntry: string;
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
  absorptionFeatures: AbsorptionFeatureLimits;
  emissionLines: EmissionLineLimits;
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
  spectralTypeNote?: string;
  isLuminosityClassUncertain?: boolean;
  luminosityClassNote?: string;
  closestGiantType?: string | null;
  closestGiantRms?: number | null;
  bMinusVDifferenceMag?: number | null;
  colourNote?: string;
}

/**
 * How good the raw data behind a spectrum was, before anything was found.
 *
 * Answers "was this spectrum even worth analyzing?" using only signals
 * that come from the extraction itself -- the instrument's resolution,
 * how much of the frame was saturated, how much of the requested
 * spectrum actually landed on the image, and how far the signal stood
 * out from noise. None of this depends on what the classifier or the
 * feature tests concluded.
 */
export interface InputQualityAssessment {
  resolutionElementAngstrom: number;
  isResolutionMeasured: boolean;
  zeroOrderSaturatedPixelFraction?: number | null;
  validFraction?: number | null;
  signalToNoise?: number | null;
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
  coefficientOfVariation: number;
  adaptiveCutoff: number;
  marginInMadUnits: number;
}

/**
 * One measured number at a quality checkpoint, with its limit and verdict.
 *
 * Every checkpoint reports its numbers in this one shape. A reader can
 * compare a metric with its limit without knowing which stage made it. Build
 * one with `metric`, which fills in `passed`.
 */
export interface StageQualityMetric {
  name: string;
  value?: number | null;
  unit?: string;
  limit?: number | null;
  passed?: boolean | null;
  note?: string;
}

/**
 * All the quality numbers measured at one point of the pipeline.
 *
 * A spectrum passes four checkpoints, in order: ``raw_frame``,
 * ``pre_processing``, ``processing`` and ``post_processing``. The
 * checkpoints let a reader see where in the pipeline quality was lost.
 */
export interface StageQualityCheckpoint {
  stage: any;
  metrics?: StageQualityMetric[];
  flags?: string[];
}

/**
 * How one checkpoint went across all the spectra of a run.
 *
 * Built from every spectrum's `StageQualityCheckpoint` for the same stage.
 * It tells a reader how many spectra had a problem at this stage and what a
 * typical spectrum measured.
 */
export interface StageQualityRollup {
  stage: any;
  spectrumCount?: number;
  failedSpectrumCount?: number;
  metricMedians?: Record<string, number>;
}

/**
 * One absorption line used to measure a spectrum's zero-point offset.
 *
 * The pipeline looks for the dip a known line makes and compares where it
 * found the dip with the line's known (rest) wavelength.
 */
export interface WavelengthZeroPointLine {
  name: string;
  restWavelengthAngstrom: number;
  measuredWavelengthAngstrom: number;
  offsetAngstrom: number;
  uncertaintyAngstrom: number;
  depth: number;
  significance: number;
}

/**
 * Two checks of one single line against the spectrum's zero point.
 *
 * Both are measurements, recorded for the later validation. Neither one
 * changes the spectrum.
 */
export interface WavelengthZeroPointLineCheck {
  name: string;
  restWavelengthAngstrom: number;
  offsetAngstrom: number;
  offsetAngstromErr: number;
  leftOutOffsetAngstrom?: number | null;
  leftOutResidualAngstrom?: number | null;
  scaleResidualAngstrom?: number | null;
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
  offsetAngstrom?: number | null;
  uncertaintyAngstrom?: number | null;
  lineCount?: number;
  chiSquare?: number | null;
  agreementPValue?: number | null;
  isApplied?: boolean;
  zeroOrderSaturatedPixelFraction?: number | null;
  isZeroOrderSaturated?: boolean | null;
  lines?: WavelengthZeroPointLine[];
  reason?: string | null;
  method?: string | null;
  independentLineCount?: number;
  templateOffsetAngstrom?: number | null;
  templateOffsetAngstromErr?: number | null;
  templateCurvatureAngstromErr?: number | null;
  templateSystematicAngstromErr?: number | null;
  templateMismatchAngstromErr?: number | null;
  templateReducedChiSquare?: number | null;
  templateChiSquareDrop?: number | null;
  templateExplainedSignalFraction?: number | null;
  templateIsWellMeasured?: boolean;
  templateNuisanceName?: string | null;
  lineOffsetAngstrom?: number | null;
  lineOffsetAngstromErr?: number | null;
  linesAreSufficient?: boolean;
  templateMinusLineOffsetAngstrom?: number | null;
  methodsAgree?: boolean | null;
  lineChecks?: WavelengthZeroPointLineCheck[];
  leftOutScatterAngstrom?: number | null;
  scaleSlope?: number | null;
  scaleSlopeErr?: number | null;
}

/**
 * How well the wavelength scale held across the spectra of a run.
 *
 * Built from the pre-processing checkpoint of each spectrum. The scatter
 * numbers use only spectra whose offset was reliable enough to apply, less
 * any that sit far from the rest.
 */
export interface WavelengthScaleSummary {
  spectrumCount: number;
  appliedCount: number;
  rmsBeforeCorrectionAngstrom: number;
  rmsAfterCorrectionAngstrom: number;
  offsetSaturationCorrelation?: number | null;
  correlationSpectrumCount?: number;
  measuredCount?: number;
  consistencyPValue?: number | null;
  unappliedNames?: string[];
  clippedNames?: string[];
}

/**
 * The result of searching a star's brightness for repeating cycles.
 *
 * A "periodogram" tests many possible repeat lengths (periods) against
 * a star's brightness history and reports which one fits best -- the
 * way you might try different guesses for a song's beat until one
 * lines up.
 */
export interface PeriodogramResult {
  bestPeriodDays?: number;
  power?: number;
  falseAlarmProbability?: number;
  verdict?: string;
  note?: string;
  cyclesObserved?: number | null;
  searchedMinPeriodDays?: number | null;
  searchedMaxPeriodDays?: number | null;
  shuffleCount?: number | null;
  nullBlockLength?: number | null;
  familyWiseFalseAlarmProbability?: number | null;
  searchesInFamily?: number | null;
  uncorrectedVerdict?: string;
  verdictChecks?: GateResult[];
  unconfirmed?: boolean;
}

/**
 * Data for a brief, repeating dip in a star's brightness.
 *
 * This "transit" pattern is how astronomers find planets around other
 * stars, but the same box-shaped dip also shows up when the "star" is
 * actually two stars and one passes in front of the other (an
 * eclipsing binary) -- the detection math (see
 * `VariabilityAnalyzer.run_bls_transit_search`) doesn't know which
 * caused it, so this model doesn't assume either.
 */
export interface TransitCandidate {
  periodDays?: number;
  transitDepthMag?: number;
  transitDurationHours?: number;
  epochT0?: number;
  transitSnr?: number;
  transitConfidence?: number;
  falseAlarmProbability?: number;
  transitCount?: number;
  pointsInTransit?: number;
  verdict?: string;
  note?: string;
  searchedMinPeriodDays?: number | null;
  searchedMaxPeriodDays?: number | null;
  shuffleCount?: number | null;
  nullBlockLength?: number | null;
  familyWiseFalseAlarmProbability?: number | null;
  searchesInFamily?: number | null;
  uncorrectedVerdict?: string;
  verdictChecks?: GateResult[];
  unconfirmed?: boolean;
}

/**
 * What one observing session contributed to a merged light curve.
 *
 * A star seen on several nights has one merged light curve. Each night
 * is normalized against its own group of comparison stars, so the
 * levels of the nights are only comparable if those groups behave
 * alike. This record keeps what a reader needs to judge that: which
 * session, how many comparison stars it used, how bright their
 * typical member was, and where the star's own normalized level sat.
 */
export interface SessionPhotometrySummary {
  sessionId: string;
  pointCount?: number;
  medianNormalizedFlux?: number | null;
  normalizedFluxScatter?: number | null;
  comparisonStarCount?: number | null;
  ensembleMedianFlux?: number | null;
  comparisonStarIds?: string[];
  comparisonScatterMag?: number | null;
  comparisonRejectedCount?: number | null;
  tieStatus?: string | null;
  tieFactor?: number | null;
  tieUncertainty?: number | null;
}

/**
 * A record of how a star's brightness changes over time: a light curve.
 */
export interface PhotometryResult {
  timestamps?: string[];
  fluxes?: number[];
  fluxesNormalized?: number[];
  fluxesDetrended?: number[];
  airmasses?: number[];
  magnitudes?: number[];
  isSaturated?: boolean[];
  saturatedPointsRemoved?: number;
  lightCurveWithheldReason?: string | null;
  notJudgedReason?: string | null;
  fluxErrors?: number[];
  fluxesNormalizedErrors?: number[];
  fluxesDetrendedErrors?: number[];
  errorsAssumeUnitGain?: boolean | null;
  errorsAssumeZeroReadNoise?: boolean | null;
  timeBjdTdb?: number[];
  timeBasis?: string | null;
  nearestNeighborDistancePx?: number | null;
  nearestNeighborFluxRatio?: number | null;
  maskedSkyFraction?: number | null;
  crowded?: boolean | null;
  periodogram?: PeriodogramResult | null;
  transitCandidate?: TransitCandidate | null;
  meanFlux?: number | null;
  coefficientOfVariation?: number | null;
  inputQuality?: InputQualityAssessment | null;
  outputQuality?: OutputQualityAssessment | null;
  generatedByJobId?: string | null;
  sessionSummaries?: SessionPhotometrySummary[];
  betweenSessionAmplitudeMag?: number | null;
  betweenSessionSignificance?: number | null;
  instrumentalMag?: number | null;
  rmsMag?: number | null;
  excessScatter?: number | null;
  reducedChiSquare?: number | null;
  stetsonJ?: number | null;
  variabilityScore?: number | null;
  falseAlarmProbability?: number | null;
  falseDiscoveryQValue?: number | null;
}

/**
 * Progress of copying new frames of a target to this computer.
 */
export interface FrameCopyPulse {
  active?: boolean;
  targetId?: string | null;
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
 * The stacker's own words for a set-aside frame, or why a flagged
 * frame is flagged (its elongation, the warning level and the set-aside
 * threshold); empty otherwise.
 * date : `str`
 * When the frame was taken, as ``YYYY-MM-DD HH:MM:SS`` (set-aside
 * frames only).
 * camera : `str`
 * The camera name from the frame's header (set-aside frames only).
 * filter : `str`
 * The filter name from the frame's header (set-aside frames only).
 * exposure_s : `float` or `None`
 * The exposure in seconds, for a set-aside frame; `None` otherwise.
 * elongation : `float` or `None`
 * For a flagged frame, the elongation of its stars (long axis over
 * short axis); `None` otherwise.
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
  exposureS?: number | null;
  elongation?: number | null;
  originalPath?: string | null;
  restorable?: boolean;
  restoreNote?: string;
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
  stackedAt?: number | null;
}

/**
 * Lightweight snapshot of current telescope state for polling.
 */
export interface TelescopePulse {
  ra?: string;
  dec?: string;
  altitude?: string;
  azimuth?: string;
  trackingStatus?: string;
  connectionStatus?: string;
  temperature?: string;
  humidity?: string;
  filter?: string;
  focuserPosition?: number;
  guidingHistory?: Record<string, any>[];
  alignmentAttempts?: any[];
  alignmentTargets?: AlignmentTargetSession[];
  alignmentActive?: boolean;
  polarAlignment?: Record<string, any> | null;
  cameraTemperature?: string | null;
  cameraStatus?: string | null;
  targetName?: string | null;
  frameCopy?: FrameCopyPulse | null;
}

/**
 * Lightweight snapshot of a single background processing job.
 */
export interface ProcessingJobPulse {
  target_id: string;
  job_id: string;
  status: string;
}

/**
 * Aggregated lightweight system status for frequent polling.
 */
export interface SystemPulse {
  telescope: TelescopePulse;
  processing?: ProcessingJobPulse[];
}

/**
 * Represents a single telemetry point from a guiding run.
 */
export interface GuidingSample {
  time: number;
  dra: number;
  ddec: number;
  pulseRa: number;
  pulseDec: number;
  snr?: number | null;
  rmsRa?: number | null;
  rmsDec?: number | null;
  starMass?: number | null;
}

/**
 * Represents the result of a plate-solving alignment attempt.
 */
export interface AlignmentAttempt {
  status: string;
  deltaRaArcsec?: number | null;
  deltaDecArcsec?: number | null;
  ra?: number | null;
  dec?: number | null;
  pointingErrorArcsec?: number | null;
  timestamp?: number | null;
  targetName?: string | null;
  sessionId?: string | null;
}

/**
 * Status and measurement metrics from Polar Alignment Assistant (PAA).
 */
export interface PolarAlignmentStatus {
  status?: string;
  totalErrorArcsec?: number | null;
  altErrorArcsec?: number | null;
  azErrorArcsec?: number | null;
  poleRa?: number | null;
  poleDec?: number | null;
  paaPoints?: Record<string, any>[];
  timestamp?: number | null;
}

/**
 * Summary of a past observing session's alignment and polar telemetry.
 */
export interface AlignmentSessionSummary {
  sessionId: string;
  sessionDate: string;
  syncCount?: number;
  targetCount?: number | null;
  startTime?: number | null;
  endTime?: number | null;
  avgErrorArcsec?: number | null;
  polarErrorArcsec?: number | null;
  polarAltErrorArcsec?: number | null;
  polarAzErrorArcsec?: number | null;
  /** Average right ascension of the night's solves, wrapped at 0/360 degrees. */
  meanRaDeg?: number | null;
  /** Average declination of the night's solves. */
  meanDecDeg?: number | null;
  /** Tracking jitter over the night's targets, weighted by their solve counts. */
  rmsJitterArcsec?: number | null;
}

/**
 * One plate solve in a target's run, timed from the run's first solve.
 */
export interface AlignmentTrackPoint {
  elapsedS: number;
  deltaRaArcsec: number;
  deltaDecArcsec: number;
  totalErrorArcsec: number;
  timestamp: number;
}

/**
 * The plate solves on one target, with their tracking statistics.
 *
 * Solves are grouped by target name, or, without a name, by being within
 * half a degree of each other. A group can hold several runs: a gap of
 * more than two hours starts a new run.
 *
 * Jitter is the root-mean-square (RMS) scatter of the solves around the
 * run's own average offset, so a deliberate framing offset is not counted
 * as tracking error. Drift is the slope of a straight-line fit of the
 * offsets against time.
 *
 * `review.alignment.query` builds these from a list of
 * `AlignmentAttempt` records.
 */
export interface AlignmentTargetSession {
  id: string;
  targetName: string;
  /** Average right ascension, wrapped at 0/360 degrees. */
  meanRaDeg: number;
  meanDecDeg: number;
  frameCount: number;
  /** Pointing error of the first solve, after the slew. */
  initialErrorArcsec: number;
  rmsRaArcsec: number;
  rmsDecArcsec: number;
  /** Tracking jitter: RMS scatter around each run's mean offset. */
  rmsTotalArcsec: number;
  driftRaArcsecPerMin: number;
  driftDecArcsecPerMin: number;
  startTime?: number | null;
  endTime?: number | null;
  /** Time spent tracking, summed over runs (gaps excluded). */
  elapsedS: number;
  timeSeries?: AlignmentTrackPoint[];
  attempts?: AlignmentAttempt[];
}

/**
 * Decomposed geometric mount pointing model terms from plate solves.
 */
export interface MountPointingModel {
  sampleCount: number;
  rawRmsArcsec: number;
  residualRmsArcsec: number;
  improvementPct?: number;
  ihArcsec?: number;
  idArcsec?: number;
  meArcsec?: number;
  maArcsec?: number;
  chArcsec?: number;
  tfArcsec?: number;
  totalPolarErrorArcsec?: number;
  confidence?: string;
  message?: string;
}

/**
 * How risky each part of the sky is for the mount's tracking.
 *
 * A grid of scores from 0 (safe) to 1 (likely to trail) over hour angle
 * (HA, west of the meridian positive) and declination. It is fixed to the
 * mount, so it holds all night. Scores combine a geometric prior (west of
 * the meridian, near the pole, low altitude) with the tracking jitter
 * measured on earlier targets near each point (see
 * `wayfindinglib.analytics.tracking_risk`).
 *
 * Attributes
 * ----------
 * latitude_deg : `float`
 * Observer latitude the altitudes were worked out for.
 * ha_deg : `list` [`float`]
 * Grid hour angles, -180 to 180 degrees, evenly spaced.
 * dec_deg : `list` [`float`]
 * Grid declinations, -90 to 90 degrees, evenly spaced.
 * scores : `list` [`list` [`float`]]
 * ``scores[i][j]`` is the score at ``dec_deg[i]`` and ``ha_deg[j]``.
 * caution_score : `float`
 * Scores from here up are a caution.
 * high_score : `float`
 * Scores from here up are a high risk.
 * ideal_rms_arcsec : `float`
 * Jitter up to this keeps stars round (0.75 pixel).
 * trailing_rms_arcsec : `float`
 * Jitter above this trails stars (1.25 pixels).
 * plate_scale_arcsec_per_px : `float` or `None`
 * The camera plate scale the jitter limits came from, if known.
 * measured_target_count : `int`
 * Earlier targets whose measured jitter shaped the scores.
 * solve_count : `int`
 * Plate solves those targets were measured from.
 */
export interface TrackingRiskMap {
  latitudeDeg: number;
  haDeg: number[];
  decDeg: number[];
  scores: number[][];
  cautionScore: number;
  highScore: number;
  idealRmsArcsec: number;
  trailingRmsArcsec: number;
  plateScaleArcsecPerPx?: number | null;
  measuredTargetCount?: number;
  solveCount?: number;
}

/**
 * Every limit for the equipment in use now.
 *
 * Attributes
 * ----------
 * equipment_fingerprint : `str`
 * Identifies the equipment the limits were worked out for (see
 * `build_equipment_fingerprint`).
 * blur_tolerance_fraction : `float`
 * The one policy choice behind the physical-budget limits: the most
 * that guiding error and trailing may widen a star image, as a
 * fraction of its width.
 * thresholds : `dict` [`str`, `QualityLimit`]
 * Every limit, by name. A limit whose value is `None` could not be
 * worked out; its derivation says why.
 * limit_inputs : `dict` [`str`, `dict` [`str`, `float` or `str` or `None`]]
 * For each limit, by name, the numbers it was worked out from, so
 * anyone can redo it. `QualityLimit` has no place for them.
 * tracking_risk : `TrackingRiskMap` or `None`
 * How risky each part of the sky is for tracking with this
 * equipment. Filled in by `review.performance.get_envelope`;
 * `None` in the envelopes the night analyses use internally.
 */
export interface PerformanceEnvelope {
  equipmentFingerprint: string;
  blurToleranceFraction: number;
  thresholds?: Record<string, QualityLimit>;
  limitInputs?: Record<string, Record<string, number | string | null>>;
  trackingRisk?: TrackingRiskMap | null;
}

/**
 * A dominant harmonic frequency identified in guiding telemetry.
 */
export interface GuidingSpectrumPeak {
  periodS: number;
  amplitudeArcsec: number;
  power: number;
  probableSource?: string;
}

/**
 * Periodic error, worm harmonic spectrum, and backlash diagnostics.
 *
 * `id`/`telescope_id`/`schema_version` support this model's other use
 * (`Wayfinding_Library_Architecture.md` Section 6.7): as standing,
 * cross-night mount-mechanical Foundation state persisted via
 * `DiskButler`, refit cumulatively each time `guiding_log_ingestion.py`
 * processes a new guide log, the same status as
 * `GuiderCalibration`/`FocusModel` (`Wayfinding_Library_Architecture.md`
 * Section 3.2). All
 * three default so existing ad hoc, non-persisted analysis results
 * (e.g. `GuidingService.analyze_guiding_spectrum`'s live RPC response)
 * are unaffected.
 */
export interface GuidingSpectrumAnalysis {
  id?: string;
  telescopeId?: string;
  schemaVersion?: number;
  sampleCount: number;
  durationS: number;
  periodicErrorPeakToPeakArcsec?: number;
  dominantPeriodS?: number | null;
  decBacklashEstimateMs?: number | null;
  peaks?: GuidingSpectrumPeak[];
  psdCurve?: Record<string, number>[];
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
  targetId?: string | null;
  jobId?: string | null;
  expectedOutput?: string | null;
  logFile?: string | null;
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
  targetId: string;
  jobType: string;
  status: string;
  progressCurrent?: number;
  progressTotal?: number;
  message?: string | null;
  logFilePath?: string | null;
  createdAt?: string | null;
  updatedAt?: string | null;
  completedAt?: string | null;
  inputMetrics?: Record<string, any> | null;
  outputMetrics?: Record<string, any> | null;
  ownerPid?: number | null;
  ownerStartedAt?: string | null;
}

/**
 * A summary of what happened when a processing job was run.
 */
export interface AnalysisResult {
  status: string;
  targetId: string;
  jobId?: string | null;
  totalImages?: number;
  analysisMode: string;
  starsProcessed?: number;
  spectraExtracted?: number;
  starsFound?: number;
  framesProcessed?: number;
  rejectedCount?: number;
  rejectedFiles?: string[];
  variableCandidates?: VariableCandidate[];
  error?: string | null;
  message?: string | null;
}

/**
 * A star that might be changing brightness over time.
 */
export interface VariableCandidate {
  id: string;
  meanFlux: number;
  coefficientOfVariation: number;
  ra: number;
  dec: number;
  knownVariability?: string;
  knownVariabilityNote?: string;
  excessScatter?: number | null;
  reducedChiSquare?: number | null;
  stetsonJ?: number | null;
  variabilityScore?: number | null;
  falseAlarmProbability?: number | null;
  falseDiscoveryQValue?: number | null;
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
 * Metadata for a callable method exposed to scripting.
 */
export interface IntrospectionMethod {
  name: string;
  doc?: string;
  args?: string[];
}

/**
 * Expose a service class and its methods for RPC discovery.
 */
export interface IntrospectionEndpoint {
  name: string;
  type: string;
  doc?: string;
  methods?: IntrospectionMethod[];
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
  gain?: number;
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
  blackPoint: number;
  whitePoint: number;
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
 * The automatic stretch the picture was drawn with (``blackPoint``,
 * ``whitePoint``, ``midtones``), or `None` when it was drawn without
 * one.
 */
export interface RenderedImage {
  id?: string;
  min: number;
  max: number;
  imageData: string;
  headers?: FitsHeaderEntry[];
  path?: string | null;
  stretchParameters?: StretchParameters | null;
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
  configurationKey: string;
  camera?: string;
  focalLengthMm?: number | null;
  stackPath: string;
  isDefaultConfiguration?: boolean;
  modifiedTime: number;
  madeTime: number;
}

/**
 * A single instruction block inside an imaging sequence plan.
 */
export interface SequenceItem {
  count: number;
  exposure_s: number;
  filter: string;
  duration: number;
}

/**
 * A full structured session queue of planned exposure sequences.
 */
export interface SequencePlan {
  id: string;
  target_name: string;
  items?: SequenceItem[];
  total_duration?: number;
  created_at: string;
  status?: string;
}

/**
 * Metadata for a single registered calibration frame.
 */
export interface CalibrationEntry {
  camera: string;
  gain: number | null;
  offset?: number | null;
  binning?: string | null;
  temperatureC?: number | null;
  exposureS?: number | null;
  filter?: string | null;
  count: number;
}

/**
 * Registered dark, flat, and bias frame statistics for the library.
 */
export interface CalibrationStats {
  darks?: CalibrationEntry[];
  biases?: CalibrationEntry[];
  flats?: CalibrationEntry[];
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
  commonName: string;
  /** A star's catalog spectral type. None for a target. */
  spectralType?: string | null;
  /** A star's magnitude. None when unknown. */
  magnitude?: number | null;
  /** True when the library holds a spectrum for it. */
  hasSpectra?: boolean;
  /** A star: true when it has a light curve. A target: true when it has a stacked or processed image. */
  hasPhotometry?: boolean;
  /** Whether this is a star or a target. */
  type: any;
  /** True when it came from an online catalog, not from the user's own library. */
  global?: boolean;
  /** The online catalog driver that found it, such as 'deep_stars'. None for the library. */
  catalogSource?: string | null;
  /** A target's stacked image, or its longest light frame when it has no stack. */
  stackedImage?: string | null;
  /** A target's field of view, as saved on the target. */
  fieldOfView?: string | null;
  /** A target's catalog size: SIMBAD's major axis of the object, in arcminutes. None for a star, a planet, or an object the catalog gives no size for. */
  majorAxisArcmin?: number | null;
  /** Check if the magnitude is a real catalog magnitude. */
  hasCatalogMagnitude?: boolean;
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
  measuredValue?: number | null;
  limit?: number | null;
  limitSource?: string | null;
  detail?: string;
}

/**
 * A record of a single picture that was skipped, and the reason why.
 */
export interface ExcludedFrame {
  path: string;
  reason: string;
}

/**
 * Tracks how many pictures from a single observing session were used.
 */
export interface TargetSessionContribution {
  sessionId: string;
  framesContributed: number;
  framesClipped: number;
}

/**
 * What happened to the frames of one exposure length in a stack.
 *
 * Frames taken with different exposure lengths are stacked one length at a
 * time (each with the dark frames of its own length) and the results are
 * combined. This records, for each length, how it went. A group left out of
 * the combined image says why in `left_out_reason`.
 */
export interface ExposureGroupSummary {
  exposureS: number;
  framesSubmitted: number;
  framesStacked: number;
  darkApplied: boolean;
  saturated?: boolean;
  clippedAtZero?: boolean;
  stackPath?: string | null;
  alignmentShiftPixels?: number[] | null;
  gainMidRange?: number | null;
  gainBrightEndRatio?: number | null;
  gainDisagreement?: number | null;
  gainApplied?: number | null;
  gainNonlinear?: boolean;
  gainNotJudgedReason?: string | null;
  leftOutReason?: string | null;
  alignmentZeroOrderReason?: string | null;
  brightestStarPeakFraction?: number | null;
  brightestStarPeakAboveSkyAdu?: number | null;
  peakSkyAdu?: number | null;
  peakClipCeilingAdu?: number | null;
  peakLinearityLimitAdu?: number | null;
  peakFramesWithPeak?: number;
  peakFramesEstimated?: number;
  peakFramesClipped?: number;
  peakFramesSampled?: number;
  peakFramesOnProfileCeiling?: number;
  peakLargestEstimateToRoomRatio?: number | null;
  peakClipCeilingProvenance?: string | null;
  peakLinearityLimitProvenance?: string | null;
  peakCheckedRangeRoomMultiples?: number;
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
  cameraName?: string | null;
  profileName: string;
  isGenericFallback: boolean;
  clipCeilingAdu: number;
  clipCeilingSource: string;
  saturationThresholdAdu: number;
  saturationThresholdSource: string;
  saturationThresholdCanBeReached: boolean;
  hasQuantumEfficiencyCurve: boolean;
}

/**
 * Measurements recorded when combining (stacking) multiple images.
 *
 * This tracks how many images were successfully combined and records details
 * like the final image sharpness (FWHM) or if the background was uneven.
 */
export interface StackingPipelineQualityMetrics {
  isSpectral: boolean;
  framesSubmitted: number;
  framesStacked: number;
  excludedFrames?: ExcludedFrame[];
  framesAccepted?: number | null;
  framesExcludedForGain?: number;
  framesExcludedForBackground?: number;
  framesSetAside?: number;
  stackCropReason?: string | null;
  stackCropAreaFraction?: number | null;
  rejectedPixelFraction?: number | null;
  backgroundSplitDetected?: boolean;
  backgroundSplitDetail?: string | null;
  calibrationMismatchFlags?: string[];
  darkUniqueFrameCount?: number | null;
  biasUniqueFrameCount?: number | null;
  flatFrameCount?: number | null;
  flatNoiseFraction?: number | null;
  flatSmoothingSigmaPx?: number | null;
  flatCalibrationIssues?: string[];
  saturatedPixelFraction?: number | null;
  exposureGroups?: ExposureGroupSummary[];
  zeroPixelFraction?: number | null;
  negativePixelMaxPct?: number | null;
  stackedFwhmPx?: number | null;
  medianInputFwhmPx?: number | null;
  expectedStackFwhmPx?: number | null;
  spectralRegistrationFlags?: ExcludedFrame[];
  spectralRegistrationChecked?: boolean;
  stackingDurationS?: number | null;
  debayerApplied?: boolean | null;
  stackingEngine?: string | null;
  stackingEngineVersion?: string | null;
  registrationReferenceFrame?: string | null;
  registrationReferenceStarCount?: number | null;
}

/**
 * The final saved report for an image stacking job.
 *
 * It combines the basic pipeline information with the specific stacking
 * metrics.
 */
export interface StackQualitySummary {
  pipelineName?: string;
  pipelineVersion?: string;
  targetId: string;
  targetSessionIds?: string[];
  targetSessionBreakdown?: TargetSessionContribution[];
  upstreamQualitySummaryReference?: string | null;
  resolvedParameters?: Record<string, any>;
  cameraProfile?: AppliedCameraProfile | null;
  qualityProcessingApplied?: boolean;
  gates?: GateResult[];
  createdAt?: string;
  provenanceActivityId?: string | null;
  upstreamEntityId?: string | null;
  stackingMetrics: StackingPipelineQualityMetrics;
}

/**
 * Measurements recorded when figuring out where an image is pointing.
 *
 * This tracks how many stars were found and whether the image's
 * coordinates could be successfully calculated ("plate solving" --
 * matching the stars in the picture to a star map to figure out
 * exactly where the telescope was pointed).
 */
export interface AstrometryPipelineQualityMetrics {
  catalogMatchedStarCount?: number;
  positionOnlyStarCount?: number;
  unresolvedStarCount?: number;
  sourcesDetected: number;
  solveAttempted: boolean;
  plateSolveSucceeded: boolean;
  simbadMatchedCount: number;
  catalogMatchSeparationRmsArcsec?: number | null;
  plateSolveFitResidualRmsArcsec?: number | null;
  plateSolveMatchedStarCount?: number | null;
  gaiaMatchRmsArcsec?: number | null;
  gaiaMatchStarCount?: number | null;
  astrometryFlags?: string[];
  extendedDetectionsDroppedCount?: number;
  pointSourceWarnings?: string[];
  gaiaTilesCount?: number;
  gaiaTilesMissingCount?: number;
  plateScaleArcsecPerPixel?: number | null;
  starFwhmPx?: number | null;
  remoteCatalogQueriesAttempted?: number;
  remoteCatalogQueriesFailed?: number;
  remoteCatalogCircuitBreakerTripped?: boolean;
  plateSolveAttempts?: number;
}

/**
 * The final saved report for an astrometry (coordinate-finding) job.
 */
export interface AstrometryQualitySummary {
  pipelineName?: string;
  pipelineVersion?: string;
  targetId: string;
  targetSessionIds?: string[];
  targetSessionBreakdown?: TargetSessionContribution[];
  upstreamQualitySummaryReference?: string | null;
  resolvedParameters?: Record<string, any>;
  cameraProfile?: AppliedCameraProfile | null;
  qualityProcessingApplied?: boolean;
  gates?: GateResult[];
  createdAt?: string;
  provenanceActivityId?: string | null;
  upstreamEntityId?: string | null;
  astrometryMetrics: AstrometryPipelineQualityMetrics;
}

/**
 * Tracks which comparison stars a picture's brightness was measured with.
 *
 * To tell if a star got brighter or dimmer, its light is compared
 * against a group of other, steady stars in the same picture (called
 * the "ensemble"). This records which stars were in that group.
 */
export interface FrameEnsembleComposition {
  framePath: string;
  ensembleSize: number;
  excludedComparisonStarIds?: string[];
}

/**
 * One point of a photometry run's noise-model curve.
 *
 * The curve says how much scatter a constant star of each brightness shows
 * in the run's field. A plot of these points, with the stars' own
 * `instrumentalMag` and `rmsMag`, shows which stars sit above the curve.
 */
export interface NoiseModelPoint {
  instrumentalMag: number;
  rmsMag: number;
  starCount: number;
}

/**
 * How one observing session was put on the field's brightness scale.
 *
 * Each session divides a star's flux by its own comparison stars, so two
 * sessions can place the same constant star at different normalized
 * levels. Before the sessions are joined, every session but the reference
 * one is multiplied by one factor found from the stars both sessions
 * measured. This record keeps that factor and what it rests on, so a
 * reader can judge it. See `pipelines.photometry.session_tie`.
 */
export interface SessionTieRecord {
  sessionId: string;
  referenceSessionId: string;
  status: string;
  factor?: number | null;
  uncertainty?: number | null;
  spread?: number | null;
  tieStarCount?: number;
  reason?: string | null;
}

/**
 * The scintillation term that one session's flux errors carry.
 *
 * The CCD equation has no term for scintillation (the twinkling of a star
 * in the air), so a bright star scatters more than its error says. Each
 * session adds one term to every point's error: Young's prediction for the
 * frame times a coefficient. The coefficient is measured from the session's
 * comparison stars when there are enough of them, and is a documented
 * factor otherwise. This record keeps both and the reason. See
 * `pipelines.photometry.processing.scintillation_term`.
 */
export interface SessionScintillationRecord {
  sessionId?: string;
  source: string;
  coefficient?: number | null;
  measuredCoefficient?: number | null;
  predictedYoungMmag?: number | null;
  usedMmag?: number | null;
  memberCount?: number;
  frameCount?: number;
  reason?: string | null;
}

/**
 * Measurements recorded when measuring the brightness of stars.
 *
 * This tracks how many stars were processed and if any variable stars
 * were found.
 */
export interface PhotometryPipelineQualityMetrics {
  catalogMatchedStarCount?: number;
  positionOnlyStarCount?: number;
  unresolvedStarCount?: number;
  starsProcessed: number;
  starsFound: number;
  framesProcessed: number;
  rejectedFrames?: ExcludedFrame[];
  frameEnsembleComposition?: FrameEnsembleComposition[];
  variableCandidateCount: number;
  lightCurveScatterRmsMag?: number | null;
  crossSessionMatchCount?: number;
  noiseModelCurve?: NoiseModelPoint[];
  sessionsMissingWcs?: string[];
  sessionTies?: SessionTieRecord[];
  sessionScintillation?: SessionScintillationRecord[];
  longTermVariableCandidateCount?: number;
  astrometryIdentifiedStarCount?: number;
  sessionsWithReusedHeaderWcs?: string[];
  sessionsWithReplacedHeaderWcs?: string[];
}

/**
 * The final saved report for a photometry (brightness-measuring) job.
 */
export interface PhotometryQualitySummary {
  pipelineName?: string;
  pipelineVersion?: string;
  targetId: string;
  targetSessionIds?: string[];
  targetSessionBreakdown?: TargetSessionContribution[];
  upstreamQualitySummaryReference?: string | null;
  resolvedParameters?: Record<string, any>;
  cameraProfile?: AppliedCameraProfile | null;
  qualityProcessingApplied?: boolean;
  gates?: GateResult[];
  createdAt?: string;
  provenanceActivityId?: string | null;
  upstreamEntityId?: string | null;
  photometryMetrics: PhotometryPipelineQualityMetrics;
}

/**
 * Measurements recorded when analyzing a star's light spectrum.
 *
 * A spectroscope splits a star's light into a rainbow-like streak (the
 * "trail") so its colors can be measured. This class tracks details
 * about that streak, like how wide it is and whether any part of it
 * was too bright (saturated).
 */
export interface SpectroscopyPipelineQualityMetrics {
  catalogMatchedStarCount?: number;
  positionOnlyStarCount?: number;
  unresolvedStarCount?: number;
  zeroOrderSaturatedPixelFraction?: number | null;
  zeroOrderSaturationFlagged?: boolean;
  dispersionAngleDeg?: number | null;
  trailWidthProfileAvailable?: boolean;
  medianTrailWidthPx?: number | null;
  poorMatchClassificationCount?: number;
  ambiguousClassificationCount?: number;
  skippedNoTrailStarCount?: number;
  skippedUnidentifiedStarCount?: number;
  belowFeatureLimitStarCount?: number;
  gaiaXpDownloadFailedStarCount?: number;
  reddeningLookupFailedStarCount?: number;
  stageQualitySummary?: StageQualityRollup[] | null;
  gaiaXpSummary?: GaiaXpRunSummary | null;
  wavelengthScaleSummary?: WavelengthScaleSummary | null;
}

/**
 * The final saved report for a spectroscopy (light-spectrum) job.
 */
export interface SpectroscopyQualitySummary {
  pipelineName?: string;
  pipelineVersion?: string;
  targetId: string;
  targetSessionIds?: string[];
  targetSessionBreakdown?: TargetSessionContribution[];
  upstreamQualitySummaryReference?: string | null;
  resolvedParameters?: Record<string, any>;
  cameraProfile?: AppliedCameraProfile | null;
  qualityProcessingApplied?: boolean;
  gates?: GateResult[];
  createdAt?: string;
  provenanceActivityId?: string | null;
  upstreamEntityId?: string | null;
  spectroscopyMetrics: SpectroscopyPipelineQualityMetrics;
}

/**
 * A dot of light in one picture, which might be an asteroid.
 */
export interface FrameDetection {
  framePath: string;
  timestamp: number;
  pixelX: number;
  pixelY: number;
  rightAscensionDeg: number;
  declinationDeg: number;
  brightness?: number | null;
  pictureBrightnessLevel?: number | null;
  astrometricErrorArcsec?: number | null;
  astrometricErrorRaArcsec?: number | null;
  astrometricErrorDecArcsec?: number | null;
  astrometricErrorCorrelation?: number | null;
  exposureS?: number | null;
}

/**
 * The calculated path (speed, direction) of an object across pictures.
 */
export interface MovingObjectTrack {
  rightAscensionRateArcsecPerHour: number;
  declinationRateArcsecPerHour: number;
  totalRateArcsecPerHour: number;
  linearFitRSquared: number;
  residualRmsRightAscensionArcsec?: number | null;
  residualRmsDeclinationArcsec?: number | null;
  astrometricErrorArcsec?: number | null;
  astrometricErrorRaArcsec?: number | null;
  astrometricErrorDecArcsec?: number | null;
  residualLimitArcsec?: number | null;
  astrometricErrorAssumed?: boolean | null;
  fitStartTimestamp: number;
  fitEndTimestamp: number;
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
  angularSeparationArcsec: number;
  firstDetectionSeparationArcsec?: number | null;
  lastDetectionSeparationArcsec?: number | null;
}

/**
 * A potential asteroid tracked across several pictures.
 *
 * It holds all the individual detections, its calculated path, and
 * whether it matched any known asteroids.
 */
export interface AsteroidDetectionCandidate {
  id: string;
  targetId: string;
  frameDetections?: FrameDetection[];
  track?: MovingObjectTrack | null;
  cascadeStage: CascadeStage;
  ephemerisMatch?: EphemerisMatch | null;
}

/**
 * Measurements for the process that searches for moving asteroids.
 *
 * This tracks how many candidates were found and how many passed each
 * successive check (e.g., did it move in a straight line? did it match a
 * known asteroid?).
 */
export interface AsteroidDetectionPipelineQualityMetrics {
  framesWithWcsEstimate: number;
  framesExcludedMissingPointingMetadata: number;
  candidatesDetected: number;
  candidatesPersistenceConfirmed: number;
  candidatesRateLinearityConfirmed: number;
  candidatesEphemerisMatched: number;
  ephemerisQueriesAttempted?: number;
  ephemerisQueriesFailed?: number;
  residualChainsTested?: number | null;
  residualChainsRejected?: number | null;
  residualChainsNonMonotonic?: number | null;
  residualAssumedErrorDetections?: number | null;
  residualWorstAcceptedRatio?: number | null;
}

/**
 * The final saved report for an asteroid-hunting job.
 */
export interface AsteroidDetectionQualitySummary {
  pipelineName?: string;
  pipelineVersion?: string;
  targetId: string;
  targetSessionIds?: string[];
  targetSessionBreakdown?: TargetSessionContribution[];
  upstreamQualitySummaryReference?: string | null;
  resolvedParameters?: Record<string, any>;
  cameraProfile?: AppliedCameraProfile | null;
  qualityProcessingApplied?: boolean;
  gates?: GateResult[];
  createdAt?: string;
  provenanceActivityId?: string | null;
  upstreamEntityId?: string | null;
  asteroidDetectionMetrics: AsteroidDetectionPipelineQualityMetrics;
}

/**
 * A single weather observation.
 *
 * No populator exists yet -- schema-ready, empty until an actual
 * weather-station integration is built. Recorded for context in the
 * session's telemetry, distinct from the safety monitor's environmental
 * verdict (`SafetyAssessment`), which must not be best-effort.
 */
export interface WeatherSample {
  time: number;
  ambientTemperatureC?: number | null;
  humidityPct?: number | null;
  dewPointC?: number | null;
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
 * The point in processing where a metric is measured.
 */
export enum Checkpoint {
  FRAME = "frame",
  CALIBRATION = "calibration",
  STACKING = "stacking",
  ASTROMETRY = "astrometry",
  PHOTOMETRY = "photometry",
  SPECTROSCOPY = "spectroscopy",
  ASTEROID_DETECTION = "asteroid_detection"
}

/**
 * Which direction of a metric is better.
 */
export enum Direction {
  LOWER = "lower",
  HIGHER = "higher",
  NONE = "none"
}

/**
 * What kind of uncertainty a metric reports.
 *
 * ``MODEL_DERIVED`` marks a value that adds a term from a model (such as the
 * blur of a square pixel) to a measured value. Its uncertainty carries only
 * the statistical error of the measured part. The error of the model term
 * is not included, so the value must be read as model-derived.
 */
export enum UncertaintyKind {
  STATISTICAL_1_SIGMA = "statistical_1_sigma",
  SYSTEMATIC_BOUND = "systematic_bound",
  MODEL_DERIVED = "model_derived",
  NONE = "none"
}

/**
 * Why a metric exists.
 */
export enum MetricPurpose {
  DECISION = "decision",
  CONTEXT = "context",
  EXPLORATORY = "exploratory"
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
  subjectId: string;
  targetId?: string | null;
  observingNightId?: string | null;
  captureSettingId?: number | null;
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
  sampleCount?: number | null;
  registerEntry?: string | null;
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
  focalLengthMm?: number | null;
  pixelScaleArcsec?: number | null;
  filterName?: string | null;
  exposureS?: number | null;
  gain?: number | null;
  offset?: number | null;
  binning?: number | null;
  temperatureC?: number | null;
}

/**
 * Points at one per-star result, which has no row id of its own.
 *
 * Parameters
 * ----------
 * star_id : `str`
 * The star's identifier.
 * run_id : `str`
 * The run that produced the result.
 * metric : `str`
 * A registered metric name.
 */
export interface StarResultReference {
  starId: string;
  runId: string;
  metric: string;
}

/**
 * Points at the exact measurement a judgment or report used.
 *
 * Exactly one of `row_id` and `star_result` is set.
 *
 * Parameters
 * ----------
 * row_id : `int` or `None`
 * A row in the measurement store.
 * star_result : `StarResultReference` or `None`
 * A per-star result.
 */
export interface MeasurementReference {
  rowId?: number | null;
  starResult?: StarResultReference | null;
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
 * `quality.records.query` fills it on a read.
 */
export interface QualityMeasurement {
  metric: string;
  definitionVersion: number;
  subject: QualitySubject;
  status: MeasurementStatus;
  value?: number | null;
  uncertainty?: number | null;
  sampleCount?: number | null;
  reason?: string;
  checkOutcome?: GateStatus | null;
  checkLimit?: QualityLimit | null;
  actionTaken?: string | null;
  origin: MeasurementOrigin;
  pipelineVersion?: string | null;
  runId: string;
  jobId?: string | null;
  measuredAt: string;
  rowId?: number | null;
  unit?: string | null;
}

/**
 * The file behind one stored quality row.
 *
 * Parameters
 * ----------
 * row_id : `int`
 * The store's row id, as the caller gave it.
 * level : `str`
 * ``"frame"``, ``"stack"`` or ``"run"``.
 * target_id : `str` or `None`
 * The target the row belongs to.
 * subject_id : `str`
 * The row's stable subject id.
 * path : `str` or `None`
 * The picture's file path, in the form the app's image reads accept.
 * `None` when the row has no picture or it could not be found.
 * reason : `str`
 * Why `path` is `None`. Empty when a path is given.
 */
export interface QualityRowFile {
  rowId: number;
  level: string;
  targetId?: string | null;
  subjectId: string;
  path?: string | null;
  reason?: string;
}

/**
 * The answer to "which pictures do these rows describe?".
 *
 * Parameters
 * ----------
 * rows : `list` [`QualityRowFile`]
 * One entry for each row id that was found, in the order asked.
 * not_found_row_ids : `list` [`int`]
 * The ids that no stored row has, in the order asked.
 */
export interface QualityRowResolution {
  rows?: QualityRowFile[];
  notFoundRowIds?: number[];
}

/**
 * The declaration of one registered metric.
 *
 * Parameters
 * ----------
 * name : `str`
 * The metric name, such as ``"frame.star_width_moffat_arcsec"``.
 * definition_version : `int`
 * Raised whenever the estimator, sample or constants change.
 * unit : `str`
 * The unit every measurement of this metric must use.
 * checkpoint : `Checkpoint`
 * Where in processing the metric is measured.
 * levels : `tuple` of `SubjectLevel`
 * The subject levels the metric applies to. Stored sorted by value
 * with no repeats, so the JSON form is always the same.
 * better : `Direction`
 * Which direction is better.
 * meaning : `str`
 * One line in plain words.
 * decisions : `tuple` of `str`
 * The decisions the metric informs. Documentation only.
 * estimator : `str`
 * How the value is estimated.
 * sample_definition : `str`
 * What is sampled, such as which stars.
 * band : `str`
 * The filter or color channel the metric applies to.
 * computed_by : `str`
 * Dotted path of the function that computes it, relative to
 * ``astrometricslib``.
 * uncertainty_kind : `UncertaintyKind`
 * The kind of uncertainty reported.
 * uncertainty_method : `str`
 * How the uncertainty is found.
 * register_entry : `str` or `None`
 * The validation register entry an auditor checks.
 * purpose : `MetricPurpose`
 * Why the metric exists.
 * purpose_reason : `str`
 * Required for a decision or context metric.
 * exploratory_question : `str`
 * The question an exploratory metric answers. Required for exploratory.
 * review_date : `datetime.date` or `None`
 * When an exploratory metric must be promoted or removed. Required for
 * exploratory.
 * defined_by : `tuple` of `str`
 * The names of the tuned parameters whose values define how the metric
 * is measured. Changing one of those values means a new
 * `definition_version`. Empty when the metric uses none.
 * product : `QualityProduct` or `None`
 * The product whose ``quality`` group holds this metric as a field.
 * ``None`` for a metric that is no product's field.
 * is_headline : `bool`
 * ``True`` for the one metric that is its product's headline. Only a
 * metric with a `product` can be the headline, and the registry checks
 * that each product has exactly one.
 * limits : `tuple` of `QualityLimit`
 * The limits that decisions made from this metric apply to its values
 * (or to counts worked out from them), with the source of each. Empty
 * when the metric has none. The limits are not part of the metric's
 * definition, so changing one does not change `definition_version`.
 */
export interface MetricSpec {
  name: string;
  definitionVersion: number;
  unit: string;
  checkpoint: Checkpoint;
  levels: SubjectLevel[];
  better: Direction;
  meaning: string;
  decisions?: string[];
  estimator: string;
  sampleDefinition: string;
  band: string;
  computedBy: string;
  uncertaintyKind: UncertaintyKind;
  uncertaintyMethod: string;
  registerEntry?: string | null;
  purpose: MetricPurpose;
  purposeReason?: string;
  exploratoryQuestion?: string;
  reviewDate?: string | null;
  definedBy?: string[];
  product?: QualityProduct | null;
  isHeadline?: boolean;
  limits?: QualityLimit[];
}

/**
 * The short form of a `MetricSpec`, for listings.
 *
 * A full `MetricSpec` is long. About 170 metrics are registered, and even a
 * one-line meaning for each makes a listing of all of them too long for an
 * MCP reply (the limit is 40,000 bytes). This record keeps only what a
 * reader needs to find a metric. Ask for the meaning and the rest with
 * ``detail="full"``, usually together with a ``checkpoint``.
 *
 * Parameters
 * ----------
 * name : `str`
 * The metric name.
 * unit : `str`
 * The unit every measurement of this metric uses.
 * checkpoint : `Checkpoint`
 * Where in processing the metric is measured.
 * levels : `tuple` of `SubjectLevel`
 * The subject levels the metric applies to, sorted by value.
 * purpose : `MetricPurpose`
 * Why the metric exists.
 */
export interface MetricSummary {
  name: string;
  unit: string;
  checkpoint: Checkpoint;
  levels: SubjectLevel[];
  purpose: MetricPurpose;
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
  cameraId: string;
  gain: number | null;
  offset: number | null;
  binning: string;
  temperatureC?: number | null;
  exposureS?: number | null;
  gainEPerAdu?: number | null;
  gainSpreadEPerAdu?: number | null;
  readNoiseAdu?: number | null;
  readNoiseAduRobust?: number | null;
  readNoiseE?: number | null;
  signalLevelAdu?: number | null;
  regionShapePixels?: number[] | null;
  flatPairCount?: number;
  biasPairCount?: number;
  pairGainsEPerAdu?: number[];
  pairReadNoisesAdu?: number[];
  flatFrameCount?: number;
  biasFrameCount?: number;
  provenance?: string | null;
  saved?: boolean;
  backupPath?: string | null;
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
 * set.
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
 * ``"tested"``, ``"saturated"`` (a saturated star is not tested) or
 * ``"untested"`` (the image had too few clean stars, or the fit failed).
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
 * measured star width (`quality.blocks.measure_widths` measures one).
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
 * in FITS and DS9), as in `quality.blocks.measure_profile`. Each has
 * a ``point_source`` score when the point-source test ran.
 * ``flux`` is the finder's own brightness: the sum of the
 * sky-subtracted pixel values inside the template's footprint (a
 * circle about 1.5 template widths across), in image units, on the
 * searched plane. It is not the star's total light (use
 * `quality.blocks.measure_aperture` for that). For a merged star it is
 * the sum of the merged reports, and ``merged`` is `True`.
 * star_count : `int`
 * The number of stars (the length of ``stars``).
 */
export interface FoundStars {
  finder: any;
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
 * axis. The stored frame metric ``frame.star_elongation_angle_deg`` is
 * measured the other way, from +x toward +y; the two are related by
 * ``profile angle = (90 - frame angle) mod 180``.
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
 * levels, not the signal-to-noise ratio of the star's total light,
 * which `quality.blocks.measure_aperture` gives.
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
 * The elongation above which stacking sets a frame aside as trailed.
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
 * One observing night's full record: plan, placement, and outcome.
 */
export interface ObservationSession {
  id: string;
  nightDate: string;
  status?: SessionStatus;
  statusDetail?: string;
  siteProfileId: string;
  telescopeId: string;
  cameraId: string;
  queue?: QueuedObservationPackage[];
  unplacedPackageDiagnostics?: InfeasibilityReason[];
  divergenceRecords?: DivergenceRecord[];
  faultRecords?: FaultRecord[];
  meridianFlips?: MeridianFlipOutcome[];
  targetSessionIds?: string[];
  guidingSamples?: GuidingSample[];
  weatherSamples?: WeatherSample[];
  createdAt?: string;
  closedAt?: string | null;
  checklist?: ChecklistItem[];
  framing?: Framing | null;
  /** Counts the plan writes. Starts at 0. */
  revision?: number;
  /** The frames captured so far. Worked out on a read with include=["progress"], never stored; left out of the dump when not asked for. */
  progress?: SessionProgress | null;
}

/**
 * A reusable imaging request for one target.
 *
 * `target_id` references an existing `astrometricslib.models.target.Target`
 * by identifier only, never embedded -- resolved live at placement
 * time, never cached (`Wayfinding_Library_Architecture.md` Section 3.3,
 * "Live target resolution").
 */
export interface ObservationPackage {
  id: string;
  name: string;
  target_id: string;
  exposure_requests?: ExposureRequest[];
  dither_config?: DitherConfig | null;
  minimum_altitude_deg?: number | null;
  priority?: number;
  quality_weighting_enabled?: boolean;
  notes?: string;
  created_at?: string;
  /** Planned, suggested by the library, or complete. */
  status?: PackageStatus;
  /** Counts the package writes. Starts at 0. A stale edit is refused. */
  revision?: number;
  /** Why the library suggested this package. None for one made by hand. */
  suggestion?: PackageSuggestion | null;
  /** Where the camera points for this package, with any mosaic panels. */
  framing?: Framing | null;
  /** When the library last found every light row captured. None: not complete. */
  completed_at?: string | null;
}

/**
 * What one suggestion refresh changed, as lists of package ids.
 *
 * Parameters
 * ----------
 * added : `list` [`str`]
 * Suggested packages created.
 * updated : `list` [`str`]
 * Suggested packages whose rows or reason changed.
 * deleted : `list` [`str`]
 * Suggested packages removed (goal met, the rule stopped asking, or
 * the night ended).
 * completed : `list` [`str`]
 * Planned packages found complete.
 * reverted : `list` [`str`]
 * Complete packages set back to planned because frames were set aside.
 * checklist_item_ids : `list` [`str`]
 * Checklist items added to tonight's session.
 * notes : `list` [`str`]
 * Plain sentences about anything skipped, such as a target whose report
 * could not be built. Missing data never deletes a suggestion.
 * as_of : `datetime`
 * When the refresh ran (UTC).
 */
export interface PackageChange {
  added?: string[];
  updated?: string[];
  deleted?: string[];
  completed?: string[];
  reverted?: string[];
  checklistItemIds?: string[];
  notes?: string[];
  asOf?: string;
}

/**
 * One line of the suggestion lifecycle log.
 *
 * Parameters
 * ----------
 * id : `str`
 * A unique id for the line.
 * time : `datetime`
 * When it happened (UTC).
 * event : `SuggestionEvent`
 * What happened.
 * package_id : `str`
 * The package it happened to.
 * target_id : `str`
 * The package's target.
 * rule_name : `str`
 * The rule behind the suggestion, or ``"ranking"``.
 * source_key : `str`
 * What the suggestion came from. Empty for the whole package.
 * cause : `str`
 * Why it happened, such as ``"goal met"`` or ``"night ended"``.
 * evidence_row_ids : `list` [`int`]
 * The stored measurement rows behind the suggestion.
 * values : `dict` [`str`, `float` or `str` or `None`]
 * The numbers that mattered, such as the noise, the goal and the
 * proposed frame count.
 */
export interface SuggestionLogEntry {
  id?: string;
  time?: string;
  event: SuggestionEvent;
  package_id: string;
  target_id?: string;
  rule_name?: string;
  source_key?: string;
  cause?: string;
  evidence_row_ids?: number[];
  values?: Record<string, number | string | null>;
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
 * What a plan write returns: the new revision and what changed.
 *
 * The backend sends the plan-changed event from this record.
 */
export interface PlanChange {
  sessionId: string;
  previousRevision: number;
  /** The revision now stored. */
  revision: number;
  changes?: PlanChangeItem[];
  /** Notes on accepted capture settings, such as 'setting not measured'. */
  settingNotes?: string[];
  /** The session as now stored. */
  session: ObservationSession;
}

/**
 * One thing a plan write changed.
 */
export interface PlanChangeItem {
  /** What changed, such as queue_added or checklist_ticked. */
  kind: string;
  detail?: string;
  entryId?: string | null;
}

/**
 * One fix the user means to try, kept with the night plan.
 *
 * The rule name and capture setting say what the fix is about. Ticking
 * the item records when the user did it. Whether a ticked item comes back
 * is never stored: the library works that out from the measurements taken
 * since the tick.
 */
export interface ChecklistItem {
  itemId?: string;
  /** The name of the quality rule that raised the item. */
  rule: string;
  /** The capture setting the item is about. */
  captureSetting?: CaptureSetting | null;
  createdAt?: string;
  /** When the user last ticked the item. None: not ticked. */
  tickedAt?: string | null;
  /** Every time the item was ticked, oldest first. The last one equals `ticked_at`. */
  tickHistory?: string[];
  note?: string;
  /** The item in plain words, for display. Filled from the rule's plain wording, and from its purpose for an item stored without one. */
  label?: string;
}

/**
 * Where the camera points and how it is turned, with any mosaic panels.
 *
 * The rotation is in degrees east of north, the way Ekos and KStars give
 * it. The first version shows the numbers only.
 */
export interface Framing {
  centerRaDeg: number;
  centerDecDeg: number;
  rotationDeg?: number;
  panels?: MosaicPanel[];
}

/**
 * One requested exposure -- science or calibration -- within a package.
 */
export interface ExposureRequest {
  frameType: FrameType;
  filter?: FilterType;
  exposureS: number;
  count: number;
  delayS?: number;
  /** The camera's gain setting (a unitless index, not electrons per ADU). None: not set. */
  gain?: number | null;
  /** The constant the camera adds to every pixel. None: not set. */
  offset?: number | null;
  /** The binning factor (1 means no binning). None: not set. */
  binning?: number | null;
  /** For a row the library suggested: what it came from (rule, target, capture setting). */
  sourceKey?: string;
  /** For a row the library suggested: why, in plain words. */
  reason?: string;
  /** For a suggested row: a short code for its evidence. A dismissal lasts until it changes. */
  evidenceFingerprint?: string;
  /** The row's last update or promotion time. Only frames taken at or after it count toward the row. None: the package's creation time. */
  countedFrom?: string | null;
  /** Matching frames already counted when the package was reopened. They do not count again. */
  baselineCaptured?: number;
}

/**
 * The night plan as rows for the Ekos Capture module.
 */
export interface SequenceSummary {
  sessionId: string;
  /** The plan revision the rows were built from. */
  revision: number;
  rows?: SequenceRow[];
  ditherRows?: SequenceDitherRow[];
}

/**
 * One statement about the data of a target.
 *
 * Parameters
 * ----------
 * rule : `str`
 * The name of the rule that produced it.
 * kind : `StatementKind`
 * Warning, recommendation, constraint or insufficient data.
 * severity : `Severity` or `None`
 * How much attention it needs. Required for a warning.
 * action_class : `ActionClass` or `None`
 * The kind of change it asks for. Required for a warning or a
 * recommendation, and ``None`` otherwise.
 * capture_setting : `CaptureSetting` or `None`
 * The capture setting it is about, when it is about one.
 * message : `str`
 * The technical sentence, with the numbers.
 * plain_message : `str`
 * The same finding in everyday words, one or two short sentences. Empty
 * in a statement stored before this field existed; a reader then falls
 * back to ``message``.
 * reason : `str`
 * Why. For ``insufficient_data``, what is missing and how to get it.
 * proposed_action : `ProposedAction` or `None`
 * The values proposed. ``None`` for a constraint or missing data.
 * expected_effect : `ExpectedEffect` or `None`
 * What the action is expected to do.
 * evidence : `list` [`MeasurementReference`]
 * The exact measurements used.
 * evidence_omitted_count : `int`
 * How many references were left out of ``evidence`` to keep a long
 * reply short. Zero when none were left out.
 * limits : `list` [`QualityLimit`]
 * The limits they were compared with.
 * values : `dict` [`str`, `float` or `str` or `None`]
 * Numbers the statement rests on that are not rows of the measurement
 * store, such as guide-log values and counts. They stay readable by
 * machines so a reader need not parse the message. The keys are plain
 * names. Empty when every number is cited as evidence.
 * confidence : `Confidence`
 * How well the rule is backed.
 * checklist_return : `ChecklistReturn` or `None`
 * Set when a ticked checklist item came back.
 */
export interface TargetStatement {
  rule: string;
  kind: StatementKind;
  severity?: Severity | null;
  actionClass?: ActionClass | null;
  captureSetting?: CaptureSetting | null;
  message: string;
  plainMessage?: string;
  reason?: string;
  proposedAction?: ProposedAction | null;
  expectedEffect?: ExpectedEffect | null;
  evidence?: MeasurementReference[];
  evidenceOmittedCount?: number;
  limits?: QualityLimit[];
  values?: Record<string, number | string | null>;
  confidence: Confidence;
  checklistReturn?: ChecklistReturn | null;
}

/**
 * The count and worst severity of the warnings of a target or night.
 *
 * Parameters
 * ----------
 * warning_count : `int`
 * How many warnings there are.
 * worst_severity : `Severity` or `None`
 * The most severe of them. ``None`` exactly when there are none.
 */
export interface NeedsAttention {
  warningCount: number;
  worstSeverity?: Severity | null;
}

/**
 * What the library says about one target's data.
 *
 * Parameters
 * ----------
 * target_id : `str`
 * The target.
 * capture_settings : `list` [`CaptureSettingSummary`]
 * One summary for each capture setting.
 * statements : `list` [`TargetStatement`]
 * The statements, already in priority order.
 * needs_attention : `NeedsAttention`
 * The count and worst severity of the warnings.
 * starting_point : `StartingPoint` or `None`
 * A first setting, for a target with no frames.
 * notes : `list` [`str`]
 * Remarks on how the report was made: which efficiency reference each
 * setting uses (and the other one), where the observing site came from,
 * and whether the set-aside frames are recorded.
 * forecast_checks : `list` [`ForecastCheck`]
 * How earlier forecasts compare with what was measured.
 * science_outcomes : `ScienceOutcomeSummary`
 * Science results already made from the target's data.
 * context : `list` [`ContextReading`]
 * The newest value of each context metric the target has, for each
 * capture setting. Empty when the report would not fit the reply
 * budget; see ``context_omitted_reason``.
 * context_omitted_reason : `str` or `None`
 * Why ``context`` was left empty. ``None`` when it was not.
 * generated_at : `datetime`
 * When the report was computed.
 */
export interface TargetDatasetReport {
  targetId: string;
  captureSettings?: CaptureSettingSummary[];
  statements?: TargetStatement[];
  needsAttention: NeedsAttention;
  startingPoint?: StartingPoint | null;
  notes?: string[];
  forecastChecks?: ForecastCheck[];
  scienceOutcomes?: ScienceOutcomeSummary;
  context?: ContextReading[];
  contextOmittedReason?: string | null;
  generatedAt?: string;
}

/**
 * What to image at a chosen time, ranked by the gain from one clock hour.
 *
 * Parameters
 * ----------
 * at : `datetime`
 * The planning time the ranking is for.
 * generated_at : `datetime`
 * When the ranking was computed.
 * lists : `list` [`RankedList`]
 * One list for each use that has candidates.
 * sky : `TonightSkyModel`
 * The sky model the gains assume.
 * notes : `list` [`str`]
 * Remarks for the whole ranking, such as a thin dataset leading a list,
 * targets that were not visible, or kinds of target that are never
 * ranked.
 */
export interface TonightRanking {
  at: string;
  generatedAt?: string;
  lists?: RankedList[];
  sky: TonightSkyModel;
  notes?: string[];
}

/**
 * A target's chosen depth level and how close its image is.
 *
 * Parameters
 * ----------
 * target_id : `str`
 * The target.
 * level : `DepthLevel`
 * The chosen level (Good when none was chosen).
 * level_label : `str`
 * The chosen level in words.
 * options : `list` [`DepthLevelOption`]
 * Every level, for a dropdown.
 * state : `DepthGoalState`
 * Where the image stands.
 * depth_kind : `DepthKind` or `None`
 * The depth the target is judged by, or ``None`` with no depth goal.
 * depth_unit : `str` or `None`
 * ``"mag"`` (point source) or ``"mag/arcsec2"`` (surface brightness).
 * current_depth : `float` or `None`
 * The newest library stack's depth.
 * goal_depth : `float` or `None`
 * The depth the chosen level needs.
 * reached_level : `DepthLevel` or `None`
 * The deepest level the current depth meets, or ``None`` when it meets
 * none.
 * reached_level_label : `str` or `None`
 * That level in words.
 * time_to_goal_s : `float` or `None`
 * Clock time to reach the chosen level, with downloads, when below it
 * and a forecast could be made.
 * frames_to_goal : `int` or `None`
 * The frames behind that time.
 * exposure_s : `float` or `None`
 * The exposure of each of those frames.
 * forecast_status : `RecommendedAdditionalFramesStatus`
 * Whether the forecast behind the time was checked. ``not_checked``
 * hides the time.
 * provisional : `bool`
 * True when the time rests on a provisional forecast.
 * message : `str`
 * The sentence for a novice.
 * reason : `str`
 * Why there is no depth goal, no depth or no time (empty otherwise).
 */
export interface DepthGoalStatus {
  targetId: string;
  level: DepthLevel;
  levelLabel: string;
  options?: DepthLevelOption[];
  state: DepthGoalState;
  depthKind?: DepthKind | null;
  depthUnit?: string | null;
  currentDepth?: number | null;
  goalDepth?: number | null;
  reachedLevel?: DepthLevel | null;
  reachedLevelLabel?: string | null;
  timeToGoalS?: number | null;
  framesToGoal?: number | null;
  exposureS?: number | null;
  forecastStatus?: RecommendedAdditionalFramesStatus;
  provisional?: boolean;
  message: string;
  reason?: string;
}

/**
 * One level a person can choose, with its depth for this target.
 *
 * Parameters
 * ----------
 * level : `DepthLevel`
 * The level.
 * label : `str`
 * The words to show ("Quick look", "Standard" or "Deep").
 * goal_depth : `float` or `None`
 * The depth that reaches the level, in the status' unit. ``None`` when
 * the target has no depth goal.
 */
export interface DepthLevelOption {
  level: DepthLevel;
  label: string;
  goalDepth?: number | null;
}

/**
 * The quality of one observing night.
 *
 * Parameters
 * ----------
 * night_id : `str`
 * The night, named for the local date on which it began.
 * targets : `list` [`NightTargetQuality`]
 * Each target imaged that night, those that need attention first.
 * needs_attention : `NeedsAttention`
 * The count and worst severity of the warnings of every target.
 * guiding : `GuidingNightSummary`
 * The guiding summary.
 * night_statements : `list` [`TargetStatement`]
 * Statements about the whole night that belong to no one target, such
 * as the focus drift (one focuser serves every target), in priority
 * order. They count in `needs_attention`.
 * focus_drift : `NightFocusDrift` or `None`
 * How star width changed with focuser temperature over the night's
 * luminance frames, with the refocus interval. ``None`` when the night
 * has no frames to fit; `notes` says why.
 * polar_alignment : `NightPolarAlignment` or `None`
 * The polar-alignment error that the field rotation shows. Always
 * labeled exploratory: no rule uses it. ``None`` when there is no
 * rotation data.
 * notes : `list` [`str`]
 * Remarks for the whole night, such as set-aside frames that are not
 * recorded per frame.
 * generated_at : `datetime`
 * When the review was worked out.
 */
export interface NightQuality {
  nightId: string;
  targets?: NightTargetQuality[];
  needsAttention: NeedsAttention;
  guiding: GuidingNightSummary;
  nightStatements?: TargetStatement[];
  focusDrift?: NightFocusDrift | null;
  polarAlignment?: NightPolarAlignment | null;
  notes?: string[];
  generatedAt?: string;
}

/**
 * What the stored star shapes say about one target.
 *
 * Parameters
 * ----------
 * target_id : `str`
 * The target.
 * scope : `str`
 * What was judged: ``"stack"`` (the stack's own numbers, when it has
 * them), ``"frames"`` (the median of the frames), ``"night"`` or
 * ``"frame_list"``.
 * frame_count : `int`
 * Frames with a stored elongation.
 * typical_elongation : `float` or `None`
 * The median elongation of those frames, the session's typical value.
 * `None` when no frame has one.
 * roundness : `ShapeVerdict`
 * Round or elongated: the frames against the equipment's own history,
 * a stack against the library's other stacks.
 * direction : `ShapeVerdict`
 * Whether the stretch points one way, and what that suggests.
 * standout : `ShapeVerdict`
 * Whether the stacker set frames aside as trailed, with
 * ``standout_frames`` listing them.
 * corners : `ShapeVerdict`
 * The corner and center widths. Always reported as not validated.
 * standout_frames : `list` [`StandoutFrame`]
 * The frames set aside as trailed, oldest first.
 * series : `list` [`FrameStarShape`]
 * Every frame with a stored elongation, oldest first, for a chart.
 * notes : `list` [`str`]
 * Anything that limited the review, such as a missing history.
 */
export interface StarShapeReview {
  targetId: string;
  scope: string;
  frameCount: number;
  typicalElongation?: number | null;
  roundness: ShapeVerdict;
  direction: ShapeVerdict;
  standout: ShapeVerdict;
  corners: ShapeVerdict;
  standoutFrames?: StandoutFrame[];
  series?: FrameStarShape[];
  notes?: string[];
}

/**
 * One recorded observing night and what data it has.
 *
 * Attributes
 * ----------
 * night_id : `str`
 * The night, named for the local date on which it began, such as
 * ``"2026-09-24"``. Pass it as ``session_id`` to the other history
 * questions.
 * night_date : `datetime.date`
 * The same date as a date.
 * targets_imaged : `list` [`str`]
 * Ids of the library targets with light frames from the active
 * equipment on this night, sorted. Empty when there are no frames.
 * frame_count : `int`
 * Light frames from the active equipment on this night.
 * has_frame_data : `bool`
 * Whether the night has light frames from the active equipment.
 * has_guiding_data : `bool`
 * Whether at least one guiding run is recorded for the night.
 * has_sky_data : `bool`
 * Whether at least one of the night's frames has a stored sky
 * background measurement. Sky brightness and transparency checks
 * need it.
 * has_ekos_record : `bool`
 * Whether an Ekos session record is stored for the night.
 */
export interface NightListEntry {
  nightId: string;
  nightDate: string;
  targetsImaged?: string[];
  frameCount?: number;
  hasFrameData?: boolean;
  hasGuidingData?: boolean;
  hasSkyData?: boolean;
  hasEkosRecord?: boolean;
}

/**
 * A slew that ended in tracking at a new place in the sky.
 *
 * Attributes
 * ----------
 * time : `float`
 * When the mount began tracking after the slew.
 * night_id : `str`
 * The observing night of the Ekos session it came from.
 * ra_deg, dec_deg : `float` or `None`
 * Where the mount pointed, in degrees. `None` when the position could
 * not be worked out; `note` says why.
 * target_id : `str` or `None`
 * The nearest library target inside the match radius. `None` when no
 * library target is that close.
 * separation_deg : `float` or `None`
 * How far the pointing is from `target_id`'s position, in degrees.
 * `None` when there is no matched target.
 * source : `str`
 * The id of the Ekos session record the change was read from.
 * note : `str` or `None`
 * Why a field is missing, in plain words. `None` when nothing is
 * missing.
 */
export interface TargetChange {
  time: number;
  nightId: string;
  raDeg?: number | null;
  decDeg?: number | null;
  targetId?: string | null;
  separationDeg?: number | null;
  source: string;
  note?: string | null;
}

/**
 * The state of the current observing session.
 *
 * Attributes
 * ----------
 * analyze_file, kstars_log_file : `str` or `None`
 * The files the status was read from.
 * as_of : `float`
 * Time of the latest record in the analyze file.
 * time_since_last_record_s : `float` or `None`
 * How long ago that was by the wall clock. A large value means Ekos
 * has stopped writing (or the file was not refreshed).
 * guider_state : `str` or `None`
 * The guider's latest state, such as ``"Guiding"``.
 * guider_state_since : `float` or `None`
 * When it entered that state.
 * declination_deg : `float` or `None`
 * The mount's latest declination.
 * temperature_c : `float` or `None`
 * The latest camera sensor temperature Ekos logged, in degrees C.
 * pier_side : `str` or `None`
 * The side of the pier the mount was on at the latest position
 * record: ``"East"`` or ``"West"``.
 * captures_completed, captures_aborted : `int`
 * Exposures that finished and exposures that were cancelled, in the
 * session this analyze file records.
 * dither_settings : `DitherSettings`
 * How the session has been dithering, worked out from the dithers
 * in the KStars log. These are observed values, not the Ekos setting.
 * unavailable : `list` [`str`]
 * Things the app cannot report from these logs, so a client does not
 * have to guess.
 * details : `dict` [`str`, `Any`]
 * The Ekos record sections the caller asked for (autofocus runs,
 * aborted captures, state events and so on), empty if none were.
 * recent_guiding : `GuidingWindowSummary`
 * Guiding accuracy over the requested window.
 * exposures : `list` [`ExposureSummary`]
 * The most recent finished exposures, oldest first.
 * excursions : `list` [`GuidingExcursion`]
 * Every excursion in the file.
 * dithers : `list` [`DitherEvent`]
 * Every dither in the KStars log.
 * last_autofocus_at : `float` or `None`
 * When the latest successful autofocus ended.
 * last_autofocus_temperature_c : `float` or `None`
 * The temperature at that time.
 * flags : `list` [`str`]
 * The session-level problems, one sentence each, most recent first.
 * plain_flags : `list` [`str`]
 * The same problems in everyday words, one sentence each. Their order
 * and count can differ from ``flags``.
 * plain_verdict : `str`
 * How the session is going, in one or two everyday sentences built from
 * ``plain_flags``. It is a rough reading of Ekos' own records.
 */
export interface LiveSessionStatus {
  analyze_file: string;
  kstars_log_file?: string | null;
  as_of: number;
  time_since_last_record_s?: number | null;
  guider_state?: string | null;
  guider_state_since?: number | null;
  declination_deg?: number | null;
  temperature_c?: number | null;
  pier_side?: string | null;
  captures_completed?: number;
  captures_aborted?: number;
  dither_settings?: DitherSettings;
  unavailable?: string[];
  details?: Record<string, any>;
  recent_guiding: GuidingWindowSummary;
  exposures?: ExposureSummary[];
  excursions?: GuidingExcursion[];
  dithers?: DitherEvent[];
  last_autofocus_at?: number | null;
  last_autofocus_temperature_c?: number | null;
  flags?: string[];
  plain_flags?: string[];
  plain_verdict?: string;
}

/**
 * The weather verdict, the enclosure and who may command the hardware.
 */
export interface SafetyStatus {
  /** The sections that were read. */
  sections?: string[];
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
  /** Agreement between this app's advice and what the incumbent did. */
  divergence?: Record<string, any> | null;
}

/**
 * The gain and read noise of a camera at one setting.
 */
export interface CameraNoiseSetting {
  /** The camera's name in the configuration. */
  cameraName: string;
  /** The camera's gain setting (an index, not electrons per ADU) or a DSLR's ISO, or None when it is not a number. */
  gain: number | null;
  /** The camera offset, or None when it is not a number. */
  offset: number | null;
  /** The binning, such as "1x1". */
  binning: string;
  /** Sensor temperature of the measurement, in degrees C. */
  temperatureC?: number | null;
  /** The conversion gain in electrons per ADU, or None when only read noise is recorded. */
  gainEPerAdu?: CameraNoiseValue | null;
  /** The read noise in electrons (RMS), or None when only the gain is recorded. */
  readNoise?: CameraNoiseValue | null;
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
 * ``counts``: one row per camera, setting and exposure (or filter).
 * groups : `list` [`dict`] or `None`
 * ``target_match``: the target's light frames grouped by filter, gain
 * and exposure, each with the darks, biases and flats that match.
 * lights : `list` [`dict`] or `None`
 * ``target_frames``: the target's light frames counted by telescope,
 * camera, gain, exposure and filter.
 * camera_totals : `list` [`dict`] or `None`
 * ``counts`` and ``match``: the frame totals of each camera.
 * matched_row_keys : `list` [`str`] or `None`
 * ``match``: the ``row_key`` of every counts row with the asked
 * settings.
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
  matched_row_keys?: string[] | null;
}

/**
 * How good one set of dark, bias or flat frames is.
 *
 * One model for all three kinds. The checks are `GateResult` records, the
 * same shape the stack's gates use, so a check that did not run
 * (``not_checked``) is never mistaken for one that passed. A set is judged
 * when it is asked for, from the numbers stored for each frame and the
 * current limits; nothing judged is stored.
 *
 * Attributes
 * ----------
 * kind : `str`
 * ``"dark"``, ``"bias"`` or ``"flat"``.
 * row_key : `str`
 * The key `CalibrationCatalog.query` gives the same set, so a display
 * can join the two. Two flat sets of different telescopes can share a
 * key.
 * camera, gain, offset, binning
 * The set's camera and settings.
 * temperature_slot_c : `float` or `None`
 * A dark's temperature slot.
 * exposure_s : `float` or `None`
 * A dark's exposure.
 * telescope, filter : `str` or `None`
 * A flat's telescope and filter.
 * frame_count : `int`
 * The files in the set.
 * unique_frame_count : `int`
 * The files with different pixels. Files not measured yet count as
 * unique.
 * measured_frame_count : `int`
 * The files whose numbers are stored. Flats are not measured file by
 * file, so this is 0 for them.
 * status : `str`
 * ``"good"`` (every check that ran passed), ``"warning"`` (one failed)
 * or ``"not_checked"`` (no check could run).
 * summary : `str`
 * One plain sentence: the first problem, or that none was found, or why
 * nothing was checked.
 * checks : `list` [`GateResult`]
 * One record per check.
 * frames_of_concern : `list` [`FrameConcern`]
 * The frames a check singled out, at most 25.
 * measurements : `dict` [`str`, `float` or `None`]
 * The numbers behind the checks, such as the mean level and the worst
 * zero share.
 * smoothing_sigma_pixels : `float` or `None`
 * For a flat set, the blur the stacker would apply to its master.
 */
export interface CalibrationSetHealth {
  kind: string;
  rowKey: string;
  camera: string;
  gain: number | null;
  offset: number;
  binning?: string | null;
  temperatureSlotC?: number | null;
  exposureS?: number | null;
  telescope?: string | null;
  filter?: string | null;
  frameCount: number;
  uniqueFrameCount: number;
  measuredFrameCount?: number;
  status: any;
  summary: string;
  checks?: GateResult[];
  framesOfConcern?: FrameConcern[];
  measurements?: Record<string, number | null>;
  smoothingSigmaPixels?: number | null;
}

/**
 * What one run of the dark and bias measuring job did.
 *
 * Attributes
 * ----------
 * frame_count : `int`
 * The frames the run looked at.
 * measured_count : `int`
 * Frames read, measured and stored.
 * unchanged_count : `int`
 * Frames skipped because their file has not changed since it was
 * measured.
 * unreadable_count : `int`
 * Frames that could not be read. The next run tries them again.
 * failed_count : `int`
 * Frames whose numbers could not be stored.
 * rows_stored : `int`
 * The new rows written to the quality store.
 * notes : `list` [`str`]
 * One plain sentence for each of the first failures.
 */
export interface CalibrationMeasurementReport {
  frameCount: number;
  measuredCount: number;
  unchangedCount: number;
  unreadableCount: number;
  failedCount: number;
  rowsStored: number;
  notes?: string[];
}

/**
 * The answer of ``jobs:query``.
 *
 * Only the fields that belong to the chosen ``detail`` are filled; the
 * rest stay `None`. The job, log line, run and warning entries have the
 * fields of the library's `JobSummary`, `JobLogLine`, `LineageRun` and
 * `JobWarning`.
 *
 * Attributes
 * ----------
 * detail : `str`
 * ``"summary"``, ``"full"``, ``"log_tail"``, ``"result"``,
 * ``"lineage"`` or ``"warnings"``.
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
 * target_id : `str` or `None`
 * ``detail="lineage"``: the target whose runs are listed.
 * runs_total, runs_shown : `int` or `None`
 * ``detail="lineage"``: how many runs the target has, and how many
 * are listed.
 * runs : `list` [`dict`] or `None`
 * ``detail="lineage"``: the runs, newest first.
 * warnings : `list` [`dict`] or `None`
 * ``detail="warnings"``: the warnings the job detected.
 * measurement_count : `int` or `None`
 * ``detail="warnings"``: how many quality measurements the job stored.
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
  jobs?: JobSummary[] | null;
  job?: JobSummary | null;
  log_lines?: JobLogLine[] | null;
  log_lines_total?: number | null;
  log_lines_shown?: number | null;
  input_metrics?: string | null;
  output_metrics?: string | null;
  target_id?: string | null;
  runs_total?: number | null;
  runs_shown?: number | null;
  runs?: LineageRun[] | null;
  warnings?: JobWarning[] | null;
  measurement_count?: number | null;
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
 * created_at, updated_at, completed_at : `str` or `None`
 * Local times without a time zone, as the app wrote them.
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
 * JSON data. `None` in a job list read without ``include=["metrics"]``.
 * log_file_path : `str` or `None`
 * The job's log file, when it wrote one. `None` in a job list read
 * without ``include=["metrics"]``.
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
 * One pipeline run that produced some of a target's data.
 *
 * Parameters
 * ----------
 * id : `str`
 * The run's id.
 * name : `str`
 * The run's name.
 * start_time, end_time : `str` or `None`
 * ISO 8601 times.
 * comment : `str`
 * A note about the run.
 * informed_by : `list` [`str`]
 * The ids of the runs this one followed from.
 * inputs_used : `int`
 * How many inputs the run used.
 */
export interface LineageRun {
  id: string;
  name: string;
  start_time?: string | null;
  end_time?: string | null;
  comment?: string;
  informed_by?: string[];
  inputs_used?: number;
}

/**
 * One warning a job detected.
 *
 * A warning is a stored quality measurement whose check failed. The row
 * keeps the number that was checked, the limit it was checked against and
 * the validation register entry that backs the limit.
 *
 * Parameters
 * ----------
 * pipeline : `str`
 * The pipeline that raised it: the first part of the metric name, such
 * as ``"stacking"`` or ``"photometry"``.
 * metric : `str`
 * The registered metric name, such as ``"stacking.gate_flat_noise"``.
 * subject : `str`
 * What the warning is about: the stack, exposure group or run.
 * subject_level : `str`
 * ``"frame"``, ``"stack"`` or ``"run"``.
 * target_id : `str` or `None`
 * The target the subject belongs to.
 * reason : `str`
 * One plain sentence saying what is wrong.
 * outcome : `str`
 * The check's outcome. Always ``"failed"``: only failed checks are
 * warnings.
 * value : `float` or `None`
 * The number that was checked, in the metric's unit. `None` when the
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
 * The row in the measurement table, for citing the warning.
 */
export interface JobWarning {
  pipeline: string;
  metric: string;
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
 * The short description of a target's current stack.
 *
 * It is read from the quality summary that the stacking stage saved with the
 * stack, so nothing is measured again.
 */
export interface StackSummary {
  target_id: string;
  kind?: any;
  stack_path?: string | null;
  job_id?: string | null;
  made_at: string;
  frames_submitted: number;
  frames_stacked: number;
  frames_skipped: number;
  skipped_reasons?: Record<string, any>[];
  frames_set_aside_before_stacking?: number | null;
  sessions?: Record<string, any>[];
  rejected_pixel_fraction?: number | null;
  star_width_px?: Record<string, any>;
  saturated_pixel_fraction?: number | null;
  zero_pixel_fraction?: number | null;
  exposure_groups?: Record<string, any>[];
  calibration_mismatches?: number;
}

/**
 * What one enhancement run (`processing.enhancement.run`) made.
 */
export interface PreviewRemakeResult {
  target_id: string;
  stack_path: string;
  preview_path: string;
  processed_fits_path?: string | null;
  steps_run?: string[];
  previous_pictures?: string[];
  stack_file_unchanged?: boolean;
  preview_settings?: PreviewSettingsRecord | null;
  color_preview_path?: string | null;
  color_preview_note?: string | null;
  kept_unchanged?: boolean;
}

/**
 * What a stack would do with its frames, made without stacking.
 *
 * The frame checks and the calibration choice are the ones the stack runs
 * (`frame_screening.screen_frames` and `batch_calibration`), so the answer
 * and the stack cannot disagree. Nothing is stacked, moved, stored or saved.
 */
export interface StackPrediction {
  target_id: string;
  kind: any;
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
  note?: string;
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
 * One frame that lies in a target's `_excluded` folder.
 *
 * The listing is read-only. Where the reason is known, it comes from the
 * first source that has it: the stored quality rows of the frame (which
 * carry the action taken), then the folder's `excluded_frames.json` file.
 */
export interface SetAsideFrameRecord {
  file: string;
  path: string;
  subjectId?: string | null;
  originalPath?: string | null;
  kind?: string | null;
  reason?: string;
  reasonSource: any;
  actionTaken?: string | null;
  exposureS?: number | null;
  captureSettingId?: number | null;
  movedAt?: string | null;
  camera?: string;
  filter?: string;
  date?: string;
  restorable?: boolean;
  restoreNote?: string;
}

/**
 * A frame, a typical frame of its session and one star in both.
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
 * The frame of the same session whose stored star elongation and sky
 * unevenness lie closest to the session's medians.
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
 * How many frames of the session could be a typical frame.
 * width, height : `int`
 * The size of the frames in pixels (both frames share one size), so a
 * picture drawn at another size can place the star. 0 when nothing was
 * found.
 */
export interface BlinkPair {
  found: boolean;
  reason?: string;
  path: string;
  typicalPath?: string | null;
  starX?: number | null;
  starY?: number | null;
  typicalStarX?: number | null;
  typicalStarY?: number | null;
  turned?: boolean;
  votes?: number;
  sessionFrameCount?: number;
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
  status: any;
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
 * Everything the star catalogs say about one star.
 *
 * Attributes
 * ----------
 * source : `str`
 * The catalog that named the star: ``"SIMBAD"`` or ``"Gaia DR3"``.
 * job_id : `str`
 * The job that matched the star. Empty when the stored star did not
 * record it.
 * sky : `astropy.coordinates.SkyCoord`
 * The catalog position. A Gaia position has ``obstime`` J2016.0 and,
 * when known, the proper motion. Move it to the epoch of our own
 * measurement before comparing the two.
 * aliases : `list` [`str`]
 * Other names of the star, most familiar first.
 * spectral_type : `str`, optional
 * The catalog spectral type, such as ``"A0V"``.
 * object_types : `list` [`str`]
 * The SIMBAD object type codes, such as ``["*", "**", "EB*"]``.
 * mag : `float`, optional
 * The catalog magnitude (lower is brighter), in `band`.
 * band : `str`, optional
 * ``"V"`` for SIMBAD or ``"G"`` for Gaia DR3.
 * b_minus_v : `float`, optional
 * The catalog color, blue magnitude minus visual magnitude.
 * gaia_source_id : `int`, optional
 * The Gaia DR3 source id.
 * reddening_ebv : `float`, optional
 * Gaia's dust reddening E(B-V), in magnitudes. Used only for the check
 * across all stars.
 * variability : `CatalogVariability`, optional
 * What the catalogs say about variability. `None` when no catalog was
 * asked.
 * quality : `CatalogMatch`, optional
 * How well the star matched its entry. `None` when not recorded.
 */
export interface CatalogValues {
  source: string;
  job_id: string;
  sky: SkyCoordJson;
  aliases?: string[];
  spectral_type?: string | null;
  object_types?: string[];
  mag?: number | null;
  band?: string | null;
  b_minus_v?: number | null;
  gaia_source_id?: number | null;
  reddening_ebv?: number | null;
  variability?: CatalogVariability | null;
  quality?: CatalogMatch | null;
}

/**
 * Whether one star's brightness changes, for one setup and filter.
 *
 * The indices are measured on the light curve of one setup and filter, so a
 * star seen with two setups has two of these records.
 */
export interface Variability {
  configuration_id?: string | null;
  filter?: string | null;
  point_count?: number;
  time_span_days?: number | null;
  score?: number | null;
  excess_scatter?: number | null;
  reduced_chi_square?: number | null;
  stetson_j?: number | null;
  coefficient_of_variation?: number | null;
  p_value?: number | null;
  p_value_method?: string | null;
  q_value?: number | null;
  q_family?: number | null;
  between_session_amplitude_mag?: number | null;
  between_session_significance?: number | null;
  periodogram?: Periodogram | null;
  transit_candidate?: TransitCandidate | null;
  reason?: string | null;
  notes?: string[];
}

/**
 * One star's spectrum from one Star Analyzer stack, with what it shows.
 *
 * A holder record: `data` is a specutils `Spectrum`, and the other fields
 * say where it came from, what it shows and how far to trust it.
 *
 * Attributes
 * ----------
 * data : `specutils.Spectrum`
 * The spectrum. ``data.spectral_axis`` holds the wavelengths in air, in
 * Angstroms (read them with ``.wavelength``). ``data.flux`` is
 * relative brightness, corrected for the camera's response and the
 * airmass, with no unit. ``data.uncertainty`` is the 1-sigma error bar
 * (`StdDevUncertainty`) of each sample. Neighboring samples share image
 * columns, so their errors are correlated. ``data.mask`` is `True`
 * where a sample is not to be used.
 * target_id : `str`
 * The target whose stack the spectrum came from.
 * configuration_id : `str`
 * The telescope and camera setup that took the frames.
 * filter : `str`
 * The filter in the light path, or an empty string for none.
 * job_id : `str`
 * The job that made this spectrum.
 * classification : `SpectrumClassification`
 * What the classifier concluded.
 * features : `astropy.table.QTable`
 * The named lines tested in the spectrum, one row per line (columns
 * below). ``features.meta["p_value_method"]`` says how the p-values
 * were made. A private column ``_flags`` holds today's per-line
 * warnings as comma-separated text.
 * calibration : `SpectrumCalibration`
 * How the wavelengths and the brightness were calibrated.
 * extraction : `SpectrumExtraction`
 * How the light was read off the image.
 * quality : `StellarSpectrumQuality`
 * How far to trust the spectrum.
 */
export interface StellarSpectrum {
  data: SpectrumJson;
  target_id: string;
  configuration_id: string;
  filter?: string;
  job_id: string;
  classification?: SpectrumClassification;
  features?: TableJson;
  calibration?: SpectrumCalibration;
  extraction?: SpectrumExtraction;
  quality?: StellarSpectrumQuality;
}

/**
 * One observation session's overall lifecycle state.
 *
 * `SUSPENDED` means an unsafe verdict halted advancement without ending
 * the night, since conditions may clear.
 */
export enum SessionStatus {
  PLANNED = "PLANNED",
  RUNNING = "RUNNING",
  SUSPENDED = "SUSPENDED",
  COMPLETED = "COMPLETED",
  ABORTED = "ABORTED"
}

/**
 * One placed, self-contained package instance within a session's queue.
 */
export interface QueuedObservationPackage {
  id: string;
  observationPackageId: string;
  targetId: string;
  exposureRequests?: ExposureRequest[];
  ditherConfig?: DitherConfig | null;
  minimumAltitudeDeg?: number | null;
  priority?: number;
  appliedPriorityBoost?: number;
  startTimeMode: StartTimeMode;
  requestedStartTime?: string | null;
  computedStartTime?: string | null;
  computedEndTime?: string | null;
  actualStartTime?: string | null;
  actualEndTime?: string | null;
  framesCaptured?: number;
  status?: QueueEntryStatus;
  statusDetail?: string;
}

/**
 * One specific, non-boolean reason a package could not be placed.
 */
export interface InfeasibilityReason {
  observationPackageId: string;
  reasonCode: InfeasibilityReasonCode;
  detail?: string;
}

/**
 * One comparison between a computed action and the delegated system.
 */
export interface DivergenceRecord {
  id: string;
  observationSessionId: string;
  queuedObservationPackageId?: string | null;
  capability: ObservatoryCapability;
  comparisonInputId: string;
  observedAt?: string;
  intendedValue: number;
  observedValue: number;
  /** Signed: intended minus observed, so systematic bias is distinguishable from symmetric noise. */
  divergenceMagnitude: number;
  divergenceUnit: string;
  /** The tolerance this comparison was evaluated against, so a later aggregate report can recompute e.g. 'within half tolerance' without re-deriving a value this record already used. */
  tolerance: number;
  withinTolerance: boolean;
  /** For PLATE_SOLVE_ALIGNMENT comparisons only: whether the underlying PointingCorrection converged within its iteration limit. None for every other capability, and for alignment comparisons recorded before this field existed. */
  converged?: boolean | null;
  detail?: string;
}

/**
 * One device fault, its bounded recovery attempts, and its outcome.
 */
export interface FaultRecord {
  id: string;
  deviceId: string;
  faultedState: DeviceSummaryState;
  faultDetail?: string;
  attempts?: RecoveryAttempt[];
  recovered?: boolean;
  escalatedToSafeState?: boolean;
}

/**
 * The outcome of one meridian-flip sequence for one queue entry.
 */
export interface MeridianFlipOutcome {
  id: string;
  queuedObservationPackageId: string;
  triggeredAt?: string;
  hourAngleAtTriggerDeg: number;
  flipCompleted?: boolean;
  realignAttempts?: number;
  residualPointingErrorArcsec?: number | null;
  guideReacquireAttempts?: number;
  resumed?: boolean;
  failureDetail?: string | null;
}

/**
 * The progress of a whole session.
 *
 * Parameters
 * ----------
 * session_id : `str`
 * The session.
 * entries : `list` [`EntryProgress`]
 * One per queue entry, in queue order.
 * imaging_now_entry_id : `str` or `None`
 * The entry being imaged now, or `None`.
 * run_state : `RunState`
 * Where the session stands.
 * as_of : `datetime`
 * When the counts were made (UTC).
 */
export interface SessionProgress {
  sessionId: string;
  entries?: EntryProgress[];
  imagingNowEntryId?: string | null;
  runState: RunState;
  asOf?: string;
}

/**
 * A package-level dithering cadence, applied across a package's run.
 */
export interface DitherConfig {
  enabled?: boolean;
  everyNFrames?: number;
  pixels?: number;
}

/**
 * Where an observation package stands in the package library.
 */
export enum PackageStatus {
  PLANNED = "PLANNED",
  SUGGESTED = "SUGGESTED",
  COMPLETE = "COMPLETE"
}

/**
 * Why the library suggested a package, kept with the package.
 *
 * The suggestion refresh (`ObservationPlanning.refresh_suggestions`) fills
 * these fields in. A package the user promoted keeps them, so the refresh
 * does not suggest it again.
 */
export interface PackageSuggestion {
  /** "rule": a quality rule asked for more frames. "ranking": tonight's ranking picked it. */
  sourceKind: any;
  /** The rule that made the suggestion, if any. */
  ruleName?: string;
  /** Names what the suggestion came from, so a repeat is not added twice. */
  sourceKey?: string;
  /** The reason, in plain words. */
  reason?: string;
  /** How sure the library is, for example measured or design_estimate. */
  confidence?: string;
  /** A short code for the evidence. A dismissal lasts until it changes. */
  evidenceFingerprint?: string;
  /** For a ranking suggestion: the use it ranks for (imaging, photometry or spectroscopy). */
  rankingUse?: string;
  /** For a ranking suggestion: the observing night it is for. It expires after that night. */
  observingNightId?: string | null;
  /** The evidence fingerprint when the whole package was dismissed. Empty: not dismissed. */
  dismissedFingerprint?: string;
  /** Rows the user dismissed one at a time. */
  dismissedRows?: DismissedRow[];
  createdAt?: string;
  updatedAt?: string;
}

/**
 * What happened to a suggestion or to a package the refresh looked at.
 */
export enum SuggestionEvent {
  CREATED = "created",
  UPDATED = "updated",
  DELETED = "deleted",
  DISMISSED = "dismissed",
  UNDISMISSED = "undismissed",
  COMPLETED = "completed",
  REOPENED = "reopened",
  PROMOTED = "promoted"
}

/**
 * The role of a requested exposure within an observation package.
 */
export enum FrameType {
  LIGHT = "LIGHT",
  DARK = "DARK",
  FLAT = "FLAT",
  BIAS = "BIAS"
}

/**
 * One capture job of the plan, with its fields in Ekos order.
 */
export interface SequenceRow {
  /** The queue entry the job comes from. */
  entryId: string;
  targetId: string;
  /** LIGHT, DARK, FLAT or BIAS. */
  frameType: string;
  fields?: SequenceField[];
}

/**
 * The dithering of one queue entry, as the two Ekos settings it needs.
 */
export interface SequenceDitherRow {
  entryId: string;
  sizePixels: number;
  sizeEkosScreen?: string;
  everyNFrames: number;
  frequencyEkosScreen?: string;
}

/**
 * What a statement is.
 *
 * `WARNING` is about data already taken. `RECOMMENDATION` is about the
 * next session. `CONSTRAINT` states a limit of the equipment and gives no
 * advice. `INSUFFICIENT_DATA` says what is missing and how to get it.
 * `RESULT` states what a star's science result is (for example its
 * spectral type) with the number behind it, and asks for nothing.
 */
export enum StatementKind {
  WARNING = "warning",
  RESULT = "result",
  RECOMMENDATION = "recommendation",
  CONSTRAINT = "constraint",
  INSUFFICIENT_DATA = "insufficient_data"
}

/**
 * How much attention a warning needs.
 *
 * `INFO` states a finding with nothing to do. `ADVICE` suggests a change
 * that would improve results. `WARNING` names a problem that makes the
 * data unreliable or the equipment misconfigured. The per-night analyses
 * use the same scale for their statements.
 */
export enum Severity {
  INFO = "info",
  ADVICE = "advice",
  WARNING = "warning"
}

/**
 * The kind of change a warning or recommendation asks for.
 *
 * There is no hardware class: the library never advises a purchase.
 */
export enum ActionClass {
  CAPTURE_SETTINGS = "capture_settings",
  SCHEDULING = "scheduling",
  CALIBRATION = "calibration",
  DATA_SELECTION = "data_selection",
  SESSION_PROCEDURE = "session_procedure",
  ADJUSTMENT = "adjustment"
}

/**
 * The typed values a recommendation proposes.
 *
 * At least one field must be set. Each value must be one the equipment
 * allows; the code that builds the statement checks that, not this model.
 *
 * Parameters
 * ----------
 * exposure_s : `float` or `None`
 * Exposure time of one frame, in seconds.
 * frame_count : `int` or `None`
 * How many frames to take.
 * gain : `int` or `None`
 * The camera's gain setting.
 * offset : `int` or `None`
 * The camera's offset.
 * binning : `int` or `None`
 * The binning factor.
 * filter_name : `str` or `None`
 * The filter to use.
 * dither_every_frames : `int` or `None`
 * Dither after this many frames.
 * refocus_every_degc : `float` or `None`
 * Refocus after the focuser temperature changes by this many degrees
 * Celsius.
 * window_start : `datetime` or `None`
 * Start of a good observing window.
 * window_end : `datetime` or `None`
 * End of a good observing window.
 * calibration_frame_type : `str` or `None`
 * ``"dark"``, ``"flat"`` or ``"bias"`` for a calibration action.
 * note : `str` or `None`
 * A short plain-language detail that fits no other field.
 */
export interface ProposedAction {
  exposureS?: number | null;
  frameCount?: number | null;
  gain?: number | null;
  offset?: number | null;
  binning?: number | null;
  filterName?: string | null;
  ditherEveryFrames?: number | null;
  refocusEveryDegc?: number | null;
  windowStart?: string | null;
  windowEnd?: string | null;
  calibrationFrameType?: string | null;
  note?: string | null;
}

/**
 * What a proposed action is expected to do.
 *
 * Parameters
 * ----------
 * noise_change_fraction : `float` or `None`
 * Expected change in stack noise as a fraction. A fall of 29% is -0.29.
 * efficiency_change : `float` or `None`
 * Expected change in efficiency (a number from 0 to 1).
 * effective_time_added_s : `float` or `None`
 * Effective exposure time the action adds, in seconds.
 * wall_clock_s : `float` or `None`
 * Time on the clock the action takes, with downloads, dithers and
 * autofocus, in seconds.
 * description : `str`
 * The effect in one plain sentence.
 */
export interface ExpectedEffect {
  noiseChangeFraction?: number | null;
  efficiencyChange?: number | null;
  effectiveTimeAddedS?: number | null;
  wallClockS?: number | null;
  description: string;
}

/**
 * How well a rule is backed, in the evidence status labels.
 *
 * A design estimate is shown to the user as tentative.
 */
export enum Confidence {
  MEASURED = "measured",
  PARTLY_MEASURED = "partly_measured",
  DESIGN_ESTIMATE = "design_estimate"
}

/**
 * Says that a ticked checklist item has come back.
 *
 * Parameters
 * ----------
 * item_id : `str`
 * The checklist item that was ticked.
 * ticked_at : `datetime`
 * When the user ticked it.
 * reason : `str`
 * Why it came back, such as "stars still 28% wider on Oct 15".
 */
export interface ChecklistReturn {
  itemId: string;
  tickedAt: string;
  reason: string;
}

/**
 * What was taken with one capture setting.
 *
 * Parameters
 * ----------
 * capture_setting : `CaptureSetting`
 * The setting.
 * frames_taken : `int`
 * How many frames were taken.
 * nights : `int`
 * On how many nights.
 * frames_set_aside : `int`
 * How many frames were set aside (for example, clouded or trailed).
 * captured_s : `float`
 * Exposure time captured, in seconds.
 * weight_effective_s : `float` or `None`
 * The weighted effective time the stacker reports, in seconds.
 * ``None`` when no stack has been made.
 * efficiency_effective_s : `float` or `None`
 * Efficiency times the captured time, in seconds. ``None`` when
 * efficiency cannot be found.
 * loss_account : `LossAccount` or `None`
 * Where the time went. ``None`` when it cannot be built.
 * science_goal : `ScienceGoal` or `None`
 * The goal this setting's efficiency is judged for (user decision, issue
 * #95,
 * 2026-10-24: the goal is chosen for each capture setting). ``None``
 * when the summary was built without one.
 */
export interface CaptureSettingSummary {
  captureSetting: CaptureSetting;
  framesTaken: number;
  nights: number;
  framesSetAside: number;
  capturedS: number;
  weightEffectiveS?: number | null;
  efficiencyEffectiveS?: number | null;
  lossAccount?: LossAccount | null;
  scienceGoal?: ScienceGoal | null;
}

/**
 * A first capture setting for a target with no frames yet.
 *
 * It is always a starting point, never a result.
 *
 * Parameters
 * ----------
 * capture_setting : `CaptureSetting` or `None`
 * The setting the numbers are for, when it is known.
 * exposure_s : `float` or `None`
 * Exposure long enough that sky noise dominates read noise, in
 * seconds. ``None`` when it cannot be computed.
 * exposure_reason : `str`
 * How it was found, or why it was not computed.
 * clipping_cap_s : `float` or `None`
 * The longest exposure that keeps the target and bright stars from
 * clipping, in seconds. ``None`` is "not computed".
 * clipping_cap_reason : `str`
 * How it was found, or why it was not computed.
 * confidence : `Confidence`
 * How well the method is backed.
 */
export interface StartingPoint {
  captureSetting?: CaptureSetting | null;
  exposureS?: number | null;
  exposureReason: string;
  clippingCapS?: number | null;
  clippingCapReason: string;
  confidence: Confidence;
}

/**
 * One check of a forecast against the stack that followed it.
 *
 * Parameters
 * ----------
 * stack_run_id : `str` or `None`
 * The stack run the measured change comes from.
 * forecast_when_planned : `ForecastedChange`
 * The forecast made when the session was planned.
 * forecast_given_frames_taken : `ForecastedChange`
 * The forecast again, using the frames actually taken.
 * measured : `ForecastedChange`
 * The change that was measured.
 * weighting_mode : `str`
 * The frame weighting the stack run used, such as ``"equal"``.
 * paired : `bool`
 * Whether the tolerance is paired (the two stacks measured in the same
 * apertures) or unpaired.
 * outcome : `ForecastOutcome`
 * Whether the gain arrived as forecast.
 * reason : `str`
 * Why it fell short or could not be checked. Required unless the gain
 * arrived as forecast.
 * evidence : `list` [`MeasurementReference`]
 * The measurements the check used.
 * basis : `ForecastBasis`
 * Whether the check compared two library stacks (``later_stack``) or an
 * earlier-nights subset with the library stack
 * (``earlier_nights_subset``).
 */
export interface ForecastCheck {
  stackRunId?: string | null;
  forecastWhenPlanned: ForecastedChange;
  forecastGivenFramesTaken: ForecastedChange;
  measured: ForecastedChange;
  weightingMode: string;
  paired: boolean;
  outcome: ForecastOutcome;
  reason?: string;
  evidence?: MeasurementReference[];
  basis?: ForecastBasis;
}

/**
 * Notable science results already made from a target's data.
 *
 * Planning uses these to raise the priority of a target whose data has
 * already produced something worth following up.
 *
 * Parameters
 * ----------
 * variable_star_candidate_count : `int`
 * Variable star candidates the photometry run found. Read from the
 * stored measurement ``photometry.variable_candidate_count``.
 * asteroid_candidate_count : `int`
 * Asteroid candidates the detection run found.
 * confirmed_asteroid_candidate_count : `int`
 * Asteroid candidates that match a known orbit.
 */
export interface ScienceOutcomeSummary {
  variableStarCandidateCount?: number;
  asteroidCandidateCount?: number;
  confirmedAsteroidCandidateCount?: number;
}

/**
 * One context measurement of the target, shown beside the statements.
 *
 * A context metric explains other results (the sensor temperature, how a
 * stack was made, how many stars a solve matched). It drives no rule, so
 * the report shows it here instead.
 *
 * Parameters
 * ----------
 * metric : `str`
 * The registered metric name.
 * level : `str`
 * ``"frame"``, ``"stack"`` or ``"run"``.
 * value : `float` or `None`
 * The value of the newest row of this metric for the capture setting.
 * ``None`` when that row was not measured.
 * unit : `str`
 * The unit of the metric.
 * capture_setting_id : `int` or `None`
 * The capture setting the value belongs to. ``None`` when the rows
 * belong to no single setting.
 * row_count : `int`
 * How many stored rows of this metric and setting there are.
 * row_id : `int`
 * The row the value comes from, so the reading is also a reference.
 */
export interface ContextReading {
  metric: string;
  level: string;
  value?: number | null;
  unit?: string;
  captureSettingId?: number | null;
  rowCount?: number;
  rowId?: number | null;
}

/**
 * The ranked candidates of one use.
 *
 * Parameters
 * ----------
 * use : `RankedUse`
 * The use.
 * gain_description : `str`
 * What the gain means for this list, in one sentence.
 * candidates : `list` [`RankedCandidate`]
 * Ranked targets first (best first), then stopped ones at zero, then new
 * targets and those with no forecast, which are not ranked.
 */
export interface RankedList {
  use: RankedUse;
  gainDescription: string;
  candidates?: RankedCandidate[];
}

/**
 * The sky the ranking assumed, labeled as a model.
 *
 * Parameters
 * ----------
 * at : `datetime`
 * The time the sky is for.
 * moon_altitude_deg : `float` or `None`
 * The Moon's altitude at the site, in degrees (negative is below the
 * horizon). ``None`` when it could not be worked out.
 * moon_illumination_fraction : `float` or `None`
 * The lit fraction of the Moon's disc, from 0 to 1.
 * settings : `list` [`SkySettingSummary`]
 * The models that were fitted, one for each equipment setting.
 * unavailable : `list` [`str`]
 * One sentence for each equipment setting that has no model, with the
 * reason. A target of such a setting is ranked from its own frames' sky
 * and says so.
 * model_derived : `bool`
 * Always true: the values come from a model, not a measurement.
 * extinction_note : `str`
 * Says that atmospheric extinction is not modeled separately.
 * confidence : `Confidence`
 * Always ``design_estimate`` (shown as tentative).
 * register_entry : `str`
 * The validation register entry behind the model.
 */
export interface TonightSkyModel {
  at: string;
  moonAltitudeDeg?: number | null;
  moonIlluminationFraction?: number | null;
  settings?: SkySettingSummary[];
  unavailable?: string[];
  modelDerived?: boolean;
  extinctionNote?: string;
  confidence?: Confidence;
  registerEntry?: string;
}

/**
 * The plain depth levels a person can choose.
 */
export enum DepthLevel {
  QUICK_LOOK = "quick_look",
  GOOD = "good",
  DEEP = "deep"
}

/**
 * Where an image stands against its chosen level.
 *
 * ``no_depth_goal`` means the kind of object has no depth goal.
 * ``not_stacked`` means the target has no library stack.
 * ``depth_not_measured`` means the stack has no usable depth. ``reached``
 * means the depth meets the chosen
 * level. ``below_goal`` means it does not, and ``time_to_goal_s`` may say
 * how long it would take. ``will_not_help`` means more frames will not
 * reach the level.
 */
export enum DepthGoalState {
  NO_DEPTH_GOAL = "no_depth_goal",
  NOT_STACKED = "not_stacked",
  DEPTH_NOT_MEASURED = "depth_not_measured",
  REACHED = "reached",
  BELOW_GOAL = "below_goal",
  WILL_NOT_HELP = "will_not_help"
}

/**
 * Which measured depth a kind of object is judged by.
 */
export enum DepthKind {
  POINT_SOURCE = "point_source",
  SURFACE_BRIGHTNESS = "surface_brightness"
}

/**
 * Whether "take N more" may be shown for a target, and on what footing.
 *
 * ``not_checked`` hides the count. ``provisional`` shows it after a check
 * made from frames already taken agreed; the next real stack confirms or
 * withdraws it. ``confirmed`` shows it after a check of two library stacks
 * agreed.
 */
export enum RecommendedAdditionalFramesStatus {
  NOT_CHECKED = "not_checked",
  PROVISIONAL = "provisional",
  CONFIRMED = "confirmed"
}

/**
 * What one target's frames of a night were worth.
 *
 * Parameters
 * ----------
 * target_id : `str`
 * The target.
 * goal : `ScienceGoal`
 * The goal that holds most of the target's captured time. The goal is
 * chosen for each capture setting (issue #95), so when the settings
 * differ, each ``capture_settings`` entry states its own goal.
 * frames_taken : `int`
 * Frames of the night, kept and set aside.
 * frames_set_aside : `int`
 * Frames the stacker set aside.
 * captured_s : `float`
 * Exposure time of all frames taken, in seconds.
 * efficiency_effective_s : `float` or `None`
 * The effective time of the kept frames, in seconds. ``None`` when no
 * frame could be assessed.
 * capture_settings : `list` [`CaptureSettingSummary`]
 * One summary for each capture setting used that night.
 * loss_account : `LossAccount` or `None`
 * Where the night's time went. ``None`` when no reference was
 * available; `notes` says why.
 * statements : `list` [`TargetStatement`]
 * Warnings and notes from the night's measurements, in priority order.
 * needs_attention : `NeedsAttention`
 * The count and worst severity of the warnings.
 * notes : `list` [`str`]
 * Remarks, such as a setting with no reference or frames that could not
 * be assessed.
 */
export interface NightTargetQuality {
  targetId: string;
  goal: ScienceGoal;
  framesTaken: number;
  framesSetAside: number;
  capturedS: number;
  efficiencyEffectiveS?: number | null;
  captureSettings?: CaptureSettingSummary[];
  lossAccount?: LossAccount | null;
  statements?: TargetStatement[];
  needsAttention: NeedsAttention;
  notes?: string[];
}

/**
 * How the night's guiding went, in a few numbers.
 *
 * Parameters
 * ----------
 * available : `bool`
 * Whether the night has guiding data to summarize.
 * reason : `str`
 * Why it is not available. Empty when it is.
 * statements : `list` [`TargetStatement`]
 * What the guiding analysis says about the night: its warnings,
 * advice and missing-data notes. Each names its rule.
 * rms_per_axis_arcsec : `float` or `None`
 * The robust guiding error per axis, in arcseconds.
 * expected_star_widening_fraction : `float` or `None`
 * How much that error widens a star, as a fraction of its width.
 * lost_fraction : `float` or `None`
 * The share of guide frames lost.
 * excursion_count : `int` or `None`
 * Samples with an error far beyond the limit.
 * runs : `list` [`GuidingRunPerformance`]
 * The guiding runs of the night, with the error of each, so the stretches
 * where guiding failed can be seen.
 */
export interface GuidingNightSummary {
  available: boolean;
  reason?: string;
  statements?: TargetStatement[];
  rmsPerAxisArcsec?: number | null;
  expectedStarWideningFraction?: number | null;
  lostFraction?: number | null;
  excursionCount?: number | null;
  runs?: GuidingRunPerformance[];
}

/**
 * How star width followed the focuser temperature over a night.
 *
 * This is the plain form of the focus drift fit (`fit_focus_drift`), kept
 * here so the model layer imports no analytics code.
 *
 * Parameters
 * ----------
 * status : `str`
 * ``"drift_found"``, ``"no_drift_detected"`` or ``"insufficient_data"``.
 * reason : `str`
 * Why, in one sentence.
 * slope_px_per_degc, slope_error_px_per_degc : `float` or `None`
 * Pixels of width added per degree Celsius once the star is well out of
 * focus, and its error (see `FocusDriftResult` for how the fit finds it).
 * best_focus_width_px : `float` or `None`
 * The star width at best focus, in pixels.
 * allowed_width_increase_fraction : `float`
 * How much widening the rule accepts before a refocus.
 * refocus_interval_degc, interval_tolerance_degc : `float` or `None`
 * Refocus after this much temperature change, and its tolerance.
 * interval_resolvable : `bool` or `None`
 * Whether one frame's width error is small enough to see the limit.
 * frames_used, segments_used : `int`
 * Frames and autofocus segments in the fit.
 * temperature_change_degc : `float` or `None`
 * The temperature range the fit covers.
 * evidence : `list` [`MeasurementReference`]
 * The rows the fit used.
 */
export interface NightFocusDrift {
  status: string;
  reason: string;
  slopePxPerDegc?: number | null;
  slopeErrorPxPerDegc?: number | null;
  bestFocusWidthPx?: number | null;
  allowedWidthIncreaseFraction?: number | null;
  refocusIntervalDegc?: number | null;
  intervalToleranceDegc?: number | null;
  intervalResolvable?: boolean | null;
  framesUsed?: number;
  segmentsUsed?: number;
  temperatureChangeDegc?: number | null;
  evidence?: MeasurementReference[];
}

/**
 * The polar-alignment error that the field rotation of a night shows.
 *
 * This is the plain form of `PolarAlignmentEstimate`. It is exploratory:
 * its input metric is exploratory and no rule uses it.
 *
 * Parameters
 * ----------
 * exploratory : `bool`
 * Always true.
 * kind : `str`
 * ``"fit"``, ``"lower_bound"`` or ``"insufficient_data"``.
 * total_error_arcmin : `float` or `None`
 * The angle between the mount's polar axis and the pole, in arcminutes
 * (the least it can be, for a lower bound).
 * altitude_error_arcmin, azimuth_error_arcmin : `float` or `None`
 * The two parts, only for a fit.
 * uncertainty_arcmin : `float` or `None`
 * One standard error of the total, only for a fit.
 * hour_angle_span_deg : `float` or `None`
 * The widest hour-angle span of any guiding run.
 * sample_count : `int`
 * Frames used.
 * reason : `str`
 * Why the kind is what it is.
 */
export interface NightPolarAlignment {
  exploratory?: boolean;
  kind: string;
  totalErrorArcmin?: number | null;
  altitudeErrorArcmin?: number | null;
  azimuthErrorArcmin?: number | null;
  uncertaintyArcmin?: number | null;
  hourAngleSpanDeg?: number | null;
  sampleCount?: number;
  reason: string;
}

/**
 * One plain verdict with the numbers behind it.
 *
 * Parameters
 * ----------
 * state : `str`
 * The verdict's state, one of `VERDICT_STATES`.
 * sentence : `str`
 * One short sentence in plain English, for the screen.
 * numbers : `dict` [`str`, `float` or `None`]
 * The numbers the sentence rests on, by name.
 */
export interface ShapeVerdict {
  state: string;
  sentence: string;
  numbers?: Record<string, number | null>;
}

/**
 * A frame the stacker's set-aside check set aside for stretched stars.
 *
 * The review lists it as the set-aside check decided; it does not judge the
 * frame again.
 *
 * Parameters
 * ----------
 * path : `str`
 * The frame's path before it was set aside (its path now when that is
 * not known).
 * timestamp : `float` or `None`
 * When the frame was taken, in seconds since the Unix epoch.
 * elongation : `float` or `None`
 * The frame's stored elongation, when there is one.
 * reason : `str`
 * The set-aside check's sentence saying what it measured.
 */
export interface StandoutFrame {
  path: string;
  timestamp?: number | null;
  elongation?: number | null;
  reason?: string;
}

/**
 * The stored star-shape numbers of one frame (or of one stack).
 *
 * Parameters
 * ----------
 * path : `str`
 * The frame's path, or the stack's subject id.
 * timestamp : `float` or `None`
 * When the frame was taken, in seconds since the Unix epoch. `None`
 * for a stack.
 * elongation : `float` or `None`
 * Long axis divided by short axis (1 is round).
 * angle_deg : `float` or `None`
 * Direction of the long axis, from 0 up to but not including 180
 * degrees.
 * direction_coherence : `float` or `None`
 * From 0 (the stars point every which way) to 1 (they all point the
 * same way), from the stored coherence measurement.
 * center_width_px : `float` or `None`
 * Median star width at the center of the field, in pixels.
 * corner_widths_px : `dict` [`str`, `float`]
 * Median star width in each corner, in pixels, by corner name.
 * elongation_row_id : `int` or `None`
 * The id of the stored elongation row, so a statement can cite it.
 * standout : `bool`
 * Whether the stacker set this frame aside as trailed.
 */
export interface FrameStarShape {
  path: string;
  timestamp?: number | null;
  elongation?: number | null;
  angleDeg?: number | null;
  directionCoherence?: number | null;
  centerWidthPx?: number | null;
  cornerWidthsPx?: Record<string, number>;
  elongationRowId?: number | null;
  standout?: boolean;
}

/**
 * How a session has been dithering, as seen in the KStars log.
 *
 * Attributes
 * ----------
 * dither_count, failed_count : `int`
 * Dithers started, and how many gave up.
 * last_amplitude_px, median_amplitude_px : `float` or `None`
 * The latest and the typical requested move, in guide-camera pixels.
 * exposures_per_dither : `float` or `None`
 * Finished exposures divided by dithers: roughly how many frames
 * between dithers. `None` with no dithers.
 */
export interface DitherSettings {
  dither_count?: number;
  failed_count?: number;
  last_amplitude_px?: number | null;
  median_amplitude_px?: number | null;
  exposures_per_dither?: number | null;
}

/**
 * Guiding accuracy over a recent stretch of time.
 *
 * Attributes
 * ----------
 * window_s : `float`
 * The length of the stretch, ending at the latest record.
 * sample_count : `int`
 * Guiding measurements inside it.
 * ra_rms_arcsec, dec_rms_arcsec, total_rms_arcsec : `float` or `None`
 * Root-mean-square guide error along RA, along Dec, and combined.
 * `None` when there are no samples.
 */
export interface GuidingWindowSummary {
  window_s: number;
  sample_count: number;
  ra_rms_arcsec?: number | null;
  dec_rms_arcsec?: number | null;
  total_rms_arcsec?: number | null;
}

/**
 * One finished exposure and how guiding behaved during it.
 *
 * Attributes
 * ----------
 * frame_name : `str`
 * The saved file's name.
 * completed_at : `float`
 * When the exposure finished.
 * exposure_s : `float`
 * Its length.
 * star_count : `int`
 * Stars Ekos found in the frame.
 * half_flux_radius_px : `float` or `None`
 * Median star half-flux radius, in pixels.
 * eccentricity : `float` or `None`
 * Median star eccentricity (0 is round).
 * guide_rms_first_seconds_arcsec : `float` or `None`
 * Guide error (total, root-mean-square) in the first stretch of the
 * exposure, where a dither's after-effects show.
 * guide_rms_rest_arcsec : `float` or `None`
 * Guide error over the rest of the exposure.
 * follows_dither : `bool`
 * Whether a dither finished shortly before this exposure began.
 * flags : `list` [`str`]
 * One sentence per problem found. Empty for a clean frame.
 * plain_flags : `list` [`str`]
 * The same problems in everyday words, one sentence each, in the same
 * order as ``flags``.
 */
export interface ExposureSummary {
  frame_name: string;
  completed_at: number;
  exposure_s: number;
  star_count: number;
  half_flux_radius_px?: number | null;
  eccentricity?: number | null;
  guide_rms_first_seconds_arcsec?: number | null;
  guide_rms_rest_arcsec?: number | null;
  follows_dither?: boolean;
  flags?: string[];
  plain_flags?: string[];
}

/**
 * A stretch where the guide error ran far above its normal level.
 *
 * Attributes
 * ----------
 * started_at, ended_at : `float`
 * First and last measurement of the excursion.
 * peak_error_arcsec : `float`
 * The largest total guide error inside it.
 * axis : `str`
 * ``"RA"`` or ``"Dec"``, whichever carried the larger error.
 * kind : `str`
 * ``"jump"`` if the error arrived at full size in one step (the
 * field moved suddenly), ``"drift"`` if it built up over time.
 * drift_rate_arcsec_per_s : `float` or `None`
 * How fast the error grew along that axis, from a straight-line fit.
 * `None` with fewer than three measurements.
 * matches_stopped_ra_axis : `bool` or `None`
 * For an RA excursion: whether the drift rate is within 25% of the
 * rate a motionless mount drifts at the current declination
 * (15.04 arcsec per second times the cosine of the declination).
 * `None` for Dec excursions or when the declination is unknown.
 * reacquire_count : `int`
 * How many times the guider re-locked during the excursion.
 */
export interface GuidingExcursion {
  started_at: number;
  ended_at: number;
  peak_error_arcsec: number;
  axis: string;
  kind?: string;
  drift_rate_arcsec_per_s?: number | null;
  matches_stopped_ra_axis?: boolean | null;
  reacquire_count?: number;
}

/**
 * One dither, read from the KStars log.
 *
 * Attributes
 * ----------
 * timestamp : `float`
 * When the dither began.
 * amplitude_px : `float`
 * The requested move, in guide-camera pixels.
 * succeeded : `bool` or `None`
 * `True` if the guide star reached its new position, `False` if the
 * guider gave up after its allowed tries, `None` if the log ends
 * before the dither does.
 * settle_s : `float` or `None`
 * The wait the guider applied after the move, before the next
 * exposure could start.
 * duration_s : `float` or `None`
 * Time from the start of the dither to its completion message.
 */
export interface DitherEvent {
  timestamp: number;
  amplitude_px: number;
  succeeded?: boolean | null;
  settle_s?: number | null;
  duration_s?: number | null;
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
 * What made a stack's preview picture (its settings record file).
 */
export interface PreviewSettingsRecord {
  made_at: string;
  settings_used: PreviewSettingsUsed;
  steps_run?: string[];
  custom?: boolean;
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
  fwhmPx: number;
  weightedFwhmPx: number;
  roundness: number;
  quality: number;
  backgroundLevel: number;
  starCount: number;
  homography: number[];
  dx: number;
  dy: number;
  rotationDeg: number;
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
 * What the catalogs say about the star being a variable star.
 *
 * This describes the catalogs' records, not the sky: a star that no catalog
 * lists may still vary.
 *
 * Attributes
 * ----------
 * verdict : `KnownVariability`
 * The combined answer of SIMBAD, Gaia DR3 and VSX.
 * catalogs : `list` [`str`]
 * The catalogs that were asked (any of ``"SIMBAD"``, ``"Gaia DR3"``,
 * ``"VSX"``).
 * gaia_flag : `str`, optional
 * Gaia's own flag (``"VARIABLE"``, ``"CONSTANT"``, ``"NOT_AVAILABLE"``
 * or ``"NO_GAIA_MATCH"``), `None` when Gaia was never asked.
 * vsx : `VsxEntry`, optional
 * The VSX entry, `None` when VSX was never asked or lists no such star.
 */
export interface CatalogVariability {
  verdict: KnownVariability;
  catalogs?: string[];
  gaia_flag?: string | null;
  vsx?: VsxEntry | null;
}

/**
 * How well the star matched its catalog entry.
 *
 * Attributes
 * ----------
 * separation : `astropy.coordinates.Angle`
 * The distance between where our plate solution put the star and where
 * the catalog says it is. A large value means a poor match.
 * matched_via : `str`, optional
 * ``"simbad"`` or ``"gaia"``.
 * is_ambiguous : `bool`
 * True when two or more catalog entries sat close to the star and the
 * brightest was chosen.
 */
export interface CatalogMatch {
  separation: QuantityJson;
  matched_via?: string | null;
  is_ambiguous?: boolean;
}

/**
 * The result of searching a star's brightness for repeating cycles.
 *
 * A periodogram tests many possible repeat lengths (periods) against the
 * brightness history and reports which one fits best.
 */
export interface Periodogram {
  best_period_days?: number;
  power?: number;
  false_alarm_probability?: number;
  verdict?: string;
  notes?: string[];
  cycles_observed?: number | null;
  searched_min_period_days?: number | null;
  searched_max_period_days?: number | null;
  shuffle_count?: number | null;
  null_block_length?: number | null;
  family_wise_false_alarm_probability?: number | null;
  searches_in_family?: number | null;
  uncorrected_verdict?: string;
  verdict_checks?: GateResult[];
  unconfirmed?: boolean;
}

/**
 * What the classifier concluded about a star's spectrum.
 *
 * A value that is `None` was not measured; `reason` says why when that is
 * worth saying.
 *
 * Attributes
 * ----------
 * spectral_type : `str` or `None`
 * The spectral type found from this star's own spectrum, such as
 * ``"K2"``. It is not the catalog's type.
 * spectral_type_range : `tuple` [`str`, `str`] or `None`
 * The two types that bound the 68% range of the type (best guess
 * within one standard deviation), earlier type first.
 * class_probability : `float` or `None`
 * How likely it is, from 0 to 1, that the spectral class (the letter)
 * is right.
 * reddening_ebv : `float` or `None`
 * How much interstellar dust reddened the star, as E(B-V) in
 * magnitudes, found from this spectrum. Set only after the
 * across-all-stars check passes.
 * reddening_ebv_lower, reddening_ebv_upper : `float` or `None`
 * The 68% range of `reddening_ebv`. Reddening cannot be below zero, so
 * the range is not symmetric.
 * redshift : `float` or `None`
 * How far the spectral lines are shifted to longer wavelengths (the
 * speed of the source along the line of sight divided by the speed of
 * light). Measured for emission-line objects only.
 * redshift_err : `float` or `None`
 * The 1-sigma error bar of `redshift`.
 * is_emission_source : `bool`
 * True when at least two emission lines were found, so the spectrum
 * looks like glowing gas and not like a star.
 * reason : `str` or `None`
 * Why no type was found, or `None` when one was.
 */
export interface SpectrumClassification {
  spectral_type?: string | null;
  spectral_type_range?: any | null;
  class_probability?: number | null;
  reddening_ebv?: number | null;
  reddening_ebv_lower?: number | null;
  reddening_ebv_upper?: number | null;
  redshift?: number | null;
  redshift_err?: number | null;
  is_emission_source?: boolean;
  reason?: string | null;
}

/**
 * How a spectrum's wavelengths and brightness were calibrated.
 *
 * Attributes
 * ----------
 * wavelength_zero_point : `WavelengthZeroPointRecord` or `None`
 * The shift of the wavelength scale measured from known lines, and
 * whether it was removed.
 * extinction_correction : `ExtinctionCorrectionRecord` or `None`
 * Whether the airmass correction was applied, and with which airmasses.
 * differential_refraction : `DifferentialRefractionRecord` or `None`
 * What the correction for the air bending blue light more than red
 * light did to the wavelengths.
 * instrument_response : `InstrumentResponseRecord` or `None`
 * The response that was divided out of the brightness.
 */
export interface SpectrumCalibration {
  wavelength_zero_point?: WavelengthZeroPointRecord | null;
  extinction_correction?: ExtinctionCorrectionRecord | null;
  differential_refraction?: DifferentialRefractionRecord | null;
  instrument_response?: InstrumentResponseRecord | null;
}

/**
 * How the star's light was read off the image.
 *
 * Plain numbers carry a short unit suffix (`_px`, `_deg`, `_angstrom`).
 * Arrays along the trail (its centerline and width, the second-order ratio
 * and the neighbor-wing fraction) are not kept here; they stay in the
 * spectrum's FITS file.
 *
 * Attributes
 * ----------
 * star_position_px : `list` [`float`] or `None`
 * Where the zero-order image of the star sits, as ``[x, y]`` in the
 * spectroscopy image.
 * rectangle : `Any` or `None`
 * The pixel box around the spectrum trail, kept to redraw it.
 * detected_angle_deg : `float` or `None`
 * The tilt of the trail as first measured, before any cleanup.
 * dispersion_angle_deg : `float` or `None`
 * The tilt of the trail that was used.
 * extraction_radius_px : `int` or `None`
 * How many pixels out from the center the light was gathered.
 * extraction_diagnostics : `SpectralExtractionDiagnostics` or `None`
 * How the sky beside the trail was read and how wide the box was.
 * measured_line_spread : `MeasuredLineSpread` or `None`
 * How much the instrument blurred the spectrum at each wavelength.
 * resolution_element_angstrom : `float` or `None`
 * How much the instrument blurred the spectrum, in Angstroms. `None`
 * when the trail width was not available and a fixed fallback was used.
 * neighbor_wing_status : `str` or `None`
 * What the neighbor-wing correction did, in words.
 * neighbor_share_estimate : `float` or `None`
 * A rough share of the box light that came from neighbor stars.
 * neighbor_overlap_count : `int`
 * How many neighbors have a trail alongside this one.
 * possible_neighbor_contamination : `list` [`dict`] or `None`
 * Wavelength windows where another star's position falls inside the
 * reading box.
 * valid_fraction : `float` or `None`
 * The share, from 0 to 1, of the requested samples that were on the
 * image and inside the camera's range.
 * requested_wavelength_range_angstrom : `list` [`float`] or `None`
 * The wavelength range asked for, ``[lowest, highest]``, before any
 * samples were dropped.
 * counts_per_second_factor : `float` or `None`
 * Multiply the stored brightness by this to get detector counts per
 * second. `None` when the image did not say enough.
 */
export interface SpectrumExtraction {
  star_position_px?: number[] | null;
  rectangle?: any | null;
  detected_angle_deg?: number | null;
  dispersion_angle_deg?: number | null;
  extraction_radius_px?: number | null;
  extraction_diagnostics?: SpectralExtractionDiagnostics | null;
  measured_line_spread?: MeasuredLineSpread | null;
  resolution_element_angstrom?: number | null;
  neighbor_wing_status?: string | null;
  neighbor_share_estimate?: number | null;
  neighbor_overlap_count?: number;
  possible_neighbor_contamination?: Record<string, number | null>[] | null;
  valid_fraction?: number | null;
  requested_wavelength_range_angstrom?: number[] | null;
  counts_per_second_factor?: number | null;
}

/**
 * How far to trust one spectrum.
 *
 * The fields are the registered quality metrics of a spectrum (the input
 * and stage checks among them), each a `QualityEntry`; the headline is the
 * signal-to-noise ratio from the propagated uncertainty. Two comparisons
 * sit beside them. The limits that turned line statistics into verdicts are
 * in the ``features`` table's metadata (``detection_label_limits``).
 * Holds judgements of trust only, never measurements of the star.
 *
 * Attributes
 * ----------
 * catalog_comparison : `CatalogComparison` or `None`
 * Our spectral type and reddening next to the catalog's.
 * gaia_xp_comparison : `GaiaXpComparison` or `None`
 * The comparison with the star's Gaia XP spectrum (a low-resolution
 * spectrum measured by the Gaia satellite).
 */
export interface StellarSpectrumQuality {
  /** How far atmospheric refraction stretches the wavelengths along the
trail, before correction.

Metric ``spectroscopy.raw_frame_dar_along_dispersion_angstrom``, unit
angstrom. Lower is better.

Span of the refraction-induced wavelength error between the blue and red
report wavelengths. The limit is `DAR_ALONG_DISPERSION_LIMIT_ANGSTROM`;
above it the flag ``dar_large`` is raised. */
  raw_frame_dar_along_dispersion_angstrom?: QualityEntry | null;
  /** How high the target stood above the horizon.

Metric ``spectroscopy.raw_frame_target_altitude_deg``, unit deg. Higher
is better.

The altitude the refraction model used. The limit is
`MINIMUM_ALTITUDE_DEGREES`; below it the flag ``target_altitude_low`` is
raised. */
  raw_frame_target_altitude_deg?: QualityEntry | null;
  /** The share of the star's zero-order image at the camera's saturation
level in the raw frame.

Metric ``spectroscopy.raw_frame_zero_order_saturated_fraction``, unit
fraction. Lower is better.

Saturated pixels divided by pixels in the zero-order box. The limit is
`DEFAULT_SATURATION_FLAG_THRESHOLD`; at or above it the flag
``zero_order_saturated`` is raised. */
  raw_frame_zero_order_saturated_fraction?: QualityEntry | null;
  /** The share of the spectrum's samples that lie on the image and in the
camera's wavelength range.

Metric ``spectroscopy.valid_sample_fraction``, unit fraction. Higher is
better.

Usable samples divided by all samples along the trail. Below 1 the flag
``trail_partly_off_image`` is raised. */
  valid_sample_fraction?: QualityEntry | null;
  /** The share of sky readings in which a sky strip beside the trail was
contaminated.

Metric ``spectroscopy.sky_contamination_fraction``, unit fraction. Lower
is better.

Readings where the lower or upper sky band was contaminated and dropped,
divided by all sky readings. Above 0 the flag ``sky_band_contaminated``
is raised. */
  sky_contamination_fraction?: QualityEntry | null;
  /** The share of the star's zero-order pixels that were saturated, at the
extraction.

Metric ``spectroscopy.zero_order_saturated_fraction``, unit fraction.
Lower is better.

Saturated pixels divided by pixels in the zero-order box. The limit is
`DEFAULT_SATURATION_FLAG_THRESHOLD`; at or above it the flag
``zero_order_saturated`` is raised. */
  zero_order_saturated_fraction?: QualityEntry | null;
  /** How strongly the spectrum stands out from its own noise.

Metric ``spectroscopy.signal_to_noise``, no unit. Higher is better.

Worked out from the spectrum's propagated uncertainty (its
`uncertainty`): the flux divided by its error bar, over the usable
samples. The limit is `MINIMUM_SPECTRUM_SIGNAL_TO_NOISE`; below it the
spectrum is not classified and the flag ``low_signal_to_noise`` is
raised. When the gain or read noise was assumed, the entry's status is
``assumed`` and its reason says which. */
  signal_to_noise?: QualityEntry | null;
  /** Whether the spectrum's resolution came from its own trail (1) or from a
fixed fallback (0).

Metric ``spectroscopy.resolution_measured``, no unit. Higher is better.

1 when the resolution was measured from this spectrum's trail width,
else 0. A fallback raises the flag ``resolution_assumed``. */
  resolution_measured?: QualityEntry | null;
  /** How closely the best reference spectrum fits, in relative RMS.

Metric ``spectroscopy.classification_rms``, no unit. Lower is better.

RMS of the difference between the spectrum and the best reference. The
limit is `NO_GOOD_MATCH_RMS`; above it the spectrum has no good match. */
  classification_rms?: QualityEntry | null;
  /** How much better the best reference fits than the best reference of
another spectral class.

Metric ``spectroscopy.rms_gap_to_next_class``, no unit. Higher is
better.

Relative RMS of the best reference of another class minus that of the
best reference. The limit is `AMBIGUOUS_RMS_GAP`; below it the class
letter is uncertain. */
  rms_gap_to_next_class?: QualityEntry | null;
  /** How far apart the line-index type and the template-fit type are, in
subtype steps.

Metric ``spectroscopy.index_vs_template_type_steps``, no unit. Lower is
better.

Steps between the two types; ten steps make one class. The limit is
`DIFFERS_FROM_CATALOG_SUBTYPES`; above it the flag
``slope_and_lines_disagree`` is raised. */
  index_vs_template_type_steps?: QualityEntry | null;
  /** Whether a B-V color could be measured from the spectrum (1) or not (0).

Metric ``spectroscopy.synthetic_colour_measured``, no unit. Higher is
better.

1 when a synthetic B-V color was measured. The limit is 1. */
  synthetic_colour_measured?: QualityEntry | null;
  /** The share of samples where second-order light could add a tenth of the
signal.

Metric ``spectroscopy.second_order_risky_fraction``, unit fraction.
Lower is better.

Samples whose blue-to-red brightness ratio is risky, divided by all
samples. Above 0 the flag ``second_order_risk`` is raised. */
  second_order_risky_fraction?: QualityEntry | null;
  /** How far the spectrum's type is from the catalog's, in class letters (ten
subtype steps each).

Metric ``spectroscopy.catalog_type_steps_apart``, no unit. Lower is
better.

Steps between the measured and the catalog class. The limit is
`DIFFERS_FROM_CATALOG_LETTER_STEPS`; above it the flag
``catalog_disagrees`` is raised and the entry's reason says why. */
  catalog_type_steps_apart?: QualityEntry | null;
  /** How much better the best reference fits than the second best, in
relative RMS.

Metric ``spectroscopy.rms_gap_to_second_best``, no unit. Higher is
better.

Relative RMS of the second best reference minus that of the best. The
limit is `AMBIGUOUS_RMS_GAP`; below it the flag ``subtype_ambiguous`` is
raised. */
  rms_gap_to_second_best?: QualityEntry | null;
  /** How far the spectrum's B-V color is from the catalog's, in magnitudes.

Metric ``spectroscopy.colour_difference_mag``, unit mag. Lower is
better.

The size of the spectrum's B-V minus the catalog B-V. The limit is
`COLOUR_DISAGREEMENT_MAGNITUDES`; above it the flag ``colour_disagrees``
is raised. */
  colour_difference_mag?: QualityEntry | null;
  /** Whether the catalog calls the star a giant, so its luminosity class is
not confirmed (1).

Metric ``spectroscopy.luminosity_class_uncertain``, no unit. Lower is
better.

1 when the catalog calls the star a giant or supergiant. The classifier
compares only with dwarf references, so its type is then the dwarf that
looks most alike. */
  luminosity_class_uncertain?: QualityEntry | null;
  /** How far the spectrum is from the star's Gaia XP spectrum.

Metric ``spectroscopy.gaia_xp_residual_rms_fraction``, unit fraction.
Lower is better.

RMS of observed divided by Gaia XP, minus 1, over 4200 to 8000 A. */
  gaia_xp_residual_rms_fraction?: QualityEntry | null;
  /** How much the observed over Gaia XP ratio tilts, in percent of the flux
at 5500 A per 1000 A.

Metric ``spectroscopy.gaia_xp_slope_percent_per_kiloangstrom``, no unit.
Lower is better.

The absolute slope of a straight-line fit to the ratio. Above the Gaia
XP limit the flag ``gaia_xp_disagrees`` is raised. */
  gaia_xp_slope_percent_per_kiloangstrom?: QualityEntry | null;
  /** How far the spectrum's features are shifted from Gaia XP's.

Metric ``spectroscopy.gaia_xp_wavelength_shift_angstrom``, unit
angstrom. Lower is better.

The absolute feature shift that best matches the two spectra. */
  gaia_xp_wavelength_shift_angstrom?: QualityEntry | null;
  catalog_comparison?: CatalogComparison | null;
  gaia_xp_comparison?: GaiaXpComparison | null;
  /** The entry of this product's headline metric. */
  headline?: QualityEntry | null;
}

/**
 * A package placement request's starting disposition.
 */
export enum StartTimeMode {
  SOONEST = "SOONEST",
  FIXED = "FIXED"
}

/**
 * One queue entry's execution status.
 *
 * No `INFEASIBLE` value -- unplaced packages never enter the queue.
 */
export enum QueueEntryStatus {
  PENDING = "PENDING",
  RUNNING = "RUNNING",
  COMPLETED = "COMPLETED",
  FAILED = "FAILED",
  SKIPPED = "SKIPPED"
}

/**
 * A closed, named reason an observation package could not be placed.
 *
 * A closed enumeration, not free text, so a client can branch on the reason
 * and a test can assert one specific diagnosis rather than "some
 * failure."
 */
export enum InfeasibilityReasonCode {
  NEVER_CLEARS_ALTITUDE = "NEVER_CLEARS_ALTITUDE",
  BLOCKED_BY_AVOIDANCE_ZONE = "BLOCKED_BY_AVOIDANCE_ZONE",
  WINDOW_TOO_SHORT = "WINDOW_TOO_SHORT",
  NIGHT_FULLY_COMMITTED = "NIGHT_FULLY_COMMITTED",
  FIXED_TIME_CONFLICT = "FIXED_TIME_CONFLICT"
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
 * A device's lifecycle state, published in one uniform vocabulary.
 *
 * `FAULT` is what gives Observation Execution something to recover
 * from, and what gives an operator a place to see that a device has
 * reported a specific failure rather than merely gone quiet.
 */
export enum DeviceSummaryState {
  OFFLINE = "OFFLINE",
  STANDBY = "STANDBY",
  DISABLED = "DISABLED",
  ENABLED = "ENABLED",
  FAULT = "FAULT"
}

/**
 * One attempt to return a faulted device to standby and re-enable it.
 */
export interface RecoveryAttempt {
  attemptedAt?: string;
  outcome: DeviceSummaryState;
  detail?: string;
}

/**
 * The progress of one queue entry.
 *
 * Parameters
 * ----------
 * entry_id : `str`
 * The queue entry id.
 * target_id : `str`
 * The entry's target.
 * requested : `int`
 * Light frames asked for, over all light rows.
 * captured : `int`
 * Light frames captured, each row capped at its request.
 * flagged : `int`
 * Flagged frames among them.
 * not_judged : `int`
 * Frames not judged yet.
 * rows : `list` [`RowProgress`]
 * The light rows, in order.
 * newest_frame_time : `datetime` or `None`
 * When the newest counted frame was taken. `None` when none was.
 * state : `RunState`
 * Where the entry stands.
 * imaging_now : `bool`
 * `True` when this is the entry being imaged now.
 * note : `str`
 * A plain sentence when the frames could not be read, else empty.
 */
export interface EntryProgress {
  entryId: string;
  targetId: string;
  requested: number;
  captured: number;
  flagged: number;
  notJudged: number;
  rows?: RowProgress[];
  newestFrameTime?: string | null;
  state: RunState;
  imagingNow?: boolean;
  note?: string;
}

/**
 * How far a session or one of its entries has got, from the frames.
 *
 * The library works it out from the frames that arrived (see
 * `wayfindinglib.analytics.session_progress`). The value is typed so a
 * screen never has to decide it.
 *
 * * `UPCOMING`: the night has not begun, or nothing has been captured yet.
 * * `IMAGING`: a frame arrived a short while ago, so it is imaged now.
 * * `IN_PROGRESS`: tonight, some frames are in, and nothing arrived lately.
 * * `COMPLETE`: every light frame requested has been captured and judged.
 * * `PARTLY_DONE`: the night is over and some, but not all, frames came in.
 * * `NOT_RUN`: the night is over and no frame came in.
 * * `UNKNOWN`: the frames could not be read, so the library cannot say.
 */
export enum RunState {
  UPCOMING = "upcoming",
  IMAGING = "imaging",
  IN_PROGRESS = "in_progress",
  COMPLETE = "complete",
  PARTLY_DONE = "partly_done",
  NOT_RUN = "not_run",
  UNKNOWN = "unknown"
}

/**
 * A suggested row the user dismissed, kept so the dismissal can be undone.
 *
 * The row is taken out of the package's exposure list. The refresh does
 * not add it again while its fingerprint stays the same.
 */
export interface DismissedRow {
  /** The row's source key. */
  sourceKey: string;
  /** The row's evidence fingerprint when dismissed. */
  fingerprint: string;
  /** The row as it was when dismissed. */
  request: ExposureRequest;
}

/**
 * One value of a capture job and the Ekos screen it goes on.
 */
export interface SequenceField {
  /** The field, one of `CAPTURE_FIELD_ORDER`. */
  name: string;
  /** The value to enter. None: leave the camera's own value. */
  value?: string | number | null;
  /** Where to enter the value in Ekos. */
  ekosScreen: string;
}

/**
 * Where the time of a night or a target went.
 *
 * Two parts are kept apart and never added into one number without saying
 * so: the frames set aside, and the efficiency deficit of the frames kept.
 *
 * Parameters
 * ----------
 * goal : `ScienceGoal`
 * The science goal the account is stated for.
 * reference_name : `str`
 * The name of the reference efficiency is measured against.
 * set_aside_s : `float`
 * Total exposure time of the frames set aside, in seconds.
 * set_aside : `list` [`LossShare`]
 * The same time split by the reason frames were set aside.
 * kept_frame_deficit : `list` [`LossShare`]
 * Captured minus effective time of the kept frames, split by cause.
 * cause_unknown_s : `float` or `None`
 * The part of the deficit that no listed cause explains. ``None``
 * means "not measured": it exists only where efficiency is measured
 * independently of the causes.
 * cause_unknown_reason : `str`
 * Why the part is unknown, or why it was not measured.
 * transparency_included : `bool`
 * Whether cloud and haze are part of the account.
 * transparency_reason : `str`
 * Why transparency is or is not included.
 */
export interface LossAccount {
  goal: ScienceGoal;
  referenceName: string;
  setAsideS: number;
  setAside?: LossShare[];
  keptFrameDeficit?: LossShare[];
  causeUnknownS?: number | null;
  causeUnknownReason: string;
  transparencyIncluded: boolean;
  transparencyReason: string;
}

/**
 * What the data is for. Efficiency depends on the goal.
 */
export enum ScienceGoal {
  FAINT_POINT_SOURCE = "faint_point_source",
  ASTROMETRIC_PRECISION = "astrometric_precision",
  EXTENDED_OBJECT = "extended_object",
  BRIGHT_STAR_PHOTOMETRY = "bright_star_photometry",
  SLITLESS_SPECTRAL_RESOLUTION = "slitless_spectral_resolution",
  PERIOD_DETECTION = "period_detection"
}

/**
 * One predicted or measured change in stack noise, with its tolerance.
 *
 * Parameters
 * ----------
 * noise_change_fraction : `float` or `None`
 * The change in noise as a fraction. A fall of 29% is -0.29.
 * ``None`` when it could not be found.
 * tolerance : `float` or `None`
 * How far the number may be off and still agree, as a fraction. It
 * comes from the uncertainty of the aperture noise.
 */
export interface ForecastedChange {
  noiseChangeFraction?: number | null;
  tolerance?: number | null;
}

/**
 * How a forecast compares with what happened.
 */
export enum ForecastOutcome {
  AS_FORECAST = "as_forecast",
  SHORT_KNOWN_REASON = "short_known_reason",
  SHORT_UNKNOWN_REASON = "short_unknown_reason",
  NOT_CHECKABLE = "not_checkable"
}

/**
 * What the later stack of a forecast check is compared with.
 *
 * ``later_stack`` is a check of two library stacks, the later one holding
 * new frames. ``earlier_nights_subset`` is a check made from frames already
 * taken: the stack of all observing nights but the last against the library
 * stack of all nights.
 */
export enum ForecastBasis {
  LATER_STACK = "later_stack",
  EARLIER_NIGHTS_SUBSET = "earlier_nights_subset"
}

/**
 * What a target is observed for. Each use has its own ranked list.
 */
export enum RankedUse {
  IMAGING = "imaging",
  PHOTOMETRY = "photometry",
  SPECTROSCOPY = "spectroscopy"
}

/**
 * One target in a ranked list.
 *
 * Parameters
 * ----------
 * target_id : `str`
 * The target.
 * use : `RankedUse`
 * The list it belongs to.
 * status : `CandidateStatus`
 * Ranked, stopped, new or no forecast.
 * rank : `int` or `None`
 * Its place in the list, starting at 1. ``None`` for a new target or one
 * with no forecast, because those are not ranked.
 * gain_per_hour_fraction : `float` or `None`
 * How much one clock hour of exposures cuts the stack's noise, as a
 * fraction (0.18 is a fall of 18%). 0 for a stopped target. ``None``
 * when it could not be found.
 * altitude_deg : `float` or `None`
 * The target's altitude at the planning time, in degrees.
 * capture_setting : `CaptureSetting` or `None`
 * The setting the forecast assumes (the one most used so far).
 * frames_in_hour : `int` or `None`
 * How many frames of that setting fit in one clock hour.
 * exposure_s : `float` or `None`
 * The exposure of one of those frames, in seconds.
 * overhead_fraction : `float` or `None`
 * Downloads, dithers and autofocus over exposure time (0.2 means the
 * hour holds 20% less exposure than the clock says).
 * effective_hours_so_far : `float` or `None`
 * Exposure time of the frames already taken, in hours.
 * sky_rate_e_per_s_per_px : `float` or `None`
 * The sky rate the forecast assumed for tonight.
 * sky_source : `str`
 * ``"model"`` when the rate came from the sky model, ``"history"`` when
 * it was the target's own past frames, or ``"none"``.
 * thin_dataset : `bool`
 * True when the target has little data, so a large gain per hour is
 * partly just a short history.
 * reason : `str`
 * Why a target is stopped, new or without a forecast, or a remark on a
 * ranked one. Empty when there is nothing to add.
 * confidence : `Confidence`
 * Always ``design_estimate`` today.
 * recommended_additional_frames_status : `RecommendedAdditionalFramesStatus`
 * Whether the target's "take N more" count is confirmed by a check of two
 * library stacks, provisional (only a check made from frames already
 * taken agreed), or not checked (no check agreed). A provisional target
 * ranks below a confirmed or unchecked one of about the same gain.
 * register_entry : `str`
 * The validation register entry behind the ranking.
 * evidence : `list` [`MeasurementReference`]
 * The stored rows the forecast rests on.
 */
export interface RankedCandidate {
  targetId: string;
  use: RankedUse;
  status: CandidateStatus;
  rank?: number | null;
  gainPerHourFraction?: number | null;
  altitudeDeg?: number | null;
  captureSetting?: CaptureSetting | null;
  framesInHour?: number | null;
  exposureS?: number | null;
  overheadFraction?: number | null;
  effectiveHoursSoFar?: number | null;
  skyRateEPerSPerPx?: number | null;
  skySource?: string;
  thinDataset?: boolean;
  reason?: string;
  confidence?: Confidence;
  recommendedAdditionalFramesStatus?: RecommendedAdditionalFramesStatus;
  registerEntry?: string;
  evidence?: MeasurementReference[];
}

/**
 * How well the sky model is known for one equipment setting.
 *
 * Parameters
 * ----------
 * setting_key : `str`
 * The equipment the model was fitted for (camera, telescope, filter,
 * gain setting, offset and binning).
 * nights_used : `int`
 * Nights of the user's own frames behind the fit.
 * frames_used : `int`
 * Frames behind the fit.
 * held_out_relative_error : `float`
 * The error to expect on a new night, as a fraction of the sky rate.
 * moon_fitted : `bool`
 * Whether enough moonlit nights existed to fit the Moon.
 */
export interface SkySettingSummary {
  settingKey: string;
  nightsUsed: number;
  framesUsed: number;
  heldOutRelativeError: number;
  moonFitted: boolean;
}

/**
 * Processing: the guiding error of one run.
 *
 * Attributes
 * ----------
 * run_id : `str`
 * The run's identifier.
 * started_at : `float`
 * When the run began, in seconds since the Unix epoch.
 * duration_s : `float` or `None`
 * Length of the run.
 * samples : `int`
 * Samples in the run that were not excursions.
 * rms_per_axis_arcsec : `float` or `None`
 * Robust guiding error per axis, in arcseconds.
 * lost_fraction : `float` or `None`
 * Share of the run's frames that were lost.
 * net_dec_correction_arcsec_per_min : `float` or `None`
 * The run's net Dec correction rate (see `GuidingPerformance`).
 * altitude_deg : `float` or `None`
 * Altitude when the run began.
 * azimuth_deg : `float` or `None`
 * Azimuth when the run began.
 * declination_deg : `float` or `None`
 * Declination when the run began.
 * pier_side : `str` or `None`
 * Side of the pier the telescope was on.
 */
export interface GuidingRunPerformance {
  runId: string;
  startedAt: number;
  durationS?: number | null;
  samples?: number;
  rmsPerAxisArcsec?: number | null;
  lostFraction?: number | null;
  netDecCorrectionArcsecPerMin?: number | null;
  altitudeDeg?: number | null;
  azimuthDeg?: number | null;
  declinationDeg?: number | null;
  pierSide?: string | null;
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
 * `UNKNOWN` is not a lesser-severity middle ground between `SAFE` and
 * `UNSAFE` -- it is treated identically to `UNSAFE` by
 * `permits_observing()`.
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
 * The choices a preview run really used, as recorded beside the stack.
 */
export interface PreviewSettingsUsed {
  denoise: boolean;
  denoise_strength?: number | null;
  star_toning: boolean;
  starnet?: boolean;
  bright_object?: boolean;
}

/**
 * What was measured on one stacked image.
 *
 * A number that could not be measured is `None`, and ``not_measured`` says
 * why. No number is ever replaced by a default.
 */
export interface StackMeasurements {
  path: string;
  skyLevel?: number | null;
  normalizedNoise?: number | null;
  normalizedNoiseUncertainty?: number | null;
  fineGrainNoiseFraction?: number | null;
  flatnessRms?: number | null;
  flatnessPeakToPeak?: number | null;
  fwhmPx?: number | null;
  fwhmEstimator?: string | null;
  fwhmOnScalePx?: number | null;
  zeroFraction?: number | null;
  notMeasured?: Record<string, string>;
  notes?: string[];
}

/**
 * What the catalogs say about a star being variable.
 */
export enum KnownVariability {
  KNOWN_VARIABLE = "known_variable",
  SUSPECTED_VARIABLE = "suspected_variable",
  NOT_LISTED = "not_listed_as_variable",
  UNKNOWN = "unknown"
}

/**
 * What the AAVSO Variable Star Index (VSX) lists for one star.
 *
 * These are catalog values, not measurements: VSX often lists them for one
 * band and from old data. A missing number is `None`.
 *
 * Attributes
 * ----------
 * type : `str`
 * The VSX variability type, such as ``"EA/SD"`` or ``"DCEP"``, or
 * ``"CST"`` for a star checked and found constant.
 * bright_mag : `float`, optional
 * Magnitude at maximum light (the smaller number).
 * faint_mag : `float`, optional
 * Magnitude at minimum light (the larger number).
 * amplitude_mag : `float`, optional
 * Size of the brightness range, in magnitudes.
 * period_days : `float`, optional
 * Period of the variation, in days.
 * band : `str`
 * The band VSX gives the range in, empty when it names none.
 * range_checked : `bool`
 * True once the range was looked up. False means it was never looked
 * up, so the `None` values mean "not asked", not "VSX lists none".
 */
export interface VsxEntry {
  type: string;
  bright_mag?: number | null;
  faint_mag?: number | null;
  amplitude_mag?: number | null;
  period_days?: number | null;
  band?: string;
  range_checked?: boolean;
}

/**
 * Which instrument response was divided out of a spectrum.
 *
 * The response is the smooth tilt that the grating, the optics, the air and
 * the sensor put on every spectrum. It was found once from a star of known
 * type. A field that today's records do not hold is `None`.
 *
 * Attributes
 * ----------
 * is_applied : `bool`
 * True when the spectrum's brightness was corrected with a response.
 * camera_name : `str` or `None`
 * The camera the response was derived for.
 * standard_star : `str` or `None`
 * The reference star, or its type, the response was derived against.
 * reference_source : `str` or `None`
 * Where the reference spectrum came from, in a few words.
 * reference_airmass : `float` or `None`
 * The airmass (how much air the light crossed, 1.0 straight overhead)
 * of the standard star's observation. The response includes the air's
 * dimming at this airmass.
 */
export interface InstrumentResponseRecord {
  is_applied?: boolean;
  camera_name?: string | null;
  standard_star?: string | null;
  reference_source?: string | null;
  reference_airmass?: number | null;
}

/**
 * One metric's value for one product, with how far to trust it.
 *
 * Parameters
 * ----------
 * value : `float` or `None`
 * The value. ``None`` exactly when the status is ``not_measured``.
 * value_err : `float` or `None`
 * The statistical 1-sigma error bar of the value, in the same unit.
 * ``None`` when the metric reports no uncertainty.
 * unit : `str`
 * The metric's unit from its declaration. ``""`` for a unitless value.
 * status : `MeasurementStatus`
 * Measured, assumed or not measured.
 * reason : `str`
 * Why the value is missing or assumed. Required for ``not_measured``
 * and ``assumed``. It also holds the one-line note a check adds, such as
 * why the type differs from the catalog's.
 * check_outcome : `GateStatus` or `None`
 * Whether the value passed, failed or was not checked against its limit.
 * ``None`` for a metric with no limit.
 * limit : `QualityLimit` or `None`
 * The limit the check used, with its source.
 * job_id : `str`
 * The job that made the value.
 */
export interface QualityEntry {
  value?: number | null;
  value_err?: number | null;
  unit?: string;
  status: MeasurementStatus;
  reason?: string;
  check_outcome?: GateStatus | null;
  limit?: QualityLimit | null;
  job_id: string;
}

/**
 * The frames captured for one light row of an entry.
 *
 * Parameters
 * ----------
 * source_key : `str`
 * The row's source key, when the library suggested it.
 * filter_name : `str`
 * The row's filter.
 * exposure_s : `float`
 * The row's frame length in seconds.
 * requested : `int`
 * How many frames the row asks for.
 * captured : `int`
 * Matching frames that arrived, judged or not, and not set aside.
 * judged : `int`
 * How many of them have a stored quality judgment.
 * flagged : `int`
 * How many of the judged frames carry a quality flag. They still count.
 * not_judged : `int`
 * How many have no judgment yet. They do not complete the row.
 * met : `bool`
 * `True` when the judged frames reach the requested count.
 */
export interface RowProgress {
  sourceKey?: string;
  filterName?: string;
  exposureS: number;
  requested: number;
  captured: number;
  judged: number;
  flagged: number;
  notJudged: number;
  met: boolean;
}

/**
 * The time lost to one cause.
 *
 * Parameters
 * ----------
 * cause : `str`
 * The cause, or for a frame set aside, the reason it was set aside.
 * seconds : `float`
 * Time lost, in seconds.
 * recoverable_with_time : `bool`
 * Whether more exposure time repairs this loss.
 * model_derived : `bool`
 * Whether the share comes from a model instead of a measurement.
 */
export interface LossShare {
  cause: string;
  seconds: number;
  recoverableWithTime: boolean;
  modelDerived: boolean;
}

/**
 * What the ranking could do with a target.
 *
 * `RANKED` has a gain and a rank. `STOPPED` is ranked at zero because its
 * noise has stopped falling. `NEW` has no data yet and is not ranked.
 * `NO_FORECAST` has data, but something needed for the forecast is missing,
 * and the reason says what.
 */
export enum CandidateStatus {
  RANKED = "ranked",
  STOPPED = "stopped",
  NEW = "new",
  NO_FORECAST = "no_forecast"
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

export type QuantityJson = { value: number | null | (number | null)[]; unit: string };

export type SkyCoordJson = { ra_deg: number | number[]; dec_deg: number | number[]; frame: string; obstime: TimeJson | null; pm_ra_cosdec_mas_yr?: number | number[]; pm_dec_mas_yr?: number | number[] };

export type SpectrumJson = { spectral_axis: QuantityJson; flux: QuantityJson; uncertainty: { kind: 'std' | 'var' | 'ivar'; value: (number | null)[] } | null; mask: boolean[] | null; meta: Record<string, any> };

export type TableJson = { columns: Record<string, any[]>; units: Record<string, string | null>; dtypes: Record<string, string>; time_scales: Record<string, string>; masks?: Record<string, any[]>; meta: Record<string, any> };

export type TimeJson = { iso: string | string[]; scale: string };

/**
 * Every RPC method the backend serves, from backend/public_interface.py.
 */
export const RPC_METHODS = [
  "system:health",
  "system:static_mounts",
  "system:frontend_log",
  "system:get_config",
  "system:save_config",
  "system:introspection",
  "system:cameras",
  "system:filters",
  "system:pulse",
  "system:notifications",
  "system:save",
  "terminal:execute",
  "terminal:get_workspace",
  "terminal:get_preloaded_objects",
  "terminal:get_recent_runs",
  "terminal:completions",
  "terminal:list_recipes",
  "terminal:get_recipe",
  "terminal:list_scripts",
  "terminal:read_script",
  "terminal:save_script",
  "terminal:reset_workspace",
  "terminal:stop",
  "docs:list_topics",
  "docs:search_topics",
  "docs:get_topic",
  "ui:editor_get",
  "ui:editor_set",
  "ui:navigate",
  "ui:set_selection",
  "ui:inspect_variable",
  "ui:capture_window",
  "handoff:get_state",
  "handoff:update_state",
  "handoff:beam",
  "handoff:list_devices",
  "handoff:send_alert",
  "handoff:share_file",
  "guiding:status",
  "guiding:start",
  "guiding:stop",
  "guiding:capture_frame",
  "telescope:connect",
  "telescope:abort_motion",
  "telescope:apply_promotion_decision",
  "telescope:focus_move",
  "telescope:get_focuser_position",
  "telescope:manual_move",
  "telescope:park",
  "telescope:set_filter",
  "telescope:set_slew_rate",
  "telescope:set_tracking",
  "telescope:slew_coordinates",
  "telescope:slew_target",
  "telescope:status",
  "telescope:sync",
  "telescope:is_syncing",
  "telescope:unpark",
  "telescope:indi_devices",
  "telescope:indi_properties",
  "telescope:set_indi_property",
  "telescope:alignment_start",
  "telescope:alignment_stop",
  "telescope:list_alignment_sessions",
  "telescope:get_session_alignment",
  "telescope:get_cumulative_tracking_data",
  "telescope:sync_logs",
  "telescope:get_performance_envelope",
  "observatory:list_cameras",
  "observatory:get_equipment_configuration",
  "observatory:list_configurations",
  "observatory:set_default_configuration",
  "observatory:set_active_camera",
  "observatory:get_active_telescope",
  "observatory:set_active_telescope",
  "observatory:get_source",
  "observatory:set_source",
  "observatory:enter_monitoring_mode",
  "observatory:enter_controller_mode",
  "observatory:record_guider_calibration",
  "observatory:record_focus_model",
  "ingestion:start",
  "ingestion:status",
  "ingestion:scan",
  "ingestion:stats",
  "ingestion:list_files",
  "ingestion:reindex",
  "processing:stack",
  "processing:siril_open",
  "processing:cancel",
  "processing:status",
  "processing:delete_job",
  "processing:stack_summary",
  "processing:remake_preview",
  "processing:check_stack",
  "quality:set_aside_frames",
  "quality:choose_blink_pair",
  "quality:measure_stack",
  "quality:record_frame_measurements",
  "processing:measure_noise",
  "quality:query",
  "quality:metrics",
  "quality:resolve_rows",
  "jobs:query",
  "analysis:analyze_image",
  "analysis:get_results",
  "analysis:cancel",
  "analysis:identify_stack",
  "analysis:get_stack_identification",
  "target:list",
  "target:get",
  "target:create",
  "target:update",
  "target:delete",
  "target:add_data",
  "target:send_to_phone",
  "target:refresh",
  "target:get_files",
  "target:get_frame_statuses",
  "target:put_back_frames",
  "target:get_camera_index",
  "target:get_frames",
  "target:get_frames_grouped",
  "target:get_frame_header",
  "astronomy:list",
  "astronomy:count",
  "astronomy:target_data_availability",
  "astronomy:spectral_class_summary",
  "astronomy:stars_by_spectral_class",
  "astronomy:get",
  "astronomy:save",
  "astronomy:delete",
  "astronomy:analyze_periodicity",
  "astronomy:get_overlay_stars",
  "astronomy:get_status",
  "astronomy:visible",
  "planetarium:get_sources",
  "planetarium:get_targets",
  "planetarium:get_visibility",
  "planetarium:get_observer_location",
  "planetarium:get_catalog_sources",
  "planetarium:list_catalog_drivers",
  "planetarium:get_deep_catalog_status",
  "planetarium:get_constellation_lines",
  "planetarium:get_class_stars",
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
  "calibration:measure_sensor_noise",
  "calibration:measure_frames",
  "mosaic:preview",
  "mosaic:create",
  "plan:current_session",
  "plan:list_packages",
  "plan:package_for_target",
  "plan:create_package",
  "plan:edit_package",
  "plan:refresh_suggestions",
  "plan:tick_checklist_item",
  "advisory:target_report",
  "advisory:tonight",
  "advisory:result",
  "advisory:star_shapes",
  "advisory:depth_goal",
  "advisory:set_depth_goal",
  "history:nights",
  "history:night_quality",
  "history:target_changes",
  "history:live_session_status",
  "observatory:safety_status",
  "calibration:query",
  "calibration:assess",
  "sequencer:get_queue",
  "sequencer:create_plan",
  "sequencer:add",
  "sequencer:remove",
  "sequencer:reorder",
  "sequencer:begin",
  "sequencer:pause",
  "sequencer:abort",
  "sequencer:modify",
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
  /** A frame measurement job stored new quality rows. The payload is {targetId, framesMeasured, rowsWritten, observingNightIds}. */
  "quality:measured": "quality:measured",
  /** A frame sync (the Download Frames button, an automatic download or an AI tool) copied new frames into the library, before they are measured. The payload is {targetId, framesAdded, isCalibration}, where isCalibration is true when the sync was of a calibration folder (bias, dark or flat) and not a target. */
  "library:frames_updated": "library:frames_updated",
  /** The background measuring of new dark and bias frames (it starts after an ingest or a calibration folder sync) has ended. The payload is empty. The calibration library reads the set health again. */
  "calibration:measured": "calibration:measured",
  /** A guide log sync (the sync button or the automatic download) stored guiding samples. The payload is {nightIds, samplesStored}, where nightIds lists the observing nights the samples belong to. Past-night guiding views read again. */
  "library:guiding_updated": "library:guiding_updated",
  /** A write changed the night plan. The payload is {sessionId, revision, changed}, where revision is the plan revision now stored and changed lists the kind of each change. */
  "plan:changed": "plan:changed",
  /** A write created, edited, reopened, dismissed, brought back, re-framed, deleted or promoted an observation package, or a suggestion refresh ran. The payload is {packageId, targetId, kind, revision}; kind says which, and a promotion has no revision. After a refresh, kind is "refreshed", packageId and targetId are null, and the payload adds the counts added, updated, deleted, completed, reverted and checklistItemsAdded, and the ids deletedPackageIds (suggestions removed) and completedPackageIds. */
  "packages:changed": "packages:changed",
  /** The mount, processing jobs or health status changed. */
  "system_state_update": "system_state_update",
  /** A backend log line, for the app's log panel. */
  "log": "log",
  /** The shared workspace state changed, such as the selected target. */
  "handoff": "handoff",
  /** Another client asked the app to switch to a screen. */
  "navigate-mode": "navigate-mode",
  /** Another client asked the terminal to show a variable. */
  "inspect-variable": "inspect-variable",
  /** Another client asked the desktop app to save a picture of its main window. The payload is {path}, the PNG file to write; Electron checks it before saving. */
  "capture-window": "capture-window",
  /** A device needs attention; shown on a paired phone. */
  "device_alert": "device_alert",
  /** An AI agent ran code in the terminal. */
  "terminal:agent_exec": "terminal:agent_exec",
  /** The terminal made a plot to show. */
  "terminal:plot_generated": "terminal:plot_generated",
  /** The script editor's text was replaced by another client. */
  "editor:sync": "editor:sync",
  /** A user script was saved, so the User Scripts list is out of date. */
  "scripts:changed": "scripts:changed",
} as const;

/** The name of one event the backend pushes to the app. */
export type UiEvent = (typeof UI_EVENTS)[keyof typeof UI_EVENTS];

/**
 * The path of every other route the backend serves, by name, from
 * backend/public_interface.py.
 */
export const BACKEND_ROUTES = {
  /** Answers every RPC method in RPC_METHODS. */
  rpc: "/api/rpc",
  /** Says whether start-up warm-up has finished. */
  ready: "/api/ready",
  /** Gives the WebSocket token to the app. */
  sessionToken: "/api/session-token",
  /** Tells a companion phone how to connect. */
  pairingInfo: "/api/pairing-info",
  /** Says the backend is running. */
  root: "/",
  /** Streams live events and telemetry to the app. */
  eventsSocket: "/ws/events",
  /** Carries app requests without the browser's limit of 6 at a time. */
  rpcSocket: "/ws/rpc",
  /** Runs the plain Python terminal. */
  terminalSocket: "/ws/terminal",
  /** Drives one interactive Matplotlib figure. */
  figureSocket: "/ws/figure/{figure_id}",
  /** Serves the Matplotlib figure script. */
  figureScript: "/figure/mpl.js",
  /** Serves the page of one interactive figure. */
  figurePage: "/figure/{figure_id}",
  /** Downloads a figure as an image. */
  figureDownload: "/figure/{figure_id}/download.{fmt}",
  /** Serves raw frames, then stacks, by their path in the frames folder. */
  staticFrames: "/static/frames",
  /** Serves files by their path in the library folder. */
  staticLibrary: "/static",
  /** Serves Matplotlib's figure styles. */
  figureStatic: "/mpl_static",
  /** Serves Matplotlib's toolbar icons. */
  figureImages: "/_images",
  /** Serves Matplotlib's toolbar icons to a figure page. */
  figurePageImages: "/figure/_images",
} as const;
