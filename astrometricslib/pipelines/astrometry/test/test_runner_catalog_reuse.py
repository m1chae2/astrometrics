"""Tests that the stack naming step reuses the astrometry run's catalog data.

An astrometry run loads the Gaia stars of the image's tiles and asks SIMBAD
for the stars of its field. The naming step that ends the run takes that Gaia
field as it is, and takes the SIMBAD answer when its circle holds the circle
the names need. When the run's SIMBAD question failed, or the run's SIMBAD
time ran out, the naming does not ask again. The run's variability fill
works inside one VizieR time limit. These tests count the Gaia loads and the
SIMBAD queries with stand-ins, so no network is needed.
"""

from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.table import Column, MaskedColumn, Table

from astrometricslib._internal.drivers import outside_services
from astrometricslib._internal.drivers.astroquery_simbad_driver import AstroquerySimbadDriver
from astrometricslib._internal.drivers.driver_set import Drivers
from astrometricslib._internal.drivers.fits_access import read_header
from astrometricslib.foundation.errors import ExternalServiceError
from astrometricslib.models.quality.detections import StarDetection
from astrometricslib.models.quality.image_measurements import FoundStars
from astrometricslib.pipelines.astrometry.processing import (
    gaia_field_matching,
    simbad_matching,
    stack_identification,
)
from astrometricslib.pipelines.astrometry.processing.gaia_field_stars import FieldGaiaStars
from astrometricslib.pipelines.astrometry.processing.star_identifier import StarIdentifier
from astrometricslib.pipelines.astrometry.test.processing.test_stack_identification import (
    SIZE,
    _sky,
    _stack,
    _wcs,
)


class CountingSimbad:
    """A SIMBAD stand-in that counts its region queries and gives one star."""

    def __init__(self) -> None:
        """Start with no queries and the one star at pixel (50, 50)."""
        self.radii: list[str] = []
        self.tap_queries: list[str] = []
        ra, dec = _sky(50, 50)
        self.table = Table({
            "main_id": Column(["* alf Lyr"], dtype=object),
            "ids": Column(["NAME Vega|* alf Lyr|Gaia DR3 11"], dtype=object),
            "sp_type": MaskedColumn(["A0Va"], mask=[False], dtype=object),
            "otype": Column(["*"], dtype=object),
            "V": MaskedColumn([0.03], mask=[False]),
            "ra": [ra],
            "dec": [dec],
        })

    def query_tap(self, adql_query: str) -> None:
        """Record a table question and answer that the field has no objects.

        The naming step also looks for the galaxies and nebulae of the field
        (#229); these tests are about the star catalogs, so no object is
        listed.

        Parameters
        ----------
        adql_query : `str`
            The query text, kept.
        """
        self.tap_queries.append(adql_query)

    def query_region(self, coordinates: Any, radius: str, **_keywords: Any) -> Table:
        """Count the query and give the star.

        Parameters
        ----------
        coordinates : `astropy.coordinates.SkyCoord`
            Ignored.
        radius : `str`
            The radius asked, kept.
        **_keywords
            Ignored.

        Returns
        -------
        table : `astropy.table.Table`
            The one star.
        """
        self.radii.append(radius)
        return self.table.copy()


def _gaia_table() -> Table:
    """Build the Gaia stars of the field: one at pixel (50, 50).

    Returns
    -------
    table : `astropy.table.Table`
        The stars.
    """
    ra, dec = _sky(50, 50)
    return Table({
        "source_id": ["11"],
        "ra": [ra],
        "dec": [dec],
        "phot_g_mean_mag": [12.0],
        "DESIGNATION": ["Gaia DR3 11"],
        "pmra": [0.0],
        "pmdec": [0.0],
    })


