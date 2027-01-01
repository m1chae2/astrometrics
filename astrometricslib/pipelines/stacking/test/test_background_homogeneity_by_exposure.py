"""Purpose: Unit tests for which frames the background check compares.

Description: The sky background of a frame grows with its exposure length. On
the NGC 2403 session (14 frames of 60 s at about 480 counts, 20 of 300 s at
about 2256) checking all frames together read the two lengths as a change of
sky and excluded every 60 s frame. The sky also differs from night to night,
and a camera offset adds a constant: on M 45 a whole night was excluded
because an earlier one was darker. These tests check that frames are compared
only with frames of their own night, gain, offset and exposure length, and
that a real change of sky inside one night is still found.
"""

from datetime import datetime
from typing import Any

from astrometricslib.models.quality.gate_result import GateStatus
from astrometricslib.models.target import FrameRecord
from astrometricslib.models.test.frame_support import make_frame
from astrometricslib.pipelines.stacking.pre_processing.assess_input_quality import describe_background_splits
from astrometricslib.pipelines.stacking.pre_processing.background_homogeneity import (
    background_homogeneity_gate,
    find_dominant_background_subset,
    find_dominant_background_subset_by_exposure,
)


def frames(exposure: str, levels: list[float]) -> list[FrameRecord]:
    """Build frames of one exposure length with the given background levels.

    Returns
    -------
    frames : `list` [`FrameRecord`]
        Frames with an exposure and a measured background level.
    """
    return [
        make_frame(path=f"{exposure}_{index}", exposure_s=exposure, sky_level_adu=level)
        for index, level in enumerate(levels)
    ]


def test_all_frames_together_wrongly_split_the_ngc_2403_exposures() -> None:
    """The old whole-session check drops the short group (the defect)."""
    short = frames("60.0", [480.0 + i for i in range(14)])
    long = frames("300.0", [2256.0 + i for i in range(20)])

    _, excluded, split = find_dominant_background_subset(short + long)

    assert split is not None
    assert len(excluded) == 14


def test_each_exposure_length_is_checked_only_against_itself() -> None:
    """Groups differing only because of exposure are all kept."""
    short = frames("60.0", [480.0 + i for i in range(14)])
    long = frames("300.0", [2256.0 + i for i in range(20)])

    kept, excluded, splits = find_dominant_background_subset_by_exposure(short + long)

    assert len(kept) == 34
    assert excluded == []
    assert splits == []


def test_a_cloud_inside_one_exposure_length_is_still_found() -> None:
    """Frames far brighter than the rest of their own length are excluded."""
    short = frames("60.0", [480.0 + i for i in range(14)])
    long = frames("300.0", [2256.0 + i for i in range(17)] + [9000.0, 9100.0, 9200.0])

    kept, excluded, splits = find_dominant_background_subset_by_exposure(short + long)

    assert {frame.path for frame in excluded} == {"300.0_17", "300.0_18", "300.0_19"}
    assert len(kept) == 31
    assert [split["exposure_s"] for split in splits] == [300.0]


def test_the_kept_frames_keep_their_original_order() -> None:
    """The kept list follows the order the frames came in."""
    mixed = frames("300.0", [2256.0] * 6) + frames("60.0", [480.0] * 6)

    kept, _, _ = find_dominant_background_subset_by_exposure(mixed)

    assert [frame.path for frame in kept] == [frame.path for frame in mixed]


def test_no_frames_gives_empty_results() -> None:
    """An empty list has nothing to keep, exclude or split."""
    assert find_dominant_background_subset_by_exposure([]) == ([], [], [])


def test_a_frame_in_no_exposure_group_is_kept_for_the_later_exposure_check() -> None:
    """A lone 10 s frame beside 60 s frames is not judged or dropped here."""
    main = frames("60.0", [480.0 + i for i in range(10)])
    lone = frames("10.0", [90.0])

    kept, excluded, splits = find_dominant_background_subset_by_exposure(main + lone)

    assert len(kept) == 11
    assert excluded == []
    assert splits == []


