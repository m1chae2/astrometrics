"""Purpose: Call Ekos over D-Bus, on this computer or over SSH.

Description: D-Bus is how one program on a Linux desktop asks another to do
something. KStars offers its Ekos tools there. Both transports run the
``busctl`` program, so nothing has to be installed. Several calls are sent as
one batch, which over SSH is one connection.

Every call tells D-Bus not to start a program that is not open, so asking
never opens KStars.

`LocalTransport` is for KStars on this computer. `SshTransport` is for the
telescope computer, and uses the runner of `StellarMateInterface`.
"""

from __future__ import annotations

import base64
import json
import os
import shlex
import subprocess
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Protocol

from astrometricslib.exceptions import ExternalServiceError, HardwareError

if TYPE_CHECKING:
    from wayfindinglib.drivers.stellarmate_interface import StellarMateInterface

__all__ = ["Call", "DBusTransport", "LocalTransport", "Reply", "SessionMemory", "SshTransport"]

_BUSCTL = ("busctl", "--user", "--json=short", "--auto-start=no", "--timeout=10", "call")
"""The start of every call. Ten seconds is far longer than KStars takes to
answer; a longer silence means it hangs."""

_LOCAL_TIMEOUT_SECONDS = 15.0
"""Hard limit on one local ``busctl`` run."""

_MARKER = "::rc="
"""Starts the line that ends the output of one call in an SSH batch."""

_MAXIMUM_FILE_BYTES = 60_000
"""The largest file sent on one command line. Linux refuses one argument over
131 072 bytes, and the file grows by a third on the way."""


@dataclass(frozen=True)
class Call:
    """One method call: where, what, and the arguments with their types."""

    destination: str
    path: str
    interface: str
    method: str
    signature: str = ""
    arguments: tuple[str, ...] = ()
    no_reply: bool = False
    """For a method that sends no answer, which would else be waited for."""

    def tokens(self) -> list[str]:
        """Give the words that follow ``busctl ... call``.

        Returns
        -------
        tokens : `list` [`str`]
            The words.
        """
        words = ["--expect-reply=no"] if self.no_reply else []
        words += [self.destination, self.path, self.interface, self.method]
        if self.signature:
            words += [self.signature, *self.arguments]
        return words


@dataclass(frozen=True)
class Reply:
    """The answer to one call: the values, or why there are none."""

    ok: bool
    values: Sequence[Any] = ()
    error: str = ""
    missing_program: bool = False
    """Whether ``busctl`` is not there, so D-Bus cannot be used at all."""

    @property
    def value(self) -> Any:
        """The first value, with a D-Bus variant unwrapped, or `None`."""
        if not self.ok or not self.values:
            return None
        first = self.values[0]
        if isinstance(first, dict) and set(first) == {"type", "data"}:
            return first["data"]
        return first


def _reply(return_code: int, output: str) -> Reply:
    """Read the output of one ``busctl`` run.

    Returns
    -------
    reply : `Reply`
        The answer.
    """
    if return_code != 0:
        # 127 is the shell's code for a program it cannot find.
        return Reply(ok=False, error=output.strip(), missing_program=return_code == 127)
    if not output.strip():
        return Reply(ok=True)
    try:
        return Reply(ok=True, values=json.loads(output)["data"])
    except ValueError, KeyError, TypeError:
        return Reply(ok=False, error=output.strip())


_FOCUS_LINES = ("AnalyzeStartTime,", "AutofocusComplete,", "Temperature,")
"""The starts of the analyze log lines that tell about focus."""

_LOG_FOLDERS = (".local/share/kstars/analyze", ".var/app/org.kde.kstars/data/kstars/analyze")
"""Where KStars keeps its analyze logs under the home folder: installed, or as
a Flatpak."""


_SETTINGS_FILES = (".config/kstarsrc", ".var/app/org.kde.kstars/config/kstarsrc")
"""Where KStars keeps its settings under the home folder."""


class DBusTransport(Protocol):
    """Reach the desktop of the computer that KStars runs on."""

    def run(self, calls: Sequence[Call]) -> list[Reply]:
        """Make the calls in order, and give one reply for each."""
        ...

    def write_files(self, files: dict[str, str]) -> None:
        """Write text files on that computer, making their folders."""
        ...

    def read_file(self, path: str) -> str:
        """Read a text file on that computer."""
        ...

    def read_focus_log(self) -> str:
        """Read the focus lines of the newest analyze log, or nothing."""
        ...

    def move_file(self, path: str, new_path: str) -> None:
        """Move a file on that computer, making the folder."""
        ...

    def read_captures(self, containing: str) -> str:
        """Read the log lines of saved pictures whose path holds a text."""
        ...

    def read_settings(self) -> str:
        """Read the settings file of KStars, or nothing."""
        ...


