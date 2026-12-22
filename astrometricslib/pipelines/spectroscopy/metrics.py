"""The quality metrics the spectroscopy pipeline declares.

The metrics in `SPECTROSCOPY_PRODUCT_METRICS` are judgements about one
spectrum (subject level ``spectrum``). They are the fields of a spectrum's
``quality`` group, and each one is a checkpoint value that has a limit or
raises a flag. Its headline is the signal-to-noise ratio. The numbers a
spectrum only reports (resolution, feature counts, equivalent widths, the
reddening used) stay with the spectrum.

The checks are about one run: its gates and notices, stored with the run's
job, with their outcome and limit. A gate's check is named
``spectroscopy.gate_<gate name>``.
"""

from astrometricslib.models.quality.check_spec import CheckSpec
from astrometricslib.models.quality.measurement import SubjectLevel
from astrometricslib.models.quality.metric_spec import (
    Checkpoint,
    Direction,
    MetricPurpose,
    MetricSpec,
    QualityProduct,
    UncertaintyKind,
)
from astrometricslib.pipelines.shared.quality.notices import (
    camera_without_profile_spec,
    needs_astrometry_spec,
    notice_spec,
)

# ---- Run totals from the summary -----------------------------------------

SPECTROSCOPY_NOTICE_BELOW_FEATURE_LIMIT = "spectroscopy.notice_stars_below_feature_limit"
SPECTROSCOPY_NOTICE_GAIA_XP_DOWNLOAD_FAILED = "spectroscopy.notice_gaia_xp_download_failed"
SPECTROSCOPY_NOTICE_REDDENING_LOOKUP_FAILED = "spectroscopy.notice_reddening_lookup_failed"
SPECTROSCOPY_NOTICE_EQUIPMENT_DRIFT = "spectroscopy.notice_equipment_correction_drift"
SPECTROSCOPY_NOTICE_EQUIPMENT_REJECTED = "spectroscopy.notice_equipment_rebuild_rejected"

# ---- Wavelength-scale roll-up --------------------------------------------


# ---- Gaia XP roll-up ------------------------------------------------------


# ---- Gates ----------------------------------------------------------------

SPECTROSCOPY_GATE_SPECTRA_EXTRACTED = "spectroscopy.gate_spectra_extracted"
SPECTROSCOPY_GATE_ZERO_ORDER_SATURATION = "spectroscopy.gate_zero_order_saturation"
SPECTROSCOPY_GATE_SPECTRAL_CLASSIFICATION = "spectroscopy.gate_spectral_classification"
SPECTROSCOPY_GATE_CATALOG_AGREEMENT = "spectroscopy.gate_catalog_agreement"
SPECTROSCOPY_GATE_FEATURE_SIGNIFICANCE = "spectroscopy.gate_feature_significance"
SPECTROSCOPY_GATE_RESOLUTION_MEASURED = "spectroscopy.gate_resolution_measured"
SPECTROSCOPY_GATE_PROCESSING_QUALITY = "spectroscopy.gate_processing_quality"
SPECTROSCOPY_GATE_WAVELENGTH_SCALE = "spectroscopy.gate_wavelength_scale"
SPECTROSCOPY_GATE_GAIA_XP_AGREEMENT = "spectroscopy.gate_gaia_xp_agreement"

_NO_UNCERTAINTY = "No uncertainty is reported."
_BAND = "Not applicable: a spectrum is not taken through a filter."


# ---- Checkpoint medians ---------------------------------------------------
#
# One row per numeric metric of a per-spectrum checkpoint:
# (stage, metric name in the checkpoint, unit, better, meaning, how one
# spectrum's value is made, validation register entry or None).
# The summary keeps only the median over the run's spectra, so each declared
# value is that median. A metric that is a yes/no verdict (unit "flag" in the
# checkpoint) is left out on purpose.


def gaia_xp_download_failed_notice_spec() -> CheckSpec:
    """Declare the notice for Gaia XP spectra that could not be downloaded.

    Returns
    -------
    spec : `CheckSpec`
        A run-level notice. Its value is the number of stars whose Gaia XP
        spectrum could not be downloaded, so they were not compared with
        Gaia; the row is stored only when there was at least one.
    """
    return notice_spec(
        SPECTROSCOPY_NOTICE_GAIA_XP_DOWNLOAD_FAILED,
        SubjectLevel.RUN,
        "count",
        "Whether some stars could not be compared with Gaia because the download failed.",
    )


def reddening_lookup_failed_notice_spec() -> CheckSpec:
    """Declare the notice for stars whose Gaia reddening lookup failed.

    Returns
    -------
    spec : `CheckSpec`
        A run-level notice. Its value is the number of stars whose catalog
        reddening could not be looked up, so their spectra were classified as
        observed; the row is stored only when there was at least one.
    """
    return notice_spec(
        SPECTROSCOPY_NOTICE_REDDENING_LOOKUP_FAILED,
        SubjectLevel.RUN,
        "count",
        "Whether some stars have no Gaia reddening to compare with because the lookup failed.",
    )


