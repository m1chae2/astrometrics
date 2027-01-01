"""Purpose: The star's light curve, photometry summary and variability records.

Description: A light curve is how a star's brightness changes from frame to
frame. This module holds the approved public shapes (issue #239, sections D
and E of "Public names for the star, revision 2"):

* the light-curve `TimeSeries`, one row per star and frame, with its columns
  declared once in `LIGHT_CURVE_COLUMNS` (name, unit, meaning);
* `PhotometrySummary`, what was measured around the light curve: the sessions
  that were merged, crowding, the mean flux, the offsets between setups, the
  quality group and notes;
* `Variability`, one record per setup and filter, with the indices, the
  p-value and q-value, the period search and the transit search.

`build_light_curve` is the one builder every pipeline calls to make the table
from arrays and a frame table. The module holds no measurement of its own.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any, ClassVar

import astropy.units as u
import numpy as np
from astropy.time import Time
from astropy.timeseries import TimeSeries
from pydantic import Field, PrivateAttr, computed_field

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.astropy_fields import AstropyRecord, QuantityField, TimeSeriesField
from astrometricslib.models.quality.gate_result import GateResult
from astrometricslib.models.quality.product_quality import LightCurveQuality
from astrometricslib.models.tuned_parameter import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)

# Converts a relative flux error to a magnitude error: 2.5 / ln(10) = 1.0857.
# A flux F with error dF has a magnitude error of 2.5 / ln(10) * dF / F.
_MAG_PER_RELATIVE_FLUX_ERROR = 2.5 / math.log(10.0)

LIGHT_CURVE_COLUMNS: tuple[tuple[str, str, str], ...] = (
    (
        "time",
        "",
        "Mid-exposure time of the measurement, as BJD_TDB (see the table meta for the basis and site).",
    ),
    ("exposure", "s", "Exposure time of the frame."),
    ("flux", "adu / s", "Summed star brightness in the aperture, sky removed, per second of exposure."),
    ("flux_err", "adu / s", "1-sigma error of the flux from the CCD equation (photon, sky and read noise)."),
    ("normalized_flux", "", "Flux divided by the comparison stars' level in the same frame (a ratio)."),
    (
        "normalized_flux_err",
        "",
        "1-sigma error of the normalized flux, with the comparison stars' error included.",
    ),
    ("detrended_flux", "", "Normalized flux with the slow airmass trend removed."),
    ("detrended_flux_err", "", "1-sigma error of the detrended flux."),
    (
        "mag",
        "mag",
        "Instrumental magnitude, -2.5 log10 of the flux. Empty (NaN) when the flux is zero or negative.",
    ),
    (
        "mag_err",
        "mag",
        "1-sigma error of the instrumental magnitude. Empty (NaN) when the flux is zero or negative.",
    ),
    ("airmass", "", "How much air the light crossed (1 is straight overhead). Empty (NaN) when unknown."),
    ("saturated", "", "True when the star reached the camera's saturation level in this frame."),
    (
        "nonlinear",
        "",
        "True when the star reached the camera's nonlinear range (the level is in the table meta). "
        "Masked when not recorded.",
    ),
    ("frame_path", "", "Path of the frame the point was measured on."),
    ("session_id", "", "The observing session of the frame."),
    ("target_id", "", "The target that holds the frame."),
    ("configuration_id", "", "The equipment setup that took the frame."),
    ("filter", "", "The filter in the light path."),
    ("channel", "", "The Bayer channel of a color camera (empty for a mono camera)."),
    ("job_id", "", "The job that made the measurement."),
)
"""The columns of the light curve, each ``(name, unit, meaning)``.

A column's unit is a Quantity unit with no suffix in the name. An empty unit
means a plain number or text."""


def _instrumental_magnitudes(flux: np.ndarray, flux_err: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Turn fluxes into instrumental magnitudes and their errors.

    Parameters
    ----------
    flux : `numpy.ndarray`
        The flux in ADU per second.
    flux_err : `numpy.ndarray`
        The 1-sigma flux error, NaN when unknown.

    Returns
    -------
    mag : `numpy.ndarray`
        ``-2.5 log10(flux)``; NaN where the flux is not positive.
    mag_err : `numpy.ndarray`
        ``2.5 / ln(10) * flux_err / flux``; NaN where the flux is not positive
        or the error is unknown.
    """
    positive = np.isfinite(flux) & (flux > 0)
    mag = np.full(flux.shape, np.nan)
    mag_err = np.full(flux.shape, np.nan)
    mag[positive] = -2.5 * np.log10(flux[positive])
    mag_err[positive] = _MAG_PER_RELATIVE_FLUX_ERROR * flux_err[positive] / flux[positive]
    return mag, mag_err


