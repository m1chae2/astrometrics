"""Purpose: Read the fit's measurements through the libraries' public API.

Description: `collect_measurements` asks a `Wayfinder` (opened on the
simulator world's library copy) for what the recorded nights say about the
equipment, and returns plain `Candidate` records. Every candidate names the
public call and parameters that produced it, the nights it rests on, a source
kind from the fallback order (newest real record, history fit, envelope,
default), and a date. Nothing is stored and the library is not written
(the calls are reads, which record no job).

The fallback order is, from best to worst: the newest real record, a fit to
the recorded history, the performance envelope, then the simulator's own
default. A row may offer several candidates; `simulator.fit.fitting` takes the
first one in that order that has data.

A failed or empty call is a status, not an error: it adds a note and no
candidate, and the row falls back one step.

Each step's findings can be given back from an earlier start
(`simulator.fit.saved`), so the recorded nights are read again only after a
change, and the sky rate once in a night.

Read this file with the library's guiding vocabulary in mind: a run is one
stretch of guiding, a night is an observing night, and every length is in
arcseconds on the sky unless a name says otherwise.
"""

import functools
import logging
import math
import statistics
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from wayfindinglib import Wayfinder

LOGGER = logging.getLogger(__name__)

__all__ = [
    "SOURCE_ORDER",
    "Candidate",
    "Measurements",
    "SourceKind",
    "collect_measurements",
]

SourceKind = Literal["newest real record", "history fit", "performance envelope", "simulator default"]
#: The fallback order, best first.
SOURCE_ORDER: tuple[SourceKind, ...] = (
    "newest real record",
    "history fit",
    "performance envelope",
    "simulator default",
)
#: Sidereal hours per day of Universal Time, and Greenwich mean sidereal time
#: (hours) at 2000 January 1, 12:00 UT (the standard linear formula; error
#: well under a minute of time, which is enough to point at the meridian).
SIDEREAL_HOURS_PER_DAY = 24.06570982441908
SIDEREAL_HOURS_AT_J2000 = 18.697374558
#: Unix time of 2000 January 1, 12:00 UT.
J2000_EPOCH_SECONDS = 946_728_000.0
#: The fewest first attempts a go-to offset is fitted from.
GOTO_MINIMUM_ATTEMPTS = 5
#: A gap longer than this between two solves of one target starts a new
#: target session (the same rule as the library's grouping of attempts).
GOTO_SESSION_GAP_SECONDS = 7200.0
#: If the median offset is smaller than this fraction of the median error,
#: the errors scatter in direction and the systematic part is small.
GOTO_SYSTEMATIC_FRACTION = 0.5
#: The one step that depends on the time (see `simulator.fit.saved`).
SKY_RATE_STEP = "sky rate"
#: The fewest nights a median guide speed is taken from. With three, one odd
#: night cannot move the median (the library's rule for a usual speed).
MINIMUM_NIGHTS = 3
#: Declination from which a calibration's right ascension speed is not used:
#: dividing by its cosine makes the noise too large (the library's limit).
MAXIMUM_RA_RATE_DECLINATION_DEG = 60.0
#: A repeating error belongs to a gear, so its period must agree between runs.
#: Above this spread of the period (as a share of the period) the runs show no
#: consistent one, and none is simulated. A design estimate.
MAXIMUM_PERIOD_SCATTER_SHARE = 0.15
#: Calibrations whose note starts with this were made for a simulator, not
#: measured on the real mount.
SIMULATOR_NOTE_PREFIX = "Simulator"


@dataclass(frozen=True)
class Candidate:
    """One measurement that could set a row of the fit.

    Attributes
    ----------
    kind : `SourceKind`
        Where it ranks in the fallback order.
    values : `dict` [`str`, `float`]
        The measured numbers, named as the row's converter expects.
    call : `str`
        The public call that produced it.
    parameters : `dict`
        The call's parameters.
    nights : `list` [`str`]
        The observing nights it rests on (empty when the call does not say).
    note : `str`
        One plain sentence about the number, including its limits.
    date : `str` or `None`
        The date of the record or of the newest night it rests on.
    """

    kind: SourceKind
    values: dict[str, float]
    call: str
    parameters: dict[str, Any]
    nights: list[str]
    note: str
    date: str | None = None


