"""Looks for named emission lines in the spectrum of a glowing gas cloud.

A star's spectrum is a smooth glow with dark dips (absorption). A
planetary nebula such as M 57 is the opposite: a glowing gas shell that
shines only at a few wavelengths, so its spectrum is a faint continuum
with bright humps (emission). The dip detector in
`spectral_feature_detector` cannot describe that, so this module looks for
humps instead.

Two things make the humps different from a lab spectrum:

* **Wide lines.** A slitless grating has no slit, so every part of the
  nebula makes its own copy of each line, shifted sideways by where that
  part sits. The line is as wide as the nebula's image is across, not as
  wide as the instrument's blur. For M 57 the extraction box is 37 pixels
  wide, about 400 Angstroms at 11 Angstroms per pixel. Each line is
  therefore modelled as a flat-topped
  "box" whose half-width the caller supplies, softened by the instrument
  blur (see `_box_profile`).
* **Blends.** Boxes 400 Angstroms wide overlap their neighbors, so H-beta
  and the two [O III] lines cannot be told apart. The fit still finds the
  best mix, but lines whose boxes look too alike are reported together as
  one blend, with the amplitudes added up, instead of pretending they were
  separated.

How the fit works: the spectrum is cut into regions, one around each line
or each group of lines whose regions touch. In a region the spectrum is
modelled as a smooth continuum plus a non-negative amount of each named
line (a light cannot be negative). The continuum is local because a star's
continuum over the whole range is far from a quadratic: a single fit over
everything leaves a large, smooth misfit, which was then read as noise and
hid the emission of a Be star such as gamma Cas. How sure we are of each
amount comes from the fit's own error bars in that region, made wider to
allow for neighboring samples not being independent. A line is called
detected only when its amount is many error bars above zero.

Nothing above `MAXIMUM_FITTED_WAVELENGTH_ANGSTROM` is used, because the
instrument response is not valid there and second-order light lands there.
Line-strength ratios are not reported, since there is no correction for
dust and the response is not trustworthy in the red.

Every threshold here was set using M 57 only, the one nebula in the
library with a usable spectrum, so none of them is known to hold for other
nebulae.
"""

import math
from dataclasses import dataclass

import numpy as np
from scipy.optimize import nnls
from scipy.special import erf
from scipy.stats import theilslopes

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import (
    FALLBACK_RESOLUTION_ELEMENT_ANGSTROM,
)

# Two rest wavelengths this close are one line, not two (the Balmer lines of
# the emission and absorption tests agree to within 1 A, and the nearest
# pair of different lines is hundreds of Angstroms apart).
_SAME_LINE_TOLERANCE_ANGSTROM = 5.0

# The answers this module gives for each line or blend.
VERDICT_DETECTED = "detected"
VERDICT_POSSIBLE = "possible"
VERDICT_NOT_SEEN = "not_seen"
VERDICT_NOT_COVERED = "not_covered"
# A star's line that a sky band shows too; see `refuse_nebula_light_lines`.
VERDICT_NEBULA_LIGHT = "nebula_light"

# Emission lines a nebula spectrum can show between the blue limit and
# `MAXIMUM_FITTED_WAVELENGTH_ANGSTROM`. Each entry is a name and the
# (rest wavelength in Angstroms, relative weight) of its member lines. The
# weights only set where the entry's box is centered, using the standard
# atomic ratios ([N II] 6584 is 3 times 6548). At the box widths used here
# the exact weights hardly change the model. The list is a first pass; it
# was not tuned on any data.
NEBULA_LINE_GROUPS: tuple[tuple[str, tuple[tuple[float, float], ...]], ...] = (
    ("He II 4686", ((4686.0, 1.0),)),
    ("H-beta", ((4861.0, 1.0),)),
    ("[O III] 4959+5007", ((4959.0, 1.0), (5007.0, 3.0))),
    ("He I 5876", ((5876.0, 1.0),)),
    ("[O I] 6300", ((6300.0, 1.0),)),
    ("H-alpha + [N II]", ((6548.0, 1.0), (6563.0, 3.0), (6584.0, 3.0))),
    ("[S II] 6717+6731", ((6717.0, 1.0), (6731.0, 1.0))),
    ("[Ar III] 7136", ((7136.0, 1.0),)),
)

# Light above this wavelength is never used: the instrument response is
# only valid up to 8000 A, and second-order light (blue light showing up at
# twice its wavelength) starts to matter from about 7600 A.
MAXIMUM_FITTED_WAVELENGTH_ANGSTROM = TunedParameter(
    name="spectroscopy.maximum_fitted_wavelength_angstrom",
    default=8000.0,
    unit="Å",
    description="Light above this wavelength is never used in the emission-line fit.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-D31",
    allowed_range=(7000.0, 10000.0),
    # A sample is one stored star spectrum (tuner `spectroscopy.usable_range`).
    minimum_sample=20,
)

# The continuum is a polynomial of this degree. 2 is a gentle curve: a
# higher degree could bend into a hump 600 A wide and hide it. Chosen for
# M 57 only. Hardcoded: a design estimate.
CONTINUUM_POLYNOMIAL_DEGREE = TunedParameter(
    name="spectroscopy.continuum_polynomial_degree",
    default=2,
    unit="degree",
    description="The continuum under an emission line is a polynomial of this degree.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-D40",
)

# The fewest samples a spectrum needs before a fit is attempted. Hardcoded:
# a design estimate.
_MINIMUM_SPECTRUM_POINTS = TunedParameter(
    name="spectroscopy.minimum_spectrum_points",
    default=30,
    unit="count",
    description="The fewest samples a spectrum needs before an emission-line fit is attempted.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D40",
)

