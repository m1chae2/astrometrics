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
    EXTENDED_EDGE_MARGIN,
    EXTENDED_STAR_LIKE_WIDE_TRAIL_RATIO,
    find_extended_placements,
    measure_trail_width_px,
    measure_wide_trail_width_px,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_placement import SpectralPlacement
from astrometricslib.pipelines.spectroscopy.pre_processing.zero_order_placement import DispersionGeometry

SHAPE = (900, 900)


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


def _plane(trails: list[tuple[float, ...]]) -> np.ndarray:
    """Draw horizontal Gaussian trails on a quiet background.

    Parameters
    ----------
    trails : `list` [`tuple`]
        ``(x of the zero order, y of the trail, sigma in pixels)`` of each,
        with the peak height (default 50) as an optional fourth value.

    Returns
    -------
    plane : `numpy.ndarray`
        The image.
    """
    rows = np.arange(SHAPE[0])[:, None]
    plane = np.full(SHAPE, 100.0) + np.random.default_rng(1).normal(0.0, 0.5, SHAPE)
    for x_zero, y_trail, sigma, *height in trails:
        profile = (height[0] if height else 50.0) * np.exp(-0.5 * ((rows - y_trail) / sigma) ** 2)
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
    """A wide trail that is not the target gets a box of 3 trail widths."""
    stars = [(60.0, 80.0 + 90.0 * index, 2.5) for index in range(5)]
    plane = _plane([*stars, (60.0, 560.0, 9.0)])
    placements = [
        SpectralPlacement(star_id=f"S{index}", x=x, y=y, position_source="placed")
        for index, (x, y, _) in enumerate(stars)
    ]
    placements.append(SpectralPlacement(star_id="Nebula", x=60.0, y=560.0, position_source="placed"))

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


def _star_placements(stars: list[tuple[float, float, float]]) -> list[SpectralPlacement]:
    """Make the dots of the narrow trails.

    Parameters
    ----------
    stars : `list` [`tuple`]
        ``(x, y, sigma)`` of each narrow trail.

    Returns
    -------
    placements : `list` [`SpectralPlacement`]
        One dot per star, named ``S0``, ``S1``, and so on.
    """
    return [
        SpectralPlacement(star_id=f"S{index}", x=x, y=y, position_source="placed")
        for index, (x, y, _) in enumerate(stars)
    ]


STARS = [(60.0, 150.0 + 110.0 * index, 2.5) for index in range(5)]


def test_a_wide_nebula_beside_a_bright_neighbor_trail_is_found_and_boxed() -> None:
    """A wide nebula beside a bright trail is extended.

    The nebula is 25 px in sigma and a bright trail lies 60 px beside it. The
    narrow window never reaches the nebula's edge. The wide window does,
    and the bright neighbor does not make the width larger.
    """
    plane = _plane([*STARS, (60.0, 740.0, 25.0, 8.0), (60.0, 680.0, 2.5, 400.0)])
    placements = [
        *_star_placements(STARS),
        SpectralPlacement(star_id="Neighbor", x=60.0, y=680.0, position_source="placed"),
        SpectralPlacement(star_id="Nebula", x=60.0, y=740.0, position_source="target"),
    ]

    wide = measure_wide_trail_width_px(plane, (60.0, 740.0), _geometry())
    radii = find_extended_placements(plane, placements, _geometry(), {"Nebula"})

    assert wide is not None
    assert wide[0] == pytest.approx(25.0, rel=0.15)
    assert set(radii) == {"Nebula"}
    assert radii["Nebula"] == pytest.approx(EXTENDED_EDGE_MARGIN.default * 0.5 * 2.3548 * 25.0, rel=0.15)


def test_a_small_nebula_is_found() -> None:
    """A nebula 8 px in sigma (about 40 px across) is extended, with a box."""
    plane = _plane([*STARS, (60.0, 720.0, 8.0, 12.0)])
    placements = [
        *_star_placements(STARS),
        SpectralPlacement(star_id="Nebula", x=60.0, y=720.0, position_source="target"),
    ]

    radii = find_extended_placements(plane, placements, _geometry(), {"Nebula"})

    assert set(radii) == {"Nebula"}
    assert radii["Nebula"] == pytest.approx(EXTENDED_EDGE_MARGIN.default * 0.5 * 2.3548 * 8.0, rel=0.2)


