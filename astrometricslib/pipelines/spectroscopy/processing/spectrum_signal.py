"""Tells whether an extracted spectrum contains a measurable star at all.

A star that is too faint for the frames gives a "spectrum" that is only sky
noise: after the sky is subtracted it sits on zero with random spikes above
it. The classifier and the feature detector will still return an answer for
such a spectrum (a best-matching spectral type, a "possible" line), because
they are built to rank whatever they are given. Their statistics are
calibrated for a spectrum that has a continuum to test lines against, so
this module is the check that comes first: is there a continuum at all?
"""

import math

import numpy as np

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.held_parameter_values import held_value
from astrometricslib.pipelines.spectroscopy.pre_processing.intensity_variance import (
    SIGNAL_TO_NOISE_MAXIMUM_WAVELENGTH_ANGSTROM,
    SIGNAL_TO_NOISE_MINIMUM_WAVELENGTH_ANGSTROM,
)
from astrometricslib.utilities.robust_statistics import robust_sigma

# A spectrum whose typical resolution element is less than this many times
# the scatter between neighbouring elements has no measurable continuum. The
# depth of a dip is measured against the continuum, so its uncertainty is
# about 1 / (signal-to-noise): at 2 that is 50%, which is as deep as any real
# absorption line gets, so no verdict about a line could be honest.
#
# Measured on the 170 spectra stored in the catalog on 2026-09-25 (137 on
# 2026-09-21): the two stars that are only noise (Gaia DR3
# 2097952543255224448 and 2098050434148460544, magnitude 13.6-13.7, 79-81% of
# samples at or below zero) score 0.4 and 0.3; the faintest spectra score 0.9,
# 1.4 and 2.1, then 2.3 and 2.7, and the median is 3.8. A cut of 1.5 gates the
# same four faintest stars that the earlier cut of 2.0 gated with the earlier
# estimate (which scored these 0.5, 0.7, 1.2 and 1.9, and the next ones 2.6,
# 3.1 and 3.7; the new estimate reads about 0.66 of the old one on noisy
# spectra). Only two pure-noise spectra exist in that set, so the cut is not
# tested against a broader mix of faint stars.
MINIMUM_SPECTRUM_SIGNAL_TO_NOISE = TunedParameter(
    name="spectroscopy.minimum_spectrum_signal_to_noise",
    default=1.5,
    unit="signal-to-noise",
    description="A spectrum below this signal-to-noise per resolution element has no measurable continuum.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="SPE-10",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("170 stored spectra of a library",),
)

# A spectrum below this signal-to-noise per resolution element keeps its
# extracted spectrum and its emission-line test (floor above), but gets no
# absorption-feature detection, no spectral classification and no
# response-corrected spectrum. The number is
# the same measure as the cut above (`estimate_spectrum_signal_to_noise`). It
# is higher because the cut above only asks whether a continuum exists, while
# an absorption line has to stand out of the noise.
#
# Measured by injecting 0.30-deep lines into 94 real spectra of 17 targets and
# counting how many the feature detector found (partly measured). At a
# signal-to-noise of 1.5 to 4.5, 2 of 265
# Balmer lines and 3 of 298 other lines were found; at 4.5 to 7, 2 of 35 and
# 1 of 39. Even at 35 and above the share depends on the line: the red lines
# (H-alpha, H-beta, Mg b, Na D) were found in 97 of 108 cases (0.90), the blue
# ones (H-gamma, H-delta, Ca H&K, G band) in 13 of 74 (0.18). The blue
# shortfall comes from noise at the blue end that the whole-spectrum
# signal-to-noise does not describe, extra scatter there, the rule for dips
# shared by two names, and a flaw in how the test builds blue lines; it is not
# a ceiling of the detector in general. Below about 7 no realistic line is
# found, so the absorption analysis is not run. An extended target is not held
# to this cut (see `analyze_spectrum`).
#
# 2026-12-18: the cut now reads the signal-to-noise over 4200 to 8000 A only
# (`estimate_usable_range_signal_to_noise`), not over the whole extracted
# range of 3800 to 10000 A. Beyond 8000 A the signal-to-noise is about 1 for
# every star and 24 to 35 percent of samples are at or below zero, so the whole
# range read low: the carbon star Case 634 reads 14 to 19 over 4200 to 8000 A
# but 6.4 over the whole range, and was dropped. The value 7 was measured on
# the whole-range number, so it is kept but is a design estimate until the
# injection test above is repeated on the new basis.
MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE = TunedParameter(
    name="spectroscopy.minimum_feature_analysis_signal_to_noise",
    default=7.0,
    unit="signal-to-noise",
    description=(
        "A spectrum below this signal-to-noise per resolution element, read over 4200 to 8000 A, "
        "skips feature analysis."
    ),
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="SPE-31",
    status=EvidenceStatus.DESIGN_ESTIMATE,
)

