"""The quality metrics the photometry pipeline declares.

The one metric is the frame coverage of a star's light curve. The checks are
the run's gates and notices; each is stored with the run's job, with its
outcome and limit. Nothing here measures anything:
`post_processing/record_quality.py` stores the values.

Names follow ``<checkpoint>.<snake_case>``. A gate's check is its name joined
to the prefix ``gate_``, or a name that says what the stored value is
(``photometry.gate_registration_corner_displacement``).
"""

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
        "count",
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
# curve's ``quality`` group, not rows of a run.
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
