"""Purpose: Build one star's approved spectrum record from a run's numbers.

Description: The spectroscopy pipeline reads a star's light off the image,
corrects it and tests it. This module turns those finished numbers into the
star's `StellarSpectrum` record (see `models.stellar_spectrum`): the
classification, the line table, the calibration, the extraction facts and the
quality group. It reshapes and maps names; it measures nothing.

It also holds `SpectrumRunRecord`, the private in-run summary of one spectrum
that the run-level checks read (the quality checkpoints, the zero point, the
Gaia XP comparison and the classification candidates). The star record keeps
only the registered quality metrics, so the run's own roll-ups and gates read
these private records instead.
"""

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from astropy.table import QTable

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.quality.gaia_xp_comparison import GaiaXpComparison
from astrometricslib.models.quality.gate_result import GateStatus
from astrometricslib.models.quality.limit import LimitTier, QualityLimit
from astrometricslib.models.quality.measurement import MeasurementStatus
from astrometricslib.models.quality.quality_entry import QualityEntry
from astrometricslib.models.quality.spectroscopy_quality import (
    CatalogComparison,
    DetectionLabelLimits,
    InputQualityAssessment,
    StageQualityCheckpoint,
    StageQualityMetric,
)
from astrometricslib.models.spectral_cross_checks import ReddeningRecord
from astrometricslib.models.stellar_source import (
    POOR_FIT_FACTOR,
    is_rms_gap_ambiguous,
    rms_gap_to_next_class,
    rms_gap_to_second_best,
)
from astrometricslib.models.stellar_spectrum import (
    _P_VALUE_METHOD,
    ReferenceSpectrum,
    SpectrumClassification,
    StellarSpectrumQuality,
    _absorption_row,
    _emission_row,
    _features_table,
)
from astrometricslib.models.wavelength_scale import WavelengthZeroPointRecord
from astrometricslib.pipelines.spectroscopy.processing.emission_redshift import (
    DETECTION_SIGNIFICANCE,
    EmissionRedshift,
)
from astrometricslib.pipelines.spectroscopy.processing.spectral_classifier import (
    BLEND_SEPARATION_PX,
    MAXIMUM_DECIDED_RANGE_REFERENCES,
    NEIGHBOR_DOMINATED_SHARE,
    emission_line_star_type_range,
    nearest_reference_type,
    reference_curve,
    type_range_and_class_probability,
    type_range_reference_count,
)
from astrometricslib.pipelines.spectroscopy.processing.spectrum_signal import (
    MINIMUM_PROPAGATED_SIGNAL_TO_NOISE,
)

__all__ = [
    "SpectrumRunRecord",
    "build_classification",
    "build_features_table",
    "build_reference_spectra",
    "build_spectrum_quality",
    "extra_trail_arrays",
]


