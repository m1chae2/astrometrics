"""Purpose: Unit tests for how StellarService answers the app's star requests.

Description: The rules for which stars are shown, how they are sorted, and
how the sky map is filled live in the libraries and are tested there
(`astrometricslib/api/test/test_star_query_display.py` and
`wayfindinglib/test/test_sky_sources.py`). These tests check what the
backend adds: the app's request arguments become the right library
arguments, the replies keep the keys the app reads, the slow whole-catalog
answers are cached until the catalog changes, and period searches are
limited to two at a time.
"""

import threading
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import astropy.units as u
import numpy as np
import pytest
from astropy.coordinates import SkyCoord
from astropy.time import Time
from pytest_mock import MockerFixture

from astrometricslib import StellarObject, Target
from astrometricslib.arguments import Page
from astrometricslib.exceptions import InvalidArgumentError
from astrometricslib.models.catalog_values import CatalogValues
from astrometricslib.models.stellar_spectrum import SpectrumClassification, build_stellar_spectrum
from backend.services.data import stellar_service as stellar_service_module
from backend.services.data.star_transfer import StarTransfer, star_to_transfer
from backend.services.data.stellar_service import DEEP_CATALOG_INSTALL_COMMAND, StellarService
from wayfindinglib._internal.planning import DeepCatalogStatus, SkySource


def _count_by(**totals: int) -> Any:
    """Build a star query that only counts.

    Parameters
    ----------
    **totals : `int`
        How many stars match, by a word of the query: a class letter, or
        ``all``, ``spectra`` and ``photometry`` for one target's stars.

    Returns
    -------
    query : `collections.abc.Callable`
        A stand-in for `StellarCatalog.query`.
    """

    def query(**filters: Any) -> SimpleNamespace:
        """Give the total of one count query.

        Returns
        -------
        page : `types.SimpleNamespace`
            Its ``total``.
        """
        assert filters["limit"] == 0
        if "spectral_class" in filters:
            return SimpleNamespace(total=totals.get(filters["spectral_class"], 0))
        word = next((name[4:] for name in ("has_spectra", "has_photometry") if name in filters), "all")
        return SimpleNamespace(total=totals.get(word, 0))

    return query


def _class_scans(service: StellarService) -> int:
    """Count how often the class summary was worked out.

    Returns
    -------
    scans : `int`
        The queries for G stars: each summary makes one.
    """
    calls = service.astrometrics.stars.query.call_args_list
    return len([call for call in calls if call.kwargs.get("spectral_class") == "G"])


@pytest.fixture(autouse=True)
def catalog_version(mocker: MockerFixture) -> list[int]:
    """Stand in for the library's star write counter.

    Returns
    -------
    version : `list` [`int`]
        A one-item list; change its item to make a write happen.
    """
    version = [1]
    mocker.patch.object(
        stellar_service_module,
        "star_catalog_version",
        side_effect=lambda *_args, **_kwargs: (("stars", version[0]),),
    )
    return version


def _service() -> StellarService:
    """Build a service over mock libraries.

    Returns
    -------
    service : `StellarService`
        A service whose ``astrometrics`` and ``wayfinder`` are mocks.
    """
    return StellarService(config=MagicMock(), astrometrics=MagicMock(), wayfinder=MagicMock())


def _spectrum(spectral_type: str | None = None, probability: float | None = None) -> object:
    """Build a small spectrum of a star.

    Parameters
    ----------
    spectral_type : `str`, optional
        The spectral type our own classification gives.
    probability : `float`, optional
        How likely that class is right.

    Returns
    -------
    spectrum : `StellarSpectrum`
        A two-point spectrum, 5000 and 5100 Angstroms.
    """
    return build_stellar_spectrum(
        np.array([5000.0, 5100.0]),
        np.array([1.0, 1.0]),
        None,
        target_id="M 27",
        configuration_id="setup",
        filter="Star Analyzer 200",
        job_id="job",
        classification=SpectrumClassification(spectral_type=spectral_type, class_probability=probability),
    )


def _catalog(**fields: object) -> CatalogValues:
    """Build a SIMBAD record for a star.

    Returns
    -------
    catalog : `CatalogValues`
        The record, with the fields given.
    """
    return CatalogValues(
        source="SIMBAD",
        job_id="job",
        sky=SkyCoord(279.0 * u.deg, 38.0 * u.deg, obstime=Time(2000.0, format="jyear")),
        **fields,
    )


def _listed(star_id: str, **fields: object) -> SimpleNamespace:
    """Build a star summary as `StellarCatalog.query` returns it.

    Returns
    -------
    summary : `types.SimpleNamespace`
        The summary fields, with the values given and plain defaults.
    """
    values: dict[str, object] = {
        "id": star_id,
        "name": "",
        "ra_deg": None,
        "dec_deg": None,
        "target_ids": [],
        "has_spectra": False,
        "has_photometry": False,
        "magnitude": None,
        "spectral_class": None,
        "class_probability": None,
    }
    values.update(fields)
    return SimpleNamespace(**values)


def _page(*summaries: SimpleNamespace, total: int | None = None) -> Page[Any]:
    """Wrap star summaries in a page as `StellarCatalog.query` returns them.

    Returns
    -------
    page : `Page`
        The summaries, with ``total`` matches in all (their count by default).
    """
    return Page[Any](items=summaries, total=len(summaries) if total is None else total)


