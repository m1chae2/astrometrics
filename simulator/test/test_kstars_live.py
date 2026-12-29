"""Purpose: Live test of the KStars that the simulator opens.

Description: The real Flatpak KStars runs with a new home folder, on a desktop
bus of its own, beside INDI simulators that this test starts on free ports. So
it shares nothing with the KStars of this computer, whether that is open or
not. The test is skipped where the Flatpak is not installed, as on GitHub.

The night at the end uses the app's own files for the darks
(`wayfindinglib.drivers.ekos.dark_files`): their script must hold the night
open and let it go, inside KStars's sandbox.
"""

import json
import os
import subprocess
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import psutil
import pytest

from simulator import ekos_options, kstars_launch, telescope_ssh
from simulator.observatory import SimulatedObservatory, SimulationKind, choose_free_port, unavailable_reason
from simulator.test.telescope_support import private_bus
from wayfindinglib.drivers.ekos import dark_files, plan_files
from wayfindinglib.drivers.ekos.dbus_client import Call, SshTransport

EKOS = ("/KStars/Ekos", "org.kde.kstars.Ekos")
SCHEDULER = ("/KStars/Ekos/Scheduler", "org.kde.kstars.Ekos.Scheduler")
SCHEDULER_IDLE = 0
"""The scheduler's ``status`` when no night runs."""


class Login:
    """Runs a command on the simulated telescope computer, by SSH."""

    def __init__(self, observatory: SimulatedObservatory) -> None:
        """Keep the simulator whose computer it is."""
        self.ssh = observatory.bin_directory / "ssh"

    def run_remote_command(self, command: str) -> str:
        """Run a command, as the app does.

        Returns
        -------
        output : `str`
            What it wrote.
        """
        reply = subprocess.run(
            [str(self.ssh), telescope_ssh.host_name(), command],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        return reply.stdout


def wait_until(condition: Callable[[], object], seconds: float, what: str) -> None:
    """Wait for a condition, and fail when it does not come."""
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, f"{what} did not come in {seconds:.0f} s"
        time.sleep(0.5)


def family(process_id: int) -> list[psutil.Process]:
    """List a process and everything it started.

    Returns
    -------
    processes : `list` [`psutil.Process`]
        The processes.
    """
    first = psutil.Process(process_id)
    return [first, *first.children(recursive=True)]


@pytest.fixture
def observatory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SimulatedObservatory]:
    """Run the simulated telescope with a KStars of its own.

    Yields
    ------
    observatory : `SimulatedObservatory`
        It is up, and KStars answers on the test's bus.
    """
    monkeypatch.delenv(kstars_launch.KSTARS_VARIABLE)
    # One that is open for other work is not in the way here: this one has its
    # own home folder and bus.
    monkeypatch.setattr(kstars_launch, "kstars_is_open", lambda: False)
    if reason := kstars_launch.why_not() or unavailable_reason(include_overlay=False):
        pytest.skip(f"The simulator with KStars cannot run: {reason}")
    home = tmp_path / "home"
    home.mkdir()
    with private_bus() as address:
        monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", address)
        observatory = SimulatedObservatory(
            tmp_path / "world",
            SimulationKind.SIMULATED_SKY,
            choose_free_port(),
            choose_free_port(),
            capture_by_app=True,
            kstars=True,
        )
        observatory.kstars_home = home
        try:
            observatory.start()
            observatory.wait_ready()
            assert "kstars" in observatory._processes, "KStars was not started; the log says why"
            yield observatory
        finally:
            observatory.stop()


