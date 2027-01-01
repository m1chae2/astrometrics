"""Purpose: Say what is wrong with a picture as soon as it arrives.

Description: A night's pictures are checked one at a time, with the stacker's
own rules (`frame_set_aside.judge_batch_in_full`) over the pictures the night
has so far. The word is kept on the frame (``quality.verdict``) and may change
when more pictures arrive: a picture's starlight is compared with the clearest
pictures taken so far (`pre_processing.star_light`). It only describes: no
file moves and nothing is excluded.

A session is the frames of one target on one night with one camera, optic,
filter, exposure and gain. Reading a frame's pixels takes seconds, so what
was read is kept in the library (`kept_frame_checks`), where the stacker
reads it too.

Drift is read from the stars: each frame is matched to the first frame of the
current stretch. A new stretch starts after a meridian flip, a change of pier
side, a repointing or a long gap.
"""

import itertools
import logging
import math
import os
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import numpy as np

from astrometricslib.foundation.config import get_configuration
from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.run_abandonment import raise_if_abandoned
from astrometricslib.models.target import STAR_WIDTH_METHOD, FrameRecord, Target
from astrometricslib.models.tuned_parameter import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.shared.frame_grouping import frame_is_spectral
from astrometricslib.pipelines.shared.quality import raw_frame_check
from astrometricslib.pipelines.shared.quality.kept_frame_checks import kept_raw_frame_measurement
from astrometricslib.pipelines.stacking.pre_processing import frame_set_aside, star_light
from astrometricslib.utilities.exceptions import DATA_ERRORS
from astrometricslib.utilities.observing_night import observing_night_id

logger = logging.getLogger(__name__)

__all__ = ["VERDICTS", "judge_new_frames"]

VERDICTS = ("clouded", "trailed", "out_of_focus", "drifting")
"""What can be wrong, in the order one word is chosen when several hold. A
frame with none of them is ``"good"``."""

LIVE_MINIMUM_FRAMES = TunedParameter(
    name="stacking.live_minimum_frames",
    default=5,
    unit="frames",
    description="Fewest frames of a session before a new picture is judged.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
)
"""Fewer than the stacker's minimum: an early word is worth having and is
corrected when more frames arrive. A replay of 25 past sessions (1,040
frames, 2026-12-25) used 5."""

DRIFT_STEP_ARCSEC = TunedParameter(
    name="stacking.live_drift_step_arcsec",
    default=8.0,
    unit="arcsec per frame",
    description="Steady movement of the field per frame from which a session counts as drifting.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
)
"""The study of 2026-12-25 put the limit at 4 pixels per frame, on cameras of
1.9 and 2.0 arcseconds per pixel and exposures of 30 to 600 seconds. It is per
frame, not per minute, so a much shorter or longer exposure, or another mount,
is a reason to look at it again."""

DRIFT_WINDOW_FRAMES = TunedParameter(
    name="stacking.live_drift_window_frames",
    default=5,
    unit="frames",
    description="How many frames in a row the drift is judged over.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
)
"""Enough steps that dithering, which jumps to and fro, is not taken for a
drift."""

DRIFT_STRAIGHTNESS = TunedParameter(
    name="stacking.live_drift_straightness",
    default=0.8,
    unit="ratio",
    description="Net movement over path length from which a movement counts as one way.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
)
"""A drift goes one way (1.0); dithering and seeing wander."""

DRIFT_JUMP_FRACTION = TunedParameter(
    name="stacking.live_drift_jump_fraction",
    default=0.03,
    unit="× frame width",
    description="A step longer than this is a repointing, not a drift.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
)
"""Larger than a dither or an unguided step, smaller than a new framing."""

DRIFT_GAP_SECONDS = TunedParameter(
    name="stacking.live_drift_gap_seconds",
    default=1800,
    unit="seconds",
    description="A gap after which the drift is counted anew, and a session no longer runs.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
)
"""The mount has been pointed again, or the night stopped."""

BACKLOG_THREADS = 4
"""Frames read at once for a session that no longer runs. A running one is
read one frame at a time, so guiding and downloads keep the computer."""

_NUMBERS = ("star_count", "sky_median_adu", "bright_star_flux_adu", "width_px", "height_px", "colour_camera")

_lock = threading.Lock()


def judge_new_frames(
    target: Target,
    added: Sequence[FrameRecord],
    measure: Callable[[str], dict[str, Any]] = kept_raw_frame_measurement,
    clock: Callable[[], float] = time.time,
) -> bool:
    """Judge the sessions that new frames belong to.

    Parameters
    ----------
    target : `Target`
        The target, with its frames.
    added : `~collections.abc.Sequence` [`FrameRecord`]
        The frames that just arrived.
    measure : callable, optional
        Gives one frame's raw measurement. The default keeps it, so each
        file is read once.
    clock : callable, optional
        Seconds since 1970.

    Returns
    -------
    changed : `bool`
        Whether a frame's ``verdict`` or ``drift_px`` changed.
    """
    keys = {_session_key(target, frame) for frame in added if _is_judged(frame)}
    changed = False
    # One check at a time in the program.
    with _lock:
        for key in sorted(keys):
            frames = sorted(
                (f for f in target.frames if _is_judged(f) and _session_key(target, f) == key),
                key=lambda f: (f.capture._started_unix, f.path),
            )
            changed = _judge_session(target, key, frames, measure, clock) or changed
    return changed