# The caller should pass the box half-width as (extraction box width in
# pixels / 2) x (Angstroms per pixel). For M 57 that is 37 / 2 x 11.04 =
# 204 A. Scanning the half-width on M 57 (2026-09-23) gave the strongest
# fit at 200 A (blend 21.9 error bars, H-alpha 6.0) and weaker, blurrier
# results at 100 A and at 300 A (blend 6.6, H-alpha 2.6), so the box-width
# rule and the data agree.
#
# Lines whose boxes look at least this alike (correlation, after the
# smooth continuum is removed) are reported together as one blend. Measured
# at half-width 300 A (not re-measured at 204 A):
# H-beta vs [O III] 0.69, H-alpha vs [S II] 0.66, He II vs H-beta 0.52, and
# every other pair below 0.45. 0.6 is a judgement call that merges the
# first two pairs and no others. Validated on M 57 only.
BLEND_CORRELATION_THRESHOLD = TunedParameter(
    name="spectroscopy.blend_correlation_threshold",
    default=0.6,
    unit="correlation",
    description="Two lines whose fitted amplitudes correlate above this are reported as a blend.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D40",
)

# How many error bars above zero a line must be. 5 means "very unlikely to
# be noise"; between 3 and 5 is called possible. Judgement calls, checked
# against noise-only spectra in the tests and against M 57 only.
DETECTED_SIGNIFICANCE = TunedParameter(
    name="spectroscopy.detected_significance",
    default=5.0,
    unit="sigma",
    description="How many error bars above zero an emission line must be to count as detected.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-25",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 57", "gamma Cas", "228 stored spectra"),
)
POSSIBLE_SIGNIFICANCE = TunedParameter(
    name="spectroscopy.emission_possible_significance",
    default=3.0,
    unit="sigma",
    description="How many error bars above zero an emission line must be to count as possible.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-25",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 57", "gamma Cas", "228 stored spectra"),
)

# A region around a line reaches this many resolution elements past the edge
# of the line's box on each side, and the continuum is fitted to it. Two
# limits set it. Too short, and the quadratic continuum plus the box can fit
# the noise itself: noise that is shared by neighboring samples has only a few
# independent wiggles in a short region, the fit removes them, the residual
# reads low and the error bar too small. On synthetic noise smoothed over 1 to
# 2.5 samples, 3 elements gave 1 to 3 percent of lines above 3 sigma (0.1
# percent is expected) and 6 elements gave 0.2 percent. Too long, and a star's
# continuum is no longer a quadratic: it bends on a scale of thousands of
# Angstroms, so over a region 400 A wide (about 15 resolution elements of
# 27 A) the misfit stays far below the noise of a good spectrum. 6 is the
# smallest tested value that passes the first test. Design estimate.
REGION_SHOULDER_RESOLUTION_ELEMENTS = TunedParameter(
    name="spectroscopy.emission_region_shoulder_resolution_elements",
    default=6.0,
    unit="resolution elements",
    description="How far past a line's box the region fitted around it reaches, on each side.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-25",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 57", "gamma Cas", "228 stored spectra"),
)

# A line is "covered" only when at least this much of its box lies inside
# the wavelength range that was actually fitted. Half is a judgement call.
MINIMUM_COVERED_FRACTION = TunedParameter(
    name="spectroscopy.minimum_covered_fraction",
    default=0.5,
    unit="fraction",
    description="A line is covered only when at least this much of its box lies inside the fitted range.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-D40",
)

# A spectrum is called an emission-line source when at least this many
# separate lines or blends are detected. Two is the least that tells a
# nebula from one noisy bump. Validated on M 57 only.
MINIMUM_DETECTED_FOR_EMISSION_SOURCE = TunedParameter(
    name="spectroscopy.minimum_detected_for_emission_source",
    default=2,
    unit="count",
    description="The fewest detected lines or blends for a spectrum to be called an emission-line source.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-D40",
)

# The noise inflation for correlated samples is never allowed to be larger
# than this fraction of the sample count, so a nearly perfect residual
# autocorrelation cannot make the error bars infinite.
_MAXIMUM_INFLATION_FRACTION = TunedParameter(
    name="spectroscopy.maximum_inflation_fraction",
    default=0.25,
    unit="fraction",
    description="The largest noise inflation for correlated samples, as a fraction of the sample count.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D40",
)


# A star's emission line is refused as nebula light when a sky band shows the
# same line at least this many error bars above what the star's own spilled
# light explains (see `refuse_nebula_light_lines`), in the same fit that
# scored the star's line. 3 is `POSSIBLE_SIGNIFICANCE`: a bump the detector
# would already call "possible" in a sky band is enough, because a band that
# holds nebula glow only needs to show it, not prove it, to cast doubt on the
# star's line. It is its own parameter so it can be set apart from the
# threshold for calling a line in the star itself. Set from the M 27
# validation run of #239. On the copy of the library on 2026-12-16 the
# spill correction freed gamma Cas's H-alpha (band 4.1 sigma before the
# spill, below zero after it) and kept the refusals in the M 57 and Schedar
# fields; the value itself was not varied.
NEBULA_BAND_BUMP_SIGNIFICANCE = TunedParameter(
    name="spectroscopy.nebula_band_bump_significance",
    default=3.0,
    unit="sigma",
    description="How many error bars above zero a sky band's line must be to refuse the star's same line.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D40",
    status=EvidenceStatus.DESIGN_ESTIMATE,
)


