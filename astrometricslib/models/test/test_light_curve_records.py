"""Purpose: Test the light-curve, photometry-summary and variability records.

Description: Checks that each record is built, dumps to JSON and validates
back to an equal record, that the columns of the light curve are declared,
and that the light-curve builder fills the columns and masks what is
unknown. Synthetic data only.
"""

import astropy.units as u
import numpy as np
import pytest
from astropy.time import Time

from astrometricslib.models.light_curve import (
    LIGHT_CURVE_COLUMNS,
    ConfigurationOffset,
    Crowding,
    LightCurveHolder,
    Periodogram,
    PhotometrySummary,
    SessionPhotometry,
    TransitCandidate,
    Variability,
    build_light_curve,
)


def _light_curve(count: int = 4, *, nonlinear: list[bool | None] | None = None) -> object:
    """Build a light curve of ``count`` points with one non-positive flux.

    Parameters
    ----------
    count : `int`, optional
        The number of points.
    nonlinear : `list` [`bool` or `None`], optional
        The nonlinear flag of each point; `None` leaves it unknown.

    Returns
    -------
    light_curve : `astropy.timeseries.TimeSeries`
        The table.
    """
    flux = np.array([1000.0 + 10.0 * index for index in range(count)])
    flux[-1] = -5.0
    frames = {
        "exposure_s": [10.0] * count,
        "nonlinear": nonlinear if nonlinear is not None else [index == 1 for index in range(count)],
        "frame_path": [f"/frames/{index}.fits" for index in range(count)],
        "target_id": ["t1"] * count,
        "session_id": ["s1"] * count,
        "configuration_id": ["cfg-a"] * count,
        "filter": ["L"] * count,
        "channel": [""] * count,
        "job_id": ["job-1"] * count,
    }
    return build_light_curve(
        Time(2461000.5 + np.arange(count) / 1440.0, format="jd", scale="tdb"),
        {"time_basis": "observatory position", "time_site": "Example site"},
        frames,
        flux=flux,
        flux_err=np.full(count, 10.0),
        normalized_flux=np.ones(count),
        normalized_flux_err=np.full(count, 0.01),
        detrended_flux=np.ones(count),
        detrended_flux_err=np.full(count, 0.01),
        airmass=np.full(count, 1.2),
        saturated=np.zeros(count, dtype=bool),
    )


def test_columns_are_declared_and_match_the_built_series() -> None:
    """Every declared column is built, in order, with its unit."""
    series = _light_curve()
    names = [name for name, _, _ in LIGHT_CURVE_COLUMNS]
    assert series.colnames == names
    for name, unit, meaning in LIGHT_CURVE_COLUMNS:
        assert meaning
        column = series[name]
        if isinstance(column, u.Quantity):
            assert column.unit == u.Unit(unit)
    assert LightCurveHolder.table_columns["light_curve"] == LIGHT_CURVE_COLUMNS


def test_light_curve_values() -> None:
    """Flux, magnitude, time and context columns hold the given values."""
    series = _light_curve()
    assert series.time.scale == "tdb"
    assert np.isclose(series.time.jd[1] - series.time.jd[0], 1 / 1440.0)
    assert np.isclose(series["mag"][0].value, -2.5 * np.log10(1000.0))
    assert np.isclose(series["mag_err"][0].value, 1.0857362 * 10.0 / 1000.0)
    assert np.isnan(series["mag"][3].value)
    assert np.isnan(series["mag_err"][3].value)
    assert series["exposure"].unit == u.s
    assert list(series["nonlinear"]) == [False, True, False, False]
    assert series["configuration_id"][0] == "cfg-a"
    assert series.meta["time_site"] == "Example site"
    assert series.meta["time_basis"] == "observatory position"


def test_light_curve_round_trips_through_json() -> None:
    """The holder dumps to JSON and validates back to an equal record."""
    holder = LightCurveHolder(light_curve=_light_curve())
    again = LightCurveHolder.model_validate_json(holder.model_dump_json())
    assert again == holder
    assert again.light_curve is not None
    assert len(again.light_curve) == 4


def test_unknown_nonlinear_state_is_masked_not_false() -> None:
    """A point with no recorded nonlinear state is masked in the column."""
    unknown = _light_curve(nonlinear=[None, False, False, False])
    assert bool(np.ma.getmaskarray(unknown["nonlinear"])[0])
    known = _light_curve()
    assert not np.ma.getmaskarray(known["nonlinear"]).any()


def test_photometry_summary_round_trips_through_json() -> None:
    """Sessions, crowding, mean flux and notes keep their values."""
    summary = PhotometrySummary(
        sessions=[
            SessionPhotometry(
                session_id="s1",
                point_count=4,
                ensemble_median_flux=5000.0 * u.adu / u.s,
                comparison_rejected_count=3,
                tie_err=0.02,
            )
        ],
        crowding=Crowding(nearest_neighbor_distance=12.0 * u.pix, nearest_neighbor_flux_ratio=0.2),
        mean_flux=1000.0 * u.adu / u.s,
        notes=["The gain was assumed to be 1 electron per ADU."],
        job_id="job-1",
    )
    again = PhotometrySummary.model_validate_json(summary.model_dump_json())
    assert again == summary
    assert again.sessions[0].tie_err == pytest.approx(0.02)
    assert again.crowding is not None
    assert again.crowding.nearest_neighbor_distance.to_value(u.pix) == pytest.approx(12.0)
    assert again.mean_flux.to_value(u.adu / u.s) == pytest.approx(1000.0)
    assert again.configuration_offsets == []
    assert again.quality is None


def test_configuration_offset_and_crowding_round_trip() -> None:
    """The small records keep their values through JSON."""
    offset = ConfigurationOffset(
        configuration_id="b",
        filter="R",
        offset_mag=0.12,
        offset_mag_err=0.01,
        reference_configuration_id="a",
        method="shared stars",
    )
    assert ConfigurationOffset.model_validate_json(offset.model_dump_json()) == offset
    crowding = Crowding(nearest_neighbor_distance=3.0 * u.pix, crowded=True)
    assert Crowding.model_validate_json(crowding.model_dump_json()) == crowding


def test_variability_round_trips_through_json() -> None:
    """One record per setup keeps its indices, p-value and searches."""
    variability = Variability(
        configuration_id="cfg-a",
        filter="L",
        point_count=4,
        time_span_days=3 / 1440.0,
        score=0.7,
        p_value=0.4,
        p_value_method="analytic",
        q_value=0.5,
        periodogram=Periodogram(best_period_days=0.5, verdict="possible", notes=["Weak peak."]),
        transit_candidate=TransitCandidate(period_days=1.2),
    )
    again = Variability.model_validate_json(variability.model_dump_json())
    assert again == variability
    assert again.periodogram is not None
    assert again.periodogram.notes == ["Weak peak."]
    assert again.notes == []


def test_variability_says_whether_the_brightness_changes() -> None:
    """The record applies the candidate rule; it is None when not judged."""
    assert Variability(score=2.0, q_value=0.001).brightness_changes is True
    assert Variability(score=2.0, q_value=0.5).brightness_changes is False
    assert Variability(score=0.8, q_value=0.001).brightness_changes is False
    assert Variability(score=2.0, q_value=0.001, reason="Too few points.").brightness_changes is None
    assert Variability(score=None, q_value=0.001).brightness_changes is None
    assert Variability(score=float("nan"), q_value=0.001).brightness_changes is None
    assert Variability(score=2.0, q_value=0.001).model_dump()["brightness_changes"] is True
