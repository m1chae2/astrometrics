"""Tests for the star record parts in `get_star` and the public query.

`get_star` fills every part of the record, while a public query gives only
summaries, and only the orders ``"id"`` and ``"useful"``.
"""

from pathlib import Path

import pytest

from astrometricslib._internal.drivers.catalog_access import CatalogAccess
from astrometricslib._internal.drivers.test.library_measurement_support import (
    put_stars,
    seed_measurement_targets,
    star_with_measurements,
)
from astrometricslib.api.stars import StellarCatalog
from astrometricslib.foundation.config import AppConfiguration


def _catalog(tmp_path: Path) -> StellarCatalog:
    """Build a catalog with two stars that have light curves.

    Returns
    -------
    catalog : `StellarCatalog`
        A catalog over a temporary library.
    """
    library_path = tmp_path / "library"
    (library_path / "targets").mkdir(parents=True)
    (library_path / "frames").mkdir(parents=True)
    config = AppConfiguration()
    config.update_config({"Image Library": {"path": str(library_path)}})
    seed_measurement_targets(str(library_path / "astrometrics.db"), ["M 13"])
    access = CatalogAccess(config)
    stars = [star_with_measurements(f"HD {number}", "M 13", point_count=3) for number in (1, 2)]
    put_stars(access, stars)
    return StellarCatalog(config, access)


def test_get_fills_every_part_and_query_gives_summaries(tmp_path: Path) -> None:
    """`get` fills the light curve; `query` gives a summary of the star."""
    catalog = _catalog(tmp_path)
    star = catalog.get("HD 1")
    assert star is not None
    assert "light_curve" in star.__dict__
    assert "spectra" in star.__dict__
    assert len(star.light_curve) == 3

    page = catalog.query(text="HD 2")
    (summary,) = page.items
    assert summary.id == "HD 2"
    assert summary.has_photometry
    assert not hasattr(summary, "light_curve")


def test_class_probability_is_not_a_public_order(tmp_path: Path) -> None:
    """The public query sorts by id or usefulness only."""
    catalog = _catalog(tmp_path)
    for order in ("class_probability", "match", "nonsense"):
        with pytest.raises(Exception, match="order_by"):
            catalog.query(order_by=order)
