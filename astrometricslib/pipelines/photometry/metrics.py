"""The quality metrics the photometry pipeline declares.

Each `MetricSpec` describes one number the pipeline already counted or
measured, or one self-check it already made. Nothing here measures anything:
the `computed_by` field points at the code that does, and
`post_processing/record_quality.py` emits the values.

There are three kinds.

- The run counts (stars, frames, candidates, identifications) come from the
  run's quality summary.
- The run measurements are numbers about the whole run: the median scatter of
  the light curves, the comparison stars' scatter against what their errors
  predict, the worst corner displacement of the aligned frames and the share
  of star measurements that kept the aligned position.
- The ``gate_*`` metrics are the run's eleven self-checks (see
  `record_quality.photometry_run_gates`), stored with their outcome (passed,
  failed or not checked) and the limit each used. They stay self-checks: they
  flag the run for a look and say nothing about the sky.

Five more come from the catalog zero point work (see
`processing/catalog_zero_point.py`). They are about one frame each: its zero
point in one catalog band, the error of the zero point's absolute level from
the star sample, and its color slope. They are exploratory or context: they
measure and do not judge. A night's summary of them is made when it is read,
on the observatory side.

All the others are about one run, so their subject level is ``run``. Per-star
results (a star's CV, its variability score, its periods and its two period
checks) stay on the star records. The noise-model curve stays in the quality
summary because it is a list of points, not a number.

The two metrics in `PHOTOMETRY_PRODUCT_METRICS` are judgements about one
star's light curve, not about a run. They are the fields of the light curve's
``quality`` group: frame coverage (its headline) and the margin of the
variability call. The numbers behind them (how many frames were measured, the
saturated share, the alignment drift, the star's own CV) are measurements and
stay with the light curve and the star's results.

Names follow ``<checkpoint>.<snake_case>``. A gate's metric is its name
joined to the prefix ``gate_``, or a name that says what the stored value is
(``photometry.gate_registration_corner_displacement``).
"""

import datetime

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.quality.measurement import SubjectLevel
from astrometricslib.models.quality.metric_spec import (
    Checkpoint,
    Direction,
    MetricPurpose,
    MetricSpec,
    QualityProduct,
    UncertaintyKind,
)
from astrometricslib.models.tuned_parameter import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.shared.quality.notices import (
    camera_without_profile_spec,
    needs_astrometry_spec,
    notice_spec,
)

PHOTOMETRY_STARS_PROCESSED = "photometry.stars_processed_count"
PHOTOMETRY_STARS_FOUND = "photometry.stars_found_count"
PHOTOMETRY_FRAMES_PROCESSED = "photometry.frames_processed_count"
PHOTOMETRY_VARIABLE_CANDIDATE_COUNT = "photometry.variable_candidate_count"
PHOTOMETRY_CROSS_SESSION_MATCH_COUNT = "photometry.cross_session_match_count"
PHOTOMETRY_LONG_TERM_VARIABLE_CANDIDATE_COUNT = "photometry.long_term_variable_candidate_count"
PHOTOMETRY_SIMBAD_NAMED_STAR_COUNT = "photometry.simbad_named_star_count"
PHOTOMETRY_CATALOG_MATCHED_STAR_COUNT = "photometry.catalog_matched_star_count"
PHOTOMETRY_POSITION_ONLY_STAR_COUNT = "photometry.position_only_star_count"
PHOTOMETRY_UNRESOLVED_STAR_COUNT = "photometry.unresolved_star_count"
PHOTOMETRY_STARS_WITH_SCATTER = "photometry.stars_with_light_curve_scatter_count"
PHOTOMETRY_NOISE_MODEL_STAR_COUNT = "photometry.noise_model_star_count"
PHOTOMETRY_SATURATED_POINTS_REMOVED_COUNT = "photometry.saturated_points_removed_count"
PHOTOMETRY_STARS_WITH_SATURATED_POINTS_COUNT = "photometry.stars_with_saturated_points_removed_count"
PHOTOMETRY_SESSIONS_TIED_COUNT = "photometry.sessions_tied_count"
PHOTOMETRY_SESSIONS_UNTIED_COUNT = "photometry.sessions_untied_count"
PHOTOMETRY_SESSION_TIE_SPREAD_FRACTION = "photometry.session_tie_spread_worst_fraction"
PHOTOMETRY_SCINTILLATION_COEFFICIENT = "photometry.scintillation_coefficient"
PHOTOMETRY_SCINTILLATION_TERM_MEDIAN_MAG = "photometry.scintillation_term_median_mag"
PHOTOMETRY_SCINTILLATION_NOT_MEASURED_COUNT = "photometry.scintillation_not_measured_sessions_count"
PHOTOMETRY_LIGHT_CURVE_SCATTER_RMS_MEDIAN_MAG = "photometry.light_curve_scatter_rms_median_mag"
PHOTOMETRY_COMPARISON_SCATTER_OVER_PREDICTED = "photometry.comparison_scatter_over_predicted_worst"
PHOTOMETRY_CORNER_DISPLACEMENT_P95_PX = "photometry.corner_displacement_p95_worst_px"
PHOTOMETRY_CENTROID_FALLBACK_FRACTION = "photometry.centroid_fallback_worst_fraction"

PHOTOMETRY_CATALOG_ZERO_POINT_GAIA_G_MAG = "photometry.catalog_zero_point_gaia_g_mag"
PHOTOMETRY_CATALOG_ZERO_POINT_SIMBAD_V_MAG = "photometry.catalog_zero_point_simbad_v_mag"
PHOTOMETRY_CATALOG_ZERO_POINT_COLOR_SLOPE = "photometry.catalog_zero_point_color_slope"
PHOTOMETRY_CATALOG_ZERO_POINT_STAR_SAMPLE_ERROR_GAIA_G_MAG = (
    "photometry.catalog_zero_point_star_sample_error_gaia_g_mag"
)
PHOTOMETRY_CATALOG_ZERO_POINT_STAR_SAMPLE_ERROR_SIMBAD_V_MAG = (
    "photometry.catalog_zero_point_star_sample_error_simbad_v_mag"
)

# The metrics that come from the catalog zero point work. They are about
# frames, and a record step with no zero points emits none.
PHOTOMETRY_ZERO_POINT_METRIC_NAMES: frozenset[str] = frozenset({
    PHOTOMETRY_CATALOG_ZERO_POINT_GAIA_G_MAG,
    PHOTOMETRY_CATALOG_ZERO_POINT_SIMBAD_V_MAG,
    PHOTOMETRY_CATALOG_ZERO_POINT_COLOR_SLOPE,
    PHOTOMETRY_CATALOG_ZERO_POINT_STAR_SAMPLE_ERROR_GAIA_G_MAG,
    PHOTOMETRY_CATALOG_ZERO_POINT_STAR_SAMPLE_ERROR_SIMBAD_V_MAG,
})

# The noise model, by source (photon, sky, read, scintillation), stored for a
# star of each stated catalog magnitude. The scintillation of a star does not
# depend on its magnitude, so it has one value. The magnitudes are in the band
# of the session's zero point.
NOISE_MODEL_MAGNITUDES = TunedParameter(
    name="photometry.noise_model_magnitudes",
    default=(10, 12, 14),
    unit="mag",
    description="The catalog magnitudes at which the noise model is stored for a run.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-17",
)
NOISE_MODEL_PARTS: tuple[str, ...] = ("photon", "sky", "read")


def model_noise_metric_name(part: str, magnitude: int) -> str:
    """Name the metric that holds one noise source at one stated magnitude.

    Parameters
    ----------
    part : `str`
        One of `NOISE_MODEL_PARTS`.
    magnitude : `int`
        One of `NOISE_MODEL_MAGNITUDES`.

    Returns
    -------
    name : `str`
        ``photometry.model_noise_<part>_at_mag<magnitude>_mag``.
    """
    return f"photometry.model_noise_{part}_at_mag{magnitude}_mag"


