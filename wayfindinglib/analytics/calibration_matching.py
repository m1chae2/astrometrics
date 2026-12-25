"""Purpose: Say which calibration frames fit light frames.

Description: A dark, or a flat, fits light frames when it was taken the way
they were. The same rules serve the frames already taken (the checklist of
tonight) and the rows of a plan (`missing_calibration`), which lists the dark
and flat rows that a plan could add for what the library does not hold.
"""

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from statistics import median
from typing import Any

from astrometricslib import CaptureSetting, FilterType, FrameRecord
from astrometricslib.parameters import (
    DEFAULT_DARK_TEMPERATURE_TOLERANCE_C,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
    resolve_parameter,
)
from wayfindinglib.analytics.capture_history import normalize_name
from wayfindinglib.analytics.result_quality.capture_overheads import EXPOSURE_MATCH_SECONDS
from wayfindinglib.models.planning.observation import ExposureRequest, FrameType

__all__ = [
    "MASTER_FRAMES",
    "dark_fits",
    "exposures_match",
    "filter_name",
    "flat_fits",
    "missing_calibration",
    "read_number",
]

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
The model needs one; the apps show no exposure for a flat row."""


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


def exposures_match(exposure_s: float | None, other_s: float | None) -> bool:
    """Say whether two exposures are the same.

    Parameters
    ----------
    exposure_s, other_s : `float` or `None`
        The exposures, in seconds.

    Returns
    -------
    match : `bool`
        `True` when both are known and nearly equal.
    """
    return (
        exposure_s is not None
        and other_s is not None
        and abs(exposure_s - other_s) <= resolve_parameter(EXPOSURE_MATCH_SECONDS).value
    )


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


def dark_fits(
    setting: CaptureSetting, temperature_c: float | None, dark: Any, cameras: Sequence[str] = ()
) -> bool:
    """Say whether a set of darks fits light frames.

    Parameters
    ----------
    setting : `CaptureSetting`
        How the light frames are taken.
    temperature_c : `float` or `None`
        Their sensor temperature.
    dark : `object`
        The set of darks.
    cameras : `~collections.abc.Sequence` [`str`], optional
        Every name of the camera. The setting's when omitted.

    Returns
    -------
    fits : `bool`
        Whether the camera values, the exposure and the temperature agree.
    """
    warmth = read_number(dark.sensor_temperature_c)
    return (
        _camera_fits(setting, dark, cameras)
        and (setting.exposure_s is None or exposures_match(setting.exposure_s, read_number(dark.exposure_s)))
        and (
            temperature_c is None
            or warmth is None
            or abs(warmth - temperature_c) <= resolve_parameter(DEFAULT_DARK_TEMPERATURE_TOLERANCE_C).value
        )
    )


def flat_fits(setting: CaptureSetting, flat: Any, cameras: Sequence[str] = ()) -> bool:
    """Say whether a set of flats fits light frames.

    Parameters
    ----------
    setting : `CaptureSetting`
        How the light frames are taken.
    flat : `object`
        The set of flats.
    cameras : `~collections.abc.Sequence` [`str`], optional
        Every name of the camera. The setting's when omitted.

    Returns
    -------
    fits : `bool`
        Whether the camera values and the filter agree.
    """
    return _camera_fits(setting, flat, cameras) and (
        setting.filter_name is None or filter_name(flat.filter) == filter_name(setting.filter_name)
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


def missing_calibration(
    exposures: Sequence[ExposureRequest],
    cameras: Sequence[str],
    temperature_c: float | None,
    darks: Sequence[Any],
    flats: Sequence[Any],
    minimum: int,
    *,
    gain: int | None = None,
    offset: int | None = None,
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
        The sensor temperature the lights will have; not compared when
        unknown.
    darks, flats : `~collections.abc.Sequence`
        The library's sets that hold frames.
    minimum : `int`
        The fewest frames that make a master frame. Fewer in the library count
        as none. A row asks for the camera's usual number at that setting,
        less the frames that already fit.
    gain, offset : `int`, optional
        What the camera takes a light row at that names none.
    flat_exposures_s : `~collections.abc.Mapping`, optional
        The exposures of past flats, by the short name of their filter. A flat
        row takes their median.

    Returns
    -------
    rows : `list` [`ExposureRequest`]
        The missing rows, darks first, equal ones once.
    """
    missing: dict[tuple[Any, ...], ExposureRequest] = {}
    for row in exposures:
        if row.frame_type != FrameType.LIGHT:
            continue
        light = row.model_copy(
            update={
                "gain": gain if row.gain is None else row.gain,
                "offset": offset if row.offset is None else row.offset,
            }
        )
        setting = CaptureSetting(
            camera=cameras[0] if cameras else "",
            filter_name=None if light.filter == FilterType.NONE else light.filter.name,
            exposure_s=light.exposure_s,
            gain=light.gain,
            offset=light.offset,
            binning=light.binning,
        )
        values = {"gain": light.gain, "offset": light.offset, "binning": light.binning}
        # Any exposure or filter of this gain and offset.
        at_setting = setting.model_copy(update={"exposure_s": None, "filter_name": None})
        planned = [row for row in exposures if row.frame_type != FrameType.LIGHT and _agrees(row, light)]
        has_dark = any(
            row.frame_type == FrameType.DARK and exposures_match(row.exposure_s, light.exposure_s)
            for row in planned
        )
        have = sum(dark.frame_count for dark in darks if dark_fits(setting, temperature_c, dark, cameras))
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
        have = sum(flat.frame_count for flat in flats if flat_fits(setting, flat, cameras))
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