def test_a_lone_folded_frame_is_not_judged_against_the_group_it_folds_into() -> None:
    """A lone 30 s frame among 60 s frames has half the sky and is kept."""
    main = frames("60.0", [480.0 + i for i in range(30)])
    lone = frames("30.0", [240.0])

    kept, excluded, splits = find_dominant_background_subset_by_exposure(lone + main)

    assert len(kept) == 31
    assert excluded == []
    assert splits == []


def test_a_cloud_in_a_five_frame_bucket_is_still_found() -> None:
    """A cloudy frame inside a bucket with enough frames is excluded."""
    main = frames("60.0", [480.0 + i for i in range(5)] + [1500.0])

    kept, excluded, _ = find_dominant_background_subset_by_exposure(main)

    assert [frame.path for frame in excluded] == ["60.0_5"]
    assert len(kept) == 5


def night_frames(day: int, levels: list[float], **values: Any) -> list[FrameRecord]:
    """Build 300 s frames of one night of January 2026.

    Parameters
    ----------
    day : `int`
        The day of the month on whose evening the night began.
    levels : `list` [`float`]
        The sky level of each frame.
    **values : `Any`
        Other values of the frames, such as ``offset``.

    Returns
    -------
    frames : `list` [`FrameRecord`]
        Frames five minutes apart from 22:00 local time.
    """
    return [
        make_frame(
            path=f"/n{day}_o{values.get('offset', 0)}_g{values.get('gain', 0)}_{index}.fits",
            started_at=datetime(2026, 1, day, 22, 5 * index).astimezone(),
            exposure_s=300.0,
            sky_level_adu=level,
            **{"gain": 0, "offset": 0, **values},
        )
        for index, level in enumerate(levels)
    ]


M45_EARLIER = [2224.0, 2144.0, 2132.0, 2132.0, 2120.0, 2108.0]
M45_LATER = [4112.0, 4104.0, 4092.0, 4080.0, 4056.0, 4036.0]


def test_two_nights_with_another_sky_and_offset_both_stay() -> None:
    """A night is not left out because another night was darker (M 45)."""
    earlier = night_frames(14, M45_EARLIER, offset=0)
    later = night_frames(29, M45_LATER, offset=10)

    kept, excluded, splits = find_dominant_background_subset_by_exposure(earlier + later)

    assert (kept, excluded, splits) == (earlier + later, [], [])
    gate = background_homogeneity_gate(earlier + later, splits)
    assert gate.status is GateStatus.PASSED
    assert gate.detail.startswith("1 exposure length(s) checked")


def test_nights_with_the_same_camera_settings_are_not_compared() -> None:
    """The night alone separates two skies."""
    both = night_frames(14, M45_EARLIER) + night_frames(29, M45_LATER)

    assert find_dominant_background_subset_by_exposure(both) == (both, [], [])


def test_one_night_at_two_offsets_or_gains_is_not_compared_across_them() -> None:
    """Another offset or gain changes the counts, not the sky."""
    for setting in ({"offset": 10}, {"gain": 100}):
        both = night_frames(14, M45_EARLIER) + night_frames(14, M45_LATER, **setting)

        assert find_dominant_background_subset_by_exposure(both) == (both, [], [])


def test_frames_on_both_sides_of_midnight_are_one_night() -> None:
    """A cloud after midnight is compared with the frames before it."""
    before = night_frames(14, M45_EARLIER)
    after = night_frames(15, [9000.0, 9100.0])
    for index, frame in enumerate(after):
        frame.capture.started_at = datetime(2026, 1, 15, 1, 5 * index).astimezone()

    _, excluded, _ = find_dominant_background_subset_by_exposure(before + after)

    assert excluded == after


def test_a_changed_sky_inside_one_night_is_still_found() -> None:
    """Only the clouded frames of their own night are left out."""
    other_night = night_frames(14, M45_EARLIER)
    clear = night_frames(29, M45_LATER, offset=10)
    clouded = night_frames(29, [9000.0, 9100.0], offset=10)

    kept, excluded, splits = find_dominant_background_subset_by_exposure(other_night + clear + clouded)

    assert kept == other_night + clear
    assert excluded == clouded
    assert [split["night"] for split in splits] == ["2026-01-29"]
    assert describe_background_splits(splits).startswith("night 2026-01-29, 300 s frames: 6 frame(s)")
