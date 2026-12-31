"""Purpose: Offer the step of the telescope computer's setup that needs you.

Description: The app sets up a new telescope computer by itself, except for a
step that needs your password: letting this computer log in, and the clock
where the telescope computer asks a password for it. The library gives the
command for that step. This service says whether a terminal can be opened on
this computer, and opens one with the command. A terminal opens only when you
press the button, never by itself. The password is typed into the terminal,
so the app never sees it.
"""

import logging
import os
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- opens the computer's own terminal
import sys
from collections.abc import Callable, Mapping

from astrometricslib.exceptions import ConfigurationError
from backend.rpc_answers import ComputerSetup

logger = logging.getLogger(__name__)

TERMINALS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("xdg-terminal-exec", ()),
    ("x-terminal-emulator", ("-e",)),
    ("ptyxis", ("--",)),
    ("gnome-terminal", ("--",)),
    ("konsole", ("-e",)),
    ("xfce4-terminal", ("-x",)),
    ("xterm", ("-e",)),
)
"""Terminal programs, the desktop's chosen one first, each with what comes
before the command to run in it."""

_KEEP_OPEN_ON_FAILURE = " || { printf 'Press Enter to close. '; read -r answer; }"
"""Added to a command, so that the window stays when it could not even run,
as when the telescope computer is off, and you can read why."""


class ComputerSetupService:
    """Answer the settings' questions about the telescope computer's setup."""

    def __init__(
        self,
        command: Callable[[], str | None],
        *,
        environ: Mapping[str, str] | None = None,
        platform: str = sys.platform,
        which: Callable[[str], str | None] = shutil.which,
        start: Callable[..., object] = subprocess.Popen,
    ) -> None:
        """Keep what a question needs.

        Parameters
        ----------
        command : callable
            The library's call that gives the command of the step that needs
            you, or `None` when there is none.
        environ : `~collections.abc.Mapping`, optional
            The environment. Default: the process environment.
        platform : `str`, optional
            As `sys.platform`.
        which : callable, optional
            Finds a program, as `shutil.which`.
        start : callable, optional
            Starts a program, as `subprocess.Popen`.
        """
        self._command = command
        self._environ = os.environ if environ is None else environ
        self._platform = platform
        self._which = which
        self._start = start
        self._last: str | None = None

    def get_setup(self) -> ComputerSetup:
        """Say which command the setup needs you to run, if any.

        Returns
        -------
        setup : `dict`
            ``command`` (`None` when no step is missing) and
            ``can_open_terminal``.
        """
        self._last = self._command()
        return self._setup(self._last)

    def open_terminal(self) -> ComputerSetup:
        """Open a terminal with the command of the missing step.

        Returns
        -------
        setup : `dict`
            As `get_setup`.

        Raises
        ------
        ConfigurationError
            If no terminal can be opened here.
        """
        command = self._last or self._command()
        if command is None:
            return self._setup(None)
        terminal = self._terminal()
        if terminal is None:
            raise ConfigurationError("No terminal can be opened on this computer.", report="status")
        # A fixed command of the app: its parts are quoted by the library.
        self._start(
            [*terminal, "sh", "-c", command + _KEEP_OPEN_ON_FAILURE],
            env=self._program_environment(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        logger.info("Opened a terminal to set up the telescope computer.")
        return self._setup(command)

    def _setup(self, command: str | None) -> ComputerSetup:
        """Put the answer together.

        Returns
        -------
        setup : `dict`
            As `get_setup`.
        """
        can_open = command is not None and self._terminal() is not None
        return {"command": command, "can_open_terminal": can_open}

    def _terminal(self) -> list[str] | None:
        """Find a terminal to open on the desktop.

        Returns
        -------
        command : `list` [`str`] or `None`
            The start of its command line; `None` without a desktop, on
            Windows, or without a terminal program.
        """
        if not self._platform.startswith("linux"):
            return None
        if not (self._environ.get("DISPLAY") or self._environ.get("WAYLAND_DISPLAY")):
            return None
        for name, before in TERMINALS:
            path = self._which(name)
            if path:
                return [path, *before]
        return None

    def _program_environment(self) -> dict[str, str]:
        """Give the environment of the system's own programs.

        Returns
        -------
        environment : `dict`
            Without the libraries of the packaged app, which the system's ssh
            must not load.
        """
        environment = dict(self._environ)
        original = environment.pop("LD_LIBRARY_PATH_ORIG", None)
        if original is not None:
            environment["LD_LIBRARY_PATH"] = original
        elif getattr(sys, "frozen", False):
            environment.pop("LD_LIBRARY_PATH", None)
        return environment
