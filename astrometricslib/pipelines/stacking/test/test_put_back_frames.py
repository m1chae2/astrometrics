"""Purpose: A frame a person put back is used in every stack.

Description: The stacker leaves frames out for clouds, trails, another camera
gain, a brighter sky, and an exposure length with no group near. It leaves
whole exposure groups out for a lost flux, a sky or a brightness that does not
fit. Each test here lets a put-back frame fail one of these checks and looks
that it stays, that the failure is noted, and that the other frames are treated
as if it were not there.
"""

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import numpy as np
import pytest

from astrometricslib.foundation.config import get_configuration
from astrometricslib.models.target import FrameRecord, Target
from astrometricslib.models.test.frame_support import make_frame
from astrometricslib.pipelines.shared.quality.background_measurement import BACKGROUND_LEVEL_METHOD
from astrometricslib.pipelines.stacking import frame_screening, stack_runner
from astrometricslib.pipelines.stacking.frame_screening import FrameScreening, screen_frames
from astrometricslib.pipelines.stacking.pre_processing import frame_set_aside
from astrometricslib.pipelines.stacking.processing.exposure_groups import split_frames_by_exposure
from astrometricslib.pipelines.stacking.processing.group_combination import combine_exposure_group_images
from astrometricslib.pipelines.stacking.processing.group_gains import GroupGainMeasurement
from astrometricslib.pipelines.stacking.stack_runner import (
    GroupResult,
    _align_and_screen_groups,
    _GroupStackMeasurements,
    _reference_position,
)
from astrometricslib.pipelines.stacking.test.test_exposure_group_star_gains import make_image

CAMERA = "ZWO ASI 533MM Pro"


@pytest.fixture(autouse=True)
def quiet_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    """Turn the set-aside step off and read no pixels for the sky level."""
    configuration = get_configuration()
    monkeypatch.setattr(configuration, "get_set_aside_bad_frames_enabled", lambda: False)
    monkeypatch.setattr(configuration, "get_background_homogeneity_check_enabled", lambda: True)
    monkeypatch.setattr(frame_screening, "_measure_frame_backgrounds", lambda _frames, _dry_run: None)


def frames(
    count: int, first: int = 0, *, put_back: bool = False, sky: float = 1000.0, **values: Any
) -> list[FrameRecord]:
    """Build frames that pass every check unless a value says otherwise.

    Parameters
    ----------
    count : `int`
        How many frames.
    first : `int`, optional
        The number in the first file's name.
    put_back : `bool`, optional
        Whether a person put them back.
    sky : `float`, optional
        The sky level of the first frame. Each next one is 1 count brighter.
    **values : `Any`
        Other values of the frames.

    Returns
    -------
    frames : `list` [`FrameRecord`]
        The frames.
    """
    return [
        make_frame(
            path=f"/lights/f{number:03d}.fits",
            **{
                "camera": CAMERA,
                "exposure_s": 300.0,
                "gain": 100,
                "sky_level_adu": sky + number - first,
                "_sky_level_method": BACKGROUND_LEVEL_METHOD,
                "_kept_by_hand": put_back,
                **values,
            },
        )
        for number in range(first, first + count)
    ]


def screened(chosen: list[FrameRecord]) -> FrameScreening:
    """Run the frame checks of a stack.

    Returns
    -------
    screening : `FrameScreening`
        What the checks decided.
    """
    return screen_frames(Target(id="T 1", frames=chosen), list(chosen), False, None, None)


def names(records: Any) -> list[str]:
    """Give the file names of some records.

    Returns
    -------
    names : `list` [`str`]
        The names, without the ending.
    """
    return [Path(record.path).stem for record in records]


@pytest.mark.parametrize(
    ("values", "reason"),
    [
        ({"gain": 200}, "its gain is 200"),
        ({"sky": 9000.0}, "sky background differs"),
        ({"exposure_s": 30.0}, "more than 2x from the nearest group"),
    ],
)
def test_a_put_back_frame_stays_through_each_frame_check(values: dict[str, Any], reason: str) -> None:
    """The same frame is left out without the mark, and kept with it."""
    good = frames(8)
    left_out = screened([*good, *frames(1, 90, **values)])
    assert (names(left_out.frames), names(left_out.excluded_frames)) == (names(good), ["f090"])
    assert left_out.put_back_failures == []

    kept = screened([*good, *frames(1, 90, put_back=True, **values)])
    assert names(kept.frames) == [*names(good), "f090"]
    assert kept.excluded_frames == []
    assert reason in " ".join(failure.reason for failure in kept.put_back_failures)
    assert set(names(kept.put_back_failures)) == {"f090"}


