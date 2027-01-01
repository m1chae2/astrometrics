"""Purpose: Check the pipeline's line width against the proved equations.

Description: Lean proved the equations of the equivalent width and its error,
and computed them for made-up lines (``tables/lines_by_lean.tsv``). The
pipeline's own function measures the same lines here and must give the same
numbers. GitHub checks the proofs and Lean's table in
``.github/workflows/equation-proofs.yml``.
"""

import csv
from pathlib import Path

import numpy as np
import pytest

from astrometricslib.pipelines.spectroscopy.processing.equivalent_width import (
    EQUIVALENT_WIDTH_WINDOW_LINE_SPREADS,
    measure_equivalent_width,
)
from astrometricslib.test.equations.make_lines_table import TABLES

# Both sides round differently in the last digits.
_ROUNDING = 1e-9
_QUADRATIC = 2


def _read(path: Path) -> list[dict[str, str]]:
    """Read one tab separated table.

    Returns
    -------
    rows : `list` [`dict`]
        The rows by column name.
    """
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def _numbers(cell: str) -> np.ndarray:
    """Read a cell that holds a list of numbers.

    Returns
    -------
    values : `numpy.ndarray`
        The numbers, none for an empty cell.
    """
    return np.array([float(value) for value in cell.split(",") if value])


LINES = _read(TABLES / "lines.tsv")
BY_LEAN = {row["name"]: row for row in _read(TABLES / "lines_by_lean.tsv")}


def _measure(line: dict[str, str]) -> tuple[float, float]:
    """Measure one line with the pipeline's own function.

    Returns
    -------
    width, error : `float`
        The equivalent width and its stated error, in Angstroms.
    """
    inner, outer = float(line["band_inner"]), float(line["band_outer"])
    line_spread = float(line["window_half_width"]) / EQUIVALENT_WIDTH_WINDOW_LINE_SPREADS.default
    measured = measure_equivalent_width(
        _numbers(line["wavelengths"]),
        _numbers(line["light"]),
        _numbers(line["sigma"]),
        float(line["center"]),
        line_spread,
        inner,
        outer - inner,
        _QUADRATIC,
        tuple(_numbers(line["correlation"])),
    )
    assert measured is not None
    # The extra error for a poor fit is not part of the proved equations.
    assert measured.continuum_scatter_inflation == pytest.approx(1.0)
    return measured.equivalent_width_angstrom, measured.equivalent_width_error_angstrom


def test_lean_measured_every_line() -> None:
    """The two tables hold the same lines."""
    assert list(BY_LEAN) == [line["name"] for line in LINES]


@pytest.mark.parametrize("line", LINES, ids=lambda line: line["name"])
def test_the_width_is_the_proved_one(line: dict[str, str]) -> None:
    """The pipeline and Lean measure the same width."""
    width, _ = _measure(line)
    assert width == pytest.approx(float(BY_LEAN[line["name"]]["width"]), abs=_ROUNDING, rel=_ROUNDING)


@pytest.mark.parametrize("line", LINES, ids=lambda line: line["name"])
def test_the_error_holds_the_noise_on_and_beside_the_line(line: dict[str, str]) -> None:
    """Two of the error's three parts are the proved ones."""
    _, error = _measure(line)
    row = BY_LEAN[line["name"]]
    assert error**2 == pytest.approx(float(row["window_part"]) + float(row["band_part"]), rel=_ROUNDING)


@pytest.mark.parametrize(
    "line", [line for line in LINES if not line["correlation"]], ids=lambda line: line["name"]
)
def test_the_error_is_complete_when_samples_share_no_noise(line: dict[str, str]) -> None:
    """Without shared noise the whole error agrees."""
    _, error = _measure(line)
    assert error == pytest.approx(float(BY_LEAN[line["name"]]["error"]), rel=_ROUNDING)


@pytest.mark.xfail(strict=True, reason="The pipeline leaves out the noise shared across the window's edge.")
def test_the_error_is_complete_when_samples_share_noise() -> None:
    """Noise shared across the window's edge belongs in the error."""
    shared = [line for line in LINES if line["correlation"]]
    stated = np.array([_measure(line)[1] for line in shared])
    proved = np.array([float(BY_LEAN[line["name"]]["error"]) for line in shared])
    np.testing.assert_allclose(stated, proved, rtol=_ROUNDING)
