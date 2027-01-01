"""Purpose: List the connections of a process tree that leave this computer.

Description: While the app runs against the simulator, nothing it opens may
reach beyond this computer (see "Design rules" in simulator/README.md). Two
programs check this with the same code: the launcher (`simulator.launch`)
looks every few seconds and stops the session if it finds one, and the TPM
harness (``build/tpm/seal_guard.py``) checks once at the end of a run.

The check reads ``/proc`` for the process and everything it started, then
asks ``ss`` for the TCP and UDP sockets and keeps those whose peer address is
not a loopback address (`astrometricslib.drivers.is_loopback_host`).
One kind is let through when the caller names the backend's port: a
connection that comes in to it. The backend refuses all of those but a
phone's, and what a phone commands goes to the backend's own telescope, which
here is the simulated one. Windows has neither ``/proc`` nor ``ss``. There,
where only a backend with no telescope is watched, `psutil` gives the list. It
holds the TCP connections only: Windows does not tell the peer of a UDP socket.
A UDP socket with no peer (a listener) is not a connection and is skipped.

There is one exception. In the simulator that the app starts for the user,
the backend asks Open-Meteo for the cloud forecast, so the launcher takes
secure web connections to that host's addresses out of the list
(`without_forecast`). To know the addresses it looks the host name up.
It needs no root rights and opens no connection itself.

This guard sees a connection after it exists. It ends the session; it does
not stop the first packet. The offline settings and the settings checks are
what prevent traffic. If ``ss`` itself fails, `non_loopback_connections`
raises `OSError`, so the caller can count the failure and fail closed.
"""

import ipaddress
import re
import socket
import subprocess
import sys
from pathlib import Path

import psutil

from astrometricslib.drivers import is_loopback_host

__all__ = [
    "descendant_pids",
    "forecast_addresses",
    "non_loopback_connections",
    "parse_ss_connections",
    "without_forecast",
]

#: The host of the cloud forecast, and the only port it is asked on.
FORECAST_HOST = "api.open-meteo.com"
FORECAST_PORT = "443"


def _plain_address(text: str) -> str:
    """Write an address one way, so that two spellings of it compare equal.

    Parameters
    ----------
    text : `str`
        An IPv4 or IPv6 address, as ``ss`` or a name lookup gives it.

    Returns
    -------
    address : `str`
        Without brackets and zone, and an IPv4 address inside IPv6 as IPv4.
        Text that is no address comes back as it is.
    """
    name = text.strip("[]").split("%")[0]
    try:
        address = ipaddress.ip_address(name)
    except ValueError:
        return name
    return str(getattr(address, "ipv4_mapped", None) or address)


def forecast_addresses() -> set[str]:
    """Look up the addresses of the cloud forecast's host.

    Returns
    -------
    addresses : `set` [`str`]
        The addresses, empty when the name cannot be looked up.
    """
    try:
        found = socket.getaddrinfo(FORECAST_HOST, int(FORECAST_PORT), type=socket.SOCK_STREAM)
    except OSError:
        return set()
    return {_plain_address(str(entry[4][0])) for entry in found}


def without_forecast(offending: list[str], addresses: set[str]) -> list[str]:
    """Take the connections to the cloud forecast out of the list.

    Parameters
    ----------
    offending : `list` [`str`]
        Lines from `non_loopback_connections`.
    addresses : `set` [`str`]
        The addresses of the forecast's host.

    Returns
    -------
    offending : `list` [`str`]
        The lines that are not a TCP connection to one of those addresses on
        the secure web port.
    """
    kept = []
    for line in offending:
        parts = line.split()
        address, _, port = parts[5].rpartition(":")
        if not (parts[0] == "tcp" and port == FORECAST_PORT and _plain_address(address) in addresses):
            kept.append(line)
    return kept


