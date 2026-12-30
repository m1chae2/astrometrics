"""Tests for the star lookup `StellarCatalog.query` and its `StarSummary` rows.

A real library on disk holds a few stars that differ in exactly the facts the
four user questions ask about: a target, a measured class, our variable
finding and emission. The tests check each filter, the count with
``limit=0``, the columns that the write paths keep current, the one-time fill
of an older library and that a summary decodes no star record.
"""

import inspect
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import astropy.units as u
import pytest
from astropy.coordinates import SkyCoord

from astrometricslib._internal.drivers import library_tables
from astrometricslib._internal.drivers.library_tables import StarStore
from astrometricslib.api.stars import StellarCatalog
from astrometricslib.api.test.star_library_support import (
    catalog_values,
    make_catalog,
    measured_star,
    save_stars,
)
from astrometricslib.foundation.errors import InvalidArgumentError
from astrometricslib.models.light_curve import Periodogram, TransitCandidate, Variability
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.stellar_spectrum import SpectrumClassification
from astrometricslib.models.target import Target


def _nebula_spectrum(make_spectrum: Callable[..., Any]) -> Any:
    """Build the spectrum of glowing gas: no type, an emission source.

    Parameters
    ----------
    make_spectrum : `~collections.abc.Callable`
        The conftest fixture that builds a spectrum.

    Returns
    -------
    spectrum : `StellarSpectrum`
        A spectrum whose classification says it is glowing gas.
    """
    spectrum = make_spectrum(spectral_type=None)
    classification = SpectrumClassification(spectral_type=None, is_emission_source=True)
    return spectrum.model_copy(update={"classification": classification})


@pytest.fixture
def catalog(
    tmp_path: Path, make_light_curve: Callable[..., Any], make_spectrum: Callable[..., Any]
) -> StellarCatalog:
    """Build a library of eight stars in two targets.

    Returns
    -------
    catalog : `StellarCatalog`
        ``HD G`` (class G, M 13), ``HD A`` (class A, both targets), ``HD Be``
        (type Be, an emission-line star, M 13), ``NEBULA`` (glowing gas, M 27),
        ``HD VAR`` (a detected period, M 27), ``HD DIP`` (a possible dip,
        M 27), ``HD FLAT`` (a period search that found nothing, M 27) and
        ``HD NONE`` (no spectrum, M 27, far away on the sky).
    """
    catalog = make_catalog(tmp_path, ["M 13", "M 27"])

    def star(star_id: str, ra_deg: float, dec_deg: float, targets: list[str], **fields: Any) -> StellarObject:
        """Build one measured star.

        Returns
        -------
        star : `StellarObject`
            The star.
        """
        return measured_star(
            make_light_curve, star_id, ra_deg, dec_deg, target_ids=targets, name=star_id, **fields
        ).model_copy(update=fields.pop("update", {}))

    stars = [
        star(
            "HD G",
            250.0,
            36.0,
            ["M 13"],
            spectra=[make_spectrum(target_id="M 13", spectral_type="G2")],
            catalog=catalog_values(250.0, 36.0, magnitude=8.0, spectral_type="K0"),
        ),
        star(
            "HD A",
            250.1,
            36.1,
            ["M 13", "M 27"],
            spectra=[make_spectrum(target_id="M 13", spectral_type="A0")],
            catalog=catalog_values(250.1, 36.1, magnitude=5.0),
        ),
        star("HD Be", 250.2, 36.0, ["M 13"], spectra=[make_spectrum(target_id="M 13", spectral_type="Be")]),
        star("NEBULA", 299.9, 22.7, ["M 27"], spectra=[_nebula_spectrum(make_spectrum)]),
        star("HD NONE", 100.0, -10.0, ["M 27"]),
    ]
    variable = star("HD VAR", 299.95, 22.75, ["M 27"])
    variable.variability = [Variability(periodogram=Periodogram(verdict="detected"), transit_candidate=None)]
    dip = star("HD DIP", 299.96, 22.76, ["M 27"])
    dip.variability = [Variability(transit_candidate=TransitCandidate(verdict="possible"))]
    flat = star("HD FLAT", 299.97, 22.77, ["M 27"])
    flat.variability = [Variability(periodogram=Periodogram(verdict="not_detected"))]
    save_stars(catalog, [*stars, variable, dip, flat])
    return catalog


def _ids(page: Any) -> list[str]:
    """List the ids of a page of summaries.

    Returns
    -------
    ids : `list` [`str`]
        The ids, in the page's order.
    """
    return [summary.id for summary in page]


