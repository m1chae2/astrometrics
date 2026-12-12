"""Purpose: The table of rules that turn measurements into statements.

Description: Every warning, recommendation and constraint that the library
makes about a target's data has one row in `RESULT_QUALITY_RULES`. A row
names the metrics it reads, each pinned to one definition version, so a
change in what a metric means makes the rule say "remeasure" instead of
reading numbers of another meaning. A row also names its action class (the
kind of change it asks for), its limits, the validation register entry
behind it, and a wording template.

Two kinds of row exist:

* A plain row (``computed_by`` is ``None``) compares a measurement with a
  limit. `judge_results` in ``judge_results.py`` evaluates it.
* A row with ``computed_by`` set is made by another module, named in that
  field, because the statement needs more than one comparison (a forecast,
  a fit, an efficiency, a join with the calibration library). The row is
  still here so the whole rule set can be read, tested and audited in one
  place.

`DEFERRED_RULES` lists the items of the decision catalog (issue #93)
that have no row yet, each with the reason. A rule never reads an
exploratory metric (issue #95), so items whose metrics are exploratory
wait there until the metric is promoted.

The library never advises hardware (issue #93). When only new hardware
would help, a row makes a ``constraint`` statement and proposes nothing.

Every number below carries the place it comes from. Numbers that are design
estimates are listed in the validation register (``WAY-D05`` to ``WAY-D09``,
``WAY-D60`` to ``WAY-D68``, ``WAY-D78`` to ``WAY-D81``) with a way to
measure them on your own data.
"""

from pydantic import BaseModel, ConfigDict

from astrometricslib.parameters import (
    STRETCHED_STAR_WARNING_ELONGATION,
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
    resolve_parameter,
)
from astrometricslib.reports import LimitTier, QualityLimit
from wayfindinglib.models.quality.rule import MetricRequirement, QualityRule
from wayfindinglib.models.quality.statements import ActionClass, Confidence, Severity, StatementKind

# Metric names the rules read. Each is a registered metric name; the
# conformance test (`wayfindinglib/test/test_quality_rule_conformance.py`)
# checks that each exists at the pinned version.
PEAK_FRACTION_METRIC = "stacking.group_brightest_star_peak_fraction"
SKY_NOISE_METRIC = "frame.sky_noise_e"
READ_NOISE_METRIC = "frame.read_noise_e"
SKY_RATE_METRIC = "frame.sky_rate_e_per_s_per_px"
ELONGATION_METRIC = "frame.star_elongation"
RAW_FRAME_CLIPPING_METRIC = "stacking.gate_raw_frame_clipping"
FLAT_NOISE_IN_APERTURE_METRIC = "stacking.flat_noise_in_aperture_stack_unit"
EMPTY_APERTURE_NOISE_METRIC = "stacking.empty_aperture_noise_stack_unit"
ODD_EVEN_APERTURE_RECORD_COUNT_METRIC = "stacking.odd_even_difference_aperture_record_count"
ODD_EVEN_DIFFERENCE_ROW_SCATTER_METRIC = "stacking.odd_even_difference_row_average_scatter_stack_unit"
ODD_EVEN_DIFFERENCE_COLUMN_SCATTER_METRIC = "stacking.odd_even_difference_column_average_scatter_stack_unit"
ODD_EVEN_SUM_ROW_SCATTER_METRIC = "stacking.odd_even_sum_row_average_scatter_stack_unit"
ODD_EVEN_SUM_COLUMN_SCATTER_METRIC = "stacking.odd_even_sum_column_average_scatter_stack_unit"
FLAT_NOISE_FRACTION_METRIC = "stacking.flat_noise_fraction"
FLAT_FRAME_COUNT_METRIC = "stacking.flat_frame_count"
REJECTED_PIXEL_FRACTION_METRIC = "stacking.rejected_pixel_fraction"
STACKED_STAR_WIDTH_METRIC = "stacking.stacked_fwhm_px"
EXPECTED_STACK_STAR_WIDTH_METRIC = "stacking.expected_stack_fwhm_px"
EFFECTIVE_TIME_METRIC = "stacking.effective_time_s"
STAR_WIDTH_PIXELS_METRIC = "frame.star_width_moffat_px"
STAR_WIDTH_EFFECTIVE_ARCSEC_METRIC = "frame.star_width_effective_arcsec"
FOCUSER_TEMPERATURE_METRIC = "frame.focuser_temperature_degc"
STAR_WIDTH_MOFFAT_ARCSEC_METRIC = "frame.star_width_moffat_arcsec"
SET_ASIDE_SKY_MEDIAN_METRIC = "frame.set_aside_sky_median_adu"
DETECTED_REGION_COUNT_METRIC = "frame.detected_region_count"
# The stack's self-checks of its dark and bias frames (STK-47 to STK-53). The
# value of each is the number the check measured, written so that it does not
# depend on the check's limit; the row also holds the outcome.
DARK_ZERO_PIXEL_GATE_METRIC = "stacking.gate_dark_zero_pixel_fraction"
BIAS_ZERO_PIXEL_GATE_METRIC = "stacking.gate_bias_zero_pixel_fraction"
DARK_LIGHT_LEAK_GATE_METRIC = "stacking.gate_dark_light_leak"
DARK_LEVEL_GATE_METRIC = "stacking.gate_dark_level"
BIAS_LEVEL_GATE_METRIC = "stacking.gate_bias_level"
DARK_NOISE_GATE_METRIC = "stacking.gate_dark_noise"
BIAS_NOISE_GATE_METRIC = "stacking.gate_bias_noise"
CALIBRATION_FRAME_COUNT_GATE_METRIC = "stacking.gate_calibration_frame_count"

