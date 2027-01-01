"""The library of dark, bias and flat frames, and how it picks them.

The library files every calibration frame under the camera settings that
decide whether the frame can calibrate a light frame, and picks the frames for
a batch of lights. Each frame's slot is a "setting key": its gain, its camera
offset and its binning, and for a dark also a temperature slot (see
`calibration_setting_key`). Frames with different keys never mix into one
master. When the lights have no frame under their own key, the library falls
back where that is safe, and says so in a plain sentence:

- A **gain or offset** mismatch falls back to the other settings. The frames
  are used, and the sentence is a soft flag (`CalibrationSelection.flags`).
  Flats at another offset that have a bias of their own at that offset match
  fully, with no flag. Such a set, when it holds enough frames for a master,
  is also used in place of a smaller set at the lights' own offset: a master
  flat of too few frames puts their noise into every light frame.
- A **temperature** mismatch (no dark within the tolerance of the lights)
  falls back to the nearest-temperature dark, also with a soft flag.
- A **binning** mismatch never falls back. Frames binned differently have
  different pixels, so none is used, and the sentence is a blocking flag
  (`CalibrationSelection.blocking_flags`).

The stacking run copies the flags into its diagnostics, and the stacking
pipeline reports them in the input quality summary.
"""

import json
import logging
import math
import os
import threading
from collections import OrderedDict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from typing import Any

from astropy.io import fits
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr

from astrometricslib._internal.drivers.camera_profile_store import camera_identity, record_name_for_camera
from astrometricslib._internal.drivers.fits_access import FITS_READ_ERRORS, read_header
from astrometricslib._internal.drivers.image import timestamp_from_header
from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.storage import library_files
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.utilities.camera_setting_text import UNBINNED_TEXT, canonical_binning_setting

logger = logging.getLogger(__name__)


# How many degrees C a dark's capture temperature may differ from the light
# frames it calibrates. The library files darks in temperature slots this wide
# (see `temperature_slot_c`), and a dark master farther than this from the
# lights is flagged (see `dark_temperature_flag`). It is a first-pass
# estimate, not yet characterized against this camera's own measured
# dark-current curve: it is deliberately loose (CMOS dark current can already
# grow noticeably within a few degrees) so it flags real gaps rather than
# ordinary cooler-setpoint jitter. Confirmed against a real incident:
# Arcturus's 0.5s/gain-0 darks cluster at ~0C and ~-10C with nothing in
# between, while its light frames drifted from -2.9C to -10.7C, and Siril
# reported 57-64% negative pixels after dark subtraction against the
# resulting mixed-temperature master.
DEFAULT_DARK_TEMPERATURE_TOLERANCE_C = TunedParameter(
    name="internal.default_dark_temperature_tolerance_c",
    default=3.0,
    unit="deg C",
    description="Largest sensor temperature difference at which a dark frame still matches.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.EQUIPMENT_PROFILE,
    equipment=frozenset({EquipmentKind.CAMERA}),
    register_entry="STK-06",
)

# The key in `ImageProcessing.last_run_diagnostics` that holds the blocking
# calibration match flags, one sentence each. A flag here means a calibration
# kind was not applied at all because the library's frames could never
# calibrate the lights (for example, a binning mismatch). The stacking
# pipeline reads it (see `calibration_gates` in `pipelines/stacking/`
# `pre_processing/assess_input_quality.py`) and fails its
# ``calibration_metadata`` gate when the list is not empty.
CALIBRATION_MATCH_BLOCKING_FLAGS_KEY = "calibration_match_blocking_flags"

# The keys in `ImageProcessing.last_run_diagnostics` that hold the library
# files of the flat, bias and dark frames a run staged (the ones that were
# readable and linked into the work folder), as a list of path strings. They
# are recorded where the library's selection is made, so the quality step does
# not have to guess them from the staging folder. The calibration record reads
# all three (see
# `pipelines/stacking/post_processing/calibration_record.py`).
FLAT_FRAME_PATHS_KEY = "flat_frame_paths"
BIAS_FRAME_PATHS_KEY = "bias_frame_paths"
# The bias frames that calibrate the flats when they differ from the lights'
# bias frames (the flats were taken at another offset than the lights). Absent
# when the lights' bias frames also calibrate the flats.
FLAT_BIAS_FRAME_PATHS_KEY = "flat_bias_frame_paths"
DARK_FRAME_PATHS_KEY = "dark_frame_paths"

# The binning of a frame whose header names none: no binning at all.
UNBINNED = UNBINNED_TEXT

# The names of the parts of a library key after the gain, each written
# ``@<name>=<value>``, for example "0.0@offset=30@bin=2x2@temp=-9". A key
# with no such part means offset 0, 1x1 binning and no recorded temperature,
# which is every key the library held before these were tracked, so a saved
# library file needs no migration.
_OFFSET_KEY_NAME = "offset"
_BINNING_KEY_NAME = "bin"
_TEMPERATURE_KEY_NAME = "temp"

# What a selection calls the lights when the caller does not say which.
_DEFAULT_LIGHT_LABEL = "the light frames"


def _as_float(value: Any) -> float | None:
    """Read a header value as a number.

    Returns
    -------
    number : `float` or `None`
        The value as a float, or `None` if it is missing or not a number.
    """
    try:
        return None if value is None else float(value)
    except TypeError, ValueError:
        return None


def _binning_factor(value: Any) -> int | None:
    """Read one binning factor (the number of pixels merged along an axis).

    Returns
    -------
    factor : `int` or `None`
        The factor as a whole number of at least 1, or `None` if the value is
        missing, not a number, or below 1.
    """
    number = _as_float(value)
    if number is None or not math.isfinite(number) or number < 1:
        return None
    return int(number)


def format_binning(x_binning: Any = None, y_binning: Any = None) -> str:
    """Write a binning as text, such as ``"2x2"``.

    Binning merges neighbouring pixels on the sensor into one. A 2x2 frame has
    half as many pixels along each axis, and each pixel holds the signal (and
    the dark current and bias) of four sensor pixels. A frame binned one way
    can never calibrate a frame binned another way.

    Parameters
    ----------
    x_binning : `Any`, optional
        The binning along the width (the ``XBINNING`` card). Missing or not a
        number counts as 1.
    y_binning : `Any`, optional
        The binning along the height (the ``YBINNING`` card). Missing counts
        as the same as `x_binning`.

    Returns
    -------
    binning : `str`
        ``"<x>x<y>"``. ``"1x1"`` (`UNBINNED`) when there is no binning.
    """
    x_factor = _binning_factor(x_binning) or 1
    y_factor = _binning_factor(y_binning) or x_factor
    return f"{x_factor}x{y_factor}"


def normalize_binning(binning: Any) -> str:
    """Write a binning given as text or as a number in the standard form.

    This is `canonical_binning_setting` from
    `astrometricslib.utilities.camera_setting_text`, the one place that
    decides what a binning is written as, kept here under its old name.

    Parameters
    ----------
    binning : `Any`
        Text such as ``"2x2"`` or ``"2X2"``, or a number such as ``2`` (the
        same factor along both axes). Anything else counts as unbinned.

    Returns
    -------
    binning : `str`
        The standard form, such as ``"2x2"`` (see `format_binning`).
    """
    return canonical_binning_setting(binning)


def header_binning(header: Any) -> str:
    """Read the binning of a frame from its header.

    Parameters
    ----------
    header : `Any`
        The image header (anything with ``get``).

    Returns
    -------
    binning : `str`
        The binning from the ``XBINNING`` and ``YBINNING`` cards, or
        ``"1x1"`` when the header has neither.
    """
    return format_binning(header.get("XBINNING"), header.get("YBINNING"))


def header_temperature_c(header: Any) -> float | None:
    """Read the sensor temperature of a frame from its header.

    Parameters
    ----------
    header : `Any`
        The image header (anything with ``get``).

    Returns
    -------
    temperature_c : `float` or `None`
        The ``CCD-TEMP`` card (the measured sensor temperature). When the
        header has none, the ``SET-TEMP`` card (the cooler's target), which
        is the best guess a cooled camera leaves. `None` if neither is a
        number.
    """
    for card in ("CCD-TEMP", "SET-TEMP"):
        value = _as_float(header.get(card))
        if value is not None and math.isfinite(value):
            return value
    return None


def temperature_slot_c(temperature_c: float | None, tolerance_c: float | None = None) -> float | None:
    """Round a sensor temperature to the middle of its temperature slot.

    Slots are `tolerance_c` wide, so darks whose temperatures round to the
    same slot differ by at most one tolerance and may be stacked into one
    master. The slot is ``round(temperature / tolerance) * tolerance``. With
    the default 3 C tolerance, -10.2 C and -9.0 C share the -9 C slot, and
    +5 C is in the +6 C slot.

    Parameters
    ----------
    temperature_c : `float` or `None`
        The frame's sensor temperature in degrees C.
    tolerance_c : `float`, optional
        The slot width in degrees C. Zero or less rounds to 0.1 C instead.
        Defaults to `DEFAULT_DARK_TEMPERATURE_TOLERANCE_C`.

    Returns
    -------
    slot_c : `float` or `None`
        The slot's middle, or `None` if the temperature is unknown.
    """
    if tolerance_c is None:
        tolerance_c = resolve(DEFAULT_DARK_TEMPERATURE_TOLERANCE_C).value
    if temperature_c is None or not math.isfinite(temperature_c):
        return None
    if tolerance_c <= 0:
        return round(temperature_c, 1)
    return round(temperature_c / tolerance_c) * tolerance_c


