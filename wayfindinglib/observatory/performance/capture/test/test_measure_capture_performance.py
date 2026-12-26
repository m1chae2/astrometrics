"""Purpose: Unit tests for capture processing.

Description: Verifies how much of a night was spent exposing.
"""

from typing import Any

import pytest

from wayfindinglib.observatory.performance.capture.processing.measure_capture_performance import (
    measure_efficiency,
)


def test_efficiency_is_exposure_time_over_the_span(make_frame: Any) -> None:
    """Verify the duty cycle is light seconds divided by the span."""
    frames = [make_frame(index) for index in range(3)]  # 30 s every 60 s.

    efficiency = measure_efficiency(frames)

    assert efficiency.light_exposure_s == pytest.approx(90.0)
    assert efficiency.span_s == pytest.approx(150.0)
    assert efficiency.duty_cycle == pytest.approx(0.6)


def test_efficiency_of_one_frame_has_no_duty_cycle(make_frame: Any) -> None:
    """Verify a single frame gives no ratio."""
    assert measure_efficiency([make_frame(0)]).duty_cycle is None


def test_efficiency_of_no_frames_is_empty() -> None:
    """Verify an empty night reports zeros."""
    efficiency = measure_efficiency([])

    assert efficiency.light_exposure_s == pytest.approx(0.0)
    assert efficiency.duty_cycle is None
