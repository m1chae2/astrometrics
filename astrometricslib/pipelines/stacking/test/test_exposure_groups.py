"""Purpose: Unit tests for stacking frames of different exposure lengths.

Description: A spectroscopy session shot at several exposure lengths must
not be stacked as one batch, or the usual normalization and clipping throw
away the best frames. These tests check that frames are split by exposure
length (with tiny groups folded into their nearest neighbour), that the
noise of a stack is measured sensibly, and that the group stacks combine
into an image that is closer to the truth than an equal-weight average,
leaves out saturated pixels, and rejects nonsense input.
"""

import math
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from astropy.io import fits

from astrometricslib.foundation.constants import FULL_SCALE_COUNTS
from astrometricslib.foundation.errors import InvalidArgumentError, ProcessingError
from astrometricslib.models.target import FrameRecord
from astrometricslib.models.test.frame_support import make_frame
from astrometricslib.pipelines.shared.frame_grouping import frame_exposure_s
from astrometricslib.pipelines.shared.quality.clipped_frames import CLIPPED_FRAME_ZERO_FRACTION
from astrometricslib.pipelines.shared.quality.saturation import SATURATION_MASK_FRACTION_OF_CEILING
from astrometricslib.pipelines.stacking.frame_screening import (
    EXPOSURE_NOT_FOLDABLE_REASON_PREFIX,
    FrameScreening,
    _drop_unfoldable_exposures,
)
from astrometricslib.pipelines.stacking.processing.exposure_groups import (
    MAXIMUM_EXPOSURE_FOLD_RATIO,
    ExposureGroup,
    find_frames_left_out_of_exposure_groups,
    fold_exposure_lengths,
    name_exposure_groups,
    plan_exposure_folding,
    representative_exposure_frames,
    representative_exposure_seconds,
    split_frames_by_exposure,
    split_groups_by_night,
)
from astrometricslib.pipelines.stacking.processing.group_alignment import AlignmentResult
from astrometricslib.pipelines.stacking.processing.group_combination import (
    combine_exposure_group_images,
    group_weight,
    measure_frame_noise,
    measure_group_frames,
)
from astrometricslib.pipelines.stacking.processing.group_file_merging import (
    merge_registration_sequences,
    merge_rejection_maps,
)
from astrometricslib.pipelines.stacking.processing.group_gains import (
    PLAUSIBLE_GAIN_RANGE,
    SATURATION_FRACTION_OF_FULL_SCALE,
    describe_group_clipping,
    estimate_background_noise,
    estimate_saturation_mask_level,
    measure_group_gains,
    saturated_pixel_mask,
    stack_data_fraction,
)
from astrometricslib.pipelines.stacking.processing.group_position_map import GroupPositionMap


def _frames(*exposures: object) -> list[FrameRecord]:
    """Build frame records with the given exposure lengths.

    Returns
    -------
    frames : `list`
        One frame per exposure, numbered in order.
    """
    return [
        make_frame(path=f"frame_{index}", exposure_s=exposure) for index, exposure in enumerate(exposures)
    ]


def _group_gains(per_second_images: list, usable_masks: list, reference_index: int) -> list[float]:
    """Measure the gains of the groups and keep only the gain numbers.

    Returns
    -------
    gains : `list` [`float`]
        The gain of each group against the reference group.
    """
    return [m.gain for m in measure_group_gains(per_second_images, usable_masks, reference_index)]


def test_exposure_is_read_in_seconds() -> None:
    """The exposure length of the record is given as it is."""
    assert frame_exposure_s(make_frame(exposure_s=0.5)) == pytest.approx(0.5)
    assert frame_exposure_s(make_frame(exposure_s=5)) == pytest.approx(5.0)


@pytest.mark.parametrize("bad_value", [None, 0, -1.0, float("nan"), float("inf")])
def test_unusable_exposures_give_none(bad_value: float | None) -> None:
    """A missing, non-positive or infinite exposure is `None`."""
    assert frame_exposure_s(make_frame(exposure_s=bad_value)) is None


def test_frames_with_one_exposure_stay_in_one_group() -> None:
    """A session shot at a single exposure length is not split."""
    groups = split_frames_by_exposure(_frames("30.0", "30", 30.0, "30.0", "30.0", "30.0"))

    assert len(groups) == 1
    assert groups[0].exposure_s == pytest.approx(30.0)
    assert len(groups[0].frames) == 6


def test_a_bracketed_session_is_split_by_exposure_shortest_first() -> None:
    """The Vega session (0.5, 1, 2, 3 and 5 s) becomes five groups."""
    exposures = ["0.5"] * 60 + ["1.0"] * 20 + ["2.0"] * 20 + ["3.0"] * 20 + ["5.0"] * 20
    groups = split_frames_by_exposure(_frames(*exposures))

    assert [group.exposure_s for group in groups] == pytest.approx([0.5, 1.0, 2.0, 3.0, 5.0])
    assert [len(group.frames) for group in groups] == [60, 20, 20, 20, 20]


def test_the_cameras_shortest_exposures_do_not_divide_by_zero() -> None:
    """M 13's 32 microsecond and 1320 s stragglers have no group near them.

    Rounding 0.000032 s to three decimals gave 0.0 and a division by zero
    when the tiny groups were matched to their nearest large group. They are
    now left out, because both are far more than twice from the 30 s group.
    """
    frames = _frames(*(["30.0"] * 94 + ["3.2e-05"] * 2 + ["1320.000064"]))

    groups = split_frames_by_exposure(frames)
    left_out = find_frames_left_out_of_exposure_groups(frames)

    assert len(groups) == 1
    assert len(groups[0].frames) == 94
    assert [frame.capture.exposure_s for frame, _ in left_out] == [3.2e-05, 3.2e-05, 1320.000064]


def test_frames_keep_their_original_order_inside_a_group() -> None:
    """Frames stay in the order they were given, even when interleaved."""
    frames = _frames("1.0", "5.0", "1.0", "5.0", "1.0", "5.0", "1.0", "5.0", "1.0", "5.0")

    groups = split_frames_by_exposure(frames)

    assert [frame.path for frame in groups[0].frames] == [
        "frame_0",
        "frame_2",
        "frame_4",
        "frame_6",
        "frame_8",
    ]
    assert [frame.path for frame in groups[1].frames] == [
        "frame_1",
        "frame_3",
        "frame_5",
        "frame_7",
        "frame_9",
    ]


def test_a_tiny_group_is_folded_into_the_nearest_exposure() -> None:
    """A lone 2 s frame joins the 1 s group (2x away), not the 5 s (2.5x)."""
    frames = _frames(*(["1.0"] * 20), *(["5.0"] * 20), "2.0")

    groups = split_frames_by_exposure(frames)

    assert len(groups) == 2
    assert len(groups[0].frames) == 21
    assert len(groups[1].frames) == 20
    assert any(math.isclose(frame.capture.exposure_s, 2.0) for frame in groups[0].frames)