PHOTOMETRY_MODEL_NOISE_SCINTILLATION_MAG = "photometry.model_noise_scintillation_mag"

# The strongest peaks of the window function of the run's frame times (the
# alias peaks), by rank. Each has a frequency and a power.
WINDOW_ALIAS_RANKS = TunedParameter(
    name="photometry.window_alias_ranks",
    default=(1, 2, 3),
    unit="rank",
    description="The ranks of the window-function peaks (the alias peaks) that a run stores.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-D29",
)


def window_alias_frequency_metric_name(rank: int) -> str:
    """Name the metric that holds the frequency of one alias peak.

    Parameters
    ----------
    rank : `int`
        One of `WINDOW_ALIAS_RANKS` (1 is the strongest).

    Returns
    -------
    name : `str`
        ``photometry.window_alias_<rank>_frequency_per_day``.
    """
    return f"photometry.window_alias_{rank}_frequency_per_day"


def window_alias_power_metric_name(rank: int) -> str:
    """Name the metric that holds the power of one alias peak.

    Parameters
    ----------
    rank : `int`
        One of `WINDOW_ALIAS_RANKS` (1 is the strongest).

    Returns
    -------
    name : `str`
        ``photometry.window_alias_<rank>_power_fraction``.
    """
    return f"photometry.window_alias_{rank}_power_fraction"


# The target's amplitude, from its own light curve or from the VSX catalog,
# named for its source so that the two are never mixed.
PHOTOMETRY_TARGET_LIGHT_CURVE_AMPLITUDE_MAG = "photometry.target_light_curve_amplitude_mag"
PHOTOMETRY_TARGET_PHASE_COVERAGE_FRACTION = "photometry.target_phase_coverage_fraction"
PHOTOMETRY_TARGET_CATALOG_AMPLITUDE_MAG = "photometry.target_catalog_amplitude_mag"

PHOTOMETRY_GATE_ENSEMBLE_FRAME_REJECTION = "photometry.gate_ensemble_frame_rejection"
PHOTOMETRY_GATE_CAPTURE_TIMESTAMPS = "photometry.gate_capture_timestamps"
PHOTOMETRY_GATE_SESSION_CONTENT = "photometry.gate_session_content"
PHOTOMETRY_GATE_SESSION_PLATE_SOLVE = "photometry.gate_session_plate_solve"
PHOTOMETRY_GATE_PHOTOMETRY_WORK = "photometry.gate_photometry_work"
PHOTOMETRY_GATE_COMPARISON_ENSEMBLE = "photometry.gate_comparison_ensemble"
PHOTOMETRY_GATE_REGISTRATION_CORNER_DISPLACEMENT = "photometry.gate_registration_corner_displacement"
PHOTOMETRY_GATE_SCATTER_POPULATION = "photometry.gate_scatter_population"
PHOTOMETRY_GATE_VARIABILITY_DISCRIMINATION = "photometry.gate_variability_discrimination"
PHOTOMETRY_GATE_DETECTABLE_AMPLITUDE = "photometry.gate_detectable_amplitude"
PHOTOMETRY_GATE_FLUX_UNCERTAINTY = "photometry.gate_flux_uncertainty"
PHOTOMETRY_GATE_TARGET_CROWDING = "photometry.gate_target_crowding"
PHOTOMETRY_NOTICE_SESSION_WITHOUT_COMPARISON_STARS = "photometry.notice_session_without_comparison_stars"
PHOTOMETRY_NOTICE_LOGGED_WARNINGS = "photometry.notice_logged_warnings"
PHOTOMETRY_NOTICE_STARS_WITHOUT_LIGHT_CURVE = "photometry.notice_stars_without_light_curve"

_RUN_ONLY = (SubjectLevel.RUN,)
_NO_UNCERTAINTY = "No uncertainty is reported. The value is an exact count."
_NO_UNCERTAINTY_MEASURED = (
    "No uncertainty is reported. The value is a summary of per-star or per-session numbers, "
    "and the pipeline does not propagate their errors into it."
)
_BAND = "The filter the run was asked for. Every light frame of the target if no filter was named."
_ADAPTER_CLASS = "pipelines.photometry.runner.PhotometryPipelineAdapter"
_GATE_BUILDER = "pipelines.photometry.post_processing.record_quality.photometry_run_gates"
_GATE_PURPOSE_REASON = (
    "The run flags itself for a manual look when this check fails, and a check that could not look "
    "is told apart from one that passed."
)


def _count_metric(
    name: str,
    meaning: str,
    estimator: str,
    sample_definition: str,
    purpose_reason: str,
    *,
    better: Direction = Direction.NONE,
    computed_by: str = _ADAPTER_CLASS,
    register_entry: str | None = None,
) -> MetricSpec:
    """Declare one per-run count of the photometry pipeline.

    Parameters
    ----------
    name : `str`
        The metric name.
    meaning : `str`
        One line in plain words.
    estimator : `str`
        How the count is made.
    sample_definition : `str`
        What is counted.
    purpose_reason : `str`
        Why the count is kept.
    better : `Direction`, optional
        Which direction is better. Most counts have none.
    computed_by : `str`, optional
        Dotted path of the code that counts it.
    register_entry : `str` or `None`, optional
        The validation register entry that backs the count, if one does.

    Returns
    -------
    spec : `MetricSpec`
        A context metric on the run level, unit ``count``, with no uncertainty.
    """
    return MetricSpec(
        name=name,
        definition_version=1,
        unit="count",
        checkpoint=Checkpoint.PHOTOMETRY,
        levels=_RUN_ONLY,
        better=better,
        meaning=meaning,
        estimator=estimator,
        sample_definition=sample_definition,
        band=_BAND,
        computed_by=computed_by,
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method=_NO_UNCERTAINTY,
        register_entry=register_entry,
        purpose=MetricPurpose.CONTEXT,
        purpose_reason=purpose_reason,
    )


def _measurement_metric(
    name: str,
    unit: str,
    meaning: str,
    estimator: str,
    sample_definition: str,
    purpose_reason: str,
    computed_by: str,
    *,
    better: Direction = Direction.LOWER,
    register_entry: str | None = None,
) -> MetricSpec:
    """Declare one per-run measurement that is not a count.

    Parameters
    ----------
    name : `str`
        The metric name.
    unit : `str`
        The unit of the value.
    meaning : `str`
        One line in plain words.
    estimator : `str`
        How the value is found.
    sample_definition : `str`
        What the value summarizes.
    purpose_reason : `str`
        Why the value is kept.
    computed_by : `str`
        Dotted path of the code that finds it.
    better : `Direction`, optional
        Which direction is better. Lower by default.
    register_entry : `str` or `None`, optional
        The validation register entry that backs the value, if one does.

    Returns
    -------
    spec : `MetricSpec`
        A context metric on the run level with no uncertainty.
    """
    return MetricSpec(
        name=name,
        definition_version=1,
        unit=unit,
        checkpoint=Checkpoint.PHOTOMETRY,
        levels=_RUN_ONLY,
        better=better,
        meaning=meaning,
        estimator=estimator,
        sample_definition=sample_definition,
        band=_BAND,
        computed_by=computed_by,
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method=_NO_UNCERTAINTY_MEASURED,
        register_entry=register_entry,
        purpose=MetricPurpose.CONTEXT,
        purpose_reason=purpose_reason,
    )


def _gate_metric(
    name: str,
    unit: str,
    meaning: str,
    estimator: str,
    sample_definition: str,
    *,
    register_entry: str | None = None,
) -> MetricSpec:
    """Declare one self-check gate of the photometry pipeline as a metric.

    Parameters
    ----------
    name : `str`
        The metric name, ``photometry.gate_<gate name>``.
    unit : `str`
        The unit of the value and of the limit.
    meaning : `str`
        One line in plain words.
    estimator : `str`
        What the stored value is and how the outcome is decided.
    sample_definition : `str`
        What the check looks at.
    register_entry : `str` or `None`, optional
        The validation register entry that backs the limit, if one does.

    Returns
    -------
    spec : `MetricSpec`
        A decision metric on the run level with no uncertainty.
    """
    return MetricSpec(
        name=name,
        definition_version=1,
        unit=unit,
        checkpoint=Checkpoint.PHOTOMETRY,
        levels=_RUN_ONLY,
        better=Direction.NONE,
        meaning=meaning,
        decisions=("run flag",),
        estimator=estimator,
        sample_definition=sample_definition,
        band=_BAND,
        computed_by=_GATE_BUILDER,
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method=_NO_UNCERTAINTY,
        register_entry=register_entry,
        purpose=MetricPurpose.DECISION,
        purpose_reason=_GATE_PURPOSE_REASON,
    )