def equipment_drift_notice_spec() -> CheckSpec:
    """Declare the notice for A stars that drift together from the correction.

    Returns
    -------
    spec : `CheckSpec`
        A run-level notice. Its value is 1; the row is stored only when
        several recent A-type stars lean the same way (see
        `pre_processing.equipment_correction.a_star_drift_with_reason`).
    """
    return notice_spec(
        SPECTROSCOPY_NOTICE_EQUIPMENT_DRIFT,
        SubjectLevel.RUN,
        "count",
        "Whether the stored equipment correction may be out of date.",
    )


def equipment_rejected_notice_spec() -> CheckSpec:
    """Declare the notice for an equipment rebuild that was refused.

    Returns
    -------
    spec : `CheckSpec`
        A run-level notice. Its value is the number of new versions refused
        in the run (the correction, the detection limits, or both); the row
        is stored only when there was at least one.
    """
    return notice_spec(
        SPECTROSCOPY_NOTICE_EQUIPMENT_REJECTED,
        SubjectLevel.RUN,
        "count",
        "Whether a new equipment correction or new detection limits were measured and not used.",
    )


def below_feature_limit_notice_spec() -> CheckSpec:
    """Declare the notice for spectra dropped below the feature-analysis limit.

    Returns
    -------
    spec : `CheckSpec`
        A run-level notice. Its value is the number of extracted spectra
        dropped for a signal-to-noise below the limit; the row is stored only
        when there was at least one.
    """
    return notice_spec(
        SPECTROSCOPY_NOTICE_BELOW_FEATURE_LIMIT,
        SubjectLevel.RUN,
        "count",
        "Whether some spectra were too faint to analyze and were dropped.",
    )


SPECTROSCOPY_CHECKS: tuple[CheckSpec, ...] = (
    CheckSpec(
        SPECTROSCOPY_GATE_SPECTRA_EXTRACTED,
        "count",
        "Whether any star produced a spectrum.",
        (SubjectLevel.RUN,),
    ),
    CheckSpec(
        SPECTROSCOPY_GATE_ZERO_ORDER_SATURATION,
        "fraction",
        "Whether the zero-order image of any star was saturated.",
        (SubjectLevel.RUN,),
    ),
    CheckSpec(
        SPECTROSCOPY_GATE_SPECTRAL_CLASSIFICATION,
        "count",
        "Whether any spectral type is a poor match or ambiguous between letter classes.",
        (SubjectLevel.RUN,),
    ),
    CheckSpec(
        SPECTROSCOPY_GATE_CATALOG_AGREEMENT,
        "count",
        "Whether any measured spectral type disagrees with the catalog.",
        (SubjectLevel.RUN,),
    ),
    CheckSpec(
        SPECTROSCOPY_GATE_FEATURE_SIGNIFICANCE,
        "count",
        "Whether any named feature got no verdict.",
        (SubjectLevel.RUN,),
    ),
    CheckSpec(
        SPECTROSCOPY_GATE_RESOLUTION_MEASURED,
        "count",
        "Whether the instrument resolution was measured for any spectrum.",
        (SubjectLevel.RUN,),
    ),
    CheckSpec(
        SPECTROSCOPY_GATE_PROCESSING_QUALITY,
        "fraction",
        "Whether too many classified spectra failed a processing-checkpoint metric.",
        (SubjectLevel.RUN,),
    ),
    CheckSpec(
        SPECTROSCOPY_GATE_WAVELENGTH_SCALE,
        "angstrom",
        "Whether the wavelength scale scatters between spectra.",
        (SubjectLevel.RUN,),
    ),
    CheckSpec(
        SPECTROSCOPY_GATE_GAIA_XP_AGREEMENT,
        "",
        "Whether the spectra agree with Gaia XP, in percent of the flux at 5500 A per 1000 A.",
        (SubjectLevel.RUN,),
    ),
    camera_without_profile_spec("spectroscopy"),
    needs_astrometry_spec("spectroscopy"),
    below_feature_limit_notice_spec(),
    gaia_xp_download_failed_notice_spec(),
    reddening_lookup_failed_notice_spec(),
    equipment_drift_notice_spec(),
    equipment_rejected_notice_spec(),
)


# ---- Per-spectrum judgements ---------------------------------------------

SPECTROSCOPY_SIGNAL_TO_NOISE = "spectroscopy.signal_to_noise"

_SPECTRUM_ONLY = (SubjectLevel.SPECTRUM,)
_RAW_FRAME_CHECK = "pipelines.spectroscopy.pre_processing.assess_raw_frame_quality.assess_raw_frame_quality"
_INPUT_CHECK = "pipelines.spectroscopy.pre_processing.assess_input_quality.input_quality_checkpoint"
_PROCESSING_CHECK = "pipelines.spectroscopy.processing.assess_processing_quality.assess_processing_quality"
_OUTPUT_CHECK = "pipelines.spectroscopy.post_processing.assess_output_quality.output_quality_checkpoint"
_SPECTRUM_PURPOSE_REASON = (
    "A reader decides from it how far to trust this spectrum and what is made from it. When the "
    "value crosses its limit the pipeline raises the matching flag."
)

