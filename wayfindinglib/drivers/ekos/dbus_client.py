"""Purpose: Call Ekos on the telescope computer over D-Bus.

Description: D-Bus is how one program on a Linux desktop asks another to do
something. KStars offers its Ekos tools there. `SshTransport` runs the
``busctl`` program on the telescope computer over SSH, so nothing has to be
installed there. Several calls are sent as one batch, in one SSH session.

Every call tells D-Bus not to start a program that is not open, so asking
never opens KStars.

`SshTransport` uses the runner of `StellarMateInterface`. The simulated
telescope is reached the same way: there is no other path.
"""

from __future__ import annotations

import base64
import json
import shlex
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any, Protocol

from astrometricslib.exceptions import ExternalServiceError, HardwareError
from wayfindinglib.drivers.ekos import scheduler_lock

if TYPE_CHECKING:
    from wayfindinglib.drivers.stellarmate_interface import StellarMateInterface

__all__ = ["USUAL_CLOSING", "Call", "DBusTransport", "Reply", "SshTransport"]

_BUSCTL = ("busctl", "--user", "--json=short", "--auto-start=no", "--timeout=10")
"""The start of every call. Ten seconds is far longer than KStars takes to
answer; a longer silence means it hangs."""

_MARKER = "::rc="
"""Starts the line that ends the output of one call in an SSH batch."""

_FILE_MARKER = "::file="
"""Starts the line before each file when several are read at once."""

_PIECE_CHARACTERS = 60_000
"""The most of a file sent on one command line, a multiple of 4 so that each
piece can be read alone. Linux refuses one argument over 131 072 bytes."""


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
        """Give the words that follow ``busctl`` and its general options.

        Returns
        -------
        tokens : `list` [`str`]
            The words.
        """
        words = ["--expect-reply=no"] if self.no_reply else []
        # After "--" a value that starts with a dash is not read as an option.
        words += ["--", "call", self.destination, self.path, self.interface, self.method]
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


_TASK_FOLDERS = ("/usr/share", "/usr/local/share", "$HOME/.local/share")
"""Where the folder ``kstars/taskqueue`` may be. The first one found counts, as
for KStars. It holds what this version of KStars can do when a night ends."""

USUAL_CLOSING = "collections/observatory_shutdown.json"
"""The usual closing tasks, below that folder."""


