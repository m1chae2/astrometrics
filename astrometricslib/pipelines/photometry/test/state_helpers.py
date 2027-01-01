"""Purpose: Build in-run light curves and stars for the photometry tests.

Description: A photometry run keeps its numbers in `WorkingLightCurve` arrays
and `StarRunState` objects (see `working_light_curve`). The tests that do not
need a real image build their stars here: a light curve from a list of
normalized values, a state around it, a frame table, and a small stand-in for
a session's analyzer. Everything is synthetic.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import numpy as np

from astrometricslib.models.catalog_values import (
    _SIMBAD_EPOCH,
    CatalogValues,
    CatalogVariability,
    VsxEntry,
    _catalog_sky,
)
from astrometricslib.models.known_variability import catalogs_consulted, combine_known_variability
from astrometricslib.models.quality.quality_summary import FrameEnsembleComposition
from astrometricslib.pipelines.photometry.processing.variability_analyzer import VariabilityAnalyzer
from astrometricslib.pipelines.photometry.working_light_curve import (
    NONLINEAR_UNKNOWN,
    FrameTable,
    StarRunState,
    WorkingLightCurve,
    utc_seconds,
)

START = datetime(2026, 1, 1, tzinfo=UTC)
"""The exposure start of the first frame of the first night."""

_JULIAN_DATE_OF_START = 2461041.5
"""The Julian date of `START` (2026-01-01 00:00 UTC), used for BJD_TDB times
that need no barycentric correction."""


def frame_starts(count: int, *, day_offset: float = 0.0, minutes: float = 5.0) -> list[datetime]:
    """Give the exposure starts of a night's frames.

    Parameters
    ----------
    count : `int`
        How many frames.
    day_offset : `float`, optional
        Days after `START` that the first frame is taken.
    minutes : `float`, optional
        The gap between frames, in minutes.

    Returns
    -------
    starts : `list` [`datetime.datetime`]
        The exposure starts, in UTC.
    """
    return [START + timedelta(days=day_offset, minutes=minutes * index) for index in range(count)]


def make_frame_table(
    count: int,
    *,
    day_offset: float = 0.0,
    minutes: float = 5.0,
    session_id: str = "night",
    exposure_s: float = 30.0,
) -> FrameTable:
    """Build a frame table for one night.

    Parameters
    ----------
    count : `int`
        How many frames.
    day_offset : `float`, optional
        Days after `START` that the first frame is taken.
    minutes : `float`, optional
        The gap between frames, in minutes.
    session_id : `str`, optional
        The session of every frame.
    exposure_s : `float`, optional
        The exposure of every frame, in seconds.

    Returns
    -------
    frames : `FrameTable`
        One row per frame, with the paths ``<session_id>_<index>.fits``.
    """
    return FrameTable(
        start_utc=frame_starts(count, day_offset=day_offset, minutes=minutes),
        path=[f"{session_id}_{index}.fits" for index in range(count)],
        session_id=[session_id] * count,
        configuration_id=["config"] * count,
        filter=["L"] * count,
        channel=[""] * count,
        job_id=["job"] * count,
        exposure_s=np.full(count, float(exposure_s)),
    )


def make_curve(
    normalized: Any,
    *,
    day_offset: float = 0.0,
    minutes: float = 5.0,
    flux: Any = None,
    flux_err: Any = None,
    normalized_err: Any = None,
    airmass: float = 1.1,
    saturated: Any = None,
    frame_index: Any = None,
    detrended: bool = True,
    bjd: bool = True,
) -> WorkingLightCurve:
    """Build a light curve from its normalized values.

    Parameters
    ----------
    normalized : `~collections.abc.Sequence` [`float`]
        The normalized flux of each point.
    day_offset : `float`, optional
        Days after `START` that the first point is taken.
    minutes : `float`, optional
        The gap between points, in minutes.
    flux : `~collections.abc.Sequence` [`float`], optional
        The raw flux. By default 1000 times the normalized flux.
    flux_err : `~collections.abc.Sequence` [`float`], optional
        The raw flux error. By default NaN (no errors).
    normalized_err : `~collections.abc.Sequence` [`float`], optional
        The error of the normalized flux. By default NaN.
    airmass : `float`, optional
        The airmass of every point.
    saturated : `~collections.abc.Sequence` [`bool`], optional
        Whether each point is saturated. By default none is.
    frame_index : `~collections.abc.Sequence` [`int`], optional
        The frame row of each point. By default ``0, 1, 2, ...``.
    detrended : `bool`, optional
        Fill the detrended columns with the normalized ones (the run's
        default after detrending).
    bjd : `bool`, optional
        Give the points BJD_TDB times (the Julian date of the exposure start
        with no barycentric correction). When `False` the times are NaN.

    Returns
    -------
    curve : `WorkingLightCurve`
        The light curve.
    """
    values = np.asarray(normalized, dtype=float)
    count = values.size
    starts = np.array([
        utc_seconds(stamp) for stamp in frame_starts(count, day_offset=day_offset, minutes=minutes)
    ])
    curve = WorkingLightCurve.from_raw(
        time_bjd=(_JULIAN_DATE_OF_START + (starts - utc_seconds(START)) / 86400.0)
        if bjd
        else np.full(count, np.nan),
        time_utc=starts,
        flux=1000.0 * values if flux is None else np.asarray(flux, dtype=float),
        flux_err=np.full(count, np.nan) if flux_err is None else np.asarray(flux_err, dtype=float),
        airmass=np.full(count, float(airmass)),
        saturated=np.zeros(count, dtype=bool) if saturated is None else np.asarray(saturated, dtype=bool),
        nonlinear=np.full(count, NONLINEAR_UNKNOWN, dtype=np.int8),
        frame_index=np.arange(count) if frame_index is None else np.asarray(frame_index),
    )
    curve.normalized = values.copy()
    if normalized_err is not None:
        curve.normalized_err = np.asarray(normalized_err, dtype=float)
    if detrended:
        curve.detrended = curve.normalized.copy()
        curve.detrended_err = curve.normalized_err.copy()
    return curve


def make_state(
    star_id: str,
    normalized: Any = (),
    *,
    row: int = 0,
    ra_deg: float = np.nan,
    dec_deg: float = np.nan,
    curve: WorkingLightCurve | None = None,
    **curve_options: Any,
) -> StarRunState:
    """Build a star's run state around a light curve.

    Parameters
    ----------
    star_id : `str`
        The star's id.
    normalized : `~collections.abc.Sequence` [`float`], optional
        The normalized flux of each point (see `make_curve`).
    row : `int`, optional
        The star's row in its session's tables.
    ra_deg, dec_deg : `float`, optional
        The place the star was measured at, in degrees.
    curve : `WorkingLightCurve`, optional
        A ready light curve, used instead of building one.
    **curve_options
        Passed to `make_curve`.

    Returns
    -------
    state : `StarRunState`
        The star, named after its id, catalog-identified, with no results yet.
    """
    return StarRunState(
        star_id=star_id,
        row=row,
        curve=curve if curve is not None else make_curve(normalized, **curve_options),
        name=star_id,
        is_catalog_identified=True,
        ra_deg=ra_deg,
        dec_deg=dec_deg,
    )


def analyzer_stub(
    states: list[StarRunState],
    *,
    ensemble_size: int = 100,
    ensemble_flux: float = 5000.0,
    frame_count: int = 12,
    day_offset: float = 0.0,
    listed_variable: list[bool] | None = None,
) -> SimpleNamespace:
    """Build a stand-in for a session's analyzer.

    Parameters
    ----------
    states : `list` [`StarRunState`]
        The session's stars. Their ``row`` is set to their place in the list.
    ensemble_size : `int`, optional
        The number of comparison stars used in every frame.
    ensemble_flux : `float`, optional
        The ensemble flux in every frame, in ADU per second.
    frame_count : `int`, optional
        How many frames the session has.
    day_offset : `float`, optional
        Days after `START` that the session starts.
    listed_variable : `list` [`bool`], optional
        Whether a catalog lists each star as variable. By default none is.

    Returns
    -------
    analyzer : `~types.SimpleNamespace`
        An object with the attributes the merge and the tie read.
    """
    for row, state in enumerate(states):
        state.row = row
    starts = frame_starts(frame_count, day_offset=day_offset)
    return SimpleNamespace(
        states=states,
        listed_variable=np.array(listed_variable if listed_variable is not None else [False] * len(states)),
        frame_table=make_frame_table(frame_count, day_offset=day_offset),
        frame_ensemble_composition=[
            FrameEnsembleComposition(frame_path=f"frame{index}.fits", ensemble_size=ensemble_size)
            for index in range(frame_count)
        ],
        frame_reference_flux=dict.fromkeys(starts, ensemble_flux),
        comparison_set=None,
        light_curve_signal_to_noise={},
        not_recentered_star_ids=set(),
    )


def analyzer_around_states(
    states: list[StarRunState], frame_table: FrameTable, **analyzer_options: Any
) -> VariabilityAnalyzer:
    """Build a real analyzer around hand-built stars, ready to normalize.

    Parameters
    ----------
    states : `list` [`StarRunState`]
        The session's stars. Their ``row`` is set to their place in the list.
    frame_table : `FrameTable`
        The session's frames (see `make_frame_table`). The points of the
        stars name its rows by ``frame_index``.
    **analyzer_options
        Passed to `VariabilityAnalyzer`.

    Returns
    -------
    analyzer : `VariabilityAnalyzer`
        An analyzer that holds the stars and the frames and has no catalog
        listing any star as variable.
    """
    analyzer = VariabilityAnalyzer(**analyzer_options)
    for row, state in enumerate(states):
        state.row = row
    analyzer.states = states
    analyzer.star_ids = [state.star_id for state in states]
    analyzer.frame_table = frame_table
    analyzer.listed_variable = np.zeros(len(states), dtype=bool)
    analyzer.timestamp_to_path = dict(zip(frame_table.start_utc, frame_table.path, strict=True))
    return analyzer


def make_catalog_values(
    simbad_object_types: str | None = None,
    gaia_variable_flag: str | None = None,
    vsx_variability_type: str | None = None,
    *,
    ra_deg: float = 10.0,
    dec_deg: float = 20.0,
    vsx: VsxEntry | None = None,
) -> CatalogValues:
    """Build the catalog values of a star from what the catalogs say.

    Parameters
    ----------
    simbad_object_types : `str`, optional
        The SIMBAD object types, joined with ``|`` (``"*|EB*|V*"``). Left out,
        SIMBAD was not asked.
    gaia_variable_flag : `str`, optional
        Gaia's variability flag. Left out, Gaia was not asked.
    vsx_variability_type : `str`, optional
        The VSX variability type. Left out, VSX was not asked.
    ra_deg, dec_deg : `float`, optional
        The catalog position, in degrees.
    vsx : `VsxEntry`, optional
        The VSX entry to store, when a test needs its range or period.

    Returns
    -------
    values : `CatalogValues`
        The record. Its ``variability`` is `None` when no catalog was asked.
    """
    catalogs = catalogs_consulted(simbad_object_types, gaia_variable_flag, vsx_variability_type)
    if vsx is None and vsx_variability_type:
        vsx = VsxEntry(type=vsx_variability_type)
    variability = None
    if catalogs:
        variability = CatalogVariability(
            verdict=combine_known_variability(simbad_object_types, gaia_variable_flag, vsx_variability_type),
            catalogs=catalogs,
            gaia_flag=gaia_variable_flag or None,
            vsx=vsx,
        )
    return CatalogValues(
        source="SIMBAD",
        job_id="job-astrometry",
        sky=_catalog_sky(ra_deg, dec_deg, _SIMBAD_EPOCH),
        object_types=simbad_object_types.split("|") if simbad_object_types else [],
        variability=variability,
    )


class RowWritingAccess:
    """Stands in for the catalog access of a run whose save is replaced.

    It keeps the light-curve rows a run writes, so a test can read them.
    """

    def __init__(self) -> None:
        """Start with nothing written."""
        self.rows_written: dict[str, dict[str, Any]] = {}

    def write_light_curve_rows(
        self,
        star_id: str,
        columns: dict[str, Any],
        *,
        light_curve_meta: dict[str, Any] | None = None,
        replaced_frames: list[tuple[str, str]] | None = None,
    ) -> int:
        """Keep the columns of one star.

        Parameters
        ----------
        star_id : `str`
            The star.
        columns : `dict`
            The columns written (see `light_curve_columns`).
        light_curve_meta : `dict`, optional
            The table meta.
        replaced_frames : `list` [`tuple`], optional
            The frames whose earlier rows go.

        Returns
        -------
        count : `int`
            The number of rows.
        """
        self.rows_written[star_id] = {
            "columns": columns,
            "meta": light_curve_meta,
            "replaced_frames": replaced_frames,
        }
        return len(columns["flux"])

    def count_light_curve_stars_of_older_runs(
        self, target_id: str, pipeline_version: str, job_id: str
    ) -> int:
        """Say that no older points remain.

        Parameters
        ----------
        target_id, pipeline_version, job_id : `str`
            Unused.

        Returns
        -------
        count : `int`
            Always 0.
        """
        return 0
