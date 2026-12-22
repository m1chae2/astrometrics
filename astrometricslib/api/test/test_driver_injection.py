"""Purpose: Tests that `Astrometrics` passes its drivers to the pipelines.

Description: A test can build the root with a plate solver, a stacking
program and a SIMBAD client. These tests give it fakes and check that the
astrometry and photometry pipelines, `processing.astrometry.solve` and
`processing.stacking.run` use them, and that none of the real drivers
(Astrometry.net, SIMBAD, Siril) is touched. Another test checks that, with
no drivers given, the real ones
are what gets built. No network, solver or Siril is needed.
"""

from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from astropy.io import fits
from astropy.table import Table
from astropy.wcs import WCS

from astrometricslib import FilterType, FrameRecord, Target
from astrometricslib._internal.drivers import (
    PlateSolveDriver,
    StackingDriver,
    StackRunResult,
    StackSettings,
)
from astrometricslib._internal.drivers.driver_set import Drivers
from astrometricslib._internal.drivers.interfaces import PipelineSteps
from astrometricslib._internal.testing import astrometrics_with_drivers, stack_to_run
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.models.quality.quality_summary import StackingPipelineQualityMetrics, StackQualitySummary
from astrometricslib.models.target import FrameCapture
from astrometricslib.test.synthetic import SyntheticStar, make_photometry_fits
from astrometricslib.test.synthetic.fake_simbad import FakeSimbad
from astrometricslib.test.synthetic.sky_map import tan_sky_map
from astrometricslib.test.synthetic.spectral_frame import make_spectral_frame
from astrometricslib.utilities import CameraConfig, SpectroscopyConfig

# The size of the spectral frame the tuner test uses, (rows, columns).
SPECTRAL_SHAPE = (400, 1100)

# The picture is this many pixels on a side.
IMAGE_SIZE = 256

# Bright stars at spread-out pixel positions, as (x, y) in pixels.
STAR_PIXELS = [(40.0, 50.0), (200.0, 60.0), (90.0, 180.0), (170.0, 200.0), (128.0, 120.0), (60.0, 130.0)]

# Where the fake solver says the picture points, in degrees (near M 13).
FIELD_RA_DEG = 250.42
FIELD_DEC_DEG = 36.46


def make_field_wcs() -> WCS:
    """Build the sky map the fake solver reports.

    Returns
    -------
    wcs : `astropy.wcs.WCS`
        A flat sky map, 2 arcseconds per pixel, centred on the field.
    """
    wcs = tan_sky_map(
        FIELD_RA_DEG, FIELD_DEC_DEG, (IMAGE_SIZE / 2, IMAGE_SIZE / 2), degrees_per_pixel=2.0 / 3600.0
    )
    return wcs


class FakePlateSolver(PlateSolveDriver):
    """A plate solver that always answers with `make_field_wcs`.

    Attributes
    ----------
    calls : `list` [`dict`]
        The arguments of each `solve` call.
    """

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def solve(
        self,
        image_path: str | None = None,
        sources: list[dict[str, Any]] | None = None,
        image_width: int = 1000,
        image_height: int = 1000,
        **hints: Any,
    ) -> fits.Header | None:
        """Record the call and report the fixed sky map.

        Returns
        -------
        header : `astropy.io.fits.Header`
            The header of `make_field_wcs`.
        """
        self.calls.append({"image_path": image_path, "source_count": len(sources or []), **hints})
        return make_field_wcs().to_header()


def field_star_rows(coordinates: Any, radius: str) -> Table:
    """Answer a region question with one catalog row per test star.

    Parameters
    ----------
    coordinates : `Any`
        The center asked about, ignored.
    radius : `str`
        The radius asked about, ignored.

    Returns
    -------
    table : `astropy.table.Table`
        Rows named ``"Fake Star 0"``, ``"Fake Star 1"`` and so on, at the
        sky positions of the test stars.
    """
    wcs = make_field_wcs()
    x_pixels, y_pixels = zip(*STAR_PIXELS, strict=True)
    ra_deg, dec_deg = wcs.wcs_pix2world(np.array(x_pixels), np.array(y_pixels), 0)
    return Table({
        "main_id": [f"Fake Star {index}" for index in range(len(STAR_PIXELS))],
        "ra": ra_deg,
        "dec": dec_deg,
        "otype": ["*"] * len(STAR_PIXELS),
        "sp_type": ["G2V"] * len(STAR_PIXELS),
    })


def field_simbad() -> FakeSimbad:
    """Build a SIMBAD stand-in that knows one named star under each test star.

    Returns
    -------
    simbad : `FakeSimbad`
        Region questions get `field_star_rows`; names and table questions
        get no answer.
    """
    return FakeSimbad(region=field_star_rows, tap=None)


