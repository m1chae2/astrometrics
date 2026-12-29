"""Purpose: Test the launcher: choice, lock, restart, teardown and guard.

Description: The backend is replaced by ``fake_backend.py`` and the world by
a fake `World`, so no library is copied and no stand-in starts. Every test
uses a temporary settings folder (``XDG_CONFIG_HOME``) and a temporary
simulator folder, so the real choice file, library and the user's running
simulator are never touched. One live test builds a real world in a
temporary folder when the INDI server is installed.
"""

import json
import os
import signal
import subprocess
import sys
import textwrap
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import pytest

from astrometricslib._internal.drivers.outside_services import OPEN_METEO
from astrometricslib.foundation import offline
from simulator import connection_guard, launch
from simulator.launch import (
    GUARD_EXIT_CODE,
    LOCKED_EXIT_CODE,
    Launcher,
    World,
    acquire_world_lock,
    release_world_lock,
)
from simulator.observatory import REFUSING_SSH_SCRIPT, SimulatedObservatory, unavailable_reason
from simulator.source_choice import (
    ACTIVE_PORTS_VARIABLE,
    ACTIVE_ROOT_VARIABLE,
    ACTIVE_SOURCE_VARIABLE,
    LAUNCH_ERROR_VARIABLE,
    LAUNCHER_VARIABLE,
    NO_TELESCOPE,
    REAL,
    REAL_CACHE_HOME_VARIABLE,
    REAL_CONFIG_HOME_VARIABLE,
    RESTART_EXIT_CODE,
    SIMULATED,
    SourceChoice,
    read_choice,
    write_choice,
)
from simulator.steps import run_step

#: INDI servers share one local socket, so a second one cannot start while the
#: app's own simulator (or any other INDI server) runs on this computer.
INDI_SOCKET_TAKEN = "@/tmp/indiserver" in Path("/proc/net/unix").read_text()
FAKE_BACKEND = Path(__file__).with_name("fake_backend.py")


class Rig:
    """A temporary settings folder, simulator folder and fake world.

    Attributes
    ----------
    environ : `dict` [`str`, `str`]
        The launcher's environment.
    root : `pathlib.Path`
        The simulator folder.
    record : `pathlib.Path`
        The file the fake backend writes its starts into.
    events : `list` [`str`]
        What the fake world was asked to do, in order.
    """

    def __init__(self, tmp_path: Path, behavior: str, source: str = REAL) -> None:
        """Build the folders and save the choice."""
        self.root = tmp_path / "simulator"
        self.record = tmp_path / "starts.json"
        self.marker = tmp_path / "torn_down"
        self.events: list[str] = []
        self.environ = {
            **{key: value for key, value in os.environ.items() if not key.startswith("ASTROMETRICS_")},
            "XDG_CONFIG_HOME": str(tmp_path / "config"),
            "XDG_DATA_HOME": str(tmp_path / "data"),
            "XDG_CACHE_HOME": str(tmp_path / "cache"),
            "FAKE_BACKEND_RECORD": str(self.record),
            "FAKE_BACKEND_MARKER": str(self.marker),
            "FAKE_BACKEND_BEHAVIOR": behavior,
        }
        write_choice(SourceChoice(source), self.environ)

    def world(self, root: Path, environ: dict[str, str]) -> World:
        """Give a fake simulated world and note that it was built.

        Returns
        -------
        world : `World`
            A world whose teardown steps are noted in ``events``.
        """
        self.events.append("built")
        root.mkdir(parents=True, exist_ok=True)
        config = root / "astrometrics.config.toml"
        config.write_text("[Launch]\n")

        def remove() -> bool:
            """Note the removal and leave a marker.

            Returns
            -------
            clean : `bool`
                Always `True`.
            """
            self.events.append("removed")
            self.marker.write_text("done")
            return True

        return World(
            root=root,
            source=SIMULATED,
            config_path=config,
            variables={"PATH": "/standin/bin"},
            pointed_targets=lambda: [("M 13", 16.695, 36.46)],
            stop_standins=lambda: self.events.append("stopped"),
            remove_copy=remove,
        )

    def launcher(self, **options: object) -> Launcher:
        """Build a launcher over the fake backend and the fake world.

        Returns
        -------
        launcher : `Launcher`
            The launcher.
        """
        settings: dict = {
            "environ": self.environ,
            "root": self.root,
            "port": 59999,
            "backend_command": [sys.executable, str(FAKE_BACKEND)],
            "world_builder": self.world,
            "operator": lambda port, targets: {"allowed": [], "off": {}, "error": None},
            "ready_check": lambda port: True,
            "connection_check": lambda pid: [],
            "guard_interval": 0.1,
        }
        settings.update(options)
        return Launcher(**settings)

    def starts(self) -> list[dict]:
        """Give what the fake backend recorded for each start.

        Returns
        -------
        starts : `list` [`dict`]
            One entry per start.
        """
        return json.loads(self.record.read_text())