@dataclass
class SpectrumRunRecord:
    """What the run-level checks need to know about one finished spectrum.

    It lives only for the length of a run. The star's own record holds the
    spectrum; this holds the numbers that the run's roll-ups and gates read.

    Attributes
    ----------
    star_id : `str`
        The star's id.
    name : `str`
        The star's name, or an empty string.
    catalog_spectral_type : `str` or `None`
        The catalog's spectral type for the star, when it has one.
    self_determined_spectral_type : `str`
        The type found from the star's own spectrum, or an empty string or
        ``"Unknown"`` when none was found.
    self_determined_spectral_type_rms : `float` or `None`
        How far the winning reference is from the spectrum (relative RMS).
    self_determined_spectral_type_candidates : `list` [`dict`]
        Every reference type compared, closest first.
    probable_spectral_features : `list` [`dict`]
        The results of the absorption-feature test.
    emission_lines : `list` [`dict`]
        The results of the emission-line test.
    resolution_element_angstrom : `float` or `None`
        The spectrum's measured resolution element, or `None` when a fixed
        fallback was used.
    stage_quality : `list` [`StageQualityCheckpoint`]
        The four quality checkpoints.
    wavelength_zero_point : `WavelengthZeroPointRecord` or `None`
        The wavelength zero-point measurement.
    gaia_xp_comparison : `GaiaXpComparison` or `None`
        The comparison with the star's Gaia XP spectrum.
    catalog_comparison : `CatalogComparison` or `None`
        Our type and color next to the catalog's.
    input_quality : `InputQualityAssessment` or `None`
        The data-quality numbers of the spectrum (resolution, saturation,
        valid share and signal-to-noise).
    reddening : `ReddeningRecord` or `None`
        The catalog's reddening of the star, set beside our type for the
        later comparison.
    """

    star_id: str
    name: str = ""
    catalog_spectral_type: str | None = None
    self_determined_spectral_type: str = ""
    self_determined_spectral_type_rms: float | None = None
    self_determined_spectral_type_candidates: list[dict[str, Any]] = field(default_factory=list)
    probable_spectral_features: list[dict[str, Any]] = field(default_factory=list)
    emission_lines: list[dict[str, Any]] = field(default_factory=list)
    resolution_element_angstrom: float | None = None
    stage_quality: list[StageQualityCheckpoint] = field(default_factory=list)
    wavelength_zero_point: WavelengthZeroPointRecord | None = None
    gaia_xp_comparison: GaiaXpComparison | None = None
    catalog_comparison: CatalogComparison | None = None
    input_quality: InputQualityAssessment | None = None
    reddening: ReddeningRecord | None = None

    @property
    def rms_gap_to_second_best(self) -> float | None:
        """Measure how much closer the best reference is than the runner-up.

        Returns
        -------
        gap : `float` or `None`
            The second-smallest RMS minus the smallest, in relative RMS
            units. `None` when fewer than two candidates have an RMS.
        """
        return rms_gap_to_second_best(
            float(candidate["rms"])
            for candidate in self.self_determined_spectral_type_candidates
            if isinstance(candidate.get("rms"), int | float)
        )

    @property
    def rms_gap_to_next_class(self) -> float | None:
        """Measure how much closer the best reference is than the next class.

        Returns
        -------
        gap : `float` or `None`
            The RMS difference in relative RMS units. `None` when no
            candidate of another class has an RMS.
        """
        return rms_gap_to_next_class(
            (str(candidate.get("spectral_type", "")), float(candidate["rms"]))
            for candidate in self.self_determined_spectral_type_candidates
            if isinstance(candidate.get("rms"), int | float)
        )


def _redshift_note(emission_redshift: EmissionRedshift) -> str:
    """Say in words what the redshift measurement found.

    Parameters
    ----------
    emission_redshift : `EmissionRedshift`
        The result of `measure_emission_redshift`.

    Returns
    -------
    note : `str`
        Whether the redshift was detected or is only an upper bound, the
        smallest redshift this spectrum could detect, or why there is no
        number, followed by the measurement's own notes.
    """
    significance = resolve(DETECTION_SIGNIFICANCE).value
    redshift = emission_redshift.redshift
    redshift_err = emission_redshift.redshift_err
    if redshift is not None and redshift_err is not None:
        value = f"redshift z = {redshift:.4f} ± {redshift_err:.4f}"
        if emission_redshift.is_detected:
            text = f"{value}, detected (at least {significance:g} sigma from zero)"
        else:
            text = f"{value}, not different from zero at {significance:g} sigma, so an upper bound"
        if emission_redshift.smallest_detectable_redshift is not None:
            text += f"; the smallest detectable here is {emission_redshift.smallest_detectable_redshift:.4f}"
    else:
        text = f"no redshift: {emission_redshift.reason or 'not measured'}"
    return "; ".join([text, *emission_redshift.notes])


# Said for every typed star: the type is read from the spectrum as it
# arrives, and dust between us and the star makes it redder, so it looks
# cooler. No reddening is removed (see the reddening note below).
OBSERVED_SPECTRUM_NOTE = (
    "type measured on the observed spectrum with interstellar dust not removed, "
    "so a star behind dust reads cooler than it is"
)

# Said for a typed star that shows its own emission lines.
EMISSION_LINE_STAR_NOTE = (
    "emission-line star: continuum type unreliable, because light from the gas around the star "
    "makes it look cooler; the range reaches one class hotter and no class probability is given"
)

