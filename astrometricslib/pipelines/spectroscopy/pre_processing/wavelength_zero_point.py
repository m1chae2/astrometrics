"""Measures and corrects the wavelength zero point of one spectrum.

Two measurements are made on every spectrum. The template shift fit
(`template_shift_fit`) slides the whole spectrum against reference spectra
blurred to its own line spread and finds the one additive offset that lines the
lines up. It is the main measurement. The single-line fit, described below,
measures the same offset from a few known lines and is the cross-check. When
both give an offset they must agree. No catalog value feeds either.

The pipeline turns a position along the trail into a wavelength with the
grating equation, ``wavelength = d * sin(arctan(x / L))`` (see
`optics_physics`). One fitted number, the grating distance ``L``, sets the
scale. The position ``x`` is counted from the centre of the star's zero-order
image (the undispersed image of the star). If that image is saturated, crowded
or pulled by a neighbour, the centre is wrong by a few pixels. Every wavelength
of that spectrum then shifts by the same amount. This is the zero-point error.
Nothing else in the pipeline measures it for a single spectrum.

Radial velocities (the Doppler shift of a star's motion) are not measured.
A typical star moves at about 30 km/s along the line of sight, which shifts
H-alpha by only 0.65 A. That is far below one resolution element of this
instrument (tens of Angstroms), so it cannot be told apart from the zero
point.

How the measurement works, for one spectrum:

1. For each line in `ZERO_POINT_LINES`, take the part of the spectrum around
   the line's known wavelength, leaving out the atmospheric bands (see
   `atmospheric_mask`) other than the line itself. Two side bands, one on each
   side of the search range, show the continuum (the spectrum without lines).
   A parabola fitted to them, divided out, gives the continuum-normalized
   spectrum: 1.0 where there is no line, less than 1.0 inside a dip.
2. Slide a Gaussian dip, as wide as the instrument blur at that wavelength
   (the line spread), across plus or minus one line spread around the known
   wavelength. The width is this spectrum's own measured line spread
   (`measure_line_spread`, from its trail width) when it has one. Only
   without it does the camera's stored profile (`load_line_spread_profile`)
   stand in. The stored profile is wider (42 A at H-delta, 102 at H-beta,
   148 at H-alpha) than the blur of most runs (26 to 70 A). A dip fitted
   too wide reads the line's red wing as part of it and puts its centre
   10 to 20 A too far red: the offsets came out with the wrong sign.
   The side bands follow the same width. At each position, fit the
   parabola and the dip's depth together, so the depth's error includes the
   error of the continuum under the dip. Keep the position with the strongest
   dip.
3. Keep the line only if the dip is at least `MINIMUM_LINE_SIGNIFICANCE`
   noise widths deep and its centre is inside the searched range, not on the
   edge. Noise is the scatter of the two side bands, made larger when
   neighbouring samples are correlated. Pure noise does not pass this test.
4. The line's offset is its measured centre minus its known wavelength. Its
   error is the fit error and the uncertainty of the line's own position
   (blends, stellar motion) added in quadrature.

The hydrogen (Balmer) lines are also fitted together (`fit_balmer_lines`).
Their dips share one position shift. Each has its own continuum and depth, so
the squared significances add up at each trial shift. A hydrogen line too
weak to pass step 3 alone still helps, and a spectrum of faint A stars gets
its shift from lines that would each be refused. The shared shift is the one
that the lines agree on: the best shift of the lines other than the strongest.
It must reach `MINIMUM_LINE_SIGNIFICANCE` in total and
`JOINT_REST_MINIMUM_SIGNIFICANCE` with the strongest line left out, and at
least two lines must be `LINE_CONTRIBUTION_MINIMUM_SIGNIFICANCE` deep at it.
A noise bump that carries one line cannot pass. The lines that contributed
are listed in the record, all with the shared offset. H-delta (4101.7 A) is
included. H-epsilon (3970.1 A) is not: Ca II H lies 1.6 A away, and its side
bands would start before the spectrum does.

A Be star (a hot star with a gas disc, such as gamma Cassiopeiae) shows the
hydrogen lines as bright peaks, not dips. The joint fit is therefore also made
with bumps (`emission=True`), with the same limits and the same tests, and the
fit with the larger total significance is kept. A bump's centre is not the
star's rest wavelength exactly (the disc is not still), which the 2 A rest
uncertainty only partly covers.

The type of the star is not known at this stage, so every line is tried and
only the lines that pass are counted. A cool star has no H-gamma, and the test
rejects it; its Mg b and Na D carry the shift instead.

The lines' offset is the error-weighted mean of the independent
measurements: the whole hydrogen fit counts as one, and each other line as
one (`independent_line_count`; the record's `line_count` still counts the
entries listed). Two tests then decide whether the lines are sufficient:

* At least `MINIMUM_LINES_TO_APPLY` independent lines must be found.
* The independent measurements must agree with each other within their
  errors: a chi-square test (a sum of squared, error-scaled differences from
  the mean) with a p-value of at least `AGREEMENT_MINIMUM_P_VALUE`.

Which offset is applied (the rule is a design estimate, to be set at the #239
validation run):

1. The template shift offset is applied when its fit is well measured (see
   `template_shift_fit.fit_template_shift`) and, when the lines can check it
   (they are sufficient, or the hydrogen lines were fitted together), the two
   offsets differ by no more than
   `METHOD_AGREEMENT_MAXIMUM_SIGMAS` of their combined error. When they
   differ by more, the cause is not known (a wrong line, a wrong template or
   a stretched scale), so no offset is applied and the record says the
   methods disagree.
2. When the template fit is not well measured and the lines are sufficient,
   the lines' offset is applied.
3. Otherwise the offset is only recorded.

The record names the method that set the offset (`method`). A single line
cannot tell a zero-point error from a misidentified line, and lines that
disagree point to a wrong scale rather than a shifted one. One hydrogen line
that passes alone is recorded only when a line of another kind was also found
to compare it with. Alone, it looks the same as a noise bump.

Two checks are recorded and never applied:

* Leave one line out. For each line that reaches
  `CHECK_MINIMUM_LINE_SIGNIFICANCE` alone, the template fit is
  made again with that line's range left out, and its offset predicts where
  the line should sit. The line's own offset minus the prediction is the
  residual; their root mean square is the scatter. When the lines set the
  offset, the prediction is the mean of the other independent lines. The
  line's recorded error has `LINE_CHECK_ERROR_FLOOR_ANGSTROM` added in
  quadrature: on real spectra the lines scatter about the prediction by
  more than their fit errors allow.
* The scale check. With three or more of those lines, a straight
  line of offset against wavelength gives the stretch of the scale of this
  spectrum, in Angstroms at each line. The scale stays one value per camera.

Order in the pipeline: this runs first in `_apply_result_to_stellar_object`,
before the quantum-efficiency, instrument-response and airmass-extinction
corrections. All three of those depend on wavelength, so each needs the
corrected one. The response is fitted at fixed wavelengths: a 25 A shift would
put the response curve's features in the wrong place.

Limits of the method:

* The correction is a constant shift. The zero-order error moves the anchor,
  and the physical model turns that into a nearly constant shift, so the
  model is a good fit. A wrong ``L`` instead stretches the scale. The template
  fit then returns about the offset at the middle of the spectrum, and the
  scale check shows the stretch.
* A line cannot be measured when the true offset is larger than about one
  line spread, because the search range ends there.
* The A band of oxygen (Earth's air, 7605 A) is not an anchor. Its blurred
  centre depends on the blur and is 7609 to 7620 A, not one known value; see
  `ZERO_POINT_LINES`.
* A different feature close to a line can be mistaken for it. The G band
  (CH, 4304 A) of G and K stars lies 36 A from H-gamma. The chi-square test
  catches this only when other lines are present to disagree with it.
"""

import logging
import math
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
from scipy.stats import chi2

