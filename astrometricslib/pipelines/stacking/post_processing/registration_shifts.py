"""Measures how the pointing drifted between exposures.

Siril lines every frame up with one reference frame and saves, for each frame,
the transform that moves it onto the reference. Where the transform puts the
middle of the frame says where the telescope pointed, in pixels, compared with
the reference.

The drift is the slow, steady walk of the pointing through a night, found as
the slope of a straight line fitted to each night's pointings against time. Its
direction matters for the walking-noise measurement (`half_pattern.py`): a
pattern fixed on the sensor is smeared along the direction in which the
pointing moves. A frame more than `MAXIMUM_PLAUSIBLE_STEP_PX` from the line is
not a pointing (DSLR groups of some targets carry transforms thousands of
pixels long), and it is left out.

Pointings are given at the middle of the image, not at the corner that
Siril's matrix writes down. When a frame is turned by a small angle, the
corner moves by the angle times the distance to the middle (a turn of 0.01
degree moves a corner by 0.26 pixel), and that part is not a pointing change.
When the image size is unknown, the corner shift is used.

Directions are in array coordinates: the angle runs from the column axis
toward the row axis, in degrees, and a direction is an axis (0 up to, but not
including, 180 degrees), because the sign of a drift does not matter for a
smear.
"""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.shared.registration_record import (
    HOMOGRAPHY_LENGTH,
    RegistrationRecord,
)
from astrometricslib.utilities.observing_night import observing_night_id

# A step longer than this is not a dither. The survey of the stored shifts
# (2026-10-23) found real dithers and drifts of at most a few pixels (the
# largest ZWO dither median is 2.5 px) and found DSLR groups carrying 5,000 to
# 7,400 px "shifts" that come from the debayered, differently sized frames and
# not from pointing. 50 px sits between the two with a wide margin on both
# sides. A frame farther than this from the drift line is not used.
MAXIMUM_PLAUSIBLE_STEP_PX = TunedParameter(
    name="stacking.maximum_plausible_step_px",
    default=50.0,
    unit="pixels",
    description="Farthest a frame may lie from the drift line and still be a pointing.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="STK-44",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 57", "stored shifts of 40 library targets"),
)

# The robust drift line takes the median slope over all pairs of frames of a
# night. A night of n frames has n (n - 1) / 2 pairs; above this many pairs
# (448 frames) a fixed random sample of this size is used instead, which
# bounds the memory (a few arrays of this length) and the time. The median of
# 100,000 slopes is within a few percent of the median of all of them.
MAXIMUM_SLOPE_PAIRS = 100_000
SLOPE_SAMPLE_SEED = 20261024

# Fewest frames of one night for a straight-line fit of its pointings. A line
# has two parameters for each of the two coordinates, so 5 frames leave 3
# degrees of freedom for the scatter used in the significance test.
MINIMUM_FRAMES_FOR_DRIFT_FIT = TunedParameter(
    name="stacking.minimum_frames_for_drift_fit",
    default=5,
    unit="frames",
    description="Fewest frames of one night for a straight-line fit of its pointings.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="STK-D51",
)

# A night's drift counts only when its length (slope) is at least this many
# times the standard error of the slope. The same 3 sigma that
# `stack_noise.ROTATION_SIGNIFICANCE` uses.
DRIFT_SIGNIFICANCE = TunedParameter(
    name="stacking.drift_significance",
    default=3.0,
    unit="× standard error",
    description="How many standard errors of the slope a night's drift must exceed to count.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="STK-D51",
)

# The axes of the nights must agree at least this well for one axis to be
# named. The agreement is the length of the mean of the unit vectors at twice
# each axis angle: 1 when all axes are the same, 0 when they point every way.
# 0.5 is where the axes are spread over about +-30 degrees.
MINIMUM_AXIS_AGREEMENT = TunedParameter(
    name="stacking.minimum_axis_agreement",
    default=0.5,
    unit="fraction",
    description="Least agreement between the nights' drift axes for one axis to be named.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-D51",
)

SECONDS_PER_HOUR = 3600.0

# The third row of a registration transform is (0, 0, 1) for a shift, a turn
# and a stretch, and differs from it only slightly for a perspective term. A
# divisor smaller than this is not a transform of an image.
MINIMUM_HOMOGRAPHY_SCALE = 1e-9