@dataclass
class Measurements:
    """What the fit found for each row.

    Attributes
    ----------
    candidates : `dict` [`str`, `list` [`Candidate`]]
        For each row name, the candidates found, in any order.
    notes : `list` [`str`]
        Statuses: a call that failed, an empty answer, a refused reply.
    """

    candidates: dict[str, list[Candidate]] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def add(self, row: str, candidate: Candidate) -> None:
        """Add a candidate to a row.

        Parameters
        ----------
        row : `str`
            The row name.
        candidate : `Candidate`
            The measurement.
        """
        self.candidates.setdefault(row, []).append(candidate)

    def merge(self, other: Measurements) -> None:
        """Add everything another collection found, after what is here.

        Parameters
        ----------
        other : `Measurements`
            The findings to add.
        """
        for row, candidates in other.candidates.items():
            self.candidates.setdefault(row, []).extend(candidates)
        self.notes.extend(other.notes)


def _date(epoch_seconds: float | None) -> str | None:
    """Write an epoch time as a UTC date.

    Returns
    -------
    day : `str` or `None`
        ``YYYY-MM-DD``, or `None` for no time.
    """
    if epoch_seconds is None:
        return None
    return datetime.fromtimestamp(epoch_seconds, UTC).date().isoformat()


def _guard(measurements: Measurements, label: str, work: Callable[[], None]) -> bool:
    """Run one collection step; a failure becomes a note.

    Parameters
    ----------
    measurements : `Measurements`
        Receives the note.
    label : `str`
        The step's name.
    work : `~collections.abc.Callable`
        The step.

    Returns
    -------
    worked : `bool`
        `False` when the step failed.
    """
    # Here, because it loads the whole library and the exposure driver, which
    # imports this module only for its names, must start fast.
    from astrometricslib.exceptions import AstrometricsError

    try:
        work()
    except (AstrometricsError, OSError, ValueError, AttributeError, KeyError) as error:
        LOGGER.warning("Fit: %s was not available: %s", label, error)
        measurements.notes.append(f"{label}: {type(error).__name__}: {error}")
        return False
    return True


def _usual_guide_rate(runs: list[tuple[Any, str]]) -> Candidate | None:
    """Build the guide speed candidate from every accepted calibration.

    Only runs guided with the newest run's guide optics count. A log states
    the right ascension speed for where the telescope pointed, so it is
    divided by cos(declination) to give the mount's own speed. Each night
    gives one median per axis, so a night with many runs counts once, and the
    value is the median of the nights.

    Parameters
    ----------
    runs : `list` [`tuple` [`GuidingRun`, `str`]]
        The runs with an accepted calibration, with their nights, newest
        first.

    Returns
    -------
    candidate : `Candidate` or `None`
        The two speeds, or `None` when either rests on fewer than
        `MINIMUM_NIGHTS` nights.
    """
    if not runs:
        return None
    optics = (runs[0][0].focal_length_mm, runs[0][0].pixel_scale_arcsec_per_px)
    ra: dict[str, list[float]] = {}
    dec: dict[str, list[float]] = {}
    for run, night in runs:
        if (run.focal_length_mm, run.pixel_scale_arcsec_per_px) != optics:
            continue
        if run.dec_rate_arcsec_per_s:
            dec.setdefault(night, []).append(run.dec_rate_arcsec_per_s)
        declination = run.declination_deg
        if (
            run.ra_rate_arcsec_per_s
            and declination is not None
            and abs(declination) < MAXIMUM_RA_RATE_DECLINATION_DEG
        ):
            speed = run.ra_rate_arcsec_per_s / math.cos(math.radians(declination))
            ra.setdefault(night, []).append(speed)
    if min(len(ra), len(dec)) < MINIMUM_NIGHTS:
        return None

    def over_nights(values: dict[str, list[float]]) -> float:
        """Take the median of each night's median.

        Returns
        -------
        speed : `float`
            In arcseconds per second.
        """
        return statistics.median(statistics.median(speeds) for speeds in values.values())

    nights = sorted(set(ra) | set(dec))
    return Candidate(
        "history fit",
        {"ra_rate_arcsec_per_s": over_nights(ra), "dec_rate_arcsec_per_s": over_nights(dec)},
        "wayfinder.observatory.performance.query",
        {},
        nights,
        f"Median over nights of the accepted calibrations: right ascension ({len(ra)} nights, divided by "
        f"cos(dec)) and declination ({len(dec)} nights). Calibrations the library refuses are left out.",
        nights[-1],
    )


