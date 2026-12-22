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

Nothing here depends on a catalog or on a guessed type of star. Each feature
is measured and tested on this spectrum alone. A depth is a fraction of the
continuum, so it must lie between 0 and 1, and it cannot be deeper than the
deepest line of any bundled reference spectrum blurred to the same
resolution; a depth that breaks the first rule gets no verdict.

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
)
from astrometricslib.pipelines.spectroscopy.processing.emission_line_detector import (
    _SAME_LINE_TOLERANCE_ANGSTROM as _SAME_EMISSION_LINE_TOLERANCE_ANGSTROM,
)
from astrometricslib.pipelines.spectroscopy.processing.emission_line_detector import NEBULA_LINE_GROUPS
from astrometricslib.pipelines.spectroscopy.processing.equivalent_width import (
    EquivalentWidthMeasurement,
    measure_equivalent_width,
)
from astrometricslib.pipelines.spectroscopy.processing.ripple_significance import (
    DETECTED_FALSE_ALARM_RATE,
    DETECTED_SIGNIFICANCE,
    MINIMUM_INCONCLUSIVE_SIGNIFICANCE,
    POSSIBLE_FALSE_ALARM_RATE,
    POSSIBLE_SIGNIFICANCE,
    WIDE_CORE_FACTOR,
    ControlDips,
    DetectionLimits,
    false_alarm_rate,
    is_line_shaped,
    ripple_noise_significance,
)
from astrometricslib.pipelines.spectroscopy.processing.side_band_continuum import (
    evaluate_continuum,
    fit_continuums,
    has_both_sides,
    side_band_mask,
)
from astrometricslib.pipelines.spectroscopy.processing.spectral_classifier import (
    GIANT_REFERENCE_SPECTRAL_TYPES,
    REFERENCE_SPECTRAL_TYPES,
    blurred_reference_spectrum,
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
    # The G band is the CH molecular band (near 4300 A) with iron lines. It is
    # not reported for O, B and A stars: see `withhold_g_band_from_hot_stars`
    # in `spectrum_analysis.py`.
    {"name": "G band (CH)", "wavelength_angstrom": 4300.0, "window_angstrom": 20.0},
    # Titanium oxide (TiO) molecular bands of cool stars (K and M types). Each
    # is a band head, a sharp edge with the absorption extending redward, so it
    # has no single center: the head wavelength names it and the dip search
    # runs from the head redward. A band is only ever a dip. Its half-window is
    # the widest allowed (35 A, as for Ca H & K) because a band is broader than
    # a line. The head wavelengths (4955, 5167, 5448, 6159 and 7054 A, in air)
    # are the standard TiO alpha- and gamma-system band heads used in M-dwarf
    # classification (Kirkpatrick, Henry and McCarthy 1991, ApJS 77, 417).
    # TiO appears as a series of bands, so one band alone is not reported (see
    # `MINIMUM_TIO_BANDS`): a lone dip at 5167 is Mg b.
    {
        "name": "Titanium oxide band (4955)",
        "wavelength_angstrom": 4955.0,
        "window_angstrom": 35.0,
        "is_band": True,
    },
    {
        "name": "Titanium oxide band (5167)",
        "wavelength_angstrom": 5167.0,
        "window_angstrom": 35.0,
        "is_band": True,
    },
    {
        "name": "Titanium oxide band (5448)",
        "wavelength_angstrom": 5448.0,
        "window_angstrom": 35.0,
        "is_band": True,
    },
    {
        "name": "Titanium oxide band (6159)",
        "wavelength_angstrom": 6159.0,
        "window_angstrom": 35.0,
        "is_band": True,
    },
    {
        "name": "Titanium oxide band (7054)",
        "wavelength_angstrom": 7054.0,
        "window_angstrom": 35.0,
        "is_band": True,
    },
)

# What a measured feature is: a dip below the continuum (absorption), a bump
# above it (emission), or a molecular band (a dip of a band head, see the
# titanium oxide entries above). Lines are tested for both a dip and, for the
# Balmer lines, a bump; a band only for a dip.
KIND_ABSORPTION = "absorption"
KIND_EMISSION = "emission"
KIND_BAND = "band"

# The two Balmer lines have a named feature above, so the same measurement
# gives each a dip and a bump, and the one that stands out more is reported.
# Every other emission line the emission-line detector names (see
# `EMISSION_ONLY_FEATURES`) has no absorption test, so it is measured as a
# bump only. A bump is the star's light above the local continuum read from
# the side bands, so it needs no reference spectrum and no guess at the star's
# type. Gaps between a cool star's absorption dips stand up as bumps against a
# local continuum (an H-gamma "emission" of 9% to 21% appeared in K and M
# stars on 2026-09-25, which is why the list was once limited to the Balmer
# lines). They are now held back by the control significance (the bump must
# beat the spectrum's own ripple) and by `MINIMUM_EMISSION_HEIGHT`. Dividing by
# the best-fit reference instead was tried and failed: the observed Balmer
# lines are only 55 to 70% as deep as the bundled A0V template's, so every
# Balmer line came out as emission.
EMISSION_TESTED_FEATURES = ("H-alpha", "H-beta")


def _emission_only_window_angstrom(members: tuple[tuple[float, float], ...]) -> float:
    """Give the core half-width for one emission-only line or line pair.

    Parameters
    ----------
    members : `tuple` [`tuple` [`float`, `float`]]
        The (rest wavelength, weight) of each line in the group.

    Returns
    -------
    half_window : `float`
        25 Angstroms, the window H-alpha and H-beta use, or 35 when the group
        spans more than 40 Angstroms ([O III], whose lines are 48 apart). A
        design estimate: no emission-only line has been checked on a real
        spectrum with it.
    """
    rest_wavelengths = [rest for rest, _ in members]
    return 35.0 if max(rest_wavelengths) - min(rest_wavelengths) > 40.0 else 25.0


# The lines that are tested for a bump only. These are the lines of
# `NEBULA_LINE_GROUPS` other than the two Balmer lines above, each at the
# weighted center the emission-line detector uses for the group.
EMISSION_ONLY_FEATURES: tuple[dict[str, object], ...] = tuple(
    {
        "name": name,
        "wavelength_angstrom": sum(rest * weight for rest, weight in members)
        / sum(weight for _, weight in members),
        "window_angstrom": _emission_only_window_angstrom(members),
        "emission_only": True,
    }
    for name, members in NEBULA_LINE_GROUPS
    if name not in ("H-beta", "H-alpha + [N II]")
)

# The emission-line detector's group that each Balmer named feature stands for.
BALMER_FEATURE_FOR_LINE_GROUP: dict[str, str] = {
    "H-beta": "Hydrogen Balmer series (H-beta)",
    "H-alpha + [N II]": "Hydrogen Balmer series (H-alpha)",
}

# A bump is called emission only when it stands at least this fraction of the
# continuum above it. On a bright star the noise is tiny (0.1% of the
# continuum on Schedar), so the spectrum's own slow ripple decides what a
# bump means: what is left of the instrument response, blends of the star's
# own lines and the extraction together lift parts of a smooth spectrum by a
# few percent. The control test measures that ripple in significance, but a
# ripple only one control in a hundred reaches still passes it, and with two
# bump tests on each of a thousand spectra such ripples are found. Schedar (a
# K0 giant with no emission) showed a 3.5% bump at H-alpha, 14.7 sigma with
# p = 0.01, where no reference spectrum of a G or K star, blurred to its
# resolution, shows any bump. Measured 2026-12-17 on 1,088 captured spectra
# of 15 targets: of 6,822 control bumps on 157 spectra where the continuum is
# measured to 0.5% or better (so a bump there is ripple, not noise), 2.0%
# reach 3.5%, 1.2% reach 4%, 0.6% reach 5% (about the 99.5th percentile,
# which is 5.3%) and 0.15% reach 6%. 5% keeps a ripple-only emission call
# below about 1 in 100 spectra before the p-value test, and keeps every bump
# of 6% or more the test found (gamma Cas's H-alpha is 27%, HD 345471's
# 660%).
MINIMUM_EMISSION_HEIGHT = TunedParameter(
    name="spectroscopy.minimum_emission_height",
    default=0.05,
    unit="fraction",
    description="A bump lower than this fraction of the continuum is never called emission.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-24",
    status=EvidenceStatus.MEASURED,
    measured_on=(
        "1,088 captured spectra of 15 targets, 2026-12-17",
        "realcheck239 library copy",
    ),
)

# The least of a feature's search window that must hold good samples. A
# window whose samples were left out (another star's light was in the box, so
# the stretch is blanked) gives a fit on the few that are left, and the bump or
# dip it finds belongs to those few. "About half" was the agreed rule: with
# less than half of a window left, the feature is `not_measurable`, never
# detected. A method choice, not a measurement.
MINIMUM_FEATURE_WINDOW_COVERAGE = TunedParameter(
    name="spectroscopy.minimum_feature_window_coverage",
    default=0.5,
    unit="fraction",
    description="The share of a feature's search window that must hold good samples for a verdict.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-24",
)

# The shape test of an emission bump looks at the bump's own samples: the
# baseline is a straight line through the samples between `INNER` and `OUTER`
# core half-widths from the bump, and the bump's width is read where it falls
# to half its height. 2 and 3 half-widths (50 and 75 A for the 25 A core) are
# just outside the wings of a line blurred to one resolution element (43 A),
# which is about 1 FWHM = 43 A, so the baseline sees continuum and not the
# bump. A method choice.
EMISSION_BASELINE_INNER_HALF_WIDTHS = TunedParameter(
    name="spectroscopy.emission_baseline_inner_half_widths",
    default=2.0,
    unit="× core half-width",
    description="Where the baseline of an emission bump's shape test starts, in core half-widths.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-24",
)
EMISSION_BASELINE_OUTER_HALF_WIDTHS = TunedParameter(
    name="spectroscopy.emission_baseline_outer_half_widths",
    default=3.0,
    unit="× core half-width",
    description="Where the baseline of an emission bump's shape test ends, in core half-widths.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-24",
)

# A line blurred to one resolution element is at least one resolution element
# wide at half height, by the definition of the element. The width read from
# the samples is noisy, and a sample is 0.2 to 0.5 of an element wide, so the
# floor is half an element: below it the bump is one or two samples, a spike.
# Measured 2026-12-20 on the 133 bumps called detected or possible on 800
# stored spectra (Albireo, M 27, M 57, Schedar, Mirfak): the width ran from
# 0.37 to 2.5 elements (median 1.1) and 8 bumps (6%) fell below 0.5, all of
# them on spectra whose element is 45 A or wider (3 or 4 samples across a
# fully blurred line). The credible emission lines checked by hand (the
# H-alpha of Gaia 2026218201335127296 and 2091946117392390656, the H-beta of
# 1827255078298377344, and Sheliak's He I and H-alpha) measure 0.96 to 1.8.
MINIMUM_EMISSION_WIDTH_RESOLUTION_ELEMENTS = TunedParameter(
    name="spectroscopy.minimum_emission_width_resolution_elements",
    default=0.5,
    unit="× resolution element",
    description="An emission bump narrower than this at half height is a spike, not a blurred line.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-24",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("133 emission bumps on 800 stored spectra of 5 targets", "2026-12-20"),
)
# Helium lines that a point-source star may show in emission, and the classes
# of the star's own measured type that may show each (the caller applies the
# type; see `spectrum_analysis.demote_helium_emission_on_cool_stars`). He I
# 5876 is emitted by hot stars with a disk or wind (Be stars and the like); He
# II 4686 needs hotter gas still, so only O and B stars. Every other
# emission-only line stays off for a point source: on point sources those were
# chance outliers, sodium D shoulders and a neighbor's light.
HOT_STAR_EMISSION_LINE_TYPES: dict[str, str] = {"He I 5876": "OBA", "He II 4686": "OB"}