_FRAME_TEXT_COLUMNS = (
    "frame_path",
    "session_id",
    "target_id",
    "configuration_id",
    "filter",
    "channel",
    "job_id",
)
"""The text columns of the frame table `build_light_curve` takes."""


def _text_column(values: Sequence[Any] | None, count: int) -> np.ndarray:
    """Make one text column of the light curve, with ``""`` for a gap.

    Parameters
    ----------
    values : `~collections.abc.Sequence` or `None`
        The text of each point, or `None` when the table has no such column.
    count : `int`
        The number of rows.

    Returns
    -------
    column : `numpy.ndarray`
        An array of text with ``count`` entries.

    Raises
    ------
    ValueError
        If ``values`` does not have ``count`` entries.
    """
    if values is None:
        return np.full(count, "", dtype=str)
    if len(values) != count:
        raise ValueError(f"A frame-table column has {len(values)} entries for {count} light-curve points")
    return np.array(["" if value is None else str(value) for value in values], dtype=str)


def build_light_curve(
    time: Time,
    meta: dict[str, object],
    frames: Mapping[str, Sequence[Any]],
    *,
    flux: np.ndarray,
    flux_err: np.ndarray,
    normalized_flux: np.ndarray,
    normalized_flux_err: np.ndarray,
    detrended_flux: np.ndarray,
    detrended_flux_err: np.ndarray,
    airmass: np.ndarray,
    saturated: np.ndarray,
    mag: np.ndarray | None = None,
    mag_err: np.ndarray | None = None,
) -> TimeSeries:
    """Write the arrays of a light curve as the `TimeSeries` with its columns.

    This is the one builder of the star's ``light_curve``. A pipeline keeps
    its numbers in plain arrays while it works and calls this once per star
    at the end of the run.

    Parameters
    ----------
    time : `astropy.time.Time`
        The time of each point (BJD_TDB, mid-exposure).
    meta : `dict`
        The table meta: ``time_basis``, ``time_site``,
        ``saturation_level_adu`` and ``nonlinear_level_adu``. The flux unit
        and magnitude kind are added here.
    frames : `~collections.abc.Mapping` [`str`, `~collections.abc.Sequence`]
        The frame table: one entry per point in each column. Known columns
        are ``exposure_s`` (seconds), ``nonlinear`` (`bool`, or `None` for
        not recorded) and the text columns ``frame_path``, ``session_id``,
        ``target_id``, ``configuration_id``, ``filter``, ``channel`` and
        ``job_id``. A column that is missing reads as unknown (NaN, masked,
        or an empty string).
    flux, flux_err : `numpy.ndarray`
        The flux in ADU per second and its 1-sigma error (NaN when unknown).
    normalized_flux, normalized_flux_err : `numpy.ndarray`
        The flux divided by the comparison stars' level, and its error.
    detrended_flux, detrended_flux_err : `numpy.ndarray`
        The normalized flux with the airmass trend removed, and its error.
    airmass : `numpy.ndarray`
        The airmass of each point (NaN when unknown).
    saturated : `numpy.ndarray`
        Whether each point reached the saturation level.
    mag, mag_err : `numpy.ndarray`, optional
        The instrumental magnitude and its error. Worked out from ``flux``
        and ``flux_err`` when omitted (NaN where the flux is not positive).

    Returns
    -------
    light_curve : `astropy.timeseries.TimeSeries`
        One row per point with the columns of `LIGHT_CURVE_COLUMNS`.

    Raises
    ------
    ValueError
        If a frame-table column or an array does not have one entry per
        point.
    """
    count = len(time)
    arrays = {
        "flux": flux,
        "flux_err": flux_err,
        "normalized_flux": normalized_flux,
        "normalized_flux_err": normalized_flux_err,
        "detrended_flux": detrended_flux,
        "detrended_flux_err": detrended_flux_err,
        "airmass": airmass,
        "saturated": saturated,
    }
    for name, values in arrays.items():
        if len(values) != count:
            raise ValueError(f"{name} has {len(values)} entries for {count} light-curve points")
    meta.update({"flux_unit": "adu / s", "mag_kind": "instrumental"})
    if mag is None or mag_err is None:
        mag, mag_err = _instrumental_magnitudes(
            np.asarray(flux, dtype=float), np.asarray(flux_err, dtype=float)
        )
    exposure = frames.get("exposure_s")
    nonlinear = frames.get("nonlinear")
    if exposure is not None and len(exposure) != count:
        raise ValueError(f"exposure_s has {len(exposure)} entries for {count} light-curve points")
    if nonlinear is not None and len(nonlinear) != count:
        raise ValueError(f"nonlinear has {len(nonlinear)} entries for {count} light-curve points")
    series = TimeSeries(time=time)
    series.meta.update(meta)
    series["exposure"] = (
        np.full(count, np.nan)
        if exposure is None
        else np.array([np.nan if value is None else value for value in exposure], dtype=float)
    ) * u.s
    series["flux"] = np.asarray(flux, dtype=float) * u.adu / u.s
    series["flux_err"] = np.asarray(flux_err, dtype=float) * u.adu / u.s
    series["normalized_flux"] = np.asarray(normalized_flux, dtype=float) * u.dimensionless_unscaled
    series["normalized_flux_err"] = np.asarray(normalized_flux_err, dtype=float) * u.dimensionless_unscaled
    series["detrended_flux"] = np.asarray(detrended_flux, dtype=float) * u.dimensionless_unscaled
    series["detrended_flux_err"] = np.asarray(detrended_flux_err, dtype=float) * u.dimensionless_unscaled
    series["mag"] = np.asarray(mag, dtype=float) * u.mag
    series["mag_err"] = np.asarray(mag_err, dtype=float) * u.mag
    series["airmass"] = np.asarray(airmass, dtype=float) * u.dimensionless_unscaled
    series["saturated"] = np.asarray(saturated, dtype=bool)
    # A point whose nonlinear state was never recorded is masked (unknown),
    # not False (known to be linear).
    known = [None] * count if nonlinear is None else list(nonlinear)
    series["nonlinear"] = np.ma.array(
        [bool(value) for value in known], mask=[value is None for value in known], dtype=bool
    )
    for column in _FRAME_TEXT_COLUMNS:
        series[column] = _text_column(frames.get(column), count)
    return series