@dataclass(frozen=True)
class _LineColumn:
    """One named line or group of lines, as a column of the fit.

    Attributes
    ----------
    name : `str`
        The group's display name.
    rest_wavelengths_angstrom : `tuple` [`float`, ...]
        The rest wavelengths of the group's member lines.
    profile : `numpy.ndarray`
        The group's box model on the spectrum's wavelength grid.
    covered_fraction : `float`
        How much of the box lies inside the fitted range (0 to 1).
    center_angstrom : `float`
        The middle of the box (the members' weighted mean wavelength).
    """

    name: str
    rest_wavelengths_angstrom: tuple[float, ...]
    profile: np.ndarray
    covered_fraction: float
    center_angstrom: float


def _box_profile(
    wavelength_angstrom: np.ndarray,
    center_angstrom: float,
    half_width_angstrom: float,
    blur_sigma_angstrom: float,
) -> np.ndarray:
    """Make a flat-topped box softened by the instrument blur.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The wavelengths to evaluate the box at.
    center_angstrom : `float`
        The middle of the box.
    half_width_angstrom : `float`
        Half the box's width (how far the line spreads either side of its
        center because the source is not a point).
    blur_sigma_angstrom : `float`
        The Gaussian softening of the box's edges (the instrument blur).

    Returns
    -------
    profile : `numpy.ndarray`
        1 in the middle of the box, falling to 0 outside, with soft edges.
    """
    scale = math.sqrt(2.0) * max(blur_sigma_angstrom, 1e-6)
    upper = (wavelength_angstrom - center_angstrom + half_width_angstrom) / scale
    lower = (wavelength_angstrom - center_angstrom - half_width_angstrom) / scale
    return 0.5 * (erf(upper) - erf(lower))


def _build_columns(
    wavelength_angstrom: np.ndarray,
    half_width_angstrom: float,
    blur_sigma_angstrom: float,
) -> list[_LineColumn]:
    """Build the model column for each named line group.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The fitted wavelength grid, in increasing order.
    half_width_angstrom : `float`
        Half the width of each line's box.
    blur_sigma_angstrom : `float`
        The Gaussian softening of the box edges.

    Returns
    -------
    columns : `list` [`_LineColumn`]
        One column per entry of `NEBULA_LINE_GROUPS`, in the same order.
    """
    columns: list[_LineColumn] = []
    for name, members in NEBULA_LINE_GROUPS:
        total_weight = sum(weight for _, weight in members)
        profile = np.zeros_like(wavelength_angstrom)
        for rest_wavelength, weight in members:
            profile += weight * _box_profile(
                wavelength_angstrom, rest_wavelength, half_width_angstrom, blur_sigma_angstrom
            )
        profile /= total_weight

        weighted_center = sum(rest * weight for rest, weight in members) / total_weight
        box_low = weighted_center - half_width_angstrom
        box_high = weighted_center + half_width_angstrom
        inside = min(box_high, wavelength_angstrom[-1]) - max(box_low, wavelength_angstrom[0])
        covered_fraction = float(np.clip(inside / (box_high - box_low), 0.0, 1.0))
        columns.append(
            _LineColumn(
                name=name,
                rest_wavelengths_angstrom=tuple(rest for rest, _ in members),
                profile=profile,
                covered_fraction=covered_fraction,
                center_angstrom=weighted_center,
            )
        )
    return columns


def _group_into_blends(columns: list[_LineColumn], continuum_design: np.ndarray) -> list[list[int]]:
    """Group the lines whose boxes look too alike to tell apart.

    Parameters
    ----------
    columns : `list` [`_LineColumn`]
        The covered line columns.
    continuum_design : `numpy.ndarray`
        The continuum's polynomial columns (samples by terms), which are
        removed from each line before comparing, since a smooth trend is
        not what tells two lines apart.

    Returns
    -------
    blends : `list` [`list` [`int`]]
        Indices into `columns`, one list per blend. A line with no look-alike
        is a blend of one.
    """
    blend_correlation_threshold = resolve(BLEND_CORRELATION_THRESHOLD).value
    projection = continuum_design @ np.linalg.pinv(continuum_design)
    residual_profiles = [column.profile - projection @ column.profile for column in columns]

    parent = list(range(len(columns)))

    def find(index: int) -> int:
        """Find the blend an index currently belongs to.

        Parameters
        ----------
        index : `int`
            The column index to look up.

        Returns
        -------
        root : `int`
            The index that stands for the blend.
        """
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for first in range(len(columns)):
        for second in range(first + 1, len(columns)):
            norm_product = np.linalg.norm(residual_profiles[first]) * np.linalg.norm(
                residual_profiles[second]
            )
            if norm_product <= 0.0:
                continue
            correlation = float(residual_profiles[first] @ residual_profiles[second] / norm_product)
            if correlation >= blend_correlation_threshold:
                parent[find(second)] = find(first)

    grouped: dict[int, list[int]] = {}
    for index in range(len(columns)):
        grouped.setdefault(find(index), []).append(index)
    return list(grouped.values())


