"""Purpose: Unit tests for the StellarCatalog high-level interface.

Description: Checks every public method of `Astrometrics.stars` against a
real temporary database: reading stars with and without their light curves,
the query filters and paging, the counts, creating, updating and deleting
stars, the period searches, and the old names that are gone.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import astropy.units as u
import pytest
from astropy.coordinates import SkyCoord
from pytest_mock import MockerFixture

from astrometricslib.api.stars import StellarCatalog
from astrometricslib.api.test.star_library_support import (
    GRATING_FILTER,
    SETUP_ID,
    catalog_values,
    make_catalog,
    measured_star,
    save_stars,
)
from astrometricslib.foundation.errors import InvalidArgumentError, NotFoundError
from astrometricslib.models.known_variability import KnownVariability
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.target import Target


def _one_star_catalog(tmp_path: Path, make_light_curve: Callable[..., Any], points: int) -> StellarCatalog:
    """Build a real catalog holding one star with a light curve.

    Returns
    -------
    catalog : `StellarCatalog`
        A catalog holding ``Gaia DR3 1`` with ``points`` measurements.
    """
    catalog = make_catalog(tmp_path)
    save_stars(catalog, [measured_star(make_light_curve, "Gaia DR3 1", 10.0, 10.0, points=points)])
    return catalog


@pytest.fixture
def three_star_catalog(
    tmp_path: Path,
    mocker: MockerFixture,
    make_light_curve: Callable[..., Any],
    make_spectrum: Callable[..., Any],
) -> StellarCatalog:
    """Build a real catalog that raises if anything reads every star.

    Loading every star costs gigabytes on a real library, so no method may
    read the whole table. Vega's catalog says A0V, while our own spectrum
    says B9, so the class filter shows it follows our measurement.

    Returns
    -------
    catalog : `StellarCatalog`
        A three-star catalog whose whole-table read is booby-trapped.
    """
    catalog = make_catalog(tmp_path, ["M 1", "M 13", "Vega"])
    spectrum = make_spectrum(
        target_id="Vega", configuration_id=SETUP_ID, filter_name=GRATING_FILTER, spectral_type="B9"
    )
    save_stars(
        catalog,
        [
            measured_star(
                make_light_curve,
                "* alf Lyr",
                279.2347,
                38.7837,
                name="Vega",
                target_ids=["Vega"],
                points=12,
                spectra=[spectrum],
                catalog=catalog_values(
                    279.2347,
                    38.7837,
                    magnitude=0.03,
                    spectral_type="A0V",
                    object_types=("V*", "*"),
                    verdict=KnownVariability.KNOWN_VARIABLE,
                ),
            ),
            measured_star(
                make_light_curve,
                "HD 172167",
                279.2350,
                38.7838,
                catalog=catalog_values(
                    279.2350, 38.7838, spectral_type="G2V", verdict=KnownVariability.NOT_LISTED
                ),
            ),
            measured_star(
                make_light_curve,
                "Far Away",
                10.0,
                -20.0,
                target_ids=["M 1", "M 13"],
                catalog=catalog_values(10.0, -20.0, magnitude=9.0),
            ),
        ],
    )
    mocker.patch.object(
        catalog._catalog_access._generic, "get_all", side_effect=AssertionError("read the whole catalog")
    )
    return catalog


class TestGet:
    """`get` reads one star with every part of its record."""

    def test_a_slightly_mistyped_id_still_finds_its_star(self, three_star_catalog: StellarCatalog) -> None:
        """Spaces, underscores and capitals may differ from the stored id."""
        found = three_star_catalog.get("*ALF_lyr")

        assert found is not None
        assert found.id == "* alf Lyr"
        assert three_star_catalog.get("no such star") is None

    def test_get_fills_every_part_and_query_gives_a_summary(self, three_star_catalog: StellarCatalog) -> None:
        """`get` holds every part; `query` gives a short summary."""
        star = three_star_catalog.get("* alf Lyr")
        listed = three_star_catalog.query(text="vega")[0]

        assert len(star.light_curve) == 12
        assert star.spectrum.classification.spectral_type == "B9"
        assert star.catalog.mag == pytest.approx(0.03)
        assert star.sky.ra.deg == pytest.approx(279.2347)
        assert listed.id == star.id
        assert listed.magnitude == pytest.approx(0.03)
        assert listed.spectral_class == "B"
        assert listed.has_photometry
        assert listed.has_spectra
        assert not hasattr(listed, "light_curve")

    def test_required_raises_and_bad_arguments_are_refused(self, three_star_catalog: StellarCatalog) -> None:
        """required=True raises; an unknown part or empty id is refused."""
        with pytest.raises(NotFoundError):
            three_star_catalog.get("Sirius", required=True)
        with pytest.raises(InvalidArgumentError):
            three_star_catalog.get("* alf Lyr", include=["spectra"])
        with pytest.raises(InvalidArgumentError):
            three_star_catalog.get("  ")

    def test_get_spectrum_is_gone(self, three_star_catalog: StellarCatalog) -> None:
        """A spectrum is read from the star, not through a catalog call."""
        assert not hasattr(three_star_catalog, "get_spectrum")
        assert three_star_catalog.get("Far Away").spectrum is None


class TestQuery:
    """`query` returns a page of star summaries for any mix of filters."""

    def test_every_star_by_default_in_id_order(self, three_star_catalog: StellarCatalog) -> None:
        """With no filter and no limit, every star comes back."""
        page = three_star_catalog.query()

        assert [star.id for star in page] == ["* alf Lyr", "Far Away", "HD 172167"]
        assert page.total == 3
        assert page.next_offset is None
        assert page[0].has_photometry

    def test_limit_and_offset_page_the_matches(self, three_star_catalog: StellarCatalog) -> None:
        """A limit cuts the page and says where the next one starts."""
        first = three_star_catalog.query(limit=2)
        rest = three_star_catalog.query(limit=2, offset=first.next_offset)

        assert [star.id for star in first] == ["* alf Lyr", "Far Away"]
        assert first.next_offset == 2
        assert [star.id for star in rest] == ["HD 172167"]
        with pytest.raises(InvalidArgumentError):
            three_star_catalog.query(limit=-1)
        assert three_star_catalog.query(limit=0).total == 3

    def test_target_filter_uses_exact_membership(self, three_star_catalog: StellarCatalog) -> None:
        """The target "M 1" does not pick up a star only in "M 13"."""
        catalog = three_star_catalog

        assert [star.id for star in catalog.query(target=Target(id="M 1"))] == ["Far Away"]
        assert [star.id for star in catalog.query(target=Target(id="M 13"))] == ["Far Away", "HD 172167"]
        with pytest.raises(InvalidArgumentError):
            catalog.query(target="M 13")

    def test_region_text_class_and_variable_filters(self, three_star_catalog: StellarCatalog) -> None:
        """A circle, a text, a class and the variable flag narrow the list."""
        catalog = three_star_catalog

        center = SkyCoord(279.2347 * u.deg, 38.7837 * u.deg)
        in_region = catalog.query(near=center, radius=0.05 * u.deg)
        assert [star.id for star in in_region] == ["* alf Lyr", "HD 172167"]
        assert [star.id for star in catalog.query(text="vega")] == ["* alf Lyr"]
        # The class is the letter of our own spectrum's type (B9), not the
        # catalog's (A0V); a star with no spectrum has no class.
        assert [star.id for star in catalog.query(spectral_class="B")] == ["* alf Lyr"]
        assert catalog.query(spectral_class="A").total == 0
        assert catalog.query(spectral_class="G").total == 0
        # The variable flag is our own period or dip finding, not the
        # catalogs' answer (the catalog lists Vega as variable).
        assert catalog.query(variable=True).total == 0
        assert catalog.query(variable=False).total == 3
        # The magnitude bound is the catalog's magnitude.
        assert [star.id for star in catalog.query(magnitude_max=5.0)] == ["* alf Lyr"]
        assert [star.id for star in catalog.query(has_spectra=True)] == ["* alf Lyr"]
        with pytest.raises(InvalidArgumentError):
            catalog.query(near=center)
        with pytest.raises(InvalidArgumentError):
            catalog.query(spectral_class="X")

    def test_useful_order_puts_spectra_first(self, three_star_catalog: StellarCatalog) -> None:
        """The useful order puts spectra first; an unknown order is refused."""
        assert three_star_catalog.query(order_by="useful")[0].id == "* alf Lyr"
        with pytest.raises(InvalidArgumentError):
            three_star_catalog.query(order_by="brightness")


class TestCounts:
    """The counts read only the indexed columns."""

    def test_counts_by_class_and_by_target(self, three_star_catalog: StellarCatalog) -> None:
        """Each class and each target is counted once per star."""
        catalog = three_star_catalog

        classes = {entry.spectral_class: entry.count for entry in catalog.count_by_class()}
        vega = {
            entry.spectral_class: entry.count for entry in catalog.count_by_class(target=Target(id="Vega"))
        }
        m13 = {
            entry.spectral_class: entry.count for entry in catalog.count_by_class(target=Target(id="M 13"))
        }
        targets = {entry.target_id: entry.star_count for entry in catalog.count_by_target()}

        # Only our own classified spectrum gives a class.
        assert classes == {"B": 1}
        assert vega == {"B": 1}
        assert m13 == {}
        assert targets == {"M 1": 1, "M 13": 2, "Vega": 1}

    def test_statistics_count_the_whole_catalog(self, three_star_catalog: StellarCatalog) -> None:
        """The statistics count every star and the share with each fact."""
        statistics = three_star_catalog.get_statistics()

        assert statistics.total_objects == 3
        assert statistics.with_spectral_type == 1
        assert statistics.with_magnitude == 2
        assert statistics.spectral_coverage_pct == pytest.approx(33.33)


class TestEdits:
    """`create`, `update` and `delete` change the catalog."""

    def test_update_changes_the_stored_record_and_keeps_its_parts(
        self, three_star_catalog: StellarCatalog
    ) -> None:
        """The stored record changes, so no light curve or spectrum is lost."""
        catalog = three_star_catalog
        listed = catalog.query(text="vega")[0]

        updated = catalog.update(listed, name="Vega A")

        assert updated.name == "Vega A"
        assert len(updated.light_curve) == 12
        assert len(updated.spectra) == 1
        assert listed.name == "Vega"
        assert catalog.get("* alf Lyr").name == "Vega A"
        assert len(catalog.get("* alf Lyr").light_curve) == 12

    def test_update_refuses_unknown_fields_and_missing_stars(
        self, three_star_catalog: StellarCatalog
    ) -> None:
        """A bad field, the id or a missing star raises; nothing changes."""
        catalog = three_star_catalog
        star = catalog.get("HD 172167")

        with pytest.raises(InvalidArgumentError, match="spectralType"):
            catalog.update(star, spectralType="K0")
        with pytest.raises(InvalidArgumentError):
            catalog.update(star, id="Other")
        with pytest.raises(NotFoundError):
            catalog.update(StellarObject(id="Nowhere"), name="x")
        assert catalog.get("HD 172167").name == "HD 172167"

    def test_delete_removes_the_star_and_a_second_delete_raises(
        self, three_star_catalog: StellarCatalog
    ) -> None:
        """A deleted star is gone; deleting it again is a NotFoundError."""
        catalog = three_star_catalog
        star = catalog.get("Far Away")

        assert catalog.delete(star) is None
        assert catalog.get("Far Away") is None
        with pytest.raises(NotFoundError):
            catalog.delete(star)


class TestPeriodicity:
    """`measure_periodicity` saves nothing; `record_periodicity` saves."""

    def test_measure_reads_the_light_curve_and_saves_nothing(
        self, tmp_path: Path, make_light_curve: Callable[..., Any]
    ) -> None:
        """A light star is searched through its stored light curve."""
        catalog = _one_star_catalog(tmp_path, make_light_curve, 20)

        search = catalog.measure_periodicity(catalog.get("Gaia DR3 1"))

        assert search.star_id == "Gaia DR3 1"
        assert search.periodogram is not None
        assert search.transit_candidate is not None
        assert all(record.periodogram is None for record in catalog.get("Gaia DR3 1").variability)

    def test_measure_warns_when_there_are_too_few_points(
        self, tmp_path: Path, make_light_curve: Callable[..., Any]
    ) -> None:
        """Three points run neither search, and the warnings say why."""
        catalog = _one_star_catalog(tmp_path, make_light_curve, 3)

        search = catalog.measure_periodicity(catalog.get("Gaia DR3 1"))

        assert search.periodogram is None
        assert search.transit_candidate is None
        assert len(search.warnings) == 2

    def test_record_saves_the_periodogram(self, tmp_path: Path, make_light_curve: Callable[..., Any]) -> None:
        """The saved star has the period result and keeps its light curve."""
        catalog = _one_star_catalog(tmp_path, make_light_curve, 20)

        saved = catalog.record_periodicity(catalog.get("Gaia DR3 1"))

        assert any(record.periodogram is not None for record in saved.variability)
        stored = catalog.get("Gaia DR3 1")
        assert any(record.periodogram is not None for record in stored.variability)
        assert len(stored.light_curve) == 20
        with pytest.raises(NotFoundError):
            catalog.record_periodicity(StellarObject(id="Nowhere"))


@pytest.mark.parametrize("old_name", ["dataset_version", "find_or_create_by_position", "analyze_periodicity"])
def test_removed_names_are_absent(tmp_path: Path, old_name: str) -> None:
    """Reading a removed method raises a plain `AttributeError`."""
    catalog = make_catalog(tmp_path)

    with pytest.raises(AttributeError):
        getattr(catalog, old_name)
