"""Purpose: Test that the reference generator prints a table's columns.

Description: ``build/documentation/library_result_fields.py`` writes one
field table per result model. A field that holds a `QTable` or `TimeSeries`
also gets a column table (name, unit, meaning) from the model's
``table_columns`` declaration. A small model stands in for the real results.
"""

import importlib.util
from pathlib import Path
from types import ModuleType
from typing import ClassVar

import pytest

from astrometricslib.models.astropy_fields import AstropyRecord, QTableField, SkyCoordField, TimeSeriesField

pytestmark = pytest.mark.linux_only(
    reason="the documentation is built on Linux only, and its packages are not installed on Windows"
)

GENERATOR = Path(__file__).resolve().parents[2] / "build" / "documentation" / "library_result_fields.py"


class _Star(AstropyRecord):
    """A small star record with a light curve and a feature table."""

    sky: SkyCoordField
    light_curve: TimeSeriesField | None = None
    features: QTableField
    table_columns: ClassVar[dict[str, tuple[tuple[str, str, str], ...]]] = {
        "light_curve": (
            ("time", "", "Mid-exposure time (BJD_TDB)."),
            ("flux", "electron", "Summed brightness."),
        ),
    }


def _load_generator() -> ModuleType:
    """Load the reference generator as a module.

    Returns
    -------
    generator : `module`
        The loaded ``library_result_fields`` module.
    """
    spec = importlib.util.spec_from_file_location("library_result_fields_under_test", GENERATOR)
    assert spec is not None and spec.loader is not None
    generator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(generator)
    return generator


def test_a_table_field_gets_a_column_table() -> None:
    """The declared columns are printed with their units and meanings."""
    text = "\n".join(_load_generator().render_model(_Star))
    assert "``light_curve``" in text
    assert "``TimeSeries | None``" in text
    assert "``SkyCoord``" in text
    assert ".. rubric:: _Star.light_curve columns" in text
    assert "``flux``" in text
    assert "electron" in text
    assert "Summed brightness." in text


def test_a_table_field_without_declared_columns_has_no_column_table() -> None:
    """Only a field that declares columns gets a column table."""
    text = "\n".join(_load_generator().render_model(_Star))
    assert "_Star.features columns" not in text
