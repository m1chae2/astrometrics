"""Measure one raw light frame and return its quality measurements.

`measure_frame` reads the pixels of one frame once and returns one
`QualityMeasurement` for every frame metric declared in `metrics.py`. It writes
nothing: the caller stores the result with `record_measurements`.

What is measured, in plain words:

- The width and the elongation (long axis divided by short axis) of the stars.
  Siril measures them (`star_shapes`); the caller runs Siril on many frames at
  once and passes each frame's result in.
- The sky brightness in electrons (a sigma-clipped mean, found with the same
  estimator as the bias level). The sky includes dark current and amp glow; for
  a camera with no recorded sensor temperature it is stored as ``assumed``.
- The temperatures the frame recorded, the background level and the saturated
  fraction.

A value that cannot be measured comes back with the status ``not_measured`` and
a reason. It is never replaced by a default number.

One-shot-color frames: the sky of a frame stored as separate color planes is
measured per plane, and the plane's name goes on the subject. A raw mosaic (one
plane with a color filter array, header card ``BAYERPAT``) has its sky and
background measured on all color pixels mixed, and its reasons say so. The star
values are for the whole frame either way.

The work is spread over three modules in this folder:

- `frame_measurement` (this file): `measure_frame`, which reads a frame and
  turns every result into a `QualityMeasurement`, plus the background,
  saturation and header measurements.
- `star_shapes`: the star width and roundness, from Siril's star list.
- `sky_electrons`: the sky brightness in electrons.
"""

import hashlib
import logging
import math
from dataclasses import dataclass, field
from datetime import datetime
from functools import cache

import numpy as np
from astropy.io import fits
from astropy.stats import sigma_clipped_stats

from astrometricslib._internal.drivers.fits_access import (
    FITS_READ_ERRORS,
    collapse_to_2d,
    header_card_is_true,
    open_primary_hdu,
)
from astrometricslib.foundation.parameter_context import record_basis
from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.run_bases import StarWidthEstimator, record_star_width
from astrometricslib.models.camera_profile import CameraProfile
from astrometricslib.models.quality.measurement import (
    MeasurementOrigin,
    MeasurementStatus,
    QualityMeasurement,
    QualitySubject,
    SubjectLevel,
)
from astrometricslib.models.quality.metric_spec import Checkpoint
from astrometricslib.models.target import FrameRecord
from astrometricslib.models.tuned_parameter import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    RunBasis,
    TunedParameter,
)
from astrometricslib.pipelines.shared.frame_grouping import frame_exposure_s
from astrometricslib.pipelines.shared.quality.frame_notices import FRAME_NOTICE_CHECKS
from astrometricslib.pipelines.shared.quality.metrics import (
    FRAME_BACKGROUND_LEVEL,
    FRAME_METRICS,
    FRAME_SATURATED_PIXEL_FRACTION,
    FRAME_SATURATED_STAR_FRACTION,
    FRAME_SENSOR_TEMPERATURE,
    FRAME_SKY_RATE_E_PER_S_PER_PX,
    FRAME_STAR_ELONGATION,
    FRAME_STAR_WIDTH_MOFFAT_ARCSEC,
    FRAME_STAR_WIDTH_MOFFAT_PX,
)
from astrometricslib.pipelines.shared.quality.notices import notice_measurement
from astrometricslib.pipelines.shared.quality.pipeline_measurements import PipelineRunContext
from astrometricslib.pipelines.shared.quality.saturation import compute_saturated_pixel_fraction
from astrometricslib.pipelines.shared.quality.sky_electrons import (
    SkyElectrons,
    look_up_frame_sensor_noise,
    measure_sky_electrons,
)
from astrometricslib.pipelines.shared.quality.star_shapes import StarShapes
from astrometricslib.utilities.frame_identity import frame_subject_id
from astrometricslib.utilities.observing_night import observing_night_id

logger = logging.getLogger(__name__)


# What the reason of a pixel metric starts with when the frame could not be
# read at all. The measurement job tests for it so that an unreadable frame (a
# network mount that dropped out, a file still being written) is retried on the
# next run instead of being recorded as measured.
UNREADABLE_FRAME_REASON_PREFIX = "the frame could not be read"

