"""The frame metrics the library already measures, for the registry.

Each `MetricSpec` here describes one per-frame measurement that existing code
computes today. The name says which estimator it is, so a number from another
estimator never shares a name with it. Nothing here measures anything: the
`computed_by` field points at the function that does.

The registry (`metric_registry.py`) collects these with the metrics that each
pipeline declares in its own ``metrics.py``.

Dark and bias frames get their own list, `CALIBRATION_FRAME_METRICS`, so they
never get the star-width rows of a light frame. Two metrics are shared with the
light frames because the meaning is the same: `FRAME_BACKGROUND_LEVEL` and
`FRAME_SATURATED_PIXEL_FRACTION` (see `CALIBRATION_FRAME_METRIC_NAMES`).
"""

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.quality.limit import LimitTier, QualityLimit
from astrometricslib.models.quality.measurement import SubjectLevel
from astrometricslib.models.quality.metric_spec import (
    Checkpoint,
    Direction,
    MetricPurpose,
    MetricSpec,
    UncertaintyKind,
)
from astrometricslib.pipelines.shared.quality.saturation import (
    SATURATED_BLOB_MINIMUM_PIXELS,
    SATURATED_FRAME_FRACTION,
)

FRAME_BACKGROUND_LEVEL = "frame.background_level_adu"
FRAME_SATURATED_PIXEL_FRACTION = "frame.saturated_pixel_fraction"
FRAME_SENSOR_TEMPERATURE = "frame.sensor_temperature_degc"
FRAME_STAR_WIDTH_MOFFAT_PX = "frame.star_width_moffat_px"
FRAME_STAR_WIDTH_MOFFAT_ARCSEC = "frame.star_width_moffat_arcsec"
FRAME_STAR_ELONGATION = "frame.star_elongation"
FRAME_SKY_RATE_E_PER_S_PER_PX = "frame.sky_rate_e_per_s_per_px"
FRAME_SATURATED_STAR_FRACTION = "frame.saturated_star_fraction"
# The metrics that only dark and bias frames get (`CALIBRATION_FRAME_METRICS`).
FRAME_CLIPPED_MEAN_LEVEL = "frame.clipped_mean_level_adu"
FRAME_ZERO_PIXEL_FRACTION = "frame.zero_pixel_fraction"
FRAME_BLOCK_RANGE = "frame.block_range_adu"
FRAME_NEIGHBOR_NOISE = "frame.neighbor_noise_adu"
FRAME_PIXEL_CHECKSUM = "frame.pixel_checksum"
FRAME_VALUE_STEP = "frame.value_step_adu"
# The metrics that only dark frames get, measured against the dark's own set
# (`DARK_DEFECT_METRICS`).
FRAME_DARK_HIT_COUNT = "frame.dark_hit_count"
FRAME_DARK_LONGEST_STREAK = "frame.dark_longest_streak_px"
FRAME_DARK_EDGE_STREAK = "frame.dark_edge_to_edge_streak"
FRAME_DARK_OUTLIER_COUNT = "frame.dark_outlier_pixel_count"

_FRAME_ONLY = (SubjectLevel.FRAME,)

# The band text of the metrics that are measured on each color plane of a frame
# stored as planes, and on a single plane otherwise.
_PER_PLANE_BAND = (
    "The frame's own filter. A frame stored as color planes is measured plane by plane, with the plane "
    "named on the subject. A raw color mosaic is measured as it is, with its color pixels mixed."
)

# How the star metrics choose their stars, shared by the star declarations so
# they cannot drift apart.
_STAR_SAMPLE = (
    "The 400 brightest unsaturated stars of Siril's star list of the frame (`findstar` with relaxed "
    "checks and a roundness down to 0.15, at most 1000 stars, so trailed stars stay in the list). A "
    "raw color mosaic is given to Siril as it is. At least 5 stars are needed. The reason of each row "
    "gives the counts."
)

# The band text of the star metrics.
_WHOLE_FRAME_BAND = "The frame's own filter. A color frame gives one value for the whole frame."

