"""Purpose: Unit tests for the calibration masters applied to the lights.

Description: The Nikon D5300 dark masters already contain the bias level, and
Siril subtracts a bias master as well when both are given. On the 300 mm
session of NGC 7023 (2023-10-07) that drove a 30 s light (median 672 ADU, dark
598, bias 598) below zero and the stack came out blank. These tests check the
choice of masters and the parsing of Siril's negative-pixel warning, which was
printed 40 times in that run and never reached the quality summary.
"""

import pytest

from astrometricslib._internal.drivers.siril.core.output_parsing import parse_negative_pixel_percentage
from astrometricslib._internal.drivers.siril.stacking import (
    dominant_exposure,
    light_calibration_flags,
    representative_light_temperature_c,
)
from astrometricslib.models.test.frame_support import make_frame


def test_bias_is_left_off_the_lights_when_a_dark_is_applied() -> None:
    """A dark master holds the bias, so it is not subtracted twice."""
    dark_flag, flat_flag, bias_flag = light_calibration_flags(num_darks=20, num_flats=10, num_biases=100)

    assert dark_flag == "-dark=dark_stacked"
    assert flat_flag == "-flat=flat_stacked"
    assert bias_flag == ""


def test_bias_is_applied_to_the_lights_when_there_is_no_dark() -> None:
    """Without a dark master the bias still has to come off the lights."""
    assert light_calibration_flags(num_darks=0, num_flats=10, num_biases=100)[2] == "-bias=bias_stacked"


@pytest.mark.parametrize(
    ("counts", "expected"),
    [
        ((0, 0, 0), ("", "", "")),
        ((5, 0, 0), ("-dark=dark_stacked", "", "")),
        ((0, 4, 0), ("", "-flat=flat_stacked", "")),
    ],
)
def test_masters_that_are_missing_are_not_applied(
    counts: tuple[int, int, int], expected: tuple[str, str, str]
) -> None:
    """A master that was not found adds no option; no dark means no dark."""
    assert light_calibration_flags(*counts) == expected


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        (
            "2026-09-21 17:26:29,567 - INFO - log: After dark subtraction, the image contains many "
            "negative pixels (99%), calibration frames are probably incorrect",
            99,
        ),
        ("log: After dark subtraction, the image contains many negative pixels (45%), x", 45),
        ("log: Total: 0 failed, 140 registered.", None),
        ("", None),
    ],
)
def test_negative_pixel_warning_is_read_from_siril_lines(line: str, expected: int | None) -> None:
    """The percentage comes from Siril's warning; other lines give `None`."""
    assert parse_negative_pixel_percentage(line) == expected


def test_the_dark_exposure_is_the_most_common_one_not_the_first_frames() -> None:
    """A batch led by one odd frame gets the dark of the majority length."""
    frames = [make_frame(exposure_s=60.0)] + [make_frame(exposure_s=300.0) for _ in range(5)]

    assert dominant_exposure(frames) == pytest.approx(300.0)


def test_the_dominant_exposure_of_frames_without_one_is_zero() -> None:
    """With no known exposure the lookup falls back to 0."""
    assert dominant_exposure([]) == pytest.approx(0.0)
    assert dominant_exposure([make_frame()]) == pytest.approx(0.0)


def test_representative_light_temperature_is_the_mean_of_the_frames() -> None:
    """The dark is matched to the batch's mean temperature.

    Arcturus was once calibrated with a dark at about 0 C while its light
    frames drifted from -2.9 C to -10.7 C, because no temperature was found.
    """
    frames = [make_frame(sensor_temperature_c=-2.9), make_frame(sensor_temperature_c=-10.7)]

    assert representative_light_temperature_c(frames) == pytest.approx(-6.8)


def test_representative_light_temperature_skips_frames_missing_it() -> None:
    """A frame that never recorded a temperature doesn't skew the mean."""
    frames = [make_frame(sensor_temperature_c=-5.0), make_frame()]

    assert representative_light_temperature_c(frames) == pytest.approx(-5.0)


def test_representative_light_temperature_of_frames_without_one_is_none() -> None:
    """With no known temperature at all, there is nothing to average."""
    assert representative_light_temperature_c([]) is None
    assert representative_light_temperature_c([make_frame()]) is None