def descendant_pids(root_pid: int) -> set[int]:
    """Return a process and all the processes it started.

    Parameters
    ----------
    root_pid : `int`
        The first process.

    Returns
    -------
    pids : `set` [`int`]
        `root_pid` and every descendant found in ``/proc``.
    """
    parent_of: dict[int, int] = {}
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text()
        except OSError:
            continue
        # The command name sits in parentheses and may contain spaces.
        after_name = stat.rsplit(")", 1)[1].split()
        parent_of[int(entry.name)] = int(after_name[1])
    found = {root_pid}
    changed = True
    while changed:
        changed = False
        for pid, parent in parent_of.items():
            if parent in found and pid not in found:
                found.add(pid)
                changed = True
    return found


def parse_ss_connections(output: str, pids: set[int], listen_port: int | None = None) -> list[str]:
    """Pick the connections of the given processes that leave this computer.

    Parameters
    ----------
    output : `str`
        The output of ``ss -H -tunp``. Each line starts with the socket type
        (``tcp`` or ``udp``), then the state, the two queue sizes, the local
        address and the peer address.
    pids : `set` [`int`]
        The processes to look at.
    listen_port : `int`, optional
        The port the backend listens on. TCP connections made to
        it are not reported. Default: every connection is.

    Returns
    -------
    offending : `list` [`str`]
        One text per connection whose peer address is not a loopback address.
    """
    offending = []
    for line in output.splitlines():
        parts = line.split()
        if len(parts) < 6:
            continue
        # With -t and -u, the first column is the type: tcp or udp.
        peer = parts[5]
        if peer in ("*", "*:*", "0.0.0.0:*", "[::]:*"):
            continue  # an unconnected UDP socket has no peer
        users = " ".join(parts[6:])
        owner_pids = {int(number) for number in re.findall(r"pid=(\d+)", users)}
        if not owner_pids & pids:
            continue
        if listen_port is not None and parts[0] == "tcp" and parts[4].rsplit(":", 1)[1] == str(listen_port):
            continue  # called in: the backend never calls out from its own listening port
        peer_address = peer.rsplit(":", 1)[0]
        if not is_loopback_host(peer_address):
            offending.append(line.strip())
    return offending


def _windows_connections(root_pid: int, listen_port: int | None) -> list[str]:
    """List the TCP connections that leave this computer, on Windows.

    Parameters
    ----------
    root_pid : `int`
        The backend's process id.
    listen_port : `int` or `None`
        The backend's port, see `parse_ss_connections`.

    Returns
    -------
    offending : `list` [`str`]
        Lines in the form of `parse_ss_connections`.

    Raises
    ------
    OSError
        If the connections cannot be read.
    """
    offending = []
    try:
        root = psutil.Process(root_pid)
        for process in (root, *root.children(recursive=True)):
            for connection in process.net_connections(kind="tcp"):
                if not connection.raddr or is_loopback_host(connection.raddr.ip):
                    continue
                if connection.laddr.port == listen_port:
                    continue
                local, peer = (f"{end.ip}:{end.port}" for end in (connection.laddr, connection.raddr))
                offending.append(f"tcp {connection.status} 0 0 {local} {peer} pid={process.pid}")
    except psutil.NoSuchProcess:
        return offending  # it ended while it was read
    except psutil.Error as error:
        raise OSError(f"The connections could not be read: {error}") from error
    return offending


def non_loopback_connections(root_pid: int, listen_port: int | None = None) -> list[str]:
    """List the TCP and UDP sockets of a process tree that leave this computer.

    Parameters
    ----------
    root_pid : `int`
        The backend's process id.
    listen_port : `int`, optional
        The backend's port, see `parse_ss_connections`.

    Returns
    -------
    offending : `list` [`str`]
        The ``ss`` lines of the offending connections, empty when all are
        local.

    Raises
    ------
    OSError
        If ``ss`` cannot run or exits with an error. An empty answer from a
        failed run is not the same as "no connections".
    """
    if sys.platform == "win32":
        return _windows_connections(root_pid, listen_port)
    result = subprocess.run(["ss", "-H", "-tunp"], capture_output=True, text=True, check=False, timeout=20)
    if result.returncode != 0:
        raise OSError(f"ss failed with exit code {result.returncode}: {result.stderr.strip()}")
    output = result.stdout
    return parse_ss_connections(output, descendant_pids(root_pid), listen_port)
