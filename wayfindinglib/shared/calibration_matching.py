"""Purpose: Say which calibration frames fit light frames.

Description: Which darks and flats fit light frames is the stacker's rule,
asked through `calibration.match`. `covering_frames` reads its answer, and
`missing_calibration` lists the dark and flat rows that a plan could add for
what the library does not cover. `same_calibration` and `merge_calibration`
say which dark, flat and bias rows of a plan are taken as the same frames.
"""

import math
import re
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from statistics import median
from typing import Any

from astrometricslib import CaptureSetting, FilterType, FrameRecord
from astrometricslib.parameters import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
    resolve_parameter,
)
from wayfindinglib.models.planning.observation import ExposureRequest, FrameType
from wayfindinglib.shared.capture_history import normalize_name

__all__ = [
    "MASTER_FRAMES",
    "covering_frames",
    "filter_name",
    "flat_start_exposure",
    "merge_calibration",
    "missing_calibration",
    "read_number",
    "same_calibration",
]

CalibrationCover = Any
"""One answer of `calibration.match`: its ``dark`` and ``flat`` groups."""

MASTER_FRAMES = TunedParameter(
    name="wayfinding.master_calibration_frames",
    default=30,
    unit="frames",
    description="How many darks or flats to suggest for a master when none of the camera's sets says.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
)
"""A master of 30 frames adds under 2% to the noise of a frame it is taken
from. Design estimate."""

_UNKNOWN_FLAT_EXPOSURE_S = 1.0
"""The exposure of a flat row when no flat through the filter was ever taken.
Also the first try of an automatic flat then."""


def read_number(value: object) -> float | None:
    """Read the first number of a value such as ``2``, ``"100"`` or ``"2x2"``.

    Parameters
    ----------
    value : `object`
        The value.

    Returns
    -------
    number : `float` or `None`
        The number, or `None` when there is none.
    """
    match = re.search(r"-?\d+(?:\.\d+)?", str(value))
    return float(match.group()) if match else None


def filter_name(name: object) -> str:
    """Give one name of a filter, whatever it is called.

    Returns
    -------
    name : `str`
        Such as ``"L"`` or ``"SPEC"``; a name the library does not know is
        kept, without case.
    """
    text = name.value if isinstance(name, FilterType) else str(name)
    try:
        return str(FrameRecord(path="", capture={"filter": text}).capture.filter.name)
    except ValueError:
        return text.casefold()


def _camera_fits(setting: CaptureSetting, found: Any, cameras: Sequence[str]) -> bool:
    """Say whether a calibration set has the camera values of a setting.

    Returns
    -------
    fits : `bool`
        Whether the camera, gain, offset and binning agree. A value that the
        setting does not name is not compared.
    """
    names = {normalize_name(name) for name in (cameras or (setting.camera,))}
    return normalize_name(str(found.camera)) in names and all(
        wanted is None or read_number(value) == wanted
        for wanted, value in (
            (setting.gain, found.gain),
            (setting.offset, found.offset),
            (setting.binning, found.binning),
        )
    )


def _usual_count(sets: Sequence[Any], setting: CaptureSetting, cameras: Sequence[str], minimum: int) -> int:
    """Give the number of frames the camera's sets at a setting mostly have.

    Returns
    -------
    count : `int`
        The most common number among the sets that make a master, the larger
        on a tie; `MASTER_FRAMES` when there is no such set.
    """
    counts = Counter(
        found.frame_count
        for found in sets
        if found.frame_count >= minimum and _camera_fits(setting, found, cameras)
    )
    if not counts:
        return max(int(resolve_parameter(MASTER_FRAMES).value), minimum)
    return max(counts, key=lambda count: (counts[count], count))


def _agrees(row: ExposureRequest, light: ExposureRequest) -> bool:
    """Say whether a planned dark or flat row is taken as a light row is.

    Returns
    -------
    agrees : `bool`
        Whether gain, offset and binning agree where both name them.
    """
    return all(
        first is None or second is None or first == second
        for first, second in (
            (row.gain, light.gain),
            (row.offset, light.offset),
            (row.binning, light.binning),
        )
    )


def same_calibration(first: ExposureRequest, second: ExposureRequest) -> bool:
    """Say whether two calibration rows are taken as the same frames.

    Parameters
    ----------
    first, second : `ExposureRequest`
        Two dark, flat or bias rows.

    Returns
    -------
    is_same : `bool`
        Whether they are of one frame type, and gain, offset and binning agree
        where both rows name them. Darks also have the same exposure, flats
        the same filter and the same exposure (or both none). A bias is always
        taken with the shortest exposure, so its own says nothing.
    """
    if first.frame_type != second.frame_type or not _agrees(first, second):
        return False
    if first.frame_type == FrameType.BIAS:
        return True
    if first.frame_type == FrameType.FLAT and filter_name(first.filter) != filter_name(second.filter):
        return False
    if first.exposure_s is None or second.exposure_s is None:
        return first.exposure_s is None and second.exposure_s is None
    return math.isclose(first.exposure_s, second.exposure_s)


def merge_calibration(rows: Sequence[ExposureRequest]) -> list[ExposureRequest]:
    """Take equal calibration rows once, with the largest count asked for.

    Parameters
    ----------
    rows : `~collections.abc.Sequence` [`ExposureRequest`]
        The dark, flat and bias rows of a night.

    Returns
    -------
    rows : `list` [`ExposureRequest`]
        Each once, in the order first asked for. A gain or offset that only a
        later row names is kept.
    """
    merged: list[ExposureRequest] = []
    for row in rows:
        place = next((index for index, other in enumerate(merged) if same_calibration(other, row)), None)
        if place is None:
            merged.append(row)
            continue
        other = merged[place]
        merged[place] = other.model_copy(
            update={
                "count": max(other.count, row.count),
                "gain": row.gain if other.gain is None else other.gain,
                "offset": row.offset if other.offset is None else other.offset,
            }
        )
    return merged