# The general header card that marks a frame drawn by a camera simulator (a
# synthetic frame) rather than taken of a real sky. Any program that draws
# frames may write it; this module does not know which one.
SYNTHETIC_FRAME_KEYWORD = "SYNTHETC"
# The sentence stored with the warning for a synthetic frame.
SYNTHETIC_FRAME_REASON = (
    "the frame is marked synthetic (header card SYNTHETC): it was drawn by a camera simulator, so its "
    "noise, sky and depth values do not describe a real sky"
)
# The version stored with a frame notice row, which no pipeline version covers.
FRAME_PIPELINE_VERSION = "frame_measurement"

# The names of the planes of a frame stored as three color planes.
_COLOR_PLANE_NAMES = {3: ("R", "G", "B")}

_DEFINITION_VERSIONS = {spec.name: spec.definition_version for spec in FRAME_METRICS}


_DROPPED_METRICS = (
    "frame.focuser_temperature_degc:1",
    "frame.detected_region_count:1",
    "frame.star_elongation_angle_deg:3",
    "frame.star_elongation_coherence:2",
    "frame.sky_noise_e:3",
    "frame.read_noise_e:2",
    "frame.star_width_center_px:2",
    "frame.star_width_corner_xlow_ylow_px:2",
    "frame.star_width_corner_xhigh_ylow_px:2",
    "frame.star_width_corner_xlow_yhigh_px:2",
    "frame.star_width_corner_xhigh_yhigh_px:2",
)
"""Metrics that are no longer measured. A frame measured with them lacks
nothing, so they stay in `frame_metric_set_fingerprint`. Without them every
frame would be read and measured again."""


_ADDED_WITHOUT_MEASURING_AGAIN = frozenset({FRAME_SATURATED_STAR_FRACTION})
"""Metrics that older frames are left without. They stay out of
`frame_metric_set_fingerprint`, so that adding one does not read and measure
every frame of the library again."""


@cache
def frame_metric_set_fingerprint() -> str:
    """Summarize which frame metrics a measurement covers, and how defined.

    A frame is measured once and then skipped while its file is unchanged. When
    a metric is added to the frame registry, or an existing one is redefined
    (its ``definition_version`` is raised), the frames measured earlier lack
    the new numbers. The measurement job stores this fingerprint on every
    frame it measures and measures a frame again when its stored fingerprint
    differs.

    Returns
    -------
    fingerprint : `str`
        The first 12 hexadecimal digits of the SHA-256 hash of the sorted
        ``name:definition_version`` lines of `FRAME_METRICS` and
        `_DROPPED_METRICS`. It does
        not change when the order of the declarations changes.
    """
    measured = (spec for spec in FRAME_METRICS if spec.name not in _ADDED_WITHOUT_MEASURING_AGAIN)
    lines = sorted([*(f"{spec.name}:{spec.definition_version}" for spec in measured), *_DROPPED_METRICS])
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()[:12]


@dataclass
class _Context:
    """What `measure_frame` carries from step to step."""

    frame: FrameRecord
    target_id: str
    run_id: str
    job_id: str | None
    measured_at: datetime
    capture_setting_id: int | None
    path: str
    measurements: list[QualityMeasurement] = field(default_factory=list)

    def add(
        self,
        metric: str,
        *,
        value: float | None = None,
        uncertainty: float | None = None,
        sample_count: int | None = None,
        reason: str = "",
        channel: str | None = None,
        status: MeasurementStatus | None = None,
    ) -> None:
        """Append one measurement; a missing value becomes ``not_measured``.

        Parameters
        ----------
        metric : `str`
            The registered metric name.
        value : `float` or `None`, optional
            The value. `None` (or a non-finite number) makes the measurement
            ``not_measured``, and `reason` must then say why.
        uncertainty : `float` or `None`, optional
            The uncertainty of the value.
        sample_count : `int` or `None`, optional
            The number of samples behind the value.
        reason : `str`, optional
            Why the value is missing, or a note on its source.
        channel : `str` or `None`, optional
            The color plane for a one-shot-color frame.
        status : `MeasurementStatus` or `None`, optional
            ``measured`` or ``assumed``. Default ``measured``.
        """
        if value is None or not math.isfinite(value):
            status = MeasurementStatus.NOT_MEASURED
            value = None
            uncertainty = None
            reason = reason or "the value could not be computed"
        elif uncertainty is not None and not math.isfinite(uncertainty):
            uncertainty = None
        self.measurements.append(
            QualityMeasurement(
                metric=metric,
                definition_version=_DEFINITION_VERSIONS[metric],
                subject=frame_subject(
                    self.path,
                    self.target_id,
                    self.frame.capture._started_unix,
                    capture_setting_id=self.capture_setting_id,
                    channel=channel,
                ),
                status=status or MeasurementStatus.MEASURED,
                value=value,
                uncertainty=uncertainty,
                sample_count=sample_count,
                reason=reason,
                origin=MeasurementOrigin.MEASURED,
                run_id=self.run_id,
                job_id=self.job_id,
                measured_at=self.measured_at,
            )
        )

    def add_not_measured(self, metrics: tuple[str, ...], reason: str, channel: str | None = None) -> None:
        """Append a ``not_measured`` record for each metric.

        Parameters
        ----------
        metrics : `tuple` of `str`
            The metric names.
        reason : `str`
            Why none of them could be measured.
        channel : `str` or `None`, optional
            The color plane, if any.
        """
        for metric in metrics:
            self.add(metric, reason=reason, channel=channel)


