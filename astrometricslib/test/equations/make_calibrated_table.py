"""Purpose: Make up calibrated pixels for Lean and the calibration code.

Description: Writes ``tables/calibrated.tsv``, the input of the Lean program
(`EquationTable.lean` describes the columns and their units). Each row is one
pixel with the master frames used to calibrate it: chosen cases first (a full
and a vignetted flat, no dark current, strong dark current, a noisy master,
a wrong dark and a missing flat), then pixels drawn at random. Half the random
rows use exact masters. Every raw pixel stays inside the range of a 16-bit
camera. Nothing here comes from the calibration code. Run it only to change the
rows, and then let Lean compute the results again (see the README):

``python -m astrometricslib.test.equations.make_calibrated_table``
"""

from pathlib import Path

import numpy as np

TABLES = Path(__file__).parent / "tables"
_ROWS = 40
_SEED = 20261231
_FULL_SCALE_ADU = 65535
_COLUMNS = (
    "name",
    "telescope_light",
    "transmission",
    "dark_electrons",
    "read_noise",
    "scintillation",
    "gain",
    "bias",
    "master_dark",
    "flat",
    "master_dark_variance",
)


def _row(
    name: str,
    light: float,
    transmission: float,
    dark: float,
    read_noise: float,
    scintillation: float,
    gain: float,
    bias: float,
    dark_error: float = 0.0,
    flat: float | None = None,
    dark_variance: float = 0.0,
) -> tuple:
    """Make one row whose masters are exact unless an error is given.

    Returns
    -------
    row : `tuple`
        The name and the ten numbers, in the order of the columns. The master
        dark is the mean dark level plus `dark_error`, and the flat is the
        transmission unless `flat` says otherwise.
    """
    master_dark = bias + dark / gain + dark_error
    divisor = transmission if flat is None else flat
    values = (light, transmission, dark, read_noise, scintillation, gain, bias)
    return (name, *values, master_dark, divisor, dark_variance)


# Name, light (electrons), transmission, dark (electrons), read noise and
# scintillation (electrons), gain (electrons per ADU), bias (ADU), then the
# error of the master dark (ADU), the flat and the master dark's variance.
_CHOSEN = (
    _row("flat_one", 2000.0, 1.0, 20.0, 3.0, 20.0, 1.0, 500.0),
    _row("flat_seven_tenths", 2000.0, 0.7, 20.0, 3.0, 14.0, 1.0, 500.0),
    _row("no_dark", 2000.0, 0.7, 0.0, 3.0, 14.0, 1.0, 500.0),
    _row("strong_dark", 2000.0, 0.7, 5000.0, 3.0, 14.0, 1.0, 500.0),
    _row("noisy_master_dark", 2000.0, 0.7, 20.0, 3.0, 14.0, 1.0, 500.0, dark_variance=4.0),
    _row("very_noisy_master_dark", 100.0, 0.7, 20.0, 3.0, 1.0, 0.5, 500.0, dark_variance=400.0),
    _row("master_dark_too_high", 2000.0, 0.7, 20.0, 3.0, 14.0, 1.0, 500.0, dark_error=20.0),
    _row("no_flat_applied", 2000.0, 0.7, 20.0, 3.0, 14.0, 1.0, 500.0, flat=1.0),
    _row("vignetted_corner", 2000.0, 0.3, 20.0, 3.0, 6.0, 1.0, 500.0),
    _row("no_light", 0.0, 0.7, 20.0, 3.0, 0.0, 1.0, 500.0),
    _row("no_light_only_master_noise", 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 500.0, dark_variance=9.0),
    _row("very_bright", 80000.0, 0.9, 20.0, 3.0, 800.0, 2.0, 500.0),
)


def _inside_camera_range(row: tuple) -> bool:
    """Tell whether the raw pixel stays five standard deviations inside.

    Returns
    -------
    inside : `bool`
        `True` if the raw pixel stays above zero and below the 16-bit limit.
    """
    _, light, transmission, dark, read_noise, scintillation, gain, bias, *_ = row
    electrons = transmission * light + dark
    mean = electrons / gain + bias
    spread = 5.0 * np.sqrt(electrons + read_noise**2 + scintillation**2) / gain
    return bool(mean - spread > 0 and mean + spread < _FULL_SCALE_ADU)


def make_table() -> str:
    """Make up the rows, the same ones each time.

    Returns
    -------
    table : `str`
        A header line and one tab separated row for each pixel.
    """
    rng = np.random.default_rng(_SEED)
    rows = list(_CHOSEN)
    while len(rows) < _ROWS:
        exact = len(rows) % 2 == 0
        light = round(10 ** rng.uniform(1.0, 4.5), 3)
        transmission = round(rng.uniform(0.3, 1.0), 4)
        row = _row(
            f"pixel_{len(rows):02d}",
            light,
            transmission,
            round(10 ** rng.uniform(-1.0, 3.0), 3),
            round(rng.uniform(0.5, 10.0), 3),
            round(transmission * light * rng.uniform(0.0, 0.05), 3),
            round(10 ** rng.uniform(-1.0, np.log10(5.0)), 4),
            round(rng.uniform(200.0, 2000.0), 1),
            dark_error=0.0 if exact else round(rng.uniform(-30.0, 30.0), 3),
            flat=None if exact else round(transmission * rng.uniform(0.9, 1.1), 4),
            dark_variance=round(rng.uniform(0.0, 25.0), 3) if rng.random() < 0.5 else 0.0,
        )
        if _inside_camera_range(row):
            rows.append(row)
    lines = ["\t".join(_COLUMNS)]
    lines += ["\t".join([name, *(repr(float(value)) for value in values)]) for name, *values in rows]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    (TABLES / "calibrated.tsv").write_text(make_table(), encoding="utf-8", newline="\n")