def lock_is_free(root: Path) -> bool:
    """Say whether the folder's lock can be taken (and release it).

    Returns
    -------
    free : `bool`
        `True` when nobody holds the lock.
    """
    world_lock = acquire_world_lock(root)
    if world_lock is None:
        return False
    release_world_lock(world_lock)
    return True


def wait_for(condition: Callable[[], bool], seconds: float = 20.0) -> bool:
    """Wait until `condition` is true.

    Returns
    -------
    met : `bool`
        `False` if it did not become true in time.
    """
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.05)
    return False


def test_real_choice_runs_the_backend_with_the_launcher_variable_and_no_world(tmp_path: Path) -> None:
    """The real telescope: same environment plus the launcher variable."""
    rig = Rig(tmp_path, "exit:3", REAL)
    status = rig.launcher().run()
    assert status == 3
    assert rig.events == []
    environment = rig.starts()[0]["environment"]
    assert environment[LAUNCHER_VARIABLE] == "1"
    assert environment["XDG_CONFIG_HOME"] == rig.environ["XDG_CONFIG_HOME"]
    assert ACTIVE_SOURCE_VARIABLE not in environment
    assert "ASTROMETRICS_CONFIG" not in environment


def test_a_missing_choice_file_means_the_real_telescope(tmp_path: Path) -> None:
    """Without a saved choice the launcher builds no world."""
    rig = Rig(tmp_path, "exit:0")
    rig.environ["XDG_CONFIG_HOME"] = str(tmp_path / "nowhere")
    launcher = rig.launcher(environ=rig.environ)
    assert launcher.run() == 0
    assert launcher.sessions == [REAL]
    assert rig.events == []


def test_simulated_choice_pins_the_backend_to_the_world(tmp_path: Path) -> None:
    """The backend child is pinned to the world and told of the launcher."""
    rig = Rig(tmp_path, "exit:0", SIMULATED)
    assert rig.launcher().run() == 0
    environment = rig.starts()[0]["environment"]
    assert environment[LAUNCHER_VARIABLE] == "1"
    assert environment["ASTROMETRICS_CONFIG"] == str(rig.root / "astrometrics.config.toml")
    assert environment["ASTROMETRICS_CONFIG_PATH"] == environment["ASTROMETRICS_CONFIG"]
    for name in ("DATA", "CACHE", "STATE", "CONFIG"):
        assert environment[f"XDG_{name}_HOME"].startswith(str(rig.root))
    assert environment["PATH"] == "/standin/bin"
    assert environment[ACTIVE_SOURCE_VARIABLE] == SIMULATED
    assert environment[ACTIVE_ROOT_VARIABLE] == str(rig.root)
    # Without the ports the backend has no simulator object to start or stop.
    assert ACTIVE_PORTS_VARIABLE not in environment
    # The real settings folder is still known (the real choice file).
    assert environment[REAL_CONFIG_HOME_VARIABLE] == rig.environ["XDG_CONFIG_HOME"]
    # The real cache folder is passed too, for window pictures.
    assert environment[REAL_CACHE_HOME_VARIABLE] == rig.environ["XDG_CACHE_HOME"]
    assert rig.events == ["built", "stopped", "removed"]


def test_a_second_launcher_does_not_touch_a_locked_world(tmp_path: Path) -> None:
    """A held lock gives the locked exit code and changes nothing."""
    rig = Rig(tmp_path, "exit:0", SIMULATED)
    world_lock = acquire_world_lock(rig.root)
    assert world_lock is not None
    try:
        before = sorted(path.name for path in rig.root.iterdir())
        assert rig.launcher().run() == LOCKED_EXIT_CODE
        assert rig.events == []
        assert not rig.record.exists()
        assert sorted(path.name for path in rig.root.iterdir()) == before
    finally:
        release_world_lock(world_lock)


def test_the_lock_holder_writes_its_process_number_and_removes_it_on_release(tmp_path: Path) -> None:
    """The holder's process number is in launcher.pid while held."""
    first_lock = acquire_world_lock(tmp_path)
    assert first_lock is not None
    try:
        assert (tmp_path / launch.PROCESS_NUMBER_FILE_NAME).read_text().strip() == str(os.getpid())
        # A second request, even from this process, is refused.
        assert acquire_world_lock(tmp_path) is None
        assert (tmp_path / launch.PROCESS_NUMBER_FILE_NAME).read_text().strip() == str(os.getpid())
    finally:
        release_world_lock(first_lock)
    assert not (tmp_path / launch.PROCESS_NUMBER_FILE_NAME).exists()
    assert lock_is_free(tmp_path)


