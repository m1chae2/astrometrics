"""Purpose: Tests of the per-star width measurement of the detections table.

Description: `measure_detection_widths` gives each detected star the FWHM of a
Gaussian with the same second moments as its pixels. These tests plant
Gaussian stars of a known width in a noisy image and check the measured
widths, the order of the answers and the NaN for a star the finder placed
outside the image.
"""

import numpy as np
import pytest

from astrometricslib.pipelines.astrometry.processing.detection_widths import measure_detection_widths

_FWHM_PX = 3.0
_SIGMA_PX = _FWHM_PX / 2.3548


def _image_with_stars(positions: list[tuple[float, float]]) -> np.ndarray:
    """Make a noisy image with one Gaussian star at each position.

    Parameters
    ----------
    positions : `list` [`tuple` [`float`, `float`]]
        The (x, y) place of each star, in pixels.

    Returns
    -------
    image : `numpy.ndarray`
        The image, 80 by 80 pixels.
    """
    rng = np.random.default_rng(3)
    image = rng.normal(0.0, 2.0, (80, 80))
    yy, xx = np.mgrid[:80, :80]
    for x, y in positions:
        image += (
            5000.0
            / (2 * np.pi * _SIGMA_PX**2)
            * np.exp(-((xx - x) ** 2 + (yy - y) ** 2) / (2 * _SIGMA_PX**2))
        )
    return image


def test_the_width_of_planted_stars_is_measured_in_the_order_given() -> None:
    """Each width is near the planted 3 pixels, in input order."""
    positions = [(20.0, 20.0), (55.5, 30.25), (40.0, 60.0)]
    image = _image_with_stars(positions)
    sources = [
        {"xcentroid": x, "ycentroid": y, "flux": 5000.0 - index} for index, (x, y) in enumerate(positions)
    ]

    widths = measure_detection_widths(image, sources, _FWHM_PX)

    assert widths.shape == (3,)
    assert widths == pytest.approx(_FWHM_PX, abs=0.3)


def test_a_star_outside_the_image_has_no_width() -> None:
    """A detection off the image gets NaN; the others are measured."""
    image = _image_with_stars([(20.0, 20.0)])
    sources = [
        {"xcentroid": 20.0, "ycentroid": 20.0, "flux": 5000.0},
        {"xcentroid": 500.0, "ycentroid": 20.0, "flux": 10.0},
    ]

    widths = measure_detection_widths(image, sources, _FWHM_PX)

    assert np.isfinite(widths[0])
    assert np.isnan(widths[1])


def test_no_sources_give_no_widths() -> None:
    """An empty list gives an empty answer."""
    assert measure_detection_widths(np.zeros((10, 10)), [], 3.0).size == 0
