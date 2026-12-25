"""Purpose: Say what an observation's exposures would add to its target.

Description: For each filter of the picture rows: how long the target's stack
already holds, how long it would hold afterwards, and how much less noise it
would then have, as a range. The science library forecasts the noise; this
turns its number into what the apps show, so that the desktop app and a phone
say the same.

The forecast was checked against stacks of real nights. It was mostly right
within 5 points where the new exposures are as long as those of the stack, and
poor where they are not, so a range is given only for the first case.
"""

from collections.abc import Sequence
from typing import Any, Literal

from pydantic import BaseModel, Field

from astrometricslib import PlannedExposures

SAME_LENGTH_WITHIN = 0.02
"""Two exposure lengths this close are taken to be the same."""

RANGE_HALF_WIDTH = 5.0
"""The range is this many points to each side of the forecast."""

SMALL_GAIN = 7.0
"""A forecast under this many percent is said to be under 10 percent."""


class OutlookLine(BaseModel):
    """What the exposures through one filter would add."""

    filter: str | None = None
    have_s: float | None = Field(default=None, description="In the stack now. `None` with no stack.")
    with_s: float = Field(description="In the stack after these exposures, or their time with no stack.")
    result: Literal["range", "under", "first"] | None = Field(
        default=None,
        description=(
            "``range``: between `low` and `high` percent less noise. ``under``: under `high` percent. "
            "``first``: no stack yet. `None`: not said, because the exposures are of another length."
        ),
    )
    low: int | None = None
    high: int | None = None


class Outlook(BaseModel):
    """What an observation's exposures would add, one line for each filter."""

    lines: list[OutlookLine] = Field(default_factory=list)


def noise_words(noise_ratio: float) -> tuple[str, int | None, int]:
    """Turn a forecast noise ratio into a range.

    Parameters
    ----------
    noise_ratio : `float`
        The noise afterwards over the noise now.

    Returns
    -------
    result : `str`
        ``"range"`` or ``"under"``.
    low : `int` or `None`
        The lower end, in percent less noise.
    high : `int`
        The upper end.
    """
    less = (1.0 - noise_ratio) * 100.0
    if less < SMALL_GAIN:
        return "under", None, 10

    def to_five(value: float) -> int:
        """Round to the nearest 5.

        Returns
        -------
        rounded : `int`
            The value.
        """
        return int(5 * round(value / 5.0))

    return "range", to_five(less - RANGE_HALF_WIDTH), to_five(less + RANGE_HALF_WIDTH)


def stack_exposure_s(target: Any, configuration_id: str | None, filter_name: str) -> float | None:
    """Find the exposure length that makes up most of a stack.

    Parameters
    ----------
    target : `Target`
        The target.
    configuration_id : `str` or `None`
        The setup, or `None` for the stack with the most exposure.
    filter_name : `str`
        The filter.

    Returns
    -------
    exposure_s : `float` or `None`
        The length, in seconds. `None` with no such stack or frames.
    """
    stacks = [
        stack
        for stack in target.stacks
        if str(getattr(stack.filter, "value", stack.filter)) == filter_name
        and configuration_id in (None, stack.configuration_id)
    ]
    if not stacks:
        return None
    stack = max(stacks, key=lambda item: item.exposure_s or 0.0)
    total: dict[float, float] = {}
    for frame in target.frames:
        seconds = frame.capture.exposure_s
        taken = frame.capture.started_at
        if (
            seconds
            and frame.configuration_id == stack.configuration_id
            and frame.capture.filter == stack.filter
            and (stack.created_at is None or taken is None or taken <= stack.created_at)
        ):
            total[seconds] = total.get(seconds, 0.0) + seconds
    return max(total, key=lambda length: total[length]) if total else None


def outlook(
    astrometrics: Any, target: Any, configuration_id: str | None, rows: Sequence[tuple[str, float, int]]
) -> Outlook:
    """Say what exposures would add to a target.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library, for the forecast.
    target : `Target` or `None`
        The target, or `None` when the library does not hold it.
    configuration_id : `str` or `None`
        The setup the pictures are taken with.
    rows : `~collections.abc.Sequence` [`tuple`]
        The picture rows: filter, exposure length in seconds and count.

    Returns
    -------
    outlook : `Outlook`
        One line for each filter, in the rows' order.
    """
    by_filter: dict[str, list[tuple[float, int]]] = {}
    for filter_name, exposure_s, count in rows:
        if exposure_s > 0 and count > 0:
            by_filter.setdefault(filter_name, []).append((exposure_s, count))
    lines = []
    for filter_name, planned in by_filter.items():
        added_s = sum(length * count for length, count in planned)
        lengths = {length for length, _count in planned}
        forecast = None
        if target is not None and target.stacks:
            one_length = len(lengths) == 1
            forecast = astrometrics.processing.stacking.check_frames(
                target,
                planned=PlannedExposures(
                    count=sum(count for _length, count in planned) if one_length else 1,
                    exposure_s=next(iter(lengths)) if one_length else added_s,
                    configuration_id=configuration_id,
                    filter=filter_name or None,
                ),
            ).forecast
        if forecast is None:
            lines.append(OutlookLine(filter=filter_name, with_s=added_s, result="first"))
            continue
        line = OutlookLine(
            filter=filter_name, have_s=forecast.exposure_s - added_s, with_s=forecast.exposure_s
        )
        usual_s = stack_exposure_s(target, configuration_id, filter_name)
        if usual_s and all(abs(length - usual_s) <= SAME_LENGTH_WITHIN * usual_s for length in lengths):
            line.result, line.low, line.high = noise_words(forecast.noise_ratio)
        lines.append(line)
    return Outlook(lines=lines)
