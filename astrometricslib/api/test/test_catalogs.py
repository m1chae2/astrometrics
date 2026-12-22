"""Tests for the offline catalog status interface.

`LocalCatalogs.get_status` lists which catalogs are on the disk. These tests
use empty temporary folders, so they read no real catalog and use no network.
"""

from pathlib import Path
from unittest.mock import patch

from astrometricslib.api.catalogs import LocalCatalogs
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.models.catalog_status import LocalCatalogStatus

_COVERAGE_MODULE = "astrometricslib.pipelines.shared.catalog_status"


def test_missing_catalogs_are_reported_as_not_present(tmp_path: Path) -> None:
    """Every catalog is listed, none is present, and nothing is raised."""
    empty_coverage = {"cache_path": str(tmp_path / "none.db"), "exists": False, "source_count": 0}
    with (
        patch(f"{_COVERAGE_MODULE}.find_local_gaia_catalog", return_value=None),
        patch(f"{_COVERAGE_MODULE}.summarize_catalog_coverage", return_value=empty_coverage),
    ):
        statuses = LocalCatalogs(AppConfiguration()).get_status(folder=tmp_path)

    assert [status.key for status in statuses] == [
        "skiff",
        "iau",
        "vsx",
        "openngc",
        "openngc_addendum",
        "stellarium",
        "hipparcos",
        "bsc",
        "siril_gaia",
        "gaia_tiles",
    ]
    assert all(isinstance(status, LocalCatalogStatus) for status in statuses)
    assert not any(status.present for status in statuses)
    assert all(status.row_count is None and status.file_date is None for status in statuses)


def test_cached_gaia_stars_are_counted(tmp_path: Path) -> None:
    """A cache with stars is present and reports how many."""
    cache = tmp_path / "cache.db"
    cache.write_bytes(b"x")
    coverage = {"cache_path": str(cache), "exists": True, "source_count": 1234}
    with (
        patch(f"{_COVERAGE_MODULE}.find_local_gaia_catalog", return_value=None),
        patch(f"{_COVERAGE_MODULE}.summarize_catalog_coverage", return_value=coverage),
    ):
        statuses = LocalCatalogs(AppConfiguration()).get_status(folder=tmp_path)

    tiles = statuses[-1]
    assert (tiles.key, tiles.present, tiles.row_count) == ("gaia_tiles", True, 1234)
    assert tiles.file_date is not None
