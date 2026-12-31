"""Purpose: Give the signal and exposure chart of a target's stack.

Description: The Data tab of the Image Processing Display shows how clear
faint stars are against the number of frames in the stack, with a mark at
today's stack and one at the target: the exposure from which one more hour
makes faint stars less than 5% clearer.

The vertical axis is the share of the most this target can reach: the
signal-to-noise ratio it would have with endless exposure, when the part of the
noise that stays is what the stack has now. With the noise of the stack
``r`` times the noise its frames predict, today's stack is at
``sqrt((r^2 - 1) / r^2)`` of it. With ``r`` not known, or not above 1, there is
no such limit, and the axis counts in multiples of today's stack.

``processing:stacking_gain`` answers at once, from stored numbers only. The
curve is the library's (``processing.stacking.predict_signal_to_noise``), and
so is the rule for the target (the ``more_time_helps`` of ``check_frames``),
which the suggestions use too, so both give the same number. Nothing is stacked
and no frame is read. Color stacks and spectra show nothing.
"""

import logging
import math
from collections.abc import Callable
from functools import cache
from typing import Any

from astropy.io import fits
from pydantic import BaseModel, Field

from astrometricslib import PlannedExposures
from astrometricslib.parameters import TunedParameter, collect_parameters, resolve_parameter
from backend.services.data.stack_kinds import is_spectrum, known_configurations
from backend.services.data.stack_pictures import frames_in_stack, stack_of_file
from backend.services.subject_resolver import SubjectResolver

logger = logging.getLogger(__name__)

#: The exposure of "one more hour", in seconds.
HOUR_S = 3600.0

#: The x axis counts "frames stacked" when the usual frame length holds at
#: least this share of the exposure, and else "exposure, in frames".
ONE_LENGTH_SHARE = 0.9

#: The chart reaches this many times today's frames, and past the target by
#: this share of it, so both marks stand clear of the right edge.
LEAST_OF_TODAY = 2.5
ROOM_PAST_TARGET = 1.15

#: The points of the drawn curve.
_LINE_POINTS = 30

#: A search for the target stops here, in seconds of exposure.
_SEARCH_LIMIT_S = 1000 * HOUR_S

#: The library's smallest gain of one more hour, below which the target is
#: reached, by the name of its tuned parameter.
_HOUR_GAIN_LIMIT_PARAMETER = "stacking.worth_it_gain_per_hour"


class StackingGainPoint(BaseModel):
    """One point of the chart.

    Attributes
    ----------
    frames : `float`
        The exposure, counted in frames of the stack's usual length.
    signal_to_noise : `float`
        How clear faint stars are, in the units of the vertical axis: percent
        of the most possible, or a multiple of today's stack when there is no
        such limit.
    """

    frames: float
    signal_to_noise: float


class StackingGainChart(BaseModel):
    """What the chart draws. The words come with it.

    Attributes
    ----------
    x_label, y_label : `str`
        The axis titles.
    y_suffix : `str`
        What follows each number of the vertical axis, such as ``"%"``.
    x_max : `float`
        The right end of the chart, in frames.
    most_possible : `float` or `None`
        The level of the most this target can reach, which gets a level line:
        100. `None` when there is no such limit.
    most_possible_label : `str`
        The name of that line. Empty when there is none.
    curve_label : `str`
        Words on the curve. Empty, or ``"At best"`` when the part of the noise
        that stays is not known.
    now_label, exposure_target_label : `str`
        The names of the marks, with their percent when there is a limit.
    now : `StackingGainPoint`
        Today's stack.
    exposure_target : `StackingGainPoint` or `None`
        From here on, one more hour makes faint stars less than 5% clearer.
        Left of today's point when that is already so.
    forecast : `list` [`StackingGainPoint`]
        The curve from stored numbers.
    """

    x_label: str
    y_label: str
    y_suffix: str
    x_max: float
    most_possible: float | None = None
    most_possible_label: str = ""
    curve_label: str = ""
    now_label: str
    exposure_target_label: str
    now: StackingGainPoint
    exposure_target: StackingGainPoint | None = None
    forecast: list[StackingGainPoint] = Field(default_factory=list)


