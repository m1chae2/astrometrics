"""Purpose: Put on the telescope computer what this app needs there.

Description: The app sets up a new telescope computer by itself, so that it
needs hardly any step by hand. `set_up` is called at each look at the
telescope. Once for each start of the telescope computer it keeps the app's
own scripts there up to date, among them the health recorder
(``drivers/health_recorder.sh``). It then fills in what is missing:

* PHD2 and Ekos (``drivers/telescope_setup/pi_setup.py``, which runs there),
  from the equipment the app knows (`computer_setup_values`);
* the GPS driver, which must not set the clock, over INDI;
* the clock, chrony and gpsd (``drivers/telescope_setup/pi_clock.sh``), by
  itself where sudo asks no password.

What has to wait, as while PHD2 is open or before the devices are connected,
is tried again a few minutes later. Nothing is changed while a session or a
focus runs. Every item is noted once it is done, so that what you change or
remove later stays so. A failure is only logged.

`setup_command` gives the command of a step that needs your password, to run
in a terminal: access to a new telescope computer, and the clock where sudo
asks for a password.

Nothing is sent while the app may not command the telescope, as in monitor
mode; only the access step is offered then too. Nothing is installed when the
telescope computer is this computer, as with the simulator: its list of timed
jobs is your own.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shlex
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from astrometricslib.drivers import is_loopback_host
from astrometricslib.exceptions import AstrometricsError, ExternalServiceError
from wayfindinglib.drivers.ekos.dbus_client import DBusTransport, SshTransport
from wayfindinglib.drivers.stellarmate_interface import StellarMateInterface
from wayfindinglib.observatory.control import computer_setup_values, hardware_operations
from wayfindinglib.observatory.control.observing_run import RUN_CAPABILITIES

if TYPE_CHECKING:
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = ["set_up", "setup_command"]

logger = logging.getLogger(__name__)

_DRIVERS = Path(__file__).parents[2] / "drivers"
_SCRIPT_FOLDER = _DRIVERS / "telescope_setup"

# Places under the home folder of the telescope computer.
_FOLDER = ".local/share/astrometrics-setup"
_RECORDER = ".local/bin/astrometrics-health"
_SETUP = f"{_FOLDER}/pi_setup.py"
_VALUES = f"{_FOLDER}/values.json"
_NOTE = f"{_FOLDER}/filled.json"
_CLOCK = f"{_FOLDER}/pi_clock.sh"
_PHD2_START = ".local/bin/astrometrics-phd2"

_SCRIPTS = {
    _RECORDER: _DRIVERS / "health_recorder.sh",
    _SETUP: _SCRIPT_FOLDER / "pi_setup.py",
    _CLOCK: _SCRIPT_FOLDER / "pi_clock.sh",
    _PHD2_START: _SCRIPT_FOLDER / "phd2_start.sh",
}
"""The app's own programs there, kept as this app has them."""

_ACCESS_SCRIPT = _SCRIPT_FOLDER / "telescope_access.sh"
"""Lets this computer in, run in a terminal here."""

_THIS_START = Path("/proc/sys/kernel/random/boot_id")
"""Holds an id that Linux makes anew each time a computer starts."""

_WHICH_START = 'echo "start=$(cat "${HEALTH_PROC:-/proc}/sys/kernel/random/boot_id" 2>/dev/null)"'
"""Asks the telescope computer which computer and which start it is."""

_QUESTION = (
    f"{_WHICH_START}; sha256sum {' '.join(_SCRIPTS)} 2>/dev/null; "
    f'sh "$HOME/{_RECORDER}" state 2>/dev/null; true'
)
"""Asks which scripts are there, and whether the recorder runs by the clock: it
then answers with its checksum."""

_CLOCK_ITEMS = ("chrony", "gpsd")

_NO_ACCESS = ("permission denied", "host key verification failed")
"""What ssh says when this computer may not log in yet."""

_RETRY_SECONDS = 300.0
"""The pause before what had to wait is tried again."""


