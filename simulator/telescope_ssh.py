"""Purpose: Let the app reach the simulated telescope computer by real SSH.

Description: The real telescope computer is reached with ``ssh`` and
``rsync``. So that the app runs the same code here, the world has an SSH
server of its own. It listens on 127.0.0.1 only, on a free port, and runs as
the user (it needs no root rights).

Everything it needs is in ``<root>/telescope_ssh``, a folder that only the
user can open: a new server key and a new login key for each start, the
server's settings, and the settings and known hosts of the client. The user's
own ``~/.ssh`` is neither read nor changed.

* Only the world's login key opens a session. Passwords are off.
* A session runs one command, with ``HOME`` set to the stand-in home folder
  and with the desktop bus (D-Bus) that KStars is on.
* Only the port of the world's PHD2 can be forwarded.

The app finds this server through the ``ssh`` that `write_client` puts in the
world's program folder. It is the system's ``ssh`` with the world's settings,
which reach the simulated telescope computer and no other.

`link_ekos_folders` shows the logs and settings of the KStars on this computer
in the stand-in home, at the places where the real telescope computer has
them.
"""

import os
import shlex
import shutil
import socket
import subprocess
from collections.abc import Mapping
from pathlib import Path

from simulator.clock_fault import CLOCK_BIN_VARIABLE
from simulator.errors import SimulationUnavailableError

__all__ = [
    "ACCEPTED_NAMES",
    "HOST_NAME",
    "HOST_VARIABLE",
    "find_ssh_server",
    "host_name",
    "link_ekos_folders",
    "missing_ssh_programs",
    "server_command",
    "ssh_folder",
    "write_client",
    "write_server",
]

#: The name of the simulated telescope computer. Names ending in
#: ``.localhost`` always mean this computer.
HOST_NAME = "telescope.localhost"
#: Names another host name for it, for a run in a sealed network where only
#: the plain ``localhost`` is known (the performance measurements).
HOST_VARIABLE = "ASTROMETRICS_SIMULATOR_HOST"
#: Every name the world's ssh settings accept.
ACCEPTED_NAMES = (HOST_NAME, "localhost", "127.0.0.1")
#: Folders with system programs that a user's PATH may not have.
SYSTEM_PROGRAM_FOLDERS = "/usr/sbin:/usr/local/sbin:/sbin"
#: Runs the command of a session.
LOGIN_SCRIPT = Path(__file__).resolve().parent / "telescope_login.sh"
#: The folder of the Flatpak KStars under the home folder.
FLATPAK_FOLDER = ".var/app/org.kde.kstars"


def _user_name() -> str:
    """Give the name of the user that runs this program.

    Returns
    -------
    name : `str`
        From the system's own list, not from a variable that may be wrong.
    """
    import pwd  # only on Linux; the file is also read on Windows, by its tests

    return pwd.getpwuid(os.getuid()).pw_name


def host_name(environ: Mapping[str, str] | None = None) -> str:
    """Give the name of the simulated telescope computer.

    Parameters
    ----------
    environ : `~collections.abc.Mapping`, optional
        The environment. Default: the process environment.

    Returns
    -------
    name : `str`
        ``ASTROMETRICS_SIMULATOR_HOST`` when it is set, else `HOST_NAME`
        when this computer can look it up, else ``localhost``.
    """
    asked = (os.environ if environ is None else environ).get(HOST_VARIABLE, "").strip()
    if asked in ACCEPTED_NAMES:
        return asked
    try:
        socket.getaddrinfo(HOST_NAME, None, family=socket.AF_INET)
    except OSError:
        return "localhost"
    return HOST_NAME


def find_ssh_server() -> str | None:
    """Find the SSH server program.

    Returns
    -------
    path : `str` or `None`
        The full path, which ``sshd`` needs to start itself again.
    """
    return shutil.which("sshd") or shutil.which("sshd", path=SYSTEM_PROGRAM_FOLDERS)


def missing_ssh_programs() -> list[str]:
    """List the SSH programs that are not installed.

    Returns
    -------
    missing : `list` [`str`]
        Program names, empty when all are there.
    """
    missing = [name for name in ("ssh", "ssh-keygen") if shutil.which(name) is None]
    return [*missing, *([] if find_ssh_server() else ["sshd"])]


