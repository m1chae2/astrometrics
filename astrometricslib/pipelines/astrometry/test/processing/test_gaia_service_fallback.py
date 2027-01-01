"""Purpose: Tests for the order of Gaia services, with one try of each.

Description: On 2026-10-10 the ESA Gaia archive timed out on the pipeline's
G < 18 query for M 13 while VizieR returned the same stars in 10 s, and every
remote lookup of 22 of 23 targets had failed. Each Gaia sky tile is asked of
the ESA archive first and VizieR second
(`gaia_tile_queries.make_gaia_tile_fetcher`), once each and at one depth; a
service that fails is not asked again in the run. These tests check that
order, how a run counts failures and notes a silent service, and that
VizieR's columns are mapped to the archive's. They use fake services, so no
network is needed.
"""

import sys
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from astropy.table import Table

from astrometricslib._internal.drivers import gaia_cone_driver, outside_services
from astrometricslib._internal.drivers.gaia_cone_driver import (
    query_gaia_cone_vizier as real_query_gaia_cone_vizier,
)
from astrometricslib._internal.drivers.gaia_cone_driver import (
    query_gaia_tile_esa as real_query_gaia_tile_esa,
)
from astrometricslib._internal.drivers.outside_services import ServicePausedError
from astrometricslib.foundation.config import get_configuration
from astrometricslib.foundation.errors import ExternalServiceError
from astrometricslib.foundation.service_run import service_run, silent_services
from astrometricslib.pipelines.astrometry.processing import gaia_field_stars, gaia_tile_queries

CENTRE_RA_DEG = 250.445
CENTRE_DEC_DEG = 36.157
TILE = 12345


def _stars(count: int = 5) -> Table:
    """Build a small Gaia table in the driver's column layout.

    Parameters
    ----------
    count : `int`, optional
        How many stars.

    Returns
    -------
    table : `astropy.table.Table`
        Stars near the test field, brightest first.
    """
    return Table(
        [
            [str(index) for index in range(count)],
            CENTRE_RA_DEG + np.arange(count) * 1e-3,
            np.full(count, CENTRE_DEC_DEG),
            np.linspace(10.0, 14.0, count),
            [f"Gaia DR3 {index}" for index in range(count)],
            np.zeros(count),
            np.zeros(count),
        ],
        names=gaia_cone_driver.GAIA_CONE_COLUMNS,
    )