# Said for a star typed M whose titanium oxide band is clearly missing. The
# index does not say what the star is instead, so no other type is named.
MISSING_TITANIUM_OXIDE_NOTE = (
    "type M doubtful: the titanium oxide band of M stars is clearly missing from this spectrum; "
    "no class probability is given"
)


def build_classification(
    classification: Mapping[str, Any],
    *,
    is_emission_source: bool,
    emission_redshift: EmissionRedshift | None = None,
    neighbor_share: float | None = None,
    nearest_zero_order_separation_px: float | None = None,
) -> SpectrumClassification:
    """Map the classifier's result to the classification record.

    The candidates and the RMS gaps are not part of the record; the quality
    group holds the registered metrics made from them. The 68% type range and
    the class probability come from the candidates' scores (see
    `type_range_and_class_probability`); a spectrum with no type has neither.

    An emission-line star (``classification["is_emission_line_star"]``, set
    by `analyze_spectrum`) gets the wider range of
    `emission_line_star_type_range` and no class probability: the class
    probability was calibrated on stars whose continuum follows their type,
    and the gas around an emission-line star breaks that. The reason starts
    with `EMISSION_LINE_STAR_NOTE`. Every typed star's reason ends with
    `OBSERVED_SPECTRUM_NOTE`.

    A type M whose titanium oxide band is clearly missing
    (``classification["is_titanium_oxide_band_missing"]``) is doubtful. It is
    marked the way an emission-line star's type is: no class probability, and
    `MISSING_TITANIUM_OXIDE_NOTE` in the reason. The type and its range stay.

    A spectrum whose class gap is too small (`is_rms_gap_ambiguous` on
    ``"rms_gap_to_next_class"``) and whose type range holds more than
    `MAXIMUM_DECIDED_RANGE_REFERENCES` references, with the best match at
    either end of that range, stores no type: the best match is only the end
    of an undecided range. The reason says so.
    The run's own records and warnings still count the spectrum as an
    ambiguous class match.

    A spectrum whose light is mostly a neighbor's (`neighbor_share` at or above
    `NEIGHBOR_DOMINATED_SHARE`) or whose zero order has another star's closer
    than `BLEND_SEPARATION_PX` (`nearest_zero_order_separation_px`) stores no
    type either, and the reason says "neighbor-dominated" or "blend". The
    spectrum and its signal-to-noise are kept.

    Our own reddening (`reddening_ebv` and its range) stays `None` for every
    star. Fitting E(B-V) together with the type failed the check across all
    stars on 2026-12-16: against Gaia's values the fitted ones showed no
    correlation (r = -0.01) and read 0.48 mag high.

    The redshift is stored for an emission-line source whenever the
    measurement gives a number, whether or not it is far enough from zero to
    count as detected: a small one is an upper bound. The reason says which,
    with the smallest redshift the spectrum could detect. When there is no
    number, the reason says why.

    Parameters
    ----------
    classification : `~collections.abc.Mapping`
        The result of `classify_spectral_type` (or an ``"Unknown"`` result).
    is_emission_source : `bool`
        Whether the spectrum is glowing gas
        (`SpectrumAnalysis.is_emission_line_source`).
    emission_redshift : `EmissionRedshift`, optional
        The redshift measurement of an emission-line source
        (`SpectrumAnalysis.emission_redshift`). `None` means none was tried.
    neighbor_share : `float`, optional
        The share of the box light that came from neighbor stars
        (`SpectrumExtraction.neighbor_share_estimate`). `None` means unknown.
    nearest_zero_order_separation_px : `float`, optional
        How far the nearest other zero order is, in pixels
        (`SpectrumExtraction.nearest_zero_order_separation_px`). `None` means
        no star is close enough to overlap.

    Returns
    -------
    classification : `SpectrumClassification`
        The record.
    """
    spectral_type = str(classification.get("spectral_type") or "").strip()
    has_type = bool(spectral_type) and spectral_type.lower() != "unknown"
    reason = str(classification.get("reason") or "").strip()
    redshift = None
    redshift_err = None
    if emission_redshift is not None and is_emission_source:
        redshift = emission_redshift.redshift
        redshift_err = emission_redshift.redshift_err if redshift is not None else None
        note = _redshift_note(emission_redshift)
        reason = f"{reason}; {note}" if reason else note
    type_range, class_probability = (
        type_range_and_class_probability(classification.get("ranked_types") or [])
        if has_type
        else (None, None)
    )
    if has_type and type_range is not None:
        gap = classification.get("rms_gap_to_next_class")
        range_count = type_range_reference_count(type_range)
        ranked = classification.get("ranked_types") or []
        best_match = nearest_reference_type(str(ranked[0].get("spectral_type", ""))) if ranked else None
        best_match = best_match[:-1] if best_match and best_match.endswith("V") else best_match
        if (
            is_rms_gap_ambiguous(float(gap) if isinstance(gap, int | float) else None)
            and range_count > resolve(MAXIMUM_DECIDED_RANGE_REFERENCES).value
            and best_match in type_range
        ):
            note = (
                f"no type: the 68% range runs from {type_range[0]} to {type_range[1]} "
                f"({range_count} references) and the best match is not clearly better than the "
                "next class, and the best match is at the end of a wide, undecided range"
            )
            reason = f"{reason}; {note}" if reason else note
            has_type = False
            type_range, class_probability = None, None
    if has_type:
        for is_blocked, note in (
            (
                neighbor_share is not None and neighbor_share >= resolve(NEIGHBOR_DOMINATED_SHARE).value,
                "no type: neighbor-dominated, a neighbor star supplies at least "
                f"{resolve(NEIGHBOR_DOMINATED_SHARE).value:.0%} of the light",
            ),
            (
                nearest_zero_order_separation_px is not None
                and nearest_zero_order_separation_px < resolve(BLEND_SEPARATION_PX).value,
                "no type: blend, another star's zero order is closer than "
                f"{resolve(BLEND_SEPARATION_PX).value:g} px",
            ),
        ):
            if is_blocked:
                reason = f"{reason}; {note}" if reason else note
                has_type = False
                type_range, class_probability = None, None
                break
    if has_type:
        is_emission_line_star = bool(classification.get("is_emission_line_star"))
        if is_emission_line_star:
            type_range = emission_line_star_type_range(type_range) if type_range is not None else None
            class_probability = None
        notes = [EMISSION_LINE_STAR_NOTE] if is_emission_line_star else []
        if classification.get("is_titanium_oxide_band_missing"):
            class_probability = None
            notes.append(MISSING_TITANIUM_OXIDE_NOTE)
        reason = "; ".join([*notes, *([reason] if reason else []), OBSERVED_SPECTRUM_NOTE])
    return SpectrumClassification(
        spectral_type=spectral_type if has_type else None,
        spectral_type_range=type_range,
        class_probability=class_probability,
        redshift=redshift,
        redshift_err=redshift_err,
        is_emission_source=is_emission_source,
        reason=reason or None,
    )


