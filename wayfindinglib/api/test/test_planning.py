"""Purpose: Unit tests for the sky and catalog groups of `Planner`.

Description: Checks the sky answers (visibility, mosaic panels, tonight's
ranking), that the sky engine is built once even under concurrent first use,
and that using the planner in a fresh process loads no hardware driver and no
Control module, so planning stays free of hardware. The observations and
packages are tested in ``test_planner_observations.py``.
"""

import json
from types import SimpleNamespace

import pytest
from astropy.coordinates import SkyCoord

from astrometricslib import AppConfiguration, ObservatoryConfiguration, StellarObject, Target, Telescope
from astrometricslib.arguments import Page
from astrometricslib.exceptions import InvalidArgumentError, NotFoundError
from astrometricslib.models.observatory_configuration import Camera
from wayfindinglib.analytics.test.library_version_helpers import attach_library_versions
from wayfindinglib.api.planner import Planner
from wayfindinglib.api.review import ObservationReview
from wayfindinglib.drivers.butler import DiskButler
from wayfindinglib.models.planning.star_values import sky_from_degrees
from wayfindinglib.models.planning.target_report import TargetDatasetReport
from wayfindinglib.test.camera_profile_support import NO_CAMERAS
from wayfindinglib.test.observatory_support import equipment_of


class _FakeTargetCatalog:
    """Finds targets by id in a dictionary and keeps added ones."""

    def __init__(self, targets: list[Target]) -> None:
        """Hold the given targets.

        Parameters
        ----------
        targets : `list` [`Target`]
            The library's targets.
        """
        self._targets = {target.id: target for target in targets}
        self.created: list[str] = []
        self.frames = SimpleNamespace(query=lambda _target, **_filters: ())

    def get(
        self, target_id: str | Target, refresh: bool | str = False, *, required: bool = False
    ) -> Target | None:
        """Find one target by id, as the library does.

        Parameters
        ----------
        target_id : `str` or `Target`
            The id, or a target, which is given back as it is.
        refresh : `bool` or `str`, optional
            Ignored.
        required : `bool`, optional
            Raise `NotFoundError` instead of giving `None`.

        Returns
        -------
        target : `Target` or `None`
            The target, or `None`.

        Raises
        ------
        NotFoundError
            If no target has the id and ``required`` is set.
        """
        if isinstance(target_id, Target):
            return target_id
        found = self._targets.get(target_id)
        if found is None and required:
            raise NotFoundError(f"No target with id {target_id!r} in the library.")
        return found

    def query(self, **_kwargs: object) -> SimpleNamespace:
        """Give every target, as ``query()`` does.

        Returns
        -------
        answer : `SimpleNamespace`
            The library's targets in ``items``.
        """
        return SimpleNamespace(items=tuple(self._targets.values()))

    def create(self, name: str, *, sky: SkyCoord | None = None) -> Target:
        """Make a target, as the library does.

        Parameters
        ----------
        name : `str`
            The new target's name.
        sky : `astropy.coordinates.SkyCoord`, optional
            Its position.

        Returns
        -------
        target : `Target`
            The new target.
        """
        self.created.append(name)
        target = Target(id=name.replace("_", " "), sky=sky)
        self._targets[target.id] = target
        return target

    def save(self) -> None:
        """Do nothing; the stand-in keeps everything in memory."""


class _FakeAstrometrics:
    """Holds only a target catalog stand-in."""

    def __init__(self, targets: list[Target]) -> None:
        """Build the target catalog stand-in.

        Parameters
        ----------
        targets : `list` [`Target`]
            The library's targets.
        """
        self.targets = _FakeTargetCatalog(targets)
        self.quality = SimpleNamespace(
            records=SimpleNamespace(
                query=lambda **_arguments: Page.of([]),
                get_capture_settings=lambda ids=None: [],
                get_metrics=lambda checkpoint=None: [],
                get_calibration_identities=lambda target=None, **_arguments: [],
            )
        )
        self.stars = SimpleNamespace(get=lambda object_id, **_: None)
        self.equipment = equipment_of("Test Scope")
        self.calibration = SimpleNamespace(
            query=lambda kind=None, **_arguments: [],
        )
        self.config = NO_CAMERAS