# The brightest star's peak, as a fraction of the room between the sky and the
# ceiling, at which the star clips. 1.0 is the ceiling by definition, so the
# value needs no measurement (tier: geometry).
CLIPPING_PEAK_FRACTION = TunedParameter(
    name="wayfinding.clipping_peak_fraction",
    default=1.0,
    unit="fraction",
    description=(
        "The brightest star's peak, as a fraction of the room between the sky and the ceiling, at which "
        "the star clips."
    ),
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="WAY-D05",
)

# The fraction of the room that a clipped exposure is scaled back to. It is
# the value `TARGET_PEAK_FRACTION` that astrometricslib used for its old
# "recommended exposure" (0.8: bright enough for a good signal, with a margin
# of 20% for a change in seeing or sky). It is a design estimate, register
# entry WAY-D05. Measure it by taking one star at several exposures and
# finding the one where the peak sits at 0.8 of the room.
TARGET_PEAK_FRACTION = TunedParameter(
    name="wayfinding.target_peak_fraction",
    default=0.8,
    unit="fraction",
    description="The fraction of the room that a clipped exposure is scaled back to.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="WAY-D05",
)

# The least ratio of the sky's photon noise to the camera's read noise in one
# pixel. At 3 the read noise adds 1/9 to the variance, so the total noise is
# 5.4% above the sky noise alone, an exposure where the sky dominates (the
# same derivation as the efficiency batch: eta of the read-noise factor at
# least 0.9 means sky variance at least 9 times the read-noise variance).
# Design estimate, register entry WAY-D06.
MINIMUM_SKY_TO_READ_NOISE_RATIO = TunedParameter(
    name="wayfinding.minimum_sky_to_read_noise_ratio",
    default=3.0,
    unit="ratio",
    description="The least ratio of the sky's photon noise to the camera's read noise in one pixel.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="WAY-D06",
)

# The most stretched the stars may be (long axis divided by short axis; 1 is
# round) before the rule warns is `STRETCHED_STAR_WARNING_ELONGATION` (1.2),
# imported above, not declared here. astrometricslib owns it, because its
# frame-status rule flags a stacked frame at the same level. Design estimate,
# register entry WAY-D07.

# The share of the stack's noise variance that the master flat may add before
# the rule warns. 0.03 is the figure of STK-05: a flat that adds under 3% to
# the variance leaves a fixed pattern too small to see. Design estimate (the
# stack-level reading is new), register entry WAY-D08.
FLAT_VARIANCE_SHARE_LIMIT = TunedParameter(
    name="wayfinding.flat_variance_share_limit",
    default=0.03,
    unit="fraction",
    description="The share of the stack's noise variance that the master flat may add before the rule warns.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="WAY-D08",
)

# The share of variance the master flat should add after the extra flats are
# taken: one third of the limit, so the fix leaves a clear margin. Design
# estimate, register entry WAY-D08.
FLAT_VARIANCE_SHARE_TARGET = TunedParameter(
    name="wayfinding.flat_variance_share_target",
    default=0.01,
    unit="fraction",
    description=(
        "The share of variance the master flat should add after the extra flats are taken: one third of "
        "the limit, so the fix leaves a clear margin."
    ),
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="WAY-D08",
)

# The relative noise of a master flat above which the stacker blurs the flat.
# It equals astrometricslib's `MAXIMUM_FLAT_NOISE_FRACTION` (0.5%), derived
# in STK-05: a flat at 0.5% adds under 3% to the variance of a typical stack.
MASTER_FLAT_NOISE_FRACTION_LIMIT = TunedParameter(
    name="wayfinding.master_flat_noise_fraction_limit",
    default=0.005,
    unit="fraction",
    description="The relative noise of a master flat above which the stacker blurs the flat.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="WAY-D08",
)

# The share of pixel values the stacker may throw out before the rule warns.
# It equals astrometricslib's `DEFAULT_REJECTED_FRACTION_FLAG_THRESHOLD`
# (15%), set in STK-24: three real sessions never passed about 10%, so 15% has
# headroom. Partly measured: no session with a truly high share was available.
# A test compares this copy with the library's value.
REJECTED_PIXEL_FRACTION_LIMIT = TunedParameter(
    name="wayfinding.rejected_pixel_fraction_limit",
    default=0.15,
    unit="fraction",
    description="The share of pixel values the stacker may throw out before the rule warns.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-24",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 81", "NGC 2403"),
)

