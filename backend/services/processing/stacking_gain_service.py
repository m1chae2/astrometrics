"""Purpose: Say whether more frames still help a target's stack.

Description: The Data tab of the Image Processing Display shows a chart of
how clear faint stars are against the number of frames in the stack, with one
sentence about what one more hour gives.

* ``processing:stacking_gain`` answers at once, from stored numbers only. The
  forecast curve is the library's
  (``processing.stacking.predict_signal_to_noise``), and so is the rule for
  when more time is worth it (the ``more_time_helps`` of ``check_frames``),
  which the suggestions use too, so both give the same number. Nothing is
  stacked and no frame is read.
* ``processing:measure_stacking_gain`` measures the curve from the frames
  themselves (``processing.stacking.measure_noise_curve``). That takes
  minutes, so it runs as a background job. The result is kept in the app's
  data folder, not in the library, with the identity of the stack it was made
  for. It is shown until the stack changes.

Color stacks and spectra show nothing: the measurement works only for one-color
images.
"""

import json
import logging
import math
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from astropy.io import fits
from pydantic import BaseModel, Field

from astrometricslib import PlannedExposures
from astrometricslib.drivers import existing_stack_path
from astrometricslib.exceptions import InvalidArgumentError
from astrometricslib.jobs import RunAbandonment, bind_abandonment, get_current_job
from astrometricslib.parameters import TunedParameter, collect_parameters, resolve_parameter
from backend.services.data.stack_kinds import find_stack, is_spectrum, known_configurations
from backend.services.processing.stack_review_service import (
    DEFAULT_WAIT_SECONDS,
    StackReviewStart,
    start_review_job,
)
from backend.services.subject_resolver import SubjectResolver

logger = logging.getLogger(__name__)

#: The exposure of "one more hour", in seconds.
HOUR_S = 3600.0

#: The x axis counts "frames stacked" when the usual frame length holds at
#: least this share of the exposure, and else "exposure, in frames".
ONE_LENGTH_SHARE = 0.9

#: The fewest frames the library can measure a curve from.
MINIMUM_MEASURED_FRAMES = 4

#: The chart reaches this many times today's frames, or more to show the
#: "worth it" mark, but never more than `MOST_OF_TODAY` times.
LEAST_OF_TODAY = 2.5
MOST_OF_TODAY = 5.0

#: The points of the drawn lines.
_LINE_POINTS = 30

#: A search for the "worth it" point stops here, in seconds of exposure.
_SEARCH_LIMIT_S = 1000 * HOUR_S

#: The library's limit for one more hour being worth it, by its name.
_WORTH_IT_PARAMETER = "stacking.worth_it_gain_per_hour"

_FRAMES_STACKED_METRIC = "stacking.frames_stacked_count"
_FRAME_WEIGHT_METRIC = "stacking.frame_weight"

#: The file in the app's data folder that keeps the measured curves.
MEASUREMENT_FILE_NAME = "stacking_gain_curves.json"


class StackingGainPoint(BaseModel):
    """One point of the chart.

    Attributes
    ----------
    frames : `float`
        The exposure, counted in frames of the stack's usual length.
    signal_to_noise : `float`
        How clear faint stars are, as a multiple of today's stack (1 is
        today).
    error : `float` or `None`
        One standard deviation, for a measured point.
    """

    frames: float
    signal_to_noise: float
    error: float | None = None


class StackingGainChart(BaseModel):
    """What the chart draws. The words come with it.

    Attributes
    ----------
    x_label, y_label : `str`
        The axis titles.
    x_max : `float`
        The right end of the chart, in frames.
    ideal_label, forecast_label, measured_label : `str`
        The names of the lines.
    now_label, worth_it_label : `str`
        The names of the marks.
    now : `StackingGainPoint`
        Today's stack.
    worth_it : `StackingGainPoint` or `None`
        From here on, one more hour makes faint stars less than 5% clearer.
        Left of today's point when that is already so. `None` when the point is
        beyond the chart.
    ideal : `list` [`StackingGainPoint`]
        If all noise averaged away. Empty when it would be the same as the
        forecast.
    forecast : `list` [`StackingGainPoint`]
        The forecast from stored numbers.
    measured : `list` [`StackingGainPoint`]
        The curve measured from the frames. Empty until it is measured.
    """

    x_label: str
    y_label: str
    x_max: float
    ideal_label: str
    forecast_label: str
    measured_label: str
    now_label: str
    worth_it_label: str
    now: StackingGainPoint
    worth_it: StackingGainPoint | None = None
    ideal: list[StackingGainPoint] = Field(default_factory=list)
    forecast: list[StackingGainPoint] = Field(default_factory=list)
    measured: list[StackingGainPoint] = Field(default_factory=list)


