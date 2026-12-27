"""Purpose: Check the arguments of a capture run, and its dithering.

Description: `check_capture` is what `observatory.imaging.capture` checks
before any device is touched and before the job is recorded, so a refused
capture (a bad argument, or monitor mode) fails at once. Ekos takes the
pictures (`observation.execution.ekos_capture`).

Dithering means shifting the pointing slightly between exposures, so a
fixed defect of the sensor lands on a different part of the sky in each
frame and stacking removes it. `dither_pulses_ms` gives the move from the
dither size in main-camera pixels, the main camera's plate scale and the
guide rate.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from astrometricslib.exceptions import ConfigurationError, InvalidArgumentError
from astrometricslib.jobs import get_current_job
from wayfindinglib.drivers.guide_pulses import arcsec_to_pulse_ms
from wayfindinglib.models.planning.observation import DitherConfig
from wayfindinglib.models.policy.delegation import ObservatoryCapability
from wayfindinglib.models.session.capture_result import CaptureResult
from wayfindinglib.observatory.control import hardware_operations

if TYPE_CHECKING:
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = [
    "check_capture",
    "dither_pulses_ms",
    "finish_stopped",
    "resolve_dither",
]

logger = logging.getLogger(__name__)


def resolve_dither(dither: bool | DitherConfig | dict) -> DitherConfig:
    """Turn the `dither` argument into a `DitherConfig`.

    Parameters
    ----------
    dither : `bool`, `DitherConfig` or `dict`
        `True` for the default cadence (every 3 frames, 3 pixels),
        `False` for none, or a full configuration.

    Returns
    -------
    config : `DitherConfig`
        The dithering to apply.
    """
    if isinstance(dither, DitherConfig):
        return dither
    if isinstance(dither, dict):
        return DitherConfig.model_validate(dither)
    return DitherConfig(enabled=bool(dither))


def dither_pulses_ms(context: ControlContext, config: DitherConfig) -> float:
    """Return the guide pulse length that shifts the image by `config.pixels`.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the active telescope and camera.
    config : `DitherConfig`
        The dither size in main-camera pixels.

    Returns
    -------
    duration_ms : `float`
        The pulse length on each axis, in milliseconds.

    Raises
    ------
    ConfigurationError
        If no telescope and camera are active, so pixels cannot be turned
        into arcseconds.
    """
    from astrometricslib import ObservatoryConfiguration

    telescope = context.active_telescope()
    camera = context.active_camera()
    if telescope is None or camera is None:
        raise ConfigurationError(
            "Dithering needs an active telescope and camera to turn pixels into a pulse length."
        )
    plate_scale = ObservatoryConfiguration(telescope=telescope, camera=camera).plate_scale_arcsec_per_px
    return arcsec_to_pulse_ms(config.pixels * plate_scale)


def check_capture(
    context: ControlContext,
    exposure_s: float,
    count: int = 1,
    filter_name: str | None = None,
    dither: bool | DitherConfig = False,
    delay_s: float = 0.0,
) -> float:
    """Check that a capture may run, without touching a device.

    Checks the arguments, that `CAPTURE_ORCHESTRATION` is `AUTHORITATIVE`
    (and `AUTOGUIDING` when the run dithers), and that the active telescope
    and camera can size a dither.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the policy and the active equipment.
    exposure_s : `float`
        Length of each exposure, in seconds.
    count : `int`, optional
        Number of exposures.
    filter_name : `str`, optional
        Filter to turn to first. Not checked against the wheel here.
    dither : `bool` or `DitherConfig`, optional
        Dithering between exposures (see `resolve_dither`).
    delay_s : `float`, optional
        Pause between exposures, in seconds.

    Returns
    -------
    pulse_ms : `float`
        The dither pulse length, in milliseconds (0 for none).

    Raises
    ------
    InvalidArgumentError
        If `exposure_s` or `count` is not above zero, or `delay_s` is
        negative.

    Notes
    -----
    Raises `PermissionDeniedError` in monitor mode and
    `ConfigurationError` when a dither cannot be sized.
    """
    del filter_name  # the wheel checks the name when it turns
    if exposure_s <= 0:
        raise InvalidArgumentError("exposure_s must be greater than zero.")
    if count <= 0:
        raise InvalidArgumentError("count must be greater than zero.")
    if delay_s < 0:
        raise InvalidArgumentError("delay_s cannot be negative.")
    hardware_operations.require_authoritative(context, ObservatoryCapability.CAPTURE_ORCHESTRATION)
    dither_config = resolve_dither(dither)
    if not (dither_config.enabled and count > 1):
        return 0.0
    hardware_operations.require_authoritative(context, ObservatoryCapability.AUTOGUIDING)
    return dither_pulses_ms(context, dither_config)


def finish_stopped(result: CaptureResult) -> CaptureResult:
    """Mark a run as stopped and say so in the log and the job.

    Parameters
    ----------
    result : `CaptureResult`
        The run's result so far.

    Returns
    -------
    result : `CaptureResult`
        The same result, with ``stopped`` set.
    """
    result.stopped = True
    count = result.frames_captured
    message = f"Capture stopped after {count} frame{'' if count == 1 else 's'}"
    logger.info(message)
    job = get_current_job()
    if job is not None:
        job.info(message)
    return result