_ZERO_POINT_REVIEW_DATE = datetime.date(2027, 4, 30)
_ZERO_POINT_FRAME_ONLY = (SubjectLevel.FRAME,)
_ZERO_POINT_ESTIMATOR = (
    "A differential zero point from a fixed star set. The session's stars of the chosen band that lie in "
    "the central region (within 0.5 of the half-diagonal of the frame from its center) and pass the cuts "
    "(positive flux, not saturated, peak pixel not above the camera profile's photometric linearity "
    "limit, flux at least 20 times its own error) in at least 80 percent of the frames form the set; "
    "fewer than 10 give no value. A star's offset in a frame is its catalog magnitude plus 2.5 log10 of "
    "its flux in ADU per second. Its reference is the median of its offsets over the session. The session "
    "level is the median of the references. The value is the level plus the median, over the stars that "
    "pass in this frame (at least 10), of the offset minus the star's reference. Gaia G is used when its "
    "set has at least 10 stars, else SIMBAD V. The value is for a star of the field's median color, with "
    "no color, extinction or aperture correction. The aperture is 4 px in radius with no aperture "
    "correction, so the value falls as the stars widen: about 0.1 to 0.2 mag at a star width of 3.3 px. "
    "The frame is not flat-fielded, so the central region carries whatever vignetting is left. The flux "
    "errors behind the signal-to-noise cut use the camera profile's gain; when no gain is known they "
    "assume 1 e-/ADU and the row is marked assumed."
)
_ZERO_POINT_SAMPLE = (
    "The session's catalog stars of one band, in the central region of the frame, with an unambiguous "
    "catalog match, that pass the cuts in at least 80 percent of the session's frames."
)
_ZERO_POINT_UNCERTAINTY = (
    "The standard error of the median of the stars' offset changes in this frame: 1.2533 times the "
    "robust sigma (1.4826 times the median absolute deviation) over the square root of the star count. "
    "It is the frame-to-frame precision, because the same stars are used each time. It does not include "
    "the error of the absolute level from the star sample (see the star sample error metric of the "
    "same band) or any systematic effect (color, L filter against the catalog band, aperture loss, "
    "unflattened frame, mixed SIMBAD sources)."
)
_ZERO_POINT_QUESTION = (
    "Does the differential zero point of a frame stay steady over a night, and does it fall when cloud "
    "or haze passes, once the change of star width with focus and seeing is accounted for? The "
    "observatory has no night labeled photometric, so the value has not been checked against a truth."
)
_ZERO_POINT_COMPUTED_BY = "pipelines.photometry.processing.catalog_zero_point.differential_frame_estimates"


def _zero_point_metric(name: str, band_name: str, filter_text: str) -> MetricSpec:
    """Declare the frame zero point against one catalog band.

    Parameters
    ----------
    name : `str`
        The metric name.
    band_name : `str`
        The catalog band, as the meaning line words it.
    filter_text : `str`
        The band entry: which catalog magnitude it is tied to.

    Returns
    -------
    spec : `MetricSpec`
        An exploratory frame metric in magnitudes with a standard error.
    """
    return MetricSpec(
        name=name,
        definition_version=1,
        unit="mag",
        checkpoint=Checkpoint.PHOTOMETRY,
        levels=_ZERO_POINT_FRAME_ONLY,
        better=Direction.NONE,
        meaning=(
            f"The magnitude that one ADU per second has in one frame, tied to {band_name} magnitudes, for a "
            "star of the field's median color, with no color, extinction or aperture correction."
        ),
        estimator=_ZERO_POINT_ESTIMATOR,
        sample_definition=_ZERO_POINT_SAMPLE,
        band=filter_text,
        computed_by=_ZERO_POINT_COMPUTED_BY,
        uncertainty_kind=UncertaintyKind.STATISTICAL_1_SIGMA,
        uncertainty_method=_ZERO_POINT_UNCERTAINTY,
        register_entry="PHO-15",
        purpose=MetricPurpose.EXPLORATORY,
        exploratory_question=_ZERO_POINT_QUESTION,
        review_date=_ZERO_POINT_REVIEW_DATE,
    )


def _star_sample_error_metric(name: str, band_name: str, zero_point_name: str) -> MetricSpec:
    """Declare the star-sampling error of one band's absolute zero point level.

    Parameters
    ----------
    name : `str`
        The metric name.
    band_name : `str`
        The catalog band, as the meaning line words it.
    zero_point_name : `str`
        The name of the zero point metric of the same band.

    Returns
    -------
    spec : `MetricSpec`
        A context frame metric in magnitudes.
    """
    return MetricSpec(
        name=name,
        definition_version=1,
        unit="mag",
        checkpoint=Checkpoint.PHOTOMETRY,
        levels=_ZERO_POINT_FRAME_ONLY,
        better=Direction.NONE,
        meaning=(
            f"The statistical error of the absolute level of the {band_name} zero point from the star "
            "sample; systematics (color, L against the catalog band, aperture loss, unflattened frame, "
            "mixed SIMBAD sources) are not included."
        ),
        estimator=(
            "1.2533 times the robust sigma (1.4826 times the median absolute deviation) of the fixed "
            "stars' reference offsets over the square root of the star count. It is the same for every "
            f"frame of a session and is stored with each frame that has a value of {zero_point_name}."
        ),
        sample_definition="The session's fixed star set of the band (see the zero point metric).",
        band=f"{band_name} against the frame's own filter.",
        computed_by="pipelines.photometry.processing.catalog_zero_point.differential_frame_estimates",
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method=_NO_UNCERTAINTY_MEASURED,
        register_entry="PHO-15",
        purpose=MetricPurpose.CONTEXT,
        purpose_reason=(
            "A reader comparing the absolute zero point of two sessions or two fields needs the error of "
            "the star sample beside it, because that error is much larger than the frame-to-frame "
            "precision stored with the zero point."
        ),
    )


_NOISE_MODEL_REVIEW_DATE = datetime.date(2027, 4, 30)
_NOISE_MODEL_COMPUTED_BY = (
    "pipelines.photometry.post_processing.record_noise_budget.noise_budget_measurements"
)
_NOISE_MODEL_BAND = (
    "The catalog band of the run's dominant session's zero point (Gaia G when the session had enough "
    "stars, else SIMBAD V), against the frame's own filter, with no color term. The magnitude in the "
    "name is in that band."
)
_NOISE_MODEL_UNCERTAINTY = (
    "No uncertainty is reported. The value is model-derived: it follows from the CCD equation, the "
    "camera gain and read noise, and the session's zero point, and the error of those is not carried."
)
_NOISE_MODEL_SAMPLE = (
    "The run's dominant session (the one with the most light-curve points): the median background term "
    "of its saved flux errors, its median exposure, its camera gain and read noise, and the median of "
    "its frames' zero points."
)
_NOISE_PART_ESTIMATOR = {
    "photon": (
        "The star's own electrons: its flux, 10 ** (0.4 (ZP - m)) ADU per second for the zero point "
        "ZP of the session and the stated magnitude m, times the median exposure and the gain. The "
        "noise is the square root of the electron count, over the electron count, times 1.0857 to give "
        "magnitudes. The flux is in the photometry's 4 px circle with no aperture correction, as the "
        "zero point is."
    ),
    "sky": (
        "The sky's share of the background term of the CCD equation (the pixels of the star circle and "
        "of the sky ring). The whole background term is the median, over the saved light-curve points, "
        "of the squared flux error in electrons minus the star's own electrons (exact, because the error "
        "was made by that equation). The read term is taken from it and what is left is the sky. The "
        "dark current is assumed to be zero, as the photometry assumes. Not found when the read noise "
        "was only assumed or the sky term would come out negative."
    ),
    "read": (
        "The camera's read noise squared times the number of pixel variances one measurement carries: "
        "the circle's area plus the circle's area squared over the number of ring pixels. Not found "
        "when the read noise was only assumed."
    ),
}


