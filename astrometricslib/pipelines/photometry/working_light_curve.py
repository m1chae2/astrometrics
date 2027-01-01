"""Purpose: The private in-run tables of a photometry run.

Description: A photometry run measures tens of thousands of stars in every
frame. It keeps what it measures in plain NumPy arrays, one set per star, and
builds the approved records (the light-curve `TimeSeries`, the photometry
summary and the variability records of `astrometricslib.models.light_curve`)
only at the end of the run, for the few stars it saves.

* `FrameTable` holds what one frame is (path, session, setup, filter,
  channel, exposure, job, times). A point of a light curve names its frame
  by a row number into the table (`frame_index`).
* `WorkingLightCurve` holds the points of one star as arrays: the two times,
  the flux and its error, the normalized and detrended values and their
  errors, the airmass and two flags (saturated, nonlinear).
* `StarRunState` holds everything else the run learns about one star: its
  crowding, its mean flux, the indices of the variability test, the notes
  and the reason it has no light curve.

Nothing here is public. The builders at the end (`build_time_series`,
`build_photometry_summary`, `build_variability_records`) are the boundary
where the arrays become the approved records.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

import astropy.units as u
import numpy as np
from astropy.time import Time
from astropy.timeseries import TimeSeries

from astrometricslib.models.light_curve import (
    Crowding,
    Periodogram,
    PhotometrySummary,
    SessionPhotometry,
    TransitCandidate,
    Variability,
    build_light_curve,
)
from astrometricslib.models.quality.photometry_quality import InputQualityAssessment, OutputQualityAssessment
from astrometricslib.models.quality.product_quality import LightCurveQuality
from astrometricslib.utilities.light_curve_quality import light_curve_quality

__all__ = [
    "NONLINEAR_UNKNOWN",
    "FrameTable",
    "StarRunState",
    "WorkingLightCurve",
    "build_photometry_summary",
    "build_time_series",
    "build_variability_records",
    "concatenate_frame_tables",
    "curve_from_time_series",
    "light_curve_columns",
    "split_by_setup",
    "usable_errors",
    "utc_seconds",
]

NONLINEAR_UNKNOWN = -1
"""The value of the ``nonlinear`` array for a point whose peak pixel was not
recorded (1 is nonlinear, 0 is linear)."""

_POINT_ARRAYS = (
    "time_bjd",
    "time_utc",
    "flux",
    "flux_err",
    "normalized",
    "normalized_err",
    "detrended",
    "detrended_err",
    "airmass",
    "saturated",
    "nonlinear",
    "frame_index",
)
"""The names of the arrays of a `WorkingLightCurve`, all of one length."""


def utc_seconds(moment: datetime) -> float:
    """Turn an exposure start into seconds since 1970-01-01 UTC.

    Parameters
    ----------
    moment : `datetime.datetime`
        The time. A time with no zone is taken to be UTC.

    Returns
    -------
    seconds : `float`
        Seconds since the Unix epoch.
    """
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.timestamp()


def usable_errors(errors: np.ndarray | None) -> np.ndarray | None:
    """Give the errors only when every one is a finite number above zero.

    Parameters
    ----------
    errors : `numpy.ndarray` or `None`
        The 1-sigma errors that go with a series of values.

    Returns
    -------
    errors : `numpy.ndarray` or `None`
        The same errors when the array is not empty and every error is finite
        and above zero. `None` otherwise, which means the searches and tests
        fall back to a scatter estimated from the values.
    """
    if errors is None or errors.size == 0:
        return None
    if not np.all(np.isfinite(errors)) or np.any(errors <= 0):
        return None
    return errors


@dataclass
class FrameTable:
    """What each measured frame is, one row per frame.

    A light-curve point names its frame by the row number in this table. The
    table of a session lists the session's measured frames in the order of
    their exposure start; the table of a run joins the sessions' tables.

    Attributes
    ----------
    start_utc : `list` [`datetime.datetime`]
        The exposure start of each frame, in UTC. The run's per-frame
        dictionaries (the ensemble level, the exposure) are keyed by it.
    path : `list` [`str`]
        The path of each frame.
    session_id : `list` [`str`]
        The observing session of each frame.
    configuration_id : `list` [`str`]
        The equipment setup that took each frame ("" when unknown).
    filter : `list` [`str`]
        The filter of each frame ("" when unknown).
    channel : `list` [`str`]
        The Bayer channel ("" for a mono camera or a collapsed frame).
    job_id : `list` [`str`]
        The job that measured each frame.
    exposure_s : `numpy.ndarray`
        The exposure time of each frame, in seconds.
    """

    start_utc: list[datetime] = field(default_factory=list)
    path: list[str] = field(default_factory=list)
    session_id: list[str] = field(default_factory=list)
    configuration_id: list[str] = field(default_factory=list)
    filter: list[str] = field(default_factory=list)
    channel: list[str] = field(default_factory=list)
    job_id: list[str] = field(default_factory=list)
    exposure_s: np.ndarray = field(default_factory=lambda: np.zeros(0))

    def __len__(self) -> int:
        """Count the frames.

        Returns
        -------
        count : `int`
            The number of rows.
        """
        return len(self.path)

    def setup_of(self, frame_index: np.ndarray) -> list[tuple[str, str]]:
        """Name the setup and filter of each of several frames.

        Parameters
        ----------
        frame_index : `numpy.ndarray`
            Row numbers of the table.

        Returns
        -------
        setups : `list` [`tuple` [`str`, `str`]]
            ``(configuration_id, filter)`` of each row asked for.
        """
        return [(self.configuration_id[index], self.filter[index]) for index in frame_index.tolist()]


def concatenate_frame_tables(tables: Sequence[FrameTable]) -> tuple[FrameTable, list[int]]:
    """Join the frame tables of several sessions into one table of the run.

    Parameters
    ----------
    tables : `~collections.abc.Sequence` [`FrameTable`]
        One table per session.

    Returns
    -------
    joined, offsets : `tuple` [`FrameTable`, `list` [`int`]]
        The run's table, and the row at which each session's rows start in it
        (add the offset to a session's ``frame_index`` to name the same frame
        in the run's table).
    """
    joined = FrameTable()
    offsets: list[int] = []
    for table in tables:
        offsets.append(len(joined))
        joined.start_utc.extend(table.start_utc)
        joined.path.extend(table.path)
        joined.session_id.extend(table.session_id)
        joined.configuration_id.extend(table.configuration_id)
        joined.filter.extend(table.filter)
        joined.channel.extend(table.channel)
        joined.job_id.extend(table.job_id)
    joined.exposure_s = (
        np.concatenate([table.exposure_s for table in tables]) if tables else np.zeros(0, dtype=float)
    )
    return joined, offsets


@dataclass
class WorkingLightCurve:
    """The points of one star's light curve, as arrays of one length.

    A value that was not measured or not computed yet is NaN. The saturated
    points are kept out of this table while the run works (see
    `StarRunState.saturated_points`) and join it again when the run saves.

    Attributes
    ----------
    time_bjd : `numpy.ndarray`
        The mid-exposure time as BJD_TDB, in days (NaN when unknown).
    time_utc : `numpy.ndarray`
        The exposure start, in seconds since 1970-01-01 UTC.
    flux, flux_err : `numpy.ndarray`
        The flux and its 1-sigma error, in ADU per second.
    normalized, normalized_err : `numpy.ndarray`
        The flux divided by the comparison stars' level, and its error (no
        unit).
    detrended, detrended_err : `numpy.ndarray`
        The normalized flux with the airmass trend removed, and its error.
    airmass : `numpy.ndarray`
        The airmass of the frame (NaN when unknown).
    saturated : `numpy.ndarray`
        Whether the star reached the camera's saturation level (`bool`).
    nonlinear : `numpy.ndarray`
        1 when the star's peak reached the nonlinear range, 0 when it did
        not, `NONLINEAR_UNKNOWN` when no peak was recorded (`int8`).
    frame_index : `numpy.ndarray`
        The row of each point's frame in the `FrameTable` (`int64`).
    """

    time_bjd: np.ndarray
    time_utc: np.ndarray
    flux: np.ndarray
    flux_err: np.ndarray
    normalized: np.ndarray
    normalized_err: np.ndarray
    detrended: np.ndarray
    detrended_err: np.ndarray
    airmass: np.ndarray
    saturated: np.ndarray
    nonlinear: np.ndarray
    frame_index: np.ndarray

    @classmethod
    def empty(cls) -> WorkingLightCurve:
        """Make a light curve with no point.

        Returns
        -------
        curve : `WorkingLightCurve`
            Arrays of length zero.
        """
        return cls.from_raw(
            time_bjd=np.zeros(0),
            time_utc=np.zeros(0),
            flux=np.zeros(0),
            flux_err=np.zeros(0),
            airmass=np.zeros(0),
            saturated=np.zeros(0, dtype=bool),
            nonlinear=np.zeros(0, dtype=np.int8),
            frame_index=np.zeros(0, dtype=np.int64),
        )

    @classmethod
    def from_raw(
        cls,
        *,
        time_bjd: np.ndarray,
        time_utc: np.ndarray,
        flux: np.ndarray,
        flux_err: np.ndarray,
        airmass: np.ndarray,
        saturated: np.ndarray,
        nonlinear: np.ndarray,
        frame_index: np.ndarray,
    ) -> WorkingLightCurve:
        """Make a light curve from the measured columns, before normalization.

        Parameters
        ----------
        time_bjd, time_utc, flux, flux_err, airmass : `numpy.ndarray`
            One value per point (see the class attributes).
        saturated : `numpy.ndarray`
            One `bool` per point.
        nonlinear : `numpy.ndarray`
            One `int8` per point (see `NONLINEAR_UNKNOWN`).
        frame_index : `numpy.ndarray`
            One row number per point.

        Returns
        -------
        curve : `WorkingLightCurve`
            The curve; the normalized and detrended columns are NaN.
        """
        count = len(flux)
        return cls(
            time_bjd=np.asarray(time_bjd, dtype=float),
            time_utc=np.asarray(time_utc, dtype=float),
            flux=np.asarray(flux, dtype=float),
            flux_err=np.asarray(flux_err, dtype=float),
            normalized=np.full(count, np.nan),
            normalized_err=np.full(count, np.nan),
            detrended=np.full(count, np.nan),
            detrended_err=np.full(count, np.nan),
            airmass=np.asarray(airmass, dtype=float),
            saturated=np.asarray(saturated, dtype=bool),
            nonlinear=np.asarray(nonlinear, dtype=np.int8),
            frame_index=np.asarray(frame_index, dtype=np.int64),
        )

    def __len__(self) -> int:
        """Count the points.

        Returns
        -------
        count : `int`
            The number of points.
        """
        return int(self.flux.size)

    def keep(self, mask: np.ndarray) -> WorkingLightCurve:
        """Keep the points a mask marks, in a new light curve.

        Parameters
        ----------
        mask : `numpy.ndarray`
            One `bool` per point, or the row numbers to keep.

        Returns
        -------
        curve : `WorkingLightCurve`
            A copy that holds only the marked points, in the same order.
        """
        return WorkingLightCurve(**{name: getattr(self, name)[mask].copy() for name in _POINT_ARRAYS})

    def copy(self) -> WorkingLightCurve:
        """Copy the light curve.

        Returns
        -------
        curve : `WorkingLightCurve`
            A light curve with its own arrays.
        """
        return WorkingLightCurve(**{name: getattr(self, name).copy() for name in _POINT_ARRAYS})

    @classmethod
    def concatenate(cls, curves: Sequence[WorkingLightCurve]) -> WorkingLightCurve:
        """Join light curves and put the points in the order of their time.

        Parameters
        ----------
        curves : `~collections.abc.Sequence` [`WorkingLightCurve`]
            The light curves, for example two sessions' points of one star.

        Returns
        -------
        curve : `WorkingLightCurve`
            All the points, ordered by exposure start (points of equal time
            keep the order of ``curves``).
        """
        if not curves:
            return cls.empty()
        joined = cls(**{
            name: np.concatenate([getattr(curve, name) for curve in curves]) for name in _POINT_ARRAYS
        })
        order = np.argsort(joined.time_utc, kind="stable")
        return joined.keep(order)

    def shifted_frames(self, offset: int) -> WorkingLightCurve:
        """Renumber the frames of the points by adding a row offset.

        Parameters
        ----------
        offset : `int`
            What to add to every ``frame_index`` (see
            `concatenate_frame_tables`).

        Returns
        -------
        curve : `WorkingLightCurve`
            A copy with the new row numbers.
        """
        moved = self.copy()
        moved.frame_index = moved.frame_index + int(offset)
        return moved

    def has_detrended(self) -> bool:
        """Say whether the detrended column holds any value.

        Returns
        -------
        has : `bool`
            `True` when at least one detrended value is a number.
        """
        return bool(np.isfinite(self.detrended).any())

    def values(self) -> np.ndarray:
        """Give the series the tests read: detrended, else normalized.

        Returns
        -------
        values : `numpy.ndarray`
            The detrended flux when the detrending was done, otherwise the
            normalized flux (NaN where a point has none).
        """
        return self.detrended if self.has_detrended() else self.normalized

    def value_errors(self) -> np.ndarray:
        """Give the errors that go with `values`.

        Returns
        -------
        errors : `numpy.ndarray`
            The detrended errors when the detrended flux is used, otherwise
            the normalized errors (NaN where unknown).
        """
        return self.detrended_err if self.has_detrended() else self.normalized_err

    def days_since_first(self) -> np.ndarray:
        """Give each point's time as days since the first point.

        Returns
        -------
        days : `numpy.ndarray`
            From BJD_TDB when every point has a finite BJD_TDB time, and from
            the UTC exposure start otherwise.
        """
        if self.time_bjd.size and np.all(np.isfinite(self.time_bjd)):
            return self.time_bjd - self.time_bjd[0]
        if not self.time_utc.size:
            return np.zeros(0)
        return (self.time_utc - self.time_utc[0]) / 86400.0

    def concatenated_with_saturated(self, saturated_points: WorkingLightCurve | None) -> WorkingLightCurve:
        """Put a star's saturated points back among its other points.

        Parameters
        ----------
        saturated_points : `WorkingLightCurve` or `None`
            The points taken out while the run worked. Their normalized and
            detrended values are NaN.

        Returns
        -------
        curve : `WorkingLightCurve`
            Every point, ordered by time.
        """
        if saturated_points is None or len(saturated_points) == 0:
            return self
        return WorkingLightCurve.concatenate([self, saturated_points])


@dataclass
class StarRunState:
    """Everything a run learns about one star besides its light-curve points.

    The class replaces the scalar fields that the old result held. Nothing
    here is saved as it is: the builders at the end of this module turn it
    into the approved records.

    Attributes
    ----------
    star_id : `str`
        The star's id.
    name : `str`
        The star's most familiar name.
    aliases : `list` [`str`]
        Its other names.
    is_catalog_identified : `bool`
        Whether a catalog named the star (the run's own detections are not).
    catalog : `CatalogValues` or `None`
        The stored catalog values the run holds for the star.
    row : `int`
        The star's row in the session's tables.
    curve : `WorkingLightCurve`
        The star's points (without its saturated points).
    ra_deg, dec_deg : `float`
        The position the run measured the star at on the session's reference
        frame, in degrees (ICRS).
    x_px, y_px : `float`
        The same place in the reference frame's pixels (private to the run).
    nearest_neighbor_distance_px, nearest_neighbor_flux_ratio,
    masked_sky_fraction : `float` or `None`
        The crowding on the reference frame.
    crowded : `bool` or `None`
        Whether a neighbor's light may reach the aperture.
    extended_image : `bool`
        Whether the star's image in the stack is not a point (it is listed
        because a bright catalog star sits on it). Such a star is never a
        comparison star or a tie star.
    reference_flux : `float` or `None`
        The star's flux on the session's reference frame, in ADU per second.
    peak_adu : `numpy.ndarray`
        The largest aperture pixel in each measured frame (NaN when unknown).
    saturated_points : `WorkingLightCurve` or `None`
        The points taken out because the star reached saturation.
    saturated_removed : `int`
        How many such points there are.
    notes : `list` [`str`]
        Sentences about the star's measurement (for the summary).
    reason : `str` or `None`
        Why the star has no light curve although it was measured.
    not_judged_reason : `str` or `None`
        Why the star was not judged for variability.
    mean_flux, coefficient_of_variation : `float` or `None`
        The mean of the series the tests read and its scatter over the mean.
    instrumental_mag, rms_mag, excess_scatter, reduced_chi_square,
    stetson_j, variability_score : `float` or `None`
        The variability indices (see `variability_indices`).
    p_value, q_value : `float` or `None`
        The chi-square false-alarm probability and its false-discovery value.
    input_quality : `InputQualityAssessment` or `None`
        How good the measurements behind the light curve were.
    output_quality : `OutputQualityAssessment` or `None`
        How far the variability call sits from the cutoff.
    errors_assume_unit_gain, errors_assume_zero_read_noise : `bool` or `None`
        Whether the errors assumed a gain of 1 or no read noise.
    sessions : `list` [`SessionPhotometry`]
        What each merged session contributed.
    between_session_amplitude_mag : `float` or `None`
        The change between sessions, in magnitudes.
    between_session_significance : `float` or `None`
        How surely the sessions' levels differ, in sigma.
    periodogram : `Periodogram` or `None`
        The cycle search of the star.
    transit_candidate : `TransitCandidate` or `None`
        The dip search of the star.
    time_basis : `str` or `None`
        How the BJD_TDB times were made.
    q_family : `int` or `None`
        How many stars the false-discovery correction of `q_value` ran over.
        Set only on the per-setup views (`setup_states`); the run's own value
        covers a star that has no views.
    setup_states : `dict` [`tuple` [`str`, `str`], `StarRunState`]
        The star seen through each setup and filter, as `split_by_setup`
        makes them: the same star with only that setup's points, and the
        indices, p-value, q-value, searches and between-session change
        measured on those points alone. Empty when the star's own fields
        already are the answer for its one setup.
    """

    star_id: str
    row: int
    curve: WorkingLightCurve
    name: str = ""
    aliases: list[str] = field(default_factory=list)
    is_catalog_identified: bool = False
    catalog: Any = None
    ra_deg: float = math.nan
    dec_deg: float = math.nan
    x_px: float = math.nan
    y_px: float = math.nan
    nearest_neighbor_distance_px: float | None = None
    nearest_neighbor_flux_ratio: float | None = None
    masked_sky_fraction: float | None = None
    crowded: bool | None = None
    extended_image: bool = False
    reference_flux: float | None = None
    peak_adu: np.ndarray = field(default_factory=lambda: np.zeros(0))
    saturated_points: WorkingLightCurve | None = None
    saturated_removed: int = 0
    notes: list[str] = field(default_factory=list)
    reason: str | None = None
    not_judged_reason: str | None = None
    mean_flux: float | None = None
    coefficient_of_variation: float | None = None
    instrumental_mag: float | None = None
    rms_mag: float | None = None
    excess_scatter: float | None = None
    reduced_chi_square: float | None = None
    stetson_j: float | None = None
    variability_score: float | None = None
    p_value: float | None = None
    q_value: float | None = None
    input_quality: InputQualityAssessment | None = None
    output_quality: OutputQualityAssessment | None = None
    errors_assume_unit_gain: bool | None = None
    errors_assume_zero_read_noise: bool | None = None
    sessions: list[SessionPhotometry] = field(default_factory=list)
    between_session_amplitude_mag: float | None = None
    between_session_significance: float | None = None
    periodogram: Periodogram | None = None
    transit_candidate: TransitCandidate | None = None
    time_basis: str | None = None
    q_family: int | None = None
    setup_states: dict[tuple[str, str], StarRunState] = field(default_factory=dict)

    @property
    def point_count(self) -> int:
        """Count the points the tests read.

        Returns
        -------
        count : `int`
            The number of points of the light curve (saturated points are not
            counted).
        """
        return len(self.curve)


def split_by_setup(state: StarRunState, frames: FrameTable) -> dict[tuple[str, str], StarRunState]:
    """Give a star's points one setup and filter at a time.

    Each view is a copy of the star that holds only the points of one
    ``(configuration_id, filter)``, its saturated points of that setup, and
    the sessions that were taken with that setup. A test or search run on a
    view reads that setup's points alone. The indices are not carried over:
    they are blank so the caller measures them on the view.

    Parameters
    ----------
    state : `StarRunState`
        The star, with its merged curve.
    frames : `FrameTable`
        The run's frame table, which names the setup and filter of each frame.

    Returns
    -------
    views : `dict` [`tuple` [`str`, `str`], `StarRunState`]
        One view per setup seen in the star's points, in the order they first
        appear. A star seen with one setup gets one view that is the star
        itself. A star with no point gets no view.
    """
    setups = frames.setup_of(state.curve.frame_index)
    seen = list(dict.fromkeys(setups))
    if len(seen) == 1:
        return {seen[0]: state}
    session_setups: dict[str, set[tuple[str, str]]] = {}
    for session_id, configuration_id, filter_name in zip(
        frames.session_id, frames.configuration_id, frames.filter, strict=True
    ):
        session_setups.setdefault(session_id, set()).add((configuration_id, filter_name))
    saturated_setups = (
        None if state.saturated_points is None else frames.setup_of(state.saturated_points.frame_index)
    )
    views: dict[tuple[str, str], StarRunState] = {}
    for setup in seen:
        mask = np.array([own == setup for own in setups], dtype=bool)
        saturated = None
        if state.saturated_points is not None and saturated_setups is not None:
            saturated = state.saturated_points.keep(
                np.array([own == setup for own in saturated_setups], dtype=bool)
            )
        views[setup] = replace(
            state,
            curve=state.curve.keep(mask),
            saturated_points=saturated,
            saturated_removed=0 if saturated is None else len(saturated),
            sessions=[
                session for session in state.sessions if setup in session_setups.get(session.session_id, ())
            ],
            mean_flux=None,
            coefficient_of_variation=None,
            instrumental_mag=None,
            rms_mag=None,
            excess_scatter=None,
            reduced_chi_square=None,
            stetson_j=None,
            variability_score=None,
            p_value=None,
            q_value=None,
            q_family=None,
            output_quality=None,
            between_session_amplitude_mag=None,
            between_session_significance=None,
            periodogram=None,
            transit_candidate=None,
            setup_states={},
        )
    return views


def curve_from_time_series(light_curve: TimeSeries) -> WorkingLightCurve:
    """Read a stored light curve back into arrays.

    The saturated points are left out, as the run leaves them out of every
    search and test; the other points keep their order.

    Parameters
    ----------
    light_curve : `astropy.timeseries.TimeSeries`
        A star's stored light curve (the columns of `LIGHT_CURVE_COLUMNS`).

    Returns
    -------
    curve : `WorkingLightCurve`
        The unsaturated points. Their ``frame_index`` counts the stored rows
        (it names no frame table).
    """
    count = len(light_curve)
    if "saturated" in light_curve.colnames:
        unsaturated = ~np.asarray(light_curve["saturated"], dtype=bool)
    else:
        unsaturated = np.ones(count, dtype=bool)

    def column(name: str, unit: u.UnitBase | None) -> np.ndarray:
        """Read one numeric column as plain floats, NaN when it is absent.

        Parameters
        ----------
        name : `str`
            The column.
        unit : `astropy.units.UnitBase` or `None`
            The unit to read it in.

        Returns
        -------
        values : `numpy.ndarray`
            One float per stored row.
        """
        if name not in light_curve.colnames:
            return np.full(count, np.nan)
        values = light_curve[name]
        return np.asarray(
            values.to_value(unit) if unit is not None and hasattr(values, "to_value") else values, dtype=float
        )

    nonlinear = np.full(count, NONLINEAR_UNKNOWN, dtype=np.int8)
    if "nonlinear" in light_curve.colnames:
        flags = light_curve["nonlinear"]
        mask = np.ma.getmaskarray(flags)
        nonlinear = np.where(mask, NONLINEAR_UNKNOWN, np.ma.getdata(flags).astype(np.int8)).astype(np.int8)
    curve = WorkingLightCurve(
        time_bjd=np.asarray(light_curve.time.tdb.jd, dtype=float),
        time_utc=np.asarray(light_curve.time.utc.unix, dtype=float),
        flux=column("flux", u.adu / u.s),
        flux_err=column("flux_err", u.adu / u.s),
        normalized=column("normalized_flux", u.dimensionless_unscaled),
        normalized_err=column("normalized_flux_err", u.dimensionless_unscaled),
        detrended=column("detrended_flux", u.dimensionless_unscaled),
        detrended_err=column("detrended_flux_err", u.dimensionless_unscaled),
        airmass=column("airmass", u.dimensionless_unscaled),
        saturated=np.zeros(count, dtype=bool),
        nonlinear=nonlinear,
        frame_index=np.arange(count, dtype=np.int64),
    )
    return curve.keep(unsaturated)


def build_time_series(
    curve: WorkingLightCurve,
    frames: FrameTable,
    meta: dict[str, object],
    *,
    saturated_points: WorkingLightCurve | None = None,
    target_id: str = "",
) -> TimeSeries:
    """Write one star's arrays as the approved light-curve `TimeSeries`.

    The saturated points that the run took out are put back, flagged in the
    ``saturated`` column, with no normalized or detrended value.

    Parameters
    ----------
    curve : `WorkingLightCurve`
        The star's points. Every point needs a finite BJD_TDB time.
    frames : `FrameTable`
        The run's frame table (the points' ``frame_index`` names its rows).
    meta : `dict`
        The table meta (``time_basis``, ``time_site``,
        ``saturation_level_adu`` and ``nonlinear_level_adu``).
    saturated_points : `WorkingLightCurve`, optional
        The star's saturated points.
    target_id : `str`, optional
        The target that holds the frames.

    Returns
    -------
    light_curve : `astropy.timeseries.TimeSeries`
        One row per point, with the columns of `LIGHT_CURVE_COLUMNS`.
    """
    whole = curve.concatenated_with_saturated(saturated_points)
    rows = whole.frame_index
    index_list = rows.tolist()
    columns: dict[str, Any] = {
        "exposure_s": [float(frames.exposure_s[index]) for index in index_list],
        "nonlinear": [
            None if value == NONLINEAR_UNKNOWN else bool(value) for value in whole.nonlinear.tolist()
        ],
        "frame_path": [frames.path[index] for index in index_list],
        "session_id": [frames.session_id[index] for index in index_list],
        "target_id": [target_id] * len(index_list),
        "configuration_id": [frames.configuration_id[index] for index in index_list],
        "filter": [frames.filter[index] for index in index_list],
        "channel": [frames.channel[index] for index in index_list],
        "job_id": [frames.job_id[index] for index in index_list],
    }
    return build_light_curve(
        Time(whole.time_bjd, format="jd", scale="tdb"),
        dict(meta),
        columns,
        flux=whole.flux,
        flux_err=whole.flux_err,
        normalized_flux=whole.normalized,
        normalized_flux_err=whole.normalized_err,
        detrended_flux=whole.detrended,
        detrended_flux_err=whole.detrended_err,
        airmass=whole.airmass,
        saturated=whole.saturated,
    )


def light_curve_columns(
    curve: WorkingLightCurve,
    frames: FrameTable,
    *,
    saturated_points: WorkingLightCurve | None = None,
    target_id: str = "",
) -> dict[str, Any]:
    """Give one star's points as the columns the library writes straight.

    This is `build_time_series` without the `TimeSeries`: the run saves a
    star's rows with these columns, so no table is built per star only to be
    taken apart again by the save. The saturated points that the run took out
    are put back, flagged, with no normalized or detrended value.

    Parameters
    ----------
    curve : `WorkingLightCurve`
        The star's points. Every point needs a finite BJD_TDB time.
    frames : `FrameTable`
        The run's frame table (the points' ``frame_index`` names its rows).
    saturated_points : `WorkingLightCurve`, optional
        The star's saturated points.
    target_id : `str`, optional
        The target that holds the frames.

    Returns
    -------
    columns : `dict` [`str`, `Any`]
        The columns of `LIGHT_CURVE_COLUMNS` the run measures, each with one
        entry per point: ``time`` (a `~astropy.time.Time` in BJD_TDB), the
        numbers in the unit that list states (plain arrays), ``saturated``,
        a masked ``nonlinear`` (masked where no peak was recorded) and the
        text columns. ``mag`` and ``mag_err`` are left to the writer, which
        works them out from the flux.
    """
    whole = curve.concatenated_with_saturated(saturated_points)
    index_list = whole.frame_index.tolist()
    count = len(index_list)
    return {
        "time": Time(whole.time_bjd, format="jd", scale="tdb"),
        "exposure": np.array([float(frames.exposure_s[index]) for index in index_list], dtype=float),
        "flux": whole.flux,
        "flux_err": whole.flux_err,
        "normalized_flux": whole.normalized,
        "normalized_flux_err": whole.normalized_err,
        "detrended_flux": whole.detrended,
        "detrended_flux_err": whole.detrended_err,
        "airmass": whole.airmass,
        "saturated": whole.saturated,
        "nonlinear": np.ma.masked_array(whole.nonlinear == 1, mask=whole.nonlinear == NONLINEAR_UNKNOWN),
        "frame_path": [frames.path[index] for index in index_list],
        "session_id": [frames.session_id[index] for index in index_list],
        "target_id": [target_id] * count,
        "configuration_id": [frames.configuration_id[index] for index in index_list],
        "filter": [frames.filter[index] for index in index_list],
        "channel": [frames.channel[index] for index in index_list],
        "job_id": [frames.job_id[index] for index in index_list],
    }


def _run_light_curve_quality(
    state: StarRunState, frames: FrameTable, session_frame_counts: Mapping[str, int]
) -> LightCurveQuality:
    """Work out the ``quality`` of the light curve a run measured for a star.

    It counts every session of the star, so a star seen on several nights gets
    the coverage of all of them.

    Parameters
    ----------
    state : `StarRunState`
        The star's state at the end of the run.
    frames : `FrameTable`
        The run's frame table, which names the session, setup and filter of
        each point.
    session_frame_counts : `~collections.abc.Mapping` [`str`, `int`]
        How many frames the run measured in each session.

    Returns
    -------
    quality : `LightCurveQuality`
        The quality of the points this run measured.
    """
    curve = state.curve
    saturated = [] if state.saturated_points is None else state.saturated_points.frame_index.tolist()
    usable_points = dict.fromkeys((frames.session_id[index] for index in saturated), 0)
    for index in curve.frame_index.tolist():
        session_id = frames.session_id[index]
        usable_points[session_id] = usable_points.get(session_id, 0) + 1
    own_setups = frames.setup_of(curve.frame_index)
    setups = []
    for setup in dict.fromkeys(own_setups):
        points = curve.keep(np.array([own == setup for own in own_setups], dtype=bool))
        setups.append((setup, points.values(), points.value_errors()))
    return light_curve_quality(usable_points, len(saturated), session_frame_counts, setups)


def build_photometry_summary(
    state: StarRunState, frames: FrameTable, session_frame_counts: Mapping[str, int], job_id: str
) -> PhotometrySummary:
    """Write what a run measured around one star's light curve.

    Parameters
    ----------
    state : `StarRunState`
        The star's state at the end of the run.
    frames : `FrameTable`
        The run's frame table.
    session_frame_counts : `~collections.abc.Mapping` [`str`, `int`]
        How many frames the run measured in each session.
    job_id : `str`
        The job that made the measurement.

    Returns
    -------
    summary : `PhotometrySummary`
        The sessions, the crowding, the mean flux, the quality and the
        notes (the error-model assumptions, the saturated points that were
        flagged and the notes the run added). The offsets between setups are
        empty.
    """
    notes = list(state.notes)
    if state.errors_assume_unit_gain:
        notes.append("Errors assume a gain of 1 electron per ADU; the camera's gain was unknown.")
    if state.errors_assume_zero_read_noise:
        notes.append("Errors assume zero read noise; the camera's read noise was unknown.")
    if state.saturated_removed:
        notes.append(
            f"{state.saturated_removed} saturated points are flagged in the light curve and were left out "
            "of the comparison, the variability test and the period searches."
        )
    crowding_values = (
        state.nearest_neighbor_distance_px,
        state.nearest_neighbor_flux_ratio,
        state.masked_sky_fraction,
        state.crowded,
    )
    crowding = (
        None
        if all(value is None for value in crowding_values)
        else Crowding(
            nearest_neighbor_distance=(
                None
                if state.nearest_neighbor_distance_px is None
                else state.nearest_neighbor_distance_px * u.pix
            ),
            nearest_neighbor_flux_ratio=state.nearest_neighbor_flux_ratio,
            masked_sky_fraction=state.masked_sky_fraction,
            crowded=state.crowded,
        )
    )
    summary = PhotometrySummary(
        sessions=list(state.sessions),
        crowding=crowding,
        mean_flux=None if state.mean_flux is None else state.mean_flux * u.adu / u.s,
        configuration_offsets=[],
        quality=_run_light_curve_quality(state, frames, session_frame_counts),
        reason=state.reason,
        notes=notes,
        job_id=job_id,
    )
    points = state.curve.concatenated_with_saturated(state.saturated_points)
    seen_in = {frames.session_id[index] for index in points.frame_index.tolist()}
    summary._session_frame_counts = {
        session_id: count for session_id, count in session_frame_counts.items() if session_id in seen_in
    }
    return summary


def build_variability_records(
    state: StarRunState, frames: FrameTable, q_family: int | None = None
) -> list[Variability]:
    """Write one `Variability` record for each setup and filter of a star.

    Parameters
    ----------
    state : `StarRunState`
        The star's state at the end of the run.
    frames : `FrameTable`
        The run's frame table, which names the setup and filter of each point.
    q_family : `int`, optional
        How many stars the false-discovery correction ran over.

    Returns
    -------
    records : `list` [`Variability`]
        One record per ``(configuration_id, filter)`` seen in the star's
        points, in the order they first appear. Each record's point count and
        time span, indices, p-value, q-value, searches and between-session
        change come from that setup's points alone: from the star's view of
        the setup (`StarRunState.setup_states`) when it has one, and from
        the star itself when its points are all of one setup.
    """
    curve = state.curve
    setups = frames.setup_of(curve.frame_index)
    seen = list(dict.fromkeys(setups)) or [("", "")]
    records: list[Variability] = []
    for configuration_id, filter_name in seen:
        source = state.setup_states.get((configuration_id, filter_name), state)
        positions = np.array(
            [position for position, setup in enumerate(setups) if setup == (configuration_id, filter_name)],
            dtype=int,
        )
        times = curve.time_bjd[positions] if positions.size else np.zeros(0)
        finite_times = times[np.isfinite(times)]
        span = float(finite_times.max() - finite_times.min()) if finite_times.size > 1 else None
        family = source.q_family if source.q_family is not None else q_family
        records.append(
            Variability(
                configuration_id=configuration_id or None,
                filter=filter_name or None,
                point_count=int(positions.size),
                time_span_days=span,
                score=source.variability_score,
                excess_scatter=source.excess_scatter,
                reduced_chi_square=source.reduced_chi_square,
                stetson_j=source.stetson_j,
                coefficient_of_variation=source.coefficient_of_variation,
                p_value=source.p_value,
                p_value_method=None if source.p_value is None else "analytic",
                q_value=source.q_value,
                q_family=family if source.q_value is not None else None,
                between_session_amplitude_mag=source.between_session_amplitude_mag,
                between_session_significance=source.between_session_significance,
                periodogram=source.periodogram,
                transit_candidate=source.transit_candidate,
                reason=source.not_judged_reason,
                notes=[],
            )
        )
    return records
