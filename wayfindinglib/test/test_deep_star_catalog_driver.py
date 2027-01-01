"""Tests for the driver that reads the downloaded Gaia deep-star catalog.

The Planetarium's faint-star layer reads from a copy of Gaia DR3 saved on
this computer. These tests check what the driver hands the map, that it
copes with the catalog not being downloaded yet, (end to end, through
the real local store and database) that a downloaded star comes back, and
that a small circle is read from the full Gaia catalog when that answers.
"""

from pathlib import Path

import numpy as np
import pytest

from astrometricslib._internal.drivers.local_catalogs import gaia_catalog
from astrometricslib._internal.drivers.sky_tiles import (
    healpix_pixels_of_points,
    pixel_source_id_range,
    tiles_for_cone,
)
from wayfindinglib.drivers.catalog import deep_star_catalog_driver, deep_star_store
from wayfindinglib.drivers.catalog.deep_star_catalog_driver import DeepStarCatalogDriver, LocalDeepStarStore
from wayfindinglib.observation.planning.catalog_operations import build_catalog_driver_registry


class _RecordingSource:
    """A stand-in star source that remembers how it was asked."""

    def __init__(self, stars: list[tuple[int, float, float, float]] | None) -> None:
        self._stars = stars
        self.calls: list[tuple] = []

    def find_deep_stars(
        self, ra: float, dec: float, radius: float, magnitude_limit: float, maximum_stars: int | None = None
    ) -> list[tuple[int, float, float, float]] | None:
        """Record the request and return the canned stars.

        Returns
        -------
        stars : `list` [`tuple`] or `None`
            The canned stars, or `None` to mean "not downloaded".
        """
        self.calls.append((ra, dec, radius, magnitude_limit, maximum_stars))
        return self._stars


class _LibraryConfig:
    """A stand-in for `AppConfiguration` that points at a temporary folder."""

    def __init__(self, library_path: Path) -> None:
        self._library_path = library_path

    def get_library_path(self) -> Path:
        """Return the sandboxed library root.

        Returns
        -------
        path : `pathlib.Path`
            The temporary directory standing in for the library.
        """
        return self._library_path


def test_driver_without_a_source_returns_no_stars() -> None:
    """Constructed with nothing to read from, it is silent, not broken."""
    assert DeepStarCatalogDriver().query_region(250.0, 36.0, 2.0, 16.0) == []


def test_catalog_not_downloaded_gives_no_stars_not_an_error() -> None:
    """A source that says no catalog is installed (None) gives no stars."""
    driver = DeepStarCatalogDriver(star_source=_RecordingSource(None))

    assert driver.query_region(250.0, 36.0, 2.0, 16.0) == []


def test_driver_turns_catalog_rows_into_stars_named_like_the_library_names_them() -> None:
    """IDs match the library's, so a star in both is only drawn once."""
    source = _RecordingSource([(1067177056683315584, 250.1, 36.2, 9.5), (42, 250.2, 36.3, 15.25)])

    stars = DeepStarCatalogDriver(star_source=source).query_region(250.0, 36.0, 2.0, 16.0)

    # The first ID is a real one from the star library, which names Gaia
    # stars exactly "Gaia DR3 <source_id>".
    assert [star.id for star in stars] == ["Gaia DR3 1067177056683315584", "Gaia DR3 42"]
    assert stars[0].name == "Gaia DR3 1067177056683315584"
    assert stars[0].ra == pytest.approx(250.1)
    assert stars[0].dec == pytest.approx(36.2)
    assert stars[0].is_global is True
    assert stars[0].catalog_source == "deep_stars"
    assert stars[1].magnitude == pytest.approx(15.25)


def test_driver_passes_the_limit_and_a_cap_to_the_source() -> None:
    """The magnitude limit and the star cap reach the database lookup."""
    source = _RecordingSource([])

    DeepStarCatalogDriver(star_source=source).query_region(250.0, 36.0, 2.0, 13.0)

    ra, dec, radius, limit, cap = source.calls[0]
    assert (ra, dec, radius, limit) == (250.0, 36.0, 2.0, 13.0)
    assert cap == deep_star_catalog_driver._MAXIMUM_STARS_PER_QUERY + 1


