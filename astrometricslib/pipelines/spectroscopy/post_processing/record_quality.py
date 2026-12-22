"""Builds the gate record for one spectroscopy run.

A spectroscopy run extracts a spectrum for each star it can, then classifies
it, looks for absorption features and compares the result with the catalog.
Whether the run can be trusted depends on a few checks: did any star produce
a spectrum, was the bright zero-order image saturated, are the spectral types
well supported, do they agree with the catalog, were the feature p-values
calibrated against each spectrum's own noise, and was the instrument's
resolution measured rather than assumed.

The eighth check, ``wavelength_scale``, reads how much the spectra's
wavelength zero points scatter (see `wavelength_scale`). A ninth,
``gaia_xp_agreement``, compares the spectra with Gaia XP (see
`compare_to_gaia_xp`); the caller adds it.

Each check is returned as a `GateResult`. A check that could not look (no
zero-order measurement, no catalog type to compare with) is ``not_checked``;
it is not a pass. The failed gates' sentences are the run's warnings.

The run is summarised first as a few plain counts (`spectrum_facts`), and the
gates are built from those numbers.

The module also rolls up the four per-spectrum quality checkpoints
(`StageQualityCheckpoint`) into one `StageQualityRollup` per stage for the run
summary. Each spectrum's checkpoints are kept as plain dictionaries
(`stage_quality_rows`), and `summarize_stage_quality` reads them back.

The same module turns the run's notices and gates into stored check rows
(`spectroscopy_run_measurements`) and stores them
(`record_spectroscopy_quality`).
"""

import statistics
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.quality.gate_result import GateResult, failed_gate, passed_gate, unchecked_gate
from astrometricslib.models.quality.limit import LimitTier
from astrometricslib.models.quality.measurement import QualityMeasurement, QualitySubject
from astrometricslib.models.quality.quality_summary import SpectroscopyPipelineQualityMetrics
from astrometricslib.models.quality.spectroscopy_quality import (
    STAGE_ORDER,
    StageQualityCheckpoint,
    StageQualityRollup,
)
from astrometricslib.models.stellar_source import (
    AMBIGUOUS_RMS_GAP,
    DIFFERS_FROM_CATALOG_LETTER_STEPS,
    FIT_RMS_FLOOR,
    POOR_FIT_FACTOR,
    is_rms_gap_ambiguous,
    types_differ_on_ladder,
)
from astrometricslib.models.tuned_parameter import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.models.wavelength_scale import WavelengthScaleSummary
from astrometricslib.pipelines.shared.quality.notices import notice_measurement
from astrometricslib.pipelines.shared.quality.pipeline_measurements import (
    GateLimitSource,
    PipelineRunContext,
    build_and_record_measurements,
    gate_measurement,
)
from astrometricslib.pipelines.shared.quality.saturation import (
    DEFAULT_SATURATION_FLAG_THRESHOLD,
    is_saturation_significant,
)
from astrometricslib.pipelines.spectroscopy.metrics import (
    SPECTROSCOPY_CHECKS,
    SPECTROSCOPY_GATE_CATALOG_AGREEMENT,
    SPECTROSCOPY_GATE_FEATURE_SIGNIFICANCE,
    SPECTROSCOPY_GATE_GAIA_XP_AGREEMENT,
    SPECTROSCOPY_GATE_PROCESSING_QUALITY,
    SPECTROSCOPY_GATE_RESOLUTION_MEASURED,
    SPECTROSCOPY_GATE_SPECTRA_EXTRACTED,
    SPECTROSCOPY_GATE_SPECTRAL_CLASSIFICATION,
    SPECTROSCOPY_GATE_WAVELENGTH_SCALE,
    SPECTROSCOPY_GATE_ZERO_ORDER_SATURATION,
    below_feature_limit_notice_spec,
    equipment_drift_notice_spec,
    equipment_rejected_notice_spec,
    gaia_xp_download_failed_notice_spec,
    reddening_lookup_failed_notice_spec,
)
from astrometricslib.pipelines.spectroscopy.post_processing.compare_to_gaia_xp import GAIA_XP_GATE_NAME
from astrometricslib.pipelines.spectroscopy.post_processing.wavelength_scale import (
    WAVELENGTH_SCALE_GATE_NAME,
    wavelength_scale_gate,
)
from astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector import (
    VERDICT_INCONCLUSIVE,
    VERDICT_NOT_MEASURABLE,
)
from astrometricslib.pipelines.spectroscopy.processing.spectrum_signal import (
    MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE,
)

