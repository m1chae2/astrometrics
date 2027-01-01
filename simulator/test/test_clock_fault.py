"""Purpose: Test the wrong clock of the simulated telescope computer.

Description: The SSH test reads the time the way the app does, from the
simulator's own SSH server. The relay test stands a few lines of text in for
PHD2. No clock of this computer is changed.
"""

import json
import socket
import threading
import time
from pathlib import Path

import pytest

from simulator import clock_fault, telescope_ssh, trouble
from simulator.observatory import SimulatedObservatory, SimulationKind, choose_free_port
from simulator.settings import simulator_config_text
from simulator.test.telescope_support import Telescope, wait_until
from wayfindinglib.drivers.ekos.dbus_client import SshTransport
from wayfindinglib.drivers.stellarmate_interface import StellarMateInterface

BEHIND = -349200.0
"""The clock of 29 December 2026: 4 days and 1 hour behind, in seconds."""


@pytest.mark.skipif(bool(telescope_ssh.missing_ssh_programs()), reason="the SSH programs are not installed")
def test_the_app_reads_a_wrong_time_over_ssh(telescope: Telescope, bus: str) -> None:
    """``date`` on the telescope computer is as far behind as asked."""
    telescope.stop()
    programs = clock_fault.write_date_program(telescope_ssh.ssh_folder(telescope.root) / "clock", BEHIND)
    telescope_ssh.write_server(
        telescope.root, telescope.home, telescope.port, telescope.forwarded_port, bus, programs
    )
    telescope_ssh.write_client(telescope.root, telescope.port, telescope.bin / "ssh")
    telescope.start()
    interface = StellarMateInterface(telescope_ssh.host_name(), str(telescope.home / "Pictures"))

    there = SshTransport(interface).read_clock()

    assert there - time.time() == pytest.approx(BEHIND, abs=10.0)


def test_a_wrong_clock_left_by_an_earlier_session_is_removed(tmp_path: Path) -> None:
    """Also when there is none to remove."""
    folder = clock_fault.write_date_program(tmp_path / "clock", -349_200.0)

    clock_fault.remove_date_program(folder)
    clock_fault.remove_date_program(folder)

    assert not (folder / "date").exists()


def test_only_the_time_of_a_message_moves() -> None:
    """PHD2's event keeps everything but its time."""
    line = b'{"Event":"GuideStep","Timestamp":1798600000.125,"Frame":3,"RADistanceRaw":0.5}\r'

    moved = json.loads(clock_fault.shift_times(line, BEHIND))

    assert moved == {
        "Event": "GuideStep",
        "Timestamp": pytest.approx(1798600000.125 + BEHIND),
        "Frame": 3,
        "RADistanceRaw": 0.5,
    }
    assert clock_fault.shift_times(b'{"jsonrpc":"2.0","id":1}\r', BEHIND) == b'{"jsonrpc":"2.0","id":1}\r'


def test_the_relay_passes_both_ways_and_moves_the_times_from_phd2() -> None:
    """A message in two pieces arrives whole; what the app asks is kept."""
    phd2 = socket.create_server(("127.0.0.1", 0))
    listen = choose_free_port()
    arguments = ["--listen", str(listen), "--target", str(phd2.getsockname()[1]), "--seconds", "-100"]
    threading.Thread(target=clock_fault.main, args=(arguments,), daemon=True).start()
    app = None

    def connect() -> bool:
        """Reach the relay once it listens.

        Returns
        -------
        is_there : `bool`
            Whether it answered.
        """
        nonlocal app
        try:
            app = socket.create_connection(("127.0.0.1", listen), timeout=5)
        except OSError:
            return False
        return True

    assert wait_until(connect)
    with phd2, app, phd2.accept()[0] as server:
        app.sendall(b'{"method":"get_app_state","Timestamp":5}\r\n')
        assert server.recv(200) == b'{"method":"get_app_state","Timestamp":5}\r\n'
        server.sendall(b'{"Timestamp":1000.')
        time.sleep(0.1)
        server.sendall(b"500}\r\n")
        assert app.makefile("rb").readline() == b'{"Timestamp":900.500}\r\n'


def test_the_world_names_the_relay_as_phd2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The app's settings lead through the relay to PHD2's own port."""
    world = SimulatedObservatory(tmp_path, SimulationKind.SIMULATED_SKY, 17000, 17001)
    world.config_path.write_text(simulator_config_text(tmp_path, 17000, 17001), encoding="utf-8")
    started: list[list[str]] = []
    monkeypatch.setattr(world, "_launch", lambda _name, command, *_: started.append(command))
    monkeypatch.setattr(world, "_wait_listening", lambda ports: None)
    monkeypatch.setenv(trouble.TROUBLE_VARIABLE, f"clock={BEHIND}")

    port = world._start_clock_relay(world._faults().clock_s)

    assert f'phd2_port = "{port}"' in world.config_path.read_text(encoding="utf-8")
    assert started[0][-6:] == ["--listen", str(port), "--target", "17001", "--seconds", str(BEHIND)]