def _numbered_stars(count: int) -> list[tuple[int, float, float, float]]:
    """Make ``count`` stars, brightest first.

    Returns
    -------
    stars : `list` [`tuple`]
        ``(source_id, ra, dec, magnitude)`` rows.
    """
    return [(index, 250.0, 36.0, 10.0 + index * 0.001) for index in range(count)]


def test_a_full_answer_is_cut_to_the_cap_and_flagged_truncated() -> None:
    """When the store has more than the cap, the extra star proves a cut."""
    cap = deep_star_catalog_driver._MAXIMUM_STARS_PER_QUERY
    source = _RecordingSource(_numbered_stars(cap + 1))

    stars, truncated = DeepStarCatalogDriver(star_source=source).query_region_with_status(
        250.0, 36.0, 2.0, 16.0
    )

    assert truncated is True
    assert len(stars) == cap
    assert stars[-1].id == f"Gaia DR3 {cap - 1}"


def test_an_answer_of_exactly_the_cap_is_not_truncated() -> None:
    """Nothing was left out when the store returns just the cap."""
    cap = deep_star_catalog_driver._MAXIMUM_STARS_PER_QUERY
    source = _RecordingSource(_numbered_stars(cap))

    stars, truncated = DeepStarCatalogDriver(star_source=source).query_region_with_status(
        250.0, 36.0, 2.0, 16.0
    )

    assert truncated is False
    assert len(stars) == cap


def test_a_missing_catalog_is_not_truncated() -> None:
    """No catalog means an empty, complete answer."""
    assert DeepStarCatalogDriver().query_region_with_status(250.0, 36.0, 2.0, 16.0) == ([], False)


def test_no_limit_means_no_star_is_excluded_by_magnitude() -> None:
    """A caller that gives no limit still gets a valid, generous one."""
    source = _RecordingSource([])

    DeepStarCatalogDriver(star_source=source).query_region(250.0, 36.0, 2.0)

    assert source.calls[0][3] >= 30.0


def test_registry_holds_only_drivers_that_read_from_this_computer() -> None:
    """No live SIMBAD or Gaia driver is registered any more."""
    registry = build_catalog_driver_registry()

    assert set(registry) == {"hipparcos", "deep_stars"}
    assert registry["deep_stars"].driver_name == "deep_stars"


def test_downloaded_stars_come_back_through_the_local_store(tmp_path: Path) -> None:
    """End to end: save stars, then read them through the driver's own store.

    The deep-star catalog is provisioned and queried entirely within
    wayfindinglib now (see `LocalDeepStarStore`) -- the download script
    is what writes it in real use; this test seeds it the same way.
    """
    from wayfindinglib.drivers.catalog import deep_star_store
    from wayfindinglib.drivers.catalog.deep_star_catalog_driver import LocalDeepStarStore

    config = _LibraryConfig(tmp_path)
    star_source = LocalDeepStarStore(config)
    driver = DeepStarCatalogDriver(star_source=star_source)

    # Nothing downloaded yet.
    assert driver.query_region(250.0, 36.0, 2.0, 16.0) == []
    assert deep_star_store.read_catalog_status(config)["installed"] is False

    deep_star_store.record_downloaded_pixel(
        config,
        0,
        np.array([111, 222, 333], dtype=np.int64),
        np.array([250.0, 250.5, 100.0]),
        np.array([36.0, 36.2, -20.0]),
        np.array([9.0, 14.0, 12.0]),
    )

    stars = driver.query_region(250.2, 36.1, 1.0, 15.0)

    assert [star.id for star in stars] == ["Gaia DR3 111", "Gaia DR3 222"]
    assert deep_star_store.read_catalog_status(config)["installed"] is True
    assert star_source.find_deep_stars(100.0, -20.0, 0.5, 16.0) == [(333, 100.0, -20.0, 12.0)]