def _correlated_noise_inflation(residual: np.ndarray) -> float:
    """Estimate how much neighboring samples' shared noise widens error bars.

    Parameters
    ----------
    residual : `numpy.ndarray`
        The fit residuals, in wavelength order.

    Returns
    -------
    inflation : `float`
        The factor to multiply the noise variance by, at least 1. It uses
        the lag-1 correlation r of the residuals as (1 + r) / (1 - r), the
        standard correction for noise that carries over from one sample to
        the next.
    """
    centered = residual - residual.mean()
    denominator = float(centered @ centered)
    if denominator <= 0.0:
        return 1.0
    lag_one = float(centered[:-1] @ centered[1:]) / denominator
    lag_one = min(max(lag_one, 0.0), 0.999)
    inflation = (1.0 + lag_one) / (1.0 - lag_one)
    return float(min(inflation, max(1.0, resolve(_MAXIMUM_INFLATION_FRACTION).value * residual.size)))


def detect_emission_lines(
    wavelength_angstrom: np.ndarray,
    intensity: np.ndarray,
    line_half_width_angstrom: float,
    resolution_element_angstrom: float | None = None,
) -> list[dict[str, object]]:
    """Test a spectrum for each named nebula emission line.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The spectrum's wavelength grid, in Angstroms.
    intensity : `numpy.ndarray`
        The spectrum's brightness at each wavelength.
    line_half_width_angstrom : `float`
        Half the width each line spreads to because the source is not a
        point: the source's radius in pixels times the spectrum's
        Angstroms per pixel. For a point-like source pass a value near the
        resolution element.
    resolution_element_angstrom : `float`, optional
        How much the instrument blurs one wavelength, in Angstroms (see
        `spectral_resolution`). It softens the box edges.

    Returns
    -------
    lines : `list` [`dict`]
        One entry per line or blend, most convincing first. Every entry has
        ``"line"`` (display name; blends are joined with " / "),
        ``"members"`` (the named lines it stands for),
        ``"rest_wavelengths_angstrom"`` (their rest wavelengths),
        ``"is_blend"`` (`True` when more than one named line is inside),
        ``"second_order_ghost_angstrom"`` (twice the lightest member's
        wavelength, where its second-order copy lands; not fitted) and
        ``"verdict"`` (`VERDICT_DETECTED`, `VERDICT_POSSIBLE`,
        `VERDICT_NOT_SEEN` or `VERDICT_NOT_COVERED`). A covered entry also
        has ``"amplitude"`` (height above the continuum, in the spectrum's
        own units), ``"amplitude_uncertainty"`` and ``"significance"``
        (amplitude divided by its uncertainty). Empty when the spectrum is
        too short to fit.
    """
    minimum_covered_fraction = resolve(MINIMUM_COVERED_FRACTION).value
    if resolution_element_angstrom is None:
        resolution_element_angstrom = resolve(FALLBACK_RESOLUTION_ELEMENT_ANGSTROM).value
    wavelengths = np.asarray(wavelength_angstrom, dtype=float)
    brightness = np.asarray(intensity, dtype=float)
    valid = (
        np.isfinite(wavelengths)
        & np.isfinite(brightness)
        & (wavelengths <= resolve(MAXIMUM_FITTED_WAVELENGTH_ANGSTROM).value)
    )
    wavelengths = wavelengths[valid]
    brightness = brightness[valid]
    if wavelengths.size < resolve(_MINIMUM_SPECTRUM_POINTS).value:
        return []
    order = np.argsort(wavelengths)
    wavelengths = wavelengths[order]
    brightness = brightness[order]

    # Blur (Gaussian sigma) from the resolution element, taken as FWHM.
    blur_sigma = resolution_element_angstrom / 2.355
    all_columns = _build_columns(wavelengths, line_half_width_angstrom, blur_sigma)
    covered = [column for column in all_columns if column.covered_fraction >= minimum_covered_fraction]

    entries: list[dict[str, object]] = []
    covered_names = {column.name for column in covered}
    for column in all_columns:
        if column.name not in covered_names:
            entries.append(_entry_for([column], VERDICT_NOT_COVERED))

    if covered:
        region_half_extent = (
            line_half_width_angstrom
            + resolve(REGION_SHOULDER_RESOLUTION_ELEMENTS).value * resolution_element_angstrom
        )
        entries.extend(_fit_covered(wavelengths, brightness, covered, region_half_extent))

    verdict_rank = {VERDICT_DETECTED: 0, VERDICT_POSSIBLE: 1, VERDICT_NOT_SEEN: 2, VERDICT_NOT_COVERED: 3}
    entries.sort(
        key=lambda entry: (
            verdict_rank[str(entry["verdict"])],
            -float(entry.get("significance", 0.0)),  # type: ignore[arg-type]
        )
    )
    return entries


def _merge_regions(covered: list[_LineColumn], region_half_extent_angstrom: float) -> list[list[_LineColumn]]:
    """Group the lines whose fitting regions touch.

    Lines in one group are fitted together.

    Parameters
    ----------
    covered : `list` [`_LineColumn`]
        The line columns that lie inside the fitted range.
    region_half_extent_angstrom : `float`
        How far a line's region reaches either side of the line's center.

    Returns
    -------
    groups : `list` [`list` [`_LineColumn`]]
        The columns of each region, regions in wavelength order. A line
        whose region touches no other is a group of one.
    """
    ordered = sorted(covered, key=lambda column: column.center_angstrom)
    groups: list[list[_LineColumn]] = []
    for column in ordered:
        if (
            groups
            and column.center_angstrom - groups[-1][-1].center_angstrom <= 2.0 * region_half_extent_angstrom
        ):
            groups[-1].append(column)
        else:
            groups.append([column])
    return groups