def _optional_floats(values: Sequence[float | None]) -> np.ndarray:
    """Make a float array from stored numbers, with NaN for a missing one.

    Parameters
    ----------
    values : `~collections.abc.Sequence` [`float` or `None`]
        The stored numbers.

    Returns
    -------
    array : `numpy.ndarray`
        The numbers as floats; NaN where a value is `None`.
    """
    return np.array([np.nan if value is None else float(value) for value in values], dtype=float)


def _light_curve_from_rows(
    rows: Sequence[Mapping[str, Any]], meta: Mapping[str, object] | None = None
) -> TimeSeries | None:
    """Build the light-curve `TimeSeries` from stored measurement rows.

    Each row is one star and frame: the stored measurement joined with its
    frame's path and target. The stored magnitude and its error are read
    back as they were written, not worked out again.

    Parameters
    ----------
    rows : `~collections.abc.Sequence` [`~collections.abc.Mapping`]
        The rows in time order. Each has ``time_bjd_tdb``, ``flux``,
        ``flux_error``, ``flux_normalized``, ``flux_normalized_error``,
        ``flux_detrended``, ``flux_detrended_error``, ``magnitude``,
        ``magnitude_error``, ``airmass``, ``is_saturated``, ``nonlinear``,
        ``exposure_s``, ``configuration_id``, ``filter``, ``session_id``,
        ``channel``, ``job_id``, ``frame_path`` and ``target_text``. A
        missing number is `None`.
    meta : `~collections.abc.Mapping`, optional
        The table meta stored with the star (``time_basis``, ``time_site``,
        ``saturation_level_adu``, ``nonlinear_level_adu``). Defaults are
        used for a key it lacks.

    Returns
    -------
    light_curve : `astropy.timeseries.TimeSeries` or `None`
        The light curve, `None` when there are no rows.
    """
    if not rows:
        return None
    time = Time(np.array([row["time_bjd_tdb"] for row in rows], dtype=float), format="jd", scale="tdb")
    table_meta: dict[str, object] = {
        "time_basis": "BJD_TDB",
        "time_site": None,
        "saturation_level_adu": None,
        "nonlinear_level_adu": None,
    }
    table_meta.update(meta or {})
    frames: dict[str, list[Any]] = {
        "exposure_s": [row["exposure_s"] for row in rows],
        "nonlinear": [None if row["nonlinear"] is None else bool(row["nonlinear"]) for row in rows],
        "frame_path": [row["frame_path"] for row in rows],
        "target_id": [row["target_text"] for row in rows],
    }
    for name in ("session_id", "configuration_id", "filter", "channel", "job_id"):
        frames[name] = [row[name] for row in rows]
    return build_light_curve(
        time,
        table_meta,
        frames,
        flux=_optional_floats([row["flux"] for row in rows]),
        flux_err=_optional_floats([row["flux_error"] for row in rows]),
        normalized_flux=_optional_floats([row["flux_normalized"] for row in rows]),
        normalized_flux_err=_optional_floats([row["flux_normalized_error"] for row in rows]),
        detrended_flux=_optional_floats([row["flux_detrended"] for row in rows]),
        detrended_flux_err=_optional_floats([row["flux_detrended_error"] for row in rows]),
        airmass=_optional_floats([row["airmass"] for row in rows]),
        saturated=np.array([bool(row["is_saturated"]) for row in rows], dtype=bool),
        mag=_optional_floats([row["magnitude"] for row in rows]),
        mag_err=_optional_floats([row["magnitude_error"] for row in rows]),
    )


