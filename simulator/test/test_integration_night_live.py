"""Purpose: Prove that Astrometrics, KStars, PHD2 and INDI work together.

Description: One short evening with the real programs. The app's backend, run
as its own program, commands the Flatpak KStars (its Ekos part), the real PHD2
and INDI's simulators, all on free ports and a desktop bus of this test, with
a new library and settings in a temporary folder. The test talks to the app
the way its screens and scripts do (`AstrometricsApp`).

The evening, in order:

1. The operator lets the app command the telescope and calibrates the guider.
2. Flats, from the app's plan, with a pause and a resume among them.
3. "Cover the telescope": a target is added, then the darks and bias frames.
4. "Uncover the telescope": M 13 with Luminance and Spectroscopy, then M 39
   with Luminance. The simulator delivers the 10 real sample frames of M 13 in
   place of what Ekos saved (`simulator.frame_source`) and draws M 39.
5. While M 39 is imaged, M 13 is stacked and analyzed (`evening_processing`,
   with the real Siril), once its last frame is in the library. The
   simulated flats and bias are taken out of the library first.
6. After the night, every frame is in the library and M 39 is stacked and
   solved.

The other programs are not tested here. What is tested is the joint between
them and the app: that the right plan is handed over, that the app reacts to
what they answer, that it finds the files they save, and that the night's
frames come out as stacks and measurements. Meridian flips, the quality of
guiding and focus, and set starts are left out.

The site is made up and chosen from the present time, so that it is dark and
both targets are up at any date and hour. The test takes about 20 minutes, so
it runs only with ``ASTROMETRICS_LONG_LIVE=1``, as the ``integration night``
workflow sets it. It is skipped where KStars, PHD2, Siril, a star catalog or
the sample frames are missing; the workflow counts a skip as a failure.

Nothing of the user's is written (`evening_isolation`). Run it with a home
folder of its own, set before Python starts:

    HOME=$(mktemp -d ~/.cache/evening.XXXXXX) PYTEST_DEBUG_TEMPROOT=~/.cache \
        ASTROMETRICS_LONG_LIVE=1 .venv/bin/python -m pytest -s \
        simulator/test/test_integration_night_live.py

To run only the processing again, on the library of a finished evening, set
``ASTROMETRICS_EVENING_AGAIN`` to that evening's test folder (pytest keeps the
last three).

A failed run needs no second one: the steps and their times are in the output,
and `evening_record` writes the memory peaks and what the screens last showed.
"""

import json
import math
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Generator, Iterator
from contextlib import AbstractContextManager, contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.io import fits

from astrometricslib.arguments import observing_night_id
from backend.public_interface import AppRpcError, AppUnreachableError, AstrometricsApp
from simulator import ekos_options, kstars_launch, launch, phd2_launch, telescope_ssh
from simulator.fit.measurements import meridian_ra_degrees
from simulator.frame_source import DELIVERED_KEYWORD, FRAMES_VARIABLE
from simulator.guiding_operator import GUIDING, run_guiding_step
from simulator.observatory import (
    SITE_VARIABLE,
    GuiderKind,
    SimulatedObservatory,
    SimulationKind,
    choose_free_port,
    star_catalog_installed,
    unavailable_reason,
)
from simulator.source_choice import SIMULATED
from simulator.test import evening_isolation as isolation
from simulator.test import evening_processing as processing
from simulator.test.evening_record import Recorder
from simulator.test.telescope_support import private_bus
from wayfindinglib.drivers.ekos import dark_files, plan_files
from wayfindinglib.observation.execution import night_darks
from wayfindinglib.observation.planning.night_window import night_dark

REPOSITORY = Path(__file__).resolve().parents[2]

INDEX_FILES = "index-42*.fits"
"""The star indexes that Ekos solves a field of about 1.6 degrees with."""

CAMERA_NAME = "ZWO ASI533MM Pro"
"""The main camera of the test's settings, which the simulator plays."""

FLAT_COUNT = 8
"""A flat takes about a second here and a pause a few, so some are left."""
DARK_COUNT = 2
BIAS_COUNT = 2
DARK_EXPOSURE_S = 1.0
SAMPLE_EXPOSURE_S = 30.0
"""M 13's exposures, as long as those of the sample frames."""

SECOND_TARGET = "M 39"
SECOND_COUNT = 8
SECOND_EXPOSURE_S = 15.0
"""M 39's pictures take longer than it takes M 13's processing to start, and
less long than the processing."""

PLACES = {processing.SAMPLE_TARGET: (16.695, 36.46), SECOND_TARGET: (21.533, 48.43)}
"""Right ascension (hours) and declination (degrees), in the order taken."""

LOWEST_ALTITUDE_DEG = 20.0
"""Both targets stay at least this high while they are imaged."""

LONGEST_GAP_S = SECOND_EXPOSURE_S + 60.0
"""Between two of M 39's pictures: one exposure, a download and a dither."""

GUIDE_EXPOSURE_S = 1.0
"""Half the usual guide exposure, so that the calibration is quicker."""

MOUNT_DECLINATION_DEG = 20.0
"""Where the mount starts and the guider is calibrated: near the targets."""

STEPS_AT_A_TARGET = ("moving", "focusing", "aligning", "guiding", "imaging")
"""The app's steps once Ekos works on a target."""

# The longest each step may take.
START_LIMIT_S = 180
OPERATOR_LIMIT_S = 420
FLATS_LIMIT_S = 240
DARKS_LIMIT_S = 180
TARGETS_LIMIT_S = 900
LIBRARY_LIMIT_S = 120
PROCESSING_LIMIT_S = 900

SITE_LATITUDES_DEG = (40.0, 30.0, 50.0, 60.0, 65.0)
"""Not beyond the polar circle: without sunsets the app has no right dusk."""
SITE_ELEVATION_M = 1500.0