@pytest.fixture
def services(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    """Replace both Gaia services with fakes that a test can steer.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Used to replace the two driver functions.

    Yields
    ------
    state : `dict`
        ``calls`` collects ``(service, magnitude)`` for each request;
        ``answers`` maps ``(service, magnitude)`` to a table, and a request
        with no answer fails with a connection error.
    """
    state: dict[str, Any] = {"calls": [], "answers": {}}

    def answer(service: str, magnitude: float) -> Table:
        """Record the request and return its answer or fail.

        Parameters
        ----------
        service : `str`
            ``"vizier"`` or ``"esa"``.
        magnitude : `float`
            The magnitude limit asked for.

        Returns
        -------
        table : `astropy.table.Table`
            The steered answer.

        Raises
        ------
        ConnectionError
            When the test set no answer for this request.
        """
        state["calls"].append((service, magnitude))
        if (service, magnitude) not in state["answers"]:
            raise ConnectionError(f"{service} is down")
        return state["answers"][service, magnitude].copy()

    monkeypatch.setattr(
        gaia_cone_driver,
        "query_gaia_tile_vizier",
        lambda level, tile, have, magnitude, row_limit, timeout: answer("vizier", magnitude),
    )
    monkeypatch.setattr(
        gaia_cone_driver,
        "query_gaia_tile_esa",
        lambda level, tile, have, magnitude, row_limit: answer("esa", magnitude),
    )
    gaia_tile_queries.reset_gaia_circuit_breaker()
    gaia_tile_queries.reset_gaia_query_statistics()
    yield state
    gaia_tile_queries.reset_gaia_circuit_breaker()
    gaia_tile_queries.reset_gaia_query_statistics()


def _fetch() -> gaia_cone_driver.TileFetch | None:
    """Ask for the test tile at G < 18, as the star identifier does.

    Returns
    -------
    answer : `TileFetch` or `None`
        The answer, or `None` when every service failed or no fetcher was
        given.
    """
    fetch, _ = gaia_tile_queries.make_gaia_tile_fetcher()
    if fetch is None:
        return None
    try:
        return fetch(7, TILE, 0.0, 18.0)
    except ExternalServiceError:
        return None


def test_the_archive_answers_first_and_vizier_is_not_asked(services: dict[str, Any]) -> None:
    """An ESA answer at full depth ends the search."""
    services["answers"]["esa", 18.0] = _stars()

    table = _fetch()

    assert table is not None
    assert services["calls"] == [("esa", 18.0)]
    assert table.service == "ESA Gaia archive"
    assert table.complete_to_g == pytest.approx(18.0)


def test_vizier_answers_when_the_archive_fails_and_no_failure_counts(services: dict[str, Any]) -> None:
    """VizieR is second choice; an ESA failure alone does not count."""
    services["answers"]["vizier", 18.0] = _stars()

    table = _fetch()

    assert table is not None
    assert services["calls"] == [("esa", 18.0), ("vizier", 18.0)]
    assert table.service == "VizieR"
    assert table.complete_to_g == pytest.approx(18.0)
    statistics = gaia_tile_queries.get_gaia_query_statistics()
    assert statistics["failed"] == 0
    assert not statistics["circuit_breaker_tripped"]


def test_every_failure_gives_none_and_counts_once(services: dict[str, Any]) -> None:
    """When every attempt fails, the answer is None and one failure counts."""
    table = _fetch()

    assert table is None
    assert services["calls"] == [("esa", 18.0), ("vizier", 18.0)]
    statistics = gaia_tile_queries.get_gaia_query_statistics()
    assert statistics["attempted"] == 1
    assert statistics["failed"] == 1


def test_a_gateway_pause_is_noted_for_the_run(services: dict[str, Any]) -> None:
    """A tile that fails because Gaia is paused sets the run's flag, once."""
    paused = ServicePausedError("ESA Gaia archive is paused")
    failure = ExternalServiceError("Gaia tile 1 failed on every service")
    failure.__cause__ = paused

    gaia_tile_queries._record_gaia_failure(failure)

    statistics = gaia_tile_queries.get_gaia_query_statistics()
    assert statistics["circuit_breaker_tripped"]
    assert statistics["failed"] == 1
    fetch, reason = gaia_tile_queries.make_gaia_tile_fetcher()
    assert fetch is None
    assert "not asked again" in reason


def test_an_ordinary_failure_does_not_set_the_pause_flag(services: dict[str, Any]) -> None:
    """A failure that is not a gateway pause only counts as a failure."""
    gaia_tile_queries._record_gaia_failure(ExternalServiceError("esa is down"))

    statistics = gaia_tile_queries.get_gaia_query_statistics()
    assert statistics["failed"] == 1
    assert not statistics["circuit_breaker_tripped"]


def test_vizier_columns_are_mapped_to_the_archive_names(monkeypatch: pytest.MonkeyPatch) -> None:
    """VizieR's column names are mapped to the Gaia archive's."""
    vizier_table = Table({
        "Source": [1327870404636047872],
        "RA_ICRS": [249.13192832082],
        "DE_ICRS": [36.03980821366],
        "Gmag": [9.5],
        "pmRA": np.ma.masked_array([0.0], mask=[True]),
        "pmDE": [-27.855],
    })

    class FakeVizier:
        """Stands in for astroquery's Vizier and returns one row."""

        def __init__(self, **keywords: object) -> None:
            """Keep the options, as the real client does.

            Parameters
            ----------
            **keywords
                The client options.
            """
            self.keywords = keywords

        def query_region(self, *_arguments: object, **_keywords: object) -> list[Table]:
            """Return the one-row table.

            Returns
            -------
            tables : `list` [`astropy.table.Table`]
                One table per catalog.
            """
            return [vizier_table]

    # Another test may have replaced astroquery itself, so the fake is
    # registered as the module the driver imports.
    monkeypatch.setitem(sys.modules, "astroquery.vizier", SimpleNamespace(Vizier=FakeVizier))

    # The real function, imported before the test suite's fixtures replace it.
    table = real_query_gaia_cone_vizier(CENTRE_RA_DEG, CENTRE_DEC_DEG, 0.3, 18.0, 10, 30)

    assert list(table.colnames) == list(gaia_cone_driver.GAIA_CONE_COLUMNS)
    assert table["source_id"][0] == "1327870404636047872"
    assert table["designation"][0] == "Gaia DR3 1327870404636047872"
    assert table["ra"][0] == pytest.approx(249.13192832082)
    assert table["phot_g_mean_mag"][0] == pytest.approx(9.5)
    assert np.isnan(table["pmra"][0])
    assert table["pmdec"][0] == pytest.approx(-27.855)


def test_once_both_services_failed_the_rest_are_not_asked(services: dict[str, Any]) -> None:
    """With both silent in the run, further tiles fail with no request."""
    fetch, _ = gaia_tile_queries.make_gaia_tile_fetcher()
    assert fetch is not None

    with service_run():
        silent = silent_services()
        assert silent is not None
        silent.update({outside_services.ESA_GAIA.name, outside_services.VIZIER.name})
        for _ in range(20):
            with pytest.raises(ExternalServiceError, match="Not asked"):
                fetch(7, TILE, 0.0, 18.0)

    assert services["calls"] == []
    statistics = gaia_tile_queries.get_gaia_query_statistics()
    assert statistics["failed"] == 20
    assert statistics["circuit_breaker_tripped"]


def test_one_silent_service_leaves_the_other_to_be_asked(services: dict[str, Any]) -> None:
    """The archive being silent does not stop VizieR."""
    services["answers"]["vizier", 18.0] = _stars()
    with service_run():
        silent = silent_services()
        assert silent is not None
        silent.add(outside_services.ESA_GAIA.name)
        assert _fetch() is not None

    assert ("vizier", 18.0) in services["calls"]


class _Unreachable:
    """A VizieR client and Gaia archive that record a request and fail."""

    def __init__(self, sent: list[str]) -> None:
        """Keep the list the requests are added to."""
        self.sent = sent

    def vizier(self, **_options: object) -> SimpleNamespace:
        """Build a VizieR client whose questions fail.

        Returns
        -------
        client : `types.SimpleNamespace`
            With ``query_region``.
        """
        return SimpleNamespace(query_region=lambda *_a, **_k: self._fail("VizieR"))

    def launch_job(self, _query: str, **_keywords: object) -> None:
        """Fail an archive query."""
        self._fail("ESA")

    def _fail(self, name: str) -> None:
        """Record the request and fail as a dropped connection does.

        Raises
        ------
        ConnectionError
            Always.
        """
        self.sent.append(name)
        raise ConnectionError(f"{name} is down")


def test_a_run_over_many_tiles_sends_one_request_to_each_service(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Through the real gate: one try each, one line each, and one count."""
    sent: list[str] = []
    fake = _Unreachable(sent)
    monkeypatch.setitem(sys.modules, "astroquery.vizier", SimpleNamespace(Vizier=fake.vizier))
    monkeypatch.setitem(
        sys.modules, "astroquery.gaia", SimpleNamespace(Gaia=SimpleNamespace(launch_job=fake.launch_job))
    )
    monkeypatch.setattr(gaia_cone_driver, "query_gaia_cone_vizier", real_query_gaia_cone_vizier)
    monkeypatch.setattr(gaia_cone_driver, "query_gaia_tile_esa", real_query_gaia_tile_esa)
    gaia_tile_queries.reset_gaia_query_statistics()
    fetch, _ = gaia_tile_queries.make_gaia_tile_fetcher()
    assert fetch is not None

    with caplog.at_level("WARNING"):
        tiles = [TILE, TILE + 1, TILE + 2]
        failed, _ = gaia_field_stars.fill_field_tiles(get_configuration(), tiles, 18.0, fetch)

    assert sent == ["ESA", "VizieR"]
    assert failed == [TILE, TILE + 1, TILE + 2]
    messages = [record.getMessage() for record in caplog.records]
    assert len([text for text in messages if "not asked again in this run" in text]) == 2
    assert len([text for text in messages if "3 Gaia tile(s) could not be downloaded" in text]) == 1
    gaia_tile_queries.reset_gaia_query_statistics()
