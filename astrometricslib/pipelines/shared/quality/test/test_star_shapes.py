"""Tests for the star width and roundness taken from Siril's star list."""

import math

import numpy as np
import pytest

from astrometricslib._internal.drivers.siril.stacking.star_lists import StarList
from astrometricslib.foundation.errors import ProcessingError
from astrometricslib.pipelines.shared.quality import star_shapes
from astrometricslib.pipelines.shared.quality.star_shapes import (
    RegionWidth,
    StarShapes,
    measure_field_region_widths,
    measure_star_shapes,
    summarize_star_list,
)
from astrometricslib.pipelines.shared.quality.test.star_shape_support import listed_star, star_shapes_of


def test_the_middle_star_gives_the_width_not_the_average() -> None:
    """A few big blobs of a nebula do not widen the frame's stars."""
    shapes = star_shapes_of([*(listed_star(3.0) for _ in range(20)), *(listed_star(60.0) for _ in range(8))])
    assert shapes.width_px == pytest.approx(3.0)
    assert shapes.star_count == 28


def test_only_the_brightest_unsaturated_stars_count() -> None:
    """Saturated stars and the faint ones past the 400th are left out."""
    bright = [listed_star(3.0, peak=500.0) for _ in range(400)]
    faint = [listed_star(9.0, peak=10.0) for _ in range(500)]
    saturated = [listed_star(12.0, peak=9000.0, is_saturated=True) for _ in range(50)]
    shapes = star_shapes_of([*faint, *saturated, *bright])
    assert shapes.width_px == pytest.approx(3.0)
    assert (shapes.star_count, shapes.listed_star_count) == (400, 950)
    assert shapes.describe() == "400 stars of the 950 Siril listed"


def test_exactly_round_stars_do_not_hide_a_trail() -> None:
    """Two equal widths mean Siril gave up, so they say nothing of shape."""
    shapes = star_shapes_of([
        *(listed_star(4.0, 1.0) for _ in range(30)),
        *(listed_star(4.0, 1.9) for _ in range(10)),
    ])
    assert shapes.elongation == pytest.approx(1.9)
    assert (shapes.star_count, shapes.stretched_star_count) == (40, 10)


def test_a_frame_of_only_exactly_round_stars_has_a_width_and_no_shape() -> None:
    """The shape is unknown, not perfect."""
    shapes = star_shapes_of([listed_star(4.0, 1.0) for _ in range(30)])
    assert shapes.width_px == pytest.approx(4.0)
    assert shapes.elongation is None
    assert "exactly round" in shapes.reason


def test_too_few_stars_give_no_width() -> None:
    """Four stars, or only saturated ones, are not enough."""
    assert star_shapes_of([listed_star() for _ in range(4)]).width_px is None
    saturated = star_shapes_of([listed_star(is_saturated=True) for _ in range(30)])
    assert saturated.width_px is None
    assert "0 of them not saturated" in saturated.reason


def test_the_direction_follows_the_stretched_stars() -> None:
    """Barely stretched stars at random angles do not hide stretched ones."""
    generator = np.random.default_rng(3)
    noise = [listed_star(3.0, 1.01, angle_deg=float(angle)) for angle in generator.uniform(0.0, 180.0, 100)]
    shapes = star_shapes_of([*noise, *(listed_star(3.0, 1.4, angle_deg=40.0) for _ in range(10))])
    assert shapes.angle_deg == pytest.approx(40.0, abs=3.0)
    assert shapes.angle_coherence is not None and 0.5 < shapes.angle_coherence <= 1.0


def test_an_angle_near_the_wrap_is_one_direction() -> None:
    """1 and 179 degrees average to 0, not to 90."""
    shapes = star_shapes_of([
        listed_star(3.0, 1.4, angle_deg=1.0 if index % 2 else 179.0) for index in range(20)
    ])
    assert shapes.angle_deg is not None
    assert min(shapes.angle_deg, 180.0 - shapes.angle_deg) == pytest.approx(0.0, abs=0.5)


def test_the_corner_widths_find_a_wider_corner() -> None:
    """Stars that are wider in one corner read wider there only."""
    stars = [
        listed_star(4.5 if x > 500 and y > 500 else 3.0, x_px=float(x), y_px=float(y))
        for x in range(15, 700, 35)
        for y in range(15, 700, 35)
    ]
    regions = {region.region: region for region in measure_field_region_widths(star_shapes_of(stars))}
    assert regions["xhigh_yhigh"].width_px == pytest.approx(4.5)
    for name in ("center", "xlow_ylow", "xhigh_ylow", "xlow_yhigh"):
        assert regions[name].width_px == pytest.approx(3.0)


def test_a_region_error_is_near_the_standard_error_of_the_median() -> None:
    """The error of a median of n values is about 1.25 spread / sqrt(n)."""
    generator = np.random.default_rng(20261024)
    stars = [listed_star(float(3.0 + generator.normal(0.0, 0.15))) for _ in range(40)]
    center = measure_field_region_widths(star_shapes_of(stars))[0]
    assert center.region == "center"
    assert center.width_px_uncertainty == pytest.approx(1.2533 * 0.15 / math.sqrt(40), rel=1.0)


def test_a_region_with_too_few_stars_is_counted_but_not_measured() -> None:
    """Four stars in a corner give the count only."""
    stars = [listed_star(x_px=10.0 + index, y_px=10.0) for index in range(4)]
    stars += [listed_star(x_px=350.0, y_px=100.0) for _ in range(6)]
    regions = {region.region: region for region in measure_field_region_widths(star_shapes_of(stars))}
    assert regions["xlow_ylow"] == RegionWidth("xlow_ylow", 4)
    # The six at the middle of an edge lie between the regions.
    assert sum(region.star_count for region in regions.values()) == 4


def test_an_image_siril_cannot_open_has_a_reason() -> None:
    """It is a fact about the image, so it is not tried again."""
    shapes = summarize_star_list(None)
    assert shapes.width_px is None
    assert not shapes.siril_failed


def test_a_failed_siril_is_told_apart_from_a_frame_with_no_stars(monkeypatch: pytest.MonkeyPatch) -> None:
    """The images measured before the failure keep their values."""

    def lists(paths: list[str], executable: str | None, *, wait_for_slot: bool) -> object:
        """Give one list, then fail.

        Yields
        ------
        stars : `StarList`
            The first image's stars.

        Raises
        ------
        ProcessingError
            After the first image.
        """
        yield StarList(tuple(listed_star() for _ in range(9)), (700, 700))
        raise ProcessingError("Siril stopped")

    monkeypatch.setattr(star_shapes, "measure_star_lists", lists)
    shapes: dict[str, StarShapes] = measure_star_shapes(["a.fits", "b.fits", "a.fits"])
    assert list(shapes) == ["a.fits", "b.fits"]
    assert shapes["a.fits"].width_px == pytest.approx(3.0)
    assert shapes["b.fits"].siril_failed
    assert "Siril stopped" in shapes["b.fits"].reason
