"""Quality checkpoint 3: how clearly the best reference beats the runner-up.

The gap between the two best references is a relative RMS (root-mean-square
difference as a fraction of the spectrum's average brightness), not a
probability. The runner-up is usually a neighboring subtype of the same class,
so a small gap means that the subtype is uncertain. The limit
(`AMBIGUOUS_RMS_GAP`) is defined in `astrometricslib.models.stellar_source`.
"""

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.quality.spectroscopy_quality import StageQualityCheckpoint, metric
from astrometricslib.models.stellar_source import AMBIGUOUS_RMS_GAP


def _optional_float(value: object) -> float | None:
    """Give a stored number as a `float`, or `None` when it is not a number.

    Parameters
    ----------
    value : `object`
        A number, or anything else (usually `None`).

    Returns
    -------
    number : `float` or `None`
        The value as a `float`, or `None` if it is not an int or float.
    """
    return float(value) if isinstance(value, int | float) else None


def output_quality_checkpoint(
    classification: dict[str, object], *, own_spectral_type: str
) -> StageQualityCheckpoint:
    """Build quality checkpoint 3 from the classifier's numbers.

    Parameters
    ----------
    classification : `dict`
        The result of `classify_spectral_type` (or an "Unknown" result).
    own_spectral_type : `str`
        The type the pipeline measured, or ``"Unknown"`` / an empty string
        when none was.

    Returns
    -------
    checkpoint : `StageQualityCheckpoint`
        The ``post_processing`` checkpoint. The gap is `None` for an
        unclassified spectrum.
    """
    is_classified = own_spectral_type not in ("", "Unknown")
    metrics = [
        metric(
            "rms_gap_to_second_best",
            _optional_float(classification.get("rms_gap_to_second_best")) if is_classified else None,
            "relative RMS",
            limit=resolve(AMBIGUOUS_RMS_GAP).value,
            note="limit is AMBIGUOUS_RMS_GAP; a smaller gap means the subtype is uncertain",
        ),
    ]
    return StageQualityCheckpoint(stage="post_processing", metrics=metrics)
