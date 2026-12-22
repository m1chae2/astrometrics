"""Purpose: Find guider calibrations that measured a wrong mount speed.

Description: A guider calibration measures how fast a guide pulse moves the
mount, along declination (Dec) and right ascension (RA). A wrong value makes
every correction, and every drift rate worked out from the pulses, wrong.
Two cases are refused:

* **Impossible.** A speed that is not positive, or above the sidereal rate
  (the speed of the sky).
* **Far from usual.** The Dec speed, or the RA speed divided by the cosine of
  the declination, differs too much from the usual value of the same guide
  optics. The division removes the slowing of RA motion away from the
  celestial equator. Near the pole the cosine is small and the quotient too
  noisy, so RA is not judged there.

The usual value is the median of the earlier calibrations that are possible
and whose two axes agree, since one guide speed setting moves both. With too
few of those, only the impossible case is judged. A guider reuses one
calibration over several runs and nights, so runs are grouped into
calibrations first.
"""

import math
import statistics
from collections.abc import Sequence
from dataclasses import dataclass

from astrometricslib.parameters import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
    resolve_parameter,
)
from wayfindinglib.analytics.performance_envelope import SIDEREAL_RATE_ARCSEC_PER_SECOND
from wayfindinglib.models.session.guiding_run import GuidingRunSummary

__all__ = ["BadCalibration", "find_bad_calibrations", "has_impossible_speed"]

_MEASURED_ON = ("73 stored guiding runs of the observatory's mount, 2025-08 to 2026-10",)

DECLINATION_RATE_TOLERANCE = TunedParameter(
    name="wayfinding.calibration_declination_rate_tolerance",
    default=0.2,
    unit="fraction of the usual rate",
    description="Largest share a calibrated Dec speed may differ from the usual one.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="WAY-D150",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=_MEASURED_ON,
)
"""Largest share a calibrated Dec speed may differ from the usual one.

In the stored runs, calibrations are either at least 0.83 of the usual Dec
speed or at most 0.75 of it, so 0.2 falls in the gap. It was read from one
mount and was not tested against a second data set. The same share decides
whether the two axes of an earlier calibration agree.
"""

RIGHT_ASCENSION_RATE_TOLERANCE = TunedParameter(
    name="wayfinding.calibration_right_ascension_rate_tolerance",
    default=0.3,
    unit="fraction of the usual rate",
    description="Largest share a calibrated RA speed, divided by cos(Dec), may differ from the usual one.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="WAY-D150",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=_MEASURED_ON,
)
"""Largest share a calibrated RA speed may differ from the usual one.

Wider than the Dec share: in the stored runs, calibrations with a good Dec
speed spread from 0.83 to 1.28 of the usual RA speed, with no clear gap.
"""

MINIMUM_EARLIER_CALIBRATIONS = TunedParameter(
    name="wayfinding.calibration_minimum_earlier_calibrations",
    default=3,
    unit="calibrations",
    description="Fewest earlier credible calibrations that give a usual rate.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="WAY-D150",
)
"""Fewest earlier credible calibrations that give a usual rate.

With three, one odd value cannot move the median. Design estimate.
"""

MAXIMUM_RIGHT_ASCENSION_DECLINATION = TunedParameter(
    name="wayfinding.calibration_maximum_right_ascension_declination",
    default=60.0,
    unit="degrees",
    description="Declination from which the RA speed of a calibration is not judged.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="WAY-D150",
)
"""Declination from which the RA speed of a calibration is not judged.

At 60 degrees the RA motion is half that at the equator, so its noise counts
twice. Design estimate.
"""

# Ekos rounds the speeds it writes and rescales RA for each target, so two
# runs of one calibration agree only to about this share.
_SAME_CALIBRATION_SHARE = 0.01


@dataclass(frozen=True)
class BadCalibration:
    """One calibration that is refused.

    Attributes
    ----------
    runs : `tuple` [`GuidingRunSummary`]
        The runs that used it, oldest first.
    problem : `str`
        What is wrong with its speeds, without a run name.
    """

    runs: tuple[GuidingRunSummary, ...]
    problem: str


def _equatorial_ra_rate(run: GuidingRunSummary) -> float | None:
    """Divide the run's RA speed by the cosine of its declination.

    Returns
    -------
    rate : `float` or `None`
        The speed the calibration would give at the equator, or `None` if the
        speed or the declination is unknown.
    """
    if run.ra_rate_arcsec_per_s is None or run.declination_deg is None:
        return None
    return run.ra_rate_arcsec_per_s / math.cos(math.radians(run.declination_deg))


def _same_calibration(first: GuidingRunSummary, run: GuidingRunSummary) -> bool:
    """Say whether two runs used the same calibration.

    Returns
    -------
    same : `bool`
        `True` if the guide optics and both speeds match.
    """
    if (first.focal_length_mm, first.pixel_scale_arcsec_per_px) != (
        run.focal_length_mm,
        run.pixel_scale_arcsec_per_px,
    ):
        return False
    ra_first, ra_run = _equatorial_ra_rate(first), _equatorial_ra_rate(run)
    if ra_first is None or ra_run is None:
        ra_first, ra_run = first.ra_rate_arcsec_per_s, run.ra_rate_arcsec_per_s
    for before, after in ((first.dec_rate_arcsec_per_s, run.dec_rate_arcsec_per_s), (ra_first, ra_run)):
        if before is None or after is None:
            if before is not after:
                return False
        elif not math.isclose(before, after, rel_tol=_SAME_CALIBRATION_SHARE):
            return False
    return True


