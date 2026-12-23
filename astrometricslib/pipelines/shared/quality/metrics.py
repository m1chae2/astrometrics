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

import datetime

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
FRAME_DETECTED_REGION_COUNT = "frame.detected_region_count"
FRAME_SENSOR_TEMPERATURE = "frame.sensor_temperature_degc"
FRAME_FOCUSER_TEMPERATURE = "frame.focuser_temperature_degc"
FRAME_STAR_WIDTH_MOFFAT_PX = "frame.star_width_moffat_px"
FRAME_STAR_WIDTH_MOFFAT_ARCSEC = "frame.star_width_moffat_arcsec"
FRAME_STAR_ELONGATION = "frame.star_elongation"
FRAME_STAR_ELONGATION_ANGLE_DEG = "frame.star_elongation_angle_deg"
FRAME_STAR_ELONGATION_COHERENCE = "frame.star_elongation_coherence"
FRAME_STAR_WIDTH_CENTER_PX = "frame.star_width_center_px"
# The names of the five regions of the field. A corner is named by whether it
# lies at the low or the high end of the x axis (the columns) and of the y axis
# (the array rows), counted from the first pixel: x is the column and y is the
# array row, with row 0 first. A viewer that draws row 0 at the bottom (as
# Matplotlib's lower origin does) shows the same corner at the other side, so
# the name does not depend on how an image is displayed.
REGION_CENTER = "center"
REGION_XLOW_YLOW = "xlow_ylow"
REGION_XHIGH_YLOW = "xhigh_ylow"
REGION_XLOW_YHIGH = "xlow_yhigh"
REGION_XHIGH_YHIGH = "xhigh_yhigh"

# The center and the four corner regions of the field, by region name.
FRAME_STAR_WIDTH_REGION_PX = {
    REGION_CENTER: FRAME_STAR_WIDTH_CENTER_PX,
    REGION_XLOW_YLOW: "frame.star_width_corner_xlow_ylow_px",
    REGION_XHIGH_YLOW: "frame.star_width_corner_xhigh_ylow_px",
    REGION_XLOW_YHIGH: "frame.star_width_corner_xlow_yhigh_px",
    REGION_XHIGH_YHIGH: "frame.star_width_corner_xhigh_yhigh_px",
}
FRAME_SKY_RATE_E_PER_S_PER_PX = "frame.sky_rate_e_per_s_per_px"
FRAME_SKY_NOISE_E = "frame.sky_noise_e"
FRAME_READ_NOISE_E = "frame.read_noise_e"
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

# The review date of the exploratory field-shape metrics: six months after they
# were first measured (2026-10-23), the usual review period for an
# exploratory metric.
_FIELD_SHAPE_REVIEW_DATE = datetime.date(2027, 4, 30)

_REGION_SAMPLE = (
    "The stars of `frame.star_width_moffat_px` that lie in one of five equal regions of the field, "
    "each a block of 4 x 4 of 14 x 14 cells (8 percent of the frame): the center, and the four "
    "corners. A star between the regions is left out. At least 5 stars are needed in a region. The "
    "reason of each row gives the count."
)


