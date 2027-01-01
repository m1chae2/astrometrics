"""Purpose: Process the frames of the simulated evening and judge the results.

Description: The second half of ``test_integration_night_live.py``. It gives
the app's backend the real Siril, stacks and analyzes a target through the
calls the Image Processing screen sends, and checks what came out. It needs
only the running backend, so it also runs alone on the library of a finished
evening.

M 13's frames are the 10 real sample frames of the tutorial (5 Luminance,
5 Spectroscopy), delivered by the simulator in place of the pictures Ekos
saved. The second target's frames are drawn by INDI's camera simulator, which
draws stars but no spectra, so only its stacking and its position are checked.

The backend runs offline. Star names come from the stored catalog answers of
the picture check, and Siril gets its stand-in for StarNet2
(``astrometricslib/test/notebook_run``).
"""

import os
import re
import shutil
import subprocess
import sys
import time
import tomllib
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.wcs import WCS
from astropy.wcs.utils import proj_plane_pixel_scales

from astrometricslib._internal.drivers.siril.core.program import find_local_gaia_catalog
from backend.public_interface import AstrometricsApp
from simulator.test import evening_isolation as isolation

REPOSITORY = Path(__file__).resolve().parents[2]
SAMPLE_FRAMES = REPOSITORY / "documentation" / "notebooks" / "astrometrics" / "sample_data"
NOTEBOOK_RUN = REPOSITORY / "astrometricslib" / "test" / "notebook_run"
"""The picture check's stored catalog answers and StarNet2 stand-in."""

CATALOG_ANSWERS = NOTEBOOK_RUN / "catalog_answers"

GAIA_FOLDERS = [
    str(isolation.ACCOUNT_HOME / place)
    for place in (
        ".local/share/astrometrics/siril",
        ".local/share/siril",
        ".var/app/org.siril.Siril/data/siril",
    )
]
"""Where the account keeps Siril's Gaia catalog, which is only read."""

SETTINGS_TEMPLATE = REPOSITORY / "astrometricslib" / "astrometrics.config.example.toml"
CAMERA_SECTION = "Observatory.Camera.ZWO ASI533MM Pro"
GRATING_SETTINGS = (
    "dispersion_orientation",
    "dispersion_direction",
    "grating_lines_per_mm",
    "grating_distance_mm",
    "dispersion_start_px",
    "max_extraction_length_px",
)
"""The camera's settings that say where a star's spectrum lies. The simulated
world has none, because its own pictures show no spectra."""

SAMPLE_TARGET = "M 13"
SAMPLE_COUNT = 5
"""The sample frames of each kind: 5 Luminance and 5 Spectroscopy."""

SAMPLE_PLACE = SkyCoord("16h41m41.24s", "+36d27m35.5s")
"""M 13's catalog position (SIMBAD)."""

PIXEL_SCALE_ARCSEC = 206.265 * 3.76 / 405.0
"""3.76 um pixels behind 405 mm: the sample frames and the simulator alike."""

FLATPAK_SIRIL = "flatpak run --command=siril-cli org.siril.Siril"


def installed_siril() -> str | None:
    """Say which Siril this computer has.

    Returns
    -------
    program : `str` or `None`
        ``siril-cli``, ``flatpak``, or `None` without either.
    """
    if shutil.which("siril-cli"):
        return "siril-cli"
    places = [folder / "app" / "org.siril.Siril" for folder in isolation.FLATPAK_FOLDERS]
    return "flatpak" if shutil.which("flatpak") and any(place.is_dir() for place in places) else None


