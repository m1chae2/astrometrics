"""Measures a spectrum's wavelength zero point against reference spectra.

The wavelength scale of a spectrum is counted from the star's zero-order
image (the undispersed image of the star). If that image is found a pixel or
two off, every wavelength of the spectrum is off by the same amount. This
module measures that amount from the whole spectrum, not from a few lines.

How the fit works, for one spectrum:

1. Take out the slow shape of the spectrum, which comes from the star's
   colour, the camera and the air, and keep only the lines. The slow shape
   (the pseudo-continuum) is a running median over a window several
   resolution elements wide, so a line, which is narrower, cannot pull it. The
   observed spectrum and each reference get the same treatment, so the shape
   they have left in common is the lines. A polynomial from
   `specutils.fitting.fit_generic_continuum` was tried first in the design and
   rejected: the stored spectrum at this stage still carries the camera's
   response, which a low-order polynomial cannot follow.
2. Blur each bundled reference spectrum (Pickles library) to this spectrum's
   own line spread (the blur of a point source along the trail, measured from
   the trail width). Sharper references would not match.
3. Slide the observed spectrum over a grid of additive offsets. At each
   offset, compare the observed lines with each reference's lines, on the
   OBSERVED wavelengths, with inverse-variance weights (the weight of a
   sample is one over its squared error). The reference's line depth is one
   free number, fitted at every offset, because a star's lines can be deeper
   or shallower than the reference's.
4. The best (reference, offset) pair has the lowest chi-square (the sum of
   squared, error-scaled differences). The offset is the bottom of a parabola
   fitted to the chi-square curve there. Its error is read from the curvature
   of that parabola, enlarged by the square root of the reduced chi-square
   (chi-square per degree of freedom) when that is above 1, because the
   references never match a real star exactly and the sample errors leave out
   neighbouring-sample correlation.

The reference that wins is a nuisance parameter. It lets the lines line up
well enough to see the shift. It is not the star's classification and nothing
reads it as one.

The offset is ADDITIVE: it is added to every wavelength, never multiplied. A
stretch of the scale (a wrong grating distance) is a different error. It is
measured elsewhere, from single lines, and only reported.

Atmospheric bands are left out of the comparison (`atmospheric_band_mask`),
as in the classifier, because the references have none.

Limits of the method:

* The search covers plus or minus `TEMPLATE_SHIFT_RANGE_PIXELS` samples. A
  larger zero-point error is not found, and the fit then sits on the grid
  edge and is called not well measured.
* A spectrum with few lines (a featureless hot star, a very faint star) gives
  a flat chi-square curve and is called not well measured.
* No catalog value is used. The type found is only the reference that fits
  best.
"""

import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from scipy.ndimage import median_filter, uniform_filter1d

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.atmospheric_mask import atmospheric_band_mask
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import ResolutionProfile

logger = logging.getLogger(__name__)

# How far the search for the offset goes each way, in samples. The zero-order
# centre is found to 1 to 2 pixels (11 to 22 A at 11.4 A per pixel), so 3
# leaves margin without letting the search wander onto a neighbouring line's
# wing. At 11.4 A per sample it is plus or minus 34 A.
TEMPLATE_SHIFT_RANGE_PIXELS = TunedParameter(
    name="spectroscopy.template_shift_range_pixels",
    default=3.0,
    unit="samples",
    description="How far the template shift fit searches each way, in samples.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    status=EvidenceStatus.DESIGN_ESTIMATE,
)

# The step of the search, in samples. A well measured offset has an error of
# 0.2 to 0.5 sample, so a step of one eighth of a sample (1.4 A at 11.4 A per
# sample) leaves at least three grid points inside one error. The offset itself
# is the bottom of a parabola through the grid, so the step does not limit it.
TEMPLATE_SHIFT_STEP_PIXELS = TunedParameter(
    name="spectroscopy.template_shift_step_pixels",
    default=0.125,
    unit="samples",
    description="The step of the template shift fit's search, in samples.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    status=EvidenceStatus.DESIGN_ESTIMATE,
)

# The width of the running median that takes out the slow shape, in
# resolution elements. A blurred line is about two resolution elements wide
# at its foot, and a median ignores a dip that fills less than half its
# window, so 8 leaves a wide margin (320 A for a 40 A element) and still
# follows the slow tilt of the response.
CONTINUUM_WINDOW_RESOLUTION_ELEMENTS = TunedParameter(
    name="spectroscopy.template_shift_continuum_window_resolution_elements",
    default=8.0,
    unit="× resolution element",
    description="The width of the running median that takes out the slow shape, in resolution elements.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    status=EvidenceStatus.DESIGN_ESTIMATE,
)