@dataclass(frozen=True)
class FrameShift:
    """Where one exposure pointed, compared with the registration reference.

    Parameters
    ----------
    path : `str`
        The frame file.
    timestamp : `float`
        The start of the exposure, in seconds since the Unix epoch.
    night : `str`
        The observing night the exposure belongs to.
    column_px : `float`
        The shift along the columns, in pixels (positive toward larger column
        numbers).
    row_px : `float`
        The shift along the rows, in pixels (positive toward larger row
        numbers). Siril counts its y axis up from the last row, so this is the
        negative of the matrix's y shift.
    """

    path: str
    timestamp: float
    night: str
    column_px: float
    row_px: float


@dataclass(frozen=True)
class ShiftSeries:
    """The pointings of the registered frames of a stack.

    Parameters
    ----------
    shifts : `tuple` of `FrameShift`
        One entry for each registered frame that has a capture time, in the
        order given.
    at_image_center : `bool`
        Whether each shift is the shift of the middle of the image (`True`) or
        the corner shift that Siril's matrix writes down (`False`, when the
        image size was unknown).
    frames_without_time : `int`
        How many registered frames were left out for lack of a capture time.
    """

    shifts: tuple[FrameShift, ...]
    at_image_center: bool
    frames_without_time: int = 0


@dataclass(frozen=True)
class NightDrift:
    """The straight line fitted to one night's pointings.

    Parameters
    ----------
    night : `str`
        The observing night.
    frame_count : `int`
        Frames in the fit (those within `MAXIMUM_PLAUSIBLE_STEP_PX` of the
        line).
    column_rate_px_per_hour, row_rate_px_per_hour : `float`
        The slope of the shift along the columns and along the rows.
    rate_px_per_hour : `float`
        The length of the slope.
    rate_error_px_per_hour : `float`
        The standard error of the length (the two slopes' errors added in
        quadrature).
    significant : `bool`
        Whether the length is at least `DRIFT_SIGNIFICANCE` times its error.
    """

    night: str
    frame_count: int
    column_rate_px_per_hour: float
    row_rate_px_per_hour: float
    rate_px_per_hour: float
    rate_error_px_per_hour: float
    significant: bool


@dataclass(frozen=True)
class DriftSummary:
    """The steady walk of the pointing through the nights of a stack.

    Parameters
    ----------
    direction_deg : `float` or `None`
        The drift axis, 0 up to but not including 180 degrees from the column
        axis toward the row axis; `None` with the reason in `direction_reason`.
    direction_reason : `str`
        Why there is no axis.
    extent_px : `float` or `None`
        The longest, over the significant nights, of the range the pointings
        cover along the axis.
    nights : `tuple` of `NightDrift`
        The fit of each night that had enough frames.
    """

    direction_deg: float | None
    direction_reason: str
    extent_px: float | None
    nights: tuple[NightDrift, ...] = field(default_factory=tuple)


def _shift_at(homography: Sequence[float], x_px: float, y_px: float) -> tuple[float, float]:
    """Find where a transform puts a point and how far that is from the point.

    Parameters
    ----------
    homography : `Sequence` [`float`]
        The nine numbers of Siril's 3 x 3 transform, in row order.
    x_px, y_px : `float`
        The point, in Siril's image coordinates.

    Returns
    -------
    shift : `tuple` [`float`, `float`]
        The (x, y) shift in pixels. NaN when the transform sends the point
        to infinity.
    """
    h00, h01, h02, h10, h11, h12, h20, h21, h22 = (float(value) for value in homography[:9])
    scale = h20 * x_px + h21 * y_px + h22
    if not math.isfinite(scale) or abs(scale) < MINIMUM_HOMOGRAPHY_SCALE:
        return math.nan, math.nan
    return (h00 * x_px + h01 * y_px + h02) / scale - x_px, (h10 * x_px + h11 * y_px + h12) / scale - y_px


