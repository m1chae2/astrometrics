"""Purpose: Start an INDI server with simulators, for the live tests.

Description: A live test drives whatever answers on a port, so it must never
use a server it did not start. `running_simulators` starts one on a free
port, with its own home folder, and stops it afterwards. Before anything
connects to a device it reads which program drives each device and refuses
any that is not an INDI simulator. The ports of a real INDI server, PHD2 and
the app are refused as well.

The settings the tests use are written into the temporary folder, so the
user's own are not read or changed.

The tests run on Linux and on Windows. INDI's servers and simulators exist
only on Linux, so on Windows they run in the WSL distribution that
``ASTROMETRICS_TEST_WSL`` names, and the app under test runs on Windows.
"""

import os
import shlex
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import pytest

from simulator import mount_driver
from simulator.errors import GuardError
from simulator.mount_pointing import SMALLEST_STEP_COUNT
from simulator.observatory import (
    choose_free_port,
    indi_home,
    indi_socket_name,
    indiserver_environment,
)
from simulator.observatory_guard import FORBIDDEN_PORTS
from simulator.settings import simulator_config_text

MOUNT_DRIVER = "indi_simulator_telescope"
DOME_DRIVER = "indi_simulator_dome"
CAMERA_DRIVER = "indi_simulator_ccd"
MOUNT_DEVICE = "Telescope Simulator"
DOME_DEVICE = "Dome Simulator"
SIMULATOR_PREFIX = "indi_simulator_"

NEAR_POLE_DEC = 89.0
"""The declination of the first slew of a mount simulator. It starts at the
pole, with an hour axis that depends on the time of day. A slew that ends next
to the pole stays high whatever that axis does, and from there a slew along
one hour angle only turns the declination axis."""

_PROGRAMS = ("indiserver", "indi_getprop", "indi_setprop", MOUNT_DRIVER, DOME_DRIVER, CAMERA_DRIVER)

WSL_DISTRIBUTION = os.environ.get("ASTROMETRICS_TEST_WSL", "") if sys.platform == "win32" else ""


def _has_programs() -> bool:
    """Say whether the INDI programs are installed.

    Returns
    -------
    is_installed : `bool`
        On Windows, whether the WSL distribution of the tests has them.
    """
    if sys.platform != "win32":
        return all(shutil.which(name) is not None for name in _PROGRAMS)
    if not WSL_DISTRIBUTION:
        return False
    looking = indi_command("which", *_PROGRAMS)
    return subprocess.run(looking, capture_output=True, check=False).returncode == 0


def indi_command(*command: str, home: str = "") -> list[str]:
    """Give the command that runs an INDI program on this system.

    Parameters
    ----------
    *command : `str`
        The program and its arguments.
    home : `str`, optional
        On Windows, a name for a new home folder inside WSL.

    Returns
    -------
    command : `list` [`str`]
        The same on Linux, and a call through WSL on Windows.
    """
    if sys.platform != "win32":
        return list(command)
    line = shlex.join(command)
    if home:
        line = f"export HOME=$(mktemp -d -t {home}-XXXX); mkdir $HOME/.indi; exec {line}"
    return ["wsl.exe", "-d", WSL_DISTRIBUTION, "--exec", "bash", "-c", line]


def is_listening(port: int) -> bool:
    """Say whether a server on this computer accepts a connection.

    Parameters
    ----------
    port : `int`
        The port.

    Returns
    -------
    is_open : `bool`
        `True` when it does.
    """
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1.0):
            return True
    except OSError:
        return False


needs_indi_simulators = pytest.mark.skipif(
    os.environ.get("ASTROMETRICS_FAST_TEST") == "1" or not _has_programs(),
    reason="The INDI server and simulators are not installed, or ASTROMETRICS_FAST_TEST is set.",
)
"""Skips a live test where the INDI programs are missing."""


def refuse_guarded_port(port: int) -> None:
    """Refuse a port that belongs to a real service.

    Parameters
    ----------
    port : `int`
        The port.

    Raises
    ------
    GuardError
        If a real INDI server, PHD2 or the app uses it.
    """
    if port in FORBIDDEN_PORTS:
        raise GuardError(f"Port {port} belongs to a real service; a live test may not use it.")


