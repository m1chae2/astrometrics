"""Purpose: Check that the reply budget cuts the rows of an astropy table.

Description: A heavy field may hold a `QTable` or `TimeSeries`. The shaper
cuts its rows like a list, and the columns, units and metadata stay. A small
model stands in for the real records, which do not use tables yet.
"""

import astropy.units as u
import numpy as np
import pytest
from astropy.table import QTable
from astropy.time import Time
from astropy.timeseries import TimeSeries
from specutils import Spectrum

from astrometricslib.models.astropy_fields import AstropyRecord, QTableField, TimeSeriesField
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.stellar_spectrum import StellarSpectrum
from mcp_servers.common import reply_budget
from mcp_servers.common.reply_budget import HeavyList, shape_reply


class TableHolder(AstropyRecord):
    """A model with a light curve and a feature table."""

    light_curve: TimeSeriesField
    features: QTableField


def _make_holder(rows: int) -> TableHolder:
    """Build a holder with tables of the given length.

    Parameters
    ----------
    rows : `int`
        The number of rows in each table.

    Returns
    -------
    holder : `TableHolder`
        The record.
    """
    series = TimeSeries(time=Time(np.arange(rows) + 60000.0, format="mjd"))
    series["flux"] = np.arange(rows, dtype=float) * u.electron
    series.meta["site"] = "test"
    return TableHolder(light_curve=series, features=QTable({"wave": np.arange(rows, dtype=float) * u.AA}))


@pytest.fixture
def table_heavy_lists(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make `TableHolder` a heavy model for the test."""
    entries = (HeavyList("TableHolder", ("light_curve", "features"), 0, "table rows", "Read the star."),)
    monkeypatch.setattr(reply_budget, "HEAVY_LISTS", entries)
    monkeypatch.setattr(reply_budget, "_HEAVY_BY_MODEL", {"TableHolder": entries})


def test_table_rows_are_cut_and_units_stay(table_heavy_lists: None) -> None:
    """A reply over the budget loses table rows but keeps columns and units."""
    holder = _make_holder(2000)
    shaped = shape_reply(holder, budget=2000)
    assert len(shaped.reply.light_curve) == 0
    assert shaped.reply.light_curve.colnames == ["time", "flux"]
    assert shaped.reply.light_curve["flux"].unit == u.electron
    assert shaped.reply.light_curve.meta["site"] == "test"
    assert shaped.reply.features["wave"].unit == u.AA
    assert len(holder.features) == 2000
    assert shaped.notes
    assert "table rows" in shaped.notes[0]


def test_a_small_table_is_left_alone(table_heavy_lists: None) -> None:
    """A reply that fits is returned unchanged."""
    holder = _make_holder(3)
    shaped = shape_reply(holder)
    assert shaped.reply is holder
    assert shaped.notes == ()


def _star_with_light_curve_and_spectrum(points: int) -> StellarObject:
    """Build a star whose light curve and spectrum have many points.

    Parameters
    ----------
    points : `int`
        The number of light-curve rows and spectrum samples.

    Returns
    -------
    star : `StellarObject`
        The star, with ``light_curve`` and one entry of ``spectra``.
    """
    series = TimeSeries(time=Time(np.arange(points) + 60000.0, format="mjd"))
    series["flux"] = np.arange(points, dtype=float) * u.electron
    spectrum = StellarSpectrum(
        data=Spectrum(
            spectral_axis=(4000.0 + np.arange(points)) * u.AA, flux=np.ones(points) * u.dimensionless_unscaled
        ),
        target_id="T",
        configuration_id="C",
        job_id="job",
    )
    return StellarObject(id="Vega", light_curve=series, spectra=[spectrum])


def test_a_stars_light_curve_and_spectrum_are_cut() -> None:
    """A star's table is cut to nothing and its spectrum to one sample."""
    star = _star_with_light_curve_and_spectrum(6000)

    # The reply text is the star's own serialized record, which does not hold
    # the new parts yet, so a small budget stands in for a long reply.
    shaped = shape_reply(star, budget=50)

    assert len(shaped.reply.light_curve) == 0
    assert len(shaped.reply.spectra[0].data.flux) == 1
    assert len(star.light_curve) == 6000
    assert len(star.spectra[0].data.flux) == 6000
    assert any("light curve points" in note for note in shaped.notes)
    assert any("spectrum points" in note for note in shaped.notes)


def test_parts_a_star_has_not_loaded_are_not_loaded_to_shape_the_reply() -> None:
    """A star that loads its light curve on first use is not loaded."""
    star = StellarObject(id="Vega")
    loaded: list[str] = []

    def load() -> dict[str, object]:
        """Record the read and give empty parts.

        Returns
        -------
        parts : `dict`
            No light curve and no spectra.
        """
        loaded.append("read")
        return {"light_curve": None, "spectra": []}

    star.__dict__.pop("light_curve")
    star.__dict__.pop("spectra")
    star._parts_loader = load

    shape_reply(star)

    assert loaded == []