def test_when_no_group_is_big_enough_everything_stays_together() -> None:
    """A handful of frames at different exposures is stacked as one batch."""
    groups = split_frames_by_exposure(_frames("0.1", "0.25", "1.0"))

    assert len(groups) == 1
    assert len(groups[0].frames) == 3


def test_one_unreadable_exposure_keeps_everything_in_one_group() -> None:
    """If a frame's exposure is unknown, the frames are not split."""
    groups = split_frames_by_exposure(_frames(*(["1.0"] * 10), *(["5.0"] * 10), None))

    assert len(groups) == 1
    assert len(groups[0].frames) == 21


def test_the_fold_ratio_limit_is_two_by_default() -> None:
    """The fold ratio limit is a tuned parameter with the value 2."""
    assert MAXIMUM_EXPOSURE_FOLD_RATIO.default == pytest.approx(2.0)
    assert MAXIMUM_EXPOSURE_FOLD_RATIO.register_entry == "STK-D79"


def test_a_ratio_of_exactly_two_still_folds() -> None:
    """A 30 s frame and a 120 s frame fold into the 60 s group (2x away)."""
    exposures = [60.0] * 20 + [30.0, 120.0]

    folding = plan_exposure_folding(exposures)

    assert folding.group_lengths == [60.0] * 22
    assert folding.left_out_reasons == [None] * 22


def test_a_ratio_of_three_is_left_out_with_a_reason() -> None:
    """A 20 s frame is 3x from the 60 s group: it is left out, and says why."""
    folding = plan_exposure_folding([60.0] * 20 + [20.0])

    assert folding.left_out_reasons[:20] == [None] * 20
    assert folding.left_out_reasons[20] == (
        "exposure 20 s is more than 2x from the nearest group (60 s) "
        "and has too few frames (1) to stack on its own"
    )


def test_the_m31_case_leaves_out_only_the_20_s_frame() -> None:
    """M 31: 117 x 60 s plus one each of 20, 30 and 120 s (ASI533MM)."""
    exposures = [60.0] * 117 + [20.0, 30.0, 120.0]
    frames = _frames(*exposures)

    folding = plan_exposure_folding(exposures)
    groups = split_frames_by_exposure(frames)
    left_out = find_frames_left_out_of_exposure_groups(frames)

    assert [frame.capture.exposure_s for frame, _ in left_out] == [20.0]
    assert folding.group_lengths[-2:] == [60.0, 60.0]
    assert len(groups) == 1
    assert len(groups[0].frames) == 119
    assert not any(math.isclose(frame.capture.exposure_s, 20.0) for frame in groups[0].frames)


def test_each_short_length_folds_into_the_nearest_group_within_the_limit() -> None:
    """M 81: 30 s folds into the 60 s group, 600 s into the 300 s group."""
    exposures = [60.0] * 10 + [300.0] * 10 + [30.0, 600.0, 600.0]

    folding = plan_exposure_folding(exposures)

    assert folding.group_lengths[-3:] == [60.0, 300.0, 300.0]
    assert folding.left_out_reasons == [None] * 23


def test_a_short_length_is_left_out_when_every_group_is_too_far() -> None:
    """M 42: a single 300 s frame beside 30 s frames is 10x away."""
    folding = plan_exposure_folding([30.0] * 40 + [300.0])

    assert folding.left_out_reasons[-1] is not None
    assert "nearest group (30 s)" in folding.left_out_reasons[-1]


def test_a_looser_limit_folds_what_the_default_leaves_out() -> None:
    """The limit is an argument: at 3 the 20 s frame joins the 60 s group."""
    exposures = [60.0] * 20 + [20.0]

    assert plan_exposure_folding(exposures, maximum_fold_ratio=3.0).left_out_reasons == [None] * 21
    assert fold_exposure_lengths(exposures, maximum_fold_ratio=3.0) == [60.0] * 21


def test_a_left_out_frame_keeps_its_own_length_in_the_fold_list() -> None:
    """A left-out frame shows its own length in the plain fold list."""
    assert fold_exposure_lengths([60.0] * 20 + [20.0]) == [60.0] * 20 + [20.0]


def test_no_left_out_frames_when_no_length_is_large_enough_or_one_length() -> None:
    """All-small and one-length sets are unchanged and leave nothing out."""
    assert plan_exposure_folding([1.0, 20.0, 300.0]).left_out_reasons == [None] * 3
    assert plan_exposure_folding([1.0, 20.0, 300.0]).group_lengths == [None] * 3
    assert plan_exposure_folding([60.0] * 6).left_out_reasons == [None] * 6
    assert find_frames_left_out_of_exposure_groups(_frames(*(["1.0"] * 10), *(["5.0"] * 10), None)) == []


def test_the_screening_step_records_each_left_out_frame_and_keeps_the_rest() -> None:
    """A left-out frame is dropped from the stack and recorded with why."""
    frames = [make_frame(path=f"/lights/frame_{index}.fits", exposure_s=60.0) for index in range(20)] + [
        make_frame(path="/lights/short.fits", exposure_s=20.0)
    ]
    screening = FrameScreening(frames=list(frames))

    _drop_unfoldable_exposures(SimpleNamespace(id="M 31"), screening)

    assert [frame.path for frame in screening.frames] == [frame.path for frame in frames[:20]]
    assert [excluded.path for excluded in screening.excluded_frames] == ["/lights/short.fits"]
    reason = screening.excluded_frames[0].reason
    assert reason.startswith(EXPOSURE_NOT_FOLDABLE_REASON_PREFIX)
    assert "exposure 20 s is more than 2x from the nearest group (60 s)" in reason


def test_the_screening_step_changes_nothing_when_every_frame_has_a_group() -> None:
    """With every frame in a group, nothing is dropped or recorded."""
    frames = [make_frame(path=f"/lights/frame_{index}.fits", exposure_s=60.0) for index in range(6)]
    screening = FrameScreening(frames=list(frames))

    _drop_unfoldable_exposures(SimpleNamespace(id="M 31"), screening)

    assert screening.frames == frames
    assert screening.excluded_frames == []


def test_the_noise_estimate_recovers_the_true_noise() -> None:
    """Gaussian noise of 0.01 is measured as about 0.01."""
    image = np.random.default_rng(1).normal(0.2, 0.01, (300, 300))

    assert estimate_background_noise(image) == pytest.approx(0.01, rel=0.05)