def _impossible(run: GuidingRunSummary, speed_limit: float) -> list[str]:
    """List the speeds of a calibration that cannot be right.

    Returns
    -------
    problems : `list` [`str`]
        One clause for each impossible axis.
    """
    problems = []
    for axis, rate in (("RA", run.ra_rate_arcsec_per_s), ("Dec", run.dec_rate_arcsec_per_s)):
        if rate is None:
            continue
        if rate <= 0.0:
            problems.append(f"the {axis} guide speed is {rate:.1f} arcsec/s, which is not positive")
        elif rate > speed_limit:
            problems.append(
                f"the {axis} guide speed is {rate:.1f} arcsec/s, above the sidereal rate of "
                f"{speed_limit:.1f} arcsec/s"
            )
    return problems


def has_impossible_speed(
    run: GuidingRunSummary, speed_limit: float = SIDEREAL_RATE_ARCSEC_PER_SECOND
) -> bool:
    """Say whether a run's calibration measured a speed that cannot be.

    Returns
    -------
    impossible : `bool`
        `True` if a speed is not positive or above `speed_limit`.
    """
    return bool(_impossible(run, speed_limit))


def _far_from_usual(run: GuidingRunSummary, usual_dec: float, usual_ra: float) -> list[str]:
    """List the speeds of a calibration that are far from the usual ones.

    Returns
    -------
    problems : `list` [`str`]
        One clause for each axis that differs too much.
    """
    problems = []
    dec_rate = run.dec_rate_arcsec_per_s
    tolerance = resolve_parameter(DECLINATION_RATE_TOLERANCE).value
    if dec_rate is not None and abs(dec_rate / usual_dec - 1.0) > tolerance:
        problems.append(f"the Dec guide speed is {dec_rate:.2f} arcsec/s, usually {usual_dec:.2f}")
    ra_rate = _equatorial_ra_rate(run)
    tolerance = resolve_parameter(RIGHT_ASCENSION_RATE_TOLERANCE).value
    if (
        ra_rate is not None
        and abs(run.declination_deg or 0.0) < resolve_parameter(MAXIMUM_RIGHT_ASCENSION_DECLINATION).value
        and abs(ra_rate / usual_ra - 1.0) > tolerance
    ):
        problems.append(
            f"the RA guide speed, corrected to the celestial equator, is {ra_rate:.2f} arcsec/s, "
            f"usually {usual_ra:.2f}"
        )
    return problems


def find_bad_calibrations(
    runs: Sequence[GuidingRunSummary], speed_limit: float = SIDEREAL_RATE_ARCSEC_PER_SECOND
) -> list[BadCalibration]:
    """Find the calibrations whose speeds are impossible or far from usual.

    Parameters
    ----------
    runs : `Sequence` [`GuidingRunSummary`]
        Every recorded run, so that earlier calibrations give the usual rate.
    speed_limit : `float`, optional
        The highest possible guide speed, in arcseconds per second.

    Returns
    -------
    bad : `list` [`BadCalibration`]
        The refused calibrations, oldest first.
    """
    calibrations: list[list[GuidingRunSummary]] = []
    for run in sorted(runs, key=lambda run: run.started_at):
        if calibrations and _same_calibration(calibrations[-1][0], run):
            calibrations[-1].append(run)
        else:
            calibrations.append([run])

    # Dec and equatorial RA speeds of the credible calibrations so far, for
    # each guide scope and camera.
    history: dict[tuple[float | None, float | None], list[tuple[float, float]]] = {}
    bad = []
    for used_by in calibrations:
        first = used_by[0]
        optics = (first.focal_length_mm, first.pixel_scale_arcsec_per_px)
        earlier = history.setdefault(optics, [])
        problems = _impossible(first, speed_limit)
        if problems:
            bad.append(BadCalibration(tuple(used_by), " and ".join(problems)))
            continue
        if len(earlier) >= resolve_parameter(MINIMUM_EARLIER_CALIBRATIONS).value:
            usual_dec, usual_ra = (statistics.median(values) for values in zip(*earlier, strict=True))
            problems = _far_from_usual(first, usual_dec, usual_ra)
            if problems:
                bad.append(BadCalibration(tuple(used_by), " and ".join(problems)))
        dec_rate, ra_rate = first.dec_rate_arcsec_per_s, _equatorial_ra_rate(first)
        if (
            dec_rate is not None
            and ra_rate is not None
            and abs(first.declination_deg or 0.0)
            < resolve_parameter(MAXIMUM_RIGHT_ASCENSION_DECLINATION).value
            and abs(dec_rate / ra_rate - 1.0) <= resolve_parameter(DECLINATION_RATE_TOLERANCE).value
        ):
            earlier.append((dec_rate, ra_rate))
    return bad