def _region_spec(region: str, meaning: str) -> MetricSpec:
    """Declare the star width of one region of the field.

    Parameters
    ----------
    region : `str`
        A key of `FRAME_STAR_WIDTH_REGION_PX`.
    meaning : `str`
        One line saying which region it is.

    Returns
    -------
    spec : `MetricSpec`
        The declaration, which differs between regions only in its name and
        meaning.
    """
    return MetricSpec(
        name=FRAME_STAR_WIDTH_REGION_PX[region],
        definition_version=2,
        unit="px",
        checkpoint=Checkpoint.FRAME,
        levels=_FRAME_ONLY,
        better=Direction.LOWER,
        meaning=meaning,
        decisions=("tilt", "field curvature", "collimation"),
        estimator=(
            "Median over the stars in the region of the same per-star width as "
            "`frame.star_width_moffat_px`. The ratio of a corner to the center is not stored; the "
            "parts are."
        ),
        sample_definition=_REGION_SAMPLE,
        band=_WHOLE_FRAME_BAND,
        computed_by="pipelines.shared.quality.star_shapes.measure_field_region_widths",
        uncertainty_kind=UncertaintyKind.STATISTICAL_1_SIGMA,
        uncertainty_method=(
            "Standard deviation of the median over 1000 bootstrap resamples of the region's stars (fixed "
            "seed). It covers the star-to-star scatter, not a bias of Siril's Gaussian model."
        ),
        register_entry="AST-18",
        purpose=MetricPurpose.EXPLORATORY,
        exploratory_question=(
            "Do the star widths in the four corners differ from the center by more than their "
            "bootstrap errors, and does that pattern stay the same from night to night (tilt, field "
            "curvature or collimation) rather than follow the seeing?"
        ),
        review_date=_FIELD_SHAPE_REVIEW_DATE,
    )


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
        name=FRAME_DETECTED_REGION_COUNT,
        definition_version=1,
        unit="count",
        checkpoint=Checkpoint.FRAME,
        levels=_FRAME_ONLY,
        better=Direction.NONE,
        meaning=(
            "The number of connected bright regions in one raw frame. Hot pixels, nebulosity and "
            "pieces of a trail count too, and merged stars count once, so it is not a star count."
        ),
        decisions=("set-aside check", "raw frame check"),
        estimator=(
            "`ndimage.label` count of regions above 40 noise units (`DETECTION_SIGMA`) after "
            "background removal and a 1.5 px Gaussian smooth, from `detect_stars`."
        ),
        sample_definition="Every connected bright region in the frame.",
        band="The frame's own filter; a color image is first collapsed to one plane.",
        computed_by="pipelines.shared.quality.raw_frame_check.measure_raw_frame",
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method="No uncertainty is reported.",
        purpose=MetricPurpose.DECISION,
        purpose_reason=(
            "A frame with far fewer regions than its batch usually has cloud or fog, and "
            "the set-aside check and the raw frame check flag it."
        ),
        register_entry="STK-01",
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
        name=FRAME_FOCUSER_TEMPERATURE,
        definition_version=1,
        unit="degC",
        checkpoint=Checkpoint.FRAME,
        levels=_FRAME_ONLY,
        better=Direction.NONE,
        meaning="The focuser temperature recorded when the frame was taken.",
        decisions=(),
        estimator="Read from the FITS header card FOCUSTEM; not computed from pixels.",
        sample_definition="One header value per frame.",
        band="not applicable",
        computed_by="pipelines.shared.frame_scanning.create_frame_record_from_fits",
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method="The focuser's reading is taken as given.",
        purpose=MetricPurpose.CONTEXT,
        purpose_reason=(
            "Focus drifts with temperature, so it helps explain a change in star width through a night."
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
        name=FRAME_STAR_ELONGATION_ANGLE_DEG,
        definition_version=3,
        unit="deg",
        checkpoint=Checkpoint.FRAME,
        levels=_FRAME_ONLY,
        better=Direction.NONE,
        meaning=(
            "The direction of the stars' long axis, in degrees from the image x axis toward the y axis "
            "(0 up to but not including 180). It means little when the stars are round."
        ),
        decisions=("guiding", "tracking"),
        estimator=(
            "Half the angle of the average ellipticity vector of the stars. Each star's vector has the "
            "length (a^2 - b^2) / (a^2 + b^2) for its long and short axes a and b and points along twice "
            "its angle, so a round star, whose direction is only noise, counts for little, and an angle "
            "and the same angle plus 180 degrees are one direction. The stars are those of "
            "`frame.star_elongation`. Up to version 2 the vectors came from second moments."
        ),
        sample_definition=_STAR_SAMPLE,
        band=_WHOLE_FRAME_BAND,
        computed_by="pipelines.shared.quality.star_shapes.summarize_star_list",
        uncertainty_kind=UncertaintyKind.STATISTICAL_1_SIGMA,
        uncertainty_method=(
            "Standard deviation of the direction over 1000 bootstrap resamples of the stars. How well "
            "the stars agree on the direction is its own metric, `frame.star_elongation_coherence`."
        ),
        register_entry="AST-17",
        purpose=MetricPurpose.CONTEXT,
        purpose_reason=(
            "The direction of the stretch separates a right-ascension drift from a declination one, "
            "which explains an elongation value."
        ),
    ),
    MetricSpec(
        name=FRAME_STAR_ELONGATION_COHERENCE,
        definition_version=2,
        unit="",
        checkpoint=Checkpoint.FRAME,
        levels=_FRAME_ONLY,
        better=Direction.NONE,
        meaning=(
            "How well the stars agree on the direction of their stretch, from 0 (no shared direction, "
            "so `frame.star_elongation_angle_deg` means little) to 1 (every star stretched the same way)."
        ),
        decisions=("guiding", "tracking"),
        estimator=(
            "The length of the average ellipticity vector of the stars divided by the average length of "
            "the stars' ellipticity vectors. The vectors are the ones `frame.star_elongation_angle_deg` "
            "averages."
        ),
        sample_definition=_STAR_SAMPLE,
        band=_WHOLE_FRAME_BAND,
        computed_by="pipelines.shared.quality.star_shapes.summarize_star_list",
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method="No uncertainty is reported.",
        register_entry="AST-17",
        purpose=MetricPurpose.CONTEXT,
        purpose_reason=(
            "It explains an elongation value: the star-shape review reads it to say whether stretched "
            "stars share one direction, which points at tracking, guiding, wind or flexure rather than "
            "seeing or focus."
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
    MetricSpec(
        name=FRAME_SKY_NOISE_E,
        definition_version=3,
        unit="e-",
        checkpoint=Checkpoint.FRAME,
        levels=_FRAME_ONLY,
        better=Direction.NONE,
        meaning=(
            "The expected Poisson (photon counting) noise of the sky background in one pixel of one "
            "exposure, in electrons. It is computed from the sky level, not measured as the scatter "
            "of the pixels."
        ),
        decisions=("exposure length", "noise regime"),
        estimator=(
            "The square root of the sky electrons in one pixel of one exposure (photon counting "
            "noise): the square root of (clipped-mean background minus bias level, in ADU) times the "
            "gain, with the same estimators and the same assumed status as "
            "`frame.sky_rate_e_per_s_per_px`. "
            "Version 3 changed no formula: the offset fallback makes frames measurable that "
            "had no gain entry. It does not include the read noise, which is stored apart as "
            "`frame.read_noise_e`, or the dark current's own noise; the ratio of the two is never stored."
        ),
        sample_definition="Every pixel of the plane (through its sigma-clipped mean).",
        band=_PER_PLANE_BAND,
        computed_by="pipelines.shared.quality.sky_electrons.measure_sky_electrons",
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method="No uncertainty is reported.",
        purpose=MetricPurpose.DECISION,
        purpose_reason=(
            "Sky noise against read noise decides whether an exposure is long enough for the sky to dominate."
        ),
    ),
    MetricSpec(
        name=FRAME_READ_NOISE_E,
        definition_version=2,
        unit="e-",
        checkpoint=Checkpoint.FRAME,
        levels=_FRAME_ONLY,
        better=Direction.LOWER,
        meaning="The camera's read noise at the frame's setting, in electrons (RMS).",
        decisions=("exposure length", "noise regime"),
        estimator=(
            "Read from the camera profile entry that matches the frame's gain setting, offset and "
            "binning; not computed from the frame's pixels. When no entry has the frame's offset and "
            "the frame is not clipped at zero, the entry of the same gain and binning at the nearest "
            "other offset is used and the source says 'offset fallback'. Stored as assumed unless the "
            "profile's value was measured. Version 2 changed no formula: the offset fallback "
            "makes frames measurable that had no entry."
        ),
        sample_definition="One profile value per frame.",
        band="not applicable",
        computed_by="pipelines.shared.quality.sky_electrons.look_up_frame_sensor_noise",
        uncertainty_kind=UncertaintyKind.NONE,
        uncertainty_method="The profile value is taken as given.",
        purpose=MetricPurpose.DECISION,
        purpose_reason=(
            "Read noise against sky noise decides whether an exposure is long enough for the sky to dominate."
        ),
    ),
    _region_spec(
        REGION_CENTER, "The median star width in the center of the field (the middle block of cells)."
    ),
    _region_spec(
        REGION_XLOW_YLOW,
        "The median star width in the corner at the low x (first columns) and low y (first array rows, "
        "row 0 first) end of the field.",
    ),
    _region_spec(
        REGION_XHIGH_YLOW,
        "The median star width in the corner at the high x (last columns) and low y (first array rows, "
        "row 0 first) end of the field.",
    ),
    _region_spec(
        REGION_XLOW_YHIGH,
        "The median star width in the corner at the low x (first columns) and high y (last array rows, "
        "row 0 first) end of the field.",
    ),
    _region_spec(
        REGION_XHIGH_YHIGH,
        "The median star width in the corner at the high x (last columns) and high y (last array rows, "
        "row 0 first) end of the field.",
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