def calibration_setting_key(
    gain: Any,
    offset: Any = None,
    binning: Any = None,
    temperature_c: float | None = None,
    temperature_tolerance_c: float | None = None,
) -> str:
    """Build the library key for a calibration frame's camera settings.

    A camera's offset is a baseline added to every pixel before it is
    digitized. A frame taken at one offset cannot calibrate frames taken at
    another, and at offset 0 much of the noise is clipped away, so the two
    settings must not share a slot in the library. The same holds for the
    gain, for the binning (a 2x2 frame has different pixels from a 1x1 one),
    and, for a dark, for the sensor temperature (dark current roughly doubles
    every few degrees).

    Two settings are not in the key. A dark's exposure is filed separately,
    inside its key. The readout mode (how some cameras read out the sensor) is
    not tracked, because the ZWO ASI533MM Pro frames name none in their header;
    a camera that does record one would need it here.

    Parameters
    ----------
    gain : `Any`
        The gain or ISO, as written in the frame header.
    offset : `Any`, optional
        The camera offset. `None`, zero, or text that is not a number adds
        nothing to the key.
    binning : `Any`, optional
        The binning, such as ``"2x2"`` (see `normalize_binning`). `None` or
        1x1 adds nothing to the key.
    temperature_c : `float`, optional
        The sensor temperature of a dark frame. It is rounded to a slot
        `temperature_tolerance_c` wide (see `temperature_slot_c`). Leave it
        out for bias and flat frames and for darks with no temperature.
    temperature_tolerance_c : `float`, optional
        The slot width in degrees C. Defaults to
        `DEFAULT_DARK_TEMPERATURE_TOLERANCE_C`.

    Returns
    -------
    key : `str`
        The gain as text, followed by ``@offset=<offset>`` when the offset is
        a nonzero number, ``@bin=<binning>`` when the binning is not 1x1, and
        ``@temp=<slot>`` when a temperature is given.
    """
    if temperature_tolerance_c is None:
        temperature_tolerance_c = resolve(DEFAULT_DARK_TEMPERATURE_TOLERANCE_C).value
    key = str(gain)
    offset_value = _as_float(offset)
    # A missing or zero offset adds nothing to the key.
    if offset_value:
        key += f"@{_OFFSET_KEY_NAME}={offset_value:g}"
    if binning is not None and normalize_binning(binning) != UNBINNED:
        key += f"@{_BINNING_KEY_NAME}={normalize_binning(binning)}"
    slot = temperature_slot_c(temperature_c, temperature_tolerance_c)
    if slot is not None:
        key += f"@{_TEMPERATURE_KEY_NAME}={slot:g}"
    return key


@dataclass(frozen=True)
class CalibrationSetting:
    """The camera settings that a library key stands for.

    Attributes
    ----------
    gain : `str`
        The gain (or ISO) setting, as text.
    offset : `float`
        The camera offset (0.0 when the key has none).
    binning : `str`
        The binning, such as ``"2x2"`` (``"1x1"`` when the key has none).
    temperature_c : `float` or `None`
        The middle of the key's temperature slot, or `None` when the key has
        no temperature (every bias and flat key, and darks filed before the
        temperature was tracked or whose header had none).
    """

    gain: str
    offset: float
    binning: str
    temperature_c: float | None


def parse_calibration_setting_key(key: str) -> CalibrationSetting:
    """Read a library key back into the settings it stands for.

    Parameters
    ----------
    key : `str`
        A key made by `calibration_setting_key`.

    Returns
    -------
    setting : `CalibrationSetting`
        The gain, offset, binning and temperature slot of the key.
    """
    gain, *parts = str(key).split("@")
    offset = 0.0
    binning = UNBINNED
    temperature_c = None
    for part in parts:
        name, _, value = part.partition("=")
        if name == _OFFSET_KEY_NAME:
            offset = _as_float(value) or 0.0
        elif name == _BINNING_KEY_NAME:
            binning = normalize_binning(value)
        elif name == _TEMPERATURE_KEY_NAME:
            temperature_c = _as_float(value)
    return CalibrationSetting(gain, offset, binning, temperature_c)


def split_calibration_setting_key(key: str) -> tuple[str, float]:
    """Split a library key back into its gain and offset.

    Parameters
    ----------
    key : `str`
        A key made by `calibration_setting_key`.

    Returns
    -------
    gain, offset : `tuple` [`str`, `float`]
        The gain text, and the offset (0.0 when the key has none).
    """
    setting = parse_calibration_setting_key(key)
    return setting.gain, setting.offset


def _is_same_setting(key: str, gain: Any, offset: Any) -> bool:
    """Tell whether a library key is the given gain and offset.

    Gains are compared as numbers when both are numbers ("0" equals "0.0"),
    and as text otherwise (an ISO such as "800"). Binning and temperature are
    not compared here.

    Returns
    -------
    is_same : `bool`
        `True` if the key's gain and offset both match.
    """
    key_gain, key_offset = split_calibration_setting_key(key)
    key_gain_number, wanted_gain_number = _as_float(key_gain), _as_float(gain)
    if key_gain_number is not None and wanted_gain_number is not None:
        gain_matches = key_gain_number == wanted_gain_number
    else:
        gain_matches = key_gain.strip() == str(gain).strip()
    wanted_offset = _as_float(offset)
    return gain_matches and key_offset == (0.0 if wanted_offset is None else wanted_offset)


@dataclass(frozen=True)
class FlatGroup:
    """The flat frames filed under one set of settings.

    Attributes
    ----------
    telescope : `str`
        The telescope the flats were taken through.
    camera : `str`
        The camera name the flats are filed under.
    filter : `str`
        The filter name the flats are filed under.
    gain : `str`
        The gain (or ISO) setting, as text.
    offset : `float`
        The camera offset (0.0 when the flats record none).
    paths : `list` [`str`]
        The flat frame file paths.
    binning : `str`
        The binning the flats were taken at, such as ``"2x2"``.
    """

    telescope: str
    camera: str
    filter: str
    gain: str
    offset: float
    paths: list[str]
    binning: str = UNBINNED

    @property
    def key(self) -> str:
        """The set's name in `CalibrationLibrary.flat_measurements`.

        Returns
        -------
        key : `str`
            The telescope, camera, filter, gain, offset and binning.
        """
        return "|".join(
            map(str, (self.telescope, self.camera, self.filter, self.gain, self.offset, self.binning))
        )


@dataclass(frozen=True)
class DarkOrBiasGroup:
    """The dark or bias frames filed under one set of settings.

    A set is the unit a master frame is built from: every frame of one camera
    at one gain, offset and binning (and, for a dark, one temperature slot and
    one exposure).

    Attributes
    ----------
    kind : `str`
        ``"dark"`` or ``"bias"``.
    camera : `str`
        The camera name the frames are filed under.
    gain : `str`
        The gain (or ISO) setting, as text.
    offset : `float`
        The camera offset (0.0 when the key has none).
    binning : `str`
        The binning, such as ``"2x2"``.
    paths : `list` [`str`]
        The frame file paths.
    temperature_c : `float` or `None`
        The middle of a dark's temperature slot. `None` for a bias.
    exposure_s : `float` or `None`
        A dark's exposure. `None` for a bias.
    """

    kind: str
    camera: str
    gain: str
    offset: float
    binning: str
    paths: list[str]
    temperature_c: float | None = None
    exposure_s: float | None = None

    def has_setting_of(self, other: DarkOrBiasGroup) -> bool:
        """Tell whether another set has the same camera and settings.

        Parameters
        ----------
        other : `DarkOrBiasGroup`
            The set to compare with, such as the dark set a bias is wanted for.

        Returns
        -------
        same : `bool`
            `True` when the camera (ignoring case), gain, offset and binning
            agree. Temperature and exposure are not compared.
        """
        return (
            str(self.camera).casefold() == str(other.camera).casefold()
            and str(self.gain) == str(other.gain)
            and math.isclose(self.offset, other.offset)
            and self.binning == other.binning
        )


@dataclass(frozen=True)
class CalibrationSelection:
    """The calibration frames chosen for a batch of lights, and why.

    Attributes
    ----------
    frames : `list` [`str`]
        The chosen frame file paths. Empty when no frame fits, or when a
        blocking flag says none may be used.
    flags : `list` [`str`]
        One plain sentence for each mismatch that the library worked around:
        frames of another gain or offset, or a dark from another temperature,
        were used because nothing closer exists. The frames in `frames` are
        still applied.
    blocking_flags : `list` [`str`]
        One plain sentence for each mismatch that stopped the frames from
        being used at all (a binning mismatch). `frames` is empty then.
    chosen_settings : `list` [`CalibrationSetting`]
        The gain, offset and binning of each library slot the frames came
        from, so a caller can tell which settings the chosen frames were
        taken at. Filled for bias and flat selections.
    setting_flags : `list` [`str`]
        The sentences of `flags` that say the frames were taken at another
        gain or offset than the lights.
    """

    frames: list[str]
    flags: list[str] = field(default_factory=list)
    blocking_flags: list[str] = field(default_factory=list)
    chosen_settings: list[CalibrationSetting] = field(default_factory=list)
    setting_flags: list[str] = field(default_factory=list)


def _without_duplicates(paths: list[str]) -> list[str]:
    """Drop repeated paths from a list, keeping the first of each in order.

    The same file can be listed under more than one gain, offset or filter
    alias, and a frame that is listed twice is counted and stacked twice.

    Parameters
    ----------
    paths : `list` [`str`]
        Frame paths, possibly with repeats.

    Returns
    -------
    unique_paths : `list` [`str`]
        The paths with each one appearing once.
    """
    return list(dict.fromkeys(paths))


def _existing(paths: Iterable[str], validate_paths: bool) -> list[str]:
    """Keep only the paths whose files exist, when asked to.

    Returns
    -------
    kept : `list` [`str`]
        The paths without repeats, and without missing files when
        `validate_paths` is `True`.
    """
    unique = _without_duplicates(list(paths))
    return [path for path in unique if os.path.exists(path)] if validate_paths else unique


def _describe_settings(keys: Iterable[str]) -> str:
    """Name the gain and offset pairs that some library keys stand for.

    Returns
    -------
    text : `str`
        For example ``"gain 100, offset 30"``; several pairs are joined with
        " or ".
    """
    pairs = sorted({(setting.gain, setting.offset) for setting in map(parse_calibration_setting_key, keys)})
    return " or ".join(f"gain {gain}, offset {offset:g}" for gain, offset in pairs)


