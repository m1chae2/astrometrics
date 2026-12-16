"""Purpose: Remove (or add) interstellar reddening from a spectrum.

Description: Dust between us and a star absorbs blue light more than red
light. The star then looks redder than it is, and its spectrum is tilted
toward the red. This is called interstellar extinction (dimming) and
reddening (the colour change). The size of the reddening is given by the
colour excess E(B-V): how many magnitudes redder the star's B-V colour is
than the colour it would have without dust.

This module turns a colour excess into a dimming at each wavelength with the
Cardelli, Clayton and Mathis (1989) law, and uses that to undo the reddening
of a spectrum. The law describes the average dust in our galaxy with one
number, R_V = A(V) / E(B-V), the ratio of the dimming in the visual (V) band
to the colour excess. The common value is R_V = 3.1.

Formula (Cardelli, Clayton and Mathis 1989, ApJ 345, 245, equations 1 to 3).
With x = 1 / (wavelength in micrometres), the dimming in magnitudes at any
wavelength is A(wavelength) = A(V) * (a(x) + b(x) / R_V). The two functions
a(x) and b(x) are fixed polynomials and rational terms in x:

* Infrared, 0.3 <= x <= 1.1: a = 0.574 x^1.61 and b = -0.527 x^1.61.
* Optical and near infrared, 1.1 <= x <= 3.3, with y = x - 1.82:
  a = 1 + 0.17699 y - 0.50447 y^2 - 0.02427 y^3 + 0.72085 y^4
  + 0.01979 y^5 - 0.77530 y^6 + 0.32999 y^7, and
  b = 1.41338 y + 2.28305 y^2 + 1.07233 y^3 - 5.38434 y^4
  - 0.62251 y^5 + 5.30260 y^6 - 2.09002 y^7.
* Ultraviolet, 3.3 <= x <= 8: a = 1.752 - 0.316 x
  - 0.104 / ((x - 4.67)^2 + 0.341) + F_a(x) and b = -3.090 + 1.825 x
  + 1.206 / ((x - 4.62)^2 + 0.263) + F_b(x), where F_a and F_b are zero for
  x < 5.9 and otherwise F_a = -0.04473 (x - 5.9)^2 - 0.009779 (x - 5.9)^3
  and F_b = 0.2130 (x - 5.9)^2 + 0.1207 (x - 5.9)^3.

The law comes from the dust_extinction package (`CCM89`); the
formula above is what it computes. The law holds from 1250 Angstroms
(x = 8) to 3.33 micrometres (x = 0.3). The instrument here sees 3000 to
10000 Angstroms, so only the infrared piece, the optical piece and the
first part of the ultraviolet piece are used.

This is an average law. Real dust differs from line of sight to line of
sight, so a dereddened spectrum is a better estimate of the star's own
colour, not an exact one.
"""

import astropy.units as u
import numpy as np
from dust_extinction.parameter_averages import CCM89

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)

__all__ = [
    "CCM89_MAXIMUM_WAVELENGTH_ANGSTROM",
    "CCM89_MINIMUM_WAVELENGTH_ANGSTROM",
    "STANDARD_R_V",
    "ccm89_extinction_ratio",
    "deredden_spectrum",
    "extinction_magnitudes",
    "redden_spectrum",
]

STANDARD_R_V = TunedParameter(
    name="spectroscopy.standard_r_v",
    default=3.1,
    unit="ratio",
    description="The ratio A(V) over E(B-V) for average galactic dust (Cardelli, Clayton and Mathis 1989).",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.PUBLISHED_CONSTANT,
    register_entry="SPE-21",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("bundled reference templates", "M 13"),
)
"""The ratio A(V) / E(B-V) for average galactic dust (Cardelli, Clayton and
Mathis 1989). A(V) is the dimming in magnitudes in the V band."""

CCM89_MINIMUM_WAVELENGTH_ANGSTROM = 1250.0
"""The shortest wavelength the law covers, in Angstroms (x = 8)."""

CCM89_MAXIMUM_WAVELENGTH_ANGSTROM = 33333.0
"""The longest wavelength the law covers, in Angstroms (x = 0.3)."""


def _ccm89_law(r_v: float) -> CCM89:
    """Build the dust_extinction form of the law for one R_V.

    Parameters
    ----------
    r_v : `float`
        The ratio A(V) / E(B-V) of the dust.

    Returns
    -------
    law : `dust_extinction.parameter_averages.CCM89`
        The Cardelli, Clayton and Mathis law for that R_V.
    """
    return CCM89(Rv=r_v)