SPECTRA_GATE_NAME = "spectra_extracted"
ZERO_ORDER_GATE_NAME = "zero_order_saturation"
CLASSIFICATION_GATE_NAME = "spectral_classification"
CATALOG_GATE_NAME = "catalog_agreement"
FEATURE_GATE_NAME = "feature_significance"
RESOLUTION_GATE_NAME = "resolution_measured"
PROCESSING_QUALITY_GATE_NAME = "processing_quality"

# The largest share of classified spectra allowed to fail a processing-
# checkpoint metric before the `processing_quality` gate fails. A designed
# value, not a measured one: half the classified spectra failing means the
# processing stage is not working for most of the run. It has not been checked
# against real runs.
PROCESSING_QUALITY_MAXIMUM_FAILED_FRACTION = TunedParameter(
    name="spectroscopy.processing_quality_maximum_failed_fraction",
    default=0.5,
    unit="fraction",
    description=(
        "The largest share of classified spectra allowed to "
        "fail a processing checkpoint before the gate fails."
    ),
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="SPE-D13",
)

# The counts `spectrum_facts` returns, so a caller can start from all zeros.
FACT_NAMES = (
    "spectra",
    "classified",
    "subtype_ambiguous",
    "catalog_compared",
    "catalog_disagree",
    "feature_stars_tested",
    "feature_stars_inconclusive",
    "resolution_measured",
    "processing_checked",
    "processing_failed",
)

# A spectral type that was never guessed.
_UNCLASSIFIED_TYPES = ("", "Unknown")


def spectrum_facts(records: Iterable[Any]) -> dict[str, int]:
    """Count what the run's spectra offer to each check.

    Parameters
    ----------
    records : `Iterable` [`SpectrumRunRecord`]
        The run's finished spectra (see `post_processing.spectrum_record`).

    Returns
    -------
    facts : `dict` [`str`, `int`]
        One count for each name in `FACT_NAMES`.
    """
    facts = dict.fromkeys(FACT_NAMES, 0)
    for spectroscopy in records:
        facts["spectra"] += 1
        spectral_type = spectroscopy.self_determined_spectral_type
        if spectral_type and spectral_type not in _UNCLASSIFIED_TYPES:
            facts["classified"] += 1
            if is_rms_gap_ambiguous(spectroscopy.rms_gap_to_second_best):
                facts["subtype_ambiguous"] += 1
        # The two types are compared on the O-to-M ladder; `None` means one
        # of them is missing, so there was nothing to compare.
        differs_from_catalog = types_differ_on_ladder(spectral_type, spectroscopy.catalog_spectral_type)
        if differs_from_catalog is not None:
            facts["catalog_compared"] += 1
            if differs_from_catalog:
                facts["catalog_disagree"] += 1
        features = spectroscopy.probable_spectral_features or []
        # A named feature with no verdict is `not_measurable` and carries no
        # p-value. A row stored before that verdict existed marked such a
        # feature "inconclusive" with a `reason`, and still counts.
        has_no_verdict = any(
            (feature.get("verdict") == VERDICT_NOT_MEASURABLE and feature.get("p_value") is None)
            or (feature.get("verdict") == VERDICT_INCONCLUSIVE and feature.get("reason"))
            for feature in features
        )
        if has_no_verdict or any(feature.get("p_value_method") for feature in features):
            facts["feature_stars_tested"] += 1
            if has_no_verdict:
                facts["feature_stars_inconclusive"] += 1
        if spectroscopy.resolution_element_angstrom is not None:
            facts["resolution_measured"] += 1
        if spectral_type and spectral_type not in _UNCLASSIFIED_TYPES:
            processing = next(
                (
                    checkpoint
                    for checkpoint in getattr(spectroscopy, "stage_quality", None) or []
                    if checkpoint.stage == "processing"
                ),
                None,
            )
            if processing is not None:
                facts["processing_checked"] += 1
                if processing.has_failed_metric:
                    facts["processing_failed"] += 1
    return facts