def _summary(star_id: str, **fields: object) -> dict[str, object]:
    """Give the summary row the app reads for a star with these fields.

    Returns
    -------
    row : `dict`
        The row `StellarService` builds for a listed star.
    """
    return stellar_service_module._summary_row(_listed(star_id, **fields))


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ({}, {"order_by": "id", "has_spectra": None, "has_photometry": None, "text": None, "target": None}),
        ({"filter_type": "With Spectra"}, {"order_by": "useful", "has_spectra": True}),
        ({"filter_type": "photometry"}, {"order_by": "useful", "has_photometry": True}),
        ({"search": "  vega "}, {"order_by": "useful", "text": "vega"}),
        ({"search": "   "}, {"order_by": "id", "text": None}),
    ],
)
def test_the_star_list_maps_the_app_arguments_to_the_library(arguments: dict, expected: dict) -> None:
    """Search and filter become library filters; rows keep the app keys."""
    service = _service()
    service.astrometrics.stars.query.return_value = _page(_listed("HD 1", name="One", has_spectra=True))

    listed = service.get_displayable_stellar_object_summaries(**arguments)

    # One query gives the stars and whether each holds a spectrum or a
    # light curve: here a spectrum for HD 1 and no light curve.
    service.astrometrics.stars.query.assert_called_once()
    assert listed == [{**_summary("HD 1", name="One"), "hasSpectra": True}]
    assert set(listed[0]) == {
        "id", "name", "ra", "dec", "targetIds", "hasSpectra", "hasPhotometry", "magnitude",
        "hasCatalogMagnitude", "spectralType",
    }  # fmt: skip
    call = service.astrometrics.stars.query.call_args_list[0].kwargs
    assert (call["limit"], call["offset"]) == (100, 0)
    for name, value in expected.items():
        assert call[name] == value


def test_a_target_scope_is_read_as_the_target_object() -> None:
    """The target id becomes a Target; an unknown one lists nothing."""
    service = _service()
    target = MagicMock()
    service.astrometrics.targets.get.return_value = target
    service.astrometrics.stars.query.return_value = _page()

    service.get_displayable_stellar_object_summaries(target_id="M 13")

    service.astrometrics.targets.get.assert_called_with("M 13")
    call = service.astrometrics.stars.query.call_args_list[0].kwargs
    assert (call["target"], call["order_by"]) == (target, "useful")

    service.astrometrics.targets.get.return_value = None
    assert service.get_displayable_stellar_object_summaries(target_id="Nowhere") == []
    assert service.count_displayable_stellar_objects(target_id="Nowhere") == 0


def test_the_star_list_pages_and_caps_a_limit_of_zero() -> None:
    """Offset passes through; a limit of zero asks for the largest page."""
    service = _service()
    service.astrometrics.stars.query.return_value = _page()

    service.get_displayable_stellar_object_summaries(limit=0, offset=200)

    call = service.astrometrics.stars.query.call_args.kwargs
    assert (call["limit"], call["offset"]) == (500, 200)


def test_the_count_is_the_library_total() -> None:
    """The count reads the total of a page with no stars, not every row."""
    service = _service()
    service.astrometrics.stars.query.return_value = _page(total=42)
    service.astrometrics.targets.get.return_value = MagicMock()

    assert service.count_displayable_stellar_objects(target_id="M 13", filter_type="spectra") == 42
    call = service.astrometrics.stars.query.call_args.kwargs
    assert (call["limit"], call["has_spectra"]) == (0, True)


def test_target_availability_uses_the_app_keys() -> None:
    """Per-target counts reach the app under its keys, by target id."""
    service = _service()
    service.astrometrics.targets.query.return_value = [Target(id="M 13")]
    service.astrometrics.stars.query.side_effect = _count_by(all=3, spectra=1)

    assert service.get_target_data_availability() == {
        "M 13": {"starCount": 3, "hasSpectra": True, "hasPhotometry": False}
    }


def test_the_class_summary_comes_from_the_library() -> None:
    """Class counts come from the library."""
    service = _service()
    service.astrometrics.stars.query.side_effect = _count_by(G=2)

    assert service.get_spectral_class_summary() == [
        {"spectralClass": "G", "label": "Yellow dwarfs", "count": 2}
    ]


def _counting_service(
    totals: dict[tuple[str, ...], int],
    galaxy_ids: tuple[str, ...] = (),
    detected: dict[str | None, dict[str, Any]] | None = None,
) -> StellarService:
    """Build a service whose star queries answer counts from a table.

    Parameters
    ----------
    totals : `dict`
        The count for a query, keyed by its sorted filter names with values,
        for example ``("has_spectra=True",)``. A missing key counts 0.
    galaxy_ids : `tuple` [`str`]
        The ids of library targets that are galaxies.
    detected : `dict`, optional
        What the detected-objects reader answers for a scope (a target id, or
        `None` for the library). A scope not listed has no objects.

    Returns
    -------
    service : `StellarService`
        A service over mock libraries.
    """
    service = _service()
    answers = detected or {}
    empty = {"objects": [], "galaxy_count": 0}
    service._detected_field_objects = MagicMock()
    service._detected_field_objects.read.side_effect = lambda scope=None: answers.get(scope, empty)
    service._detected_stars = MagicMock()
    service._detected_stars.read.side_effect = lambda scope=None: {"star_count": 100 if scope is None else 7}

    def query(**filters: Any) -> Page[Any]:
        """Answer a count query from the table.

        Returns
        -------
        page : `Page`
            An empty page whose total is the table's count.
        """
        assert filters.pop("limit") == 0
        filters.pop("target", None)
        key = tuple(sorted(f"{name}={value}" for name, value in filters.items()))
        return Page[Any](items=[], total=totals.get(key, 0))

    service.astrometrics.stars.query.side_effect = query
    service.astrometrics.targets.query.return_value = [
        SimpleNamespace(id=name, _category="galaxy" if name in galaxy_ids else "star")
        for name in ("M 31", "M 13", "M 81")
    ]
    service.astrometrics.targets.get.side_effect = lambda name: SimpleNamespace(
        id=name, _category="galaxy" if name in galaxy_ids else "cluster"
    )
    return service