def _guide_rate(
    wayfinder: Wayfinder,
    measurements: Measurements,
    read_nights: Callable[[], list[Any]],
    read_mount_error: Callable[[], Any],
) -> None:
    """Collect the guide rate: the usual calibrated speed of every night.

    With too few nights it falls back to a saved calibration, then to the
    newest run's declination speed.

    Parameters
    ----------
    wayfinder : `Wayfinder`
        The entry point.
    measurements : `Measurements`
        Receives the candidates.
    read_nights : `~collections.abc.Callable`
        Gives every recorded night, newest first.
    read_mount_error : `~collections.abc.Callable`
        Gives the unguided mount error. The library leaves the runs of an
        impossible or unusual calibration out of it, so its runs are the
        accepted ones.
    """
    runs = sorted(
        ((run, night.night) for night in read_nights() for run in night.guiding_runs),
        key=lambda item: item[0].started_at,
        reverse=True,
    )
    accepted_ids = {run.run_id for run in read_mount_error().runs}
    accepted = [(run, night) for run, night in runs if run.id in accepted_ids]
    controller = _controller_candidate(runs)
    if controller is not None:
        measurements.add("guide_controller", controller)
    usual = _usual_guide_rate(accepted)
    if usual is not None:
        measurements.add("guide_rate", usual)
        return
    records = [
        record
        for record in wayfinder._internal.query_guider_calibrations()
        if not record.source_note.startswith(SIMULATOR_NOTE_PREFIX)
    ]
    if records:
        newest = records[-1]
        measurements.add(
            "guide_rate",
            Candidate(
                "newest real record",
                {"dec_rate_arcsec_per_s": newest.dec_rate_arcsec_per_s},
                "wayfinder._internal.query_guider_calibrations",
                {},
                [],
                f"Guider calibration {newest.id!r}: the mount's Dec guide speed.",
                _date(newest.calibrated_at.timestamp()),
            ),
        )
    for run, night in accepted or runs:
        if run.dec_rate_arcsec_per_s:
            measurements.add(
                "guide_rate",
                Candidate(
                    "history fit",
                    {"dec_rate_arcsec_per_s": run.dec_rate_arcsec_per_s},
                    "wayfinder.observatory.performance.query",
                    {},
                    [night],
                    "The Dec guide speed in the newest guiding run's log header (one night; too few "
                    "nights for a median).",
                    _date(run.started_at.timestamp()),
                ),
            )
            break


def _controller_candidate(runs: list[tuple[Any, str]]) -> Candidate | None:
    """Build the controller candidate from the newest PHD2 run that has one.

    Parameters
    ----------
    runs : `list` [`tuple` [`GuidingRun`, `str`]]
        Each guiding run with its night, newest first.

    Returns
    -------
    candidate : `Candidate` or `None`
        The settings of the newest run that was guided by PHD2 and gave an
        aggressiveness, or `None`.
    """
    for run, night in runs:
        if run.written_by_ekos or run.ra_aggressiveness is None:
            continue
        values: dict[str, float] = {"aggressiveness": float(run.ra_aggressiveness)}
        for key, value in (
            ("minimum_move", run.ra_minimum_move_px),
            ("hysteresis", run.ra_hysteresis),
            ("exposure_s", run.guide_exposure_s),
        ):
            if value is not None:
                values[key] = float(value)
        return Candidate(
            "newest real record",
            values,
            "wayfinder.observatory.performance.query",
            {},
            [night],
            "The guide controller settings in the newest PHD2 run's log header (right ascension axis).",
            _date(run.started_at.timestamp()),
        )
    return None