def _choose_slots(
    slots: dict[str, list[str]],
    gain: Any,
    offset: Any,
    binning: Any,
    kind: str,
    light_label: str,
) -> tuple[dict[str, list[str]], list[str], list[str]]:
    """Pick the library slots that can calibrate the lights.

    The binning must match exactly. If frames exist but none has the lights'
    binning, nothing is chosen and a blocking flag says why. Among the slots
    with the right binning, those at the lights' gain and offset are chosen
    when there are any. Otherwise every slot is chosen, with a soft flag,
    because a calibration frame at other settings is judged better than none.

    Parameters
    ----------
    slots : `dict` [`str`, `list` [`str`]]
        The slot keys that hold frames, with their file paths.
    gain : `Any`
        The lights' gain, or `None` to take every gain and offset without a
        flag (a caller that does not say what the lights used).
    offset : `Any`
        The lights' camera offset.
    binning : `Any`
        The lights' binning, or `None` to take every binning.
    kind : `str`
        ``"dark"``, ``"bias"`` or ``"flat"``, for the sentences.
    light_label : `str`
        How the sentences name the lights.

    Returns
    -------
    chosen, flags, blocking_flags : `tuple`
        The chosen slots with their paths, the soft flag sentences and the
        blocking flag sentences.
    """
    flags: list[str] = []
    blocking_flags: list[str] = []
    slots = {key: paths for key, paths in slots.items() if paths}
    if binning is not None:
        wanted_binning = normalize_binning(binning)
        same_binning = {
            key: paths
            for key, paths in slots.items()
            if parse_calibration_setting_key(key).binning == wanted_binning
        }
        if slots and not same_binning:
            others = sorted({parse_calibration_setting_key(key).binning for key in slots})
            blocking_flags.append(
                f"No {kind} was applied to {light_label}: they were taken at binning "
                f"{wanted_binning}, but the {kind} frames in the library were taken at binning "
                f"{' or '.join(others)}, and frames binned differently cannot calibrate each other."
            )
            return {}, flags, blocking_flags
        slots = same_binning
    if gain is None or not slots:
        return slots, flags, blocking_flags
    exact = {key: paths for key, paths in slots.items() if _is_same_setting(key, gain, offset)}
    if exact:
        return exact, flags, blocking_flags
    wanted_offset = _as_float(offset)
    offset_text = f"{0.0 if wanted_offset is None else wanted_offset:g}"
    flags.append(
        f"No {kind} frames matched gain {gain} and offset {offset_text}, "
        f"so {kind} frames taken at {_describe_settings(slots)} were applied to {light_label}."
    )
    return slots, flags, blocking_flags


def _dark_paths_at_exposure(exposure_slots: dict[str, Any], exposure: Any) -> list[str]:
    """Collect the dark frames whose exposure fits the lights'.

    Parameters
    ----------
    exposure_slots : `dict` [`str`, `list` [`str`]]
        One gain slot's darks, by exposure in seconds (as text).
    exposure : `Any`
        The lights' exposure in seconds; darks within 0.1 s of it are used.
        When `None` (or not a number), every exposure is used.

    Returns
    -------
    paths : `list` [`str`]
        The matching dark frame paths.
    """
    try:
        target_exposure = float(exposure) if exposure is not None else None
    except ValueError, TypeError:
        target_exposure = None
    collected: list[str] = []
    for exposure_key, file_list in exposure_slots.items():
        try:
            # Fuzzy exposure match (allow 0.1s jitter)
            if target_exposure is None or abs(float(exposure_key) - target_exposure) < 0.1:
                collected.extend(file_list)
        except ValueError, TypeError:
            # Fallback to exact string match
            if str(exposure) == exposure_key:
                collected.extend(file_list)
    return collected


def is_truncated_fits(hdu_list: Any, image_file: str) -> bool:
    """Say whether a FITS file ends before the data its header promises.

    The header gives the image's size, so the data must end a known number of
    bytes into the file. A file copied only in part is shorter than that. Its
    header still reads normally, so without this check the frame would join a
    master frame and could ruin it. On 2026-10-10 the library held one such
    bias frame (13 of 48 MB).

    Parameters
    ----------
    hdu_list : `astropy.io.fits.HDUList`
        The opened file.
    image_file : `str`
        The file's path, whose size is compared with the promised data end.

    Returns
    -------
    truncated : `bool`
        `True` when the file is shorter than its first image's data end.
    """
    file_info = hdu_list.fileinfo(0)
    if file_info is None:
        return False
    return int(file_info["datLoc"]) + int(file_info["datSpan"]) > os.path.getsize(image_file)


_DARK_TEMPERATURE_CACHE_SIZE = 4096
"""The most dark frames whose header temperatures are kept in memory.

A library holds a few thousand darks at most, and each kept entry is a path
and two numbers, so this covers a whole library in well under a megabyte.
"""

_dark_temperature_cache: OrderedDict[tuple[str, int, int], float | None] = OrderedDict()
_dark_temperature_cache_lock = threading.Lock()


def clear_dark_temperature_cache() -> None:
    """Forget every kept dark temperature, so the next read opens the files."""
    with _dark_temperature_cache_lock:
        _dark_temperature_cache.clear()


def _read_dark_temperature(path: str) -> float | None:
    """Read the sensor temperature a dark frame was taken at.

    A file's header temperature changes only when the file does, so each
    answer is kept in memory under the file's absolute path, modification
    time and size. Picking darks for many groups of lights reads the same
    darks again and again, and a kept answer needs only a ``stat`` call
    instead of opening the file. A file that cannot be read is not kept, so
    it is tried again next time.

    Parameters
    ----------
    path : `str`
        The dark frame.

    Returns
    -------
    temperature_c : `float` or `None`
        The temperature from the frame's header (see `header_temperature_c`),
        or `None` if the file cannot be read or records none.
    """
    try:
        status = os.stat(path)
    except OSError:
        return None
    key = (os.path.abspath(path), status.st_mtime_ns, status.st_size)
    with _dark_temperature_cache_lock:
        if key in _dark_temperature_cache:
            _dark_temperature_cache.move_to_end(key)
            return _dark_temperature_cache[key]
    try:
        temperature_c = header_temperature_c(read_header(path, first_hdu_only=True))
    except FITS_READ_ERRORS:
        return None
    with _dark_temperature_cache_lock:
        _dark_temperature_cache[key] = temperature_c
        _dark_temperature_cache.move_to_end(key)
        while len(_dark_temperature_cache) > _DARK_TEMPERATURE_CACHE_SIZE:
            _dark_temperature_cache.popitem(last=False)
    return temperature_c


def dark_temperature_flag(
    light_temperature_c: float,
    dark_paths: list[str],
    tolerance_c: float | None = None,
    light_label: str = _DEFAULT_LIGHT_LABEL,
) -> str | None:
    """Say whether a dark master is too far from the lights' temperature.

    Every dark's own ``CCD-TEMP`` is read, not only the first. The master is
    the combination of all of them, so its temperature is their mean. The
    sentence also gives the coldest and warmest dark, because a master built
    from darks that span a wide range hides how each frame behaves.

    Parameters
    ----------
    light_temperature_c : `float`
        The lights' sensor temperature in degrees C (for example the mean over
        the batch).
    dark_paths : `list` [`str`]
        The dark frames that make the master.
    tolerance_c : `float`, optional
        How many degrees C the master may differ from the lights. Defaults to
        `DEFAULT_DARK_TEMPERATURE_TOLERANCE_C`.
    light_label : `str`, optional
        How the sentence names the lights.

    Returns
    -------
    flag : `str` or `None`
        One sentence naming the lights' temperature, the master's temperature
        and the tolerance when the master is farther away than the tolerance.
        `None` when it is within the tolerance, or when no dark records a
        temperature (there is nothing to judge).
    """
    if tolerance_c is None:
        tolerance_c = resolve(DEFAULT_DARK_TEMPERATURE_TOLERANCE_C).value
    temperatures = [t for t in map(_read_dark_temperature, dark_paths) if t is not None]
    if not temperatures:
        return None
    master_temperature_c = sum(temperatures) / len(temperatures)
    if is_dark_calibration_temperature_compatible(light_temperature_c, master_temperature_c, tolerance_c):
        return None
    difference_c = abs(light_temperature_c - master_temperature_c)
    return (
        f"No dark frame was within {tolerance_c:g} C of {light_label}, which were taken at "
        f"{light_temperature_c:.1f} C, so the nearest dark master, taken at "
        f"{master_temperature_c:.1f} C ({len(temperatures)} dark frame(s) from "
        f"{min(temperatures):.1f} to {max(temperatures):.1f} C), was applied, "
        f"{difference_c:.1f} C away."
    )