def flat_start_exposure(flats: Sequence[Any], row: ExposureRequest) -> float:
    """Give the exposure an automatic flat is tried with first.

    Parameters
    ----------
    flats : `~collections.abc.Sequence`
        The library's flat frames through the row's filter.
    row : `ExposureRequest`
        The flat row.

    Returns
    -------
    exposure_s : `float`
        The median of the flats at the row's gain and offset, else of all of
        them, else 1 second.
    """
    wanted = ((row.gain, "gain"), (row.offset, "offset"))
    usual, fitting = [], []
    for frame in flats:
        exposure_s = frame.capture.exposure_s
        if exposure_s is None or exposure_s <= 0:
            continue
        usual.append(float(exposure_s))
        if all(
            value is None or read_number(getattr(frame.capture, name)) in (None, value)
            for value, name in wanted
        ):
            fitting.append(float(exposure_s))
    found = fitting or usual
    return median(found) if found else _UNKNOWN_FLAT_EXPOSURE_S


def covering_frames(found: Any) -> int:
    """Count the frames that serve a setting without loss.

    Parameters
    ----------
    found : `CalibrationGroupMatch`
        What the stacker would use of one kind.

    Returns
    -------
    count : `int`
        0 when the stacker finds none, or would use them only with a warning.
    """
    return 0 if found.problem or found.fallbacks else found.count


def missing_calibration(
    exposures: Sequence[ExposureRequest],
    cameras: Sequence[str],
    temperature_c: float | None,
    match: Callable[[list[CaptureSetting]], Sequence[CalibrationCover]],
    darks: Sequence[Any],
    flats: Sequence[Any],
    minimum: int,
    *,
    gain: int | None = None,
    offset: int | None = None,
    telescope: str | None = None,
    flat_exposures_s: Mapping[str, Sequence[float]] | None = None,
) -> list[ExposureRequest]:
    """List the dark and flat rows that a plan lacks.

    Parameters
    ----------
    exposures : `~collections.abc.Sequence` [`ExposureRequest`]
        The plan's rows. A dark or flat row in it covers the light rows it
        fits.
    cameras : `~collections.abc.Sequence` [`str`]
        Every name of the camera.
    temperature_c : `float` or `None`
        The sensor temperature the lights will have; not judged when
        unknown.
    match : callable
        Says which calibration the stacker would use for each setting
        (`calibration.match`).
    darks, flats : `~collections.abc.Sequence`
        The library's sets that hold frames, for how many a row asks for.
    minimum : `int`
        The fewest frames that make a master frame. Fewer in the library count
        as none. A row asks for the camera's usual number at that setting,
        less the frames that already fit.
    gain, offset : `int`, optional
        What the camera takes a light row at that names none.
    telescope : `str`, optional
        The telescope the lights go through, for the flats.
    flat_exposures_s : `~collections.abc.Mapping`, optional
        The exposures of past flats, by the short name of their filter. A flat
        row takes their median.

    Returns
    -------
    rows : `list` [`ExposureRequest`]
        The missing rows, darks first, equal ones once.
    """
    lights = [
        row.model_copy(
            update={
                "gain": gain if row.gain is None else row.gain,
                "offset": offset if row.offset is None else row.offset,
            }
        )
        for row in exposures
        if row.frame_type == FrameType.LIGHT
    ]
    settings = [
        CaptureSetting(
            camera=cameras[0] if cameras else "",
            telescope=telescope,
            filter_name=light.filter.name,
            exposure_s=light.exposure_s,
            gain=light.gain,
            offset=light.offset,
            binning=light.binning,
            temperature_c=temperature_c,
        )
        for light in lights
    ]
    missing: dict[tuple[Any, ...], ExposureRequest] = {}
    # The stacker's own choice says what the library holds for each row.
    for light, setting, cover in zip(lights, settings, match(settings) if settings else [], strict=True):
        values = {"gain": light.gain, "offset": light.offset, "binning": light.binning}
        # Any exposure or filter of this gain and offset.
        at_setting = setting.model_copy(update={"exposure_s": None, "filter_name": None})
        planned = [row for row in exposures if row.frame_type != FrameType.LIGHT and _agrees(row, light)]
        has_dark = any(
            row.frame_type == FrameType.DARK and math.isclose(row.exposure_s, light.exposure_s)
            for row in planned
        )
        have = covering_frames(cover.dark)
        if not has_dark and have < minimum:
            key = ("DARK", light.exposure_s, light.gain, light.offset, light.binning)
            usual = _usual_count(darks, at_setting, cameras, minimum)
            missing[key] = ExposureRequest(
                frame_type="DARK", exposure_s=light.exposure_s, count=max(usual, minimum) - have, **values
            )
        has_flat = any(
            row.frame_type == FrameType.FLAT and filter_name(row.filter) == filter_name(light.filter)
            for row in planned
        )
        have = covering_frames(cover.flat)
        if not has_flat and have < minimum:
            key = ("FLAT", light.filter, light.gain, light.offset, light.binning)
            past = (flat_exposures_s or {}).get(filter_name(light.filter))
            missing[key] = ExposureRequest(
                frame_type="FLAT",
                filter=light.filter,
                exposure_s=median(past) if past else _UNKNOWN_FLAT_EXPOSURE_S,
                count=max(_usual_count(flats, at_setting, cameras, minimum), minimum) - have,
                **values,
            )
    return sorted(missing.values(), key=lambda row: row.frame_type != FrameType.DARK)
