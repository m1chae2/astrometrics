"""Quality checkpoint 2: how the core processing of one spectrum went.

Processing finds named features, classifies the spectrum, measures its
colour, tests for emission lines and flags second-order risk. This module
judges those results on their own, before post-processing compares them with
the catalog. It never changes a result. It gathers the numbers into the common
`StageQualityCheckpoint` shape so processing can be measured like every other
stage.

The limits for the classification (`FIT_RMS_FLOOR`, `POOR_FIT_FACTOR` and
`AMBIGUOUS_RMS_GAP`) are defined once, in
`astrometricslib.models.stellar_source`. This module imports them and
defines none of its own. Metrics without a limit (feature counts,
second-order risk, emission lines) are reported for measurement only,
because no validated limit exists for them yet.

The reddening record sits beside the classification. The classifier works on
the observed spectrum for the reported type. `ebv_used` records Gaia's E(B-V)
beside it, and `dereddening_type_shift_steps` is how far the best reference
moves when that E(B-V) is removed from a copy of the spectrum. Both are
catalog-based (Gaia's value, not a fit) and are for comparison only. Neither
has a limit.
The spectrum's own E(B-V) is not reported: fitting it with the type failed
the check across all stars on 2026-12-16.

The metrics built from propagated errors are also reported only: the median
relative error of the equivalent widths, the equivalent widths of H-beta and
H-alpha, and the reduced chi-square of the best reference. No measurement
says what value of any of them is too poor, so none has a limit. They are
`None`-valued for a spectrum whose samples carry no errors.
"""

from collections.abc import Mapping, Sequence

import numpy as np

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.quality.spectroscopy_quality import (
    StageQualityCheckpoint,
    StageQualityMetric,
    metric,
)
from astrometricslib.models.spectral_cross_checks import ReddeningRecord
from astrometricslib.models.stellar_source import (
    AMBIGUOUS_RMS_GAP,
    poor_fit_limit,
)
from astrometricslib.pipelines.spectroscopy.processing.emission_line_detector import (
    VERDICT_DETECTED as EMISSION_LINE_DETECTED,
)
from astrometricslib.pipelines.spectroscopy.processing.second_order_risk import is_second_order_risky
from astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector import (
    FLAG_CONTINUUM_NOT_MEASURABLE,
    FLAG_TOO_FEW_CONTROLS,
    VERDICT_DETECTED,
    VERDICT_NOT_MEASURABLE,
    VERDICT_POSSIBLE,
    count_shared_dips_once,
)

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


def _inconclusive_feature_metric(features: Sequence[Mapping[str, object]]) -> StageQualityMetric:
    """Count the named features the detector could give no verdict.

    A named feature gets no verdict when too few control positions fit to
    measure the noise, or when the spectrum beside the line is too faint to
    measure a depth. Both are "cannot tell", not "absent", and both are
    expected on a thin spectrum, so the metric has no limit and fails nothing.

    Parameters
    ----------
    features : `Sequence` [`Mapping`]
        The results of `detect_named_features`.

    Returns
    -------
    metric : `StageQualityMetric`
        ``inconclusive_feature_count``, with the split by reason in its note.
        `None`-valued when `features` is empty.
    """
    if not features:
        return metric("inconclusive_feature_count", None, "features")
    # A feature with no verdict is not measurable and has no p-value; one that
    # was measured but is not trusted (noise limited) keeps its p-value.
    flags = [
        list(feature.get("flags") or [])  # type: ignore[call-overload]
        for feature in features
        if feature.get("verdict") == VERDICT_NOT_MEASURABLE and feature.get("p_value") is None
    ]
    too_few_controls = sum(FLAG_TOO_FEW_CONTROLS in entry for entry in flags)
    continuum_not_measurable = sum(FLAG_CONTINUUM_NOT_MEASURABLE in entry for entry in flags)
    return metric(
        "inconclusive_feature_count",
        float(too_few_controls + continuum_not_measurable),
        "features",
        note=(
            "report-only; named features with no verdict: "
            f"{too_few_controls} with too few control positions, "
            f"{continuum_not_measurable} with a continuum too faint to measure"
        ),
    )