def _is_judged(frame: FrameRecord) -> bool:
    """Say whether a frame can be judged: a dated picture, not a spectrum.

    Returns
    -------
    is_judged : `bool`
        `True` for those.
    """
    return frame.capture._started_unix is not None and not frame_is_spectral(frame)


def _session_key(target: Target, frame: FrameRecord) -> tuple[str, ...]:
    """Name a frame's session.

    Returns
    -------
    key : `tuple` [`str`, ...]
        Target, night and the capture setting.
    """
    return (
        target.id,
        observing_night_id(frame.capture._started_unix),
        *frame_set_aside.capture_setting_key(frame),
    )


def _judge_session(
    target: Target,
    key: tuple[str, ...],
    frames: list[FrameRecord],
    measure: Callable[[str], dict[str, Any]],
    clock: Callable[[], float],
) -> bool:
    """Judge one session and keep the words on its frames.

    Returns
    -------
    changed : `bool`
        Whether a frame changed.
    """
    running = clock() - frames[-1].capture._started_unix < resolve(DRIFT_GAP_SECONDS).value
    # Held for this check only; the pixels' numbers are kept on disk.
    kept = _read_frames(frames, measure, 1 if running else BACKLOG_THREADS)
    read = [f for f in frames if os.path.basename(f.path) in kept]
    drifts, drifting = _drift(read, kept)
    words = _words(target, read, kept)
    changed = False
    for frame in read:
        base = os.path.basename(frame.path)
        word = words.get(base)
        if word is not None and word == "good" and base in drifting:
            word = "drifting"
        drift = drifts.get(base)
        if (frame.quality.verdict, frame.quality.drift_px) != (word, drift):
            frame.quality.verdict, frame.quality.drift_px = word, drift
            changed = True
    return changed


def _read_frames(
    frames: list[FrameRecord],
    measure: Callable[[str], dict[str, Any]],
    threads: int,
) -> dict[str, dict[str, Any]]:
    """Get the raw measurement of each frame of a session.

    Returns
    -------
    kept : `dict`
        By file name. A frame that cannot be read is left out.
    """

    def read(frame: FrameRecord) -> tuple[str, dict[str, Any] | None]:
        """Get one frame's numbers.

        Returns
        -------
        name, entry : `str`, `dict` or `None`
            `None` when the frame cannot be read.
        """
        base = os.path.basename(frame.path)
        try:
            raise_if_abandoned()
            found = measure(frame.path)
        except (OSError, *DATA_ERRORS) as error:
            logger.debug("Could not read %s for the live check: %s", frame.path, error)
            return base, None
        entry = {key: found.get(key) for key in _NUMBERS}
        entry["grid"] = (
            None if found.get("sky_grid_adu") is None else np.asarray(found["sky_grid_adu"], float)
        )
        entry["stars"] = np.asarray(found["_stars"], float)
        entry["matches"] = {}
        return base, entry

    if threads == 1:
        results = [read(frame) for frame in frames]
    else:
        with ThreadPoolExecutor(max_workers=threads) as pool:
            results = list(pool.map(read, frames))
    return {base: entry for base, entry in results if entry is not None}


def _drift(frames: list[FrameRecord], kept: dict[str, dict[str, Any]]) -> tuple[dict[str, float], set[str]]:
    """Follow the field through a session.

    Returns
    -------
    drifts : `dict` [`str`, `float`]
        By file name, pixels moved since the first frame of its stretch. A
        frame whose stars could not be matched has none.
    drifting : `set` [`str`]
        The frames at which the last few moved steadily one way.
    """
    drifts: dict[str, float] = {}
    drifting: set[str] = set()
    stretch: list[tuple[float, float]] = []
    reference = previous = None
    window_frames = resolve(DRIFT_WINDOW_FRAMES).value
    # One session has one camera and optic.
    scale = None
    if frames:
        scale = frames[0].capture.pixel_scale_arcsec or _configured_scale(frames[0])
    for frame in frames:
        base = os.path.basename(frame.path)
        entry = kept[base]
        pier = frame.pointing.pier_side
        restart = (
            reference is None
            or (
                frame.capture._started_unix - previous.capture._started_unix
                > resolve(DRIFT_GAP_SECONDS).value
            )
            or (None not in (pier, previous.pointing.pier_side) and pier != previous.pointing.pier_side)
        )
        previous = frame
        offset = None
        if not restart:
            offset = _match(kept, os.path.basename(reference.path), base)
            if offset is None:
                continue
            step = math.dist(offset[:2], stretch[-1])
            restart = offset[2] or step > resolve(DRIFT_JUMP_FRACTION).value * entry["width_px"]
        if restart:
            reference, stretch = frame, [(0.0, 0.0)]
            drifts[base] = 0.0
            continue
        stretch.append(offset[:2])
        drifts[base] = round(math.hypot(*offset[:2]), 1)
        window = stretch[-window_frames:]
        if scale and len(window) == window_frames:
            path = sum(math.dist(a, b) for a, b in itertools.pairwise(window))
            net = math.dist(window[0], window[-1])
            limit_px = resolve(DRIFT_STEP_ARCSEC).value / scale
            if path and net / path >= resolve(DRIFT_STRAIGHTNESS).value:
                if net / (window_frames - 1) >= limit_px:
                    drifting.add(base)
    return drifts, drifting