def _mount_error(measurements: Measurements, read_mount_error: Callable[[], Any]) -> None:
    """Collect the periodic error and the slow and random disturbance.

    Parameters
    ----------
    measurements : `Measurements`
        Receives the candidates.
    read_mount_error : `~collections.abc.Callable`
        Gives the unguided mount error.
    """
    result = read_mount_error()
    summary = result.summary
    nights = list(summary.nights_used)
    date = nights[-1] if nights else None
    call = "wayfinder._internal.measure_unguided_error"
    periodic = summary.periodic_error
    scatter = None if periodic is None else periodic.period_scatter_s
    if periodic is not None and (
        scatter is None or scatter > MAXIMUM_PERIOD_SCATTER_SHARE * periodic.period_s
    ):
        spread = "one run only" if scatter is None else f"their periods spread by {scatter:.0f} s"
        measurements.notes.append(
            f"Periodic error: the runs show no consistent one ({periodic.runs_used} runs fit about "
            f"{periodic.period_s:.0f} s, {spread}); none is simulated."
        )
    elif periodic is not None:
        measurements.add(
            "periodic_error",
            Candidate(
                "history fit",
                {
                    "amplitude_arcsec": periodic.amplitude_arcsec,
                    "period_s": periodic.period_s,
                },
                call,
                {},
                nights,
                f"Pooled over {periodic.runs_used} runs; zero to peak, on the sky. The phase cannot be set.",
                date,
            ),
        )
    if summary.ra is not None and summary.dec is not None:
        measurements.add(
            "guiding_disturbance",
            Candidate(
                "history fit",
                {
                    "ra_drift_arcsec_per_min": summary.ra.drift_median_arcsec_per_min,
                    "dec_drift_arcsec_per_min": summary.dec.drift_median_arcsec_per_min,
                    "ra_random_rms_arcsec": summary.ra.random_step_median_arcsec / math.sqrt(2.0),
                    "dec_random_rms_arcsec": summary.dec.random_step_median_arcsec / math.sqrt(2.0),
                },
                call,
                {},
                nights,
                "Median signed drift over the runs, and the frame-to-frame random part after the repeating "
                "error (the median step between frames divided by the square root of 2, the size of a "
                "jitter that is new every frame); the random terms include the guide star's measurement "
                "noise, so they are upper bounds.",
                date,
            ),
        )


def _backlash(wayfinder: Wayfinder, measurements: Measurements) -> None:
    """Collect the Dec backlash estimate.

    Parameters
    ----------
    wayfinder : `Wayfinder`
        The entry point.
    measurements : `Measurements`
        Receives the candidate.
    """
    analysis = wayfinder._internal.measure_spectrum()
    if analysis.dec_backlash_estimate_ms is None:
        measurements.notes.append(f"Dec backlash: no estimate ({analysis.message or 'no message'}).")
        return
    measurements.add(
        "dec_backlash",
        Candidate(
            "history fit",
            {"backlash_ms": analysis.dec_backlash_estimate_ms},
            "wayfinder._internal.measure_spectrum",
            {},
            [],
            "The Dec backlash estimate from the guiding spectrum analysis.",
            None,
        ),
    )


def _polar(wayfinder: Wayfinder, measurements: Measurements) -> None:
    """Collect the newest polar alignment record, as one measurement.

    Parameters
    ----------
    wayfinder : `Wayfinder`
        The entry point.
    measurements : `Measurements`
        Receives the candidate.
    """
    mount = wayfinder.observatory.get_status(parts=["mount"]).mount
    status = None if mount is None else mount.polar_alignment
    if status is None or status.total_error_arcsec is None:
        measurements.notes.append("Polar alignment: no stored run.")
        return
    measurements.add(
        "polar_error",
        Candidate(
            "newest real record",
            {"total_error_arcsec": status.total_error_arcsec},
            "wayfinder.observatory.get_status",
            {"parts": ["mount"]},
            [],
            "A single polar alignment measurement, not a trend.",
            _date(status.timestamp),
        ),
    )