class FakeStacker(StackingDriver):
    """A stacking program that stacks nothing and records its frames.

    Attributes
    ----------
    stacked_frame_paths : `list` [`list` [`str`]]
        The frame paths of each `stack_batch` call.
    """

    name = "Fake"

    def __init__(self, output_path: str) -> None:
        self.output_path = output_path
        self.stacked_frame_paths: list[list[str]] = []

    def version(self) -> str:
        """Report a made-up version.

        Returns
        -------
        version : `str`
            ``"0"``.
        """
        return "0"

    def read_stack_artifacts(self, stacked_path: str) -> dict[str, Any]:
        """Report that the program wrote no side files.

        Returns
        -------
        artifacts : `dict`
            No registration data and no rejected-pixel share.
        """
        return {"registration_frames": [], "rejected_pixel_fraction": None}

    def stack_batch(
        self,
        frames: list[Any],
        target_id: str,
        output_file: str,
        log_file: str | None,
        is_spectral: bool,
        settings: StackSettings,
        registration: str | None = None,
        job_id: str | None = None,
        steps: PipelineSteps | None = None,
    ) -> StackRunResult:
        """Record the frames and report a stack at the fixed output path.

        Returns
        -------
        result : `StackRunResult`
            The fixed output path and no diagnostics.
        """
        self.stacked_frame_paths.append([frame.path for frame in frames])
        return StackRunResult(stacked_path=self.output_path, diagnostics={}, engine_name=self.name)