def _target(target_id: str, ra: str = "09:55:33", dec: str = "+69:03:55") -> Target:
    """Build a library target.

    Parameters
    ----------
    target_id : `str`
        The id.
    ra, dec : `str`
        The position as text.

    Returns
    -------
    target : `Target`
        The target.
    """
    return Target(id=target_id, sky=SkyCoord(ra, dec, unit=("hourangle", "deg")))


@pytest.fixture
def isolated_butler(tmp_path: object, monkeypatch: pytest.MonkeyPatch) -> DiskButler:
    """Build a DiskButler backed by a fully isolated temporary database.

    Returns
    -------
    butler : `DiskButler`
        The constructed, isolated butler.
    """
    config_path = tmp_path / "astrometrics.config.toml"
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: config_path)
    config = AppConfiguration()
    config.update_config({"Wayfinding Library": {"path": str(tmp_path / "wayfinding_library")}})
    return DiskButler(app_config=config)


def _planning(butler: DiskButler, *targets: Target) -> Planner:
    """Build a planning API over the butler and a fake target catalog.

    Parameters
    ----------
    butler : `DiskButler`
        The isolated storage.
    *targets : `Target`
        The library's targets.

    Returns
    -------
    planning : `Planner`
        The API under test.
    """
    return Planner(
        butler.config,
        butler,
        astrometrics=attach_library_versions(_FakeAstrometrics(list(targets)), butler.config),
    )


def _review(butler: DiskButler, *targets: Target) -> ObservationReview:
    """Build a review API over the butler and a fake target catalog.

    Parameters
    ----------
    butler : `DiskButler`
        The isolated storage.
    *targets : `Target`
        The library's targets.

    Returns
    -------
    review : `ObservationReview`
        The API under test.
    """
    from wayfindinglib.api.observatory import Observatory

    observatory = Observatory(
        butler.config,
        butler=butler,
        astrometrics=attach_library_versions(_FakeAstrometrics(list(targets)), butler.config),
        simulated=True,
    )
    return ObservationReview(observatory)


def _configuration() -> ObservatoryConfiguration:
    """Build a test observatory configuration.

    Returns
    -------
    configuration : `ObservatoryConfiguration`
        Telescope ``t1`` (a small refractor with no altitude limit) and
        camera ``c1``.
    """
    return ObservatoryConfiguration(
        id="rig",
        name="Test rig",
        telescope=Telescope(
            id="t1", name="Test Scope", focal_length_mm=450.0, focal_ratio=6.0, min_altitude_deg=0.0
        ),
        camera=Camera(id="c1", name="c1", pixel_size_um=3.76, sensor_width_px=3008, sensor_height_px=3008),
    )


def _point(ra_deg: float = 10.0, dec_deg: float = 20.0) -> StellarObject:
    """Build a point on the sky with a known position.

    Parameters
    ----------
    ra_deg, dec_deg : `float`, optional
        The position, ICRS degrees.

    Returns
    -------
    point : `StellarObject`
        A star named ``P`` at that position.
    """
    return StellarObject(id="P", name="P", sky=sky_from_degrees(ra_deg, dec_deg))


def test_a_quality_advisory_answers_and_refuses_the_wrong_arguments(isolated_butler: DiskButler) -> None:
    """The quality report takes a target; a wrong kind or object is refused."""
    review = _review(isolated_butler, _target("M 81"))
    report = review.targets.get_report(_target("M 81"))
    assert isinstance(report, TargetDatasetReport)
    assert report.target_id == "M 81"
    assert report.needs_attention.warning_count == 0
    assert report.starting_point is not None
    with pytest.raises(NotFoundError):
        review.targets.get_result(StellarObject(id="no-such-star"), target=_target("M 81"))


def test_tonight_advice_reads_a_time_and_refuses_bad_text(isolated_butler: DiskButler) -> None:
    """Tonight gives a ranking; text that is not a time is refused."""
    from wayfindinglib.models.planning.tonight_ranking import TonightRanking

    planning = _planning(isolated_butler, _target("M 81"))
    assert isinstance(planning.sky.get_tonight_advice(time="2026-10-24T04:00:00Z"), TonightRanking)
    with pytest.raises(InvalidArgumentError):
        planning.sky.get_tonight_advice(time="not a time")


