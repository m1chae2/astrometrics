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

The old fields stay on `StellarObject` for now. Private converters
(`_light_curve_from_legacy`, `_photometry_summary_from_legacy` and
`_variability_from_legacy`) build the new records from today's
`PhotometryResult`, so the transition can fill both. The module holds no
measurement of its own.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, ClassVar

import astropy.units as u
import numpy as np
from astropy.time import Time
from astropy.timeseries import TimeSeries
from pydantic import Field

from astrometricslib.models.astropy_fields import AstropyRecord, QuantityField, TimeSeriesField
from astrometricslib.models.quality.gate_result import GateResult
from astrometricslib.models.quality.product_quality import LightCurveQuality

if TYPE_CHECKING:
    from astrometricslib.models.stellar_source import (
        PeriodogramResult,
        PhotometryResult,
        SessionPhotometrySummary,
    )
    from astrometricslib.models.stellar_source import TransitCandidate as LegacyTransitCandidate

# Converts a relative flux error to a magnitude error: 2.5 / ln(10) = 1.0857.
# A flux F with error dF has a magnitude error of 2.5 / ln(10) * dF / F.
_MAG_PER_RELATIVE_FLUX_ERROR = 2.5 / math.log(10.0)

# The three variability indices of a light curve have a threshold each; the
# score of the old record is the smallest index over its threshold. The new
# record calls it a ranking, because only its order is meaningful.
_LEGACY_P_VALUE_METHOD = "analytic"
"""How the old false-alarm probability was made: the upper tail of the
chi-square distribution (see `false_alarm_probability` in the variability
indices). It is the analytic method, not one calibrated on control windows."""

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


@dataclass(frozen=True, slots=True)
class _LightCurvePoint:
    """The frame context of one light-curve point.

    The storage layer keeps this beside each point (`LightCurveFrame` in
    `library_tables.py`); the exposure time, setup and filter come from the
    frame's record. Every field may be unknown.

    Attributes
    ----------
    frame_path : `str` or `None`
        The frame's path.
    session_id : `str` or `None`
        The observing session.
    target_id : `str` or `None`
        The target that holds the frame.
    configuration_id : `str` or `None`
        The equipment setup of the frame.
    filter : `str` or `None`
        The filter of the frame.
    channel : `str` or `None`
        The Bayer channel of a color camera.
    nonlinear : `bool` or `None`
        Whether the measurement reached the camera's nonlinear range.
    exposure_s : `float` or `None`
        The exposure time in seconds.
    job_id : `str` or `None`
        The job that made the measurement.
    """

    frame_path: str | None = None
    session_id: str | None = None
    target_id: str | None = None
    configuration_id: str | None = None
    filter: str | None = None
    channel: str | None = None
    nonlinear: bool | None = None
    exposure_s: float | None = None
    job_id: str | None = None


def _padded(values: Sequence[float], length: int) -> np.ndarray:
    """Make a float array of a given length from a possibly shorter list.

    Parameters
    ----------
    values : `~collections.abc.Sequence` [`float`]
        The values; empty when the quantity was not recorded.
    length : `int`
        The number of rows.

    Returns
    -------
    array : `numpy.ndarray`
        The values, followed by NaN where the list ended early.
    """
    array = np.full(length, np.nan)
    count = min(length, len(values))
    array[:count] = np.asarray(values[:count], dtype=float)
    return array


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


def _light_curve_times(legacy: PhotometryResult, meta: dict[str, object]) -> Time:
    """Choose the time column of the light curve and note its basis.

    Parameters
    ----------
    legacy : `PhotometryResult`
        Today's light curve.
    meta : `dict`
        The table meta; ``time_basis`` is set here.

    Returns
    -------
    time : `astropy.time.Time`
        BJD_TDB mid-exposure times when recorded for every point. Otherwise
        the exposure start in UTC, and ``time_basis`` says so.
    """
    if legacy.timestamps and len(legacy.time_bjd_tdb) == len(legacy.timestamps):
        meta["time_basis"] = legacy.time_basis or "BJD_TDB"
        return Time(np.asarray(legacy.time_bjd_tdb, dtype=float), format="jd", scale="tdb")
    if not legacy.timestamps and legacy.time_bjd_tdb:
        meta["time_basis"] = legacy.time_basis or "BJD_TDB"
        return Time(np.asarray(legacy.time_bjd_tdb, dtype=float), format="jd", scale="tdb")
    meta["time_basis"] = "exposure start, UTC (BJD_TDB was not recorded)"
    stamps = [
        (stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC)).astimezone(UTC) for stamp in legacy.timestamps
    ]
    return Time([stamp.replace(tzinfo=None) for stamp in stamps], scale="utc")


