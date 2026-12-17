"""Purpose: Test the astropy field types that let records hold astropy objects.

Description: Each field type must dump to JSON, validate back to an equal
object, give a JSON schema, compare by value inside a record, and copy. Also
checks that importing `astrometricslib` does not import specutils. Synthetic
data only.
"""

import json
import subprocess
import sys

import astropy.units as u
import numpy as np
import pytest
from astropy.coordinates import Angle, SkyCoord
from astropy.nddata import StdDevUncertainty
from astropy.table import QTable
from astropy.time import Time
from astropy.timeseries import TimeSeries
from specutils import Spectrum

from astrometricslib.models.astropy_fields import (
    AngleField,
    AstropyRecord,
    QTableField,
    QuantityField,
    SkyCoordField,
    SpectrumField,
    TimeField,
    TimeSeriesField,
    json_shape_name,
    values_equal,
)


class _Record(AstropyRecord):
    """A record with one field of each astropy type."""

    sky: SkyCoordField
    when: TimeField
    angle: AngleField
    quantity: QuantityField
    series: TimeSeriesField
    table: QTableField
    spectrum: SpectrumField


def _make_record() -> _Record:
    """Build a record with synthetic values.

    Returns
    -------
    record : `_Record`
        The record.
    """
    series = TimeSeries(time=Time(["2026-01-01T00:00:00", "2026-01-01T01:00:00"], scale="utc"))
    series["flux"] = [1.0, np.nan] * u.electron
    series["id"] = [1, 2]
    series.meta["site"] = "test"
    table = QTable({
        "name": ["a", "b"],
        "depth": [0.1, 0.2] * u.dimensionless_unscaled,
        "wave": [5000.0, 6000.0] * u.AA,
    })
    spectrum = Spectrum(
        spectral_axis=np.array([4000.0, 5000.0, 6000.0]) * u.AA,
        flux=np.array([1.0, 2.0, 3.0]) * u.Jy,
        uncertainty=StdDevUncertainty(np.array([0.1, 0.1, 0.2]), unit=u.Jy),
        mask=np.array([False, False, True]),
    )
    return _Record(
        sky=SkyCoord(
            ra=10.0 * u.deg,
            dec=-5.0 * u.deg,
            pm_ra_cosdec=3.0 * u.mas / u.yr,
            pm_dec=-2.0 * u.mas / u.yr,
            obstime=Time(2016.0, format="jyear"),
        ),
        when=Time("2026-12-15T01:02:03.123456", scale="tdb"),
        angle=Angle(1.5 * u.arcsec),
        quantity=[1.0, 2.0] * u.s,
        series=series,
        table=table,
        spectrum=spectrum,
    )


def test_round_trip_through_json_keeps_every_field() -> None:
    """Dump to JSON text and validate back to an equal record."""
    record = _make_record()
    text = json.dumps(record.model_dump())
    restored = _Record.model_validate(json.loads(text))
    assert restored == record
    assert restored.sky.pm_ra_cosdec.to_value(u.mas / u.yr) == pytest.approx(3.0)
    assert restored.sky.obstime is not None
    assert restored.when.scale == "tdb"
    assert isinstance(restored.angle, Angle)
    assert restored.quantity.unit == u.s
    assert restored.series.colnames == ["time", "flux", "id"]
    assert np.isnan(restored.series["flux"][1].value)
    assert restored.series.meta["site"] == "test"
    assert restored.table["wave"].unit == u.AA
    assert list(restored.table["name"]) == ["a", "b"]
    assert restored.spectrum.uncertainty is not None
    assert list(restored.spectrum.mask) == [False, False, True]


def test_dump_is_plain_json_even_with_nan() -> None:
    """The dump has no astropy objects and no NaN."""
    json.dumps(_make_record().model_dump(), allow_nan=False)


def test_json_schema_is_available() -> None:
    """`model_json_schema` works for a record with every type."""
    schema = _Record.model_json_schema()
    assert set(schema["properties"]) == {"sky", "when", "angle", "quantity", "series", "table", "spectrum"}


def test_equality_compares_tables_by_value() -> None:
    """Records with equal tables are equal; a changed cell differs."""
    first, second = _make_record(), _make_record()
    assert first == second
    second.table["depth"][0] = 0.5 * u.dimensionless_unscaled
    assert first != second
    assert values_equal(first.series, _make_record().series)


def test_model_copy_works() -> None:
    """`model_copy` gives an equal record, and an update replaces a field."""
    record = _make_record()
    assert record.model_copy() == record
    changed = record.model_copy(update={"quantity": [9.0] * u.s})
    assert changed != record
    assert record.model_copy(deep=True) == record


def test_json_shape_name_marks_the_types() -> None:
    """Each field type names its TypeScript shape."""
    assert json_shape_name(SkyCoordField) == "SkyCoordJson"
    assert json_shape_name(TimeSeriesField) == "TableJson"
    assert json_shape_name(SpectrumField) == "SpectrumJson"
    assert json_shape_name(int) is None


def test_masked_columns_keep_their_masks_and_dtypes() -> None:
    """Bool, float and string columns come back masked, same dtype."""
    table = QTable()
    table["flag"] = np.ma.MaskedArray([True, False, True], mask=[False, True, False])
    table["flux"] = np.ma.MaskedArray([1.5, 2.5, np.nan], mask=[True, False, False])
    table["label"] = np.ma.MaskedArray(["a", "bb", "c"], mask=[False, False, True])
    table["plain"] = [1, 2, 3]
    shape = json.loads(json.dumps(_RecordTable(table=table).model_dump(mode="json")))
    restored = _RecordTable.model_validate(shape).table
    for name in ("flag", "flux", "label"):
        assert isinstance(restored[name], np.ma.MaskedArray), name
        assert restored[name].dtype == table[name].dtype, name
        assert restored[name].mask.tolist() == table[name].mask.tolist(), name
    assert restored["flag"].tolist() == [True, None, True]
    assert restored["label"].tolist() == ["a", "bb", None]
    assert restored["flux"][1] == pytest.approx(2.5)
    assert np.isnan(restored["flux"][2])
    assert not isinstance(restored["plain"], np.ma.MaskedArray)


class _RecordTable(AstropyRecord):
    """A record with one table field."""

    table: QTableField


def test_importing_the_library_does_not_import_specutils() -> None:
    """A fresh interpreter that imports `astrometricslib` has no specutils."""
    code = "import sys, astrometricslib; print('specutils' in sys.modules)"
    result = subprocess.run([sys.executable, "-c", code], check=True, capture_output=True, text=True)
    assert result.stdout.strip() == "False"