def test_target_filter_finds_a_star_in_two_targets_from_both(catalog: StellarCatalog) -> None:
    """A star that belongs to two targets is listed under each of them."""
    m13 = _ids(catalog.query(target=Target(id="M 13")))
    m27 = _ids(catalog.query(target=Target(id="M 27")))
    assert m13 == ["HD A", "HD Be", "HD G"]
    assert "HD A" in m27
    assert set(m27) == {"HD A", "NEBULA", "HD NONE", "HD VAR", "HD DIP", "HD FLAT"}


def test_spectral_class_uses_the_measured_letter(catalog: StellarCatalog) -> None:
    """The class is the letter of our best spectrum, not the catalog type."""
    assert _ids(catalog.query(spectral_class="G")) == ["HD G"]
    assert _ids(catalog.query(spectral_class="K")) == []
    assert _ids(catalog.query(spectral_class="A2V")) == ["HD A"]
    # An emission-line star is typed from its continuum: "Be" is class B.
    assert _ids(catalog.query(spectral_class="B")) == ["HD Be"]
    with pytest.raises(InvalidArgumentError):
        catalog.query(spectral_class="Z")


def test_variable_means_our_period_or_dip(catalog: StellarCatalog) -> None:
    """A detected period or a possible dip counts; a null search does not."""
    assert _ids(catalog.query(variable=True)) == ["HD DIP", "HD VAR"]
    assert "HD FLAT" in _ids(catalog.query(variable=False))
    assert "HD VAR" not in _ids(catalog.query(variable=False))


def test_emission_keeps_emission_line_stars_and_not_nebulae(catalog: StellarCatalog) -> None:
    """The Be star is an emission-line star; the glowing gas is not."""
    assert _ids(catalog.query(emission=True)) == ["HD Be"]
    assert "NEBULA" in _ids(catalog.query(emission=False))
    summary = catalog.query(emission=True).items[0]
    assert summary.emission is True
    assert summary.spectral_class == "B"


def test_cone_and_magnitude_filters(catalog: StellarCatalog) -> None:
    """A circle keeps the stars inside it; a magnitude limit drops the rest."""
    cone = catalog.query(near=SkyCoord(299.9 * u.deg, 22.7 * u.deg), radius=0.5 * u.deg)
    assert _ids(cone) == ["HD DIP", "HD FLAT", "HD VAR", "NEBULA"]
    wide = catalog.query(near=SkyCoord(250.0 * u.deg, 36.0 * u.deg), radius=1 * u.deg)
    assert _ids(wide) == ["HD A", "HD Be", "HD G"]
    assert _ids(catalog.query(magnitude_max=6.0)) == ["HD A"]
    assert _ids(catalog.query(magnitude_max=9.0)) == ["HD A", "HD G"]
    both = catalog.query(near=SkyCoord(250.0 * u.deg, 36.0 * u.deg), radius=1 * u.deg, magnitude_max=6.0)
    assert _ids(both) == ["HD A"]


def test_circle_must_be_complete_and_valid(catalog: StellarCatalog) -> None:
    """A circle needs near and radius together, and the radius an angle."""
    with pytest.raises(InvalidArgumentError):
        catalog.query(near=SkyCoord(1 * u.deg, 1 * u.deg))
    with pytest.raises(InvalidArgumentError):
        catalog.query(radius=1 * u.deg)
    with pytest.raises(InvalidArgumentError):
        catalog.query(near=SkyCoord(1 * u.deg, 1 * u.deg), radius=1 * u.s)


def test_count_is_a_query_with_limit_zero(catalog: StellarCatalog) -> None:
    """``limit=0`` returns no items and the total of the matches."""
    page = catalog.query(variable=True, limit=0)
    assert page.items == ()
    assert page.total == 2
    assert page.next_offset == 0
    assert catalog.query(limit=0).total == 8
    in_circle = catalog.query(near=SkyCoord(299.9 * u.deg, 22.7 * u.deg), radius=0.5 * u.deg, limit=0)
    assert in_circle.total == 4


def test_paging_and_text(catalog: StellarCatalog) -> None:
    """A page has the total and the next offset; text matches id and name."""
    page = catalog.query(limit=3, offset=2)
    assert len(page) == 3
    assert page.total == 8
    assert page.next_offset == 5
    assert _ids(catalog.query(text="nebu")) == ["NEBULA"]
    assert _ids(catalog.query(order_by="useful", limit=1)) == ["HD A"]


