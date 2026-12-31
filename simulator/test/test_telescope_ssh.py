"""Purpose: Test the app's SSH code against the simulator's real SSH server.

Description: Each test runs a real ``sshd`` on 127.0.0.1 with throwaway keys,
in a temporary folder, and the app's own classes (`StellarMateInterface`,
`SshTransport`, `SshPortForward`) reach it as they reach the telescope
computer. A small service on a private D-Bus plays KStars. Nothing here starts
a simulator, reads ``~/.ssh`` or uses the user's desktop bus.
"""

import getpass
import json
import os
import queue
import signal
import socket
import statistics
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import psutil
import pytest

from astrometricslib.drivers import is_loopback_host
from astrometricslib.exceptions import ExternalServiceError, HardwareError
from simulator import telescope_ssh
from simulator.errors import SimulationUnavailableError
from simulator.observatory import (
    SimulatedObservatory,
    SimulationKind,
    choose_free_port,
    is_listening,
)
from simulator.test.telescope_support import Telescope, wait_until
from wayfindinglib.drivers.ekos.dbus_client import Call, SshTransport
from wayfindinglib.drivers.ssh_port_forward import SshPortForward
from wayfindinglib.drivers.stellarmate_interface import StellarMateInterface

pytestmark = pytest.mark.skipif(
    bool(telescope_ssh.missing_ssh_programs()), reason="the SSH programs are not installed"
)

KSTARS = "org.kde.kstars"


@pytest.fixture
def transport(telescope: Telescope) -> SshTransport:
    """Reach the simulated telescope computer as the app does.

    Returns
    -------
    transport : `SshTransport`
        The app's one way to reach Ekos.
    """
    return SshTransport(StellarMateInterface(telescope_ssh.host_name(), str(telescope.home / "Pictures")))


def _say(text: str) -> Call:
    """Build a call that gives its text back.

    Returns
    -------
    call : `Call`
        The call.
    """
    return Call(KSTARS, "/Echo", "org.kde.kstars.Echo", "say", "s", (text,))


def test_the_app_knows_the_simulated_computer_as_this_one() -> None:
    """So it installs nothing there: its timed jobs are the user's own."""
    assert all(map(is_loopback_host, telescope_ssh.ACCEPTED_NAMES))


def test_texts_come_back_unchanged(transport: SshTransport) -> None:
    """Shell characters, quotes, spaces and new lines are only text."""
    texts = ['it\'s $HOME `id` "x"; echo no', "α Lyræ\nsecond line", "", "-x --y", "a\\b%s*?[!]"]

    replies = transport.run([_say(text) for text in texts])

    assert [reply.value for reply in replies] == texts


def test_one_batch_holds_good_and_bad_calls(transport: SshTransport) -> None:
    """Each call has its own answer, in order, and a failure stops nothing."""
    good, bad, closed, listed = transport.run([
        _say("first"),
        Call(KSTARS, "/Echo", "org.kde.kstars.Echo", "break"),
        Call("org.kde.closed", "/Echo", "org.kde.kstars.Echo", "say", "s", ("x",)),
        Call(KSTARS, "/Echo", "org.kde.kstars.Echo", "count", "as", ("2", "a b", "c")),
    ])

    assert good.value == "first"
    assert (bad.ok, bad.missing_program, "it does not work" in bad.error) == (False, False, True)
    assert (closed.ok, closed.missing_program) == (False, False)
    assert listed.value == 2


def test_files_are_written_read_and_moved(transport: SshTransport, telescope: Telescope) -> None:
    """A large plan arrives whole, a script can run, and others can read it."""
    folder = telescope.home / "Pictures" / ".astrometrics-plans" / "it's a night"
    text = "".join(f"<Job>{number} 'ä' $x</Job>\n" for number in range(12_000))
    files = {str(folder / "plan.esl"): text, str(folder / "wait.sh"): "#!/bin/sh\nexit 0\n"}

    transport.write_files(files)

    assert len(text.encode()) > 250_000
    assert (folder / "plan.esl").read_text(encoding="utf-8") == text
    assert not list(folder.glob("*.part"))
    assert os.access(folder / "wait.sh", os.X_OK)
    # KStars reads the plan from its own sandbox, as the same user.
    assert (folder / "plan.esl").stat().st_uid == os.getuid()
    assert transport.read_file(str(folder / "plan.esl")).rstrip("\n") == text.rstrip("\n")
    transport.move_file(str(folder / "plan.esl"), str(folder / "old" / "plan.esl"))
    assert (folder / "old" / "plan.esl").exists()
    with pytest.raises(HardwareError):
        transport.read_file(str(folder / "plan.esl"))