def driver_programs(port: int) -> dict[str, str]:
    """Read which program drives each device of a local INDI server.

    Reading ``DRIVER_INFO`` does not connect to the devices themselves.

    Parameters
    ----------
    port : `int`
        The server's port on this computer.

    Returns
    -------
    programs : `dict` [`str`, `str`]
        Device name to the name of its driver program.
    """
    refuse_guarded_port(port)
    reply = subprocess.run(
        indi_command(
            "indi_getprop", "-h", "127.0.0.1", "-p", str(port), "-t", "2", "*.DRIVER_INFO.DRIVER_EXEC"
        ),
        capture_output=True,
        text=True,
        check=False,
    )
    programs = {}
    for line in reply.stdout.splitlines():
        name, _, program = line.partition("=")
        programs[name.split(".")[0]] = program.strip()
    return programs


def require_simulators(port: int, expected_count: int) -> None:
    """Refuse a server that has any device that is not a simulator.

    Parameters
    ----------
    port : `int`
        The server's port on this computer.
    expected_count : `int`
        How many devices it should have. The check waits for them.

    Raises
    ------
    GuardError
        If a device is missing or its driver is not an INDI simulator.
    """
    deadline = time.monotonic() + 20.0
    programs = driver_programs(port)
    while len(programs) < expected_count and time.monotonic() < deadline:
        programs = driver_programs(port)
    others = {name: program for name, program in programs.items() if not program.startswith(SIMULATOR_PREFIX)}
    if others or len(programs) < expected_count:
        raise GuardError(f"The INDI server on port {port} has other devices than simulators: {programs}.")


@contextmanager
def running_simulators(root: Path, *drivers: str) -> Generator[int]:
    """Run an INDI server with simulator drivers, and stop it at the end.

    Parameters
    ----------
    root : `pathlib.Path`
        A temporary folder.
    *drivers : `str`
        The driver programs. Each must be an INDI simulator.

    Yields
    ------
    port : `int`
        The server's port on this computer.

    Raises
    ------
    GuardError
        If a driver is not a simulator.
    """
    if any(not driver.startswith(SIMULATOR_PREFIX) for driver in drivers):
        raise GuardError(f"Only INDI simulators may be started, not {drivers}.")
    port = choose_free_port()
    refuse_guarded_port(port)
    (indi_home(root) / ".indi").mkdir(parents=True)
    with (root / "indiserver.log").open("wb") as log:
        server = subprocess.Popen(
            indi_command(
                "indiserver", "-p", str(port), "-u", indi_socket_name(root), *drivers, home="indi-test"
            ),
            env={**os.environ, **indiserver_environment(root)},
            stdout=log,
            stderr=subprocess.STDOUT,
        )
    try:
        deadline = time.monotonic() + 20.0
        while not is_listening(port):
            if server.poll() is not None or time.monotonic() > deadline:
                raise GuardError(f"The INDI server did not start; see {root / 'indiserver.log'}.")
            time.sleep(0.1)
        require_simulators(port, len(drivers))
        yield port
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()


def set_property(port: int, setting: str) -> None:
    """Set a property of a simulator from outside the app.

    For the state a test needs before the app takes over, which the app
    itself may refuse to set.

    Parameters
    ----------
    port : `int`
        The port of a server that `running_simulators` started.
    setting : `str`
        ``device.property.element=value``, as ``indi_setprop`` takes it.
    """
    refuse_guarded_port(port)
    subprocess.run(
        indi_command("indi_setprop", "-h", "127.0.0.1", "-p", str(port), setting), check=True, timeout=20
    )


def write_settings(root: Path, port: int) -> Path:
    """Write settings that name the test's own server and folders.

    Parameters
    ----------
    root : `pathlib.Path`
        A temporary folder.
    port : `int`
        The INDI server's port.

    Returns
    -------
    config_path : `pathlib.Path`
        The settings file.
    """
    refuse_guarded_port(port)
    config_path = root / "astrometrics.config.toml"
    config_path.write_text(simulator_config_text(root, port, choose_free_port()), encoding="utf-8")
    return config_path