def frame_subject(
    path: str,
    target_id: str,
    timestamp: float | None,
    *,
    capture_setting_id: int | None = None,
    channel: str | None = None,
) -> QualitySubject:
    """Describe one frame as the subject of a measurement.

    Every row about a frame is built here: the frame job's rows, the
    set-aside rows, the stacking run's frame weight and rotation rows and the
    astrometry run's target-clipping rows. One builder means they all share
    one subject id, so a reader can join them.

    Parameters
    ----------
    path : `str`
        The frame's path.
    target_id : `str`
        The target's id.
    timestamp : `float` or `None`
        The frame's start time (the frame record's ``timestamp``), which names
        its observing night. `None` leaves the night out.
    capture_setting_id : `int` or `None`, optional
        The frame's capture setting row, when the caller has it.
    channel : `str` or `None`, optional
        The color plane, for a row about one plane.

    Returns
    -------
    subject : `QualitySubject`
        Level ``frame``, with the id of `frame_subject_id`.
    """
    return QualitySubject(
        level=SubjectLevel.FRAME,
        subject_id=frame_subject_id(path, target_id),
        target_id=target_id,
        observing_night_id=observing_night_id(timestamp) if timestamp is not None else None,
        capture_setting_id=capture_setting_id,
        channel=channel,
    )


def _read_planes(path: str) -> tuple[list[tuple[str | None, np.ndarray]], np.ndarray, fits.Header]:
    """Read the pixels once and split them into the planes to measure.

    Parameters
    ----------
    path : `str`
        Path to the FITS file.

    Returns
    -------
    planes : `list` of `tuple`
        ``(channel name or None, 2-D float array)``. A plain frame, or one
        raw mosaic, is one plane with no name. A frame stored as color planes
        gives one entry per plane.
    collapsed : `numpy.ndarray`
        The planes averaged into one image, for the metrics declared on the
        collapsed frame.
    header : `astropy.io.fits.Header`
        The header of the HDU that holds the pixels.

    Raises
    ------
    ValueError
        If the file holds no pixels.
    """
    with open_primary_hdu(path) as hdu:
        data = hdu.data
        header = hdu.header.copy()
    if data is None:
        raise ValueError("the file holds no pixel data")
    data = np.asarray(data, dtype=float)
    collapsed = collapse_to_2d(data)
    if data.ndim == 3 and data.shape[0] in (1, 3, 4):
        stack = list(data)
    elif data.ndim == 3:
        stack = [data[..., index] for index in range(data.shape[-1])]
    else:
        stack = [data]
    if len(stack) == 1:
        return [(None, stack[0])], collapsed, header
    names = _COLOR_PLANE_NAMES.get(len(stack), tuple(f"plane{index}" for index in range(len(stack))))
    return list(zip(names, stack, strict=True)), collapsed, header