class LightCurveHolder(AstropyRecord):
    """A record that holds one star's light curve and declares its columns.

    The columns are declared with ``table_columns`` so the reference pages
    print them. The star record holds the same `TimeSeries` as its
    ``light_curve``.
    """

    # One row per star and frame; a rerun replaces only its own rows. The
    # table meta holds ``time_basis`` and ``time_site`` (how the time was
    # corrected to the solar system's center), the saturation and nonlinear
    # levels in ADU, and the flux unit.
    light_curve: TimeSeriesField | None = None
    table_columns: ClassVar[dict[str, tuple[tuple[str, str, str], ...]]] = {
        "light_curve": LIGHT_CURVE_COLUMNS
    }


class SessionPhotometry(AstropyRecord):
    """What one observing session contributed to a merged light curve.

    A star seen on several nights has one merged light curve. Each night is
    normalized against its own group of comparison stars, so the levels of
    the nights are only comparable if those groups behave alike. This record
    keeps what a reader needs to judge that.
    """

    session_id: str
    # How many usable (positive) normalized measurements the session gave.
    point_count: int = 0
    # The middle value of the star's normalized flux in this session (a
    # ratio, so no unit).
    median_normalized_flux: float | None = None
    # The spread of the star's normalized flux within the session: 1.4826
    # times the median absolute deviation, in the same unitless scale.
    normalized_flux_scatter: float | None = None
    # How many comparison stars the session used (the same for every frame).
    comparison_star_count: int | None = None
    # The middle over frames of the comparison stars' level, the divisor of
    # the normalization, in ADU per second.
    ensemble_median_flux: QuantityField | None = None
    # The ids of the comparison stars. Empty for a session recorded before
    # the set was fixed.
    comparison_star_ids: list[str] = Field(default_factory=list)
    # How much the comparison stars' own light curves scatter, in magnitudes.
    comparison_scatter_mag: float | None = None
    # How many stars were turned away as comparison stars: too noisy for
    # their errors, or listed as variable in a catalog.
    comparison_rejected_count: int | None = None
    # How the session was put on the field's brightness scale: "reference",
    # "tied" or "untied". `None` for a light curve saved before sessions
    # were tied.
    tie_status: str | None = None
    # The factor the session was scaled by (no unit).
    tie_factor: float | None = None
    # The 1-sigma error of the tie factor, as a fraction of the level (0.02
    # is 2%). The same for every star of the session.
    tie_err: float | None = None


class Crowding(AstropyRecord):
    """How crowded the star's neighborhood is, on the reference frame."""

    # Distance to the nearest other detection. `None` when no neighbor lies
    # within the search radius.
    nearest_neighbor_distance: QuantityField | None = None
    # The neighbor's peak over this star's peak (no unit).
    nearest_neighbor_flux_ratio: float | None = None
    # The share of the sky ring's pixels left out because a bright neighbor
    # lights them (between 0 and 1).
    masked_sky_fraction: float | None = None
    # True when a neighbor bright enough to matter lies close enough that its
    # light may add to this star's flux. Comparison stars are never crowded.
    crowded: bool | None = None


