"""Purpose: Test the light-curve, photometry-summary and variability records.

Description: Checks that each record is built, dumps to JSON and validates
back to an equal record, that the columns of the light curve are declared,
and that the private converters fill the new records from a realistic
`PhotometryResult`. Synthetic data only.
"""

from datetime import UTC, datetime, timedelta

import astropy.units as u
import numpy as np
import pytest

from astrometricslib.models.light_curve import (
    LIGHT_CURVE_COLUMNS,
    ConfigurationOffset,
    Crowding,
    LightCurveHolder,
    PhotometrySummary,
    Variability,
    _light_curve_from_legacy,
    _LightCurvePoint,
    _photometry_summary_from_legacy,
    _variability_from_legacy,
)
from astrometricslib.models.stellar_source import (
    PeriodogramResult,
    PhotometryResult,
    SessionPhotometrySummary,
    TransitCandidate,
)

_START = datetime(2026, 11, 20, 3, 0, tzinfo=UTC)


def _legacy(count: int = 4) -> PhotometryResult:
    """Build a realistic legacy light curve of ``count`` points.

    Parameters
    ----------
    count : `int`
        The number of points.

    Returns
    -------
    legacy : `PhotometryResult`
        A light curve with errors, one non-positive flux and all indices.
    """
    fluxes = [1000.0 + 10.0 * index for index in range(count)]
    fluxes[-1] = -5.0
    return PhotometryResult(
        timestamps=[_START + timedelta(minutes=index) for index in range(count)],
        fluxes=fluxes,
        fluxes_normalized=[1.0] * count,
        fluxes_detrended=[1.0] * count,
        airmasses=[1.2] * count,
        is_saturated=[False] * count,
        flux_errors=[10.0] * count,
        fluxes_normalized_errors=[0.01] * count,
        fluxes_detrended_errors=[0.01] * count,
        time_bjd_tdb=[2461000.5 + index / 1440.0 for index in range(count)],
        time_basis="observatory position",
        nearest_neighbor_distance_px=12.0,
        nearest_neighbor_flux_ratio=0.2,
        masked_sky_fraction=0.1,
        crowded=False,
        mean_flux=1000.0,
        errors_assume_unit_gain=True,
        saturated_points_removed=2,
        generated_by_job_id="job-1",
        session_summaries=[
            SessionPhotometrySummary(
                session_id="s1",
                point_count=count,
                ensemble_median_flux=5000.0,
                comparison_rejected_count=3,
                tie_uncertainty=0.02,
            )
        ],
        excess_scatter=1.1,
        reduced_chi_square=1.3,
        stetson_j=0.2,
        variability_score=0.7,
        coefficient_of_variation=0.01,
        false_alarm_probability=0.4,
        false_discovery_q_value=0.5,
        between_session_amplitude_mag=0.03,
        between_session_significance=2.0,
        periodogram=PeriodogramResult(best_period_days=0.5, verdict="possible", note="Weak peak."),
        transit_candidate=TransitCandidate(period_days=1.2, note=""),
        not_judged_reason=None,
    )


def _points(count: int = 4) -> list[_LightCurvePoint]:
    """Build the frame context of ``count`` points on one setup and filter.

    Parameters
    ----------
    count : `int`
        The number of points.

    Returns
    -------
    points : `list` [`_LightCurvePoint`]
        One context per point.
    """
    return [
        _LightCurvePoint(
            frame_path=f"/frames/{index}.fits",
            session_id="s1",
            target_id="t1",
            configuration_id="cfg-a",
            filter="L",
            nonlinear=index == 1,
            exposure_s=10.0,
            job_id="job-1",
        )
        for index in range(count)
    ]


def test_columns_are_declared_and_match_the_built_series() -> None:
    """Every declared column is built, in order, with its unit."""
    series = _light_curve_from_legacy(_legacy(), _points())
    names = [name for name, _, _ in LIGHT_CURVE_COLUMNS]
    assert series.colnames == names
    for name, unit, meaning in LIGHT_CURVE_COLUMNS:
        assert meaning
        column = series[name]
        if isinstance(column, u.Quantity):
            assert column.unit == u.Unit(unit)
    assert LightCurveHolder.table_columns["light_curve"] == LIGHT_CURVE_COLUMNS


def test_light_curve_values() -> None:
    """Flux, magnitude, time and context columns hold the legacy values."""
    series = _light_curve_from_legacy(_legacy(), _points(), time_site="Bozeman")
    assert series.time.scale == "tdb"
    assert np.isclose(series.time.jd[1] - series.time.jd[0], 1 / 1440.0)
    assert np.isclose(series["mag"][0].value, -2.5 * np.log10(1000.0))
    assert np.isclose(series["mag_err"][0].value, 1.0857362 * 10.0 / 1000.0)
    assert np.isnan(series["mag"][3].value)
    assert np.isnan(series["mag_err"][3].value)
    assert series["exposure"].unit == u.s
    assert list(series["nonlinear"]) == [False, True, False, False]
    assert series["configuration_id"][0] == "cfg-a"
    assert series.meta["time_site"] == "Bozeman"
    assert series.meta["time_basis"] == "observatory position"