def test_the_logs_and_settings_of_kstars_are_found(
    transport: SshTransport, telescope: Telescope, tmp_path: Path
) -> None:
    """They are at the real computer's places, for D-Bus and for downloads."""
    user_home = tmp_path / "user"
    data = user_home / ".var/app/org.kde.kstars"
    (data / "data/kstars/analyze").mkdir(parents=True)
    (data / "config").mkdir()
    (data / "config/kstarsrc").write_text("[Scheduler]\nSchedulerShutdownEnabled=false\n", encoding="utf-8")
    log = data / "data/kstars/analyze/ekos-2026-12-25T10-00-00.analyze"
    log.write_text(
        "AnalyzeStartTime,2026-12-25 10:00:00.000,MST\nTemperature,1.0,9.0\nTemperature,2.0,8.5\n"
        "CaptureComplete,3.0,60.000,L,1.2,/p/a_001.fits,9,300,0.3\nMountState,4.0,Tracking\n",
        encoding="utf-8",
    )
    telescope_ssh.link_ekos_folders(telescope.home, user_home)
    telescope_ssh.link_ekos_folders(telescope.home, user_home)

    lines = transport.read_focus_log().split("\n")
    assert lines == ["AnalyzeStartTime,2026-12-25 10:00:00.000,MST", "Temperature,2.0,8.5"]
    assert "a_001.fits" in transport.read_captures("/p/a_")
    assert "SchedulerShutdownEnabled=false" in transport.read_settings()
    tasks = telescope.home / "queue"
    (tasks / "collections").mkdir(parents=True)
    (tasks / "templates/system").mkdir(parents=True)
    (tasks / "collections/observatory_shutdown.json").write_text('{"tasks": []}\n', encoding="utf-8")
    (tasks / "templates/system/mount.json").write_text('{"templates": [{"id": "it\'s"}]}', encoding="utf-8")
    link = telescope.home / ".local/share/kstars/taskqueue"
    link.unlink()
    assert transport.read_task_files() == {}
    link.symlink_to(tasks)
    assert {name: json.loads(text) for name, text in transport.read_task_files().items()} == {
        "collections/observatory_shutdown.json": {"tasks": []},
        "templates/system/mount.json": {"templates": [{"id": "it's"}]},
    }
    downloaded = transport.interface.download_ekos_analyze_logs(str(tmp_path / "logs"))
    assert [Path(path).name for path in downloaded] == [log.name]
    assert Path(downloaded[0]).read_bytes() == log.read_bytes()


