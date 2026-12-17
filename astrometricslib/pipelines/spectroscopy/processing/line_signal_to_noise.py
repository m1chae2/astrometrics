"""Purpose: Measure a spectrum's signal-to-noise around its classifying lines.

Description: A spectral subtype rests on a few lines and bands, so a
signal-to-noise over the whole spectrum says little about how well those
lines are measured. `line_window_signal_to_noise` reads the signal-to-noise
per resolution element in a short stretch around each of six lines and bands
and returns the median. The pipeline stores it as ``snr_at_classifying_lines``
in quality checkpoint 1. It is a reported number with no limit; it decides
nothing.

The lines and bands, with the core of each (the wavelengths that must be
clear of Earth's atmospheric absorption bands for the line to count):

* H-beta at 4861 A and H-alpha at 6563 A, core half-width 25 A or more.
* The Mg b triplet at 5175 A and the Na D doublet at 5893 A, core half-width
  20 A or more.
* The titanium oxide bands at 6150-6250 A and 7050-7150 A.

A line core is widened to `CORE_RESOLUTION_FRACTION` of the resolution
element on each side when that is more than the listed half-width; a band
core keeps its width.

These lines were once also used to estimate the type from line strengths
alone. That estimate lost the comparison with the template fit on 2026-12-16
(issue #239) and was removed; this signal-to-noise is what remains of it.
"""

from dataclasses import dataclass