def _feature_metrics(features: Sequence[Mapping[str, object]]) -> list[StageQualityMetric]:
    """Build the metrics that describe the absorption-feature tests.

    Parameters
    ----------
    features : `Sequence` [`Mapping`]
        The results of `detect_named_features`.

    Returns
    -------
    metrics : `list` [`StageQualityMetric`]
        The significant-feature count, the best p-value and the number of
        named features with no verdict (inconclusive). The first two are
        `None`-valued when no feature was tested (for example for an
        extended target); the third is `None`-valued when no named feature
        was looked at.
    """
    inconclusive_metric = _inconclusive_feature_metric(features)
    tested = [feature for feature in features if _optional_float(feature.get("p_value")) is not None]
    if not tested:
        return [
            metric("significant_feature_count", None, "features"),
            metric("best_feature_p_value", None, "probability"),
            inconclusive_metric,
        ]
    # Two names sharing one dip both keep their verdicts; count it once. The
    # titanium oxide band has no p-value and still counts.
    significant = count_shared_dips_once([
        feature for feature in features if feature.get("verdict") in (VERDICT_DETECTED, VERDICT_POSSIBLE)
    ])
    p_values = [value for feature in tested if (value := _optional_float(feature.get("p_value"))) is not None]
    return [
        metric(
            "significant_feature_count",
            float(len(significant)),
            "features",
            note="features whose verdict is detected or possible (a dip shared by two names counts once)",
        ),
        metric(
            "best_feature_p_value",
            min(p_values),
            "probability",
            note="chance that noise like this spectrum's gives a feature this strong; lower is stronger",
        ),
        inconclusive_metric,
    ]


# Why the spectrum's own reddening is not reported, added to the note of
# ``ebv_used``.
_OWN_REDDENING_NOTE = (
    "the spectrum's own E(B-V) is not reported: fitted with the type, it failed the check across all "
    "stars on 2026-12-16 (no correlation with Gaia's values, r = -0.01, and 0.48 mag high)"
)


def _reddening_metrics(reddening: ReddeningRecord | None) -> list[StageQualityMetric]:
    """Build the metrics for the reddening record.

    Parameters
    ----------
    reddening : `ReddeningRecord`, optional
        Gaia's E(B-V), recorded beside the measured type (not removed from the
        spectrum), or `None` when Gaia gave none.

    Returns
    -------
    metrics : `list` [`StageQualityMetric`]
        ``ebv_used`` and ``dereddening_type_shift_steps``. A metric is
        `None`-valued when its input is missing.
    """
    shift = (
        None if reddening is None or reddening.type_shift_steps is None else abs(reddening.type_shift_steps)
    )
    return [
        metric(
            "ebv_used",
            None if reddening is None else reddening.ebv,
            "magnitude",
            note=(
                "report-only; catalog-based (Gaia's value); the reported type reads the observed spectrum; "
                f"source: {reddening.ebv_source}; {_OWN_REDDENING_NOTE}"
                if reddening is not None
                else "report-only; no catalog E(B-V) was available, so no dereddened type was found; "
                + _OWN_REDDENING_NOTE
            ),
        ),
        metric(
            "dereddening_type_shift_steps",
            shift,
            "subtype steps",
            note=(
                "report-only; catalog-based: the steps between the best reference type before and after "
                "removing Gaia's E(B-V) from a copy of the spectrum, ten steps to a letter class; "
                "empty when Gaia gave no E(B-V) or either spectrum could not be classified"
            ),
        ),
    ]


# The feature names whose equivalent widths get their own metric, matched
# against the detector's feature names (``"Hydrogen Balmer series (H-beta)"``).
_HBETA_FEATURE = "H-beta"
_HALPHA_FEATURE = "H-alpha"