def test_a_dropped_link_is_offline_and_comes_back(
    transport: SshTransport, telescope: Telescope, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The break is an unreachable computer; the return needs no restart."""
    monkeypatch.setattr("wayfindinglib.drivers.stellarmate_interface._OFFLINE_REPROBE_SECONDS", 0.2)
    assert transport.run([_say("a")])[0].value == "a"
    left = telescope.stop()
    assert wait_until(lambda: not any(process.is_running() for process in left), 5.0)

    with pytest.raises(ExternalServiceError):
        transport.run([_say("b")])
    assert transport.interface._last_connection_status is False

    telescope.start()

    def answers() -> bool:
        """Ask once.

        Returns
        -------
        answered : `bool`
            Whether the telescope answered.
        """
        try:
            return transport.run([_say("c")])[0].value == "c"
        except ExternalServiceError:
            return False

    assert wait_until(answers, 10.0)


def test_a_silent_link_is_given_up_and_replaced(
    transport: SshTransport, telescope: Telescope, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A link that hangs does not hold later readings once it is given up."""
    monkeypatch.setattr("wayfindinglib.drivers.stellarmate_interface._COMMAND_TIMEOUT_SECONDS", 2)
    monkeypatch.setattr("wayfindinglib.drivers.stellarmate_interface._OFFLINE_REPROBE_SECONDS", 0.0)
    transport.run([_say("a")])
    listener = next(process for process in telescope.sessions() if process.ppid() == telescope.server.pid)
    frozen = [process for process in telescope.sessions() if process.pid != listener.pid]
    for process in frozen:
        process.send_signal(signal.SIGSTOP)

    with pytest.raises(ExternalServiceError):
        transport.run([_say("b")])

    assert transport.interface.check_connection() or wait_until(transport.interface.check_connection, 8.0)
    assert transport.run([_say("c")])[0].value == "c"
    for process in frozen:
        if process.is_running():
            process.send_signal(signal.SIGCONT)


def test_only_the_worlds_key_opens_a_session(telescope: Telescope, tmp_path: Path) -> None:
    """No other key, no shell, no other port, and only from this computer."""
    other = tmp_path / "other"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(other)], check=True)
    system_ssh = next(
        path
        for path in (Path(folder) / "ssh" for folder in os.environ["PATH"].split(os.pathsep)[1:])
        if path.exists()
    )
    known = telescope_ssh.ssh_folder(telescope.root) / "known_hosts"
    refused = subprocess.run(
        [
            str(system_ssh), "-F", "/dev/null", "-p", str(telescope.port), "-i", str(other),
            "-o", "IdentitiesOnly=yes", "-o", "IdentityAgent=none", "-o", "BatchMode=yes",
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            f"{getpass.getuser()}@127.0.0.1", "true",
        ],
        capture_output=True, text=True, check=False, timeout=20,
    )  # fmt: skip
    shell = subprocess.run(
        ["ssh", "localhost"],
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
        stdin=subprocess.DEVNULL,
    )
    elsewhere = subprocess.run(
        ["ssh", "192.0.2.1", "true"], capture_output=True, text=True, check=False, timeout=20
    )
    listeners = {
        connection.laddr.ip
        for process in telescope.sessions()
        for connection in process.net_connections()
        if connection.status == psutil.CONN_LISTEN
    }

    assert (refused.returncode, "Permission denied" in refused.stderr) == (255, True)
    assert (shell.returncode, "commands only" in shell.stderr) == (255, True)
    assert elsewhere.returncode == 255
    assert listeners == {"127.0.0.1"}
    assert known.parent.stat().st_mode & 0o077 == 0


def test_the_port_forward_reaches_phd2_and_no_other_port(telescope: Telescope) -> None:
    """The app's own forward carries a line both ways; others are refused."""
    server = socket.create_server(("127.0.0.1", telescope.forwarded_port))

    def greet() -> None:
        """Greet each client, as PHD2 does."""
        while True:
            try:
                client, _ = server.accept()
            except OSError:
                return
            with client:
                client.sendall(b"hello\n")

    threading.Thread(target=greet, daemon=True).start()
    interface = StellarMateInterface(telescope_ssh.host_name(), str(telescope.home))

    def first_bytes(remote_port: int) -> bytes:
        """Open a forward and read what comes through it.

        Returns
        -------
        data : `bytes`
            Empty when nothing did.
        """
        forward = SshPortForward(lambda local: interface.port_forward_command(local, remote_port))
        forward.start()
        try:
            assert wait_until(lambda: is_listening(forward.local_port))
            with socket.create_connection(("127.0.0.1", forward.local_port), timeout=5) as client:
                return client.recv(100)
        finally:
            forward.stop()

    assert first_bytes(telescope.forwarded_port) == b"hello\n"
    assert first_bytes(choose_free_port()) == b""
    server.close()


def test_the_server_and_its_sessions_end_together(telescope: Telescope, transport: SshTransport) -> None:
    """A command that still runs does not keep a process of the world alive."""
    transport.interface.run_remote_command("nohup sleep 300 >/dev/null 2>&1 & echo started")
    running = telescope.stop()

    assert len(running) >= 3
    assert not [process for process in running if process.is_running()]
    telescope.start()


def test_status_readings_share_one_connection(transport: SshTransport, bus: str) -> None:
    """Later readings need no login, so they cost little more than locally."""
    calls = [_say(str(number)) for number in range(4)]

    def median_ms(interface_method: object) -> float:
        """Time the same reading several times.

        Returns
        -------
        time_ms : `float`
            The middle value.
        """
        times = []
        for _ in range(9):
            started = time.perf_counter()
            interface_method()
            times.append(1000 * (time.perf_counter() - started))
        return statistics.median(times)

    shared = median_ms(lambda: transport.run(calls))
    options = transport.interface._shared_connection_options
    transport.interface._shared_connection_options = lambda: []
    alone = median_ms(lambda: transport.run(calls))
    transport.interface._shared_connection_options = options
    environment = {**os.environ, "DBUS_SESSION_BUS_ADDRESS": bus}
    here = SshTransport(
        SimpleNamespace(
            run_remote_command=lambda text: subprocess.run(
                ["sh", "-c", text], capture_output=True, text=True, check=True, env=environment
            ).stdout.strip()
        )
    )
    local = median_ms(lambda: here.run(calls))
    print(
        f"one batch of 4 calls: {local:.0f} ms with no SSH, {shared:.0f} ms over a shared connection, "
        f"{alone:.0f} ms with a login each"
    )

    assert shared < alone


