"""Purpose: Measure one spectral line without the pipeline's own methods.

Description: The pipeline reports the depth and equivalent width of each line.
To judge them a test needs a second, independent measurement. This one fits,
around the line's wavelength, a scaled blackbody times a local tilted straight
line times a Gaussian dip::

    M(l) = B(l, T) [a + b (l - l0)] [1 - D exp(-(l - l1)^2 / 2 s^2)]

B(l, T) is Planck's curve at the star's temperature, scaled so that its mean
from 5450 to 5550 A is 1, as the spectrum is. a and b give the local height
and tilt, D the depth (negative for a bright line), s the width and l1 the
line's center; l0 is its wavelength in the laboratory. The equivalent width of
the Gaussian is ``W = D s sqrt(2 pi)`` (D. F. Gray, The Observation and
Analysis of Stellar Photospheres). Blur makes D smaller and s larger but
keeps W.
"""

from dataclasses import dataclass

import numpy as np
from scipy.optimize import curve_fit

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
        D, the share of the continuum removed at the center.
    sigma_a : `float`
        s, the Gaussian width as seen, in angstroms.
    equivalent_width_a, equivalent_width_err_a : `float`
        W and its 1-sigma error, in angstroms.
    wavelength_a, model : `numpy.ndarray`
        The fitted curve over the window, for a figure.
    """

    center_a: float
    center_err_a: float
    depth: float
    sigma_a: float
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
    """Fit a tilted blackbody times a Gaussian line around one wavelength.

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

    def model(x: np.ndarray, a: float, b: float, depth: float, sigma: float, center: float) -> np.ndarray:
        """Give the scaled blackbody times a tilted line and a dip.

        Returns
        -------
        flux : `numpy.ndarray`
            The model at each wavelength.
        """
        continuum = planck_flux(x, temperature_k) / scale * (a + b * (x - rest_a))
        return continuum * (1.0 - depth * np.exp(-0.5 * ((x - center) / sigma) ** 2))

    start = (1.0, 0.0, 0.1, 35.0, rest_a)
    bounds = ((0.2, -0.01, -8.0, 8.0, rest_a - 40.0), (5.0, 0.01, 1.0, 80.0, rest_a + 40.0))
    sigma = None if error is None else np.asarray(error, dtype=float)[use]
    # Start once as a dark line and once as a bright one, and keep the better.
    best = None
    for depth in (0.15, -0.5):
        try:
            found, covariance = curve_fit(
                model,
                wavelength[use],
                values[use],
                p0=(start[0], start[1], depth, start[3], start[4]),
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
    depth, width_sigma, center = found[2], found[3], found[4]
    area = np.sqrt(2.0 * np.pi)
    equivalent_width = depth * width_sigma * area
    gradient = np.array([width_sigma * area, depth * area])
    variance = float(gradient @ covariance[2:4, 2:4] @ gradient)
    x = wavelength[use]
    return LineFit(
        center_a=float(center),
        center_err_a=float(np.sqrt(covariance[4, 4])),
        depth=float(depth),
        sigma_a=float(width_sigma),
        equivalent_width_a=float(equivalent_width),
        equivalent_width_err_a=float(np.sqrt(max(variance, 0.0))),
        wavelength_a=x,
        model=model(x, *found),
    )
