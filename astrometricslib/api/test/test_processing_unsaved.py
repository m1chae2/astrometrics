"""Purpose: Tests that a run with ``save=False`` leaves the library unchanged.

Description: One small library is built with made-up frames and run through
all six pipelines, the real code with a stand-in stacking program, plate
solver, picture step and SIMBAD. Then each pipeline runs with ``save=False``,
and a listing of every library file with its checksum, the databases
included, must be the same as before. Other tests cover a second program that
holds the library, a temporary stack as the input of the next pipeline, the
refusal to save a result of one, and the storage layer's own refusal.
"""

import hashlib
import json
import os
import sqlite3
from collections.abc import Generator
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import psutil
import pytest
from astropy.io import fits

from astrometricslib import Astrometrics, FrameRecord, Stack, Target
from astrometricslib._internal.drivers import StackingDriver, StackRunResult
from astrometricslib._internal.drivers.fits_access import update_first_header, write_library_image
from astrometricslib._internal.drivers.outside_services import host_state
from astrometricslib._internal.testing import add_target, astrometrics_with_drivers
from astrometricslib.api.test.test_driver_injection import FakePlateSolver, make_field_wcs
from astrometricslib.exceptions import (
    InvalidArgumentError,
    LibraryInUseError,
    NotFoundError,
    ProcessingError,
)
from astrometricslib.foundation import config as config_loader
from astrometricslib.foundation.config import AppConfiguration, get_configuration
from astrometricslib.foundation.paths import catalog_cache_directory
from astrometricslib.foundation.storage import library_files
from astrometricslib.foundation.storage.local_database import connect_db, connect_db_for_read
from astrometricslib.foundation.storage.process_locks import _release_library_claims
from astrometricslib.foundation.storage.test.test_library_claim import Holder
from astrometricslib.foundation.unsaved_run import is_scratch_path, unsaved_runs_directory
from astrometricslib.models.processing_results import RunResult
from astrometricslib.models.target import FrameCapture
from astrometricslib.pipelines.shared.target_records import save_run_target
from astrometricslib.pipelines.shared.unsaved_library import unsaved_library
from astrometricslib.pipelines.stacking.post_processing import preview_remake
from astrometricslib.test.synthetic import SyntheticStar, make_photometry_fits
from astrometricslib.test.synthetic.fake_simbad import FakeSimbad
from astrometricslib.test.synthetic.spectral_frame import make_spectral_frame
from astrometricslib.utilities.stack_preview_path import preview_path_for, processed_fits_path_for

IMAGE_SHAPE = (1100, 400)
FRAME_COUNT = 12
PIPELINES = ("stacking", "enhancement", "astrometry", "photometry", "spectroscopy", "asteroids")
CAMERA = "ZWO ASI 533MM Pro"


class AveragingStacker(StackingDriver):
    """A stacking program that averages the frames without lining them up.

    It writes where Siril's driver does: in the target's folder below the
    stacks folder of the settings in force.
    """

    name = "Average"

    def version(self) -> str:
        """Report a made-up version.

        Returns
        -------
        version : `str`
            ``"0"``.
        """
        return "0"

    def read_stack_artifacts(self, _stacked_path: str) -> dict[str, Any]:
        """Report that the program wrote no side files.

        Returns
        -------
        artifacts : `dict`
            Nothing about the frames.
        """
        return {"registration_frames": [], "rejected_pixel_fraction": None}

    def stack_batch(
        self, frames: list[Any], target_id: str, output_file: str, *_settings: Any, **_options: Any
    ) -> StackRunResult:
        """Write the average of the frames.

        Returns
        -------
        result : `StackRunResult`
            The stack.
        """
        folder = os.path.join(str(get_configuration().get_stacks_path()), "lights", target_id)
        library_files.make_folder(folder, exist_ok=True)
        path = os.path.join(folder, output_file)
        header = fits.Header()
        header["STACKCNT"] = len(frames)
        header["EXPTIME"] = 30.0 * len(frames)
        header["INSTRUME"] = CAMERA
        header["FOCALLEN"] = 405.0
        header["DATE-OBS"] = "2026-05-01T00:00:00"
        data = np.mean([fits.getdata(frame.path) for frame in frames], axis=0)
        write_library_image(path, data.astype(np.float32), header)
        return StackRunResult(stacked_path=path, diagnostics={}, engine_name=self.name)


