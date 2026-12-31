"""Purpose: Regression tests for SIMBAD-based star identification.

Description: Verifies that StarIdentifier never assigns a non-stellar catalog
entry (e.g. a LEDA/PGC galaxy designation or a nebula) to a detected point
source, even when that entry is closer to the plate-solved coordinates than
the actual star, or is listed first in the SIMBAD result table. Also checks
that a frame with no plate solution gets no star names, whatever position the
mount reported.
"""

import logging
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest
from astropy.io import fits
from astropy.table import Column, MaskedColumn, Table
from astropy.wcs import WCS

from astrometricslib._internal.drivers.outside_services import ServicePausedError
from astrometricslib.foundation.errors import ExternalServiceError
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.pipelines.astrometry.processing import gaia_tile_queries, plate_solution_steps
from astrometricslib.pipelines.astrometry.processing.star_detection import _block_average
from astrometricslib.pipelines.astrometry.processing.star_identifier import StarIdentifier

# Real-world J2000 coordinates for Vega (alf Lyr), in degrees.
VEGA_RA_DEG = 279.23473479
VEGA_DEC_DEG = 38.78368896


def _build_simbad_table() -> Table:
    """Build a SIMBAD region-query result with a closer galaxy listed first.

    The galaxy is physically closer to Vega's position than Vega's own
    entry, reproducing the conditions that previously produced a false
    "LEDA ####" identification for a bright, well-known star.

    Returns
    -------
    Table
        A two-row SIMBAD-shaped result table: a galaxy entry followed by
        Vega's own stellar entry.
    """
    return Table({
        "main_id": Column(["LEDA 2131369", "* alf Lyr"], dtype=object),
        "ids": Column(["LEDA 2131369", "NAME Vega|* alf Lyr|HD 172167"], dtype=object),
        "sp_type": MaskedColumn(["", "A0Va"], mask=[True, False], dtype=object),
        "otype": Column(["G", "*"], dtype=object),
        "V": MaskedColumn([0.0, 0.03], mask=[True, False]),
        "ra": [VEGA_RA_DEG + 0.0002, VEGA_RA_DEG],
        "dec": [VEGA_DEC_DEG + 0.0002, VEGA_DEC_DEG],
    })


def _solved_header() -> fits.Header:
    """Build the sky-map header a plate solver answers with.

    Returns
    -------
    header : `astropy.io.fits.Header`
        A tangent-plane map of a 100 by 100 pixel image centered on Vega.
    """
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [VEGA_RA_DEG, VEGA_DEC_DEG]
    wcs.wcs.crpix = [50.0, 50.0]
    wcs.wcs.cdelt = [-0.0005, 0.0005]
    return wcs.to_header()


def _make_star_identifier() -> StarIdentifier:
    config = MagicMock()
    config.get_value.return_value = None
    return StarIdentifier(config=config)


def _stars_at(identifier: StarIdentifier, positions: list[tuple[float, float]]) -> list[StellarObject]:
    """Make detected stars at pixel positions, as the identifier makes them.

    Parameters
    ----------
    identifier : `StarIdentifier`
        The identifier, which keeps each star's finder row.
    positions : `list` [`tuple` [`float`, `float`]]
        The ``(x, y)`` pixel position of each star.

    Returns
    -------
    stars : `list` [`StellarObject`]
        One star for each position, named ``Star_<n>``.
    """
    return identifier._build_stellar_objects_from_sources([
        {"x_centroid": x, "y_centroid": y, "flux": 50000.0} for x, y in positions
    ])