def stage_quality_rows(records: Iterable[Any]) -> list[list[dict[str, Any]]]:
    """Collect each spectrum's quality checkpoints as plain dictionaries.

    Parameters
    ----------
    records : `Iterable` [`SpectrumRunRecord`]
        The run's finished spectra.

    Returns
    -------
    rows : `list` [`list` [`dict`]]
        One list per spectrum that has checkpoints, each holding that
        spectrum's checkpoints in stage order.
    """
    rows = []
    for record in records:
        if record.stage_quality:
            rows.append([checkpoint.model_dump() for checkpoint in record.stage_quality])
    return rows


def stage_quality_labels(records: Iterable[Any]) -> list[str]:
    """Name each spectrum that `stage_quality_rows` gives a row to.

    Parameters
    ----------
    records : `Iterable` [`SpectrumRunRecord`]
        The same records passed to `stage_quality_rows`.

    Returns
    -------
    labels : `list` [`str`]
        One name per row, in the same order: the star's name, or its id when
        it has no name.
    """
    labels = []
    for record in records:
        if record.stage_quality:
            labels.append(str(record.name or record.star_id or "unnamed star"))
    return labels


def summarize_stage_quality(
    rows: Iterable[Iterable[StageQualityCheckpoint | Mapping[str, Any]]],
) -> list[StageQualityRollup]:
    """Roll the per-spectrum checkpoints up into one record per stage.

    Parameters
    ----------
    rows : `Iterable` [`Iterable`]
        One entry per spectrum, each holding that spectrum's checkpoints,
        either as `StageQualityCheckpoint` objects or as the dictionaries
        from `stage_quality_rows`.

    Returns
    -------
    rollups : `list` [`StageQualityRollup`]
        One record for each stage that at least one spectrum has, in stage
        order. Each holds the number of spectra, how many have a failed
        metric, and the median of every metric that at least one spectrum
        measured. A spectrum counts once per stage, even if it fails several
        metrics there. Empty when no spectrum has a checkpoint.
    """
    spectra_by_stage: dict[str, list[StageQualityCheckpoint]] = {stage: [] for stage in STAGE_ORDER}
    for row in rows:
        for entry in row:
            checkpoint = (
                entry
                if isinstance(entry, StageQualityCheckpoint)
                else StageQualityCheckpoint.model_validate(entry)
            )
            spectra_by_stage[checkpoint.stage].append(checkpoint)
    rollups = []
    for stage in STAGE_ORDER:
        checkpoints = spectra_by_stage[stage]
        if not checkpoints:
            continue
        values_by_metric: dict[str, list[float]] = {}
        for checkpoint in checkpoints:
            for entry in checkpoint.metrics:
                if entry.value is not None:
                    values_by_metric.setdefault(entry.name, []).append(entry.value)
        rollups.append(
            StageQualityRollup(
                stage=stage,
                spectrum_count=len(checkpoints),
                failed_spectrum_count=sum(1 for checkpoint in checkpoints if checkpoint.has_failed_metric),
                metric_medians={
                    name: float(statistics.median(values)) for name, values in values_by_metric.items()
                },
            )
        )
    return rollups


