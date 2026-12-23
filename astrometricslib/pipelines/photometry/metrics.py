"""The quality metrics the photometry pipeline declares.

The metrics are the run's variable-candidate count, the Gaia G zero point of
each frame, the target's catalog amplitude and, on each star's light curve,
the frame coverage. The checks are the run's gates and notices; each is
stored with the run's job, with its outcome and limit. Nothing here measures
anything: `post_processing/record_quality.py` and its sibling record modules
store the values.

Names follow ``<checkpoint>.<snake_case>``. A gate's check is its name joined
to the prefix ``gate_``, or a name that says what the stored value is
(``photometry.gate_registration_corner_displacement``).
"""

import datetime

from astrometricslib.models.quality.check_spec import CheckSpec
from astrometricslib.models.quality.measurement import SubjectLevel
from astrometricslib.models.quality.metric_spec import (
    Checkpoint,
    Direction,
    MetricPurpose,
    MetricSpec,
    UncertaintyKind,
)
from astrometricslib.pipelines.shared.quality.notices import (
    camera_without_profile_spec,
    needs_astrometry_spec,
    notice_spec,
)

PHOTOMETRY_VARIABLE_CANDIDATE_COUNT = "photometry.variable_candidate_count"

PHOTOMETRY_CATALOG_ZERO_POINT_GAIA_G_MAG = "photometry.catalog_zero_point_gaia_g_mag"

# The metrics that come from the catalog zero point work. They are about
# frames, and a record step with no zero points emits none.
PHOTOMETRY_ZERO_POINT_METRIC_NAMES: frozenset[str] = frozenset({PHOTOMETRY_CATALOG_ZERO_POINT_GAIA_G_MAG})


# The target's amplitude, from its own light curve or from the VSX catalog,
# named for its source so that the two are never mixed.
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
PHOTOMETRY_GATE_PERIOD_CYCLES = "photometry.gate_period_cycles"
PHOTOMETRY_NOTICE_SESSION_WITHOUT_COMPARISON_STARS = "photometry.notice_session_without_comparison_stars"
PHOTOMETRY_NOTICE_LOGGED_WARNINGS = "photometry.notice_logged_warnings"
PHOTOMETRY_NOTICE_STARS_WITHOUT_LIGHT_CURVE = "photometry.notice_stars_without_light_curve"

_RUN_ONLY = (SubjectLevel.RUN,)
_NO_UNCERTAINTY = "No uncertainty is reported. The value is an exact count."
_BAND = "The filter the run was asked for. Every light frame of the target if no filter was named."
_ADAPTER_CLASS = "pipelines.photometry.runner.PhotometryPipelineAdapter"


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


_AMPLITUDE_COMPUTED_BY = (
    "pipelines.photometry.post_processing.record_target_amplitude.target_amplitude_measurements"
)

