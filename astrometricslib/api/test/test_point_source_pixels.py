"""Purpose: Check that the astrometry star finder counts pixels from 1.

Description: Every public position counts pixels from 1, as FITS and DS9 do.
A star drawn at array index (row 30, column 20) must come back near x 21,
y 31.
"""

import numpy as np

from astrometricslib.pipelines.stacking.building_blocks import find_image_stars


def test_point_sources_are_in_one_based_pixels() -> None:
    """A star at 0-based column 20, row 30 is reported at x 21, y 31."""
    rng = np.random.default_rng(1)
    rows, columns = np.mgrid[0:64, 0:64]
    image = rng.normal(100.0, 2.0, (64, 64))
    image += 5000.0 * np.exp(-((columns - 20.0) ** 2 + (rows - 30.0) ** 2) / (2 * 1.7**2))

    stars = find_image_stars(image, finder="astrometry").stars

    assert stars
    assert abs(stars[0].x - 21.0) < 0.2
    assert abs(stars[0].y - 31.0) < 0.2
