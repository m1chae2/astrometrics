"""Purpose: Group plate-solve alignment attempts into one session per target.

Description: Every plate solve that checks the mount's pointing is an
`AlignmentAttempt`. This module groups them by target and works out how
well the mount tracked each one:

- **Grouping.** Solves with the same target name form one group. A solve
  without a name joins the group whose first solve lies within 0.5 degrees
  of it, or starts a new group.
- **Runs.** Inside a group, a new run starts when the telescope was on
  another target in between, and after a gap of more than two hours. So the
  time between two visits is not counted as tracking, and two nights on one
  target are not counted as one long exposure.
- **Jitter.** Coarse solves (status ``warning``, or more than 120
  arcseconds off) are slews, not tracking, and are left out when there are
  others. In a run of three or more solves, the first is the settling
  slew and is also left out. Jitter is the root-mean-square (RMS) scatter
  of the remaining offsets around the run's own mean offset, pooled over
  runs. A deliberate framing offset therefore does not count as error.
- **Drift.** A least-squares straight line through the offsets against
  time, in arcseconds per minute, for groups that span more than ten
  seconds.
- **Average position.** Right ascension (RA) is averaged on the circle,
  so solves at 359 and 1 degrees average to 0 degrees, not 180.

It is a pure function of its input. The grouping lives here rather
than on the `Alignment` model, because models are plain
schemas with no behavior, and a model that called this module would form
an import cycle with it.
"""

from __future__ import annotations

import bisect
import itertools
import math
from collections.abc import Sequence

from astrometricslib.parameters import (
    EquipmentKind,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
    resolve_parameter,
)
from wayfindinglib.models.session.telemetry import (
    Alignment,
    AlignmentAttempt,
    AlignmentTrackPoint,
)
from wayfindinglib.observatory.performance.line_fit import significant_slope

__all__ = ["drift_rates", "group_alignment_attempts", "mean_position_deg"]

SAME_TARGET_RADIUS_DEG = TunedParameter(
    name="wayfinding.same_target_radius_deg",
    default=0.5,
    unit="deg",
    description="An unnamed solve within this distance of a group's first solve joins it.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.MOUNT}),
    register_entry="WAY-D123",
    allowed_range=(0.05, 2.0),
    minimum_sample=30,  # a sample is one solve after the first of its target and night
)
"""An unnamed solve within this distance of a group's first solve joins it."""

RUN_GAP_SECONDS = TunedParameter(
    name="wayfinding.run_gap_seconds",
    default=7200.0,
    unit="s",
    description="A gap longer than this (two hours) between solves starts a new run.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.MOUNT}),
    register_entry="WAY-D123",
    allowed_range=(600.0, 43200.0),
    minimum_sample=100,  # a sample is one pause between neighboring solves of a target on a night
)
"""A gap longer than this (two hours) between solves starts a new run."""

SLEW_ERROR_ARCSEC = TunedParameter(
    name="wayfinding.slew_error_arcsec",
    default=120.0,
    unit="arcsec",
    description="A solve further off than this is a slew, not tracking.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.MOUNT}),
    register_entry="WAY-D123",
    allowed_range=(30.0, 600.0),
    minimum_sample=100,  # a sample is one solve after the settling solve of a run
)
"""A solve further off than this is a slew, not tracking."""

ASSUMED_CADENCE_SECONDS = TunedParameter(
    name="wayfinding.assumed_cadence_seconds",
    default=5.0,
    unit="s",
    description="Spacing assumed between solves that carry no time.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.MOUNT}),
    register_entry="WAY-D123",
    allowed_range=(1.0, 300.0),
    minimum_sample=100,  # a sample is one pause between neighboring solves
)
"""Spacing assumed between solves that carry no time."""

DRIFT_SIGNIFICANCE_SIGMAS = TunedParameter(
    name="wayfinding.drift_significance_sigmas",
    default=3.0,
    unit="standard errors",
    description="A fitted drift counts only when it stands this many standard errors from zero.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="WAY-D123",
)
"""A fitted drift counts only when this many standard errors from zero.

It replaces a fixed shortest span (10 s): whether a drift shows depends on the
scatter of the solves and how many there are, which the standard error
measures. 3 standard errors is the significance used for drift elsewhere
(`stacking.drift_significance`).
"""


