"""Tests of the variability and star colors from the downloaded catalog."""

from pathlib import Path
from typing import NoReturn

import astropy.units as u
import pytest
from astropy.coordinates import SkyCoord

from astrometricslib._internal.drivers.test.test_catalog_store_downloaded_gaia import (
    DEC,
    RA,
    TILE,
    folder,
    number,
    write_catalog,
)
from astrometricslib.models.catalog_values import CatalogValues
from astrometricslib.models.known_variability import NO_GAIA_MATCH
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.pipelines.shared import gaia_star_colors, stored_variability

__all__ = ["folder"]


def _star(source_id: int) -> StellarObject:
    """Build a named star with a Gaia number and no variability answer.

    Parameters
    ----------
    source_id : `int`
        The Gaia DR3 source number.

    Returns
    -------
    star : `StellarObject`
        The star.
    """
    sky = SkyCoord(RA * u.deg, DEC * u.deg)
    catalog = CatalogValues(source="Gaia DR3", job_id="job", sky=sky, gaia_source_id=source_id)
    return StellarObject(id=str(source_id), name=str(source_id), sky=sky, catalog=catalog)


def test_gaias_variability_flag_answers_with_no_request(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A flagged star is variable; one the catalog lacks is asked as before."""
    write_catalog(folder, [9.0, 10.0])
    asked: list[int] = []

    def classes(positions: object) -> dict[int, str]:
        """Stand in for VizieR, noting how many stars were asked about.

        Returns
        -------
        classes : `dict`
            No listed variable.
        """
        asked.append(len(positions))  # type: ignore[arg-type]
        return {}

    monkeypatch.setattr(stored_variability, "look_up_gaia_classes", classes)
    monkeypatch.setattr(stored_variability, "get_vsx_catalog", lambda: None)
    monkeypatch.setattr(stored_variability, "look_up_vsx", lambda _positions: None)
    flagged, steady, unknown = _star(number(TILE, 0)), _star(number(TILE, 1)), _star(number(TILE, 9))
    report = stored_variability.VariabilityFillReport()

    stored_variability._fill_vsx_and_gaia([flagged, steady, unknown], report)

    assert flagged.catalog.variability.gaia_flag == "VARIABLE"
    assert steady.catalog.variability.gaia_flag == NO_GAIA_MATCH
    assert unknown.catalog.variability.gaia_flag == NO_GAIA_MATCH
    assert asked == [1]
    assert report.filled["Gaia DR3"] == 3


def test_star_colors_come_from_the_catalog(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A footprint the catalog holds whole never asks the archive."""
    # A level-6 tile is whole when its four level-7 tiles are.
    parent = TILE >> 2
    write_catalog(folder, [9.0, 12.0, 17.0], tiles=range(parent * 4, parent * 4 + 4))

    def unreachable(_tile: int) -> NoReturn:
        """Fail if the archive is asked.

        Raises
        ------
        AssertionError
            Always.
        """
        raise AssertionError("the archive was asked")

    monkeypatch.setattr(gaia_star_colors, "_ask_archive_tile", unreachable)

    stars = gaia_star_colors._downloaded_tile_colours(parent, 10.5, 15.0)

    assert stars is not None
    assert list(stars["g"]) == [12.0] * 4
    assert stars.colnames == list(gaia_star_colors.COLOUR_COLUMNS)
    assert gaia_star_colors._downloaded_tile_colours(parent + 1, 10.5, 15.0) is None
    assert gaia_star_colors._downloaded_tile_colours(parent, 10.5, 19.0) is None
