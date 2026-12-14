"""Looks for named absorption features (dips) in a star's spectrum.

A slitless grating at amateur resolution (R~100-300, roughly 2-5 nm per
resolution element) can't resolve individual metal lines the way a lab
spectrograph can, but it can resolve broad, well-separated features --
the hydrogen Balmer series, the Ca II H&K blend, the Mg b and Na D
blends -- as a measurable dip against the surrounding continuum. This
module measures a dip at each feature's known wavelength and then asks
the question that matters: *how often would noise, or the ordinary
wiggles in this same spectrum, produce a dip this deep?*

That question is answered with control measurements. The same dip
measurement is repeated at many "control" wavelengths in this spectrum
where none of the named features live. Those controls show how much this
particular spectrum really wiggles: its noise level, its oversampling
(neighboring samples are not independent) and its real structure. The
spread of the control results sets the width of the noise, and the
p-value is the chance that noise of that width produces a dip at least as
significant as the real one, after allowing for the several centers tried
inside the search tolerance.

Each feature is also compared with the depth a star of the expected
spectral type should show (measured on the bundled reference spectra the
same way), so "expected but absent" and "present but unexpected" are
visible instead of every dip looking equally meaningful.

This is a heuristic detector, not a chemical-abundance measurement. The
verdicts say how surprising a dip is; they do not measure how much of an
element is present.
"""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import NamedTuple

import numpy as np
from scipy import stats
from scipy.ndimage import gaussian_filter1d

from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.run_bases import factor_for
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    RunBasis,
    TunedParameter,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import (
    FALLBACK_RESOLUTION_ELEMENT_ANGSTROM,
    ResolutionProfile,
    blur_sigma_in_samples,
    blur_to_resolution_profile,
)
from astrometricslib.pipelines.spectroscopy.processing.equivalent_width import (
    EquivalentWidthMeasurement,
    measure_equivalent_width,
)

# Rest wavelengths of features broad or strong enough for a low-resolution
# slitless grating to plausibly resolve as a distinct dip. window_angstrom is
# the half-width of the feature's own core; the continuum is measured on
# the bands just outside that core on each side.
#
# No core is narrower than 20 A. The two Na D lines are only 6 A apart, but
# at this resolution they blur into one dip tens of Angstroms wide, and a
# core narrower than the dip puts the continuum bands on the dip's own
# wings. Measured on the Vega-field star TYC 3105-899-1 (which has a clear
# dip there), a 15 A core gave depth 23% +/- 13% and a 48% chance of noise
# ("not seen"), while cores of 20, 30 and 40 A gave 28% +/- 2% (0.0%),
# 22% +/- 4% (1.7%) and 17% +/- 3% (2.0%). 20 A matches the narrowest of
# the other features (H-gamma, H-delta, Mg b, G band).
NAMED_FEATURES: tuple[dict[str, object], ...] = (
    {"name": "Hydrogen Balmer series (H-alpha)", "wavelength_angstrom": 6563.0, "window_angstrom": 25.0},
    {"name": "Hydrogen Balmer series (H-beta)", "wavelength_angstrom": 4861.0, "window_angstrom": 25.0},
    {"name": "Hydrogen Balmer series (H-gamma)", "wavelength_angstrom": 4340.0, "window_angstrom": 20.0},
    {"name": "Hydrogen Balmer series (H-delta)", "wavelength_angstrom": 4102.0, "window_angstrom": 20.0},
    {"name": "Calcium II H & K", "wavelength_angstrom": 3950.0, "window_angstrom": 35.0},
    {"name": "Magnesium b triplet", "wavelength_angstrom": 5175.0, "window_angstrom": 20.0},
    {"name": "Sodium D doublet", "wavelength_angstrom": 5893.0, "window_angstrom": 20.0},
    {"name": "Iron/titanium blend (G band)", "wavelength_angstrom": 4300.0, "window_angstrom": 20.0},
)

# Which way a measured feature points: a dip below the continuum (absorption)
# or a bump above it (emission). Both are tested at every named line.
KIND_ABSORPTION = "absorption"
KIND_EMISSION = "emission"

# Only these lines are tested for emission. They are where stars show it (Be
# stars, active stars, winds) and where the continuum beside the line is
# smooth enough for a bump to mean emission. The blue lines and the Ca H & K,
# G band, Mg b and Na D features of cooler stars sit in blanketed spectra where
# the gaps between absorption bands stand up as bumps against a local
# continuum: an H-gamma "emission" of 9% to 21% appeared in K and M stars
# (2026-09-25). Dividing by the reference type's spectrum to remove that
# structure was tried and does not work yet: the observed Balmer lines are only
# 55 to 70% as deep as the bundled A0V template's at the best-fit blur, so the
# ratio shows every Balmer line as emission in every star.
EMISSION_TESTED_FEATURES = ("H-alpha", "H-beta")

# The answers this module gives for each feature.
VERDICT_DETECTED = "detected"
VERDICT_POSSIBLE = "possible"
# A dip is measured at the line and is more than most noise wiggles, but
# this spectrum's noise is too large to call it real or rule it out.
VERDICT_INCONCLUSIVE = "inconclusive"
VERDICT_NOT_DETECTED = "not_detected"
# The spectrum does not reach the feature (or has too few points there).
VERDICT_NOT_COVERED = "not_covered"

# How far from its rest wavelength a feature's dip may be centered and
# still count. The wavelength calibration of the instrument is good to
# about 3 nm (Vega's Balmer dips fit with 0.3 nm RMS after tuning, so 30 A
# leaves generous room for the untuned case). The best dip inside this
# window is used, and the control test searches the same size of window.
# It stands for about two thirds of a resolution element (30 on the reference
# setup, 0.69 × the spectral resolution), so it follows the spectral
# resolution the run measures.
CENTER_SEARCH_TOLERANCE_ANGSTROM = TunedParameter(
    name="spectroscopy.center_search_tolerance_angstrom",
    default=factor_for(30.0, RunBasis.SPECTRAL_RESOLUTION_ANGSTROM),
    unit="× spectral resolution",
    description="How far from its rest wavelength a feature's dip may be centered and still count.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.DETERMINED_EACH_RUN,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-D42",
    basis=RunBasis.SPECTRAL_RESOLUTION_ANGSTROM,
    reference_value=30.0,
)

# Degree of the polynomial fitted as the continuum. 2 (a gentle curve)
# rather than 1 (a straight line): the instrument's own response bends the
# continuum, and on the Vega, Alcor and Alnath master stacks a straight
# line left that bend behind as "noise" and made obvious Balmer dips look
# marginal.
CONTINUUM_POLYNOMIAL_DEGREE = TunedParameter(
    name="spectroscopy.spectral_feature_detector.continuum_polynomial_degree",
    default=2,
    unit="degree",
    description="Degree of the polynomial fitted as the continuum of a feature.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-D41",
    allowed_range=(1, 4),
    minimum_sample=5,  # a sample is a stored spectrum of the grating
)

# The continuum is a curve fitted to two bands on either side of the core.
# Each band starts this many resolution elements from the center, or one
# half-window if that is farther. The instrument blurs a line to about one
# resolution element (45-50 A), and a blurred line's wings die away only
# after about 1.5 of them (a Gaussian is down to 0.2% of its depth at 1.5
# FWHM). Bands that start nearer, as they used to (one half-window, 25 A for
# H-beta), fit the wings as if they were continuum: the dip reads too
# shallow and the band scatter, which sets the uncertainty, includes the
# wings. On the Vega master stack (A0V) H-beta read 0.077 +/- 0.031 that
# way, and 0.134 +/- 0.008 with the bands starting at 75 A (the bundled A0V
# template gives 0.129 at 49 A resolution; a second Vega spectrum, 0.087 +/-
# 0.017 before, gave 0.134 +/- 0.008 too). Measured on those two spectra
# only, 2026-09-25.
SHOULDER_INNER_RESOLUTION_ELEMENTS = TunedParameter(
    name="spectroscopy.shoulder_inner_resolution_elements",
    default=1.5,
    unit="× resolution",
    description="How far from the core, in resolution elements, the inner edge of the continuum bands lies.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-D41",
    allowed_range=(0.5, 3.0),
    minimum_sample=5,  # a sample is a stored spectrum of the grating
)

# Each band is this many half-windows wide. It was 3 (from one half-window
# out to four), wide enough to fit a curve and narrow enough that a
# quadratic can follow the continuum; the width is unchanged.
SHOULDER_BAND_HALF_WINDOWS = TunedParameter(
    name="spectroscopy.shoulder_band_half_windows",
    default=3.0,
    unit="× half-window",
    description="Each continuum band is this many half-windows wide.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-D41",
    allowed_range=(1.0, 8.0),
    minimum_sample=5,  # a sample is a stored spectrum of the grating
)

