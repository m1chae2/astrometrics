"""Purpose: Find the calibration frames to take, for tonight's checklist.

Description: `CalibrationChecklist` looks at one target and lists what is wrong
with its dark, flat and bias frames. Each problem is a `ChecklistItem` that
says what to take. There are four:

* ``flat_noise_limits_stack``: the master flat adds much of a stack's noise;
* ``calibration_gap``: the library has no dark or flat that fits the frames;
* ``master_flat_noisy``: the master flat is noisier than the stacker accepts;
* ``retake_bad_calibration_set``: a stacking run found a fault in its dark or
  bias frames.

The first, third and last read the stored measurements of the target's stacks.
A stack's rows name no capture setting, so a stack belongs to the setting most
of its frames were taken with. A problem whose measurements are missing, or
were made under another definition version, is not reported.
"""

import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from functools import cached_property
from statistics import median
from typing import Any

from astrometricslib import CaptureSetting, Target
from astrometricslib.exceptions import AstrometricsError
from astrometricslib.parameters import (
    DEFAULT_DARK_TEMPERATURE_TOLERANCE_C,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
    resolve_parameter,
)
from astrometricslib.reports import QualityMeasurement, SubjectLevel
from wayfindinglib.analytics.capture_history import normalize_name
from wayfindinglib.analytics.result_quality.capture_overheads import EXPOSURE_MATCH_SECONDS
from wayfindinglib.analytics.result_quality.frame_observations import SKY_RATE_METRIC, setting_of_each_frame
from wayfindinglib.analytics.result_quality.stack_frames import FRAME_WEIGHT_METRIC, stack_members
from wayfindinglib.models.planning.observation_package import ChecklistItem

__all__ = ["CHECKLIST_PURPOSES", "PINNED_METRIC_VERSIONS", "CalibrationChecklist"]

FLAT_NOISE_IN_APERTURE_METRIC = "stacking.flat_noise_in_aperture_stack_unit"
EMPTY_APERTURE_NOISE_METRIC = "stacking.empty_aperture_noise_stack_unit"
FLAT_NOISE_FRACTION_METRIC = "stacking.flat_noise_fraction"
FLAT_FRAME_COUNT_METRIC = "stacking.flat_frame_count"
SENSOR_TEMPERATURE_METRIC = "frame.sensor_temperature_degc"
SET_ASIDE_SKY_METRIC = "frame.set_aside_sky_median_adu"
GROUP_EXPOSURE_METRIC = "stacking.group_exposure_s"
RAW_FRAME_CLIPPING_CHECK = "stacking.gate_raw_frame_clipping"
DARK_ZERO_PIXEL_CHECK = "stacking.gate_dark_zero_pixel_fraction"
BIAS_ZERO_PIXEL_CHECK = "stacking.gate_bias_zero_pixel_fraction"

CHECKLIST_PURPOSES = {
    "flat_noise_limits_stack": (
        "A noisy master flat puts its noise into every frame as a fixed pattern that stacking cannot "
        "average out."
    ),
    "calibration_gap": (
        "A calibration frame taken at other settings does not remove the fixed pattern of the light frames."
    ),
    "master_flat_noisy": (
        "The stacker blurs a flat that is noisier than the limit, which loses dust and vignetting detail."
    ),
    "retake_bad_calibration_set": (
        "A master dark or bias that is cut off at zero, struck by light, at the wrong level or built from "
        "too few frames puts its fault into every light frame, and more light frames cannot remove it."
    ),
}
"""Why each kind of item matters. It is the text of a stored item that has none
of its own. The order is the order of the items of one capture setting, except
that ``flat_noise_limits_stack`` comes before every other item."""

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
"""A flat that adds under 3% to the variance leaves a pattern too small to see.
Design estimate."""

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
"""It equals astrometricslib's `MAXIMUM_FLAT_NOISE_FRACTION`: a flat at 0.5%
adds under 3% to the variance of a typical stack."""