class ConfigurationOffset(AstropyRecord):
    """The brightness offset between one setup and a reference setup.

    A setup is one telescope, camera and filter used together. The list of
    these stays empty until the join between setups is measured (issue #202).
    """

    configuration_id: str
    filter: str | None = None
    # Magnitudes to add to this setup's light curve to match the reference.
    offset_mag: float
    # The 1-sigma error of the offset, in magnitudes.
    offset_mag_err: float | None = None
    # The setup this one is tied to.
    reference_configuration_id: str
    # How the offset was found, in words.
    method: str


class PhotometrySummary(AstropyRecord):
    """What was measured around a star's light curve.

    The errors in the light curve are the statistical 1-sigma errors of the
    CCD equation. They leave out slow errors that repeat from frame to frame
    (flat-field residuals, color terms); `notes` says which assumptions the
    error model made.

    A star measured with two setups keeps the session entries of both. The
    other values hold one number each, so they are those of the run that was
    made last.
    """

    # One entry per observing session merged into the light curve. Empty for
    # a single session recorded before this was kept.
    sessions: list[SessionPhotometry] = Field(default_factory=list)
    crowding: Crowding | None = None
    # The star's mean flux in ADU per second.
    mean_flux: QuantityField | None = None
    # Offsets between setups. Empty until issue #202 measures the join.
    configuration_offsets: list[ConfigurationOffset] = Field(default_factory=list)
    # How good the light curve is: the share of the frames with the star, the
    # saturated points left out and the scatter beside what the error bars
    # predict. It describes every stored point, so the library works it out
    # from the points when it reads the star. `None` without a point.
    quality: LightCurveQuality | None = None
    # Why the star has no light curve although it was measured, in plain
    # words. `None` when it has one.
    reason: str | None = None
    # The error-model assumptions (such as an assumed gain), the number of
    # saturated points removed and the comparison stars dropped.
    notes: list[str] = Field(default_factory=list)
    job_id: str
    # How many frames were measured in each session, by session id. The
    # coverage is a share of these. The library stores it.
    _session_frame_counts: dict[str, int] = PrivateAttr(default_factory=dict)


class Periodogram(AstropyRecord):
    """The result of searching a star's brightness for repeating cycles.

    A periodogram tests many possible repeat lengths (periods) against the
    brightness history and reports which one fits best.
    """

    best_period_days: float = 0.0
    # How clear the best repeating pattern is. Higher is clearer.
    power: float = 0.0
    # The chance that shuffled noise gives a pattern at least this strong.
    # Lower is more trustworthy.
    false_alarm_probability: float = 1.0
    # "detected", "possible", "not_detected" or "insufficient_data". Only
    # "detected" and "possible" say anything about the star.
    verdict: str = ""
    # Sentences that explain the verdict (for example why the data was
    # insufficient).
    notes: list[str] = Field(default_factory=list)
    # How many full cycles of the best period fit in the observed time.
    cycles_observed: float | None = None
    searched_min_period_days: float | None = None
    searched_max_period_days: float | None = None
    # How many noise-only versions the false-alarm probability was measured
    # against, and how many consecutive points moved together in them.
    shuffle_count: int | None = None
    null_block_length: int | None = None
    # The false-discovery q-value (Benjamini and Hochberg 1995) of this
    # search among the field's searches: the smallest rate of false
    # discoveries at which the result is still accepted. Also how many
    # searches were in the field.
    q_value: float | None = None
    searches_in_family: int | None = None
    uncorrected_verdict: str = ""
    # The checks made against data the result was not found from.
    verdict_checks: list[GateResult] = Field(default_factory=list)
    unconfirmed: bool = False


class TransitCandidate(AstropyRecord):
    """A brief, repeating dip in a star's brightness.

    A planet crossing its star makes such a dip, and so does one star of a
    close pair passing in front of the other. The search cannot tell which.
    """

    period_days: float = 0.0
    transit_depth_mag: float = 0.0
    transit_duration_hours: float = 0.0
    # The time of the middle of one transit (BJD_TDB, in days).
    epoch_t0: float = 0.0
    # How clearly the dip stands out from the noise (signal to noise).
    transit_snr: float = 0.0
    # The signal to noise on a 0 to 1 scale; not a calibrated probability.
    transit_confidence: float = 0.0
    # The chance that shuffled noise gives a dip at least this strong.
    false_alarm_probability: float = 1.0
    # How many separate dips were seen and how many points fell inside them.
    transit_count: int = 0
    points_in_transit: int = 0
    verdict: str = ""
    notes: list[str] = Field(default_factory=list)
    searched_min_period_days: float | None = None
    searched_max_period_days: float | None = None
    shuffle_count: int | None = None
    null_block_length: int | None = None
    # The false-discovery q-value of this search among the field's searches,
    # and how many searches were in the field (see `Periodogram`).
    q_value: float | None = None
    searches_in_family: int | None = None
    uncorrected_verdict: str = ""
    verdict_checks: list[GateResult] = Field(default_factory=list)
    unconfirmed: bool = False


