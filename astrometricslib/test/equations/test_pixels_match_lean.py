"""Purpose: Check the camera code and the notebook's formulas against Lean.

Description: Lean proved the mean and the variance of one pixel's value and
computed them for 60 made-up pixels (``tables/pixels_by_lean.tsv``). Here the
same pixels are computed twice more: by the SymPy expressions the validation
notebook shows, and by the gold field's camera code, which draws many pixels
of each kind. The camera code is the code that makes the gold field's frames.

Lean's mean and variance are those of the value before it is rounded. The
camera stores counts in steps of ``step`` ADU (4 here), which adds
``step**2 / 12`` to the variance when the noise spans a step or more, and
moves a single value by at most ``step / 2`` (proved in Lean as
``rounding_error``).
"""

import csv
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
import sympy as sp

from astrometricslib.test.equations.make_lines_table import TABLES
from astrometricslib.test.synthetic.detector import CameraModel, read_out
from astrometricslib.test.synthetic.equations import equation, symbol

# Both sides round differently in the last digits.
_ROUNDING = 1e-12
# Pixels drawn of each kind.
_DRAWS = 200_000
# Standard errors allowed between the drawn pixels and the formulas: with 60
# pixels and two checks each, a chance miss is below 1 in 10,000 runs.
_ALLOWED_ERRORS = 5.0


def _read(path: Path) -> list[dict[str, str]]:
    """Read one tab separated table.

    Returns
    -------
    rows : `list` [`dict`]
        The rows by column name.
    """
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


PIXELS = _read(TABLES / "pixels.tsv")
BY_LEAN = {row["name"]: row for row in _read(TABLES / "pixels_by_lean.tsv")}


def _inputs(pixel: dict[str, str]) -> dict[str, float]:
    """Give one pixel's numbers.

    Returns
    -------
    numbers : `dict`
        ``electrons``, ``read_noise``, ``scintillation``, ``gain``, ``bias``.
    """
    return {name: float(pixel[name]) for name in ("electrons", "read_noise", "scintillation", "gain", "bias")}


def _camera(numbers: dict[str, float]) -> CameraModel:
    """Give the gold field's camera with one pixel's settings.

    Returns
    -------
    camera : `CameraModel`
        No dark current (Lean's electrons hold it already) and no clipping
        short of the 16-bit limit.
    """
    return replace(
        CameraModel.from_settings_template(),
        gain_e_per_adu=numbers["gain"],
        bias_adu=numbers["bias"],
        read_noise_e=numbers["read_noise"],
        dark_current_e_per_s=0.0,
        clip_adu=65535.0,
    )


def test_lean_computed_every_pixel() -> None:
    """The two tables hold the same pixels."""
    assert list(BY_LEAN) == [pixel["name"] for pixel in PIXELS]


@pytest.mark.parametrize("pixel", PIXELS, ids=lambda pixel: pixel["name"])
def test_the_notebooks_formulas_give_leans_numbers(pixel: dict[str, str]) -> None:
    """The SymPy mean and variance are the proved ones."""
    numbers = _inputs(pixel)
    values = {
        symbol(r"N_e"): numbers["electrons"],
        symbol("g"): numbers["gain"],
        symbol("C_0"): numbers["bias"],
        symbol(r"\sigma_R"): numbers["read_noise"],
        symbol(r"\sigma_s"): numbers["scintillation"],
    }
    for key, column in (("pixel_mean", "mean"), ("pixel_variance", "variance")):
        computed = float(equation(key).expressions[0].rhs.evalf(subs=values))
        assert computed == pytest.approx(float(BY_LEAN[pixel["name"]][column]), rel=_ROUNDING, abs=_ROUNDING)


@pytest.mark.parametrize("pixel", PIXELS, ids=lambda pixel: pixel["name"])
def test_a_noiseless_pixel_is_within_half_a_step_of_the_mean(pixel: dict[str, str]) -> None:
    """Without noise the camera code stores Lean's mean, rounded to a step."""
    numbers = _inputs(pixel)
    camera = _camera(numbers)
    light = np.full(1, numbers["electrons"])
    stored = read_out(light, camera, np.random.default_rng(0), 0.0, add_noise=False)
    assert abs(float(stored[0]) - float(BY_LEAN[pixel["name"]]["mean"])) <= camera.step_adu / 2