def test_wcs_based_identification_skips_closer_galaxy_and_uses_star(monkeypatch: pytest.MonkeyPatch) -> None:
    """WCS path: nearest-neighbor matching must not consider galaxies."""
    identifier = _make_star_identifier()
    identifier.stellar_objects = _stars_at(identifier, [(500.0, 500.0)])

    monkeypatch.setattr(identifier.simbad, "query_region", MagicMock(return_value=_build_simbad_table()))

    fake_wcs = MagicMock()
    fake_wcs.wcs.crval = [VEGA_RA_DEG, VEGA_DEC_DEG]
    fake_wcs.all_pix2world.return_value = (VEGA_RA_DEG, VEGA_DEC_DEG)

    identifier.identify_stars_with_wcs(identifier.stellar_objects, fake_wcs, width=1000, height=1000)

    identified = identifier.stellar_objects[0]
    assert "LEDA" not in identified.name
    assert "PGC" not in identified.name
    assert identified.name in ("Vega", "* alf Lyr")
    assert identified.catalog is not None
    assert identified.catalog.source == "SIMBAD"
    assert identified.sky is not None


def test_identify_stars_with_wcs_public_api_identifies_every_star(monkeypatch: pytest.MonkeyPatch) -> None:
    """The public identify_stars_with_wcs() API works decoupled.

    This API should attempt identification for every star in the supplied
    list.
    """
    identifier = _make_star_identifier()
    stellar_objects = _stars_at(identifier, [(500.0, 500.0), (100.0, 100.0)])

    monkeypatch.setattr(identifier.simbad, "query_region", MagicMock(return_value=_build_simbad_table()))

    fake_wcs = MagicMock()
    fake_wcs.wcs.crval = [VEGA_RA_DEG, VEGA_DEC_DEG]
    # Both stars map to Vega's own coordinates for this test; the
    # point is that the API attempts to identify both, not just the
    # one nearest the image center.
    fake_wcs.all_pix2world.return_value = (VEGA_RA_DEG, VEGA_DEC_DEG)

    result = identifier.identify_stars_with_wcs(stellar_objects, fake_wcs, width=1000, height=1000)

    assert result is stellar_objects
    for star in stellar_objects:
        assert "LEDA" not in star.name
        assert star.name in ("Vega", "* alf Lyr")


def test_identify_stars_with_wcs_returns_input_unchanged_when_empty() -> None:
    """Verify empty input list returns empty list without error."""
    identifier = _make_star_identifier()
    fake_wcs = MagicMock()

    result = identifier.identify_stars_with_wcs([], fake_wcs, width=1000, height=1000)

    assert result == []