_FAULTS: dict[str, tuple[str, str]] = {
    DARK_ZERO_PIXEL_CHECK: (
        "the dark frames lost their faint detail (about {value:.0%} of the pixels read exactly zero)",
        "Take new dark frames{offset_advice}.",
    ),
    BIAS_ZERO_PIXEL_CHECK: (
        "the bias frames lost their faint detail (about {value:.0%} of the pixels read exactly zero)",
        "Take new bias frames{offset_advice}.",
    ),
    "stacking.gate_dark_light_leak": (
        "light got into some dark frames (their brightness varies {value:.1f} steps more than a dark should)",
        "Remove the dark frames that were struck by light, or take new ones with the cap on.",
    ),
    "stacking.gate_dark_level": (
        "the dark frames are at the wrong brightness level ({value:.1f} steps off)",
        "Take new dark frames at the same gain and offset as your pictures.",
    ),
    "stacking.gate_bias_level": (
        "the bias frames are at the wrong brightness level ({value:.1f} steps off)",
        "Take new bias frames at the same offset as your pictures.",
    ),
    "stacking.gate_dark_noise": (
        "the dark frames are quieter than the camera should be, so they are probably clipped",
        "Take new dark frames at the same gain and offset as your pictures.",
    ),
    "stacking.gate_bias_noise": (
        "the bias frames do not have the noise the camera should have",
        "Take new bias frames at the same gain and offset as your pictures.",
    ),
    "stacking.gate_calibration_frame_count": (
        "a master calibration frame is built from too few different frames",
        "Take more calibration frames.",
    ),
}
"""What each failed check of a stacking run says about its dark and bias
frames, and what to do. ``value`` is the number the check stored."""

PINNED_METRIC_VERSIONS = {
    FLAT_NOISE_IN_APERTURE_METRIC: 1,
    EMPTY_APERTURE_NOISE_METRIC: 3,
    FLAT_NOISE_FRACTION_METRIC: 1,
    FLAT_FRAME_COUNT_METRIC: 1,
    RAW_FRAME_CLIPPING_CHECK: 1,
    **dict.fromkeys(_FAULTS, 1),
}
"""The definition version this module was written for, of each row it reads.
Rows of another version are not used."""

_FRAME_METRICS = (SKY_RATE_METRIC, SENSOR_TEMPERATURE_METRIC, SET_ASIDE_SKY_METRIC, FRAME_WEIGHT_METRIC)
"""The frame rows that are read. The first two say which setting a frame was
measured with, the third which one the stacking run read, and the last which
frames a stack holds. A frame has dozens of other rows, and reading them all
takes most of a minute for a library."""

_GROUP_STACK = re.compile(r"(?:/groups/|#group-)")
"""Marks the id of a stack that holds one exposure length only."""

_GROUP_EXPOSURE = re.compile(r"#group-\d+-([0-9.]+)s$")
"""Reads that length from the id."""