# The fewest samples the fit needs. The fit has two free numbers (the offset
# and the line depth), and a chi-square curve from fewer than this many
# samples could not tell a shift from noise. About a tenth of a normal
# spectrum (300 to 450 samples).
MINIMUM_FIT_SAMPLES = TunedParameter(
    name="spectroscopy.template_shift_minimum_samples",
    default=30,
    unit="count",
    description="The fewest samples the template shift fit needs.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    status=EvidenceStatus.DESIGN_ESTIMATE,
)

# The curve around the minimum is fitted with a parabola over the grid points
# whose chi-square is within this much of the lowest (4 is the usual two
# standard errors of one fitted number), and at least the five points nearest
# the lowest.
CURVATURE_FIT_CHI_SQUARE_RANGE = TunedParameter(
    name="spectroscopy.template_shift_curvature_chi_square_range",
    default=4.0,
    unit="chi-square",
    description="How far above its lowest the chi-square curve is followed when its curvature is fitted.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    status=EvidenceStatus.DESIGN_ESTIMATE,
)

# A fit is called well measured only when the blur (resolution element) spans
# at least this many samples. A line narrower than that is not resolved: it
# sits in one or two samples, so its position inside a sample is lost, and a
# sharp edge the slow-shape removal leaves behind (for example at a step in
# the brightness) looks like a line. Two samples per resolution element is the
# Nyquist rate. Real spectra have 11 A samples and a 30 to 45 A blur, 2.7 to 4
# samples per element. A noiseless step sampled every 100 A with a 45 A blur
# (0.45 samples per element) otherwise passed, with a 229 A offset. Design
# estimate, set at the #239 validation run.
MINIMUM_SAMPLES_PER_RESOLUTION_ELEMENT = TunedParameter(
    name="spectroscopy.template_shift_minimum_samples_per_resolution_element",
    default=2.0,
    unit="samples",
    description="The fewest samples the blur must span for a template shift fit to count as well measured.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    status=EvidenceStatus.DESIGN_ESTIMATE,
)

# A fit is called well measured only when its offset error is at most this
# many samples. Half a sample is half the error of the zero-order centre, so a
# shift measured this well is better than the position it replaces. Set at the
# #239 validation run.
WELL_MEASURED_MAXIMUM_ERROR_PIXELS = TunedParameter(
    name="spectroscopy.template_shift_maximum_error_pixels",
    default=0.5,
    unit="samples",
    description="The largest offset error, in samples, for a template shift fit to count as well measured.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    status=EvidenceStatus.DESIGN_ESTIMATE,
)

# A fit is called well measured only when its chi-square at the best offset is
# at least this much below the middle of the chi-square curve. 25 is 5
# standard errors (a chi-square change of 1 is one standard error, and the
# change grows as the square of the distance). A flat curve, where no offset
# is better than another, has a drop near 0. Set at the #239 validation run.
WELL_MEASURED_MINIMUM_CHI_SQUARE_DROP = TunedParameter(
    name="spectroscopy.template_shift_minimum_chi_square_drop",
    default=25.0,
    unit="chi-square",
    description="The least chi-square drop for a template shift fit to count as well measured.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    status=EvidenceStatus.DESIGN_ESTIMATE,
)

# The share of the compared samples the noise is measured from: those where
# the best reference's error-scaled lines are weakest (see
# `_empirical_noise_variance`). A third keeps 100 to 150 samples of a normal
# spectrum (300 to 450 compared), and for an A star it is almost all line-free
# continuum. On synthetic stars (A, B, F, G, K and M references, white noise of
# 1% down to 0.1% of the continuum) the explained fraction measured with it
# changes by at most 0.05 across that range and is within 0.1 of the value
# from the true noise. Design estimate, set at the #239 validation run.
NOISE_SAMPLE_FRACTION = TunedParameter(
    name="spectroscopy.template_shift_noise_sample_fraction",
    default=1.0 / 3.0,
    unit="fraction",
    description="The share of samples, those with the weakest reference lines, that the noise is read from.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    status=EvidenceStatus.DESIGN_ESTIMATE,
)