# Fewest samples allowed in a continuum band (both bands together must
# also give the continuum fit at least this many points) and in a core; below
# this the numbers are too noisy to trust.
_MINIMUM_SHOULDER_POINTS = TunedParameter(
    name="spectroscopy.minimum_shoulder_points",
    default=8,
    unit="count",
    description="The fewest samples allowed in a continuum band.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-D41",
    allowed_range=(4, 40),
    minimum_sample=5,  # a sample is a stored spectrum of the grating
)
_MINIMUM_CORE_POINTS = TunedParameter(
    name="spectroscopy.minimum_core_points",
    default=2,
    unit="count",
    description="The fewest samples allowed in a feature core.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-D41",
    allowed_range=(1, 10),
    minimum_sample=5,  # a sample is a stored spectrum of the grating
)

# A dip shallower than this fraction of the continuum is never reported,
# however statistically clean. A 1% dip is below what the standard-star
# checks in validate_spectral_and_period_analysis.py can tell from small
# calibration and response errors.
MINIMUM_REPORTED_DEPTH = TunedParameter(
    name="spectroscopy.minimum_reported_depth",
    default=0.01,
    unit="fraction",
    description="A dip shallower than this fraction of the continuum is never reported.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="SPE-D43",
)

# p-value cutoffs for the verdicts. 0.01 means noise like this spectrum's
# gives a dip this significant about 1 time in 100. Eight features are
# tested per spectrum, so a pure-noise spectrum still gives roughly a 1 in
# 12 chance of one false "detected". The synthetic pure-noise check in
# validate_spectral_and_period_analysis.py measures the real rate.
DETECTED_P_VALUE = TunedParameter(
    name="spectroscopy.detected_p_value",
    default=0.01,
    unit="p-value",
    description="A feature with a p-value below this is called detected.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-24",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("131 stored spectra", "realcheck230 library"),
)
POSSIBLE_P_VALUE = TunedParameter(
    name="spectroscopy.possible_p_value",
    default=0.05,
    unit="p-value",
    description="A feature with a p-value below this is called possible.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-24",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("131 stored spectra", "realcheck230 library"),
)

# A feature that is neither detected nor possible is still called
# "inconclusive" (rather than "not detected") when its dip is at least
# this deep and noise like this spectrum's gives a dip that strong no more
# than this often. It means "worth a second look with more data", not
# "probably there".
#
# The p-value cutoff, 0.25, is one noise wiggle in four: the dip stands
# out from three quarters of the wiggles. A stricter cutoff would lose
# features that are visible by eye (on TYC 3105-899-1, Mg b has p = 0.07
# and Ca H & K p = 0.18). Because the p-values are calibrated, about a
# quarter of the features in ANY pure-noise spectrum fall below it, so the
# depth floor is what keeps quiet spectra clean. The depth floor, 6.5%, is a
# little below (0.88 of, the same proportion the old 5% floor had to its
# 5.7%) the median depth (7.3%) the bundled reference spectra show for the
# features that show a dip at all (>= 1%, 575 of the 720 type-and-feature
# pairs, 90 types), after blurring to the fallback resolution of 45 A
# (recomputed 2026-09-25 with the continuum bands starting 1.5 resolution
# elements out, see SHOULDER_INNER_RESOLUTION_ELEMENTS; with the old bands the
# same 720 pairs give a median of 4.9%, and the earlier 5.7% was for 272
# pairs on 2026-09-19; at the old 30 A blur it was 7.6%). A
# spectrum's own measured resolution moves this a little, but the floor
# only needs to sit near the typical depth. A shallower dip is below what
# a real star of most types shows.
#
# Measured with validate_spectral_and_period_analysis.py's synthetic
# spectra: 0.4% of features are called inconclusive in pure noise of 2%,
# 15% at 5%, 19% at 10% and 20% at 20% (about the p-value cutoff, reached
# once the noise is large enough that the depth floor no longer matters).
# On the 131 stored spectra, 17% of the 1,025 tested features are, and 95
# of the stars have at least one. (Measured before the resolution changed
# from 30 A to 45 A; not re-run since.)
INCONCLUSIVE_P_VALUE = TunedParameter(
    name="spectroscopy.inconclusive_p_value",
    default=0.25,
    unit="p-value",
    description="A feature with a p-value below this and a deep enough dip is called inconclusive.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-24",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("131 stored spectra", "realcheck230 library"),
)
INCONCLUSIVE_MINIMUM_DEPTH = TunedParameter(
    name="spectroscopy.inconclusive_minimum_depth",
    default=0.065,
    unit="fraction",
    description="The least dip depth for an inconclusive verdict.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-24",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("131 stored spectra", "realcheck230 library"),
)

# A feature measured with a depth uncertainty above this can be called no
# better than "inconclusive", however small its p-value. The uncertainty is
# the noise as a fraction of the continuum, so it is large where the
# spectrum is faint (typically the blue end of a red star, where the
# continuum falls toward zero). There a 2-sigma "possible" dip is more than
# 22% deep, four times the 5.7% median depth of a real feature (see
# INCONCLUSIVE_P_VALUE), and it is very unlikely to be a line. In the 160
# features of the stored catalog-typed spectra, verdicts above this
# uncertainty were both (2 of 2) for lines the catalog type does not expect,
# against 10-33% below it. 0.11 is twice the median depth. A small sample:
# not tested on a larger set.
MAXIMUM_UNCERTAINTY_FOR_A_VERDICT = TunedParameter(
    name="spectroscopy.maximum_uncertainty_for_a_verdict",
    default=0.11,
    unit="fraction",
    description="A feature with a depth uncertainty above this is called no better than inconclusive.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="SPE-D43",
)

# Why a feature the spectrum reaches gets no verdict when too few control
# positions fit (see `MINIMUM_CONTROL_POSITIONS`).
_TOO_FEW_CONTROLS_REASON = (
    "too few control positions along the spectrum to measure how strong a feature its noise alone gives"
)

# Why a feature the spectrum reaches gets no depth (see `_DipMeasurement`).
_CONTINUUM_NOT_MEASURABLE_REASON = (
    "the spectrum beside the line is too faint to measure a fractional depth "
    "(its level is not above zero by more than the noise)"
)

# Number of control positions needed before the noise width is measured
# from them. With fewer, the width cannot be measured reliably and a feature
# gets no verdict (`_TOO_FEW_CONTROLS_REASON`). The depth's own uncertainty
# is not trusted instead: it assumes independent noise, and the noise along
# a spectrum is correlated, so that p-value over-states significance 4 to 5
# times.
MINIMUM_CONTROL_POSITIONS = TunedParameter(
    name="spectroscopy.minimum_control_positions",
    default=20,
    unit="count",
    description="The number of control positions needed before the noise width is measured from them.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-24",
)

# Spacing of the control positions, in multiples of the search tolerance.
# Half the tolerance gives about 250 controls across a 3800-8000 A
# spectrum. Neighboring controls overlap, so they are not independent
# measurements; they are only used to measure the spread of the noise.
_CONTROL_SPACING_TOLERANCES = TunedParameter(
    name="spectroscopy.control_spacing_tolerances",
    default=0.5,
    unit="× tolerance",
    description="Spacing of the control positions, in multiples of the search tolerance.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="SPE-D42",
)

# The fitted noise width is never allowed to be narrower than the depth's
# own uncertainty (a width of 1.0), so a spectrum that looks unusually
# quiet cannot make the test more trusting than the measurement itself.
_MINIMUM_NOISE_WIDTH = 1.0

# The fitted Gumbel width (how spread out the best-of-several significances
# are) is never allowed below this fraction of one significance unit, so a
# spectrum whose controls happen to look identical cannot produce an
# infinitely confident p-value.
_GUMBEL_WIDTH_FLOOR_FRACTION = TunedParameter(
    name="spectroscopy.gumbel_width_floor_fraction",
    default=0.25,
    unit="× significance unit",
    description="The fitted Gumbel width is never allowed below this fraction of one significance unit.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D42",
)

# How uncertain the reference spectrum's expected depth is, as a fraction
# of that depth. A star's real line strength differs from its spectral
# type's template (luminosity class, metallicity, catalog type rounded to
# the nearest bundled rung), and 50% is a deliberately wide guess.
_EXPECTED_DEPTH_FRACTIONAL_UNCERTAINTY = TunedParameter(
    name="spectroscopy.expected_depth_fractional_uncertainty",
    default=0.5,
    unit="fraction",
    description="How uncertain the reference spectrum's expected depth is, as a fraction of that depth.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="SPE-D43",
)