def _check_wavelengths(wavelength_angstrom: np.ndarray, r_v: float) -> np.ndarray:
    """Check R_V and the wavelength range; return the wavelengths as floats.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        Wavelengths in Angstroms.
    r_v : `float`
        The ratio A(V) / E(B-V) of the dust.

    Returns
    -------
    wavelengths : `numpy.ndarray`
        The wavelengths as a float array.

    Raises
    ------
    ValueError
        If a wavelength lies outside the range the law covers, or `r_v` is
        not positive.
    """
    if r_v <= 0:
        raise ValueError(f"R_V must be positive, got {r_v}.")
    wavelengths = np.asarray(wavelength_angstrom, dtype=float)
    if wavelengths.size and (
        np.nanmin(wavelengths) < CCM89_MINIMUM_WAVELENGTH_ANGSTROM
        or np.nanmax(wavelengths) > CCM89_MAXIMUM_WAVELENGTH_ANGSTROM
    ):
        raise ValueError(
            "The Cardelli, Clayton and Mathis law covers "
            f"{CCM89_MINIMUM_WAVELENGTH_ANGSTROM:.0f} to {CCM89_MAXIMUM_WAVELENGTH_ANGSTROM:.0f} Angstroms."
        )
    return wavelengths


def ccm89_extinction_ratio(wavelength_angstrom: np.ndarray, r_v: float | None = None) -> np.ndarray:
    """Give the dimming at each wavelength as a multiple of the V-band dimming.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        Wavelengths in Angstroms, from `CCM89_MINIMUM_WAVELENGTH_ANGSTROM`
        to `CCM89_MAXIMUM_WAVELENGTH_ANGSTROM`.
    r_v : `float`, optional
        The ratio A(V) / E(B-V) of the dust. Defaults to `STANDARD_R_V`.

    Returns
    -------
    ratio : `numpy.ndarray`
        A(wavelength) / A(V) at each wavelength. It is 1.0 near 5500
        Angstroms, larger in the blue and smaller in the red. A wavelength
        outside the range the law covers, or an `r_v` that is not positive,
        raises `ValueError`.
    """
    if r_v is None:
        r_v = resolve(STANDARD_R_V).value
    wavelengths = _check_wavelengths(wavelength_angstrom, r_v)
    return np.asarray(_ccm89_law(r_v)(wavelengths * u.AA), dtype=float)


def extinction_magnitudes(
    wavelength_angstrom: np.ndarray, ebv: float, r_v: float | None = None
) -> np.ndarray:
    """Give the dimming, in magnitudes, that dust of a given reddening causes.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        Wavelengths in Angstroms.
    ebv : `float`
        The colour excess E(B-V), in magnitudes. Zero means no dust.
    r_v : `float`, optional
        The ratio A(V) / E(B-V). Defaults to `STANDARD_R_V`.

    Returns
    -------
    dimming : `numpy.ndarray`
        A(wavelength) in magnitudes, equal to `r_v` * `ebv` times the ratio
        from `ccm89_extinction_ratio`.
    """
    if r_v is None:
        r_v = resolve(STANDARD_R_V).value
    return r_v * ebv * ccm89_extinction_ratio(wavelength_angstrom, r_v)


def redden_spectrum(
    wavelength_angstrom: np.ndarray, flux: np.ndarray, ebv: float, r_v: float | None = None
) -> np.ndarray:
    """Apply interstellar dimming to a spectrum.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        Wavelengths in Angstroms.
    flux : `numpy.ndarray`
        The brightness at each wavelength.
    ebv : `float`
        The colour excess E(B-V), in magnitudes.
    r_v : `float`, optional
        The ratio A(V) / E(B-V). Defaults to `STANDARD_R_V`.

    Returns
    -------
    reddened_flux : `numpy.ndarray`
        `flux` times 10 to the power of -0.4 A(wavelength), from the
        package's `extinguish`.
    """
    if r_v is None:
        r_v = resolve(STANDARD_R_V).value
    wavelengths = _check_wavelengths(wavelength_angstrom, r_v)
    transmission = _ccm89_law(r_v).extinguish(wavelengths * u.AA, Ebv=ebv)
    return np.asarray(flux, dtype=float) * np.asarray(transmission, dtype=float)


def deredden_spectrum(
    wavelength_angstrom: np.ndarray, flux: np.ndarray, ebv: float, r_v: float | None = None
) -> np.ndarray:
    """Remove interstellar dimming from a spectrum.

    Parameters
    ----------
    wavelength_angstrom : `numpy.ndarray`
        Wavelengths in Angstroms.
    flux : `numpy.ndarray`
        The observed brightness at each wavelength.
    ebv : `float`
        The colour excess E(B-V), in magnitudes.
    r_v : `float`, optional
        The ratio A(V) / E(B-V). Defaults to `STANDARD_R_V`.

    Returns
    -------
    intrinsic_flux : `numpy.ndarray`
        `flux` times 10 to the power of +0.4 A(wavelength): the brightness
        the star would show without the dust.
    """
    if r_v is None:
        r_v = resolve(STANDARD_R_V).value
    wavelengths = _check_wavelengths(wavelength_angstrom, r_v)
    transmission = _ccm89_law(r_v).extinguish(wavelengths * u.AA, Ebv=ebv)
    return np.asarray(flux, dtype=float) / np.asarray(transmission, dtype=float)