@dataclass
class SessionMemory:
    """What this process has seen of the night."""

    state: str = ""
    since: str = ""
    transport: DBusTransport | None = None
    """A transport that a test puts in place of the real ones."""
    darks_send: str = ""
    """The send whose darks this process has seen waiting."""
    darks_finished: bool = False
    """Set once the app itself ended a night after its darks."""
    darks_judged: bool = False
    """Set once the level of the darks being taken was looked at."""
    darks_message: str | None = None
    """What to tell you of darks that are not dark."""
    darks_rejected: set[str] = field(default_factory=set)
    """Pictures set aside as not dark."""
    focus_lock: threading.Lock = field(default_factory=threading.Lock)
    """Held while this app has the telescope focus."""
    focus_holds_pause: bool = False
    """Set while the night is paused only so that the telescope can focus."""
    focus_message: str | None = None
    """What to tell you of a focus that failed."""
    pauses: int = 0
    """Pauses asked for, so that a focus does not resume a night you paused."""
    focus_log: tuple[float, str] | None = None
    """When the focus lines were last read, on the forward-only clock, and
    the lines."""
    active: bool = field(default=False)
    """Whether the last answer from the telescope showed a night going on."""
    ends: int = 0
    """Stops and skips asked for, so that a waiting pause gives up."""
    open_guider: Callable[[], Any] | None = None
    """Opens a guider session that a test puts in place of PHD2's."""
    watch: Any = None
    """The PHD2 session that watches the guider during a night."""
    watch_seen: int = 0
    """How many of the watching session's events have been looked at."""
    guider_progress_at: float = 0.0
    """When the guider last made progress, on the forward-only clock."""
    reading: Any = None
    """The last `TelescopeNight` read, for the plan's counts."""
    send_id: str = ""
    """The send that `reading` belongs to."""
    stages: dict[str, int] = field(default_factory=dict)
    """The last stage seen of each job that does work, by its sequence path."""
    dropped: dict[str, str] = field(default_factory=dict)
    """Targets this app left out of the send, by id, with why."""
    done: tuple[str, str] | None = None
    """The observing night and the message of a night seen finished."""
    filter_problems: dict[str, str] = field(default_factory=dict)
    """By target id, what to tell you of pictures taken in the wrong filter."""
    ending: bool = False
    """Set while the app stops the night, when every job looks given up."""
    darks_starting: bool = False
    """Set while darks alone are being started: connect, park, wait."""
    focus_retried: bool = False
    """Set once the focus tool has worked again after the sentence in
    `focus_message`."""
    dither_checked: bool = False
    """Set once no dither setting of a night is left to give back."""
    dither_sending: bool = False
    """Set while a night is being sent, when its settings must stay."""
    sent: dict[str, dict[str, list]] = field(default_factory=dict)
    """By send id, the observations of each sequence file (`sent.json`)."""
    connecting: bool = False
    """Set while Ekos's devices are connected for a night about to be sent."""
    job_counts: dict[str, tuple[str, int, int]] = field(default_factory=dict)
    """By sequence file of the present send: target id, frames asked, taken."""
    sequences: dict[str, Any] = field(default_factory=dict)
    """The exposure rows of each sequence file read, by its path."""