# Prior chance a line is present. 0.5 when the expected type predicts a
# clear dip, 0.1 when it predicts essentially none. These are not
# calibrated; they only stop the probability from being driven purely by
# the data when the type says the line should be absent.
_PRIOR_PRESENT_WHEN_EXPECTED = TunedParameter(
    name="spectroscopy.prior_present_when_expected",
    default=0.5,
    unit="probability",
    description="Prior chance a line is present when the reference expects it.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="SPE-D43",
)
_PRIOR_PRESENT_WHEN_NOT_EXPECTED = TunedParameter(
    name="spectroscopy.prior_present_when_not_expected",
    default=0.1,
    unit="probability",
    description="Prior chance a line is present when the reference does not expect it.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="SPE-D43",
)

# Fewest valid points needed to attempt any feature.
_MINIMUM_SPECTRUM_POINTS = TunedParameter(
    name="spectroscopy.spectral_feature_detector.minimum_spectrum_points",
    default=30,
    unit="count",
    description="The fewest valid points needed to attempt any feature.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-D41",
    allowed_range=(10, 300),
    minimum_sample=5,  # a sample is a stored spectrum of the grating
)


@dataclass(frozen=True)
class _DipMeasurement:
    """One dip measured against its local continuum.

    Attributes
    ----------
    center_angstrom : `float`
        Where the core of the dip was centered.
    depth : `float`
        How far below the local continuum the core is, as a fraction of
        the continuum (0.05 means 5% dimmer).
    depth_uncertainty : `float`
        The one-sigma uncertainty of `depth`.
    significance : `float`
        `depth` divided by `depth_uncertainty`.
    continuum_measurable : `bool`
        `False` when the local continuum cannot give a fractional depth: its
        mean level is not above zero, or the light in the core is below zero
        (a dip cannot take away more than all of the continuum). The numbers
        above are then placeholders and must not be used.
    """

    center_angstrom: float
    depth: float
    depth_uncertainty: float
    significance: float
    continuum_measurable: bool = True


class _DipSettings(NamedTuple):
    """The tuned values a dip measurement reads, read once for many dips.

    A control search makes thousands of dip measurements for one spectrum,
    and looking each value up for every one of them cost about as much as the
    measurements themselves. The values do not change during a search, so
    the search reads them once and passes them down.

    Attributes
    ----------
    minimum_core_points : `int`
        The fewest samples the core must hold (`_MINIMUM_CORE_POINTS`).
    minimum_shoulder_points : `int`
        The fewest samples the continuum bands must hold
        (`_MINIMUM_SHOULDER_POINTS`).
    polynomial_degree : `int`
        The degree of the continuum curve (`CONTINUUM_POLYNOMIAL_DEGREE`).
    inner_resolution_elements : `float`
        How many resolution elements from the center the bands start
        (`SHOULDER_INNER_RESOLUTION_ELEMENTS`).
    band_half_windows : `float`
        How many core half-widths wide each band is
        (`SHOULDER_BAND_HALF_WINDOWS`).
    """

    minimum_core_points: int
    minimum_shoulder_points: int
    polynomial_degree: int
    inner_resolution_elements: float
    band_half_windows: float


def _dip_settings() -> _DipSettings:
    """Read the tuned values a dip measurement uses.

    Returns
    -------
    settings : `_DipSettings`
        The values as `resolve` gives them now.
    """
    return _DipSettings(
        minimum_core_points=resolve(_MINIMUM_CORE_POINTS).value,
        minimum_shoulder_points=resolve(_MINIMUM_SHOULDER_POINTS).value,
        polynomial_degree=resolve(CONTINUUM_POLYNOMIAL_DEGREE).value,
        inner_resolution_elements=resolve(SHOULDER_INNER_RESOLUTION_ELEMENTS).value,
        band_half_windows=resolve(SHOULDER_BAND_HALF_WINDOWS).value,
    )


def _shoulder_edges(
    half_window: float, resolution_element_angstrom: float, settings: _DipSettings | None = None
) -> tuple[float, float]:
    """Give how far from a feature's center its continuum bands run.

    Parameters
    ----------
    half_window : `float`
        The core's half-width, in Angstroms.
    resolution_element_angstrom : `float`
        The width of one independent measurement, in Angstroms.
    settings : `_DipSettings`, optional
        The tuned values, when the caller has already read them.

    Returns
    -------
    inner, outer : `tuple` [`float`, `float`]
        The distances, in Angstroms, where each continuum band starts and
        ends (see `SHOULDER_INNER_RESOLUTION_ELEMENTS`).
    """
    settings = _dip_settings() if settings is None else settings
    inner = max(half_window, settings.inner_resolution_elements * resolution_element_angstrom)
    return inner, inner + settings.band_half_windows * half_window


def _evaluate_continuum(coefficients: np.ndarray, offsets: np.ndarray) -> np.ndarray:
    """Evaluate the continuum polynomials (Horner's rule, as `numpy.polyval`).

    Parameters
    ----------
    coefficients : `np.ndarray`
        One row of coefficients per continuum, highest power first, shape
        (continuums, degree + 1).
    offsets : `np.ndarray`
        Wavelengths relative to the feature, in Angstroms, shape
        (continuums, samples).

    Returns
    -------
    values : `np.ndarray`
        Each continuum at its own offsets, shape (continuums, samples).
    """
    result = np.zeros_like(offsets) + coefficients[:, :1]
    for column in range(1, coefficients.shape[1]):
        result = result * offsets + coefficients[:, column : column + 1]
    return result


def _fit_continuums(offsets: np.ndarray, values: np.ndarray, polynomial_degree: int) -> np.ndarray:
    """Fit one continuum polynomial per row by least squares, all rows at once.

    Every row has the same number of samples, so the fits stack into one
    batch. As in `numpy.polyfit`, each column of a row's Vandermonde matrix
    (the table of powers of the offsets) is scaled to unit length, the
    least-squares solution is found with the pseudo-inverse at polyfit's
    cutoff, and the scaling is then undone. The result agrees with a
    separate `numpy.polyfit` of each row to rounding error.

    Parameters
    ----------
    offsets : `np.ndarray`
        Sample wavelengths relative to the feature, in Angstroms, shape
        (continuums, samples).
    values : `np.ndarray`
        The brightness at each sample, the same shape.
    polynomial_degree : `int`
        The degree of the curve.

    Returns
    -------
    coefficients : `np.ndarray`
        One row of polynomial coefficients per continuum, highest power
        first, shape (continuums, degree + 1).
    """
    sample_count = offsets.shape[1]
    # Build the powers the way `numpy.vander` does: each column is the one on
    # its right times the offsets.
    matrix = np.ones((*offsets.shape, polynomial_degree + 1))
    for column in range(polynomial_degree - 1, -1, -1):
        matrix[:, :, column] = matrix[:, :, column + 1] * offsets
    scale = np.sqrt((matrix * matrix).sum(axis=1))
    pseudo_inverse = np.linalg.pinv(
        matrix / scale[:, None, :], rcond=sample_count * np.finfo(offsets.dtype).eps
    )
    solution = (pseudo_inverse @ values[:, :, None])[:, :, 0]
    return solution / scale


# How many window samples one batch of dip measurements may hold at most.
# It only bounds memory; it never changes a result.
_DIP_BATCH_SAMPLES = 1 << 20