def _light_curve_from_legacy(
    legacy: PhotometryResult,
    points: Sequence[_LightCurvePoint] | None = None,
    *,
    time_site: str | None = None,
    saturation_level_adu: float | None = None,
    nonlinear_level_adu: float | None = None,
) -> TimeSeries:
    """Build the light-curve `TimeSeries` from today's `PhotometryResult`.

    Parameters
    ----------
    legacy : `PhotometryResult`
        Today's light curve (parallel lists, one entry per point). A list
        shorter than the points is padded with NaN, so an unrecorded error
        or airmass reads as missing.
    points : `~collections.abc.Sequence` [`_LightCurvePoint`], optional
        The frame context of each point, in the order of the lists. When
        omitted, the context columns are empty.
    time_site : `str`, optional
        The site the barycentric correction used, kept in the table meta.
    saturation_level_adu : `float`, optional
        The saturation level of the camera in ADU, kept in the table meta.
    nonlinear_level_adu : `float`, optional
        The level where the camera turns nonlinear, in ADU, kept in the meta.

    Returns
    -------
    light_curve : `astropy.timeseries.TimeSeries`
        One row per point with the columns of `LIGHT_CURVE_COLUMNS`.

    Raises
    ------
    ValueError
        If ``points`` does not have one entry per point.
    """
    meta: dict[str, object] = {}
    time = _light_curve_times(legacy, meta)
    count = len(time)
    context = list(points) if points is not None else [_LightCurvePoint()] * count
    if len(context) != count:
        raise ValueError(f"{len(context)} frame contexts for {count} light-curve points")
    meta.update({
        "time_site": time_site,
        "saturation_level_adu": saturation_level_adu,
        "nonlinear_level_adu": nonlinear_level_adu,
    })
    saturated = np.zeros(count, dtype=bool)
    saturated[: min(count, len(legacy.is_saturated))] = np.asarray(legacy.is_saturated[:count], dtype=bool)
    return _assemble_light_curve(
        time,
        meta,
        context,
        flux=_padded(legacy.fluxes, count),
        flux_err=_padded(legacy.flux_errors, count),
        normalized_flux=_padded(legacy.fluxes_normalized, count),
        normalized_flux_err=_padded(legacy.fluxes_normalized_errors, count),
        detrended_flux=_padded(legacy.fluxes_detrended, count),
        detrended_flux_err=_padded(legacy.fluxes_detrended_errors, count),
        airmass=_padded(legacy.airmasses, count),
        saturated=saturated,
    )


def _assemble_light_curve(
    time: Time,
    meta: dict[str, object],
    context: Sequence[_LightCurvePoint],
    *,
    flux: np.ndarray,
    flux_err: np.ndarray,
    normalized_flux: np.ndarray,
    normalized_flux_err: np.ndarray,
    detrended_flux: np.ndarray,
    detrended_flux_err: np.ndarray,
    airmass: np.ndarray,
    saturated: np.ndarray,
) -> TimeSeries:
    """Write the arrays of a light curve as the `TimeSeries` with its columns.

    Parameters
    ----------
    time : `astropy.time.Time`
        The time of each point.
    meta : `dict`
        The table meta. The flux unit and magnitude kind are added here.
    context : `~collections.abc.Sequence` [`_LightCurvePoint`]
        The frame context of each point.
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

    Returns
    -------
    light_curve : `astropy.timeseries.TimeSeries`
        One row per point with the columns of `LIGHT_CURVE_COLUMNS`.
    """
    meta.update({"flux_unit": "adu / s", "mag_kind": "instrumental"})
    mag, mag_err = _instrumental_magnitudes(flux, flux_err)
    series = TimeSeries(time=time)
    series.meta.update(meta)
    series["exposure"] = np.array([np.nan if p.exposure_s is None else p.exposure_s for p in context]) * u.s
    series["flux"] = flux * u.adu / u.s
    series["flux_err"] = flux_err * u.adu / u.s
    series["normalized_flux"] = normalized_flux * u.dimensionless_unscaled
    series["normalized_flux_err"] = normalized_flux_err * u.dimensionless_unscaled
    series["detrended_flux"] = detrended_flux * u.dimensionless_unscaled
    series["detrended_flux_err"] = detrended_flux_err * u.dimensionless_unscaled
    series["mag"] = mag * u.mag
    series["mag_err"] = mag_err * u.mag
    series["airmass"] = airmass * u.dimensionless_unscaled
    series["saturated"] = saturated
    # A point whose nonlinear state was never recorded is masked (unknown),
    # not False (known to be linear).
    series["nonlinear"] = np.ma.array(
        [bool(p.nonlinear) for p in context],
        mask=[p.nonlinear is None for p in context],
        dtype=bool,
    )
    for column in (
        "frame_path",
        "session_id",
        "target_id",
        "configuration_id",
        "filter",
        "channel",
        "job_id",
    ):
        series[column] = np.array([getattr(p, column) or "" for p in context], dtype=str)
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


