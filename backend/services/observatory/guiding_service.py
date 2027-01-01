"""Purpose: Start and stop the guide loop, and serve the guiding status.

Description: Guiding lives in the wayfinding library. A telescope with Ekos
guides through Ekos; the test telescope runs the app's own loop.
`observatory.guiding.start` and `stop` do both, and
`observatory.get_status(parts=["guiding"])` reports the samples and their
root-mean-square (RMS) error. This service passes the RPC calls on, and says
why guiding cannot be started when it cannot.
"""

import logging
from collections.abc import Callable
from typing import Any

from astrometricslib.exceptions import ConflictError
from backend.rpc_answers import LiveGuidingAnswer

logger = logging.getLogger(__name__)

ALIGNING = "The telescope is aligning. Wait until it ends."


def guiding_start_refusal(telescope: dict[str, Any], is_capturing: bool) -> str | None:
    """Say why guiding cannot be started now, from the telescope's status.

    Parameters
    ----------
    telescope : `dict`
        The fields of ``telescope:status``.
    is_capturing : `bool`
        Whether pictures are being taken by hand.

    Returns
    -------
    refusal : `str` or `None`
        Why not, or `None` when it can be started.
    """
    tracking = telescope.get("tracking_status")
    if telescope.get("connection_status") == "Disconnected":
        return "The telescope is not connected."
    # A mount that says parked takes no guide pulse, wherever it stands.
    if tracking in ("Parked", "Parked elsewhere"):
        return "The mount is parked. Unpark it first."
    if tracking in ("Slewing", "Parking"):
        return "The mount is moving. Wait until it stops."
    if telescope.get("alignment_active"):
        return ALIGNING
    if is_capturing:
        return "The telescope is taking pictures. Stop them first."
    if tracking != "Tracking":
        return "The mount is not tracking. Turn tracking on first."
    return None


class GuidingService:
    """Start and stop the library's guide loop and report guiding."""

    def __init__(self, observatory_api: Any, is_aligning: Callable[[], bool] = lambda: False) -> None:
        """Keep the observatory.

        Parameters
        ----------
        observatory_api : `Any`
            The Wayfinder's `observatory`, which guides.
        is_aligning : `~collections.abc.Callable`, optional
            Says whether the app is aligning now.
        """
        self._observatory = observatory_api
        self._is_aligning = is_aligning

    def start_guiding(self, exposure_s: float | None = None, gain: float | None = None) -> bool:
        """Start guiding, and return when the guider guides.

        Parameters
        ----------
        exposure_s : `float`, optional
            Guide exposure length in seconds. The last one when omitted.
        gain : `float`, optional
            Guide camera gain, for the test telescope only.

        Returns
        -------
        started : `bool`
            `True`. A start that cannot be done raises, with why.

        Raises
        ------
        ConflictError
            While the app aligns.

        Notes
        -----
        The library's refusals are passed on as they are, such as
        `PermissionDeniedError` in monitor mode.
        """
        if self._is_aligning():
            raise ConflictError(ALIGNING)
        self._observatory.guiding.start(exposure_s=exposure_s, gain=gain)
        logger.info("Started guiding: Exp=%ss, Gain=%s", exposure_s, gain)
        return True

    def stop_guiding(self) -> bool:
        """Stop the guide loop and wait for it to end.

        Returns
        -------
        stopped : `bool`
            `True` once guiding has stopped (including if it was not
            running).

        Notes
        -----
        In monitor mode the library raises `PermissionDeniedError` (issue
        #95, decision U4); this service lets the error through.
        """
        self._observatory.guiding.stop()
        logger.info("Stopped guiding loop")
        return True

    def capture_frame(self, exposure_s: float = 1.0, gain: float | None = None) -> bool:
        """Take one exposure with the guide camera.

        This is a single picture, not the continuous loop `start_guiding`
        runs.

        Parameters
        ----------
        exposure_s : `float`, optional
            Exposure time in seconds. Defaults to 1.0.
        gain : `float`, optional
            Guide-camera gain. `None` (default) keeps the camera's current
            gain.

        Returns
        -------
        captured : `bool`
            `True` once the camera accepted the exposure command. A refusal
            raises instead.
        """
        self._observatory.guiding.capture(exposure_s, gain=gain)
        return True

    def get_status(
        self,
    ) -> LiveGuidingAnswer | None:
        """Report the guiding going on now.

        It includes what PHD2 or KStars/Ekos measured since the last read.
        Nothing is stored here; the library stores the samples as they arrive.

        Returns
        -------
        status : `dict`
            ``is_guiding``, ``stats`` (RMS in arcseconds), ``history`` (the
            newest samples), ``exposure`` and ``gain``.
        """
        live = self._observatory.get_status(parts=["guiding"]).guiding.live
        return live.model_dump(mode="json")