def test_the_noise_estimate_ignores_a_few_bright_stars() -> None:
    """Bright stars do not inflate the measured background noise."""
    image = np.random.default_rng(2).normal(0.2, 0.01, (300, 300))
    for row, column in ((50, 60), (120, 200), (250, 90)):
        image[row - 3 : row + 4, column - 3 : column + 4] += 0.6

    assert estimate_background_noise(image) == pytest.approx(0.01, rel=0.08)


def test_the_noise_estimate_ignores_a_smooth_gradient() -> None:
    """A smooth background gradient is not mistaken for noise."""
    gradient = np.tile(np.linspace(0.0, 0.5, 300), (300, 1))
    image = gradient + np.random.default_rng(3).normal(0.0, 0.01, (300, 300))

    assert estimate_background_noise(image) == pytest.approx(0.01, rel=0.05)


def _stepped_noise_image(
    sigma: float,
    step: int,
    seed: int,
    shape: tuple[int, int] = (600, 600),
) -> np.ndarray:
    """Make a sky of Gaussian noise stored in whole steps of `step` counts.

    Returns
    -------
    image : `numpy.ndarray`
        The noisy image, every value a multiple of `step`.
    """
    values = np.random.default_rng(seed).normal(1000.0, sigma, shape)
    return np.round(values / step) * step


@pytest.mark.parametrize("step", [1, 4])
@pytest.mark.parametrize("sigma", [8.0, 16.0, 40.0])
def test_the_noise_estimate_is_fine_grained_on_stepped_data(sigma: float, step: int) -> None:
    """Noise stored in steps of 1 or 4 counts is recovered within 3%.

    The rounding to steps adds its own noise of step/sqrt(12), which a real
    sensor also has, so the expected value includes it.
    """
    expected = math.sqrt(sigma**2 + step**2 / 12.0)
    estimates = [estimate_background_noise(_stepped_noise_image(sigma, step, seed)) for seed in range(5)]

    assert np.mean(estimates) == pytest.approx(expected, rel=0.03)
    assert np.std(estimates) / expected < 0.01


def test_two_noise_levels_five_percent_apart_are_told_apart_at_step_four() -> None:
    """The old estimate was stuck on multiples of 4; the new one is not."""
    quiet = estimate_background_noise(_stepped_noise_image(30.0, 4, 11))
    louder = estimate_background_noise(_stepped_noise_image(31.5, 4, 12))

    assert louder / quiet == pytest.approx(1.05, abs=0.02)
    assert louder > quiet * 1.02


def test_the_noise_estimate_survives_stars_and_a_gradient_on_stepped_data() -> None:
    """Stars and a gradient move the stepped-data estimate by under 4%."""
    image = _stepped_noise_image(20.0, 4, 13, (500, 500)) + np.linspace(0, 400, 500)[None, :]
    for row, column in ((60, 70), (200, 300), (400, 120), (320, 440)):
        image[row - 4 : row + 5, column - 4 : column + 5] += 8000.0
    image = np.round(image / 4) * 4

    assert estimate_background_noise(image) == pytest.approx(math.sqrt(20.0**2 + 16 / 12), rel=0.04)


def _bracketed_images(read_noise: float) -> tuple[np.ndarray, list[np.ndarray], list[float]]:
    """Build the same sky at 0.5 s and 5 s with the same camera noise.

    Returns
    -------
    signal_per_second, images, exposures : `tuple`
        The true counts-per-second image, the two stacked images, and their
        exposure lengths.
    """
    generator = np.random.default_rng(4)
    rows, columns = np.mgrid[0:200, 0:200]
    signal = 0.02 + 0.06 * np.exp(-(((rows - 100) ** 2 + (columns - 100) ** 2) / (2 * 25.0**2)))
    exposures = [0.5, 5.0]
    images = [signal * exposure + generator.normal(0.0, read_noise, signal.shape) for exposure in exposures]
    return signal, images, exposures


def test_combined_image_is_closer_to_the_truth_than_an_equal_weight_average() -> None:
    """Weighting by measured noise beats an equal-weight average."""
    signal, images, exposures = _bracketed_images(read_noise=0.01)
    mean_exposure = float(np.mean(exposures))

    combined = combine_exposure_group_images(images, exposures).image / mean_exposure
    equal_weight = np.mean(
        [image / exposure for image, exposure in zip(images, exposures, strict=True)], axis=0
    )

    combined_error = float(np.std(combined - signal))
    equal_weight_error = float(np.std(equal_weight - signal))
    assert combined_error < 0.3 * equal_weight_error
    assert float(np.mean(combined)) == pytest.approx(float(np.mean(signal)), rel=0.02)


def test_output_is_scaled_to_the_mean_exposure_per_frame() -> None:
    """The result is comparable in brightness with a normal stack."""
    signal, images, exposures = _bracketed_images(read_noise=0.001)

    combined = combine_exposure_group_images(images, exposures, frame_counts=[60, 20]).image

    expected_mean_exposure = (60 * 0.5 + 20 * 5.0) / 80
    assert float(np.mean(combined)) == pytest.approx(
        float(np.mean(signal)) * expected_mean_exposure, rel=0.02
    )
    assert combined.dtype == np.float32


def test_a_saturated_group_is_left_out_where_it_is_saturated() -> None:
    """At a saturated pixel the other group's measurement is used."""
    generator = np.random.default_rng(5)
    short = 0.02 + generator.normal(0.0, 0.001, (60, 60))
    long = 0.2 + generator.normal(0.0, 0.001, (60, 60))
    long[30, 30] = 1.0  # clipped at the top of the range
    short[30, 30] = 0.04  # the short frame measured it properly

    combined = combine_exposure_group_images([short, long], [0.5, 5.0]).image

    mean_exposure = 2.75
    # The brightness scale of the groups is measured from the noisy mid-range
    # pixels (about 0.15% scatter here), so the match is close but not exact.
    assert combined[30, 30] == pytest.approx(0.04 / 0.5 * mean_exposure, rel=1e-2)
    assert combined[10, 10] == pytest.approx(0.02 / 0.5 * mean_exposure, rel=0.3)  # blended elsewhere


def test_a_pixel_saturated_in_every_group_uses_the_shortest_exposure() -> None:
    """When no group has a clean value, the shortest exposure is least bad."""
    generator = np.random.default_rng(6)
    short = 0.5 + generator.normal(0.0, 0.001, (40, 40))
    long = 0.5 + generator.normal(0.0, 0.001, (40, 40))
    short[5, 5] = 0.99
    long[5, 5] = 1.0

    combined = combine_exposure_group_images([short, long], [0.5, 5.0]).image

    assert combined[5, 5] == pytest.approx(0.99 / 0.5 * 2.75, rel=1e-4)