def _median_absolute_deviation(values: list[float]) -> float:
    """Give the median absolute deviation of a list of numbers.

    Parameters
    ----------
    values : `list` [`float`]
        The numbers (not empty).

    Returns
    -------
    deviation : `float`
        The median of the distances from the median.
    """
    centre = statistics.median(values)
    return statistics.median(abs(value - centre) for value in values)


def _first_attempts(attempts: list[Any]) -> list[Any]:
    """Pick the first usable solve of each target session.

    A target session is one target's solves with no gap above
    `GOTO_SESSION_GAP_SECONDS`, so the same target on two nights counts
    twice. The first solve is the error before any correction.

    Parameters
    ----------
    attempts : `list`
        Alignment attempts with ``target_name``, ``timestamp``,
        ``delta_ra_arcsec``, ``delta_dec_arcsec`` and ``dec``.

    Returns
    -------
    first : `list`
        One attempt for each target session, in time order.
    """
    usable = [
        attempt
        for attempt in attempts
        if attempt.delta_ra_arcsec is not None
        and attempt.delta_dec_arcsec is not None
        and attempt.dec is not None
        and attempt.timestamp is not None
        and attempt.status != "failed"
    ]
    last_seen: dict[str, float] = {}
    first: list[Any] = []
    for attempt in sorted(usable, key=lambda item: item.timestamp):
        key = attempt.target_name or "unnamed"
        previous = last_seen.get(key)
        if previous is None or attempt.timestamp - previous > GOTO_SESSION_GAP_SECONDS:
            first.append(attempt)
        last_seen[key] = attempt.timestamp
    return first


def _mount_model(measurements: Measurements, read_nights: Callable[[], list[Any]]) -> None:
    """Collect the mount's constant go-to offset from first-frame errors.

    Reads every recorded plate solve (all nights), keeps the first solve of
    each target session (the error before any correction) and takes the
    median signed offset on each axis: the systematic part of the go-to
    error. ``delta_ra_arcsec`` is a distance on the sky (already scaled by
    cos(dec)), so it is divided by cos(dec) of the solve to get the offset
    in right ascension itself. The median absolute deviation, the count and
    the typical error size go into the note. With fewer than
    `GOTO_MINIMUM_ATTEMPTS` first solves it adds a note and no candidate.

    Parameters
    ----------
    measurements : `Measurements`
        Receives the candidate.
    read_nights : `~collections.abc.Callable`
        Gives every recorded night, newest first.
    """
    first = _first_attempts([
        attempt for night in read_nights() for alignment in night.alignments for attempt in alignment.attempts
    ])
    if len(first) < GOTO_MINIMUM_ATTEMPTS:
        measurements.notes.append(
            f"Go-to error: {len(first)} first attempts recorded; at least {GOTO_MINIMUM_ATTEMPTS} are needed."
        )
        return
    # Right ascension offset as an angle (arcsec): undo the record's cos(dec).
    ra_angle = [item.delta_ra_arcsec / max(math.cos(math.radians(item.dec)), 1e-3) for item in first]
    dec_offset = [item.delta_dec_arcsec for item in first]
    sky_ra = [item.delta_ra_arcsec for item in first]
    median_ra, median_dec = statistics.median(ra_angle), statistics.median(dec_offset)
    typical = statistics.median(math.hypot(a, b) for a, b in zip(sky_ra, dec_offset, strict=True))
    systematic = math.hypot(statistics.median(sky_ra), median_dec)
    note = (
        f"Median signed offset of {len(first)} first attempts (solved minus commanded): "
        f"{median_ra:.0f} arcsec in right ascension (MAD {_median_absolute_deviation(ra_angle):.0f}), "
        f"{median_dec:.0f} arcsec in declination (MAD {_median_absolute_deviation(dec_offset):.0f}); "
        f"the typical error is {typical:.0f} arcsec. The median is the middle of the simulated go-to "
        "offset, and the median absolute deviation sets its scatter (see simulator.goto_scatter)."
    )
    if systematic < GOTO_SYSTEMATIC_FRACTION * typical:
        note += " The systematic part is small next to the typical error: the errors scatter in direction."
    # From the time, because older records name no night.
    from astrometricslib.arguments import observing_night_id

    nights = sorted({observing_night_id(item.timestamp) for item in first})
    measurements.add(
        "mount_model",
        Candidate(
            "history fit",
            {
                "ra_angle_median_arcsec": median_ra,
                "dec_median_arcsec": median_dec,
                "ra_angle_mad_arcsec": _median_absolute_deviation(ra_angle),
                "dec_mad_arcsec": _median_absolute_deviation(dec_offset),
                "typical_error_arcsec": typical,
                "count": float(len(first)),
            },
            "wayfinder.observatory.performance.query",
            {},
            nights,
            note,
            nights[-1] if nights else None,
        ),
    )