FRAME_METRICS: tuple[MetricSpec, ...] = (
    MetricSpec(
        name=FRAME_BACKGROUND_LEVEL,
        definition_version=1,
        unit="adu",
        checkpoint=Checkpoint.FRAME,
        levels=_FRAME_ONLY,
        better=Direction.NONE,
        meaning="The brightness of the sky background in one frame.",
        decisions=("set-aside check", "background homogeneity"),
        # `raw_frame_check` measures its own plain-median sky level
        # (`sky_median_adu`). That is a different estimator and must never
        # be emitted under this name.
        estimator=(
            "Median of the pixels left after astropy's `sigma_clipped_stats` (3 sigma, "
            "the default maximum of 5 clipping passes), on the frame with its color planes "
            "collapsed to one."
        ),
        sample_definition="Every pixel of the frame.",
        band=(
            "The frame's own filter. A color image is first collapsed to the mean of its color planes; "
            "an undebayered one-shot-color mosaic is measured as it is, with its color pixels mixed."
        ),
        # The stacking check's own level (`FrameQuality.sky_level_adu`)
        # is a different estimator for a raw color mosaic: 2 x 2 super-pixels
        # (`background_measurement.measure_frame_background_level`).
        computed_by="pipelines.shared.quality.frame_measurement._clipped_median",
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method="No uncertainty is reported.",
        purpose=MetricPurpose.DECISION,
        purpose_reason=(
            "The stacking checks compare each frame's sky level with its session to find cloud and gradients."
        ),
        register_entry="STK-04",
    ),
    MetricSpec(
        name=FRAME_SATURATED_PIXEL_FRACTION,
        definition_version=1,
        unit="fraction",
        checkpoint=Checkpoint.FRAME,
        levels=_FRAME_ONLY,
        better=Direction.LOWER,
        meaning="The share of pixels at or above the camera's saturation level.",
        decisions=("raw frame clipping",),
        estimator=(
            "Count of pixels at or above the camera-profile saturation threshold, divided by the pixel count."
        ),
        sample_definition="Every pixel of the frame, after a color image is collapsed to one plane.",
        band=(
            "The frame's own filter. A color image is first collapsed to the mean of its color planes; "
            "an undebayered one-shot-color mosaic is measured as it is, with its color pixels mixed."
        ),
        computed_by="pipelines.shared.quality.background_measurement.measure_frame_saturated_pixel_fraction",
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method="No uncertainty is reported.",
        purpose=MetricPurpose.DECISION,
        purpose_reason=(
            "A frame with many saturated pixels has lost the brightness of those pixels, "
            "and the checks warn about it. No register entry yet backs the limit it is compared with."
        ),
        limits=(
            QualityLimit(
                value=float(resolve(SATURATED_BLOB_MINIMUM_PIXELS).value),
                unit="pixels",
                tier=LimitTier.DESIGN_ESTIMATE,
                derivation=(
                    "A star counts as saturated when at least this many connected pixels sit at the frame's "
                    "ceiling. A single pixel at the ceiling is usually a hot pixel; four (2 x 2) is the "
                    "smallest blob that is not one. Saturated stars in ASI533 and D5300 frames had cores of "
                    "9 to over 1700 pixels. A saturated-pixel count is this metric's fraction times the "
                    "sensor's pixel count (divided by the binning squared)."
                ),
            ),
            QualityLimit(
                value=resolve(SATURATED_FRAME_FRACTION).value,
                unit="fraction",
                tier=LimitTier.DESIGN_ESTIMATE,
                derivation=(
                    "An exposure length is called clipped when a star saturates in at least this share of "
                    "its frames. One clipped frame in three can be a cosmic ray or a satellite trail, not a "
                    "property of the exposure."
                ),
            ),
        ),
    ),
    MetricSpec(
        name=FRAME_SENSOR_TEMPERATURE,
        definition_version=1,
        unit="degC",
        checkpoint=Checkpoint.FRAME,
        levels=_FRAME_ONLY,
        better=Direction.NONE,
        meaning="The camera sensor temperature recorded when the frame was taken.",
        decisions=(),
        estimator="Read from the FITS header card CCD-TEMP; not computed from pixels.",
        sample_definition="One header value per frame.",
        band="not applicable",
        computed_by="pipelines.shared.frame_scanning.create_frame_record_from_fits",
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method="The camera's reading is taken as given.",
        purpose=MetricPurpose.CONTEXT,
        purpose_reason=(
            "Dark current depends on sensor temperature, so it helps explain noise "
            "differences between frames."
        ),
    ),
    MetricSpec(
        name=FRAME_STAR_WIDTH_MOFFAT_PX,
        definition_version=2,
        unit="px",
        checkpoint=Checkpoint.FRAME,
        levels=_FRAME_ONLY,
        better=Direction.LOWER,
        meaning=(
            "The width (FWHM) of the frame's stars, from Siril. A trailed or out-of-focus frame reads wide."
        ),
        decisions=("focus", "guiding"),
        estimator=(
            "Median over the stars of each star's full width at half maximum, the geometric mean of the "
            "long and the short axis of the Gaussian that Siril fits to it. The median, not the average "
            "Siril stores when it lines frames up: a few blobs of a nebula pull that average far off. "
            "Version 1 was the library's own Moffat fit, which reads 5 to 14 percent narrower and has "
            "the pixel's blur taken out. The name is kept from it."
        ),
        sample_definition=_STAR_SAMPLE,
        band=_WHOLE_FRAME_BAND,
        computed_by="pipelines.shared.quality.star_shapes.summarize_star_list",
        uncertainty_kind=UncertaintyKind.STATISTICAL_1_SIGMA,
        uncertainty_method=(
            "Standard deviation of the median over 1000 bootstrap resamples of the stars (fixed seed). "
            "It covers the star-to-star scatter, not a bias of Siril's Gaussian model."
        ),
        register_entry="AST-17",
        purpose=MetricPurpose.CONTEXT,
        purpose_reason=(
            "The width in pixels is stored beside the arcsecond value so a wrong pixel scale can be "
            "told from a change in the stars."
        ),
    ),
    MetricSpec(
        name=FRAME_STAR_WIDTH_MOFFAT_ARCSEC,
        definition_version=2,
        unit="arcsec",
        checkpoint=Checkpoint.FRAME,
        levels=_FRAME_ONLY,
        better=Direction.LOWER,
        meaning=(
            "The width (FWHM) of the frame's stars in arcseconds, from Siril. A trailed or out-of-focus "
            "frame reads wide."
        ),
        decisions=("focus", "guiding", "seeing"),
        estimator=(
            "The pixel width of `frame.star_width_moffat_px` times the frame's pixel scale "
            "(`FrameRecord.capture.pixel_scale_arcsec`, which comes from the header's SCALE card or the "
            "focal length and pixel size). The measurement's reason names the scale used."
        ),
        sample_definition=_STAR_SAMPLE,
        band=_WHOLE_FRAME_BAND,
        computed_by="pipelines.shared.quality.star_shapes.summarize_star_list",
        uncertainty_kind=UncertaintyKind.STATISTICAL_1_SIGMA,
        uncertainty_method=(
            "The bootstrap error of the pixel width times the pixel scale. The pixel scale is taken as exact."
        ),
        register_entry="AST-17",
        purpose=MetricPurpose.DECISION,
        purpose_reason=(
            "The efficiency model's seeing factor and the focus and guiding advice compare star widths "
            "between frames and nights, which needs a unit that does not depend on the pixel scale."
        ),
    ),
    MetricSpec(
        name=FRAME_SATURATED_STAR_FRACTION,
        definition_version=1,
        unit="fraction",
        checkpoint=Checkpoint.FRAME,
        levels=_FRAME_ONLY,
        better=Direction.LOWER,
        meaning=(
            "The share of the brightest stars with saturated pixels, whose brightness is lost. Siril lists "
            "at most 1000 stars, so in a rich field the share is higher than that of all its stars."
        ),
        decisions=("exposure length",),
        estimator="Stars of Siril's list that it marks as saturated, divided by the stars of the list.",
        sample_definition="The stars Siril lists, at most 1000, brightest first.",
        band=_WHOLE_FRAME_BAND,
        computed_by="pipelines.shared.quality.star_shapes.summarize_star_list",
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method="No uncertainty is reported.",
        register_entry="AST-17",
        purpose=MetricPurpose.DECISION,
        purpose_reason=(
            "A star with saturated pixels has lost its brightness and its shape, so a high share calls for "
            "a shorter exposure."
        ),
    ),
    MetricSpec(
        name=FRAME_STAR_ELONGATION,
        definition_version=2,
        unit="",
        checkpoint=Checkpoint.FRAME,
        levels=_FRAME_ONLY,
        better=Direction.LOWER,
        meaning=(
            "How stretched the stars are: the long axis divided by the short axis (1 is round). "
            "Noise pushes the value of a round star above 1, most for faint stars."
        ),
        decisions=("guiding", "tracking"),
        estimator=(
            "Median over the stars of the long axis divided by the short axis of the Gaussian that "
            "Siril fits to the star. Stars with two equal axes are left out: on some trailed frames "
            "Siril gives up on the shape and writes that. Version 1 came from the second moments of the "
            "library's own star fits and reads stretched stars as less stretched."
        ),
        sample_definition=_STAR_SAMPLE,
        band=_WHOLE_FRAME_BAND,
        computed_by="pipelines.shared.quality.star_shapes.summarize_star_list",
        uncertainty_kind=UncertaintyKind.STATISTICAL_1_SIGMA,
        uncertainty_method="Standard deviation of the median over 1000 bootstrap resamples of the stars.",
        register_entry="AST-17",
        purpose=MetricPurpose.DECISION,
        purpose_reason=(
            "Stars stretched by the mount, the guiding or the optics lose resolution and depth, and the "
            "guiding advice reads the stretch. The star width grows with it too; this metric is the one "
            "that shows the stretch itself."
        ),
    ),
    MetricSpec(
        name=FRAME_SKY_RATE_E_PER_S_PER_PX,
        definition_version=3,
        unit="e-/s/px",
        checkpoint=Checkpoint.FRAME,
        levels=_FRAME_ONLY,
        better=Direction.LOWER,
        meaning=(
            "How bright the sky background is, in electrons per second per pixel. It includes the "
            "dark current and amp glow (light from the sensor's own electronics), because no dark "
            "frame is subtracted."
        ),
        decisions=("efficiency", "exposure length"),
        estimator=(
            "(sigma-clipped mean of the plane, clipped at 3 sigma with astropy's default of up to 5 "
            "passes, minus the bias level of the frame's setting) times the gain of the frame's setting "
            "in electrons per ADU, divided by the exposure time. The mean is used, not the median, "
            "because a 14-bit sensor stores steps of 4 ADU and a median takes only a few values (on 61 "
            "real frames the clipped median took 13 values). The bias level is found with the same "
            "estimator, from the bias frames of the exact setting, and the caller passes it: the raw "
            "frame holds it inside its pixels and does not state it. The gain comes from the camera "
            "profile entry that matches the frame's gain setting, offset and binning exactly. Stored as "
            "assumed when the gain is not measured, and when the frame records no sensor temperature "
            "(no CCD-TEMP card, as for a DSLR): that camera has no set-point cooling, so its dark "
            "current and amp glow, which are inside the value, are unknown and no dark was subtracted. "
            "Version 1 used the clipped median. Version 3 changed no formula: the offset fallback "
            "lets a frame at another offset use a profile entry, so frames that had no "
            "gain are measured again."
        ),
        sample_definition="Every pixel of the plane.",
        band=_PER_PLANE_BAND,
        computed_by="pipelines.shared.quality.sky_electrons.measure_sky_electrons",
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method="No uncertainty is reported.",
        purpose=MetricPurpose.DECISION,
        purpose_reason=(
            "The efficiency model's sky factor and the noise regime need the sky in electrons, which "
            "does not depend on the camera's gain setting."
        ),
    ),
)