def _noise_model_metric(part: str, magnitude: int) -> MetricSpec:
    """Declare one noise source at one stated magnitude.

    Parameters
    ----------
    part : `str`
        ``"photon"``, ``"sky"`` or ``"read"``.
    magnitude : `int`
        The stated catalog magnitude.

    Returns
    -------
    spec : `MetricSpec`
        A context run metric in magnitudes, model-derived.
    """
    return MetricSpec(
        name=model_noise_metric_name(part, magnitude),
        definition_version=1,
        unit="mag",
        checkpoint=Checkpoint.PHOTOMETRY,
        levels=_RUN_ONLY,
        better=Direction.LOWER,
        meaning=(
            f"The {part} noise of one measurement of a star of catalog magnitude {magnitude}, in "
            "magnitudes, as the noise model predicts it."
        ),
        decisions=("systematic floor, flats and comparison stars",),
        estimator=_NOISE_PART_ESTIMATOR[part],
        sample_definition=_NOISE_MODEL_SAMPLE,
        band=_NOISE_MODEL_BAND,
        computed_by=_NOISE_MODEL_COMPUTED_BY,
        uncertainty_kind=UncertaintyKind.MODEL_DERIVED,
        uncertainty_method=_NOISE_MODEL_UNCERTAINTY,
        register_entry="PHO-17",
        purpose=MetricPurpose.CONTEXT,
        purpose_reason=(
            "A reader who sees more scatter than the saved flux errors predict needs to know which "
            "source dominates at the star's magnitude: photon noise falls with brightness, sky and read "
            "noise do not, and scintillation sets a floor."
        ),
    )


_SCINTILLATION_ESTIMATOR = (
    "Young's formula as Dravins and others wrote it: 0.09 * D ** (-2/3) * X ** 1.75 * exp(-h / 8000) / "
    "sqrt(2 t), for the aperture diameter D in centimeters, the median airmass X of the frames "
    "whose headers gave one, the site height h in meters and the median exposure t in seconds, times "
    "1.0857 to give magnitudes. D is the focal length over the focal ratio of the optic the frames "
    "were taken with, from the configuration. The site height is not known (the configuration holds 0 "
    "for unknown), so h = 0 is used and the row is marked assumed. No bound is claimed: the site's real "
    "height would lower the value (about 12 percent for each kilometer), while measured coefficients run "
    "about 1.5 times Young's (Osborn et al. 2015). No site-dependent factor is applied. "
    "The frames' airmass is read from their headers and never taken from a default."
)
_NOISE_MODEL_METRICS: tuple[MetricSpec, ...] = (
    *(
        _noise_model_metric(part, magnitude)
        for magnitude in resolve(NOISE_MODEL_MAGNITUDES).value
        for part in NOISE_MODEL_PARTS
    ),
    MetricSpec(
        name=PHOTOMETRY_MODEL_NOISE_SCINTILLATION_MAG,
        definition_version=1,
        unit="mag",
        checkpoint=Checkpoint.PHOTOMETRY,
        levels=_RUN_ONLY,
        better=Direction.LOWER,
        meaning=(
            "The scintillation noise of one measurement of any star, in magnitudes, as Young's formula "
            "predicts it. It does not depend on the star's magnitude."
        ),
        decisions=("systematic floor, flats and comparison stars",),
        estimator=_SCINTILLATION_ESTIMATOR,
        sample_definition=(
            "The run's dominant session: its median exposure, the median airmass of its frames whose "
            "headers gave one, and the optic of its frames."
        ),
        band="Not applicable: scintillation does not depend on the band at this level of detail.",
        computed_by=_NOISE_MODEL_COMPUTED_BY,
        uncertainty_kind=UncertaintyKind.MODEL_DERIVED,
        uncertainty_method=_NOISE_MODEL_UNCERTAINTY,
        register_entry="PHO-17",
        purpose=MetricPurpose.CONTEXT,
        purpose_reason=(
            "Scintillation does not shrink with a brighter star, so it is the noise floor of a bright "
            "target and a reader needs it beside the other sources."
        ),
    ),
)

_WINDOW_COMPUTED_BY = "pipelines.photometry.processing.observing_window.strongest_window_peaks"
_WINDOW_SAMPLE = (
    "The distinct exposure starts of the run's measured frames (every point of every light curve), "
    "over all sessions. Missing when the run is a single night, which has no daily echo to measure."
)


def _window_metrics(rank: int) -> tuple[MetricSpec, MetricSpec]:
    """Declare the frequency and power of one alias peak.

    Parameters
    ----------
    rank : `int`
        The peak's rank by power, 1 for the strongest.

    Returns
    -------
    frequency_spec, power_spec : `tuple` [`MetricSpec`, `MetricSpec`]
        Two context run metrics.
    """
    common = {
        "definition_version": 1,
        "checkpoint": Checkpoint.PHOTOMETRY,
        "levels": _RUN_ONLY,
        "better": Direction.NONE,
        "decisions": ("which nights to add to break an alias",),
        "sample_definition": _WINDOW_SAMPLE,
        "band": "Not applicable: the window depends only on the frame times.",
        "computed_by": _WINDOW_COMPUTED_BY,
        "uncertainty_kind": UncertaintyKind.NONE,
        "uncertainty_method": "No uncertainty is reported. The window is computed exactly from the times.",
        "register_entry": "PHO-18",
        "purpose": MetricPurpose.CONTEXT,
        "purpose_reason": (
            "Two periods whose frequencies differ by an alias frequency cannot be told apart by this "
            "run. A reader who wants to break an alias needs to know the frequencies and how strong "
            "each is."
        ),
    }
    frequency = MetricSpec(
        name=window_alias_frequency_metric_name(rank),
        unit="1/d",
        meaning=(
            f"The frequency, in cycles per day, of the number {rank} peak of the window function of the "
            "run's frame times. Two periods P and P' with 1/P - 1/P' equal to it are aliases of each other."
        ),
        estimator=(
            "The Lomb-Scargle power of a constant signal sampled at the frame times, with the mean not "
            "removed, on a grid five samples wide across each 1/span peak, from two peak widths up to "
            "2 cycles per day. The local maxima of that power are ranked by power, and the rank-"
            f"{rank} one is stored. The window is 1 at zero frequency; that central peak is left out."
        ),
        **common,
    )
    power = MetricSpec(
        name=window_alias_power_metric_name(rank),
        unit="fraction",
        meaning=(
            f"The window function's power at the number {rank} alias peak, from 0 to 1 (1 is the central "
            "peak at zero frequency). A value near 1 means the schedule cannot separate periods that "
            "differ by that frequency."
        ),
        estimator="The power of the peak whose frequency the matching metric stores.",
        **common,
    )
    return frequency, power


_WINDOW_METRICS: tuple[MetricSpec, ...] = tuple(
    spec for rank in resolve(WINDOW_ALIAS_RANKS).value for spec in _window_metrics(rank)
)

_AMPLITUDE_REVIEW_DATE = datetime.date(2027, 4, 30)
_AMPLITUDE_COMPUTED_BY = (
    "pipelines.photometry.post_processing.record_target_amplitude.target_amplitude_measurements"
)
_AMPLITUDE_QUESTION = (
    "How much of its known amplitude does the target's own light curve show once its phase coverage is "
    "enough, and how far is the VSX catalog's range from the one measured here? Few targets have both "
    "a period and a covered cycle, so the comparison has not been made."
)