def test_summary_holds_the_listed_facts(catalog: StellarCatalog) -> None:
    """A summary reads its facts from the indexed columns."""
    summary = catalog.query(text="HD A").items[0]
    assert summary.id == "HD A"
    assert summary.name == "HD A"
    assert summary.magnitude == pytest.approx(5.0)
    assert summary.spectral_class == "A"
    assert summary.has_spectra is True
    assert summary.has_photometry is True
    assert summary.variable is False
    assert summary.target_ids == ["M 13", "M 27"]
    assert summary.sky.ra.deg == pytest.approx(250.1)
    assert summary.sky.dec.deg == pytest.approx(36.1)
    assert catalog.query(text="HD NONE").items[0].magnitude is None


def test_summaries_hold_the_other_names_and_gaia_number(
    tmp_path: Path, make_light_curve: Callable[..., Any]
) -> None:
    """A summary has the record's aliases and Gaia number, or neither."""
    catalog = make_catalog(tmp_path)
    known = catalog_values(250.0, 36.0).model_copy(
        update={"aliases": ["* a Tau", "HIP 21421"], "gaia_source_id": 6173376346530134784}
    )
    save_stars(
        catalog,
        [
            measured_star(make_light_curve, "HD 1", 250.0, 36.0, catalog=known),
            measured_star(make_light_curve, "HD 2", 250.1, 36.0),
        ],
    )

    circle = {"near": SkyCoord(250.0 * u.deg, 36.0 * u.deg), "radius": 1 * u.deg}
    # A plain page and a circle are answered by different code.
    for page in (catalog.query(), catalog.query(**circle), catalog.query(limit=2)):
        first, second = page.items
        assert first.aliases == ["* a Tau", "HIP 21421"]
        assert first.gaia_source_id == "6173376346530134784"
        assert second.aliases == []
        assert second.gaia_source_id is None