def siril_command(folder: Path, catalog: Path) -> str:
    """Give the command that starts Siril for a test's folder.

    A Flatpak Siril gets none of this computer's files, only the test's folder
    and the star catalog to read. The app asks Flatpak for all of them, and
    the later words here take that back. Nor does it start the documents
    portal, which would mount a folder into the run's folder and keep it from
    being removed.

    Parameters
    ----------
    folder : `pathlib.Path`
        The test's folder.
    catalog : `pathlib.Path`
        The Gaia catalog.

    Returns
    -------
    command : `str`
        The value of ``siril_executable``.
    """
    if installed_siril() == "siril-cli":
        return "siril-cli"
    return (
        f"flatpak run --no-documents-portal --nofilesystem=host --filesystem={folder.resolve()} "
        f"--filesystem={catalog.resolve()}:ro --command=siril-cli org.siril.Siril"
    )


def missing_for_processing() -> str | None:
    """Say what the processing lacks on this computer.

    Returns
    -------
    reason : `str` or `None`
        `None` when nothing is missing.
    """
    if installed_siril() is None:
        return "Siril is not installed."
    if find_local_gaia_catalog(GAIA_FOLDERS) is None:
        return "Siril's Gaia catalog is missing (build/linux/setup_siril_catalog.sh)."
    sample = sorted((SAMPLE_FRAMES / SAMPLE_TARGET).glob("M_13_Light_*.fits"))
    if len(sample) != 2 * SAMPLE_COUNT or min(path.stat().st_size for path in sample) < 1_000_000:
        return "The sample frames are missing (git lfs pull)."
    return None


def make_delivery_folder(folder: Path) -> dict[str, str]:
    """Make the folder of frames that the simulator delivers.

    It holds one subfolder for each target (`simulator.frame_source`), with
    links to the raw light frames only: the sample folder also holds stacks.

    Parameters
    ----------
    folder : `pathlib.Path`
        The new folder.

    Returns
    -------
    originals : `dict` [`str`, `str`]
        For each frame's own ``DATE-OBS``, its filter.
    """
    target = folder / SAMPLE_TARGET
    target.mkdir(parents=True)
    originals = {}
    for path in sorted((SAMPLE_FRAMES / SAMPLE_TARGET).glob("M_13_Light_*.fits")):
        (target / path.name).symlink_to(path)
        header = fits.getheader(path)
        originals[header["DATE-OBS"]] = header["FILTER"]
    return originals


def prepare_processing(config_path: Path, environment: dict[str, str], run_root: Path) -> None:
    """Give a backend that has not started yet Siril and the catalogs.

    It stops unless the world's libraries and the backend's folders lie in the
    test's folder. The camera gets the grating of the settings template, which
    took the sample frames. Siril gets the picture check's stand-in for
    StarNet2, so that the real program is never run.

    Parameters
    ----------
    config_path : `pathlib.Path`
        The world's settings file, a throwaway one.
    environment : `dict` [`str`, `str`]
        The backend's environment, with its own home and XDG folders.
    run_root : `pathlib.Path`
        The test's folder.
    """
    own = run_root.resolve()
    settings = config_path.read_text(encoding="utf-8")
    parsed = tomllib.loads(settings)
    places = [config_path, environment["HOME"], *(environment[name] for name in isolation.XDG_DEFAULTS)]
    places += [parsed["Image Library"][key] for key in ("path", "frames_path", "stacks_path")]
    places.append(parsed["Wayfinding Library"]["path"])
    outside = [str(place) for place in places if not Path(place).resolve().is_relative_to(own)]
    assert not outside, f"Not in the test's folder: {outside}"

    catalog = Path(find_local_gaia_catalog(GAIA_FOLDERS))
    line = f'siril_executable = "{siril_command(run_root, catalog)}"'
    section = '["Processing.Siril"]'
    settings, replaced = re.subn(r"(?m)^siril_executable = .*$", line, settings)
    if not replaced and section in settings:
        settings = settings.replace(section, f"{section}\n{line}", 1)
    elif not replaced:
        settings = f"{settings.rstrip()}\n\n{section}\n{line}\n"

    template = tomllib.loads(SETTINGS_TEMPLATE.read_text(encoding="utf-8"))[CAMERA_SECTION]
    grating = [f'{key} = "{template[key]}"' for key in GRATING_SETTINGS if key not in parsed[CAMERA_SECTION]]
    header = f'["{CAMERA_SECTION}"]'
    settings = settings.replace(header, "\n".join([header, *grating]), 1)
    config_path.write_text(settings, encoding="utf-8")

    linked = Path(environment["XDG_DATA_HOME"]) / "astrometrics" / "siril" / catalog.name
    linked.parent.mkdir(parents=True, exist_ok=True)
    if not linked.exists():
        linked.symlink_to(catalog)

    def run(*words: str) -> str:
        """Run one of the picture check's scripts in the backend's folders.

        Returns
        -------
        output : `str`
            What it printed.
        """
        return subprocess.run(
            [sys.executable, *words],
            env=environment,
            cwd=REPOSITORY,
            check=True,
            timeout=120,
            capture_output=True,
            text=True,
        ).stdout.strip()

    stand_in = run(str(NOTEBOOK_RUN / "starnet_stand_in.py"), "--install", str(run_root / "starnet"))
    siril_settings = Path(environment["HOME"]) / ".var/app/org.siril.Siril/config/siril/config.1.4.ini"
    siril_settings.parent.mkdir(parents=True, exist_ok=True)
    siril_settings.write_text(f"[core]\nstarnet_exe={stand_in}\n", encoding="utf-8")
    run(
        "-m",
        "astrometricslib.test.notebook_run.load_catalog_answers",
        str(CATALOG_ANSWERS),
        str(run_root),
    )