_AMPLITUDE_METRICS: tuple[MetricSpec, ...] = (
    MetricSpec(
        name=PHOTOMETRY_TARGET_LIGHT_CURVE_AMPLITUDE_MAG,
        definition_version=1,
        unit="mag",
        checkpoint=Checkpoint.PHOTOMETRY,
        levels=_RUN_ONLY,
        better=Direction.NONE,
        meaning=(
            "The amplitude of the target star's own light curve, folded on its period: the difference "
            "between its faintest and brightest bin medians. Source: the light curve."
        ),
        decisions=("when the light curve is good enough",),
        estimator=(
            "The target star is the catalog-identified star nearest the target's position, within 30 "
            "arcseconds. Its normalized (or detrended) brightness is turned into magnitudes and folded "
            "on a period: the star's own periodogram result when the search called it detected or "
            "possible, else the period VSX lists. The fold is cut into 10 equal bins of phase. The "
            "amplitude is stored when at least 8 bins hold at least 3 points; it is then the largest "
            "bin median minus the smallest. A sharp minimum narrower than a tenth of the period is "
            "smoothed and the amplitude reads too small."
        ),
        sample_definition=(
            "The target star's light-curve points. Missing when the target star is not found, has no "
            "period, or the fold fills too few bins."
        ),
        band="The run's filter; differential brightness, so it is not tied to a catalog band.",
        computed_by=_AMPLITUDE_COMPUTED_BY,
        uncertainty_kind=UncertaintyKind.STATISTICAL_1_SIGMA,
        uncertainty_method=(
            "The standard errors of the two bin medians added in quadrature; each is 1.2533 times 1.4826 "
            "times the median absolute deviation over the square root of the bin's point count. The "
            "smoothing of a narrow minimum is not included."
        ),
        register_entry="PHO-19",
        purpose=MetricPurpose.EXPLORATORY,
        exploratory_question=_AMPLITUDE_QUESTION,
        review_date=_AMPLITUDE_REVIEW_DATE,
    ),
    MetricSpec(
        name=PHOTOMETRY_TARGET_PHASE_COVERAGE_FRACTION,
        definition_version=1,
        unit="fraction",
        checkpoint=Checkpoint.PHOTOMETRY,
        levels=_RUN_ONLY,
        better=Direction.HIGHER,
        meaning="The share of the 10 phase bins of the target's folded light curve that hold enough points.",
        decisions=("when the light curve is good enough",),
        estimator=(
            "The number of phase bins with at least 3 points over 10, for the fold the amplitude uses. "
            "The amplitude counts as covered at 0.8 or more."
        ),
        sample_definition="The target star's light-curve points. Missing when there is no period to fold on.",
        band="The run's filter.",
        computed_by=_AMPLITUDE_COMPUTED_BY,
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method="No uncertainty is reported. The value is a count over 10.",
        register_entry="PHO-19",
        purpose=MetricPurpose.CONTEXT,
        purpose_reason=(
            "A reader judging a missing light-curve amplitude needs to know whether the cycle was "
            "covered, and by how much."
        ),
    ),
    MetricSpec(
        name=PHOTOMETRY_TARGET_CATALOG_AMPLITUDE_MAG,
        definition_version=1,
        unit="mag",
        checkpoint=Checkpoint.PHOTOMETRY,
        levels=_RUN_ONLY,
        better=Direction.NONE,
        meaning=(
            "The size of the target's brightness range as the AAVSO Variable Star Index lists it. "
            "Source: the VSX catalog, not this run."
        ),
        decisions=("when the light curve is good enough",),
        estimator=(
            "The faint magnitude minus the bright magnitude of the nearest typed VSX entry within 3 "
            "arcseconds of the target star, or the amplitude itself when VSX lists the range that way. "
            "It is a catalog value for the band VSX names (stored on the star), often from old or visual "
            "data, and is not converted to this telescope's band."
        ),
        sample_definition=(
            "The target star's saved VSX entry. Missing when the star was never asked about VSX, VSX "
            "lists no such variable, or the entry gives no range."
        ),
        band="The band VSX names for the entry, as VSX writes it.",
        computed_by=_AMPLITUDE_COMPUTED_BY,
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method="No uncertainty is reported. VSX lists none for the range.",
        register_entry="PHO-19",
        purpose=MetricPurpose.CONTEXT,
        purpose_reason=(
            "The photometry finish line is measured against the target's known amplitude. When the "
            "light curve cannot give one, the catalog value is the only number there is, and it is "
            "labeled by its source."
        ),
    ),
)

# The noise model, the alias peaks and the target amplitude. They have record
# steps of their own (`record_noise_budget`, `record_period_sensitivity` and
# `record_target_amplitude`), so the main record step emits none of them.
PHOTOMETRY_SCIENCE_OUTCOME_METRIC_NAMES: frozenset[str] = frozenset(
    spec.name for spec in (*_NOISE_MODEL_METRICS, *_WINDOW_METRICS, *_AMPLITUDE_METRICS)
)


