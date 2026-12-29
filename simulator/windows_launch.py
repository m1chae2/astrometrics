"""Purpose: Start the backend on Windows, with the simulator inside WSL.

Description: The simulator needs Linux programs, so on Windows it runs in WSL
(Windows Subsystem for Linux). This launcher reads the saved observatory
source, as `simulator.launch` does, and starts one of two things:

* **Real.** The backend, as a Windows program. WSL is not touched.
* **Simulated.** ``simulator/run_in_wsl.sh`` in WSL, which runs
  `simulator.launch` from this same checkout. WSL shares the backend's port
  with Windows, so the app's window reaches it at the same address.

``build/windows/setup_simulator.ps1`` prepares WSL and leaves a small note file
that names the Linux distribution. Without that note this launcher never
starts WSL. The settings page then offers to run the script, which this
launcher names for the backend (`setup_command`).

The WSL side runs until its input closes. The launcher holds that input open,
so the simulator stops when the launcher ends, also when it is ended by force.
When the user chooses Real, the WSL side ends with `RESTART_EXIT_CODE`, and
this launcher saves the choice and starts the Windows backend. When the
simulator cannot start, the backend runs on Windows with no telescope at all;
it never falls back to the real one.

The installed app has no Python of its own to run a module with. There this
module is ``launcher.exe``, beside ``backend.exe``, and the source that WSL
runs is the folder ``simulator-source``, which the installer brings along.

Every start of the app on Windows goes through this module, so it imports only
the launcher contract and the standard library. `simulator.launch`, which
takes seconds to load, runs as a program of its own when it is needed.
"""

import argparse
import json
import logging
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from backend.public_interface import (
    LAUNCHER_VARIABLE,
    MISSING_PROGRAMS_VARIABLE,
    REAL,
    RESTART_EXIT_CODE,
    SETUP_COMMAND_VARIABLE,
    SIMULATED,
    AstrometricsApp,
    SourceChoice,
    choice_file_path,
    read_choice,
    write_choice,
)

__all__ = ["WSL_NOTE_FILE_NAME", "WindowsLauncher", "main", "read_wsl_distribution"]

logger = logging.getLogger("simulator.windows_launch")

#: The note that ``setup_simulator.ps1`` leaves beside the choice file.
WSL_NOTE_FILE_NAME = "wsl_simulator.json"
#: What the settings page is told is missing when the note is not there.
WSL_PROGRAM = "WSL"
#: `simulator.launch.LOCKED_EXIT_CODE`: another launcher holds the simulator.
#: Repeated here because importing that module takes seconds; a test compares
#: the two.
LOCKED_EXIT_CODE = 73
#: ``run_in_wsl.sh`` ends with this when the setup is missing or outdated.
SETUP_EXIT_CODE = 78
#: Seconds between looks at the WSL side.
POLL_SECONDS = 0.25
#: Seconds between questions whether the backend in WSL answers.
READY_CHECK_SECONDS = 2.0
#: Seconds the WSL side gets to take the simulator down.
STOP_SECONDS = 60.0
#: The backend's token for its own app (`backend.services.infrastructure`).
#: The installed app makes it, and the backend in WSL must have the same one.
SESSION_TOKEN_VARIABLE = "ASTROMETRICS_SESSION_TOKEN"  # ruff: ignore[hardcoded-password-string] -- a name
#: Whether this is ``launcher.exe`` of the installed app.
IS_INSTALLED = bool(getattr(sys, "frozen", False))
#: The folder with the source: the repository, or the installer's copy of it.
REPOSITORY = (
    Path(sys.executable).resolve().parents[1] / "simulator-source"
    if IS_INSTALLED
    else Path(__file__).resolve().parents[1]
)


def read_wsl_distribution(environ: dict[str, str]) -> str | None:
    """Read which Linux distribution was set up for the simulator.

    Parameters
    ----------
    environ : `dict` [`str`, `str`]
        The environment that names the settings folder.

    Returns
    -------
    distribution : `str` or `None`
        Its name in WSL, or `None` when the setup has not been run.
    """
    note = choice_file_path(environ).with_name(WSL_NOTE_FILE_NAME)
    try:
        # Windows PowerShell may start the file with a byte order mark.
        data = json.loads(note.read_text(encoding="utf-8-sig"))
    except OSError, ValueError:
        return None
    name = data.get("distribution") if isinstance(data, dict) else None
    return name if isinstance(name, str) and name else None