_COUNTS = {
    ("has_spectra=True",): 7,
    ("has_photometry=True", "has_spectra=False"): 5,
    ("variable=True",): 3,
    ("emission=True",): 2,
    ("spectral_class=G",): 4,
    ("spectral_class=K",): 1,
}


def test_the_planetarium_counts_cover_the_whole_library_with_one_query_per_count(
    mocker: MockerFixture,
) -> None:
    """Measured is spectra plus photometry; galaxies are detected ones."""
    mocker.patch.object(stellar_service_module, "library_version", return_value=("t", "q", "s"))
    service = _counting_service(_COUNTS, detected={None: {"objects": [], "galaxy_count": 2}})

    counts = service.get_planetarium_counts()

    assert counts["measured"] == 12
    assert counts["detectedStars"] == 100
    assert (counts["variable"], counts["emission"], counts["galaxies"]) == (3, 2, 2)
    assert counts["classes"] == {"O": 0, "B": 0, "A": 0, "F": 0, "G": 4, "K": 1, "M": 0, "C": 0, "W": 0}
    assert all(call.kwargs.get("limit") == 0 for call in service.astrometrics.stars.query.call_args_list)
    assert all("target" not in call.kwargs for call in service.astrometrics.stars.query.call_args_list)


def test_the_planetarium_counts_inside_a_target_use_that_targets_stars(mocker: MockerFixture) -> None:
    """A target scope reaches every query and counts its own galaxies."""
    mocker.patch.object(stellar_service_module, "library_version", return_value=("t", "q", "s"))
    service = _counting_service(_COUNTS, detected={"M 31": {"objects": [], "galaxy_count": 1}})

    inside_cluster = service.get_planetarium_counts("M 13")
    inside_galaxy = service.get_planetarium_counts("M 31")

    assert inside_cluster["galaxies"] == 0
    assert inside_galaxy["galaxies"] == 1
    assert inside_cluster["detectedStars"] == 7
    scoped = [call.kwargs["target"].id for call in service.astrometrics.stars.query.call_args_list]
    assert set(scoped) == {"M 13", "M 31"}
    service.astrometrics.targets.query.assert_not_called()


def _set_service(mocker: MockerFixture, stars_by_target: dict[str, list[SimpleNamespace]]) -> StellarService:
    """Build a service whose library lists the given stars for each target.

    Returns
    -------
    service : `StellarService`
        A service over mock libraries; ``stars.query(target=...)`` lists
        that target's stars and ``stars.query(feature=...)`` lists the stars
        of every target that show the line.
    """
    mocker.patch.object(stellar_service_module, "library_version", return_value=("t", "q", "s"))
    service = _service()
    service._detected_field_objects = MagicMock()
    service._detected_field_objects.read.return_value = {"objects": [], "galaxy_count": 0}
    service._detected_stars = MagicMock()
    service._detected_stars.read.return_value = {"star_count": 0}
    service.astrometrics.targets.get.side_effect = lambda name: (
        SimpleNamespace(id=name) if name in stars_by_target else None
    )
    everyone = {star.id: star for stars in stars_by_target.values() for star in stars}

    def query(**filters: Any) -> Page[Any]:
        """List the stars of one target, or the stars with a line.

        Returns
        -------
        page : `Page`
            The matching summaries.
        """
        if "target" in filters:
            items = stars_by_target[filters["target"].id]
        else:
            items = [star for star in everyone.values() if filters["feature"] in star.lines]
        return Page[Any](items=items, total=len(items))

    service.astrometrics.stars.query.side_effect = query
    return service


def _star(identifier: str, **fields: Any) -> SimpleNamespace:
    """Make a star summary with the facts the counts read.

    Returns
    -------
    star : `SimpleNamespace`
        The summary.
    """
    base: dict[str, Any] = {
        "id": identifier,
        "has_spectra": False,
        "has_photometry": False,
        "variable": False,
        "emission": False,
        "spectral_class": None,
        "lines": (),
    }
    return SimpleNamespace(**{**base, **fields})


def test_the_planetarium_counts_inside_a_set_of_targets_count_a_shared_star_once(
    mocker: MockerFixture,
) -> None:
    """Every count covers the set; a star two targets share counts once."""
    shared = _star("S", has_spectra=True, spectral_class="G", variable=True, lines=("H-alpha",))
    service = _set_service(
        mocker,
        {
            "M 31": [shared, _star("A", has_photometry=True, emission=True, spectral_class="K")],
            "M 13": [shared, _star("B", has_spectra=True, spectral_class="G", lines=("H-alpha", "Na D"))],
            "M 81": [_star("OUT", has_spectra=True, spectral_class="O", lines=("Mg b",))],
        },
    )
    service._detected_field_objects.read.return_value = {"objects": [], "galaxy_count": 3}
    service._detected_stars.read.return_value = {"star_count": 41}

    counts = service.get_planetarium_counts(target_ids=["M 13", "M 31"])

    assert counts["measured"] == 3
    assert (counts["variable"], counts["emission"]) == (1, 1)
    assert counts["classes"]["G"] == 2 and counts["classes"]["K"] == 1 and counts["classes"]["O"] == 0
    assert (counts["lines"]["H-alpha"], counts["lines"]["Na D"], counts["lines"]["Mg b"]) == (2, 1, 0)
    # The galaxies and the detected stars are read over the same targets.
    assert (counts["galaxies"], counts["detectedStars"]) == (3, 41)
    service._detected_stars.read.assert_called_with(target_ids=("M 13", "M 31"))
    service._detected_field_objects.read.assert_called_with(target_ids=("M 13", "M 31"))


