"""Tests of finding the stars of a circle in the downloaded Gaia catalog.

Each test writes a small catalog in its own folder. No network is used.
"""

import sqlite3
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pytest
from astropy.coordinates import angular_separation

from astrometricslib._internal.drivers.local_catalogs import gaia_catalog
from astrometricslib._internal.drivers.sky_tiles import (
    healpix_pixels_of_points,
    pixel_source_id_range,
    tiles_for_cone,
)
from astrometricslib.drivers import find_local_gaia_stars


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the downloaded catalog at an empty folder.

    Returns
    -------
    folder : `pathlib.Path`
        The folder.
    """
    monkeypatch.setattr(gaia_catalog, "catalog_cache_directory", lambda: str(tmp_path))
    return tmp_path


def write_stars(
    folder: Path,
    stars: Sequence[tuple[float, float, float]],
    whole_tiles: Sequence[int],
) -> list[int]:
    """Write a downloaded catalog that holds some stars and some whole tiles.

    Parameters
    ----------
    folder : `pathlib.Path`
        The catalogs folder.
    stars : `~collections.abc.Sequence` [`tuple`]
        ``(ra, dec, g)`` of each star.
    whole_tiles : `~collections.abc.Sequence` [`int`]
        The level-7 tiles marked whole.

    Returns
    -------
    source_ids : `list` [`int`]
        The number given to each star, in the order of `stars`.
    """
    ra, dec, g = np.array(stars, dtype=float).reshape(-1, 3).T
    tiles = healpix_pixels_of_points(7, ra, dec)
    source_ids = np.array(
        [pixel_source_id_range(7, int(tile))[0] + counter for counter, tile in enumerate(tiles)],
        dtype=np.int64,
    )
    unknown = np.full(len(g), np.nan)
    rows = gaia_catalog.encode_stars(
        source_ids, ra, dec, g, unknown, unknown, unknown, unknown, unknown, np.zeros(len(g))
    )
    writer = gaia_catalog.GaiaCatalogWriter(gaia_catalog.gaia_catalog_path(folder), "a test")
    writer.plan([("test", 1)])
    writer.store_file("test", rows, list(whole_tiles), 1)
    writer.close()
    return source_ids.tolist()


def around(ra: float, dec: float, radius: float) -> list[int]:
    """List the tiles of a circle and a margin around it.

    Returns
    -------
    tiles : `list` [`int`]
        Level-7 tiles.
    """
    return tiles_for_cone(ra, dec, radius + 0.5, 7)


def test_stars_come_brightest_first_as_plain_numbers(folder: Path) -> None:
    """A star outside the circle is left out, also from a tile that is read."""
    ids = write_stars(
        folder,
        [(150.0, 20.0, 14.0), (150.1, 20.1, 9.5), (150.0, 20.6, 8.0), (150.2, 19.9, 12.0)],
        around(150.0, 20.0, 0.5),
    )

    stars = find_local_gaia_stars(150.0, 20.0, 0.5, 18.0)

    assert [star[0] for star in stars] == [ids[1], ids[3], ids[0]]
    assert stars[0][1:] == pytest.approx((150.1, 20.1, 9.5))
    assert [type(value) for value in stars[0]] == [int, float, float, float]


def test_a_star_at_the_magnitude_limit_is_kept(folder: Path) -> None:
    """The limit is the faintest magnitude wanted."""
    ids = write_stars(
        folder, [(10.0, 5.0, 16.001), (10.0, 5.0, 16.0), (10.0, 5.0, 15.999)], around(10.0, 5.0, 0.2)
    )

    assert [star[0] for star in find_local_gaia_stars(10.0, 5.0, 0.2, 16.0)] == [ids[2], ids[1]]


def test_a_limit_past_the_catalog_gives_every_star_it_holds(folder: Path) -> None:
    """A star rounded up to 18.000 is there at 18 and beyond."""
    write_stars(folder, [(10.0, 5.0, 17.9999)], around(10.0, 5.0, 0.2))

    for limit in (18.0, 21.0):
        assert len(find_local_gaia_stars(10.0, 5.0, 0.2, limit)) == 1


@pytest.mark.parametrize("maximum_stars", [0, 1, 25, 10_000, None])
def test_the_brightest_are_kept_across_many_tiles(folder: Path, maximum_stars: int | None) -> None:
    """Cutting group by group gives what cutting all at once would."""
    random_generator = np.random.default_rng(seed=7)
    ra = random_generator.uniform(77.0, 83.0, 600)
    dec = random_generator.uniform(-13.0, -7.0, 600)
    # Few different magnitudes, so that many stars tie at the cut.
    g = random_generator.integers(80, 120, 600) / 10.0
    ids = write_stars(folder, list(zip(ra, dec, g, strict=True)), around(80.0, -10.0, 2.0))
    assert len(tiles_for_cone(80.0, -10.0, 2.0, 7)) > 3 * gaia_catalog._TILES_PER_CUT

    stars = find_local_gaia_stars(80.0, -10.0, 2.0, 11.0, maximum_stars)

    separation = angular_separation(*np.radians([80.0, -10.0]), np.radians(ra), np.radians(dec))
    wanted = sorted(
        (magnitude, source_id)
        for magnitude, source_id, distance in zip(g, ids, np.degrees(separation), strict=True)
        if distance <= 2.0 and magnitude <= 11.0
    )
    assert [star[0] for star in stars] == [source_id for _, source_id in wanted][:maximum_stars]


def test_a_circle_across_the_zero_meridian(folder: Path) -> None:
    """Stars on both sides of RA 0 are found, and RA stays below 360."""
    ids = write_stars(folder, [(359.8, 10.0, 9.0), (0.2, 10.0, 10.0)], around(0.0, 10.0, 0.8))

    for center_ra in (0.0, 359.9, 360.0):
        stars = find_local_gaia_stars(center_ra, 10.0, 0.5, 18.0)

        assert [star[0] for star in stars] == ids
        assert [star[1] for star in stars] == pytest.approx([359.8, 0.2])


def test_a_circle_on_and_next_to_the_pole(folder: Path) -> None:
    """A circle over the pole takes in every right ascension."""
    ids = write_stars(
        folder, [(ra, 89.5, 9.0 + ra / 100.0) for ra in (0.0, 90.0, 180.0, 270.0)], around(0.0, 90.0, 1.0)
    )

    assert [star[0] for star in find_local_gaia_stars(0.0, 90.0, 1.0, 18.0)] == ids
    # Centered a little off the pole, the star across it is 0.6 degrees away.
    assert ids[2] in [star[0] for star in find_local_gaia_stars(0.0, 89.9, 0.7, 18.0)]


def test_no_catalog_or_a_damaged_one_gives_none(folder: Path) -> None:
    """The caller then asks what it asked before."""
    assert find_local_gaia_stars(10.0, 5.0, 0.2, 18.0) is None

    path = gaia_catalog.gaia_catalog_path(folder)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"not a database")

    assert find_local_gaia_stars(10.0, 5.0, 0.2, 18.0) is None


def test_stars_that_cannot_be_read_give_none_not_an_empty_field(folder: Path) -> None:
    """A read that fails after the tiles were found whole is no answer."""
    write_stars(folder, [(10.0, 5.0, 9.0)], around(10.0, 5.0, 0.2))
    connection = sqlite3.connect(gaia_catalog.gaia_catalog_path(folder))
    connection.execute("DROP TABLE stars")
    connection.commit()
    connection.close()

    assert find_local_gaia_stars(10.0, 5.0, 0.2, 18.0) is None


def test_one_tile_not_whole_gives_none(folder: Path) -> None:
    """A field with a part missing is not covered."""
    tiles = tiles_for_cone(10.0, 5.0, 1.0, 7)
    write_stars(folder, [(10.0, 5.0, 9.0)], tiles[:-1])

    assert find_local_gaia_stars(10.0, 5.0, 1.0, 18.0) is None


def test_a_covered_circle_with_no_star_gives_an_empty_list(folder: Path) -> None:
    """Empty is an answer: there is nothing that bright."""
    write_stars(folder, [(10.0, 5.0, 15.0)], around(10.0, 5.0, 0.2))

    assert find_local_gaia_stars(10.0, 5.0, 0.2, 12.0) == []