def height_and_hour_angle(latitude: float, longitude: float, moment: datetime, target: str) -> tuple:
    """Say how high a target stands and on which side of the meridian.

    Returns
    -------
    altitude, hour_angle : `float`
        Degrees; the hour angle is negative before the meridian.
    """
    ra_hours, dec = PLACES[target]
    hour_angle = (meridian_ra_degrees(moment.timestamp(), longitude) - ra_hours * 15.0 + 180) % 360 - 180
    sine = math.sin(math.radians(latitude)) * math.sin(math.radians(dec))
    sine += (
        math.cos(math.radians(latitude)) * math.cos(math.radians(dec)) * math.cos(math.radians(hour_angle))
    )
    return math.degrees(math.asin(sine)), hour_angle


def dark_site(now: datetime) -> tuple[str, str]:
    """Choose a made-up place where it is dark and both targets are up.

    It is dark now and for an hour more, both targets stay up, and
    neither crosses the meridian in the next 45 minutes, so nothing flips.
    The longitude sets the local time. The app names a night by the
    computer's time zone, so the zone of that longitude comes with it.

    Parameters
    ----------
    now : `~datetime.datetime`
        The present time, aware.

    Returns
    -------
    site, zone : `tuple` [`str`, `str`]
        The value of `SITE_VARIABLE`, and a value for ``TZ``.

    Raises
    ------
    AssertionError
        If no such place is found.
    """
    later = now + timedelta(minutes=45)
    # The places where both targets are high enough, best first. The cheap
    # tests come first: the dark is worked out for few of them.
    places = []
    for hours in range(-11, 12):
        if 7 < (now.hour + hours) % 24 < 17:
            continue
        for latitude in SITE_LATITUDES_DEG:
            seen = [
                [height_and_hour_angle(latitude, 15.0 * hours, at, target) for at in (now, later)]
                for target in PLACES
            ]
            if any((first[1] < 0) != (last[1] < 0) for first, last in seen):
                continue
            lowest = min(altitude for pair in seen for altitude, _angle in pair)
            if lowest >= LOWEST_ALTITUDE_DEG:
                places.append((lowest, latitude, hours))
    before = os.environ.get("TZ")
    try:
        for _lowest, latitude, hours in sorted(places, reverse=True):
            # The POSIX sign of a zone is the reverse of the usual one.
            zone = f"Etc/GMT{-hours:+d}" if hours else "Etc/GMT"
            os.environ["TZ"] = zone
            time.tzset()
            night = datetime.strptime(observing_night_id(now.timestamp()), "%Y-%m-%d").date()
            dusk, dawn, is_dark = night_dark(latitude, 15.0 * hours, SITE_ELEVATION_M, night)
            if is_dark and dusk <= now <= dawn - timedelta(minutes=60):
                return f"{latitude},{15.0 * hours},{SITE_ELEVATION_M:.0f}", zone
    finally:
        if before is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = before
        time.tzset()
    raise AssertionError(f"No made-up site has both targets up in the dark at {now:%Y-%m-%d %H:%M} UTC.")


def sexagesimal(value: float) -> str:
    """Write hours or degrees as ``+HH:MM:SS``, as a new target takes them.

    Returns
    -------
    text : `str`
        With a minus sign for a negative value.
    """
    total = round(abs(value) * 3600)
    return f"{'-' if value < 0 else ''}{total // 3600:02d}:{total % 3600 // 60:02d}:{total % 60:02d}"


@dataclass
class Step:
    """One named step of the evening, with its own time limit."""

    name: str
    limit_s: float
    app: AstrometricsApp | None
    deadline: float = 0.0

    def __post_init__(self) -> None:
        """Start the step's clock."""
        self.deadline = time.monotonic() + self.limit_s

    def until(self, condition: Callable[[], Any], what: str, every_s: float = 1.0) -> Any:
        """Wait for a condition within the step's time.

        Parameters
        ----------
        condition : `~collections.abc.Callable`
            Gives a true value once it holds.
        what : `str`
            What is awaited, for the failure message.
        every_s : `float`, optional
            Seconds between two looks.

        Returns
        -------
        value : `object`
            The value of the condition.
        """
        while True:
            if value := condition():
                return value
            if time.monotonic() > self.deadline:
                pytest.fail(
                    f"Step '{self.name}': {what} did not come within {self.limit_s:.0f} s. "
                    f"The app says: {self.session_words()}"
                )
            time.sleep(every_s)

    def session(self) -> dict[str, Any]:
        """Read the session the way the screens do.

        Returns
        -------
        session : `dict`
            The fields of the app's ``sequencer:status``.
        """
        assert self.app is not None
        return self.app.call("sequencer:status")

    def session_words(self) -> str:
        """Say in a line how the session stands.

        Returns
        -------
        words : `str`
            Its state, step, target and message.
        """
        if self.app is None:
            return "(the app does not run yet)"
        try:
            now = self.session()
        except (AppRpcError, AppUnreachableError) as error:
            return f"(it does not answer: {error})"
        return " | ".join(str(now.get(name)) for name in ("state", "step", "target_name", "message"))

    def paused_with(self, message: str) -> bool:
        """Say whether the session waits for you with these words.

        Returns
        -------
        is_waiting : `bool`
            Paused, showing the message, and offering Resume.
        """
        now = self.session()
        return now["state"] == "paused" and now["message"] == message and now["can"]["start"]


