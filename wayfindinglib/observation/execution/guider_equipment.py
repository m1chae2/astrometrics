"""Purpose: Have PHD2, the guiding program, connect its camera and mount.

Description: PHD2 drops its camera and mount whenever one of them goes away,
and does not take them back by itself. The connect after a switch-on and after
a device's Connect (`ekos_auto_connect`) and the start of a night
(`ekos_session`) ask it here. Connecting starts no exposure and no guiding.
"""

from __future__ import annotations

import logging
import time
from functools import partial
from typing import TYPE_CHECKING

from astrometricslib.exceptions import AstrometricsError, HardwareError
from wayfindinglib.models.policy.delegation import ObservatoryCapability
from wayfindinglib.observation.execution.night_reading import reach_guider

if TYPE_CHECKING:
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = ["CONNECT_WAIT_SECONDS", "connect_for_night", "has_equipment", "is_connected"]

logger = logging.getLogger(__name__)

CONNECT_WAIT_SECONDS = 15.0
"""The longest wait for PHD2 to connect its equipment while someone waits for a
button, so it is far shorter than PHD2's own limit."""

_REFUSED_AT_START = (
    "PHD2 did not connect to the guide camera and the mount, so nothing was started. "
    "Check PHD2 on the telescope computer, then press Start again."
)


_STOP_CAPTURE_S = 20.0
"""Longest wait for PHD2 to stop: a guide exposure and its correction."""

_STOP_POLL_S = 0.5
"""Time between two looks."""


def is_connected(context: ControlContext, *, connect: bool, timeout_s: float | None = None) -> bool:
    """Say whether PHD2 has its camera and mount, and connect them if asked.

    PHD2 starts no exposure when it connects them. Capture that runs without
    them is stopped first.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the guider.
    connect : `bool`
        Whether to connect them when they are not.
    timeout_s : `float`, optional
        The longest wait for PHD2 to connect them; its usual limit when
        omitted.

    Returns
    -------
    is_connected : `bool`
        `True` also when the telescope does not guide with PHD2.

    Raises
    ------
    AstrometricsError
        When PHD2 does not answer or does not connect.

    Notes
    -----
    Raises `OSError` when PHD2 does not take the connection.
    """
    guider = reach_guider(context)
    if guider is None:
        return True
    with guider:
        if guider.get_connected():
            return True
        if not connect:
            return False
        connect_it = (
            partial(guider.set_connected, True)
            if timeout_s is None
            else partial(guider.set_connected, True, timeout_seconds=timeout_s)
        )
        try:
            connect_it()
        except AstrometricsError:
            if guider.get_app_state() == "Stopped":
                raise
            # PHD2 connects nothing while it takes pictures, and with its
            # mount or camera gone those show nothing. Ekos starts it again.
            guider.stop_capture()
            # It answers at once, but stops only after the exposure under way.
            deadline = time.monotonic() + _STOP_CAPTURE_S
            while guider.get_app_state() != "Stopped" and time.monotonic() < deadline:
                time.sleep(_STOP_POLL_S)
            connect_it()
        return True


def has_equipment(context: ControlContext) -> bool:
    """Ask PHD2 whether its camera and mount are connected.

    Returns
    -------
    has_equipment : `bool`
        `False` also when it does not answer.
    """
    try:
        return is_connected(context, connect=False)
    except (AstrometricsError, OSError) as error:
        logger.debug("PHD2 did not say whether it has its equipment: %s", error)
        return False


def connect_for_night(context: ControlContext) -> None:
    """Connect PHD2's camera and mount before a night that guides.

    Nothing is sent while the app may not command the guider. A PHD2 that
    cannot be reached, or does not answer, is left alone: that is a status, and
    Ekos speaks to it when the night guides.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the policy and the guider.

    Raises
    ------
    HardwareError
        If PHD2 answers, has not connected them and does not connect them.
    """
    if not context.delegation_policy().is_authoritative(ObservatoryCapability.AUTOGUIDING):
        return
    try:
        if is_connected(context, connect=False):
            return
    except (AstrometricsError, OSError) as error:
        logger.info("PHD2 did not say whether it has its equipment: %s", error)
        return
    try:
        is_connected(context, connect=True, timeout_s=CONNECT_WAIT_SECONDS)
    except (AstrometricsError, OSError) as error:
        # Ekos may connect PHD2 at the same moment, so a refusal counts only
        # when its equipment is still off.
        if not has_equipment(context):
            logger.info("PHD2 did not connect its equipment: %s", error)
            raise HardwareError(_REFUSED_AT_START) from error
    logger.info("PHD2 has its camera and mount.")
