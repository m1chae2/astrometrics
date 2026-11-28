"""Purpose: Tests for the second look at bright sources wider than the kernel.

Description: The zero order of a bright star in a spectral stack is wider than
the frame's star-finder kernel, and the finder reads its flat top as lopsided
and drops it (the Aldebaran stack of 2026-11-28, AST-25). `SourceDetector`
looks again at a wider kernel for the brightest sources. These tests use a
made-up frame: five round stars and one wide, flat-topped source.
"""

import numpy as np

from astrometricslib.pipelines.astrometry.pre_processing.source_detection import SourceDetector
from astrometricslib.pipelines.astrometry.processing.star_detection import find_unique_stars

_SIZE = 400
_STAR_CENTERS = [(60, 60), (300, 80), (80, 320), (330, 330), (120, 200)]
_WIDE_CENTER = (200, 200)


def _gaussian(center_x: float, center_y: float, sigma: float, amplitude: float) -> np.ndarray:
    """Draw a round Gaussian blob on the test frame.

    Parameters
    ----------
    center_x, center_y : `float`
        The blob's center in pixels.
    sigma : `float`
        Its width (standard deviation) in pixels.
    amplitude : `float`
        Its peak.

    Returns
    -------
    blob : `numpy.ndarray`
        An image of the blob.
    """
    y_grid, x_grid = np.mgrid[0:_SIZE, 0:_SIZE]
    return amplitude * np.exp(-((x_grid - center_x) ** 2 + (y_grid - center_y) ** 2) / (2 * sigma**2))


def _frame(wide_peak: float = 0.9) -> np.ndarray:
    """Build a frame of five stars and one wide flat-topped source.

    Parameters
    ----------
    wide_peak : `float`, optional
        The wide source's flat top, as a pixel value. The stars peak at 0.3.

    Returns
    -------
    frame : `numpy.ndarray`
        The frame, with a little noise.
    """
    frame = np.random.default_rng(1).normal(0.01, 0.002, (_SIZE, _SIZE))
    for center_x, center_y in _STAR_CENTERS:
        frame += _gaussian(center_x, center_y, 1.7, 0.3)
    frame += np.clip(_gaussian(*_WIDE_CENTER, 3.0, 3.0), 0.0, wide_peak)
    return frame


def _near_wide_center(sources: list[dict]) -> list[dict]:
    """Pick the sources within 10 pixels of the wide source.

    Returns
    -------
    near : `list` [`dict`]
        The matching sources.
    """
    return [
        source
        for source in sources
        if abs(source["x_centroid"] - _WIDE_CENTER[0]) < 10
        and abs(source["y_centroid"] - _WIDE_CENTER[1]) < 10
    ]


def test_the_frames_own_kernel_misses_a_wide_bright_source() -> None:
    """Verify the plain pass finds the stars, not the wide source."""
    sources = SourceDetector(fwhm=4.0).detect(_frame())

    assert len(sources) == len(_STAR_CENTERS)
    assert _near_wide_center(sources) == []


def test_the_second_look_finds_the_wide_bright_source() -> None:
    """Verify the wider kernel finds it, and only it."""
    detector = SourceDetector(fwhm=4.0)
    frame = _frame()
    found = detector.detect(frame)

    extra = detector.detect_bright_wide_sources(frame, found)

    assert len(extra) == 1
    assert len(_near_wide_center(extra)) == 1
    assert extra[0]["radius_px"] is not None


def test_a_wide_source_far_below_the_brightest_pixel_is_left_out() -> None:
    """Verify only a source near the frame's brightest pixel is rescued."""
    detector = SourceDetector(fwhm=4.0)
    frame = _frame(wide_peak=0.05)
    found = detector.detect(frame)

    assert detector.detect_bright_wide_sources(frame, found) == []


def test_nothing_is_added_before_a_detection_has_run() -> None:
    """Verify the second look needs the first one's background."""
    assert SourceDetector(fwhm=4.0).detect_bright_wide_sources(_frame(), []) == []


def test_find_unique_stars_includes_the_wide_source() -> None:
    """Verify the run's star list holds the wide source, brightest first."""
    detector = SourceDetector(fwhm=4.0)

    _, unique_sources = find_unique_stars(detector, _frame(), size_kernel_from_image=False)

    assert len(unique_sources) == len(_STAR_CENTERS) + 1
    assert len(_near_wide_center(unique_sources)) == 1
    fluxes = [source["flux"] for source in unique_sources]
    assert fluxes == sorted(fluxes, reverse=True)