def _find_feature(features: Sequence[Mapping[str, object]], short_name: str) -> Mapping[str, object] | None:
    """Find a named feature by the short name in its label.

    Parameters
    ----------
    features : `Sequence` [`Mapping`]
        The results of `detect_named_features`.
    short_name : `str`
        A fragment of the feature's name, such as ``"H-beta"``.

    Returns
    -------
    feature : `Mapping` or `None`
        The first feature whose name contains `short_name`, or `None`.
    """
    return next((feature for feature in features if short_name in str(feature.get("feature", ""))), None)


def _equivalent_width_metrics(features: Sequence[Mapping[str, object]]) -> list[StageQualityMetric]:
    """Build the metrics that describe the equivalent widths.

    Parameters
    ----------
    features : `Sequence` [`Mapping`]
        The results of `detect_named_features`, each with its equivalent
        width and error when the spectrum carried sample errors.

    Returns
    -------
    metrics : `list` [`StageQualityMetric`]
        The median relative error over the features with a detected or
        possible verdict, then the H-beta and H-alpha equivalent widths in
        Angstroms. A value is `None` when no feature has a width.
    """
    relative_errors = []
    reported = count_shared_dips_once([
        feature for feature in features if feature.get("verdict") in (VERDICT_DETECTED, VERDICT_POSSIBLE)
    ])
    for feature in reported:
        width = _optional_float(feature.get("equivalent_width_angstrom"))
        error = _optional_float(feature.get("equivalent_width_error_angstrom"))
        if (
            feature.get("verdict") in (VERDICT_DETECTED, VERDICT_POSSIBLE)
            and width is not None
            and error is not None
            and abs(width) > 0.0
        ):
            relative_errors.append(error / abs(width))
    metrics = [
        metric(
            "median_equivalent_width_relative_error",
            float(np.median(relative_errors)) if relative_errors else None,
            "fraction",
            note=(
                "median of error / |equivalent width| over features with a detected or possible verdict; "
                "reported only, no measured limit"
            ),
        )
    ]
    for short_name, name in ((_HBETA_FEATURE, "hbeta"), (_HALPHA_FEATURE, "halpha")):
        feature = _find_feature(features, short_name)
        width = _optional_float(feature.get("equivalent_width_angstrom")) if feature else None
        error = _optional_float(feature.get("equivalent_width_error_angstrom")) if feature else None
        if feature is None or width is None:
            note = f"{short_name} equivalent width not measured (not covered, or no sample errors)"
        else:
            kind = str(feature.get("kind", ""))
            note = (
                f"{short_name} equivalent width {width:.1f} +/- "
                f"{error if error is not None else float('nan'):.1f} A, verdict {feature.get('verdict')}, "
                f"{kind}; positive means a dip below the continuum; reported only"
            )
        metrics.append(metric(f"{name}_equivalent_width_angstrom", width, "angstrom", note=note))
    return metrics