@dataclass
class _Progress:
    """How far one start of a telescope computer is set up."""

    next_s: float = 0.0
    """The earliest time for the next try, on the forward-only clock."""
    running: bool = False
    done: bool = False
    """Whether nothing is left to try."""
    scripts_kept: bool = False
    clock_started: bool = False


_progress: dict[tuple[str, str], _Progress] = {}
"""By the telescope computer's name and start."""

_progress_lock = threading.Lock()


def set_up(
    context: ControlContext,
    transport: DBusTransport,
    computer_start: str,
    is_busy: Callable[[], bool] = lambda: False,
) -> threading.Thread | None:
    """Set the telescope computer up, a step at a time, on a thread of its own.

    Call it as often as you like. It works when something is left to do, at
    most every few minutes for each start of the computer.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the policy, the equipment and the devices.
    transport : `DBusTransport`
        Reaches the telescope computer. Only one reached with SSH is set up.
    computer_start : `str`
        Names the present start of the telescope computer, such as the id of
        its desktop's D-Bus.
    is_busy : callable, optional
        Says whether a session or a focus is at work, which the setup must not
        get into. It may ask the telescope.

    Returns
    -------
    thread : `threading.Thread` or `None`
        The thread at work; `None` when there is nothing to do now.
    """
    if not isinstance(transport, SshTransport):
        return None
    host = transport.interface.host_alias
    if is_loopback_host(host):
        return None
    try:
        if not _may_command(context):
            return None
    except (AstrometricsError, OSError) as error:
        logger.info("The telescope computer was not set up: %s", error)
        return None
    with _progress_lock:
        progress = _progress.setdefault((host, computer_start), _Progress())
        if progress.running or progress.done or time.monotonic() < progress.next_s:
            return None
        progress.running = True
    thread = threading.Thread(
        target=_see_to,
        args=(context, transport, progress, is_busy),
        name="computer-setup",
        daemon=True,
    )
    thread.start()
    return thread


def setup_command(context: ControlContext) -> str | None:
    """Give the command of a step of the setup that needs your password.

    It asks the telescope computer, so call it only when a screen needs it.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the remote driver and the policy.

    Returns
    -------
    command : `str` or `None`
        A line for a terminal on this computer: access to a new telescope
        computer, or else the clock where sudo asks for a password. `None`
        when neither is missing, or it cannot be told.
    """
    driver = context.remote_transfer_driver
    if context.is_simulated or not isinstance(driver, StellarMateInterface):
        return None
    host = driver.host_alias
    if is_loopback_host(host):
        return None
    try:
        answer = driver.run_remote_command(_WHICH_START)
        if answer.removeprefix("start=") == _this_start():
            return None
        if not _may_command(context):
            return None
        transport = SshTransport(driver)
        if not _keep_scripts(transport):
            return None
        noted = json.loads(driver.run_remote_command(f"cat {_NOTE} 2>/dev/null; true") or "{}")
        _, missing, sudo_free = _clock_state(transport)
    except ExternalServiceError as error:
        said = str(error).lower()
        return _access_command(host) if any(mark in said for mark in _NO_ACCESS) else None
    except (AstrometricsError, OSError, ValueError) as error:
        logger.info("Whether the telescope computer's setup is complete could not be told: %s", error)
        return None
    missing = [item for item in missing if f"clock_{item}" not in noted]
    if sudo_free or not missing:
        return None
    return shlex.join(["ssh", "-t", "--", host, f"sh {_CLOCK} ask {' '.join(missing)}"])


def _access_command(host: str) -> str:
    """Give the command that lets this computer log in.

    Returns
    -------
    command : `str`
        For a shell, or on Windows for PowerShell.
    """
    if os.name != "nt":
        return shlex.join(["sh", str(_ACCESS_SCRIPT), host])
    # Windows has no ssh-copy-id. StellarMate's user is "stellarmate".
    return (
        "ssh-keygen -t ed25519; Get-Content $env:USERPROFILE\\.ssh\\id_ed25519.pub | "
        f'ssh stellarmate@{host} "mkdir -p .ssh && cat >> .ssh/authorized_keys"; '
        f'Add-Content $env:USERPROFILE\\.ssh\\config "`nHost {host}`n    User stellarmate"'
    )


