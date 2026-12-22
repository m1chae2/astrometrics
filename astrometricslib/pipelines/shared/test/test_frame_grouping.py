"""Unit tests for frame grouping and spectral classification utilities.

Verifies that frame_is_spectral accurately detects spectroscopy frames from
both object models and dictionaries across various filter representations
(FilterType.SPEC, 'SPEC', 'Star Analyzer 200', 'Spectroscopy').
"""

import logging
from types import SimpleNamespace

import pytest

from astrometricslib.foundation.enums import FilterType
from astrometricslib.models.target import FrameCapture, FrameRecord
from astrometricslib.models.test.frame_support import make_frame
from astrometricslib.pipelines.shared.frame_grouping import (
    frame_exposure_s,
    frame_is_spectral,
    split_standard_and_spectral_frames,
)
from astrometricslib.utilities.frame_identity import filter_is_spectral


def test_frame_is_spectral_with_objects() -> None:
    """Verify frame_is_spectral with FrameRecord object instances."""
    spec_frame = FrameRecord(path="/path/spec.fits", capture=FrameCapture(filter=FilterType.SPEC))
    assert frame_is_spectral(spec_frame) is True

    l_frame = FrameRecord(path="/path/lum.fits", capture=FrameCapture(filter=FilterType.L))
    assert frame_is_spectral(l_frame) is False


@pytest.mark.parametrize("name", ["SPEC", "Star Analyzer 200", "Spectroscopy", FilterType.SPEC])
def test_every_spelling_of_the_grating_is_spectral(name: str) -> None:
    """The filter's name, its value and its other name are one filter."""
    assert filter_is_spectral(name) is True
    assert filter_is_spectral("Luminance") is False
    assert filter_is_spectral(None) is False


@pytest.mark.parametrize(
    ("frame", "expected"),
    [
        (make_frame(exposure_s=0.5), 0.5),
        (make_frame(exposure_s=5), 5.0),
        (make_frame(exposure_s=0.0), None),
        (make_frame(exposure_s=-3.0), None),
        (make_frame(exposure_s="nan"), None),
        (make_frame(exposure_s="inf"), None),
        (make_frame(exposure_s=None), None),
        (make_frame(), None),
    ],
)
def test_frame_exposure_seconds_gives_only_a_usable_length(
    frame: FrameRecord, expected: float | None
) -> None:
    """A length that cannot be used gives `None`."""
    assert frame_exposure_s(frame) == (pytest.approx(expected) if expected is not None else None)


def test_every_exposure_reader_is_the_one_function() -> None:
    """Stacking, the frame measurements and the membership share one reader."""
    from astrometricslib.pipelines.shared.quality import frame_measurement
    from astrometricslib.pipelines.stacking.post_processing import stack_membership
    from astrometricslib.pipelines.stacking.processing import exposure_groups

    assert exposure_groups.frame_exposure_s is frame_exposure_s
    assert stack_membership.frame_exposure_s is frame_exposure_s
    assert frame_measurement.frame_exposure_s is frame_exposure_s


def test_split_logs_that_it_sorts_and_does_not_stack(caplog: pytest.LogCaptureFixture) -> None:
    """Verify the split logs that it sorts frames, not that it stacks."""
    target = SimpleNamespace(id="M 57")

    with caplog.at_level(logging.INFO):
        split_standard_and_spectral_frames(target, [])

    assert "[M 57] Sorting frames into luminance and spectral groups..." in caplog.messages
    assert not any("Stacking" in message for message in caplog.messages)
