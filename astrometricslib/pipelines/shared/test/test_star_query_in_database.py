"""Tests that star listings and counts are answered inside the database.

`StellarCatalog.query` (owner `query_stars`) used to load every row of
the star catalog, filter
and sort it in Python, and then cut one page. These tests build a small
catalog of varied stars in a temporary database and check three things:
every query shape gives the same answer through the database as through the
old Python path, a count or a page reads only what it needs, and a query the
database cannot answer falls back to the Python path.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import astropy.units as u
import pytest
from astropy.coordinates import SkyCoord
from pytest_mock import MockerFixture

from astrometricslib._internal.drivers.catalog_access import CatalogAccess
from astrometricslib._internal.drivers.library_tables import TargetStore
from astrometricslib.api.stars import StellarCatalog
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.models.catalog_values import CatalogValues
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.target import FrameRecord, StackConfigurationResult, Target


def _seed_targets(database_path: str, target_ids: list[str]) -> None:
    """Save targets with one frame and one spectral stack of setup-1.

    Parameters
    ----------
    database_path : `str`
        The library database file.
    target_ids : `list` [`str`]
        The targets to save.
    """
    TargetStore(database_path).save([
        Target(
            id=target_id,
            common_name=target_id,
            ra="16h 41m 41s",
            dec="+36d 27m 36s",
            major_axis_arcmin=1.0,
            frames=[
                FrameRecord(
                    path=f"/frames/{target_id}/light_0.fits",
                    exposure_s=60.0,
                    timestamp=1_700_000_000.0,
                    camera="cam",
                    configurationId="setup-1",
                    filter="Luminance",
                )
            ],
            stacks=[
                StackConfigurationResult(
                    configuration_key="cam@405mm",
                    configuration_id="setup-1",
                    camera="cam",
                    filter="Star Analyzer 200",
                    stacked_image="/s/spec.fits",
                )
            ],
        )
        for target_id in target_ids
    ])


def _make_catalog(
    tmp_path: Path, make_light_curve: Callable[..., Any], make_spectrum: Callable[..., Any]
) -> StellarCatalog:
    """Build a catalog of a few hundred varied stars in a temporary library.

    The stars cover every case the filters and the orders look at: stars
    with and without a spectrum or light curve, magnitudes that are
    missing, zero, instrumental (below -2) or real, single-frame detection
    ids, position-only ids, names with SQL wildcard characters, mixed-case
    names, and several targets whose names start alike ("M 1", "M 13").

    Returns
    -------
    catalog : `StellarCatalog`
        A catalog over the temporary database.
    """
    library_path = tmp_path / "library"
    (library_path / "targets").mkdir(parents=True)
    (library_path / "frames").mkdir(parents=True)
    config = AppConfiguration()
    config.update_config({"Image Library": {"path": str(library_path)}})
    catalog = StellarCatalog(config, CatalogAccess(config))

    magnitudes = [None, 0.0, -5.0, -2.0, -1.0, 3.5, 3.5, 7.25, 11.0, 15.5]
    target_lists = [[], ["M 1"], ["M 13"], ["M 1", "M 13"], ["Orion Field"], ["M 13", "Orion Field"]]
    stars = []
    for number in range(240):
        id_text = f"HD {number:04d}"
        if number % 17 == 0:
            id_text = f"FIELD_J{number:04d}"
        elif number % 13 == 0:
            id_text = f"M 13:2026-01-0{number % 9 + 1}:100:10:Star_{number}"
        elif number % 29 == 0:
            id_text = f"Star_{number}"
        elif number % 31 == 0:
            id_text = f"M 1:night:100:10:Star_{number}x"
        name = f"Name {number}"
        if number % 11 == 0:
            name = f"Odd%Name_{number}"
        elif number % 7 == 0:
            name = f"ALPHA Orionis {number}"
        elif number % 5 == 0:
            name = ""
        if number == 50:
            # A star named like its target, in other letter case: the
            # target's own star.
            name = "m 13"
        targets = target_lists[number % len(target_lists)]
        owner = targets[0] if targets else "M 13"
        sky = SkyCoord(float(number) * u.deg, float(number % 90) * u.deg)
        magnitude = magnitudes[number % len(magnitudes)]
        star = StellarObject(
            id=id_text,
            name=name,
            target_ids=targets,
            sky=sky,
            catalog=(
                None
                if magnitude is None
                else CatalogValues(source="SIMBAD", job_id="", sky=sky, mag=magnitude, band="V")
            ),
        )
        if number % 3 == 0:
            star.spectra = [make_spectrum(target_id=owner)]
        if number % 4 == 0:
            star.light_curve = make_light_curve([f"/frames/{owner}/light_0.fits"], target_id=owner)
        stars.append(star)
    # The light curves and spectra belong to frames and stacks of the targets.
    _seed_targets(catalog._catalog_access._database_path(), ["M 1", "M 13", "Orion Field"])
    # Straight to the star store: the catalog access still drops a star with no
    # light curve or spectrum (`holds_measurements`), and astrometry now saves
    # detected stars that have neither.
    catalog._catalog_access._stars().save(stars, lambda _existing, updated: updated)
    return catalog


@pytest.fixture
def catalog(
    tmp_path: Path, make_light_curve: Callable[..., Any], make_spectrum: Callable[..., Any]
) -> StellarCatalog:
    """Provide the varied catalog.

    Returns
    -------
    catalog : `StellarCatalog`
        The catalog over a temporary database.
    """
    return _make_catalog(tmp_path, make_light_curve, make_spectrum)


def _python_answer(catalog: StellarCatalog, mocker: MockerFixture, **arguments: Any) -> Any:
    """Answer a query through the old Python path.

    The storage is told it cannot page, so the whole listing is loaded,
    filtered and sorted in Python.

    Returns
    -------
    answer : `Page` [`StellarObject`]
        The answer from the Python path.
    """
    mocker.patch.object(CatalogAccess, "query_star_summary_page", return_value=None)
    try:
        return catalog.query(**arguments)
    finally:
        mocker.stopall()


def _arguments(shape: dict[str, Any]) -> dict[str, Any]:
    """Turn a query shape into `StellarCatalog.query` arguments.

    A shape names its target by id, so the id becomes a `Target`.

    Returns
    -------
    arguments : `dict` [`str`, `Any`]
        The arguments.
    """
    arguments = dict(shape)
    if "target_id" in arguments:
        arguments["target"] = Target(id=arguments.pop("target_id"))
    return arguments


def _ids(page: Any) -> list[str]:
    """List the ids of a page of stars.

    Returns
    -------
    ids : `list` [`str`]
        The ids, in the page's order.
    """
    return [star.id for star in page]


QUERY_SHAPES: list[dict[str, Any]] = [
    {},
    {"include_unresolved": True},
    {"has_spectra": True},
    {"has_spectra": False, "include_unresolved": True},
    {"has_photometry": True},
    {"has_photometry": False},
    {"has_spectra": True, "has_photometry": True},
    {"has_catalog_magnitude": True},
    {"has_catalog_magnitude": False},
    {"magnitude_min": 3.0, "magnitude_max": 8.0},
    {"magnitude_min": -10.0, "magnitude_max": 0.0, "include_unresolved": True},
    {"magnitude_max": 4.0},
    {"text": "orion"},
    {"text": "  ALPHA  "},
    {"text": "hd 00"},
    {"text": "%"},
    {"text": "_"},
    {"text": "odd%name"},
    {"text": "star_"},
    {"text": "m 13:", "include_unresolved": True},
    {"text": "no such star"},
    {"target_id": "M 1"},
    {"target_id": "M 13"},
    {"target_id": "Orion Field"},
    {"target_id": "M 13", "has_spectra": True, "include_unresolved": True},
    {"target_id": "Nowhere"},
    {"target_id": "M"},
    {"target_id": "m 1"},
    {
        "has_spectra": True,
        "has_photometry": False,
        "magnitude_min": 0.0,
        "magnitude_max": 12.0,
        "text": "a",
    },
    {"spectral_class": "G"},
]


@pytest.mark.parametrize(
    "shape", QUERY_SHAPES, ids=lambda shape: ",".join(f"{k}={v}" for k, v in shape.items()) or "plain"
)
@pytest.mark.parametrize("order", [None, "id", "useful"])
def test_database_answer_equals_python_answer(
    catalog: StellarCatalog, mocker: MockerFixture, shape: dict[str, Any], order: str | None
) -> None:
    """Verify every filter and order gives the same pages and totals both ways.

    For each query shape this compares the full listing, then several pages
    (first, middle, last, past the end).
    """
    for limit, offset in [(None, 0), (7, 0), (7, 14), (50, 30), (3, 1000), (1, 0)]:
        arguments = {**_arguments(shape), "order_by": order, "limit": limit, "offset": offset}
        expected = _python_answer(catalog, mocker, **arguments)
        actual = catalog.query(**arguments)
        assert (_ids(actual), actual.total, actual.next_offset) == (
            _ids(expected),
            expected.total,
            expected.next_offset,
        ), arguments


def test_catalog_has_each_case_the_filters_look_at(catalog: StellarCatalog) -> None:
    """Verify the catalog holds the varied stars the tests rely on."""
    everything = catalog.query(include_unresolved=True)
    visible = catalog.query()
    assert everything.total == 240
    assert 0 < visible.total < everything.total
    assert catalog.query(has_spectra=True).total > 0
    assert catalog.query(target=Target(id="M 1")).total > 0
    assert catalog.query(text="%").total > 0
    assert catalog.query(has_catalog_magnitude=True).total > 0
    assert catalog.query(has_catalog_magnitude=False).total > 0
    assert catalog.query(magnitude_max=0.0).total > 0
    useful = _ids(catalog.query(order_by="useful"))
    assert useful != sorted(useful)


def test_useful_order_puts_the_target_own_star_first(catalog: StellarCatalog) -> None:
    """Verify the star named like the target leads its target's useful order.

    The star has no spectrum, yet it comes before every star with one. The
    name match ignores case, and a listing with no target has no own star.
    """
    useful = _ids(catalog.query(target=Target(id="M 13"), order_by="useful"))
    assert useful[0] == "HD 0050"
    assert catalog.get("HD 0050").spectra == []
    assert _ids(catalog.query(order_by="useful"))[0] != "HD 0050"


def test_target_scoping_does_not_confuse_targets_that_start_alike(catalog: StellarCatalog) -> None:
    """Verify "M 1" matches only stars in "M 1", never stars only in "M 13"."""
    for star in catalog.query(target=Target(id="M 1"), include_unresolved=True):
        assert "M 1" in star.target_ids


def test_count_reads_no_rows(catalog: StellarCatalog, mocker: MockerFixture) -> None:
    """Verify a one-star page with a total reads one row, not the catalog.

    The old path called `list_projected` and returned every row; the
    database path must not call it, and must read at most the page size.
    """
    load_everything = mocker.spy(CatalogAccess, "list_star_summaries")
    list_projected = mocker.spy(type(catalog._catalog_access._generic), "list_projected")
    select_where = mocker.spy(type(catalog._catalog_access._generic), "select_where")
    answer = catalog.query(limit=1, has_spectra=True)
    assert answer.total > 1
    assert len(answer) == 1
    assert load_everything.call_count == 0
    assert list_projected.call_count == 0
    assert len(select_where.spy_return) == 1


def test_page_reads_only_the_page(catalog: StellarCatalog, mocker: MockerFixture) -> None:
    """Verify a page of ten stars reads ten rows from the database."""
    select_where = mocker.spy(type(catalog._catalog_access._generic), "select_where")
    answer = catalog.query(limit=10, offset=20, order_by="useful")
    assert len(answer) == 10
    assert len(select_where.spy_return) == 10
    assert answer.next_offset == 30


def test_non_ascii_search_falls_back_to_python(catalog: StellarCatalog, mocker: MockerFixture) -> None:
    """Verify a non-ASCII search, which SQLite cannot case-fold, works."""
    assert catalog.query(text="Ünknown").total == 0
    assert catalog._catalog_access.query_star_summary_page(search="Ünknown") is None


def test_region_class_and_variable_filters_use_the_python_path(
    catalog: StellarCatalog, mocker: MockerFixture
) -> None:
    """Verify a region, a class and the variable flag skip the page query."""
    spy = mocker.spy(CatalogAccess, "query_star_summary_page")
    catalog.query(ra_deg=10.0, dec_deg=10.0, radius_deg=5.0)
    catalog.query(spectral_class="G")
    catalog.query(variable=True)
    assert spy.call_count == 0
