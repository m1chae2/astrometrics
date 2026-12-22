"""Checks a period result against held-out data and against aliases.

A period search always finds a best period. The false-alarm probability says
how often noise would look this strong; it does not say that the pattern is
real, repeats, or is at the right period. Three checks ask more:

- **Hold-out.** Leave one night out, find the period again from the other
  nights, and see whether that period predicts the night that was left out.
  A pattern that is only a feature of the nights it was found from fails.
  Each night is tried in turn; most must agree.
- **Alias.** Observing once a night puts echoes of every signal at the
  frequency of the nightly schedule above and below it. If an echo is nearly as
  strong as the best peak, the period cannot be told from its alias.
- **Dips.** For a repeating dip, the hold-out predicts when the dips fall in
  the left-out night from the other nights' period and epoch, and looks for
  them there.

Each check returns a `GateResult`: ``passed``, ``failed`` or ``not_checked``
(too few nights, or no held-out night could test the prediction).
`apply_verdict_checks` then combines them with the rule decided for the
audit: a failed check lowers the verdict one level; a check that could not run
does not lower it and marks the result unconfirmed.
"""

import math
from collections.abc import Sequence

import numpy as np
from astropy.timeseries import LombScargle

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.light_curve import Periodogram, TransitCandidate
from astrometricslib.models.quality.gate_result import (
    GateResult,
    GateStatus,
    failed_gate,
    passed_gate,
    unchecked_gate,
)
from astrometricslib.models.tuned_parameter import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.photometry.processing.periodicity_search import (
    VERDICT_DETECTED,
    VERDICT_NOT_DETECTED,
    VERDICT_POSSIBLE,
    box_search,
)

HOLDOUT_GATE_NAME = "holdout_nights"
ALIAS_GATE_NAME = "alias_ambiguity"

# A gap in the measurements longer than this separates one night from the next.
NIGHT_GAP_DAYS = TunedParameter(
    name="photometry.night_gap_days",
    default=0.25,
    unit="days",
    description="A gap in the measurements longer than this separates one night from the next.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-D34",
)

# The fewest nights a hold-out needs: one to leave out and two to find a period
# from, so that the training nights show a repeat at all.
MINIMUM_NIGHTS = TunedParameter(
    name="photometry.minimum_nights",
    default=3,
    unit="nights",
    description="Fewest nights a hold-out check needs: one to leave out and two to find a period from.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="PHO-D34",
)

# A night must have at least this many measurements to be left out, and the
# others together at least this many to find a period from.
MINIMUM_HELD_OUT_POINTS = TunedParameter(
    name="photometry.minimum_held_out_points",
    default=8,
    unit="points",
    description=(
        "Fewest measurements a night needs to be left out, and the other nights together need to "
        "find a period."
    ),
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="PHO-D34",
)
MINIMUM_TRAINING_POINTS = TunedParameter(
    name="photometry.minimum_training_points",
    default=15,
    unit="points",
    description="Fewest measurements the training nights need to find a period.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="PHO-D34",
)

# How much of the period the training search may range around the full-data
# period, as a fraction of the frequency. The search finds the best period
# near the full-data one; the check is whether it is the same period.
_FREQUENCY_WINDOW = TunedParameter(
    name="photometry.frequency_window",
    default=0.25,
    unit="fraction",
    description=(
        "How much of the period the training search may range around the full-data period, as a "
        "share of the frequency."
    ),
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-D23",
)

# The training search steps through frequency by at most 1/(5 T), where T is
# the span of the training nights. A periodogram peak is about 1/T wide, so
# this puts at least five samples across each peak. The step is set by T alone
# and is never made coarser to save time.
_SAMPLES_PER_PEAK = TunedParameter(
    name="photometry.period_checks.samples_per_peak",
    default=5,
    unit="samples",
    description="Samples across each periodogram peak in the training search.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-D23",
)