# One row per judgement: (name, unit, better, meaning, estimator, computed_by).
# The value is what the checkpoint stores. The limit it is compared with is
# the entry's limit, and the estimator names where that limit comes from.
_SpectrumRow = tuple[str, str, Direction, str, str, str]

_SPECTRUM_ROWS: tuple[_SpectrumRow, ...] = (
    (
        "spectroscopy.sky_contamination_fraction",
        "fraction",
        Direction.LOWER,
        "The share of sky readings in which a sky strip beside the trail was contaminated.",
        "Readings where the lower or upper sky band was contaminated and dropped, divided by all sky "
        "readings. Above 0 the flag ``sky_band_contaminated`` is raised.",
        _RAW_FRAME_CHECK,
    ),
    (
        "spectroscopy.zero_order_saturated_fraction",
        "fraction",
        Direction.LOWER,
        "The share of the star's zero-order pixels that were saturated, at the extraction.",
        "Saturated pixels divided by pixels in the zero-order box. The limit is "
        "`DEFAULT_SATURATION_FLAG_THRESHOLD`; at or above it the flag ``zero_order_saturated`` is raised.",
        _INPUT_CHECK,
    ),
    (
        SPECTROSCOPY_SIGNAL_TO_NOISE,
        "",
        Direction.HIGHER,
        "How strongly the spectrum stands out from its own noise.",
        "Worked out from the spectrum's propagated uncertainty (its `uncertainty`): the flux divided by "
        "its error bar, over the usable samples. Its check compares this value with "
        "`MINIMUM_SPECTRUM_SIGNAL_TO_NOISE`. The gate that skips classification and the flag "
        "``low_signal_to_noise`` read the post-hoc estimate, not this "
        "value. When the gain or read noise was assumed, the entry's status is ``assumed`` and its reason "
        "says which.",
        _INPUT_CHECK,
    ),
    (
        "spectroscopy.classification_rms",
        "",
        Direction.LOWER,
        "How closely the best reference spectrum fits, in relative RMS.",
        "RMS of the difference between the spectrum and the best reference. The limit is the "
        "spectrum's own: `POOR_FIT_FACTOR` times the expected RMS (its noise and `FIT_RMS_FLOOR` added in "
        "quadrature); above it the spectrum has no good match. A spectrum with no flux errors has no limit "
        "and no check outcome.",
        _PROCESSING_CHECK,
    ),
    (
        "spectroscopy.rms_gap_to_next_class",
        "",
        Direction.HIGHER,
        "How much better the best reference fits than the best reference of another spectral class.",
        "Relative RMS of the best reference of another class minus that of the best reference. The "
        "limit is `AMBIGUOUS_RMS_GAP`; below it the class letter is uncertain.",
        _PROCESSING_CHECK,
    ),
    (
        "spectroscopy.rms_gap_to_second_best",
        "",
        Direction.HIGHER,
        "How much better the best reference fits than the second best, in relative RMS.",
        "Relative RMS of the second best reference minus that of the best. The limit is "
        "`AMBIGUOUS_RMS_GAP`; below it the flag ``subtype_ambiguous`` is raised.",
        _OUTPUT_CHECK,
    ),
)


def _spectrum_metrics() -> tuple[MetricSpec, ...]:
    """Declare the per-spectrum judgements from the table of rows.

    Returns
    -------
    specs : `tuple` of `MetricSpec`
        One decision metric per row, on the spectrum level, with no
        uncertainty. The signal-to-noise ratio is the product's headline.
    """
    return tuple(
        MetricSpec(
            name=name,
            definition_version=1,
            unit=unit,
            checkpoint=Checkpoint.SPECTROSCOPY,
            levels=_SPECTRUM_ONLY,
            better=better,
            meaning=meaning,
            decisions=("trust in the spectrum",),
            estimator=estimator,
            sample_definition="One spectrum of one star.",
            band=_BAND,
            computed_by=computed_by,
            uncertainty_kind=UncertaintyKind.NONE,
            uncertainty_method=_NO_UNCERTAINTY,
            purpose=MetricPurpose.DECISION,
            purpose_reason=_SPECTRUM_PURPOSE_REASON,
            product=QualityProduct.SPECTRUM,
            is_headline=name == SPECTROSCOPY_SIGNAL_TO_NOISE,
        )
        for name, unit, better, meaning, estimator, computed_by in _SPECTRUM_ROWS
    )


# The judgements about one spectrum. They are fields of the spectrum's
# ``quality`` group, and the record step does not emit them yet, so they are
# kept apart from `SPECTROSCOPY_METRICS`.
SPECTROSCOPY_PRODUCT_METRICS: tuple[MetricSpec, ...] = _spectrum_metrics()