def test_the_planetarium_counts_inside_an_empty_set_of_targets_are_zero(mocker: MockerFixture) -> None:
    """No listed target means no stars, whatever the library holds."""
    service = _set_service(mocker, {"M 31": [_star("A", has_spectra=True)]})

    counts = service.get_planetarium_counts(target_ids=[])

    assert counts["measured"] == 0
    assert all(value == 0 for value in counts["classes"].values())
    assert all(value == 0 for value in counts["lines"].values())
    service._detected_stars.read.assert_called_with(target_ids=())


def test_the_planetarium_counts_keep_one_answer_per_set_of_targets(mocker: MockerFixture) -> None:
    """The same set, in any order, is kept; another set is counted anew."""
    service = _set_service(
        mocker, {"M 31": [_star("A", has_spectra=True)], "M 13": [_star("B", has_spectra=True)]}
    )

    service.get_planetarium_counts(target_ids=["M 31", "M 13"])
    calls = service.astrometrics.stars.query.call_count
    service.get_planetarium_counts(target_ids=["M 13", "M 31"])
    assert service.astrometrics.stars.query.call_count == calls

    service.get_planetarium_counts(target_ids=["M 13"])
    assert service.astrometrics.stars.query.call_count > calls


def test_the_planetarium_counts_are_kept_until_the_library_changes(mocker: MockerFixture) -> None:
    """A repeat is served from memory; a new library version counts again."""
    version = mocker.patch.object(stellar_service_module, "library_version", return_value=("t", "q", "s1"))
    service = _counting_service(_COUNTS)

    service.get_planetarium_counts()
    first_calls = service.astrometrics.stars.query.call_count
    service.get_planetarium_counts()
    assert service.astrometrics.stars.query.call_count == first_calls

    version.return_value = ("t", "q", "s2")
    service.get_planetarium_counts()
    assert service.astrometrics.stars.query.call_count == 2 * first_calls


def test_the_planetarium_counts_include_each_spectral_line(mocker: MockerFixture) -> None:
    """Every line name is counted with the library's feature filter."""
    mocker.patch.object(stellar_service_module, "library_version", return_value=("t", "q", "s"))
    service = _counting_service({**_COUNTS, ("feature=H-alpha",): 6, ("feature=Na D",): 2})

    counts = service.get_planetarium_counts()

    assert list(counts["lines"]) == list(stellar_service_module.SPECTRAL_LINE_NAMES)
    assert (counts["lines"]["H-alpha"], counts["lines"]["Na D"], counts["lines"]["Mg b"]) == (6, 2, 0)


def test_the_galaxy_targets_are_the_library_targets_in_the_galaxy_category() -> None:
    """The Galaxies chip lists the targets whose object category is galaxy."""
    service = _counting_service({}, galaxy_ids=("M 31", "M 81"))

    assert service.get_galaxy_targets() == ["M 31", "M 81"]


def test_the_galaxy_targets_include_targets_whose_stacks_show_a_galaxy() -> None:
    """A target whose picture shows a galaxy or a group is listed too."""
    objects = [
        {"kind": "galaxy", "seen_in": ["M 13"]},
        {"kind": "nebula", "seen_in": ["M 57"]},
        {"kind": "group", "seen_in": ["NGC 7331", "M 13"]},
    ]
    service = _counting_service(
        {}, galaxy_ids=("M 31",), detected={None: {"objects": objects, "galaxy_count": 3}}
    )

    assert service.get_galaxy_targets() == ["M 13", "M 31", "NGC 7331"]


def _filtering_service(by_filter: dict[tuple[str, ...], list[Any]]) -> StellarService:
    """Build a service whose star queries answer pages from a table.

    Parameters
    ----------
    by_filter : `dict`
        The summaries of a query, keyed by its sorted filter names with
        values (not paging, order or target), as in ``("has_spectra=True",)``.
        The query is cut by its ``offset`` and ``limit`` like the library's.

    Returns
    -------
    service : `StellarService`
        A service over mock libraries.
    """
    service = _service()

    def query(**filters: Any) -> Page[Any]:
        """Answer a query from the table, paged like the library.

        Returns
        -------
        page : `Page`
            The page.
        """
        offset = filters.pop("offset", 0)
        limit = filters.pop("limit", None)
        filters.pop("order_by", None)
        filters.pop("target", None)
        key = tuple(sorted(f"{name}={value}" for name, value in filters.items() if value is not None))
        return Page[Any].of(by_filter.get(key, []), offset=offset, limit=limit)

    service.astrometrics.stars.query.side_effect = query
    service.astrometrics.targets.get.side_effect = lambda name: (
        None if name == "Nowhere" else SimpleNamespace(id=name)
    )
    return service


def test_a_filtered_listing_combines_every_filter_and_adds_the_class_probability() -> None:
    """Variable and emission together reach the library as one query."""
    service = _filtering_service({
        ("emission=True", "variable=True"): [_listed("Gamma Cas", has_spectra=True, class_probability=0.7)],
    })

    answer = service.query_filtered_stars(variable=True, emission=True)

    assert answer["total"] == 1
    assert [(row["id"], row["classProbability"]) for row in answer["stars"]] == [("Gamma Cas", 0.7)]
    service.astrometrics.stars.get.assert_not_called()