def _measure_dips(
    wavelength_angstrom: np.ndarray,
    intensity: np.ndarray,
    centers: np.ndarray,
    half_window: float,
    resolution_element_angstrom: float,
    settings: _DipSettings | None = None,
) -> list[_DipMeasurement | None]:
    """Measure how deep the spectrum dips at each of several centers.

    A gentle curve is fitted through the bands on either side of the
    core: a polynomial of degree `CONTINUUM_POLYNOMIAL_DEGREE`, which is a
    quadratic (a simple bend) by default. That curve is the continuum, the
    level the spectrum would have without the feature. The dip is the
    core's average shortfall below it, and its uncertainty comes from how
    far the band samples scatter about the fitted curve.

    A control search measures thousands of centers of one spectrum with the
    same settings, so the centers are measured together. Each center's core
    and bands are cut from the sorted spectrum, the centers whose bands hold
    the same number of samples are stacked, and each stack is fitted and
    measured in one pass. Every center is still measured by the rule above,
    on its own samples.

    Parameters
    ----------
    wavelength_angstrom : `np.ndarray`
        Wavelengths, sorted, in Angstroms.
    intensity : `np.ndarray`
        The brightness at each wavelength.
    centers : `np.ndarray`
        Where to center each core, in Angstroms.
    half_window : `float`
        The core's half-width, in Angstroms.
    resolution_element_angstrom : `float`
        The width of one independent measurement, in Angstroms.
    settings : `_DipSettings`, optional
        The tuned values, when the caller has already read them.

    Returns
    -------
    measurements : `list` [`_DipMeasurement` or `None`]
        One entry for each center: the measurement, or `None` when there are
        too few samples in the bands or the core. When the continuum is not
        above zero, or the core holds no light, the measurement has
        ``continuum_measurable`` false.
    """
    settings = _dip_settings() if settings is None else settings
    centers = np.asarray(centers, dtype=float)
    measurements: list[_DipMeasurement | None] = [None] * centers.size
    if centers.size == 0:
        return measurements
    inner, outer = _shoulder_edges(half_window, resolution_element_angstrom, settings)

    # The bands and the core of a center lie within `outer` of it, so only a
    # short run of the sorted spectrum is looked at. The run is cut a hair
    # wide; the exact distance tests below decide which samples count.
    cut_margin = 1e-6
    first = np.searchsorted(wavelength_angstrom, centers - outer - cut_margin, side="left")
    last = np.searchsorted(wavelength_angstrom, centers + outer + cut_margin, side="right")
    run_width = int((last - first).max())
    if run_width == 0:
        return measurements
    rows_per_batch = max(1, _DIP_BATCH_SAMPLES // run_width)
    for batch_start in range(0, centers.size, rows_per_batch):
        batch = slice(batch_start, batch_start + rows_per_batch)
        _measure_dip_batch(
            wavelength_angstrom,
            intensity,
            centers[batch],
            first[batch],
            last[batch],
            half_window,
            resolution_element_angstrom,
            settings,
            (inner, outer),
            measurements,
            batch_start,
        )
    return measurements


def _measure_dip_batch(
    wavelength_angstrom: np.ndarray,
    intensity: np.ndarray,
    centers: np.ndarray,
    first: np.ndarray,
    last: np.ndarray,
    half_window: float,
    resolution_element_angstrom: float,
    settings: _DipSettings,
    band_edges: tuple[float, float],
    measurements: list[_DipMeasurement | None],
    offset: int,
) -> None:
    """Measure one batch of centers for `_measure_dips`, filling in its list.

    Parameters
    ----------
    wavelength_angstrom : `np.ndarray`
        Wavelengths, sorted, in Angstroms.
    intensity : `np.ndarray`
        The brightness at each wavelength.
    centers : `np.ndarray`
        The batch's centers, in Angstroms.
    first, last : `np.ndarray`
        For each center, the sample range (first included, last excluded)
        that holds everything its bands and core could use.
    half_window : `float`
        The core's half-width, in Angstroms.
    resolution_element_angstrom : `float`
        The width of one independent measurement, in Angstroms.
    settings : `_DipSettings`
        The tuned values.
    band_edges : `tuple` [`float`, `float`]
        The distances from a center where its bands start and end.
    measurements : `list` [`_DipMeasurement` or `None`]
        The list of all centers' results, written in place.
    offset : `int`
        Where this batch's first center sits in `measurements`.
    """
    inner, outer = band_edges
    run_width = int((last - first).max())
    if run_width == 0:
        return
    # One row per center, one column per sample of its run. Cells past the
    # end of a run are padding and are switched off by `inside`.
    positions = first[:, None] + np.arange(run_width)[None, :]
    inside = positions < last[:, None]
    positions = np.minimum(positions, wavelength_angstrom.size - 1)
    run_wavelength = wavelength_angstrom[positions]
    run_offset = run_wavelength - centers[:, None]
    distance = np.abs(run_offset)
    in_core = inside & (distance <= half_window)
    in_shoulder = inside & (distance > inner) & (distance <= outer)
    core_count = in_core.sum(axis=1)
    shoulder_count = in_shoulder.sum(axis=1)
    # Both sides must contribute, or the curve would just extrapolate.
    both_sides = (in_shoulder & (run_offset < 0)).any(axis=1) & (in_shoulder & (run_offset > 0)).any(axis=1)
    usable = (
        (core_count >= settings.minimum_core_points)
        & (shoulder_count >= settings.minimum_shoulder_points)
        & both_sides
    )
    rows = np.flatnonzero(usable)
    if rows.size == 0:
        return

    # Centers with the same number of core and band samples share one fit.
    group_key = core_count[rows] * (run_width + 1) + shoulder_count[rows]
    for key in np.unique(group_key):
        group = rows[group_key == key]
        core_samples = int(core_count[group[0]])
        shoulder_samples = int(shoulder_count[group[0]])
        group_offset = run_offset[group]
        group_intensity = intensity[positions[group]]
        shoulder_mask = in_shoulder[group]
        core_mask = in_core[group]
        # Centering the wavelengths on the feature keeps the fit well behaved.
        shoulder_offsets = group_offset[shoulder_mask].reshape(group.size, shoulder_samples)
        shoulder_intensity = group_intensity[shoulder_mask].reshape(group.size, shoulder_samples)
        core_offsets = group_offset[core_mask].reshape(group.size, core_samples)
        core_intensity = group_intensity[core_mask].reshape(group.size, core_samples)

        coefficients = _fit_continuums(shoulder_offsets, shoulder_intensity, settings.polynomial_degree)
        residuals = shoulder_intensity - _evaluate_continuum(coefficients, shoulder_offsets)
        continuum_at_core = _evaluate_continuum(coefficients, core_offsets)
        mean_continuum = continuum_at_core.mean(axis=1)
        core_mean = core_intensity.mean(axis=1)
        # A depth is a fraction of the continuum, so it only means something
        # when the continuum is above zero and the core still holds light.
        # Near the faint blue end of a red star the flux is as small as its
        # own noise and can average below zero; the "fraction" is then a huge
        # or negative number. That is reported as "not measurable", not as a
        # depth.
        not_measurable = (mean_continuum <= 0) | (core_mean < 0)

        # The fit used (degree + 1) numbers, so the scatter is divided by
        # (count - that many), the usual correction for a fitted curve.
        fitted_numbers = settings.polynomial_degree + 1
        scatter = np.sqrt((residuals**2).sum(axis=1) / max(1, shoulder_samples - fitted_numbers))
        with np.errstate(divide="ignore", invalid="ignore"):
            relative_scatter = scatter / mean_continuum
            # The shortfall is taken against the mean continuum, the same
            # level the uncertainty is a fraction of. Dividing each sample by
            # its own continuum value instead blows up where the fitted curve
            # nears zero inside the core (depths of 1,500 and more were
            # reported at the blue end).
            depth = (continuum_at_core - core_intensity).mean(axis=1) / mean_continuum
        independent_measurements = max(
            1.0, min(float(core_samples), 2.0 * half_window / resolution_element_angstrom)
        )
        depth_uncertainty = relative_scatter / math.sqrt(independent_measurements)

        for index, row in enumerate(group):
            center = float(centers[row])
            if not_measurable[index]:
                measurement = _DipMeasurement(center, 0.0, math.nan, 0.0, continuum_measurable=False)
            elif float(depth_uncertainty[index]) <= 0:
                measurement = None
            else:
                uncertainty = float(depth_uncertainty[index])
                measurement = _DipMeasurement(
                    center, float(depth[index]), uncertainty, float(depth[index]) / uncertainty
                )
            measurements[offset + int(row)] = measurement


def _measure_dip(
    wavelength_angstrom: np.ndarray,
    intensity: np.ndarray,
    center: float,
    half_window: float,
    resolution_element_angstrom: float,
    settings: _DipSettings | None = None,
) -> _DipMeasurement | None:
    """Measure how deep the spectrum dips at one center.

    This is `_measure_dips` for a single center; see it for the rule.

    Parameters
    ----------
    wavelength_angstrom : `np.ndarray`
        Wavelengths, sorted, in Angstroms.
    intensity : `np.ndarray`
        The brightness at each wavelength.
    center : `float`
        Where to center the core, in Angstroms.
    half_window : `float`
        The core's half-width, in Angstroms.
    resolution_element_angstrom : `float`
        The width of one independent measurement, in Angstroms.
    settings : `_DipSettings`, optional
        The tuned values, when the caller has already read them.

    Returns
    -------
    measurement : `_DipMeasurement` or `None`
        The measurement, or `None` when there are too few samples in the
        bands or the core. When the continuum is not above zero, or the core
        holds no light, the measurement has ``continuum_measurable`` false.
    """
    return _measure_dips(
        wavelength_angstrom,
        intensity,
        np.array([center]),
        half_window,
        resolution_element_angstrom,
        settings,
    )[0]


def measure_local_dip_depth(
    wavelength_angstrom: np.ndarray,
    intensity: np.ndarray,
    center: float,
    half_window: float,
    resolution_element_angstrom: float,
) -> float | None:
    """Measure how deep a spectrum dips at one wavelength.

    This gives other modules the detector's own continuum rule: a quadratic
    curve fitted to the bands on both sides of the core (see
    `_measure_dip`). It measures at the given center only and does not
    search around it.

    Parameters
    ----------
    wavelength_angstrom : `np.ndarray`
        Wavelengths, sorted, in Angstroms.
    intensity : `np.ndarray`
        The brightness at each wavelength.
    center : `float`
        The wavelength to measure at, in Angstroms.
    half_window : `float`
        The core's half-width, in Angstroms.
    resolution_element_angstrom : `float`
        The width of one independent measurement, in Angstroms. It sets how
        far the continuum bands start from the center.

    Returns
    -------
    depth : `float` or `None`
        How far below the local continuum the core is, as a fraction of the
        continuum (0.05 means 5% dimmer; negative means a bump). `None`
        when there are too few samples in the bands or the core, or the
        continuum cannot give a fractional depth there.
    """
    measurement = _measure_dip(
        wavelength_angstrom, intensity, center, half_window, resolution_element_angstrom
    )
    if measurement is None or not measurement.continuum_measurable:
        return None
    return measurement.depth


def _feature_equivalent_width(
    wavelength_angstrom: np.ndarray,
    intensity: np.ndarray,
    errors: np.ndarray,
    center: float,
    half_window: float,
    resolution_element_angstrom: float,
    resolution_profile: ResolutionProfile | None,
) -> EquivalentWidthMeasurement | None:
    """Measure the equivalent width of one feature with the detector's bands.

    The continuum is the quadratic the dip measurement fits (see
    `_measure_dip`), from the same bands unless the integration window is
    wider than the detector's inner band edge (see `equivalent_width`). The
    window is 1.5 line-spread widths either side of the center, where the
    line spread is the profile's value at the center, or the resolution
    element when there is no profile.

    Parameters
    ----------
    wavelength_angstrom : `np.ndarray`
        Wavelengths, sorted, in Angstroms.
    intensity : `np.ndarray`
        The brightness at each wavelength.
    errors : `np.ndarray`
        The 1-sigma error of each brightness.
    center : `float`
        Where the feature was measured, in Angstroms.
    half_window : `float`
        The feature's core half-width, in Angstroms. It sets the width of
        the continuum bands.
    resolution_element_angstrom : `float`
        The width of one independent measurement, in Angstroms.
    resolution_profile : `ResolutionProfile`, optional
        How the blur changes along the spectrum.

    Returns
    -------
    measurement : `EquivalentWidthMeasurement` or `None`
        The measurement, or `None` when it could not be made.
    """
    inner, outer = _shoulder_edges(half_window, resolution_element_angstrom)
    line_spread = (
        float(resolution_profile.at(np.array([center]))[0])
        if resolution_profile is not None
        else resolution_element_angstrom
    )
    return measure_equivalent_width(
        wavelength_angstrom,
        intensity,
        errors,
        center,
        line_spread,
        inner,
        outer - inner,
        resolve(CONTINUUM_POLYNOMIAL_DEGREE).value,
    )


def _candidate_dips(
    wavelength_angstrom: np.ndarray,
    intensity: np.ndarray,
    nominal_center: float,
    half_window: float,
    resolution_element_angstrom: float,
    tolerance_angstrom: float,
    settings: _DipSettings | None = None,
) -> list[_DipMeasurement]:
    """Measure the dip at every candidate center near a nominal center.

    Parameters
    ----------
    wavelength_angstrom : `np.ndarray`
        Wavelengths, sorted, in Angstroms.
    intensity : `np.ndarray`
        The brightness at each wavelength.
    nominal_center : `float`
        The wavelength to search around, in Angstroms.
    half_window : `float`
        The core's half-width, in Angstroms.
    resolution_element_angstrom : `float`
        The width of one independent measurement, in Angstroms.
    tolerance_angstrom : `float`
        How far either side of `nominal_center` to try, in Angstroms.
    settings : `_DipSettings`, optional
        The tuned values, when the caller has already read them.

    Returns
    -------
    candidates : `list` [`_DipMeasurement`]
        One measurement for each candidate center that had enough samples.
        Those whose continuum cannot give a depth have
        ``continuum_measurable`` false; use only the others for depths.
    """
    settings = _dip_settings() if settings is None else settings
    candidate_centers = _candidate_centers(
        nominal_center, tolerance_angstrom, _candidate_step(wavelength_angstrom)
    )
    measurements = _measure_dips(
        wavelength_angstrom,
        intensity,
        candidate_centers,
        half_window,
        resolution_element_angstrom,
        settings,
    )
    return [measurement for measurement in measurements if measurement is not None]


def _candidate_step(wavelength_angstrom: np.ndarray) -> float:
    """Give the spacing of the candidate centers of a search.

    Parameters
    ----------
    wavelength_angstrom : `np.ndarray`
        Wavelengths, sorted, in Angstroms.

    Returns
    -------
    step : `float`
        The sample spacing, but no finer than 5 Angstroms.
    """
    return max(5.0, float(np.median(np.diff(wavelength_angstrom))))


def _candidate_centers(nominal_center: float, tolerance_angstrom: float, step: float) -> np.ndarray:
    """List the candidate centers of a search around a nominal center.

    Parameters
    ----------
    nominal_center : `float`
        The wavelength to search around, in Angstroms.
    tolerance_angstrom : `float`
        How far either side of `nominal_center` to try, in Angstroms.
    step : `float`
        The spacing of the candidates (see `_candidate_step`).

    Returns
    -------
    centers : `np.ndarray`
        The candidate wavelengths, in Angstroms.
    """
    return np.arange(nominal_center - tolerance_angstrom, nominal_center + tolerance_angstrom + 1e-9, step)


def _control_centers(
    wavelength_angstrom: np.ndarray,
    half_window: float,
    tolerance_angstrom: float,
    resolution_element_angstrom: float | None = None,
) -> np.ndarray:
    """Choose wavelengths for the control measurements.

    Controls are spread across the spectrum, keep clear of the edges (so a
    full search window and continuum band fit), and keep the search window
    and core clear of every named feature so a real feature is never counted
    as noise.

    Parameters
    ----------
    wavelength_angstrom : `np.ndarray`
        Wavelengths, sorted, in Angstroms.
    half_window : `float`
        The core's half-width, in Angstroms.
    tolerance_angstrom : `float`
        The search tolerance, in Angstroms.
    resolution_element_angstrom : `float`, optional
        The width of one independent measurement, in Angstroms, which sets
        how far the continuum bands reach (see `_shoulder_edges`).

    Returns
    -------
    centers : `np.ndarray`
        Control center wavelengths, in Angstroms.
    """
    if resolution_element_angstrom is None:
        resolution_element_angstrom = resolve(FALLBACK_RESOLUTION_ELEMENT_ANGSTROM).value
    reach = tolerance_angstrom + _shoulder_edges(half_window, resolution_element_angstrom)[1]
    first = wavelength_angstrom[0] + reach
    last = wavelength_angstrom[-1] - reach
    if last <= first:
        return np.array([])
    centers = np.arange(first, last + 1e-9, resolve(_CONTROL_SPACING_TOLERANCES).value * tolerance_angstrom)
    # A control's search window and core must not reach a named feature's core.
    # Its continuum bands may reach a feature's wings: that makes the noise
    # distribution a little heavier where real lines are, which only makes
    # the p-values more cautious, and it leaves controls in the blue, where
    # the features are crowded. With the bands kept fully clear (as they were
    # until 2026-09-25) no control lay below 4558 A, and the blue features
    # (Ca H & K, H-delta) came out at 5-6% at p <= 0.01 in pure noise where
    # about 1% was expected.
    widest_core_half_window = 35.0  # the widest named core, Ca H & K
    keep_clear = tolerance_angstrom + half_window + widest_core_half_window
    feature_centers = np.array([float(feature["wavelength_angstrom"]) for feature in NAMED_FEATURES])
    far_from_features = np.all(np.abs(centers[:, None] - feature_centers[None, :]) > keep_clear, axis=1)
    return centers[far_from_features]


def expected_feature_depth(
    reference_spectral_type: str,
    feature_name: str,
    resolution_element_angstrom: float | None = None,
    resolution_profile: ResolutionProfile | None = None,
) -> float | None:
    """Measure how deep a feature should be for a star of a given type.

    The bundled reference spectrum for the type is smoothed to the
    instrument's resolution and measured with exactly the same dip
    measurement used on the real spectrum.

    Parameters
    ----------
    reference_spectral_type : `str`
        A bundled reference type, such as ``"A0V"``.
    feature_name : `str`
        A name from `NAMED_FEATURES`.
    resolution_element_angstrom : `float`, optional
        The instrument's resolution element, in Angstroms. Defaults to
        `FALLBACK_RESOLUTION_ELEMENT_ANGSTROM`; pass the spectrum's own
        measured value when there is one (see `spectral_resolution`).
    resolution_profile : `ResolutionProfile`, optional
        How the blur changes along the spectrum. When given, the template
        is blurred by the resolution element at each wavelength, so a line
        in the red is expected as shallow as the red's wider blur makes it.

    Returns
    -------
    depth : `float` or `None`
        The fractional depth the template shows, or `None` if the type
        has no template or the template does not cover the feature.
    """
    if resolution_element_angstrom is None:
        resolution_element_angstrom = resolve(FALLBACK_RESOLUTION_ELEMENT_ANGSTROM).value
    from astrometricslib.pipelines.spectroscopy.processing.spectral_classifier import _get_reference_templates

    templates = _get_reference_templates()
    if reference_spectral_type not in templates:
        return None
    template_wavelength, template_flux = templates[reference_spectral_type]
    sample_spacing = float(np.median(np.diff(template_wavelength)))
    if resolution_profile is not None:
        smoothed = blur_to_resolution_profile(template_wavelength, template_flux, resolution_profile)
    else:
        smoothed = gaussian_filter1d(
            template_flux, blur_sigma_in_samples(resolution_element_angstrom, sample_spacing)
        )

    for feature in NAMED_FEATURES:
        if feature["name"] == feature_name:
            measurement = _measure_dip(
                template_wavelength,
                smoothed,
                float(feature["wavelength_angstrom"]),
                float(feature["window_angstrom"]),
                resolution_element_angstrom,
            )
            # A template's own wiggles can dip "above" the fitted
            # continuum; a negative expected depth would mean nothing, so
            # it is cut at zero.
            if measurement is None or not measurement.continuum_measurable:
                return None
            return max(measurement.depth, 0.0)
    return None


def _label_features_sharing_a_dip(
    entries: list[dict[str, object]], resolution_element_angstrom: float
) -> None:
    """Label features that report the same dip, so it is not read as two lines.

    Each feature looks for its best dip within
    `CENTER_SEARCH_TOLERANCE_ANGSTROM` of its rest wavelength, independently
    of the others. Two features whose rest wavelengths are closer together
    than the instrument can separate (the G band at 4300 A and H-gamma at
    4340 A, against a resolution element of 45 to 50 A) therefore find
    nearly the same dip. The spectrum cannot say which of the two lines made
    the dip, so neither is given up: both keep their verdicts, and each gets
    ``"blended_with"`` naming the other (the shared-dip label). Earlier
    versions gave the dip to one feature and set the other to
    `VERDICT_INCONCLUSIVE`; that threw away real detections of the line the
    dip belonged to (issue 144).

    A dip is shared when two features of the same kind have their measured
    centers closer than the resolution element and at least one of them is
    reported as `VERDICT_DETECTED` or `VERDICT_POSSIBLE`. The other one is
    labeled whatever its own verdict is: the two measure the same dip with
    slightly different cores, so one can pass a cutoff the other just misses,
    and the label must not depend on which side of the cutoff it fell. Two
    features that are both not reported are not labeled. Where more than two
    features share a dip, each names the one whose dip is nearest its own,
    then the one with the lower rest wavelength. Changes `entries` in place.

    The star's type can say which line the dip belongs to. When a feature
    has an ``"expected_depth"`` (a reference type was given), and for one
    member of a pair the type expects the line (at least
    `MINIMUM_REPORTED_DEPTH`) while for the other it expects essentially none
    (the G band does not show in a B star), each member gets
    ``"blend_owner"`` naming the first. Without a reference type, or when
    the type allows both or neither, ``"blend_owner"`` is `None` and the
    dip stays unattributed.

    Counts that add up detected features should count a shared dip once; see
    `count_shared_dips_once`.

    Parameters
    ----------
    entries : `list` [`dict`]
        The per-feature entries built by `detect_named_features`, before they
        are sorted.
    resolution_element_angstrom : `float`
        Dips closer together than this are treated as one.
    """
    minimum_reported_depth = resolve(MINIMUM_REPORTED_DEPTH).value
    measured = [entry for entry in entries if "measured_wavelength_angstrom" in entry]

    def is_reported(entry: dict[str, object]) -> bool:
        """Say whether an entry is reported as detected or possible.

        Returns
        -------
        reported : `bool`
            `True` for a detected or possible verdict.
        """
        return entry["verdict"] in (VERDICT_DETECTED, VERDICT_POSSIBLE)

    def dip_center(entry: dict[str, object]) -> float:
        """Read where an entry's dip was measured.

        Returns
        -------
        center : `float`
            The measured wavelength, in Angstroms.
        """
        return float(entry["measured_wavelength_angstrom"])  # type: ignore[arg-type]

    def expected(entry: dict[str, object]) -> float | None:
        """Read the depth the reference type expects for an entry.

        Returns
        -------
        depth : `float` or `None`
            The expected depth, or `None` when there is no reference type.
        """
        value = entry.get("expected_depth")
        return None if value is None else float(value)  # type: ignore[arg-type]

    for entry in measured:
        partners = [
            other
            for other in measured
            if other is not entry
            and other["kind"] == entry["kind"]
            and abs(dip_center(other) - dip_center(entry)) < resolution_element_angstrom
            and (is_reported(entry) or is_reported(other))
        ]
        if not partners:
            continue
        nearest = min(
            partners,
            key=lambda other: (
                abs(dip_center(other) - dip_center(entry)),
                float(other["wavelength_angstrom"]),  # type: ignore[arg-type]
            ),
        )
        entry["blended_with"] = nearest["feature"]
        own_expected = expected(entry)
        other_expected = expected(nearest)
        if own_expected is None or other_expected is None:
            continue
        if own_expected >= minimum_reported_depth > other_expected:
            entry["blend_owner"] = entry["feature"]
        elif other_expected >= minimum_reported_depth > own_expected:
            entry["blend_owner"] = nearest["feature"]


def count_shared_dips_once(features: Sequence[Mapping[str, object]]) -> list[Mapping[str, object]]:
    """Keep one name for each shared dip in a list of reported features.

    Two features that share a dip (see `_label_features_sharing_a_dip`) both
    keep their verdicts, so a count of reported features would count the one
    dip twice. This keeps the feature with the lower name of each pair, so the
    dip is counted once and the same one is chosen every time.

    Parameters
    ----------
    features : `~collections.abc.Sequence` [`~collections.abc.Mapping`]
        Feature entries from `detect_named_features`. Only those the caller
        counts (for example those with a detected or possible verdict) should
        be passed in.

    Returns
    -------
    counted : `list` [`~collections.abc.Mapping`]
        The features with each shared dip represented once.
    """
    names = {str(feature.get("feature")) for feature in features}
    return [
        feature
        for feature in features
        if feature.get("blended_with") not in names
        or str(feature.get("feature")) < str(feature.get("blended_with"))
    ]


def _one_sided_p_value(
    observed_significance: float,
    control_significances: list[float],
) -> tuple[float, float]:
    """Give the chance noise like this spectrum's is as significant.

    Each control's result is the best of several centers, exactly like the real
    feature's, so how those "best of several" numbers are spread already
    includes the price of trying several centers. The largest of many noisy
    numbers follows an extreme-value (Gumbel) curve, so one is fitted to them
    and its upper tail gives the p-value. The tail can be reached far below
    1 / (controls + 1), which counting alone cannot. The caller makes sure
    there are at least `MINIMUM_CONTROL_POSITIONS` controls.

    Parameters
    ----------
    observed_significance : `float`
        The feature's best significance in one direction (a dip's depth over
        its uncertainty, or a bump's height over its uncertainty).
    control_significances : `list` [`float`]
        The best significance in the same direction at each control position.

    Returns
    -------
    p_value : `float`
        The chance of a result at least this significant in noise.
    likelihood_absent : `float`
        The density of the noise distribution at the observed significance.
    """
    location, width = stats.gumbel_r.fit(np.array(control_significances))
    width = max(float(width), _MINIMUM_NOISE_WIDTH * resolve(_GUMBEL_WIDTH_FLOOR_FRACTION).value)
    return (
        float(stats.gumbel_r.sf(observed_significance, loc=location, scale=width)),
        float(stats.gumbel_r.pdf(observed_significance, loc=location, scale=width)),
    )


def _verdict_for(magnitude: float, p_value: float) -> str:
    """Turn a feature's size and p-value into a verdict, before the noise cap.

    Parameters
    ----------
    magnitude : `float`
        How far below the continuum a dip is, or above it a bump is, as a
        fraction of the continuum.
    p_value : `float`
        The chance of a result at least this significant in noise, after
        allowing for both directions.

    Returns
    -------
    verdict : `str`
        `VERDICT_DETECTED`, `VERDICT_POSSIBLE`, `VERDICT_INCONCLUSIVE` or
        `VERDICT_NOT_DETECTED`.
    """
    if magnitude >= resolve(MINIMUM_REPORTED_DEPTH).value and p_value <= resolve(DETECTED_P_VALUE).value:
        return VERDICT_DETECTED
    if magnitude >= resolve(MINIMUM_REPORTED_DEPTH).value and p_value <= resolve(POSSIBLE_P_VALUE).value:
        return VERDICT_POSSIBLE
    if (
        magnitude >= resolve(INCONCLUSIVE_MINIMUM_DEPTH).value
        and p_value <= resolve(INCONCLUSIVE_P_VALUE).value
    ):
        return VERDICT_INCONCLUSIVE
    return VERDICT_NOT_DETECTED


def _control_significances(
    wavelength_angstrom: np.ndarray,
    intensity: np.ndarray,
    half_window: float,
    resolution_element_angstrom: float,
) -> tuple[list[float], list[float]]:
    """Measure the control positions' best dip and best bump for one window.

    Parameters
    ----------
    wavelength_angstrom : `np.ndarray`
        Wavelengths, sorted, in Angstroms.
    intensity : `np.ndarray`
        The brightness at each wavelength.
    half_window : `float`
        The core's half-width, in Angstroms.
    resolution_element_angstrom : `float`
        The width of one independent measurement, in Angstroms.

    Returns
    -------
    dip_significances, bump_significances : `tuple` [`list`, `list`]
        For each control position that could be measured, the significance
        of its best dip and of its best bump (as a positive number).
    """
    center_search_tolerance_angstrom = resolve(CENTER_SEARCH_TOLERANCE_ANGSTROM).value
    settings = _dip_settings()
    step = _candidate_step(wavelength_angstrom)
    control_centers = _control_centers(
        wavelength_angstrom,
        half_window,
        center_search_tolerance_angstrom,
        resolution_element_angstrom,
    )
    # Every control's candidate centers are measured in one batch, then
    # handed back control by control.
    candidates_per_control = [
        _candidate_centers(float(control_center), center_search_tolerance_angstrom, step)
        for control_center in control_centers
    ]
    if not candidates_per_control:
        return [], []
    measurements = _measure_dips(
        wavelength_angstrom,
        intensity,
        np.concatenate(candidates_per_control),
        half_window,
        resolution_element_angstrom,
        settings,
    )
    dip_significances: list[float] = []
    bump_significances: list[float] = []
    start = 0
    for candidates in candidates_per_control:
        control_measurements = measurements[start : start + candidates.size]
        start += candidates.size
        significances = [
            measurement.significance
            for measurement in control_measurements
            if measurement is not None and measurement.continuum_measurable
        ]
        if significances:
            dip_significances.append(max(significances))
            bump_significances.append(-min(significances))
    return dip_significances, bump_significances


def detect_named_features(
    wavelength_angstrom: np.ndarray,
    intensity: np.ndarray,
    reference_spectral_type: str | None = None,
    resolution_element_angstrom: float | None = None,
    resolution_profile: ResolutionProfile | None = None,
    errors: np.ndarray | None = None,
) -> list[dict[str, object]]:
    """Test a spectrum for each named line, as absorption or as emission.

    For every feature in `NAMED_FEATURES` the spectrum is searched near
    the rest wavelength for the most significant dip and the most
    significant bump. Each is compared with control measurements from
    featureless parts of the same spectrum to get a p-value, the direction
    that stands out more is reported, and the verdict is set from its p-value
    doubled (two directions were tried).

    Parameters
    ----------
    wavelength_angstrom : `np.ndarray`
        The observed spectrum's wavelength grid, in Angstroms.
    intensity : `np.ndarray`
        The observed spectrum's brightness at each wavelength.
    reference_spectral_type : `str`, optional
        A bundled reference type (for example ``"A2V"``) saying what kind
        of star this should be. When given, each entry also says how deep
        the feature should be for that type and how likely the line is to
        be present. Leave `None` when the type is not known.
    resolution_element_angstrom : `float`, optional
        The width of one independent measurement, in Angstroms: how much
        the instrument blurs this spectrum. Defaults to
        `FALLBACK_RESOLUTION_ELEMENT_ANGSTROM`; pass the spectrum's own
        measured value when there is one (see `spectral_resolution`).
    resolution_profile : `ResolutionProfile`, optional
        How the blur changes along the spectrum, used to blur the
        reference for the expected depths (see `expected_feature_depth`).
        The observed dips are still measured at the single width above.
    errors : `np.ndarray`, optional
        The 1-sigma error of each brightness, in the same units and order as
        `intensity` (see `intensity_variance`). When given, each covered
        feature also gets an equivalent width and its error (see
        `equivalent_width`). Without it those entries are `None`. The
        verdicts and p-values never use it.

    Returns
    -------
    features : `list` [`dict`]
        One entry per named feature, most convincing first. Every entry
        has ``"feature"`` (name), ``"wavelength_angstrom"`` (its rest
        wavelength) and ``"verdict"`` (`VERDICT_DETECTED`,
        `VERDICT_POSSIBLE`, `VERDICT_INCONCLUSIVE`, `VERDICT_NOT_DETECTED`
        or `VERDICT_NOT_COVERED`). A covered feature also has
        ``"kind"`` (`KIND_ABSORPTION` for a dip, `KIND_EMISSION` for a
        bump), ``"measured_wavelength_angstrom"`` (where it is),
        ``"depth"`` (how far below the continuum a dip is, or above it a bump
        is, as a fraction of the continuum, never negative),
        ``"depth_uncertainty"``, ``"significance"``,
        ``"p_value"`` (the chance that noise like this spectrum's gives
        a dip or bump at least this significant, in either direction),
        ``"p_value_one_sided"`` (the same for the reported direction alone,
        before allowing for the two), ``"p_value_method"``
        (always ``"control_calibrated"``), ``"expected_depth"`` and
        ``"probability_present"`` (`None` without a reference type, and for
        emission: the reference spectra hold absorption only),
        ``"blended_with"`` (the name of a nearby feature that measured the
        same dip, or `None`; both keep their verdicts), ``"blend_owner"`` (the
        one of the two the star's reference type allows, or `None`; see
        `_label_features_sharing_a_dip`), ``"limited_by_noise"`` and
        ``"reason"`` (`None`, or why no depth is given).
        A feature the spectrum reaches while too few control positions fit
        (`MINIMUM_CONTROL_POSITIONS`) is `VERDICT_INCONCLUSIVE` with
        ``"limited_by_noise"`` true and a ``"reason"``, and has nothing else.
        A feature the spectrum reaches but whose level beside the line is not
        above zero by a measurable amount is `VERDICT_INCONCLUSIVE` with
        ``"limited_by_noise"`` true and a ``"reason"``, and has no depth, since
        a fraction of a continuum that is not measurable means nothing. A
        dip's ``"depth"`` is never above 1.
        A covered feature also has ``"equivalent_width_angstrom"`` (positive
        for a dip, negative for a bump), ``"equivalent_width_error_angstrom"``
        and ``"equivalent_width_window_half_width_angstrom"``, all `None`
        when no `errors` were given or the equivalent width could not be
        measured. It is measured at ``"measured_wavelength_angstrom"``.
        The probability assumes the star really is the reference type and
        the 50% and prior settings above; it is not a calibrated
        probability.
    """
    center_search_tolerance_angstrom = resolve(CENTER_SEARCH_TOLERANCE_ANGSTROM).value
    expected_depth_fractional_uncertainty = resolve(_EXPECTED_DEPTH_FRACTIONAL_UNCERTAINTY).value
    minimum_reported_depth = resolve(MINIMUM_REPORTED_DEPTH).value
    prior_present_when_expected = resolve(_PRIOR_PRESENT_WHEN_EXPECTED).value
    prior_present_when_not_expected = resolve(_PRIOR_PRESENT_WHEN_NOT_EXPECTED).value
    maximum_uncertainty_for_a_verdict = resolve(MAXIMUM_UNCERTAINTY_FOR_A_VERDICT).value
    if resolution_element_angstrom is None:
        resolution_element_angstrom = resolve(FALLBACK_RESOLUTION_ELEMENT_ANGSTROM).value
    wavelength_angstrom = np.asarray(wavelength_angstrom, dtype=float)
    intensity = np.asarray(intensity, dtype=float)
    sample_errors = None if errors is None else np.asarray(errors, dtype=float)
    valid = np.isfinite(wavelength_angstrom) & np.isfinite(intensity)
    wavelength_angstrom = wavelength_angstrom[valid]
    intensity = intensity[valid]
    if sample_errors is not None:
        sample_errors = sample_errors[valid]
    if wavelength_angstrom.size < resolve(_MINIMUM_SPECTRUM_POINTS).value:
        return []

    order = np.argsort(wavelength_angstrom)
    wavelength_angstrom = wavelength_angstrom[order]
    intensity = intensity[order]
    if sample_errors is not None:
        sample_errors = sample_errors[order]

    entries: list[dict[str, object]] = []
    control_significances_by_window: dict[float, tuple[list[float], list[float]]] = {}
    for feature in NAMED_FEATURES:
        name = str(feature["name"])
        rest_wavelength = float(feature["wavelength_angstrom"])
        half_window = float(feature["window_angstrom"])
        emission_tested = any(key in name for key in EMISSION_TESTED_FEATURES)
        entry: dict[str, object] = {
            "feature": name,
            "wavelength_angstrom": rest_wavelength,
            "verdict": VERDICT_NOT_COVERED,
        }

        observed_candidates = _candidate_dips(
            wavelength_angstrom,
            intensity,
            rest_wavelength,
            half_window,
            resolution_element_angstrom,
            center_search_tolerance_angstrom,
        )
        if not observed_candidates:
            entries.append(entry)
            continue
        measurable_candidates = [
            candidate for candidate in observed_candidates if candidate.continuum_measurable
        ]
        if not measurable_candidates:
            # The spectrum reaches the feature, but its level there is not
            # above zero by a measurable amount, so no depth can be given.
            # That is "cannot tell", with the reason, not a verdict of absent.
            entry.update({
                "verdict": VERDICT_INCONCLUSIVE,
                "limited_by_noise": True,
                "reason": _CONTINUUM_NOT_MEASURABLE_REASON,
            })
            entries.append(entry)
            continue
        observed_candidates = measurable_candidates
        # A dip is a positive significance and a bump (emission) a negative
        # one, so the best dip is the largest value and the best bump the
        # smallest.
        best_dip = max(observed_candidates, key=lambda candidate: candidate.significance)
        best_bump = min(observed_candidates, key=lambda candidate: candidate.significance)

        # Control measurements: the same search, repeated where no named
        # feature lives, in both directions. Each control's best dip and best
        # bump pool separately, to measure how wide the noise is on each side.
        # The controls depend on the spectrum and the window only, not on
        # which feature is being tested, so features that share a window
        # share one set of control measurements.
        if half_window not in control_significances_by_window:
            control_significances_by_window[half_window] = _control_significances(
                wavelength_angstrom, intensity, half_window, resolution_element_angstrom
            )
        control_dip_significances, control_bump_significances = control_significances_by_window[half_window]

        if len(control_dip_significances) < resolve(MINIMUM_CONTROL_POSITIONS).value:
            # Too few controls to measure the noise. The depth's own
            # uncertainty assumes independent noise, so it is not used
            # instead: the feature gets no verdict.
            entry.update({
                "verdict": VERDICT_INCONCLUSIVE,
                "limited_by_noise": True,
                "reason": _TOO_FEW_CONTROLS_REASON,
            })
            entries.append(entry)
            continue
        p_dip, likelihood_absent = _one_sided_p_value(best_dip.significance, control_dip_significances)
        if emission_tested:
            p_bump, _ = _one_sided_p_value(-best_bump.significance, control_bump_significances)
        else:
            p_bump = 1.0
        # The feature is reported as a bump only when the bump stands out more
        # than the dip and is itself worth reporting; otherwise it is reported
        # as the dip, the direction these lines are expected to point. Two
        # directions were tried, so the p-value pays for both: it is doubled
        # (at most 1), which keeps the chance of calling pure noise a finding
        # from doubling with it.
        bump_magnitude = -best_bump.depth
        bump_p_value = min(1.0, 2.0 * p_bump)
        is_emission = p_bump < p_dip and _verdict_for(bump_magnitude, bump_p_value) != VERDICT_NOT_DETECTED
        kind = KIND_EMISSION if is_emission else KIND_ABSORPTION
        observed = best_bump if is_emission else best_dip
        magnitude = bump_magnitude if is_emission else observed.depth
        significance = -observed.significance if is_emission else observed.significance
        p_one_sided = p_bump if is_emission else p_dip
        p_value = min(1.0, 2.0 * p_one_sided)

        expected_depth = None
        probability_present = None
        if reference_spectral_type:
            expected_depth = expected_feature_depth(
                reference_spectral_type, name, resolution_element_angstrom, resolution_profile
            )
        if expected_depth is not None and not is_emission:
            # Both hypotheses are compared on the significance scale, the
            # same scale the p-value uses, so the two numbers agree. If the
            # line is present, the significance should be near the depth the
            # reference type predicts divided by this measurement's
            # uncertainty; the spread allows one unit of measurement noise
            # plus the uncertainty in the expected depth itself. The
            # reference spectra hold absorption only, so an emission feature
            # gets no probability.
            expected_significance = max(expected_depth, 0.0) / observed.depth_uncertainty
            spread_present = math.hypot(1.0, expected_depth_fractional_uncertainty * expected_significance)
            likelihood_present = float(
                stats.norm.pdf(
                    observed.significance, loc=expected_significance, scale=max(spread_present, 1e-9)
                )
            )
            prior = (
                prior_present_when_expected
                if expected_depth >= minimum_reported_depth
                else prior_present_when_not_expected
            )
            denominator = prior * likelihood_present + (1.0 - prior) * likelihood_absent
            probability_present = float(prior * likelihood_present / denominator) if denominator > 0 else None

        verdict = _verdict_for(magnitude, p_value)

        width = (
            _feature_equivalent_width(
                wavelength_angstrom,
                intensity,
                sample_errors,
                observed.center_angstrom,
                half_window,
                resolution_element_angstrom,
                resolution_profile,
            )
            if sample_errors is not None
            else None
        )

        limited_by_noise = observed.depth_uncertainty > maximum_uncertainty_for_a_verdict
        if limited_by_noise and verdict in (VERDICT_DETECTED, VERDICT_POSSIBLE):
            verdict = VERDICT_INCONCLUSIVE

        entry.update({
            "verdict": verdict,
            "kind": kind,
            "measured_wavelength_angstrom": observed.center_angstrom,
            "depth": magnitude,
            "depth_uncertainty": observed.depth_uncertainty,
            "significance": significance,
            "p_value": p_value,
            "p_value_one_sided": p_one_sided,
            "p_value_method": "control_calibrated",
            "expected_depth": expected_depth,
            "probability_present": probability_present,
            "limited_by_noise": limited_by_noise,
            "blended_with": None,
            "blend_owner": None,
            "reason": None,
            "equivalent_width_angstrom": None if width is None else width.equivalent_width_angstrom,
            "equivalent_width_error_angstrom": (
                None if width is None else width.equivalent_width_error_angstrom
            ),
            "equivalent_width_window_half_width_angstrom": (
                None if width is None else width.window_half_width_angstrom
            ),
        })
        entries.append(entry)

    _label_features_sharing_a_dip(entries, resolution_element_angstrom)

    verdict_rank = {
        VERDICT_DETECTED: 0,
        VERDICT_POSSIBLE: 1,
        VERDICT_INCONCLUSIVE: 2,
        VERDICT_NOT_DETECTED: 3,
        VERDICT_NOT_COVERED: 4,
    }
    entries.sort(key=lambda entry: (verdict_rank[str(entry["verdict"])], float(entry.get("p_value", 1.0))))
    return entries