from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.run_bases import factor_for
from astrometricslib.models.quality.spectroscopy_quality import StageQualityMetric, metric
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    RunBasis,
    TunedParameter,
)
from astrometricslib.models.wavelength_scale import (
    WavelengthZeroPointLine,
    WavelengthZeroPointLineCheck,
    WavelengthZeroPointRecord,
)
from astrometricslib.pipelines.shared.quality.saturation import is_saturation_significant
from astrometricslib.pipelines.spectroscopy.pre_processing.atmospheric_mask import ATMOSPHERIC_BANDS_ANGSTROM
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import (
    FWHM_PER_SIGMA,
    ResolutionProfile,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.template_shift_fit import (
    TemplateShiftFit,
    fit_template_shift,
    prepare_templates,
)
from astrometricslib.utilities.exceptions import DATA_ERRORS

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ZeroPointLine:
    """A known line that can anchor the wavelength scale.

    Attributes
    ----------
    name : `str`
        The line's name.
    rest_wavelength_angstrom : `float`
        The line's wavelength in air, in Angstroms.
    intrinsic_fwhm_angstrom : `float`
        How wide the line already is before the instrument blurs it, in
        Angstroms (the full width at half the depth). A single Balmer line is
        narrow compared with the blur, so it is 0. A doublet, a triplet or a
        molecular band is wider.
    rest_uncertainty_angstrom : `float`
        How well the position of the dip is known even with a perfect
        instrument, in Angstroms. A blend of close lines has no single
        wavelength, and a star's motion toward or away from us shifts the
        line. This is added to the fit error.
    is_balmer : `bool`
        `True` for a hydrogen Balmer line. These are fitted together with one
        shared shift (see `fit_balmer_lines`).
    """

    name: str
    rest_wavelength_angstrom: float
    intrinsic_fwhm_angstrom: float
    rest_uncertainty_angstrom: float
    is_balmer: bool = False


# The lines tried on every spectrum, in order of wavelength. All wavelengths
# are in air. The Balmer lines are strong in A, F and early G stars. Na D (a
# doublet at 5889.95 and 5895.92 A) and Mg b (a triplet at 5167.3, 5172.7 and
# 5183.6 A) are strong in G and K stars. The widths and uncertainties are
# judgements, not measurements: 2 A for a Balmer line (blends with metal lines
# and stellar motion up to about 100 km/s), 3 A for Na D and 4 A for Mg b.
# The O2 A band of Earth's air (7605 A) is not used. Across 10 spectra its
# measured centre sat 15 +- 3 A red of where the star's own Balmer lines
# predicted for 7605 A, and the blurred band has no single centre: it has a
# sharp edge at 7594 A and a long red tail, so the blur moves its centre
# (7609 to 7620 A). A wrong rest value would bias the offset.
#
# H-delta (4101.7 A) is the bluest Balmer line used: the stored spectra start
# at 3800 A, so it has the side band it needs.
# H-epsilon (3970.1 A) is left out. It lies 1.6 A from Ca II H, which blends
# with it, and its blue side band would start before the spectrum does.
ZERO_POINT_LINES: tuple[ZeroPointLine, ...] = (
    ZeroPointLine("H-delta", 4101.7, 0.0, 2.0, is_balmer=True),
    ZeroPointLine("H-gamma", 4340.5, 0.0, 2.0, is_balmer=True),
    ZeroPointLine("H-beta", 4861.3, 0.0, 2.0, is_balmer=True),
    ZeroPointLine("Mg b", 5175.0, 17.0, 4.0),
    ZeroPointLine("Na D", 5892.9, 6.0, 3.0),
    ZeroPointLine("H-alpha", 6562.8, 0.0, 2.0, is_balmer=True),
)

# How deep, in noise widths, a dip must be to count as a measured line. The
# noise is estimated from only 20 to 30 side-band samples, so the tail of the
# significance is heavier than a Gaussian's. Measured on synthetic noise-only
# spectra, with every line tried in each:
#
# * 1500 flat trails with Poisson and read noise, line spread 40 A (9000
#   trials): 4 reached 5.0 widths, 1 reached 5.5 (5.85), none reached 6.0.
# * 1000 sloped, curved continua with 2% white noise at 11.3 A per sample,
#   using the camera's stored line spread of 100 to 150 A (6000 trials): 1
#   reached 5.0, none reached 6.0.
#
# 6.0 keeps a margin. Real lines in a clean spectrum reach 20 or more. Not
# checked on real faint spectra, whose noise may be correlated.
MINIMUM_LINE_SIGNIFICANCE = TunedParameter(
    name="spectroscopy.minimum_line_significance",
    default=6.0,
    unit="noise sigma",
    description="How deep a dip must be to count as a measured line.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-11",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("Vega", "Mizar B", "stored spectra of two libraries"),
)

# How deep, in noise widths, the Balmer lines must still be once the strongest
# one is left out of the joint fit (see `fit_balmer_lines`). It keeps one noise
# bump, or one misidentified feature, from carrying the whole fit. The joint
# total itself is held to `MINIMUM_LINE_SIGNIFICANCE`. Set from noise-only
# spectra and faint real A-star lines.
JOINT_REST_MINIMUM_SIGNIFICANCE = TunedParameter(
    name="spectroscopy.joint_rest_minimum_significance",
    default=4.0,
    unit="noise sigma",
    description="How deep the other Balmer lines must be, together, once the strongest is left out.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-11",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("Vega", "Mizar B", "stored spectra of two libraries"),
)

# How far a Balmer line, or the other lines, may disagree with the shared
# shift, in noise widths (the square root of a difference of squared depths).
# A line is left out when its own best dip is deeper than its dip at the shared
# shift by more than this: a strong dip somewhere else is a bump or a
# misidentified feature, not this line. The shift is polished with all the
# lines only among shifts that the other lines accept within this much of their
# best. Three is the usual 99% range of one fitted value.
LINE_AGREEMENT_MAXIMUM_SIGMAS = TunedParameter(
    name="spectroscopy.line_agreement_maximum_sigmas",
    default=3.0,
    unit="noise sigma",
    description="How much deeper a Balmer line's own best dip may be than at the shared shift.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-11",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("Vega", "Mizar B", "stored spectra of two libraries"),
)

# How deep, in noise widths, a Balmer line must be at the joint shift to be
# listed as a line that contributed to it.
LINE_CONTRIBUTION_MINIMUM_SIGNIFICANCE = TunedParameter(
    name="spectroscopy.line_contribution_minimum_significance",
    default=2.0,
    unit="noise sigma",
    description="How deep a Balmer line must be at the joint shift to count as a contributing line.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-11",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("Vega", "Mizar B", "stored spectra of two libraries"),
)

# The fewest independent lines needed before the offset is removed. One line
# cannot be told apart from a misidentified feature.
MINIMUM_LINES_TO_APPLY = TunedParameter(
    name="spectroscopy.minimum_lines_to_apply",
    default=2,
    unit="count",
    description="The fewest independent lines needed before the offset is removed.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D08",
)

# The least p-value of the chi-square test for the lines to count as agreeing.
# A designed value: with it, truly agreeing lines are wrongly refused 1 time in
# 100. Not tuned on data.
AGREEMENT_MINIMUM_P_VALUE = TunedParameter(
    name="spectroscopy.agreement_minimum_p_value",
    default=0.01,
    unit="p-value",
    description="The least chi-square p-value for the lines to count as agreeing.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D08",
)

# How far the template shift offset and the lines' offset may differ before
# neither is applied, in combined 1-sigma errors. Three is the usual 99% range
# of one fitted number. A design estimate, set at the #239 validation run.
METHOD_AGREEMENT_MAXIMUM_SIGMAS = TunedParameter(
    name="spectroscopy.zero_point_method_agreement_maximum_sigmas",
    default=3.0,
    unit="sigma",
    description="How far the template shift offset and the lines' offset may differ, in combined errors.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    status=EvidenceStatus.DESIGN_ESTIMATE,
)

# How deep, in noise widths, a dip must be to take part in the two checks
# (leave one line out, and the scale check). Lower than
# `MINIMUM_LINE_SIGNIFICANCE`, because the checks only report and set nothing,
# and because the scale check needs three lines, which a spectrum of one
# hydrogen series seldom gives at 6. On the noise-only spectra behind
# `MINIMUM_LINE_SIGNIFICANCE`, 5.0 was reached 4 times in 9000 trials; 4.0 is
# reached more often, so the checks count a line only with its error, which
# includes the rest uncertainty of the line.
CHECK_MINIMUM_LINE_SIGNIFICANCE = TunedParameter(
    name="spectroscopy.zero_point_check_minimum_line_significance",
    default=4.0,
    unit="noise sigma",
    description="How deep a dip must be to take part in the leave-one-out and scale checks.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    status=EvidenceStatus.DESIGN_ESTIMATE,
)

# How far each side of a line is left out of the template fit for the
# leave-one-line-out check, in line widths (FWHM). A blurred line's wing
# reaches 3.5 sigma, which is 1.5 widths (the same figure as
# `SIDE_BAND_GAP_WIDTHS`).
LEFT_OUT_HALF_WIDTH_WIDTHS = 1.5

# An error added in quadrature (the square root of the sum of squares) to
# each line's error in the leave-one-line-out check. A line's fit error and
# rest uncertainty leave out what moves one line against the others: a small
# stretch of the scale that one offset cannot remove, and line centers pulled
# by blends. Measured on 2026-12-16 (issue #239, step 8): 154 left-out lines
# in 65 typed spectra with an applied zero point, on 13 targets. The
# residuals had an RMS of 9.9 A (robust spread 7.9 A), and divided by the
# stated errors (the line's error combined with the zero point's, median
# 4.2 A) their RMS was 2.10, so the stated errors were about two times too
# small. This floor brings that RMS to 1.00 (8.37 A); with each target held
# out the floor came out at 7.7 to 8.7 A. With it, 95% of the residuals lie
# within 2 errors and 99% within 3. The pixel is about 11 A, so the floor is
# under one pixel.
LINE_CHECK_ERROR_FLOOR_ANGSTROM = TunedParameter(
    name="spectroscopy.zero_point_line_check_error_floor_angstrom",
    default=8.4,
    unit="Å",
    description="An error added in quadrature to each line's error in the leave-one-line-out check.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    status=EvidenceStatus.MEASURED,
    measured_on=(
        "154 left-out lines in 65 spectra on 13 targets, measured 2026-12-16: residual RMS 9.9 A, "
        "RMS of residual over stated error 2.10 without the floor, 1.00 with it",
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
    allowed_range=(0.0, 30.0),
    # A sample is a left-out line. Below about 50 the RMS of the scaled
    # residuals is known only to about +-10%.
    minimum_sample=50,
)

# The limit on the size of a spectrum's offset: half a resolution element at
# 5000 A. Designed, not measured. The resolution element is about 40 A there
# (Vega: 38 to 43 A, see `spectral_resolution`), so the limit is about 20 A.
# An offset this large moves a line by half its own blur. That blur is the
# trail-width figure; the stored line-spread profile is about 105 A there, so
# the limit is stricter than half of the stored profile.
# It stands for about half a resolution element (20 on the reference setup,
# 0.46 × the spectral resolution), so it follows the spectral resolution the
# run measures.
ZERO_POINT_OFFSET_LIMIT_ANGSTROM = TunedParameter(
    name="spectroscopy.zero_point_offset_limit_angstrom",
    default=factor_for(20.0, RunBasis.SPECTRAL_RESOLUTION_ANGSTROM),
    unit="× spectral resolution",
    description="The limit on the size of a spectrum's wavelength zero-point offset.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.DETERMINED_EACH_RUN,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-D07",
    basis=RunBasis.SPECTRAL_RESOLUTION_ANGSTROM,
    reference_value=20.0,
)

# Step of the search for a line's centre, in Angstroms. Far below the fit
# errors (about 1 A or more) so that the grid does not matter.
SEARCH_STEP_ANGSTROM = 0.5

# The nearest edge of the side bands is this many effective line widths (FWHM)
# beyond the search range. That clears the Gaussian dip's wing (3.5 sigma is
# 1.5 widths) when the dip sits at the end of the search range.
SIDE_BAND_GAP_WIDTHS = TunedParameter(
    name="spectroscopy.side_band_gap_widths",
    default=1.5,
    unit="× FWHM",
    description="The nearest edge of the side bands, in effective line widths beyond the search range.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="SPE-D32",
)

# How wide each side band is, in effective line widths, and the fewest samples
# it is made to hold. The noise is estimated from the side bands, so a band
# of only a few samples gives a poor estimate. Where the samples are spaced
# widely compared with the line (a narrow line spread), the band is made wide
# enough for `MINIMUM_NOISE_SAMPLES_PER_SIDE`. Where the line spread is broad
# (the stored profile gives 100 to 150 A), 1.5 widths already hold plenty, and
# a wider band would reach other lines.
SIDE_BAND_WIDTH_WIDTHS = TunedParameter(
    name="spectroscopy.side_band_width_widths",
    default=1.5,
    unit="× FWHM",
    description="How wide each side band is, in effective line widths.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="SPE-D32",
)
MINIMUM_NOISE_SAMPLES_PER_SIDE = TunedParameter(
    name="spectroscopy.minimum_noise_samples_per_side",
    default=10,
    unit="count",
    description="The fewest samples each side band is made to hold.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="SPE-D32",
)

# The fewest samples in each side band, and in the line's own range. Below
# these the curve through the side bands or the dip itself is not constrained.
MINIMUM_SIDE_BAND_SAMPLES = TunedParameter(
    name="spectroscopy.minimum_side_band_samples",
    default=6,
    unit="count",
    description="The fewest samples in each side band.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="SPE-D32",
)
MINIMUM_CORE_SAMPLES = TunedParameter(
    name="spectroscopy.minimum_core_samples",
    default=6,
    unit="count",
    description="The fewest samples in the line's own range.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="SPE-D32",
)

# A side-band sample further than this many scatters from the fitted curve is
# a cosmic-ray hit or a neighbouring line, and is dropped once.
SIDE_BAND_CLIP_SIGMAS = TunedParameter(
    name="spectroscopy.side_band_clip_sigmas",
    default=4.0,
    unit="sigma",
    description="A side-band sample further than this many scatters from the fitted curve is dropped once.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="SPE-D32",
)

# The most the noise is enlarged for correlated neighbouring samples. A lag-1
# correlation of 0.8 enlarges it threefold.
MAXIMUM_NOISE_CORRELATION = TunedParameter(
    name="spectroscopy.maximum_noise_correlation",
    default=0.8,
    unit="ratio",
    description="The most the noise is enlarged for correlated neighbouring samples.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="SPE-D32",
)

# Samples must be at least this close together, in units of the dip's sigma,
# for the dip to span several samples.
MAXIMUM_SAMPLE_SPACING_SIGMAS = TunedParameter(
    name="spectroscopy.maximum_sample_spacing_sigmas",
    default=1.5,
    unit="sigma",
    description="Samples must be at least this close together for the dip to span several samples.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="SPE-D32",
)


def _line_spread_angstrom(
    rest_wavelength_angstrom: float, profile: ResolutionProfile | None, fallback_angstrom: float
) -> float:
    """Give the instrument blur (FWHM) at one wavelength.

    Parameters
    ----------
    rest_wavelength_angstrom : `float`
        The wavelength, in Angstroms.
    profile : `ResolutionProfile` or `None`
        The stored line-spread profile of the camera, if there is one.
    fallback_angstrom : `float`
        The blur to use when there is no profile.

    Returns
    -------
    spread_angstrom : `float`
        The line spread at that wavelength, in Angstroms.
    """
    if profile is None:
        return float(fallback_angstrom)
    return float(profile.at(np.array([rest_wavelength_angstrom]))[0])


def _side_band_noise(side_residuals: list[np.ndarray]) -> float | None:
    """Estimate the noise of a normalized spectrum from its side bands.

    The scatter of the side-band residuals is the noise of one sample. Samples
    next to each other can share noise, and then a dip several samples wide is
    harder to tell from noise than the scatter suggests. The estimate is made
    larger by the lag-1 correlation of the residuals: for a first-order
    autoregressive series the noise of an average grows by
    ``sqrt((1 + rho) / (1 - rho))``.

    Parameters
    ----------
    side_residuals : `list` [`numpy.ndarray`]
        The normalized residuals of each side band, in wavelength order.

    Returns
    -------
    noise : `float` or `None`
        The noise of a dip's amplitude per sample, or `None` if it cannot be
        estimated.
    """
    pooled = np.concatenate(side_residuals)
    if pooled.size < 4:
        return None
    # Three numbers were fitted (the parabola), so three degrees of freedom
    # are lost.
    scatter = float(np.sqrt(np.sum(pooled**2) / max(pooled.size - 3, 1)))
    products = 0.0
    squares = 0.0
    for residual in side_residuals:
        if residual.size >= 2:
            products += float(np.sum(residual[:-1] * residual[1:]))
            squares += float(np.sum(residual[:-1] ** 2))
    correlation = (
        min(max(products / squares, 0.0), resolve(MAXIMUM_NOISE_CORRELATION).value) if squares > 0 else 0.0
    )
    noise = scatter * math.sqrt((1.0 + correlation) / (1.0 - correlation))
    return max(noise, 1e-9)


@dataclass(frozen=True)
class _LineScan:
    """One line's dip fitted at every trial position of its centre.

    Attributes
    ----------
    shifts : `numpy.ndarray`
        The trial centres, as shifts from the known wavelength, in Angstroms.
    depths : `numpy.ndarray`
        The best dip depth (a fraction of the continuum) at each shift.
    significance : `numpy.ndarray`
        How many noise widths deep that dip is at each shift. Negative when
        the best "dip" at that shift is a bump.
    noise : `float`
        The noise of one normalized sample, from the side bands.
    sigma : `float`
        The dip's width as a Gaussian sigma, in Angstroms.
    region_offsets : `numpy.ndarray`
        The fitted samples' wavelengths minus the known wavelength.
    parabola : `numpy.ndarray`
        The continuum's three-term basis at those samples.
    dip_shapes : `numpy.ndarray`
        The unit dip at each shift, one row per shift, over the fitted samples.
    """

    shifts: np.ndarray
    depths: np.ndarray
    significance: np.ndarray
    noise: float
    sigma: float
    region_offsets: np.ndarray
    parabola: np.ndarray
    dip_shapes: np.ndarray


def _scan_line(
    wavelength_angstrom: np.ndarray,
    intensity: np.ndarray,
    line: ZeroPointLine,
    spread_angstrom: float,
    shifts: np.ndarray,
) -> _LineScan | None:
    """Fit one line's dip and its continuum at each trial centre.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The spectrum's wavelengths, in Angstroms, in increasing order. Every
        value is finite.
    intensity : `numpy.ndarray`
        The spectrum's brightness at each wavelength. Every value is finite.
    line : `ZeroPointLine`
        The line to look for.
    spread_angstrom : `float`
        The instrument blur (FWHM) at the line's wavelength, in Angstroms. It
        sets the side bands, so they clear a dip anywhere in this range.
    shifts : `numpy.ndarray`
        The trial centres, as shifts from the known wavelength, in Angstroms.

    Returns
    -------
    scan : `_LineScan` or `None`
        The fits, or `None` when the spectrum does not cover the line or its
        side bands well enough.
    """
    rest = line.rest_wavelength_angstrom
    effective_fwhm = math.hypot(spread_angstrom, line.intrinsic_fwhm_angstrom)
    sigma = effective_fwhm / FWHM_PER_SIGMA
    inner = spread_angstrom + resolve(SIDE_BAND_GAP_WIDTHS).value * effective_fwhm
    if wavelength_angstrom.size < 2:
        return None
    sample_spacing = float(np.median(np.diff(wavelength_angstrom)))
    outer = inner + max(
        resolve(SIDE_BAND_WIDTH_WIDTHS).value * effective_fwhm,
        resolve(MINIMUM_NOISE_SAMPLES_PER_SIDE).value * sample_spacing,
    )

    # Leave out the atmospheric bands, so they do not bend the continuum beside
    # the line.
    in_other_band = np.zeros(wavelength_angstrom.shape, dtype=bool)
    for _band_name, band_start, band_end in ATMOSPHERIC_BANDS_ANGSTROM:
        in_other_band |= (wavelength_angstrom >= band_start) & (wavelength_angstrom <= band_end)
    wavelength_angstrom = wavelength_angstrom[~in_other_band]
    intensity = intensity[~in_other_band]

    offsets = wavelength_angstrom - rest
    distance = np.abs(offsets)
    in_core = distance < inner
    in_side = (distance >= inner) & (distance <= outer)
    left = in_side & (offsets < 0)
    right = in_side & (offsets > 0)
    if (
        left.sum() < resolve(MINIMUM_SIDE_BAND_SAMPLES).value
        or right.sum() < resolve(MINIMUM_SIDE_BAND_SAMPLES).value
        or in_core.sum() < resolve(MINIMUM_CORE_SAMPLES).value
    ):
        return None
    if (
        np.median(np.diff(wavelength_angstrom[in_core | in_side]))
        > resolve(MAXIMUM_SAMPLE_SPACING_SIGMAS).value * sigma
    ):
        return None

    # Work with brightness in units of the side bands' median, so the numbers
    # are close to 1 whatever units the spectrum is in.
    reference = float(np.median(intensity[in_side]))
    if reference <= 0:
        return None
    scaled_brightness = intensity / reference
    scaled_offsets = offsets / outer

    # The continuum guess: a parabola through the side bands, dropping once any
    # sample far from it (a cosmic-ray hit or a neighbouring line).
    keep = in_side.copy()
    coefficients = np.polyfit(scaled_offsets[keep], scaled_brightness[keep], 2)
    residual = scaled_brightness - np.polyval(coefficients, scaled_offsets)
    # The parabola uses 3 fitted numbers, so the spread divides by n - 3.
    sample_count = int(keep.sum())
    scatter = float(np.sqrt(np.sum(residual[keep] ** 2) / (sample_count - 3))) if sample_count > 3 else 0.0
    if scatter > 0:
        keep &= np.abs(residual) <= resolve(SIDE_BAND_CLIP_SIGMAS).value * scatter
        if keep.sum() < 2 * resolve(MINIMUM_SIDE_BAND_SAMPLES).value:
            return None
        coefficients = np.polyfit(scaled_offsets[keep], scaled_brightness[keep], 2)
        residual = scaled_brightness - np.polyval(coefficients, scaled_offsets)
    noise = _side_band_noise([residual[left & keep], residual[right & keep]])
    if noise is None:
        return None

    # Fit the continuum and a Gaussian dip together. The brightness is
    # modelled as ``parabola - depth * continuum * gaussian``. For a fixed
    # centre this is linear in the parabola's three numbers and the depth.
    # Fitting them together makes the depth's error include the error of the
    # continuum under the dip. A continuum fitted first and treated as exact
    # would make noise look like lines.
    region = in_core | (in_side & keep)
    region_offsets = offsets[region]
    region_brightness = scaled_brightness[region]
    region_continuum = np.polyval(coefficients, scaled_offsets[region])
    if np.any(region_continuum <= 0):
        return None
    parabola = np.vander(scaled_offsets[region], 3)
    # M removes whatever a parabola can describe from a vector.
    remover = np.eye(region_offsets.size) - parabola @ np.linalg.pinv(parabola)
    dip_shapes = -region_continuum * np.exp(
        -0.5 * ((region_offsets[np.newaxis, :] - shifts[:, np.newaxis]) / sigma) ** 2
    )
    cleaned_shapes = dip_shapes @ remover
    shape_power = np.sum(cleaned_shapes * dip_shapes, axis=1)
    depths = (cleaned_shapes @ region_brightness) / shape_power
    return _LineScan(
        shifts=shifts,
        depths=depths,
        significance=depths * np.sqrt(shape_power) / noise,
        noise=noise,
        sigma=sigma,
        region_offsets=region_offsets,
        parabola=parabola,
        dip_shapes=dip_shapes,
    )


def _line_from_scan(
    scan: _LineScan, line: ZeroPointLine, minimum_significance: float | None = None
) -> WavelengthZeroPointLine | None:
    """Turn the strongest dip of a scan into a line measurement.

    Parameters
    ----------
    scan : `_LineScan`
        The line's fits at each trial centre.
    line : `ZeroPointLine`
        The line that was scanned.
    minimum_significance : `float`, optional
        How many noise widths deep the dip must be. `MINIMUM_LINE_SIGNIFICANCE`
        when omitted.

    Returns
    -------
    measured : `WavelengthZeroPointLine` or `None`
        The measurement, or `None` when no dip reaches
        `MINIMUM_LINE_SIGNIFICANCE` or the best position is on the edge of the
        search range.
    """
    best = int(np.argmax(scan.significance))
    if best in (0, scan.shifts.size - 1) or scan.significance[best] < (
        resolve(MINIMUM_LINE_SIGNIFICANCE).value if minimum_significance is None else minimum_significance
    ):
        return None

    # The error of the centre, with the parabola and the depth both free: how
    # fast the model changes with the centre, after taking out what the
    # parabola and the depth can absorb.
    depth = float(scan.depths[best])
    slope = depth * scan.dip_shapes[best] * (scan.region_offsets - scan.shifts[best]) / scan.sigma**2
    free_terms = np.column_stack([scan.parabola, scan.dip_shapes[best]])
    absorber = np.eye(scan.region_offsets.size) - free_terms @ np.linalg.pinv(free_terms)
    slope_power = float(slope @ absorber @ slope)
    if slope_power <= 0:
        return None
    rest = line.rest_wavelength_angstrom
    centre = rest + float(scan.shifts[best])
    centre_error = scan.noise / math.sqrt(slope_power)
    uncertainty = math.hypot(centre_error, line.rest_uncertainty_angstrom)
    return WavelengthZeroPointLine(
        name=line.name,
        rest_wavelength_angstrom=float(rest),
        measured_wavelength_angstrom=float(centre),
        offset_angstrom=float(centre - rest),
        uncertainty_angstrom=float(uncertainty),
        depth=depth,
        significance=float(scan.significance[best]),
    )


def measure_line(
    wavelength_angstrom: np.ndarray,
    intensity: np.ndarray,
    line: ZeroPointLine,
    spread_angstrom: float,
    minimum_significance: float | None = None,
) -> WavelengthZeroPointLine | None:
    """Look for one known line and measure where its dip is centred.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The spectrum's wavelengths, in Angstroms, in increasing order. Every
        value is finite.
    intensity : `numpy.ndarray`
        The spectrum's brightness at each wavelength. Every value is finite.
    line : `ZeroPointLine`
        The line to look for.
    spread_angstrom : `float`
        The instrument blur (FWHM) at the line's wavelength, in Angstroms.
        The search covers plus or minus this much around the known
        wavelength.
    minimum_significance : `float`, optional
        How many noise widths deep the dip must be.
        `MINIMUM_LINE_SIGNIFICANCE` when omitted.

    Returns
    -------
    measured : `WavelengthZeroPointLine` or `None`
        The measurement, or `None` when the spectrum does not cover the line,
        no dip reaches `MINIMUM_LINE_SIGNIFICANCE`, or the best position is on
        the edge of the search range.
    """
    shifts = np.arange(-spread_angstrom, spread_angstrom + 1e-9, SEARCH_STEP_ANGSTROM)
    scan = _scan_line(wavelength_angstrom, intensity, line, spread_angstrom, shifts)
    return None if scan is None else _line_from_scan(scan, line, minimum_significance)


def fit_balmer_lines(
    wavelength_angstrom: np.ndarray,
    intensity: np.ndarray,
    lines: list[tuple[ZeroPointLine, float]],
    emission: bool = False,
) -> tuple[list[WavelengthZeroPointLine], WavelengthZeroPointLine] | None:
    """Fit all the hydrogen lines of a spectrum together with one shared shift.

    Each line has its own continuum and its own dip depth, found as in
    `measure_line`. Only the position is shared: every dip sits at its known
    wavelength plus one common shift. At each trial shift the lines' squared
    significances add up, so a line too weak to pass alone still helps. A line
    counts at a shift only when the shift is inside its own search range.

    The shift is the one the lines agree on: the best for the sum of all lines
    but the strongest, polished with the lines that are at least
    `LINE_CONTRIBUTION_MINIMUM_SIGNIFICANCE` deep there, among the shifts that
    the other lines accept almost as well (within
    `LINE_AGREEMENT_MAXIMUM_SIGMAS`). It is accepted when three tests pass:

    * The total significance, the square root of the summed squares, reaches
      `MINIMUM_LINE_SIGNIFICANCE`.
    * With the strongest line left out, the others still reach
      `JOINT_REST_MINIMUM_SIGNIFICANCE`. One noise bump cannot pass this.
    * At least `MINIMUM_LINES_TO_APPLY` lines are each at least
      `LINE_CONTRIBUTION_MINIMUM_SIGNIFICANCE` deep at the shift.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The spectrum's wavelengths, in Angstroms, in increasing order. Every
        value is finite.
    intensity : `numpy.ndarray`
        The spectrum's brightness at each wavelength. Every value is finite.
    lines : `list` [`tuple` [`ZeroPointLine`, `float`]]
        The hydrogen lines to fit, each with the instrument blur (FWHM) at
        its wavelength, in Angstroms.
    emission : `bool`, optional
        `True` to fit bright peaks (a Be star) instead of dips. Everything
        else, the limits and the tests, is the same. The depth of an entry is
        then negative.

    Returns
    -------
    result : `tuple` or `None`
        `None` when the shift is not accepted. Otherwise the lines that
        contributed (one entry each, all with the shared offset and its
        error) and one entry for the whole fit, with the total significance.
    """
    if not lines:
        return None
    direction = -1.0 if emission else 1.0
    reach = max(spread for _line, spread in lines)
    shifts = np.arange(-reach, reach + 1e-9, SEARCH_STEP_ANGSTROM)
    scans: list[tuple[ZeroPointLine, _LineScan, np.ndarray]] = []
    for line, spread in lines:
        scan = _scan_line(wavelength_angstrom, intensity, line, spread, shifts)
        if scan is not None:
            in_range = np.abs(shifts) <= spread
            scans.append((
                line,
                scan,
                np.where(in_range, np.maximum(direction * scan.significance, 0.0), 0.0) ** 2,
            ))
    if len(scans) < resolve(MINIMUM_LINES_TO_APPLY).value:
        return None
    squares = np.array([square for _line, _scan, square in scans])
    depth_floor = resolve(LINE_CONTRIBUTION_MINIMUM_SIGNIFICANCE).value ** 2
    needed = resolve(MINIMUM_LINES_TO_APPLY).value

    # Choose the shift the lines agree on, not the one the strongest line
    # likes: the best shift for the sum of all lines but the strongest. Only
    # the lines that are at least `LINE_CONTRIBUTION_MINIMUM_SIGNIFICANCE`
    # deep there, and whose own best shift is not much deeper
    # (`LINE_AGREEMENT_MAXIMUM_SIGMAS`), are kept. A noise bump that shows
    # only at some other shift is left out. The kept lines are then polished
    # together, but only among the neighbouring shifts that the others accept
    # almost as well. A noise bump, however deep, cannot pull the shift away
    # from what the other lines show.
    rest = squares.sum(axis=0) - squares.max(axis=0)
    consensus = int(np.argmax(rest))
    kept = (squares[:, consensus] >= depth_floor) & (
        squares.max(axis=1) - squares[:, consensus] <= resolve(LINE_AGREEMENT_MAXIMUM_SIGMAS).value ** 2
    )
    if kept.sum() < needed:
        return None
    total = squares[kept].sum(axis=0)
    floor = rest[consensus] - resolve(LINE_AGREEMENT_MAXIMUM_SIGMAS).value ** 2
    low = high = consensus
    while low > 0 and rest[low - 1] >= floor:
        low -= 1
    while high < shifts.size - 1 and rest[high + 1] >= floor:
        high += 1
    best = low + int(np.argmax(total[low : high + 1]))
    if best in (0, shifts.size - 1):
        return None
    contributing = [index for index in np.flatnonzero(kept) if squares[index, best] >= depth_floor]
    strongest = max(squares[index, best] for index in contributing) if contributing else 0.0
    if (
        len(contributing) < needed
        or math.sqrt(total[best]) < resolve(MINIMUM_LINE_SIGNIFICANCE).value
        or math.sqrt(total[best] - strongest) < resolve(JOINT_REST_MINIMUM_SIGNIFICANCE).value
    ):
        return None

    # The shift's error: the stretch around the best shift where the summed
    # squares stay within 1 of their peak (a change of 1 in a chi-square is
    # one standard error), kept inside the shifts the other lines accept.
    error_low = error_high = best
    while error_low > low and total[error_low - 1] >= total[best] - 1.0:
        error_low -= 1
    while error_high < high and total[error_high + 1] >= total[best] - 1.0:
        error_high += 1
    fit_error = max(float(shifts[error_high] - shifts[error_low]) / 2.0, SEARCH_STEP_ANGSTROM / 2.0)
    shift = float(shifts[best])
    rest_uncertainty = max(scans[index][0].rest_uncertainty_angstrom for index in contributing)
    uncertainty = math.hypot(fit_error, rest_uncertainty)
    entries = [
        WavelengthZeroPointLine(
            name=scans[index][0].name,
            rest_wavelength_angstrom=float(scans[index][0].rest_wavelength_angstrom),
            measured_wavelength_angstrom=float(scans[index][0].rest_wavelength_angstrom + shift),
            offset_angstrom=shift,
            uncertainty_angstrom=float(uncertainty),
            depth=float(scans[index][1].depths[best]),
            significance=float(math.sqrt(squares[index, best])),
        )
        for index in contributing
    ]
    group = WavelengthZeroPointLine(
        name="Balmer emission lines together" if emission else "Balmer lines together",
        rest_wavelength_angstrom=float(np.mean([entry.rest_wavelength_angstrom for entry in entries])),
        measured_wavelength_angstrom=float(
            np.mean([entry.measured_wavelength_angstrom for entry in entries])
        ),
        offset_angstrom=shift,
        uncertainty_angstrom=float(uncertainty),
        depth=float(np.mean([entry.depth for entry in entries])),
        significance=float(math.sqrt(total[best])),
    )
    return entries, group


def combine_line_offsets(
    lines: list[WavelengthZeroPointLine],
) -> tuple[float, float, float | None, float | None]:
    """Combine the lines' offsets into one error-weighted mean.

    Parameters
    ----------
    lines : `list` [`WavelengthZeroPointLine`]
        At least one measured line.

    Returns
    -------
    offset : `float`
        The weighted mean of the offsets, in Angstroms. Each line's weight is
        one over its squared error.
    uncertainty : `float`
        The error of that mean, in Angstroms.
    chi_square : `float` or `None`
        The sum of the squared, error-scaled differences of the offsets from
        the mean. `None` for a single line.
    p_value : `float` or `None`
        The chance of a chi-square at least this large if the lines agree.
        `None` for a single line.
    """
    offsets = np.array([line.offset_angstrom for line in lines])
    errors = np.array([line.uncertainty_angstrom for line in lines])
    weights = 1.0 / errors**2
    mean = float(np.sum(weights * offsets) / np.sum(weights))
    uncertainty = float(1.0 / np.sqrt(np.sum(weights)))
    if len(lines) < 2:
        return mean, uncertainty, None, None
    chi_square = float(np.sum(((offsets - mean) / errors) ** 2))
    return mean, uncertainty, chi_square, float(chi2.sf(chi_square, len(lines) - 1))


def _scale_check(check_lines: list[WavelengthZeroPointLine]) -> tuple[float, float, list[float]] | None:
    """Fit a stretch of the wavelength scale from the single lines' offsets.

    A straight line of offset against wavelength is fitted with each line
    weighted by one over its squared error. A zero-point error is the same at
    every wavelength (a slope of 0). A stretched scale gives a slope.

    Parameters
    ----------
    check_lines : `list` [`WavelengthZeroPointLine`]
        The lines that reached `CHECK_MINIMUM_LINE_SIGNIFICANCE`.

    Returns
    -------
    result : `tuple` or `None`
        The slope (Angstroms of offset per Angstrom of wavelength), its
        1-sigma error, and each line's distance from the weighted mean offset
        along that fitted line, in Angstroms (the stretch at that line).
        `None` with fewer than three lines, or when they all sit at one
        wavelength.
    """
    if len(check_lines) < 3:
        return None
    wavelengths = np.array([line.rest_wavelength_angstrom for line in check_lines])
    offsets = np.array([line.offset_angstrom for line in check_lines])
    weights = 1.0 / np.array([line.uncertainty_angstrom for line in check_lines]) ** 2
    centre = float(np.sum(weights * wavelengths) / np.sum(weights))
    spread = float(np.sum(weights * (wavelengths - centre) ** 2))
    if spread <= 0:
        return None
    slope = float(np.sum(weights * (wavelengths - centre) * offsets) / spread)
    return (
        slope,
        1.0 / math.sqrt(spread),
        [float(slope * (wavelength - centre)) for wavelength in wavelengths],
    )


def _line_checks(
    check_lines: list[WavelengthZeroPointLine],
    independent: list[WavelengthZeroPointLine],
    method: str | None,
    line_widths_angstrom: dict[str, float],
    refit: Callable[[list[tuple[float, float]]], TemplateShiftFit | None],
    scale: tuple[float, float, list[float]] | None,
) -> list[WavelengthZeroPointLineCheck]:
    """Leave each single line out and predict where it should sit.

    Parameters
    ----------
    check_lines : `list` [`WavelengthZeroPointLine`]
        The lines that reached `CHECK_MINIMUM_LINE_SIGNIFICANCE`, in order
        of rest wavelength.
    independent : `list` [`WavelengthZeroPointLine`]
        The independent measurements, used when the lines set the offset.
    method : `str` or `None`
        The method that set the spectrum's offset: "template_shift", "lines"
        or `None`.
    line_widths_angstrom : `dict` [`str`, `float`]
        Each line's width (FWHM) in Angstroms, by name. A line's range for the
        template fit is `LEFT_OUT_HALF_WIDTH_WIDTHS` of these on each side.
    refit : `callable`
        Makes the template fit again with the given wavelength ranges left out.
    scale : `tuple` or `None`
        The result of `_scale_check`, in the same order as `check_lines`.

    Returns
    -------
    checks : `list` [`WavelengthZeroPointLineCheck`]
        One per single line. Each line's error is its own error with
        `LINE_CHECK_ERROR_FLOOR_ANGSTROM` added in quadrature.
    """
    error_floor = resolve(LINE_CHECK_ERROR_FLOOR_ANGSTROM).value
    checks = []
    for index, line in enumerate(check_lines):
        predicted: float | None = None
        if method == "template_shift":
            half_width = LEFT_OUT_HALF_WIDTH_WIDTHS * line_widths_angstrom[line.name]
            left_out_fit = refit([
                (
                    line.measured_wavelength_angstrom - half_width,
                    line.measured_wavelength_angstrom + half_width,
                )
            ])
            if left_out_fit is not None and left_out_fit.offset_error_angstrom is not None:
                predicted = left_out_fit.offset_angstrom
        elif method == "lines":
            others = [
                measurement
                for measurement in independent
                if measurement.name != line.name
                and not (line.name.startswith("H-") and "together" in measurement.name)
            ]
            if others:
                predicted = combine_line_offsets(others)[0]
        checks.append(
            WavelengthZeroPointLineCheck(
                name=line.name,
                rest_wavelength_angstrom=line.rest_wavelength_angstrom,
                offset_angstrom=line.offset_angstrom,
                offset_angstrom_err=math.hypot(line.uncertainty_angstrom, error_floor),
                left_out_offset_angstrom=predicted,
                left_out_residual_angstrom=None if predicted is None else line.offset_angstrom - predicted,
                scale_residual_angstrom=None if scale is None else scale[2][index],
            )
        )
    return checks


def measure_wavelength_zero_point(
    wavelength_angstrom: np.ndarray,
    intensity: np.ndarray,
    resolution_element_angstrom: float,
    line_spread_profile: ResolutionProfile | None = None,
    zero_order_saturated_pixel_fraction: float | None = None,
    intensity_error: np.ndarray | None = None,
) -> WavelengthZeroPointRecord:
    """Measure one spectrum's zero-point offset and decide whether to apply it.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The spectrum's wavelengths, in Angstroms.
    intensity : `numpy.ndarray`
        The spectrum's brightness at each wavelength. It can be in any
        units and need not be flat; each line is normalized on its own.
        Samples that are not finite are left out.
    resolution_element_angstrom : `float`
        The instrument blur (FWHM) to use at any wavelength the line-spread
        profile does not cover, and everywhere when there is no profile.
    line_spread_profile : `ResolutionProfile`, optional
        The blur at each line. Give this spectrum's own measured line spread
        (`measure_line_spread`, then `to_resolution_profile`). The camera's
        stored profile (`load_line_spread_profile`) is wider than the blur of
        most runs and biases the fitted centres toward the red.
    zero_order_saturated_pixel_fraction : `float`, optional
        The fraction of the zero-order image that was saturated, 0 to 1.
        Only recorded.
    intensity_error : `numpy.ndarray`, optional
        The 1-sigma error of each brightness, in the same units and order. It
        weights the template shift fit. When omitted, one error for every
        sample is estimated from the sample-to-sample scatter.

    Returns
    -------
    record : `WavelengthZeroPointRecord`
        The offset, its error, the method that gave it, the lines behind it,
        the two checks, and ``is_applied``. The spectrum itself is not
        changed; use `shift_wavelengths`.
    """
    wavelengths = np.asarray(wavelength_angstrom, dtype=float)
    brightness = np.asarray(intensity, dtype=float)
    errors = None if intensity_error is None else np.asarray(intensity_error, dtype=float)
    usable = np.isfinite(wavelengths) & np.isfinite(brightness)
    order = np.argsort(wavelengths[usable])
    wavelengths = wavelengths[usable][order]
    brightness = brightness[usable][order]
    if errors is not None:
        errors = errors[usable][order] if errors.shape == usable.shape else None

    entries: list[WavelengthZeroPointLine] = []
    independent: list[WavelengthZeroPointLine] = []
    check_lines: list[WavelengthZeroPointLine] = []
    line_widths: dict[str, float] = {}
    template_fit: TemplateShiftFit | None = None
    refit = None
    if wavelengths.size >= 2 * resolve(MINIMUM_SIDE_BAND_SAMPLES).value + resolve(MINIMUM_CORE_SAMPLES).value:
        metals: list[WavelengthZeroPointLine] = []
        single_balmer: list[WavelengthZeroPointLine] = []
        balmer_with_spread: list[tuple[ZeroPointLine, float]] = []
        for line in ZERO_POINT_LINES:
            spread = _line_spread_angstrom(
                line.rest_wavelength_angstrom, line_spread_profile, resolution_element_angstrom
            )
            line_widths[line.name] = math.hypot(spread, line.intrinsic_fwhm_angstrom)
            if line.is_balmer:
                balmer_with_spread.append((line, spread))
            try:
                measured = measure_line(
                    wavelengths,
                    brightness,
                    line,
                    spread,
                    min(
                        resolve(CHECK_MINIMUM_LINE_SIGNIFICANCE).value,
                        resolve(MINIMUM_LINE_SIGNIFICANCE).value,
                    ),
                )
            except DATA_ERRORS as error:
                # A line that cannot be fitted is a line not found. It must
                # not stop the spectrum's other processing.
                logger.debug("Zero-point line %s could not be fitted: %s", line.name, error)
                continue
            if measured is None:
                continue
            check_lines.append(measured)
            if measured.significance >= resolve(MINIMUM_LINE_SIGNIFICANCE).value:
                (single_balmer if line.is_balmer else metals).append(measured)
        balmer_fit = None
        for is_emission in (False, True):
            try:
                candidate = fit_balmer_lines(
                    wavelengths, brightness, balmer_with_spread, emission=is_emission
                )
            except DATA_ERRORS as error:
                logger.debug("The joint Balmer fit (emission %s) could not be made: %s", is_emission, error)
                continue
            # The dips and the peaks are tried on every spectrum; the fit
            # that stands out more from the noise is the star's.
            if candidate is not None and (
                balmer_fit is None or candidate[1].significance > balmer_fit[1].significance
            ):
                balmer_fit = candidate
        hydrogen_entries, hydrogen_groups = _choose_hydrogen(single_balmer, balmer_fit, len(metals))
        entries = sorted(hydrogen_entries + metals, key=lambda entry: entry.rest_wavelength_angstrom)
        independent = hydrogen_groups + metals
        check_lines.sort(key=lambda entry: entry.rest_wavelength_angstrom)

        try:
            templates = prepare_templates(
                resolution_element_angstrom,
                line_spread_profile,
                (float(wavelengths.min()), float(wavelengths.max())),
            )

            def refit(excluded: list[tuple[float, float]]) -> TemplateShiftFit | None:
                """Make the template shift fit with some ranges left out.

                Parameters
                ----------
                excluded : `list` [`tuple` [`float`, `float`]]
                    The ranges to leave out, in Angstroms.

                Returns
                -------
                fit : `TemplateShiftFit` or `None`
                    The fit, or `None` when it cannot be made.
                """
                return fit_template_shift(
                    wavelengths,
                    brightness,
                    templates,
                    resolution_element_angstrom,
                    errors,
                    excluded,
                )

            template_fit = refit([])
        except DATA_ERRORS as error:
            # A fit that cannot be made is a fit not found.
            logger.debug("The template shift fit could not be made: %s", error)

    saturation_flag = (
        None
        if zero_order_saturated_pixel_fraction is None
        else bool(is_saturation_significant(float(zero_order_saturated_pixel_fraction)))
    )
    saturation_fraction = (
        None if zero_order_saturated_pixel_fraction is None else float(zero_order_saturated_pixel_fraction)
    )
    if not entries and template_fit is None:
        return WavelengthZeroPointRecord(
            zero_order_saturated_pixel_fraction=saturation_fraction, is_zero_order_saturated=saturation_flag
        )

    line_offset = line_error = chi_square = p_value = None
    lines_are_sufficient = False
    if independent:
        line_offset, line_error, chi_square, p_value = combine_line_offsets(independent)
        lines_are_sufficient = len(independent) >= resolve(MINIMUM_LINES_TO_APPLY).value and (
            p_value is None or p_value >= resolve(AGREEMENT_MINIMUM_P_VALUE).value
        )
    # The lines can check the template fit when they are sufficient, or when
    # the hydrogen lines were fitted together (that fit needs two lines of its
    # own).
    cross_check_available = lines_are_sufficient or any("together" in line.name for line in independent)
    # The references are absorption-line spectra and do not model emission.
    # When the hydrogen lines were accepted as bright peaks, the template
    # offset is not used.
    lines_are_emission = any("emission" in line.name for line in independent)
    reason: str | None = None
    if lines_are_emission and template_fit is not None:
        reason = (
            "the hydrogen lines are in emission, which the absorption-line references do not model; "
            "the template offset was not used"
        )
    template_is_good = template_fit is not None and template_fit.is_well_measured and not lines_are_emission
    template_error = None if template_fit is None else template_fit.offset_error_angstrom

    methods_agree = None
    difference = None
    if template_is_good and template_fit is not None and template_error is not None:
        if line_offset is not None and line_error is not None:
            difference = template_fit.offset_angstrom - line_offset
            if cross_check_available:
                methods_agree = bool(
                    abs(difference)
                    <= resolve(METHOD_AGREEMENT_MAXIMUM_SIGMAS).value * math.hypot(template_error, line_error)
                )
        method: str | None = "template_shift"
        offset, uncertainty = template_fit.offset_angstrom, template_error
        is_applied = methods_agree is not False
    elif line_offset is not None and line_error is not None:
        method, offset, uncertainty = "lines", line_offset, line_error
        is_applied = lines_are_sufficient
    else:
        method, offset, uncertainty, is_applied = None, None, None, False

    scale = _scale_check(check_lines)
    checks = (
        _line_checks(check_lines, independent, method, line_widths, refit, scale) if refit is not None else []
    )
    residuals = [
        check.left_out_residual_angstrom for check in checks if check.left_out_residual_angstrom is not None
    ]
    return WavelengthZeroPointRecord(
        offset_angstrom=offset,
        uncertainty_angstrom=uncertainty,
        line_count=len(entries),
        chi_square=chi_square,
        agreement_p_value=p_value,
        is_applied=bool(is_applied),
        zero_order_saturated_pixel_fraction=saturation_fraction,
        is_zero_order_saturated=saturation_flag,
        lines=entries,
        method=method,
        independent_line_count=len(independent),
        template_offset_angstrom=None if template_fit is None else template_fit.offset_angstrom,
        template_offset_angstrom_err=template_error,
        template_curvature_angstrom_err=None
        if template_fit is None
        else template_fit.curvature_error_angstrom,
        template_systematic_angstrom_err=(
            None if template_fit is None else template_fit.systematic_error_angstrom
        ),
        reason=reason,
        template_mismatch_angstrom_err=None if template_fit is None else template_fit.mismatch_error_angstrom,
        template_reduced_chi_square=None if template_fit is None else template_fit.reduced_chi_square,
        template_chi_square_drop=None if template_fit is None else template_fit.chi_square_drop,
        template_explained_signal_fraction=(
            None if template_fit is None else template_fit.explained_signal_fraction
        ),
        template_is_well_measured=bool(template_is_good),
        template_nuisance_name=None if template_fit is None else template_fit.template_name,
        line_offset_angstrom=line_offset,
        line_offset_angstrom_err=line_error,
        lines_are_sufficient=lines_are_sufficient,
        template_minus_line_offset_angstrom=difference,
        methods_agree=methods_agree,
        line_checks=checks,
        left_out_scatter_angstrom=(
            float(math.sqrt(np.mean(np.square(residuals)))) if len(residuals) >= 2 else None
        ),
        scale_slope=None if scale is None else scale[0],
        scale_slope_err=None if scale is None else scale[1],
    )


def _choose_hydrogen(
    single_balmer: list[WavelengthZeroPointLine],
    balmer_fit: tuple[list[WavelengthZeroPointLine], WavelengthZeroPointLine] | None,
    metal_count: int,
) -> tuple[list[WavelengthZeroPointLine], list[WavelengthZeroPointLine]]:
    """Pick the hydrogen measurements that go into the spectrum's offset.

    The joint fit is used when it was accepted and the Balmer lines that
    passed alone (if two or more did) agree with each other. Otherwise the
    lines that passed alone stand on their own, so a disagreement between
    strong lines is still seen. One Balmer line that passed by itself is kept
    only when a metal line or the absorption band was also found, so the two
    can be compared. Alone it looks the same as a noise bump, and it is
    dropped.

    Parameters
    ----------
    single_balmer : `list` [`WavelengthZeroPointLine`]
        The Balmer lines that reached `MINIMUM_LINE_SIGNIFICANCE` alone.
    balmer_fit : `tuple` or `None`
        The result of `fit_balmer_lines`.
    metal_count : `int`
        How many lines other than Balmer lines were found.

    Returns
    -------
    entries : `list` [`WavelengthZeroPointLine`]
        The lines to record.
    independent : `list` [`WavelengthZeroPointLine`]
        The measurements that are independent of each other: the whole joint
        fit counts as one, each separate line as one.
    """
    singles_agree = True
    if len(single_balmer) >= 2:
        *_, singles_p_value = combine_line_offsets(single_balmer)
        singles_agree = (
            singles_p_value is not None and singles_p_value >= resolve(AGREEMENT_MINIMUM_P_VALUE).value
        )
    if balmer_fit is not None and singles_agree:
        return balmer_fit[0], [balmer_fit[1]]
    if len(single_balmer) >= 2 or (single_balmer and metal_count):
        return single_balmer, single_balmer
    return [], []


def shift_wavelengths(wavelength_angstrom: np.ndarray, record: WavelengthZeroPointRecord) -> np.ndarray:
    """Remove a measured zero-point offset from a set of wavelengths.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The spectrum's wavelengths, in Angstroms.
    record : `WavelengthZeroPointRecord`
        The result of `measure_wavelength_zero_point`.

    Returns
    -------
    corrected : `numpy.ndarray`
        The wavelengths minus the offset when the record says it was applied,
        and a copy of the input otherwise.
    """
    wavelengths = np.array(wavelength_angstrom, dtype=float, copy=True)
    if record.is_applied and record.offset_angstrom is not None:
        wavelengths -= record.offset_angstrom
    return wavelengths


def zero_point_metrics(record: WavelengthZeroPointRecord) -> tuple[list[StageQualityMetric], list[str]]:
    """Build the checkpoint 1 metrics and flags for a zero-point record.

    Parameters
    ----------
    record : `WavelengthZeroPointRecord`
        The result of `measure_wavelength_zero_point`.

    Returns
    -------
    metrics : `list` [`StageQualityMetric`]
        Five metrics:

        * ``wavelength_zero_point_offset_angstrom``: the size of the offset
          before correction, in Angstroms (absolute value; the sign is in the
          record). Its limit is `ZERO_POINT_OFFSET_LIMIT_ANGSTROM`, a designed
          value. `None` when no line was found.
        * ``wavelength_zero_point_signed_offset_angstrom``: the offset with its
          sign (positive means the wavelengths read too high). No limit. The
          run-level check needs the sign to compare spectra.
        * ``wavelength_zero_point_uncertainty_angstrom``: the error of the
          offset. No limit.
        * ``wavelength_zero_point_line_count``: the independent lines behind
          the offset (the whole hydrogen fit counts as one).
        * ``wavelength_zero_point_applied``: 1 when the offset was removed
          from the wavelengths, 0 when it was only measured.

        A sixth, ``wavelength_zero_point_from_neighbors`` (1), is added when
        the offset was borrowed from the stack's other stars
        (`pre_processing.neighbor_zero_point`).
    flags : `list` [`str`]
        ``wavelength_zero_point_unconstrained`` when no offset was measured,
        or only one independent line gave it;
        ``wavelength_zero_point_lines_disagree`` when an offset was measured
        but not applied (lines that disagree, or the template fit and the
        lines disagreeing); ``wavelength_zero_point_large`` when the offset is
        over its limit.
    """
    offset = metric(
        "wavelength_zero_point_offset_angstrom",
        None if record.offset_angstrom is None else abs(record.offset_angstrom),
        "angstrom",
        limit=resolve(ZERO_POINT_OFFSET_LIMIT_ANGSTROM).value,
        higher_is_better=False,
        note=(
            "absolute offset of the wavelength scale, measured from known lines; the limit is designed "
            "as half a resolution element at 5000 A (about 20 A), not measured"
        ),
    )
    metrics = [
        offset,
        metric(
            "wavelength_zero_point_signed_offset_angstrom",
            record.offset_angstrom,
            "angstrom",
            note="the same offset with its sign: positive means the wavelengths read too high",
        ),
        metric(
            "wavelength_zero_point_uncertainty_angstrom",
            record.uncertainty_angstrom,
            "angstrom",
            note="error of the offset: the fit errors and the uncertainty of the lines' rest positions",
        ),
        metric(
            "wavelength_zero_point_line_count",
            float(record.independent_line_count),
            "",
            note=(
                "independent line measurements: the hydrogen lines fitted together count as one, "
                "each other line that passed the significance test as one"
            ),
        ),
        metric(
            "wavelength_zero_point_applied",
            1.0 if record.is_applied else 0.0,
            "flag",
            note="1 when the offset was removed from the wavelengths, 0 when it was only measured",
        ),
    ]
    if record.method == "neighbors":
        # Borrowed from the other stars of the stack, so the run-level scatter
        # check (`summarize_wavelength_scale`) must not count it as a
        # measurement of this star.
        metrics.append(
            metric(
                "wavelength_zero_point_from_neighbors",
                1.0,
                "flag",
                note="1 when the offset is the shift of the stack's other stars, not this star's own",
            )
        )
    flags = []
    if record.offset_angstrom is None or (
        record.method == "lines" and record.independent_line_count < resolve(MINIMUM_LINES_TO_APPLY).value
    ):
        flags.append("wavelength_zero_point_unconstrained")
    elif not record.is_applied:
        flags.append("wavelength_zero_point_lines_disagree")
    if offset.passed is False:
        flags.append("wavelength_zero_point_large")
    return metrics, flags