def build_reference_spectra(
    classification: Mapping[str, Any],
    wavelength_angstrom: np.ndarray,
    response_corrected_intensity: np.ndarray | Sequence[float] | None,
    resolution_element_angstrom: float,
    catalog_spectral_type: str | None,
    resolution_profile: Any = None,
) -> list[ReferenceSpectrum]:
    """Draw the reference spectra that sit on a star's spectrum.

    Two curves at most, both made by `reference_curve` the way the classifier
    compared them: the best match (the reference the classifier picked) and,
    when the catalog gives a type, the reference nearest it (see
    `nearest_reference_type`; it can be the same reference). The
    catalog type only picks the curve; nothing measured depends on it. A
    spectrum with no type (not classified, or glowing gas) gets none.

    Wavelengths are kept to 0.01 Angstrom and the brightness to five
    significant digits, so the stored record stays small.

    Parameters
    ----------
    classification : `~collections.abc.Mapping`
        The result of `classify_spectral_type` (``"ranked_types"`` names the
        best match, ``"excluded_windows_angstrom"`` what it left out).
    wavelength_angstrom : `numpy.ndarray`
        The spectrum's wavelengths, in Angstroms.
    response_corrected_intensity : `numpy.ndarray` or `None`
        The brightness the classifier compared, which is the stored one. With
        `None` there are no curves.
    resolution_element_angstrom : `float`
        How much the instrument blurred this spectrum, in Angstroms.
    catalog_spectral_type : `str`, optional
        The star's catalog spectral type, when known.
    resolution_profile : `ResolutionProfile`, optional
        The profile given to the classifier.

    Returns
    -------
    reference_spectra : `list` [`ReferenceSpectrum`]
        The best match first, then the catalog reference. Empty when there
        is nothing to draw.
    """
    ranked_types = classification.get("ranked_types") or []
    if (
        response_corrected_intensity is None
        or not ranked_types
        or classification.get("spectral_type") == "Unknown"
    ):
        return []
    best_type = str(ranked_types[0]["spectral_type"])
    wanted = [("best_match", best_type)]
    catalog_type = nearest_reference_type(catalog_spectral_type)
    if catalog_type is not None:
        wanted.append(("catalog", catalog_type))
    reference_spectra = []
    for role, reference_type in wanted:
        curve = reference_curve(
            reference_type,
            np.asarray(wavelength_angstrom, dtype=float),
            np.asarray(response_corrected_intensity, dtype=float),
            resolution_element_angstrom,
            excluded_windows_angstrom=classification.get("excluded_windows_angstrom") or [],
            resolution_profile=resolution_profile,
        )
        if curve is None:
            continue
        wavelengths, flux = curve
        reference_spectra.append(
            ReferenceSpectrum(
                role=role,  # type: ignore[arg-type]
                reference_type=reference_type,
                wavelengths_angstrom=[round(float(value), 2) for value in wavelengths],
                flux=[float(f"{value:.5g}") for value in flux],
            )
        )
    return reference_spectra


