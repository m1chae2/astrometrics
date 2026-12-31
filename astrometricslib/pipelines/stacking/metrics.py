"""The quality metrics that the stacking pipeline declares for the registry.

Each `MetricSpec` describes one measurement that existing code already makes.
The `computed_by` field points at the function that makes it.

The stacking stage records these values, and its gates and notices as job
checks, next to the quality summary, which stays as it is
(`post_processing/record_quality.py`). Values read from the stack are about the
stack (level ``stack``). A value about one exposure group is about that group's
own stack file (see `exposure_group_subject` in `record_quality.py`). The
per-frame weights are about one frame each.

Two of them are frame metrics (`frame.set_aside_sky_median_adu` and
`frame.sky_unevenness`). The frame
set-aside step measures them for every light frame it checks, so the stacking
stage records them for kept frames as well as for the frames it moves aside.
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
from astrometricslib.pipelines.shared.quality.notices import camera_without_profile_spec, notice_spec

FRAME_SET_ASIDE_SKY_MEDIAN = "frame.set_aside_sky_median_adu"
FRAME_SKY_UNEVENNESS = "frame.sky_unevenness"

_DECLARED_BEFORE_PHASE_3: tuple[MetricSpec, ...] = (
    MetricSpec(
        name=FRAME_SET_ASIDE_SKY_MEDIAN,
        definition_version=1,
        unit="adu",
        checkpoint=Checkpoint.FRAME,
        levels=(SubjectLevel.FRAME,),
        better=Direction.NONE,
        meaning=(
            "The median pixel value of one raw frame, as the set-aside check step measures it. "
            "It includes the bias level and every star, so it is not the sky brightness."
        ),
        decisions=("set-aside check",),
        # `frame.background_level_adu` is the sigma-clipped median, a different
        # estimator. The two must never share a name.
        estimator="The plain median of every pixel of the frame, `numpy.median`, with no clipping.",
        sample_definition="Every pixel of the frame as stored.",
        band="The frame's own filter; a color image is read as stored, with its color pixels mixed.",
        computed_by="pipelines.shared.quality.raw_frame_check.measure_raw_frame",
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method="No uncertainty is reported.",
        register_entry="STK-01",
        purpose=MetricPurpose.DECISION,
        purpose_reason=(
            "A frame much brighter than its session, together with few stars, is clouded, and the "
            "set-aside step moves it out of the stack."
        ),
    ),
    MetricSpec(
        name=FRAME_SKY_UNEVENNESS,
        definition_version=1,
        unit="",
        checkpoint=Checkpoint.FRAME,
        levels=(SubjectLevel.FRAME,),
        better=Direction.LOWER,
        meaning=(
            "How much the sky pattern across one raw frame differs from the typical pattern of its "
            "session (0 is the same). Thin cloud lights part of the frame and raises it."
        ),
        decisions=("set-aside check",),
        estimator=(
            "The sky is measured in a 4 x 4 grid of boxes (the median of the 32-pixel block medians "
            "of each box, after dropping blocks more than 3 robust standard deviations above the "
            "box median, so stars are left out). The boxes are divided by the frame's own sky level "
            "(the median of its boxes). The session's typical pattern is the median of those "
            "fractions, box by box. The value is the root-mean-square difference between the "
            "frame's fractions and that pattern."
        ),
        sample_definition=(
            "The frames of one session (same camera, filter and exposure, less than four hours "
            "apart), at least eight. The value is relative to the other frames of the session, so "
            "it is not comparable between sessions. The sky level includes the bias."
        ),
        band="The frame's own filter; a color image is read as stored, with its color pixels mixed.",
        computed_by="pipelines.stacking.pre_processing.frame_set_aside.measure_sky_unevenness",
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method="No uncertainty is reported.",
        register_entry="STK-01",
        purpose=MetricPurpose.DECISION,
        purpose_reason=(
            "A frame whose sky differs from its session's pattern by far more than the clear frames "
            "do was shot through cloud, and the set-aside step moves it out of the stack."
        ),
    ),
)


# ---------------------------------------------------------------------------
# Phase 3: the stack summary's numbers, the stack's self-checks, the noise of
# empty sky, the frames that went in and their weights.
# ---------------------------------------------------------------------------

STACKING_FRAMES_STACKED = "stacking.frames_stacked_count"
STACKING_FRAMES_SET_ASIDE = "stacking.frames_set_aside_count"
STACKING_FLAT_FRAME_COUNT = "stacking.flat_frame_count"
STACKING_FLAT_NOISE_FRACTION = "stacking.flat_noise_fraction"
STACKING_ZERO_PIXEL_FRACTION = "stacking.zero_pixel_fraction"
STACKING_NEGATIVE_PIXEL_MAX_FRACTION = "stacking.negative_pixel_max_fraction"
STACKING_MEDIAN_INPUT_FWHM_PX = "stacking.median_input_fwhm_px"
STACKING_ABANDONED_AFTER_S = "stacking.abandoned_after_s"
STACKING_NOTICE_FRAMES_MOVED_TO_EXCLUDED = "stacking.notice_frames_moved_to_excluded"
STACKING_NOTICE_PUT_BACK_FRAMES_KEPT = "stacking.notice_put_back_frames_kept"
STACKING_NOTICE_SINGLE_FRAME_STACK = "stacking.notice_single_frame_stack"
STACKING_NOTICE_STACK_CROPPED = "stacking.notice_stack_cropped"
STACKING_NOTICE_STACK_TURNED = "stacking.notice_stack_turned"
STACKING_NOTICE_EXPOSURE_GROUP_LEFT_OUT = "stacking.notice_exposure_group_left_out"
STACKING_NOTICE_EXPOSURE_GROUP_NOT_JUDGED = "stacking.notice_exposure_group_not_judged"
STACKING_NOTICE_EXPOSURE_GROUP_ZERO_ORDER = "stacking.notice_exposure_group_zero_order"
STACKING_NOTICE_EXPOSURE_GROUP_FLUX_DRIFT = "stacking.notice_exposure_group_flux_drift"
STACKING_NOTICE_FLAT_CALIBRATION_NOTE = "stacking.notice_flat_calibration_note"
STACKING_NOTICE_PREVIEW_STEP_SKIPPED = "stacking.notice_preview_step_skipped"
STACKING_NOTICE_QUALITY_ASSUMED = "stacking.notice_quality_assumed"
STACKING_GROUP_EXPOSURE_S = "stacking.group_exposure_s"
STACKING_EMPTY_APERTURE_NOISE_STACK_UNIT = "stacking.empty_aperture_noise_stack_unit"
STACKING_EMPTY_APERTURE_NOISE_NORMALIZED = "stacking.empty_aperture_noise_normalized"
STACKING_APERTURE_SET_NUMBER = "stacking.aperture_set_number"
STACKING_EFFECTIVE_TIME_S = "stacking.effective_time_s"
STACKING_FRAME_WEIGHT = "stacking.frame_weight"

# Added with the noise breakdown (issue #134): how the
# measured noise compares with the prediction, how it grows with the aperture
# size, and the calibration frames' predicted noise.
STACKING_MEASURED_TO_PREDICTED_NOISE_RATIO = "stacking.measured_to_predicted_noise_ratio"
STACKING_POINT_SOURCE_DEPTH_5SIGMA_MAG = "stacking.point_source_depth_5sigma_mag"

# The expected empty-aperture noise and its parts, the stack's sky level, the
# master flat's noise, and the brightest star's peak of each exposure group.
STACKING_EXPECTED_EMPTY_APERTURE_NOISE_STACK_UNIT = "stacking.expected_empty_aperture_noise_stack_unit"
STACKING_FLAT_NOISE_IN_APERTURE_STACK_UNIT = "stacking.flat_noise_in_aperture_stack_unit"

# The rotation of each frame about the registration reference (per frame, from
# the stacking run).

# The self-checks. The key is the gate's name in the stack summary; the value
# is the metric that stores it. Each is named ``stacking.gate_<gate name>``.
STACKING_GATE_GAIN_HOMOGENEITY = "stacking.gate_gain_homogeneity"
STACKING_GATE_FRAME_SET_ASIDE = "stacking.gate_frame_set_aside"
STACKING_GATE_BACKGROUND_HOMOGENEITY = "stacking.gate_background_homogeneity"
STACKING_GATE_FLAT_LEVEL = "stacking.gate_flat_level"
STACKING_GATE_FLAT_NOISE = "stacking.gate_flat_noise"
STACKING_GATE_CALIBRATION_METADATA = "stacking.gate_calibration_metadata"
STACKING_GATE_CALIBRATION_FRAME_COUNT = "stacking.gate_calibration_frame_count"
STACKING_GATE_DARK_LEVEL = "stacking.gate_dark_level"
STACKING_GATE_DARK_NOISE = "stacking.gate_dark_noise"
STACKING_GATE_DARK_ZERO_PIXEL_FRACTION = "stacking.gate_dark_zero_pixel_fraction"
STACKING_GATE_DARK_LIGHT_LEAK = "stacking.gate_dark_light_leak"
STACKING_GATE_BIAS_LEVEL = "stacking.gate_bias_level"
STACKING_GATE_BIAS_NOISE = "stacking.gate_bias_noise"
STACKING_GATE_BIAS_ZERO_PIXEL_FRACTION = "stacking.gate_bias_zero_pixel_fraction"
STACKING_GATE_DARK_MISSING = "stacking.gate_dark_missing"
STACKING_GATE_LIGHT_TEMPERATURE_SPREAD = "stacking.gate_light_temperature_spread"
STACKING_GATE_EXPOSURE_GROUP_LINEARITY = "stacking.gate_exposure_group_linearity"
STACKING_GATE_EXPOSURE_GROUPS_COMBINED = "stacking.gate_exposure_groups_combined"
STACKING_GATE_RAW_FRAME_CLIPPING = "stacking.gate_raw_frame_clipping"
STACKING_GATE_BRIGHTEST_STAR_CLIPPING = "stacking.gate_brightest_star_clipping"
STACKING_GATE_STRETCHED_STARS = "stacking.gate_stretched_stars"
STACKING_GATE_REJECTED_PIXEL_FRACTION = "stacking.gate_rejected_pixel_fraction"
STACKING_GATE_STACK_SHARPNESS = "stacking.gate_stack_sharpness"
STACKING_GATE_SPECTRAL_REGISTRATION = "stacking.gate_spectral_registration"
STACKING_GATE_SATURATED_PIXEL_FRACTION = "stacking.gate_saturated_pixel_fraction"
STACKING_GATE_ZERO_PIXEL_FRACTION = "stacking.gate_zero_pixel_fraction"
STACKING_GATE_NEGATIVE_PIXELS = "stacking.gate_negative_pixels"

_STACK_ONLY = (SubjectLevel.STACK,)
_BAND = (
    "The stack's own filter or color channels as stored; a color stack is read as stored, "
    "with no channel picked out."
)
_NO_UNCERTAINTY = "No uncertainty is reported. The value is a single count or summary."
_STAGE = "pipelines.stacking.stage"
_STACKING = "pipelines.stacking"
_CONTEXT_REASON = (
    "It is kept so a reader can see how the stack was made and compare stacks of the same target. "
    "No decision uses it directly."
)


def _context_metric(
    name: str,
    unit: str,
    meaning: str,
    estimator: str,
    sample_definition: str,
    computed_by: str,
    *,
    better: Direction = Direction.NONE,
    levels: tuple[SubjectLevel, ...] = _STACK_ONLY,
    register_entry: str | None = None,
    purpose: MetricPurpose = MetricPurpose.CONTEXT,
    purpose_reason: str = _CONTEXT_REASON,
    uncertainty_kind: UncertaintyKind = UncertaintyKind.NONE,
    uncertainty_method: str = _NO_UNCERTAINTY,
    band: str = _BAND,
    definition_version: int = 1,
    decisions: tuple[str, ...] = (),
    exploratory_question: str = "",
    review_date: datetime.date | None = None,
) -> MetricSpec:
    """Declare one value that the stacking stage already makes.

    Parameters
    ----------
    name : `str`
        The metric name.
    unit : `str`
        The unit of every measurement.
    meaning : `str`
        One line in plain words.
    estimator : `str`
        How the value is found.
    sample_definition : `str`
        What is counted or sampled.
    computed_by : `str`
        Dotted path of the code that makes the value.
    better : `Direction`, optional
        Which direction is better.
    levels : `tuple` [`SubjectLevel`], optional
        What the value is about. A stack unless the caller says otherwise.
    register_entry : `str` or `None`, optional
        The identifier of the evidence that backs the value, if any.
    purpose : `MetricPurpose`, optional
        Why the value exists. Context unless the caller says otherwise.
    purpose_reason : `str`, optional
        The reason for a decision or context purpose.
    uncertainty_kind : `UncertaintyKind`, optional
        The kind of uncertainty reported. None unless the caller says so.
    uncertainty_method : `str`, optional
        How the uncertainty is found.
    band : `str`, optional
        The filter the value applies to.
    definition_version : `int`, optional
        The version of the metric's estimator, sample and constants. Raise it
        when any of them changes.
    decisions : `tuple` [`str`], optional
        The decisions the value informs (documentation only).
    exploratory_question : `str`, optional
        The question an exploratory value answers. Needed for the
        exploratory purpose.
    review_date : `datetime.date` or `None`, optional
        When an exploratory value must be promoted or removed. Needed for
        the exploratory purpose.

    Returns
    -------
    spec : `MetricSpec`
        The declaration, at the given definition version (1 unless raised).
    """
    return MetricSpec(
        name=name,
        definition_version=definition_version,
        unit=unit,
        checkpoint=Checkpoint.STACKING,
        levels=levels,
        better=better,
        meaning=meaning,
        decisions=decisions,
        estimator=estimator,
        sample_definition=sample_definition,
        band=band,
        computed_by=computed_by,
        uncertainty_kind=uncertainty_kind,
        uncertainty_method=uncertainty_method,
        register_entry=register_entry,
        purpose=purpose,
        purpose_reason=purpose_reason,
        exploratory_question=exploratory_question,
        review_date=review_date,
    )


_GROUP_NOTE = (
    "Stored on the exposure group's own stack, so a stack of several exposure lengths has one value "
    "for each length."
)

_VALUE_METRICS: tuple[MetricSpec, ...] = (
    _context_metric(
        STACKING_FRAMES_STACKED,
        "count",
        "How many frames the stage counts as stacked.",
        (
            "The frames of the exposure groups that were combined, minus the frames whose files "
            "could not be read and minus the frames Siril dropped while registering (its sequence "
            "file marks them). When Siril reports that it stacked fewer images than that, its number "
            "is used. When the sequence file's marks cannot be matched to the frames, the dropped "
            "frames cannot be named and are not subtracted. It equals the number of "
            "`stacking.frame_weight` rows."
        ),
        "The frames that went into the stack.",
        f"{_STAGE}._base_stack_quality_summary",
        better=Direction.HIGHER,
        definition_version=2,
    ),
    _context_metric(
        STACKING_FRAMES_SET_ASIDE,
        "count",
        "How many frames the set-aside step moved out of the stack.",
        "A count of the frames moved to the excluded folder for clouds or trailed stars.",
        "The frames the set-aside step moved.",
        "pipelines.stacking.pre_processing.assess_input_quality.record_input_counts",
        register_entry="STK-01",
    ),
    _context_metric(
        STACKING_FLAT_FRAME_COUNT,
        "count",
        "How many flat frames the master flat was built from.",
        "A count of the flat frames Siril combined. Not stored when the stack used no flats.",
        "The flat frames used for this stack.",
        "pipelines.stacking.pre_processing.flat_calibration.assess_flats",
        better=Direction.HIGHER,
    ),
    _context_metric(
        STACKING_FLAT_NOISE_FRACTION,
        "fraction",
        "The relative noise of the master flat (0.005 is 0.5%).",
        "The flat assessment's noise estimate of the master flat, as a fraction of its level.",
        "The master flat used for this stack.",
        "pipelines.stacking.pre_processing.flat_calibration.assess_flats",
        better=Direction.LOWER,
        register_entry="STK-05",
    ),
    _context_metric(
        STACKING_ZERO_PIXEL_FRACTION,
        "fraction",
        "The share of the stack's pixels that are exactly zero.",
        "The count of pixels equal to zero divided by the pixel count; for a color stack, the worst channel.",
        "Every pixel of the stack.",
        f"{_STACKING}.calibration_health.measure_calibration_health",
        better=Direction.LOWER,
        register_entry="STK-26",
    ),
    _context_metric(
        STACKING_NEGATIVE_PIXEL_MAX_FRACTION,
        "fraction",
        "The worst share of negative pixels Siril warned about after subtracting the dark.",
        (
            "Siril's own warning, read from its output as a whole percent and stored as a fraction "
            "(12% is 0.12). No value when Siril printed no warning."
        ),
        "The worst frame Siril warned about.",
        "_internal.drivers.siril.core.output_parsing.parse_negative_pixel_percentage",
        better=Direction.LOWER,
        register_entry="STK-26",
    ),
    _context_metric(
        STACKING_MEDIAN_INPUT_FWHM_PX,
        "px",
        "The median star width of the frames in the stack.",
        (
            "The median of the star width (`frame.star_width_moffat_px`) over every frame in the "
            "stack, unweighted. Up to version 2 the frame widths were Gaussian fits."
        ),
        "Every frame in the stack (the member frames of `determine_stack_members`).",
        f"{_STACKING}.fwhm_sampling.measure_fwhm_degradation",
        better=Direction.LOWER,
        register_entry="STK-25",
        definition_version=3,
    ),
    _context_metric(
        STACKING_GROUP_EXPOSURE_S,
        "s",
        "The exposure length of one exposure group.",
        "The exposure time that all the frames of the group share.",
        f"One exposure group. {_GROUP_NOTE}",
        "pipelines.stacking.post_processing.exposure_group_report.build_group_summary",
    ),
)

_VALUE_CHECKS: tuple[CheckSpec, ...] = (
    CheckSpec(
        STACKING_ABANDONED_AFTER_S,
        "s",
        "How long a stack worked before the run gave up on it for taking too long.",
        (SubjectLevel.RUN,),
    ),
)

_NOISE_PURPOSE_REASON = (
    "The forecast check compares how the stack's noise falls as frames are added with what the frames "
    "predict. That needs the same sky apertures every time and one flux scale, which these three "
    "numbers (the noise, the flux it is divided by, and their ratio) supply."
)
_NOISE_SAMPLE = (
    "Up to 100 circular apertures (radius 4 px) placed at sky positions away from "
    "the 400 brightest stars (24 px) and away from faint sources (13 px from any pixel that, after "
    "removing the large-scale background, stands more than 3.5 robust sigma above zero at a smoothing "
    "of 1.5, 3 or 6 px; the robust sigma is taken over the pixels that hold data). The apertures are "
    "chosen by this pixel mask, made before they are placed, not by their own sums; its bias, "
    "measured, is under 1% on noise alone (validation entry STK-36). Only a library stack chooses "
    "them; a stack with at least twice the effective frame count of the stack that chose the set "
    "replaces the set by a new one with a new identity, and rows of different sets are never "
    "compared. Every stored row names the set's identity and the depth of the stack that chose it. "
    "The apertures are reused by every later stack of the target, which "
    "never choose any. Apertures that fall off the "
    "stack or on empty (zero) edge pixels are dropped. No two apertures are closer than 24 px, so no two "
    "sky rings share a pixel. A stack needs at least 20 usable apertures; with fewer clean apertures the "
    "noise is not measured. Sky structure too faint to flag (unresolved stars, a faint halo) stays in the "
    "apertures. The target keeps one set of "
    "apertures for each camera and optic (see `aperture_storage.reset_apertures`)."
)
_NOISE_UNCERTAINTY = (
    "Statistical, 1 sigma: 1.1664 times the spread divided by sqrt(n) for n usable apertures. This is the "
    "standard error of a spread taken as 1.4826 times the median absolute deviation (its variance is that of "
    "a standard deviation divided by the 0.3675 efficiency of the median absolute deviation), for samples "
    "from a bell curve. The apertures do not overlap, so the samples are independent."
)
_WEIGHT_PURPOSE_REASON = (
    "Membership and weights say which frames the stack really holds and how much each counted. The "
    "forecast check needs them to predict the stack's noise from the frames' own noise."
)

_APERTURE_SET_NUMBER_REASON = (
    "The normalized noise is divided by the flux of the set's reference stars, so two stacks' noise "
    "values compare only when the same set measured both. This number says which set it was, so a "
    "reader never has to parse the reason text."
)
_APERTURE_SET_NUMBER_ESTIMATOR = (
    "The identity of the set (`ApertureSet.identity`, such as v3-156104df543d) as one whole number: "
    "the aperture file version times 2^48 plus the 12 hexadecimal digits of the hash, read as a "
    "number. It is below 2^53, so the stored float is exact. The hash covers the aperture "
    "positions, the reference stars, the camera, optic and reference exposure, and the depth of the "
    "stack that chose the set. The number is a label: it has no size, no unit and no better "
    "direction, and it is only ever compared for equality. `aperture_identity_from_number` turns it "
    "back into the text. Not measured, with the reason, when the stack's noise was not measured."
)

_DEPTH_PURPOSE_REASON = (
    "Space missions state depth in magnitudes. A depth in magnitudes lets the suggestions compare a "
    "stack with a goal for each kind of object without reading stack units."
)
_DEPTH_UNCERTAINTY = (
    "Statistical, 1 sigma: the standard error of the median zero point (1.2533 x 1.4826 x the median "
    "absolute deviation of the stars' offsets / sqrt(k) for k stars) and the noise's error "
    "(1.1664 / sqrt(n) for n apertures, plus the exponent's error times the log of the area ratio) "
    "added in quadrature, the noise term times 2.5 / ln 10. The band difference between G and the "
    "stack's filter, the star-light beyond the aperture and a missing exponent are not in the error."
)

_NOISE_AND_WEIGHT_METRICS: tuple[MetricSpec, ...] = (
    _context_metric(
        STACKING_EMPTY_APERTURE_NOISE_STACK_UNIT,
        "stack_unit",
        "The noise of the stack in an empty patch of sky, in the stack's own units.",
        (
            "The robust spread of the sky-subtracted sums of the empty apertures: 1.4826 times the "
            "median absolute deviation of the sums. Each sum is the aperture's pixel total (pixels "
            "weighted by the exact overlap) minus the median of its sky ring (7 to 12 px) times the "
            "aperture area. Signed, so the spread is not cut at zero. The apertures sit in sky free of "
            "bright stars and of faint sources found in the stack's pixels (see the sample), so the spread "
            "is the noise of empty sky plus whatever structure is too faint to flag. The stack's pixel "
            "scale is Siril's, so compare stacks only through the normalized value."
        ),
        _NOISE_SAMPLE,
        "pipelines.stacking.post_processing.stack_noise.measure_stack_noise",
        better=Direction.LOWER,
        purpose_reason=_NOISE_PURPOSE_REASON,
        uncertainty_kind=UncertaintyKind.STATISTICAL_1_SIGMA,
        uncertainty_method=_NOISE_UNCERTAINTY,
        register_entry="STK-36",
        definition_version=3,
    ),
    _context_metric(
        STACKING_EMPTY_APERTURE_NOISE_NORMALIZED,
        "",
        "The empty-aperture noise as a fraction of the reference stars' brightness.",
        (
            "The empty-aperture noise divided by the reference flux. The stack's scale cancels, so "
            "stacks of the same target are comparable. It is stored with the two numbers it comes from."
        ),
        _NOISE_SAMPLE + " The reference stars as for the reference flux.",
        "pipelines.stacking.post_processing.stack_noise.measure_stack_noise",
        better=Direction.LOWER,
        purpose_reason=_NOISE_PURPOSE_REASON,
        uncertainty_kind=UncertaintyKind.STATISTICAL_1_SIGMA,
        uncertainty_method=(
            "Statistical, 1 sigma: the relative error of the noise (1.1664 / sqrt(n)) and the relative error "
            "of the zero point added in quadrature, times the ratio. The scatter of the stars' brightness "
            "ratios is included; any real change in a star's brightness between stacks is not."
        ),
        register_entry="STK-36",
        definition_version=3,
    ),
    _context_metric(
        STACKING_APERTURE_SET_NUMBER,
        "",
        "Which set of empty apertures and reference stars the stack's noise rows were measured in.",
        _APERTURE_SET_NUMBER_ESTIMATOR,
        _NOISE_SAMPLE,
        "pipelines.stacking.post_processing.record_quality.noise_measurements",
        purpose_reason=_APERTURE_SET_NUMBER_REASON,
        register_entry="STK-36",
    ),
    _context_metric(
        STACKING_EFFECTIVE_TIME_S,
        "s",
        "How many seconds of equally weighted light would give the same noise as this stack.",
        (
            "T_eff = (sum of w)^2 / (sum of w^2 / t), where t is each frame's exposure in seconds. "
            "Each frame gives a rate estimate whose variance is proportional to 1/t (photon-limited "
            "light); a weighted mean of those rates has variance proportional to sum(w^2/t) / "
            "(sum w)^2, and an equal-weight stack of T seconds has variance proportional to 1/T. For "
            "equal weights and exposures it is the total exposure. Not stored when the weights are "
            "not reported."
        ),
        "The frames that are members of the stack.",
        "pipelines.stacking.post_processing.stack_membership.effective_exposure_seconds",
        better=Direction.HIGHER,
        purpose_reason=_WEIGHT_PURPOSE_REASON,
    ),
    MetricSpec(
        name=STACKING_FRAME_WEIGHT,
        definition_version=1,
        unit="",
        checkpoint=Checkpoint.STACKING,
        levels=(SubjectLevel.FRAME,),
        better=Direction.NONE,
        meaning=(
            "How much one frame counted in a stack, relative to the average frame (1 is average). "
            "A row exists for each frame that went into the stack."
        ),
        decisions=("stack membership",),
        estimator=(
            "Equal stacking gives every frame 1. With several exposure groups, a frame's weight is its "
            "group's weight (frames x exposure^2 / frame noise^2) divided by the group's frame count, "
            "so it is proportional to exposure^2 / frame noise^2; the weights are then divided by "
            "their mean over the members. With Siril's star-width weighting (`-weight=wfwhm`, set by "
            "`Processing.Siril.stack_weight`) the weights are rebuilt with Siril's own formula "
            "from the weighted star width of each stacked frame in the sequence file: "
            "(1/w^2 - 1/w_max^2) / (1/w_min^2 - 1/w_max^2), so the blurriest frame gets 0, then "
            "divided by the mean. When Siril weights by noise or by number of stars, it does not "
            "report the weights and the scale it fits is not saved: the row is then not measured, "
            "but it still records that the frame is a member. A frame Siril dropped while registering is "
            "not a member and gets no row. When Siril's stack filters dropped frames that cannot be "
            "told apart, every candidate row is marked assumed. The weight is Siril's star-width share "
            "only: each frame's signal coefficient in the stack also carries Siril's unsaved per-frame "
            "normalization scale, which biases noise ratios built on these weights by under about 3% "
            "(design estimate)."
        ),
        sample_definition="Each frame that the run stacked. The run id ties the rows to the stack.",
        band=_BAND,
        computed_by="pipelines.stacking.post_processing.stack_membership.determine_stack_members",
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method=_NO_UNCERTAINTY,
        register_entry="STK-07",
        purpose=MetricPurpose.CONTEXT,
        purpose_reason=_WEIGHT_PURPOSE_REASON,
    ),
)


_GATE_CHECKS: tuple[CheckSpec, ...] = (
    CheckSpec(
        STACKING_GATE_GAIN_HOMOGENEITY,
        "count",
        "Whether the frames' gain settings could be compared, with the number of frames set aside.",
        (SubjectLevel.STACK,),
    ),
    CheckSpec(
        STACKING_GATE_FRAME_SET_ASIDE,
        "fraction",
        "Whether the set-aside step judged each session, and whether it set aside over a quarter of one.",
        (SubjectLevel.STACK,),
    ),
    CheckSpec(
        STACKING_GATE_BACKGROUND_HOMOGENEITY,
        "",
        "Whether the sky background of the frames split into two levels.",
        (SubjectLevel.STACK,),
    ),
    CheckSpec(
        STACKING_GATE_FLAT_LEVEL,
        "fraction",
        "Whether the flat frames were neither too faint nor too bright.",
        (SubjectLevel.STACK,),
    ),
    CheckSpec(
        STACKING_GATE_FLAT_NOISE,
        "fraction",
        "Whether the master flat's noise was low enough.",
        (SubjectLevel.STACK,),
    ),
    CheckSpec(
        STACKING_GATE_CALIBRATION_METADATA,
        "count",
        "Whether the calibration frames matched the lights in gain, offset, temperature and binning.",
        (SubjectLevel.STACK,),
    ),
    CheckSpec(
        STACKING_GATE_CALIBRATION_FRAME_COUNT,
        "count",
        "Whether every master calibration frame the stacked lights could use was built from enough frames.",
        (SubjectLevel.STACK,),
        definition_version=2,
    ),
    CheckSpec(
        STACKING_GATE_DARK_LEVEL,
        "",
        "Whether the darks of the stacked lights sat at the bias level of their own setting.",
        (SubjectLevel.STACK,),
        definition_version=2,
    ),
    CheckSpec(
        STACKING_GATE_DARK_NOISE,
        "",
        "Whether the darks of the stacked lights were no quieter than the camera's read noise.",
        (SubjectLevel.STACK,),
        definition_version=2,
    ),
    CheckSpec(
        STACKING_GATE_DARK_ZERO_PIXEL_FRACTION,
        "fraction",
        "Whether the darks of the stacked lights were cut off at zero.",
        (SubjectLevel.STACK,),
        definition_version=2,
    ),
    CheckSpec(
        STACKING_GATE_DARK_LIGHT_LEAK,
        "",
        "Whether light reached the sensor while the darks of the stacked lights were taken.",
        (SubjectLevel.STACK,),
        definition_version=2,
    ),
    CheckSpec(
        STACKING_GATE_BIAS_LEVEL,
        "",
        "Whether the bias frames sat at the level the camera profile stores for their setting.",
        (SubjectLevel.STACK,),
    ),
    CheckSpec(
        STACKING_GATE_BIAS_NOISE,
        "",
        "Whether the bias frames had the camera's read noise.",
        (SubjectLevel.STACK,),
    ),
    CheckSpec(
        STACKING_GATE_BIAS_ZERO_PIXEL_FRACTION,
        "fraction",
        "Whether the bias frames were cut off at zero.",
        (SubjectLevel.STACK,),
    ),
    CheckSpec(
        STACKING_GATE_DARK_MISSING,
        "count",
        "Whether every light frame in the stack had a dark at its exposure.",
        (SubjectLevel.STACK,),
        definition_version=2,
    ),
    CheckSpec(
        STACKING_GATE_LIGHT_TEMPERATURE_SPREAD,
        "degC",
        "Whether the stacked lights of one exposure were taken within the temperature a dark can match.",
        (SubjectLevel.STACK,),
        definition_version=2,
    ),
    CheckSpec(
        STACKING_GATE_EXPOSURE_GROUP_LINEARITY,
        "fraction",
        "Whether the exposure groups of a stack agreed on one brightness scale.",
        (SubjectLevel.STACK,),
    ),
    CheckSpec(
        STACKING_GATE_EXPOSURE_GROUPS_COMBINED,
        "fraction",
        "Whether every exposure group went into the combined stack.",
        (SubjectLevel.STACK,),
    ),
    CheckSpec(
        STACKING_GATE_RAW_FRAME_CLIPPING,
        "fraction",
        "Whether the raw frames of the exposure lengths in the stack were clipped at zero.",
        (SubjectLevel.STACK,),
        definition_version=2,
    ),
    CheckSpec(
        STACKING_GATE_BRIGHTEST_STAR_CLIPPING,
        "fraction",
        "Whether a large share of the stars is too bright for the exposure of the frames.",
        (SubjectLevel.STACK,),
    ),
    CheckSpec(
        STACKING_GATE_STRETCHED_STARS,
        "",
        "Whether the stars of the frames that were stacked are stretched.",
        (SubjectLevel.STACK,),
    ),
    CheckSpec(
        STACKING_GATE_REJECTED_PIXEL_FRACTION,
        "fraction",
        "Whether the stacker threw out too large a share of pixel values.",
        (SubjectLevel.STACK,),
    ),
    CheckSpec(
        STACKING_GATE_STACK_SHARPNESS,
        "",
        "Whether the stack is wider than its input frames predict.",
        (SubjectLevel.STACK,),
    ),
    CheckSpec(
        STACKING_GATE_SPECTRAL_REGISTRATION,
        "count",
        "Whether the spectral frames' zero-order star tracked steadily.",
        (SubjectLevel.STACK,),
    ),
    CheckSpec(
        STACKING_GATE_SATURATED_PIXEL_FRACTION,
        "fraction",
        "Whether too large a share of the stack's pixels is saturated.",
        (SubjectLevel.STACK,),
    ),
    CheckSpec(
        STACKING_GATE_ZERO_PIXEL_FRACTION,
        "fraction",
        "Whether the stack is mostly zero (blank or over-subtracted).",
        (SubjectLevel.STACK,),
    ),
    CheckSpec(
        STACKING_GATE_NEGATIVE_PIXELS,
        "fraction",
        "Whether Siril warned about many negative pixels after dark subtraction.",
        (SubjectLevel.STACK,),
    ),
)


_EXPECTED_NOISE_PURPOSE_REASON = (
    "A stack whose measured noise sits far above what its frames' light predicts has a cause the "
    "model leaves out (correlated noise from registration, the master flat, a fixed pattern). "
    "Reading the measured noise against the expected parts is how a reader finds that out."
)
_EXPECTED_NOISE_SAMPLE = (
    "The member frames of the stack (see `stacking.frame_weight`), each with a stored sky "
    "measurement from the frame measurement job and a gain and read noise in the camera profile "
    "for its exact setting. A frame with a missing input is never skipped or replaced: the whole "
    "stack's expected noise is then not measured, with the reason."
)
_EXPECTED_NOISE_MODEL = (
    "The model: each frame has a sky of S electrons per pixel (the stored sky rate times the "
    "exposure; the rate includes dark current and amp glow, because no dark is subtracted when it is "
    "measured), a read noise of R electrons and a gain of g electrons per ADU, so one pixel has a "
    "variance of (S + R^2) / g^2 ADU squared. The stack is the weighted mean sum(w x) / sum(w) of "
    "the frames with the weights of `stacking.frame_weight`, so one stack pixel has the variance "
    "sum(w^2 v) / (sum w)^2. The sky and read parts are summed apart. An aperture sum multiplies "
    "that variance by an aperture area (about 46 px for the squared "
    "overlaps of the radius 4 px circle plus about 13 px for the variance of the median of the 7 to "
    "12 px sky ring that is subtracted), and the square root is multiplied by "
    "the stack units per ADU to give the stack's units. Siril multiplies each "
    "frame by a scale it does not save, which multiplies the noise as well; the row is "
    "multiplied by the stack's own measured scale, so the row's "
    "unscaled value is the row divided by that scale. A stack whose scale was not measured keeps the "
    "unscaled value, and the row's reason says it is not corrected. Left out: the differences between "
    "the frames' own scales (under about 3% on a noise ratio, a design estimate), the debayering of a "
    "color stack (interpolated, correlated pixels, "
    "planes averaged), the noise of the master dark, bias and flat, fixed patterns, the data thrown "
    "away by pixel rejection, and faint stars in the apertures; a measured noise above the expected "
    "one is what these may explain. Registration is not one of the causes: a resampling kernel whose "
    "weights add to 1 keeps an aperture sum. A stack combined from several exposure lengths, a stack "
    "whose member list is uncertain, and a stack whose weights are unknown get no value or an assumed "
    "one (see the reason on the row). A row built only from measured inputs says so: it is a model "
    "prediction from measured inputs, not a measurement of the stack."
)
_NO_PROPAGATED_UNCERTAINTY = (
    "No uncertainty is reported. The model has no random error of its own; the errors of its inputs "
    "(the gain, the sky) are not propagated."
)

_SCIENCE_METRICS: tuple[MetricSpec, ...] = (
    _context_metric(
        STACKING_EXPECTED_EMPTY_APERTURE_NOISE_STACK_UNIT,
        "stack_unit",
        "The noise the stack's frames predict in an empty aperture, in the units of the measured noise.",
        "The sky part and the read part added in quadrature. " + _EXPECTED_NOISE_MODEL,
        _EXPECTED_NOISE_SAMPLE,
        "pipelines.stacking.post_processing.expected_noise.expected_stack_noise",
        better=Direction.LOWER,
        purpose_reason=_EXPECTED_NOISE_PURPOSE_REASON,
        uncertainty_method=_NO_PROPAGATED_UNCERTAINTY,
        register_entry="STK-38",
        definition_version=2,
    ),
    _context_metric(
        STACKING_FLAT_NOISE_IN_APERTURE_STACK_UNIT,
        "stack_unit",
        "The noise the master flat adds to an empty-aperture sum, in the units of the stack's noise.",
        (
            "The stack's sky level times the master's relative noise before the blur times the standard "
            "deviation of a circle's sum of white noise after the same blur (the circle's overlap weights "
            "are blurred with the kernel and their squares summed, averaged over 16 places of the "
            "centre). It is the noise of an aperture sum if the whole pattern stays (no dithering). "
            "The sky ring that the stack's apertures subtract is left out: in a simulation it put the "
            "subtracted sum 11% above the figure for a flat that is not blurred and 7% above for a blur of "
            "1.5 px. A dithered stack averages the pattern, so for it the figure is an upper bound."
        ),
        "The master flat used for this stack and the stack's aperture shape (radius 4 px).",
        "pipelines.stacking.post_processing.flat_noise_contribution.flat_noise_contribution",
        better=Direction.LOWER,
        purpose=MetricPurpose.DECISION,
        purpose_reason=(
            "Compared with `stacking.empty_aperture_noise_stack_unit` it tells whether more flat frames "
            "would lower the stack's noise; the comparison itself is a rule outside the library."
        ),
        decisions=("take more flat frames",),
        uncertainty_method=_NO_PROPAGATED_UNCERTAINTY,
        register_entry="STK-39",
    ),
)

# Six months after the metrics below were first measured (2026-10-23): the
# usual review date for an exploratory metric.
_NOISE_BREAKDOWN_METRICS: tuple[MetricSpec, ...] = (
    _context_metric(
        STACKING_MEASURED_TO_PREDICTED_NOISE_RATIO,
        "",
        "How many times the stack's measured empty-aperture noise exceeds the noise its frames predict.",
        (
            "`stacking.empty_aperture_noise_stack_unit` divided by "
            "`stacking.expected_empty_aperture_noise_stack_unit`, both in the stack's units, the "
            "prediction already multiplied by the stack's normalization scale. A value near 1 means the "
            "stack is as quiet as photon and read noise allow; a larger value means noise the model does "
            "not hold (fixed-pattern noise, faint sources, calibration noise, rejection). Stored only "
            "when both inputs are measured or assumed with a value; the row is assumed when the "
            "prediction is."
        ),
        "The one stack the two inputs describe (a library stack).",
        "pipelines.stacking.post_processing.record_science.noise_ratio_measurements",
        better=Direction.LOWER,
        purpose_reason=(
            "It is the one number the suggestions read to see how far a stack is from its model, so it "
            "is stored once instead of being divided again by every reader."
        ),
        uncertainty_kind=UncertaintyKind.STATISTICAL_1_SIGMA,
        uncertainty_method=(
            "Statistical, 1 sigma: the measured noise's own relative error (1.1664 / sqrt(n) for n "
            "apertures) times the ratio. The model's own relative error is NOT included: astrometricslib "
            "holds no measured value for it (the stand-in constant lives in wayfindinglib), so the "
            "reader adds it."
        ),
        register_entry="STK-36",
    ),
    _context_metric(
        STACKING_POINT_SOURCE_DEPTH_5SIGMA_MAG,
        "mag",
        "The magnitude of a star the stack detects at 5 sigma, in an aperture one star width in radius.",
        (
            "m = ZP - 2.5 log10(5 sigma_aperture). sigma_aperture is the empty-sky noise of the sum in a "
            "circular aperture whose radius is the stack's star width. It is "
            "scaled from the measured noise at the nearest measured aperture area with the measured "
            "exponent (from four aperture sizes); without one, the exponent is 0.5 "
            "(independent pixels, a lower noise, so a deeper and optimistic depth) and the row is assumed. "
            "ZP is the stack's own zero point in Gaia G: the median, over the target's stored reference "
            "stars matched to Gaia DR3 in the local cache and left out when crowded, of G + 2.5 log10(flux), "
            "the flux measured on this stack in the large reference aperture (3 star widths, at least "
            "8 px) in the same units as the noise. The photometry pipeline's zero points are frame-level "
            "and in counts per second, so they are not used. The band is Gaia G (330 to 1050 nm), close to "
            "the luminance filter but not equal to it; no color term is applied. The aperture holds about "
            "94% of a Gaussian star's light, not corrected (0.07 mag shallower than the total-flux "
            "depth). Not measured when the noise, the star width or the zero point is missing."
        ),
        (
            "The stack's empty-aperture noise rows and the reference stars of the target's aperture set "
            "that fall on this stack and are not saturated. Library stacks only."
        ),
        "pipelines.stacking.post_processing.depth_limits.measure_point_source_depth",
        better=Direction.HIGHER,
        purpose_reason=_DEPTH_PURPOSE_REASON,
        uncertainty_kind=UncertaintyKind.STATISTICAL_1_SIGMA,
        uncertainty_method=_DEPTH_UNCERTAINTY,
        band="Gaia G (330 to 1050 nm) as the stack's zero point is set; the stack's filter is not G.",
        register_entry="STK-36",
    ),
)


_NOTICE_CHECKS: tuple[CheckSpec, ...] = (
    notice_spec(
        STACKING_NOTICE_FRAMES_MOVED_TO_EXCLUDED,
        SubjectLevel.STACK,
        "count",
        "Whether the set-aside step moved frames with clouds or trailed stars out of the stack.",
    ),
    notice_spec(
        STACKING_NOTICE_PUT_BACK_FRAMES_KEPT,
        SubjectLevel.STACK,
        "count",
        "Whether frames that a person put back failed a quality check and were stacked all the same.",
    ),
    notice_spec(
        STACKING_NOTICE_SINGLE_FRAME_STACK,
        SubjectLevel.STACK,
        "count",
        "Whether the stack was made from one frame, so no rejection or registration quality work applied.",
    ),
    notice_spec(
        STACKING_NOTICE_STACK_CROPPED,
        SubjectLevel.STACK,
        "fraction",
        "Whether the stack's edges, covered by too few frames, were cropped away.",
    ),
    notice_spec(
        STACKING_NOTICE_STACK_TURNED,
        SubjectLevel.STACK,
        "deg",
        "Whether the saved stack was turned by a quarter turn so that north is near the top.",
    ),
    notice_spec(
        STACKING_NOTICE_EXPOSURE_GROUP_LEFT_OUT,
        SubjectLevel.STACK,
        "count",
        "Whether an exposure group was left out of the combined stack for a reason other than "
        "nonlinearity, or every frame of one night was left out.",
    ),
    notice_spec(
        STACKING_NOTICE_EXPOSURE_GROUP_NOT_JUDGED,
        SubjectLevel.STACK,
        "count",
        "Whether the brightness check could not judge an exposure group because the reference is clipped.",
    ),
    notice_spec(
        STACKING_NOTICE_EXPOSURE_GROUP_ZERO_ORDER,
        SubjectLevel.STACK,
        "count",
        "Whether Siril could not line an exposure group up, so its zero-order star was used instead.",
    ),
    notice_spec(
        STACKING_NOTICE_EXPOSURE_GROUP_FLUX_DRIFT,
        SubjectLevel.STACK,
        "count",
        "Whether the stacked image of a kept exposure group is dimmer or brighter than its own frames.",
    ),
    notice_spec(
        STACKING_NOTICE_FLAT_CALIBRATION_NOTE,
        SubjectLevel.STACK,
        "count",
        "Whether the flat assessment raised an issue that no flat gate reports.",
    ),
    notice_spec(
        STACKING_NOTICE_PREVIEW_STEP_SKIPPED,
        SubjectLevel.STACK,
        "count",
        "Whether the preview picture skipped a cleanup step that failed, so it differs from its settings.",
    ),
    notice_spec(
        STACKING_NOTICE_QUALITY_ASSUMED,
        SubjectLevel.STACK,
        "count",
        "Whether the stack's depth or effective exposure rests on an assumption, so it can be off.",
    ),
    camera_without_profile_spec("stacking"),
)

# ---------------------------------------------------------------------------
# The star shape of the stack image: the frame star-shape metrics, measured on
# the stacked pixels by the same code.
# ---------------------------------------------------------------------------

# The note added to the sample definition of each stack star-shape metric.
STACKING_METRICS: tuple[MetricSpec, ...] = (
    *_DECLARED_BEFORE_PHASE_3,
    *_VALUE_METRICS,
    *_NOISE_AND_WEIGHT_METRICS,
    *_SCIENCE_METRICS,
    *_NOISE_BREAKDOWN_METRICS,
)

# The gate name (as in the stack summary) mapped to the metric that stores it.
GATE_METRIC_BY_NAME: dict[str, str] = {
    "gain_homogeneity": STACKING_GATE_GAIN_HOMOGENEITY,
    "frame_set_aside": STACKING_GATE_FRAME_SET_ASIDE,
    "background_homogeneity": STACKING_GATE_BACKGROUND_HOMOGENEITY,
    "flat_level": STACKING_GATE_FLAT_LEVEL,
    "flat_noise": STACKING_GATE_FLAT_NOISE,
    "calibration_metadata": STACKING_GATE_CALIBRATION_METADATA,
    "calibration_frame_count": STACKING_GATE_CALIBRATION_FRAME_COUNT,
    "dark_level": STACKING_GATE_DARK_LEVEL,
    "dark_noise": STACKING_GATE_DARK_NOISE,
    "dark_zero_pixel_fraction": STACKING_GATE_DARK_ZERO_PIXEL_FRACTION,
    "dark_light_leak": STACKING_GATE_DARK_LIGHT_LEAK,
    "bias_level": STACKING_GATE_BIAS_LEVEL,
    "bias_noise": STACKING_GATE_BIAS_NOISE,
    "bias_zero_pixel_fraction": STACKING_GATE_BIAS_ZERO_PIXEL_FRACTION,
    "dark_missing": STACKING_GATE_DARK_MISSING,
    "light_temperature_spread": STACKING_GATE_LIGHT_TEMPERATURE_SPREAD,
    "exposure_group_linearity": STACKING_GATE_EXPOSURE_GROUP_LINEARITY,
    "exposure_groups_combined": STACKING_GATE_EXPOSURE_GROUPS_COMBINED,
    "raw_frame_clipping": STACKING_GATE_RAW_FRAME_CLIPPING,
    "brightest_star_clipping": STACKING_GATE_BRIGHTEST_STAR_CLIPPING,
    "stretched_stars": STACKING_GATE_STRETCHED_STARS,
    "rejected_pixel_fraction": STACKING_GATE_REJECTED_PIXEL_FRACTION,
    "stack_sharpness": STACKING_GATE_STACK_SHARPNESS,
    "spectral_registration": STACKING_GATE_SPECTRAL_REGISTRATION,
    "saturated_pixel_fraction": STACKING_GATE_SATURATED_PIXEL_FRACTION,
    "zero_pixel_fraction": STACKING_GATE_ZERO_PIXEL_FRACTION,
    "negative_pixels": STACKING_GATE_NEGATIVE_PIXELS,
}

STACKING_CHECKS: tuple[CheckSpec, ...] = (*_GATE_CHECKS, *_NOTICE_CHECKS, *_VALUE_CHECKS)
