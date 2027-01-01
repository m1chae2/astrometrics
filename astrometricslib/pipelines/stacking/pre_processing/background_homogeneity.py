"""Session background-homogeneity check.

Detects when the sky changed partway through a night, like when clouds
roll in. It looks for sudden jumps in sky brightness, ignoring normal slow
changes (like the moon rising).

A frame is compared only with frames of its own observing night, camera
gain, camera offset and exposure length. The sky level differs from night to
night, and the offset adds a constant to every pixel, so frames that differ
in any of these cannot be compared. The check therefore does not judge one
night against another: a night that was bright or clouded from start to end
is not left out here.
"""

import statistics
from datetime import date
from typing import Any

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.quality.gate_result import GateResult, failed_gate, passed_gate, unchecked_gate
from astrometricslib.models.tuned_parameter import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.shared.target_sessions import compute_session_night
from astrometricslib.pipelines.stacking.pre_processing.assess_input_quality import describe_background_splits
from astrometricslib.utilities.iso_text import canonical_iso_text

__all__ = [
    "DEFAULT_GAP_RATIO_THRESHOLD",
    "detect_background_split",
    "find_dominant_background_subset",
]

# We use this threshold to detect sudden changes in sky brightness (like
# when clouds roll in), while ignoring slow, normal changes (like the moon
# rising).
# Tests show that normal conditions produce a ratio below 1.0, while
# sudden cloud cover produces a ratio above 6.0. A threshold of 4.0 easily
# separates the two cases.
DEFAULT_GAP_RATIO_THRESHOLD = TunedParameter(
    name="stacking.default_gap_ratio_threshold",
    default=4.0,
    unit="ratio",
    description=(
        "Gap ratio above which the sky brightness is judged to have changed suddenly, as when clouds roll in."
    ),
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-04",
)


def detect_background_split(
    background_levels: list[float], gap_ratio_threshold: float | None = None
) -> dict[str, Any] | None:
    """Detect a sharp two-group split in per-frame sky-background levels.

    Sorts the background levels and finds the biggest gap between any two.
    If that gap is much larger than the normal spread of values on either
    side, it flags it as a sudden change in conditions.

    Parameters
    ----------
    background_levels : `list` [`float`]
        The measured sky brightness for each image.
    gap_ratio_threshold : `float`, optional
        How many times larger the gap must be compared to normal spread
        to count as a split (default is 4.0).

    Returns
    -------
    split_summary : `dict` [`str`, `Any`] or `None`
        Details about the split, or None if the images are all similar, or
        if neither side of the candidate split has more than one frame (so
        neither can show what its own normal spread looks like).
    """
    if gap_ratio_threshold is None:
        gap_ratio_threshold = resolve(DEFAULT_GAP_RATIO_THRESHOLD).value
    if len(background_levels) < 2:
        return None

    sorted_values = sorted(background_levels)
    diffs = [sorted_values[i + 1] - sorted_values[i] for i in range(len(sorted_values) - 1)]
    max_gap = max(diffs)
    split_index = diffs.index(max_gap)

    low_group = sorted_values[: split_index + 1]
    high_group = sorted_values[split_index + 1 :]

    low_spread = low_group[-1] - low_group[0] if len(low_group) > 1 else 0.0
    high_spread = high_group[-1] - high_group[0] if len(high_group) > 1 else 0.0

    # A side with more than one frame shows what "normal" spread looks like
    # on its own, which is enough to judge the gap against, however small
    # the *other* side is (a single washed-out frame among a full night of
    # good ones is exactly the case this check exists to catch). But when
    # *neither* side has more than one frame, nothing here establishes what
    # normal even is: both spreads floor to 0, and dividing by the 1e-9
    # fallback below turns any gap, however small or well explained (e.g.
    # by two frames simply having different exposure times), into an
    # "infinite" ratio. Real case: two ZWO ASI 533MM Pro frames of the same
    # target at 2 s and 10 s exposure, background ~16 and ~92 ADU -- a
    # difference fully explained by exposure time, not sky conditions --
    # produced a gap ratio of 76 billion and had one of the two frames
    # excluded from the stack.
    if max(low_spread, high_spread) <= 0.0:
        return None

    typical_spread = max(low_spread, high_spread, 1e-9)

    if max_gap < gap_ratio_threshold * typical_spread:
        return None

    return {
        "low_group_count": len(low_group),
        "high_group_count": len(high_group),
        "low_group_median": statistics.median(low_group),
        "high_group_median": statistics.median(high_group),
        "gap": max_gap,
        "gap_ratio": max_gap / typical_spread,
        # The boundary between the two groups, so a caller can partition
        # the frames themselves -- the counts and medians above describe
        # the split but don't say which frame fell on which side.
        "split_threshold": high_group[0],
    }


