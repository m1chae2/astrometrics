"""Purpose: Make up the spectral lines that both Lean and the pipeline measure.

Description: Writes ``tables/lines.tsv``, the input of the Lean program
(`EquationTable.lean` describes the columns). Each row is one dark or bright
line on a gently curved background, with even or uneven samples, a gap now and
then, and noise that neighboring samples may share. Nothing here comes from
the pipeline. Run it only to change the lines, and then let Lean compute the
results again (see the README):

``python -m astrometricslib.test.equations.make_lines_table``
"""

from pathlib import Path

import numpy as np

TABLES = Path(__file__).parent / "tables"
_LINES = 40
_SEED = 20261231
_COLUMNS = (
    "name",
    "center",
    "window_half_width",
    "band_inner",
    "band_outer",
    "correlation",
    "wavelengths",
    "light",
    "sigma",
)


def _listed(values: np.ndarray, decimals: int) -> str:
    """Write numbers as one table cell.

    Returns
    -------
    cell : `str`
        The numbers with commas between them.
    """
    return ",".join(f"{value:.{decimals}f}" for value in values)


def make_table() -> str:
    """Make up the lines, the same ones each time.

    Returns
    -------
    table : `str`
        A header line and one tab separated row for each line.
    """
    rng = np.random.default_rng(_SEED)
    shared = ("", "0.3", "0.5,0.2", "0.6,0.3,0.1")
    rows = ["\t".join(_COLUMNS)]
    for number in range(_LINES):
        center = rng.uniform(4600.0, 7000.0)
        half_width = rng.uniform(45.0, 165.0)
        inner = half_width * rng.choice([1.0, rng.uniform(1.0, 1.4)])
        outer = inner + rng.uniform(80.0, 250.0)
        step = rng.uniform(4.0, 12.0)
        wavelength = np.arange(center - outer - 3 * step, center + outer + 3 * step, step)
        if number % 3 == 1:
            # Uneven steps, as after a curved wavelength fit.
            wavelength = center + (wavelength - center) * (1 + 2e-5 * (wavelength - center))
        if number % 5 == 2:
            wavelength = np.delete(wavelength, rng.integers(3, wavelength.size - 3, 2))
        x = (wavelength - 5500.0) / 1500.0
        background = 1000.0 * (1 + rng.uniform(-0.4, 0.4) * x + rng.uniform(-0.1, 0.1) * x**2)
        depth, width = rng.uniform(-1.5, 0.7), rng.uniform(8.0, 30.0)
        light = background * (1 - depth * np.exp(-0.5 * ((wavelength - center) / width) ** 2))
        sigma = rng.uniform(5.0, 20.0) * np.sqrt(light / 1000.0)
        light = light + 0.2 * sigma * rng.normal(size=light.size)
        cells = (
            f"line_{number:02d}",
            *(f"{value:.4f}" for value in (center, half_width, inner, outer)),
            shared[number % 4],
            _listed(wavelength, 3),
            _listed(light, 3),
            _listed(sigma, 4),
        )
        rows.append("\t".join(cells))
    return "\n".join(rows) + "\n"


if __name__ == "__main__":
    (TABLES / "lines.tsv").write_text(make_table(), encoding="utf-8", newline="\n")