def siril_cores() -> set[int]:
    """List the processor cores the running Siril programs may use.

    Returns
    -------
    cores : `set` [`int`]
        Empty while no Siril runs.
    """
    cores: set[int] = set()
    for process in Path("/proc").iterdir():
        try:
            if process.name.isdigit() and (process / "comm").read_text().startswith("siril"):
                cores |= os.sched_getaffinity(int(process.name))
        except OSError:
            continue
    return cores


def library_frames(app: AstrometricsApp, target: str) -> list[Any]:
    """List a target's frames in the app's library.

    Returns
    -------
    frames : `list`
        The frame records.
    """
    library = app.astrometrics
    return list(library.targets.frames.query(library.targets.get(target)))


def job(app: AstrometricsApp, job_id: str) -> dict[str, Any]:
    """Read one job the way the job list does.

    Returns
    -------
    job : `dict`
        Its record.
    """
    return app.call("jobs:query", {"job_id": job_id})["job"]


def finished(step: Any, app: AstrometricsApp, job_id: str, what: str, look: Callable[[], None]) -> None:
    """Wait for a job to end well.

    Parameters
    ----------
    step : `test_integration_night_live.Step`
        The step, with its time limit.
    app : `AstrometricsApp`
        The app.
    job_id : `str`
        The job.
    what : `str`
        What the job makes, for the messages.
    look : `~collections.abc.Callable`
        Run at each look while waiting; it may fail the test.
    """

    def ended() -> dict[str, Any] | None:
        """Look once.

        Returns
        -------
        job : `dict` or `None`
            `None` while the job runs.
        """
        look()
        found = job(app, job_id)
        return found if found["status"] in ("completed", "failed", "cancelled") else None

    began = time.monotonic()
    found = step.until(ended, what, every_s=2.0)
    print(f"  {what}: {found['status']} after {time.monotonic() - began:.0f} s", flush=True)
    assert found["status"] == "completed", (
        f"{what} ended {found['status']}: {found.get('message')} {found.get('log_file_path')}"
    )