def find_dominant_background_subset(
    frames: list[Any], gap_ratio_threshold: float | None = None
) -> tuple[list[Any], list[Any], dict[str, Any] | None]:
    """Split frames into the larger same-conditions group and the rest.

    If the weather changed suddenly during a session (like clouds
    rolling in), this function keeps the largest group of similar
    images and rejects the rest. Stacking completely different images
    together causes errors.

    Parameters
    ----------
    frames : `list` [`Any`]
        The images to check.
    gap_ratio_threshold : `float`, optional
        The threshold to decide if conditions changed (default is 4.0).

    Returns
    -------
    dominant_subset : `list` [`Any`]
        The main group of images to keep.
    excluded : `list` [`Any`]
        The images that were rejected because they look different.
    split_summary : `dict` [`str`, `Any`] or `None`
        Details about the split, or None if no split happened.
    """
    if gap_ratio_threshold is None:
        gap_ratio_threshold = resolve(DEFAULT_GAP_RATIO_THRESHOLD).value
    if not frames:
        return [], [], None

    measured = [frame for frame in frames if frame.quality.sky_level_adu is not None]
    split_summary = detect_background_split(
        [frame.quality.sky_level_adu for frame in measured], gap_ratio_threshold
    )
    if not split_summary:
        return frames, [], None

    threshold = split_summary["split_threshold"]
    low_group = [frame for frame in measured if frame.quality.sky_level_adu < threshold]
    high_group = [frame for frame in measured if frame.quality.sky_level_adu >= threshold]

    keep_low = len(low_group) >= len(high_group)
    excluded = high_group if keep_low else low_group
    excluded_ids = {id(frame) for frame in excluded}
    dominant_subset = [frame for frame in frames if id(frame) not in excluded_ids]
    return dominant_subset, excluded, split_summary


def _comparable_frame_sets(frames: list[Any]) -> list[tuple[date | None, float | None, list[Any]]]:
    """Sort frames into the sets whose sky levels can be compared.

    A set holds the frames of one observing night (noon to noon, see
    `compute_session_night`), one camera gain, one camera offset and one
    exact exposure length. An offset that is not known counts as 0, the way
    the calibration library files it. Frames with no start time make up sets
    of their own.

    The length is rounded the way exposure groups round it
    (`exposure_group_key`). This is not the exposure group: a short list of
    frames folded into a group of another length stays in a set of its own.

    Parameters
    ----------
    frames : `list` [`Any`]
        The frame records.

    Returns
    -------
    sets : `list` [`tuple`]
        For each set, the night (`None` for frames with no start time), the
        rounded length (`None` for frames with no readable length) and the
        frames. Earliest night first, then shortest length first.
    """
    from astrometricslib.pipelines.shared.frame_grouping import frame_exposure_s
    from astrometricslib.pipelines.stacking.processing.exposure_groups import exposure_group_key

    by_key: dict[tuple[date | None, float | None, str, int], list[Any]] = {}
    for frame in frames:
        started = frame.capture._started_unix
        exposure = frame_exposure_s(frame)
        key = (
            None if started is None else compute_session_night(started),
            None if exposure is None else exposure_group_key(exposure),
            canonical_iso_text(frame.capture.gain),
            int(frame.capture.offset or 0),
        )
        by_key.setdefault(key, []).append(frame)
    ordered = sorted(
        by_key.items(),
        key=lambda item: (
            item[0][0] is None,
            item[0][0] or date.min,
            item[0][1] is None,
            item[0][1] or 0.0,
            item[0][2:],
        ),
    )
    return [(night, length, members) for (night, length, _gain, _offset), members in ordered]


