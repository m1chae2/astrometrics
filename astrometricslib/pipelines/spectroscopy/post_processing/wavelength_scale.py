"""Rolls the wavelength zero points of a run up into one scatter figure.

Each spectrum measures its own wavelength zero-point offset in
pre-processing (see `pre_processing.wavelength_zero_point`). A single offset
says how far one spectrum's wavelength scale was off. The spread of the
offsets across a run says whether the scale can be trusted at all: if the
zero-order image of many stars is badly placed, the run's wavelengths
disagree from star to star.

This module reads those numbers back out of each spectrum's pre-processing
checkpoint, either as checkpoint objects or as plain dictionaries. It
builds a `WavelengthScaleSummary` and the run-level gate `wavelength_scale`.

Only offsets that the pipeline was sure enough to apply count. An offset that
was measured but not applied (one line, or lines that disagree) is not a
reliable number, and counting it in full made a run of faint spectra look as if
its wavelength scale were wrong. Applied offsets that sit far from the others
are clipped. Both groups are named in the gate's detail, so no warning is lost.
"""

import math
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import numpy as np
from astropy.stats import mad_std, sigma_clip
from scipy.stats import chi2

from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.run_bases import factor_for
from astrometricslib.models.quality.gate_result import GateResult, failed_gate, passed_gate, unchecked_gate
from astrometricslib.models.quality.spectroscopy_quality import StageQualityCheckpoint
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    RunBasis,
    TunedParameter,
)
from astrometricslib.models.wavelength_scale import WavelengthScaleSummary
from astrometricslib.pipelines.spectroscopy.pre_processing.wavelength_zero_point import (
    AGREEMENT_MINIMUM_P_VALUE,
)

WAVELENGTH_SCALE_GATE_NAME = "wavelength_scale"

# The largest RMS of the offsets left after correction, in Angstroms, before
# the gate fails: one pixel of dispersion. The camera setup covers 11.0 to 11.4
# A per pixel (see `spectral_resolution`). A designed limit, not a measured
# one: a scale that is off by more than one pixel puts a line in the wrong
# sample.
# It stands for about one pixel of dispersion in wavelength (11 on the
# reference setup, 0.97 × the dispersion), so it follows the dispersion the
# run measures.
WAVELENGTH_SCALE_LIMIT_ANGSTROM = TunedParameter(
    name="spectroscopy.wavelength_scale_limit_angstrom",
    default=factor_for(11.0, RunBasis.DISPERSION_ANGSTROM_PER_PX),
    unit="× dispersion",
    description="The largest RMS of the wavelength offsets left after correction before the gate fails.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.DETERMINED_EACH_RUN,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-D12",
    basis=RunBasis.DISPERSION_ANGSTROM_PER_PX,
    reference_value=11.0,
)

# The fewest spectra with a measured offset needed before the gate judges the
# run. The RMS of one or two numbers says nothing about scatter.
MINIMUM_SPECTRA_FOR_WAVELENGTH_SCALE = TunedParameter(
    name="spectroscopy.minimum_spectra_for_wavelength_scale",
    default=3,
    unit="count",
    description="The fewest spectra with a measured offset needed before the gate judges the run.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D12",
)

# How far an applied offset may lie from the run's other offsets, in robust
# standard deviations (the median absolute deviation scaled to a standard
# deviation), before it is clipped as an outlier. The robust spread is never
# taken below the typical offset error, so a run whose offsets all agree does
# not clip its own noise. A designed value: 3 clips about 1 in 400 of a normal
# spread. Not tuned on data.
WAVELENGTH_SCALE_CLIP_SIGMAS = TunedParameter(
    name="spectroscopy.wavelength_scale_clip_sigmas",
    default=3.0,
    unit="sigma",
    description="How far an applied offset may lie from the run's others before it is clipped.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D12",
)

