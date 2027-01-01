"""Purpose: Check the links between the notebook, Lean and the Python code.

Description: The validation notebook prints every equation from one list
(`astrometricslib.test.synthetic.equations`). These tests check that the
notebook shows exactly that list, that each equation labelled as proved names
theorems that exist in the Lean files and are checked for their axioms
(``AxiomCheck.lean``), that only what Lean covers carries that label, and
that the equations the code computes agree with it.
"""

import importlib
import json
import math
import re
from pathlib import Path

import numpy as np
import pytest
import sympy as sp
from astropy import constants
from astropy.stats import mad_std

from astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor import box_pixel_weights
from astrometricslib.pipelines.spectroscopy.processing.ripple_significance import (
    DETECTED_SIGNIFICANCE,
    ControlDips,
    false_alarm_rate,
    ripple_noise_significance,
)
from astrometricslib.pipelines.spectroscopy.processing.side_band_continuum import fit_continuums
from astrometricslib.pipelines.spectroscopy.processing.spectral_classifier import (
    REFERENCE_SPECTRAL_TYPES,
    TYPE_PROBABILITY_TEMPERATURE,
    _reference_probabilities,
)
from astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector import _verdict_for
from astrometricslib.test.synthetic.equations import equation, equations, symbol
from astrometricslib.test.synthetic.spectral_frame import grating_offset_px, grating_wavelength_a
from astrometricslib.test.synthetic.stellar_models import StellarLine, balmer_wavelength_air_a, line_factor

_LEAN = Path(__file__).parent
_NOTEBOOK = (
    Path(__file__).resolve().parents[3]
    / "documentation/notebooks/astrometrics/user_guide/07_pipeline_validation.ipynb"
)
# What Lean covers of the notebook: the pixel's mean and variance, and the
# equivalent width with its error. Nothing else claims a proof.
_PROVED = {"blur_keeps_width", "pixel_mean", "pixel_variance", "measured_width", "width_error"}


def test_only_what_lean_covers_is_labelled_proved() -> None:
    """Planck, the grating and the pipeline's own choices are not proved."""
    assert {item.key for item in equations() if item.theorems} == _PROVED
    assert all(item.source for item in equations() if not item.theorems)


@pytest.mark.parametrize("theorem", sorted({name for item in equations() for name in item.theorems}), ids=str)
def test_every_named_theorem_exists_and_is_checked(theorem: str) -> None:
    """The theorem is stated in a Lean file and its axioms are listed."""
    namespace, short = theorem.rsplit(".", 1)
    sources = [path.read_text(encoding="utf-8") for path in (_LEAN / namespace).rglob("*.lean")]
    assert any(re.search(rf"^theorem {re.escape(short)}\b", text, re.MULTILINE) for text in sources)
    assert f"#print axioms {theorem}\n" in (_LEAN / "AxiomCheck.lean").read_text(encoding="utf-8")


def test_the_notebook_shows_every_equation_once_and_in_order() -> None:
    """The notebook and the list hold the same equations, in order."""
    cells = json.loads(_NOTEBOOK.read_text(encoding="utf-8"))["cells"]
    text = "\n".join("".join(cell["source"]) for cell in cells if cell["cell_type"] == "markdown")
    shown = [block.strip() for block in re.findall(r"^\$\$$(.*?)^\$\$$", text, re.DOTALL | re.MULTILINE)]
    written = [rf"{item.latex()} \tag{{{number}}}" for number, item in enumerate(equations(), start=1)]
    assert shown == written, "an equation was typed by hand, or the list changed and the notebook did not"


@pytest.mark.parametrize("item", equations(), ids=lambda item: item.key)
def test_the_named_function_exists(item: object) -> None:
    """The function said to compute an equation is there."""
    module, name = item.used_by.rsplit(".", 1)
    assert callable(getattr(importlib.import_module(module), name))


def _value(key: str, values: dict) -> float:
    """Evaluate the right side of an equation.

    Returns
    -------
    value : `float`
        The number.
    """
    right = equation(key).expressions[0].rhs
    return float(right.evalf(subs={symbol(name): value for name, value in values.items()}))


@pytest.mark.parametrize("level", [3, 4, 5])
def test_the_hydrogen_wavelengths_are_the_equations(level: int) -> None:
    """Balmer's formula and the air's index give the code's wavelengths."""
    numbers = {r"R_\infty": constants.Ryd.value, "m_p": constants.m_p.value, "m_e": constants.m_e.value}
    vacuum_a = 1e10 / _value("balmer", {**numbers, "n": level})
    air = _value("air", {r"\lambda_{\mathrm{vac}}": vacuum_a, r"n_{\mathrm{air}}": 1.00028})
    assert balmer_wavelength_air_a(level) == pytest.approx(air, abs=0.001)