# The limit for the headline signal-to-noise, which is worked out from the
# propagated uncertainty (the spectrum's error bars) and not from the
# spectrum's own scatter. The two numbers measure the same thing on different
# scales: the propagated estimate reads about five times the post-hoc one
# (SPE-09; the median ratio of the two on stored spectra), so the post-hoc
# feature cut of 7 (`MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE`) becomes
# 7 x 5 = 35 on the propagated scale. This is a design estimate: it is the
# one number carried over by that ratio, and it has not been measured on the
# propagated scale. It is to be measured at the six-target real-data run,
# which is why `measured_on` is not set. The run's gates keep reading the
# post-hoc estimate and its own limits.
MINIMUM_PROPAGATED_SIGNAL_TO_NOISE = TunedParameter(
    name="spectroscopy.minimum_propagated_signal_to_noise",
    default=35.0,
    unit="signal-to-noise",
    description=(
        "A spectrum below this signal-to-noise per resolution element, worked out from its error bars, "
        "is named as faint in the checks of its run."
    ),
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="SPE-09",
    status=EvidenceStatus.DESIGN_ESTIMATE,
)

# Fewest usable samples, as a share of the trail, for the feature tests to be
# run. Part of a trail can run off the image or out of the camera's range;
# those samples are dropped, and what is left is a spectrum with gaps. The
# feature detector calibrates each p-value on control windows taken from the
# spectrum itself, and at least `MINIMUM_CONTROL_POSITIONS` of them are
# needed. A spectrum with only a small share of its trail left does not have
# them: a feature with too few controls gets no verdict (inconclusive, with
# the reason "too few control positions"), because a p-value that assumed
# independent Gaussian noise would over-state the significance. The value
# was chosen from two sets of evidence (partly measured; those counts were
# taken when such features still got Gaussian p-values). Real spectra whose
# trail was cut short were calibrated
# in 29 of 30 cases between a stored share of 0.25 and 0.5, and lacked
# controls at 0.249 and below (10 of 12 under 0.2). Random masking of real
# spectra was harsher: it kept every p-value calibrated in 97.5 percent of
# runs at 0.5 but only in 79 to 84 percent at 0.3 to 0.4. The floor of 0.25
# follows the real cuts and accepts that known cost. It is a share of the
# whole trail, the same measure as `valid_fraction` in the extraction
# result.
MINIMUM_FEATURE_ANALYSIS_VALID_FRACTION = TunedParameter(
    name="spectroscopy.minimum_feature_analysis_valid_fraction",
    default=0.25,
    unit="fraction",
    description="A spectrum with a smaller share of usable samples skips feature analysis.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-35",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=(
        "Alcor",
        "Albireo",
        "Aldebaran",
        "Deneb",
        "M 13",
        "M 27",
        "M 57",
        "Mirach",
        "Mirfak",
        "Navi",
        "Schedar",
        "Sirius",
        "Vega",
    ),
)

# The scatter between neighbouring elements is measured from their second
# difference (an element minus the mean of its two neighbours), which is zero
# for any straight stretch of continuum and, for white noise of standard
# deviation s, has a standard deviation of s * sqrt(1.5) (its variance is
# s^2 * (1 + 1/4 + 1/4)). Dividing by this recovers s. The scatter used to be
# what was left after subtracting a running median of five elements, but a
# median of five values that rise or fall steadily is the middle value itself,
# so on any smooth, well-measured spectrum most residuals were exactly zero,
# their median absolute deviation was zero and the result was infinite: 23 of
# the 170 stored spectra scored "infinite" and no bright star could ever be
# gated.
_SECOND_DIFFERENCE_NOISE_FACTOR = math.sqrt(1.5)

