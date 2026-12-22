"""The quality metrics that the stacking pipeline declares for the registry.

Each `MetricSpec` describes one measurement that existing code already makes.
The `computed_by` field points at the function that makes it.

The stacking stage records these values, and its gates and notices as job
checks, next to the quality summary, which stays as it is
(`post_processing/record_quality.py`). Values read from the stack are about the
stack (level ``stack``). A value about one exposure group is about that group's
own stack file (see `exposure_group_subject` in `record_quality.py`). The
per-frame weights are about one frame each.

Three of them are frame metrics (`frame.set_aside_sky_median_adu`,
`frame.sky_unevenness` and `frame.pointing_offset_fraction`). The frame
set-aside step measures them for every light frame it checks, so the stacking
stage records them for kept frames as well as for the frames it moves aside.
"""

import datetime

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.quality.check_spec import CheckSpec
from astrometricslib.models.quality.measurement import SubjectLevel
from astrometricslib.models.quality.metric_spec import (
    Checkpoint,
    Direction,
    MetricPurpose,
    MetricSpec,
    UncertaintyKind,
)
from astrometricslib.pipelines.shared.quality.metrics import (
    FRAME_METRICS,
    FRAME_STAR_ELONGATION,
    FRAME_STAR_ELONGATION_ANGLE_DEG,
    FRAME_STAR_ELONGATION_COHERENCE,
    FRAME_STAR_WIDTH_REGION_PX,
)
from astrometricslib.pipelines.shared.quality.notices import camera_without_profile_spec, notice_spec
from astrometricslib.pipelines.stacking.post_processing.exposure_saturation import (
    CHECKED_ESTIMATE_ERROR_FRACTION,
)

STACKING_REJECTED_PIXEL_FRACTION = "stacking.rejected_pixel_fraction"
STACKING_STAR_ELONGATION = "stacking.star_elongation"
STACKING_STAR_ELONGATION_ANGLE_DEG = "stacking.star_elongation_angle_deg"
STACKING_STAR_ELONGATION_COHERENCE = "stacking.star_elongation_coherence"
STACKING_STAR_WIDTH_CENTER_PX = "stacking.star_width_center_px"
FRAME_SET_ASIDE_SKY_MEDIAN = "frame.set_aside_sky_median_adu"
FRAME_SKY_UNEVENNESS = "frame.sky_unevenness"
FRAME_POINTING_OFFSET_FRACTION = "frame.pointing_offset_fraction"