def mean_position_deg(positions: list[tuple[float, float]]) -> tuple[float | None, float | None]:
    """Return the average sky position, wrapping right ascension at 0/360.

    Parameters
    ----------
    positions : `list` [`tuple` [`float`, `float`]]
        Right ascension and declination pairs, in degrees.

    Returns
    -------
    ra_deg, dec_deg : `float` or `None`
        The circular mean of right ascension (0 to 360) and the plain mean
        of declination, or `None` for an empty list.
    """
    if not positions:
        return None, None
    sin_sum = sum(math.sin(math.radians(ra)) for ra, _ in positions)
    cos_sum = sum(math.cos(math.radians(ra)) for ra, _ in positions)
    ra_deg = math.degrees(math.atan2(sin_sum, cos_sum)) % 360.0
    dec_deg = sum(dec for _, dec in positions) / len(positions)
    return ra_deg, dec_deg


def _total_error(attempt: AlignmentAttempt) -> float:
    """Return a solve's pointing error, from its offsets if not recorded.

    Parameters
    ----------
    attempt : `AlignmentAttempt`
        One solve.

    Returns
    -------
    error_arcsec : `float`
        The pointing error in arcseconds.
    """
    if attempt.pointing_error_arcsec is not None:
        return attempt.pointing_error_arcsec
    return math.hypot(attempt.delta_ra_arcsec or 0.0, attempt.delta_dec_arcsec or 0.0)


def _separation_deg(ra1: float, dec1: float, ra2: float, dec2: float) -> float:
    """Return the small-angle distance between two sky positions.

    Parameters
    ----------
    ra1, dec1 : `float`
        The first position, in degrees.
    ra2, dec2 : `float`
        The second position, in degrees.

    Returns
    -------
    distance_deg : `float`
        The distance in degrees. The RA difference is wrapped to
        -180..180 degrees and scaled by the cosine of `dec2`.
    """
    d_ra = (ra1 - ra2 + 180.0) % 360.0 - 180.0
    return math.hypot(d_ra * math.cos(math.radians(dec2)), dec1 - dec2)


def _usable(attempts: list[AlignmentAttempt]) -> list[AlignmentAttempt]:
    """Keep measured solves with a position, drop repeats, and sort by time.

    Parameters
    ----------
    attempts : `list` [`AlignmentAttempt`]
        Solves in any order.

    Returns
    -------
    usable : `list` [`AlignmentAttempt`]
        Solves with RA, declination and a known error, each time-and-target
        pair once, oldest first. Solves without a time sort first.
    """
    seen: set[tuple[object, ...]] = set()
    usable = []
    for attempt in attempts:
        if attempt.ra is None or attempt.dec is None or math.isnan(attempt.ra) or math.isnan(attempt.dec):
            continue
        # A sync whose error was never read is not a zero error.
        if attempt.pointing_error is None and attempt.delta_ra_arcsec is None:
            continue
        key: tuple[object, ...] = (
            (attempt.timestamp, attempt.target_name or "")
            if attempt.timestamp is not None
            else (attempt.ra, attempt.dec)
        )
        if key in seen:
            continue
        seen.add(key)
        usable.append(attempt)
    usable.sort(key=lambda attempt: attempt.timestamp or 0.0)
    return usable


def _group_by_target(attempts: list[AlignmentAttempt]) -> list[list[AlignmentAttempt]]:
    """Split time-ordered solves into one group per target.

    Parameters
    ----------
    attempts : `list` [`AlignmentAttempt`]
        Usable solves, oldest first.

    Returns
    -------
    groups : `list` [`list` [`AlignmentAttempt`]]
        One list per target, in the order the targets first appear.
    """
    groups: dict[str, list[AlignmentAttempt]] = {}
    for attempt in attempts:
        key = (attempt.target_name or "").strip()
        if not key:
            ra, dec = attempt.ra % 360.0, attempt.dec
            nearest, nearest_distance = None, resolve_parameter(SAME_TARGET_RADIUS_DEG).value
            for existing_key, group in groups.items():
                distance = _separation_deg(ra, dec, group[0].ra % 360.0, group[0].dec)
                if distance < nearest_distance:
                    nearest, nearest_distance = existing_key, distance
            key = nearest or f"Target_{attempt.ra:.2f}_{attempt.dec:.2f}"
        groups.setdefault(key, []).append(attempt)
    return list(groups.values())


