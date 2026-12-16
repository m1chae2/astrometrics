"""Tests for the storage module's NumpyEncoder and safe_json_dumps.

Both astrometricslib._internal.drivers.local_database (the targets table)
and the generic `Butler` in astrometricslib.foundation.storage (used for the
stellar catalog and friends) route every save through safe_json_dumps, so
this is the one place that decides whether a scientific value (numpy,
astropy, pandas) saved into a model's field crashes the save or degrades
safely.
"""

import json
from pathlib import Path
from typing import Any

import astropy.units as u
import numpy as np
import pandas as pd
import pytest
from pydantic import BaseModel

from astrometricslib.foundation.storage.butler import Butler, DatasetSpec
from astrometricslib.foundation.storage.local_database import safe_json_dumps


def test_safe_json_dumps_handles_numpy_scalars_and_arrays() -> None:
    """Numpy scalar and array values must round-trip as plain JSON types."""
    payload = {
        "an_int": np.int64(7),
        "a_float": np.float64(3.5),
        "an_array": np.array([1.0, 2.0, 3.0]),
    }
    decoded = json.loads(safe_json_dumps(payload))
    assert decoded == {"an_int": 7, "a_float": 3.5, "an_array": [1.0, 2.0, 3.0]}


def test_safe_json_dumps_handles_astropy_quantity() -> None:
    """A Quantity must serialize with its unit preserved, not crash."""
    payload = {"separation": 12.5 * u.arcsec}
    decoded = json.loads(safe_json_dumps(payload))
    assert decoded == {"separation": {"value": 12.5, "unit": "arcsec"}}


def test_safe_json_dumps_handles_pandas_series_and_dataframe() -> None:
    """A pandas Series/DataFrame must serialize to plain lists, not crash."""
    payload = {
        "series": pd.Series([1.0, 2.0, 3.0]),
        "frame": pd.DataFrame({"x": [1, 2], "y": [3, 4]}),
    }
    decoded = json.loads(safe_json_dumps(payload))
    assert decoded["series"] == [1.0, 2.0, 3.0]
    assert decoded["frame"] == {"x": [1, 2], "y": [3, 4]}


class _FakeConfig:
    """Minimal config stand-in exposing get_library_path()."""

    def __init__(self, library_path: str) -> None:
        self._library_path = library_path

    def get_library_path(self) -> str:
        """Return the library root path.

        Returns
        -------
        path : `str`
            The configured library root path.
        """
        return self._library_path


class _ScientificValues(BaseModel):
    """A record whose fields hold any value, as a pipeline can stash them."""

    id: str = ""
    flux: Any = None
    magnitude: Any = None
    star_data: Any = None

    def serialize(self) -> dict[str, Any]:
        """Give the record's fields, as the Butler asks.

        Returns
        -------
        data : `dict`
            The fields.
        """
        return self.model_dump()


def test_a_record_with_scientific_types_in_any_fields_round_trips(tmp_path: Path) -> None:
    """A record carrying numpy/Quantity/pandas values in its Any-typed fields.

    (flux, magnitude, star_data) must save and reload through the real
    Butler without raising -- these fields have no pydantic type
    validation, so nothing but this encoder stands between an
    un-serializable scientific value and a crash on save.
    """
    record = _ScientificValues(id="star-1")
    record.flux = 12.5 * u.arcsec
    record.magnitude = np.float64(8.2)
    record.star_data = pd.Series({"xcentroid": 10.0, "ycentroid": 20.0})

    butler = Butler(config=_FakeConfig(str(tmp_path)))
    butler.register_dataset_type(
        "scientific_values", DatasetSpec(table_name="scientific_values", model_class=_ScientificValues)
    )

    butler.put(record, "scientific_values")
    (reloaded,) = butler.get_all("scientific_values")

    assert reloaded.id == "star-1"
    assert reloaded.flux == {"value": 12.5, "unit": "arcsec"}
    assert reloaded.magnitude == pytest.approx(8.2)
    assert reloaded.star_data == [10.0, 20.0]