_DEFINITION_VERSIONS = {spec.name: spec.definition_version for spec in FRAME_METRICS}


def definition_version_of(metric: str) -> int:
    """Give the present definition version of a frame metric.

    Stored rows keep the version they were measured with. Code that compares
    frames reads the rows of this version only.

    Parameters
    ----------
    metric : `str`
        The name of a metric in `FRAME_METRICS`.

    Returns
    -------
    version : `int`
        Its ``definition_version``.
    """
    return _DEFINITION_VERSIONS[metric]


# Wording shared by the calibration frame declarations.
_CALIBRATION_BAND = "No filter: a dark or bias frame is taken with the shutter closed."
_CALIBRATION_SAMPLE = (
    "Every pixel of the frame. A dark or bias frame is read once, in one pass, and the same pixels "
    "give every metric of this group."
)
_CALIBRATION_NO_UNCERTAINTY = "No uncertainty is reported."
_CALIBRATION_MODULE = "pipelines.shared.quality.calibration_frame_measurement"

CALIBRATION_FRAME_METRICS: tuple[MetricSpec, ...] = (
    MetricSpec(
        name=FRAME_CLIPPED_MEAN_LEVEL,
        definition_version=1,
        unit="adu",
        checkpoint=Checkpoint.FRAME,
        levels=_FRAME_ONLY,
        better=Direction.NONE,
        meaning="The mean pixel value of a dark or bias frame, after bright outliers are clipped away.",
        decisions=("dark level check", "bias level check"),
        estimator=(
            "Mean of the pixels left after astropy's `sigma_clipped_stats` (3 sigma, up to 5 passes), the "
            "same estimator that finds the bias level for the sky metrics. The mean is used, not the "
            "median, because a 14-bit sensor stores steps of 4 ADU and a median takes only a few values."
        ),
        sample_definition=_CALIBRATION_SAMPLE,
        band=_CALIBRATION_BAND,
        computed_by=f"{_CALIBRATION_MODULE}.measure_calibration_pixels",
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method=_CALIBRATION_NO_UNCERTAINTY,
        register_entry="STK-48",
        purpose=MetricPurpose.DECISION,
        purpose_reason=(
            "The dark level is compared with the bias level of the same setting, and the bias level with "
            "the camera profile's stored value, to find a wrong level before it is subtracted from lights."
        ),
    ),
    MetricSpec(
        name=FRAME_ZERO_PIXEL_FRACTION,
        definition_version=1,
        unit="fraction",
        checkpoint=Checkpoint.FRAME,
        levels=_FRAME_ONLY,
        better=Direction.LOWER,
        meaning="The share of a frame's pixels that are exactly zero (cut off at zero).",
        decisions=("zero-clipped calibration check",),
        estimator="Count of pixels equal to zero, divided by the pixel count, over every plane.",
        sample_definition=_CALIBRATION_SAMPLE,
        band=_CALIBRATION_BAND,
        computed_by="pipelines.shared.quality.frame_measurement.frame_zero_fraction",
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method=_CALIBRATION_NO_UNCERTAINTY,
        register_entry="STK-47",
        purpose=MetricPurpose.DECISION,
        purpose_reason=(
            "A pixel cut off at zero has lost its noise, so a master built from such frames has the wrong "
            "mean. The calibration checks warn when the share reaches a limit."
        ),
    ),
    MetricSpec(
        name=FRAME_BLOCK_RANGE,
        definition_version=1,
        unit="adu",
        checkpoint=Checkpoint.FRAME,
        levels=_FRAME_ONLY,
        better=Direction.LOWER,
        meaning=(
            "How much the large-scale shape of a dark or bias frame varies. A light leak or a glow raises it."
        ),
        decisions=("light-struck dark check",),
        estimator=(
            "Every third pixel in both directions is kept. The result is cut into a 12 x 12 grid, and the "
            "median of each cell is taken. The value is the largest cell median minus the smallest."
        ),
        sample_definition="One pixel in nine, spread evenly over the frame (rows and columns 0, 3, 6, ...).",
        band=_CALIBRATION_BAND,
        computed_by=f"{_CALIBRATION_MODULE}.measure_block_range",
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method=_CALIBRATION_NO_UNCERTAINTY,
        register_entry="STK-50",
        purpose=MetricPurpose.DECISION,
        purpose_reason=(
            "A light leak adds a smooth pattern that the master dark then subtracts from every light. "
            "The range is compared with the range of the bias frames at the same setting."
        ),
    ),
    MetricSpec(
        name=FRAME_NEIGHBOR_NOISE,
        definition_version=1,
        unit="adu",
        checkpoint=Checkpoint.FRAME,
        levels=_FRAME_ONLY,
        better=Direction.NONE,
        meaning="The pixel-to-pixel noise of one dark or bias frame.",
        decisions=("read noise check",),
        estimator=(
            "The standard deviation of the difference between each pixel and the pixel two columns to its "
            "right, divided by the square root of 2. Two columns apart keeps pixels of the same color of a "
            "color sensor together. A smooth pattern cancels in the difference. The plain standard "
            "deviation is used, not the median absolute deviation, because a 14-bit sensor stores steps of "
            "4 ADU and the median-based estimate read 13 percent low on real ASI 533 biases."
        ),
        sample_definition=_CALIBRATION_SAMPLE,
        band=_CALIBRATION_BAND,
        computed_by=f"{_CALIBRATION_MODULE}.measure_neighbor_noise",
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method=_CALIBRATION_NO_UNCERTAINTY,
        register_entry="STK-49",
        purpose=MetricPurpose.DECISION,
        purpose_reason=(
            "The noise of a bias frame is compared with the camera profile's read noise: too low means the "
            "frame is clipped, too high means a wrong gain or a fault."
        ),
    ),
    MetricSpec(
        name=FRAME_VALUE_STEP,
        definition_version=1,
        unit="adu",
        checkpoint=Checkpoint.FRAME,
        levels=_FRAME_ONLY,
        better=Direction.NONE,
        meaning="The smallest step between two different pixel values the sensor writes (its value step).",
        decisions=("light-struck dark check", "dark level check", "bias level check"),
        estimator=(
            "The smallest difference between neighboring distinct pixel values in the top-left 300 x 300 "
            "pixels of the central 1000 x 1000 pixels. A 14-bit sensor stored as 16-bit steps in 4 ADU, "
            "and a DSLR in 2 ADU. `None` when that block holds one value only."
        ),
        sample_definition="The top-left 300 x 300 pixels of the central 1000 x 1000 pixels of the frame.",
        band=_CALIBRATION_BAND,
        computed_by=f"{_CALIBRATION_MODULE}.measure_value_step",
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method=_CALIBRATION_NO_UNCERTAINTY,
        register_entry="STK-50",
        purpose=MetricPurpose.CONTEXT,
        purpose_reason=(
            "The limits of the level and light-leak checks are written in value steps, so they follow "
            "the sensor and no camera needs its own number."
        ),
    ),
    MetricSpec(
        name=FRAME_PIXEL_CHECKSUM,
        definition_version=1,
        unit="",
        checkpoint=Checkpoint.FRAME,
        levels=_FRAME_ONLY,
        better=Direction.NONE,
        meaning=(
            "A number that identifies the pixel values of a frame, so two copies of one frame can be "
            "told apart from two exposures."
        ),
        decisions=("copied calibration frames",),
        estimator=(
            "The CRC-32 checksum of the pixel array as stored, as a whole number below 2^32. Two frames "
            "with the same checksum hold the same pixels."
        ),
        sample_definition=_CALIBRATION_SAMPLE,
        band=_CALIBRATION_BAND,
        computed_by=f"{_CALIBRATION_MODULE}.measure_calibration_pixels",
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method=_CALIBRATION_NO_UNCERTAINTY,
        register_entry="STK-53",
        purpose=MetricPurpose.CONTEXT,
        purpose_reason=(
            "Copies add no information to a master. The set check counts frames with the same checksum "
            "once. The value has no meaning as a size."
        ),
    ),
)

