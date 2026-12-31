"""StellarMate remote telescope driver for Wayfinding.

Handles connection probes, target listing, recursive FITS file
discovery, and rsync-based downloads from StellarMate or SSH-enabled
telescopes.

Relocated here from astrometricslib per the cross-library litmus test
(`Wayfinding_Library_Architecture.md` Section 2.1, rule 4): pulling files
off a telescope host requires a telescope to be present, so it belongs
in the observatory-control library rather than the science library.

The first implementation of `RemoteTransferDriver`
(`wayfindinglib/drivers/interfaces/remote_transfer_driver.py`) -- a
separate, pluggable abstraction from the hardware-control protocol
drivers, since retrieving files from a telescope host is not part of
INDI or ASCOM.
"""

import ipaddress
import logging
import os
import re
import shlex
import stat
import subprocess
import tempfile
import threading
import time
from typing import Any

from astrometricslib.drivers import (
    require_local_host,
    require_mounted_storage,
    scratch_directory,
    stop_process_group,
)
from astrometricslib.exceptions import ConfigurationError, ExternalServiceError, OfflineModeError
from wayfindinglib.drivers.host_resolver import KnownHostAddress, is_address_literal
from wayfindinglib.drivers.interfaces.remote_transfer_driver import RemoteTransferDriver

logger = logging.getLogger(__name__)

_UNREACHABLE_MARKERS = (
    "could not resolve hostname",
    "timed out",
    "connection refused",
    "no route to host",
    "name or service not known",
    "temporary failure in name resolution",
    "network is unreachable",
    "host is down",
    "connection timed out",
    "connection closed by",
    "connection reset by",
    "kex_exchange_identification",
    "broken pipe",
    "read from master failed",
    "not responding",
)
"""Parts of ssh error text that mean the telescope computer is unusable now.

These are an expected state (the computer is off, the network is down, or ssh
cannot run on this computer), so they set the offline status and are logged
once at info level. ``kex_exchange_identification`` is what ssh prints when a
connection opens and is dropped at once, for example in a sealed network.
The last three are what ssh prints when a link in use breaks.
``permission denied (publickey)`` and ``bad owner or permissions`` are
deliberately not listed: both are configuration errors (the login was refused,
or ssh rejects the user's own config files), so they stay errors the user must
see and fix.
"""

_RSYNC_BASE_OPTIONS = ("-avz", "--no-p", "--no-g", "--no-o", "-s")
"""Options every rsync transfer from the telescope computer uses."""

_RSYNC_STALL_TIMEOUT_SECONDS = 60
"""Give up a transfer that moves no data for this long (rsync ``--timeout``).

Design estimate. This is the main guard: a healthy transfer keeps moving data,
so it is never cut off by it, however long it runs. rsync also sends its own
keep-alive messages while it lists files, so a long file list does not trip
it. 60 s is far longer than the pauses of a working Wi-Fi link and short
enough that a dead link frees the thread within a minute.
"""

_RSYNC_OVERALL_LIMIT_SECONDS = 12 * 3600
"""End a transfer that runs this long even though data still moves.

Design estimate, and only a safety net for a transfer that moves data but
never finishes. It is set far above a healthy transfer: a full night from the
telescope computer is tens of gigabytes, and 100 GB at a slow 5 MB/s over
Wi-Fi takes about 5.6 hours, so 12 hours leaves more than twice that margin.
"""

_SSH_CONNECT_TIMEOUT_OPTION = "ConnectTimeout=2"
"""SSH option that every ssh command to the telescope computer carries.

Design estimate. Without it, a host that does not answer holds each command
for the operating system's connect timeout, which is far longer than a screen
should wait.
"""

_HOST_ALIAS_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
"""Shape of a host name or ssh alias that is safe to put on a command line.

It starts with a letter or digit, so ssh and rsync cannot read it as an
option (a leading ``-``), and it has no spaces, quotes or other shell or ssh
syntax characters. An IP address is checked separately.
"""

_RSYNC_SSH_OPTIONS = ("BatchMode=yes", "ConnectTimeout=10")
"""SSH options for the ssh that rsync starts.

Design estimate. ``BatchMode`` stops ssh from waiting for a password nobody
can type in a background download. 10 s to connect is longer than the 2 s used
for quick probes because a download is worth waiting a little for, and rsync's
own ``--timeout`` still guards a transfer that stalls.
"""

_PORT_FORWARD_OPTIONS = (
    "LogLevel=ERROR",
    "ExitOnForwardFailure=yes",
    "BatchMode=yes",
    "ServerAliveInterval=15",
    "ServerAliveCountMax=3",
)
"""SSH options for the long-lived port forward.

Design estimate. ``LogLevel=ERROR`` keeps ssh quiet except for errors, so
a refused channel (PHD2 stopped) writes less text to the error pipe.
``ExitOnForwardFailure`` makes ssh exit when the forward
cannot be set up, so the supervisor sees the failure. ``BatchMode`` stops ssh
from asking for a password, which nobody could answer. The two keep-alive
options end a link that went silent after 15 s x 3 = 45 s, so a dead Wi-Fi
connection is replaced instead of left half-open.
"""

_COMMAND_TIMEOUT_SECONDS = 30
"""Hard limit on one ssh command (a probe or a listing), in seconds.

Design estimate. The connect step already gives up after 2 s, so this only
guards a command that connected and then hangs, such as a listing on a stalled
disk. A recursive ``find`` over a night of frames on the telescope computer
should finish in a few seconds, so 30 s leaves a wide margin without letting
one call hold a thread (or an MCP reply) for minutes. Downloads do not use it;
`_run_rsync` has its own limits.
"""