def _drawn(numbers: dict[str, float], seed: int) -> np.ndarray:
    """Draw many values of one pixel with the camera code.

    The light twinkles from draw to draw: it is taken from a gamma
    distribution, which is never negative and has exactly the mean and
    standard deviation Lean assumes.

    Returns
    -------
    values : `numpy.ndarray`
        The stored counts.
    """
    rng = np.random.default_rng(seed)
    mean, spread = numbers["electrons"], numbers["scintillation"]
    if spread > 0:
        light = rng.gamma((mean / spread) ** 2, spread**2 / mean, _DRAWS)
    else:
        light = np.full(_DRAWS, mean)
    return read_out(light, _camera(numbers), rng, 0.0).astype(float)


def _noisy_enough(pixel: dict[str, str]) -> bool:
    """Tell whether the noise spans at least one step of the camera.

    Returns
    -------
    enough : `bool`
        Only then is the rounding's share of the variance ``step**2 / 12``.
    """
    variance = float(BY_LEAN[pixel["name"]]["variance"])
    return bool(np.sqrt(variance) >= CameraModel.from_settings_template().step_adu)


NOISY_PIXELS = [pixel for pixel in PIXELS if _noisy_enough(pixel)]


def test_enough_pixels_are_noisy_enough_to_compare() -> None:
    """Most of Lean's pixels have noise of a step or more."""
    assert len(NOISY_PIXELS) >= 30


@pytest.mark.parametrize("pixel", NOISY_PIXELS, ids=lambda pixel: pixel["name"])
def test_drawn_pixels_have_the_proved_mean_and_variance(pixel: dict[str, str]) -> None:
    """The camera code's noise has Lean's mean and variance.

    The mean is allowed five standard errors, ``sqrt(variance / draws)``. The
    variance is Lean's plus ``step**2 / 12`` for the rounding, allowed five of
    its own standard errors, which follow from the fourth moment of the draws.
    """
    number = [row["name"] for row in PIXELS].index(pixel["name"])
    values = _drawn(_inputs(pixel), number)
    step = CameraModel.from_settings_template().step_adu
    mean, variance = float(BY_LEAN[pixel["name"]]["mean"]), float(BY_LEAN[pixel["name"]]["variance"])
    expected = variance + step**2 / 12.0
    measured = float(values.var())
    fourth = float(np.mean((values - values.mean()) ** 4))
    assert values.mean() == pytest.approx(mean, abs=_ALLOWED_ERRORS * np.sqrt(expected / _DRAWS))
    assert measured == pytest.approx(
        expected, abs=_ALLOWED_ERRORS * np.sqrt(max(fourth - measured**2, 0.0) / _DRAWS)
    )


def test_the_notebooks_width_formula_gives_leans_widths() -> None:
    """The SymPy sum for the measured width matches Lean on its lines.

    The continuum is the quadratic fitted to the samples beside the line, as
    Lean defines it.
    """
    term = equation("measured_width").expressions[0].rhs.function
    spacing, light, fitted = sp.symbols("spacing light fitted")
    index = symbol("i")
    term = term.subs({
        sp.IndexedBase(r"\Delta\lambda")[index]: spacing,
        sp.IndexedBase("f")[index]: light,
        sp.IndexedBase("c")[index]: fitted,
    })
    evaluate = sp.lambdify((spacing, light, fitted), term, "numpy")
    by_lean = {row["name"]: row for row in _read(TABLES / "lines_by_lean.tsv")}
    for line in _read(TABLES / "lines.tsv"):
        center, half = float(line["center"]), float(line["window_half_width"])
        inner, outer = float(line["band_inner"]), float(line["band_outer"])
        wavelength = np.array(line["wavelengths"].split(","), dtype=float)
        flux = np.array(line["light"].split(","), dtype=float)
        away = np.abs(wavelength - center)
        window, band = away <= half, (away > inner) & (away <= outer)
        powers = np.vander((wavelength - center) / outer, 3, increasing=True)
        coefficients = np.linalg.lstsq(powers[band], flux[band], rcond=None)[0]
        gaps = np.diff(wavelength[window])
        widths = np.r_[gaps[0], (gaps[:-1] + gaps[1:]) / 2, gaps[-1]]
        width = float(np.sum(evaluate(widths, flux[window], powers[window] @ coefficients)))
        assert width == pytest.approx(float(by_lean[line["name"]]["width"]), rel=1e-9, abs=1e-9), line["name"]
