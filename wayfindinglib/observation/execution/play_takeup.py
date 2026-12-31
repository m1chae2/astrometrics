"""Purpose: Have the play of the mount's RA gears taken up.

Description: A mount with play in its right ascension gears stands still for a
while after it moved east (`drivers.ekos.play_files` says why and how). For a
night, a script on the telescope computer takes the play up each time guiding
starts. It runs with this computer switched off, and ends with the night. The
app's own centering has the same script take it up once, after its last slew,
and then takes one more picture to see that the telescope did not move.

Nothing happens unless the setting `MOUNT_RA_PLAY_ARCMIN` holds the play of
the mount.
"""

from __future__ import annotations

import logging
import time
import uuid
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from astrometricslib.exceptions import AstrometricsError
from astrometricslib.parameters import (
    EquipmentKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
    resolve_parameter,
)
from wayfindinglib.drivers.ekos import play_files
from wayfindinglib.drivers.indi.motion_gate import HORIZON_MARGIN_DEG
from wayfindinglib.observation.execution import night_darks
from wayfindinglib.observation.planning.target_rise import lowest_altitude_deg

if TYPE_CHECKING:
    from wayfindinglib.drivers.ekos.dbus_client import DBusTransport
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = ["MOUNT_RA_PLAY_ARCMIN", "CenteringTakeUp", "watch_night"]

logger = logging.getLogger(__name__)

MOUNT_RA_PLAY_ARCMIN = TunedParameter(
    name="wayfinding.mount_ra_play_arcmin",
    default=0.0,
    unit="arcmin",
    description=(
        "Play of the mount's right ascension gears, taken up when guiding starts and after centering. "
        "0 takes up nothing."
    ),
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.PROCESSING_SETTING,
    equipment=frozenset({EquipmentKind.MOUNT}),
    config_key=("Wayfinding.Control", "mount_ra_play_arcmin"),
)
"""The play of the mount's right ascension gears, in arcminutes.

It depends on the mount, and changes when the mount is repaired. 0 (the
default) takes up nothing. A value larger than the true play moves the
telescope by the rest, which its reported position does not show."""

_MOST_ARCMIN = 60.0
"""Never more than 1 degree is taken up, whatever the setting says."""

_ALTITUDE_MARGIN_DEG = 2.0
"""How far above the altitude limit the telescope must be for a take-up."""

_READY_SECONDS = 15.0
"""The longest wait for the script to have the mount's step count, before the
first slew. It takes about 4; after this, nothing is taken up."""

_DONE_SECONDS = 45.0
"""The longest wait for the outcome of the take-up after a centering. It can
wait 30 seconds for a slew to end, and the take-up takes about 4."""

_POLL_SECONDS = 0.5


def watch_night(context: ControlContext, transport: DBusTransport, send_id: str) -> None:
    """Have the play taken up at each start of guiding of a send's night.

    Call it before the night starts. A failure is only logged: the night then
    runs as it would without the setting.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the settings and the telescope.
    transport : `DBusTransport`
        Reaches the telescope computer.
    send_id : `str`
        The send whose night it is.
    """
    play = _play_arcmin(context)
    if not play:
        return
    try:
        script = _install(context, transport)
        transport.run_detached(script, "watch", *_arguments(context, play), send_id)
    except (AstrometricsError, OSError) as error:
        logger.warning("The mount's play will not be taken up tonight: %s", error)