def _fit_covered(
    wavelengths: np.ndarray,
    brightness: np.ndarray,
    covered: list[_LineColumn],
    region_half_extent_angstrom: float,
) -> list[dict[str, object]]:
    """Fit each region's local continuum and lines, and score each blend.

    Parameters
    ----------
    wavelengths : `numpy.ndarray`
        The fitted wavelength grid, in increasing order.
    brightness : `numpy.ndarray`
        The brightness at those wavelengths.
    covered : `list` [`_LineColumn`]
        The line columns that lie inside the fitted range.
    region_half_extent_angstrom : `float`
        How far a region reaches past the center of its outermost line (the
        line's half-width plus the shoulder).

    Returns
    -------
    entries : `list` [`dict`]
        One entry per blend of covered lines. A region with too few samples
        for its fit gives its lines as not covered.
    """
    detected_significance = resolve(DETECTED_SIGNIFICANCE).value
    possible_significance = resolve(POSSIBLE_SIGNIFICANCE).value
    continuum_term_count = resolve(CONTINUUM_POLYNOMIAL_DEGREE).value + 1
    # Which lines are look-alikes is a property of the boxes alone, so it is
    # judged once, against the continuum over the whole spectrum (the way the
    # blend threshold was measured), not against each region's short stretch.
    # Look-alike boxes overlap, so their centers are close and they always
    # fall in the same region.
    whole_normalized = 2.0 * (wavelengths - wavelengths[0]) / (wavelengths[-1] - wavelengths[0]) - 1.0
    whole_design = np.vander(whole_normalized, continuum_term_count, increasing=True)
    blends_by_name = [
        [covered[index].name for index in blend] for blend in _group_into_blends(covered, whole_design)
    ]

    entries: list[dict[str, object]] = []
    for group in _merge_regions(covered, region_half_extent_angstrom):
        low = group[0].center_angstrom - region_half_extent_angstrom
        high = group[-1].center_angstrom + region_half_extent_angstrom
        inside = (wavelengths >= low) & (wavelengths <= high)
        region_wavelengths = wavelengths[inside]
        region_brightness = brightness[inside]
        parameter_count = continuum_term_count + len(group)
        if region_wavelengths.size <= parameter_count:
            entries.extend(_entry_for([column], VERDICT_NOT_COVERED) for column in group)
            continue
        span = region_wavelengths[-1] - region_wavelengths[0]
        normalized = 2.0 * (region_wavelengths - region_wavelengths[0]) / span - 1.0
        continuum_design = np.vander(normalized, continuum_term_count, increasing=True)
        line_design = np.column_stack([column.profile[inside] for column in group])
        design = np.hstack([continuum_design, line_design])

        # The continuum amounts may have any sign and the line amounts may not
        # be negative. Taking the continuum's part out of the data and of each
        # line first leaves a non-negative least-squares problem in the line
        # amounts alone, which `nnls` solves exactly and quickly; the
        # continuum amounts then follow from what the lines leave behind.
        continuum_basis = np.linalg.qr(continuum_design)[0]
        flattened_lines = line_design - continuum_basis @ (continuum_basis.T @ line_design)
        flattened_data = region_brightness - continuum_basis @ (continuum_basis.T @ region_brightness)
        line_amounts = nnls(flattened_lines, flattened_data)[0]
        continuum_amounts = np.linalg.lstsq(
            continuum_design, region_brightness - line_design @ line_amounts, rcond=None
        )[0]
        coefficients = np.concatenate([continuum_amounts, line_amounts])
        residual = region_brightness - design @ coefficients

        degrees_of_freedom = max(region_brightness.size - design.shape[1], 1)
        noise_variance = float(residual @ residual) / degrees_of_freedom
        noise_variance *= _correlated_noise_inflation(residual)
        covariance = noise_variance * np.linalg.pinv(design.T @ design)

        position = {column.name: index for index, column in enumerate(group)}
        for blend_names in blends_by_name:
            if blend_names[0] not in position:
                continue
            blend = [position[name] for name in blend_names]
            indices = np.array([continuum_term_count + index for index in blend])
            amplitude = float(coefficients[indices].sum())
            variance = float(covariance[np.ix_(indices, indices)].sum())
            uncertainty = math.sqrt(max(variance, 0.0))
            significance = amplitude / uncertainty if uncertainty > 0.0 else 0.0
            if significance >= detected_significance:
                verdict = VERDICT_DETECTED
            elif significance >= possible_significance:
                verdict = VERDICT_POSSIBLE
            else:
                verdict = VERDICT_NOT_SEEN
            entry = _entry_for([group[index] for index in blend], verdict)
            entry["amplitude"] = amplitude
            entry["amplitude_uncertainty"] = uncertainty
            entry["significance"] = significance
            # The fitted continuum under the blend, at its members' mean
            # center, in the same units as the amplitude, so the two can be
            # divided into a height relative to the continuum.
            blend_center = float(np.mean([group[index].center_angstrom for index in blend]))
            center_position = 2.0 * (blend_center - region_wavelengths[0]) / span - 1.0
            continuum_row = np.vander(np.array([center_position]), continuum_term_count, increasing=True)
            entry["continuum"] = float((continuum_row @ continuum_amounts)[0])
            entries.append(entry)
    return entries


def _entry_for(columns: list[_LineColumn], verdict: str) -> dict[str, object]:
    """Make the result entry describing one line or blend.

    Parameters
    ----------
    columns : `list` [`_LineColumn`]
        The named lines that make up the entry.
    verdict : `str`
        The verdict to store.

    Returns
    -------
    entry : `dict`
        The entry without any fit numbers.
    """
    rest_wavelengths = [wavelength for column in columns for wavelength in column.rest_wavelengths_angstrom]
    return {
        "line": " / ".join(column.name for column in columns),
        "members": [column.name for column in columns],
        "rest_wavelengths_angstrom": rest_wavelengths,
        "is_blend": len(columns) > 1,
        "second_order_ghost_angstrom": 2.0 * min(rest_wavelengths),
        "verdict": verdict,
    }