_SHARED_CONNECTION_OPTIONS = (
    "ControlMaster=auto",
    "ControlPersist=60",
    "ServerAliveInterval=5",
    "ServerAliveCountMax=2",
)
"""SSH options that let short commands share one connection.

The app reads the night every few seconds, and a login costs far more than the
command itself. Measured 2026-12-25 against an SSH server on this computer:
about 130 ms with a login and 20 ms without. Over Wi-Fi the login takes several
round trips more.

The first command opens the connection and the next ones use it. It closes
after 60 s without a command. A link that goes silent is given up after 5 s x 2
= 10 s, so that the telescope soon shows as offline and the next command logs
in anew. Transfers and the port forward keep connections of their own, so a
large picture does not hold up a status reading.
"""

_LONGEST_SOCKET_FOLDER = 48
"""Most characters in the folder of a shared connection's socket file. Linux
allows 107 for the whole path, and ssh's own file name takes up to 58."""

_SSH_PORT = 22
"""Port passed to the name lookup for the saved-address check."""

_OFFLINE_REPROBE_SECONDS = 10.0
"""While the host is offline, recheck in the background this often."""

_RECENT_OFFLINE_ANSWER_SECONDS = 5.0
"""How long `check_connection` trusts an offline answer that just came in.

Measured 2026-12-11 with the host switched off: one failed ssh run takes
5.1 s (the ``.local`` name lookup) plus up to 1 s for our own lookup, so about
6 s. The ``ingestion:scan`` call lists folders (one failed run) and then asks
`check_connection` (a second one) right after, which made the call take
about 12 s. The second question follows the first within milliseconds, so
5 s is long enough to cover it. It is short enough that a person who presses
"check" again a few seconds later still gets a fresh probe.
"""

_OFFLINE_LOOKUP_SECONDS = 0.5
"""How long the name lookup waits for the host name while the host is offline.

Measured 2026-12-11 with the host switched off: the lookup never answers
(ssh itself needs 5.1 s to give up on the name), so every second the
app waits here is lost. While the host is known to be offline, a name that
resolves does so in a few tens of milliseconds on a home network, so 0.5 s is
about ten times that and still half of the normal 1 s wait. A host that is
back but slow to answer is found one background check (10 s) later.
"""

_SSH_CONFIG_TIMEOUT_SECONDS = 2
"""Limit for ``ssh -G``, which reads only the ssh configuration."""


_HEALTH_JOURNAL_SCRIPT = r"""
journalctl -k -b 0 -n 1 -q -o cat 2>/dev/null | grep -q . || exit 0
echo JOURNAL
journalctl --list-boots --no-pager -q 2>/dev/null \
  | awk '{{ for (i = 1; i <= NF; i++) if (length($i) == 32 && $i !~ /[^0-9a-f]/) print $i }}' \
  | tail -n {starts} \
  | while read -r id; do
      journalctl -b "$id" -n 1 -q -o json --output-fields=_BOOT_ID </dev/null 2>/dev/null
      journalctl -b "$id" -k -q -o json --output-fields=_BOOT_ID,MESSAGE </dev/null 2>/dev/null \
        | grep -E 'USB disconnect|: Product: |[Uu]nder-?voltage detected'
    done
exit 0
"""
"""The script that reads the health lines of the telescope computer's log.

A login that may not read the system's log gets no kernel lines, and then
nothing is sent. ``--output-fields`` keeps every other field, and so any
message that was not asked for, off the line.
"""


