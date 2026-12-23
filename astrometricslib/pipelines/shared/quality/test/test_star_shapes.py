"""Tests for the star width and roundness taken from Siril's star list."""

import pytest

from astrometricslib._internal.drivers.siril.stacking.star_lists import StarList
from astrometricslib.foundation.errors import ProcessingError
from astrometricslib.pipelines.shared.quality import star_shapes
from astrometricslib.pipelines.shared.quality.star_shapes import (
    StarShapes,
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