@contextmanager
def running_real_mount(
    root: Path, drivers: tuple[str, ...] = (), cameras: tuple[str, ...] = ()
) -> Generator[int]:
    """Run the real mount's driver on simulated motors, with a site.

    The driver never gets another serial port than that of the motors played
    here, so it cannot reach a mount that is plugged in.

    Parameters
    ----------
    root : `pathlib.Path`
        A temporary folder.
    drivers : `tuple` [`str`, ...], optional
        More drivers for the server: INDI simulators, or the simulator's own.
    cameras : `tuple` [`str`, ...], optional
        Camera devices that are told the mount's name before they start.

    Yields
    ------
    port : `int`
        The port of the INDI server on this computer. The mount is
        connected, knows the time and has the site of the settings.

    Notes
    -----
    Raises `GuardError` if the driver has another serial port.
    """
    program = root / mount_driver.REAL_MOUNT_DRIVER
    if reason := mount_driver.prepare(root, program):
        pytest.skip(f"The real mount's driver cannot run: {reason}.")
    port = choose_free_port()
    refuse_guarded_port(port)
    (indi_home(root) / ".indi").mkdir(parents=True)
    mount_driver.tell_cameras(indi_home(root) / ".indi", mount_driver.REAL_MOUNT, cameras)
    link = mount_driver.motor_port(root)
    commands = [
        mount_driver.motor_command(root, sys.executable),
        ["indiserver", "-p", str(port), "-u", indi_socket_name(root), str(program), *drivers],
    ]
    running = []
    try:
        with (root / "indiserver.log").open("wb") as log:
            for command, is_up in zip(commands, (link.exists, lambda: is_listening(port)), strict=True):
                environment = {**os.environ, **indiserver_environment(root)}
                running.append(
                    subprocess.Popen(command, env=environment, stdout=log, stderr=subprocess.STDOUT)
                )
                _wait(is_up, "The motors or the INDI server did not start.")
        _wait(lambda: mount_driver.REAL_MOUNT in driver_programs(port), "The driver did not start.")
        for setting in mount_driver.connection_settings(root):
            set_property(port, setting)
        name = f"{mount_driver.REAL_MOUNT}.DEVICE_PORT.PORT"
        _wait(lambda: read_property(port, name) == str(link), "The driver has another serial port.")
        set_property(port, f"{mount_driver.REAL_MOUNT}.CONNECTION.CONNECT=On")
        name = f"{mount_driver.REAL_MOUNT}.CURRENTSTEPPERS.RAStepsCurrent"
        # Just after it connects, the driver shows made-up counts, and a slew
        # sent then goes the wrong way.
        _wait(
            lambda: float(read_property(port, name) or 0.0) > SMALLEST_STEP_COUNT,
            "The driver did not connect to the motors.",
        )
        moment = f"{datetime.now(UTC):%Y-%m-%dT%H:%M:%S}"
        set_property(port, f"{mount_driver.REAL_MOUNT}.TIME_UTC.UTC;OFFSET={moment};-7")
        set_property(port, f"{mount_driver.REAL_MOUNT}.GEOGRAPHIC_COORD.LAT;LONG;ELEV=40;255;1500")
        yield port
    finally:
        for process in reversed(running):
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def _wait(condition: Callable[[], bool], problem: str) -> None:
    """Wait up to 20 seconds.

    Raises
    ------
    GuardError
        With `problem`, if the condition does not come.
    """
    deadline = time.monotonic() + 20.0
    while not condition():
        if time.monotonic() > deadline:
            raise GuardError(problem)
        time.sleep(0.1)


def read_property(port: int, name: str) -> str:
    """Read one element of a device.

    Parameters
    ----------
    port : `int`
        The port of a server started here.
    name : `str`
        ``device.property.element``.

    Returns
    -------
    value : `str`
        Empty when it is not there.
    """
    refuse_guarded_port(port)
    reply = subprocess.run(
        indi_command("indi_getprop", "-h", "127.0.0.1", "-p", str(port), "-t", "2", name),
        capture_output=True,
        text=True,
        check=False,
    )
    return reply.stdout.strip().partition("=")[2]