def test_a_mosaic_center_is_read_as_degrees_not_hours(isolated_butler: DiskButler) -> None:
    """A right ascension of 10.684 degrees is not read as 10.684 hours."""
    planning = _planning(isolated_butler)
    (panel,) = planning.sky.get_panels(_point(10.684, 41.269))
    assert panel.ra_deg == pytest.approx(10.684, abs=1e-6)
    assert panel.dec_deg == pytest.approx(41.269, abs=1e-6)
    with pytest.raises(InvalidArgumentError, match="overlap_pct"):
        planning.sky.get_panels(_point(), 2, 2, overlap_pct=100.0)
    with pytest.raises(InvalidArgumentError, match="a StellarObject or a SkyPosition"):
        planning.sky.get_panels("M 31")
    from astrometricslib import SkyPosition

    (position_panel,) = planning.sky.get_panels(SkyPosition(ra_deg=10.684, dec_deg=41.269))
    assert position_panel.ra_deg == pytest.approx(10.684, abs=1e-6)


def test_the_deep_catalog_status_is_read_from_disk(isolated_butler: DiskButler) -> None:
    """With nothing downloaded, the catalog is not installed."""
    planning = _planning(isolated_butler)
    status = planning.catalogs.query_sources(0.0, 0.0, 0.01, source=["targets"]).deep_catalog
    assert status.installed is False
    assert status.estimate is None


def test_visibility_uses_the_blocked_sky_saved_for_the_equipment(isolated_butler: DiskButler) -> None:
    """The zones of the equipment settings count when none are given."""
    config = isolated_butler.config
    zone = {"azimuth_start_deg": 0.0, "azimuth_end_deg": 359.9, "min_clear_altitude_deg": 89.0}
    config.update_config({
        "Observatory.Telescope": {"models": "Rig A", "active_telescope": "Rig A"},
        "Observatory.Telescope.Rig A": {"focal_length_mm": "450.0", "horizon_zones": json.dumps([zone])},
    })
    planning = _planning(isolated_butler)

    report = planning.sky.get_visibility([_point()], time="2026-10-03T04:00:00Z")

    assert [saved.model_dump() for saved in report.horizon_zones] == [zone]


def test_get_visibility_refuses_span_arguments_for_one_moment(isolated_butler: DiskButler) -> None:
    """step_min and include=["samples"] need an until; names are refused."""
    planning = _planning(isolated_butler)
    with pytest.raises(InvalidArgumentError, match="until"):
        planning.sky.get_visibility([_point()], time="2026-10-03T04:00:00Z", step_min=10)
    with pytest.raises(InvalidArgumentError, match="include"):
        planning.sky.get_visibility([_point()], include=["sun"])
    with pytest.raises(InvalidArgumentError, match="resolve"):
        planning.sky.get_visibility(["M 31"])
    report = planning.sky.get_visibility([_point()], time="2026-10-03T04:00:00Z", include=["meridian"])
    assert report.objects[0].id == "P"
    assert report.objects[0].meridian is not None
    assert report.time == "2026-10-03T04:00:00Z"


def test_sky_browsing_methods_delegate_to_the_sky_engine(mocker: object, isolated_butler: DiskButler) -> None:
    """Sky-browsing methods hand their arguments to the sky engine."""
    planning = Planner(isolated_butler.config, isolated_butler)
    fake_sky = mocker.Mock()
    planning._context._sky_engine = fake_sky

    fake_sky.list_catalog_driver_metadata.return_value = [
        {"driver_name": "deep_stars", "display_name": "Gaia deep stars", "maximum_query_radius_deg": 2.0}
    ]
    (driver,) = planning.catalogs.query()
    assert driver.model_dump() == {
        "driver_name": "deep_stars",
        "display_name": "Gaia deep stars",
        "maximum_query_radius_deg": 2.0,
    }


def test_the_sky_engine_is_lazily_constructed_once(isolated_butler: DiskButler) -> None:
    """The sky engine is built on first use and then reused."""
    planning = Planner(isolated_butler.config, isolated_butler)
    assert planning._context._sky_engine is None
    sky_engine = planning._context.sky_engine
    assert planning._context.sky_engine is sky_engine