def stack_and_analyze(
    step: Any,
    app: AstrometricsApp,
    target: str,
    stages: Iterable[str],
    look: Callable[[], None] = lambda: None,
    again: bool = False,
) -> list[str]:
    """Stack all of a target's frames, then analyze it, as a person would.

    With both Luminance and spectral frames the app stacks and solves the
    Luminance first, then stacks the spectra.

    Parameters
    ----------
    step : `test_integration_night_live.Step`
        The step, with its time limit.
    app : `AstrometricsApp`
        The app.
    target : `str`
        The target.
    stages : `~collections.abc.Iterable` [`str`]
        The stages of Analyze Target.
    look : `~collections.abc.Callable`, optional
        Run at each look while waiting.
    again : `bool`, optional
        Stack although nothing changed, for a second run on one library.

    Returns
    -------
    stack_jobs : `list` [`str`]
        The jobs that stacked: the images', then the spectra's if any.
    """
    paths = [frame.path for frame in library_frames(app, target)]
    request: dict[str, Any] = {"target_id": target, "image_files": paths}
    if again:
        request["force"] = True
    started = app.call("processing:stack", request)
    assert started["status"] == "started", started
    stack_jobs = [started["job_id"]]
    finished(step, app, started["job_id"], f"The stack of {target}", look)
    if "spectra_job_id" in started:
        stack_jobs.append(started["spectra_job_id"])
        finished(step, app, started["spectra_job_id"], f"The spectra of {target}", look)
    analysis = app.call("analysis:analyze_image", {"target_id": target, "stages": list(stages)})
    finished(step, app, analysis["job_id"], f"The analysis of {target}", look)
    return stack_jobs


def check_calibration(app: AstrometricsApp, target: str, stack_jobs: list[str]) -> None:
    """Say what calibration a target's stacks got, and check none blanked them.

    The frame check that says it in advance takes too long to be followed
    through the app, so this reads the stack jobs' own log lines and the
    library's stored checks of the stacks.

    Parameters
    ----------
    app : `AstrometricsApp`
        The app.
    target : `str`
        The target.
    stack_jobs : `list` [`str`]
        The jobs that stacked it (`stack_and_analyze`).
    """
    for job_id in stack_jobs:
        tail = app.call("jobs:query", {"job_id": job_id, "detail": "log_tail", "lines": 1000})
        for line in tail["log_lines"]:
            if re.search(r"(?i)\b(darks?|flats?|bias(es)?|calibrat\w+)\b", line["text"]):
                print(f"  {line['text']}")
    rows = app.call("quality:query", {"target_id": target})
    wanted = ("stacking.flat_frame_count", "stacking.zero_pixel_fraction")
    wanted += ("stacking.negative_pixel_max_fraction",)
    found = [row for row in rows if row["metric"] in wanted]
    for row in found:
        print(f"  {row['metric']}: {row['value']} ({row['check_outcome'] or row['status']})")
    assert any(row["metric"] == "stacking.zero_pixel_fraction" for row in found), "No stack was checked."
    failed = [row for row in found if row["check_outcome"] == "failed"]
    assert not failed, f"Calibration damaged the stack of {target}: {failed}"


def remove_simulated_calibration(app: AstrometricsApp) -> None:
    """Take the simulated flats and bias frames out of the test's library.

    The camera simulator drew them, at gain 90. The library applies bias and
    flats of another gain to frames that have none of their own, with a
    warning, so M 13's real frames, at gain 0, would be divided by a made-up
    flat and have a made-up bias taken from them: its brightness would then
    mean nothing. The darks stay: at 1 s they fit no frame of 30 s. The
    library is the test's own and thrown away after.

    Parameters
    ----------
    app : `AstrometricsApp`
        The app.
    """
    frames = app.astrometrics.calibration.frames
    held = [frame for kind in ("flat", "bias") for frame in frames.query(kind=kind)]
    if held:
        listed = frames.delete(held)
        done = frames.delete(held, token=listed.token)
        assert done.outcome == "deleted" and not done.failed, done
    left = [frame.path for kind in ("flat", "bias") for frame in frames.query(kind=kind)]
    assert not left, f"Simulated calibration frames are left: {left}"
    print(f"Took {len(held)} simulated flats and bias frames out of the test's library.", flush=True)