# The most frequencies the training search evaluates. A long span needs a fine
# step, so a wide window could need more points than this. The window then
# narrows around the full-data frequency instead of the step growing.
_MAXIMUM_WINDOW_POINTS = TunedParameter(
    name="photometry.maximum_window_points",
    default=20_000,
    unit="points",
    description="Most frequencies the training search evaluates.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-D23",
)

# A held-out night agrees when the model from the other nights predicts it
# better than a model of the same shape at a random phase does in all but this
# share of random phases (a one-sided 5% test).
_PERMUTATION_COUNT = TunedParameter(
    name="photometry.permutation_count",
    default=199,
    unit="permutations",
    description="Number of random phases a held-out night is compared with.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="PHO-D34",
)
_AGREEMENT_P_VALUE = TunedParameter(
    name="photometry.agreement_p_value",
    default=0.05,
    unit="probability",
    description=(
        "Share of random phases that may predict a held-out night as well as the model, for the "
        "night to agree."
    ),
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="PHO-D34",
)

# The share of testable nights that must agree.
_AGREEING_SHARE = TunedParameter(
    name="photometry.agreeing_share",
    default=0.5,
    unit="fraction",
    description="Share of testable nights that must agree.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-D19",
)

# A dip is called seen in a held-out night when its depth is at least this many
# standard errors, and it needs this many points inside the predicted dips.
_DIP_Z_SCORE = TunedParameter(
    name="photometry.dip_z_score",
    default=2.0,
    unit="sigma",
    description="Depth, in standard errors, at which a dip counts as seen in a held-out night.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="PHO-D34",
)
_MINIMUM_POINTS_IN_DIP = TunedParameter(
    name="photometry.minimum_points_in_dip",
    default=3,
    unit="points",
    description="Fewest points inside the predicted dips for a night to be tested.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="PHO-D34",
)

# An alias counts as a rival when its power is at least this share of the best
# peak's, and the window (the schedule's own response) has a peak at least this
# share of its strongest at the frequency offset.
_RIVAL_ALIAS_POWER_SHARE = TunedParameter(
    name="photometry.rival_alias_power_share",
    default=0.9,
    unit="fraction",
    description="Share of the best peak's power at which an alias counts as a rival.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-D19",
)
_SIGNIFICANT_WINDOW_PEAK_SHARE = TunedParameter(
    name="photometry.significant_window_peak_share",
    default=0.5,
    unit="fraction",
    description="Share of the window's strongest peak at which a window peak counts as significant.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-D19",
)

# How many of the schedule's strongest frequencies are tried as alias offsets.
_WINDOW_PEAKS_TRIED = TunedParameter(
    name="photometry.window_peaks_tried",
    default=3,
    unit="peaks",
    description="How many of the schedule's strongest frequencies are tried as alias offsets.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-D19",
)

_VERDICT_ORDER = (VERDICT_NOT_DETECTED, VERDICT_POSSIBLE, VERDICT_DETECTED)


def window_power(time_days: np.ndarray, frequency_per_day: np.ndarray) -> np.ndarray:
    """Find the window function of a set of observing times.

    The window function is the Lomb-Scargle power of a constant signal
    sampled at the observing times. It lives here, beside the alias check
    that uses it, and `observing_window` re-exports it for the run-wide
    question, so there is one definition.

    Parameters
    ----------
    time_days : `numpy.ndarray`
        The observing times, in days.
    frequency_per_day : `numpy.ndarray`
        The frequencies to evaluate, in cycles per day.

    Returns
    -------
    power : `numpy.ndarray`
        The Lomb-Scargle power of a constant signal sampled at these times,
        without removing the mean, from 0 to 1.
    """
    times = np.asarray(time_days, dtype=float)
    return LombScargle(times, np.ones_like(times), fit_mean=False, center_data=False).power(
        np.asarray(frequency_per_day, dtype=float)
    )