def spectroscopy_run_gates(
    facts: Mapping[str, int],
    zero_order_fractions: Sequence[float],
    classification_concerns: Sequence[Mapping[str, Any]],
    wavelength_scale: WavelengthScaleSummary | None = None,
) -> list[GateResult]:
    """Build the gates for one spectroscopy run.

    Parameters
    ----------
    facts : `Mapping` [`str`, `int`]
        The run's counts (see `spectrum_facts`).
    zero_order_fractions : `Sequence` [`float`]
        The saturated share of each processed star's zero-order image.
    classification_concerns : `Sequence` [`Mapping`]
        The stars whose spectral type is a poor match or ambiguous at the
        class level (the best reference of another spectral class is nearly
        as close). A star ambiguous only between neighbouring subtypes is
        not a concern; it is counted in ``facts["subtype_ambiguous"]`` and
        reported in the gate's detail.
    wavelength_scale : `WavelengthScaleSummary`, optional
        The run's wavelength-scale scatter (see `summarize_wavelength_scale`).
        Without it the ``wavelength_scale`` gate reads ``not_checked``.

    Returns
    -------
    gates : `list` [`GateResult`]
        Eight gates, in a fixed order.
    """
    gates: list[GateResult] = []
    spectra = facts.get("spectra", 0)

    if spectra == 0:
        gates.append(failed_gate(SPECTRA_GATE_NAME, "no star produced a spectrum", 0.0, 1.0))
    else:
        gates.append(passed_gate(SPECTRA_GATE_NAME, float(spectra), 1.0))

    saturation_source = (
        "share of the zero-order image at the camera's saturation level; a guess, not validated"
    )
    if not zero_order_fractions:
        gates.append(
            unchecked_gate(
                ZERO_ORDER_GATE_NAME, "no zero-order saturation was measured for any star", saturation_source
            )
        )
    else:
        worst = max(zero_order_fractions)
        if is_saturation_significant(worst):
            gates.append(
                failed_gate(
                    ZERO_ORDER_GATE_NAME,
                    "zero-order saturated in at least one processed star",
                    worst,
                    resolve(DEFAULT_SATURATION_FLAG_THRESHOLD).value,
                    saturation_source,
                )
            )
        else:
            gates.append(
                passed_gate(
                    ZERO_ORDER_GATE_NAME,
                    worst,
                    resolve(DEFAULT_SATURATION_FLAG_THRESHOLD).value,
                    saturation_source,
                )
            )

    classification_source = (
        f"best reference within {resolve(POOR_FIT_FACTOR).value} times the expected relative RMS of "
        f"the spectrum (its noise and a systematic floor of {resolve(FIT_RMS_FLOOR).value} added in "
        f"quadrature), and the best "
        f"reference of another spectral class at least {resolve(AMBIGUOUS_RMS_GAP).value} RMS further away "
        "(not a probability); neighbouring subtypes closer than that are reported, not failed"
    )
    classified = facts.get("classified", 0)
    subtype_note = (
        f"; {facts.get('subtype_ambiguous', 0)} of {classified} classifications ambiguous at subtype level"
        if classified
        else ""
    )
    if classification_concerns:
        # A concern proves the check ran, whatever the counts say.
        gates.append(
            failed_gate(
                CLASSIFICATION_GATE_NAME,
                f"spectral classification uncertain for {len(classification_concerns)} star(s)"
                + subtype_note,
                float(len(classification_concerns)),
                0.0,
                classification_source,
            )
        )
    elif facts.get("classified", 0) == 0:
        gates.append(
            unchecked_gate(
                CLASSIFICATION_GATE_NAME, "no star was given a spectral type", classification_source
            )
        )
    else:
        gates.append(
            passed_gate(
                CLASSIFICATION_GATE_NAME,
                0.0,
                0.0,
                classification_source,
                subtype_note.removeprefix("; "),
            )
        )

    catalog_source = (
        f"measured type within {resolve(DIFFERS_FROM_CATALOG_LETTER_STEPS).value:.0f} "
        "subtype steps of the catalog type, so the same class letter"
    )
    if facts.get("catalog_compared", 0) == 0:
        gates.append(
            unchecked_gate(
                CATALOG_GATE_NAME, "no star had a catalog spectral type to compare with", catalog_source
            )
        )
    elif facts.get("catalog_disagree", 0):
        gates.append(
            failed_gate(
                CATALOG_GATE_NAME,
                f"the measured spectral type disagrees with the catalog for {facts['catalog_disagree']} "
                f"of {facts['catalog_compared']} star(s)",
                float(facts["catalog_disagree"]),
                0.0,
                catalog_source,
            )
        )
    else:
        gates.append(passed_gate(CATALOG_GATE_NAME, 0.0, 0.0, catalog_source))

    feature_source = "verdicts judged against at least 20 control windows of the spectrum itself"
    if facts.get("feature_stars_tested", 0) == 0:
        gates.append(
            unchecked_gate(FEATURE_GATE_NAME, "no star had its absorption features tested", feature_source)
        )
    elif facts.get("feature_stars_inconclusive", 0):
        gates.append(
            failed_gate(
                FEATURE_GATE_NAME,
                f"{facts['feature_stars_inconclusive']} star(s) have named features with no verdict "
                "(too few control windows, or a spectrum too faint beside the line); "
                "this is expected on a thin spectrum",
                float(facts["feature_stars_inconclusive"]),
                0.0,
                feature_source,
            )
        )
    else:
        gates.append(passed_gate(FEATURE_GATE_NAME, 0.0, 0.0, feature_source))

    resolution_source = "line widths of the star's own spectrum, when enough lines are present"
    measured = facts.get("resolution_measured", 0)
    if spectra == 0 or measured == 0:
        gates.append(
            unchecked_gate(
                RESOLUTION_GATE_NAME,
                "the instrument resolution was assumed from its design for every spectrum",
                resolution_source,
            )
        )
    else:
        gates.append(
            passed_gate(
                RESOLUTION_GATE_NAME,
                float(measured),
                float(spectra),
                resolution_source,
                f"resolution measured for {measured} of {spectra} spectrum(s)",
            )
        )

    processing_source = (
        f"at most {resolve(PROCESSING_QUALITY_MAXIMUM_FAILED_FRACTION).value:.0%} "
        f"of classified spectra fail a "
        "processing-checkpoint metric (designed share, not validated)"
    )
    processing_checked = facts.get("processing_checked", 0)
    processing_failed = facts.get("processing_failed", 0)
    if processing_checked == 0:
        gates.append(
            unchecked_gate(
                PROCESSING_QUALITY_GATE_NAME,
                "no classified spectrum had a processing checkpoint to judge",
                processing_source,
            )
        )
    else:
        failed_fraction = processing_failed / processing_checked
        detail = f"{processing_failed} of {processing_checked} classified spectra failed a processing metric"
        if failed_fraction > resolve(PROCESSING_QUALITY_MAXIMUM_FAILED_FRACTION).value:
            gates.append(
                failed_gate(
                    PROCESSING_QUALITY_GATE_NAME,
                    detail,
                    failed_fraction,
                    resolve(PROCESSING_QUALITY_MAXIMUM_FAILED_FRACTION).value,
                    processing_source,
                )
            )
        else:
            gates.append(
                passed_gate(
                    PROCESSING_QUALITY_GATE_NAME,
                    failed_fraction,
                    resolve(PROCESSING_QUALITY_MAXIMUM_FAILED_FRACTION).value,
                    processing_source,
                    detail,
                )
            )
    gates.append(wavelength_scale_gate(wavelength_scale))
    return gates


