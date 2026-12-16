"""Purpose: Tests for telling an extended object from a star by trail width.

Description: A star's trail is as wide as the star's blur. An extended object
(a nebula or a cluster) has a much wider one. These tests build a synthetic
spectral image with several narrow trails and one wide trail, and check that
the width is measured, that only the wide trail is marked, and that nothing is
marked when too few other trails give the star blur.
"""

import numpy as np
import pytest

from astrometricslib.pipelines.spectroscopy.pre_processing.extended_trail import (
    EXTENDED_APERTURE_SIGMAS,
    find_extended_placements,
    measure_trail_width_px,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_placement import SpectralPlacement
from astrometricslib.pipelines.spectroscopy.pre_processing.zero_order_placement import DispersionGeometry

SHAPE = (600, 900)


def _geometry() -> DispersionGeometry:
    """Build a horizontal trail geometry: 40 px offset, 300 px long.

    Returns
    -------
    geometry : `DispersionGeometry`
        The geometry (the extractor is not used by the width measurement).
    """
    return DispersionGeometry(
        extractor=None,  # type: ignore[arg-type]
        orientation="horizontal",
        tilt_degrees=0.0,
        trail_side=1,
        dispersion_vector=np.array([1.0, 0.0]),
        zero_order_offset_px=40.0,
        expected_length_px=300.0,
        extraction_radius=6.0,
    )


def _plane(trails: list[tuple[float, float, float]]) -> np.ndarray:
    """Draw horizontal Gaussian trails on a quiet background.

    Parameters
    ----------
    trails : `list` [`tuple`]
        ``(x of the zero order, y of the trail, sigma in pixels)`` of each.

    Returns
    -------
    plane : `numpy.ndarray`
        The image.
    """
    rows = np.arange(SHAPE[0])[:, None]
    plane = np.full(SHAPE, 100.0) + np.random.default_rng(1).normal(0.0, 0.5, SHAPE)
    for x_zero, y_trail, sigma in trails:
        profile = 50.0 * np.exp(-0.5 * ((rows - y_trail) / sigma) ** 2)
        plane[:, int(x_zero) + 40 : int(x_zero) + 340] += profile
    return plane


def test_the_width_of_a_gaussian_trail_is_measured() -> None:
    """A trail of 2.5 px sigma is read as about 2.5 px."""
    plane = _plane([(100.0, 300.0, 2.5)])

    width = measure_trail_width_px(plane, (100.0, 300.0), _geometry())

    assert width == pytest.approx(2.5, rel=0.1)


def test_a_trail_with_most_of_its_length_off_the_image_has_no_width() -> None:
    """Too few profiles on the image give no width."""
    plane = _plane([(100.0, 300.0, 2.5)])

    assert measure_trail_width_px(plane, (880.0, 300.0), _geometry()) is None


def test_only_the_much_wider_trail_is_marked_extended() -> None:
    """The wide trail gets a box of `EXTENDED_APERTURE_SIGMAS` widths."""
    stars = [(60.0, 80.0 + 90.0 * index, 2.5) for index in range(5)]
    plane = _plane([*stars, (60.0, 560.0, 9.0)])
    placements = [
        SpectralPlacement(star_id=f"S{index}", x=x, y=y, position_source="placed")
        for index, (x, y, _) in enumerate(stars)
    ]
    placements.append(SpectralPlacement(star_id="Nebula", x=60.0, y=560.0, position_source="target"))

    radii = find_extended_placements(plane, placements, _geometry())

    assert set(radii) == {"Nebula"}
    assert radii["Nebula"] == pytest.approx(EXTENDED_APERTURE_SIGMAS.default * 9.0, rel=0.15)


def test_nothing_is_marked_without_enough_other_trails_to_know_the_blur() -> None:
    """With one other trail the star blur is unknown, so no dot is extended."""
    plane = _plane([(60.0, 100.0, 2.5), (60.0, 400.0, 9.0)])
    placements = [
        SpectralPlacement(star_id="S", x=60.0, y=100.0, position_source="placed"),
        SpectralPlacement(star_id="Nebula", x=60.0, y=400.0, position_source="target"),
    ]

    assert find_extended_placements(plane, placements, _geometry()) == {}
