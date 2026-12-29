"""Purpose: Check that the type generator writes astropy fields as shapes.

Description: A record field typed `SkyCoordField`, `QTableField` and the
other astropy field types must become the JSON shape those types dump to
(`SkyCoordJson`, `TableJson`, ...), not `any`. A small model stands in for the
real records, which do not use the types yet.
"""

import importlib.util
from pathlib import Path
from types import ModuleType

from astrometricslib.models.astropy_fields import (
    AstropyRecord,
    QTableField,
    QuantityField,
    SkyCoordField,
    SpectrumField,
    TimeSeriesField,
)

GENERATOR = Path(__file__).resolve().parents[2] / "build" / "codegen" / "generate_types.py"


class _SmallRecord(AstropyRecord):
    """A small model with one field of several astropy types."""

    sky: SkyCoordField
    light_curve: TimeSeriesField | None = None
    features: QTableField
    spectrum: SpectrumField
    separation: list[QuantityField]


def _load_generator() -> ModuleType:
    """Load the generator script as a module.

    Returns
    -------
    generator : `module`
        The loaded ``generate_types`` module.
    """
    spec = importlib.util.spec_from_file_location("generate_types_astropy", GENERATOR)
    assert spec is not None and spec.loader is not None
    generator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(generator)
    return generator


def test_astropy_fields_become_their_json_shapes() -> None:
    """Each astropy field is typed as its shape, and the shapes are written."""
    generator = _load_generator()
    text = generator.generate_interface(_SmallRecord, "SmallRecord")
    assert "sky: SkyCoordJson;" in text
    assert "light_curve?: TableJson | null;" in text
    assert "features: TableJson;" in text
    assert "spectrum: SpectrumJson;" in text
    assert "separation: QuantityJson[];" in text
    assert "any" not in text
    shapes = "\n".join(generator.render_astropy_shapes())
    for name in ("SkyCoordJson", "TableJson", "SpectrumJson", "QuantityJson"):
        assert f"export type {name} =" in shapes


def test_a_shape_written_for_a_field_brings_the_shapes_it_names() -> None:
    """`SkyCoordJson` names `TimeJson`, so a sky field writes both."""
    generator = _load_generator()
    generator.USED_ASTROPY_SHAPES.clear()
    generator.USED_ASTROPY_SHAPES.add("SkyCoordJson")
    shapes = "\n".join(generator.render_astropy_shapes())
    assert "export type TimeJson =" in shapes
    generator.USED_ASTROPY_SHAPES.clear()


def test_the_star_types_are_the_shape_the_app_reads() -> None:
    """The star is written under the app's names, with the app's keys.

    The backend sends the star through its transfer models, so the generated
    types keep the app's name (``Spectrum``) and keys, and write the transfer
    models under their own names.
    """
    text = (Path(__file__).resolve().parents[2] / "ui" / "common" / "types" / "backendTypes.ts").read_text()
    for name in ("Spectrum", "StarPhotometryTransfer", "StarSpectroscopyTransfer", "StarPeriodogramTransfer"):
        assert f"export interface {name} " in text
    star = text.split("export interface Spectrum {", 1)[1].split("\n}\n", 1)[0]
    for key in (
        "ra?:",
        "magnitude?:",
        "photometry?: StarPhotometryTransfer | null;",
        "has_spectra?: boolean;",
    ):
        assert key in star
