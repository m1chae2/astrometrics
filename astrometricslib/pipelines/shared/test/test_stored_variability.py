"""Purpose: Tests for filling a star's catalog variability from stored answers.

Description: A stored SIMBAD row is the star when it lies within the
variable-star match radius (`variable_star_catalogs.MATCH_RADIUS_ARCSEC`),
which follows the run's plate scale. The answers of SIMBAD, VSX and Gaia DR3
go into the star's catalog values (``catalog.object_types`` and
``catalog.variability``); a star no catalog named has nowhere to hold them.
These tests use stand-ins for the stored answers, so no network is needed.
"""

import sys
from types import SimpleNamespace
from typing import Any

import astropy.units as u
import pytest
from astropy.coordinates import SkyCoord
from astropy.table import Table
from astroquery.exceptions import RemoteServiceError

from astrometricslib.foundation.parameter_context import parameter_context, record_basis
from astrometricslib.foundation.run_bases import REFERENCE_SETUP_BASES
from astrometricslib.models.catalog_values import CatalogValues, CatalogVariability, VsxEntry
from astrometricslib.models.known_variability import NOT_IN_VSX, KnownVariability
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.tuned_parameter import RunBasis
from astrometricslib.pipelines.shared import stored_variability
from astrometricslib.pipelines.shared.stored_variability import (
    catalog_variability_from_answers,
    count_listed_by_source,
    fill_known_variability,
)

# A stored SIMBAD row 4 arcseconds north of the star.
STAR_RA, STAR_DEC = 30.0, 40.0
ROW_OFFSET_ARCSEC = 4.0


class _StoredSimbad:
    """Stand in for the SIMBAD driver's stored answers."""

    def stored_region(self, *_args: Any, **_kwargs: Any) -> Table:
        """Give one stored row of an eclipsing binary, 4 arcseconds away.

        Returns
        -------
        table : `astropy.table.Table`
            The row.
        """
        return Table({"ra": [STAR_RA], "dec": [STAR_DEC + ROW_OFFSET_ARCSEC / 3600.0], "otypes": ["EB*|*"]})


def _star(
    *,
    with_catalog: bool = True,
    gaia_source_id: int | None = None,
    variability: CatalogVariability | None = None,
    object_types: list[str] | None = None,
) -> StellarObject:
    """Build a star at the test position.

    Parameters
    ----------
    with_catalog : `bool`, optional
        Give the star catalog values.
    gaia_source_id : `int`, optional
        The catalog's Gaia number.
    variability : `CatalogVariability`, optional
        What the catalog already says.
    object_types : `list` [`str`], optional
        The catalog's SIMBAD object types.

    Returns
    -------
    star : `StellarObject`
        The star.
    """
    sky = SkyCoord(STAR_RA * u.deg, STAR_DEC * u.deg)
    catalog = (
        CatalogValues(
            source="SIMBAD",
            job_id="job",
            sky=sky,
            object_types=object_types or [],
            gaia_source_id=gaia_source_id,
            variability=variability,
        )
        if with_catalog
        else None
    )
    return StellarObject(id="Star", name="Star", sky=sky, catalog=catalog)


def _filled_types() -> list[str]:
    """Fill one star from the stored answers and give its SIMBAD types.

    Returns
    -------
    types : `list` [`str`]
        The types the star got; empty when the row was not taken as the star.
    """
    star = _star()
    fill_known_variability([star], _StoredSimbad())
    return star.catalog.object_types


def test_the_stored_simbad_match_follows_the_plate_scale(monkeypatch: Any) -> None:
    """The row is too far at the reference scale and the star at twice it."""
    monkeypatch.setattr(stored_variability, "_fill_vsx_and_gaia", lambda *_args: None)
    with parameter_context():
        assert _filled_types() == []
        record_basis(
            RunBasis.PLATE_SCALE_ARCSEC_PER_PX,
            2.0 * REFERENCE_SETUP_BASES[RunBasis.PLATE_SCALE_ARCSEC_PER_PX],
        )
        assert _filled_types() == ["EB*", "*"]