_OFFSET_METRIC = "wavelength_zero_point_offset_angstrom"
_SIGNED_OFFSET_METRIC = "wavelength_zero_point_signed_offset_angstrom"
_UNCERTAINTY_METRIC = "wavelength_zero_point_uncertainty_angstrom"
_APPLIED_METRIC = "wavelength_zero_point_applied"
_SATURATION_METRIC = "zero_order_saturated_fraction"
_FROM_NEIGHBORS_METRIC = "wavelength_zero_point_from_neighbors"


def _pre_processing_values(
    row: Iterable[StageQualityCheckpoint | Mapping[str, Any]],
) -> dict[str, float | None] | None:
    """Read the metric values from one spectrum's pre-processing checkpoint.

    Parameters
    ----------
    row : `Iterable`
        One spectrum's checkpoints, as `StageQualityCheckpoint` objects or as
        the dictionaries from `stage_quality_rows`.

    Returns
    -------
    values : `dict` [`str`, `float` or `None`] or `None`
        The value of each metric by name, or `None` when the row has no
        pre-processing checkpoint.
    """
    for entry in row:
        checkpoint = (
            entry
            if isinstance(entry, StageQualityCheckpoint)
            else StageQualityCheckpoint.model_validate(entry)
        )
        if checkpoint.stage == "pre_processing":
            return {metric.name: metric.value for metric in checkpoint.metrics}
    return None


def _correlation(first: list[float], second: list[float]) -> float | None:
    """Give the Pearson correlation of two lists, if it is defined.

    This is a diagnostic, not a test. With three pairs (the smallest number
    allowed) a correlation is near +1 or -1 by chance about a third of the
    time, and no significance is attached to it.

    Parameters
    ----------
    first : `list` [`float`]
        The first variable.
    second : `list` [`float`]
        The second variable, the same length.

    Returns
    -------
    correlation : `float` or `None`
        The correlation, from -1 to 1. `None` when there are fewer than three
        pairs or either list is constant.
    """
    if len(first) < resolve(MINIMUM_SPECTRA_FOR_WAVELENGTH_SCALE).value:
        return None
    first_values = np.asarray(first, dtype=float)
    second_values = np.asarray(second, dtype=float)
    if np.ptp(first_values) <= 0.0 or np.ptp(second_values) <= 0.0:
        return None
    return float(np.corrcoef(first_values, second_values)[0, 1])


def _clip_outliers(offsets: np.ndarray, uncertainties: np.ndarray) -> np.ndarray:
    """Find the offsets that lie far from the others.

    Parameters
    ----------
    offsets : `numpy.ndarray`
        The spectra's signed offsets, in Angstroms.
    uncertainties : `numpy.ndarray`
        The errors of those offsets, in Angstroms.

    Returns
    -------
    is_outlier : `numpy.ndarray`
        `True` for each offset to clip. Nothing is clipped when there are
        fewer than twice `MINIMUM_SPECTRA_FOR_WAVELENGTH_SCALE` offsets: a
        robust spread from fewer is too uncertain to call one an outlier.
    """
    if offsets.size < 2 * resolve(MINIMUM_SPECTRA_FOR_WAVELENGTH_SCALE).value:
        return np.zeros(offsets.shape, dtype=bool)
    spread_floor = float(np.median(uncertainties))
    clipped = sigma_clip(
        offsets,
        sigma=resolve(WAVELENGTH_SCALE_CLIP_SIGMAS).value,
        cenfunc="median",
        stdfunc=lambda values, axis=None, **_: max(float(mad_std(values, axis=axis)), spread_floor),
    )
    return np.asarray(np.ma.getmaskarray(clipped))


