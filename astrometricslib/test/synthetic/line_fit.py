"""Purpose: Measure one spectral line without the pipeline's own methods.

Description: The pipeline reports the depth and equivalent width of each line.
To judge them a test needs a second, independent measurement. This one fits,
around the line's wavelength, a scaled blackbody times a local tilted straight
line times a Lorentz line seen through the camera's blur::

    M(l) = B(l, T) [a + b (l - l0)] [1 - W V(l - l1; s, g)]

B(l, T) is Planck's curve at the star's temperature, scaled so that its mean
from 5450 to 5550 A is 1, as the spectrum is. a and b give the local height
and tilt, W the equivalent width (negative for a bright line) and l1 the
line's center; l0 is its wavelength in the laboratory. V is the Voigt shape,
of area 1: a Lorentz line of half width g blurred by a bell of width s, the
camera's blur, which is held fixed. It knows the shape the frames were made
with, so it can give back the whole width, far wings included.
"""

from dataclasses import dataclass

import numpy as np
from scipy.optimize import curve_fit
from scipy.special import voigt_profile

from astrometricslib.test.synthetic.gold_field import CAMERA_BLUR_SIGMA_A
from astrometricslib.test.synthetic.stellar_models import planck_flux

__all__ = ["LineFit", "fit_line", "scaled_to_visual"]

# The band the spectra are scaled in, in angstroms.
_SCALE_BAND_A = (5450.0, 5550.0)


@dataclass(frozen=True, eq=False)
class LineFit:
    """One fitted line.

    Attributes
    ----------
    center_a, center_err_a : `float`
        The line's center and its 1-sigma error, in angstroms.
    depth : `float`
        The share of the continuum removed at the center, as seen.
    half_width_a : `float`
        g, the Lorentz half width before the blur, in angstroms.
    equivalent_width_a, equivalent_width_err_a : `float`
        W and its 1-sigma error, in angstroms.
    wavelength_a, model : `numpy.ndarray`
        The fitted curve over the window, for a figure.
    """

    center_a: float
    center_err_a: float
    depth: float
    half_width_a: float
    equivalent_width_a: float
    equivalent_width_err_a: float
    wavelength_a: np.ndarray
    model: np.ndarray


def scaled_to_visual(wavelength_a: np.ndarray, flux: np.ndarray) -> float:
    """Give the number that makes a spectrum's mean 1 from 5450 to 5550 A.

    Parameters
    ----------
    wavelength_a : `numpy.ndarray`
        Wavelengths, in angstroms.
    flux : `numpy.ndarray`
        The spectrum.

    Returns
    -------
    factor : `float`
        ``flux * factor`` has a mean of 1 in the band.
    """
    band = (wavelength_a >= _SCALE_BAND_A[0]) & (wavelength_a <= _SCALE_BAND_A[1]) & np.isfinite(flux)
    return float(1.0 / np.mean(np.asarray(flux)[band]))


def fit_line(
    wavelength_a: np.ndarray,
    flux: np.ndarray,
    error: np.ndarray | None,
    rest_a: float,
    temperature_k: float,
    window_a: float = 200.0,
) -> LineFit | None:
    """Fit a tilted blackbody times a blurred Lorentz line at one place.

    Parameters
    ----------
    wavelength_a : `numpy.ndarray`
        Wavelengths, in angstroms.
    flux : `numpy.ndarray`
        The spectrum, scaled to 1 from 5450 to 5550 A.
    error : `numpy.ndarray` or `None`
        The 1-sigma error of each sample. The fit takes it at its word, so
        the line's error bar tests it. `None` weighs every sample alike and
        takes the error from the scatter around the fit.
    rest_a : `float`
        The line's wavelength in the laboratory, in angstroms.
    temperature_k : `float`
        The star's temperature, in kelvin.
    window_a : `float`, optional
        How far on each side of the line is fitted, in angstroms.

    Returns
    -------
    fit : `LineFit` or `None`
        `None` when the window holds too few samples or the fit fails.
    """
    wavelength = np.asarray(wavelength_a, dtype=float)
    values = np.asarray(flux, dtype=float)
    use = (np.abs(wavelength - rest_a) <= window_a) & np.isfinite(values)
    if error is not None:
        use &= np.isfinite(error) & (np.asarray(error) > 0)
    if use.sum() < 12:
        return None
    reference = np.arange(_SCALE_BAND_A[0], _SCALE_BAND_A[1] + 1.0, 5.0)
    scale = np.mean(planck_flux(reference, temperature_k))

    def model(x: np.ndarray, a: float, b: float, width: float, half: float, center: float) -> np.ndarray:
        """Give the scaled blackbody times a tilted line and a dip.

        Returns
        -------
        flux : `numpy.ndarray`
            The model at each wavelength.
        """
        continuum = planck_flux(x, temperature_k) / scale * (a + b * (x - rest_a))
        return continuum * (1.0 - width * voigt_profile(x - center, CAMERA_BLUR_SIGMA_A, half))

    bounds = ((0.2, -0.01, -100.0, 1.0, rest_a - 40.0), (5.0, 0.01, 100.0, 40.0, rest_a + 40.0))
    sigma = None if error is None else np.asarray(error, dtype=float)[use]
    # Start once as a dark line and once as a bright one, and keep the better.
    best = None
    for start_width in (10.0, -20.0):
        try:
            found, covariance = curve_fit(
                model,
                wavelength[use],
                values[use],
                p0=(1.0, 0.0, start_width, 10.0, rest_a),
                bounds=bounds,
                sigma=sigma,
                absolute_sigma=sigma is not None,
            )
        except RuntimeError, ValueError:
            continue
        chi = np.sum(
            ((values[use] - model(wavelength[use], *found)) / (1.0 if sigma is None else sigma)) ** 2
        )
        if best is None or chi < best[0]:
            best = (chi, found, covariance)
    if best is None:
        return None
    _, found, covariance = best
    equivalent_width, half, center = found[2], found[3], found[4]
    x = wavelength[use]
    return LineFit(
        center_a=float(center),
        center_err_a=float(np.sqrt(covariance[4, 4])),
        depth=float(equivalent_width * voigt_profile(0.0, CAMERA_BLUR_SIGMA_A, half)),
        half_width_a=float(half),
        equivalent_width_a=float(equivalent_width),
        equivalent_width_err_a=float(np.sqrt(max(covariance[2, 2], 0.0))),
        wavelength_a=x,
        model=model(x, *found),
    )