# The metric that stands for each gate, and how its limit was obtained. Each
# gate this step records takes its limit from this table, so a limit is
# described in one place.
#
# A count that must be zero, or the one spectrum a run needs, follows from
# what the check is for, so those limits are geometry. The other four are
# designed values: the saturated share of the zero-order image (0.1 percent of
# pixels, which is a share chosen by guess; the saturation level itself comes
# from the camera profile), the share of failed spectra, the wavelength-scale
# RMS of one dispersion pixel and the Gaia XP limits
# (all design estimates). None has been measured as a limit.
GATE_LIMIT_SOURCES: dict[str, GateLimitSource] = {
    SPECTRA_GATE_NAME: GateLimitSource(SPECTROSCOPY_GATE_SPECTRA_EXTRACTED, LimitTier.GEOMETRY),
    ZERO_ORDER_GATE_NAME: GateLimitSource(
        SPECTROSCOPY_GATE_ZERO_ORDER_SATURATION, LimitTier.DESIGN_ESTIMATE, "SPE-D11"
    ),
    CLASSIFICATION_GATE_NAME: GateLimitSource(SPECTROSCOPY_GATE_SPECTRAL_CLASSIFICATION, LimitTier.GEOMETRY),
    CATALOG_GATE_NAME: GateLimitSource(SPECTROSCOPY_GATE_CATALOG_AGREEMENT, LimitTier.GEOMETRY),
    FEATURE_GATE_NAME: GateLimitSource(SPECTROSCOPY_GATE_FEATURE_SIGNIFICANCE, LimitTier.GEOMETRY),
    RESOLUTION_GATE_NAME: GateLimitSource(SPECTROSCOPY_GATE_RESOLUTION_MEASURED, LimitTier.GEOMETRY),
    PROCESSING_QUALITY_GATE_NAME: GateLimitSource(
        SPECTROSCOPY_GATE_PROCESSING_QUALITY, LimitTier.DESIGN_ESTIMATE, "SPE-D13"
    ),
    WAVELENGTH_SCALE_GATE_NAME: GateLimitSource(
        SPECTROSCOPY_GATE_WAVELENGTH_SCALE, LimitTier.DESIGN_ESTIMATE, "SPE-D12"
    ),
    GAIA_XP_GATE_NAME: GateLimitSource(
        SPECTROSCOPY_GATE_GAIA_XP_AGREEMENT, LimitTier.DESIGN_ESTIMATE, "SPE-28"
    ),
}