class CalibrationChecklist:
    """Lists calibration problems of targets.

    What is read (the measurements, the capture settings and the calibration
    library) is read once for all targets, so make one for each run.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library handle.
    """

    def __init__(self, astrometrics: Any) -> None:
        self._astrometrics = astrometrics

    @cached_property
    def _settings(self) -> dict[int, CaptureSetting]:
        """The stored capture settings, by id."""
        return {
            stored.id: stored.setting for stored in self._astrometrics.quality.records.get_capture_settings()
        }

    @cached_property
    def _library(self) -> dict[str, list[Any]] | None:
        """The dark and flat sets, or `None` when they cannot be read."""
        try:
            return {
                kind: [found for found in self._astrometrics.calibration.query(kind) if found.frame_count]
                for kind in ("dark", "flat")
            }
        except AstrometricsError, OSError:
            return None

    @cached_property
    def _rows(self) -> dict[str | None, list[QualityMeasurement]]:
        """The rows the rules read, oldest first, by target id."""
        records = self._astrometrics.quality.records
        rows = list(records.query(level="stack", library_only=True))
        for metric in _FRAME_METRICS:
            rows += records.query(metric=metric, level="frame", library_only=True)
        rows.sort(key=lambda row: (row.measured_at, row.row_id or 0))
        by_target: dict[str | None, list[QualityMeasurement]] = defaultdict(list)
        for row in rows:
            by_target[row.subject.target_id].append(row)
        return by_target

    def items_for(self, target: Target) -> list[ChecklistItem]:
        """List the calibration problems of a target.

        Parameters
        ----------
        target : `Target`
            The library target, with its frames and stacks.

        Returns
        -------
        items : `list` [`ChecklistItem`]
            One for each problem and capture setting.
        """
        rows = self._rows.get(target.id, [])
        items = self._missing_frames(target, rows)
        for setting, values in self._stack_values(target, rows):
            items += _flat_items(setting, values) + _fault_items(setting, values)
        order = list(CHECKLIST_PURPOSES)
        return sorted(
            items,
            key=lambda item: (item.rule != order[0], _sort_key(item.capture_setting), order.index(item.rule)),
        )

    def _missing_frames(self, target: Target, rows: Sequence[QualityMeasurement]) -> list[ChecklistItem]:
        """List the darks and flats the library lacks for a target's frames.

        A set fits when its camera, gain, offset and binning are those of the
        frames. A dark also needs their exposure and sensor temperature, and a
        flat their filter. What a frame does not record is not compared.

        Returns
        -------
        items : `list` [`ChecklistItem`]
            One for each capture setting and kind of frame.
        """
        if self._library is None:
            return []
        # The frame record holds the temperature. Its measurement fills a gap.
        warmth = {
            row.subject.subject_id: row.value
            for row in rows
            if row.metric == SENSOR_TEMPERATURE_METRIC and row.value is not None
        } | {
            target._frame_subject_id(frame): frame.capture.sensor_temperature_c
            for frame in target.frames
            if frame.capture.sensor_temperature_c is not None
        }
        temperatures: dict[int, list[float]] = defaultdict(list)
        for frame_id, setting_id in sorted(setting_of_each_frame(rows, self._settings).items()):
            temperatures[setting_id] += [warmth[frame_id]] if frame_id in warmth else []
        items = []
        for setting_id, found in temperatures.items():
            setting = self._settings[setting_id]
            temperature = median(found) if found else None
            if not any(_dark_fits(setting, temperature, dark) for dark in self._library["dark"]):
                items.append(_gap_item(setting, "darks", _dark_words(setting, temperature)))
            if not any(_flat_fits(setting, flat) for flat in self._library["flat"]):
                items.append(_gap_item(setting, "flats", _flat_words(setting)))
        return items

    def _stack_values(
        self, target: Target, rows: Sequence[QualityMeasurement]
    ) -> list[tuple[CaptureSetting | None, dict[str, QualityMeasurement]]]:
        """Gather the newest stack measurements of each capture setting.

        Returns
        -------
        values : `list` [`tuple` [`CaptureSetting`, `dict`]]
            Each setting with its newest row of every metric. The setting is
            `None` for stacks whose setting is not known.
        """
        # A stacking run may read another setting for a frame than the one it
        # was measured with. The last one read counts for the stack.
        setting_by_frame = {
            row.subject.subject_id: row.subject.capture_setting_id
            for row in rows
            if row.subject.level == SubjectLevel.FRAME and row.subject.capture_setting_id in self._settings
        }
        stack_rows: dict[str, list[QualityMeasurement]] = defaultdict(list)
        for row in rows:
            if row.subject.level != SubjectLevel.FRAME and row.subject.variant is None:
                stack_rows[row.subject.subject_id].append(row)
        members = {member.subject_id: member.frame_ids for member in stack_members(target, rows)}
        used = set(setting_by_frame.values())
        newest: dict[int | None, dict[str, QualityMeasurement]] = defaultdict(dict)
        for subject_id, own in stack_rows.items():
            if _GROUP_STACK.search(subject_id):
                setting_id = self._setting_of_group(subject_id, own, used)
            else:
                counts = Counter(
                    setting_by_frame[frame_id]
                    for frame_id in members.get(subject_id, ())
                    if frame_id in setting_by_frame
                )
                setting_id = max(sorted(counts), key=lambda key: counts[key]) if counts else None
            # Of one stack only the newest row counts, even when it holds no
            # value: then the newest row of another stack serves.
            latest: dict[str, QualityMeasurement] = {}
            for row in own:
                if row.definition_version == PINNED_METRIC_VERSIONS.get(row.metric) and (
                    row.metric not in latest or row.measured_at > latest[row.metric].measured_at
                ):
                    latest[row.metric] = row
            held = newest[setting_id]
            for metric, row in latest.items():
                if row.value is not None and (
                    metric not in held or row.measured_at > held[metric].measured_at
                ):
                    held[metric] = row
        return [
            (None if setting_id is None else self._settings[setting_id], values)
            for setting_id, values in newest.items()
        ]

    def _setting_of_group(
        self, subject_id: str, rows: Iterable[QualityMeasurement], used: Iterable[int]
    ) -> int | None:
        """Find the setting of a stack that holds one exposure length.

        Returns
        -------
        setting_id : `int` or `None`
            The one setting of the target with that exposure, or `None` when
            none or several have it.
        """
        exposure_s = next((row.value for row in rows if row.metric == GROUP_EXPOSURE_METRIC), None)
        if exposure_s is None:
            match = _GROUP_EXPOSURE.search(subject_id)
            exposure_s = float(match.group(1)) if match else None
        matches = [
            setting_id for setting_id in used if _exposures_match(self._settings[setting_id], exposure_s)
        ]
        return matches[0] if len(matches) == 1 else None


