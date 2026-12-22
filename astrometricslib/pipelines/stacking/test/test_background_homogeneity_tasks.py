"""Purpose: Unit tests for the session background-homogeneity split detector.

Description: Verifies detect_background_split distinguishes a sharp
two-condition split from ordinary gradual drift or noise, using
patterns modeled on real sessions.
"""

from astrometricslib.models.test.frame_support import make_frame
from astrometricslib.pipelines.stacking.pre_processing.background_homogeneity import (
    detect_background_split,
    find_dominant_background_subset,
)


def test_detect_background_split_flags_a_real_cloud_event_pattern() -> None:
    """Verifies a sudden background change (like clouds) is detected.

    Simulates a step-change in background brightness to test the detector.
    """
    low_group = [240, 484, 484, 480, 484, 488, 480, 480, 480, 476, 476, 472, 472, 468, 468]
    high_group = [2360, 2356, 2344, 2300, 2292, 2292, 2280, 2272, 2264, 2248, 2244, 2236, 2228] * 4 + [
        2152,
        2200,
    ]
    result = detect_background_split(low_group + high_group)
    assert result is not None
    assert result["low_group_count"] == len(low_group)
    assert result["high_group_count"] == len(high_group)
    assert result["gap_ratio"] > 4.0


def test_detect_background_split_ignores_homogeneous_session() -> None:
    """Verify a tight, homogeneous background range isn't flagged.

    Modeled on M 13's clean session.
    """
    backgrounds = [300, 304, 308, 312, 316, 320, 324, 328, 332, 336, 340, 344, 348, 320, 316]
    assert detect_background_split(backgrounds) is None


def test_detect_background_split_ignores_gradual_drift() -> None:
    """Verify wide but gradual, continuous background drift isn't flagged.

    Modeled on M 81: its real session ranged 244-4512 ADU across
    changing sky altitude, but the largest gap between consecutive
    sorted values was comparable to the typical spread (ratio 0.875)
    -- it's a smooth ramp, not a discrete jump.
    """
    backgrounds = [244 + i * 100 for i in range(45)]  # smooth, evenly-spaced ramp
    assert detect_background_split(backgrounds) is None


def test_detect_background_split_handles_too_few_frames() -> None:
    """Verify empty and single-frame inputs are handled without raising."""
    assert detect_background_split([]) is None
    assert detect_background_split([500.0]) is None


def test_a_lone_washed_out_frame_is_excluded_not_stacked() -> None:
    """Verify a lone washed-out frame is excluded.

    Simulates a mostly good session with one bad frame to ensure the
    bad frame is dropped and the rest are kept.
    """
    frames = [make_frame(f"good_{i}.fits", sky_level_adu=236 + i) for i in range(22)]
    outlier = make_frame("washed_out.fits", sky_level_adu=2324.0)
    kept, excluded, summary = find_dominant_background_subset([*frames, outlier])

    assert [f.path for f in excluded] == ["washed_out.fits"]
    assert len(kept) == 22
    assert outlier not in kept
    assert summary is not None
    assert summary["high_group_count"] == 1


def test_a_homogeneous_session_keeps_every_frame() -> None:
    """Verify no frames are dropped when there is no split to act on."""
    frames = [make_frame(f"f_{i}.fits", sky_level_adu=300 + i * 4) for i in range(15)]
    kept, excluded, summary = find_dominant_background_subset(frames)

    assert kept == frames
    assert excluded == []
    assert summary is None


def test_the_cloudy_majority_wins_over_a_clean_minority() -> None:
    """Verify the larger group is kept even when it's the brighter sky.

    Homogeneity is the goal, not the lowest background -- a session that
    clouded over and stayed there should still stack its majority.
    """
    clean = [make_frame(f"clean_{i}.fits", sky_level_adu=240 + i) for i in range(4)]
    cloudy = [make_frame(f"cloudy_{i}.fits", sky_level_adu=2300 + i) for i in range(20)]
    kept, excluded, summary = find_dominant_background_subset([*clean, *cloudy])

    assert len(kept) == 20
    assert {f.path for f in excluded} == {f.path for f in clean}
    assert summary is not None


def test_unmeasured_frames_are_never_excluded() -> None:
    """Verify a failed background measurement doesn't discard a frame.

    background_level is None only when measurement raised, which is not
    evidence the frame itself is bad.
    """
    frames = [make_frame(f"good_{i}.fits", sky_level_adu=236 + i) for i in range(22)]
    unmeasured = make_frame("unmeasured.fits", sky_level_adu=None)
    outlier = make_frame("washed_out.fits", sky_level_adu=2324.0)
    kept, excluded, _ = find_dominant_background_subset([*frames, unmeasured, outlier])

    assert unmeasured in kept
    assert [f.path for f in excluded] == ["washed_out.fits"]


def test_an_empty_frame_list_is_handled() -> None:
    """Verify the empty case returns empty groups rather than raising."""
    assert find_dominant_background_subset([]) == ([], [], None)