def _split_runs(
    attempts: list[AlignmentAttempt], elsewhere: Sequence[float] = ()
) -> list[list[AlignmentAttempt]]:
    """Split one target's solves into runs: one for each visit to it.

    Parameters
    ----------
    attempts : `list` [`AlignmentAttempt`]
        One target's solves, oldest first. Must not be empty.
    elsewhere : `~collections.abc.Sequence` [`float`], optional
        When the telescope was on another target, oldest first.

    Returns
    -------
    runs : `list` [`list` [`AlignmentAttempt`]]
        The runs, oldest first. A new one starts after a visit to another
        target, and after a gap of more than two hours.
    """
    longest_gap = resolve_parameter(RUN_GAP_SECONDS).value
    runs = [[attempts[0]]]
    for previous, current in itertools.pairwise(attempts):
        start_new = False
        if previous.timestamp is not None and current.timestamp is not None:
            between = bisect.bisect_right(elsewhere, previous.timestamp)
            start_new = current.timestamp - previous.timestamp > longest_gap or (
                between < len(elsewhere) and elsewhere[between] < current.timestamp
            )
        if start_new:
            runs.append([current])
        else:
            runs[-1].append(current)
    return runs


def _jitter(runs: list[list[AlignmentAttempt]]) -> tuple[float, float, float]:
    """Pool the scatter around each run's mean offset over all runs.

    The scatter is a sample standard deviation about each run's own mean
    (not about zero), pooled over the runs. Each run's mean uses up one
    degree of freedom, so the sum of squares is divided by the number of
    frames minus the number of runs used, not by the number of frames.

    Parameters
    ----------
    runs : `list` [`list` [`AlignmentAttempt`]]
        Tracking runs of one target.

    Returns
    -------
    elapsed_s, rms_ra, rms_dec : `float`
        Time spent across runs of two or more solves, and the pooled
        scatter in RA and declination, in arcseconds. "RMS" here is about
        each run's own mean offset (a sample standard deviation), not about
        zero, so a steady pointing offset does not count.
    """
    elapsed = 0.0
    sum_var_ra = sum_var_dec = 0.0
    frames = 0
    runs_used = 0
    for run in runs:
        if len(run) < 2:
            continue
        start, end = run[0].timestamp or 0.0, run[-1].timestamp or 0.0
        elapsed += (
            end - start if end >= start else (len(run) - 1) * resolve_parameter(ASSUMED_CADENCE_SECONDS).value
        )
        settled = run[1:] if len(run) >= 3 else run
        count = len(settled)
        mean_ra = sum(a.delta_ra_arcsec or 0.0 for a in settled) / count
        mean_dec = sum(a.delta_dec_arcsec or 0.0 for a in settled) / count
        sum_var_ra += sum(((a.delta_ra_arcsec or 0.0) - mean_ra) ** 2 for a in settled)
        sum_var_dec += sum(((a.delta_dec_arcsec or 0.0) - mean_dec) ** 2 for a in settled)
        frames += count
        runs_used += 1
    # Every used run has at least two frames, so this is at least runs_used.
    degrees_of_freedom = frames - runs_used
    if degrees_of_freedom <= 0:
        return elapsed, 0.0, 0.0
    return elapsed, math.sqrt(sum_var_ra / degrees_of_freedom), math.sqrt(sum_var_dec / degrees_of_freedom)