# A fit is called well measured only when the best reference explains at least
# this fraction of the lines' signal. The signal is the squared, error-scaled
# line power minus the power of the noise, and the noise is measured from the
# fit's residual where the reference has its weakest lines
# (`_empirical_noise_variance`), because the stored errors of real spectra are
# too small and neighbouring samples share noise. The mismatch between the
# star and its nearest reference is left out of the noise, so for a good fit
# the fraction is the share of the signal the reference matches, and it does
# not change with the signal-to-noise ratio. (The earlier noise estimate took
# the mismatch in at moderate S/N, so the fraction fell as S/N rose: a clean
# synthetic A star scored 0.70 at 1% noise and 0.59 at 0.3%; now 0.58 and
# 0.57.) A reference that does not describe the spectrum explains little:
# under 0.05 for three unrelated dips, 0.09 to 0.23 for a Be star's four
# bright peaks (synthetic, 10 noise seeds, 3% to 0.3% noise). The plain A star
# (four hydrogen dips, unlike any bundled reference in shape) scores 0.41 to
# 0.72 at 3% noise and 0.52 to 0.59 at 1% and below, which bounds the limit
# from above.
#
# Measured 2026-12-16 (issue #239, step 8 spectra, refitted with this code) on
# all 15 Star Analyzer targets that gave spectra: 840 template fits, 154 of
# which pass the edge, error, drop and not-emission tests. 89 of those, on 13
# targets, have a cross-check from the lines (the independent lines, else the
# mean of the leave-one-out check lines); a fit agrees when the two differ by
# at most `METHOD_AGREEMENT_MAXIMUM_SIGMAS` combined errors. With the
# line-check error floor now in use, 83 agree and 6 disagree (M 27 3, Schedar
# 2, Alcor 1). Among agreeing fits the fraction no longer follows S/N (rank
# correlation +0.08; the old estimate -0.14, and -0.23 on the step-8 labels).
# The area under the curve is 0.67 (0.69 for the old fraction). Youden's J
# (agreeing fits passed minus disagreeing fits passed) peaks at 0.32 at 0.25
# and is 0.25 at 0.3; with each target held out the chosen limit is 0.25 for 12
# of 13 targets (0.75 with M 27, which holds half the disagreements, held out).
# On the labels the step-8 run stored (narrower line errors: 76 agree, 13
# disagree) J is flat, 0.14 to 0.29 from 0.25 to 0.75, and the held-out limits
# spread from 0.45 to 0.75, so the limit is only partly measured. It is set at
# 0.3: next to the J peak, clear of the synthetic Be star (0.23 at most) and
# well below the plain A star. At 0.3, 76 of 83 agreeing and 4 of 6
# disagreeing fits pass, and 125 of the 154 fits that pass the other tests.
# Too few fits disagree with the lines to measure it better; the explained
# test mainly guards against a reference that matches nothing.
WELL_MEASURED_MINIMUM_EXPLAINED_SIGNAL = TunedParameter(
    name="spectroscopy.template_shift_minimum_explained_signal",
    default=0.3,
    unit="fraction",
    description="The least fraction of the lines' signal the best reference must explain.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=(
        "89 cross-checked template fits (83 agree, 6 disagree) on 13 targets, refitted 2026-12-16: "
        "AUC 0.67, Youden J 0.32 at 0.25 (0.25 at 0.3), held-out limits 0.25 (12 targets) and 0.75 "
        "(M 27); on the step-8 stored labels (76/13) J 0.14-0.29 over 0.25-0.75; no trend with S/N",
        "Albireo",
        "Alcor",
        "Aldebaran",
        "Alhena",
        "Deneb",
        "M 13",
        "M 27",
        "M 57",
        "Mirach",
        "Mirfak",
        "Navi",
        "Schedar",
        "Vega",
    ),
)


# The references that count as acceptable fits for the mismatch error are
# those whose chi-square is within the larger of two limits of the best. The
# first is this much after the reduced chi-square scaling: 9 is three standard
# errors of one fitted number. It governs noisy spectra, where only noise
# separates the references. The second is a tenth of the best chi-square. It
# governs bright spectra, where the chi-square is dominated by how unlike the
# star each reference is, so all references of about the same quality count: on
# synthetic stars, near-best references within 2 to 5% had best offsets 3 to 5
# A apart, while a limit of 9 alone left one reference. The spread of their
# best offsets is the mismatch error. Design estimates, set at the #239
# validation run.
MISMATCH_CHI_SQUARE_RANGE = TunedParameter(
    name="spectroscopy.template_shift_mismatch_chi_square_range",
    default=9.0,
    unit="chi-square",
    description="How close to the best a reference's chi-square must be to count in the mismatch error.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    status=EvidenceStatus.DESIGN_ESTIMATE,
)