class DBusTransport(Protocol):
    """Reach the desktop of the computer that KStars runs on."""

    def run(self, calls: Sequence[Call]) -> list[Reply]:
        """Make the calls in order, and give one reply for each."""
        ...

    def write_files(self, files: dict[str, str]) -> None:
        """Write text files on that computer, making their folders."""
        ...

    def run_detached(self, script: str, *arguments: str) -> None:
        """Start a script there that goes on after the connection ends."""
        ...

    def take_lock(self, path: str, owner: str) -> bool:
        """Take the scheduler lock, if nobody holds it."""
        ...

    def free_lock(self, path: str, owner: str) -> None:
        """Give the scheduler lock back, if `owner` holds it."""
        ...

    def lock_owner(self, path: str) -> str:
        """Say who holds the scheduler lock, or nothing."""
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

    def count_pictures(self, pictures: str, send_id: str) -> int:
        """Count the pictures of one send that are saved."""
        ...

    def read_settings(self) -> str:
        """Read the settings file of KStars, or nothing."""
        ...

    def read_task_files(self) -> dict[str, str]:
        """Read the usual closing tasks of KStars and its task templates."""
        ...

    def read_clock(self) -> float:
        """Read the time on that computer, in seconds since 1970."""
        ...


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
            If a file cannot be written.
        """
        for name, text in files.items():
            data = base64.b64encode(text.encode()).decode()
            path = shlex.quote(name)
            partial = shlex.quote(name + ".part")
            commands = [f"mkdir -p {shlex.quote(str(PurePosixPath(name).parent))} && : > {partial}"]
            commands += [
                f"printf %s {data[start : start + _PIECE_CHARACTERS]} | base64 -d >> {partial}"
                for start in range(0, len(data), _PIECE_CHARACTERS)
            ]
            commands[-1] += f" && mv {partial} {path}"
            if name.endswith(".sh"):
                commands[-1] += f" && chmod 755 {path}"
            for command in commands:
                code, _ = self._batch([command])[0]
                if code != 0:
                    raise HardwareError("The night's plan could not be saved on the telescope computer.")

    def run_detached(self, script: str, *arguments: str) -> None:
        """Start a shell script that goes on after the connection ends.

        Parameters
        ----------
        script : `str`
            The script.
        *arguments : `str`
            What it is given.

        Raises
        ------
        HardwareError
            If it cannot be started.
        """
        run = shlex.join(["setsid", "nohup", "sh", script, *arguments])
        # A shell of its own, so that the ``&`` belongs to this command alone.
        start = f"sh -c {shlex.quote(f'{run} >/dev/null 2>&1 </dev/null &')}"
        code, _ = self._batch([start])[0]
        if code != 0:
            raise HardwareError("The telescope computer did not start the script that ends the night.")

    def take_lock(self, path: str, owner: str) -> bool:
        """Take the scheduler lock, if nobody holds it.

        Parameters
        ----------
        path : `str`
            The lock's folder.
        owner : `str`
            Who takes it.

        Returns
        -------
        is_taken : `bool`
            Whether `owner` now holds it.
        """
        command = scheduler_lock.take_command(path, owner)
        return "taken" in self._batch([f"sh -c {shlex.quote(command)}"])[0][1]

    def free_lock(self, path: str, owner: str) -> None:
        """Give the scheduler lock back, if `owner` holds it.

        Parameters
        ----------
        path : `str`
            The lock's folder.
        owner : `str`
            Who held it.
        """
        self._batch([f"sh -c {shlex.quote(scheduler_lock.free_command(path, owner))}"])

    def lock_owner(self, path: str) -> str:
        """Say who holds the scheduler lock.

        Parameters
        ----------
        path : `str`
            The lock's folder.

        Returns
        -------
        owner : `str`
            Empty when it is free or was left behind.
        """
        return self._batch([f"sh -c {shlex.quote(scheduler_lock.owner_command(path))}"])[0][1].strip()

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

    def count_pictures(self, pictures: str, send_id: str) -> int:
        """Count the pictures of one send that are saved.

        Parameters
        ----------
        pictures : `str`
            The folder that pictures are saved under.
        send_id : `str`
            The send, which has a folder of its own for each target and
            filter.

        Returns
        -------
        count : `int`
            The files with something in them.
        """
        wanted = shlex.quote(f"*/{send_id}/*.fits*")
        command = f"{{ find {shlex.quote(pictures)} -path {wanted} -type f -size +0c | wc -l; }}"
        code, output = self._batch([command])[0]
        return int(output.split()[-1]) if code == 0 and output.split() else 0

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

    def read_clock(self) -> float:
        """Read the time on that computer.

        Returns
        -------
        time_s : `float`
            Seconds since 1970, to the whole second below.

        Raises
        ------
        ExternalServiceError
            If it does not say.
        """
        code, output = self._batch(["date +%s"])[0]
        if code != 0 or not output.strip().isdigit():
            raise ExternalServiceError("The telescope computer did not say its time.", report="status")
        return float(output.strip())

    def read_task_files(self) -> dict[str, str]:
        """Read the usual closing tasks of KStars and its task templates.

        Returns
        -------
        texts : `dict` [`str`, `str`]
            The text of each file by its path below ``kstars/taskqueue``;
            empty when KStars has no such folder.
        """
        folders = " ".join(f'"{folder}/kstars/taskqueue"' for folder in _TASK_FOLDERS)
        command = (
            f"for folder in {folders}; do "
            f'[ -d "$folder/templates" ] && cd "$folder" && '
            f"find -L {USUAL_CLOSING} templates -name '*.json' -size -200k "
            f"-exec printf '\\n{_FILE_MARKER}%s\\n' {{}} \\; -exec cat {{}} \\; && break; done; true"
        )
        code, output = self._batch([f"( {command} )"])[0]
        texts: dict[str, str] = {}
        for part in f"\n{output}".split(f"\n{_FILE_MARKER}")[1:] if code == 0 else []:
            name, _, text = part.partition("\n")
            texts[name] = text
        return texts