@pytest.mark.parametrize("wavelength", [4340.0, 6563.0, 7605.0])
def test_the_grating_places_light_where_the_equations_say(wavelength: float) -> None:
    """``d sin(theta) = lambda``, ``x = l tan(theta) / p`` and back again."""
    theta = float(np.arcsin(wavelength / (1e7 / 200.0)))
    pixels = _value("position", {r"\ell": 16.49, r"\theta": theta, "p": 3.76e-3})
    assert grating_offset_px(wavelength) == pytest.approx(pixels, rel=1e-9)
    back = _value("wavelength", {"d": 1e7 / 200.0, "x": pixels, "p": 3.76e-3, r"\ell": 16.49})
    assert grating_wavelength_a(pixels) == pytest.approx(back, rel=1e-9)


@pytest.mark.parametrize(("width", "half"), [(22.1, 12.0), (-30.0, 2.5)])
def test_the_line_shape_is_the_generators(width: float, half: float) -> None:
    """The made lines have the shape and depth of the line equations."""
    shape, depth = equation("line").expressions
    at = np.array([4861.0, 4861.0 + half, 4900.0])
    deepest = float(depth.rhs.evalf(subs={symbol("W"): width, symbol("g"): half}))
    values = {symbol("D"): deepest, symbol("g"): half, symbol(r"\lambda_0"): 4861.0}
    expected = [float(shape.rhs.subs(symbol(r"\lambda"), x).evalf(subs=values)) for x in at]
    np.testing.assert_allclose(line_factor(at, StellarLine(4861.0, width, half)), expected, rtol=1e-10)


def test_the_box_sum_is_the_extractors() -> None:
    """The extractor's edge fractions give the box sum and the sky step."""
    pixels = np.array([5.0, 8.0, 40.0, 90.0, 60.0, 20.0, 7.0, 6.0])
    sky = 4.0
    indices, weights = box_pixel_weights(pixels.size, 3.4, 2.2)
    count, share, value = symbol("M_w"), sp.IndexedBase("a"), sp.IndexedBase("p")
    terms = {share[n + 1]: w for n, w in enumerate(weights.tolist())}
    terms.update({value[n + 1]: pixels[i] for n, i in enumerate(indices.tolist())})
    box = equation("box_sum").expressions[0].rhs.subs(count, indices.size).doit().subs(terms)
    assert float(box) == pytest.approx(float(np.sum(weights * pixels[indices])))
    left = equation("sky").expressions[0].rhs.subs(count, indices.size).doit().subs(terms)
    left = left.subs({symbol("U"): box, symbol("b"): sky})
    assert float(left) == pytest.approx(float(box) - sky * float(np.sum(weights)))


def test_the_continuum_fit_is_a_least_squares_parabola() -> None:
    """The fit beside a line is an unweighted parabola."""
    x = np.array([-9.0, -8.0, -7.0, -6.0, 6.0, 7.0, 8.0, 9.0])
    y = np.array([1.00, 1.03, 0.99, 1.02, 0.98, 1.01, 0.97, 0.99])
    fitted = fit_continuums(x[None, :], y[None, :], 2)[0]
    np.testing.assert_allclose(fitted, np.polyfit(x, y, 2), rtol=1e-10)


def test_the_line_score_is_the_codes() -> None:
    """A dip is scored against the dips at places near it without lines."""
    depths = np.array([0.02, 0.05, -0.01, 0.03, 0.00, 0.04, 0.01, 0.02])
    centers = np.array([4200.0, 4350.0, 4500.0, 4650.0, 5250.0, 5400.0, 5550.0, 5700.0])
    controls = ControlDips(centers, depths, np.full(8, 0.004), np.ones(8))
    score, ripple = ripple_noise_significance(0.13, 0.008, 4950.0, controls, 5)
    values = {"D": 0.13, "m_c": float(np.median(depths)), r"\sigma_r": ripple, r"\sigma_D": 0.008}
    assert score == pytest.approx(_value("line_test", values))
    assert ripple == pytest.approx(math.sqrt(mad_std(depths) ** 2 - 0.004**2))


def test_a_line_is_detected_at_the_stated_score() -> None:
    """The score limit stands for a chance of 0.01 that noise made the dip."""
    limit = DETECTED_SIGNIFICANCE.default
    assert false_alarm_rate(limit, 0.01, 0.02) == pytest.approx(0.01)
    assert _verdict_for(0.1, false_alarm_rate(limit + 0.1, 0.01, 0.02), 0.01, 0.02) == "detected"


def test_the_class_probabilities_are_the_equations() -> None:
    """The classifier's probabilities follow the exponential of the misfit."""
    values = np.linspace(0.02, 0.2, len(REFERENCE_SPECTRAL_TYPES)).tolist()
    rms = dict(zip(REFERENCE_SPECTRAL_TYPES, values, strict=True))
    costs = np.array([rms[kind] for kind in REFERENCE_SPECTRAL_TYPES])
    weights = np.exp(-(costs / costs.min() - 1) / TYPE_PROBABILITY_TEMPERATURE.default)
    np.testing.assert_allclose(_reference_probabilities(rms), weights / weights.sum(), rtol=1e-6)