def setup_command() -> list[str]:
    """Give the command that sets the simulator up.

    Returns
    -------
    command : `list` [`str`]
        See `backend.launch_contract.SETUP_COMMAND_VARIABLE`.
    """
    script = REPOSITORY / "build" / "windows" / "setup_simulator.ps1"
    return ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)]


def start_failure_reason(status: int) -> str:
    """Say why the simulator did not start in WSL.

    Parameters
    ----------
    status : `int`
        The exit code of the WSL side.

    Returns
    -------
    reason : `str`
        Plain text for the settings page.
    """
    if status == LOCKED_EXIT_CODE:
        return "Another simulator is already running in WSL."
    if status == SETUP_EXIT_CODE:
        return "The simulator in WSL is not set up for this version. Set it up again in Settings."
    return f"The simulator did not start in WSL (exit code {status}). The backend's log says why."


class WindowsLauncher:
    """Run the backend on Windows, or the simulator in WSL.

    Parameters
    ----------
    environ : `dict` [`str`, `str`], optional
        The environment. Default: a copy of the process environment.
    port : `int`, optional
        The backend's port. Default: ``ASTROMETRICS_PORT`` or 5000.
    allow_cloud_forecast : `bool`, optional
        Whether the simulator may ask for the cloud forecast.
    ready_check : `~collections.abc.Callable`, optional
        ``ready_check(port)`` says whether the backend answers.

    Attributes
    ----------
    backend_command, offline_command : `list` [`str`]
        The programs that run the backend with the real telescope and with
        none. The reason is added to the second.
    wsl_program : `list` [`str`]
        The program that runs a command in WSL.
    """

    def __init__(
        self,
        environ: dict[str, str] | None = None,
        port: int | None = None,
        allow_cloud_forecast: bool = False,
        ready_check: Callable[[int], bool] | None = None,
    ) -> None:
        """Keep the settings; nothing starts yet."""
        self.environ = dict(os.environ if environ is None else environ)
        self.port = port or int(self.environ.get("ASTROMETRICS_PORT", "5000"))
        self.environ["ASTROMETRICS_PORT"] = str(self.port)
        if not IS_INSTALLED:
            self.environ["PYTHONPATH"] = f"{REPOSITORY}{os.pathsep}{self.environ.get('PYTHONPATH', '')}"
        self.environ[SETUP_COMMAND_VARIABLE] = json.dumps(setup_command())
        self.allow_cloud_forecast = allow_cloud_forecast
        self.ready_check = ready_check or (
            lambda port: AstrometricsApp(host="127.0.0.1", port=port).is_ready(2.0)
        )
        if IS_INSTALLED:
            self.backend_command = [str(Path(sys.executable).with_name("backend.exe"))]
            self.offline_command = [sys.executable, "--no-telescope-because"]
        else:
            self.backend_command = [sys.executable, "-u", "-m", "backend.main_backend"]
            self.offline_command = [sys.executable, "-u", "-m", "simulator.launch", "--no-telescope-because"]
        self.wsl_program = ["wsl.exe"]

    def run(self) -> int:
        """Run sessions until the backend stops for a reason but a restart.

        Returns
        -------
        status : `int`
            The exit code of the last session.
        """
        while True:
            source = read_choice(self.environ).source
            logger.info("Observatory source: %s.", source)
            status = self._run_simulated() if source == SIMULATED else self._run_real()
            if status != RESTART_EXIT_CODE:
                return status
            logger.info("The backend asked for a restart; reading the choice again.")

    def _run_real(self) -> int:
        """Run the backend as a Windows program.

        Returns
        -------
        status : `int`
            Its exit code.
        """
        missing = "" if read_wsl_distribution(self.environ) else WSL_PROGRAM
        environment = {**self.environ, LAUNCHER_VARIABLE: "1", MISSING_PROGRAMS_VARIABLE: missing}
        return subprocess.run(self.backend_command, env=environment, cwd=REPOSITORY, check=False).returncode

    def _run_simulated(self) -> int:
        """Run the simulator in WSL, or the backend with no telescope.

        Returns
        -------
        status : `int`
            The exit code of the session.
        """
        distribution = read_wsl_distribution(self.environ)
        if distribution is None:
            reason = "The simulator is not set up. You can set it up in Settings."
        else:
            answered, status = self._run_in_wsl(distribution)
            if status == RESTART_EXIT_CODE:
                # The WSL side ends this way only when the user chose Real.
                write_choice(SourceChoice(REAL), self.environ)
            if answered or status in (0, RESTART_EXIT_CODE):
                return status
            reason = start_failure_reason(status)
        logger.error("SIMULATOR FAILED (%s); the backend runs with no telescope.", reason)
        return subprocess.run(
            [*self.offline_command, reason], env=self.environ, cwd=REPOSITORY, check=False
        ).returncode

    def wsl_command(self, distribution: str) -> list[str]:
        """Give the command that runs the simulator in WSL.

        Parameters
        ----------
        distribution : `str`
            The Linux distribution's name in WSL.

        Returns
        -------
        command : `list` [`str`]
            ``--cd`` takes the Windows folder, so no path is translated here.
        """
        command = [*self.wsl_program, "--distribution", distribution, "--cd", str(REPOSITORY)]
        command += ["--exec", "bash", "simulator/run_in_wsl.sh", "--port", str(self.port)]
        return [*command, "--cloud-forecast"] if self.allow_cloud_forecast else command

    def _run_in_wsl(self, distribution: str) -> tuple[bool, int]:
        """Run one simulated session in WSL.

        Parameters
        ----------
        distribution : `str`
            The Linux distribution's name in WSL.

        Returns
        -------
        answered : `bool`
            Whether the backend in WSL ever answered. If not, the simulator
            failed to start.
        status : `int`
            The exit code.
        """
        # WSL passes on only the variables that WSLENV names.
        shared = [name for name in (self.environ.get("WSLENV"), SESSION_TOKEN_VARIABLE) if name]
        environment = {**self.environ, "WSLENV": ":".join(shared)}
        try:
            session = subprocess.Popen(
                self.wsl_command(distribution), stdin=subprocess.PIPE, env=environment, cwd=REPOSITORY
            )
        except OSError:
            logger.exception("WSL could not be started.")
            return False, 1
        answered = False
        next_check = time.monotonic()
        try:
            while True:
                try:
                    return answered, session.wait(timeout=POLL_SECONDS)
                except subprocess.TimeoutExpired:
                    pass
                if not answered and time.monotonic() >= next_check:
                    answered = self.ready_check(self.port)
                    next_check = time.monotonic() + READY_CHECK_SECONDS
        finally:
            # Closing the input tells the WSL side to stop (Ctrl+C ends here).
            if session.stdin is not None:
                session.stdin.close()
            try:
                session.wait(timeout=STOP_SECONDS)
            except subprocess.TimeoutExpired:
                session.kill()