def test_a_flat_topped_nebula_is_found() -> None:
    """A faint nebula, flat across 80 px, is measured near 80 px wide."""
    plane = _plane(STARS)
    plane[700:780, 100:400] += 5.0
    wide = measure_wide_trail_width_px(plane, (60.0, 740.0), _geometry())

    assert wide is not None
    assert wide[0] * 2.3548 == pytest.approx(80.0, rel=0.2)


def test_stars_with_a_bright_pair_are_not_marked_extended() -> None:
    """Five stars and a bright pair, with no nebula, give no extended dot."""
    plane = _plane([*STARS, (60.0, 640.0, 2.5, 400.0), (60.0, 700.0, 2.5, 400.0)])
    placements = [
        *_star_placements(STARS),
        SpectralPlacement(star_id="Pair1", x=60.0, y=640.0, position_source="placed"),
        SpectralPlacement(star_id="Pair2", x=60.0, y=700.0, position_source="placed"),
    ]

    assert find_extended_placements(plane, placements, _geometry()) == {}


def test_a_nebula_with_a_central_star_is_read_by_its_wide_trail() -> None:
    """A nebula with a star at its middle is extended, as the target.

    The star-sized window sees only the central star's narrow trail, so the
    width must come from the wide window. A dot that is not the target and
    has the same profile is left as a star would be, and a dot placed at the
    target's catalog position counts as the target.
    """
    plane = _plane([*STARS, (60.0, 740.0, 25.0, 8.0), (60.0, 740.0, 2.5, 20.0)])
    placements = [
        *_star_placements(STARS),
        SpectralPlacement(star_id="Nebula", x=60.0, y=740.0, position_source="placed"),
    ]

    assert measure_trail_width_px(plane, (60.0, 740.0), _geometry()) == pytest.approx(2.5, rel=0.2)
    assert set(find_extended_placements(plane, placements, _geometry(), {"Nebula"})) == {"Nebula"}
    assert find_extended_placements(plane, placements, _geometry()) == {}
    placements[-1].position_source = "target"
    assert set(find_extended_placements(plane, placements, _geometry())) == {"Nebula"}


def test_a_target_star_is_not_marked_extended() -> None:
    """The target dot of a field of stars keeps a star's box."""
    plane = _plane(STARS)
    placements = _star_placements(STARS)

    assert find_extended_placements(plane, placements, _geometry(), {"S2"}) == {}


def test_a_very_bright_target_star_with_wide_glare_is_not_marked_extended() -> None:
    """A bright target star with glare about 3 blurs wide is a star.

    Vega's saturated zero order and glare read about 3 star blurs wide in the
    wide window, above the plain limit of 2.5 but with a star-sized core. It
    must be wider than `EXTENDED_STAR_LIKE_WIDE_TRAIL_RATIO` blurs to count.
    """
    plane = _plane([*STARS, (60.0, 740.0, 13.0, 200.0), (60.0, 740.0, 2.5, 400.0)])
    placements = [
        *_star_placements(STARS),
        SpectralPlacement(star_id="Vega", x=60.0, y=740.0, position_source="placed"),
    ]
    wide = measure_wide_trail_width_px(plane, (60.0, 740.0), _geometry())

    assert wide is not None
    assert 2.5 * 2.5 < wide[0] < EXTENDED_STAR_LIKE_WIDE_TRAIL_RATIO.default * 2.5
    assert find_extended_placements(plane, placements, _geometry(), {"Vega"}) == {}


def test_a_faint_star_beside_a_bright_trail_is_not_marked_extended() -> None:
    """A faint star 20 px from a bright trail keeps a star's box.

    The bright neighbor's trail is the brightest part of the faint star's
    profile, so the profile is not the faint star's own.
    """
    plane = _plane([*STARS, (60.0, 700.0, 2.5, 400.0), (60.0, 720.0, 2.5, 6.0)])
    placements = [
        *_star_placements(STARS),
        SpectralPlacement(star_id="Bright", x=60.0, y=700.0, position_source="placed"),
        SpectralPlacement(star_id="Faint", x=60.0, y=720.0, position_source="placed"),
    ]

    assert measure_trail_width_px(plane, (60.0, 720.0), _geometry()) is None
    assert find_extended_placements(plane, placements, _geometry()) == {}