def test_a_filtered_listing_inside_a_set_of_targets_lists_only_their_stars(mocker: MockerFixture) -> None:
    """The list covers the stars the chip counts cover, each once."""
    service = _filtering_service({
        ("emission=True",): [
            _listed("A", emission=True),
            _listed("B", emission=True),
            _listed("C", emission=True),
        ],
    })
    mocker.patch.object(service, "_stars_in_targets", return_value={"A": object(), "C": object()})

    answer = service.query_filtered_stars(emission=True, target_ids=["M 31", "M 13"])
    second = service.query_filtered_stars(emission=True, target_ids=["M 31", "M 13"], limit=1, offset=1)

    assert (answer["total"], [row["id"] for row in answer["stars"]]) == (2, ["A", "C"])
    assert (second["total"], [row["id"] for row in second["stars"]]) == (2, ["C"])
    service._stars_in_targets.assert_called_with(("M 13", "M 31"))


def test_a_filtered_listing_inside_an_empty_set_of_targets_is_empty() -> None:
    """No listed target means no stars, as the counts say."""
    service = _filtering_service({("emission=True",): [_listed("A", emission=True)]})
    service.astrometrics.targets.get.side_effect = lambda name: None

    assert service.query_filtered_stars(emission=True, target_ids=[]) == {"stars": [], "total": 0}
    assert service.query_filtered_stars(emission=True, target_ids=["Nowhere"]) == {"stars": [], "total": 0}


def test_the_list_and_the_counts_use_the_same_stars_of_a_set_of_targets() -> None:
    """Both read `_stars_in_targets`, so a chip's number and its list agree."""
    service = _filtering_service({})
    service.astrometrics.targets.get.side_effect = lambda name: SimpleNamespace(id=name)
    shared = _listed("S", emission=True)

    def query(**filters: Any) -> Page[Any]:
        """List one target's stars; both targets hold the shared star.

        Returns
        -------
        page : `Page`
            The target's summaries.
        """
        items = [shared] if "target" in filters else []
        return Page[Any](items=items, total=len(items))

    service.astrometrics.stars.query.side_effect = query

    assert list(service._stars_in_targets(["M 31", "M 13"])) == ["S"]


def test_a_chosen_class_ranks_by_probability_and_pages_the_ranking() -> None:
    """Most probable first, none last; the page is cut after ranking."""
    service = _filtering_service({
        ("spectral_class=G",): [
            _listed("HD 1", spectral_class="G"),
            _listed("HD 2", spectral_class="G", class_probability=0.4),
            _listed("HD 3", spectral_class="G", class_probability=0.88),
        ],
    })

    everything = service.query_filtered_stars(spectral_class="G")
    second_page = service.query_filtered_stars(spectral_class="G", limit=2, offset=2)

    assert [row["id"] for row in everything["stars"]] == ["HD 3", "HD 2", "HD 1"]
    assert [row["id"] for row in second_page["stars"]] == ["HD 1"]
    assert second_page["total"] == 3


def test_a_measured_listing_lists_spectra_first_then_photometry_only_across_pages() -> None:
    """Measured is two queries; paging runs across the two lists in order."""
    service = _filtering_service({
        ("has_spectra=True",): [_listed("S1", has_spectra=True), _listed("S2", has_spectra=True)],
        ("has_photometry=True", "has_spectra=False"): [
            _listed("P1", has_photometry=True),
            _listed("P2", has_photometry=True),
        ],
    })

    first = service.query_filtered_stars(measured=True, limit=3, offset=0)
    second = service.query_filtered_stars(measured=True, limit=3, offset=3)
    everything = service.query_filtered_stars(measured=True)

    assert [row["id"] for row in first["stars"]] == ["S1", "S2", "P1"]
    assert [row["id"] for row in second["stars"]] == ["P2"]
    assert [row["id"] for row in everything["stars"]] == ["S1", "S2", "P1", "P2"]
    assert (first["total"], second["total"], everything["total"]) == (4, 4, 4)


def test_a_listing_inside_a_target_or_with_a_name_search_passes_them_on() -> None:
    """The target and text reach the library; an unknown target is empty."""
    service = _filtering_service({("text=gam",): [_listed("Gamma Cas")]})

    inside = service.query_filtered_stars(target="M 27", text=" gam ")

    assert [row["id"] for row in inside["stars"]] == ["Gamma Cas"]
    assert service.astrometrics.stars.query.call_args.kwargs["target"].id == "M 27"
    assert service.query_filtered_stars(target="Nowhere") == {"stars": [], "total": 0}


def test_a_filtered_listing_refuses_an_unknown_feature_or_class() -> None:
    """A wrong line name or class letter raises an argument error."""
    service = _filtering_service({})

    with pytest.raises(InvalidArgumentError):
        service.query_filtered_stars(feature="flaring")
    with pytest.raises(InvalidArgumentError):
        service.query_filtered_stars(spectral_class="Z")


def test_whole_catalog_answers_are_cached_until_the_version_changes(catalog_version: list[int]) -> None:
    """A repeat is served from memory; a catalog write forces a new answer."""
    service = _service()
    service.astrometrics.stars.query.side_effect = _count_by(G=2, all=3)

    service.get_spectral_class_summary()
    service.get_spectral_class_summary()
    assert _class_scans(service) == 1

    catalog_version[0] = 2
    service.get_spectral_class_summary()
    assert _class_scans(service) == 2