def _may_command(context: ControlContext) -> bool:
    """Say whether the app may command the telescope.

    Returns
    -------
    may : `bool`
        `False` in Safe Mode and in monitor mode.
    """
    policy = context.delegation_policy()
    return all(map(policy.is_authoritative, RUN_CAPABILITIES))


def _this_start() -> str:
    """Name the present start of this computer.

    Returns
    -------
    start : `str`
        Empty where the system does not say, as on Windows.
    """
    try:
        return _THIS_START.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _see_to(
    context: ControlContext, transport: SshTransport, progress: _Progress, is_busy: Callable[[], bool]
) -> None:
    """Do what is left, and note whether anything has to wait."""
    try:
        if not progress.scripts_kept:
            if not _keep_scripts(transport):
                progress.done = True
                return
            progress.scripts_kept = True
        progress.done = not is_busy() and _fill_in(context, transport, progress, is_busy)
    except (AstrometricsError, OSError, ValueError, KeyError) as error:
        logger.info("The telescope computer was not set up completely: %s", error)
    finally:
        progress.next_s = time.monotonic() + _RETRY_SECONDS
        progress.running = False


def _keep_scripts(transport: SshTransport) -> bool:
    """Keep the app's scripts there as this app has them.

    Those missing or different are written, and the recorder is made to run
    by the clock.

    Returns
    -------
    is_telescope : `bool`
        `False` when the computer may be this one, which is left alone.
    """
    run = transport.interface.run_remote_command
    answer = run(_QUESTION).splitlines() or [""]
    there = answer[0].removeprefix("start=").strip()
    # A name alone does not tell: this computer has other names too.
    if not there or there == _this_start():
        logger.debug("The telescope computer may be this computer, so nothing is installed on it.")
        return False
    checksums: dict[str, str] = {}
    scheduled = set()
    for words in map(str.split, answer[1:]):
        if len(words) == 2:
            checksums[words[1]] = words[0]
        elif len(words) == 1:
            scheduled.add(words[0])
    texts = {place: source.read_text(encoding="utf-8") for place, source in _SCRIPTS.items()}
    wanted = {place: hashlib.sha256(text.encode()).hexdigest() for place, text in texts.items()}
    differing = {place: text for place, text in texts.items() if checksums.get(place) != wanted[place]}
    if differing:
        transport.write_files(differing)
    if wanted[_RECORDER] not in scheduled:
        # Its own words say what went wrong, so it is not an SSH failure.
        said = run(f'sh "$HOME/{_RECORDER}" install 2>&1; true')
        logger.info("Health recorder on the telescope computer: %s", said)
    return True


def _ask(transport: SshTransport, *words: str) -> dict[str, Any]:
    """Run ``pi_setup.py`` on the telescope computer.

    Returns
    -------
    answer : `dict`
        What it says.

    Raises
    ------
    ValueError
        If it does not answer as it should.
    """
    command = shlex.join(["python3", _SETUP, *words])
    said = transport.interface.run_remote_command(f"{command} 2>&1; true")
    try:
        return json.loads(said.splitlines()[-1])
    except (IndexError, ValueError) as error:
        raise ValueError(f"The setup on the telescope computer said: {said}") from error