def test_a_put_back_frame_that_passes_is_not_noted() -> None:
    """Only a failure is worth a warning."""
    screening = screened([*frames(8), *frames(1, 90, put_back=True)])
    assert (len(screening.frames), screening.put_back_failures) == (9, [])


def test_put_back_frames_do_not_change_what_happens_to_the_others() -> None:
    """Many of them do not become the majority the others are judged by."""
    chosen = [*frames(4), *frames(1, 10, gain=200), *frames(6, 20, put_back=True, gain=200)]
    screening = screened(chosen)
    assert names(screening.excluded_frames) == ["f010"]
    assert names(screening.frames) == [*names(frames(4)), *names(frames(6, 20))]


def test_clouds_and_trails_do_not_move_a_put_back_frame(monkeypatch: pytest.MonkeyPatch) -> None:
    """The set-aside step judges it, notes the failure and leaves it."""
    configuration = get_configuration()
    monkeypatch.setattr(configuration, "get_set_aside_bad_frames_enabled", lambda: True)
    decision = frame_set_aside.SetAsideDecision(
        "/lights/f090.fits", "clouded", "few stars", 9, 99.0, 1.0, 9.0
    )
    monkeypatch.setattr(
        frame_set_aside, "make_set_aside_measurer", lambda _target_id, _paths: lambda path: {"path": path}
    )
    monkeypatch.setattr(frame_set_aside, "judge_batch_in_full", lambda *_arguments: ([decision], [], []))
    chosen = [
        *frames(14, started_at=1.7e9),
        *frames(1, 90, put_back=True, started_at=1.7e9),
    ]
    screening = screen_frames(Target(id="T 1", frames=chosen), chosen, False, None, None, dry_run=True)
    assert len(screening.frames) == 15
    assert (screening.flagged_frames, names(screening.put_back_failures)) == ([], ["f090"])


def test_a_put_back_frame_gets_a_group_of_its_own_gain_and_exposure() -> None:
    """Its group is what gives it matching calibration frames."""
    groups = split_frames_by_exposure([
        *frames(8),
        *frames(1, 90, put_back=True, gain=200),
        *frames(1, 91, put_back=True, exposure_s=30.0),
        *frames(1, 92, exposure_s=20.0),
    ])
    assert [(group.exposure_s, group.gain, len(group.frames)) for group in groups] == [
        (30.0, 100.0, 1),
        (300.0, 100.0, 8),
        (300.0, 200.0, 1),
    ]


@pytest.mark.parametrize("lengths", [[300.0] * 4, [300.0] * 3 + [30.0] * 2])
def test_put_back_frames_never_cost_the_others_their_group(lengths: list[float]) -> None:
    """A large put-back group does not make the few others left over."""
    others = [frames(1, index, exposure_s=length)[0] for index, length in enumerate(lengths)]
    groups = split_frames_by_exposure([*others, *frames(6, 20, put_back=True, gain=200)])
    assert sorted(names(frame for group in groups for frame in group.frames)) == sorted([
        *names(others),
        *names(frames(6, 20)),
    ])
    assert all(len({frame.capture.gain for frame in group.frames}) == 1 for group in groups)


def test_a_few_frames_are_split_by_gain_only_for_a_put_back_frame() -> None:
    """With no large group everything is one group, but never two gains."""
    few = frames(3)
    assert len(split_frames_by_exposure([*few, *frames(1, 90, gain=200)])) == 1
    groups = split_frames_by_exposure([*few, *frames(1, 90, put_back=True, gain=200)])
    assert [(group.gain, len(group.frames)) for group in groups] == [(100.0, 3), (200.0, 1)]


def group_result(image: np.ndarray, exposure: float, members: list[FrameRecord]) -> GroupResult:
    """Wrap a drawn group stack.

    Returns
    -------
    result : `GroupResult`
        The group, ready to be lined up.
    """
    return GroupResult(
        group=SimpleNamespace(frames=members, exposure_s=exposure),
        path="",
        diagnostics={},
        summary_index=0,
        exposure_s=exposure,
        count=len(members),
        image=image,
        frame_noise=1.0,
    )