@pytest.mark.parametrize("stars", [5, 500])
def test_a_query_reads_the_database_the_same_number_of_times(
    tmp_path: Path, make_light_curve: Callable[..., Any], mocker: Any, stars: int
) -> None:
    """The page, its class probabilities and its names: one read each."""
    catalog = make_catalog(tmp_path)
    save_stars(
        catalog, [measured_star(make_light_curve, f"HD {number}", 250.0, 36.0) for number in range(stars)]
    )
    statements: list[str] = []
    connect = sqlite3.connect

    def traced(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        """Open a database that records each statement it runs.

        Returns
        -------
        connection : `sqlite3.Connection`
            The traced connection.
        """
        connection = connect(*args, **kwargs)
        connection.set_trace_callback(statements.append)
        return connection

    mocker.patch("sqlite3.connect", traced)

    assert len(catalog.query(has_photometry=True)) == stars
    assert sum("FROM stellar_objects" in statement for statement in statements) == 3


def test_summaries_decode_no_star_record(catalog: StellarCatalog, mocker: Any) -> None:
    """Listing stars never builds a `StellarObject` from a stored record."""
    mocker.patch.object(StarStore, "_star_from_row", side_effect=AssertionError("a star was decoded"))
    mocker.patch.object(StarStore, "read_with", side_effect=AssertionError("a star was read"))
    assert catalog.query(near=SkyCoord(299.9 * u.deg, 22.7 * u.deg), radius=1 * u.deg).total == 4
    assert catalog.query(emission=True, limit=0).total == 1
    assert len(catalog.query(variable=True)) == 2


def test_get_decodes_the_whole_star(catalog: StellarCatalog) -> None:
    """`get` still reads the whole star."""
    star = catalog.get("HD Be")
    assert star is not None
    assert star.spectrum is not None
    assert star.spectrum.classification.spectral_type == "Be"


def test_write_paths_keep_the_columns_current(catalog: StellarCatalog) -> None:
    """Saving a star again updates its variable flag and its targets."""
    star = catalog.get("HD FLAT")
    assert star is not None
    assert catalog.query(text="HD FLAT").items[0].variable is False
    catalog.update(star, variability=[Variability(periodogram=Periodogram(verdict="possible"))])
    assert _ids(catalog.query(variable=True)) == ["HD DIP", "HD FLAT", "HD VAR"]
    again = catalog.get("HD FLAT")
    catalog.update(again, variability=[])
    assert "HD FLAT" not in _ids(catalog.query(variable=True))

    mover = catalog.get("HD NONE")
    catalog.update(mover, target_ids=["M 13"])
    assert "HD NONE" in _ids(catalog.query(target=Target(id="M 13")))
    assert "HD NONE" not in _ids(catalog.query(target=Target(id="M 27")))


def test_a_new_spectrum_updates_the_class_and_emission(
    catalog: StellarCatalog, make_spectrum: Callable[..., Any]
) -> None:
    """A spectrum that shows emission makes the star an emission-line star."""
    star = catalog.get("HD G")
    catalog.update(star, spectra=[make_spectrum(target_id="M 13", spectral_type="G2e", job_id="job-2")])
    assert _ids(catalog.query(emission=True)) == ["HD Be", "HD G"]
    assert _ids(catalog.query(spectral_class="G")) == ["HD G"]
    again = catalog.get("HD G")
    catalog.update(again, spectra=[make_spectrum(target_id="M 13", spectral_type="G2", job_id="job-3")])
    assert _ids(catalog.query(emission=True)) == ["HD Be"]


def test_older_library_is_filled_once_and_safely(catalog: StellarCatalog) -> None:
    """Opening a library made before the new columns adds and fills them."""
    database_path = catalog._catalog_access._database_path()
    connection = sqlite3.connect(database_path)
    connection.executescript(
        """
        DROP INDEX IF EXISTS stellar_objects_variable;
        DROP INDEX IF EXISTS stellar_objects_emission;
        ALTER TABLE stellar_objects DROP COLUMN variable;
        ALTER TABLE stellar_objects DROP COLUMN emission;
        DROP TABLE star_targets;
        """
    )
    connection.commit()
    connection.close()
    library_tables.forget_checked_databases()

    assert _ids(catalog.query(variable=True)) == ["HD DIP", "HD VAR"]
    assert _ids(catalog.query(emission=True)) == ["HD Be"]
    assert "HD A" in _ids(catalog.query(target=Target(id="M 27")))
    assert "HD A" in _ids(catalog.query(target=Target(id="M 13")))

    # Opening it again changes nothing.
    library_tables.forget_checked_databases()
    connection = sqlite3.connect(database_path)
    before = connection.execute("SELECT COUNT(*) FROM star_targets").fetchone()[0]
    connection.close()
    assert _ids(catalog.query(variable=True)) == ["HD DIP", "HD VAR"]
    connection = sqlite3.connect(database_path)
    after = connection.execute("SELECT COUNT(*) FROM star_targets").fetchone()[0]
    connection.close()
    assert before == after == 9


def test_query_has_the_approved_arguments() -> None:
    """The public query takes exactly the approved filters, all by keyword."""
    parameters = inspect.signature(StellarCatalog.query).parameters
    assert list(parameters)[1:] == [
        "target",
        "near",
        "radius",
        "text",
        "spectral_class",
        "variable",
        "emission",
        "feature",
        "has_photometry",
        "has_spectra",
        "magnitude_max",
        "order_by",
        "limit",
        "offset",
    ]
    assert all(
        parameter.kind is inspect.Parameter.KEYWORD_ONLY
        for name, parameter in parameters.items()
        if name != "self"
    )


def _with_probability(spectrum: Any, probability: float | None) -> Any:
    """Copy a spectrum with the probability of its class set.

    Returns
    -------
    spectrum : `StellarSpectrum`
        The copy.
    """
    classification = spectrum.classification.model_copy(update={"class_probability": probability})
    return spectrum.model_copy(update={"classification": classification})


def test_class_probability_comes_from_the_best_spectrum(
    catalog: StellarCatalog, make_spectrum: Callable[..., Any]
) -> None:
    """The probability is the one of the spectrum that gives the class."""
    star = catalog.get("HD G")
    weak = _with_probability(
        make_spectrum(target_id="M 13", spectral_type="K1", signal_to_noise=5.0, job_id="job-weak"), 0.2
    )
    strong = _with_probability(
        make_spectrum(target_id="M 13", filter_name="Luminance", spectral_type="G2", signal_to_noise=80.0),
        0.9,
    )
    catalog.update(star, spectra=[weak, strong])
    summary = catalog.query(text="HD G").items[0]
    assert summary.spectral_class == "G"
    assert summary.class_probability == pytest.approx(0.9)
    # A listing by class gives the same value to each star in the page.
    assert catalog.query(spectral_class="G", limit=1).items[0].class_probability == pytest.approx(0.9)


def test_class_probability_is_none_without_a_classified_spectrum(catalog: StellarCatalog) -> None:
    """A star with no spectrum, or a spectrum with no probability, has none."""
    assert catalog.query(text="HD NONE").items[0].class_probability is None
    # The fixture's spectra carry a type but no probability.
    assert catalog.query(text="HD A").items[0].class_probability is None
