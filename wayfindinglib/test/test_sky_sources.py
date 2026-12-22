"""Tests for the Planetarium's sky sources (`planning_tasks/sky_sources`).

`ObservationPlanning.query_sources` turns library targets, library stars and
online catalog objects into `SkySource` records, and applies the map's
magnitude limits. These tests run the stars through a real star catalog over
an empty temporary library, with a stand-in for the region search that finds
targets and SIMBAD objects.
"""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import astropy.units as u
import pytest
from astropy.coordinates import Angle, SkyCoord
from astropy.time import Time

from astrometricslib import AppConfiguration, FrameRecord, Stack, StellarCatalog, StellarObject, Target
from astrometricslib._internal.drivers import CatalogAccess
from astrometricslib._internal.drivers.library_tables import CatalogValues
from astrometricslib._internal.drivers.test.library_measurement_support import (
    put_stars,
    seed_measurement_targets,
    star_with_measurements,
)
from wayfindinglib._internal.planning import SkySource
from wayfindinglib.tasks.planning_tasks import resolution_operations, sky_sources


def _library_star(
    star_id: str,
    ra_deg: float,
    dec_deg: float,
    *,
    magnitude: float | None = None,
    spectral_type: str | None = None,
    point_count: int = 0,
) -> StellarObject:
    """Build a star detected in our images, as the library stores it.

    Parameters
    ----------
    star_id : `str`
        The star's id.
    ra_deg, dec_deg : `float`
        The position we measured, in degrees.
    magnitude : `float`, optional
        The SIMBAD magnitude; the star has no catalog record when omitted.
    spectral_type : `str`, optional
        The SIMBAD spectral type; used when ``magnitude`` is also given.
    point_count : `int`, optional
        Rows of a light curve; none when 0.

    Returns
    -------
    star : `StellarObject`
        The star.
    """
    star = star_with_measurements(star_id, point_count=point_count, ra_deg=ra_deg, dec_deg=dec_deg)
    if magnitude is not None:
        star.catalog = CatalogValues(
            source="SIMBAD",
            job_id="job-astrometry",
            sky=SkyCoord(ra_deg * u.deg, dec_deg * u.deg, obstime=Time(2000.0, format="jyear")),
            mag=magnitude,
            band="V",
            spectral_type=spectral_type,
        )
    return star


def _sky(tmp_path: Path, stars: list[StellarObject], targets: list[Target]) -> SimpleNamespace:
    """Build a stand-in sky engine over a real star catalog.

    Returns
    -------
    sky : `types.SimpleNamespace`
        Holds ``_astrometrics`` with a real ``stars`` catalog and a
        ``targets`` list.
    """
    library_path = tmp_path / "library"
    (library_path / "targets").mkdir(parents=True)
    (library_path / "frames").mkdir(parents=True)
    config = AppConfiguration()
    config.update_config({"Image Library": {"path": str(library_path)}})
    catalog = StellarCatalog(config, CatalogAccess(config))
    if stars:
        # Layout version 3 stores each light-curve point on a library frame.
        seed_measurement_targets(catalog._catalog_access._database_path())
        put_stars(catalog._catalog_access, stars)
    astrometrics = SimpleNamespace(
        stars=catalog, targets=SimpleNamespace(query=lambda **_k: SimpleNamespace(items=tuple(targets)))
    )
    return SimpleNamespace(_astrometrics=astrometrics)


def _found(monkeypatch: pytest.MonkeyPatch, items: list[Any]) -> None:
    """Make the region search find the given targets and online objects.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        The test's patcher.
    items : `list`
        What the region search returns.
    """
    monkeypatch.setattr(resolution_operations, "get_sources", lambda *args, **kwargs: list(items))


def _online_star(star_id: str, ra_deg: float, dec_deg: float, magnitude: float) -> SkySource:
    """Make a star as an online catalog driver returns it.

    Returns
    -------
    source : `SkySource`
        A global star record with the given position and magnitude.
    """
    return SkySource(
        id=star_id,
        ra=ra_deg,
        dec=dec_deg,
        name=star_id,
        common_name=star_id,
        magnitude=magnitude,
        type="star",
        is_global=True,
    )


def _ids(sources: list[Any]) -> list[str]:
    """List the ids of some sources.

    Returns
    -------
    ids : `list` [`str`]
        The ids, in order.
    """
    return [source.id for source in sources]


