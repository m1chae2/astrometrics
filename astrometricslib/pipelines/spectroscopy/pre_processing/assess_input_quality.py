"""Quality checkpoint 1: the calibrated spectrum, before anything is found.

The checkpoint holds the saturation of the zero-order image and the wavelength
zero-point numbers from `wavelength_zero_point`, which the run-level
wavelength-scale check reads. The spectrum's signal-to-noise is not here: there
is one, measured with the analysis (`processing.spectrum_signal`).
"""

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.quality.spectroscopy_quality import (
    StageQualityCheckpoint,
    metric,
)
from astrometricslib.models.wavelength_scale import WavelengthZeroPointRecord
from astrometricslib.pipelines.shared.quality.saturation import DEFAULT_SATURATION_FLAG_THRESHOLD
from astrometricslib.pipelines.spectroscopy.pre_processing.wavelength_zero_point import zero_point_metrics


def input_quality_checkpoint(
    zero_order_saturated_pixel_fraction: float | None,
    zero_point: WavelengthZeroPointRecord | None = None,
) -> StageQualityCheckpoint:
    """Build quality checkpoint 1 for one calibrated spectrum.

    Parameters
    ----------
    zero_order_saturated_pixel_fraction : `float`, optional
        The fraction (0 to 1) of pixels at the zero-order position that were
        saturated. `None` when it was not measured.
    zero_point : `WavelengthZeroPointRecord`, optional
        The spectrum's wavelength zero-point measurement. When given, its
        metrics are added (see `zero_point_metrics`).

    Returns
    -------
    checkpoint : `StageQualityCheckpoint`
        The ``pre_processing`` checkpoint.
    """
    metrics = [
        metric(
            "zero_order_saturated_fraction",
            zero_order_saturated_pixel_fraction,
            "fraction",
            limit=resolve(DEFAULT_SATURATION_FLAG_THRESHOLD).value,
            higher_is_better=False,
            note="limit is the run's zero-order saturation flag level; a guess, not validated",
            limit_is_a_pass=False,
        )
    ]
    if zero_point is not None:
        metrics.extend(zero_point_metrics(zero_point))
    return StageQualityCheckpoint(stage="pre_processing", metrics=metrics)