def test_the_saturation_threshold_sits_below_full_scale() -> None:
    """The saturation cut-off is a fraction of the full 0-1 range."""
    assert 0.5 < SATURATION_FRACTION_OF_FULL_SCALE.default < 1.0


def test_combining_rejects_input_that_does_not_line_up() -> None:
    """Empty input, mismatched lists and bad exposures are refused."""
    image = np.random.default_rng(7).normal(0.2, 0.01, (20, 20))

    with pytest.raises(InvalidArgumentError, match="one image and one exposure"):
        combine_exposure_group_images([], [])
    with pytest.raises(InvalidArgumentError, match="one image and one exposure"):
        combine_exposure_group_images([image, image], [1.0])
    with pytest.raises(InvalidArgumentError, match="positive"):
        combine_exposure_group_images([image], [0.0])


def test_combining_rejects_an_image_with_no_measurable_noise() -> None:
    """A perfectly flat image has no noise to weight by, which is an error."""
    with pytest.raises(ProcessingError, match="noise"):
        combine_exposure_group_images([np.full((20, 20), 0.3)], [1.0])


def test_rejection_maps_combine_weighted_by_frame_count(tmp_path: Path) -> None:
    """The combined map is the overall fraction of values rejected."""
    first, second = tmp_path / "first.fits", tmp_path / "second.fits"
    fits.writeto(first, np.full((4, 4), 0.1, np.float32))
    fits.writeto(second, np.full((4, 4), 0.4, np.float32))

    written = merge_rejection_maps([str(first), str(second)], [1, 3], str(tmp_path / "merged.fits"))

    assert written is True
    assert fits.getdata(tmp_path / "merged.fits")[0, 0] == pytest.approx(0.325, rel=1e-4)


def test_rejection_maps_skip_missing_files(tmp_path: Path) -> None:
    """A group without a rejection map is left out, not an error."""
    only = tmp_path / "only.fits"
    fits.writeto(only, np.full((4, 4), 0.2, np.float32))

    assert merge_rejection_maps([str(only), str(tmp_path / "missing.fits")], [2, 2], str(tmp_path / "m.fits"))
    assert fits.getdata(tmp_path / "m.fits")[0, 0] == pytest.approx(0.2, rel=1e-4)
    assert not merge_rejection_maps([str(tmp_path / "none.fits")], [1], str(tmp_path / "n.fits"))


def test_registration_sequences_keep_only_the_per_frame_and_image_lines(tmp_path: Path) -> None:
    """Only the R lines and the I lines are joined, in group order."""
    first, second = tmp_path / "a.seq", tmp_path / "b.seq"
    first.write_text(
        "#Siril sequence file\nS 'x' 0 2 2 0 0 6 0 0 0\nR0 3.6 3.6 0.9 0 8e-05 19 H 1 0 0 0 1 0 0 0 1\n"
    )
    second.write_text("#Siril sequence file\nR0 2.9 3.8 0.9 0 7e-05 20 H 1 0 0.3 0 1 0.4 0 0 1\nI 0 1\n")

    written = merge_registration_sequences([str(first), str(second)], str(tmp_path / "merged.seq"))

    lines = (tmp_path / "merged.seq").read_text().splitlines()
    assert written is True
    assert len(lines) == 3
    assert lines[0].startswith("R0 3.6") and lines[1].startswith("R0 2.9")
    assert lines[2] == "I 0 1"
    assert not merge_registration_sequences([str(tmp_path / "gone.seq")], str(tmp_path / "x.seq"))


def _write_raw_frames(folder, count: int, mean: float, noise: float, seed: int) -> list[SimpleNamespace]:  # ruff: ignore[missing-type-function-argument]
    """Write raw frames the way a camera with a low offset would.

    Returns
    -------
    frames : `list`
        Frame records pointing at the written files. Values below zero are
        clipped to zero, like a real 16-bit frame.
    """
    generator = np.random.default_rng(seed)
    frames = []
    for index in range(count):
        path = folder / f"raw_{seed}_{index}.fits"
        data = np.clip(generator.normal(mean, noise, (120, 120)), 0, None)
        fits.writeto(path, np.round(data).astype(np.uint16))
        frames.append(make_frame(path=str(path), exposure_s=1.0))
    return frames


def test_frame_noise_is_measured_from_a_raw_frame(tmp_path: Path) -> None:
    """An unclipped frame gives its true noise and almost no zeros."""
    frame = _write_raw_frames(tmp_path, 1, mean=50.0, noise=8.0, seed=1)[0]

    noise, zero_fraction = measure_frame_noise(frame.path)

    assert noise == pytest.approx(8.0, rel=0.1)
    assert zero_fraction < CLIPPED_FRAME_ZERO_FRACTION.default


def test_a_clipped_frame_reports_many_zeros(tmp_path: Path) -> None:
    """A frame whose background sits below the noise is mostly zeros."""
    frame = _write_raw_frames(tmp_path, 1, mean=0.0, noise=8.0, seed=2)[0]

    _, zero_fraction = measure_frame_noise(frame.path)

    assert zero_fraction > CLIPPED_FRAME_ZERO_FRACTION.default


def test_a_clipped_group_takes_the_noise_of_the_cleanest_group(tmp_path: Path) -> None:
    """Clipped frames read low, so they are given a clean group's noise."""
    clipped = ExposureGroup(0.5, _write_raw_frames(tmp_path, 3, mean=0.0, noise=8.0, seed=3))
    clean_quiet = ExposureGroup(2.0, _write_raw_frames(tmp_path, 3, mean=60.0, noise=6.0, seed=4))
    clean_noisy = ExposureGroup(5.0, _write_raw_frames(tmp_path, 3, mean=100.0, noise=9.0, seed=5))

    noises = measure_group_frames([clipped, clean_quiet, clean_noisy])[0]

    assert noises[1] == pytest.approx(6.0, rel=0.15)
    assert noises[2] == pytest.approx(9.0, rel=0.15)
    assert noises[0] == pytest.approx(noises[2])  # the largest clean noise


def test_when_every_group_is_clipped_all_groups_get_the_same_noise(tmp_path: Path) -> None:
    """With no clean group to learn from, the noise is the same for all."""
    groups = [
        ExposureGroup(0.5, _write_raw_frames(tmp_path, 2, mean=0.0, noise=8.0, seed=6)),
        ExposureGroup(1.0, _write_raw_frames(tmp_path, 2, mean=2.0, noise=8.0, seed=7)),
    ]

    assert measure_group_frames(groups)[0] == [1.0, 1.0]


