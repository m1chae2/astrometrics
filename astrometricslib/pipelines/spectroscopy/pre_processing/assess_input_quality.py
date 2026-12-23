"""Quality checkpoint 1: the calibrated spectrum, before anything is found.

The checkpoint holds the saturation of the zero-order image and the wavelength
zero-point numbers from `wavelength_zero_point`, which the run-level
wavelength-scale check reads. When the extractor computed a variance for every
sample (see `intensity_variance`), it also holds the signal-to-noise numbers
built from it. None of those has a limit, because no measurement says what
value is too low.
"""

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.quality.spectroscopy_quality import (
    StageQualityCheckpoint,
    StageQualityMetric,
    metric,
)
from astrometricslib.models.wavelength_scale import WavelengthZeroPointRecord
from astrometricslib.pipelines.shared.quality.saturation import DEFAULT_SATURATION_FLAG_THRESHOLD
from astrometricslib.pipelines.spectroscopy.pre_processing.intensity_variance import (
    LOW_SAMPLE_SIGNAL_TO_NOISE,
    SIGNAL_TO_NOISE_MAXIMUM_WAVELENGTH_ANGSTROM,
    SIGNAL_TO_NOISE_MINIMUM_WAVELENGTH_ANGSTROM,
    PixelNoiseModel,
    SpectrumNoiseSummary,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.wavelength_zero_point import zero_point_metrics


def noise_metrics(
    summary: SpectrumNoiseSummary, noise_model: PixelNoiseModel | None
) -> list[StageQualityMetric]:
    """Build the metrics that come from the per-sample variance.

    Parameters
    ----------
    summary : `SpectrumNoiseSummary`
        The signal-to-noise numbers of one spectrum.
    noise_model : `PixelNoiseModel` or `None`
        The camera noise the variance used. Its assumptions go in the notes.

    Returns
    -------
    metrics : `list` [`StageQualityMetric`]
        ``median_snr_per_resolution_element``, ``snr_at_classifying_lines``,
        ``fraction_samples_snr_below_5`` and ``snr_estimate_ratio``, all
        without a limit.
    """
    assumed = []
    if noise_model is not None and noise_model.gain_is_assumed:
        assumed.append("gain assumed to be 1 electron per ADU")
    if noise_model is not None and noise_model.read_noise_is_assumed:
        assumed.append("read noise assumed to be zero")
    if noise_model is not None and noise_model.profile_gap_reason and assumed:
        assumed.append(f"the camera profile gave no gain or read noise ({noise_model.profile_gap_reason})")
    if noise_model is not None and noise_model.frames_are_assumed:
        assumed.append("one frame assumed in the stack")
    assumption_note = f" Assumptions: {'; '.join(assumed)}." if assumed else ""
    low_edge = resolve(SIGNAL_TO_NOISE_MINIMUM_WAVELENGTH_ANGSTROM).value
    high_edge = resolve(SIGNAL_TO_NOISE_MAXIMUM_WAVELENGTH_ANGSTROM).value
    span = f"{low_edge:.0f}-{high_edge:.0f} A"
    return [
        metric(
            "median_snr_per_resolution_element",
            summary.median_snr_per_resolution_element,
            "per resolution element",
            note=(
                f"median over {span} of the brightness summed over one resolution element divided by the "
                "error of that sum, from the per-sample variance; reported only, no measured limit."
                + assumption_note
            ),
        ),
        metric(
            "snr_at_classifying_lines",
            summary.snr_at_classifying_lines,
            "per resolution element",
            note=(
                "median, over the classifying lines that can be measured, of the signal-to-noise per "
                "resolution element of the stretch around the line, on the scatter scale (the spectrum's "
                "own scatter between neighbouring elements), using the "
                "measured line spread; reported only, no measured limit. It does not use the extractor's "
                "per-sample errors, which read about five times higher (SPE-09)." + assumption_note
            ),
        ),
        metric(
            "fraction_samples_snr_below_5",
            summary.fraction_samples_snr_below_5,
            "fraction",
            note=(
                f"share of samples in {span} whose brightness is below "
                f"{resolve(LOW_SAMPLE_SIGNAL_TO_NOISE).value:g} times "
                "their own error; 5 is a convention, not a measured limit."
            ),
        ),
        metric(
            "snr_estimate_ratio",
            summary.snr_estimate_ratio,
            "ratio",
            note=(
                "variance-based signal-to-noise divided by the post-hoc estimate (signal_to_noise). The two "
                "estimate the same quantity, so a ratio far from 1 means one of them is wrong (a wrong gain "
                "or read noise, or scatter in the spectrum that the variance does not model); reported only."
            ),
        ),
    ]


def input_quality_checkpoint(
    zero_order_saturated_pixel_fraction: float | None,
    zero_point: WavelengthZeroPointRecord | None = None,
    *,
    noise_summary: SpectrumNoiseSummary | None = None,
    noise_model: PixelNoiseModel | None = None,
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
    noise_summary : `SpectrumNoiseSummary`, optional
        The signal-to-noise numbers built from the per-sample variance. When
        given, the checkpoint also carries them (see `noise_metrics`).
    noise_model : `PixelNoiseModel`, optional
        The camera noise behind `noise_summary`.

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
    if noise_summary is not None:
        metrics.extend(noise_metrics(noise_summary, noise_model))
    if zero_point is not None:
        metrics.extend(zero_point_metrics(zero_point))
    return StageQualityCheckpoint(stage="pre_processing", metrics=metrics)