# An emission row repeats a stored line when the line's rest wavelength is
# within this many Angstroms of the emission row's own. The Balmer lines of
# both tests share their rest wavelengths to within 1 A, and the next
# nearest pair of different lines is hundreds of Angstroms apart.
_SAME_LINE_TOLERANCE_ANGSTROM = 5.0


def _repeats_a_stored_line(emission_row: dict[str, Any] | None, stored_rows: list[dict[str, Any]]) -> bool:
    """Say whether an emission row repeats a line that already has a row.

    Parameters
    ----------
    emission_row : `dict`
        A row made by the emission-line test.
    stored_rows : `list` [`dict`]
        The absorption-test rows already kept.

    Returns
    -------
    repeats : `bool`
        `True` when a stored row has the same rest wavelength. Nebula light
        rows never count as repeats: they carry a warning of their own.
    """
    if emission_row is None or "nebula_light" in (emission_row.get("flags") or []):
        return False
    wavelength = emission_row.get("rest_wavelength")
    if wavelength is None:
        return False
    return any(
        row.get("rest_wavelength") is not None
        and abs(row["rest_wavelength"] - wavelength) <= _SAME_LINE_TOLERANCE_ANGSTROM
        for row in stored_rows
    )


def build_features_table(
    features: Iterable[dict[str, Any]],
    emission_lines: Iterable[dict[str, Any]],
    limits: DetectionLabelLimits | None,
    spectrum: Any | None = None,
    is_glowing_gas: bool = True,
) -> QTable:
    """Write the two line tests' results as the features table.

    A star's table keeps each line once. Its emission lines come from the
    feature test (``"source"`` is ``"feature_test"`` on those entries), so
    their rows are among `features` already and are not written again. An
    emission-line entry from the detector (a spectrum too faint for the
    feature test, or glowing gas) is written; when the spectrum is not glowing
    gas, one that repeats a line the absorption test already has a row for
    (for example "H-alpha + [N II]" next to "H-alpha") is left out. Glowing
    gas keeps every emission row.

    Parameters
    ----------
    features : `~collections.abc.Iterable` [`dict`]
        The absorption-feature test's entries (`detect_named_features`).
    emission_lines : `~collections.abc.Iterable` [`dict`]
        The emission-line test's entries (`detect_emission_lines`).
    limits : `DetectionLabelLimits` or `None`
        The limits that made the verdicts. Kept in the table's metadata.
    spectrum : `specutils.Spectrum`, optional
        The spectrum, for the continuum level that turns an emission line's
        height into a fraction of the continuum (``depth``).
    is_glowing_gas : `bool`, optional
        Whether the spectrum is glowing gas
        (`SpectrumAnalysis.is_emission_line_source`). `True` keeps every
        emission row.

    Returns
    -------
    table : `astropy.table.QTable`
        The absorption and band rows, then the emission rows. A line the
        spectrum does not reach has no row.
    """
    rows = [row for row in (_absorption_row(entry) for entry in features) if row is not None]
    # A star's emission lines come from the feature test (``"source"`` is
    # ``"feature_test"``), so their rows are already in `rows`.
    emission_rows = [
        _emission_row(entry, spectrum) for entry in emission_lines if entry.get("source") != "feature_test"
    ]
    if not is_glowing_gas:
        emission_rows = [row for row in emission_rows if row is None or not _repeats_a_stored_line(row, rows)]
    rows += [row for row in emission_rows if row is not None]
    table = _features_table(rows, p_value_method=_P_VALUE_METHOD)
    if limits is not None:
        table.meta["detection_label_limits"] = limits.model_dump(mode="json", by_alias=True)
    return table


