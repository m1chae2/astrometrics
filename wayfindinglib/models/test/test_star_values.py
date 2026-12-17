"""Purpose: Tests for the star position and magnitude readers.

Description: Checks that a catalog position wins over our measured one, that
a star with neither has no position, and that the magnitude comes from the
catalog values.
"""

from types import SimpleNamespace

import pytest

from wayfindinglib.models.planning.star_values import (
    sky_from_degrees,
    star_catalog_magnitude,
    star_position_degrees,
)


def test_the_catalog_position_wins_over_the_measured_one() -> None:
    """A catalog-named star reads the catalog position."""
    star = SimpleNamespace(
        sky=sky_from_degrees(1.0, 2.0), catalog=SimpleNamespace(sky=sky_from_degrees(3.0, 4.0))
    )

    assert star_position_degrees(star) == pytest.approx((3.0, 4.0))


def test_a_star_without_a_catalog_reads_its_measured_position() -> None:
    """With no catalog values, our own position is used."""
    star = SimpleNamespace(sky=sky_from_degrees(1.0, 2.0), catalog=None)

    assert star_position_degrees(star) == pytest.approx((1.0, 2.0))


def test_a_star_with_no_position_gives_none() -> None:
    """No catalog and no measured position means no position."""
    assert star_position_degrees(SimpleNamespace(sky=None, catalog=None)) is None


def test_the_magnitude_comes_from_the_catalog_values() -> None:
    """The magnitude is the catalog's, and `None` without a catalog."""
    assert star_catalog_magnitude(SimpleNamespace(catalog=SimpleNamespace(mag=6.2))) == pytest.approx(6.2)
    assert star_catalog_magnitude(SimpleNamespace(catalog=None)) is None
