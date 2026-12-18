"""Purpose: Judge a dip against the ripple and noise of its own spectrum.

Description: A slitless spectrum carries a smooth, slow ripple (what is left
of the instrument response, the extraction and the blending of weak lines). It
is 2% of the continuum (RMS) on a bright star and 4 to 6% on a fainter one,
20 to 70 times the random noise. A dip is therefore compared with the dips the
same measurement finds at line-free "control" positions nearby:

    significance = (depth - typical control depth) / sqrt(ripple^2 + noise^2)

The ripple is the spread of the nearest control dips beyond their own noise;
the noise is the dip's own depth uncertainty. The earlier test fitted a curve
to control depths divided by the noise alone, so a large ripple set the limit
(a 17% H-beta on a magnitude 7.8 star came out at p = 0.17).

The "detected" and "possible" limits are not chosen by hand. Each is the
significance that a goal share of line-free positions reach (the goals are
`DETECTED_FALSE_ALARM_RATE` and `POSSIBLE_FALSE_ALARM_RATE`), found with
`significance_for_false_alarm_rate` on the stored spectra of one equipment
setup. The two values below record that measurement and are the defaults. The
library measures them again for each setup when its equipment correction is
rebuilt (see `detection_limit_measurement`) and a spectrum is then judged with
those limits, carried as a `DetectionLimits`.

The spread uses `astropy.stats.mad_std`, the share uses `numpy.quantile`; no
package offers a ripple-at-the-line's-scale significance or a false-alarm
threshold, so those two steps are the code in this file.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import NamedTuple

import numpy as np
from astropy.stats import mad_std

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)

__all__ = [
    "DETECTED_SIGNIFICANCE",
    "MINIMUM_INCONCLUSIVE_SIGNIFICANCE",
    "POSSIBLE_SIGNIFICANCE",
    "ControlDips",
    "DetectionLimits",
    "false_alarm_rate",
    "is_line_shaped",
    "ripple_noise_significance",
    "significance_for_false_alarm_rate",
]

_MEASURED_ON = ("199 stored spectra", "realcheck239 library", "2026-12-18")

# The nearest control positions whose spread sets the ripple. At 30, 40 and 60
# the false-alarm rate at 5 sigma agreed within 0.3 points; 40 reaches about
# 900 A either side of a line, near enough to be that part's ripple.
LOCAL_CONTROL_COUNT = TunedParameter(
    name="spectroscopy.local_control_count",
    default=40,
    unit="count",
    description="The nearest control positions whose spread sets the ripple beside a line.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-24",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=_MEASURED_ON,
)

# Controls nearer than this share the dip's search window, core and bands (the
# search reaches about 100 A, the bands about 150 A), so they are left out.
CONTROL_EXCLUSION_ANGSTROM = TunedParameter(
    name="spectroscopy.control_exclusion_angstrom",
    default=250.0,
    unit="Å",
    description="Control positions closer than this to a line are not used to judge it.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="SPE-D42",
)

# Widening the core three times keeps part of a blurred line's depth (about
# half), almost none of a one-sample noise spike (ratio near 0) and all or more
# of a broad swell (ratio of 1 or more). The H-beta and H-gamma dips of 16
# catalog A stars have a ratio of 0.41 to 2.7 (median 0.7). Of 321 control
# dips above 3 sigma, 38% fall outside 0.15 to 1.5.
WIDE_CORE_FACTOR = TunedParameter(
    name="spectroscopy.wide_core_factor",
    default=3.0,
    unit="× core half-width",
    description="The width of the wider core that checks a dip's shape, in core half-widths.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-D42",
)
MINIMUM_WIDE_TO_NARROW_DEPTH = TunedParameter(
    name="spectroscopy.minimum_wide_to_narrow_depth",
    default=0.15,
    unit="ratio",
    description="A dip keeping a smaller share of its depth in the wider core is too narrow for a line.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D42",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=(*_MEASURED_ON[:1], "16 catalog A stars", "2026-12-18"),
)
MAXIMUM_WIDE_TO_NARROW_DEPTH = TunedParameter(
    name="spectroscopy.maximum_wide_to_narrow_depth",
    default=1.5,
    unit="ratio",
    description="A dip deeper in the wider core by more than this is too broad for a line.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D42",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=(*_MEASURED_ON[:1], "16 catalog A stars", "2026-12-18"),
)

# The false-alarm goals: the share of line-free positions allowed to pass as
# "detected" and as "possible" (the user chose 1% and 2%, 2026-12-18).
DETECTED_FALSE_ALARM_RATE = TunedParameter(
    name="spectroscopy.absorption_detected_false_alarm_rate",
    default=0.01,
    unit="fraction",
    description="The share of line-free positions allowed to pass as a detected dip.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-24",
)
POSSIBLE_FALSE_ALARM_RATE = TunedParameter(
    name="spectroscopy.absorption_possible_false_alarm_rate",
    default=0.02,
    unit="fraction",
    description="The share of line-free positions allowed to pass as a possible dip.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-24",
)

# A dip below this significance is "not detected" however deep: the verdict
# ladder is 3.17 (detected), 2.55 (possible), then this. A design estimate: one
# sigma is about where a dip stops standing out from the ripple and noise (a
# Gaussian one-sided 16%); it removes the faint-field-star dips that the depth
# floor alone called inconclusive.
MINIMUM_INCONCLUSIVE_SIGNIFICANCE = TunedParameter(
    name="spectroscopy.minimum_inconclusive_significance",
    default=1.0,
    unit="σ",
    description="A dip below this ripple-and-noise significance is not detected, however deep.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-24",
)

# The significance that 1% and 2% of line-free positions reach (the goals
# above), from
# `significance_for_false_alarm_rate` on 44,771 control positions of 199
# spectra (ASI533MM Pro at 405 mm + Star Analyser 200), each position judged
# against the others and counted only when line-shaped and at least
# `MINIMUM_REPORTED_DEPTH` deep: 1% reach 3.17 and 2% reach 2.55. By class, 1%:
# B 3.09, A 2.77, F 2.89, G 3.38, K 3.34, M 3.42; 2%: B 2.49, A 2.28, F 2.28,
# G 2.65, K 2.71, M 2.57.
DETECTED_SIGNIFICANCE = TunedParameter(
    name="spectroscopy.absorption_detected_significance",
    default=3.17,
    unit="σ",
    description="The ripple-and-noise significance that 1% of line-free positions reach.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-24",
    status=EvidenceStatus.MEASURED,
    measured_on=_MEASURED_ON,
    allowed_range=(1.0, 10.0),
    minimum_sample=20,  # a sample is a stored spectrum of the grating
)
POSSIBLE_SIGNIFICANCE = TunedParameter(
    name="spectroscopy.absorption_possible_significance",
    default=2.55,
    unit="σ",
    description="The ripple-and-noise significance that 2% of line-free positions reach.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-24",
    status=EvidenceStatus.MEASURED,
    measured_on=_MEASURED_ON,
    allowed_range=(0.0, 10.0),
    minimum_sample=20,  # a sample is a stored spectrum of the grating
)


@dataclass(frozen=True)
class DetectionLimits:
    """The two significances that set the "detected" and "possible" verdicts.

    Attributes
    ----------
    detected_significance : `float`
        The ripple-and-noise significance that `DETECTED_FALSE_ALARM_RATE` of
        line-free positions reach.
    possible_significance : `float`
        The same for `POSSIBLE_FALSE_ALARM_RATE`.
    version : `int` or `None`
        The stored version these limits have in the library, or `None` for the
        fixed defaults.
    """

    detected_significance: float
    possible_significance: float
    version: int | None = None


class ControlDips(NamedTuple):
    """The best dip at each line-free control position of one spectrum.

    Attributes
    ----------
    center_angstrom : `np.ndarray`
        The control position, in Angstroms, sorted.
    depth : `np.ndarray`
        The best dip's depth, as a fraction of the continuum.
    uncertainty : `np.ndarray`
        The depth's one-sigma uncertainty (noise only).
    wide_to_narrow : `np.ndarray`
        The dip's depth with the core `WIDE_CORE_FACTOR` times wider, over its
        depth (`nan` when it has no depth).
    """

    center_angstrom: np.ndarray
    depth: np.ndarray
    uncertainty: np.ndarray
    wide_to_narrow: np.ndarray


def is_line_shaped(wide_to_narrow: float) -> bool:
    """Say whether a dip keeps the share of its depth a blurred line would.

    Parameters
    ----------
    wide_to_narrow : `float`
        The wider core's depth over the ordinary depth.

    Returns
    -------
    line_shaped : `bool`
        `True` between `MINIMUM_WIDE_TO_NARROW_DEPTH` and
        `MAXIMUM_WIDE_TO_NARROW_DEPTH`.
    """
    low = resolve(MINIMUM_WIDE_TO_NARROW_DEPTH).value
    return bool(low <= wide_to_narrow <= resolve(MAXIMUM_WIDE_TO_NARROW_DEPTH).value)


def ripple_noise_significance(
    depth: float, uncertainty: float, center_angstrom: float, controls: ControlDips, minimum_controls: int
) -> tuple[float, float] | None:
    """Judge a dip against the ripple and noise of its own spectrum.

    The reference is the nearest `LOCAL_CONTROL_COUNT` controls, none closer
    than `CONTROL_EXCLUSION_ANGSTROM`. Their median dip is what the spectrum's
    wiggles give for free; their spread (`astropy.stats.mad_std`, so a few real
    weak lines among them do not inflate it) holds noise and ripple. The noise
    they carry (the median uncertainty) is removed, leaving the ripple, and the
    dip's own noise is added back.

    Parameters
    ----------
    depth : `float`
        The dip's depth, as a fraction of the continuum.
    uncertainty : `float`
        The dip's one-sigma depth uncertainty (noise only).
    center_angstrom : `float`
        Where the dip is, in Angstroms.
    controls : `ControlDips`
        The control positions of this spectrum.
    minimum_controls : `int`
        The fewest controls (after the exclusion) that give a result.

    Returns
    -------
    result : `tuple` [`float`, `float`] or `None`
        The significance and the ripple (a fraction of the continuum); `None`
        when fewer controls remain or the spread is zero.
    """
    distance = np.abs(controls.center_angstrom - center_angstrom)
    usable = np.flatnonzero(distance > resolve(CONTROL_EXCLUSION_ANGSTROM).value)
    if usable.size < minimum_controls:
        return None
    near = usable[np.argsort(distance[usable])[: resolve(LOCAL_CONTROL_COUNT).value]]
    ripple = math.sqrt(
        max(mad_std(controls.depth[near]) ** 2 - np.median(controls.uncertainty[near]) ** 2, 0.0)
    )
    total = math.hypot(ripple, uncertainty)
    if total <= 0.0:
        return None
    return (depth - float(np.median(controls.depth[near]))) / total, ripple


def significance_for_false_alarm_rate(
    control_sets: Sequence[ControlDips], rate: float, minimum_depth: float, minimum_controls: int
) -> float:
    """Find the significance that a given share of line-free positions reach.

    Each control is judged against the others of its spectrum. It counts as a
    false alarm when it is line-shaped and at least `minimum_depth` deep, as a
    real verdict would require. This derives `DETECTED_SIGNIFICANCE` and
    `POSSIBLE_SIGNIFICANCE` for any set of spectra.

    Parameters
    ----------
    control_sets : `Sequence` [`ControlDips`]
        The control positions of each spectrum of one equipment setup.
    rate : `float`
        The share of all control positions allowed to reach the result.
    minimum_depth : `float`
        The shallowest dip that counts (`MINIMUM_REPORTED_DEPTH`).
    minimum_controls : `int`
        As for `ripple_noise_significance`.

    Returns
    -------
    significance : `float`
        The least significance that no more than ``rate`` of the control
        positions reach.
    """
    scores: list[float] = []
    for controls in control_sets:
        for index in range(controls.depth.size):
            result = None
            if controls.depth[index] >= minimum_depth and is_line_shaped(
                float(controls.wide_to_narrow[index])
            ):
                result = ripple_noise_significance(
                    float(controls.depth[index]),
                    float(controls.uncertainty[index]),
                    float(controls.center_angstrom[index]),
                    controls,
                    minimum_controls,
                )
            scores.append(-np.inf if result is None else result[0])
    return float(np.quantile(scores, 1.0 - rate, method="higher"))


def false_alarm_rate(
    significance: float, detected_rate: float, possible_rate: float, limits: DetectionLimits | None = None
) -> float:
    """Read a significance as the share of line-free positions that reach it.

    The two measured points (the detected limit at `detected_rate` and the
    possible limit at `possible_rate`, the goals) fix a line in ``log(rate)``
    against significance, used on both sides of them. It is an indication, not
    a measured tail.

    Parameters
    ----------
    significance : `float`
        The ripple-and-noise significance.
    detected_rate, possible_rate : `float`
        The false-alarm goals of the two limits.
    limits : `DetectionLimits`, optional
        The setup's measured limits. Without them the fixed
        `DETECTED_SIGNIFICANCE` and `POSSIBLE_SIGNIFICANCE` are used.

    Returns
    -------
    rate : `float`
        A false-alarm rate from 1e-6 to 1.
    """
    if limits is None:
        detected, possible = resolve(DETECTED_SIGNIFICANCE).value, resolve(POSSIBLE_SIGNIFICANCE).value
    else:
        detected, possible = limits.detected_significance, limits.possible_significance
    slope = math.log(detected_rate / possible_rate) / max(detected - possible, 1e-6)
    return min(1.0, max(1e-6, possible_rate * math.exp(slope * (significance - possible))))