# The most a stack's star width may exceed the width its input frames predict
# (stack width divided by predicted width) before the rule warns. It equals
# astrometricslib's `DEFAULT_FWHM_DEGRADATION_RATIO` (1.2), set in STK-25:
# fifteen normal stacks measured 0.76 to 1.13 against the weighted prediction
# (2026-11-21). Partly measured: no real failed alignment was available. A
# test compares this copy with the library's value.
STACK_SHARPNESS_RATIO_LIMIT = TunedParameter(
    name="wayfinding.stack_sharpness_ratio_limit",
    default=1.2,
    unit="ratio",
    description=(
        "The most a stack's star width may exceed the width its input frames predict (stack width "
        "divided by predicted width) before the rule warns."
    ),
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-25",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 52", "M 31", "NGC 7331", "M 57", "M 101", "M 42"),
)


def build_limit(
    value: float,
    unit: str,
    tier: LimitTier,
    derivation: str,
    register_entry: str,
    sample_count: int | None = None,
) -> QualityLimit:
    """Build a limit that cites its register entry.

    This is the one helper every rule table uses to make a limit, so each
    limit carries the same fields in the same way.

    Parameters
    ----------
    value : `float`
        The limit.
    unit : `str`
        Its unit.
    tier : `LimitTier`
        How well the value is known.
    derivation : `str`
        How the value was found, in plain words.
    register_entry : `str`
        The register entry or design-estimate row that lists it, such as
        ``"WAY-D05"`` or ``"SPE-16"``.
    sample_count : `int`, optional
        The number of samples behind it (``None`` for a reasoned choice).

    Returns
    -------
    limit : `QualityLimit`
        The limit.
    """
    return QualityLimit(
        value=value,
        unit=unit,
        tier=tier,
        derivation=derivation,
        sample_count=sample_count,
        register_entry=register_entry,
    )


def _design_limit(
    value: float, unit: str, derivation: str, register_entry: str, sample_count: int | None = None
) -> QualityLimit:
    """Build a design-estimate limit.

    Parameters
    ----------
    value : `float`
        The limit.
    unit : `str`
        Its unit.
    derivation : `str`
        How the value was found, in plain words.
    register_entry : `str`
        The design-estimate row that lists it, such as ``"WAY-D05"``.
    sample_count : `int`, optional
        The number of samples behind it (``None`` for a reasoned choice).

    Returns
    -------
    limit : `QualityLimit`
        A limit of tier ``design_estimate``.
    """
    return build_limit(value, unit, LimitTier.DESIGN_ESTIMATE, derivation, register_entry, sample_count)


class DeferredRule(BaseModel):
    """An item of the decision catalog that has no rule yet.

    Parameters
    ----------
    name : `str`
        A short stable name, such as ``"polar_alignment"``.
    catalog_item : `str`
        The item's name in the decision catalog (issue #93).
    reason : `str`
        Why there is no rule yet, in plain words.
    unblocked_by : `str`
        What has to exist before the rule can be written.
    """

    model_config = ConfigDict(frozen=True)

    name: str
    catalog_item: str
    reason: str
    unblocked_by: str