def shifts_from_registration(
    paths: Sequence[str],
    homographies: Sequence[Sequence[float]],
    included: Sequence[bool],
    timestamps: Mapping[str, float | None],
    image_size: tuple[int, int] | None,
) -> ShiftSeries:
    """Turn Siril's transforms into the pointing of each registered frame.

    Parameters
    ----------
    paths : `Sequence` [`str`]
        The frame files in Siril's order.
    homographies : `Sequence` [`Sequence` [`float`]]
        For each frame, the nine numbers of its transform.
    included : `Sequence` [`bool`]
        For each frame, `False` when Siril could not register it. An empty
        sequence, or one of another length, counts every frame as registered.
    timestamps : `Mapping` [`str`, `float` or `None`]
        The capture time of each frame by path.
    image_size : `tuple` [`int`, `int`] or `None`
        The (width, height) in pixels of the frames Siril registered, or
        `None` when unknown (the shift is then taken at the corner).

    Returns
    -------
    series : `ShiftSeries`
        The pointings, in the order of ``paths``.
    """
    flags = list(included) if len(included) == len(paths) else [True] * len(paths)
    if image_size is not None:
        center_x, center_y = image_size[0] / 2.0, image_size[1] / 2.0
    else:
        center_x = center_y = 0.0
    shifts: list[FrameShift] = []
    without_time = 0
    for path, homography, flag in zip(paths, homographies, flags, strict=True):
        if flag is False or len(homography) < HOMOGRAPHY_LENGTH:
            continue
        timestamp = timestamps.get(path)
        if timestamp is None:
            without_time += 1
            continue
        x_shift, y_shift = _shift_at(homography, center_x, center_y)
        if not (math.isfinite(x_shift) and math.isfinite(y_shift)):
            continue
        shifts.append(
            FrameShift(
                path=path,
                timestamp=float(timestamp),
                night=observing_night_id(float(timestamp)),
                column_px=x_shift,
                row_px=-y_shift,
            )
        )
    return ShiftSeries(tuple(shifts), image_size is not None, without_time)


def _by_night(series: ShiftSeries) -> dict[str, list[FrameShift]]:
    """Group the pointings by observing night, each night in time order.

    Parameters
    ----------
    series : `ShiftSeries`
        The pointings.

    Returns
    -------
    nights : `dict` [`str`, `list` of `FrameShift`]
        The nights in time order of their first exposure.
    """
    ordered = sorted(series.shifts, key=lambda shift: (shift.timestamp, shift.path))
    nights: dict[str, list[FrameShift]] = {}
    for shift in ordered:
        nights.setdefault(shift.night, []).append(shift)
    return nights


def _fit_line(times: np.ndarray, values: np.ndarray) -> tuple[float, float, np.ndarray]:
    """Fit a straight line to values against time.

    Parameters
    ----------
    times : `numpy.ndarray`
        The times in hours.
    values : `numpy.ndarray`
        The values.

    Returns
    -------
    slope, intercept : `float`
        The line's slope (per hour) and its value at time 0.
    residuals : `numpy.ndarray`
        The values minus the line.
    """
    slope, intercept = np.polyfit(times, values, 1)
    return float(slope), float(intercept), values - (slope * times + intercept)


