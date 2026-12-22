"""Quality checkpoint 2: how the core processing of one spectrum went.

Processing classifies the spectrum and measures its color. This module judges
those results on their own, before post-processing compares them with the
catalog. It never changes a result. The run-level ``processing_quality`` check
counts the spectra for which one of these numbers failed its limit.

The limits for the classification (`FIT_RMS_FLOOR`, `POOR_FIT_FACTOR` and
`AMBIGUOUS_RMS_GAP`) are defined once, in
`astrometricslib.models.stellar_source`. This module imports them and
defines none of its own.
"""

from collections.abc import Mapping

import numpy as np

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.quality.spectroscopy_quality import StageQualityCheckpoint, metric
from astrometricslib.models.stellar_source import AMBIGUOUS_RMS_GAP, poor_fit_limit

STAGE = "processing"

# The spectral types that mean no classification was made.
_UNCLASSIFIED_TYPES = ("", "Unknown")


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


def assess_processing_quality(
    *,
    classification: Mapping[str, object],
    synthetic_b_minus_v: float | None,
) -> StageQualityCheckpoint:
    """Build quality checkpoint 2 for one spectrum's processing result.

    Parameters
    ----------
    classification : `Mapping`
        The result of `classify_spectral_type` (or an "Unknown" result).
        Its ``classification_rms`` and ``rms_gap_to_next_class`` entries are
        read.
    synthetic_b_minus_v : `float`, optional
        The spectrum's own B-V colour, or `None` when it could not be measured.

    Returns
    -------
    checkpoint : `StageQualityCheckpoint`
        The ``processing`` checkpoint. For an unclassified spectrum every
        metric is `None`-valued.
    """
    is_classified = str(classification.get("spectral_type", "")) not in _UNCLASSIFIED_TYPES
    rms = _optional_float(classification.get("classification_rms")) if is_classified else None
    gap_class = _optional_float(classification.get("rms_gap_to_next_class")) if is_classified else None

    metrics = [
        metric(
            "classification_rms",
            rms,
            "relative RMS",
            limit=poor_fit_limit(_optional_float(classification.get("noise_rms"))) if is_classified else None,
            higher_is_better=False,
            note=(
                "limit is POOR_FIT_FACTOR times the expected RMS (FIT_RMS_FLOOR and the spectrum's noise "
                "added in quadrature); it is None when the spectrum has no flux errors; lower means the "
                "best reference fits more closely"
            ),
        ),
        metric(
            "rms_gap_to_next_class",
            gap_class,
            "relative RMS",
            limit=resolve(AMBIGUOUS_RMS_GAP).value,
            note="limit is AMBIGUOUS_RMS_GAP; a smaller gap means the class letter is uncertain",
        ),
        metric(
            "synthetic_colour_measured",
            (1.0 if synthetic_b_minus_v is not None else 0.0) if is_classified else None,
            "flag",
            limit=1.0,
            note="1 when a B-V colour could be measured from the spectrum",
        ),
    ]
    return StageQualityCheckpoint(stage=STAGE, metrics=metrics)
