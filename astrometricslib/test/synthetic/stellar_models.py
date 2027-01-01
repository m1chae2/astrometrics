"""Purpose: Model the light of the made-up stars of the gold field.

Description: A star here is a smooth continuum with up to three hydrogen
lines. The continuum is either a plain Planck (blackbody) curve or,
for an A star, the light of a very simple model atmosphere in which hydrogen
absorbs some colors more than others. The air's own dark bands and the light
lost in the camera and grating are separate factors.

The continuum is worked out from physics. The strength and width of each
Balmer line are fitted to the published spectrum of the star's type (Pickles
1998), which is also what the spectral classifier compares with, so the
comparison of classes is independent in the continuum and not in the lines.
Nothing here uses the pipeline's code that calibrates or measures spectra.

Sources:

* Planck's law: OpenStax University Physics Volume 3, section 6.1.
* Balmer lines: OpenStax Astronomy 2e, section 5.5. The wavelengths follow
  from the Rydberg formula, given in air.
* Balmer line strengths and widths: A. J. Pickles 1998, PASP 110, 863.
* Why the lines have a Lorentz shape (the pull of nearby particles on the
  atoms, pressure broadening): D. F. Gray, chapter 11.
* The temperature of each dwarf type: M. J. Pecaut and E. E. Mamajek 2013,
  ApJS 208, 9, table version 2022.04.16.
* Why an A star is steeper than a blackbody (hydrogen already in level 3
  absorbs red light more than blue, up to 8204 A) and the absorption formulas
  (hydrogen after Unsold, the H-minus ion): D. F. Gray, The Observation and
  Analysis of Stellar Photospheres, chapter 8.
* Temperature against depth: the gray atmosphere in the Eddington
  approximation, T^4 = (3/4) T_eff^4 (tau + 2/3).
"""

import json
import tomllib
from dataclasses import dataclass
from functools import cache, lru_cache
from pathlib import Path

import numpy as np
from astropy import constants, units
from astropy.modeling.physical_models import BlackBody
from scipy.optimize import brentq, curve_fit
from scipy.special import expn, voigt_profile

__all__ = [
    "BALMER_LINES_A",
    "DWARF_TEMPERATURES_K",
    "SETTINGS_TEMPLATE",
    "TELLURIC_BANDS",
    "StellarLine",
    "atmosphere_flux",
    "balmer_wavelength_air_a",
    "instrument_throughput",
    "line_factor",
    "planck_flux",
    "published_balmer_lines",
    "stellar_flux",
    "telluric_transmission",
]

_LIBRARY_FOLDER = Path(__file__).resolve().parents[2]
# The camera's measured and datasheet values, shipped with the settings
# template.
SETTINGS_TEMPLATE = _LIBRARY_FOLDER / "astrometrics.config.example.toml"
_CAMERA_SECTION = "Observatory.Camera.ZWO ASI533MM Pro"
# How much light the grating, optics and air pass at each color, measured on
# the real setup (Vega, 2026-09-25, at airmass 1.15). It is a property of the
# equipment, so the made-up frames use it as real frames would.
_THROUGHPUT_FILE = (
    _LIBRARY_FOLDER / "pipelines" / "spectroscopy" / "data" / "instrument_response_zwo_asi_533mm_pro.json"
)

# The refractive index of air for visible light.
_AIR_INDEX = 1.00028
# The energy that frees an electron from a hydrogen atom, in eV.
_HYDROGEN_IONIZATION_EV = 13.598
# The pressure of the free electrons at an A star's surface, in pascals. An
# illustrative value; a value three times higher or lower moves B-V by less
# than 0.07 mag.
_ELECTRON_PRESSURE_PA = 20.0

# The dark bands of the air, as (center in A, equivalent width in A, Gaussian
# width in A): oxygen's A and B bands and a water band. Approximate values for
# one airmass.
TELLURIC_BANDS = ((7620.0, 22.0, 8.0), (6880.0, 6.0, 5.0), (7240.0, 12.0, 45.0))


def balmer_wavelength_air_a(upper_level: int) -> float:
    """Give the wavelength in air of one hydrogen Balmer line.

    Parameters
    ----------
    upper_level : `int`
        The upper energy level: 3 for H-alpha, 4 for H-beta, 5 for H-gamma.

    Returns
    -------
    wavelength_a : `float`
        The wavelength in air, in angstroms.
    """
    reduced_mass = constants.m_p / (constants.m_p + constants.m_e)
    rydberg = (constants.Ryd * reduced_mass).to_value(1 / units.AA)
    return float(1.0 / (rydberg * (1 / 4 - 1 / upper_level**2)) / _AIR_INDEX)