@contextmanager
def named_step(name: str, limit_s: float, app: AstrometricsApp | None, began_at: float) -> Generator[Step]:
    """Run one step of the evening, and name it in every failure.

    Parameters
    ----------
    name : `str`
        The step, as failures say it.
    limit_s : `float`
        The longest it may take.
    app : `AstrometricsApp` or `None`
        Asked how the session stands; `None` before the app runs.
    began_at : `float`
        When the evening began, on `time.monotonic`'s clock.

    Yields
    ------
    step : `Step`
        Waits within the step's time.
    """
    print(f"\n[{time.monotonic() - began_at:6.1f} s] Step: {name}", flush=True)
    step = Step(name, limit_s, app)
    try:
        yield step
    except Exception as error:
        error.add_note(f"In step '{name}'. The app says: {step.session_words()}")
        raise
    print(f"[{time.monotonic() - began_at:6.1f} s] Done: {name}", flush=True)


@dataclass
class Evening:
    """The programs of one evening, and what is read from them."""

    world: SimulatedObservatory
    app: AstrometricsApp
    guider_port: int = 0
    began_at: float = field(default_factory=time.monotonic)
    #: The sample frames' own ``DATE-OBS`` and filter.
    originals: dict[str, str] = field(default_factory=dict)

    @property
    def pictures(self) -> Path:
        """The picture folder of the simulated telescope computer."""
        return self.world.standin_home / "Pictures"

    def step(self, name: str, limit_s: float) -> AbstractContextManager[Step]:
        """Run one step with the app of this evening (`named_step`).

        Returns
        -------
        step : context manager
            Gives the `Step`.
        """
        return named_step(name, limit_s, self.app, self.began_at)

    def frames(self, folder: str) -> list[Path]:
        """List the saved frames below a folder of the telescope computer.

        Returns
        -------
        files : `list` [`pathlib.Path`]
            In the order of their names.
        """
        # Ekos writes a space of a target's name as an underscore.
        folders = {folder, folder.replace(" ", "_")}
        return sorted(path for name in folders for path in (self.pictures / name).rglob("*.fits"))

    def plan_file(self, name: str) -> str:
        """Read the newest file of a name that the app sent.

        Returns
        -------
        text : `str`
            Its content.
        """
        plans = self.pictures / ".astrometrics-plans"
        found = sorted(plans.rglob(name), key=lambda path: path.stat().st_mtime)
        assert found, f"The app sent no {name} to the telescope computer."
        return found[-1].read_text(encoding="utf-8")


def date_taken(path: Path) -> datetime:
    """Read when a saved frame began.

    Returns
    -------
    moment : `~datetime.datetime`
        Its ``DATE-OBS``, which is in UTC.
    """
    return datetime.fromisoformat(fits.getheader(path, memmap=False)["DATE-OBS"]).replace(tzinfo=UTC)


def require_the_programs(home: Path) -> None:
    """Skip where a program or file is missing; give KStars its star indexes.

    Parameters
    ----------
    home : `pathlib.Path`
        The home folder of the test's KStars.
    """
    if reason := kstars_launch.why_not() or unavailable_reason(include_overlay=False):
        pytest.skip(f"The simulator with KStars cannot run: {reason}")
    if reason := phd2_launch.phd2_missing_reason():
        pytest.skip(f"PHD2 cannot run: {reason}")
    place = Path(telescope_ssh.FLATPAK_FOLDER) / ekos_options.INDEX_FOLDER
    indexes = sorted((isolation.ACCOUNT_HOME / place).glob(INDEX_FILES))
    if not indexes or not star_catalog_installed():
        pytest.skip("The star index files or the star catalog are not installed.")
    if reason := processing.missing_for_processing():
        pytest.skip(reason)
    (home / place).mkdir(parents=True)
    for index in indexes:
        shutil.copy2(index, home / place)


def backend_environment(record: launch.World, folder: Path, home: Path, port: int) -> dict[str, str]:
    """Give the environment the app's backend runs in, inside the world.

    It is the launcher's (`simulator.launch.world_environment`), with a new
    home folder and without the test switches, which would make the app use an
    INDI stand-in of its own instead of the INDI server. It never asks an
    online service.

    Parameters
    ----------
    record : `simulator.launch.World`
        The world's folder, settings file and variables.
    folder : `pathlib.Path`
        A short folder for the backend's run-time files.
    home : `pathlib.Path`
        The backend's home folder, which a Flatpak Siril can read.
    port : `int`
        The port the backend listens on, on this computer only.

    Returns
    -------
    environment : `dict` [`str`, `str`]
        The variables of the backend program.
    """
    base = {
        name: value
        for name, value in os.environ.items()
        if name not in ("ASTROMETRICS_TESTING", "ASTROMETRICS_FAST_TEST")
    }
    # Also the folders the world's variables replace: what is noted as the
    # "real" ones must be these, not the user's.
    home.mkdir(exist_ok=True)
    base.update(HOME=str(home), XDG_RUNTIME_DIR=str(folder))
    for name in ("CONFIG", "DATA", "STATE", "CACHE"):
        base[f"XDG_{name}_HOME"] = str(home / name.lower())
    environment = launch.world_environment(base, record, base)
    environment.update(
        ASTROMETRICS_PORT=str(port),
        ASTROMETRICS_BIND_HOST="127.0.0.1",
        ASTROMETRICS_OFFLINE="1",
        PYTHONPATH=f"{REPOSITORY}{os.pathsep}{environment.get('PYTHONPATH', '')}",
    )
    return environment