def _slow_link(target_port: int, delay_s: float) -> tuple[int, socket.socket]:
    """Pass connections on with a delay each way, as over a poor Wi-Fi link.

    Returns
    -------
    port, server : `int`, `socket.socket`
        Where to connect, and the socket that a close ends.
    """
    server = socket.create_server(("127.0.0.1", 0))

    def pump(source: socket.socket, sink: socket.socket) -> None:
        """Carry one direction; each piece arrives `delay_s` later."""
        waiting: queue.Queue = queue.Queue()

        def deliver() -> None:
            """Send each piece when its time has come."""
            while (piece := waiting.get())[1]:
                time.sleep(max(0.0, piece[0] - time.monotonic()))
                try:
                    sink.sendall(piece[1])
                except OSError:
                    return
            sink.close()

        threading.Thread(target=deliver, daemon=True).start()
        while True:
            try:
                data = source.recv(65536)
            except OSError:
                data = b""
            waiting.put((time.monotonic() + delay_s, data))
            if not data:
                return

    def serve() -> None:
        """Take each connection and carry both directions."""
        while True:
            try:
                near, _ = server.accept()
            except OSError:
                return
            far = socket.create_connection(("127.0.0.1", target_port))
            for source, sink in ((near, far), (far, near)):
                threading.Thread(target=pump, args=(source, sink), daemon=True).start()

    threading.Thread(target=serve, daemon=True).start()
    return server.getsockname()[1], server


def test_a_slow_link_gives_the_same_answers(telescope: Telescope, transport: SshTransport) -> None:
    """With 50 ms each way, a shared connection saves most of the wait."""
    port, server = _slow_link(telescope.port, 0.05)
    telescope_ssh.write_client(telescope.root, port, telescope.bin / "ssh")
    calls = [_say(str(number)) for number in range(4)]
    times = []

    for _ in range(4):
        started = time.perf_counter()
        assert [reply.value for reply in transport.run(calls)] == ["0", "1", "2", "3"]
        times.append(time.perf_counter() - started)

    print(f"over the slow link: {1000 * times[0]:.0f} ms with the login, then {1000 * min(times[1:]):.0f} ms")
    assert min(times[1:]) < times[0]
    server.close()


def test_a_folder_name_the_settings_cannot_hold_is_refused(tmp_path: Path) -> None:
    """A quote in the path would change what the settings say."""
    with pytest.raises(SimulationUnavailableError):
        telescope_ssh.write_server(tmp_path / 'a"b', tmp_path, 1, 2, "unix:path=/x")


def test_the_host_name_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    """The name can be chosen, and an unknown one gives plain localhost."""
    assert telescope_ssh.host_name({telescope_ssh.HOST_VARIABLE: "localhost"}) == "localhost"
    assert telescope_ssh.host_name({telescope_ssh.HOST_VARIABLE: "stellarmate.local"}) != "stellarmate.local"

    def fail(*_arguments: object, **_options: object) -> None:
        """Know no name.

        Raises
        ------
        OSError
            Always.
        """
        raise OSError

    monkeypatch.setattr(socket, "getaddrinfo", fail)
    assert telescope_ssh.host_name({}) == "localhost"


def test_the_observatory_starts_and_ends_its_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The app's environment reaches the world's home, and a stop closes it."""
    monkeypatch.setattr(telescope_ssh.Path, "home", lambda: tmp_path / "user")
    world = SimulatedObservatory(
        tmp_path / "world", SimulationKind.SIMULATED_SKY, choose_free_port(), choose_free_port()
    )
    world.standin_home.mkdir(parents=True)

    world._start_ssh_server()

    asked = subprocess.run(
        ["ssh", telescope_ssh.host_name(), 'echo "$HOME"; pwd; ls -d .config/kstarsrc'],
        env={**os.environ, **world.environment()},
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    )
    assert asked.stdout.split("\n")[:3] == [str(world.standin_home)] * 2 + [".config/kstarsrc"]
    processes = psutil.Process(world._processes["ssh"].pid).children(recursive=True)
    world.stop()
    assert not [process for process in processes if process.is_running()]