def _fill_in(
    context: ControlContext, transport: SshTransport, progress: _Progress, is_busy: Callable[[], bool]
) -> bool:
    """Fill in what is missing and can be now.

    Returns
    -------
    is_done : `bool`
        `False` when something has to be tried again.
    """
    status = _ask(transport, "status")
    values = computer_setup_values.values(context, status)
    if values != status.get("values"):
        transport.write_files({_VALUES: json.dumps(values, indent=1, sort_keys=True)})
    items: Mapping[str, str] = _ask(transport, "apply")["items"]
    filled = [name for name, state in items.items() if state == "filled"]
    if filled:
        logger.info("Filled in on the telescope computer: %s", ", ".join(filled))
    waiting = {name: state for name, state in items.items() if state.startswith("waiting")}
    if waiting:
        logger.debug("Still to fill in on the telescope computer: %s", waiting)
    noted = set(status["noted"])
    is_gps_done = _leave_clock_to_the_computer(context, transport, noted)
    is_clock_done = _set_up_clock(transport, progress, noted, is_busy)
    return is_gps_done and is_clock_done and not waiting


def _is_connected(properties: Mapping[str, Any]) -> bool:
    """Say whether an INDI device's settings show it connected.

    Returns
    -------
    is_connected : `bool`
        Whether its connect switch is on.
    """
    return ((properties.get("CONNECTION") or {}).get("elements") or {}).get("CONNECT") == "On"


def _leave_clock_to_the_computer(context: ControlContext, transport: SshTransport, noted: set[str]) -> bool:
    """Stop the INDI GPS driver from setting the computer's clock, once.

    With it on, the driver turns internet time off and asks for a password.

    Returns
    -------
    is_done : `bool`
        `False` while the devices are not connected yet.
    """
    diagnostics = context.indi_diagnostics
    if "gps_driver" in noted or diagnostics is None:
        return True
    devices = {name: diagnostics.get_properties(name) for name in diagnostics.get_devices()}
    if not any(map(_is_connected, devices.values())):
        return False
    for name, properties in devices.items():
        switch = properties.get("SYSTEM_TIME_UPDATE")
        if switch is None or not _is_connected(properties):
            continue
        if switch["elements"].get("UPDATE_NEVER") != "On":
            hardware_operations.set_device_property(context, name, "SYSTEM_TIME_UPDATE", "On", "UPDATE_NEVER")
            hardware_operations.set_device_property(context, name, "CONFIG_PROCESS", "On", "CONFIG_SAVE")
            logger.info("The GPS driver %s no longer sets the clock.", name)
        _ask(transport, "note", "gps_driver")
    return True


def _clock_state(transport: SshTransport) -> tuple[list[str], list[str], bool]:
    """Ask what the clock is missing, and whether sudo asks for a password.

    Returns
    -------
    present, missing : `list` [`str`]
        ``chrony`` and ``gpsd``.
    sudo_free : `bool`
        Whether sudo runs without a password.
    """
    said = transport.interface.run_remote_command(
        f"sh {_CLOCK} check; sudo -n true 2>/dev/null && echo sudo-free; true"
    ).splitlines()
    present = [item for item in _CLOCK_ITEMS if f"present {item}" in said]
    missing = [item for item in _CLOCK_ITEMS if f"missing {item}" in said]
    return present, missing, "sudo-free" in said


def _set_up_clock(
    transport: SshTransport, progress: _Progress, noted: set[str], is_busy: Callable[[], bool]
) -> bool:
    """Set up chrony and gpsd where they are missing and sudo asks nothing.

    Returns
    -------
    is_done : `bool`
        `False` while it runs or could not start yet. `True` also when only you
        can do it, with your password.
    """
    if all(f"clock_{item}" in noted for item in _CLOCK_ITEMS):
        return True
    present, missing, sudo_free = _clock_state(transport)
    found = [f"clock_{item}" for item in present if f"clock_{item}" not in noted]
    if found:
        _ask(transport, "note", *found)
    missing = [item for item in missing if f"clock_{item}" not in noted]
    if not missing or not sudo_free:
        return True
    if not progress.clock_started and not is_busy():
        progress.clock_started = True
        # It may install programs, which takes longer than a command may.
        transport.run_detached(_CLOCK, "auto", *missing)
        logger.info("Setting up the clock of the telescope computer: %s", ", ".join(missing))
    return False
