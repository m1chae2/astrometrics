"""Purpose: Unit tests for the star width that sizes the noise circles.

Description: Verifies `measure_fwhm_from_data` against synthetic Gaussian stars
with a known width.
"""

import numpy as np
import pytest
from astropy.modeling.models import Gaussian2D

from astrometricslib.pipelines.astrometry.pre_processing.fwhm import measure_fwhm_from_data


def test_the_width_matches_known_gaussian_sigma() -> None:
    """Verify measured FWHM is close to synthetic Gaussian stars' true FWHM.

    Cross-checked manually during development: for true_sigma=3.0
    (true FWHM=7.06px), this measurement approach (box=15,
    sigma-clipped background subtraction) returned ~7.15px against
    synthetic data -- well within a few percent.
    """
    rng = np.random.default_rng(0)
    data = rng.normal(100, 5, (200, 200))
    yy, xx = np.mgrid[0:200, 0:200]
    true_sigma = 3.0
    for cx, cy, amp in [(50, 50, 3000), (150, 60, 2500), (100, 150, 2800)]:
        data += Gaussian2D(amp, cx, cy, true_sigma, true_sigma)(xx, yy)

    measured = measure_fwhm_from_data(data)
    expected = 2.3548 * true_sigma
    assert measured == pytest.approx(expected, rel=0.15)


def test_the_width_returns_none_for_empty_field() -> None:
    """Verify a field with no detectable stars returns None, not raise."""
    data = np.random.default_rng(0).normal(100, 5, (100, 100))
    assert measure_fwhm_from_data(data) is None


def test_measure_fwhm_from_data_ignores_a_trail_attached_to_a_star() -> None:
    """Verify a star's own dispersed trail doesn't inflate its FWHM.

    A slitless spectrograph disperses every star's light into a trail
    running away from its own position. Reproduces the failure found
    on a real Albireo session (2026-09-22): before this test's fix,
    the trail attached to a star pushed its measured FWHM from ~4px to
    ~9px, which then mis-sized the detection kernel used to find every
    other star in the frame.
    """
    rng = np.random.default_rng(0)
    data = rng.normal(50, 2, (200, 200))
    true_sigma = 1.7
    star_x, star_y = 100, 100
    data += Gaussian2D(4000, star_x, star_y, true_sigma, true_sigma)(*np.mgrid[0:200, 0:200][::-1])
    # The trail: a faint streak running away from the star along one
    # axis only, the way a grating disperses light -- much fainter
    # than the star's own peak, but many pixels long.
    data[star_y - 1 : star_y + 2, star_x : star_x + 80] += 150

    path_data = data.astype(np.float32)
    measured = measure_fwhm_from_data(path_data)
    expected = 2.3548 * true_sigma
    assert measured == pytest.approx(expected, rel=0.25)


def test_measure_fwhm_from_data_ignores_noise_peaks_next_to_one_bright_star() -> None:
    """Verify faint noise peaks don't skew the FWHM away from the real star.

    A field with only one or two genuinely bright stars (again, the
    real Albireo session) otherwise fills out its brightest-N sample
    with ordinary noise peaks, each reporting some FWHM of its own
    that has nothing to do with the real star's sharpness.
    """
    rng = np.random.default_rng(1)
    data = rng.normal(50, 2, (200, 200))
    true_sigma = 2.0
    data += Gaussian2D(6000, 100, 100, true_sigma, true_sigma)(*np.mgrid[0:200, 0:200][::-1])
    # A dozen faint, broad, noise-level blobs -- much fainter than the
    # real star, but round, so they would not be caught by an
    # elongation check.
    for cx, cy in [(20, 20), (40, 150), (60, 30), (80, 170), (120, 40), (140, 160), (160, 60), (180, 100)]:
        data += Gaussian2D(60, cx, cy, 4.0, 4.0)(*np.mgrid[0:200, 0:200][::-1])

    measured = measure_fwhm_from_data(data.astype(np.float32))
    expected = 2.3548 * true_sigma
    assert measured == pytest.approx(expected, rel=0.25)


def test_saturated_stars_do_not_use_up_the_candidates(monkeypatch: pytest.MonkeyPatch) -> None:
    """A frame whose brightest stars all saturate still gets a width.

    Twelve saturated stars sit above six unsaturated ones. With only five
    candidates allowed, counting the saturated stars would leave none to fit.
    """
    from astrometricslib.pipelines.astrometry.pre_processing import fwhm as fwhm_module

    monkeypatch.setattr(
        fwhm_module,
        "FWHM_MEASUREMENT_CANDIDATE_COUNT",
        fwhm_module.FWHM_MEASUREMENT_CANDIDATE_COUNT.model_copy(update={"default": 5}),
    )
    rows, columns = 200, 400
    yy, xx = np.mgrid[0:rows, 0:columns]
    rng = np.random.default_rng(1)
    image = rng.normal(100.0, 3.0, (rows, columns))
    sigma = 1.5
    for index in range(12):
        column = 20 + index * 30
        image += 50000.0 * np.exp(-((xx - column) ** 2 + (yy - 50) ** 2) / (2 * sigma**2))
    for index in range(6):
        column = 30 + index * 60
        image += 3000.0 * np.exp(-((xx - column) ** 2 + (yy - 150) ** 2) / (2 * sigma**2))
    image = np.minimum(image, 16383.0)

    width = fwhm_module.measure_fwhm_from_data(image)

    assert width is not None
    assert width == pytest.approx(sigma * 2.3548, rel=0.15)