def _flat_items(
    setting: CaptureSetting | None, values: Mapping[str, QualityMeasurement]
) -> list[ChecklistItem]:
    """Say when a stack needs more flats.

    A flat's noise falls as one over the square root of the number of flats,
    which gives how many more to take.

    Returns
    -------
    items : `list` [`ChecklistItem`]
        At most one for each of the two flat problems.
    """
    numbers = {metric: float(row.value) for metric, row in values.items() if row.value is not None}
    if FLAT_FRAME_COUNT_METRIC not in numbers:
        return []
    count = max(1, round(numbers[FLAT_FRAME_COUNT_METRIC]))
    items = []

    def add(rule: str, times: float, problem: str) -> None:
        """Add an item that asks for `times` as many flats."""
        more = max(1, math.ceil(count * times) - count)
        items.append(
            ChecklistItem(rule=rule, capture_setting=setting, label=f"{problem} Take {more} more flats.")
        )

    flat_noise = numbers.get(FLAT_NOISE_IN_APERTURE_METRIC)
    stack_noise = numbers.get(EMPTY_APERTURE_NOISE_METRIC)
    if flat_noise is not None and stack_noise is not None and stack_noise > 0.0:
        ratio = flat_noise / stack_noise
        if ratio**2 >= resolve_parameter(FLAT_VARIANCE_SHARE_LIMIT).value:
            add(
                "flat_noise_limits_stack",
                ratio**2 / resolve_parameter(FLAT_VARIANCE_SHARE_TARGET).value,
                f"Your flat calibration frame adds roughly {ratio * 100.0:.0f}% as much noise as the "
                "combined picture already has.",
            )
    fraction = numbers.get(FLAT_NOISE_FRACTION_METRIC)
    limit = resolve_parameter(MASTER_FLAT_NOISE_FRACTION_LIMIT).value
    if fraction is not None and fraction > limit:
        add(
            "master_flat_noisy",
            (fraction / limit) ** 2,
            f"Your combined flat frame is noisier than the limit allows: {fraction * 100.0:.2f}% against a "
            f"limit of {limit * 100.0:.1f}%.",
        )
    return items


def _fault_items(
    setting: CaptureSetting | None, values: Mapping[str, QualityMeasurement]
) -> list[ChecklistItem]:
    """Say which faults a stacking run found in its dark and bias frames.

    Returns
    -------
    items : `list` [`ChecklistItem`]
        One that names every fault, or none.
    """
    failed = {metric: row.value for metric, row in values.items() if str(row.check_outcome) == "failed"}
    # Light frames cut off at zero have their own warning to raise the offset.
    offset_advice = "" if RAW_FRAME_CLIPPING_CHECK in failed else ", with the camera offset raised"
    found = [
        (problem.format(value=failed[metric]), advice.format(offset_advice=offset_advice))
        for metric, (problem, advice) in _FAULTS.items()
        if metric in failed
    ]
    if not found:
        return []
    advice = (
        found[0][1]
        if len({text for _problem, text in found}) == 1
        else "Take new calibration frames; the reason says what to fix for each set."
    )
    return [
        ChecklistItem(
            rule="retake_bad_calibration_set",
            capture_setting=setting,
            label=(
                "A set of dark or bias frames is likely not good enough to calibrate these pictures: "
                f"{'; '.join(problem for problem, _advice in found)}. {advice}"
            ),
        )
    ]


def _gap_item(setting: CaptureSetting, frames: str, words: str) -> ChecklistItem:
    """Ask for calibration frames the library does not have.

    Returns
    -------
    item : `ChecklistItem`
        The item.
    """
    return ChecklistItem(
        rule="calibration_gap",
        capture_setting=setting,
        label=(
            f"No {frames} in your library match these frames, so the calibration may be off. "
            f"Take new ones at {words}."
        ),
    )