FALSE_DISCOVERY_LEVEL = TunedParameter(
    name="photometry.false_discovery_level",
    default=0.01,
    unit="probability",
    description="Largest false discovery q-value a candidate may have.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="PHO-07",
)


def passes_candidate_rule(score: float, q_value: float, false_discovery_level: float | None = None) -> bool:
    """Say whether a judged star's light curve changes by more than its noise.

    This is the one place the candidate rule is written. A star passes when
    its score is above 1 (it passes all three index thresholds) and its false
    discovery q-value is below `FALSE_DISCOVERY_LEVEL`. The caller decides
    whether the star was judged at all (a star with a ``not_judged_reason``
    is never a candidate).

    Parameters
    ----------
    score : `float`
        The variability score (`variability_score`).
    q_value : `float`
        The false discovery q-value (`benjamini_hochberg`).
    false_discovery_level : `float` or `None`, optional
        The level already resolved, so a loop over many stars reads it once.
        `None` resolves `FALSE_DISCOVERY_LEVEL`.

    Returns
    -------
    passes : `bool`
        `True` when the star is a candidate.
    """
    level = resolve(FALSE_DISCOVERY_LEVEL).value if false_discovery_level is None else false_discovery_level
    return score > 1.0 and q_value < level


class Variability(AstropyRecord):
    """Whether one star's brightness changes, for one setup and filter.

    The indices are measured on the light curve of one setup and filter, so a
    star seen with two setups has two of these records.
    """

    configuration_id: str | None = None
    filter: str | None = None
    # How many points the light curve has and how many days it spans.
    point_count: int = 0
    time_span_days: float | None = None
    # A ranking, not a measurement: the smallest of the three indices
    # (excess scatter, reduced chi-square, Stetson J) divided by its
    # threshold. Above 1 exactly when the star passes all three.
    score: float | None = None
    # Measured scatter over the scatter the field's noise model expects at
    # this brightness (no unit; a constant star is near 1).
    excess_scatter: float | None = None
    # Chi-square against a constant divided by the points minus one (no
    # unit; a constant star with correct errors is near 1).
    reduced_chi_square: float | None = None
    # The Stetson (1996) J index: near 0 for a constant star, above 0 for a
    # smoothly changing one (no unit).
    stetson_j: float | None = None
    # Standard deviation over the mean of the flux (no unit).
    coefficient_of_variation: float | None = None
    # The chance that a constant star would scatter at least this much by
    # noise alone, and how it was made ("analytic" or calibrated on control
    # windows).
    p_value: float | None = None
    p_value_method: str | None = None
    # The false-discovery value (Benjamini and Hochberg 1995): the smallest
    # rate of false discoveries at which this star is still accepted, and the
    # number of stars the correction ran over.
    q_value: float | None = None
    q_family: int | None = None
    # How much the sessions' median levels differ, brightest over faintest,
    # in magnitudes, and how surely all of them differ, in sigma (a
    # chi-square test of every session against their weighted mean).
    between_session_amplitude_mag: float | None = None
    between_session_significance: float | None = None
    periodogram: Periodogram | None = None
    transit_candidate: TransitCandidate | None = None
    # Why the star's variability was not judged although it has a light
    # curve. `None` when it was judged.
    reason: str | None = None
    notes: list[str] = Field(default_factory=list)

    @computed_field
    @property
    def brightness_changes(self) -> bool | None:
        """Whether the star's brightness changes by more than the noise.

        Worked out from ``score`` and ``q_value`` with the photometry
        candidate rule (`passes_candidate_rule`), so it is not stored.

        Returns
        -------
        changes : `bool` or `None`
            `True` when the star is a variable-star candidate in this setup,
            `False` when it was judged steady, and `None` when it was not
            judged (``reason`` is set, or a number is missing).
        """
        if self.reason or self.score is None or self.q_value is None:
            return None
        if not (math.isfinite(self.score) and math.isfinite(self.q_value)):
            return None
        return passes_candidate_rule(self.score, self.q_value)