def _limits(wayfinder: Wayfinder, measurements: Measurements) -> None:
    """Collect the usual star width of the equipment.

    Parameters
    ----------
    wayfinder : `Wayfinder`
        The entry point.
    measurements : `Measurements`
        Receives the candidate.
    """
    width_arcsec = wayfinder._internal.measure_star_width()
    if width_arcsec is None:
        measurements.notes.append("Star width: none measured yet for the active telescope and camera.")
        return
    measurements.add(
        "seeing",
        Candidate(
            "performance envelope",
            {"fwhm_arcsec": width_arcsec},
            "wayfinder._internal.measure_star_width",
            {},
            [],
            "The median measured star width (full width at half maximum) of the equipment's light "
            "frames; it includes guiding blur and focus error, so it is an upper bound on the seeing.",
            None,
        ),
    )


def meridian_ra_degrees(epoch_seconds: float, longitude_deg: float) -> float:
    """Give the right ascension on the site's meridian at a time.

    This is the local mean sidereal time, from the standard linear formula
    for Greenwich mean sidereal time plus the east longitude.

    Parameters
    ----------
    epoch_seconds : `float`
        The time, as Unix seconds.
    longitude_deg : `float`
        The site's longitude, degrees east (negative west).

    Returns
    -------
    ra_deg : `float`
        Right ascension, 0 to 360 degrees.
    """
    days = (epoch_seconds - J2000_EPOCH_SECONDS) / 86_400.0
    greenwich_hours = SIDEREAL_HOURS_AT_J2000 + SIDEREAL_HOURS_PER_DAY * days
    return (greenwich_hours * 15.0 + longitude_deg) % 360.0


def _sky(
    wayfinder: Wayfinder,
    measurements: Measurements,
    epoch_seconds: float,
    ra_deg: float,
    dec_deg: float,
    longitude_deg: float | None = None,
) -> None:
    """Collect the predicted sky rate at the pointing and time.

    When the pointing is below the horizon at that time and the site's
    longitude is known, the prediction is made on the meridian at the same
    declination instead (the simulator's sky glow is one number for the
    whole sky, so the height the target would have at its best is the fair
    choice). The note says so.

    Parameters
    ----------
    wayfinder : `Wayfinder`
        The entry point.
    measurements : `Measurements`
        Receives the candidate.
    epoch_seconds : `float`
        The time of the prediction.
    ra_deg, dec_deg : `float`
        The pointing.
    longitude_deg : `float`, optional
        The site's longitude, degrees east, for the meridian fallback.
    """
    moment = datetime.fromtimestamp(epoch_seconds, UTC)
    prediction = wayfinder._internal.predict_sky_rate(ra_deg, dec_deg, time=moment)
    moved = ""
    if prediction.sky_rate_adu_per_s_per_px is None and prediction.setting_key and longitude_deg is not None:
        ra_deg = meridian_ra_degrees(epoch_seconds, longitude_deg)
        prediction = wayfinder._internal.predict_sky_rate(ra_deg, dec_deg, time=moment)
        moved = " The target was below the horizon, so the rate is for its declination on the meridian."
    if prediction.sky_rate_adu_per_s_per_px is None:
        measurements.notes.append(f"Sky rate: {prediction.message}")
        return
    error = prediction.relative_error
    measurements.add(
        "sky_glow",
        Candidate(
            "history fit",
            {"sky_rate_adu_per_s_per_px": prediction.sky_rate_adu_per_s_per_px},
            "wayfinder._internal.predict_sky_rate",
            {"ra_deg": ra_deg, "dec_deg": dec_deg, "time": moment.isoformat()},
            [],
            f"Sky model fitted to {prediction.nights_used} nights"
            + (f", error {error:.0%} on unseen nights" if error is not None else "")
            + ("" if prediction.reliable else "; the Moon is up and the model has no Moon term")
            + "."
            + moved,
            None,
        ),
    )