class CenteringTakeUp:
    """The take-up of one centering: it starts before the first slew."""

    def __init__(self, transport: DBusTransport, script: str, play_arcmin: float) -> None:
        """Keep what the running script is told."""
        self.transport = transport
        self.script = script
        self.limit_arcsec = play_arcmin * 60.0 / 3.0
        """A picture this far off after the take-up shows that it went
        wrong: a third of the play."""
        self.token = uuid.uuid4().hex

    @classmethod
    def start(cls, context: ControlContext, transport: DBusTransport) -> CenteringTakeUp | None:
        """Start the script that follows the slews of a centering.

        It returns once the script has the mount's step count, so that no slew
        is missed.

        Returns
        -------
        take_up : `CenteringTakeUp` or `None`
            `None` when no play is set, or the script cannot be started or
            does not listen in time, which is logged.
        """
        play = _play_arcmin(context)
        if not play:
            return None
        try:
            script = _install(context, transport)
            take_up = cls(transport, script, play)
            transport.run_detached(script, "center", *_arguments(context, play), take_up.token)
        except (AstrometricsError, OSError) as error:
            logger.warning("The mount's play will not be taken up: %s", error)
            return None
        if take_up._answer(play_files.READY_NAME, _READY_SECONDS) is None:
            logger.warning("The mount's play will not be taken up: the telescope computer is not listening.")
            take_up.end()
            return None
        return take_up

    def take_up(self) -> bool:
        """Ask for the take-up, and wait until it is done.

        Returns
        -------
        was_taken : `bool`
            `True` when the motor turned. `False` when there was nothing to
            take up, it was not allowed, or the telescope did not say.
        """
        self._tell(self.token)
        words = self._answer(play_files.DONE_NAME, _DONE_SECONDS)
        if words is None:
            logger.warning("The take-up of the mount's play did not report back.")
            return False
        logger.info("Take-up of the mount's play after centering: %s", " ".join(words))
        return words[:1] == ["taken"]

    def _answer(self, name: str, seconds: float) -> list[str] | None:
        """Wait for the script to write one of its files for this centering.

        Returns
        -------
        words : `list` [`str`] or `None`
            Those after the token, or `None` when it did not come.
        """
        path = str(PurePosixPath(self.script).with_name(name))
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                words = self.transport.read_file(path).split()
            except AstrometricsError, OSError:
                words = []
            if words[:1] == [self.token]:
                return words[1:]
            time.sleep(_POLL_SECONDS)
        return None

    def end(self) -> None:
        """End the script, if it still waits."""
        self._tell(f"end {self.token}")

    def give_up(self, reason: str) -> None:
        """Take nothing up any more tonight, and log why."""
        logger.warning("No more take-ups of the mount's play tonight: %s.", reason)
        try:
            self.transport.run_detached(self.script, "off", reason)
        except (AstrometricsError, OSError) as error:
            logger.warning("The telescope computer did not note it: %s", error)

    def _tell(self, words: str) -> None:
        """Write what the script waits for; a failure is only logged."""
        path = str(PurePosixPath(self.script).with_name(play_files.GO_NAME))
        try:
            self.transport.write_files({path: words})
        except (AstrometricsError, OSError) as error:
            logger.info("The script for the mount's play could not be told: %s", error)


def _play_arcmin(context: ControlContext) -> float:
    """Give the play to take up, within its limits.

    Returns
    -------
    play_arcmin : `float`
        0 when none is set.
    """
    value = resolve_parameter(MOUNT_RA_PLAY_ARCMIN, configuration=context.config).value
    return min(max(float(value), 0.0), _MOST_ARCMIN)


def _install(context: ControlContext, transport: DBusTransport) -> str:
    """Put the script on the telescope computer.

    Returns
    -------
    script : `str`
        Its path.
    """
    files = play_files.write_take_up_script(night_darks.darks_folder(context))
    transport.write_files(files)
    return next(iter(files))


def _arguments(context: ControlContext, play_arcmin: float) -> list[str]:
    """Give what the script needs: the play, the floor and the INDI port.

    Returns
    -------
    arguments : `list` [`str`]
        In the script's order.
    """
    horizon = float(resolve_parameter(HORIZON_MARGIN_DEG).value)
    floor = max(lowest_altitude_deg((), context.active_telescope()), horizon)
    return [f"{play_arcmin:g}", f"{floor + _ALTITUDE_MARGIN_DEG:g}", str(context.config.get_indi_port())]