# The registered quality fields of a spectrum, with the quality checkpoint and
# the metric name inside it that makes each one. The headline
# (`signal_to_noise`) is made from the propagated uncertainty instead, and
# `luminosity_class_uncertain` from the catalog comparison.
_CHECKPOINT_FIELDS: tuple[tuple[str, str, str], ...] = (
    ("raw_frame_dar_along_dispersion_angstrom", "raw_frame", "dar_along_dispersion_angstrom"),
    ("raw_frame_target_altitude_deg", "raw_frame", "target_altitude_degrees"),
    ("raw_frame_zero_order_saturated_fraction", "raw_frame", "zero_order_saturated_fraction"),
    ("valid_sample_fraction", "pre_processing", "valid_fraction"),
    ("sky_contamination_fraction", "raw_frame", "contaminated_sky_fraction"),
    ("zero_order_saturated_fraction", "pre_processing", "zero_order_saturated_fraction"),
    ("resolution_measured", "pre_processing", "resolution_measured"),
    ("classification_rms", "processing", "classification_rms"),
    ("rms_gap_to_next_class", "processing", "rms_gap_to_next_class"),
    ("synthetic_colour_measured", "processing", "synthetic_colour_measured"),
    ("second_order_risky_fraction", "processing", "second_order_risky_fraction"),
    ("catalog_type_steps_apart", "post_processing", "catalog_type_steps_apart"),
    ("rms_gap_to_second_best", "post_processing", "rms_gap_to_second_best"),
    ("colour_difference_mag", "post_processing", "colour_difference_mag"),
    ("gaia_xp_residual_rms_fraction", "post_processing", "gaia_xp_residual_rms_fraction"),
    (
        "gaia_xp_slope_percent_per_kiloangstrom",
        "post_processing",
        "gaia_xp_slope_percent_per_1000_angstrom",
    ),
    ("gaia_xp_wavelength_shift_angstrom", "post_processing", "gaia_xp_wavelength_shift_angstrom"),
    # The post-hoc estimate (from the finished spectrum's own scatter). The
    # low-signal flag and the cuts of the run read this number, so its
    # entry carries the check they ran.
    ("signal_to_noise_post_hoc", "pre_processing", "signal_to_noise"),
)

_NOT_MEASURED_REASON = "The check could not measure it for this spectrum."


def _entry_from_metric(metric: StageQualityMetric, job_id: str) -> QualityEntry:
    """Turn one checkpoint metric into a quality entry.

    Parameters
    ----------
    metric : `StageQualityMetric`
        The checkpoint's metric.
    job_id : `str`
        The job that made the value.

    Returns
    -------
    entry : `QualityEntry`
        The entry. A metric with no value is ``not_measured`` and carries the
        metric's note as its reason.
    """
    outcome = None if metric.passed is None else GateStatus.PASSED if metric.passed else GateStatus.FAILED
    if metric.value is None:
        return QualityEntry(
            unit=metric.unit,
            status=MeasurementStatus.NOT_MEASURED,
            reason=metric.note or _NOT_MEASURED_REASON,
            job_id=job_id,
        )
    return QualityEntry(
        value=metric.value,
        unit=metric.unit,
        status=MeasurementStatus.MEASURED,
        check_outcome=outcome,
        job_id=job_id,
    )