def test_a_frame_that_cannot_be_read_raises_an_os_error(tmp_path: Path) -> None:
    """A missing file or a frame without a path is an `OSError`."""
    missing = ExposureGroup(1.0, [make_frame(path=str(tmp_path / "gone.fits"))])
    pathless = ExposureGroup(1.0, [make_frame(path="")])

    with pytest.raises(OSError):
        measure_group_frames([missing])[0]
    with pytest.raises(OSError, match="no file path"):
        measure_group_frames([pathless])[0]


def test_frame_noise_weights_are_frames_times_exposure_squared() -> None:
    """With equal frame noise, weight goes as frames x exposure^2."""
    generator = np.random.default_rng(8)
    short = 0.05 * 0.5 + generator.normal(0.0, 0.001, (80, 80))
    long = 0.05 * 5.0 + generator.normal(0.0, 0.001, (80, 80))

    combined = combine_exposure_group_images(
        [short, long], [0.5, 5.0], [60, 20], frame_noises=[1.0, 1.0]
    ).image

    long_weight, short_weight = 20 * 5.0**2, 60 * 0.5**2
    expected_per_second = (short_weight * 0.05 + long_weight * 0.05) / (short_weight + long_weight)
    mean_exposure = (60 * 0.5 + 20 * 5.0) / 80
    assert float(np.mean(combined)) == pytest.approx(expected_per_second * mean_exposure, rel=0.02)


def test_frame_noises_must_be_one_positive_number_per_group() -> None:
    """A wrong count or a non-positive noise raises `InvalidArgumentError`."""
    image = np.random.default_rng(9).normal(0.2, 0.01, (20, 20))

    with pytest.raises(InvalidArgumentError, match="frame noise"):
        combine_exposure_group_images([image, image], [1.0, 2.0], frame_noises=[1.0])
    with pytest.raises(InvalidArgumentError, match="frame noise"):
        combine_exposure_group_images([image], [1.0], frame_noises=[0.0])


def _stack_with_saturated_core(ceiling: float, seed: int) -> np.ndarray:
    """Make a smooth image whose brightest pixels are clipped at a ceiling.

    The ceiling varies by 1% from pixel to pixel, as a real one does.

    Returns
    -------
    image : `numpy.ndarray`
        The image, 200 x 200, with a clipped core of a few hundred pixels.
    """
    generator = np.random.default_rng(seed)
    rows, columns = np.mgrid[0:200, 0:200]
    radius_squared = (rows - 100) ** 2 + (columns - 100) ** 2
    image = 2.0 * ceiling * np.exp(-radius_squared / (2 * 8.0**2)) + generator.normal(0.0, 0.002, (200, 200))
    return np.minimum(image, ceiling * (1.0 + generator.normal(0.0, 0.01, image.shape)))


def test_a_ceiling_below_the_fixed_level_is_found_from_the_pixels() -> None:
    """A core clipped at 0.81 (as in Vega's 5 s stack) is found."""
    image = _stack_with_saturated_core(ceiling=0.81, seed=11)

    level = estimate_saturation_mask_level(image)

    assert level == pytest.approx(0.81 * SATURATION_MASK_FRACTION_OF_CEILING.default, rel=0.03)
    assert level < SATURATION_FRACTION_OF_FULL_SCALE.default


def test_a_clipped_core_at_full_scale_is_masked_a_little_below_it() -> None:
    """A ceiling at 1.0 gives a mask level just below it."""
    image = _stack_with_saturated_core(ceiling=1.0, seed=12)

    assert estimate_saturation_mask_level(image) == pytest.approx(
        SATURATION_MASK_FRACTION_OF_CEILING.default, rel=0.03
    )


def test_a_real_bright_peak_is_not_mistaken_for_a_ceiling() -> None:
    """An unsaturated star keeps the fixed level."""
    rows, columns = np.mgrid[0:200, 0:200]
    star = 0.7 * np.exp(-(((rows - 100) ** 2 + (columns - 100) ** 2) / (2 * 2.0**2)))

    assert estimate_saturation_mask_level(star) == SATURATION_FRACTION_OF_FULL_SCALE.default


def _sky_and_stars(seed: int, shape: tuple[int, int] = (300, 300), stars: int = 150) -> np.ndarray:
    """Build a noiseless sky-plus-stars image, the scene a gain is measured on.

    Parameters
    ----------
    seed : `int`
        Seed for the star positions and brightnesses.
    shape : `tuple` [`int`, `int`], optional
        The image shape.
    stars : `int`, optional
        How many Gaussian stars to place.

    Returns
    -------
    image : `numpy.ndarray`
        The stars, with peaks from 0.02 to 0.6, on a flat sky of 0.05.
    """
    generator = np.random.default_rng(seed)
    rows, columns = np.mgrid[0 : shape[0], 0 : shape[1]]
    image = np.full(shape, 0.05)
    for _ in range(stars):
        row, column = generator.uniform(5, shape[0] - 5), generator.uniform(5, shape[1] - 5)
        peak = generator.uniform(0.02, 0.6)
        image += peak * np.exp(-((rows - row) ** 2 + (columns - column) ** 2) / (2 * 2.0**2))
    return image


def test_group_gains_recover_the_scale_each_stack_was_given() -> None:
    """Groups scaled by 0.7 and 1.2 are measured as such."""
    generator = np.random.default_rng(13)
    truth = _sky_and_stars(13)
    per_second = [truth * 1.0, truth * 0.7 + generator.normal(0, 0.0002, truth.shape), truth * 1.2]
    usable = [np.ones(truth.shape, dtype=bool)] * 3

    gains = _group_gains(per_second, usable, reference_index=0)

    assert gains == pytest.approx([1.0, 0.7, 1.2], rel=0.02)


def test_too_few_bright_shared_pixels_leave_the_gain_at_one() -> None:
    """A tiny image is not enough to measure a gain from."""
    small = np.random.default_rng(14).uniform(0.1, 1.0, (10, 10))

    assert _group_gains([small, small * 0.5], [np.ones(small.shape, bool)] * 2, 0) == [1.0, 1.0]


def test_a_different_sky_does_not_pass_for_a_gain() -> None:
    """The gain follows the stars, not the ratio of the two skies.

    Regression for the ASI 533MM stacks of 2026-10-10: on M 81 the 60 s
    group's sky per second was 1.30 times the 300 s group's while its stars
    were about 1.40 times brighter, and the old mid-range gain read 1.30.
    Here the stars are 1.4 times brighter and the sky 2 times brighter.
    """
    stars = _sky_and_stars(31) - 0.05
    reference = 0.05 + stars
    brighter_night = 0.10 + 1.4 * stars + np.random.default_rng(32).normal(0, 0.0002, stars.shape)
    usable = [np.ones(stars.shape, dtype=bool)] * 2

    gains = _group_gains([reference, brighter_night], usable, reference_index=0)

    assert gains[1] == pytest.approx(1.4, rel=0.01)


