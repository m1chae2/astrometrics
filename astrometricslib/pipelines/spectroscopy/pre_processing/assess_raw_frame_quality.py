"""Quality checkpoint 0: the raw frame, as seen for one star.

The checkpoint holds two numbers the extraction already measured: how much of
the zero-order image (the star's undispersed image) was saturated, and how
often the sky beside the trail was contaminated. It re-measures neither.
"""

from collections.abc import Mapping

import numpy as np

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.quality.spectroscopy_quality import (
    StageQualityCheckpoint,
    metric,
)
from astrometricslib.pipelines.shared.quality.saturation import DEFAULT_SATURATION_FLAG_THRESHOLD

STAGE = "raw_frame"


def _optional_float(value: object) -> float | None:
    """Read a number from a loosely typed value.

    Parameters
    ----------
    value : `object`
        A number, or `None`, or anything else.

    Returns
    -------
    number : `float` or `None`
        The value as a `float` if it is a number, otherwise `None`.
    """
    return float(value) if isinstance(value, int | float | np.integer | np.floating) else None


def assess_raw_frame_quality(
    *,
    zero_order_saturated_pixel_fraction: float | None,
    extraction_diagnostics: Mapping[str, object] | None,
) -> StageQualityCheckpoint:
    """Build quality checkpoint 0 for one extracted spectrum.

    Parameters
    ----------
    zero_order_saturated_pixel_fraction : `float`, optional
        The fraction (0 to 1) of pixels at the zero-order position that were
        saturated. `None` when it was not measured.
    extraction_diagnostics : `Mapping`, optional
        The extractor's summary (``ExtractionDiagnostics.as_dict``), with
        ``contaminated_sky_fraction`` and ``dominant_sky_mode``.

    Returns
    -------
    checkpoint : `StageQualityCheckpoint`
        The ``raw_frame`` checkpoint. The ``zero_order_saturated`` flag is set
        when the saturated fraction reached its limit.
    """
    diagnostics = extraction_diagnostics or {}
    sky_mode = diagnostics.get("dominant_sky_mode")
    saturation = metric(
        "zero_order_saturated_fraction",
        zero_order_saturated_pixel_fraction,
        "fraction",
        limit=resolve(DEFAULT_SATURATION_FLAG_THRESHOLD).value,
        higher_is_better=False,
        note="limit is the run's zero-order saturation flag level; a guess, not validated",
        limit_is_a_pass=False,
    )
    metrics = [
        saturation,
        metric(
            "contaminated_sky_fraction",
            _optional_float(diagnostics.get("contaminated_sky_fraction")),
            "fraction",
            note=f"dominant sky mode: {sky_mode}" if sky_mode else "",
        ),
    ]
    flags = ["zero_order_saturated"] if saturation.passed is False else []
    return StageQualityCheckpoint(stage=STAGE, metrics=metrics, flags=flags)