class StackingGain(BaseModel):
    """Whether more frames still help one stack.

    Attributes
    ----------
    target_id : `str`
        The target.
    stack_path : `str`
        The stack's file.
    sentence : `str`
        What to say above the chart, or why there is no chart. Empty for a
        stack that shows nothing at all, such as a color picture or a
        spectrum.
    chart : `StackingGainChart` or `None`
        What to draw.
    can_measure : `bool`
        Whether the Measure button is offered.
    running_job_id : `str` or `None`
        The job that is measuring this stack now.
    measured_sentence : `str`
        Said below the chart when the measurement shows clearly less gain than
        the forecast. Empty otherwise.
    notes : `list` [`str`]
        What the measurement left out or could only roughly fit.
    """

    target_id: str
    stack_path: str
    sentence: str = ""
    chart: StackingGainChart | None = None
    can_measure: bool = False
    running_job_id: str | None = None
    measured_sentence: str = ""
    notes: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class _RunningMeasurement:
    """One measurement of this process that runs now.

    Parameters
    ----------
    stack_key : `str`
        The stack it measures.
    abandonment : `RunAbandonment`
        The switch that gives up on it.
    """

    stack_key: str
    abandonment: RunAbandonment


# The measurements running in this process, by job id.
_running: dict[str, _RunningMeasurement] = {}
_running_lock = threading.Lock()


def is_measurement_job_running(job_id: str) -> bool:
    """Say whether a job is a measurement running in this process.

    Parameters
    ----------
    job_id : `str`
        The job.

    Returns
    -------
    running : `bool`
        `True` if so.
    """
    with _running_lock:
        return job_id in _running


def abandon_measurement_job(job_id: str) -> bool:
    """Give up on a running measurement of this process.

    Parameters
    ----------
    job_id : `str`
        The job.

    Returns
    -------
    abandoned : `bool`
        `True` if the job was running in this process.
    """
    with _running_lock:
        running = _running.get(job_id)
    if running is None:
        return False
    running.abandonment.abandon()
    return True


def _running_job_of(stack_key: str) -> str | None:
    """Give the job that measures a stack now.

    Returns
    -------
    job_id : `str` or `None`
        The job, or `None` when none runs.
    """
    with _running_lock:
        return next((job_id for job_id, run in _running.items() if run.stack_key == stack_key), None)