# A helium bump must stand this many sigma above the continuum on the samples'
# own errors (`bump_error_uncertainty`, the extractor's per-sample FLUX_ERR) to
# be called emission on a point source. Measured 2026-12-20 on 13 stored
# spectra whose helium test gave a hit before this rule: the one real line
# (Sheliak's He I 5876, +7% over the continuum, FWHM 33 to 44 A) stands at 75
# sigma; the 12 other hits (sodium D shoulders on F, G and K stars, He II
# artifacts on M and F stars, noise on two A stars) span 1.7 to 22.7 sigma.
# 30 sits between them, 1.3 times above the strongest false hit. The gate
# rests on one real line, so it is only partly measured. It is not a
# stricter p-value: the bump p-values floor near 0.001 (the control count)
# and Sheliak's is 0.001 to 0.005, so p cannot tell it from the noise.
MINIMUM_HELIUM_EMISSION_ERROR_SIGNIFICANCE = TunedParameter(
    name="spectroscopy.minimum_helium_emission_error_significance",
    default=30.0,
    unit="sigma",
    description=(
        "A helium emission bump on a point-source star must stand this many sigma above the continuum "
        "on the samples' own errors."
    ),
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-24",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("13 stored spectra with a helium hit (1 real line, 12 false hits)", "2026-12-20"),
)
# An H-alpha bump at the edge of the search is followed to its peak past the
# edge only when it stands this many sigma above the continuum on the samples'
# own errors (see `_follow_h_alpha_bump`). A borrowed wavelength shift is
# uncertain by about 17 A, and moving by 1 A was enough to put the peak of
# Sheliak's H-alpha outside the 19 A search. Measured 2026-12-22 by running the
# detector at 22,424 line-free places on stored spectra with a borrowed shift:
# the bumps it would have accepted there stand at 96 sigma or less (the
# strongest are other stars' dots), and at 8.4 or less on the 4,751 places of
# spectra where those dots are left out. The two real lines, Sheliak's and
# gamma Cas's H-alpha, stand at 179 to 274 sigma wherever their shift is moved
# by up to two uncertainties. 130 is the geometric middle of 96 and 179. It
# rests on two real lines, so it is only partly measured.
MINIMUM_FOLLOWED_EMISSION_ERROR_SIGNIFICANCE = TunedParameter(
    name="spectroscopy.minimum_followed_emission_error_significance",
    default=130.0,
    unit="sigma",
    description=(
        "An H-alpha bump at the edge of the search must stand this many sigma above the continuum on the "
        "samples' own errors to be followed to its peak past the edge."
    ),
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-24",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=(
        "22,424 line-free places on stored spectra of 14 targets",
        "the H-alpha lines of Sheliak and gamma Cas",
        "2026-12-22",
    ),
)
# The trail of a star's own light has one width along the spectrum, which
# changes only slowly and by noise; light from another object in the box has
# its own width. The size of the change is the median trail width in the
# bump's core over the median in the bands beside it, minus 1 (never
# negative). Measured 2026-12-20 at 3,042 positions with no named line, on 361
# stored spectra of Schedar, Mirfak and Albireo (the change is not zero there:
# faint spectra have noisy widths): the median is 0.065, 90% are below 0.25,
# 95% below 0.35 and 99% below 0.64. 0.35 flags about 1 in 20 line-free
# positions; it is a warning, so it does not change a verdict. The credible
# emission lines checked by hand change by 0.04 to 0.18, and the point-like
# contaminant at 4808 A of FIELD_J52.6438_49.7843 changes the trail from 2.4
# to 1.3 pixels at its peak (0.46).
MAXIMUM_TRAIL_WIDTH_JUMP = TunedParameter(
    name="spectroscopy.maximum_trail_width_jump",
    default=0.35,
    unit="fraction",
    description="A trail this much wider or narrower at an emission bump than beside it is flagged.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-24",
    status=EvidenceStatus.MEASURED,
    measured_on=("3,042 line-free positions on 361 stored spectra of 3 targets", "2026-12-20"),
)

# The answers this module gives for each feature.
VERDICT_DETECTED = "detected"
VERDICT_POSSIBLE = "possible"
# A dip is measured at the line and is more than most noise wiggles, but
# this spectrum's noise is too large to call it real or rule it out.
VERDICT_INCONCLUSIVE = "inconclusive"
VERDICT_NOT_DETECTED = "not_detected"
# The spectrum does not reach the feature (or has too few points there).
VERDICT_NOT_COVERED = "not_covered"
# The feature is reached, but no trustworthy depth can be given: the spectrum
# beside it is too faint or too noisy, there are too few control positions to
# measure the noise, the depth lies outside 0 to 1 or sits on that bound, or
# the dip belongs to a molecular band that overlaps the line.
VERDICT_NOT_MEASURABLE = "not_measurable"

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

# When the spectrum's wavelengths were shifted by its own measured zero point,
# a line can only be off by about the uncertainty of that shift, not by the
# 30 A of an uncalibrated spectrum. The center search then narrows to this
# many uncertainties either side of the rest wavelength. 3 keeps a line whose
# center is off by 3 sigma of the shift, which holds all but 0.3% of the lines
# for a Gaussian error. A design estimate: no real spectrum has been used to
# check it. The search never goes narrower than one candidate step (see
# `_candidate_step`) and never wider than `CENTER_SEARCH_TOLERANCE_ANGSTROM`.
# For a shift borrowed from other stars (uncertainty near 17 A) the cap rules.
# A search out to the full 51 A was measured on 1,137 such spectra and refused:
# it found fewer lines, and its new ones were chance dips. Only a very strong
# H-alpha bump at the edge is looked for that far (`_follow_h_alpha_bump`).
ZERO_POINT_SEARCH_TOLERANCE_UNCERTAINTIES = TunedParameter(
    name="spectroscopy.zero_point_search_tolerance_uncertainties",
    default=3.0,
    unit="× zero-point uncertainty",
    description=(
        "After the zero point is applied, how far from its rest wavelength a feature's dip may be "
        "centered, in uncertainties of that zero point."
    ),
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    status=EvidenceStatus.DESIGN_ESTIMATE,
)

# TiO is a series of bands, so a lone dip at one head is not TiO: the dip at
# 5167 A is also where Mg b sits. A band is reported (detected or possible)
# only when at least this many bands are. Two is the least that makes a
# series, but with the ripple-and-noise test (`ripple_significance`) two
# bands were reported together in an F2V and an F9V star, where the broad
# blanketing of metal lines near 5170 and 5450 A dips like a band. Measured
# 2026-12-18 on 199 stored spectra: at two bands, 2 of 24 F stars and 0 of 23
# G stars, 4 of 56 K and 7 of 26 M stars show a series; at three, none of the
# A to K stars and 2 M stars do (the earlier test showed a series in 1 M star).
MINIMUM_TIO_BANDS = TunedParameter(
    name="spectroscopy.minimum_tio_bands",
    default=3,
    unit="count",
    description="The fewest TiO bands that must be detected together.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("199 stored spectra", "realcheck239 library", "2026-12-18"),
)