# The three lines a made-up star can carry, in air, in angstroms.
BALMER_LINES_A = {
    "H-alpha": balmer_wavelength_air_a(3),
    "H-beta": balmer_wavelength_air_a(4),
    "H-gamma": balmer_wavelength_air_a(5),
}


# The temperature of each dwarf type whose spectrum the project ships, in K
# (Pecaut and Mamajek 2013, table version 2022.04.16).
DWARF_TEMPERATURES_K = {
    "o5v": 41400,
    "o9v": 33300,
    "b0v": 31400,
    "b1v": 26000,
    "b3v": 17000,
    "b8v": 12300,
    "b9v": 10700,
    "a0v": 9700,
    "a2v": 8800,
    "a3v": 8600,
    "a5v": 8100,
    "a7v": 7760,
    "f0v": 7220,
    "f2v": 6820,
    "f5v": 6550,
    "f6v": 6350,
    "f8v": 6180,
    "g0v": 5930,
    "g2v": 5770,
    "g5v": 5660,
    "g8v": 5480,
    "k0v": 5270,
    "k2v": 5100,
    "k3v": 4830,
    "k4v": 4600,
    "k5v": 4440,
    "k7v": 4100,
    "m0v": 3850,
    "m1v": 3660,
    "m2v": 3560,
    "m3v": 3430,
    "m4v": 3210,
    "m5v": 3060,
    "m6v": 2810,
}
_PICKLES = _LIBRARY_FOLDER / "pipelines" / "spectroscopy" / "data"
# The strips beside each line that give the light without it, in angstroms.
_LINE_STRIPS = {
    "H-alpha": ((6340.0, 6420.0), (6710.0, 6790.0)),
    "H-beta": ((4670.0, 4730.0), (5000.0, 5060.0)),
    "H-gamma": ((4200.0, 4240.0), (4430.0, 4490.0)),
}
_LIBRARY_RESOLVING_POWER = 500.0  # of the published spectra
# A fitted line counts when its dip stands this far above the fit's scatter,
# and its half width does not run toward the fit's limit.
_LINE_ABOVE_SCATTER, _WIDEST_HALF_WIDTH_A = 3.0, 30.0
# The published spectra, about 10 A wide themselves, cannot tell narrower
# lines apart, and a narrower one would be deeper than all the light.
_NARROWEST_HALF_WIDTH_A = 2.0


@dataclass(frozen=True)
class StellarLine:
    """One spectral line of a made-up star, as the star gives it off.

    Attributes
    ----------
    wavelength_a : `float`
        The center of the line in air, in angstroms.
    equivalent_width_a : `float`
        The width of a completely black gap that removes as much light, in
        angstroms. Positive is a dark (absorption) line. Negative is a bright
        (emission) line.
    half_width_a : `float`
        The half width at half depth of the line's Lorentz shape, before the
        camera blurs it, in angstroms. Blur widens a line and keeps its
        equivalent width.
    """

    wavelength_a: float
    equivalent_width_a: float
    half_width_a: float


def planck_flux(wavelength_a: np.ndarray, temperature_k: float) -> np.ndarray:
    """Give the light a blackbody surface sends out at each wavelength.

    Parameters
    ----------
    wavelength_a : `numpy.ndarray`
        Wavelengths, in angstroms.
    temperature_k : `float`
        The temperature, in kelvin.

    Returns
    -------
    flux : `numpy.ndarray`
        The flux per wavelength, in erg s^-1 cm^-2 A^-1.
    """
    unit = units.erg / (units.cm**2 * units.s * units.AA * units.sr)
    model = BlackBody(temperature=temperature_k * units.K, scale=1.0 * unit)
    return np.pi * model(np.asarray(wavelength_a, dtype=float) * units.AA).value


