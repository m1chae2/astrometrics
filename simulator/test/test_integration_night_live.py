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
4. "Uncover the telescope": a second target gets a set start, and its first
   picture waits for that time.
5. Every frame is in the app's library.

The other programs are not tested here. What is tested is the joint between
them and the app: that the right plan is handed over, that the app reacts to
what they answer, and that it finds the files they save. Meridian flips and
the quality of guiding and focus are left out. So is a set start that breaks
off a running target: Ekos takes a job with a time within 10 minutes before
one without, so that would need more than 10 minutes of pictures.

The site is made up and chosen from the present time, so that it is dark at
any hour. The test takes about ten minutes, so it runs only with
``ASTROMETRICS_LONG_LIVE=1``, as the ``integration night`` workflow sets it.
It is skipped where KStars, PHD2, the star catalog or the star index files
are missing; the workflow counts a skip as a failure.
"""

import json
import os
import re
import shutil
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
from astropy.io import fits

from astrometricslib.arguments import observing_night_id
from backend.public_interface import AppRpcError, AppUnreachableError, AstrometricsApp
from simulator import ekos_options, kstars_launch, launch, phd2_launch, telescope_ssh
from simulator.fit.measurements import meridian_ra_degrees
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
FIRST_COUNT = 3
SECOND_COUNT = 2
LIGHT_EXPOSURE_S = 5.0

SET_START_AFTER_S = 300
"""The second target's set start, this long after it is planned. The first
target and the way to the second take about 190 seconds here, so the second
then waits. It is within the app's setup estimate for a later target (360 s),
so Ekos is not given the time: the app's script holds the first picture."""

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
TARGETS_LIMIT_S = 600
LIBRARY_LIMIT_S = 120

SITE_LATITUDE_DEG = 40.0
SITE_ELEVATION_M = 1500.0


def dark_site(now: datetime) -> tuple[str, str]:
    """Choose a made-up place where it is dark now and for two hours more.

    The longitude is where the local time is near 11 pm. The app names a night
    by the computer's time zone, so the zone of that longitude comes with it.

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
        If no zone near that longitude is dark, which no day of the year gives.
    """
    wanted = (23 - now.hour + 11) % 24 - 11
    before = os.environ.get("TZ")
    try:
        for hours in (wanted, wanted - 1, wanted + 1):
            if not -11 <= hours <= 11:
                continue
            # The POSIX sign of a zone is the reverse of the usual one.
            zone = f"Etc/GMT{-hours:+d}" if hours else "Etc/GMT"
            os.environ["TZ"] = zone
            time.tzset()
            night = datetime.strptime(observing_night_id(now.timestamp()), "%Y-%m-%d").date()
            longitude = 15.0 * hours
            dusk, dawn, is_dark = night_dark(SITE_LATITUDE_DEG, longitude, SITE_ELEVATION_M, night)
            if is_dark and dusk <= now <= dawn - timedelta(hours=2):
                return f"{SITE_LATITUDE_DEG},{longitude},{SITE_ELEVATION_M:.0f}", zone
    finally:
        if before is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = before
        time.tzset()
    raise AssertionError(f"No made-up site is dark at {now:%H:%M} UTC.")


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
    began_at: float = field(default_factory=time.monotonic)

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
        return sorted((self.pictures / folder).rglob("*.fits"))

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
    indexes = sorted((Path.home() / place).glob(INDEX_FILES))
    if not indexes or not star_catalog_installed():
        pytest.skip("The star index files or the star catalog are not installed.")
    (home / place).mkdir(parents=True)
    for index in indexes:
        shutil.copy2(index, home / place)