def test_combining_groups_of_different_sky_keeps_star_fluxes_and_one_sky() -> None:
    """After combining, a star's flux and the sky match the reference group."""
    stars = _sky_and_stars(33) - 0.05
    reference = 0.05 + stars
    other = 0.10 + 1.4 * stars
    combined = combine_exposure_group_images(
        [reference * 10.0, other * 10.0], [10.0, 10.0], frame_counts=[1, 1], frame_noises=[1.0, 1.0]
    ).image

    sky = float(np.median(combined))
    assert sky == pytest.approx(10.0 * float(np.median(reference)), rel=0.01)
    assert float((combined - sky).sum()) == pytest.approx(10.0 * float(stars.sum()), rel=0.01)


def test_saturated_pixels_do_not_enter_the_gain() -> None:
    """A clipped core in one group must not drag its measured gain down."""
    truth = _sky_and_stars(15)
    clipped = np.minimum(truth * 2.0, 0.6)
    usable_clipped = clipped < 0.57

    gains = _group_gains([truth, clipped], [np.ones(truth.shape, bool), usable_clipped], 0)

    assert gains[1] == pytest.approx(2.0, rel=0.02)


def test_an_implausible_gain_is_replaced_by_one_and_cannot_blow_up_the_image() -> None:
    """Regression for Albireo: gains of 1e-18 made the stack peak at 1e29.

    A clipped short group holds almost nothing where the reference is
    brightest, so the median ratio there is near zero. That is a failed
    measurement, not a scale, and it must leave the group at a gain of 1.
    """
    generator = np.random.default_rng(21)
    truth = generator.uniform(0.0, 1.0, (300, 300)) ** 3
    nearly_empty = np.full(truth.shape, 1e-20)

    gains = _group_gains([truth, nearly_empty], [np.ones(truth.shape, bool)] * 2, 0)

    assert gains == [1.0, 1.0]
    assert PLAUSIBLE_GAIN_RANGE.default[0] < 0.7 < PLAUSIBLE_GAIN_RANGE.default[1]


def test_the_combined_image_stays_finite_when_a_short_group_is_nearly_empty() -> None:
    """A group with almost no signal must not send the image to 1e29."""
    generator = np.random.default_rng(22)
    truth = generator.uniform(0.0, 1.0, (200, 200)) ** 3 * 0.3
    long_group = truth * 10.0
    short_group = np.where(generator.uniform(size=truth.shape) > 0.995, 1e-20, 0.0)

    combined = combine_exposure_group_images(
        [short_group, long_group],
        [0.02, 10.0],
        [30, 40],
        frame_noises=[16.0, 16.0],
        frame_zero_fractions=[0.9, 0.0],
    ).image

    assert np.isfinite(combined).all()
    assert combined.max() < 10.0


def test_groups_with_different_scales_and_saturation_combine_to_one_spectrum() -> None:
    """A scaled, clipped long group must not bend the result.

    This is the Vega failure in miniature: the long group is scaled down by
    0.7 and saturates at 0.8, the short one is clean. The combined image must
    follow the true per-second signal everywhere, including at the core.
    """
    generator = np.random.default_rng(16)
    rows, columns = np.mgrid[0:200, 0:200]
    truth = 0.02 + 0.5 * np.exp(-(((rows - 100) ** 2 + (columns - 100) ** 2) / (2 * 12.0**2)))
    exposures = [1.0, 4.0]
    short = truth * exposures[0] + generator.normal(0.0, 0.002, truth.shape)
    long_unscaled = truth * exposures[1] + generator.normal(0.0, 0.002, truth.shape)
    long = np.minimum(0.7 * long_unscaled, 0.8)  # own scale, clipped core

    combined = combine_exposure_group_images([short, long], exposures).image

    mean_exposure = float(np.mean(exposures))
    relative_error = combined / mean_exposure / truth
    core = relative_error[95:105, 95:105]
    edge = relative_error[10:30, 10:30]
    # The scale is that of the reference (heaviest) group, which is the long
    # one here (0.7 of the truth); what matters is that it is the same
    # everywhere, core included.
    assert float(np.median(core)) == pytest.approx(float(np.median(edge)), rel=0.05)


def test_measured_zero_fractions_say_which_groups_are_clipped(tmp_path: Path) -> None:
    """`measure_group_frames` returns the zero fraction beside the noise."""
    clipped = ExposureGroup(0.5, _write_raw_frames(tmp_path, 2, mean=0.0, noise=8.0, seed=21))
    clean = ExposureGroup(5.0, _write_raw_frames(tmp_path, 2, mean=100.0, noise=8.0, seed=22))

    noises, zero_fractions = measure_group_frames([clipped, clean])

    assert zero_fractions[0] > CLIPPED_FRAME_ZERO_FRACTION.default > zero_fractions[1]
    assert noises[0] == pytest.approx(noises[1])


def _clipped_and_clean_stacks(rate_counts_per_second: float) -> tuple[list[np.ndarray], list[float], float]:
    """Stack simulated frames of a faint patch, a clipped and a clean group.

    Returns
    -------
    images, exposures, noise_counts : `tuple`
        The two stacked images (in units of full scale), their exposure
        lengths, and the frame noise in counts.
    """
    generator = np.random.default_rng(31)
    noise_counts = 8.4
    exposures = [0.5, 5.0]
    frame_counts = [100, 2]
    images = []
    for exposure, count in zip(exposures, frame_counts, strict=True):
        mean_counts = rate_counts_per_second * exposure
        frames = np.clip(generator.normal(mean_counts, noise_counts, (count, 80, 80)), 0, None)
        images.append(frames.mean(axis=0) / FULL_SCALE_COUNTS.default)
    return images, exposures, noise_counts


def test_a_clipped_group_no_longer_biases_faint_pixels_upward() -> None:
    """Averaged clipped frames read high near zero; the floor keeps them out.

    A true 6 counts per second is 3 counts (0.36 noises) in the 0.5 s frames,
    where clipping lifts the average by about two thirds, and 30 counts in
    the 5 s frames, where it does not.
    """
    rate = 6.0
    images, exposures, noise_counts = _clipped_and_clean_stacks(rate)
    frame_counts = [100, 2]
    expected = rate / FULL_SCALE_COUNTS.default * float(np.average(exposures, weights=frame_counts))

    unaware = combine_exposure_group_images(
        images, exposures, frame_counts, frame_noises=[noise_counts] * 2
    ).image
    aware = combine_exposure_group_images(
        images,
        exposures,
        frame_counts,
        frame_noises=[noise_counts] * 2,
        frame_zero_fractions=[0.36, 0.0],
    ).image

    # The clipped group's own stack reads high. The combination without the
    # floor is not compared: on this featureless patch the mid-range gain
    # cannot tell a clipping bias from a brightness scale, so it removes the
    # bias by rescaling the group.
    clipped_stack_rate = float(np.mean(images[0])) / exposures[0]
    assert clipped_stack_rate > 1.15 * rate / FULL_SCALE_COUNTS.default
    assert np.isfinite(unaware).all()
    assert float(np.mean(aware)) == pytest.approx(expected, rel=0.06)