def line_half_width_angstrom(wavelength_angstrom: np.ndarray, extraction_box_width_px: float) -> float:
    """Work out how far a line spreads either side of its center.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The spectrum's wavelength grid, in Angstroms (one sample per pixel
        along the trail).
    extraction_box_width_px : `float`
        The width, in pixels, of the box the spectrum was extracted from
        across the trail. It is as wide as the source's image, so it is how
        far a line smears sideways.

    Returns
    -------
    half_width_angstrom : `float`
        Half the box width times the Angstroms per pixel. Measured on M 57:
        37 px at 11.04 A per pixel gives 204 A, which is also where the
        line fit is strongest.
    """
    wavelengths = np.asarray(wavelength_angstrom, dtype=float)
    angstrom_per_pixel = float(np.median(np.diff(wavelengths))) if wavelengths.size > 1 else 0.0
    return 0.5 * float(extraction_box_width_px) * abs(angstrom_per_pixel)


def is_emission_line_source(lines: list[dict[str, object]], has_wide_trail: bool = False) -> bool:
    """Say whether a spectrum looks like glowing gas rather than a star.

    A line of the night sky's own glow (see `AIRGLOW_LINE_GROUPS`) does not
    count on its own: the sky puts it into every trail, and what is left of
    it after the sky is taken off sits on top of a star's light as easily as
    on a nebula's. A blend that also holds another line counts.

    A point source needs `MINIMUM_DETECTED_FOR_EMISSION_SOURCE` detected
    lines. A target the pipeline measured as extended (its trail is much
    wider than the other stars', see `pre_processing.extended_trail`) is
    glowing gas when ONE detected line or blend holds a line that is neither
    hydrogen (`HYDROGEN_LINE_GROUPS`) nor airglow, such as [O III], [S II],
    He II or [Ar III]. This was the user's decision on issue #266. On the copy
    of the library (2026-12-17) M 57's H-beta + [O III] blend is 15.8 error
    bars above zero when read through its measured extent, strong, while its
    H-alpha + [N II] is only 3.6, so the two-line rule left a planetary nebula
    classed as a star. Hydrogen alone does not count even for an extended
    target, because a Be star such as gamma Cas shows hydrogen emission and
    must stay a star; a point source keeps the two-line rule for the same
    reason.

    Parameters
    ----------
    lines : `list` [`dict`]
        The entries from `detect_emission_lines`.
    has_wide_trail : `bool`, optional
        `True` when the pipeline measured the target as extended.

    Returns
    -------
    is_emission_source : `bool`
        `True` when at least `MINIMUM_DETECTED_FOR_EMISSION_SOURCE` lines or
        blends that are not airglow alone were detected, or, for a target
        measured as extended, when one detected line or blend has a member
        that is not hydrogen and not airglow.
    """
    detected = [entry for entry in lines if entry["verdict"] == VERDICT_DETECTED]
    if has_wide_trail and any(
        any(
            str(member) not in HYDROGEN_LINE_GROUPS and str(member) not in AIRGLOW_LINE_GROUPS
            for member in entry["members"]  # type: ignore[attr-defined]
        )
        for entry in detected
    ):
        return True
    detected_count = sum(
        1
        for entry in detected
        if any(str(member) not in AIRGLOW_LINE_GROUPS for member in entry["members"])  # type: ignore[attr-defined]
    )
    return detected_count >= resolve(MINIMUM_DETECTED_FOR_EMISSION_SOURCE).value


# The line groups the night sky itself shines in (airglow). Of the named
# lines only [O I] 6300 is one: it is among the brightest lines of the
# night sky, and on 2026-12-16 the copy of the library had two stars (in
# the Mirach and Aldebaran fields) called glowing gas because of [O I] 6300
# and H-alpha alone.
AIRGLOW_LINE_GROUPS: frozenset[str] = frozenset({"[O I] 6300"})


# The line groups a star's own emission falls in. A Be star (a hot star
# spinning so fast that it throws off a disc of gas) shines in hydrogen:
# H-alpha, and in a strong case H-beta too. At this resolution H-alpha
# cannot be told from the [N II] lines beside it, so its group counts.
# Glowing gas (a nebula) also shines in lines of other atoms, such as
# [O III], [S II] or helium.
HYDROGEN_LINE_GROUPS: frozenset[str] = frozenset({"H-beta", "H-alpha + [N II]"})


def detects_only_hydrogen_lines(lines: list[dict[str, object]]) -> bool:
    """Say whether every detected line or blend is a hydrogen line.

    A star with hydrogen emission, such as a Be star, can show both H-alpha
    and H-beta, which makes two detected lines. Glowing gas also shows lines
    of other atoms. This test lets the caller tell the two apart.

    Parameters
    ----------
    lines : `list` [`dict`]
        The entries from `detect_emission_lines`.

    Returns
    -------
    only_hydrogen : `bool`
        `True` when at least one entry was detected and every member of every
        detected entry is in `HYDROGEN_LINE_GROUPS`.
    """
    detected = [entry for entry in lines if entry["verdict"] == VERDICT_DETECTED]
    return bool(detected) and all(
        str(member) in HYDROGEN_LINE_GROUPS
        for entry in detected
        for member in entry["members"]  # type: ignore[attr-defined]
    )