def split_into_nights(time_days: np.ndarray, gap_days: float | None = None) -> list[np.ndarray]:
    """Group measurement indices into nights.

    Parameters
    ----------
    time_days : `numpy.ndarray`
        The measurement times, in days.
    gap_days : `float`, optional
        The gap that separates two nights.

    Returns
    -------
    nights : `list` [`numpy.ndarray`]
        The indices of each night's measurements, in time order.
    """
    if gap_days is None:
        gap_days = resolve(NIGHT_GAP_DAYS).value
    order = np.argsort(time_days)
    if order.size == 0:
        return []
    breaks = np.where(np.diff(time_days[order]) > gap_days)[0] + 1
    return [group for group in np.split(order, breaks) if group.size]


def _harmonic_model(time_days: np.ndarray, flux: np.ndarray, period_days: float) -> tuple[np.ndarray, float]:
    """Fit a mean and one sinusoid of a fixed period.

    Returns
    -------
    coefficients, mean : `tuple` [`numpy.ndarray`, `float`]
        The sine and cosine amplitudes, and the mean level.
    """
    phase = 2.0 * math.pi * time_days / period_days
    design = np.column_stack([np.ones_like(time_days), np.sin(phase), np.cos(phase)])
    solution, *_ = np.linalg.lstsq(design, flux, rcond=None)
    return solution[1:], float(solution[0])


def _skill(
    held_t: np.ndarray, held_f: np.ndarray, period: float, coefficients: np.ndarray, mean: float, shift: float
) -> float:
    """Score a sinusoid's prediction of a held-out night.

    Returns
    -------
    skill : `float`
        One minus the model's squared error over the squared error of the
        training mean; above zero is better than predicting the mean.
    """
    phase = 2.0 * math.pi * held_t / period + shift
    predicted = mean + coefficients[0] * np.sin(phase) + coefficients[1] * np.cos(phase)
    error_mean = float(np.sum((held_f - mean) ** 2))
    return 1.0 - float(np.sum((held_f - predicted) ** 2)) / error_mean if error_mean > 0 else 0.0