class LocalTransport:
    """KStars runs on this computer.

    Parameters
    ----------
    bus_address : `str`
        The address of the D-Bus session bus that KStars is on.
    """

    def __init__(self, bus_address: str) -> None:
        self.bus_address = bus_address

    def run(self, calls: Sequence[Call]) -> list[Reply]:
        """Make the calls in order.

        Parameters
        ----------
        calls : `~collections.abc.Sequence` [`Call`]
            The calls.

        Returns
        -------
        replies : `list` [`Reply`]
            One reply for each call.
        """
        environment = {**os.environ, "DBUS_SESSION_BUS_ADDRESS": self.bus_address}
        replies = []
        for call in calls:
            try:
                done = subprocess.run(
                    [*_BUSCTL, *call.tokens()],
                    capture_output=True,
                    text=True,
                    env=environment,
                    timeout=_LOCAL_TIMEOUT_SECONDS,
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired) as error:
                missing = isinstance(error, FileNotFoundError)
                replies.append(Reply(ok=False, error=str(error), missing_program=missing))
                continue
            replies.append(_reply(done.returncode, done.stdout if done.returncode == 0 else done.stderr))
        return replies

    def write_files(self, files: dict[str, str]) -> None:
        """Write the files.

        Parameters
        ----------
        files : `dict` [`str`, `str`]
            The text of each file by its path.

        Raises
        ------
        HardwareError
            If a file cannot be written.
        """
        try:
            for name, text in files.items():
                path = Path(name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
                if path.suffix == ".sh":
                    path.chmod(0o755)
        except OSError as error:
            raise HardwareError("The night's plan could not be saved for the telescope.") from error

    def read_file(self, path: str) -> str:
        """Read a file.

        Parameters
        ----------
        path : `str`
            The file.

        Returns
        -------
        text : `str`
            Its text.

        Raises
        ------
        HardwareError
            If it cannot be read.
        """
        try:
            return Path(path).read_text(encoding="utf-8")
        except OSError as error:
            raise HardwareError("The night's plan could not be read back.") from error

    def read_focus_log(self) -> str:
        """Read the focus lines of the newest analyze log.

        Returns
        -------
        text : `str`
            The start time, each good autofocus and the last temperature.
            Empty without a log.
        """
        logs = [path for folder in _LOG_FOLDERS for path in (Path.home() / folder).glob("ekos-*.analyze")]
        try:
            newest = max(logs, key=lambda path: path.stat().st_mtime, default=None)
            if newest is None:
                return ""
            lines = newest.read_text(encoding="utf-8", errors="replace").split("\n")
        except OSError:
            return ""
        kept = [line for line in lines if line.startswith(_FOCUS_LINES[:2])]
        kept += [line for line in lines if line.startswith(_FOCUS_LINES[2])][-1:]
        return "\n".join(kept)

    def move_file(self, path: str, new_path: str) -> None:
        """Move a file.

        Parameters
        ----------
        path, new_path : `str`
            From where to where.

        Raises
        ------
        HardwareError
            If it cannot be moved.
        """
        try:
            Path(new_path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).rename(new_path)
        except OSError as error:
            raise HardwareError("The picture could not be set aside.") from error

    def read_captures(self, containing: str) -> str:
        """Read the lines of saved pictures from the newest analyze log.

        Parameters
        ----------
        containing : `str`
            Keep the lines that hold this text.

        Returns
        -------
        text : `str`
            The lines; empty without a log.
        """
        logs = [path for folder in _LOG_FOLDERS for path in (Path.home() / folder).glob("ekos-*.analyze")]
        try:
            newest = max(logs, key=lambda path: path.stat().st_mtime, default=None)
            lines = [] if newest is None else newest.read_text(encoding="utf-8", errors="replace").split("\n")
        except OSError:
            return ""
        return "\n".join(line for line in lines if line.startswith("CaptureComplete,") and containing in line)

    def read_settings(self) -> str:
        """Read the settings file of KStars.

        Returns
        -------
        text : `str`
            The newest of the installed and the Flatpak file; empty without
            one.
        """
        files = [Path.home() / name for name in _SETTINGS_FILES]
        try:
            newest = max(
                (path for path in files if path.is_file()),
                key=lambda path: path.stat().st_mtime,
                default=None,
            )
            return "" if newest is None else newest.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""


class SshTransport:
    """KStars runs on the telescope computer, reached with SSH.

    Parameters
    ----------
    interface : `StellarMateInterface`
        Runs the commands, and knows when the computer is offline. A host
        that cannot be reached raises `ExternalServiceError`.
    """

    _PREFIX = (
        'export DBUS_SESSION_BUS_ADDRESS="${DBUS_SESSION_BUS_ADDRESS:-unix:path=/run/user/$(id -u)/bus}"; '
    )

    def __init__(self, interface: StellarMateInterface) -> None:
        self.interface = interface

    def _batch(self, commands: Sequence[str]) -> list[tuple[int, str]]:
        """Run shell commands in one connection and split their output.

        Returns
        -------
        results : `list` [`tuple` [`int`, `str`]]
            The exit code and output of each command.

        Raises
        ------
        ExternalServiceError
            If the output does not hold one result for each command.
        """
        script = self._PREFIX + " ".join(
            f"{command} 2>&1; printf '\\n{_MARKER}%s\\n' $?;" for command in commands
        )
        output = self.interface.run_remote_command(script)
        results: list[tuple[int, str]] = []
        lines: list[str] = []
        for line in output.split("\n"):
            if line.startswith(_MARKER):
                results.append((int(line.removeprefix(_MARKER)), "\n".join(lines).rstrip("\n")))
                lines = []
            else:
                lines.append(line)
        if len(results) != len(commands):
            raise ExternalServiceError("The telescope computer gave an incomplete answer.", report="status")
        return results

    def run(self, calls: Sequence[Call]) -> list[Reply]:
        """Make the calls in order, in one connection.

        Parameters
        ----------
        calls : `~collections.abc.Sequence` [`Call`]
            The calls.

        Returns
        -------
        replies : `list` [`Reply`]
            One reply for each call.
        """
        commands = [shlex.join([*_BUSCTL, *call.tokens()]) for call in calls]
        return [_reply(code, output) for code, output in self._batch(commands)]

    def write_files(self, files: dict[str, str]) -> None:
        """Write the files. Each one appears whole or not at all.

        Parameters
        ----------
        files : `dict` [`str`, `str`]
            The text of each file by its path.

        Raises
        ------
        HardwareError
            If a file is too large or cannot be written.
        """
        for name, text in files.items():
            data = base64.b64encode(text.encode()).decode()
            if len(data) > _MAXIMUM_FILE_BYTES:
                raise HardwareError("The night's plan is too large to send. Plan fewer targets.")
            path = shlex.quote(name)
            partial = shlex.quote(name + ".part")
            command = (
                f"mkdir -p {shlex.quote(str(PurePosixPath(name).parent))} && "
                f"printf %s {data} | base64 -d > {partial} && mv {partial} {path}"
            )
            if name.endswith(".sh"):
                command += f" && chmod 755 {path}"
            code, _ = self._batch([command])[0]
            if code != 0:
                raise HardwareError("The night's plan could not be saved on the telescope computer.")

    def read_file(self, path: str) -> str:
        """Read a file.

        Parameters
        ----------
        path : `str`
            The file.

        Returns
        -------
        text : `str`
            Its text, ending with a new line.

        Raises
        ------
        HardwareError
            If it cannot be read.
        """
        code, output = self._batch([f"cat {shlex.quote(path)}"])[0]
        if code != 0:
            raise HardwareError("The night's plan could not be read back.")
        return output + "\n"

    def read_focus_log(self) -> str:
        """Read the focus lines of the newest analyze log.

        Returns
        -------
        text : `str`
            The start time, each good autofocus and the last temperature.
            Empty without a log.
        """
        folders = " ".join(f'"$HOME/{folder}"/ekos-*.analyze' for folder in _LOG_FOLDERS)
        starts, temperature = "|".join(_FOCUS_LINES[:2]), _FOCUS_LINES[2]
        command = (
            f'{{ newest=$(ls -t {folders} 2>/dev/null | head -n 1); if [ -n "$newest" ]; then '
            f"grep -a -E '^({starts})' \"$newest\"; grep -a '^{temperature}' \"$newest\" | tail -n 1; fi; "
            "true; }"
        )
        code, output = self._batch([command])[0]
        return output if code == 0 else ""

    def move_file(self, path: str, new_path: str) -> None:
        """Move a file.

        Parameters
        ----------
        path, new_path : `str`
            From where to where.

        Raises
        ------
        HardwareError
            If it cannot be moved.
        """
        folder = shlex.quote(str(PurePosixPath(new_path).parent))
        code, _ = self._batch([f"mkdir -p {folder} && mv {shlex.quote(path)} {shlex.quote(new_path)}"])[0]
        if code != 0:
            raise HardwareError("The picture could not be set aside.")

    def read_captures(self, containing: str) -> str:
        """Read the lines of saved pictures from the newest analyze log.

        Parameters
        ----------
        containing : `str`
            Keep the lines that hold this text.

        Returns
        -------
        text : `str`
            The lines; empty without a log.
        """
        folders = " ".join(f'"$HOME/{folder}"/ekos-*.analyze' for folder in _LOG_FOLDERS)
        command = (
            f'{{ newest=$(ls -t {folders} 2>/dev/null | head -n 1); if [ -n "$newest" ]; then '
            f"grep -a '^CaptureComplete,' \"$newest\" | grep -a -F -- {shlex.quote(containing)}; fi; true; }}"
        )
        code, output = self._batch([command])[0]
        return output if code == 0 else ""

    def read_settings(self) -> str:
        """Read the settings file of KStars.

        Returns
        -------
        text : `str`
            The newest of the installed and the Flatpak file; empty without
            one.
        """
        files = " ".join(f'"$HOME/{name}"' for name in _SETTINGS_FILES)
        command = (
            f'{{ newest=$(ls -t {files} 2>/dev/null | head -n 1); [ -n "$newest" ] && cat "$newest"; true; }}'
        )
        code, output = self._batch([command])[0]
        return output if code == 0 else ""