def stacks_of(app: AstrometricsApp, target: str) -> list[dict[str, Any]]:
    """List a target's stacks as the screens get them.

    Returns
    -------
    stacks : `list` [`dict`]
        Newest first.
    """
    return app.call("target:get_files", {"target_id": target})["stacks"]


def center_of(stack_path: str) -> tuple[SkyCoord, list[float]]:
    """Read where a solved stack looks, and its pixel scale.

    Returns
    -------
    center, scales : `~astropy.coordinates.SkyCoord`, `list` [`float`]
        The middle of the picture, and arcseconds per pixel on each axis.
    """
    header = fits.getheader(stack_path)
    sky_map = WCS(header, naxis=2)
    assert sky_map.has_celestial, f"{stack_path} has no plate solution."
    center = sky_map.pixel_to_world((header["NAXIS1"] - 1) / 2, (header["NAXIS2"] - 1) / 2)
    return center, (proj_plane_pixel_scales(sky_map) * 3600.0).tolist()


def check_stack(app: AstrometricsApp, stack: dict[str, Any], count: int, place: SkyCoord) -> None:
    """Check that a stack holds the night's frames and is solved in place.

    Parameters
    ----------
    app : `AstrometricsApp`
        The app.
    stack : `dict`
        One stack of `stacks_of`.
    count : `int`
        The frames it must hold.
    place : `~astropy.coordinates.SkyCoord`
        Where it must look.
    """
    name = Path(stack["stacked_image"]).name
    assert stack["frames_stacked"] == count, f"{name} holds {stack['frames_stacked']} frames, not {count}."
    if stack["is_spectrum"]:
        return
    center, scales = center_of(stack["stacked_image"])
    off = center.separation(place)
    print(f"{name}: {count} frames, {off.to_value(u.arcmin):.1f} arcmin off, {scales[0]:.3f} arcsec/pixel")
    assert off < 10 * u.arcmin, f"{name} is solved {off.to_value(u.arcmin):.1f} arcmin away."
    assert all(abs(scale / PIXEL_SCALE_ARCSEC - 1) < 0.01 for scale in scales), f"{name}: {scales}"


def check_sample_target(app: AstrometricsApp) -> None:
    """Judge M 13: its stacks, star names, light curves and spectra."""
    stacks = stacks_of(app, SAMPLE_TARGET)
    assert sorted(stack["is_spectrum"] for stack in stacks) == [False, True], stacks
    for stack in stacks:
        check_stack(app, stack, SAMPLE_COUNT, SAMPLE_PLACE)

    library = app.astrometrics
    target = library.targets.get(SAMPLE_TARGET)
    measured = library.stars.query(target=target, has_photometry=True, limit=0).total
    with_spectra = library.stars.query(target=target, has_spectra=True, limit=0).total
    [image] = [stack for stack in stacks if not stack["is_spectrum"]]
    labels = app.call(
        "analysis:get_stack_identification",
        {"target_id": SAMPLE_TARGET, "stack_path": image["stacked_image"]},
    )["identification"]
    names = {key: labels[key] for key in ("named_count", "photometry_count", "spectroscopy_count")}
    print(f"{SAMPLE_TARGET}: {measured} light curves, {with_spectra} spectra, {names}")
    assert measured > 100, f"Only {measured} stars have a light curve."
    assert with_spectra >= 1, "No spectrum was extracted."

    # One point per Luminance frame, on the bright stars that every frame has.
    brightest = library.stars.query(target=target, has_photometry=True, limit=20)
    points = [
        len(app.call("astronomy:get", {"star_id": item.id})["photometry"]["brightness_magnitudes"])
        for item in brightest
    ]
    print(f"Points of 20 light curves: {points}")
    assert max(points) == SAMPLE_COUNT, points
    assert sum(number == SAMPLE_COUNT for number in points) >= 15, points

    assert names["named_count"], "No star was named from the stored catalog answers."