_DECLARED_BEFORE_PHASE_3: tuple[MetricSpec, ...] = (
    MetricSpec(
        name=STACKING_REJECTED_PIXEL_FRACTION,
        definition_version=1,
        unit="fraction",
        checkpoint=Checkpoint.STACKING,
        levels=(SubjectLevel.STACK,),
        better=Direction.LOWER,
        meaning="The share of pixel values thrown out while combining the frames.",
        decisions=("rejected pixel fraction gate",),
        estimator=(
            "The mean over all pixels of Siril's rejection map (`_RejMap.fits`), where each pixel "
            "holds the fraction of the frames that were rejected at that position."
        ),
        sample_definition=(
            "Every pixel position of the stack; each holds the share of frames rejected there. "
            "The register entry STK-24 is Partly measured: the normal range is measured, "
            "the detection side is not."
        ),
        band="stack filter or channel",
        computed_by="_internal.drivers.siril.core.output_parsing.measure_rejected_fraction",
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method="No uncertainty is reported.",
        register_entry="STK-24",
        purpose=MetricPurpose.DECISION,
        purpose_reason=(
            "A high share means the frames disagree, often from poor alignment or cloud, "
            "and the stack gate flags it."
        ),
    ),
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
    MetricSpec(
        name=FRAME_POINTING_OFFSET_FRACTION,
        definition_version=1,
        unit="fraction",
        checkpoint=Checkpoint.FRAME,
        levels=(SubjectLevel.FRAME,),
        better=Direction.LOWER,
        meaning=(
            "How far the centre of one raw frame lies from the main field of its session, as a "
            "share of the frame width. A frame turned half a revolution by a meridian flip that "
            "points at the same field is not offset."
        ),
        decisions=("set-aside check",),
        estimator=(
            "The brightest stars (at most 150) of the frame are matched with those of the batch's "
            "middle frame by voting on the offsets of all star pairs, as the frame is and with the "
            "reference turned half a revolution; the version with more agreeing pairs (at least 15) "
            "wins. The main field is the median centre of all matched frames. The value is the "
            "distance of the frame's centre from it divided by the frame width."
        ),
        sample_definition=(
            "The frames of one session, at least eight, more than half of them matched. A frame "
            "with fewer than 15 agreeing pairs gets no value."
        ),
        band="The frame's own filter; a color image is read as stored, with its color pixels mixed.",
        computed_by="pipelines.stacking.pre_processing.frame_set_aside.measure_pointing_offsets",
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method="No uncertainty is reported.",
        register_entry="STK-01",
        purpose=MetricPurpose.DECISION,
        purpose_reason=(
            "A frame centred far from the rest of the session forces the stack to be cut down to "
            "the area every frame shares, so the set-aside step moves it out of the stack."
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
STACKING_STACKED_FWHM_PX = "stacking.stacked_fwhm_px"
STACKING_MEDIAN_INPUT_FWHM_PX = "stacking.median_input_fwhm_px"
STACKING_EXPECTED_STACK_FWHM_PX = "stacking.expected_stack_fwhm_px"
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
STACKING_GROUP_EXPOSURE_S = "stacking.group_exposure_s"
STACKING_GROUP_FRAMES_STACKED = "stacking.group_frames_stacked_count"
STACKING_GROUP_GAIN_APPLIED = "stacking.group_gain_applied"
STACKING_GROUP_REFERENCE_EXPOSURE_S = "stacking.group_reference_exposure_s"
STACKING_EMPTY_APERTURE_NOISE_STACK_UNIT = "stacking.empty_aperture_noise_stack_unit"
STACKING_NOISE_REFERENCE_FLUX_STACK_UNIT = "stacking.noise_reference_flux_stack_unit"
STACKING_EMPTY_APERTURE_NOISE_NORMALIZED = "stacking.empty_aperture_noise_normalized"
STACKING_APERTURE_SET_NUMBER = "stacking.aperture_set_number"
STACKING_EFFECTIVE_FRAME_COUNT = "stacking.effective_frame_count"
STACKING_EFFECTIVE_TIME_S = "stacking.effective_time_s"
STACKING_FRAME_WEIGHT = "stacking.frame_weight"
STACKING_ODD_EVEN_DIFFERENCE_APERTURE_SET_NUMBER = "stacking.odd_even_difference_aperture_set_number"
STACKING_ODD_EVEN_DIFFERENCE_NOISE_STACK_UNIT = "stacking.odd_even_difference_noise_stack_unit"
STACKING_ODD_EVEN_DIFFERENCE_NOISE_NORMALIZED = "stacking.odd_even_difference_noise_normalized"
STACKING_ODD_EVEN_DIFFERENCE_VARIANCE_FACTOR = "stacking.odd_even_difference_variance_factor"
STACKING_ODD_EVEN_DIFFERENCE_MODEL_VARIANCE_RATIO = "stacking.odd_even_difference_model_variance_ratio"

# Added with the noise breakdown (issue #134): how the
# measured noise compares with the prediction, how it grows with the aperture
# size, where the odd–even difference's fixed pattern sits, and the calibration
# frames' predicted noise.
STACKING_MEASURED_TO_PREDICTED_NOISE_RATIO = "stacking.measured_to_predicted_noise_ratio"
STACKING_POINT_SOURCE_DEPTH_5SIGMA_MAG = "stacking.point_source_depth_5sigma_mag"
STACKING_SURFACE_BRIGHTNESS_LIMIT_3SIGMA_10ARCSEC_MAG_PER_ARCSEC2 = (
    "stacking.surface_brightness_limit_3sigma_10arcsec_mag_per_arcsec2"
)
STACKING_ODD_EVEN_DIFFERENCE_APERTURE_RECORD_COUNT = "stacking.odd_even_difference_aperture_record_count"
STACKING_ODD_EVEN_DIFFERENCE_ROW_AVERAGE_SCATTER_STACK_UNIT = (
    "stacking.odd_even_difference_row_average_scatter_stack_unit"
)
STACKING_ODD_EVEN_DIFFERENCE_COLUMN_AVERAGE_SCATTER_STACK_UNIT = (
    "stacking.odd_even_difference_column_average_scatter_stack_unit"
)
STACKING_ODD_EVEN_SUM_ROW_AVERAGE_SCATTER_STACK_UNIT = "stacking.odd_even_sum_row_average_scatter_stack_unit"
STACKING_ODD_EVEN_SUM_COLUMN_AVERAGE_SCATTER_STACK_UNIT = (
    "stacking.odd_even_sum_column_average_scatter_stack_unit"
)
STACKING_EXPECTED_MASTER_DARK_NOISE_STACK_UNIT = "stacking.expected_master_dark_noise_stack_unit"

# The expected empty-aperture noise and its parts, the stack's sky level, the
# master flat's noise, and the brightest star's peak of each exposure group.
STACKING_EXPECTED_EMPTY_APERTURE_NOISE_STACK_UNIT = "stacking.expected_empty_aperture_noise_stack_unit"
STACKING_NORMALIZATION_SCALE = "stacking.normalization_scale"
STACKING_FLAT_NOISE_IN_APERTURE_STACK_UNIT = "stacking.flat_noise_in_aperture_stack_unit"
STACKING_GROUP_PEAK_FRACTION = "stacking.group_brightest_star_peak_fraction"

# The rotation of each frame about the registration reference (per frame, from
# the stacking run).
STACKING_FRAME_REGISTRATION_ROTATION_DEG = "stacking.frame_registration_rotation_deg"

# Whether the flats' dust shadows still match the dust in the raw lights.
# How far the pointing stepped between exposures and how it drifted (per stack,
# from Siril's registration of the run).
STACKING_REGISTRATION_STEP_MEDIAN_PX = "stacking.registration_step_median_px"
STACKING_REGISTRATION_STEP_MAD_PX = "stacking.registration_step_mad_px"

# What the two half stacks share at the scale of a few pixels, and how that
# differs along and across the drift (per library stack, from the half-stack
# difference job).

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
        STACKING_STACKED_FWHM_PX,
        "px",
        "The median star width (full width at half maximum) of the finished stack.",
        (
            "The median star width from `measure_image_fwhm`; for a stack made of exposure groups, "
            "the same measure taken away from the cores the combine patched."
        ),
        "The brightest unsaturated stars of the stack.",
        f"{_STACKING}.fwhm_sampling.measure_fwhm_degradation",
        better=Direction.LOWER,
        register_entry="STK-25",
    ),
    _context_metric(
        STACKING_MEDIAN_INPUT_FWHM_PX,
        "px",
        "The median star width of the frames in the stack.",
        (
            "The median of `measure_image_fwhm` over every frame in the stack, unweighted. A width "
            "the frame quality step stored (`frame.star_width_gaussian_brightest_px`, the same "
            "estimator) is reused instead of measuring the frame again."
        ),
        "Every frame in the stack (the member frames of `determine_stack_members`).",
        f"{_STACKING}.fwhm_sampling.measure_fwhm_degradation",
        better=Direction.LOWER,
        register_entry="STK-25",
        definition_version=2,
    ),
    _context_metric(
        STACKING_EXPECTED_STACK_FWHM_PX,
        "px",
        "The star width the stack should have, given the widths of its input frames.",
        (
            "The weighted root mean square of the member frames' widths (`expected_stack_fwhm`), each "
            "frame weighted as the stack weighted it (`normalized_weights`; Siril's `-weight=wfwhm` "
            "weights rebuilt by `wfwhm_weights`). Equal weights when the weights are unknown."
        ),
        "Every frame in the stack, the same frames as `stacking.median_input_fwhm_px`.",
        "pipelines.stacking.post_processing.stack_quality.expected_stack_fwhm",
        better=Direction.LOWER,
        register_entry="STK-25",
        definition_version=2,
    ),
    _context_metric(
        STACKING_GROUP_EXPOSURE_S,
        "s",
        "The exposure length of one exposure group.",
        "The exposure time that all the frames of the group share.",
        f"One exposure group. {_GROUP_NOTE}",
        "pipelines.stacking.post_processing.exposure_group_report.build_group_summary",
    ),
    _context_metric(
        STACKING_GROUP_FRAMES_STACKED,
        "count",
        "How many frames of one exposure group Siril stacked.",
        "Siril's count of the images stacked for the group.",
        f"One exposure group. {_GROUP_NOTE}",
        "pipelines.stacking.post_processing.exposure_group_report.build_group_summary",
        better=Direction.HIGHER,
    ),
    _context_metric(
        STACKING_GROUP_GAIN_APPLIED,
        "",
        "The brightness gain the final combination applied to one exposure group.",
        (
            "The gain the combination itself measured for the group (the median flux ratio of isolated "
            "stars, or of mid-range pixels), over the groups that were combined. It is 1 for the "
            "reference group. Not stored for a group that was left out, or whose gain the combination "
            "could not measure and so did not apply."
        ),
        f"One exposure group that was combined. {_GROUP_NOTE}",
        "pipelines.stacking.processing.group_combination.combine_exposure_group_images",
        register_entry="STK-19",
    ),
    _context_metric(
        STACKING_GROUP_REFERENCE_EXPOSURE_S,
        "s",
        "The exposure length of the frame Siril lined one exposure group's frames up with.",
        (
            "The exposure time of the group's registration reference frame (the one frame whose transform "
            "in Siril's sequence file is the identity, among the frames Siril kept). Siril matches every "
            "frame of the group to that frame's brightness, so a frame of t seconds in a group whose "
            "reference frame has t_ref seconds is multiplied by about k = t_ref / t, and its noise grows "
            "by the same factor (a design estimate: Siril fits the scale from the frame's stars, which "
            "also absorbs the frame's transparency). The predicted noise (`stacking.expected_*`) uses "
            "k; the forecast reads this row to do the same. For a group whose frames share one exposure "
            "length it is that length. It is not assumed to be the group's main length: Siril picks the "
            "best frame, and a long frame that holds more stars can win. Not stored when no single "
            "reference frame can be identified in a group that holds frames of another length. A stack "
            "of one exposure group stores it too, on that group's subject (the stack itself): the "
            "mean exposure when the frames share one length, else the reference frame's."
        ),
        f"One exposure group that was combined, or the one group of a single-group stack. {_GROUP_NOTE}",
        "pipelines.stacking.post_processing.stack_membership.group_references",
        register_entry="STK-38",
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
    "The apertures are reused by every later stack of the target, and by its subset stacks, which "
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
        STACKING_NOISE_REFERENCE_FLUX_STACK_UNIT,
        "stack_unit",
        "The brightness of the fixed reference stars in this stack, in the stack's own units.",
        (
            "The zero point times the median brightness the reference stars had on the stack that chose "
            "them. A star's brightness is its sky-subtracted sum in a large aperture (3 times the first "
            "stack's star width, never under 8 px, with a 5 px sky ring starting 3 px beyond it), so it "
            "hardly changes with the seeing. The zero point is the median, over the stars, of the ratio of "
            "the star's brightness here to its brightness on the first stack. The 10 stars are the brightest "
            "isolated stars of the first stack. A star whose peak in the registration reference frame is at "
            "or above the camera profile's saturation threshold (or its linearity limit, if lower) is "
            "never used, when the stars are chosen and on every later stack. A stack needs at least 5 usable "
            "stars."
        ),
        "The fixed reference stars of the target, those that fall on this stack and are not saturated.",
        "pipelines.stacking.post_processing.stack_noise.measure_stack_noise",
        better=Direction.NONE,
        purpose_reason=_NOISE_PURPOSE_REASON,
        uncertainty_kind=UncertaintyKind.STATISTICAL_1_SIGMA,
        uncertainty_method=(
            "Statistical, 1 sigma: 1.2533 times 1.4826 times the median absolute deviation of the stars' "
            "brightness ratios, divided by sqrt(k) for k stars (the standard error of a median), times the "
            "first stack's median star brightness. It is 0 on the stack that chose the stars, because that "
            "stack defines the scale. A star that widens past the large aperture would lower its ratio and "
            "widen the scatter; no change in the stars themselves is in the error."
        ),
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
        STACKING_EFFECTIVE_FRAME_COUNT,
        "count",
        "How many equally weighted frames would give the same noise as this weighted stack.",
        (
            "N_eff = (sum of w)^2 / (sum of w^2), where w is each frame's weight (Kish's effective "
            "sample size). It equals the frame count for equal weights. Not stored when the stacker "
            "chose the weights itself and they cannot be rebuilt (noise and star-count weighting)."
        ),
        "The frames that are members of the stack (see `stacking.frame_weight`).",
        "pipelines.stacking.post_processing.stack_membership.effective_frame_count",
        better=Direction.HIGHER,
        purpose_reason=_WEIGHT_PURPOSE_REASON,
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


_ODD_EVEN_DIFFERENCE_PURPOSE_REASON = (
    "The empty-aperture noise of a deep or crowded field still holds structure that every frame "
    "shares and that averaging never removes (STK-38). The difference of two disjoint halves "
    "cancels that structure, so it is the measure of the random noise that more frames do remove. "
    "The forecast check reads it next to the empty-aperture noise and the noise the frames predict. "
    "Nothing decides from it yet."
)
_ODD_EVEN_DIFFERENCE_SAMPLE = (
    "The same empty apertures as the library stack's noise (see `stacking.empty_aperture_noise_stack_unit`), "
    "never chosen here; the job refuses, with a reason, when the halves were measured in other apertures "
    "than the library stack. The subject is the library stack, because the numbers describe its frames. "
    "The library stack's frames are put in order of capture time and split into two disjoint halves, the "
    "1st, 3rd, 5th, ... frame (odd) and the 2nd, 4th, 6th, ... (even), so both halves span the whole "
    "night. The library stack's registration reference frame goes into both halves and is handed to the "
    "stacker as the frame to line up with, so a half cannot choose its own and the pixels of the two "
    "halves coincide; the job still refuses when either half reports another reference frame. Each "
    "half is stacked with the target's normal settings except "
    "that the edges are not trimmed and no frame is set aside. At least 8 frames per half, counting the "
    "shared one, are needed (a design choice, not a measurement); with fewer the rows are not measured. "
    "A Siril failure or a missing registration reference is stored as not measured, with the reason, and "
    "no other number is put in its place."
)
_ODD_EVEN_DIFFERENCE_CANCELS = (
    "The difference A - B of the two half stacks cancels what both halves hold: sky structure, faint "
    "stars, nebula, a fixed pattern from the calibration frames (the master dark, bias and flat are "
    "the same in both halves, so their noise cancels; the master flat's random noise is 4.8% of the "
    "measured noise on M 57, STK-39), and the one shared frame, whose share differs a little between "
    "the halves. It keeps the "
    "random noise of both halves: photon noise, read noise, and the correlation between neighboring "
    "pixels that registration adds, because each frame is resampled on its own and the two halves "
    "hold different frames. It does NOT include structure common to both halves, so it is a lower "
    "limit of the empty-aperture noise, not a replacement for it."
)

_ODD_EVEN_DIFFERENCE_METRICS: tuple[MetricSpec, ...] = (
    _context_metric(
        STACKING_ODD_EVEN_DIFFERENCE_APERTURE_SET_NUMBER,
        "",
        "Which set of empty apertures and reference stars the odd–even difference rows were measured in.",
        _APERTURE_SET_NUMBER_ESTIMATOR.replace(
            "when the stack's noise was not measured", "when the difference was not measured"
        ),
        _ODD_EVEN_DIFFERENCE_SAMPLE,
        "pipelines.stacking.odd_even_difference_run.odd_even_difference_measurements",
        purpose_reason=_APERTURE_SET_NUMBER_REASON,
        register_entry="STK-42",
    ),
    _context_metric(
        STACKING_ODD_EVEN_DIFFERENCE_NOISE_STACK_UNIT,
        "stack_unit",
        "The noise of the difference of two half stacks in an empty patch of sky, in the stack's own units.",
        (
            "The robust spread of the sky-subtracted sums of the empty apertures taken on the image A - B: "
            "1.4826 times the median absolute deviation of the sums, each sum formed as for "
            "`stacking.empty_aperture_noise_stack_unit`. "
            + _ODD_EVEN_DIFFERENCE_CANCELS
            + " If every frame had the same noise sigma, a half with normalized weights a (adding "
            "up to 1) would have the variance sigma^2 x sum(a^2) = sigma^2 / N_eff, the difference "
            "sigma^2 x F, with F = sum((a - b)^2) over the frames of both halves "
            "(`stacking.odd_even_difference_variance_factor`), and the library stack "
            "sigma^2 / N_eff,library. The library stack's own random noise would then be the difference "
            "divided by sqrt(N_eff,library x F), which for two disjoint halves of N equal frames is the "
            "difference divided by 2. Frames differ in noise, and the star-width weights are not noise "
            "weights, so this is an estimate and is not stored as a value; the job's result reports it "
            "and every part of it is stored."
        ),
        _ODD_EVEN_DIFFERENCE_SAMPLE,
        "pipelines.stacking.post_processing.difference_noise.measure_difference_noise",
        better=Direction.LOWER,
        purpose_reason=_ODD_EVEN_DIFFERENCE_PURPOSE_REASON,
        uncertainty_kind=UncertaintyKind.STATISTICAL_1_SIGMA,
        uncertainty_method=_NOISE_UNCERTAINTY,
        register_entry="STK-42",
    ),
    _context_metric(
        STACKING_ODD_EVEN_DIFFERENCE_NOISE_NORMALIZED,
        "",
        "The noise of the difference of two half stacks as a fraction of the reference stars' brightness.",
        (
            "`stacking.odd_even_difference_noise_stack_unit` divided by the reference flux of the first half "
            "(the 10 fixed reference stars, as for `stacking.noise_reference_flux_stack_unit`; the "
            "Siril "
            "normalizes every frame of both halves to the same reference frame, so they share a flux "
            "scale, which STK-42 checks on real halves). The stack's scale "
            "cancels, so it can be read against `stacking.empty_aperture_noise_normalized`. "
            + _ODD_EVEN_DIFFERENCE_CANCELS
        ),
        _ODD_EVEN_DIFFERENCE_SAMPLE,
        "pipelines.stacking.post_processing.difference_noise.measure_difference_noise",
        better=Direction.LOWER,
        purpose_reason=_ODD_EVEN_DIFFERENCE_PURPOSE_REASON,
        uncertainty_kind=UncertaintyKind.STATISTICAL_1_SIGMA,
        uncertainty_method=(
            "Statistical, 1 sigma: as for `stacking.empty_aperture_noise_normalized` (the relative error of "
            "the spread, 1.1664 / sqrt(n), and of the zero point, added in quadrature). The stacker's "
            "run-to-run differences and the choice of which frames fall in which half are not included."
        ),
        register_entry="STK-42",
    ),
    _context_metric(
        STACKING_ODD_EVEN_DIFFERENCE_VARIANCE_FACTOR,
        "",
        (
            "How many times a single frame's variance the difference of the two half stacks would have "
            "if every frame had the same noise."
        ),
        (
            "F = sum over all frames of (a - b)^2, where a and b are the frame's normalized weights in "
            "the odd and the even half (each half's weights add up to 1; a frame in one half only has 0 "
            "in the other). For disjoint halves it is sum(a^2) + sum(b^2) = 1 / N_eff,odd + 1 / N_eff,even. "
            "The one frame in both halves, the registration reference frame, has the largest star-width "
            "weight and lowers F by twice the product of its two shares, because its noise cancels in "
            "the difference. Not stored when a half's weights "
            "cannot be rebuilt."
        ),
        "The frames of both halves.",
        "pipelines.stacking.odd_even_difference_run.difference_variance_factor",
        better=Direction.NONE,
        purpose_reason=_ODD_EVEN_DIFFERENCE_PURPOSE_REASON,
        register_entry="STK-42",
    ),
    _context_metric(
        STACKING_ODD_EVEN_DIFFERENCE_MODEL_VARIANCE_RATIO,
        "",
        (
            "How many times the library stack's variance the difference of the two half stacks should have, "
            "when each frame has the noise the sky and the camera predict for it."
        ),
        (
            "R = sum over all frames of (a - b)^2 v, divided by sum over all frames of s^2 v. Here a and b "
            "are the frame's normalized weights in the odd and the even half, s its normalized weight in "
            "the library stack, and v = (sky electrons + read noise^2) / gain^2 the frame's own variance in "
            "ADU squared, from its stored sky rate, exposure and camera profile (the model of "
            "the expected noise). Unlike "
            "`stacking.odd_even_difference_variance_factor` it lets frames differ in "
            "noise (the sky changes through a night). The library stack's own random "
            "noise is then the difference divided by sqrt(R). Not stored when a frame has no stored sky "
            "rate, gain or read noise, or a weight is unknown."
        ),
        "The frames of both halves, with the library stack's weights.",
        "pipelines.stacking.odd_even_difference_run.model_variance_ratio",
        better=Direction.NONE,
        purpose_reason=_ODD_EVEN_DIFFERENCE_PURPOSE_REASON,
        register_entry="STK-42",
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
        "Whether every master calibration frame was built from enough frames.",
        (SubjectLevel.STACK,),
    ),
    CheckSpec(
        STACKING_GATE_DARK_LEVEL,
        "",
        "Whether the dark frames sat at the bias level of their own setting.",
        (SubjectLevel.STACK,),
    ),
    CheckSpec(
        STACKING_GATE_DARK_NOISE,
        "",
        "Whether the dark frames were no quieter than the camera's read noise.",
        (SubjectLevel.STACK,),
    ),
    CheckSpec(
        STACKING_GATE_DARK_ZERO_PIXEL_FRACTION,
        "fraction",
        "Whether the dark frames were cut off at zero.",
        (SubjectLevel.STACK,),
    ),
    CheckSpec(
        STACKING_GATE_DARK_LIGHT_LEAK,
        "",
        "Whether light reached the sensor while the dark frames were taken.",
        (SubjectLevel.STACK,),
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
        "Whether every light frame had a dark at its exposure.",
        (SubjectLevel.STACK,),
    ),
    CheckSpec(
        STACKING_GATE_LIGHT_TEMPERATURE_SPREAD,
        "degC",
        "Whether the lights of one exposure were taken within the temperature a dark can match.",
        (SubjectLevel.STACK,),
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
        "Whether the raw frames were clipped at zero.",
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
    "multiplied by the stack's own measured scale (`stacking.normalization_scale`), so the row's "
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
        STACKING_NORMALIZATION_SCALE,
        "",
        "The scale Siril's normalization gave the stack, measured from its stars (1 is no scaling).",
        (
            "Siril's `-norm=addscale` multiplies each registered frame by a scale chosen to match the "
            "frame's pixel spread to the reference frame's, and does not save it. The scale of the "
            "registration reference frame is 1 by Siril's definition. For each of the target's fixed "
            "reference stars that is not saturated in the reference frame, the star's flux in the stack "
            "is divided by its flux in the registration reference frame (the large aperture and sky "
            "ring of `stacking.noise_reference_flux_stack_unit`, the reference frame's pixel found with "
            "the trim offset, after a check that the brightest stars of the two images coincide). The "
            "median of the ratios is divided by the ratio Siril would give with no scaling: 1 / 65535 "
            "stack unit per ADU for one exposure group, and that times the mean exposure per frame over "
            "the reference group's exposure for a stack of groups (the combine divides each group by its "
            "exposure, puts the group on the reference group's brightness with the gain, which is 1 for "
            "the reference group, and multiplies by the mean exposure). At least 5 stars are needed. "
            "Clouds or haze in some frames lower the stack's flux against the reference frame and bias "
            "the value low; a reference frame clearer than the average frame does the same. The stack's "
            "flux follows the weighted mean of the frames' scales and its noise the weighted root mean "
            "square; the two differ by about 1% for scales of 1.0 to 1.35 (design estimate). For a stack "
            "of several groups it is the reference group's scale; the other groups' own scales are "
            "inside their gains."
        ),
        "The fixed reference stars of the target that fall on the stack and are not saturated in the "
        "registration reference frame. Not measured when the stack has no named reference frame (a "
        "member frame that stands in for it has a scale of its own).",
        "pipelines.stacking.post_processing.normalization_scale.measure_normalization_scale",
        purpose_reason=(
            "The expected noise parts are multiplied by it, so that the noise the frames predict is on "
            "the scale of the stack. It is its own row so the unscaled parts stay derivable."
        ),
        uncertainty_kind=UncertaintyKind.STATISTICAL_1_SIGMA,
        uncertainty_method=(
            "Statistical, 1 sigma: 1.2533 times 1.4826 times the median absolute deviation of the stars' "
            "flux ratios, divided by sqrt(k) for k stars (the standard error of a median), divided by the "
            "expected ratio. The bias from clouds or an unrepresentative reference frame is not in it."
        ),
        register_entry="STK-38",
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
    _context_metric(
        STACKING_GROUP_PEAK_FRACTION,
        "fraction",
        "How close the brightest star's peak is to the ceiling at this exposure (1 is the ceiling).",
        (
            "For each sampled raw frame of the group: the brightest star's peak above the sky divided by "
            "the room between the sky (the frame's median) and the ceiling. The peak is the highest "
            "pixel whose four neighbors are at least 20% of the way up (so a hot pixel is not a "
            "star). When the frame is clipped (4 or more connected pixels at its highest value), the "
            "ceiling is that value and the peak is estimated from the pixels just outside the clipped "
            "core with a Moffat profile (beta 3). An estimate is checked, for the camera, against two "
            "exposure lengths of the same field: it is stored as assumed, with the error of that check "
            "in the reason, when the largest estimate of the group is within the largest size checked for "
            "the camera (set in the camera's config section as "
            "`stacking.checked_estimate_range_room_multiples`: 80 times the room for the ZWO ASI 533MM Pro, "
            "and no checked range, 0, for any camera with no value), where the estimated peak grew within "
            f"{resolve(CHECKED_ESTIMATE_ERROR_FRACTION).value:.0%} "
            "of the exposure ratio in at least 90% of the cases; "
            "beyond it the row is not measured, with the size of the estimate. The group's "
            "value is the median of the frames' fractions; the range test uses the largest estimate. For "
            "an unclipped frame the ceiling is the camera profile's clip ceiling."
        ),
        "Up to 3 raw frames spread through the group. " + _GROUP_NOTE,
        "pipelines.stacking.post_processing.exposure_group_report.summarize_group_peak",
        purpose=MetricPurpose.DECISION,
        purpose_reason=(
            "The planner reads how near the ceiling the brightest "
            "star is at the exposure that was used. The peak grows in proportion to the exposure."
        ),
        decisions=("exposure length",),
        uncertainty_method=(
            "No uncertainty is reported. The count of frames behind the median is the sample count. "
            "The error of an estimated peak is stated in the row's reason, from register entry STK-41."
        ),
        register_entry="STK-40",
    ),
)

# Six months after the metrics below were first measured (2026-10-23): the
# usual review date for an exploratory metric.
_FRAME_SHAPE_REVIEW_DATE = datetime.date(2027, 4, 30)

_FRAME_ROW_SAMPLE = (
    "One row for each frame the run gave to the stacking program, in the frame's own subject (the same "
    "subject as `stacking.frame_weight`). The frame's time is the timestamp of its frame record, joined "
    "by the subject id: the frame header's DATE-OBS (DATE when there is none), which by the FITS "
    "convention is the start of the exposure. The angle depends on which frame is the registration "
    "reference, so values compare only within one `run_id`: a restack that picks another reference "
    "changes them. The reason of a measured row names the reference frame and the image parity (the "
    "sign of det(CD) of the stack's plate solution, or unknown). A frame Siril could not register or "
    "never read, and every frame of a spectral stack, gets a row that is not measured, with the reason."
)

_FRAME_SHAPE_METRICS: tuple[MetricSpec, ...] = (
    MetricSpec(
        name=STACKING_FRAME_REGISTRATION_ROTATION_DEG,
        definition_version=1,
        unit="deg",
        checkpoint=Checkpoint.STACKING,
        levels=(SubjectLevel.FRAME,),
        better=Direction.NONE,
        meaning=(
            "The rotation of one frame about the registration reference, from the transform Siril "
            "fitted to line the frame's stars up with the reference frame's."
        ),
        decisions=("polar alignment",),
        estimator=(
            "The rotation of the polar decomposition of the 2 x 2 part of the 3 x 3 homography Siril "
            "saves for the frame in its registration table (the transform that moves the frame onto the "
            "reference): atan2(h10 - h01, h00 + h11) in degrees, which a small shear in the fit does not "
            "change. It is given only when the determinant of the 2 x 2 part is positive. Siril's image "
            "coordinates have x along the columns and y counted up from the last row of the array "
            "(y = height - 1 - row), so a positive angle turns the frame's x axis toward +y "
            "(counterclockwise when the array is drawn with its first row at the top). It is the "
            "rotation of the transform, so the frame's own orientation relative to the reference is "
            "the opposite sign. The angle lies in (-180, 180] degrees: a meridian flip turns the field "
            "by about 180 degrees, so the stored series jumps by about 360 degrees at the wrap and a "
            "reader unwraps it. It is not a polar-alignment error: the conversion belongs to the "
            "`wayfindinglib` library. The reference frame reads 0 by construction. A sequence whose "
            "frames are all the identity transform (already registered) is not measured. A spectral "
            "stack is registered by shift only, so it has no rotation."
        ),
        sample_definition=_FRAME_ROW_SAMPLE,
        band=_BAND,
        computed_by="pipelines.stacking.post_processing.field_rotation.field_rotation_measurements",
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method=(
            "No uncertainty is reported. Siril does not save the error of its fit. The register entry "
            "gives the spread of the angle over a night, which is an upper bound on the precision."
        ),
        register_entry="STK-43",
        purpose=MetricPurpose.EXPLORATORY,
        exploratory_question=(
            "Does the rotation of the frames about the reference drift through a night by an amount "
            "that tracks the polar-alignment error, once it is converted in `wayfindinglib`, and is "
            "Siril's angle precise enough to see it?"
        ),
        review_date=_FRAME_SHAPE_REVIEW_DATE,
    ),
)


_SHIFT_SAMPLE = (
    "The frames Siril registered, put in order of capture time (the frame header's DATE-OBS, DATE when "
    "there is none). Each frame's pointing is where Siril's transform puts the middle of the image, "
    "compared with the registration reference frame, in pixels; a frame without a capture time, and a "
    "frame Siril dropped, are left out. A stack whose frames were already registered (every transform is "
    "the identity) is not measured, and neither is a stack that joins several exposure groups (each "
    "group has its own reference). Siril registers a spectral stack by shift only; its shifts are "
    "used the same way."
)
_SHIFT_PURPOSE_REASON = (
    "It tells a reader whether the run was dithered, which decides how far a pattern fixed on the "
    "sensor averages out in the stack. No decision uses it directly."
)
_SHIFT_SUSPECT = (
    "The step rows are not measured when more than 10% of the pairs of one night have a step longer than "
    "50 px, or when more than half of the frames have exactly the identity transform: the transforms "
    "of such a run (some DSLR groups) are not pointings."
)
_DITHER_CAVEAT = (
    "A median step of 0.3 to 0.6 pixel is a slow drift plus the noise of the fit and does not show that "
    "the run was dithered. "
    "The measurement is a distance moved, whatever moved it. The number of pairs is the sample count "
    "of the row."
)

_SHIFT_METRICS: tuple[MetricSpec, ...] = (
    _context_metric(
        STACKING_REGISTRATION_STEP_MEDIAN_PX,
        "px",
        "The median distance the pointing moved between two exposures taken one after the other.",
        (
            "For each pair of neighboring exposures of one observing night, the distance between their "
            "pointings, sqrt(dx^2 + dy^2) in pixels; the median over the pairs used. A pair across two "
            "observing nights is left out. A pair whose step is longer than 50 px is left out and counted "
            "(as degenerate): the stored shifts of some DSLR groups are "
            "thousands of pixels and are not pointing. At least 5 pairs are needed. "
            + _SHIFT_SUSPECT
            + " "
            + _DITHER_CAVEAT
        ),
        _SHIFT_SAMPLE,
        "pipelines.stacking.post_processing.registration_shifts.step_summary",
        register_entry="STK-44",
        purpose_reason=_SHIFT_PURPOSE_REASON,
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method=(
            "No uncertainty is reported. The spread of the steps is stored beside it "
            "(`stacking.registration_step_mad_px`)."
        ),
    ),
    _context_metric(
        STACKING_REGISTRATION_STEP_MAD_PX,
        "px",
        "How much the steps between neighboring exposures vary: the median absolute deviation.",
        (
            "The median of the absolute differences between each used step and the median step "
            "(`stacking.registration_step_median_px`). It is not scaled to a standard deviation. A random "
            "dither has a wide spread and a pure drift has a narrow one. A dither that happens every few "
            "exposures changes fewer than half of the steps and leaves this value small."
        ),
        _SHIFT_SAMPLE,
        "pipelines.stacking.post_processing.registration_shifts.step_summary",
        register_entry="STK-44",
        purpose_reason=_SHIFT_PURPOSE_REASON,
    ),
)


_FIXED_PATTERN_NOTE = (
    "It is the same in every frame, so it is fixed-pattern noise: more frames do not average it down."
)
_LINE_PATTERN_SAMPLE = (
    "The pixels of the two half stacks that hold data in both and lie at least 13 px from every pixel "
    "the faint-source mask flags (the mask of `stacking.empty_aperture_noise_stack_unit`, which also "
    "flags the stars). Each image row (or column) needs at least 100 such pixels to give a mean. The "
    "means are high-pass filtered by subtracting a running mean over 31 lines (the lines nearer than "
    "half a window to the edge are not used), so a smooth gradient does not count. The stack is not "
    "rotated by registration beyond a small angle, so image rows "
    "are the sensor's rows to good approximation."
)
_LINE_PATTERN_UNCERTAINTY = (
    "Statistical, 1 sigma: 1.1664 times the spread divided by sqrt(m) for m lines. The lines are "
    "treated as independent, which the running mean makes slightly optimistic."
)
_LINE_PATTERN_PURPOSE = (
    "Banding (line pattern noise) adds the same offset along a whole row or column. In the odd–even "
    "difference it cancels with the fixed pattern; in the sum it stays. The ratio of the sum's "
    "scatter to the difference's says whether the empty sky has line structure that frames share. "
    "Nothing decides from it yet; the library's later shape test reads it."
)


def _line_pattern_metric(name: str, which: str, direction: str, image: str) -> MetricSpec:
    """Declare one line-pattern scatter of the odd–even difference run.

    Parameters
    ----------
    name : `str`
        The metric name.
    which : `str`
        ``"difference"`` or ``"sum"``, the image the scatter is taken on.
    direction : `str`
        ``"row"`` or ``"column"``.
    image : `str`
        Words naming the image, for the description.

    Returns
    -------
    spec : `MetricSpec`
        The declaration. The value is a Design estimate until a real-data
        check backs it.
    """
    return _context_metric(
        name,
        "stack_unit",
        f"The scatter of the {direction} averages of the empty sky in the {image}, in the stack's own units.",
        (
            f"For every image {direction} the mean of the usable empty-sky pixels of the {image} is taken; "
            "the means minus their running mean over 31 lines give the scatter, 1.4826 times the median "
            f"absolute deviation. The {image} is "
            + (
                "A - B of the two half stacks, which keeps only what differs between the halves."
                if which == "difference"
                else "A + B of the two half stacks (not halved), which keeps what the halves share and "
                "adds their random noise."
            )
            + " For independent pixels the scatter of line means is the pixel noise over sqrt(n), the same "
            "in both images; a larger scatter in the sum than in the difference is structure shared by "
            "the halves along the lines."
        ),
        _ODD_EVEN_DIFFERENCE_SAMPLE + " " + _LINE_PATTERN_SAMPLE,
        "pipelines.stacking.post_processing.odd_even_apertures.measure_line_pattern",
        better=Direction.LOWER,
        purpose_reason=_LINE_PATTERN_PURPOSE,
        uncertainty_kind=UncertaintyKind.STATISTICAL_1_SIGMA,
        uncertainty_method=_LINE_PATTERN_UNCERTAINTY,
        register_entry="STK-42",
    )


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
        "The one stack the two inputs describe (a library stack, or a subset that stores both).",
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
            "circular aperture whose radius is the stack's star width (`stacking.stacked_fwhm_px`). It is "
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
        "pipelines.stacking.post_processing.depth_limits.measure_depth_limits",
        better=Direction.HIGHER,
        purpose_reason=_DEPTH_PURPOSE_REASON,
        uncertainty_kind=UncertaintyKind.STATISTICAL_1_SIGMA,
        uncertainty_method=_DEPTH_UNCERTAINTY,
        band="Gaia G (330 to 1050 nm) as the stack's zero point is set; the stack's filter is not G.",
        register_entry="STK-36",
    ),
    _context_metric(
        STACKING_SURFACE_BRIGHTNESS_LIMIT_3SIGMA_10ARCSEC_MAG_PER_ARCSEC2,
        "mag/arcsec2",
        "The faintest surface brightness the stack detects at 3 sigma over 10 by 10 arcsecond boxes.",
        (
            "mu = ZP - 2.5 log10(3 sigma_box / 100 arcsec2), the convention of Roman et al. (2020) used "
            "by Euclid. sigma_box is the noise of the sum over a 10 by 10 arcsecond box, found as for the "
            "point-source depth with the box treated as the circle of equal area (10 arcsec divided by "
            "the pixel scale, squared, in pixels). The row's reason says whether the box lies between the "
            "measured aperture areas or beyond them (an extrapolation), and that a missing exponent "
            "was replaced by 0.5. The zero point, band and caveats are those of "
            "`stacking.point_source_depth_5sigma_mag`. Not measured when the noise or the zero point is "
            "missing."
        ),
        (
            "The stack's empty-aperture noise rows and the reference stars of the target's aperture set "
            "that fall on this stack and are not saturated. Library stacks only."
        ),
        "pipelines.stacking.post_processing.depth_limits.measure_depth_limits",
        better=Direction.HIGHER,
        purpose_reason=_DEPTH_PURPOSE_REASON,
        uncertainty_kind=UncertaintyKind.STATISTICAL_1_SIGMA,
        uncertainty_method=_DEPTH_UNCERTAINTY,
        band="Gaia G (330 to 1050 nm) as the stack's zero point is set; the stack's filter is not G.",
        register_entry="STK-36",
    ),
    _context_metric(
        STACKING_ODD_EVEN_DIFFERENCE_APERTURE_RECORD_COUNT,
        "count",
        "How many apertures the odd–even difference's per-aperture record holds.",
        (
            "The number of empty apertures with a usable sum in both the sum image A + B and the "
            "difference image A - B of the two half stacks. The record itself is a JSON file beside the "
            "library stack named `<stack name>_odd_even_apertures.json`; for each aperture it holds the "
            "stack position (x, y), the distance from the image center, the distance from the target's "
            "position (when known), the sum value and the difference value (both in stack units, not "
            "halved). The file's path is in the row's reason. A value cannot hold a path, and a "
            "table of 100 numbers is too large for a row."
        ),
        _ODD_EVEN_DIFFERENCE_SAMPLE,
        "pipelines.stacking.post_processing.odd_even_apertures.save_odd_even_aperture_record",
        purpose_reason=(
            "Each aperture's sum carries random plus fixed noise and its difference carries random noise "
            "only. The library's later tests of where the fixed pattern sits (radial trend, plane, rise "
            "near the target, banding) read these records."
        ),
        register_entry="STK-42",
    ),
    _line_pattern_metric(
        STACKING_ODD_EVEN_DIFFERENCE_ROW_AVERAGE_SCATTER_STACK_UNIT, "difference", "row", "difference image"
    ),
    _line_pattern_metric(
        STACKING_ODD_EVEN_DIFFERENCE_COLUMN_AVERAGE_SCATTER_STACK_UNIT,
        "difference",
        "column",
        "difference image",
    ),
    _line_pattern_metric(STACKING_ODD_EVEN_SUM_ROW_AVERAGE_SCATTER_STACK_UNIT, "sum", "row", "sum image"),
    _line_pattern_metric(
        STACKING_ODD_EVEN_SUM_COLUMN_AVERAGE_SCATTER_STACK_UNIT, "sum", "column", "sum image"
    ),
    _context_metric(
        STACKING_EXPECTED_MASTER_DARK_NOISE_STACK_UNIT,
        "stack_unit",
        "The noise the master dark's own noise adds to an empty-aperture sum, in the stack's units.",
        (
            "One dark frame has a read noise of R electrons at the stack's gain g (R / g ADU per "
            "pixel). A master dark averaged from N dark frames has R / (g sqrt(N)) per pixel. The master "
            "is subtracted from every light frame, so the same pattern enters every frame; it does not "
            "average down with more lights. The weighted mean of the frames' R / g (each times its "
            "exposure scale) is multiplied by the stack unit per ADU, by sqrt of the aperture area in "
            "pixels (independent pixels), by the stack's "
            "normalization scale, and divided by sqrt(N). N is the number of dark frames the run "
            "staged. The shot noise of the dark current in each dark frame is not included, because "
            "the camera profile holds no dark-current rate, so the value is a lower bound for a warm "
            "sensor. " + _FIXED_PATTERN_NOTE + " Stored for a stack of one exposure group; a stack "
            "of several groups stacks darks of several lengths and gets no value."
        ),
        (
            "The member frames' gain and read noise from the camera profile, their weights, and the "
            "count of dark frames the run applied. Not measured when no dark was applied, the "
            "stack combines several exposure groups, or the frame inputs are missing."
        ),
        "pipelines.stacking.post_processing.expected_noise.expected_master_dark_noise",
        better=Direction.LOWER,
        purpose_reason=(
            "It is a named part of the fixed-pattern noise, so the loss account can say how much of the "
            "excess the master dark explains. The master flat's part is "
            "`stacking.flat_noise_in_aperture_stack_unit`."
        ),
        uncertainty_method=_NO_PROPAGATED_UNCERTAINTY,
        register_entry="STK-39",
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
        "Whether an exposure group was left out of the combined stack for a reason other than nonlinearity.",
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
    camera_without_profile_spec("stacking"),
)

# ---------------------------------------------------------------------------
# The star shape of the stack image: the frame star-shape metrics, measured on
# the stacked pixels by the same code.
# ---------------------------------------------------------------------------

# The note added to the sample definition of each stack star-shape metric.
_STACK_STAR_SHAPE_NOTE = (
    " For a stack the same measurement runs on the stacked image: the stars are those of the stack, "
    "the stack's own plateau (not a camera limit) decides which stars are near saturation, and a "
    "stack made of color planes is measured plane by plane. A spectral stack is not measured."
)


def _stack_star_shape_spec(frame_name: str, stack_name: str) -> MetricSpec:
    """Declare the stack form of a frame star-shape metric.

    The stack metric repeats the frame metric's unit, direction, estimator,
    purpose and evidence identifier, so one definition holds at both levels.
    Only the name, the checkpoint, the subject level and the texts that name
    the subject change.

    Parameters
    ----------
    frame_name : `str`
        The name of the frame metric to repeat.
    stack_name : `str`
        The name of the stack metric.

    Returns
    -------
    spec : `MetricSpec`
        The declaration of the stack metric.
    """
    frame_spec = next(spec for spec in FRAME_METRICS if spec.name == frame_name)
    fields = frame_spec.model_dump()
    fields.update(
        name=stack_name,
        definition_version=1,
        checkpoint=Checkpoint.STACKING,
        levels=(SubjectLevel.STACK,),
        meaning=f"In the stacked image: {frame_spec.meaning[0].lower()}{frame_spec.meaning[1:]}",
        sample_definition=frame_spec.sample_definition + _STACK_STAR_SHAPE_NOTE,
        band="The stack's filter or channel; a stack stored as color planes is measured plane by plane.",
        estimator=frame_spec.estimator.replace(frame_name, stack_name),
    )
    if frame_spec.purpose_reason:
        fields["purpose_reason"] = (
            frame_spec.purpose_reason.replace(frame_name, stack_name)
            + " In a stack the stars are the sum of many frames, so a round stack from stretched "
            "frames means the stretch changed from frame to frame."
        )
    return MetricSpec.model_validate(fields)


_STACK_STAR_SHAPE_METRICS: tuple[MetricSpec, ...] = (
    _stack_star_shape_spec(FRAME_STAR_ELONGATION, STACKING_STAR_ELONGATION),
    _stack_star_shape_spec(FRAME_STAR_ELONGATION_ANGLE_DEG, STACKING_STAR_ELONGATION_ANGLE_DEG),
    _stack_star_shape_spec(FRAME_STAR_ELONGATION_COHERENCE, STACKING_STAR_ELONGATION_COHERENCE),
    *(
        _stack_star_shape_spec(frame_name, frame_name.replace("frame.", "stacking.", 1))
        for frame_name in FRAME_STAR_WIDTH_REGION_PX.values()
    ),
)

# The stack metric that repeats each frame star-shape metric, by frame name.
STACK_STAR_SHAPE_METRIC_BY_FRAME_METRIC: dict[str, str] = {
    FRAME_STAR_ELONGATION: STACKING_STAR_ELONGATION,
    FRAME_STAR_ELONGATION_ANGLE_DEG: STACKING_STAR_ELONGATION_ANGLE_DEG,
    FRAME_STAR_ELONGATION_COHERENCE: STACKING_STAR_ELONGATION_COHERENCE,
    **{
        frame_name: frame_name.replace("frame.", "stacking.", 1)
        for frame_name in FRAME_STAR_WIDTH_REGION_PX.values()
    },
}


STACKING_METRICS: tuple[MetricSpec, ...] = (
    *_DECLARED_BEFORE_PHASE_3,
    *_STACK_STAR_SHAPE_METRICS,
    *_VALUE_METRICS,
    *_NOISE_AND_WEIGHT_METRICS,
    *_ODD_EVEN_DIFFERENCE_METRICS,
    *_SCIENCE_METRICS,
    *_NOISE_BREAKDOWN_METRICS,
    *_FRAME_SHAPE_METRICS,
    *_SHIFT_METRICS,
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
    "rejected_pixel_fraction": STACKING_GATE_REJECTED_PIXEL_FRACTION,
    "stack_sharpness": STACKING_GATE_STACK_SHARPNESS,
    "spectral_registration": STACKING_GATE_SPECTRAL_REGISTRATION,
    "saturated_pixel_fraction": STACKING_GATE_SATURATED_PIXEL_FRACTION,
    "zero_pixel_fraction": STACKING_GATE_ZERO_PIXEL_FRACTION,
    "negative_pixels": STACKING_GATE_NEGATIVE_PIXELS,
}

STACKING_CHECKS: tuple[CheckSpec, ...] = (*_GATE_CHECKS, *_NOTICE_CHECKS, *_VALUE_CHECKS)