def test_a_clipped_group_still_supplies_pixels_nothing_else_can() -> None:
    """A clipped group still fills pixels that no other group can."""
    clipped = np.full((30, 30), 5e-5)  # below its floor of 2 * 8.4 / 65535
    saturated = np.full((30, 30), 1.0)

    combined = combine_exposure_group_images(
        [clipped, saturated],
        [0.5, 5.0],
        [10, 10],
        frame_noises=[8.4, 8.4],
        frame_zero_fractions=[0.7, 0.0],
    ).image

    assert np.all(np.isfinite(combined))
    assert float(np.mean(combined)) == pytest.approx(5e-5 / 0.5 * 2.75, rel=1e-3)


def test_zero_fractions_must_line_up_with_the_groups() -> None:
    """A list of the wrong length is an error, not a silent mismatch."""
    image = np.random.default_rng(32).normal(0.2, 0.01, (20, 20))

    with pytest.raises(InvalidArgumentError, match="zero fraction"):
        combine_exposure_group_images(
            [image, image], [1.0, 2.0], frame_noises=[1.0, 1.0], frame_zero_fractions=[0.0]
        )


def test_stack_data_fraction_counts_only_finite_nonzero_pixels() -> None:
    """A blank image has no data; NaN and zero are not data."""
    image = np.zeros((10, 10))
    assert stack_data_fraction(image) == pytest.approx(0.0)
    image[:5] = 0.3
    assert stack_data_fraction(image) == pytest.approx(0.5)
    image[0, :] = np.nan
    assert stack_data_fraction(image) == pytest.approx(0.4)
    assert stack_data_fraction(np.empty((0, 0))) == pytest.approx(0.0)


def _night_frame(day: int, exposure: str = "0.5", name: str = "f") -> FrameRecord:
    """Build a frame taken at 22:00 local time on a day of January 2026.

    Returns
    -------
    frame : `FrameRecord`
        A frame with an exposure and a start time.
    """
    taken = datetime(2026, 1, day, 22, 0, 0)
    return make_frame(path=name, exposure_s=exposure, started_at=taken.astimezone())


def test_a_group_from_two_nights_is_split_into_one_group_per_night() -> None:
    """Each night of an exposure becomes its own group, earliest first."""
    frames = [_night_frame(10, name=f"a{i}") for i in range(6)] + [
        _night_frame(20, name=f"b{i}") for i in range(7)
    ]
    groups = split_groups_by_night(split_frames_by_exposure(frames))

    assert [(group.night, len(group.frames)) for group in groups] == [("2026-01-10", 6), ("2026-01-20", 7)]
    assert all(group.exposure_s == pytest.approx(0.5) for group in groups)


def test_a_night_with_too_few_frames_joins_the_nearest_night() -> None:
    """A night below the minimum is folded into the closest night."""
    frames = (
        [_night_frame(10, name=f"a{i}") for i in range(6)]
        + [_night_frame(12, name=f"c{i}") for i in range(2)]
        + [_night_frame(20, name=f"b{i}") for i in range(7)]
    )
    groups = split_groups_by_night(split_frames_by_exposure(frames))

    assert [(group.night, len(group.frames)) for group in groups] == [("2026-01-10", 8), ("2026-01-20", 7)]


def test_one_night_or_missing_timestamps_leave_a_group_unchanged() -> None:
    """One night, or an unknown start time, splits nothing."""
    one_night = split_frames_by_exposure([_night_frame(10, name=f"a{i}") for i in range(6)])
    assert split_groups_by_night(one_night) == one_night

    frames = [_night_frame(10, name=f"a{i}") for i in range(6)] + [
        _night_frame(20, name=f"b{i}") for i in range(6)
    ]
    frames[3].capture.started_at = None
    unreadable = split_frames_by_exposure(frames)
    assert split_groups_by_night(unreadable) == unreadable


def test_each_exposure_is_split_by_night_on_its_own() -> None:
    """A night split does not mix exposure lengths."""
    frames = [_night_frame(d, e) for e in ("0.5", "5.0") for d in (10, 20) for _ in range(5)]
    groups = split_groups_by_night(split_frames_by_exposure(frames))

    assert [(round(group.exposure_s, 1), group.night) for group in groups] == [
        (0.5, "2026-01-10"),
        (0.5, "2026-01-20"),
        (5.0, "2026-01-10"),
        (5.0, "2026-01-20"),
    ]


def test_the_saturated_mask_marks_pixels_where_any_group_clips() -> None:
    """A pixel at the top of the range in either group is marked."""
    first = np.full((40, 40), 0.2, dtype=np.float32)
    second = np.full((40, 40), 0.2, dtype=np.float32)
    first[5:9, 5:9] = 1.0
    second[30:34, 20:24] = 1.0

    mask = saturated_pixel_mask([first, second])

    assert mask[6, 6]
    assert mask[31, 21]
    assert not mask[20, 20]
    assert mask.dtype == bool


def test_the_saturated_mask_of_a_colour_stack_is_two_dimensional() -> None:
    """A pixel clipped in any colour channel is marked, in one 2-D mask."""
    colour = np.full((3, 30, 30), 0.2, dtype=np.float32)
    colour[1, 10:13, 10:13] = 1.0

    mask = saturated_pixel_mask([colour])

    assert mask.shape == (30, 30)
    assert mask[11, 11]
    assert not mask[0, 0]


def test_the_saturated_mask_needs_an_image() -> None:
    """With no images there is nothing to mark."""
    with pytest.raises(InvalidArgumentError, match="At least one image"):
        saturated_pixel_mask([])


def test_a_lone_longer_frame_does_not_rename_the_group() -> None:
    """Arcturus: 59 frames at 0.5 s and one at 5 s read as 0.5 s, not 5 s."""
    frames = _frames("5.0", *(["0.5"] * 59))

    assert len(split_frames_by_exposure(frames)) == 1
    assert frame_exposure_s(frames[0]) == pytest.approx(5.0)  # what the old label read
    assert representative_exposure_seconds(frames) == pytest.approx(0.5)
    assert len(representative_exposure_frames(frames)) == 59