def main(argv: list[str] | None = None) -> int:
    """Run the launcher from the command line.

    Parameters
    ----------
    argv : `list` [`str`], optional
        The command line. Default: ``sys.argv[1:]``.

    Returns
    -------
    status : `int`
        See `WindowsLauncher.run`.
    """
    parser = argparse.ArgumentParser(description="Start the backend on Windows, or the simulator in WSL.")
    parser.add_argument("--port", type=int, default=None, help="The backend's port.")
    parser.add_argument(
        "--cloud-forecast",
        action="store_true",
        help="Let the simulator ask Open-Meteo for the cloud forecast.",
    )
    parser.add_argument(
        "--no-telescope-because",
        metavar="REASON",
        help="Used by the installed launcher itself: run once with no telescope, for this reason.",
    )
    arguments = parser.parse_args(argv)
    logging.basicConfig(  # ruff: ignore[banned-api]
        level=logging.INFO, format="%(asctime)s [launcher] %(levelname)s %(message)s"
    )
    if arguments.no_telescope_because is not None:
        from simulator import launch

        backend = str(Path(sys.executable).with_name("backend.exe"))
        launcher = launch.Launcher(
            backend_command=[backend] if IS_INSTALLED else None,
            no_telescope_reason=arguments.no_telescope_because,
        )
        launch.install_signal_handlers(launcher)
        return launcher.run()
    try:
        return WindowsLauncher(port=arguments.port, allow_cloud_forecast=arguments.cloud_forecast).run()
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