def _light_curve_from_rows(rows: Sequence[Mapping[str, Any]]) -> TimeSeries | None:
    """Build the light-curve `TimeSeries` from stored measurement rows.

    Each row is one star and frame: the stored measurement joined with its
    frame's path and target. The exposure time, setup, filter, session,
    channel, job and nonlinear flag come from the row, so no old
    `PhotometryResult` is needed.

    Parameters
    ----------
    rows : `~collections.abc.Sequence` [`~collections.abc.Mapping`]
        The rows in time order. Each has ``time_bjd_tdb``, ``flux``,
        ``flux_error``, ``flux_normalized``, ``flux_normalized_error``,
        ``flux_detrended``, ``flux_detrended_error``, ``airmass``,
        ``is_saturated``, ``nonlinear``, ``exposure_s``, ``configuration_id``,
        ``filter``, ``session_id``, ``channel``, ``job_id``, ``frame_path``
        and ``target_text``. A missing number is `None`.

    Returns
    -------
    light_curve : `astropy.timeseries.TimeSeries` or `None`
        The light curve, `None` when there are no rows.
    """
    if not rows:
        return None
    time = Time(np.array([row["time_bjd_tdb"] for row in rows], dtype=float), format="jd", scale="tdb")
    meta: dict[str, object] = {
        "time_basis": "BJD_TDB",
        "time_site": None,
        "saturation_level_adu": None,
        "nonlinear_level_adu": None,
    }
    context = [
        _LightCurvePoint(
            frame_path=row["frame_path"],
            session_id=row["session_id"],
            target_id=row["target_text"],
            configuration_id=row["configuration_id"],
            filter=row["filter"],
            channel=row["channel"],
            nonlinear=None if row["nonlinear"] is None else bool(row["nonlinear"]),
            exposure_s=row["exposure_s"],
            job_id=row["job_id"],
        )
        for row in rows
    ]
    return _assemble_light_curve(
        time,
        meta,
        context,
        flux=_optional_floats([row["flux"] for row in rows]),
        flux_err=_optional_floats([row["flux_error"] for row in rows]),
        normalized_flux=_optional_floats([row["flux_normalized"] for row in rows]),
        normalized_flux_err=_optional_floats([row["flux_normalized_error"] for row in rows]),
        detrended_flux=_optional_floats([row["flux_detrended"] for row in rows]),
        detrended_flux_err=_optional_floats([row["flux_detrended_error"] for row in rows]),
        airmass=_optional_floats([row["airmass"] for row in rows]),
        saturated=np.array([bool(row["is_saturated"]) for row in rows], dtype=bool),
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
    """

    # One entry per observing session merged into the light curve. Empty for
    # a single session recorded before this was kept.
    sessions: list[SessionPhotometry] = Field(default_factory=list)
    crowding: Crowding | None = None
    # The star's mean flux in ADU per second.
    mean_flux: QuantityField | None = None
    # Offsets between setups. Empty until issue #202 measures the join.
    configuration_offsets: list[ConfigurationOffset] = Field(default_factory=list)
    # The quality group of the light curve, whose headline is the frame
    # coverage. `None` when it was not recorded.
    quality: LightCurveQuality | None = None
    # Why the star has no light curve although it was measured, in plain
    # words. `None` when it has one.
    reason: str | None = None
    # The error-model assumptions (such as an assumed gain), the number of
    # saturated points removed and the comparison stars dropped.
    notes: list[str] = Field(default_factory=list)
    job_id: str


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
    # The false-alarm probability for the whole family of searches on the
    # target, and how many searches were in it.
    family_wise_false_alarm_probability: float | None = None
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
    family_wise_false_alarm_probability: float | None = None
    searches_in_family: int | None = None
    uncorrected_verdict: str = ""
    verdict_checks: list[GateResult] = Field(default_factory=list)
    unconfirmed: bool = False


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
    # in magnitudes, and how many times its expected error that is.
    between_session_amplitude_mag: float | None = None
    between_session_significance: float | None = None
    periodogram: Periodogram | None = None
    transit_candidate: TransitCandidate | None = None
    # Why the star's variability was not judged although it has a light
    # curve. `None` when it was judged.
    reason: str | None = None
    notes: list[str] = Field(default_factory=list)


def _split_note(note: str) -> list[str]:
    """Turn an old single-sentence note into the new list of notes.

    Parameters
    ----------
    note : `str`
        The old note; empty for none.

    Returns
    -------
    notes : `list` [`str`]
        An empty list, or the note as one entry.
    """
    return [note] if note else []


def _periodogram_from_legacy(legacy: PeriodogramResult) -> Periodogram:
    """Copy today's `PeriodogramResult` with ``note`` turned into ``notes``.

    Parameters
    ----------
    legacy : `PeriodogramResult`
        Today's period-search result.

    Returns
    -------
    periodogram : `Periodogram`
        The new record.
    """
    values = legacy.model_dump(exclude={"note"})
    return Periodogram(**values, notes=_split_note(legacy.note))


def _transit_candidate_from_legacy(legacy: LegacyTransitCandidate) -> TransitCandidate:
    """Copy today's `TransitCandidate` with ``note`` turned into ``notes``.

    Parameters
    ----------
    legacy : `TransitCandidate` (today's, in `stellar_source`)
        Today's transit-search result.

    Returns
    -------
    candidate : `TransitCandidate`
        The new record.
    """
    values = legacy.model_dump(exclude={"note"})
    return TransitCandidate(**values, notes=_split_note(legacy.note))


def _quantity_or_none(value: float | None, unit: u.UnitBase) -> u.Quantity | None:
    """Give a number a unit, keeping a missing number missing.

    Parameters
    ----------
    value : `float` or `None`
        The number.
    unit : `astropy.units.UnitBase`
        Its unit.

    Returns
    -------
    quantity : `astropy.units.Quantity` or `None`
        The quantity, or `None` when ``value`` is `None`.
    """
    return None if value is None else value * unit


def _session_from_legacy(legacy: SessionPhotometrySummary) -> SessionPhotometry:
    """Build a `SessionPhotometry` from today's `SessionPhotometrySummary`.

    Parameters
    ----------
    legacy : `SessionPhotometrySummary`
        One session summary of today's light curve.

    Returns
    -------
    session : `SessionPhotometry`
        The same values; ``tie_uncertainty`` is now ``tie_err``.
    """
    values = legacy.model_dump(exclude={"tie_uncertainty", "ensemble_median_flux"})
    return SessionPhotometry(
        **values,
        ensemble_median_flux=_quantity_or_none(legacy.ensemble_median_flux, u.adu / u.s),
        tie_err=legacy.tie_uncertainty,
    )


def _photometry_summary_from_legacy(legacy: PhotometryResult, job_id: str | None = None) -> PhotometrySummary:
    """Build the `PhotometrySummary` from today's `PhotometryResult`.

    Parameters
    ----------
    legacy : `PhotometryResult`
        Today's light curve record.
    job_id : `str`, optional
        The job to name. Defaults to ``legacy.generated_by_job_id``; when
        neither is known the id is empty and a note says so.

    Returns
    -------
    summary : `PhotometrySummary`
        The summary. ``quality`` is `None`, because today's record keeps no
        frame-coverage value. The ``notes`` carry the error-model
        assumptions, the saturated points removed and the comparison stars
        turned away (today's count joins noisy stars and catalog variables).
    """
    notes: list[str] = []
    if legacy.errors_assume_unit_gain:
        notes.append("Errors assume a gain of 1 electron per ADU; the camera's gain was unknown.")
    if legacy.errors_assume_zero_read_noise:
        notes.append("Errors assume zero read noise; the camera's read noise was unknown.")
    if legacy.saturated_points_removed:
        notes.append(f"{legacy.saturated_points_removed} saturated points were removed from the light curve.")
    rejected = [
        session.comparison_rejected_count
        for session in legacy.session_summaries
        if session.comparison_rejected_count is not None
    ]
    if rejected:
        notes.append(
            f"{sum(rejected)} comparison stars were turned away (too noisy for their errors, or listed "
            "as variable in a catalog); the two causes are not counted apart in the old record."
        )
    resolved_job_id = job_id or legacy.generated_by_job_id or ""
    if not resolved_job_id:
        notes.append("The job that made this light curve was not recorded.")
    crowding_values = (
        legacy.nearest_neighbor_distance_px,
        legacy.nearest_neighbor_flux_ratio,
        legacy.masked_sky_fraction,
        legacy.crowded,
    )
    crowding = (
        None
        if all(value is None for value in crowding_values)
        else Crowding(
            nearest_neighbor_distance=_quantity_or_none(legacy.nearest_neighbor_distance_px, u.pix),
            nearest_neighbor_flux_ratio=legacy.nearest_neighbor_flux_ratio,
            masked_sky_fraction=legacy.masked_sky_fraction,
            crowded=legacy.crowded,
        )
    )
    return PhotometrySummary(
        sessions=[_session_from_legacy(session) for session in legacy.session_summaries],
        crowding=crowding,
        mean_flux=_quantity_or_none(legacy.mean_flux, u.adu / u.s),
        configuration_offsets=[],
        quality=None,
        reason=legacy.light_curve_withheld_reason,
        notes=notes,
        job_id=resolved_job_id,
    )


def _variability_from_legacy(
    legacy: PhotometryResult, points: Sequence[_LightCurvePoint] | None = None
) -> list[Variability]:
    """Build the list of `Variability` records from today's `PhotometryResult`.

    Today there is one variability result per star, so the list has one entry.
    Its setup and filter come from the frame context when every point shares
    one; otherwise both are `None` and ``notes`` says so.

    Parameters
    ----------
    legacy : `PhotometryResult`
        Today's light curve record.
    points : `~collections.abc.Sequence` [`_LightCurvePoint`], optional
        The frame context of each point.

    Returns
    -------
    variability : `list` [`Variability`]
        One record. ``q_family`` is `None`: today's record does not keep the
        number of stars the correction ran over.
    """
    notes: list[str] = []
    configuration_id: str | None = None
    filter_name: str | None = None
    if points:
        configurations = {point.configuration_id for point in points}
        filters = {point.filter for point in points}
        if len(configurations) == 1 and None not in configurations:
            configuration_id = next(iter(configurations))
        if len(filters) == 1 and None not in filters:
            filter_name = next(iter(filters))
    if configuration_id is None or filter_name is None:
        notes.append(
            "The setup and filter of this star's light curve are not known, or the curve mixes several; "
            "the indices cover every point."
        )
    stamps: list[datetime] = list(legacy.timestamps)
    span = (max(stamps) - min(stamps)).total_seconds() / 86400.0 if len(stamps) > 1 else None
    has_p_value = legacy.false_alarm_probability is not None
    return [
        Variability(
            configuration_id=configuration_id,
            filter=filter_name,
            point_count=len(legacy.timestamps),
            time_span_days=span,
            score=legacy.variability_score,
            excess_scatter=legacy.excess_scatter,
            reduced_chi_square=legacy.reduced_chi_square,
            stetson_j=legacy.stetson_j,
            coefficient_of_variation=legacy.coefficient_of_variation,
            p_value=legacy.false_alarm_probability,
            p_value_method=_LEGACY_P_VALUE_METHOD if has_p_value else None,
            q_value=legacy.false_discovery_q_value,
            q_family=None,
            between_session_amplitude_mag=legacy.between_session_amplitude_mag,
            between_session_significance=legacy.between_session_significance,
            periodogram=None if legacy.periodogram is None else _periodogram_from_legacy(legacy.periodogram),
            transit_candidate=(
                None
                if legacy.transit_candidate is None
                else _transit_candidate_from_legacy(legacy.transit_candidate)
            ),
            reason=legacy.not_judged_reason,
            notes=notes,
        )
    ]