# The systematic error of the fit, in Angstroms: the RMS bias of the recovered
# offset when the true star's own reference is not in the library. Measured by
# `scripts/calibrate_template_systematic.py` on synthetic spectra: each of the
# 90 bundled references in turn made into a star with a known shift (-13.3 and
# +7.7 A), a smooth response and white noise at 1% and 0.3% of the continuum,
# then fitted with that reference left out. 307 of 360 fits were well measured
# (none of the 12 O types). RMS bias 1.72 A (1.73 A at 1% noise, 1.71 A at
# 0.3%, so it does not shrink with signal-to-noise). By class: A 1.06, F 1.18,
# G 1.65, K 1.72, B 1.99, M 2.23 A. One value is used, 1.7 A (0.15 sample at
# 11.4 A per sample). Before the term the RMS pull (bias over error) was 2.5.
# Synthetic, not real, stars.
TEMPLATE_SYSTEMATIC_ERROR_ANGSTROM = TunedParameter(
    name="spectroscopy.template_shift_systematic_error_angstrom",
    default=1.7,
    unit="angstrom",
    description="The systematic error of the template shift fit when no reference is the star.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    status=EvidenceStatus.MEASURED,
    measured_on=("synthetic spectra from the 90 bundled references, each left out",),
)

MISMATCH_CHI_SQUARE_FRACTION = TunedParameter(
    name="spectroscopy.template_shift_mismatch_chi_square_fraction",
    default=0.1,
    unit="fraction of the best chi-square",
    description="How close to the best, as a fraction, a reference must be to count in the mismatch error.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    status=EvidenceStatus.DESIGN_ESTIMATE,
)


@dataclass(frozen=True)
class PreparedTemplate:
    """One reference spectrum, blurred and with its slow shape taken out.

    Attributes
    ----------
    name : `str`
        The reference's label, such as "A0V".
    wavelength_angstrom : `numpy.ndarray`
        The reference's wavelengths, in Angstroms, in increasing order.
    lines : `numpy.ndarray`
        The reference's flux divided by its own slow shape, minus 1: zero where
        there is no line, negative inside an absorption line.
    """

    name: str
    wavelength_angstrom: np.ndarray
    lines: np.ndarray


@dataclass(frozen=True)
class TemplateShiftFit:
    """The result of sliding a spectrum against the reference spectra.

    Attributes
    ----------
    offset_angstrom : `float`
        The best offset, in Angstroms. Positive means the spectrum's
        wavelengths read too high, so subtracting it corrects them.
    offset_error_angstrom : `float` or `None`
        The 1-sigma error of the offset: the curvature, mismatch and
        systematic errors added in quadrature. `None` when the curve has no
        usable minimum.
    curvature_error_angstrom : `float` or `None`
        The error from the curvature of the best reference's chi-square
        curve, scaled by the reduced chi-square.
    systematic_error_angstrom : `float`
        `TEMPLATE_SYSTEMATIC_ERROR_ANGSTROM`, the bias measured when the
        star's own reference is not in the library.
    mismatch_error_angstrom : `float`
        The standard deviation of the best offsets of the references whose
        chi-square is within `MISMATCH_CHI_SQUARE_RANGE` or
        `MISMATCH_CHI_SQUARE_FRACTION` of the best, whichever is larger (the
        best one included). 0 when only one reference is that close.
    reduced_chi_square : `float`
        The chi-square of the best fit per degree of freedom.
    chi_square_drop : `float`
        How far the best chi-square is below the median of the curve, divided
        by the larger of 1 and the reduced chi-square.
    is_well_measured : `bool`
        `True` when the fit passed every part of the rule for a well measured
        offset (see `fit_template_shift`).
    template_name : `str`
        The reference that fitted best. A nuisance parameter, not the star's
        type.
    sample_count : `int`
        How many samples were compared.
    offsets_angstrom : `numpy.ndarray`
        The grid of offsets that was searched, in Angstroms.
    chi_square : `numpy.ndarray`
        The best reference's chi-square at each offset of the grid.
    explained_signal_fraction : `float`
        The fraction of the lines' signal (their power less the power of the
        noise measured from the residual where the reference's lines are
        weakest, see `_empirical_noise_variance`) that the best reference
        explains at the best offset, 0 to 1. For a good fit it does not
        change with the signal-to-noise ratio.
    """

    offset_angstrom: float
    offset_error_angstrom: float | None
    curvature_error_angstrom: float | None
    mismatch_error_angstrom: float
    systematic_error_angstrom: float
    reduced_chi_square: float
    chi_square_drop: float
    is_well_measured: bool
    template_name: str
    sample_count: int
    offsets_angstrom: np.ndarray
    chi_square: np.ndarray
    explained_signal_fraction: float