def _sky_pedestal(band_level: np.ndarray, star_intensity: np.ndarray, usable: np.ndarray) -> float | None:
    """Estimate the part of a sky band's level that is not the star's light.

    A band beside the trail holds the sky's own glow (the pedestal) plus a
    little of the star's light that spills out of the reading box. The spill
    rises and falls with the star's brightness along the trail and the sky
    does not, so a straight line fitted to the band level against the
    star's brightness crosses zero star brightness at the sky's level. The
    fit is Theil-Sen (the median of the slopes between all pairs of
    points), so a few nebula lines or a neighbor's trail in the band do not
    pull it.

    Parameters
    ----------
    band_level : `numpy.ndarray`
        The band's level at each step along the trail.
    star_intensity : `numpy.ndarray`
        The star's brightness at the same steps.
    usable : `numpy.ndarray`
        Which steps the line fit used (inside the fitted range).

    Returns
    -------
    pedestal : `float` or `None`
        The band level at zero star brightness, or `None` when fewer than
        `_MINIMUM_SPECTRUM_POINTS` steps have both numbers.
    """
    both = usable & np.isfinite(band_level) & np.isfinite(star_intensity)
    if int(both.sum()) < resolve(_MINIMUM_SPECTRUM_POINTS).value:
        return None
    _, intercept, _, _ = theilslopes(band_level[both], star_intensity[both])
    return float(intercept) if math.isfinite(intercept) else None


def _spill_ratio(
    star_entry: dict[str, object], band_entry: dict[str, object], pedestal: float | None
) -> float:
    """Work out how much of the star's light reaches a band, near one line.

    The band's continuum above the sky pedestal is the star's spilled
    light, so dividing it by the star's continuum at the same line gives
    the fraction that spills (in band units per star unit). Both continua
    come from the same line fit, so a smooth change of the camera's
    sensitivity with wavelength cancels.

    Parameters
    ----------
    star_entry, band_entry : `dict`
        The fitted entries for the same line, on the star and on the band.
    pedestal : `float` or `None`
        The band's sky pedestal (see `_sky_pedestal`).

    Returns
    -------
    ratio : `float`
        The spilled fraction, 0 when there is no pedestal, the star's
        continuum is not above zero, or the band holds no more than the sky.
    """
    star_continuum = float(star_entry.get("continuum", 0.0))  # type: ignore[arg-type]
    band_continuum = float(band_entry.get("continuum", 0.0))  # type: ignore[arg-type]
    if pedestal is None or star_continuum <= 0.0:
        return 0.0
    return max(band_continuum - pedestal, 0.0) / star_continuum


def mark_lines_within_resolution(
    emission_lines: list[dict[str, object]],
    absorption_features: list[dict[str, object]],
    resolution_element_angstrom: float,
) -> list[dict[str, object]]:
    """Mark emission lines the spectrum cannot tell from an absorption feature.

    An emission line is never set aside here: every line keeps the verdict
    its own fit gave. The only expectation the spectrum's resolution sets is
    that two lines closer together than one resolution element cannot be
    told apart. When a detected or possible emission line lies within one
    resolution element of a named absorption feature (He I 5876 and the
    sodium D lines at 5893 are 17 Angstroms apart), each is marked with the
    other's name in ``"blended_with"``. The feature's own verdict does not
    matter: at this resolution the two cannot be told apart even when the
    feature itself was not found. A
    feature that shares the emission line's own wavelength (H-alpha seen as
    both emission and absorption) is the same line, not a second one, and
    is not marked.

    Parameters
    ----------
    emission_lines : `list` [`dict`]
        The entries from `detect_emission_lines`.
    absorption_features : `list` [`dict`]
        The entries from `detect_named_features`. Matching entries are
        changed in place: ``"blended_with"`` gets the emission line's name,
        after any name it already holds.
    resolution_element_angstrom : `float`
        The spectrum's own resolution element, in Angstroms.

    Returns
    -------
    lines : `list` [`dict`]
        A copy of `emission_lines` in the same order. A marked entry has
        ``"blended_with"`` set to the names of the features it cannot be
        told from, joined with ", ". Other entries are unchanged.
    """
    reported = (VERDICT_DETECTED, VERDICT_POSSIBLE)
    result: list[dict[str, object]] = []
    for entry in emission_lines:
        copied = dict(entry)
        result.append(copied)
        rest_wavelengths = [float(value) for value in entry.get("rest_wavelengths_angstrom") or []]  # type: ignore[attr-defined]
        if entry["verdict"] not in reported or not rest_wavelengths:
            continue
        line_wavelength = float(np.mean(rest_wavelengths))
        partners = [
            feature
            for feature in absorption_features
            if feature.get("kind") != "emission"
            and _SAME_LINE_TOLERANCE_ANGSTROM
            < abs(float(feature["wavelength_angstrom"]) - line_wavelength)  # type: ignore[arg-type]
            <= resolution_element_angstrom
        ]
        if not partners:
            continue
        copied["blended_with"] = ", ".join(str(feature["feature"]) for feature in partners)
        for feature in partners:
            existing = feature.get("blended_with")
            feature["blended_with"] = f"{existing}, {entry['line']}" if existing else entry["line"]
    return result