def backend_environment(world: SimulatedObservatory, folder: Path, port: int) -> dict[str, str]:
    """Give the environment the app's backend runs in, inside the world.

    It is the launcher's (`simulator.launch.world_environment`), with a new
    home folder and without the test switches, which would make the app use an
    INDI stand-in of its own instead of the INDI server.

    Parameters
    ----------
    world : `SimulatedObservatory`
        The running world.
    folder : `pathlib.Path`
        A short folder for the backend's run-time files.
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
    home = folder / "home"
    home.mkdir()
    base.update(HOME=str(home), XDG_RUNTIME_DIR=str(folder))
    for name in ("CONFIG", "DATA", "STATE", "CACHE"):
        base[f"XDG_{name}_HOME"] = str(home / name.lower())
    record = launch.World(
        root=world.root,
        source=SIMULATED,
        config_path=world.config_path,
        variables=world.environment(),
    )
    environment = launch.world_environment(base, record, base)
    environment.update(
        ASTROMETRICS_PORT=str(port),
        ASTROMETRICS_BIND_HOST="127.0.0.1",
        PYTHONPATH=f"{REPOSITORY}{os.pathsep}{environment.get('PYTHONPATH', '')}",
    )
    return environment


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


@pytest.fixture
def evening(tmp_path: Path) -> Iterator[Evening]:
    """Start the telescope and the app of one evening, and end them after.

    Yields
    ------
    evening : `Evening`
        The world is up and the app answers.
    """
    home = tmp_path / "home"
    home.mkdir()
    with pytest.MonkeyPatch.context() as patch:
        patch.delenv(kstars_launch.KSTARS_VARIABLE, raising=False)
        # One that is open for other work is not in the way here: this one has
        # its own home folder and bus.
        patch.setattr(kstars_launch, "kstars_is_open", lambda: False)
        require_the_programs(home)
        site, zone = dark_site(datetime.now(UTC))
        patch.setenv(SITE_VARIABLE, site)
        patch.setenv("TZ", zone)
        time.tzset()
        with private_bus() as address, tempfile.TemporaryDirectory(prefix="astro-run-") as run_folder:
            patch.setenv("DBUS_SESSION_BUS_ADDRESS", address)
            yield from run_evening(tmp_path / "world", home, Path(run_folder), site)
    time.tzset()


def run_evening(root: Path, home: Path, run_folder: Path, site: str) -> Iterator[Evening]:
    """Run the world and the app's backend while the evening goes on.

    Parameters
    ----------
    root : `pathlib.Path`
        The simulator's folder.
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
    world = SimulatedObservatory(
        root,
        SimulationKind.SIMULATED_SKY,
        choose_free_port(),
        phd2_launch.event_port(instance),
        capture_by_app=True,
        kstars=True,
        guider=GuiderKind.PHD2,
        controller_settings={"exposure_s": GUIDE_EXPOSURE_S},
    )
    world.kstars_home = home
    # West of the meridian, as the targets are, so that nothing flips.
    meridian_hours = meridian_ra_degrees(time.time(), float(site.split(",")[1])) / 15.0
    world.start_ra_hours = (meridian_hours - 1.0) % 24.0
    world.start_dec_degrees = MOUNT_DECLINATION_DEG
    backend: subprocess.Popen | None = None
    began_at = time.monotonic()
    try:
        with named_step("Start the telescope", START_LIMIT_S, None, began_at) as step:
            world.start()
            world.wait_ready(timeout=step.limit_s)
            assert "kstars" in world._processes, "KStars was not started; see logs/kstars.log."
            assert world.phd2 is not None, f"The real PHD2 was not started: {world.notes}"
        port = choose_free_port()
        with named_step("Start the app", START_LIMIT_S, None, began_at) as step:
            with (world.root / "logs" / "backend.log").open("wb") as log:
                backend = subprocess.Popen(
                    [sys.executable, "-u", "-m", "backend.main_backend"],
                    env=backend_environment(world, run_folder, port),
                    cwd=REPOSITORY,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            app = AstrometricsApp(host="127.0.0.1", port=port, timeout=90.0)
            step.until(lambda: backend.poll() is not None or app.is_ready(), "The app's answer")
            assert backend.poll() is None, "The app's backend ended at its start; see logs/backend.log."
        yield Evening(world, app, began_at)
    finally:
        if backend is not None:
            save_ekos_logs(world.root / "logs")
            backend.terminate()
            try:
                backend.wait(timeout=30.0)
            except subprocess.TimeoutExpired:
                backend.kill()
                backend.wait(timeout=10.0)
        world.stop()


def the_app_takes_command(evening: Evening) -> None:
    """Play the operator: equipment, command of the telescope, calibration."""
    with evening.step("The app takes command", OPERATOR_LIMIT_S) as step:
        port = int(evening.app.base_url.rsplit(":", 1)[1])
        outcome = launch.run_operator_step(port, evening.world.pointed_targets())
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
        longitude = float(os.environ[SITE_VARIABLE].split(",")[1])
        meridian_hours = meridian_ra_degrees(time.time(), longitude) / 15.0
        add_target(app, "First", (meridian_hours - 1.5) % 24.0, 30.0, FIRST_COUNT)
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
        assert evening.frames("First") == [], "The target began before the telescope was uncovered."


def add_target(
    app: AstrometricsApp,
    name: str,
    ra_hours: float,
    dec_deg: float,
    count: int,
    start_at: datetime | None = None,
) -> None:
    """Add a new target to the library and put it on tonight."""
    app.call("target:create", {"target_id": name, "ra": sexagesimal(ra_hours), "dec": sexagesimal(dec_deg)})
    rows = [{"frame_type": "LIGHT", "filter": "Luminance", "exposure_s": LIGHT_EXPOSURE_S, "count": count}]
    values: dict[str, Any] = {"target": name, "exposures": rows}
    if start_at is not None:
        values.update(timing="START_AT", timing_at=start_at.isoformat(timespec="seconds"))
    observation = app.call("plan:create_observation", values)
    app.call("plan:add_to_tonight", {"observation_id": observation["id"]})


def two_targets_with_a_set_start(evening: Evening) -> None:
    """Take two targets, the second not before its set start."""
    app = evening.app
    with evening.step("Uncover the telescope: two targets", TARGETS_LIMIT_S) as step:
        longitude = float(os.environ[SITE_VARIABLE].split(",")[1])
        meridian_hours = meridian_ra_degrees(time.time(), longitude) / 15.0
        start_at = datetime.now(UTC).replace(microsecond=0) + timedelta(seconds=SET_START_AFTER_S)
        add_target(app, "Second", (meridian_hours - 2.0) % 24.0, 40.0, SECOND_COUNT, start_at)
        assert step.paused_with(night_darks.UNCOVER), "Adding a target ended the wait."

        app.call("sequencer:begin")
        # The app answers before it is done; Ekos at work on a target says it.
        step.until(lambda: step.session()["step"] in STEPS_AT_A_TARGET, "The first target")
        # The plan that was handed over: both targets in order, each with its
        # exposures, and the second with a script that holds its first picture.
        schedule = evening.plan_file(plan_files.SCHEDULE_NAME)
        assert [name for name, _sequence in plan_files.names_of(schedule)] == ["First", "Second"]
        lists = {}
        for name, count in (("First", FIRST_COUNT), ("Second", SECOND_COUNT)):
            lists[name] = evening.plan_file(f"*-t{name.encode().hex()}.esq")
            rows = plan_files.read_sequence(lists[name])
            assert [(row.filter_name, row.exposure_s, row.count) for row in rows] == [
                ("Luminance", LIGHT_EXPOSURE_S, count)
            ]
        assert "<PreJobScript>" not in lists["First"]
        holding = re.search(r"<PreJobScript>([^<]+)</PreJobScript>", lists["Second"])
        assert holding, "The second target has no script that holds it."
        assert f"-lt {int(start_at.timestamp())} ]" in Path(holding[1]).read_text(encoding="utf-8")

        def is_held() -> dict[str, Any] | None:
            """Read the session while the second target waits for its time.

            Returns
            -------
            session : `dict` or `None`
                `None` while it does not wait.
            """
            now = step.session()
            waits = now["target_name"] == "Second" and (now["step_label"] or "").startswith("Waiting until")
            return now if waits else None

        # The app reads that the script waits, and says until when.
        waiting = step.until(is_held, "The wait for the set start")
        local = start_at.astimezone()
        assert waiting["step_label"] == f"Waiting until {local.hour % 12 or 12}:{local:%M %p}"
        assert evening.frames("Second") == [], "The second began before its set start."
        assert len(evening.frames("First")) == FIRST_COUNT, "The first was not done before the wait."

        step.until(lambda: step.session()["state"] == "done", "The end of both targets")
        ended = step.session()
        assert ended["message"] is None and not ended["failed"], ended

        first, second = (sorted(map(date_taken, evening.frames(name))) for name in ("First", "Second"))
        said = f"First: {[f'{moment:%H:%M:%S}' for moment in first]}, "
        said += f"Second: {[f'{moment:%H:%M:%S}' for moment in second]}, set start {start_at:%H:%M:%S}"
        print(said)
        assert (len(first), len(second)) == (FIRST_COUNT, SECOND_COUNT), said
        assert first[-1] < second[0], f"The targets were not taken one after the other. {said}"
        assert second[0] >= start_at - timedelta(seconds=1), f"Before its set start. {said}"
        # None was taken twice: each follows the one before by an exposure.
        for moments in (first, second):
            gaps = [later - sooner for sooner, later in pairwise(moments)]
            assert min(gaps) >= timedelta(seconds=LIGHT_EXPOSURE_S), said
        observations = app.call("plan:current_schedule")["observations"]
        assert [(item["target_id"], item["status"]) for item in observations] == [
            ("First", "complete"),
            ("Second", "complete"),
        ]


def the_frames_are_in_the_library(evening: Evening) -> None:
    """Find every frame of the telescope computer in the app's library."""
    library = evening.app.astrometrics
    wanted = {
        "flat": evening.frames("Flat"),
        "dark": evening.frames("Dark"),
        "bias": evening.frames("Bias"),
        "First": evening.frames("First"),
        "Second": evening.frames("Second"),
    }
    with evening.step("The frames are in the library", LIBRARY_LIMIT_S) as step:

        def held(kind: str) -> list[str]:
            """List the names of the library's frames of one kind or target.

            Returns
            -------
            names : `list` [`str`]
                The file names.
            """
            if kind in ("flat", "dark", "bias"):
                page = library.calibration.frames.query(kind=kind)
            else:
                page = library.targets.frames.query(library.targets.get(kind))
            return sorted(Path(frame.path).name for frame in page)

        names = {kind: sorted(path.name for path in files) for kind, files in wanted.items()}
        step.until(lambda: all(len(held(kind)) >= len(names[kind]) for kind in names), "Every frame")
        for kind, expected in names.items():
            assert held(kind) == expected, f"The library's {kind} frames are not those of the telescope."


@pytest.mark.skipif(
    not os.environ.get("ASTROMETRICS_LONG_LIVE"),
    reason="Takes about ten minutes; set ASTROMETRICS_LONG_LIVE=1 to run it.",
)
def test_one_short_evening(evening: Evening) -> None:
    """Flats, cover, darks and bias, uncover, two targets, and the library."""
    the_app_takes_command(evening)
    flats_with_a_pause(evening)
    darks_and_bias_after_the_cover(evening)
    two_targets_with_a_set_start(evening)
    the_frames_are_in_the_library(evening)