def write_night(observatory: SimulatedObservatory, send_id: str) -> tuple[str, Path]:
    """Write a short night that ends with the app's queue for one dark.

    Returns
    -------
    schedule, folder : `tuple` [`str`, `pathlib.Path`]
        The schedule, and the folder of the dark files.
    """
    pictures = observatory.standin_home / "Pictures"
    folder = pictures / ".astrometrics-plans" / "darks"
    folder.mkdir(parents=True, exist_ok=True)
    files = dark_files.write_darks(
        [dark_files.DarkRow(exposure_s=1.0, count=1)],
        folder=str(folder),
        send_id=send_id,
        pictures_path=str(pictures),
        frame_size_px=(100, 100),
    )
    sequence, schedule = folder / "night.esq", folder / "night.esl"
    files[str(sequence)] = (
        "<?xml version='1.0' encoding='UTF-8'?><SequenceQueue version='2.6'><Job><Exposure>1</Exposure>"
        "<Encoding>FITS</Encoding><Binning><X>1</X><Y>1</Y></Binning><Frame><X>0</X><Y>0</Y><W>100</W>"
        "<H>100</H></Frame><Type>Light</Type><Count>1</Count><Delay>0</Delay>"
        f"<PlaceholderFormat>/{send_id}/%t_%D</PlaceholderFormat>"
        f"<FITSDirectory>{pictures}</FITSDirectory><UploadMode>0</UploadMode></Job></SequenceQueue>"
    )
    files[str(schedule)] = (
        "<?xml version='1.0' encoding='UTF-8'?><SchedulerList version='1.6'>"
        f"<Profile>{ekos_options.PROFILE_NAME}</Profile>"
        "<Job><Name>Polaris</Name><Coordinates><J2000RA>2.53</J2000RA><J2000DE>89.26</J2000DE></Coordinates>"
        f"<PositionAngle>0</PositionAngle><Sequence>{sequence}</Sequence>"
        "<StartupCondition><Condition>ASAP</Condition></StartupCondition><Constraints></Constraints>"
        "<CompletionCondition><Condition>Sequence</Condition></CompletionCondition>"
        "<Steps><Step>Track</Step></Steps></Job><StartupProcedure></StartupProcedure>"
        f"<ShutdownProcedure enabled='true'><PreShutdownQueue>{folder / dark_files.QUEUE_NAME}"
        "</PreShutdownQueue></ShutdownProcedure></SchedulerList>"
    )
    SshTransport(Login(observatory)).write_files(files)
    return str(schedule), folder


def test_kstars_runs_the_simulated_telescope_and_its_scripts(observatory: SimulatedObservatory) -> None:
    """Ekos connects, a night waits for its darks, and nothing stays behind."""
    transport = SshTransport(Login(observatory))

    def ask(place: tuple[str, str], method: str, *arguments: str) -> Any:
        """Call Ekos the way the app does.

        Returns
        -------
        value : `object`
            The first value of the answer.
        """
        signature = "s" * len(arguments)
        reply = transport.run([Call("org.kde.kstars", *place, method, signature, arguments)])[0]
        assert reply.ok, reply.error
        return reply.value

    def log() -> str:
        """Read what the scheduler says.

        Returns
        -------
        text : `str`
            Its lines, the newest first.
        """
        place, interface = SCHEDULER
        call = Call(
            "org.kde.kstars", place, "org.freedesktop.DBus.Properties", "Get", "ss", (interface, "logText")
        )
        return "\n".join(transport.run([call])[0].value or [])

    def status() -> Any:
        """Read what the scheduler does.

        Returns
        -------
        status : `object`
            Ekos's number for it, `SCHEDULER_IDLE` when no night runs.
        """
        place, interface = SCHEDULER
        call = Call(
            "org.kde.kstars", place, "org.freedesktop.DBus.Properties", "Get", "ss", (interface, "status")
        )
        return transport.run([call])[0].value

    window = Call("org.kde.kstars", "/KStars", "org.kde.KMainWindow", "activateAction", "s", ("show_ekos",))
    assert transport.run([window])[0].value is True
    wait_until(lambda: ekos_options.PROFILE_NAME in (ask(EKOS, "getProfiles") or []), 30, "Ekos")

    schedule, folder = write_night(observatory, "first")
    assert ask(SCHEDULER, "loadScheduler", schedule) is True
    ask(SCHEDULER, "start")
    holding, waiting = folder / dark_files.HOLDING_NAME, folder / dark_files.WAITING_NAME
    wait_until(holding.exists, 150, f"The wait for the darks: {log()}")
    assert holding.read_text().strip() == "first"
    time.sleep(8.0)
    assert holding.exists()

    # The app lets the night go on: the script and the queue end.
    transport.write_files({str(waiting): "released"})
    wait_until(lambda: not holding.exists(), 20, "The end of the wait")
    wait_until(lambda: "queue completed successfully" in log().split("Starting task queue")[0], 90, log())

    # KStars ends the night after the queue. A start before that is lost.
    wait_until(lambda: status() == SCHEDULER_IDLE, 60, f"The end of the first night: {log()}")

    # The simulator ends while a night waits.
    schedule, folder = write_night(observatory, "second")
    assert ask(SCHEDULER, "loadScheduler", schedule) is True
    ask(SCHEDULER, "start")
    wait_until(holding.exists, 150, f"The second wait: {log()}")
    running = family(observatory._processes["kstars"].pid)
    names = {process.name() for process in running}
    assert {"kstars", "Xvfb"} <= names
    assert any(dark_files.SCRIPT_NAME in " ".join(process.cmdline()) for process in running)

    observatory.stop()

    assert [process for process in running if process.is_running()] == []