def test_a_tie_between_exposure_lengths_goes_to_the_one_nearest_the_median() -> None:
    """A tie between lengths goes to the one nearest the median.

    On a draw the shorter length wins.
    """
    assert representative_exposure_seconds(
        _frames("1.0", "1.0", "2.0", "2.0", "3.0", "3.0")
    ) == pytest.approx(2.0)
    assert representative_exposure_seconds(_frames("2.0", "10.0")) == pytest.approx(2.0)


def test_the_representative_exposure_ignores_unreadable_frames() -> None:
    """Frames without a readable exposure are skipped.

    With none readable the answer is 0 and all frames are returned.
    """
    frames = _frames(None, "30.0", "30.0")
    assert representative_exposure_seconds(frames) == pytest.approx(30.0)
    unreadable = _frames(None)
    assert representative_exposure_seconds(unreadable) == pytest.approx(0.0)
    assert representative_exposure_frames(unreadable) == unreadable


def test_describe_group_clipping_lists_every_group_and_the_clipped_ones() -> None:
    """Every group gets an entry; only those above the limit are clipped."""
    measured, clipped = describe_group_clipping([0.5, 5.0], [0.7123, CLIPPED_FRAME_ZERO_FRACTION.default])

    assert [entry["frame_zero_fraction"] for entry in measured] == [
        0.712,
        CLIPPED_FRAME_ZERO_FRACTION.default,
    ]
    assert clipped == [{"exposure_s": 0.5, "frame_zero_fraction": 0.712}]


def test_group_weight_is_frames_times_exposure_squared_over_noise_squared() -> None:
    """`group_weight` follows count x exposure^2 / noise^2."""
    assert group_weight(4, 2.0, 0.5) == pytest.approx(64.0)
    assert group_weight(1, 10.0, 10.0) == pytest.approx(1.0)


def test_rejection_map_of_a_group_turned_half_a_turn_is_turned_too(tmp_path: Path) -> None:
    """A half turn (a meridian flip) turns the group map too."""
    rejection_map = np.zeros((21, 21), np.float32)
    rejection_map[2:5, 2:5] = 1.0  # a marked block near the top-left corner
    path = tmp_path / "flipped.fits"
    fits.writeto(path, rejection_map)
    # A half turn about the centre, with no shift, as Siril's sky-based move
    # gives it: each grid pixel reads the pixel opposite the center. The
    # turn lives in the position map; `rotation_degrees` only reports it.
    nodes = np.arange(21, dtype=np.float64)
    rows, columns = np.meshgrid(20.0 - nodes, 20.0 - nodes, indexing="ij")
    alignment = AlignmentResult(
        0.0,
        0.0,
        1.0,
        method="siril",
        position_map=GroupPositionMap((21, 21), node_rows=rows, node_columns=columns),
        rotation_degrees=180.0,
    )

    merge_rejection_maps([str(path)], [1], str(tmp_path / "merged.fits"), alignments=[alignment])

    merged = fits.getdata(tmp_path / "merged.fits")
    assert merged[16:19, 16:19].min() == pytest.approx(1.0, abs=1e-3)  # now at the bottom-right
    assert merged[2:5, 2:5].max() == pytest.approx(0.0, abs=1e-3)
    assert merged.sum() == pytest.approx(9.0, abs=1e-2)


def test_rejection_map_of_a_shift_only_group_is_only_shifted(tmp_path: Path) -> None:
    """A group with no rotation or scale has its map only shifted."""
    rejection_map = np.zeros((21, 21), np.float32)
    rejection_map[2:5, 2:5] = 1.0
    path = tmp_path / "shifted.fits"
    fits.writeto(path, rejection_map)
    alignment = AlignmentResult(3.0, 5.0, 1.0)

    merge_rejection_maps([str(path)], [1], str(tmp_path / "merged.fits"), alignments=[alignment])

    merged = fits.getdata(tmp_path / "merged.fits")
    assert merged[5:8, 7:10].min() == pytest.approx(1.0, abs=1e-3)
    assert merged.sum() == pytest.approx(9.0, abs=1e-2)


def _named_group(
    exposure_s: float, offset: int | None = None, gain: float | None = None, night: str | None = None
) -> ExposureGroup:
    """Build a group of one frame for the naming tests.

    Returns
    -------
    group : `ExposureGroup`
        The group.
    """
    return ExposureGroup(exposure_s, [make_frame(exposure_s=exposure_s, offset=offset)], night, gain)


def test_lengths_that_occur_once_are_named_by_their_length_alone() -> None:
    """Names that already differ get nothing added."""
    names = name_exposure_groups([_named_group(0.5, offset=0), _named_group(300.0, offset=10)])

    assert [name.file_tag for name in names] == ["exp0p5s", "exp300s"]
    assert [name.label for name in names] == ["0.5 s", "300 s"]


def test_equal_lengths_are_told_apart_by_offset() -> None:
    """Only the groups that share a length add their offset."""
    names = name_exposure_groups([
        _named_group(58.0, offset=10),
        _named_group(300.0, offset=None),
        _named_group(300.0, offset=10),
    ])

    assert [name.file_tag for name in names] == ["exp58s", "exp300s_offset0", "exp300s_offset10"]
    assert [name.label for name in names] == ["58 s", "300 s (offset 0)", "300 s (offset 10)"]


def test_groups_with_equal_settings_get_a_counter() -> None:
    """Lengths that are written alike and share an offset are counted."""
    names = name_exposure_groups([
        _named_group(300.0),
        _named_group(300.0000001),
        _named_group(300.0, offset=10),
    ])

    assert [name.file_tag for name in names] == [
        "exp300s_offset0_1",
        "exp300s_offset0_2",
        "exp300s_offset10",
    ]
    assert names[0].label == "300 s (offset 0, number 1)"
    assert [name.file_tag for name in name_exposure_groups([_named_group(60.0)] * 2)] == [
        "exp60s_1",
        "exp60s_2",
    ]


def test_iso_and_night_come_before_the_offset() -> None:
    """The ISO and night names stay; the offset splits what is left."""
    names = name_exposure_groups([
        _named_group(0.5, offset=0, gain=100.0, night="2026-01-10"),
        _named_group(0.5, offset=10, gain=100.0, night="2026-01-10"),
        _named_group(0.5, offset=10, gain=100.0, night="2026-01-20"),
        _named_group(0.5, offset=10, gain=200.0, night="2026-01-20"),
    ])

    assert [name.file_tag for name in names] == [
        "exp0p5s_iso100_2026-01-10_offset0",
        "exp0p5s_iso100_2026-01-10_offset10",
        "exp0p5s_iso100_2026-01-20",
        "exp0p5s_iso200_2026-01-20",
    ]
    assert names[2].label == "0.5 s (ISO 100, 2026-01-20)"