def _write_preview(stacked_path: str, *_arguments: Any, **_options: Any) -> str:
    """Stand in for the picture step, which needs GraXpert and Siril.

    Returns
    -------
    path : `str`
        The picture.
    """
    write_library_image(processed_fits_path_for(stacked_path), fits.getdata(stacked_path))
    path = preview_path_for(stacked_path)
    with library_files.open_for_writing(path, "wb") as picture:
        picture.write(os.urandom(8))
    return path


def _make_frames(folder: Path) -> list[FrameRecord]:
    """Write image frames, one of them under clouds, and spectral frames.

    The spectral frames show some of the same stars, three with a trail.

    Returns
    -------
    frames : `list` [`FrameRecord`]
        The records.
    """
    folder.mkdir(parents=True)
    generator = np.random.default_rng(3)
    places = generator.uniform((15, 15), (IMAGE_SHAPE[1] - 15, IMAGE_SHAPE[0] - 15), (80, 2))
    fluxes = generator.uniform(20_000, 200_000, 80)
    stars = [
        SyntheticStar(float(x), float(y), flux_adu=float(flux), fwhm_px=3.0)
        for (x, y), flux in zip(places, fluxes, strict=True)
    ]
    trails = np.zeros(IMAGE_SHAPE)
    for x, y in ((80.0, 60.0), (190.0, 90.0), (320.0, 120.0)):
        stars.append(SyntheticStar(x, y, flux_adu=400_000.0, fwhm_px=3.0))
        # This camera's trails run up the picture, so the frame is transposed.
        trail = make_spectral_frame(
            (y, x),
            angle_deg=0.0,
            trail_length_px=900,
            zero_order_flux_adu=0.0,
            sky_adu=0.0,
            shape=IMAGE_SHAPE[::-1],
            add_noise=False,
        )
        trails += trail.image.T
    header = {"INSTRUME": CAMERA, "GAIN": 100, "FOCALLEN": 405.0}
    frames = []
    for index in range(FRAME_COUNT + 3):
        spectral, clouded = index >= FRAME_COUNT, index == FRAME_COUNT - 1
        path = folder / f"{'Spectrum' if spectral else 'Light'}_{index:02d}.fits"
        seen = stars[-16:] if spectral else stars
        if clouded:
            seen = [replace(star, flux_adu=star.flux_adu * 0.01) for star in stars]
        image = make_photometry_fits(
            path,
            seen,
            date_obs=f"2026-05-01T00:{index:02d}:00",
            exptime_s=30.0,
            shape=IMAGE_SHAPE,
            sky_adu=4000.0 if clouded else 500.0,
            seed=index,
            extra_header={**header, "FILTER": "Spectroscopy" if spectral else "L"},
        )
        if spectral:
            with fits.open(path, mode="update", memmap=False) as opened:
                opened[0].data = image + trails
        frames.append(_record(path, "Star Analyzer 200" if spectral else "Luminance", index))
    return frames


def _record(path: Path, filter_name: str, minute: int) -> FrameRecord:
    """Make the record of one frame.

    Returns
    -------
    record : `FrameRecord`
        A 30 second frame.
    """
    capture = FrameCapture(
        filter=filter_name,
        camera=CAMERA,
        exposure_s=30.0,
        gain=100,
        focal_length_mm=405.0,
        started_at=1_777_593_600.0 + 60.0 * minute,
    )
    return FrameRecord(path=str(path), capture=capture)


def _open(folder: Path, monkeypatch: pytest.MonkeyPatch) -> Astrometrics:
    """Open the library in a folder, with the stand-ins in place.

    Parameters
    ----------
    folder : `pathlib.Path`
        The folder that holds the library and its settings file.
    monkeypatch : `pytest.MonkeyPatch`
        Undoes the changes when the test or the module ends.

    Returns
    -------
    astrometrics : `Astrometrics`
        The library.
    """
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda _self: folder / "settings.toml")
    configuration = AppConfiguration()
    monkeypatch.setattr(config_loader, "_instance", configuration)
    # The real place, in the cache folder; the shared setup moves it.
    monkeypatch.setattr(
        host_state, "outside_state_path", lambda: Path(catalog_cache_directory()) / "outside_services.db"
    )
    monkeypatch.setattr(preview_remake, "write_stack_preview", _write_preview)
    return astrometrics_with_drivers(
        configuration,
        plate_solve_driver=FakePlateSolver(),
        stacking_driver=AveragingStacker(),
        simbad_driver=FakeSimbad(tap=None),
    )


