"""Purpose: Test that rows carry the science limits they were judged with.

Description: A caller that quotes a limit (a spectral match limit, the dark
temperature tolerance or a saturation limit) reads it from the row it holds,
not from a copy of the number. These tests check that each value equals the
library constant it replaces.
"""

from astrometricslib.pipelines.shared.quality.metrics import FRAME_METRICS, FRAME_SATURATED_PIXEL_FRACTION
from astrometricslib.pipelines.stacking.post_processing.exposure_saturation import (
    SATURATED_BLOB_MINIMUM_PIXELS,
    SATURATED_FRAME_FRACTION,
)


def test_the_saturated_pixel_metric_lists_the_saturation_limits() -> None:
    """The metric lists the blob size and clipped-frame share it uses."""
    spec = next(spec for spec in FRAME_METRICS if spec.name == FRAME_SATURATED_PIXEL_FRACTION)
    values = {limit.unit: limit.value for limit in spec.limits}
    assert values == {
        "pixels": float(SATURATED_BLOB_MINIMUM_PIXELS.default),
        "fraction": SATURATED_FRAME_FRACTION.default,
    }
    assert all(limit.derivation for limit in spec.limits)