def assess_processing_quality(
    *,
    classification: Mapping[str, object],
    features: Sequence[Mapping[str, object]],
    synthetic_b_minus_v: float | None,
    emission_lines: Sequence[Mapping[str, object]],
    is_emission_line_source: bool,
    second_order_blue_to_red_ratio: Sequence[float] | np.ndarray | None,
    reddening: ReddeningRecord | None = None,
) -> StageQualityCheckpoint:
    """Build quality checkpoint 2 for one spectrum's processing result.

    Parameters
    ----------
    classification : `Mapping`
        The result of `classify_spectral_type` (or an "Unknown" result).
        Its ``classification_rms``, ``rms_gap_to_second_best`` and
        ``rms_gap_to_next_class`` entries are read.
    features : `Sequence` [`Mapping`]
        The results of `detect_named_features`.
    synthetic_b_minus_v : `float`, optional
        The spectrum's own B-V colour, or `None` when it could not be measured.
    emission_lines : `Sequence` [`Mapping`]
        The results of `detect_emission_lines`.
    is_emission_line_source : `bool`
        Whether at least two emission lines were detected.
    second_order_blue_to_red_ratio : `Sequence` [`float`], optional
        The per-sample ratio from `compute_second_order_blue_to_red_ratio`.
    reddening : `ReddeningRecord`, optional
        Gaia's E(B-V), recorded beside the measured type for comparison
        only. Leave out when Gaia gave none.

    Returns
    -------
    checkpoint : `StageQualityCheckpoint`
        The ``processing`` checkpoint. For an unclassified spectrum the
        classification and colour metrics are `None`-valued and the
        checkpoint carries the ``unclassified`` flag.
    """
    is_classified = str(classification.get("spectral_type", "")) not in _UNCLASSIFIED_TYPES
    rms = _optional_float(classification.get("classification_rms")) if is_classified else None
    gap_second = _optional_float(classification.get("rms_gap_to_second_best")) if is_classified else None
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
            "rms_gap_to_second_best",
            gap_second,
            "relative RMS",
            note=(
                "reported only; below AMBIGUOUS_RMS_GAP the subtype is uncertain, which is common at "
                "this resolution, so only the class-level gap carries a limit"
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
        metric("synthetic_b_minus_v", synthetic_b_minus_v, "magnitude"),
        *_feature_metrics(features),
        *_equivalent_width_metrics(features),
        metric(
            "best_template_reduced_chi_square",
            _optional_float(classification.get("reduced_chi_square")) if is_classified else None,
            "reduced chi-square",
            note=(
                "chi-square per degree of freedom of the best reference by RMS, with the propagated sample "
                "errors; near 1 means the reference fits within the noise, far above 1 means the mismatch "
                "(reference and response errors) exceeds the noise; reported only, it decides nothing"
            ),
        ),
    ]

    risky_fraction: float | None = None
    max_ratio: float | None = None
    if second_order_blue_to_red_ratio is not None and len(second_order_blue_to_red_ratio) > 0:
        ratio = np.asarray(second_order_blue_to_red_ratio, dtype=float)
        risky_fraction = float(np.mean(is_second_order_risky(ratio)))
        max_ratio = float(np.max(ratio))
    metrics.append(
        metric(
            "second_order_risky_fraction",
            risky_fraction,
            "fraction",
            note="share of samples where second-order light could add a tenth of the signal",
        )
    )
    metrics.append(
        metric(
            "second_order_max_blue_to_red_ratio",
            max_ratio,
            "ratio",
            note="largest ratio of brightness at half the wavelength to brightness at the wavelength",
        )
    )

    detected_lines = sum(1 for line in emission_lines if line.get("verdict") == EMISSION_LINE_DETECTED)
    metrics.append(
        metric(
            "emission_lines_detected",
            float(detected_lines),
            "lines",
            note="named emission lines or blends with a detected verdict",
        )
    )
    metrics.extend(_reddening_metrics(reddening))

    flags = []
    if not is_classified:
        flags.append("unclassified")
    if is_emission_line_source:
        flags.append("emission_line_source")
    if risky_fraction:
        flags.append("second_order_risk")
    # An emission line the trail's own width disagrees with is probably
    # another object's light in the box: a warning on the star, since the line
    # is still listed.
    if any(
        feature.get("kind") == "emission"
        and feature.get("verdict") in ("detected", "possible")
        and "trail_width_jump" in (feature.get("flags") or [])
        for feature in features
    ):
        flags.append("emission_trail_width_jump")
    # An emission bump held back because the box light is mostly a neighbor's
    # keeps its row (inconclusive, with the reason), and the star carries a
    # warning so the reason is not lost.
    if any(
        feature.get("kind") == "emission" and "emission_on_neighbor_light" in (feature.get("flags") or [])
        for feature in features
    ):
        flags.append("emission_on_neighbor_light")
    return StageQualityCheckpoint(stage=STAGE, metrics=metrics, flags=flags)
