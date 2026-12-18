"""Tests that star listings and counts are answered inside the database.

`StellarCatalog.query` (owner `query_star_summaries`) asks the database to
filter, order, count and page the stars. These tests build a small catalog of
varied stars in a temporary database and check three things: every query
shape gives the same answer as a plain Python filter of the stars' summary
columns, a count or a page reads only what it needs, and search text that
SQLite cannot case-fold still works.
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
from astrometricslib.models.stellar_source import StellarObject, has_catalog_magnitude
from astrometricslib.models.target import FrameRecord, StackConfigurationResult, Target
from astrometricslib.pipelines.shared.star_catalog_queries import is_unresolved_detection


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


def _summary_row(star: Any) -> dict[str, Any]:
    """Describe one stored summary as the plain row the reference filter reads.

    Returns
    -------
    row : `dict` [`str`, `Any`]
        The id, name, targets, data flags, magnitude and type of the star.
    """
    return {
        "id": star.id,
        "name": star.name,
        "targetIds": star.target_ids,
        "hasSpectra": star.has_spectra,
        "hasPhotometry": star.has_photometry,
        "magnitude": star.magnitude,
        "hasCatalogMagnitude": has_catalog_magnitude(star.magnitude),
        "spectralType": star.spectral_type,
    }


def _useful_order_key(row: dict[str, Any], target_id: str | None = None) -> tuple:
    """Give the sort key of the "useful" order, in plain Python.

    The target's own star first, then stars with a spectrum, then real
    catalog names (not ``FIELD_J`` position-only ids), then the brightest
    catalog magnitude, then the id.

    Returns
    -------
    key : `tuple`
        The key to sort the row by.
    """
    known_magnitude = row["hasCatalogMagnitude"]
    wanted = (target_id or "").lower()
    own_star = bool(wanted) and wanted in (str(row["name"] or "").lower(), str(row["id"]).lower())
    return (
        not own_star,
        not row["hasSpectra"],
        str(row["id"]).startswith("FIELD_J"),
        not known_magnitude,
        row["magnitude"] if known_magnitude else 0.0,
        str(row["id"]),
    )


def _reference_ids(catalog: StellarCatalog, shape: dict[str, Any], order: str | None) -> list[str]:
    """Answer a query shape in plain Python from the summary columns.

    Parameters
    ----------
    catalog : `StellarCatalog`
        The catalog.
    shape : `dict` [`str`, `Any`]
        The query shape (see `QUERY_SHAPES`).
    order : `str` or `None`
        ``"id"``, ``"useful"`` or `None` (id order).

    Returns
    -------
    ids : `list` [`str`]
        The ids the query should list, in order.
    """
    rows = [_summary_row(summary) for summary in catalog._catalog_access.list_star_summaries()]
    needle = str(shape.get("text", "")).strip().lower()
    letter = shape.get("spectral_class")
    kept = []
    for row in rows:
        if is_unresolved_detection(row["id"]):
            continue
        if "target_id" in shape and shape["target_id"] not in row["targetIds"]:
            continue
        if needle and needle not in row["id"].lower() and needle not in str(row["name"] or "").lower():
            continue
        if "has_spectra" in shape and bool(row["hasSpectra"]) is not shape["has_spectra"]:
            continue
        if "has_photometry" in shape and bool(row["hasPhotometry"]) is not shape["has_photometry"]:
            continue
        if "magnitude_max" in shape and not (
            row["hasCatalogMagnitude"] and row["magnitude"] <= shape["magnitude_max"]
        ):
            continue
        if letter and str(row["spectralType"] or "")[:1].upper() != letter:
            continue
        kept.append(row)
    if order == "useful":
        kept.sort(key=lambda row: _useful_order_key(row, shape.get("target_id")))
    else:
        kept.sort(key=lambda row: row["id"])
    return [row["id"] for row in kept]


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
    {"has_spectra": True},
    {"has_spectra": False},
    {"has_photometry": True},
    {"has_photometry": False},
    {"has_spectra": True, "has_photometry": True},
    {"magnitude_max": 8.0},
    {"magnitude_max": 0.0},
    {"magnitude_max": 4.0},
    {"text": "orion"},
    {"text": "  ALPHA  "},
    {"text": "hd 00"},
    {"text": "%"},
    {"text": "_"},
    {"text": "odd%name"},
    {"text": "star_"},
    {"text": "m 13:"},
    {"text": "no such star"},
    {"target_id": "M 1"},
    {"target_id": "M 13"},
    {"target_id": "Orion Field"},
    {"target_id": "M 13", "has_spectra": True},
    {"target_id": "Nowhere"},
    {"target_id": "M"},
    {"target_id": "m 1"},
    {"has_spectra": True, "has_photometry": False, "magnitude_max": 12.0, "text": "a"},
    {"spectral_class": "A"},
]


@pytest.mark.parametrize(
    "shape", QUERY_SHAPES, ids=lambda shape: ",".join(f"{k}={v}" for k, v in shape.items()) or "plain"
)
@pytest.mark.parametrize("order", [None, "id", "useful"])
def test_database_answer_equals_python_answer(
    catalog: StellarCatalog, shape: dict[str, Any], order: str | None
) -> None:
    """Verify every filter and order gives the same pages and totals as Python.

    For each query shape this compares the full listing, then several pages
    (first, middle, last, past the end).
    """
    expected_ids = _reference_ids(catalog, shape, order)
    for limit, offset in [(None, 0), (7, 0), (7, 14), (50, 30), (3, 1000), (1, 0), (0, 0)]:
        arguments = {**_arguments(shape), "order_by": order, "limit": limit, "offset": offset}
        actual = catalog.query(**arguments)
        end = len(expected_ids) if limit is None else offset + limit
        expected_page = expected_ids[offset:end]
        next_offset = offset + len(expected_page) if offset + len(expected_page) < len(expected_ids) else None
        assert (_ids(actual), actual.total, actual.next_offset) == (
            expected_page,
            len(expected_ids),
            next_offset,
        ), arguments


def test_catalog_has_each_case_the_filters_look_at(catalog: StellarCatalog) -> None:
    """Verify the catalog holds the varied stars the tests rely on."""
    all_rows = catalog._catalog_access.list_star_summaries()
    visible = catalog.query()
    assert len(all_rows) == 240
    assert 0 < visible.total < len(all_rows)
    assert catalog.query(has_spectra=True).total > 0
    assert catalog.query(target=Target(id="M 1")).total > 0
    assert catalog.query(text="%").total > 0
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
    stars = list(catalog.query(target=Target(id="M 1")))
    assert stars
    for star in stars:
        assert "M 1" in star.target_ids


def test_count_reads_no_rows(catalog: StellarCatalog, mocker: MockerFixture) -> None:
    """Verify a count with ``limit=0`` reads no row and no whole catalog.

    The database counts the matches; it must not list the stars, and a page
    of one star reads one row.
    """
    load_everything = mocker.spy(CatalogAccess, "list_star_summaries")
    list_projected = mocker.spy(type(catalog._catalog_access._generic), "list_projected")
    select_where = mocker.spy(type(catalog._catalog_access._generic), "select_where")
    count_where = mocker.spy(type(catalog._catalog_access._generic), "count_where")
    counted = catalog.query(limit=0, has_spectra=True)
    assert counted.total > 1
    assert len(counted) == 0
    assert select_where.call_count == 0
    assert count_where.call_count == 1
    answer = catalog.query(limit=1, has_spectra=True)
    assert answer.total == counted.total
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


def test_non_ascii_search_matches_in_python(catalog: StellarCatalog) -> None:
    """Verify a non-ASCII search, which SQLite cannot case-fold, works."""
    assert catalog.query(text="Ünknown").total == 0
    star = StellarObject(
        id="HD Ü", name="Étoile Ünique", target_ids=["M 13"], sky=SkyCoord(1.0 * u.deg, 1.0 * u.deg)
    )
    catalog._catalog_access._stars().save([star], lambda _existing, updated: updated)
    assert _ids(catalog.query(text="étoile ünique")) == ["HD Ü"]
    assert catalog.query(text="ÜNIQUE", limit=0).total == 1