PHOTOMETRY_METRICS: tuple[MetricSpec, ...] = (
    _count_metric(
        PHOTOMETRY_STARS_PROCESSED,
        "How many stars the run saved a light curve for.",
        "Count of the measured stars, merged across sessions, whose light curve reached the "
        "signal-to-noise floor in at least one exposure group. The difference from the stars-found "
        "metric is the number of measured stars that were not saved.",
        "Every star the run saved, merged across sessions.",
        "It says how many light curves the run left in the star catalog, which a rerun replaces.",
        better=Direction.HIGHER,
    ),
    _count_metric(
        PHOTOMETRY_STARS_FOUND,
        "How many stars the run measured.",
        "Count of the stars measured in the frames, from the stack's star list, merged across "
        "sessions. Every one of them is measured; the stars-processed metric counts the ones that "
        "were saved.",
        "Every star the run measured, merged across sessions.",
        "It says how large the field's sample was; every other count is read against it.",
        better=Direction.HIGHER,
    ),
    _count_metric(
        PHOTOMETRY_FRAMES_PROCESSED,
        "How many frames contributed to the run's light curves.",
        "Frames in all sessions, minus the frames rejected as global ensemble outliers, minus the "
        "frames left out for an unreadable DATE-OBS header.",
        "Every frame of every session of the run.",
        "A run with few frames says little about variability, and the rejection gate is read against it.",
        better=Direction.HIGHER,
    ),
    _count_metric(
        PHOTOMETRY_VARIABLE_CANDIDATE_COUNT,
        "How many stars the variable-star rule flagged, before sessions were merged.",
        "Count of the candidates the per-session variability analysis returned, summed over sessions. "
        "A star flagged in two sessions counts twice.",
        "The stars of every session that passed the candidate rule.",
        "A count is only a count: it must be read with the detectable-amplitude and discrimination checks.",
    ),
    _count_metric(
        PHOTOMETRY_CROSS_SESSION_MATCH_COUNT,
        "How many stars were matched between observing sessions by sky position.",
        "Count of the stars that appear in more than one session after the cross-session match.",
        "The stars of every session of a run that has more than one.",
        "A match count of zero for a multi-session run means the sessions were not joined.",
        better=Direction.HIGHER,
    ),
    _count_metric(
        PHOTOMETRY_LONG_TERM_VARIABLE_CANDIDATE_COUNT,
        "How many stars varied between sessions.",
        "Count of the candidates found by comparing each star's mean brightness across sessions.",
        "The stars matched across sessions.",
        "These are the variables a single night cannot show, kept next to the single-night count.",
    ),
    _count_metric(
        PHOTOMETRY_SIMBAD_NAMED_STAR_COUNT,
        "How many of the stack's stars SIMBAD gives a name to.",
        "Count of the stars in the stack star list whose catalog values come from SIMBAD.",
        "The stars of the stack star list.",
        "It shows how much of the star naming comes from SIMBAD rather than from Gaia alone.",
    ),
    _count_metric(
        PHOTOMETRY_CATALOG_MATCHED_STAR_COUNT,
        "How many stars matched a catalog entry.",
        "Count of the stars in the catalog-matched bucket of the star identification step.",
        "The stars of the run.",
        "It is the first of three identification buckets and is read with the other two.",
        better=Direction.HIGHER,
    ),
    _count_metric(
        PHOTOMETRY_POSITION_ONLY_STAR_COUNT,
        "How many stars were seen but matched no catalog entry.",
        "Count of the stars in the position-only bucket of the star identification step.",
        "The stars of the run.",
        "It is the second of three identification buckets and is read with the other two.",
    ),
    _count_metric(
        PHOTOMETRY_UNRESOLVED_STAR_COUNT,
        "How many stars could not be placed on the sky.",
        "Count of the stars in the unresolved bucket of the star identification step.",
        "The stars of the run.",
        "It is the third of three identification buckets and is read with the other two.",
        better=Direction.LOWER,
    ),
    _count_metric(
        PHOTOMETRY_STARS_WITH_SCATTER,
        "How many stars had a measured scatter.",
        "Count of the stars whose coefficient of variation was found, which needs a light curve with "
        "three or more usable points.",
        "The stars of the run.",
        "It is the number the scatter-population check is read against.",
        better=Direction.HIGHER,
    ),
    _count_metric(
        PHOTOMETRY_NOISE_MODEL_STAR_COUNT,
        "How many stars the run's noise model could be fitted from.",
        "Count of the stars that kept an instrumental magnitude and a nonzero scatter from the "
        "per-session analysis, which the noise-model fit takes as input.",
        "The stars of the run.",
        "A thin sample makes the noise model unreliable, and the scatter-population check reads it.",
        better=Direction.HIGHER,
        register_entry="PHO-17",
    ),
    _count_metric(
        PHOTOMETRY_SATURATED_POINTS_REMOVED_COUNT,
        "How many saturated points were taken out of the stars' light curves.",
        "Sum, over the stars of the run, of the points removed because the star was saturated in that "
        "frame (a saturated pixel share of 0.1 percent of the aperture or more). The star records keep "
        "their own counts in `saturated_points_removed`.",
        "The stars of the run, one count for each star.",
        "A saturated point does not follow the star's brightness, so it is left out of every statistic. "
        "The count shows how much that cost, so the removal is not silent.",
        better=Direction.LOWER,
        register_entry="PHO-17",
    ),
    _count_metric(
        PHOTOMETRY_STARS_WITH_SATURATED_POINTS_COUNT,
        "How many stars lost at least one saturated point.",
        "Count of the stars whose light curve had one or more saturated points removed. Some of them "
        "were saturated in every frame and have no light curve; each says so in its "
        "`light_curve_withheld_reason`.",
        "The stars of the run.",
        "It shows how many stars the saturation removal touched, next to the count of points removed.",
        better=Direction.LOWER,
        register_entry="PHO-17",
    ),
    _count_metric(
        PHOTOMETRY_SESSIONS_TIED_COUNT,
        "How many sessions were scaled onto the reference session's brightness scale.",
        "Count of the sessions, other than the reference session, whose normalized levels were "
        "multiplied by the factor found from the stars they share with the reference session.",
        "The sessions of a run that joined several sessions.",
        "A tied session's level can be compared with the others; the count shows how many were.",
        better=Direction.HIGHER,
        register_entry="PHO-14",
    ),
    _count_metric(
        PHOTOMETRY_SESSIONS_UNTIED_COUNT,
        "How many sessions could not be tied to the reference session.",
        "Count of the sessions, other than the reference session, left as measured because fewer "
        "than the minimum number of usable tie stars were shared with the reference session, or "
        "because the session had no plate solution. Each reason is in the job's warnings.",
        "The sessions of a run that joined several sessions.",
        "An untied session's level is on its own scale, so its change between sessions is not "
        "reported as comparable. The count keeps that visible.",
        better=Direction.LOWER,
        register_entry="PHO-14",
    ),
    _measurement_metric(
        PHOTOMETRY_SESSION_TIE_SPREAD_FRACTION,
        "fraction",
        "How much the tie stars' level ratios scatter, in the worst tied session.",
        "For each tied session, 1.4826 times the median absolute deviation of the logarithm of the "
        "tie stars' level ratios (reference session over this session), after clipping. The value "
        "is the largest over the tied sessions. 0.1 means 10 percent.",
        "The tie stars of every tied session.",
        "The tie factor is only as good as the stars agree on it. A wide spread means the two "
        "sessions differ by more than one common factor.",
        "pipelines.photometry.session_tie.measure_session_tie",
        register_entry="PHO-14",
    ),
    _measurement_metric(
        PHOTOMETRY_SCINTILLATION_COEFFICIENT,
        "",
        "The multiplier on Young's scintillation prediction that the flux errors carry.",
        "For each session, the weighted least-squares fit of the comparison stars' scatter beyond their "
        "CCD errors against Young's prediction for each frame, as a square root (kept between 0.5 and "
        "3, or the factor 1.5 when the session has too few stars or frames). The value is the median "
        "over the sessions.",
        "The sessions of the run.",
        "The CCD equation has no scintillation term. This is the size of the term that was added, so a "
        "reader can see whether the air, the site height or the telescope changed it. 1 means Young's "
        "formula as written.",
        "pipelines.photometry.processing.scintillation_term.build_scintillation_term",
        better=Direction.NONE,
        register_entry="PHO-17",
    ),
    _measurement_metric(
        PHOTOMETRY_SCINTILLATION_TERM_MEDIAN_MAG,
        "mag",
        "The size of the scintillation term in a point's error, in the median frame.",
        "For each session, Young's prediction for each frame times the coefficient, as a fraction of "
        "flux in magnitudes (1.0857 times the fraction), taken at the median frame. The value is the "
        "median over the sessions.",
        "The sessions of the run.",
        "It is the floor under a bright star's scatter that no exposure of this length can go below. "
        "A star that scatters less than it is not noise-limited by the air.",
        "pipelines.photometry.processing.scintillation_term.build_scintillation_term",
        better=Direction.NONE,
        register_entry="PHO-17",
    ),
    _count_metric(
        PHOTOMETRY_SCINTILLATION_NOT_MEASURED_COUNT,
        "How many sessions have a scintillation coefficient that was not measured.",
        "Count of the sessions whose coefficient is the documented fallback factor, was limited to the "
        "plausible range, or was not found at all. The reason of each is in its `sessionScintillation` "
        "record.",
        "The sessions of the run.",
        "A measured coefficient follows the session's own comparison stars. A fallback does not, so the "
        "count shows how many sessions have a term that is only a published estimate.",
        better=Direction.LOWER,
        register_entry="PHO-17",
    ),
    _measurement_metric(
        PHOTOMETRY_LIGHT_CURVE_SCATTER_RMS_MEDIAN_MAG,
        "mag",
        "The typical RMS scatter of a star's light curve in this run, in magnitudes.",
        "For each star with three or more usable points, the sample standard deviation (RMS about the "
        "mean) of its detrended (else normalized, else raw) flux divided by the mean flux, turned into "
        "magnitudes as 2.5 log10(1 + ratio). The value is the median of those per-star numbers over "
        "the stars, rounded to 4 decimals. The summary field `light_curve_scatter_rms_mag` holds this "
        "same median, despite the shorter name. The star records were not screened for variables "
        "first, so a few variables lift it only a little.",
        "The stars with three or more positive flux points.",
        "It sets what variability the run could ever detect: a 0.3 mag scatter hides a 0.05 mag variable.",
        "pipelines.photometry.processing.variability_analyzer.median_light_curve_scatter_mag",
    ),
    _measurement_metric(
        PHOTOMETRY_COMPARISON_SCATTER_OVER_PREDICTED,
        "",
        "How many times more the comparison stars scatter than their errors predict, in the worst session.",
        "For each session, the median scatter of its comparison stars' normalized light curves "
        "(2.5 log10(1 + CV)) divided by the error the propagated uncertainties predict for the same points. "
        "The value is the largest ratio over the sessions. A session with no predicted error is left out.",
        "The comparison set of every session that was normalized.",
        "A clear night gives 1.3 to 1.7, patchy cloud far more, and the comparison-ensemble check "
        "fails above 5.",
        "pipelines.photometry.post_processing.record_quality.worst_comparison_scatter_ratio",
        register_entry="PHO-02",
    ),
    _measurement_metric(
        PHOTOMETRY_CORNER_DISPLACEMENT_P95_PX,
        "px",
        "How far rotation and scale change moved a corner of the field, in the worst session.",
        "For each session, the 95th percentile over its frames of the displacement of a frame corner by "
        "the fitted rotation and scale change (a pure shift gives zero). The value is the largest over "
        "the sessions. Sessions with no rotation and scale fitted are left out.",
        "The aligned frames of every session.",
        "A field that turned lands each star on different pixels, whose flat-field error differs from "
        "frame to frame, and the registration check fails above 1 px.",
        "pipelines.photometry.pre_processing.frame_photometry.summarize_centroid_shifts",
        register_entry="PHO-04",
    ),
    _measurement_metric(
        PHOTOMETRY_CENTROID_FALLBACK_FRACTION,
        "fraction",
        "The share of star measurements that kept the aligned position, in the worst session.",
        "For each session, the number of star measurements whose own centroid was refused divided by "
        "the number of star measurements. The value is the largest share over the sessions.",
        "Every star in every aligned frame of every session.",
        "Above one in five, the global shift does not fit the stars well enough to trust the rest, and the "
        "registration check fails there.",
        "pipelines.photometry.pre_processing.frame_photometry.summarize_centroid_shifts",
        register_entry="PHO-04",
    ),
    _gate_metric(
        PHOTOMETRY_GATE_ENSEMBLE_FRAME_REJECTION,
        "fraction",
        "Whether many frames were thrown out as global ensemble outliers.",
        "The value is the rejected frames divided by the frames that contributed. The limit is 0.25. The "
        "check fails when at least 5 frames and at least that share were rejected, and is not checked "
        "with fewer than 5 frames.",
        "The frames of all sessions.",
    ),
    _gate_metric(
        PHOTOMETRY_GATE_CAPTURE_TIMESTAMPS,
        "count",
        "Whether every frame had a usable capture time.",
        "The value is the number of frames left out for a missing or unreadable capture time. The "
        "limit is 0. The check fails above 0.",
        "The frames of all sessions.",
    ),
    _gate_metric(
        PHOTOMETRY_GATE_SESSION_CONTENT,
        "count",
        "Whether every session produced light curves.",
        "The gate stores no number. It fails when any session produced no light curves and is not checked "
        "when the run had no sessions, so the stored value is always not measured.",
        "The sessions of the run.",
    ),
    _gate_metric(
        PHOTOMETRY_GATE_SESSION_PLATE_SOLVE,
        "count",
        "Whether every session could be plate-solved for cross-session matching.",
        "The value is the number of sessions that could not be plate-solved. The limit is 0. The check "
        "fails above 0 and is not checked for a single session.",
        "The sessions of the run.",
    ),
    _gate_metric(
        PHOTOMETRY_GATE_PHOTOMETRY_WORK,
        "",
        "Whether the run found any frames to measure.",
        "The gate stores no number. It fails when stage 1 found nothing to measure (no frame in the "
        "filter, or no frame with a capture time), so the stored value is always not measured.",
        "The frames the run was given.",
    ),
    _gate_metric(
        PHOTOMETRY_GATE_COMPARISON_ENSEMBLE,
        "count",
        "Whether each session's comparison set was large enough, fixed and well behaved.",
        "The value is the number of stars in the smallest session's comparison set. The limit is 5. The "
        "check fails when a set is below the limit, when a set changes size from frame to frame, or "
        "when the comparison stars scatter more than 5 times what their errors predict; the ratio "
        "is stored by the comparison-scatter metric. It is not checked when no session was normalized.",
        "The comparison set of every session that was normalized.",
        register_entry="PHO-02",
    ),
    _gate_metric(
        PHOTOMETRY_GATE_REGISTRATION_CORNER_DISPLACEMENT,
        "px",
        "Whether each frame's plate solution placed the stars well enough.",
        "The value is the largest 95th-percentile corner displacement of a frame beyond the shift of its "
        "middle, in pixels. The limit is 1 px. The check fails when that passes the limit or when the "
        "centroid fallback share passes its own limit (stored by its own metric), so the outcome can "
        "be failed with the value under the limit. It is not checked when no session has a per-star "
        "summary. The older metric photometry.gate_registration_drift (the largest offset of any star "
        "from the first frame, limit 20 px) is no longer written; its stored rows stay as history.",
        "The frame mappings of every session.",
        register_entry="PHO-04",
    ),
    _gate_metric(
        PHOTOMETRY_GATE_SCATTER_POPULATION,
        "count",
        "Whether enough stars have a measured scatter to say what normal scatter is.",
        "The value is the number of stars counted by the test that applied: the stars with a scatter "
        "against the limit 10, or, once a noise model was attempted, the stars it was fitted from "
        "against its own limit. The limit is stored next to the value, so the two are told apart. The "
        "check is not checked below the limit and never fails.",
        "The stars with three or more points, or the stars the noise model can use.",
    ),
    _gate_metric(
        PHOTOMETRY_GATE_VARIABILITY_DISCRIMINATION,
        "",
        "Whether the variability score ranks cataloged variables above other stars.",
        "The value is the area under the ROC curve (AUC) of the score against the catalog labels. The "
        "limit is 0.7. The check fails when the AUC is under the limit or not above chance at the 5% "
        "level, and is not checked with fewer than 10 cataloged variables or 30 unlisted stars.",
        "The stars with a light curve that a catalog lists as variable, against those no catalog lists.",
        register_entry="PHO-08",
    ),
    _gate_metric(
        PHOTOMETRY_GATE_DETECTABLE_AMPLITUDE,
        "mag",
        "Whether the run's noise level would let a small variable be flagged.",
        "The value is the smallest peak-to-peak amplitude of a sinusoid the run's noise model (else its "
        "CV cutoff) could flag. The limit is 0.3 mag. The check fails above the limit and is not checked "
        "when the run has neither a noise model nor a cutoff.",
        "The stars of the run, through the noise model or the cutoff.",
        register_entry="PHO-09",
    ),
    _gate_metric(
        PHOTOMETRY_GATE_FLUX_UNCERTAINTY,
        "mag",
        "Whether the per-point errors can be trusted, and how large they are.",
        "The value is the median over all points of 1.0857 x sigma / flux, in magnitudes. No limit "
        "applies. The check passes with a known gain and is not checked when no light curve has errors "
        "or when the gain was assumed to be 1 e-/ADU; the value is then stored as an assumed value, "
        "so it is only a guide.",
        "Every point of every normalized light curve that carries an error.",
        register_entry="PHO-02",
    ),
    _gate_metric(
        PHOTOMETRY_GATE_TARGET_CROWDING,
        "",
        "Whether a bright neighbor lies close enough to the target star to add to its light.",
        "The value is the peak of the target's nearest neighbor divided by the target's own peak. The "
        "limit is 0.1. The check fails when a neighbor of at least that share of the target's peak "
        "lies within the aperture radius plus 1.5 star widths. It is not checked when the run has no "
        "single target star with a recorded crowding.",
        "The target star of the run, measured on the reference frame.",
        register_entry="PHO-02",
    ),
    _zero_point_metric(
        PHOTOMETRY_CATALOG_ZERO_POINT_GAIA_G_MAG,
        "Gaia G",
        "Gaia G magnitudes (330 to 1050 nm), against the frame's own filter. The L filter and the sensor "
        "response differ from G, so the offset is not a standard-system zero point.",
    ),
    _zero_point_metric(
        PHOTOMETRY_CATALOG_ZERO_POINT_SIMBAD_V_MAG,
        "SIMBAD V",
        "Johnson V magnitudes from SIMBAD, against the frame's own filter. The L filter and the sensor "
        "response differ from V, so the offset depends on star color and is not a standard-system "
        "zero point.",
    ),
    MetricSpec(
        name=PHOTOMETRY_CATALOG_ZERO_POINT_COLOR_SLOPE,
        definition_version=1,
        unit="",
        checkpoint=Checkpoint.PHOTOMETRY,
        levels=_ZERO_POINT_FRAME_ONLY,
        better=Direction.NONE,
        meaning="How much a star's offset changes for each magnitude of its B-V color, in one frame.",
        estimator=(
            "The Theil-Sen slope of the offset (catalog magnitude plus 2.5 log10 of the flux, not the "
            "change from the star's reference) of the fixed set's stars that pass the cuts in this "
            "frame, against the star's B-V color, in magnitudes per magnitude. It is stored only for "
            "SIMBAD V sessions, and fitted only when at least 20 used stars have a B-V color spanning at "
            "least 0.4 mag (5th to 95th percentile). Gaia G stars carry no color in this library, so a "
            "Gaia G session stores no slope. The slope is not applied to the zero point."
        ),
        sample_definition="The used stars of the session's SIMBAD V fixed set that have a B-V color.",
        band="SIMBAD V against the frame's own filter.",
        computed_by="pipelines.photometry.processing.catalog_zero_point.differential_frame_estimates",
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method="No uncertainty is reported.",
        register_entry="PHO-15",
        purpose=MetricPurpose.EXPLORATORY,
        exploratory_question=(
            "Does a star's color move its offset enough to matter for the zero point, and is the slope "
            "steady from frame to frame? No transmission curve of the L filter is held, so the size to "
            "expect is not known."
        ),
        review_date=_ZERO_POINT_REVIEW_DATE,
    ),
    _star_sample_error_metric(
        PHOTOMETRY_CATALOG_ZERO_POINT_STAR_SAMPLE_ERROR_GAIA_G_MAG,
        "Gaia G",
        PHOTOMETRY_CATALOG_ZERO_POINT_GAIA_G_MAG,
    ),
    _star_sample_error_metric(
        PHOTOMETRY_CATALOG_ZERO_POINT_STAR_SAMPLE_ERROR_SIMBAD_V_MAG,
        "SIMBAD V",
        PHOTOMETRY_CATALOG_ZERO_POINT_SIMBAD_V_MAG,
    ),
    *_NOISE_MODEL_METRICS,
    *_WINDOW_METRICS,
    *_AMPLITUDE_METRICS,
    camera_without_profile_spec("photometry"),
    needs_astrometry_spec("photometry"),
    notice_spec(
        PHOTOMETRY_NOTICE_SESSION_WITHOUT_COMPARISON_STARS,
        Checkpoint.PHOTOMETRY,
        SubjectLevel.RUN,
        "count",
        "Whether a session's light curves could not be divided by comparison stars.",
        "The number of sessions that had fewer than two usable comparison stars, so their light curves "
        "kept raw flux. Their variable-star candidates are dropped, and when another session was "
        "normalized their light curves are left out of the merged light curves. The reason names, for "
        "each session, how many stars passed each rule of the comparison-star choice.",
        "pipelines.photometry.post_processing.record_quality.session_without_comparison_stars_notice_measurement",
        (
            "Raw flux follows the sky's transparency and the airmass. Merged with another night's "
            "normalized flux it makes every star look variable, so a person should know which nights "
            "were left out and why."
        ),
    ),
    notice_spec(
        PHOTOMETRY_NOTICE_LOGGED_WARNINGS,
        Checkpoint.PHOTOMETRY,
        SubjectLevel.RUN,
        "count",
        "Whether the run logged warnings that have no row of their own.",
        "The number of different warnings the run logged (a warning repeated for every frame counts "
        "once), such as a catalog server that did not answer, a camera profile with no gain for the "
        "frames' settings, or a period search that failed. The reason lists them with how often each "
        "was logged.",
        "pipelines.photometry.post_processing.record_quality.logged_warnings_notice_measurement",
        (
            "A warning that is only in the log is easy to miss, so the job lists it with the run's "
            "failed checks."
        ),
    ),
    notice_spec(
        PHOTOMETRY_NOTICE_STARS_WITHOUT_LIGHT_CURVE,
        Checkpoint.PHOTOMETRY,
        SubjectLevel.RUN,
        "count",
        "Whether stars of the target, inside the stack's field, got no light curve.",
        "The number of the target's stars inside the stack's field that have no saved light curve. The "
        "reason gives the count for each cause (not in the stack's detections, merged into a brighter "
        "neighbor, no signal on the reference frame, saturated in every frame, below the signal-to-noise "
        "floor and so on), then lists the brightest stars with a plain sentence each.",
        "pipelines.photometry.post_processing.record_quality.stars_without_light_curve_notice_measurement",
        (
            "A bright star with no light curve looks like a gap in the survey. The reason says whether the "
            "star was never seen, was too faint, or was too bright, so no cause is lost silently."
        ),
    ),
)