def _hydrogen_atmosphere_opacity(wavelength_a: np.ndarray, temperature_k: float) -> np.ndarray:
    """Give how strongly the gas of an A star absorbs each wavelength.

    Three things absorb: hydrogen atoms that lose their electron to the light
    (Unsold's formula over the energy levels that the photon can reach), the
    H-minus ion (Gray's fit), and free electrons that scatter light.

    Parameters
    ----------
    wavelength_a : `numpy.ndarray`
        Wavelengths, in angstroms.
    temperature_k : `float`
        The gas temperature, in kelvin.

    Returns
    -------
    opacity : `numpy.ndarray`
        The absorbing area per neutral hydrogen atom, in cm^2.
    """
    wavelength = np.asarray(wavelength_a, dtype=float)
    theta = 5040.0 / temperature_k
    photon_ev = 12398.42 / wavelength
    # Light given back by atoms that are already excited.
    stimulated = 1.0 - 10.0 ** (-theta * photon_ev)

    def boltzmann(level: np.ndarray) -> np.ndarray:
        """Give the share of hydrogen excited to a level, up to a constant.

        Returns
        -------
        share : `numpy.ndarray`
            The share.
        """
        excitation_ev = _HYDROGEN_IONIZATION_EV * (1.0 - 1.0 / level**2)
        return 10.0 ** (-theta * excitation_ev)

    # The lowest level whose electron this photon can free (the limit of
    # level n is at 911.76 A times n squared).
    lowest = np.ceil(np.sqrt(wavelength / 911.76))
    levels = sum(boltzmann(lowest + step) / (lowest + step) ** 3 for step in range(3))
    levels = levels + np.log10(np.e) / (2.0 * theta * _HYDROGEN_IONIZATION_EV) * boltzmann(lowest + 3)
    hydrogen = 1.0449e-26 * wavelength**3 * levels * stimulated

    coefficients = (1.99654, -1.18267e-5, 2.64243e-6, -4.40524e-10, 3.23992e-14, -1.39568e-18, 2.78701e-23)
    cross_section = sum(value * wavelength**power for power, value in enumerate(coefficients)) * 1e-18
    cross_section = np.where(
        (wavelength > 1400) & (wavelength < 16419), np.clip(cross_section, 0.0, None), 0.0
    )
    pressure_cgs = _ELECTRON_PRESSURE_PA * 10.0
    h_minus = 4.158e-10 * cross_section * pressure_cgs * theta**2.5 * 10.0 ** (0.754 * theta) * stimulated

    # The number of ionized hydrogen atoms per neutral one (Saha's equation).
    thermal_j = constants.k_B.si.value * temperature_k
    ionized_per_neutral = (
        (thermal_j / _ELECTRON_PRESSURE_PA)
        * (2 * np.pi * constants.m_e.si.value * thermal_j / constants.h.si.value**2) ** 1.5
        * np.exp(-_HYDROGEN_IONIZATION_EV * constants.e.si.value / thermal_j)
    )
    return hydrogen + h_minus + constants.sigma_T.cgs.value * ionized_per_neutral


# The optical depths the outgoing light is summed over.
_DEPTHS = np.concatenate([[0.0], np.geomspace(1e-4, 40.0, 300)])


def _emergent_flux(wavelength_a: np.ndarray, temperature_k: float, depth_scale: float) -> np.ndarray:
    """Sum the light leaving the model atmosphere at each wavelength.

    Parameters
    ----------
    wavelength_a : `numpy.ndarray`
        Wavelengths, in angstroms.
    temperature_k : `float`
        The star's effective temperature, in kelvin.
    depth_scale : `float`
        The number that turns an opacity into its ratio to the mean opacity.

    Returns
    -------
    flux : `numpy.ndarray`
        The flux at the surface, in erg s^-1 cm^-2 A^-1: ``2 pi`` times the
        integral of ``B(T(tau)) E2(tau_lambda)`` over ``tau_lambda``.
    """
    wavelength = np.atleast_1d(np.asarray(wavelength_a, dtype=float))
    ratio = depth_scale * _hydrogen_atmosphere_opacity(wavelength, temperature_k)
    mean_depth = _DEPTHS[np.newaxis, :] / ratio[:, np.newaxis]
    temperature = temperature_k * (0.75 * (mean_depth + 2.0 / 3.0)) ** 0.25
    h, c, k = constants.h.cgs.value, constants.c.cgs.value, constants.k_B.cgs.value
    wavelength_cm = wavelength[:, np.newaxis] * 1e-8
    exponent = np.minimum(h * c / (wavelength_cm * k * temperature), 700.0)
    source = 2 * h * c**2 / wavelength_cm**5 / np.expm1(exponent) * 1e-8
    return 2 * np.pi * np.trapezoid(source * expn(2, _DEPTHS)[np.newaxis, :], _DEPTHS, axis=1)