def _pixel_scale_note(frame: FrameRecord) -> str:
    """Name the source of the pixel scale used for the arcsecond width.

    Parameters
    ----------
    frame : `FrameRecord`
        The frame.

    Returns
    -------
    note : `str`
        A sentence fragment for the measurement's reason.
    """
    return (
        f"pixel scale {frame.capture.pixel_scale_arcsec:g} arcsec/px from the frame "
        "record (FrameRecord.capture.pixel_scale_arcsec)"
    )


STAR_SHAPE_METRICS = (
    FRAME_STAR_WIDTH_MOFFAT_PX,
    FRAME_STAR_WIDTH_MOFFAT_ARCSEC,
    FRAME_STAR_ELONGATION,
)
"""The metrics that come from the frame's star list."""


def _emit_star_shape_measurements(context: _Context, shapes: StarShapes) -> None:
    """Turn the frame's star shapes into its star measurements.

    Parameters
    ----------
    context : `_Context`
        The measurement under way.
    shapes : `StarShapes`
        What Siril measured on the frame.
    """
    _emit_saturated_star_fraction(context, shapes)
    if shapes.width_px is None:
        context.add_not_measured(STAR_SHAPE_METRICS, shapes.reason)
        return
    note = shapes.describe()
    # The width of the frame's stars is the run's star width, put on the one
    # star-width scale.
    record_star_width(shapes.width_px, StarWidthEstimator.FRAME_SIRIL)
    context.add(
        FRAME_STAR_WIDTH_MOFFAT_PX,
        value=shapes.width_px,
        uncertainty=shapes.width_px_uncertainty,
        sample_count=shapes.star_count,
        reason=note,
    )
    pixel_scale = context.frame.capture.pixel_scale_arcsec
    if pixel_scale is None or not math.isfinite(pixel_scale) or pixel_scale <= 0.0:
        context.add(
            FRAME_STAR_WIDTH_MOFFAT_ARCSEC,
            reason="the frame record has no pixel scale, so the width cannot be given in arcseconds",
        )
    else:
        context.add(
            FRAME_STAR_WIDTH_MOFFAT_ARCSEC,
            value=shapes.width_px * pixel_scale,
            uncertainty=(shapes.width_px_uncertainty or 0.0) * pixel_scale,
            sample_count=shapes.star_count,
            reason=f"{note}; {_pixel_scale_note(context.frame)}",
        )
    context.add(
        FRAME_STAR_ELONGATION,
        value=shapes.elongation,
        uncertainty=shapes.elongation_uncertainty,
        sample_count=shapes.stretched_star_count,
        reason=shapes.reason or note,
    )


def _emit_saturated_star_fraction(context: _Context, shapes: StarShapes) -> None:
    """Keep the share of the listed stars that are saturated.

    It is known also when too few stars are left to give a width.

    Parameters
    ----------
    context : `_Context`
        The measurement under way.
    shapes : `StarShapes`
        What Siril measured.
    """
    if not shapes.listed_star_count:
        context.add(FRAME_SATURATED_STAR_FRACTION, reason=shapes.reason or "Siril listed no star")
        return
    context.add(
        FRAME_SATURATED_STAR_FRACTION,
        value=shapes.saturated_star_count / shapes.listed_star_count,
        sample_count=shapes.listed_star_count,
        reason=shapes.describe(),
    )


def _emit_sky_measurements(
    context: _Context,
    sky: SkyElectrons,
    channel: str | None,
    mosaic_note: str,
    uncooled_note: str = "",
) -> None:
    """Turn one plane's sky result into a measurement.

    Parameters
    ----------
    context : `_Context`
        The measurement under way.
    sky : `SkyElectrons`
        The sky in electrons.
    channel : `str` or `None`
        The plane's name.
    mosaic_note : `str`
        Text added to the reasons for a raw mosaic, else empty.
    uncooled_note : `str`, optional
        Why the camera is taken as uncooled, or an empty string for a camera
        with a recorded sensor temperature. When it is given, the sky row is
        stored as assumed, because the dark current and amp glow in the sky
        are then unknown and no dark frame was subtracted.
    """
    if sky.rate_e_per_s_per_px is None:
        context.add(FRAME_SKY_RATE_E_PER_S_PER_PX, reason=sky.reason, channel=channel)
    else:
        is_measured = sky.gain_is_measured and not uncooled_note
        status = MeasurementStatus.MEASURED if is_measured else MeasurementStatus.ASSUMED
        note = sky.reason + ("" if sky.gain_is_measured else "; the gain is not measured")
        note += (f"; {uncooled_note}" if uncooled_note else "") + mosaic_note
        context.add(
            FRAME_SKY_RATE_E_PER_S_PER_PX,
            value=sky.rate_e_per_s_per_px,
            reason=note,
            channel=channel,
            status=status,
        )