# A depth or bump height is a fraction of the local continuum, so it only
# means something when that continuum is clearly above zero. The depth
# uncertainty is the continuum's error as a share of the continuum, so the
# continuum stands 1 / uncertainty errors above zero. Below this factor the
# feature is not measurable. 5 allows depth uncertainties up to 0.2, twice
# `MAXIMUM_UNCERTAINTY_FOR_A_VERDICT`, so it only catches what that cap does
# not already hold down. A design estimate: not checked on a real spectrum.
MINIMUM_CONTINUUM_SIGNIFICANCE = TunedParameter(
    name="spectroscopy.minimum_continuum_significance",
    default=5.0,
    unit="× continuum error",
    description="The least errors the local continuum must stand above zero.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    status=EvidenceStatus.DESIGN_ESTIMATE,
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

# Number of control positions needed before the noise width is measured
# from them. With fewer, the width cannot be measured reliably and a feature
# gets no verdict (`FLAG_TOO_FEW_CONTROLS`). The depth's own uncertainty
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


def _measure_template_dips(
    wavelength_angstrom: np.ndarray,
    intensities: np.ndarray,
    centers: np.ndarray,
    half_window: float,
    resolution_element_angstrom: float,
    settings: _DipSettings,
) -> list[list[_DipMeasurement | None]]:
    """Measure the dips of several spectra on one wavelength grid at once.

    Each spectrum is measured at every center by the rule of `_measure_dips`.
    The spectra share the grid, so each center's core and bands hold the
    same samples in every spectrum, and all of them are fitted in one pass.
    Each fit uses only its own spectrum's samples, so every number is the
    one `_measure_dips` gives for that spectrum alone.

    Parameters
    ----------
    wavelength_angstrom : `np.ndarray`
        Wavelengths, sorted, in Angstroms.
    intensities : `np.ndarray`
        One spectrum's brightness per row.
    centers : `np.ndarray`
        Where to center each core, in Angstroms.
    half_window : `float`
        The core's half-width, in Angstroms.
    resolution_element_angstrom : `float`
        The width of one independent measurement, in Angstroms.
    settings : `_DipSettings`
        The tuned values.

    Returns
    -------
    measurements : `list` [`list` [`_DipMeasurement` or `None`]]
        For each spectrum, one entry per center, as `_measure_dips` gives.
    """
    centers = np.asarray(centers, dtype=float)
    spectrum_count = intensities.shape[0]
    measurements: list[_DipMeasurement | None] = [None] * (spectrum_count * centers.size)
    if centers.size == 0 or spectrum_count == 0:
        return [[] for _ in range(spectrum_count)]
    inner, outer = _shoulder_edges(half_window, resolution_element_angstrom, settings)
    cut_margin = 1e-6
    first = np.searchsorted(wavelength_angstrom, centers - outer - cut_margin, side="left")
    last = np.searchsorted(wavelength_angstrom, centers + outer + cut_margin, side="right")
    run_width = int((last - first).max())
    if run_width > 0:
        # Row `spectrum * len(centers) + center` measures that spectrum at
        # that center.
        all_centers = np.tile(centers, spectrum_count)
        all_first = np.tile(first, spectrum_count)
        all_last = np.tile(last, spectrum_count)
        rows = np.repeat(np.arange(spectrum_count), centers.size)
        rows_per_batch = max(1, _DIP_BATCH_SAMPLES // run_width)
        for batch_start in range(0, all_centers.size, rows_per_batch):
            batch = slice(batch_start, batch_start + rows_per_batch)
            _measure_dip_batch(
                wavelength_angstrom,
                intensities,
                all_centers[batch],
                all_first[batch],
                all_last[batch],
                half_window,
                resolution_element_angstrom,
                settings,
                (inner, outer),
                measurements,
                batch_start,
                intensity_rows=rows[batch],
            )
    return [
        measurements[spectrum * centers.size : (spectrum + 1) * centers.size]
        for spectrum in range(spectrum_count)
    ]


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
    intensity_rows: np.ndarray | None = None,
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
    intensity_rows : `np.ndarray`, optional
        When `intensity` holds one spectrum per row, the row each center of
        the batch is measured on (see `_measure_template_dips`).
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
    in_core = inside & (np.abs(run_offset) <= half_window)
    in_shoulder = inside & side_band_mask(run_offset, inner, outer)
    core_count = in_core.sum(axis=1)
    shoulder_count = in_shoulder.sum(axis=1)
    # Both sides must contribute, or the curve would just extrapolate.
    both_sides = has_both_sides(run_offset, in_shoulder)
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
        group_intensity = (
            intensity[positions[group]]
            if intensity_rows is None
            else intensity[intensity_rows[group][:, None], positions[group]]
        )
        shoulder_mask = in_shoulder[group]
        core_mask = in_core[group]
        # Centering the wavelengths on the feature keeps the fit well behaved.
        shoulder_offsets = group_offset[shoulder_mask].reshape(group.size, shoulder_samples)
        shoulder_intensity = group_intensity[shoulder_mask].reshape(group.size, shoulder_samples)
        core_offsets = group_offset[core_mask].reshape(group.size, core_samples)
        core_intensity = group_intensity[core_mask].reshape(group.size, core_samples)

        coefficients = fit_continuums(shoulder_offsets, shoulder_intensity, settings.polynomial_degree)
        residuals = shoulder_intensity - evaluate_continuum(coefficients, shoulder_offsets)
        continuum_at_core = evaluate_continuum(coefficients, core_offsets)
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


def _feature_equivalent_width(
    wavelength_angstrom: np.ndarray,
    intensity: np.ndarray,
    errors: np.ndarray,
    center: float,
    half_window: float,
    resolution_element_angstrom: float,
    resolution_profile: ResolutionProfile | None,
    sample_correlation: Sequence[float] = (),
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
    sample_correlation : `Sequence` [`float`], optional
        The correlation of the noise of samples 1, 2, ... apart.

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
        sample_correlation,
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


# The deepest dip any bundled reference spectrum shows at each named feature,
# at one resolution. Measuring all 130 references takes about a second, so
# the answer is kept for the next spectrum with the same resolution.
_deepest_template_depth_cache: dict[tuple[object, ...], dict[str, float]] = {}


def deepest_template_depths(
    resolution_element_angstrom: float | None = None,
    resolution_profile: ResolutionProfile | None = None,
    tolerance_angstrom: float | None = None,
) -> dict[str, float]:
    """Find the deepest dip any reference spectrum shows at each named feature.

    Every bundled reference (dwarfs and giants, hot to cool) is blurred to
    the instrument's resolution and measured with exactly the dip
    measurement used on the real spectrum, including the search for the best
    center within the tolerance. A real star's line cannot be deeper than
    the deepest line a reference of any type shows, so a measured depth
    above this is suspect (see `FLAG_DEEPER_THAN_ANY_TEMPLATE`).

    Parameters
    ----------
    resolution_element_angstrom : `float`, optional
        The instrument's resolution element, in Angstroms. Defaults to
        `FALLBACK_RESOLUTION_ELEMENT_ANGSTROM`.
    resolution_profile : `ResolutionProfile`, optional
        How the blur changes along the spectrum. When given, the references
        are blurred by the resolution element at each wavelength.
    tolerance_angstrom : `float`, optional
        The center search tolerance, in Angstroms. Defaults to
        `CENTER_SEARCH_TOLERANCE_ANGSTROM`.

    Returns
    -------
    depths : `dict` [`str`, `float`]
        The deepest fractional dip, by feature name in `NAMED_FEATURES`. A
        feature no reference reaches is left out.
    """
    if resolution_element_angstrom is None:
        resolution_element_angstrom = resolve(FALLBACK_RESOLUTION_ELEMENT_ANGSTROM).value
    if tolerance_angstrom is None:
        tolerance_angstrom = resolve(CENTER_SEARCH_TOLERANCE_ANGSTROM).value
    profile_key = (
        None
        if resolution_profile is None
        else (
            tuple(np.round(resolution_profile.wavelength_angstrom, 1)),
            tuple(np.round(resolution_profile.resolution_element_angstrom, 1)),
        )
    )
    cache_key = (round(resolution_element_angstrom, 1), profile_key, round(tolerance_angstrom, 1))
    if cache_key in _deepest_template_depth_cache:
        return _deepest_template_depth_cache[cache_key]

    settings = _dip_settings()
    spectral_types = (*REFERENCE_SPECTRAL_TYPES, *GIANT_REFERENCE_SPECTRAL_TYPES)
    blurred = [
        blurred_reference_spectrum(spectral_type, resolution_element_angstrom, resolution_profile)
        for spectral_type in spectral_types
    ]
    # The references share one wavelength grid, so each feature's candidate
    # dips are measured in all of them at once (`_measure_template_dips`),
    # by the same rule `_candidate_dips` applies to each one alone. A
    # reference on a grid of its own is measured alone.
    groups: dict[bytes, list[int]] = {}
    for template_index, (wavelength, _flux) in enumerate(blurred):
        groups.setdefault(np.asarray(wavelength, dtype=float).tobytes(), []).append(template_index)
    candidates: list[list[list[_DipMeasurement | None]]] = [[] for _ in spectral_types]
    for members in groups.values():
        template_wavelength = blurred[members[0]][0]
        smoothed = np.array([blurred[template_index][1] for template_index in members])
        step = _candidate_step(template_wavelength)
        for feature in NAMED_FEATURES:
            by_member = _measure_template_dips(
                template_wavelength,
                smoothed,
                _candidate_centers(float(feature["wavelength_angstrom"]), tolerance_angstrom, step),
                float(feature["window_angstrom"]),
                resolution_element_angstrom,
                settings,
            )
            for template_index, measurements in zip(members, by_member, strict=True):
                candidates[template_index].append(measurements)
    depths: dict[str, float] = {}
    for template_index in range(len(spectral_types)):
        for feature, measurements in zip(NAMED_FEATURES, candidates[template_index], strict=True):
            measurable = [
                candidate.depth
                for candidate in measurements
                if candidate is not None and candidate.continuum_measurable
            ]
            if measurable:
                name = str(feature["name"])
                depths[name] = max(depths.get(name, 0.0), max(measurable))
    _deepest_template_depth_cache[cache_key] = depths
    return depths


def measure_template_feature_depth(
    template_wavelength_angstrom: np.ndarray,
    template_flux: np.ndarray,
    rest_wavelength_angstrom: float,
    half_window_angstrom: float,
    resolution_element_angstrom: float,
    tolerance_angstrom: float,
    is_emission: bool = False,
    is_band: bool = False,
) -> float | None:
    """Measure how much a reference spectrum shows one feature.

    This is the dip measurement `detect_named_features` uses
    (`_candidate_dips`, with the same search for the best center within the
    tolerance), in the feature's own direction, run on a noiseless
    reference spectrum instead of an observed one. The depth is a
    fraction of the continuum, so the reference's scale does not matter.

    Parameters
    ----------
    template_wavelength_angstrom, template_flux : `np.ndarray`
        A reference spectrum already blurred to the observed spectrum's
        resolution (see `spectral_classifier.blurred_reference_spectrum`).
    rest_wavelength_angstrom : `float`
        The feature's rest wavelength, in Angstroms.
    half_window_angstrom : `float`
        The core's half-width, in Angstroms.
    resolution_element_angstrom : `float`
        The observed spectrum's resolution element, in Angstroms.
    tolerance_angstrom : `float`
        How far either side of the rest wavelength to search, in Angstroms.
    is_emission : `bool`, optional
        Measure a bump (emission) instead of a dip (absorption).
    is_band : `bool`, optional
        The feature is a band head: only centers from the head redward count.

    Returns
    -------
    depth : `float` or `None`
        The deepest dip (or, for emission, the tallest bump) as a positive
        fraction of the continuum, or `None` when the reference does not cover
        the feature or its continuum cannot be measured there.
    """
    wavelength = np.asarray(template_wavelength_angstrom, dtype=float)
    flux = np.asarray(template_flux, dtype=float)
    valid = np.isfinite(wavelength) & np.isfinite(flux)
    wavelength, flux = wavelength[valid], flux[valid]
    order = np.argsort(wavelength)
    wavelength, flux = wavelength[order], flux[order]
    if wavelength.size < resolve(_MINIMUM_SPECTRUM_POINTS).value:
        return None
    candidates = _candidate_dips(
        wavelength,
        flux,
        rest_wavelength_angstrom,
        half_window_angstrom,
        resolution_element_angstrom,
        tolerance_angstrom,
    )
    if is_band and not is_emission:
        candidates = [
            candidate for candidate in candidates if candidate.center_angstrom >= rest_wavelength_angstrom
        ]
    depths = [candidate.depth for candidate in candidates if candidate.continuum_measurable]
    if not depths:
        return None
    return -min(depths) if is_emission else max(depths)


def _label_features_sharing_a_dip(
    entries: list[dict[str, object]], resolution_element_angstrom: float
) -> None:
    """Label features that report the same dip, so it is not read as two lines.

    Each feature looks for its best dip within the center search tolerance
    of its rest wavelength, independently of the others. Two features whose
    rest wavelengths are closer together than the instrument can separate
    (the G band at 4300 A and H-gamma at 4340 A, against a resolution
    element of 45 to 50 A) therefore find nearly the same dip. The spectrum
    cannot say which of the two lines made the dip, so neither is given up:
    both keep their verdicts, and each gets ``"blended_with"`` naming the
    other (the shared-dip label). Earlier versions gave the dip to one
    feature and set the other to `VERDICT_INCONCLUSIVE`; that threw away
    real detections of the line the dip belonged to (issue 144).

    A dip is shared when two features of the same kind have their measured
    centers closer than the resolution element and at least one of them is
    reported as `VERDICT_DETECTED` or `VERDICT_POSSIBLE`. The other one is
    labeled whatever its own verdict is: the two measure the same dip with
    slightly different cores, so one can pass a cutoff the other just misses,
    and the label must not depend on which side of the cutoff it fell. Two
    features that are both not reported are not labeled. Where more than two
    features share a dip, each names the one whose dip is nearest its own,
    then the one with the lower rest wavelength. Changes `entries` in place.

    No star type is used to say which of the two owns the dip: the dip stays
    unattributed, and each entry keeps its own measurement.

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


# A line's dip counts as inside a molecular band when its center lies within
# the band's own half-window plus one resolution element of the band's
# center. At that distance the instrument's blur cannot tell the band's
# absorption from a line's, and the band's side continuum bands fall on the
# line. Chosen as the same one-resolution-element rule the shared-dip label
# uses (see `_label_features_sharing_a_dip`), widened by the band's core.
FLAG_DIP_INSIDE_BAND = "dip_inside_band"


def _attribute_dips_to_bands(entries: list[dict[str, object]], resolution_element_angstrom: float) -> None:
    """Give a hydrogen line's dip to the molecular band it sits inside.

    A titanium oxide band is a broad dip that, at this resolution, can sit
    where a Balmer line is expected (a TiO band read as H-beta in the M star
    DO 23865). When a band is reported (detected or possible) and a hydrogen
    line's reported dip lies inside it, the dip is the band's: the line is
    `VERDICT_NOT_MEASURABLE`, flagged `FLAG_DIP_INSIDE_BAND`, and
    ``"blended_with"`` names the band. The band keeps its verdict.

    Other lines are only labeled. The TiO 5167 band head sits 8 A from the
    Mg b triplet, so a Mg b dip is also a TiO dip and the spectrum cannot say
    which made it. As for two lines that share a dip (see
    `_label_features_sharing_a_dip`), both keep their verdicts and each names
    the other in ``"blended_with"``. Changes `entries` in place.

    Parameters
    ----------
    entries : `list` [`dict`]
        The per-feature entries built by `detect_named_features`.
    resolution_element_angstrom : `float`
        The width of one independent measurement, in Angstroms.
    """
    window_by_name = {str(feature["name"]): float(feature["window_angstrom"]) for feature in NAMED_FEATURES}
    reported = (VERDICT_DETECTED, VERDICT_POSSIBLE)
    bands = [entry for entry in entries if entry.get("kind") == KIND_BAND and entry["verdict"] in reported]
    if not bands:
        return
    for entry in entries:
        if entry.get("kind") != KIND_ABSORPTION or entry["verdict"] not in reported:
            continue
        center = float(entry["measured_wavelength_angstrom"])  # type: ignore[arg-type]
        owners = [
            band
            for band in bands
            if abs(center - float(band["measured_wavelength_angstrom"]))  # type: ignore[arg-type]
            < window_by_name[str(band["feature"])] + resolution_element_angstrom
        ]
        if not owners:
            continue
        owner = min(
            owners,
            key=lambda band: abs(center - float(band["measured_wavelength_angstrom"])),  # type: ignore[arg-type]
        )
        if "Balmer" in str(entry["feature"]):
            entry["verdict"] = VERDICT_NOT_MEASURABLE
            entry["blended_with"] = owner["feature"]
            entry["flags"].append(FLAG_DIP_INSIDE_BAND)  # type: ignore[attr-defined]
        elif entry["blended_with"] is None and owner["blended_with"] is None:
            entry["blended_with"] = owner["feature"]
            owner["blended_with"] = entry["feature"]


def _require_corroborated_bands(entries: list[dict[str, object]]) -> None:
    """Drop a lone titanium oxide band, which is not TiO.

    TiO shows as a series of bands. When fewer than `MINIMUM_TIO_BANDS` bands
    are reported (detected or possible), the reported ones are set to
    `VERDICT_NOT_DETECTED` and flagged `FLAG_LONE_BAND`: a single dip at a
    head, such as 5167 A beside Mg b, is a line, not TiO. Changes `entries`
    in place.

    Parameters
    ----------
    entries : `list` [`dict`]
        The per-feature entries built by `detect_named_features`.
    """
    reported = [
        entry
        for entry in entries
        if entry.get("kind") == KIND_BAND and entry["verdict"] in (VERDICT_DETECTED, VERDICT_POSSIBLE)
    ]
    if len(reported) >= resolve(MINIMUM_TIO_BANDS).value:
        return
    for entry in reported:
        entry["verdict"] = VERDICT_NOT_DETECTED
        entry["flags"].append(FLAG_LONE_BAND)  # type: ignore[attr-defined]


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
) -> float:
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
    """
    location, width = stats.gumbel_r.fit(np.array(control_significances))
    width = max(float(width), _MINIMUM_NOISE_WIDTH * resolve(_GUMBEL_WIDTH_FLOOR_FRACTION).value)
    return float(stats.gumbel_r.sf(observed_significance, loc=location, scale=width))


def _verdict_for(
    magnitude: float,
    p_value: float,
    detected_p_value: float | None = None,
    possible_p_value: float | None = None,
) -> str:
    """Turn a feature's size and p-value into a verdict, before the noise cap.

    Parameters
    ----------
    magnitude : `float`
        How far below the continuum a dip is, or above it a bump is, as a
        fraction of the continuum.
    p_value : `float`
        The chance of a result at least this significant in noise, after
        allowing for both directions.
    detected_p_value, possible_p_value : `float`, optional
        The p-values at or below which a feature is detected or possible;
        default `DETECTED_P_VALUE` and `POSSIBLE_P_VALUE`. An absorption dip
        passes its false-alarm goals (see `ripple_significance`).

    Returns
    -------
    verdict : `str`
        `VERDICT_DETECTED`, `VERDICT_POSSIBLE`, `VERDICT_INCONCLUSIVE` or
        `VERDICT_NOT_DETECTED`.
    """
    detected_p_value = resolve(DETECTED_P_VALUE).value if detected_p_value is None else detected_p_value
    possible_p_value = resolve(POSSIBLE_P_VALUE).value if possible_p_value is None else possible_p_value
    if magnitude >= resolve(MINIMUM_REPORTED_DEPTH).value and p_value <= detected_p_value:
        return VERDICT_DETECTED
    if magnitude >= resolve(MINIMUM_REPORTED_DEPTH).value and p_value <= possible_p_value:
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
    center_search_tolerance_angstrom: float | None = None,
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
    center_search_tolerance_angstrom : `float`, optional
        How far either side of each control position the search reaches, in
        Angstroms: the same tolerance the features are searched with.
        Defaults to `CENTER_SEARCH_TOLERANCE_ANGSTROM`.

    Returns
    -------
    dip_significances, bump_significances : `tuple` [`list`, `list`]
        For each control position that could be measured, the significance
        of its best dip and of its best bump (as a positive number).
    """
    if center_search_tolerance_angstrom is None:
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


# Where the air hides the star's light (oxygen B and A bands, the water band
# near 7200 A) and where the response has fallen away (beyond 7800 A). A
# control
# whose window reaches one would measure the air, not the spectrum's ripple.
# Start and end of each, in Angstroms.
TELLURIC_WINDOWS_ANGSTROM = ((6840.0, 6950.0), (7150.0, 7350.0), (7560.0, 7720.0), (7800.0, 1.0e5))


def control_dips(
    wavelength_angstrom: np.ndarray,
    intensity: np.ndarray,
    half_window: float,
    resolution_element_angstrom: float,
    center_search_tolerance_angstrom: float,
) -> ControlDips:
    """Measure the best dip at every line-free, air-free control position.

    The search is the one a named feature gets, so a control's dip carries the
    same noise, ripple and price for trying several centers.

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
    center_search_tolerance_angstrom : `float`
        How far either side of each control position the search reaches.

    Returns
    -------
    controls : `ControlDips`
        One entry for each control position that could be measured.
    """
    settings = _dip_settings()
    step = _candidate_step(wavelength_angstrom)
    reach = center_search_tolerance_angstrom + half_window
    centers = _control_centers(
        wavelength_angstrom, half_window, center_search_tolerance_angstrom, resolution_element_angstrom
    )
    for start, end in TELLURIC_WINDOWS_ANGSTROM:
        centers = centers[(centers + reach < start) | (centers - reach > end)]
    groups = [_candidate_centers(float(c), center_search_tolerance_angstrom, step) for c in centers]
    measured = _measure_dips(
        wavelength_angstrom,
        intensity,
        np.concatenate(groups) if groups else np.array([]),
        half_window,
        resolution_element_angstrom,
        settings,
    )
    kept: list[float] = []
    best: list[_DipMeasurement] = []
    position = 0
    for center, group in zip(centers, groups, strict=True):
        found = [
            m for m in measured[position : position + group.size] if m is not None and m.continuum_measurable
        ]
        position += group.size
        if found:
            kept.append(float(center))
            best.append(max(found, key=lambda m: m.significance))
    depths = np.array([m.depth for m in best])
    ratio = _wide_to_narrow_ratio(
        wavelength_angstrom,
        intensity,
        np.array([m.center_angstrom for m in best]),
        depths,
        half_window,
        resolution_element_angstrom,
        settings,
    )
    return ControlDips(np.array(kept), depths, np.array([m.depth_uncertainty for m in best]), ratio)


def _wide_to_narrow_ratio(
    wavelength_angstrom: np.ndarray,
    intensity: np.ndarray,
    centers: np.ndarray,
    depths: np.ndarray,
    half_window: float,
    resolution_element_angstrom: float,
    settings: _DipSettings,
) -> np.ndarray:
    """Measure how much of each dip's depth stays in a wider core.

    Parameters
    ----------
    wavelength_angstrom, intensity : `np.ndarray`
        The spectrum, sorted by wavelength.
    centers, depths : `np.ndarray`
        Where each dip was found and its depth with the ordinary core.
    half_window : `float`
        The ordinary core's half-width, in Angstroms.
    resolution_element_angstrom : `float`
        The width of one independent measurement, in Angstroms.
    settings : `_DipSettings`
        The tuned values a dip measurement reads.

    Returns
    -------
    ratio : `np.ndarray`
        The wider core's depth over the ordinary depth; `nan` where either is
        not a measurable positive dip.
    """
    wide = _measure_dips(
        wavelength_angstrom,
        intensity,
        centers,
        resolve(WIDE_CORE_FACTOR).value * half_window,
        resolution_element_angstrom,
        settings,
    )
    wide_depths = np.array([m.depth if m is not None and m.continuum_measurable else np.nan for m in wide])
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(depths > 0.0, wide_depths / depths, np.nan)


def center_search_tolerance_angstrom(
    wavelength_angstrom: np.ndarray, zero_point_uncertainty_angstrom: float | None = None
) -> float:
    """Say how far from its rest wavelength a feature's dip may be centered.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The spectrum's wavelengths, sorted, in Angstroms. Their spacing sets
        the narrowest search that still tries three centers.
    zero_point_uncertainty_angstrom : `float`, optional
        The uncertainty of the zero-point shift that was applied to this
        spectrum, in Angstroms, or `None` when no shift was applied (the
        scale is then known only to `CENTER_SEARCH_TOLERANCE_ANGSTROM`).

    Returns
    -------
    tolerance : `float`
        `CENTER_SEARCH_TOLERANCE_ANGSTROM` when no shift was applied.
        Otherwise `ZERO_POINT_SEARCH_TOLERANCE_UNCERTAINTIES` times the
        shift's uncertainty, but no narrower than one candidate step and no
        wider than the unshifted tolerance.
    """
    widest = resolve(CENTER_SEARCH_TOLERANCE_ANGSTROM).value
    if (
        zero_point_uncertainty_angstrom is None
        or not math.isfinite(zero_point_uncertainty_angstrom)
        or zero_point_uncertainty_angstrom < 0
    ):
        return widest
    narrowed = resolve(ZERO_POINT_SEARCH_TOLERANCE_UNCERTAINTIES).value * zero_point_uncertainty_angstrom
    return min(widest, max(narrowed, _candidate_step(wavelength_angstrom)))


# Why a feature is flagged. A flag says why a feature's depth cannot be
# trusted; it replaces the per-feature `reason` text.
FLAG_TOO_FEW_CONTROLS = "too_few_controls"
# An emission-only line whose search window reaches the air's own absorption
# (oxygen and water bands, `TELLURIC_WINDOWS_ANGSTROM`): the air makes the
# bump or hides it, so the line is not measured.
FLAG_IN_AIR_BAND = "in_air_band"
# A feature whose search window has blanked samples (not-a-number brightness,
# for example under another star's dot) and too few good ones left to measure:
# it is listed as not measurable, never left out as if the spectrum did not
# reach it.
FLAG_SAMPLES_BLANKED = "samples_blanked"
FLAG_CONTINUUM_NOT_MEASURABLE = "continuum_not_measurable"
FLAG_NOISE_LIMITED = "noise_limited"
FLAG_CONTINUUM_NOT_SIGNIFICANT = "continuum_not_significant"
FLAG_LONE_BAND = "lone_band"
FLAG_DIP_NOT_LINE_SHAPED = "dip_not_line_shaped"
# An emission bump whose peak is at the edge of the center search window: the
# search stopped, it did not find a peak, so the line may lie outside it.
FLAG_EMISSION_AT_SEARCH_EDGE = "emission_at_search_edge"
# An H-alpha bump found past the edge of the search (`_follow_h_alpha_bump`)
# whose distance from rest does not agree with the star's own H-beta dip.
FLAG_EMISSION_SHIFT_DISAGREES = "emission_shift_disagrees_with_h_beta"
# An emission bump narrower than a blurred line can be (a spike).
FLAG_EMISSION_TOO_NARROW = "emission_too_narrow"
# The trail is much wider or narrower at the bump than beside it: the light is
# probably another object's, not this star's. A warning; the verdict stays.
FLAG_TRAIL_WIDTH_JUMP = "trail_width_jump"
# The bump's measured errors alone leave it below the detection limit.
FLAG_EMISSION_NOT_SIGNIFICANT_BY_ERRORS = "emission_not_significant_by_errors"
# A bump of a line other than hydrogen that lies within one resolution element
# of a named absorption line (He I 5876 and the sodium D lines are 17 Angstroms
# apart): this instrument cannot tell the line from the edge of the absorption
# line, so the bump is only inconclusive.
FLAG_EMISSION_ON_ABSORPTION_SHOULDER = "emission_on_absorption_shoulder"
# A helium emission bump that the measured test refuses (see
# `HOT_STAR_EMISSION_LINE_TYPES`): too faint on the samples' own errors to
# stand apart from the noise (`MINIMUM_HELIUM_EMISSION_ERROR_SIGNIFICANCE`).
FLAG_EMISSION_BELOW_HELIUM_GATE = "emission_below_helium_gate"
# A helium emission bump on a star whose own measured type is too cool for
# that line to be emission. Set by
# `spectrum_analysis.demote_helium_emission_on_cool_stars`.
FLAG_EMISSION_NEEDS_HOT_STAR = "emission_needs_hot_star"
# A forbidden or helium line on a point source in a spectrum with no feature
# analysis (faint or mostly unusable). Only an extended target (glowing gas)
# shows the forbidden lines, and the helium lines need the star's own type,
# which such a spectrum does not have. Set by
# `spectrum_analysis.gate_emission_lines_without_feature_analysis`.
FLAG_EMISSION_NEEDS_EXTENDED_SOURCE = "emission_needs_extended_source"
# The line is [O I] 6300, which the night sky itself shines in. What is left
# of the sky after it is taken off can show as a bump on any star.
FLAG_EMISSION_IS_AIRGLOW = "emission_airglow"
# The spectrum is mostly a neighbor star's light (see
# `NEIGHBOR_DOMINATED_SHARE`), so a bump in it may be the neighbor's, not this
# star's. Set by `hold_back_emission_on_neighbor_light`; the verdict is lowered
# to inconclusive and this flag says why.
FLAG_EMISSION_ON_NEIGHBOR_LIGHT = "emission_on_neighbor_light"
FLAG_DEPTH_OUTSIDE_RANGE = "depth_outside_0_to_1"
FLAG_DEPTH_ON_BOUND = "depth_on_bound"
FLAG_DEEPER_THAN_ANY_TEMPLATE = "deeper_than_any_template"

# A depth this close to 1 counts as sitting on the bound. A depth of exactly 1
# means the core holds no light at all.
_DEPTH_BOUND_TOLERANCE = 1e-6

# How the p-value was made: calibrated on this spectrum's own control windows
# (see `_control_significances`), not from a formula.
P_VALUE_METHOD = "control_windows"

# How the p-value of an absorption dip or a band is found: against the
# ripple and noise of the nearest control positions
# (`ripple_noise_significance`), read as a false-alarm rate
# (`false_alarm_rate`). An emission bump keeps `P_VALUE_METHOD`.
RIPPLE_NOISE_P_VALUE_METHOD = "ripple_noise_controls"


def _depth_bound_flags(depth: float, verdict: str, kind: str = KIND_ABSORPTION) -> list[str]:
    """Flag a depth that a fraction of the continuum cannot take.

    A depth is how far the core sits below the continuum, as a fraction of
    it, so an absorption depth lies between 0 and 1, and a depth of exactly 1
    is the bound itself. An emission height has no upper bound: a line taller
    than the continuum is physical (Be stars, nebulae). A bump over a
    continuum that is not clearly above zero is caught instead by
    `MINIMUM_CONTINUUM_SIGNIFICANCE`.

    Parameters
    ----------
    depth : `float`
        The fractional depth of the dip or bump.
    kind : `str`
        What the feature is. An emission feature is never flagged.
    verdict : `str`
        The verdict the p-value and depth first gave. A negative depth is an
        absent line (nothing dips there), which is a normal not-detected
        result, so a negative depth is flagged only when the line was
        reported.

    Returns
    -------
    flags : `list` [`str`]
        `FLAG_DEPTH_OUTSIDE_RANGE` and/or `FLAG_DEPTH_ON_BOUND`; empty when
        the depth is inside the bounds.
    """
    flags: list[str] = []
    if kind == KIND_EMISSION:
        return flags
    if depth > 1.0 + _DEPTH_BOUND_TOLERANCE or (depth < 0.0 and verdict != VERDICT_NOT_DETECTED):
        flags.append(FLAG_DEPTH_OUTSIDE_RANGE)
    elif depth >= 1.0 - _DEPTH_BOUND_TOLERANCE:
        flags.append(FLAG_DEPTH_ON_BOUND)
    return flags


def _has_blanked_samples(
    blanked_wavelength_angstrom: np.ndarray, rest_wavelength_angstrom: float, reach_angstrom: float
) -> bool:
    """Say whether any blanked sample lies in a feature's search window.

    Parameters
    ----------
    blanked_wavelength_angstrom : `numpy.ndarray`
        The wavelengths of the samples whose brightness is blank, sorted.
    rest_wavelength_angstrom : `float`
        The feature's wavelength, in Angstroms.
    reach_angstrom : `float`
        How far from it the test looks (the core's half-width plus the search
        tolerance), in Angstroms.

    Returns
    -------
    has_blanked : `bool`
        `True` when a blanked sample is inside the window.
    """
    low = np.searchsorted(blanked_wavelength_angstrom, rest_wavelength_angstrom - reach_angstrom, side="left")
    high = np.searchsorted(
        blanked_wavelength_angstrom, rest_wavelength_angstrom + reach_angstrom, side="right"
    )
    return bool(high > low)


class EmissionShape(NamedTuple):
    """How an emission bump looks in the samples themselves.

    Attributes
    ----------
    peak_angstrom : `float`
        The wavelength of the highest sample above the baseline.
    width_angstrom : `float`
        The full width of the bump at half its height, in Angstroms. A bump
        that stays above half its height out to the edge of the baseline
        window is given the window's width.
    """

    peak_angstrom: float
    width_angstrom: float


def _blanked_share(
    wavelength_angstrom: np.ndarray,
    blanked_wavelength_angstrom: np.ndarray,
    rest_wavelength_angstrom: float,
    reach_angstrom: float,
) -> float:
    """Give the share of a feature's search window whose samples are blanked.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The wavelengths of the good samples, sorted, in Angstroms.
    blanked_wavelength_angstrom : `numpy.ndarray`
        The wavelengths of the blanked samples, sorted.
    rest_wavelength_angstrom : `float`
        The feature's wavelength, in Angstroms.
    reach_angstrom : `float`
        How far from it the test looks, in Angstroms.

    Returns
    -------
    share : `float`
        Blanked samples over all samples in the window; 0 when the window has
        none.
    """
    low = rest_wavelength_angstrom - reach_angstrom
    high = rest_wavelength_angstrom + reach_angstrom
    good = int(
        np.searchsorted(wavelength_angstrom, high, side="right")
        - np.searchsorted(wavelength_angstrom, low, side="left")
    )
    blanked = int(
        np.searchsorted(blanked_wavelength_angstrom, high, side="right")
        - np.searchsorted(blanked_wavelength_angstrom, low, side="left")
    )
    total = good + blanked
    return 0.0 if total == 0 else blanked / total


def measure_emission_shape(
    wavelength_angstrom: np.ndarray,
    intensity: np.ndarray,
    center_angstrom: float,
    half_window_angstrom: float,
) -> EmissionShape | None:
    """Measure the peak position and width of an emission bump.

    The baseline is a straight line through the samples that lie between
    `EMISSION_BASELINE_INNER_HALF_WIDTHS` and
    `EMISSION_BASELINE_OUTER_HALF_WIDTHS` core half-widths from the center,
    on both sides. The peak is the highest
    sample above it within one core half-width of the center. The width is
    taken where the samples fall to half the peak, found by straight lines
    between neighboring samples.

    Parameters
    ----------
    wavelength_angstrom, intensity : `numpy.ndarray`
        The spectrum's good samples, sorted by wavelength.
    center_angstrom : `float`
        The center the bump search gave, in Angstroms.
    half_window_angstrom : `float`
        The core's half-width, in Angstroms.

    Returns
    -------
    shape : `EmissionShape` or `None`
        `None` when a side of the baseline has fewer than two samples or
        nothing in the core is above the baseline.
    """
    inner = resolve(EMISSION_BASELINE_INNER_HALF_WIDTHS).value * half_window_angstrom
    outer = resolve(EMISSION_BASELINE_OUTER_HALF_WIDTHS).value * half_window_angstrom
    offset = wavelength_angstrom - center_angstrom
    in_band = (np.abs(offset) >= inner) & (np.abs(offset) <= outer)
    if (in_band & (offset < 0)).sum() < 2 or (in_band & (offset > 0)).sum() < 2:
        return None
    slope, level = np.polyfit(offset[in_band], intensity[in_band], 1)
    excess = intensity - (level + slope * offset)
    core = np.flatnonzero(np.abs(offset) <= half_window_angstrom)
    if core.size == 0:
        return None
    peak_index = int(core[np.argmax(excess[core])])
    peak = float(excess[peak_index])
    if peak <= 0.0:
        return None
    half_height = peak / 2.0
    inside = np.flatnonzero(np.abs(offset) < outer)
    first, last = int(inside[0]), int(inside[-1])

    def crossing(step: int) -> float:
        """Find where the bump falls to half its height on one side.

        Parameters
        ----------
        step : `int`
            -1 to walk toward shorter wavelengths, +1 toward longer ones.

        Returns
        -------
        wavelength : `float`
            The crossing, in Angstroms; the window's edge when the bump
            never falls that far.
        """
        index = peak_index
        limit = first if step < 0 else last
        while index != limit and excess[index + step] >= half_height:
            index += step
        if index == limit:
            return float(wavelength_angstrom[limit])
        near, far = excess[index], excess[index + step]
        fraction = (near - half_height) / (near - far)
        return float(
            wavelength_angstrom[index]
            + fraction * (wavelength_angstrom[index + step] - wavelength_angstrom[index])
        )

    return EmissionShape(float(wavelength_angstrom[peak_index]), crossing(+1) - crossing(-1))


def trail_width_jump(
    wavelength_angstrom: np.ndarray,
    trail_width_px: np.ndarray,
    center_angstrom: float,
    half_window_angstrom: float,
) -> float | None:
    """Measure how much the trail's width changes at a bump.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The wavelengths of the good samples, sorted, in Angstroms.
    trail_width_px : `numpy.ndarray`
        The trail's width at each sample (finite or not), in pixels.
    center_angstrom : `float`
        The bump's center, in Angstroms.
    half_window_angstrom : `float`
        The core's half-width, in Angstroms.

    Returns
    -------
    jump : `float` or `None`
        The median width in the core over the median width in the baseline
        bands (see `measure_emission_shape`), minus 1, as a size (never
        negative). `None` when the core or either band has fewer than two
        finite widths.
    """
    inner = resolve(EMISSION_BASELINE_INNER_HALF_WIDTHS).value * half_window_angstrom
    outer = resolve(EMISSION_BASELINE_OUTER_HALF_WIDTHS).value * half_window_angstrom
    offset = np.abs(wavelength_angstrom - center_angstrom)
    finite = np.isfinite(trail_width_px) & (trail_width_px > 0)
    core = finite & (offset <= half_window_angstrom)
    band = finite & (offset >= inner) & (offset <= outer)
    if core.sum() < 2 or band.sum() < 2:
        return None
    return abs(float(np.median(trail_width_px[core]) / np.median(trail_width_px[band])) - 1.0)


def bump_error_uncertainty(
    wavelength_angstrom: np.ndarray,
    intensity: np.ndarray,
    errors: np.ndarray,
    center_angstrom: float,
    half_window_angstrom: float,
    height: float,
    resolution_element_angstrom: float,
) -> float | None:
    """Give a bump's height uncertainty from the samples' own errors.

    The core's mean level has the error of its samples, counted as
    independent measurements the same way the scatter-based uncertainty
    counts them (at most one per resolution element). It is divided by the
    continuum under the core, which is the core's mean level over one plus
    the bump's height.

    Parameters
    ----------
    wavelength_angstrom, intensity, errors : `numpy.ndarray`
        The good samples, sorted, and each one's 1-sigma error.
    center_angstrom : `float`
        The bump's center, in Angstroms.
    half_window_angstrom : `float`
        The core's half-width, in Angstroms.
    height : `float`
        The bump's height as a fraction of the continuum (positive).
    resolution_element_angstrom : `float`
        The width of one independent measurement, in Angstroms.

    Returns
    -------
    uncertainty : `float` or `None`
        The 1-sigma error of the height, as a fraction of the continuum;
        `None` when the core has no finite error or no light above zero.
    """
    in_core = (np.abs(wavelength_angstrom - center_angstrom) <= half_window_angstrom) & np.isfinite(errors)
    count = int(in_core.sum())
    if count == 0:
        return None
    level = float(np.mean(intensity[in_core]))
    if level <= 0.0:
        return None
    continuum = level / (1.0 + height)
    independent = max(1.0, min(float(count), 2.0 * half_window_angstrom / resolution_element_angstrom))
    return float(math.sqrt(float(np.mean(errors[in_core] ** 2)) / independent) / continuum)


def _bump_reported_uncertainty(
    scatter_uncertainty: float,
    wavelength_angstrom: np.ndarray,
    intensity: np.ndarray,
    errors: np.ndarray | None,
    center_angstrom: float,
    half_window_angstrom: float,
    height: float,
    resolution_element_angstrom: float,
) -> float:
    """Give the uncertainty reported for an emission bump's height.

    Parameters
    ----------
    scatter_uncertainty : `float`
        The uncertainty from the scatter beside the bump.
    wavelength_angstrom, intensity : `numpy.ndarray`
        The good samples, sorted.
    errors : `numpy.ndarray` or `None`
        Each sample's 1-sigma error, or `None` when there are none.
    center_angstrom : `float`
        The bump's center, in Angstroms.
    half_window_angstrom : `float`
        The core's half-width, in Angstroms.
    height : `float`
        The bump's height as a fraction of the continuum.
    resolution_element_angstrom : `float`
        The width of one independent measurement, in Angstroms.

    Returns
    -------
    uncertainty : `float`
        The larger of `scatter_uncertainty` and the uncertainty the samples'
        own errors give (`bump_error_uncertainty`). The scatter holds the
        ripple the errors do not, and the errors hold noise a smooth stretch
        of samples can hide.
    """
    if errors is None:
        return scatter_uncertainty
    from_errors = bump_error_uncertainty(
        wavelength_angstrom,
        intensity,
        errors,
        center_angstrom,
        half_window_angstrom,
        height,
        resolution_element_angstrom,
    )
    return scatter_uncertainty if from_errors is None else max(scatter_uncertainty, from_errors)


def _is_bump_at_search_edge(
    center_angstrom: float,
    shape: EmissionShape | None,
    rest_wavelength: float,
    center_search_tolerance: float,
    candidate_step: float,
) -> bool:
    """Say whether the search stopped before it reached a bump's peak.

    Parameters
    ----------
    center_angstrom : `float`
        The bump's best center, in Angstroms.
    shape : `EmissionShape` or `None`
        The bump's shape, or `None` when it could not be measured.
    rest_wavelength : `float`
        The line's rest wavelength, in Angstroms.
    center_search_tolerance : `float`
        How far from rest the center was searched, in Angstroms.
    candidate_step : `float`
        The spacing of the candidate centers (see `_candidate_step`).

    Returns
    -------
    is_at_edge : `bool`
        `True` when the center is the first or last candidate, or the highest
        sample lies at or past the search tolerance.
    """
    centers = _candidate_centers(rest_wavelength, center_search_tolerance, candidate_step)
    if center_angstrom <= centers[0] + 1e-6 or center_angstrom >= centers[-1] - 1e-6:
        return True
    return shape is not None and abs(shape.peak_angstrom - rest_wavelength) >= center_search_tolerance


def _follow_h_alpha_bump(
    best_bump: _DipMeasurement,
    rest_wavelength: float,
    half_window: float,
    center_search_tolerance: float,
    zero_point_uncertainty_angstrom: float | None,
    resolution_element_angstrom: float,
    wavelength_angstrom: np.ndarray,
    intensity: np.ndarray,
    errors: np.ndarray | None,
) -> tuple[_DipMeasurement, float] | None:
    """Follow a very strong H-alpha bump past the edge of the search.

    A shift borrowed from other stars is uncertain by more than the search
    reaches, so a real line's peak can lie just past the edge. Looking further
    for every line finds chance dips, so only a bump that is at the edge and
    far stronger than any chance bump or other star's dot measured
    (`MINIMUM_FOLLOWED_EMISSION_ERROR_SIGNIFICANCE`) is followed. H-alpha alone
    is followed because it is the strongest hydrogen line of a star with
    emission.

    Parameters
    ----------
    best_bump : `_DipMeasurement`
        The best bump of the ordinary search.
    rest_wavelength, half_window : `float`
        The line's wavelength and core half-width, in Angstroms.
    center_search_tolerance : `float`
        How far the ordinary search reaches, in Angstroms.
    zero_point_uncertainty_angstrom : `float` or `None`
        The uncertainty of the applied shift, or `None` when none was applied.
    resolution_element_angstrom : `float`
        The width of one independent measurement, in Angstroms.
    wavelength_angstrom, intensity : `numpy.ndarray`
        The good samples, sorted.
    errors : `numpy.ndarray` or `None`
        Each sample's 1-sigma error, or `None` when there are none.

    Returns
    -------
    followed : `tuple` [`_DipMeasurement`, `float`] or `None`
        The best bump of the wider search and how far that search reached:
        `ZERO_POINT_SEARCH_TOLERANCE_UNCERTAINTIES` times the shift's
        uncertainty, in Angstroms. `None` when the bump is not to be followed.
    """
    if errors is None or zero_point_uncertainty_angstrom is None:
        return None
    reach = resolve(ZERO_POINT_SEARCH_TOLERANCE_UNCERTAINTIES).value * zero_point_uncertainty_angstrom
    if not math.isfinite(reach) or reach <= center_search_tolerance:
        return None
    shape = measure_emission_shape(wavelength_angstrom, intensity, best_bump.center_angstrom, half_window)
    if not _is_bump_at_search_edge(
        best_bump.center_angstrom,
        shape,
        rest_wavelength,
        center_search_tolerance,
        _candidate_step(wavelength_angstrom),
    ):
        return None
    candidates = _candidate_dips(
        wavelength_angstrom, intensity, rest_wavelength, half_window, resolution_element_angstrom, reach
    )
    followed = min(
        (candidate for candidate in candidates if candidate.continuum_measurable),
        key=lambda candidate: candidate.significance,
        default=None,
    )
    if (
        followed is None
        or followed.depth >= 0.0
        or followed.depth_uncertainty > resolve(MAXIMUM_UNCERTAINTY_FOR_A_VERDICT).value
    ):
        # No bump, or a continuum too uncertain for any verdict.
        return None
    from_errors = bump_error_uncertainty(
        wavelength_angstrom,
        intensity,
        errors,
        followed.center_angstrom,
        half_window,
        -followed.depth,
        resolution_element_angstrom,
    )
    if (
        from_errors is None
        or -followed.depth < resolve(MINIMUM_FOLLOWED_EMISSION_ERROR_SIGNIFICANCE).value * from_errors
    ):
        return None
    return followed, reach


def _refuse_followed_bump_against_h_beta(
    followed_entry: dict[str, object],
    entries: list[dict[str, object]],
    resolution_element_angstrom: float,
) -> None:
    """Lower a followed H-alpha bump that disagrees with the star's H-beta dip.

    A wrong borrowed shift moves every line by the same amount. When H-beta is
    detected in absorption, it shows that amount, and a bump further from it
    than one resolution element is not H-alpha. A dip that is only possible is
    too weak to speak against a bump this strong: moving Sheliak's shift by 25
    A made such a dip of ripple.

    Parameters
    ----------
    followed_entry : `dict`
        The H-alpha entry found past the edge of the search, changed in place.
    entries : `list` [`dict`]
        All the feature entries of the spectrum.
    resolution_element_angstrom : `float`
        The width of one independent measurement, in Angstroms.
    """
    if followed_entry["verdict"] not in (VERDICT_DETECTED, VERDICT_POSSIBLE):
        return

    def shift(entry: dict[str, object]) -> float:
        """Give a line's measured minus rest wavelength.

        Returns
        -------
        shift : `float`
            The difference, in Angstroms.
        """
        return float(entry["measured_wavelength_angstrom"]) - float(entry["wavelength_angstrom"])  # type: ignore[arg-type]

    for entry in entries:
        if (
            "H-beta" in str(entry["feature"])
            and entry.get("kind") == KIND_ABSORPTION
            and entry["verdict"] == VERDICT_DETECTED
            and abs(shift(entry) - shift(followed_entry)) > resolution_element_angstrom
        ):
            followed_entry["verdict"] = VERDICT_INCONCLUSIVE
            followed_entry["flags"].append(FLAG_EMISSION_SHIFT_DISAGREES)  # type: ignore[attr-defined]


def _check_emission_bump(
    verdict: str,
    flags: list[str],
    observed: _DipMeasurement,
    magnitude: float,
    rest_wavelength: float,
    half_window: float,
    center_search_tolerance: float,
    resolution_element_angstrom: float,
    wavelength_angstrom: np.ndarray,
    intensity: np.ndarray,
    errors: np.ndarray | None,
    trail_widths: np.ndarray | None,
    detection_limits: DetectionLimits | None,
) -> str:
    """Hold a detected or possible emission bump to the tests of a real line.

    Parameters
    ----------
    verdict : `str`
        `VERDICT_DETECTED` or `VERDICT_POSSIBLE`.
    flags : `list` [`str`]
        The entry's flags; the reasons found here are added in place.
    observed : `_DipMeasurement`
        The best bump (its ``depth`` is negative).
    magnitude : `float`
        The bump's height as a fraction of the continuum.
    rest_wavelength, half_window : `float`
        The feature's wavelength and core half-width, in Angstroms.
    center_search_tolerance : `float`
        How far from the rest wavelength the center was searched, in Angstroms.
    resolution_element_angstrom : `float`
        The width of one independent measurement, in Angstroms.
    wavelength_angstrom, intensity : `numpy.ndarray`
        The good samples, sorted.
    errors : `numpy.ndarray` or `None`
        Each sample's 1-sigma error, or `None` when there are none.
    trail_widths : `numpy.ndarray` or `None`
        The trail's width at each sample, or `None`.
    detection_limits : `DetectionLimits` or `None`
        The setup's limits, or `None` for the fixed defaults.

    Returns
    -------
    verdict : `str`
        The verdict after the tests. A bump that is not significant on the
        samples' own errors drops one step (detected to possible, possible to
        inconclusive). A bump at the edge of the search or narrower than a
        blurred line becomes `VERDICT_INCONCLUSIVE`.
    """
    if errors is not None:
        from_errors = bump_error_uncertainty(
            wavelength_angstrom,
            intensity,
            errors,
            observed.center_angstrom,
            half_window,
            magnitude,
            resolution_element_angstrom,
        )
        if from_errors is not None:
            significance = magnitude / max(from_errors, observed.depth_uncertainty)
            detected_limit = (
                resolve(DETECTED_SIGNIFICANCE).value
                if detection_limits is None
                else detection_limits.detected_significance
            )
            possible_limit = (
                resolve(POSSIBLE_SIGNIFICANCE).value
                if detection_limits is None
                else detection_limits.possible_significance
            )
            if verdict == VERDICT_DETECTED and significance < detected_limit:
                verdict = VERDICT_POSSIBLE if significance >= possible_limit else VERDICT_INCONCLUSIVE
                flags.append(FLAG_EMISSION_NOT_SIGNIFICANT_BY_ERRORS)
            elif verdict == VERDICT_POSSIBLE and significance < possible_limit:
                verdict = VERDICT_INCONCLUSIVE
                flags.append(FLAG_EMISSION_NOT_SIGNIFICANT_BY_ERRORS)

    shape: EmissionShape | None = None
    if verdict in (VERDICT_DETECTED, VERDICT_POSSIBLE):
        shape = measure_emission_shape(wavelength_angstrom, intensity, observed.center_angstrom, half_window)
        if _is_bump_at_search_edge(
            observed.center_angstrom,
            shape,
            rest_wavelength,
            center_search_tolerance,
            _candidate_step(wavelength_angstrom),
        ):
            flags.append(FLAG_EMISSION_AT_SEARCH_EDGE)
            verdict = VERDICT_INCONCLUSIVE
        elif (
            shape is not None
            and shape.width_angstrom
            < resolve(MINIMUM_EMISSION_WIDTH_RESOLUTION_ELEMENTS).value * resolution_element_angstrom
        ):
            flags.append(FLAG_EMISSION_TOO_NARROW)
            verdict = VERDICT_INCONCLUSIVE

    if verdict in (VERDICT_DETECTED, VERDICT_POSSIBLE) and trail_widths is not None:
        # The peak is where the extra light is, so the trail is read there.
        jump_center = observed.center_angstrom if shape is None else shape.peak_angstrom
        jump = trail_width_jump(wavelength_angstrom, trail_widths, jump_center, half_window)
        if jump is not None and jump >= resolve(MAXIMUM_TRAIL_WIDTH_JUMP).value:
            flags.append(FLAG_TRAIL_WIDTH_JUMP)
    return verdict


def _is_within_resolution_of_absorption_line(
    rest_wavelength: float, resolution_element_angstrom: float
) -> bool:
    """Say whether a named absorption line is too close to separate.

    Parameters
    ----------
    rest_wavelength : `float`
        The emission line's wavelength, in Angstroms.
    resolution_element_angstrom : `float`
        The width of one independent measurement, in Angstroms.

    Returns
    -------
    is_close : `bool`
        `True` when a line of `NAMED_FEATURES` that is not the same line
        (more than the emission-line detector's same-line tolerance away) lies
        within one resolution element. This is the distance rule
        `mark_lines_within_resolution` uses to mark a line as blended.
    """
    return any(
        _SAME_EMISSION_LINE_TOLERANCE_ANGSTROM
        < abs(float(feature["wavelength_angstrom"]) - rest_wavelength)  # type: ignore[arg-type]
        <= resolution_element_angstrom
        for feature in NAMED_FEATURES
        if not feature.get("is_band", False)
    )


def _own_wavelength_shift_angstrom(entries: list[dict[str, object]], center_search_tolerance: float) -> float:
    """Read the spectrum's own leftover wavelength error.

    The wavelengths already carry the zero-point shift, but a shift that came
    from other stars is good to only about its uncertainty, so every line may
    still sit a few Angstroms from rest. The hydrogen lines tested earlier in
    the same call show it: a detected or possible H-alpha, or failing that
    H-beta, at ``measured - rest``.

    Parameters
    ----------
    entries : `list` [`dict`]
        The feature entries made so far (the named features come first).
    center_search_tolerance : `float`
        How far a line's center may lie from rest, in Angstroms. A larger
        offset is not read as a shift of the scale.

    Returns
    -------
    shift : `float`
        The line's measured minus rest wavelength, in Angstroms, from the
        first of H-alpha and H-beta that is detected or possible. Zero when
        neither is, or when the offset is larger than the search tolerance.
    """
    for balmer_line in ("H-alpha", "H-beta"):
        for entry in entries:
            if balmer_line in str(entry["feature"]) and entry["verdict"] in (
                VERDICT_DETECTED,
                VERDICT_POSSIBLE,
            ):
                shift = float(entry["measured_wavelength_angstrom"]) - float(entry["wavelength_angstrom"])  # type: ignore[arg-type]
                return shift if abs(shift) <= center_search_tolerance else 0.0
    return 0.0


def _helium_emission_refusals(
    rest_wavelength: float,
    entries: list[dict[str, object]],
    wavelength_angstrom: np.ndarray,
    intensity: np.ndarray,
    errors: np.ndarray | None,
    center_angstrom: float,
    peak_angstrom: float,
    half_window: float,
    magnitude: float,
    resolution_element_angstrom: float,
    center_search_tolerance: float,
) -> list[str]:
    """Say why a helium bump on a point-source star is not the helium line.

    The helium lines sit within one resolution element of a sodium D or other
    absorption line (He I 5876 and sodium D are 17 Angstroms apart), so the
    rest wavelengths alone cannot say which one the bump is. Four tests read
    the spectrum itself, with no catalog value.

    Parameters
    ----------
    rest_wavelength : `float`
        The line's rest wavelength, in Angstroms.
    entries : `list` [`dict`]
        The entries already made; the absorption lines and the hydrogen lines
        come first.
    wavelength_angstrom, intensity : `numpy.ndarray`
        The good samples, sorted.
    errors : `numpy.ndarray` or `None`
        Each sample's 1-sigma error, or `None` when there are none.
    center_angstrom : `float`
        The bump's measured center, in Angstroms.
    peak_angstrom : `float`
        Where the bump's highest sample is, in Angstroms.
    half_window : `float`
        The line's core half-width, in Angstroms.
    magnitude : `float`
        The bump's height as a fraction of the continuum.
    resolution_element_angstrom : `float`
        The width of one independent measurement, in Angstroms.
    center_search_tolerance : `float`
        How far from rest the center was searched, in Angstroms.

    Returns
    -------
    flags : `list` [`str`]
        Empty when the bump passes. `FLAG_EMISSION_BELOW_HELIUM_GATE` when it
        is below `MINIMUM_HELIUM_EMISSION_ERROR_SIGNIFICANCE` on the samples'
        own errors (or has no errors to judge it by).
        `FLAG_EMISSION_ON_ABSORPTION_SHOULDER` when its peak is nearer
        another named absorption line than this line, once both are moved by
        the spectrum's own wavelength shift (`_own_wavelength_shift_angstrom`),
        or when an absorption line within one resolution element of this line
        is itself detected or possible in the spectrum.
    """
    flags: list[str] = []
    from_errors = (
        None
        if errors is None
        else bump_error_uncertainty(
            wavelength_angstrom,
            intensity,
            errors,
            center_angstrom,
            half_window,
            magnitude,
            resolution_element_angstrom,
        )
    )
    if (
        from_errors is None
        or from_errors <= 0
        or magnitude / from_errors < resolve(MINIMUM_HELIUM_EMISSION_ERROR_SIGNIFICANCE).value
    ):
        flags.append(FLAG_EMISSION_BELOW_HELIUM_GATE)
    shift = _own_wavelength_shift_angstrom(entries, center_search_tolerance)
    rivals = [
        float(feature["wavelength_angstrom"])  # type: ignore[arg-type]
        for feature in NAMED_FEATURES
        if not feature.get("is_band", False)
        and abs(float(feature["wavelength_angstrom"]) - rest_wavelength)  # type: ignore[arg-type]
        > _SAME_EMISSION_LINE_TOLERANCE_ANGSTROM
    ]
    nearest_rival = min((abs(peak_angstrom - (rival + shift)) for rival in rivals), default=math.inf)
    absorption_nearby_is_seen = any(
        entry["verdict"] in (VERDICT_DETECTED, VERDICT_POSSIBLE)
        and entry.get("kind") != KIND_EMISSION
        and _SAME_EMISSION_LINE_TOLERANCE_ANGSTROM
        < abs(float(entry["wavelength_angstrom"]) - rest_wavelength)  # type: ignore[arg-type]
        <= resolution_element_angstrom
        for entry in entries
    )
    if nearest_rival <= abs(peak_angstrom - (rest_wavelength + shift)) or absorption_nearby_is_seen:
        flags.append(FLAG_EMISSION_ON_ABSORPTION_SHOULDER)
    return flags


def detect_named_features(
    wavelength_angstrom: np.ndarray,
    intensity: np.ndarray,
    resolution_element_angstrom: float | None = None,
    resolution_profile: ResolutionProfile | None = None,
    errors: np.ndarray | None = None,
    zero_point_uncertainty_angstrom: float | None = None,
    detection_limits: DetectionLimits | None = None,
    trail_width_px: np.ndarray | None = None,
    include_nebula_lines: bool = True,
    helium_lines: Sequence[str] = (),
    sample_correlation: Sequence[float] = (),
) -> list[dict[str, object]]:
    """Test a spectrum for each named line, as absorption or as emission.

    Every line of `EMISSION_ONLY_FEATURES` (the emission lines of the
    emission-line detector other than the two Balmer lines) is tested for a
    bump only, the same way a Balmer bump is, unless `include_nebula_lines`
    is `False` (a point source: only hydrogen is tested for emission, and
    the other lines get no entry at all, as a feature that was not tested has
    no verdict). Its entry has kind emission
    whatever the verdict, and a bump lower than `MINIMUM_EMISSION_HEIGHT` is
    `VERDICT_NOT_DETECTED`. One whose search window reaches the air's own
    absorption (`TELLURIC_WINDOWS_ANGSTROM`) is `VERDICT_NOT_MEASURABLE` with
    `FLAG_IN_AIR_BAND`.

    For every feature in `NAMED_FEATURES` the spectrum is searched near
    the rest wavelength for the most significant dip and the most
    significant bump. Each is compared with control measurements from
    featureless parts of the same spectrum to get a p-value, the direction
    that stands out more is reported, and the verdict is set from its p-value
    doubled (two directions were tried). Nothing about the star's catalog
    entry or its type is used.

    Parameters
    ----------
    wavelength_angstrom : `np.ndarray`
        The observed spectrum's wavelength grid, in Angstroms.
    intensity : `np.ndarray`
        The observed spectrum's brightness at each wavelength.
    resolution_element_angstrom : `float`, optional
        The width of one independent measurement, in Angstroms: how much
        the instrument blurs this spectrum. Defaults to
        `FALLBACK_RESOLUTION_ELEMENT_ANGSTROM`; pass the spectrum's own
        measured value when there is one (see `spectral_resolution`).
    resolution_profile : `ResolutionProfile`, optional
        How the blur changes along the spectrum, used to blur the
        references that give the deepest line a real star can show (see
        `deepest_template_depths`). The observed dips are still measured at
        the single width above.
    errors : `np.ndarray`, optional
        The 1-sigma error of each brightness, in the same units and order as
        `intensity` (see `intensity_variance`). When given, each covered
        feature also gets an equivalent width and its error (see
        `equivalent_width`). Without it those entries are `None`. The verdicts
        and p-values of a dip or band never use it. An emission bump's
        significance does: its uncertainty is the larger of the scatter-based
        one and the one the samples' own errors give
        (`bump_error_uncertainty`), and a bump whose significance on that
        uncertainty is below the detection limit it would need is lowered a
        step (`FLAG_EMISSION_NOT_SIGNIFICANT_BY_ERRORS`).
    zero_point_uncertainty_angstrom : `float`, optional
        The uncertainty of the zero-point shift applied to this spectrum's
        wavelengths, in Angstroms. When given, the center search narrows
        (see `center_search_tolerance_angstrom`); `None` keeps today's wider
        search.
    detection_limits : `DetectionLimits`, optional
        The "detected" and "possible" significances measured for this
        spectrum's equipment setup. Without them the fixed defaults
        (`DETECTED_SIGNIFICANCE`, `POSSIBLE_SIGNIFICANCE`) are used. The
        inconclusive minimum is always the fixed
        `MINIMUM_INCONCLUSIVE_SIGNIFICANCE`.
    trail_width_px : `np.ndarray`, optional
        The width of the spectrum's trail at each sample, in pixels, lined up
        one to one with `wavelength_angstrom`. A detected or possible
        emission bump with a trail much wider or narrower than beside it is
        flagged `FLAG_TRAIL_WIDTH_JUMP` (see `trail_width_jump`): the light
        is probably another object's. The verdict is not changed.
    helium_lines : `Sequence` [`str`], optional
        Names of the helium lines (keys of `HOT_STAR_EMISSION_LINE_TYPES`) to
        test as a bump on a point source, which `include_nebula_lines=False`
        otherwise leaves out. Such a line is called emission only when its
        bump passes the measured test (`_helium_emission_refusals`); the
        caller decides whether the star's own type allows it.
    include_nebula_lines : `bool`, optional
        `True` (the default) also tests the nebula lines of
        `EMISSION_ONLY_FEATURES` ([O III], [S II], He I, He II, [O I],
        [Ar III]). Pass `False` for a point source: those lines are not
        tested on a star. On 2026-12-20 about 0.4% of ~5,800 such tests on
        stars reached p <= 0.01 by chance, and the ones found were chance
        ripple, sodium D shoulders or a neighbor's light; only hydrogen
        emission was real. Hydrogen stays tested either way. The caller
        passes `True` for a target the pipeline measured as extended, where
        those lines are what separates glowing gas from a star.
    sample_correlation : `Sequence` [`float`], optional
        The correlation of the noise of samples 1, 2, ... apart (see
        `PixelNoiseModel.sample_correlation`). It goes into the error of the
        equivalent widths. Left out, the samples count as independent there.

    Returns
    -------
    features : `list` [`dict`]
        One entry per named feature, most convincing first. Every entry
        has ``"feature"`` (name), ``"wavelength_angstrom"`` (its rest
        wavelength) and ``"verdict"`` (`VERDICT_DETECTED`,
        `VERDICT_POSSIBLE`, `VERDICT_INCONCLUSIVE`, `VERDICT_NOT_DETECTED`,
        `VERDICT_NOT_MEASURABLE` or `VERDICT_NOT_COVERED`).
        A feature the spectrum reaches while too few control positions fit
        (`MINIMUM_CONTROL_POSITIONS`), or whose level beside the line is not
        above zero by a measurable amount, is `VERDICT_NOT_MEASURABLE` with a
        ``"flags"`` list saying which (`FLAG_TOO_FEW_CONTROLS`,
        `FLAG_CONTINUUM_NOT_MEASURABLE`), and has nothing else. A covered
        feature also has:

        ``"kind"``: `KIND_ABSORPTION` for a dip, `KIND_EMISSION` for a bump,
        `KIND_BAND` for a molecular band.
        ``"measured_wavelength_angstrom"``: where it is.
        ``"depth"``: how far below the continuum a dip is, or above it a bump
        is, as a fraction of the continuum. A depth outside 0 to 1, or at 1,
        is flagged and the verdict is `VERDICT_NOT_MEASURABLE`.
        ``"depth_uncertainty"``: the 1-sigma error of the depth.
        ``"significance"``: the depth divided by its uncertainty, in sigma.
        ``"p_value"``: the chance that noise like this spectrum's gives a
        dip or bump at least this significant, in either direction.
        ``"p_value_method"``: ``"ripple_noise_controls"`` for a dip or band
        (see `ripple_significance`: the depth is judged against the ripple
        and noise of the nearest line-free positions, and the p-value is the
        false-alarm rate that significance matches), ``"control_windows"``
        for an emission bump (the p-value is calibrated on the spectrum's own
        control positions). ``"ripple_noise_significance"`` and ``"ripple"``
        give the significance and the ripple (`None` for a bump).
        ``"blended_with"``: the name of a nearby feature that measured the
        same dip, or the molecular band a line's dip belongs to, or `None`.
        ``"flags"``: a list of why the depth is not to be trusted
        (`FLAG_NOISE_LIMITED`, `FLAG_DEPTH_OUTSIDE_RANGE`,
        `FLAG_DEPTH_ON_BOUND`, `FLAG_DEEPER_THAN_ANY_TEMPLATE`,
        `FLAG_DIP_INSIDE_BAND`, `FLAG_DIP_NOT_LINE_SHAPED`); empty when
        nothing is wrong.
        ``"equivalent_width_angstrom"`` (positive for a dip, negative for a
        bump) and ``"equivalent_width_error_angstrom"``: `None` when no
        `errors` were given or the equivalent width could not be measured. It
        is measured at ``"measured_wavelength_angstrom"``.

        Three more flags belong to an emission bump that would have been
        detected or possible. `FLAG_EMISSION_AT_SEARCH_EDGE` (its center is an
        end of the center search, or its peak lies outside it) and
        `FLAG_EMISSION_TOO_NARROW` (narrower than
        `MINIMUM_EMISSION_WIDTH_RESOLUTION_ELEMENTS` resolution elements) make
        it `VERDICT_INCONCLUSIVE`. `FLAG_TRAIL_WIDTH_JUMP` only warns.
        A very strong H-alpha bump at the edge is first followed to its peak
        (`_follow_h_alpha_bump`), and is `VERDICT_INCONCLUSIVE` with
        `FLAG_EMISSION_SHIFT_DISAGREES` when a detected H-beta dip shows
        another shift.
        A bump of a line other than hydrogen within one resolution element of
        a named absorption line is `VERDICT_INCONCLUSIVE` with
        `FLAG_EMISSION_ON_ABSORPTION_SHOULDER`.

        A feature whose search window has more than
        `1 - MINIMUM_FEATURE_WINDOW_COVERAGE` of its samples blanked is
        `VERDICT_NOT_MEASURABLE` with `FLAG_SAMPLES_BLANKED`, whatever else
        the remaining samples show.

        A dip with a depth uncertainty above
        `MAXIMUM_UNCERTAINTY_FOR_A_VERDICT` is flagged `FLAG_NOISE_LIMITED`,
        and one that would have been detected or possible is
        `VERDICT_NOT_MEASURABLE` instead.
    """
    maximum_uncertainty_for_a_verdict = resolve(MAXIMUM_UNCERTAINTY_FOR_A_VERDICT).value
    if resolution_element_angstrom is None:
        resolution_element_angstrom = resolve(FALLBACK_RESOLUTION_ELEMENT_ANGSTROM).value
    wavelength_angstrom = np.asarray(wavelength_angstrom, dtype=float)
    intensity = np.asarray(intensity, dtype=float)
    sample_errors = None if errors is None else np.asarray(errors, dtype=float)
    sample_trail_widths = None if trail_width_px is None else np.asarray(trail_width_px, dtype=float)
    if sample_trail_widths is not None and sample_trail_widths.shape != wavelength_angstrom.shape:
        sample_trail_widths = None
    valid = np.isfinite(wavelength_angstrom) & np.isfinite(intensity)
    # Samples that are blanked (a real wavelength with no brightness) are
    # remembered, so a feature they empty is listed as not measurable and not
    # mistaken for one the spectrum never reached.
    # Only blanks between the first and last good sample count: a blank end
    # (below the instrument's response range, say) is a spectrum that does not
    # reach the feature, which stays `not_covered`.
    blanked_wavelength_angstrom = np.sort(wavelength_angstrom[np.isfinite(wavelength_angstrom) & ~valid])
    if valid.any():
        blanked_wavelength_angstrom = blanked_wavelength_angstrom[
            (blanked_wavelength_angstrom > wavelength_angstrom[valid].min())
            & (blanked_wavelength_angstrom < wavelength_angstrom[valid].max())
        ]
    wavelength_angstrom = wavelength_angstrom[valid]
    intensity = intensity[valid]
    if sample_errors is not None:
        sample_errors = sample_errors[valid]
    if sample_trail_widths is not None:
        sample_trail_widths = sample_trail_widths[valid]
    if wavelength_angstrom.size < resolve(_MINIMUM_SPECTRUM_POINTS).value:
        return []

    order = np.argsort(wavelength_angstrom)
    wavelength_angstrom = wavelength_angstrom[order]
    intensity = intensity[order]
    if sample_errors is not None:
        sample_errors = sample_errors[order]
    if sample_trail_widths is not None:
        sample_trail_widths = sample_trail_widths[order]
    center_search_tolerance = center_search_tolerance_angstrom(
        wavelength_angstrom, zero_point_uncertainty_angstrom
    )

    entries: list[dict[str, object]] = []
    followed_entry: dict[str, object] | None = None
    control_significances_by_window: dict[float, tuple[list[float], list[float]]] = {}
    control_dips_by_window: dict[float, ControlDips] = {}
    detected_goal = resolve(DETECTED_FALSE_ALARM_RATE).value
    possible_goal = resolve(POSSIBLE_FALSE_ALARM_RATE).value
    deepest_by_feature: dict[str, float] | None = None
    emission_only_features = tuple(
        feature
        for feature in EMISSION_ONLY_FEATURES
        if include_nebula_lines or feature["name"] in helium_lines
    )
    for feature in (*NAMED_FEATURES, *emission_only_features):
        name = str(feature["name"])
        rest_wavelength = float(feature["wavelength_angstrom"])
        half_window = float(feature["window_angstrom"])
        is_band = bool(feature.get("is_band", False))
        is_bump_only = bool(feature.get("emission_only", False))
        emission_tested = is_bump_only or any(key in name for key in EMISSION_TESTED_FEATURES)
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
            center_search_tolerance,
        )
        if is_bump_only and any(
            rest_wavelength - center_search_tolerance - half_window < end
            and rest_wavelength + center_search_tolerance + half_window > start
            for start, end in TELLURIC_WINDOWS_ANGSTROM
        ):
            # The search window reaches the air's own absorption, which makes
            # bumps and dips of its own. Not measured, and said so.
            entry.update({"verdict": VERDICT_NOT_MEASURABLE, "flags": [FLAG_IN_AIR_BAND]})
            entries.append(entry)
            continue
        if (
            _blanked_share(
                wavelength_angstrom,
                blanked_wavelength_angstrom,
                rest_wavelength,
                half_window + center_search_tolerance,
            )
            > 1.0 - resolve(MINIMUM_FEATURE_WINDOW_COVERAGE).value
        ):
            # Most of the window was left out (another star's light was in
            # the box). What is left is a few samples, and a bump or dip found
            # in them says nothing about the star.
            entry.update({"verdict": VERDICT_NOT_MEASURABLE, "flags": [FLAG_SAMPLES_BLANKED]})
            entries.append(entry)
            continue
        if is_band:
            # A band head has its absorption on the red side only, so the
            # dip is sought from the head redward.
            observed_candidates = [
                candidate for candidate in observed_candidates if candidate.center_angstrom >= rest_wavelength
            ]
        if not observed_candidates:
            if _has_blanked_samples(
                blanked_wavelength_angstrom, rest_wavelength, half_window + center_search_tolerance
            ):
                entry.update({"verdict": VERDICT_NOT_MEASURABLE, "flags": [FLAG_SAMPLES_BLANKED]})
            entries.append(entry)
            continue
        measurable_candidates = [
            candidate for candidate in observed_candidates if candidate.continuum_measurable
        ]
        if not measurable_candidates:
            # The spectrum reaches the feature, but its level there is not
            # above zero by a measurable amount, so no depth can be given.
            # That is "cannot tell", not a verdict of absent.
            entry.update({"verdict": VERDICT_NOT_MEASURABLE, "flags": [FLAG_CONTINUUM_NOT_MEASURABLE]})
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
                wavelength_angstrom,
                intensity,
                half_window,
                resolution_element_angstrom,
                center_search_tolerance,
            )
        control_dip_significances, control_bump_significances = control_significances_by_window[half_window]

        if len(control_dip_significances) < resolve(MINIMUM_CONTROL_POSITIONS).value:
            # Too few controls to measure the noise. The depth's own
            # uncertainty assumes independent noise, so it is not used
            # instead: the feature gets no verdict.
            entry.update({"verdict": VERDICT_NOT_MEASURABLE, "flags": [FLAG_TOO_FEW_CONTROLS]})
            entries.append(entry)
            continue
        p_dip = _one_sided_p_value(best_dip.significance, control_dip_significances)
        # A very strong H-alpha bump at the edge of the search is followed to
        # its peak. Its p-value then comes from controls searched just as far,
        # so the wider search pays its price. The dip keeps its own search.
        bump_search_tolerance = center_search_tolerance
        if "H-alpha" in name and not is_bump_only:
            followed = _follow_h_alpha_bump(
                best_bump,
                rest_wavelength,
                half_window,
                center_search_tolerance,
                zero_point_uncertainty_angstrom,
                resolution_element_angstrom,
                wavelength_angstrom,
                intensity,
                sample_errors,
            )
            if followed is not None:
                followed_controls = _control_significances(
                    wavelength_angstrom, intensity, half_window, resolution_element_angstrom, followed[1]
                )[1]
                if len(followed_controls) >= resolve(MINIMUM_CONTROL_POSITIONS).value:
                    best_bump, bump_search_tolerance = followed
                    control_bump_significances = followed_controls
                    followed_entry = entry
        if emission_tested:
            p_bump = _one_sided_p_value(-best_bump.significance, control_bump_significances)
        else:
            p_bump = 1.0
        # The feature is reported as a bump only when the bump stands out more
        # than the dip and is itself worth reporting; otherwise it is reported
        # as the dip, the direction these lines are expected to point. Two
        # directions were tried, so the p-value pays for both: it is doubled
        # (at most 1), which keeps the chance of calling pure noise a finding
        # from doubling with it. A bump lower than `MINIMUM_EMISSION_HEIGHT`
        # is the spectrum's own ripple, however significant.
        bump_magnitude = -best_bump.depth
        bump_p_value = min(1.0, 2.0 * p_bump)
        is_emission = is_bump_only or (
            p_bump < p_dip
            and bump_magnitude >= resolve(MINIMUM_EMISSION_HEIGHT).value
            and _verdict_for(bump_magnitude, bump_p_value) != VERDICT_NOT_DETECTED
        )
        kind = KIND_EMISSION if is_emission else (KIND_BAND if is_band else KIND_ABSORPTION)
        observed = best_bump if is_emission else best_dip
        magnitude = bump_magnitude if is_emission else observed.depth
        p_one_sided = p_bump if is_emission else p_dip
        p_value = min(1.0, 2.0 * p_one_sided)

        p_value_method = P_VALUE_METHOD
        ripple_noise: tuple[float, float] | None = None
        line_shaped = True
        if not is_emission:
            # An absorption dip or a band is judged against the ripple and
            # noise of its own spectrum at the line's scale, not against the
            # curve of control significances above (which divides every depth
            # by the noise alone and so lets the ripple set the limit).
            if half_window not in control_dips_by_window:
                control_dips_by_window[half_window] = control_dips(
                    wavelength_angstrom,
                    intensity,
                    half_window,
                    resolution_element_angstrom,
                    center_search_tolerance,
                )
            ripple_noise = ripple_noise_significance(
                observed.depth,
                observed.depth_uncertainty,
                observed.center_angstrom,
                control_dips_by_window[half_window],
                resolve(MINIMUM_CONTROL_POSITIONS).value,
            )
            if ripple_noise is None:
                entry.update({"verdict": VERDICT_NOT_MEASURABLE, "flags": [FLAG_TOO_FEW_CONTROLS]})
                entries.append(entry)
                continue
            p_value = false_alarm_rate(ripple_noise[0], detected_goal, possible_goal, detection_limits)
            p_value_method = RIPPLE_NOISE_P_VALUE_METHOD
            if not is_band:
                wide_ratio = _wide_to_narrow_ratio(
                    wavelength_angstrom,
                    intensity,
                    np.array([observed.center_angstrom]),
                    np.array([observed.depth]),
                    half_window,
                    resolution_element_angstrom,
                    _dip_settings(),
                )[0]
                line_shaped = is_line_shaped(float(wide_ratio))

        verdict = (
            _verdict_for(magnitude, p_value)
            if is_emission
            else _verdict_for(magnitude, p_value, detected_goal, possible_goal)
        )
        if is_bump_only and magnitude < resolve(MINIMUM_EMISSION_HEIGHT).value:
            # A bump lower than the spectrum's own ripple is not emission, the
            # same floor a Balmer bump has to clear.
            verdict = VERDICT_NOT_DETECTED
        if (
            ripple_noise is not None
            and verdict == VERDICT_INCONCLUSIVE
            and ripple_noise[0] < resolve(MINIMUM_INCONCLUSIVE_SIGNIFICANCE).value
        ):
            verdict = VERDICT_NOT_DETECTED
        flags = _depth_bound_flags(magnitude, verdict, kind)
        if flags:
            # An absorption depth outside 0 to 1 is not a fraction of the
            # continuum, so no line can be called from it.
            verdict = VERDICT_NOT_MEASURABLE
        if not line_shaped and verdict in (VERDICT_DETECTED, VERDICT_POSSIBLE):
            # Too narrow or too broad to be a blurred line: worth a second
            # look, not a finding.
            flags.append(FLAG_DIP_NOT_LINE_SHAPED)
            verdict = VERDICT_INCONCLUSIVE
        # The depth uncertainty is the continuum's error as a share of the
        # continuum, so 1 / uncertainty is how many errors the continuum is
        # above zero. A fraction of a continuum lost in noise means nothing.
        if (
            verdict != VERDICT_NOT_DETECTED
            and 1.0 / observed.depth_uncertainty < resolve(MINIMUM_CONTINUUM_SIGNIFICANCE).value
        ):
            flags.append(FLAG_CONTINUUM_NOT_SIGNIFICANT)
            verdict = VERDICT_NOT_MEASURABLE

        width = (
            _feature_equivalent_width(
                wavelength_angstrom,
                intensity,
                sample_errors,
                observed.center_angstrom,
                half_window,
                resolution_element_angstrom,
                resolution_profile,
                sample_correlation,
            )
            if sample_errors is not None
            else None
        )

        if observed.depth_uncertainty > maximum_uncertainty_for_a_verdict:
            flags.append(FLAG_NOISE_LIMITED)
            if verdict in (VERDICT_DETECTED, VERDICT_POSSIBLE):
                verdict = VERDICT_NOT_MEASURABLE

        # A dip cannot be deeper than the deepest line any reference star
        # shows at this resolution (allowing its own 1-sigma error). Emission
        # is not compared: the references hold absorption only.
        if kind != KIND_EMISSION and verdict != VERDICT_NOT_DETECTED:
            if deepest_by_feature is None:
                deepest_by_feature = deepest_template_depths(
                    resolution_element_angstrom, resolution_profile, center_search_tolerance
                )
            deepest = deepest_by_feature.get(name)
            if deepest is not None and magnitude - observed.depth_uncertainty > deepest:
                flags.append(FLAG_DEEPER_THAN_ANY_TEMPLATE)

        # Last of all, so a verdict that noise or the continuum already made
        # `not_measurable` stays that.
        reported_uncertainty = observed.depth_uncertainty
        if is_emission and verdict in (VERDICT_DETECTED, VERDICT_POSSIBLE):
            verdict = _check_emission_bump(
                verdict,
                flags,
                observed,
                magnitude,
                rest_wavelength,
                half_window,
                bump_search_tolerance,
                resolution_element_angstrom,
                wavelength_angstrom,
                intensity,
                sample_errors,
                sample_trail_widths,
                detection_limits,
            )
            if is_bump_only and verdict in (VERDICT_DETECTED, VERDICT_POSSIBLE):
                if name in helium_lines and not include_nebula_lines:
                    # A helium line on a point source is read on the samples
                    # themselves, not from where its rest wavelength lies.
                    bump_shape = measure_emission_shape(
                        wavelength_angstrom, intensity, observed.center_angstrom, half_window
                    )
                    refusals = _helium_emission_refusals(
                        rest_wavelength,
                        entries,
                        wavelength_angstrom,
                        intensity,
                        sample_errors,
                        observed.center_angstrom,
                        observed.center_angstrom if bump_shape is None else bump_shape.peak_angstrom,
                        half_window,
                        magnitude,
                        resolution_element_angstrom,
                        center_search_tolerance,
                    )
                    refused = bool(refusals)
                    flags.extend(refusals)
                else:
                    refused = _is_within_resolution_of_absorption_line(
                        rest_wavelength, resolution_element_angstrom
                    )
                    if refused:
                        flags.append(FLAG_EMISSION_ON_ABSORPTION_SHOULDER)
                if refused:
                    verdict = VERDICT_INCONCLUSIVE
            reported_uncertainty = _bump_reported_uncertainty(
                observed.depth_uncertainty,
                wavelength_angstrom,
                intensity,
                sample_errors,
                observed.center_angstrom,
                half_window,
                magnitude,
                resolution_element_angstrom,
            )

        entry.update({
            "verdict": verdict,
            "kind": kind,
            "measured_wavelength_angstrom": observed.center_angstrom,
            "depth": magnitude,
            "depth_uncertainty": reported_uncertainty,
            "significance": magnitude / reported_uncertainty,
            "p_value": p_value,
            "p_value_method": p_value_method,
            "ripple_noise_significance": None if ripple_noise is None else ripple_noise[0],
            "ripple": None if ripple_noise is None else ripple_noise[1],
            "blended_with": None,
            "flags": flags,
            "equivalent_width_angstrom": None if width is None else width.equivalent_width_angstrom,
            "equivalent_width_error_angstrom": (
                None if width is None else width.equivalent_width_error_angstrom
            ),
        })
        entries.append(entry)

    if followed_entry is not None and followed_entry.get("kind") == KIND_EMISSION:
        _refuse_followed_bump_against_h_beta(followed_entry, entries, resolution_element_angstrom)
    _require_corroborated_bands(entries)
    _label_features_sharing_a_dip(entries, resolution_element_angstrom)
    _attribute_dips_to_bands(entries, resolution_element_angstrom)

    verdict_rank = {
        VERDICT_DETECTED: 0,
        VERDICT_POSSIBLE: 1,
        VERDICT_INCONCLUSIVE: 2,
        VERDICT_NOT_MEASURABLE: 2,
        VERDICT_NOT_DETECTED: 3,
        VERDICT_NOT_COVERED: 4,
    }
    entries.sort(key=lambda entry: (verdict_rank[str(entry["verdict"])], float(entry.get("p_value", 1.0))))
    return entries