def test_a_second_process_is_refused_with_a_clear_message(tmp_path: Path) -> None:
    """A second process against a locked folder exits 73 and says why."""
    rig = Rig(tmp_path, "exit:0", SIMULATED)
    world_lock = acquire_world_lock(rig.root)
    assert world_lock is not None
    try:
        completed = subprocess.run(
            [sys.executable, "-m", "simulator.launch", "--root", str(rig.root), "--port", "59998"],
            env={**rig.environ, "PYTHONPATH": str(Path(launch.__file__).resolve().parents[1])},
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    finally:
        release_world_lock(world_lock)
    assert completed.returncode == LOCKED_EXIT_CODE
    assert "Another launcher holds the simulator folder" in completed.stderr
    assert sorted(path.name for path in rig.root.iterdir()) == ["launcher.lock"]


def test_exit_75_tears_down_and_starts_the_next_session_with_the_new_choice(tmp_path: Path) -> None:
    """Leaving simulation: the world is gone before the next backend."""
    rig = Rig(tmp_path, "switch:real;exit:0", SIMULATED)
    launcher = rig.launcher()
    assert launcher.run() == 0
    assert launcher.sessions == [SIMULATED, REAL]
    assert rig.events == ["built", "stopped", "removed"]
    first, second = rig.starts()
    assert first["environment"][ACTIVE_SOURCE_VARIABLE] == SIMULATED
    assert ACTIVE_SOURCE_VARIABLE not in second["environment"]
    assert second["marker_present"] is True
    assert read_choice(rig.environ).source == REAL
    assert lock_is_free(rig.root)


def test_exit_75_into_simulation_builds_the_world(tmp_path: Path) -> None:
    """Entering simulation from the real telescope builds the world once."""
    rig = Rig(tmp_path, "switch:simulated;exit:0", REAL)
    launcher = rig.launcher()
    assert launcher.run() == 0
    assert launcher.sessions == [REAL, SIMULATED]
    assert rig.events == ["built", "stopped", "removed"]


def test_any_other_exit_code_stops_the_launcher_after_teardown(tmp_path: Path) -> None:
    """A normal exit tears the world down and passes the code on."""
    rig = Rig(tmp_path, "exit:2", SIMULATED)
    assert rig.launcher().run() == 2
    assert rig.events == ["built", "stopped", "removed"]
    assert lock_is_free(rig.root)
    assert len(rig.starts()) == 1


def test_a_crash_of_the_backend_tears_the_world_down(tmp_path: Path) -> None:
    """The backend killed by a signal still leaves no world behind."""
    rig = Rig(tmp_path, "kill", SIMULATED)
    status = rig.launcher().run()
    assert status == -signal.SIGKILL
    assert rig.events == ["built", "stopped", "removed"]
    assert lock_is_free(rig.root)


def test_a_stop_request_ends_the_backend_then_the_world(tmp_path: Path) -> None:
    """A stop request ends the backend, then the world, and gives 0."""
    rig = Rig(tmp_path, "wait", SIMULATED)
    launcher = rig.launcher()
    outcome: list[int] = []
    thread = threading.Thread(target=lambda: outcome.append(launcher.run()))
    thread.start()
    assert wait_for(rig.record.exists)
    launcher.request_stop()
    thread.join(timeout=30)
    assert outcome == [0]
    assert rig.events == ["built", "stopped", "removed"]
    assert lock_is_free(rig.root)


def test_sigterm_to_the_launcher_process_cleans_up_and_exits(tmp_path: Path) -> None:
    """A real SIGTERM, with the real signal handlers, in a separate process."""
    rig = Rig(tmp_path, "wait", SIMULATED)
    script = textwrap.dedent(
        f"""
        import json, sys
        from pathlib import Path
        from simulator.launch import Launcher, World, install_signal_handlers
        root = Path({str(rig.root)!r})
        events = Path({str(tmp_path / "events.txt")!r})
        def build(root, environ):
            root.mkdir(parents=True, exist_ok=True)
            config = root / "astrometrics.config.toml"
            config.write_text("[Launch]")
            def remove():
                events.write_text("removed")
                return True
            return World(root=root, source="simulated", config_path=config, remove_copy=remove)
        launcher = Launcher(root=root, port=59997, backend_command=[sys.executable, {str(FAKE_BACKEND)!r}],
            world_builder=build, operator=lambda p, t: {{}},
            ready_check=lambda p: True, connection_check=lambda pid: [])
        install_signal_handlers(launcher)
        sys.exit(launcher.run())
        """
    )
    process = subprocess.Popen(
        [sys.executable, "-c", script],
        env={**rig.environ, "PYTHONPATH": str(Path(launch.__file__).resolve().parents[1])},
    )
    try:
        assert wait_for(rig.record.exists)
        process.send_signal(signal.SIGTERM)
        assert process.wait(timeout=60) == 0
    finally:
        if process.poll() is None:
            process.kill()
    assert (tmp_path / "events.txt").read_text() == "removed"
    assert lock_is_free(rig.root)


def test_the_operator_runs_after_the_backend_is_ready(tmp_path: Path) -> None:
    """The operator gets the port and the targets."""
    rig = Rig(tmp_path, "wait", SIMULATED)
    seen: list[tuple] = []
    launcher = rig.launcher(operator=lambda port, targets: seen.append((port, targets)) or {})
    thread = threading.Thread(target=launcher.run)
    thread.start()
    assert wait_for(lambda: bool(seen))
    launcher.request_stop()
    thread.join(timeout=30)
    assert seen == [(59999, [("M 13", 16.695, 36.46)])]


def test_the_operator_waits_until_the_backend_is_ready(tmp_path: Path) -> None:
    """Not ready means no operator step."""
    rig = Rig(tmp_path, "wait", SIMULATED)
    seen: list[int] = []
    launcher = rig.launcher(ready_check=lambda port: False, operator=lambda *args: seen.append(1) or {})
    thread = threading.Thread(target=launcher.run)
    thread.start()
    assert wait_for(rig.record.exists)
    time.sleep(0.6)
    launcher.request_stop()
    thread.join(timeout=30)
    assert seen == []


def test_the_real_telescope_gets_no_operator_step_and_no_guard(tmp_path: Path) -> None:
    """Only a simulated session is guarded and operated."""
    rig = Rig(tmp_path, "wait", REAL)
    seen: list[str] = []

    def spy(pid: int) -> list[str]:
        """Note a look at the connections.

        Returns
        -------
        offending : `list` [`str`]
            Nothing.
        """
        seen.append("guard")
        return []

    launcher = rig.launcher(connection_check=spy, operator=lambda *args: seen.append("operator") or {})
    thread = threading.Thread(target=launcher.run)
    thread.start()
    assert wait_for(rig.record.exists)
    time.sleep(0.5)
    launcher.request_stop()
    thread.join(timeout=30)
    assert seen == []


def test_the_connection_guard_ends_the_session_on_a_connection_off_the_computer(tmp_path: Path) -> None:
    """A connection off the computer ends the session with code 70."""
    rig = Rig(tmp_path, "wait", SIMULATED)
    launcher = rig.launcher(connection_check=lambda pid: ["ESTAB 10.0.0.5:4000 93.184.216.34:443"])
    assert launcher.run() == GUARD_EXIT_CODE
    assert rig.events == ["built", "stopped", "removed"]
    assert lock_is_free(rig.root)


def test_the_connection_guard_lets_a_clean_session_run(tmp_path: Path) -> None:
    """No offending connection: the session runs until the backend ends."""
    rig = Rig(tmp_path, "wait", SIMULATED)
    looks: list[int] = []

    def clean(pid: int) -> list[str]:
        """Note a look and report nothing.

        Returns
        -------
        offending : `list` [`str`]
            Nothing.
        """
        looks.append(pid)
        return []

    launcher = rig.launcher(connection_check=clean)
    thread = threading.Thread(target=launcher.run)
    thread.start()
    assert wait_for(lambda: len(looks) >= 2)
    launcher.request_stop()
    thread.join(timeout=30)
    assert rig.events == ["built", "stopped", "removed"]


def test_a_world_that_failed_to_start_runs_the_backend_offline(tmp_path: Path) -> None:
    """The offline source and reason reach the backend; no operator."""
    rig = Rig(tmp_path, "exit:0", SIMULATED)
    operated: list[int] = []

    def offline(root: Path, environ: dict[str, str]) -> World:
        """Give an offline world with a reason.

        Returns
        -------
        world : `World`
            The offline world.
        """
        root.mkdir(parents=True, exist_ok=True)
        (root / "astrometrics.config.toml").write_text("[Launch]\n")
        return World(
            root=root,
            source=NO_TELESCOPE,
            config_path=root / "astrometrics.config.toml",
            error="SimulationUnavailableError: no indiserver",
        )

    launcher = rig.launcher(world_builder=offline, operator=lambda *args: operated.append(1) or {})
    assert launcher.run() == 0
    environment = rig.starts()[0]["environment"]
    assert environment[ACTIVE_SOURCE_VARIABLE] == NO_TELESCOPE
    assert environment[LAUNCH_ERROR_VARIABLE] == "SimulationUnavailableError: no indiserver"
    assert operated == []


def test_build_world_falls_back_to_the_offline_world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Any failure to build the simulator gives the offline world."""

    class Broken:
        """A simulator whose preparation fails."""

        def __init__(self, *args: object, **kwargs: object) -> None:
            """Accept anything."""

        def prepare(self) -> None:
            """Fail.

            Raises
            ------
            RuntimeError
                Always.
            """
            raise RuntimeError("fuse-overlayfs is missing")

    monkeypatch.setattr(launch, "SimulatedObservatory", Broken)
    rig = Rig(tmp_path, "exit:0", SIMULATED)
    world = launch.build_world(rig.root, rig.environ)
    assert world.source == NO_TELESCOPE
    assert world.error == "RuntimeError: fuse-overlayfs is missing"
    assert world.config_path.exists()
    assert (world.root / "standin" / "bin" / "ssh").resolve() == REFUSING_SSH_SCRIPT


@pytest.mark.skipif(
    unavailable_reason() is not None or INDI_SOCKET_TAKEN,
    reason="the simulator's programs are missing, or another INDI server holds /tmp/indiserver",
)
def test_live_world_starts_stand_ins_and_is_removed(tmp_path: Path) -> None:
    """A real world in a temporary folder is built, then removed."""
    rig = Rig(tmp_path, "wait", SIMULATED)
    # The stand-in guider keeps this test from opening a PHD2 window on the
    # user's display (the live PHD2 test is in test_phd2_live.py).
    rig.environ[launch.GUIDER_VARIABLE] = "mock"
    launcher = rig.launcher(world_builder=launch.build_world)
    outcome: list[int] = []
    thread = threading.Thread(target=lambda: outcome.append(launcher.run()))
    thread.start()
    try:
        assert wait_for(rig.record.exists, 180)
        environment = rig.starts()[0]["environment"]
        assert environment[ACTIVE_SOURCE_VARIABLE] == SIMULATED
        assert Path(environment["ASTROMETRICS_CONFIG"]).exists()
    finally:
        launcher.request_stop()
        thread.join(timeout=120)
    assert outcome == [0]
    assert not (rig.root / "overlay").exists()
    assert lock_is_free(rig.root)


def test_a_stop_while_the_world_is_built_ends_the_step_and_starts_no_backend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The step's program ends, the lock is free and the exit code is 0."""
    events: list[str] = []

    class Built:
        """A world whose files are ready at once."""

        def __init__(self, root: Path, *args: object, **kwargs: object) -> None:
            """Name the settings file."""
            self.config_path = root / "c.toml"

        def prepare(self) -> None:
            """Do nothing."""

        def environment(self) -> dict[str, str]:
            """Give no variables.

            Returns
            -------
            variables : `dict`
                Empty.
            """
            return {}

    def slow_fit(*arguments: object) -> None:
        """Run a program that sleeps until the launcher stops it."""
        events.append("fitting")
        run_step([sys.executable, "-c", "import time; time.sleep(60)"], {}, tmp_path, 60.0, arguments[-1])

    monkeypatch.setattr(launch, "SimulatedObservatory", Built)
    rig = Rig(tmp_path, "wait", SIMULATED)
    launcher = rig.launcher()
    launcher.world_builder = partial(
        launch.build_world, fitter=slow_fit, should_stop=launcher.stop_requested.is_set
    )
    outcome: list[int] = []
    thread = threading.Thread(target=lambda: outcome.append(launcher.run()))
    started = time.monotonic()
    thread.start()
    assert wait_for(lambda: bool(events))
    launcher.request_stop()
    thread.join(timeout=20)
    assert outcome == [0]
    assert time.monotonic() - started < 15
    assert not rig.record.exists()
    assert lock_is_free(rig.root)


def test_a_stop_while_the_telescope_comes_up_takes_the_stand_ins_down(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real wait ends at once, the stand-ins stop, no backend starts."""
    events: list[str] = []

    class NeverReady(SimulatedObservatory):
        """An observatory without programs that never gets ready."""

        def prepare(self) -> None:
            """Do nothing."""

        def start(self) -> None:
            """Note the start."""
            events.append("started")

        def is_ready(self) -> bool:
            """Say no.

            Returns
            -------
            ready : `bool`
                `False`.
            """
            events.append("waiting")
            return False

        def stop(self) -> None:
            """Note the stop."""
            events.append("stopped")

    monkeypatch.setattr(launch, "SimulatedObservatory", NeverReady)
    rig = Rig(tmp_path, "wait", SIMULATED)
    launcher = rig.launcher()
    launcher.world_builder = partial(
        launch.build_world, fitter=lambda *arguments: None, should_stop=launcher.stop_requested.is_set
    )
    outcome: list[int] = []
    thread = threading.Thread(target=lambda: outcome.append(launcher.run()))
    thread.start()
    assert wait_for(lambda: "waiting" in events)
    launcher.request_stop()
    thread.join(timeout=10)
    assert outcome == [0]
    assert events[-1] == "stopped"
    assert not rig.record.exists()
    assert lock_is_free(rig.root)


def test_restart_code_is_the_agreed_one() -> None:
    """The launcher and the backend agree on 75."""
    assert RESTART_EXIT_CODE == 75


def test_three_failed_connection_checks_in_a_row_end_the_session(tmp_path: Path) -> None:
    """Three blind looks in a row end the session like a hit."""
    rig = Rig(tmp_path, "wait", SIMULATED)

    def blind(pid: int) -> list[str]:
        """Fail like a broken ``ss`` run.

        Raises
        ------
        OSError
            Always.
        """
        raise OSError("ss is gone")

    launcher = rig.launcher(connection_check=blind)
    assert launcher.run() == GUARD_EXIT_CODE
    assert rig.events == ["built", "stopped", "removed"]


def test_a_single_failed_connection_check_does_not_end_the_session(tmp_path: Path) -> None:
    """One failure, then good looks: the failure count starts again."""
    rig = Rig(tmp_path, "wait", SIMULATED)
    results: list[object] = [OSError("once"), [], [], OSError("again"), [], []]
    looks: list[int] = []

    def flaky(pid: int) -> list[str]:
        """Give the next scripted result, then clean looks.

        Returns
        -------
        offending : `list` [`str`]
            Nothing.
        """
        looks.append(pid)
        result = results.pop(0) if results else []
        if isinstance(result, OSError):
            raise result
        return result

    launcher = rig.launcher(connection_check=flaky)
    thread = threading.Thread(target=launcher.run)
    thread.start()
    assert wait_for(lambda: len(looks) >= 7)
    launcher.request_stop()
    thread.join(timeout=30)
    assert rig.events == ["built", "stopped", "removed"]
    assert not results


def test_the_simulated_backend_child_gets_the_offline_backstop_flag(tmp_path: Path) -> None:
    """The child's environment carries ``ASTROMETRICS_OFFLINE=1``."""
    rig = Rig(tmp_path, "exit:0", SIMULATED)
    assert rig.launcher().run() == 0
    assert rig.starts()[0]["environment"]["ASTROMETRICS_OFFLINE"] == "1"


def test_the_apps_own_start_lets_the_cloud_forecast_through(tmp_path: Path) -> None:
    """Only then does the simulated backend get the forecast value."""
    rig = Rig(tmp_path, "exit:0", SIMULATED)
    assert rig.launcher(allow_cloud_forecast=True).run() == 0
    assert rig.starts()[0]["environment"]["ASTROMETRICS_OFFLINE"] == "cloud-forecast"


def test_a_failed_simulator_stays_fully_offline(tmp_path: Path) -> None:
    """The offline world of a failed start gets no exception."""
    rig = Rig(tmp_path, "exit:0", SIMULATED)

    def failed(root: Path, environ: dict[str, str]) -> World:
        """Give the offline world of a failed start.

        Returns
        -------
        world : `World`
            A world with no telescope.
        """
        return replace(rig.world(root, environ), source=NO_TELESCOPE, error="it broke")

    assert rig.launcher(allow_cloud_forecast=True, world_builder=failed).run() == 0
    assert rig.starts()[0]["environment"]["ASTROMETRICS_OFFLINE"] == "1"


def test_a_launcher_started_offline_stays_fully_offline(tmp_path: Path) -> None:
    """An offline launcher passes no exception on."""
    rig = Rig(tmp_path, "exit:0", SIMULATED)
    rig.environ["ASTROMETRICS_OFFLINE"] = "1"
    assert rig.launcher(allow_cloud_forecast=True).run() == 0
    assert rig.starts()[0]["environment"]["ASTROMETRICS_OFFLINE"] == "1"


@pytest.mark.parametrize(("arguments", "allowed"), [([], False), (["--cloud-forecast"], True)])
def test_the_forecast_is_asked_for_only_by_option(
    monkeypatch: pytest.MonkeyPatch, arguments: list[str], allowed: bool
) -> None:
    """The command line decides whether the launcher allows the forecast."""
    made: list[dict] = []

    def fake_launcher(**settings: object) -> object:
        """Keep the settings and give a launcher that does nothing.

        Returns
        -------
        launcher : `object`
            Its `run` gives 0.
        """
        made.append(settings)
        return SimpleNamespace(run=lambda: 0)

    monkeypatch.setattr(launch, "Launcher", fake_launcher)
    monkeypatch.setattr(launch, "install_signal_handlers", lambda _launcher: None)

    assert launch.main(arguments) == 0
    assert made[0]["allow_cloud_forecast"] is allowed


def test_the_launcher_names_the_value_the_library_reads() -> None:
    """The two spellings of the forecast value and host agree."""
    assert launch.OFFLINE_BUT_FORECAST == offline._OFFLINE_BUT_FORECAST
    assert (connection_guard.FORECAST_HOST,) == OPEN_METEO.hosts


def test_only_the_forecast_host_is_let_through_the_guard() -> None:
    """Another address, another port and a UDP socket still count."""
    lines = [
        'tcp ESTAB 0 0 10.0.0.2:5555 192.0.2.7:443 users:(("p",pid=1,fd=3))',
        'tcp ESTAB 0 0 [::1]:5555 [::ffff:192.0.2.7]:443 users:(("p",pid=1,fd=3))',
        'tcp ESTAB 0 0 10.0.0.2:5555 192.0.2.8:443 users:(("p",pid=1,fd=3))',
        'tcp ESTAB 0 0 10.0.0.2:5555 192.0.2.7:80 users:(("p",pid=1,fd=3))',
        'udp ESTAB 0 0 10.0.0.2:5555 192.0.2.7:443 users:(("p",pid=1,fd=3))',
    ]
    assert connection_guard.without_forecast(lines, {"192.0.2.7"}) == lines[2:]


@pytest.mark.parametrize(("allowed", "status"), [(True, 0), (False, GUARD_EXIT_CODE)])
def test_the_guard_lets_a_forecast_connection_pass_only_when_allowed(
    tmp_path: Path, allowed: bool, status: int
) -> None:
    """The same connection ends a session that has no allowance."""
    rig = Rig(tmp_path, "wait", SIMULATED)
    line = 'tcp ESTAB 0 0 10.0.0.2:5555 192.0.2.7:443 users:(("p",pid=1,fd=3))'
    looks: list[int] = []

    def look(pid: int) -> list[str]:
        """Report the connection and count the looks.

        Returns
        -------
        offending : `list` [`str`]
            The one line.
        """
        looks.append(pid)
        return [line]

    launcher = rig.launcher(
        allow_cloud_forecast=allowed, connection_check=look, forecast_lookup=lambda: {"192.0.2.7"}
    )
    if allowed:
        threading.Thread(
            target=lambda: wait_for(lambda: len(looks) >= 3) and launcher.request_stop(), daemon=True
        ).start()

    assert launcher.run() == status


def _world_with_phd2(rig: Rig, root: Path, environ: dict[str, str]) -> World:
    """Give the fake world a real-PHD2 record and a launch note.

    Returns
    -------
    world : `World`
        The fake world, with ``phd2`` and ``notes`` set.
    """
    from simulator.phd2_launch import Phd2Instance

    world = rig.world(root, environ)
    world.guider = "phd2"
    world.phd2 = Phd2Instance(2, 4401, "Astrometrics simulator 2", 4500, root)
    world.notes = ["a launch note"]
    return world


def test_guiding_follows_the_operator_step_for_the_real_phd2(tmp_path: Path) -> None:
    """The guiding step runs once after the operator, with the PHD2 record."""
    rig = Rig(tmp_path, "wait", SIMULATED)
    order: list[str] = []
    seen: list[tuple] = []

    def guiding(phd2: object, should_stop: Callable[[], bool]) -> object:
        """Note the call and report guiding.

        Returns
        -------
        outcome : `GuidingOutcome`
            A made-up outcome.
        """
        from simulator.guiding_operator import GUIDING, GuidingOutcome

        order.append("guiding")
        seen.append((phd2, should_stop()))
        return GuidingOutcome(GUIDING, "ok")

    launcher = rig.launcher(
        world_builder=lambda root, environ: _world_with_phd2(rig, root, environ),
        operator=lambda *args: order.append("operator") or {},
        guiding_operator=guiding,
    )
    thread = threading.Thread(target=launcher.run)
    thread.start()
    assert wait_for(lambda: bool(seen))
    launcher.request_stop()
    thread.join(timeout=30)
    assert order == ["operator", "guiding"]
    assert seen[0][0].event_port == 4401
    assert launcher.guiding_outcome is not None
    assert launcher.guiding_outcome.status == "guiding"


def test_the_operator_steps_run_with_the_worlds_offline_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both operator steps run offline with the world's settings."""
    monkeypatch.delenv("ASTROMETRICS_OFFLINE", raising=False)
    monkeypatch.setenv("ASTROMETRICS_CONFIG", "/real/settings.toml")
    rig = Rig(tmp_path, "wait", SIMULATED)
    seen: dict[str, dict[str, str | None]] = {}

    def look(step: str) -> None:
        """Note the identity variables as the step sees them."""
        seen[step] = {
            name: os.environ.get(name)
            for name in ("ASTROMETRICS_OFFLINE", "ASTROMETRICS_CONFIG", "ASTROMETRICS_CONFIG_PATH")
        }

    def guiding(phd2: object, should_stop: Callable[[], bool]) -> object:
        """Note the identity and report guiding.

        Returns
        -------
        outcome : `GuidingOutcome`
            A made-up outcome.
        """
        from simulator.guiding_operator import GUIDING, GuidingOutcome

        look("guiding")
        return GuidingOutcome(GUIDING, "ok")

    holder: dict[str, World] = {}

    def build(root: Path, environ: dict[str, str]) -> World:
        """Build the fake world and keep it.

        Returns
        -------
        world : `World`
            The fake world with a PHD2 record.
        """
        holder["world"] = _world_with_phd2(rig, root, environ)
        return holder["world"]

    launcher = rig.launcher(
        world_builder=build,
        operator=lambda *args: look("operator") or {},
        guiding_operator=guiding,
    )
    thread = threading.Thread(target=launcher.run)
    thread.start()
    assert wait_for(lambda: "guiding" in seen)
    launcher.request_stop()
    thread.join(timeout=30)
    expected = str(holder["world"].config_path)
    for step in ("operator", "guiding"):
        assert seen[step]["ASTROMETRICS_OFFLINE"] == "1"
        assert seen[step]["ASTROMETRICS_CONFIG"] == expected
        assert seen[step]["ASTROMETRICS_CONFIG_PATH"] == expected
    assert "ASTROMETRICS_OFFLINE" not in os.environ
    assert os.environ["ASTROMETRICS_CONFIG"] == "/real/settings.toml"


def test_the_stand_in_guider_gets_no_guiding_step(tmp_path: Path) -> None:
    """A world without a real PHD2 is not guided by the operator."""
    rig = Rig(tmp_path, "wait", SIMULATED)
    operated: list[int] = []
    guided: list[int] = []
    launcher = rig.launcher(
        operator=lambda *args: operated.append(1) or {},
        guiding_operator=lambda *args: guided.append(1),
    )
    thread = threading.Thread(target=launcher.run)
    thread.start()
    assert wait_for(lambda: bool(operated))
    time.sleep(0.3)
    launcher.request_stop()
    thread.join(timeout=30)
    assert guided == []


def test_a_guiding_step_that_raises_does_not_stop_the_session(tmp_path: Path) -> None:
    """A crash in the guiding step is a warning, and the app keeps running."""
    rig = Rig(tmp_path, "wait", SIMULATED)
    called: list[int] = []

    def broken(phd2: object, should_stop: Callable[[], bool]) -> object:
        """Fail like a bug in the step.

        Raises
        ------
        RuntimeError
            Always.
        """
        called.append(1)
        raise RuntimeError("boom")

    launcher = rig.launcher(
        world_builder=lambda root, environ: _world_with_phd2(rig, root, environ),
        guiding_operator=broken,
    )
    thread = threading.Thread(target=launcher.run)
    thread.start()
    assert wait_for(lambda: bool(called))
    launcher.request_stop()
    thread.join(timeout=30)
    assert launcher.guiding_outcome is None


def test_the_worlds_notes_reach_the_backend_as_launch_notes(tmp_path: Path) -> None:
    """A note from the world (such as a fallback guider) is passed on."""
    rig = Rig(tmp_path, "wait", SIMULATED)
    launcher = rig.launcher(
        world_builder=lambda root, environ: _world_with_phd2(rig, root, environ),
        guiding_operator=lambda *args: None,
    )
    thread = threading.Thread(target=launcher.run)
    thread.start()
    assert wait_for(rig.record.exists)
    launcher.request_stop()
    thread.join(timeout=30)
    notes = rig.starts()[0]["environment"][launch.LAUNCH_NOTES_VARIABLE]
    assert "a launch note" in notes.splitlines()


def test_the_backend_is_told_the_port(tmp_path: Path) -> None:
    """The port given to the launcher wins over the one in the environment."""
    launcher = Launcher(environ={"ASTROMETRICS_PORT": "5000"}, root=tmp_path, port=5100)

    assert launcher.environ["ASTROMETRICS_PORT"] == "5100"


def test_hand_back_ends_when_the_real_telescope_is_chosen(tmp_path: Path) -> None:
    """In WSL the launcher runs only the simulator, whatever was saved."""
    rig = Rig(tmp_path, "switch:real", REAL)
    launcher = rig.launcher(hand_back=True)
    assert launcher.run() == RESTART_EXIT_CODE
    assert launcher.sessions == [SIMULATED]
    assert rig.events == ["built", "stopped", "removed"]
    assert len(rig.starts()) == 1


def test_hand_back_starts_the_simulator_again_when_it_is_chosen_again(tmp_path: Path) -> None:
    """After a failed start the user may choose Simulated once more."""
    rig = Rig(tmp_path, "switch:simulated;exit:0")
    assert rig.launcher(hand_back=True).run() == 0
    assert len(rig.starts()) == 2


def test_no_telescope_reason_runs_one_session_without_a_world(tmp_path: Path) -> None:
    """The Windows launcher's reason reaches the backend; no world is built."""
    rig = Rig(tmp_path, "switch:real", SIMULATED)
    assert rig.launcher(no_telescope_reason="WSL is not there").run() == RESTART_EXIT_CODE
    assert rig.events == []
    environment = rig.starts()[0]["environment"]
    assert environment[ACTIVE_SOURCE_VARIABLE] == NO_TELESCOPE
    assert environment[LAUNCH_ERROR_VARIABLE] == "WSL is not there"


def test_hand_back_waits_for_the_launcher_before_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The app may be started again while the last simulator cleans up."""
    rig = Rig(tmp_path, "exit:0", SIMULATED)
    refusals = [True] * 3

    def acquire(root: Path) -> object:
        """Refuse the lock a few times, as if another launcher held it.

        Returns
        -------
        lock : `object`
            The lock, or `None`.
        """
        return None if refusals and refusals.pop() else acquire_world_lock(root)

    monkeypatch.setattr(launch, "acquire_world_lock", acquire)
    assert rig.launcher(hand_back=True).run() == 0
    assert rig.events == ["built", "stopped", "removed"]

    refusals.append(True)
    assert rig.launcher().run() == LOCKED_EXIT_CODE  # on Linux it does not wait
