"""Tests for the star record parts in `get_star` and `query_stars` (#239, 3f).

`get_star` fills every part of the record, while a query leaves the light
curve and the spectra to load on first use. The new order
``"class_probability"`` puts the stars whose spectral class is most probable
first.
"""

from pathlib import Path
from types import SimpleNamespace

import astropy.units as u
import numpy as np
import pytest
from specutils import Spectrum

from astrometricslib._internal.drivers.catalog_access import CatalogAccess
from astrometricslib._internal.drivers.test.library_measurement_support import (
    put_stars,
    seed_measurement_targets,
)
from astrometricslib.api.stars import StellarCatalog
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.models.stellar_source import PhotometryResult, StellarObject
from astrometricslib.models.stellar_spectrum import SpectrumClassification, StellarSpectrum
from astrometricslib.pipelines.shared.star_catalog_queries import _most_probable_class_first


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
    stars = [
        StellarObject(
            id=f"HD {number}",
            target_ids=["M 13"],
            photometry=PhotometryResult(fluxes=[1.0, 2.0, 3.0], timestamps=[], time_bjd_tdb=[]),
        )
        for number in (1, 2)
    ]
    put_stars(access, stars)
    return StellarCatalog(config, access)


def test_get_fills_every_part_and_query_loads_them_late(tmp_path: Path) -> None:
    """`get` fills the light curve; `query` waits for first use."""
    catalog = _catalog(tmp_path)
    star = catalog.get("HD 1")
    assert star is not None
    assert "light_curve" in star.__dict__
    assert "spectra" in star.__dict__
    assert len(star.light_curve) == 3

    page = catalog.query(text="HD 2")
    (queried,) = page.items
    assert "light_curve" not in queried.__dict__
    assert len(queried.light_curve) == 3
    assert "light_curve" in queried.__dict__


def _star_with_probability(star_id: str, probability: float | None) -> StellarObject:
    """Build a star whose one spectrum has the given class probability.

    Returns
    -------
    star : `StellarObject`
        The star.
    """
    spectrum = Spectrum(spectral_axis=np.array([5000.0, 5100.0]) * u.AA, flux=np.array([1.0, 1.0]) * u.one)
    record = StellarSpectrum(
        data=spectrum,
        target_id="t",
        configuration_id="c",
        job_id="j",
        classification=SpectrumClassification(spectral_type="G", class_probability=probability),
    )
    return StellarObject(id=star_id, spectra=[record])


def test_class_probability_order_puts_the_most_probable_first() -> None:
    """Most probable first; stars without a probability last, by id."""
    stars = {
        "A": _star_with_probability("A", 0.4),
        "B": _star_with_probability("B", 0.9),
        "C": _star_with_probability("C", None),
        "D": StellarObject(id="D"),
    }
    storage = SimpleNamespace(
        get_stars_without_light_curves=lambda ids: [stars[star_id] for star_id in ids],
        get_by_ids=lambda _kind, ids: [stars[star_id] for star_id in ids],
    )
    rows = [{"id": name, "hasSpectra": name != "D"} for name in "ABCD"]
    ordered = _most_probable_class_first(storage, rows)
    assert [row["id"] for row in ordered] == ["B", "A", "C", "D"]


def test_class_probability_is_an_accepted_order(tmp_path: Path) -> None:
    """The public query accepts the new order."""
    catalog = _catalog(tmp_path)
    page = catalog.query(order_by="class_probability")
    assert [star.id for star in page.items] == ["HD 1", "HD 2"]
    with pytest.raises(Exception, match="order_by"):
        catalog.query(order_by="nonsense")