@lru_cache(maxsize=8)
def _depth_scale(temperature_k: float) -> float:
    """Find the opacity scale at which the star gives off sigma T^4 in all.

    Parameters
    ----------
    temperature_k : `float`
        The star's effective temperature, in kelvin.

    Returns
    -------
    scale : `float`
        The number that turns an opacity into its ratio to the mean opacity.
    """
    grid = np.geomspace(300.0, 3e5, 1500)
    total = constants.sigma_sb.cgs.value * temperature_k**4
    first_guess = -np.log10(_hydrogen_atmosphere_opacity(np.array([5000.0]), temperature_k)[0])

    def excess(log_scale: float) -> float:
        """Give the share by which the total light is too large.

        Returns
        -------
        excess : `float`
            The total over sigma T^4, minus 1.
        """
        return float(np.trapezoid(_emergent_flux(grid, temperature_k, 10.0**log_scale), grid) / total - 1.0)

    return float(10.0 ** brentq(excess, first_guess - 2.0, first_guess + 2.0, xtol=1e-4))


def atmosphere_flux(wavelength_a: np.ndarray, temperature_k: float) -> np.ndarray:
    """Give the continuum of an A star with hydrogen's color-dependent gas.

    The model is one atmosphere whose temperature rises with depth. Where the
    gas absorbs more (red light, for hydrogen in level 3), we see higher,
    cooler layers. So the spectrum is steeper than the blackbody at the same
    temperature. No number in it was fitted to a measured spectrum.

    Parameters
    ----------
    wavelength_a : `numpy.ndarray`
        Wavelengths, in angstroms.
    temperature_k : `float`
        The star's effective temperature, in kelvin.

    Returns
    -------
    flux : `numpy.ndarray`
        The flux per wavelength at the surface, in erg s^-1 cm^-2 A^-1.
    """
    return _emergent_flux(wavelength_a, temperature_k, _depth_scale(float(temperature_k)))


def line_factor(wavelength_a: np.ndarray, line: StellarLine) -> np.ndarray:
    """Give the factor one Lorentz line puts on the continuum.

    Parameters
    ----------
    wavelength_a : `numpy.ndarray`
        Wavelengths, in angstroms.
    line : `StellarLine`
        The line.

    Returns
    -------
    factor : `numpy.ndarray`
        ``1 - D g^2 / ((w - w0)^2 + g^2)`` with ``D = W / (pi g)`` and ``g``
        the half width, so the whole area under the dip is the equivalent
        width.
    """
    depth = line.equivalent_width_a / (np.pi * line.half_width_a)
    offset = np.asarray(wavelength_a, dtype=float) - line.wavelength_a
    return 1.0 - depth * line.half_width_a**2 / (offset**2 + line.half_width_a**2)


@cache
def published_balmer_lines(temperature_k: float) -> tuple[tuple[str, float, float], ...]:
    """Give the Balmer lines of the published spectrum nearest in temperature.

    A Lorentz line, blurred as the published spectra are, is fitted to each
    line against a straight continuum through two strips beside it.

    Parameters
    ----------
    temperature_k : `float`
        The star's temperature, in kelvin.

    Returns
    -------
    lines : `tuple` [`tuple` [`str`, `float`, `float`]]
        The line's name, equivalent width and half width, in angstroms, for
        each line the spectrum shows clearly. The width counts the whole
        Lorentz shape, far wings included.
    """
    name = min(DWARF_TEMPERATURES_K, key=lambda n: abs(np.log(DWARF_TEMPERATURES_K[n] / temperature_k)))
    wavelength, flux = np.loadtxt(_PICKLES / f"{name}.txt", delimiter=",", skiprows=1, unpack=True)
    found = []
    for line, ((low, start), (stop, high)) in _LINE_STRIPS.items():
        rest = BALMER_LINES_A[line]
        beside = ((wavelength >= low) & (wavelength <= start)) | ((wavelength >= stop) & (wavelength <= high))
        slope, level = np.polyfit(wavelength[beside], flux[beside], 1)
        inside = (wavelength >= start) & (wavelength <= stop)
        offset = wavelength[inside] - rest
        depth = 1.0 - flux[inside] / (slope * wavelength[inside] + level)
        blur = rest / _LIBRARY_RESOLVING_POWER / (2.0 * np.sqrt(2.0 * np.log(2.0)))

        def seen(
            x: np.ndarray, area: float, middle: float, half_width: float, blur: float = blur
        ) -> np.ndarray:
            """Give a Lorentz line as the published spectrum would show it.

            Returns
            -------
            depth : `numpy.ndarray`
                The share of light missing.
            """
            return area * voigt_profile(x - middle, blur, half_width)

        (area, middle, half_width), _ = curve_fit(
            seen,
            offset,
            depth,
            p0=(5.0, 0.0, 10.0),
            bounds=((0.0, -10.0, _NARROWEST_HALF_WIDTH_A), (100.0, 10.0, 60.0)),
        )
        scatter = np.std(depth - seen(offset, area, middle, half_width))
        peak = seen(middle, area, middle, half_width)
        if peak >= _LINE_ABOVE_SCATTER * scatter and half_width <= _WIDEST_HALF_WIDTH_A:
            found.append((line, round(float(area), 1), round(float(half_width), 1)))
    return tuple(found)