def _use_stand_ins(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Replace the Gaia tile loader, the detections and the alias record.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Replaces the functions.

    Returns
    -------
    loads : `list` [`float`]
        The depth of each Gaia field load, so its length is the load count.
    """
    loads: list[float] = []
    table = _gaia_table()
    coords = SkyCoord(ra=table["ra"] * u.deg, dec=table["dec"] * u.deg)

    def count_load(config: Any, tiles: Any, depth: float, fetch: Any, **_keywords: Any) -> FieldGaiaStars:
        """Count one load and give the field.

        Returns
        -------
        field : `FieldGaiaStars`
            The one-star field.
        """
        loads.append(depth)
        return FieldGaiaStars(table=table, coords=coords, depth=depth, tiles=[1], complete_tiles=[1])

    monkeypatch.setattr(gaia_field_matching, "load_field_gaia_stars", count_load)
    monkeypatch.setattr(stack_identification, "load_field_gaia_stars", count_load)
    monkeypatch.setattr(gaia_field_matching, "tiles_under_image", lambda *_a, **_k: [1])
    monkeypatch.setattr(stack_identification, "tiles_under_image", lambda *_a, **_k: [1])
    monkeypatch.setattr(gaia_field_matching, "make_gaia_tile_fetcher", lambda: (None, "test"))
    monkeypatch.setattr(stack_identification, "make_gaia_tile_fetcher", lambda: (None, "test"))
    monkeypatch.setattr(stack_identification, "network_is_offline", lambda: False)
    monkeypatch.setattr(stack_identification, "_record_simbad_aliases", lambda *_a: 0)
    detections = [StarDetection(x=51.0, y=51.0, flux=1000.0)]
    monkeypatch.setattr(
        stack_identification,
        "measure_detections_in_file",
        lambda _path: FoundStars(
            finder="astrometry",
            sky_level=None,
            noise=1.0,
            threshold_sigma=5.0,
            stars=detections,
            star_count=1,
            kernel_fwhm_px=3.0,
        ),
    )
    return loads


def _run_catalog_steps(path: str, simbad: CountingSimbad) -> StarIdentifier:
    """Do the catalog work of an astrometry run on the test stack.

    Four detections sit at the corners of the stack, so the run's SIMBAD
    circle is wide enough for the names.

    Parameters
    ----------
    path : `str`
        The stack.
    simbad : `CountingSimbad`
        The SIMBAD stand-in.

    Returns
    -------
    identifier : `StarIdentifier`
        The run's identifier, holding its Gaia field and SIMBAD answer.
    """
    identifier = StarIdentifier(None, drivers=Drivers(simbad=simbad))
    identifier.use_image_header(read_header(path))
    stars = identifier._build_stellar_objects_from_sources([
        {"x_centroid": float(x), "y_centroid": float(y), "flux": 1000.0}
        for x, y in [(1, 1), (SIZE - 1, SIZE - 1), (1, SIZE - 1), (SIZE - 1, 1)]
    ])
    identifier.identify_stars_with_wcs(stars, _wcs(), SIZE, SIZE)
    return identifier


def test_the_naming_step_reuses_the_runs_gaia_field_and_simbad_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One run, with its naming step, loads Gaia once and asks SIMBAD once."""
    path = _stack(tmp_path)
    loads = _use_stand_ins(monkeypatch)
    simbad = CountingSimbad()
    identifier = _run_catalog_steps(path, simbad)
    assert len(loads) == 1
    assert len(simbad.radii) == 1

    result = stack_identification.identify_stack_stars(
        path, config=None, wcs=_wcs(), wcs_solved_this_run=True, identifier=identifier
    )

    assert len(loads) == 1
    assert len(simbad.radii) == 1
    assert result.simbad_used
    assert result.stars[0].name == "Vega"
    assert result.gaia_tiles_missing == 0


def test_a_run_on_a_stack_asks_for_the_naming_circle_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run on a stack asks for the corners circle, so one query."""
    path = _stack(tmp_path)
    loads = _use_stand_ins(monkeypatch)
    simbad = CountingSimbad()
    identifier = StarIdentifier(None, drivers=Drivers(simbad=simbad))
    identifier.use_image_header(read_header(path))
    stars = identifier._build_stellar_objects_from_sources([
        {"x_centroid": 100.0, "y_centroid": 100.0, "flux": 1000.0}
    ])
    identifier.identify_stars_with_wcs(stars, _wcs(), SIZE, SIZE)
    assert len(simbad.radii) == 1

    result = stack_identification.identify_stack_stars(
        path, config=None, wcs=_wcs(), wcs_solved_this_run=True, identifier=identifier
    )

    assert len(loads) == 1
    assert len(simbad.radii) == 1
    assert result.simbad_used
    assert identifier.simbad_region_answer is not None


def test_naming_alone_still_reads_the_catalogs_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without an identifier, naming loads Gaia once and asks SIMBAD once."""
    path = _stack(tmp_path)
    loads = _use_stand_ins(monkeypatch)
    simbad = CountingSimbad()

    result = stack_identification.identify_stack_stars(
        path, config=None, drivers=Drivers(simbad=simbad), wcs=_wcs(), wcs_solved_this_run=True
    )

    assert len(loads) == 1
    assert len(simbad.radii) == 1
    assert result.simbad_used
    assert result.stars[0].name == "Vega"


def test_the_runner_hands_its_identifier_to_the_naming(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`_name_stack_stars` passes the run's identifier on to the naming."""
    from astrometricslib.models.target import Target
    from astrometricslib.pipelines.astrometry import runner
    from astrometricslib.pipelines.pipeline_base import PipelineRequest

    path = _stack(tmp_path)
    taken: dict[str, Any] = {}

    def fake_identify(_path: str, **keywords: Any) -> SimpleNamespace:
        """Record the call and give a finished result.

        Returns
        -------
        identification : `SimpleNamespace`
            A result with the fields the step reads.
        """
        taken.update(keywords)
        return SimpleNamespace(matched_count=1, simbad_used=True, gaia_tiles_missing=0, notes=[])

    monkeypatch.setattr(stack_identification, "identify_stack_stars", fake_identify)
    context = SimpleNamespace(
        stellar_objects=[], sources_detected=0, wcs=_wcs(), wcs_is_header_fallback=False
    )
    request = PipelineRequest(target=Target(id="Test Target"), catalog_access=None, path=path, options={})
    marker = object()

    outcome = runner._name_stack_stars(path, context, request, marker)

    assert outcome["status"] == "named"
    assert taken["identifier"] is marker


def test_a_single_frame_run_keeps_the_detections_circle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run on a single frame asks only for the circle of its detections."""
    path = _stack(tmp_path, frames=1)
    _use_stand_ins(monkeypatch)
    simbad = CountingSimbad()
    identifier = StarIdentifier(None, drivers=Drivers(simbad=simbad))
    identifier.use_image_header(read_header(path))
    stars = identifier._build_stellar_objects_from_sources([
        {"x_centroid": 100.0, "y_centroid": 100.0, "flux": 1000.0}
    ])

    identifier.identify_stars_with_wcs(stars, _wcs(), SIZE, SIZE)

    assert not identifier.image_is_stack
    assert identifier.simbad_region_answer.radius_deg < 0.01


class FailingSimbad(CountingSimbad):
    """A SIMBAD stand-in whose region question always fails."""

    def query_region(self, coordinates: Any, radius: str, **_keywords: Any) -> Table:
        """Count the query and fail as an unreachable SIMBAD does.

        Parameters
        ----------
        coordinates : `astropy.coordinates.SkyCoord`
            Ignored.
        radius : `str`
            The radius asked, kept.
        **_keywords
            Ignored.

        Raises
        ------
        ExternalServiceError
            Always.
        """
        self.radii.append(radius)
        raise ExternalServiceError("The SIMBAD region search failed.")


def test_a_failed_run_question_is_not_asked_again_by_the_naming(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When the run's SIMBAD question failed, the naming asks SIMBAD nothing.

    The stars are named from Gaia only, with the note that says so.
    """
    path = _stack(tmp_path)
    _use_stand_ins(monkeypatch)
    simbad = FailingSimbad()
    identifier = _run_catalog_steps(path, simbad)
    assert len(simbad.radii) == 1
    assert identifier.simbad_region_failed

    result = stack_identification.identify_stack_stars(
        path, config=None, wcs=_wcs(), wcs_solved_this_run=True, identifier=identifier
    )

    assert len(simbad.radii) == 1
    assert simbad.tap_queries == []
    assert not result.simbad_used
    assert "SIMBAD did not answer, so the names come from Gaia only." in result.notes
    assert result.stars[0].gaia_source_id == "11"


def test_a_new_image_may_ask_simbad_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A failure is kept for one image: the next image's header clears it."""
    path = _stack(tmp_path)
    _use_stand_ins(monkeypatch)
    identifier = _run_catalog_steps(path, FailingSimbad())
    assert identifier.simbad_region_failed

    identifier.use_image_header(read_header(path))

    assert not identifier.simbad_region_failed


class _FakeSimbadClient:
    """An astroquery SIMBAD client stand-in that records each one built."""

    built: ClassVar[list[float]] = []
    regions = 0

    def __init__(self, timeout_seconds: float) -> None:
        """Record the time limit the client was built with.

        Parameters
        ----------
        timeout_seconds : `float`
            The client's time limit.
        """
        _FakeSimbadClient.built.append(timeout_seconds)
        self.server = ""

    def reset_votable_fields(self) -> None:
        """Do nothing."""

    def add_votable_fields(self, *_fields: str) -> None:
        """Do nothing."""

    def query_region(self, *_arguments: Any, **_keywords: Any) -> Table:
        """Answer with the one star of the field.

        Returns
        -------
        table : `astropy.table.Table`
            The star.
        """
        _FakeSimbadClient.regions += 1
        return CountingSimbad().table.copy()

    def query_tap(self, _adql_query: str) -> None:
        """Answer the field-object question with no objects."""


def _use_fake_simbad_client(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Send the gateway's SIMBAD questions to `_FakeSimbadClient`.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Replaces the client builder and the settings the gateway reads.

    Returns
    -------
    built : `list` [`float`]
        The time limit of each client built, one per request.
    """
    from astrometricslib._internal.drivers.outside_services import clients, gateway

    _FakeSimbadClient.built = []
    _FakeSimbadClient.regions = 0
    monkeypatch.setattr(clients, "_build_simbad_client", _FakeSimbadClient)
    monkeypatch.setattr(gateway, "require_online", lambda _service: None)
    monkeypatch.setattr(
        gateway,
        "get_configuration",
        lambda: SimpleNamespace(get_simbad_preferred_server=lambda: "simbad.harvard.edu"),
    )
    return _FakeSimbadClient.built


def test_a_spent_simbad_budget_names_from_gaia_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """With the run's SIMBAD time used up, no request is sent at all.

    Both the run's naming and the stack naming name the star from Gaia, the
    note says SIMBAD did not answer, and a warning says the time ran out.
    """
    path = _stack(tmp_path)
    _use_stand_ins(monkeypatch)
    built = _use_fake_simbad_client(monkeypatch)
    with outside_services.service_time_budget(outside_services.SIMBAD, 0.0):
        identifier = _run_catalog_steps(path, AstroquerySimbadDriver())
        result = stack_identification.identify_stack_stars(
            path, config=None, wcs=_wcs(), wcs_solved_this_run=True, identifier=identifier
        )

    assert built == []
    assert identifier.simbad_region_failed
    assert not result.simbad_used
    assert "SIMBAD did not answer, so the names come from Gaia only." in result.notes
    assert result.stars[0].gaia_source_id == "11"
    assert any("used up the 0 s" in record.getMessage() for record in caplog.records)


def test_simbad_asked_within_the_budget_answers_as_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With time left, one capped request names the star; naming reuses it."""
    path = _stack(tmp_path)
    _use_stand_ins(monkeypatch)
    built = _use_fake_simbad_client(monkeypatch)

    with simbad_matching.simbad_time_budget():
        identifier = _run_catalog_steps(path, AstroquerySimbadDriver())
        result = stack_identification.identify_stack_stars(
            path, config=None, wcs=_wcs(), wcs_solved_this_run=True, identifier=identifier
        )

    assert _FakeSimbadClient.regions == 1
    assert all(limit <= simbad_matching.SIMBAD_TIME_BUDGET_SECONDS.default for limit in built)
    assert result.simbad_used
    assert result.stars[0].name == "Vega"


def test_an_astrometry_run_opens_the_simbad_time_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    """The whole astrometry run works inside one SIMBAD time budget."""
    from astrometricslib.models.target import Target
    from astrometricslib.pipelines.astrometry import runner

    seen: list[float | None] = []

    def fake_run_pipeline(_adapter: Any, _request: Any) -> dict[str, Any]:
        """Record the SIMBAD time left while the run works.

        Returns
        -------
        result : `dict`
            Empty.
        """
        seen.append(outside_services.budget_seconds_left(outside_services.SIMBAD))
        return {}

    monkeypatch.setattr(runner, "run_pipeline", fake_run_pipeline)
    monkeypatch.setattr(runner, "stack_entry_for_path", lambda *_a: None)
    monkeypatch.setattr(runner, "newest_stack_path", lambda *_a, **_k: None)

    runner.run_astrometry_analysis(Target(id="Test Target"), None, None, None, "stack.fits")

    assert seen == [simbad_matching.SIMBAD_TIME_BUDGET_SECONDS.default]
    assert outside_services.budget_seconds_left(outside_services.SIMBAD) is None


def test_the_variability_fill_works_inside_the_vizier_time_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    """The run's variability fill shares one VizieR time budget.

    The budget is open only while the fill runs, so the Gaia tile downloads
    of the plate-fit check do not draw on it.
    """
    from astrometricslib.pipelines.astrometry import runner
    from astrometricslib.pipelines.shared import stored_variability

    seen: list[float | None] = []

    def fake_fill(stars: list[Any], _simbad: Any) -> None:
        """Record the VizieR time left and the stars handed over.

        Parameters
        ----------
        stars : `list`
            The stars to fill.
        _simbad : `Any`
            The SIMBAD driver; not used.
        """
        seen.append(outside_services.budget_seconds_left(outside_services.VIZIER))
        seen.append(len(stars))

    monkeypatch.setattr(runner, "fill_known_variability", fake_fill)
    named = SimpleNamespace(catalog=object())
    unnamed = SimpleNamespace(catalog=None)

    assert outside_services.budget_seconds_left(outside_services.VIZIER) is None
    runner._fill_variability([named, unnamed], Drivers(simbad=object()))

    assert seen == [stored_variability.VIZIER_TIME_BUDGET_SECONDS.default, 1]
    assert outside_services.budget_seconds_left(outside_services.VIZIER) is None