def _pseudo_continuum(
    wavelength_angstrom: np.ndarray, flux: np.ndarray, window_angstrom: float
) -> np.ndarray:
    """Give the slow shape of a spectrum, without its lines.

    A running median is as wide as `window_angstrom`. A line, which is
    narrower than half the window, does not move the median. The median is
    then smoothed over a third of the window so its steps do not leave
    steps in the result.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The wavelengths, in Angstroms, in increasing order.
    flux : `numpy.ndarray`
        The brightness at each wavelength.
    window_angstrom : `float`
        The width of the running median, in Angstroms.

    Returns
    -------
    shape : `numpy.ndarray`
        The slow shape at each wavelength, in the units of the flux.
    """
    spacing = float(np.median(np.diff(wavelength_angstrom)))
    median_samples = max(round(window_angstrom / spacing) | 1, 5)
    smooth_samples = max((median_samples // 3) | 1, 3)
    shape = median_filter(flux, size=median_samples, mode="nearest")
    return uniform_filter1d(shape, size=smooth_samples, mode="nearest")


def _empirical_noise_variance(lines: np.ndarray, errors: np.ndarray, residual: np.ndarray) -> float:
    """Measure the noise of one sample, in units of its stored error squared.

    The stored errors of real spectra are too small, and the noise of
    neighbouring samples is shared (the extraction spreads each pixel's light
    over two samples). So the noise is measured from the fit's residual (the
    lines minus the best reference's lines), not taken from the errors:

    * Only the samples where the best reference has its weakest lines are
      used (the `NOISE_SAMPLE_FRACTION` of the samples with the smallest
      error-scaled reference lines). No reference matches a star exactly,
      and that mismatch grows with the depth of the lines, so in the deep
      lines the residual holds mismatch as well as noise. Where the
      reference has almost no lines, the residual is the noise.
    * The noise is the median absolute deviation of those residuals, times
      1.4826 (equal to the standard deviation for Gaussian noise). The
      median ignores the few samples that hold a line the reference does
      not have, so such a line still counts as unexplained signal.

    The spread of single samples does not depend on whether neighbours share
    their noise, so no correction for that is needed. An earlier version
    measured the noise from the differences of neighbouring samples and
    divided by one minus their correlation; that correlation took in the
    smooth reference mismatch, so the noise was overstated at moderate
    signal-to-noise and the explained fraction then fell as the
    signal-to-noise rose.

    Parameters
    ----------
    lines : `numpy.ndarray`
        The compared samples' lines (brightness over slow shape, minus 1), in
        wavelength order.
    errors : `numpy.ndarray`
        Their stored 1-sigma errors, in the same units.
    residual : `numpy.ndarray`
        The lines minus the best reference's lines at the best offset.

    Returns
    -------
    noise_variance : `float`
        The variance of one sample's noise divided by its stored error
        squared. 1 when the stored errors are right.
    """
    scaled_residual = residual / errors
    scaled_model = np.abs((lines - residual) / errors)
    weakest = scaled_model <= np.quantile(scaled_model, resolve(NOISE_SAMPLE_FRACTION).value)
    quiet = scaled_residual[weakest]
    return (1.4826 * float(np.median(np.abs(quiet - np.median(quiet))))) ** 2


def prepare_templates(
    resolution_element_angstrom: float,
    line_spread_profile: ResolutionProfile | None,
    wavelength_range_angstrom: tuple[float, float],
) -> list[PreparedTemplate]:
    """Blur every bundled reference to this spectrum's line spread.

    Parameters
    ----------
    resolution_element_angstrom : `float`
        The blur (FWHM) to use everywhere the profile does not cover, and
        everywhere when there is no profile, in Angstroms.
    line_spread_profile : `ResolutionProfile` or `None`
        This spectrum's own line spread against wavelength.
    wavelength_range_angstrom : `tuple` [`float`, `float`]
        The lowest and highest wavelength the spectrum covers, in Angstroms.
        Each reference is cut to this range plus a margin, so the search and
        the running median have what they need at the ends.

    Returns
    -------
    templates : `list` [`PreparedTemplate`]
        The main-sequence and giant references, blurred, cut and with their
        slow shape taken out. Empty when the references cannot be loaded.
    """
    # Imported here: the classifier imports from this package.
    from astrometricslib.pipelines.spectroscopy.processing.spectral_classifier import (
        GIANT_REFERENCE_SPECTRAL_TYPES,
        REFERENCE_SPECTRAL_TYPES,
        blurred_reference_spectrum,
    )

    window = resolve(CONTINUUM_WINDOW_RESOLUTION_ELEMENTS).value * resolution_element_angstrom
    # The margin holds the search range (at most 4 samples of 15 A) and the
    # half window the running median needs on each side.
    margin = window + 100.0
    low = wavelength_range_angstrom[0] - margin
    high = wavelength_range_angstrom[1] + margin
    templates = []
    for spectral_type in (*REFERENCE_SPECTRAL_TYPES, *GIANT_REFERENCE_SPECTRAL_TYPES):
        wavelength, flux = blurred_reference_spectrum(
            spectral_type, resolution_element_angstrom, line_spread_profile
        )
        keep = (wavelength >= low) & (wavelength <= high) & np.isfinite(flux)
        if keep.sum() < 20:
            continue
        wavelength = wavelength[keep]
        flux = flux[keep]
        shape = _pseudo_continuum(wavelength, flux, window)
        if np.any(shape <= 0):
            continue
        templates.append(PreparedTemplate(spectral_type, wavelength, flux / shape - 1.0))
    return templates


def _fit_parabola(
    offsets: np.ndarray, scaled_chi_square: np.ndarray, lowest: int
) -> tuple[float, float | None]:
    """Find the bottom of a chi-square curve and its width.

    Parameters
    ----------
    offsets : `numpy.ndarray`
        The grid of offsets, in Angstroms.
    scaled_chi_square : `numpy.ndarray`
        The chi-square at each offset, already divided by the larger of 1
        and the reduced chi-square.
    lowest : `int`
        The index of the lowest value. It is not at either end of the grid.

    Returns
    -------
    offset : `float`
        The bottom of the parabola, in Angstroms. The grid value of the lowest
        point when the parabola has no bottom inside the points it was fitted
        to.
    error : `float` or `None`
        The 1-sigma error: one over the square root of the parabola's
        second-order term. `None` when the parabola opens downward.
    """
    limit = scaled_chi_square[lowest] + resolve(CURVATURE_FIT_CHI_SQUARE_RANGE).value
    first = lowest
    while first > 0 and scaled_chi_square[first - 1] <= limit:
        first -= 1
    last = lowest
    while last < offsets.size - 1 and scaled_chi_square[last + 1] <= limit:
        last += 1
    first = min(first, max(lowest - 2, 0))
    last = max(last, min(lowest + 2, offsets.size - 1))
    centre = float(offsets[lowest])
    x = offsets[first : last + 1] - centre
    quadratic, linear, _constant = np.polyfit(x, scaled_chi_square[first : last + 1], 2)
    if quadratic <= 0:
        return centre, None
    vertex = -linear / (2.0 * quadratic)
    if not (x[0] <= vertex <= x[-1]):
        return centre, 1.0 / math.sqrt(quadratic)
    return centre + float(vertex), 1.0 / math.sqrt(quadratic)


def fit_template_shift(
    wavelength_angstrom: np.ndarray,
    intensity: np.ndarray,
    templates: Sequence[PreparedTemplate],
    resolution_element_angstrom: float,
    intensity_error: np.ndarray | None = None,
    excluded_windows_angstrom: Sequence[tuple[float, float]] = (),
) -> TemplateShiftFit | None:
    """Measure a spectrum's additive wavelength offset against the references.

    A fit is called well measured (`TemplateShiftFit.is_well_measured`) when
    all of these hold:

    * The best offset is not on an end of the searched grid.
    * The chi-square curve has a bottom, and its width, combined with the
      mismatch between near-best references, gives an offset error of at
      most `WELL_MEASURED_MAXIMUM_ERROR_PIXELS` samples.
    * The best chi-square is at least `WELL_MEASURED_MINIMUM_CHI_SQUARE_DROP`
      below the middle of the curve.
    * The best reference explains at least
      `WELL_MEASURED_MINIMUM_EXPLAINED_SIGNAL` of the lines' signal.
    * The blur (resolution element) spans at least
      `MINIMUM_SAMPLES_PER_RESOLUTION_ELEMENT` samples, so the lines are
      resolved.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The spectrum's wavelengths, in Angstroms, in increasing order. Every
        value is finite.
    intensity : `numpy.ndarray`
        The spectrum's brightness at each wavelength. It can be in any units.
        Every value is finite.
    templates : `list` [`PreparedTemplate`]
        The references from `prepare_templates`, for this spectrum.
    resolution_element_angstrom : `float`
        The spectrum's blur, in Angstroms. It sets the width of the running
        median, and must be the one given to `prepare_templates`.
    intensity_error : `numpy.ndarray`, optional
        The 1-sigma error of each brightness. Samples without a positive
        finite error are left out. When omitted, one error for every sample
        is estimated from the sample-to-sample scatter.
    excluded_windows_angstrom : `list` [`tuple` [`float`, `float`]], optional
        Wavelength ranges to leave out of the comparison (used to leave one
        line out). Taken in the spectrum's own wavelengths, before the shift.

    Returns
    -------
    fit : `TemplateShiftFit` or `None`
        The fit, or `None` when there are too few samples, no references, or
        the slow shape is not positive.
    """
    wavelengths = np.asarray(wavelength_angstrom, dtype=float)
    brightness = np.asarray(intensity, dtype=float)
    errors = None if intensity_error is None else np.asarray(intensity_error, dtype=float)
    usable = np.isfinite(wavelengths) & np.isfinite(brightness)
    if errors is not None:
        usable &= np.isfinite(errors) & (errors > 0)
    if not templates or usable.sum() < resolve(MINIMUM_FIT_SAMPLES).value:
        return None

    # The slow shape is taken from the whole spectrum, with the atmospheric
    # bands removed first so they do not pull it down.
    kept = usable & ~atmospheric_band_mask(wavelengths)
    if kept.sum() < resolve(MINIMUM_FIT_SAMPLES).value:
        return None
    window = resolve(CONTINUUM_WINDOW_RESOLUTION_ELEMENTS).value * resolution_element_angstrom
    shape = _pseudo_continuum(wavelengths[kept], brightness[kept], window)
    # Where the slow shape is not above zero (the dark ends of a trail) a line
    # has nothing to be a fraction of, so those samples are left out.
    positive = shape > 0
    if positive.sum() < resolve(MINIMUM_FIT_SAMPLES).value:
        return None
    kept_indices = np.flatnonzero(kept)[positive]
    kept = np.zeros(kept.shape, dtype=bool)
    kept[kept_indices] = True
    shape = shape[positive]
    observed_lines = brightness[kept] / shape - 1.0
    observed_wavelengths = wavelengths[kept]
    if errors is None:
        # For white noise the difference of neighbours has sqrt(2) times the
        # noise of one sample. The median absolute deviation (times 1.4826)
        # ignores lines.
        differences = np.diff(observed_lines)
        noise = 1.4826 * float(np.median(np.abs(differences - np.median(differences)))) / math.sqrt(2.0)
        sample_errors = np.full(observed_lines.size, max(noise, 1e-6))
    else:
        sample_errors = errors[kept] / shape

    spacing = float(np.median(np.diff(observed_wavelengths)))
    reach = resolve(TEMPLATE_SHIFT_RANGE_PIXELS).value * spacing
    step = resolve(TEMPLATE_SHIFT_STEP_PIXELS).value * spacing
    offsets = np.arange(-reach, reach + step / 2.0, step)

    # Only samples that every reference covers at every offset are compared.
    # Beyond a reference's ends it would stay flat and match nothing.
    covered_low = max(template.wavelength_angstrom[0] for template in templates) + reach
    covered_high = min(template.wavelength_angstrom[-1] for template in templates) - reach
    in_window = (observed_wavelengths < covered_low) | (observed_wavelengths > covered_high)
    for window_low, window_high in excluded_windows_angstrom:
        in_window |= (observed_wavelengths >= window_low) & (observed_wavelengths <= window_high)
    compared = ~in_window
    sample_count = int(compared.sum())
    if sample_count < resolve(MINIMUM_FIT_SAMPLES).value:
        return None
    compared_wavelengths = observed_wavelengths[compared]
    compared_lines = observed_lines[compared]
    weights = 1.0 / sample_errors[compared] ** 2

    total_power = float(np.sum(weights * compared_lines**2))
    weighted_lines = weights * compared_lines

    best_name = ""
    best_curve = None
    best_model = None
    all_curves = []
    for template in templates:
        # A spectrum whose wavelengths read too high by an offset has the
        # reference's true wavelength at (read wavelength - offset).
        true_wavelengths = compared_wavelengths[np.newaxis, :] - offsets[:, np.newaxis]
        template_lines = np.interp(true_wavelengths, template.wavelength_angstrom, template.lines)
        cross = template_lines @ weighted_lines
        power = np.sum(template_lines**2 * weights[np.newaxis, :], axis=1)
        # The best depth multiplier at each offset is cross / power. It is kept
        # at 0 or above, since a reference with its lines turned upside down
        # is not the same star.
        gain = np.where(power > 0, np.maximum(cross, 0.0) ** 2 / np.where(power > 0, power, 1.0), 0.0)
        curve = total_power - gain
        all_curves.append(curve)
        if best_curve is None or float(curve.min()) < float(best_curve.min()):
            best_curve = curve
            best_name = template.name
            # The best reference's lines at its best offset, scaled by the
            # fitted depth, for the residual the noise check reads.
            index = int(np.argmin(curve))
            depth = max(float(cross[index]), 0.0) / float(power[index]) if power[index] > 0 else 0.0
            best_model = depth * template_lines[index]
    if best_curve is None or best_model is None:
        return None

    # Two numbers were fitted (the offset and the depth multiplier).
    degrees_of_freedom = sample_count - 2
    lowest = int(np.argmin(best_curve))
    reduced = float(best_curve[lowest]) / degrees_of_freedom
    scale = max(reduced, 1.0)
    scaled = best_curve / scale
    drop = float((np.median(scaled)) - scaled[lowest])
    # The noise power is measured from the fit's residual where the best
    # reference has its weakest lines, not taken from the stored errors
    # alone, so the reference mismatch is not counted as noise (see
    # `_empirical_noise_variance`).
    noise_variance = _empirical_noise_variance(
        compared_lines, sample_errors[compared], compared_lines - best_model
    )
    signal_power = total_power - degrees_of_freedom * noise_variance
    explained = (
        float(np.clip((total_power - best_curve[lowest]) / signal_power, 0.0, 1.0))
        if signal_power > 0
        else 0.0
    )
    on_edge = lowest in (0, offsets.size - 1)
    if on_edge:
        offset, error = float(offsets[lowest]), None
    else:
        offset, error = _fit_parabola(offsets, scaled, lowest)
    # The mismatch error: how much the best offset moves between the
    # references that fit almost as well as the best one.
    best_chi_square = float(best_curve[lowest])
    close = best_chi_square + max(
        resolve(MISMATCH_CHI_SQUARE_RANGE).value * scale,
        resolve(MISMATCH_CHI_SQUARE_FRACTION).value * best_chi_square,
    )
    close_offsets = []
    for curve in all_curves:
        index = int(np.argmin(curve))
        if curve[index] > close:
            continue
        if index in (0, offsets.size - 1):
            close_offsets.append(float(offsets[index]))
        else:
            close_offsets.append(_fit_parabola(offsets, curve / scale, index)[0])
    mismatch = float(np.std(close_offsets)) if len(close_offsets) > 1 else 0.0
    systematic = float(resolve(TEMPLATE_SYSTEMATIC_ERROR_ANGSTROM).value)
    combined = None if error is None else math.sqrt(error**2 + mismatch**2 + systematic**2)
    is_well_measured = bool(
        not on_edge
        and resolution_element_angstrom >= resolve(MINIMUM_SAMPLES_PER_RESOLUTION_ELEMENT).value * spacing
        and combined is not None
        and combined <= resolve(WELL_MEASURED_MAXIMUM_ERROR_PIXELS).value * spacing
        and drop >= resolve(WELL_MEASURED_MINIMUM_CHI_SQUARE_DROP).value
        and explained >= resolve(WELL_MEASURED_MINIMUM_EXPLAINED_SIGNAL).value
    )
    return TemplateShiftFit(
        offset_angstrom=offset,
        offset_error_angstrom=combined,
        curvature_error_angstrom=error,
        mismatch_error_angstrom=mismatch,
        systematic_error_angstrom=systematic,
        reduced_chi_square=reduced,
        chi_square_drop=drop,
        is_well_measured=is_well_measured,
        template_name=best_name,
        sample_count=sample_count,
        offsets_angstrom=offsets,
        chi_square=best_curve,
        explained_signal_fraction=explained,
    )