def _focus(wayfinder: Wayfinder, measurements: Measurements) -> None:
    """Collect the focus temperature slope, with how good the fit is.

    Parameters
    ----------
    wayfinder : `Wayfinder`
        The entry point.
    measurements : `Measurements`
        Receives the candidate.
    """
    fit = wayfinder._internal.measure_focus_temperature()
    if fit.coefficient_steps_per_c is None:
        measurements.notes.append(f"Focus drift: {fit.message}")
        return
    measurements.add(
        "focus_drift",
        Candidate(
            "history fit",
            {"steps_per_c": fit.coefficient_steps_per_c},
            "wayfinder._internal.measure_focus_temperature",
            {},
            list(fit.nights_used),
            fit.message,
            fit.nights_used[-1] if fit.nights_used else None,
        ),
    )


def collect_measurements(
    wayfinder: Wayfinder,
    ra_deg: float,
    dec_deg: float,
    epoch_seconds: float | None = None,
    longitude_deg: float | None = None,
    saved: dict[str, Measurements] | None = None,
) -> Measurements:
    """Read every measurement the fit can use.

    Parameters
    ----------
    wayfinder : `Wayfinder`
        The entry point, opened on the simulator world's library copy.
    ra_deg, dec_deg : `float`
        Where the simulated telescope points (for the sky rate).
    epoch_seconds : `float`, optional
        The time of the sky rate prediction. Default: now.
    longitude_deg : `float`, optional
        The site's longitude, degrees east. With it, a pointing below the
        horizon is moved to the meridian for the sky rate.
    saved : `dict` [`str`, `Measurements`], optional
        What the steps found at an earlier start, by the step's name. A step
        that is in it does not run. The steps that ran without a failure are
        added to it.

    Returns
    -------
    measurements : `Measurements`
        The candidates found and the notes about what was missing.
    """
    moment = time.time() if epoch_seconds is None else epoch_seconds
    result = Measurements()
    known = {} if saved is None else saved

    @functools.cache
    def read_mount_error() -> Any:
        """Measure the unguided mount error once, for the steps that need it.

        Returns
        -------
        result : `UnguidedMountError`
            The library's answer.
        """
        return wayfinder._internal.measure_unguided_error()

    @functools.cache
    def read_nights() -> list[Any]:
        """Read every recorded night once, for the steps that need them.

        Returns
        -------
        nights : `list` [`NightPerformance`]
            The nights, newest first.
        """
        return list(wayfinder.observatory.performance.query())

    steps: list[tuple[str, Callable[[Measurements], None]]] = [
        (
            "guide rate and controller",
            lambda found: _guide_rate(wayfinder, found, read_nights, read_mount_error),
        ),
        ("unguided mount error", lambda found: _mount_error(found, read_mount_error)),
        ("Dec backlash", lambda found: _backlash(wayfinder, found)),
        ("polar alignment", lambda found: _polar(wayfinder, found)),
        ("mount pointing model", lambda found: _mount_model(found, read_nights)),
        ("equipment limits", lambda found: _limits(wayfinder, found)),
        (SKY_RATE_STEP, lambda found: _sky(wayfinder, found, moment, ra_deg, dec_deg, longitude_deg)),
        ("focus temperature slope", lambda found: _focus(wayfinder, found)),
    ]
    for label, work in steps:
        found = known.get(label)
        if found is None:
            found = Measurements()
            if _guard(found, label, functools.partial(work, found)):
                known[label] = found
        result.merge(found)
    return result