def measure_frame(
    path: str,
    frame: FrameRecord,
    target_id: str,
    camera_profile: CameraProfile | None,
    *,
    run_id: str,
    job_id: str | None,
    measured_at: datetime,
    capture_setting_id: int | None,
    star_shapes: StarShapes,
    bias_level_adu: float | None = None,
    bias_level_reason: str = "",
    clipped_zero_fraction_limit: float | None = None,
) -> list[QualityMeasurement]:
    """Measure one light frame and return one measurement per frame metric.

    The pixels are read once. Nothing is written. A value that cannot be
    measured comes back ``not_measured`` with a reason.

    Parameters
    ----------
    path : `str`
        Path to the FITS file.
    frame : `FrameRecord`
        The frame's record: its gain setting (``gain``), offset, binning,
        exposure, pixel scale, timestamp and temperatures.
    target_id : `str`
        The target the frame belongs to.
    camera_profile : `CameraProfile` or `None`
        The camera's profile, for the saturation level, the gain and the read
        noise. `None` makes every metric that needs it ``not_measured``.
    run_id : `str`
        The job id, or a generated id when there was no job.
    job_id : `str` or `None`
        A soft link to the job's activity record.
    measured_at : `datetime`
        When the measurement is made. It must carry a time zone.
    capture_setting_id : `int` or `None`
        The row of the capture-setting table for this frame.
    star_shapes : `StarShapes`
        The frame's star width and roundness, from `measure_star_shapes`. The
        caller measures many frames in one Siril run.
    bias_level_adu : `float` or `None`, optional
        The bias level in ADU for the frame's gain, offset and binning, such as
        the median of the master bias. A raw frame carries it inside its pixel
        values and does not state it, so without it the sky metrics in
        electrons are ``not_measured``.
    bias_level_reason : `str`, optional
        Why `bias_level_adu` is `None` (for example, that the calibration
        library holds no bias frames at the frame's setting). It becomes the
        reason of the sky metrics that need the bias level.
    clipped_zero_fraction_limit : `float` or `None`, optional
        A frame with more than this fraction of its pixels at exactly zero is
        clipped at zero. The caller passes
        ``CLIPPED_FRAME_ZERO_FRACTION`` (this folder may not import the
        stacking pipeline). A frame at or below it may use the camera
        profile's gain and read noise from another offset (the offset
        fallback). `None` turns the fallback off.

    Returns
    -------
    measurements : `list` of `QualityMeasurement`
        One per frame metric (and per color plane for the sky metrics of a
        frame stored as color planes).
    """
    context = _Context(
        frame=frame,
        target_id=target_id,
        run_id=run_id,
        job_id=job_id,
        measured_at=measured_at,
        capture_setting_id=capture_setting_id,
        path=path,
    )
    _emit_sensor_temperature(context)

    pixel_metrics = (
        FRAME_BACKGROUND_LEVEL,
        FRAME_SATURATED_PIXEL_FRACTION,
        *STAR_SHAPE_METRICS,
        FRAME_SATURATED_STAR_FRACTION,
        FRAME_SKY_RATE_E_PER_S_PER_PX,
    )
    try:
        planes, collapsed, header = _read_planes(path)
    except FITS_READ_ERRORS as read_error:
        context.add_not_measured(pixel_metrics, f"{UNREADABLE_FRAME_REASON_PREFIX}: {read_error}")
        return context.measurements

    _emit_synthetic_notice(context, header)
    # The frame's short side is a basis the run now knows.
    record_basis(RunBasis.IMAGE_SHORT_SIDE_PX, float(min(collapsed.shape[-2:])))

    # The offset fallback needs to know the frame is not cut off at zero.
    clipped_at_zero = (
        None
        if clipped_zero_fraction_limit is None
        else frame_zero_fraction(planes) > clipped_zero_fraction_limit
    )
    gain, _, noise_reason = look_up_frame_sensor_noise(camera_profile, frame, clipped_at_zero=clipped_at_zero)

    is_mosaic = bool(str(header.get("BAYERPAT", "")).strip()) and len(planes) == 1
    mosaic_note = "; raw color mosaic: all color pixels are mixed" if is_mosaic else ""
    uncooled_note = (
        ""
        if frame.capture.sensor_temperature_c is not None
        else (
            "the frame records no sensor temperature (no CCD-TEMP card), so the camera is taken as "
            "uncooled, and the dark current and amp glow in the sky are unknown"
        )
    )
    exposure_s = frame_exposure_s(frame)

    _emit_background_and_saturation(context, collapsed, camera_profile)
    for channel, plane in planes:
        # The sky uses the clipped mean, not the median of the background
        # metric: a 14-bit sensor stores steps of 4 ADU, and a median of such
        # data takes only a few values (see `measure_clipped_mean_adu`).
        sky = measure_sky_electrons(
            measure_clipped_mean_adu(plane),
            bias_level_adu,
            gain,
            exposure_s,
            noise_reason,
            bias_level_reason,
        )
        _emit_sky_measurements(context, sky, channel, mosaic_note, uncooled_note)

    _emit_star_shape_measurements(context, star_shapes)
    return context.measurements