RESULT_QUALITY_RULES: tuple[QualityRule, ...] = (
    QualityRule(
        name="overexposed_setting",
        statement_kind=StatementKind.WARNING,
        action_class=ActionClass.CAPTURE_SETTINGS,
        severity=Severity.WARNING,
        requires=[MetricRequirement(name=PEAK_FRACTION_METRIC, definition_version=1)],
        limits=[
            QualityLimit(
                value=resolve_parameter(CLIPPING_PEAK_FRACTION).value,
                unit="fraction",
                tier=LimitTier.GEOMETRY,
                derivation=(
                    "A peak at the ceiling is clipped: 1 is the room between the sky and the "
                    "camera's ceiling, by definition."
                ),
            ),
            _design_limit(
                resolve_parameter(TARGET_PEAK_FRACTION).value,
                "fraction",
                (
                    "The value astrometricslib used for its recommended exposure before issue 94: "
                    "bright enough for a good signal, with a margin of 20% for seeing and sky changes."
                ),
                "WAY-D05",
            ),
        ],
        register_entry="WAY-D05",
        confidence=Confidence.DESIGN_ESTIMATE,
        wording=(
            "{exposure_text} frames clip the brightest star: its peak is {peak_fraction:.1f} times the "
            "room below the ceiling. {advice_text}"
        ),
        plain_wording=(
            "In {exposure_phrase}, the brightest star is roughly {peak_fraction:.1f} times brighter "
            "than the camera can record, so it is likely washed out. {advice_text}"
        ),
        purpose="Clipped stars lose their brightness, so photometry and star colors from them are wrong.",
    ),
    QualityRule(
        name="underexposed_setting",
        statement_kind=StatementKind.RECOMMENDATION,
        action_class=ActionClass.CAPTURE_SETTINGS,
        requires=[
            MetricRequirement(name=SKY_NOISE_METRIC, definition_version=3),
            MetricRequirement(name=READ_NOISE_METRIC, definition_version=2),
        ],
        limits=[
            _design_limit(
                resolve_parameter(MINIMUM_SKY_TO_READ_NOISE_RATIO).value,
                "",
                (
                    "At a sky noise of 3 times the read noise, the read noise adds 1/9 to the "
                    "variance, so the noise is 5.4% above the sky noise alone."
                ),
                "WAY-D06",
            )
        ],
        register_entry="WAY-D06",
        confidence=Confidence.DESIGN_ESTIMATE,
        wording=(
            "{exposure_text} frames are limited by read noise: the sky noise is {ratio:.1f} times the "
            "read noise. {advice_text}"
        ),
        plain_wording=(
            "In {exposure_phrase}, the sky glow is only {ratio:.1f} times stronger than the camera's "
            "own noise, "
            "so longer frames are expected to help. {advice_text}"
        ),
        purpose=(
            "Short frames spend part of their noise on the camera instead of the sky, so more of "
            "them are needed."
        ),
    ),
    QualityRule(
        name="offset_too_low",
        statement_kind=StatementKind.WARNING,
        action_class=ActionClass.CAPTURE_SETTINGS,
        severity=Severity.WARNING,
        requires=[MetricRequirement(name=RAW_FRAME_CLIPPING_METRIC, definition_version=1)],
        limits=[],
        register_entry="STK-22",
        status=EvidenceStatus.PARTLY_MEASURED,
        measured_on=("Vega",),
        confidence=Confidence.PARTLY_MEASURED,
        wording=(
            "Raise the offset: {zero_percent:.0f}% of the pixels read exactly zero in the worst frame group."
        ),
        plain_wording=(
            "About {zero_percent:.0f}% of the pixels in the darkest frames read exactly zero, which "
            "hides faint "
            "detail. "
            "Raise the camera's offset setting."
        ),
        purpose="Pixels clipped at zero read the faint sky too high and make the measured noise too low.",
    ),
    QualityRule(
        name="trailed_stars",
        statement_kind=StatementKind.WARNING,
        action_class=ActionClass.SESSION_PROCEDURE,
        severity=Severity.ADVICE,
        requires=[MetricRequirement(name=ELONGATION_METRIC, definition_version=1)],
        limits=[
            _design_limit(
                resolve_parameter(STRETCHED_STAR_WARNING_ELONGATION).value,
                "",
                "A star whose long axis is 20% longer than its short axis is plainly oval to the eye.",
                "WAY-D07",
            )
        ],
        register_entry="WAY-D07",
        confidence=Confidence.DESIGN_ESTIMATE,
        wording=(
            "Stars are {elongation:.2f} times longer than they are wide ({exposure_text} frames). "
            "Check the guiding."
        ),
        plain_wording=(
            "Stars look stretched, roughly {elongation:.2f} times longer than wide in {exposure_phrase}. "
            "Check the guiding and tracking."
        ),
        purpose="Stretched stars lose sharpness and depth, and the cause is usually guiding or tracking.",
    ),
    QualityRule(
        name="flat_noise_limits_stack",
        statement_kind=StatementKind.WARNING,
        action_class=ActionClass.CALIBRATION,
        severity=Severity.ADVICE,
        requires=[
            MetricRequirement(name=FLAT_NOISE_IN_APERTURE_METRIC, definition_version=1),
            MetricRequirement(name=EMPTY_APERTURE_NOISE_METRIC, definition_version=3),
            MetricRequirement(name=FLAT_FRAME_COUNT_METRIC, definition_version=1),
        ],
        limits=[
            _design_limit(
                resolve_parameter(FLAT_VARIANCE_SHARE_LIMIT).value,
                "fraction",
                "STK-05: a flat that adds under 3% to the stack's noise variance leaves no visible pattern.",
                "WAY-D08",
            ),
            _design_limit(
                resolve_parameter(FLAT_VARIANCE_SHARE_TARGET).value,
                "fraction",
                "One third of the limit, so the fix leaves a clear margin.",
                "WAY-D08",
            ),
        ],
        register_entry="WAY-D08",
        confidence=Confidence.DESIGN_ESTIMATE,
        wording=(
            "The master flat adds {noise_percent:.0f}% to the stack's noise ({variance_percent:.1f}% of its "
            "variance). {advice_text}"
        ),
        plain_wording=(
            "Your flat calibration frame adds roughly {noise_percent:.0f}% as much noise as the "
            "combined picture "
            "already has. "
            "{advice_text}"
        ),
        produces="checklist_item",
        purpose=(
            "A noisy master flat puts its noise into every frame as a fixed pattern that stacking "
            "cannot average out."
        ),
    ),
    QualityRule(
        name="master_flat_noisy",
        statement_kind=StatementKind.RECOMMENDATION,
        action_class=ActionClass.CALIBRATION,
        requires=[
            MetricRequirement(name=FLAT_NOISE_FRACTION_METRIC, definition_version=1),
            MetricRequirement(name=FLAT_FRAME_COUNT_METRIC, definition_version=1),
        ],
        limits=[
            QualityLimit(
                value=resolve_parameter(MASTER_FLAT_NOISE_FRACTION_LIMIT).value,
                unit="fraction",
                tier=LimitTier.VALIDATED_DATASET,
                derivation=(
                    "STK-05: a master flat at 0.5% relative noise adds under 3% to the variance of a "
                    "typical stack."
                ),
                register_entry="STK-05",
                status=EvidenceStatus.PARTLY_MEASURED,
                measured_on=("M 101", "40 Nikon D5300 flats, Apertura 75Q"),
            )
        ],
        register_entry="STK-05",
        status=EvidenceStatus.PARTLY_MEASURED,
        measured_on=("M 101", "40 Nikon D5300 flats, Apertura 75Q"),
        confidence=Confidence.PARTLY_MEASURED,
        wording=(
            "The master flat's noise is {noise_percent:.2f}%, above the {limit_percent:.1f}% limit. "
            "{advice_text}"
        ),
        plain_wording=(
            "Your combined flat frame is noisier than the limit allows: {noise_percent:.2f}% against "
            "a limit of "
            "{limit_percent:.1f}%. "
            "{advice_text}"
        ),
        produces="checklist_item",
        purpose=(
            "The stacker blurs a flat that is noisier than the limit, which loses dust and vignetting detail."
        ),
    ),
    QualityRule(
        name="stack_rejected_fraction_high",
        statement_kind=StatementKind.WARNING,
        action_class=ActionClass.DATA_SELECTION,
        severity=Severity.ADVICE,
        requires=[MetricRequirement(name=REJECTED_PIXEL_FRACTION_METRIC, definition_version=1)],
        limits=[
            QualityLimit(
                value=resolve_parameter(REJECTED_PIXEL_FRACTION_LIMIT).value,
                unit="fraction",
                tier=LimitTier.VALIDATED_DATASET,
                derivation=(
                    "STK-24: three real sessions never passed about 10% of pixel values rejected, so 15% "
                    "does not fire on a normal stack. No session with a truly high share was available."
                ),
                sample_count=3,
                register_entry="STK-24",
                status=EvidenceStatus.PARTLY_MEASURED,
                measured_on=("M 81", "NGC 2403"),
            )
        ],
        register_entry="STK-24",
        status=EvidenceStatus.PARTLY_MEASURED,
        measured_on=("M 81", "NGC 2403"),
        confidence=Confidence.PARTLY_MEASURED,
        wording=(
            "The stacker rejected {rejected_percent:.1f}% of the pixel values, at or above the "
            "{limit_percent:.0f}% limit."
        ),
        plain_wording=(
            "About {rejected_percent:.1f}% of the pixel values were thrown out while stacking, which is at "
            "or above the expected {limit_percent:.0f}%. "
            "The frames disagree, often from clouds or poor alignment, so look through them."
        ),
        purpose=(
            "A high rejected share means the frames disagree, often from cloud or poor alignment. It is a "
            "weaker signal of trouble than star width."
        ),
    ),
    QualityRule(
        name="stack_sharpness_poor",
        statement_kind=StatementKind.WARNING,
        action_class=ActionClass.DATA_SELECTION,
        severity=Severity.WARNING,
        requires=[
            MetricRequirement(name=STACKED_STAR_WIDTH_METRIC, definition_version=1),
            MetricRequirement(name=EXPECTED_STACK_STAR_WIDTH_METRIC, definition_version=2),
        ],
        limits=[
            QualityLimit(
                value=resolve_parameter(STACK_SHARPNESS_RATIO_LIMIT).value,
                unit="ratio",
                tier=LimitTier.VALIDATED_DATASET,
                derivation=(
                    "STK-25: fifteen normal stacks measured 0.76 to 1.13 times the width their input "
                    "frames predict, so 1.2 does not fire on them. Whether 1.2 catches a real failed "
                    "alignment is untested."
                ),
                sample_count=15,
                register_entry="STK-25",
                status=EvidenceStatus.PARTLY_MEASURED,
                measured_on=("M 52", "M 31", "NGC 7331", "M 57", "M 101", "M 42"),
            )
        ],
        register_entry="STK-25",
        status=EvidenceStatus.PARTLY_MEASURED,
        measured_on=("M 52", "M 31", "NGC 7331", "M 57", "M 101", "M 42"),
        confidence=Confidence.PARTLY_MEASURED,
        wording=(
            "The stack's stars are {ratio:.2f} times as wide as its input frames predict "
            "({stacked_width:.2f} px against {expected_width:.2f} px), above the {limit:.1f} limit."
        ),
        plain_wording=(
            "The stars in the stack are {ratio:.2f} times as wide as the single frames predict, above the "
            "expected {limit:.1f}. "
            "The frames may not line up, so look through them."
        ),
        purpose=("A stack wider than its input frames predict has been blurred, usually by poor alignment."),
    ),
    QualityRule(
        name="frames_lost",
        statement_kind=StatementKind.WARNING,
        action_class=ActionClass.DATA_SELECTION,
        severity=Severity.ADVICE,
        # The stacker's set-aside check moves a frame out of the stack when
        # its stars are few or its sky uneven (cloud), its stars smeared
        # (trailing, judged on the stored star elongation) or its pointing
        # far from the session's field. The report cites
        # the stored set-aside rows of each set-aside frame as the evidence
        # of its statement.
        requires=[
            MetricRequirement(name=ELONGATION_METRIC, definition_version=1),
            MetricRequirement(name=SET_ASIDE_SKY_MEDIAN_METRIC, definition_version=1),
            MetricRequirement(name=DETECTED_REGION_COUNT_METRIC, definition_version=1),
        ],
        limits=[],
        register_entry="WAY-D60",
        confidence=Confidence.DESIGN_ESTIMATE,
        wording="{lost_count} of {frame_count} frames were set aside ({reason_text}).",
        plain_wording=(
            "{lost_count} of your {frame_count} frames were left out of the final picture ({reason_text}). "
            "Clearer skies or better guiding are expected to save more of them."
        ),
        purpose="Frames set aside for cloud or trailing are time that did not reach the stack.",
        computed_by="report_rules",
    ),
    QualityRule(
        name="more_frames",
        statement_kind=StatementKind.RECOMMENDATION,
        action_class=ActionClass.CAPTURE_SETTINGS,
        requires=[
            MetricRequirement(name=EMPTY_APERTURE_NOISE_METRIC, definition_version=3),
            MetricRequirement(name=EFFECTIVE_TIME_METRIC, definition_version=1),
            MetricRequirement(name=SKY_RATE_METRIC, definition_version=3),
            MetricRequirement(name=READ_NOISE_METRIC, definition_version=2),
        ],
        limits=[],
        register_entry="WAY-D61",
        confidence=Confidence.DESIGN_ESTIMATE,
        wording=(
            "Recommended additional frames: {frame_count} at {exposure_text} (about {wall_clock_text}), "
            "which cuts the noise by about {noise_percent:.0f}%."
        ),
        plain_wording=(
            "Recommended additional frames: {frame_count}, using {exposure_phrase}, for roughly "
            "{noise_percent:.0f}% less noise in about {wall_clock_text}."
        ),
        produces="package_row",
        purpose=(
            "Noise falls as the square root of the effective time, so the next step shows how much "
            "more data is worth."
        ),
        computed_by="report_rules",
    ),
    QualityRule(
        name="more_frames_will_not_help",
        statement_kind=StatementKind.WARNING,
        action_class=ActionClass.CAPTURE_SETTINGS,
        severity=Severity.ADVICE,
        requires=[
            MetricRequirement(name=EMPTY_APERTURE_NOISE_METRIC, definition_version=3),
            MetricRequirement(name=EFFECTIVE_TIME_METRIC, definition_version=1),
        ],
        limits=[],
        register_entry="WAY-D62",
        confidence=Confidence.DESIGN_ESTIMATE,
        wording="Noise stopped falling after about {effective_time_text}. {advice_text}",
        plain_wording=(
            "More frames probably will not help: the noise stopped falling after about "
            "{effective_time_text}. "
            "{plain_advice_text}"
        ),
        purpose=(
            "Fixed-pattern noise means more frames do not help until the cause (flats, dither, a fixed "
            "pattern) is fixed."
        ),
        computed_by="report_rules",
    ),
    QualityRule(
        name="calibration_gap",
        statement_kind=StatementKind.RECOMMENDATION,
        action_class=ActionClass.CALIBRATION,
        requires=[],
        limits=[],
        register_entry="WAY-D63",
        confidence=Confidence.DESIGN_ESTIMATE,
        wording="Take {frame_type_text} at {setting_text}: none in the library matches.",
        plain_wording=(
            "No {frame_type_text} in your library match these frames, so the calibration may be off. "
            "Take new ones at {setting_text}."
        ),
        produces="checklist_item",
        purpose=(
            "A calibration frame taken at other settings does not remove the fixed pattern of the "
            "light frames."
        ),
        computed_by="report_rules",
    ),
    QualityRule(
        name="retake_bad_calibration_set",
        statement_kind=StatementKind.RECOMMENDATION,
        action_class=ActionClass.CALIBRATION,
        requires=[
            MetricRequirement(name=metric, definition_version=1, optional=True)
            for metric in (
                DARK_ZERO_PIXEL_GATE_METRIC,
                BIAS_ZERO_PIXEL_GATE_METRIC,
                DARK_LIGHT_LEAK_GATE_METRIC,
                DARK_LEVEL_GATE_METRIC,
                BIAS_LEVEL_GATE_METRIC,
                DARK_NOISE_GATE_METRIC,
                BIAS_NOISE_GATE_METRIC,
                CALIBRATION_FRAME_COUNT_GATE_METRIC,
            )
        ],
        limits=[],
        register_entry="WAY-D95",
        confidence=Confidence.DESIGN_ESTIMATE,
        wording="Retake the bad calibration set: {condition_text}. {advice_text}",
        plain_wording=(
            "A set of dark or bias frames is likely not good enough to calibrate these pictures: "
            "{plain_condition_text}. {plain_advice_text}"
        ),
        produces="checklist_item",
        purpose=(
            "A master dark or bias that is cut off at zero, struck by light, at the wrong level or built "
            "from too few frames puts its fault into every light frame, and more light frames cannot "
            "remove it."
        ),
        computed_by=None,
    ),
    QualityRule(
        name="retake_flats",
        statement_kind=StatementKind.RECOMMENDATION,
        action_class=ActionClass.CALIBRATION,
        requires=[MetricRequirement(name=ODD_EVEN_APERTURE_RECORD_COUNT_METRIC, definition_version=1)],
        limits=[],
        register_entry="WAY-D32",
        confidence=Confidence.DESIGN_ESTIMATE,
        wording=(
            "Retake flats: the stack's fixed-pattern noise changes with the distance from the image center "
            "({statistic}; {sigmas:.1f} standard errors), as a flat-field or vignetting residual does."
        ),
        plain_wording=(
            "Take new flat frames. The extra noise in the combined picture follows the distance from the "
            "center, which is what a flat that no longer matches the optics looks like."
        ),
        produces="checklist_item",
        purpose=(
            "A trend of the fixed pattern with the distance from the center points to a flat-field residual, "
            "which new flats can remove and more light frames cannot."
        ),
        computed_by="report_rules",
    ),
    QualityRule(
        name="focus_drift",
        statement_kind=StatementKind.RECOMMENDATION,
        action_class=ActionClass.SESSION_PROCEDURE,
        requires=[
            MetricRequirement(name=STAR_WIDTH_PIXELS_METRIC, definition_version=1),
            MetricRequirement(name=FOCUSER_TEMPERATURE_METRIC, definition_version=1),
        ],
        limits=[],
        register_entry="WAY-D09",
        confidence=Confidence.DESIGN_ESTIMATE,
        wording=(
            "Stars widen by {slope:.2f} px per degree C. To keep the width within {allowed_percent:.0f}% of "
            "best focus, refocus every {interval:.1f} degrees C (give or take {tolerance:.1f})."
        ),
        plain_wording=(
            "Stars get wider as the temperature changes, so refocus roughly every "
            "{interval:.1f} "
            "degrees C "
            "(give or take {tolerance:.1f})."
        ),
        purpose=(
            "Focus moves with temperature, so a refocus interval keeps the stars sharp through the night."
        ),
        computed_by="focus_drift",
    ),
    QualityRule(
        name="sky_cost",
        statement_kind=StatementKind.RECOMMENDATION,
        action_class=ActionClass.SCHEDULING,
        requires=[MetricRequirement(name=SKY_RATE_METRIC, definition_version=3)],
        limits=[],
        register_entry="WAY-D64",
        confidence=Confidence.DESIGN_ESTIMATE,
        wording=(
            "Frames with a bright sky ({condition_text}) lost about {loss_percent:.0f}% "
            "(model-derived). {advice_text}"
        ),
        plain_wording=(
            "Frames taken under a bright sky ({condition_text}) lost roughly {loss_percent:.0f}% of "
            "their value, "
            "estimated from a model. "
            "{advice_text}"
        ),
        purpose=(
            "A bright sky (Moon, twilight, light pollution) raises the noise, so the sky's cost "
            "says which nights to avoid."
        ),
        computed_by="report_rules",
    ),
    QualityRule(
        name="altitude_cost",
        statement_kind=StatementKind.RECOMMENDATION,
        action_class=ActionClass.SCHEDULING,
        requires=[
            MetricRequirement(name=STAR_WIDTH_EFFECTIVE_ARCSEC_METRIC, definition_version=1),
            MetricRequirement(name=SKY_RATE_METRIC, definition_version=3),
        ],
        limits=[],
        register_entry="WAY-D65",
        confidence=Confidence.DESIGN_ESTIMATE,
        wording=(
            "Frames below {altitude_deg:.0f} degrees lost {loss_percent:.0f}%. Image above "
            "{advice_altitude_degrees:.0f} degrees."
        ),
        plain_wording=(
            "Frames taken below {altitude_deg:.0f} degrees above the horizon lost roughly "
            "{loss_percent:.0f}%"
            " of their value. "
            "Image above {advice_altitude_degrees:.0f} degrees when you can."
        ),
        purpose="Low targets are seen through more air, which widens stars and brightens the sky.",
        computed_by="report_rules",
    ),
    QualityRule(
        name="sharpness_tradeoff",
        statement_kind=StatementKind.RECOMMENDATION,
        action_class=ActionClass.DATA_SELECTION,
        requires=[MetricRequirement(name=STAR_WIDTH_MOFFAT_ARCSEC_METRIC, definition_version=1)],
        limits=[],
        register_entry="WAY-D66",
        confidence=Confidence.DESIGN_ESTIMATE,
        wording=(
            "Keeping the sharpest {keep_percent:.0f}% of frames sharpens stars by {sharper_percent:.0f}% "
            "and raises the noise by {noisier_percent:.0f}%."
        ),
        plain_wording=(
            "Using only your sharpest {keep_percent:.0f}% of frames makes stars about {sharper_percent:.0f}% "
            "sharper "
            "but the picture roughly {noisier_percent:.0f}% noisier (a forecast). You choose which "
            "matters more."
        ),
        purpose=(
            "Stacking only the sharpest frames trades noise for sharper stars, so the user can choose "
            "which matters more for the target."
        ),
        computed_by="report_rules",
    ),
    QualityRule(
        name="seeing_limits_resolution",
        statement_kind=StatementKind.CONSTRAINT,
        requires=[MetricRequirement(name=STAR_WIDTH_EFFECTIVE_ARCSEC_METRIC, definition_version=1)],
        limits=[],
        register_entry="WAY-D68",
        confidence=Confidence.DESIGN_ESTIMATE,
        wording="Seeing limits the detail on this target; more time adds depth, not detail.",
        plain_wording=(
            "The air limits how much detail you can get on this target. "
            "More time is expected to add depth, not sharper detail."
        ),
        purpose=(
            "When the star width is already at the seeing limit, only better nights (not more "
            "frames) add detail. No advice follows."
        ),
        computed_by="report_rules",
    ),
    QualityRule(
        name="guiding_limits_exposure",
        statement_kind=StatementKind.RECOMMENDATION,
        action_class=ActionClass.CAPTURE_SETTINGS,
        requires=[MetricRequirement(name=STAR_WIDTH_EFFECTIVE_ARCSEC_METRIC, definition_version=1)],
        limits=[],
        register_entry="WAY-D79",
        confidence=Confidence.DESIGN_ESTIMATE,
        wording=("At {used_text} only {used_percent:.0f}% of frames stay sharp{supported_clause}."),
        plain_wording=(
            "With {used_text} frames, only about {used_percent:.0f}% stay sharp, so the guiding is likely "
            "drifting.{supported_sentence}"
        ),
        purpose=(
            "A longer exposure gives the guiding more time to wander. The share of frames whose guide "
            "error keeps the stars within the width budget falls with the exposure; the rule names the "
            "longest exposure that keeps enough of them sharp (user decision 2026-10-24, issue #95)."
        ),
        computed_by="report_rules",
    ),
    QualityRule(
        name="efficiency_reference_missing",
        statement_kind=StatementKind.INSUFFICIENT_DATA,
        action_class=None,
        requires=[],
        limits=[],
        register_entry="WAY-D81",
        confidence=Confidence.DESIGN_ESTIMATE,
        wording="The efficiency of this capture setting cannot be judged: no reference exists for it.",
        plain_wording=(
            "How well this setting performed cannot be judged yet, because there is nothing fair to "
            "compare it with."
            " "
            "The reason says what is missing."
        ),
        purpose=(
            "The efficiency rules (sky cost, frames lost in time, the loss account) compare a setting with "
            "a reference. When no reference can be made for a setting, this rule says so and gives the "
            "reason, instead of showing a number that rests on nothing."
        ),
        computed_by="report_rules",
    ),
)