def test_unplaced_stars_are_not_drawn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Stars without a position are left out."""
    sky = _sky(
        tmp_path,
        [
            _library_star("Polaris", 37.95, 89.26, magnitude=2.0),
            StellarObject(id="Unplaced"),
        ],
        [],
    )
    _found(monkeypatch, [])

    sources = sky_sources.collect_sky_sources(sky, 37.95, 89.26, 2.5, True, False, None, True)

    assert _ids(sources) == ["Polaris"]


def test_magnitude_limits_thin_faint_and_uncataloged_stars(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The limit drops faint catalog stars; the flag drops uncataloged ones."""
    sky = _sky(
        tmp_path,
        [
            _library_star("Bright", 10.0, 10.0, magnitude=3.0),
            _library_star("Faint", 10.1, 10.1, magnitude=14.0),
            _library_star("NoMagnitude", 10.3, 10.3),
        ],
        [],
    )
    _found(monkeypatch, [])

    def drawn(limit: float | None, uncataloged: bool) -> list[str]:
        """List the stars drawn with these limits.

        Returns
        -------
        ids : `list` [`str`]
            The ids, sorted.
        """
        return sorted(
            _ids(sky_sources.collect_sky_sources(sky, 10.0, 10.0, 5.0, True, False, limit, uncataloged))
        )

    assert drawn(None, True) == ["Bright", "Faint", "NoMagnitude"]
    assert drawn(6.0, True) == ["Bright", "NoMagnitude"]
    assert drawn(None, False) == ["Bright", "Faint"]
    assert drawn(6.0, False) == ["Bright"]


def test_a_brightest_magnitude_drops_brighter_stars_and_uncataloged_ones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A brightest magnitude drops brighter and uncataloged stars."""
    sky = _sky(
        tmp_path,
        [
            _library_star("Bright", 10.0, 10.0, magnitude=1.0),
            _library_star("Middle", 10.1, 10.1, magnitude=5.0),
            _library_star("NoMagnitude", 10.3, 10.3),
        ],
        [],
    )
    _found(monkeypatch, [])

    sources = sky_sources.collect_sky_sources(
        sky, 10.0, 10.0, 5.0, True, False, None, True, magnitude_min=3.0
    )

    assert _ids(sources) == ["Middle"]


def test_targets_can_be_left_out_of_a_region_search(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """include_targets=False lists the stars only."""
    target = Target(id="M 57", sky=SkyCoord("18 55 54", "32 37 45", unit=("hourangle", "deg")))
    sky = _sky(
        tmp_path,
        [_library_star("Vega", 279.2, 38.8, magnitude=0.03)],
        [target],
    )
    _found(monkeypatch, [target])

    sources = sky_sources.collect_sky_sources(
        sky, 279.0, 38.0, 5.0, True, False, None, True, include_targets=False
    )

    assert _ids(sources) == ["Vega"]


def test_a_star_source_uses_the_planetarium_keys(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A star's source dumps to the camelCase keys the Planetarium reads."""
    star = _library_star("2MASS J1", 250.76, 36.72, magnitude=9.5, spectral_type="K2", point_count=3)
    sky = _sky(tmp_path, [star], [])
    _found(monkeypatch, [])

    (source,) = sky_sources.collect_sky_sources(sky, 250.76, 36.72, 2.5, True, False, None, True)

    assert source.model_dump(by_alias=True) == {
        "id": "2MASS J1",
        "ra": 250.76,
        "dec": 36.72,
        "name": "2MASS J1",
        "commonName": "2MASS J1",
        # The summary holds our own measured class only, and this star has
        # no spectrum, so the catalog's K2 is not drawn.
        "spectralType": "",
        "objectType": None,
        "magnitude": 9.5,
        "hasSpectra": False,
        "hasPhotometry": True,
        "type": "star",
        "global": False,
        "catalogSource": None,
        "stackedImage": None,
        "majorAxisArcmin": None,
        "hasCatalogMagnitude": True,
    }