_AMPLITUDE_METRICS: tuple[MetricSpec, ...] = (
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

# The target's catalog amplitude has a record step of its own
# (`record_target_amplitude`), so the main record step does not emit it.
PHOTOMETRY_SCIENCE_OUTCOME_METRIC_NAMES: frozenset[str] = frozenset({
    PHOTOMETRY_TARGET_CATALOG_AMPLITUDE_MAG,
})


PHOTOMETRY_METRICS: tuple[MetricSpec, ...] = (
    _count_metric(
        PHOTOMETRY_VARIABLE_CANDIDATE_COUNT,
        "How many stars the variable-star rule flagged, before sessions were merged.",
        "Count of the candidates the per-session variability analysis returned, summed over sessions. "
        "A star flagged in two sessions counts twice.",
        "The stars of every session that passed the candidate rule.",
        "A count is only a count: it must be read with the detectable-amplitude and discrimination checks.",
    ),
    _zero_point_metric(
        PHOTOMETRY_CATALOG_ZERO_POINT_GAIA_G_MAG,
        "Gaia G",
        "Gaia G magnitudes (330 to 1050 nm), against the frame's own filter. The L filter and the sensor "
        "response differ from G, so the offset is not a standard-system zero point.",
    ),
    *_AMPLITUDE_METRICS,
)

PHOTOMETRY_CHECKS: tuple[CheckSpec, ...] = (
    CheckSpec(
        PHOTOMETRY_GATE_ENSEMBLE_FRAME_REJECTION,
        "fraction",
        "Whether many frames were thrown out as global ensemble outliers.",
        (SubjectLevel.RUN,),
    ),
    CheckSpec(
        PHOTOMETRY_GATE_CAPTURE_TIMESTAMPS,
        "count",
        "Whether every frame had a usable capture time.",
        (SubjectLevel.RUN,),
    ),
    CheckSpec(
        PHOTOMETRY_GATE_SESSION_CONTENT,
        "count",
        "Whether every session produced light curves.",
        (SubjectLevel.RUN,),
    ),
    CheckSpec(
        PHOTOMETRY_GATE_SESSION_PLATE_SOLVE,
        "count",
        "Whether every session could be plate-solved for cross-session matching.",
        (SubjectLevel.RUN,),
    ),
    CheckSpec(
        PHOTOMETRY_GATE_PHOTOMETRY_WORK,
        "",
        "Whether the run found any frames to measure.",
        (SubjectLevel.RUN,),
    ),
    CheckSpec(
        PHOTOMETRY_GATE_COMPARISON_ENSEMBLE,
        "count",
        "Whether each session's comparison set was large enough, fixed and well behaved.",
        (SubjectLevel.RUN,),
    ),
    CheckSpec(
        PHOTOMETRY_GATE_REGISTRATION_CORNER_DISPLACEMENT,
        "px",
        "Whether each frame's plate solution placed the stars well enough.",
        (SubjectLevel.RUN,),
    ),
    CheckSpec(
        PHOTOMETRY_GATE_SCATTER_POPULATION,
        "count",
        "Whether enough stars have a measured scatter to say what normal scatter is.",
        (SubjectLevel.RUN,),
    ),
    CheckSpec(
        PHOTOMETRY_GATE_VARIABILITY_DISCRIMINATION,
        "",
        "Whether the variability score ranks cataloged variables above other stars.",
        (SubjectLevel.RUN,),
    ),
    CheckSpec(
        PHOTOMETRY_GATE_DETECTABLE_AMPLITUDE,
        "mag",
        "Whether the run's noise level would let a small variable be flagged.",
        (SubjectLevel.RUN,),
    ),
    CheckSpec(
        PHOTOMETRY_GATE_FLUX_UNCERTAINTY,
        "mag",
        "Whether the per-point errors can be trusted, and how large they are.",
        (SubjectLevel.RUN,),
    ),
    CheckSpec(
        PHOTOMETRY_GATE_TARGET_CROWDING,
        "",
        "Whether a bright neighbor lies close enough to the target star to add to its light.",
        (SubjectLevel.RUN,),
    ),
    CheckSpec(
        PHOTOMETRY_GATE_PERIOD_CYCLES,
        "cycles",
        "Whether each period that was found repeats often enough in the observed time.",
        (SubjectLevel.RUN,),
    ),
    camera_without_profile_spec("photometry"),
    needs_astrometry_spec("photometry"),
    notice_spec(
        PHOTOMETRY_NOTICE_SESSION_WITHOUT_COMPARISON_STARS,
        SubjectLevel.RUN,
        "count",
        "Whether a session's light curves could not be divided by comparison stars.",
    ),
    notice_spec(
        PHOTOMETRY_NOTICE_LOGGED_WARNINGS,
        SubjectLevel.RUN,
        "count",
        "Whether the run logged warnings that have no row of their own.",
    ),
    notice_spec(
        PHOTOMETRY_NOTICE_STARS_WITHOUT_LIGHT_CURVE,
        SubjectLevel.RUN,
        "count",
        "Whether stars of the target, inside the stack's field, got no light curve.",
    ),
)


PHOTOMETRY_FRAME_COVERAGE_FRACTION = "photometry.frame_coverage_fraction"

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
    ),
)
