"""Purpose: Center the mount on a sky position by plate solving.

Description: `center_on` is the work behind
``observatory.mount.slew(destination, center=True)``. A slew alone lands
near the target but not on it, because the mount's own idea of where it
points is off by some arcminutes. Centering closes that gap in a loop:

1. wait for the mount to settle, then take a short exposure (its length is
   worked out from the equipment's measurements, see `centering_exposure`);
2. plate-solve the frame, which reads where the image really points
   from the star pattern;
3. compare that with where the mount was sent
   (`compute_pointing_correction`);
4. stop if the error is within the tolerance; otherwise tell the mount
   where it really points (a sync) and slew to the target again.

Each iteration is recorded as an alignment attempt in the log database,
so `observatory.performance` can show it. A call to
`observatory.mount.stop` stops the loop before its next step.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from astrometricslib import SkyPosition
from astrometricslib.exceptions import (
    AstrometricsError,
    HardwareError,
    InvalidArgumentError,
    PlateSolveFailedError,
)
from wayfindinglib.drivers.request_time import keeps_request_time
from wayfindinglib.models.session.correction_result import PointingCorrection
from wayfindinglib.observatory.control import hardware_operations
from wayfindinglib.observatory.control.centering_exposure import choose_centering_exposure
from wayfindinglib.observatory.control.imaging_capture import READOUT_SECONDS
from wayfindinglib.observatory.control.pointing_correction import compute_pointing_correction

if TYPE_CHECKING:
    from astrometricslib import StellarObject, Target
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = ["SETTLE_SECONDS", "center_on", "slew_to"]

logger = logging.getLogger(__name__)

IMAGE_WAIT_SECONDS = 15.0
"""Extra time to wait for a centering frame to arrive after the exposure
and readout, in seconds. The frame may cross a slow Wi-Fi link."""

HAND_OVER_SECONDS = 2.0
"""How soon after a slew a call to center on the same place belongs to it."""

CONTINUE_SECONDS = 60.0
"""How long after a slew a centering loop for the same place continues it."""

SETTLE_SECONDS = 1.5
"""Wait after the mount says its slew is done, before the centering frame, so
the mount is still."""


def _centering_image_path(context: ControlContext) -> Path:
    """Return where the latest centering frame is written.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the storage layer, which knows the library folder.

    Returns
    -------
    path : `pathlib.Path`
        ``centering/latest.fits`` inside the wayfinding library's folder.
    """
    folder = context.butler.library_path / "centering"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "latest.fits"


def _capture_frame(context: ControlContext, exposure_s: float) -> Path | None:
    """Take one centering frame and write it to disk.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the main camera and the configuration.
    exposure_s : `float`
        Exposure length.

    Returns
    -------
    path : `pathlib.Path` or `None`
        The written FITS file, or `None` if the camera sent no frame.
    """
    camera = context.camera_driver
    hardware_operations._run_sync(camera.set_image_reception(True))
    try:
        if not hardware_operations.capture_image(context, exposure_s):
            return None
        data = hardware_operations._run_sync(
            camera.wait_for_new_image(exposure_s + READOUT_SECONDS + IMAGE_WAIT_SECONDS)
        )
    finally:
        hardware_operations._run_sync(camera.set_image_reception(False))
    if not data:
        return None
    path = _centering_image_path(context)
    path.write_bytes(bytes(data))
    return path


def _solve(context: ControlContext, path: Path) -> tuple[float, float]:
    """Plate-solve one frame and return the sky position at its center.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the science library that solves the frame.
    path : `pathlib.Path`
        The FITS file.

    Returns
    -------
    ra_deg, dec_deg : `float`
        The center of the frame.

    Raises
    ------
    PlateSolveFailedError
        If the star pattern could not be matched.
    """
    solution = context.astrometrics.processing.astrometry.solve(str(path))
    if solution is None:
        raise PlateSolveFailedError(f"No plate solution for {path.name}.")
    return solution.ra_deg, solution.dec_deg


def _record(
    context: ControlContext,
    status: str,
    correction: PointingCorrection | None,
    target_name: str | None,
) -> None:
    """Record one centering iteration as an alignment attempt.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the log database.
    status : `str`
        ``"aligned"``, ``"warning"`` or ``"failed"``.
    correction : `PointingCorrection` or `None`
        The measured pointing error, or `None` when the iteration failed
        before a solve.
    target_name : `str` or `None`
        The target the mount was sent to.
    """
    attempt: dict[str, Any] = {"status": status, "timestamp": time.time(), "target_name": target_name}
    if correction is not None:
        attempt.update({
            # The measured offset runs from the commanded position to the
            # solved one, the opposite of the correction that closes it.
            "delta_ra_arcsec": -correction.correction_ra_arcsec,
            "delta_dec_arcsec": -correction.correction_dec_arcsec,
            "pointing_error_arcsec": correction.pointing_error_arcsec,
            "ra": correction.solved_ra_deg,
            "dec": correction.solved_dec_deg,
            "force_record": True,
        })
    context.records.record_alignment_attempt(attempt)


def _continues_plain_slew(context: ControlContext, position: SkyPosition) -> bool:
    """Say whether the mount was just sent to this position.

    The app first slews, so the user sees a refusal at once, and then centers
    in the background. The second call need not send the same slew again.

    Parameters
    ----------
    context : `ControlContext`
        Knows the last slew.
    position : `SkyPosition`
        Where centering is asked for.

    Returns
    -------
    continues : `bool`
        `False` when the mount got any other command since, such as a stop.
    """
    if context.last_plain_slew is None:
        return False
    slewed_to, commands, at, _stops = context.last_plain_slew
    return (
        slewed_to == position
        and commands == context.mount_commands
        and time.monotonic() - at <= CONTINUE_SECONDS
    )


def _stops_before(context: ControlContext, position: SkyPosition) -> int:
    """Return the count of stops that a centering loop starts from.

    Parameters
    ----------
    context : `ControlContext`
        Knows the count and the last slew.
    position : `SkyPosition`
        Where centering is asked for.

    Returns
    -------
    count : `int`
        The count now. Right after a slew to the same place it is the count
        before that slew, so a stop between the two calls ends both.
    """
    if context.last_plain_slew is not None:
        slewed_to, _commands, at, stops = context.last_plain_slew
        if slewed_to == position and time.monotonic() - at <= HAND_OVER_SECONDS:
            return stops
    return context.motion_stop.count


_TRACK_MODES = {"sun": "SOLAR", "moon": "LUNAR"}
"""The bodies that mounts have a speed of their own for."""


def center_on(
    context: ControlContext,
    position: SkyPosition,
    tolerance_arcsec: float | None = None,
    max_iterations: int | None = None,
    target_name: str | None = None,
    exposure_s: float | None = None,
    stops_before: int | None = None,
    *,
    solar_filter: bool = False,
    track_mode: str = "SIDEREAL",
) -> bool:
    """Slew to `position` and refine the pointing until it is centered.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the drivers, the correction settings and the log
        database.
    position : `SkyPosition`
        Where to point.
    tolerance_arcsec : `float`, optional
        Largest pointing error that counts as centered. The correction
        settings' ``alignment_convergence_tolerance_arcsec`` when omitted.
    max_iterations : `int`, optional
        Most capture-and-solve rounds. The correction settings'
        ``alignment_iteration_limit`` when omitted.
    target_name : `str`, optional
        Name stored with each recorded attempt.
    exposure_s : `float`, optional
        Exposure length of each centering frame. When omitted, and with
        ``alignment_exposure_from_equipment`` on (the default), it is chosen
        once, before the first frame, by `choose_centering_exposure`: the
        shortest exposure expected to show enough stars for Siril's plate
        solver, or the ``alignment_exposure_s`` setting when an input is
        missing. With the switch off it is the ``alignment_exposure_s``
        setting.
    stops_before : `int`, optional
        The count of stops to start from. A stop after it ends the loop. The
        count now when omitted.
    solar_filter, track_mode : `bool`, `str`, optional
        For each slew, as for `hardware_operations.slew`.

    Returns
    -------
    centered : `bool`
        `True` once a solve is within the tolerance; `False` if the
        iterations ran out or `observatory.mount.stop` stopped the loop.
    """
    config = context.correction_config
    if tolerance_arcsec is not None:
        config = config.model_copy(update={"alignment_convergence_tolerance_arcsec": tolerance_arcsec})
    iterations = max_iterations if max_iterations is not None else config.alignment_iteration_limit
    if stops_before is None:
        stops_before = context.motion_stop.count
    if exposure_s is None and config.alignment_exposure_from_equipment:
        choice = choose_centering_exposure(context, position)
        exposure_s = choice.exposure_s
        logger.info("Centering exposure %.1f s (%s): %s", exposure_s, choice.source, choice.reason)
    elif exposure_s is None:
        exposure_s = config.alignment_exposure_s
        logger.info("Centering exposure %.1f s (the alignment_exposure_s setting)", exposure_s)
    if context.motion_stop.is_set(stops_before):
        logger.info("Centering stopped before its first slew")
        return False
    if not _continues_plain_slew(context, position):
        hardware_operations.slew(context, position, solar_filter=solar_filter, track_mode=track_mode)
    for iteration in range(1, iterations + 1):
        hardware_operations.wait_for_slew_end(context, stops_before=stops_before)
        time.sleep(SETTLE_SECONDS)
        if context.motion_stop.is_set(stops_before):
            logger.info("Centering stopped before iteration %s", iteration)
            return False
        path = _capture_frame(context, exposure_s)
        if path is None:
            logger.warning("Centering iteration %s: the camera sent no frame", iteration)
            _record(context, "failed", None, target_name)
            continue
        try:
            solved_ra_deg, solved_dec_deg = _solve(context, path)
        except (AstrometricsError, OSError) as error:
            logger.warning("Centering iteration %s: plate solve failed: %s", iteration, error)
            _record(context, "failed", None, target_name)
            continue
        correction = compute_pointing_correction(
            f"centering-{iteration}",
            position.ra_deg,
            position.dec_deg,
            solved_ra_deg,
            solved_dec_deg,
            iteration,
            config,
            latitude_deg=context.observer_latitude_deg(),
            longitude_deg=context.observer_longitude_deg(),
            timestamp=time.time(),
        )
        _record(context, "aligned" if correction.converged else "warning", correction, target_name)
        logger.info(
            "Centering iteration %s: pointing error %.1f arcsec", iteration, correction.pointing_error_arcsec
        )
        if correction.converged:
            return True
        if context.motion_stop.is_set(stops_before):
            return False
        hardware_operations.sync_mount(context, SkyPosition(ra_deg=solved_ra_deg, dec_deg=solved_dec_deg))
        if context.motion_stop.is_set(stops_before):
            return False
        hardware_operations.slew(context, position, solar_filter=solar_filter, track_mode=track_mode)
    logger.warning("Centering did not converge in %s iterations", iterations)
    return False


@keeps_request_time
def slew_to(
    context: ControlContext,
    destination: Target | StellarObject | SkyPosition,
    center: bool = False,
    tolerance_arcsec: float | None = None,
    max_iterations: int | None = None,
    solar_filter: bool = False,
) -> None:
    """Slew the mount to a destination, and center it by plate solving.

    The work behind ``observatory.mount.slew``.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the drivers, the policy and the target catalog.
    destination : `Target`, `StellarObject` or `SkyPosition`
        Where to point, in ICRS (J2000). A target named after the Sun, the
        Moon or a planet means its position now.
    center : `bool`, optional
        Refine the pointing by plate solving after the slew (`center_on`).
    tolerance_arcsec : `float`, optional
        Largest pointing error that counts as centered. Only with
        ``center=True``.
    max_iterations : `int`, optional
        Most solve-and-correct rounds. Only with ``center=True``.
    solar_filter : `bool`, optional
        Whether the person confirmed that a solar filter is attached.

    Raises
    ------
    InvalidArgumentError
        If `tolerance_arcsec` or `max_iterations` is given without
        ``center=True``, or ``center=True`` for the Sun or the Moon.
    HardwareError
        If centering did not reach the tolerance in its rounds. A centering
        run stopped by ``observatory.mount.stop`` ends without an error.

    Notes
    -----
    The slew itself raises `PermissionDeniedError` in monitor mode and
    `HardwareError` if the mount refuses it.
    """
    body = (hardware_operations.solar_system_body(destination) or "").strip().lower()
    track_mode = _TRACK_MODES.get(body, "SIDEREAL")
    if center and body in _TRACK_MODES:
        raise InvalidArgumentError(
            f"The {body.capitalize()} cannot be centered by plate solving, because no stars show beside it. "
            "Slew without centering, then center it by hand."
        )
    position = hardware_operations.resolve_destination(context, destination)
    if not center:
        if tolerance_arcsec is not None or max_iterations is not None:
            raise InvalidArgumentError("tolerance_arcsec and max_iterations are used only with center=True.")
        stops, commands = context.motion_stop.count, context.mount_commands
        hardware_operations.slew(context, position, solar_filter=solar_filter, track_mode=track_mode)
        context.last_plain_slew = (position, commands + 1, time.monotonic(), stops)
        return
    target_name = destination if isinstance(destination, str) else getattr(destination, "id", None)
    stops_before = _stops_before(context, position)
    centered = center_on(
        context,
        position,
        tolerance_arcsec=tolerance_arcsec,
        max_iterations=max_iterations,
        target_name=target_name,
        stops_before=stops_before,
        solar_filter=solar_filter,
        track_mode=track_mode,
    )
    if not centered and not context.motion_stop.is_set(stops_before):
        raise HardwareError("Centering did not reach the pointing tolerance.")