PHOTOMETRY_FRAME_COVERAGE_FRACTION = "photometry.frame_coverage_fraction"
PHOTOMETRY_VARIABILITY_CALL_MARGIN = "photometry.variability_call_margin"

_LIGHT_CURVE_ONLY = (SubjectLevel.LIGHT_CURVE,)
_LIGHT_CURVE_PURPOSE_REASON = (
    "A reader decides from it how far to trust this star's light curve and its variability call."
)

# The judgements about one star's light curve. They are fields of the light
# curve's ``quality`` group, and the record step does not emit them yet, so
# they are kept apart from `PHOTOMETRY_METRICS`.
PHOTOMETRY_PRODUCT_METRICS: tuple[MetricSpec, ...] = (
    MetricSpec(
        name=PHOTOMETRY_FRAME_COVERAGE_FRACTION,
        definition_version=1,
        unit="fraction",
        checkpoint=Checkpoint.PHOTOMETRY,
        levels=_LIGHT_CURVE_ONLY,
        better=Direction.HIGHER,
        meaning="The share of the session's frames in which the star has a usable flux point.",
        decisions=("trust in the light curve", "comparison star choice"),
        estimator=(
            "Frames with a usable (unrejected) flux point divided by the frames of the session the star "
            "was measured across. A star missing from many frames has a short, gappy light curve, so a "
            "period or a variability call made from it is weak."
        ),
        sample_definition="One star's light curve in one session.",
        band="The band of the star's light curve.",
        computed_by="pipelines.photometry.pre_processing.assess_input_quality.assess_input_quality",
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method="No uncertainty is reported.",
        purpose=MetricPurpose.DECISION,
        purpose_reason=_LIGHT_CURVE_PURPOSE_REASON,
        product=QualityProduct.LIGHT_CURVE,
        is_headline=True,
    ),
    MetricSpec(
        name=PHOTOMETRY_VARIABILITY_CALL_MARGIN,
        definition_version=1,
        unit="",
        checkpoint=Checkpoint.PHOTOMETRY,
        levels=_LIGHT_CURVE_ONLY,
        better=Direction.NONE,
        meaning="How far the star's scatter sits from the cutoff that makes it a variable candidate.",
        decisions=("trust in the variability call",),
        estimator=(
            "The star's coefficient of variation minus the run's adaptive cutoff, divided by the median "
            "absolute deviation of the run's coefficients of variation. Positive means the star is "
            "flagged variable. A value near zero means the call could go either way. The cutoff is the "
            "entry's limit."
        ),
        sample_definition="One star's light curve, against all the stars of the run.",
        band="The band of the star's light curve.",
        computed_by="pipelines.photometry.post_processing.assess_output_quality.assess_output_quality",
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method="No uncertainty is reported.",
        purpose=MetricPurpose.DECISION,
        purpose_reason=_LIGHT_CURVE_PURPOSE_REASON,
        product=QualityProduct.LIGHT_CURVE,
    ),
)
