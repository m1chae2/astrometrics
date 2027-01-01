r"""Purpose: The one source of every equation the validation notebook shows.

Description: Each equation is written once here, as a SymPy expression. The
notebook prints it from this list with its label, so no equation is typed a
second time, and the tests evaluate the same expressions against the code that
uses them and against the numbers Lean computed. An equation is labelled
either as proved in Lean, with the theorems' full names
(``astrometricslib/test/equations``), or as taken from a published source.

Write the list as a table for the notebook with::

    python -m astrometricslib.test.synthetic.equations OUTPUT.ecsv
"""

import sys
from dataclasses import dataclass
from pathlib import Path

import sympy as sp
from astropy.table import Table

__all__ = ["Equation", "equation", "equation_table", "equations", "symbol"]

_PREFIX = "MeasurementEquations."


@dataclass(frozen=True)
class Equation:
    """One equation of the notebook.

    Attributes
    ----------
    key : `str`
        A short name the notebook and the tests use.
    expressions : `tuple` [`sympy.Basic`]
        The equation, or a few that belong together.
    theorems : `tuple` [`str`]
        The Lean theorems that prove it, by full name; empty when none does.
    source : `str`
        Where it comes from when Lean does not prove it: derived in the
        notebook, a choice, a rule found by experiment, or a publication.
    used_by : `str`
        The function of this project that computes it.
    """

    key: str
    expressions: tuple[sp.Basic, ...]
    theorems: tuple[str, ...]
    source: str
    used_by: str

    @property
    def label(self) -> str:
        """Whether Lean proves it or a publication states it."""
        return f"Proved in Lean. {self.source}".strip() if self.theorems else self.source

    def latex(self) -> str:
        """Write the equation in LaTeX.

        Returns
        -------
        latex : `str`
            The expressions side by side, as SymPy writes them.
        """
        return r" \qquad ".join(sp.latex(expression) for expression in self.expressions)


def symbol(name: str) -> sp.Symbol:
    """Give the SymPy symbol of a name, as the equations write it.

    Parameters
    ----------
    name : `str`
        The LaTeX name.

    Returns
    -------
    symbol : `sympy.Symbol`
        The symbol.
    """
    return sp.Symbol(name)


_lam, _T, _h, _c, _k = (symbol(n) for n in (r"\lambda", "T", "h", "c", "k"))