class CalibrationLibrary(BaseModel):
    """Store dark, flat, and bias calibration frames."""

    model_config = ConfigDict(populate_by_name=True, arbitrary_types_allowed=True)

    dark_frames: dict[str, Any] = Field(default_factory=dict)
    flat_frames: dict[str, Any] = Field(default_factory=dict)
    bias_frames: dict[str, Any] = Field(default_factory=dict)
    # The file state each dark and bias frame had when its quality was last
    # measured, by the frame's quality subject id (which does not change when
    # the frames root moves). Each value holds ``size`` (bytes),
    # ``modified_ns`` (the last-change time in nanoseconds) and ``metric_set``
    # (the fingerprint of the metrics measured). A frame whose file still
    # matches its stamp is not read again. Flats have no stamps: they are not
    # measured frame by frame.
    measurement_stamps: dict[str, dict[str, Any]] = Field(default_factory=dict)

    # The dark frames to warn about or leave out, by file path. Each value
    # holds ``verdict`` (``"warn"`` or ``"omit"``) and ``reason`` (one plain
    # sentence). The dark defect job writes it (see
    # `pipelines/stacking/dark_defect_run.py`) after it measures each dark
    # against its set's median. A frame marked ``omit`` is not chosen for a
    # master, a frame marked ``warn`` is chosen and the sentence reaches the
    # stack's warnings. The file itself is never moved, so removing the entry
    # puts the frame back.
    dark_defect_verdicts: dict[str, dict[str, str]] = Field(default_factory=dict)

    # The darks a person put back with `calibration.frames.restore`. The
    # defect job may warn about them but never leaves them out again.
    darks_kept_by_hand: list[str] = Field(default_factory=list)

    # What was measured on each set of flats, by the set's key (see
    # `FlatGroup.key`). Each value holds ``assessment`` (the fields of
    # `FlatSetAssessment`), ``basis`` (the limits it was judged by) and
    # ``frames`` (each file's size and last-change time when it was read).
    flat_measurements: dict[str, dict[str, Any]] = Field(default_factory=dict)

    # When each frame was taken, in seconds since 1970, by file path; `None`
    # for a frame whose header gives no time. It is read with the header when
    # a frame is filed, so a listing opens no file.
    frame_times: dict[str, float | None] = Field(default_factory=dict)

    # Internal config state, excluded from serialization
    app_config: Any = Field(default=None, exclude=True)
    _lock: threading.RLock = PrivateAttr(default_factory=threading.RLock)
    # Held while the folders are read, so two runs do not mix up what is new.
    _folder_lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)
    # Held while frames are measured, so two downloads that end together do
    # not measure the same frames twice.
    _measuring_lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)

    def __init__(self, app_config=None, **data) -> None:  # ruff: ignore[missing-type-function-argument, missing-type-kwargs]
        """Initialize calibration library with optional shared config."""
        super().__init__(**data)
        if app_config is None:
            from astrometricslib.foundation.config import get_configuration

            self.app_config = get_configuration()
        else:
            self.app_config = app_config
        # Data is loaded explicitly by the container now, but we keep
        # safety check
        if self.app_config:
            self.load_library()

    def load_library(self) -> None:
        """Load the calibration library from the JSON file."""
        if not self.app_config:
            return

        try:
            with self._lock:
                file_path = self.app_config.get_library_file_path("calibration_frames.json")
                if os.path.exists(file_path):
                    with open(file_path, encoding="utf8") as file_obj:
                        calibration_info = json.load(file_obj)
                        self.deserialize(calibration_info)
        except OSError, ValueError, KeyError, TypeError:
            logger.exception("Could not load calibration_frames.json")

    def save_library(self) -> None:
        """Save calibration library.

        Frames filed before their times were kept get them first, so the old
        headers are read once, by the first run that changes the library.
        """
        if not self.app_config:
            return
        for path in self._listed_paths():
            self.frame_time(path)

        try:
            with self._lock:
                file_path = self.app_config.get_library_file_path("calibration_frames.json")
                library_files.make_folder(os.path.dirname(file_path), exist_ok=True)
                with library_files.open_for_writing(file_path, "w", encoding="utf8") as file_obj:
                    json.dump(self.serialize(), file_obj, indent=4)
        except OSError, ValueError, TypeError:
            logger.exception("Could not save calibration_frames.json")

    def _listed_paths(self) -> list[str]:
        """List every frame the library files.

        Returns
        -------
        paths : `list` [`str`]
            Darks, biases and flats.
        """

        def walk(node: Any) -> Iterator[str]:
            """Give the paths under one level of an index.

            Yields
            ------
            path : `str`
                One frame.
            """
            if isinstance(node, dict):
                for child in node.values():
                    yield from walk(child)
            elif isinstance(node, list):
                yield from node

        with self._lock:
            return [*walk(self.dark_frames), *walk(self.bias_frames), *walk(self.flat_frames)]

    def serialize(self) -> dict[str, Any]:
        """Serialize this calibration library to a plain dict.

        Returns
        -------
        data : `dict`
            Plain dict representation of this calibration library.
        """
        return self.model_dump()

    def deserialize(self, object_info: dict[str, Any]) -> None:
        """Populate this calibration library from a serialized dict.

        Parameters
        ----------
        object_info : `dict`
            A dict as produced by `serialize`, mapping field names
            (``dark_frames``, ``flat_frames``, ``bias_frames``) to
            their values. Non-dict input and empty/falsy values are
            silently ignored.
        """
        if not isinstance(object_info, dict):
            return
        for property_id, value in object_info.items():
            if hasattr(self, property_id) and value:
                setattr(self, property_id, value)

    def _get_iso_gain(self, header) -> str:  # ruff: ignore[missing-type-function-argument]
        """Extract ISO or GAIN from header.

        Returns
        -------
        iso_or_gain : `str`
            The resolved ISO/GAIN value as a string.
        """
        iso = header.get("ISOSPEED")
        if iso is None:
            iso = header.get("GAIN")
        if iso is None:
            iso = "800"
        return str(iso)

    def _get_offset(self, header) -> Any:  # ruff: ignore[missing-type-function-argument]
        """Extract the camera offset from a header.

        Returns
        -------
        offset : `Any`
            The ``OFFSET`` value, else ``BLKLEVEL``, else `None` when the
            header records neither.
        """
        offset = header.get("OFFSET")
        return header.get("BLKLEVEL") if offset is None else offset

    def _get_camera_name(self, header: Any) -> str:
        """Give the camera name to file a calibration frame under.

        Parameters
        ----------
        header : `Any`
            The image header.

        Returns
        -------
        camera_name : `str`
            The camera's ``record_name`` from its profile, which is the
            spelling frame records use, or the header's own text when the
            camera has none.
        """
        return record_name_for_camera(header.get("INSTRUME", header.get("CAMERA", "Unknown")))

    def add_dark_frame(self, image_file: str) -> None:
        """Add a dark frame to the library.

        The dark is filed under its camera, then its setting key (gain,
        offset, binning and temperature slot; see `calibration_setting_key`),
        then its exposure.

        Parameters
        ----------
        image_file : `str`
            Path to the dark frame. Files that are not FITS are ignored.
        """
        if not image_file.lower().endswith((".fits", ".fit")):
            return

        try:
            with fits.open(image_file, memmap=False) as hdu_list:
                if is_truncated_fits(hdu_list, image_file):
                    logger.warning(
                        "Not adding dark frame %s: the file is shorter than its header says.",
                        image_file,
                    )
                    return
                header_info = hdu_list[0].header
                camera = self._get_camera_name(header_info)
                iso_speed = calibration_setting_key(
                    self._get_iso_gain(header_info),
                    self._get_offset(header_info),
                    binning=header_binning(header_info),
                    temperature_c=header_temperature_c(header_info),
                )
                exposure_time = str(header_info.get("EXPTIME", "30.0"))

                with self._lock:
                    self.frame_times[image_file] = timestamp_from_header(header_info)
                    camera_slots = self.dark_frames.setdefault(camera, {})
                    frames = camera_slots.setdefault(iso_speed, {}).setdefault(exposure_time, [])
                    if image_file not in frames:
                        frames.append(image_file)
        except FITS_READ_ERRORS:
            logger.exception("Error adding dark frame %s", image_file)

    def add_bias_frame(self, image_file: str) -> None:
        """Add a bias frame to the library.

        The bias is filed under its camera, then its setting key (gain,
        offset and binning). A bias frame has no temperature slot, because
        the library does not treat the bias level as temperature dependent.

        Parameters
        ----------
        image_file : `str`
            Path to the bias frame. Files that are not FITS are ignored.
        """
        if not image_file.lower().endswith((".fits", ".fit")):
            return

        try:
            with fits.open(image_file, memmap=False) as hdu_list:
                if is_truncated_fits(hdu_list, image_file):
                    logger.warning(
                        "Not adding bias frame %s: the file is shorter than its header says.",
                        image_file,
                    )
                    return
                header_info = hdu_list[0].header
                camera = self._get_camera_name(header_info)
                iso_speed = calibration_setting_key(
                    self._get_iso_gain(header_info),
                    self._get_offset(header_info),
                    binning=header_binning(header_info),
                )

                with self._lock:
                    self.frame_times[image_file] = timestamp_from_header(header_info)
                    camera_slots = self.bias_frames.setdefault(camera, {})
                    frames = camera_slots.setdefault(iso_speed, [])
                    if image_file not in frames:
                        frames.append(image_file)
        except FITS_READ_ERRORS:
            logger.exception("Error adding bias frame %s", image_file)

    def add_flat_frame(self, image_file: str, telescope: str = "Unknown") -> None:
        """Add a flat frame to the library.

        The flat is filed under its telescope, camera and filter, then its
        setting key (gain, offset and binning).

        Parameters
        ----------
        image_file : `str`
            Path to the flat frame. Files that are not FITS are ignored.
        telescope : `str`, optional
            The telescope the flat was taken through.
        """
        if not image_file.lower().endswith((".fits", ".fit")):
            return

        from astrometricslib._internal.drivers.filter_detection import get_filter_type

        try:
            with fits.open(image_file, memmap=False) as hdu_list:
                if is_truncated_fits(hdu_list, image_file):
                    logger.warning(
                        "Not adding flat frame %s: the file is shorter than its header says.",
                        image_file,
                    )
                    return
                header_info = hdu_list[0].header
                camera = self._get_camera_name(header_info)

                filter_type = get_filter_type(header_info)
                filter_val = filter_type.value if hasattr(filter_type, "value") else str(filter_type)
                iso_speed = calibration_setting_key(
                    self._get_iso_gain(header_info),
                    self._get_offset(header_info),
                    binning=header_binning(header_info),
                )

                with self._lock:
                    self.frame_times[image_file] = timestamp_from_header(header_info)
                    filter_slots = (
                        self.flat_frames
                        .setdefault(telescope, {})
                        .setdefault(camera, {})
                        .setdefault(filter_val, {})
                    )
                    frames = filter_slots.setdefault(iso_speed, [])
                    if image_file not in frames:
                        frames.append(image_file)
        except FITS_READ_ERRORS:
            logger.exception("Error adding flat frame %s", image_file)

    def _find_camera_key(self, frame_dict: dict[str, Any], camera: str) -> str | None:
        """Find the key a camera is filed under, allowing fuzzy matching.

        Returns
        -------
        camera_key : `str` or `None`
            The matching key, or `None` if no key matches.
        """
        if not camera or camera == "Unknown":
            # Fallback to first camera if only one exists
            if len(frame_dict) == 1:
                return next(iter(frame_dict))
            return None

        if camera in frame_dict:
            return camera

        # The same camera under another spelling: "Nikon D5300" is
        # "Nikon DSLR DSC D5300", found through the camera's profile.
        wanted_identity = camera_identity(camera)
        for key in frame_dict:
            if camera_identity(key) == wanted_identity:
                return key

        # Partial names: a name that is part of another, or contains it.
        for key in frame_dict:
            if camera.upper() in key.upper() or key.upper() in camera.upper():
                return key

        return None

    def _get_camera_dict(self, frame_dict: dict[str, Any], camera: str) -> dict[str, Any]:
        """Find camera data in `frame_dict`, allowing fuzzy matching.

        Returns
        -------
        camera_data : `dict`
            The matching camera's frame data, or an empty dict if no
            match is found.
        """
        camera_key = self._find_camera_key(frame_dict, camera)
        return {} if camera_key is None else frame_dict[camera_key]

    def select_dark_frames(
        self,
        camera: str | None = None,
        exposure: Any | None = None,
        validate_paths: bool = True,
        iso: Any | None = None,
        offset: Any | None = None,
        binning: Any | None = None,
        temperature_c: float | None = None,
        temperature_tolerance_c: float | None = None,
        light_label: str = _DEFAULT_LIGHT_LABEL,
        flag_log_level: int = logging.WARNING,
    ) -> CalibrationSelection:
        """Choose the dark frames for a batch of lights, and how well they fit.

        The darks are narrowed in this order:

        1. **Exposure.** Darks within 0.1 s of the lights' exposure are kept.
        2. **Binning.** The lights' binning must match exactly. If darks fit
           the exposure but none has the lights' binning, no dark is chosen
           and a blocking flag says why.
        3. **Gain and offset.** Darks at the lights' gain and offset are
           kept. If there are none, darks at every other gain and offset are
           used, with a soft flag naming both.
        4. **Temperature.** Of the temperature slots that remain, the one
           nearest the lights' temperature is used (ties go to the colder
           slot, because a warmer dark would over-subtract). The header of
           every dark in it is read, and if the mean is farther from the
           lights than `temperature_tolerance_c`, a soft flag names both
           temperatures and the tolerance. Darks with no recorded
           temperature are used only when no dark has one. A dark filed
           under a key with no temperature (a library saved before
           temperatures were tracked) is placed in a slot by its own
           ``CCD-TEMP`` header, so an old library never pools temperatures.

        Parameters
        ----------
        camera : `str`, optional
            The camera name.
        exposure : `Any`, optional
            The light frames' exposure in seconds. When `None`, every
            exposure is used.
        validate_paths : `bool`, optional
            Drop files that no longer exist, by default `True`.
        iso : `Any`, optional
            The light frames' gain or ISO. When `None`, every gain and offset
            is used with no flag.
        offset : `Any`, optional
            The light frames' camera offset.
        binning : `Any`, optional
            The light frames' binning, such as ``"2x2"``. When `None`, every
            binning is used with no flag.
        temperature_c : `float`, optional
            The light frames' sensor temperature in degrees C (for example
            their mean). When `None`, it is unknown: if the darks span
            several temperature slots, the slot with the most darks is used,
            with a soft flag.
        temperature_tolerance_c : `float`, optional
            How many degrees C the dark master may differ from the lights
            before it is flagged. Defaults to
            `DEFAULT_DARK_TEMPERATURE_TOLERANCE_C`.
        light_label : `str`, optional
            How the flag sentences name the lights.
        flag_log_level : `int`, optional
            The log level of the flag sentences, by default
            `logging.WARNING`. A query that only shows the choice, and
            returns the flags itself, passes `logging.DEBUG`.

        Returns
        -------
        selection : `CalibrationSelection`
            The dark file paths, with the soft and blocking flag sentences.
        """
        if temperature_tolerance_c is None:
            temperature_tolerance_c = resolve(DEFAULT_DARK_TEMPERATURE_TOLERANCE_C).value
        return self._select_dark_frames(
            camera,
            exposure,
            validate_paths,
            iso,
            offset,
            binning,
            temperature_c,
            temperature_tolerance_c,
            light_label,
            judge_temperature=True,
            flag_log_level=flag_log_level,
        )

    def _select_dark_frames(
        self,
        camera: str | None,
        exposure: Any | None,
        validate_paths: bool,
        iso: Any | None,
        offset: Any | None,
        binning: Any | None,
        temperature_c: float | None,
        temperature_tolerance_c: float,
        light_label: str,
        judge_temperature: bool,
        flag_log_level: int = logging.WARNING,
    ) -> CalibrationSelection:
        """Do the work of `select_dark_frames`, or skip the temperature.

        Parameters
        ----------
        camera, exposure, validate_paths, iso, offset, binning
            As in `select_dark_frames`.
        temperature_c, temperature_tolerance_c, light_label
            As in `select_dark_frames`.
        judge_temperature : `bool`
            When `False`, every temperature slot is used and no temperature
            flag is made (the way `get_dark_frames` works when it is given no
            temperature).
        flag_log_level : `int`, optional
            As in `select_dark_frames`.

        Returns
        -------
        selection : `CalibrationSelection`
            The dark file paths, with the soft and blocking flag sentences.
        """
        with self._lock:
            camera_data = self._get_camera_dict(self.dark_frames, camera)
            slots = {
                setting_key: _existing(_dark_paths_at_exposure(exposure_slots, exposure), validate_paths)
                for setting_key, exposure_slots in camera_data.items()
                if isinstance(exposure_slots, dict)
            }
        chosen, flags, blocking_flags = _choose_slots(slots, iso, offset, binning, "dark", light_label)
        setting_flags = list(flags)

        by_temperature: dict[float | None, list[str]] = {}
        for setting_key, paths in chosen.items():
            slot_c = parse_calibration_setting_key(setting_key).temperature_c
            if slot_c is None and judge_temperature:
                # A key with no temperature comes from a library saved before
                # temperatures were tracked, or from darks that record none.
                # Read each dark's own header so that an old library file
                # cannot pool darks of every temperature into one master.
                for path in paths:
                    header_slot_c = temperature_slot_c(_read_dark_temperature(path), temperature_tolerance_c)
                    by_temperature.setdefault(header_slot_c, []).append(path)
                continue
            by_temperature.setdefault(slot_c, []).extend(paths)
        recorded = {slot_c: paths for slot_c, paths in by_temperature.items() if slot_c is not None}

        if not judge_temperature or not recorded:
            frames = [path for paths in chosen.values() for path in paths]
        elif temperature_c is None:
            # Largest set first; the colder slot wins a tie.
            slot_c = max(recorded, key=lambda slot: (len(recorded[slot]), -slot))
            frames = recorded[slot_c]
            if len(recorded) > 1:
                flags.append(
                    f"The temperature of {light_label} is not recorded and the library holds darks "
                    f"at {len(recorded)} temperatures ({', '.join(f'{s:g} C' for s in sorted(recorded))}), "
                    f"so the {len(frames)} dark frame(s) near {slot_c:g} C, the largest set, were "
                    f"applied without a temperature check."
                )
        else:
            slot_c = min(recorded, key=lambda slot: (abs(slot - temperature_c), slot))
            frames = recorded[slot_c]
            temperature_flag = dark_temperature_flag(
                temperature_c, _without_duplicates(frames), temperature_tolerance_c, light_label
            )
            if temperature_flag is not None:
                flags.append(temperature_flag)

        for flag in [*flags, *blocking_flags]:
            logger.log(flag_log_level, flag)
        return CalibrationSelection(
            _without_duplicates(frames), flags, blocking_flags, setting_flags=setting_flags
        )

    def get_dark_frames(
        self,
        camera: str | None = None,
        exposure: Any | None = None,
        validate_paths: bool = True,
        iso: Any | None = None,
        offset: Any | None = None,
        binning: Any | None = None,
        temperature_c: float | None = None,
    ) -> list[str]:
        """Retrieve dark frames for a camera, exposure and settings.

        This is `select_dark_frames` without the flags. Darks taken at the
        given gain and camera offset are used when there are any for the
        exposure. When there are none, darks from every other gain and offset
        are used instead, with a warning, since a mismatched dark is judged
        better than none. A binning that no dark has gives an empty list.
        When `iso` is not given, every gain and offset is used. When
        `binning` is not given, every binning is used. When `temperature_c`
        is not given, darks at every temperature are returned together, so
        pass it unless the aim is to list everything.

        Parameters
        ----------
        camera : `str`, optional
            The camera name.
        exposure : `Any`, optional
            The light frames' exposure in seconds; darks within 0.1 s of it
            are used. When `None`, every exposure is used.
        validate_paths : `bool`, optional
            Drop files that no longer exist, by default `True`.
        iso : `Any`, optional
            The light frames' gain or ISO.
        offset : `Any`, optional
            The light frames' camera offset.
        binning : `Any`, optional
            The light frames' binning, such as ``"2x2"``.
        temperature_c : `float`, optional
            The light frames' sensor temperature in degrees C.

        Returns
        -------
        frames : `list` [`str`]
            Matching dark frame file paths, filtered to existing
            files if `validate_paths` is `True`.
        """
        return self._select_dark_frames(
            camera,
            exposure,
            validate_paths,
            iso,
            offset,
            binning,
            temperature_c,
            resolve(DEFAULT_DARK_TEMPERATURE_TOLERANCE_C).value,
            _DEFAULT_LIGHT_LABEL,
            judge_temperature=temperature_c is not None,
        ).frames

    def select_bias_frames(
        self,
        camera: str | None = None,
        validate_paths: bool = True,
        iso: Any | None = None,
        offset: Any | None = None,
        binning: Any | None = None,
        light_label: str = _DEFAULT_LIGHT_LABEL,
        flag_log_level: int = logging.WARNING,
    ) -> CalibrationSelection:
        """Choose the bias frames for a batch of lights, and how well they fit.

        The binning must match exactly; if bias frames exist but none has the
        lights' binning, none is chosen and a blocking flag says why. Bias
        frames at the lights' gain and offset are used when there are any;
        otherwise every gain and offset is used, with a soft flag. Bias
        frames have no temperature slot.

        Parameters
        ----------
        camera : `str`, optional
            The camera name.
        validate_paths : `bool`, optional
            Drop files that no longer exist, by default `True`.
        iso : `Any`, optional
            The light frames' gain or ISO. When `None`, every gain and offset
            is used with no flag.
        offset : `Any`, optional
            The light frames' camera offset.
        binning : `Any`, optional
            The light frames' binning, such as ``"2x2"``. When `None`, every
            binning is used with no flag.
        light_label : `str`, optional
            How the flag sentences name the lights.
        flag_log_level : `int`, optional
            The log level of the flag sentences, by default
            `logging.WARNING`. A query that only shows the choice, and
            returns the flags itself, passes `logging.DEBUG`.

        Returns
        -------
        selection : `CalibrationSelection`
            The bias file paths, with the soft and blocking flag sentences.
        """
        with self._lock:
            camera_data = self._get_camera_dict(self.bias_frames, camera)
            slots = {
                setting_key: _existing(paths, validate_paths)
                for setting_key, paths in camera_data.items()
                if isinstance(paths, list)
            }
        chosen, flags, blocking_flags = _choose_slots(slots, iso, offset, binning, "bias", light_label)
        for flag in [*flags, *blocking_flags]:
            logger.log(flag_log_level, flag)
        frames = _without_duplicates([path for paths in chosen.values() for path in paths])
        return CalibrationSelection(
            frames,
            flags,
            blocking_flags,
            [parse_calibration_setting_key(key) for key in chosen],
            setting_flags=list(flags),
        )

    def get_bias_frames(
        self,
        camera: str | None = None,
        validate_paths: bool = True,
        iso: Any | None = None,
        offset: Any | None = None,
        binning: Any | None = None,
        **kwargs: Any,
    ) -> list[str]:
        """Retrieve bias frames for a camera, gain, offset and binning.

        This is `select_bias_frames` without the flags. Bias frames at the
        given gain and camera offset are used when there are any; otherwise
        every gain and offset is used, with a warning. A binning that no bias
        frame has gives an empty list. When `iso` is not given, every gain and
        offset is used. When `binning` is not given, every binning is used.

        Parameters
        ----------
        camera : `str`, optional
            The camera name.
        validate_paths : `bool`, optional
            Drop files that no longer exist, by default `True`.
        iso : `Any`, optional
            The light frames' gain or ISO.
        offset : `Any`, optional
            The light frames' camera offset.
        binning : `Any`, optional
            The light frames' binning, such as ``"2x2"``.

        Returns
        -------
        frames : `list` [`str`]
            Matching bias frame file paths, filtered to existing
            files if `validate_paths` is `True`.
        """
        return self.select_bias_frames(camera, validate_paths, iso, offset, binning).frames

    def select_flat_frames(
        self,
        telescope: str | None = None,
        camera: str | None = None,
        filter_type: Any | None = None,
        validate_paths: bool = True,
        iso: Any | None = None,
        offset: Any | None = None,
        binning: Any | None = None,
        light_label: str = _DEFAULT_LIGHT_LABEL,
        flag_log_level: int = logging.WARNING,
    ) -> CalibrationSelection:
        """Choose the flat frames for a batch of lights, and how well they fit.

        The binning must match exactly; if flats exist for the filter but none
        has the lights' binning, none is chosen and a blocking flag says why.
        Flats at the lights' gain and offset are used when there are any;
        otherwise every gain and offset is used, with a soft flag. When the
        flats this gives are fewer than the configured minimum for a master
        (`AppConfiguration.get_minimum_calibration_frames`), and the library
        holds that many at the lights' gain and another offset, with a bias
        at that offset, those are used instead, with no flag (see
        `_full_flat_set_with_own_bias`). With no such set, the few flats are
        used, and the stack is flagged for them. Flats have no temperature
        slot.

        Parameters
        ----------
        telescope : `str`, optional
            The telescope the flats were taken through. When the library has
            no flats for it, the first telescope's flats are used (so offline
            stacking works without telescope metadata).
        camera : `str`, optional
            The camera name.
        filter_type : `Any`, optional
            The filter. Older and newer names of the same filter match (see
            `FLAT_FILTER_ALIASES`).
        validate_paths : `bool`, optional
            Drop files that no longer exist, by default `True`.
        iso : `Any`, optional
            The light frames' gain or ISO. When `None`, every gain and offset
            is used with no flag.
        offset : `Any`, optional
            The light frames' camera offset.
        binning : `Any`, optional
            The light frames' binning, such as ``"2x2"``. When `None`, every
            binning is used with no flag.
        light_label : `str`, optional
            How the flag sentences name the lights.
        flag_log_level : `int`, optional
            The log level of the flag sentences, by default
            `logging.WARNING`. A query that only shows the choice, and
            returns the flags itself, passes `logging.DEBUG`.

        Returns
        -------
        selection : `CalibrationSelection`
            The flat file paths, with the soft and blocking flag sentences.
        """
        search_filters = flat_filter_names(filter_type)

        telescope_data = self.flat_frames.get(telescope, {})
        if not telescope_data and len(self.flat_frames) > 0:
            # Fallback to the first telescope if not found, to
            # support offline stacking without telescope metadata
            telescope_data = next(iter(self.flat_frames.values()))

        camera_data = self._get_camera_dict(telescope_data, camera)

        slots: dict[str, list[str]] = {}
        with self._lock:
            for f_name in search_filters:
                for setting_key, paths in camera_data.get(f_name, {}).items():
                    if isinstance(paths, list):
                        slots.setdefault(setting_key, []).extend(_existing(paths, validate_paths))
        chosen, flags, blocking_flags = _choose_slots(slots, iso, offset, binning, "flat", light_label)
        full = self._full_flat_set_with_own_bias(slots, chosen, camera, iso, offset, binning, validate_paths)
        if full:
            chosen, flags = full, []
        elif flags and self._flat_offset_is_compensated(chosen, camera, iso, offset, binning, validate_paths):
            flags = []
        for flag in [*flags, *blocking_flags]:
            logger.log(flag_log_level, flag)
        frames = _without_duplicates([path for paths in chosen.values() for path in paths])
        return CalibrationSelection(
            frames,
            flags,
            blocking_flags,
            [parse_calibration_setting_key(key) for key in chosen],
            setting_flags=list(flags),
        )

    def _full_flat_set_with_own_bias(
        self,
        slots: dict[str, list[str]],
        chosen: dict[str, list[str]],
        camera: str | None,
        iso: Any,
        offset: Any,
        binning: Any,
        validate_paths: bool,
    ) -> dict[str, list[str]]:
        """Find flats to use in place of too few.

        Parameters
        ----------
        slots : `dict` [`str`, `list` [`str`]]
            Every flat slot of the camera and filter, by library key.
        chosen : `dict` [`str`, `list` [`str`]]
            The slots chosen by the lights' settings.
        camera : `str`, optional
            The camera name.
        iso : `Any`
            The lights' gain or ISO. With `None` nothing is replaced.
        offset : `Any`
            The lights' camera offset.
        binning : `Any`
            The lights' binning.
        validate_paths : `bool`
            Whether the bias selections drop files that no longer exist.

        Returns
        -------
        full : `dict` [`str`, `list` [`str`]]
            The slots of one offset that hold enough frames for a master and
            have their own bias (see `_flat_offset_is_compensated`), the one
            with the most frames if several do. Empty when `chosen` holds
            enough frames, or no offset qualifies.
        """

        def frame_count(group: dict[str, list[str]]) -> int:
            """Count the frames of some slots, each file once.

            Returns
            -------
            count : `int`
                The number of different files.
            """
            return len({path for paths in group.values() for path in paths})

        if iso is None or not chosen:
            return {}
        minimum = self.app_config.get_minimum_calibration_frames()
        if frame_count(chosen) >= minimum:
            return {}
        # Without a gain, `_choose_slots` only keeps the lights' binning.
        usable, _, _ = _choose_slots(slots, None, None, binning, "flat", _DEFAULT_LIGHT_LABEL)
        by_setting: dict[tuple[str, float], dict[str, list[str]]] = {}
        for key, paths in usable.items():
            setting = parse_calibration_setting_key(key)
            by_setting.setdefault((setting.gain, setting.offset), {})[key] = paths
        full = [
            group
            for _, group in sorted(by_setting.items())
            if frame_count(group) >= minimum
            and self._flat_offset_is_compensated(group, camera, iso, offset, binning, validate_paths)
        ]
        return max(full, key=frame_count, default={})

    def _flat_offset_is_compensated(
        self,
        chosen: dict[str, list[str]],
        camera: str | None,
        iso: Any,
        offset: Any,
        binning: Any,
        validate_paths: bool,
    ) -> bool:
        """Tell whether flats at another offset have their own bias.

        A flat holds the camera's bias level, so a flat at another offset than
        the lights needs a bias at the flat's own offset. Stacking stages that
        bias for the flats (see `ImageProcessing._select_flat_bias_frames`).
        When it does, the offset difference changes nothing, so it is not a
        mismatch to report. This is true only when the flats differ from the
        lights in the offset alone (same gain, one flat offset), the library
        holds bias frames at the flats' gain and offset, and the lights have
        bias frames too (stacking stages the flat bias only then).

        Parameters
        ----------
        chosen : `dict` [`str`, `list` [`str`]]
            The flat slots chosen as a fallback, by library key.
        camera : `str`, optional
            The camera name.
        iso : `Any`
            The lights' gain or ISO.
        offset : `Any`
            The lights' camera offset.
        binning : `Any`
            The lights' binning.
        validate_paths : `bool`
            Whether the bias selections drop files that no longer exist.

        Returns
        -------
        compensated : `bool`
            `True` when the flats' own bias calibrates them, so the offset
            difference needs no flag.
        """
        settings = {(setting.gain, setting.offset) for setting in map(parse_calibration_setting_key, chosen)}
        if len(settings) != 1 or iso is None:
            return False
        ((flat_gain, flat_offset),) = settings
        flat_gain_number, light_gain_number = _as_float(flat_gain), _as_float(iso)
        if flat_gain_number is not None and light_gain_number is not None:
            same_gain = flat_gain_number == light_gain_number
        else:
            same_gain = str(flat_gain).strip() == str(iso).strip()
        if not same_gain:
            return False
        # Both only ask what the library holds; what stacking then applies,
        # it selects and logs itself.
        lights_bias = self.select_bias_frames(
            camera=camera,
            validate_paths=validate_paths,
            iso=iso,
            offset=offset,
            binning=binning,
            flag_log_level=logging.DEBUG,
        )
        if not lights_bias.frames:
            return False
        flat_bias = self.select_bias_frames(
            camera=camera,
            validate_paths=validate_paths,
            iso=flat_gain,
            offset=flat_offset,
            binning=binning,
            flag_log_level=logging.DEBUG,
        )
        return bool(flat_bias.frames) and not flat_bias.flags and not flat_bias.blocking_flags

    def get_flat_frames(
        self,
        telescope: str | None = None,
        camera: str | None = None,
        filter_type: Any | None = None,
        validate_paths: bool = True,
        iso: Any | None = None,
        offset: Any | None = None,
        binning: Any | None = None,
        **kwargs: Any,
    ) -> list[str]:
        """Retrieve flats for a telescope, camera, filter and settings.

        This is `select_flat_frames` without the flags. Flats at the given
        gain and camera offset are used when there are any for the filter;
        otherwise every gain and offset is used, with a warning. Too few for
        a master give way to a full set at another offset that has its own
        bias. A binning that no flat has gives an empty list. When `iso` is
        not given, every gain and offset is used. When `binning` is not
        given, every binning is used.

        Parameters
        ----------
        telescope : `str`, optional
            The telescope the flats were taken through.
        camera : `str`, optional
            The camera name.
        filter_type : `Any`, optional
            The filter.
        validate_paths : `bool`, optional
            Drop files that no longer exist, by default `True`.
        iso : `Any`, optional
            The light frames' gain or ISO.
        offset : `Any`, optional
            The light frames' camera offset.
        binning : `Any`, optional
            The light frames' binning, such as ``"2x2"``.

        Returns
        -------
        frames : `list` [`str`]
            Matching flat frame file paths, filtered to existing
            files if `validate_paths` is `True`.
        """
        return self.select_flat_frames(
            telescope, camera, filter_type, validate_paths, iso, offset, binning
        ).frames

    def list_flat_groups(
        self,
        telescope: str | None = None,
        camera: str | None = None,
        filter_type: Any = None,
        gain: Any = None,
        offset: Any = None,
        validate_paths: bool = True,
    ) -> list[FlatGroup]:
        """List the flat sets in the library, one per gain, offset and binning.

        Flats at different gains, offsets or binnings never mix in one group,
        because a flat only calibrates lights taken at the same settings.
        Leave an argument as `None` to include every value of it.

        Parameters
        ----------
        telescope : `str`, optional
            Only this telescope's flats.
        camera : `str`, optional
            Only this camera's flats. Other spellings of the name match.
        filter_type : `Any`, optional
            Only flats for this filter. Older and newer names of the same
            filter match (see `FLAT_FILTER_ALIASES`).
        gain : `Any`, optional
            Only flats at this gain.
        offset : `Any`, optional
            With `gain`, only flats at this camera offset.
        validate_paths : `bool`, optional
            Drop files that no longer exist, by default `True`. A group left
            with no files is dropped.

        Returns
        -------
        groups : `list` [`FlatGroup`]
            The matching flat sets, in the order the library holds them.
        """
        wanted_names = None
        if filter_type is not None:
            wanted_names = {name.upper() for name in flat_filter_names(filter_type)}
        groups = []
        with self._lock:
            for telescope_name, camera_index in self.flat_frames.items():
                if telescope is not None and telescope_name != telescope:
                    continue
                camera_key = None if camera is None else self._find_camera_key(camera_index, camera)
                if camera is not None and camera_key is None:
                    continue
                for camera_name, filter_index in camera_index.items():
                    if camera_key is not None and camera_name != camera_key:
                        continue
                    for filter_name, setting_index in filter_index.items():
                        if wanted_names is not None and filter_name.upper() not in wanted_names:
                            continue
                        for setting_key, paths in setting_index.items():
                            if gain is not None and not _is_same_setting(setting_key, gain, offset):
                                continue
                            kept = [p for p in paths if os.path.exists(p)] if validate_paths else list(paths)
                            if not kept:
                                continue
                            setting = parse_calibration_setting_key(setting_key)
                            group = FlatGroup(
                                telescope_name,
                                camera_name,
                                filter_name,
                                setting.gain,
                                setting.offset,
                                kept,
                                setting.binning,
                            )
                            groups.append(group)
        return groups

    def measurement_stamp(self, subject_id: str) -> dict[str, Any] | None:
        """Give the file state a frame had when its quality was measured.

        Parameters
        ----------
        subject_id : `str`
            The frame's quality subject id.

        Returns
        -------
        stamp : `dict` or `None`
            A copy of the stamp (``size``, ``modified_ns``, ``metric_set``), or
            `None` when the frame was never measured.
        """
        with self._lock:
            stamp = self.measurement_stamps.get(subject_id)
            return None if stamp is None else dict(stamp)

    def set_measurement_stamp(self, subject_id: str, size: int, modified_ns: int, metric_set: str) -> None:
        """Record the file state a frame was measured at.

        Parameters
        ----------
        subject_id : `str`
            The frame's quality subject id.
        size : `int`
            The file size in bytes, taken before the file was read, so a file
            that changed during the measurement still reads as changed.
        modified_ns : `int`
            The last-change time in nanoseconds, taken at the same moment.
        metric_set : `str`
            The fingerprint of the metrics that were measured.
        """
        with self._lock:
            self.measurement_stamps[subject_id] = {
                "size": size,
                "modified_ns": modified_ns,
                "metric_set": metric_set,
            }

    def replace_dark_defect_verdicts(
        self, judged_paths: Iterable[str], verdicts: dict[str, dict[str, str]]
    ) -> None:
        """Replace the dark defect verdicts of the frames that were judged.

        Parameters
        ----------
        judged_paths : `Iterable` [`str`]
            The frames the judging covered. Their old verdicts are dropped,
            so a frame that is now fine is no longer left out.
        verdicts : `dict` [`str`, `dict` [`str`, `str`]]
            The new ``warn`` and ``omit`` verdicts by path, each holding
            ``verdict`` and ``reason``.
        """
        with self._lock:
            for path in judged_paths:
                self.dark_defect_verdicts.pop(path, None)
            self.dark_defect_verdicts.update(verdicts)
            self._warn_about_kept_darks()

    def _warn_about_kept_darks(self) -> None:
        """Turn ``omit`` into ``warn`` for the darks a person put back."""
        for path in self.darks_kept_by_hand:
            verdict = self.dark_defect_verdicts.get(path)
            if verdict is not None and verdict.get("verdict") == "omit":
                self.dark_defect_verdicts[path] = {**verdict, "verdict": "warn"}

    def keep_darks(self, paths: Iterable[str]) -> None:
        """Use darks again that the defect job left out, for good.

        Parameters
        ----------
        paths : `Iterable` [`str`]
            The darks. A stack that uses one still warns about its defect.
        """
        with self._lock:
            self.darks_kept_by_hand = sorted({*self.darks_kept_by_hand, *paths})
            self._warn_about_kept_darks()

    def forget_frames(self, paths: Iterable[str], subject_ids: Iterable[str]) -> None:
        """Drop everything the index holds about frames whose files are gone.

        Parameters
        ----------
        paths : `Iterable` [`str`]
            The deleted files.
        subject_ids : `Iterable` [`str`]
            The ids their measurement stamps are kept by.
        """
        gone = set(paths)

        def without(node: Any) -> Any:
            """Copy an index without the files, and without empty groups.

            Returns
            -------
            kept : `Any`
                The rest of the index.
            """
            if isinstance(node, dict):
                return {name: kept for name, child in node.items() if (kept := without(child))}
            return [path for path in node if path not in gone] if isinstance(node, list) else node

        with self._lock:
            self.dark_frames = without(self.dark_frames)
            self.bias_frames = without(self.bias_frames)
            self.flat_frames = without(self.flat_frames)
            self.darks_kept_by_hand = [path for path in self.darks_kept_by_hand if path not in gone]
            for path in gone:
                self.dark_defect_verdicts.pop(path, None)
                self.frame_times.pop(path, None)
            for subject_id in subject_ids:
                self.measurement_stamps.pop(subject_id, None)

    def frame_time(self, path: str) -> float | None:
        """Say when a filed frame was taken.

        A frame filed before times were kept has its header read here, once.
        The answer is stored with the next save of the library.

        Parameters
        ----------
        path : `str`
            A frame the library lists.

        Returns
        -------
        taken : `float` or `None`
            Seconds since 1970, or `None` when the header gives no time or
            the file cannot be read.
        """
        with self._lock:
            if path in self.frame_times:
                return self.frame_times[path]
        try:
            taken = timestamp_from_header(fits.getheader(path, memmap=False))
        except FITS_READ_ERRORS:
            # A file that cannot be read now is tried again next time.
            return None
        with self._lock:
            self.frame_times[path] = taken
        return taken

    def without_omitted_darks(self, paths: Iterable[str]) -> list[str]:
        """Drop the darks the defect job marked ``omit``.

        Parameters
        ----------
        paths : `Iterable` [`str`]
            Dark file paths.

        Returns
        -------
        kept : `list` [`str`]
            The paths without the omitted ones, in the same order.
        """
        with self._lock:
            return [
                path for path in paths if self.dark_defect_verdicts.get(path, {}).get("verdict") != "omit"
            ]

    def apply_dark_defect_verdicts(self, selection: CalibrationSelection) -> CalibrationSelection:
        """Leave out the darks marked ``omit`` and flag each mark.

        Parameters
        ----------
        selection : `CalibrationSelection`
            A dark selection.

        Returns
        -------
        selection : `CalibrationSelection`
            The same selection when no chosen frame has a verdict. Otherwise
            a copy without the frames marked ``omit`` and with one flag
            sentence for each frame marked ``omit`` or ``warn``. When every
            frame is left out, `frames` is empty and the flags say why.
        """
        with self._lock:
            marks = {
                path: dict(self.dark_defect_verdicts[path])
                for path in selection.frames
                if path in self.dark_defect_verdicts
            }
        if not marks:
            return selection
        kept = [path for path in selection.frames if marks.get(path, {}).get("verdict") != "omit"]
        sentences = []
        for path, mark in marks.items():
            name = os.path.basename(path)
            if mark.get("verdict") == "omit":
                sentences.append(f"Dark frame {name} was left out of the master: {mark.get('reason', '')}.")
            else:
                sentences.append(f"Dark frame {name} is used with a warning: {mark.get('reason', '')}.")
        return CalibrationSelection(
            frames=kept,
            flags=[*selection.flags, *sentences],
            blocking_flags=list(selection.blocking_flags),
            chosen_settings=list(selection.chosen_settings),
            setting_flags=list(selection.setting_flags),
        )

    def list_calibration_sets(
        self, kind: str, camera: str | None = None, validate_paths: bool = True
    ) -> list[DarkOrBiasGroup]:
        """List the dark or bias sets in the library.

        Parameters
        ----------
        kind : `str`
            ``"dark"`` or ``"bias"``.
        camera : `str`, optional
            Only this camera's frames. Other spellings of the name match.
        validate_paths : `bool`, optional
            Drop files that no longer exist, by default `True`. A set left
            with no files is dropped.

        Returns
        -------
        sets : `list` [`DarkOrBiasGroup`]
            One set per camera, setting key and (for darks) exposure, in the
            order the library holds them.
        """
        index = self.dark_frames if kind == "dark" else self.bias_frames
        sets: list[DarkOrBiasGroup] = []
        with self._lock:
            camera_key = None if camera is None else self._find_camera_key(index, camera)
            if camera is not None and camera_key is None:
                return []
            for camera_name, setting_index in index.items():
                if camera_key is not None and camera_name != camera_key:
                    continue
                if not isinstance(setting_index, dict):
                    continue
                for setting_key, below in setting_index.items():
                    setting = parse_calibration_setting_key(setting_key)
                    # A dark's frames are filed one level deeper, by exposure.
                    if kind == "dark" and isinstance(below, dict):
                        groups = [(_as_float(exposure), paths) for exposure, paths in below.items()]
                    elif kind == "bias" and isinstance(below, list):
                        groups = [(None, below)]
                    else:
                        continue
                    for exposure_s, paths in groups:
                        if not isinstance(paths, list):
                            continue
                        kept = [p for p in paths if os.path.exists(p)] if validate_paths else list(paths)
                        if not kept:
                            continue
                        sets.append(
                            DarkOrBiasGroup(
                                kind=kind,
                                camera=camera_name,
                                gain=setting.gain,
                                offset=setting.offset,
                                binning=setting.binning,
                                paths=kept,
                                temperature_c=setting.temperature_c if kind == "dark" else None,
                                exposure_s=exposure_s,
                            )
                        )
        return sets

    def refresh_dark_frames(self, prune_missing: bool = False) -> None:
        """Rescan the dark-frames directory and re-add any FITS files found.

        Parameters
        ----------
        prune_missing : `bool`, optional
            If `True`, clear `dark_frames` before rescanning so
            entries for files that no longer exist are dropped, by
            default `False`.
        """
        if not self.app_config:
            return
        if prune_missing:
            self.dark_frames = {}

        image_file_path = self.app_config.get_frames_path() / "darks" / ""
        if not os.path.exists(image_file_path):
            return

        for root, _, files in os.walk(image_file_path):
            for file in files:
                file_path = os.path.join(root, file)
                if any(x in file_path for x in ["/Dark/", "/Bias/", "/Flat/"]):
                    continue
                if os.path.isfile(file_path):
                    self.add_dark_frame(file_path)

    def refresh_bias_frames(self, prune_missing: bool = False) -> None:
        """Rescan the bias-frames directory and re-add any FITS files found.

        Parameters
        ----------
        prune_missing : `bool`, optional
            If `True`, clear `bias_frames` before rescanning so
            entries for files that no longer exist are dropped, by
            default `False`.
        """
        if not self.app_config:
            return
        if prune_missing:
            self.bias_frames = {}

        image_file_path = self.app_config.get_frames_path() / "biases" / ""
        if not os.path.exists(image_file_path):
            return

        for root, _, files in os.walk(image_file_path):
            for file in files:
                file_path = os.path.join(root, file)
                if any(x in file_path for x in ["/Dark/", "/Bias/", "/Flat/"]):
                    continue
                if os.path.isfile(file_path):
                    self.add_bias_frame(file_path)

    def refresh_flat_frames(self, prune_missing: bool = False) -> None:
        """Rescan the flat-frames directory and re-add any FITS files found.

        Iterates each per-telescope subdirectory under the flats
        root, since flat frames are organized by telescope.

        Parameters
        ----------
        prune_missing : `bool`, optional
            If `True`, clear `flat_frames` before rescanning so
            entries for files that no longer exist are dropped, by
            default `False`.
        """
        if not self.app_config:
            return
        if prune_missing:
            self.flat_frames = {}

        base_flats_path = self.app_config.get_frames_path() / "flats" / ""
        if not os.path.exists(base_flats_path):
            return

        for telescope in os.listdir(base_flats_path):
            image_file_path = os.path.join(base_flats_path, telescope)
            if os.path.isdir(image_file_path):
                for root, _, files in os.walk(image_file_path):
                    for file in files:
                        file_path = os.path.join(root, file)
                        if any(x in file_path for x in ["/Dark/", "/Bias/", "/Flat/"]):
                            continue
                        if os.path.isfile(file_path):
                            self.add_flat_frame(file_path, telescope)


