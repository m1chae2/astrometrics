"""Purpose: Put on the telescope computer what this app needs there.

Description: The app sets up the telescope computer by itself, so that a new
one needs no steps by hand. Today that is the health recorder
(``drivers/health_recorder.sh``). Once a minute it notes the supply voltage,
the energy used and the processor's temperature, and
`observatory.performance.nights.computer_health` reads what it noted.

`set_up` works once for each start of the telescope computer, on a thread of
its own, so that no connection and no session waits for it. It first asks one
question: is the recorder there, the same as this app's, and run by the clock?
Only when not, it writes the file and has it install itself. A failure is only
logged.

Nothing is sent while the app may not command the telescope, as in monitor
mode. Nothing is installed when the telescope computer is this computer, as
with the simulator: its list of timed jobs is your own.
"""

from __future__ import annotations

import hashlib
import logging
import threading
from pathlib import Path
from typing import TYPE_CHECKING

from astrometricslib.drivers import is_loopback_host
from astrometricslib.exceptions import AstrometricsError
from wayfindinglib.drivers.ekos.dbus_client import DBusTransport, SshTransport
from wayfindinglib.observatory.control.observing_run import RUN_CAPABILITIES

if TYPE_CHECKING:
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = ["set_up"]

logger = logging.getLogger(__name__)

_RECORDER = Path(__file__).parents[2] / "drivers" / "health_recorder.sh"
"""The health recorder, as it comes with the app."""

_PLACE = ".local/bin/astrometrics-health"
"""Where the recorder is kept, under the home folder of the telescope
computer."""

_THIS_START = Path("/proc/sys/kernel/random/boot_id")
"""Holds an id that Linux makes anew each time a computer starts."""

_QUESTION = (
    'echo "start=$(cat "${HEALTH_PROC:-/proc}/sys/kernel/random/boot_id" 2>/dev/null)"; '
    f'sh "$HOME/{_PLACE}" state 2>/dev/null; true'
)
"""Asks the telescope computer which computer it is, and which recorder runs
there. A recorder that runs by the clock answers with its checksum."""

_seen_to: set[tuple[str, str]] = set()
"""The telescope computers, by name and start, that were seen to."""

_seen_lock = threading.Lock()


def set_up(context: ControlContext, transport: DBusTransport, computer_start: str) -> threading.Thread | None:
    """Put the health recorder on the telescope computer, or update it.

    Call it as often as you like: it works once for each start of the computer
    that this app sees.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the delegation policy.
    transport : `DBusTransport`
        Reaches the telescope computer. Only one reached with SSH is set up.
    computer_start : `str`
        Names the present start of the telescope computer, such as the id of
        its desktop's D-Bus.

    Returns
    -------
    thread : `threading.Thread` or `None`
        The thread at work; `None` when there is nothing to do.
    """
    if not isinstance(transport, SshTransport):
        return None
    host = transport.interface.host_alias
    if is_loopback_host(host):
        return None
    try:
        policy = context.delegation_policy()
        if not all(map(policy.is_authoritative, RUN_CAPABILITIES)):
            return None
    except (AstrometricsError, OSError) as error:
        logger.info("The telescope computer was not set up: %s", error)
        return None
    with _seen_lock:
        if (host, computer_start) in _seen_to:
            return None
        _seen_to.add((host, computer_start))
    thread = threading.Thread(target=_keep_recorder, args=(transport,), name="computer-setup", daemon=True)
    thread.start()
    return thread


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


def _keep_recorder(transport: SshTransport) -> None:
    """Install the recorder where it is missing or differs.

    Parameters
    ----------
    transport : `SshTransport`
        Reaches the telescope computer.
    """
    run = transport.interface.run_remote_command
    try:
        text = _RECORDER.read_text(encoding="utf-8")
        answer = run(_QUESTION).splitlines() or [""]
        there = answer[0].removeprefix("start=").strip()
        # A name alone does not tell: this computer has other names too.
        if not there or there == _this_start():
            logger.debug("The telescope computer may be this computer, so nothing is installed on it.")
            return
        if hashlib.sha256(text.encode()).hexdigest() in answer[1:]:
            return
        transport.write_files({_PLACE: text})
        # Its own words say what went wrong, so it is not an SSH failure.
        said = run(f'sh "$HOME/{_PLACE}" install 2>&1; true')
        logger.info("Health recorder on the telescope computer: %s", said)
    except (AstrometricsError, OSError) as error:
        logger.info("The health recorder was not installed on the telescope computer: %s", error)