def _poor_fit_limit(metric: StageQualityMetric) -> QualityLimit:
    """Describe the spectrum's own poor-match limit for its quality entry.

    Parameters
    ----------
    metric : `StageQualityMetric`
        The ``classification_rms`` metric, which has a limit.

    Returns
    -------
    limit : `QualityLimit`
        The limit, `POOR_FIT_FACTOR` times the expected RMS of this spectrum
        (`FIT_RMS_FLOOR` and its noise added in quadrature). It differs from
        one spectrum to the next because the noise does.
    """
    return QualityLimit(
        value=metric.limit,
        unit=metric.unit,
        tier=LimitTier.TUNED_PARAMETER,
        derivation=(
            "POOR_FIT_FACTOR times the expected RMS: FIT_RMS_FLOOR and this spectrum's noise added in "
            "quadrature. A noisier spectrum has a higher limit."
        ),
        registerEntry=POOR_FIT_FACTOR.register_entry,
    )


def build_spectrum_quality(
    checkpoints: Sequence[StageQualityCheckpoint],
    *,
    job_id: str,
    signal_to_noise: float | None,
    signal_to_noise_assumptions: str = "",
    catalog_comparison: CatalogComparison | None = None,
    gaia_xp_comparison: GaiaXpComparison | None = None,
) -> StellarSpectrumQuality:
    """Make the quality group of one spectrum.

    Each registered field takes the value of the checkpoint metric that makes
    it. The headline, the signal-to-noise ratio, is the median over one
    resolution element worked out from the propagated uncertainty of the
    spectrum (its error bars). Its check outcome compares that value with
    `MINIMUM_PROPAGATED_SIGNAL_TO_NOISE`, a limit on the same scale, so it
    describes the headline value. The pipeline's
    gates (no classification below the limit, no feature analysis below the
    feature cut) and the ``low_signal_to_noise`` flag read the other number,
    the post-hoc estimate from the spectrum's own scatter; it is recorded as
    the separate ``signal_to_noise_post_hoc`` entry with its own check. The
    headline is ``assumed`` when the gain or the read noise behind the error
    bars was assumed.

    Parameters
    ----------
    checkpoints : `~collections.abc.Sequence` [`StageQualityCheckpoint`]
        The four quality checkpoints of the spectrum.
    job_id : `str`
        The job that made the spectrum.
    signal_to_noise : `float` or `None`
        The headline value, from the propagated uncertainty. The post-hoc
        estimate comes from the checkpoints.
    signal_to_noise_assumptions : `str`, optional
        The assumptions behind the error bars (an assumed gain or read
        noise), in words. A non-empty text makes the entry ``assumed``.
    catalog_comparison : `CatalogComparison`, optional
        Our type and color next to the catalog's.
    gaia_xp_comparison : `GaiaXpComparison`, optional
        The comparison with the Gaia XP spectrum.

    Returns
    -------
    quality : `StellarSpectrumQuality`
        The group. A metric no checkpoint reported stays `None`.
    """
    metrics = {
        (checkpoint.stage, metric.name): metric for checkpoint in checkpoints for metric in checkpoint.metrics
    }
    fields: dict[str, Any] = {}
    for field_name, stage, metric_name in _CHECKPOINT_FIELDS:
        metric = metrics.get((stage, metric_name))
        if metric is not None:
            fields[field_name] = _entry_from_metric(metric, job_id)
            if field_name == "classification_rms" and metric.limit is not None:
                fields[field_name] = fields[field_name].model_copy(update={"limit": _poor_fit_limit(metric)})
    if signal_to_noise is not None and math.isfinite(signal_to_noise):
        # The check runs on the headline value itself, against a limit on the
        # same (propagated) scale: the post-hoc limit times the ratio between
        # the two estimates (a design estimate, to be measured).
        parameter = MINIMUM_PROPAGATED_SIGNAL_TO_NOISE
        resolved = resolve(parameter)
        limit = QualityLimit.from_parameter(
            parameter,
            resolved,
            status=parameter.status.value if parameter.status is not None else None,
            derivation=(
                "The post-hoc limit of 7 times the ratio of about 5 between the propagated and the "
                "post-hoc estimates (SPE-09); a design estimate, to be measured."
            ),
        )
        outcome = GateStatus.PASSED if signal_to_noise >= float(resolved.value) else GateStatus.FAILED
        is_assumed = bool(signal_to_noise_assumptions)
        fields["signal_to_noise"] = QualityEntry(
            value=signal_to_noise,
            status=MeasurementStatus.ASSUMED if is_assumed else MeasurementStatus.MEASURED,
            reason=signal_to_noise_assumptions,
            check_outcome=outcome,
            limit=limit,
            job_id=job_id,
        )
    if catalog_comparison is not None:
        fields["luminosity_class_uncertain"] = QualityEntry(
            value=1.0 if catalog_comparison.is_luminosity_class_uncertain else 0.0,
            status=MeasurementStatus.MEASURED,
            reason=catalog_comparison.luminosity_class_note,
            job_id=job_id,
        )
    return StellarSpectrumQuality(
        catalog_comparison=catalog_comparison, gaia_xp_comparison=gaia_xp_comparison, **fields
    )


