"""Purpose: Set the simulator up when the user asks for it in Settings.

Description: On Windows the simulator needs WSL (Linux inside Windows), which
most users of the app never need. So nothing is installed until the user asks.
The launcher gives the backend one command that does all of it (see
`backend.launch_contract.SETUP_COMMAND_VARIABLE`). `SimulatorSetupRunner` runs
that command in the background, writes its output to the log, and keeps the
last step for the Settings page. Running the command again is safe, so a
setup that was cut short is simply started again.
"""

import json
import logging
import subprocess
import threading
from collections.abc import Mapping

from astrometricslib.exceptions import ConfigurationError
from backend.launch_contract import SETUP_COMMAND_VARIABLE, SETUP_RESTART_EXIT_CODE
from backend.rpc_answers import SimulatorSetup

__all__ = ["SimulatorSetupRunner"]

logger = logging.getLogger(__name__)

_STEP = "STEP: "
_ERROR = "ERROR: "


def _read_command(environ: Mapping[str, str]) -> list[str]:
    """Read the setup command that the launcher gave.

    Returns
    -------
    command : `list` [`str`]
        Empty when there is none.
    """
    try:
        words = json.loads(environ.get(SETUP_COMMAND_VARIABLE) or "[]")
    except ValueError:
        return []
    return [str(word) for word in words] if isinstance(words, list) else []


class SimulatorSetupRunner:
    """Run the setup command, one at a time.

    Parameters
    ----------
    environ : `~collections.abc.Mapping` [`str`, `str`]
        The environment, which names the command.
    """

    def __init__(self, environ: Mapping[str, str]) -> None:
        """Read the command; nothing starts."""
        self._command = _read_command(environ)
        self._lock = threading.Lock()
        self._status: SimulatorSetup = {"state": "offered" if self._command else "unavailable", "text": ""}

    @property
    def status(self) -> SimulatorSetup:
        """How far the setup is."""
        with self._lock:
            return self._status

    def start(self) -> SimulatorSetup:
        """Start the setup, unless it runs already.

        Returns
        -------
        status : `dict`
            See `status`.

        Raises
        ------
        ConfigurationError
            If the launcher gave no setup command.
        """
        with self._lock:
            if not self._command:
                raise ConfigurationError("The simulator cannot be set up from here.")
            if self._status["state"] != "running":
                self._status = {"state": "running", "text": "Starting"}
                threading.Thread(target=self._run, name="simulator-setup", daemon=True).start()
            return self._status

    def _set(self, status: SimulatorSetup) -> None:
        """Keep a new status."""
        with self._lock:
            self._status = status

    def _run(self) -> None:
        """Run the command to its end and keep what it says."""
        reason = ""
        try:
            with subprocess.Popen(
                self._command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                encoding="utf-8",
                errors="replace",
                # No console window on Windows. The flag exists only there.
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ) as process:
                for line in process.stdout or ():
                    text = line.strip()
                    if not text:
                        continue
                    logger.info("Simulator setup: %s", text)
                    if text.startswith(_STEP):
                        self._set({"state": "running", "text": text.removeprefix(_STEP)})
                    elif text.startswith(_ERROR):
                        reason = text.removeprefix(_ERROR)
            code = process.returncode
        except OSError as error:
            code, reason = 1, str(error)
        if code == 0:
            self._set({"state": "done", "text": ""})
        elif code == SETUP_RESTART_EXIT_CODE:
            self._set({"state": "restart", "text": ""})
        else:
            logger.warning("The simulator setup failed (exit code %s): %s", code, reason)
            self._set({"state": "failed", "text": reason or "The log says why."})