def summarize_wavelength_scale(
    rows: Iterable[Iterable[StageQualityCheckpoint | Mapping[str, Any]]],
    labels: Sequence[str] | None = None,
) -> WavelengthScaleSummary | None:
    """Summarize the wavelength zero points of a run's spectra.

    Only spectra whose offset the pipeline applied count, less the outliers
    (clipped with `astropy.stats.sigma_clip` around the median, using the
    median absolute deviation as the spread). For each one the "before" value
    is the size of its offset, and the "after" value is its offset's
    uncertainty: a correction cannot be more exact than the measurement behind
    it. A spectrum whose offset was borrowed from its neighbors is left out
    (it is not its own measurement). A spectrum whose offset was measured but
    not applied is not reliable enough to count; it is named in
    `unapplied_names`.

    The consistency p-value tests the kept offsets against their errors: the
    weighted chi-square of the offsets about their weighted mean, with one
    degree of freedom less than the number of spectra.

    The correlation is between a spectrum's absolute offset and its zero-order
    saturated fraction. The absolute value is used because saturation can
    pull the centre of the zero order either way, so signed offsets would
    cancel.

    Parameters
    ----------
    rows : `Iterable` [`Iterable`]
        One entry per spectrum, each holding that spectrum's checkpoints (see
        `summarize_stage_quality`).
    labels : `Sequence` [`str`], optional
        The name of each spectrum, in the order of ``rows``. Spectra are
        called "spectrum 1", "spectrum 2" and so on when it is not given.

    Returns
    -------
    summary : `WavelengthScaleSummary` or `None`
        The summary, or `None` when no spectrum has a measured offset.
    """
    measured: list[tuple[str, float, float | None, bool, float | None]] = []
    for index, row in enumerate(rows):
        values = _pre_processing_values(row)
        offset_value = None if values is None else values.get(_OFFSET_METRIC)
        if values is None or offset_value is None:
            continue
        if values.get(_FROM_NEIGHBORS_METRIC):
            # Borrowed from the other stars: not this star's own measurement.
            continue
        signed = values.get(_SIGNED_OFFSET_METRIC)
        label = labels[index] if labels is not None and index < len(labels) else f"spectrum {index + 1}"
        measured.append((
            label,
            float(offset_value if signed is None else signed),
            values.get(_UNCERTAINTY_METRIC),
            bool(values.get(_APPLIED_METRIC)),
            values.get(_SATURATION_METRIC),
        ))
    if not measured:
        return None
    reliable = [entry for entry in measured if entry[3] and entry[2]]
    unapplied_names = [entry[0] for entry in measured if entry not in reliable]
    offsets = np.array([entry[1] for entry in reliable], dtype=float)
    errors = np.array([float(entry[2]) for entry in reliable], dtype=float)
    is_outlier = _clip_outliers(offsets, errors) if reliable else np.zeros(0, dtype=bool)
    kept = [entry for entry, outlier in zip(reliable, is_outlier, strict=True) if not outlier]
    clipped_names = [entry[0] for entry, outlier in zip(reliable, is_outlier, strict=True) if outlier]
    kept_offsets = offsets[~is_outlier]
    kept_errors = errors[~is_outlier]
    p_value = None
    if kept_offsets.size >= 2:
        weights = 1.0 / kept_errors**2
        mean = float(np.sum(weights * kept_offsets) / np.sum(weights))
        p_value = float(
            chi2.sf(float(np.sum(((kept_offsets - mean) / kept_errors) ** 2)), kept_offsets.size - 1)
        )
    pairs = [(abs(entry[1]), float(entry[4])) for entry in kept if entry[4] is not None]
    return WavelengthScaleSummary(
        spectrum_count=len(kept),
        applied_count=len(reliable),
        measured_count=len(measured),
        rms_before_correction_angstrom=math.sqrt(float(np.mean(np.square(kept_offsets)))) if kept else 0.0,
        rms_after_correction_angstrom=math.sqrt(float(np.mean(np.square(kept_errors)))) if kept else 0.0,
        offset_saturation_correlation=_correlation([pair[0] for pair in pairs], [pair[1] for pair in pairs]),
        correlation_spectrum_count=len(pairs),
        consistency_p_value=p_value,
        unapplied_names=unapplied_names,
        clipped_names=clipped_names,
    )