def refuse_nebula_light_lines(
    star_lines: list[dict[str, object]],
    wavelength_angstrom: np.ndarray,
    lower_band_level: np.ndarray,
    upper_band_level: np.ndarray,
    star_line_half_width_angstrom: float,
    resolution_element_angstrom: float | None = None,
    star_intensity: np.ndarray | None = None,
) -> list[dict[str, object]]:
    """Refuse the star's emission lines that are nebula light.

    A star seen through a nebula picks up the nebula's glow in its reading
    box, and the sky bands beside the trail hold that glow too. A line that
    is in the star's spectrum and also in a sky band, at the same place
    along the trail, is nebula light and not the star's own.

    A bright star's own light also spills into the bands, line and all: a
    Be star such as gamma Cas puts a little of its H-alpha emission into
    both bands. So the band's line is first reduced by what the spill
    explains: the star's line times the spilled fraction (see
    `_spill_ratio`). Only a band line clearly above that, by
    `NEBULA_BAND_BUMP_SIGNIFICANCE` error bars, is nebula light. A faint star
    spills almost nothing, so for it the test is the same as before.

    Each band's spectrum is tested with `detect_emission_lines`, with the
    same line list, line model and significance as the star's own, and the
    band's entry for a line (matched by the named lines it holds) is compared
    with the star's entry for the same line.

    Parameters
    ----------
    star_lines : `list` [`dict`]
        The entries `detect_emission_lines` gave for the star's spectrum.
    wavelength_angstrom : `numpy.ndarray`
        The wavelength of each step along the trail. The star's spectrum
        and both band spectra share this grid.
    lower_band_level, upper_band_level : `numpy.ndarray`
        The sky level of the band before and of the band after the reading
        box at each step, in ADU per pixel, on the same grid. NaN where the
        band had too few pixels.
    star_line_half_width_angstrom : `float`
        The half-width given to `detect_emission_lines` for the star. The
        bands are tested with the same width, since the same line model
        must be compared.
    resolution_element_angstrom : `float`, optional
        How much the instrument blurs one wavelength, in Angstroms.
    star_intensity : `numpy.ndarray`, optional
        The star's brightness on the same grid, the one `star_lines` were
        fitted on. Without it no spill is taken off, and any band line at or
        above `NEBULA_BAND_BUMP_SIGNIFICANCE` refuses the star's line.

    Returns
    -------
    lines : `list` [`dict`]
        A copy of `star_lines` in the same order. A line whose verdict was
        detected or possible, and whose band line is above the spill by at
        least `NEBULA_BAND_BUMP_SIGNIFICANCE` error bars in either band, has
        verdict `VERDICT_NEBULA_LIGHT` and these added keys:
        ``"nebula_light_bands"`` (a list of ``"lower"`` and ``"upper"``) and
        ``"nebula_light_significance"`` (the larger band significance, after
        the spill is taken off). Its star ``"significance"`` stays. Other
        entries are unchanged.
    """
    bump_significance = resolve(NEBULA_BAND_BUMP_SIGNIFICANCE).value
    wavelengths = np.asarray(wavelength_angstrom, dtype=float)
    usable = np.isfinite(wavelengths) & (wavelengths <= resolve(MAXIMUM_FITTED_WAVELENGTH_ANGSTROM).value)
    star_brightness = None if star_intensity is None else np.asarray(star_intensity, dtype=float)
    band_entries: dict[str, dict[str, dict[str, object]]] = {}
    pedestals: dict[str, float | None] = {}
    for band_name, band_level in (("lower", lower_band_level), ("upper", upper_band_level)):
        band_values = np.asarray(band_level, dtype=float)
        pedestals[band_name] = (
            None if star_brightness is None else _sky_pedestal(band_values, star_brightness, usable)
        )
        band_lines = detect_emission_lines(
            wavelengths,
            band_values,
            star_line_half_width_angstrom,
            resolution_element_angstrom,
        )
        for entry in band_lines:
            if "significance" not in entry:
                continue
            # Keyed by member line, so a band whose blends were cut
            # differently (a different covered range) still matches.
            for member in entry["members"]:  # type: ignore[attr-defined]
                by_band = band_entries.setdefault(str(member), {})
                kept = by_band.get(band_name)
                if kept is None or float(entry["significance"]) > float(kept["significance"]):  # type: ignore[arg-type]
                    by_band[band_name] = entry

    refused_verdicts = (VERDICT_DETECTED, VERDICT_POSSIBLE)
    result: list[dict[str, object]] = []
    for entry in star_lines:
        copied = dict(entry)
        if entry["verdict"] in refused_verdicts:
            bumped: dict[str, float] = {}
            star_amplitude = float(entry.get("amplitude", 0.0))  # type: ignore[arg-type]
            star_uncertainty = float(entry.get("amplitude_uncertainty", 0.0))  # type: ignore[arg-type]
            for member in entry["members"]:  # type: ignore[attr-defined]
                for name, band_entry in band_entries.get(str(member), {}).items():
                    ratio = _spill_ratio(entry, band_entry, pedestals[name])
                    excess = float(band_entry["amplitude"]) - ratio * star_amplitude  # type: ignore[arg-type]
                    excess_uncertainty = math.hypot(
                        float(band_entry["amplitude_uncertainty"]),  # type: ignore[arg-type]
                        ratio * star_uncertainty,
                    )
                    if excess_uncertainty <= 0.0:
                        continue
                    value = excess / excess_uncertainty
                    if value >= bump_significance:
                        bumped[name] = max(bumped.get(name, -math.inf), value)
            if bumped:
                copied["verdict"] = VERDICT_NEBULA_LIGHT
                copied["nebula_light_bands"] = sorted(bumped)
                copied["nebula_light_significance"] = max(bumped.values())
        result.append(copied)
    return result