def _exposures_match(setting: CaptureSetting, exposure_s: float | None) -> bool:
    """Say whether an exposure is that of a setting.

    Returns
    -------
    match : `bool`
        `True` when both are known and nearly equal.
    """
    return (
        setting.exposure_s is not None
        and exposure_s is not None
        and abs(setting.exposure_s - exposure_s) <= resolve_parameter(EXPOSURE_MATCH_SECONDS).value
    )


def _camera_fits(setting: CaptureSetting, found: Any) -> bool:
    """Say whether a calibration set has the camera values of a setting.

    Returns
    -------
    fits : `bool`
        Whether the camera, gain, offset and binning agree.
    """
    return normalize_name(setting.camera) == normalize_name(str(found.camera)) and all(
        wanted is None or _number(value) == wanted
        for wanted, value in (
            (setting.gain, found.gain),
            (setting.offset, found.offset),
            (setting.binning, found.binning),
        )
    )


def _number(value: object) -> float | None:
    """Read the first number of a value such as ``2``, ``"100"`` or ``"2x2"``.

    Returns
    -------
    number : `float` or `None`
        The number, or `None` when there is none.
    """
    match = re.search(r"-?\d+(?:\.\d+)?", str(value))
    return float(match.group()) if match else None


def _dark_fits(setting: CaptureSetting, temperature_c: float | None, dark: Any) -> bool:
    """Say whether a set of darks fits light frames.

    Returns
    -------
    fits : `bool`
        Whether the camera values, the exposure and the temperature agree.
    """
    warmth = _number(dark.sensor_temperature_c)
    return (
        _camera_fits(setting, dark)
        and (setting.exposure_s is None or _exposures_match(setting, _number(dark.exposure_s)))
        and (
            temperature_c is None
            or warmth is None
            or abs(warmth - temperature_c) <= resolve_parameter(DEFAULT_DARK_TEMPERATURE_TOLERANCE_C).value
        )
    )


def _flat_fits(setting: CaptureSetting, flat: Any) -> bool:
    """Say whether a set of flats fits light frames.

    Returns
    -------
    fits : `bool`
        Whether the camera values and the filter agree.
    """
    return _camera_fits(setting, flat) and (
        setting.filter_name is None or str(flat.filter).casefold() == setting.filter_name.casefold()
    )


def _camera_words(setting: CaptureSetting) -> list[str]:
    """Write the camera values a calibration frame must be taken at.

    Returns
    -------
    words : `list` [`str`]
        Such as ``["gain 100", "offset 50", "bin 1"]``.
    """
    return [
        f"{name} {value}"
        for name, value in (("gain", setting.gain), ("offset", setting.offset), ("bin", setting.binning))
        if value is not None
    ]


def _dark_words(setting: CaptureSetting, temperature_c: float | None) -> str:
    """Write the settings darks must be taken at.

    Returns
    -------
    words : `str`
        Such as ``"gain 100, offset 50, bin 1, 60 s, -10 C"``.
    """
    words = _camera_words(setting)
    if setting.exposure_s is not None:
        words.append(f"{setting.exposure_s:g} s")
    if temperature_c is not None:
        words.append(f"{temperature_c:.0f} C")
    return ", ".join(words) or "the light frames' settings"


def _flat_words(setting: CaptureSetting) -> str:
    """Write the settings flats must be taken at.

    Returns
    -------
    words : `str`
        Such as ``"gain 100, offset 50, bin 1, filter L"``.
    """
    words = _camera_words(setting)
    if setting.filter_name:
        words.append(f"filter {setting.filter_name}")
    return ", ".join(words) or "the light frames' settings"


def _sort_key(setting: CaptureSetting | None) -> tuple[Any, ...]:
    """Give the place of a capture setting in the checklist.

    Returns
    -------
    key : `tuple`
        Sorts by camera, filter, exposure, gain, offset and binning, with an
        unknown setting first.
    """
    if setting is None:
        return ("",)
    return (
        setting.camera,
        setting.filter_name or "",
        setting.exposure_s or 0.0,
        setting.gain or 0,
        setting.offset or 0,
        setting.binning or 0,
    )
