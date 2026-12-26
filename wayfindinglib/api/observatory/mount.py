"""Purpose: `observatory.mount`, pointing and tracking.

Description: Commands the mount: slew (and
center by plate solving), stop, park, tracking, manual moves and the
slew rate. Its position is the ``mount`` part of
`observatory.get_status`. It also computes the pointing correction for one
plate-solve iteration and fits tonight's polar alignment error. Each command
needs `MOUNT_CONTROL` (or, for a sync, `PLATE_SOLVE_ALIGNMENT`) to be
`AUTHORITATIVE` in the delegation policy. A command returns `None` and
raises when it fails. The work is done in `observatory.control`.
"""

import time
from typing import Any

from astropy.coordinates import SkyCoord

from astrometricslib import SkyPosition, StellarObject, Target
from wayfindinglib.models.session.correction_result import PointingCorrection
from wayfindinglib.models.session.telemetry import PointingModel
from wayfindinglib.observatory.control.context import ControlChild

__all__ = ["MountControl"]


class MountControl(ControlChild):
    """Point and track the telescope mount."""

    def slew(
        self,
        destination: Target | StellarObject | SkyCoord,
        *,
        center: bool = False,
        tolerance_arcsec: float | None = None,
        max_iterations: int | None = None,
        solar_filter_attached: bool = False,
    ) -> None:
        """Slew the mount to a target, a star or a sky position.

        With ``center=True`` the mount is then centered by plate solving:
        take a short frame (long enough to show enough catalog stars there),
        solve it, and if the pointing error is
        above `tolerance_arcsec`, sync the mount to the solved position and
        slew again. Each round is recorded as an alignment attempt. `stop`
        ends the rounds.

        The Sun, the Moon and the planets move, so a target named after one
        (``Target(id="Sun")``) means its position at this moment. A mount that
        can follows the Sun and the Moon at their own pace.

        Without a solar filter, sunlight through the telescope destroys the
        camera. So a slew that ends or passes within 10 degrees of the Sun,
        while it is up, is refused until you confirm the filter.

        Owner:
            wayfindinglib.observatory.control.centering.slew_to

        Parameters
        ----------
        destination : `Target`, `StellarObject` or `SkyCoord`
            Where to point. The mount is sent the current-epoch (JNow)
            equivalent of the position.
        center : `bool`, optional
            Refine the pointing by plate solving after the slew. Needs
            `CAPTURE_ORCHESTRATION` and `PLATE_SOLVE_ALIGNMENT` as well as
            `MOUNT_CONTROL`.
        tolerance_arcsec : `float`, optional
            Largest pointing error that counts as centered. Used only with
            ``center=True``. 30 arcseconds by default.
        max_iterations : `int`, optional
            Most solve-and-correct rounds. Used only with ``center=True``.
            3 by default.
        solar_filter_attached : `bool`, optional
            Say `True` only when a solar filter is attached to the telescope
            and to the guide telescope. It holds until the telescope leaves
            the Sun, is parked or loses its connection.

        Notes
        -----
        Raises `InvalidArgumentError` if `tolerance_arcsec` or
        `max_iterations` is given without ``center=True``, the destination
        has no coordinates, or the Sun or the Moon is to be centered by plate
        solving; `PermissionDeniedError` in monitor
        mode; `UnsafeMotionError`, with the reason in ``details``, if the slew
        is not known to be safe, such as a target below the horizon. Near the
        Sun, ``details["confirm"]`` is ``"solar_filter"``; and
        `HardwareError` if the mount refuses the slew or centering does not
        reach the tolerance.
        """
        from wayfindinglib.observatory.control.centering import slew_to

        slew_to(
            self._context,
            destination,
            center=center,
            tolerance_arcsec=tolerance_arcsec,
            max_iterations=max_iterations,
            solar_filter=solar_filter_attached,
        )

    def stop(self) -> None:
        """Stop all mount motion now, and any centering run.

        Monitor mode refuses a stop too, whether or not anything moves.

        Owner:
            wayfindinglib.observatory.control.hardware_operations.stop_mount

        Notes
        -----
        Raises `PermissionDeniedError` unless `MOUNT_CONTROL` is
        `AUTHORITATIVE`, and `HardwareError` if the mount refuses the abort.
        """
        from wayfindinglib.observatory.control import hardware_operations

        hardware_operations.stop_mount(self._context)

    def move(self, direction: str, *, start: bool = True) -> None:
        """Start or stop moving the mount in one direction.

        Owner:
            wayfindinglib.observatory.control.hardware_operations.manual_move

        Parameters
        ----------
        direction : `str`
            ``"north"``, ``"south"``, ``"east"`` or ``"west"``.
        start : `bool`, optional
            `True` to start moving, `False` to stop.

        Notes
        -----
        Raises `HardwareError` if the mount refuses the move. The start of a
        move raises `UnsafeMotionError`, with the reason in ``details``, if it
        is not known to be safe. A move that is not stopped ends by itself
        before the telescope can reach the horizon.
        """
        from wayfindinglib.observatory.control import hardware_operations

        hardware_operations.manual_move(self._context, direction, start)

    def park(self) -> None:
        """Park the mount.

        Owner:
            wayfindinglib.observatory.control.hardware_operations.park

        Notes
        -----
        Raises `HardwareError` if the mount refuses the park command, and
        `UnsafeMotionError` if its park position is below the horizon or the
        app cannot work out where it is. The mount is then stopped where it is.
        """
        from wayfindinglib.observatory.control import hardware_operations

        hardware_operations.park(self._context)

    def unpark(self) -> None:
        """Unpark the mount.

        Owner:
            wayfindinglib.observatory.control.hardware_operations.unpark

        Notes
        -----
        Raises `HardwareError` if the mount refuses the unpark command, and
        `UnsafeMotionError`, with the reason in ``details``, if the mount may
        not track where it is parked. A slew unparks it as well.
        """
        from wayfindinglib.observatory.control import hardware_operations

        hardware_operations.unpark(self._context)

    def set_tracking(self, on: bool) -> None:
        """Turn mount tracking on or off.

        Owner:
            wayfindinglib.observatory.control.hardware_operations.set_tracking

        Parameters
        ----------
        on : `bool`
            `True` to track the sky.

        Notes
        -----
        Raises `HardwareError` if the mount refuses the command. Turning
        tracking on raises `UnsafeMotionError`, with the reason in
        ``details``, if it is not known to be safe. Tracking ends by itself
        when the target reaches the lowest altitude.
        """
        from wayfindinglib.observatory.control import hardware_operations

        hardware_operations.set_tracking(self._context, on)

    def set_slew_rate(self, rate: int) -> None:
        """Choose the mount's slew rate.

        Owner:
            wayfindinglib.observatory.control.hardware_operations.set_slew_rate

        Parameters
        ----------
        rate : `int`
            Index into the mount's list of slew rates.

        Notes
        -----
        Raises `HardwareError` if the mount refuses the rate.
        """
        from wayfindinglib.observatory.control import hardware_operations

        hardware_operations.set_slew_rate(self._context, rate)

    def _sync(self, position: SkyPosition | dict[str, float]) -> None:
        """Tell the mount it is pointing at a plate-solved position.

        Parameters
        ----------
        position : `SkyPosition` or `dict`
            The solved position, or ``{"ra_deg": ..., "dec_deg": ...}``,
            in ICRS (J2000). The mount is sent the current-epoch (JNow)
            equivalent.
        """
        from wayfindinglib.observatory.control import hardware_operations

        hardware_operations.sync_mount(self._context, hardware_operations.sky_position_from(position))

    def _compute_pointing_correction(
        self,
        comparison_input_id: str,
        commanded_ra_deg: float,
        commanded_dec_deg: float,
        solved_ra_deg: float,
        solved_dec_deg: float,
        iteration: int,
        pointing_model: PointingModel | None = None,
    ) -> PointingCorrection:
        """Compute one iteration's pointing error and the move that closes it.

        Computes only; nothing is sent to the mount.

        Parameters
        ----------
        comparison_input_id : `str`
            Id of the plate solve this correction is for.
        commanded_ra_deg, commanded_dec_deg : `float`
            Where the mount was told to point, in degrees.
        solved_ra_deg, solved_dec_deg : `float`
            Where the plate solve says it points, in degrees.
        iteration : `int`
            Which centering iteration this is, from 1.
        pointing_model : `PointingModel`, optional
            Tonight's fitted model, fed forward into the correction.
            Not looked up automatically: it belongs to one night.

        Returns
        -------
        correction : `PointingCorrection`
            The pointing error and the closing move.
        """
        from wayfindinglib.observatory.control.pointing_correction import compute_pointing_correction

        return compute_pointing_correction(
            comparison_input_id,
            commanded_ra_deg,
            commanded_dec_deg,
            solved_ra_deg,
            solved_dec_deg,
            iteration,
            self._context.correction_config,
            pointing_model=pointing_model,
            latitude_deg=self._context.observer_latitude_deg(),
            longitude_deg=self._context.observer_longitude_deg(),
            timestamp=time.time(),
        )

    def _run_polar_alignment_assist(
        self,
        attempts: list[dict[str, Any]],
        latitude_deg: float | None = None,
        longitude_deg: float | None = None,
    ) -> PointingModel:
        """Fit tonight's polar alignment error from this session's solves.

        Never saved: polar alignment changes every time it is redone, so
        this is a live adjust-and-check loop, not a standing model.

        Parameters
        ----------
        attempts : `list` [`dict` [`str`, `Any`]]
            This session's plate-solve records so far.
        latitude_deg : `float`, optional
            Observer latitude in degrees. Taken from the observer location
            when omitted.
        longitude_deg : `float`, optional
            Observer longitude in degrees, east positive. Taken from the
            observer location when omitted.

        Returns
        -------
        model : `PointingModel`
            The fitted model.
        """
        from wayfindinglib.observatory.control.calibration_routines import (
            run_polar_alignment_assist as polar_alignment_assist,
        )

        if latitude_deg is None:
            latitude_deg = self._context.observer_latitude_deg()
        if longitude_deg is None:
            longitude_deg = self._context.observer_longitude_deg()
        return polar_alignment_assist(attempts, latitude_deg=latitude_deg, longitude_deg=longitude_deg)
