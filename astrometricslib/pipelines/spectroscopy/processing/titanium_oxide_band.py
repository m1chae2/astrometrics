"""Measures the broad titanium oxide band of cool stars near 6230 Angstroms.

Titanium oxide is a molecule. It survives only in the cool outer layers of
late K and M stars, where its bands remove whole stretches of red light
(OpenStax, Astronomy 2e, section 17.3 "The Spectra of Stars (and Brown
Dwarfs)"). A band is several times wider than a line, so the dip test of
`spectral_feature_detector`, which reads the continuum just beside a line,
finds its own band there and measures almost nothing.

This module uses a published index instead, the Lick index TiO2 (the second
titanium oxide index, not the compound titanium dioxide). It compares the
mean brightness in one band with a straight line drawn between the mean
brightnesses of two side windows, which are placed clear of the band. The
index is measured on the response-corrected brightness. It uses no catalog
value and no spectral type: the limits below are fixed numbers.

The index does two things. It gives the "Titanium oxide band (6231)" row of
the features table, and it says when a spectrum typed M clearly lacks the
band (`is_band_missing_for_m_type`), which makes that type doubtful. It never
chooses or changes a type.

specutils (2.x) measures equivalent widths, but it has no index with a
continuum drawn between two window means, and its errors take the samples as
independent. The few lines here use the covariance of neighboring samples.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.intensity_variance import noise_covariance
from astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector import (
    FLAG_CONTINUUM_NOT_MEASURABLE,
    FLAG_DEPTH_OUTSIDE_RANGE,
    FLAG_SAMPLES_BLANKED,
    KIND_BAND,
    VERDICT_DETECTED,
    VERDICT_NOT_COVERED,
    VERDICT_NOT_DETECTED,
    VERDICT_NOT_MEASURABLE,
)

# The windows of the Lick index TiO2, in Angstroms, in air, as this pipeline's
# wavelengths are. Source: Trager et al. 1998, ApJS 116, 1, Table 2, the same
# numbers as Worthey's index table
# (http://astro.wsu.edu/worthey/html/index.table.html). The index was defined
# by Worthey et al. 1994, ApJS 94, 687; the 1998 paper corrected its
# wavelengths by 1.75 A, and the corrected ones are used here.
TITANIUM_OXIDE_BAND_WINDOW_ANGSTROM = (6189.625, 6272.125)
TITANIUM_OXIDE_BLUE_SIDE_WINDOW_ANGSTROM = (6066.625, 6141.625)
TITANIUM_OXIDE_RED_SIDE_WINDOW_ANGSTROM = (6372.625, 6415.125)

TITANIUM_OXIDE_BAND_CENTER_ANGSTROM = sum(TITANIUM_OXIDE_BAND_WINDOW_ANGSTROM) / 2.0
TITANIUM_OXIDE_BAND_NAME = "Titanium oxide band (6231)"

# Why the band has no depth, besides the flags of the feature test.
FLAG_NO_RESPONSE_CORRECTION = "no_response_correction"
FLAG_NO_SAMPLE_ERRORS = "no_sample_errors"

# The limits below were measured 2026-12-22 on 952 stored spectra of 15
# fields, all from one camera and grating, at a signal-to-noise of 7 or more.
# 279 of them had a measurable index and a catalog subtype, which only judged
# the result. With each field judged by limits from the other fields, the band
# was found in 0 of 152 B to F stars, 1 of 54 G stars, 7 of 53 K stars, 3 of 6
# M0 and M1 stars and 13 of 14 M2 to M5 stars. It rests on 20 M stars, so
# every limit is only partly measured.
_EVIDENCE = (
    "952 stored spectra of 15 targets (20 catalog M stars), ZWO ASI 533MM Pro with Star Analyzer 200",
    "2026-12-22",
)

# What a star with no titanium oxide shows. The index is not zero in hot
# stars: the slope of the spectrum bends a little between the side windows,
# and the instrument's own ripple adds a scatter that no error bar holds.
# Both are read on the 62 B to F stars with a signal-to-noise of 25 or more:
# the median index, and the scatter from the median absolute deviation. With
# one field left out they stay within 0.014 to 0.016 and 0.013 to 0.017.
HOT_STAR_TITANIUM_OXIDE_DEPTH = TunedParameter(
    name="spectroscopy.hot_star_titanium_oxide_depth",
    default=0.0152,
    unit="fraction",
    description="The titanium oxide index of a star too hot for titanium oxide.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-24",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=_EVIDENCE,
)
HOT_STAR_TITANIUM_OXIDE_SCATTER = TunedParameter(
    name="spectroscopy.hot_star_titanium_oxide_scatter",
    default=0.015,
    unit="fraction",
    description="How much the titanium oxide index varies between hot stars, beyond their error bars.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-24",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=_EVIDENCE,
)
# A published index is not calibrated like the line tests, whose limits come
# from control positions in the same spectrum, so its limit is a plain number
# of sigma. See the evidence note above for what it finds.
TITANIUM_OXIDE_DETECTED_SIGNIFICANCE = TunedParameter(
    name="spectroscopy.titanium_oxide_detected_significance",
    default=3.0,
    unit="sigma",
    description="How far above a hot star's index the titanium oxide band must stand to be detected.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-24",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=_EVIDENCE,
)
# The index that best separates K stars from M stars. Titanium oxide shows
# weakly in late K stars and strongly from about M0 on. The border makes the
# share of K stars above it plus the share of M stars below it smallest, on
# stars with a signal-to-noise of 15 or more. It stays within 0.150 to 0.161
# with one field left out.
K_TO_M_TITANIUM_OXIDE_DEPTH = TunedParameter(
    name="spectroscopy.k_to_m_titanium_oxide_depth",
    default=0.153,
    unit="fraction",
    description="The titanium oxide index at the border between K and M stars.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-24",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=_EVIDENCE,
)
# At 2 sigma, none of the 18 catalog M stars that the reference match calls M
# became doubtful, and 10 of the 17 stars it wrongly calls M did.
TITANIUM_OXIDE_MISSING_SIGNIFICANCE = TunedParameter(
    name="spectroscopy.titanium_oxide_missing_significance",
    default=2.0,
    unit="sigma",
    description="How far below the K to M border the index must lie to make a type M doubtful.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-24",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=_EVIDENCE,
)
# A window that has lost more samples than this (another star's light was in
# the box, so the stretch is blank) no longer gives the mean the index is
# defined by. The study of 2026-12-22 used the same number.
MINIMUM_TITANIUM_OXIDE_WINDOW_COVERAGE = TunedParameter(
    name="spectroscopy.minimum_titanium_oxide_window_coverage",
    default=0.7,
    unit="fraction",
    description="The share of each titanium oxide window that must hold good samples.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-24",
)


@dataclass(frozen=True)
class TitaniumOxideIndex:
    """The titanium oxide index of one spectrum.

    Attributes
    ----------
    verdict : `str`
        `VERDICT_NOT_COVERED` when the spectrum does not reach a window,
        `VERDICT_NOT_MEASURABLE` when it does but gives no index, otherwise
        `VERDICT_DETECTED` or `VERDICT_NOT_DETECTED`.
    flags : `tuple` [`str`]
        Why the index is not measurable; empty otherwise.
    depth : `float` or `None`
        The share of the light the band takes: 1 minus the band's mean
        brightness over the level between the side windows. Below 0 when the
        band stands above that level.
    depth_uncertainty : `float` or `None`
        The 1-sigma error of `depth` from the samples' errors.
    significance : `float` or `None`
        How far `depth` stands above a hot star's, in sigma. Sigma holds the
        error of `depth` and the scatter between hot stars.
    """

    verdict: str
    flags: tuple[str, ...] = ()
    depth: float | None = None
    depth_uncertainty: float | None = None
    significance: float | None = None


def _window_weights(wavelength_angstrom: np.ndarray, window_angstrom: tuple[float, float]) -> np.ndarray:
    """Give each sample's share of a window.

    A sample stands for the stretch halfway to its neighbors. A sample at the
    edge of the window counts for the part of its stretch that lies inside.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The wavelengths of all samples, sorted, in Angstroms.
    window_angstrom : `tuple` [`float`, `float`]
        The window's edges, in Angstroms.

    Returns
    -------
    weights : `numpy.ndarray`
        The share of the window each sample covers. They add up to 1 when the
        samples cover the whole window.
    """
    middles = (wavelength_angstrom[1:] + wavelength_angstrom[:-1]) / 2.0
    edges = np.concatenate([
        [1.5 * wavelength_angstrom[0] - 0.5 * wavelength_angstrom[1]],
        middles,
        [1.5 * wavelength_angstrom[-1] - 0.5 * wavelength_angstrom[-2]],
    ])
    low, high = window_angstrom
    inside = np.minimum(edges[1:], high) - np.maximum(edges[:-1], low)
    return np.clip(inside, 0.0, None) / (high - low)


def measure_titanium_oxide_index(
    wavelength_angstrom: np.ndarray,
    response_corrected_intensity: np.ndarray | None,
    errors: np.ndarray | None,
    sample_correlation: Sequence[float] = (),
) -> TitaniumOxideIndex:
    """Measure the titanium oxide index and test it against a hot star's.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The wavelengths in air, in Angstroms, in increasing order.
    response_corrected_intensity : `numpy.ndarray` or `None`
        The brightness with the instrument's response removed; not-a-number
        where a sample is blank. `None` when the response is not known.
    errors : `numpy.ndarray` or `None`
        The 1-sigma error of each brightness. Without it the index is not
        measurable, because nothing says how sure it is.
    sample_correlation : `Sequence` [`float`], optional
        The correlation of the noise of samples 1, 2, ... apart (see
        `intensity_variance.noise_covariance`).

    Returns
    -------
    index : `TitaniumOxideIndex`
        The index with its error and verdict, or the reason there is none.
    """
    if response_corrected_intensity is None:
        return TitaniumOxideIndex(VERDICT_NOT_MEASURABLE, (FLAG_NO_RESPONSE_CORRECTION,))
    wavelength = np.asarray(wavelength_angstrom, dtype=float)
    on_scale = np.isfinite(wavelength)
    wavelength = wavelength[on_scale]
    values = np.asarray(response_corrected_intensity, dtype=float)[on_scale]
    if not np.isfinite(values).any() or wavelength.size < 2:
        return TitaniumOxideIndex(VERDICT_NOT_COVERED)
    if errors is None:
        return TitaniumOxideIndex(VERDICT_NOT_MEASURABLE, (FLAG_NO_SAMPLE_ERRORS,))
    sigma = np.asarray(errors, dtype=float)[on_scale]
    is_reached = np.isfinite(values)
    is_good = is_reached & np.isfinite(sigma) & (sigma >= 0)

    windows = (
        TITANIUM_OXIDE_BAND_WINDOW_ANGSTROM,
        TITANIUM_OXIDE_BLUE_SIDE_WINDOW_ANGSTROM,
        TITANIUM_OXIDE_RED_SIDE_WINDOW_ANGSTROM,
    )
    weights = np.array([np.where(is_good, _window_weights(wavelength, window), 0.0) for window in windows])
    coverage = weights.sum(axis=1)
    if (coverage < resolve(MINIMUM_TITANIUM_OXIDE_WINDOW_COVERAGE).value).any():
        first, last = wavelength[is_reached][[0, -1]]
        if first > min(low for low, _ in windows) or last < max(high for _, high in windows):
            return TitaniumOxideIndex(VERDICT_NOT_COVERED)
        return TitaniumOxideIndex(VERDICT_NOT_MEASURABLE, (FLAG_SAMPLES_BLANKED,))
    weights /= coverage[:, None]
    band_weights, blue_weights, red_weights = weights

    # The level under the band: the line between the two side means, read at
    # the band's center.
    blue_center, red_center = (sum(window) / 2.0 for window in windows[1:])
    red_share = (TITANIUM_OXIDE_BAND_CENTER_ANGSTROM - blue_center) / (red_center - blue_center)
    level_weights = (1.0 - red_share) * blue_weights + red_share * red_weights
    filled = np.where(is_good, values, 0.0)
    band_mean, level = float(band_weights @ filled), float(level_weights @ filled)
    if level <= 0:
        return TitaniumOxideIndex(VERDICT_NOT_MEASURABLE, (FLAG_CONTINUUM_NOT_MEASURABLE,))
    depth = 1.0 - band_mean / level

    # The change of the depth with each sample, then the samples' covariance.
    sensitivity = band_mean * level_weights / level**2 - band_weights / level
    used = np.flatnonzero(sensitivity)
    covariance = noise_covariance(sigma[used], used, sample_correlation)
    uncertainty = math.sqrt(max(float(sensitivity[used] @ covariance @ sensitivity[used]), 0.0))
    if depth > 1.0:
        return TitaniumOxideIndex(
            VERDICT_NOT_MEASURABLE, (FLAG_DEPTH_OUTSIDE_RANGE,), depth, uncertainty, None
        )
    significance = (depth - resolve(HOT_STAR_TITANIUM_OXIDE_DEPTH).value) / math.hypot(
        uncertainty, resolve(HOT_STAR_TITANIUM_OXIDE_SCATTER).value
    )
    is_detected = significance > resolve(TITANIUM_OXIDE_DETECTED_SIGNIFICANCE).value
    return TitaniumOxideIndex(
        VERDICT_DETECTED if is_detected else VERDICT_NOT_DETECTED, (), depth, uncertainty, significance
    )


def is_band_missing_for_m_type(index: TitaniumOxideIndex) -> bool:
    """Say whether the band is clearly too weak for an M star.

    Parameters
    ----------
    index : `TitaniumOxideIndex`
        The index of a spectrum whose best reference is an M star.

    Returns
    -------
    is_missing : `bool`
        `True` when the index lies at least
        `TITANIUM_OXIDE_MISSING_SIGNIFICANCE` of its own errors below the
        border between K and M stars. `False` when it does not, and when
        there is no index.
    """
    if index.significance is None or index.depth is None or index.depth_uncertainty is None:
        return False
    allowance = resolve(TITANIUM_OXIDE_MISSING_SIGNIFICANCE).value * index.depth_uncertainty
    return index.depth + allowance < resolve(K_TO_M_TITANIUM_OXIDE_DEPTH).value


def titanium_oxide_feature_entry(
    index: TitaniumOxideIndex, reference_index: TitaniumOxideIndex | None
) -> dict[str, object]:
    """Write the index as a row of the feature test's results.

    Parameters
    ----------
    index : `TitaniumOxideIndex`
        The index of the star's spectrum.
    reference_index : `TitaniumOxideIndex` or `None`
        The index of the best-fit reference, blurred like the spectrum, or
        `None` when the star has no type.

    Returns
    -------
    entry : `dict`
        An entry with the keys `detect_named_features` uses. It has no
        p-value (the limit is a number of sigma, not a false-alarm rate) and
        no equivalent width.
    """
    entry: dict[str, object] = {
        "feature": TITANIUM_OXIDE_BAND_NAME,
        "wavelength_angstrom": TITANIUM_OXIDE_BAND_CENTER_ANGSTROM,
        "verdict": index.verdict,
        "expected_by_best_fit": None,
    }
    if index.verdict == VERDICT_NOT_COVERED:
        return entry
    entry.update({"kind": KIND_BAND, "flags": list(index.flags), "blended_with": None})
    if index.depth is not None:
        entry.update({
            "measured_wavelength_angstrom": TITANIUM_OXIDE_BAND_CENTER_ANGSTROM,
            "depth": index.depth,
            "depth_uncertainty": index.depth_uncertainty,
            "significance": index.significance,
        })
    if reference_index is not None and reference_index.verdict in (VERDICT_DETECTED, VERDICT_NOT_DETECTED):
        entry["expected_by_best_fit"] = reference_index.verdict == VERDICT_DETECTED
    return entry
