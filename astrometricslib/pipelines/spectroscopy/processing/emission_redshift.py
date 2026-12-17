"""Measures the redshift of an emission-line object from its spectrum.

The redshift ``z`` is defined by wavelength: every line of the source sits
at ``(1 + z)`` times its rest wavelength. A source moving away has ``z > 0``
(lines moved to the red), one moving toward us ``z < 0``. No velocity is
given here; for any speed it would follow from the relativistic Doppler
relation (*University Physics Volume 3*, 5.7), not from ``v = c z``. Air
wavelengths are used throughout. The ratio of two air wavelengths differs
from the ratio of the vacuum ones by about 1e-6, far below what this
instrument can measure.

Only emission lines are used. They are narrow features with known rest
wavelengths. A star's absorption spectrum is not used: ordinary stellar
speeds (30 km/s is 0.65 A at H-alpha) are far below one resolution element
(tens of Angstroms).

Only a spectrum that `emission_line_detector` already called an
emission-line source, with its lines at rest, is measured. A wider search
was tried on the 207 stored spectra of the #239 copy (M 27 and Navi field
stars, none an emission source): scanning from z = -0.01 to 0.2 gave 5
stars a confident false redshift (0.016 to 0.17), from bumps between their
absorption lines that lined up with two nebula lines at some trial. So the
detector's rest-frame call is the gate, and the scan below only re-centers
lines it already saw. A source must therefore first be found as an emission
source with its lines near rest, so a source with a large redshift, such as
a quasar, whose lines sit far from rest, is not reached yet.

`spectrum_analysis.analyze_spectrum` calls this for every emission-line
source, with the zero-point shift undone, and the spectrum record stores the
number whenever there is one (a detection or an upper bound).

How the measurement works:

1. Scan. `emission_line_detector` fits each line's box at its rest
   wavelength, and it loses a line that sits more than about a third of a
   resolution element away (measured on synthetic spectra: a bright line
   15 A off drops from 345 to under 20 error bars, 25 A off it is not
   seen). The spectrum's wavelengths are divided by ``1 + z`` for each
   trial redshift and the detector is run again, with its own line list
   and its own tests. The trials cover the shifts the rest-frame call could
   have seen (see `_search_half_range`), in steps of
   `SCAN_STEP_RESOLUTION_ELEMENTS` resolution elements at the red end.
   The trial with the most detected lines (then the largest total
   significance) is kept.
2. At least `MINIMUM_REDSHIFT_LINES` separate lines (a blend counts once)
   must be detected at rest and at that trial. One line alone is refused:
   it cannot tell a shifted line from a different line at rest ([O III]
   5007 at rest looks like H-beta at z = 0.03), and one bump may be noise,
   sky light or second-order light. When the sky beside the trail is given,
   the lines it shows too are refused as nebula light first
   (`refuse_nebula_light_lines`). When another, clearly separate trial
   redshift also has enough detected lines, the answer is ambiguous and no
   redshift is given.
3. A template is built from the rest wavelengths of those lines, each
   modelled as the detector models it: a flat-topped box as wide as the
   source, softened by the instrument blur. The amount of each line group
   is fitted to the spectrum (none negative).
4. The spectrum and the template are both high-pass filtered the same way
   (a wide Gaussian smooth is subtracted), which removes the continuum.
   Applying one linear filter to both does not move the correlation peak.
5. specutils `template_correlate` slides the template against the spectrum
   in log wavelength, where a redshift is a plain shift. The highest
   correlation near the scan's trial, refined with a parabola through its
   neighbors, gives ``z``.
6. The statistical error comes from noise draws: the best model, shifted to
   ``z``, plus noise drawn from the spectrum's own uncertainty (made larger
   for noise shared by neighboring samples, as in the detector), measured
   again `NOISE_DRAW_COUNT` times. The spread of those answers is the error.
7. Cross-check: each detected line is fitted on its own (a local quadratic
   continuum plus its box, slid in ``z``). The error-weighted mean of the
   line redshifts must agree with the correlation within
   `METHOD_AGREEMENT_MAXIMUM_SIGMAS`; when it does not, no redshift is given.

The wavelength zero point. A redshift moves every line, and so does an error
in the position of the zero-order image (the point every wavelength is
counted from). The pipeline's zero-point fit (`wavelength_zero_point`)
slides the spectrum until its lines sit at rest, so on an emission-line
source it would remove the very shift measured here. The spectrum given to
this module must therefore be on the scale set by the zero-order position
alone: corrected for differential refraction, with no zero-point shift
applied. Its error is then the zero-order position error,
`ZERO_ORDER_POSITION_ERROR_PX` pixels times the Angstroms per pixel (1 to 2
pixels, 11 to 22 A, per issue #239), unless the caller passes a measured
value. The template shift fit's own systematic error (1.7 A, measured on
synthetic stars) belongs to that fit and does not apply here; added in
quadrature to 11 A it would change the error by 1%. A constant offset of
``d`` Angstroms looks like a redshift of ``d / wavelength``, which differs a
little from line to line; the error uses the lines' amplitude-weighted mean
wavelength.

Two more terms are added to the error:

* An extended source. A slitless grating makes one copy of each line for
  every part of the source, shifted by where that part sits along the
  dispersion. A line's center therefore depends on where in the source the
  line light comes from, which need not be where the zero-order centroid
  sits (a galaxy's glowing gas clouds are not at its bright core). That
  offset is unknown, so it adds `EXTENDED_SOURCE_CENTER_FRACTION` times the
  part of the box half-width beyond the instrument blur. A point source has
  no such term.
* Blends of unknown mix. H-alpha with the two [N II] lines, and the two
  [S II] lines, are fitted as one box each with fixed weights, but their
  real mix changes from object to object, which moves the blend's center.
  Each such group adds the spread of its member wavelengths divided by
  sqrt(12) (a center anywhere between its outer members). The [O III] pair
  has a mix fixed by atomic physics and adds nothing.

The smallest redshift this instrument can detect. With the zero-order error
of 1 to 2 pixels (11 to 22 A at about 11 A per pixel) and lines near
6000 A, the zero point alone gives an error of 0.0018 to 0.0037 in ``z``, so
a shift must be above about 0.004 to 0.007 to be seen at 2 sigma
(`DETECTION_SIGNIFICANCE`), before the other terms. A galaxy at z = 0.003
(15 A at H-alpha) is below it. Each result gives its own limit,
`EmissionRedshift.smallest_detectable_redshift`.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass, field, replace

import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.optimize import nnls
from scipy.stats import chi2

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import FWHM_PER_SIGMA
from astrometricslib.pipelines.spectroscopy.processing.emission_line_detector import (
    MAXIMUM_FITTED_WAVELENGTH_ANGSTROM,
    NEBULA_LINE_GROUPS,
    REGION_SHOULDER_RESOLUTION_ELEMENTS,
    VERDICT_DETECTED,
    _box_profile,
    _correlated_noise_inflation,
    detect_emission_lines,
    refuse_nebula_light_lines,
)

# The fewest separately detected lines (a blend counts once) a redshift needs.
# Two, so the lines' known spacing confirms which lines they are: one line
# cannot tell a shift from a misidentified line. The detector also needs two
# detected lines to call a source emission-line. Judgement.
MINIMUM_REDSHIFT_LINES = TunedParameter(
    name="spectroscopy.minimum_redshift_lines",
    default=2,
    unit="count",
    description="The fewest separately detected emission lines a redshift is measured from.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
)

# The scan step, in resolution elements at the red end of the fitted range.
# The detector still finds a bright line about a third of a resolution
# element off its box, so a quarter-element step (at most an eighth off)
# never steps over a line. Measured on synthetic spectra (2026-12-16).
SCAN_STEP_RESOLUTION_ELEMENTS = TunedParameter(
    name="spectroscopy.redshift_scan_step_resolution_elements",
    default=0.25,
    unit="resolution elements",
    description="The step of the emission-line redshift scan, in resolution elements.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
)

# The 1-sigma error of the zero-order position along the dispersion, in
# pixels. Issue #239 gives 1 to 2 pixels (11 to 22 A) for the zero-order
# centroid; 1.5 is the middle. A design estimate until the zero-order
# centroid error is measured (step 1 of #239); a caller with a measured
# value passes it instead.
ZERO_ORDER_POSITION_ERROR_PX = TunedParameter(
    name="spectroscopy.zero_order_position_error_px",
    default=1.5,
    unit="pixel",
    description="The 1-sigma error of the zero-order position along the dispersion.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
)

# For an extended source, the error of where the line light sits inside the
# box, as a fraction of the box half-width beyond the blur. 1 / sqrt(3) =
# 0.577 is the standard deviation of a position spread evenly over the box:
# the light could come from anywhere in it. A cautious design estimate; a
# source known to be symmetric would need less.
EXTENDED_SOURCE_CENTER_FRACTION = TunedParameter(
    name="spectroscopy.extended_source_center_fraction",
    default=0.577,
    unit="fraction",
    description="Error of where an extended source's line light sits, as a fraction of its half-width.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
)

# The high-pass filter subtracts a Gaussian smooth this many full box widths
# (box plus blur) wide (its sigma). Wide enough that a line keeps most of its
# height, narrow enough that the continuum's bend over thousands of
# Angstroms is removed. Checked on synthetic spectra with a sloped, curved
# continuum (see the tests). Design estimate.
HIGH_PASS_WIDTH_BOX_WIDTHS = TunedParameter(
    name="spectroscopy.redshift_high_pass_width_box_widths",
    default=2.0,
    unit="box widths",
    description="Sigma of the smooth removed before the redshift correlation, in full line-box widths.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
)

# How many noise draws set the statistical error. 200 draws give the spread
# to about 5% (1 / sqrt(2 * 200)).
NOISE_DRAW_COUNT = TunedParameter(
    name="spectroscopy.redshift_noise_draw_count",
    default=200,
    unit="count",
    description="How many noise draws set the statistical error of a redshift.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
)

# The correlation and the mean of the line redshifts must agree within this
# many combined error bars. Both use the same data, so they are not
# independent and their true difference is smaller than the combined error;
# 3 refuses only a clear disagreement (a wrong line, a blend pulled apart).
# Judgement.
METHOD_AGREEMENT_MAXIMUM_SIGMAS = TunedParameter(
    name="spectroscopy.redshift_method_agreement_maximum_sigmas",
    default=3.0,
    unit="sigma",
    description="How many combined error bars the correlation and line redshifts may differ by.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    status=EvidenceStatus.DESIGN_ESTIMATE,
)

# A redshift counts as detected (different from zero) when it is at least
# this many error bars from zero. 2 sigma, as the smallest detectable
# redshift is quoted. Judgement.
DETECTION_SIGNIFICANCE = TunedParameter(
    name="spectroscopy.redshift_detection_significance",
    default=2.0,
    unit="sigma",
    description="How many error bars from zero a redshift must be to count as detected.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
)

# Line groups whose members' mix changes from object to object, so the
# blend's center is not fixed: [N II] beside H-alpha, and the [S II] pair
# (its ratio depends on the gas density). The [O III] pair is fixed at 1:3
# by atomic physics.
_VARIABLE_MIX_GROUPS = ("H-alpha + [N II]", "[S II] 6717+6731")

_LineGroup = tuple[str, tuple[tuple[float, float], ...]]


@dataclass(frozen=True)
class LineRedshift:
    """The redshift of one detected line or blend, fitted on its own.

    Attributes
    ----------
    line : `str`
        The detector's name for the line or blend.
    rest_wavelength_angstrom : `float`
        The mean rest wavelength of its groups, in Angstroms.
    redshift : `float`
        The line's own redshift.
    redshift_err : `float`
        Its statistical 1-sigma error bar (no zero-point term).
    """

    line: str
    rest_wavelength_angstrom: float
    redshift: float
    redshift_err: float


@dataclass(frozen=True)
class EmissionRedshift:
    """The redshift of an emission-line source, or why there is none.

    Attributes
    ----------
    redshift : `float` or `None`
        The redshift from the template correlation. `None` when it could not
        be measured; `reason` says why.
    redshift_err : `float` or `None`
        The 1-sigma error bar: the statistical, zero-point, extended-source
        and blend terms added in quadrature. It leaves out an error in the
        wavelength scale (a stretch), which is one value per camera.
    statistical_err : `float` or `None`
        The part of the error from noise in the spectrum.
    zero_point_err : `float` or `None`
        The part from the zero-order position, in redshift.
    extended_source_err : `float` or `None`
        The part from not knowing where in an extended source the line light
        comes from, in redshift. 0 for a point source.
    blend_err : `float` or `None`
        The part from blends whose mix is not known, in redshift.
    effective_wavelength_angstrom : `float` or `None`
        The lines' amplitude-weighted mean rest wavelength. The error terms
        given in Angstroms are divided by it to turn them into redshift.
    smallest_detectable_redshift : `float` or `None`
        `DETECTION_SIGNIFICANCE` times `redshift_err`: the smallest shift
        this spectrum could tell from zero.
    is_detected : `bool`
        True when the redshift is at least `smallest_detectable_redshift`
        from zero.
    scan_redshift : `float` or `None`
        The trial redshift of the scan with the most detected lines.
    lines_used : `tuple` [`str`, ...]
        The detected lines or blends the redshift was measured from.
    line_redshifts : `tuple` [`LineRedshift`, ...]
        Each line's own redshift (the cross-check).
    line_mean_redshift, line_mean_redshift_err : `float` or `None`
        The error-weighted mean of the line redshifts, and its statistical
        error bar.
    line_agreement_p_value : `float` or `None`
        The chi-square p-value of the line redshifts around their mean. A
        small value means the lines do not share one shift. Recorded only.
    methods_agree : `bool` or `None`
        Whether the correlation and the mean line redshift agree within
        `METHOD_AGREEMENT_MAXIMUM_SIGMAS`. `None` when not compared.
    reason : `str` or `None`
        Why no redshift was given, or `None`.
    notes : `list` [`str`]
        Other remarks about the measurement.
    """

    redshift: float | None = None
    redshift_err: float | None = None
    statistical_err: float | None = None
    zero_point_err: float | None = None
    extended_source_err: float | None = None
    blend_err: float | None = None
    effective_wavelength_angstrom: float | None = None
    smallest_detectable_redshift: float | None = None
    is_detected: bool = False
    scan_redshift: float | None = None
    lines_used: tuple[str, ...] = ()
    line_redshifts: tuple[LineRedshift, ...] = ()
    line_mean_redshift: float | None = None
    line_mean_redshift_err: float | None = None
    line_agreement_p_value: float | None = None
    methods_agree: bool | None = None
    reason: str | None = None
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _PreparedSpectrum:
    """The usable samples of a spectrum, in wavelength order.

    Attributes
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The wavelengths, in Angstroms.
    flux : `numpy.ndarray`
        The brightness at each wavelength.
    flux_err : `numpy.ndarray`
        The 1-sigma error bar of each brightness.
    angstrom_per_sample : `float`
        The median spacing of the samples.
    selection : `numpy.ndarray`
        The indices of these samples in the original spectrum, in order.
    """

    wavelength_angstrom: np.ndarray
    flux: np.ndarray
    flux_err: np.ndarray
    angstrom_per_sample: float
    selection: np.ndarray


@dataclass(frozen=True)
class _ScanTrial:
    """The detector's answer at one trial redshift.

    Attributes
    ----------
    redshift : `float`
        The trial redshift.
    detected : `list` [`dict`]
        The detector's entries with verdict detected.
    total_significance : `float`
        The sum of their significances.
    """

    redshift: float
    detected: list[dict[str, object]]
    total_significance: float


def _group_members(group_names: Sequence[str]) -> list[_LineGroup]:
    """Look up the member lines of each named line group.

    Parameters
    ----------
    group_names : `Sequence` [`str`]
        Names from `NEBULA_LINE_GROUPS`.

    Returns
    -------
    groups : `list` [`tuple`]
        ``(name, ((rest wavelength, weight), ...))`` for each known name.
    """
    known = dict(NEBULA_LINE_GROUPS)
    return [(name, known[name]) for name in group_names if name in known]


def _group_profile(
    wavelength_angstrom: np.ndarray,
    members: tuple[tuple[float, float], ...],
    redshift: float,
    half_width_angstrom: float,
    blur_sigma_angstrom: float,
) -> np.ndarray:
    """Model one line group, shifted by a redshift, as the detector does.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The observed wavelengths to evaluate the model at.
    members : `tuple` [`tuple` [`float`, `float`], ...]
        The group's (rest wavelength, weight) pairs.
    redshift : `float`
        The shift: each member sits at its rest wavelength times ``1 + z``.
    half_width_angstrom : `float`
        Half the width of each box, as observed.
    blur_sigma_angstrom : `float`
        The Gaussian softening of the box edges, as observed.

    Returns
    -------
    profile : `numpy.ndarray`
        The weighted mean of the members' boxes, peak height near 1.
    """
    total_weight = sum(weight for _, weight in members)
    profile = np.zeros_like(wavelength_angstrom)
    for rest_wavelength, weight in members:
        profile += weight * _box_profile(
            wavelength_angstrom, rest_wavelength * (1.0 + redshift), half_width_angstrom, blur_sigma_angstrom
        )
    return profile / total_weight


def _group_center(members: tuple[tuple[float, float], ...]) -> float:
    """Give a group's weighted mean rest wavelength.

    Parameters
    ----------
    members : `tuple` [`tuple` [`float`, `float`], ...]
        The group's (rest wavelength, weight) pairs.

    Returns
    -------
    center_angstrom : `float`
        The weighted mean rest wavelength, in Angstroms.
    """
    return sum(rest * weight for rest, weight in members) / sum(weight for _, weight in members)


def _prepare(spectrum: object) -> _PreparedSpectrum | str:
    """Take the usable samples out of a specutils spectrum.

    Parameters
    ----------
    spectrum : `specutils.Spectrum`
        The spectrum, with wavelengths in any length unit and an uncertainty.

    Returns
    -------
    prepared : `_PreparedSpectrum` or `str`
        The usable samples, or the reason there are not enough.
    """
    uncertainty = getattr(spectrum, "uncertainty", None)
    if uncertainty is None:
        return "the spectrum has no uncertainty, so a redshift error cannot be given"
    wavelengths = np.asarray(spectrum.spectral_axis.to_value("Angstrom"), dtype=float)  # type: ignore[attr-defined]
    flux = np.asarray(getattr(spectrum.flux, "value", spectrum.flux), dtype=float)  # type: ignore[attr-defined]
    errors = np.asarray(uncertainty.array, dtype=float)
    usable = (
        np.isfinite(wavelengths)
        & np.isfinite(flux)
        & np.isfinite(errors)
        & (errors > 0.0)
        & (wavelengths <= resolve(MAXIMUM_FITTED_WAVELENGTH_ANGSTROM).value)
    )
    mask = getattr(spectrum, "mask", None)
    if mask is not None:
        usable &= ~np.asarray(mask, dtype=bool)
    selection = np.flatnonzero(usable)
    selection = selection[np.argsort(wavelengths[selection])]
    if selection.size < 3:
        return "too few usable samples to measure a shift"
    ordered = wavelengths[selection]
    spacing = float(np.median(np.diff(ordered)))
    if spacing <= 0.0:
        return "the spectrum's wavelengths do not increase"
    return _PreparedSpectrum(ordered, flux[selection], errors[selection], spacing, selection)


def _high_pass(values: np.ndarray, sigma_samples: float) -> np.ndarray:
    """Remove the slowly changing part of an array.

    Parameters
    ----------
    values : `numpy.ndarray`
        The values, in wavelength order.
    sigma_samples : `float`
        The Gaussian smoothing width, in samples.

    Returns
    -------
    filtered : `numpy.ndarray`
        The values minus their Gaussian smooth.
    """
    return values - gaussian_filter1d(values, sigma_samples, mode="nearest")


def _search_half_range(line_half_width_angstrom: float, resolution_element_angstrom: float) -> float:
    """Give the largest shift, either sign, the scan tries.

    A line the rest-frame detector called detected overlapped its box, so it
    sat less than the box half-width plus one resolution element from its
    rest wavelength. Taken at the bluest line of the list, where a given
    redshift moves a line the least, that bounds the redshift.

    Parameters
    ----------
    line_half_width_angstrom, resolution_element_angstrom : `float`
        The box half-width and the instrument blur, as observed.

    Returns
    -------
    half_range : `float`
        The largest redshift, either sign, to try.
    """
    bluest_rest = min(_group_center(members) for _, members in NEBULA_LINE_GROUPS)
    return (line_half_width_angstrom + resolution_element_angstrom) / bluest_rest


def _scan(
    prepared: _PreparedSpectrum,
    line_half_width_angstrom: float,
    resolution_element_angstrom: float,
    half_range: float,
) -> list[_ScanTrial]:
    """Run the emission-line detector at each trial redshift.

    Parameters
    ----------
    prepared : `_PreparedSpectrum`
        The usable samples.
    line_half_width_angstrom, resolution_element_angstrom : `float`
        The box half-width and the instrument blur, as observed.
    half_range : `float`
        The largest redshift, either sign, to try.

    Returns
    -------
    trials : `list` [`_ScanTrial`]
        One per trial redshift, in increasing order. The trials are evenly
        spaced in ``log(1 + z)``.
    """
    step = (
        resolve(SCAN_STEP_RESOLUTION_ELEMENTS).value
        * resolution_element_angstrom
        / resolve(MAXIMUM_FITTED_WAVELENGTH_ANGSTROM).value
    )
    # Symmetric about zero, so z = 0 is always one of the trials.
    count = math.ceil(math.log1p(half_range) / step)
    trials: list[_ScanTrial] = []
    for log_stretch in step * np.arange(-count, count + 1):
        stretch = math.exp(log_stretch)
        entries = detect_emission_lines(
            prepared.wavelength_angstrom / stretch,
            prepared.flux,
            line_half_width_angstrom / stretch,
            resolution_element_angstrom / stretch,
        )
        detected = [entry for entry in entries if entry["verdict"] == VERDICT_DETECTED]
        total = float(sum(float(entry["significance"]) for entry in detected))  # type: ignore[arg-type]
        trials.append(_ScanTrial(stretch - 1.0, detected, total))
    return trials


def _correlation_redshift(
    wavelength_angstrom: np.ndarray,
    filtered_flux: np.ndarray,
    filtered_template: np.ndarray,
    window: tuple[float, float],
) -> float | None:
    """Find the redshift where the rest template best matches the spectrum.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The wavelengths, in Angstroms.
    filtered_flux : `numpy.ndarray`
        The high-passed spectrum. No error bars are given to
        `template_correlate`: it uses them only for one overall scale of the
        template, which does not move the peak, and the padded ends of its
        resampled grid have none, which made it divide by zero.
    filtered_template : `numpy.ndarray`
        The high-passed template at rest, on the same wavelengths.
    window : `tuple` [`float`, `float`]
        The lowest and highest redshift to look for the peak in.

    Returns
    -------
    redshift : `float` or `None`
        The peak of `template_correlate` inside the window, refined with a
        parabola through the highest point and its neighbors. `None` when
        the peak is at an edge of the window.
    """
    from astropy import units as u
    from specutils import Spectrum  # lazy: slow to import
    from specutils.analysis import template_correlate

    axis = wavelength_angstrom * u.AA
    observed = Spectrum(spectral_axis=axis, flux=filtered_flux * u.dimensionless_unscaled)
    template = Spectrum(spectral_axis=axis, flux=filtered_template * u.dimensionless_unscaled)
    # The log-wavelength grid is made four times finer than the spectrum's
    # finest sample spacing, so the parabola through the peak is fitted on
    # a nearly smooth curve: at one point per sample the boxes' pointed
    # correlation peak pulled the answer by about 5% of a sample.
    finest_log_step = float(np.min(np.diff(np.log10(wavelength_angstrom))))
    correlation, lags = template_correlate(
        observed,
        template,
        lag_units=u.dimensionless_unscaled,
        resample={"delta_log_wavelength": finest_log_step / 4.0},
        # A taper over 5% of each end (Tukey alpha 0.1). The package's
        # default, 25% of each end, weighed a shifted line differently from
        # the template's line and pulled z = 0.05 by 6e-5 on synthetic
        # spectra (3.5 times the statistical error).
        apodization_window=0.1,
        method="fft",
    )
    values = np.asarray(correlation.value, dtype=float)
    shifts = np.asarray(lags.value, dtype=float)
    inside = np.flatnonzero((shifts >= window[0]) & (shifts <= window[1]))
    if inside.size < 3:
        return None
    peak = int(inside[np.argmax(values[inside])])
    if peak <= inside[0] or peak >= inside[-1]:
        return None
    left, middle, right = values[peak - 1], values[peak], values[peak + 1]
    curvature = left - 2.0 * middle + right
    step = 0.0 if curvature >= 0.0 else 0.5 * (left - right) / curvature
    # The lags are evenly spaced in log wavelength, so between two of them
    # the redshift is interpolated in log(1 + z).
    log_shift = np.log1p(shifts[peak]) + step * (np.log1p(shifts[peak + 1]) - np.log1p(shifts[peak]))
    return float(np.expm1(log_shift))


def _fit_amounts(flux: np.ndarray, flux_err: np.ndarray, columns: np.ndarray) -> np.ndarray:
    """Fit non-negative amounts of each column to a spectrum.

    Parameters
    ----------
    flux, flux_err : `numpy.ndarray`
        The spectrum and its error bars.
    columns : `numpy.ndarray`
        One model column per line group (samples by groups).

    Returns
    -------
    amounts : `numpy.ndarray`
        The amount of each group, none negative.
    """
    weights = 1.0 / flux_err
    return nnls(columns * weights[:, None], flux * weights)[0]


def _line_redshift(
    prepared: _PreparedSpectrum,
    groups: list[_LineGroup],
    half_width_angstrom: float,
    blur_sigma_angstrom: float,
    resolution_element_angstrom: float,
    window: tuple[float, float],
    other_groups: list[_LineGroup],
    neighbor_redshift: float,
) -> tuple[float, float] | None:
    """Fit one detected line or blend on its own, sliding it in redshift.

    In a region around the line (the box plus the detector's shoulder on
    each side), the spectrum is modelled as a quadratic continuum plus the
    line's groups, all shifted by one redshift, plus any other used line
    reaching into the region at a fixed redshift. The chi-square is found on a
    grid of redshifts and its minimum refined with a parabola. The error is
    where the chi-square rises by 1, after the chi-square is scaled so its
    reduced value is at least 1 and made larger for noise shared by
    neighboring samples.

    Parameters
    ----------
    prepared : `_PreparedSpectrum`
        The usable samples.
    groups : `list` [`tuple`]
        The line's groups, as given by `_group_members`.
    half_width_angstrom, blur_sigma_angstrom : `float`
        The box half-width and the blur, as for the template.
    resolution_element_angstrom : `float`
        The instrument blur (a FWHM), for the region's shoulder.
    window : `tuple` [`float`, `float`]
        The lowest and highest redshift to try.
    other_groups : `list` [`tuple`]
        The other used line groups.
    neighbor_redshift : `float`
        The redshift the other groups are held at.

    Returns
    -------
    fit : `tuple` [`float`, `float`] or `None`
        The redshift and its statistical error, or `None` when the region
        has too few samples or the best fit is at an edge of the window.
    """
    centers = [_group_center(members) for _, members in groups]
    reach = (
        half_width_angstrom + resolve(REGION_SHOULDER_RESOLUTION_ELEMENTS).value * resolution_element_angstrom
    )
    low = min(centers) * (1.0 + window[0]) - reach
    high = max(centers) * (1.0 + window[1]) + reach
    inside = (prepared.wavelength_angstrom >= low) & (prepared.wavelength_angstrom <= high)
    wavelengths = prepared.wavelength_angstrom[inside]
    flux = prepared.flux[inside]
    weights = 1.0 / prepared.flux_err[inside]
    # Other used lines whose boxes reach into the region are modelled too,
    # held at the correlation's redshift with free amounts, so their light
    # is not read as this line's.
    neighbors = [
        _group_profile(wavelengths, members, neighbor_redshift, half_width_angstrom, blur_sigma_angstrom)
        for _, members in other_groups
    ]
    # A box that reaches less than 1% of its height into the region is left
    # out; its column would be all but empty.
    neighbors = [profile for profile in neighbors if profile.max() > 0.01]
    # A quadratic continuum (three terms), as in the detector's regions.
    continuum_terms = 3
    parameter_count = continuum_terms + len(neighbors) + len(groups) + 1
    if wavelengths.size <= parameter_count:
        return None
    normalized = 2.0 * (wavelengths - wavelengths[0]) / (wavelengths[-1] - wavelengths[0]) - 1.0
    continuum = np.vander(normalized, continuum_terms, increasing=True)
    if neighbors:
        continuum = np.hstack([continuum, np.column_stack(neighbors)])

    # A grid step of a tenth of a sample at the line.
    step = 0.1 * prepared.angstrom_per_sample / max(centers)
    grid = np.arange(window[0], window[1] + 0.5 * step, step)
    chi_squares = np.empty(grid.size)
    residuals: list[np.ndarray] = []
    for index, redshift in enumerate(grid):
        lines = np.column_stack([
            _group_profile(wavelengths, members, redshift, half_width_angstrom, blur_sigma_angstrom)
            for _, members in groups
        ])
        design = np.hstack([continuum, lines]) * weights[:, None]
        coefficients = np.linalg.lstsq(design, flux * weights, rcond=None)[0]
        residual = flux * weights - design @ coefficients
        chi_squares[index] = float(residual @ residual)
        residuals.append(residual)
    best = int(np.argmin(chi_squares))
    if best == 0 or best == grid.size - 1:
        return None
    left, middle, right = chi_squares[best - 1], chi_squares[best], chi_squares[best + 1]
    second_difference = left - 2.0 * middle + right
    if second_difference <= 0.0:
        return None
    offset = 0.5 * (left - right) / second_difference * step
    curvature = second_difference / step**2
    degrees_of_freedom = max(wavelengths.size - parameter_count, 1)
    scale = max(middle / degrees_of_freedom, 1.0) * _correlated_noise_inflation(residuals[best])
    # Near the minimum, chi-square = min + (curvature / 2) * (z - z0)^2, so
    # it rises by `scale` at z0 +- sqrt(2 * scale / curvature).
    return float(grid[best] + offset), math.sqrt(2.0 * scale / curvature)


def _best_trial(
    trials: list[_ScanTrial], minimum_lines: int, separation: float
) -> tuple[_ScanTrial | None, _ScanTrial | None]:
    """Pick the scan trial with the most lines, and any separate rival.

    Parameters
    ----------
    trials : `list` [`_ScanTrial`]
        The scan.
    minimum_lines : `int`
        The fewest detected lines a trial needs to count.
    separation : `float`
        How far apart, in ``log(1 + z)``, two trials must be to count as
        separate answers rather than the same lines seen at a nearby step.

    Returns
    -------
    best : `_ScanTrial` or `None`
        The trial with the most detected lines, then the largest total
        significance; `None` when no trial has `minimum_lines`.
    rival : `_ScanTrial` or `None`
        The best trial with `minimum_lines` or more that lies more than
        `separation` from `best`, or `None`.
    """
    counted = [trial for trial in trials if len(trial.detected) >= minimum_lines]
    if not counted:
        return None, None

    def rank(trial: _ScanTrial) -> tuple[int, float]:
        """Order trials by line count, then total significance.

        Parameters
        ----------
        trial : `_ScanTrial`
            The trial to rank.

        Returns
        -------
        key : `tuple` [`int`, `float`]
            The sort key.
        """
        return len(trial.detected), trial.total_significance

    best = max(counted, key=rank)
    rivals = [
        trial for trial in counted if abs(math.log1p(trial.redshift) - math.log1p(best.redshift)) > separation
    ]
    return best, (max(rivals, key=rank) if rivals else None)


def measure_emission_redshift(
    spectrum: object,
    emission_lines: list[dict[str, object]],
    resolution_element_angstrom: float,
    line_half_width_angstrom: float,
    zero_point_err_angstrom: float | None = None,
    lower_band_level: np.ndarray | None = None,
    upper_band_level: np.ndarray | None = None,
) -> EmissionRedshift:
    """Measure the redshift of an emission-line source.

    Parameters
    ----------
    spectrum : `specutils.Spectrum`
        The calibrated spectrum, with an uncertainty, on the zero-order
        wavelength scale: corrected for differential refraction, with no
        zero-point shift from the spectrum's own lines or templates applied
        (that shift would remove the redshift; see the module notes). Its
        masked samples are not used.
    emission_lines : `list` [`dict`]
        The entries `detect_emission_lines` gave for this spectrum at rest
        (after `refuse_nebula_light_lines`, when the sky bands were tested).
        Fewer than `MINIMUM_REDSHIFT_LINES` detected entries means the
        spectrum is not measured.
    resolution_element_angstrom : `float`
        The instrument blur (a FWHM), as given to `detect_emission_lines`.
    line_half_width_angstrom : `float`
        The box half-width, as given to `detect_emission_lines` (for a point
        source, the resolution element).
    zero_point_err_angstrom : `float`, optional
        The 1-sigma error of the wavelength zero point, in Angstroms. `None`
        uses `ZERO_ORDER_POSITION_ERROR_PX` times the Angstroms per sample.
    lower_band_level, upper_band_level : `numpy.ndarray`, optional
        The sky level beside the trail, one value per sample of `spectrum`
        (see `refuse_nebula_light_lines`). When both are given, a line the
        sky shows too is not used.

    Returns
    -------
    result : `EmissionRedshift`
        The redshift with its error and the cross-check, or a reason and
        no number.
    """
    minimum_lines = int(resolve(MINIMUM_REDSHIFT_LINES).value)
    detected_at_rest = [entry for entry in emission_lines if entry.get("verdict") == VERDICT_DETECTED]
    if len(detected_at_rest) < minimum_lines:
        found = "no emission line was" if not detected_at_rest else "only one emission line was"
        return EmissionRedshift(
            lines_used=tuple(str(entry["line"]) for entry in detected_at_rest),
            reason=(
                f"{found} detected, and at least {minimum_lines} separate lines are needed: one line "
                "cannot tell a shifted line from a different line at rest"
            ),
        )
    prepared = _prepare(spectrum)
    if isinstance(prepared, str):
        return EmissionRedshift(reason=prepared)

    # 1-2. The scan, and the lines at its best trial.
    half_range = _search_half_range(line_half_width_angstrom, resolution_element_angstrom)
    trials = _scan(prepared, line_half_width_angstrom, resolution_element_angstrom, half_range)
    best, rival = _best_trial(trials, minimum_lines, half_range)
    if best is None:
        return EmissionRedshift(
            reason=(
                f"fewer than {minimum_lines} lines were detected on the spectrum as given, at any shift "
                f"up to {half_range:.4f}"
            )
        )
    if rival is not None:
        return EmissionRedshift(
            scan_redshift=best.redshift,
            reason=(
                f"ambiguous: the lines fit at z = {best.redshift:.4f} ({len(best.detected)} lines) and "
                f"also at z = {rival.redshift:.4f} ({len(rival.detected)} lines)"
            ),
        )
    detected = best.detected
    if lower_band_level is not None and upper_band_level is not None:
        stretch = 1.0 + best.redshift
        # No star brightness is passed: a glowing-gas source has almost no
        # continuum of its own, so the strips' light cannot be read as the
        # source's spill, and a line the strips show as strongly is shared
        # sky glow.
        refused = refuse_nebula_light_lines(
            detected,
            prepared.wavelength_angstrom / stretch,
            np.asarray(lower_band_level, dtype=float)[prepared.selection],
            np.asarray(upper_band_level, dtype=float)[prepared.selection],
            line_half_width_angstrom / stretch,
            resolution_element_angstrom / stretch,
        )
        detected = [entry for entry in refused if entry["verdict"] == VERDICT_DETECTED]
    used_entries = [entry for entry in detected if _group_members(entry["members"])]  # type: ignore[arg-type]
    lines_used = tuple(str(entry["line"]) for entry in used_entries)
    if len(used_entries) < minimum_lines:
        return EmissionRedshift(
            scan_redshift=best.redshift,
            lines_used=lines_used,
            reason="the sky beside the trail shows the same lines, so they are nebula light",
        )

    # 3-5. The template and the correlation.
    blur_sigma = resolution_element_angstrom / FWHM_PER_SIGMA
    entry_groups = [_group_members(entry["members"]) for entry in used_entries]  # type: ignore[arg-type]
    groups = [group for groups_of_entry in entry_groups for group in groups_of_entry]
    centers = np.array([_group_center(members) for _, members in groups])
    half_window = (line_half_width_angstrom + resolution_element_angstrom) / float(centers.max())
    window = (best.redshift - half_window, best.redshift + half_window)
    box_width_samples = (
        2.0 * line_half_width_angstrom + resolution_element_angstrom
    ) / prepared.angstrom_per_sample
    sigma_samples = resolve(HIGH_PASS_WIDTH_BOX_WIDTHS).value * box_width_samples

    def profiles_at(redshift: float) -> np.ndarray:
        """Model each line group at a redshift.

        Parameters
        ----------
        redshift : `float`
            The shift to place the groups at.

        Returns
        -------
        profiles : `numpy.ndarray`
            One column per group (samples by groups).
        """
        return np.column_stack([
            _group_profile(
                prepared.wavelength_angstrom, members, redshift, line_half_width_angstrom, blur_sigma
            )
            for _, members in groups
        ])

    def high_passed(columns: np.ndarray) -> np.ndarray:
        """High-pass each column.

        Parameters
        ----------
        columns : `numpy.ndarray`
            Samples by columns.

        Returns
        -------
        filtered : `numpy.ndarray`
            Each column minus its Gaussian smooth.
        """
        return np.column_stack([_high_pass(column, sigma_samples) for column in columns.T])

    filtered_flux = _high_pass(prepared.flux, sigma_samples)
    trial_amounts = _fit_amounts(filtered_flux, prepared.flux_err, high_passed(profiles_at(best.redshift)))
    rest_template = high_passed(profiles_at(0.0)) @ trial_amounts
    redshift = _correlation_redshift(prepared.wavelength_angstrom, filtered_flux, rest_template, window)
    if redshift is None:
        return EmissionRedshift(
            scan_redshift=best.redshift,
            lines_used=lines_used,
            reason="the template correlation has no clear peak near the redshift the scan found",
        )

    # 6. The statistical error: the best model at that redshift plus fresh
    # noise, measured again. The noise is made larger for samples that
    # share noise, with the detector's correction from the fit residual.
    shifted_profiles = profiles_at(redshift)
    amounts = _fit_amounts(filtered_flux, prepared.flux_err, high_passed(shifted_profiles))
    residual = (filtered_flux - high_passed(shifted_profiles) @ amounts) / prepared.flux_err
    noise_scale = prepared.flux_err * math.sqrt(_correlated_noise_inflation(residual))
    model = shifted_profiles @ amounts
    # A fixed seed, so a rerun gives the same error bar.
    generator = np.random.default_rng(0)
    draw_count = int(resolve(NOISE_DRAW_COUNT).value)
    draws = [
        drawn
        for _ in range(draw_count)
        if (
            drawn := _correlation_redshift(
                prepared.wavelength_angstrom,
                _high_pass(model + generator.normal(0.0, 1.0, model.size) * noise_scale, sigma_samples),
                rest_template,
                window,
            )
        )
        is not None
    ]
    notes: list[str] = []
    if len(draws) < draw_count:
        notes.append(f"{draw_count - len(draws)} of {draw_count} noise draws found no peak and were left out")
    if len(draws) < 2:
        return EmissionRedshift(
            scan_redshift=best.redshift,
            lines_used=lines_used,
            reason="the shift is not stable: the noise draws found no peak",
            notes=notes,
        )
    statistical_err = float(np.std(draws, ddof=1))

    # The zero point, the source's extent and the blends, turned into
    # redshift at the lines' amplitude-weighted mean wavelength.
    weights = amounts / amounts.sum() if amounts.sum() > 0.0 else np.full(amounts.size, 1.0 / amounts.size)
    effective_wavelength = float(weights @ centers)
    zero_point_angstrom = (
        zero_point_err_angstrom
        if zero_point_err_angstrom is not None
        else resolve(ZERO_ORDER_POSITION_ERROR_PX).value * prepared.angstrom_per_sample
    )
    extent_angstrom = resolve(EXTENDED_SOURCE_CENTER_FRACTION).value * max(
        line_half_width_angstrom - resolution_element_angstrom, 0.0
    )
    # A center spread evenly between the outer members has a standard
    # deviation of their spread over sqrt(12).
    blend_spreads = np.array([
        (max(rest for rest, _ in members) - min(rest for rest, _ in members)) / math.sqrt(12.0)
        if name in _VARIABLE_MIX_GROUPS
        else 0.0
        for name, members in groups
    ])
    blend_angstrom = float(np.sqrt(np.sum((weights * blend_spreads) ** 2)))
    zero_point_err = zero_point_angstrom / effective_wavelength
    extended_source_err = extent_angstrom / effective_wavelength
    blend_err = blend_angstrom / effective_wavelength
    redshift_err = math.sqrt(statistical_err**2 + zero_point_err**2 + extended_source_err**2 + blend_err**2)

    # 7. The cross-check: each line on its own.
    line_redshifts: list[LineRedshift] = []
    for entry, groups_of_entry in zip(used_entries, entry_groups, strict=True):
        fitted = _line_redshift(
            prepared,
            groups_of_entry,
            line_half_width_angstrom,
            blur_sigma,
            resolution_element_angstrom,
            window,
            [group for group in groups if group not in groups_of_entry],
            redshift,
        )
        if fitted is None:
            notes.append(f"{entry['line']}: its own shift could not be fitted")
            continue
        line_redshifts.append(
            LineRedshift(
                line=str(entry["line"]),
                rest_wavelength_angstrom=float(
                    np.mean([_group_center(members) for _, members in groups_of_entry])
                ),
                redshift=fitted[0],
                redshift_err=fitted[1],
            )
        )

    result = EmissionRedshift(
        statistical_err=statistical_err,
        zero_point_err=zero_point_err,
        extended_source_err=extended_source_err,
        blend_err=blend_err,
        effective_wavelength_angstrom=effective_wavelength,
        smallest_detectable_redshift=resolve(DETECTION_SIGNIFICANCE).value * redshift_err,
        scan_redshift=best.redshift,
        lines_used=lines_used,
        line_redshifts=tuple(line_redshifts),
        notes=notes,
    )
    if not line_redshifts:
        return replace(
            result, reason="no line could be fitted on its own, so the shift was not cross-checked"
        )
    values = np.array([line.redshift for line in line_redshifts])
    inverse_variances = 1.0 / np.array([line.redshift_err for line in line_redshifts]) ** 2
    line_mean = float(np.sum(inverse_variances * values) / np.sum(inverse_variances))
    line_mean_err = float(1.0 / math.sqrt(np.sum(inverse_variances)))
    agreement_p_value = (
        float(chi2.sf(float(np.sum(inverse_variances * (values - line_mean) ** 2)), values.size - 1))
        if values.size >= 2
        else None
    )
    methods_agree = abs(redshift - line_mean) <= resolve(METHOD_AGREEMENT_MAXIMUM_SIGMAS).value * math.hypot(
        statistical_err, line_mean_err
    )
    result = replace(
        result,
        line_mean_redshift=line_mean,
        line_mean_redshift_err=line_mean_err,
        line_agreement_p_value=agreement_p_value,
        methods_agree=methods_agree,
    )
    if not methods_agree:
        return replace(
            result,
            reason=(
                f"the template correlation (z = {redshift:.4f}) and the lines fitted one by one "
                f"(z = {line_mean:.4f}) disagree, so the lines may be misidentified"
            ),
        )
    return replace(
        result,
        redshift=redshift,
        redshift_err=redshift_err,
        is_detected=abs(redshift) >= resolve(DETECTION_SIGNIFICANCE).value * redshift_err,
    )