def test_process_image_names_the_stars_with_the_solution_it_finds(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify a solved image's stars are named with its solution."""
    identifier = _make_star_identifier()
    sources = [{"x_centroid": 10.0 * i, "y_centroid": 10.0 * i, "flux": 1000.0 - i} for i in range(1, 8)]
    # No background-subtracted image: the point-source test is skipped.
    identifier.detector = MagicMock(last_background_subtracted=None, last_background_noise=None)
    identifier.detector.detect.return_value = sources
    identifier.detector.deduplicate.return_value = sources
    identifier.solver = MagicMock()
    identifier.solver.solve.return_value = _solved_header()
    monkeypatch.setattr(identifier, "_calculate_scale_hints", lambda _image: (1.0, 3.0))
    monkeypatch.setattr(identifier, "_measure_wcs_against_gaia", lambda *_args: None)
    named = []
    monkeypatch.setattr(
        identifier,
        "identify_stars_with_wcs",
        lambda stellar_objects, wcs, width, height: named.append((stellar_objects, wcs)),
    )

    stars, _wcs, detections = identifier.process_image(np.zeros((100, 100)))

    assert len(named) == 1
    assert named[0][0] is identifier.stellar_objects
    assert named[0][0] is stars
    assert list(detections["star_id"]) == [star.id for star in stars]
    assert len(detections) == len(sources)


def test_process_image_reports_each_step_when_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    """The steps reach ``on_step`` in order, with growing shares."""
    identifier = _make_star_identifier()
    sources = [{"x_centroid": 10.0 * i, "y_centroid": 10.0 * i, "flux": 1000.0 - i} for i in range(1, 8)]
    # No background-subtracted image: the point-source test is skipped.
    identifier.detector = MagicMock(last_background_subtracted=None, last_background_noise=None)
    identifier.detector.detect.return_value = sources
    identifier.detector.deduplicate.return_value = sources
    identifier.solver = MagicMock()
    identifier.solver.solve.return_value = _solved_header()
    monkeypatch.setattr(identifier, "_calculate_scale_hints", lambda _image: (1.0, 3.0))
    monkeypatch.setattr(identifier, "_measure_wcs_against_gaia", lambda *_args: None)
    monkeypatch.setattr(identifier, "identify_stars_with_wcs", lambda *_args: None)
    steps: list[tuple[float, str]] = []

    identifier.process_image(
        np.zeros((100, 100)), on_step=lambda share, message: steps.append((share, message))
    )

    assert [message for _, message in steps] == [
        "Finding the stars",
        "Solving the field",
        "Checking the solution against Gaia",
        "Naming the stars with SIMBAD and Gaia",
    ]
    shares = [share for share, _ in steps]
    assert shares == sorted(shares) and 0.0 < shares[0] and shares[-1] < 1.0


def test_a_frame_with_no_solution_gets_no_star_names(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify detection only: no SIMBAD query, no name from the mount."""
    identifier = _make_star_identifier()
    sources = [{"x_centroid": 500.0, "y_centroid": 500.0, "flux": 50000.0}]
    # No background-subtracted image: the point-source test is skipped.
    identifier.detector = MagicMock(last_background_subtracted=None, last_background_noise=None)
    identifier.detector.detect.return_value = sources
    identifier.detector.deduplicate.return_value = sources
    query_region = MagicMock(return_value=_build_simbad_table())
    monkeypatch.setattr(identifier.simbad, "query_region", query_region)

    stellar_objects, detections = identifier.find_stars_in_image(
        MagicMock(data=MagicMock(ndim=2, shape=(1000, 1000)))
    )

    assert [star.id for star in stellar_objects] == ["Star_1"]
    assert stellar_objects[0].catalog is None
    assert stellar_objects[0].sky is None
    assert list(detections["star_id"]) == ["Star_1"]
    query_region.assert_not_called()


def test_filter_stellar_rows_excludes_galaxy_type() -> None:
    """_filter_stellar_rows drops galaxy-typed rows, keeps star-typed."""
    filtered = StarIdentifier._filter_stellar_rows(_build_simbad_table())

    assert len(filtered) == 1
    assert filtered["main_id"][0] == "* alf Lyr"


def test_filter_stellar_rows_drops_a_nebula_even_with_a_spectral_type() -> None:
    """The Ring Nebula (SIMBAD type PN, with a spectral type) is not a star."""
    table = _build_simbad_table()
    table["otype"][0] = "PN"
    table["sp_type"] = Column(["B", "A0Va"], dtype=object)

    filtered = StarIdentifier._filter_stellar_rows(table)

    assert list(filtered["main_id"]) == ["* alf Lyr"]


def test_no_stellar_matches_leaves_generic_name_and_logs_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Verify a star keeps its generic name when all SIMBAD hits are galaxies.

    A warning is logged so the fallback is visible in script output.
    """
    identifier = _make_star_identifier()
    identifier.stellar_objects = _stars_at(identifier, [(500.0, 500.0)])

    galaxy_only_table = Table({
        "main_id": Column(["LEDA 2131369"], dtype=object),
        "ids": Column(["LEDA 2131369"], dtype=object),
        "sp_type": MaskedColumn([""], mask=[True], dtype=object),
        "otype": Column(["G"], dtype=object),
        "V": MaskedColumn([0.0], mask=[True]),
        "ra": [VEGA_RA_DEG],
        "dec": [VEGA_DEC_DEG],
    })
    monkeypatch.setattr(identifier.simbad, "query_region", MagicMock(return_value=galaxy_only_table))

    with caplog.at_level("WARNING", logger=plate_solution_steps.logger.name):
        result_table, _ = identifier._query_simbad_region(VEGA_RA_DEG, VEGA_DEC_DEG, None, 1000, 1000)

    assert result_table is None
    assert identifier.stellar_objects[0].name == "Star_1"
    assert any("no stellar-type simbad entries" in record.message.lower() for record in caplog.records)


def _paused_failure() -> ExternalServiceError:
    """Make the error of a tile that failed because Gaia is paused.

    Returns
    -------
    error : `ExternalServiceError`
        An error whose cause is a gateway pause.
    """
    error = ExternalServiceError("Gaia tile 1 failed on every service")
    error.__cause__ = ServicePausedError("paused")
    return error


class TestGaiaCircuitBreaker:
    """Unit tests for the run's note that the gateway paused Gaia.

    If the remote Gaia database is unresponsive, the outside-service gateway
    pauses it and the run stops asking. This should not affect local cache
    lookups.
    """

    def setup_method(self) -> None:
        """Start each test with a clean breaker (state is module-global)."""
        gaia_tile_queries.reset_gaia_circuit_breaker()

    def teardown_method(self) -> None:
        """Leave no tripped breaker behind for other tests."""
        gaia_tile_queries.reset_gaia_circuit_breaker()

    def test_starts_closed(self) -> None:
        """A fresh process attempts remote Gaia queries."""
        assert gaia_tile_queries._gaia_remote_queries_disabled() is False

    def test_an_ordinary_failure_does_not_disable_gaia(self) -> None:
        """Failures only count; the gateway decides when a service pauses."""
        for _ in range(10):
            gaia_tile_queries._record_gaia_failure(ExternalServiceError("down"))

        assert gaia_tile_queries._gaia_remote_queries_disabled() is False

    def test_a_gateway_pause_disables_the_run_s_downloads(self) -> None:
        """A tile that fails because the gateway paused Gaia sets the flag."""
        gaia_tile_queries._record_gaia_failure(_paused_failure())

        assert gaia_tile_queries._gaia_remote_queries_disabled() is True

    def test_open_breaker_gives_no_tile_fetcher_and_says_so(self, caplog: pytest.LogCaptureFixture) -> None:
        """An open breaker downloads nothing, and the log says why."""
        gaia_tile_queries._record_gaia_failure(_paused_failure())

        with caplog.at_level(logging.INFO):
            fetch, reason = gaia_tile_queries.make_gaia_tile_fetcher()

        assert fetch is None
        assert "not asked again" in reason
        assert any("Gaia downloads are skipped" in record.message for record in caplog.records)

    def test_open_breaker_still_serves_locally_cached_gaia_tiles(self, tmp_path: Path) -> None:
        """The breaker must not disable the local cache.

        Cached Gaia rows are the one Gaia source that still works while
        the service is down -- a real run served 4 cache hits during the
        same pass that saw 67 remote failures. Gating those behind the
        breaker would throw away working data.
        """
        from astrometricslib._internal.drivers import catalog_store
        from astrometricslib._internal.drivers.sky_tiles import tile_of_source_id
        from astrometricslib.pipelines.astrometry.processing.gaia_field_stars import load_field_gaia_stars

        source_ids = [(5_000 << 35) + index for index in range(8)]
        tile = int(tile_of_source_id(source_ids[0], 7))
        catalog_store.record_tile_fetch(
            None,
            tile,
            21.0,
            [(str(number), 10.0, 20.0, 12.0, f"Gaia DR3 {number}") for number in source_ids],
            "test",
        )
        gaia_tile_queries._record_gaia_failure(_paused_failure())
        fetch, _ = gaia_tile_queries.make_gaia_tile_fetcher()

        field = load_field_gaia_stars(None, [tile], 18.0, fetch)

        assert field.table is not None, "cached Gaia rows must still be served with the breaker open"
        assert len(field.table) == 8
        assert field.missing_tiles == []


def _apply_simbad_match_for_v_column(v_values: list[float], v_mask: list[bool]) -> StellarObject:
    """Run `_apply_simbad_match` on a one-row table with the given V value.

    Returns
    -------
    stellar_object : `StellarObject`
        The star after the SIMBAD match was applied to it.
    """
    table = Table({
        "main_id": Column(["* alf Lyr"], dtype=object),
        "ids": Column(["NAME Vega|* alf Lyr"], dtype=object),
        "sp_type": MaskedColumn(["A0Va"], mask=[False], dtype=object),
        "V": MaskedColumn(v_values, mask=v_mask),
    })
    stellar_object = StellarObject()
    _make_star_identifier()._apply_simbad_match(stellar_object, table[0], VEGA_RA_DEG, VEGA_DEC_DEG, 0.5)
    return stellar_object


def test_simbad_match_keeps_real_magnitude() -> None:
    """A SIMBAD V magnitude goes into the catalog values unchanged."""
    stellar_object = _apply_simbad_match_for_v_column([0.03], [False])

    assert stellar_object.catalog.mag == pytest.approx(0.03)
    assert stellar_object.catalog.band == "V"


def test_simbad_match_without_v_magnitude_leaves_magnitude_unknown() -> None:
    """A masked V value must give `None`, not a fake magnitude of 0.0.

    Regression test: the placeholder 0.0 was stored for every catalog star
    that SIMBAD had no V magnitude for, and the Planetarium then showed it
    as a real magnitude of 0.00.
    """
    stellar_object = _apply_simbad_match_for_v_column([0.0], [True])

    assert stellar_object.catalog is not None
    assert stellar_object.catalog.mag is None
    assert stellar_object.catalog.band is None


def test_simbad_match_with_nan_v_magnitude_leaves_magnitude_unknown() -> None:
    """A NaN V value is treated as missing rather than stored."""
    stellar_object = _apply_simbad_match_for_v_column([float("nan")], [False])

    assert stellar_object.catalog.mag is None


def _apply_gaia_match_for_g_column(g_values: list[float], g_mask: list[bool]) -> StellarObject:
    """Run `_apply_gaia_match` on a one-row table with the given G value.

    Returns
    -------
    stellar_object : `StellarObject`
        The star after the Gaia match was applied to it.
    """
    table = Table({
        "designation": Column(["Gaia DR3 1234567890"], dtype=object),
        "phot_g_mean_mag": MaskedColumn(g_values, mask=g_mask),
    })
    stellar_object = StellarObject()
    _make_star_identifier()._apply_gaia_match(stellar_object, table[0], 250.76, 36.72, 0.5)
    return stellar_object


def test_gaia_match_keeps_real_magnitude() -> None:
    """A Gaia G magnitude goes into the catalog values unchanged."""
    stellar_object = _apply_gaia_match_for_g_column([15.25], [False])

    assert stellar_object.catalog.mag == pytest.approx(15.25)
    assert stellar_object.catalog.band == "G"


def test_gaia_match_without_g_magnitude_leaves_magnitude_unknown() -> None:
    """A masked G value must give `None`, not a fake magnitude of 0.0."""
    stellar_object = _apply_gaia_match_for_g_column([0.0], [True])

    assert stellar_object.catalog is not None
    assert stellar_object.catalog.mag is None


def _apply_simbad_match_for_colour(
    b_values: list[float], b_mask: list[bool], v_values: list[float], v_mask: list[bool]
) -> StellarObject:
    """Run `_apply_simbad_match` on a one-row table with the given B and V.

    Returns
    -------
    stellar_object : `StellarObject`
        The star after the SIMBAD match was applied to it.
    """
    table = Table({
        "main_id": Column(["* alf Lyr"], dtype=object),
        "ids": Column(["NAME Vega|* alf Lyr"], dtype=object),
        "sp_type": MaskedColumn(["A0Va"], mask=[False], dtype=object),
        "V": MaskedColumn(v_values, mask=v_mask),
        "B": MaskedColumn(b_values, mask=b_mask),
    })
    stellar_object = StellarObject()
    _make_star_identifier()._apply_simbad_match(stellar_object, table[0], VEGA_RA_DEG, VEGA_DEC_DEG, 0.5)
    return stellar_object


def test_simbad_match_records_the_catalog_colour() -> None:
    """B minus V is stored when SIMBAD has both."""
    stellar_object = _apply_simbad_match_for_colour([0.03], [False], [0.03], [False])
    assert stellar_object.catalog.b_minus_v == pytest.approx(0.0)

    stellar_object = _apply_simbad_match_for_colour([12.05], [False], [11.58], [False])
    assert stellar_object.catalog.b_minus_v == pytest.approx(0.47)


def test_simbad_match_without_b_or_v_leaves_the_colour_unknown() -> None:
    """A missing B or V gives `None`, never a made-up colour."""
    assert _apply_simbad_match_for_colour([12.05], [True], [11.58], [False]).catalog.b_minus_v is None
    assert _apply_simbad_match_for_colour([12.05], [False], [11.58], [True]).catalog.b_minus_v is None


def test_block_average_matches_hand_computed_2x2_blocks() -> None:
    """A known 4x4 image averages into the 2x2 blocks worked out by hand."""
    data = np.array([
        [0.0, 0.0, 2.0, 2.0],
        [0.0, 0.0, 2.0, 2.0],
        [4.0, 4.0, 6.0, 6.0],
        [4.0, 4.0, 6.0, 6.0],
    ])

    binned = _block_average(data, 2)

    assert binned == pytest.approx(np.array([[0.0, 2.0], [4.0, 6.0]]))


def test_block_average_crops_a_size_not_divisible_by_the_factor() -> None:
    """A non-divisible 5x5 image drops its last row/col, like the old code."""
    data = np.arange(25, dtype=float).reshape(5, 5)

    binned = _block_average(data, 2)

    assert binned.shape == (2, 2)
    assert binned[0, 0] == pytest.approx(data[:2, :2].mean())


def test_nearest_catalog_distances_include_far_stars_and_take_the_closer_catalog(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each star gives its nearest catalog distance, matched or not.

    Star A matches a SIMBAD entry 3 arcsec away and gives that distance.
    Star B's nearest SIMBAD entry is 25 arcsec away and its nearest Gaia
    entry 18 arcsec away; star C's are 12 and 30 arcsec. Neither matches
    within the 10 arcsec match radius, and each gives the closer of its
    two distances.
    """
    import astropy.units as u
    from astropy.coordinates import SkyCoord

    from astrometricslib.pipelines.astrometry.test.gaia_field_fakes import use_field_stars

    # Three stars a tenth of a degree apart, so each has its own neighbors.
    stars_sky = [SkyCoord(VEGA_RA_DEG * u.deg, (VEGA_DEC_DEG + 0.1 * index) * u.deg) for index in range(3)]

    def north_of(index: int, arcsec: float) -> SkyCoord:
        """Give the point ``arcsec`` north of star ``index``.

        Returns
        -------
        point : `SkyCoord`
            The shifted position.
        """
        return stars_sky[index].directional_offset_by(0 * u.deg, arcsec * u.arcsec)

    simbad_points = [north_of(0, 3.0), north_of(1, 25.0), north_of(2, 12.0)]
    simbad_table = Table({
        "main_id": Column(["* star A", "* star B", "* star C"], dtype=object),
        "ids": Column(["* star A", "* star B", "* star C"], dtype=object),
        "sp_type": MaskedColumn(["A0V", "A0V", "A0V"], mask=[False] * 3, dtype=object),
        "otype": Column(["*", "*", "*"], dtype=object),
        "V": MaskedColumn([5.0, 6.0, 7.0], mask=[False] * 3),
        "ra": [float(point.ra.deg) for point in simbad_points],
        "dec": [float(point.dec.deg) for point in simbad_points],
    })
    gaia_points = [north_of(1, 18.0), north_of(2, 30.0)]
    gaia_table = Table({
        "source_id": ["11", "12"],
        "ra": [float(point.ra.deg) for point in gaia_points],
        "dec": [float(point.dec.deg) for point in gaia_points],
        "phot_g_mean_mag": [12.0, 12.5],
        "DESIGNATION": ["Gaia DR3 11", "Gaia DR3 12"],
        "pmra": [0.0, 0.0],
        "pmdec": [0.0, 0.0],
    })
    use_field_stars(
        monkeypatch,
        gaia_table,
        SkyCoord([point.ra for point in gaia_points], [point.dec for point in gaia_points]),
    )

    identifier = _make_star_identifier()
    monkeypatch.setattr(identifier.simbad, "query_region", MagicMock(return_value=simbad_table))
    stellar_objects = _stars_at(identifier, [(float(index), 0.0) for index in range(3)])
    fake_wcs = MagicMock()
    fake_wcs.wcs.crval = [VEGA_RA_DEG, VEGA_DEC_DEG]
    fake_wcs.all_pix2world.side_effect = lambda x, _y, _origin: (
        float(stars_sky[int(x)].ra.deg),
        float(stars_sky[int(x)].dec.deg),
    )

    identifier.identify_stars_with_wcs(stellar_objects, fake_wcs, width=1000, height=1000)

    assert [star.catalog is not None for star in stellar_objects] == [True, False, False]
    assert sorted(identifier.nearest_catalog_separations_arcsec) == pytest.approx([3.0, 12.0, 18.0], abs=0.01)
    assert identifier.catalog_match_separations_arcsec == pytest.approx([3.0], abs=0.01)

    identifier.identify_stars_with_wcs([], fake_wcs, width=1000, height=1000)
    assert identifier.nearest_catalog_separations_arcsec == []


def test_the_detection_table_has_one_row_per_star_with_units() -> None:
    """The table holds the finder's pixel values, by the star's id."""
    import astropy.units as u

    identifier = _make_star_identifier()
    stars = identifier._build_stellar_objects_from_sources([
        {"xcentroid": 10.5, "ycentroid": 20.25, "flux": 900.0, "radius_px": 3.5, "fwhm": 3.1},
        {"xcentroid": 30.0, "ycentroid": 40.0, "flux": 100.0},
    ])
    stars[0].id = "Gaia DR3 1"

    table = identifier.detection_table(stars)

    assert table.colnames == ["star_id", "xcentroid", "ycentroid", "flux", "fwhm", "radius_px"]
    assert list(table["star_id"]) == ["Gaia DR3 1", "Star_2"]
    assert table["xcentroid"].unit == u.pix
    assert table["flux"].unit == u.adu
    assert table["xcentroid"][0].value == pytest.approx(10.5)
    assert table["radius_px"][0].value == pytest.approx(3.5)
    assert np.isnan(table["radius_px"][1].value)
    assert table["fwhm"][0].value == pytest.approx(3.1)
    assert np.isnan(table["fwhm"][1].value)


def test_two_detections_named_as_one_star_keep_the_brighter_row() -> None:
    """A star id appears once in the table: the brighter detection keeps it."""
    identifier = _make_star_identifier()
    stars = identifier._build_stellar_objects_from_sources([
        {"xcentroid": 1.0, "ycentroid": 1.0, "flux": 50.0},
        {"xcentroid": 2.0, "ycentroid": 2.0, "flux": 80.0},
    ])
    stars[0].id = stars[1].id = "Gaia DR3 7"

    table = identifier.detection_table(stars)

    assert len(table) == 1
    assert table["flux"][0].value == pytest.approx(80.0)
    assert table["xcentroid"][0].value == pytest.approx(2.0)


def test_a_star_the_identifier_did_not_make_has_no_row() -> None:
    """Only the finder's own stars have pixel values."""
    identifier = _make_star_identifier()

    table = identifier.detection_table([StellarObject(id="Gaia DR3 9", name="x")])

    assert len(table) == 0
    assert table.colnames[0] == "star_id"