def star_shape_measurements(
    star_shapes: StarShapes,
    frame: FrameRecord,
    target_id: str,
    *,
    run_id: str,
    job_id: str | None,
    measured_at: datetime,
    capture_setting_id: int | None,
) -> list[QualityMeasurement]:
    """Turn star shapes measured outside `measure_frame` into quality rows.

    The set-aside step needs each frame's star shape before the full
    measurement. This function writes that result with the code `measure_frame`
    uses, so the rows are the same and a later read finds them.

    Parameters
    ----------
    star_shapes : `StarShapes`
        What `measure_star_shapes` gave for the frame.
    frame : `FrameRecord`
        The frame.
    target_id : `str`
        The target the frame belongs to.
    run_id : `str`
        The run the rows belong to.
    job_id : `str` or `None`
        The job, if any.
    measured_at : `datetime`
        When the stars were measured (with a time zone).
    capture_setting_id : `int` or `None`
        The frame's capture setting row.

    Returns
    -------
    measurements : `list` [`QualityMeasurement`]
        The star width and elongation rows.
    """
    context = _Context(
        frame=frame,
        target_id=target_id,
        run_id=run_id,
        job_id=job_id,
        measured_at=measured_at,
        capture_setting_id=capture_setting_id,
        path=frame.path,
    )
    _emit_star_shape_measurements(context, star_shapes)
    return context.measurements


def _emit_synthetic_notice(context: _Context, header: fits.Header) -> None:
    """Add a warning when the header says the frame was drawn, not taken.

    A frame whose header card ``SYNTHETC`` is true came from a camera
    simulator. Its noise, sky brightness and depth values do not describe a
    real sky, so a notice row is stored that a job lists with its warnings.

    Parameters
    ----------
    context : `_Context`
        The measurement under way.
    header : `astropy.io.fits.Header`
        The header of the frame's pixels.
    """
    if not header_card_is_true(header.get(SYNTHETIC_FRAME_KEYWORD, False)):
        return
    pipeline_context = PipelineRunContext(
        target_id=context.target_id,
        pipeline_name=Checkpoint.FRAME.value,
        pipeline_version=FRAME_PIPELINE_VERSION,
        run_id=context.run_id,
        job_id=context.job_id,
        measured_at=context.measured_at,
    )
    context.measurements.append(
        notice_measurement(
            FRAME_NOTICE_CHECKS[0],
            1.0,
            pipeline_context,
            frame_subject(
                context.path,
                context.target_id,
                context.frame.capture._started_unix,
                capture_setting_id=context.capture_setting_id,
            ),
            SYNTHETIC_FRAME_REASON,
        )
    )


def frame_zero_fraction(planes: list[tuple[str | None, np.ndarray]]) -> float:
    """Measure the fraction of a frame's pixels that are exactly zero.

    Parameters
    ----------
    planes : `list` of `tuple`
        The planes from `_read_planes`.

    Returns
    -------
    zero_fraction : `float`
        The share of all pixels, over every plane, at exactly zero. A frame
        cut off at zero has many; a frame with sky well above the offset has
        none.
    """
    total = sum(plane.size for _, plane in planes)
    zeros = sum(int(np.count_nonzero(plane == 0)) for _, plane in planes)
    return zeros / total if total else 0.0