# Names a flat's filter may be filed under. Flat folders and FITS headers use
# older and newer names for the same filter, so a lookup for one name must
# also find the others. No filter and Luminance are different things: a
# Luminance filter blocks infrared and ultraviolet light, so its flat does
# not fit a picture taken with none.
FLAT_FILTER_ALIASES: dict[str, list[str]] = {
    "L": ["Luminance", "L"],
    "Luminance": ["Luminance", "L"],
    "SPEC": ["Star Analyzer 200", "SPEC", "SA200"],
    "Star Analyzer 200": ["Star Analyzer 200", "SPEC", "SA200"],
    "None": ["None", "NONE", ""],
    "NONE": ["None", "NONE", ""],
    "": ["None", "NONE", ""],
}


def flat_filter_names(filter_type: Any) -> list[str]:
    """List every name a flat for this filter may be filed under.

    Parameters
    ----------
    filter_type : `Any`
        A `FilterType` or a filter name.

    Returns
    -------
    names : `list` [`str`]
        The filter's own name first, then its aliases. A name with no
        aliases gives a list of just that name.
    """
    name = filter_type.value if hasattr(filter_type, "value") else str(filter_type)
    return list(FLAT_FILTER_ALIASES.get(name, [name]))


def is_dark_calibration_temperature_compatible(
    light_temperature_c: float | None,
    master_temperature_c: float | None,
    temperature_tolerance_c: float | None = None,
) -> bool:
    """Check if a dark master's capture temperature suits the light frames.

    Dark current (and so the correct pixel-level subtraction) changes
    with sensor temperature, so a dark captured at a very different
    temperature than the lights it calibrates can under- or
    over-subtract -- the latter shows up as Siril's "many negative
    pixels" warning. `get_dark_frames` does not consider temperature at
    all, so this is a separate, additive check for callers to apply
    once they already have a matched master in hand.

    Parameters
    ----------
    light_temperature_c : `float` or `None`
        A representative sensor temperature (e.g. the mean across the
        group) for the light frames being calibrated. `None` if it was
        never recorded.
    master_temperature_c : `float` or `None`
        The dark master's own capture temperature. `None` if it was
        never recorded.
    temperature_tolerance_c : `float`, optional
        How many degrees C apart they may be before this reports
        incompatible. Defaults to `DEFAULT_DARK_TEMPERATURE_TOLERANCE_C`.

    Returns
    -------
    is_compatible : `bool`
        True if either temperature is unknown (nothing to judge) or
        they are within tolerance of each other.
    """
    if temperature_tolerance_c is None:
        temperature_tolerance_c = resolve(DEFAULT_DARK_TEMPERATURE_TOLERANCE_C).value
    if light_temperature_c is None or master_temperature_c is None:
        return True
    return abs(light_temperature_c - master_temperature_c) <= temperature_tolerance_c