def stellar_flux(
    wavelength_a: np.ndarray,
    temperature_k: float,
    lines: tuple[StellarLine, ...] = (),
    hydrogen_atmosphere: bool = False,
) -> np.ndarray:
    """Give a made-up star's spectrum, scaled to 1 between 5450 and 5550 A.

    The scale uses the continuum alone, so the lines do not move it.

    Parameters
    ----------
    wavelength_a : `numpy.ndarray`
        Wavelengths, in angstroms.
    temperature_k : `float`
        The star's temperature, in kelvin.
    lines : `tuple` [`StellarLine`], optional
        The star's lines.
    hydrogen_atmosphere : `bool`, optional
        Use `atmosphere_flux` for the continuum instead of a Planck curve.

    Returns
    -------
    flux : `numpy.ndarray`
        The relative flux per wavelength.
    """
    continuum = atmosphere_flux if hydrogen_atmosphere else planck_flux
    reference = np.arange(5450.0, 5551.0, 5.0)
    flux = continuum(wavelength_a, temperature_k) / np.mean(continuum(reference, temperature_k))
    for line in lines:
        flux = flux * line_factor(wavelength_a, line)
    return flux


def telluric_transmission(wavelength_a: np.ndarray) -> np.ndarray:
    """Give the share of light the air's dark bands let through.

    Parameters
    ----------
    wavelength_a : `numpy.ndarray`
        Wavelengths, in angstroms.

    Returns
    -------
    transmission : `numpy.ndarray`
        From 0 to 1.
    """
    transmission = np.ones_like(np.asarray(wavelength_a, dtype=float))
    for center, width, sigma in TELLURIC_BANDS:
        transmission *= line_factor(wavelength_a, StellarLine(center, width, sigma))
    return transmission


@lru_cache(maxsize=1)
def _equipment_curves() -> tuple[np.ndarray, np.ndarray, dict]:
    """Read the camera's sensitivity curve and the setup's pass-through.

    Returns
    -------
    wavelength_a, efficiency : `numpy.ndarray`
        The sensor's quantum efficiency.
    throughput : `dict`
        The stored pass-through measurement.
    """
    with SETTINGS_TEMPLATE.open("rb") as handle:
        curve = tomllib.load(handle)[_CAMERA_SECTION]["quantum_efficiency"]
    throughput = json.loads(_THROUGHPUT_FILE.read_text(encoding="utf-8"))
    wavelength_a = np.array(curve["wavelength_nm"]) * 10.0
    return wavelength_a, np.array(curve["quantum_efficiency_fraction"]), throughput


def instrument_throughput(wavelength_a: np.ndarray) -> np.ndarray:
    """Give the relative counts the setup makes of a flat spectrum.

    It is the sensor's sensitivity times the measured pass-through of the
    grating, optics and air. Outside the measured range the pass-through is
    held at its end value in the red, and falls to nothing between 4200 and
    3700 A in the blue.

    Parameters
    ----------
    wavelength_a : `numpy.ndarray`
        Wavelengths, in angstroms.

    Returns
    -------
    throughput : `numpy.ndarray`
        Relative counts per pixel for a flux of 1.
    """
    wavelength = np.asarray(wavelength_a, dtype=float)
    efficiency_wavelength, efficiency, throughput = _equipment_curves()
    low = throughput["minimum_wavelength_angstrom"]
    high = throughput["maximum_wavelength_angstrom"]
    # The file's polynomial gives the natural log of the pass-through against
    # (wavelength - 6000 A) / 2000 A.
    scaled = (np.clip(wavelength, low, high) - 6000.0) / 2000.0
    passed = np.exp(np.polyval(throughput["coefficients"], scaled))
    blue_edge = np.clip((wavelength - 3700.0) / (low - 3700.0), 0.0, 1.0)
    return np.interp(wavelength, efficiency_wavelength, efficiency) * passed * blue_edge