def _build(folder: Path, camera_sections: str, monkeypatch: pytest.MonkeyPatch) -> Astrometrics:
    """Make a library with the target ``Field`` and its frames.

    Returns
    -------
    astrometrics : `Astrometrics`
        The library. No pipeline has run.
    """
    (folder / "library").mkdir()
    (folder / "settings.toml").write_text(
        # One process for each job, so that no pool is started.
        f"[\"Image Library\"]\npath = '{folder / 'library'}'\n\n"
        f'["Processing.Parallelism"]\nworkers_per_job = "1"\n\n{camera_sections}',
        encoding="utf-8",
    )
    astrometrics = _open(folder, monkeypatch)
    frames = _make_frames(folder / "library" / "frames" / "lights" / "Field")
    add_target(astrometrics, Target(id="Field", sky=_field_center(), frames=frames))
    return astrometrics


@pytest.fixture(scope="module")
def library_folder(tmp_path_factory: pytest.TempPathFactory, shipped_camera_sections: str) -> Generator[Path]:
    """Make a library in which every pipeline has run once.

    The tests share it: none of them may change it.

    Yields
    ------
    folder : `pathlib.Path`
        The folder with the settings file and ``library``.
    """
    folder = tmp_path_factory.mktemp("unsaved")
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path_factory.mktemp("cache")))
        astrometrics = _build(folder, shipped_camera_sections, monkeypatch)
        processing = astrometrics.processing
        target = astrometrics.targets.get("Field")
        # Without the clouded frame, so that it is still in its place.
        processing.stacking.run(target, target.frames[: FRAME_COUNT - 1])
        processing.stacking.run(target, [frame for frame in target.frames if frame.is_spectral])
        for name in ("astrometry", *PIPELINES[1:]):
            result = getattr(processing, name).run(_stack_for(target, name), force=True)
            assert (result.outcome, result.reason) == ("ran", ""), name
    _release_library_claims()
    yield folder


@pytest.fixture
def library(library_folder: Path, monkeypatch: pytest.MonkeyPatch) -> Astrometrics:
    """Open the shared library.

    Returns
    -------
    astrometrics : `Astrometrics`
        The library, with the target ``Field``.
    """
    return _open(library_folder, monkeypatch)


MEASURE_STARS = ("astrometry", "photometry", "spectroscopy")
"""The pipelines whose result has stars."""


def _field_center() -> Any:
    """Give the center of the made-up field.

    Returns
    -------
    center : `astropy.coordinates.SkyCoord`
        Where the stand-in solver says the frames point.
    """
    return make_field_wcs().pixel_to_world(IMAGE_SHAPE[1] / 2, IMAGE_SHAPE[0] / 2)


def _stack_for(target: Target, pipeline: str) -> Stack:
    """Give the stack a pipeline works on.

    Returns
    -------
    stack : `Stack`
        The spectral stack for spectroscopy, else the image stack.
    """
    return next(
        stack
        for stack in target.stacks
        if (stack.filter == "Star Analyzer 200") == (pipeline == "spectroscopy")
    )


def _run(astrometrics: Astrometrics, pipeline: str, **options: Any) -> RunResult:
    """Run one pipeline on the target ``Field``.

    Returns
    -------
    result : `RunResult`
        The result.
    """
    target = astrometrics.targets.get("Field")
    if pipeline == "stacking":
        frames = [frame for frame in target.frames if not frame.is_spectral]
        return astrometrics.processing.stacking.run(target, frames, **options)
    return getattr(astrometrics.processing, pipeline).run(_stack_for(target, pipeline), **options)


def _listing(folder: Path) -> dict[str, tuple[str, int]]:
    """List a library's files with their checksums and times.

    The list of jobs is left out, because a run with ``save=False`` is listed
    there, and so are the two helper files SQLite makes beside a database to
    read it.

    Returns
    -------
    listing : `dict`
        The checksum and change time by path.
    """
    listing = {}
    for path in sorted(folder.rglob("*")):
        if path.is_file() and not path.name.startswith("astrometrics_log.db"):
            if not path.name.endswith(("-wal", "-shm")):
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                listing[str(path.relative_to(folder))] = (digest, path.stat().st_mtime_ns)
    return listing


def _rows(folder: Path) -> dict[str, list[str]]:
    """Read every row of the library's databases, but for the jobs and logs.

    Returns
    -------
    rows : `dict` [`str`, `list` [`str`]]
        The rows by database and table. Provenance is in the logs database.
    """
    rows = {}
    for database in ("astrometrics.db", "frame_checks.db", "astrometrics_log.db"):
        with closing(sqlite3.connect(f"file:{folder / database}?mode=ro", uri=True)) as connection:
            names = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
            for (name,) in names:
                if name not in ("processing_jobs", "log_entries", "sqlite_sequence"):
                    found = connection.execute(f"SELECT * FROM {name}")  # ruff: ignore[suspicious-sql-string-construction]
                    rows[f"{database}:{name}"] = [repr(row) for row in found]
    return rows


