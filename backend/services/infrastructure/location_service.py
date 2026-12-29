"""Purpose: Find where the observatory is, when the user asks in Settings.

Description: The one source is this computer's own location service
(GeoClue 2). Nothing is stored here; the user saves what was found. The values
are never logged and are in no error message. In a launch that sends nothing
off this computer (the simulator), the service is not asked, because it may
use an online service.
"""

import json
import logging
import subprocess  # ruff: ignore[suspicious-subprocess-import]
from collections.abc import Callable
from pathlib import Path
from typing import Any

from astrometricslib.drivers import network_is_offline
from backend.rpc_answers import CanLocate, Located

logger = logging.getLogger(__name__)

DESKTOP_ID = "io.github.m1chae2.Astrometrics"
"""The app's desktop id, which the system's location settings go by."""

ASK_SECONDS = 15.0
"""The longest wait for the computer's position."""

WORST_ACCURACY_M = 5000.0
"""A position that is less exact is no use: the mount's check allows 0.1
degrees."""

_SYSTEM_PYTHON = "/usr/bin/python3"
_ASK_SCRIPT = Path(__file__).with_name("geoclue_ask.py")


def run_geoclue(*arguments: str) -> dict[str, Any]:
    """Run the GeoClue question in the system's Python.

    Returns
    -------
    answer : `dict`
        What it printed; empty when it could not run.
    """
    try:
        done = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
            [_SYSTEM_PYTHON, "-I", str(_ASK_SCRIPT), *arguments],
            capture_output=True,
            text=True,
            timeout=ASK_SECONDS + 10.0,
            check=False,
        )
        answer = json.loads(done.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        # Only the kind of error: the output could hold the position.
        logger.debug("The computer's location service could not be asked (%s).", type(error).__name__)
        return {}
    return answer if isinstance(answer, dict) else {}


class LocationService:
    """Find the observatory's position with the computer's location service."""

    def __init__(
        self,
        ask_computer: Callable[..., dict[str, Any]] = run_geoclue,
        is_offline: Callable[[], bool] = network_is_offline,
    ) -> None:
        """Keep the source.

        Parameters
        ----------
        ask_computer : `~collections.abc.Callable`, optional
            Runs a question of the computer's location service.
        is_offline : `~collections.abc.Callable`, optional
            Says whether nothing may be sent off this computer.
        """
        self._ask_computer = ask_computer
        self._is_offline = is_offline

    def is_available(self) -> CanLocate:
        """Say whether a position can be asked for, and if not, why.

        It asks for no position. It only looks whether the computer has the
        service at all, which sends nothing off the computer.

        Returns
        -------
        result : `dict`
            ``available``, and ``reason``: `None` when available,
            ``"no_service"`` when the computer has no location service, or
            ``"offline"`` when it has one that this launch (the simulator)
            does not ask.
        """
        if not self._ask_computer("check").get("available"):
            return {"available": False, "reason": "no_service"}
        if self._is_offline():
            return {"available": False, "reason": "offline"}
        return {"available": True, "reason": None}

    def locate(self) -> Located:
        """Find the position now.

        Returns
        -------
        result : `dict`
            ``{"found": False}``, or ``found`` with ``latitude``,
            ``longitude`` and, when known, ``elevation``.
        """
        if self._is_offline():
            return {"found": False}
        answer = self._ask_computer("ask", DESKTOP_ID, str(ASK_SECONDS))
        accuracy = answer.get("accuracy_m")
        if not isinstance(accuracy, int | float) or not accuracy <= WORST_ACCURACY_M:
            return {"found": False}
        found: Located = {"found": True}
        if "latitude" in answer and "longitude" in answer:
            found["latitude"], found["longitude"] = answer["latitude"], answer["longitude"]
        if "elevation" in answer:
            found["elevation"] = answer["elevation"]
        return found