def test_an_unreadable_version_is_never_served_from_memory(mocker: MockerFixture) -> None:
    """With no readable write counter, every request asks the library."""
    mocker.patch.object(stellar_service_module, "star_catalog_version", return_value=None)
    service = _service()
    service.astrometrics.stars.query.side_effect = _count_by(G=2, all=3)

    service.get_spectral_class_summary()
    service.get_spectral_class_summary()

    assert _class_scans(service) == 2


def test_warming_the_cache_answers_the_first_requests() -> None:
    """After warm-up, target and class counts cost no library call."""
    service = _service()
    service.astrometrics.targets.query.return_value = [Target(id="M 13")]
    service.astrometrics.stars.query.side_effect = _count_by(G=2, all=3)
    service.astrometrics.stars.query.side_effect = _count_by(G=2, all=3)

    service.warm_catalog_summary_cache()
    service.get_target_data_availability()
    service.get_spectral_class_summary()

    assert service.astrometrics.targets.query.call_count == 1
    assert _class_scans(service) == 1


def test_an_empty_answer_is_not_kept_or_announced() -> None:
    """An empty catalog at start-up must not hide data that arrives later."""
    service = _service()
    socket_manager = MagicMock()
    service.set_socket_manager(socket_manager)
    service.astrometrics.targets.query.return_value = []

    assert service.get_target_data_availability() == {}
    socket_manager.broadcast_ui_event_sync.assert_not_called()

    service.astrometrics.targets.query.return_value = [Target(id="M 13")]
    service.astrometrics.stars.query.side_effect = _count_by(G=2, all=3)
    assert service.get_target_data_availability()["M 13"]["starCount"] == 3
    socket_manager.broadcast_ui_event_sync.assert_called_once()


def test_simultaneous_requests_for_one_answer_share_one_scan() -> None:
    """A request that arrives mid-scan waits instead of starting a second."""
    service = _service()
    scan_started = threading.Event()
    release_scan = threading.Event()

    def slow_count(**filters: Any) -> SimpleNamespace:
        """Hold the scan open until the test lets it finish.

        Returns
        -------
        page : `types.SimpleNamespace`
            The total of one class.
        """
        scan_started.set()
        release_scan.wait(timeout=5)
        return _count_by(G=2)(**filters)

    service.astrometrics.stars.query.side_effect = slow_count
    answers: list[object] = []
    first = threading.Thread(target=lambda: answers.append(service.get_spectral_class_summary()))
    second = threading.Thread(target=lambda: answers.append(service.get_spectral_class_summary()))

    first.start()
    assert scan_started.wait(timeout=5)
    second.start()
    release_scan.set()
    first.join(timeout=5)
    second.join(timeout=5)

    assert _class_scans(service) == 1
    assert len(answers) == 2


def test_cached_answers_expire_after_the_fallback_window(mocker: MockerFixture) -> None:
    """A write the version counter missed is caught by the time limit."""
    service = _service()
    service.astrometrics.stars.query.side_effect = _count_by(G=2, all=3)
    fake_time = [1000.0]
    mocker.patch.object(stellar_service_module.time, "monotonic", side_effect=lambda: fake_time[0])

    service.get_spectral_class_summary()
    fake_time[0] += stellar_service_module._CATALOG_ANSWER_CACHE_FALLBACK_MAX_AGE_SECONDS + 1
    service.get_spectral_class_summary()

    assert _class_scans(service) == 2


def test_a_new_catalog_version_is_announced_once() -> None:
    """The first answer for a new version tells the app; cache hits do not."""
    service = _service()
    service.astrometrics.stars.query.side_effect = _count_by(G=2, all=3)
    service.astrometrics.targets.query.return_value = [Target(id="M 13")]
    service.astrometrics.stars.query.side_effect = _count_by(G=2, all=3)
    socket_manager = MagicMock()
    service.set_socket_manager(socket_manager)

    service.get_spectral_class_summary()
    service.get_target_data_availability()
    service.get_spectral_class_summary()

    socket_manager.broadcast_ui_event_sync.assert_called_once_with(
        "catalog:changed", {"dataset": "stellar_catalog"}
    )


def _sky_source(source_id: str, kind: str = "star") -> SkySource:
    """Build one sky source.

    Returns
    -------
    source : `SkySource`
        A source at RA 10, Dec 20.
    """
    return SkySource(id=source_id, ra=10.0, dec=20.0, name=source_id, common_name=source_id, type=kind)


def _found(sources: list[SkySource]) -> SimpleNamespace:
    """Wrap sources the way `query_sources` returns them.

    Returns
    -------
    result : `types.SimpleNamespace`
        A stand-in result with the ``sources`` the service reads.
    """
    return SimpleNamespace(sources=sources, stars_truncated=False, failed_catalogs=[])


def test_sky_map_sources_pass_the_limits_and_use_the_planetarium_keys() -> None:
    """The map's limits reach the library, and replies use camelCase keys."""
    service = _service()
    service.wayfinder.planning.catalogs.query_sources.return_value = _found([_sky_source("Vega")])

    (source,) = service.get_sources(
        ra=10.0, dec=20.0, radius=2.0, limiting_magnitude=6.0, include_stars_without_catalog_magnitude=False
    )

    service.wayfinder.planning.catalogs.query_sources.assert_called_once_with(
        10.0,
        20.0,
        2.0,
        source=["targets", "stars"],
        magnitude_max=6.0,
        include_stars_without_catalog_magnitude=False,
    )
    assert source["id"] == "Vega"
    assert source["global"] is False
    assert "hasSpectra" in source and "has_spectra" not in source