def _night_arrays(frames: Sequence[FrameShift]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Give a night's times (hours from its first frame) and pointings.

    Parameters
    ----------
    frames : `Sequence` of `FrameShift`
        One night's pointings in time order.

    Returns
    -------
    times, columns, rows : `numpy.ndarray`
        The times in hours and the two shifts in pixels.
    """
    first = frames[0].timestamp
    times = np.array([(frame.timestamp - first) / SECONDS_PER_HOUR for frame in frames])
    columns = np.array([frame.column_px for frame in frames])
    rows = np.array([frame.row_px for frame in frames])
    return times, columns, rows


def _robust_residuals(times: np.ndarray, values: np.ndarray) -> np.ndarray:
    """Give the residuals of a straight line that a few bad points cannot tilt.

    The slope is the median of the slopes between pairs of points with
    different times (the Theil-Sen line) and the intercept is the median of
    the values minus the slope times the time. A straight least-squares line
    would be pulled toward a point thousands of pixels away and would put the
    good points far from it. All pairs are used up to `MAXIMUM_SLOPE_PAIRS`
    of them; a longer night uses a fixed random sample of that many pairs, so
    the memory and the time stay bounded.

    Parameters
    ----------
    times : `numpy.ndarray`
        The times in hours.
    values : `numpy.ndarray`
        The values.

    Returns
    -------
    residuals : `numpy.ndarray`
        The values minus the line.
    """
    count = times.size
    if count * (count - 1) // 2 <= MAXIMUM_SLOPE_PAIRS:
        first, second = np.triu_indices(count, k=1)
    else:
        generator = np.random.default_rng(SLOPE_SAMPLE_SEED)
        first = generator.integers(0, count, size=MAXIMUM_SLOPE_PAIRS)
        second = generator.integers(0, count, size=MAXIMUM_SLOPE_PAIRS)
    separation = times[second] - times[first]
    usable = np.abs(separation) > 0.0
    slope = float(np.median((values[second] - values[first])[usable] / separation[usable]))
    intercept = float(np.median(values - slope * times))
    return values - (slope * times + intercept)


def _fit_night(
    frames: Sequence[FrameShift],
) -> tuple[NightDrift, np.ndarray, np.ndarray, list[FrameShift]] | None:
    """Fit one night's pointings with a straight line, dropping far outliers.

    A frame more than `MAXIMUM_PLAUSIBLE_STEP_PX` from the robust line
    (`_robust_residuals`) is left out, and the line is then fitted by least
    squares to the frames that remain.

    Parameters
    ----------
    frames : `Sequence` of `FrameShift`
        One night's pointings in time order.

    Returns
    -------
    fit : `tuple` or `None`
        The night's `NightDrift`, the residuals along the columns and along
        the rows of the frames kept, and those frames; `None` when fewer than
        `MINIMUM_FRAMES_FOR_DRIFT_FIT` frames remain or the exposures all
        start at one moment.
    """
    minimum_frames_for_drift_fit = resolve(MINIMUM_FRAMES_FOR_DRIFT_FIT).value
    maximum_plausible_step_px = resolve(MAXIMUM_PLAUSIBLE_STEP_PX).value
    kept = list(frames)
    if len(kept) < minimum_frames_for_drift_fit:
        return None
    times, columns, rows = _night_arrays(kept)
    if np.ptp(times) <= 0.0:
        return None
    distance = np.hypot(_robust_residuals(times, columns), _robust_residuals(times, rows))
    kept = [frame for frame, near in zip(kept, distance <= maximum_plausible_step_px, strict=True) if near]
    if len(kept) < minimum_frames_for_drift_fit:
        return None
    times, columns, rows = _night_arrays(kept)
    if np.ptp(times) <= 0.0:
        return None
    column_slope, _, column_residuals = _fit_line(times, columns)
    row_slope, _, row_residuals = _fit_line(times, rows)
    degrees_of_freedom = len(kept) - 2
    spread_squared = float(np.sum((times - times.mean()) ** 2))
    column_error = math.sqrt(float(np.sum(column_residuals**2)) / degrees_of_freedom / spread_squared)
    row_error = math.sqrt(float(np.sum(row_residuals**2)) / degrees_of_freedom / spread_squared)
    rate = math.hypot(column_slope, row_slope)
    # The error of the length: the slope's error along the drift axis, which
    # is the two errors weighted by the axis. For a drift along one coordinate
    # it is that coordinate's error.
    if rate > 0.0:
        error = math.hypot(column_slope * column_error, row_slope * row_error) / rate
    else:
        error = math.hypot(column_error, row_error)
    drift = NightDrift(
        night=kept[0].night,
        frame_count=len(kept),
        column_rate_px_per_hour=column_slope,
        row_rate_px_per_hour=row_slope,
        rate_px_per_hour=rate,
        rate_error_px_per_hour=error,
        significant=rate > 0.0 and rate >= resolve(DRIFT_SIGNIFICANCE).value * error,
    )
    return drift, column_residuals, row_residuals, kept


_NightFit = tuple[NightDrift, np.ndarray, np.ndarray, list[FrameShift]]


def fit_nights(series: ShiftSeries) -> list[_NightFit]:
    """Fit a straight line to the pointings of each night.

    Parameters
    ----------
    series : `ShiftSeries`
        The pointings of the registered frames.

    Returns
    -------
    fits : `list` of `tuple`
        For each night that `_fit_night` could fit, in time order: its
        `NightDrift`, the residuals along the columns and along the rows, and
        the frames kept.
    """
    return [fit for fit in (_fit_night(frames) for frames in _by_night(series).values()) if fit is not None]


def drift_summary(series: ShiftSeries) -> DriftSummary:
    """Measure the steady walk of the pointing through the nights of a stack.

    Each night with `MINIMUM_FRAMES_FOR_DRIFT_FIT` or more frames is fitted
    with a straight line (`_fit_night`). The axis and the extent come only
    from nights whose drift is at least `DRIFT_SIGNIFICANCE` times its error,
    because the axis of a drift that is lost in the noise is chosen by the
    noise. The nights' axes are averaged on twice their angle (so an axis and
    its opposite agree), weighted by frame count.

    Parameters
    ----------
    series : `ShiftSeries`
        The pointings of the registered frames.

    Returns
    -------
    summary : `DriftSummary`
        The axis and extent, each `None` (with a reason for the axis) when it
        cannot be named.
    """
    minimum_axis_agreement = resolve(MINIMUM_AXIS_AGREEMENT).value
    drift_significance = resolve(DRIFT_SIGNIFICANCE).value
    fits = fit_nights(series)
    if not fits:
        reason = (
            f"no night has {resolve(MINIMUM_FRAMES_FOR_DRIFT_FIT).value} registered frames "
            "that a straight line fits"
        )
        return DriftSummary(None, reason, None)
    nights = tuple(fit[0] for fit in fits)
    significant = [fit for fit in fits if fit[0].significant]
    if not significant:
        return DriftSummary(
            None,
            f"no night drifts by {drift_significance:.0f} times the scatter of its own straight-line fit, "
            "so the axis would be set by noise",
            None,
            nights,
        )
    angles = np.array([
        math.atan2(fit[0].row_rate_px_per_hour, fit[0].column_rate_px_per_hour) for fit in significant
    ])
    significant_weights = np.array([fit[0].frame_count for fit in significant], dtype=float)
    mean_vector = np.sum(significant_weights * np.exp(2j * angles)) / significant_weights.sum()
    agreement = float(abs(mean_vector))
    if agreement < minimum_axis_agreement:
        return DriftSummary(
            None,
            f"the drift axes of the nights disagree (agreement {agreement:.2f}, below "
            f"{minimum_axis_agreement:.1f}), so no one axis names the smear",
            None,
            nights,
        )
    axis = 0.5 * math.atan2(mean_vector.imag, mean_vector.real)
    direction_deg = math.degrees(axis) % 180.0
    unit_column, unit_row = math.cos(axis), math.sin(axis)
    extents = []
    for _, _, _, kept in significant:
        along = [frame.column_px * unit_column + frame.row_px * unit_row for frame in kept]
        extents.append(max(along) - min(along))
    return DriftSummary(direction_deg, "", float(max(extents)), nights)


def drift_of_runs(
    records: Sequence[RegistrationRecord | None],
    timestamps: Mapping[str, float | None],
    image_size: tuple[int, int] | None,
) -> DriftSummary:
    """Measure the drift over the frames of several runs on one reference.

    The two half stacks of the half-stack difference job are two runs that
    share one registration reference, so their transforms are all relative to
    the same frame. A frame that is in more than one run (the reference frame)
    is counted once.

    Parameters
    ----------
    records : `Sequence` of `RegistrationRecord` or `None`
        Siril's registration of each run.
    timestamps : `Mapping` [`str`, `float` or `None`]
        The capture time of each frame by path.
    image_size : `tuple` [`int`, `int`] or `None`
        The (width, height) of the registered frames.

    Returns
    -------
    summary : `DriftSummary`
        The drift of the frames of all the runs together. A run with no
        record adds no frame.
    """
    paths: list[str] = []
    homographies: list[Sequence[float]] = []
    included: list[bool] = []
    seen: set[str] = set()
    for record in records:
        if record is None:
            continue
        for path, homography, flag in zip(
            record.light_paths, record.homographies, record.included, strict=True
        ):
            if path in seen:
                continue
            seen.add(path)
            paths.append(path)
            homographies.append(homography)
            included.append(flag)
    return drift_summary(shifts_from_registration(paths, homographies, included, timestamps, image_size))
