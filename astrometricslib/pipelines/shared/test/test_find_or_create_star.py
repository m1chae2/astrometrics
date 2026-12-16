"""Purpose: Tests of `find_or_create_star`, the private same-star lookup.

Description: The star at a sky position is reused instead of duplicated, a
star with the same name is reused wherever it sits, a field detection takes
the catalog name it is given, and a star with no neighbor is made but not
saved. The cases came from the old
public `StellarCatalog.find_or_create_by_position`, which is now private.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from astrometricslib._internal.drivers.catalog_access import CatalogAccess
from astrometricslib._internal.drivers.test.library_measurement_support import (
    frame_path,
    seed_measurement_targets,
)
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.pipelines.shared.star_catalog_queries import find_or_create_star


def _storage(tmp_path: Path, stars: list[StellarObject]) -> CatalogAccess:
    """Build a real temporary catalog storage holding `stars`.

    Returns
    -------
    storage : `CatalogAccess`
        The storage.
    """
    library_path = tmp_path / "library"
    (library_path / "targets").mkdir(parents=True)
    (library_path / "frames").mkdir(parents=True)
    config = AppConfiguration()
    config.update_config({"Image Library": {"path": str(library_path)}})
    storage = CatalogAccess(config=config)
    # The one-point light curves belong to a frame of a target.
    seed_measurement_targets(storage._database_path())
    storage.merge_and_record("stellar_catalog", stars, lambda _existing, updated: updated)
    return storage


@pytest.fixture
def measured_star(make_star: Callable[..., Any]) -> Callable[..., StellarObject]:
    """Give a function that builds a star with a one-point light curve.

    Returns
    -------
    make : `~collections.abc.Callable`
        ``make(star_id, ra, dec, name=...)`` builds the star at that
        position, with a light curve of one frame of target M 13.
    """

    def make(star_id: str, ra: float, dec: float, **fields: Any) -> StellarObject:
        """Build one measured star.

        Returns
        -------
        star : `StellarObject`
            The star.
        """
        star = make_star(
            star_id, ra_deg=ra, dec_deg=dec, target_ids=["M 13"], frame_paths=[frame_path("M 13", 0)]
        )
        for field_name, value in fields.items():
            setattr(star, field_name, value)
        return star

    return make


def test_creates_a_named_star_with_its_details_without_saving_it(
    tmp_path: Path, measured_star: Callable[..., StellarObject]
) -> None:
    """A new star has its details but no measurement, so it is not saved."""
    storage = _storage(tmp_path, [measured_star("Other", 10.0, 10.0)])

    created = find_or_create_star(storage, 50.0, 20.0, name="HD 1", target_id="M 1")

    assert created.id == "HD 1"
    assert created.sky.ra.deg == pytest.approx(50.0)
    assert created.sky.dec.deg == pytest.approx(20.0)
    assert created.catalog is None
    assert created.target_ids == ["M 1"]
    assert storage.list_star_ids() == ["Other"]


def test_reuses_the_star_at_the_same_position(
    tmp_path: Path, measured_star: Callable[..., StellarObject]
) -> None:
    """A star 1 arcsecond away is reused and gains the target."""
    storage = _storage(tmp_path, [measured_star("HD 1", 50.0, 20.0)])

    found = find_or_create_star(storage, 50.0, 20.0 + 1.0 / 3600.0, target_id="M 13")

    assert found.id == "HD 1"
    assert found.target_ids == ["M 13"]
    assert storage.list_star_ids() == ["HD 1"]


def test_the_default_distance_is_the_registered_same_star_distance(
    tmp_path: Path, measured_star: Callable[..., StellarObject]
) -> None:
    """A star 4 arcseconds away is new by default, and reused at 5."""
    storage = _storage(tmp_path, [measured_star("HD 1", 50.0, 20.0)])

    separate = find_or_create_star(storage, 50.0, 20.0 + 4.0 / 3600.0)
    reused = find_or_create_star(storage, 50.0, 20.0 + 4.0 / 3600.0, tolerance_arcsec=5.0)

    assert separate.id != "HD 1"
    assert reused.id == "HD 1"


def test_finds_a_star_by_its_exact_name_wherever_it_sits(
    tmp_path: Path, measured_star: Callable[..., StellarObject]
) -> None:
    """An existing id is reused wherever it sits, and gains the target."""
    storage = _storage(tmp_path, [measured_star("HD 1", 50.0, 20.0)])

    found = find_or_create_star(storage, 120.0, -5.0, name="HD 1", target_id="M 31")

    assert found.id == "HD 1"
    assert found.target_ids == ["M 13", "M 31"]
    assert found.sky.ra.deg == pytest.approx(50.0)
    assert storage.list_star_ids() == ["HD 1"]


def test_a_field_detection_takes_the_catalog_name_and_keeps_its_light_curve(
    tmp_path: Path, measured_star: Callable[..., StellarObject]
) -> None:
    """An unnamed "Star_" detection moves to the catalog name it is given."""
    storage = _storage(tmp_path, [measured_star("Star_1", 50.0, 20.0, name="")])

    found = find_or_create_star(storage, 50.0, 20.0, name="* bet Lyr")

    assert found.id == "* bet Lyr"
    assert storage.list_star_ids() == ["* bet Lyr"]
    assert len(found.light_curve) == 1


def test_an_unnamed_new_star_gets_a_numbered_id(
    tmp_path: Path, measured_star: Callable[..., StellarObject]
) -> None:
    """A nameless star with no neighbor gets a Star_ id."""
    storage = _storage(tmp_path, [measured_star("HD 1", 10.0, 10.0)])

    created = find_or_create_star(storage, 200.0, -30.0)

    assert created.id == "Star_2"
    assert created.name == "Star_2"