def app_cores() -> set[int]:
    """Choose the processor cores of the app and its Siril: half of them.

    The other half stays free for KStars, PHD2 and the simulators, which must
    not be starved while Siril runs.

    Returns
    -------
    cores : `set` [`int`]
        At least two.
    """
    available = sorted(os.sched_getaffinity(0))
    return set(available[: max(2, len(available) // 2)])


def app_process(group: int) -> int:
    """Find the backend among the programs of its process group.

    Parameters
    ----------
    group : `int`
        The process group it was started in.

    Returns
    -------
    process_id : `int`
        The Python program that runs the app, not the screen around it.

    Raises
    ------
    AssertionError
        If it is not running.
    """
    for process in Path("/proc").iterdir():
        if not process.name.isdigit():
            continue
        try:
            words = (process / "cmdline").read_bytes().split(b"\0")
            is_ours = os.getpgid(int(process.name)) == group
        except OSError:
            continue
        if is_ours and b"backend.main_backend" in words and words[0] == sys.executable.encode():
            return int(process.name)
    raise AssertionError("The app's backend is not running.")


def stop_group(backend: subprocess.Popen) -> None:
    """End the backend and every program it was started with."""
    for sent, wait_s in ((signal.SIGTERM, 30.0), (signal.SIGKILL, 10.0)):
        with suppress(ProcessLookupError):
            os.killpg(backend.pid, sent)
        with suppress(subprocess.TimeoutExpired):
            backend.wait(timeout=wait_s)
            return


@contextmanager
def running_app(
    record: launch.World, folder: Path, run_folder: Path, port: int, step: Step, recorder: Recorder
) -> Generator[AstrometricsApp]:
    """Run the app's backend as its own program, and stop it after.

    Parameters
    ----------
    record : `simulator.launch.World`
        The world it runs in.
    folder : `pathlib.Path`
        The test's folder, where its home folder is made.
    run_folder : `pathlib.Path`
        A short folder for its run-time files.
    port : `int`
        The port it listens on.
    step : `Step`
        The step of its start, with the time limit.
    recorder : `Recorder`
        Records this app while it runs.

    Yields
    ------
    app : `AstrometricsApp`
        The app, which answers and writes only inside the test's folder.
    """
    environment = backend_environment(record, run_folder, folder / "app_home", port)
    processing.prepare_processing(record.config_path, environment, folder)
    logs = record.root / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    cores = app_cores()
    command = [sys.executable, "-u", "-m", "backend.main_backend"]
    # Siril needs a screen. It gets one of its own, never the desktop's.
    if screen := shutil.which("xvfb-run"):
        command = [screen, "--auto-servernum", *command]
        environment.pop("DISPLAY", None)
        environment.pop("WAYLAND_DISPLAY", None)
    with (logs / "backend.log").open("ab") as log:
        backend = subprocess.Popen(
            command,
            env=environment,
            cwd=REPOSITORY,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            # Inherited by Siril, whose thread count follows it.
            preexec_fn=lambda: os.sched_setaffinity(0, cores),
        )
    recorder.app_group = backend.pid
    try:
        app = AstrometricsApp(host="127.0.0.1", port=port, timeout=90.0)
        step.until(lambda: backend.poll() is not None or app.is_ready(), "The app's answer")
        assert backend.poll() is None, "The app's backend ended at its start; see logs/backend.log."
        isolation.require_own_folders(app, app_process(backend.pid), folder)
        recorder.app = app
        yield app
    finally:
        recorder.write_state()
        recorder.app = None
        stop_group(backend)


def save_ekos_logs(logs: Path) -> None:
    """Keep what Ekos's tools said, beside the other logs of the world.

    Parameters
    ----------
    logs : `pathlib.Path`
        The world's log folder.
    """
    for tool in ("Scheduler", "Capture", "Align", "Guide", "Focus", "Mount"):
        words = ["busctl", "--user", "--json=short", "--auto-start=no", "get-property", "org.kde.kstars"]
        words += [f"/KStars/Ekos/{tool}", f"org.kde.kstars.Ekos.{tool}", "logText"]
        with suppress(OSError, subprocess.SubprocessError, ValueError, KeyError):
            reply = subprocess.run(words, capture_output=True, text=True, check=True, timeout=20)
            # The newest line comes first.
            lines = reversed(json.loads(reply.stdout)["data"])
            (logs / f"ekos_{tool.lower()}.log").write_text("\n".join(lines) + "\n", encoding="utf-8")


def require_a_folder_on_disk(folder: Path) -> None:
    """Stop unless the test's folder is one that Siril can read.

    A Flatpak program has a ``/tmp`` of its own, and on many computers
    ``/tmp`` is held in memory, which the night's frames would fill.
    """
    if folder.resolve().is_relative_to("/tmp"):
        pytest.fail("Set PYTEST_DEBUG_TEMPROOT to a folder on disk: Siril cannot read /tmp.")


def require_a_sealed_process(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stop unless the account's folders are out of reach, then find programs.

    Flatpak programs installed for the account are looked for where they are,
    although ``HOME`` points elsewhere.
    """
    if names := isolation.unsealed():
        pytest.fail(f"Point {', '.join(names)} away from your own folders before Python starts.")
    monkeypatch.setattr(kstars_launch, "FLATPAK_FOLDERS", isolation.FLATPAK_FOLDERS)
    if isolation.FLATPAK_FOLDERS[0].is_dir():
        monkeypatch.setenv("FLATPAK_USER_DIR", str(isolation.FLATPAK_FOLDERS[0]))


@pytest.fixture
def evening(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Evening]:
    """Start the telescope and the app of one evening, and end them after.

    Yields
    ------
    evening : `Evening`
        The world is up and the app answers.
    """
    require_a_sealed_process(monkeypatch)
    require_a_folder_on_disk(tmp_path)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.delenv(kstars_launch.KSTARS_VARIABLE, raising=False)
    # One that is open for other work is not in the way here: this one has
    # its own home folder and bus.
    monkeypatch.setattr(kstars_launch, "kstars_is_open", lambda: False)
    require_the_programs(home)
    began = time.monotonic()
    originals = processing.make_delivery_folder(tmp_path / "frames")
    print(f"\nThe frames to deliver were ready in {time.monotonic() - began:.0f} s.", flush=True)
    monkeypatch.setenv(FRAMES_VARIABLE, str(tmp_path / "frames"))
    site, zone = dark_site(datetime.now(UTC))
    monkeypatch.setenv(SITE_VARIABLE, site)
    monkeypatch.setenv("TZ", zone)
    time.tzset()
    with private_bus() as address, tempfile.TemporaryDirectory(prefix="astro-run-") as run_folder:
        monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", address)
        for running in run_evening(tmp_path, home, Path(run_folder), site):
            running.originals = originals
            yield running
    monkeypatch.undo()
    time.tzset()


def run_evening(folder: Path, home: Path, run_folder: Path, site: str) -> Iterator[Evening]:
    """Run the world and the app's backend while the evening goes on.

    Parameters
    ----------
    folder : `pathlib.Path`
        The test's folder.
    home : `pathlib.Path`
        The home folder of the test's KStars.
    run_folder : `pathlib.Path`
        A short folder for the backend's run-time files.
    site : `str`
        The made-up site, as `SITE_VARIABLE` holds it.

    Yields
    ------
    evening : `Evening`
        The world is up and the app answers.
    """
    instance = phd2_launch.choose_instance()
    assert instance is not None, "No PHD2 port is free."
    guider_port = phd2_launch.event_port(instance)
    # The camera simulator asks the app for this: which frames to deliver.
    port = choose_free_port()
    world = SimulatedObservatory(
        folder / "world",
        SimulationKind.SIMULATED_SKY,
        choose_free_port(),
        guider_port,
        capture_by_app=True,
        kstars=True,
        guider=GuiderKind.PHD2,
        controller_settings={"exposure_s": GUIDE_EXPOSURE_S},
        backend_port=port,
    )
    world.kstars_home = home
    # On M 13's side of the meridian, so that nothing flips on the way there.
    latitude, longitude = (float(part) for part in site.split(",")[:2])
    _altitude, hour_angle = height_and_hour_angle(latitude, longitude, datetime.now(UTC), "M 13")
    meridian_hours = meridian_ra_degrees(time.time(), longitude) / 15.0
    world.start_ra_hours = (meridian_hours - math.copysign(1.0, hour_angle)) % 24.0
    world.start_dec_degrees = MOUNT_DECLINATION_DEG
    began_at = time.monotonic()
    with Recorder(folder / "records", PLACES) as recorder:
        try:
            with named_step("Start the telescope", START_LIMIT_S, None, began_at) as step:
                world.start()
                world.wait_ready(timeout=step.limit_s)
                assert "kstars" in world._processes, "KStars was not started; see logs/kstars.log."
                assert world.phd2 is not None, f"The real PHD2 was not started: {world.notes}"
            record = launch.World(
                root=world.root,
                source=SIMULATED,
                config_path=world.config_path,
                variables=world.environment(),
            )
            keep_for_again(folder, record)
            with named_step("Start the app", START_LIMIT_S, None, began_at) as step:
                application = running_app(record, folder, run_folder, port, step, recorder)
                app = application.__enter__()
            try:
                yield Evening(world, app, guider_port, began_at)
            finally:
                save_ekos_logs(world.root / "logs")
                application.__exit__(None, None, None)
        finally:
            world.stop()


def keep_for_again(folder: Path, record: launch.World) -> None:
    """Note what a later run needs to run the app on this library again."""
    kept = {
        "root": str(record.root),
        "config_path": str(record.config_path),
        "variables": dict(record.variables),
    }
    (folder / "evening.json").write_text(json.dumps(kept), encoding="utf-8")


def the_app_takes_command(evening: Evening) -> None:
    """Play the operator: equipment, command of the telescope, calibration."""
    with evening.step("The app takes command", OPERATOR_LIMIT_S) as step:
        port = int(evening.app.base_url.rsplit(":", 1)[1])
        # M 13 at its own place. The world would add it where its mount starts,
        # which this evening moves, and the app solves a stack from there.
        sample = processing.SAMPLE_TARGET
        outcome = launch.run_operator_step(port, [(sample, *PLACES[sample])])
        assert outcome["error"] is None, outcome
        assert {"MOUNT_CONTROL", "CAPTURE_ORCHESTRATION", "AUTOGUIDING"} <= set(outcome["allowed"]), outcome
        # As in Settings: which of the listed cameras and telescopes is used.
        equipment = evening.app.astrometrics.equipment
        [configuration] = [item for item in equipment.query() if item.camera.name == CAMERA_NAME]
        equipment.set_default(configuration)
        # As at a real telescope, the guider has been calibrated before.
        deadline = step.deadline
        guiding = run_guiding_step(evening.world.phd2, lambda: time.monotonic() > deadline)
        assert guiding.status == GUIDING, guiding.detail
        evening.app.call("guiding:stop")


def flats_with_a_pause(evening: Evening) -> None:
    """Take the flats of the app's plan, with a pause and a resume."""
    app = evening.app
    with evening.step("Flats, with a pause and a resume", FLATS_LIMIT_S) as step:
        rows = [
            {"frame_type": "FLAT", "filter": "Luminance", "exposure_s": None, "count": FLAT_COUNT},
            {"frame_type": "DARK", "exposure_s": DARK_EXPOSURE_S, "count": DARK_COUNT},
            {"frame_type": "BIAS", "exposure_s": None, "count": BIAS_COUNT},
        ]
        app.call("plan:edit_schedule", {"calibration": rows})
        app.call("sequencer:begin")
        step.until(lambda: step.paused_with(night_darks.PUT_LIGHT), f"'{night_darks.PUT_LIGHT}'")
        assert evening.frames("Flat") == [], "A flat was taken before Resume."

        # The plan that was handed over: the flats to their level, then what
        # is taken with the telescope covered.
        flat_list = evening.plan_file(dark_files.FLAT_SEQUENCE_NAME)
        assert re.findall(r"<Type>(Flat|Dark|Bias)</Type><Count>(\d+)<", flat_list) == [
            ("Flat", str(FLAT_COUNT))
        ]
        assert "<Filter>Luminance</Filter>" in flat_list
        level = int(re.search(r"<Type>ADU</Type><Value>(\d+)</Value>", flat_list)[1])
        tolerance = int(re.search(r"<Tolerance>(\d+)</Tolerance>", flat_list)[1])
        # Half of the camera's full scale (the settings of the test's camera).
        assert level == round(65532 * night_darks.FLAT_TARGET_FRACTION.default)
        covered_list = evening.plan_file(dark_files.SEQUENCE_NAME)
        jobs = re.findall(
            r"<Exposure>([^<]+)</Exposure>.*?<Type>(\w+)</Type><Count>(\d+)<", covered_list, re.DOTALL
        )
        assert [(kind, float(exposure), int(count)) for exposure, kind, count in jobs] == [
            ("Dark", DARK_EXPOSURE_S, DARK_COUNT),
            ("Bias", dark_files.BIAS_EXPOSURE_S, BIAS_COUNT),
        ]

        app.call("sequencer:begin")
        step.until(lambda: evening.frames("Flat"), "The first flat", every_s=0.2)
        app.call("sequencer:pause")
        step.until(lambda: step.session()["state"] == "paused", "The pause")
        count_at_pause = len(evening.frames("Flat"))
        assert count_at_pause < FLAT_COUNT, "Every flat was taken before the pause took effect."
        time.sleep(6.0)
        assert len(evening.frames("Flat")) == count_at_pause, "A flat was taken during the pause."
        assert step.session()["state"] == "paused"

        app.call("sequencer:begin")
        step.until(lambda: step.paused_with(night_darks.COVER), f"'{night_darks.COVER}'")
        flats = evening.frames("Flat")
        assert len(flats) == FLAT_COUNT, [path.name for path in flats]
        for path in flats:
            with fits.open(path, memmap=False) as hdus:
                header, data = hdus[0].header, hdus[0].data
                median, mean = float(np.median(data)), float(np.mean(data))
            assert path.name.startswith("Flat1_Luminance_"), path.name
            assert (header["FRAME"], header["FILTER"]) == ("Flat", "Luminance")
            print(f"flat {header['EXPTIME']} s: median {median:.0f}, mean {mean:.0f}, level {level}")
            # Ekos takes the exposure whose mean is within its tolerance of the
            # level. The median of the simulator's even light lies within a
            # thousandth of the level from the mean (measured: 4 ADU).
            assert abs(median - level) <= tolerance + level / 1000, f"{path.name}: median {median:.0f}"
        # The app tells "too bright" from "too dim" by the words of this log.
        save_ekos_logs(evening.world.root / "logs")
        said = (evening.world.root / "logs" / "ekos_capture.log").read_text(encoding="utf-8")
        assert night_darks._LEVEL.search(said) or "image is saturated" in said


def darks_and_bias_after_the_cover(evening: Evening) -> None:
    """Add a target while the app waits for the cover, then take the rest."""
    app = evening.app
    with evening.step("Cover the telescope: darks and bias", DARKS_LIMIT_S) as step:
        plan_tonight(app, processing.SAMPLE_TARGET, PLAN[processing.SAMPLE_TARGET])
        time.sleep(3.0)
        assert step.paused_with(night_darks.COVER), "Adding a target ended the wait for the cover."
        assert evening.frames("Dark") + evening.frames("Bias") == [], "Taken before Resume."

        app.call("sequencer:begin")
        step.until(lambda: step.paused_with(night_darks.UNCOVER), f"'{night_darks.UNCOVER}'")
        darks, biases = evening.frames("Dark"), evening.frames("Bias")
        assert (len(darks), len(biases)) == (DARK_COUNT, BIAS_COUNT), (darks, biases)
        for path in darks:
            header = fits.getheader(path, memmap=False)
            assert (header["FRAME"], header["EXPTIME"]) == ("Dark", DARK_EXPOSURE_S)
        flat_level = float(np.median(fits.getdata(evening.frames("Flat")[0], memmap=False)))
        for path in biases:
            header = fits.getheader(path, memmap=False)
            level = float(np.median(fits.getdata(path, memmap=False)))
            print(f"bias exposure {header['EXPTIME']} s, median {level:.0f}")
            assert header["FRAME"] == "Bias"
            # The camera takes its shortest exposure instead of the one sent.
            assert header["EXPTIME"] <= 0.01
            assert level < flat_level / 10, f"{path.name} was not taken in the dark."
        assert evening.frames(processing.SAMPLE_TARGET) == [], "Begun before the telescope was uncovered."


def plan_tonight(app: AstrometricsApp, name: str, rows: list[tuple[str, float, int]]) -> None:
    """Put a target on tonight with light frames.

    Parameters
    ----------
    app : `AstrometricsApp`
        The app.
    name : `str`
        A target of the library.
    rows : `list` [`tuple`]
        Filter, seconds and count of each row.
    """
    exposures = [
        {"frame_type": "LIGHT", "filter": filter_name, "exposure_s": seconds, "count": count}
        for filter_name, seconds, count in rows
    ]
    observation = app.call("plan:create_observation", {"target": name, "exposures": exposures})
    app.call("plan:add_to_tonight", {"observation_id": observation["id"]})


PLAN = {
    processing.SAMPLE_TARGET: [
        ("Luminance", SAMPLE_EXPOSURE_S, processing.SAMPLE_COUNT),
        ("Star Analyzer 200", SAMPLE_EXPOSURE_S, processing.SAMPLE_COUNT),
    ],
    SECOND_TARGET: [("Luminance", SECOND_EXPOSURE_S, SECOND_COUNT)],
}
"""Each target's rows: filter, seconds and count, in the order taken."""


def guider_state(port: int) -> str:
    """Ask PHD2 what it is doing; it says so to each program that connects.

    Returns
    -------
    state : `str`
        Such as ``Guiding``, ``Stopped`` or ``LostLock``.
    """
    with socket.create_connection(("127.0.0.1", port), timeout=10) as connection:
        for line in connection.makefile("r", encoding="utf-8"):
            event = json.loads(line)
            if event.get("Event") == "AppState":
                return event["State"]
    return "no answer"


@dataclass
class Watch:
    """What is seen of the night while something else is waited for."""

    step: Step
    evening: Evening
    steps: list[tuple[str, str]] = field(default_factory=list)
    guider: list[tuple[datetime, str]] = field(default_factory=list)
    cores: set[int] = field(default_factory=set)

    def look(self) -> None:
        """Look once: the session goes on, and what it and Siril are doing."""
        now = self.step.session()
        assert now["state"] != "paused" and not now["failed"], f"The imaging stopped: {now}"
        self.cores |= processing.siril_cores()
        if now["state"] == "done":
            return
        self.steps.append((now["target_name"] or "", now["step"] or ""))
        if self.steps[-1] == (SECOND_TARGET, "imaging"):
            state = guider_state(self.evening.guider_port)
            self.guider.append((datetime.now(UTC), state))

    def guider_between(self, start: datetime, end: datetime) -> set[str]:
        """Give what the guider said from one moment to another.

        Ekos stops the guider with the last picture, a moment before the
        session leaves its imaging step. So the pictures set the limits.

        Returns
        -------
        states : `set` [`str`]
            Such as ``Guiding``.
        """
        return {state for moment, state in self.guider if start <= moment <= end}


def two_targets_and_the_first_processed_meanwhile(evening: Evening) -> None:
    """Take both targets, and process M 13 while M 39 is imaged."""
    app = evening.app
    sample = processing.SAMPLE_TARGET
    with evening.step("Uncover the telescope: two targets", TARGETS_LIMIT_S) as step:
        ra_hours, dec = PLACES[SECOND_TARGET]
        app.call(
            "target:create",
            {"target_id": SECOND_TARGET, "ra": sexagesimal(ra_hours), "dec": sexagesimal(dec)},
        )
        plan_tonight(app, SECOND_TARGET, PLAN[SECOND_TARGET])
        assert step.paused_with(night_darks.UNCOVER), "Adding a target ended the wait."

        app.call("sequencer:begin")
        # The app answers before it is done; Ekos at work says it.
        step.until(lambda: step.session()["step"] in STEPS_AT_A_TARGET, "The first target")
        # The plan handed over: both targets in order, each with its rows.
        schedule = evening.plan_file(plan_files.SCHEDULE_NAME)
        assert [name for name, _sequence in plan_files.names_of(schedule)] == list(PLAN)
        for name, rows in PLAN.items():
            sent = plan_files.read_sequence(evening.plan_file(f"*-t{name.encode().hex()}.esq"))
            assert [(row.exposure_s, row.count) for row in sent] == [row[1:] for row in rows]
            filters = [row.filter_name for row in sent]
            print(f"{name}: the wheel's filters {filters}")
            assert len(set(filters)) == len(rows), filters

        wanted = 2 * processing.SAMPLE_COUNT
        step.until(
            lambda: len(processing.library_frames(app, sample)) == wanted,
            f"All {wanted} frames of {sample} in the library",
            every_s=2.0,
        )
        check_delivered(evening)

    with evening.step(f"{sample} is processed while {SECOND_TARGET} is imaged", PROCESSING_LIMIT_S) as step:
        watch = Watch(step, evening)
        the_calibration_frames_are_in_the_library(evening, step)
        processing.remove_simulated_calibration(app)
        held_before = len(processing.library_frames(app, SECOND_TARGET))
        began = datetime.now(UTC)
        stack_jobs = processing.stack_and_analyze(
            step, app, sample, ("astrometry", "photometry", "spectroscopy"), watch.look
        )
        ended = datetime.now(UTC)
        held_after = len(processing.library_frames(app, SECOND_TARGET))
        processing.check_calibration(app, sample, stack_jobs)
        processing.check_sample_target(app)

    with evening.step("The end of both targets", TARGETS_LIMIT_S) as step:
        watch.step = step
        step.until(lambda: watch.look() or step.session()["state"] == "done", "The end", every_s=2.0)
        last = step.session()
        assert last["message"] is None and not last["failed"], last

        first, second = (sorted(map(date_taken, evening.frames(name))) for name in (sample, SECOND_TARGET))
        gaps = [(later - sooner).total_seconds() for sooner, later in pairwise(second)]
        during = sum(began <= moment <= ended for moment in second)
        guider = watch.guider_between(second[0], second[-1] + timedelta(seconds=SECOND_EXPOSURE_S))
        said = f"{sample} {len(first)} frames; {SECOND_TARGET} {len(second)}, gaps {gaps} s; "
        said += f"processing {(ended - began).total_seconds():.0f} s, {during} pictures of {SECOND_TARGET} "
        said += f"began during it; library {held_before} -> {held_after}; guider {guider}; "
        said += f"Siril on cores {sorted(watch.cores)} of {sorted(os.sched_getaffinity(0))}"
        print(said)
        assert (len(first), len(second)) == (2 * processing.SAMPLE_COUNT, SECOND_COUNT), said
        assert max(gaps) <= LONGEST_GAP_S, said
        assert during >= 1 and held_after > held_before, f"Nothing went on during the processing. {said}"
        assert guider == {"Guiding"}, said
        assert watch.cores and watch.cores <= app_cores(), said
        observations = app.call("plan:current_schedule")["observations"]
        assert [(item["target_id"], item["status"]) for item in observations] == [
            (name, "complete") for name in PLAN
        ]


def check_delivered(evening: Evening) -> None:
    """Check that M 13's saved pictures are the 10 sample frames, each once."""
    found = {}
    for path in evening.frames(processing.SAMPLE_TARGET):
        header = fits.getheader(path, memmap=False)
        assert header.get(DELIVERED_KEYWORD), f"{path.name} is not a delivered sample frame."
        found[header["ODATEOBS"]] = header["FILTER"]
    assert found == evening.originals, "The delivered frames are not the sample frames, each once."


def held_frames(app: AstrometricsApp, kind: str) -> list[str]:
    """List the names of the library's frames of one kind or target.

    Returns
    -------
    names : `list` [`str`]
        The file names.
    """
    library = app.astrometrics
    if kind in ("flat", "dark", "bias"):
        page = library.calibration.frames.query(kind=kind)
    else:
        page = library.targets.frames.query(library.targets.get(kind))
    return sorted(Path(frame.path).name for frame in page)


def frames_arrive(evening: Evening, step: Step, folders: dict[str, str]) -> None:
    """Wait until the library holds just the frames of the telescope's folders.

    Parameters
    ----------
    evening : `Evening`
        The evening.
    step : `Step`
        The step, with its time limit.
    folders : `dict` [`str`, `str`]
        The library's kind or target, and the telescope's folder of it.
    """
    wanted = {kind: sorted(path.name for path in evening.frames(folder)) for kind, folder in folders.items()}
    step.until(
        lambda: all(len(held_frames(evening.app, kind)) >= len(wanted[kind]) for kind in wanted),
        "Every frame",
    )
    for kind, expected in wanted.items():
        held = held_frames(evening.app, kind)
        assert held == expected, f"The library's {kind} frames are not those of the telescope."


def the_calibration_frames_are_in_the_library(evening: Evening, step: Step) -> None:
    """Find the evening's flats, darks and bias frames in the app's library."""
    frames_arrive(evening, step, {"flat": "Flat", "dark": "Dark", "bias": "Bias"})


def the_frames_are_in_the_library(evening: Evening) -> None:
    """Find every frame of the targets, and the darks, in the app's library."""
    with evening.step("The frames are in the library", LIBRARY_LIMIT_S) as step:
        frames_arrive(evening, step, {"dark": "Dark", **{name: name for name in PLAN}})


def the_second_target_is_processed(app: AstrometricsApp, step: Step, again: bool = False) -> None:
    """Stack and solve M 39; its drawn sky has no spectra to claim."""
    processing.stack_and_analyze(step, app, SECOND_TARGET, ("astrometry", "photometry"), again=again)
    [stack] = processing.stacks_of(app, SECOND_TARGET)
    ra_hours, dec = PLACES[SECOND_TARGET]
    place = SkyCoord(ra_hours * u.hourangle, dec * u.deg)
    processing.check_stack(app, stack, SECOND_COUNT, place)


@pytest.mark.skipif(
    not os.environ.get("ASTROMETRICS_LONG_LIVE"),
    reason="Takes about 20 minutes; set ASTROMETRICS_LONG_LIVE=1 to run it.",
)
def test_one_short_evening(evening: Evening) -> None:
    """Calibration frames, two targets, their processing and the library."""
    the_app_takes_command(evening)
    flats_with_a_pause(evening)
    darks_and_bias_after_the_cover(evening)
    two_targets_and_the_first_processed_meanwhile(evening)
    the_frames_are_in_the_library(evening)
    with evening.step(f"{SECOND_TARGET} is stacked and solved", PROCESSING_LIMIT_S) as step:
        the_second_target_is_processed(evening.app, step)


@pytest.mark.skipif(
    not os.environ.get("ASTROMETRICS_EVENING_AGAIN"),
    reason="Set ASTROMETRICS_EVENING_AGAIN to a finished evening's test folder.",
)
def test_the_processing_of_a_finished_evening(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both targets again, on the library an earlier evening left."""
    require_a_sealed_process(monkeypatch)
    folder = Path(os.environ["ASTROMETRICS_EVENING_AGAIN"])
    kept = json.loads((folder / "evening.json").read_text(encoding="utf-8"))
    record = launch.World(
        root=Path(kept["root"]),
        source=SIMULATED,
        config_path=Path(kept["config_path"]),
        variables=kept["variables"],
    )
    began_at = time.monotonic()
    with (
        tempfile.TemporaryDirectory(prefix="astro-run-") as run_folder,
        Recorder(folder / "records", PLACES) as recorder,
    ):
        with named_step("Start the app", START_LIMIT_S, None, began_at) as step:
            application = running_app(record, folder, Path(run_folder), choose_free_port(), step, recorder)
            app = application.__enter__()
        try:
            sample = processing.SAMPLE_TARGET
            with named_step(f"{sample} again", PROCESSING_LIMIT_S, app, began_at) as step:
                processing.remove_simulated_calibration(app)
                stack_jobs = processing.stack_and_analyze(
                    step, app, sample, ("astrometry", "photometry", "spectroscopy"), again=True
                )
                processing.check_calibration(app, sample, stack_jobs)
                processing.check_sample_target(app)
            if not processing.library_frames(app, SECOND_TARGET):
                print(f"This evening's library has no frames of {SECOND_TARGET}: it was cut before them.")
                return
            with named_step(f"{SECOND_TARGET} again", PROCESSING_LIMIT_S, app, began_at) as step:
                the_second_target_is_processed(app, step, again=True)
        finally:
            application.__exit__(None, None, None)