def test_the_simbad_types_give_the_catalog_verdict(monkeypatch: Any) -> None:
    """A stored eclipsing-binary type makes the star a known variable."""
    monkeypatch.setattr(stored_variability, "_fill_vsx_and_gaia", lambda *_args: None)
    star = _star()
    with parameter_context():
        record_basis(
            RunBasis.PLATE_SCALE_ARCSEC_PER_PX,
            2.0 * REFERENCE_SETUP_BASES[RunBasis.PLATE_SCALE_ARCSEC_PER_PX],
        )
        report = fill_known_variability([star], _StoredSimbad())

    assert report.filled["SIMBAD"] == 1
    assert star.catalog.variability.verdict is KnownVariability.KNOWN_VARIABLE
    assert star.catalog.variability.catalogs == ["SIMBAD"]


def test_a_star_with_no_catalog_values_is_skipped(monkeypatch: Any) -> None:
    """Nothing is read for a star that no catalog named."""
    monkeypatch.setattr(stored_variability, "_fill_vsx_and_gaia", lambda *_args: None)
    star = _star(with_catalog=False)
    with parameter_context():
        record_basis(
            RunBasis.PLATE_SCALE_ARCSEC_PER_PX,
            2.0 * REFERENCE_SETUP_BASES[RunBasis.PLATE_SCALE_ARCSEC_PER_PX],
        )
        report = fill_known_variability([star], _StoredSimbad())

    assert star.catalog is None
    assert not report.filled


def test_vsx_and_gaia_answers_go_into_the_catalog_variability(monkeypatch: Any) -> None:
    """A VSX type and a Gaia flag join the verdict; both catalogs are named."""
    monkeypatch.setattr(stored_variability, "look_up_vsx", lambda _positions: None)
    monkeypatch.setattr(
        stored_variability, "vsx_types_from_matches", lambda ids, _m: dict.fromkeys(ids, "EA")
    )
    monkeypatch.setattr(stored_variability, "look_up_gaia_classes", lambda _positions: {777: "ECL"})
    monkeypatch.setattr(
        stored_variability,
        "gaia_flags_from_classes",
        lambda numbers, _classes: dict.fromkeys(numbers, "VARIABLE"),
    )
    star = _star(gaia_source_id=777)

    report = fill_known_variability([star])

    assert report.filled["VSX"] == 1
    assert report.filled["Gaia DR3"] == 1
    variability = star.catalog.variability
    assert variability.verdict is KnownVariability.KNOWN_VARIABLE
    assert variability.catalogs == ["Gaia DR3", "VSX"]
    assert variability.gaia_flag == "VARIABLE"
    assert variability.vsx == VsxEntry(type="EA")


def test_a_star_vsx_does_not_list_is_marked_asked_with_no_entry(monkeypatch: Any) -> None:
    """VSX not listing the star leaves no entry but names VSX as asked."""
    monkeypatch.setattr(stored_variability, "look_up_vsx", lambda _positions: None)
    monkeypatch.setattr(
        stored_variability, "vsx_types_from_matches", lambda ids, _m: dict.fromkeys(ids, NOT_IN_VSX)
    )
    star = _star()

    fill_known_variability([star])

    variability = star.catalog.variability
    assert variability.verdict is KnownVariability.NOT_LISTED
    assert variability.catalogs == ["VSX"]
    assert variability.vsx is None
    # A second pass does not ask VSX again.
    monkeypatch.setattr(stored_variability, "look_up_vsx", pytest.fail)
    assert fill_known_variability([star]).filled["VSX"] == 0


def test_an_answer_a_star_already_has_is_kept(monkeypatch: Any) -> None:
    """A Gaia flag already on the record is not asked for again."""
    monkeypatch.setattr(stored_variability, "look_up_vsx", lambda _positions: None)
    monkeypatch.setattr(
        stored_variability, "vsx_types_from_matches", lambda ids, _m: dict.fromkeys(ids, NOT_IN_VSX)
    )
    monkeypatch.setattr(stored_variability, "look_up_gaia_classes", pytest.fail)
    star = _star(
        gaia_source_id=5,
        variability=CatalogVariability(
            verdict=KnownVariability.NOT_LISTED, catalogs=["Gaia DR3"], gaia_flag="CONSTANT"
        ),
    )

    fill_known_variability([star])

    assert star.catalog.variability.gaia_flag == "CONSTANT"
    assert star.catalog.variability.catalogs == ["Gaia DR3", "VSX"]