def test_a_target_without_a_stack_shows_its_longest_light_frame(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The longest LIGHT frame stands in for a missing stack, not a dark."""
    target = Target(
        id="M 57",
        name="Ring Nebula",
        sky=SkyCoord("18h 53m 35s", "33° 1′ 45″", unit=("hourangle", "deg")),
        frames=[
            FrameRecord(path="/short.fits", exposure_s=30, role="LIGHT"),
            FrameRecord(path="/long.fits", exposure_s=120, role="LIGHT"),
            FrameRecord(path="/dark.fits", exposure_s=600, role="DARK"),
        ],
    )
    sky = _sky(tmp_path, [], [target])
    _found(monkeypatch, [target])

    (source,) = sky_sources.collect_sky_sources(sky, 283.4, 33.0, 2.0, False, False, None, True)

    assert source.type == "target"
    assert source.name == "Ring Nebula"
    assert source.stacked_image == "/long.fits"
    assert source.has_photometry is True
    assert source.is_global is False
    assert source.ra == pytest.approx(283.396, abs=0.01)


def test_a_target_carries_its_catalog_size(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A target's SIMBAD major axis reaches the map; a star has none."""
    galaxy = Target(
        id="M 81",
        sky=SkyCoord("09 55 33", "69 03 55", unit=("hourangle", "deg")),
        catalog={"major_axis": Angle(21.38, "arcmin")},
    )
    star = Target(id="Vega", sky=SkyCoord("18 36 56", "38 47 01", unit=("hourangle", "deg")))
    sky = _sky(tmp_path, [], [galaxy, star])
    _found(monkeypatch, [galaxy, star])

    sources = sky_sources.collect_sky_sources(sky, 0.0, 0.0, 180.0, False, False, None, True)
    by_id = {source.id: source.model_dump(by_alias=True) for source in sources}

    assert by_id["M 81"]["majorAxisArcmin"] == pytest.approx(21.38)
    assert by_id["Vega"]["majorAxisArcmin"] is None


def test_a_stack_with_an_unknown_filter_is_an_image() -> None:
    """A stack with no filter is shown on the map and is not a spectrum."""
    target = Target(
        id="M 57", sky=SkyCoord(283.4, 33.0, unit="deg"), stacks=[Stack(stacked_image="/s/old.fits")]
    )

    source = sky_sources.target_source(target)

    assert source is not None
    assert (source.stacked_image, source.has_spectra) == ("/s/old.fits", False)


def test_online_objects_are_global_and_never_repeat_library_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SIMBAD objects come last, marked global, without library duplicates."""
    library_star = _library_star("Vega", 279.23, 38.78, magnitude=0.03)
    sky = _sky(tmp_path, [library_star], [])
    _found(
        monkeypatch,
        [
            _online_star("Vega", 279.23, 38.78, 0.03),
            _online_star("HD 172167 B", 279.24, 38.79, 9.5),
            _online_star("Too faint", 279.25, 38.77, 15.0),
        ],
    )

    sources = sky_sources.collect_sky_sources(sky, 279.23, 38.78, 1.0, True, True, 12.0, True)

    assert _ids(sources) == ["Vega", "HD 172167 B"]
    assert [source.is_global for source in sources] == [False, True]


def test_online_catalog_sources_name_their_driver(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each online catalog star records which driver found it."""
    sky = _sky(tmp_path, [], [])
    monkeypatch.setattr(
        resolution_operations,
        "get_online_catalog_sources",
        lambda *args: (
            [
                (
                    "deep_stars",
                    _online_star("Gaia 1", 1.0, 2.0, 12.1),
                )
            ],
            True,
            ["hipparcos"],
        ),
    )

    (source,), truncated, failed_catalogs = sky_sources.online_catalog_sources(
        sky, 1.0, 2.0, 0.5, ["deep_stars"], 13.0
    )

    assert truncated is True
    assert failed_catalogs == ["hipparcos"]

    assert source.catalog_source == "deep_stars"
    assert source.is_global is True
    assert source.model_dump(by_alias=True)["catalogSource"] == "deep_stars"


@pytest.mark.parametrize(
    ("magnitude", "real"), [(6.2, True), (-1.46, True), (None, False), (0.0, False), (-14.98, False)]
)
def test_a_sky_source_says_whether_its_magnitude_is_a_catalog_magnitude(
    magnitude: float | None, real: bool
) -> None:
    """Missing, zero and instrumental magnitudes are not catalog magnitudes."""
    source = SkySource(id="s", ra=1.0, dec=2.0, name="s", common_name="s", type="star", magnitude=magnitude)
    assert source.model_dump(by_alias=True)["hasCatalogMagnitude"] is real