def drift_rates(
    times_s: Sequence[float], ra_offsets: Sequence[float], dec_offsets: Sequence[float]
) -> tuple[float, float]:
    """Fit lines to the offsets against time, keeping real drifts only.

    Parameters
    ----------
    times_s : `~collections.abc.Sequence` [`float`]
        When each offset was measured, in seconds.
    ra_offsets, dec_offsets : `~collections.abc.Sequence` [`float`]
        The offsets in arcseconds.

    Returns
    -------
    drift_ra, drift_dec : `float`
        The slopes in arcseconds per minute, each 0 when it is within
        `DRIFT_SIGNIFICANCE_SIGMAS` standard errors of zero or cannot be
        fitted (fewer than three points).
    """
    sigmas = float(resolve_parameter(DRIFT_SIGNIFICANCE_SIGMAS).value)
    minutes = [time_s / 60.0 for time_s in times_s]
    return significant_slope(minutes, ra_offsets, sigmas), significant_slope(minutes, dec_offsets, sigmas)


def _summarize(group: list[AlignmentAttempt], index: int, elsewhere: Sequence[float]) -> Alignment:
    """Work out one target's statistics.

    Parameters
    ----------
    group : `list` [`AlignmentAttempt`]
        The target's solves, oldest first.
    index : `int`
        The group's position, used in its id and in names for unnamed targets.
    elsewhere : `~collections.abc.Sequence` [`float`]
        When the telescope was on another target, oldest first.

    Returns
    -------
    session : `Alignment`
        The target's summary.
    """
    first, last = group[0], group[-1]
    fallback_name = f"Target Session #{index + 1}" if len(group) > 1 else f"Sync #{index + 1}"
    mean_ra, mean_dec = mean_position_deg([(a.ra, a.dec) for a in group])

    slew_error = resolve_parameter(SLEW_ERROR_ARCSEC).value
    tracking = [a for a in group if a.status != "warning" and _total_error(a) <= slew_error]
    elapsed, rms_ra, rms_dec = _jitter(_split_runs(tracking or group, elsewhere))
    if elapsed <= 0:
        elapsed = (len(group) - 1) * resolve_parameter(ASSUMED_CADENCE_SECONDS).value

    t0 = first.timestamp or 0.0
    points = []
    for position, attempt in enumerate(group):
        timestamp = (
            attempt.timestamp
            if attempt.timestamp is not None
            else t0 + position * resolve_parameter(ASSUMED_CADENCE_SECONDS).value
        )
        points.append(
            AlignmentTrackPoint(
                elapsed_s=timestamp - t0,
                delta_ra_arcsec=attempt.delta_ra_arcsec or 0.0,
                delta_dec_arcsec=attempt.delta_dec_arcsec or 0.0,
                total_error_arcsec=_total_error(attempt),
                timestamp=timestamp,
            )
        )
    drift_ra, drift_dec = drift_rates(
        [point.elapsed_s for point in points],
        [point.delta_ra_arcsec for point in points],
        [point.delta_dec_arcsec for point in points],
    )

    return Alignment(
        id=f"session_cluster_{index}",
        target_name=first.target_name or fallback_name,
        mean_ra_deg=mean_ra,
        mean_dec_deg=mean_dec,
        frame_count=len(group),
        initial_error_arcsec=_total_error(first),
        rms_ra_arcsec=rms_ra,
        rms_dec_arcsec=rms_dec,
        rms_total_arcsec=math.hypot(rms_ra, rms_dec),
        drift_ra_arcsec_per_min=drift_ra,
        drift_dec_arcsec_per_min=drift_dec,
        start_time=first.timestamp,
        end_time=last.timestamp,
        elapsed_s=elapsed,
        time_series=points,
        attempts=group,
    )


def group_alignment_attempts(attempts: list[AlignmentAttempt]) -> list[Alignment]:
    """Group plate solves into one session per target, with statistics.

    Parameters
    ----------
    attempts : `list` [`AlignmentAttempt`]
        Solves in any order.

    Returns
    -------
    sessions : `list` [`Alignment`]
        One per target, in the order the targets were first solved. Empty
        when no solve has a position.
    """
    groups = _group_by_target(_usable(attempts))
    times = [[a.timestamp for a in group if a.timestamp is not None] for group in groups]
    return [
        _summarize(group, index, sorted(t for other, own in enumerate(times) if other != index for t in own))
        for index, group in enumerate(groups)
    ]