def find_dominant_background_subset_by_exposure(
    frames: list[Any], gap_ratio_threshold: float | None = None
) -> tuple[list[Any], list[Any], list[dict[str, Any]]]:
    """Check for a sky-background split among frames that can be compared.

    Frames are compared only within one observing night, camera gain, camera
    offset and exact exposure length (see `_comparable_frame_sets`).

    The sky background of a frame grows with its exposure length, so frames of
    different lengths cannot be compared with each other. Checked together, a
    60 s group and a 300 s group of the NGC 2403 session (backgrounds of 480
    and 2256 counts, a gap ratio of 8.0) looked like a change of sky, and all
    fourteen 60 s frames were excluded (measured 2026-09-21).

    The sky also differs from night to night, and a camera offset adds a
    constant to every pixel. On M 45, six 300 s frames of 2026-01-14 (about
    2132 counts, offset 0) and six of 2026-12-29 (about 4086 counts, offset
    10) read as one change of sky (a gap ratio of 15.6), and the whole newer
    night was excluded (2026-12-30).

    The check is made on the frames of one exact length, not on the exposure
    groups. A frame folded into a group of another length has a sky level
    that scales with its own length, so inside that group it would look like
    a change of sky (on 2026-11-22 twelve valid folded frames were excluded
    this way). A set with fewer than `MINIMUM_MEASURED_FRAMES_TO_JUDGE`
    measured frames cannot be judged and is kept. Because the larger side of
    a split is kept, the check never leaves out a whole night.

    Parameters
    ----------
    frames : `list` [`Any`]
        The images to check.
    gap_ratio_threshold : `float`, optional
        The threshold to decide if conditions changed within a set.

    Returns
    -------
    dominant_subset : `list` [`Any`]
        The images to keep, in their original order.
    excluded : `list` [`Any`]
        The images rejected because they look different from the rest of their
        own set.
    split_summaries : `list` [`dict`]
        One entry per set in which a split was found, as returned by
        `find_dominant_background_subset` with an ``"exposure_s"`` entry
        added, and a ``"night"`` entry (``YYYY-MM-DD``) when the frames have
        a start time.
    """
    if gap_ratio_threshold is None:
        gap_ratio_threshold = resolve(DEFAULT_GAP_RATIO_THRESHOLD).value
    minimum_measured = resolve(MINIMUM_MEASURED_FRAMES_TO_JUDGE).value

    if not frames:
        return [], [], []
    kept_ids: set[int] = set()
    excluded: list[Any] = []
    split_summaries: list[dict[str, Any]] = []
    for night, length, members in _comparable_frame_sets(frames):
        measured = [f for f in members if f.quality.sky_level_adu is not None]
        if len(measured) < minimum_measured:
            kept_ids.update(id(frame) for frame in members)
            continue
        dominant, set_excluded, split_summary = find_dominant_background_subset(members, gap_ratio_threshold)
        kept_ids.update(id(frame) for frame in dominant)
        excluded.extend(set_excluded)
        if split_summary:
            when = {} if night is None else {"night": night.isoformat()}
            split_summaries.append({**split_summary, **when, "exposure_s": length})
    return [frame for frame in frames if id(frame) in kept_ids], excluded, split_summaries


# The name the background check goes by in a stack's gate record.
BACKGROUND_GATE_NAME = "background_homogeneity"

# A split needs a side with more than one frame to show what normal spread
# looks like (see `detect_background_split`), so a group of fewer than three
# measured frames cannot be judged at all.
MINIMUM_MEASURED_FRAMES_TO_JUDGE = TunedParameter(
    name="stacking.minimum_measured_frames_to_judge",
    default=3,
    unit="frames",
    description="Fewest measured frames a group needs before its background can be judged.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="STK-D62",
)


def background_homogeneity_gate(
    frames: list[Any], split_summaries: list[dict[str, Any]] | None, enabled: bool = True
) -> GateResult:
    """Record whether the background check could judge any set of frames.

    A frame whose background could not be measured is skipped by the check,
    and a set of one night, camera setting and exposure length with fewer than
    three measured frames cannot show a split. If no set can be judged,
    nothing was checked, and the gate says so instead of passing.

    Parameters
    ----------
    frames : `list` [`Any`]
        The frames handed to `find_dominant_background_subset_by_exposure`.
    split_summaries : `list` [`dict`] or `None`
        What that function found: one entry per set of frames with a split.
    enabled : `bool`, optional
        Whether the check is switched on in the settings.

    Returns
    -------
    gate : `GateResult`
        ``failed`` when a split was found, ``not_checked`` when the check is
        off or no set of frames could be judged, otherwise ``passed``.
    """
    default_gap_ratio_threshold = resolve(DEFAULT_GAP_RATIO_THRESHOLD).value
    minimum_measured_frames_to_judge = resolve(MINIMUM_MEASURED_FRAMES_TO_JUDGE).value

    source = (
        f"gap ratio {default_gap_ratio_threshold:g}; "
        f"at least {minimum_measured_frames_to_judge} measured frames"
    )
    if not enabled:
        return unchecked_gate(
            BACKGROUND_GATE_NAME, "the background check is turned off in the settings", source
        )
    if split_summaries:
        return failed_gate(
            BACKGROUND_GATE_NAME,
            "background split: " + describe_background_splits(split_summaries) or "",
            limit=default_gap_ratio_threshold,
            limit_source=source,
        )
    judged_lengths = {
        length
        for _night, length, members in _comparable_frame_sets(frames)
        if sum(f.quality.sky_level_adu is not None for f in members) >= minimum_measured_frames_to_judge
    }
    if not judged_lengths:
        return unchecked_gate(
            BACKGROUND_GATE_NAME,
            "no night had enough frames of one camera setting and exposure length with a measured "
            "background to check for a split",
            source,
        )
    return passed_gate(
        BACKGROUND_GATE_NAME,
        limit=default_gap_ratio_threshold,
        limit_source=source,
        detail=(
            f"{len(judged_lengths)} exposure length(s) checked, each night and camera setting on its "
            "own, no split"
        ),
    )