def _settle(folder: Path) -> None:
    """Write what SQLite still keeps beside the databases into them."""
    for database in ("astrometrics.db", "frame_checks.db"):
        with closing(sqlite3.connect(folder / database)) as connection:
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def _state(target: Target) -> str:
    """Write a target with its private values as text.

    Returns
    -------
    state : `str`
        Everything a later save would look at.
    """
    return repr((
        target.model_dump(mode="json"),
        [stack._runs.model_dump(mode="json") for stack in target.stacks],
        [frame.__pydantic_private__ for frame in target.frames],
        [frame.quality.__pydantic_private__ for frame in target.frames],
    ))


@pytest.fixture
def other_program() -> Generator[Holder]:
    """Run a second process that holds the library, as the open app does.

    Yields
    ------
    holder : `Holder`
        The running holder.
    """
    running = Holder()
    try:
        yield running
    finally:
        running.stop()


@pytest.mark.parametrize("pipeline", PIPELINES)
@pytest.mark.usefixtures("other_program")
def test_an_unsaved_run_gives_the_result_and_changes_nothing(
    library: Astrometrics, library_folder: Path, pipeline: str
) -> None:
    """Every library file, row and held record is the same afterwards.

    Another program holds the library all the while, as the open app does.
    """
    folder = library_folder / "library"
    held = library.targets.get("Field")
    _settle(folder)
    files, rows, state = _listing(folder), _rows(folder), _state(held)
    assert any(name.endswith("_Stacked.fits") for name in files)
    assert any("spectra" in name for name in files)

    result = _run(library, pipeline, save=False)

    assert (result.outcome, result.reason) == ("ran", "")
    assert _listing(folder) == files
    assert _rows(folder) == rows
    assert _state(held) == state
    assert library.targets.get("Field") is held
    assert result.stack.stacked_image.startswith(unsaved_runs_directory())
    assert os.path.isfile(result.stack.stacked_image)
    summary = {"enhancement": "stacking"}.get(pipeline, pipeline)
    assert getattr(result.stack._runs, summary) is not None
    job = library.jobs.get(result.job.id)
    assert (job.job_type, job.status) == ("diagnostics", "completed")
    # The new light curves and spectra are read from the copy.
    assert bool(result.stars) == (pipeline in MEASURE_STARS)
    if pipeline == "photometry":
        assert any(star.light_curve is not None and len(star.light_curve) for star in result.stars)
    if pipeline == "spectroscopy":
        assert any(star.spectra for star in result.stars)
    # As a script gets the result through the open app.
    sent = RunResult.model_validate(json.loads(json.dumps(result.model_dump(mode="json"))))
    assert [star.id for star in sent.stars] == [star.id for star in result.stars]
    assert sent.stack.frames_stacked == result.stack.frames_stacked
    assert sent.stack.quality == result.stack.quality
    assert _listing(folder) == files


def test_a_run_that_saves_is_still_refused_while_another_program_holds_the_library(
    library: Astrometrics, other_program: Holder
) -> None:
    """Only ``save=False`` works then."""
    with pytest.raises(LibraryInUseError, match=str(other_program.process_id)):
        _run(library, "stacking", force=True)