def _training_frequency_window(span_days: float, centre: float) -> np.ndarray:
    """Build the frequencies the training search tries.

    The step is 1/(`_SAMPLES_PER_PEAK` x span), so each periodogram peak
    (about 1/span wide) gets several samples however long the span is. The
    window is `_FREQUENCY_WINDOW` of the frequency either side of `centre`.
    If that needs more than `_MAXIMUM_WINDOW_POINTS` points, the window
    shrinks around `centre` and the step stays the same.

    Parameters
    ----------
    span_days : `float`
        Time from the first to the last training measurement, in days.
    centre : `float`
        The frequency (one over the full-data period), in cycles per day.

    Returns
    -------
    frequency : `numpy.ndarray`
        Evenly spaced frequencies centred on `centre`, with at most
        `_MAXIMUM_WINDOW_POINTS` points.
    """
    samples_per_peak = resolve(_SAMPLES_PER_PEAK).value
    maximum_window_points = resolve(_MAXIMUM_WINDOW_POINTS).value
    frequency_window = resolve(_FREQUENCY_WINDOW).value
    step = 1.0 / (samples_per_peak * span_days)
    half_points = min(math.ceil(frequency_window * centre / step), (maximum_window_points - 1) // 2)
    return centre + step * np.arange(-half_points, half_points + 1)


def _train_cycle_period(train_t: np.ndarray, train_f: np.ndarray, period_days: float) -> float | None:
    """Find the best period near the full-data one from the training nights.

    Parameters
    ----------
    train_t : `numpy.ndarray`
        The training measurement times, in days.
    train_f : `numpy.ndarray`
        The training brightness.
    period_days : `float`
        The period found from all the data.

    Returns
    -------
    period : `float` or `None`
        The strongest period within the frequency window, or `None` if the
        training span is too short to resolve it.
    """
    span = float(train_t.max() - train_t.min())
    if span <= 0:
        return None
    frequency = _training_frequency_window(span, 1.0 / period_days)
    power = LombScargle(train_t, train_f).power(frequency, assume_regular_frequency=True)
    return float(1.0 / frequency[int(np.argmax(power))])


def holdout_cycle(time_days: np.ndarray, flux: np.ndarray, period_days: float, seed: int = 0) -> GateResult:
    """Leave each night out and test whether the others predict it.

    Parameters
    ----------
    time_days : `numpy.ndarray`
        The measurement times, in days.
    flux : `numpy.ndarray`
        The brightness.
    period_days : `float`
        The period found from all the data.
    seed : `int`, optional
        Seed for the random phases of the comparison.

    Returns
    -------
    gate : `GateResult`
        ``not_checked`` with fewer than `MINIMUM_NIGHTS` nights or when no
        night can be tested; ``passed`` when more than half the testable nights
        agree; otherwise ``failed``.
    """
    agreeing_share = resolve(_AGREEING_SHARE).value
    minimum_nights = resolve(MINIMUM_NIGHTS).value
    agreement_p_value = resolve(_AGREEMENT_P_VALUE).value
    minimum_held_out_points = resolve(MINIMUM_HELD_OUT_POINTS).value
    minimum_training_points = resolve(MINIMUM_TRAINING_POINTS).value
    permutation_count = resolve(_PERMUTATION_COUNT).value
    time_days = np.asarray(time_days, dtype=float)
    flux = np.asarray(flux, dtype=float)
    source = f"each night left out in turn; more than {agreeing_share:.0%} must agree (5% level)"
    nights = split_into_nights(time_days)
    if len(nights) < minimum_nights:
        return unchecked_gate(
            HOLDOUT_GATE_NAME,
            f"only {len(nights)} night(s); {minimum_nights} are needed to leave one out",
            source,
        )
    generator = np.random.default_rng(seed)
    tested = agreed = 0
    for held in nights:
        training_index = np.concatenate([night for night in nights if night is not held])
        if held.size < minimum_held_out_points or training_index.size < minimum_training_points:
            continue
        train_t, train_f = time_days[training_index], flux[training_index]
        found = _train_cycle_period(train_t, train_f, period_days)
        if found is None:
            continue
        tested += 1
        # The other nights must find the same period, to within their own
        # frequency resolution (one over their span).
        if abs(1.0 / found - 1.0 / period_days) > 1.0 / float(train_t.max() - train_t.min()):
            continue
        coefficients, mean = _harmonic_model(train_t, train_f, found)
        observed = _skill(time_days[held], flux[held], found, coefficients, mean, 0.0)
        if observed <= 0.0:
            continue
        random_skills = [
            _skill(
                time_days[held], flux[held], found, coefficients, mean, generator.uniform(0.0, 2.0 * math.pi)
            )
            for _ in range(permutation_count)
        ]
        p_value = (1 + sum(skill >= observed for skill in random_skills)) / (1 + permutation_count)
        agreed += p_value <= agreement_p_value
    if tested < 2:
        return unchecked_gate(
            HOLDOUT_GATE_NAME,
            "fewer than two nights had enough measurements to be left out and tested",
            source,
        )
    share = agreed / tested
    if share > agreeing_share:
        return passed_gate(
            HOLDOUT_GATE_NAME, share, agreeing_share, source, f"{agreed} of {tested} nights agree"
        )
    return failed_gate(
        HOLDOUT_GATE_NAME,
        f"the other nights predict only {agreed} of {tested} left-out nights, so the pattern "
        "may be a feature of the nights it was found from",
        share,
        agreeing_share,
        source,
    )


def holdout_transit(
    time_days: np.ndarray, flux: np.ndarray, period_days: float, shuffle_count: int = 1
) -> GateResult:
    """Leave each night out and look for the dips the others predict in it.

    Parameters
    ----------
    time_days : `numpy.ndarray`
        The measurement times, in days.
    flux : `numpy.ndarray`
        The brightness.
    period_days : `float`
        The period found from all the data.
    shuffle_count : `int`, optional
        Noise-only versions for the training searches. They only need the
        best period, epoch and duration, not a false-alarm probability, so
        one is enough and the search is much faster.

    Returns
    -------
    gate : `GateResult`
        ``not_checked`` with fewer than `MINIMUM_NIGHTS` nights or when no
        left-out night has the predicted dips in it; ``passed`` when more than
        half the nights that do show them; otherwise ``failed``.
    """
    dip_z_score = resolve(_DIP_Z_SCORE).value
    minimum_nights = resolve(MINIMUM_NIGHTS).value
    minimum_held_out_points = resolve(MINIMUM_HELD_OUT_POINTS).value
    minimum_training_points = resolve(MINIMUM_TRAINING_POINTS).value
    minimum_points_in_dip = resolve(_MINIMUM_POINTS_IN_DIP).value
    agreeing_share = resolve(_AGREEING_SHARE).value
    time_days = np.asarray(time_days, dtype=float)
    flux = np.asarray(flux, dtype=float)
    source = f"dips predicted from the other nights seen at {dip_z_score:g} standard errors in most nights"
    nights = split_into_nights(time_days)
    if len(nights) < minimum_nights:
        return unchecked_gate(
            HOLDOUT_GATE_NAME,
            f"only {len(nights)} night(s); {minimum_nights} are needed to leave one out",
            source,
        )
    tested = seen = 0
    for held in nights:
        training_index = np.concatenate([night for night in nights if night is not held])
        if held.size < minimum_held_out_points or training_index.size < minimum_training_points:
            continue
        trained = box_search(time_days[training_index], flux[training_index], shuffle_count=shuffle_count)
        if not trained.period_days or abs(trained.period_days - period_days) > period_days**2 / float(
            time_days[training_index].max() - time_days[training_index].min()
        ):
            continue
        held_t, held_f = time_days[held], flux[held] / np.median(flux)
        half_duration = trained.transit_duration_hours / 48.0
        offset = (
            held_t - trained.epoch_t0 + 0.5 * trained.period_days
        ) % trained.period_days - 0.5 * trained.period_days
        in_dip = np.abs(offset) <= half_duration
        if in_dip.sum() < minimum_points_in_dip or (~in_dip).sum() < minimum_held_out_points:
            continue
        tested += 1
        depth = float(np.mean(held_f[~in_dip]) - np.mean(held_f[in_dip]))
        scatter = float(np.std(held_f[~in_dip])) or 1e-12
        standard_error = scatter * math.sqrt(1.0 / in_dip.sum() + 1.0 / (~in_dip).sum())
        seen += depth / standard_error >= dip_z_score
    if tested == 0:
        return unchecked_gate(
            HOLDOUT_GATE_NAME,
            "no left-out night had the predicted dips falling in it, so none could test them",
            source,
        )
    share = seen / tested
    if share > agreeing_share:
        return passed_gate(
            HOLDOUT_GATE_NAME, share, agreeing_share, source, f"dips seen in {seen} of {tested} nights"
        )
    return failed_gate(
        HOLDOUT_GATE_NAME,
        f"the dips predicted from the other nights are seen in only {seen} of {tested} left-out nights",
        share,
        agreeing_share,
        source,
    )


def alias_check(time_days: np.ndarray, flux: np.ndarray, period_days: float) -> GateResult:
    """Say whether the period could be an alias of the observing schedule.

    The length of the nights limits this check. A night of 4 hours cannot
    separate two frequencies that differ by one cycle a day, so an alias
    counts as a rival only when it is nearly as strong as the best peak.

    Parameters
    ----------
    time_days : `numpy.ndarray`
        The measurement times, in days.
    flux : `numpy.ndarray`
        The brightness.
    period_days : `float`
        The period found from all the data.

    Returns
    -------
    gate : `GateResult`
        ``failed`` when an alias of the schedule has nearly as much power as
        the best peak; ``passed`` when none does; ``not_checked`` when the
        data have no repeating schedule (a single night).
    """
    rival_alias_power_share = resolve(_RIVAL_ALIAS_POWER_SHARE).value
    significant_window_peak_share = resolve(_SIGNIFICANT_WINDOW_PEAK_SHARE).value
    window_peaks_tried = resolve(_WINDOW_PEAKS_TRIED).value
    time_days = np.asarray(time_days, dtype=float)
    flux = np.asarray(flux, dtype=float)
    source = f"no alias of the schedule at {rival_alias_power_share:.0%} or more of the best peak's power"
    if len(split_into_nights(time_days)) < 2:
        return unchecked_gate(ALIAS_GATE_NAME, "a single night has no schedule to alias against", source)
    span = float(time_days.max() - time_days.min())
    best = 1.0 / period_days
    frequency = np.linspace(max(best * 0.2, 1.0 / span), best * 1.8, 6000)
    power = LombScargle(time_days, flux).power(frequency)
    window = window_power(time_days, frequency)
    best_power = float(np.interp(best, frequency, power))
    resolution = 1.0 / span
    strongest = float(window.max()) or 1.0
    candidates = [
        index
        for index in range(1, len(window) - 1)
        if window[index] >= window[index - 1]
        and window[index] >= window[index + 1]
        and window[index] >= significant_window_peak_share * strongest
        and frequency[index] > 2.0 * resolution
    ]
    offsets = sorted(
        (frequency[index] for index in candidates), key=lambda f: -float(np.interp(f, frequency, window))
    )
    for offset in offsets[:window_peaks_tried]:
        for sign in (-1.0, 1.0):
            alias = best + sign * offset
            if alias <= 0 or alias < frequency[0] or alias > frequency[-1]:
                continue
            near = (frequency >= alias - resolution) & (frequency <= alias + resolution)
            ratio = float(power[near].max()) / best_power if best_power > 0 else 0.0
            if ratio >= rival_alias_power_share:
                return failed_gate(
                    ALIAS_GATE_NAME,
                    f"a period of {1.0 / alias:.4g} d fits {ratio:.0%} as well as {period_days:.4g} d: "
                    "the two differ by the observing schedule's own frequency, so they cannot be told apart",
                    ratio,
                    rival_alias_power_share,
                    source,
                )
    return passed_gate(ALIAS_GATE_NAME, limit=rival_alias_power_share, limit_source=source)


def apply_verdict_checks(
    result: Periodogram | TransitCandidate | None, time_days: np.ndarray, flux: np.ndarray
) -> None:
    """Run the checks on a result and combine them into its verdict, in place.

    The rule: each failed check lowers the verdict one level (detected to
    possible, possible to not detected). A check that could not run lowers
    nothing and marks the result unconfirmed. Results that are not
    "detected" or "possible" are left as they are.

    Parameters
    ----------
    result : `Periodogram`, `TransitCandidate` or `None`
        The search result to check.
    time_days : `numpy.ndarray`
        The light curve's times, in days.
    flux : `numpy.ndarray`
        The light curve's brightness.
    """
    if result is None or result.verdict not in (VERDICT_DETECTED, VERDICT_POSSIBLE):
        return
    if isinstance(result, TransitCandidate):
        period = result.period_days
        checks = [holdout_transit(time_days, flux, period)]
    else:
        period = result.best_period_days
        checks = [holdout_cycle(time_days, flux, period), alias_check(time_days, flux, period)]
    result.verdict_checks = checks
    result.unconfirmed = any(check.status is GateStatus.NOT_CHECKED for check in checks)
    failed = [check for check in checks if check.status is GateStatus.FAILED]
    if not failed:
        return
    if not result.uncorrected_verdict:
        result.uncorrected_verdict = result.verdict
    level = max(0, _VERDICT_ORDER.index(result.verdict) - len(failed))
    result.verdict = _VERDICT_ORDER[level]
    reasons = " ".join(check.detail for check in failed)
    result.notes = [*result.notes, reasons]


def count_failed_checks(results: Sequence[Periodogram | TransitCandidate | None]) -> int:
    """Count the failed checks across several results.

    Returns
    -------
    count : `int`
        The number of failed verdict checks.
    """
    return sum(
        1
        for result in results
        if result is not None
        for check in result.verdict_checks
        if check.status is GateStatus.FAILED
    )