def test_sky_map_sources_with_the_global_catalog_ask_for_online_objects() -> None:
    """include_catalog adds the online section."""
    service = _service()
    service.wayfinder.planning.catalogs.query_sources.return_value = _found([])

    service.get_sources(ra=10.0, dec=20.0, radius=2.0, include_catalog=True)

    assert service.wayfinder.planning.catalogs.query_sources.call_args.kwargs["source"] == [
        "targets",
        "stars",
        "simbad",
    ]


def test_planetarium_targets_are_every_library_target() -> None:
    """The targets layer asks for targets only, over the whole sky."""
    service = _service()
    service.wayfinder.planning.catalogs.query_sources.return_value = _found([_sky_source("M 13", "target")])

    targets = service.get_planetarium_targets()

    service.wayfinder.planning.catalogs.query_sources.assert_called_once_with(
        0.0, 0.0, 180.0, source=["targets"]
    )
    assert targets[0]["id"] == "M 13"
    assert targets[0]["type"] == "target"


def test_planetarium_targets_carry_the_catalog_size() -> None:
    """A target's catalog major axis reaches the map."""
    service = _service()
    galaxy = _sky_source("M 81", "target").model_copy(update={"major_axis_arcmin": 21.38})
    service.wayfinder.planning.catalogs.query_sources.return_value = _found([
        galaxy,
        _sky_source("Vega", "target"),
    ])

    galaxy_row, star_row = service.get_planetarium_targets()

    assert galaxy_row["majorAxisArcmin"] == pytest.approx(21.38)
    assert star_row["majorAxisArcmin"] is None
    assert "minorAxisArcmin" not in galaxy_row


def test_planetarium_targets_carry_one_catalogs_whole_shape() -> None:
    """A known shape replaces SIMBAD's length, so the values are not mixed."""
    service = _service()
    galaxy = _sky_source("M 51", "target").model_copy(update={"major_axis_arcmin": 9.04})
    service.wayfinder.planning.catalogs.query_sources.return_value = _found([galaxy])
    shape = MagicMock(major_axis_arcmin=13.71, minor_axis_arcmin=11.67, position_angle_deg=163.0)
    service.astrometrics.targets.query.return_value = [MagicMock(id="M 51", _shape=shape)]

    (row,) = service.get_planetarium_targets()

    assert (row["majorAxisArcmin"], row["minorAxisArcmin"], row["positionAngleDeg"]) == (13.71, 11.67, 163.0)


def test_online_catalog_sources_pass_the_limiting_magnitude_to_the_drivers() -> None:
    """The map's limit travels to the drivers; replies name the driver."""
    service = _service()
    online = _sky_source("Gaia 1").model_copy(update={"is_global": True, "catalog_source": "deep_stars"})
    service.wayfinder.planning.catalogs.query_sources.return_value = _found([online])

    answer = service.get_online_catalog_sources(
        ra=250.0, dec=36.0, radius=2.0, enabled_drivers=["deep_stars"], limiting_magnitude=14.0
    )
    (source,) = answer["sources"]
    assert answer["starsTruncated"] is False
    assert answer["failedCatalogs"] == []

    service.wayfinder.planning.catalogs.query_sources.assert_called_once_with(
        250.0,
        36.0,
        2.0,
        source=["catalogs"],
        catalog_drivers=["deep_stars"],
        magnitude_max=14.0,
    )
    assert source["catalogSource"] == "deep_stars"
    assert source["global"] is True


def test_online_catalog_sources_report_when_a_driver_cut_the_answer_short() -> None:
    """The map is told when the Gaia cap dropped stars."""
    service = _service()
    online = _sky_source("Gaia 1").model_copy(update={"is_global": True, "catalog_source": "deep_stars"})
    service.wayfinder.planning.catalogs.query_sources.return_value = SimpleNamespace(
        sources=[online], stars_truncated=True, failed_catalogs=[]
    )

    answer = service.get_online_catalog_sources(
        ra=250.0, dec=36.0, radius=2.0, enabled_drivers=["deep_stars"], limiting_magnitude=14.0
    )

    assert answer["starsTruncated"] is True


def test_online_catalog_sources_name_the_drivers_that_failed() -> None:
    """The map is told which catalog could not answer."""
    service = _service()
    service.wayfinder.planning.catalogs.query_sources.return_value = SimpleNamespace(
        sources=[], stars_truncated=False, failed_catalogs=["deep_stars"]
    )

    answer = service.get_online_catalog_sources(
        ra=250.0, dec=36.0, radius=2.0, enabled_drivers=["deep_stars"], limiting_magnitude=14.0
    )

    assert answer["sources"] == []
    assert answer["failedCatalogs"] == ["deep_stars"]


def test_deep_catalog_status_adds_the_install_command() -> None:
    """The status the UI sees names the command that downloads the catalog."""
    service = _service()
    service.wayfinder.planning.catalogs.query_sources.return_value.deep_catalog = DeepCatalogStatus(
        installed=False, complete=False, star_count=0, pixels_downloaded=0, size_megabytes=0.0
    )

    status = service.deep_catalog_status()

    assert status["installed"] is False
    assert status["installCommand"] == DEEP_CATALOG_INSTALL_COMMAND
    assert "build_deep_star_catalog" in status["installCommand"]


def test_star_records_serialize_their_data_flags_for_the_app() -> None:
    """The data flags of a star reach the RPC reply, from the new records."""
    from backend.services.rpc_protocol import serialize_rpc_result

    star = StellarObject(
        id="Vega",
        sky=SkyCoord(279.0 * u.deg, 38.0 * u.deg),
        catalog=_catalog(mag=0.03, band="V"),
        spectra=[_spectrum()],
    )

    reply = serialize_rpc_result(star_to_transfer(star))

    assert reply["hasSpectra"] is True
    assert reply["hasPhotometry"] is False
    assert reply["hasCatalogMagnitude"] is True
    assert reply["plotData"] == {"wavelengths": [5000.0, 5100.0], "intensities": [1.0, 1.0]}