class StellarMateInterface(RemoteTransferDriver):
    """Interface driver for the remote StellarMate telescope controller.

    Communicates over SSH and Rsync. Configured with a host alias and
    the telescope's remote pictures path.
    """

    def __init__(
        self,
        host_alias: str = "stellarmate",
        remote_pictures_path: str = "/home/stellarmate/Pictures",
        frames_path: str | None = None,
    ) -> None:
        """Initialize the StellarMate interface.

        Parameters
        ----------
        host_alias : `str`, optional
            SSH hostname or config host alias (e.g. ``"stellarmate"``).
        remote_pictures_path : `str`, optional
            Base directory on the remote telescope host.
        frames_path : `str`, optional
            Local frames directory base destination path.
        """
        self.host_alias = host_alias
        self._known_address = KnownHostAddress(host_alias)
        self._config_address = KnownHostAddress(host_alias)
        self._config_host_name: tuple[str, str | None] | None = None
        self.remote_pictures_path = remote_pictures_path
        self.frames_path = frames_path
        self._last_connection_status = None  # None=Unknown, True=Online, False=Offline
        self._last_probe_time = 0.0
        self._last_offline_answer_time = 0.0
        self._first_probe_lock = threading.Lock()
        self._background_probe_running = False

    def _checked_host_alias(self) -> str:
        """Return the host alias after checking that it is safe to use.

        The alias goes into ssh and rsync command lines. A value such as
        ``-oProxyCommand=...`` would be read by them as an option, so only
        a plain host name, ssh alias or IP address is accepted.

        Returns
        -------
        host_alias : `str`
            The alias, unchanged.

        Raises
        ------
        ConfigurationError
            If the alias is empty or is not a plain host name or IP address.
        """
        alias = self.host_alias
        if alias and _HOST_ALIAS_PATTERN.fullmatch(alias):
            return alias
        try:
            ipaddress.ip_address(alias)
        except ValueError:
            raise ConfigurationError(
                f"The observatory host {alias!r} is not a valid host name or IP address. "
                "Use letters, digits, dots, hyphens and underscores, starting with a letter or digit."
            ) from None
        return alias

    def _require_host_reachable_from_here(self) -> None:
        """Refuse another computer when the launch sends nothing off this one.

        Raises
        ------
        ExternalServiceError
            If the launch is offline and the host is not this computer. It is
            the same error as an unreachable telescope computer, so callers
            show it as a status.
        """
        try:
            require_local_host(self.host_alias, "The telescope computer")
        except OfflineModeError as offline_error:
            raise ExternalServiceError(f"SSH/Command Failed: {offline_error}") from offline_error

    @property
    def driver_name(self) -> str:
        """Registry key for this driver."""
        return "stellarmate"

    def _ssh_address_options(self) -> list[str]:
        """Build the ssh options that reach the host by its saved address.

        While the host name resolves, the list is empty and ssh uses the name
        as before. While only the name lookup fails and an earlier address is
        known, the options point ssh at that address. ``HostName`` replaces
        only where ssh connects, so the user name and keys from the ssh
        configuration still match the alias. ``HostKeyAlias`` makes ssh check
        the host key under the alias, so ``known_hosts`` still matches and the
        key check is not weakened.

        Returns
        -------
        options : `list` [`str`]
            Tokens to put right after ``ssh``, possibly empty.
        """
        if not self.host_alias:
            return []
        self._known_address.set_hostname(self.host_alias)
        address = self._known_address.fallback_address(_SSH_PORT)
        if address is None:
            return []
        return ["-o", f"HostName={address}", "-o", f"HostKeyAlias={self.host_alias}"]

    def _shared_connection_options(self) -> list[str]:
        """Build the ssh options that make commands share one connection.

        Returns
        -------
        options : `list` [`str`]
            Tokens to put right after ``ssh``. Empty where it cannot work:
            on Windows, whose ssh has no shared connections, and without a
            folder that only this user can open.
        """
        if os.name != "posix":
            return []
        runtime = os.environ.get("XDG_RUNTIME_DIR")
        folder = (
            os.path.join(runtime, "astrometrics-ssh")
            if runtime
            else os.path.join(tempfile.gettempdir(), f"astrometrics-ssh-{os.getuid()}")
        )
        if len(folder.encode()) > _LONGEST_SOCKET_FOLDER:
            return []
        try:
            os.makedirs(folder, mode=0o700, exist_ok=True)
            details = os.lstat(folder)
        except OSError:
            return []
        if (
            not stat.S_ISDIR(details.st_mode)
            or details.st_uid != os.getuid()
            or stat.S_IMODE(details.st_mode) & 0o077
        ):
            return []
        options = (*_SHARED_CONNECTION_OPTIONS, f"ControlPath={folder}/%C")
        return [token for option in options for token in ("-o", option)]

    def _close_shared_connection(self, options: list[str]) -> None:
        """Close the shared connection, which hangs, so that the next is new.

        Parameters
        ----------
        options : `list` [`str`]
            The options that the hanging command ran with.
        """
        close_command = ["ssh", *options, "-O", "exit", "--", self.host_alias]
        try:
            subprocess.run(
                close_command,
                capture_output=True,
                check=False,
                stdin=subprocess.DEVNULL,
                timeout=_SSH_CONFIG_TIMEOUT_SECONDS,
            )
        except subprocess.SubprocessError, OSError:
            logger.debug("The shared connection to '%s' could not be closed", self.host_alias)

    def _ssh_config_host_name(self) -> str | None:
        """Return the host name ssh will look up for the alias, if plain.

        The ssh configuration can map the alias to another name
        (``HostName``), so the name to look up is the one ``ssh -G`` reports.
        The answer is kept for the alias. It is `None` when ssh would not look
        the name up on this computer (a ``ProxyJump`` or ``ProxyCommand``), or
        when ``ssh -G`` cannot tell.

        Returns
        -------
        host_name : `str` or `None`
            The name ssh connects to.
        """
        alias = self.host_alias
        if self._config_host_name is not None and self._config_host_name[0] == alias:
            return self._config_host_name[1]
        host_name = None
        config_command = ["ssh", "-G", "--", alias]
        try:
            result = subprocess.run(
                config_command,
                capture_output=True,
                text=True,
                check=True,
                stdin=subprocess.DEVNULL,
                timeout=_SSH_CONFIG_TIMEOUT_SECONDS,
            )
            settings = {}
            for line in str(result.stdout).splitlines():
                key, _, value = line.partition(" ")
                settings.setdefault(key.lower(), value.strip())
            if settings.get("proxyjump", "none") == "none" and settings.get("proxycommand", "none") == "none":
                host_name = settings.get("hostname") or None
        except subprocess.SubprocessError, OSError:
            host_name = None
        self._config_host_name = (alias, host_name)
        return host_name

    def _name_cannot_be_found(self) -> bool:
        """Tell whether the host name has no address and none is remembered.

        When this is `True`, ssh would only spend about 5 s failing the same
        lookup, so the caller records the host as offline without starting
        it. It is `False` whenever there is any doubt (an IP address, a
        proxy, a name that resolves, or a remembered address), so ssh runs as
        before.

        Returns
        -------
        cannot_be_found : `bool`
            `True` if the name does not resolve and no address is saved.
        """
        if not self.host_alias:
            return False
        host_name = self._ssh_config_host_name()
        if host_name is None or is_address_literal(host_name):
            return False
        resolver = self._known_address if host_name == self.host_alias else self._config_address
        resolver.set_hostname(host_name)
        timeout = _OFFLINE_LOOKUP_SECONDS if self._last_connection_status is False else 1.0
        return resolver.resolve(_SSH_PORT, timeout) is None

    def _update_connection_status(self, is_online: bool, reason: str = "") -> None:
        """Update the internal connection status and log state changes.

        Each change is logged once, at info level.

        Parameters
        ----------
        is_online : `bool`
            Whether the remote host is currently reachable.
        reason : `str`, optional
            Why the host is offline, such as ssh's error text. Only used
            for the offline message.
        """
        if not is_online:
            self._last_offline_answer_time = time.time()
        if self._last_connection_status != is_online:
            if is_online:
                logger.info("Remote Host '%s' is now ONLINE.", self.host_alias)
            else:
                logger.info(
                    "Remote Host '%s' is now OFFLINE: %s", self.host_alias, reason or "no reason given"
                )
            self._last_connection_status = is_online

    def _run_command(self, cmd_list: list[str]) -> str:
        """Run a shell command as a subprocess.

        Injects a ConnectTimeout for SSH commands. While the host is known
        to be offline, a call fails at once instead of waiting: looking up
        a ``.local`` name that does not answer takes about 5 seconds, and
        every screen that asks about the telescope used to wait that long.
        A background check finds out when the host comes back. The very
        first call, when nothing is known yet, does the check itself; other
        calls made at the same moment wait for it and share the answer.

        Parameters
        ----------
        cmd_list : `list` [`str`]
            List of shell command tokens.

        Returns
        -------
        stdout : `str`
            Stripped standard output produced by the command.

        Raises
        ------
        ExternalServiceError
            Raised if the host is known offline, or if the command itself
            fails.
        """
        if self._last_connection_status is None:
            with self._first_probe_lock:
                if self._last_connection_status is None:
                    return self._execute_command(cmd_list)

        if self._last_connection_status is False:
            if (time.time() - self._last_probe_time) >= _OFFLINE_REPROBE_SECONDS:
                self._start_background_probe()
            raise ExternalServiceError(
                "SSH/Command Failed: Remote host is known offline (cooldown active).",
                report="status",
                log_level="INFO",
            )

        return self._execute_command(cmd_list)

    def run_remote_command(self, script: str) -> str:
        """Run a shell script on the telescope computer.

        Parameters
        ----------
        script : `str`
            The script. Its caller quotes every value in it.

        Returns
        -------
        stdout : `str`
            What it printed.

        Notes
        -----
        Raises `ExternalServiceError` when the computer cannot be reached or
        the script ends with an error.
        """
        return self._run_command(["ssh", "--", self.host_alias, script])

    def port_forward_command(self, local_port: int, remote_port: int) -> list[str]:
        """Build the ssh command that forwards a local port to the host.

        The forward listens only on the loopback address and reaches
        ``localhost:<remote_port>`` as seen from the telescope computer.
        This only builds the command; `SshPortForward` runs it.

        Parameters
        ----------
        local_port : `int`
            Port to listen on, on this computer.
        remote_port : `int`
            Port to reach on the telescope computer.

        Returns
        -------
        command : `list` [`str`]
            The ssh command tokens.

        Notes
        -----
        A host alias that is not a valid host name or IP address raises
        `ConfigurationError`.
        """
        host_alias = self._checked_host_alias()
        require_local_host(host_alias, "The telescope computer")
        options = [_SSH_CONNECT_TIMEOUT_OPTION, *_PORT_FORWARD_OPTIONS]
        option_tokens = [token for option in options for token in ("-o", option)]
        return [
            "ssh",
            "-N",
            *option_tokens,
            *self._ssh_address_options(),
            "-L",
            f"127.0.0.1:{local_port}:localhost:{remote_port}",
            "--",
            host_alias,
        ]

    def _start_background_probe(self) -> None:
        """Check in a background thread whether the offline host is back.

        Only one check runs at a time. The result updates the connection
        status, so later calls go through (or keep failing fast).
        """
        if self._background_probe_running:
            return
        self._background_probe_running = True
        self._last_probe_time = time.time()

        def probe() -> None:
            """Run one connection check and record the answer."""
            try:
                self._execute_command(["ssh", "--", self.host_alias, "echo", "connected"])
            except ExternalServiceError:
                pass  # _execute_command already recorded the host as offline
            except ConfigurationError as error:
                logger.warning("Cannot check the connection: %s", error)
            finally:
                self._background_probe_running = False

        threading.Thread(target=probe, daemon=True, name="StellarMateProbe").start()

    def _execute_command(self, cmd_list: list[str]) -> str:
        """Run the command now and record whether the host answered.

        Parameters
        ----------
        cmd_list : `list` [`str`]
            List of shell command tokens.

        Returns
        -------
        stdout : `str`
            Stripped standard output produced by the command.

        Raises
        ------
        ExternalServiceError
            Raised if the command fails.

        Notes
        -----
        A host alias that is not a valid host name or IP address raises
        `ConfigurationError` before any command runs.
        """
        shared_options: list[str] = []
        if cmd_list and cmd_list[0] == "ssh":
            self._checked_host_alias()
            self._require_host_reachable_from_here()
            if self._name_cannot_be_found():
                reason = f"the host name '{self.host_alias}' cannot be found"
                self._update_connection_status(False, reason)
                raise ExternalServiceError(f"SSH/Command Failed: {reason}", report="status", log_level="INFO")
            cmd_list = cmd_list.copy()
            cmd_list.insert(1, "-o")
            cmd_list.insert(2, _SSH_CONNECT_TIMEOUT_OPTION)
            address_options = self._ssh_address_options()
            connection_options = self._shared_connection_options()
            if connection_options:
                shared_options = [*address_options, *connection_options]
            cmd_list[3:3] = [*address_options, *connection_options]

        self._last_probe_time = time.time()

        try:
            result = subprocess.run(
                cmd_list,
                capture_output=True,
                text=True,
                check=True,
                stdin=subprocess.DEVNULL,
                timeout=_COMMAND_TIMEOUT_SECONDS,
            )
            self._update_connection_status(True)
            return result.stdout.strip()

        except subprocess.TimeoutExpired as e:
            reason = f"no answer within {_COMMAND_TIMEOUT_SECONDS} s"
            self._update_connection_status(False, reason)
            if shared_options:
                self._close_shared_connection(shared_options)
            raise ExternalServiceError(f"SSH/Command Failed: {reason}") from e

        except FileNotFoundError as e:
            self._update_connection_status(False, f"the ssh program was not found ({e})")
            raise ExternalServiceError(f"SSH/Command Failed: {e}") from e

        except subprocess.CalledProcessError as e:
            err_msg = e.stderr.lower() if e.stderr else ""
            # A shared connection that is cut ends a command with ssh's own
            # code 255 and not a word. A refused login says what is wrong.
            is_conn_error = (cmd_list[0] == "ssh" and e.returncode == 255 and not err_msg.strip()) or any(
                marker in err_msg for marker in _UNREACHABLE_MARKERS
            )

            if is_conn_error:
                self._update_connection_status(False, (e.stderr or "").strip())
            else:
                logger.exception("Command failed: %s\nStderr: %s", cmd_list, e.stderr)
                self._update_connection_status(True)

            raise ExternalServiceError(f"SSH/Command Failed: {e.stderr}") from e

    def check_connection(self) -> bool:
        """Probe the host connection to check if the telescope is online.

        This is the explicit "is it reachable right now?" question, so it
        runs a real probe, even when the host is known to be offline, and
        records the answer as the new status. The one exception: an
        offline answer that came in less than
        `_RECENT_OFFLINE_ANSWER_SECONDS` ago is reused, so a listing that
        just failed and this check do not each wait for a name lookup.

        Returns
        -------
        is_online : `bool`
            `True` if the SSH probe succeeded; `False` otherwise.
        """
        if (
            self._last_connection_status is False
            and (time.time() - self._last_offline_answer_time) < _RECENT_OFFLINE_ANSWER_SECONDS
        ):
            return False
        try:
            self._execute_command(["ssh", "--", self.host_alias, "echo", "connected"])
            return True
        except ConfigurationError as error:
            logger.warning("Cannot check the connection: %s", error)
            return False
        except ExternalServiceError, OSError:
            return False

    def list_remote_targets(self) -> list[str]:
        """List target folder directories under the remote Pictures path.

        Returns
        -------
        target_folder_names : `list` [`str`]
            Names of target directories found, or an empty list if
            the listing command fails.
        """
        try:
            cmd = f"ls -F {shlex.quote(self.remote_pictures_path)} | grep '/$'"
            output = self._run_command(["ssh", "--", self.host_alias, cmd])
            dirs = [d.rstrip("/") for d in output.split("\n") if d.strip()]
            return dirs
        except ExternalServiceError, OSError:
            if self._last_connection_status is not False:
                logger.exception("Failed to list remote targets")
            return []

    def resolve_remote_folder_name(self, folder_name: str) -> str:
        """Return the actual remote directory name for a target name.

        Public entry point for callers that must know where a download
        will actually land: `download_target_folder` resolves
        space/underscore naming mismatches internally, so a caller that
        derives its own post-download path from the *unresolved* name
        would look in the wrong directory.

        Returns
        -------
        resolved_folder_name : `str`
            The matching remote directory name, or `folder_name`
            unchanged if no space/underscore variant matches.
        """
        return self._resolve_remote_folder_name(folder_name)

    def _resolve_remote_folder_name(self, folder_name: str) -> str:
        """Resolve the actual remote folder name for a target.

        Handles space/underscore naming mismatches between the local
        target id and the remote directory name.

        Returns
        -------
        resolved_folder_name : `str`
            The matching remote directory name, or `folder_name`
            unchanged if no space/underscore variant matches.
        """
        remote_dirs = self.list_remote_targets()
        if folder_name not in remote_dirs:
            alt_name = folder_name.replace(" ", "_")
            if alt_name in remote_dirs:
                return alt_name
            alt_name2 = folder_name.replace("_", " ")
            if alt_name2 in remote_dirs:
                return alt_name2
        return folder_name

    def remote_folder_names(self, folder_name: str) -> list[str]:
        """List every remote folder that holds frames of a target.

        KStars makes its folder from the target's name with the spaces and
        some signs turned into underscores, so a target may have that folder
        besides one under its own name.

        Parameters
        ----------
        folder_name : `str`
            The target id or folder name.

        Returns
        -------
        names : `list` [`str`]
            The folders that exist, or `folder_name` alone when none does.
        """
        remote = self.list_remote_targets()
        kstars = re.sub(r'[\s/\\()\[\]:*~"]', "_", folder_name.replace("/", "-"))
        kstars = re.sub(r"_{2,}", "_", kstars).rstrip("_")
        spellings = [folder_name, folder_name.replace(" ", "_"), folder_name.replace("_", " "), kstars]
        found = [name for name in dict.fromkeys(spellings) if name in remote]
        return found or [folder_name]

    def list_remote_files(self, folder_name: str) -> list[str]:
        """List all FITS file relative paths under a remote target directory.

        Parameters
        ----------
        folder_name : `str`
            Name of the remote directory corresponding to the target.

        Returns
        -------
        relative_file_paths : `list` [`str`]
            FITS file paths relative to the target directory, or an
            empty list if the listing command fails.
        """
        try:
            folder_name = self._resolve_remote_folder_name(folder_name)
            remote_path = f"{self.remote_pictures_path}/{folder_name}"
            cmd = (
                f"find {shlex.quote(remote_path)} -type f \\( -name '*.fits' -o -name '*.fit' \\) "
                "-printf '%P\\n' | sort"
            )
            output = self._run_command(["ssh", "--", self.host_alias, cmd])
            files = [f.strip() for f in output.split("\n") if f.strip()]
            return files
        except ExternalServiceError, OSError:
            if self._last_connection_status is not False:
                logger.exception("Failed to list files in %s", folder_name)
            return []

    def list_remote_files_with_sizes(self, folder_name: str) -> list[tuple[str, int]]:
        """List remote FITS file relative paths paired with byte sizes.

        Size is what lets a caller distinguish two genuinely different
        frames that happen to share a filename -- which does occur in
        practice, where separate sessions reuse a capture-order naming
        pattern. Matching on filename alone would treat the second one
        as already held and silently skip transferring it.

        Parameters
        ----------
        folder_name : `str`
            Name of the remote directory corresponding to the target.

        Returns
        -------
        files_with_sizes : `list` [`tuple` [`str`, `int`]]
            ``(relative_path, size_in_bytes)`` for each FITS file, or
            an empty list if the listing command fails.
        """
        try:
            folder_name = self._resolve_remote_folder_name(folder_name)
            remote_path = f"{self.remote_pictures_path}/{folder_name}"
            cmd = (
                f"find {shlex.quote(remote_path)} -type f \\( -name '*.fits' -o -name '*.fit' \\) "
                f"-printf '%s\\t%P\\n' | sort -k2"
            )
            output = self._run_command(["ssh", "--", self.host_alias, cmd])
            files_with_sizes = []
            for line in output.split("\n"):
                if "\t" not in line:
                    continue
                size_text, _, relative_path = line.partition("\t")
                if relative_path.strip() and size_text.strip().isdigit():
                    files_with_sizes.append((relative_path.strip(), int(size_text.strip())))
            return files_with_sizes
        except ExternalServiceError, OSError, ValueError:
            if self._last_connection_status is not False:
                logger.exception("Failed to list files with sizes in %s", folder_name)
            return []

    def get_remote_folder_count(self, folder_name: str) -> int:
        """Count the FITS frames inside a remote target folder.

        Parameters
        ----------
        folder_name : `str`
            Name of the remote directory.

        Returns
        -------
        file_count : `int`
            Number of FITS frames found, or `0` if the count command
            fails.
        """
        try:
            folder_name = self._resolve_remote_folder_name(folder_name)
            remote_path = f"{self.remote_pictures_path}/{folder_name}"
            cmd = f"find {shlex.quote(remote_path)} -type f \\( -name '*.fits' -o -name '*.fit' \\) | wc -l"
            output = self._run_command(["ssh", "--", self.host_alias, cmd])
            return int(output)
        except ExternalServiceError, OSError, ValueError:
            if self._last_connection_status is not False:
                logger.exception("Failed to count files in %s", folder_name)
            return 0

    def download_target_folder(
        self,
        remote_target_name: str,
        local_dest_path: str,
        log_callback: Any | None = None,
        selected_files: list[str] | None = None,
    ) -> bool:
        """Download files via rsync.

        Deliberately rsync-only, with no SCP (or other tool) fallback:
        a partial rsync run can leave its own temp/partial-file
        artifacts behind (e.g. rsync's dotfile-prefixed in-progress
        files), and a second transfer tool re-fetching into the same
        destination has no way to know about or reconcile those --
        risking leftover/duplicate files alongside the complete ones.
        A failed rsync run is reported as `False` so the caller can
        retry the same, single, well-understood transfer path.

        Parameters
        ----------
        remote_target_name : `str`
            Target directory name on StellarMate.
        local_dest_path : `str`
            Base directory where local light files are structured.
        log_callback : callable, optional
            Callable receiver for progress logging.
        selected_files : `list` [`str`], optional
            File filter list of specific filenames to fetch.

        Returns
        -------
        succeeded : `bool`
            `True` if the rsync download completed successfully,
            `False` otherwise.

        Raises
        ------
        ConfigurationError
            Raised if no host alias is configured.
        """
        if not self.host_alias:
            raise ConfigurationError("No host alias configured for remote service.")

        remote_target_name = self._resolve_remote_folder_name(remote_target_name)
        remote_path = f"{self.remote_pictures_path}/{remote_target_name}"
        if not remote_path.endswith("/"):
            remote_path += "/"

        # Refuse before creating folders: with the frames drive missing, they
        # would be made on the computer's own disk.
        require_mounted_storage(local_dest_path)
        os.makedirs(local_dest_path, exist_ok=True)
        local_target_path = os.path.join(local_dest_path, remote_target_name)
        os.makedirs(local_target_path, exist_ok=True)

        files_from_path = None
        extra_options: list[str] = []
        if selected_files:
            files_from_fd = tempfile.NamedTemporaryFile(
                mode="w", suffix=".txt", delete=False, dir=scratch_directory()
            )
            for fname in selected_files:
                files_from_fd.write(fname + "\n")
            files_from_fd.close()
            files_from_path = files_from_fd.name
            extra_options = ["--files-from", files_from_path]

        if log_callback:
            log_callback(f"Starting download for {remote_target_name}...")

        try:
            return self._run_rsync(
                remote_path,
                local_target_path,
                extra_options,
                remote_target_name,
                log_callback,
            )
        finally:
            if files_from_path:
                try:
                    os.remove(files_from_path)
                except OSError:
                    pass

    def _run_rsync(
        self,
        remote_path: str,
        local_path: str,
        extra_options: list[str],
        description: str,
        log_callback: Any | None = None,
    ) -> bool:
        """Run one rsync transfer from the telescope computer.

        The one place rsync is invoked, shared by the image downloads and
        the log downloads so they cannot drift apart. The options every
        transfer needs are fixed here: archive mode with compression, no
        permission/group/owner copying (the two computers have different
        users), and ``-s`` (protect-args) so a remote path containing a
        space, like ``NGC 7023``, is not split into two words.

        Parameters
        ----------
        remote_path : `str`
            Absolute path on the telescope computer. End it with ``/`` to
            copy a folder's contents.
        local_path : `str`
            Local destination.
        extra_options : `list` [`str`]
            Options specific to this transfer, such as ``--files-from`` or
            ``--include`` filters.
        description : `str`
            What is being transferred, for log messages.
        log_callback : callable, optional
            Called with a message for each image file transferred.

        Returns
        -------
        succeeded : `bool`
            `True` if rsync exited with status 0. A failure is logged and
            reported as `False`; it is never retried with another tool
            (see `download_target_folder`). A transfer that stalls for
            `_RSYNC_STALL_TIMEOUT_SECONDS` fails by itself (rsync's own
            ``--timeout``), and one that runs past
            `_RSYNC_OVERALL_LIMIT_SECONDS` is stopped.

        Notes
        -----
        A host alias that is not a valid host name or IP address raises
        `ConfigurationError` before rsync starts.
        """
        self._checked_host_alias()
        self._require_host_reachable_from_here()
        address_options = self._ssh_address_options()
        safety_options = [token for option in _RSYNC_SSH_OPTIONS for token in ("-o", option)]
        remote_shell = ["-e", " ".join(["ssh", *safety_options, *address_options])]
        rsync_cmd = [
            "rsync",
            *_RSYNC_BASE_OPTIONS,
            *remote_shell,
            f"--timeout={_RSYNC_STALL_TIMEOUT_SECONDS}",
            *extra_options,
            f"{self.host_alias}:{remote_path}",
            local_path,
        ]
        logger.info("Starting rsync download: %s:%s -> %s", self.host_alias, remote_path, local_path)
        overall_limit_reached = threading.Event()
        limit_timer: threading.Timer | None = None
        try:
            # Its own process group, so the overall limit ends rsync and the
            # ssh process it started, not only rsync.
            process = subprocess.Popen(
                rsync_cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                universal_newlines=True,
                start_new_session=True,
            )

            def end_the_transfer() -> None:
                """Stop rsync and ssh after the overall limit."""
                overall_limit_reached.set()
                stop_process_group(process)

            limit_timer = threading.Timer(_RSYNC_OVERALL_LIMIT_SECONDS, end_the_transfer)
            limit_timer.daemon = True
            limit_timer.start()

            if process.stdout:
                for line in iter(process.stdout.readline, ""):
                    line = line.strip()
                    if not line:
                        continue

                    if line.endswith((".fits", ".fit", ".jpg", ".png")):
                        if log_callback:
                            log_callback(f"Downloading: {line}")

                    logger.debug("rsync: %s", line)

            return_code = process.wait()
            if overall_limit_reached.is_set():
                logger.error(
                    "rsync for %s was ended after the overall limit of %d s.",
                    description,
                    _RSYNC_OVERALL_LIMIT_SECONDS,
                )
                return False
            if return_code == 0:
                logger.info("rsync completed successfully for %s", description)
                return True
            logger.error("rsync failed with code %s for %s.", return_code, description)
            return False
        except OSError, subprocess.SubprocessError:
            logger.exception("rsync execution error for %s", description)
            return False
        finally:
            if limit_timer is not None:
                limit_timer.cancel()

    def _list_remote_files_with_sizes(self, find_command: str) -> dict[str, int]:
        """Run a ``find`` on the telescope computer and return file sizes.

        Parameters
        ----------
        find_command : `str`
            A ``find`` command whose ``-printf`` prints, on each line, the
            size in bytes, a tab, and the absolute path. It should end with
            ``|| true``: ``find`` exits non-zero when any folder it was given
            is missing (for example no PHD2 folder on an Ekos-only setup), and
            the folders that do exist still produce output.

        Returns
        -------
        sizes_by_path : `dict` [`str`, `int`]
            Size of each file found, keyed by its absolute remote path, in
            path order. Empty if the host cannot be reached.
        """
        try:
            output = self._run_command(["ssh", "--", self.host_alias, find_command])
        except ExternalServiceError, OSError:
            if self._last_connection_status is not False:
                logger.exception("Failed to list remote files")
            return {}
        sizes_by_path: dict[str, int] = {}
        for line in output.split("\n"):
            size_text, _, remote_path = line.partition("\t")
            if remote_path.strip() and size_text.strip().isdigit():
                sizes_by_path[remote_path.strip()] = int(size_text)
        return dict(sorted(sizes_by_path.items()))

    def _download_remote_files(
        self,
        sizes_by_path: dict[str, int],
        destination_dir: str,
        name_patterns: tuple[str, ...],
        description: str,
    ) -> list[str]:
        """Sync remote log files into a local directory with rsync.

        The same mechanism the image downloads use: rsync compares each
        file's size and modification time and copies only what changed, so
        a log still being written is fetched again and a finished one is
        not. One rsync run per remote folder keeps it to one connection per
        folder, which matters because the telescope computer is slow at
        answering many small file requests.

        If every file is already present with the remote size, rsync is not
        started at all. As with the image downloads, there is deliberately
        no fallback to another tool: a failed run is logged and the files
        that are already current are still returned.

        Parameters
        ----------
        sizes_by_path : `dict` [`str`, `int`]
            Remote absolute path and size of each file wanted.
        destination_dir : `str`
            Local directory to sync into.
        name_patterns : `tuple` [`str`, ...]
            Shell patterns of the file names to take from each folder.
        description : `str`
            What the files are, for log messages.

        Returns
        -------
        local_paths : `list` [`str`]
            Local path of every wanted file that is present with its remote
            size after the sync.
        """
        os.makedirs(destination_dir, exist_ok=True)
        folders_needing_sync: set[str] = set()
        for remote_file, remote_size in sizes_by_path.items():
            local_path = os.path.join(destination_dir, os.path.basename(remote_file))
            if not (os.path.isfile(local_path) and os.path.getsize(local_path) == remote_size):
                folders_needing_sync.add(os.path.dirname(remote_file))

        for remote_folder in sorted(folders_needing_sync):
            self._run_rsync(
                f"{remote_folder}/",
                destination_dir + os.sep,
                [
                    *(f"--include={pattern}" for pattern in name_patterns),
                    "--exclude=*",
                ],
                f"{description}s in {remote_folder}",
            )

        local_paths = []
        for remote_file, remote_size in sizes_by_path.items():
            local_path = os.path.join(destination_dir, os.path.basename(remote_file))
            if os.path.isfile(local_path) and os.path.getsize(local_path) == remote_size:
                local_paths.append(local_path)
            else:
                logger.warning("%s %s is not present and current after the sync", description, remote_file)
        return local_paths

    def _remote_guide_log_sizes(self) -> dict[str, int]:
        """List every remote guide log with its size.

        Looks where PHD2 stores its logs (``~/PHD2`` and ``~/.phd2/logs``)
        and where the Ekos internal guider stores its own
        (``~/.local/share/kstars/guidelogs``). Both use the PHD2 log format.

        Returns
        -------
        sizes_by_path : `dict` [`str`, `int`]
            Size in bytes of each guide log, keyed by remote path.
        """
        command = (
            'find "$HOME/PHD2/" "$HOME/.phd2/logs/" "$HOME/.local/share/kstars/guidelogs/" '
            "-maxdepth 2 -type f \\( -name 'PHD2_GuideLog_*.txt' -o -name 'guide_log*.txt' \\) "
            "-printf '%s\\t%p\\n' 2>/dev/null || true"
        )
        return self._list_remote_files_with_sizes(command)

    def list_remote_guide_logs(self) -> list[str]:
        """List all remote guide log filenames found on StellarMate.

        Searches the folders where PHD2 stores its logs and the folder
        where the Ekos internal guider stores its own.

        Returns
        -------
        log_files : `list` [`str`]
            List of absolute paths to remote guide log files.
        """
        return list(self._remote_guide_log_sizes())

    def download_guide_logs(self, destination_dir: str) -> list[str]:
        """Download remote guide logs to a local directory.

        Parameters
        ----------
        destination_dir : `str`
            Local directory to write downloaded log files into.

        Returns
        -------
        downloaded_paths : `list` [`str`]
            Local file paths of the guide logs, downloaded now or already
            present and unchanged.
        """
        return self._download_remote_files(
            self._remote_guide_log_sizes(),
            destination_dir,
            ("PHD2_GuideLog_*.txt", "guide_log*.txt"),
            "guide log",
        )

    def _remote_ekos_analyze_log_sizes(self) -> dict[str, int]:
        """List every remote Ekos analyze log with its size.

        Returns
        -------
        sizes_by_path : `dict` [`str`, `int`]
            Size in bytes of each analyze log, keyed by remote path.
        """
        command = (
            "find \"$HOME/.local/share/kstars/analyze/\" -maxdepth 1 -type f -name 'ekos-*.analyze' "
            "-printf '%s\\t%p\\n' 2>/dev/null || true"
        )
        return self._list_remote_files_with_sizes(command)

    def list_remote_ekos_analyze_logs(self) -> list[str]:
        """List all Ekos analyze logs found on StellarMate.

        Returns
        -------
        log_files : `list` [`str`]
            Absolute remote paths of the ``ekos-*.analyze`` files.
        """
        return list(self._remote_ekos_analyze_log_sizes())

    def download_ekos_analyze_logs(self, destination_dir: str) -> list[str]:
        """Download remote Ekos analyze logs to a local directory.

        Parameters
        ----------
        destination_dir : `str`
            Local directory to write downloaded log files into.

        Returns
        -------
        downloaded_paths : `list` [`str`]
            Local file paths of the analyze logs, downloaded now or already
            present and unchanged.
        """
        return self._download_remote_files(
            self._remote_ekos_analyze_log_sizes(), destination_dir, ("ekos-*.analyze",), "Ekos analyze log"
        )

    def _remote_kstars_log_sizes(self, days: int = 3) -> dict[str, int]:
        """List the recent KStars text logs with their sizes.

        KStars writes these when logging is switched on in Ekos (Setup tab,
        Logs, output to File), one ``log_<time>.txt`` per run inside a folder
        for each date. They record what the alignment, focus, guide and mount
        modules did, including why a plate solve failed.

        Parameters
        ----------
        days : `int`, optional
            Only files changed within this many days are listed. Verbose logs
            are large, so older ones are left on the telescope computer.

        Returns
        -------
        sizes_by_path : `dict` [`str`, `int`]
            Size in bytes of each log, keyed by remote path.
        """
        command = (
            "find \"$HOME/.local/share/kstars/logs/\" -maxdepth 2 -type f -name 'log_*.txt' "
            f"-mtime -{int(days)} -printf '%s\\t%p\\n' 2>/dev/null || true"
        )
        return self._list_remote_files_with_sizes(command)

    def download_kstars_logs(self, destination_dir: str) -> list[str]:
        """Download the recent KStars text logs to a local directory.

        The logs go into a ``kstars_logs`` folder inside `destination_dir`,
        so they stay apart from the analyze and guide logs that are read
        and stored.

        Parameters
        ----------
        destination_dir : `str`
            Local directory that holds the other downloaded logs.

        Returns
        -------
        downloaded_paths : `list` [`str`]
            Local file paths of the logs, downloaded now or already present
            and unchanged.
        """
        return self._download_remote_files(
            self._remote_kstars_log_sizes(),
            os.path.join(destination_dir, "kstars_logs"),
            ("log_*.txt",),
            "KStars log",
        )

    def read_health_journal(self, starts: int) -> str:
        """Read the lines of the computer's log that say how it did.

        Only the lines for low voltage and for USB devices are sent, with the
        time of the last entry of each start. It reads and changes nothing.

        Parameters
        ----------
        starts : `int`
            How many of the computer's last starts to read.

        Returns
        -------
        text : `str`
            ``JOURNAL``, then one JSON log entry per line; empty when the
            login may not read the computer's log.

        Notes
        -----
        Raises `ExternalServiceError` when the computer cannot be reached.
        """
        return self.run_remote_command(_HEALTH_JOURNAL_SCRIPT.format(starts=int(starts)))

    def download_health_record(self, destination_dir: str) -> list[str]:
        """Download the file of the health recorder, when it is installed.

        Parameters
        ----------
        destination_dir : `str`
            Local directory for the file.

        Returns
        -------
        downloaded_paths : `list` [`str`]
            Local paths of the recorder's files, downloaded now or already
            present and unchanged.
        """
        command = (
            "find \"$HOME/.local/share/astrometrics-health/\" -maxdepth 1 -type f -name 'health*.csv' "
            "-printf '%s\\t%p\\n' 2>/dev/null || true"
        )
        return self._download_remote_files(
            self._list_remote_files_with_sizes(command), destination_dir, ("health*.csv",), "health record"
        )