def _deep_store_with_one_star(library_path: Path) -> LocalDeepStarStore:
    """Save one star, number 111, in a deep-star catalog.

    Returns
    -------
    store : `LocalDeepStarStore`
        The store that reads it.
    """
    config = _LibraryConfig(library_path)
    deep_star_store.record_downloaded_pixel(
        config, 0, np.array([111], dtype=np.int64), np.array([250.0]), np.array([36.0]), np.array([9.0])
    )
    return LocalDeepStarStore(config)


class _RecordingFullCatalog:
    """A stand-in for `find_local_gaia_stars` that remembers each call."""

    def __init__(self, stars: list[tuple[int, float, float, float]] | None) -> None:
        self._stars = stars
        self.calls: list[tuple] = []

    def __call__(self, *arguments: object) -> list[tuple[int, float, float, float]] | None:
        """Record the request and return the canned stars.

        Returns
        -------
        stars : `list` [`tuple`] or `None`
            The canned stars, or `None` to mean "cannot answer".
        """
        self.calls.append(arguments)
        return self._stars


@pytest.mark.parametrize("answer", [[(222, 250.0, 36.0, 10.0)], []])
def test_a_circle_of_two_degrees_is_read_from_the_full_catalog_when_it_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: list[tuple[int, float, float, float]]
) -> None:
    """Its answer is used as it is, an empty one too."""
    full_catalog = _RecordingFullCatalog(answer)
    monkeypatch.setattr(deep_star_catalog_driver, "find_local_gaia_stars", full_catalog)
    store = _deep_store_with_one_star(tmp_path)

    assert store.find_deep_stars(250.0, 36.0, 2.0, 16.0, maximum_stars=7) == answer
    assert full_catalog.calls == [(250.0, 36.0, 2.0, 16.0, 7)]


def test_a_wider_circle_is_read_from_the_deep_catalog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Past 2 degrees the full catalog is not asked."""
    full_catalog = _RecordingFullCatalog([(222, 250.0, 36.0, 10.0)])
    monkeypatch.setattr(deep_star_catalog_driver, "find_local_gaia_stars", full_catalog)
    store = _deep_store_with_one_star(tmp_path)

    assert [star[0] for star in store.find_deep_stars(250.0, 36.0, 2.01, 16.0)] == [111]
    assert full_catalog.calls == []


def test_the_deep_catalog_answers_when_the_full_one_cannot(tmp_path: Path) -> None:
    """With no full catalog on the computer, everything is as before."""
    store = _deep_store_with_one_star(tmp_path)

    assert [star[0] for star in store.find_deep_stars(250.0, 36.0, 1.0, 16.0)] == [111]


def test_zooming_in_reads_the_full_catalog_on_the_computer(tmp_path: Path) -> None:
    """End to end: the zoomed circle finds a star the deep catalog lacks."""
    tile = int(healpix_pixels_of_points(7, 250.0, 36.0))
    number = pixel_source_id_range(7, tile)[0]
    unknown = np.full(1, np.nan)
    writer = gaia_catalog.GaiaCatalogWriter(gaia_catalog.gaia_catalog_path(), "a test")
    writer.plan([("test", 1)])
    rows = gaia_catalog.encode_stars(
        np.array([number], dtype=np.int64),
        np.array([250.0]),
        np.array([36.0]),
        np.array([12.0]),
        unknown,
        unknown,
        unknown,
        unknown,
        unknown,
        np.zeros(1),
    )
    writer.store_file("test", rows, tiles_for_cone(250.0, 36.0, 1.5, 7), 1)
    writer.close()
    driver = DeepStarCatalogDriver(star_source=_deep_store_with_one_star(tmp_path))

    assert [star.id for star in driver.query_region(250.0, 36.0, 1.0, 16.0)] == [f"Gaia DR3 {number}"]
    assert [star.id for star in driver.query_region(250.0, 36.0, 3.0, 16.0)] == ["Gaia DR3 111"]