_SPEC_BY_NAME = {spec.name: spec for spec in SPECTROSCOPY_CHECKS}


def below_feature_limit_notice_measurement(
    star_count: int, context: PipelineRunContext, subject: QualitySubject
) -> QualityMeasurement:
    """Build the row that says some spectra were dropped for being too faint.

    Parameters
    ----------
    star_count : `int`
        How many extracted spectra were dropped for a signal-to-noise below the
        limit.
    context : `PipelineRunContext`
        The run's shared facts.
    subject : `QualitySubject`
        The run.

    Returns
    -------
    measurement : `QualityMeasurement`
        A failed notice whose value is the number of spectra. Those spectra
        were dropped before any analysis and are not stored; the stack's
        target star is never dropped.
    """
    return notice_measurement(
        below_feature_limit_notice_spec(),
        float(star_count),
        context,
        subject,
        f"{star_count} spectrum(s) were dropped because their signal-to-noise is below "
        f"{resolve(MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE).value:g} "
        "per resolution element, too low to find an absorption line; they were not analyzed, "
        "classified or stored",
        action_taken="dropped the spectra before analysis, classification and any catalog download",
    )


def gaia_xp_download_failed_notice_measurement(
    star_count: int, context: PipelineRunContext, subject: QualitySubject
) -> QualityMeasurement:
    """Build the row that says some Gaia XP downloads failed.

    Parameters
    ----------
    star_count : `int`
        How many stars could not be compared with Gaia because the download
        failed.
    context : `PipelineRunContext`
        The run's shared facts.
    subject : `QualitySubject`
        The run.

    Returns
    -------
    measurement : `QualityMeasurement`
        A failed notice whose value is the number of stars. Their spectra are
        unaffected; they only have no Gaia comparison.
    """
    return notice_measurement(
        gaia_xp_download_failed_notice_spec(),
        float(star_count),
        context,
        subject,
        f"{star_count} star(s) could not be compared with Gaia because the download of their Gaia XP "
        "spectrum failed; their spectra are otherwise unaffected",
        action_taken="left the stars without a Gaia comparison and went on",
    )


def reddening_lookup_failed_notice_measurement(
    star_count: int, context: PipelineRunContext, subject: QualitySubject
) -> QualityMeasurement:
    """Build the row that says some Gaia reddening lookups failed.

    Parameters
    ----------
    star_count : `int`
        How many stars had no catalog reddening because the lookup failed.
    context : `PipelineRunContext`
        The run's shared facts.
    subject : `QualitySubject`
        The run.

    Returns
    -------
    measurement : `QualityMeasurement`
        A failed notice whose value is the number of stars. They have no
        Gaia reddening to compare with; their classification is unchanged.
    """
    return notice_measurement(
        reddening_lookup_failed_notice_spec(),
        float(star_count),
        context,
        subject,
        f"{star_count} star(s) have no Gaia reddening to compare with because the Gaia lookup failed; "
        "their classification does not use it",
        action_taken="left the Gaia reddening comparison out for those stars and went on",
    )


def equipment_drift_notice_measurement(
    reason: str, context: PipelineRunContext, subject: QualitySubject
) -> QualityMeasurement:
    """Build the row that says the equipment correction may have drifted.

    Parameters
    ----------
    reason : `str`
        The plain sentence that says which way the recent A stars lean.
    context : `PipelineRunContext`
        The run's shared facts.
    subject : `QualitySubject`
        The run.

    Returns
    -------
    measurement : `QualityMeasurement`
        A failed notice whose value is 1. The stored correction stays in use.
    """
    return notice_measurement(
        equipment_drift_notice_spec(),
        1.0,
        context,
        subject,
        reason,
        action_taken="kept the stored equipment correction and went on",
    )