def _equations() -> list[Equation]:
    """Build the list, in the notebook's order.

    Returns
    -------
    equations : `list` [`Equation`]
        The notebook's equations.
    """
    s = symbol
    gold = "astrometricslib.test.synthetic."
    function = sp.Function
    planck = 2 * _h * _c**2 / _lam**5 / (sp.exp(_h * _c / (_lam * _k * _T)) - 1)
    lam0, width, depth, big_w = s(r"\lambda_0"), s("g"), s("D"), s("W")
    flux, continuum = function("F")(_lam), function("F_c")(_lam)
    index, count = s("i"), s("M_w")
    spacing, light, fitted = (sp.IndexedBase(n) for n in (r"\Delta\lambda", "f", "c"))
    weight, band_weight = sp.IndexedBase("w"), sp.IndexedBase("b")
    noise_cov, band_cov, cross_cov = (
        sp.IndexedBase(n) for n in (r"\Sigma^{w}", r"\Sigma^{b}", r"\Sigma^{wb}")
    )
    other, row, column = s("i'"), s("j"), s("j'")
    band_count = s("M_b")
    electrons, gain, bias = s(r"N_e"), s("g"), s("C_0")
    read, twinkle = s(r"\sigma_R"), s(r"\sigma_s")

    pipeline = "astrometricslib.pipelines.spectroscopy."
    return [
        Equation(
            "planck",
            (sp.Eq(function(r"B_\lambda")(_T), planck),),
            (),
            "Published by M. Planck in 1901",
            gold + "stellar_models.planck_flux",
        ),
        Equation(
            "balmer",
            (
                sp.Eq(
                    1 / s(r"\lambda_{\mathrm{vac}}"),
                    s(r"R_\infty") * s("m_p") / (s("m_p") + s("m_e")) * (sp.Rational(1, 4) - 1 / s("n") ** 2),
                ),
            ),
            (),
            "Published; checked against laboratory wavelengths",
            gold + "stellar_models.balmer_wavelength_air_a",
        ),
        Equation(
            "air",
            (sp.Eq(_lam, s(r"\lambda_{\mathrm{vac}}") / s(r"n_{\mathrm{air}}")),),
            (),
            "Published; checked against laboratory wavelengths",
            gold + "stellar_models.balmer_wavelength_air_a",
        ),
        Equation(
            "equivalent_width",
            (sp.Eq(big_w, sp.Integral(1 - flux / continuum, (_lam, -sp.oo, sp.oo))),),
            (),
            "A definition, from D. F. Gray, 2021",
            "astrometricslib.pipelines.spectroscopy.processing.equivalent_width.measure_equivalent_width",
        ),
        Equation(
            "line",
            (
                sp.Eq(function("L")(_lam), 1 - depth * width**2 / ((_lam - lam0) ** 2 + width**2)),
                sp.Eq(depth, big_w / (sp.pi * width)),
            ),
            (),
            "The shape collisions in a gas give, D. F. Gray, 2021; checked by a test against the code",
            gold + "stellar_models.line_factor",
        ),
        Equation(
            "grating",
            (sp.Eq(s("d") * sp.sin(s(r"\theta")), _lam),),
            (),
            "Published; checked by a test against the code",
            gold + "spectral_frame.grating_offset_px",
        ),
        Equation(
            "position",
            (sp.Eq(s("x"), s(r"\ell") * sp.tan(s(r"\theta")) / s("p")),),
            (),
            "Geometry; checked by a test against the code",
            gold + "spectral_frame.grating_offset_px",
        ),
        Equation(
            "photons",
            (
                sp.Eq(
                    function("n")(s("x")),
                    s(r"A_{\mathrm{tel}}")
                    * s("t")
                    * s(r"F_\lambda")
                    * s(r"T_{\mathrm{air}}")
                    * s("G")
                    * s("Q")
                    * _lam
                    / (_h * _c)
                    * sp.Derivative(function(r"\lambda")(s("x")), s("x")),
                ),
            ),
            (),
            "A product of published and measured numbers, listed in the last table",
            gold + "gold_field.expected_electrons",
        ),
        Equation(
            "blur_keeps_width",
            (sp.Eq(function("W")(s(r"K \ast F")), function("W")(s("F")), evaluate=False),),
            (_PREFIX + "equivalentWidth_blur",),
            "",
            gold + "gold_field.blur_like_camera",
        ),
        Equation(
            "pixel_expectation",
            (sp.Eq(s(r"N_e"), (s(r"N_\star") + s(r"N_{\mathrm{sky}}")) * s("f") + s("D_c") * s("t")),),
            (),
            "The standard camera model of S. B. Howell, 2006",
            gold + "detector.read_out",
        ),
        Equation(
            "pixel_mean",
            (sp.Eq(function(r"\mathrm{E}")(s("C")), electrons / gain + bias),),
            (_PREFIX + "mean_pixelValue",),
            "",
            gold + "detector.read_out",
        ),
        Equation(
            "pixel_variance",
            (sp.Eq(function(r"\mathrm{Var}")(s("C")), (electrons + read**2 + twinkle**2) / gain**2),),
            (_PREFIX + "variance_pixelValue",),
            "",
            gold + "detector.read_out",
        ),
        Equation(
            "stacking",
            (sp.Eq(s(r"\sigma_{\mathrm{stack}}"), s(r"\sigma_1") / sp.sqrt(s("M"))),),
            (),
            "Follows from adding variances",
            gold + "detector.read_out",
        ),
        Equation(
            "box_sum",
            (
                sp.Eq(
                    s("U"),
                    sp.Sum(sp.IndexedBase("a")[index] * sp.IndexedBase("p")[index], (index, 1, count)),
                ),
            ),
            (),
            "A choice of the pipeline; checked by a test against the code",
            pipeline + "pre_processing.spectrum_extractor.box_pixel_weights",
        ),
        Equation(
            "sky",
            (sp.Eq(s("S"), s("U") - s("b") * sp.Sum(sp.IndexedBase("a")[index], (index, 1, count))),),
            (),
            "A choice of the pipeline",
            pipeline + "pre_processing.spectrum_extractor.box_pixel_weights",
        ),
        Equation(
            "box_variance",
            (
                sp.Eq(
                    function(r"\mathrm{Var}")(s("S")),
                    sp.Sum(sp.IndexedBase("a")[index] ** 2 * sp.IndexedBase("v")[index], (index, 1, count))
                    + sp.Sum(sp.IndexedBase("a")[index], (index, 1, count)) ** 2
                    * function(r"\mathrm{Var}")(s("b")),
                ),
            ),
            (),
            "Follows from adding variances",
            pipeline + "pre_processing.intensity_variance.PixelNoiseModel",
        ),
        Equation(
            "wavelength",
            (sp.Eq(_lam, s("d") * sp.sin(sp.atan(s("x") * s("p") / s(r"\ell")))),),
            (),
            "Follows from the grating and the geometry; checked by a test against the code",
            pipeline + "pre_processing.spectroscopy_instrument.SpectroscopyInstrument",
        ),
        Equation(
            "response",
            (sp.Eq(s("F"), s("S") / s("R")),),
            (),
            "The response was measured on the star Vega",
            pipeline + "pre_processing.instrument_response.apply_instrument_response",
        ),
        Equation(
            "continuum",
            (
                sp.Eq(
                    s("C"),
                    function(r"\mathrm{argmin}")(
                        sp.Sum(
                            (
                                sp.IndexedBase("F")[row]
                                - s("c_0")
                                - s("c_1") * sp.IndexedBase(r"\lambda")[row]
                                - s("c_2") * sp.IndexedBase(r"\lambda")[row] ** 2
                            )
                            ** 2,
                            (row, 1, band_count),
                        )
                    ),
                ),
            ),
            (),
            "A choice of the pipeline; checked by a test against the code",
            pipeline + "processing.side_band_continuum.fit_continuums",
        ),
        Equation(
            "measured_width",
            (
                sp.Eq(
                    s(r"\hat{W}"),
                    sp.Sum(spacing[index] * (1 - light[index] / fitted[index]), (index, 1, count)),
                ),
            ),
            (_PREFIX + "measuredWidth_eq", _PREFIX + "measuredWidth_sub_sampledWidth"),
            "",
            "astrometricslib.pipelines.spectroscopy.processing.equivalent_width.measure_equivalent_width",
        ),
        Equation(
            "width_error",
            (
                sp.Eq(
                    function(r"\mathrm{Var}")(s(r"\hat{W}")),
                    sp.Sum(
                        weight[index] * weight[other] * noise_cov[index, other],
                        (index, 1, count),
                        (other, 1, count),
                    )
                    + sp.Sum(
                        band_weight[row] * band_weight[column] * band_cov[row, column],
                        (row, 1, band_count),
                        (column, 1, band_count),
                    )
                    + 2
                    * sp.Sum(
                        weight[index] * band_weight[row] * cross_cov[index, row],
                        (index, 1, count),
                        (row, 1, band_count),
                    ),
                ),
            ),
            (_PREFIX + "variance_measuredWidth_small_noise",),
            "The pipeline computes two of the three parts today",
            "astrometricslib.pipelines.spectroscopy.processing.equivalent_width.measure_equivalent_width",
        ),
        Equation(
            "line_test",
            (
                sp.Eq(
                    s("z"),
                    (s("D") - s("m_c")) / sp.sqrt(s(r"\sigma_r") ** 2 + s(r"\sigma_D") ** 2),
                ),
            ),
            (),
            "A rule of the pipeline; checked by a test against the code",
            pipeline + "processing.ripple_significance.ripple_noise_significance",
        ),
        Equation(
            "class_probability",
            (
                sp.Eq(
                    s("P_k"),
                    sp.exp(-(s("r_k") / s(r"r_{\mathrm{best}}") - 1) / s("T_P"))
                    / sp.Sum(
                        sp.exp(-(sp.IndexedBase("r")[row] / s(r"r_{\mathrm{best}}") - 1) / s("T_P")),
                        (row, 1, s("n_T")),
                    ),
                ),
            ),
            (),
            "Fitted on real spectra; checked by a test against the code",
            pipeline + "processing.spectral_classifier._reference_probabilities",
        ),
        Equation(
            "pull",
            (
                sp.Eq(
                    s("p"),
                    (s(r"x_{\mathrm{measured}}") - s(r"x_{\mathrm{true}}")) / s(r"\sigma_{\mathrm{claimed}}"),
                ),
            ),
            (),
            "A definition",
            "astrometricslib.test.synthetic.repeat_study.repeat_summary",
        ),
    ]


def equations() -> list[Equation]:
    """Give every equation in the order the notebook shows them.

    Returns
    -------
    equations : `list` [`Equation`]
        The list.
    """
    return _equations()


def equation(key: str) -> Equation:
    """Give one equation by its short name.

    Parameters
    ----------
    key : `str`
        The short name.

    Returns
    -------
    equation : `Equation`
        The equation.
    """
    return next(item for item in _equations() if item.key == key)


def equation_table() -> Table:
    """List the equations with their numbers, LaTeX and labels.

    Returns
    -------
    table : `astropy.table.Table`
        Columns ``number``, ``key``, ``latex``, ``label``, ``theorems`` and
        ``used_by``.
    """
    rows = [
        (number, item.key, item.latex(), item.label, ", ".join(item.theorems), item.used_by)
        for number, item in enumerate(_equations(), start=1)
    ]
    return Table(rows=rows, names=("number", "key", "latex", "label", "theorems", "used_by"))


if __name__ == "__main__":
    equation_table().write(Path(sys.argv[1]), format="ascii.ecsv", overwrite=True)