def test_the_counts_come_from_the_catalog_values() -> None:
    """Each catalog's listed stars are counted; no catalog counts for none."""
    eclipsing = _star(object_types=["EB*"])
    vsx_only = _star(
        variability=CatalogVariability(
            verdict=KnownVariability.KNOWN_VARIABLE, catalogs=["VSX"], vsx=VsxEntry(type="DCEP")
        )
    )
    constant = _star(object_types=["*"])
    unnamed = _star(with_catalog=False)

    counts = count_listed_by_source([eclipsing, vsx_only, constant, unnamed])

    assert counts == {"SIMBAD": 1, "VSX": 1, "Gaia DR3": 0, "any": 2}


def test_the_catalog_variability_is_none_until_a_catalog_is_asked() -> None:
    """With no answer from any catalog there is nothing to say."""
    assert catalog_variability_from_answers([], None, None) is None
    assert catalog_variability_from_answers(["*"], None, None).verdict is KnownVariability.NOT_LISTED


def test_an_unreachable_vsx_leaves_the_answer_unknown_and_the_fill_returns(
    monkeypatch: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """A VSX lookup that fails with astroquery's service error is a status.

    The VSX answer stays blank, the Gaia answer is still filled, the report
    names VSX as unreached, and the log line is a warning, not an error.
    """

    def unreachable(_positions: Table) -> None:
        """Fail as VizieR does when the Harvard mirror is down.

        Raises
        ------
        RemoteServiceError
            Always.
        """
        raise RemoteServiceError("The database is not currently reachable")

    monkeypatch.setattr(stored_variability, "look_up_vsx", unreachable)
    monkeypatch.setattr(stored_variability, "look_up_gaia_classes", lambda _positions: {777: "ECL"})
    monkeypatch.setattr(
        stored_variability,
        "gaia_flags_from_classes",
        lambda numbers, _classes: dict.fromkeys(numbers, "VARIABLE"),
    )
    star = _star(gaia_source_id=777)

    with caplog.at_level("WARNING"):
        report = fill_known_variability([star])

    assert report.filled["VSX"] == 0
    assert report.filled["Gaia DR3"] == 1
    assert len(report.unreached) == 1
    assert "VSX" in report.unreached[0]
    assert star.catalog.variability.catalogs == ["Gaia DR3"]
    assert [record.levelname for record in caplog.records] == ["WARNING"]


class _RecordingVizier:
    """A stand-in for astroquery's ``Vizier`` that records each client built.

    Attributes
    ----------
    built : `int`
        How many clients were built, one per request sent.
    """

    built = 0

    def __init__(self, **_options: Any) -> None:
        """Count the client.

        Parameters
        ----------
        **_options : `Any`
            The client options; not used.
        """
        _RecordingVizier.built += 1

    def query_region(self, *_args: Any, **_kwargs: Any) -> list:
        """Answer with no tables.

        Returns
        -------
        tables : `list`
            Empty.
        """
        return []


def test_a_spent_vizier_budget_sends_nothing_and_the_fill_returns(
    monkeypatch: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """With the run's VizieR time used up, the fill asks VizieR nothing.

    VSX and Gaia variability are both left blank and listed as unreached, a
    warning says why, and the fill returns so the run goes on.
    """
    from astrometricslib._internal.drivers import outside_services

    _RecordingVizier.built = 0
    monkeypatch.setitem(sys.modules, "astroquery.vizier", SimpleNamespace(Vizier=_RecordingVizier))
    star = _star(gaia_source_id=777)

    with (
        caplog.at_level("WARNING"),
        outside_services.service_time_budget(outside_services.VIZIER, 0.0),
        stored_variability.vizier_time_budget(),
    ):
        report = fill_known_variability([star])

    assert _RecordingVizier.built == 0
    assert report.filled["VSX"] == 0
    assert report.filled["Gaia DR3"] == 0
    assert [line.split()[0] for line in report.unreached] == ["VSX", "Gaia"]
    assert star.catalog.variability is None
    assert any("used up the 0 s" in record.getMessage() for record in caplog.records)


def test_the_vizier_budget_gives_the_tuned_time() -> None:
    """The block opens a VizieR budget of `VIZIER_TIME_BUDGET_SECONDS`."""
    from astrometricslib._internal.drivers import outside_services

    assert outside_services.budget_seconds_left(outside_services.VIZIER) is None
    with stored_variability.vizier_time_budget():
        assert outside_services.budget_seconds_left(outside_services.VIZIER) == pytest.approx(
            stored_variability.VIZIER_TIME_BUDGET_SECONDS.default
        )
    assert outside_services.budget_seconds_left(outside_services.VIZIER) is None
