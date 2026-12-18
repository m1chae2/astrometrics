"""Purpose: Regression tests for stellar-object catalog performance at scale.

Description: Covers a performance issue that appears when the catalog
grows to hundreds of thousands of stellar objects: catalog summaries.
Instead of loading all the heavy data (like light curves and spectra)
for every single star just to show a simple list, the code now reads
only the specific summary columns it needs directly from the database.
This is much faster.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import astropy.units as u
import pytest
from astropy.coordinates import SkyCoord

from astrometricslib._internal.drivers.test.library_measurement_support import (
    put_stars,
    seed_measurement_targets,
    star_with_measurements,
)
from astrometricslib.foundation.config import AppConfiguration


def _make_isolated_config(tmp_path: Path) -> AppConfiguration:
    """Build an AppConfiguration pointed at a fresh, empty tmp_path library.

    Returns
    -------
    AppConfiguration
        A configuration pointed at a fresh, empty library under tmp_path.
    """
    library_path = tmp_path / "library"
    (library_path / "targets").mkdir(parents=True)
    frames_path = library_path / "frames"
    frames_path.mkdir(parents=True)

    config = AppConfiguration()
    config.update_config({"Image Library": {"path": str(library_path)}})
    seed_measurement_targets(
        str(library_path / "astrometrics.db"), ["Lyra Field", "Orion Field", "M 13", "M 81", "M 1"]
    )
    return config


def _rows(catalog: Any, target_id: str | None = None) -> list[Any]:
    """List a catalog's stars as summaries through the owner.

    Returns
    -------
    rows : `list` [`StarSummary`]
        One summary per star, in id order.
    """
    from astrometricslib.pipelines.shared.star_catalog_queries import query_star_summaries

    return list(query_star_summaries(catalog._catalog_access, target_id=target_id).items)


def test_star_summaries_reports_the_expected_fields(
    tmp_path: Path, make_spectrum: Callable[..., Any]
) -> None:
    """Verify summaries carry id/name/targetIds/hasSpectra/hasPhotometry.

    Exercises `query_star_summaries` (the summaries behind
    `StellarCatalog.query`) end-to-end through a
    real CatalogAccess -- has_spectra/has_photometry are real columns
    populated by the library when a star's rows are written, not derived
    from the JSON at read time the way the code this superseded did.
    """
    from astrometricslib._internal.drivers.catalog_access import CatalogAccess
    from astrometricslib.api.stars import StellarCatalog
    from astrometricslib.models.stellar_source import StellarObject

    config = _make_isolated_config(tmp_path)
    catalog = StellarCatalog(config, CatalogAccess(config))

    vega = StellarObject(
        id="Vega",
        name="Vega",
        target_ids=["Lyra Field"],
        sky=SkyCoord(279.2347 * u.deg, 38.7837 * u.deg),
        spectra=[
            make_spectrum(
                target_id="Lyra Field", configuration_id="cam@405mm", filter_name="Star Analyzer 200"
            )
        ],
    )
    betelgeuse = star_with_measurements("Betelgeuse", "Orion Field", point_count=2)
    betelgeuse.name = "Betelgeuse"
    empty_star = StellarObject(id="EmptyStar", name="EmptyStar", target_ids=[])
    put_stars(catalog._catalog_access, [vega, betelgeuse, empty_star])

    summaries = {s.id: s for s in _rows(catalog)}

    assert summaries["Vega"].has_spectra is True
    assert summaries["Vega"].has_photometry is False
    assert summaries["Vega"].target_ids == ["Lyra Field"]
    # Consumers like the Planetarium's object picker resolve a selected
    # star's sky position from this same summary list -- omitting these
    # meant every star selected through it recentered on RA=0, Dec=0.
    assert summaries["Vega"].ra_deg == pytest.approx(279.2347)
    assert summaries["Vega"].dec_deg == pytest.approx(38.7837)

    assert summaries["Betelgeuse"].has_spectra is False
    assert summaries["Betelgeuse"].has_photometry is True

    assert summaries["EmptyStar"].has_spectra is False
    assert summaries["EmptyStar"].has_photometry is False


def test_star_summaries_filters_by_target_id(tmp_path: Path) -> None:
    """Verify target_id restricts to stars whose targetIds include it."""
    from astrometricslib._internal.drivers.catalog_access import CatalogAccess
    from astrometricslib.api.stars import StellarCatalog
    from astrometricslib.models.stellar_source import StellarObject

    config = _make_isolated_config(tmp_path)
    catalog = StellarCatalog(config, CatalogAccess(config))

    in_field = StellarObject(id="InField", name="InField", target_ids=["M 13"])
    out_of_field = StellarObject(id="OutOfField", name="OutOfField", target_ids=["M 81"])
    put_stars(catalog._catalog_access, [in_field, out_of_field])

    summaries = _rows(catalog, target_id="M 13")

    assert [s.id for s in summaries] == ["InField"]


def test_star_summaries_target_id_substring_collision_is_still_exact(tmp_path: Path) -> None:
    """A target id that is a substring of another must not false-match.

    target_id narrows the SQL query with a LIKE prefilter for
    performance, but "M 1" is a substring of "M 13" -- the LIKE
    narrowing alone would incorrectly include a star that only belongs
    to "M 13" when asked for "M 1". Correctness must come entirely from
    the exact `target_ids` membership check that runs after the SQL
    query, not from the SQL LIKE itself.
    """
    from astrometricslib._internal.drivers.catalog_access import CatalogAccess
    from astrometricslib.api.stars import StellarCatalog
    from astrometricslib.models.stellar_source import StellarObject

    config = _make_isolated_config(tmp_path)
    catalog = StellarCatalog(config, CatalogAccess(config))

    in_m1 = StellarObject(id="InM1", name="InM1", target_ids=["M 1"])
    in_m13_only = StellarObject(id="InM13Only", name="InM13Only", target_ids=["M 13"])
    in_both = StellarObject(id="InBoth", name="InBoth", target_ids=["M 1", "M 13"])
    put_stars(catalog._catalog_access, [in_m1, in_m13_only, in_both])

    summaries = _rows(catalog, target_id="M 1")

    assert {s.id for s in summaries} == {"InM1", "InBoth"}


def test_a_query_without_a_limit_returns_every_star_and_a_limit_pages(tmp_path: Path) -> None:
    """The library returns every match by default; adapters cap pages.

    The backend and the MCP servers pass their own page size, so a
    browsing view never sends the whole catalog.
    """
    from astrometricslib._internal.drivers.catalog_access import CatalogAccess
    from astrometricslib.api.stars import StellarCatalog
    from astrometricslib.models.stellar_source import StellarObject

    config = _make_isolated_config(tmp_path)
    catalog = StellarCatalog(config, CatalogAccess(config))
    put_stars(catalog._catalog_access, [StellarObject(id=f"Star{i:03d}", name=f"Star{i}") for i in range(60)])

    assert len(catalog.query()) == 60
    answer = catalog.query(limit=50)

    assert len(answer) == 50
    assert answer.total == 60
    assert answer.next_offset == 50


def test_star_summaries_explicit_limit_overrides_the_default(tmp_path: Path) -> None:
    """A caller-supplied limit wins over the built-in default."""
    from astrometricslib._internal.drivers.catalog_access import CatalogAccess
    from astrometricslib.api.stars import StellarCatalog
    from astrometricslib.models.stellar_source import StellarObject

    config = _make_isolated_config(tmp_path)
    catalog = StellarCatalog(config, CatalogAccess(config))
    put_stars(catalog._catalog_access, [StellarObject(id=f"Star{i}", name=f"Star{i}") for i in range(10)])

    assert len(catalog.query(limit=7)) == 7


def test_star_summaries_without_a_limit_return_every_row(tmp_path: Path) -> None:
    """A caller doing its own full-catalog search must see every row.

    A caller that filters by search text or category *after* reading the
    summaries would otherwise never see a real match sitting past the
    cutoff, so the search would wrongly report no match at all.
    """
    from astrometricslib._internal.drivers.catalog_access import CatalogAccess
    from astrometricslib.api.stars import StellarCatalog
    from astrometricslib.models.stellar_source import StellarObject

    config = _make_isolated_config(tmp_path)
    catalog = StellarCatalog(config, CatalogAccess(config))
    put_stars(catalog._catalog_access, [StellarObject(id=f"Star{i:03d}", name=f"Star{i}") for i in range(60)])

    assert len(_rows(catalog)) == 60


def test_star_summaries_flags_agree_with_the_stored_parts(
    tmp_path: Path, make_spectrum: Callable[..., Any]
) -> None:
    """Verify the recorded columns agree with what the star holds.

    ``hasSpectra`` and ``hasPhotometry`` are set once, when the library
    writes the star's rows, from the rows it wrote.
    """
    from astrometricslib._internal.drivers.catalog_access import CatalogAccess
    from astrometricslib.api.stars import StellarCatalog

    config = _make_isolated_config(tmp_path)
    catalog = StellarCatalog(config, CatalogAccess(config))

    vega = star_with_measurements("Vega", "Lyra Field", point_count=3)
    vega.spectra = [
        make_spectrum(target_id="Lyra Field", configuration_id="cam@405mm", filter_name="Star Analyzer 200")
    ]
    put_stars(catalog._catalog_access, [vega])

    (summary,) = _rows(catalog)

    assert summary.has_spectra is True
    assert summary.has_photometry is True
    (stored,) = catalog.query(text="Vega").items
    assert stored.has_spectra == summary.has_spectra
    assert stored.has_photometry == summary.has_photometry
    whole = catalog.get("Vega")
    assert whole._holds_part("spectra") == summary.has_spectra
    assert whole._holds_part("light_curve") == summary.has_photometry


def _star_with_rows(star_id: str, count: int) -> Any:
    """Build a star with a light curve of ``count`` rows on target M 13.

    Parameters
    ----------
    star_id : `str`
        The star's id.
    count : `int`
        The number of light-curve rows.

    Returns
    -------
    star : `StellarObject`
        The star.
    """
    import astropy.units as u
    import numpy as np
    from astropy.coordinates import SkyCoord
    from astropy.time import Time

    from astrometricslib._internal.drivers.test.library_measurement_support import frame_path
    from astrometricslib.models.light_curve import build_light_curve
    from astrometricslib.models.stellar_source import StellarObject

    frames = {
        "frame_path": [frame_path("M 13", index) for index in range(count)],
        "target_id": ["M 13"] * count,
    }
    series = build_light_curve(
        Time(2460000.5 + np.arange(count), format="jd", scale="tdb"),
        {"time_basis": "BJD_TDB"},
        frames,
        flux=np.full(count, 10.0),
        flux_err=np.full(count, 1.0),
        normalized_flux=np.ones(count),
        normalized_flux_err=np.full(count, 0.1),
        detrended_flux=np.ones(count),
        detrended_flux_err=np.full(count, 0.1),
        airmass=np.full(count, 1.2),
        saturated=np.zeros(count, dtype=bool),
    )
    return StellarObject(
        id=star_id, target_ids=["M 13"], sky=SkyCoord(10 * u.deg, 20 * u.deg), light_curve=series
    )


def test_a_star_read_loads_its_light_curve_only_when_used(tmp_path: Path) -> None:
    """A read star knows it has a light curve without reading its rows."""
    from astrometricslib._internal.drivers.catalog_access import CatalogAccess

    storage = CatalogAccess(_make_isolated_config(tmp_path))
    put_stars(storage, [_star_with_rows("Vega", 6)])

    (star,) = storage.get_by_ids("stellar_catalog", ["Vega"])

    assert star._holds_part("light_curve")
    assert "light_curve" not in star.__dict__
    assert len(star.light_curve) == 6
    storage.merge_and_record("stellar_catalog", [star], lambda _current, updated: updated)
    assert len(storage.get_by_ids("stellar_catalog", ["Vega"])[0].light_curve) == 6


def test_query_lists_star_summaries_and_get_reads_the_whole_star(tmp_path: Path) -> None:
    """`StellarCatalog.query` gives summaries; `get` gives the whole star."""
    from astrometricslib._internal.drivers.catalog_access import CatalogAccess
    from astrometricslib.api.stars import StellarCatalog

    config = _make_isolated_config(tmp_path)
    catalog = StellarCatalog(config, CatalogAccess(config))
    saved = _star_with_rows("Vega", 3)
    put_stars(catalog._catalog_access, [saved])

    (listed,) = catalog.query().items

    assert listed.id == "Vega"
    assert listed.has_photometry
    assert listed.sky.ra.deg == pytest.approx(saved.sky.ra.deg)
    assert listed.sky.dec.deg == pytest.approx(saved.sky.dec.deg)
    star = catalog.get("Vega")
    assert star._holds_part("light_curve")
    assert star.sky == saved.sky
    # The frame's exposure, filter and setup fill what the table left empty.
    assert len(star.light_curve) == 3
    assert star.light_curve["exposure"][0].value == pytest.approx(60.0)