def test_a_bad_frame_is_left_out_and_not_moved(
    tmp_path: Path, shipped_camera_sections: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The clouded frame stays in its folder and on the caller's target."""
    library = _build(tmp_path, shipped_camera_sections, monkeypatch)
    target = library.targets.get("Field")
    clouded = target.frames[FRAME_COUNT - 1].path

    result = _run(library, "stacking", save=False)

    assert result.stack.frames_stacked == FRAME_COUNT - 1
    assert result.stack.quality.frames_set_aside == 1
    assert os.path.isfile(clouded)
    assert clouded in [frame.path for frame in target.frames]
    assert any("their files were not moved" in note for note in result.notes)

    saved = _run(library, "stacking")
    assert not os.path.exists(clouded)
    assert saved.stack.quality.frames_set_aside == 1
    # The same frames give the same picture, saved or not.
    np.testing.assert_array_equal(
        fits.getdata(saved.stack.stacked_image), fits.getdata(result.stack.stacked_image)
    )
    assert saved.stack.quality == result.stack.quality


def test_a_temporary_stack_goes_through_every_pipeline(library: Astrometrics, library_folder: Path) -> None:
    """Each run starts from the result of the one before, all unsaved."""
    target = library.targets.get("Field")
    processing = library.processing
    _settle(library_folder / "library")
    files = _listing(library_folder / "library")

    stack = _run(library, "stacking", save=False).stack
    assert stack._runs.astrometry is None or stack._runs.astrometry.created_at < stack.created_at
    skipped = processing.photometry.run(stack, save=False)
    assert "needs astrometry" in skipped.reason

    solved = processing.astrometry.run(stack, save=False)
    assert solved.stack.wcs is not None
    assert len(solved.stack.detections) > 20
    assert solved.stack.stacked_image != stack.stacked_image
    # The input is not changed either.
    assert stack._runs.astrometry is not solved.stack._runs.astrometry

    for name in ("photometry", "asteroids", "enhancement"):
        result = getattr(processing, name).run(solved.stack, save=False)
        assert (result.outcome, result.reason) == ("ran", ""), name
    assert len(result.stack.pictures) == 1

    spectra = [frame for frame in target.frames if frame.is_spectral]
    spectral = processing.stacking.run(target, spectra, save=False).stack
    assert processing.spectroscopy.run(spectral, save=False).outcome == "ran"
    assert _listing(library_folder / "library") == files


@pytest.mark.parametrize("pipeline", PIPELINES[1:])
def test_a_temporary_stack_is_refused_by_a_run_that_saves(library: Astrometrics, pipeline: str) -> None:
    """The refusal comes before any work, and says what to do."""
    stack = _run(library, "astrometry", save=False).stack
    jobs = library.jobs.query(limit=0).total
    with pytest.raises(InvalidArgumentError, match="save=False"):
        getattr(library.processing, pipeline).run(stack)
    assert library.jobs.query(limit=0).total == jobs


def test_a_stack_whose_temporary_files_are_gone_says_so(library: Astrometrics) -> None:
    """The next run explains why it cannot find the stack."""
    from astrometricslib.pipelines.shared import unsaved_library as module

    stack = _run(library, "astrometry", save=False).stack
    module._kept_folders.pop().cleanup()
    with pytest.raises(NotFoundError, match="temporary files are gone"):
        library.processing.photometry.run(stack, save=False)


def test_a_failed_run_removes_its_folder(library: Astrometrics) -> None:
    """Nothing stays behind when the run raises."""
    target = library.targets.get("Field")
    with pytest.raises(InvalidArgumentError):
        library.processing.stacking.run(target, target.frames, save=False)
    assert os.listdir(unsaved_runs_directory()) == []


def test_the_folder_of_a_killed_program_is_removed(library: Astrometrics) -> None:
    """The next run clears it, and leaves that of a running program."""
    gone = max(psutil.pids()) + 100_000
    for owner in (gone, os.getppid()):
        os.makedirs(os.path.join(unsaved_runs_directory(), f"{owner}_x"))
    with unsaved_library(library.config):
        left = os.listdir(unsaved_runs_directory())
    assert f"{gone}_x" not in left
    assert f"{os.getppid()}_x" in left


def test_storage_refuses_a_library_write_of_an_unsaved_run(
    library: Astrometrics, library_folder: Path
) -> None:
    """A write that names a real library file raises and changes nothing."""
    folder = library_folder / "library"
    held = library.targets.get("Field")
    stack = _stack_for(held, "astrometry").stacked_image
    database = str(folder / "astrometrics.db")
    _settle(folder)
    files = _listing(folder)
    with unsaved_library(library.config) as config:
        # A linked file: the link may be replaced, its target not written.
        link = next(Path(config.get_stacks_path()).glob("lights/*/spectra/*.fits"))
        assert not is_scratch_path(link)
        # Windows makes hard links, whose other name is the library's file.
        hard = link.with_name("hard_link.fits")
        os.link(os.path.realpath(link), hard)
        assert not is_scratch_path(hard)
        for write in (
            lambda: save_run_target(library.targets, held),
            lambda: connect_db(database),
            lambda: update_first_header(stack, lambda header: header.set("NEWCARD", 1) is None),
            lambda: library_files.delete_file(stack),
            lambda: library_files.move(stack, os.path.join(config.get_library_path(), "x.fits")),
            lambda: library_files.open_for_writing(link, "wb"),
        ):
            with pytest.raises(ProcessingError, match="save=False"):
                write()
        with closing(connect_db_for_read(database)) as connection:
            with pytest.raises(sqlite3.OperationalError, match="readonly"):
                connection.execute("DELETE FROM targets")
        library_files.delete_file(link)
        library_files.delete_file(hard)
    assert _listing(folder) == files