import numpy as np

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.atmospheric_mask import (
    ATMOSPHERIC_BANDS_ANGSTROM,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import (
    FALLBACK_RESOLUTION_ELEMENT_ANGSTROM,
    ResolutionProfile,
)
from astrometricslib.pipelines.spectroscopy.processing.spectrum_signal import (
    estimate_spectrum_signal_to_noise,
)

__all__ = [
    "CLASSIFYING_LINES",
    "CORE_RESOLUTION_FRACTION",
    "LOCAL_HALF_WIDTH_ELEMENTS",
    "ClassifyingLine",
    "line_core_window",
    "line_window_signal_to_noise",
]


@dataclass(frozen=True)
class ClassifyingLine:
    """One line or band around which the signal-to-noise is read.

    Attributes
    ----------
    name : `str`
        A short snake_case name, unique among the lines.
    center_angstrom : `float`
        The wavelength of the line or band center, in Angstroms.
    half_width_angstrom : `float`
        The least half-width of the core, in Angstroms.
    widens_with_resolution : `bool`
        Whether the core is widened to `CORE_RESOLUTION_FRACTION` of the
        resolution element on each side when that is larger. `True` for the
        lines, `False` for the bands.
    """

    name: str
    center_angstrom: float
    half_width_angstrom: float
    widens_with_resolution: bool


# The half-widths of the four lines are the ones the feature detector uses
# (see `spectral_feature_detector.NAMED_FEATURES`). The band cores are the
# 6150-6250 A and 7050-7150 A windows of the titanium oxide bands.
CLASSIFYING_LINES: tuple[ClassifyingLine, ...] = (
    ClassifyingLine("h_beta", 4861.0, 25.0, True),
    ClassifyingLine("h_alpha", 6563.0, 25.0, True),
    ClassifyingLine("mg_b", 5175.0, 20.0, True),
    ClassifyingLine("na_d", 5893.0, 20.0, True),
    ClassifyingLine("tio_6200", 6200.0, 50.0, False),
    ClassifyingLine("tio_7100", 7100.0, 50.0, False),
)

# The core of a line is at least this fraction of the resolution element wide
# on each side. 0.5 makes the full core one resolution element across, which
# covers the whole blurred line. Here it only decides whether a line's core
# touches an atmospheric band, and so whether the line counts. The value was
# chosen for the line-strength type estimate removed on 2026-12-16 and is kept
# so that the signal-to-noise at the lines does not change. Chosen by
# judgement; not tuned for this use.
CORE_RESOLUTION_FRACTION = TunedParameter(
    name="spectroscopy.core_resolution_fraction",
    default=0.5,
    unit="× resolution",
    description="The core of a classifying line is at least this fraction of the resolution element wide.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.EQUIPMENT_PROFILE,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-30",
)

# The stretch around a line whose scatter gives its signal-to-noise reaches
# this many resolution elements to each side. The scatter estimate needs at
# least 8 elements (`spectrum_signal`); 6 on each side gives about 12 after
# the atmospheric bands are left out, close to that minimum so the stretch
# stays local to the line. Chosen by judgement; not tuned.
LOCAL_HALF_WIDTH_ELEMENTS = TunedParameter(
    name="spectroscopy.local_half_width_elements",
    default=6.0,
    unit="× resolution",
    description=(
        "How far, in resolution elements, the stretch whose scatter gives a line's signal-to-noise reaches."
    ),
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D44",
)


def _resolution_at(
    wavelength_angstrom: float, resolution_element_angstrom: float, profile: ResolutionProfile | None
) -> float:
    """Give the resolution element at one wavelength.

    Parameters
    ----------
    wavelength_angstrom : `float`
        The wavelength, in Angstroms.
    resolution_element_angstrom : `float`
        The single resolution element, used when there is no profile.
    profile : `ResolutionProfile`, optional
        The resolution element along the spectrum.

    Returns
    -------
    resolution_element : `float`
        The resolution element at that wavelength, in Angstroms.
    """
    if profile is None:
        return resolution_element_angstrom
    return float(profile.at(np.array([wavelength_angstrom]))[0])


def line_core_window(
    line: ClassifyingLine,
    resolution_element_angstrom: float,
    resolution_profile: ResolutionProfile | None = None,
) -> tuple[float, float]:
    """Give the core of one line or band.

    Parameters
    ----------
    line : `ClassifyingLine`
        The line or band.
    resolution_element_angstrom : `float`
        The instrument's resolution element, in Angstroms, used where there
        is no `resolution_profile`.
    resolution_profile : `ResolutionProfile`, optional
        The resolution element along the spectrum.

    Returns
    -------
    low, high : `tuple` [`float`, `float`]
        The core's edges, in Angstroms. A line core is widened to
        `CORE_RESOLUTION_FRACTION` of the resolution element on each side
        when that is more than the listed half-width; a band core keeps its
        listed width.
    """
    half_width = line.half_width_angstrom
    if line.widens_with_resolution:
        resolution = _resolution_at(line.center_angstrom, resolution_element_angstrom, resolution_profile)
        half_width = max(half_width, resolve(CORE_RESOLUTION_FRACTION).value * resolution)
    return line.center_angstrom - half_width, line.center_angstrom + half_width


def line_window_signal_to_noise(
    wavelength_angstrom: np.ndarray,
    intensity: np.ndarray,
    errors: np.ndarray,
    resolution_element_angstrom: float | None = None,
    resolution_profile: ResolutionProfile | None = None,
) -> float | None:
    """Find the signal-to-noise per resolution element at the type lines.

    This is on the **scatter scale**, the same scale as
    `estimate_spectrum_signal_to_noise` and the class-gap table: the noise is
    the scatter the spectrum shows between neighboring resolution elements,
    not the error the extractor reported for each sample. The extractor's
    per-sample errors read about five times higher in signal-to-noise on the
    stored spectra, because neighboring samples are not independent.

    For each line of `CLASSIFYING_LINES` whose core does not touch an
    atmospheric absorption band, take the samples within
    `LOCAL_HALF_WIDTH_ELEMENTS` resolution elements of the line's center,
    leave out the samples inside the atmospheric bands, and read
    `estimate_spectrum_signal_to_noise` on that stretch. The result is the
    median of those per-line values. The stretch is wider than the core
    because the scatter needs several elements to measure.

    Parameters
    ----------
    wavelength_angstrom : `np.ndarray`
        The sample wavelengths, in Angstroms.
    intensity : `np.ndarray`
        The brightness of each sample.
    errors : `np.ndarray`
        The 1-sigma error of each sample, in the units of `intensity`. It
        only decides which samples are usable (finite and above zero); the
        noise comes from the scatter.
    resolution_element_angstrom : `float`, optional
        The width of one resolution element, in Angstroms, used where there is
        no `resolution_profile`.
    resolution_profile : `ResolutionProfile`, optional
        How the width changes along the spectrum. Pass the measured line
        spread here to use it.

    Returns
    -------
    signal_to_noise : `float` or `None`
        The median over the measurable lines of the scatter-scale
        signal-to-noise of the stretch around the line. `None` when no line
        has a stretch long enough to measure.
    """
    local_half_width_elements = resolve(LOCAL_HALF_WIDTH_ELEMENTS).value
    if resolution_element_angstrom is None:
        resolution_element_angstrom = resolve(FALLBACK_RESOLUTION_ELEMENT_ANGSTROM).value
    wavelength = np.asarray(wavelength_angstrom, dtype=float)
    values = np.asarray(intensity, dtype=float)
    sigma = np.asarray(errors, dtype=float)
    usable = np.isfinite(wavelength) & np.isfinite(values) & np.isfinite(sigma) & (sigma > 0)
    for _name, band_low, band_high in ATMOSPHERIC_BANDS_ANGSTROM:
        usable &= ~((wavelength >= band_low) & (wavelength <= band_high))
    per_line: list[float] = []
    for line in CLASSIFYING_LINES:
        low, high = line_core_window(line, resolution_element_angstrom, resolution_profile)
        if any(start <= high and end >= low for _name, start, end in ATMOSPHERIC_BANDS_ANGSTROM):
            continue
        resolution = _resolution_at(line.center_angstrom, resolution_element_angstrom, resolution_profile)
        reach = local_half_width_elements * resolution
        nearby = usable & (np.abs(wavelength - line.center_angstrom) <= reach)
        reading = estimate_spectrum_signal_to_noise(wavelength[nearby], values[nearby], resolution)
        if reading is not None and np.isfinite(reading):
            per_line.append(float(reading))
    return float(np.median(per_line)) if per_line else None