def line_up(results: list[GroupResult], measured: list[GroupGainMeasurement] | None = None) -> None:
    """Run the group checks on images that already line up.

    Parameters
    ----------
    results : `list` [`GroupResult`]
        The groups.
    measured : `list` [`GroupGainMeasurement`], optional
        Stand-ins for the brightness measurements.
    """

    def unmoved(stacked: list[GroupResult], *_arguments: Any) -> tuple[list[Any], list[Any], list[None]]:
        """Leave the images where they are.

        Returns
        -------
        images, masks, alignments : `list`
            Siril's answer for images that line up.
        """
        images = [item.image for item in stacked]
        return images, [np.ones(image.shape, dtype=bool) for image in images], [None] * len(images)

    measurements = _GroupStackMeasurements(
        clip_ceiling_adu=None, clipped_groups=[], measured_zero_fractions=[], frame_noises_read=False
    )
    with patch.object(stack_runner, "_siril_alignment", unmoved):
        if measured is None:
            _align_and_screen_groups(results, measurements, "T 1", is_spectral=False)
            return
        with patch(
            "astrometricslib.pipelines.stacking.processing.group_combination.measure_exposure_group_gains",
            return_value=(0, measured),
        ):
            _align_and_screen_groups(results, measurements, "T 1", is_spectral=False)


@pytest.mark.parametrize(
    ("measurement", "words"),
    [
        (GroupGainMeasurement(sky_ratio=9.0, sky_too_bright=True), "9.0 times brighter"),
        (GroupGainMeasurement(gain_rejected=True, measured_gain=0.1), "believable range"),
        (
            GroupGainMeasurement(gain=1.0, nonlinear=True, bright_end_ratio=2.0, disagreement=1.0),
            "one scale factor does not describe it",
        ),
    ],
)
def test_a_group_with_a_put_back_frame_is_not_left_out(measurement: GroupGainMeasurement, words: str) -> None:
    """Each brightness check leaves the group out only without the frame."""
    image = np.zeros((8, 8))
    for put_back in (False, True):
        results = [
            group_result(image, 300.0, frames(8)),
            group_result(image, 60.0, [*frames(5, 20), *frames(1, 90, put_back=put_back)]),
        ]
        line_up(results, [GroupGainMeasurement(), measurement])
        assert (results[1].left_out_reason is None) is put_back
        if put_back:
            assert results[1].put_back_note is not None
            assert words in results[1].put_back_note and "left out" not in results[1].put_back_note
        else:
            assert results[1].put_back_note is None


@pytest.mark.parametrize("put_back", [False, True])
def test_a_group_that_lost_its_light_is_kept_for_a_put_back_frame(
    put_back: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The flux check notes it instead of leaving it out."""
    from astrometricslib.pipelines.stacking.processing import group_flux_check

    monkeypatch.setattr(group_flux_check, "measure_stack_flux_ratio", lambda _frames, image: float(image[0]))
    results = [
        group_result(np.array([1.0]), 300.0, frames(8)),
        group_result(np.array([0.1]), 60.0, frames(1, 90, put_back=put_back)),
    ]
    stack_runner._screen_stack_flux(results, "T 1")
    assert (results[1].left_out_reason is None) is put_back
    assert (results[1].put_back_note is not None) is put_back


def test_a_put_back_group_never_judges_the_others() -> None:
    """The heaviest group is the reference, unless a person put it back."""
    normal, long_one = (
        group_result(np.zeros(1), 60.0, frames(5)),
        group_result(np.zeros(1), 900.0, frames(1, 9)),
    )
    normal.weight, long_one.weight = 1.0, 9.0
    assert _reference_position([long_one, normal]) is None
    put_back = group_result(np.zeros(1), 900.0, frames(1, 90, put_back=True))
    put_back.weight = 9.0
    assert _reference_position([put_back, normal]) == 1
    assert _reference_position([put_back]) is None


def test_an_unbelievable_gain_is_used_with_the_weight_of_its_noise() -> None:
    """A faint group is put on the reference's scale and counts for little."""
    images = [make_image(seed=2), make_image(gain=0.1, seed=5)]
    options: dict[str, Any] = {
        "exposures_seconds": [300.0, 300.0],
        "frame_counts": [8, 1],
        "frame_noises": [1.0, 1.0],
    }
    plain = combine_exposure_group_images(images, **options)
    kept = combine_exposure_group_images(images, **options, always_combined=[False, True])

    assert plain.gains[1] == pytest.approx(1.0)
    assert kept.gains[1] == pytest.approx(0.1, rel=0.05)
    assert kept.weights[1] == pytest.approx(plain.weights[1] * kept.gains[1] ** 2)
    alone = images[0]
    assert np.abs(kept.image - alone).std() < 0.5 * np.abs(plain.image - alone).std()

    # Without a put-back group the picture is the same, value for value.
    same = combine_exposure_group_images(images, **options, always_combined=[False, False])
    assert np.array_equal(same.image, plain.image)
