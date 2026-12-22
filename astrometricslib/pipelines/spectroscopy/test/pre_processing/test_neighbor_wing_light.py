"""Tests for a bright neighbor's light in a faint star's box.

Each test uses a "true" blur that is lopsided (the right wing is heavier than
the left) and wider farther along the streak. The true answer is known, so the
tests can check the light the bright star puts into the faint star's box
(`neighbor_wing_light`).
"""

import numpy as np

from astrometricslib.pipelines.spectroscopy.pre_processing.neighbor_wing_light import (
    EmpiricalBlur,
    _cumulative_light,
    _fraction_between,
    pixel_profile,
    sky_aware_neighbor_wing_flux,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor import (
    SKY_BAND_GAP_PX,
    SKY_BAND_WIDTH_PX,
)

ROWS = 400
CROSS_PIXELS = 220
BRIGHT_CENTRE_PX = 130.0
GAP_PX = -17.0  # the faint star is 17 px to the left of the bright one
BOX_HALF_WIDTH_PX = 8.5
BAND_EDGES = np.arange(0, ROWS + 1, 50)
FINE_STEP_PX = 0.05


def true_pixel_light(row: float, scale: float, centre_px: float) -> np.ndarray:
    """Give the fraction of a star's light in each pixel of one row.

    The blur is a Gaussian core that widens along the streak plus a wing that
    is heavier on the right than on the left, all stretched by `scale` (the
    focus change).

    Returns
    -------
    light : `numpy.ndarray`
        The fraction of the star's light in each cross-streak pixel.
    """
    fine = np.arange(-90.0, 90.0 + FINE_STEP_PX, FINE_STEP_PX)
    x = fine / scale
    core_sigma = 1.3 + 0.3 * row / ROWS
    core = np.exp(-0.5 * (x / core_sigma) ** 2)
    core /= core.sum()
    wing_width = np.where(x < 0, 9.0, 12.0)
    wing = (1.0 + (x / wing_width) ** 2) ** -1.6
    wing *= np.where(x < 0, 0.8, 1.0)
    wing /= wing.sum()
    density = 0.95 * core + 0.05 * wing
    cumulative = np.cumsum(density) / density.sum()
    cross = np.arange(CROSS_PIXELS, dtype=float)
    high = np.interp(cross + 0.5 - centre_px, fine, cumulative, left=0.0, right=1.0)
    low = np.interp(cross - 0.5 - centre_px, fine, cumulative, left=0.0, right=1.0)
    return high - low


def true_blur() -> EmpiricalBlur:
    """Give the true blur in bands, as it is stored for a camera.

    Returns
    -------
    blur : `EmpiricalBlur`
        The shape at the middle row of each band.
    """
    middle_rows = 0.5 * (BAND_EDGES[:-1] + BAND_EDGES[1:]) - 0.5
    profiles = np.array([true_pixel_light(row, 1.0, 110.0)[110 - 75 : 110 + 76] for row in middle_rows])
    return EmpiricalBlur(
        offsets_px=np.arange(-75, 76),
        profiles=profiles / profiles.sum(axis=1, keepdims=True),
        band_positions_px=middle_rows,
    )


def light_between(blur: EmpiricalBlur, dilation: float, low_px: float, high_px: float) -> float:
    """Give the share of a star's light between two offsets from it.

    Returns
    -------
    share : `float`
        The share, 100 pixels along the streak.
    """
    return _fraction_between(*_cumulative_light(blur, 100.0, dilation), 0.0, low_px, high_px)


def test_the_window_holds_all_the_light_and_a_far_stretch_almost_none() -> None:
    """The window holds all a star's light; a far stretch holds almost none."""
    blur = true_blur()
    assert abs(light_between(blur, 1.0, -75.0, 75.0) - 1.0) < 1e-6
    assert light_between(blur, 1.0, 50.0, 60.0) < 0.01


def test_stretching_the_blur_moves_light_out_of_the_core() -> None:
    """A stretched blur puts less light in the core."""
    blur = true_blur()
    assert light_between(blur, 1.4, -3.0, 3.0) < light_between(blur, 1.0, -3.0, 3.0)


def test_pixel_profile_sums_to_one() -> None:
    """A star's light spread over the pixels adds up to all of it."""
    assert abs(pixel_profile(true_blur(), 100.0, 1.0, 0.0, np.arange(-75.0, 76.0)).sum() - 1.0) < 1e-3


def test_the_neighbor_light_matches_the_true_light_left_after_the_sky() -> None:
    """The result is the true light in the box, less the strips' sky level."""
    bright = np.full(ROWS, 8000.0)
    image = np.array([bright[row] * true_pixel_light(row, 1.0, BRIGHT_CENTRE_PX) for row in range(ROWS)])
    faint_column = round(BRIGHT_CENTRE_PX + GAP_PX)
    pixels = np.arange(-8, 9)
    first_strip_pixel = 9 + SKY_BAND_GAP_PX.reference_value
    lower = image[
        :, faint_column - first_strip_pixel - SKY_BAND_WIDTH_PX.default : faint_column - first_strip_pixel
    ]
    in_box = image[:, faint_column + pixels].sum(axis=1)
    # The strip on the bright star's side holds more light, so the extractor
    # uses the other one as the sky level.
    expected = in_box - 2.0 * BOX_HALF_WIDTH_PX * np.median(lower, axis=1)
    half = np.full(ROWS, BOX_HALF_WIDTH_PX)
    bright_box = image[:, round(BRIGHT_CENTRE_PX) + pixels].sum(axis=1)

    found = sky_aware_neighbor_wing_flux(
        true_blur(), 1.0, np.arange(ROWS, dtype=float), bright_box, half, np.full(ROWS, -GAP_PX), half, 0.0
    )

    np.testing.assert_allclose(found, expected, rtol=0.05)