def _configured_scale(frame: FrameRecord) -> float | None:
    """Work out a frame's pixel scale from the settings' camera.

    Some optics write none into the file.

    Returns
    -------
    arcsec_per_px : `float` or `None`
        `None` without a focal length or a camera of that name.
    """
    focal_length, camera_name = frame.capture.focal_length_mm, frame.capture.camera
    if not focal_length or not camera_name:
        return None
    wanted = _spelling(camera_name)
    for camera in get_configuration().get_cameras():
        names = [camera.name, *camera.aliases, *camera.profile.name_aliases]
        if wanted in {_spelling(name) for name in names}:
            return 206.265 * camera.pixel_size_um / focal_length
    return None


def _spelling(name: str) -> str:
    """Write a camera's name without case, spaces and punctuation.

    Returns
    -------
    spelling : `str`
        The letters and digits, in lower case.
    """
    return "".join(letter for letter in name.casefold() if letter.isalnum())


def _match(kept: dict[str, dict[str, Any]], reference: str, base: str) -> list[Any] | None:
    """Find how far a frame's field lies from the reference's, once.

    Returns
    -------
    offset : `list` or `None`
        Rows, columns and whether it is turned half a revolution.
    """
    matches = kept[base]["matches"]
    if reference not in matches:
        entry, first = kept[base], kept[reference]
        found = None
        if len(first["stars"]) and len(entry["stars"]):
            found = raw_frame_check.measure_field_offset(
                first["stars"], entry["stars"], (entry["height_px"], entry["width_px"])
            )
        matches[reference] = None if found is None else [float(found[0]), float(found[1]), bool(found[3])]
    return matches[reference]


def _words(target: Target, frames: list[FrameRecord], kept: dict[str, dict[str, Any]]) -> dict[str, str]:
    """Judge a session's frames with the stacker's rules.

    Returns
    -------
    words : `dict` [`str`, `str`]
        By file name: ``"good"`` or the first of `VERDICTS` that holds. Empty
        while the session is too short.
    """
    minimum = resolve(LIVE_MINIMUM_FRAMES).value
    if len(frames) < minimum:
        return {}
    measurements = []
    for frame in frames:
        base = os.path.basename(frame.path)
        entry, quality = kept[base], frame.quality
        current = quality._star_width_method == STAR_WIDTH_METHOD
        roundness = quality.star_roundness if current else None
        measurements.append({
            **{key: entry[key] for key in _NUMBERS},
            "path": base,
            "sky_grid_adu": entry["grid"],
            "star_elongation": 1.0 / roundness if roundness else None,
            "star_width_px": quality.star_width_px if current else None,
            "_stars": entry["stars"],
            **star_light.light_inputs(frame),
        })
    # Widths are compared with the target's earlier frames too, as when
    # stacking.
    setup = frame_set_aside.width_comparison_key(frames[0])
    started = frames[0].capture._started_unix
    widths = [m["star_width_px"] for m in measurements] + [
        other.quality.star_width_px
        for other in target.frames
        if _is_judged(other)
        and other.capture._started_unix < started
        and other.quality._star_width_method == STAR_WIDTH_METHOD
        and frame_set_aside.width_comparison_key(other) == setup
    ]
    # There is no word for a frame off the field, so the pointing is not
    # judged.
    decisions, _flagged, _notes = frame_set_aside.judge_batch_in_full(
        measurements,
        frame_set_aside.typical_star_width(widths, minimum_frames=minimum),
        minimum_frames=minimum,
        judge_pointing=False,
    )
    broken = {
        decision.path: {frame_set_aside.VERDICT_WORDS.get(finding.rule) for finding in decision.findings}
        for decision in decisions
    }
    return {
        m["path"]: next((word for word in VERDICTS if word in broken.get(m["path"], ())), "good")
        for m in measurements
    }