class _MeasuredCurves:
    """The measured curves, kept in one small file of the app.

    Parameters
    ----------
    path : `pathlib.Path`
        The file.
    """

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()

    def _load(self) -> dict[str, Any]:
        """Read every stored curve.

        Returns
        -------
        curves : `dict` [`str`, `Any`]
            The curves by stack. Empty when the file is missing or damaged,
            because a curve can always be measured again.
        """
        try:
            return dict(json.loads(self._path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, TypeError) as error:
            logger.warning("Could not read the measured curves in %s: %s", self._path, error)
            return {}

    def read(self, identity: dict[str, Any]) -> dict[str, Any] | None:
        """Give the curve measured for exactly this stack.

        Parameters
        ----------
        identity : `dict` [`str`, `Any`]
            The stack's identity (`_identity`).

        Returns
        -------
        curve : `dict` [`str`, `Any`] or `None`
            The stored curve, or `None` when none was made for this stack as
            it is now.
        """
        with self._lock:
            stored = self._load().get(_key(identity))
        if not stored or stored.get("identity") != identity:
            return None
        return stored

    def write(self, identity: dict[str, Any], curve: dict[str, Any]) -> None:
        """Store the curve of one stack, over any older one.

        Parameters
        ----------
        identity : `dict` [`str`, `Any`]
            The stack's identity.
        curve : `dict` [`str`, `Any`]
            The curve.
        """
        with self._lock:
            curves = self._load()
            curves[_key(identity)] = {"identity": identity, **curve}
            temporary = self._path.with_suffix(".tmp")
            temporary.write_text(json.dumps(curves, indent=1), encoding="utf-8")
            os.replace(temporary, self._path)


def _identity(target_id: str, stack: Any) -> dict[str, Any]:
    """Say which stack this is, so a restack is told apart.

    Returns
    -------
    identity : `dict` [`str`, `Any`]
        The file, when it was made, the job that made it and its frames.
    """
    return {
        "target_id": target_id,
        "stacked_image": stack.stacked_image,
        "created_at": stack.created_at.isoformat() if stack.created_at else None,
        "job_id": stack.job_id,
        "frames_stacked": stack.frames_stacked,
    }


def _key(identity: dict[str, Any]) -> str:
    """Name a stack's place in the stored curves.

    Returns
    -------
    key : `str`
        The target and the file.
    """
    return f"{identity['target_id']}|{identity['stacked_image']}"


def _exposure_now_s(stacking: Any, target: Any, stack: Any) -> float | None:
    """Give the exposure the forecast counts for today's stack.

    Returns
    -------
    exposure_s : `float` or `None`
        In seconds, or `None` when the library has no forecast for the stack.
    """
    planned = PlannedExposures(
        count=1, exposure_s=HOUR_S, configuration_id=stack.configuration_id, filter=stack.filter
    )
    forecast = stacking.check_frames(target, planned=planned).forecast
    return None if forecast is None else forecast.exposure_s - HOUR_S


def _names(path: str, subject_id: str) -> bool:
    """Say whether a stored measurement is about a file.

    A subject id is the target's id and the file's place below the target's
    folder.

    Returns
    -------
    names : `bool`
        `True` if the file's path ends with that place.
    """
    below = subject_id.split("/", 1)[-1]
    return f"/{path.replace(os.sep, '/')}".endswith(f"/{below}")


def _stack_frames(astrometrics: Any, target: Any, stack: Any) -> list[Any]:
    """List the frames that are in a stack.

    The run that made the stack stored one weight for each frame it used.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The library.
    target : `Target`
        The target.
    stack : `Stack`
        The stack.

    Returns
    -------
    frames : `list` [`FrameRecord`]
        The target's records of those frames. Empty when they are not on
        record.
    """
    query = astrometrics.quality.records.query
    runs = {
        row.run_id
        for row in query(metric=_FRAMES_STACKED_METRIC, level="stack", target=target).items
        if _names(stack.stacked_image, row.subject.subject_id)
    }
    if not runs:
        return []
    subjects = [
        row.subject.subject_id
        for row in query(metric=_FRAME_WEIGHT_METRIC, level="frame", target=target).items
        if row.run_id in runs
    ]
    return [
        frame
        for frame in target.frames
        if frame.configuration_id == stack.configuration_id
        and any(_names(frame.path, subject) for subject in subjects)
    ]


def _usual_frame_s(frames: list[Any], stack: Any) -> float | None:
    """Give the frame length that holds most of a stack's exposure.

    Returns
    -------
    frame_s : `float` or `None`
        In seconds. Without frame records, the stack's mean frame length.
    """
    totals: dict[float, float] = {}
    for frame in frames:
        seconds = frame.capture.exposure_s
        if seconds:
            totals[seconds] = totals.get(seconds, 0.0) + seconds
    if totals:
        return max(totals, key=lambda seconds: (totals[seconds], seconds))
    if stack.exposure_s and stack.frames_stacked:
        return stack.exposure_s / stack.frames_stacked
    return None


def _can_be_measured(frames: list[Any]) -> bool:
    """Say whether a curve can be measured from the frames of a stack.

    The library measures the largest group of frames that share exposure,
    gain, offset and binning, and says how many it left out.

    Returns
    -------
    measurable : `bool`
        `True` when that group is large enough and every file is on disk.
    """
    groups: dict[tuple[Any, ...], int] = {}
    for frame in frames:
        capture = frame.capture
        key = (capture.exposure_s, capture.gain, capture.offset or 0, capture.binning)
        groups[key] = groups.get(key, 0) + 1
    return max(groups.values(), default=0) >= MINIMUM_MEASURED_FRAMES and all(
        os.path.isfile(frame.path) for frame in frames
    )


def _is_color_picture(path: str) -> bool:
    """Say whether a stack file holds a color picture.

    Returns
    -------
    is_color : `bool`
        `True` for a picture with color planes or a color filter pattern.
        `False` for a one-color picture or a file that cannot be read.
    """
    try:
        header = fits.getheader(path, memmap=False)
    except (OSError, ValueError) as error:
        logger.debug("Could not read the header of %s: %s", path, error)
        return False
    return header.get("NAXIS") == 3 or bool(str(header.get("BAYERPAT", "")).strip())


def _hour_still_helps(stacking: Any, target: Any, stack: Any, *, frames: int, frame_s: float) -> bool:
    """Say whether one more hour still helps after some more frames.

    The rule is the library's (``more_time_helps``), which the suggestions use
    too.

    Parameters
    ----------
    stacking : `Any`
        The library's stacking pipeline.
    target : `Target`
        The target.
    stack : `Stack`
        The stack, which has a setup and a filter.
    frames : `int`
        The frames added first. 0 asks about today's stack.
    frame_s : `float`
        The length of one frame, in seconds.

    Returns
    -------
    helps : `bool`
        `False` when the hour is not worth it.
    """
    # The library takes no empty plan, so today is asked with one second more.
    planned = PlannedExposures(
        count=frames or 1,
        exposure_s=frame_s if frames else 1.0,
        configuration_id=stack.configuration_id,
        filter=stack.filter,
    )
    forecast = stacking.check_frames(target, planned=planned).forecast
    return forecast is not None and forecast.more_time_helps is not False


def _worthwhile_frame_count(helps_after: Callable[[int], bool], frame_s: float) -> int | None:
    """Give the fewest more frames after which one more hour is not worth it.

    The gain of an hour only gets smaller as exposure is added, so the search
    doubles its step and then halves the gap. It is asked for a stack that an
    hour still helps today.

    Parameters
    ----------
    helps_after : `~collections.abc.Callable`
        Whether one more hour still helps after so many more frames.
    frame_s : `float`
        The length of one frame, in seconds.

    Returns
    -------
    frame_count : `int` or `None`
        At least 1. `None` when the end is not found.
    """
    low, high = 0, 1
    while helps_after(high):
        if high * frame_s > _SEARCH_LIMIT_S:
            return None
        low, high = high, high * 2
    while high - low > 1:
        middle = (low + high) // 2
        low, high = (middle, high) if helps_after(middle) else (low, middle)
    return high


@cache
def _worth_it_declaration() -> TunedParameter:
    """Find the library's "worth it" limit among its tuned parameters.

    Returns
    -------
    parameter : `TunedParameter`
        The declaration. It is looked up once.
    """
    return collect_parameters("astrometricslib").get(_WORTH_IT_PARAMETER)


def _passed_worth_it_s(predict: Callable[[list[float]], list[float]], now_s: float, frame_s: float) -> float:
    """Find the "worth it" point of a stack that is already past it.

    The library answers ``more_time_helps`` only for exposure that is added, so
    a point below today comes from its predicted curve and its limit.

    Parameters
    ----------
    predict : `~collections.abc.Callable`
        The signal-to-noise ratio at some total exposures.
    now_s : `float`
        Today's exposure, in seconds.
    frame_s : `float`
        The length of one frame, in seconds.

    Returns
    -------
    exposure_s : `float`
        The least exposure, in whole frames fewer than today's, from which one
        more hour is not worth it.
    """
    fewer = int((now_s - 1e-6) // frame_s)
    totals = [now_s - frames * frame_s for frames in range(fewer, -1, -1)]
    values = predict([*totals, *(total + HOUR_S for total in totals)])
    limit = float(resolve_parameter(_worth_it_declaration()).value)
    for total, before, after in zip(totals, values[: len(totals)], values[len(totals) :], strict=True):
        if after / before - 1.0 < limit:
            return total
    return now_s


def _duration_text(seconds: float) -> str:
    """Write a length of exposure as the app writes the length of a plan.

    Returns
    -------
    text : `str`
        Such as ``"35 min"``, ``"3 h"`` or ``"1 h 44 min"``.
    """
    minutes = max(1, math.floor(seconds / 60.0 + 0.5))
    if minutes < 60:
        return f"{minutes} min"
    hours, rest = divmod(minutes, 60)
    return f"{hours} h" if rest == 0 else f"{hours} h {rest} min"


def _sentence(hour_gain: float, added_worth_s: float | None, *, at_best: bool) -> str:
    """Write what one more hour gives, and how much more time is worth it.

    Parameters
    ----------
    hour_gain : `float`
        How much clearer one more hour makes faint stars: 0.07 is 7%.
    added_worth_s : `float` or `None`
        The exposure still worth adding, in seconds. 0 when more time barely
        helps, `None` when the end is not known.
    at_best : `bool`
        `True` when the stack's leftover noise is not known, so the numbers
        are the best case.

    Returns
    -------
    sentence : `str`
        One or two short sentences.
    """
    percent = math.floor(100.0 * hour_gain + 0.5)
    clearer = "less than 1%" if percent < 1 else f"{percent}%"
    lead = "At best, one" if at_best else "One"
    if added_worth_s == 0:
        hour = "at best, one" if at_best else "one"
        only = "" if percent < 1 else "only "
        return f"More time barely helps now: {hour} more hour makes faint stars {only}{clearer} clearer."
    first = f"{lead} more hour makes faint stars {clearer} clearer."
    if added_worth_s is None:
        return first
    then = " then" if at_best else ""
    return f"{first} About {_duration_text(added_worth_s)} more is{then} worth it."


def _measured_points(
    stored: dict[str, Any], predict: Callable[[list[float]], list[float]], frame_s: float
) -> list[StackingGainPoint]:
    """Place a measured curve on the chart's scale.

    The curve comes relative to its smallest stack. It is scaled so that its
    last point, which holds all the measured frames, sits on the forecast at
    that exposure. For a whole stack that is today, where both are 1.

    Returns
    -------
    points : `list` [`StackingGainPoint`]
        The points.
    """
    points = stored.get("points") or []
    if not points:
        return []
    last = points[-1]
    scale = predict([last["exposure_s"]])[0] / last["relative_signal_to_noise"]
    return [
        StackingGainPoint(
            frames=point["exposure_s"] / frame_s,
            signal_to_noise=point["relative_signal_to_noise"] * scale,
            error=None
            if point.get("relative_signal_to_noise_err") is None
            else point["relative_signal_to_noise_err"] * scale,
        )
        for point in points
    ]


def _measured_shows_less(stored: dict[str, Any], predict: Callable[[list[float]], list[float]]) -> bool:
    """Say whether the measured gain is clearly less than the forecast.

    The measurement gives what the last doubling of the frames gained. It is
    compared with the forecast over the same exposures.

    Parameters
    ----------
    stored : `dict` [`str`, `Any`]
        The stored curve.
    predict : `~collections.abc.Callable`
        The signal-to-noise ratio at some total exposures.

    Returns
    -------
    less : `bool`
        `True` when the forecast is above the measured gain by more than its
        error.
    """
    gain, error = stored.get("last_doubling_gain"), stored.get("last_doubling_gain_err")
    points = stored.get("points") or []
    if gain is None or not points:
        return False
    measured_s = points[-1]["exposure_s"]
    half, whole = predict([measured_s / 2.0, measured_s])
    return gain + (error or 0.0) < whole / half - 1.0


def _build_chart(
    predict: Callable[[list[float]], list[float]],
    *,
    now_s: float,
    frame_s: float,
    worth_s: float | None,
    noise_over_predicted: float | None,
    measured: list[StackingGainPoint],
    one_length: bool,
) -> StackingGainChart:
    """Put together the lines, the marks and the words of the chart.

    Parameters
    ----------
    predict : `~collections.abc.Callable`
        The signal-to-noise ratio at some total exposures.
    now_s : `float`
        Today's exposure, in seconds.
    frame_s : `float`
        The usual length of one frame, in seconds.
    worth_s : `float` or `None`
        The exposure from which an hour is not worth it.
    noise_over_predicted : `float` or `None`
        The stack's measured noise over its predicted noise.
    measured : `list` [`StackingGainPoint`]
        The measured curve, already on the chart's scale.
    one_length : `bool`
        `True` when nearly every frame has the usual length.

    Returns
    -------
    chart : `StackingGainChart`
        The chart.
    """
    now = now_s / frame_s
    worth = None if worth_s is None else worth_s / frame_s
    x_max = min(MOST_OF_TODAY * now, max(LEAST_OF_TODAY * now, 1.1 * (worth or 0.0)))
    if worth is not None and worth > x_max:
        worth = None
    # The places are closer together near 0, where the curves bend most.
    spread = [x_max * (step / _LINE_POINTS) ** 2 for step in range(_LINE_POINTS + 1)]
    marks = {1.0, now} | ({worth} if worth is not None else set())
    places = sorted(marks | {place for place in spread if place >= 1.0})
    line = [
        StackingGainPoint(frames=place, signal_to_noise=value)
        for place, value in zip(places, predict([place * frame_s for place in places]), strict=True)
    ]
    # With no leftover noise, the signal-to-noise ratio grows with the square
    # root of the exposure, and today's stack would be this many times clearer.
    ideal_now = noise_over_predicted or 0.0
    ideal = []
    if ideal_now > 1.0:
        ideal = [
            StackingGainPoint(frames=place, signal_to_noise=ideal_now * math.sqrt(place / now))
            for place in spread
        ]
    worth_point = None
    if worth is not None:
        worth_point = StackingGainPoint(frames=worth, signal_to_noise=predict([worth * frame_s])[0])
    x_label = f"Frames stacked ({frame_s:g} s each)" if one_length else f"Exposure, in {frame_s:g} s frames"
    return StackingGainChart(
        x_label=x_label,
        y_label="Signal/noise (today = 1)",
        x_max=x_max,
        ideal_label="Ideal: all noise averages away",
        forecast_label="Forecast, at best" if noise_over_predicted is None else "Forecast",
        measured_label="Measured",
        now_label="Now",
        worth_it_label="Worth it",
        now=StackingGainPoint(frames=now, signal_to_noise=1.0),
        worth_it=worth_point,
        ideal=ideal,
        forecast=line,
        measured=measured,
    )


class StackingGainService:
    """Say whether more frames help a stack, and measure it on request.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library, which does the work.
    data_folder : `pathlib.Path`
        The app's data folder, where measured curves are kept.
    wait_seconds : `float`, optional
        How long a start waits before it answers with the job id.
    """

    def __init__(
        self, astrometrics: Any, data_folder: Path, wait_seconds: float = DEFAULT_WAIT_SECONDS
    ) -> None:
        self._astrometrics = astrometrics
        self._subjects = SubjectResolver(astrometrics)
        self._curves = _MeasuredCurves(Path(data_folder) / MEASUREMENT_FILE_NAME)
        self._wait_seconds = wait_seconds

    def _stack_of(self, target: Any, stack_path: str) -> Any | None:
        """Find the one-color image stack behind a file.

        Returns
        -------
        stack : `Stack` or `None`
            The stack, or `None` when the file is no stack of the target, or
            a spectrum or a color picture, which show nothing.
        """
        stack = find_stack(target, stack_path)
        if stack is None:
            # An old record may name the place the stack was in before.
            get_stacks_path = getattr(getattr(self._astrometrics, "config", None), "get_stacks_path", None)
            folder = str(get_stacks_path()) if callable(get_stacks_path) else None
            stack = next(
                (
                    entry
                    for entry in target.stacks
                    if existing_stack_path(entry.stacked_image, folder) == stack_path
                ),
                None,
            )
        if stack is None or is_spectrum(stack, known_configurations(self._astrometrics)):
            return None
        return None if _is_color_picture(stack_path) else stack

    def get_stacking_gain(self, target_id: str, stack_path: str) -> StackingGain:
        """Say whether more frames still help one stack.

        Parameters
        ----------
        target_id : `str`
            The target.
        stack_path : `str`
            The stack's file.

        Returns
        -------
        gain : `StackingGain`
            The sentence and the chart, or the reason there is no chart.

        Notes
        -----
        A target that is not in the library raises the library's
        `NotFoundError`.
        """
        answer = StackingGain(target_id=target_id, stack_path=stack_path)
        target = self._subjects.target(target_id)
        stack = self._stack_of(target, stack_path)
        if stack is None:
            return answer
        again = "Stack the target again to see whether more frames help."
        if not stack.configuration_id or not stack.filter:
            answer.sentence = f"This stack does not say which equipment and filter made it. {again}"
            return answer
        stacking = self._astrometrics.processing.stacking
        now_s = _exposure_now_s(stacking, target, stack)
        if not now_s or now_s <= 0:
            answer.sentence = f"The exposure time of this stack is not known. {again}"
            return answer
        frames = _stack_frames(self._astrometrics, target, stack)
        frame_s = _usual_frame_s(frames, stack)
        if not frame_s:
            answer.sentence = f"The length of this stack's frames is not known. {again}"
            return answer

        def predict(exposures_s: list[float]) -> list[float] | None:
            """Ask the library for the forecast at some total exposures.

            Returns
            -------
            ratios : `list` [`float`] or `None`
                The ratios to today's stack.
            """
            return stacking.predict_signal_to_noise(
                target, exposures_s, configuration_id=stack.configuration_id, filter=stack.filter
            )

        def helps_after(more: int) -> bool:
            """Ask the library's rule after some more frames.

            Returns
            -------
            helps : `bool`
                Whether one more hour still helps then.
            """
            return _hour_still_helps(stacking, target, stack, frames=more, frame_s=frame_s)

        next_hour = predict([now_s + HOUR_S])
        if next_hour is None:
            answer.sentence = f"There is no forecast for this stack. {again}"
            return answer
        added_s: float | None
        worth_s: float | None
        if helps_after(0):
            count = _worthwhile_frame_count(helps_after, frame_s)
            added_s = None if count is None else count * frame_s
            worth_s = None if added_s is None else now_s + added_s
        else:
            added_s = 0.0
            worth_s = _passed_worth_it_s(predict, now_s, frame_s)
        noise_over_predicted = stack.quality.noise_over_predicted
        identity = _identity(target.id, stack)
        stored = self._curves.read(identity)
        usual_s = math.fsum(
            frame.capture.exposure_s for frame in frames if frame.capture.exposure_s == frame_s
        )
        answer.sentence = _sentence(next_hour[0] - 1.0, added_s, at_best=noise_over_predicted is None)
        answer.chart = _build_chart(
            predict,
            now_s=now_s,
            frame_s=frame_s,
            worth_s=worth_s,
            noise_over_predicted=noise_over_predicted,
            measured=_measured_points(stored, predict, frame_s) if stored else [],
            one_length=not frames or usual_s >= ONE_LENGTH_SHARE * now_s,
        )
        if stored:
            answer.notes = list(stored.get("notes") or [])
            if _measured_shows_less(stored, predict):
                answer.measured_sentence = (
                    "The measurement shows less gain from more frames than the forecast."
                )
        answer.running_job_id = _running_job_of(_key(identity))
        # The same frames give the same curve, so a stack is measured once.
        answer.can_measure = not stored and answer.running_job_id is None and _can_be_measured(frames)
        return answer

    def measure_stacking_gain(self, target_id: str, stack_path: str) -> StackReviewStart:
        """Measure the curve from the frames of one stack, as a job.

        Parameters
        ----------
        target_id : `str`
            The target.
        stack_path : `str`
            The stack's file.

        Returns
        -------
        reply : `StackReviewStart`
            The finished result, or the job to follow. ``processing:cancel``
            with its job id cancels it.

        Raises
        ------
        InvalidArgumentError
            If the stack cannot be measured: a color picture or a spectrum, or
            frames that are not on record or too few with the same settings.

        Notes
        -----
        The library keeps the target and its files as they are. Only the
        curve is kept, in the app's data folder.
        """
        target = self._subjects.target(target_id)
        stack = self._stack_of(target, stack_path)
        stacking = self._astrometrics.processing.stacking
        frames = _stack_frames(self._astrometrics, target, stack) if stack is not None else []
        if stack is None or not _can_be_measured(frames):
            raise InvalidArgumentError(
                f"This stack of {target.id} cannot be measured: its frames are not all on record and on "
                "disk, fewer than four share their camera settings, or it is not a one-color image.",
                details={"target_id": target.id, "stack_path": stack_path},
            )
        identity = _identity(target.id, stack)
        stack_key = _key(identity)
        if running := _running_job_of(stack_key):
            return StackReviewStart(status="running", job_id=running)

        def measure() -> Any:
            """Measure the curve and keep it, so that a cancel can stop it.

            Returns
            -------
            curve : `NoiseCurve`
                The library's curve.
            """
            job = get_current_job()
            job_id = job.job_id if job is not None else None
            abandonment = RunAbandonment()
            if job_id:
                with _running_lock:
                    _running[job_id] = _RunningMeasurement(stack_key, abandonment)
            try:
                with bind_abandonment(abandonment):
                    if job is not None:
                        job.stage(5, "Measuring how more frames help")
                    curve = stacking.measure_noise_curve(target, frames=frames)
                self._curves.write(
                    identity,
                    {
                        "points": [point.model_dump() for point in curve.points],
                        "notes": list(curve.notes),
                        "last_doubling_gain": curve.last_doubling_gain,
                        "last_doubling_gain_err": curve.last_doubling_gain_err,
                    },
                )
                if job is not None:
                    job.stage(95, "Measured how more frames help")
                return curve
            finally:
                if job_id:
                    with _running_lock:
                        _running.pop(job_id, None)

        return start_review_job(measure, self._wait_seconds, job_type="diagnostics", target_id=target.id)