def test_the_star_rpc_returns_the_app_shaped_star() -> None:
    """astronomy:get sends the transfer record, not the library's star."""
    service = _service()
    service.astrometrics.stars.get.return_value = StellarObject(
        id="Vega", sky=SkyCoord(279.0 * u.deg, 38.0 * u.deg), catalog=_catalog(mag=0.03, band="V")
    )

    result = service.get_object_fuzzy_by_id(star_id="Vega")

    assert isinstance(result, StarTransfer)
    assert result.id == "Vega"
    assert result.has_catalog_magnitude is True
    service.astrometrics.stars.get.return_value = None
    assert service.get_object_fuzzy_by_id(search_term="nobody") is None


def test_a_stack_detection_fills_the_pixel_position_of_the_star() -> None:
    """The star's detection row in a target's stack becomes ``starData``."""
    import astropy.units as u
    from astropy.table import QTable

    service = _service()
    stack = SimpleNamespace(
        detections=QTable({
            "star_id": ["Other", "Vega"],
            "xcentroid": [1.0, 10.5] * u.pix,
            "ycentroid": [2.0, 20.5] * u.pix,
            "flux": [5.0, 9000.0] * u.adu,
            "fwhm": [3.0, float("nan")] * u.pix,
        })
    )
    service.astrometrics.targets.get.return_value = SimpleNamespace(stacks=[stack])
    service.astrometrics.stars.get.return_value = StellarObject(id="Vega", target_ids=["M 57"])

    result = service.get_object_fuzzy_by_id(star_id="Vega")

    assert result is not None
    assert result.star_data == {"xcentroid": 10.5, "ycentroid": 20.5, "flux": 9000.0, "fwhm": None}
    assert result.flux == pytest.approx(9000.0)


def test_analyze_periodicity_records_the_search_on_the_star() -> None:
    """The RPC reads the star and records its search; unknown gives None."""
    service = _service()
    star = service.astrometrics.stars.get.return_value
    service.astrometrics.stars.record_periodicity.return_value = StellarObject(id="Gaia DR3 1")

    result = service.analyze_periodicity("Gaia DR3 1")

    service.astrometrics.stars.get.assert_called_once_with("Gaia DR3 1")
    service.astrometrics.stars.record_periodicity.assert_called_once_with(star)
    assert isinstance(result, StarTransfer)
    assert result.id == "Gaia DR3 1"

    service.astrometrics.stars.get.return_value = None
    assert service.analyze_periodicity("missing") is None


@pytest.mark.anyio
async def test_rpc_registry_routes_analyze_periodicity_to_the_stellar_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """astronomy:analyze_periodicity reaches the stellar service."""
    from backend.routers import rpc_router

    stellar_service = MagicMock()
    monkeypatch.setattr(rpc_router.container, "stellar_service", stellar_service, raising=False)

    registry = rpc_router.RPCHandlerRegistry()
    result = await registry.execute("astronomy:analyze_periodicity", {"star_id": "Gaia DR3 1"})

    stellar_service.analyze_periodicity.assert_called_once_with(star_id="Gaia DR3 1")
    assert result is stellar_service.analyze_periodicity.return_value


def test_period_searches_are_limited_to_two_at_a_time() -> None:
    """A third search waits until one of the first two finishes."""
    running = 0
    peak = 0
    lock = threading.Lock()
    release = threading.Event()

    def slow_search(_star: object) -> StellarObject:
        """Hold a search slot until released, recording the peak count.

        Returns
        -------
        star : `StellarObject`
            An empty star, as the library answers.
        """
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        release.wait(timeout=2.0)
        with lock:
            running -= 1
        return StellarObject(id="searched")

    service = _service()
    service.astrometrics.stars.record_periodicity.side_effect = slow_search
    threads = [threading.Thread(target=service.analyze_periodicity, args=(f"star {i}",)) for i in range(5)]
    for thread in threads:
        thread.start()
    threading.Event().wait(0.3)
    assert peak == 2
    release.set()
    for thread in threads:
        thread.join(timeout=5.0)
    assert peak == 2


def test_the_detected_objects_answer_uses_the_apps_camel_case_names() -> None:
    """The RPC answer renames the merged fields and keeps every count."""
    service = _service()
    service._detected_field_objects = MagicMock()
    service._detected_field_objects.read.return_value = {
        "objects": [
            {
                "name": "NGC 1",
                "simbad_id": "NGC 1",
                "kind": "galaxy",
                "ra_deg": 1.0,
                "dec_deg": 2.0,
                "major_axis_arcmin": 3.0,
                "minor_axis_arcmin": 2.0,
                "position_angle_deg": None,
                "shape_assumed": True,
                "members": [],
                "seen_in": ["A"],
            }
        ],
        "galaxy_count": 1,
        "group_count": 0,
        "nebula_count": 0,
        "stacks_without_objects": [{"target_id": "B", "stack": "b.fits"}],
    }

    answer = service.get_detected_field_objects()

    assert answer["objects"][0]["simbadId"] == "NGC 1"
    assert (answer["objects"][0]["ra"], answer["objects"][0]["seenIn"]) == (1.0, ["A"])
    assert answer["galaxyCount"] == 1
    assert answer["stacksWithoutObjects"] == [{"targetId": "B", "stack": "b.fits"}]