def _name_list(names: list[str]) -> str:
    """Write the first few names of a group of spectra.

    Parameters
    ----------
    names : `list` [`str`]
        The spectra's names. The first five are written out.

    Returns
    -------
    text : `str`
        The count and the first names, for example ``3 (A, B, C)``.
    """
    # Only the first five are spelled out; the summary keeps every name.
    shown = ", ".join(names[:5])
    more = f" and {len(names) - 5} more" if len(names) > 5 else ""
    return f"{len(names)} ({shown}{more})"


def _left_out_text(summary: WavelengthScaleSummary) -> str:
    """Describe the spectra the numbers do not include, so no warning is lost.

    Parameters
    ----------
    summary : `WavelengthScaleSummary`
        The run's summary.

    Returns
    -------
    text : `str`
        Empty when every measured spectrum counted. Otherwise a sentence
        naming the spectra whose offset was not applied and those clipped.
    """
    parts = []
    if summary.unapplied_names:
        parts.append(
            "left out, offset measured but not reliable enough to apply: "
            + _name_list(summary.unapplied_names)
        )
    if summary.clipped_names:
        parts.append(f"clipped as outliers: {_name_list(summary.clipped_names)}")
    return "; ".join(parts)


def wavelength_scale_gate(summary: WavelengthScaleSummary | None) -> GateResult:
    """Build the run-level gate on the wavelength-scale scatter.

    Parameters
    ----------
    summary : `WavelengthScaleSummary` or `None`
        The run's summary from `summarize_wavelength_scale`.

    Returns
    -------
    gate : `GateResult`
        ``failed`` when the RMS after correction is over
        `WAVELENGTH_SCALE_LIMIT_ANGSTROM`, ``not_checked`` when fewer than
        `MINIMUM_SPECTRA_FOR_WAVELENGTH_SCALE` spectra had an applied offset
        left after clipping, and ``passed`` otherwise. The detail names the
        spectra left out or clipped.
    """
    source = (
        f"RMS of the offset errors left after correction, over the spectra whose offset was applied "
        f"(outliers clipped), at most {resolve(WAVELENGTH_SCALE_LIMIT_ANGSTROM).value:g} "
        f"A (one pixel of dispersion; designed, not measured)"
    )
    left_out = "" if summary is None else _left_out_text(summary)
    if summary is None or summary.spectrum_count < resolve(MINIMUM_SPECTRA_FOR_WAVELENGTH_SCALE).value:
        found = 0 if summary is None else summary.spectrum_count
        return unchecked_gate(
            WAVELENGTH_SCALE_GATE_NAME,
            f"only {found} spectrum(s) had an applied wavelength offset; "
            f"at least {resolve(MINIMUM_SPECTRA_FOR_WAVELENGTH_SCALE).value} are needed"
            + (f"; {left_out}" if left_out else ""),
            source,
        )
    detail = (
        f"RMS {summary.rms_before_correction_angstrom:.1f} A before and "
        f"{summary.rms_after_correction_angstrom:.1f} A after correction over "
        f"{summary.spectrum_count} spectra with an applied offset "
        f"({summary.measured_count} had an offset measured)"
    )
    if (
        summary.consistency_p_value is not None
        and summary.consistency_p_value < resolve(AGREEMENT_MINIMUM_P_VALUE).value
    ):
        detail += (
            f"; the offsets differ by more than their errors allow (p = {summary.consistency_p_value:.3g}), "
            "so the spectra's zero points scatter"
        )
    if left_out:
        detail += f"; {left_out}"
    if summary.rms_after_correction_angstrom > resolve(WAVELENGTH_SCALE_LIMIT_ANGSTROM).value:
        return failed_gate(
            WAVELENGTH_SCALE_GATE_NAME,
            "the wavelength scale scatters between spectra: " + detail,
            summary.rms_after_correction_angstrom,
            resolve(WAVELENGTH_SCALE_LIMIT_ANGSTROM).value,
            source,
        )
    return passed_gate(
        WAVELENGTH_SCALE_GATE_NAME,
        summary.rms_after_correction_angstrom,
        resolve(WAVELENGTH_SCALE_LIMIT_ANGSTROM).value,
        source,
        detail,
    )