# Fewest resolution elements needed to say anything about the signal. With
# fewer, no verdict is given (the spectrum is not called empty).
_MINIMUM_ELEMENTS = TunedParameter(
    name="spectroscopy.spectrum_signal.minimum_elements",
    default=8,
    unit="count",
    description="The fewest resolution elements needed to say anything about the signal.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D38",
)


def estimate_spectrum_signal_to_noise(
    wavelength_angstrom: np.ndarray, intensity: np.ndarray, resolution_element_angstrom: float
) -> float | None:
    """Measure how strongly a spectrum stands out from its own scatter.

    The spectrum is averaged into resolution elements. The scatter is the
    robust spread of each element's second difference (its departure from
    the mean of its two neighbours, which a smooth continuum does not
    produce), scaled to the standard deviation of the noise, and the signal
    is the middle element. The result is the ratio of the two.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The spectrum's wavelengths, in Angstroms.
    intensity : `numpy.ndarray`
        The spectrum's brightness.
    resolution_element_angstrom : `float`
        The width of one resolution element, in Angstroms.

    Returns
    -------
    signal_to_noise : `float` or `None`
        The typical signal-to-noise of one resolution element: 0 when the
        middle element is not above zero, infinite only when the elements
        have no scatter at all (a perfectly straight continuum), `None` when
        there are too few elements to tell.
    """
    wavelength = np.asarray(wavelength_angstrom, dtype=float)
    values = np.asarray(intensity, dtype=float)
    finite = np.isfinite(wavelength) & np.isfinite(values)
    wavelength, values = wavelength[finite], values[finite]
    if wavelength.size == 0 or resolution_element_angstrom <= 0:
        return None
    order = np.argsort(wavelength)
    wavelength, values = wavelength[order], values[order]

    element_index = np.floor((wavelength - wavelength[0]) / resolution_element_angstrom).astype(int)
    elements = np.array([values[element_index == index].mean() for index in np.unique(element_index)])
    if elements.size < resolve(_MINIMUM_ELEMENTS).value:
        return None

    second_difference = elements[1:-1] - 0.5 * (elements[:-2] + elements[2:])
    scatter = robust_sigma(second_difference) / _SECOND_DIFFERENCE_NOISE_FACTOR
    signal = float(np.median(elements))
    if signal <= 0:
        return 0.0
    if scatter <= 0:
        return float("inf")
    return signal / scatter


def estimate_usable_range_signal_to_noise(
    wavelength_angstrom: np.ndarray, intensity: np.ndarray, resolution_element_angstrom: float
) -> float | None:
    """Measure the signal-to-noise over the usable wavelength range.

    This is `estimate_spectrum_signal_to_noise` on the samples between
    `SIGNAL_TO_NOISE_MINIMUM_WAVELENGTH_ANGSTROM` and
    `SIGNAL_TO_NOISE_MAXIMUM_WAVELENGTH_ANGSTROM` (4200 to 8000 A by
    default), the same range the stored headline signal-to-noise uses. The
    camera is nearly blind beyond 8000 A, so those samples are noise for every
    star and would pull a good spectrum below the cuts.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The spectrum's wavelengths, in Angstroms.
    intensity : `numpy.ndarray`
        The spectrum's brightness.
    resolution_element_angstrom : `float`
        The width of one resolution element, in Angstroms.

    Returns
    -------
    signal_to_noise : `float` or `None`
        As `estimate_spectrum_signal_to_noise`, for the samples in range.
    """
    wavelength = np.asarray(wavelength_angstrom, dtype=float)
    in_range = (wavelength >= held_value(SIGNAL_TO_NOISE_MINIMUM_WAVELENGTH_ANGSTROM)) & (
        wavelength <= held_value(SIGNAL_TO_NOISE_MAXIMUM_WAVELENGTH_ANGSTROM)
    )
    return estimate_spectrum_signal_to_noise(
        wavelength[in_range], np.asarray(intensity, dtype=float)[in_range], resolution_element_angstrom
    )