def equipment_rejected_notice_measurement(
    reasons: Sequence[str], context: PipelineRunContext, subject: QualitySubject
) -> QualityMeasurement:
    """Build the row that says new equipment numbers were refused.

    Parameters
    ----------
    reasons : `Sequence` [`str`]
        One plain sentence for each refused version.
    context : `PipelineRunContext`
        The run's shared facts.
    subject : `QualitySubject`
        The run.

    Returns
    -------
    measurement : `QualityMeasurement`
        A failed notice whose value is the number of refused versions and
        whose reason joins their sentences.
    """
    return notice_measurement(
        equipment_rejected_notice_spec(),
        float(len(reasons)),
        context,
        subject,
        " ".join(reasons),
        action_taken="kept the earlier equipment correction and detection limits and went on",
    )


def spectroscopy_run_measurements(
    metrics: SpectroscopyPipelineQualityMetrics,
    gates: Sequence[GateResult],
    context: PipelineRunContext,
) -> list[QualityMeasurement]:
    """Build the checks and notices of one run.

    Parameters
    ----------
    metrics : `SpectroscopyPipelineQualityMetrics`
        The run's summary metrics, which say what was noticed.
    gates : `Sequence` [`GateResult`]
        The run's gates: the eight from `spectroscopy_run_gates` and the Gaia
        XP gate.
    context : `PipelineRunContext`
        The run's shared facts.

    Returns
    -------
    measurements : `list` [`QualityMeasurement`]
        A row for each notice and for each gate, with its outcome and limit,
        all about the run.
    """
    subject = context.run_subject()
    measurements: list[QualityMeasurement] = []
    if metrics.below_feature_limit_star_count > 0:
        measurements.append(
            below_feature_limit_notice_measurement(metrics.below_feature_limit_star_count, context, subject)
        )
    if metrics.gaia_xp_download_failed_star_count > 0:
        measurements.append(
            gaia_xp_download_failed_notice_measurement(
                metrics.gaia_xp_download_failed_star_count, context, subject
            )
        )

    if metrics.reddening_lookup_failed_star_count > 0:
        measurements.append(
            reddening_lookup_failed_notice_measurement(
                metrics.reddening_lookup_failed_star_count, context, subject
            )
        )

    if metrics.equipment_a_star_drift_reason:
        measurements.append(
            equipment_drift_notice_measurement(metrics.equipment_a_star_drift_reason, context, subject)
        )
    if metrics.equipment_rejection_reasons:
        measurements.append(
            equipment_rejected_notice_measurement(metrics.equipment_rejection_reasons, context, subject)
        )

    gates_by_name = {gate.name: gate for gate in gates}
    for gate_name, limit_source in GATE_LIMIT_SOURCES.items():
        gate = gates_by_name.get(gate_name)
        if gate is None:
            continue
        measurements.append(
            gate_measurement(
                gate,
                _SPEC_BY_NAME[limit_source.metric_name],
                context,
                subject,
                limit_tier=limit_source.tier,
                register_entry=limit_source.register_entry,
            )
        )
    return measurements


def record_spectroscopy_quality(
    metrics: SpectroscopyPipelineQualityMetrics,
    gates: Sequence[GateResult],
    context: PipelineRunContext,
    *,
    config: object = None,
) -> int:
    """Store the run's measurements; no failure here ever fails the run.

    Parameters
    ----------
    metrics : `SpectroscopyPipelineQualityMetrics`
        The run's summary metrics.
    gates : `Sequence` [`GateResult`]
        The run's gates, the Gaia XP gate included.
    context : `PipelineRunContext`
        The run's shared facts.
    config : `AppConfiguration`, optional
        Where the quality store lives. The process-wide one if omitted.

    Returns
    -------
    new_count : `int`
        How many rows were new. It is 0 when anything went wrong, either in
        building the rows or in storing them (both are logged).
    """
    return build_and_record_measurements(
        lambda: spectroscopy_run_measurements(metrics, gates, context),
        f"spectroscopy run on {context.target_id}",
        config=config,
    )
