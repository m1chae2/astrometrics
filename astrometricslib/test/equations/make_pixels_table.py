"""Purpose: Make up the camera pixels that Lean and the camera code compute.

Description: Writes ``tables/pixels.tsv``, the input of the Lean program
(`EquationTable.lean` describes the columns and their units). Each row is one
pixel in one exposure: extreme cases first (no light, very bright, no read
noise, strong scintillation, the lowest and highest gain), then pixels drawn at
random. Every pixel stays inside the range of a 16-bit camera, so nothing is
clipped. Lean's mean and variance are for the value before it is rounded to
whole ADU. Nothing here comes from the camera code. Run it only to change the
pixels, and then let Lean compute the results again (see the README):

``python -m astrometricslib.test.equations.make_pixels_table``
"""

from pathlib import Path

import numpy as np

TABLES = Path(__file__).parent / "tables"
_PIXELS = 60
_SEED = 20261231
_FULL_SCALE_ADU = 65535
_COLUMNS = ("name", "electrons", "read_noise", "scintillation", "gain", "bias")

# Name, electrons, read noise (electrons), scintillation (electrons),
# gain (electrons per ADU) and bias (ADU).
_EXTREMES = (
    ("no_light", 0.0, 2.5, 0.0, 1.0, 500.0),
    ("no_light_no_read_noise", 0.0, 0.0, 0.0, 1.0, 500.0),
    ("one_electron", 1.0, 0.0, 0.0, 1.0, 500.0),
    ("no_read_noise", 400.0, 0.0, 4.0, 1.0, 500.0),
    ("large_read_noise", 100.0, 50.0, 1.0, 1.0, 1000.0),
    ("very_bright", 100000.0, 3.0, 1000.0, 2.0, 500.0),
    ("very_bright_highest_gain", 200000.0, 3.0, 2000.0, 5.0, 500.0),
    ("strong_scintillation", 20000.0, 3.0, 4000.0, 1.0, 1000.0),
    ("strong_scintillation_faint", 50.0, 2.0, 25.0, 0.5, 500.0),
    ("lowest_gain", 3000.0, 3.0, 30.0, 0.1, 2000.0),
)


def _inside_camera_range(
    electrons: float, read_noise: float, scintillation: float, gain: float, bias: float
) -> bool:
    """Tell whether a pixel stays five standard deviations inside the range.

    Returns
    -------
    inside : `bool`
        `True` if the pixel stays above zero and below the 16-bit limit.
    """
    mean = electrons / gain + bias
    spread = 5.0 * np.sqrt(electrons + read_noise**2 + scintillation**2) / gain
    return bool(mean - spread > 0 and mean + spread < _FULL_SCALE_ADU)


def make_table() -> str:
    """Make up the pixels, the same ones each time.

    Returns
    -------
    table : `str`
        A header line and one tab separated row for each pixel.
    """
    rng = np.random.default_rng(_SEED)
    pixels = list(_EXTREMES)
    while len(pixels) < _PIXELS:
        electrons = 10 ** rng.uniform(0.0, 4.7)
        pixel = (
            f"pixel_{len(pixels):02d}",
            electrons,
            rng.uniform(0.5, 10.0),
            electrons * rng.uniform(0.0, 0.05),
            10 ** rng.uniform(-1.0, np.log10(5.0)),
            rng.uniform(200.0, 2000.0),
        )
        if _inside_camera_range(*pixel[1:]):
            pixels.append(pixel)
    rows = ["\t".join(_COLUMNS)]
    for name, electrons, read_noise, scintillation, gain, bias in pixels:
        cells = (
            name,
            f"{electrons:.3f}",
            f"{read_noise:.3f}",
            f"{scintillation:.3f}",
            f"{gain:.4f}",
            f"{bias:.1f}",
        )
        rows.append("\t".join(cells))
    return "\n".join(rows) + "\n"


if __name__ == "__main__":
    (TABLES / "pixels.tsv").write_text(make_table(), encoding="utf-8", newline="\n")