class StackingGain(BaseModel):
    """The signal and exposure chart of one stack.

    Attributes
    ----------
    target_id : `str`
        The target.
    stack_path : `str`
        The stack's file.
    reason : `str`
        Why there is no chart. Empty when there is one, and for a stack that
        shows nothing at all, such as a color picture or a spectrum.
    chart : `StackingGainChart` or `None`
        What to draw.
    """

    target_id: str
    stack_path: str
    reason: str = ""
    chart: StackingGainChart | None = None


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
        `False` when the target is reached by then.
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


def _frames_to_target(helps_after: Callable[[int], bool], frame_s: float) -> int | None:
    """Give the fewest more frames that reach the target.

    The gain of an hour only gets smaller as exposure is added, so the search
    doubles its step and then halves the gap. It is asked for a stack that has
    not reached the target yet.

    Parameters
    ----------
    helps_after : `~collections.abc.Callable`
        Whether one more hour still helps after so many more frames.
    frame_s : `float`
        The length of one frame, in seconds.

    Returns
    -------
    frame_count : `int` or `None`
        At least 1. `None` when the target is not found.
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
def _limit_declaration() -> TunedParameter:
    """Find the library's limit for the target among its tuned parameters.

    Returns
    -------
    parameter : `TunedParameter`
        The declaration. It is looked up once.
    """
    return collect_parameters("astrometricslib").get(_HOUR_GAIN_LIMIT_PARAMETER)


def _passed_target_s(predict: Callable[[list[float]], list[float]], now_s: float, frame_s: float) -> float:
    """Find the target of a stack that is already past it.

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
        more hour gains less than the limit.
    """
    fewer = int((now_s - 1e-6) // frame_s)
    totals = [now_s - frames * frame_s for frames in range(fewer, -1, -1)]
    values = predict([*totals, *(total + HOUR_S for total in totals)])
    limit = float(resolve_parameter(_limit_declaration()).value)
    for total, before, after in zip(totals, values[: len(totals)], values[len(totals) :], strict=True):
        if after / before - 1.0 < limit:
            return total
    return now_s


def _share_of_most_now(noise_over_predicted: float | None) -> float | None:
    """Give today's stack as a share of the most this target can reach.

    With endless exposure the random noise goes away and the part that stays
    is left. The stack's noise is now ``r`` times the noise its frames
    predict, so that part is ``sqrt(r^2 - 1)`` of the random noise, and today
    is at ``sqrt(r^2 - 1) / r`` of the signal-to-noise ratio it would have.

    Parameters
    ----------
    noise_over_predicted : `float` or `None`
        The stack's measured noise over its predicted noise, ``r``.

    Returns
    -------
    share : `float` or `None`
        From 0 to 1, or `None` when no noise is known to stay, so that there
        is no limit.
    """
    if noise_over_predicted is None or noise_over_predicted <= 1.0:
        return None
    return math.sqrt(1.0 - 1.0 / noise_over_predicted**2)


def _build_chart(
    predict: Callable[[list[float]], list[float]],
    *,
    now_s: float,
    frame_s: float,
    exposure_target_s: float | None,
    noise_over_predicted: float | None,
    one_length: bool,
) -> StackingGainChart:
    """Put together the curve, the marks and the words of the chart.

    Parameters
    ----------
    predict : `~collections.abc.Callable`
        The signal-to-noise ratio at some total exposures, over today's.
    now_s : `float`
        Today's exposure, in seconds.
    frame_s : `float`
        The usual length of one frame, in seconds.
    exposure_target_s : `float` or `None`
        The target, in seconds of total exposure.
    noise_over_predicted : `float` or `None`
        The stack's measured noise over its predicted noise.
    one_length : `bool`
        `True` when nearly every frame has the usual length.

    Returns
    -------
    chart : `StackingGainChart`
        The chart.
    """
    share = _share_of_most_now(noise_over_predicted)
    # What one time today's stack is worth on the vertical axis.
    scale = 1.0 if share is None else 100.0 * share
    now = now_s / frame_s
    target_at = None if exposure_target_s is None else exposure_target_s / frame_s
    x_max = max(LEAST_OF_TODAY * now, ROOM_PAST_TARGET * (target_at or 0.0))
    # The places are closer together near 0, where the curve bends most.
    spread = [x_max * (step / _LINE_POINTS) ** 2 for step in range(_LINE_POINTS + 1)]
    marks = [now] if target_at is None else [now, target_at]
    places = sorted({1.0, *marks, *(place for place in spread if place >= 1.0)})
    levels = [scale * value for value in predict([place * frame_s for place in places])]
    curve = [
        StackingGainPoint(frames=place, signal_to_noise=level)
        for place, level in zip(places, levels, strict=True)
    ]
    points = {point.frames: point for point in curve}

    def named(name: str, point: StackingGainPoint) -> str:
        """Write a mark's name, with its percent when there is a limit.

        Returns
        -------
        name : `str`
            Such as ``"Now 83%"``.
        """
        return name if share is None else f"{name} {math.floor(point.signal_to_noise + 0.5)}%"

    target_point = None if target_at is None else points[target_at]
    x_label = f"Frames stacked ({frame_s:g} s each)" if one_length else f"Exposure, in {frame_s:g} s frames"
    return StackingGainChart(
        x_label=x_label,
        y_label="Signal/noise (today = 1)" if share is None else "Share of the most possible",
        y_suffix="" if share is None else "%",
        x_max=x_max,
        most_possible=None if share is None else 100.0,
        most_possible_label="" if share is None else "Most possible",
        curve_label="At best" if noise_over_predicted is None else "",
        now_label=named("Now", points[now]),
        exposure_target_label="Target" if target_point is None else named("Target", target_point),
        now=points[now],
        exposure_target=target_point,
        forecast=curve,
    )


class StackingGainService:
    """Give the signal and exposure chart of a stack.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library, which does the work.
    """

    def __init__(self, astrometrics: Any) -> None:
        self._astrometrics = astrometrics
        self._subjects = SubjectResolver(astrometrics)

    def _stack_of(self, target: Any, stack_path: str) -> Any | None:
        """Find the one-color image stack behind a file.

        Returns
        -------
        stack : `Stack` or `None`
            The stack, or `None` when the file is no stack of the target, or
            a spectrum or a color picture, which show nothing.
        """
        stack = stack_of_file(self._astrometrics, target, stack_path)
        if stack is None or is_spectrum(stack, known_configurations(self._astrometrics)):
            return None
        return None if _is_color_picture(stack_path) else stack

    def get_stacking_gain(self, target_id: str, stack_path: str) -> StackingGain:
        """Give the signal and exposure chart of one stack.

        Parameters
        ----------
        target_id : `str`
            The target.
        stack_path : `str`
            The stack's file.

        Returns
        -------
        gain : `StackingGain`
            The chart, or why there is none.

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
        again = "Stack the target again to draw this chart."
        if not stack.configuration_id or not stack.filter:
            answer.reason = f"This stack does not say which equipment and filter made it. {again}"
            return answer
        stacking = self._astrometrics.processing.stacking
        now_s = _exposure_now_s(stacking, target, stack)
        if not now_s or now_s <= 0:
            answer.reason = f"The exposure time of this stack is not known. {again}"
            return answer
        frames = frames_in_stack(self._astrometrics, target, stack)
        frame_s = _usual_frame_s(frames, stack)
        if not frame_s:
            answer.reason = f"The length of this stack's frames is not known. {again}"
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

        if predict([now_s]) is None:
            answer.reason = f"There is no forecast for this stack. {again}"
            return answer
        exposure_target_s: float | None
        if helps_after(0):
            count = _frames_to_target(helps_after, frame_s)
            exposure_target_s = None if count is None else now_s + count * frame_s
        else:
            exposure_target_s = _passed_target_s(predict, now_s, frame_s)
        usual_s = math.fsum(
            frame.capture.exposure_s for frame in frames if frame.capture.exposure_s == frame_s
        )
        answer.chart = _build_chart(
            predict,
            now_s=now_s,
            frame_s=frame_s,
            exposure_target_s=exposure_target_s,
            noise_over_predicted=stack.quality.noise_over_predicted,
            one_length=not frames or usual_s >= ONE_LENGTH_SHARE * now_s,
        )
        return answer
