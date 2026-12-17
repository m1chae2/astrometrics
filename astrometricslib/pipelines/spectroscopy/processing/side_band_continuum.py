"""Purpose: Fit the continuum beside a spectral line from two side bands.

Description: A line or band is measured against the continuum next to it.
That continuum is a low-degree polynomial fitted, without weights, to the
samples in two bands, one on each side of the line. The feature detector
(`spectral_feature_detector`) uses it to measure a dip's depth, and the
equivalent-width measurement (`equivalent_width`) uses it to measure the area
of the same dip. Both read it from here, so the two can never use different
continuums for the same line.

The functions work on a stack of many rows at once (one row per line
position), because the detector measures thousands of control positions for
one spectrum. A single measurement is a stack of one row.
"""

import numpy as np

__all__ = ["evaluate_continuum", "fit_continuums", "has_both_sides", "side_band_mask"]


def side_band_mask(offsets: np.ndarray, inner_edge: float, outer_edge: float) -> np.ndarray:
    """Say which samples lie in the two side bands of a line.

    Parameters
    ----------
    offsets : `numpy.ndarray`
        Sample wavelengths relative to the line's center, in Angstroms. Any
        shape.
    inner_edge : `float`
        How far from the center the bands start, in Angstroms.
    outer_edge : `float`
        How far from the center the bands end, in Angstroms.

    Returns
    -------
    in_band : `numpy.ndarray`
        `True` where a sample is farther than `inner_edge` and at most
        `outer_edge` from the center, on either side. Same shape as
        `offsets`.
    """
    distance = np.abs(offsets)
    return (distance > inner_edge) & (distance <= outer_edge)


def has_both_sides(offsets: np.ndarray, in_band: np.ndarray) -> np.ndarray:
    """Say whether the side bands hold samples on both sides of the center.

    A band on one side only would make the fitted curve extrapolate across
    the line, so a measurement needs both.

    Parameters
    ----------
    offsets : `numpy.ndarray`
        Sample wavelengths relative to the line's center, in Angstroms.
    in_band : `numpy.ndarray`
        The band samples (see `side_band_mask`), the same shape.

    Returns
    -------
    both_sides : `numpy.ndarray`
        For each row, `True` when the band holds a sample below and a sample
        above the center. One value per row of a 2-D input, one value for a
        1-D input.
    """
    return (in_band & (offsets < 0)).any(axis=-1) & (in_band & (offsets > 0)).any(axis=-1)


def evaluate_continuum(coefficients: np.ndarray, offsets: np.ndarray) -> np.ndarray:
    """Evaluate the continuum polynomials (Horner's rule, as `numpy.polyval`).

    Parameters
    ----------
    coefficients : `numpy.ndarray`
        One row of coefficients per continuum, highest power first, shape
        (continuums, degree + 1).
    offsets : `numpy.ndarray`
        Wavelengths relative to the line, shape (continuums, samples). The
        same scale the fit used.

    Returns
    -------
    values : `numpy.ndarray`
        Each continuum at its own offsets, shape (continuums, samples).
    """
    result = np.zeros_like(offsets) + coefficients[:, :1]
    for column in range(1, coefficients.shape[1]):
        result = result * offsets + coefficients[:, column : column + 1]
    return result


def fit_continuums(offsets: np.ndarray, values: np.ndarray, polynomial_degree: int) -> np.ndarray:
    """Fit one continuum polynomial per row by least squares, all rows at once.

    Every row has the same number of samples, so the fits stack into one
    batch. As in `numpy.polyfit`, each column of a row's Vandermonde matrix
    (the table of powers of the offsets) is scaled to unit length, the
    least-squares solution is found with the pseudo-inverse at polyfit's
    cutoff, and the scaling is then undone. The result agrees with a
    separate `numpy.polyfit` of each row to rounding error.

    Parameters
    ----------
    offsets : `numpy.ndarray`
        Sample wavelengths relative to the line, shape (continuums,
        samples). Any scale works; use the same scale to evaluate.
    values : `numpy.ndarray`
        The brightness at each sample, the same shape.
    polynomial_degree : `int`
        The degree of the curve.

    Returns
    -------
    coefficients : `numpy.ndarray`
        One row of polynomial coefficients per continuum, highest power
        first, shape (continuums, degree + 1).
    """
    sample_count = offsets.shape[1]
    # Build the powers the way `numpy.vander` does: each column is the one on
    # its right times the offsets.
    matrix = np.ones((*offsets.shape, polynomial_degree + 1))
    for column in range(polynomial_degree - 1, -1, -1):
        matrix[:, :, column] = matrix[:, :, column + 1] * offsets
    scale = np.sqrt((matrix * matrix).sum(axis=1))
    pseudo_inverse = np.linalg.pinv(
        matrix / scale[:, None, :], rcond=sample_count * np.finfo(offsets.dtype).eps
    )
    solution = (pseudo_inverse @ values[:, :, None])[:, :, 0]
    return solution / scale