# The names of the metrics measured on every dark and bias frame, in one list:
# the five above, the background level and saturated share the light frames
# also have (the meaning is the same), and the sensor temperature.
CALIBRATION_FRAME_METRIC_NAMES: tuple[str, ...] = (
    FRAME_BACKGROUND_LEVEL,
    FRAME_SATURATED_PIXEL_FRACTION,
    FRAME_SENSOR_TEMPERATURE,
    *(spec.name for spec in CALIBRATION_FRAME_METRICS),
)

_DARK_DEFECT_SAMPLE = (
    "Every pixel of the dark frame, after the per-pixel median of the frames of its own set (same "
    "camera, gain, offset, binning, temperature slot and exposure) is subtracted."
)
_DARK_DEFECT_MODULE = "pipelines.shared.quality.dark_defect_measurement"
_DARK_DEFECT_ESTIMATOR = (
    "The set's per-pixel median of up to 7 frames is subtracted. Pixels more than 16 noise widths "
    "above it are outliers (the noise width is the larger of the profile's read noise and the "
    "frame's own spread). Outliers within 2 pixels of each other form one group."
)

# These four are measured together, in one pass over a dark frame and its
# set's reference. They are stored under a separate stamp of their own, so
# adding them does not measure every dark again.
DARK_DEFECT_METRICS: tuple[MetricSpec, ...] = (
    MetricSpec(
        name=FRAME_DARK_HIT_COUNT,
        definition_version=1,
        unit="count",
        checkpoint=Checkpoint.FRAME,
        levels=_FRAME_ONLY,
        better=Direction.LOWER,
        meaning=(
            "The number of small bright groups (single pixels and short tracks) in a dark frame, "
            "away from its set's median."
        ),
        decisions=("dark defect check",),
        estimator=(
            f"{_DARK_DEFECT_ESTIMATOR} The value is the number of groups shorter than the long-track limit."
        ),
        sample_definition=_DARK_DEFECT_SAMPLE,
        band=_CALIBRATION_BAND,
        computed_by=f"{_DARK_DEFECT_MODULE}.measure_dark_defects",
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method=_CALIBRATION_NO_UNCERTAINTY,
        register_entry="STK-D77",
        purpose=MetricPurpose.CONTEXT,
        purpose_reason=(
            "Ordinary hits are expected (about one a frame) and never leave a dark out; the count shows "
            "how busy the frame was."
        ),
    ),
    MetricSpec(
        name=FRAME_DARK_LONGEST_STREAK,
        definition_version=1,
        unit="px",
        checkpoint=Checkpoint.FRAME,
        levels=_FRAME_ONLY,
        better=Direction.LOWER,
        meaning="The length of the longest bright track in a dark frame, away from its set's median.",
        decisions=("dark defect check",),
        estimator=(
            f"{_DARK_DEFECT_ESTIMATOR} The value is the longer side of the box around the longest group."
        ),
        sample_definition=_DARK_DEFECT_SAMPLE,
        band=_CALIBRATION_BAND,
        computed_by=f"{_DARK_DEFECT_MODULE}.measure_dark_defects",
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method=_CALIBRATION_NO_UNCERTAINTY,
        register_entry="STK-D77",
        purpose=MetricPurpose.DECISION,
        purpose_reason=(
            "A long track inside the frame is a particle or a meteor; the median master ignores it, so "
            "the dark is kept with a warning."
        ),
    ),
    MetricSpec(
        name=FRAME_DARK_EDGE_STREAK,
        definition_version=1,
        unit="",
        checkpoint=Checkpoint.FRAME,
        levels=_FRAME_ONLY,
        better=Direction.LOWER,
        meaning=(
            "1 when a bright track in a dark frame runs from one frame edge to another, 0 when none does."
        ),
        decisions=("dark defect check",),
        estimator=(
            f"{_DARK_DEFECT_ESTIMATOR} The value is 1 when one group touches two different frame edges and "
            "is at least half the short side of the frame long."
        ),
        sample_definition=_DARK_DEFECT_SAMPLE,
        band=_CALIBRATION_BAND,
        computed_by=f"{_DARK_DEFECT_MODULE}.measure_dark_defects",
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method=_CALIBRATION_NO_UNCERTAINTY,
        register_entry="STK-D77",
        purpose=MetricPurpose.DECISION,
        purpose_reason=(
            "A straight track across the whole frame is a satellite or aircraft: light reached the "
            "sensor, so the dark is left out of the master."
        ),
    ),
    MetricSpec(
        name=FRAME_DARK_OUTLIER_COUNT,
        definition_version=1,
        unit="count",
        checkpoint=Checkpoint.FRAME,
        levels=_FRAME_ONLY,
        better=Direction.LOWER,
        meaning="The number of pixels of a dark frame that are far above its set's median.",
        decisions=("dark defect check",),
        estimator=_DARK_DEFECT_ESTIMATOR + " The value is the number of outlier pixels.",
        sample_definition=_DARK_DEFECT_SAMPLE,
        band=_CALIBRATION_BAND,
        computed_by=f"{_DARK_DEFECT_MODULE}.measure_dark_defects",
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method=_CALIBRATION_NO_UNCERTAINTY,
        register_entry="STK-D77",
        purpose=MetricPurpose.DECISION,
        purpose_reason=(
            "A light leak, a warm sensor or a damaged file lifts a large share of the pixels at once; "
            "such a dark is left out of the master."
        ),
    ),
)
DARK_DEFECT_METRIC_NAMES: tuple[str, ...] = tuple(spec.name for spec in DARK_DEFECT_METRICS)