@pytest.mark.skipif(
    not os.environ.get("ASTROMETRICS_LONG_LIVE"),
    reason="Takes about six minutes; set ASTROMETRICS_LONG_LIVE=1 to run it.",
)
def test_a_broken_off_target_is_finished_by_its_copy(observatory: SimulatedObservatory) -> None:
    """The app's own schedule: the set start breaks in, and only that."""
    transport = SshTransport(Login(observatory))
    pictures = observatory.standin_home / "Pictures"

    def scheduler(name: str) -> Any:
        """Read a property of the scheduler.

        Returns
        -------
        value : `object`
            Its value.
        """
        place, interface = SCHEDULER
        call = Call(
            "org.kde.kstars", place, "org.freedesktop.DBus.Properties", "Get", "ss", (interface, name)
        )
        return transport.run([call])[0].value

    def ask(place: tuple[str, str], method: str, *arguments: str) -> Any:
        """Call Ekos the way the app does.

        Returns
        -------
        value : `object`
            The first value of the answer.
        """
        signature = "s" * len(arguments)
        reply = transport.run([Call("org.kde.kstars", *place, method, signature, arguments)])[0]
        assert reply.ok, reply.error
        return reply.value

    window = Call("org.kde.kstars", "/KStars", "org.kde.KMainWindow", "activateAction", "s", ("show_ekos",))
    assert transport.run([window])[0].value is True
    wait_until(lambda: ekos_options.PROFILE_NAME in (ask(EKOS, "getProfiles") or []), 30, "Ekos")
    remember = Call(
        "org.kde.kstars",
        "/KStars",
        "org.kde.kstars",
        "setOption",
        "sv",
        ("RememberJobProgress", "b", "true"),
        no_reply=True,
    )
    transport.run([remember])

    def target(name: str, ra_hours: float, exposure_s: float, count: int, **timing: Any) -> Any:
        """Make a target near the pole, up at any hour.

        Returns
        -------
        target : `plan_files.PlanTarget`
            It tracks and takes its pictures, with no solving or guiding.
        """
        rows = [plan_files.PlanExposure(None, exposure_s, count)]
        return plan_files.PlanTarget(
            target_id=name,
            name=name,
            ra_hours=ra_hours,
            dec_deg=88.5,
            exposures=rows,
            unaided=True,
            **timing,
        )

    start_at = datetime.now(UTC).replace(microsecond=0) + timedelta(seconds=75)
    files = plan_files.write_plan(
        [
            target("First", 2.0, 10.0, 12),
            target("Fixed", 8.0, 10.0, 13, start_at=start_at),
            target("Third", 14.0, 5.0, 2),
        ],
        plans_path=str(pictures / ".astrometrics-plans"),
        send_id="copy",
        profile=ekos_options.PROFILE_NAME,
        pictures_path=str(pictures),
        frame_size_px=(100, 100),
    )
    schedule = list(files)[-1]
    assert plan_files.job_count(files[schedule]) == 5
    transport.write_files(files)
    assert ask(SCHEDULER, "loadScheduler", schedule) is True
    ask(SCHEDULER, "start")

    def states() -> list[int]:
        """Read how each job stands.

        Returns
        -------
        states : `list` [`int`]
            Ekos's numbers, 7 for complete.
        """
        return [job["state"] for job in json.loads(scheduler("jsonJobs") or "[]")]

    wait_until(lambda: scheduler("status") == 0 and 7 in states(), 600, f"The night's end: {states()}")

    def taken(name: str) -> list[float]:
        """List when the pictures of a target were saved.

        Returns
        -------
        times : `list` [`float`]
            In order.
        """
        return sorted(path.stat().st_mtime for path in (pictures / name).rglob("*.fits"))

    first, fixed, third = taken("First"), taken("Fixed"), taken("Third")
    assert (len(first), len(fixed), len(third)) == (12, 13, 2), states()
    # The first was broken off and finished later; nothing broke the fixed one.
    assert first[0] < fixed[0] and first[-1] > fixed[-1]
    assert not [moment for moment in (*first, *third) if fixed[0] < moment < fixed[-1]]