@pytest.fixture(autouse=True)
def real_drivers_are_forbidden(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make any use of a real driver fail the test.

    Astrometry.net, SIMBAD and Siril all need the network or a program on
    the computer. Each of their entry points is replaced by a function that
    raises, so a test passes only if the fakes did all the work.
    """

    def forbidden(*_arguments: object, **_keywords: object) -> None:
        """Stop the test.

        Raises
        ------
        AssertionError
            Always.
        """
        raise AssertionError("A real driver was used instead of the one that was injected.")

    for path in (
        "astrometricslib._internal.drivers.siril.astrometry.solve_driver.SirilPlateSolveDriver.solve",
        "astrometricslib._internal.drivers.astroquery_simbad_driver.AstroquerySimbadDriver.query_region",
        "astrometricslib._internal.drivers.astroquery_simbad_driver.AstroquerySimbadDriver.query_object",
        "astrometricslib._internal.drivers.astroquery_simbad_driver.AstroquerySimbadDriver.query_tap",
        "astrometricslib._internal.drivers.siril.stacking.stacking_driver.SirilStackingDriver.stack_batch",
    ):
        monkeypatch.setattr(path, forbidden)


@pytest.fixture
def field_image(tmp_path: Path) -> str:
    """Write a picture of the six test stars to a FITS file.

    Returns
    -------
    path : `str`
        The file.
    """
    path = tmp_path / "field.fits"
    make_photometry_fits(
        path,
        [SyntheticStar(x, y, flux_adu=40000.0, fwhm_px=3.0) for x, y in STAR_PIXELS],
        date_obs="2026-05-01T00:00:00",
        exptime_s=30.0,
        shape=(IMAGE_SIZE, IMAGE_SIZE),
        seed=1,
        extra_header={"OBJECT": "Injection Field"},
    )
    return str(path)


def test_the_astrometry_stage_uses_the_injected_solver_and_simbad(
    monkeypatch: pytest.MonkeyPatch, field_image: str
) -> None:
    """The stage uses the fake solver and the fake SIMBAD."""
    solver, simbad = FakePlateSolver(), field_simbad()
    saved_stars: list[Any] = []

    def keep_stars(stars: list[Any], **_: Any) -> tuple[list[Any], None]:
        """Keep the stars the run would save.

        Returns
        -------
        saved : `tuple`
            The stars, and no breakdown.
        """
        saved_stars.extend(stars)
        return stars, None

    # Saving stars to the shared test database is not under test here.
    monkeypatch.setattr("astrometricslib.pipelines.astrometry.runner.record_pipeline_stars", keep_stars)
    astrometrics = astrometrics_with_drivers(
        AppConfiguration(), MagicMock(), plate_solve_driver=solver, simbad_driver=simbad
    )
    target = Target(id="Injection Field")

    astrometrics.processing.astrometry.run(stack_to_run(astrometrics.processing, target, field_image))

    assert len(solver.calls) == 1
    assert solver.calls[0]["image_path"] == field_image
    assert solver.calls[0]["source_count"] >= 4
    assert simbad.region_calls
    # The object lookup and the target-position fill both ask for the
    # target's name; astroquery caches a successful answer for the process.
    assert set(simbad.object_calls) == {"Injection Field"}
    # The run writes its sky map into the image it solved.
    solved = WCS(fits.getheader(field_image))
    assert solved.wcs.crval[0] == pytest.approx(FIELD_RA_DEG)
    names = {star.name for star in saved_stars}
    assert names == {f"Fake Star {index}" for index in range(len(STAR_PIXELS))}


def test_the_photometry_stage_solves_nothing_and_asks_no_online_catalog(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Photometry plate-solves no frame and asks no online catalog.

    The fixture `real_drivers_are_forbidden` makes any built-in plate solver
    or SIMBAD call fail, so the run passes only if photometry used the fakes.
    The run takes its stars, catalog values and sky maps from the stack's
    astrometry and the library, so the fake solver and the fake SIMBAD are
    never asked.
    """
    from astrometricslib.pipelines.test.test_pipeline_tasks import _use_a_synthetic_stack

    frame_paths = []
    for index in range(3):
        frame_path = tmp_path / f"photometry_{index}.fits"
        make_photometry_fits(
            frame_path,
            [SyntheticStar(x, y, flux_adu=40000.0, fwhm_px=3.0) for x, y in STAR_PIXELS],
            date_obs=f"2026-05-01T00:0{index}:00",
            exptime_s=30.0,
            shape=(IMAGE_SIZE, IMAGE_SIZE),
            seed=index + 1,
            extra_header={"OBJECT": "Injection Field"},
        )
        frame_paths.append(str(frame_path))
    frames = [
        FrameRecord(
            path=frame_path,
            capture=FrameCapture(
                filter=FilterType.L,
                camera="ZWO ASI 533MM Pro",
                exposure_s=30.0,
                started_at=1_777_593_600.0 + 60.0 * index,
            ),
        )
        for index, frame_path in enumerate(frame_paths)
    ]
    solver, simbad = FakePlateSolver(), field_simbad()
    saved_stars: list[Any] = []

    def keep_stars(stars: list[Any], **_: Any) -> tuple[list[Any], SimpleNamespace]:
        """Keep the stars the run would save.

        Returns
        -------
        saved : `tuple`
            The stars, and an empty breakdown.
        """
        saved_stars.extend(stars)
        return stars, SimpleNamespace(catalog_matched=0, position_only=0, unresolved=0)

    # Saving stars to the shared test database is not under test here.
    monkeypatch.setattr("astrometricslib.pipelines.photometry.runner.record_pipeline_stars", keep_stars)
    monkeypatch.setattr("astrometricslib.pipelines.photometry.runner.clear_stale_light_curves", lambda *_a: 0)
    stars = [(f"Fake Star {index}", f"Fake Star {index}", pixel) for index, pixel in enumerate(STAR_PIXELS)]
    _use_a_synthetic_stack(monkeypatch, frame_paths, stars)
    astrometrics = astrometrics_with_drivers(
        AppConfiguration(), MagicMock(), plate_solve_driver=solver, simbad_driver=simbad
    )
    target = Target(id="Injection Field", frames=frames)
    # Photometry alone, as if astrometry had just solved the stack.
    monkeypatch.setattr("astrometricslib.pipelines.tasks.missing_astrometry_reason", lambda *_a, **_k: None)

    result = astrometrics.processing.photometry.run(
        stack_to_run(astrometrics.processing, target, frame_paths[0]), frames
    )

    assert result.outcome == "ran"
    assert len(saved_stars) == len(STAR_PIXELS)
    assert solver.calls == []
    assert simbad.region_calls == []


def test_plate_solve_on_the_star_catalog_uses_the_injected_solver(field_image: str) -> None:
    """`processing.astrometry.solve` uses the fake solver and SIMBAD."""
    solver, simbad = FakePlateSolver(), field_simbad()
    astrometrics = astrometrics_with_drivers(
        AppConfiguration(), MagicMock(), plate_solve_driver=solver, simbad_driver=simbad
    )

    solution = astrometrics.processing.astrometry.solve(field_image)

    assert len(solver.calls) == 1
    assert simbad.region_calls
    assert solution.dec_deg == pytest.approx(FIELD_DEC_DEG, abs=0.5)
    assert solution.width > 0 and solution.pixel_scale_arcsec > 0


def make_stacking_target(tmp_path: Path) -> Target:
    """Build a target with three luminance frames that exist only as records.

    Returns
    -------
    target : `Target`
        Three frames from one camera.
    """
    frames = [
        FrameRecord(
            path=str(tmp_path / f"frame_{index}.fits"),
            capture=FrameCapture(
                filter=FilterType.L,
                camera="ZWO ASI 533MM Pro",
                exposure_s=60.0,
                started_at=1000.0 + 60.0 * index,
            ),
        )
        for index in range(3)
    ]
    return Target(id="Injection Stack", frames=frames)


def test_processing_stack_uses_the_injected_stacking_driver(tmp_path: Path) -> None:
    """`processing.stacking.run` hands its frames to the fake stacker."""
    stacker = FakeStacker(str(tmp_path / "Injection_Stack_L_Stacked.fits"))
    astrometrics = astrometrics_with_drivers(AppConfiguration(), MagicMock(), stacking_driver=stacker)
    target = make_stacking_target(tmp_path)
    summary = StackQualitySummary(
        pipeline_name="stacking",
        pipeline_version="1.0.0",
        target_id=target.id,
        stacking_metrics=StackingPipelineQualityMetrics(
            is_spectral=False, frames_submitted=3, frames_stacked=3
        ),
    )

    with (
        patch("astrometricslib.pipelines.stacking.stage._build_stack_quality_summary", return_value=summary),
        patch(
            "astrometricslib.foundation.storage.process_locks.acquire_resource_slot",
            lambda *_args, **_kwargs: nullcontext(),
        ),
        patch.object(astrometrics.processing, "_target_catalog", MagicMock(_config=AppConfiguration())),
    ):
        result = astrometrics.processing.stacking.run(target, frames=list(target.frames))

    assert stacker.stacked_frame_paths == [[frame.path for frame in target.frames]]
    assert result.stack.stacked_image == stacker.output_path


def record_pipeline_drivers(monkeypatch: pytest.MonkeyPatch, pipeline_class: type) -> list[Drivers | None]:
    """Record the `drivers` each new pipeline of a class is built with.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        The test's patcher, which puts the constructor back afterwards.
    pipeline_class : `type`
        `AstrometryPipeline` or `SpectroscopyPipeline`.

    Returns
    -------
    seen : `list` [`Drivers` or `None`]
        Filled in as pipelines are built; one entry per pipeline.
    """
    seen: list[Drivers | None] = []
    original_init = pipeline_class.__init__

    def recording_init(self: Any, *arguments: Any, **keywords: Any) -> None:
        """Note the drivers, then build the pipeline as usual."""
        seen.append(keywords.get("drivers"))
        original_init(self, *arguments, **keywords)

    monkeypatch.setattr(pipeline_class, "__init__", recording_init)
    return seen


def test_the_spectroscopy_helpers_pass_the_drivers_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """The tuner and the spectral frame check pass their drivers on.

    The tuner finds its star from the bright zero orders of a spectral frame
    (a zero order with a trail; no astrometry pipeline runs), and the
    dispersion geometry reader builds a spectroscopy pipeline. The pipeline
    must be built with the caller's `Drivers`, not a fresh built-in set.
    """
    from astrometricslib.pipelines.spectroscopy.pipeline import SpectroscopyPipeline
    from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_frame_check import (
        load_dispersion_geometry,
    )
    from astrometricslib.pipelines.spectroscopy.utilities.calibration_tuner import (
        SpectroscopyCalibrationTuner,
    )

    drivers = Drivers(plate_solve=FakePlateSolver(), simbad=field_simbad())
    spectroscopy_seen = record_pipeline_drivers(monkeypatch, SpectroscopyPipeline)

    # A real spectral frame: a zero order with a trail that starts 100 px
    # away, which is what the tuner's quick trail check looks for.
    spectral_truth = make_spectral_frame(
        zero_order_xy=(200.0, 200.0),
        angle_deg=0.0,
        trail_length_px=343,
        continuum_adu=250.0,
        lines=(),
        zero_order_flux_adu=4.0e5,
        sky_adu=150.0,
        seed=1,
        shape=SPECTRAL_SHAPE,
    )
    spectral_truth.image[:, 212:300] = 0.0
    spectral_configuration = SpectroscopyConfig(
        camera=CameraConfig(
            name="TestCam",
            pixel_size_um=3.76,
            sensor_width_px=SPECTRAL_SHAPE[1],
            sensor_height_px=SPECTRAL_SHAPE[0],
            sensor_min_wavelength=350.0,
            sensor_max_wavelength=900.0,
        ),
        grating_lines_per_mm=100.0,
        grating_distance_mm=16.5,
        dispersion_orientation="horizontal",
        dispersion_direction="positive",
        dispersion_start_px=100.0,
        dispersion_angle_degrees=0.0,
    )
    tuner = SpectroscopyCalibrationTuner(AppConfiguration(), drivers=drivers)
    star_x, star_y = tuner._resolve_calibration_star_position(
        SimpleNamespace(data=spectral_truth.image), spectral_configuration, None
    )
    load_dispersion_geometry("ZWO ASI 533MM Pro", drivers)

    assert spectroscopy_seen == [drivers]
    assert abs(star_x - spectral_truth.zero_order_xy[0]) < 3
    assert abs(star_y - spectral_truth.zero_order_xy[1]) < 3


def test_the_stack_noise_plate_solve_uses_the_injected_solver(field_image: str) -> None:
    """Solving a stack for its noise uses the fake solver and SIMBAD."""
    from astrometricslib.pipelines.stacking.post_processing import stack_noise

    # The fixture `no_stack_plate_solve` replaces the function; the real
    # one is kept on it.
    real_solve = stack_noise._plate_solve_stack_wcs.real_function  # type: ignore[attr-defined]
    solver, simbad = FakePlateSolver(), field_simbad()

    wcs, reason, wcs_source = real_solve(field_image, Drivers(plate_solve=solver, simbad=simbad))

    assert reason == ""
    assert wcs_source == "plate solve of the stack"
    assert len(solver.calls) == 1
    assert wcs is not None
    assert wcs.wcs.crval[1] == pytest.approx(FIELD_DEC_DEG)


def test_group_derotation_passes_the_drivers_to_the_trail_measurement(
    monkeypatch: pytest.MonkeyPatch, field_image: str
) -> None:
    """Measuring a group's trail tilt builds its pipeline with the drivers."""
    from astrometricslib.pipelines.spectroscopy.pipeline import SpectroscopyPipeline
    from astrometricslib.pipelines.stacking.processing.group_derotation import measure_trail_angle_degrees

    drivers = Drivers(plate_solve=FakePlateSolver())
    seen = record_pipeline_drivers(monkeypatch, SpectroscopyPipeline)

    measure_trail_angle_degrees(field_image, (40.0, 50.0), "ZWO ASI 533MM Pro", drivers)

    assert seen == [drivers]


def test_defaults_build_the_real_drivers() -> None:
    """With no drivers given, the built-in drivers are the ones built."""
    from astrometricslib._internal.drivers.astroquery_simbad_driver import AstroquerySimbadDriver
    from astrometricslib._internal.drivers.siril.astrometry.solve_driver import SirilPlateSolveDriver
    from astrometricslib._internal.drivers.siril.stacking.stacking_driver import SirilStackingDriver
    from astrometricslib.pipelines.astrometry.processing.star_identifier import StarIdentifier

    drivers = Drivers()
    assert isinstance(drivers.plate_solve_or_default(), SirilPlateSolveDriver)
    assert isinstance(drivers.stacking_or_default(), SirilStackingDriver)
    assert isinstance(drivers.simbad_or_default(), AstroquerySimbadDriver)

    astrometrics = astrometrics_with_drivers(AppConfiguration(), MagicMock())
    identifier = StarIdentifier(AppConfiguration(), drivers=astrometrics.processing._drivers)
    assert isinstance(identifier.solver, SirilPlateSolveDriver)
    assert isinstance(identifier.simbad, AstroquerySimbadDriver)
    assert not astrometrics.processing._drivers.any_chosen


def test_a_given_driver_is_used_and_the_others_stay_default() -> None:
    """A driver left out stays the built-in one when another is injected."""
    from astrometricslib._internal.drivers.astroquery_simbad_driver import AstroquerySimbadDriver
    from astrometricslib.pipelines.astrometry.processing.star_identifier import StarIdentifier

    solver = FakePlateSolver()
    astrometrics = astrometrics_with_drivers(AppConfiguration(), MagicMock(), plate_solve_driver=solver)
    identifier = StarIdentifier(AppConfiguration(), drivers=astrometrics.processing._drivers)

    assert identifier.solver is solver
    assert isinstance(identifier.simbad, AstroquerySimbadDriver)


def test_the_public_stacking_driver_is_the_built_in_one() -> None:
    """`drivers.get_stacking_driver` gives Siril, which opens and stops."""
    from astrometricslib._internal.drivers.siril.stacking.stacking_driver import SirilStackingDriver
    from astrometricslib.drivers import get_stacking_driver

    engine = get_stacking_driver()
    assert isinstance(engine, SirilStackingDriver)
    assert callable(engine.open_in_viewer)
    assert callable(engine.stop_running_programs)
