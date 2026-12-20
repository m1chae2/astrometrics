"""Purpose: Measure a setup's detection limits again from its own spectra.

Description: The "detected" and "possible" verdicts of the absorption-line test
are set by two significances (see `ripple_significance`): the one that 1% and
the one that 2% of line-free positions reach. The fixed defaults came from one
measurement on one setup. Here the same measurement is repeated on the
spectra the library holds for a setup, so the limits follow the equipment.

For each spectrum the measurement finds the best dip at every line-free
control position (the detector's own `control_dips`, with the telluric windows
and the named lines left out), once for each core width the named lines use.
Each position is judged against the other positions of its spectrum, and the
limits are the significances that the goal shares of all positions reach
(`significance_for_false_alarm_rate`).

A new measurement is kept only when it rests on enough positions and spectra
and lies within a plausible band around the defaults (`check_measurement`).
Otherwise the earlier limits stay, and the reason is reported.

Nothing here is public: the detection limits are an internal detail of
spectroscopy.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import NamedTuple

import numpy as np

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import (
    FALLBACK_RESOLUTION_ELEMENT_ANGSTROM,
)
from astrometricslib.pipelines.spectroscopy.processing.ripple_significance import (
    DETECTED_FALSE_ALARM_RATE,
    DETECTED_SIGNIFICANCE,
    POSSIBLE_FALSE_ALARM_RATE,
    POSSIBLE_SIGNIFICANCE,
    ControlDips,
    significance_for_false_alarm_rate,
)
from astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector import (
    MINIMUM_CONTROL_POSITIONS,
    MINIMUM_REPORTED_DEPTH,
    NAMED_FEATURES,
    center_search_tolerance_angstrom,
    control_dips,
)

__all__ = [
    "LIMIT_BAND_FRACTION",
    "MINIMUM_CONTROLS_PER_SET",
    "MINIMUM_LIMIT_POSITIONS",
    "MINIMUM_LIMIT_SPECTRA",
    "MeasuredLimits",
    "SpectrumForLimits",
    "check_measurement",
    "measure_detection_limits",
]

_MEASURED_ON = ("110 typed spectra", "realcheck239 library", "2026-12-18")

# The fewest line-free control positions a measurement may rest on. Spectra,
# not positions, are the independent samples (the positions of one spectrum
# share its ripple), so the number was set by drawing whole spectra again from
# the 110 spectra of the ASI533MM Pro + Star Analyzer 200 setup (60 draws
# each). The detected limit moved by 0.66, 0.42, 0.26, 0.22 and 0.14 sigma for
# 15, 30, 45, 60 and 80 spectra (about 7,000, 14,000, 21,000, 28,000 and
# 37,000 positions), the possible limit by half as much. At 60 spectra the
# move is a quarter of the 0.8 sigma gap between the two limits, so the limits
# keep their order. 25,000 positions is about 55 spectra.
MINIMUM_LIMIT_POSITIONS = TunedParameter(
    name="spectroscopy.detection_limit_minimum_positions",
    default=25000,
    unit="count",
    description="The fewest line-free control positions a new set of detection limits may rest on.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-24",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=_MEASURED_ON,
)

# See the positions above: 60 spectra is where the detected limit's move drops
# to about 0.2 sigma.
MINIMUM_LIMIT_SPECTRA = TunedParameter(
    name="spectroscopy.detection_limit_minimum_spectra",
    default=60,
    unit="count",
    description="The fewest spectra a new set of detection limits may be measured from.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-24",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=_MEASURED_ON,
)

# A new limit may differ from the default by this share of the default. On the
# 110 spectra above, the measured limits sit 9% (detected, 2.89 against 3.17)
# and 19% (possible, 2.06 against 2.55) below the defaults, which came from
# another measurement. The limits of single spectral classes lie 18% below to
# 24% above the pooled limit. 35% keeps the measurement above with room for
# the 0.1 to 0.2 sigma move seen from draw to draw, and still refuses a limit
# that no equipment explains.
LIMIT_BAND_FRACTION = TunedParameter(
    name="spectroscopy.detection_limit_band_fraction",
    default=0.35,
    unit="fraction",
    description="How far a new detection limit may lie from the default limit, as a share of it.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-24",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=_MEASURED_ON,
)

# A spectrum's control positions of one core width count only when there are
# enough of them to judge one position against the others.
MINIMUM_CONTROLS_PER_SET = TunedParameter(
    name="spectroscopy.detection_limit_minimum_controls_per_set",
    default=60,
    unit="count",
    description="The fewest control positions of one spectrum and core width that count toward the limits.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-24",
)


class SpectrumForLimits(NamedTuple):
    """What the measurement reads from one spectrum.

    Attributes
    ----------
    wavelength_angstrom : `numpy.ndarray`
        The wavelengths, in Angstroms.
    intensity : `numpy.ndarray`
        The brightness the detector reads (after the quantum-efficiency
        correction, before any instrument response).
    resolution_element_angstrom : `float` or `None`
        The spectrum's own resolution element, or `None` for the fallback.
    zero_point_uncertainty_angstrom : `float` or `None`
        The uncertainty of the zero-point shift applied to the spectrum, or
        `None` when none was applied.
    """

    wavelength_angstrom: np.ndarray
    intensity: np.ndarray
    resolution_element_angstrom: float | None
    zero_point_uncertainty_angstrom: float | None


@dataclass(frozen=True)
class MeasuredLimits:
    """One measurement of a setup's detection limits.

    Attributes
    ----------
    detected_significance : `float`
        The significance that `DETECTED_FALSE_ALARM_RATE` of positions reach.
    possible_significance : `float`
        The significance that `POSSIBLE_FALSE_ALARM_RATE` of positions reach.
    position_count : `int`
        How many control positions the measurement used.
    spectrum_count : `int`
        How many spectra those positions came from.
    """

    detected_significance: float
    possible_significance: float
    position_count: int
    spectrum_count: int


def _control_sets(spectra: Iterable[SpectrumForLimits]) -> tuple[list[ControlDips], int]:
    """Measure the control positions of every spectrum, for every core width.

    Parameters
    ----------
    spectra : `Iterable` [`SpectrumForLimits`]
        The spectra of one setup.

    Returns
    -------
    control_sets, spectrum_count : `tuple` [`list` [`ControlDips`], `int`]
        The control positions of each spectrum and core width that has
        `MINIMUM_CONTROLS_PER_SET`, and how many spectra gave at least one.
    """
    minimum_controls = int(resolve(MINIMUM_CONTROLS_PER_SET).value)
    half_windows = sorted({float(feature["window_angstrom"]) for feature in NAMED_FEATURES})
    fallback_resolution = float(resolve(FALLBACK_RESOLUTION_ELEMENT_ANGSTROM).value)
    sets: list[ControlDips] = []
    spectrum_count = 0
    for spectrum in spectra:
        wavelength = np.asarray(spectrum.wavelength_angstrom, dtype=float)
        intensity = np.asarray(spectrum.intensity, dtype=float)
        valid = np.isfinite(wavelength) & np.isfinite(intensity)
        order = np.argsort(wavelength[valid])
        wavelength, intensity = wavelength[valid][order], intensity[valid][order]
        if wavelength.size < 2:
            continue
        resolution = spectrum.resolution_element_angstrom or fallback_resolution
        tolerance = center_search_tolerance_angstrom(wavelength, spectrum.zero_point_uncertainty_angstrom)
        found = False
        for half_window in half_windows:
            controls = control_dips(wavelength, intensity, half_window, resolution, tolerance)
            if controls.depth.size >= minimum_controls:
                sets.append(controls)
                found = True
        spectrum_count += int(found)
    return sets, spectrum_count


def measure_detection_limits(spectra: Iterable[SpectrumForLimits]) -> MeasuredLimits | None:
    """Measure the detection limits of a setup on its spectra.

    Parameters
    ----------
    spectra : `Iterable` [`SpectrumForLimits`]
        The setup's typed spectra, as the detector reads them.

    Returns
    -------
    limits : `MeasuredLimits` or `None`
        The two limits and what they rest on, or `None` when no spectrum has
        enough control positions to give any.
    """
    sets, spectrum_count = _control_sets(spectra)
    if not sets:
        return None
    minimum_depth = float(resolve(MINIMUM_REPORTED_DEPTH).value)
    minimum_controls = int(resolve(MINIMUM_CONTROL_POSITIONS).value)
    return MeasuredLimits(
        detected_significance=significance_for_false_alarm_rate(
            sets, float(resolve(DETECTED_FALSE_ALARM_RATE).value), minimum_depth, minimum_controls
        ),
        possible_significance=significance_for_false_alarm_rate(
            sets, float(resolve(POSSIBLE_FALSE_ALARM_RATE).value), minimum_depth, minimum_controls
        ),
        position_count=sum(int(controls.depth.size) for controls in sets),
        spectrum_count=spectrum_count,
    )


def check_measurement(measured: MeasuredLimits | None) -> str | None:
    """Say whether a measurement may replace the limits in use.

    Parameters
    ----------
    measured : `MeasuredLimits` or `None`
        The measurement.

    Returns
    -------
    reason : `str` or `None`
        `None` when the measurement is sound. Otherwise a plain sentence that
        says why it was refused: too few positions or spectra, the "possible"
        limit not below the "detected" one, or a limit outside the band
        (`LIMIT_BAND_FRACTION`) around its default.
    """
    if measured is None:
        return "no spectrum had enough line-free positions to measure them"
    minimum_positions = int(resolve(MINIMUM_LIMIT_POSITIONS).value)
    minimum_spectra = int(resolve(MINIMUM_LIMIT_SPECTRA).value)
    if measured.position_count < minimum_positions or measured.spectrum_count < minimum_spectra:
        return (
            f"only {measured.position_count} line-free positions from {measured.spectrum_count} spectra "
            f"were available, and at least {minimum_positions} from {minimum_spectra} are needed"
        )
    if measured.possible_significance >= measured.detected_significance:
        return "the limit for a possible line came out as high as the limit for a detected line"
    band = float(resolve(LIMIT_BAND_FRACTION).value)
    for name, value, default in (
        ("detected", measured.detected_significance, float(resolve(DETECTED_SIGNIFICANCE).value)),
        ("possible", measured.possible_significance, float(resolve(POSSIBLE_SIGNIFICANCE).value)),
    ):
        if not default * (1.0 - band) <= value <= default * (1.0 + band):
            return f"the {name} limit {value:.2f} is more than {band:.0%} away from the usual {default:.2f}"
    return None