def test_missing_errors_and_airmass_are_nan_and_utc_is_the_fallback() -> None:
    """Unrecorded columns are NaN; UTC start is the time fallback."""
    legacy = PhotometryResult(timestamps=[_START], fluxes=[100.0])
    series = _light_curve_from_legacy(legacy)
    assert np.isnan(series["flux_err"][0].value)
    assert np.isnan(series["airmass"][0].value)
    assert series.time.scale == "utc"
    assert "UTC" in series.meta["time_basis"]
    assert series["frame_path"][0] == ""


def test_light_curve_round_trips_through_json() -> None:
    """The holder dumps to JSON and validates back to an equal record."""
    holder = LightCurveHolder(light_curve=_light_curve_from_legacy(_legacy(), _points()))
    again = LightCurveHolder.model_validate_json(holder.model_dump_json())
    assert again == holder
    assert again.light_curve is not None
    assert len(again.light_curve) == 4


def test_photometry_summary_from_legacy() -> None:
    """Sessions, crowding, mean flux and notes are placed."""
    summary = _photometry_summary_from_legacy(_legacy())
    assert summary.job_id == "job-1"
    assert summary.sessions[0].tie_err == pytest.approx(0.02)
    assert summary.sessions[0].ensemble_median_flux.to_value(u.adu / u.s) == pytest.approx(5000.0)
    assert summary.crowding is not None
    assert summary.crowding.nearest_neighbor_distance.to_value(u.pix) == pytest.approx(12.0)
    assert summary.mean_flux.to_value(u.adu / u.s) == pytest.approx(1000.0)
    assert summary.configuration_offsets == []
    assert summary.quality is None
    assert any("gain" in note for note in summary.notes)
    assert any("2 saturated" in note for note in summary.notes)
    assert any("3 comparison stars" in note for note in summary.notes)
    again = PhotometrySummary.model_validate_json(summary.model_dump_json())
    assert again == summary


def test_photometry_summary_without_crowding_or_job() -> None:
    """No crowding values give no crowding record; a missing job is noted."""
    summary = _photometry_summary_from_legacy(PhotometryResult(light_curve_withheld_reason="Saturated."))
    assert summary.crowding is None
    assert summary.reason == "Saturated."
    assert summary.job_id == ""
    assert any("not recorded" in note for note in summary.notes)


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


def test_variability_from_legacy_with_known_setup() -> None:
    """One record, with the setup from the frame context."""
    (variability,) = _variability_from_legacy(_legacy(), _points())
    assert variability.configuration_id == "cfg-a"
    assert variability.filter == "L"
    assert variability.point_count == 4
    assert np.isclose(variability.time_span_days, 3 / 1440.0)
    assert variability.score == pytest.approx(0.7)
    assert variability.p_value == pytest.approx(0.4)
    assert variability.p_value_method == "analytic"
    assert variability.q_value == pytest.approx(0.5)
    assert variability.q_family is None
    assert variability.periodogram is not None
    assert variability.periodogram.notes == ["Weak peak."]
    assert variability.periodogram.false_alarm_probability == pytest.approx(1.0)
    assert variability.transit_candidate is not None
    assert variability.transit_candidate.notes == []
    assert variability.notes == []
    assert Variability.model_validate_json(variability.model_dump_json()) == variability


def test_variability_from_legacy_with_unknown_or_mixed_setup() -> None:
    """Without one shared setup the fields are None and notes say so."""
    (unknown,) = _variability_from_legacy(_legacy())
    assert unknown.configuration_id is None
    assert unknown.filter is None
    assert unknown.notes
    mixed_points = _points()
    mixed_points[0] = _LightCurvePoint(configuration_id="cfg-b", filter="L")
    (mixed,) = _variability_from_legacy(_legacy(), mixed_points)
    assert mixed.configuration_id is None
    assert mixed.filter == "L"
    assert mixed.notes
    assert mixed.p_value_method == "analytic"


def test_variability_without_indices_has_no_method() -> None:
    """A light curve never searched has no p-value method."""
    (variability,) = _variability_from_legacy(PhotometryResult(not_judged_reason="Saturated."))
    assert variability.p_value is None
    assert variability.p_value_method is None
    assert variability.reason == "Saturated."
    assert variability.time_span_days is None


def test_unknown_nonlinear_state_is_masked_not_false() -> None:
    """A point with no recorded nonlinear state is masked in the column."""
    series = _light_curve_from_legacy(PhotometryResult(timestamps=[_START], fluxes=[100.0]))
    assert bool(np.ma.getmaskarray(series["nonlinear"])[0])
    known = _light_curve_from_legacy(_legacy(), _points())
    assert not np.ma.getmaskarray(known["nonlinear"]).any()