def ssh_folder(root: Path) -> Path:
    """Give the folder with the keys and settings.

    Returns
    -------
    folder : `pathlib.Path`
        ``<root>/telescope_ssh``.
    """
    return root / "telescope_ssh"


def _quoted(text: object) -> str:
    """Put a value in double quotes for an SSH settings file.

    Returns
    -------
    quoted : `str`
        The quoted value.

    Raises
    ------
    SimulationUnavailableError
        If the value holds a character the settings files give a meaning.
    """
    value = str(text)
    if any(character in value for character in '"%\\\n'):
        raise SimulationUnavailableError(f"The simulator cannot use a folder with this name: {value}")
    return f'"{value}"'


def _new_key(path: Path) -> None:
    """Make a key pair with no passphrase, in place of an earlier one."""
    for old in (path, path.with_suffix(".pub")):
        old.unlink(missing_ok=True)
    command = ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "astrometrics-simulator", "-f", str(path)]
    subprocess.run(
        command,
        check=True,
        capture_output=True,
        timeout=20,
    )


def write_server(
    root: Path,
    home: Path,
    port: int,
    forwarded_port: int,
    bus_address: str,
    clock_bin: Path | None = None,
) -> Path:
    """Make new keys and write the server's settings.

    Parameters
    ----------
    root : `pathlib.Path`
        The simulator's root folder.
    home : `pathlib.Path`
        The home folder of the simulated telescope computer.
    port : `int`
        The port to listen on.
    forwarded_port : `int`
        The one port a client may reach through the server (PHD2's).
    bus_address : `str`
        The address of the desktop bus that KStars is on.
    clock_bin : `pathlib.Path`, optional
        The folder of the telescope computer's own programs, which come first
        on the PATH: ``journalctl`` (`simulator.computer_log`) and the
        ``date`` of a wrong clock (`simulator.clock_fault`).

    Returns
    -------
    settings : `pathlib.Path`
        The settings file for ``sshd -f``.
    """
    folder = ssh_folder(root)
    folder.mkdir(parents=True, exist_ok=True)
    folder.chmod(0o700)
    _new_key(folder / "server_key")
    _new_key(folder / "login_key")
    shutil.copyfile(folder / "login_key.pub", folder / "authorized_keys")
    user = _user_name()
    variables = [f"HOME={home}", f"DBUS_SESSION_BUS_ADDRESS={bus_address}"]
    if clock_bin is not None:
        variables.append(f"{CLOCK_BIN_VARIABLE}={clock_bin}")
    settings = folder / "sshd_config"
    settings.write_text(
        "\n".join([
            "# Written by simulator/telescope_ssh.py at every start.",
            "ListenAddress 127.0.0.1",
            f"Port {port}",
            f"HostKey {_quoted(folder / 'server_key')}",
            f"AuthorizedKeysFile {_quoted(folder / 'authorized_keys')}",
            f"AllowUsers {user}@127.0.0.1",
            "AuthenticationMethods publickey",
            "PasswordAuthentication no",
            "KbdInteractiveAuthentication no",
            "UsePAM no",
            # The check also refuses a folder above ours that the user's group
            # may write. Ours is open to the user alone.
            "StrictModes no",
            "PidFile none",
            "LogLevel ERROR",
            f"ForceCommand {shlex.quote(str(LOGIN_SCRIPT))}",
            "SetEnv " + " ".join(_quoted(variable) for variable in variables),
            "PermitUserEnvironment no",
            "PermitUserRC no",
            "PermitTTY no",
            "X11Forwarding no",
            "AllowAgentForwarding no",
            "AllowStreamLocalForwarding no",
            "AllowTcpForwarding local",
            f"PermitOpen localhost:{forwarded_port} 127.0.0.1:{forwarded_port}",
            "GatewayPorts no",
            "",
        ]),
        encoding="utf-8",
    )
    return settings


def server_command(root: Path) -> list[str]:
    """Give the command that runs the server in the foreground.

    Returns
    -------
    command : `list` [`str`]
        ``sshd`` with the world's settings.

    Raises
    ------
    SimulationUnavailableError
        If ``sshd`` is not installed.
    """
    program = find_ssh_server()
    if program is None:
        raise SimulationUnavailableError("The simulator needs these programs: sshd.")
    return [program, "-D", "-e", "-f", str(ssh_folder(root) / "sshd_config")]


