"""Purpose: A simulated telescope computer for tests, behind a real SSH server.

Description: The `telescope` fixture runs the simulator's ``sshd`` on
127.0.0.1 with throwaway keys and puts the world's ``ssh`` first on the path.
The `bus` fixture runs a private D-Bus with a stand-in for KStars on it
(`fake_ekos.py`). A test file imports both names. Nothing here starts a
simulator, reads ``~/.ssh`` or uses the user's desktop bus.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from pathlib import Path

import psutil
import pytest

from simulator import telescope_ssh
from simulator.observatory import SUPERVISOR_SCRIPT, choose_free_port, is_listening

__all__ = ["Telescope", "bus", "private_bus", "running_telescope", "telescope", "wait_until"]


def wait_until(condition: Callable[[], object], seconds: float = 10.0) -> bool:
    """Wait until a condition holds.

    Returns
    -------
    held : `bool`
        `False` when it did not hold in time.
    """
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.05)
    return False


class Telescope:
    """A simulated telescope computer: an SSH server and a home folder."""

    def __init__(self, root: Path, bus_address: str, forwarded_port: int) -> None:
        self.root = root
        self.home = root / "standin" / "home"
        self.home.mkdir(parents=True)
        self.bin = root / "standin" / "bin"
        self.bin.mkdir()
        self.port = choose_free_port()
        self.forwarded_port = forwarded_port
        telescope_ssh.write_server(root, self.home, self.port, forwarded_port, bus_address)
        telescope_ssh.write_client(root, self.port, self.bin / "ssh")
        self.server: subprocess.Popen | None = None
        self.start()

    def start(self) -> None:
        """Start the server under the supervisor, as the simulator does."""
        self.server = subprocess.Popen(
            [sys.executable, str(SUPERVISOR_SCRIPT), "--", *telescope_ssh.server_command(self.root)],
            stderr=subprocess.DEVNULL,
        )
        if not wait_until(lambda: is_listening(self.port)):
            pytest.fail("The SSH server did not start.")

    def sessions(self) -> list[psutil.Process]:
        """List the server's processes.

        Returns
        -------
        sessions : `list` [`psutil.Process`]
            The listener and one or two processes for each connection.
        """
        return psutil.Process(self.server.pid).children(recursive=True)

    def stop(self) -> list[psutil.Process]:
        """Stop the server.

        Returns
        -------
        processes : `list` [`psutil.Process`]
            What ran before.
        """
        processes = self.sessions()
        self.server.terminate()
        self.server.wait(timeout=15)
        return processes


def is_attached(folder: Path) -> bool:
    """Say whether a file system is attached at a folder, also a dead one.

    Returns
    -------
    attached : `bool`
        Read from the system's list, because asking a dead one fails.
    """
    mounts = Path("/proc/mounts")
    return mounts.exists() and any(
        line.split()[1] == str(folder) for line in mounts.read_text(encoding="utf-8").splitlines()
    )


@contextmanager
def private_bus() -> Generator[str]:
    """Run a D-Bus with nothing on it, as when KStars is closed.

    Yields
    ------
    address : `str`
        The bus address.
    """
    # Not below the test's folder: a socket's path has a length limit.
    runtime = Path(tempfile.mkdtemp(prefix="astro-bus-"))
    address = f"unix:path={runtime}/bus"
    try:
        # Flatpak starts the desktop's file service on this bus. In the user's
        # own runtime folder it would take the place of the real one, and no
        # Flatpak program of the user could start afterwards.
        daemon = subprocess.Popen(
            ["dbus-daemon", "--session", "--nofork", f"--address={address}"],
            env={**os.environ, "XDG_RUNTIME_DIR": str(runtime)},
        )
    except FileNotFoundError:
        pytest.skip("dbus-daemon is not installed")
    try:
        if not wait_until((runtime / "bus").exists):
            pytest.fail("The private D-Bus did not start.")
        yield address
    finally:
        daemon.terminate()
        daemon.wait(timeout=5)
        # The file service ends with its bus and leaves its folder attached.
        attached = runtime / "doc"
        if not wait_until(lambda: not is_attached(attached), 1.0):
            subprocess.run(["fusermount3", "-u", "-z", str(attached)], check=False, capture_output=True)
        shutil.rmtree(runtime, ignore_errors=True)


@contextmanager
def running_telescope(root: Path, folder: Path, bus_address: str) -> Generator[Telescope]:
    """Run the SSH server and put its ``ssh`` first on the path.

    Parameters
    ----------
    root : `pathlib.Path`
        The folder of the simulated world.
    folder : `pathlib.Path`
        A temporary folder for the sockets.
    bus_address : `str`
        The D-Bus that a login reaches.

    Yields
    ------
    telescope : `Telescope`
        The simulated telescope computer.
    """
    runtime = folder / "run"
    runtime.mkdir(mode=0o700)
    short = Path(tempfile.gettempdir()) / f"astro-ssh-{os.getpid()}"
    computer = None
    with pytest.MonkeyPatch.context() as patch:
        # Short, because a socket's path has a length limit.
        patch.setattr("wayfindinglib.drivers.stellarmate_interface._LONGEST_SOCKET_FOLDER", 200)
        short.unlink(missing_ok=True)
        short.symlink_to(runtime)
        patch.setenv("XDG_RUNTIME_DIR", str(short))
        try:
            computer = Telescope(root, bus_address, choose_free_port())
            patch.setenv("PATH", f"{computer.bin}{os.pathsep}{os.environ['PATH']}")
            yield computer
        finally:
            if computer is not None:
                computer.stop()
            short.unlink()


@pytest.fixture
def bus(tmp_path: Path) -> Iterator[str]:
    """Run a private D-Bus with the stand-in for KStars on it.

    Yields
    ------
    address : `str`
        The bus address.
    """
    pytest.importorskip("jeepney")
    with private_bus() as address:
        service = subprocess.Popen(
            [sys.executable, str(Path(__file__).with_name("fake_ekos.py"))],
            env={
                **os.environ,
                "DBUS_SESSION_BUS_ADDRESS": address,
                "FAKE_EKOS_OFFERS": str(tmp_path / "offers.xml"),
            },
            stdout=subprocess.PIPE,
            text=True,
        )
        try:
            if service.stdout.readline() != "ready\n":
                pytest.fail("The stand-in for KStars did not start.")
            yield address
        finally:
            service.terminate()
            service.wait(timeout=5)


@pytest.fixture
def telescope(tmp_path: Path, bus: str) -> Iterator[Telescope]:
    """Run the simulated telescope computer.

    Yields
    ------
    telescope : `Telescope`
        Its ``ssh`` is first on the path.
    """
    with running_telescope(tmp_path / "world with a space", tmp_path, bus) as computer:
        yield computer