DEFERRED_RULES: tuple[DeferredRule, ...] = (
    DeferredRule(
        name="best_window",
        catalog_item="Best window",
        reason=(
            "The best nights need a model that combines each night's visibility of the target, the Moon "
            "and the sky history. That nights-by-visibility model is not built. Tonight's ranking "
            "(get_tonight_advice) covers tonight only."
        ),
        unblocked_by=(
            "A nights, visibility and Moon model that scores the coming nights, with a register entry."
        ),
    ),
    DeferredRule(
        name="polar_alignment",
        catalog_item="Polar alignment",
        reason=(
            "Its input, the field rotation of each frame (stacking.frame_registration_rotation_deg), is an "
            "exploratory metric (STK-43), and an exploratory metric never drives a rule (issue #95). "
            "The polar error is shown to the user as an observing value, labeled exploratory."
        ),
        unblocked_by="Promoting the field rotation metric after the review of STK-43.",
    ),
    DeferredRule(
        name="transparency",
        catalog_item="Transparency (sky clarity)",
        reason=(
            "A transparency rule needs a photometric zero point that is not exploratory. The catalog zero "
            "points (photometry.catalog_zero_point_*) are exploratory (PHO-15), and no night is known to be "
            "photometric (issue #95)."
        ),
        unblocked_by="Promoting a zero point metric after the review of PHO-15.",
    ),
    DeferredRule(
        name="period_alias",
        catalog_item="Period alias",
        reason=(
            "The window-alias metrics (photometry.window_alias_*, PHO-18) exist, but no model says which "
            "extra nights remove an alias, so a rule could not name the nights to add."
        ),
        unblocked_by="A model of how added nights change the window function, with a register entry.",
    ),
    DeferredRule(
        name="asteroid_linking",
        catalog_item="Asteroid linking",
        reason="No metric of the arc length or the rate of motion of a candidate is registered.",
        unblocked_by="Registering the arc length and the motion rate in the asteroid detection pipeline.",
    ),
    DeferredRule(
        name="spectrum_snr",
        catalog_item="Spectrum SNR",
        reason=(
            "The class gap against the signal-to-noise ratio has not been calibrated, "
            "so the rule could not say how many more spectra reach a subtype."
        ),
        unblocked_by="Degrading high-SNR spectra with added noise to measure the class gap against SNR.",
    ),
    DeferredRule(
        name="photometry_precision",
        catalog_item="Photometry precision (natural goal)",
        reason=(
            "The natural finish line of photometry is a precision fine enough to detect the target's known "
            "variation. The amplitude is stored (photometry.target_catalog_amplitude_mag) and so is the "
            "detectable amplitude of a run, but no calibration turns the gap into a number of frames."
        ),
        unblocked_by="Calibrating the detectable amplitude against frame count on real photometry runs.",
    ),
    DeferredRule(
        name="tilt",
        catalog_item="Tilt",
        reason=(
            "Its inputs, the star widths at the center and the four corners (frame.star_width_center_px "
            "and the corner metrics), are exploratory metrics (AST-18), and an exploratory metric never "
            "drives a rule (issue #95)."
        ),
        unblocked_by="Promoting the corner widths after the review of AST-18.",
    ),
)


def rule_by_name(name: str) -> QualityRule:
    """Find a rule of the table by its name.

    Parameters
    ----------
    name : `str`
        The rule's name.

    Returns
    -------
    rule : `QualityRule`
        The rule with that name.

    Raises
    ------
    KeyError
        If the table has no rule of that name.
    """
    for rule in RESULT_QUALITY_RULES:
        if rule.name == name:
            return rule
    raise KeyError(f"No quality rule is named {name!r}.")
