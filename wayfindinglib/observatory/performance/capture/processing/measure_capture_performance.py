"""Purpose: Measure how much of a night went to exposing.

Description: Adds up the exposure time of the night's light frames and
compares it with the time from the first frame to the last. It is a pure
function of the frames passed in.
"""

from collections.abc import Sequence

from wayfindinglib.models.session.capture_frame import CaptureFrame
from wayfindinglib.models.session.capture_quality import CaptureEfficiency


def measure_efficiency(frames: Sequence[CaptureFrame]) -> CaptureEfficiency:
    """Measure how much of the night's span went to exposing.

    Returns
    -------
    efficiency : `CaptureEfficiency`
        Total exposure time, the span from first start to last end, and their
        ratio. The ratio is `None` for fewer than two frames.
    """
    if not frames:
        return CaptureEfficiency()
    light_seconds = sum(frame.exposure_s for frame in frames)
    span = max(frame.timestamp + frame.exposure_s for frame in frames) - min(
        frame.timestamp for frame in frames
    )
    return CaptureEfficiency(
        light_exposure_s=light_seconds,
        span_s=span,
        duty_cycle=light_seconds / span if len(frames) > 1 and span > 0 else None,
    )
