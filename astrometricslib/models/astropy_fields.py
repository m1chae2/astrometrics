"""Purpose: Let the library's pydantic records hold astropy objects.

Description: A record can name a field's type as `SkyCoordField`, `TimeField`,
`AngleField`, `QuantityField`, `TimeSeriesField`, `QTableField` or
`SpectrumField`. The field then holds the real astropy (or specutils) object
in Python, and turns into plain JSON when the record is dumped:

* a sky position becomes ``{ra_deg, dec_deg, frame, obstime, ...}``, with
  the proper motion (how fast the star drifts across the sky) when present;
* a time becomes ``{iso, scale}``;
* an angle or quantity becomes ``{value, unit}``;
* a table becomes ``{columns, units, dtypes, time_scales, masks, meta}`` (a
  time series is a table whose first column is the time; ``masks`` holds the
  mask of each masked column, so it comes back masked with its own dtype);
* a spectrum becomes ``{spectral_axis, flux, uncertainty, mask, meta}``.

Each field has a validator that rebuilds the object from that JSON, and a
JSON schema, so ``model_json_schema()`` works. A non-finite number leaves as
``null`` (JSON has no NaN) and comes back as NaN.

`AstropyRecord` is the base class for records that use these fields. Two
tables never compare equal with ``==`` (comparing two `TimeSeries` raises
`ValueError`), so the base class compares the JSON shapes instead.

The module holds no calculation. specutils loads slowly, so it is imported
only when a spectrum is built or checked (see issue #246): importing
`astrometricslib` does not import specutils.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Any, ClassVar

import astropy.units as u
import numpy as np
from astropy.coordinates import Angle, SkyCoord
from astropy.nddata import InverseVariance, StdDevUncertainty, VarianceUncertainty
from astropy.table import Column, QTable, Table
from astropy.time import Time
from pydantic import BaseModel, ConfigDict, PlainSerializer, PlainValidator, WithJsonSchema

if TYPE_CHECKING:
    from astropy.timeseries import TimeSeries
    from specutils import Spectrum

# Digits of a second kept when a time is written as text. 9 digits is one
# nanosecond, far below the millisecond accuracy of any timestamp we record.
_TIME_PRECISION_DIGITS = 9

_FLOAT_OR_LIST = {"anyOf": [{"type": "number"}, {"type": "array", "items": {"type": "number"}}]}


@dataclass(frozen=True)
class JsonShape:
    """Mark a field's type as one astropy shape, for the TypeScript generator.

    Attributes
    ----------
    name : `str`
        The TypeScript interface that describes the JSON, such as
        ``"SkyCoordJson"``.
    python_name : `str`
        The astropy class the field holds, such as ``"SkyCoord"``, for the
        reference pages.
    """

    name: str
    python_name: str


def _clean_number(value: Any) -> Any:
    """Make one number JSON-safe: NaN and infinity become `None`.

    Parameters
    ----------
    value : `Any`
        A Python or NumPy scalar, or any other value.

    Returns
    -------
    clean : `Any`
        A plain Python value.
    """
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and not np.isfinite(value):
        return None
    return value


def _array_to_json(values: Any) -> Any:
    """Turn a scalar or an array into plain lists of JSON-safe numbers.

    Parameters
    ----------
    values : `Any`
        A scalar, `numpy.ndarray` or `numpy.ma.MaskedArray`.

    Returns
    -------
    plain : `Any`
        A scalar, or a (nested) list. Non-finite and masked values are `None`.
    """
    if isinstance(values, np.ma.MaskedArray):
        values = values.astype(object).filled(None) if values.dtype.kind in "fiub" else values.filled("")
    array = np.asarray(values)
    if array.ndim == 0:
        return _clean_number(array.item())
    return [_array_to_json(item) for item in array]


def _array_from_json(values: Any, dtype: str | None = None) -> np.ndarray:
    """Rebuild an array from the lists `_array_to_json` made.

    Parameters
    ----------
    values : `Any`
        A scalar or (nested) list; `None` stands for NaN.
    dtype : `str`, optional
        The array's dtype name. Floats when omitted and the values are
        numbers.

    Returns
    -------
    array : `numpy.ndarray`
        The array.
    """
    if dtype is not None and np.dtype(dtype).kind in "fc":
        return (
            np.array(values, dtype=object).astype(float)
            if _has_none(values)
            else np.array(values, dtype=dtype)
        )
    if _has_none(values):
        return np.array(values, dtype=object).astype(float)
    return np.array(values, dtype=dtype) if dtype is not None else np.array(values)


def _masked_array_from_json(values: Any, mask: Any, dtype: str | None) -> np.ma.MaskedArray:
    """Rebuild a masked array, keeping its dtype and its mask.

    A masked value is written as `None` (or an empty string), which no
    boolean or integer array can hold, so the masked slots are filled with a
    placeholder (0 or an empty string) before the dtype is applied; the mask
    hides the placeholder. A `None` that is not masked is a non-finite float
    and comes back as NaN.

    Parameters
    ----------
    values : `Any`
        A (nested) list from `_array_to_json`.
    mask : `Any`
        A list of booleans of the same shape; True marks a masked value.
    dtype : `str`, optional
        The array's dtype name. Taken from the values when omitted.

    Returns
    -------
    array : `numpy.ma.MaskedArray`
        The masked array.
    """
    data = np.array(values, dtype=object)
    mask_array = np.array(mask, dtype=bool)
    resolved = np.dtype(dtype) if dtype is not None else None
    placeholder: Any = "" if resolved is not None and resolved.kind in "USO" else 0
    is_none = np.equal(data, None)
    data[is_none & mask_array] = placeholder
    data[is_none & ~mask_array] = np.nan
    return np.ma.MaskedArray(data.astype(resolved) if resolved is not None else data, mask=mask_array)


def _has_none(values: Any) -> bool:
    """Say whether a (nested) list holds `None`.

    Parameters
    ----------
    values : `Any`
        A scalar or list.

    Returns
    -------
    has_none : `bool`
        True when any element is `None`.
    """
    if isinstance(values, list):
        return any(_has_none(item) for item in values)
    return values is None


def _meta_to_json(meta: Any) -> dict[str, Any]:
    """Make a table's metadata JSON-safe.

    Parameters
    ----------
    meta : `Any`
        A mapping (an `OrderedDict` in astropy tables).

    Returns
    -------
    plain : `dict` [`str`, `Any`]
        Mappings, lists, strings, numbers and booleans kept; NumPy values
        converted; anything else (a `Time`, a `Quantity`) written as text.
    """

    def convert(value: Any) -> Any:
        """Convert one metadata value.

        Parameters
        ----------
        value : `Any`
            A metadata value.

        Returns
        -------
        plain : `Any`
            The JSON-safe form.
        """
        if isinstance(value, dict):
            return {str(key): convert(item) for key, item in value.items()}
        if isinstance(value, list | tuple):
            return [convert(item) for item in value]
        if isinstance(value, np.ndarray):
            return convert(value.tolist())
        if isinstance(value, str | bool | int | type(None)):
            return value
        if isinstance(value, float | np.generic):
            return _clean_number(value)
        return str(value)

    return {str(key): convert(item) for key, item in dict(meta or {}).items()}


# --- SkyCoord ---------------------------------------------------------------


def _stable_angle_json(values: Any) -> Any:
    """Write sky-position numbers so a round trip returns the same text.

    A `SkyCoord` keeps its position as Cartesian numbers, so reading
    ``ra`` back can differ in the 16th digit. Rounding to 12 significant
    digits (far below any measurement error: 1e-12 degrees is 4e-9
    arcseconds) makes the JSON stable.

    Parameters
    ----------
    values : `Any`
        A scalar or array of numbers.

    Returns
    -------
    plain : `Any`
        The rounded numbers as plain Python values.
    """
    plain = _array_to_json(values)
    if isinstance(plain, list):
        return [_stable_angle_json(item) for item in plain]
    return None if plain is None else float(f"{plain:.12g}")


def _skycoord_to_json(coordinate: SkyCoord) -> dict[str, Any]:
    """Write a sky position as JSON.

    Parameters
    ----------
    coordinate : `astropy.coordinates.SkyCoord`
        The position (scalar or array), in a frame with spherical data.

    Returns
    -------
    shape : `dict` [`str`, `Any`]
        ``ra_deg``, ``dec_deg``, ``frame`` (the frame's name), ``obstime``
        (ISO text, or `None`) and, when the coordinate has one,
        ``pm_ra_cosdec_mas_yr`` and ``pm_dec_mas_yr``.
    """
    spherical = coordinate.spherical
    shape: dict[str, Any] = {
        "ra_deg": _stable_angle_json(spherical.lon.to_value(u.deg)),
        "dec_deg": _stable_angle_json(spherical.lat.to_value(u.deg)),
        "frame": coordinate.frame.name,
        "obstime": None,
    }
    obstime = getattr(coordinate, "obstime", None)
    if obstime is not None:
        shape["obstime"] = _time_to_json(obstime)
    if coordinate.frame.data.differentials:
        shape["pm_ra_cosdec_mas_yr"] = _stable_angle_json(coordinate.pm_ra_cosdec.to_value(u.mas / u.yr))
        shape["pm_dec_mas_yr"] = _stable_angle_json(coordinate.pm_dec.to_value(u.mas / u.yr))
    return shape


def _skycoord_from_json(value: Any) -> SkyCoord:
    """Rebuild a sky position from `_skycoord_to_json`'s shape.

    Parameters
    ----------
    value : `SkyCoord` or `dict`
        An existing coordinate (returned as is) or its JSON shape.

    Returns
    -------
    coordinate : `astropy.coordinates.SkyCoord`
        The position.
    """
    if isinstance(value, SkyCoord):
        return value
    keyword_arguments: dict[str, Any] = {
        "ra": _array_from_json(value["ra_deg"], "float64") * u.deg,
        "dec": _array_from_json(value["dec_deg"], "float64") * u.deg,
        "frame": value.get("frame", "icrs"),
    }
    if value.get("obstime") is not None:
        keyword_arguments["obstime"] = _time_from_json(value["obstime"])
    if value.get("pm_ra_cosdec_mas_yr") is not None:
        keyword_arguments["pm_ra_cosdec"] = (
            _array_from_json(value["pm_ra_cosdec_mas_yr"], "float64") * u.mas / u.yr
        )
        keyword_arguments["pm_dec"] = _array_from_json(value["pm_dec_mas_yr"], "float64") * u.mas / u.yr
    return SkyCoord(**keyword_arguments)


# --- Time -------------------------------------------------------------------


def _time_to_json(time: Time) -> dict[str, Any]:
    """Write a time as JSON.

    Parameters
    ----------
    time : `astropy.time.Time`
        The time (scalar or array).

    Returns
    -------
    shape : `dict` [`str`, `Any`]
        ``iso`` (ISO text, one string or a list) and ``scale`` (such as
        ``"utc"`` or ``"tdb"``).
    """
    text = time.copy()
    text.precision = _TIME_PRECISION_DIGITS
    iso = text.isot
    return {"iso": iso.tolist() if isinstance(iso, np.ndarray) else str(iso), "scale": time.scale}


def _time_from_json(value: Any) -> Time:
    """Rebuild a time from `_time_to_json`'s shape.

    Parameters
    ----------
    value : `Time` or `dict`
        An existing time (returned as is) or its JSON shape.

    Returns
    -------
    time : `astropy.time.Time`
        The time.
    """
    if isinstance(value, Time):
        return value
    return Time(value["iso"], format="isot", scale=value["scale"], precision=_TIME_PRECISION_DIGITS)


# --- Angle and Quantity -----------------------------------------------------


def _quantity_to_json(quantity: u.Quantity) -> dict[str, Any]:
    """Write a quantity (or an angle) as JSON.

    Parameters
    ----------
    quantity : `astropy.units.Quantity`
        The value with its unit.

    Returns
    -------
    shape : `dict` [`str`, `Any`]
        ``value`` (a number or list) and ``unit`` (the unit's text; an empty
        string for a dimensionless value).
    """
    return {"value": _array_to_json(quantity.value), "unit": quantity.unit.to_string()}


def _quantity_from_json(value: Any) -> u.Quantity:
    """Rebuild a quantity from `_quantity_to_json`'s shape.

    Parameters
    ----------
    value : `Quantity` or `dict`
        An existing quantity (returned as is) or its JSON shape.

    Returns
    -------
    quantity : `astropy.units.Quantity`
        The quantity.
    """
    if isinstance(value, u.Quantity):
        return value
    return u.Quantity(_array_from_json(value["value"], "float64"), u.Unit(value["unit"]))


def _angle_from_json(value: Any) -> Angle:
    """Rebuild an angle from `_quantity_to_json`'s shape.

    Parameters
    ----------
    value : `Angle` or `dict`
        An existing angle (returned as is) or its JSON shape.

    Returns
    -------
    angle : `astropy.coordinates.Angle`
        The angle.
    """
    if isinstance(value, Angle):
        return value
    return Angle(_quantity_from_json(value))


# --- Tables and time series -------------------------------------------------


def _table_to_json(table: Table) -> dict[str, Any]:
    """Write a table (or time series) as JSON, one list per column.

    Parameters
    ----------
    table : `astropy.table.Table`
        A `QTable`, or a `TimeSeries` (a `QTable` whose first column is
        ``time``).

    Returns
    -------
    shape : `dict` [`str`, `Any`]
        ``columns`` (name to list of values), ``units`` (name to unit text
        or `None`), ``dtypes`` (name to NumPy dtype text, for a plain
        column), ``time_scales`` (name to time scale, for a time column;
        its values are ISO text), ``masks`` (name to list of booleans, for a
        masked column only; True marks a masked value) and ``meta``.
    """
    columns: dict[str, Any] = {}
    units: dict[str, str | None] = {}
    dtypes: dict[str, str] = {}
    time_scales: dict[str, str] = {}
    masks: dict[str, Any] = {}
    for name in table.colnames:
        column = table[name]
        units[name] = None
        if isinstance(column, Time):
            shape = _time_to_json(column)
            columns[name] = shape["iso"]
            time_scales[name] = shape["scale"]
        elif isinstance(column, u.Quantity):
            columns[name] = _array_to_json(column.value)
            units[name] = column.unit.to_string()
            dtypes[name] = str(column.dtype)
        else:
            columns[name] = _array_to_json(column)
            if isinstance(column, np.ma.MaskedArray):
                masks[name] = np.ma.getmaskarray(column).tolist()
            if isinstance(column, Column):
                unit = column.unit
                units[name] = None if unit is None else unit.to_string()
            dtypes[name] = str(np.asarray(column).dtype)
    return {
        "columns": columns,
        "units": units,
        "dtypes": dtypes,
        "time_scales": time_scales,
        "masks": masks,
        "meta": _meta_to_json(table.meta),
    }


def _table_from_json(value: Any, table_class: Callable[..., Table]) -> Table:
    """Rebuild a table from `_table_to_json`'s shape.

    Parameters
    ----------
    value : `dict`
        The JSON shape.
    table_class : `callable`
        `QTable` or `TimeSeries`.

    Returns
    -------
    table : `astropy.table.Table`
        The table, with its units, time columns and metadata.
    """
    columns: dict[str, Any] = {}
    time_scales = value.get("time_scales", {})
    dtypes = value.get("dtypes", {})
    masks = value.get("masks", {})
    for name, values in value["columns"].items():
        unit = value.get("units", {}).get(name)
        if name in time_scales:
            columns[name] = Time(
                values, format="isot", scale=time_scales[name], precision=_TIME_PRECISION_DIGITS
            )
        elif name in masks:
            columns[name] = _masked_array_from_json(values, masks[name], dtypes.get(name))
        else:
            array = _array_from_json(values, dtypes.get(name))
            columns[name] = u.Quantity(array, u.Unit(unit)) if unit is not None else array
    table = table_class(columns) if table_class is QTable else _build_time_series(columns, table_class)
    table.meta.update(value.get("meta", {}))
    return table


def _build_time_series(columns: dict[str, Any], table_class: Callable[..., Table]) -> Table:
    """Build a `TimeSeries` from its columns, the first being the times.

    Parameters
    ----------
    columns : `dict` [`str`, `Any`]
        Column name to values. A column named ``time`` holds the `Time`.
    table_class : `callable`
        `TimeSeries`.

    Returns
    -------
    series : `astropy.timeseries.TimeSeries`
        The series.
    """
    others = {name: values for name, values in columns.items() if name != "time"}
    series = table_class(time=columns["time"])
    for name, values in others.items():
        series[name] = values
    return series


def _timeseries_from_json(value: Any) -> TimeSeries:
    """Rebuild a time series from `_table_to_json`'s shape.

    Parameters
    ----------
    value : `TimeSeries` or `dict`
        An existing series (returned as is) or its JSON shape.

    Returns
    -------
    series : `astropy.timeseries.TimeSeries`
        The series.
    """
    from astropy.timeseries import TimeSeries as TimeSeriesClass

    if isinstance(value, TimeSeriesClass):
        return value
    return _table_from_json(value, TimeSeriesClass)  # type: ignore[return-value]


def _qtable_from_json(value: Any) -> QTable:
    """Rebuild a `QTable` from `_table_to_json`'s shape.

    Parameters
    ----------
    value : `QTable` or `dict`
        An existing table (returned as is) or its JSON shape.

    Returns
    -------
    table : `astropy.table.QTable`
        The table.
    """
    if isinstance(value, QTable):
        return value
    return _table_from_json(value, QTable)  # type: ignore[return-value]


# --- Spectrum ---------------------------------------------------------------

_UNCERTAINTY_KINDS: dict[str, type] = {
    "std": StdDevUncertainty,
    "var": VarianceUncertainty,
    "ivar": InverseVariance,
}
"""The uncertainty classes a spectrum may carry, by their JSON name."""


def _spectrum_to_json(spectrum: Spectrum) -> dict[str, Any]:
    """Write a specutils `Spectrum` as JSON.

    Parameters
    ----------
    spectrum : `specutils.Spectrum`
        A one-dimensional spectrum.

    Returns
    -------
    shape : `dict` [`str`, `Any`]
        ``spectral_axis`` and ``flux`` (each ``{value, unit}``),
        ``uncertainty`` (``{kind, value}`` in the flux unit, or `None`),
        ``mask`` (list of booleans, or `None`) and ``meta``.

    Raises
    ------
    ValueError
        If the uncertainty is not a standard deviation, variance or inverse
        variance.
    """
    uncertainty = None
    if spectrum.uncertainty is not None:
        kind = next(
            (name for name, cls in _UNCERTAINTY_KINDS.items() if isinstance(spectrum.uncertainty, cls)), None
        )
        if kind is None:
            message = f"Cannot write an uncertainty of type {type(spectrum.uncertainty).__name__}."
            raise ValueError(message)
        uncertainty = {"kind": kind, "value": _array_to_json(np.asarray(spectrum.uncertainty.array))}
    mask = None if spectrum.mask is None else [bool(item) for item in np.asarray(spectrum.mask)]
    return {
        "spectral_axis": _quantity_to_json(spectrum.spectral_axis),
        "flux": _quantity_to_json(spectrum.flux),
        "uncertainty": uncertainty,
        "mask": mask,
        "meta": _meta_to_json(spectrum.meta),
    }


def _spectrum_from_json(value: Any) -> Spectrum:
    """Rebuild a specutils `Spectrum` from `_spectrum_to_json`'s shape.

    Parameters
    ----------
    value : `Spectrum` or `dict`
        An existing spectrum (returned as is) or its JSON shape.

    Returns
    -------
    spectrum : `specutils.Spectrum`
        The spectrum.
    """
    from specutils import Spectrum as SpectrumClass  # lazy: slow to import

    if isinstance(value, SpectrumClass):
        return value
    flux = _quantity_from_json(value["flux"])
    uncertainty = None
    if value.get("uncertainty") is not None:
        uncertainty_class = _UNCERTAINTY_KINDS[value["uncertainty"]["kind"]]
        uncertainty = uncertainty_class(
            _array_from_json(value["uncertainty"]["value"], "float64"), unit=flux.unit
        )
    mask = None if value.get("mask") is None else np.array(value["mask"], dtype=bool)
    return SpectrumClass(
        spectral_axis=_quantity_from_json(value["spectral_axis"]),
        flux=flux,
        uncertainty=uncertainty,
        mask=mask,
        meta=dict(value.get("meta", {})),
    )


def _is_spectrum(value: Any) -> bool:
    """Say whether a value is a specutils spectrum, without importing it.

    Parameters
    ----------
    value : `Any`
        Any value.

    Returns
    -------
    is_spectrum : `bool`
        True when the value is a ``specutils.Spectrum`` or a subclass.
    """
    return any(
        cls.__module__.startswith("specutils") and cls.__name__ == "Spectrum" for cls in type(value).__mro__
    )


# --- Pydantic field types ---------------------------------------------------


def _schema(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    """Build a small JSON schema for an object.

    Parameters
    ----------
    properties : `dict` [`str`, `Any`]
        The property schemas.
    required : `list` [`str`]
        The required property names.

    Returns
    -------
    schema : `dict` [`str`, `Any`]
        The schema.
    """
    return {"type": "object", "properties": properties, "required": required}


_NULLABLE_TEXT = {"anyOf": [{"type": "string"}, {"type": "null"}]}
_TIME_SCHEMA = _schema(
    {
        "iso": {"anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}]},
        "scale": {"type": "string"},
    },
    ["iso", "scale"],
)
_QUANTITY_SCHEMA = _schema({"value": _FLOAT_OR_LIST, "unit": {"type": "string"}}, ["value", "unit"])
_SKYCOORD_SCHEMA = _schema(
    {
        "ra_deg": _FLOAT_OR_LIST,
        "dec_deg": _FLOAT_OR_LIST,
        "frame": {"type": "string"},
        "obstime": {"anyOf": [_TIME_SCHEMA, {"type": "null"}]},
        "pm_ra_cosdec_mas_yr": _FLOAT_OR_LIST,
        "pm_dec_mas_yr": _FLOAT_OR_LIST,
    },
    ["ra_deg", "dec_deg", "frame"],
)
_TABLE_SCHEMA = _schema(
    {
        "columns": {"type": "object"},
        "units": {"type": "object", "additionalProperties": _NULLABLE_TEXT},
        "dtypes": {"type": "object", "additionalProperties": {"type": "string"}},
        "time_scales": {"type": "object", "additionalProperties": {"type": "string"}},
        "masks": {"type": "object"},
        "meta": {"type": "object"},
    },
    ["columns", "units"],
)
_SPECTRUM_SCHEMA = _schema(
    {
        "spectral_axis": _QUANTITY_SCHEMA,
        "flux": _QUANTITY_SCHEMA,
        "uncertainty": {
            "anyOf": [
                _schema(
                    {"kind": {"enum": ["std", "var", "ivar"]}, "value": _FLOAT_OR_LIST}, ["kind", "value"]
                ),
                {"type": "null"},
            ]
        },
        "mask": {"anyOf": [{"type": "array", "items": {"type": "boolean"}}, {"type": "null"}]},
        "meta": {"type": "object"},
    },
    ["spectral_axis", "flux"],
)

SkyCoordField = Annotated[
    SkyCoord,
    PlainValidator(_skycoord_from_json),
    PlainSerializer(_skycoord_to_json),
    WithJsonSchema(_SKYCOORD_SCHEMA),
    JsonShape("SkyCoordJson", "SkyCoord"),
]
"""A sky position with its epoch and, when present, proper motion."""

TimeField = Annotated[
    Time,
    PlainValidator(_time_from_json),
    PlainSerializer(_time_to_json),
    WithJsonSchema(_TIME_SCHEMA),
    JsonShape("TimeJson", "Time"),
]
"""An astropy time with its scale."""

AngleField = Annotated[
    Angle,
    PlainValidator(_angle_from_json),
    PlainSerializer(_quantity_to_json),
    WithJsonSchema(_QUANTITY_SCHEMA),
    JsonShape("QuantityJson", "Angle"),
]
"""An angle, written as ``{value, unit}``."""

QuantityField = Annotated[
    u.Quantity,
    PlainValidator(_quantity_from_json),
    PlainSerializer(_quantity_to_json),
    WithJsonSchema(_QUANTITY_SCHEMA),
    JsonShape("QuantityJson", "Quantity"),
]
"""A number or array with a unit, written as ``{value, unit}``."""

if TYPE_CHECKING:
    TimeSeriesField = Annotated[TimeSeries, JsonShape("TableJson", "TimeSeries")]
else:
    TimeSeriesField = Annotated[
        Any,
        PlainValidator(_timeseries_from_json),
        PlainSerializer(_table_to_json),
        WithJsonSchema(_TABLE_SCHEMA),
        JsonShape("TableJson", "TimeSeries"),
    ]
"""An astropy `TimeSeries`: a table whose ``time`` column leads."""

QTableField = Annotated[
    QTable,
    PlainValidator(_qtable_from_json),
    PlainSerializer(_table_to_json),
    WithJsonSchema(_TABLE_SCHEMA),
    JsonShape("TableJson", "QTable"),
]
"""An astropy `QTable`: columns with units, plus metadata."""

if TYPE_CHECKING:
    SpectrumField = Annotated[Spectrum, JsonShape("SpectrumJson", "Spectrum")]
else:
    SpectrumField = Annotated[
        Any,
        PlainValidator(_spectrum_from_json),
        PlainSerializer(_spectrum_to_json),
        WithJsonSchema(_SPECTRUM_SCHEMA),
        JsonShape("SpectrumJson", "Spectrum"),
    ]
"""A specutils `Spectrum`, held inside a record (never subclassed)."""

ASTROPY_JSON_SHAPES: dict[str, str] = {
    "SkyCoordJson": (
        "{ ra_deg: number | number[]; dec_deg: number | number[]; frame: string; "
        "obstime: TimeJson | null; pm_ra_cosdec_mas_yr?: number | number[]; "
        "pm_dec_mas_yr?: number | number[] }"
    ),
    "TimeJson": "{ iso: string | string[]; scale: string }",
    "QuantityJson": "{ value: number | null | (number | null)[]; unit: string }",
    "TableJson": (
        "{ columns: Record<string, any[]>; units: Record<string, string | null>; "
        "dtypes: Record<string, string>; time_scales: Record<string, string>; "
        "masks?: Record<string, any[]>; meta: Record<string, any> }"
    ),
    "SpectrumJson": (
        "{ spectral_axis: QuantityJson; flux: QuantityJson; "
        "uncertainty: { kind: 'std' | 'var' | 'ivar'; value: (number | null)[] } | null; "
        "mask: boolean[] | null; meta: Record<string, any> }"
    ),
}
"""The TypeScript text of each JSON shape, by the name `JsonShape` carries."""


def json_shape_of(annotation: Any) -> JsonShape | None:
    """Find the JSON shape a field annotation carries, if any.

    Parameters
    ----------
    annotation : `Any`
        A type annotation, such as `SkyCoordField`.

    Returns
    -------
    shape : `JsonShape` or `None`
        The shape, or `None` for any other annotation.
    """
    for item in getattr(annotation, "__metadata__", ()):
        if isinstance(item, JsonShape):
            return item
    return None


def json_shape_name(annotation: Any) -> str | None:
    """Find the TypeScript name of the JSON shape an annotation carries.

    Parameters
    ----------
    annotation : `Any`
        A type annotation, such as `SkyCoordField`.

    Returns
    -------
    name : `str` or `None`
        The TypeScript interface name, or `None` for any other annotation.
    """
    shape = json_shape_of(annotation)
    return None if shape is None else shape.name


def values_equal(first: Any, second: Any) -> bool:
    """Compare two field values by value, tables included.

    Parameters
    ----------
    first, second : `Any`
        Two values, each a plain value or one of the astropy types above.

    Returns
    -------
    equal : `bool`
        True when their JSON shapes match (so two tables with the same
        columns, units and metadata are equal, which ``==`` cannot say).
    """
    return _to_comparable(first) == _to_comparable(second)


def _to_comparable(value: Any) -> Any:
    """Turn an astropy value into its JSON shape; leave any other value alone.

    Parameters
    ----------
    value : `Any`
        Any value.

    Returns
    -------
    comparable : `Any`
        Something that ``==`` compares by value.
    """
    if isinstance(value, SkyCoord):
        return _skycoord_to_json(value)
    if isinstance(value, Time):
        return _time_to_json(value)
    if isinstance(value, u.Quantity):
        return _quantity_to_json(value)
    if isinstance(value, Table):
        return _table_to_json(value)
    if _is_spectrum(value):
        return _spectrum_to_json(value)
    if isinstance(value, list | tuple):
        return [_to_comparable(item) for item in value]
    if isinstance(value, dict):
        return {key: _to_comparable(item) for key, item in value.items()}
    return value


class AstropyRecord(BaseModel):
    """Base class of records that hold astropy objects in their fields.

    The fields use the `*Field` types of this module. Two records compare
    equal when each field matches by value (`values_equal`), so a record with
    a table can be compared, which plain pydantic equality cannot do.
    """

    model_config: ClassVar[ConfigDict] = ConfigDict(arbitrary_types_allowed=True)

    table_columns: ClassVar[dict[str, tuple[tuple[str, str, str], ...]]] = {}
    """The columns of each table field, for the reference pages.

    Keys are field names. Each value lists one ``(name, unit, meaning)`` row
    per column; the unit is text such as ``"electron"`` or ``"Angstrom"``
    (empty for a column without a unit). A subclass that has a table field
    sets this, and the reference generator prints it as a column table.
    """

    def __eq__(self, other: object) -> bool:
        """Compare two records field by field, by value.

        Parameters
        ----------
        other : `object`
            The other record.

        Returns
        -------
        equal : `bool`
            True when it is the same class and every field is equal.
        """
        if type(other) is not type(self):
            return NotImplemented
        return all(
            values_equal(getattr(self, name), getattr(other, name)) for name in type(self).model_fields
        )

    __hash__ = None  # type: ignore[assignment]