def test_sky_engine_is_constructed_once_under_concurrent_first_access(
    isolated_butler: DiskButler, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Simultaneous first requests share one `SkyEngine` instead of one each.

    Regression test: the Planetarium fires several queries at once on mount,
    and an unguarded lazy init let every one of them construct its own
    `SkyEngine` -- each loading a full copy of the star catalog (tens of
    seconds and gigabytes each on a 270k-star library).
    """
    import threading
    import time

    import wayfindinglib.tasks.planning_tasks.sky_engine as sky_engine_module

    construction_count = 0
    count_lock = threading.Lock()

    class SlowFakeSky:
        """A sky engine that takes a while to build and counts builds."""

        def __init__(self, config: object = None, astrometrics: object = None) -> None:
            """Count one build and wait so other threads arrive meanwhile."""
            nonlocal construction_count
            with count_lock:
                construction_count += 1
            time.sleep(0.2)  # long enough that every thread arrives mid-construction

    monkeypatch.setattr(sky_engine_module, "SkyEngine", SlowFakeSky)

    planning = Planner(isolated_butler.config, isolated_butler)
    thread_count = 8
    start_together = threading.Barrier(thread_count)
    engines = []

    def request_engine() -> None:
        """Wait for every thread, then ask for the engine."""
        start_together.wait()
        engines.append(planning._context.sky_engine)

    threads = [threading.Thread(target=request_engine) for _ in range(thread_count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert construction_count == 1
    assert len(engines) == thread_count
    assert all(engine is engines[0] for engine in engines)


def test_planning_module_tree_imports_no_device_driver() -> None:
    """Using Planning loads no hardware driver and no Control module.

    Planning is hardware-free.
    The check runs in a fresh Python process, because other tests in this
    pytest session import the INDI drivers on purpose. The child imports
    `wayfindinglib.api.planner`, reads the equipment catalog (which
    checks each device's protocol name) and makes an empty package for
    the active telescope and camera. Then no module of the hardware
    drivers, the Control tasks or the Control API may be in `sys.modules`.
    The import-linter contracts in ``pyproject.toml`` check the same rule
    statically.
    """
    from wayfindinglib.test.import_probe import (
        CONTROL_PACKAGES,
        modules_within,
        wayfindinglib_modules_loaded_by,
    )

    loaded = wayfindinglib_modules_loaded_by(
        """
        from wayfindinglib.api.planner import Planner
        from wayfindinglib.data_access.equipment_catalog_reader import get_equipment_catalog
        from wayfindinglib.drivers.butler import DiskButler

        assert get_equipment_catalog(config).active_telescope().mount_protocol == "indi"
        planning = Planner(config, DiskButler(app_config=config))
        package = planning.packages.create("2026-08-10")
        equipment = planning._context.astrometrics.equipment.get(package.configuration_id)
        assert (equipment.telescope.id, equipment.camera.id) == ("Short", "Main A")
        """
    )

    assert "wayfindinglib.api.planner" in loaded
    assert modules_within(loaded, CONTROL_PACKAGES) == []


@pytest.mark.parametrize(
    ("latitude", "longitude", "ra_deg", "dec_deg", "expected_rise"),
    [
        (45.76, -110.74, 101.3, -16.7, None),
        (45.76, -110.74, 37.9, 89.3, "Circumpolar"),
        (45.76, -110.74, 187.0, -75.0, "Never Rises"),
        (-33.9, 18.4, 101.3, -16.7, None),
    ],
)
def test_get_visibility_for_one_moment_matches_a_direct_altitude_calculation(
    isolated_butler: DiskButler,
    latitude: float,
    longitude: float,
    ra_deg: float,
    dec_deg: float,
    expected_rise: str | None,
) -> None:
    """Altitude and azimuth equal a direct astropy transform."""
    import astropy.units as u
    from astropy.coordinates import AltAz, EarthLocation, SkyCoord
    from astropy.time import Time

    planning = _planning(isolated_butler)
    engine = planning._context.sky_engine
    engine.latitude, engine.longitude = latitude, longitude
    engine.location = EarthLocation(
        lat=latitude * u.deg, lon=longitude * u.deg, height=engine.elevation * u.m
    )
    moment = "2026-11-07T23:02:09Z"
    entry = planning.sky.get_visibility([_point(ra_deg, dec_deg)], time=moment, include=["meridian"]).objects[
        0
    ]
    expected = SkyCoord(ra=ra_deg * u.deg, dec=dec_deg * u.deg).transform_to(
        AltAz(obstime=Time(moment), location=engine.location)
    )
    assert entry.altitude_deg == pytest.approx(expected.alt.deg, abs=1e-3)
    assert entry.azimuth_deg == pytest.approx(expected.az.deg, abs=1e-3)
    if expected_rise is not None:
        assert entry.rise_utc == expected_rise
        assert entry.set_utc == expected_rise