def _emit_sensor_temperature(context: _Context) -> None:
    """Emit the sensor temperature from the frame record.

    Parameters
    ----------
    context : `_Context`
        The measurement under way.
    """
    value = context.frame.capture.sensor_temperature_c
    context.add(
        FRAME_SENSOR_TEMPERATURE,
        value=value,
        reason=""
        if value is not None
        else "the frame record has no sensor temperature (header card CCD-TEMP)",
    )


def _clipped_median(plane: np.ndarray) -> float:
    """Give the sigma-clipped median of a plane, as the background metric does.

    Parameters
    ----------
    plane : `numpy.ndarray`
        The pixels.

    Returns
    -------
    median : `float`
        The median after clipping at 3 sigma (astropy's default 5 passes).
    """
    _, median, _ = sigma_clipped_stats(plane, sigma=3.0)
    return float(median)


# The clipping of the sky and bias estimator. 3 sigma and astropy's default
# of up to 5 passes are the same as the background metric's, so the two
# estimators differ only in the statistic taken from the clipped pixels (mean,
# not median).
SKY_CLIP_SIGMA = TunedParameter(
    name="shared.sky_clip_sigma",
    default=3.0,
    unit="sigma",
    description="Clipping level used when measuring the sky background of a frame.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="STK-D43",
)


def measure_clipped_mean_adu(plane: np.ndarray) -> float:
    """Give the sigma-clipped mean of a plane, for the sky and the bias level.

    The sky in electrons and the bias level are both found with this one
    estimator, so they cancel each other's bias. The mean is used, not the
    median, because the stored values are whole steps. A 14-bit sensor such as
    the ASI 533 writes its values in steps of 4 ADU, and the median of such a
    plane takes only a few values: on 61 real M 57 frames the clipped median
    took 13 different values (792 to 952 ADU, in steps of 4), so the sky in
    electrons moved in steps of 4 ADU times the gain. The mean of millions of
    pixels varies smoothly. Clipping at `SKY_CLIP_SIGMA` sigma (up to 5 passes)
    removes stars and hot pixels, which a plain mean would not.

    Parameters
    ----------
    plane : `numpy.ndarray`
        The pixels.

    Returns
    -------
    mean_adu : `float`
        The mean of the pixels left after sigma clipping.
    """
    mean, _, _ = sigma_clipped_stats(plane, sigma=resolve(SKY_CLIP_SIGMA).value)
    return float(mean)


def _emit_background_and_saturation(
    context: _Context, collapsed: np.ndarray, camera_profile: CameraProfile | None
) -> float:
    """Emit the background level and saturated fraction of the collapsed frame.

    The background is the sigma-clipped median at 3 sigma of every pixel,
    applied to the pixels already in memory so the file is not read again. For
    a raw color mosaic this mixes the color pixels, which is not the estimator
    of `measure_frame_background_level` (it uses 2 x 2 super-pixels for the
    stacking check's own level); the two numbers are not compared.

    Parameters
    ----------
    context : `_Context`
        The measurement under way.
    collapsed : `numpy.ndarray`
        The frame with its color planes averaged to one.
    camera_profile : `CameraProfile` or `None`
        The camera's profile, for the saturation threshold.

    Returns
    -------
    background_adu : `float`
        The collapsed frame's background, for the sky metrics of a
        single-plane frame.
    """
    background_adu = _clipped_median(collapsed)
    context.add(FRAME_BACKGROUND_LEVEL, value=background_adu)
    if camera_profile is None:
        context.add(
            FRAME_SATURATED_PIXEL_FRACTION,
            reason="no camera profile was given, so the saturation level is unknown",
        )
    else:
        threshold = float(camera_profile.pixel_saturation_level_adu.value)
        context.add(
            FRAME_SATURATED_PIXEL_FRACTION,
            value=compute_saturated_pixel_fraction(collapsed, threshold),
            reason=f"{camera_profile.camera_name} profile saturation level {threshold:g} ADU",
        )
    return background_adu