def write_client(root: Path, port: int, link: Path) -> Path:
    """Write the client's settings and the ``ssh`` program that uses them.

    Call it after `write_server`, whose keys it names.

    Parameters
    ----------
    root : `pathlib.Path`
        The simulator's root folder.
    port : `int`
        The server's port.
    link : `pathlib.Path`
        The program file to write. Its folder comes first on the app's PATH.

    Returns
    -------
    settings : `pathlib.Path`
        The client's settings file.

    Raises
    ------
    SimulationUnavailableError
        If ``ssh`` is not installed.
    """
    # Not the program of a world: that one is written here.
    folders = os.environ.get("PATH", os.defpath).split(os.pathsep)
    program = shutil.which("ssh", path=os.pathsep.join(item for item in folders if Path(item) != link.parent))
    if program is None:
        raise SimulationUnavailableError("The simulator needs these programs: ssh.")
    folder = ssh_folder(root)
    server_key = (folder / "server_key.pub").read_text(encoding="utf-8").split()
    (folder / "known_hosts").write_text(f"{HOST_NAME} {server_key[0]} {server_key[1]}\n", encoding="utf-8")
    settings = folder / "ssh_config"
    settings.write_text(
        "\n".join([
            "# Written by simulator/telescope_ssh.py at every start.",
            f"Host {' '.join(ACCEPTED_NAMES)}",
            "    HostName 127.0.0.1",
            f"    HostKeyAlias {HOST_NAME}",
            f"    Port {port}",
            f"    User {_user_name()}",
            f"    IdentityFile {_quoted(folder / 'login_key')}",
            f"Host * {' '.join('!' + name for name in ACCEPTED_NAMES)}",
            # Any other computer is refused before a connection is opened.
            "    ProxyCommand false",
            "Host *",
            "    IdentitiesOnly yes",
            "    IdentityAgent none",
            f"    UserKnownHostsFile {_quoted(folder / 'known_hosts')}",
            "    GlobalKnownHostsFile /dev/null",
            "    StrictHostKeyChecking yes",
            "",
        ]),
        encoding="utf-8",
    )
    link.parent.mkdir(parents=True, exist_ok=True)
    link.unlink(missing_ok=True)
    link.write_text(
        "#!/bin/sh\n"
        "# Written by simulator/telescope_ssh.py: the system's ssh, for the simulated telescope only.\n"
        f'exec {shlex.quote(program)} -F {shlex.quote(str(settings))} "$@"\n',
        encoding="utf-8",
    )
    link.chmod(0o755)
    return settings


def link_ekos_folders(home: Path, user_home: Path | None = None) -> None:
    """Show this computer's KStars logs and settings in the stand-in home.

    KStars runs as the user and keeps its files in the user's home folder. The
    app looks for them in the home folder of the telescope computer. Links
    bring the two together. The Flatpak KStars is preferred over an installed
    one. A link stays when its folder does not exist yet, because KStars makes
    it later.

    Parameters
    ----------
    home : `pathlib.Path`
        The home folder of the simulated telescope computer.
    user_home : `pathlib.Path`, optional
        The user's home folder. Default: the home of the process.
    """
    user_home = user_home or Path.home()
    flatpak = user_home / FLATPAK_FOLDER
    if flatpak.is_dir():
        data, settings = flatpak / "data" / "kstars", flatpak / "config" / "kstarsrc"
        program = user_home / ".local/share/flatpak/app/org.kde.kstars/current/active/files"
    else:
        data, settings = user_home / ".local/share/kstars", user_home / ".config/kstarsrc"
        program = Path("/usr")
    for place, target in (
        (home / ".local/share/kstars/analyze", data / "analyze"),
        (home / ".local/share/kstars/logs", data / "logs"),
        (home / ".local/share/kstars/taskqueue", program / "share/kstars/taskqueue"),
        (home / ".config/kstarsrc", settings),
    ):
        place.parent.mkdir(parents=True, exist_ok=True)
        if place.is_symlink():
            place.unlink()
        elif place.exists():
            continue  # a real folder of an earlier world keeps its files
        place.symlink_to(target)