def extra_trail_arrays(
    count: int,
    *,
    trail_centerline_px: Sequence[float] | None,
    trail_width_px: Sequence[float] | None,
    second_order_blue_to_red_ratio: Sequence[float] | None,
    neighbor_wing_fraction: Sequence[float] | None,
    extracted_flux: Sequence[float] | None = None,
    quantum_efficiency_corrected_flux: Sequence[float] | None = None,
    extracted_flux_err: Sequence[float] | None = None,
) -> dict[str, np.ndarray]:
    """Gather the arrays along the trail that the spectrum's FITS file keeps.

    Parameters
    ----------
    count : `int`
        The number of samples of the spectrum.
    trail_centerline_px, trail_width_px : `~collections.abc.Sequence`, optional
        The trail's center line and width along it, one value per sample.
    second_order_blue_to_red_ratio : `~collections.abc.Sequence`, optional
        The second-order warning ratio, one value per sample.
    neighbor_wing_fraction : `~collections.abc.Sequence`, optional
        The share of light taken out as a neighbor's wing, one value per
        sample. An array that is missing or has another length is left out.
    extracted_flux : `~collections.abc.Sequence`, optional
        The brightness as extracted from the image, before any correction.
    quantum_efficiency_corrected_flux : `~collections.abc.Sequence`, optional
        The brightness after the quantum-efficiency correction and before the
        instrument response. The response tuner re-derives the response from
        it, and the stored spectrum keeps no other copy of it.
    extracted_flux_err : `~collections.abc.Sequence`, optional
        The 1-sigma error of each `extracted_flux` value, as extracted. The
        stored errors belong to the corrected flux and are NaN where the
        instrument response is not defined, so this copy lets a later
        re-analysis weight the wavelength zero-point fit exactly as the
        pipeline did, over the whole spectrum.

    Returns
    -------
    arrays : `dict` [`str`, `numpy.ndarray`]
        The arrays by their FITS column name (``TRAIL_Y``, ``TRAIL_WIDTH``,
        ``ORDER2_RATIO``, ``WING_FRACTION``, ``RAW_FLUX``, ``QE_FLUX`` and
        ``RAW_FLUX_ERR``).
        All are private to the library.
    """
    named = (
        ("TRAIL_Y", trail_centerline_px),
        ("TRAIL_WIDTH", trail_width_px),
        ("ORDER2_RATIO", second_order_blue_to_red_ratio),
        ("WING_FRACTION", neighbor_wing_fraction),
        ("RAW_FLUX", extracted_flux),
        ("QE_FLUX", quantum_efficiency_corrected_flux),
        ("RAW_FLUX_ERR", extracted_flux_err),
    )
    return {
        name: np.asarray(values, dtype=float)
        for name, values in named
        if values is not None and len(values) == count
    }
